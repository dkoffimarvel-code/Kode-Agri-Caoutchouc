"""Règles de gestion du module 1."""
import calendar
import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core import fne
from core.models import (ZERO, Article, ErreurMetier, Parcelle, Tiers, Usine, comptabiliser, compte_regle, compte_tresorerie,
                         entrepot, journaliser, lettrer, mode_inventaire, mouvement_tresorerie,
                         mouvement)
from .models import (Avance, CommandeAchatFDT, FactureAchatFDT, LignePrime, LigneRetenue, LotFDT, NatureRetenue,
                     OrdrePaiement, PrixApromac, ReceptionFDT, RecuperationAvance, TicketPesee, TypePrime)

COLONNES_IMPORT = ['CodePesee', 'DateP2', 'heureP2', 'N°_Ticket', 'Immatriculation Vehicule', 'Référence article',
                   'Désignation article', 'Poids1', 'Poids2', 'Poids Net', 'Poids Brut', 'Mouvement',
                   'Type transporteur', 'Code fournisseur', 'Nom Fournisseur', 'Destination', 'Provenance', 'heureP1',
                   'Observations', 'Peseur2', 'Code site', 'Nom site', 'Type Fournisseur', 'N° Lot', 'Code Client',
                   'Nom Client', 'Lieu de livraison']


def _cle(s):
    return ''.join(c for c in str(s or '').lower() if c.isalnum())


