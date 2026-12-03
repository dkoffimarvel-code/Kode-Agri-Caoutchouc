"""Petit cadre générique : chaque écran de gestion est une « ressource » déclarée dans ecrans.py."""
import copy
from datetime import date, datetime, time
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import models
from django.db.models import ProtectedError, Q, prefetch_related_objects
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.http import urlencode

from . import grille, onglets
from .fiche import panneaux_de_saisie
from .models import Devise, Historique, PieceJointe, journaliser, param_texte

REGISTRE = {}        # slug -> Ressource
PAR_MODELE = {}      # modèle -> Ressource
PAGES = []           # pages hors ressources : (groupe, titre, nom d'URL, rôles)
GROUPES = ['Planteurs et coopératives', 'Achats et stock', 'Immobilisations', 'Production', 'Qualité', 'Maintenance', 'Parc automobile',
           'Logistique et vente',
           'Notes de frais', 'Ressources humaines', 'Paie et missions', 'Recrutement et carrière', 'Comptabilité et trésorerie', 'Contrôle de gestion', 'Stock et comptabilité',
           'Paramétrage']


class Action:
    def __init__(self, code, libelle, fn, visible=None, champs=(), style='', confirmer='', roles=None):
        self.code, self.libelle, self.fn, self.visible = code, libelle, fn, visible
        self.champs, self.style, self.confirmer, self.roles = champs, style, confirmer, roles


class Choix:
    """Liste de choix évaluée à l'affichage (pour un champ d'action alimenté par la base). Avec `par_objet`, la fonction
    reçoit le document affiché (les factures du même client…)."""
    def __init__(self, fn, par_objet=False):
        self.fn, self.par_objet = fn, par_objet

    def __iter__(self):
        return iter(self.fn())


def _lier(action, obj):
    """L'action avec ses choix propres au document affiché."""
    if not any(isinstance(t, Choix) and t.par_objet for _n, _l, t, _r in action.champs):
        return action
    lie = copy.copy(action)
    lie.champs = [(n, l, list(t.fn(obj)) if isinstance(t, Choix) and t.par_objet else t, r) for n, l, t, r in action.champs]
    return lie


class Lignes:
    """Tableau de lignes liées affiché sur la fiche, avec ajout / modification / suppression éventuels."""
    def __init__(self, titre, attr, colonnes, champs=None, editable=None, supprimable=True, actions=(), ajout=True,
                 prefetch=(), limite=None, pieces=False, entetes=None):
        self.titre, self.attr, self.colonnes, self.champs = titre, attr, colonnes, champs
        self.entetes = entetes or {}  # en-têtes courts, par colonne ; le formulaire garde les libellés du modèle
        self.pieces = pieces         # chaque ligne reçoit ses justificatifs : fichier au formulaire, liens au tableau
        self.editable = editable or (lambda obj: True)
        # ajout et supprimable : booléen ou fonction(objet de la fiche)
        self.supprimable, self.actions, self.ajout = supprimable, actions, ajout
        self.prefetch = prefetch     # relations multiples à précharger pour les colonnes calculées (prefetch_related)
        self.limite = limite         # nombre de lignes affichées au plus (les premières dans l'ordre du modèle)

    def peut_ajouter(self, obj):
        return self.ajout(obj) if callable(self.ajout) else self.ajout

    def peut_supprimer(self, obj):
        return self.supprimable(obj) if callable(self.supprimable) else self.supprimable


