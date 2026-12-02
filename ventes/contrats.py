"""Contrats logistiques (M5-1) : la signature de la direction vaut approbation des commandes d'appel aux prix du contrat."""
from django.utils import timezone

from core.crud import a_role
from core.ecrans import ADMIN, DG
from core.models import ErreurMetier, journaliser

from .models import ContratLogistique

SIGNATAIRES = [DG, ADMIN]


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def signer_contrat(contrat, user=None, data=None):
    _exiger(contrat.statut == 'BROUILLON', 'Ce contrat est déjà signé.')
    _exiger(user is None or a_role(user, SIGNATAIRES),
            'La signature d\'un contrat logistique revient à la direction générale.')
    _exiger(contrat.tarifs.exists(), 'Saisissez au moins un tarif avant de signer.')
    autre = ContratLogistique.objects.filter(prestataire=contrat.prestataire, statut='SIGNE', date_debut__lte=contrat.date_fin,
                                             date_fin__gte=contrat.date_debut).exclude(pk=contrat.pk).first()
    _exiger(autre is None, f'Le contrat {getattr(autre, "numero", "")} de {contrat.prestataire.nom} est déjà signé pour une '
                           'partie de cette période : clôturez-le ou changez les dates.')
    contrat.statut, contrat.date_signature = 'SIGNE', timezone.localdate()
    contrat.signe_par = user if getattr(user, 'pk', None) else None
    contrat.save()
    journaliser(user, contrat, 'Signature')
    return (f'Contrat {contrat.numero} signé : ses tarifs valident d\'office les commandes d\'appel du '
            f'{contrat.date_debut:%d/%m/%Y} au {contrat.date_fin:%d/%m/%Y}.')


def clore_contrat(contrat, user=None, data=None):
    _exiger(contrat.statut == 'SIGNE', 'Seul un contrat signé se clôt.')
    contrat.statut = 'CLOS'
    contrat.save()
    journaliser(user, contrat, 'Clôture')
    return (f'Contrat {contrat.numero} clos : les frais de {contrat.prestataire.nom} passent désormais en commandes à '
            'compléter par les achats.')


def contrat_en_vigueur(prestataire, d):
    """Le contrat signé du prestataire qui couvre cette date (il n'y en a qu'un)."""
    return ContratLogistique.objects.filter(prestataire=prestataire, statut='SIGNE', date_debut__lte=d,
                                            date_fin__gte=d).first()


def tarif(prestataire, prestation, d):
    """(contrat, prix unitaire) de la prestation au contrat en vigueur à cette date, ou None faute de contrat ou de tarif."""
    contrat = contrat_en_vigueur(prestataire, d)
    ligne = contrat and contrat.tarifs.filter(prestation=prestation, prix_unitaire__gt=0).first()
    return (contrat, ligne.prix_unitaire) if ligne else None
