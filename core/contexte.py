"""Contexte commun à toutes les pages : l'identité de l'entreprise, lue seulement si la page l'utilise."""
from django.utils.functional import SimpleLazyObject


def societe(request):
    from .models import ConfigurationFNE, Societe
    return {'societe': SimpleLazyObject(Societe.courante), 'config_fne': SimpleLazyObject(ConfigurationFNE.courante)}
