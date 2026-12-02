"""Calcul de la paie (§ 7.3) : barèmes, données du mois, bulletins, validation."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Count, Q, Sum

from core.crud import a_role, initiale
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.hierarchie import fiche, gestionnaire
from core.models import (ZERO, CompteTresorerie, ErreurMetier, Tiers, arrondi, code_devise_societe, compte_regle, date_saisie,
                         devise_societe, ecrire, journal_regle, journaliser, lettrer, lettrer_solde, montant_affiche,
                         mouvement_tresorerie, param)
from core.models import comptabiliser as ecrire_selon_regle
from . import services as s
from .formules import DONNEES_PAIE, ErreurFormule, evaluer, noms
from .models import (Acompte, BaremeImpot, Bulletin, ElementPaie, FeuillePointage, JourAbsence, LigneBulletin,
                     MouvementConge, PeriodePaie, ReductionFamille, RubriquePaie, StructurePaie, TrancheImpot, contrats_sur,
                     couvre, jours_decomptes)

COMPTABLES = [COMPTA, ADMIN]

CENTIME = Decimal('0.01')


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _texte(valeur):
    """Une donnée du mois telle qu'elle est gardée avec le bulletin : 4 — 157.5 — 0.516129."""
    return f'{Decimal(valeur).quantize(Decimal("0.000001")).normalize():f}'


def impot_par_tranches(base, tranches):
    """Impôt progressif : chaque tranche de la base est imposée à son taux. `tranches` : [(plancher, taux en %)]."""
    tranches = sorted((Decimal(plancher), Decimal(taux)) for plancher, taux in tranches)
    impot = ZERO
    for i, (plancher, taux) in enumerate(tranches):
        plafond = tranches[i + 1][0] if i + 1 < len(tranches) else None
        impot += max((base if plafond is None else min(base, plafond)) - plancher, ZERO) * taux / 100
    return impot


def parts_fiscales(situation, enfants, seul=Decimal('1'), marie=Decimal('2'), par_enfant=Decimal('0.5'), maximum=Decimal('5')):
    """Nombre de parts pour la réduction d'impôt pour charges de famille : une part pour une personne seule, deux pour
    un couple marié — et pour un veuf ou une veuve qui a des enfants à charge —, une demi-part par enfant, cinq au plus.
    Un parent seul compte une part et une demi-part par enfant."""
    en_couple = situation == 'MARIE' or (situation == 'VEUF' and enfants)
    return min((marie if en_couple else seul) + par_enfant * enfants, maximum)


def heures_sup_par_rang(jours, seuil):
    """Heures supplémentaires du mois par rang : (premier rang, second rang, jours de repos et fériés).
    `jours` : [(date, nature de la journée, heures supplémentaires)] ; le seuil s'apprécie par semaine civile."""
    semaines, repos = {}, ZERO
    for jour, nature, heures in jours:
        if nature in ('REPOS', 'FERIE'):
            repos += heures
        else:
            semaine = jour.isocalendar()[:2]
            semaines[semaine] = semaines.get(semaine, ZERO) + heures
    premier = sum((min(h, seuil) for h in semaines.values()), ZERO)
    return premier, sum(semaines.values(), ZERO) - premier, repos


# ---------------------------------------------------------------- Données du mois

def contrat_du_mois(salarie, mois):
    """Contrat qui porte la paie du mois : le plus récent en vigueur dans le mois."""
    return next(iter(contrats_sur(salarie, mois, s.fin_du_mois(mois))), None)


def structure_de(contrat):
    """Structure de paie que le contrat désigne ; à défaut, la structure par défaut de son mode de rémunération."""
    return contrat.structure or StructurePaie.objects.filter(mode=contrat.mode_remuneration, par_defaut=True, actif=True).first()


def bareme_au(jour):
    return BaremeImpot.objects.filter(date_effet__lte=jour).order_by('-date_effet').first()


def _sortie(salarie, contrat, fin):
    """Date de sortie si le salarié quitte l'entreprise dans le mois : son contrat finit sans être suivi d'un autre (un
    avenant prend la suite du contrat qu'il modifie)."""
    if contrat.date_fin is None or contrat.date_fin > fin:
        return None
    return None if s.contrat_au(salarie, contrat.date_fin + timedelta(days=1)) is not None else contrat.date_fin


