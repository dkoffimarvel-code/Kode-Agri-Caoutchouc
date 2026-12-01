"""Module 4 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core.crud import a_role
from core.ecrans import ADMIN, LABO, PROD

from .models import Colis, ControlePanier

QUALITE = [LABO, ADMIN]                 # saisie des contrôles panier et spécification des colis
SUIVI_COLIS = [LABO, PROD, ADMIN]       # colis en quarantaine : déclassement par la production ou le laboratoire


def taches(user):
    liste = []
    if a_role(user, QUALITE):
        liste += [('Contrôles panier à saisir (laboratoire)', ControlePanier.objects.filter(statut='DEMANDE').count(),
                   reverse('liste', args=['controles-panier']) + '?statut=DEMANDE'),
                  ('Colis en attente de spécification', Colis.objects.filter(specifie=False).count(),
                   reverse('liste', args=['colis']) + '?specifie=0')]
    if a_role(user, SUIVI_COLIS):
        liste.append(('Colis en quarantaine', Colis.objects.filter(expedie=False, quarantaine=True).count(),
                      reverse('liste', args=['colis']) + '?quarantaine=1&expedie=0'))
    return liste
