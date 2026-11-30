"""Formation et suivi de carrière (§ 7.6) : plan de formation, sessions et présences, mise à jour des compétences
(RG-7.8), entretiens de carrière et leur périodicité (RG-7.9), contributions et financements du FDFP."""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum

from core.crud import a_role
from core.ecrans import ADMIN, DG
from core.hierarchie import approuve_pour, fiche, gestionnaire, perimetre
from core.models import ZERO, ErreurMetier, Tiers, journaliser, param, param_texte
from . import services as s
from .models import (ActionFormation, Competence, CompetenceSalarie, Contrat, EntretienCarriere, LigneBulletin, Presence,
                     RubriquePaie, SessionFormation, ajouter_mois, contrat_au)

DIRECTION = [DG, ADMIN]


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


def _exiger_rh(user, quoi):
    _exiger(user is None or gestionnaire(user), f'{quoi} revient au service RH.')


# ---------------------------------------------------------------- Fiche de compétences

def niveaux_actuels(salaries=None):
    """{(salarié, compétence): niveau} : le niveau le plus récent fait foi."""
    historique = CompetenceSalarie.objects.select_related('niveau').order_by('date', 'id')
    if salaries is not None:
        historique = historique.filter(salarie__in=salaries)
    return {(h.salarie_id, h.competence_id): h.niveau for h in historique}


def _noter(salarie, competence, niveau, jour, origine, seulement_plus_haut=False, **source):
    actuel = niveaux_actuels([salarie]).get((salarie.pk, competence.pk))
    if seulement_plus_haut and actuel is not None and actuel.rang >= niveau.rang:
        return False                                  # une formation ne fait jamais baisser un niveau
    CompetenceSalarie.objects.create(salarie=salarie, competence=competence, niveau=niveau, date=jour, origine=origine, **source)
    return True


# ---------------------------------------------------------------- Sessions de formation (§ 7.6.2, RG-7.8)

def _acquis(participant):
    """RG-7.8 : l'acquis validé porte la compétence de l'action au niveau visé."""
    session, action = participant.session, participant.session.action
    if action.competence_id is None:
        return False
    return _noter(participant.salarie, action.competence, action.niveau_vise, session.date_fin, 'FORMATION', seulement_plus_haut=True,
                  session=session)


@transaction.atomic
def valider_session(session, user=None, data=None):
    """La session achevée est validée : chaque participant dont l'acquis est validé voit sa compétence mise à jour."""
    _exiger(session.statut != 'VALIDEE', 'Cette session est déjà validée.')
    _exiger(session.statut == 'PLANIFIEE', 'Cette session est annulée.')
    _exiger_rh(user, 'La validation d\'une session')
    _exiger(s.aujourd_hui() > session.date_fin,
            f'La session n\'est pas achevée : elle se termine le {session.date_fin:%d/%m/%Y} (RG-7.8).')
    participants = list(session.participants.select_related('salarie'))
    _exiger(participants, 'Inscrivez les participants avant de valider la session.')
    session.statut, session.validee_par = 'VALIDEE', s._auteur(user)
    session.save()
    n = sum(_acquis(p) for p in participants if p.resultat == 'VALIDE')
    journaliser(user, session, 'Validation', f'{n} compétence(s) mise(s) à jour')
    return f'Session {session.numero} validée : {n} fiche(s) de compétences mise(s) à jour.'


def constater(participant, user=None, data=None):
    """Le résultat resté en attente à la validation de la session — un certificat délivré plus tard — se constate ensuite."""
    _exiger_rh(user, 'Le constat d\'un résultat')
    _exiger(participant.session.statut == 'VALIDEE', 'Tant que la session n\'est pas validée, le résultat se saisit sur sa ligne.')
    _exiger(participant.resultat == 'ATTENTE', 'Le résultat de ce participant est déjà constaté.')
    resultat = (data or {}).get('resultat')
    _exiger(resultat in ('VALIDE', 'NON_ACQUIS'), 'Indiquez le résultat : validé ou non acquis.')
    participant.resultat = resultat
    participant.save()
    if resultat == 'VALIDE':
        _acquis(participant)
    journaliser(user, participant.session, 'Résultat constaté', f'{participant.salarie.nom} : {participant.get_resultat_display()}')
    return f'{participant.salarie.nom} : {participant.get_resultat_display().lower()}.'


def annuler_session(session, user=None, data=None):
    _exiger(session.statut == 'PLANIFIEE', 'Seule une session planifiée s\'annule.')
    _exiger_rh(user, 'L\'annulation d\'une session')
    session.statut = 'ANNULEE'
    session.save()
    journaliser(user, session, 'Annulation')
    return f'Session {session.numero} annulée.'


@transaction.atomic
def relever_presences(session, user=None, cases=None):
    """Relevé des présences de toute la session : `cases` donne {(séance, participant): présent} ; une case absente du
    relevé est une absence."""
    _exiger_rh(user, 'Le relevé des présences')
    _exiger(session.statut == 'PLANIFIEE', 'La session est validée ou annulée : ses présences ne se modifient plus.')
    cases = cases or {}
    for seance in session.seances.all():
        for participant in session.participants.all():
            Presence.objects.update_or_create(seance=seance, participant=participant,
                                              defaults={'present': bool(cases.get((seance.pk, participant.pk)))})
    journaliser(user, session, 'Relevé des présences')
    return 'Présences enregistrées.'


