"""Règles de gestion du module 8."""
import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import (ZERO, CompteTresorerie, ErreurMetier, LigneEcriture, MouvementStock, MouvementTresorerie, Tiers,
                         arrondi, axes_de, code_devise_societe, comptabiliser, comptabiliser_stock, compte_regle,
                         ecrire, en_devise_societe, est_locale, journal_regle, journaliser, lettrer, mode_inventaire,
                         montant_affiche, mouvement, mouvement_tresorerie, param)
from production.services import sortir_colis, ventilation_par_grade
from .models import (CENT, Avoir, EcheancePlan, EcheanceTresorerie, FactureClient, FactureFournisseur, ImputationAvoir,
                     LigneAvoir, LigneFacture, LigneFactureClient, LigneReleve, PlanPeriodique, ReleveBancaire, fin_de_mois)


# ---------------------------------------------------------------- Comptes : tout vient du paramétrage

def compte_porteur(piece, tiers, cote):
    """Compte sur lequel une pièce a constaté une dette ('credit') ou une créance ('debit').

    Les opérations suivantes (facture d'une réception, règlement, reprise) s'imputent sur ce compte-là,
    même si le paramétrage a changé entre-temps.
    """
    ligne = LigneEcriture.objects.filter(ecriture__piece=piece, tiers=tiers, **{f'{cote}__gt': 0}) \
        .select_related('compte').order_by('id').first()
    return ligne.compte if ligne else None


def comptes_attente():
    """Comptes d'attente « biens reçus non facturés » crédités par les réceptions."""
    return {compte_regle(e, 'credit') for e in ('RECEPTION_ACHAT', 'RECEPTION_FDT', 'CHARGE_LOGISTIQUE')}


def compte_fournisseur(tiers, investissement=False):
    """Compte de la dette : celui de la fiche du tiers, sinon le compte des fournisseurs — d'investissements pour une
    facture qui porte une immobilisation (§ 8.4.1)."""
    return tiers.compte_tiers or compte_regle('ACQUISITION_IMMOBILISATION' if investissement else 'FACTURE_FOURNISSEUR', 'credit')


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
    _refuser_generique(fournisseur)
    lignes, charges = a_facturer(fournisseur)
    lignes = [l for l in lignes if str(l['lr'].pk) in set(map(str, ligne_ids))]
    charges = [c for c in charges if str(c.pk) in set(map(str, charge_ids))]
    if not (lignes or charges):
        raise ErreurMetier('Cochez au moins une réception à facturer.')
    commandes = {l['lr'].reception.commande for l in lignes}
    if len({(c.devise, c.taux_change) for c in commandes}) > 1 or \
            (commandes and charges and not est_locale(next(iter(commandes)).devise)):
        raise ErreurMetier('Une facture ne regroupe que des réceptions de même devise et de même taux de change.')
    cmd = next(iter(commandes), None)
    if FactureFournisseur.objects.filter(fournisseur=fournisseur, reference=reference).exists():
        raise ErreurMetier('Cette référence de facture existe déjà pour ce fournisseur.')
    f = FactureFournisseur.objects.create(fournisseur=fournisseur, reference=reference, date=d,
                                          devise=cmd.devise if cmd else code_devise_societe(),
                                          taux_change=cmd.taux_change if cmd else 1)
    for l in lignes:
        lr = l['lr']
        libelle = ' — '.join(filter(None, (str(lr.ligne.article), lr.ligne.precision)))[:200]     # n° de conteneur (M5-1)
        LigneFacture.objects.create(facture=f, ligne_reception=lr, libelle=libelle, centre_cout=lr.ligne.centre_cout,
                                    quantite=l['reste'], prix_unitaire=lr.ligne.prix_unitaire,
                                    quantite_attendue=l['reste'], prix_attendu=lr.ligne.prix_unitaire,
                                    categorie_immobilisation=_categorie_proposee(lr))
    for c in charges:
        LigneFacture.objects.create(facture=f, charge=c, libelle=f'{c.get_type_display()} — {c.libelle}'[:200], quantite=1,
                                    prix_unitaire=c.montant, quantite_attendue=1, prix_attendu=c.montant)
    journaliser(user, f, 'Création depuis les réceptions')
    return f


def _categorie_proposee(ligne_reception):
    """Réception d'un investissement : la catégorie d'immobilisations qui utilise le compte où elle est entrée à l'actif."""
    from immobilisations.models import CategorieImmobilisation
    if not ligne_reception.immobilisable():
        return None
    compte = ligne_reception.compte_debit
    categories = CategorieImmobilisation.objects.filter(actif=True).filter(
        Q(compte_immobilisation=compte) | Q(compte_en_cours=compte))
    return categories.first() if categories.count() == 1 else None


