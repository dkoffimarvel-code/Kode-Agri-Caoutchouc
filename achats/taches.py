"""Module 2 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core.crud import a_role
from core.ecrans import ACHATS, ADMIN, DG, MAGASIN

from .models import CommandeAchat, DemandeAchat, Reception

APPROBATEURS_DA = [ACHATS, ADMIN, DG]           # actions « Approuver » et « Refuser » d'une demande d'achat
VALIDEURS_COMMANDES = [DG, ADMIN]               # actions « Valider » et « Refuser » d'une commande
RECEPTIONNAIRES = [MAGASIN, ADMIN, ACHATS]      # validation des réceptions en entrepôt
ACHETEURS_FRAIS = [ACHATS, ADMIN]               # prix des commandes de frais logistiques sans tarif (M5-1)


def taches(user):
    liste = []
    if a_role(user, APPROBATEURS_DA):
        liste.append(('Demandes d\'achat à approuver', DemandeAchat.objects.filter(statut='SOUMISE').count(),
                      reverse('liste', args=['demandes-achat']) + '?statut=SOUMISE'))
    if a_role(user, VALIDEURS_COMMANDES):
        liste.append(('Commandes d\'achat à valider', CommandeAchat.objects.filter(statut='SOUMISE').count(),
                      reverse('liste', args=['commandes-achat']) + '?statut=SOUMISE'))
    if a_role(user, ACHETEURS_FRAIS):
        liste.append(('Commandes de frais logistiques à compléter',
                      CommandeAchat.objects.filter(CommandeAchat.LOGISTIQUES, statut='BROUILLON').count(),
                      reverse('liste', args=['commandes-achat']) + '?statut=BROUILLON&logistique=1'))
        liste.append(('Commandes de frais logistiques refusées',            # à corriger et renvoyer, ou à abandonner
                      CommandeAchat.objects.filter(CommandeAchat.LOGISTIQUES, statut='REFUSEE').count(),
                      reverse('liste', args=['commandes-achat']) + '?statut=REFUSEE&logistique=1'))
    if a_role(user, RECEPTIONNAIRES):
        # Les bons de réception de travaux se valident à la clôture de l'ordre de travail ou de la mission (modules 10, 11).
        liste.append(('Réceptions à valider', Reception.objects.filter(statut='A_RECEVOIR', type='ENTREPOT').count(),
                      reverse('liste', args=['receptions']) + '?statut=A_RECEVOIR'))
    return liste
