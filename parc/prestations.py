"""Prestations confiées à un garage ou à un transporteur (§ 11.2.1, RG-11.2 à RG-11.4).

L'OT — ou la tournée — part toujours en premier. Auprès d'un fournisseur ponctuel, il génère une demande d'achat déjà
approuvée (le diagnostic vaut justification), avec la cotation initiale du prestataire pressenti, que les achats mettent en
concurrence par un appel d'offres avant de commander. Sous contrat-cadre, il appelle directement la commande, approuvée par
la signature du contrat. L'exécution peut démarrer avant ; la clôture exige la commande approuvée et vaut réception
(RG-11.3). La facture est rapprochée de la commande et de la réception : un écart la bloque et il est signalé à l'acheteur.
"""
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.crud import a_role
from core.ecrans import ACHATS, ADMIN, PARC, RESP_MAINT
from core.models import Article, Tiers, en_devise_societe, entrepot, journaliser, montant_affiche
from maintenance import services as ms
from maintenance.models import ContratMaintenance
from .services import GESTIONNAIRES, _exiger, _exiger_role

CONFIENT = [PARC, RESP_MAINT, ADMIN]                  # qui qualifie l'OT d'un véhicule « intervention externe »
ACHETEURS = [ACHATS, ADMIN]                           # à qui l'écart d'une facture est signalé (RG-11.3)


def _choisi(modele, valeur, **filtres):
    return modele.objects.filter(pk=valeur, **filtres).first() if str(valeur or '').isdigit() else None


def _demande_approuvee(objet, entrepot_, article, centre, user, date_besoin, ot=None, affectation=None, prestataire=None, cotation=None):
    """RG-11.2 — la demande d'achat naît approuvée ; la cotation initiale du prestataire pressenti en est la première offre."""
    from achats import services as acs
    from achats.models import Offre
    da = ms.demande_achat(objet, entrepot_, [(article, 1, centre)], user, date_besoin, ot)
    da.affectation = affectation                      # enregistrée avec l'approbation
    acs.approuver_demande(da, None)
    journaliser(user, da, 'Approbation d\'office', 'RG-11.2 : la qualification de l\'intervention vaut justification')
    if prestataire is not None and cotation:
        offre = Offre.objects.create(demande=da, fournisseur=prestataire, date=ms.aujourd_hui(), reference='Cotation initiale',
                                     conditions='Cotation initiale du prestataire pressenti')
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=cotation)
    return da


def _commande_d_appel(contrat, objet, entrepot_, centre):
    """Sous contrat-cadre, ni demande d'achat ni appel d'offres : la commande d'appel, au tarif du contrat."""
    from achats.models import CommandeAchat, LigneCommande
    commande = CommandeAchat.objects.create(fournisseur=contrat.prestataire, date=ms.aujourd_hui(), entrepot=entrepot_,
                                            contrat_maintenance=contrat, conditions=f'Contrat-cadre {contrat.numero}')
    LigneCommande.objects.create(commande=commande, article=contrat.article, quantite=1, prix_unitaire=contrat.prix_intervention,
                                 centre_cout=centre)
    journaliser(None, commande, 'Commande d\'appel', objet[:200])
    return commande


def _approuver(commande, user):
    """La signature du contrat-cadre par la direction vaut approbation de ses commandes d'appel."""
    from achats import services as acs
    acs.soumettre_commande(commande)
    acs.valider_commande(commande, None)
    journaliser(user, commande, 'Approbation', f'Contrat-cadre {commande.contrat_maintenance.numero}, signé par la direction')


def _cotation(data, prestataire, qui):
    texte = str(data.get('cotation') or '').strip()
    if not texte:
        return None
    montant = ms.nombre(texte, 'La cotation est un montant.')
    _exiger(montant > 0, 'La cotation est un montant positif.')
    _exiger(prestataire is not None, f'Indiquez {qui} dont la cotation est saisie.')
    return montant


def _contrat_valable(contrat, equipement=None):
    _exiger(contrat.en_vigueur(ms.aujourd_hui()), f'Le contrat {contrat.numero} n\'est pas en vigueur.')
    if equipement is not None:
        _exiger(contrat.couvre(equipement), f'Le contrat {contrat.numero} ne couvre pas {equipement.designation}.')
    else:
        _exiger(contrat.flotte, f'Le contrat {contrat.numero} ne couvre pas les tournées de la flotte.')


