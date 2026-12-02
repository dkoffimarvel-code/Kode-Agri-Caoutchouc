"""Missions (§ 7.4) : ordre de mission, barème des indemnités, avance, décompte et régularisation (RG-7.5)."""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from core.crud import a_role, initiale
from core.ecrans import ADMIN, COMPTA, DG
from core.hierarchie import approuve_pour, fiche, gestionnaire, perimetre
from core.models import (ZERO, CompteTresorerie, ErreurMetier, code_devise_societe, compte_regle, date_saisie, ecrire,
                         journal_regle, journaliser, lettrer, lettrer_solde, montant_affiche, mouvement_tresorerie)
from core.models import comptabiliser as ecrire_selon_regle
from . import services as s
from .models import (BaremeMission, DemandeAbsence, ElementPaie, FeuillePointage, OrdreMission, PeriodePaie, RubriquePaie,
                     contrat_au, missions_sur)

COMPTABLES = [COMPTA, ADMIN]


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)




def _sienne(mission, user):
    return user is not None and mission.missionnaire.utilisateur_id == user.pk


def _jour(data):
    """Date comptable saisie ; à défaut, aujourd'hui."""
    return date_saisie(data) if (data or {}).get('date') else s.aujourd_hui()


def _tresorerie(data, usage):
    code = code_devise_societe()
    tresorerie = CompteTresorerie.objects.filter(pk=(data or {}).get('compte_tresorerie') or 0, actif=True, devise=code).first()
    _exiger(tresorerie is not None, f'Choisissez le compte de caisse ou de banque en {code} {usage}.')
    return tresorerie


# ---------------------------------------------------------------- Barème et ordre de mission (§ 7.4.1, 7.4.2)

def bareme_pour(salarie, destination, jours, jour):
    """(per diem, hébergement par nuit) du barème : la ligne de la catégorie du collaborateur, sinon la ligne commune ;
    dans chaque cas, celle de la durée la plus longue atteinte."""
    contrat = contrat_au(salarie, jour)
    lignes = BaremeMission.objects.filter(destination=destination, duree_min__lte=jours).order_by('-duree_min')
    ligne = (lignes.filter(categorie=contrat.poste.categorie).first() if contrat is not None else None) \
        or lignes.filter(categorie__isnull=True).first()
    return (ligne.per_diem, ligne.hebergement) if ligne is not None else (ZERO, ZERO)


def _feuilles(mission):
    """Feuilles de pointage du missionnaire sur les mois de la mission."""
    return FeuillePointage.objects.filter(salarie=mission.missionnaire, mois__gte=mission.date_debut.replace(day=1),
                                          mois__lte=mission.date_fin)


def _exiger_feuilles_ouvertes(mission):
    """Comme une absence, une mission approuvée ou annulée après coup changerait un mois déjà transmis à la paie."""
    validee = _feuilles(mission).filter(statut='VALIDE').first()
    _exiger(validee is None, validee and f'La feuille de pointage de {validee.mois:%m/%Y} est validée et transmise à la paie : '
                                         'faites-la rouvrir d\'abord.')


def _reconsolider(mission):
    """Les feuilles de pointage ouvertes de la période relisent la mission : elle suspend l'obligation de pointer (§ 7.2.6).
    Une feuille validée ne bouge plus : seule une mission qui n'y pèse pas encore (demandée) peut alors se retirer."""
    for feuille in _feuilles(mission).exclude(statut='VALIDE'):
        s.consolider(feuille)


