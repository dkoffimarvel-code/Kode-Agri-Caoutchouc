"""Règles de gestion du module 4."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.models import (ZERO, Article, ErreurMetier, MouvementStock, comptabiliser_stock, date_saisie, entrepot,
                         journaliser, mode_inventaire, mouvement, param, prochain_numero, stock, verifier_periode)
from .models import (MOTIFS, TESTS, Colis, ColisPanier, ControlePanier, HistoriqueSpec, OFMelange, OFProduction,
                     SeuilGrade, statut_defaut)

LIB_MOTIF = dict(MOTIFS)
CENT = Decimal('0.01')


def _verrou(of):
    if of.statut == 'CLOTURE':
        raise ErreurMetier(f'{of.numero} est clôturé : il est en lecture seule (RG-4.7).')


# ---------------------------------------------------------------- Mélange

def lancer_melange(of, user=None, data=None):
    if of.statut != 'BROUILLON':
        raise ErreurMetier('Ce mélange est déjà lancé.')
    lignes = list(of.lignes.select_related('lot'))
    if not lignes:
        raise ErreurMetier('Ajoutez au moins un lot de fond de tasse au mélange.')
    vides = [l.lot.numero for l in lignes if l.lot.stock_kg() <= 0]
    if vides:
        raise ErreurMetier('Lots sans stock réceptionné : ' + ', '.join(vides) + '.')
    of.statut = 'LANCE'
    of.save()
    journaliser(user, of, 'Lancement')


def _consommer(melange, quantite, d, reference):
    """Prélève `quantite` kg sur les lots du mélange au prorata des parts (godets).

    Retourne (quantité prélevée, valeur, manque). Le manque est ce que les lots n'ont pas pu fournir.
    """
    restant, pris, valeur = Decimal(quantite), ZERO, ZERO
    lignes = list(melange.lignes.select_related('lot'))
    while restant > CENT:
        dispo = [(l, *stock(lot=l.lot, entrepot__type='FDT')) for l in lignes]
        dispo = [(l, q, v) for l, q, v in dispo if q > 0]
        if not dispo:
            break
        parts = sum(l.parts for l, _, _ in dispo)
        tour, avant = restant, restant
        for i, (l, q, v) in enumerate(dispo):
            voulu = min((tour * l.parts / parts).quantize(CENT), q, restant)
            if i == len(dispo) - 1 and restant == avant:      # arrondis : le dernier lot absorbe le reliquat
                voulu = min(q, restant)
            if voulu <= 0:
                continue
            val = (v * voulu / q).quantize(CENT) if voulu < q else v
            mouvement(d, 'FDT', entrepot('FDT', l.lot.usine), -voulu, -val, reference,
                      f'Consommation mélange {melange.numero}', lot=l.lot)
            l.quantite_consommee += voulu
            l.valeur_consommee += val
            l.save()
            restant -= voulu
            pris += voulu
            valeur += val
    if valeur:
        # Analytique : le fond de tasse consommé devient le coût d'achat de l'usine et quitte le centre de stock.
        # En inventaire intermittent, les mêmes lignes analytiques sans écriture de stock (voir comptabiliser_stock).
        axes = {'usine': melange.usine, 'article': Article.objects.get(code='FDT')}
        comptabiliser_stock('CONSO_FDT', mode_inventaire('FDT'), d, f'Consommation fond de tasse — {reference}', valeur,
                            piece=reference, analytique_debit={**axes, 'quantite': pris},
                            analytique_credit={**axes, 'quantite': -pris})
    return pris, valeur, max(restant, ZERO)


@transaction.atomic
def consommer_melange(of, user=None, data=None):
    """Consommation manuelle : quantité saisie (ou tout le stock des lots si elle est vide)."""
    if of.statut != 'LANCE':
        raise ErreurMetier('Le mélange doit être lancé.')
    if of.mode_consommation != 'MANUEL':
        raise ErreurMetier('Ce mélange est en consommation automatique : le fond de tasse est consommé à la déclaration des colis.')
    saisie = (data or {}).get('quantite')
    total = sum((l.lot.stock_kg() for l in of.lignes.all()), ZERO)
    quantite = Decimal(str(saisie).replace(',', '.')) if saisie else total
    if quantite <= 0 or quantite > total:
        raise ErreurMetier(f'Quantité invalide : {total} kg de fond de tasse sont disponibles sur les lots du mélange.')
    pris, valeur, _ = _consommer(of, quantite, timezone.localdate(), of.numero)
    of.consomme = True
    of.save()
    journaliser(user, of, 'Consommation manuelle', f'{pris} kg')
    return f'{pris} kg de fond de tasse consommés.'


def _consommer_pour_colis(of, poids_tsr, d, reference):
    """Consommation au DRC de référence ; au besoin, ajustement positif sur le magasin « Écart DRC »."""
    besoin = (poids_tsr * 100 / param('DRC_REFERENCE')).quantize(CENT)
    valeur_totale = ZERO
    melanges = [a.melange for a in of.affectations.select_related('melange')]
    for m in melanges:
        if besoin <= 0:
            break
        _, valeur, besoin = _consommer(m, besoin, d, reference)
        valeur_totale += valeur
    if besoin > 0:
        m = melanges[0]
        conso = sum((l.quantite_consommee for l in m.lignes.all()), ZERO)
        val = sum((l.valeur_consommee for l in m.lignes.all()), ZERO)
        valeur_ecart = (besoin * val / conso).quantize(CENT) if conso else ZERO
        depot = entrepot('ECART_DRC', m.usine)
        ligne = m.lignes.first()
        mouvement(d, 'FDT', depot, besoin, valeur_ecart, reference, f'Ajustement positif écart DRC — {m.numero}', lot=ligne.lot)
        mouvement(d, 'FDT', depot, -besoin, -valeur_ecart, reference, f'Consommation écart DRC — {m.numero}', lot=ligne.lot)
        ligne.quantite_ecart += besoin
        ligne.save()
        valeur_totale += valeur_ecart
    return valeur_totale


# ---------------------------------------------------------------- OF de production / d'essai

def lancer_of(of, user=None, data=None):
    if of.statut != 'BROUILLON':
        raise ErreurMetier('Cet OF est déjà lancé.')
    aff = list(of.affectations.select_related('melange'))
    if not aff:
        raise ErreurMetier('Affectez au moins un mélange à consommer avant de lancer l\'OF.')
    if any(a.melange.statut != 'LANCE' for a in aff):
        raise ErreurMetier('Tous les mélanges affectés doivent être lancés et non clôturés.')
    of.statut = 'LANCE'
    of.save()
    journaliser(user, of, 'Lancement')


def envoyer_panier_controle(panier, user=None, data=None):
    _verrou(panier.of)
    if panier.statut != 'BROUILLON':
        raise ErreurMetier('Seul un panier en brouillon peut être envoyé au contrôle.')
    ControlePanier.objects.create(panier=panier, date=timezone.localdate())
    panier.statut = 'CONTROLE'
    panier.save()
    return 'Ordre de contrôle créé sur le tableau de bord du laboratoire.'


def annuler_controle_panier(panier, user=None, data=None):
    _verrou(panier.of)
    if panier.statut != 'CONTROLE':
        raise ErreurMetier('Ce panier n\'est pas en contrôle.')
    panier.controles.filter(statut='DEMANDE').update(statut='ANNULE')
    panier.statut = 'BROUILLON'
    panier.save()


def valider_panier(panier, user=None, data=None):
    _verrou(panier.of)
    if panier.of.statut != 'LANCE':
        raise ErreurMetier('L\'OF doit être lancé.')
    if panier.statut == 'VALIDE':
        raise ErreurMetier('Ce panier est déjà validé.')
    panier.statut = 'VALIDE'
    panier.save()


def annuler_validation_panier(panier, user=None, data=None):
    _verrou(panier.of)
    if panier.statut != 'VALIDE':
        raise ErreurMetier('Ce panier n\'est pas validé.')
    if panier.balles_utilisees():
        raise ErreurMetier('Des balles de ce panier sont déjà affectées à des colis.')
    panier.statut = 'BROUILLON'
    panier.save()


def saisir_controle_panier(controle, user=None, data=None):
    if controle.statut != 'DEMANDE':
        raise ErreurMetier('Ce contrôle n\'est plus à saisir.')
    if controle.p0 is None or controle.pri is None:
        raise ErreurMetier('Renseignez P0 et PRI (bouton Modifier) avant de valider le contrôle.')
    controle.statut = 'SAISI'
    controle.save()
    return 'Résultats enregistrés : la production est notifiée. Aucun impact sur les stocks.'


def _statut_et_depot(article, motif, usine):
    if motif:
        return LIB_MOTIF[motif], entrepot('QUARANTAINE', usine)
    return statut_defaut(article), entrepot('PF', usine)


@transaction.atomic
def declarer_colis(of, balles_par_panier, d, motif='', user=None):
    """Déclare un colis en consommant les balles d'un ou plusieurs paniers validés (RG-4.2, RG-4.6, RG-4.10)."""
    _verrou(of)
    if of.statut != 'LANCE':
        raise ErreurMetier('L\'OF doit être lancé pour déclarer un colis.')
    attendu = int(param('BALLES_PAR_COLIS'))
    lignes = [(p, n) for p, n in balles_par_panier if n]
    if sum(n for _, n in lignes) != attendu:
        raise ErreurMetier(f'Un colis se compose de {attendu} balles : {sum(n for _, n in lignes)} sélectionnées.')
    for p, n in lignes:
        if p.of_id != of.id or p.statut != 'VALIDE':
            raise ErreurMetier(f'Le panier {p.chrono} n\'est pas un panier validé de cet OF.')
        if n > p.balles_restantes():
            raise ErreurMetier(f'Le panier {p.chrono} n\'a plus que {p.balles_restantes()} balles disponibles.')
    tsr = Article.objects.get(code='TSR')
    poids = attendu * param('POIDS_BALLE')
    chrono = prochain_numero('COLIS', d).split('-')[-1]
    sechoir = ''.join(c for c in lignes[0][0].sechoir.code if c.isdigit())[-2:] or '0'
    serie = f'{of.usine.code}{of.equipe}-{d:%y%m%d}-{chrono}-S{sechoir}'
    statut, depot = _statut_et_depot(tsr, motif, of.usine)
    colis = Colis.objects.create(numero_serie=serie, of=of, article=tsr, statut_colis=statut, date=d, poids=poids,
                                 quarantaine=bool(motif), motif_declassement=motif, entrepot=depot)
    for p, n in lignes:
        ColisPanier.objects.create(colis=colis, panier=p, nb_balles=n)
    # Matière : consommée ici en mode automatique et toujours pour un OF d'essai (RG-4.9).
    auto = of.type == 'ESSAI' or all(a.melange.mode_consommation == 'AUTO' for a in of.affectations.all())
    valeur = _consommer_pour_colis(of, poids, d, serie) if auto else ZERO
    colis.cout_revient = valeur
    colis.save()
    mouvement(d, tsr, depot, poids, valeur, of.numero, f'Déclaration colis {serie}', colis=colis)
    journaliser(user, colis, 'Déclaration', f'{attendu} balles' + (f' — déclassé : {statut}' if motif else ''))
    return colis