class Ressource:
    modele = None
    slug = ''
    groupe = ''
    titre = None
    colonnes = ()
    recherche = ()
    filtres = ()
    champs = None            # champs du formulaire ; None = ni création ni modification
    sections = None          # [(titre, [champs])] pour la fiche ; défaut : champs
    lignes = ()
    actions = ()
    roles = None             # rôles autorisés à agir ; None = tous
    lecteurs = None          # rôles autorisés à consulter en plus ; None = tous
    creation = True
    suppression = False
    gabarit = None           # gabarit inclus en bas de fiche
    au_menu = True
    pieces = False           # pièces jointes sur la fiche (RG-2.2)
    periode = None           # champ date filtrable par plage « du … au … » dans la liste
    totaux = ()              # colonnes numériques totalisées sur la sélection de la liste
    prefetch = ()            # relations multiples que lisent les colonnes calculées de la liste et de la fiche

    def queryset(self, request):
        return self.modele.objects.all()

    def queryset_liste(self, request):
        """Les objets de la liste : ceux de `queryset`, avec les préchargements (`prefetch`) de ses colonnes calculées.
        Les clés étrangères des colonnes sont jointes d'office (voir `chemins_a_joindre`)."""
        qs = self.queryset(request)
        return qs.prefetch_related(*self.prefetch) if self.prefetch else qs

    def modifiable(self, obj):
        return True

    def liens(self, obj):
        return []

    def initial(self, request):
        return {c: request.GET[c] for c in (self.champs or []) if c in request.GET}

    def champs_pour(self, obj):
        return self.champs

    def sections_pour(self, obj):
        """Les sections de la fiche de cet objet : par défaut, toutes."""
        return self.sections

    def formulaire(self, form, request, obj):
        pass

    def concerne(self, obj):
        return True

    def autorise(self, action, obj, user):
        """Droit de cet utilisateur sur cette action pour cet objet, au-delà de son rôle (approbation hiérarchique…)."""
        return True

    def peut_modifier(self, obj, user):
        """Droit de cet utilisateur de modifier ce document, au-delà de son état (`modifiable`)."""
        return True

    def lignes_modifiables(self, lignes, obj, user):
        """Droit de cet utilisateur d'ajouter, de modifier ou de retirer ces lignes, au-delà de leur état."""
        return True

    def formulaire_ligne(self, lignes, form, request, obj):
        """Ajuste le formulaire d'une ligne (choix proposés…)."""

    def apres_enregistrement(self, obj, request):
        pass

    def apres_action(self, action, obj, request):
        """Après une action réussie depuis la fiche (transmission à la FNE après validation…)."""
        pass

    def contexte(self, obj, request):
        return {}

    # --
    @property
    def nom(self):
        return self.titre or initiale(self.modele._meta.verbose_name_plural)

    def peut_agir(self, user):
        return a_role(user, self.roles)

    def peut_voir(self, user):
        return self.peut_agir(user) or self.lecteurs is None or a_role(user, list(self.lecteurs) + ['Direction'])

    def url(self, obj=None):
        return reverse('detail', args=[self.slug, obj.pk]) if obj is not None else reverse('liste', args=[self.slug])


def initiale(texte):
    """Majuscule initiale, sans toucher au reste : « TVA », « CAPEX » ou « HT » gardent leurs capitales."""
    texte = str(texte)
    return texte[:1].upper() + texte[1:]


def ressource_de(obj, user):
    for r in PAR_MODELE.get(type(obj), []):
        if r.concerne(obj) and r.peut_voir(user):
            return r
    return None


def enregistrer(cls):
    r = cls()
    REGISTRE[r.slug] = r
    PAR_MODELE.setdefault(r.modele, []).append(r)
    return cls


def page(groupe, titre, nom_url, roles=None):
    """Page hors ressources au menu : `roles` est une liste de rôles, ou une fonction de l'utilisateur."""
    PAGES.append((groupe, titre, nom_url, roles))


def a_role(user, roles):
    if user.is_superuser or roles is None:
        return True
    if not hasattr(user, '_roles'):
        user._roles = set(user.groups.values_list('name', flat=True))
    return bool(user._roles & set(roles))


def role_requis(user, roles):
    if not a_role(user, roles):
        raise PermissionDenied('Votre profil ne permet pas cette opération.')


def contexte_menu(request):
    if not request.user.is_authenticated:
        return {}
    menu = {g: [] for g in GROUPES}
    for r in REGISTRE.values():
        if r.au_menu and r.peut_voir(request.user):
            menu[r.groupe].append((r.nom, r.url()))
    for groupe, titre, nom_url, roles in PAGES:
        if roles(request.user) if callable(roles) else a_role(request.user, roles):
            menu[groupe].append((titre, reverse(nom_url)))
    menu = [(g, items) for g, items in menu.items() if items]
    return {'menu': menu, 'chemin': request.path, 'actif': entree_active(menu, request.path)}


def entree_active(menu, chemin):
    """L'adresse de l'entrée du menu à marquer : le plus long préfixe du chemin courant — la fiche et la saisie d'un
    écran marquent son entrée. L'accueil n'en marque aucune."""
    return max((url for _groupe, entrees in menu for _titre, url in entrees if url != '/' and chemin.startswith(url)),
               key=len, default=None)


# ---------------------------------------------------------------- Lecture des valeurs

def resoudre(obj, chemin):
    """Valeur d'un chemin « a__b » : champ, propriété ou méthode ; libellé des listes de choix."""
    for i, nom in enumerate(chemin.split('__')):
        if obj is None:
            return None
        affichage = getattr(obj, f'get_{nom}_display', None)
        if affichage and i == chemin.count('__'):
            return affichage()
        try:
            obj = getattr(obj, nom)
        except ObjectDoesNotExist:
            return None
        if callable(obj) and not isinstance(obj, models.Model) and not hasattr(obj, 'all'):
            obj = obj()
    return obj


