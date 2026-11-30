"""Pages du module 7 : espace personnel, suivi des temps, soldes de congés, calendrier de présence, registre, borne,
états de la paie et des missions, bulletin imprimable."""
import json
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.crud import a_role
from core.ecrans import ADMIN, BORNE, DG
from core.hierarchie import fiche, gestionnaire, perimetre
from core.models import Usine
from . import carriere
from . import missions as ms
from . import paie
from . import recrutement as rc
from . import services as s
from .models import (MOIS, ActionFormation, CompetenceSalarie, Contrat, DemandeAbsence, EntretienCarriere, FeuillePointage, OrdreMission,
                     Participant, PeriodePaie, Pointage, SessionFormation, TypeAbsence, ajouter_mois)


def _mois(request, defaut=None):
    """Mois choisi (AAAA-MM) ; à défaut le mois en cours."""
    try:
        return date.fromisoformat((request.POST.get('mois') or request.GET.get('mois') or '') + '-01')
    except ValueError:
        return defaut or s.aujourd_hui().replace(day=1)


def _libelle(mois):
    return f'{MOIS[mois.month - 1]} {mois.year}'


def _site(request):
    identifiant = request.GET.get('site') or ''
    return Usine.objects.filter(pk=identifiant).first() if identifiant.isdigit() else None


def _encadrement_requis(user):
    if not s.encadre(user):
        raise PermissionDenied('Cet état est réservé aux responsables d\'équipe et au service RH.')


def _rh_requis(user):
    if not gestionnaire(user):
        raise PermissionDenied('Cette opération revient au service RH.')


def _erreurs(request, e):
    for message in e.messages:
        messages.error(request, message)


# ---------------------------------------------------------------- Espace personnel

@login_required
def mon_espace(request):
    """Espace personnel du collaborateur : pointer, suivre ses soldes de congés, déposer et suivre ses demandes."""
    moi = fiche(request.user)
    if moi is None:
        return render(request, 'rh/mon_espace.html', {'moi': None})
    maintenant = timezone.now()
    if request.method == 'POST':
        try:
            pointage = s.pointer(moi, maintenant, s.sens_suivant(moi, maintenant), user=request.user)
        except ValidationError as e:
            _erreurs(request, e)
        else:
            texte = f'{pointage.get_sens_display()} enregistrée à {timezone.localtime(pointage.horodatage):%H:%M}'
            if pointage.anomalie:
                messages.error(request, f'{texte}, mais en anomalie : {pointage.anomalie.lower()}. Votre responsable l\'arbitrera.')
            else:
                messages.success(request, f'{texte}.')
        return redirect('rh-mon-espace')
    minuit = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    return render(request, 'rh/mon_espace.html', {
        'moi': moi, **s.situation(moi),
        'pointages': Pointage.objects.filter(salarie=moi, horodatage__gte=minuit).order_by('horodatage'),
        'prochain': dict(Pointage.SENS)[s.sens_suivant(moi, maintenant)],
        'demandes': DemandeAbsence.objects.filter(salarie=moi).select_related('type_absence')[:8],
        'feuilles': FeuillePointage.objects.filter(salarie=moi)[:3],
        'bulletins': paie.bulletins_visibles(request.user).filter(salarie=moi, statut='VALIDE').select_related('periode')[:6],
        'missions': OrdreMission.objects.filter(missionnaire=moi)[:5],
        'entretiens': moi.entretiens.exclude(statut='ANNULE').order_by('-echeance')[:4],
        'formations': moi.formations_suivies.exclude(session__statut='ANNULEE').select_related('session__action')
        .order_by('-session__date_debut')[:6],
        'competences': sorted(((h.competence, h.niveau) for h in _derniers_niveaux(moi)), key=lambda x: (x[0].famille, x[0].code))})


def _derniers_niveaux(salarie):
    """Le niveau le plus récent de chaque compétence du salarié."""
    vus = {}
    for h in CompetenceSalarie.objects.filter(salarie=salarie).select_related('competence', 'niveau').order_by('date', 'id'):
        vus[h.competence_id] = h
    return vus.values()


