"""Inventaire permanent ou intermittent par famille de stock (M2-2) : valeur de référence, état de régularisation à une
date, régularisation périodique des familles en intermittent et changement de mode.

La valeur de référence d'une famille est la somme de ses mouvements de stock : le compte de stock doit la porter. En
permanent, il la suit à chaque opération (un écart est une anomalie à analyser) ; en intermittent, il ne bouge qu'à la
régularisation, qui passe l'écart contre le compte de variation de la famille.
"""
from django.db import transaction
from django.db.models import F, Max, Q, Sum
from django.utils import timezone

from core.crud import nombre

from core.models import (FAMILLES_STOCK, MODES_INVENTAIRE, ZERO, CategorieArticle, CentreCout, ErreurMetier, LigneEcriture,
                         MouvementStock, Parametre, comptabiliser, journaliser, mode_inventaire, param_texte, regle,
                         verifier_periode)

CATEGORIES_PF = ('PF', 'ENCOURS', 'DECLASSE')
REGLES_FAMILLES = {'FDT': 'CONSO_FDT', 'PF': 'ENTREE_PF'}       # règle permanente qui porte stock et variation
PREFIXE = 'REG-STK-'


def piece_regularisation(d):
    return f'{PREFIXE}{d:%Y-%m}'


def _mouvements(famille, compte_stock=None):
    """Mouvements de stock de la famille ; achats stockés : ceux des catégories dont c'est le compte de stock (tous les
    comptes si aucun n'est indiqué)."""
    if famille == 'FDT':
        return MouvementStock.objects.filter(article__categorie='MP')
    if famille == 'PF':
        return MouvementStock.objects.filter(article__categorie__in=CATEGORIES_PF)
    qs = MouvementStock.objects.filter(article__famille__isnull=False, article__type_achat='STOCKABLE')
    return qs.filter(article__famille__compte_stock=compte_stock) if compte_stock is not None else qs


def valeur_reference(famille, d, compte_stock=None):
    """Valeur que le compte de stock de la famille doit porter à la date d : la somme de ses mouvements de stock.

    Produits finis : les colis d'OF de production seulement (un colis d'essai n'entre jamais au stock comptable), et un
    colis n'y entre qu'à la clôture de son OF — ses mouvements de production (pièce = numéro de l'OF) restent en en-cours
    jusque-là.
    """
    if famille == 'ACHATS' and compte_stock is None:
        return ZERO
    qs = _mouvements(famille, compte_stock).filter(date__lte=d)
    if famille == 'PF':
        qs = qs.filter(colis__of__type='PRODUCTION').exclude(
            Q(reference=F('colis__of__numero'))
            & (Q(colis__of__date_cloture__isnull=True) | Q(colis__of__date_cloture__gt=d)))
    return qs.aggregate(v=Sum('valeur'))['v'] or ZERO


def solde_compte(compte, d):
    """Solde débiteur (débit − crédit) du compte, écritures datées au plus tard à d."""
    if compte is None:
        return ZERO
    r = LigneEcriture.objects.filter(compte=compte, ecriture__date__lte=d).aggregate(d=Sum('debit'), c=Sum('credit'))
    return (r['d'] or ZERO) - (r['c'] or ZERO)


def _dernier_mouvement_valorise(famille, apres):
    """Dernier jour postérieur à `apres` où une opération de la famille (même date, pièce, colis, lot et compte de stock)
    change sa valeur ; un reclassement de grade ou un transfert, de valeur nulle, n'en est pas une. None s'il n'y en a
    pas."""
    qs = _mouvements(famille).filter(date__gt=apres)
    if famille == 'PF':
        qs = qs.filter(colis__of__type='PRODUCTION')
    operations = qs.values('date', 'reference', 'colis', 'lot', 'article__famille__compte_stock') \
        .annotate(v=Sum('valeur')).order_by()
    return max((o['date'] for o in operations if o['v']), default=None)


def _comptes_regle(evenement):
    """(compte de stock, compte de variation, centre de stock) lus dans la règle : le côté au compte de bilan."""
    r = regle(evenement)
    for stock_, variation, centre in ((r.compte_debit, r.compte_credit, r.centre_debit),
                                      (r.compte_credit, r.compte_debit, r.centre_credit)):
        if stock_ is not None and stock_.nature == 'BILAN':
            return stock_, variation, centre
    return None, None, None


