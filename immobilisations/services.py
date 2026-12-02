"""Règles de gestion du module 3 : immobilisations."""
from django.core.exceptions import ValidationError
from django.db import transaction

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import F, Q, Sum

from core.crud import nombre_exact
from core.models import (ZERO, ErreurMetier, compte_regle, date_saisie, ecrire, journal_regle, journaliser, montant_affiche,
                         param_texte)
from .models import DepreciationImmobilisation, EcheanceAmortissement, Immobilisation, LigneInventaireImmobilisation
from .plan import fin_de_mois, jours_360

DIXIEME = Decimal('0.1')


def _valider(objet):
    """Contrôles de la fiche, rendus comme une erreur de gestion lisible."""
    try:
        objet.full_clean()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))


def compte_de_la_ligne(ligne, actif):
    """§ 5.3.5 — compte d'actif où une ligne immobilisable porte sa valeur : sans fiche rattachée, `actif` (celui de sa
    catégorie, ou celui de sa réception) ; rattachée à une fiche en service, le compte d'immobilisation de la fiche ; à
    une fiche à mettre en service, le compte où attendent déjà les valeurs de ses factures, à défaut son compte d'en-cours
    ou d'immobilisation — le même pour toutes ses lignes, que la mise en service virera en une fois."""
    immo = ligne.immobilisation
    if immo is None:
        return actif
    if immo.statut == 'EN_SERVICE':
        return immo.compte_immobilisation
    return immo.compte_acquisition or immo.compte_en_cours or immo.compte_immobilisation


def immobiliser_ligne(ligne, actif, valeur):
    """Écran 3.1b et § 5.3.5 — porte à sa fiche la valeur qu'une ligne immobilisable d'une facture validée a mise à
    l'actif, au compte `actif`.

    Sans rattachement, la ligne crée sa fiche, rattachée à sa catégorie, avec le lien vers la facture et, pour une
    commande d'investissement, vers son bon à budgétiser ; si la catégorie n'active pas la création automatique, la ligne
    entre à l'actif sans fiche. Rattachée à une fiche à mettre en service, elle en augmente la valeur ; à une fiche en
    service, elle lui apporte un complément de valeur daté de la facture, et le plan est recalculé à partir de cette date.
    Renvoie la fiche, ou None.
    """
    from .models import ComplementValeur
    facture, immo = ligne.facture, ligne.immobilisation
    piece = f'{facture.numero} — {facture.reference}'
    if immo is None:
        categorie = ligne.categorie_immobilisation
        if not categorie.creation_automatique:
            return None
        commande = ligne.ligne_reception.reception.commande if ligne.ligne_reception_id else None
        bon = commande.bon_capex if commande else None
        immo = Immobilisation.objects.create(
            designation=ligne.libelle[:150], categorie=categorie, valeur=valeur, date_acquisition=facture.date,
            fournisseur=facture.fournisseur, compte_acquisition=actif, bon_capex=bon,
            usine=(bon.usine if bon else None) or (commande.entrepot.usine if commande else None))
        journaliser(None, immo, 'Création depuis la facture fournisseur', piece)
    elif immo.statut == 'BROUILLON':
        # La valeur d'une fiche issue de factures ne se modifie pas à la main (`Immobilisation.save`) : mise à jour directe.
        Immobilisation.objects.filter(pk=immo.pk).update(valeur=F('valeur') + valeur,
                                                         compte_acquisition_id=immo.compte_acquisition_id or actif.pk)
        journaliser(None, immo, 'Facture rattachée', f'{piece} — {montant_affiche(valeur)} ajoutés à la valeur d\'acquisition')
    else:
        ComplementValeur.objects.create(immobilisation=immo, date=facture.date, montant=valeur, ligne_facture=ligne)
        suite = _suite_du_plan(immo, replanifier(immo, facture.date))
        journaliser(None, immo, 'Complément de valeur', f'{piece} du {facture.date:%d/%m/%Y} — {montant_affiche(valeur)} ; {suite}')
    ligne.immobilisation, ligne.valeur_immobilisee = immo, valeur
    ligne.save(update_fields=['immobilisation', 'valeur_immobilisee'])
    return immo


def valeur_a_virer(immo):
    """Ce que les factures ont porté au compte d'acquisition de la fiche, et que sa mise en service vire au compte
    d'immobilisation : la valeur portée par ses lignes de facture ; à défaut de lignes qui la suivent, sa valeur."""
    porte = immo.lignes_facture.aggregate(t=Sum('valeur_immobilisee'))['t']
    return immo.valeur if porte is None else porte


def generer_tableau(immo):
    """Écrit le tableau d'amortissement de la fiche : une échéance par mois, avec son cumul et sa valeur nette."""
    immo.echeances.all().delete()
    cumul, echeances, brute = immo.amortissements_anterieurs, [], immo.valeur_brute()
    for jour, montant in immo.plan():
        cumul += montant
        echeances.append(EcheanceAmortissement(immobilisation=immo, date=jour, montant=montant, cumul=cumul,
                                               vnc=brute - cumul))
    EcheanceAmortissement.objects.bulk_create(echeances)
    return len(echeances)


