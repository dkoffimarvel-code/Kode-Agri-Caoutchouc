"""Règles du module 11 : relevés des compteurs, pleins de carburant (§ 11.3) et relevés des cartes carburant, rapprochés puis
facturés. L'entretien de la flotte (§ 11.2, RG-11.1) suit les plans et les ordres de travail du module 10."""
import csv
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction

from core.crud import a_role
from core.ecrans import ADMIN, COMPTA, PARC
from core.models import ErreurMetier, journaliser
from maintenance import services as ms
from maintenance.models import quantite
from .models import LigneReleve, Plein, normaliser

GESTIONNAIRES = [PARC, ADMIN]
COMPTABLES = [COMPTA, ADMIN]
TOLERANCE_QUANTITE = Decimal('0.02')                       # écart de litres toléré entre le relevé et le plein saisi
COLONNES = ('date', 'immatriculation', 'carte', 'litres', 'montant')


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _exiger_role(user, roles, message):
    _exiger(user is None or a_role(user, roles), message)


def _fcfa(valeur):
    return quantite(Decimal(valeur).quantize(Decimal('1')))


# ---------------------------------------------------------------- Compteurs (§ 11.1, RG-11.1)

def relever(vehicule, user=None, data=None):
    """Relevé du compteur depuis la fiche : il alimente l'anticipation des entretiens."""
    _exiger_role(user, GESTIONNAIRES + ms.EQUIPE, 'Le relevé des compteurs des véhicules revient au parc automobile.')
    data = data or {}
    jour = ms._date(data.get('date'), 'Indiquez la date du relevé.')
    valeur = ms.nombre(data.get('valeur'), 'La valeur relevée est un nombre.')
    ordres = ms.enregistrer_releve(vehicule.compteur_principal(), jour, valeur, user)
    return f'Relevé enregistré : {quantite(valeur)} {vehicule.unite()} au {jour:%d/%m/%Y}.' + _entretiens(ordres)


def _entretiens(ordres):
    return f' Seuil d\'entretien atteint — ordre de travail d\'entretien : {", ".join(o.numero for o in ordres)}.' if ordres else ''


# ---------------------------------------------------------------- Pleins (§ 11.3)

@transaction.atomic
def valider_plein(plein, user=None, data=None):
    """Le plein relève le compteur, sort le gasoil de la cuve sur le véhicule — à son centre de coûts et dans sa zone de
    collecte — ou se valorise au prix de la station ; sa consommation est comparée à la référence du véhicule."""
    from achats import services as acs
    from achats.models import LigneSortie, SortieStock
    from . import indicateurs as ind
    _exiger(plein.statut == 'SAISI', 'Ce plein est déjà validé.')
    _exiger_role(user, GESTIONNAIRES, 'La saisie du carburant revient au parc automobile.')
    v = plein.vehicule
    _exiger(v.actif, f'{v} est hors parc.')
    _exiger(plein.quantite > 0, 'La quantité est positive.')
    _exiger(plein.date <= ms.aujourd_hui(), 'Un plein ne se date pas dans le futur.')
    if v.reservoir and plein.quantite > v.reservoir:
        raise ErreurMetier(f'{quantite(plein.quantite)} L : plus que le réservoir de {v.immatriculation} ({quantite(v.reservoir)} L).')
    if plein.source != 'CUVE':
        _exiger(plein.prix_unitaire, 'Indiquez le prix au litre payé.')
        _exiger(plein.source not in Plein.STATION or plein.fournisseur_id, 'Indiquez la station ou la compagnie pétrolière.')
    plein.zone = plein.zone or v.zone
    ordres = ms.enregistrer_releve(v.compteur_principal(), plein.date, plein.compteur, user)
    if plein.source == 'CUVE':
        bon = SortieStock.objects.create(date=plein.date, entrepot=ms.magasin(v.equipement), centre_cout=v.centre_cout, zone=plein.zone,
                                         vehicule=v, motif=f'Plein {plein.numero} — {v.immatriculation}')
        LigneSortie.objects.create(sortie=bon, article=v.carburant or ind.gasoil(), quantite=plein.quantite)
        acs.valider_sortie(bon, user)
        plein.sortie, plein.montant = bon, bon.lignes.get().valeur
        plein.prix_unitaire = (plein.montant / Decimal(plein.quantite)).quantize(Decimal('0.01'))
    else:
        plein.montant = (Decimal(plein.quantite) * Decimal(plein.prix_unitaire)).quantize(Decimal('1'))
    plein.statut, plein.saisi_par = 'VALIDE', ms._auteur(user)
    plein.save()
    journaliser(user, plein, 'Validation', f'{quantite(plein.quantite)} L — {_fcfa(plein.montant)} FCFA')
    message = f'Plein {plein.numero} validé : {quantite(plein.quantite)} L, {_fcfa(plein.montant)} FCFA.'
    conso = ind.consommation(plein)
    if conso is not None:
        message += f' Consommation : {quantite(conso)} {ind.unite_conso(v)}'
        message += f', en dérive face aux {quantite(v.consommation_reference)} de référence.' if ind.derive(plein) else '.'
    return message + _entretiens(ordres)


# ---------------------------------------------------------------- Relevés des cartes carburant (§ 11.3)

