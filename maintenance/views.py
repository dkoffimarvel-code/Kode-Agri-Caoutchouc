"""Pages du module 10 : plan de charge et calendrier préventif, coûts de maintenance, fiabilité, pièces critiques (§ 10.8)."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from core.crud import REGISTRE, a_role, role_requis
from core.models import Usine, param
from . import contrats as ct
from . import indicateurs as ind
from . import services as s
from .ecrans import EQUIPE, LECTEURS, RESPONSABLES
from .models import PieceCritique
from core.ecrans import ACHATS, CDG, COMPTA, DG, MAGASIN


def _erreurs(request, e):
    for m in e.messages:
        messages.error(request, m)


def _periode(request):
    """Du premier du mois à aujourd'hui, sauf période choisie (« du », « au »)."""
    jour = s.aujourd_hui()
    try:
        du = date.fromisoformat(request.GET.get('du', ''))
    except ValueError:
        du = jour.replace(day=1)
    try:
        au = date.fromisoformat(request.GET.get('au', ''))
    except ValueError:
        au = jour
    return min(du, au), max(du, au)


@login_required
def plan_de_charge(request):
    """Plan de charge de l'équipe, calendrier des échéances préventives, arrêts négociés et disponibilité des postes."""
    role_requis(request.user, EQUIPE + LECTEURS)
    if request.method == 'POST':
        role_requis(request.user, RESPONSABLES)
        try:
            messages.success(request, s.generer_ot_preventifs(request.user))
        except ValidationError as e:
            _erreurs(request, e)
        return redirect('maintenance-plan-de-charge')
    return render(request, 'maintenance/plan_de_charge.html', {
        'p': ind.plan_de_charge(s.aujourd_hui()), 'postes': ind.disponibilite_postes(), 'responsable': a_role(request.user, RESPONSABLES),
        'anticipation': int(param('MAINTENANCE_ANTICIPATION'))})


@login_required
def couts(request):
    """Coûts de maintenance par équipement, atelier et site sur la période (§ 10.7)."""
    role_requis(request.user, RESPONSABLES + [CDG, DG, COMPTA])
    du, au = _periode(request)
    return render(request, 'maintenance/couts.html', {'du': du, 'au': au, 'c': ind.couts(du, au)})


@login_required
def fiabilite(request):
    """Tableau de bord fiabilité : disponibilité, MTBF, MTTR, ratio préventif / correctif, causes récurrentes."""
    role_requis(request.user, EQUIPE + [CDG, DG])
    du, au = _periode(request)
    site = request.GET.get('usine', '')
    usine = Usine.objects.filter(pk=site).first() if site.isdigit() else None
    return render(request, 'maintenance/fiabilite.html', {
        'du': du, 'au': au, 'usine': usine, 'usines': Usine.objects.all(), 'lignes': ind.tableau_fiabilite(du, au, usine),
        'causes': ind.causes_recurrentes(du, au)})


@login_required
def pieces(request):
    """État des pièces critiques et alertes de réapprovisionnement."""
    role_requis(request.user, EQUIPE + [MAGASIN, ACHATS])
    if request.method == 'POST':
        role_requis(request.user, RESPONSABLES)
        piece = get_object_or_404(PieceCritique, pk=request.POST.get('piece') or 0)
        try:
            messages.success(request, s.reapprovisionner(piece, request.user))
        except ValidationError as e:
            _erreurs(request, e)
        return redirect('maintenance-pieces')
    return render(request, 'maintenance/pieces.html', {'lignes': ind.pieces_critiques(), 'responsable': a_role(request.user, RESPONSABLES)})


@login_required
def factures(request):
    """Suivi des factures des prestations externalisées (§ 10.8) ; le responsable maintenance y valide les écarts (RG-10.3)."""
    from compta.models import FactureFournisseur
    role_requis(request.user, RESPONSABLES + [ACHATS, COMPTA, CDG, DG])
    if request.method == 'POST':
        role_requis(request.user, RESPONSABLES)
        facture = get_object_or_404(FactureFournisseur, pk=request.POST.get('facture') or 0)
        try:
            messages.success(request, ct.valider_ecart(facture, request.user, request.POST))
        except ValidationError as e:
            _erreurs(request, e)
        return redirect('maintenance-factures')
    du, au = _periode(request)
    return render(request, 'maintenance/factures.html', {
        'du': du, 'au': au, 's': ct.suivi_factures(du, au), 'responsable': a_role(request.user, RESPONSABLES),
        'tolerance': param('TOLERANCE_FACTURE'), 'voir_factures': REGISTRE['factures-fournisseurs'].peut_voir(request.user),
        'voir_commandes': REGISTRE['commandes-achat'].peut_voir(request.user)})