def ventilation_par_grade(colis_valeurs, sens=1):
    """Axes analytiques d'un ensemble de colis : une part par grade et par site, avec ses kilos (signés par `sens`)."""
    parts = {}
    for colis, valeur in colis_valeurs:
        usine = colis.of.usine
        part = parts.setdefault((colis.article_id, usine.pk), {'grade': colis.article, 'usine': usine, 'part': ZERO,
                                                               'quantite': ZERO})
        part['part'] += valeur
        part['quantite'] += sens * colis.poids
    return list(parts.values())


def sortir_colis(colis_libelles, d, piece, libelle):
    """Sortie de stock de colis vendus ou embarqués ([(colis, libellé du mouvement)], pièce `piece`) : chacun à sa valeur
    de stock, puis la sortie de stock comptable (SORTIE_PF, libellé `libelle`) des colis d'OF de production — un colis
    d'essai n'est jamais entré au stock comptable. Retourne le coût sorti du stock comptable."""
    sortis = []
    for colis, libelle_mouvement in colis_libelles:
        valeur = stock(colis=colis)[1]
        mouvement(d, colis.article, colis.entrepot, -colis.poids, -valeur, piece, libelle_mouvement, colis=colis)
        colis.expedie = True
        colis.save()
        if colis.of.type == 'PRODUCTION':
            sortis.append((colis, valeur))
    cout = sum((v for _, v in sortis), ZERO)
    comptabiliser_stock('SORTIE_PF', mode_inventaire('PF'), d, libelle, cout, piece=piece,
                        analytique_debit=ventilation_par_grade(sortis), analytique_credit=ventilation_par_grade(sortis, -1))
    return cout


