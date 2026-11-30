"""Hiérarchie des salariés (§ 7.1) : elle alimente les circuits de validation — notes de frais, congés, pointages."""
from .crud import a_role
from .ecrans import ADMIN, DG
from .models import Tiers, acces_rh


def fiche(user):
    """Fiche salarié de l'utilisateur, s'il en a une (gardée en mémoire le temps de la requête)."""
    if not getattr(user, 'pk', None):
        return None
    if not hasattr(user, '_fiche_salarie'):
        user._fiche_salarie = Tiers.objects.filter(type='SALARIE', utilisateur=user).first()
    return user._fiche_salarie


def gestionnaire(user):
    """Service RH et administration : ils voient les données de tous les salariés et saisissent pour leur compte
    (réponse gardée en mémoire le temps de la requête)."""
    if not hasattr(user, '_gestionnaire'):
        user._gestionnaire = acces_rh(user) or a_role(user, [ADMIN])
    return user._gestionnaire


def hierarchie(collaborateur):
    """Responsables successifs du collaborateur, du plus proche au plus élevé."""
    vus, chaine, courant = {collaborateur.pk}, [], collaborateur.responsable
    while courant is not None and courant.pk not in vus:
        chaine.append(courant)
        vus.add(courant.pk)
        courant = courant.responsable
    return chaine


def approbateurs(collaborateur):
    """Comptes actifs des responsables hiérarchiques ; s'il n'y en a aucun, la direction approuve."""
    return [r.utilisateur for r in hierarchie(collaborateur) if r.utilisateur_id and r.utilisateur.is_active]


def approuve_pour(collaborateur, user):
    """L'utilisateur approuve-t-il les demandes de ce collaborateur ? Jamais les siennes ; la direction à défaut de
    responsable joignable."""
    if collaborateur.utilisateur_id == user.pk:
        return False
    responsables = approbateurs(collaborateur)
    return user.is_superuser or (user in responsables if responsables else a_role(user, [DG]))


def equipe(user):
    """Identifiants des collaborateurs placés sous l'utilisateur, à tous les niveaux."""
    moi = fiche(user)
    membres, a_explorer = set(), {moi.pk} if moi else set()
    while a_explorer:
        suivants = set(Tiers.objects.filter(responsable_id__in=a_explorer).values_list('pk', flat=True)) - membres
        membres |= suivants
        a_explorer = suivants
    return membres


def sans_approbateur():
    """Identifiants des salariés dont aucun responsable n'a de compte actif (même règle qu'`approbateurs`, pour tous les
    salariés en une seule lecture)."""
    fiches = {pk: (responsable, actif) for pk, responsable, actif in Tiers.objects.filter(type='SALARIE').values_list(
        'pk', 'responsable_id', 'utilisateur__is_active')}

    def approuvable(pk):
        vus, courant = {pk}, fiches[pk][0]
        while courant in fiches and courant not in vus:
            if fiches[courant][1]:
                return True
            vus.add(courant)
            courant = fiches[courant][0]
        return False
    return {pk for pk in fiches if not approuvable(pk)}


def perimetre(user):
    """Salariés dont l'utilisateur suit les demandes : son équipe et, pour la direction, ceux qui n'ont pas de
    responsable joignable."""
    membres = equipe(user)
    if a_role(user, [DG]):
        membres |= sans_approbateur()
    return membres