def libelle_colonne(modele, chemin):
    nom = chemin.split('__')[0] if '__' in chemin else chemin
    cible = modele
    try:
        parts = chemin.split('__')
        for p in parts[:-1]:
            cible = cible._meta.get_field(p).related_model
        nom = parts[-1]
        return initiale(cible._meta.get_field(nom).verbose_name)
    except (FieldDoesNotExist, AttributeError):
        attr = getattr(cible, nom, None)
        return getattr(attr, 'short_description', nom.replace('_', ' ').capitalize())


def champ_du_chemin(modele, chemin):
    """Champ désigné par un chemin « a__b » : celui d'un modèle lié sert de filtre comme un champ du modèle lui-même."""
    *relations, nom = chemin.split('__')
    for relation in relations:
        modele = modele._meta.get_field(relation).related_model
    return modele._meta.get_field(nom)


def chemins_a_joindre(modele, colonnes):
    """Les clés étrangères (ou un-à-un) que traversent les colonnes, à joindre en une requête (select_related) plutôt qu'à
    relire ligne par ligne. Un chemin compris dans un plus long disparaît : « facture__client » joint aussi la facture."""
    chemins = []
    for colonne in colonnes:
        cible, parcours = modele, []
        for nom in colonne.split('__'):
            try:
                champ = cible._meta.get_field(nom)
            except FieldDoesNotExist:
                break
            if not (champ.concrete and (champ.many_to_one or champ.one_to_one)):
                break
            parcours.append(nom)
            cible = champ.related_model
        if parcours and '__'.join(parcours) not in chemins:
            chemins.append('__'.join(parcours))
    return [c for c in chemins if not any(autre.startswith(c + '__') for autre in chemins)]


def joindre(qs, colonnes, prefetch=()):
    """Le jeu d'objets avec les jointures de ses colonnes et ses préchargements. Jamais select_related() sans argument :
    il suivrait toutes les clés étrangères non nulles."""
    chemins = chemins_a_joindre(qs.model, colonnes)
    if chemins:
        qs = qs.select_related(*chemins)
    return qs.prefetch_related(*prefetch) if prefetch else qs


def valeur_cellule(obj, chemin):
    """(valeur brute, valeur affichée) d'une colonne, en n'appelant qu'une fois une méthode : la classe de la cellule suit
    la première (un nombre s'aligne à droite), l'affichage la seconde (libellé d'un choix)."""
    parties = chemin.split('__')
    for nom in parties[:-1]:
        if obj is None:
            return None, None
        try:
            obj = getattr(obj, nom)
        except ObjectDoesNotExist:
            return None, None
        if callable(obj) and not isinstance(obj, models.Model) and not hasattr(obj, 'all'):
            obj = obj()
    if obj is None:
        return None, None
    nom = parties[-1]
    affichage = getattr(obj, f'get_{nom}_display', None)
    try:
        v = getattr(obj, nom)
    except ObjectDoesNotExist:
        return None, None
    if affichage:
        return v, affichage()
    if callable(v) and not isinstance(v, models.Model) and not hasattr(v, 'all'):
        v = v()
    return v, v


def brut(obj, chemin):
    nom = chemin.split('__')[-1]
    cible = obj
    for p in chemin.split('__')[:-1]:
        cible = getattr(cible, p, None)
    try:
        return getattr(cible, nom, None) if cible is not None else None
    except ObjectDoesNotExist:
        return None


def nombre(v):
    v = Decimal(v)
    texte = f'{v:,.2f}'.replace(',', ' ').replace('.', ',')
    return texte[:-3] if texte.endswith(',00') else texte


def nombre_exact(v):
    """Un poids, un taux : sans zéros inutiles ni arrondi, milliers séparés comme nombre() — 1 000,5 ; 0,0335."""
    return f'{Decimal(v).normalize():,f}'.replace(',', ' ').replace('.', ',')


def formater(v):
    if v is None or v == '':
        return '—'
    if isinstance(v, bool):
        return 'Oui' if v else 'Non'
    if isinstance(v, (Decimal, float)):
        return nombre(v)
    if isinstance(v, datetime):
        return v.strftime('%d/%m/%Y %H:%M')
    if isinstance(v, date):
        return v.strftime('%d/%m/%Y')
    if isinstance(v, time):
        return v.strftime('%H:%M')
    return str(v)


# ---------------------------------------------------------------- Formulaires

