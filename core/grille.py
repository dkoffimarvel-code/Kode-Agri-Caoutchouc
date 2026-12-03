"""La grille d'une liste, à la manière d'Axelor : tri par en-tête et recherche sous chaque colonne.

Tout part des colonnes que l'écran déclare (`Ressource.colonnes`) et de son jeu d'objets : un tri ou une recherche ne
montre que ce que la liste montrait, et un paramètre qui ne nomme pas une colonne est ignoré. Une colonne qui est un
champ de la base se trie ; elle se cherche selon sa nature — texte, liste de choix, date, nombre, lien vers un autre
document. Une colonne calculée (propriété, méthode) n'a ni tri ni recherche.

Une valeur incomprise — date impossible, nombre démesuré, choix inconnu, caractère nul — ne filtre pas et se signale :
jamais d'erreur.
"""
import csv
import re
from datetime import date, datetime, time
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Decimal
from itertools import islice

from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.lookups import Exact, IsNull
from django.http import StreamingHttpResponse
from django.utils import timezone

from . import onglets

# Les champs qui nomment un document : une colonne liée ne se cherche que par eux. Chercher par un champ que la liste
# n'affiche pas (téléphone, compte bancaire…) permettrait de le deviner.
CHAMPS_DE_NOM = ('numero', 'code', 'nom', 'libelle', 'designation', 'intitule', 'reference', 'numero_serie',
                 'immatriculation')
NOMS_D_UTILISATEUR = ('username', 'first_name', 'last_name')

PREFIXE = 'c_'               # la recherche de la colonne « libelle » passe par le paramètre « c_libelle »
VIDE = '-'                   # dans la requête, le choix dont la valeur est vide : sans valeur, on ne cherche pas
MAX_NOMBRE = 10 ** 15        # au-delà, un nombre saisi est démesuré

_NOMBRE = r'-?[0-9]+(?:[.,][0-9]+)?'
_COMPARAISON = re.compile(rf'(?:(?P<signe>>=|<=|>|<|=)?(?P<valeur>{_NOMBRE})|(?P<de>{_NOMBRE})\.\.(?P<a>{_NOMBRE}))')
_SIGNES = {None: 'exact', '=': 'exact', '>': 'gt', '>=': 'gte', '<': 'lt', '<=': 'lte'}
_JOUR = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_LARGE = Context(prec=60)    # arrondir une borne à la précision de sa colonne ne doit jamais déborder
_RIEN = Q(pk__in=[])         # une valeur que la colonne ne peut pas prendre : aucune ligne
_FORMULE = ('=', '+', '-', '@', '\t', '\r')    # ce par quoi un tableur reconnaît une formule
LOT_D_EXPORT = 500           # les lignes d'un export sont lues par paquets, jamais toutes en mémoire


def champ_de_colonne(modele, chemin):
    """Le champ de la base que montre une colonne, atteint par des liens à valeur unique (« ticket__date ») ;
    None pour une colonne calculée ou une relation à plusieurs valeurs."""
    *relations, nom = chemin.split('__')
    try:
        for relation in relations:
            champ = modele._meta.get_field(relation)
            if not (champ.concrete and (champ.many_to_one or champ.one_to_one)):
                return None
            modele = champ.related_model
        champ = modele._meta.get_field(nom)
    except FieldDoesNotExist:
        return None
    return champ if champ.concrete else None


def _est_un_lien(champ):
    return bool(champ.many_to_one or champ.one_to_one)


def champs_de_nom(modele):
    """Les champs de texte qui nomment un document de ce modèle, dans l'ordre où on les cherche."""
    noms = NOMS_D_UTILISATEUR if modele._meta.label_lower == settings.AUTH_USER_MODEL.lower() else CHAMPS_DE_NOM
    textes = {c.name for c in modele._meta.concrete_fields if isinstance(c, (models.CharField, models.TextField))}
    return [nom for nom in noms if nom in textes]


