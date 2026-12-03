"""La fiche d'un document, à la manière d'Axelor : sa barre d'état, les panneaux de sa saisie.

La barre montre où en est le document : les statuts que son modèle déclare, dans l'ordre de leur déclaration, le statut
courant en évidence. Un statut d'échec (refusé, annulé, rejeté…) n'est pas une étape du parcours : il n'apparaît que
lorsque le document s'y trouve.

La saisie reprend les panneaux de la fiche : on saisit un champ là où on le lira.
"""
from django.core.exceptions import FieldDoesNotExist


def etapes(objet):
    """Les statuts à montrer pour ce document : (code, libellé, courant, ton). Rien si son modèle n'a pas de champ
    « statut » à choix. Un statut que les choix ne connaissent pas s'ajoute en dernier, tel quel."""
    from .templatetags.kode import _ton
    try:
        champ = objet._meta.get_field('statut')
    except FieldDoesNotExist:
        return []
    if not champ.choices:
        return []
    courant = objet.statut
    suite = [(code, str(libelle), code == courant, _ton(code)) for code, libelle in champ.flatchoices]
    suite = [etape for etape in suite if etape[2] or etape[3] != 'ko']
    if courant not in (None, '') and not any(etape[2] for etape in suite):
        suite.append((courant, str(courant), True, _ton(courant)))
    return suite


def etats(objet):
    """La barre d'état en clair : (libellé, courant) pour chaque statut montré."""
    return [(libelle, courant) for _code, libelle, courant, _ton in etapes(objet)]


def panneaux_de_saisie(r, form):
    """Les panneaux de l'écran de saisie : [(titre, [champs])], dans l'ordre des sections de la fiche.

    Un champ se saisit dans la section de la fiche qui le nomme. Celui qu'aucune ne nomme — la fiche le montre sous
    une autre forme — suit le champ saisi juste avant lui ; les tout premiers suivent celui qui vient après eux. Dans
    un panneau, les champs gardent l'ordre du formulaire. Une section sans rien à saisir n'a pas de panneau ; si aucune
    ne nomme un champ du formulaire, tout se saisit dans un seul panneau, sans titre.
    """
    sections = list(r.sections or [])
    rang = {}
    for i, (_titre, chemins) in enumerate(sections):
        for chemin in chemins:
            rang.setdefault(chemin, i)
    places, voisin = [], None
    for champ in form:
        voisin = rang.get(champ.name, voisin)
        places.append((voisin, champ))
    premier = next((i for i, _champ in places if i is not None), None)
    if premier is None:
        return [('', [champ for _i, champ in places])] if places else []
    panneaux = {}
    for i, champ in places:
        panneaux.setdefault(premier if i is None else i, []).append(champ)
    return [(sections[i][0], panneaux[i]) for i in sorted(panneaux)]
