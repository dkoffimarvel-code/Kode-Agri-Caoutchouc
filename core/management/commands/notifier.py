"""Relève les décisions à prendre et les alertes, prépare les courriels et vide la file d'envoi.

À planifier toutes les cinq à quinze minutes sur le serveur (cron, planificateur de tâches) : le récapitulatif quotidien
part au premier passage qui suit l'heure paramétrée (Paramètres généraux).
"""
from django.core.management.base import BaseCommand

from core.notifications import notifier


class Command(BaseCommand):
    help = 'Relève les décisions à prendre et les alertes de chacun, prépare les courriels et vide la file d\'envoi.'

    def handle(self, *args, **options):
        bilan = notifier()
        if options['verbosity']:
            self.stdout.write(f'{bilan["prepares"]} courriel(s) préparé(s), {bilan["envoyes"]} envoyé(s), '
                              f'{bilan["echecs"]} en échec.')
