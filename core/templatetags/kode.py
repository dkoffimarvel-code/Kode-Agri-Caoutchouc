import re
from decimal import Decimal

from django import template
from django.db import models
from django.utils.html import conditional_escape, format_html, strip_tags
from django.utils.safestring import SafeData, mark_safe

from core.crud import formater, nombre, ressource_de, valeur_cellule

register = template.Library()

TONS = {
    'ok': {'VALIDE', 'APPROUVE', 'APPROUVEE', 'PAYE', 'PAYEE', 'EXECUTE', 'LIBERE', 'CONFORME', 'SAISI', 'CLOTURE',
           'SOLDE', 'SOLDEE', 'FACTUREE', 'EMBARQUE', 'FACTURE', 'EXPEDIE', 'REPARTIE', 'CLOS', 'EN_SERVICE',
           'COMPTABILISEE', 'REMBOURSEE', 'ACTIF', 'RAPPROCHE', 'VERSE', 'REALISE', 'RECRUTEE', 'POURVUE', 'ACCEPTEE'},
    'attente': {'SOUMIS', 'SOUMISE', 'CONTROLE', 'DEMANDE', 'ATTENTE', 'EN_PAIEMENT', 'A_CLOTURER', 'A_FACTURER',
                'LANCE', 'RECEPTIONNE', 'VALIDEE', 'DOTEE', 'EN_CONTROLE', 'A_RECEVOIR', 'EN_COURS', 'AFFECTE', 'EMPOTAGE', 'EMPOTE', 'TERRE_PLEIN', 'PORT', 'VIDE',
                'VALIDE_CODIR', 'CLES', 'OUVERT', 'PREVUE', 'VALIDATION_RH', 'RECU', 'DECOMPTE', 'CALCULE', 'A_REALISER',
                'PLANIFIEE', 'VALIDATION_DG', 'A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE', 'TERMINE', 'NOUVELLE'},
    'ko': {'REFUSE', 'REFUSEE', 'BLOQUE', 'ANNULE', 'ANNULEE', 'ANOMALIE', 'REJETE', 'REJETEE'},
}


def _ton(code):
    return next((t for t, codes in TONS.items() if code in codes), 'neutre')


def _rendre(context, obj, chemin, v, brute, lien=False):
    nom = chemin.split('__')[-1]
    user = context['request'].user
    if nom in ('statut', 'liberation') and v:
        return format_html('<span class="badge {}">{}</span>', _ton(brute), v)
    if nom.endswith('eudr') and isinstance(v, bool):
        return format_html('<span class="badge {}">{}</span>', 'ok' if v else 'ko', 'EUDR' if v else 'NON EUDR')
    if isinstance(v, bool) and nom in ('quarantaine',) and v:
        return format_html('<span class="badge ko">Quarantaine</span>')
    if nom == 'taux_change' and brute not in (None, ''):
        return taux(brute)
    if isinstance(v, models.Model):
        r = ressource_de(v, user)
        return format_html('<a href="{}">{}</a>', r.url(v), v) if r else str(v)
    texte = formater(v)
    if lien:
        r = ressource_de(obj, user)
        if r:
            return format_html('<a href="{}">{}</a>', r.url(obj), texte)
    return texte


@register.simple_tag(takes_context=True)
def valeur(context, obj, chemin, lien=False):
    """Affiche une valeur : badge pour les statuts et l'EUDR, lien vers la fiche pour les objets liés."""
    brute, v = valeur_cellule(obj, chemin)
    return _rendre(context, obj, chemin, v, brute, lien)


def est_un_code(texte):
    """Un numéro de document, une référence : un seul mot, à trait d'union."""
    return '-' in texte and not any(c.isspace() for c in texte)


LONG_LIBELLE = 20          # en caractères : au-delà, le libellé d'un renvoi ne tient plus dans une colonne serrée
MOT_A_TRAIT_D_UNION = re.compile(r'(?<![\w-])[^\W_]+(?:-[^\W_]+)+(?![\w-])')


def garder_les_numeros(rendu):
    """Dans le texte d'une cellule, un numéro accompagné reste d'un seul tenant : « CDA-2026-0006 / RCP-2026-0008 »,
    « Prestation pour l'OT-2026-0011 ». Un numéro porte un chiffre, ou s'écrit sans minuscule (« PREST-GARAGE ») ;
    un mot composé (« Mercedes-Benz ») se coupe comme avant. Le texte est échappé ici : seules les balises déjà
    rendues (un lien, un badge) sont laissées telles quelles."""
    def envelopper(trouve):
        mot = trouve.group(0)
        if any(c.isdigit() for c in mot) or not any(c.islower() for c in mot):
            return f'<span class="code">{mot}</span>'
        return mot
    morceaux = re.split(r'(<[^>]*>)', conditional_escape(rendu))
    return mark_safe(''.join(m if m.startswith('<') else MOT_A_TRAIT_D_UNION.sub(envelopper, m) for m in morceaux))


