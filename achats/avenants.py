"""Avenants et annulations des commandes d'achat validées (correction M2-1).

Une commande validée ne se défait que par une demande approuvée selon son circuit (Paramétrage → Circuits
d'approbation) : un avenant porte les nouvelles quantités, les nouveaux prix et les lignes nouvelles ; une annulation
ramène chaque ligne à la quantité déjà reçue. La commande n'est touchée qu'à la dernière approbation ; ce qui est déjà
reçu reste acquis (quantité jamais sous le reçu, prix figé sur une ligne en partie reçue), et les réceptions en attente
sont ajustées. Une commande née d'un autre module (ordre de travail, tournée, contrat de maintenance) se gère depuis ce
module.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core import approbations
from core.models import ZERO, ErreurMetier, en_devise_societe, journaliser, montant_affiche, param_texte
from .models import AvenantCommande, LigneAvenant, LigneCommande, LigneReception, Reception

OUVERTS = ('BROUILLON', 'SOUMISE')
CENT = Decimal('0.01')


def _q(x):
    """Une quantité sans zéros inutiles : 6 plutôt que 6.00."""
    return f'{Decimal(x).normalize():f}'


def _acteur(user):
    return user if getattr(user, 'pk', None) else None


def origine(cmd):
    """Le module depuis lequel la commande se gère, si elle n'est pas un achat ordinaire."""
    if cmd.contrat_maintenance_id or cmd.ordres_travail.exists():
        return 'la maintenance (module 10)'
    if cmd.affectations.exists():
        return 'le parc automobile (module 11)'
    if cmd.logistique():
        return 'la logistique (module 5)'
    return None


def _controler_commande(cmd, nature):
    if cmd.statut != 'VALIDEE':
        raise ErreurMetier(f'La commande {cmd.numero} n\'est plus en cours de réception : l\'avenant ne s\'applique plus.')
    module = origine(cmd)
    if module:
        raise ErreurMetier(f'Cette commande se gère depuis {module} : un avenant ne s\'y applique pas.')
    dossier = getattr(cmd, 'dossier_import', None)
    if nature == 'MODIFICATION' and dossier is not None and dossier.statut != 'EN_COURS':
        raise ErreurMetier('Le dossier d\'import est validé : seule l\'annulation du reste est possible.')


def ouvert(cmd, sauf=None):
    """L'avenant en cours (brouillon ou soumis) sur cette commande, s'il y en a un."""
    return cmd.avenants.filter(statut__in=OUVERTS).exclude(pk=getattr(sauf, 'pk', None)).first()


def _exiger_seul(cmd, sauf=None):
    deja = ouvert(cmd, sauf)
    if deja:
        raise ErreurMetier(f'Un avenant est déjà en cours sur cette commande : {deja.numero}.')


def _motif(data, defaut=''):
    return ((data or {}).get('motif') or '').strip() or defaut


@transaction.atomic
def preparer_avenant(cmd, user=None, data=None):
    motif = _motif(data)
    if not motif:
        raise ErreurMetier('Indiquez le motif de l\'avenant.')
    _controler_commande(cmd, 'MODIFICATION')
    _exiger_seul(cmd)
    a = AvenantCommande.objects.create(commande=cmd, nature='MODIFICATION', motif=motif, demandeur=_acteur(user))
    for l in cmd.lignes.all():
        LigneAvenant.objects.create(avenant=a, ligne=l, quantite=l.quantite, prix_unitaire=l.prix_unitaire,
                                    centre_cout=l.centre_cout, quantite_avant=l.quantite, prix_avant=l.prix_unitaire)
    journaliser(user, cmd, 'Avenant préparé', f'{a.numero} — {motif}')
    return f'Avenant {a.numero} préparé : modifiez ses lignes puis soumettez-le.'


