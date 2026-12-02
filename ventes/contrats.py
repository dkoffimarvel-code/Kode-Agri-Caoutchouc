"""Contrats logistiques (M5-1) : la signature de la direction vaut approbation des commandes d'appel aux prix du contrat."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from core.crud import a_role
from core.ecrans import ADMIN, DG
from core.models import ErreurMetier, Parametre, Tiers, journaliser, vider_cache_parametres

from .models import ContratLogistique, SousContrat, TarifLogistique

SIGNATAIRES = [DG, ADMIN]

# Anciens paramètres généraux des frais logistiques (avant M5-1) : prestation reprise et valeur par défaut d'alors.
ANCIENS_TARIFS = {
    'TARIF_VOYAGE_SIMPLE': ('VOYAGE_SIMPLE', '150000'),
    'TARIF_VOYAGE_BITRAIN': ('VOYAGE_BITRAIN', '250000'),
    'FORFAIT_TRANSFERT_PORT': ('TRANSFERT_PORT', '75000'),
    'FORFAIT_FRANCHISE': ('FRANCHISE', '25000'),
    'STOCKAGE_HORS_FRANCHISE': ('HORS_FRANCHISE', '5000'),
    'FRAIS_TRANSIT_CONTENEUR': ('TRANSIT', '120000'),
}
PRESTATIONS_TRANSPORTEUR = ('VOYAGE_SIMPLE', 'VOYAGE_BITRAIN', 'TRANSFERT_PORT', 'FRANCHISE', 'HORS_FRANCHISE')
PRESTATIONS_TRANSITAIRE = ('TRANSIT',)
OBJET_REPRISE = 'Reprise des tarifs des paramètres généraux'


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


def _montant(texte, defaut):
    try:
        return Decimal(str(texte).replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        return Decimal(defaut)


def _veille_du_meme_jour_l_an_prochain(d):
    try:
        meme_jour = d.replace(year=d.year + 1)
    except ValueError:                                   # 29 février
        meme_jour = date(d.year + 1, 3, 1)
    return meme_jour - timedelta(days=1)


@transaction.atomic
def reprendre_anciens_tarifs():
    """Mise à jour d'une base existante (M5-1) : chaque transporteur des voyages et chaque transitaire des sous-contrats
    sans contrat logistique en reçoit un, en brouillon, aux anciens tarifs des paramètres généraux ; la direction le
    signe pour que ses prestations soient de nouveau commandées d'office. Les anciens paramètres sont ensuite supprimés.
    Rejouable : sans ancien paramètre en base, rien n'est fait. Renvoie les contrats créés."""
    anciens = dict(Parametre.objects.filter(cle__in=ANCIENS_TARIFS).values_list('cle', 'valeur'))
    if not anciens:
        return []
    prix = {prestation: _montant(anciens.get(cle, defaut), defaut) for cle, (prestation, defaut) in ANCIENS_TARIFS.items()}
    roles = {}
    for t in Tiers.objects.filter(voyages__isnull=False).distinct().order_by('pk'):
        roles.setdefault(t, []).extend(PRESTATIONS_TRANSPORTEUR)
    for t in Tiers.objects.filter(pk__in=SousContrat.objects.exclude(transitaire=None).values('transitaire')).order_by('pk'):
        roles.setdefault(t, []).extend(PRESTATIONS_TRANSITAIRE)
    debut = timezone.localdate()
    contrats = []
    for prestataire, prestations in roles.items():
        if ContratLogistique.objects.filter(prestataire=prestataire).exists():
            continue
        contrat = ContratLogistique.objects.create(prestataire=prestataire, objet=OBJET_REPRISE, date_debut=debut,
                                                   date_fin=_veille_du_meme_jour_l_an_prochain(debut))
        for prestation in prestations:
            if prix[prestation] > 0:
                TarifLogistique.objects.create(contrat=contrat, prestation=prestation, prix_unitaire=prix[prestation])
        journaliser(None, contrat, 'Reprise', 'Tarifs repris des paramètres généraux : contrat à signer par la direction')
        contrats.append(contrat)
    Parametre.objects.filter(cle__in=ANCIENS_TARIFS).delete()
    vider_cache_parametres()
    return contrats
