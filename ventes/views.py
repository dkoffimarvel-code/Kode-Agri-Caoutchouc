"""Empotage et documents imprimables du module 5."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from core.crud import REGISTRE, role_requis
from core.ecrans import ADMIN, LABO, LOG, MAG
from production.models import Colis
from . import services
from .models import EquivalentConteneur, FactureVente, SousContrat


@login_required
def empotage_action(request, pk, operation):
    eq = get_object_or_404(EquivalentConteneur, pk=pk)
    if request.method != 'POST':
        raise Http404
    try:
        if operation == 'ajouter':
            role_requis(request.user, [MAG, LOG, ADMIN])
            services.ajouter_colis(eq, request.POST.getlist('colis'), request.user)
        elif operation == 'retirer':
            role_requis(request.user, [MAG, LOG, ADMIN])
            services.retirer_colis(eq, get_object_or_404(eq.colis, pk=request.POST['colis']), request.user)
        elif operation in ('conforme', 'bloquer'):
            role_requis(request.user, [LABO, ADMIN])
            services.controler_colis(eq, get_object_or_404(eq.colis, pk=request.POST['colis']), operation == 'conforme',
                                     request.user)
        else:
            raise Http404
    except ValidationError as e:
        messages.error(request, e.messages[0])
    return redirect(REGISTRE['empotage'].url(eq))


def _equivalent(pk):
    eq = get_object_or_404(EquivalentConteneur.objects.select_related('sous_contrat', 'conteneur'), pk=pk)
    return {'eq': eq, 'sc': eq.sous_contrat, 'colis': eq.colis.select_related('article', 'of'), 'client': eq.sous_contrat.client()}


@login_required
def certificat(request, pk):
    return render(request, 'ventes/certificat.html', _equivalent(pk))


@login_required
def bordereau(request, pk):
    return render(request, 'ventes/bordereau.html', _equivalent(pk))


@login_required
def ordre_transit(request, pk):
    sc = get_object_or_404(SousContrat, pk=pk)
    return render(request, 'ventes/transit.html', {'sc': sc, 'client': sc.client(), 'documents': sc.documents.all(),
                                                   'conversion': sc.conversion()})


@login_required
def colisage(request, pk):
    sc = get_object_or_404(SousContrat, pk=pk)
    conteneurs = [{'c': c, 'colis': c.equivalent.colis.select_related('article')} for c in
                  sc.conteneurs.select_related('equivalent')]
    return render(request, 'ventes/colisage.html', {'sc': sc, 'client': sc.client(), 'conteneurs': conteneurs,
                                                    'total': Colis.objects.filter(equivalent__sous_contrat=sc).count()})


@login_required
def facture_export(request, pk):
    f = get_object_or_404(FactureVente.objects.select_related('sous_contrat', 'client'), pk=pk)
    return render(request, 'ventes/facture.html', {'f': f, 'sc': f.sous_contrat})