def donnees_du_mois(salarie, contrat, mois, user=None):
    """Données sur lesquelles s'appuient les rubriques (voir formules.DONNEES_PAIE) : contrat, présence, pointage validé,
    absences et congés approuvés, ancienneté, situation de famille."""
    debut, fin = mois, s.fin_du_mois(mois)
    jours = [debut + timedelta(days=i) for i in range((fin - debut).days + 1)]
    contrats = contrats_sur(salarie, debut, fin)
    presents = [j for j in jours if any(couvre(c, j) for c in contrats)]
    heures_mensuelles = param('PAIE_HEURES_MENSUELLES')
    mensuel = contrat.mode_remuneration == 'MENSUEL'
    d = {nom: ZERO for nom in ('PART_CONGES', 'PART_NON_PAYEE', 'JOURS_CONGES', 'JOURS_NON_PAYES', 'HEURES_THEORIQUES',
                               'HEURES_TRAVAILLEES', 'HEURES_NORMALES', 'HS_RANG1', 'HS_RANG2', 'HS_REPOS', 'HEURES_FERIEES',
                               'HEURES_ABSENCE_PAYEES', 'HEURES_MISSION', 'JOURS_CONGES_DUS')}
    d['HEURES_MENSUELLES'] = heures_mensuelles
    d['SALAIRE_MENSUEL'] = contrat.salaire_base if mensuel else contrat.salaire_base * heures_mensuelles
    d['TAUX_HORAIRE'] = contrat.salaire_base / heures_mensuelles if mensuel else contrat.salaire_base
    d['SALAIRE_JOURNALIER'] = d['SALAIRE_MENSUEL'] / param('PAIE_JOURS_OUVRABLES_MOIS')
    d['PRORATA'] = Decimal(len(presents)) / len(jours)
    horaire = contrat.horaire
    # Absences et congés approuvés : chaque jour décompté pèse 1 / (jours de même décompte dans le mois).
    unites = {}
    # Seule une demande approuvée a des jours décomptés ; son annulation les retire.
    for journee in JourAbsence.objects.filter(demande__salarie=salarie, date__range=(debut, fin)) \
            .select_related('demande__type_absence'):
        type_absence, maintenu = journee.demande.type_absence, Decimal(journee.maintien) / 100
        if type_absence.decompte not in unites:
            unites[type_absence.decompte] = len(jours_decomptes(salarie, type_absence, debut, fin))
        poids = 1 / Decimal(unites[type_absence.decompte])
        if type_absence.famille == 'CONGE' and type_absence.solde and maintenu == 1:
            d['PART_CONGES'] += poids                # congé payé : son absence et son indemnité s'annulent sur le bulletin
            d['JOURS_CONGES'] += 1
        else:
            d['PART_NON_PAYEE'] += (1 - maintenu) * poids
            d['JOURS_NON_PAYES'] += 1 - maintenu
        plage = horaire.plage(journee.date) if horaire is not None else None
        if plage is not None:
            d['HEURES_ABSENCE_PAYEES'] += plage.heures() * maintenu
    if horaire is not None:                           # soumis au pointage : seule une feuille validée va en paie (RG-7.1)
        feuille = FeuillePointage.objects.filter(salarie=salarie, mois=debut).first()
        _exiger(feuille is not None and feuille.statut == 'VALIDE',
                f'{salarie.nom} : la feuille de pointage de {debut:%m/%Y} n\'est pas validée (RG-7.1).')
        journees = list(feuille.jours.all())
        d['HEURES_THEORIQUES'] = sum((j.heures_theoriques for j in journees), ZERO)
        d['HEURES_TRAVAILLEES'] = sum((j.heures_travaillees for j in journees), ZERO)
        d['HS_RANG1'], d['HS_RANG2'], d['HS_REPOS'] = heures_sup_par_rang(
            [(j.date, j.nature, j.heures_sup) for j in journees if j.heures_sup], param('PAIE_HS_RANG1_HEURES'))
        d['HEURES_NORMALES'] = d['HEURES_TRAVAILLEES'] - d['HS_RANG1'] - d['HS_RANG2'] - d['HS_REPOS']
        # En mission, on ne pointe pas : l'horaire du jour tient lieu d'heures travaillées (§ 7.2.6).
        d['HEURES_MISSION'] = sum((j.heures_theoriques for j in journees if j.nature == 'MISSION' and not j.heures_travaillees),
                                  ZERO)
        # Jours fériés chômés : ceux de la feuille où le salarié était sous contrat et aurait travaillé selon son horaire.
        d['HEURES_FERIEES'] = sum((horaire.plage(j.date).heures() for j in journees
                                   if j.nature == 'FERIE' and j.date in presents and horaire.plage(j.date)), ZERO)
    sortie = _sortie(salarie, contrat, fin)
    reference = sortie or presents[-1]
    d['ANCIENNETE_MOIS'] = Decimal(s.anciennete(salarie, reference))
    d['ANCIENNETE_ANNEES'] = d['ANCIENNETE_MOIS'] // 12
    d['ENFANTS'] = Decimal(salarie.enfants_a_charge)
    d['PARTS'] = parts_fiscales(salarie.situation_matrimoniale, salarie.enfants_a_charge, param('ITS_PARTS_SEUL'),
                                param('ITS_PARTS_MARIE'), param('ITS_PART_ENFANT'), param('ITS_PARTS_MAX'))
    if sortie is not None:                            # RG-7.2 : le mois de sortie est acquis, puis le solde est indemnisé
        for type_absence in s.types_en_solde():
            s._acquerir(salarie, type_absence, debut, fin, user)
        d['JOURS_CONGES_DUS'] = sum((n for _, n in s.conges_a_indemniser(salarie)), ZERO)
    return d


# ---------------------------------------------------------------- Bulletin (écran 7.3)

def _fonctions(mois):
    """Fonctions de paie mises à la disposition des formules : le barème de l'impôt en vigueur au début du mois."""
    bareme = bareme_au(mois)
    tranches = list(bareme.tranches.values_list('plancher', 'taux')) if bareme else []
    reductions = sorted(bareme.reductions.values_list('parts', 'montant')) if bareme else []

    def ricf(parts):
        return next((montant for palier, montant in reversed(reductions) if palier <= parts), ZERO)
    return {'ITS': lambda base: impot_par_tranches(base, tranches), 'RICF': ricf}


def elements_du_mois(mois):
    """Éléments individuels qui entrent dans la paie de ce mois : indemnités, primes, acomptes et autres retenues."""
    return ElementPaie.objects.filter(mois_debut__lte=mois).filter(Q(mois_fin__isnull=True) | Q(mois_fin__gte=mois)) \
        .select_related('salarie', 'rubrique')


