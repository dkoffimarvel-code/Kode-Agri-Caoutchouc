"""Module 5 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core.crud import a_role
from core.ecrans import ADMIN, COMPTA, DG, LABO

from .models import ContratVente, EquivalentConteneur, SousContrat

LIBERATION = [LABO, ADMIN]              # contrôle à libération des équivalents conteneur
APPROBATION_CONTRATS = [DG]             # actions « Approuver » et « Refuser » d'un contrat
VALIDATION_SOUS_CONTRATS = [DG, ADMIN]  # action « Valider » d'un sous-contrat
FACTURATION = [COMPTA]                  # action « Établir la facture export »


def taches(user):
    liste = []
    if a_role(user, LIBERATION):
        liste.append(('Équivalents conteneur en contrôle à libération',
                      EquivalentConteneur.objects.filter(statut='CONTROLE').count(),
                      reverse('liste', args=['empotage']) + '?statut=CONTROLE'))
    if a_role(user, APPROBATION_CONTRATS):
        liste.append(('Contrats en attente d\'approbation', ContratVente.objects.filter(statut='SOUMIS').count(),
                      reverse('liste', args=['contrats']) + '?statut=SOUMIS'))
    if a_role(user, VALIDATION_SOUS_CONTRATS):
        liste.append(('Sous-contrats en attente de validation', SousContrat.objects.filter(statut='SOUMIS').count(),
                      reverse('liste', args=['sous-contrats']) + '?statut=SOUMIS'))
    if a_role(user, FACTURATION):
        liste.append(('Sous-contrats expédiés à facturer', SousContrat.objects.filter(statut='EXPEDIE').count(),
                      reverse('liste', args=['sous-contrats']) + '?statut=EXPEDIE'))
    return liste
