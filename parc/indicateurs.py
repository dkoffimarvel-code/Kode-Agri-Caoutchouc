"""États du module 11 : consommation et dérives (§ 11.3), échéancier des documents (§ 11.4), coût de revient du véhicule
(§ 11.6), tâches du gestionnaire de flotte."""
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse

from core.crud import a_role
from core.models import ZERO, Article, param
from maintenance import indicateurs as mind
from maintenance import services as ms
from .models import CATEGORIES, Plein, ReleveCarburant, Vehicule


def gasoil():
    return Article.objects.get(code='GASOIL')


def unite_conso(vehicule):
    return 'L/h' if vehicule.compteur == 'HEURES' else 'L/100 km'


# ---------------------------------------------------------------- Consommation (§ 11.3)

def _segment(plein):
    """(litres, distance) depuis le plein complet précédent : tout ce qui a été versé depuis, jusqu'à ce plein compris."""
    if not plein.complet or plein.statut != 'VALIDE':
        return None
    valides = Plein.objects.filter(vehicule_id=plein.vehicule_id, statut='VALIDE')
    precedent = valides.filter(complet=True, compteur__lt=plein.compteur).order_by('-compteur', '-id').first()
    if precedent is None:
        return None
    litres = valides.filter(compteur__gt=precedent.compteur, compteur__lte=plein.compteur).aggregate(t=Sum('quantite'))['t']
    return litres, plein.compteur - precedent.compteur


def _ramener(litres, distance, vehicule):
    return (litres * (1 if vehicule.compteur == 'HEURES' else 100) / distance).quantize(Decimal('0.1'))


def consommation(plein):
    """Litres aux 100 km (aux heures-moteur pour un engin) entre deux pleins complets."""
    segment = _segment(plein)
    return _ramener(*segment, plein.vehicule) if segment else None


def derive(plein):
    """Au-delà de la référence du véhicule, tolérance comprise : surconsommation, fuite ou usage non conforme à vérifier."""
    conso, reference = consommation(plein), plein.vehicule.consommation_reference
    if conso is None or not reference:
        return False
    return conso > reference * (1 + Decimal(param('PARC_TOLERANCE_CONSOMMATION')) / 100)


def distance(vehicule, debut, fin):
    """Kilomètres (ou heures) parcourus sur la période, d'après les relevés du compteur."""
    releves = vehicule.compteur_principal().releves
    arrivee = releves.filter(date__lte=fin).order_by('-date', '-valeur', '-id').first()
    depart = (releves.filter(date__lt=debut).order_by('-date', '-valeur', '-id').first()
              or releves.order_by('date', 'valeur', 'id').first())          # sans relevé antérieur : le tout premier
    return max(arrivee.valeur - depart.valeur, ZERO) if arrivee and depart else ZERO


def suivi_carburant(debut, fin):
    """Par véhicule : litres, coût, distance, consommation moyenne d'un plein complet à l'autre, et pleins en dérive."""
    lignes = []
    for v in Vehicule.objects.filter(actif=True).select_related('equipement'):
        pleins = list(v.pleins.filter(statut='VALIDE', date__range=(debut, fin)).order_by('compteur', 'id'))
        segments = [s for s in (_segment(p) for p in pleins) if s]
        litres_mesures, parcourus = sum((s[0] for s in segments), ZERO), sum((s[1] for s in segments), ZERO)
        lignes.append({'vehicule': v, 'pleins': len(pleins), 'litres': sum((p.quantite for p in pleins), ZERO),
                       'montant': sum((p.montant for p in pleins), ZERO), 'distance': distance(v, debut, fin),
                       'moyenne': _ramener(litres_mesures, parcourus, v) if parcourus else None, 'unite': unite_conso(v),
                       'reference': v.consommation_reference, 'derives': [p for p in pleins if derive(p)]})
    return lignes


# ---------------------------------------------------------------- Échéancier des documents (§ 11.4)

def echeancier(jour=None):
    """Documents en vigueur à échéance et documents obligatoires manquants, des plus urgents aux plus lointains."""
    jour = jour or ms.aujourd_hui()
    lignes = []
    for v in Vehicule.objects.filter(actif=True):
        en_vigueur = {d.type_id: d for d in v.documents_en_vigueur()}
        for t in v.types_requis():
            d = en_vigueur.get(t.pk)
            if d is None and t.obligatoire:
                lignes.append({'vehicule': v, 'type': t, 'document': None, 'echeance': None, 'statut': 'Manquant'})
            elif d is not None and t.a_echeance:
                lignes.append({'vehicule': v, 'type': t, 'document': d, 'echeance': d.date_echeance, 'statut': d.statut(jour)})
    return sorted(lignes, key=lambda l: (l['echeance'] is not None, l['echeance'] or date.min, l['vehicule'].immatriculation,
                                         l['type'].code))


