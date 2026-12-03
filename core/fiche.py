"""La fiche d'un document, à la manière d'Axelor : sa barre d'état.

La barre montre où en est le document : les statuts que son modèle déclare, dans l'ordre de leur déclaration, le statut
courant en évidence. Un statut d'échec (refusé, annulé, rejeté…) n'est pas une étape du parcours : il n'apparaît que
lorsque le document s'y trouve.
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
