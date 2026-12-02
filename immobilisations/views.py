"""Pages du module 3 : vue d'ensemble du parc et comptabilisation des dotations."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core.crud import a_role, nombre, role_requis
from core.models import Usine
from . import services as s
from .ecrans import EQUIPE, LECTURE
from .models import CategorieImmobilisation, Immobilisation

MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']


def _choisi(modele, identifiant):
    """L'objet choisi dans un filtre ; rien si l'identifiant est absent ou illisible."""
    return modele.objects.filter(pk=identifiant).first() if (identifiant or '').isdigit() else None


@login_required
def parc(request):
    """Écran 3.1d — vue d'ensemble du parc : filtres, regroupements et indicateurs de pilotage."""
    role_requis(request.user, LECTURE)
    statut = request.GET.get('statut') if request.GET.get('statut') in dict(Immobilisation.STATUTS) else None
    categorie = _choisi(CategorieImmobilisation, request.GET.get('categorie'))
    usine = _choisi(Usine, request.GET.get('usine'))
    recherche = request.GET.get('q', '').strip()
    return render(request, 'immobilisations/parc.html', {
        'p': s.parc(statut, categorie, usine, recherche), 'statut': statut, 'categorie': categorie, 'usine': usine, 'q': recherche,
        'statuts': Immobilisation.STATUTS, 'categories': CategorieImmobilisation.objects.all(), 'usines': Usine.objects.all(),
        'peut_agir': a_role(request.user, EQUIPE)})


def _mois(request):
    try:
        return date.fromisoformat((request.POST.get('mois') or request.GET.get('mois') or '') + '-01')
    except ValueError:
        return s.mois_a_doter()


@login_required
def dotations(request):
    """Écran 3.4 — comptabilisation de la dotation aux amortissements : aperçu, pièce générée, contrôle d'équilibre."""
    role_requis(request.user, LECTURE)
    mois = _mois(request)
    a_venir = mois > timezone.localdate().replace(day=1)
    if request.method == 'POST':
        role_requis(request.user, EQUIPE)
        if a_venir:
            messages.error(request, f'{MOIS[mois.month - 1].capitalize()} {mois.year} est un mois à venir : ses dotations se '
                                    'comptabiliseront à leur échéance.')
            return redirect(f'{reverse("immobilisations-dotations")}?mois={mois:%Y-%m}')
        try:
            bilan = s.comptabiliser_dotations(mois, request.user)
        except ValidationError as e:
            for message in e.messages:
                messages.error(request, message)
        else:
            if bilan['pieces']:
                messages.success(request, f'{len(bilan["pieces"])} pièce(s) comptabilisée(s) : {nombre(bilan["montant"])} FCFA de '
                                          f'dotations pour {bilan["immobilisations"]} immobilisation(s).')
            else:
                messages.success(request, 'Aucune dotation à comptabiliser jusqu\'à ce mois.')
        return redirect(f'{reverse("immobilisations-dotations")}?mois={mois:%Y-%m}')
    apercu = s.apercu_dotations(mois)
    return render(request, 'immobilisations/dotations.html', {
        'mois': mois, 'libelle': f'{MOIS[mois.month - 1]} {mois.year}', 'apercu': apercu,
        'manquants': [] if a_venir else s.releves_manquants(mois),
        'total': sum(l['montant'] for l in apercu), 'pieces': s.pieces_du_mois(mois), 'a_venir': a_venir,
        'peut_agir': a_role(request.user, EQUIPE) and not a_venir})
