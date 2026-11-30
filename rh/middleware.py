"""Mode kiosque : le compte d'une borne de pointage ne donne accès qu'à la borne (§ 7.2.1)."""
from django.shortcuts import redirect

from core.crud import a_role
from core.ecrans import BORNE

AUTORISES = ('/rh/pointeuse/', '/deconnexion/', '/connexion/', '/static/')


class BorneSeule:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and not user.is_superuser and not request.path.startswith(AUTORISES) \
                and a_role(user, [BORNE]):
            return redirect('rh-borne')
        return self.get_response(request)
