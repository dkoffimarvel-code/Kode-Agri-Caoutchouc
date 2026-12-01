"""Transmet à la plateforme FNE les documents validés qui attendent leur certification (après une panne, sans clé…).

À planifier sur le serveur, par exemple toutes les quinze minutes, à côté de la commande « notifier ».
"""
from django.core.management.base import BaseCommand

from core.fne import retransmettre


class Command(BaseCommand):
    help = 'Transmet à la FNE les documents validés qui attendent leur certification.'

    def handle(self, *args, **options):
        certifies, echecs = retransmettre()
        if options['verbosity']:
            self.stdout.write(f'{certifies} document(s) certifié(s), {echecs} en échec.')