def _comptabiliser_facture(f):
    """Solde le compte d'attente ligne à ligne, constate l'écart, la TVA déductible et la dette.

    Une ligne immobilisable entre à l'actif (§ 8.4.1) : son écart de prix fait partie du coût d'acquisition, sa TVA va au
    compte de TVA récupérable sur immobilisations, et sa fiche est créée une fois la facture comptabilisée. Rattachée à une
    fiche (§ 5.3.5), elle porte sa valeur au compte de celle-ci — d'immobilisation si elle est en service —, une réception
    reçue sur un autre compte d'actif y étant virée dans la même écriture.
    """
    from immobilisations.services import compte_de_la_ligne, immobiliser_ligne
    t, tiers = f.taux_change, f.fournisseur
    attentes = comptes_attente()
    lignes, ht, ht_immobilise, immobilisees = [], ZERO, ZERO, []
    toutes = list(f.lignes.select_related('compte', 'charge', 'categorie_immobilisation', 'immobilisation__categorie',
                                          'immobilisation__compte_immobilisation', 'immobilisation__compte_acquisition',
                                          'immobilisation__compte_en_cours', 'ligne_reception__reception__commande',
                                          'ligne_reception__compte_debit'))
    for l in toutes:
        try:
            l.controler_immobilisable()
        except ValidationError as e:
            raise ErreurMetier(' '.join(e.messages))
    for l in toutes:
        montant = (l.montant() * t).quantize(CENT)
        ht += montant
        categorie = l.categorie_immobilisation
        if categorie is not None:
            ht_immobilise += montant
        if categorie is not None and l.quantite_attendue is None:           # acquisition en ligne libre
            actif = compte_de_la_ligne(l, categorie.compte_en_cours or categorie.compte_immobilisation)
            lignes.append((actif, None, montant, 0))
            immobilisees.append((l, actif, montant))
            continue
        if l.contrat_maintenance_id:                          # forfait de maintenance : la charge de sa période (§ 10.6)
            lignes.append((l.compte, None, montant, 0, {'centre_cout': l.centre_cout, 'quantite': l.quantite, 'taux_tva': f.taux_tva}))
            continue
        if l.quantite_attendue is None:                       # ligne libre : charge directe
            # Sur un compte d'attente, elle solde des frais d'approche reçus (dossier d'import).
            axes = {'centre_cout': l.centre_cout, 'quantite': l.quantite, 'taux_tva': f.taux_tva, 'zone': l.zone}
            lignes.append((l.compte, tiers if l.compte in attentes else None, montant, 0,
                           None if l.compte in attentes else axes))
            continue
        if l.ligne_reception_id:
            reception = l.ligne_reception.reception
            piece, evenement, taux_reception = reception.numero, 'RECEPTION_ACHAT', reception.commande.taux_change
            origine = axes_de(piece, l.ligne_reception.ligne.article)
        else:
            piece, evenement, taux_reception = l.charge.numero, 'CHARGE_LOGISTIQUE', Decimal(1)
            origine = axes_de(piece)
        attente = compte_porteur(piece, tiers, 'credit') or compte_regle(evenement, 'credit')
        attendu = (l.attendu() * taux_reception).quantize(CENT)
        lignes.append((attente, tiers, attendu, 0))
        ecart = montant - attendu                             # charge si défavorable, produit si favorable
        if categorie is not None:                             # investissement reçu : l'écart fait partie du coût d'acquisition
            actif, recu = l.ligne_reception.compte_debit, l.ligne_reception.ligne
            lignes.append((actif, None, max(ecart, ZERO), max(-ecart, ZERO)))
            valeur = montant + (recu.frais_ventiles * l.quantite / recu.quantite).quantize(CENT)
            cible = compte_de_la_ligne(l, actif)
            if cible != actif:                                # au compte de la fiche rattachée (§ 5.3.5)
                lignes += [(cible, None, valeur, 0), (actif, None, 0, valeur)]
            immobilisees.append((l, cible, valeur))
            continue
        # Analytique : l'écart suit l'imputation de la réception (centre, activité), sauf achat resté en stock.
        if ecart > 0:
            lignes.append((compte_regle('ECART_ACHATS', 'debit'), None, ecart, 0, origine))
        elif ecart < 0:
            lignes.append((compte_regle('ECART_ACHATS', 'credit'), None, 0, -ecart, origine))
    tva = (ht * f.taux_tva / 100).quantize(CENT)
    if tva:
        position = tiers.position()
        if position.compte_tva_deductible is None:
            raise ErreurMetier(f'La position fiscale « {position.libelle} » n\'a pas de compte de TVA déductible.')
        tva_immobilisee = (ht_immobilise * f.taux_tva / 100).quantize(CENT)
        lignes.append((position.compte_tva_immobilisations or position.compte_tva_deductible, None, tva_immobilisee, 0))
        lignes.append((position.compte_tva_deductible, None, tva - tva_immobilisee, 0))
    lignes.append((compte_fournisseur(tiers, investissement=bool(ht_immobilise)), tiers, 0, ht + tva))
    ecrire(journal_regle('FACTURE_FOURNISSEUR'), f.date, f'Facture {f.reference} — {tiers.nom}', lignes, f.numero,
           'FACTURE_FOURNISSEUR')
    for l, actif, valeur in immobilisees:
        immobiliser_ligne(l, actif, valeur)
    for l in f.lignes.filter(charge__isnull=False).select_related('charge'):
        l.charge.statut = 'FACTUREE'
        l.charge.save()
    f.statut = 'VALIDEE'
    f.save()


def _refuser_generique(fournisseur):
    from achats.models import GENERIQUE, est_generique
    if est_generique(fournisseur):
        raise ErreurMetier(f'{GENERIQUE} ne reçoit pas de facture : elle se saisit au nom du fournisseur réel.')


@transaction.atomic
def valider_facture(f, user=None, data=None):
    """Rapprochement commande / réception / facture : au-delà de la tolérance, la facture attend un contrôle. D'un seul
    tenant : un échec après l'écriture (fiche d'immobilisation, complément de valeur…) n'en laisse rien."""
    if f.statut != 'BROUILLON':
        raise ErreurMetier('Cette facture a déjà été soumise au rapprochement.')
    _refuser_generique(f.fournisseur)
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
    return 'Écart accepté : il est porté au compte d\'écart sur achats de la règle de comptabilisation.'


def rejeter_facture(f, user=None, data=None):
    if f.statut != 'EN_CONTROLE':
        raise ErreurMetier('Cette facture n\'est pas en attente de contrôle.')
    f.statut = 'BROUILLON'
    f.save()
    journaliser(user, f, 'Renvoi en correction', (data or {}).get('motif', ''))
    return 'Facture renvoyée en brouillon pour correction.'


# ---------------------------------------------------------------- Ventes locales (§ 8.3)

def _vendable(colis, client):
    return colis.specifie and not colis.expedie and not colis.equivalent_id and colis.respecte(client)


def colis_vendables(facture, article=None):
    """Colis proposés à une vente locale : qualifiés par le laboratoire, en stock, libres de tout conteneur,
    non réservés par une autre facture et conformes aux exigences de la fiche du client (RG-5.11, RG-5.15)."""
    from production.models import Colis
    qs = Colis.objects.filter(specifie=True, expedie=False, equivalent__isnull=True) \
        .exclude(ventes_locales__retourne=False) \
        .select_related('article', 'entrepot', 'of').order_by('article__code', 'date', 'id')
    if article is not None:
        qs = qs.filter(article=article)
    return [c for c in qs if _vendable(c, facture.client)]


@transaction.atomic
def ajouter_colis(facture, colis_ids, prix_kg, user=None):
    """Ajoute des colis à la facture, vendus entiers à un prix au kilogramme."""
    if facture.statut != 'BROUILLON':
        raise ErreurMetier('Cette facture est validée : ses lignes ne sont plus modifiables.')
    try:
        prix_kg, ids = Decimal(str(prix_kg or '').replace(',', '.')), [int(i) for i in colis_ids]
    except (InvalidOperation, ValueError):
        raise ErreurMetier('Indiquez le prix de vente au kilogramme.')
    if prix_kg <= 0:
        raise ErreurMetier('Indiquez le prix de vente au kilogramme.')
    if not ids:
        raise ErreurMetier('Cochez au moins un colis.')
    vendables = {c.pk: c for c in colis_vendables(facture)}
    for i in ids:
        colis = vendables.get(i)
        if colis is None:
            raise ErreurMetier('Un colis sélectionné n\'est pas vendable à ce client ou n\'est plus disponible.')
        LigneFactureClient.objects.create(facture=facture, colis=colis, quantite=colis.poids, prix_unitaire=prix_kg,
                                          libelle=f'{colis.article.code} {colis.article.designation} — colis {colis.numero_serie}')


