"""Tableau comparatif des offres et état des stocks."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from core.crud import REGISTRE, a_role, role_requis
from core.ecrans import ACHATS, ADMIN, COMPTA, DG, MAGASIN
from core.models import param_texte
from . import services
from .models import DemandeAchat


@login_required
def comparatif(request, pk):
    da = get_object_or_404(DemandeAchat, pk=pk)
    ctx = services.comparatif(da)
    ctx.update(da=da, retour=REGISTRE['demandes-achat'].url(da),
               peut_retenir=da.statut == 'APPROUVEE' and a_role(request.user, [ACHATS, ADMIN, DG]))
    return render(request, 'achats/comparatif.html', ctx)


@login_required
def etat_stocks(request):
    role_requis(request.user, [MAGASIN, ADMIN, ACHATS, COMPTA, DG])
    lignes, total = services.etat_des_stocks()
    return render(request, 'achats/etat_stocks.html', {'lignes': lignes, 'total': total,
                                                       'mode': param_texte('MODE_INVENTAIRE').upper()})