def replanifier(immo, date_effet):
    """§ 5.3.1 — recalcule le reste du plan après un événement qui change la valeur nette comptable.

    Les échéances comptabilisées restent ; les prévues à partir de la date d'effet (ramenée au 1er de son mois, et
    jamais avant le début de l'amortissement ni sur un mois déjà comptabilisé) sont recalculées sur la valeur nette qui
    reste à amortir, jusqu'à la date de fin initiale. Le cumul et la valeur nette des échéances, pour l'affichage, sont
    recalculés avec elles. Renvoie le nombre d'échéances du nouveau plan.
    """
    debut = max(date_effet.replace(day=1), immo.date_reprise or immo.date_mise_en_service)
    derniere = immo.echeances.filter(statut='COMPTABILISEE').order_by('-date').first()
    if derniere and derniere.date >= debut:
        debut = derniere.date + timedelta(days=1)
    immo.echeances.filter(statut='PREVUE', date__gte=debut).delete()
    avant = immo.echeances.filter(statut='PREVUE').aggregate(t=Sum('montant'))['t'] or ZERO
    sommes = immo.sommes()
    immo.base_plan, immo.date_effet_plan = immo.vnc(sommes) - avant, debut
    Immobilisation.objects.filter(pk=immo.pk).update(base_plan=immo.base_plan, date_effet_plan=debut)
    cumul, nette, echeances = immo.amortissements_cumules(sommes) + avant, immo.valeur_brute(sommes) - immo.depreciation(sommes), []
    for jour, montant in immo.plan():
        cumul += montant
        echeances.append(EcheanceAmortissement(immobilisation=immo, date=jour, montant=montant, cumul=cumul, vnc=nette - cumul))
    EcheanceAmortissement.objects.bulk_create(echeances)
    return len(echeances)


@transaction.atomic
def mettre_en_service(immo, user=None, data=None):
    """Écran 3.2 — la mise en service valide le tableau d'amortissement et, s'il y a lieu, passe l'immobilisation en
    cours au compte d'immobilisation en service (§ 8.4.1)."""
    if immo.statut != 'BROUILLON':
        raise ErreurMetier('Cette immobilisation est déjà en service ou sortie du parc.')
    if (data or {}).get('date'):
        immo.date_mise_en_service = date_saisie(data)
    if not immo.date_mise_en_service:
        raise ErreurMetier('Indiquez la date de mise en service : elle fait courir l\'amortissement.')
    _valider(immo)
    if immo.methode == 'UNITES':
        _releve_de_depart(immo, user)
    if immo.compte_acquisition_id and immo.compte_acquisition_id != immo.compte_immobilisation_id:
        a_virer = valeur_a_virer(immo)
        ecrire(journal_regle('MISE_EN_SERVICE'), immo.date_mise_en_service, f'Mise en service — {immo.designation}',
               [(immo.compte_immobilisation, None, a_virer, 0), (immo.compte_acquisition, None, 0, a_virer)],
               immo.numero, 'MISE_EN_SERVICE')
    immo.statut = 'EN_SERVICE'
    immo.save()
    n = generer_tableau(immo)
    if immo.methode == 'UNITES':
        depart = f'{nombre_exact(immo.releve_depart)} {immo.compteur.unite()} au {immo.depart():%d/%m/%Y}'
        journaliser(user, immo, 'Mise en service', f'{immo.date_mise_en_service:%d/%m/%Y} — unités d\'œuvre, relevé de '
                                                   f'départ {depart}')
        return (f'{immo.numero} en service : amortissement par unités d\'œuvre, les dotations suivront les relevés du '
                f'compteur à partir de {depart}.')
    journaliser(user, immo, 'Mise en service', f'{immo.date_mise_en_service:%d/%m/%Y} — tableau de {n} échéances validé')
    return f'{immo.numero} en service : tableau d\'amortissement de {n} échéances validé.'


def _releve_de_depart(immo, user=None):
    """§ 5.3.4 — le relevé de départ est le dernier relevé du compteur à la date de départ ; sans relevé, la valeur saisie
    sur la fiche devient le relevé du compteur à cette date ; sans l'un ni l'autre, la mise en service est refusée."""
    from maintenance.models import Releve
    depart = immo.depart()
    if not immo.compteur_id:
        raise ErreurMetier('Choisissez le compteur dont les relevés feront les dotations : celui d\'une fiche machine ou d\'un '
                           'véhicule relié à cette immobilisation.')
    dernier = immo.compteur.releves.filter(date__lte=depart).order_by('-date', '-id').first()
    if dernier is not None:
        immo.releve_depart = dernier.valeur
        return
    if immo.releve_depart is None:
        raise ErreurMetier(f'Saisissez le relevé de départ du compteur au {depart:%d/%m/%Y} : les dotations partent de ce '
                           'relevé.')
    suivant = immo.compteur.releves.filter(date__gt=depart).order_by('date', 'id').first()
    if suivant is not None and suivant.valeur < immo.releve_depart:
        raise ErreurMetier(f'Le relevé de départ ({nombre_exact(immo.releve_depart)}) dépasse celui du '
                           f'{suivant.date:%d/%m/%Y} ({nombre_exact(suivant.valeur)}).')
    Releve.objects.create(compteur=immo.compteur, date=depart, valeur=immo.releve_depart,
                          saisi_par=user if getattr(user, 'is_authenticated', False) else None)