# ---------------------------------------------------------------- L'OT d'un véhicule confié à un garage

@transaction.atomic
def confier(ot, user=None, data=None):
    """RG-11.2 — l'OT d'un véhicule qualifié « intervention externe », à sa création ou au diagnostic."""
    _exiger_role(user, CONFIENT, 'Confier un véhicule à un garage revient au parc automobile ou au responsable maintenance.')
    _exiger(ot.equipement.niveau == 'VEHICULE', 'Seul un véhicule ou un engin du parc automobile se confie à un garage.')
    _exiger(not ot.externe, f'{ot.numero} est déjà confié à un prestataire.')
    _exiger(ot.statut in ('A_PLANIFIER', 'PLANIFIE', 'EN_COURS'), 'Cet ordre de travail ne se confie plus à un garage.')
    data = data or {}
    magasin, centre = ms.magasin(ot.equipement), ot.equipement.centre_cout
    objet = f'Prestation de garage pour l\'{ot.numero} — {ot.equipement.designation}'
    contrat = _choisi(ContratMaintenance, data.get('contrat'))
    if contrat is not None:
        _contrat_valable(contrat, ot.equipement)
        ot.externe, ot.contrat, ot.prestataire = True, contrat, contrat.prestataire
        ot.save()
        if contrat.type == 'FORFAIT':
            journaliser(user, ot, 'Confié à un garage', f'Forfait {contrat.numero}')
            return (f'{ot.numero} confié à {contrat.prestataire.nom} au titre du forfait {contrat.numero} : rien à commander, '
                    'l\'OT justifie le service fait.')
        ot.commande = _commande_d_appel(contrat, objet, magasin, centre)
        ot.save()
        _approuver(ot.commande, user)
        journaliser(user, ot, 'Confié à un garage', f'Contrat-cadre {contrat.numero} — commande {ot.commande.numero}')
        return (f'{ot.numero} confié à {contrat.prestataire.nom} sous le contrat-cadre {contrat.numero} : commande {ot.commande.numero} '
                f'de {montant_affiche(ot.commande.total())}, approuvée par la signature du contrat.')
    article = _choisi(Article, data.get('article'), type_achat='SERVICE')
    _exiger(article is not None, 'Indiquez la prestation à acheter (un article de service), ou le contrat-cadre du garage.')
    prestataire = _choisi(Tiers, data.get('prestataire'), type='FRAIS_GENERAUX', actif=True)
    cotation = _cotation(data, prestataire, 'le garage pressenti')
    ot.externe, ot.prestataire = True, prestataire
    ot.save()
    da = _demande_approuvee(objet, magasin, article, centre, user, ot.date_prevue, ot=ot, prestataire=prestataire, cotation=cotation)
    journaliser(user, ot, 'Confié à un garage', f'Demande d\'achat {da.numero}')
    suite = (f', avec la cotation initiale de {prestataire.nom} ({montant_affiche(cotation)}) que les achats mettent en concurrence' if cotation
             else ' : les achats consultent les garages')
    return f'{ot.numero} confié à un garage : demande d\'achat {da.numero} approuvée d\'office (RG-11.2){suite}.'


# ---------------------------------------------------------------- La tournée confiée à un transporteur (RG-11.4)

def engagee(aff):
    """Commandée, ou sa demande d'achat lancée (une demande n'est retirée qu'à l'annulation de la tournée)."""
    return aff.commande_id is not None or aff.demandes_achat.exists()


def exiger_engagee(aff):
    _exiger(engagee(aff), 'Commandez d\'abord la tournée au transporteur (RG-11.4) : elle peut ensuite démarrer sans attendre la '
                          'commande.')


