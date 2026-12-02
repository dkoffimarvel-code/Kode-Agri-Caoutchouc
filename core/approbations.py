"""Demandes soumises à un circuit d'approbation (avenants de commande, annulations d'immobilisations…).

Chaque type de demande a son circuit, paramétré dans Paramétrage → Circuits d'approbation : une suite d'étapes, chacune
attendant la décision d'un rôle (la Direction seule par défaut). Le circuit est figé à la soumission. La demande ne
s'exécute qu'à la dernière approbation, dans la même transaction : si l'exécution échoue, l'approbation est annulée et la
demande reste à son étape. Ni son demandeur ni l'auteur de sa soumission ne décident d'une demande ; une même personne
n'approuve qu'une étape d'une demande ; l'administration peut se substituer à tout rôle. Chaque passage d'un état à
l'autre réserve d'abord la demande dans l'état où elle a été lue : une décision prise sur une page périmée est refusée.
Tant que rien n'est approuvé, une demande s'abandonne : elle reste consultable mais ne bloque plus rien.
"""
from django.apps import apps
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import Approbation, CircuitApprobation, EtapeCircuit, ErreurMetier, journaliser

# Demandes concrètes : (modèle « app.Modele », slug de leur écran). Chaque module y inscrit les siennes.
MODELES_DEMANDES = []


def roles_du_circuit(code):
    roles = list(EtapeCircuit.objects.filter(circuit__code=code).order_by('rang').values_list('role__name', flat=True))
    if not roles:
        libelle = dict(CircuitApprobation.TYPES).get(code, code)
        raise ErreurMetier(f'Le circuit d\'approbation « {libelle} » n\'a aucune étape : complétez-le dans le paramétrage.')
    return roles


def _decisions_du_tour(demande):
    """Les décisions prises depuis la dernière soumission."""
    qs = demande.decisions()
    return qs.filter(date__gte=demande.date_soumission) if demande.date_soumission else qs.none()


def _acteur(user):
    return user if getattr(user, 'pk', None) else None


def _reserver(demande):
    if not demande.verrouiller():
        raise ErreurMetier('Cette demande vient d\'être traitée par quelqu\'un d\'autre : rechargez la page.')


def _approuvee_dans_le_tour(demande):
    return _decisions_du_tour(demande).filter(decision='APPROUVEE').exists()


@transaction.atomic
def soumettre(demande, user=None, data=None):
    if demande.statut == 'ABANDONNEE':
        raise ErreurMetier('Cette demande est abandonnée : préparez-en une nouvelle.')
    if demande.statut not in ('BROUILLON', 'REFUSEE'):
        raise ErreurMetier('Cette demande a déjà été soumise.')
    _reserver(demande)
    demande.controler()
    roles = roles_du_circuit(demande.type_circuit())
    if _acteur(user) and not demande.demandeur_id:
        demande.demandeur = user
    demande.soumis_par_id = user.pk if _acteur(user) else None
    demande.roles_circuit = '|'.join(roles)
    demande.statut, demande.etape, demande.motif_refus = 'SOUMISE', 1, ''
    demande.date_soumission = timezone.now()
    demande.save()
    journaliser(user, demande, 'Soumission', ' → '.join(roles))
    return f'Demande soumise : en attente de l\'approbation de {roles[0]}.'


@transaction.atomic
def reprendre(demande, user=None, data=None):
    if demande.statut != 'SOUMISE':
        raise ErreurMetier('Seule une demande soumise se reprend.')
    if not demande.peut_etre_reprise():
        raise ErreurMetier('Cette demande ne se reprend pas en brouillon : abandonnez-la si elle n\'a plus lieu d\'être.')
    _reserver(demande)
    if _approuvee_dans_le_tour(demande):
        raise ErreurMetier('Une étape est déjà approuvée : la demande ne se reprend plus, elle peut seulement être refusée.')
    demande.statut, demande.etape = 'BROUILLON', 0
    demande.save()
    journaliser(user, demande, 'Reprise en brouillon')
    return 'Demande remise en brouillon.'


