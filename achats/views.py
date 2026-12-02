"""Tableau comparatif des offres, état des stocks et régularisation des stocks."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.crud import REGISTRE, a_role, role_requis
from core.ecrans import ACHATS, ADMIN, COMPTA, DG, MAGASIN
from core.models import FAMILLES_STOCK, ErreurMetier, date_saisie, mode_inventaire
from . import inventaire, services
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
                                                       'mode': mode_inventaire('ACHATS')})


@login_required
def regularisation_stocks(request):
    """M2-2 — par compte de stock, valeur de référence et solde comptable à la date ; régularisation des familles en
    inventaire intermittent et changement du mode d'inventaire d'une famille."""
    role_requis(request.user, [COMPTA, ADMIN])
    try:
        d = date_saisie(request.POST if request.method == 'POST' else request.GET)
    except ValueError:
        d = None
    if request.method == 'POST':
        try:
            if d is None:
                raise ErreurMetier('Date invalide.')
            action = request.POST.get('action')
            if action == 'regulariser':
                messages.success(request, inventaire.regulariser_stocks(d, request.user))
            elif action == 'changer':
                messages.success(request, inventaire.changer_mode(request.POST.get('famille'), request.POST.get('mode'), d,
                                                                  request.user))
            else:
                raise ErreurMetier('Action inconnue.')
        except ValidationError as e:
            for message in e.messages:
                messages.error(request, message)
        return redirect(f'{reverse("regularisation_stocks")}?date={(d or timezone.localdate()):%Y-%m-%d}')
    d = d or timezone.localdate()
    lignes = inventaire.etat_regularisation(d)
    familles = []
    for code, (_, libelle) in FAMILLES_STOCK.items():
        mode = mode_inventaire(code)
        familles.append({'code': code, 'libelle': libelle, 'mode': mode,
                         'autre': 'INTERMITTENT' if mode == 'PERMANENT' else 'PERMANENT'})
    return render(request, 'achats/regularisation_stocks.html', {
        'd': d, 'lignes': lignes, 'familles': familles,
        'a_regulariser': d <= timezone.localdate() and any(l['regularisable'] for l in lignes)})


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
