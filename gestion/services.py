"""Règles de gestion du module 9 : contrôle de gestion."""
import io
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import openpyxl
from django.db import transaction
from django.db.models import Min, Q, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from django.dispatch import receiver

from core.crud import a_role                                    # noqa: F401 — utilisé par les pages
from core.crud import nombre as en_chiffres
from core.models import (ACTIVITES, RUBRIQUES, ZERO, Article, Campagne, CentreCout, Compte, CompteTresorerie,
                         EcritureAnalytique, ErreurMetier, LigneEcriture, MouvementTresorerie, Usine, ZoneCollecte,
                         activite_de, arrondi, campagne_du, code_devise_societe, corriger_imputation, deverser,
                         devise_societe, imputation_corrigee, imputer, journaliser, montant_affiche, param, param_texte)
from .models import (MOIS, BonCapex, Budget, CleRepartition, CoutStandard, Indicateur, LigneBudget, LigneBudgetDetail,
                     Repartition, UniteOeuvre, fin_de_mois, unite_indicateur)

CENT = Decimal('0.01')
RESULTAT = ('CHARGE', 'PRODUIT')


MILLIEME = Decimal('0.001')


def exact(somme, champ='montant'):
    """Somme rendue par la base, ramenée à la précision du champ : SQLite additionne en flottants et peut rendre
    5·10⁻¹² pour zéro, ce qui ferait passer une charge soldée pour une charge à répartir."""
    return (somme or ZERO).quantize(MILLIEME if champ == 'quantite' else CENT)


def total(ecritures, champ='montant'):
    return exact(ecritures.aggregate(t=Sum(champ))['t'], champ)


