"""Paramètres lus une fois par requête (correction M4-1) ; témoin des onglets écrit en fin de requête."""
from . import onglets
from .models import parametres_en_cache


class CacheParametres:
    """Ouvre le cache des paramètres pour la durée de la requête, et le referme ensuite."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with parametres_en_cache():
            return self.get_response(request)


class Onglets:
    """Écrit le témoin des écrans ouverts quand la page rendue l'a changé (voir `core.onglets`). En dernier dans
    MIDDLEWARE : au plus près de la vue, une fois l'utilisateur connu."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        reponse = self.get_response(request)
        onglets.poser(reponse, request)
        return reponse
