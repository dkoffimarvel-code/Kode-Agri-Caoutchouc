"""Tâches et alertes de l'accueil, module par module.

Chaque module fournit une fonction `taches(user)` qui rend les tâches que l'utilisateur peut traiter, sous la forme
[(libellé, nombre, adresse)] : une tâche n'est proposée qu'aux rôles qui peuvent agir sur ce qu'elle signale (ceux de
l'action ou de l'écran qui la résout). L'accueil et les courriels de notification s'appuient sur ce même registre.
"""
from importlib import import_module

from django.urls import reverse

from .crud import a_role
from .ecrans import ADMIN, CDG, COMPTA, DG, LOG, MAG, PROD

# Dans l'ordre des modules du cahier des charges.
FOURNISSEURS = [
    'core.approbations',           # demandes à approuver (avenants de commande, annulations…)
    'planteurs.taches',            # 1 — planteurs et coopératives
    'achats.taches',               # 2 — achats et stock
    'immobilisations.taches',      # 3 — immobilisations
    'production.taches',           # 4 — production et qualité
    'ventes.taches',               # 5 — logistique et vente
    'frais.services',              # 6 — notes de frais
    'rh.services', 'rh.paie', 'rh.missions', 'rh.recrutement', 'rh.carriere',      # 7 — ressources humaines
    'compta.taches',               # 8 — comptabilité et finance
    'gestion.taches',              # 9 — contrôle de gestion
    'maintenance.indicateurs',     # 10 — maintenance
    'parc.indicateurs',            # 11 — parc automobile
]

DETENTION = [LOG, MAG, DG, ADMIN]          # conteneurs vides : la logistique et l'empotage agissent, la direction suit
GESTION = [CDG, DG, ADMIN]                 # § 9.5.3 : alertes de gestion notifiées aux responsables
LABO_PRODUCTION = [PROD, ADMIN]            # résultats du laboratoire attendus par la production
FNE = [COMPTA, ADMIN]                      # stock de stickers de la facture normalisée électronique


def taches(user):
    """Toutes les tâches que l'utilisateur peut traiter, y compris celles dont le nombre est nul."""
    liste = []
    for chemin in FOURNISSEURS:
        liste += import_module(chemin).taches(user)
    return liste


def a_traiter(user):
    """Les tâches de l'utilisateur qui attendent effectivement une action."""
    return [t for t in taches(user) if t[1]]


def voit_detention(user):
    return a_role(user, DETENTION)


def voit_alertes_gestion(user):
    return a_role(user, GESTION)


def voit_resultats_labo(user):
    return a_role(user, LABO_PRODUCTION)


# ---------------------------------------------------------------- Alertes

def _detention(d):
    c = d['conteneur']
    etat = f'dépassée depuis le {d["limite"]:%d/%m/%Y}' if d['jours'] < 0 else f'expire le {d["limite"]:%d/%m/%Y}'
    return {'cle': f'DETENTION-{c.pk}-{"DEPASSEE" if d["jours"] < 0 else "PROCHE"}',
            'message': f'Conteneur {c} ({c.armateur}) : franchise de détention {etat}.',
            'url': reverse('detail', args=['voyages', c.voyage.pk]) if getattr(c, 'voyage', None) else reverse('accueil')}


def alertes(user, cache=None):
    """Alertes en cours qui concernent l'utilisateur : [{'cle', 'message', 'url'}]. La clé identifie l'alerte d'un relevé
    à l'autre. `cache` évite de recalculer une source d'alertes pour chaque utilisateur d'un même relevé."""
    cache = {} if cache is None else cache
    liste = []
    if voit_alertes_gestion(user):
        if 'gestion' not in cache:
            from gestion import services as gs
            cache['gestion'] = [{'cle': f'GESTION-{a["code"]}', 'message': a['message'], 'url': reverse(a['url'])}
                                for a in gs.alertes()]
        liste += cache['gestion']
    if voit_detention(user):
        if 'detention' not in cache:
            from ventes import services as vs
            cache['detention'] = [_detention(d) for d in vs.alertes_detention()]
        liste += cache['detention']
    if voit_resultats_labo(user):
        if 'labo' not in cache:
            from production import services as prs
            cache['labo'] = [{'cle': f'LABO-{c.pk}', 'url': reverse('accueil'),
                              'message': f'Résultats du laboratoire disponibles — {c.panier} : P0 {c.p0}, PRI {c.pri}.'}
                             for c in prs.notifications_production()]
        liste += cache['labo']
    if a_role(user, FNE):
        if 'fne' not in cache:
            from .models import ConfigurationFNE
            c = ConfigurationFNE.courante()
            cache['fne'] = [{'cle': 'FNE-STICKERS', 'url': reverse('fne-suivi'),
                             'message': f'Stock de stickers FNE bas : {c.solde_stickers} restant(s). Rechargez-le dans votre '
                                        'espace FNE.'}] if c.alerte_stickers else []
        liste += cache['fne']
    return liste