def nombre(valeur):
    try:
        return Decimal(str(valeur).replace('\u202f', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ErreurMetier(f'« {valeur} » n\'est pas un nombre.')


# ---------------------------------------------------------------- Journal analytique : import, réconciliation, corrections

@transaction.atomic
def importer_ecritures():
    """Routine d'alimentation (§ 9.1.2) : impute toute ligne de charge ou de produit de la comptabilité générale qui ne
    l'est pas encore — écriture antérieure au module ou passée hors des modules opérationnels. Retourne leur nombre."""
    a_imputer = LigneEcriture.objects.filter(compte__nature__in=RESULTAT, analytiques__isnull=True) \
        .select_related('ecriture', 'compte')
    n = 0
    for ligne in a_imputer:
        # Une écriture de l'ancien journal analytique (module 2) décrit déjà cette charge : elle garde son centre.
        ancienne = EcritureAnalytique.objects.filter(
            ligne__isnull=True, deversement_direct=False, piece=ligne.ecriture.piece, montant=ligne.debit - ligne.credit,
        ).exclude(piece='').first()
        if ancienne:
            ancienne.ligne, ancienne.compte, ancienne.montant_ttc = ligne, ligne.compte, ancienne.montant
            ancienne.activite = activite_de(ligne.compte, ancienne.centre_cout)
            ancienne.save()
        else:
            imputer(ligne, origine='IMPORT_COMPTA')
        n += 1
    return n


def reconciliation(debut, fin):
    """Réconciliation analytique / comptabilité générale (§ 9.5.2) sur une période.

    Résultat de gestion = résultat comptable + charges en attente (indirectes à répartir, stocks en inventaire
    intermittent non régularisés : achats stockés, fond de tasse et produits finis) + écritures comptables non encore
    imputées. Tout autre écart est une anomalie.
    """
    generale = LigneEcriture.objects.filter(compte__nature__in=RESULTAT, ecriture__date__range=(debut, fin))
    analytique = EcritureAnalytique.objects.filter(compte__nature__in=RESULTAT, date__range=(debut, fin))
    non_imputees = generale.filter(analytiques__isnull=True)
    attente = analytique.filter(activite='')
    r = {
        'resultat_comptable': total(generale, 'credit') - total(generale, 'debit'),
        'non_imputees': total(non_imputees, 'debit') - total(non_imputees, 'credit'),
        'nb_non_imputees': generale.filter(analytiques__isnull=True).count(),
        'a_repartir': total(attente.filter(centre_cout__type='INDIRECT')),
        'stockes': total(attente.filter(centre_cout__type='STOCK')),
        'resultat_gestion': -total(analytique.exclude(activite='')),
    }
    r['sans_activite'] = total(attente) - r['a_repartir'] - r['stockes']
    r['ecart'] = r['resultat_gestion'] - (r['resultat_comptable'] + r['non_imputees'] + r['a_repartir'] + r['stockes']
                                          + r['sans_activite'])
    return r


AXES_FORMULAIRE = {'centre_cout': CentreCout, 'usine': Usine, 'zone': ZoneCollecte, 'grade': Article, 'campagne': Campagne}
AUCUN = '0'          # valeur du formulaire qui vide un axe ; un champ laissé vide ne le modifie pas


def corriger(ecriture, user=None, data=None):
    """Correction d'affectation saisie à l'écran : seuls les axes renseignés changent."""
    data = data or {}
    axes = {}
    for axe, modele in AXES_FORMULAIRE.items():
        if data.get(axe):
            axes[axe] = None if data[axe] == AUCUN else modele.objects.get(pk=data[axe])
    if data.get('activite'):
        axes['activite'] = '' if data['activite'] == AUCUN else data['activite']
    if not axes:
        raise ErreurMetier('Indiquez au moins un axe à corriger.')
    cible = corriger_imputation(ecriture, user, nombre(data['montant']) if data.get('montant') else None, **axes)
    return f'Affectation corrigée : {montant_affiche(cible.montant)} — {cible.get_activite_display() or "en attente de répartition"}.'


# ---------------------------------------------------------------- Affectation des coûts (§ 9.1.3)

def _a_repartir(charge, mois):
    """Solde par compte général des charges du mois imputées à une charge indirecte, hors répartitions déjà passées."""
    lignes = EcritureAnalytique.objects.filter(centre_cout=charge, date__range=(mois, fin_de_mois(mois))) \
        .exclude(origine='REPARTITION').values_list('compte').annotate(t=Sum('montant')).order_by('compte__numero')
    return [(Compte.objects.get(pk=compte), exact(montant)) for compte, montant in lignes if compte and exact(montant)]


def _annuler(rep):
    EcritureAnalytique.objects.filter(origine='REPARTITION', piece=rep.numero).delete()
    rep.cles.update(montant=ZERO)
    rep.statut, rep.montant = 'CLES', ZERO
    rep.save()


@transaction.atomic
def calculer_cles(mois, user=None):
    """Routine mensuelle : clé de répartition en % de chaque charge indirecte, d'après ses unités d'œuvre du mois.

    Une répartition déjà passée sur le mois est annulée : elle est à relancer avec les nouvelles clés.
    Retourne le nombre de charges indirectes dont la clé a été calculée.
    """
    mois = mois.replace(day=1)
    unites = UniteOeuvre.objects.filter(date__range=(mois, fin_de_mois(mois)))
    charges = CentreCout.objects.filter(pk__in=unites.values('charge'))
    for rep in Repartition.objects.filter(mois=mois).exclude(charge__in=charges):
        _annuler(rep)                                    # ses unités d'œuvre ont disparu : plus de clé
        rep.delete()
    for charge in charges:
        rep, _ = Repartition.objects.get_or_create(mois=mois, charge=charge)
        _annuler(rep)
        rep.cles.all().delete()
        par_centre = list(unites.filter(charge=charge).values_list('centre').annotate(q=Sum('quantite')).order_by('centre__code'))
        ensemble, reste = sum(q for _, q in par_centre), Decimal(100)
        for i, (centre, q) in enumerate(par_centre):
            pourcentage = reste if i == len(par_centre) - 1 else (q * 100 / ensemble).quantize(CENT)
            reste -= pourcentage
            CleRepartition.objects.create(repartition=rep, centre_id=centre, unites=q, pourcentage=pourcentage)
    return charges.count()


def _repartir(rep):
    """Reventile chaque compte général de la charge indirecte avec la clé ; la dernière quote-part absorbe les arrondis."""
    _annuler(rep)
    cles, fin, charge = list(rep.cles.select_related('centre')), rep.fin(), rep.charge
    if not cles:
        return ZERO
    recu = {c.pk: ZERO for c in cles}
    for compte, solde in _a_repartir(charge, rep.mois):
        libelle = f'Répartition {charge.code} {rep.mois:%m/%Y} — {compte.numero} {compte.libelle}'
        deverser(fin, compte, -solde, {'centre_cout': charge}, 'REPARTITION', rep.numero, libelle)
        reste = solde
        for i, cle in enumerate(cles):
            part = reste if i == len(cles) - 1 else (solde * cle.pourcentage / 100).quantize(CENT)
            reste -= part
            deverser(fin, compte, part, {'centre_cout': cle.centre}, 'REPARTITION', rep.numero,
                     f'{libelle} — clé {cle.pourcentage:.2f} %')
            recu[cle.pk] += part
    for cle in cles:
        cle.montant = recu[cle.pk]
        cle.save()
    rep.statut, rep.montant = 'REPARTIE', sum(recu.values(), ZERO)
    rep.save()
    return rep.montant


@transaction.atomic
def repartir(mois, user=None):
    """Routine de répartition : les charges indirectes du mois quittent leur centre pour les centres consommateurs.

    Elle se relance à volonté : la répartition précédente du mois est remplacée. Retourne le montant réparti.
    """
    mois = mois.replace(day=1)
    reparti = ZERO
    for rep in Repartition.objects.filter(mois=mois).select_related('charge'):
        reparti += _repartir(rep)
        journaliser(user, rep, 'Répartition', montant_affiche(rep.montant))
    return reparti


def mois_a_repartir():
    """Mois proposé à l'ouverture de l'écran : le plus ancien dont la répartition reste à passer, sinon le dernier saisi."""
    en_attente = Repartition.objects.exclude(statut='REPARTIE').order_by('mois').first()
    if en_attente:
        return en_attente.mois
    derniere = UniteOeuvre.objects.order_by('-date').first()
    return (derniere.date if derniere else timezone.localdate()).replace(day=1)


def etat_repartition(mois):
    """Situation du mois, par charge indirecte : montant restant à répartir, clés, statut."""
    mois = mois.replace(day=1)
    reps = {r.charge_id: r for r in Repartition.objects.filter(mois=mois).prefetch_related('cles__centre')}
    etat = []
    for charge in CentreCout.objects.filter(type='INDIRECT').order_by('code'):
        rep = reps.get(charge.pk)
        comptes = _a_repartir(charge, mois)
        brut = sum((m for _, m in comptes), ZERO)
        reste = total(EcritureAnalytique.objects.filter(centre_cout=charge, date__range=(mois, fin_de_mois(mois))))
        if not rep and not brut:
            continue
        statut = rep.statut if rep else 'SANS_UNITES'
        if rep and rep.statut == 'REPARTIE' and reste:
            statut = 'A_RELANCER'                         # des charges sont arrivées depuis la dernière répartition
        etat.append({'charge': charge, 'repartition': rep, 'comptes': comptes, 'charges': brut, 'a_repartir': reste,
                     'cles': list(rep.cles.all()) if rep else [], 'statut': statut})
    return etat


@receiver(imputation_corrigee)
def _relancer_repartitions(sender, ecriture, centres, user=None, **kwargs):
    """Une correction qui touche une charge indirecte déjà répartie relance sa répartition du mois (§ 9.1.3)."""
    indirects = [c for c in centres if c.type == 'INDIRECT']
    for rep in Repartition.objects.filter(mois=ecriture.date.replace(day=1), charge__in=indirects, statut='REPARTIE'):
        _repartir(rep)


# ---------------------------------------------------------------- Compte de résultat de gestion (§ 9.4.1)

# Présentation par activité : (code, libellé, sous-total ?). Chaque ligne est une contribution au résultat.
LIGNES_RESULTAT = [
    ('CA', 'Chiffre d\'affaires', False), ('ACHAT_FDT', 'Coût d\'achat FDT', False), ('USINAGE', 'Coût d\'usinage', False),
    ('STOCK_PF', 'Variation du stock de produits finis', False), ('MARGE_PRODUCTION', 'Marge sur coût de production', True),
    ('MISE_A_FOB', 'Frais de mise à FOB', False), ('MARGE_FOB', 'Marge sur coût de revient FOB', True),
    ('FRAIS_VENTE', 'Autres frais sur vente', False), ('ADMINISTRATIF', 'Frais administratifs', False),
    ('RESULTAT', 'Résultat de gestion', True)]


def journal(debut, fin, **axes):
    """Écritures analytiques d'une période, filtrées sur les axes renseignés (campagne, usine, zone, grade)."""
    return EcritureAnalytique.objects.filter(date__range=(debut, fin), **{axe: v for axe, v in axes.items() if v})


def sous_totaux(contributions):
    """Complète les contributions par rubrique (produit positif, charge négative) par les marges en cascade."""
    r = {code: contributions.get(code) or ZERO for code, _ in RUBRIQUES}
    r['MARGE_PRODUCTION'] = r['CA'] + r['ACHAT_FDT'] + r['USINAGE'] + r['STOCK_PF']
    r['MARGE_FOB'] = r['MARGE_PRODUCTION'] + r['MISE_A_FOB']
    r['RESULTAT'] = r['MARGE_FOB'] + r['FRAIS_VENTE'] + r['ADMINISTRATIF']
    return r


def realise(debut, fin, **axes):
    lignes = journal(debut, fin, **axes).exclude(activite='').values_list('activite').annotate(t=Sum('montant'))
    return sous_totaux({activite: -exact(montant) for activite, montant in lignes})


sous_totaux_periode = realise          # contributions d'une période, marges comprises


def compte_de_resultat(annee, mois, **axes):
    """P&L de gestion du mois et en cumul depuis janvier, comparé à l'exercice précédent (et au budget de référence)."""
    def periodes(a):
        fin = fin_de_mois(date(a, mois, 1))
        return (date(a, mois, 1), fin), (date(a, 1, 1), fin)
    (m, cumul), (m_n1, cumul_n1) = periodes(annee), periodes(annee - 1)
    colonnes = {'mois': realise(*m, **axes), 'cumul': realise(*cumul, **axes), 'mois_n1': realise(*m_n1, **axes),
                'cumul_n1': realise(*cumul_n1, **axes)}
    budget = budget_de_reference(annee)
    if budget:
        colonnes.update(budget_mois=prevu(budget, mois, mois, **axes), budget_cumul=prevu(budget, 1, mois, **axes))
    return [{'code': code, 'libelle': libelle, 'sous_total': sous_total, 'budget_mois': None, 'budget_cumul': None,
             **{c: v[code] for c, v in colonnes.items()}} for code, libelle, sous_total in LIGNES_RESULTAT]


# ---------------------------------------------------------------- Cascade du coût de revient (§ 9.1.3)

def par_kg(montant, kg):
    return (montant / kg).quantize(CENT) if kg else None


def somme(*valeurs):
    """Somme qui reste indéterminée dès qu'un de ses termes l'est."""
    return None if any(v is None for v in valeurs) else sum(valeurs, ZERO)


def cascade(debut, fin, grade=None, **axes):
    """Coûts unitaires en cascade, dans la devise de la société par kilo : matière + usinage (par kilo produit), mise à
    FOB = coût de revient FOB, puis frais de vente et de structure (par kilo vendu) = coût complet, rapproché du prix de
    vente moyen.

    Par grade : la matière et l'usinage sont des coûts conjoints (même coût au kilo pour tous les grades) ; les frais en
    aval portant un grade lui sont propres, les autres se partagent au prorata des kilos vendus.
    """
    j = journal(debut, fin, **axes)
    ventes = j.filter(activite='CA')
    kg_vendus_tous = total(ventes, 'quantite')
    ventes = ventes.filter(grade=grade) if grade else ventes
    c = {'grade': grade, 'kg_fdt': total(j.filter(origine='CONSO_FDT', activite='ACHAT_FDT'), 'quantite'),
         'kg_produits': total(j.filter(origine='ENTREE_PF', activite='STOCK_PF'), 'quantite'),
         'kg_vendus': total(ventes, 'quantite'), 'chiffre_affaires': -total(ventes)}
    for cle, activite in (('matiere', 'ACHAT_FDT'), ('usinage', 'USINAGE')):
        c[cle] = par_kg(total(j.filter(activite=activite)), c['kg_produits'])
    for cle, activite in (('mise_a_fob', 'MISE_A_FOB'), ('frais_vente', 'FRAIS_VENTE'), ('administratif', 'ADMINISTRATIF')):
        lignes = j.filter(activite=activite)
        if grade:
            c[cle] = somme(par_kg(total(lignes.filter(grade=grade)), c['kg_vendus']),
                           par_kg(total(lignes.filter(grade__isnull=True)), kg_vendus_tous))
        else:
            c[cle] = par_kg(total(lignes), c['kg_vendus'])
    # Sans production valorisée (ordres de fabrication non clôturés), le rendement ne se calcule pas encore.
    c['rendement'] = (c['kg_produits'] * 100 / c['kg_fdt']).quantize(CENT) if c['kg_fdt'] and c['kg_produits'] else None
    c['cout_production'] = somme(c['matiere'], c['usinage'])
    c['cout_fob'] = somme(c['cout_production'], c['mise_a_fob'])
    c['cout_commercial'] = somme(c['cout_fob'], c['frais_vente'])
    c['cout_complet'] = somme(c['cout_commercial'], c['administratif'])
    c['prix_vente'] = par_kg(c['chiffre_affaires'], c['kg_vendus'])
    c['marge'] = None if c['prix_vente'] is None or c['cout_complet'] is None else c['prix_vente'] - c['cout_complet']
    c['taux_marge'] = (c['marge'] * 100 / c['prix_vente']).quantize(CENT) if c['marge'] is not None and c['prix_vente'] else None
    c['marge_totale'] = None if c['marge'] is None else arrondi(c['marge'] * c['kg_vendus'])
    return c


def grades():
    return list(Article.objects.filter(categorie__in=('PF', 'DECLASSE')).order_by('code'))


def evolution(annee, **axes):
    """Coûts unitaires de chacun des douze mois de l'année."""
    return [cascade(date(annee, m, 1), fin_de_mois(date(annee, m, 1)), **axes) for m in range(1, 13)]


def par_site(debut, fin, **axes):
    """Contribution de chaque site : tonnages, rendement, coûts de production au kilo, marge sur coût de production."""
    axes.pop('usine', None)
    sites = []
    for usine in Usine.objects.order_by('code'):
        c = cascade(debut, fin, usine=usine, **axes)
        c.update(usine=usine, marge_production=realise(debut, fin, usine=usine, **axes)['MARGE_PRODUCTION'])
        sites.append(c)
    return sites


def achats_par_zone(debut, fin, **axes):
    """Coût d'achat du fond de tasse et frais amont par bassin de collecte."""
    axes.pop('zone', None)
    j = journal(debut, fin, **axes)
    zones = []
    for zone in ZoneCollecte.objects.filter(pk__in=j.filter(zone__isnull=False).values('zone')).order_by('libelle'):
        recu = j.filter(zone=zone, origine__in=('RECEPTION_FDT', 'PRIME_FDT'))
        z = {'zone': zone, 'kg': total(recu, 'quantite'), 'achats': total(recu),
             'frais': total(j.filter(zone=zone, activite='ACHAT_FDT'))}
        z.update(prix_kg=par_kg(z['achats'], z['kg']), cout_kg=par_kg(z['achats'] + z['frais'], z['kg']))
        zones.append(z)
    return zones


# ---------------------------------------------------------------- Budget : couches, maquette, import (§ 9.2)

AXES_BUDGET = ('grade', 'usine', 'zone')            # axes croisés portés par le budget (la campagne suit l'exercice)
CLE_BUDGET = ('centre_cout_id', 'compte_id', 'activite', 'grade_id', 'usine_id', 'zone_id', 'mois')
COLONNES_BUDGET = ['Centre budgétaire', 'Compte général', 'Activité', 'Grade', 'Usine', 'Zone de collecte', 'Libellé',
                   'Quantité', 'Prix unitaire'] + MOIS
TOLERANCE_ARRONDI = Decimal(12)                    # un franc par mois


def _consolider(budget):
    budget.lignes.all().delete()
    groupes = budget.details.values(*CLE_BUDGET).annotate(q=Sum('quantite'), m=Sum('montant')).order_by()
    LigneBudget.objects.bulk_create([LigneBudget(budget=budget, quantite=g.pop('q'), montant=g.pop('m'), **g) for g in groupes])
    Budget.objects.filter(pk=budget.pk).update(a_consolider=False)
    budget.a_consolider = False


@transaction.atomic
def consolider(budget, user=None, data=None):
    """Routine de consolidation : agrège les détails par clé et par mois. Elle se relance à tout moment."""
    budget.verifier_modifiable()
    _consolider(budget)
    return f'Budget consolidé : {budget.lignes.count()} ligne(s) pour {budget.details.count()} écriture(s) de détail.'


def details_de(ligne):
    """Zoom d'un montant consolidé sur les écritures de détail qui le composent."""
    return ligne.budget.details.filter(**ligne.cle())


def ecritures_d_origine(detail):
    """Écritures analytiques à l'origine d'une ligne de maquette (traçabilité § 9.2.4)."""
    if detail.source != 'MAQUETTE' or not detail.annee_source:
        return EcritureAnalytique.objects.none()
    cle = {axe: getattr(detail, axe) for axe in ('centre_cout', 'compte', 'activite', 'grade', 'usine', 'zone', 'article')}
    return EcritureAnalytique.objects.filter(date__year=detail.annee_source, date__month=detail.mois, **cle)


@transaction.atomic
def generer_maquette(budget, user=None, data=None):
    """Maquette de budget : les réalisés analytiques d'un exercice, projetés par centre × compte × axes × mois.

    Relancée, elle remplace la maquette précédente (du centre choisi, ou de tous). Une évolution en % s'applique aux
    montants et donc aux prix unitaires, les quantités restant celles du réalisé.
    """
    budget.verifier_modifiable()
    data = data or {}
    annee = int(data.get('annee_source') or budget.annee - 1)
    coefficient = 1 + (nombre(data['evolution']) if data.get('evolution') else ZERO) / 100
    source = EcritureAnalytique.objects.filter(date__year=annee, compte__nature__in=RESULTAT).exclude(activite='')
    anciennes = budget.details.filter(source='MAQUETTE')
    if data.get('centre'):
        source, anciennes = source.filter(centre_cout_id=data['centre']), anciennes.filter(centre_cout_id=data['centre'])
    anciennes.delete()
    groupes = source.values('centre_cout_id', 'compte_id', 'compte__nature', 'compte__libelle', 'activite', 'grade_id',
                            'usine_id', 'zone_id', 'article_id', 'date__month') \
        .annotate(q=Sum('quantite'), m=Sum('montant')).order_by()
    lignes = []
    for g in groupes:
        montant = ((-g['m'] if g['compte__nature'] == 'PRODUIT' else g['m']) * coefficient).quantize(CENT)
        # La variation de stock cumule entrées et sorties : ses quantités ne font pas un prix unitaire.
        quantite = ZERO if g['activite'] == 'STOCK_PF' else g['q']
        if not montant:
            continue
        lignes.append(LigneBudgetDetail(
            budget=budget, centre_cout_id=g['centre_cout_id'], compte_id=g['compte_id'], activite=g['activite'],
            grade_id=g['grade_id'], usine_id=g['usine_id'], zone_id=g['zone_id'], article_id=g['article_id'],
            mois=g['date__month'], libelle=f'Réalisé {annee} — {g["compte__libelle"]}'[:200], quantite=quantite,
            prix_unitaire=(montant / quantite).quantize(Decimal('0.0001')) if quantite else ZERO, montant=montant,
            source='MAQUETTE', annee_source=annee))
    LigneBudgetDetail.objects.bulk_create(lignes)
    _consolider(budget)
    journaliser(user, budget, 'Maquette', f'{len(lignes)} ligne(s) depuis les réalisés {annee}')
    return f'Maquette générée : {len(lignes)} ligne(s) de détail reprises des réalisés {annee}.'


def _cellule(valeur):
    """Texte d'une cellule Excel ; un numéro de compte saisi comme nombre redevient un texte sans décimale."""
    if isinstance(valeur, float) and valeur.is_integer():
        valeur = int(valeur)
    return '' if valeur is None else str(valeur).strip()


def _reference(table, valeur, quoi):
    if not valeur:
        return None
    if valeur.upper() not in table:
        raise ErreurMetier(f'{quoi} inconnu(e) : « {valeur} »')
    return table[valeur.upper()]


@transaction.atomic
def importer_budget(budget, fichier, user=None, remplacer=True):
    """Bouton « Importer les budgets » (§ 9.2.1) : une ligne par clé, douze colonnes mensuelles.

    Contrôles : existence du compte, du centre et des axes au référentiel, cohérence de l'activité, équilibre
    quantité × prix unitaire = montant (écart d'arrondi signalé), doublons de clé fusionnés ou rejetés selon le
    paramétrage. Les lignes valides sont importées ; le bilan liste les rejets et les alertes par numéro de ligne.
    """
    budget.verifier_modifiable()
    try:
        feuille = openpyxl.load_workbook(fichier, data_only=True, read_only=True).active
        lignes = list(feuille.iter_rows(values_only=True))
    except Exception:
        raise ErreurMetier('Le fichier n\'est pas un classeur Excel (.xlsx) lisible.')
    if not lignes or [_cellule(c) for c in lignes[0][:len(COLONNES_BUDGET)]] != COLONNES_BUDGET:
        raise ErreurMetier('Les colonnes ne sont pas celles du modèle d\'import : ' + ', '.join(COLONNES_BUDGET[:9])
                           + ', puis les douze mois.')
    comptes = {c.numero.upper(): c for c in Compte.objects.all()}
    centres = {c.code.upper(): c for c in CentreCout.objects.all()}
    articles = {a.code.upper(): a for a in grades()}
    usines = {u.code.upper(): u for u in Usine.objects.all()}
    zones = {z.code.upper(): z for z in ZoneCollecte.objects.all()}
    activites = {**{code: code for code, _ in RUBRIQUES}, **{lib.upper(): code for code, lib in RUBRIQUES}}
    fusionner = param_texte('BUDGET_DOUBLONS').upper() != 'REJETER'
    bilan = {'lignes': 0, 'rejets': [], 'alertes': []}
    details, vues = [], {}
    for n, ligne in enumerate(lignes[1:], start=2):
        cellules = (list(ligne) + [None] * len(COLONNES_BUDGET))[:len(COLONNES_BUDGET)]
        if all(c in (None, '') for c in cellules):
            continue
        try:
            centre = _reference(centres, _cellule(cellules[0]), 'Centre budgétaire')
            compte = _reference(comptes, _cellule(cellules[1]), 'Compte général')
            if compte is None:
                raise ErreurMetier('Compte général manquant')
            activite = _reference(activites, _cellule(cellules[2]), 'Activité') or ''
            modele = LigneBudgetDetail(
                budget=budget, centre_cout=centre, compte=compte, activite=activite,
                grade=_reference(articles, _cellule(cellules[3]), 'Grade'), usine=_reference(usines, _cellule(cellules[4]), 'Usine'),
                zone=_reference(zones, _cellule(cellules[5]), 'Zone de collecte'), mois=1)
            try:
                modele.normaliser()                              # centre principal, activité cohérente
            except Exception as e:
                raise ErreurMetier(' '.join(getattr(e, 'messages', [str(e)])))
            quantite, prix = (nombre(c) if c not in (None, '') else ZERO for c in cellules[7:9])
            mois = [nombre(c) if c not in (None, '') else ZERO for c in cellules[9:21]]
            annuel = sum(mois, ZERO)
            if not annuel:
                raise ErreurMetier('Aucun montant mensuel')
            if quantite and prix:
                ecart = (quantite * prix - annuel).quantize(CENT)
                if abs(ecart) > TOLERANCE_ARRONDI:
                    raise ErreurMetier(f'Quantité × prix unitaire = {quantite * prix:.2f}, différent du total des mois '
                                       f'({annuel:.2f})')
                if ecart:
                    bilan['alertes'].append((n, f'Écart d\'arrondi de {ecart} entre quantité × prix unitaire et le total'))
            cle = tuple(getattr(modele, f'{axe}_id', None) or getattr(modele, axe, None) for axe in
                        ('centre_cout', 'compte', 'activite', 'grade', 'usine', 'zone'))
            if cle in vues:
                if not fusionner:
                    raise ErreurMetier(f'Doublon de la ligne {vues[cle]} (même centre, compte et axes)')
                bilan['alertes'].append((n, f'Doublon de la ligne {vues[cle]} : fusionné à la consolidation'))
            vues.setdefault(cle, n)
        except ErreurMetier as e:
            bilan['rejets'].append((n, e.messages[0]))
            continue
        libelle = _cellule(cellules[6]) or compte.libelle
        for m, montant in enumerate(mois, start=1):
            if not montant:
                continue
            q = (quantite * montant / annuel).quantize(Decimal('0.001')) if quantite else ZERO
            details.append(LigneBudgetDetail(
                budget=budget, centre_cout=centre, compte=compte, activite=modele.activite, grade=modele.grade,
                usine=modele.usine, zone=modele.zone, mois=m, libelle=libelle[:200], quantite=q, montant=montant,
                prix_unitaire=(prix or (montant / q if q else ZERO)).quantize(Decimal('0.0001')), source='IMPORT'))
        bilan['lignes'] += 1
    if remplacer:
        budget.details.filter(source='IMPORT').delete()
    LigneBudgetDetail.objects.bulk_create(details)
    _consolider(budget)
    journaliser(user, budget, 'Import Excel', f'{bilan["lignes"]} ligne(s), {len(bilan["rejets"])} rejet(s)')
    return bilan


def exporter_budget(budget=None):
    """Classeur au format du modèle d'import : la maquette à transmettre aux responsables, ou un modèle vide."""
    wb = openpyxl.Workbook()
    feuille = wb.active
    feuille.title = 'Budget'
    feuille.append(COLONNES_BUDGET)
    groupes = {}
    for d in (budget.details.select_related('centre_cout', 'compte', 'grade', 'usine', 'zone') if budget else []):
        cle = (d.centre_cout, d.compte, d.activite, d.grade, d.usine, d.zone)
        g = groupes.setdefault(cle, {'libelle': d.libelle, 'quantite': ZERO, 'mois': [ZERO] * 12})
        g['quantite'] += d.quantite
        g['mois'][d.mois - 1] += d.montant
    for (centre, compte, activite, grade, usine, zone), g in groupes.items():
        annuel = sum(g['mois'], ZERO)
        feuille.append([centre.code if centre else '', compte.numero, activite, grade.code if grade else '',
                        usine.code if usine else '', zone.code if zone else '', g['libelle'],
                        float(g['quantite']) if g['quantite'] else None,
                        float(annuel / g['quantite']) if g['quantite'] else None] + [float(m) for m in g['mois']])
    for lettre, largeur in zip('ABCDEFG', (18, 16, 16, 10, 8, 16, 42)):
        feuille.column_dimensions[lettre].width = largeur
    aide = wb.create_sheet('Mode d\'emploi')
    for texte in ('Une ligne par centre budgétaire × compte général × activité × axes croisés ; un montant par mois.',
                  'Centre budgétaire : code d\'un centre de coûts principal (facultatif).',
                  'Compte général : numéro du plan comptable (obligatoire). Un compte de classe 2 décrit un investissement.',
                  'Activité : ' + ', '.join(code for code, _ in RUBRIQUES) + ' — vide : celle du centre, à défaut du compte.',
                  'Grade, usine, zone de collecte : codes du référentiel (facultatifs).',
                  'Quantité (annuelle) et prix unitaire : facultatifs ; s\'ils sont saisis, quantité × prix = total des mois.',
                  'Charges, produits et investissements se saisissent en positif.'):
        aide.append([texte])
    sortie = io.BytesIO()
    wb.save(sortie)
    return sortie.getvalue()


# ---------------------------------------------------------------- Budget : circuit de validation (§ 9.2.1)

@transaction.atomic
def soumettre_budget(budget, user=None, data=None):
    """Consolidation par la finance, puis présentation au comité de direction."""
    budget.verifier_modifiable()
    if not budget.details.exists():
        raise ErreurMetier('Ce budget ne contient aucune ligne : générez la maquette, importez-le ou saisissez-le.')
    _consolider(budget)
    budget.statut, budget.motif_rejet = 'SOUMIS', ''
    budget.save()
    journaliser(user, budget, 'Consolidation et soumission')


def valider_codir(budget, user=None, data=None):
    if budget.statut != 'SOUMIS':
        raise ErreurMetier('Seul un budget consolidé et soumis passe en comité de direction.')
    budget.statut = 'VALIDE_CODIR'
    budget.save()
    journaliser(user, budget, 'Validation en comité de direction')


@transaction.atomic
def valider_budget(budget, user=None, data=None):
    """Validation par le conseil d'administration : le budget est verrouillé et, sauf simulation, devient la référence."""
    if budget.statut != 'VALIDE_CODIR':
        raise ErreurMetier('Le budget doit d\'abord être validé en comité de direction.')
    budget.statut, budget.date_validation, budget.valide_par = 'VALIDE', timezone.localdate(), user
    if budget.type != 'SIMULATION':
        Budget.objects.filter(annee=budget.annee, reference=True).update(reference=False)
        budget.reference = True
    budget.save()
    journaliser(user, budget, 'Validation par le conseil d\'administration', 'Budget verrouillé')
    return f'Budget {budget.numero} validé et verrouillé' + (' : il fait référence pour le suivi.' if budget.reference else '.')


def rejeter_budget(budget, user=None, data=None):
    if budget.statut not in ('SOUMIS', 'VALIDE_CODIR'):
        raise ErreurMetier('Seul un budget en cours de validation peut être renvoyé en préparation.')
    motif = ((data or {}).get('motif') or '').strip()
    if not motif:
        raise ErreurMetier('Indiquez le motif du renvoi (arbitrage demandé).')
    budget.statut, budget.motif_rejet = 'BROUILLON', motif[:250]
    budget.save()
    journaliser(user, budget, 'Renvoi en préparation', motif)


@transaction.atomic
def reviser_budget(budget, user=None, data=None):
    """Le budget validé ne se modifie pas : la révision est une nouvelle version, qui suit à son tour le circuit."""
    if budget.statut != 'VALIDE':
        raise ErreurMetier('Seul un budget validé se révise ; un budget en préparation se modifie directement.')
    n = Budget.objects.filter(annee=budget.annee, type='REVISE').count() + 1
    revision = Budget.objects.create(annee=budget.annee, libelle=f'{budget.libelle} — révision {n}'[:120], type='REVISE',
                                     note_cadrage=budget.note_cadrage, revision_de=budget)
    copies = []
    for d in budget.details.all():
        d.pk, d.budget = None, revision
        copies.append(d)
    LigneBudgetDetail.objects.bulk_create(copies)
    _consolider(revision)
    journaliser(user, budget, 'Révision', f'Nouvelle version {revision.numero}')
    return f'Version {revision.numero} créée à partir de {budget.numero} : ajustez-la puis soumettez-la à validation.'


def budget_de_reference(annee):
    return Budget.objects.filter(annee=annee, reference=True).first()


# ---------------------------------------------------------------- Suivi budget / réalisé, analyse des écarts (§ 9.2.6)

COUTS = tuple(code for code, _ in ACTIVITES)


def _axes_budget(axes):
    return {axe: v for axe, v in axes.items() if axe in AXES_BUDGET and v}


def _convention(nature, montant):
    """Un budget se saisit en positif : dans la convention analytique, un produit est négatif."""
    return -montant if nature == 'PRODUIT' else montant


def prevu(budget, mois_debut, mois_fin, **axes):
    """Budget consolidé par rubrique, en contributions au résultat (comme `realise`)."""
    lignes = budget.lignes.filter(mois__range=(mois_debut, mois_fin), **_axes_budget(axes)).exclude(activite='') \
        .values_list('activite', 'compte__nature').annotate(t=Sum('montant')).order_by()
    contributions = {}
    for activite, nature, montant in lignes:
        contributions[activite] = contributions.get(activite, ZERO) - _convention(nature, exact(montant))
    return sous_totaux(contributions)


def _par_cle(budget, mois_debut, mois_fin, *cle, **axes):
    """Budget et réalisé (convention analytique) par clé : {clé: [quantité budget, montant budget, quantité, montant]}."""
    debut, fin = date(budget.annee, mois_debut, 1), fin_de_mois(date(budget.annee, mois_fin, 1))
    par_cle = {}
    for *k, nature, q, m in budget.lignes.filter(mois__range=(mois_debut, mois_fin), **_axes_budget(axes)).exclude(activite='') \
            .values_list(*cle, 'compte__nature').annotate(q=Sum('quantite'), m=Sum('montant')).order_by():
        v = par_cle.setdefault(tuple(k), [ZERO] * 4)
        v[0], v[1] = v[0] + exact(q, 'quantite'), v[1] + _convention(nature, exact(m))
    for *k, q, m in journal(debut, fin, **_axes_budget(axes)).exclude(activite='') \
            .values_list(*cle).annotate(q=Sum('quantite'), m=Sum('montant')).order_by():
        v = par_cle.setdefault(tuple(k), [ZERO] * 4)
        v[2], v[3] = v[2] + exact(q, 'quantite'), v[3] + exact(m)
    return par_cle


def _decomposer(qb, mb, qr, mr):
    """Écart sur quantité (au prix budgété) et écart sur prix (sur la quantité réelle), quand les deux sont quantifiés."""
    if not qb or not qr or qb < 0 or qr < 0:
        return None, None
    quantite = ((qr - qb) * mb / qb).quantize(CENT)
    return quantite, mr - mb - quantite


def suivi_budget(budget, mois_debut, mois_fin, **axes):
    """Budget, réalisé et écart par activité sur une plage de mois, en montants naturels (charges et produits positifs).

    L'écart d'une activité est décomposé en écart sur quantité et écart sur prix à partir de ses comptes et grades
    budgétés en quantité ; le reste de l'écart n'est pas décomposable.
    """
    lignes = {code: {'code': code, 'libelle': libelle, 'sous_total': sous_total, 'ecart_quantite': ZERO, 'ecart_prix': ZERO}
              for code, libelle, sous_total in LIGNES_RESULTAT}
    budgets, realises = prevu(budget, mois_debut, mois_fin, **axes), \
        realise(date(budget.annee, mois_debut, 1), fin_de_mois(date(budget.annee, mois_fin, 1)), **_axes_budget(axes))
    for (activite, compte, grade), (qb, mb, qr, mr) in _par_cle(budget, mois_debut, mois_fin, 'activite', 'compte', 'grade',
                                                                 **axes).items():
        signe = 1 if activite in COUTS else -1
        quantite, prix = _decomposer(qb, signe * mb, qr, signe * mr)
        if quantite is not None:
            lignes[activite]['ecart_quantite'] += quantite
            lignes[activite]['ecart_prix'] += prix
    for code, l in lignes.items():
        cout = code in COUTS
        l['budget'], l['realise'] = (-budgets[code], -realises[code]) if cout else (budgets[code], realises[code])
        l['ecart'] = l['realise'] - l['budget']
        l['taux'] = (l['ecart'] * 100 / abs(l['budget'])).quantize(CENT) if l['budget'] else None
        l['favorable'] = l['ecart'] <= 0 if cout else l['ecart'] >= 0
        l['cout'] = cout
    return list(lignes.values())


def suivi_detail(budget, rubrique, mois_debut, mois_fin, **axes):
    """Zoom d'une activité : budget et réalisé par compte général et centre budgétaire."""
    signe = 1 if rubrique in COUTS else -1
    lignes = []
    for (activite, compte, centre), (qb, mb, qr, mr) in _par_cle(budget, mois_debut, mois_fin, 'activite', 'compte',
                                                                  'centre_cout', **axes).items():
        if activite != rubrique:
            continue
        quantite, prix = _decomposer(qb, signe * mb, qr, signe * mr)
        lignes.append({'compte': Compte.objects.get(pk=compte), 'centre': CentreCout.objects.filter(pk=centre).first(),
                       'budget': signe * mb, 'realise': signe * mr, 'ecart': signe * (mr - mb), 'quantite_budget': qb,
                       'quantite': qr, 'ecart_quantite': quantite, 'ecart_prix': prix,
                       'favorable': (mr - mb <= 0)})
    return sorted(lignes, key=lambda l: (l['compte'].numero, l['centre'].code if l['centre'] else ''))


def ecart_budgetaire_global(budget, mois_debut, mois_fin, **axes):
    """Indicateur § 9.3 : (réalisé − budget) / budget, en %, sur l'ensemble des charges des cinq activités."""
    suivi = [l for l in suivi_budget(budget, mois_debut, mois_fin, **axes) if l['cout']]
    prevues = sum((l['budget'] for l in suivi), ZERO)
    return (sum((l['ecart'] for l in suivi), ZERO) * 100 / prevues).quantize(CENT) if prevues else None


# ---------------------------------------------------------------- Bons à budgétiser CAPEX (§ 9.2.3)

@transaction.atomic
def planifier_capex(budget, user=None, data=None):
    """Après la validation du budget : un bon à budgétiser par investissement prévu. Retourne le nombre de bons créés."""
    if budget.statut != 'VALIDE':
        raise ErreurMetier('Les bons à budgétiser se planifient une fois le budget validé.')
    investissements = budget.details.filter(compte__nature='BILAN').values('compte_id', 'usine_id', 'libelle', 'compte__libelle') \
        .annotate(dotation=Sum('montant'), premier=Min('mois')).order_by('premier')
    crees = 0
    for i in investissements:
        if BonCapex.objects.filter(budget=budget, compte_id=i['compte_id'], libelle=i['libelle']).exists():
            continue
        BonCapex.objects.create(budget=budget, libelle=i['libelle'], nature=i['compte__libelle'], compte_id=i['compte_id'],
                                usine_id=i['usine_id'], dotation=i['dotation'], periode=date(budget.annee, i['premier'], 1))
        crees += 1
    return crees


def approuver_capex(bon, user=None, data=None):
    if bon.statut != 'BROUILLON':
        raise ErreurMetier('Ce bon est déjà approuvé.')
    bon.full_clean()
    bon.statut = 'APPROUVE'
    bon.save()
    journaliser(user, bon, 'Approbation', f'Dotation {bon.dotation}')


def cloturer_capex(bon, user=None, data=None):
    if bon.statut != 'APPROUVE':
        raise ErreurMetier('Seul un bon en exécution se clôture.')
    bon.statut = 'CLOTURE'
    bon.save()
    journaliser(user, bon, 'Clôture', f'Engagé {bon.engage()}, réalisé {bon.realise()}')


# ---------------------------------------------------------------- Coûts standards et écarts sur coûts (§ 9.5.1)

# (code, libellé, valeur de la cascade et du standard, volume auquel s'applique l'écart unitaire)
LIGNES_COUT = [('ACHAT_FDT', 'Matière — coût d\'achat FDT', 'matiere', 'kg_produits'),
               ('USINAGE', 'Coût d\'usinage', 'usinage', 'kg_produits'),
               ('COUT_PRODUCTION', 'Coût de production', 'cout_production', None),
               ('MISE_A_FOB', 'Frais de mise à FOB', 'mise_a_fob', 'kg_vendus'),
               ('COUT_FOB', 'Coût de revient FOB', 'cout_fob', None),
               ('FRAIS_VENTE', 'Autres frais sur vente', 'frais_vente', 'kg_vendus'),
               ('COUT_COMMERCIAL', 'Coût commercial', 'cout_commercial', None),
               ('ADMINISTRATIF', 'Frais administratifs', 'administratif', 'kg_vendus'),
               ('COUT_COMPLET', 'Coût complet', 'cout_complet', None)]


def standard_de(d, campagne=None):
    """Coûts standards de la campagne choisie, à défaut de celle qui contient la date."""
    return CoutStandard.objects.filter(campagne=campagne or campagne_du(d)).first()


def _du_standard(standard, cle):
    valeur = getattr(standard, cle, None)
    return valeur() if callable(valeur) else valeur


def _matiere(standard, kg_fdt, kg_produits, cout):
    """Écart matière décomposé : prix d'achat du fond de tasse, puis quantité consommée (rendement)."""
    if not standard or not kg_fdt:
        return None, None
    prix = arrondi((cout / kg_fdt - standard.prix_fdt) * kg_fdt)
    quantite = arrondi((kg_fdt - kg_produits * 100 / standard.rendement) * standard.prix_fdt)
    return prix, quantite


def ecarts_standard(debut, fin, **axes):
    """Coût réel et coût standard par activité, par kilo ; l'écart total s'obtient sur le volume de la période."""
    c, standard = cascade(debut, fin, **axes), standard_de(debut, axes.get('campagne'))
    lignes = []
    for code, libelle, cle, volume in LIGNES_COUT:
        l = {'code': code, 'libelle': libelle, 'standard': _du_standard(standard, cle), 'reel': c[cle], 'total': volume is None,
             'volume': c[volume] if volume else None, 'ecart_unitaire': None, 'ecart': None, 'favorable': None}
        if l['standard'] is not None and l['reel'] is not None:
            l['ecart_unitaire'] = l['reel'] - l['standard']
            l['favorable'] = l['ecart_unitaire'] <= 0
            if volume:
                l['ecart'] = arrondi(l['ecart_unitaire'] * c[volume])
        lignes.append(l)
    matiere = lignes[0]
    matiere['ecart_prix'], matiere['ecart_quantite'] = _matiere(
        standard, c['kg_fdt'], c['kg_produits'], total(journal(debut, fin, **axes).filter(activite='ACHAT_FDT')))
    return lignes


def ecarts_par_of(debut, fin, **axes):
    """Écart matière de chaque ordre de fabrication clôturé sur la période : prix du fond de tasse et rendement."""
    from production.models import OFProduction
    clotures = journal(debut, fin, **axes).filter(origine='ENTREE_PF').values_list('piece', flat=True).distinct()
    lignes = []
    for of in OFProduction.objects.filter(numero__in=list(clotures)).order_by('numero'):
        pieces = list(of.colis.values_list('numero_serie', flat=True)) + [of.numero]
        kg_fdt = total(EcritureAnalytique.objects.filter(origine='CONSO_FDT', activite='ACHAT_FDT', piece__in=pieces), 'quantite')
        kg_produits, standard = of.tsr_produit(), standard_de(of.date)
        prix, quantite = _matiere(standard, kg_fdt, kg_produits, of.cout_matiere)
        lignes.append({'of': of, 'kg_fdt': kg_fdt, 'kg_produits': kg_produits, 'matiere': of.cout_matiere,
                       'rendement': (kg_produits * 100 / kg_fdt).quantize(CENT) if kg_fdt else None,
                       'prix_fdt': par_kg(of.cout_matiere, kg_fdt), 'ecart_prix': prix, 'ecart_quantite': quantite,
                       'ecart': None if prix is None else prix + quantite})
    return lignes


# ---------------------------------------------------------------- Trésorerie (§ 9.3, 9.4.2)

def tresorerie_nette(d):
    """Position consolidée dans la devise de la société à une date : soldes initiaux des comptes tenus dans cette devise
    et contre-valeur des mouvements."""
    initial = total(CompteTresorerie.objects.filter(devise=code_devise_societe()), 'solde_initial')
    return initial + total(MouvementTresorerie.objects.filter(date__lte=d), 'contre_valeur')


def couverture(d, jours=90):
    """Nombre de jours de décaissements (au rythme moyen des 90 derniers jours) que couvre la trésorerie nette."""
    sorties = -total(MouvementTresorerie.objects.filter(date__range=(d - timedelta(days=jours - 1), d), contre_valeur__lt=0),
                     'contre_valeur')
    return (tresorerie_nette(d) * jours / sorties).quantize(Decimal('1')) if sorties else None


def tresorerie_glissante(aujourdhui=None, passees=4, prevues=13):
    """Tableau de trésorerie par semaine : le réalisé des dernières semaines, puis treize semaines de prévisionnel.

    Le prévisionnel reprend les échéances engagées du planning de trésorerie (factures, réceptions à facturer,
    échéances saisies) ; une alerte signale toute semaine dont le solde passe sous le seuil de sécurité.
    """
    from compta import services as cs
    aujourdhui = aujourdhui or timezone.localdate()
    lundi = aujourdhui - timedelta(days=aujourdhui.weekday())
    semaines = [{'debut': lundi + timedelta(weeks=i), 'fin': lundi + timedelta(weeks=i, days=6), 'realise': i < 0}
                for i in range(-passees, prevues)]
    valeurs = {code: [ZERO] * len(semaines) for code, _ in MouvementTresorerie.NATURES}
    for nature, d, montant in MouvementTresorerie.objects.filter(date__range=(semaines[0]['debut'], lundi - timedelta(days=1))) \
            .values_list('nature', 'date', 'contre_valeur'):
        valeurs[nature][(d - semaines[0]['debut']).days // 7] += montant
    ventes = {cs.FLUX_EXPORT: 'VENTES_EXPORT', cs.FLUX_EXPOSITION: 'VENTES_EXPORT', cs.FLUX_LOCAL: 'VENTES_LOCALES'}
    for d, rubrique, nature, montant, *_ in cs.flux_prevus(aujourdhui):
        rang = passees + (d - lundi).days // 7
        if rang >= len(semaines):
            continue
        if rubrique == 'PRODUITS':
            valeurs[ventes.get(nature, 'AUTRE')][rang] += montant
        elif rubrique == 'CHARGES':
            valeurs['ACHATS_FDT' if nature == cs.FLUX_FDT else 'FOURNISSEURS'][rang] -= montant
        else:
            valeurs['DETTE' if rubrique in ('EMPRUNTS', 'SPOTS') else 'AUTRE'][rang] -= montant
    flux = [sum((v[i] for v in valeurs.values()), ZERO) for i in range(len(semaines))]
    soldes = [ZERO] * len(semaines)
    solde = tresorerie_nette(lundi - timedelta(days=1))        # fin de la dernière semaine écoulée
    for i in range(passees - 1, -1, -1):
        soldes[i] = solde
        solde -= flux[i]
    solde, seuil = tresorerie_nette(aujourdhui), param('SEUIL_TRESORERIE')
    for i in range(passees, len(semaines)):
        solde += flux[i]
        soldes[i] = solde
    for s, v in zip(semaines, soldes):
        s['alerte'] = not s['realise'] and v < seuil
    return {'semaines': semaines, 'flux': flux, 'soldes': soldes, 'seuil': seuil, 'position': tresorerie_nette(aujourdhui),
            'lignes': [{'code': code, 'libelle': libelle, 'valeurs': valeurs[code]} for code, libelle in MouvementTresorerie.NATURES],
            'alerte': any(s['alerte'] for s in semaines)}


# ---------------------------------------------------------------- Indicateurs clés et alertes (§ 9.3, 9.5.3)

def _periode_precedente(debut, fin):
    """La période de même durée (en mois) qui précède."""
    n = (fin.year - debut.year) * 12 + fin.month - debut.month + 1
    m = debut.year * 12 + debut.month - 1 - n
    return date(m // 12, m % 12 + 1, 1), debut - timedelta(days=1)


def _valeurs_indicateurs(debut, fin, **axes):
    c = cascade(debut, fin, **axes)
    budget = budget_de_reference(fin.year) if debut.year == fin.year else None
    return {'COUT_FOB': c['cout_fob'], 'MARGE': c['taux_marge'], 'RENDEMENT': c['rendement'], 'USINAGE': c['usinage'],
            'ECART_BUDGET': ecart_budgetaire_global(budget, debut.month, fin.month, **axes) if budget else None,
            'TRESORERIE': tresorerie_nette(fin), 'COUVERTURE': couverture(fin)}


def indicateurs(debut, fin, **axes):
    """Indicateurs clés de la période, chacun comparé à sa cible et à la période précédente ; alerte au passage du seuil.

    Le coût de revient FOB est aussi comparé au standard de la campagne, et alerte dès qu'il le dépasse.
    """
    valeurs, precedents = _valeurs_indicateurs(debut, fin, **axes), _valeurs_indicateurs(*_periode_precedente(debut, fin), **axes)
    reglages = {i.code: i for i in Indicateur.objects.all()}
    standard = standard_de(debut, axes.get('campagne'))
    resultat = []
    symbole = devise_societe().symbole
    for code, (libelle, _, haut, definition) in Indicateur.DEFINITIONS.items():
        reglage, valeur, unite = reglages.get(code), valeurs[code], unite_indicateur(code, symbole)
        seuil = reglage.seuil if reglage else None
        if code == 'TRESORERIE' and seuil is None:
            seuil = param('SEUIL_TRESORERIE')
        i = {'code': code, 'libelle': libelle, 'unite': unite, 'definition': definition, 'valeur': valeur,
             'precedent': precedents[code], 'cible': reglage.cible if reglage else None, 'seuil': seuil, 'haut': haut,
             'standard': standard.cout_fob() if standard and code == 'COUT_FOB' else None}
        i['alerte'] = valeur is not None and (
            (seuil is not None and (valeur > seuil if haut else valeur < seuil))
            or (i['standard'] is not None and valeur > i['standard']))
        i['variation'] = None if valeur is None or precedents[code] is None else valeur - precedents[code]
        resultat.append(i)
    return resultat


def _valeur(valeur):
    """Une valeur d'indicateur dans un message d'alerte : à la précision de la devise de tenue, milliers séparés."""
    return en_chiffres(arrondi(valeur))


def alertes(aujourdhui=None):
    """Alertes de gestion (§ 9.5.3) : indicateurs hors seuil, dépassements budgétaires par activité en cumul, trésorerie
    prévisionnelle sous le seuil, travaux de clôture en attente."""
    aujourdhui = aujourdhui or timezone.localdate()
    debut = aujourdhui.replace(day=1)
    liste = []
    for i in indicateurs(debut, aujourdhui):
        if i['alerte']:
            motif = f'au-dessus du standard ({_valeur(i["standard"])})' if i['standard'] is not None and i['valeur'] > i['standard'] \
                else f'seuil d\'alerte : {_valeur(i["seuil"])}'
            liste.append({'code': i['code'], 'message': f'{i["libelle"]} : {_valeur(i["valeur"])} {i["unite"]} — {motif}.',
                          'url': 'gestion-tableau-de-bord'})
    budget = budget_de_reference(aujourdhui.year)
    seuil = Indicateur.objects.filter(code='ECART_BUDGET').values_list('seuil', flat=True).first()
    if budget and seuil is not None:
        for l in suivi_budget(budget, 1, aujourdhui.month):
            if l['cout'] and l['taux'] is not None and l['taux'] > seuil:
                liste.append({'code': f'BUDGET_{l["code"]}', 'url': 'gestion-suivi-budget',
                              'message': f'Dépassement budgétaire — {l["libelle"]} : {montant_affiche(l["realise"])} réalisés '
                                         f'pour {montant_affiche(l["budget"])} budgétés en cumul (+ {l["taux"]:.1f} %).'})
    t = tresorerie_glissante(aujourdhui)
    if t['alerte']:
        semaine = next(s for s in t['semaines'] if s['alerte'])
        liste.append({'code': 'TRESORERIE_PREVUE', 'url': 'gestion-tresorerie',
                      'message': f'Trésorerie prévisionnelle sous le seuil de sécurité ({montant_affiche(t["seuil"])}) dès la semaine '
                                 f'du {semaine["debut"]:%d/%m/%Y}.'})
    r = reconciliation(date(aujourdhui.year, 1, 1), aujourdhui)
    if r['nb_non_imputees']:
        liste.append({'code': 'NON_IMPUTEES', 'url': 'gestion-reconciliation',
                      'message': f'{r["nb_non_imputees"]} ligne(s) de charge ou de produit ne sont pas imputées au journal '
                                 'analytique : lancez la routine d\'import.'})
    from immobilisations.models import EcheanceAmortissement
    from immobilisations.services import dotations_unites_dues
    dotations = total(EcheanceAmortissement.objects.filter(statut='PREVUE', date__lt=debut, immobilisation__statut='EN_SERVICE')) \
        + dotations_unites_dues(debut - timedelta(days=1))          # unités d'œuvre : dues sur les relevés des mois écoulés
    if dotations:
        liste.append({'code': 'DOTATIONS', 'url': 'immobilisations-dotations',
                      'message': f'{montant_affiche(dotations)} de dotations aux amortissements des mois écoulés ne sont pas '
                                 'comptabilisés : ils manquent au coût de revient.'})
    mois_precedent = _periode_precedente(debut, aujourdhui)[0]
    en_retard = [e['charge'].code for e in etat_repartition(mois_precedent) if e['a_repartir']]
    if en_retard:
        liste.append({'code': 'A_REPARTIR', 'url': 'gestion-repartition',
                      'message': f'Charges indirectes de {MOIS[mois_precedent.month - 1].lower()} non réparties : '
                                 + ', '.join(en_retard) + '.'})
    return liste


# ---------------------------------------------------------------- Budget : saisie directe, états prévisionnels, zooms

def comptes_budgetables():
    """Comptes de charges, de produits et d'immobilisations (investissements)."""
    return [(c.pk, str(c)) for c in Compte.objects.filter(Q(nature__in=RESULTAT) | Q(numero__startswith='2'))]


@transaction.atomic
def ajouter_ligne_mensualisee(budget, user=None, data=None):
    """Saisie directe du budget : une ligne annuelle répartie par douzièmes, ou placée sur un mois."""
    budget.verifier_modifiable()
    data = data or {}
    quantite, prix = (nombre(data[c]) if data.get(c) else ZERO for c in ('quantite', 'prix'))
    montant = nombre(data['montant']) if data.get('montant') else (quantite * prix).quantize(CENT)
    if not montant:
        raise ErreurMetier('Indiquez un montant annuel, ou une quantité et un prix unitaire.')
    mois = [int(data['mois'])] if data.get('mois') else list(range(1, 13))
    reste_m, reste_q = montant, quantite
    for i, m in enumerate(mois):
        dernier = i == len(mois) - 1
        part_m = reste_m if dernier else arrondi(montant / len(mois))
        part_q = reste_q if dernier else (quantite / len(mois)).quantize(Decimal('0.001'))
        reste_m, reste_q = reste_m - part_m, reste_q - part_q
        ligne = LigneBudgetDetail(
            budget=budget, compte_id=data.get('compte') or None, centre_cout_id=data.get('centre') or None,
            grade_id=data.get('grade') or None, usine_id=data.get('usine') or None, mois=m,
            libelle=(data.get('libelle') or '').strip()[:200], quantite=part_q, montant=part_m,
            prix_unitaire=(part_m / part_q).quantize(Decimal('0.0001')) if part_q else ZERO)
        ligne.full_clean()
        ligne.save()
    return f'{len(mois)} ligne(s) de détail ajoutée(s) pour {montant_affiche(montant)}.'


def planifier_bons_capex(budget, user=None, data=None):
    n = planifier_capex(budget, user)
    return f'{n} bon(s) à budgétiser créé(s) : ils sont à approuver avant toute commande.' if n else \
        'Aucun nouvel investissement à planifier : les bons existent déjà, ou le budget ne prévoit pas d\'immobilisation.'


def url_journal(debut=None, fin=None, **filtres):
    """Adresse du journal analytique filtré : le zoom de tous les états du contrôle de gestion."""
    params = {'du': debut or '', 'au': fin or ''}
    params.update({axe: getattr(v, 'pk', v) for axe, v in filtres.items() if v not in (None, '')})
    return reverse('liste', args=['journal-analytique']) + '?' + urlencode({k: v for k, v in params.items() if v != ''})


def url_origine(detail):
    debut = date(detail.annee_source, detail.mois, 1)
    return url_journal(debut, fin_de_mois(debut), compte=detail.compte_id, activite=detail.activite,
                       centre_cout=detail.centre_cout_id, grade=detail.grade_id, usine=detail.usine_id, zone=detail.zone_id)


def matrice_budget(budget):
    """Couche consolidée présentée par clé : douze mois en colonnes, regroupés par rubrique ; investissements à part."""
    cles = {}
    lignes = budget.lignes.select_related('centre_cout', 'compte', 'grade', 'usine', 'zone')
    for l in lignes:
        cle = (l.activite, l.compte.numero, l.centre_cout.code if l.centre_cout else '', l.grade_id, l.usine_id, l.zone_id)
        c = cles.setdefault(cle, {'ligne': l, 'mois': [None] * 12, 'total': ZERO, 'quantite': ZERO})
        c['mois'][l.mois - 1] = l
        c['total'] += l.montant
        c['quantite'] += l.quantite
    groupes = []
    for code, libelle in list(RUBRIQUES) + [('', 'Investissements (hors résultat)')]:
        contenu = [c for cle, c in sorted(cles.items(), key=lambda x: x[0][1:3]) if cle[0] == code]
        if contenu:
            groupes.append({'code': code, 'libelle': libelle, 'lignes': contenu,
                            'mois': [sum((c['mois'][m].montant for c in contenu if c['mois'][m]), ZERO) for m in range(12)],
                            'total': sum((c['total'] for c in contenu), ZERO)})
    return groupes


def etats_previsionnels(budget):
    """États de la consolidation (§ 9.2.1) : compte de résultat prévisionnel, investissements, flux de trésorerie
    simplifié et coûts unitaires prévisionnels."""
    mois = [prevu(budget, m, m) for m in range(1, 13)]
    annee = prevu(budget, 1, 12)
    resultat = [{'code': code, 'libelle': libelle, 'sous_total': sous_total, 'mois': [v[code] for v in mois],
                 'total': annee[code]} for code, libelle, sous_total in LIGNES_RESULTAT]
    investissements = [total(budget.lignes.filter(compte__nature='BILAN', mois=m)) for m in range(1, 13)]
    # Flux de trésorerie : produits et charges du résultat, hors comptes sans décaissement (dotations, production stockée).
    # La consommation de matière y tient lieu d'achats : elle reste dans le flux.
    exclus = Q()
    for debut in [d.strip() for d in param_texte('BUDGET_NON_DECAISSES').split(',') if d.strip()]:
        exclus |= Q(compte__numero__startswith=debut)
    flux, cumul, cumule = [], ZERO, []
    for m in range(1, 13):
        lignes = budget.lignes.filter(mois=m).exclude(activite='').exclude(exclus)
        net = total(lignes.filter(compte__nature='PRODUIT')) - total(lignes.filter(compte__nature='CHARGE')) - investissements[m - 1]
        cumul += net
        flux.append(net)
        cumule.append(cumul)
    kg = total(budget.lignes.filter(activite='CA'), 'quantite')
    couts = [{'libelle': libelle, 'montant': -annee[code], 'par_kg': par_kg(-annee[code], kg)} for code, libelle in ACTIVITES]
    complet = sum((c['montant'] for c in couts), ZERO)
    return {'resultat': resultat, 'investissements': investissements, 'total_investissements': sum(investissements, ZERO),
            'flux': flux, 'flux_cumule': cumule, 'kg_vendus': kg, 'couts': couts, 'cout_complet': par_kg(complet, kg),
            'prix_vente': par_kg(annee['CA'], kg),
            'taux_resultat': (annee['RESULTAT'] * 100 / annee['CA']).quantize(CENT) if annee['CA'] else None}


# ---------------------------------------------------------------- Business plan et scénarios (§ 9.2.5)

def projeter(plan, cours=0, tonnage=0, change=0):
    """Projection annuelle du business plan sous un scénario : variations en % du cours de vente, du tonnage collecté et
    du taux de change. Le cours agit sur les ventes et, à hauteur de l'indexation du plan, sur le prix du fond de tasse ;
    les charges fixes font varier le coût de revient au kilo avec le tonnage."""
    cours, tonnage, change = (Decimal(str(v or 0)) / 100 for v in (cours, tonnage, change))
    prix_fdt = 1 + cours * plan.indexation_fdt / 100
    annees = []
    for a in plan.annees.prefetch_related('volumes__grade'):
        volumes = list(a.volumes.all())
        if sum((v.part for v in volumes), ZERO) != 100:
            raise ErreurMetier(f'{a.annee} : les parts des grades doivent totaliser 100 % (actuellement '
                               f'{sum((v.part for v in volumes), ZERO):.0f} %).')
        fdt = a.tonnage_fdt * (1 + tonnage)
        production = fdt * a.rendement / 100
        r = {'annee': a.annee, 'fdt': fdt, 'production': production, 'investissements': a.investissements,
             'financement': a.financement_campagne,
             'volumes': [{'grade': v.grade, 'kg': production * v.part / 100} for v in volumes]}
        r['chiffre_affaires'] = sum((production * v.part / 100 / 1000 * v.prix_vente * (1 + cours) for v in volumes), ZERO) \
            * plan.taux_change * (1 + change)
        r['matiere'] = fdt * a.prix_fdt * prix_fdt
        r['usinage'] = a.usinage_fixe + production * a.usinage_variable
        r['mise_a_fob'] = production * a.mise_a_fob
        r['cout_fob'] = r['matiere'] + r['usinage'] + r['mise_a_fob']
        r['frais_vente'] = production * a.frais_vente
        r['administratif'] = a.administratif
        r['cout_complet'] = r['cout_fob'] + r['frais_vente'] + r['administratif']
        r['marge'] = r['chiffre_affaires'] - r['cout_complet']
        r['flux'] = r['marge'] - r['investissements']
        for cle in ('cout_fob', 'cout_complet', 'chiffre_affaires'):
            r[f'{cle}_kg'] = par_kg(r[cle], production)
        r['taux_marge'] = (r['marge'] * 100 / r['chiffre_affaires']).quantize(CENT) if r['chiffre_affaires'] else None
        r['cible_atteinte'] = None if plan.marge_cible is None or r['taux_marge'] is None else r['taux_marge'] >= plan.marge_cible
        annees.append(r)
    return annees
