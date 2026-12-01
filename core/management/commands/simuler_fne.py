"""Lance un simulateur de la plateforme FNE pour essayer la transmission sans accès à la DGI : il ne certifie rien.

Configurez alors la FNE en mode « Automatique — environnement de test » avec l'adresse affichée, et définissez
KODE_FNE_API_KEY avec la clé affichée.
"""
import time

from django.core.management.base import BaseCommand

from core.fne_simulateur import SimulateurFNE


class Command(BaseCommand):
    help = 'Simulateur de la plateforme FNE de la DGI, pour les essais (aucune facture réelle n\'est certifiée).'

    def add_arguments(self, parser):
        parser.add_argument('--port', type=int, default=8770)
        parser.add_argument('--cle', default='cle-de-demonstration')

    def handle(self, *args, **options):
        simulateur = SimulateurFNE(cle=options['cle'], port=options['port']).demarrer()
        self.stdout.write(f'Simulateur FNE à l\'écoute : {simulateur.url} — clé API : {options["cle"]} (Ctrl+C pour arrêter).')
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            simulateur.arreter()