@transaction.atomic
def soumettre(mission, user=None, data=None):
    """Le collaborateur demande sa mission ; les indemnités prévues sont calculées au barème du jour."""
    _exiger(mission.statut == 'BROUILLON', 'Cet ordre de mission a déjà été soumis.')
    _exiger(user is None or _sienne(mission, user) or gestionnaire(user),
            'Chacun demande ses propres missions ; le service RH saisit pour un salarié sans compte.')
    s._valider(mission)
    salarie = mission.missionnaire
    _exiger(contrat_au(salarie, mission.date_debut) is not None,
            f'{salarie.nom} n\'a pas de contrat en vigueur le {mission.date_debut:%d/%m/%Y}.')
    autre = missions_sur(salarie, mission.date_debut, mission.date_fin).first()      # elle-même, en brouillon, n'y figure pas
    _exiger(autre is None, autre and f'{salarie.nom} est déjà en mission du {autre.date_debut:%d/%m/%Y} au '
                                     f'{autre.date_retour or autre.date_fin:%d/%m/%Y} (ordre {autre.numero}).')
    absence = DemandeAbsence.objects.filter(salarie=salarie, statut__in=s.OUVERTES, date_debut__lte=mission.date_fin,
                                            date_fin__gte=mission.date_debut).select_related('type_absence').first()
    _exiger(absence is None, absence and f'{salarie.nom} a une absence posée du {absence.date_debut:%d/%m/%Y} au '
                                         f'{absence.date_fin:%d/%m/%Y} ({absence.type_absence}, demande {absence.numero}).')
    mission.per_diem, mission.hebergement = bareme_pour(salarie, mission.zone_destination, mission.jours(mission.date_fin),
                                                        mission.date_debut)
    prevues = mission.indemnites_prevues()
    _exiger(mission.avance_demandee <= prevues,
            f'L\'avance demandée ({montant_affiche(mission.avance_demandee)}) dépasse les indemnités prévues ({montant_affiche(prevues)}).')
    mission.statut, mission.saisie_par = 'SOUMIS', s._auteur(user)
    mission.save()
    journaliser(user, mission, 'Demande', f'{montant_affiche(prevues)} d\'indemnités prévues')
    return f'Ordre de mission {mission.numero} soumis : {montant_affiche(prevues)} d\'indemnités prévues.'


def _exiger_approbateur(mission, user):
    _exiger(mission.statut == 'SOUMIS', 'Cet ordre de mission n\'attend pas d\'approbation.')
    _exiger(user is None or approuve_pour(mission.missionnaire, user),
            f'L\'approbation revient au responsable hiérarchique de {mission.missionnaire.nom}.')


@transaction.atomic
def approuver(mission, user=None, data=None):
    """Validation hiérarchique : la dépense et l'avance sont engagées."""
    _exiger_approbateur(mission, user)
    _exiger_feuilles_ouvertes(mission)
    mission.statut, mission.approbateur = 'APPROUVE', s._auteur(user)
    mission.save()
    _reconsolider(mission)
    journaliser(user, mission, 'Approbation')
    return f'Ordre de mission {mission.numero} approuvé.'


def refuser(mission, user=None, data=None):
    _exiger_approbateur(mission, user)
    motif = ((data or {}).get('motif') or '').strip()
    _exiger(motif, 'Indiquez le motif du refus.')
    mission.statut, mission.motif_refus = 'REFUSE', motif[:200]
    mission.save()
    journaliser(user, mission, 'Refus', motif)
    return f'Ordre de mission {mission.numero} refusé.'


@transaction.atomic
def annuler(mission, user=None, data=None):
    """La mission n'aura pas lieu. Si son avance est déjà versée, la comptabilité l'annule en encaissant le
    remboursement de l'avance (RG-7.5). Ses notes de frais retournent au circuit ordinaire de remboursement."""
    _exiger(mission.statut in ('SOUMIS', 'APPROUVE'), 'Cet ordre de mission ne peut plus être annulé.')
    if mission.statut == 'APPROUVE':                  # ses jours sont déjà au planning
        _exiger_feuilles_ouvertes(mission)
    salarie, detail = mission.missionnaire, ''
    if mission.avance_versee:
        _exiger(user is None or a_role(user, COMPTABLES), 'L\'avance de cette mission est versée : son annulation, avec le '
                                                          'remboursement de l\'avance, revient à la comptabilité.')
        tresorerie, jour = _tresorerie(data, 'qui encaisse le remboursement de l\'avance'), _jour(data)
        libelle = f'Remboursement de l\'avance de la mission annulée {mission.numero} — {salarie.nom}'
        ecrire_selon_regle('REGUL_MISSION', jour, libelle, mission.avance_versee, salarie, mission.numero,
                           compte_debit=tresorerie.compte)
        mouvement_tresorerie(tresorerie, jour, libelle, mission.numero, mission.avance_versee, nature='FOURNISSEURS')
        mission.regularise = mission.avance_versee
        lettrer_solde(salarie, compte_regle('REGUL_MISSION', 'credit'))
        detail = f'{montant_affiche(mission.avance_versee)} d\'avance remboursés par {tresorerie.code}'
    else:
        _exiger(user is None or _sienne(mission, user) or gestionnaire(user),
                'Seuls le missionnaire et le service RH annulent un ordre de mission.')
    mission.statut = 'ANNULE'
    mission.save()
    mission.notes_frais.update(mission=None)
    _reconsolider(mission)
    journaliser(user, mission, 'Annulation', detail)
    return f'Ordre de mission {mission.numero} annulé.' + (f' {initiale(detail)}.' if detail else '')


