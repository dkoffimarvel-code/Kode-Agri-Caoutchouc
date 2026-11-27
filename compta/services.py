"""Règles de gestion du module 8."""
import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import (ZERO, CompteTresorerie, ErreurMetier, LigneEcriture, MouvementTresorerie, Tiers, ecrire,
                         journaliser, lettrer, mouvement_tresorerie, param)
from .models import (CENT, EcheancePlan, EcheanceTresorerie, FactureFournisseur, LigneFacture, LigneReleve, PlanPeriodique,
                     Provision, ReleveBancaire, fin_de_mois)

ATTENTE, FOURNISSEURS_FG, TVA, ECART_ACHATS = '4081', '4012', '4452', '6058'
CLIENTS, GAIN_CHANGE, PERTE_CHANGE = '4111', '776', '676'


# ---------------------------------------------------------------- Facture sur réception (RG-8.1)

def a_facturer(fournisseur):
    """Réceptions validées et réceptions de frais logistiques du fournisseur, non encore facturées."""
    from achats.models import LigneReception
    from ventes.models import ChargeLogistique
    lignes = []
    for lr in LigneReception.objects.filter(reception__statut='VALIDEE', reception__commande__fournisseur=fournisseur,
                                            quantite_recue__gt=0).select_related('reception__commande', 'ligne__article'):
        reste = lr.quantite_recue - (lr.factures.exclude(facture__statut='BROUILLON').aggregate(t=Sum('quantite'))['t'] or ZERO)
        if reste > 0 and not lr.factures.filter(facture__statut='BROUILLON').exists():
            lignes.append({'lr': lr, 'reste': reste, 'montant': (reste * lr.ligne.prix_unitaire).quantize(CENT)})
    charges = ChargeLogistique.objects.filter(tiers=fournisseur, statut='A_FACTURER', factures__isnull=True)
    return lignes, list(charges)


@transaction.atomic
def creer_facture(fournisseur, reference, d, ligne_ids=(), charge_ids=(), user=None):
    """Prépare la facture à partir des réceptions cochées : quantités reçues et prix commandés sont proposés."""
    lignes, charges = a_facturer(fournisseur)
    lignes = [l for l in lignes if str(l['lr'].pk) in set(map(str, ligne_ids))]
    charges = [c for c in charges if str(c.pk) in set(map(str, charge_ids))]
    if not (lignes or charges):
        raise ErreurMetier('Cochez au moins une réception à facturer.')
    commandes = {l['lr'].reception.commande for l in lignes}
    if len({(c.devise, c.taux_change) for c in commandes}) > 1 or (commandes and charges and next(iter(commandes)).devise != 'XOF'):
        raise ErreurMetier('Une facture ne regroupe que des réceptions de même devise et de même taux de change.')
    cmd = next(iter(commandes), None)
    if FactureFournisseur.objects.filter(fournisseur=fournisseur, reference=reference).exists():
        raise ErreurMetier('Cette référence de facture existe déjà pour ce fournisseur.')
    f = FactureFournisseur.objects.create(fournisseur=fournisseur, reference=reference, date=d,
                                          devise=cmd.devise if cmd else 'XOF', taux_change=cmd.taux_change if cmd else 1)
    for l in lignes:
        lr = l['lr']
        LigneFacture.objects.create(facture=f, ligne_reception=lr, libelle=str(lr.ligne.article), centre_cout=lr.ligne.centre_cout,
                                    quantite=l['reste'], prix_unitaire=lr.ligne.prix_unitaire,
                                    quantite_attendue=l['reste'], prix_attendu=lr.ligne.prix_unitaire)
    for c in charges:
        LigneFacture.objects.create(facture=f, charge=c, libelle=f'{c.get_type_display()} — {c.libelle}'[:200], quantite=1,
                                    prix_unitaire=c.montant, quantite_attendue=1, prix_attendu=c.montant)
    journaliser(user, f, 'Création depuis les réceptions')
    return f