def _ligne(famille, libelle, mode, compte_stock, compte_variation, centre, reference, d, categories=(), motif=''):
    if not motif:
        if compte_stock is None or compte_variation is None:
            motif = 'La règle de comptabilisation de la famille ne porte pas son compte de stock et son compte de variation.'
        elif centre is None or centre.type == 'PRINCIPAL':
            motif = 'Aucun centre de coûts de stock n\'est paramétré pour cette famille.'
    solde = solde_compte(compte_stock, d)
    ecart = reference - solde
    if not ecart:
        etat = 'aligné'
    elif mode == 'PERMANENT':
        etat = 'écart à analyser'
    elif motif:
        etat = 'à régulariser à la main'
    else:
        etat = 'à régulariser'
    return {'famille': famille, 'libelle': libelle, 'mode': mode, 'compte_stock': compte_stock,
            'compte_variation': compte_variation, 'centre': centre, 'categories': list(categories),
            'reference': reference, 'solde': solde, 'ecart': ecart, 'motif': motif, 'etat': etat,
            'regularisable': mode == 'INTERMITTENT' and bool(ecart) and not motif}


def etat_regularisation(d):
    """Une ligne par compte de stock à la date d : les achats stockés compte par compte (catégories stockables), puis le
    fond de tasse et les produits finis. Chaque ligne : famille, libellé, mode, comptes de stock et de variation, centre
    de stock, catégories (achats stockés, avec leur valeur de référence), valeur de référence, solde comptable, écart
    (référence − solde), motif d'une régularisation impossible et état."""
    lignes, mode = [], mode_inventaire('ACHATS')
    centre = CentreCout.objects.filter(achats_stockes=True).first()
    par_compte = {}
    for cat in CategorieArticle.objects.filter(type_achat='STOCKABLE', compte_stock__isnull=False) \
            .select_related('compte_stock', 'compte_variation').order_by('compte_stock__numero', 'code'):
        par_compte.setdefault(cat.compte_stock, []).append(cat)
    for compte, categories in par_compte.items():
        valeurs = [(c, _mouvements('ACHATS', compte).filter(article__famille=c, date__lte=d)
                    .aggregate(v=Sum('valeur'))['v'] or ZERO) for c in categories]
        variations = {c.compte_variation for c in categories}
        motif = '' if len(variations) == 1 else (
            'Les catégories ' + ', '.join(c.code for c in categories) + ' partagent ce compte de stock avec des comptes de '
            'variation différents : l\'écart se ventile à la main.')
        lignes.append(_ligne('ACHATS', FAMILLES_STOCK['ACHATS'][1], mode, compte,
                             variations.pop() if len(variations) == 1 else None, centre,
                             sum((v for _, v in valeurs), ZERO), d, valeurs, motif))
    for famille in ('FDT', 'PF'):
        compte, variation, centre_stock = _comptes_regle(REGLES_FAMILLES[famille])
        lignes.append(_ligne(famille, FAMILLES_STOCK[famille][1], mode_inventaire(famille), compte, variation,
                             centre_stock, valeur_reference(famille, d), d))
    return lignes


def _aligner(ligne, d, libelle):
    """Écriture d'alignement du compte de stock sur la valeur de référence, contre le compte de variation de la famille ;
    les deux lignes au centre de stock, sans activité (la variation solde la valeur restée en attente)."""
    return comptabiliser('REGULARISATION_STOCK', d, libelle, ligne['ecart'], piece=piece_regularisation(d),
                  compte_debit=ligne['compte_stock'], compte_credit=ligne['compte_variation'],
                  analytique_debit={'centre_cout': ligne['centre']}, analytique_credit={'centre_cout': ligne['centre']})


def _designation(ligne):
    return f'{ligne["libelle"]} ({ligne["compte_stock"].numero if ligne["compte_stock"] else "sans compte"})'


def _montant(v):
    return f'{nombre(v)} FCFA'


def _pas_apres_aujourdhui(d, quoi):
    """Une régularisation ou un changement de mode daté dans le futur bornerait la famille jusqu'à ce jour-là."""
    aujourdhui = timezone.localdate()
    if d > aujourdhui:
        raise ErreurMetier(f'{quoi} après aujourd\'hui ({aujourdhui:%d/%m/%Y}).')