def _deplacer(colis, destination, d, reference, libelle):
    if colis.entrepot_id == destination.id:
        return
    valeur = stock(colis=colis)[1]
    mouvement(d, colis.article, colis.entrepot, -colis.poids, -valeur, reference, libelle, colis=colis)
    mouvement(d, colis.article, destination, colis.poids, valeur, reference, libelle, colis=colis)
    colis.entrepot = destination
    colis.save()


def _changer_article(colis, article, d, reference, libelle):
    if colis.article_id == article.id:
        return
    valeur = stock(colis=colis)[1]
    mouvement(d, colis.article, colis.entrepot, -colis.poids, -valeur, reference, libelle, colis=colis)
    mouvement(d, article, colis.entrepot, colis.poids, valeur, reference, libelle, colis=colis)
    colis.article = article
    colis.save()


def _modifiable(colis):
    if colis.expedie:
        raise ErreurMetier('Ce colis est déjà expédié.')
    if colis.equivalent_id and colis.equivalent.statut == 'EMPOTE':
        raise ErreurMetier('Ce colis est déjà empoté.')
    reservation = colis.ventes_locales.filter(retourne=False).select_related('facture').first()
    if reservation:
        raise ErreurMetier(f'Ce colis est réservé par la facture {reservation.facture.numero} : retirez-le d\'abord de la facture.')


