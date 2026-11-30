"""Règles de gestion du module 7 : ressources humaines."""
import hashlib
import secrets
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.hierarchie import approbateurs, approuve_pour, fiche, gestionnaire, perimetre
from core.models import ZERO, ErreurMetier, PieceJointe, Tiers, date_saisie, journaliser, param
from .models import (DIMANCHE, BaremeMaladie, Contrat, DemandeAbsence, FeuillePointage, JourAbsence, JourFerie, JourPointage,
                     MouvementConge, OrdreMission, PeriodePaie, PlageHoraire, Pointage, Poste, SynchronisationPointage,
                     TerminalPointage, TypeAbsence, ajouter_mois, avec_totaux, contrat_au, contrats_sur, couvre, jours_decomptes,
                     missions_sur)

FENETRE = timedelta(hours=16)                       # au-delà, un pointage n'appartient plus à la même journée de travail
APRES_NUIT = timedelta(hours=6)                     # une sortie d'équipe de nuit se rattache à la veille jusque-là
CENTIEME = Decimal('0.01')


def aujourd_hui():
    return timezone.localdate()


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _jours(n):
    """Nombre de jours à la française : 8,5 — 12."""
    return f'{Decimal(n).normalize():f}'.replace('.', ',')


def fcfa(montant):
    """Montant en francs, milliers séparés : 1 250 000."""
    return f'{montant:,.0f}'.replace(',', ' ')


def _valider(objet):
    try:
        objet.full_clean()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))


# ---------------------------------------------------------------- Dossier salarié et contrats (§ 7.1)

def anciennete(salarie, jour):
    """Ancienneté en mois révolus depuis l'embauche ; les absences non assimilées à du travail effectif la suspendent
    (§ 7.2.3)."""
    embauche = salarie.date_embauche
    if embauche is None:
        return 0
    suspensions = DemandeAbsence.objects.filter(salarie=salarie, statut='APPROUVEE', type_absence__assimile_travail=False,
                                                date_debut__lt=jour).values_list('date_debut', 'date_fin')
    embauche += timedelta(days=sum((min(fin, jour) - debut).days + 1 for debut, fin in suspensions))
    if jour < embauche:
        return 0
    return (jour.year - embauche.year) * 12 + jour.month - embauche.month - (1 if jour.day < embauche.day else 0)


@transaction.atomic
def activer_contrat(contrat, user=None, data=None):
    """Le contrat entre en vigueur ; s'il s'agit d'un avenant, le contrat qu'il modifie s'arrête la veille."""
    _exiger(contrat.statut == 'BROUILLON', 'Ce contrat est déjà en vigueur ou terminé.')
    _valider(contrat)
    salarie, precedent = contrat.salarie, contrat.precedent
    en_cours = Contrat.objects.filter(salarie=salarie, statut='ACTIF').exclude(pk=precedent.pk if precedent else None)
    _exiger(not en_cours.exists(), f'{salarie.nom} a déjà un contrat en cours : terminez-le, ou préparez un avenant.')
    if precedent is not None and precedent.statut == 'ACTIF':
        _exiger(contrat.date_debut > precedent.date_debut, 'L\'avenant prend effet après le contrat qu\'il modifie.')
        precedent.statut, precedent.motif_fin = 'TERMINE', 'AVENANT'
        precedent.date_fin = contrat.date_debut - timedelta(days=1)
        precedent.save()
    contrat.statut = 'ACTIF'
    contrat.save()
    if salarie.date_embauche is None:
        salarie.date_embauche = contrat.date_debut
        salarie.save()
    journaliser(user, contrat, 'Entrée en vigueur', f'{contrat.poste} — {contrat.date_debut:%d/%m/%Y}')
    return f'Contrat {contrat.numero} en vigueur au {contrat.date_debut:%d/%m/%Y}.'


def creer_avenant(contrat, user=None, data=None):
    """Prépare la modification du contrat en cours (poste, affectation, horaire, salaire) à une date d'effet."""
    _exiger(contrat.statut == 'ACTIF', 'Un avenant modifie un contrat en cours.')
    _exiger(not contrat.avenants.filter(statut='BROUILLON').exists(), 'Un avenant est déjà en préparation pour ce contrat.')
    _exiger((data or {}).get('date'), 'Indiquez la date d\'effet de l\'avenant.')
    avenant = Contrat.objects.get(pk=contrat.pk)
    avenant.pk = avenant.id = None
    avenant.numero, avenant.statut, avenant.precedent = '', 'BROUILLON', contrat
    avenant.date_debut, avenant.fin_essai, avenant.essai_renouvele = date_saisie(data), None, False
    avenant.save()
    journaliser(user, contrat, 'Avenant préparé', avenant.numero)
    return avenant


def terminer_contrat(contrat, user=None, data=None):
    data = data or {}
    _exiger(contrat.statut == 'ACTIF', 'Seul un contrat en cours se termine.')
    motif = data.get('motif')
    _exiger(motif in dict(Contrat.MOTIFS) and motif != 'AVENANT', 'Indiquez le motif de la fin du contrat.')
    _exiger(data.get('date'), 'Indiquez la date de sortie.')
    jour = date_saisie(data)
    _exiger(jour >= contrat.date_debut, 'La sortie ne peut pas précéder le début du contrat.')
    contrat.statut, contrat.date_fin, contrat.motif_fin = 'TERMINE', jour, motif
    contrat.save()
    journaliser(user, contrat, 'Fin de contrat', f'{contrat.get_motif_fin_display()} — {jour:%d/%m/%Y}')
    dus = ''.join(f' {_jours(n)} jour(s) de « {type_absence} » acquis et non pris : indemnité compensatrice à verser en paie '
                  '(RG-7.2).' for type_absence, n in conges_a_indemniser(contrat.salarie))
    return f'Contrat {contrat.numero} terminé au {jour:%d/%m/%Y}.{dus}'


def definir_pin(salarie, user=None, data=None):
    """Code de la borne de pointage : il n'est conservé que sous forme chiffrée."""
    pin = ((data or {}).get('pin') or '').strip()
    _exiger(pin.isdigit() and 4 <= len(pin) <= 8, 'Le code PIN compte de quatre à huit chiffres.')
    salarie.code_pin, salarie.pin_echecs, salarie.pin_verrou = make_password(pin), 0, None
    salarie.save()
    journaliser(user, salarie, 'Code PIN de pointage défini')
    return 'Code PIN enregistré.'


def pin_valide(salarie, pin):
    return bool(pin) and bool(salarie.code_pin) and check_password(pin, salarie.code_pin)


# ---------------------------------------------------------------- Pointages (§ 7.2.1, RG-7.1)

def _heures(duree):
    return (Decimal(duree.total_seconds()) / 3600).quantize(Decimal('0.01'))