# ---------------------------------------------------------------- Plan de formation et FDFP (§ 7.6.1, 7.6.5)

def beneficiaires(action):
    """Collaborateurs concernés : désignés, titulaires des postes visés, ou inscrits à l'une de ses sessions."""
    concernes = set(action.beneficiaires.values_list('pk', flat=True))
    concernes |= set(Contrat.objects.filter(statut='ACTIF', poste__in=action.postes.all()).values_list('salarie', flat=True))
    concernes |= set(action.sessions.exclude(statut='ANNULEE').values_list('participants__salarie', flat=True)) - {None}
    return concernes


def plan_de_formation(annee):
    """Plan annuel : actions, bénéficiaires, coûts prévus et réels, taux de réalisation et heures de formation."""
    lignes = [{'action': a, 'beneficiaires': len(beneficiaires(a)), 'realisee': a.realisee(), 'cout_reel': a.cout_reel(),
               'sessions': list(a.sessions.all())}
              for a in ActionFormation.objects.filter(annee=annee, annulee=False).select_related('competence')]
    realisees = sum(l['realisee'] for l in lignes)
    validees = SessionFormation.objects.filter(action__annee=annee, statut='VALIDEE')
    return {'actions': lignes, 'prevues': len(lignes), 'realisees': realisees,
            'taux': round(100 * realisees / len(lignes)) if lignes else None,
            'cout_prevu': sum((l['action'].cout_prevu for l in lignes), ZERO), 'cout_reel': sum((l['cout_reel'] for l in lignes), ZERO),
            'heures': sum((v.duree_heures * v.participants.count() for v in validees), ZERO)}


def suivi_fdfp(annee):
    """Taxes versées au FDFP sur les paies validées de l'année, et actions éligibles à son financement."""
    codes = [code.strip() for code in param_texte('FDFP_RUBRIQUES').split(',') if code.strip()]
    lignes = LigneBulletin.objects.filter(bulletin__statut='VALIDE', bulletin__periode__mois__year=annee, rubrique__code__in=codes)
    montants = dict(lignes.order_by().values_list('rubrique__code').annotate(t=Sum('montant')))
    taxes = [(r, Decimal(montants.get(r.code) or 0).quantize(Decimal('0.01')))       # SQLite additionne en flottants
             for r in sorted(RubriquePaie.objects.filter(code__in=codes), key=lambda r: codes.index(r.code))]
    eligibles = list(ActionFormation.objects.filter(annee=annee, annulee=False, eligible_fdfp=True))
    return {'taxes': taxes, 'contributions': sum((m for _, m in taxes), ZERO), 'eligibles': eligibles,
            'demande': sum((a.financement_demande for a in eligibles), ZERO), 'obtenu': sum((a.financement_obtenu for a in eligibles), ZERO)}


# ---------------------------------------------------------------- Entretiens de carrière (§ 7.6.3, RG-7.9)

def echeance(prise_de_fonction, rang):
    """RG-7.9 : six mois après la prise de fonction, six mois plus tard, puis chaque année."""
    return ajouter_mois(prise_de_fonction, 6 if rang == 1 else 12 * (rang - 1))


def _type(rang):
    return {1: 'SIX_MOIS', 2: 'UN_AN'}.get(rang, 'ANNUEL')


@transaction.atomic
def generer_entretiens(user=None, data=None):
    """Prépare les entretiens qui arrivent à échéance dans le délai de préavis : pour chaque collaborateur sous contrat,
    le suivant de son calendrier, s'il n'en a pas déjà un à réaliser. Sans historique, on part de son échéance la plus
    proche — pas de rattrapage des années passées. Renvoie le nombre d'entretiens créés."""
    jour = s.aujourd_hui()
    preavis = timedelta(days=int(param('ENTRETIEN_PREAVIS')))
    crees = 0
    for salarie in Tiers.objects.filter(type='SALARIE', actif=True, date_embauche__isnull=False).select_related('responsable'):
        if contrat_au(salarie, jour) is None:
            continue
        dernier = salarie.entretiens.order_by('-rang').first()
        if dernier is not None and dernier.statut == 'A_REALISER':
            continue
        if dernier is not None:
            rang = dernier.rang + 1
        else:
            rang = 1
            while echeance(salarie.date_embauche, rang) < jour - preavis:
                rang += 1
        prevue = echeance(salarie.date_embauche, rang)
        if prevue > jour + preavis:
            continue
        EntretienCarriere.objects.create(salarie=salarie, rang=rang, type=_type(rang), echeance=prevue, responsable=salarie.responsable)
        crees += 1
    return crees


def _sien(entretien, user):
    return user is not None and entretien.salarie.utilisateur_id == user.pk


def conduit(entretien, user):
    """Le responsable hiérarchique du collaborateur, ou le service RH ; jamais l'intéressé."""
    return user is None or (not _sien(entretien, user) and (approuve_pour(entretien.salarie, user) or gestionnaire(user)))