class SelectDevise(forms.Select):
    """Le choix d'une devise parmi celles du référentiel, lues au rendu du formulaire. Un code déjà enregistré qui n'y
    figure pas reste proposé en tête : la fiche s'affiche telle quelle et son enregistrement le refuse."""

    def __init__(self, attrs=None, vide=False):
        super().__init__(attrs)
        self.vide = vide

    def optgroups(self, name, value, attrs=None):
        devises = [(code, f'{code} — {libelle}') for code, libelle in Devise.objects.values_list('code', 'libelle')]
        connus = {code for code, _ in devises}
        self.choices = ([('', '—')] if self.vide else []) + [(v, v) for v in value if v and v not in connus] + devises
        return super().optgroups(name, value, attrs)


def _champ_formulaire(champ, **kwargs):
    if isinstance(champ, models.CharField) and champ.name == 'devise' and not champ.choices:
        kwargs['widget'] = SelectDevise(vide=champ.blank)
    elif isinstance(champ, models.DateTimeField):
        kwargs['widget'] = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
    elif isinstance(champ, models.DateField):
        kwargs['widget'] = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
    elif isinstance(champ, models.TimeField):
        kwargs['widget'] = forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')
    elif isinstance(champ, models.TextField):
        kwargs['widget'] = forms.Textarea(attrs={'rows': 3})
    elif isinstance(champ, models.BooleanField) and champ.null:
        kwargs['widget'] = forms.Select(choices=[('', '— choisir —'), ('true', 'Oui'), ('false', 'Non')])
    return champ.formfield(**kwargs)


def fabrique(modele, champs):
    return forms.modelform_factory(modele, fields=champs, formfield_callback=_champ_formulaire)


def controle_fichier(fichier):
    """Le motif du refus d'une pièce jointe (format, taille), ou '' si elle est acceptée."""
    formats = [f.strip().lower() for f in param_texte('EXTENSIONS_PIECES').split(',')]
    if fichier.name.rsplit('.', 1)[-1].lower() not in formats:
        return 'Format non accepté. Formats autorisés : ' + ', '.join(formats) + '.'
    if fichier.size > 15 * 1024 * 1024:
        return 'Fichier trop volumineux (15 Mo au plus).'
    return ''


def _valider_fichier(fichier):
    if motif := controle_fichier(fichier):
        raise ValidationError(motif)


def formulaire_de_ligne(l, modele, *args, **kwargs):
    """Le formulaire d'une ligne du tableau `l` ; avec ses pièces, un fichier « Justificatif » facultatif."""
    form = fabrique(modele, l.champs)(*args, **kwargs)
    if l.pieces:
        form.fields['piece'] = forms.FileField(label='Justificatif', required=False, validators=[_valider_fichier])
    return form


def libelle_de_piece(texte):
    """Le libellé d'une pièce jointe, coupé à la longueur de son champ : un nom de fichier peut la dépasser."""
    return texte[:PieceJointe._meta.get_field('libelle').max_length]


def joindre_a_la_ligne(request, fiche, ligne, fichier):
    """Le fichier envoyé avec la ligne devient sa pièce jointe ; l'historique de la fiche le note."""
    if not fichier:
        return
    PieceJointe.objects.create(objet_type=ligne._meta.label, objet_id=ligne.pk, fichier=fichier, auteur=request.user,
                               libelle=libelle_de_piece(fichier.name), type_piece='AUTRE')
    journaliser(request.user, fiche, 'Pièce jointe ajoutée', f'{fichier.name} — {ligne}')


def fiche_de_piece(piece):
    """(écran, pk de la fiche) dont dépend une pièce jointe : la fiche elle-même, ou la fiche d'une ligne à justificatifs."""
    for r in REGISTRE.values():
        if r.pieces and r.modele._meta.label == piece.objet_type:
            return r, piece.objet_id
    for r in REGISTRE.values():
        for l in r.lignes:
            if not l.pieces:
                continue
            rel = r.modele._meta.get_field(l.attr)
            if rel.related_model._meta.label == piece.objet_type:
                fiche = rel.related_model.objects.filter(pk=piece.objet_id).values_list(rel.field.attname, flat=True).first()
                return (r, fiche) if fiche is not None else None
    return None


def cloisonner(form, user):
    """Filtrage à la saisie : seuls les tiers et centres de coûts visibles par l'utilisateur sont proposés.

    Les salariés ne sont jamais proposés d'office : leurs écrans (notes de frais) les choisissent eux-mêmes."""
    from .models import CentreCout, Tiers, filtrer_par_centre
    for champ in form.fields.values():
        qs = getattr(champ, 'queryset', None)
        if qs is not None and qs.model in (CentreCout, Tiers):
            champ.queryset = filtrer_par_centre(qs, user)
            if qs.model is Tiers:
                champ.queryset = champ.queryset.exclude(type='SALARIE')
    return form


