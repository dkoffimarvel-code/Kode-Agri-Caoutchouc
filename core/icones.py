"""Icônes de l'interface : un sous-ensemble de Bootstrap Icons (licence MIT), converti en masques CSS.

`python3 manage.py icones <dossier des dessins>` engendre `core/static/icones.css` : chaque icône devient une classe
`ic-<nom>` dont le dessin est incorporé à la feuille. Une page ne contient donc aucune balise `<svg>` et ne demande
rien au réseau. Un gabarit écrit `<i class="ic ic-<nom>" aria-hidden="true"></i>` ; l'icône prend la couleur du texte.
"""
import re
from pathlib import Path
from urllib.parse import quote

# nom employé dans l'ERP -> nom du dessin dans Bootstrap Icons
ICONES = {
    # le cadre
    'menu': 'list', 'maison': 'house', 'etoile': 'star', 'compte': 'person-circle', 'chevron-bas': 'chevron-down',
    'chevron-droite': 'chevron-right', 'croix': 'x-lg', 'sortie': 'box-arrow-right',
    # les barres d'outils
    'plus': 'plus-lg', 'actualiser': 'arrow-clockwise', 'loupe': 'search', 'filtre': 'funnel', 'exporter': 'download',
    'grille': 'table', 'cartes': 'grid-3x3-gap', 'precedent': 'chevron-left', 'suivant': 'chevron-right',
    'retour': 'arrow-left', 'crayon': 'pencil', 'corbeille': 'trash', 'monter': 'arrow-up', 'descendre': 'arrow-down',
    'trombone': 'paperclip', 'historique': 'clock-history', 'valider': 'check-lg', 'imprimer': 'printer',
    # les groupes du menu
    'planteurs': 'people', 'achats': 'cart3', 'immobilisations': 'building', 'production': 'gear-wide-connected',
    'qualite': 'patch-check', 'maintenance': 'tools', 'parc': 'truck', 'logistique': 'box-seam', 'frais': 'receipt',
    'rh': 'person-badge', 'paie': 'cash-coin', 'carriere': 'mortarboard', 'comptabilite': 'calculator',
    'gestion': 'graph-up', 'stock': 'boxes', 'parametrage': 'sliders',
}
GROUPES = {
    'Planteurs et coopératives': 'planteurs', 'Achats et stock': 'achats', 'Immobilisations': 'immobilisations',
    'Production': 'production', 'Qualité': 'qualite', 'Maintenance': 'maintenance', 'Parc automobile': 'parc',
    'Logistique et vente': 'logistique', 'Notes de frais': 'frais', 'Ressources humaines': 'rh',
    'Paie et missions': 'paie', 'Recrutement et carrière': 'carriere', 'Comptabilité et trésorerie': 'comptabilite',
    'Contrôle de gestion': 'gestion', 'Stock et comptabilité': 'stock', 'Paramétrage': 'parametrage',
}
DEFAUT = 'chevron-droite'        # l'icône d'un groupe que cette table ne connaît pas

ENTETE = ('/* Engendré par « python3 manage.py icones DOSSIER » depuis Bootstrap Icons (licence MIT : '
          'icones-LICENCE.txt). Ne pas modifier à la main. */\n'
          '.ic{display:inline-block;width:1em;height:1em;flex:none;vertical-align:-.125em;background:currentColor;'
          '-webkit-mask:var(--i) center/contain no-repeat;mask:var(--i) center/contain no-repeat}\n')

# Un dessin n'est accepté que s'il se réduit à des tracés : une racine <svg> de 16 sur 16 et des <path> aux seuls
# attributs de forme. Ni script, ni image, ni renvoi, ni style, ni gestionnaire d'événement.
_TRACE = r'<path((?: (?:d|fill-rule|clip-rule)="[^"<>]*")+)\s*/>'
_DESSIN = re.compile(r'<svg xmlns="http://www\.w3\.org/2000/svg"((?: [a-zA-Z-]+="[^"<>]*")*)>\s*'
                     r'((?:' + _TRACE + r'\s*)+)</svg>\s*')
_ATTRIBUTS_DE_RACINE = {'width', 'height', 'fill', 'class', 'viewBox'}


def dessin(texte):
    """Le dessin réduit à ses tracés, guillemets simples, prêt à incorporer ; ValueError s'il contient autre chose."""
    forme = _DESSIN.fullmatch(texte)
    if not forme:
        raise ValueError('le dessin n\'est pas un simple tracé')
    attributs = dict(re.findall(r' ([a-zA-Z-]+)="([^"<>]*)"', forme.group(1)))
    if set(attributs) - _ATTRIBUTS_DE_RACINE or attributs.get('viewBox') != '0 0 16 16':
        raise ValueError('le dessin n\'a pas la racine attendue (16 sur 16, sans autre attribut)')
    traces = ''.join(f'<path{attributs_du_trace}/>' for attributs_du_trace in re.findall(_TRACE, forme.group(2)))
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">{traces}</svg>'.replace('"', "'")


def feuille(dossier):
    """La feuille CSS des icônes de `ICONES`, lues dans le dossier des dessins ; ValueError si l'une manque ou
    déroge."""
    regles = []
    for nom, source in sorted(ICONES.items()):
        fichier = Path(dossier) / f'{source}.svg'
        try:
            incorpore = dessin(fichier.read_text(encoding='utf-8'))
        except OSError:
            raise ValueError(f'dessin introuvable : {fichier.name}') from None
        except ValueError as e:
            raise ValueError(f'{fichier.name} : {e}') from None
        regles.append(f'.ic-{nom}{{--i:url("data:image/svg+xml,{quote(incorpore, safe=" =:/\'.,-")}")}}\n')
    return ENTETE + ''.join(regles)