@register.simple_tag(takes_context=True)
def cellule(context, obj, chemin, lien=False):
    """La cellule d'un tableau, valeur calculée une seule fois : nombre aligné à droite, badge, lien vers la fiche.

    Un code — numéro de document, référence : un mot à trait d'union, sans espace — porte la classe « code », qui lui
    interdit de se couper au trait d'union dans une colonne serrée. Un renvoi vers une autre fiche, désigné par un long
    libellé (« FRN-0002 — CFAO Équipement »), porte la classe « renvoi », qui lui garde la place de ce libellé. Dans
    tout autre texte — ni badge, ni renvoi — un numéro accompagné est enveloppé (`garder_les_numeros`).
    """
    brute, v = valeur_cellule(obj, chemin)
    rendu = _rendre(context, obj, chemin, v, brute, lien)
    if isinstance(brute, (Decimal, int, float)) and not isinstance(brute, bool):
        classe = 'num'
    else:
        # seul un balisage rendu ici (lien, badge) a des balises à retirer ; le texte d'un document se lit tel quel :
        # s'il en imite trop, Django refuserait de les retirer et la page entière répondrait 400
        texte = strip_tags(rendu) if isinstance(rendu, SafeData) else str(rendu)
        badge = str(rendu).startswith('<span class="badge')
        if est_un_code(texte) and not badge:
            classe = 'code'
        else:
            classe = 'renvoi' if isinstance(brute, models.Model) and len(texte) >= LONG_LIBELLE else ''
            if not (badge or isinstance(brute, models.Model)):
                rendu = garder_les_numeros(rendu)
    return format_html('<td class="{}">{}</td>', classe, rendu)


@register.filter
def num(v):
    return '—' if v in (None, '') else nombre(v)


@register.filter
def qte(v):
    """Quantités, kilomètres, heures : milliers séparés, sans zéros inutiles — 90 210 ; 1 402,5."""
    from decimal import Decimal
    return '—' if v in (None, '') else f'{Decimal(v).normalize():,f}'.replace(',', ' ').replace('.', ',')


@register.filter
def jours(v):
    """Jours ou heures sans zéros inutiles : 22,2 — 12 — 9,83."""
    from decimal import Decimal
    return '—' if v in (None, '') else f'{Decimal(v).normalize():f}'.replace('.', ',')


@register.filter
def est_nombre(obj_chemin):
    return False


@register.simple_tag(takes_context=True)
def lien(context, obj):
    if obj is None:
        return '—'
    r = ressource_de(obj, context['request'].user)
    rendu = format_html('<a href="{}">{}</a>', r.url(obj), obj) if r else str(obj)
    # une fiche désignée par son seul code — « U01A-261202-000016-S02 » — ne se coupe pas au trait d'union
    return format_html('<span class="code">{}</span>', rendu) if est_un_code(str(obj)) else rendu


@register.simple_tag
def badge_eudr(v):
    return format_html('<span class="badge {}">{}</span>', 'ok' if v else 'ko', 'EUDR' if v else 'NON EUDR')


@register.filter
def cle(d, k):
    return d.get(k)


@register.filter
def appeler(fn, arg):
    return fn(arg)


@register.filter
def par(a, b):
    return a / b if b else None


@register.simple_tag
def ecart(valeur, reference, arrondir=False):
    """Écart signé entre deux nombres (« — » si l'un manque ou s'il est nul), arrondi à la devise de tenue sur demande."""
    if valeur is None or reference is None or valeur == reference:
        return '—'
    difference = valeur - reference
    return ('+' if difference > 0 else '') + (montant(difference) if arrondir else nombre(difference))


@register.filter(name='id')
def identifiant(v):
    """Identifiant ou année tels quels : sans le séparateur de milliers appliqué aux nombres."""
    return '' if v is None else str(v)


@register.filter
def montant(v, devise=None):
    """Montant arrondi aux décimales de sa devise, la devise de tenue par défaut : 1 234 568 en XOF, 1 234,50 en EUR."""
    from core.models import arrondi
    return '—' if v in (None, '') else nombre(arrondi(v, devise or None))


@register.filter
def taux(v):
    """Cours de change sans zéros inutiles, virgule décimale : 655,957 ; 0,00152449."""
    return '—' if v in (None, '') else f'{Decimal(v).normalize():f}'.replace('.', ',')


@register.filter
def en_lettres(montant, devise=None):
    """Montant en toutes lettres, dans la devise de tenue par défaut : « un million quatre cent seize mille francs CFA »."""
    from core.lettres import en_lettres as lettres
    return lettres(montant or 0, devise or None)


@register.simple_tag
def qr_svg(contenu, echelle=3):
    """QR code en SVG incorporé (lien de vérification de la facture normalisée)."""
    if not contenu:
        return ''
    import segno
    from django.utils.safestring import mark_safe
    return mark_safe(segno.make(contenu, error='m').svg_inline(scale=echelle, border=2))


@register.filter
def nature_fne(doc):
    return doc._meta.verbose_name