def _comptabiliser_facture(f):
    """Solde le compte d'attente ligne à ligne, constate l'écart, la TVA déductible et la dette."""
    t, tiers = f.taux_change, f.fournisseur
    lignes, ht = [], ZERO
    for l in f.lignes.select_related('compte', 'ligne_reception__reception__commande'):
        montant = (l.montant() * t).quantize(CENT)
        ht += montant
        if l.quantite_attendue is None:                       # ligne libre : charge directe
            # Une ligne libre sur le compte d'attente solde des frais d'approche reçus (dossier d'import).
            lignes.append((l.compte, tiers if l.compte.numero == ATTENTE else None, montant, 0))
            continue
        taux_reception = l.ligne_reception.reception.commande.taux_change if l.ligne_reception_id else Decimal(1)
        attente = (l.attendu() * taux_reception).quantize(CENT)
        lignes.append((ATTENTE, tiers, attente, 0))
        ecart = montant - attente
        lignes.append((ECART_ACHATS, None, max(ecart, ZERO), max(-ecart, ZERO)))
    tva = (ht * f.taux_tva / 100).quantize(CENT)
    lignes.append((TVA, None, tva, 0))
    lignes.append((FOURNISSEURS_FG, tiers, 0, ht + tva))
    ecrire('ACH', f.date, f'Facture {f.reference} — {tiers.nom}', lignes, f.numero)
    for l in f.lignes.filter(charge__isnull=False).select_related('charge'):
        l.charge.statut = 'FACTUREE'
        l.charge.save()
    f.statut = 'VALIDEE'
    f.save()


@transaction.atomic
def valider_facture(f, user=None, data=None):
    """Rapprochement commande / réception / facture : au-delà de la tolérance, la facture attend un contrôle."""
    if f.statut != 'BROUILLON':
        raise ErreurMetier('Cette facture a déjà été soumise au rapprochement.')
    lignes = list(f.lignes.all())
    if not lignes:
        raise ErreurMetier('La facture ne comporte aucune ligne.')
    if any(l.hors_tolerance() for l in lignes):
        f.statut = 'EN_CONTROLE'
        f.save()
        journaliser(user, f, 'Mise en attente de contrôle', f'Écart {f.ecart()} {f.devise}')
        return 'Écart de prix ou de quantité au-delà de la tolérance : la facture est en attente de contrôle.'
    _comptabiliser_facture(f)
    journaliser(user, f, 'Validation')
    return 'Facture rapprochée et comptabilisée.'


@transaction.atomic
def accepter_ecart(f, user=None, data=None):
    if f.statut != 'EN_CONTROLE':
        raise ErreurMetier('Cette facture n\'est pas en attente de contrôle.')
    f.ecart_accepte = True
    _comptabiliser_facture(f)
    journaliser(user, f, 'Écart accepté', (data or {}).get('motif', ''))
    return 'Écart accepté : il est porté au compte « écarts sur achats ».'


def rejeter_facture(f, user=None, data=None):
    if f.statut != 'EN_CONTROLE':
        raise ErreurMetier('Cette facture n\'est pas en attente de contrôle.')
    f.statut = 'BROUILLON'
    f.save()
    journaliser(user, f, 'Renvoi en correction', (data or {}).get('motif', ''))
    return 'Facture renvoyée en brouillon pour correction.'


# ---------------------------------------------------------------- Règlements, encaissements, écarts de change

