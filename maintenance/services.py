"""Règles de gestion du module 10 : relevés de compteur et plans préventifs (RG-10.1), ordre de travail et pièces
(RG-10.2), demandes d'intervention (§ 10.5), réapprovisionnement des pièces critiques (§ 10.8)."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.crud import a_role
from core.ecrans import ADMIN, MAINT, PARC, RESP_MAINT
from core.models import ZERO, ErreurMetier, entrepot, journaliser, param, stock
from .models import (PRIORITES, DemandeIntervention, OrdreTravail, PieceOT, PlanPreventif, Releve, Technicien,
                     TypeMaintenance, quantite)

RESPONSABLES = [RESP_MAINT, ADMIN]
EQUIPE = [MAINT, RESP_MAINT, ADMIN]
RESERVANT = ('PLANIFIE', 'EN_COURS')                      # un OT planifié ou en cours retient ses pièces au magasin
PRIORITE_DE = {'CRITIQUE': 'HAUTE', 'IMPORTANT': 'NORMALE', 'SECONDAIRE': 'BASSE'}
RANG = {code: i for i, (code, _) in enumerate(PRIORITES)}


def maintenant():
    return timezone.now()


def aujourd_hui():
    return timezone.localdate(maintenant())


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _auteur(user):
    return user if user is not None and user.is_authenticated else None


def responsable(user):
    return user is None or a_role(user, RESPONSABLES)


def de_l_equipe(user):
    return user is None or a_role(user, EQUIPE)


def pilote_du_parc(user, ot):
    """Le gestionnaire de flotte conduit l'OT d'un véhicule confié à un garage (module 11, § 11.2.1) ; l'atelier interne
    garde les siens."""
    return ot is not None and ot.externe and ot.equipement.niveau == 'VEHICULE' and a_role(user, [PARC])


def _exiger_responsable(user, quoi, ot=None):
    _exiger(responsable(user) or pilote_du_parc(user, ot), f'{quoi} revient au responsable maintenance.')


def _exiger_equipe(user, quoi, ot=None):
    _exiger(de_l_equipe(user) or pilote_du_parc(user, ot), f'{quoi} revient à l\'équipe de maintenance.')


def _valider(obj):
    try:
        obj.full_clean()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))


def nombre(valeur, message):
    """Un nombre saisi à la française : « 1 402,5 »."""
    texte = str(valeur if valeur is not None else '').replace(' ', '').replace('\xa0', '').replace(' ', '').replace(',', '.')
    try:
        return Decimal(texte)
    except InvalidOperation:
        raise ErreurMetier(message)


def _date(valeur, message):
    try:
        return date.fromisoformat(valeur or '')
    except ValueError:
        raise ErreurMetier(message)


def intervenant(ot):
    """Qui intervient : le technicien, sinon le prestataire à qui l'OT est confié."""
    if ot.technicien_id:
        return str(ot.technicien)
    return ot.prestataire.nom if ot.prestataire_id else 'prestataire à désigner'


def technicien_de(user):
    return Technicien.objects.filter(utilisateur=user, actif=True).first() if _auteur(user) else None


# ---------------------------------------------------------------- Compteurs (§ 10.1)

def enregistrer_releve(compteur, jour, valeur, user=None):
    """Relevé cumulé d'un compteur. S'il franchit le seuil d'un plan conditionnel, l'OT préventif est créé aussitôt
    (RG-10.1). Renvoie les OT créés."""
    _exiger(de_l_equipe(user) or (compteur.equipement.niveau == 'VEHICULE' and a_role(user, [PARC])),
            'Le relevé des compteurs revient à l\'équipe de maintenance (au parc automobile pour un véhicule).')
    valeur, unite = Decimal(valeur), compteur.unite()
    _exiger(jour <= aujourd_hui(), 'Un relevé ne se date pas dans le futur.')
    avant = compteur.releves.filter(date__lte=jour).order_by('-date', '-id').first()
    if avant is not None and valeur < avant.valeur:
        raise ErreurMetier(f'Le compteur affichait déjà {quantite(avant.valeur)} {unite} le {avant.date:%d/%m/%Y} : un relevé ne lui '
                           'est pas inférieur.')
    apres = compteur.releves.filter(date__gt=jour).order_by('date', 'id').first()
    if apres is not None and valeur > apres.valeur:
        raise ErreurMetier(f'Un relevé ne dépasse pas le relevé suivant : {quantite(apres.valeur)} {unite} le {apres.date:%d/%m/%Y}.')
    Releve.objects.create(compteur=compteur, date=jour, valeur=valeur, saisi_par=_auteur(user))
    journaliser(user, compteur.equipement, 'Relevé de compteur', f'{compteur}: {quantite(valeur)} {unite} au {jour:%d/%m/%Y}')
    return [_creer_ot_preventif(plan, user, jour) for plan in _echus_sur(compteur)]