# ---------------------------------------------------------------- États (§ 7.2.7)

@login_required
def temps(request):
    """Feuilles de pointage du mois par employé et par site, avec écarts et anomalies en attente de régularisation."""
    _encadrement_requis(request.user)
    mois, site = _mois(request), _site(request)
    if request.method == 'POST':
        _rh_requis(request.user)
        if request.POST.get('operation') == 'preparer':
            messages.success(request, f'{s.preparer_feuilles(mois)} feuille(s) ouverte(s) pour {_libelle(mois)}.')
        else:
            ouvertes = FeuillePointage.objects.filter(mois=mois).exclude(statut='VALIDE')
            for feuille in ouvertes:
                s.consolider(feuille)
            messages.success(request, f'{len(ouvertes)} feuille(s) recalculée(s).')
        return redirect(f'{reverse("rh-temps")}?mois={mois:%Y-%m}')
    suivis = s.suivis(request.user)
    debut, fin = s.bornes_du_mois(mois)
    return render(request, 'rh/temps.html', {
        'mois': mois, 'libelle': _libelle(mois), 'site': site, 'sites': Usine.objects.all(), 'rh': gestionnaire(request.user),
        **s.suivi_des_temps(suivis, mois, site),
        'a_arbitrer': Pointage.objects.filter(statut__in=('ANOMALIE', 'RECU'), horodatage__gte=debut, horodatage__lt=fin)
        .filter(salarie__in=suivis).select_related('salarie') if not site else []})


@login_required
def soldes(request):
    """Soldes de congés par employé et par type : jours acquis, pris et restants."""
    _encadrement_requis(request.user)
    ce_mois = s.aujourd_hui().replace(day=1)
    mois = _mois(request, (ce_mois - timedelta(days=1)).replace(day=1))
    if request.method == 'POST':
        _rh_requis(request.user)
        try:
            credites = s.acquerir_conges(mois, request.user)
        except ValidationError as e:
            _erreurs(request, e)
        else:
            messages.success(request, f'Acquisition de {_libelle(mois)} : {credites} compte(s) de congés crédité(s).'
                             if credites else f'{_libelle(mois).capitalize()} était déjà crédité pour tous les salariés.')
        return redirect('rh-soldes')
    types, lignes = s.soldes(s.suivis(request.user).filter(actif=True).order_by('nom'))
    return render(request, 'rh/soldes.html', {'types': types, 'lignes': lignes, 'mois': mois, 'libelle': _libelle(mois),
                                              'rh': gestionnaire(request.user)})


@login_required
def calendrier(request):
    """Calendrier de présence de l'équipe ou du service, pour anticiper les chevauchements."""
    _encadrement_requis(request.user)
    mois, site, service = _mois(request), _site(request), request.GET.get('service', '')
    etat = s.calendrier(s.equipe_du_mois(request.user, mois, site, service), mois)
    return render(request, 'rh/calendrier.html', {
        'mois': mois, 'libelle': _libelle(mois), 'site': site, 'service': service, 'sites': Usine.objects.all(),
        'services': s.services_du_personnel(), 'precedent': (mois - timedelta(days=1)).replace(day=1),
        'suivant': s.fin_du_mois(mois) + timedelta(days=1), **etat})


@login_required
def registre(request):
    """Registre des absences approuvées : motif, durée, maintien du salaire et justificatif."""
    _rh_requis(request.user)
    ce_jour = s.aujourd_hui()

    def borne(nom, defaut):
        try:
            return date.fromisoformat(request.GET.get(nom) or '')
        except ValueError:
            return defaut
    du, au = borne('du', ce_jour.replace(day=1)), borne('au', s.fin_du_mois(ce_jour))
    famille = request.GET.get('famille') if request.GET.get('famille') in dict(TypeAbsence.FAMILLES) else ''
    lignes = s.registre_absences(du, au, famille)
    return render(request, 'rh/registre.html', {'lignes': lignes, 'du': du, 'au': au, 'famille': famille,
                                                'familles': TypeAbsence.FAMILLES, 'total': sum(l['jours'] for l in lignes)})