def _elements(salarie, mois):
    """Montants saisis pour ce salarié et ce mois, par rubrique."""
    lignes = elements_du_mois(mois).filter(salarie=salarie).order_by().values('rubrique').annotate(t=Sum('montant'))
    return {l['rubrique']: l['t'] for l in lignes}


def _exiger_ouverte(periode):
    """Seule une paie en préparation se calcule : soumise, elle attend la direction ; validée, elle est figée."""
    _exiger(periode.statut != 'SOUMISE', f'{periode} est soumise à la direction : renvoyez-la en préparation pour la recalculer.')
    _exiger(periode.statut == 'OUVERTE', f'{periode} est validée : ses bulletins ne se recalculent plus (RG-7.4).')


def _calcul(periode, salarie, user=None):
    """Bulletin du salarié pour la période, sans rien enregistrer : contrat, structure, données du mois, lignes, totaux.
    Chaque rubrique de sa structure est évaluée dans l'ordre des séquences, avec la version en vigueur au début du mois
    (RG-7.4) ; la ligne garde base, taux et montant."""
    mois = periode.mois
    contrat = contrat_du_mois(salarie, mois)
    _exiger(contrat is not None, f'{salarie.nom} n\'a pas de contrat en vigueur en {mois:%m/%Y}.')
    structure = structure_de(contrat)
    _exiger(structure is not None, f'{salarie.nom} : aucune structure de paie par défaut pour les contrats '
                                   f'« {contrat.get_mode_remuneration_display().lower()} », et son contrat n\'en désigne pas.')
    donnees = donnees_du_mois(salarie, contrat, mois, user)
    fonctions, elements = _fonctions(mois), _elements(salarie, mois)
    devise = devise_societe()                     # chaque ligne s'arrondit aux décimales de la devise de tenue
    contexte, lignes = dict(donnees), []
    t = dict(brut=ZERO, brut_cotisable=ZERO, brut_imposable=ZERO, cotisations_salariales=ZERO, impot=ZERO, autres_retenues=ZERO,
             charges_patronales=ZERO)
    for rubrique in structure.rubriques.filter(actif=True).order_by('sequence', 'code').prefetch_related('versions'):
        version = rubrique.version_au(mois)
        if version is None:                           # pas encore en vigueur ce mois-là
            continue
        contexte.update(BRUT=t['brut'], BRUT_COTISABLE=t['brut_cotisable'], BRUT_IMPOSABLE=t['brut_imposable'],
                        COTISATIONS_SALARIALES=t['cotisations_salariales'],
                        NET_IMPOSABLE=t['brut_imposable'] - t['cotisations_salariales'], IMPOT=t['impot'],
                        AUTRES_RETENUES=t['autres_retenues'])
        base = taux = None
        if version.mode == 'FIXE':
            montant = version.montant
        elif version.mode == 'POURCENTAGE':
            _exiger(version.base in contexte, f'Rubrique {rubrique.code} : la base « {version.base} » n\'est pas calculée avant elle.')
            base, taux = contexte[version.base], version.taux
            if version.plafond is not None:
                base = min(base, version.plafond)
            montant = base * taux / 100
        elif version.mode == 'FORMULE':
            try:
                montant = evaluer(version.formule, contexte, fonctions)
            except ErreurFormule as e:
                raise ErreurMetier(f'Rubrique {rubrique.code} : {e}')
        else:
            montant = elements.get(rubrique.pk, ZERO)
        montant = arrondi(montant, devise)
        contexte[rubrique.code] = montant
        if not montant:
            continue
        if rubrique.nature == 'GAIN':
            t['brut'] += montant
            t['brut_cotisable'] += montant if rubrique.soumis_cotisations else ZERO
            t['brut_imposable'] += montant if rubrique.soumis_impot else ZERO
        elif rubrique.nature == 'PATRONALE':
            t['charges_patronales'] += montant
        else:
            cle = {'COTISATION_SALARIALE': 'cotisations_salariales', 'IMPOT': 'impot'}.get(rubrique.categorie, 'autres_retenues')
            t[cle] += montant
        lignes.append(LigneBulletin(
            rubrique=rubrique, version=version, sequence=rubrique.sequence, libelle=rubrique.libelle,
            nature=rubrique.nature, categorie=rubrique.categorie, base=base, taux=taux, montant=montant,
            soumis_cotisations=rubrique.soumis_cotisations, soumis_impot=rubrique.soumis_impot, affichage=rubrique.affichage))
    net = t['brut'] - t['cotisations_salariales'] - t['impot'] - t['autres_retenues']
    _exiger(net >= 0, f'{salarie.nom} : net à payer négatif ({montant_affiche(net, devise)}) — réduisez ou étalez les retenues du mois.')
    t.update(net_imposable=t['brut_imposable'] - t['cotisations_salariales'], net_a_payer=net)
    return SimpleNamespace(contrat=contrat, structure=structure, lignes=lignes, totaux=t,
                           donnees={nom: _texte(valeur) for nom, valeur in donnees.items()})


@transaction.atomic
def calculer(periode, salarie, user=None):
    """Calcule — ou recalcule — le bulletin du salarié pour la période et l'enregistre."""
    _exiger_ouverte(periode)
    calcul = _calcul(periode, salarie, user)
    bulletin = Bulletin.objects.filter(periode=periode, salarie=salarie).first() or Bulletin(periode=periode, salarie=salarie)
    bulletin.contrat, bulletin.structure, bulletin.donnees = calcul.contrat, calcul.structure, calcul.donnees
    for champ, valeur in calcul.totaux.items():
        setattr(bulletin, champ, valeur)
    bulletin.save()
    bulletin.lignes.all().delete()
    for ligne in calcul.lignes:
        ligne.bulletin = bulletin
    LigneBulletin.objects.bulk_create(calcul.lignes)
    periode.oublier_totaux()
    return bulletin


