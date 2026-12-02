"""Fabriques de données pour les tests : un stock de colis sans rejouer toute la chaîne à la main."""
from datetime import date
from decimal import Decimal as D

from core.models import Article, Parcelle, Tiers, Usine
from planteurs import services as ps
from planteurs.models import LotFDT, PrixApromac, TicketPesee
from production import services as prs
from production.models import OFMelange, OFProduction, Panier, PosteCharge

MESURES_TSR10 = dict(p0=D('35'), pri=D('70'), imp=D('0.05'), vm=D('0.5'), azote=D('0.4'), cendres=D('0.4'))


def fdt_en_stock(kg, mois=date(2026, 3, 1), zone=None):
    """Achète kg de fond de tasse à 350 FCFA le kg (le prix du mois peut être fixé avant l'appel) et retourne son lot :
    ticket pesé le 5 du mois, réceptionné et décompté le 28. L'apporteur est rattaché à la zone de collecte indiquée.
    Le référentiel de base (commande initialiser) doit être chargé."""
    usine = Usine.objects.get(code='U01')
    PrixApromac.objects.get_or_create(mois=mois, defaults=dict(prix_usine=350, prix_bord_champ=335))
    planteur = Tiers.objects.create(type='PLANTEUR', nom='Planteur de la fabrique', rib='CI000', zone=zone)
    Parcelle.objects.create(tiers=planteur, reference='P1', latitude=5, longitude=-3, conforme_eudr=True)
    lot = LotFDT.objects.create(numero=f'LOT-FAB-{LotFDT.objects.count() + 1}', date=mois, usine=usine)
    ticket = TicketPesee.objects.create(numero=f'TK-FAB-{TicketPesee.objects.count() + 1}', date=mois.replace(day=5),
                                        tiers=planteur, lot=lot, poids_net=kg, statut='CONTROLE')
    ps.valider_ticket(ticket)
    ps.generer_receptions_factures(mois, mois.replace(day=28), mois.replace(day=28))
    return lot


def colis_en_stock(*descriptions, mois=date(2026, 3, 1), zone=None, essai=False):
    """Fabrique un colis par description et les retourne dans l'ordre.

    Une description est un dictionnaire de mesures qui remplacent celles d'un TSR10 standard ; la clé « motif »
    déclasse le colis pour un défaut de texture ; None laisse le colis sans spécification laboratoire.
    Chaque colis consomme 2 100 kg de fond de tasse acheté 350 FCFA le kg : son coût est de 735 000 FCFA (le prix du mois
    peut être fixé avant l'appel). L'apporteur est rattaché à la zone de collecte indiquée. Avec essai, l'OF est un OF
    d'essai. Le référentiel de base (commande initialiser) doit être chargé.
    """
    usine = Usine.objects.get(code='U01')
    n = len(descriptions)
    lot = fdt_en_stock(2100 * n, mois, zone)
    melange = OFMelange.objects.create(usine=usine, date=mois)
    melange.lignes.create(lot=lot, parts=1)
    prs.lancer_melange(melange)
    of = OFProduction.objects.create(usine=usine, date=mois, grade_vise=Article.objects.get(code='TSR10'),
                                     type='ESSAI' if essai else 'PRODUCTION')
    of.affectations.create(melange=melange, quantite_humide=2100 * n)
    prs.lancer_of(of)
    sechoir = PosteCharge.objects.filter(est_sechoir=True, centre__usine=usine).first()
    panier = Panier.objects.create(of=of, numero_panier='1', sechoir=sechoir, date_production=mois, heure_sortie='08:00',
                                   cycle_sechage=200, nb_pains=36 * n, nb_balles=36 * n, temp_bruleur1=118,
                                   temp_bruleur2=112, temp_balles=60)
    prs.valider_panier(panier)
    resultat = []
    for description in descriptions:
        mesures = dict(description or {})
        colis = prs.declarer_colis(of, [(panier, 36)], mois, mesures.pop('motif', ''))
        if description is not None:
            for nom, valeur in {**MESURES_TSR10, **mesures}.items():
                setattr(colis, nom, valeur)
            colis.save()
            prs.valider_specification(colis)
            colis.refresh_from_db()
        resultat.append(colis)
    return resultat
