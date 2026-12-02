"""Module 3 — tâches de l'accueil, selon le rôle de l'utilisateur."""
from django.urls import reverse
from django.utils import timezone

from core.crud import a_role
from core.ecrans import ADMIN, COMPTA

from .models import (DepreciationImmobilisation, EcheanceAmortissement, Immobilisation, ReevaluationImmobilisation,
                     SortieImmobilisation)

EQUIPE = [COMPTA, ADMIN]


def taches(user):
    if not a_role(user, EQUIPE):
        return []
    en_retard = EcheanceAmortissement.objects.filter(statut='PREVUE', immobilisation__statut='EN_SERVICE',
                                                     date__lt=timezone.localdate().replace(day=1))
    return [('Immobilisations à mettre en service', Immobilisation.objects.filter(statut='BROUILLON').count(),
             reverse('liste', args=['immobilisations']) + '?statut=BROUILLON'),
            ('Mois écoulés dont les dotations aux amortissements restent à comptabiliser',
             en_retard.dates('date', 'month').count(), reverse('immobilisations-dotations')),
            ('Sorties d\'immobilisations à valider', SortieImmobilisation.objects.filter(statut='BROUILLON').count(),
             reverse('liste', args=['sorties-immobilisations']) + '?statut=BROUILLON'),
            ('Dépréciations d\'immobilisations à valider', DepreciationImmobilisation.objects.filter(statut='BROUILLON').count(),
             reverse('liste', args=['depreciations-immobilisations']) + '?statut=BROUILLON'),
            ('Réévaluations d\'immobilisations à valider', ReevaluationImmobilisation.objects.filter(statut='BROUILLON').count(),
             reverse('liste', args=['reevaluations-immobilisations']) + '?statut=BROUILLON')]