def _trouver(slug, request, agir=False):
    r = REGISTRE.get(slug)
    if not r:
        raise Http404
    if not (r.peut_agir(request.user) if agir else r.peut_voir(request.user)):
        raise PermissionDenied('Votre profil ne donne pas accès à cet écran.')
    return r


def _erreurs(request, e):
    for m in (e.messages if hasattr(e, 'messages') else [str(e)]):
        messages.error(request, m)


# ---------------------------------------------------------------- Vues

@login_required
def liste(request, slug):
    """La liste d'un écran : recherche globale, filtres déclarés, plage de dates, recherches de colonne, totaux, tri,
    page. Une valeur incomprise ne filtre pas ; un filtre ou une colonne la signale (`invalide`)."""
    r = _trouver(slug, request)
    qs = r.queryset_liste(request)
    q = request.GET.get('q', '').replace('\x00', '').strip()
    if q and r.recherche:
        cond = Q()
        for c in r.recherche:
            cond |= Q(**{f'{c}__icontains': q})
        qs = qs.filter(cond)
    filtres = []
    for nom in r.filtres:
        champ = champ_du_chemin(r.modele, nom)
        valeur, invalide, cherchees = request.GET.get(nom, '').strip(), False, None
        if champ.choices or isinstance(champ, models.BooleanField):
            choix = grille.choix(champ)
            options, cherchees = [c[:2] for c in choix], {c[0]: c[2] for c in choix}
        else:
            limite = champ.get_limit_choices_to()
            cible = champ.related_model.objects.filter(**limite) if isinstance(limite, dict) else champ.related_model.objects.all()
            options = [(str(o.pk), str(o)) for o in cible[:300]]
        if valeur:
            try:
                if '\x00' in valeur:
                    raise ValueError(valeur)
                # Un lien se filtre par la clé du document lié : ce qui n'en est pas une n'est pas compris.
                cherchee = champ.target_field.clean(valeur, None) if cherchees is None else cherchees[valeur]
                qs = qs.filter(**{nom: cherchee})
            except (KeyError, ValueError, ValidationError):
                valeur, invalide = '', True
        filtres.append({'nom': nom, 'libelle': initiale(champ.verbose_name), 'options': options, 'valeur': valeur,
                        'invalide': invalide, 'colonne': nom in r.colonnes})
    plage = None
    if r.periode:
        plage = {'du': request.GET.get('du', ''), 'au': request.GET.get('au', '')}
        # Un horodatage se filtre sur son jour : « au 31 » comprend toute la journée du 31.
        jour = f'{r.periode}__date' if isinstance(r.modele._meta.get_field(r.periode), models.DateTimeField) else r.periode
        for borne, operateur in (('du', 'gte'), ('au', 'lte')):
            try:
                if plage[borne]:
                    qs = qs.filter(**{f'{jour}__{operateur}': date.fromisoformat(plage[borne])})
            except ValueError:
                plage[borne] = ''
    qs, saisies = grille.rechercher(r, request, qs)
    selection = qs
    qs, tri = grille.trier(r, request, qs)
    if not qs.ordered:
        qs = qs.order_by('pk')
    if request.GET.get('export') == 'csv':
        return grille.exporter(r, qs)
    # Ramené au centime : SQLite additionne en flottants.
    totaux = [(libelle_colonne(r.modele, c),
               Decimal(selection.aggregate(t=models.Sum(c))['t'] or 0).quantize(Decimal('0.01'))) for c in r.totaux]
    pagination = Paginator(joindre(qs, r.colonnes), 50).get_page(request.GET.get('page'))
    colonnes = grille.colonnes(r, request, filtres, tri, saisies)
    vue = grille.vue(request)
    filtre_actif = bool((q and r.recherche) or saisies or (plage and (plage['du'] or plage['au']))
                        or any(f['valeur'] or f['invalide'] for f in filtres))
    requete = grille.requete(request).urlencode()
    gardes = urlencode([(nom, valeur) for nom, valeur in (('tri', tri), ('vue', vue)) if valeur not in ('', 'grille')])
    return render(request, 'liste.html', {
        'r': r, 'page_obj': pagination, 'q': q, 'filtres': filtres, 'plage': plage, 'totaux': totaux,
        # Sans colonnes, tous les filtres déclarés se rangent dans la bande au-dessus des cartes.
        'hors_colonnes': filtres if vue == 'cartes' else [f for f in filtres if not f['colonne']],
        'colonnes': colonnes, 'entetes': [c['libelle'] for c in colonnes],
        'tri': tri, 'vue': vue, 'carte': grille.carte(colonnes) if vue == 'cartes' else None,
        'caches': grille.caches(tri, vue, saisies), 'bascule': grille.bascule(request),
        'recherches': grille.recherches(colonnes, saisies, request) if vue == 'cartes' else [],
        'requete': requete, 'url_export': f'?{requete}&export=csv' if requete else '?export=csv',
        'filtre_actif': filtre_actif, 'url_sans_filtre': r.url() + (f'?{gardes}' if gardes else ''),
        'peut_creer': r.creation and r.champs and r.peut_agir(request.user)})


