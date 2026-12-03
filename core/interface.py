"""Les commandes du cadre de l'écran : fermer un onglet, tenir ses favoris, enregistrer les recherches d'une liste."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Max, Q
from django.http import HttpResponseBadRequest, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import crud, onglets
from .models import Favori, FiltreEnregistre
from .onglets import adresse_locale

TITRE_DE_FAVORI = Favori._meta.get_field('titre').max_length
ADRESSE_DE_FAVORI = Favori._meta.get_field('url').max_length
NOM_DE_FILTRE = FiltreEnregistre._meta.get_field('nom').max_length
REQUETE_DE_FILTRE = FiltreEnregistre._meta.get_field('requete').max_length


def texte_saisi(texte, longueur):
    """Un texte saisi, sans caractère invisible, ses blancs réduits à une espace, coupé à `longueur`."""
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in texte).split())[:longueur].strip()


@login_required
@require_POST
def onglet_fermer(request):
    """Ferme un onglet (`cle`), tous sauf un (`autres`) ou tous (`tous`), puis mène à l'écran où l'on se retrouve :
    le dernier onglet utilisé si l'on fermait le sien, sinon la page d'où l'on vient (`suivant`)."""
    restants, destination = onglets.fermer(onglets.lire(request), request.POST.get('courant', ''),
                                           cle=request.POST.get('cle', ''), autres=request.POST.get('autres', ''),
                                           tous=bool(request.POST.get('tous')))
    onglets.retenir(request, restants)
    suivant = request.POST.get('suivant', '')
    return redirect(destination or (suivant if adresse_locale(suivant) else reverse('accueil')))


@login_required
def favoris(request):
    """« Mes favoris » : la page où les ouvrir, les renommer, les ordonner, les retirer."""
    return render(request, 'interface/favoris.html',
                  {'favoris': list(Favori.objects.filter(utilisateur=request.user))})


@login_required
@never_cache
def favoris_menu(request):
    """Le contenu du menu « Favoris », demandé à son ouverture : un fragment, sans cadre."""
    return render(request, 'interface/_favoris_menu.html',
                  {'favoris': Favori.objects.filter(utilisateur=request.user)})


@login_required
@require_POST
def favori_ajouter(request):
    """Retient une page de l'ERP (`url`) sous un titre (`titre`), puis y ramène. Une adresse qui mènerait ailleurs
    est refusée ; une page déjà retenue ne l'est pas deux fois."""
    url = request.POST.get('url', '')
    de_l_erp = adresse_locale(url) and url.isprintable()
    if not de_l_erp:
        messages.error(request, 'Cette adresse ne peut pas être ajoutée aux favoris.')
        return redirect('favoris')
    if len(url) > ADRESSE_DE_FAVORI:
        messages.error(request, 'Cette adresse est trop longue pour un favori. Réduisez la recherche de la page, '
                                'puis ajoutez-la.')
        return redirect(url)
    titre = texte_saisi(request.POST.get('titre', ''), TITRE_DE_FAVORI) or url[:TITRE_DE_FAVORI]
    dernier = Favori.objects.filter(utilisateur=request.user).aggregate(dernier=Max('ordre'))['dernier'] or 0
    _favori, cree = Favori.objects.get_or_create(utilisateur=request.user, url=url,
                                                 defaults={'titre': titre, 'ordre': dernier + 1})
    if cree:
        messages.success(request, 'Ajouté aux favoris.')
    else:
        messages.info(request, 'Cette page est déjà dans vos favoris.')
    return redirect(url)


@login_required
@require_POST
def favori_modifier(request, pk):
    """Renomme (`titre`), monte, descend ou retire un favori de l'utilisateur, selon `operation`."""
    favori = get_object_or_404(Favori, pk=pk, utilisateur=request.user)
    operation = request.POST.get('operation', '')
    if operation == 'renommer':
        titre = texte_saisi(request.POST.get('titre', ''), TITRE_DE_FAVORI)
        if titre:
            favori.titre = titre
            favori.save(update_fields=['titre'])
            messages.success(request, 'Favori renommé.')
        else:
            messages.error(request, 'Saisissez un titre pour ce favori.')
    elif operation == 'retirer':
        favori.delete()
        messages.success(request, 'Favori retiré.')
    elif operation in ('monter', 'descendre'):
        siens = list(Favori.objects.filter(utilisateur=request.user))
        place = next(i for i, f in enumerate(siens) if f.pk == favori.pk)
        voisin = place + (-1 if operation == 'monter' else 1)
        if 0 <= voisin < len(siens):
            siens[place], siens[voisin] = siens[voisin], siens[place]
            deplaces = []
            for ordre, f in enumerate(siens, 1):
                if f.ordre != ordre:
                    f.ordre = ordre
                    deplaces.append(f)
            Favori.objects.bulk_update(deplaces, ['ordre'])
    else:
        return HttpResponseBadRequest('Opération inconnue.')
    return redirect('favoris')


