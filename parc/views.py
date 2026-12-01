"""Pages du module 11 : consommation de carburant, échéancier des documents, coût de revient, import d'un relevé de carte."""
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from core.crud import REGISTRE, role_requis
from core.models import param
from maintenance import services as ms
from . import indicateurs as ind
from . import services as ps
from .ecrans import GESTIONNAIRES
from .models import ReleveCarburant
from core.ecrans import CDG, COLLECTE, COMPTA, DG, LOG, RESP_MAINT


def _periode(request, depuis):
    """De `depuis` à aujourd'hui, sauf période choisie (« du », « au »)."""
    jour = ms.aujourd_hui()
    try:
        du = date.fromisoformat(request.GET.get('du', ''))
    except ValueError:
        du = depuis
    try:
        au = date.fromisoformat(request.GET.get('au', ''))
    except ValueError:
        au = jour
    return min(du, au), max(du, au)


@login_required
def carburant(request):
    """Suivi de consommation de carburant par véhicule et détection des dérives (§ 11.3)."""
    role_requis(request.user, GESTIONNAIRES + [RESP_MAINT, CDG, DG, COMPTA])
    du, au = _periode(request, ms.aujourd_hui() - timedelta(days=30))          # les dérives des 30 derniers jours
    return render(request, 'parc/carburant.html', {'du': du, 'au': au, 'lignes': ind.suivi_carburant(du, au),
                                                   'tolerance': param('PARC_TOLERANCE_CONSOMMATION')})


@login_required
def echeancier(request):
    """Échéancier des documents réglementaires et alertes d'expiration (§ 11.4)."""
    role_requis(request.user, GESTIONNAIRES + [DG, LOG, COLLECTE])
    return render(request, 'parc/echeancier.html', {'lignes': ind.echeancier(), 'jour': ms.aujourd_hui()})


@login_required
def couts(request):
    """Coût de revient kilométrique (ou horaire) par véhicule et par catégorie (§ 11.6)."""
    role_requis(request.user, GESTIONNAIRES + [CDG, DG, COMPTA])
    du, au = _periode(request, ms.aujourd_hui().replace(month=1, day=1))    # depuis le 1er janvier
    return render(request, 'parc/couts.html', {'du': du, 'au': au, 'c': ind.couts_flotte(du, au)})


@login_required
def importer_releve(request, pk):
    """Import du fichier d'un relevé de carte carburant (CSV « ; »)."""
    role_requis(request.user, GESTIONNAIRES)
    releve = get_object_or_404(ReleveCarburant, pk=pk)
    if request.method == 'POST':
        fichier = request.FILES.get('fichier')
        try:
            if fichier is None:
                raise ValidationError('Choisissez le fichier du relevé.')
            messages.success(request, ps.importer_releve(releve, fichier, request.user))
            return redirect(REGISTRE['releves-carburant'].url(releve))
        except ValidationError as e:
            for m in e.messages:
                messages.error(request, m)
    return render(request, 'parc/import_releve.html', {'releve': releve, 'colonnes': ps.COLONNES})
