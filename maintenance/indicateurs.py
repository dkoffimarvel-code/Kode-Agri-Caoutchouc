"""Coûts de maintenance et indicateurs de fiabilité (§ 10.7), états (§ 10.8) et tâches de l'accueil."""
from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.crud import a_role
from core.models import ZERO, en_devise_societe, entrepot, stock
from . import services as s
from .models import (DemandeIntervention, Equipement, OrdreTravail, PieceCritique, PlanPreventif, TempsPasse, ajouter_mois,
                     heures, montant_recu)

PREVENTIF = ('PREVENTIF', 'REGLEMENTAIRE')                # face au correctif, pour le ratio préventif / correctif
UN = Decimal('1')


def _instant(jour):
    return timezone.make_aware(datetime.combine(jour, time.min))


def _pct(part, total, pas='0.1'):
    return (Decimal(100) * part / total).quantize(Decimal(pas)) if total else None


# ---------------------------------------------------------------- Coûts (§ 10.7)

def cout_ot(ot):
    """Coût cumulé de l'OT : main-d'œuvre valorisée, pièces sorties du magasin, sous-traitance."""
    mo, pieces, sous_traitance = ot.cout_main_oeuvre(), ot.cout_pieces(), ot.cout_sous_traitance()
    return {'main_oeuvre': mo, 'pieces': pieces, 'sous_traitance': sous_traitance, 'total': mo + pieces + sous_traitance}


def _couts_directs(debut, fin):
    """{équipement : {nature : montant}} des coûts engagés sur la période, chacun à sa date : le temps passé à son jour,
    la pièce à sa sortie du magasin, la prestation à sa réception (la clôture de l'OT), le forfait à sa facture."""
    from achats.models import LigneReception, LigneSortie
    from compta.models import LigneFacture
    directs = defaultdict(lambda: defaultdict(lambda: ZERO))
    for t in TempsPasse.objects.filter(date__range=(debut, fin)).select_related('ordre'):
        directs[t.ordre.equipement_id]['main_oeuvre'] += t.cout()
    for l in LigneSortie.objects.filter(sortie__ordre_travail__isnull=False, sortie__statut='VALIDE',
                                        sortie__date__range=(debut, fin)).select_related('sortie__ordre_travail'):
        directs[l.sortie.ordre_travail.equipement_id]['pieces'] += l.valeur
    for lr in (LigneReception.objects.filter(reception__type='TRAVAUX', reception__statut='VALIDEE', reception__date__range=(debut, fin))
               .exclude(reception__commande__ordres_travail=None).select_related('ligne__commande')
               .prefetch_related('reception__commande__ordres_travail')):
        ot = lr.reception.commande.ordres_travail.all()[0]
        directs[ot.equipement_id]['sous_traitance'] += montant_recu(lr)
    for lf in (LigneFacture.objects.filter(contrat_maintenance__isnull=False, facture__date__range=(debut, fin))
               .exclude(facture__statut__in=('BROUILLON', 'EN_CONTROLE')).select_related('facture', 'contrat_maintenance')):
        directs[lf.contrat_maintenance.equipement_id]['sous_traitance'] += en_devise_societe(lf.montant(), lf.facture.taux_change)
    return directs


def _ligne(**cles):
    return {**cles, 'main_oeuvre': ZERO, 'pieces': ZERO, 'sous_traitance': ZERO, 'total': ZERO}


def _ajouter(ligne, montants):
    for nature, montant in montants.items():
        ligne[nature] += montant
        ligne['total'] += montant


def couts(debut, fin):
    """Coûts de maintenance de la période : par équipement (cumulés sur ce qui s'y rattache), par atelier, par site."""
    directs = _couts_directs(debut, fin)
    parc = Equipement.objects.in_bulk()
    par_equipement, par_atelier, par_site, total = {}, {}, {}, _ligne()
    for pk, montants in directs.items():
        equipement = parc[pk]
        for e in equipement.ascendants() + [equipement]:
            _ajouter(par_equipement.setdefault(e.pk, _ligne(equipement=parc[e.pk])), montants)
        _ajouter(par_atelier.setdefault(equipement.atelier_id, _ligne(atelier=equipement.atelier)), montants)
        _ajouter(par_site.setdefault(equipement.usine_id, _ligne(usine=equipement.usine)), montants)
        _ajouter(total, montants)
    return {'equipements': sorted(par_equipement.values(), key=lambda l: l['equipement'].chemin()),
            'ateliers': sorted(par_atelier.values(), key=lambda l: (l['atelier'] is None, str(l['atelier'] or ''))),
            'sites': sorted(par_site.values(), key=lambda l: l['usine'].code), 'total': total['total'], 'detail': total}


def cout_equipement(equipement, debut, fin):
    ids = equipement.ids_descendants()
    return sum((sum(m.values(), ZERO) for pk, m in _couts_directs(debut, fin).items() if pk in ids), ZERO)


