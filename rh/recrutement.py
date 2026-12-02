"""Recrutement (§ 7.5) : demande de personnel et son circuit (RG-7.6), pipeline des candidatures, décision d'embauche
(RG-7.7) et prise de fonction, qui ouvre le dossier du collaborateur (§ 7.1)."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction

from core.crud import a_role
from core.ecrans import ADMIN, DG
from core.hierarchie import approbateurs, approuve_pour, fiche, gestionnaire, perimetre
from core.models import ErreurMetier, Tiers, journaliser, montant_affiche, param
from . import services as s
from .models import (Candidature, Contrat, DemandePersonnel, EtapeRecrutement, Poste, PriseDeFonction, ajouter_mois)

DIRECTION = [DG, ADMIN]


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _demandeur(demande, user):
    return user is not None and demande.demandeur.utilisateur_id == user.pk


# ---------------------------------------------------------------- Demande de personnel (§ 7.5.1, RG-7.6)

def soumettre(demande, user=None, data=None):
    """Le demandeur soumet son besoin ; le service RH peut saisir pour lui. Sans hiérarchie joignable, la demande va
    directement au service RH."""
    _exiger(demande.statut == 'BROUILLON', 'Cette demande a déjà été soumise.')
    _exiger(user is None or _demandeur(demande, user) or gestionnaire(user),
            'Le demandeur soumet sa demande ; le service RH peut la saisir pour lui.')
    s._valider(demande)
    demande.statut = 'SOUMISE' if approbateurs(demande.demandeur) else 'VALIDATION_RH'
    demande.date_soumission, demande.saisie_par = s.aujourd_hui(), s._auteur(user)
    demande.save()
    journaliser(user, demande, 'Soumission', f'{demande.effectif} poste(s), {montant_affiche(demande.masse_salariale())} par an')
    return f'Demande {demande.numero} soumise.'


def direction_requise(demande):
    """RG-7.6 : une création de poste va toujours à la direction ; un remplacement, au-delà du seuil budgétaire."""
    return demande.motif == 'CREATION' or demande.masse_salariale() >= param('RECRUTEMENT_SEUIL_DIRECTION')


def decide(demande, user):
    """L'utilisateur décide-t-il de la demande à son étape ? Jamais de la sienne."""
    if user is None:
        return True
    if _demandeur(demande, user):
        return False
    if demande.statut == 'SOUMISE':
        return approuve_pour(demande.demandeur, user)
    if demande.statut == 'VALIDATION_RH':
        return gestionnaire(user)
    return demande.statut == 'VALIDATION_DG' and a_role(user, DIRECTION)


def _exiger_decideur(demande, user):
    _exiger(demande.statut in DemandePersonnel.EN_ATTENTE, 'Cette demande n\'attend pas de décision.')
    qui = {'SOUMISE': f'à la hiérarchie de {demande.demandeur.nom}', 'VALIDATION_RH': 'au service RH',
           'VALIDATION_DG': 'à la direction'}[demande.statut]
    _exiger(decide(demande, user), f'Cette validation revient {qui}.')


@transaction.atomic
def approuver(demande, user=None, data=None):
    _exiger_decideur(demande, user)
    auteur = s._auteur(user)
    if demande.statut == 'SOUMISE':
        demande.statut, demande.approbateur = 'VALIDATION_RH', auteur
    elif demande.statut == 'VALIDATION_RH':
        demande.statut, demande.valideur_rh = ('VALIDATION_DG' if direction_requise(demande) else 'APPROUVEE'), auteur
    else:
        demande.statut, demande.valideur_dg = 'APPROUVEE', auteur
    demande.save()
    journaliser(user, demande, 'Validation', demande.get_statut_display())
    statut = demande.get_statut_display()
    return f'Demande {demande.numero} : {statut[:1].lower()}{statut[1:]}.'


def refuser(demande, user=None, data=None):
    _exiger_decideur(demande, user)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif du refus.')
    demande.statut, demande.motif_refus = 'REFUSEE', motif[:200]
    demande.save()
    journaliser(user, demande, 'Refus', motif)
    return f'Demande {demande.numero} refusée.'