def relever(compteur, user=None, data=None):
    """Action de la fiche machine, sur la ligne du compteur relevé."""
    data = data or {}
    jour = _date(data.get('date'), 'Indiquez la date du relevé.')
    valeur = nombre(data.get('valeur'), 'Indiquez la valeur relevée.')
    crees = enregistrer_releve(compteur, jour, valeur, user)
    message = f'Relevé enregistré : {quantite(valeur)} {compteur.unite()} au {jour:%d/%m/%Y}.'
    if crees:
        message += ' Seuil franchi : ' + ', '.join(ot.numero for ot in crees) + ' créé(s).'
    return message


# ---------------------------------------------------------------- Plans préventifs (§ 10.3, RG-10.1)

def _ouvert(plan):
    return plan.ordres.filter(statut__in=OrdreTravail.OUVERTS).exists()


def _echus_sur(compteur):
    """Plans du compteur dont le seuil, avancé de leur anticipation, est atteint."""
    valeur = compteur.valeur()
    plans = compteur.plans.filter(actif=True, equipement__actif=True, type__declencheur='COMPTEUR').annotate(
        declenchement=F('prochain_seuil') - F('avance'))
    return [p for p in plans.filter(declenchement__lte=valeur) if not _ouvert(p)]


def plans_echus(jour=None):
    """Plans dont l'échéance tombe dans le délai d'anticipation, ou dont le compteur a franchi le seuil, sans OT ouvert."""
    jour = jour or aujourd_hui()
    horizon = jour + timedelta(days=int(param('MAINTENANCE_ANTICIPATION')))
    echus = []
    for plan in PlanPreventif.objects.filter(actif=True, equipement__actif=True).select_related('type', 'compteur'):
        if plan.sur_compteur():
            atteint = (plan.compteur_id is not None and plan.prochain_seuil is not None
                       and plan.compteur.valeur() >= plan.prochain_seuil - plan.avance)
        else:
            atteint = plan.prochaine_echeance is not None and plan.prochaine_echeance <= horizon
        if atteint and not _ouvert(plan):
            echus.append(plan)
    return echus


def _creer_ot_preventif(plan, user=None, jour=None):
    """L'OT reprend la gamme, les pièces et la durée du plan ; il entre au plan de charge, à planifier."""
    ot = OrdreTravail.objects.create(
        date=aujourd_hui(), equipement=plan.equipement, type=plan.type, priorite=PRIORITE_DE[plan.equipement.criticite], origine='PLAN',
        plan=plan, description=plan.gamme or plan.libelle, duree_estimee=plan.duree_estimee,
        date_prevue=(jour or aujourd_hui()) if plan.sur_compteur() else plan.prochaine_echeance)
    for piece in plan.pieces.all():
        PieceOT.objects.create(ordre=ot, article=piece.article, quantite_prevue=piece.quantite)
    journaliser(user, ot, 'Création', f'Plan préventif : {plan.libelle}')
    return ot


@transaction.atomic
def generer_ot_preventifs(user=None, data=None):
    _exiger_responsable(user, 'La génération des OT préventifs')
    crees = [_creer_ot_preventif(plan, user) for plan in plans_echus()]
    return f'{len(crees)} ordre(s) de travail préventif(s) créé(s).' if crees else 'Aucun plan préventif n\'est arrivé à échéance.'


def _sauter(plan):
    """L'occurrence n'aura pas lieu : le plan passe à l'échéance suivante, comptée depuis celle qui est abandonnée."""
    if plan.sur_compteur():
        plan.prochain_seuil += plan.intervalle
    else:
        plan.prochaine_echeance = plan.suivante(plan.prochaine_echeance)
    plan.save()


def _realise(plan, ot, releve):
    """L'échéance suivante part de la réalisation : la fin de l'intervention, ou le compteur à la remise en service."""
    if plan.sur_compteur():
        plan.prochain_seuil = (releve if releve is not None else plan.compteur.valeur()) + plan.intervalle
    else:
        plan.prochaine_echeance = plan.suivante(timezone.localdate(ot.fin) if ot.fin else aujourd_hui())
    plan.save()


