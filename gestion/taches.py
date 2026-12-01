"""Module 9 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse

from core.crud import a_role
from core.ecrans import ADMIN, DG

from .models import BonCapex, Budget

DIRECTION = [DG, ADMIN]                 # validation du budget en deux temps et approbation des bons CAPEX


def taches(user):
    if not a_role(user, DIRECTION):
        return []
    return [('Budgets à valider en comité de direction', Budget.objects.filter(statut='SOUMIS').count(),
             reverse('liste', args=['budgets']) + '?statut=SOUMIS'),
            ('Budgets à valider par le conseil d\'administration', Budget.objects.filter(statut='VALIDE_CODIR').count(),
             reverse('liste', args=['budgets']) + '?statut=VALIDE_CODIR'),
            ('Bons CAPEX à approuver', BonCapex.objects.filter(statut='BROUILLON').count(),
             reverse('liste', args=['bons-capex']) + '?statut=BROUILLON')]
