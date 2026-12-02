"""Engendre la feuille des icônes de l'interface depuis un dossier de dessins Bootstrap Icons (voir core/icones.py)."""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.icones import feuille

FEUILLE = Path(__file__).resolve().parents[2] / 'static' / 'icones.css'


class Command(BaseCommand):
    help = 'Engendre core/static/icones.css depuis le dossier « icons » de Bootstrap Icons.'

    def add_arguments(self, parser):
        parser.add_argument('dossier', help='dossier des dessins (.svg) de Bootstrap Icons')
        parser.add_argument('--sortie', default=str(FEUILLE), help='fichier à écrire (par défaut : la feuille livrée)')

    def handle(self, dossier, sortie, **options):
        try:
            css = feuille(dossier)
        except ValueError as e:
            raise CommandError(str(e))
        Path(sortie).write_text(css, encoding='utf-8')
        if options['verbosity']:
            self.stdout.write(f'{sortie} : {css.count(".ic-")} icônes.')