@transaction.atomic
def declasser_colis(colis, user=None, data=None):
    """Déclassement pour défaut de texture : mise en quarantaine, l'article est conservé (RG-4.11)."""
    _modifiable(colis)
    motif = (data or {}).get('motif')
    if motif not in LIB_MOTIF:
        raise ErreurMetier('Le motif de déclassement est obligatoire.')
    if colis.equivalent_id:
        raise ErreurMetier('Retirez d\'abord le colis de son équivalent conteneur.')
    colis.motif_declassement, colis.quarantaine, colis.statut_colis = motif, True, LIB_MOTIF[motif]
    colis.save()
    _deplacer(colis, entrepot('QUARANTAINE', colis.of.usine), timezone.localdate(), colis.numero_serie,
              f'Mise en quarantaine — {LIB_MOTIF[motif]}')
    journaliser(user, colis, 'Déclassement', LIB_MOTIF[motif])


def classer(mesures):
    """Grade selon la grille standard : premier grade dont tous les seuils sont respectés, sinon OFFSPECS."""
    grille = {}
    for s in SeuilGrade.objects.select_related('article').order_by('ordre'):
        grille.setdefault(s.article, []).append(s)
    for article, seuils in grille.items():
        ok = True
        for s in seuils:
            v = mesures.get(s.test)
            if v is None or (s.minimum is not None and v < s.minimum) or (s.maximum is not None and v > s.maximum):
                ok = False
                break
        if ok:
            return article
    return Article.objects.filter(categorie='DECLASSE').first()


OBLIGATOIRES = ['p0', 'pri', 'imp', 'vm', 'azote', 'cendres']


@transaction.atomic
def valider_specification(colis, user=None, data=None):
    """Laboratoire : la validation crée l'article définitif et sort l'article TSR en contrepartie."""
    if colis.specifie:
        raise ErreurMetier('Les spécifications de ce colis sont déjà validées : passez par un reconditionnement.')
    manquants = [t.upper() for t in OBLIGATOIRES if getattr(colis, t) is None]
    if manquants:
        raise ErreurMetier('Mesures manquantes : ' + ', '.join(manquants) + ' (bouton Modifier).')
    article = classer(colis.mesures())
    _changer_article(colis, article, timezone.localdate(), colis.numero_serie, f'Spécification laboratoire → {article.code}')
    colis.specifie = True
    # Le défaut de texture prime : le colis garde son statut de défaut et reste en quarantaine.
    colis.statut_colis = LIB_MOTIF[colis.motif_declassement] if colis.motif_declassement else statut_defaut(article)
    colis.save()
    journaliser(user, colis, 'Spécification validée', f'{article.code} — {colis.resume_mesures()}')
    return f'Colis classé {article.code}.'


