"""Règles de gestion du module 2."""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.models import (ZERO, Article, ErreurMetier, PieceJointe, comptabiliser, journaliser, mouvement, param,
                         param_texte, stock)
from .models import (CommandeAchat, DossierImport, EcritureAnalytique, LigneCommande, LigneInventaire, LigneOffre,
                     LigneReception, Reception)

CENT = Decimal('0.01')


def permanent():
    """Inventaire permanent : comptes de stock mouvementés à chaque opération. Sinon intermittent (RG-2.1)."""
    return param_texte('MODE_INVENTAIRE').upper() != 'INTERMITTENT'


def analytique(d, centre, article, origine, piece, libelle, quantite, montant, direct=False):
    if montant:
        EcritureAnalytique.objects.create(date=d, centre_cout=centre, article=article, origine=origine, piece=piece,
                                          libelle=libelle, quantite=quantite, montant=montant, deversement_direct=direct)


# ---------------------------------------------------------------- Demande d'achat et appel d'offres

def soumettre_demande(da, user=None, data=None):
    if da.statut not in ('BROUILLON', 'REFUSEE'):
        raise ErreurMetier('Cette demande a déjà été soumise.')
    if not da.lignes.exists():
        raise ErreurMetier('Ajoutez au moins un article à la demande.')
    da.statut = 'SOUMISE'
    da.save()


def approuver_demande(da, user=None, data=None):
    if da.statut != 'SOUMISE':
        raise ErreurMetier('Seule une demande soumise peut être approuvée.')
    da.statut = 'APPROUVEE'
    da.save()
    journaliser(user, da, 'Approbation')
    return 'Demande approuvée : saisissez les offres des fournisseurs consultés.'


def refuser_demande(da, user=None, data=None):
    if da.statut != 'SOUMISE':
        raise ErreurMetier('Seule une demande soumise peut être refusée.')
    da.statut = 'REFUSEE'
    da.save()
    journaliser(user, da, 'Refus', (data or {}).get('motif', ''))


def preparer_offre(offre):
    """Une ligne de prix par article demandé, à compléter."""
    for l in offre.demande.lignes.all():
        LigneOffre.objects.get_or_create(offre=offre, ligne=l)


def comparatif(da):
    """Tableau comparatif : pour chaque ligne demandée, le prix en FCFA de chaque offre et la mieux-disante."""
    offres = list(da.offres.select_related('fournisseur'))
    prix = {(lo.offre_id, lo.ligne_id): lo for o in offres for lo in o.lignes.all()}
    lignes = []
    for l in da.lignes.select_related('article'):
        cellules = []
        for o in offres:
            lo = prix.get((o.id, l.id))
            cellules.append((lo.montant() * o.taux_change).quantize(Decimal('1')) if lo and lo.prix_unitaire else None)
        valides = [c for c in cellules if c is not None]
        lignes.append({'ligne': l, 'cellules': [(c, c is not None and c == min(valides)) for c in cellules]})
    totaux = [o.total_fcfa() if o.complete() else None for o in offres]
    mini = min([t for t in totaux if t is not None], default=None)
    return {'offres': [(o, t, t is not None and t == mini) for o, t in zip(offres, totaux)], 'lignes': lignes}


@transaction.atomic
def retenir_offre(offre, user=None, data=None):
    da = offre.demande
    if da.statut != 'APPROUVEE':
        raise ErreurMetier('La demande d\'achat doit être approuvée et non encore commandée.')
    if not offre.lignes.exists() or not offre.complete():
        raise ErreurMetier('L\'offre est incomplète : un prix est attendu pour chaque article demandé.')
    cmd = CommandeAchat.objects.create(fournisseur=offre.fournisseur, date=timezone.localdate(), demande=da,
                                       entrepot=da.entrepot, devise=offre.devise, taux_change=offre.taux_change,
                                       conditions=offre.conditions)
    for lo in offre.lignes.select_related('ligne__article'):
        LigneCommande.objects.create(commande=cmd, article=lo.ligne.article, quantite=lo.ligne.quantite,
                                     prix_unitaire=lo.prix_unitaire, centre_cout=lo.ligne.centre_cout)
    offre.retenue = True
    offre.save()
    da.statut = 'COMMANDEE'
    da.save()
    journaliser(user, da, 'Offre retenue', f'{offre.fournisseur.nom} — commande {cmd.numero}')
    return f'Offre retenue : commande {cmd.numero} créée, à soumettre à validation.'


# ---------------------------------------------------------------- Commande

