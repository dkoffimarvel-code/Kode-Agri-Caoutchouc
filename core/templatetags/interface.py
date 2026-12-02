"""Balises du cadre de l'écran : icônes, onglets, barre d'état."""
from django import template

from core import icones

register = template.Library()


@register.filter
def icone_groupe(groupe):
    """Le nom de l'icône d'un groupe du menu."""
    return icones.GROUPES.get(groupe, icones.DEFAUT)
