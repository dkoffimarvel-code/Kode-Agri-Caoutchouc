"""Pages du module 6 : notes de frais à rembourser."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from core.crud import role_requis
from . import services as s
from .ecrans import COMPTABLES


@login_required
def a_rembourser(request):
    """Écran 6.4 — par collaborateur, les notes comptabilisées qui attendent leur remboursement."""
    role_requis(request.user, COMPTABLES)
    attente = s.a_rembourser()
    return render(request, 'frais/a_rembourser.html', {'attente': attente, 'total': sum(a['total'] for a in attente)})