@transaction.atomic
def valider_reglement(r, user=None, data=None):
    r.refresh_from_db()
    if r.statut != 'BROUILLON':
        raise ErreurMetier('Ce règlement est déjà validé.')
    f, ct, tiers = r.facture, r.compte_tresorerie, r.tiers()
    if r.montant > f.reste():
        raise ErreurMetier(f'Le montant dépasse le reste dû ({f.reste()} {f.devise}).')
    if ct.devise not in (f.devise, 'XOF'):
        raise ErreurMetier('Le compte de trésorerie doit être en FCFA ou dans la devise de la facture.')
    if f.devise == 'XOF' and r.taux_change != 1:
        raise ErreurMetier('Une facture en FCFA se règle au taux 1.')
    au_cours_facture = (r.montant * f.taux_change).quantize(CENT)       # valeur de la créance ou de la dette soldée
    au_cours_du_jour = (r.montant * r.taux_change).quantize(CENT)       # valeur effectivement encaissée ou décaissée
    reference = r.reference or r.numero
    lib = f'{r.sens()} {r.numero} — {tiers.nom}'
    if r.facture_vente_id:
        ecart = au_cours_du_jour - au_cours_facture                     # gain si le cours a monté
        ecrire('TRE', r.date, lib, [(ct.compte, None, au_cours_du_jour, 0), (CLIENTS, tiers, 0, au_cours_facture),
                                    (GAIN_CHANGE, None, 0, max(ecart, ZERO)), (PERTE_CHANGE, None, max(-ecart, ZERO), 0)],
               f.numero)
        signe = 1
    else:
        ecart = au_cours_facture - au_cours_du_jour                     # gain si le cours a baissé
        ecrire('TRE', r.date, lib, [(FOURNISSEURS_FG, tiers, au_cours_facture, 0), (ct.compte, None, 0, au_cours_du_jour),
                                    (GAIN_CHANGE, None, 0, max(ecart, ZERO)), (PERTE_CHANGE, None, max(-ecart, ZERO), 0)],
               f.numero)
        signe = -1
    mouvement_tresorerie(ct, r.date, lib, reference, signe * (r.montant if ct.devise == f.devise else au_cours_du_jour),
                         signe * au_cours_du_jour)
    r.ecart_change, r.statut = ecart, 'VALIDE'
    r.save()
    if f.reste() <= 0:
        if r.facture_fournisseur_id:
            f.statut = 'PAYEE'
            f.save()
        lettrer(tiers, f.numero)
    journaliser(user, r, 'Validation', f'Écart de change {ecart}' if ecart else '')
    return f'{r.sens()} comptabilisé' + (f' — écart de change de {ecart:.0f} FCFA.' if ecart else '.')


# ---------------------------------------------------------------- Rapprochement bancaire (RG-8.5)