# ---------------------------------------------------------------- Paie : bulletin imprimable et états (§ 7.3.5)

def _exiger(condition, message):
    if not condition:
        raise PermissionDenied(message)


def _plage(request, debut):
    """Période choisie (du … au …) ; à défaut, de la date donnée à aujourd'hui."""
    def borne(nom, defaut):
        try:
            return date.fromisoformat(request.GET.get(nom) or '')
        except ValueError:
            return defaut
    return borne('du', debut), borne('au', s.aujourd_hui())


def _periode(request):
    """Paie du mois choisi (AAAA-MM) ; à défaut, ou si ce mois n'a pas de paie, la plus récente."""
    periodes = PeriodePaie.objects.all()
    try:
        choisie = periodes.filter(mois=date.fromisoformat((request.GET.get('mois') or '') + '-01')).first()
    except ValueError:
        choisie = None
    return choisie or periodes.first(), periodes


@login_required
def bulletin(request, pk):
    """Écran 7.3 — bulletin de paie à imprimer et à remettre au salarié : les rubriques « affichées » seulement."""
    b = get_object_or_404(paie.bulletins_visibles(request.user).select_related(
        'periode', 'salarie', 'contrat__poste__categorie', 'contrat__usine'), pk=pk)
    lignes = list(b.lignes.filter(affichage=True))
    return render(request, 'rh/bulletin.html', {
        'b': b, 'salarie': b.salarie, 'contrat': b.contrat, 'lignes': lignes, 'resume': paie.resume_du_mois(b),
        'anciennete': s.duree_en_mois(int(Decimal(b.donnees.get('ANCIENNETE_MOIS', '0'))))})


@login_required
def journal_paie(request):
    """Journal des rubriques appliquées et de leurs bases de calcul : l'état de contrôle avant validation."""
    _exiger(paie.voit_la_paie(request.user), 'Le journal de paie est réservé au service RH, à la direction et à la comptabilité.')
    periode, periodes = _periode(request)
    etat = paie.journal(periode) if periode else {'rubriques': [], 'totaux': {}, 'bulletins': []}
    return render(request, 'rh/journal_paie.html', {'periode': periode, 'periodes': periodes, **etat})


@login_required
def declarations(request):
    """Déclarations sociales (CNPS) et fiscale (ITS) du mois, établies sur la paie validée."""
    _exiger(paie.voit_la_paie(request.user), 'Les déclarations sont réservées au service RH, à la direction et à la comptabilité.')
    periode, periodes = _periode(request)
    etat = paie.declarations(periode) if periode else {'cotisations': [], 'impot': []}
    return render(request, 'rh/declarations.html', {
        'periode': periode, 'periodes': periodes, **etat,
        'validee': periode is not None and periode.statut not in PeriodePaie.EN_PREPARATION,
        'cotisable': sum(l['cotisable'] for l in etat['impot']), 'salariale': sum(l['salariale'] for l in etat['impot']),
        'patronale': sum(l['patronale'] for l in etat['impot'])})


@login_required
def masse_salariale(request):
    """Masse salariale et charges de personnel par atelier, site et zone de collecte (alimente le coût complet)."""
    _exiger(paie.voit_les_couts(request.user), 'Cet état est réservé au service RH, à la direction, à la comptabilité et au '
                                               'contrôle de gestion.')
    du, au = _plage(request, ajouter_mois(s.aujourd_hui().replace(day=1), -11))
    etat = paie.masse_salariale(du, au)
    return render(request, 'rh/masse_salariale.html', {
        'du': du, 'au': au, **etat, 'bulletins': sum(l['bulletins'] for l in etat['lignes']),
        'brut': sum(l['brut'] for l in etat['lignes']), 'charges': sum(l['charges_patronales'] for l in etat['lignes'])})


# ---------------------------------------------------------------- Missions : états (§ 7.4.5)