# ---------------------------------------------------------------- Unités d'œuvre (§ 5.3.4)

def dotations_unites(immo, mois, arret=None):
    """[(date, dotation, unités)] d'un bien amorti par unités d'œuvre : les mois non dotés jusqu'à celui de `mois` qui
    ont un relevé (voir `Immobilisation.dotations_unites`)."""
    return immo.dotations_unites(mois, arret)


def _unites_en_service(immobilisation=None):
    biens = Immobilisation.objects.filter(statut='EN_SERVICE', methode='UNITES').select_related('compteur__equipement')
    return biens.filter(pk=immobilisation.pk) if immobilisation is not None else biens.order_by('numero')


def dotations_unites_dues(jour):
    """Total des dotations par unités d'œuvre dues sur les relevés jusqu'à ce jour et pas encore comptabilisées."""
    return sum((montant for immo in _unites_en_service() for _, montant, _ in immo.dotations_unites(jour)), ZERO)


def creer_echeances_unites(immo, dotations):
    """Écrit en PREVUE les échéances calculées sur les relevés [(date, dotation, unités)], avec cumul et valeur nette."""
    if not dotations:
        return []
    sommes = immo.sommes()
    avant = immo.echeances.filter(statut='PREVUE').aggregate(t=Sum('montant'))['t'] or ZERO
    cumul, nette, echeances = immo.amortissements_cumules(sommes) + avant, immo.valeur_brute(sommes) - immo.depreciation(sommes), []
    for jour, montant, unites in dotations:
        cumul += montant
        echeances.append(EcheanceAmortissement(immobilisation=immo, date=jour, montant=montant, unites=unites, cumul=cumul,
                                               vnc=nette - cumul))
    return EcheanceAmortissement.objects.bulk_create(echeances)


def releves_manquants(mois):
    """Biens amortis par unités d'œuvre, en service, partis avant la fin du mois et sans relevé de leur compteur dans le
    mois : leur dotation attend le relevé. Un bien entièrement amorti n'en attend plus."""
    debut, fin = mois.replace(day=1), fin_de_mois(mois.year, mois.month)
    manquants = []
    for immo in _unites_en_service().avec_valeurs():
        depart = immo.depart()
        if depart >= fin or immo.vnc() <= 0:
            continue
        if not immo.compteur.releves.filter(date__gte=debut, date__lte=fin, date__gt=depart).exists():
            manquants.append(immo)
    return manquants


def suivi_unites(immo):
    """Suivi d'un bien amorti par unités d'œuvre (fiche) : dotations comptabilisées, base restante (valeur nette), unités
    consommées sur le total prévu ; si des relevés existent, moyenne mensuelle sur les douze mois qui précèdent le
    dernier relevé (mois de 30 jours) et mois restants à ce rythme."""
    sommes = immo.sommes()
    suivi = {'comptabilise': immo.echeances.filter(statut='COMPTABILISEE').aggregate(t=Sum('montant'))['t'] or ZERO,
             'base_restante': immo.vnc(sommes), 'prevues': immo.unites_prevues, 'consommees': None, 'moyenne': None,
             'mois_restants': None, 'unite': immo.compteur.unite() if immo.compteur_id else ''}
    depart = immo.depart()
    if not immo.compteur_id or immo.releve_depart is None or depart is None:
        return suivi
    releves = list(immo.compteur.releves.filter(date__gte=depart).order_by('date', 'id').values_list('date', 'valeur'))
    if not releves:
        return suivi
    dernier_jour, derniere_valeur = releves[-1]
    suivi['consommees'] = derniere_valeur - immo.releve_depart
    premier_jour, premiere_valeur = next(r for r in releves if jours_360(r[0], dernier_jour) <= 360)
    jours = jours_360(premier_jour, dernier_jour)
    if jours > 0:
        suivi['moyenne'] = ((derniere_valeur - premiere_valeur) * 30 / jours).quantize(DIXIEME)
        if suivi['moyenne'] > 0 and immo.unites_prevues:
            suivi['mois_restants'] = max((immo.unites_prevues - suivi['consommees']) / suivi['moyenne'], ZERO).quantize(DIXIEME)
    return suivi


# ---------------------------------------------------------------- Événements d'une fiche en service (§ 5.3.2, § 5.3.3)

def dotations_a_jour(immo, jour):
    """Les échéances datées jusqu'à ce jour sont-elles toutes comptabilisées ?"""
    return immo.dotations_a_jour(jour)


def controler_date_evenement(immo, jour, nature='opération'):
    """Bien en service, date ni future ni antérieure au début de l'amortissement, période ouverte, dotations à jour."""
    try:
        immo.controler_evenement(jour, nature)
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))