@transaction.atomic
def annuler(demande, user=None, data=None):
    """Le besoin disparaît : la demande est annulée, ses candidatures en cours closes."""
    _exiger(demande.statut not in ('POURVUE', 'REFUSEE', 'ANNULEE'), 'Cette demande ne peut plus être annulée.')
    _exiger(user is None or _demandeur(demande, user) or gestionnaire(user), 'Seuls le demandeur et le service RH annulent la demande.')
    _exiger(not demande.recrutes(), 'Un candidat est déjà recruté sur cette demande : elle ne s\'annule plus.')
    motif = ((data or {}).get('motif') or '').strip()
    demande.candidatures.filter(statut='EN_COURS').update(statut='REFUSEE', motif_refus='AUTRE',
                                                          motif_precision='Recrutement annulé')
    demande.statut, demande.motif_refus = 'ANNULEE', motif[:200]
    demande.save()
    journaliser(user, demande, 'Annulation', motif)
    return f'Demande {demande.numero} annulée.'


def ouvrir(demande, user=None, data=None):
    """RG-7.6 — le service RH publie l'offre d'une demande approuvée ; une création de poste s'ouvre sur le poste créé
    entre-temps au paramétrage, de la catégorie approuvée."""
    _exiger(demande.statut == 'APPROUVEE', 'Seule une demande approuvée ouvre un poste (RG-7.6).')
    _exiger(user is None or gestionnaire(user), 'L\'ouverture du poste revient au service RH.')
    choisi = (data or {}).get('poste')
    if choisi:
        demande.poste = Poste.objects.filter(pk=choisi, actif=True).first()
    _exiger(demande.poste is not None, 'Choisissez le poste ouvert : créez-le d\'abord dans le paramétrage (Postes de travail).')
    _exiger(demande.poste.categorie_id == demande.categorie_id,
            f'Ce poste relève de la catégorie « {demande.poste.categorie} », pas de celle que la demande a fait approuver.')
    demande.statut, demande.ouverte_le = 'OUVERTE', s.aujourd_hui()
    demande.save()
    journaliser(user, demande, 'Ouverture du poste', demande.poste.intitule)
    return f'Poste « {demande.poste.intitule} » ouvert : les candidatures peuvent être reçues.'


# ---------------------------------------------------------------- Pipeline des candidatures (§ 7.5.2)

def _exiger_recruteur(user):
    _exiger(user is None or gestionnaire(user), 'Le pipeline des candidatures est tenu par le service RH.')


def _exiger_en_cours(candidature):
    _exiger(candidature.statut == 'EN_COURS', f'Cette candidature est close ({candidature.get_statut_display().lower()}).')


def avancer(candidature, user=None, data=None):
    """Étape suivante du pipeline, dans l'ordre paramétré ; la proposition se fait avec ses conditions."""
    _exiger_recruteur(user)
    _exiger_en_cours(candidature)
    suivante = EtapeRecrutement.objects.filter(actif=True, ordre__gt=candidature.etape.ordre).first()
    _exiger(suivante is not None and not suivante.proposition,
            'L\'étape suivante est la proposition d\'embauche : faites l\'offre avec ses conditions.')
    candidature.etape = suivante
    candidature.save()
    journaliser(user, candidature, 'Étape', suivante.libelle)
    return f'{candidature.nom} : {suivante.libelle.lower()}.'


def refuser_candidature(candidature, user=None, data=None):
    data = data or {}
    _exiger_recruteur(user)
    _exiger_en_cours(candidature)
    motif = data.get('motif') or ''
    _exiger(motif in dict(Candidature.MOTIFS_REFUS), 'Indiquez le motif du refus : il est conservé pour l\'historique.')
    candidature.statut, candidature.motif_refus = 'REFUSEE', motif
    candidature.motif_precision = (data.get('precision') or '').strip()[:200]
    candidature.save()
    journaliser(user, candidature, 'Refus', candidature.get_motif_refus_display())
    return f'Candidature de {candidature.nom} refusée.'


def desister(candidature, user=None, data=None):
    _exiger_recruteur(user)
    _exiger_en_cours(candidature)
    candidature.statut, candidature.motif_precision = 'DESISTEMENT', ((data or {}).get('precision') or '').strip()[:200]
    candidature.save()
    journaliser(user, candidature, 'Désistement', candidature.motif_precision)
    return f'Désistement de {candidature.nom} enregistré.'


def _date(valeur, message):
    try:
        return date.fromisoformat(valeur or '')
    except ValueError:
        raise ErreurMetier(message)