def _empreinte(lignes):
    """Ce qu'un bulletin doit à son calcul, ligne par ligne, pour comparer celui qui est enregistré à celui du jour."""
    return [(l.rubrique_id, l.version_id, None if l.base is None else Decimal(l.base).quantize(CENTIME),
             None if l.taux is None else Decimal(l.taux).quantize(Decimal('0.0001')), Decimal(l.montant)) for l in lignes]


def perimes(periode, user=None):
    """Salariés dont le bulletin ne correspond plus à ce que donnerait son calcul aujourd'hui : un acompte versé, une
    absence approuvée, une feuille de pointage rouverte ou un paramètre modifié depuis. Rien n'est recalculé ici : le
    service RH relance le calcul, en connaissance de cause (RG-7.4)."""
    noms = []
    for bulletin in periode.bulletins.select_related('salarie').prefetch_related('lignes'):
        try:
            calcul = _calcul(periode, bulletin.salarie, user)
        except ErreurMetier:
            noms.append(bulletin.salarie.nom)
            continue
        if (calcul.contrat.pk, calcul.structure.pk, calcul.donnees, _empreinte(calcul.lignes)) != \
                (bulletin.contrat_id, bulletin.structure_id, bulletin.donnees, _empreinte(bulletin.lignes.all())):
            noms.append(bulletin.salarie.nom)
    return noms


def _exiger_complete(periode, user, remede):
    """Avant de soumettre ou de valider : chaque salarié sous contrat a son bulletin, et chaque bulletin est à jour."""
    bulletins = list(periode.bulletins.all())
    _exiger(bulletins, 'Aucun bulletin : préparez d\'abord la paie du mois.')
    sans_bulletin = _sous_contrat(periode).exclude(pk__in=[b.salarie_id for b in bulletins])
    _exiger(not sans_bulletin.exists(), 'Sans bulletin ce mois-ci : ' + ', '.join(t.nom for t in sans_bulletin) +
            '. Préparez à nouveau la paie une fois leur situation régularisée.')
    a_recalculer = perimes(periode, user)
    _exiger(not a_recalculer, 'Bulletins à recalculer : ' + ', '.join(a_recalculer) + ' — un élément de leur calcul a changé '
            f'depuis (acompte, absence, pointage, situation ou paramètre). {remede}')
    return bulletins


@transaction.atomic
def soumettre(periode, user=None, data=None):
    """Le service RH soumet à la direction la paie qu'il a préparée et contrôlée : elle ne se recalcule plus."""
    _exiger(user is None or gestionnaire(user), 'La paie se prépare et se soumet au service RH.')
    _exiger(periode.statut == 'OUVERTE', f'{periode} est déjà soumise à la direction.')
    bulletins = _exiger_complete(periode, user, 'Relancez le calcul des bulletins.')
    periode.statut = 'SOUMISE'
    periode.save()
    journaliser(user, periode, 'Soumission', f'{len(bulletins)} bulletin(s)')
    return f'{periode} soumise à la direction : {len(bulletins)} bulletin(s), {montant_affiche(periode.net_a_payer())} nets à payer.'


@transaction.atomic
def valider(periode, user=None, data=None):
    """Approbation de la paie du mois : ses bulletins sont figés ; les congés indemnisés à un salarié sortant quittent
    son compte de congés (RG-7.2)."""
    _exiger(periode.statut != 'OUVERTE', f'{periode} n\'a pas encore été soumise par le service RH.')
    _exiger(periode.statut == 'SOUMISE', f'{periode} est déjà validée.')
    _exiger(user is None or a_role(user, [DG, ADMIN]), 'La validation de la paie revient à la direction.')
    _exiger_complete(periode, user, 'Renvoyez la paie en préparation pour la faire recalculer.')
    bulletins = list(periode.bulletins.select_related('salarie', 'contrat'))
    for bulletin in bulletins:
        indemnisee = any(l.version.mode == 'FORMULE' and 'JOURS_CONGES_DUS' in noms(l.version.formule)
                         for l in bulletin.lignes.select_related('version'))
        if indemnisee:
            for type_absence, jours in s.conges_a_indemniser(bulletin.salarie):
                MouvementConge.objects.create(salarie=bulletin.salarie, type_absence=type_absence, nature='INDEMNITE',
                                              date=bulletin.contrat.date_fin, jours=-jours, saisi_par=s._auteur(user),
                                              mois=periode.mois, libelle=f'Indemnité compensatrice — bulletin {bulletin.numero}')
    periode.bulletins.update(statut='VALIDE')
    periode.statut, periode.valide_par = 'VALIDEE', s._auteur(user)
    periode.save()
    journaliser(user, periode, 'Validation', f'{len(bulletins)} bulletin(s)')
    return f'{periode} validée : {len(bulletins)} bulletin(s) figé(s).'


def _sous_contrat(periode):
    """Salariés sous contrat à un moment du mois : chacun attend son bulletin."""
    return Tiers.objects.filter(pk__in=s._sous_contrat(periode.mois, periode.fin()).values('salarie')).order_by('nom')