def _mois_suivant(jour):
    return fin_de_mois(jour.year, jour.month) + timedelta(days=1)


def _suite_du_plan(immo, n):
    """Ce que devient le plan après un événement : recalculé, ou, en unités d'œuvre, porté par les relevés à venir."""
    if immo.methode == 'UNITES':
        return 'les prochaines dotations suivront les relevés du compteur sur la nouvelle valeur nette'
    return f'plan recalculé sur {n} échéances'


@transaction.atomic
def valider_depreciation(dpi, user=None, data=None):
    """§ 5.3.2 — passe l'écriture de la dépréciation (6914 / 29x) ou de sa reprise (29x / 7914), avec les axes de la
    dotation aux amortissements, puis recalcule le plan à partir du mois suivant."""
    if dpi.statut != 'BROUILLON':
        raise ErreurMetier('Cette dépréciation est déjà validée.')
    try:
        dpi.controler()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))
    immo = dpi.immobilisation
    # Compte 29x repris de la catégorie par `controler` : la fiche le garde, figé dès lors.
    Immobilisation.objects.filter(pk=immo.pk, compte_depreciation__isnull=True).update(compte_depreciation=immo.compte_depreciation)
    nature = 'Dépréciation' if dpi.sens == 'DOTATION' else 'Reprise de dépréciation'
    axes = {'centre_cout': immo.centre_cout, 'usine': immo.usine, 'libelle': f'{nature} {immo.numero} — {immo.designation}'}
    if dpi.sens == 'DOTATION':
        evenement = 'DEPRECIATION_IMMOBILISATION'
        lignes = [(compte_regle(evenement, 'debit'), None, dpi.montant, 0, axes), (immo.compte_depreciation, None, 0, dpi.montant)]
    else:
        evenement = 'REPRISE_DEPRECIATION_IMMO'
        lignes = [(immo.compte_depreciation, None, dpi.montant, 0), (compte_regle(evenement, 'credit'), None, 0, dpi.montant, axes)]
    dpi.ecriture = ecrire(journal_regle(evenement), dpi.date, f'{axes["libelle"]} — {dpi.motif}'[:200], lignes, dpi.numero,
                          evenement)
    dpi.statut = 'VALIDEE'
    dpi.save()
    suite = _suite_du_plan(immo, replanifier(immo, _mois_suivant(dpi.date)))
    journaliser(user, immo, nature, f'{dpi.numero} du {dpi.date:%d/%m/%Y} — {montant_affiche(dpi.montant)} ; {suite}')
    return (f'{dpi.numero} validée : {montant_affiche(dpi.montant)}, valeur nette comptable {montant_affiche(immo.vnc())} ; '
            f'{suite}.')


@transaction.atomic
def valider_reevaluation(rvi, user=None, data=None):
    """§ 5.3.3 — élimine les amortissements cumulés A (28x / 2x) et porte l'écart V − (brut − A) au 106 (2x / 106), sans
    analytique ; le reste du plan repart de la valeur réévaluée le mois suivant, sur la durée d'utilité restante."""
    if rvi.statut != 'BROUILLON':
        raise ErreurMetier('Cette réévaluation est déjà validée.')
    try:
        rvi.controler()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))
    immo, evenement = rvi.immobilisation, 'REEVALUATION_IMMOBILISATION'
    sommes = immo.sommes()
    elimines = immo.amortissements_cumules(sommes)
    ecart = rvi.valeur_reevaluee - (immo.valeur_brute(sommes) - elimines)
    lignes = [(immo.compte_amortissement, None, elimines, 0), (immo.compte_immobilisation, None, 0, elimines)] if elimines else []
    lignes += [(immo.compte_immobilisation, None, ecart, 0), (compte_regle(evenement, 'credit'), None, 0, ecart)]
    rvi.ecriture = ecrire(journal_regle(evenement), rvi.date,
                          f'Réévaluation {immo.numero} — {immo.designation} — {rvi.reference}'[:200], lignes, rvi.numero,
                          evenement)
    rvi.amortissements_elimines, rvi.ecart, rvi.statut = elimines, ecart, 'VALIDEE'
    rvi.save()
    suite = _suite_du_plan(immo, replanifier(immo, _mois_suivant(rvi.date)))
    journaliser(user, immo, 'Réévaluation', f'{rvi.numero} du {rvi.date:%d/%m/%Y} — valeur réévaluée '
                                            f'{montant_affiche(rvi.valeur_reevaluee)}, écart {montant_affiche(ecart)} ; {suite}')
    return (f'{rvi.numero} validée : amortissements éliminés {montant_affiche(elimines)}, écart de réévaluation '
            f'{montant_affiche(ecart)} au 106 ; {suite}.')


# ---------------------------------------------------------------- Dotations aux amortissements (§ 3.4, § 8.4.2)