def _formulaire(request, r, obj=None):
    Form = fabrique(r.modele, r.champs_pour(obj))
    form = Form(request.POST or None, request.FILES or None, instance=obj, initial=None if obj else r.initial(request))
    cloisonner(form, request.user)
    r.formulaire(form, request, obj)
    if request.method == 'POST' and form.is_valid():
        ancien = r.modele.objects.get(pk=obj.pk) if obj else None      # form.is_valid() a déjà modifié obj
        avant = {c: formater(brut(ancien, c)) for c in form.changed_data} if obj else {}
        try:
            objet = form.save()
        except ValidationError as e:
            _erreurs(request, e)
        else:
            if obj:
                detail = ' ; '.join(f'{libelle_colonne(r.modele, c)} : {avant[c]} → {formater(brut(objet, c))}'
                                    for c in form.changed_data)
                if detail:
                    journaliser(request.user, objet, 'Modification', detail)
            else:
                journaliser(request.user, objet, 'Création')
            r.apres_enregistrement(objet, request)
            messages.success(request, 'Enregistré.')
            return redirect(r.url(objet))
    return render(request, 'formulaire.html', {'r': r, 'form': form, 'objet': obj,
                                               'panneaux': panneaux_de_saisie(r, form),
                                               'retour': r.url(obj) if obj else onglets.url_liste(request, r)})


@login_required
def creer(request, slug):
    r = _trouver(slug, request, agir=True)
    if not (r.creation and r.champs):
        raise Http404
    return _formulaire(request, r)


@login_required
def modifier(request, slug, pk):
    r = _trouver(slug, request, agir=True)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    if not r.peut_modifier(obj, request.user):
        raise PermissionDenied('La modification de ce document ne vous revient pas.')
    if not r.champs_pour(obj) or not r.modifiable(obj):
        messages.error(request, 'Ce document n\'est plus modifiable.')
        return redirect(r.url(obj))
    return _formulaire(request, r, obj)


@login_required
def detail(request, slug, pk):
    r = _trouver(slug, request)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    if r.prefetch:
        prefetch_related_objects([obj], *r.prefetch)      # la fiche seule : les écritures n'en paient pas le coût
    peut = r.peut_agir(request.user)
    sections = r.sections_pour(obj) or [('', r.champs or [])]
    tableaux = []
    for l in r.lignes:
        editable = peut and l.editable(obj) and l.champs and r.lignes_modifiables(l, obj, request.user)
        formulaire = None
        if editable and l.peut_ajouter(obj):
            formulaire = cloisonner(formulaire_de_ligne(l, getattr(obj, l.attr).model, prefix=l.attr), request.user)
            r.formulaire_ligne(l, formulaire, request, obj)
        objets = joindre(getattr(obj, l.attr).all(), l.colonnes, l.prefetch)
        affiches = list(objets[:l.limite] if l.limite else objets)
        pieces = None
        if l.pieces:                                  # les justificatifs des lignes affichées, en une requête
            pieces = {}
            for p in PieceJointe.objects.filter(objet_type=getattr(obj, l.attr).model._meta.label,
                                                objet_id__in=[o.pk for o in affiches]).order_by('date', 'id'):
                pieces.setdefault(p.objet_id, []).append(p)
        tableaux.append({
            'l': l, 'entetes': [l.entetes.get(c) or libelle_colonne(getattr(obj, l.attr).model, c) for c in l.colonnes],
            'objets': [(o, [a for a in l.actions if a_role(request.user, a.roles if a.roles is not None else r.roles)
                            and (a.visible is None or a.visible(o))])
                        for o in affiches],
            'editable': editable, 'supprimable': bool(editable) and l.peut_supprimer(obj), 'form': formulaire,
            'pieces': pieces})
    actions = [_lier(a, obj) for a in r.actions if a_role(request.user, a.roles if a.roles is not None else r.roles)
               and (a.visible is None or a.visible(obj)) and r.autorise(a, obj, request.user)]
    ctx = {'r': r, 'objet': obj, 'tableaux': tableaux, 'actions': actions, 'liens': r.liens(obj),
           'sections': [(t, [(libelle_colonne(r.modele, c), c) for c in cs]) for t, cs in sections],
           'peut_agir': peut, 'peut_creer': bool(r.creation and r.champs and peut),
           'peut_modifier': peut and r.champs_pour(obj) and r.modifiable(obj) and r.peut_modifier(obj, request.user),
           'peut_supprimer': peut and r.suppression and r.modifiable(obj),
           'historique': Historique.objects.filter(objet_type=obj._meta.verbose_name.capitalize(), objet_id=str(obj.pk))
                                           .select_related('utilisateur')[:15]}
    if r.pieces:
        ctx.update(pieces=PieceJointe.de(obj).select_related('auteur'), types_piece=PieceJointe.TYPES,
                   formats=param_texte('EXTENSIONS_PIECES'))
    ctx.update(r.contexte(obj, request))
    return render(request, 'detail.html', ctx)