@transaction.atomic
def valider_reconditionnement(ordre, user=None, data=None):
    if ordre.statut != 'BROUILLON':
        raise ErreurMetier('Cet ordre est déjà validé.')
    colis = ordre.colis
    _modifiable(colis)
    d = ordre.date
    ordre.article_avant = colis.article
    if ordre.type == 'TEXTURE':
        if not colis.motif_declassement:
            raise ErreurMetier('Ce colis ne porte aucun défaut de texture à lever.')
        colis.motif_declassement, colis.quarantaine = '', False
        colis.statut_colis = statut_defaut(colis.article)
        colis.save()
        _deplacer(colis, entrepot('PF', colis.of.usine), d, ordre.numero, 'Sortie de quarantaine')
    else:
        if not colis.specifie:
            raise ErreurMetier('Le colis n\'a pas encore de spécifications validées.')
        nouvelles = ordre.mesures()
        manquants = [t.upper() for t in OBLIGATOIRES if nouvelles[t] is None]
        if manquants:
            raise ErreurMetier('Nouvelles mesures manquantes : ' + ', '.join(manquants) + '.')
        HistoriqueSpec.objects.create(colis=colis, date=d, article=colis.article, origine=ordre.numero, **colis.mesures())
        for t in TESTS:
            setattr(colis, t, nouvelles[t])
        article = classer(nouvelles)
        _changer_article(colis, article, d, ordre.numero, f'Reconditionnement {colis.article.code} → {article.code}')
        if not colis.motif_declassement:
            colis.statut_colis = statut_defaut(article)
        if colis.equivalent_id:
            colis.liberation = 'ATTENTE'
        colis.save()
    ordre.article_apres = colis.article
    ordre.statut = 'VALIDE'
    ordre.save()
    journaliser(user, colis, 'Reconditionnement', f'{ordre.numero} ({ordre.get_type_display()})')
    return f'Colis {colis.numero_serie} : {ordre.article_avant.code} → {ordre.article_apres.code}, statut « {colis.statut_colis} ».'