# ---------------------------------------------------------------- Avance, décompte, régularisation (§ 7.4.3, RG-7.5)

@transaction.atomic
def verser_avance(mission, user=None, data=None):
    """Décaisse l'avance : elle est portée au compte de tiers « avances sur missions » du missionnaire."""
    data = data or {}
    _exiger(mission.statut == 'APPROUVE', 'L\'avance se verse sur un ordre de mission approuvé, avant son décompte.')
    _exiger(user is None or a_role(user, COMPTABLES), 'Le versement d\'une avance revient à la comptabilité.')
    _exiger(mission.avance_versee == 0, 'L\'avance de cette mission est déjà versée.')
    _exiger(mission.avance_demandee > 0, 'Aucune avance n\'a été demandée pour cette mission.')
    montant = Decimal(str(data.get('montant') or mission.avance_demandee).replace(',', '.')).quantize(Decimal('0.01'))
    _exiger(0 < montant <= mission.avance_demandee,
            f'Le versement ne dépasse pas l\'avance demandée ({montant_affiche(mission.avance_demandee)}).')
    tresorerie, jour, salarie = _tresorerie(data, 'qui verse l\'avance'), _jour(data), mission.missionnaire
    libelle = f'Avance de mission {mission.numero} — {salarie.nom}'
    ecrire_selon_regle('AVANCE_MISSION', jour, libelle, montant, salarie, mission.numero, compte_credit=tresorerie.compte)
    mouvement_tresorerie(tresorerie, jour, libelle, mission.numero, -montant, nature='FOURNISSEURS')
    mission.avance_versee = montant
    mission.save()
    journaliser(user, mission, 'Avance versée', f'{montant_affiche(montant)} par {tresorerie.code}')
    return f'Avance de {montant_affiche(montant)} versée à {salarie.nom}.'


def _cloturer(mission, user):
    """RG-7.5 : une mission ne se clôture qu'une fois son avance soldée — au décompte, à sa régularisation, ou avec la
    paie qui la porte."""
    mission.statut = 'CLOTURE'
    mission.save()
    lettrer_solde(mission.missionnaire, compte_regle('DECOMPTE_MISSION', 'credit'))
    journaliser(user, mission, 'Clôture')


@transaction.atomic
def decompter(mission, user=None, data=None):
    """Au retour : les indemnités dues (per diem × jours, hébergement × nuits, transport) sont constatées en charge sur
    l'activité de la mission, et les notes de frais rattachées s'imputent sur l'avance. Reste à régulariser l'écart."""
    from compta.services import compte_porteur
    data = data or {}
    _exiger(mission.statut == 'APPROUVE', 'Le décompte s\'établit au retour d\'une mission approuvée.')
    _exiger(user is None or a_role(user, COMPTABLES), 'Le décompte d\'une mission revient à la comptabilité.')
    try:
        retour = date.fromisoformat(data['date_retour']) if data.get('date_retour') else mission.date_fin
    except ValueError:
        raise ErreurMetier('Date de retour illisible.')
    _exiger(retour >= mission.date_debut, 'La date de retour ne peut pas précéder le départ.')
    _exiger(retour <= s.aujourd_hui(), 'Le décompte s\'établit au retour de mission, pas avant.')
    mission.notes_frais.filter(statut='REFUSEE').update(mission=None)     # reprises plus tard, elles suivront le circuit ordinaire
    notes = list(mission.notes_frais.prefetch_related('depenses'))
    en_cours = [n.numero for n in notes if n.statut != 'COMPTABILISEE']
    _exiger(not en_cours, f'Notes de frais rattachées à cette mission et pas encore comptabilisées : {", ".join(en_cours)}.')
    jour, salarie = _jour(data), mission.missionnaire
    mission.date_retour, mission.indemnites = retour, mission.indemnites_pour(retour)
    axes = {axe: valeur for axe, valeur in (('centre_cout', mission.centre_cout), ('zone', mission.zone),
                                           ('campagne', mission.campagne)) if valeur is not None}
    ecrire_selon_regle('DECOMPTE_MISSION', jour, f'Indemnités de la mission {mission.numero} — {salarie.nom}', mission.indemnites,
                       salarie, mission.numero, analytique_debit=axes or None)
    avances = compte_regle('DECOMPTE_MISSION', 'credit')
    for note in notes:                                # la dette née de la note se compense avec l'avance
        total = note.total()
        ecrire(journal_regle('DECOMPTE_MISSION'), jour, f'Note {note.numero} imputée sur l\'avance de la mission {mission.numero}',
               [(compte_porteur(note.numero, salarie, 'credit'), salarie, total, ZERO), (avances, salarie, ZERO, total)],
               note.numero, 'DECOMPTE_MISSION')
        lettrer(salarie, note.numero)
        note.statut = 'REMBOURSEE'
        note.save()
        mission.frais_imputes += total
    mission.statut = 'DECOMPTE'
    mission.save()
    journaliser(user, mission, 'Décompte',
                f'{montant_affiche(mission.cout())} justifiés pour {montant_affiche(mission.avance_versee)} d\'avance')
    solde = mission.solde()
    if solde == 0:
        _cloturer(mission, user)
        return f'Mission {mission.numero} décomptée : l\'avance est exactement justifiée, la mission est clôturée.'
    return (f'Mission {mission.numero} décomptée : ' +
            (f'trop-perçu de {montant_affiche(solde)} à récupérer.' if solde > 0 else f'complément de {montant_affiche(-solde)} à verser.'))