@login_required
def avances_missions(request):
    """Avances sur missions versées et pas encore régularisées."""
    _exiger(ms.voit_les_avances(request.user), 'Le suivi des avances est réservé au service RH, à la direction et à la comptabilité.')
    avances = ms.suivi_des_avances()
    decomptees = [a['solde'] for a in avances if a['mission'].statut == 'DECOMPTE']
    return render(request, 'rh/avances_missions.html', {
        'avances': avances, 'a_justifier': sum(a['a_justifier'] for a in avances),
        'trop_percus': sum(max(solde, 0) for solde in decomptees), 'complements': sum(max(-solde, 0) for solde in decomptees)})


@login_required
def cout_missions(request):
    """Coût des missions décomptées par collaborateur, par activité et par zone."""
    _exiger(paie.voit_les_couts(request.user), 'Cet état est réservé au service RH, à la direction, à la comptabilité et au '
                                               'contrôle de gestion.')
    du, au = _plage(request, ajouter_mois(s.aujourd_hui().replace(day=1), -11))
    return render(request, 'rh/cout_missions.html', {'du': du, 'au': au, **ms.cout_des_missions(du, au)})


# ---------------------------------------------------------------- Recrutement, formation et carrière (§ 7.5.6, 7.6.5)

def _rh_ou_direction(user):
    return gestionnaire(user) or a_role(user, [DG, ADMIN])


def _annee(request):
    try:
        return int(request.GET.get('annee') or '')
    except ValueError:
        return s.aujourd_hui().year


@login_required
def recrutement(request):
    """Demandes de personnel par statut, pipeline par poste et par étape, délai moyen, registre des embauches et
    périodes d'essai en cours."""
    _exiger(_rh_ou_direction(request.user), 'Le tableau du recrutement est réservé au service RH et à la direction.')
    return render(request, 'rh/recrutement.html', {
        'par_statut': rc.demandes_par_statut(), 'pipeline': rc.pipeline(), 'delai': rc.delai_moyen(),
        'embauches': rc.registre_des_embauches(), 'essais': rc.essais_en_cours()})


@login_required
def plan_formation(request):
    """Plan de formation annuel, taux de réalisation, contributions et financements du FDFP."""
    _exiger(_rh_ou_direction(request.user), 'Le bilan du plan de formation est réservé au service RH et à la direction.')
    annee = _annee(request)
    annees = sorted(set(ActionFormation.objects.values_list('annee', flat=True)) | {annee}, reverse=True)
    return render(request, 'rh/plan_formation.html', {'annee': annee, 'annees': annees, 'plan': carriere.plan_de_formation(annee),
                                                      'fdfp': carriere.suivi_fdfp(annee)})


@login_required
def suivi_formations(request):
    """Présences et certificats de formation, par collaborateur."""
    _exiger(_rh_ou_direction(request.user), 'Le suivi des formations est réservé au service RH et à la direction.')
    annee = _annee(request)
    participations = Participant.objects.filter(session__date_debut__year=annee).exclude(session__statut='ANNULEE') \
        .select_related('salarie', 'session__action').order_by('salarie__nom', 'session__date_debut')
    return render(request, 'rh/suivi_formations.html', {'annee': annee, 'participations': participations})


@login_required
def competences(request):
    """Matrice des compétences par service ou par atelier (le site d'affectation) : l'équipe de chacun, tout le personnel
    pour le service RH."""
    _exiger(_rh_ou_direction(request.user) or s.encadre(request.user), 'La matrice des compétences est réservée à l\'encadrement.')
    service, site = request.GET.get('service', ''), request.GET.get('usine', '')
    usine = Usine.objects.filter(pk=site).first() if site.isdigit() else None
    etat = carriere.matrice(service or None, usine)
    if not _rh_ou_direction(request.user):
        equipe = perimetre(request.user)
        etat['lignes'] = [l for l in etat['lignes'] if l['salarie'].pk in equipe]
    services = sorted(set(Contrat.objects.filter(statut='ACTIF').exclude(poste__service='').values_list('poste__service', flat=True)))
    return render(request, 'rh/competences.html', {'service': service, 'services': services, 'usine': usine,
                                                   'usines': Usine.objects.all(), **etat})


