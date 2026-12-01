"""Contrats de maintenance et prestataires externes (§ 10.6) : les trois circuits d'achat d'une prestation, la clôture de
l'OT externalisé qui vaut réception (RG-10.3), le contrôle des factures par le responsable maintenance et leur suivi (§ 10.8).

Les achats (module 2) ignorent la maintenance : ils signalent l'approbation d'une demande, la création et la validation
d'une commande ; la maintenance y répond ici (voir `apps.py`).
"""
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q

from core.crud import a_role
from core.ecrans import ACHATS, ADMIN, COMPTA, DG
from core.models import ZERO, Article, ErreurMetier, Tiers, journaliser, param
from . import services as s
from .models import ContratMaintenance, OrdreTravail, TypeMaintenance, quantite

DIRECTION = [DG, ADMIN]
SIGNATAIRES = DIRECTION
COMMANDE_VISITES = [ACHATS, ADMIN]
FACTURATION = [COMPTA, ADMIN]
EN_ATTENTE = ('BROUILLON', 'SOUMISE')                  # commande émise, pas encore confirmée


def _exiger_role(user, roles, message):
    s._exiger(user is None or a_role(user, roles), message)


def _montant(valeur):
    return f'{quantite(valeur)} FCFA'


# ---------------------------------------------------------------- Le contrat

def signer(contrat, user=None, data=None):
    """La signature par la direction met le contrat en vigueur : elle vaut approbation des commandes qu'il encadre."""
    s._exiger(contrat.statut == 'BROUILLON', 'Ce contrat est déjà signé.')
    _exiger_role(user, SIGNATAIRES, 'La signature d\'un contrat de maintenance revient à la direction.')
    s._valider(contrat)
    contrat.statut, contrat.signe_par, contrat.date_signature = 'ACTIF', s._auteur(user), s.aujourd_hui()
    contrat.save()
    journaliser(user, contrat, 'Signature')
    return f'Contrat {contrat.numero} signé : en vigueur du {contrat.date_debut:%d/%m/%Y} au {contrat.date_fin:%d/%m/%Y}.'


def clore(contrat, user=None, data=None):
    s._exiger(contrat.statut == 'ACTIF', 'Seul un contrat en vigueur se clôt.')
    _exiger_role(user, s.RESPONSABLES + [DG], 'La clôture d\'un contrat revient au responsable maintenance ou à la direction.')
    contrat.statut = 'CLOS'
    contrat.save()
    journaliser(user, contrat, 'Clôture')
    return f'Contrat {contrat.numero} clos : il ne couvre plus de nouvelle intervention.'


# ---------------------------------------------------------------- OT → demande d'achat → commande (§ 10.6, cas 1 et 2)

def _objet(ot):
    return f'Prestation pour l\'{ot.numero} — {ot.equipement.designation}'


def _choisi(modele, valeur, **filtres):
    return modele.objects.filter(pk=valeur, **filtres).first() if str(valeur or '').isdigit() else None