@transaction.atomic
def commander(aff, user=None, data=None):
    """RG-11.4 — la tournée confiée suit le circuit du § 11.2.1 : commande d'appel sous contrat-cadre, sinon demande d'achat
    déjà approuvée avec la cotation initiale du transporteur pressenti, mise en concurrence."""
    _exiger(aff.mode == 'EXTERNE', 'Seule une tournée confiée à un transporteur se commande.')
    _exiger(aff.statut in ('PLANIFIEE', 'EN_COURS'), 'Cette tournée ne se commande plus.')
    _exiger(not engagee(aff), f'La tournée {aff.numero} est déjà commandée.')
    _exiger_role(user, GESTIONNAIRES, 'La commande d\'une tournée revient au parc automobile.')
    _exiger(aff.beneficiaire_id is not None, 'Indiquez le centre bénéficiaire, qui porte le coût de la tournée (ou sa zone de collecte).')
    magasin = entrepot('MAGASIN', aff.beneficiaire.usine)
    objet = f'Tournée {aff.numero} — {aff.get_type_mission_display().lower()} : {aff.destination}'
    if aff.contrat_id:
        contrat = aff.contrat
        _contrat_valable(contrat)
        aff.commande, aff.prestataire = _commande_d_appel(contrat, objet, magasin, aff.beneficiaire), contrat.prestataire
        aff.save()
        _approuver(aff.commande, user)
        journaliser(user, aff, 'Commande de la tournée', f'Contrat-cadre {contrat.numero} — {aff.commande.numero}')
        return (f'Tournée {aff.numero} commandée à {contrat.prestataire.nom} sous le contrat-cadre {contrat.numero} : commande '
                f'{aff.commande.numero} de {montant_affiche(aff.commande.total())}, approuvée par la signature du contrat.')
    da = _demande_approuvee(objet, magasin, aff.article, aff.beneficiaire, user, timezone.localtime(aff.depart_prevu).date(),
                            affectation=aff, prestataire=aff.prestataire, cotation=aff.cotation)
    journaliser(user, aff, 'Commande de la tournée', f'Demande d\'achat {da.numero}')
    suite = (f', avec la cotation initiale de {aff.prestataire.nom} ({montant_affiche(aff.cotation)}) que les achats mettent en concurrence'
             if aff.prestataire_id and aff.cotation else ' : les achats consultent les transporteurs')
    return f'Tournée {aff.numero} : demande d\'achat {da.numero} approuvée d\'office (RG-11.2){suite}.'


def commande_creee(sender=None, commande=None, user=None, **kwargs):
    """La commande issue de l'appel d'offres d'une tournée lui revient, avec le transporteur retenu."""
    demande = commande.demande
    aff = demande.affectation if demande is not None else None
    if aff is None:
        return
    aff.commande, aff.prestataire = commande, commande.fournisseur
    aff.save()
    journaliser(user, aff, 'Commande de la tournée', f'{commande.numero} — {commande.fournisseur.nom}')


def receptionner(aff, user=None):
    """RG-11.3 et RG-11.4 — l'ordre de voyage se clôt sur la commande approuvée, réceptionnée par le système : service fait."""
    from achats import services as acs
    commande = aff.commande
    _exiger(commande is not None and commande.statut in ('VALIDEE', 'SOLDEE'),
            f'La tournée {aff.numero} n\'a pas encore de commande approuvée : sa clôture vaut réception d\'une commande validée '
            '(RG-11.3).')
    for reception in commande.receptions.filter(type='TRAVAUX', statut='A_RECEVOIR'):
        reception.date = ms.aujourd_hui()
        acs.valider_reception(reception, user)


def retirer(aff, user=None, motif=''):
    """À l'annulation, la demande pas encore commandée est retirée ; une commande engagée ne s'annule pas ainsi."""
    _exiger(aff.commande is None or aff.commande.statut == 'REFUSEE',
            f'La tournée est commandée ({aff.commande.numero if aff.commande else ""}) : elle ne s\'annule plus.')
    for da in aff.demandes_achat.filter(statut__in=('SOUMISE', 'APPROUVEE')):
        da.statut = 'REFUSEE'
        da.save()
        journaliser(user, da, 'Retrait', f'Tournée {aff.numero} annulée : {motif}')


# ---------------------------------------------------------------- Factures (RG-11.3)

def du_parc(facture):
    """Facture d'une prestation du parc : garage d'un véhicule, tournée confiée, contrat d'un véhicule ou de la flotte."""
    return facture.lignes.filter(Q(ligne_reception__reception__commande__ordres_travail__equipement__niveau='VEHICULE')
                                 | Q(ligne_reception__reception__commande__affectations__isnull=False)
                                 | Q(ligne_reception__reception__commande__contrat_maintenance__flotte=True)
                                 | Q(contrat_maintenance__flotte=True)
                                 | Q(contrat_maintenance__equipement__niveau='VEHICULE')).exists()


def factures_bloquees():
    from compta.models import FactureFournisseur
    return [f for f in FactureFournisseur.objects.filter(statut='EN_CONTROLE').select_related('fournisseur') if du_parc(f)]