def soumettre_commande(cmd, user=None, data=None):
    if cmd.statut not in ('BROUILLON', 'REFUSEE'):
        raise ErreurMetier('Cette commande a déjà été soumise.')
    if not cmd.lignes.exists():
        raise ErreurMetier('Ajoutez au moins une ligne à la commande.')
    sans_centre = [l.article.code for l in cmd.lignes.select_related('article') if not l.centre_cout_id]
    if sans_centre:
        raise ErreurMetier('Centre de coûts manquant pour : ' + ', '.join(sans_centre) + '.')
    cmd.statut = 'SOUMISE'
    cmd.save()


def refuser_commande(cmd, user=None, data=None):
    if cmd.statut != 'SOUMISE':
        raise ErreurMetier('Seule une commande soumise peut être refusée.')
    cmd.statut = 'REFUSEE'
    cmd.save()
    journaliser(user, cmd, 'Refus', (data or {}).get('motif', ''))


def _creer_reception(cmd, type_, lignes, d):
    r = Reception.objects.create(commande=cmd, type=type_, date=d, entrepot=cmd.entrepot)
    for l, q in lignes:
        LigneReception.objects.create(reception=r, ligne=l, quantite_attendue=q, quantite_recue=q)
    return r


@transaction.atomic
def valider_commande(cmd, user=None, data=None):
    """La validation définitive génère la réception adaptée à chaque ligne, et le dossier d'import s'il y a lieu."""
    if cmd.statut != 'SOUMISE':
        raise ErreurMetier('Seule une commande soumise peut être validée.')
    lignes = list(cmd.lignes.select_related('article'))
    biens = [(l, l.quantite) for l in lignes if l.article.type_achat != 'SERVICE']
    travaux = [(l, l.quantite) for l in lignes if l.article.type_achat == 'SERVICE']
    crees = []
    if biens:
        crees.append(_creer_reception(cmd, 'ENTREPOT', biens, cmd.date).numero)
    if travaux:
        crees.append(_creer_reception(cmd, 'TRAVAUX', travaux, cmd.date).numero)
    message = 'Commande validée : ' + ' et '.join(crees) + ' à réceptionner.'
    if cmd.fournisseur.etranger:
        dossier = DossierImport.objects.create(commande=cmd, date=cmd.date)
        message += f' Dossier d\'import {dossier.numero} ouvert : il doit être validé avant la réception.'
    cmd.statut = 'VALIDEE'
    cmd.save()
    journaliser(user, cmd, 'Validation')
    return message


# ---------------------------------------------------------------- Dossier d'import

@transaction.atomic
def valider_dossier(dossier, user=None, data=None):
    if dossier.statut != 'EN_COURS':
        raise ErreurMetier('Ce dossier est déjà validé.')
    if not dossier.frais.exists():
        raise ErreurMetier('Saisissez les frais d\'approche (transport, douane, assurance) avant de valider.')
    if not (dossier.transitaire_id and dossier.facture_transitaire):
        raise ErreurMetier('Renseignez le transitaire et le numéro de sa facture (rapprochement des frais d\'approche).')
    exigees = int(param('PIECES_IMPORT_OBLIGATOIRES'))
    if PieceJointe.de(dossier).count() < exigees:
        raise ErreurMetier(f'RG-2.2 : {exigees} pièce(s) justificative(s) au moins doivent être jointes au dossier.')
    ventilation = dossier.ventilation()
    if any(coef is None for _, coef, _, _ in ventilation):
        raise ErreurMetier('La clé « poids » exige le poids unitaire de chaque article importé.')
    for ligne, _, frais, _ in ventilation:
        if ligne.article.stockable and not ligne.centre_cout_id:
            raise ErreurMetier(f'Centre de coûts d\'achats stockés non affecté pour {ligne.article.code}.')
        ligne.frais_ventiles = frais
        ligne.save()
    assert sum(f for _, _, f, _ in ventilation) == dossier.total_frais()      # contrôle d'équilibre : 100 %
    dossier.statut = 'VALIDE'
    dossier.save()
    journaliser(user, dossier, 'Validation', f'Coût complet {dossier.cout_complet()}')
    return 'Dossier validé : les articles seront reçus à leur coût complet d\'entrée (valeur FOB + frais ventilés).'


# ---------------------------------------------------------------- Réception

