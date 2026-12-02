"""Contexte commun à toutes les pages : l'identité de l'entreprise et sa devise de tenue, lues seulement si la page
les utilise."""
from django.utils.functional import SimpleLazyObject


def societe(request):
    from .models import ConfigurationFNE, Societe, devise_societe
    return {'societe': SimpleLazyObject(Societe.courante), 'config_fne': SimpleLazyObject(ConfigurationFNE.courante),
            'devise_societe': SimpleLazyObject(devise_societe)}