def _dues(mois, immobilisation=None):
    """Échéances à comptabiliser jusqu'à la fin du mois, par immobilisation en service : le mois et ses retards."""
    fin = fin_de_mois(mois.year, mois.month)
    dues = EcheanceAmortissement.objects.filter(statut='PREVUE', date__lte=fin, immobilisation__statut='EN_SERVICE')
    if immobilisation is not None:
        dues = dues.filter(immobilisation=immobilisation)
    dues = dues \
        .select_related('immobilisation__compte_dotation', 'immobilisation__compte_amortissement',
                        'immobilisation__centre_cout', 'immobilisation__usine').order_by('immobilisation__numero', 'date')
    return fin, list(dues)


def apercu_dotations(mois):
    """Ce que la routine comptabiliserait pour ce mois : une ligne par immobilisation, y compris les dotations par unités
    d'œuvre calculées sur les relevés (sans les créer)."""
    lignes = {}
    for e in _dues(mois)[1]:
        ligne = lignes.setdefault(e.immobilisation_id, {'immobilisation': e.immobilisation, 'montant': 0, 'echeances': 0})
        ligne['montant'] += e.montant
        ligne['echeances'] += 1
    for immo in _unites_en_service().select_related('compte_dotation', 'compte_amortissement', 'centre_cout', 'usine'):
        for _, montant, _ in immo.dotations_unites(mois):
            ligne = lignes.setdefault(immo.pk, {'immobilisation': immo, 'montant': 0, 'echeances': 0})
            ligne['montant'] += montant
            ligne['echeances'] += 1
    return sorted(lignes.values(), key=lambda l: l['immobilisation'].numero)


@transaction.atomic
def comptabiliser_dotations(mois, user=None, immobilisation=None, report=None, arret=None):
    """Routine d'échéance : une pièce équilibrée par date, avec les lignes débit / crédit de chaque immobilisation.

    Les échéances en retard sont rattrapées chacune à sa date ; celles d'une période verrouillée passent à la date de
    `report` — à défaut, la fin du mois de la routine. La dotation porte le compte analytique et le site de la fiche :
    elle alimente le coût de revient. Les biens amortis par unités d'œuvre reçoivent d'abord les échéances de leurs
    relevés (jusqu'à `arret`, date d'une sortie, s'il est donné).
    """
    for immo in _unites_en_service(immobilisation):
        creer_echeances_unites(immo, immo.dotations_unites(mois, arret))
    fin, dues = _dues(mois, immobilisation)
    verrou = param_texte('DATE_VERROU')
    verrou = date.fromisoformat(verrou) if verrou else None
    par_date = {}
    for e in dues:
        jour = (report or fin) if verrou and e.date <= verrou else e.date
        par_date.setdefault(jour, {}).setdefault(e.immobilisation, []).append(e)
    bilan = {'pieces': [], 'montant': 0, 'immobilisations': len({e.immobilisation_id for e in dues})}
    for jour, par_immobilisation in sorted(par_date.items()):
        lignes = []
        for immo, echeances in par_immobilisation.items():
            montant = sum(e.montant for e in echeances)
            axes = {'centre_cout': immo.centre_cout, 'usine': immo.usine, 'libelle': f'Dotation {immo.numero} — {immo.designation}'}
            lignes += [(immo.compte_dotation, None, montant, 0, axes), (immo.compte_amortissement, None, 0, montant)]
            bilan['montant'] += montant
        piece = ecrire(journal_regle('DOTATION_AMORTISSEMENT'), jour, f'Dotations aux amortissements — {jour:%m/%Y}', lignes,
                       f'DOT-{jour:%Y-%m}', 'DOTATION_AMORTISSEMENT')
        EcheanceAmortissement.objects.filter(pk__in=[e.pk for es in par_immobilisation.values() for e in es]) \
            .update(statut='COMPTABILISEE', ecriture=piece)
        bilan['pieces'].append(piece)
    return bilan


# ---------------------------------------------------------------- Sorties : cession et mise au rebut (§ 3.3)