# ---------------------------------------------------------------- Pièces (RG-10.2)

def magasin(equipement):
    """Le magasin de pièces du site de l'équipement."""
    return entrepot('MAGASIN', equipement.usine)


def reserve(article, magasin_, sauf=None):
    """Pièces retenues par les OT planifiés ou en cours du site, prévues et pas encore sorties."""
    pieces = PieceOT.objects.filter(article=article, ordre__statut__in=RESERVANT)
    if magasin_.usine_id:
        pieces = pieces.filter(ordre__equipement__usine_id=magasin_.usine_id)
    if sauf is not None:
        pieces = pieces.exclude(ordre=sauf)
    return sum((p.reste() for p in pieces), ZERO)


def disponible(article, magasin_, sauf=None):
    return stock(article=article, entrepot=magasin_)[0] - reserve(article, magasin_, sauf)


def en_commande(article, magasin_, ordre=None):
    """Quantité demandée ou commandée pour ce magasin et pas encore reçue (pour un OT : sur ses propres demandes)."""
    from achats.models import LigneCommande, LigneDemande
    demandes = LigneDemande.objects.filter(article=article, demande__entrepot=magasin_, demande__statut__in=('BROUILLON', 'SOUMISE', 'APPROUVEE'))
    commandes = LigneCommande.objects.filter(article=article, commande__entrepot=magasin_, commande__statut__in=('BROUILLON', 'SOUMISE', 'VALIDEE'))
    if ordre is not None:
        demandes = demandes.filter(demande__ordre_travail=ordre)
        commandes = commandes.filter(commande__demande__ordre_travail=ordre)
    return sum((l.quantite for l in demandes), ZERO) + sum((max(l.reste(), ZERO) for l in commandes), ZERO)


def manquantes(ot):
    """[(pièce, quantité manquante)] : ce qui reste à sortir et que le magasin ne peut pas fournir."""
    mag, liste = magasin(ot.equipement), []
    for piece in ot.pieces.select_related('article'):
        reste = piece.reste()
        if reste > 0:
            dispo = max(disponible(piece.article, mag, sauf=ot), ZERO)
            if dispo < reste:
                liste.append((piece, reste - dispo))
    return liste


def _libelle_pieces(liste):
    return ', '.join(f'{p.article.designation} × {quantite(q)}' for p, q in liste)


def demande_achat(objet, magasin_, lignes, user=None, date_besoin=None, ordre=None):
    """Demande d'achat soumise au circuit du module 2 : [(article, quantité)] ou [(article, quantité, centre de coûts)]."""
    from achats import services as acs
    from achats.models import DemandeAchat, LigneDemande
    da = DemandeAchat.objects.create(date=aujourd_hui(), demandeur=_auteur(user), objet=objet[:200], date_besoin=date_besoin,
                                     entrepot=magasin_, ordre_travail=ordre)
    for article, q, *centre in lignes:
        LigneDemande.objects.create(demande=da, article=article, quantite=q, centre_cout=centre[0] if centre else None)
    acs.soumettre_demande(da)
    journaliser(user, da, 'Création', objet)
    return da


def _mettre_en_attente(ot, manque, user, reprise):
    """RG-10.2 — la pièce indisponible fait l'objet d'une demande d'achat ; l'intervention attend sa réception. Ce qui est déjà
    demandé pour cet OT ne se redemande pas."""
    mag = magasin(ot.equipement)
    a_demander = [(p.article, q - en_commande(p.article, mag, ordre=ot)) for p, q in manque]
    a_demander = [(article, q) for article, q in a_demander if q > 0]
    da = demande_achat(f'Pièces pour l\'{ot.numero} — {ot.equipement.designation}', mag, a_demander, user, ot.date_prevue, ot) \
        if a_demander else None
    ot.statut, ot.reprise = 'ATTENTE_PIECE', reprise
    ot.save()
    journaliser(user, ot, 'Attente de pièce', _libelle_pieces(manque) + (f' — demande d\'achat {da.numero}' if da else ''))
    return da


def _attente(ot, manque, da):
    suite = f'demande d\'achat {da.numero} émise' if da else 'déjà en commande'
    return f'{ot.numero} en attente de pièce : {_libelle_pieces(manque)} ({suite}).'


