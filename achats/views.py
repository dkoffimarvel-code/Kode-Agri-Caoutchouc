"""Tableau comparatif des offres et état des stocks."""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render

from core.crud import REGISTRE, a_role, role_requis
from core.ecrans import ACHATS, ADMIN, COMPTA, DG, MAGASIN
from core.models import param_texte
from . import services
from .models import CommandeAchat, DemandeAchat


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


@login_required
def commande_imprimer(request, pk):
    """Bon de commande à adresser au fournisseur : lignes en vigueur et avenants appliqués."""
    role_requis(request.user, [ACHATS, ADMIN, DG, COMPTA, MAGASIN])
    cmd = get_object_or_404(CommandeAchat.objects.select_related('fournisseur', 'entrepot', 'demande'), pk=pk)
    if cmd.statut not in ('VALIDEE', 'SOLDEE', 'ANNULEE'):
        raise Http404
    return render(request, 'achats/commande.html', {
        'cmd': cmd, 'lignes': cmd.lignes.select_related('article').filter(quantite__gt=0),
        'avenants': cmd.avenants.filter(statut='APPROUVEE').order_by('date_decision', 'id')})