def arbitrage(equipement):
    """Réparer ou remplacer (§ 10.7) : le coût de maintenance des douze derniers mois face à la valeur du bien immobilisé.
    Au-delà de sa valeur nette comptable, le remplacement est à étudier."""
    jour = s.aujourd_hui()
    cout = cout_equipement(equipement, ajouter_mois(jour, -12) + timedelta(days=1), jour)
    immo = equipement.immobilisation
    valeur, vnc = (immo.valeur_brute(), immo.vnc()) if immo is not None else (None, None)
    return {'cout_12_mois': cout, 'valeur': valeur, 'vnc': vnc, 'a_etudier': vnc is not None and cout > vnc}


# ---------------------------------------------------------------- Fiabilité (§ 10.7)

def _ordres(equipement):
    ids = equipement.ids_descendants()
    return list(OrdreTravail.objects.filter(equipement_id__in=ids).exclude(statut='ANNULE').select_related('type', 'cause'))


def fiabilite(equipement, debut, fin):
    """Disponibilité (temps de marche / temps requis), MTBF (temps de marche / pannes), MTTR (durée moyenne de réparation)
    et part du préventif, sur la période. Les arrêts d'un sous-ensemble arrêtent sa machine."""
    du, au = _instant(debut), _instant(fin + timedelta(days=1))
    maintenant = s.maintenant()
    requis = equipement.temps_requis_jour() * ((fin - debut).days + 1)
    ordres = _ordres(equipement)
    arrets = ZERO
    for ot in ordres:                                     # chaque arrêt pour sa part dans la période
        if ot.arret_debut:
            arrets += max(heures(max(ot.arret_debut, du), min(ot.arret_fin or maintenant, au)), ZERO)
    arrets = min(arrets, requis)
    pannes = [ot for ot in ordres if ot.correctif() and ot.instant_panne() and du <= ot.instant_panne() < au]
    reparations = [ot.duree_intervention() for ot in pannes if ot.debut and ot.fin]
    executes = [ot for ot in ordres if ot.debut and du <= ot.debut < au]
    preventifs = sum(ot.type.famille in PREVENTIF for ot in executes)
    correctifs = sum(ot.type.famille == 'CORRECTIF' for ot in executes)
    marche = requis - arrets
    return {'equipement': equipement, 'requis': requis, 'arrets': arrets, 'marche': marche, 'pannes': len(pannes),
            'preventifs': preventifs, 'correctifs': correctifs, 'disponibilite': _pct(marche, requis),
            'mtbf': (marche / len(pannes)).quantize(Decimal('0.01')) if pannes else None,
            'mttr': (sum(reparations, ZERO) / len(reparations)).quantize(Decimal('0.01')) if reparations else None,
            'ratio_preventif': _pct(preventifs, preventifs + correctifs)}


def tableau_fiabilite(debut, fin, usine=None):
    machines = Equipement.objects.filter(niveau='MACHINE', actif=True).select_related('usine', 'atelier', 'parent')
    if usine is not None:
        machines = machines.filter(usine=usine)
    return [fiabilite(m, debut, fin) for m in sorted(machines, key=lambda e: e.chemin())]


def causes_recurrentes(debut, fin):
    """Les causes des pannes de la période, des plus fréquentes aux plus rares (§ 10.4)."""
    du, au = _instant(debut), _instant(fin + timedelta(days=1))
    causes = {}
    for ot in OrdreTravail.objects.filter(cause__isnull=False, type__famille='CORRECTIF').exclude(statut='ANNULE').select_related('cause', 'equipement'):
        if ot.instant_panne() and du <= ot.instant_panne() < au:
            ligne = causes.setdefault(ot.cause_id, {'cause': ot.cause, 'nombre': 0, 'arret': ZERO, 'equipements': set()})
            ligne['nombre'] += 1
            ligne['arret'] += ot.duree_arret()
            ligne['equipements'].add(ot.equipement.designation)
    return sorted(causes.values(), key=lambda l: (-l['nombre'], -l['arret'], l['cause'].libelle))


# ---------------------------------------------------------------- Plan de charge (§ 10.8)

