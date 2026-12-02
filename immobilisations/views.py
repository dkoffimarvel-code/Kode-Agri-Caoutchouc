"""Pages du module 3 : vue d'ensemble du parc et comptabilisation des dotations."""
from datetime import date
from itertools import groupby

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.crud import a_role, role_requis
from core.models import ErreurMetier, Usine, montant_affiche
from . import importation, services as s
from .ecrans import EQUIPE, LECTURE
from .models import CategorieImmobilisation, Immobilisation, ImportParc, InventaireImmobilisations

EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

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
                messages.success(request, f'{len(bilan["pieces"])} pièce(s) comptabilisée(s) : {montant_affiche(bilan["montant"])} de '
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


def _inventaire(request, pk):
    role_requis(request.user, LECTURE)
    return get_object_or_404(InventaireImmobilisations.objects.select_related('usine', 'responsable'), pk=pk)


@login_required
def feuille_comptage(request, pk):
    """§ 5.3.6 — feuille de comptage imprimable : une section par localisation attendue (par site et localisation pour
    un inventaire de tous les sites, où deux sites peuvent avoir un « Atelier A »), les colonnes du comptage à remplir à
    la main, et des lignes vierges pour les biens trouvés sans fiche."""
    inv = _inventaire(request, pk)
    tous = inv.usine_id is None
    site = lambda l: l.immobilisation.usine if tous else None                 # noqa: E731
    lignes = sorted(inv.lignes.filter(immobilisation__isnull=False).select_related('immobilisation__usine'),
                    key=lambda l: (site(l).code if site(l) else '', l.localisation_attendue, l.immobilisation.numero))
    sections = [{'site': usine, 'localisation': localisation, 'lignes': list(groupe)}
                for (usine, localisation), groupe in groupby(lignes, key=lambda l: (site(l), l.localisation_attendue))]
    return render(request, 'immobilisations/feuille_comptage.html', {'inv': inv, 'sections': sections, 'vierges': range(8)})


@login_required
def ecarts_inventaire(request, pk):
    """§ 5.3.6 — état des écarts : manquants (avec, après la clôture, le lien de mise au rebut), biens non répertoriés,
    biens hors service et biens déplacés."""
    inv = _inventaire(request, pk)
    return render(request, 'immobilisations/ecarts_inventaire.html', {'inv': inv, 'e': s.ecarts_inventaire(inv),
                                                                      'peut_agir': a_role(request.user, EQUIPE)})


@login_required
def importer(request):
    """§ 5.3.7 — import en masse du parc existant : modèle à télécharger, envoi du fichier, erreurs listées ligne par ligne,
    imports passés et leur suppression."""
    role_requis(request.user, EQUIPE)
    erreurs = []
    if request.method == 'POST':
        fichier = request.FILES.get('fichier')
        try:
            if not fichier:
                raise ErreurMetier('Choisissez le fichier à importer : le modèle rempli, en .xlsx ou en .csv.')
            imp = importation.importer_parc(fichier, fichier.name, request.user)
        except ValidationError as e:
            erreurs = e.messages
            messages.error(request, 'Rien n\'a été importé : corrigez le fichier, puis importez-le à nouveau.')
        else:
            en_service = imp.immobilisations.filter(statut='EN_SERVICE').count()
            messages.success(request, f'{imp.reference} : {s._pluriel(imp.nombre, "bien importé", "biens importés")}, dont '
                                      f'{en_service} en service avec leur tableau d\'amortissement, sans écriture.')
            return redirect('immobilisations-import')
    imports = ImportParc.objects.select_related('utilisateur').annotate(
        biens=Count('immobilisations'), en_service=Count('immobilisations', filter=Q(immobilisations__statut='EN_SERVICE')))
    return render(request, 'immobilisations/importer.html', {'imports': imports, 'erreurs': erreurs,
                                                             'colonnes': importation.COLONNES})


@login_required
def modele_import(request):
    role_requis(request.user, EQUIPE)
    reponse = HttpResponse(importation.modele_import(), content_type=EXCEL)
    reponse['Content-Disposition'] = 'attachment; filename="modele_import_parc.xlsx"'
    return reponse


@login_required
def supprimer_import(request, pk):
    role_requis(request.user, EQUIPE)
    imp = get_object_or_404(ImportParc, pk=pk)
    if request.method == 'POST':
        try:
            messages.success(request, importation.supprimer_import(imp, request.user))
        except ValidationError as e:
            for message in e.messages:
                messages.error(request, message)
    return redirect('immobilisations-import')