@transaction.atomic
def regulariser_stocks(d, user=None):
    """Régularisation des familles en inventaire intermittent au jour d : chaque écart est passé au journal OD, pièce
    REG-STK-AAAA-MM, inscrite à l'historique avec son auteur. Le jour d ne dépasse pas aujourd'hui, et une ligne à
    régulariser ne peut être datée avant la précédente régularisation de son compte."""
    _pas_apres_aujourdhui(d, 'La régularisation ne peut pas être datée')
    verifier_periode(d)
    lignes = etat_regularisation(d)
    a_passer = [l for l in lignes if l['regularisable']]
    for l in a_passer:
        derniere = LigneEcriture.objects.filter(compte=l['compte_stock'], ecriture__piece__startswith=PREFIXE) \
            .aggregate(m=Max('ecriture__date'))['m']
        if derniere and d < derniere:
            raise ErreurMetier(f'{_designation(l)} : une régularisation est déjà passée le {derniere:%d/%m/%Y} ; la nouvelle '
                               'ne peut pas être antérieure.')
    for l in a_passer:
        ecriture = _aligner(l, d, f'Régularisation du stock — {l["libelle"]} au {d:%d/%m/%Y}')
        journaliser(user, ecriture, 'Régularisation des stocks', f'{_designation(l)} : {_montant(l["ecart"])} au {d:%d/%m/%Y}')
    if a_passer:
        message = f'Stocks régularisés au {d:%d/%m/%Y} (pièce {piece_regularisation(d)}) : ' + '; '.join(
            f'{_designation(l)} {_montant(l["ecart"])}' for l in a_passer) + '.'
    else:
        message = f'Les stocks en inventaire intermittent sont alignés au {d:%d/%m/%Y} : aucune écriture.'
    analyser = [l for l in lignes if l['etat'] == 'écart à analyser']
    a_la_main = [l for l in lignes if l['etat'] == 'à régulariser à la main']
    if analyser:
        message += ' Écart à analyser en inventaire permanent : ' + '; '.join(
            f'{_designation(l)} {_montant(l["ecart"])}' for l in analyser) + '.'
    if a_la_main:
        message += ' À régulariser à la main : ' + '; '.join(
            f'{_designation(l)} {_montant(l["ecart"])}' for l in a_la_main) + '.'
    return message


@transaction.atomic
def changer_mode(famille, mode, d, user=None):
    """Passe la famille dans l'autre mode d'inventaire à compter du jour d, après avoir aligné ses comptes de stock sur la
    valeur de référence. Le jour d suit le verrou, ne dépasse pas aujourd'hui et n'est antérieur ni à la dernière
    opération qui change la valeur de la famille ni à la dernière écriture de ses comptes de stock : les opérations
    saisies ensuite suivent le nouveau mode. Seul l'écart d'une famille en intermittent s'aligne : en permanent, un écart
    est une anomalie, qui s'analyse et se corrige par une écriture d'OD avant le changement."""
    if famille not in FAMILLES_STOCK:
        raise ErreurMetier('Famille de stock inconnue.')
    mode = (mode or '').strip().upper()
    if mode not in dict(MODES_INVENTAIRE):
        raise ErreurMetier('Mode d\'inventaire attendu : PERMANENT ou INTERMITTENT.')
    cle, libelle = FAMILLES_STOCK[famille]
    actuel = mode_inventaire(famille)
    if mode == actuel:
        raise ErreurMetier(f'{libelle} : déjà en inventaire {mode.lower()}.')
    _pas_apres_aujourdhui(d, 'Le changement de mode ne peut pas être daté')
    verifier_periode(d)
    lignes = [l for l in etat_regularisation(d) if l['famille'] == famille]
    bornes = [_dernier_mouvement_valorise(famille, d),
              LigneEcriture.objects.filter(compte__in=[l['compte_stock'] for l in lignes if l['compte_stock']],
                                           ecriture__date__gt=d).aggregate(m=Max('ecriture__date'))['m']]
    borne = max((b for b in bornes if b), default=None)
    if borne:
        raise ErreurMetier(f'{libelle} : le changement de mode ne peut précéder le dernier mouvement de stock ou la dernière '
                           f'écriture de ses comptes de stock ({borne:%d/%m/%Y}).')
    bloquants = [l for l in lignes if l['ecart'] and not l['regularisable']]
    if bloquants:
        raise ErreurMetier('Alignez d\'abord à la main : ' + '; '.join(
            f'{_designation(l)} {_montant(l["ecart"])} — '
            + (l['motif'] or 'écart d\'inventaire permanent : analysez-le et corrigez-le par une écriture d\'OD.')
            for l in bloquants))
    alignes = [l for l in lignes if l['ecart']]
    for l in alignes:
        _aligner(l, d, f'Alignement avant inventaire {mode.lower()} — {l["libelle"]}')
    param_texte(cle)                    # crée le paramètre s'il manque
    p = Parametre.objects.get(cle=cle)
    p.valeur = mode
    p.save()
    journaliser(user, p, 'Changement de mode d\'inventaire', f'{actuel} → {mode} au {d:%d/%m/%Y}')
    message = f'{libelle} en inventaire {mode.lower()} à compter du {d:%d/%m/%Y}. '
    if alignes:
        return message + 'Alignement passé (pièce ' + piece_regularisation(d) + ') : ' + '; '.join(
            f'{_designation(l)} {_montant(l["ecart"])}' for l in alignes) + '.'
    return message + 'Comptes de stock déjà alignés : aucune écriture.'