def _minutes(duree):
    return int(duree.total_seconds() // 60)


def fin_du_mois(jour):
    return (jour.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def bornes_du_mois(mois):
    """Premier instant du mois et premier instant du mois suivant, en heure locale."""
    def minuit(jour):
        return timezone.make_aware(datetime.combine(jour, time.min))
    return minuit(mois.replace(day=1)), minuit(fin_du_mois(mois) + timedelta(days=1))


def _bornes(plage, jour):
    """Début et fin théoriques de la plage, en heure locale."""
    debut, fin = plage.bornes(jour)
    return timezone.make_aware(debut), timezone.make_aware(fin)


def suit(salarie, user):
    """Le responsable hiérarchique du salarié ou le service RH : ils arbitrent ses pointages et ses demandes."""
    return user is None or gestionnaire(user) or approuve_pour(salarie, user)


def jour_de_travail(contrat, horodatage):
    """Journée à laquelle se rattache un pointage : la veille pour la sortie d'une équipe de nuit."""
    jour = timezone.localtime(horodatage).date()
    horaire = contrat.horaire if contrat else None
    veille = jour - timedelta(days=1)
    plage = horaire.plage(veille) if horaire else None
    if plage is not None:
        debut, fin = _bornes(plage, veille)
        if fin.date() > veille and horodatage <= fin + APRES_NUIT:
            return veille
    return jour


def _anomalie(pointage):
    """Motif de mise en anomalie d'un pointage identifié, ou '' s'il est cohérent (RG-7.1)."""
    salarie, t = pointage.salarie, pointage.horodatage
    contrat = contrat_au(salarie, timezone.localtime(t).date())
    if contrat is None:
        return 'Aucun contrat en vigueur à cette date'
    journee = jour_de_travail(contrat, t)
    if FeuillePointage.objects.filter(salarie=salarie, mois=journee.replace(day=1), statut='VALIDE').exists():
        return 'Feuille de pointage déjà validée'
    if DemandeAbsence.objects.filter(salarie=salarie, statut='APPROUVEE', date_debut__lte=journee,
                                     date_fin__gte=journee).exists():
        return 'Absence approuvée ce jour-là'           # le planning de présence est bloqué (§ 7.2.5)
    autres = Pointage.objects.filter(salarie=salarie).exclude(pk=pointage.pk).exclude(statut='REJETE')
    doublon = timedelta(minutes=int(param('POINTAGE_DOUBLON_MINUTES')))
    if autres.filter(sens=pointage.sens, horodatage__range=(t - doublon, t + doublon)).exists():
        return 'Doublon'
    precedent = autres.filter(statut='RAPPROCHE', horodatage__lt=t, horodatage__gte=t - FENETRE).order_by('-horodatage').first()
    if pointage.sens == 'SORTIE':
        if precedent is None or not autres.filter(statut='RAPPROCHE', sens='ENTREE', horodatage__lt=t,
                                                  horodatage__gte=t - FENETRE).exists():
            return 'Sortie sans entrée'
        return ''
    if precedent is not None and precedent.sens == 'ENTREE':
        return 'Entrée sans sortie depuis la précédente'
    horaire = contrat.horaire
    if horaire is not None:                           # sans horaire, le salarié n'est pas soumis à un planning
        plage = horaire.plage(journee)
        marge = timedelta(hours=int(param('POINTAGE_MARGE_HEURES')))
        if plage is None or JourFerie.objects.filter(date=journee).exists():
            return 'Hors de l\'horaire théorique'
        debut, fin = _bornes(plage, journee)
        if not debut - marge <= t < fin:
            return 'Hors de l\'horaire théorique'
    return ''


def _controler(pointage):
    pointage.anomalie = _anomalie(pointage)
    pointage.statut = 'ANOMALIE' if pointage.anomalie else 'RAPPROCHE'
    pointage.save()
    return pointage


def pointer(salarie, horodatage=None, sens=None, mode='MANUEL', user=None, motif='', identifiant=''):
    """Enregistre un pointage et contrôle sa cohérence. Saisi pour un autre que soi, c'est une régularisation : elle
    revient au responsable hiérarchique ou au service RH, et se motive."""
    horodatage = horodatage or timezone.now()
    pour_autrui = user is not None and salarie.utilisateur_id != user.pk
    if pour_autrui:
        _exiger(suit(salarie, user), 'La régularisation d\'un pointage revient au responsable hiérarchique ou au service RH.')
        _exiger(motif.strip(), 'Indiquez le motif de cette régularisation.')
    _exiger(sens in dict(Pointage.SENS), 'Indiquez s\'il s\'agit d\'une entrée ou d\'une sortie.')
    return _controler(Pointage(salarie=salarie, horodatage=horodatage, sens=sens, mode=mode, motif=motif.strip()[:200],
                               identifiant=identifiant, saisi_par=user if getattr(user, 'pk', None) else None))


def sens_suivant(salarie, horodatage):
    """Entrée ou sortie : l'inverse du dernier pointage de la journée de travail en cours."""
    dernier = Pointage.objects.filter(salarie=salarie, statut='RAPPROCHE', horodatage__lt=horodatage,
                                      horodatage__gte=horodatage - FENETRE).order_by('-horodatage').first()
    return 'SORTIE' if dernier is not None and dernier.sens == 'ENTREE' else 'ENTREE'


def pointer_a_la_borne(identifiant, pin, horodatage=None):
    """Mode kiosque : le salarié s'identifie par son matricule ou son badge et son code PIN."""
    identifiant = (identifiant or '').strip()
    salarie = Tiers.objects.filter(type='SALARIE', actif=True) \
        .filter(Q(code__iexact=identifiant) | Q(badge__iexact=identifiant)).first() if identifiant else None
    horodatage = horodatage or timezone.now()
    _exiger(salarie is not None, 'Matricule ou code PIN incorrect.')
    _exiger(salarie.pin_verrou is None or salarie.pin_verrou <= horodatage,
            f'Trop de codes erronés : pointage verrouillé jusqu\'à {timezone.localtime(salarie.pin_verrou or horodatage):%H:%M}. '
            'Adressez-vous à votre responsable.')
    if not pin_valide(salarie, pin):                  # après plusieurs erreurs de suite, la borne refuse ce matricule un moment
        echecs, verrou = salarie.pin_echecs + 1, None
        if echecs >= int(param('POINTAGE_PIN_ESSAIS')):
            echecs, verrou = 0, horodatage + timedelta(minutes=int(param('POINTAGE_PIN_VERROU_MINUTES')))
        Tiers.objects.filter(pk=salarie.pk).update(pin_echecs=echecs, pin_verrou=verrou)
        raise ErreurMetier('Matricule ou code PIN incorrect.')
    if salarie.pin_echecs or salarie.pin_verrou:
        Tiers.objects.filter(pk=salarie.pk).update(pin_echecs=0, pin_verrou=None)
    return _controler(Pointage(salarie=salarie, horodatage=horodatage, sens=sens_suivant(salarie, horodatage), mode='PIN',
                               identifiant=identifiant))


def accepter_pointage(pointage, user=None, data=None):
    """Arbitrage d'une anomalie (RG-7.1) : le pointage est retenu tel quel."""
    _exiger(pointage.statut == 'ANOMALIE' and pointage.salarie_id, 'Ce pointage n\'attend pas d\'arbitrage.')
    _exiger(suit(pointage.salarie, user), 'L\'arbitrage revient au responsable hiérarchique ou au service RH.')
    _exiger(pointage.anomalie != 'Feuille de pointage déjà validée',
            'La feuille de pointage du mois est validée : rouvrez-la avant de retenir ce pointage.')
    ancienne = pointage.anomalie
    pointage.statut, pointage.anomalie = 'RAPPROCHE', ''
    pointage.save()
    journaliser(user, pointage.salarie, 'Pointage retenu après arbitrage', f'{pointage} — {ancienne}')
    return 'Pointage retenu : il alimente la feuille de pointage.'


def rejeter_pointage(pointage, user=None, data=None):
    _exiger(pointage.statut in ('ANOMALIE', 'RECU'), 'Ce pointage n\'attend pas d\'arbitrage.')
    _exiger(pointage.salarie is None and (user is None or gestionnaire(user)) or
            pointage.salarie is not None and suit(pointage.salarie, user),
            'L\'arbitrage revient au responsable hiérarchique ou au service RH.')
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif du rejet.')
    pointage.statut, pointage.motif = 'REJETE', motif[:200]
    pointage.save()
    if pointage.salarie is not None:
        journaliser(user, pointage.salarie, 'Pointage rejeté', f'{pointage} — {motif}')
    return 'Pointage rejeté.'


# ---------------------------------------------------------------- Feuilles de pointage (§ 7.2.1)

def feuille_du_mois(salarie, jour):
    return FeuillePointage.objects.get_or_create(salarie=salarie, mois=jour.replace(day=1))[0]


def preparer_feuilles(mois, user=None):
    """Ouvre la feuille du mois de chaque salarié soumis au pointage (contrat en vigueur avec un horaire théorique)."""
    debut, fin = mois.replace(day=1), fin_du_mois(mois)
    soumis = _sous_contrat(debut, fin).filter(horaire__isnull=False).values_list('salarie', flat=True).distinct()
    n = 0
    for salarie in Tiers.objects.filter(pk__in=soumis):
        feuille, creee = FeuillePointage.objects.get_or_create(salarie=salarie, mois=debut)
        if creee:
            consolider(feuille)
            n += 1
    return n


def _journee(jour, plage, ferie, entrees, sorties, en_anomalie, passee, tolerance, absence=None, en_mission=False):
    """Calcule une journée : heures retenues dans l'horaire, retard, départ anticipé, heures supplémentaires. Un jour de
    travail couvert par un congé ou une absence approuvés, ou par une mission, n'attend aucun pointage."""
    j = JourPointage(date=jour, nature='FERIE' if ferie else 'TRAVAIL' if plage else 'REPOS',
                     entree=entrees[0] if entrees else None)
    j.sortie = next((x for x in reversed(sorties) if j.entree is None or x > j.entree), None)
    attendu = plage is not None and not ferie
    if attendu and absence is not None:
        j.nature, j.absence = 'ABSENCE', absence
    elif attendu and en_mission:
        j.nature = 'MISSION'
    if attendu:
        debut, fin = _bornes(plage, jour)
        j.horaire, j.heures_theoriques = f'{plage.debut:%H:%M} – {plage.fin:%H:%M}', plage.heures()
    if j.entree and j.sortie:
        if attendu:
            if j.entree > debut + tolerance:
                j.retard = _minutes(j.entree - debut)
            if j.sortie < fin - tolerance:
                j.depart_anticipe = _minutes(fin - j.sortie)
            if j.sortie > fin + tolerance:
                j.heures_sup = _heures(j.sortie - fin)
            normales = min(j.sortie, fin) - max(j.entree, debut) - timedelta(minutes=plage.pause)
            j.heures_travaillees = max(_heures(normales), ZERO) + j.heures_sup
        else:                                         # repos ou férié travaillé : tout compte en heures supplémentaires
            j.heures_sup = j.heures_travaillees = _heures(j.sortie - j.entree)
    if en_anomalie:
        j.anomalie = 'Pointage en anomalie à arbitrer'
    elif j.entree and not j.sortie and passee:
        j.anomalie = 'Oubli de pointage : sortie'
    elif j.sortie and not j.entree:
        j.anomalie = 'Oubli de pointage : entrée'
    elif attendu and passee and absence is None and not en_mission and not (j.entree or j.sortie):
        j.anomalie = 'Aucun pointage : absence à justifier'
    return j


@transaction.atomic
def consolider(feuille, user=None, data=None):
    """Recalcule la feuille d'après les pointages rapprochés, l'horaire théorique de chaque jour et le calendrier."""
    _exiger(feuille.statut != 'VALIDE', 'Cette feuille est validée : rouvrez-la pour la recalculer.')
    salarie, debut, fin = feuille.salarie, feuille.mois, fin_du_mois(feuille.mois)
    ce_jour = aujourd_hui()
    tolerance = timedelta(minutes=int(param('POINTAGE_TOLERANCE_MINUTES')))
    feries = set(JourFerie.objects.filter(date__range=(debut, fin)).values_list('date', flat=True))
    absences = list(DemandeAbsence.objects.filter(salarie=salarie, statut='APPROUVEE', date_debut__lte=fin, date_fin__gte=debut))
    missions = [(m.date_debut, m.date_retour or m.date_fin) for m in OrdreMission.objects.filter(
        missionnaire=salarie, statut__in=OrdreMission.EN_COURS, date_debut__lte=fin)]
    contrats = {}

    def contrat(jour):
        if jour not in contrats:
            contrats[jour] = contrat_au(salarie, jour)
        return contrats[jour]
    par_jour = {}
    bornes = bornes_du_mois(debut)                    # élargies d'un jour : une équipe de nuit finit le lendemain
    bornes = (bornes[0] - timedelta(days=1), bornes[1] + timedelta(days=1))
    for p in Pointage.objects.filter(salarie=salarie, horodatage__range=bornes, statut__in=('RAPPROCHE', 'ANOMALIE')) \
            .order_by('horodatage'):
        journee = jour_de_travail(contrat(timezone.localtime(p.horodatage).date()), p.horodatage)
        cle = 'anomalies' if p.statut == 'ANOMALIE' else p.sens
        par_jour.setdefault(journee, {'ENTREE': [], 'SORTIE': [], 'anomalies': []})[cle].append(p.horodatage)
    feuille.jours.all().delete()
    jours, jour = [], debut
    while jour <= fin:
        c = contrat(jour)
        plage = c.horaire.plage(jour) if c is not None and c.horaire is not None else None
        pointes = par_jour.get(jour, {'ENTREE': [], 'SORTIE': [], 'anomalies': []})
        j = _journee(jour, plage, jour in feries, pointes['ENTREE'], pointes['SORTIE'], bool(pointes['anomalies']),
                     jour < ce_jour, tolerance, next((d for d in absences if d.date_debut <= jour <= d.date_fin), None),
                     any(depart <= jour <= retour for depart, retour in missions))
        j.feuille = feuille
        jours.append(j)
        jour += timedelta(days=1)
    JourPointage.objects.bulk_create(jours)
    feuille.oublier_totaux()
    return f'Feuille recalculée : {feuille.anomalies()} jour(s) en anomalie.'


def controler_feuille(feuille, user=None, data=None):
    """Le responsable hiérarchique atteste la feuille : plus aucune anomalie ne doit rester (RG-7.1)."""
    _exiger(feuille.statut == 'BRUT', 'Cette feuille a déjà été contrôlée.')
    _exiger(user is None or (suit(feuille.salarie, user) and feuille.salarie.utilisateur_id != user.pk),
            'Le contrôle revient au responsable hiérarchique du salarié ou au service RH, jamais à l\'intéressé.')
    consolider(feuille)
    n = feuille.anomalies()
    _exiger(n == 0, f'{n} jour(s) en anomalie restent à régulariser avant de contrôler la feuille (RG-7.1).')
    feuille.statut, feuille.controle_par = 'CONTROLE', user if getattr(user, 'pk', None) else None
    feuille.save()
    journaliser(user, feuille, 'Contrôle')
    return 'Feuille contrôlée : elle attend la validation du service RH.'


def valider_feuille(feuille, user=None, data=None):
    """Validation par le service RH : la feuille est figée et transmise à la paie."""
    _exiger(feuille.statut == 'CONTROLE', 'La feuille doit d\'abord être contrôlée par le responsable hiérarchique.')
    _exiger(user is None or gestionnaire(user), 'La validation des feuilles de pointage revient au service RH.')
    fin = feuille.fin()                               # validée, la feuille fige le mois : il doit être fini, ou le contrat
    dernier = max((min(c.date_fin or fin, fin) for c in contrats_sur(feuille.salarie, feuille.mois, fin)), default=fin)
    _exiger(aujourd_hui() > dernier, f'La feuille se valide une fois le mois terminé : {feuille.salarie.nom} peut encore '
                                     f'pointer jusqu\'au {dernier:%d/%m/%Y}.')
    consolider(feuille)                               # un pointage a pu remonter en anomalie depuis le contrôle
    n = feuille.anomalies()
    _exiger(n == 0, f'{n} jour(s) en anomalie depuis le contrôle : régularisez-les avant de transmettre la feuille à la '
                    'paie (RG-7.1).')
    feuille.statut, feuille.valide_par = 'VALIDE', user if getattr(user, 'pk', None) else None
    feuille.save()
    journaliser(user, feuille, 'Validation')
    return 'Feuille validée : elle est transmise à la paie.'


def rouvrir_feuille(feuille, user=None, data=None):
    _exiger(feuille.statut != 'BRUT', 'Cette feuille est déjà ouverte.')
    _exiger(user is None or gestionnaire(user), 'La réouverture d\'une feuille revient au service RH.')
    paie = PeriodePaie.objects.filter(mois=feuille.mois).exclude(statut='OUVERTE').first()
    _exiger(paie is None, f'{paie} repose sur cette feuille : elle ne se rouvre que si la paie du mois est en préparation.')
    feuille.statut, feuille.controle_par, feuille.valide_par = 'BRUT', None, None
    feuille.save()
    journaliser(user, feuille, 'Réouverture')
    return 'Feuille rouverte.'


# ---------------------------------------------------------------- Logiciel de pointage externe (§ 7.2.2)

def _empreinte(jeton):
    return hashlib.sha256(jeton.encode()).hexdigest()


def generer_jeton(terminal):
    """Nouveau jeton d'authentification du terminal : seule son empreinte est conservée, il n'est montré qu'une fois."""
    jeton = secrets.token_urlsafe(32)
    terminal.jeton = _empreinte(jeton)
    terminal.save()
    return jeton


def nouveau_jeton(terminal, user=None, data=None):
    jeton = generer_jeton(terminal)
    journaliser(user, terminal, 'Nouveau jeton d\'authentification')
    return f'Nouveau jeton à saisir dans le logiciel de pointage (il ne sera plus affiché) : {jeton}'


def terminal_du_jeton(jeton):
    return TerminalPointage.objects.filter(actif=True, jeton=_empreinte(jeton)).first() if jeton else None


def _salarie_identifie(identifiant):
    return Tiers.objects.filter(type='SALARIE').filter(Q(badge__iexact=identifiant) | Q(code__iexact=identifiant)).first() \
        if identifiant else None


def _lire_evenement(evenement):
    """Champs d'un événement transmis ; lève ValueError avec le motif du rejet."""
    if not isinstance(evenement, dict):
        raise ValueError('événement illisible')
    identifiant = str(evenement.get('identifiant') or '').strip()
    if not identifiant:
        raise ValueError('identifiant de pointage manquant')
    try:
        horodatage = datetime.fromisoformat(str(evenement.get('horodatage') or ''))
    except ValueError:
        raise ValueError('horodatage illisible')
    if timezone.is_naive(horodatage):
        horodatage = timezone.make_aware(horodatage)
    sens = str(evenement.get('sens') or '').upper()
    if sens and sens not in dict(Pointage.SENS):
        raise ValueError('sens inconnu (ENTREE ou SORTIE attendu)')
    mode = str(evenement.get('mode') or '').upper()
    return identifiant[:40], horodatage, sens, mode if mode in dict(Pointage.MODES) else 'API'


@transaction.atomic
def recevoir_pointages(terminal, evenements):
    """Reçoit les événements d'un terminal : chacun est rapproché de son employé puis contrôlé (RG-7.1). Un événement déjà
    reçu — retransmis après une coupure réseau — n'est pas repris. L'échange est journalisé."""
    resultats, rejets = [], []
    compte = {'recus': 0, 'rapproches': 0, 'anomalies': 0, 'rejetes': 0, 'deja_recus': 0}
    for evenement in evenements:
        reference = str(evenement.get('id') or '')[:60] if isinstance(evenement, dict) else ''
        connu = Pointage.objects.filter(terminal=terminal, reference=reference).first() if reference else None
        if connu is not None:
            compte['deja_recus'] += 1
            resultats.append({'id': reference, 'statut': connu.statut, 'motif': connu.anomalie, 'deja_recu': True})
            continue
        compte['recus'] += 1
        try:
            identifiant, horodatage, sens, mode = _lire_evenement(evenement)
        except ValueError as e:
            compte['rejetes'] += 1
            rejets.append(f'{reference or "sans identifiant"} : {e}')
            resultats.append({'id': reference, 'statut': 'REJETE', 'motif': str(e)})
            continue
        salarie = _salarie_identifie(identifiant)
        p = Pointage(salarie=salarie, identifiant=identifiant, horodatage=horodatage, mode=mode, terminal=terminal,
                     reference=reference, sens=sens or (sens_suivant(salarie, horodatage) if salarie else 'ENTREE'))
        if salarie is None:
            p.statut, p.anomalie = 'RECU', 'Identifiant inconnu : employé à rapprocher'
            p.save()
        else:
            _controler(p)
            compte['rapproches' if p.statut == 'RAPPROCHE' else 'anomalies'] += 1
        resultats.append({'id': reference, 'statut': p.statut, 'motif': p.anomalie})
    SynchronisationPointage.objects.create(terminal=terminal, detail='\n'.join(rejets), **compte)
    return {**compte, 'resultats': resultats}


def rapprocher_pointage(pointage, user=None, data=None):
    """Le service RH attribue à son employé un pointage dont l'identifiant n'a pas été reconnu ; il est alors contrôlé."""
    _exiger(pointage.statut == 'RECU', 'Ce pointage est déjà rapproché d\'un employé.')
    _exiger(user is None or gestionnaire(user), 'Le rapprochement d\'un pointage non identifié revient au service RH.')
    salarie = Tiers.objects.filter(type='SALARIE', pk=(data or {}).get('salarie') or 0).first()
    _exiger(salarie is not None, 'Choisissez l\'employé auquel rattacher ce pointage.')
    pointage.salarie = salarie
    _controler(pointage)
    journaliser(user, salarie, 'Pointage rapproché à la main', f'{pointage} — identifiant {pointage.identifiant}')
    return f'Pointage attribué à {salarie.nom}' + (f' — en anomalie : {pointage.anomalie}.' if pointage.anomalie else '.')


# ---------------------------------------------------------------- Soldes de congés (§ 7.2.4)

def _somme(mouvements):
    return (mouvements.aggregate(t=Sum('jours'))['t'] or ZERO).quantize(CENTIEME)


def solde(salarie, type_absence):
    """Jours acquis, pris et restants pour ce type de congé ; les demandes en attente réduisent le solde disponible."""
    mouvements = MouvementConge.objects.filter(salarie=salarie, type_absence=type_absence)
    acquis, pris = _somme(mouvements.exclude(nature='PRISE')), -_somme(mouvements.filter(nature='PRISE'))
    en_attente = _somme(DemandeAbsence.objects.filter(salarie=salarie, type_absence=type_absence,
                                                      statut__in=DemandeAbsence.EN_ATTENTE))
    return {'acquis': acquis, 'pris': pris, 'solde': acquis - pris, 'en_attente': en_attente,
            'disponible': acquis - pris - en_attente}


def periode_reference(jour):
    """Période de référence des congés qui contient ce jour ; elle s'ouvre le mois paramétré (janvier : l'année civile)."""
    premier = int(param('CONGES_MOIS_REFERENCE'))
    debut = date(jour.year if jour.month >= premier else jour.year - 1, premier, 1)
    return debut, ajouter_mois(debut, 12) - timedelta(days=1)


def _travail_effectif(salarie, debut, fin):
    """Jours ouvrables du mois, et ceux qui comptent comme du travail effectif pour ce salarié : il est sous contrat, et
    n'est pas dans une absence non assimilée (§ 7.2.4)."""
    feries = set(JourFerie.objects.filter(date__range=(debut, fin)).values_list('date', flat=True))
    ouvrables = [j for j in (debut + timedelta(days=i) for i in range((fin - debut).days + 1))
                 if j.weekday() != DIMANCHE and j not in feries]
    contrats = contrats_sur(salarie, debut, fin)
    absences = list(DemandeAbsence.objects.filter(salarie=salarie, statut='APPROUVEE', type_absence__assimile_travail=False,
                                                  date_debut__lte=fin, date_fin__gte=debut).values_list('date_debut', 'date_fin'))
    effectifs = [j for j in ouvrables if any(couvre(c, j) for c in contrats) and not any(d <= j <= f for d, f in absences)]
    return len(ouvrables), len(effectifs)


def _majoration(salarie, type_absence, debut):
    """Jours supplémentaires de l'année, dus le mois anniversaire de l'embauche : ancienneté et enfants à charge."""
    embauche = salarie.date_embauche
    if embauche is None or embauche.month != debut.month or debut.year <= embauche.year:
        return ZERO
    annees, jours, palier = debut.year - embauche.year, ZERO, ZERO
    for m in type_absence.majorations.all():
        if m.sexe and m.sexe != salarie.sexe:
            continue
        if m.critere == 'ANCIENNETE' and annees >= m.seuil:
            palier = max(palier, m.jours)
        elif m.critere == 'ENFANTS':
            jours += m.jours * max(salarie.enfants_a_charge - m.seuil, 0)
    return jours + palier


def _acquerir(salarie, type_absence, debut, fin, user):
    mouvements = MouvementConge.objects.filter(salarie=salarie, type_absence=type_absence)
    reprise = mouvements.filter(nature='INITIAL').order_by('-date').values_list('date', flat=True).first()
    if reprise is not None and reprise >= debut:      # le solde repris comprend déjà ce mois
        return 0
    commun = dict(salarie=salarie, type_absence=type_absence, mois=debut, saisi_par=user if getattr(user, 'pk', None) else None)
    report = type_absence.report_max
    if report is not None and debut == periode_reference(debut)[0] and not mouvements.filter(nature='EXPIRATION', mois=debut).exists():
        veille = debut - timedelta(days=1)            # les congés déjà posés au-delà consomment d'abord l'ancien solde
        reste = _somme(mouvements.filter(Q(date__lte=veille) | Q(nature='PRISE')))
        if reste > report:
            MouvementConge.objects.create(date=veille, nature='EXPIRATION', jours=report - reste,
                                          libelle=f'Report limité à {_jours(report)} jour(s)', **commun)
    if not type_absence.acquisition or mouvements.filter(nature='ACQUISITION', mois=debut).exists():
        return 0
    ouvrables, effectifs = _travail_effectif(salarie, debut, fin)
    jours = (type_absence.acquisition * effectifs / ouvrables).quantize(CENTIEME, ROUND_HALF_UP) if ouvrables else ZERO
    MouvementConge.objects.create(date=fin, nature='ACQUISITION', jours=jours,
                                  libelle=f'{effectifs} jour(s) de travail effectif sur {ouvrables} jours ouvrables', **commun)
    supplement = _majoration(salarie, type_absence, debut)
    if supplement:
        MouvementConge.objects.create(date=fin, nature='MAJORATION', jours=supplement,
                                      libelle='Ancienneté et charges de famille — date anniversaire de l\'embauche', **commun)
    return 1


@transaction.atomic
def acquerir_conges(mois, user=None):
    """Crédite l'acquisition du mois à chaque salarié sous contrat, au prorata de son travail effectif. Le mois
    anniversaire de l'embauche s'y ajoutent les jours supplémentaires d'ancienneté et de famille ; à l'ouverture d'une
    période de référence, le solde au-delà du report autorisé expire. Sans effet sur un mois déjà crédité."""
    debut, fin = mois.replace(day=1), fin_du_mois(mois)
    _exiger(fin < aujourd_hui(), f'{debut:%m/%Y} n\'est pas terminé : l\'acquisition se calcule sur le travail effectif du '
                                 'mois écoulé.')
    salaries = list(Tiers.objects.filter(pk__in=_sous_contrat(debut, fin).values('salarie')))
    credites = 0
    for type_absence in TypeAbsence.objects.filter(actif=True, solde=True).prefetch_related('majorations'):
        for salarie in salaries:
            credites += _acquerir(salarie, type_absence, debut, fin, user)
    return credites


def ajuster_solde(salarie, user=None, data=None):
    """Solde de reprise ou ajustement motivé d'un compte de congés : il revient au service RH."""
    data = data or {}
    _exiger(user is None or gestionnaire(user), 'Les soldes de congés sont tenus par le service RH.')
    type_absence = TypeAbsence.objects.filter(pk=data.get('type') or 0, solde=True).first()
    _exiger(type_absence is not None, 'Choisissez un type de congé géré en solde.')
    motif = (data.get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif de cet ajustement.')
    _exiger(data.get('date'), 'Indiquez la date d\'effet.')
    jours = Decimal(str(data.get('jours') or '0').replace(',', '.')).quantize(CENTIEME)
    _exiger(jours, 'Indiquez le nombre de jours, en plus ou en moins.')
    nature = 'INITIAL' if data.get('nature') == 'INITIAL' else 'AJUSTEMENT'
    MouvementConge.objects.create(salarie=salarie, type_absence=type_absence, date=date_saisie(data), nature=nature, jours=jours,
                                  libelle=motif[:200], saisi_par=user if getattr(user, 'pk', None) else None)
    journaliser(user, salarie, 'Solde de congé ajusté', f'{type_absence} : {jours:+} jour(s) — {motif}')
    return f'{type_absence} : solde de {_jours(solde(salarie, type_absence)["solde"])} jour(s).'


def conges_a_indemniser(salarie):
    """RG-7.2 — jours acquis et non pris, par type géré en solde : si le contrat prend fin, ils donnent lieu à une
    indemnité compensatrice."""
    restes = [(t, solde(salarie, t)['solde']) for t in TypeAbsence.objects.filter(solde=True)]
    return [(t, n) for t, n in restes if n > 0]


# ---------------------------------------------------------------- Demandes de congé, de permission et d'absence (§ 7.2.5)

OUVERTES = DemandeAbsence.EN_ATTENTE + ('APPROUVEE',)


def _sienne(demande, user):
    return user is not None and demande.salarie.utilisateur_id == user.pk


def _auteur(user):
    return user if getattr(user, 'pk', None) else None


def _mois_a_acquerir(salarie, type_absence, fin):
    """Mois restant à créditer d'ici la fin de la période de référence."""
    mouvements = MouvementConge.objects.filter(salarie=salarie, type_absence=type_absence)
    credites = [d for d in (mouvements.filter(nature='ACQUISITION').order_by('-mois').values_list('mois', flat=True).first(),
                            mouvements.filter(nature='INITIAL').order_by('-date').values_list('date', flat=True).first()) if d]
    premier = ajouter_mois(max(credites).replace(day=1), 1) if credites else aujourd_hui().replace(day=1)
    return max((fin.year - premier.year) * 12 + fin.month - premier.month + 1, 0)


def _tranche_preservee(demande, restant, autres):
    """RG-7.2 — un congé plus court que la tranche continue n'est accepté que si cette tranche est déjà posée dans la
    période de référence, ou reste possible avec le solde restant et les jours encore à acquérir d'ici sa clôture."""
    t = demande.type_absence
    if not t.tranche_continue or demande.duree_calendaire() >= t.tranche_continue:
        return True
    debut, fin = periode_reference(demande.date_debut)
    if any(d.duree_calendaire() >= t.tranche_continue
           for d in autres.filter(type_absence=t, date_debut__range=(debut, fin))):
        return True
    n = t.tranche_continue                           # quatorze jours consécutifs : douze jours ouvrables, dix jours ouvrés
    reserve = {'CALENDAIRES': n, 'OUVRABLES': n - n // 7, 'OUVRES': n - 2 * (n // 7)}[t.decompte]
    return restant + t.acquisition * _mois_a_acquerir(demande.salarie, t, fin) >= reserve


def _controler_demande(demande):
    """Règles vérifiées au dépôt de la demande puis à chaque décision : la situation a pu changer entre-temps."""
    t, salarie = demande.type_absence, demande.salarie
    _exiger(contrat_au(salarie, demande.date_debut) is not None,
            f'{salarie.nom} n\'a pas de contrat en vigueur le {demande.date_debut:%d/%m/%Y}.')
    demande.jours = len(jours_decomptes(salarie, t, demande.date_debut, demande.date_fin))
    _exiger(demande.jours > 0, 'Cette période ne compte aucun jour à décompter.')
    _exiger(not t.duree_max or demande.jours <= t.duree_max, f'« {t} » : {t.duree_max} jours au plus par demande.')
    autres = DemandeAbsence.objects.filter(salarie=salarie, statut__in=OUVERTES).exclude(pk=demande.pk)
    conflit = autres.filter(date_debut__lte=demande.date_fin, date_fin__gte=demande.date_debut).first()
    if conflit is not None:
        raise ErreurMetier(f'Cette période chevauche la demande {conflit.numero} ({conflit.type_absence}, du '
                           f'{conflit.date_debut:%d/%m/%Y} au {conflit.date_fin:%d/%m/%Y}).')
    mission = missions_sur(salarie, demande.date_debut, demande.date_fin).first()
    if mission is not None:
        raise ErreurMetier(f'{salarie.nom} est en mission du {mission.date_debut:%d/%m/%Y} au '
                           f'{mission.date_retour or mission.date_fin:%d/%m/%Y} (ordre {mission.numero}).')
    if t.anciennete_minimale:
        mois = anciennete(salarie, demande.date_debut)
        _exiger(mois >= t.anciennete_minimale,
                f'« {t} » se prend après {t.anciennete_minimale} mois de travail effectif (RG-7.2) : {salarie.nom} en '
                f'comptera {mois} le {demande.date_debut:%d/%m/%Y}.')
    if t.solde:
        disponible = solde(salarie, t)['disponible'] + (demande.jours if demande.statut in DemandeAbsence.EN_ATTENTE else 0)
        _exiger(demande.jours <= disponible,
                f'Solde insuffisant : {_jours(disponible)} jour(s) disponible(s) pour {_jours(demande.jours)} demandé(s).')
        _exiger(_tranche_preservee(demande, disponible - demande.jours, autres),
                f'Ce fractionnement ne laisserait plus de quoi prendre la tranche continue de {t.tranche_continue} jours '
                'consécutifs exigée dans la période de référence (RG-7.2).')
    echeance = demande.justificatif_attendu()
    if echeance is not None and aujourd_hui() > echeance:
        _exiger(demande.justificatif_fourni(),
                f'Le justificatif devait être transmis au plus tard le {echeance:%d/%m/%Y} : joignez-le à la demande.')
    _exiger_feuilles_ouvertes(demande)                # un mois transmis à la paie ne reçoit plus d'absence


def _maintiens(demande):
    """Part du salaire maintenue pour chaque jour décompté : [(date, %)]. C'est ce que lira la paie (§ 7.2.3, RG-7.3)."""
    t, salarie = demande.type_absence, demande.salarie
    jours = jours_decomptes(salarie, t, demande.date_debut, demande.date_fin)
    approuves = JourAbsence.objects.filter(demande__salarie=salarie, demande__statut='APPROUVEE').exclude(demande=demande)
    if t.traitement == 'RETENUE':
        return [(j, 0) for j in jours]
    if t.traitement == 'PARTIEL':
        return [(j, t.taux_maintien) for j in jours]
    deja = {}                                        # jours déjà indemnisés dans l'année civile, par taux

    def compteur(annee, source):
        if annee not in deja:
            deja[annee] = {100: 0, 50: 0}
            for taux in source.filter(date__year=annee, maintien__gt=0).values_list('maintien', flat=True):
                deja[annee][taux] = deja[annee].get(taux, 0) + 1
        return deja[annee]
    if t.traitement == 'MALADIE':
        palier = BaremeMaladie.objects.filter(anciennete__lte=anciennete(salarie, demande.date_debut)).order_by('-anciennete').first()
        plein, demi = (palier.jours_plein, palier.jours_demi) if palier else (0, 0)
        maladies, maintiens = approuves.filter(demande__type_absence__traitement='MALADIE'), []
        for j in jours:
            c = compteur(j.year, maladies)
            taux = 100 if c[100] < plein else 50 if c[50] < demi else 0
            c[taux] = c.get(taux, 0) + 1
            maintiens.append((j, taux))
        return maintiens
    if not t.plafonne:
        return [(j, 100) for j in jours]
    plafond, permissions, maintiens = int(param('PERMISSIONS_JOURS_REMUNERES_AN')), approuves.filter(demande__type_absence__plafonne=True), []
    for j in jours:
        c = compteur(j.year, permissions)
        taux = 100 if c[100] < plafond else 0
        c[taux] = c.get(taux, 0) + 1
        maintiens.append((j, taux))
    return maintiens


def _feuilles(demande):
    return FeuillePointage.objects.filter(salarie=demande.salarie, mois__gte=demande.date_debut.replace(day=1),
                                          mois__lte=demande.date_fin)


def _exiger_feuilles_ouvertes(demande):
    validee = _feuilles(demande).filter(statut='VALIDE').first()
    if validee is not None:
        raise ErreurMetier(f'La feuille de pointage de {validee.mois:%m/%Y} est validée et transmise à la paie : '
                           'rouvrez-la d\'abord.')


def _reconsolider(demande):
    for feuille in _feuilles(demande).exclude(statut='VALIDE'):
        consolider(feuille)


def _appliquer(demande, user):
    """Effets de l'approbation : le solde est débité, le planning bloqué, la paie alimentée."""
    t = demande.type_absence
    JourAbsence.objects.bulk_create([JourAbsence(demande=demande, date=j, maintien=taux) for j, taux in _maintiens(demande)])
    if t.solde:
        MouvementConge.objects.create(salarie=demande.salarie, type_absence=t, date=demande.date_debut, nature='PRISE',
                                      jours=-demande.jours, demande=demande, saisi_par=_auteur(user),
                                      libelle=f'{demande.numero} — du {demande.date_debut:%d/%m/%Y} au {demande.date_fin:%d/%m/%Y}')
    _reconsolider(demande)


@transaction.atomic
def soumettre_demande(demande, user=None, data=None):
    """Le collaborateur dépose sa demande ; le service RH saisit pour le compte d'un salarié, et constate les absences."""
    _exiger(demande.statut == 'BROUILLON', 'Cette demande a déjà été déposée.')
    t = demande.type_absence
    pour_autrui = user is not None and not _sienne(demande, user)
    _exiger(not pour_autrui or gestionnaire(user),
            'Chacun dépose ses propres demandes ; le service RH saisit pour le compte d\'un salarié.')
    _exiger(not t.reserve_rh or user is None or (pour_autrui and gestionnaire(user)),
            f'« {t} » ne se demande pas : elle est constatée par le service RH.')
    _valider(demande)
    _controler_demande(demande)
    demande.date_soumission, demande.saisie_par = aujourd_hui(), _auteur(user)
    demande.hors_delai = bool(t.prevenance) and (demande.date_debut - demande.date_soumission).days < t.prevenance
    _exiger(not demande.hors_delai or demande.justificatif_fourni(),
            f'Le délai de prévenance de {t.prevenance} jours n\'est pas respecté : joignez une pièce qui justifie cette '
            'demande tardive.')
    constat = t.circuit == 'RH' and pour_autrui     # saisie par le service RH lui-même : elle vaut décision
    demande.statut = 'APPROUVEE' if constat else 'VALIDATION_RH' if t.circuit == 'RH' else 'SOUMISE'
    if constat:
        demande.valideur_rh = user
    demande.save()                                    # avant les effets : la feuille de pointage relit la demande
    if constat:
        _appliquer(demande, user)
    journaliser(user, demande, 'Enregistrement par le service RH' if constat else 'Dépôt')
    return f'Demande {demande.numero} {"enregistrée" if constat else "déposée"} : {_jours(demande.jours)} jour(s).'


def _decide(demande, user):
    """Qui décide à cette étape : le responsable hiérarchique d'abord, le service RH ensuite — jamais pour soi-même."""
    if user is None:
        return True
    if demande.statut == 'SOUMISE':
        return approuve_pour(demande.salarie, user)
    return gestionnaire(user) and not _sienne(demande, user)


def _exiger_decideur(demande, user):
    _exiger(demande.statut in DemandeAbsence.EN_ATTENTE, 'Cette demande n\'attend pas de décision.')
    _exiger(_decide(demande, user), f'La décision revient au responsable hiérarchique de {demande.salarie.nom}.'
            if demande.statut == 'SOUMISE' else 'La validation revient au service RH — jamais pour sa propre demande.')


@transaction.atomic
def approuver_demande(demande, user=None, data=None):
    _exiger_decideur(demande, user)
    _controler_demande(demande)
    if demande.statut == 'SOUMISE':
        demande.approbateur = _auteur(user)
        suite = 'VALIDATION_RH' if demande.type_absence.circuit == 'RESPONSABLE_RH' else 'APPROUVEE'
    else:
        demande.valideur_rh, suite = _auteur(user), 'APPROUVEE'
    demande.statut = suite
    demande.save()                                    # avant les effets : la feuille de pointage relit la demande
    if suite == 'APPROUVEE':
        _appliquer(demande, user)
    journaliser(user, demande, 'Approbation' if suite == 'APPROUVEE' else 'Accord du responsable')
    return f'Demande {demande.numero} approuvée.' if suite == 'APPROUVEE' else \
        f'Demande {demande.numero} transmise au service RH pour validation.'


def refuser_demande(demande, user=None, data=None):
    _exiger_decideur(demande, user)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif du refus.')
    demande.statut, demande.motif_refus = 'REFUSEE', motif[:200]
    demande.save()
    journaliser(user, demande, 'Refus', motif)
    return f'Demande {demande.numero} refusée.'


@transaction.atomic
def annuler_demande(demande, user=None, data=None):
    """En attente, le demandeur retire sa demande ; approuvée, seul le service RH l'annule — solde et planning sont rendus."""
    _exiger(demande.statut in OUVERTES, 'Cette demande ne peut plus être annulée.')
    if demande.statut == 'APPROUVEE':
        _exiger(user is None or gestionnaire(user), 'Une demande approuvée est annulée par le service RH.')
        _exiger_feuilles_ouvertes(demande)
        demande.journees.all().delete()
        demande.mouvements.all().delete()
    else:
        _exiger(user is None or _sienne(demande, user) or gestionnaire(user),
                'Seuls le demandeur et le service RH retirent une demande en attente.')
    demande.statut = 'ANNULEE'
    demande.save()
    _reconsolider(demande)
    journaliser(user, demande, 'Annulation')
    return f'Demande {demande.numero} annulée.'


# ---------------------------------------------------------------- Périmètre de chacun (§ 0.3) et régularisation

def suivis(user):
    """Salariés dont l'utilisateur voit les temps et les demandes : tous pour le service RH ; sinon lui-même et ceux
    qu'il encadre, à tous les niveaux."""
    salaries = Tiers.objects.filter(type='SALARIE')
    if gestionnaire(user):
        return salaries
    moi = fiche(user)
    return salaries.filter(pk__in=perimetre(user) | ({moi.pk} if moi else set()))


def encadre(user):
    """Service RH ou responsable d'au moins un salarié : il accède aux états d'équipe (gardé le temps de la requête)."""
    if not hasattr(user, '_encadre'):
        user._encadre = gestionnaire(user) or bool(perimetre(user))
    return user._encadre


def demandes_visibles(user):
    """Ses propres demandes, et celles déposées par les salariés qu'il encadre : un brouillon reste à son auteur."""
    demandes = DemandeAbsence.objects.all()
    if gestionnaire(user):
        return demandes
    moi = fiche(user)
    return demandes.filter(Q(salarie__in=perimetre(user)) & ~Q(statut='BROUILLON') | Q(salarie_id=moi.pk if moi else 0))


def regulariser(feuille, user=None, data=None):
    """Écran 7.2.1 — le responsable hiérarchique ou le service RH saisit un pointage oublié ; la feuille est recalculée."""
    data = data or {}
    salarie = feuille.salarie
    _exiger(user is None or (suit(salarie, user) and salarie.utilisateur_id != user.pk),
            'La régularisation revient au responsable hiérarchique ou au service RH, jamais à l\'intéressé.')
    try:
        jour, heure = date.fromisoformat(data.get('date') or ''), time.fromisoformat(data.get('heure') or '')
    except ValueError:
        raise ErreurMetier('Indiquez la date et l\'heure du pointage (HH:MM).')
    _exiger(feuille.mois <= jour <= fin_du_mois(feuille.mois) + timedelta(days=1),
            f'Ce pointage n\'appartient pas au mois de la feuille ({feuille.mois:%m/%Y}).')
    pointage = pointer(salarie, timezone.make_aware(datetime.combine(jour, heure)), data.get('sens'), user=user,
                       motif=data.get('motif') or '')
    consolider(feuille)
    return f'Pointage enregistré mais mis en anomalie : {pointage.anomalie}.' if pointage.anomalie else \
        'Pointage enregistré ; la feuille est recalculée.'


def duree_en_mois(mois):
    """« 2 ans et 10 mois », « 8 mois », « 1 an »."""
    annees, reste = divmod(mois, 12)
    parts = ([f'{annees} an{"s" if annees > 1 else ""}'] if annees else []) + ([f'{reste} mois'] if reste or not annees else [])
    return ' et '.join(parts)


def situation(salarie):
    """Ce que montrent la fiche employé et l'espace personnel : contrat du jour, ancienneté, soldes de congés."""
    ce_jour = aujourd_hui()
    types, lignes = soldes([salarie])
    mois = anciennete(salarie, ce_jour)
    return {'contrat': contrat_au(salarie, ce_jour), 'anciennete': mois, 'anciennete_texte': duree_en_mois(mois),
            'soldes': list(zip(types, lignes[0]['soldes'])),
            'a_indemniser': [] if Contrat.objects.filter(salarie=salarie, statut='ACTIF').exists() else conges_a_indemniser(salarie)}


# ---------------------------------------------------------------- États (§ 7.2.7)

def _sous_contrat(debut, fin):
    """Contrats en vigueur à un moment de la période."""
    return Contrat.objects.exclude(statut='BROUILLON').filter(date_debut__lte=fin) \
        .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=debut))


def services_du_personnel():
    return sorted(set(Poste.objects.filter(actif=True).exclude(service='').values_list('service', flat=True)))


def equipe_du_mois(user, mois, site=None, service=''):
    """Salariés que l'utilisateur suit et qui sont sous contrat dans le mois, au besoin pour un site ou un service."""
    contrats = _sous_contrat(mois.replace(day=1), fin_du_mois(mois))
    if site is not None:
        contrats = contrats.filter(usine=site)
    if service:
        contrats = contrats.filter(poste__service=service)
    return suivis(user).filter(actif=True, pk__in=contrats.values('salarie')).order_by('nom')


def suivi_des_temps(salaries, mois, site=None):
    """Feuilles de pointage du mois par employé, avec leurs écarts et leurs anomalies à régulariser."""
    debut, fin = mois.replace(day=1), fin_du_mois(mois)
    contrats = {c.salarie_id: c for c in _sous_contrat(debut, fin).filter(salarie__in=salaries)
                .select_related('poste', 'usine').order_by('date_debut', 'id')}      # le plus récent du mois l'emporte
    feuilles = avec_totaux(FeuillePointage.objects.filter(mois=debut, salarie__in=salaries).select_related('salarie')) \
        .order_by('salarie__nom')
    lignes = [{'feuille': f, 'contrat': contrats.get(f.salarie_id), 'theoriques': f.heures_theoriques(),
               'travaillees': f.heures_travaillees(), 'sup': f.heures_sup(), 'retard': f.retards(), 'anomalies': f.anomalies(),
               'absences': f.jours_absence()} for f in feuilles]
    if site is not None:
        lignes = [l for l in lignes if l['contrat'] is not None and l['contrat'].usine_id == site.pk]
    return {'lignes': lignes, 'totaux': {cle: sum(l[cle] for l in lignes) for cle in ('theoriques', 'travaillees', 'sup', 'anomalies')}}


def registre_absences(debut, fin, famille=None):
    """Registre des absences approuvées sur la période : motif, durée dans la période, maintien du salaire, justificatif."""
    demandes = DemandeAbsence.objects.filter(statut='APPROUVEE', date_debut__lte=fin, date_fin__gte=debut) \
        .select_related('salarie', 'type_absence').order_by('date_debut', 'salarie__nom')
    if famille:
        demandes = demandes.filter(type_absence__famille=famille)
    demandes = list(demandes)
    justifiees = set(PieceJointe.objects.filter(objet_type=DemandeAbsence._meta.label, objet_id__in=[d.pk for d in demandes])
                     .values_list('objet_id', flat=True))
    jours = {}
    for demande, taux in JourAbsence.objects.filter(demande__in=demandes, date__range=(debut, fin)).values_list('demande', 'maintien'):
        jours.setdefault(demande, {})
        jours[demande][taux] = jours[demande].get(taux, 0) + 1
    return [{'demande': d, 'jours': sum(jours.get(d.pk, {}).values()), 'maintien': jours.get(d.pk, {}),
             'justificatif': d.pk in justifiees} for d in demandes]


def types_en_solde():
    return list(TypeAbsence.objects.filter(solde=True, actif=True))


def soldes(salaries):
    """Soldes de congés par employé et par type : jours acquis, pris, restants, et en attente de décision."""
    types, salaries = types_en_solde(), list(salaries)

    def totaux(lignes):
        return {(l['salarie'], l['type_absence']): l['t'] for l in lignes.values('salarie', 'type_absence').annotate(t=Sum('jours'))}
    mouvements = MouvementConge.objects.filter(salarie__in=salaries)
    acquis, pris = totaux(mouvements.exclude(nature='PRISE')), totaux(mouvements.filter(nature='PRISE'))
    attente = totaux(DemandeAbsence.objects.filter(salarie__in=salaries, statut__in=DemandeAbsence.EN_ATTENTE))

    def un(salarie, type_absence):
        cle = (salarie.pk, type_absence.pk)
        a, p, e = ((source.get(cle) or ZERO).quantize(CENTIEME) for source in (acquis, pris, attente))
        return {'acquis': a, 'pris': -p, 'solde': a + p, 'en_attente': e, 'disponible': a + p - e}
    return types, [{'salarie': salarie, 'soldes': [un(salarie, t) for t in types]} for salarie in salaries]


def calendrier(salaries, mois):
    """Calendrier de présence : pour chaque salarié et chaque jour du mois, travail, repos, jour férié, absence approuvée
    ou demande en attente — et le nombre d'absents par jour, pour anticiper les chevauchements."""
    debut, fin = mois.replace(day=1), fin_du_mois(mois)
    jours, salaries = [debut + timedelta(days=i) for i in range((fin - debut).days + 1)], list(salaries)
    feries = dict(JourFerie.objects.filter(date__range=(debut, fin)).values_list('date', 'libelle'))
    contrats, demandes, plages = {}, {}, {}
    for c in Contrat.objects.filter(salarie__in=salaries, date_debut__lte=fin).exclude(statut='BROUILLON') \
            .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=debut)).order_by('-date_debut', '-id'):
        contrats.setdefault(c.salarie_id, []).append(c)
    for horaire, jour in PlageHoraire.objects.values_list('horaire', 'jour'):
        plages.setdefault(horaire, set()).add(jour)
    for d in DemandeAbsence.objects.filter(salarie__in=salaries, statut__in=OUVERTES, date_debut__lte=fin, date_fin__gte=debut) \
            .select_related('type_absence'):
        demandes.setdefault(d.salarie_id, []).append(d)
    missions = {}
    for m in OrdreMission.objects.filter(missionnaire__in=salaries, statut__in=OrdreMission.EN_COURS, date_debut__lte=fin):
        missions.setdefault(m.missionnaire_id, []).append((m.date_debut, m.date_retour or m.date_fin))

    def case(salarie, jour):
        contrat = next((c for c in contrats.get(salarie.pk, ()) if couvre(c, jour)), None)
        demande = next((d for d in demandes.get(salarie.pk, ()) if d.date_debut <= jour <= d.date_fin), None)
        if contrat is None:
            etat = 'HORS'
        elif jour in feries:
            etat = 'FERIE'
        elif jour.weekday() not in (plages.get(contrat.horaire_id, ()) if contrat.horaire_id else range(5)):
            etat = 'REPOS'
        elif demande is not None:
            etat = 'ABSENCE' if demande.statut == 'APPROUVEE' else 'DEMANDE'
        elif any(depart <= jour <= retour for depart, retour in missions.get(salarie.pk, ())):
            etat = 'MISSION'
        else:
            etat = 'TRAVAIL'
        return {'jour': jour, 'etat': etat, 'demande': demande if etat in ('ABSENCE', 'DEMANDE') else None}
    lignes = []
    for salarie in salaries:
        cases = [case(salarie, jour) for jour in jours]
        lignes.append({'salarie': salarie, 'cases': cases, 'absences': sum(c['demande'] is not None for c in cases)})
    return {'jours': jours, 'feries': feries, 'lignes': lignes,
            'absents': [sum(ligne['cases'][i]['demande'] is not None for ligne in lignes) for i in range(len(jours))]}