def _reprendre(ot, user=None):
    ot.statut, ot.reprise = ot.reprise or 'PLANIFIE', ''
    ot.save()
    journaliser(user, ot, 'Pièces disponibles', ot.get_statut_display())


def liberer_ot_en_attente(sender=None, **kwargs):
    """Une réception est entrée au magasin : les OT en attente dont toutes les pièces sont là reprennent, les plus urgents
    d'abord (RG-10.2)."""
    en_attente = sorted(OrdreTravail.objects.filter(statut='ATTENTE_PIECE').select_related('equipement'),
                        key=lambda ot: (RANG[ot.priorite], ot.date_prevue or date.max, ot.pk))
    for ot in en_attente:
        if not manquantes(ot):
            _reprendre(ot)


def verifier_pieces(ot, user=None, data=None):
    """Reprise manuelle, quand les pièces sont arrivées autrement (transfert entre sites…)."""
    _exiger(ot.statut == 'ATTENTE_PIECE', 'Cet ordre de travail n\'attend pas de pièce.')
    _exiger_equipe(user, 'Le suivi des pièces')
    manque = manquantes(ot)
    _exiger(not manque, f'Pièces encore manquantes : {_libelle_pieces(manque)}.')
    _reprendre(ot, user)
    return f'Pièces disponibles : {ot.numero} reprend ({ot.get_statut_display().lower()}).'


# ---------------------------------------------------------------- Ordre de travail (§ 10.4)

@transaction.atomic
def planifier(ot, user=None, data=None):
    """Le technicien et la date sont affectés, la fenêtre d'arrêt négociée avec la production ; les pièces disponibles
    sont réservées, les manquantes demandées (RG-10.2)."""
    _exiger(ot.statut in ('A_PLANIFIER', 'PLANIFIE'), 'Cet ordre de travail n\'est plus à planifier.')
    _exiger_responsable(user, 'La planification', ot)
    _exiger(ot.technicien_id or ot.externe, 'Affectez un technicien à l\'intervention.')       # sauf au prestataire
    _exiger(ot.date_prevue, 'Indiquez la date prévue de l\'intervention.')
    _valider(ot)
    manque = manquantes(ot)
    if manque:
        return _attente(ot, manque, _mettre_en_attente(ot, manque, user, 'PLANIFIE'))
    ot.statut = 'PLANIFIE'
    ot.save()
    journaliser(user, ot, 'Planification', f'{intervenant(ot)} le {ot.date_prevue:%d/%m/%Y}')
    return f'{ot.numero} planifié le {ot.date_prevue:%d/%m/%Y} : {intervenant(ot)}.'


@transaction.atomic
def demarrer(ot, user=None, data=None):
    _exiger(ot.statut == 'PLANIFIE', 'Seul un ordre de travail planifié se démarre.')
    _exiger_equipe(user, 'L\'exécution des ordres de travail', ot)
    if not ot.technicien_id and not ot.externe:       # une urgence se prend sans planification
        ot.technicien = technicien_de(user)
    _exiger(ot.technicien_id or ot.externe, 'Affectez un technicien à l\'intervention.')
    instant = maintenant()
    ot.debut = ot.debut or instant
    if ot.arret_debut is None and ot.arret_prevu_debut is not None:
        ot.arret_debut = instant                      # l'arrêt négocié commence avec l'intervention
    ot.statut = 'EN_COURS'
    ot.save()
    journaliser(user, ot, 'Début de l\'intervention', intervenant(ot))
    return f'{ot.numero} démarré.'