# ---------------------------------------------------------------- Coût de revient (§ 11.6)

def cout_de_revient(vehicule, debut, fin):
    """Carburant, entretien et réparations (les OT, au temps passé, aux pièces et aux prestations), pneumatiques et
    consommables sortis du magasin pour le véhicule, amortissement, assurance et taxes — rapportés au compteur."""
    from achats.models import LigneSortie
    from immobilisations.models import EcheanceAmortissement
    carburant = vehicule.pleins.filter(statut='VALIDE', date__range=(debut, fin)).aggregate(t=Sum('montant'))['t'] or ZERO
    consommables = LigneSortie.objects.filter(
        sortie__vehicule=vehicule, sortie__statut='VALIDE', sortie__date__range=(debut, fin), sortie__ordre_travail__isnull=True,
        sortie__pleins__isnull=True).aggregate(t=Sum('valeur'))['t'] or ZERO
    amortissement = (EcheanceAmortissement.objects.filter(immobilisation_id=vehicule.immobilisation_id, date__range=(debut, fin))
                     .aggregate(t=Sum('montant'))['t'] or ZERO) if vehicule.immobilisation_id else ZERO
    cout = {'vehicule': vehicule, 'carburant': carburant, 'entretien': mind.cout_equipement(vehicule.equipement, debut, fin),
            'consommables': consommables, 'amortissement': amortissement,
            'assurance_taxes': sum((d.cout_sur(debut, fin) for d in vehicule.documents.all()), ZERO),
            'distance': distance(vehicule, debut, fin), 'unite': vehicule.unite()}
    cout['total'] = sum(cout[c] for c in ('carburant', 'entretien', 'consommables', 'amortissement', 'assurance_taxes'))
    cout['par_unite'] = (cout['total'] / cout['distance']).quantize(Decimal('0.01')) if cout['distance'] else None
    return cout


def couts_flotte(debut, fin):
    """Coût de revient de chaque véhicule et de chaque catégorie d'usage sur la période ; dans une catégorie, les véhicules
    au kilomètre et les engins à l'heure-moteur forment deux lignes."""
    vehicules = [cout_de_revient(v, debut, fin) for v in Vehicule.objects.select_related('equipement').order_by('immatriculation')]
    vehicules = [c for c in vehicules if c['vehicule'].actif or c['total']]
    categories = []
    for code, libelle in CATEGORIES:
        for unite in ('km', 'h'):
            membres = [c for c in vehicules if c['vehicule'].categorie == code and c['unite'] == unite]
            if membres:
                total, parcouru = sum(c['total'] for c in membres), sum(c['distance'] for c in membres)
                categories.append({'categorie': libelle, 'unite': unite, 'vehicules': len(membres), 'total': total, 'distance': parcouru,
                                   'par_unite': (total / parcouru).quantize(Decimal('0.01')) if parcouru else None})
    return {'vehicules': vehicules, 'categories': categories, 'total': sum((c['total'] for c in vehicules), ZERO)}


# ---------------------------------------------------------------- Tâches

def taches(user):
    from core.ecrans import ADMIN, PARC
    if not a_role(user, [PARC, ADMIN]):
        return []
    jour = ms.aujourd_hui()
    echeances = echeancier(jour)
    return [
        ('Documents réglementaires à renouveler', sum(l['statut'] == 'À renouveler' for l in echeances), reverse('parc-echeancier')),
        ('Véhicules non conformes (document échu ou manquant)', sum(not v.conforme(jour) for v in Vehicule.objects.filter(actif=True)),
         reverse('parc-echeancier')),
        ('Pleins à valider', Plein.objects.filter(statut='SAISI').count(), reverse('liste', args=['pleins']) + '?statut=SAISI'),
        ('Consommations en dérive (30 derniers jours)',
         sum(derive(p) for p in Plein.objects.filter(date__gte=jour - timedelta(days=30)).select_related('vehicule')),
         reverse('parc-carburant')),
        ('Relevés de carburant à rapprocher ou facturer', ReleveCarburant.objects.exclude(statut='FACTURE').count(),
         reverse('liste', args=['releves-carburant'])),
    ]