def nature(modele, chemin):
    """Comment une colonne se cherche : 'texte', 'choix', 'date', 'nombre', 'lien' — ou None si elle ne se cherche pas
    (colonne calculée, lien vers un document sans champ de nom, heure, fichier…)."""
    champ = champ_de_colonne(modele, chemin)
    if champ is None:
        return None
    if _est_un_lien(champ):
        return 'lien' if champs_de_nom(champ.related_model) else None
    if champ.choices or isinstance(champ, models.BooleanField):
        return 'choix'
    if isinstance(champ, models.DateField):                    # un horodatage en est un : il se cherche par son jour
        return 'date'
    if isinstance(champ, (models.IntegerField, models.DecimalField, models.FloatField)):
        return 'nombre'
    if isinstance(champ, (models.CharField, models.TextField)):
        return 'texte'
    return None


def choix(champ):
    """Les choix d'une colonne à liste ou d'un booléen : (valeur dans la requête, libellé, valeur cherchée)."""
    if champ.choices:
        return [(VIDE if valeur in ('', None) else str(valeur), str(libelle), valeur)
                for valeur, libelle in champ.flatchoices]
    return [('1', 'Oui', True), ('0', 'Non', False)]


def options(champ):
    """Les options de la liste déroulante d'une colonne à choix : (valeur dans la requête, libellé)."""
    return [(valeur, libelle) for valeur, libelle, _cherchee in choix(champ)]


def comparaison(texte):
    """Ce que demande une saisie de nombre : « 1500 » → [('exact', 1500)], « >1000 », « >= », « < », « <= »,
    « 1000..2000 » → [('gte', 1000), ('lte', 2000)]. Virgule décimale et espaces admis. None si la saisie n'est pas
    comprise ou si un nombre est démesuré."""
    serre = re.sub(r'\s', '', texte)
    trouve = _COMPARAISON.fullmatch(serre) if len(serre) <= 60 else None
    if not trouve:
        return None
    if trouve['valeur'] is not None:
        bornes = [(_SIGNES[trouve['signe']], trouve['valeur'])]
    else:
        bornes = [('gte', trouve['de']), ('lte', trouve['a'])]
    bornes = [(operateur, Decimal(nombre.replace(',', '.'))) for operateur, nombre in bornes]
    return None if any(abs(nombre) >= MAX_NOMBRE for _operateur, nombre in bornes) else bornes


def _critere_de_nombre(champ, chemin, bornes):
    """Le critère d'une comparaison sur une colonne de nombres ; None si une borne déborde de la colonne. Une borne plus
    fine que la colonne (« 5,5 » pour un entier) est ramenée à ce que la colonne peut valoir : « >5,5 » vaut « >5 »."""
    if isinstance(champ, models.DecimalField):
        decimales, plafond = champ.decimal_places, 10 ** (champ.max_digits - champ.decimal_places)
    elif isinstance(champ, models.IntegerField):
        decimales, plafond = 0, MAX_NOMBRE
    else:
        decimales, plafond = None, MAX_NOMBRE                 # nombre flottant : comparé tel quel
    critere = Q()
    for operateur, nombre in bornes:
        if decimales is None:
            nombre = float(nombre)
        else:
            pas = Decimal(1).scaleb(-decimales)
            dessous = nombre.quantize(pas, rounding=ROUND_FLOOR, context=_LARGE)
            dessus = nombre.quantize(pas, rounding=ROUND_CEILING, context=_LARGE)
            if operateur == 'exact' and dessous != dessus:
                return _RIEN
            nombre = dessous if operateur in ('exact', 'gt', 'lte') else dessus
            if abs(nombre) >= plafond:
                return None
            nombre = int(nombre) if decimales == 0 else nombre
        critere &= Q(**{chemin if operateur == 'exact' else f'{chemin}__{operateur}': nombre})
    return critere


def _jour(texte):
    """La date d'une saisie « aaaa-mm-jj », telle que l'envoie un champ de date ; None pour toute autre forme."""
    try:
        return date.fromisoformat(texte) if _JOUR.fullmatch(texte) else None
    except ValueError:
        return None