def preparer(periode, user=None, data=None):
    """Calcule le bulletin de chaque salarié sous contrat dans le mois. Celui dont la situation bloque le calcul (feuille
    de pointage non validée…) est signalé : son bulletin éventuel est retiré plutôt que laissé périmé."""
    _exiger(user is None or gestionnaire(user), 'La paie se prépare et se soumet au service RH.')
    _exiger_ouverte(periode)
    calcules, en_attente = 0, []
    for salarie in _sous_contrat(periode):
        try:
            calculer(periode, salarie, user)
            calcules += 1
        except ErreurMetier as e:
            Bulletin.objects.filter(periode=periode, salarie=salarie).delete()
            periode.oublier_totaux()
            en_attente.append(' '.join(e.messages))
    journaliser(user, periode, 'Préparation', f'{calcules} bulletin(s), {len(en_attente)} en attente')
    return f'{calcules} bulletin(s) calculé(s) pour {periode}.' + (
        f' En attente ({len(en_attente)}) : ' + ' ; '.join(en_attente) if en_attente else '')


@transaction.atomic
def rouvrir(periode, user=None, data=None):
    """Retour en préparation : le service RH reprend une paie qu'il a soumise, ou la direction la lui renvoie ; validée,
    seule la direction la rouvre, tant qu'elle n'est pas en comptabilité."""
    _exiger(periode.statut != 'OUVERTE', f'{periode} est déjà en préparation.')
    _exiger(periode.statut in ('SOUMISE', 'VALIDEE'), f'{periode} est comptabilisée : elle ne se rouvre plus.')
    direction = user is None or a_role(user, [DG, ADMIN])
    if periode.statut == 'SOUMISE':
        _exiger(direction or gestionnaire(user), 'Seuls le service RH et la direction renvoient une paie en préparation.')
    else:
        _exiger(direction, 'La réouverture d\'une paie validée revient à la direction.')
    MouvementConge.objects.filter(nature='INDEMNITE', mois=periode.mois).delete()   # inscrites par cette paie, à sa validation
    periode.bulletins.update(statut='CALCULE')
    periode.statut, periode.valide_par = 'OUVERTE', None
    periode.save()
    journaliser(user, periode, 'Réouverture')
    return f'{periode} rouverte : ses bulletins peuvent être recalculés.'


def piece_de(periode):
    return f'PAIE-{periode.mois:%Y-%m}'


@transaction.atomic
def comptabiliser(periode, user=None, data=None):
    """Écriture de paie du mois : charges par rubrique, imputées à l'atelier, à la ligne ou à la zone de chaque contrat ;
    cotisations et impôt dus aux organismes ; net à payer au nom de chaque salarié. Les charges sont regroupées par
    compte et par imputation : le journal analytique ne laisse pas lire un salaire individuel."""
    _exiger(periode.statut not in PeriodePaie.EN_PREPARATION,
            f'{periode} doit être validée par la direction avant d\'être comptabilisée.')
    _exiger(periode.statut == 'VALIDEE', f'{periode} est déjà comptabilisée.')
    _exiger(user is None or a_role(user, COMPTABLES), 'La comptabilisation de la paie revient à la comptabilité.')
    jour = date_saisie(data) if (data or {}).get('date') else periode.fin()
    net, nets, personnels, charges, organismes = compte_regle('PAIE', 'credit'), [], [], {}, {}
    bulletins = periode.bulletins.select_related('salarie', 'contrat__centre_cout', 'contrat__usine', 'contrat__zone')
    for bulletin in bulletins:
        contrat, salarie = bulletin.contrat, bulletin.salarie
        imputation = (contrat.centre_cout, contrat.usine, contrat.zone)
        for ligne in bulletin.lignes.select_related('rubrique__compte_charge', 'rubrique__compte_tiers'):
            rubrique, montant = ligne.rubrique, ligne.montant
            debit, credit = rubrique.compte_charge, rubrique.compte_tiers
            _exiger(ligne.nature == 'RETENUE' or debit is not None, f'Rubrique {rubrique.code} : le compte débité n\'est pas paramétré.')
            _exiger(ligne.nature == 'GAIN' or credit is not None, f'Rubrique {rubrique.code} : le compte crédité n\'est pas paramétré.')
            if ligne.nature != 'RETENUE':
                if rubrique.par_salarie:              # complément de mission : il solde le compte d'avance du salarié
                    personnels.append((debit, salarie, montant, ZERO))
                else:
                    charges[(debit, *imputation)] = charges.get((debit, *imputation), ZERO) + montant
            if ligne.nature != 'GAIN':
                if rubrique.par_salarie:              # acompte, trop-perçu de mission : soldés au nom du salarié
                    personnels.append((credit, salarie, ZERO, montant))
                else:
                    organismes[credit] = organismes.get(credit, ZERO) + montant
        nets.append((net, salarie, ZERO, bulletin.net_a_payer))
    lignes = nets + personnels                        # le net d'abord : c'est la dette que le paiement viendra solder
    for (compte, centre, usine, zone), montant in charges.items():
        axes = {axe: valeur for axe, valeur in (('centre_cout', centre), ('usine', usine), ('zone', zone)) if valeur is not None}
        lignes.append((compte, None, max(montant, ZERO), max(-montant, ZERO), axes))
    lignes += [(compte, None, ZERO, montant) for compte, montant in organismes.items()]
    piece = ecrire(journal_regle('PAIE'), jour, str(periode), lignes, piece_de(periode), 'PAIE')
    for compte, salarie, _, _ in personnels:          # acompte ou avance repris par cette paie : son compte se lettre, soldé
        lettrer_solde(salarie, compte)
    periode.statut, periode.ecriture = 'COMPTABILISEE', piece
    periode.save()
    from . import missions
    missions.solder_par_la_paie(periode, user)        # RG-7.5 : trop-perçus retenus et compléments versés avec cette paie
    journaliser(user, periode, 'Comptabilisation', f'Pièce {piece.numero}')
    return f'{periode} comptabilisée (pièce {piece.numero}) : {montant_affiche(periode.net_a_payer())} sont dus au personnel.'