@login_required
def registre_entretiens(request):
    """Registre des entretiens de carrière réalisés et de ceux arrivés à échéance (RG-7.9)."""
    _exiger(_rh_ou_direction(request.user) or s.encadre(request.user), 'Le registre des entretiens est réservé à l\'encadrement.')
    if request.method == 'POST':
        _rh_requis(request.user)
        messages.success(request, f'{carriere.generer_entretiens(request.user)} entretien(s) préparé(s).')
        return redirect('rh-entretiens')
    visibles = carriere.entretiens_visibles(request.user).select_related('salarie', 'responsable')
    return render(request, 'rh/entretiens.html', {
        'echus': carriere.entretiens_echus(request.user), 'rh': gestionnaire(request.user),
        'a_venir': visibles.filter(statut='A_REALISER', echeance__gte=s.aujourd_hui()),
        'realises': visibles.filter(statut='REALISE').order_by('-date_realisation')})


@login_required
def presences(request, pk):
    """Relevé des présences d'une session de formation, séance par séance."""
    _rh_requis(request.user)
    session = get_object_or_404(SessionFormation, pk=pk)
    if request.method == 'POST':
        cases = {(int(m[1]), int(m[2])): True for m in map(re.compile(r'p-(\d+)-(\d+)').fullmatch, request.POST) if m}
        try:
            messages.success(request, carriere.relever_presences(session, request.user, cases))
        except ValidationError as e:
            _erreurs(request, e)
        return redirect('detail', 'sessions-formation', session.pk)
    seances, participants = list(session.seances.all()), list(session.participants.select_related('salarie'))
    presents = set(session.seances.filter(presences__present=True).values_list('pk', 'presences__participant'))
    return render(request, 'rh/presences.html', {
        'session': session, 'seances': seances,
        'grille': [(p, [(seance, (seance.pk, p.pk) in presents) for seance in seances]) for p in participants]})


# ---------------------------------------------------------------- Borne de pointage (mode kiosque)

@login_required
def borne(request):
    """Borne de l'atelier ou du site de collecte : le salarié s'identifie par son matricule et son code PIN."""
    if not (gestionnaire(request.user) or a_role(request.user, [BORNE])):
        raise PermissionDenied('Cette page est celle des bornes de pointage.')
    if request.method == 'POST':
        try:
            pointage = s.pointer_a_la_borne(request.POST.get('identifiant'), request.POST.get('pin'))
        except ValidationError as e:
            _erreurs(request, e)
        else:
            texte = (f'{pointage.salarie.nom} — {pointage.get_sens_display().lower()} enregistrée à '
                     f'{timezone.localtime(pointage.horodatage):%H:%M}')
            if pointage.anomalie:
                messages.error(request, f'{texte}, à faire vérifier par votre responsable : {pointage.anomalie.lower()}.')
            else:
                messages.success(request, f'{texte}.')
        return redirect('rh-borne')
    return render(request, 'rh/borne.html', {'maintenant': timezone.localtime()})


# ---------------------------------------------------------------- Logiciel de pointage externe (§ 7.2.2)

@csrf_exempt
@require_POST
def api_pointages(request):
    """§ 7.2.2 — réception des événements d'un logiciel de pointage : un événement, une liste, ou {"evenements": [...]}.

    Le terminal s'authentifie par son jeton : en-tête « Authorization: Bearer <jeton> ».
    """
    autorisation = request.headers.get('Authorization', '')
    terminal = s.terminal_du_jeton(autorisation[7:].strip()) if autorisation.startswith('Bearer ') else None
    if terminal is None:
        return JsonResponse({'erreur': 'Jeton d\'authentification absent, inconnu ou désactivé.'}, status=401)
    try:
        corps = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'erreur': 'Corps de requête illisible : JSON attendu.'}, status=400)
    if isinstance(corps, dict):
        corps = corps['evenements'] if isinstance(corps.get('evenements'), list) else [corps]
    if not isinstance(corps, list):
        return JsonResponse({'erreur': 'Un événement ou une liste d\'événements est attendu.'}, status=400)
    return JsonResponse(s.recevoir_pointages(terminal, corps))