@transaction.atomic
def valider_reception(rec, user=None, data=None):
    """Entrée en stock, écritures et — en cas de livraison partielle — réception du reliquat."""
    if rec.statut != 'A_RECEVOIR':
        raise ErreurMetier('Cette réception est déjà validée.')
    cmd = rec.commande
    dossier = getattr(cmd, 'dossier_import', None)
    if dossier and dossier.statut == 'EN_COURS':
        raise ErreurMetier(f'Validez d\'abord le dossier d\'import {dossier.numero} : il fixe le coût complet d\'entrée en stock.')
    lignes = list(rec.lignes.select_related('ligne__article__famille', 'ligne__centre_cout'))
    if not any(l.quantite_recue > 0 for l in lignes):
        raise ErreurMetier('Saisissez au moins une quantité reçue.')
    perm = permanent()
    reliquat = []
    for lr in lignes:
        l, art, q = lr.ligne, lr.ligne.article, lr.quantite_recue
        if lr.quantite_attendue > q:
            reliquat.append((l, lr.quantite_attendue - q))
        if q <= 0:
            continue
        valeur = lr.valeur()
        frais = (l.frais_ventiles * q / l.quantite).quantize(CENT)
        libelle = f'Réception {rec.numero} — {art.code}'
        if art.stockable:
            mouvement(rec.date, art, rec.entrepot, q, valeur, rec.numero, f'Réception {cmd.fournisseur.nom}')
        # Inventaire intermittent : l'achat stocké passe en charge, le compte de stock n'est pas mouvementé.
        debit = art.famille.compte_stock if art.stockable and perm else art.famille.compte_charge
        comptabiliser('RECEPTION_ACHAT', rec.date, libelle, valeur - frais, cmd.fournisseur, rec.numero, compte_debit=debit)
        if frais:
            comptabiliser('RECEPTION_ACHAT', rec.date, f'{libelle} — frais d\'approche', frais, dossier.transitaire,
                          rec.numero, compte_debit=debit)
        analytique(rec.date, l.centre_cout, art, 'RECEPTION', rec.numero, libelle, q, valeur - frais)
        analytique(rec.date, l.centre_cout, art, 'IMPORT', rec.numero, f'{libelle} — frais d\'approche', 0, frais)
    rec.statut = 'VALIDEE'
    rec.save()
    message = f'Réception {rec.numero} validée.'
    if reliquat:
        suite = _creer_reception(cmd, rec.type, reliquat, rec.date)
        message += f' Livraison partielle : le reliquat est attendu sur {suite.numero}.'
    elif not cmd.receptions.filter(statut='A_RECEVOIR').exists():
        cmd.statut = 'SOLDEE'
        cmd.save()
        if dossier:
            dossier.statut = 'CLOTURE'
            dossier.save()
        message += ' La commande est soldée.'
    journaliser(user, rec, 'Validation', 'partielle' if reliquat else 'complète')
    return message


@transaction.atomic
def solder_reception(rec, user=None, data=None):
    """Renonce au reliquat d'une commande (le fournisseur ne livrera pas le solde)."""
    if rec.statut != 'A_RECEVOIR':
        raise ErreurMetier('Cette réception est déjà validée.')
    cmd = rec.commande
    if not cmd.receptions.filter(statut='VALIDEE').exists():
        raise ErreurMetier('Aucune livraison n\'a encore été reçue sur cette commande.')
    journaliser(user, cmd, 'Reliquat abandonné', rec.numero)
    rec.delete()
    if not cmd.receptions.filter(statut='A_RECEVOIR').exists():
        cmd.statut = 'SOLDEE'
        cmd.save()
    return 'Reliquat abandonné.'


# ---------------------------------------------------------------- Transferts, sorties, inventaires

def _sortir(article, entrepot, quantite, d, reference, libelle):
    """Sort une quantité au coût moyen de l'entrepôt ; retourne la valeur sortie."""
    q, v = stock(article=article, entrepot=entrepot)
    if quantite > q:
        raise ErreurMetier(f'Stock insuffisant pour {article.code} dans {entrepot.code} : {q.normalize():f} disponible(s).')
    valeur = v if quantite == q else (v * quantite / q).quantize(CENT)
    mouvement(d, article, entrepot, -quantite, -valeur, reference, libelle)
    return valeur


def _lignes(doc):
    lignes = list(doc.lignes.select_related('article__famille'))
    if not lignes:
        raise ErreurMetier('Ajoutez au moins une ligne.')
    return lignes


