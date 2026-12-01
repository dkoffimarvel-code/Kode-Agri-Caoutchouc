"""Règles des affectations (§ 11.5) : départ et retour d'une mission avec le relevé du compteur, un seul engagement à la fois
pour un véhicule et pour un conducteur (RG-11.5), conformité du véhicule, kilomètres imputés au centre bénéficiaire, ordre de
mission transmis au module RH et paie (RG-11.6), incidents."""
from datetime import datetime, time

from django.db import transaction
from django.utils import timezone

from core.models import ErreurMetier, journaliser
from maintenance import services as ms
from maintenance.models import quantite
from .models import Affectation
from .services import GESTIONNAIRES, _entretiens, _exiger, _exiger_role


def _role(user):
    _exiger_role(user, GESTIONNAIRES, 'Le suivi des affectations revient au parc automobile.')


def _instant(data, quoi):
    """Le moment saisi (date et heure, l'une ou l'autre facultative), sinon maintenant ; jamais dans le futur."""
    maintenant = ms.maintenant()
    local = timezone.localtime(maintenant)
    jour = ms._date(data.get('date'), f'La date du {quoi} est illisible.') if data.get('date') else local.date()
    try:
        heure = time.fromisoformat(data['heure']) if data.get('heure') else local.time()
    except ValueError:
        raise ErreurMetier(f'L\'heure du {quoi} est illisible.')
    instant = timezone.make_aware(datetime.combine(jour, heure))
    _exiger(instant <= maintenant, f'Le {quoi} ne se date pas dans le futur.')
    return instant


def _compteur(data, quoi):
    _exiger(str(data.get('km') or '').strip(), f'Indiquez le compteur au {quoi}.')
    return ms.nombre(data['km'], f'Le compteur au {quoi} est un nombre.')


def _jour(instant):
    return timezone.localtime(instant).date()


@transaction.atomic
def demarrer(aff, user=None, data=None):
    """Le véhicule part : conforme, en service, ni lui ni son conducteur engagés ailleurs (RG-11.5) ; le compteur est relevé."""
    _exiger(aff.statut == 'PLANIFIEE', 'Seule une affectation planifiée démarre.')
    _role(user)
    data = data or {}
    depart = _instant(data, 'départ')
    ordres = []
    if aff.mode == 'PROPRE':
        v = aff.vehicule
        _exiger(v.actif, f'{v} est hors parc.')
        manques = v.non_conformites(_jour(depart))
        _exiger(not manques, f'{v.immatriculation} n\'est pas conforme : {" ; ".join(manques)}.')
        _exiger(v.etat() != 'Immobilisé', f'{v.immatriculation} est immobilisé : une panne ou une intervention l\'arrête.')
        for champ, sujet in (('vehicule', v.immatriculation), ('conducteur', aff.conducteur.nom if aff.conducteur_id else '')):
            autre = Affectation.objects.filter(statut='EN_COURS', **{champ: getattr(aff, champ)}).first()      # elle est planifiée
            _exiger(autre is None, f'{sujet} est déjà engagé sur l\'affectation {autre.numero if autre else ""} (RG-11.5).')
        km = _compteur(data, 'départ')
        ordres = ms.enregistrer_releve(v.compteur_principal(), _jour(depart), km, user)
        aff.km_depart = km
    else:
        from .prestations import exiger_engagee
        exiger_engagee(aff)
    aff.statut, aff.depart_reel = 'EN_COURS', depart
    aff.save()
    journaliser(user, aff, 'Départ', f'{timezone.localtime(depart):%d/%m/%Y %H:%M}')
    compteur = f', {quantite(aff.km_depart)} {aff.unite()}' if aff.km_depart is not None else ''
    return f'Affectation {aff.numero} en cours : départ à {timezone.localtime(depart):%H:%M}{compteur}.' + _entretiens(ordres)


@transaction.atomic
def terminer(aff, user=None, data=None):
    """Retour de mission : le compteur est relevé, les kilomètres vont au centre bénéficiaire. Confiée à un transporteur, la
    tournée se clôt sur sa commande approuvée, qui est réceptionnée (RG-11.4, RG-11.3)."""
    _exiger(aff.statut == 'EN_COURS', 'Seule une affectation en cours se termine.')
    _role(user)
    data = data or {}
    retour = _instant(data, 'retour')
    _exiger(retour >= aff.depart_reel, f'Le retour suit le départ ({timezone.localtime(aff.depart_reel):%d/%m/%Y à %H:%M}).')
    ordres = []
    if aff.mode == 'PROPRE':
        km = _compteur(data, 'retour')
        _exiger(km >= aff.km_depart, f'Le compteur au retour ({quantite(km)} {aff.unite()}) ne peut être inférieur au départ '
                                     f'({quantite(aff.km_depart)} {aff.unite()}).')
        ordres = ms.enregistrer_releve(aff.vehicule.compteur_principal(), _jour(retour), km, user)
        aff.km_retour = km
    else:
        from .prestations import receptionner
        receptionner(aff, user)
    aff.statut, aff.retour_reel = 'TERMINEE', retour
    aff.save()
    _unites_oeuvre(aff)
    journaliser(user, aff, 'Retour', f'{timezone.localtime(retour):%d/%m/%Y %H:%M}')
    if aff.mode == 'EXTERNE':
        return f'Affectation {aff.numero} terminée : la prestation du transporteur est réceptionnée.'
    parcouru = f'{quantite(aff.distance())} km parcourus' if aff.unite() == 'km' else f'{quantite(aff.distance())} h de marche'
    return f'Affectation {aff.numero} terminée : {parcouru}.' + _entretiens(ordres)