@transaction.atomic
def regulariser(mission, user=None, data=None):
    """RG-7.5 — le trop-perçu est remboursé ou retenu sur la paie ; le complément est versé, par la trésorerie ou avec
    la paie. Par la trésorerie, la mission est clôturée aussitôt ; par la paie, à la comptabilisation de celle-ci."""
    data = data or {}
    _exiger(mission.statut == 'DECOMPTE', 'Seule une mission décomptée et non soldée se régularise.')
    _exiger(user is None or a_role(user, COMPTABLES), 'La régularisation d\'une avance revient à la comptabilité.')
    _exiger(mission.element_id is None, 'La régularisation de cette mission est déjà inscrite en paie : elle sera soldée '
                                        'quand cette paie sera comptabilisée.')
    solde, salarie = mission.solde(), mission.missionnaire
    libelle = f'Régularisation de la mission {mission.numero} — {salarie.nom}'
    if data.get('mode') == 'TRESORERIE':
        tresorerie, jour = _tresorerie(data, 'qui encaisse le trop-perçu' if solde > 0 else 'qui verse le complément'), _jour(data)
        ecrire_selon_regle('REGUL_MISSION', jour, libelle, solde, salarie, mission.numero, compte_debit=tresorerie.compte)
        mouvement_tresorerie(tresorerie, jour, libelle, mission.numero, solde, nature='FOURNISSEURS')
        mission.regularise += solde
        _cloturer(mission, user)
        return f'Mission {mission.numero} régularisée et clôturée.'
    _exiger(data.get('mode') == 'PAIE', 'Choisissez le mode de régularisation : par la trésorerie ou par la paie.')
    try:
        mois = date.fromisoformat(f'{data.get("mois") or ""}-01')
    except ValueError:
        raise ErreurMetier('Indiquez le mois de paie de la régularisation.')
    periode = PeriodePaie.objects.filter(mois=mois).first()
    _exiger(periode is None or periode.statut == 'OUVERTE',
            f'La paie de {mois:%m/%Y} est déjà soumise ou validée : choisissez un mois suivant.')
    avances = compte_regle('REGUL_MISSION', 'credit')
    rubriques = RubriquePaie.objects.filter(par_salarie=True, actif=True)
    rubrique = rubriques.filter(nature='RETENUE', compte_tiers=avances).first() if solde > 0 else \
        rubriques.filter(nature='GAIN', compte_charge=avances).first()
    _exiger(rubrique is not None, f'Aucune rubrique de paie ne mouvemente le compte {avances} au nom du salarié : '
                                  'régularisez par la trésorerie, ou créez la rubrique.')
    from . import paie
    paie.exiger_reprise(salarie, mois, rubrique)
    mission.element = ElementPaie.objects.create(salarie=salarie, rubrique=rubrique, montant=abs(solde), mois_debut=mois,
                                                 mois_fin=mois, libelle=f'Mission {mission.numero}')
    mission.save()
    journaliser(user, mission, 'Régularisation inscrite en paie', f'{rubrique.code} — {mois:%m/%Y}')
    return f'{montant_affiche(abs(solde))} inscrits sur la paie de {mois:%m/%Y} ({rubrique.libelle}).'