@transaction.atomic
def payer(periode, user=None, data=None):
    """Paiement des salaires : la dette envers chaque salarié est soldée et lettrée ; un seul mouvement de trésorerie."""
    from compta.services import compte_porteur
    data = data or {}
    _exiger(periode.statut != 'PAYEE', f'{periode} est déjà payée.')
    _exiger(periode.statut == 'COMPTABILISEE', f'{periode} doit être comptabilisée avant d\'être payée.')
    _exiger(user is None or a_role(user, COMPTABLES), 'Le paiement des salaires revient à la comptabilité.')
    code = code_devise_societe()
    tresorerie = CompteTresorerie.objects.filter(pk=data.get('compte_tresorerie') or 0, actif=True, devise=code).first()
    _exiger(tresorerie is not None, f'Choisissez le compte de caisse ou de banque en {code} qui paie les salaires.')
    jour, piece, total = date_saisie(data), piece_de(periode), ZERO
    libelle = f'Paiement des salaires — {periode}'
    for bulletin in periode.bulletins.select_related('salarie'):       # un net nul ne s'écrit pas : rien n'est dû
        dette = compte_porteur(piece, bulletin.salarie, 'credit')
        ecrire_selon_regle('PAIEMENT_SALAIRES', jour, libelle, bulletin.net_a_payer, bulletin.salarie, piece, compte_debit=dette,
                           compte_credit=tresorerie.compte)
        lettrer(bulletin.salarie, piece)
        total += bulletin.net_a_payer
    mouvement_tresorerie(tresorerie, jour, libelle, data.get('reference') or piece, -total, nature='FOURNISSEURS')
    periode.statut, periode.date_paiement, periode.compte_tresorerie = 'PAYEE', jour, tresorerie
    periode.save()
    journaliser(user, periode, 'Paiement', f'{montant_affiche(total)} par {tresorerie.code}')
    return f'{montant_affiche(total)} de salaires payés par {tresorerie.libelle}.'


def exiger_reprise(salarie, mois, rubrique):
    """Ce qui s'inscrit en paie doit pouvoir y être repris : le salarié est sous contrat ce mois-là, et sa structure de
    paie comporte la rubrique. Sans quoi un acompte ou un trop-perçu de mission ne serait jamais récupéré."""
    contrat = contrat_du_mois(salarie, mois)
    _exiger(contrat is not None, f'{salarie.nom} n\'a pas de contrat en vigueur en {mois:%m/%Y} : rien ne pourrait être repris '
                                 'sur cette paie.')
    structure = structure_de(contrat)
    _exiger(structure is not None and structure.rubriques.filter(pk=rubrique.pk).exists(),
            f'La structure de paie de {salarie.nom} ne comporte pas la rubrique {rubrique.code} : ajoutez-la à sa structure, '
            'ou réglez par la trésorerie.')


@transaction.atomic
def verser_acompte(acompte, user=None, data=None):
    """Décaisse l'acompte sur le compte d'acomptes du salarié et inscrit sa retenue sur la paie du mois choisi."""
    _exiger(acompte.statut == 'BROUILLON', 'Cet acompte est déjà versé.')
    _exiger(user is None or a_role(user, COMPTABLES), 'Le versement d\'un acompte revient à la comptabilité.')
    s._valider(acompte)
    periode = PeriodePaie.objects.filter(mois=acompte.mois).first()
    _exiger(periode is None or periode.statut == 'OUVERTE',
            f'La paie de {acompte.mois:%m/%Y} est déjà soumise ou validée : retenez l\'acompte sur un mois suivant.')
    compte = compte_regle('ACOMPTE_SALAIRE', 'debit')
    rubrique = RubriquePaie.objects.filter(par_salarie=True, compte_tiers=compte, actif=True).first()
    _exiger(rubrique is not None, f'Aucune rubrique de retenue ne solde le compte {compte} : sans elle, l\'acompte ne serait '
                                  'jamais repris en paie.')
    exiger_reprise(acompte.salarie, acompte.mois, rubrique)
    salarie, tresorerie = acompte.salarie, acompte.compte_tresorerie
    libelle = f'Acompte {acompte.numero} — {salarie.nom}'
    ecrire_selon_regle('ACOMPTE_SALAIRE', acompte.date, libelle, acompte.montant, salarie, acompte.numero,
                       compte_credit=tresorerie.compte)
    mouvement_tresorerie(tresorerie, acompte.date, libelle, acompte.numero, -acompte.montant, nature='FOURNISSEURS')
    acompte.element = ElementPaie.objects.create(salarie=salarie, rubrique=rubrique, montant=acompte.montant,
                                                 mois_debut=acompte.mois, mois_fin=acompte.mois,
                                                 libelle=f'Acompte {acompte.numero} du {acompte.date:%d/%m/%Y}')
    acompte.statut = 'VERSE'
    acompte.save()
    journaliser(user, acompte, 'Versement', f'{montant_affiche(acompte.montant)} par {tresorerie.code}')
    return f'Acompte de {montant_affiche(acompte.montant)} versé à {salarie.nom} ; il sera retenu sur la paie de {acompte.mois:%m/%Y}.'