@transaction.atomic
def cloturer_of(of, user=None, data=None):
    """RG-4.7 : contrôle des prérequis, solde du mélange, valorisation et verrouillage."""
    if of.statut != 'LANCE':
        raise ErreurMetier('Seul un OF lancé peut être clôturé.')
    if of.paniers.exclude(statut='VALIDE').exists():
        raise ErreurMetier('Tous les paniers doivent être validés avant la clôture.')
    if not of.colis.exists():
        raise ErreurMetier('Aucun colis n\'a été déclaré sur cet OF.')
    from .models import OrdreReconditionnement
    if OrdreReconditionnement.objects.filter(colis__of=of, statut='BROUILLON').exists():
        raise ErreurMetier('Des ordres de reconditionnement (contrôles à impact stock) restent à valider.')
    d = date_saisie(data)
    verifier_periode(d)                 # même sans écriture (OF d'essai, inventaire intermittent)
    melanges = [a.melange for a in of.affectations.select_related('melange')]
    colis = list(of.colis.select_related('article', 'of__usine'))
    dernier = max(c.date for c in colis)
    if d < dernier:
        raise ErreurMetier(f'La date de clôture ne peut précéder la déclaration du dernier colis ({dernier:%d/%m/%Y}).')
    tonnes = of.tsr_produit() / 1000

    if of.type == 'PRODUCTION':
        matiere = sum((c.cout_revient for c in colis), ZERO)
        for m in melanges:
            ouverts = OFProduction.objects.filter(affectations__melange=m, type='PRODUCTION') \
                .exclude(statut='CLOTURE').exclude(pk=of.pk)
            if m.mode_consommation == 'MANUEL':
                if not m.consomme:
                    raise ErreurMetier(f'Consommation manuelle : consommez d\'abord le mélange {m.numero}.')
                # Quote-part du mélange au prorata du TSR produit par les OF de production.
                total = sum((o.tsr_produit() for o in OFProduction.objects.filter(affectations__melange=m, type='PRODUCTION')), ZERO)
                valeur = sum((l.valeur_consommee for l in m.lignes.all()), ZERO)
                matiere += (valeur * of.tsr_produit() / total).quantize(CENT) if total else ZERO
            elif not ouverts.exists():
                # Stock physique épuisé mais stock restant en machine : consommé automatiquement à la clôture.
                reliquat = sum((l.lot.stock_kg() for l in m.lignes.all()), ZERO)
                if reliquat > 0:
                    matiere += _consommer(m, reliquat, d, of.numero)[1]
        operatoire = sum((c.cout_par_tonne() for c in of.usine.centres_charge.all()), ZERO) * tonnes
        of.cout_matiere, of.cout_operatoire = matiere, operatoire.quantize(CENT)
        # Valeur de production de chaque colis (sa déclaration), avant la valorisation : un colis déjà sorti l'a quittée.
        production = dict(MouvementStock.objects.filter(colis__of=of, reference=of.numero).values_list('colis')
                          .annotate(v=Sum('valeur')).order_by())
        # Le coût de revient est figé sur chaque colis, au prorata du poids.
        total, poids_total, reste = of.cout_revient(), of.tsr_produit(), of.cout_revient()
        complements = []
        for i, c in enumerate(colis):
            part = reste if i == len(colis) - 1 else (total * c.poids / poids_total).quantize(CENT)
            reste -= part
            if c.expedie:
                # Colis déjà sorti : son complément de coût sort aussitôt du stock. Il est rattaché à la sortie, pour
                # qu'un retour rende le colis à son coût complet.
                ecart = part - production.get(c.pk, ZERO)
                if ecart:
                    sortie = c.mouvements.filter(quantite__lt=0).latest('id').reference
                    mouvement(d, c.article, c.entrepot, 0, ecart, of.numero, 'Valorisation à la clôture de l\'OF', colis=c)
                    mouvement(d, c.article, c.entrepot, 0, -ecart, sortie,
                              f'Coût complet de la sortie {sortie} (clôture de l\'OF)', colis=c)
                    complements.append((c, ecart))
            else:
                ecart = part - stock(colis=c)[1]
                if ecart:
                    mouvement(d, c.article, c.entrepot, 0, ecart, of.numero, 'Valorisation à la clôture de l\'OF', colis=c)
            c.cout_revient = part
            c.save()
        # Analytique : la production valorisée entre au centre de stock et en variation de stock, par grade.
        # En inventaire intermittent, les mêmes lignes analytiques sans écriture de stock (voir comptabiliser_stock).
        valeurs, mode = [(c, c.cout_revient) for c in colis], mode_inventaire('PF')
        comptabiliser_stock('ENTREE_PF', mode, d, f'Production valorisée — {of.numero}', total, piece=of.numero,
                            analytique_debit=ventilation_par_grade(valeurs), analytique_credit=ventilation_par_grade(valeurs))
        # Colis sortis avant la clôture : ils ont quitté le stock à leur valeur de matière ; le complément de leur coût
        # complet en sort maintenant (0 kg : les kilos sont sortis à la vente).
        if complements:
            comptabiliser_stock('SORTIE_PF', mode, d, f'Coût complet des colis déjà sortis — {of.numero}',
                                sum((e for _, e in complements), ZERO), piece=of.numero,
                                analytique_debit=ventilation_par_grade(complements, 0),
                                analytique_credit=ventilation_par_grade(complements, 0))
    else:
        of.cout_matiere = sum((c.cout_revient for c in colis), ZERO)

    of.statut, of.date_cloture = 'CLOTURE', d
    of.save()
    # La clôture des OF de production et d'essai solde les OF de mélange qui n'alimentent plus aucun OF ouvert.
    for m in melanges:
        if not OFProduction.objects.filter(affectations__melange=m).exclude(statut='CLOTURE').exists() \
                and OFProduction.objects.filter(affectations__melange=m, type='PRODUCTION').exists():
            m.statut = 'CLOTURE'
            m.save()
    journaliser(user, of, 'Clôture', f'Coût de revient {of.cout_revient()}')
    return f'{of.numero} clôturé.'


def notifications_production():
    return ControlePanier.objects.filter(statut='SAISI', vu_production=False).select_related('panier__of')