@transaction.atomic
def valider_sortie(sortie, user=None, data=None):
    """Sort le bien du parc : dotation complémentaire jusqu'à la date de sortie, valeur nette comptable en charge,
    plus ou moins-value, et facture du prix de cession à l'acquéreur. L'amortissement s'arrête."""
    from compta import services as cs
    from compta.models import FactureClient, LigneFactureClient, Reglement
    if sortie.statut != 'BROUILLON':
        raise ErreurMetier('Cette sortie est déjà validée.')
    try:
        sortie.controler()
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))
    immo, jour = sortie.immobilisation, sortie.date
    # Dotation complémentaire : les mois en retard, puis le mois de la sortie arrêté à sa date ; le reste du tableau tombe.
    # En unités d'œuvre, la routine crée ce complément sur les relevés arrêtés à la date de sortie (`arret`), comme
    # `dotations_jusqu_au` le calcule pour l'aperçu.
    for echeance, montant in ([] if immo.methode == 'UNITES' else immo.dotations_jusqu_au(jour)):
        if (echeance.date.year, echeance.date.month) != (jour.year, jour.month):
            continue
        if not montant:                                   # rien de couru ce mois-là : pas d'échéance à comptabiliser
            echeance.delete()
            continue
        echeance.cumul, echeance.vnc = echeance.cumul - echeance.montant + montant, echeance.vnc + echeance.montant - montant
        echeance.montant, echeance.date = montant, jour
        echeance.save()
    immo.echeances.filter(statut='PREVUE', date__gt=jour).delete()
    comptabiliser_dotations(jour, user, immo, report=jour, arret=jour)
    sommes = immo.sommes()
    brute, depreciation = immo.valeur_brute(sommes), immo.depreciation(sommes)
    sortie.amortissements = immo.amortissements_cumules(sommes)
    sortie.vnc = brute - depreciation - sortie.amortissements
    sortie.resultat = sortie.prix_cession - sortie.vnc
    libelle = f'{sortie.get_type_display()} — {immo.numero} {immo.designation}'
    ecrire(journal_regle('SORTIE_IMMOBILISATION'), jour, libelle, [
        (immo.compte_amortissement, None, sortie.amortissements, 0),
        # Le solde de dépréciation est soldé (§ 5.3.2) ; sans dépréciation, pas de ligne : le bien d'une catégorie sans
        # compte 29x sort comme avant.
        *([(immo.compte_depreciation, None, depreciation, 0)] if depreciation else []),
        (compte_regle('SORTIE_IMMOBILISATION', 'debit'), None, sortie.vnc, 0, {'usine': immo.usine}),
        (immo.compte_immobilisation, None, 0, brute)], sortie.numero, 'SORTIE_IMMOBILISATION')
    if sortie.prix_cession:
        facture = FactureClient.objects.create(client=sortie.acquereur, date=jour, objet=libelle[:150], sortie_immobilisation=sortie)
        LigneFactureClient.objects.create(facture=facture, libelle=libelle[:200], quantite=1, prix_unitaire=sortie.prix_cession,
                                          compte=compte_regle('CESSION_IMMOBILISATION', 'credit'))
        cs.valider_facture_client(facture, user)
        if sortie.compte_tresorerie_id:
            cs.valider_reglement(Reglement.objects.create(facture_client=facture, date=jour, montant=facture.reste(),
                                                          compte_tresorerie=sortie.compte_tresorerie), user)
    immo.statut = 'CEDEE' if sortie.type == 'CESSION' else 'REBUT'
    immo.save()
    sortie.statut = 'VALIDEE'
    sortie.save()
    journaliser(user, immo, sortie.get_type_display(), f'{sortie.numero} — valeur nette {montant_affiche(sortie.vnc)}, '
                                                       f'résultat {montant_affiche(sortie.resultat)}')
    return (f'{immo.numero} sortie du parc : valeur nette comptable {montant_affiche(sortie.vnc)}, '
            f'{"plus" if sortie.resultat >= 0 else "moins"}-value {montant_affiche(abs(sortie.resultat))}.')


# ---------------------------------------------------------------- Parc et tableau d'amortissement (écrans 3.1d et 3.2)

def tableau_annuel(immo):
    """Tableau d'amortissement par exercice : dotation, cumul et valeur nette en fin d'exercice, part déjà comptabilisée."""
    lignes = {}
    for e in immo.echeances.all():
        ligne = lignes.setdefault(e.date.year, {'exercice': e.date.year, 'dotation': ZERO, 'comptabilise': ZERO})
        ligne['dotation'] += e.montant
        ligne['comptabilise'] += e.montant if e.statut == 'COMPTABILISEE' else ZERO
        ligne['cumul'], ligne['vnc'] = e.cumul, e.vnc            # la dernière échéance de l'exercice donne sa clôture
    return list(lignes.values())


def tableau_previsionnel(immo):
    """Tableau par exercice d'une fiche pas encore en service, tel qu'il serait validé avec ses règles actuelles."""
    lignes, cumul = {}, immo.amortissements_anterieurs
    for jour, montant in immo.plan():
        cumul += montant
        ligne = lignes.setdefault(jour.year, {'exercice': jour.year, 'dotation': ZERO, 'comptabilise': ZERO})
        ligne['dotation'] += montant
        ligne['cumul'], ligne['vnc'] = cumul, immo.valeur - cumul
    return list(lignes.values())