@transaction.atomic
def externaliser(ot, user=None, data=None):
    """Le responsable maintenance confie l'OT à un prestataire. Sous contrat à l'intervention : demande d'achat pré-remplie
    au tarif du contrat, convertie en commande à son approbation. Sous forfait : rien à acheter. Sans contrat : demande
    d'achat de la prestation, mise en concurrence par un appel d'offres après approbation."""
    from achats import services as acs
    from achats.models import Offre
    s._exiger(ot.statut in ('A_PLANIFIER', 'PLANIFIE'), 'Seul un ordre de travail qui n\'a pas commencé se confie à un prestataire.')
    s._exiger(not ot.externe, f'{ot.numero} est déjà confié à un prestataire.')
    s._exiger(ot.equipement.niveau != 'VEHICULE', 'Un véhicule se confie à un garage par le parc automobile (RG-11.2) : '
                                                  'action « Confier à un garage ».')
    s._exiger_responsable(user, 'Le recours à un prestataire externe')
    data, jour = data or {}, s.aujourd_hui()
    contrat = _choisi(ContratMaintenance, data.get('contrat'))
    mag, centre = s.magasin(ot.equipement), ot.equipement.centre_cout
    if contrat is not None:
        s._exiger(contrat.en_vigueur(jour), f'Le contrat {contrat.numero} n\'est pas en vigueur.')
        s._exiger(contrat.couvre(ot.equipement), f'Le contrat {contrat.numero} ne couvre pas {ot.equipement.designation}.')
        ot.externe, ot.contrat, ot.prestataire = True, contrat, contrat.prestataire
        ot.save()
        if contrat.type == 'FORFAIT':
            journaliser(user, ot, 'Externalisation', f'Forfait {contrat.numero} — {contrat.prestataire.nom}')
            return (f'{ot.numero} confié à {contrat.prestataire.nom} au titre du forfait {contrat.numero} : rien à commander, '
                    'l\'OT justifie le service fait.')
        da = s.demande_achat(_objet(ot), mag, [(contrat.article, 1, centre)], user, ot.date_prevue, ot)
        offre = Offre.objects.create(demande=da, fournisseur=contrat.prestataire, date=jour, reference=contrat.numero,
                                     conditions=f'Contrat {contrat.numero}')
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=contrat.prix_intervention)
        journaliser(user, ot, 'Externalisation', f'Contrat {contrat.numero} — demande d\'achat {da.numero}')
        return (f'{ot.numero} confié à {contrat.prestataire.nom} sous le contrat {contrat.numero} : demande d\'achat {da.numero} '
                f'pré-remplie au tarif du contrat ({_montant(contrat.prix_intervention)}), soumise à approbation.')
    article = _choisi(Article, data.get('article'), type_achat='SERVICE')
    s._exiger(article is not None, 'Sans contrat, indiquez la prestation à acheter (un article de service).')
    prestataire = _choisi(Tiers, data.get('prestataire'), type='FRAIS_GENERAUX', actif=True)
    ot.externe, ot.prestataire = True, prestataire
    ot.save()
    da = s.demande_achat(_objet(ot), mag, [(article, 1, centre)], user, ot.date_prevue, ot)
    journaliser(user, ot, 'Externalisation', f'Appel d\'offres — demande d\'achat {da.numero}')
    pressenti = f' (prestataire pressenti : {prestataire.nom})' if prestataire else ''
    return (f'{ot.numero} confié à un prestataire externe{pressenti} : demande d\'achat {da.numero} soumise ; après son '
            'approbation, les achats mettent les fournisseurs en concurrence.')


def demande_approuvee(sender=None, demande=None, user=None, **kwargs):
    """Cas 1 — la demande d'une intervention sous contrat est approuvée : l'offre au tarif du contrat est retenue d'office,
    la commande est créée."""
    from achats import services as acs
    ot = demande.ordre_travail
    if ot is None or not ot.externe or ot.contrat_id is None or ot.statut == 'ANNULE':
        return
    offre = demande.offres.first()                    # l'offre au tarif du contrat, préparée avec la demande
    if offre is not None and offre.complete():
        acs.retenir_offre(offre, user)


def commande_creee(sender=None, commande=None, user=None, **kwargs):
    """Cas 1 et 2 — la commande de la prestation référence l'OT, qui prend le fournisseur retenu (il peut différer du
    prestataire pressenti)."""
    demande = commande.demande
    ot = demande.ordre_travail if demande is not None else None
    if ot is None or not ot.externe or not commande.lignes.filter(article__type_achat='SERVICE').exists():
        return
    ot.commande, ot.prestataire = commande, commande.fournisseur
    ot.save()
    if ot.contrat_id:                                 # la commande passée sous le contrat le référence
        commande.contrat_maintenance = ot.contrat
        commande.save()
    journaliser(user, ot, 'Commande de la prestation', f'{commande.numero} — {commande.fournisseur.nom}')