def justificatifs_en_retard():
    """Demandes déposées ou approuvées dont le justificatif n'est pas arrivé dans le délai du type."""
    ce_jour = aujourd_hui()
    return [d for d in DemandeAbsence.objects.filter(statut__in=OUVERTES, type_absence__justificatif=True)
            .select_related('salarie', 'type_absence')
            if d.justificatif_attendu() < ce_jour and not d.justificatif_fourni()]


def taches(user):
    """Ce qui attend une décision de l'utilisateur : [(libellé, nombre, adresse)] pour sa page d'accueil."""
    from django.urls import reverse
    rh, miens = gestionnaire(user), suivis(user).exclude(utilisateur=user)
    demandes, pointages, feuilles = (reverse('liste', args=[slug]) for slug in ('demandes-absence', 'pointages',
                                                                               'feuilles-pointage'))
    en_attente = DemandeAbsence.objects.filter(statut__in=DemandeAbsence.EN_ATTENTE).select_related('salarie__responsable')
    liste = [('Demandes de congé ou d\'absence à approuver',
              sum(_decide(d, user) for d in en_attente.filter(statut='SOUMISE', salarie__in=miens)), f'{demandes}?statut=SOUMISE'),
             ('Pointages en anomalie à arbitrer', Pointage.objects.filter(statut='ANOMALIE', salarie__in=miens).count(),
              f'{pointages}?statut=ANOMALIE'),
             ('Feuilles de pointage à contrôler',
              FeuillePointage.objects.filter(statut='BRUT', salarie__in=miens, mois__lt=aujourd_hui().replace(day=1)).count(),
              f'{feuilles}?statut=BRUT')]
    if rh:
        liste += [('Demandes de congé ou d\'absence à valider',
                   sum(_decide(d, user) for d in en_attente.filter(statut='VALIDATION_RH')), f'{demandes}?statut=VALIDATION_RH'),
                  ('Pointages à rapprocher d\'un employé', Pointage.objects.filter(statut='RECU').count(), f'{pointages}?statut=RECU'),
                  ('Feuilles de pointage à valider', FeuillePointage.objects.filter(statut='CONTROLE').count(),
                   f'{feuilles}?statut=CONTROLE'),
                  ('Justificatifs d\'absence en retard', len(justificatifs_en_retard()), f'{demandes}?statut=APPROUVEE'),
                  ('Contrats à durée déterminée arrivant à terme',       # dans les trente jours, ou échus sans avoir été terminés
                   Contrat.objects.filter(statut='ACTIF', type='CDD', date_fin__lte=aujourd_hui() + timedelta(days=30)).count(),
                   reverse('liste', args=['contrats-travail']) + '?statut=ACTIF&type=CDD')]
    return liste
