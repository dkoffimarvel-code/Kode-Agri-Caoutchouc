"""Les écrans ouverts, en onglets, à la manière d'Axelor.

Un onglet par écran : une ressource du cadre — sa liste, sa fiche et sa saisie le partagent — ou une page nommée.
L'onglet retient la dernière adresse vue dans l'écran et la dernière recherche de sa liste : y revenir reprend le
travail où il en était.

L'état tient dans un témoin signé, lié à l'utilisateur : ni session, ni table, ni requête SQL. Il est mis à jour quand
le cadre de l'écran se rend (balise `{% onglets %}`) et écrit par l'intergiciel `core.middleware.Onglets` : une page
sans cadre — impression, borne, connexion, export — n'ouvre donc pas d'onglet. Un témoin altéré, d'un autre utilisateur
ou d'une autre forme est ignoré : on repart sans onglet.
"""
from django.conf import settings
from django.core import signing
from django.http import QueryDict
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

TEMOIN = 'kode_onglets'
SEL = 'kode.onglets'
MAX_ONGLETS = 10         # le onzième ferme le moins récemment utilisé
MAX_OCTETS = 3500        # un navigateur accepte 4 096 octets par témoin, nom et attributs compris
MAX_ADRESSE = 200        # au-delà, une adresse se réduit à son chemin
MAX_TITRE = 60

CHAMPS = ('cle', 'titre', 'url', 'liste', 'rang')       # un onglet, dans l'ordre où le témoin l'écrit
DE_L_ECRAN = ('liste', 'creer', 'detail', 'modifier', 'ligne_modifier')    # elles partagent l'onglet de leur écran


def adresse_locale(adresse):
    """Vrai pour un chemin de cet ERP ; faux pour ce qui mènerait ailleurs (« //hôte », « /\\hôte », « https:… »)."""
    return adresse.startswith('/') and url_has_allowed_host_and_scheme(adresse, allowed_hosts=None)


def _valide(o):
    return (all(isinstance(o[champ], str) for champ in CHAMPS[:4]) and type(o['rang']) is int and bool(o['cle'])
            and len(o['titre']) <= MAX_TITRE and len(o['url']) <= MAX_ADRESSE and len(o['liste']) <= MAX_ADRESSE
            and adresse_locale(o['url']))


def _relire(valeur, utilisateur):
    """Les onglets que porte un témoin ; aucun s'il n'est pas, trait pour trait, celui que `poser` a écrit pour lui."""
    try:
        etat = signing.loads(valeur, salt=SEL) if valeur else None
    except signing.BadSignature:
        return []
    if type(etat) is not dict or etat.get('u') != utilisateur or type(etat.get('o')) is not list:
        return []
    if len(etat['o']) > MAX_ONGLETS or any(type(e) is not list or len(e) != len(CHAMPS) for e in etat['o']):
        return []
    ouverts = [dict(zip(CHAMPS, entree)) for entree in etat['o']]
    if not all(_valide(o) for o in ouverts) or len({o['cle'] for o in ouverts}) != len(ouverts):
        return []
    return ouverts


def lire(request):
    """Les onglets ouverts de l'utilisateur, dans l'ordre d'ouverture : `cle`, `titre`, `url`, `liste`, `rang`."""
    connus = getattr(request, '_onglets', None)
    if connus is None:
        connus = request._onglets = _relire(request.COOKIES.get(TEMOIN, ''), request.user.pk)
    return [dict(o) for o in connus]


def _renumerotes(ouverts):
    """Les mêmes onglets, leurs rangs d'utilisation ramenés de 1 à n (le plus grand : le dernier utilisé)."""
    rangs = {o['cle']: rang for rang, o in enumerate(sorted(ouverts, key=lambda o: o['rang']), 1)}
    return [{**o, 'rang': rangs[o['cle']]} for o in ouverts]


def _sans_le_plus_ancien(ouverts):
    ancien = min(ouverts, key=lambda o: o['rang'])
    return [o for o in ouverts if o is not ancien]


def retenir(request, ouverts):
    """Le nouvel état des onglets : l'intergiciel l'écrit dans le témoin à la fin de la requête."""
    request._onglets = _renumerotes(ouverts)
    request._onglets_a_ecrire = True


