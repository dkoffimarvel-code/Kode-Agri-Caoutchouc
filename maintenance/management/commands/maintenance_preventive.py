"""Génération des ordres de travail préventifs arrivés à échéance (RG-10.1), à lancer chaque jour par une tâche planifiée :

    python manage.py maintenance_preventive
"""
from django.core.management.base import BaseCommand

from maintenance import services as s


class Command(BaseCommand):
    help = 'Génère les ordres de travail des plans préventifs arrivés à échéance (RG-10.1).'

    def handle(self, *args, **options):
        self.stdout.write(s.generer_ot_preventifs())