def parc(statut=None, categorie=None, usine=None, recherche=''):
    """Vue d'ensemble du parc : indicateurs de pilotage et regroupements par catégorie et par site.

    `recherche` porte sur le numéro, la désignation ou le numéro de série."""
    immobilisations = Immobilisation.objects.select_related('categorie', 'usine').avec_valeurs()
    for champ, valeur in (('statut', statut), ('categorie', categorie), ('usine', usine)):
        if valeur:
            immobilisations = immobilisations.filter(**{champ: valeur})
    if recherche:
        immobilisations = immobilisations.filter(Q(numero__icontains=recherche) | Q(designation__icontains=recherche)
                                                 | Q(numero_serie__icontains=recherche))
    p = {'valeur_brute': ZERO, 'amortissements': ZERO, 'depreciations': ZERO, 'vnc': ZERO, 'en_service': 0,
         'a_mettre_en_service': 0, 'sorties': 0, 'valeur_sortie': ZERO, 'valeur_en_attente': ZERO, 'lignes': []}
    groupes = {'par_categorie': {}, 'par_site': {}}
    for i in immobilisations:
        sommes = i.sommes()
        brute, cumul, depreciation = i.valeur_brute(sommes), i.amortissements_cumules(sommes), i.depreciation(sommes)
        p['lignes'].append({'immobilisation': i, 'valeur_brute': brute, 'amortissements': cumul, 'depreciation': depreciation,
                            'vnc': i.vnc(sommes)})
        if i.statut == 'BROUILLON':
            p['a_mettre_en_service'] += 1
            p['valeur_en_attente'] += brute
            continue
        if i.statut != 'EN_SERVICE':
            p['sorties'] += 1
            p['valeur_sortie'] += brute
            continue
        p['en_service'] += 1
        cibles = [p] + [groupes[regroupement].setdefault(cle, {'libelle': cle, 'nombre': 0, 'valeur_brute': ZERO,
                                                              'amortissements': ZERO, 'depreciations': ZERO})
                        for regroupement, cle in (('par_categorie', str(i.categorie)),
                                                  ('par_site', str(i.usine) if i.usine else 'Sans site'))]
        for cible in cibles:
            cible['valeur_brute'] += brute
            cible['amortissements'] += cumul
            cible['depreciations'] += depreciation
        for g in cibles[1:]:
            g['nombre'] += 1
    p['vnc'] = p['valeur_brute'] - p['amortissements'] - p['depreciations']
    for regroupement, contenu in groupes.items():
        p[regroupement] = sorted(contenu.values(), key=lambda g: g['libelle'])
        for g in p[regroupement]:
            g['vnc'] = g['valeur_brute'] - g['amortissements'] - g['depreciations']
    return p


def rattacher(immo, user=None, data=None):
    """Le rattachement d'une immobilisation en service peut évoluer : les prochaines dotations le suivent."""
    from core.models import CentreCout, Usine
    if immo.statut != 'EN_SERVICE':
        raise ErreurMetier('Seule une immobilisation en service change de rattachement ; un brouillon se modifie directement.')
    data = data or {}
    avant = (immo.centre_cout, immo.usine, immo.localisation)
    if data.get('centre_cout'):
        immo.centre_cout = CentreCout.objects.get(pk=data['centre_cout'])
    if data.get('usine'):
        immo.usine = Usine.objects.get(pk=data['usine'])
    if data.get('localisation'):
        immo.localisation = data['localisation'].strip()[:100]
    if (immo.centre_cout, immo.usine, immo.localisation) == avant:
        raise ErreurMetier('Indiquez au moins un élément de rattachement à changer.')
    immo.save()
    journaliser(user, immo, 'Changement de rattachement',
                f'{avant[0] or "—"} / {avant[1] or "—"} → {immo.centre_cout or "—"} / {immo.usine or "—"}')
    return 'Rattachement modifié : il s\'applique aux dotations à venir.'


def mois_a_doter():
    """Mois proposé à l'ouverture de l'écran des dotations : le plus ancien qui reste à comptabiliser, sinon le mois en cours."""
    from django.utils import timezone
    en_retard = EcheanceAmortissement.objects.filter(statut='PREVUE', immobilisation__statut='EN_SERVICE').order_by('date').first()
    aujourdhui = timezone.localdate()
    if en_retard and en_retard.date <= fin_de_mois(aujourdhui.year, aujourdhui.month):
        return en_retard.date.replace(day=1)
    return aujourdhui.replace(day=1)


def pieces_du_mois(mois):
    """Pièces de dotation datées de ce mois : pour chacune, la ligne débit / crédit de chaque immobilisation (écran 3.4).

    Le rattachement analytique affiché est celui de la pièce, lu dans le journal analytique : il ne suit pas un
    changement de rattachement postérieur.
    """
    from core.models import Ecriture, EcritureAnalytique
    pieces = []
    for ecriture in Ecriture.objects.filter(piece=f'DOT-{mois:%Y-%m}').select_related('journal').order_by('date', 'id'):
        imputations = {a.libelle.split(' — ')[0]: a for a in EcritureAnalytique.objects.filter(
            ligne__ecriture=ecriture).select_related('centre_cout', 'usine')}
        lignes = {}
        for e in EcheanceAmortissement.objects.filter(ecriture=ecriture).select_related(
                'immobilisation__compte_dotation', 'immobilisation__compte_amortissement').order_by('immobilisation__numero'):
            imputation = imputations.get(f'Dotation {e.immobilisation.numero}')
            ligne = lignes.setdefault(e.immobilisation_id, {
                'immobilisation': e.immobilisation, 'montant': ZERO, 'centre_cout': imputation and imputation.centre_cout,
                'usine': imputation and imputation.usine})
            ligne['montant'] += e.montant
        debit = sum((l.debit for l in ecriture.lignes.all()), ZERO)
        credit = sum((l.credit for l in ecriture.lignes.all()), ZERO)
        pieces.append({'ecriture': ecriture, 'lignes': list(lignes.values()), 'debit': debit, 'credit': credit,
                       'equilibree': debit == credit})
    return pieces