def proposer(candidature, user=None, data=None):
    """§ 7.5.3 — l'offre : contrat, salaire, période d'essai bornée par la catégorie du poste (RG-7.7), prise de fonction."""
    data = data or {}
    _exiger_recruteur(user)
    _exiger_en_cours(candidature)
    etape = EtapeRecrutement.objects.filter(proposition=True).first()
    _exiger(etape is not None, 'Aucune étape de proposition n\'est paramétrée.')
    type_contrat = data.get('type_contrat') or ''
    _exiger(type_contrat in dict(Contrat.TYPES), 'Indiquez le type de contrat proposé.')
    mode = data.get('mode') or 'MENSUEL'
    _exiger(mode in dict(Contrat.MODES), 'Indiquez si la rémunération proposée est mensuelle ou horaire.')
    try:
        salaire = Decimal(str(data.get('salaire') or '0').replace(',', '.').replace(' ', ''))
    except InvalidOperation:
        salaire = Decimal(0)
    _exiger(salaire > 0, 'Indiquez le salaire proposé.')
    prise = _date(data.get('date_prise_fonction'), 'Indiquez la date de prise de fonction.')
    fin_cdd = None
    if type_contrat == 'CDD':
        fin_cdd = _date(data.get('date_fin'), 'Un contrat à durée déterminée a un terme : indiquez-le.')
        _exiger(fin_cdd > prise, 'Le terme du contrat suit la prise de fonction.')
    essai = int(data.get('essai_mois') or 0)
    categorie = candidature.demande.poste.categorie
    _exiger(0 <= essai <= categorie.essai_max_mois,
            f'La période d\'essai des « {categorie.libelle} » ne dépasse pas {categorie.essai_max_mois} mois (RG-7.7).')
    candidature.etape, candidature.type_contrat, candidature.salaire_propose = etape, type_contrat, salaire
    candidature.mode_remuneration = mode
    candidature.essai_mois, candidature.date_prise_fonction, candidature.date_fin_cdd = essai or None, prise, fin_cdd
    candidature.save()
    journaliser(user, candidature, 'Proposition', f'{type_contrat}, {montant_affiche(salaire)}, prise de fonction le {prise:%d/%m/%Y}')
    return f'Proposition faite à {candidature.nom}.'


@transaction.atomic
def recruter(candidature, user=None, data=None):
    """§ 7.5.4 — la décision d'embauche : la fiche employé est créée à partir de la candidature, sans ressaisie, avec son
    contrat (à mettre en vigueur) et la liste de ses démarches d'arrivée. Le poste se pourvoit."""
    data = data or {}
    _exiger_recruteur(user)
    _exiger_en_cours(candidature)
    _exiger(candidature.etape.proposition and candidature.salaire_propose,
            'Faites d\'abord la proposition d\'embauche, avec ses conditions.')
    demande = candidature.demande                     # ouverte, elle a un poste à pourvoir : pourvue dès la dernière embauche
    _exiger(demande.statut == 'OUVERTE', f'La demande {demande.numero} n\'a plus de poste à pourvoir.')
    prise = candidature.date_prise_fonction
    salarie = Tiers.objects.create(
        type='SALARIE', nom=candidature.nom, sexe=candidature.sexe, date_naissance=candidature.date_naissance,
        telephone=candidature.telephone, localite=candidature.localite, situation_matrimoniale=candidature.situation_matrimoniale,
        enfants_a_charge=candidature.enfants_a_charge, responsable=demande.demandeur, date_embauche=prise,
        badge=(data.get('badge') or '').strip())
    contrat = Contrat.objects.create(
        salarie=salarie, type=candidature.type_contrat, date_debut=prise, date_fin=candidature.date_fin_cdd, poste=demande.poste,
        usine=demande.usine, centre_cout=demande.centre_cout, horaire=demande.horaire,
        mode_remuneration=candidature.mode_remuneration, salaire_base=candidature.salaire_propose,
        fin_essai=ajouter_mois(prise, candidature.essai_mois) - timedelta(days=1) if candidature.essai_mois else None)
    PriseDeFonction.objects.create(candidature=candidature, salarie=salarie, contrat=contrat, date_prise_fonction=prise)
    candidature.statut, candidature.salarie = 'RECRUTEE', salarie
    candidature.save()
    if demande.a_pourvoir() == 0:                     # les autres candidats en sont avertis : leur dossier est clos
        demande.statut, demande.pourvue_le = 'POURVUE', s.aujourd_hui()
        demande.save()
        demande.candidatures.filter(statut='EN_COURS').update(statut='REFUSEE', motif_refus='POSTE_POURVU')
    journaliser(user, candidature, 'Recrutement', f'{salarie.code} — contrat {contrat.numero}')
    return (f'{salarie.nom} est recruté : fiche {salarie.code} et contrat {contrat.numero} créés. Mettez le contrat en vigueur, '
            'puis suivez les démarches de sa prise de fonction.')


