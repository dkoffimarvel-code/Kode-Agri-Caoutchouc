"""Module 1 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core.crud import a_role
from core.ecrans import ADMIN, COLLECTE, COMPTA, DG

from .models import Avance, FactureAchatFDT, TicketPesee

COLLECTEURS = [COLLECTE, ADMIN]                 # import, contrôle et validation des tickets
APPROBATEURS_AVANCES = [DG, COMPTA]             # actions « Approuver » et « Refuser » d'une avance
FACTURATION = COLLECTEURS + [COMPTA]            # génération des réceptions et des factures
PAIEMENT = [COMPTA, ADMIN]                      # génération des ordres de paiement


def taches(user):
    liste = []
    if a_role(user, COLLECTEURS):
        liste.append(('Tickets de pesée à contrôler ou valider',
                      TicketPesee.objects.filter(statut__in=('IMPORTE', 'CONTROLE')).count(),
                      reverse('liste', args=['tickets']) + '?statut=IMPORTE'))
    if a_role(user, FACTURATION):
        liste.append(('Tickets validés à réceptionner et facturer', TicketPesee.objects.filter(statut='VALIDE').count(),
                      reverse('generation_factures')))
    if a_role(user, APPROBATEURS_AVANCES):
        liste.append(('Avances en attente d\'approbation', Avance.objects.filter(statut='SOUMISE').count(),
                      reverse('liste', args=['avances']) + '?statut=SOUMISE'))
    if a_role(user, PAIEMENT):
        liste.append(('Décomptes à payer', FactureAchatFDT.objects.filter(statut='VALIDEE').count(),
                      reverse('generation_paiements')))
    return liste
