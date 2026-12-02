"""Les commandes du cadre de l'écran : fermer un onglet."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from . import onglets
from .onglets import adresse_locale


@login_required
@require_POST
def onglet_fermer(request):
    """Ferme un onglet (`cle`), tous sauf un (`autres`) ou tous (`tous`), puis mène à l'écran où l'on se retrouve :
    le dernier onglet utilisé si l'on fermait le sien, sinon la page d'où l'on vient (`suivant`)."""
    restants, destination = onglets.fermer(onglets.lire(request), request.POST.get('courant', ''),
                                           cle=request.POST.get('cle', ''), autres=request.POST.get('autres', ''),
                                           tous=bool(request.POST.get('tous')))
    onglets.retenir(request, restants)
    suivant = request.POST.get('suivant', '')
    return redirect(destination or (suivant if adresse_locale(suivant) else reverse('accueil')))


urls = [
    path('interface/onglets/fermer/', onglet_fermer, name='onglet-fermer'),
]