def _critere(modele, chemin, texte):
    """Le critère que pose une saisie sur une colonne ; None si elle n'est pas comprise."""
    champ, genre = champ_de_colonne(modele, chemin), nature(modele, chemin)
    if '\x00' in texte:
        return None
    if genre == 'texte':
        return Q(**{f'{chemin}__icontains': texte})
    if genre == 'lien':
        critere = Q()
        for nom in champs_de_nom(champ.related_model):
            critere |= Q(**{f'{chemin}__{nom}__icontains': texte})
        return critere
    if genre == 'choix':
        cherchees = {valeur: cherchee for valeur, _libelle, cherchee in choix(champ)}
        return Q(**{chemin: cherchees[texte]}) if texte in cherchees else None
    if genre == 'date':
        jour = _jour(texte)
        horodatage = isinstance(champ, models.DateTimeField)
        return Q(**{f'{chemin}__date' if horodatage else chemin: jour}) if jour else None
    bornes = comparaison(texte)
    return _critere_de_nombre(champ, chemin, bornes) if bornes else None


def rechercher(r, request, qs):
    """Applique les recherches de colonne de la requête (`c_<colonne>`). Rend (le jeu d'objets, les saisies) où
    saisies = {colonne: {'valeur', 'invalide'}} pour chaque colonne où quelque chose est saisi. Un filtre déclaré par
    l'écran garde son propre paramètre : il n'est pas cherché ici."""
    saisies = {}
    for chemin in r.colonnes:
        texte = request.GET.get(PREFIXE + chemin, '').strip()
        if not texte or chemin in r.filtres or nature(r.modele, chemin) is None:
            continue
        critere = _critere(r.modele, chemin, texte)
        saisies[chemin] = {'valeur': texte.replace('\x00', ''), 'invalide': critere is None}
        if critere is not None:
            qs = qs.filter(critere)
    return qs, saisies


def _peut_etre_vide(modele, chemin):
    """Vrai si la colonne peut ne rien valoir : son champ, ou un lien qui y mène, admet la valeur nulle."""
    for nom in chemin.split('__'):
        champ = modele._meta.get_field(nom)
        if champ.null:
            return True
        modele = champ.related_model
    return False


def _texte_vide(champ):
    """Vrai si la colonne est un texte qu'on peut laisser vide : '' s'y lit comme une case vide, au même titre qu'une
    valeur nulle — sauf si un choix lui donne un nom (« Non »)."""
    return (isinstance(champ, (models.CharField, models.TextField, models.FileField)) and champ.blank
            and '' not in dict(champ.flatchoices))


def _ordre_de_l_ecran(qs):
    """L'ordre que la liste a sans tri : il départage les lignes que la colonne triée ne distingue pas."""
    if qs.query.order_by:
        return list(qs.query.order_by)
    return list(qs.model._meta.ordering) if qs.query.default_ordering else []


def trier(r, request, qs):
    """Trie par la colonne que nomme le paramètre `tri` (« code », ou « -code » pour l'ordre inverse). Rend (le jeu
    d'objets, le tri retenu) ; le tri est '' si le paramètre ne nomme pas une colonne de l'écran qui soit un champ de
    la base. Les valeurs vides — nulles, ou texte laissé vide — viennent en dernier dans les deux sens ; un lien se
    trie dans l'ordre propre au document lié, à défaut par son nom."""
    demande = request.GET.get('tri', '')
    chemin = demande.removeprefix('-')
    champ = champ_de_colonne(r.modele, chemin) if chemin in r.colonnes else None
    if champ is None:
        return qs, ''
    cle = chemin
    if _est_un_lien(champ) and not champ.related_model._meta.ordering:
        cle = '__'.join([chemin, *champs_de_nom(champ.related_model)[:1]])
    termes = [IsNull(F(chemin), True)] if _peut_etre_vide(r.modele, chemin) else []     # faux, puis vrai
    if _texte_vide(champ):
        termes.append(Exact(F(chemin), Value('')))                                      # de même
    termes.append('-' + cle if demande.startswith('-') else cle)
    return qs.order_by(*termes, *_ordre_de_l_ecran(qs), 'pk'), demande