@transaction.atomic
def abandonner(demande, user=None, data=None):
    """La demande n'a plus lieu d'être : elle reste consultable, mais ne se soumet plus et ne bloque plus rien."""
    if demande.statut not in ('BROUILLON', 'SOUMISE', 'REFUSEE'):
        raise ErreurMetier('Cette demande est close : elle ne s\'abandonne plus.')
    _reserver(demande)
    if demande.statut == 'SOUMISE' and _approuvee_dans_le_tour(demande):
        raise ErreurMetier('Une étape est déjà approuvée : la demande ne s\'abandonne plus, elle peut seulement être refusée.')
    demande.statut, demande.etape = 'ABANDONNEE', 0
    demande.date_decision = timezone.now()
    demande.save()
    journaliser(user, demande, 'Abandon')
    return 'Demande abandonnée.'


def peut_decider(demande, user):
    """Vrai si cet utilisateur peut approuver ou refuser l'étape en cours de la demande."""
    if demande.statut != 'SOUMISE' or not getattr(user, 'is_authenticated', False):
        return False
    if user.pk in (demande.demandeur_id, demande.soumis_par_id):
        return False
    if _decisions_du_tour(demande).filter(decision='APPROUVEE', utilisateur=user).exists():
        return False
    from .crud import a_role
    from .ecrans import ADMIN
    return a_role(user, [demande.role_attendu(), ADMIN])


@transaction.atomic
def approuver(demande, user=None, data=None):
    if demande.statut != 'SOUMISE':
        raise ErreurMetier('Seule une demande soumise peut être approuvée.')
    _reserver(demande)
    roles, role = demande.roles(), demande.role_attendu()
    Approbation.objects.create(objet_type=demande._meta.label_lower, objet_id=demande.pk, etape=demande.etape,
                               role=role or '', utilisateur=_acteur(user), decision='APPROUVEE',
                               commentaire=((data or {}).get('commentaire') or '').strip()[:300])
    if demande.etape < len(roles):
        demande.etape += 1
        demande.save()
        journaliser(user, demande, 'Approbation', f'Étape {demande.etape - 1} — {role}')
        return f'Étape approuvée : en attente de {roles[demande.etape - 1]}.'
    demande.controler()
    message = demande.executer(user)
    demande.statut, demande.date_decision = 'APPROUVEE', timezone.now()
    demande.save()
    journaliser(user, demande, 'Approbation et exécution', role or '')
    return f'Demande approuvée et exécutée. {message or ""}'.strip()


@transaction.atomic
def refuser(demande, user=None, data=None):
    if demande.statut != 'SOUMISE':
        raise ErreurMetier('Seule une demande soumise peut être refusée.')
    motif = ((data or {}).get('motif') or '').strip()
    if not motif:
        raise ErreurMetier('Indiquez le motif du refus.')
    _reserver(demande)
    Approbation.objects.create(objet_type=demande._meta.label_lower, objet_id=demande.pk, etape=demande.etape,
                               role=demande.role_attendu() or '', utilisateur=_acteur(user), decision='REFUSEE',
                               commentaire=motif[:300])
    demande.statut, demande.etape, demande.motif_refus = 'REFUSEE', 0, motif
    demande.date_decision = timezone.now()
    demande.save()
    journaliser(user, demande, 'Refus', motif)
    return 'Demande refusée.'