# ---------------------------------------------------------------- États (§ 7.3.5)

TOTAUX = ('brut', 'cotisations_salariales', 'impot', 'autres_retenues', 'net_a_payer', 'charges_patronales')


def _somme(valeur):
    return None if valeur is None else Decimal(valeur).quantize(CENTIME)


def journal(periode):
    """Journal de paie : par rubrique, le nombre de salariés, la base et le montant ; puis les totaux et les bulletins.
    C'est l'état de contrôle avant validation."""
    cumuls = LigneBulletin.objects.filter(bulletin__periode=periode).values('rubrique') \
        .annotate(n=Count('bulletin', distinct=True), b=Sum('base'), m=Sum('montant'))
    rubriques = RubriquePaie.objects.in_bulk([c['rubrique'] for c in cumuls])
    lignes = sorted(({'rubrique': rubriques[c['rubrique']], 'salaries': c['n'], 'base': _somme(c['b']), 'montant': _somme(c['m'])}
                     for c in cumuls), key=lambda l: (l['rubrique'].sequence, l['rubrique'].code))
    totaux = periode.bulletins.aggregate(**{champ: Sum(champ) for champ in TOTAUX})
    return {'rubriques': lignes, 'totaux': {champ: _somme(valeur or ZERO) for champ, valeur in totaux.items()},
            'bulletins': list(periode.bulletins.select_related('salarie', 'contrat__poste'))}


def declarations(periode):
    """Déclarations du mois, sur la paie validée : cotisations et taxes par rubrique (base, part salariale, part
    patronale) et ce qui revient à chaque organisme — les régimes de la CNPS, le FDFP — ; puis, par salarié, le salaire
    soumis, ses cotisations et son impôt sur les salaires."""
    if periode.statut in PeriodePaie.EN_PREPARATION:
        return {'cotisations': [], 'organismes': [], 'total_cotisations': ZERO, 'impot': [], 'total_impot': ZERO}
    cotisations = [{'rubrique': l['rubrique'], 'organisme': l['rubrique'].compte_tiers, 'salaries': l['salaries'], 'base': l['base'],
                    'salariale': l['montant'] if l['rubrique'].nature == 'RETENUE' else ZERO,
                    'patronale': l['montant'] if l['rubrique'].nature == 'PATRONALE' else ZERO}
                   for l in journal(periode)['rubriques'] if l['rubrique'].categorie in ('COTISATION_SALARIALE', 'COTISATION_PATRONALE')]
    organismes = {}
    for l in cotisations:
        organismes[l['organisme']] = organismes.get(l['organisme'], ZERO) + l['salariale'] + l['patronale']
    impot = [{'salarie': b.salarie, 'cotisable': b.brut_cotisable, 'salariale': b.cotisations_salariales,
              'patronale': b.charges_patronales, 'brut_imposable': b.brut_imposable, 'net_imposable': b.net_imposable,
              'impot': b.impot} for b in periode.bulletins.select_related('salarie')]
    return {'cotisations': cotisations, 'organismes': sorted(organismes.items(), key=lambda o: o[0].numero),
            'total_cotisations': sum(organismes.values(), ZERO), 'impot': impot, 'total_impot': sum((l['impot'] for l in impot), ZERO)}


def masse_salariale(debut, fin):
    """Masse salariale et charges de personnel des paies validées de la période, par atelier, site et zone de collecte :
    l'imputation du contrat de chaque salarié, celle que porte l'écriture de paie (module 9)."""
    lignes = {}
    for bulletin in Bulletin.objects.filter(statut='VALIDE', periode__mois__range=(debut.replace(day=1), fin)) \
            .select_related('contrat__centre_cout', 'contrat__usine', 'contrat__zone'):
        contrat = bulletin.contrat
        cle = (contrat.centre_cout_id, contrat.usine_id, contrat.zone_id)
        ligne = lignes.setdefault(cle, {'centre_cout': contrat.centre_cout, 'usine': contrat.usine, 'zone': contrat.zone,
                                        'bulletins': 0, 'brut': ZERO, 'charges_patronales': ZERO, 'cout': ZERO})
        ligne['bulletins'] += 1
        ligne['brut'] += bulletin.brut
        ligne['charges_patronales'] += bulletin.charges_patronales
        ligne['cout'] += bulletin.cout_total()
    ordonnees = sorted(lignes.values(), key=lambda l: (l['centre_cout'].code if l['centre_cout'] else '', l['usine'].code if l['usine'] else '',
                                                       l['zone'].code if l['zone'] else ''))
    return {'lignes': ordonnees, 'total': sum((l['cout'] for l in ordonnees), ZERO)}


# ---------------------------------------------------------------- Ce que les écrans montrent, et à qui

def voit_la_paie(user):
    """La paie du mois et ses états : service RH, direction qui la valide, comptabilité qui l'écrit et la paie."""
    return gestionnaire(user) or a_role(user, [COMPTA, DG])


def voit_les_couts(user):
    """Masse salariale et coût des missions par activité : des totaux, ouverts aussi au contrôle de gestion."""
    return voit_la_paie(user) or a_role(user, [CDG])