def vue(request):
    """La présentation demandée : « cartes », sinon la grille."""
    return 'cartes' if request.GET.get('vue') == 'cartes' else 'grille'


def requete(request):
    """Les paramètres de la liste qui portent une valeur, sans la page ni l'export : ce que gardent ses liens. La vue
    n'y reste que si c'est celle des cartes : la grille est la présentation par défaut."""
    parametres = onglets.remplis(request.GET)
    for nom in ('page', 'export'):
        parametres.pop(nom, None)
    if 'vue' in parametres:
        if vue(request) == 'cartes':
            parametres['vue'] = 'cartes'
        else:
            del parametres['vue']
    return parametres


def bascule(request):
    """Les adresses de la même liste en grille et en cartes."""
    parametres = requete(request)
    parametres.pop('vue', None)
    en_grille = '?' + parametres.urlencode()
    parametres['vue'] = 'cartes'
    return {'grille': en_grille, 'cartes': '?' + parametres.urlencode()}


def caches(tri, presentation, saisies):
    """Ce que la recherche suivante doit garder sans le montrer : le tri, la vue en cartes et, en cartes, les recherches
    de colonne posées en grille (une carte n'a pas de ligne de saisie)."""
    champs = [('tri', tri)] if tri else []
    if presentation == 'cartes':
        champs.append(('vue', 'cartes'))
        champs += [(PREFIXE + chemin, saisie['valeur']) for chemin, saisie in saisies.items()]
    return champs


def recherches(lignes, saisies, request):
    """Les recherches de colonne en cours, que la vue en cartes montre en puces faute de ligne de saisie : `libelle`,
    `valeur` telle qu'elle se lit (le libellé d'un choix, une date jj/mm/aaaa ; telle que saisie si elle n'est pas
    comprise), `invalide`, et `url` — la même liste sans cette recherche."""
    actives = []
    for c in lignes:
        saisie = saisies.get(c['chemin'])
        if saisie is None:
            continue
        valeur = saisie['valeur']
        if not saisie['invalide'] and c['saisie']['type'] == 'choix':
            valeur = dict(c['saisie']['options'])[valeur]
        elif not saisie['invalide'] and c['saisie']['type'] == 'date':
            valeur = _jour(valeur).strftime('%d/%m/%Y')
        autres = requete(request)
        autres.pop(PREFIXE + c['chemin'], None)
        actives.append({'libelle': c['libelle'], 'valeur': valeur, 'invalide': saisie['invalide'],
                        'url': '?' + autres.urlencode()})
    return actives


def carte(lignes):
    """Le plan d'une carte : la première colonne en titre, le statut en pastille, les autres colonnes en détails."""
    statut = next((c['chemin'] for c in lignes[1:] if c['chemin'].split('__')[-1] == 'statut'), None)
    return {'titre': lignes[0]['chemin'], 'statut': statut,
            'details': [c for c in lignes[1:] if c['chemin'] != statut]}


def _avec_tri(parametres, tri):
    """L'adresse de la liste avec ce tri à la place du sien, première page."""
    autres = parametres.copy()
    if tri:
        autres['tri'] = tri
    else:
        autres.pop('tri', None)
    return '?' + autres.urlencode()


