"""Notifications par courriel : décisions à prendre, alertes, récapitulatif quotidien et décisions rendues.

La commande « notifier », à planifier toutes les cinq à quinze minutes sur le serveur, relève les tâches et les alertes
de chaque utilisateur, prépare un courriel pour ce qui est nouveau depuis le relevé précédent (et le récapitulatif du
jour à l'heure paramétrée), puis vide la file d'envoi. Une décision prise depuis un écran (approuver, refuser,
valider…) prépare aussitôt un courriel pour ceux qui avaient soumis le document ou qui l'ont demandé ; il part au
passage suivant de la file.

Les courriels sont conservés dans le journal des courriels, avec leur état ; un envoi en échec est retenté au passage
suivant, cinq fois au plus. Le serveur d'envoi se règle par l'environnement (voir le README).
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from . import taches as t
from .models import Courriel, ProfilNotification, Soumission, Tiers, param, param_texte  # noqa: F401 (param_texte : tests)

ESSAIS_MAX = 5
PREFIXE = '[KODE] '
SOUMISSIONS = {'soumettre'}                     # codes des actions qui soumettent un document à une décision
DECISIONS = {'approuver', 'refuser', 'valider', 'rejeter', 'codir', 'rouvrir', 'accepter', 'liberer'}
# Documents de libre-service : ceux qui les demandent sont informés de la décision, même s'ils ne les ont pas soumis
# eux-mêmes depuis un écran (saisie par un tiers, espace personnel). Un collaborateur est joint par son compte.
DEMANDEURS = {
    'achats.demandeachat': ('demandeur',),
    'achats.avenantcommande': ('demandeur',),
    'immobilisations.demandeannulationimmobilisation': ('demandeur',),
    'frais.notefrais': ('collaborateur', 'saisie_par'),
    'rh.demandeabsence': ('salarie', 'saisie_par'),
    'rh.ordremission': ('missionnaire', 'saisie_par'),
    'rh.demandepersonnel': ('demandeur', 'saisie_par'),
    'maintenance.demandeintervention': ('emetteur',),
}
journal = logging.getLogger('kode.notifications')


# ---------------------------------------------------------------- File d'envoi

def adresse(user):
    return (user.email or '').strip() if user is not None and user.is_active else ''


def profil(user):
    return ProfilNotification.objects.get_or_create(utilisateur=user)[0]


def nom(user):
    return user.first_name or user.get_full_name() or user.username


def url_absolue(chemin):
    return settings.KODE_URL.rstrip('/') + chemin


def pied():
    return ('\n\n—\nMessage envoyé automatiquement par ERP KODE. Pour régler vos notifications : '
            + url_absolue(reverse('mes-notifications')))


def mettre_en_file(user, nature, sujet, corps):
    """Prépare un courriel pour l'utilisateur ; rien s'il n'a pas d'adresse ou si son compte est désactivé."""
    a = adresse(user)
    if not a:
        return None
    return Courriel.objects.create(destinataire=user, adresse=a, nature=nature, sujet=(PREFIXE + sujet)[:200], corps=corps)


def envoyer(courriel):
    courriel.tentatives += 1
    try:
        EmailMessage(courriel.sujet, courriel.corps, settings.DEFAULT_FROM_EMAIL, [courriel.adresse]).send()
    except Exception as e:          # serveur injoignable, authentification refusée, adresse rejetée…
        courriel.statut, courriel.erreur = 'ECHEC', str(e)[:500] or e.__class__.__name__
        journal.warning('Courriel %s non envoyé à %s : %s', courriel.pk, courriel.adresse, e)
    else:
        courriel.statut, courriel.erreur, courriel.envoye_le = 'ENVOYE', '', timezone.now()
    courriel.save()
    return courriel.statut == 'ENVOYE'


def envoyer_file():
    """Envoie les courriels en attente et retente ceux en échec : (envoyés, en échec)."""
    envoyes = echecs = 0
    for c in Courriel.objects.filter(statut__in=('A_ENVOYER', 'ECHEC'), tentatives__lt=ESSAIS_MAX).order_by('id'):
        if envoyer(c):
            envoyes += 1
        else:
            echecs += 1
    return envoyes, echecs


# ---------------------------------------------------------------- Relevé périodique

def _ligne(libelle, nombre, url, plus=None):
    return f'- {libelle} : {nombre}' + (f' (+{plus})' if plus else '') + f'\n  {url_absolue(url)}'


def _alerte(a):
    return f'- {a["message"]}\n  {url_absolue(a["url"])}'


def _relever(user, maintenant, cache):
    """Compare les tâches et les alertes de l'utilisateur au relevé précédent et prépare ses courriels."""
    p = profil(user)
    taches = t.taches(user)
    alertes = t.alertes(user, cache)
    premier = p.etat_taches is None              # premier relevé : l'état est retenu, rien n'est signalé
    prepares = 0
    if not premier:
        nouvelles = [(l, n, u, n - p.etat_taches.get(l, 0)) for l, n, u in taches if n > p.etat_taches.get(l, 0)]
        if nouvelles and p.decisions:
            total = sum(plus for *_, plus in nouvelles)
            sujet = 'Une nouvelle décision à prendre' if total == 1 else f'{total} nouvelles décisions à prendre'
            corps = (f'Bonjour {nom(user)},\n\nDe nouvelles décisions vous attendent dans ERP KODE :\n\n'
                     + '\n'.join(_ligne(l, n, u, plus) for l, n, u, plus in nouvelles) + pied())
            prepares += bool(mettre_en_file(user, 'DECISIONS', sujet, corps))
        vues = set(p.alertes_vues)
        neuves = [a for a in alertes if a['cle'] not in vues]
        if neuves and p.alertes:
            sujet = 'Nouvelle alerte' if len(neuves) == 1 else f'{len(neuves)} nouvelles alertes'
            corps = (f'Bonjour {nom(user)},\n\n' + ('Une nouvelle alerte vous concerne' if len(neuves) == 1 else
                                                     'De nouvelles alertes vous concernent') + ' dans ERP KODE :\n\n'
                     + '\n'.join(_alerte(a) for a in neuves) + pied())
            prepares += bool(mettre_en_file(user, 'ALERTES', sujet, corps))
    jour = timezone.localtime(maintenant).date()
    if p.recapitulatif and p.dernier_recapitulatif != jour and timezone.localtime(maintenant).hour >= int(param('HEURE_RECAPITULATIF')):
        a_traiter = [(l, n, u) for l, n, u in taches if n]
        if a_traiter or alertes:
            corps = f'Bonjour {nom(user)},\n\n'
            if a_traiter:
                corps += 'Voici ce qui reste à traiter dans ERP KODE :\n\n' + '\n'.join(_ligne(l, n, u) for l, n, u in a_traiter)
            if alertes:
                corps += ('\n\n' if a_traiter else '') + 'Alertes en cours :\n\n' + '\n'.join(_alerte(a) for a in alertes)
            prepares += bool(mettre_en_file(user, 'RECAPITULATIF', f'Récapitulatif du {jour:%d/%m/%Y}', corps + pied()))
        p.dernier_recapitulatif = jour
    p.etat_taches = {l: n for l, n, _u in taches}
    p.alertes_vues = [a['cle'] for a in alertes]
    p.save()
    return prepares