# ---------------------------------------------------------------- Inventaire physique (§ 5.3.6)

def _pluriel(n, singulier, pluriel):
    return f'{n} {singulier if n < 2 else pluriel}'


@transaction.atomic
def preparer_inventaire(inv, user=None, data=None):
    """« Préparer » : une ligne à vérifier par bien en service du site (de tout le parc, sans site), avec la localisation
    que porte sa fiche ; le comptage commence."""
    if inv.statut != 'BROUILLON':
        raise ErreurMetier('Cet inventaire est déjà préparé : complétez ses lignes.')
    biens = Immobilisation.objects.filter(statut='EN_SERVICE').order_by('localisation', 'numero')
    if inv.usine_id:
        biens = biens.filter(usine_id=inv.usine_id)
    lignes = LigneInventaireImmobilisation.objects.bulk_create(
        LigneInventaireImmobilisation(inventaire=inv, immobilisation=i, designation=i.designation,
                                      localisation_attendue=i.localisation) for i in biens)
    inv.statut = 'EN_COURS'
    inv.save(update_fields=['statut'])
    journaliser(user, inv, 'Préparation', _pluriel(len(lignes), 'bien à compter', 'biens à compter'))
    return (f'{_pluriel(len(lignes), "bien à compter", "biens à compter")} : imprimez la feuille de comptage, puis '
            'saisissez le résultat ligne par ligne et ajoutez les biens trouvés sans fiche.')


@transaction.atomic
def cloturer_inventaire(inv, user=None, data=None):
    """« Clôturer » : refusée tant qu'un bien reste à vérifier. Les localisations constatées passent sur les fiches
    (journalisé) et l'état des écarts est arrêté ; aucune sortie n'en découle : mettre au rebut un bien manquant est une
    décision comptable, prise depuis l'état des écarts."""
    if inv.statut != 'EN_COURS':
        raise ErreurMetier('Cet inventaire est déjà clôturé.' if inv.statut == 'CLOTURE'
                           else 'Cet inventaire n\'a pas de biens à compter : préparez-le d\'abord.')
    restants = list(inv.lignes.filter(trouve='A_VERIFIER').values_list('immobilisation__numero', flat=True))
    if restants:
        n = len(restants)
        raise ErreurMetier(f'Clôture impossible : {n} {"bien reste" if n < 2 else "biens restent"} à vérifier '
                           f'({", ".join(restants[:10])}{", …" if n > 10 else ""}). Indiquez pour chacun s\'il a été trouvé.')
    reportees = 0
    for ligne in inv.lignes.filter(immobilisation__isnull=False, trouve='OUI').exclude(localisation='') \
            .select_related('immobilisation'):
        immo = ligne.immobilisation
        if ligne.localisation != immo.localisation:
            avant, immo.localisation = immo.localisation, ligne.localisation
            immo.save(update_fields=['localisation'])
            journaliser(user, immo, 'Localisation inventoriée', f'{avant or "—"} → {immo.localisation} (inventaire {inv.numero})')
            reportees += 1
    inv.statut = 'CLOTURE'
    inv.save(update_fields=['statut'])
    e = ecarts_inventaire(inv)
    bilan = (f'{_pluriel(len(e["manquants"]), "manquant", "manquants")}, '
             f'{_pluriel(len(e["non_repertories"]), "bien non répertorié", "biens non répertoriés")}, '
             f'{_pluriel(len(e["hors_service"]), "bien hors service", "biens hors service")}')
    journaliser(user, inv, 'Clôture', bilan)
    return (f'Inventaire clôturé : {_pluriel(reportees, "localisation reportée", "localisations reportées")} sur les fiches ; '
            f'{bilan}. Voyez l\'état des écarts.')


def ecarts_inventaire(inv):
    """État des écarts : biens attendus non trouvés, biens trouvés sans fiche, biens attendus trouvés hors service, et
    biens trouvés ailleurs qu'à leur localisation attendue (reportée sur la fiche à la clôture)."""
    lignes = list(inv.lignes.select_related('immobilisation__usine'))
    return {'manquants': [l for l in lignes if l.immobilisation_id and l.trouve == 'NON'],
            'non_repertories': [l for l in lignes if not l.immobilisation_id],
            'hors_service': [l for l in lignes if l.immobilisation_id and l.trouve == 'OUI' and l.etat == 'HORS_SERVICE'],
            'deplaces': [l for l in lignes if l.deplace()]}


def retirer_ligne_inventaire(ligne, user=None, data=None):
    """Retire un bien non répertorié saisi par erreur. Un bien attendu ne se retire pas : il est trouvé ou non, sans quoi
    l'état des écarts perdrait un manquant."""
    if ligne.immobilisation_id:
        raise ErreurMetier('Un bien attendu ne se retire pas de l\'inventaire : indiquez s\'il a été trouvé.')
    if ligne.inventaire.statut != 'EN_COURS':
        raise ErreurMetier('Cet inventaire est clôturé : ses lignes ne changent plus.')
    ligne.delete()
    return 'Bien non répertorié retiré de l\'inventaire.'