@transaction.atomic
def sortir_pieces(ot, user=None, data=None):
    """RG-10.2 — les pièces disponibles sortent du magasin du site, au centre de coûts de l'équipement ; les manquantes
    sont demandées et l'intervention attend leur réception."""
    from achats import services as acs
    from achats.models import LigneSortie, SortieStock
    _exiger(ot.statut == 'EN_COURS', 'Les pièces se sortent pendant l\'intervention.')
    _exiger_equipe(user, 'La sortie des pièces')
    a_sortir = [(p, p.reste()) for p in ot.pieces.select_related('article')]
    a_sortir = [(p, q) for p, q in a_sortir if q > 0]
    _exiger(a_sortir, 'Aucune pièce ne reste à sortir : ajoutez d\'abord les pièces nécessaires.')
    mag = magasin(ot.equipement)
    sorties, manque = [], []
    for piece, reste in a_sortir:
        q = min(reste, max(disponible(piece.article, mag, sauf=ot), ZERO))
        if q > 0:
            sorties.append((piece, q))
        if q < reste:
            manque.append((piece, reste - q))
    messages = []
    if sorties:
        bon = SortieStock.objects.create(date=aujourd_hui(), entrepot=mag, centre_cout=ot.equipement.centre_cout,
                                         motif=f'{ot.numero} — {ot.equipement.designation}'[:150], ordre_travail=ot)
        for piece, q in sorties:
            LigneSortie.objects.create(sortie=bon, article=piece.article, quantite=q)
        acs.valider_sortie(bon, user)
        messages.append(f'Pièces sorties du magasin : {bon.numero}.')
    if manque:
        messages.append(_attente(ot, manque, _mettre_en_attente(ot, manque, user, 'EN_COURS')))
    return ' '.join(messages)


@transaction.atomic
def terminer(ot, user=None, data=None):
    """Fin de l'intervention : temps passés saisis, panne documentée, équipement remis en service."""
    _exiger(ot.statut == 'EN_COURS', 'Seule une intervention en cours se termine.')
    _exiger_equipe(user, 'L\'exécution des ordres de travail', ot)
    _exiger(ot.externe or ot.temps.exists(), 'Saisissez les temps passés sur l\'intervention.')
    if ot.correctif():
        _exiger(ot.cause_id and ot.remede.strip(), 'Une panne se documente : indiquez sa cause et le remède apporté.')
    ot.fin = ot.fin or maintenant()
    if ot.arret_debut and not ot.arret_fin:
        ot.arret_fin = ot.fin                         # remise en service à la fin de l'intervention
    _valider(ot)
    ot.statut = 'TERMINE'
    ot.save()
    journaliser(user, ot, 'Fin de l\'intervention')
    qui = 'le gestionnaire de flotte' if ot.externe and ot.equipement.niveau == 'VEHICULE' else 'le responsable maintenance'
    return f'{ot.numero} terminé : à clôturer par {qui}.'


def reprendre(ot, user=None, data=None):
    """La validation technique refuse : l'intervention reprend."""
    _exiger(ot.statut == 'TERMINE', 'Seule une intervention terminée se renvoie en exécution.')
    _exiger_responsable(user, 'La validation technique', ot)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez ce qui reste à faire.')
    ot.statut, ot.fin = 'EN_COURS', None
    ot.save()
    journaliser(user, ot, 'Renvoi en exécution', motif)
    return f'{ot.numero} renvoyé en exécution.'


@transaction.atomic
def cloturer(ot, user=None, data=None):
    """Clôture — validation technique par le responsable maintenance, mise à jour du plan préventif et des compteurs."""
    _exiger(ot.statut == 'TERMINE', 'Seule une intervention terminée se clôture.')
    _exiger_responsable(user, 'La clôture des ordres de travail', ot)
    data, jour = data or {}, aujourd_hui()
    releve = nombre(data['releve'], 'Le relevé du compteur est un nombre.') if str(data.get('releve') or '').strip() else None
    plan = ot.plan
    compteur = plan.compteur if plan is not None and plan.sur_compteur() else ot.equipement.compteurs.first()
    _exiger(releve is None or compteur is not None, 'Cet équipement n\'a pas de compteur à relever.')
    from .contrats import receptionner
    receptionner(ot, user)                            # RG-10.3 : la clôture d'un OT externalisé vaut réception
    ot.statut, ot.valide_par, ot.date_cloture = 'CLOTURE', _auteur(user), jour
    ot.save()
    if plan is not None:
        _realise(plan, ot, releve)
    if releve is not None:
        enregistrer_releve(compteur, jour, releve, user)
    journaliser(user, ot, 'Clôture', f'Relevé {quantite(releve)} {compteur.unite()}' if releve is not None else '')
    return f'{ot.numero} clôturé.' + (f' Prochaine échéance du plan : {plan.echeance()}.' if plan is not None else '')