def poser(reponse, request):
    """Écrit le témoin si la requête a changé les onglets. S'il dépasse sa taille, les moins récents sont fermés.
    Sans utilisateur connecté — déconnexion, session finie —, le témoin est retiré : signé mais lisible sans la clé,
    il porte des titres et des recherches qui n'ont pas à rester sur un poste partagé."""
    if TEMOIN in request.COOKIES and not request.user.is_authenticated:
        reponse.delete_cookie(TEMOIN, samesite='Lax')
        return
    if not getattr(request, '_onglets_a_ecrire', False):
        return
    ouverts = request._onglets
    while ouverts:
        valeur = signing.dumps({'u': request.user.pk, 'o': [[o[champ] for champ in CHAMPS] for o in ouverts]},
                               salt=SEL, compress=True)
        if len(valeur) <= MAX_OCTETS:
            break
        ouverts = _renumerotes(_sans_le_plus_ancien(ouverts))
    if not ouverts:
        reponse.delete_cookie(TEMOIN, samesite='Lax')
        return
    reponse.set_cookie(TEMOIN, valeur, httponly=True, samesite='Lax', secure=settings.SESSION_COOKIE_SECURE,
                       max_age=None if settings.SESSION_EXPIRE_AT_BROWSER_CLOSE else settings.SESSION_COOKIE_AGE)


def _ecran(request, titre_page):
    """(clé, titre) de l'onglet de la page en cours ; (None, '') pour l'accueil et les pages sans nom."""
    from .crud import PAGES, REGISTRE
    trouve = getattr(request, 'resolver_match', None)
    nom = trouve.url_name if trouve else None
    if not nom or nom == 'accueil':
        return None, ''
    if nom in DE_L_ECRAN:
        r = REGISTRE.get(trouve.kwargs.get('slug'))
        return (f'e:{r.slug}', r.nom[:MAX_TITRE]) if r else (None, '')
    du_menu = next((titre for _groupe, titre, nom_url, _roles in PAGES if nom_url == nom), '')
    return f'p:{nom}', (du_menu or ' '.join(titre_page.split()) or nom)[:MAX_TITRE]


def remplis(parametres):
    """Les paramètres qui portent une valeur : un formulaire de recherche envoie tous ses champs, même vides."""
    garde = QueryDict(mutable=True)
    for nom, valeurs in parametres.lists():
        if any(valeur.strip() for valeur in valeurs):
            garde.setlist(nom, [valeur for valeur in valeurs if valeur.strip()])
    return garde


def adresse_de_la_page(request):
    """L'adresse où retrouver la page en cours. Pour une liste : ses seuls paramètres remplis — la grille les envoie
    tous — et sans l'export, qui n'est pas une page où revenir."""
    adresse = request.get_full_path()
    trouve = getattr(request, 'resolver_match', None)
    if trouve is not None and trouve.url_name == 'liste':
        parametres = remplis(request.GET)
        parametres.pop('export', None)
        recherche = parametres.urlencode()
        adresse = adresse.partition('?')[0] + (f'?{recherche}' if recherche else '')
    return adresse


def suivre(request, titre_page=''):
    """Note l'écran de la page en cours parmi les onglets ; rend (les onglets, la clé de l'onglet courant ou None)."""
    ouverts = lire(request)
    cle, titre = _ecran(request, titre_page)
    if cle is None:
        return ouverts, None
    adresse = adresse_de_la_page(request)
    chemin, _, recherche = adresse.partition('?')
    if len(adresse) > MAX_ADRESSE:
        adresse, recherche = chemin, ''
    ancien = next((o for o in ouverts if o['cle'] == cle), None)
    if request.resolver_match.url_name != 'liste':             # la fiche et la saisie gardent la recherche de la liste
        recherche = ancien['liste'] if ancien else ''
    courant = {'cle': cle, 'titre': titre, 'url': adresse, 'liste': recherche,
               'rang': max((o['rang'] for o in ouverts), default=0) + 1}
    if not _valide(courant):                 # ce que `lire` refuserait n'est pas écrit : la page n'ouvre pas d'onglet
        return ouverts, None
    suivis = [courant if o is ancien else o for o in ouverts] if ancien else ouverts + [courant]
    while len(suivis) > MAX_ONGLETS:
        suivis = _sans_le_plus_ancien(suivis)
    suivis = _renumerotes(suivis)
    if suivis != ouverts:
        retenir(request, suivis)
    return suivis, cle


def fermer(ouverts, courant, cle='', autres='', tous=False):
    """Ferme un onglet (`cle`), tous sauf un (`autres`) ou tous. Rend (les onglets restants, l'adresse où aller) ;
    l'adresse est None quand l'écran sous les yeux reste ouvert : on y reste."""
    if tous:
        return [], reverse('accueil')
    if autres:
        garde = [o for o in ouverts if o['cle'] == autres]
        if not garde:
            return ouverts, None
        return garde, None if autres == courant else garde[0]['url']
    restants = [o for o in ouverts if o['cle'] != cle]
    if cle != courant or len(restants) == len(ouverts):
        return restants, None
    return restants, max(restants, key=lambda o: o['rang'])['url'] if restants else reverse('accueil')


def url_liste(request, r):
    """L'adresse de la liste d'un écran telle que l'utilisateur l'a laissée : sa recherche, ses filtres, sa page."""
    recherche = next((o['liste'] for o in lire(request) if o['cle'] == f'e:{r.slug}'), '')
    return r.url() + (f'?{recherche}' if recherche else '')