def solder_par_la_paie(periode, user=None):
    """À la comptabilisation d'une paie : les missions dont la régularisation est inscrite sur cette paie — elles sont
    décomptées, et leur élément de paie ne vaut que ce mois-là — sont soldées et clôturées, si le bulletin du
    missionnaire l'a bien reprise."""
    from .models import LigneBulletin
    for mission in OrdreMission.objects.filter(element__mois_debut=periode.mois).select_related('element'):
        reprise = LigneBulletin.objects.filter(bulletin__periode=periode, bulletin__salarie=mission.missionnaire,
                                               rubrique=mission.element.rubrique_id)
        if reprise.exists():                          # la rubrique figurait bien dans la structure du salarié
            mission.regularise += mission.solde()
            _cloturer(mission, user)


# ---------------------------------------------------------------- Périmètre et états (§ 7.4.5)

def missions_visibles(user):
    """Ses propres missions et celles des salariés qu'il encadre ; toutes pour le service RH, la comptabilité et la
    direction. Un brouillon ne regarde que son auteur et le service RH, qui saisit pour les salariés sans compte."""
    missions = OrdreMission.objects.all()
    if gestionnaire(user):
        return missions
    moi = fiche(user)
    siennes, demandees = Q(missionnaire_id=moi.pk if moi else 0), ~Q(statut='BROUILLON')
    if a_role(user, COMPTABLES + [DG]):
        return missions.filter(demandees | siennes)
    return missions.filter(Q(missionnaire__in=perimetre(user)) & demandees | siennes)


def voit_les_avances(user):
    """Le suivi des avances : service RH, comptabilité et direction."""
    return gestionnaire(user) or a_role(user, COMPTABLES + [DG])


def suivi_des_avances():
    """Avances versées et pas encore régularisées : à justifier tant que la mission court, puis l'écart du décompte."""
    missions = OrdreMission.objects.filter(Q(statut='APPROUVE', avance_versee__gt=0) | Q(statut='DECOMPTE')) \
        .select_related('missionnaire', 'element__rubrique')
    return [{'mission': mission, 'a_justifier': mission.avance_versee if mission.statut == 'APPROUVE' else ZERO,
             'solde': mission.solde()} for mission in missions]


def cout_des_missions(debut, fin):
    """Coût des missions décomptées sur la période (indemnités et frais réels), par collaborateur, activité et zone."""
    lignes = {}
    for mission in OrdreMission.objects.filter(statut__in=('DECOMPTE', 'CLOTURE'), date_debut__range=(debut, fin)) \
            .select_related('missionnaire', 'centre_cout', 'zone').order_by('missionnaire__nom', 'date_debut'):
        activite = mission.centre_cout.activite if mission.centre_cout is not None else ''
        cle = (mission.missionnaire_id, activite, mission.zone_id)
        ligne = lignes.setdefault(cle, {'missionnaire': mission.missionnaire, 'activite': activite, 'zone': mission.zone,
                                        'missions': 0, 'jours': 0, 'cout': ZERO})
        ligne['missions'] += 1
        ligne['jours'] += mission.jours()
        ligne['cout'] += mission.cout()
    return {'lignes': list(lignes.values()), 'total': sum((l['cout'] for l in lignes.values()), ZERO)}


def taches(user):
    """Ce que les missions attendent de l'utilisateur : [(libellé, nombre, adresse)]."""
    from django.urls import reverse
    adresse = reverse('liste', args=['missions'])
    soumises = OrdreMission.objects.filter(statut='SOUMIS').select_related('missionnaire__responsable')
    liste = [('Ordres de mission à approuver', sum(approuve_pour(mission.missionnaire, user) for mission in soumises),
              f'{adresse}?statut=SOUMIS')]
    if a_role(user, COMPTABLES):
        approuvees = OrdreMission.objects.filter(statut='APPROUVE')
        liste += [('Avances de mission à verser', approuvees.filter(avance_demandee__gt=0, avance_versee=0).count(),
                   f'{adresse}?statut=APPROUVE'),
                  ('Missions terminées à décompter', approuvees.filter(date_fin__lt=s.aujourd_hui()).count(),
                   f'{adresse}?statut=APPROUVE'),
                  ('Avances de mission à régulariser', OrdreMission.objects.filter(statut='DECOMPTE', element__isnull=True).count(),
                   f'{adresse}?statut=DECOMPTE')]
    return liste