@transaction.atomic
def annuler(ot, user=None, data=None):
    _exiger(ot.statut not in ('CLOTURE', 'ANNULE'), 'Cet ordre de travail est déjà clos.')
    _exiger(ot.statut in ('A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE'), 'Un ordre de travail démarré ne s\'annule plus : terminez-le.')
    _exiger_responsable(user, 'L\'annulation d\'un ordre de travail', ot)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif de l\'annulation.')
    _exiger(ot.commande is None or ot.commande.statut == 'REFUSEE',
            f'La prestation est commandée ({ot.commande.numero if ot.commande else ""}) : l\'ordre de travail ne s\'annule plus.')
    if ot.externe:                                    # la demande de la prestation, pas encore commandée, est retirée
        from achats import services as acs
        for da in ot.demandes_achat.filter(statut='SOUMISE'):
            acs.refuser_demande(da, user, {'motif': f'{ot.numero} annulé : {motif}'})
        for da in ot.demandes_achat.filter(statut='APPROUVEE'):       # l'appel d'offres en cours s'arrête
            da.statut = 'REFUSEE'
            da.save()
            journaliser(user, da, 'Retrait', f'{ot.numero} annulé : {motif}')
    ot.statut = 'ANNULE'
    ot.save()
    if ot.plan is not None:
        _sauter(ot.plan)
    journaliser(user, ot, 'Annulation', motif)
    return f'{ot.numero} annulé.' + (f' Prochaine échéance du plan : {ot.plan.echeance()}.' if ot.plan is not None else '')


# ---------------------------------------------------------------- Demande d'intervention (§ 10.5)

def _relevee(priorite):
    return PRIORITES[max(RANG[priorite] - 1, 0)][0]


@transaction.atomic
def accepter(di, user=None, data=None):
    """La demande devient un OT : planifié à l'ordinaire, ou traité en urgence si l'équipement est critique et à l'arrêt."""
    _exiger(di.statut == 'NOUVELLE', 'Cette demande est déjà qualifiée.')
    _exiger_responsable(user, 'La qualification des demandes d\'intervention')
    choisi = (data or {}).get('type')
    type_ = (TypeMaintenance.objects.filter(pk=choisi, actif=True).first() if str(choisi or '').isdigit() else None) \
        or TypeMaintenance.objects.filter(famille='CORRECTIF', actif=True).first()
    _exiger(type_ is not None, 'Aucun type de maintenance corrective n\'est paramétré.')
    equipement = di.equipement
    urgence = equipement.criticite == 'CRITIQUE' and di.arret
    priorite = PRIORITE_DE[equipement.criticite]
    if urgence:
        priorite = 'URGENTE'
    elif di.urgence == 'URGENTE':
        priorite = _relevee(priorite)
    ot = OrdreTravail.objects.create(
        date=aujourd_hui(), equipement=equipement, type=type_, priorite=priorite, origine='DEMANDE', demande=di,
        description=di.symptome, arret_debut=di.date if di.arret else None, statut='PLANIFIE' if urgence else 'A_PLANIFIER',
        date_prevue=aujourd_hui() if urgence else None)
    di.statut, di.qualifie_par = 'ACCEPTEE', _auteur(user)
    di.save()
    journaliser(user, di, 'Qualification', f'{ot.numero} — priorité {ot.get_priorite_display().lower()}')
    if urgence:
        return f'{ot.numero} créé et traité en urgence : équipement critique à l\'arrêt.'
    return f'{ot.numero} créé : à planifier.'


def rejeter(di, user=None, data=None):
    _exiger(di.statut == 'NOUVELLE', 'Cette demande est déjà qualifiée.')
    _exiger_responsable(user, 'La qualification des demandes d\'intervention')
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif du rejet.')
    di.statut, di.qualifie_par, di.motif_rejet = 'REJETEE', _auteur(user), motif[:200]
    di.save()
    journaliser(user, di, 'Rejet', motif)
    return f'Demande {di.numero} rejetée.'


# ---------------------------------------------------------------- Pièces critiques (§ 10.8)

@transaction.atomic
def reapprovisionner(piece, user=None, data=None):
    _exiger_responsable(user, 'Le réapprovisionnement des pièces critiques')
    mag = entrepot('MAGASIN', piece.usine)
    _exiger(en_commande(piece.article, mag) <= 0, f'Un réapprovisionnement de {piece.article.designation} est déjà en cours.')
    da = demande_achat(f'Réapprovisionnement de la pièce critique {piece.article.designation}', mag,
                       [(piece.article, piece.quantite_reappro)], user)
    return f'Demande d\'achat {da.numero} émise : {quantite(piece.quantite_reappro)} {piece.article.unite}.'
