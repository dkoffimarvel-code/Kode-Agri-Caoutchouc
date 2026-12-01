"""Module 8 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core import fne
from core.crud import a_role
from core.ecrans import ADMIN, COMPTA, DG

from .models import FactureClient, FactureFournisseur, LigneReleve, Reglement

EQUIPE = [COMPTA, ADMIN]
ARBITRES_ECARTS = [DG, ADMIN]           # action « Accepter l'écart » d'une facture fournisseur


def factures_bloquees():
    """Factures en contrôle dont l'écart revient à la direction : celles de la maintenance et du parc ont leur propre
    circuit (RG-10.3, RG-11.3)."""
    from maintenance.contrats import de_maintenance
    from parc.prestations import du_parc
    return [f for f in FactureFournisseur.objects.filter(statut='EN_CONTROLE') if not (de_maintenance(f) or du_parc(f))]


def taches(user):
    liste = []
    if a_role(user, ARBITRES_ECARTS):
        liste.append(('Factures fournisseurs bloquées par un écart', len(factures_bloquees()),
                      reverse('liste', args=['factures-fournisseurs']) + '?statut=EN_CONTROLE'))
    if a_role(user, EQUIPE):
        liste += [('Factures clients à valider', FactureClient.objects.filter(statut='BROUILLON').count(),
                   reverse('liste', args=['factures-clients']) + '?statut=BROUILLON'),
                  ('Règlements à valider', Reglement.objects.filter(statut='BROUILLON').count(),
                   reverse('liste', args=['reglements']) + '?statut=BROUILLON'),
                  ('Lignes de relevé bancaire en suspens', LigneReleve.objects.filter(mouvement__isnull=True).count(),
                   reverse('liste', args=['releves'])),
                  ('Documents à certifier par la FNE', len(fne.documents_en_attente()), reverse('fne-suivi'))]
    return liste