@transaction.atomic
def valider_facture_client(f, user=None, data=None):
    """Constate la créance, le produit et la TVA collectée ; la sortie de stock et le coût des ventes en parallèle."""
    if f.statut != 'BROUILLON':
        raise ErreurMetier('Cette facture est déjà validée.')
    lignes = list(f.lignes.select_related('colis__article', 'colis__entrepot', 'compte'))
    if not lignes:
        raise ErreurMetier('La facture ne comporte aucune ligne.')
    client = f.client
    for l in lignes:
        if l.colis and not _vendable(l.colis, client):
            raise ErreurMetier(f'Le colis {l.colis.numero_serie} n\'est plus vendable à ce client : retirez-le de la facture.')
    produits, a_sortir = {}, []
    for l in lignes:
        compte = l.compte or compte_regle('FACTURE_CLIENT', 'credit')
        # Analytique : chaque ligne garde son détail — grade et site du colis, kilos, hors taxes et TTC.
        axes = {'part': l.montant(), 'quantite': l.quantite, 'taux_tva': f.taux_tva}
        if l.colis:
            axes.update(grade=l.colis.article, usine=l.colis.of.usine)
            a_sortir.append((l.colis, f'Vente locale — {client.nom}'))
        produits.setdefault(compte, []).append(axes)
    ht, tva = f.total_ht(), f.tva()
    ecrit = [(client.compte_tiers or compte_regle('FACTURE_CLIENT', 'debit'), client, ht + tva, 0)]
    ecrit += [(compte, None, 0, sum(a['part'] for a in axes), axes) for compte, axes in produits.items()]
    if tva:
        position = client.position()
        if position.compte_tva_collectee is None:
            raise ErreurMetier(f'La position fiscale « {position.libelle} » n\'a pas de compte de TVA collectée.')
        ecrit.append((position.compte_tva_collectee, None, 0, tva))
    ecrire(journal_regle('FACTURE_CLIENT'), f.date, f'Facture {f.numero} — {client.nom}', ecrit, f.numero, 'FACTURE_CLIENT')
    sortir_colis(a_sortir, f.date, f.numero, f'Sortie de stock — {f.numero}')
    f.statut = 'VALIDEE'
    from core import fne
    fne.a_certifier(f)              # facture normalisée électronique
    f.save()
    journaliser(user, f, 'Validation', f'{montant_affiche(ht + tva)} TTC')
    return f'Facture {f.numero} comptabilisée : {montant_affiche(ht + tva)} TTC.'


# ---------------------------------------------------------------- Règlements, encaissements, écarts de change

@transaction.atomic
def valider_reglement(r, user=None, data=None):
    r.refresh_from_db()
    if r.statut != 'BROUILLON':
        raise ErreurMetier('Ce règlement est déjà validé.')
    f, ct, tiers = r.facture, r.compte_tresorerie, r.tiers()
    if r.montant > f.reste():
        raise ErreurMetier(f'Le montant dépasse le reste dû ({f.reste()} {f.devise}).')
    locale = code_devise_societe()
    if ct.devise not in (f.devise, locale):
        raise ErreurMetier(f'Le compte de trésorerie doit être en {locale} ou dans la devise de la facture.')
    if f.devise == locale and r.taux_change != 1:
        raise ErreurMetier(f'Une facture en {locale} se règle au taux 1.')
    au_cours_facture = (r.montant * f.taux_change).quantize(CENT)       # valeur de la créance ou de la dette soldée
    au_cours_du_jour = (r.montant * r.taux_change).quantize(CENT)       # valeur effectivement encaissée ou décaissée
    reference = r.reference or r.numero
    lib = f'{r.sens()} {r.numero} — {tiers.nom}'
    # Le règlement solde le compte qui porte réellement la créance ou la dette de la facture.
    piece = f.numero
    if r.facture_fournisseur_id:
        evenement, signe = 'REGLEMENT_FOURNISSEUR', -1
        porteur = compte_porteur(f.numero, tiers, 'credit') or compte_fournisseur(tiers)
        ecart = au_cours_facture - au_cours_du_jour                     # gain si le cours a baissé
        lignes = [(porteur, tiers, au_cours_facture, 0), (ct.compte, None, 0, au_cours_du_jour)]
    elif r.avoir_id:
        # Remboursement d'un avoir : le crédit du client est soldé sur le compte qui porte la créance de la facture.
        evenement, signe = 'ENCAISSEMENT_CLIENT', -1
        origine = f.facture_origine()
        piece = origine.numero
        porteur = compte_porteur(origine.numero, tiers, 'debit') or tiers.compte_tiers or \
            compte_regle('FACTURE_CLIENT' if f.facture_client_id else 'FACTURE_VENTE', 'debit')
        ecart = au_cours_facture - au_cours_du_jour                     # gain si le cours a baissé
        lignes = [(porteur, tiers, au_cours_facture, 0), (ct.compte, None, 0, au_cours_du_jour)]
    else:
        evenement, signe = 'ENCAISSEMENT_CLIENT', 1
        porteur = compte_porteur(f.numero, tiers, 'debit') or tiers.compte_tiers or \
            compte_regle('FACTURE_CLIENT' if r.facture_client_id else 'FACTURE_VENTE', 'debit')
        ecart = au_cours_du_jour - au_cours_facture                     # gain si le cours a monté
        lignes = [(ct.compte, None, au_cours_du_jour, 0), (porteur, tiers, 0, au_cours_facture)]
    if ecart > 0:
        lignes.append((compte_regle('ECART_CHANGE', 'credit'), None, 0, ecart))
    elif ecart < 0:
        lignes.append((compte_regle('ECART_CHANGE', 'debit'), None, -ecart, 0))
    ecrire(journal_regle(evenement), r.date, lib, lignes, piece, evenement)
    # Acquisition ou cession d'immobilisation : un flux d'investissement, ni une charge courante ni une vente.
    if r.facture_fournisseur_id:
        nature = 'AUTRE' if f.investissement() else 'FOURNISSEURS'
    elif r.avoir_id:
        nature = 'VENTES_LOCALES' if f.facture_client_id else 'VENTES_EXPORT'
    elif r.facture_client_id:
        nature = 'AUTRE' if f.sortie_immobilisation_id else 'VENTES_LOCALES'
    else:
        nature = 'VENTES_EXPORT'
    mouvement_tresorerie(ct, r.date, lib, reference, signe * (r.montant if ct.devise == f.devise else au_cours_du_jour),
                         signe * au_cours_du_jour, nature)
    r.ecart_change, r.statut = ecart, 'VALIDE'
    r.save()
    if f.reste() <= 0:
        if r.avoir_id:
            f.statut = 'SOLDE'
            f.save(update_fields=['statut'])
        elif not r.facture_vente_id:                # la facture export n'a pas de statut : son solde suffit
            f.statut = 'PAYEE' if r.facture_fournisseur_id else 'SOLDEE'
            f.save()
        lettrer(tiers, piece)
    journaliser(user, r, 'Validation', f'Écart de change {ecart}' if ecart else '')
    return f'{r.sens()} comptabilisé' + (f' — écart de change de {montant_affiche(ecart)}.' if ecart else '.')