@transaction.atomic
def demander_annulation(cmd, user=None, data=None, motif_defaut=''):
    motif = _motif(data, motif_defaut)
    if not motif:
        raise ErreurMetier('Indiquez le motif de l\'annulation.')
    _controler_commande(cmd, 'ANNULATION')
    _exiger_seul(cmd)
    a = AvenantCommande.objects.create(commande=cmd, nature='ANNULATION', motif=motif, demandeur=_acteur(user))
    for l in cmd.lignes.all():
        LigneAvenant.objects.create(avenant=a, ligne=l, quantite=l.quantite_recue(), prix_unitaire=l.prix_unitaire,
                                    centre_cout=l.centre_cout, quantite_avant=l.quantite, prix_avant=l.prix_unitaire)
    journaliser(user, cmd, 'Annulation demandée', f'{a.numero} — {motif}')
    approbations.soumettre(a, user)
    return f'Demande d\'annulation {a.numero} soumise : en attente de l\'approbation de {a.role_attendu()}.'


def demander_annulation_reliquat(rec, user=None, data=None):
    """Depuis une réception en attente : le fournisseur ne livrera pas le solde."""
    if rec.statut != 'A_RECEVOIR':
        raise ErreurMetier('Cette réception est déjà validée.')
    return demander_annulation(rec.commande, user, data, motif_defaut=f'Reliquat de {rec.numero} non livré')


def _ramener_au_recu(a):
    """L'annulation du reste ramène chaque ligne à ce qui est reçu quand elle est contrôlée : une livraison validée entre
    la demande et son approbation reste acquise, et l'approbation ne bute pas sur elle."""
    for la in a.lignes.select_related('ligne'):
        if la.ligne_id is not None and la.quantite != la.ligne.quantite_recue():
            la.quantite = la.ligne.quantite_recue()
            la.save(update_fields=['quantite'])


def controler_avenant(a):
    """Contrôles de l'avenant, à sa soumission puis juste avant son exécution."""
    cmd = a.commande
    _controler_commande(cmd, a.nature)
    _exiger_seul(cmd, sauf=a)
    if a.nature == 'ANNULATION':
        _ramener_au_recu(a)
    lignes = list(a.lignes.select_related('ligne', 'article'))
    change = False
    for la in lignes:
        if la.ligne_id is None:
            if not la.article_id or not la.quantite or la.quantite <= 0 or not la.prix_unitaire or la.prix_unitaire <= 0:
                raise ErreurMetier('Une ligne nouvelle exige un article, une quantité et un prix positifs.')
            if not la.centre_cout_id:
                raise ErreurMetier(f'{la.article.code} : centre de coûts manquant.')
            change = True
            continue
        recu = la.ligne.quantite_recue()
        if la.quantite < recu:
            raise ErreurMetier(f'{la.article.code} : {_q(la.quantite)} est inférieur aux {_q(recu)} déjà reçus.')
        if la.prix_unitaire != la.ligne.prix_unitaire and recu > 0:
            raise ErreurMetier(f'{la.article.code} : le prix ne change plus, une partie est déjà reçue.')
        change = change or (la.quantite, la.prix_unitaire) != (la.ligne.quantite, la.ligne.prix_unitaire)
    if a.nature == 'MODIFICATION' and not change:
        raise ErreurMetier('L\'avenant ne change rien à la commande.')
    bon = cmd.bon_capex
    if bon:                          # l'avenant change l'engagement de la commande sur le bon à budgétiser (§ 9.2.3)
        if any(la.ligne_id is None and la.article.stockable for la in lignes):
            raise ErreurMetier('Un investissement ne se commande pas sur un article géré en stock.')
        # Une ligne de la commande que l'avenant ne reprend pas (retirée de l'avenant) reste inchangée.
        par_ligne = {la.ligne_id: la for la in lignes if la.ligne_id}
        actuelles = list(cmd.lignes.all())
        avant = sum((l.quantite * l.prix_unitaire for l in actuelles), ZERO)
        apres = sum(((par_ligne[l.pk] if l.pk in par_ligne else l).quantite
                     * (par_ligne[l.pk] if l.pk in par_ligne else l).prix_unitaire for l in actuelles), ZERO)
        apres += sum((la.quantite * la.prix_unitaire for la in lignes if la.ligne_id is None), ZERO)
        hausse = en_devise_societe(apres - avant, cmd.taux_change)
        depassement = bon.engage() + hausse - bon.dotation
        if hausse > 0 and depassement > 0 and param_texte('CAPEX_DEPASSEMENT').upper() != 'ALERTER':
            raise ErreurMetier(f'Cet avenant dépasse de {montant_affiche(depassement)} le disponible du bon {bon.numero} '
                               f'(dotation {montant_affiche(bon.dotation)}, déjà engagé {montant_affiche(bon.engage())}).')