def bulletins_visibles(user):
    """Tous les bulletins pour le service RH et pour la direction, qui les contrôle avant de valider ; pour chaque
    salarié, les siens une fois validés. Un responsable d'équipe ne voit pas la paie de ses collaborateurs."""
    if gestionnaire(user) or a_role(user, [DG]):
        return Bulletin.objects.all()
    moi = fiche(user)
    return Bulletin.objects.filter(salarie_id=moi.pk if moi else 0, statut='VALIDE')


def donnees_lisibles(bulletin):
    """Données du mois qui ont servi au bulletin, avec leur libellé : [(libellé, valeur)] ; celles à zéro sont omises."""
    return [(libelle, Decimal(bulletin.donnees[nom])) for nom, libelle in DONNEES_PAIE.items()
            if bulletin.donnees.get(nom, '0') != '0']


def resume_du_mois(bulletin):
    """L'essentiel des données du mois, pour le bulletin remis au salarié : [(libellé, valeur)], sans les valeurs nulles."""
    d = {nom: Decimal(valeur) for nom, valeur in bulletin.donnees.items()}
    lignes = [('Heures travaillées', d['HEURES_TRAVAILLEES']),
              ('dont heures supplémentaires', d['HS_RANG1'] + d['HS_RANG2'] + d['HS_REPOS']),
              ('Heures de mission', d['HEURES_MISSION']), ('Jours de congé payé', d['JOURS_CONGES']),
              ('Jours non rémunérés', d['JOURS_NON_PAYES']), ('Parts fiscales', d['PARTS'])]
    return [(libelle, valeur) for libelle, valeur in lignes if valeur]


def en_attente(periode, user=None):
    """Salariés sous contrat dans le mois et encore sans bulletin, avec ce qui retient leur calcul : [(nom, motif)]."""
    attendus = []
    for salarie in _sous_contrat(periode).exclude(pk__in=periode.bulletins.values('salarie')):
        try:
            _calcul(periode, salarie, user)
            motif = 'Bulletin pas encore calculé.'
        except ErreurMetier as e:
            motif = initiale(' '.join(e.messages).removeprefix(f'{salarie.nom} : '))
        attendus.append((salarie.nom, motif))
    return attendus


def rubriques_saisies():
    """Rubriques dont le montant se saisit salarié par salarié — hors celles que les acomptes et les missions
    alimentent d'eux-mêmes sur le compte du salarié."""
    jour = s.aujourd_hui()
    saisies = [r.pk for r in RubriquePaie.objects.filter(actif=True, par_salarie=False).prefetch_related('versions')
               if getattr(r.version_au(jour), 'mode', '') == 'SAISIE']
    return RubriquePaie.objects.filter(pk__in=saisies)


# ---------------------------------------------------------------- Barème de l'impôt (§ 7.3.3, RG-7.4)

@transaction.atomic
def dupliquer_bareme(bareme, user=None, data=None):
    """Prépare le barème d'une nouvelle loi de finances : copie des tranches et des réductions à une date d'effet
    postérieure, à ajuster ensuite. Le barème d'origine reste celui des paies antérieures."""
    data = data or {}
    _exiger(user is None or gestionnaire(user), 'Le paramétrage de la paie revient au service RH.')
    try:
        effet = date.fromisoformat(data.get('date') or '')
    except ValueError:
        raise ErreurMetier('Indiquez la date d\'effet du nouveau barème.')
    libelle = (data.get('libelle') or '').strip()
    _exiger(libelle, 'Indiquez le libellé du nouveau barème (la loi de finances qui l\'institue).')
    _exiger(not BaremeImpot.objects.filter(date_effet=effet).exists(), f'Un barème prend déjà effet le {effet:%d/%m/%Y}.')
    nouveau = BaremeImpot.objects.create(date_effet=effet, libelle=libelle[:100])
    TrancheImpot.objects.bulk_create([TrancheImpot(bareme=nouveau, plancher=t.plancher, taux=t.taux) for t in bareme.tranches.all()])
    ReductionFamille.objects.bulk_create([ReductionFamille(bareme=nouveau, parts=r.parts, montant=r.montant)
                                          for r in bareme.reductions.all()])
    journaliser(user, nouveau, 'Création', f'Copie du barème du {bareme.date_effet:%d/%m/%Y}')
    return f'Barème « {nouveau.libelle} » préparé au {effet:%d/%m/%Y} : ajustez ses tranches et ses réductions.'


# ---------------------------------------------------------------- Page d'accueil

def taches(user):
    """Ce que la paie attend de l'utilisateur : [(libellé, nombre, adresse)]."""
    from django.urls import reverse
    periodes, acomptes = reverse('liste', args=['periodes-paie']), reverse('liste', args=['acomptes'])
    n = lambda statut: PeriodePaie.objects.filter(statut=statut).count()                 # noqa: E731
    liste = []
    if gestionnaire(user):
        liste.append(('Paies en préparation', n('OUVERTE'), f'{periodes}?statut=OUVERTE'))
    if a_role(user, [DG, ADMIN]):
        liste.append(('Paies à valider', n('SOUMISE'), f'{periodes}?statut=SOUMISE'))
    if a_role(user, COMPTABLES):
        liste += [('Paies à comptabiliser', n('VALIDEE'), f'{periodes}?statut=VALIDEE'),
                  ('Salaires à payer', n('COMPTABILISEE'), f'{periodes}?statut=COMPTABILISEE'),
                  ('Acomptes sur salaires à verser', Acompte.objects.filter(statut='BROUILLON').count(),
                   f'{acomptes}?statut=BROUILLON')]
    return liste