def _unites_oeuvre(aff):
    """Les kilomètres (ou heures) d'un véhicule dont le coût est une charge indirecte vont au centre principal bénéficiaire
    de la mission : la base de la répartition du coût du véhicule (module 9)."""
    from gestion.models import UniteOeuvre
    if aff.mode != 'PROPRE' or not aff.beneficiaire_id or aff.vehicule.centre_cout.type != 'INDIRECT' or not aff.distance():
        return None
    return UniteOeuvre.objects.create(date=_jour(aff.retour_reel), charge=aff.vehicule.centre_cout, centre=aff.beneficiaire,
                                      quantite=aff.distance(), commentaire=f'{aff.numero} — {aff.vehicule.immatriculation}'[:150])


def annuler(aff, user=None, data=None):
    _exiger(aff.statut == 'PLANIFIEE', 'Seule une affectation planifiée s\'annule.')
    _role(user)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif de l\'annulation.')
    if aff.mode == 'EXTERNE':
        from .prestations import retirer
        retirer(aff, user, motif)
    aff.statut = 'ANNULEE'
    aff.save()
    journaliser(user, aff, 'Annulation', motif)
    return f'Affectation {aff.numero} annulée.'


@transaction.atomic
def generer_mission(aff, user=None, data=None):
    """RG-11.6 — une fois la tournée terminée, l'ordre de mission du conducteur (véhicule, itinéraire, dates et kilométrage
    réels) est transmis au module RH et paie, qui calcule les indemnités. Un seul par affectation."""
    from rh import missions
    from rh.models import OrdreMission
    _exiger(aff.mode == 'PROPRE', 'Une tournée confiée à un transporteur n\'a pas d\'ordre de mission.')
    _exiger(aff.statut == 'TERMINEE', 'L\'ordre de mission se génère une fois l\'affectation terminée (RG-11.6).')
    _exiger(aff.ordre_mission_id is None,
            f'L\'ordre de mission de cette affectation existe déjà : {aff.ordre_mission.numero if aff.ordre_mission_id else ""}.')
    _role(user)
    v, unite = aff.vehicule, aff.unite()
    debut, fin = _jour(aff.depart_reel), _jour(aff.retour_reel)
    releves = (f'{v.immatriculation} : {quantite(aff.km_depart)} {unite} au départ, {quantite(aff.km_retour)} {unite} au retour : '
               f'{quantite(aff.distance())} {unite}.')
    om = OrdreMission.objects.create(
        missionnaire=aff.conducteur, objet=f'{aff.get_type_mission_display()} — {aff.numero}'[:200], destination=aff.destination[:150],
        itineraire='\n'.join(x for x in (aff.itineraire.strip(), releves) if x), date_debut=debut, date_fin=fin,
        transport='VEHICULE_SERVICE', vehicule=v.immatriculation, centre_cout=aff.beneficiaire or v.centre_cout, zone=aff.zone)
    missions.soumettre(om, None)                      # transmis : la hiérarchie l'approuve, le service RH le décompte
    aff.ordre_mission = om
    aff.save()
    journaliser(user, aff, 'Ordre de mission', om.numero)
    return (f'Ordre de mission {om.numero} transmis au service RH et paie : {aff.conducteur.nom}, du {debut:%d/%m/%Y} au '
            f'{fin:%d/%m/%Y}.')


@transaction.atomic
def immobiliser(incident, user=None, data=None):
    """Les dégâts arrêtent le véhicule : une demande d'intervention, avec arrêt, part à la maintenance."""
    from maintenance.models import DemandeIntervention
    _exiger(incident.demande_id is None, f'Une demande d\'intervention est déjà émise : '
                                         f'{incident.demande.numero if incident.demande_id else ""}.')
    _exiger(incident.vehicule_id is not None, 'Cet incident ne porte pas sur un véhicule de la flotte.')
    _role(user)
    di = DemandeIntervention.objects.create(
        equipement=incident.vehicule.equipement, date=ms.maintenant(), arret=True, urgence='URGENTE',
        symptome=f'{incident.get_nature_display()} du {timezone.localtime(incident.date):%d/%m/%Y} : {incident.description}')
    di.emetteur = ms._auteur(user)
    di.save()
    incident.demande = di
    incident.save()
    journaliser(user, incident.vehicule, 'Immobilisation', f'{di.numero} — {incident}')
    return f'Demande d\'intervention {di.numero} émise : {incident.vehicule.immatriculation} est immobilisé jusqu\'à sa réparation.'