# ---------------------------------------------------------------- Commande → OT : la visite contractuelle (§ 10.6, cas 3)

def _visite_en_attente(contrat):
    return contrat.commandes.filter(demande__isnull=True, statut__in=EN_ATTENTE).exists()


def visites_a_commander(jour=None):
    """Visites prévues par un contrat à l'intervention, à l'approche de leur échéance, et pas encore commandées."""
    jour = jour or s.aujourd_hui()
    horizon = jour + timedelta(days=int(param('MAINTENANCE_ANTICIPATION')))
    contrats = ContratMaintenance.objects.filter(statut='ACTIF', type='INTERVENTION', prochaine_visite__lte=horizon).select_related(
        'prestataire', 'equipement')
    return [c for c in contrats if c.prochaine_visite <= c.date_fin and not _visite_en_attente(c)]


@transaction.atomic
def commander_visite(contrat, user=None, data=None):
    """Les achats commandent la visite à sa date : la commande s'appuie sur l'approbation donnée à la signature du contrat,
    sans demande d'achat ; sa validation crée l'OT."""
    from achats import services as acs
    from achats.models import CommandeAchat, LigneCommande
    _exiger_role(user, COMMANDE_VISITES, 'La commande d\'une visite contractuelle revient aux achats.')
    s._exiger(contrat.type == 'INTERVENTION' and contrat.prochaine_visite,
              'Ce contrat ne prévoit pas de visite à commander (un forfait planifie ses visites par un plan préventif).')
    s._exiger(contrat.en_vigueur(contrat.prochaine_visite), f'La visite du {contrat.prochaine_visite:%d/%m/%Y} sort du contrat en vigueur.')
    s._exiger(not _visite_en_attente(contrat), f'La visite du {contrat.prochaine_visite:%d/%m/%Y} est déjà commandée.')
    commande = CommandeAchat.objects.create(fournisseur=contrat.prestataire, date=s.aujourd_hui(), entrepot=s.magasin(contrat.equipement),
                                            contrat_maintenance=contrat, conditions=f'Contrat {contrat.numero}')
    LigneCommande.objects.create(commande=commande, article=contrat.article, quantite=1, prix_unitaire=contrat.prix_intervention,
                                 centre_cout=contrat.equipement.centre_cout)
    acs.soumettre_commande(commande)
    journaliser(user, commande, 'Visite contractuelle', f'{contrat.numero} — visite du {contrat.prochaine_visite:%d/%m/%Y}')
    return (f'Commande {commande.numero} émise pour la visite du {contrat.prochaine_visite:%d/%m/%Y} : sa validation crée l\'ordre '
            'de travail.')


def commande_validee(sender=None, commande=None, user=None, **kwargs):
    """La commande d'une visite contractuelle est validée : l'OT préventif externalisé naît, la visite suivante s'annonce."""
    contrat = commande.contrat_maintenance
    if contrat is None or commande.demande_id is not None or not contrat.prochaine_visite or commande.ordres_travail.exists():
        return                                        # pas une visite : la commande d'un OT déjà confié, ou d'une tournée
    type_ = contrat.type_visites or TypeMaintenance.objects.filter(actif=True, famille='PREVENTIF', declencheur='CALENDRIER').first()
    s._exiger(type_ is not None, 'Aucun type de maintenance préventive à date n\'est actif pour la visite.')
    ot = OrdreTravail.objects.create(
        equipement=contrat.equipement, type=type_, priorite=s.PRIORITE_DE[contrat.equipement.criticite], origine='CONTRAT',
        description=f'Visite contractuelle — {contrat.objet}', date_prevue=contrat.prochaine_visite, statut='PLANIFIE',
        externe=True, contrat=contrat, prestataire=contrat.prestataire, commande=commande)
    contrat.prochaine_visite = contrat.visite_suivante(contrat.prochaine_visite)
    contrat.save()
    journaliser(user, ot, 'Création', f'Visite du contrat {contrat.numero} — commande {commande.numero}')