def _nombre(v):
    try:
        return Decimal(str(v).replace(' ', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ValueError(f'montant illisible « {v} »')


def _date(v):
    for f in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
        try:
            return datetime.strptime(str(v).strip()[:10], f).date()
        except ValueError:
            pass
    raise ValueError(f'date illisible « {v} »')


@transaction.atomic
def importer_releve(ct, fichier, nom):
    """Fichier CSV : Date ; Libellé ; Référence ; Montant (négatif pour un débit)."""
    texte = fichier.read()
    if isinstance(texte, bytes):
        try:
            texte = texte.decode('utf-8-sig')
        except UnicodeDecodeError:
            texte = texte.decode('latin-1')
    sep = ';' if texte.count(';') >= texte.count(',') else ','
    lignes = [l for l in csv.reader(io.StringIO(texte), delimiter=sep) if any(c.strip() for c in l)]
    if len(lignes) < 2:
        raise ErreurMetier('Le relevé est vide.')
    releve = ReleveBancaire.objects.create(compte_tresorerie=ct, fichier=nom[:150])
    for i, l in enumerate(lignes[1:], start=2):
        try:
            if len(l) < 4:
                raise ValueError('4 colonnes attendues')
            LigneReleve.objects.create(releve=releve, date=_date(l[0]), libelle=l[1].strip()[:200],
                                       reference=l[2].strip()[:60], montant=_nombre(l[3]))
        except ValueError as e:
            raise ErreurMetier(f'Ligne {i} du relevé : {e}.')
    rapprocher(releve)
    return releve


def candidats(ligne):
    """Mouvements non rapprochés du même compte, de même montant et de date voisine, dans les tolérances."""
    tol, jours = param('TOLERANCE_RAPPROCHEMENT'), int(param('JOURS_RAPPROCHEMENT'))
    return MouvementTresorerie.objects.filter(
        compte_tresorerie=ligne.releve.compte_tresorerie, ligne_releve__isnull=True,
        montant__range=(ligne.montant - tol, ligne.montant + tol),
        date__range=(ligne.date - timedelta(days=jours), ligne.date + timedelta(days=jours)))


def rapprocher(releve, user=None, data=None):
    """Associe chaque ligne à un mouvement sur montant, date de valeur et référence ; le doute reste en suspens."""
    n = 0
    for ligne in releve.lignes.filter(mouvement__isnull=True):
        possibles = list(candidats(ligne))
        ref = ligne.reference.strip().lower()
        par_reference = [m for m in possibles if ref and (ref in m.reference.lower() or m.reference.lower() in
                                                          (ref + ' ' + ligne.libelle.lower()))]
        choix = par_reference[0] if len(par_reference) == 1 else possibles[0] if len(possibles) == 1 and not ref else None
        if choix:
            ligne.mouvement = choix
            ligne.save()
            n += 1
    return f'{n} ligne(s) rapprochée(s) ; {releve.en_suspens()} en suspens.'


def rapprocher_manuellement(ligne, mouvement_id):
    if ligne.mouvement_id:
        raise ErreurMetier('Cette ligne est déjà rapprochée.')
    m = MouvementTresorerie.objects.filter(pk=mouvement_id, compte_tresorerie=ligne.releve.compte_tresorerie,
                                           ligne_releve__isnull=True).first()
    if not m:
        raise ErreurMetier('Ce mouvement n\'est pas disponible au rapprochement.')
    ligne.mouvement, ligne.manuel = m, True
    ligne.save()


def annuler_rapprochement(ligne):
    ligne.mouvement, ligne.manuel = None, False
    ligne.save()


# ---------------------------------------------------------------- Planning de trésorerie (§ 8.6.4)

RUBRIQUES = dict(EcheanceTresorerie.RUBRIQUES)
ENTREES = {'PRODUITS'}


def flux_prevus(aujourdhui):
    """Échéances engagées : (date, rubrique, nature, montant FCFA positif, devise, montant en devise)."""
    from achats.models import LigneReception
    from planteurs.models import FactureAchatFDT
    from ventes.models import ChargeLogistique, FactureVente, SousContrat
    delai = timedelta(days=int(param('DELAI_PAIEMENT')))
    flux = []
    for f in FactureAchatFDT.objects.filter(statut__in=('VALIDEE', 'EN_PAIEMENT')):
        flux.append((f.date, 'CHARGES', 'Achats fond de tasse', f.net_a_payer, 'XOF', f.net_a_payer))
    for f in FactureFournisseur.objects.filter(statut='VALIDEE').select_related('fournisseur'):
        nature = 'Transport et services extérieurs' if f.fournisseur.type == 'TRANSITAIRE' else 'Achats et frais généraux'
        flux.append((f.echeance, 'CHARGES', nature, f.reste() * f.taux_change, f.devise, f.reste()))
    for c in ChargeLogistique.objects.filter(statut='A_FACTURER', factures__isnull=True):
        flux.append((c.date + delai, 'CHARGES', 'Transport et services extérieurs', c.montant, 'XOF', c.montant))
    for lr in LigneReception.objects.filter(reception__statut='VALIDEE', factures__isnull=True, quantite_recue__gt=0) \
            .select_related('reception__commande', 'ligne'):
        cmd = lr.reception.commande
        devise = (lr.quantite_recue * lr.ligne.prix_unitaire).quantize(CENT)
        flux.append((lr.reception.date + delai, 'CHARGES', 'Achats et frais généraux', devise * cmd.taux_change, cmd.devise, devise))
    for f in FactureVente.objects.all():
        if f.reste() > 0:
            flux.append((f.echeance or f.date + delai, 'PRODUITS', 'Ventes export', f.reste() * f.taux_change, f.devise, f.reste()))
    for sc in SousContrat.objects.filter(statut__in=('VALIDE', 'EXPEDIE')):
        flux.append((sc.date_embarquement() + delai, 'PRODUITS', 'Exposition export à convertir',
                     sc.montant() * sc.taux_change, sc.devise(), sc.montant()))
    for p in PlanPeriodique.objects.filter(type='ABONNEMENT', solde=False):
        # La facture réelle est attendue au terme de l'abonnement.
        fin = fin_de_mois(_ajouter_mois(p.date_debut, p.nb_periodes - 1))
        flux.append((fin, 'CHARGES', f'Charges abonnées — {p.libelle}', p.montant_total, 'XOF', p.montant_total))
    for e in EcheanceTresorerie.objects.filter(realisee=False):
        flux.append((e.date, e.rubrique, e.nature, e.montant, 'XOF', e.montant))
    # Une échéance dépassée et non dénouée pèse sur la première période.
    return [(max(d, aujourdhui), r, n, Decimal(m).quantize(Decimal('1')), dv, md) for d, r, n, m, dv, md in flux if m]


def _ajouter_mois(d, n):
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def planning(vue='mois', aujourdhui=None):
    aujourdhui = aujourdhui or timezone.localdate()
    if vue == 'semaine':
        lundi = aujourdhui - timedelta(days=aujourdhui.weekday())
        periodes = [(lundi + timedelta(weeks=i), lundi + timedelta(weeks=i, days=6)) for i in range(8)]
        libelles = [f'Sem. {d:%d/%m}' for d, _ in periodes]
    else:
        debuts = [_ajouter_mois(aujourdhui, i) for i in range(6)]
        periodes = [(d, fin_de_mois(d)) for d in debuts]
        libelles = [f'{d:%m/%Y}' for d in debuts]
    n = len(periodes)

    def indice(d):
        return next((i for i, (a, b) in enumerate(periodes) if a <= d <= b), None)

    tableau = {r: {} for r in RUBRIQUES}
    for d, rubrique, nature, montant, _, _ in flux_prevus(aujourdhui):
        i = indice(d)
        if i is not None:
            tableau[rubrique].setdefault(nature, [ZERO] * n)[i] += montant
    rubriques, net = [], [ZERO] * n
    for code, lib in EcheanceTresorerie.RUBRIQUES:
        natures = sorted(tableau[code].items())
        totaux = [sum((v[i] for _, v in natures), ZERO) for i in range(n)]
        signe = 1 if code in ENTREES else -1
        net = [a + signe * b for a, b in zip(net, totaux)]
        rubriques.append({'libelle': lib, 'entree': code in ENTREES, 'natures': natures, 'totaux': totaux})
    initial = sum((ct.contre_valeur() for ct in CompteTresorerie.objects.filter(actif=True)), ZERO)
    seuil, cumul, soldes = param('SEUIL_TRESORERIE'), initial, []
    for v in net:
        cumul += v
        soldes.append((cumul, cumul < seuil))
    return {'libelles': libelles, 'rubriques': rubriques, 'net': net, 'soldes': soldes, 'initial': initial, 'seuil': seuil,
            'alerte': any(a for _, a in soldes)}


def position_change(aujourdhui=None):
    """Exposition par devise : créances et ventes à facturer, dettes, soldes des comptes en devise."""
    aujourdhui = aujourdhui or timezone.localdate()
    positions = {}
    for d, rubrique, nature, _, devise, montant in flux_prevus(aujourdhui):
        if devise != 'XOF':
            p = positions.setdefault(devise, {'a_recevoir': ZERO, 'a_payer': ZERO, 'tresorerie': ZERO})
            p['a_recevoir' if rubrique in ENTREES else 'a_payer'] += montant
    for ct in CompteTresorerie.objects.filter(actif=True).exclude(devise='XOF'):
        positions.setdefault(ct.devise, {'a_recevoir': ZERO, 'a_payer': ZERO, 'tresorerie': ZERO})['tresorerie'] += ct.solde()
    return [dict(p, devise=d, nette=p['a_recevoir'] + p['tresorerie'] - p['a_payer']) for d, p in sorted(positions.items())]


# ---------------------------------------------------------------- Arrêtés (§ 8.7)

SCHEMAS = {  # type : (compte de régularisation, la charge ou le produit est-il débité à la clôture ?)
    'CCA': ('476', False), 'PCA': ('477', True), 'CAP': ('4082', True), 'PAR': ('4181', False)}


@transaction.atomic
def valider_regularisation(reg, user=None, data=None):
    """Comptabilise la régularisation à la clôture et son extourne à l'ouverture suivante (RG-8.6)."""
    if reg.statut != 'BROUILLON':
        raise ErreurMetier('Cette régularisation est déjà comptabilisée.')
    contrepartie, resultat_debite = SCHEMAS[reg.type]
    m, tiers = reg.montant, reg.tiers if reg.type in ('CAP', 'PAR') else None
    cloture = [(reg.compte, None, m if resultat_debite else 0, 0 if resultat_debite else m),
               (contrepartie, tiers, 0 if resultat_debite else m, m if resultat_debite else 0)]
    ecrire('OD', reg.date, f'{reg.get_type_display()} — {reg.libelle}', cloture, reg.numero)
    ecrire('OD', reg.date_extourne(), f'Extourne — {reg.get_type_display()} — {reg.libelle}',
           [(c, t, cr, db) for c, t, db, cr in cloture], reg.numero)
    reg.statut = 'VALIDE'
    reg.save()
    journaliser(user, reg, 'Comptabilisation et extourne')


@transaction.atomic
def generer_plans(mois, user=None):
    """Routine mensuelle : quote-part des abonnements et étalement des charges à répartir."""
    mois = mois.replace(day=1)
    n = 0
    for p in PlanPeriodique.objects.filter(solde=False, date_debut__lte=fin_de_mois(mois)):
        if p.echeances.filter(mois=mois).exists() or p.echeances.count() >= p.nb_periodes:
            continue
        montant = p.reste() if p.echeances.count() == p.nb_periodes - 1 else p.quote_part()
        credit = '4086' if p.type == 'ABONNEMENT' else '2021'
        ecrire('OD', fin_de_mois(mois), f'{p.get_type_display()} {mois:%m/%Y} — {p.libelle}',
               [(p.compte, None, montant, 0), (credit, None, 0, montant)], f'PLAN-{p.pk}')
        EcheancePlan.objects.create(plan=p, mois=mois, montant=montant)
        if p.type == 'ETALEMENT' and p.reste() <= 0:
            p.solde = True
            p.save()
        n += 1
    return n


@transaction.atomic
def solder_abonnement(p, user=None, data=None):
    """Réception de la facture réelle : l'abonnement cumulé est soldé, l'écart éventuel passe en charge."""
    if p.type != 'ABONNEMENT' or p.solde:
        raise ErreurMetier('Seul un abonnement en cours peut être soldé.')
    data = data or {}
    tiers = Tiers.objects.filter(pk=data.get('fournisseur') or 0).first()
    if not tiers or not data.get('montant'):
        raise ErreurMetier('Indiquez le fournisseur et le montant de la facture réelle.')
    reel, cumul = _nombre(data['montant']), p.cumul()
    d = date.fromisoformat(data['date']) if data.get('date') else timezone.localdate()
    ecart = reel - cumul
    ecrire('ACH', d, f'Facture réelle — {p.libelle}',
           [('4086', None, cumul, 0), (p.compte, None, max(ecart, ZERO), max(-ecart, ZERO)), (FOURNISSEURS_FG, tiers, 0, reel)],
           f'PLAN-{p.pk}')
    p.solde = True
    p.save()
    journaliser(user, p, 'Abonnement soldé', f'Facture {reel}, cumul abonné {cumul}')
    return f'Abonnement soldé : écart de {ecart:.0f} FCFA avec le cumul abonné.'


@transaction.atomic
def doter_provision(p, user=None, data=None):
    if p.statut != 'BROUILLON':
        raise ErreurMetier('Cette provision est déjà dotée.')
    ecrire('OD', p.date, f'Dotation — {p.libelle}', [('6911', None, p.montant, 0), (Provision.COMPTES[p.type], p.tiers, 0, p.montant)],
           p.numero)
    p.statut = 'DOTEE'
    p.save()
    journaliser(user, p, 'Dotation')


@transaction.atomic
def reprendre_provision(p, user=None, data=None):
    """Reprise totale ou partielle (risque levé, recouvrement, stock repris)."""
    if p.statut != 'DOTEE':
        raise ErreurMetier('Seule une provision dotée peut être reprise.')
    data = data or {}
    montant = _nombre(data['montant']) if data.get('montant') else p.solde()
    if montant <= 0 or montant > p.solde():
        raise ErreurMetier(f'Montant de reprise invalide : il reste {p.solde()} de provision.')
    d = date.fromisoformat(data['date']) if data.get('date') else timezone.localdate()
    ecrire('OD', d, f'Reprise — {p.libelle}', [(Provision.COMPTES[p.type], p.tiers, montant, 0), ('791', None, 0, montant)], p.numero)
    p.repris += montant
    if p.solde() <= 0:
        p.statut = 'REPRISE'
    p.save()
    journaliser(user, p, 'Reprise', str(montant))


# ---------------------------------------------------------------- États comptables

def balance(debut, fin):
    lignes = LigneEcriture.objects.filter(ecriture__date__lte=fin).values('compte__numero', 'compte__libelle', 'compte_id') \
        .annotate(report_d=Sum('debit', filter=Q(ecriture__date__lt=debut)), report_c=Sum('credit', filter=Q(ecriture__date__lt=debut)),
                  d=Sum('debit', filter=Q(ecriture__date__gte=debut)), c=Sum('credit', filter=Q(ecriture__date__gte=debut))) \
        .order_by('compte__numero')
    resultat = []
    for l in lignes:
        report = (l['report_d'] or ZERO) - (l['report_c'] or ZERO)
        d, c = l['d'] or ZERO, l['c'] or ZERO
        resultat.append(dict(l, report=report, d=d, c=c, solde=report + d - c))
    return resultat, sum((l['d'] for l in resultat), ZERO), sum((l['c'] for l in resultat), ZERO)


def balance_agee_clients(aujourdhui=None):
    """Créances clients non encaissées par ancienneté d'échéance (appui des provisions pour créances douteuses)."""
    from ventes.models import FactureVente
    aujourdhui = aujourdhui or timezone.localdate()
    clients = {}
    for f in FactureVente.objects.select_related('client'):
        reste = (f.reste() * f.taux_change).quantize(Decimal('1'))
        if reste <= 0:
            continue
        retard = (aujourdhui - (f.echeance or f.date)).days
        ligne = clients.setdefault(f.client, [ZERO] * 5)
        ligne[0 if retard <= 0 else 1 if retard <= 30 else 2 if retard <= 60 else 3 if retard <= 90 else 4] += reste
    return [{'client': c, 'tranches': t, 'total': sum(t, ZERO)} for c, t in sorted(clients.items(), key=lambda x: x[0].nom)]


def biens_recus_non_factures():
    """Solde du compte d'attente par tiers : ce qui est reçu et pas encore facturé."""
    lignes = LigneEcriture.objects.filter(compte__numero=ATTENTE).values('tiers__id', 'tiers__code', 'tiers__nom') \
        .annotate(d=Sum('debit'), c=Sum('credit')).order_by('tiers__nom')
    resultat = [dict(l, solde=(l['c'] or ZERO) - (l['d'] or ZERO)) for l in lignes]
    return [l for l in resultat if l['solde']], sum((l['solde'] for l in resultat), ZERO)
