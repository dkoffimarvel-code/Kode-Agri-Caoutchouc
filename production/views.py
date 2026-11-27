"""Déclaration des colis."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.crud import REGISTRE, role_requis
from core.ecrans import ADMIN, PROD
from core.models import param
from . import services
from .models import MOTIFS, OFProduction


@login_required
def declarer_colis(request, pk):
    role_requis(request.user, [PROD, ADMIN])
    of = get_object_or_404(OFProduction, pk=pk)
    paniers = [p for p in of.paniers.filter(statut='VALIDE').select_related('sechoir') if p.balles_restantes() > 0]
    if request.method == 'POST':
        try:
            lignes = [(p, int(request.POST.get(f'panier_{p.pk}') or 0)) for p in paniers]
            colis = services.declarer_colis(of, lignes, timezone.localdate(), request.POST.get('motif', ''), request.user)
            messages.success(request, f'Colis {colis.numero_serie} déclaré ({colis.statut_colis}).')
            return redirect(request.path if 'encore' in request.POST else REGISTRE['of-production'].url(of))
        except ValidationError as e:
            messages.error(request, e.messages[0])
        except ValueError:
            messages.error(request, 'Nombre de balles invalide.')
    return render(request, 'production/declarer_colis.html', {
        'of': of, 'paniers': paniers, 'motifs': MOTIFS, 'attendu': int(param('BALLES_PAR_COLIS')),
        'poids': int(param('BALLES_PAR_COLIS') * param('POIDS_BALLE')), 'retour': REGISTRE['of-production'].url(of)})