def _executer(request, fn, *args):
    """Exécute l'opération et en rend compte à l'utilisateur ; vrai si elle a réussi."""
    try:
        message = fn(*args)
    except ValidationError as e:
        _erreurs(request, e)
    except (ValueError, ArithmeticError):
        messages.error(request, 'Valeur saisie invalide.')
    else:
        messages.success(request, message or 'Opération effectuée.')
        return True
    return False


@login_required
def action(request, slug, pk, code):
    r = _trouver(slug, request)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    a = next((a for a in r.actions if a.code == code), None)
    if not a or request.method != 'POST':
        raise Http404
    role_requis(request.user, a.roles if a.roles is not None else r.roles)
    if not r.autorise(a, obj, request.user):
        raise PermissionDenied('Cette opération ne vous revient pas pour ce document.')
    if _executer(request, a.fn, obj, request.user, request.POST):
        r.apres_action(a, obj, request)
        from .notifications import apres_action
        apres_action(r, a, obj, request.user, request.POST)
    if not r.modele.objects.filter(pk=pk).exists():
        return redirect(r.url())
    return redirect(r.url(obj))


@login_required
def supprimer(request, slug, pk):
    r = _trouver(slug, request, agir=True)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    if request.method != 'POST' or not r.suppression or not r.modifiable(obj):
        raise Http404
    try:
        journaliser(request.user, obj, 'Suppression')
        obj.delete()
    except ProtectedError:
        messages.error(request, 'Suppression impossible : cet élément est utilisé par d\'autres documents.')
        return redirect(r.url(obj))
    messages.success(request, 'Supprimé.')
    return redirect(r.url())


def _ligne(request, slug, pk, attr):
    r = _trouver(slug, request, agir=True)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    l = next((l for l in r.lignes if l.attr == attr), None)
    if not l or not l.champs or not l.editable(obj) or not r.lignes_modifiables(l, obj, request.user):
        raise PermissionDenied('Ces lignes ne sont plus modifiables.')
    return r, obj, l, getattr(obj, attr)


@login_required
def ligne_ajouter(request, slug, pk, attr):
    r, obj, l, gestionnaire = _ligne(request, slug, pk, attr)
    if not l.peut_ajouter(obj):
        raise PermissionDenied('On n\'ajoute pas de ligne ici.')
    if request.method == 'POST':
        instance = gestionnaire.model(**{gestionnaire.field.name: obj})
        form = formulaire_de_ligne(l, gestionnaire.model, request.POST, request.FILES, instance=instance, prefix=attr)
        r.formulaire_ligne(l, form, request, obj)
        if form.is_valid():
            try:
                form.instance.validate_unique()       # unicité avec la fiche, que le formulaire ne porte pas
                ligne = form.save()
                joindre_a_la_ligne(request, obj, ligne, form.cleaned_data.get('piece'))
                messages.success(request, 'Ligne ajoutée.')
            except ValidationError as e:
                _erreurs(request, e)
        else:
            for champ, erreurs in form.errors.items():
                nom = '' if champ == '__all__' else f'{form.fields[champ].label} : '
                messages.error(request, nom + ' '.join(erreurs))
    return redirect(r.url(obj))