def colonnes(r, request, filtres, tri, saisies):
    """Les colonnes de la grille, dans l'ordre de l'écran : `chemin`, `libelle`, `tri` ('', 'asc' ou 'desc'),
    `url_tri` (l'adresse du clic suivant sur l'en-tête : croissant, décroissant, puis l'ordre de l'écran ; None si
    la colonne ne se trie pas) et `saisie` (None, ou `nom`, `type`, `valeur`, `options`, `invalide`). Un filtre que
    l'écran déclare et qui est aussi une colonne s'y présente sous son propre nom de paramètre."""
    from .crud import libelle_colonne
    declares = {f['nom']: f for f in filtres}
    parametres = requete(request)
    lignes = []
    for chemin in r.colonnes:
        champ, genre = champ_de_colonne(r.modele, chemin), nature(r.modele, chemin)
        sens = 'asc' if tri == chemin else 'desc' if tri == '-' + chemin else ''
        suivant = {'': chemin, 'asc': '-' + chemin, 'desc': ''}[sens]
        saisie = None
        if chemin in declares:
            f = declares[chemin]
            saisie = {'nom': chemin, 'type': 'choix', 'valeur': f['valeur'], 'options': f['options'],
                      'invalide': f['invalide']}
        elif genre:
            saisie = {'nom': PREFIXE + chemin, 'type': 'texte' if genre == 'lien' else genre,
                      'options': options(champ) if genre == 'choix' else [],
                      **saisies.get(chemin, {'valeur': '', 'invalide': False})}
        lignes.append({'chemin': chemin, 'libelle': libelle_colonne(r.modele, chemin), 'tri': sens,
                       'nombre': genre == 'nombre',
                       'url_tri': _avec_tri(parametres, suivant) if champ is not None else None, 'saisie': saisie})
    return lignes


def valeur_d_export(valeur):
    """Une valeur de la liste telle qu'un tableur la lit : « Oui » ou « Non », nombre sans séparateur de milliers et à
    virgule, date jj/mm/aaaa. Un texte qui commencerait comme une formule est précédé d'une apostrophe : le tableur
    l'affiche au lieu de le calculer. Un nombre négatif reste un nombre."""
    if valeur is None or valeur == '':
        return ''
    if isinstance(valeur, bool):
        return 'Oui' if valeur else 'Non'
    if isinstance(valeur, int):
        return str(valeur)
    if isinstance(valeur, float):
        valeur = Decimal(str(valeur))
    if isinstance(valeur, Decimal):
        return format(valeur, 'f').replace('.', ',')
    if isinstance(valeur, datetime):
        return (timezone.localtime(valeur) if timezone.is_aware(valeur) else valeur).strftime('%d/%m/%Y %H:%M')
    if isinstance(valeur, date):
        return valeur.strftime('%d/%m/%Y')
    if isinstance(valeur, time):
        return valeur.strftime('%H:%M')
    texte = str(valeur)
    return "'" + texte if texte.startswith(_FORMULE) else texte


class _Ligne:
    """Le « fichier » que csv.writer remplit : il rend chaque ligne écrite au lieu de la garder."""

    def write(self, ligne):
        return ligne


def exporter(r, qs):
    """Toute la sélection, filtrée et triée, en CSV pour un tableur : séparateur « ; », UTF-8 avec marque d'ordre, les
    colonnes de la liste. Le fichier part par lots, au fil de la lecture.

    Il s'écrit après le retour de la vue, donc hors du cache des paramètres de la requête : chaque lot rouvre le sien,
    sans quoi la devise de tenue serait relue à chaque ligne. Le cache ne reste jamais ouvert d'un envoi à l'autre."""
    from .crud import joindre, libelle_colonne, valeur_cellule
    from .models import parametres_en_cache
    ecrire = csv.writer(_Ligne(), delimiter=';').writerow

    def lots():
        yield '\ufeff' + ecrire([libelle_colonne(r.modele, c) for c in r.colonnes])
        objets = joindre(qs, r.colonnes).iterator(chunk_size=LOT_D_EXPORT)
        while True:
            with parametres_en_cache():
                lot = ''.join(ecrire([valeur_d_export(valeur_cellule(o, c)[1]) for c in r.colonnes])
                              for o in islice(objets, LOT_D_EXPORT))
            if not lot:
                return
            yield lot

    reponse = StreamingHttpResponse(lots(), content_type='text/csv; charset=utf-8')
    reponse['Content-Disposition'] = f'attachment; filename="{r.slug}-{timezone.localdate():%Y%m%d}.csv"'
    return reponse