# ---------------------------------------------------------------- Périmètre et états (§ 7.5.6)

def demandes_visibles(user):
    """Ses propres demandes et celles de son équipe ; toutes pour le service RH et la direction."""
    demandes = DemandePersonnel.objects.all()
    if gestionnaire(user) or a_role(user, DIRECTION):
        return demandes
    moi = fiche(user)
    return demandes.filter(demandeur_id__in=perimetre(user) | {moi.pk if moi else 0})


def demandes_par_statut():
    compte = lambda *statuts: DemandePersonnel.objects.filter(statut__in=statuts).count()        # noqa: E731
    return {'BROUILLON': compte('BROUILLON'), 'EN_ATTENTE': compte(*DemandePersonnel.EN_ATTENTE), 'APPROUVEE': compte('APPROUVEE'),
            'OUVERTE': compte('OUVERTE')}


def pipeline():
    """Par poste ouvert : candidatures en cours à chaque étape, recrutées et refusées."""
    etapes = list(EtapeRecrutement.objects.filter(actif=True))
    lignes = []
    for demande in DemandePersonnel.objects.filter(statut='OUVERTE').select_related('poste').order_by('ouverte_le', 'id'):
        candidatures = list(demande.candidatures.all())
        lignes.append({'demande': demande,
                       'etapes': [(e, sum(c.statut == 'EN_COURS' and c.etape_id == e.pk for c in candidatures)) for e in etapes],
                       'recrutees': sum(c.statut == 'RECRUTEE' for c in candidatures),
                       'refusees': sum(c.statut in ('REFUSEE', 'DESISTEMENT') for c in candidatures)})
    return lignes


def delai_moyen():
    """Délai moyen de recrutement, en jours : de la soumission de la demande à la prise de fonction."""
    delais = [(c.date_prise_fonction - c.demande.date_soumission).days
              for c in Candidature.objects.filter(statut='RECRUTEE').select_related('demande')]
    return round(sum(delais) / len(delais)) if delais else None


def registre_des_embauches():
    return [{'prise': p, 'complete': p.complete(), 'manquants': p.manquants(), 'alertes': p.alertes()}
            for p in PriseDeFonction.objects.select_related('salarie', 'contrat__poste', 'candidature__demande')]


def essais_en_cours():
    """Contrats en vigueur dont la période d'essai court encore, avec l'état de la visite médicale (RG-7.7)."""
    jour = s.aujourd_hui()
    lignes = []
    for contrat in Contrat.objects.filter(statut='ACTIF', fin_essai__gte=jour).select_related('salarie', 'poste'):
        prise = PriseDeFonction.objects.filter(contrat=contrat).first()
        lignes.append({'contrat': contrat, 'fin': contrat.fin_essai, 'jours_restants': (contrat.fin_essai - jour).days,
                       'visite': bool(prise and prise.visite_medicale and prise.certificat()), 'prise': prise})
    return lignes


def taches(user):
    """Ce que le recrutement attend de l'utilisateur : [(libellé, nombre, adresse)]."""
    from django.urls import reverse
    demandes = reverse('liste', args=['demandes-personnel'])
    en_attente = DemandePersonnel.objects.filter(statut__in=DemandePersonnel.EN_ATTENTE).select_related('demandeur__responsable')
    liste = [('Demandes de personnel à valider', sum(decide(d, user) for d in en_attente), demandes)]
    if gestionnaire(user):
        prises = list(PriseDeFonction.objects.select_related('contrat'))
        jour = s.aujourd_hui()
        liste += [('Postes approuvés à ouvrir', DemandePersonnel.objects.filter(statut='APPROUVEE').count(), f'{demandes}?statut=APPROUVEE'),
                  ('Prises de fonction incomplètes', sum(not p.complete() for p in prises), reverse('liste', args=['prises-de-fonction'])),
                  ('Déclarations CNPS d\'embauche en retard', sum(not p.declaration_cnps and jour > p.echeance_cnps() for p in prises),
                   reverse('liste', args=['prises-de-fonction']))]
    return liste