def _nombre(v):
    if v in (None, ''):
        return ZERO
    try:
        return Decimal(str(v).replace(' ', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ValueError(f'nombre illisible « {v} »')


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for f in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(str(v).strip()[:10], f).date()
        except ValueError:
            pass
    raise ValueError(f'date illisible « {v} »')


def _lire(fichier, nom):
    if nom.lower().endswith(('.xlsx', '.xlsm')):
        from openpyxl import load_workbook
        lignes = [list(r) for r in load_workbook(fichier, read_only=True, data_only=True).active.iter_rows(values_only=True)]
    else:
        texte = fichier.read()
        if isinstance(texte, bytes):
            try:
                texte = texte.decode('utf-8-sig')
            except UnicodeDecodeError:
                texte = texte.decode('latin-1')
        sep = ';' if texte.split('\n', 1)[0].count(';') >= texte.split('\n', 1)[0].count(',') else ','
        lignes = list(csv.reader(io.StringIO(texte), delimiter=sep))
    lignes = [l for l in lignes if any(c not in (None, '') for c in l)]
    if not lignes:
        raise ErreurMetier('Le fichier est vide.')
    entetes = [_cle(c) for c in lignes[0]]
    return [dict(zip(entetes, l)) for l in lignes[1:]]


@transaction.atomic
def importer_tickets(fichier, nom, user):
    """Import du fichier du pont-bascule. Seules les pesées de fond de tasse sont reprises (RG-1.6)."""
    lignes = _lire(fichier, nom)
    ref = timezone.now().strftime('%Y%m%d-%H%M%S')
    bilan = {'crees': 0, 'ignores': 0, 'doublons': 0, 'erreurs': [], 'ref': ref}

    def val(l, *noms):
        for n in noms:
            v = l.get(_cle(n))
            if v not in (None, ''):
                return v
        return ''

    for i, l in enumerate(lignes, start=2):
        article = f"{val(l, 'Référence article')} {val(l, 'Désignation article')}".lower()
        if 'fdt' not in article and 'fond de tasse' not in article:
            bilan['ignores'] += 1
            continue
        try:
            numero = str(val(l, 'N°_Ticket', 'N° Ticket')).strip()
            if not numero:
                raise ValueError('numéro de ticket manquant')
            if TicketPesee.objects.filter(numero=numero).exists():
                bilan['doublons'] += 1
                continue
            code = str(val(l, 'Code fournisseur')).strip()
            tiers = Tiers.objects.filter(code=code, type__in=Tiers.APPORTEURS).first()
            if not tiers:
                raise ValueError(f'fournisseur « {code} » inconnu parmi les planteurs et coopératives')
            lot_num = str(val(l, 'N° Lot')).strip()
            if not lot_num:
                raise ValueError('numéro de lot manquant (le lot est attribué par le pont-bascule)')
            d = _date(val(l, 'DateP2'))
            net = _nombre(val(l, 'Poids Net'))
            if net <= 0:
                raise ValueError('poids net nul ou négatif')
            site = str(val(l, 'Code site')).strip()
            usine = Usine.objects.filter(code=site).first() or Usine.objects.first()
            lot, _ = LotFDT.objects.get_or_create(numero=lot_num, defaults={'date': d, 'usine': usine})
            lieu = 'BORD_CHAMP' if 'bord' in str(val(l, 'Lieu de livraison (Usine ou Bord champ)',
                                                     'Lieu de livraison')).lower() else 'USINE'
            ticket = TicketPesee.objects.create(
                numero=numero, code_pesee=str(val(l, 'CodePesee')), date=d, heure_p1=str(val(l, 'heureP1'))[:10],
                heure_p2=str(val(l, 'heureP2'))[:10], immatriculation=str(val(l, 'Immatriculation Vehicule')),
                tiers=tiers, lot=lot, parcelle=tiers.parcelles.first(), poids1=_nombre(val(l, 'Poids1')),
                poids2=_nombre(val(l, 'Poids2')), poids_brut=_nombre(val(l, 'Poids Brut')), poids_net=net,
                lieu_livraison=lieu, code_site=site, provenance=str(val(l, 'Provenance')),
                peseur=str(val(l, 'Peseur2')), observations=str(val(l, 'Observations'))[:250], import_ref=ref)
            from production.models import ControleReception
            ControleReception.objects.create(ticket=ticket)
            bilan['crees'] += 1
        except ValueError as e:
            bilan['erreurs'].append(f'Ligne {i} : {e}.')
    return bilan


def prix_apromac(d, lieu):
    p = PrixApromac.objects.filter(mois=d.replace(day=1)).first()
    if not p:
        raise ErreurMetier(f'Le prix Apromac de {d:%m/%Y} n\'est pas paramétré (RG-1.8).')
    return p.prix_usine if lieu == 'USINE' else p.prix_bord_champ


def controler_ticket(ticket, user=None, data=None):
    if ticket.statut != 'IMPORTE':
        raise ErreurMetier('Seul un ticket importé peut être contrôlé.')
    ticket.statut = 'CONTROLE'
    ticket.save()


@transaction.atomic
def valider_ticket(ticket, user=None, data=None):
    """Validation : génère la commande d'achat à la date de pesée et fige le ticket."""
    if ticket.statut != 'CONTROLE':
        raise ErreurMetier('Le ticket doit être contrôlé avant validation.')
    prix = prix_apromac(ticket.date, ticket.lieu_livraison)
    CommandeAchatFDT.objects.create(ticket=ticket, tiers=ticket.tiers, date=ticket.date, poids=ticket.poids_net,
                                    prix_unitaire=prix, montant=(ticket.poids_net * prix).quantize(Decimal('1')))
    ticket.statut = 'VALIDE'
    ticket.save()
    journaliser(user, ticket, 'Validation', 'Commande d\'achat générée')
    return f'Ticket validé : commande {ticket.commande.numero} générée.'


def supprimer_ticket(ticket, user=None, data=None):
    if not ticket.supprimable:
        raise ErreurMetier('Un ticket validé est historisé : il ne peut plus être supprimé.')
    lot = ticket.lot
    journaliser(user, ticket, 'Suppression avant réimport')
    ticket.delete()
    if not lot.tickets.exists():
        lot.delete()


# ---------------------------------------------------------------- Avances

def soumettre_avance(avance, user=None, data=None):
    if avance.statut != 'BROUILLON':
        raise ErreurMetier('Cette avance a déjà été soumise.')
    avance.statut = 'SOUMISE'
    avance.save()


@transaction.atomic
def approuver_avance(avance, user=None, data=None):
    if avance.statut != 'SOUMISE':
        raise ErreurMetier('Seule une avance soumise peut être approuvée.')
    avance.statut = 'APPROUVEE'
    avance.save()
    evt = 'AVANCE_NATURE' if avance.type.nature == 'NATURE' else 'AVANCE'
    lib = f'Avance {avance.numero} — {avance.tiers.nom}'
    if evt == 'AVANCE':
        ct = compte_tresorerie(avance.tiers.mode_reglement)
        comptabiliser(evt, avance.date, lib, avance.montant, avance.tiers, avance.numero, compte_credit=ct.compte)
        mouvement_tresorerie(ct, avance.date, lib, avance.numero, -avance.montant, nature='ACHATS_FDT')
    else:
        comptabiliser(evt, avance.date, lib, avance.montant, avance.tiers, avance.numero)
    journaliser(user, avance, 'Approbation')


def refuser_avance(avance, user=None, data=None):
    if avance.statut != 'SOUMISE':
        raise ErreurMetier('Seule une avance soumise peut être refusée.')
    avance.statut = 'REFUSEE'
    avance.save()
    journaliser(user, avance, 'Refus')


# ---------------------------------------------------------------- Réceptions et factures

def _fin_de_mois(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _primes(tiers, commandes, mois, periode_fin):
    """Primes acquises : au kg ticket par ticket, de période si le mois est facturé jusqu'à son terme."""
    lignes = []
    for tp in TypePrime.objects.filter(active=True):
        if tp.forme == 'KG':
            base = sum((c.poids for c in commandes if tp.concerne(tiers, c.date)), ZERO)
            if base:
                lignes.append((tp, base, (base * tp.montant_kg).quantize(Decimal('1'))))
        elif periode_fin == _fin_de_mois(mois) and tp.concerne(tiers, periode_fin):
            if LignePrime.objects.filter(type=tp, mois=mois, facture__tiers=tiers).exists():
                continue
            cumul = CommandeAchatFDT.objects.filter(tiers=tiers, date__year=mois.year, date__month=mois.month) \
                .aggregate(t=Sum('poids'))['t'] or ZERO
            if cumul and cumul >= tp.seuil_kg:
                montant = tp.montant_forfait + cumul * tp.montant_kg
                lignes.append((tp, cumul, montant.quantize(Decimal('1'))))
    return lignes


@transaction.atomic
def generer_receptions_factures(debut, fin, date_compta, user=None):
    """Tâche § 1.4 : réceptions (un ticket = une réception) puis factures groupées par fournisseur."""
    if fin < debut:
        raise ErreurMetier('La plage de dates est incohérente.')
    mois = debut.replace(day=1)
    if (fin.year, fin.month) != (debut.year, debut.month) or (date_compta.year, date_compta.month) != (debut.year, debut.month):
        raise ErreurMetier('RG-1.7 : la plage de pesée et la date de comptabilisation doivent appartenir au même mois — '
                           'un ticket ne peut pas être facturé sur un autre mois que celui de sa pesée.')
    commandes = list(CommandeAchatFDT.objects.select_related('ticket__lot', 'tiers')
                     .filter(ticket__statut='VALIDE', date__range=(debut, fin)).order_by('date', 'id'))
    if not commandes:
        raise ErreurMetier('Aucun ticket validé à réceptionner sur cette période.')
    bilan = {'receptions': 0, 'factures': []}
    par_tiers = {}
    fdt = Article.objects.get(code='FDT')
    # Inventaire intermittent (M2-2) : l'achat et les primes vont au compte d'achat, le stock attend la régularisation.
    achat = compte_regle('ACHAT_FDT', 'debit') if mode_inventaire('FDT') == 'INTERMITTENT' else None
    for c in commandes:
        lot = c.ticket.lot
        r = ReceptionFDT.objects.create(commande=c, date=c.date, lot=lot, poids=c.poids, valeur=c.montant)
        mouvement(c.date, 'FDT', entrepot('FDT', lot.usine), c.poids, c.montant, r.numero,
                  f'Réception {c.tiers.nom} — ticket {c.ticket.numero}', lot=lot)
        # Réception : stock contre le compte d'attente « biens reçus non facturés » (§ 8.2.3 a).
        # Analytique : l'achat entre au centre de stock avec la zone de l'apporteur, le site et les kilos.
        comptabiliser('RECEPTION_FDT', c.date, f'Réception {r.numero} — {c.tiers.nom}', c.montant, c.tiers, r.numero,
                      compte_debit=achat, analytique_debit={'zone': c.tiers.zone, 'usine': lot.usine, 'article': fdt, 'quantite': c.poids})
        c.ticket.statut = 'RECEPTIONNE'
        c.ticket.save()
        bilan['receptions'] += 1
        par_tiers.setdefault(c.tiers, []).append(c)

    for tiers, cmds in par_tiers.items():
        livraisons = sum((c.montant for c in cmds), ZERO)
        f = FactureAchatFDT(tiers=tiers, date=date_compta, periode_debut=debut, periode_fin=fin,
                            montant_livraisons=livraisons)
        fne.a_certifier(f)              # bordereau d'achat de produits agricoles à certifier (FNE)
        f.save()
        for c in cmds:
            c.facture = f
            c.save()
            c.ticket.statut = 'FACTURE'
            c.ticket.save()
        # Primes : acquises, ajoutées au dû et ventilées sur le coût de revient du fond de tasse (RG-1.9).
        primes, primes_par_site = ZERO, []
        for tp, base, montant in _primes(tiers, cmds, mois, fin):
            LignePrime.objects.create(facture=f, type=tp, mois=mois, base_kg=base, montant=montant)
            primes += montant
        if primes:
            poids_total = sum((c.poids for c in cmds), ZERO)
            reste = primes
            for i, c in enumerate(cmds):
                part = reste if i == len(cmds) - 1 else (primes * c.poids / poids_total).quantize(Decimal('1'))
                reste -= part
                mouvement(date_compta, 'FDT', entrepot('FDT', c.ticket.lot.usine), 0, part, f.numero,
                          f'Primes ventilées — {tiers.nom}', lot=c.ticket.lot)
                primes_par_site.append({'part': part, 'zone': tiers.zone, 'usine': c.ticket.lot.usine, 'article': fdt})
        # Retenues
        retenues = ZERO
        for n in NatureRetenue.objects.filter(active=True):
            if n.cooperatives_seulement and tiers.type != 'COOPERATIVE':
                continue
            m = (livraisons * n.taux / 100 + n.forfait).quantize(Decimal('1'))
            if m:
                LigneRetenue.objects.create(facture=f, nature=n, montant=m)
                retenues += m
        # Avances : les prioritaires d'abord, sans jamais rendre le net négatif.
        disponible = livraisons + primes - retenues
        recup = ZERO
        for a in Avance.objects.filter(tiers=tiers, statut='APPROUVEE').select_related('type') \
                .order_by('-type__prioritaire', 'date', 'id'):
            m = min(a.a_recuperer(livraisons), disponible - recup)
            if m > 0:
                RecuperationAvance.objects.create(avance=a, facture=f, montant=m)
                recup += m
                if a.solde() <= 0:
                    a.statut = 'SOLDEE'
                    a.save()
        f.montant_primes, f.montant_retenues, f.montant_avances = primes, retenues, recup
        f.net_a_payer = livraisons + primes - recup - retenues          # RG-1.3
        f.save()
        lib = f'Décompte {f.numero} — {tiers.nom}'
        comptabiliser('FACTURE_FDT', date_compta, lib, livraisons, tiers, f.numero)      # solde l'attente
        comptabiliser('PRIME_FDT', date_compta, f'Primes — {lib}', primes, tiers, f.numero, compte_debit=achat,
                      analytique_debit=primes_par_site)
        comptabiliser('RECUP_AVANCE', date_compta, f'Récupération d\'avance — {lib}', recup, tiers, f.numero)
        comptabiliser('RETENUE', date_compta, f'Retenue — {lib}', retenues, tiers, f.numero,
                      analytique_credit={'zone': tiers.zone})          # la retenue diminue le coût d'achat de la zone
        if f.net_a_payer == 0:
            _solder(f)
        bilan['factures'].append(f)
    return bilan


def _solder(facture):
    facture.statut = 'PAYEE'
    facture.save()
    TicketPesee.objects.filter(commande__facture=facture).update(statut='PAYE')
    lettrer(facture.tiers, facture.numero)


# ---------------------------------------------------------------- Ordres de paiement

@transaction.atomic
def generer_ordre_paiement(debut, fin, mode, date_ordre, user=None):
    """RG-1.11 : regroupe sur un seul ordre les nets à payer de la période pour un mode de règlement."""
    factures = FactureAchatFDT.objects.filter(statut='VALIDEE', date__range=(debut, fin), tiers__mode_reglement=mode)
    if not factures.exists():
        raise ErreurMetier('Aucun décompte à payer pour ce mode de règlement sur la période.')
    sans_rib = [f.tiers.nom for f in factures if mode == 'VIREMENT' and not f.tiers.rib]
    if sans_rib:
        raise ErreurMetier('Coordonnées bancaires manquantes : ' + ', '.join(sorted(set(sans_rib))) + '.')
    o = OrdrePaiement.objects.create(mode=mode, date=date_ordre, periode_debut=debut, periode_fin=fin)
    factures.update(ordre=o, statut='EN_PAIEMENT')
    return o


def valider_ordre(ordre, user=None, data=None):
    if ordre.statut != 'BROUILLON':
        raise ErreurMetier('Cet ordre est déjà validé.')
    ordre.statut = 'VALIDE'
    ordre.save()
    journaliser(user, ordre, 'Validation')


@transaction.atomic
def annuler_ordre(ordre, user=None, data=None):
    if ordre.statut == 'EXECUTE':
        raise ErreurMetier('Un ordre exécuté ne peut plus être annulé.')
    ordre.factures.update(statut='VALIDEE', ordre=None)
    journaliser(user, ordre, 'Annulation')
    ordre.delete()
    return 'Ordre annulé : les décomptes sont de nouveau à payer.'


@transaction.atomic
def executer_ordre(ordre, user=None, data=None):
    """L'exécution comptabilise les règlements et lettre les factures (§ 1.7)."""
    if ordre.statut != 'VALIDE':
        raise ErreurMetier('L\'ordre doit être validé avant exécution.')
    ct = compte_tresorerie(ordre.mode)
    for f in ordre.factures.select_related('tiers'):
        comptabiliser(f'REGLEMENT_{ordre.mode}', ordre.date, f'Règlement {ordre.numero} — {f.tiers.nom}',
                      f.net_a_payer, f.tiers, f.numero, compte_credit=ct.compte)
        _solder(f)
    # Un seul mouvement de trésorerie par ordre groupé : c'est ce que montre le relevé bancaire.
    mouvement_tresorerie(ct, ordre.date, f'Ordre de paiement {ordre.numero} ({ordre.nb_beneficiaires()} bénéficiaires)',
                         ordre.numero, -ordre.total(), nature='ACHATS_FDT')
    ordre.statut = 'EXECUTE'
    ordre.save()
    journaliser(user, ordre, 'Exécution')


# ---------------------------------------------------------------- Pilotage

def encours_apporteurs(aujourdhui=None):
    """Tableau de bord du risque crédit : encours, balance âgée, exposition, apporteurs qui ne livrent plus."""
    aujourdhui = aujourdhui or timezone.localdate()
    lignes = []
    for t in Tiers.objects.filter(avances__statut='APPROUVEE').distinct():
        tranches = [ZERO] * 4
        for a in t.avances.filter(statut='APPROUVEE'):
            age = (aujourdhui - a.date).days
            tranches[0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3] += a.solde()
        encours = sum(tranches, ZERO)
        if not encours:
            continue
        derniere = t.tickets.order_by('-date').values_list('date', flat=True).first()
        livre_90j = t.commandes_fdt.filter(date__gte=aujourdhui - timedelta(days=90)).aggregate(s=Sum('montant'))['s'] or ZERO
        lignes.append({'tiers': t, 'encours': encours, 'tranches': tranches, 'derniere': derniere,
                       'livre_90j': livre_90j,
                       'exposition': (encours / livre_90j * 100).quantize(Decimal('1')) if livre_90j else None,
                       'inactif': not derniere or (aujourdhui - derniere).days > 30})
    lignes.sort(key=lambda l: -l['encours'])
    return lignes