@transaction.atomic
def valider_transfert(t, user=None, data=None):
    """La validation génère l'expédition de l'entrepôt d'origine et la réception à destination."""
    if t.statut != 'BROUILLON':
        raise ErreurMetier('Ce transfert est déjà validé.')
    for l in _lignes(t):
        valeur = _sortir(l.article, t.origine, l.quantite, t.date, t.numero, f'Transfert vers {t.destination.code}')
        mouvement(t.date, l.article, t.destination, l.quantite, valeur, t.numero, f'Transfert depuis {t.origine.code}')
        if not permanent():
            analytique(t.date, l.article.centre_cout, l.article, 'TRANSFERT', t.numero,
                       f'{t.origine.code} → {t.destination.code}', l.quantite, valeur, direct=True)
    t.statut = 'VALIDE'
    t.save()
    journaliser(user, t, 'Validation')


@transaction.atomic
def valider_sortie(s, user=None, data=None):
    if s.statut != 'BROUILLON':
        raise ErreurMetier('Ce bon de sortie est déjà validé.')
    perm = permanent()
    for l in _lignes(s):
        l.valeur = _sortir(l.article, s.entrepot, l.quantite, s.date, s.numero, f'Sortie magasin — {s.centre_cout.code}')
        l.save()
        libelle = f'Sortie {s.numero} — {l.article.code}'
        if perm:
            f = l.article.famille
            comptabiliser('SORTIE_MAGASIN', s.date, libelle, l.valeur, piece=s.numero,
                          compte_debit=f.compte_variation, compte_credit=f.compte_stock)
        # La consommation quitte le centre des achats stockés pour le centre consommateur.
        analytique(s.date, l.article.centre_cout, l.article, 'SORTIE', s.numero, libelle, -l.quantite, -l.valeur, not perm)
        analytique(s.date, s.centre_cout, l.article, 'SORTIE', s.numero, libelle, l.quantite, l.valeur, not perm)
    s.statut = 'VALIDE'
    s.save()
    journaliser(user, s, 'Validation')


def charger_inventaire(inv, user=None, data=None):
    """Ajoute à la commande d'inventaire tous les articles stockables présents dans l'entrepôt."""
    if inv.statut != 'EN_COURS':
        raise ErreurMetier('Cet inventaire est validé.')
    n = 0
    for a in Article.objects.filter(type_achat='STOCKABLE', mouvementstock__entrepot=inv.entrepot).distinct():
        _, cree = LigneInventaire.objects.get_or_create(inventaire=inv, article=a)
        n += cree
    return f'{n} article(s) ajouté(s) à la feuille de comptage.'


@transaction.atomic
def valider_inventaire(inv, user=None, data=None):
    if inv.statut != 'EN_COURS':
        raise ErreurMetier('Cet inventaire est déjà validé.')
    lignes = _lignes(inv)
    if any(l.quantite_comptee is None for l in lignes):
        raise ErreurMetier('Toutes les lignes doivent être comptées avant la validation.')
    perm = permanent()
    for l in lignes:
        ecart = l.ecart()
        if not ecart:
            continue
        if ecart > 0:
            valeur = l.valeur_ecart()
            mouvement(inv.date, l.article, inv.entrepot, ecart, valeur, inv.numero, 'Écart d\'inventaire (excédent)')
        else:
            valeur = -_sortir(l.article, inv.entrepot, -ecart, inv.date, inv.numero, 'Écart d\'inventaire (manquant)')
        libelle = f'Inventaire {inv.numero} — {l.article.code}'
        if perm:
            f = l.article.famille
            comptabiliser('ECART_INVENTAIRE', inv.date, libelle, valeur, piece=inv.numero,
                          compte_debit=f.compte_stock, compte_credit=f.compte_variation)
        analytique(inv.date, l.article.centre_cout, l.article, 'INVENTAIRE', inv.numero, libelle, ecart, valeur, not perm)
    inv.statut = 'VALIDE'
    inv.save()
    journaliser(user, inv, 'Validation', f'Écarts valorisés : {inv.valeur_ecarts()}')


def etat_des_stocks(entrepots=None):
    """Quantité, valeur et coût moyen par article et par entrepôt (articles de frais généraux)."""
    from django.db.models import Sum
    from core.models import MouvementStock
    qs = MouvementStock.objects.filter(article__famille__isnull=False)
    if entrepots is not None:
        qs = qs.filter(entrepot__in=entrepots)
    lignes = qs.values('article__code', 'article__designation', 'article__unite', 'entrepot__code', 'entrepot__libelle') \
        .annotate(q=Sum('quantite'), v=Sum('valeur')).order_by('entrepot__code', 'article__code')
    lignes = [dict(l, cmup=(l['v'] / l['q']).quantize(CENT) if l['q'] else ZERO) for l in lignes if l['q'] or l['v']]
    return lignes, sum((l['v'] for l in lignes), ZERO)
