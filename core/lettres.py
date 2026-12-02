"""Nombres et montants en toutes lettres, selon l'orthographe traditionnelle : « Arrêtée la présente facture à la somme
de un million quatre cent seize mille francs CFA ».

Règles appliquées : « et » devant un et onze (vingt et un, soixante et onze, mais quatre-vingt-un) ; vingt et cent
prennent un s quand ils sont multipliés et terminent le nombre ou précèdent million ou milliard (quatre-vingts,
deux cents millions), pas devant mille (quatre-vingt mille) ; mille est invariable ; million et milliard s'accordent et
appellent « de » devant l'unité monétaire quand ils terminent le montant (deux millions de francs CFA).
"""
from decimal import Decimal

UNITES = ['zéro', 'un', 'deux', 'trois', 'quatre', 'cinq', 'six', 'sept', 'huit', 'neuf', 'dix', 'onze', 'douze', 'treize',
          'quatorze', 'quinze', 'seize']
DIZAINES = {2: 'vingt', 3: 'trente', 4: 'quarante', 5: 'cinquante', 6: 'soixante', 8: 'quatre-vingt'}


def _moins_de_cent(n, final):
    if n < 17:
        return UNITES[n]
    if n < 20:
        return 'dix-' + UNITES[n - 10]
    d, u = divmod(n, 10)
    if d in (7, 9):                                   # soixante-dix à quatre-vingt-dix-neuf : base vingtésimale
        if n == 71:
            return 'soixante et onze'
        return ('soixante' if d == 7 else 'quatre-vingt') + '-' + _moins_de_cent(10 + u, False)
    mot = DIZAINES[d]
    if u == 0:
        return mot + ('s' if d == 8 and final else '')
    if u == 1 and d != 8:
        return mot + ' et un'
    return mot + '-' + UNITES[u]


def _moins_de_mille(n, final):
    centaines, reste = divmod(n, 100)
    mots = []
    if centaines:
        mots.append('cent' if centaines == 1 else UNITES[centaines] + ' cent' + ('s' if reste == 0 and final else ''))
    if reste:
        mots.append(_moins_de_cent(reste, final))
    return ' '.join(mots)


def nombre_en_lettres(n):
    """Un entier positif en toutes lettres."""
    n = abs(int(n))
    if n == 0:
        return 'zéro'
    parties = []
    for valeur, singulier, pluriel in ((10 ** 9, 'milliard', 'milliards'), (10 ** 6, 'million', 'millions')):
        q, n = divmod(n, valeur)
        if q:
            nombre = nombre_en_lettres(q) if q >= 1000 else _moins_de_mille(q, True)
            parties.append(f'{nombre} {singulier if q == 1 else pluriel}')
    q, n = divmod(n, 1000)
    if q:
        parties.append('mille' if q == 1 else _moins_de_mille(q, False) + ' mille')
    if n:
        parties.append(_moins_de_mille(n, True))
    return ' '.join(parties)


def en_lettres(montant, devise=None):
    """Un montant en toutes lettres avec son unité monétaire, et sa sous-unité s'il y en a. La devise (la devise de tenue
    par défaut, sinon un code ou un Devise) fournit ses noms et ses décimales : le montant y est arrondi, et une devise
    sans décimales n'écrit jamais de sous-unité."""
    from .models import Devise, arrondi, devise_societe
    if devise is None:
        d = devise_societe()
    elif isinstance(devise, Devise):
        d = devise
    else:
        d = Devise.objects.filter(code=devise).first() or Devise(code=devise, libelle=devise, symbole=devise, decimales=2,
                                                                    unite=devise, unites=devise)
    montant = abs(arrondi(montant, d))
    entier = int(montant)
    sous = int((montant - entier) * 10 ** d.decimales)
    unite = d.unite if entier <= 1 else d.unites
    if entier >= 10 ** 6 and entier % 10 ** 6 == 0:          # deux millions de francs CFA, un million d'euros
        texte = nombre_en_lettres(entier) + (f" d'{unite}" if d.apres_million == "d'" else f' de {unite}')
    else:
        texte = f'{nombre_en_lettres(entier)} {unite}'
    if sous:
        texte += f' et {nombre_en_lettres(sous)} ' + ((d.sous_unite or 'centime') if sous == 1 else (d.sous_unites or 'centimes'))
    return texte