def requete_de_filtre(texte):
    """Ce qu'un filtre retient de la recherche d'une liste (`texte`, sa chaîne de requête) : ses paramètres remplis,
    sans la page ni l'export, recodés — jamais un caractère invisible ne part en base."""
    parametres = onglets.remplis(QueryDict(texte))
    for nom in ('page', 'export'):
        parametres.pop(nom, None)
    return parametres.urlencode()


def filtres_de(request, r):
    """Les filtres de l'écran `r` que l'utilisateur peut appliquer : les siens et ceux qu'on partage, par nom.
    Appliquer un filtre, c'est ouvrir la liste avec sa requête (`adresse`) : chacun n'y voit que ses droits."""
    filtres = list(FiltreEnregistre.objects.filter(Q(utilisateur=request.user) | Q(partage=True), ecran=r.slug)
                   .select_related('utilisateur'))
    for f in filtres:
        f.adresse = f'{r.url()}?{f.requete}'
        f.sien = f.utilisateur_id == request.user.pk
        f.auteur = f.utilisateur.get_full_name() or f.utilisateur.get_username()
    return filtres


@login_required
def filtres(request, slug):
    """Les filtres enregistrés d'un écran : la page où les appliquer et retirer les siens. Il faut voir l'écran."""
    r = crud._trouver(slug, request)
    # la page n'est pas au menu : l'entrée de son écran y reste marquée
    return render(request, 'interface/filtres.html', {'r': r, 'filtres': filtres_de(request, r), 'actif': r.url()})


@login_required
@never_cache
def filtres_menu(request, slug):
    """Le contenu du menu « Filtres » d'une liste, demandé à son ouverture : un fragment, sans cadre."""
    r = crud._trouver(slug, request)
    return render(request, 'interface/_filtres_menu.html', {'filtres': filtres_de(request, r)})


@login_required
@require_POST
def filtre_enregistrer(request, slug):
    """Retient la recherche d'une liste (`requete`) sous un nom (`nom`), pour soi ou pour tous ceux qui voient
    l'écran (`partage`), puis ramène à cette recherche. Le même nom remplace le filtre qu'on avait."""
    r = crud._trouver(slug, request)
    requete = requete_de_filtre(request.POST.get('requete', ''))
    nom = texte_saisi(request.POST.get('nom', ''), NOM_DE_FILTRE)
    if not requete:
        messages.error(request, 'Rien à enregistrer : filtrez ou triez la liste, puis enregistrez la recherche.')
        return redirect(r.url())
    if len(requete) > REQUETE_DE_FILTRE:
        messages.error(request, 'Cette recherche est trop longue pour être enregistrée. Réduisez-la, puis '
                                'enregistrez-la.')
    elif not nom:
        messages.error(request, 'Donnez un nom à cette recherche.')
    else:
        _filtre, cree = FiltreEnregistre.objects.update_or_create(
            utilisateur=request.user, ecran=r.slug, nom=nom,
            defaults={'requete': requete, 'partage': bool(request.POST.get('partage'))})
        messages.success(request, f'Filtre « {nom} » enregistré.' if cree
                         else f'Filtre « {nom} » remplacé par cette recherche.')
    return redirect(f'{r.url()}?{requete}')


@login_required
@require_POST
def filtre_retirer(request, pk):
    """Retire un filtre enregistré : seul son auteur le peut. Ramène aux filtres de l'écran."""
    filtre = get_object_or_404(FiltreEnregistre, pk=pk, utilisateur=request.user)
    filtre.delete()
    messages.success(request, f'Filtre « {filtre.nom} » retiré.')
    return redirect('filtres', filtre.ecran)


urls = [
    path('interface/onglets/fermer/', onglet_fermer, name='onglet-fermer'),
    path('interface/favoris/', favoris, name='favoris'),
    path('interface/favoris/menu/', favoris_menu, name='favoris-menu'),
    path('interface/favoris/ajouter/', favori_ajouter, name='favori-ajouter'),
    path('interface/favoris/<int:pk>/', favori_modifier, name='favori-modifier'),
    path('interface/filtres/<slug:slug>/', filtres, name='filtres'),
    path('interface/filtres/<slug:slug>/menu/', filtres_menu, name='filtres-menu'),
    path('interface/filtres/<slug:slug>/enregistrer/', filtre_enregistrer, name='filtre-enregistrer'),
    path('interface/filtres/<int:pk>/retirer/', filtre_retirer, name='filtre-retirer'),
]