def notifier(maintenant=None):
    """Relève les tâches et les alertes de chaque utilisateur joignable, prépare les courriels, vide la file."""
    maintenant = maintenant or timezone.now()
    cache, prepares = {}, 0
    for user in get_user_model().objects.filter(is_active=True).exclude(email='').order_by('pk'):
        prepares += _relever(user, maintenant, cache)
    envoyes, echecs = envoyer_file()
    return {'prepares': prepares, 'envoyes': envoyes, 'echecs': echecs}


# ---------------------------------------------------------------- Décisions rendues

def demandeurs(obj):
    """Ceux qui ont soumis le document depuis un écran, et ceux que le document désigne comme demandeurs."""
    User = get_user_model()
    users = {s.utilisateur for s in Soumission.objects.filter(objet_type=obj._meta.label_lower, objet_id=str(obj.pk))
             .select_related('utilisateur')}
    for attr in DEMANDEURS.get(obj._meta.label_lower, ()):
        v = getattr(obj, attr, None)
        if isinstance(v, Tiers):
            v = v.utilisateur
        if isinstance(v, User):
            users.add(v)
    return users


def informer_demandeurs(ressource, action, obj, acteur, data=None):
    destinataires = [u for u in demandeurs(obj) if u.pk != getattr(acteur, 'pk', None) and profil(u).suivi]
    if not destinataires:
        return 0
    obj = type(obj).objects.filter(pk=obj.pk).first() or obj
    quoi = f'{obj._meta.verbose_name} {getattr(obj, "numero", "") or obj}'.strip()
    moment = timezone.localtime()
    details = [f'Décision : {action.libelle}', f'Par : {nom(acteur)}, le {moment:%d/%m/%Y à %H:%M}']
    if hasattr(obj, 'get_statut_display'):
        details.append(f'Statut : {obj.get_statut_display()}')
    motif = ((data or {}).get('motif') or '').strip()
    if motif:
        details.append(f'Motif : {motif}')
    n = 0
    for u in destinataires:
        corps = (f'Bonjour {nom(u)},\n\nUne décision a été prise sur {quoi[0].lower() + quoi[1:]}, qui vous concerne :\n\n'
                 + '\n'.join(details) + f'\n\nVoir le document : {url_absolue(ressource.url(obj))}' + pied())
        n += bool(mettre_en_file(u, 'SUIVI', f'{quoi[0].upper() + quoi[1:]} — {action.libelle}', corps))
    return n


def apres_action(ressource, action, obj, acteur, data=None):
    """Après une action réussie depuis un écran : retient qui soumet, informe les demandeurs d'une décision.
    Une notification ne doit jamais faire échouer l'opération, déjà enregistrée : une erreur est seulement journalisée."""
    try:
        if action.code in SOUMISSIONS and getattr(acteur, 'pk', None):
            Soumission.objects.create(objet_type=obj._meta.label_lower, objet_id=str(obj.pk), utilisateur=acteur)
        elif action.code in DECISIONS:
            informer_demandeurs(ressource, action, obj, acteur, data)
    except Exception:
        journal.exception('Notification impossible après « %s » sur %s', action.code, obj)
