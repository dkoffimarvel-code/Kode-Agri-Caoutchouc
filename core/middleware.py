"""Paramètres lus une fois par requête (correction M4-1)."""
from .models import parametres_en_cache


class CacheParametres:
    """Ouvre le cache des paramètres pour la durée de la requête, et le referme ensuite."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with parametres_en_cache():
            return self.get_response(request)