# ---------------------------------------------------------------- Rapprochement bancaire (RG-8.5)

def _nombre(v):
    try:
        return Decimal(str(v).replace(' ', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ValueError(f'montant illisible « {v} »')


def _vide(v):
    return v is None or str(v).strip() == ''


def _texte(v):
    return '' if _vide(v) else str(v).strip()


def _montant_releve(v, fmt):
    """Montant d'une cellule selon le format de la banque ; None si la cellule est vide."""
    if _vide(v):
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    texte = ''.join(str(v).split()).replace('\u202f', '').replace('\u00a0', '')
    negatif = (texte.startswith('(') and texte.endswith(')')) or texte.endswith('-')
    milliers = '.' if fmt.separateur_decimal == ',' else ','
    texte = texte.strip('()').rstrip('-').replace(milliers, '').replace(fmt.separateur_decimal, '.')
    try:
        montant = Decimal(texte)
    except InvalidOperation:
        raise ValueError(f'montant illisible « {v} »')
    return -montant if negatif else montant


def _date_releve(v, fmt):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.strptime(str(v).strip(), fmt.format_date).date()
    except ValueError:
        raise ValueError(f'date illisible « {v} » (format attendu : {fmt.get_format_date_display()})')


def _rangees(fmt, fichier, nom):
    """Contenu brut du fichier, rangée par rangée : classeur Excel ou fichier texte à colonnes séparées."""
    extension = nom.lower().rsplit('.', 1)[-1]
    if extension in ('xlsx', 'xlsm'):
        import zipfile
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
        try:
            feuille = load_workbook(fichier, read_only=True, data_only=True).active
            return [list(r) for r in feuille.iter_rows(values_only=True)]
        except (zipfile.BadZipFile, InvalidFileException, KeyError, ValueError):
            raise ErreurMetier('Le classeur Excel est illisible.')
    if extension == 'xls':
        raise ErreurMetier('L\'ancien format .xls n\'est pas pris en charge : enregistrez le relevé en .xlsx ou en .csv.')
    texte = fichier.read()
    if isinstance(texte, bytes):
        encodages = {'auto': ('utf-8-sig', 'latin-1'), 'utf-8': ('utf-8-sig',)}.get(fmt.encodage, (fmt.encodage,))
        for encodage in encodages:
            try:
                texte = texte.decode(encodage)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ErreurMetier('L\'encodage du fichier ne correspond pas à celui du format de relevé.')
    return list(csv.reader(io.StringIO(texte, newline=''), delimiter=fmt.delimiteur()))


def lire_releve(fmt, fichier, nom):
    """Lignes (date, libellé, référence, montant) lues d'après le format de la banque, et nombre de lignes ignorées.

    Un débit est une sortie de trésorerie : il ressort en montant négatif, quelle que soit sa présentation.
    """
    rangees = _rangees(fmt, fichier, nom)
    fin = len(rangees) - fmt.lignes_pied

    def cellule(rangee, colonne):
        return rangee[colonne - 1] if colonne and colonne <= len(rangee) else None

    lignes, ignorees = [], 0
    for i, rangee in enumerate(rangees, start=1):
        if i <= fmt.lignes_entete or i > fin or all(_vide(v) for v in rangee):
            continue
        try:
            if fmt.mode_montant == 'UNIQUE':
                montant = _montant_releve(cellule(rangee, fmt.colonne_montant), fmt)
                if montant is not None and fmt.debit_positif:
                    montant = -montant
            else:
                debit = _montant_releve(cellule(rangee, fmt.colonne_debit), fmt)
                credit = _montant_releve(cellule(rangee, fmt.colonne_credit), fmt)
                montant = None if debit is None and credit is None else abs(credit or ZERO) - abs(debit or ZERO)
            jour = cellule(rangee, fmt.colonne_date)
            if _vide(jour) or montant is None:               # solde, sous-total, avis sans montant
                ignorees += 1
                continue
            lignes.append((_date_releve(jour, fmt), _texte(cellule(rangee, fmt.colonne_libelle))[:200],
                           _texte(cellule(rangee, fmt.colonne_reference))[:60], montant.quantize(CENT)))
        except ValueError as e:
            raise ErreurMetier(f'Ligne {i} du relevé : {e}.')
    return lignes, ignorees


@transaction.atomic
def importer_releve(ct, fichier, nom):
    """Importe le relevé d'un compte d'après le format de sa banque, puis lance le rapprochement automatique."""
    fmt = ct.format_releve
    if fmt is None:
        raise ErreurMetier(f'Aucun format de relevé n\'est rattaché au compte {ct.code} : indiquez celui de sa banque '
                           'sur la fiche du compte de trésorerie.')
    lignes, ignorees = lire_releve(fmt, fichier, nom)
    if not lignes:
        raise ErreurMetier(f'Aucune ligne exploitable dans ce fichier : vérifiez le format « {fmt.nom} ».')
    releve = ReleveBancaire.objects.create(compte_tresorerie=ct, fichier=nom[:150])
    LigneReleve.objects.bulk_create([LigneReleve(releve=releve, date=d, libelle=libelle, reference=reference, montant=montant)
                                     for d, libelle, reference, montant in lignes])
    rapprocher(releve)
    releve.lignes_ignorees = ignorees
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


# Natures des flux prévus que le tableau de trésorerie du contrôle de gestion (§ 9.4.2) regroupe par ligne.
FLUX_FDT, FLUX_EXPORT, FLUX_EXPOSITION, FLUX_LOCAL = ('Achats fond de tasse', 'Ventes export', 'Exposition export à convertir',
                                                       'Ventes locales')
FLUX_IMMOBILISATIONS = 'Acquisitions d\'immobilisations'             # engagées ou facturées (§ 8.6)
FLUX_CESSIONS = 'Cessions d\'immobilisations'                         # prix de cession restant à encaisser
FLUX_PERSONNEL = 'Personnel'                                          # notes de frais, salaires nets, avances de mission


def flux_prevus(aujourdhui):
    """Échéances engagées : (date, rubrique, nature, montant positif dans la devise de la société, devise, montant en
    devise)."""
    from achats.models import LigneReception
    from frais.models import NoteFrais
    from planteurs.models import FactureAchatFDT
    from ventes.models import ChargeLogistique, FactureVente, SousContrat
    delai = timedelta(days=int(param('DELAI_PAIEMENT')))
    locale = code_devise_societe()
    flux = []
    for f in FactureAchatFDT.objects.filter(statut__in=('VALIDEE', 'EN_PAIEMENT')):
        flux.append((f.date, 'CHARGES', FLUX_FDT, f.net_a_payer, locale, f.net_a_payer))
    for f in FactureFournisseur.objects.filter(statut='VALIDEE').select_related('fournisseur'):
        nature = 'Transport et services extérieurs' if f.fournisseur.type == 'TRANSITAIRE' else 'Achats et frais généraux'
        rubrique = 'CHARGES'
        if f.investissement():
            rubrique, nature = 'INVESTISSEMENT', FLUX_IMMOBILISATIONS
        flux.append((f.echeance, rubrique, nature, f.reste() * f.taux_change, f.devise, f.reste()))
    for c in ChargeLogistique.objects.filter(statut='A_FACTURER', factures__isnull=True):
        flux.append((c.date + delai, 'CHARGES', 'Transport et services extérieurs', c.montant, locale, c.montant))
    # Dues au personnel : notes de frais à rembourser (celles d'une mission se règlent à son décompte), salaires nets
    # des paies validées, avances des missions approuvées.
    for n in NoteFrais.objects.filter(statut='COMPTABILISEE', mission__isnull=True).prefetch_related('depenses'):
        flux.append((n.date_comptable, 'CHARGES', FLUX_PERSONNEL, n.total(), locale, n.total()))
    from rh.models import OrdreMission, PeriodePaie
    for p in PeriodePaie.objects.filter(statut__in=('VALIDEE', 'COMPTABILISEE')):
        flux.append((p.fin(), 'CHARGES', FLUX_PERSONNEL, p.net_a_payer(), locale, p.net_a_payer()))
    for m in OrdreMission.objects.filter(statut='APPROUVE', avance_versee=0, avance_demandee__gt=0):
        flux.append((m.date_debut, 'CHARGES', FLUX_PERSONNEL, m.avance_demandee, locale, m.avance_demandee))
    for lr in LigneReception.objects.filter(reception__statut='VALIDEE', factures__isnull=True, quantite_recue__gt=0) \
            .select_related('reception__commande', 'ligne'):
        cmd = lr.reception.commande
        devise = (lr.quantite_recue * lr.ligne.prix_unitaire).quantize(CENT)
        rubrique, nature = ('INVESTISSEMENT', FLUX_IMMOBILISATIONS) if lr.immobilisable() else ('CHARGES', 'Achats et frais généraux')
        flux.append((lr.reception.date + delai, rubrique, nature, devise * cmd.taux_change, cmd.devise, devise))
    for f in FactureVente.objects.all():
        if f.reste() > 0:
            flux.append((f.echeance or f.date + delai, 'PRODUITS', FLUX_EXPORT, f.reste() * f.taux_change, f.devise, f.reste()))
    for f in FactureClient.objects.filter(statut='VALIDEE'):
        flux.append((f.echeance, 'PRODUITS', FLUX_CESSIONS if f.sortie_immobilisation_id else FLUX_LOCAL, f.reste(), locale,
                     f.reste()))
    for a in Avoir.objects.filter(statut='VALIDE'):
        du = a.disponible()
        if du > 0:
            flux.append((a.date + delai, 'CHARGES', 'Remboursements d\'avoirs aux clients', du * a.taux_change, a.devise, du))
    for sc in SousContrat.objects.filter(statut__in=('VALIDE', 'EXPEDIE')):
        flux.append((sc.date_embarquement() + delai, 'PRODUITS', FLUX_EXPOSITION,
                     sc.montant() * sc.taux_change, sc.devise(), sc.montant()))
    for p in PlanPeriodique.objects.filter(type='ABONNEMENT', solde=False):
        # La facture réelle est attendue au terme de l'abonnement.
        fin = fin_de_mois(_ajouter_mois(p.date_debut, p.nb_periodes - 1))
        flux.append((fin, 'CHARGES', f'Charges abonnées — {p.libelle}', p.montant_total, locale, p.montant_total))
    for e in EcheanceTresorerie.objects.filter(realisee=False):
        flux.append((e.date, e.rubrique, e.nature, e.montant, locale, e.montant))
    # Une échéance dépassée et non dénouée pèse sur la première période.
    return [(max(d, aujourdhui), r, n, arrondi(m), dv, md) for d, r, n, m, dv, md in flux if m]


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
    positions, locale = {}, code_devise_societe()
    for d, rubrique, nature, _, devise, montant in flux_prevus(aujourdhui):
        if devise != locale:
            p = positions.setdefault(devise, {'a_recevoir': ZERO, 'a_payer': ZERO, 'tresorerie': ZERO})
            p['a_recevoir' if rubrique in ENTREES else 'a_payer'] += montant
    for ct in CompteTresorerie.objects.filter(actif=True).exclude(devise=locale):
        positions.setdefault(ct.devise, {'a_recevoir': ZERO, 'a_payer': ZERO, 'tresorerie': ZERO})['tresorerie'] += ct.solde()
    return [dict(p, devise=d, nette=p['a_recevoir'] + p['tresorerie'] - p['a_payer']) for d, p in sorted(positions.items())]


# ---------------------------------------------------------------- Arrêtés (§ 8.7)

# Côté de la règle qui porte le compte de régularisation ; la charge ou le produit régularisé va de l'autre côté.
COTE_REGULARISATION = {'CCA': 'debit', 'PCA': 'credit', 'CAP': 'credit', 'PAR': 'debit'}


def _centre(piece):
    """Imputation analytique d'une pièce d'arrêté : son centre de coûts, sinon l'activité par défaut du compte."""
    return {'centre_cout': piece.centre_cout} if piece.centre_cout_id else None


@transaction.atomic
def valider_regularisation(reg, user=None, data=None):
    """Comptabilise la régularisation à la clôture et son extourne à l'ouverture suivante (RG-8.6)."""
    if reg.statut != 'BROUILLON':
        raise ErreurMetier('Cette régularisation est déjà comptabilisée.')
    evenement, cote = f'REGUL_{reg.type}', COTE_REGULARISATION[reg.type]
    regularisation, journal = compte_regle(evenement, cote), journal_regle(evenement)
    m, tiers, axes = reg.montant, reg.tiers if reg.type in ('CAP', 'PAR') else None, _centre(reg)
    if cote == 'debit':
        cloture = [(regularisation, tiers, m, 0, None), (reg.compte, None, 0, m, axes)]
    else:
        cloture = [(reg.compte, None, m, 0, axes), (regularisation, tiers, 0, m, None)]
    ecrire(journal, reg.date, f'{reg.get_type_display()} — {reg.libelle}', cloture, reg.numero, evenement)
    ecrire(journal, reg.date_extourne(), f'Extourne — {reg.get_type_display()} — {reg.libelle}',
           [(c, t, cr, db, a) for c, t, db, cr, a in cloture], reg.numero, evenement)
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
        evenement = 'ABONNEMENT' if p.type == 'ABONNEMENT' else 'ETALEMENT'
        ecrire(journal_regle(evenement), fin_de_mois(mois), f'{p.get_type_display()} {mois:%m/%Y} — {p.libelle}',
               [(p.compte, None, montant, 0, _centre(p)), (compte_regle(evenement, 'credit'), None, 0, montant)],
               f'PLAN-{p.pk}', evenement)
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
    piece = f'PLAN-{p.pk}'
    abonne = compte_porteur(piece, None, 'credit') or compte_regle('ABONNEMENT', 'credit')
    ecrire(journal_regle('FACTURE_FOURNISSEUR'), d, f'Facture réelle — {p.libelle}',
           [(abonne, None, cumul, 0), (p.compte, None, max(ecart, ZERO), max(-ecart, ZERO), _centre(p)),
            (compte_fournisseur(tiers), tiers, 0, reel)], piece, 'ABONNEMENT')
    p.solde = True
    p.save()
    journaliser(user, p, 'Abonnement soldé', f'Facture {reel}, cumul abonné {cumul}')
    return f'Abonnement soldé : écart de {montant_affiche(ecart)} avec le cumul abonné.'


@transaction.atomic
def doter_provision(p, user=None, data=None):
    if p.statut != 'BROUILLON':
        raise ErreurMetier('Cette provision est déjà dotée.')
    evenement = f'PROVISION_{p.type}'
    ecrire(journal_regle(evenement), p.date, f'Dotation — {p.libelle}',
           [(compte_regle(evenement, 'debit'), None, p.montant, 0, _centre(p)),
            (compte_regle(evenement, 'credit'), p.tiers, 0, p.montant)], p.numero, evenement)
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
    evenement = f'REPRISE_{p.type}'
    provisionne = compte_porteur(p.numero, p.tiers, 'credit') or compte_regle(f'PROVISION_{p.type}', 'credit')
    ecrire(journal_regle(evenement), d, f'Reprise — {p.libelle}',
           [(provisionne, p.tiers, montant, 0), (compte_regle(evenement, 'credit'), None, 0, montant, _centre(p))],
           p.numero, evenement)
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
    factures = list(FactureVente.objects.select_related('client')) + \
        list(FactureClient.objects.filter(statut='VALIDEE').select_related('client'))
    for f in factures:
        reste = en_devise_societe(f.reste(), f.taux_change)
        if reste <= 0:
            continue
        retard = (aujourdhui - (f.echeance or f.date)).days
        ligne = clients.setdefault(f.client, [ZERO] * 5)
        ligne[0 if retard <= 0 else 1 if retard <= 30 else 2 if retard <= 60 else 3 if retard <= 90 else 4] += reste
    return [{'client': c, 'tranches': t, 'total': sum(t, ZERO)} for c, t in sorted(clients.items(), key=lambda x: x[0].nom)]


def biens_recus_non_factures():
    """Solde du compte d'attente par tiers : ce qui est reçu et pas encore facturé."""
    lignes = LigneEcriture.objects.filter(compte__in=comptes_attente()).values('tiers__id', 'tiers__code', 'tiers__nom') \
        .annotate(d=Sum('debit'), c=Sum('credit')).order_by('tiers__nom')
    resultat = [dict(l, solde=(l['c'] or ZERO) - (l['d'] or ZERO)) for l in lignes]
    return [l for l in resultat if l['solde']], sum((l['solde'] for l in resultat), ZERO)


# ---------------------------------------------------------------- Factures d'avoir

RETOURS = ('RETOUR', 'ANNULATION')         # natures d'avoir qui remettent les colis en stock


def _locale(facture):
    return facture._meta.label_lower == 'compta.factureclient'


def _controler_avoir(facture, nature, d):
    """Contrôles de la création, repris à la validation : la date et la nature se corrigent sur le brouillon."""
    if d < facture.date:
        raise ErreurMetier('L\'avoir ne peut pas précéder la facture qu\'il corrige.')
    if nature in RETOURS and getattr(facture, 'sortie_immobilisation_id', None):
        # L'avoir annulerait le produit de cession sans faire revenir le bien à l'actif.
        raise ErreurMetier('La cession d\'une immobilisation ne s\'annule pas par un avoir : seul son prix se corrige.')


@transaction.atomic
def nouvel_avoir(facture, nature, motif, d=None, user=None):
    """Avoir en brouillon sur une facture validée : chaque ligne propose ce qui reste à reprendre."""
    if _locale(facture) and facture.statut == 'BROUILLON':
        raise ErreurMetier('Un avoir ne se fait que sur une facture validée.')
    if nature not in dict(Avoir.NATURES):
        raise ErreurMetier('Choisissez la nature de l\'avoir.')
    motif = (motif or '').strip()
    if not motif:
        raise ErreurMetier('Indiquez le motif de l\'avoir.')
    d = d or timezone.localdate()
    _controler_avoir(facture, nature, d)
    locale = _locale(facture)
    a = Avoir.objects.create(facture_client=facture if locale else None, facture_vente=None if locale else facture,
                             client=facture.client, date=d, nature=nature, motif=motif, devise=facture.devise,
                             taux_change=facture.taux_change, taux_tva=facture.taux_tva if locale else ZERO)
    if locale:
        for l in facture.lignes.order_by('id'):
            reste = l.quantite - facture.quantite_reprise(l)
            if reste > 0:
                LigneAvoir.objects.create(avoir=a, ligne_facture=l, libelle=l.libelle, quantite=reste,
                                          prix_unitaire=l.prix_unitaire)
    else:
        sc, reste = facture.sous_contrat, facture.poids - facture.quantite_reprise()
        if reste > 0:
            LigneAvoir.objects.create(avoir=a, libelle=f'Caoutchouc naturel {sc.grade.code} — sous-contrat {sc.numero} (kg)',
                                      quantite=reste, prix_unitaire=facture.montant_devise / facture.poids)
    if not a.lignes.exists():
        raise ErreurMetier('Toute la facture a déjà été reprise par des avoirs.')
    journaliser(user, a, 'Création', f'Sur la facture {facture.numero}')
    return a


def etablir_avoir(facture, user=None, data=None):
    """Action « Établir un avoir » d'une facture : nature, motif et date."""
    data = data or {}
    try:
        d = date.fromisoformat(data['date']) if data.get('date') else None
    except ValueError:
        raise ErreurMetier('Date de l\'avoir invalide.')
    a = nouvel_avoir(facture, data.get('nature'), data.get('motif'), d, user)
    return f'Avoir {a.numero} préparé : ajustez les quantités reprises sur sa fiche, puis validez-le.'


def _cout_vendu(facture, colis):
    """Valeur de stock du colis sortie par la facture : elle y revient à l'identique."""
    from core.models import MouvementStock
    return -(MouvementStock.objects.filter(reference=facture.numero, colis=colis).aggregate(v=Sum('valeur'))['v'] or ZERO)


def _comptabiliser_avoir_local(a, f, lignes):
    """Crédit du client ; annulation du produit (avec son analytique : grade, site, kilos) et de la TVA collectée ; retour
    en stock des colis et annulation du coût des ventes."""
    client = f.client
    porteur = compte_porteur(f.numero, client, 'debit') or client.compte_tiers or compte_regle('FACTURE_CLIENT', 'debit')
    produits, retours = {}, []
    # Mode du retour (M2-2) : en permanent, toujours le grand livre ; en intermittent, celui de la vente d'origine.
    mode = mode_inventaire('PF')
    if mode == 'INTERMITTENT':
        vente = MouvementStock.objects.filter(reference=f.numero, colis__isnull=False, quantite__lt=0).first()
        mode = vente.mode if vente else mode
    for l in lignes:
        lf = l.ligne_facture
        compte = lf.compte or compte_regle('FACTURE_CLIENT', 'credit')
        axes = {'part': l.montant(), 'quantite': -l.quantite, 'taux_tva': a.taux_tva}
        if lf.colis_id:
            colis = lf.colis
            axes.update(grade=colis.article, usine=colis.of.usine)
            if a.nature in RETOURS:
                valeur = _cout_vendu(f, colis)
                mouvement(a.date, colis.article, colis.entrepot, colis.poids, valeur, a.numero, f'Retour client — {client.nom}',
                          colis=colis, mode=mode)
                colis.expedie = False
                colis.save()
                lf.retourne = True
                lf.save(update_fields=['retourne'])
                if colis.of.type == 'PRODUCTION':          # un colis d'essai n'est jamais entré au stock comptable
                    retours.append((colis, valeur))
        produits.setdefault(compte, []).append(axes)
    ht, tva = a.total_ht(), a.tva()
    ecrit = [(porteur, client, 0, ht + tva)]
    ecrit += [(compte, None, sum(x['part'] for x in axes), 0, axes) for compte, axes in produits.items()]
    if tva:
        position = client.position()
        if position.compte_tva_collectee is None:
            raise ErreurMetier(f'La position fiscale « {position.libelle} » n\'a pas de compte de TVA collectée.')
        ecrit.append((position.compte_tva_collectee, None, tva, 0))
    ecrire(journal_regle('FACTURE_CLIENT'), a.date, f'Avoir {a.numero} sur la facture {f.numero} — {client.nom}', ecrit,
           f.numero, 'FACTURE_CLIENT')
    if retours:
        cout = sum((v for _c, v in retours), ZERO)
        comptabiliser_stock('SORTIE_PF', mode, a.date, f'Retour en stock — {a.numero}', -cout, piece=a.numero,
                            analytique_debit=ventilation_par_grade(retours, -1), analytique_credit=ventilation_par_grade(retours))


def _comptabiliser_avoir_export(a, f, lignes):
    """Crédit du client au cours de la facture, annulation du produit (grade, site et kilos repris)."""
    sc = f.sous_contrat
    kilos = sum((l.quantite for l in lignes), ZERO)
    porteur = compte_porteur(f.numero, f.client, 'debit') or f.client.compte_tiers
    comptabiliser('FACTURE_VENTE', a.date, f'Avoir {a.numero} sur la facture export {f.numero} — {f.client.nom}',
                  -a.montant_fcfa(), f.client, f.numero, compte_debit=porteur,
                  analytique_credit={'grade': sc.grade, 'usine': sc.usine, 'quantite': -kilos})


@transaction.atomic
def valider_avoir(a, user=None, data=None):
    """Comptabilise l'avoir, remet en stock les colis retournés et l'impute sur la facture d'origine."""
    a.refresh_from_db()
    if a.statut != 'BROUILLON':
        raise ErreurMetier('Cet avoir est déjà validé.')
    f, locale = a.facture_origine(), a.facture_client_id is not None
    if locale and f.statut == 'BROUILLON':
        raise ErreurMetier('La facture corrigée n\'est pas validée.')
    _controler_avoir(f, a.nature, a.date)
    lignes = [l for l in a.lignes.select_related('ligne_facture__colis__article', 'ligne_facture__colis__entrepot',
                                                 'ligne_facture__colis__of__usine', 'ligne_facture__compte') if l.quantite > 0]
    if not lignes:
        raise ErreurMetier('Indiquez au moins une quantité reprise.')
    for l in lignes:
        if locale:
            lf = l.ligne_facture
            reste = lf.quantite - f.quantite_reprise(lf)
            if lf.colis_id and a.nature in RETOURS and (lf.retourne or l.quantite != reste):
                raise ErreurMetier(f'Le colis {lf.colis.numero_serie} revient entier : reprenez ses {reste:.0f} kg restants.')
        else:
            reste = f.poids - f.quantite_reprise()
        if l.quantite > reste:
            raise ErreurMetier(f'« {l.libelle} » : {reste:.2f} au plus peuvent encore être repris.')
    if a.nature == 'ANNULATION':                # tout est repris : le reste de chaque ligne, en entier
        pris = {l.ligne_facture_id: l.quantite for l in lignes}
        dus = ([(lf.libelle, lf.quantite - f.quantite_reprise(lf), pris.get(lf.pk, ZERO)) for lf in f.lignes.order_by('id')]
               if locale else [(lignes[0].libelle, f.poids - f.quantite_reprise(), sum((l.quantite for l in lignes), ZERO))])
        for libelle, reste, q in dus:
            if q < reste:
                raise ErreurMetier(f'Une annulation reprend toute la facture : reprenez {reste:.2f} sur « {libelle} », '
                                   'ou faites plutôt un retour ou une réclamation.')
    if locale:
        _comptabiliser_avoir_local(a, f, lignes)
    else:
        _comptabiliser_avoir_export(a, f, lignes)
    a.montant_impute = max(ZERO, min(a.total_ttc(), f.reste()))
    a.statut = 'VALIDE'
    from core import fne
    fne.a_certifier(a)                      # l'avoir est certifié comme la facture (FNE)
    a.save()
    if a.disponible() <= 0:
        a.statut = 'SOLDE'
        a.save(update_fields=['statut'])
    if locale and f.statut == 'VALIDEE' and f.reste() <= 0:
        f.statut = 'SOLDEE'
        f.save(update_fields=['statut'])
    lettrer(a.client, f.numero)
    journaliser(user, a, 'Validation', f'{a.total_ttc()} {a.devise} — {a.get_nature_display()}')
    return f'Avoir {a.numero} comptabilisé : {a.total_ttc():.2f} {a.devise}.'


@transaction.atomic
def refacturer(a, user=None, data=None):
    """Après l'annulation d'une facture locale : la nouvelle facture, en brouillon, reprend ce que l'annulation a repris
    — lignes, quantités et colis revenus en stock —, sans ce que d'autres avoirs avaient déjà repris."""
    if a.nature != 'ANNULATION' or a.statut == 'BROUILLON' or not a.facture_client_id:
        raise ErreurMetier('Seul un avoir d\'annulation validé d\'une facture locale prépare une nouvelle facture.')
    if a.refacture:
        raise ErreurMetier('La nouvelle facture a déjà été préparée.')
    f = a.facture_client
    lignes = [l for l in a.lignes.select_related('ligne_facture__colis', 'ligne_facture__compte').order_by('id')
              if l.quantite > 0]
    for l in lignes:
        colis = l.ligne_facture.colis
        if colis and not (_vendable(colis, f.client) and not colis.ventes_locales.filter(retourne=False).exists()):
            raise ErreurMetier(f'Le colis {colis.numero_serie} n\'est plus vendable à ce client (revendu, réservé ou hors de '
                               'ses exigences depuis l\'annulation) : préparez la nouvelle facture à la main.')
    nouvelle = FactureClient.objects.create(client=f.client, date=timezone.localdate(), objet=f.objet, taux_tva=f.taux_tva)
    for l in lignes:
        lf = l.ligne_facture
        LigneFactureClient.objects.create(facture=nouvelle, colis=lf.colis, libelle=lf.libelle, compte=lf.compte,
                                          quantite=l.quantite, prix_unitaire=l.prix_unitaire)
    a.refacture = True
    a.save(update_fields=['refacture'])
    journaliser(user, a, 'Nouvelle facture préparée', nouvelle.numero)
    return f'Nouvelle facture {nouvelle.numero} préparée en brouillon : corrigez-la puis validez-la.'


def factures_imputables(a):
    """Factures ouvertes du même client, dans la même devise, sur lesquelles le crédit de l'avoir peut s'imputer."""
    if a.facture_client_id:
        qs = FactureClient.objects.filter(client=a.client, statut='VALIDEE').exclude(pk=a.facture_client_id)
    else:
        from ventes.models import FactureVente
        qs = FactureVente.objects.filter(client=a.client, devise=a.devise).exclude(pk=a.facture_vente_id)
    return [(f.pk, f'{f.numero} — reste {f.reste():.0f} {f.devise}') for f in qs.order_by('date', 'id') if f.reste() > 0]


@transaction.atomic
def imputer_avoir(a, user=None, data=None):
    """Déduit le crédit de l'avoir d'une autre facture ouverte du client ; l'écart de cours (export) va en écart de change."""
    if a.statut != 'VALIDE':
        raise ErreurMetier('Seul un avoir validé et non soldé s\'impute.')
    try:
        pk = int((data or {}).get('facture'))
    except (TypeError, ValueError):
        pk = None
    if pk not in dict(factures_imputables(a)):
        raise ErreurMetier('Choisissez une facture ouverte du même client, dans la même devise.')
    if a.facture_client_id:
        cible = FactureClient.objects.get(pk=pk)
    else:
        from ventes.models import FactureVente
        cible = FactureVente.objects.get(pk=pk)
    montant, d = min(a.disponible(), cible.reste()), timezone.localdate()
    ecart = (montant * cible.taux_change).quantize(CENT) - (montant * a.taux_change).quantize(CENT)
    if ecart:
        porteur = compte_porteur(cible.numero, a.client, 'debit') or a.client.compte_tiers or compte_regle('FACTURE_VENTE', 'debit')
        lignes = ([(compte_regle('ECART_CHANGE', 'debit'), None, ecart, 0), (porteur, a.client, 0, ecart)] if ecart > 0 else
                  [(porteur, a.client, -ecart, 0), (compte_regle('ECART_CHANGE', 'credit'), None, 0, -ecart)])
        ecrire(journal_regle('ENCAISSEMENT_CLIENT'), d, f'Imputation de l\'avoir {a.numero} sur {cible.numero} — écart de change',
               lignes, cible.numero, 'ENCAISSEMENT_CLIENT')
    champ = 'facture_client' if a.facture_client_id else 'facture_vente'
    ImputationAvoir.objects.create(avoir=a, **{champ: cible}, date=d, montant=montant, ecart_change=ecart)
    if a.disponible() <= 0:
        a.statut = 'SOLDE'
        a.save(update_fields=['statut'])
    if a.facture_client_id and cible.reste() <= 0:
        cible.statut = 'SOLDEE'
        cible.save(update_fields=['statut'])
    journaliser(user, a, 'Imputation', f'{montant} {a.devise} sur {cible.numero}')
    return f'{montant:.2f} {a.devise} imputés sur la facture {cible.numero}.'