def _ajuster_receptions(cmd):
    """Les réceptions en attente attendent ce qui reste à recevoir de chaque ligne, ni plus ni moins. La quantité reçue
    déjà portée sur une réception en attente n'est jamais augmentée : elle a pu être comptée par le magasinier."""
    en_attente = list(cmd.receptions.filter(statut='A_RECEVOIR').prefetch_related('lignes'))
    for l in cmd.lignes.select_related('article'):
        attendu = l.reste()
        pendantes = [lr for r in en_attente for lr in r.lignes.all() if lr.ligne_id == l.pk]
        if attendu <= 0:
            for lr in pendantes:
                lr.delete()
            continue
        if pendantes:
            lr = pendantes[0]
            for autre in pendantes[1:]:
                autre.delete()
            lr.quantite_attendue = attendu
            lr.quantite_recue = min(lr.quantite_recue, attendu)
            lr.save()
            continue
        type_ = 'TRAVAUX' if l.article.type_achat == 'SERVICE' else 'ENTREPOT'
        r = next((r for r in en_attente if r.type == type_), None)
        if r is None:
            r = Reception.objects.create(commande=cmd, type=type_, date=timezone.localdate(), entrepot=cmd.entrepot)
            en_attente.append(r)
        LigneReception.objects.create(reception=r, ligne=l, quantite_attendue=attendu, quantite_recue=attendu)
    for r in cmd.receptions.filter(statut='A_RECEVOIR'):
        if not r.lignes.exists():
            r.delete()


def appliquer_avenant(a, user=None):
    """Exécution, à la dernière approbation : la commande prend les valeurs de l'avenant."""
    cmd = a.commande
    for la in a.lignes.select_related('ligne'):
        l = la.ligne
        if l is None:
            la.ligne = LigneCommande.objects.create(commande=cmd, article=la.article, quantite=la.quantite,
                                                    prix_unitaire=la.prix_unitaire, centre_cout=la.centre_cout)
            la.save(update_fields=['ligne'])
            continue
        if (l.quantite, l.prix_unitaire) == (la.quantite, la.prix_unitaire):
            continue
        if l.frais_ventiles and l.quantite:      # la part de frais d'approche de la quantité retirée n'est pas reventilée
            l.frais_ventiles = (l.frais_ventiles * la.quantite / l.quantite).quantize(CENT)
        l.quantite, l.prix_unitaire = la.quantite, la.prix_unitaire
        l.save()
    _ajuster_receptions(cmd)
    if not any(l.reste() > 0 for l in cmd.lignes.all()):
        cmd.statut = 'SOLDEE' if cmd.receptions.filter(statut='VALIDEE').exists() else 'ANNULEE'
        dossier = getattr(cmd, 'dossier_import', None)
        if dossier is not None and dossier.statut != 'CLOTURE':
            dossier.statut = 'CLOTURE'
            dossier.save()
    cmd.save()
    journaliser(user, cmd, 'Avenant appliqué', f'{a.numero} — {a.get_nature_display()} : {a.motif}')
    return f'Commande {cmd.numero} annulée.' if cmd.statut == 'ANNULEE' else f'Commande {cmd.numero} mise à jour.'