# ---------------------------------------------------------------- RG-10.3 : réception à la clôture, facture et contrôle

def receptionner(ot, user=None):
    """La clôture d'un OT externalisé vaut réception de la prestation : le bon de réception de travaux de sa commande est
    validé à la date de clôture, la charge constatée — et la facture autorisée."""
    from achats import services as acs
    if not ot.externe or (ot.contrat_id and ot.contrat.type == 'FORFAIT'):
        return
    commande = ot.commande
    s._exiger(commande is not None and commande.statut in ('VALIDEE', 'SOLDEE'),
              f'La prestation de l\'{ot.numero} n\'est pas encore commandée : la clôture vaut réception d\'une commande validée.')
    for reception in commande.receptions.filter(type='TRAVAUX', statut='A_RECEVOIR'):
        reception.date = s.aujourd_hui()                  # enregistrée avec la validation
        acs.valider_reception(reception, user)


def de_maintenance(facture):
    """Facture d'une prestation de maintenance : forfait d'un contrat, ou réception d'une commande liée à un OT ou à un
    contrat — hors parc automobile, dont l'écart est signalé à l'acheteur (RG-11.3)."""
    from parc.prestations import du_parc
    return facture.lignes.filter(Q(contrat_maintenance__isnull=False)
                                 | Q(ligne_reception__reception__commande__ordres_travail__isnull=False)
                                 | Q(ligne_reception__reception__commande__contrat_maintenance__isnull=False)).exists() \
        and not du_parc(facture)


def valider_ecart(facture, user=None, data=None):
    """RG-10.3 — l'écart d'une facture de maintenance au-delà de la tolérance la bloque jusqu'à la validation du
    responsable maintenance : elle est alors comptabilisée."""
    from compta import services as cs
    s._exiger(facture.statut == 'EN_CONTROLE', 'Cette facture n\'est pas bloquée.')
    s._exiger(de_maintenance(facture), 'Cette facture ne relève pas de la maintenance.')
    s._exiger_responsable(user, 'La validation de l\'écart d\'une facture de maintenance')
    motif = ((data or {}).get('motif') or '').strip()
    s._exiger(motif, 'Indiquez ce qui justifie l\'écart.')
    cs.accepter_ecart(facture, user, {'motif': motif})
    return f'Écart validé : la facture {facture.reference} de {facture.fournisseur.nom} est comptabilisée.'


@transaction.atomic
def facturer_forfait(contrat, user=None, data=None):
    """Contrat forfaitaire — la facture est périodique et indépendante du nombre d'OT : elle se saisit pour sa période,
    rapprochée du forfait du contrat."""
    from compta.models import FactureFournisseur, LigneFacture
    _exiger_role(user, FACTURATION, 'La saisie des factures fournisseurs revient à la comptabilité.')
    s._exiger(contrat.type == 'FORFAIT', 'Seul un contrat forfaitaire se facture par période.')
    s._exiger(contrat.statut in ('ACTIF', 'CLOS'), 'Un contrat non signé ne se facture pas.')
    data = data or {}
    reference = (data.get('reference') or '').strip()
    s._exiger(reference, 'Indiquez le numéro de la facture du prestataire.')
    jour = s._date(data.get('date'), 'Indiquez la date de la facture.')
    periode = s._date(f'{data.get("periode") or ""}-01', 'Indiquez la période facturée (mois).')
    s._exiger(contrat.date_debut.replace(day=1) <= periode <= contrat.date_fin, 'Cette période sort du contrat.')
    montant = s.nombre(data.get('montant'), 'Le montant de la facture est un nombre.')
    s._exiger(montant > 0, 'Le montant de la facture est positif.')
    deja = LigneFacture.objects.filter(contrat_maintenance=contrat, periode=periode).select_related('facture').first()
    s._exiger(deja is None, f'La période {periode:%m/%Y} est déjà facturée ({deja.facture.numero if deja else ""}).')
    s._exiger(not FactureFournisseur.objects.filter(fournisseur=contrat.prestataire, reference=reference).exists(),
              'Cette référence de facture existe déjà pour ce prestataire.')
    facture = FactureFournisseur.objects.create(fournisseur=contrat.prestataire, reference=reference, date=jour)
    LigneFacture.objects.create(facture=facture, libelle=f'Forfait {contrat.numero} — {contrat.objet} — {periode:%m/%Y}'[:200],
                                compte=contrat.article.famille.compte_charge, centre_cout=contrat.equipement.centre_cout,
                                quantite=1, prix_unitaire=montant, quantite_attendue=1, prix_attendu=contrat.montant_forfait,
                                contrat_maintenance=contrat, periode=periode)
    journaliser(user, facture, 'Création', f'Forfait {contrat.numero} — {periode:%m/%Y}')
    return f'Facture {facture.numero} préparée pour le forfait de {periode:%m/%Y} : à rapprocher et valider.'