def etat_circuit(demande):
    """Les étapes de la demande pour sa fiche : rôle, état, décideur, date et commentaire."""
    if demande.statut == 'BROUILLON' or not demande.roles():
        try:
            roles = roles_du_circuit(demande.type_circuit())
        except ErreurMetier:
            roles = []
        return [{'rang': i, 'role': r, 'etat': 'A_VENIR'} for i, r in enumerate(roles, 1)]
    prises = {a.etape: a for a in _decisions_du_tour(demande)}
    etapes = []
    for i, r in enumerate(demande.roles(), 1):
        a = prises.get(i)
        if a is not None:
            etat = a.decision
        elif demande.statut == 'SOUMISE' and i == demande.etape:
            etat = 'EN_ATTENTE'
        else:
            etat = 'A_VENIR'
        etapes.append({'rang': i, 'role': r, 'etat': etat, 'par': a and a.utilisateur, 'date': a and a.date,
                       'commentaire': a and a.commentaire})
    return etapes


# ---------------------------------------------------------------- Accueil et écrans

def roles_approbateurs(modele=None):
    """Les rôles qui décident des demandes (de ce modèle, ou de toutes) : ceux des étapes de leurs circuits, et ceux que
    des demandes en attente ont figés à leur soumission — un rôle retiré des circuits garde les demandes qui l'attendent."""
    etapes = EtapeCircuit.objects.all()
    if modele is not None:
        etapes = etapes.filter(circuit__code__in=modele.CIRCUITS)
    roles = set(etapes.values_list('role__name', flat=True))
    for m in [modele] if modele is not None else [apps.get_model(label) for label, _ in MODELES_DEMANDES]:
        for chaine in m.objects.filter(statut='SOUMISE').values_list('roles_circuit', flat=True):
            roles.update(r for r in chaine.split('|') if r)
    return roles


def taches(user):
    """« Demandes à approuver », pour les rôles qu'attend une demande (et l'administration)."""
    from .crud import a_role
    from .ecrans import ADMIN
    if not MODELES_DEMANDES:
        return []
    if not a_role(user, list(roles_approbateurs() | {ADMIN})):
        return []
    n, url = 0, None
    for label, slug in MODELES_DEMANDES:
        a_decider = [d for d in apps.get_model(label).objects.filter(statut='SOUMISE') if peut_decider(d, user)]
        if a_decider and url is None:
            url = reverse('liste', args=[slug]) + '?statut=SOUMISE'
        n += len(a_decider)
    return [('Demandes à approuver', n, url or reverse('liste', args=[MODELES_DEMANDES[0][1]]) + '?statut=SOUMISE')]


def actions_circuit(roles_demandeurs):
    """Les actions d'une fiche de demande : soumettre, reprendre et abandonner (demandeurs), approuver et refuser
    (circuit)."""
    from .crud import Action
    from .ecrans import ROLES
    motif = [('motif', 'Motif du refus', 'text', True)]
    return [
        Action('soumettre', 'Soumettre à approbation', soumettre, lambda d: d.statut in ('BROUILLON', 'REFUSEE'),
               style='primaire', roles=roles_demandeurs),
        Action('reprendre', 'Reprendre en brouillon', reprendre, lambda d: d.statut == 'SOUMISE' and d.peut_etre_reprise(),
               roles=roles_demandeurs),
        Action('abandonner', 'Abandonner la demande', abandonner,
               lambda d: d.statut in ('BROUILLON', 'REFUSEE') or (d.statut == 'SOUMISE' and not _approuvee_dans_le_tour(d)),
               roles=roles_demandeurs, confirmer='Abandonner cette demande ? Elle restera consultable mais ne se soumettra plus.'),
        # Le droit de décider vient du circuit (autorise_circuit), pas du rôle de l'écran : tout rôle peut être approbateur.
        Action('approuver', 'Approuver', approuver, lambda d: d.statut == 'SOUMISE', style='primaire', roles=ROLES,
               confirmer='Approuver cette demande ? À la dernière étape, elle sera exécutée aussitôt.'),
        Action('refuser', 'Refuser', refuser, lambda d: d.statut == 'SOUMISE', style='danger', roles=ROLES, champs=motif),
    ]


def autorise_circuit(action, obj, user):
    return peut_decider(obj, user) if action.code in ('approuver', 'refuser') else True