def _nombre(texte, ligne, quoi):
    try:
        return Decimal(str(texte).replace(' ', '').replace('\xa0', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ErreurMetier(f'Relevé, ligne {ligne} : {quoi} illisible ({texte}).')


@transaction.atomic
def importer_releve(releve, fichier, user=None):
    """Importe le relevé de la compagnie (CSV « ; » : date, immatriculation, carte, litres, montant). Tout ou rien."""
    _exiger_role(user, GESTIONNAIRES, 'L\'import des relevés de carburant revient au parc automobile.')
    _exiger(releve.statut == 'A_RAPPROCHER', 'Ce relevé est déjà rapproché.')
    contenu = fichier.read()
    if isinstance(contenu, bytes):
        contenu = contenu.decode('utf-8-sig')
    lignes = list(csv.DictReader(contenu.splitlines(), delimiter=';'))
    entetes = {(c or '').strip().lower() for c in (lignes[0].keys() if lignes else [])}
    _exiger(lignes and set(COLONNES) <= entetes, f'Le relevé n\'a pas les colonnes attendues : {", ".join(COLONNES)}.')
    crees = 0
    for i, l in enumerate(lignes, start=2):
        l = {(k or '').strip().lower(): (v or '').strip() for k, v in l.items()}
        try:
            jour = datetime.strptime(l['date'], '%d/%m/%Y').date()
        except ValueError:
            raise ErreurMetier(f'Relevé, ligne {i} : date illisible ({l["date"]}).')
        LigneReleve.objects.create(releve=releve, date=jour, immatriculation=l['immatriculation'][:20], carte=l['carte'][:30],
                                   quantite=_nombre(l['litres'], i, 'quantité'), montant=_nombre(l['montant'], i, 'montant'))
        crees += 1
    journaliser(user, releve, 'Import', f'{crees} ligne(s)')
    return f'{crees} ligne(s) importée(s).'


@transaction.atomic
def rapprocher(releve, user=None, data=None):
    """Chaque ligne du relevé retrouve son plein : même véhicule, à un jour près, à 2 % près sur les litres."""
    _exiger_role(user, GESTIONNAIRES + COMPTABLES, 'Le rapprochement des relevés de carburant revient au parc automobile.')
    _exiger(releve.statut != 'FACTURE', 'Ce relevé est déjà facturé.')
    _exiger(releve.lignes.exists(), 'Ce relevé n\'a aucune ligne : importez le fichier de la compagnie ou saisissez ses lignes.')
    pris = set(LigneReleve.objects.values_list('plein_id', flat=True))          # les pleins déjà rapprochés, ici ou ailleurs
    for ligne in releve.lignes.filter(plein__isnull=True):
        candidats = [p for p in Plein.objects.filter(statut='VALIDE', source__in=Plein.STATION, fournisseur=releve.fournisseur,
                                                     date__range=(ligne.date - timedelta(days=1), ligne.date + timedelta(days=1)))
                     .select_related('vehicule')
                     if p.pk not in pris and normaliser(p.vehicule.immatriculation) == normaliser(ligne.immatriculation)
                     and abs(p.quantite - ligne.quantite) <= ligne.quantite * TOLERANCE_QUANTITE]
        if candidats:
            plein = min(candidats, key=lambda p: (abs((p.date - ligne.date).days), abs(p.quantite - ligne.quantite), p.pk))
            ligne.plein = plein
            ligne.save()
            pris.add(plein.pk)
    reste = releve.lignes.filter(plein__isnull=True).count()
    releve.statut = 'A_RAPPROCHER' if reste else 'RAPPROCHE'
    releve.save()
    journaliser(user, releve, 'Rapprochement', f'{reste} ligne(s) à justifier')
    return f'{releve.lignes.count() - reste} ligne(s) rapprochée(s) ; {reste} à justifier.'


@transaction.atomic
def facturer(releve, user=None, data=None):
    """Le relevé rapproché devient la facture du fournisseur, une ligne par véhicule et par zone de collecte : la charge de
    carburant va au centre de coûts du véhicule. Les montants du relevé sont ceux de la pompe, taxes comprises."""
    from compta.models import FactureFournisseur, LigneFacture
    from . import indicateurs as ind
    _exiger_role(user, COMPTABLES, 'La facture du relevé de carburant revient à la comptabilité.')
    _exiger(releve.statut != 'FACTURE', 'Ce relevé est déjà facturé.')
    orphelines = list(releve.lignes.filter(plein__isnull=True))
    _exiger(not orphelines, 'Lignes du relevé sans plein saisi : ' + ', '.join(
        f'{l.date:%d/%m/%Y} {l.immatriculation} {quantite(l.quantite)} L' for l in orphelines) + '. Saisissez-les, puis rapprochez.')
    _exiger(releve.lignes.exists(), 'Ce relevé n\'a aucune ligne.')
    _exiger(not FactureFournisseur.objects.filter(fournisseur=releve.fournisseur, reference=releve.reference).exists(),
            'Cette référence de facture existe déjà pour ce fournisseur.')
    groupes = {}
    for l in releve.lignes.select_related('plein__vehicule__centre_cout', 'plein__zone'):
        g = groupes.setdefault((l.plein.vehicule, l.plein.zone), {'montant': Decimal(0), 'litres': Decimal(0), 'pleins': 0})
        g['montant'] += l.montant
        g['litres'] += l.quantite
        g['pleins'] += 1
    facture = FactureFournisseur.objects.create(fournisseur=releve.fournisseur, reference=releve.reference, date=releve.date, taux_tva=0)
    compte = ind.gasoil().famille.compte_charge
    for (vehicule, zone), g in sorted(groupes.items(), key=lambda c: (c[0][0].immatriculation, c[0][1].code if c[0][1] else '')):
        LigneFacture.objects.create(facture=facture, libelle=f'Carburant {vehicule.immatriculation} — {g["pleins"]} plein(s), '
                                                             f'{quantite(g["litres"])} L',
                                    compte=compte, centre_cout=vehicule.centre_cout, zone=zone, quantite=1, prix_unitaire=g['montant'])
    releve.statut, releve.facture = 'FACTURE', facture
    releve.save()
    journaliser(user, releve, 'Facture', facture.numero)
    return f'Facture {facture.numero} préparée : à vérifier et valider en comptabilité.'