def plan_de_charge(debut, semaines=6):
    """OT à réaliser par semaine et par technicien (heures estimées), échéances préventives et arrêts négociés."""
    fin = debut + timedelta(weeks=semaines) - timedelta(days=1)
    ouverts = OrdreTravail.objects.filter(statut__in=('A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE', 'EN_COURS')) \
        .select_related('equipement', 'technicien', 'type')
    lundis = [debut - timedelta(days=debut.weekday()) + timedelta(weeks=i) for i in range(semaines)]
    charge = defaultdict(lambda: defaultdict(lambda: ZERO))
    sans_date = []
    for ot in ouverts:
        if ot.date_prevue is None:
            sans_date.append(ot)
            continue
        lundi = max(ot.date_prevue - timedelta(days=ot.date_prevue.weekday()), lundis[0])
        if lundi <= lundis[-1]:
            charge[ot.technicien][lundi] += ot.duree_estimee
    techniciens = sorted(charge, key=lambda t: (t is None, str(t or '')))
    lignes = [{'technicien': t, 'semaines': [charge[t][l] for l in lundis], 'total': sum(charge[t].values(), ZERO)} for t in techniciens]
    echeances = [p for p in PlanPreventif.objects.filter(actif=True, equipement__actif=True).select_related('equipement', 'type', 'compteur')
                 if not p.sur_compteur() and p.prochaine_echeance and p.prochaine_echeance <= fin]
    arrets = [ot for ot in ouverts if ot.arret_prevu_debut and timezone.localdate(ot.arret_prevu_debut) <= fin
              and timezone.localdate(ot.arret_prevu_fin or ot.arret_prevu_debut) >= debut]
    return {'lundis': lundis, 'lignes': lignes, 'sans_date': sans_date, 'ordres': sorted(ouverts, key=lambda ot: (s.RANG[ot.priorite], ot.date_prevue or debut.max, ot.pk)),
            'echeances': sorted(echeances, key=lambda p: p.prochaine_echeance), 'arrets': sorted(arrets, key=lambda ot: ot.arret_prevu_debut),
            'a_generer': s.plans_echus()}


def disponibilite_postes():
    """Pour la production (module 4) : l'état des équipements rattachés à ses postes de charge et leurs arrêts négociés."""
    lignes = []
    for e in Equipement.objects.filter(poste_charge__isnull=False, actif=True).select_related('poste_charge__centre__usine'):
        prevus = OrdreTravail.objects.filter(equipement_id__in=e.ids_descendants(), arret_prevu_debut__isnull=False,
                                             statut__in=('A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE')).order_by('arret_prevu_debut')
        lignes.append({'equipement': e, 'poste': e.poste_charge, 'etat': e.etat(), 'arrets': list(prevus)})
    return sorted(lignes, key=lambda l: (l['poste'].centre.usine.code, l['poste'].code))


# ---------------------------------------------------------------- Pièces critiques (§ 10.8)

def pieces_critiques():
    lignes = []
    for piece in PieceCritique.objects.select_related('article', 'usine').prefetch_related('equipements'):
        mag = entrepot('MAGASIN', piece.usine)
        q, reserve, commande = stock(article=piece.article, entrepot=mag)[0], s.reserve(piece.article, mag), s.en_commande(piece.article, mag)
        alerte = q - reserve < piece.stock_minimum
        lignes.append({'piece': piece, 'magasin': mag, 'stock': q, 'reserve': reserve, 'disponible': q - reserve, 'en_commande': commande,
                       'alerte': alerte, 'a_commander': alerte and commande <= 0})
    return lignes


# ---------------------------------------------------------------- Tâches

def taches(user):
    """Ce que la maintenance attend de l'utilisateur : [(libellé, nombre, adresse)]."""
    from compta.models import FactureFournisseur
    from core.ecrans import ACHATS, ADMIN, MAINT, RESP_MAINT
    from . import contrats as ct
    liste = []
    ordres = reverse('liste', args=['ordres-travail'])
    atelier = OrdreTravail.objects.exclude(externe=True, equipement__niveau='VEHICULE')     # le parc conduit ceux-là
    if a_role(user, [RESP_MAINT, ADMIN]):
        liste += [('Demandes d\'intervention à qualifier', DemandeIntervention.objects.filter(statut='NOUVELLE').count(),
                   reverse('liste', args=['demandes-intervention']) + '?statut=NOUVELLE'),
                  ('Ordres de travail à planifier', atelier.filter(statut='A_PLANIFIER').count(), f'{ordres}?statut=A_PLANIFIER'),
                  ('Ordres de travail en attente de pièce', OrdreTravail.objects.filter(statut='ATTENTE_PIECE').count(),
                   f'{ordres}?statut=ATTENTE_PIECE'),
                  ('Ordres de travail terminés à clôturer', atelier.filter(statut='TERMINE').count(), f'{ordres}?statut=TERMINE'),
                  ('Plans préventifs arrivés à échéance', len(s.plans_echus()), reverse('maintenance-plan-de-charge')),
                  ('Pièces critiques à réapprovisionner', sum(l['a_commander'] for l in pieces_critiques()), reverse('maintenance-pieces')),
                  ('Factures de maintenance bloquées par un écart',
                   sum(ct.de_maintenance(f) for f in FactureFournisseur.objects.filter(statut='EN_CONTROLE')), reverse('maintenance-factures'))]
    if a_role(user, [ACHATS, ADMIN]):
        liste.append(('Visites contractuelles à commander', len(ct.visites_a_commander()),
                      reverse('liste', args=['contrats-maintenance']) + '?statut=ACTIF'))
    technicien = s.technicien_de(user)
    if technicien is not None and a_role(user, [MAINT, RESP_MAINT, ADMIN]):
        liste.append(('Ordres de travail à exécuter', OrdreTravail.objects.filter(statut__in=('PLANIFIE', 'EN_COURS'), technicien=technicien).count(),
                      f'{ordres}?technicien={technicien.pk}'))
    return liste