def valider_ecart(facture, user=None, data=None):
    """RG-11.3 — l'écart d'une facture du parc, bloquée au rapprochement, est signalé à l'acheteur : une fois justifié (avoir
    obtenu, ou travaux en plus acceptés), il le valide et la facture est comptabilisée."""
    from compta import services as cs
    _exiger(facture.statut == 'EN_CONTROLE', 'Cette facture n\'est pas bloquée.')
    _exiger(du_parc(facture), 'Cette facture ne relève pas du parc automobile.')
    _exiger(user is None or a_role(user, ACHETEURS), 'L\'écart d\'une facture du parc automobile est signalé à l\'acheteur : '
                                                    'sa validation lui revient.')
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez ce qui justifie l\'écart.')
    cs.accepter_ecart(facture, user, {'motif': motif})
    return f'Écart validé : la facture {facture.reference} de {facture.fournisseur.nom} est comptabilisée.'


# ---------------------------------------------------------------- Suivi (§ 11.7)

def _etape(commande, demande, clos, factures, forfait=False):
    if forfait:
        return 'Forfait : rien à commander'
    if any(f.statut == 'EN_CONTROLE' for f in factures):
        return 'Facture bloquée : écart signalé à l\'acheteur'
    if factures and all(f.statut not in ('BROUILLON', 'EN_CONTROLE') for f in factures):
        return 'Facturé'
    if commande is None:
        if demande is None:
            return 'À commander'
        return f'Appel d\'offres en cours ({demande.offres.count()} offre(s))'
    if commande.statut in ('BROUILLON', 'SOUMISE', 'REFUSEE'):
        return 'Commande à approuver'
    return 'Réceptionné : à facturer' if clos else 'Commandé : en cours'


def _ligne(nature, objet, sujet, prestataire, demande, commande, clos, forfait=False):
    from compta.models import LigneFacture
    from core.models import ZERO
    lignes = list(LigneFacture.objects.filter(ligne_reception__reception__commande=commande).select_related('facture')) if commande else []
    factures = sorted({l.facture for l in lignes}, key=lambda f: f.pk)
    facture_ht = sum((en_devise_societe(l.montant(), l.facture.taux_change) for l in lignes), ZERO)
    engage = commande.total_fcfa() if commande is not None else None
    return {'nature': nature, 'objet': objet, 'sujet': sujet, 'prestataire': (commande.fournisseur if commande else prestataire),
            'demande': demande, 'commande': commande, 'engage': engage, 'factures': factures, 'facture_ht': facture_ht,
            'ecart': facture_ht - engage if factures and engage is not None else None,
            'etape': _etape(commande, demande, clos, factures, forfait)}


def suivi(debut, fin):
    """Prestations du parc confiées à l'extérieur : en cours d'achat (demande, appel d'offres, commande à approuver),
    commandées, clôturées en attente de facture, factures bloquées ou facturées — ouvertes, ou closes sur la période."""
    from maintenance.models import OrdreTravail
    from .models import Affectation
    lignes = []
    for ot in (OrdreTravail.objects.filter(equipement__niveau='VEHICULE', externe=True)          # ouverts, ou clos sur la période
               .filter(Q(date_cloture__range=(debut, fin)) | Q(statut__in=OrdreTravail.OUVERTS))
               .select_related('equipement', 'prestataire', 'commande__fournisseur', 'contrat').order_by('-date', '-id')):
        demande = ot.demandes_achat.order_by('-id').first()
        lignes.append(_ligne('Garage', ot, ot.equipement.designation, ot.prestataire, demande, ot.commande, ot.statut == 'CLOTURE',
                             forfait=bool(ot.contrat_id and ot.contrat.type == 'FORFAIT')))
    for aff in (Affectation.objects.filter(mode='EXTERNE')
                .filter(Q(retour_reel__date__range=(debut, fin)) | Q(statut__in=('PLANIFIEE', 'EN_COURS')))
                .select_related('prestataire', 'commande__fournisseur').order_by('-depart_prevu', '-id')):
        demande = aff.demandes_achat.order_by('-id').first()
        lignes.append(_ligne('Tournée', aff, f'{aff.get_type_mission_display()} — {aff.destination}', aff.prestataire, demande,
                             aff.commande, aff.statut == 'TERMINEE'))
    return {'lignes': lignes, 'bloquees': factures_bloquees()}
