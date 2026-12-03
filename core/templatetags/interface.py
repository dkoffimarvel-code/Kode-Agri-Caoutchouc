"""Balises du cadre de l'écran : icônes, onglets, titre et adresse de la page, barre d'état."""
import hashlib
import html
import os
from functools import lru_cache

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html, format_html_join, strip_tags

from core import fiche, icones, onglets

register = template.Library()


@register.filter
def icone_groupe(groupe):
    """Le nom de l'icône d'un groupe du menu."""
    return icones.GROUPES.get(groupe, icones.DEFAUT)


@lru_cache(maxsize=32)
def _empreinte(chemin, _modifie, _taille):
    """Les dix premiers chiffres de l'empreinte du fichier ; relue seulement quand sa date ou sa taille change."""
    with open(chemin, 'rb') as fichier:
        return hashlib.sha1(fichier.read()).hexdigest()[:10]


@register.simple_tag
def statique(nom):
    """L'adresse d'un fichier statique, suivie de l'empreinte de son contenu (« /static/kode.css?v=… »). Un navigateur
    garde une feuille en cache sous son adresse ; celle-ci change dès que le fichier change : après une mise à jour,
    la page ne s'habille pas de l'ancienne feuille. Fichier introuvable ici (servi d'ailleurs) : l'adresse seule."""
    adresse, chemin = static(nom), finders.find(nom)
    if not chemin:
        return adresse
    etat = os.stat(chemin)
    return f'{adresse}?v={_empreinte(chemin, etat.st_mtime_ns, etat.st_size)}'


TITRE_DE_PAGE = 'kode_titre_page'      # le titre rendu dans <title>, que la barre d'onglets reprend plus bas


class TitreDePage(template.Node):
    def __init__(self, contenu):
        self.nodelist = contenu

    def render(self, context):
        rendu = self.nodelist.render(context)
        context.render_context[TITRE_DE_PAGE] = html.unescape(strip_tags(rendu))
        return rendu


@register.tag
def titre_page(parser, token):
    """{% titre_page %}…{% endtitre_page %} : rend son contenu et le retient comme titre de la page en cours."""
    contenu = parser.parse(('endtitre_page',))
    parser.delete_first_token()
    return TitreDePage(contenu)


@register.simple_tag(takes_context=True)
def titre_retenu(context):
    """Le titre de la page en cours, tel que `{% titre_page %}` l'a retenu."""
    return context.render_context.get(TITRE_DE_PAGE, '')


@register.simple_tag(takes_context=True)
def adresse_page(context):
    """L'adresse où retrouver la page en cours (voir `onglets.adresse_de_la_page`)."""
    request = context.get('request')
    return onglets.adresse_de_la_page(request) if request is not None else ''


@register.inclusion_tag('_onglets.html', takes_context=True, name='onglets')
def barre_d_onglets(context):
    """La barre des écrans ouverts. La rendre note l'écran de la page en cours parmi les onglets."""
    request = context.get('request')
    if request is None or not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {'visible': False}
    ouverts, courant = onglets.suivre(request, context.render_context.get(TITRE_DE_PAGE, ''))
    trouve = getattr(request, 'resolver_match', None)
    return {'visible': True, 'onglets': ouverts, 'courant': courant or '', 'suivant': request.get_full_path(),
            'a_l_accueil': bool(trouve) and trouve.url_name == 'accueil', 'csrf_token': context.get('csrf_token')}


@register.simple_tag(takes_context=True)
def url_liste(context, r):
    """L'adresse de la liste de l'écran `r`, avec la recherche que l'utilisateur y a laissée."""
    return onglets.url_liste(context['request'], r)


@register.simple_tag
def barre_etat(objet):
    """La barre d'état d'une fiche : les statuts du document en étapes, l'étape courante marquée. Rien pour un document
    sans statut à choix."""
    etapes = fiche.etapes(objet)
    if not etapes:
        return ''
    attributs = {(False, False): '', (False, True): '',
                 (True, False): format_html(' class="courant" aria-current="step"'),
                 (True, True): format_html(' class="courant ko" aria-current="step"')}
    return format_html('<ol class="etats" aria-label="Statut">{}</ol>', format_html_join(
        '', '<li{}>{}</li>', ((attributs[courant, ton == 'ko'], libelle) for _code, libelle, courant, ton in etapes)))