# ---------------------------------------------------------------- Suivi des factures (§ 10.8)

def suivi_factures(debut, fin):
    """Rapprochement commande / OT / facture des prestations à l'intervention, factures des forfaits de la période avec les
    OT qui justifient le service fait, et factures bloquées en attente du responsable maintenance."""
    from compta.models import FactureFournisseur, LigneFacture
    interventions = []
    ordres = (OrdreTravail.objects.filter(commande__isnull=False).exclude(equipement__niveau='VEHICULE')   # le parc suit les siens
              .filter(Q(date_cloture__range=(debut, fin)) | Q(statut__in=OrdreTravail.OUVERTS))
              .select_related('equipement', 'prestataire', 'commande', 'contrat'))
    for ot in ordres:
        lignes = list(LigneFacture.objects.filter(ligne_reception__reception__commande=ot.commande).select_related('facture'))
        factures = sorted({l.facture for l in lignes}, key=lambda f: f.pk)
        engage = ot.commande.total_fcfa()
        facture_ht = sum(((l.montant() * l.facture.taux_change).quantize(ZERO) for l in lignes), ZERO)
        interventions.append({'ot': ot, 'commande': ot.commande, 'engage': engage, 'factures': factures, 'facture_ht': facture_ht, 'ecart': facture_ht - engage if factures else None,
                              'bloquee': any(f.statut == 'EN_CONTROLE' for f in factures),
                              'etape': _etape(ot, factures)})
    forfaits = []
    for contrat in ContratMaintenance.objects.filter(type='FORFAIT', date_debut__lte=fin, date_fin__gte=debut).exclude(
            statut='BROUILLON').exclude(equipement__niveau='VEHICULE').select_related('prestataire', 'equipement'):
        lignes = list(LigneFacture.objects.filter(contrat_maintenance=contrat, periode__range=(debut.replace(day=1), fin))
                      .select_related('facture'))
        forfaits.append({'contrat': contrat, 'factures': sorted({l.facture for l in lignes}, key=lambda f: f.date),
                         'lignes': lignes,
                         'ordres': list(contrat.ordres.filter(statut='CLOTURE', date_cloture__range=(debut, fin)).select_related('equipement'))})
    bloquees = [f for f in FactureFournisseur.objects.filter(statut='EN_CONTROLE').select_related('fournisseur') if de_maintenance(f)]
    return {'interventions': interventions, 'forfaits': forfaits, 'bloquees': bloquees}


def _etape(ot, factures):
    if any(f.statut == 'EN_CONTROLE' for f in factures):
        return 'Facture bloquée : écart à valider'
    if factures and all(f.statut not in ('BROUILLON', 'EN_CONTROLE') for f in factures):
        return 'Facturé'
    if ot.statut == 'CLOTURE':
        return 'Réceptionné : à facturer'
    if ot.commande.statut == 'VALIDEE':
        return 'Commandé : intervention en cours'
    return 'Commande à valider'