@login_required
def ligne_modifier(request, slug, pk, attr, ligne_pk):
    r, obj, l, gestionnaire = _ligne(request, slug, pk, attr)
    ligne = get_object_or_404(gestionnaire, pk=ligne_pk)
    form = formulaire_de_ligne(l, gestionnaire.model, request.POST or None, request.FILES or None, instance=ligne)
    r.formulaire_ligne(l, form, request, obj)
    if request.method == 'POST' and form.is_valid():
        try:
            form.instance.validate_unique()           # unicité avec la fiche, que le formulaire ne porte pas
        except ValidationError as e:
            form.add_error(None, e.messages)
        else:
            form.save()
            joindre_a_la_ligne(request, obj, ligne, form.cleaned_data.get('piece'))
            messages.success(request, 'Ligne modifiée.')
            return redirect(r.url(obj))
    return render(request, 'formulaire.html', {'r': r, 'form': form, 'objet': obj, 'retour': r.url(obj),
                                               'panneaux': [('', list(form))],
                                               'titre': f'{l.titre} — modifier une ligne'})


@login_required
def ligne_supprimer(request, slug, pk, attr, ligne_pk):
    r, obj, l, gestionnaire = _ligne(request, slug, pk, attr)
    if request.method == 'POST' and l.peut_supprimer(obj):
        try:
            ligne = get_object_or_404(gestionnaire, pk=ligne_pk)
            pieces = PieceJointe.de(ligne) if l.pieces else PieceJointe.objects.none()
            ligne.delete()
            pieces.delete()                           # ses justificatifs partent avec elle
        except ProtectedError:
            messages.error(request, 'Suppression impossible : cette ligne est utilisée ailleurs.')
    return redirect(r.url(obj))


@login_required
def ligne_action(request, slug, pk, attr, ligne_pk, code):
    r = _trouver(slug, request)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    l = next((l for l in r.lignes if l.attr == attr), None)
    a = next((a for a in (l.actions if l else ()) if a.code == code), None)
    if not a or request.method != 'POST':
        raise Http404
    role_requis(request.user, a.roles if a.roles is not None else r.roles)
    _executer(request, a.fn, get_object_or_404(getattr(obj, attr), pk=ligne_pk), request.user, request.POST)
    return redirect(r.url(obj))


@login_required
def piece_ajouter(request, slug, pk):
    r = _trouver(slug, request, agir=True)
    obj = get_object_or_404(r.queryset(request), pk=pk)
    fichier = request.FILES.get('fichier')
    if request.method != 'POST' or not r.pieces:
        raise Http404
    if not fichier:
        messages.error(request, 'Choisissez un fichier.')
    elif motif := controle_fichier(fichier):
        messages.error(request, motif)
    else:
        PieceJointe.objects.create(objet_type=obj._meta.label, objet_id=obj.pk, fichier=fichier, auteur=request.user,
                                   libelle=libelle_de_piece(request.POST.get('libelle') or fichier.name),
                                   type_piece=request.POST.get('type_piece') or 'AUTRE')
        journaliser(request.user, obj, 'Pièce jointe ajoutée', fichier.name)
        messages.success(request, 'Pièce jointe ajoutée.')
    return redirect(r.url(obj))


@login_required
def piece_telecharger(request, pk):
    from django.http import FileResponse
    piece = get_object_or_404(PieceJointe, pk=pk)
    r, fiche = fiche_de_piece(piece) or (None, None)
    if not r or not r.peut_voir(request.user) or not r.queryset(request).filter(pk=fiche).exists():
        raise PermissionDenied('Vous n\'avez pas accès au document de cette pièce.')
    return FileResponse(piece.fichier.open('rb'), as_attachment=True, filename=piece.fichier.name.rsplit('/', 1)[-1])


urls = [
    path('e/<slug:slug>/<int:pk>/pieces/ajouter/', piece_ajouter, name='piece_ajouter'),
    path('pieces/<int:pk>/', piece_telecharger, name='piece_telecharger'),
    path('e/<slug:slug>/', liste, name='liste'),
    path('e/<slug:slug>/nouveau/', creer, name='creer'),
    path('e/<slug:slug>/<int:pk>/', detail, name='detail'),
    path('e/<slug:slug>/<int:pk>/modifier/', modifier, name='modifier'),
    path('e/<slug:slug>/<int:pk>/supprimer/', supprimer, name='supprimer'),
    path('e/<slug:slug>/<int:pk>/action/<slug:code>/', action, name='action'),
    path('e/<slug:slug>/<int:pk>/lignes/<str:attr>/ajouter/', ligne_ajouter, name='ligne_ajouter'),
    path('e/<slug:slug>/<int:pk>/lignes/<str:attr>/<int:ligne_pk>/modifier/', ligne_modifier, name='ligne_modifier'),
    path('e/<slug:slug>/<int:pk>/lignes/<str:attr>/<int:ligne_pk>/supprimer/', ligne_supprimer, name='ligne_supprimer'),
    path('e/<slug:slug>/<int:pk>/lignes/<str:attr>/<int:ligne_pk>/action/<slug:code>/', ligne_action, name='ligne_action'),
]