def auto_evaluer(entretien, user=None, data=None):
    _exiger(entretien.statut == 'A_REALISER', 'Cet entretien n\'attend plus d\'auto-évaluation.')
    _exiger(user is None or _sien(entretien, user), 'L\'auto-évaluation revient à la collaboratrice ou au collaborateur concerné.')
    texte = ((data or {}).get('texte') or '').strip()
    _exiger(texte, 'Rédigez votre bilan de la période écoulée.')
    entretien.auto_evaluation = texte
    entretien.save()
    journaliser(user, entretien, 'Auto-évaluation')
    return 'Auto-évaluation enregistrée : elle sera reprise pendant l\'entretien.'


@transaction.atomic
def realiser(entretien, user=None, data=None):
    """L'entretien a eu lieu : l'évaluation et la note sont arrêtées, les niveaux évalués portés à la fiche de compétences."""
    _exiger(entretien.statut == 'A_REALISER', 'Cet entretien n\'est plus à réaliser.')
    _exiger(conduit(entretien, user), f'L\'entretien est conduit par le responsable de {entretien.salarie.nom} ou par le service RH.')
    _exiger(entretien.evaluation.strip() and entretien.note_globale is not None,
            'Renseignez l\'évaluation du responsable et la note globale avant de clore l\'entretien.')
    s._valider(entretien)
    jour = s.aujourd_hui()
    entretien.statut, entretien.date_realisation = 'REALISE', jour
    entretien.save()
    for ligne in entretien.competences.select_related('competence', 'niveau'):
        _noter(entretien.salarie, ligne.competence, ligne.niveau, jour, 'ENTRETIEN', entretien=entretien)
    journaliser(user, entretien, 'Réalisation', f'note {entretien.note_globale}')
    return f'Entretien {entretien.numero} réalisé : la fiche de compétences de {entretien.salarie.nom} est à jour.'


def annuler_entretien(entretien, user=None, data=None):
    _exiger(entretien.statut == 'A_REALISER', 'Cet entretien n\'est plus à réaliser.')
    _exiger_rh(user, 'L\'annulation d\'un entretien')
    entretien.statut = 'ANNULE'
    entretien.save()
    journaliser(user, entretien, 'Annulation')
    return f'Entretien {entretien.numero} annulé.'


def entretiens_echus(user=None):
    """Entretiens arrivés à échéance sans être réalisés (RG-7.9) : ceux de son équipe, tous pour le service RH."""
    echus = EntretienCarriere.objects.filter(statut='A_REALISER', echeance__lt=s.aujourd_hui()).select_related('salarie', 'responsable')
    if user is not None and not gestionnaire(user):
        echus = echus.filter(salarie__in=perimetre(user))
    return list(echus)


def entretiens_visibles(user):
    """Les siens, ceux de son équipe ; tous pour le service RH et la direction."""
    entretiens = EntretienCarriere.objects.all()
    if gestionnaire(user) or a_role(user, DIRECTION):
        return entretiens
    moi = fiche(user)
    return entretiens.filter(salarie_id__in=perimetre(user) | {moi.pk if moi else 0})


# ---------------------------------------------------------------- Matrice des compétences

def matrice(service=None, usine=None):
    """Matrice des compétences des collaborateurs d'un service ou d'un site : en colonne, les compétences de la famille du
    service et celles que détient au moins l'un d'eux ; dans chaque case, le niveau actuel."""
    contrats = Contrat.objects.filter(statut='ACTIF').select_related('salarie', 'poste')
    if service:
        contrats = contrats.filter(poste__service=service)
    if usine is not None:
        contrats = contrats.filter(usine=usine)
    salaries = sorted({c.salarie for c in contrats}, key=lambda t: t.nom)
    niveaux = niveaux_actuels(salaries)
    detenues = {competence for _, competence in niveaux}
    competences = list(Competence.objects.filter(Q(famille=service) | Q(pk__in=detenues), actif=True).order_by('famille', 'code'))
    return {'competences': competences,
            'lignes': [{'salarie': t, 'niveaux': [niveaux.get((t.pk, x.pk)) for x in competences]} for t in salaries]}


def taches(user):
    """Ce que la formation et les entretiens attendent de l'utilisateur : [(libellé, nombre, adresse)]."""
    from django.urls import reverse
    entretiens = reverse('liste', args=['entretiens'])
    liste = [('Entretiens de carrière arrivés à échéance', len(entretiens_echus(user)), f'{entretiens}?statut=A_REALISER')]
    moi = fiche(user)
    if moi is not None:
        liste.append(('Mon entretien de carrière : auto-évaluation à remplir',
                      EntretienCarriere.objects.filter(salarie=moi, statut='A_REALISER', auto_evaluation='').count(), entretiens))
    if gestionnaire(user):
        liste.append(('Sessions de formation achevées à valider',
                      SessionFormation.objects.filter(statut='PLANIFIEE', date_fin__lt=s.aujourd_hui()).count(),
                      reverse('liste', args=['sessions-formation']) + '?statut=PLANIFIEE'))
    return liste
