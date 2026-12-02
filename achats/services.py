"""Règles de gestion du module 2."""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.models import (ZERO, Article, CentreCout, EcritureAnalytique, ErreurMetier, PieceJointe, code_devise_societe,
                         comptabiliser, corriger_imputation, deverser, en_devise_societe, journaliser, mode_inventaire,
                         montant_affiche, mouvement, param, param_texte, periode_ouverte, stock)
from .models import (GENERIQUE, CommandeAchat, DemandeAchat, DossierImport, LigneCommande, LigneInventaire, LigneOffre,
                     LigneReception, Offre, Reception, est_generique)
from .signals import commande_creee, commande_validee, demande_approuvee, reception_validee

CENT = Decimal('0.01')


def permanent():
    """Inventaire permanent : comptes de stock mouvementés à chaque opération. Sinon intermittent (RG-2.1)."""
    return mode_inventaire('ACHATS') == 'PERMANENT'


def _site(centre, entrepot):
    """Site d'une imputation : celui du centre de coûts, à défaut celui du magasin mouvementé."""
    return (centre.usine if centre is not None else None) or entrepot.usine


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
    demande_approuvee.send(sender=DemandeAchat, demande=da, user=user)
    if da.statut == 'COMMANDEE':                      # convertie aussitôt en commande (prestation sous contrat, § 10.6)
        return f'Demande approuvée et convertie en commande {da.commandes.get().numero}, à soumettre à validation.'
    f = da.fournisseur
    if f is not None and not est_generique(f) and not da.offres.filter(fournisseur=f).exists():
        offre = Offre.objects.create(demande=da, fournisseur=f, date=timezone.localdate(),
                                     devise=f.devise if f.etranger and f.devise else code_devise_societe())
        preparer_offre(offre)
        return f'Demande approuvée : l\'offre de {f.nom} est préparée, complétez ses prix.'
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
    """Tableau comparatif : pour chaque ligne demandée, le prix de chaque offre converti dans la devise de la société,
    et la mieux-disante."""
    offres = list(da.offres.select_related('fournisseur'))
    prix = {(lo.offre_id, lo.ligne_id): lo for o in offres for lo in o.lignes.all()}
    lignes = []
    for l in da.lignes.select_related('article'):
        cellules = []
        for o in offres:
            lo = prix.get((o.id, l.id))
            cellules.append(en_devise_societe(lo.montant(), o.taux_change) if lo and lo.prix_unitaire else None)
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
    if est_generique(offre.fournisseur):
        raise ErreurMetier(f'{GENERIQUE} ne reçoit pas de commande : retenez l\'offre d\'un fournisseur consulté.')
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
    commande_creee.send(sender=CommandeAchat, commande=cmd, user=user)
    return f'Offre retenue : commande {cmd.numero} créée, à soumettre à validation.'


# ---------------------------------------------------------------- Commande

def soumettre_commande(cmd, user=None, data=None):
    if cmd.statut not in ('BROUILLON', 'REFUSEE'):
        raise ErreurMetier('Cette commande a déjà été soumise.')
    if not cmd.lignes.exists():
        raise ErreurMetier('Ajoutez au moins une ligne à la commande.')
    if est_generique(cmd.fournisseur):
        raise ErreurMetier(f'{GENERIQUE} ne reçoit pas de commande : choisissez le fournisseur retenu.')
    sans_centre = [l.article.code for l in cmd.lignes.select_related('article') if not l.centre_cout_id]
    if sans_centre:
        raise ErreurMetier('Centre de coûts manquant pour : ' + ', '.join(sans_centre) + '.')
    if cmd.logistique():             # commande d'appel sans tarif : les achats en complètent le prix (M5-1)
        sans_prix = [l.article.code for l in cmd.lignes.select_related('article') if l.prix_unitaire <= 0]
        if sans_prix:
            raise ErreurMetier('Prix à compléter : ' + ', '.join(sans_prix) + '.')
    cmd.statut = 'SOUMISE'
    cmd.save()


def abandonner_commande(cmd, user=None, data=None):
    """Une commande d'appel logistique dont personne ne veut, en brouillon ou refusée, s'abandonne motif à l'appui : elle
    passe à « Annulée » et sort des tâches des achats. Une commande validée ne se défait que par avenant (M2-1)."""
    if not cmd.logistique():
        raise ErreurMetier('Seule une commande de frais logistiques s\'abandonne ainsi.')
    if cmd.statut not in ('BROUILLON', 'REFUSEE'):
        raise ErreurMetier('Seule une commande en brouillon ou refusée s\'abandonne.')
    motif = ((data or {}).get('motif') or '').strip()
    if not motif:
        raise ErreurMetier('Indiquez le motif de l\'abandon.')
    cmd.statut = 'ANNULEE'
    cmd.save()
    journaliser(user, cmd, 'Abandon', motif)
    return f'Commande {cmd.numero} abandonnée.'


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
    bon = cmd.bon_capex
    if bon:                          # investissement : la commande engage la dotation du bon à budgétiser (§ 9.2.3)
        if bon.statut != 'APPROUVE':
            raise ErreurMetier(f'Le bon à budgétiser {bon.numero} n\'est pas approuvé (ou il est clôturé).')
        if any(l.article.stockable for l in lignes):
            raise ErreurMetier('Un investissement ne se commande pas sur un article géré en stock.')
        depassement = bon.engage() + cmd.total_fcfa() - bon.dotation
        if depassement > 0 and param_texte('CAPEX_DEPASSEMENT').upper() != 'ALERTER':
            raise ErreurMetier(f'Cette commande dépasse de {montant_affiche(depassement)} le disponible du bon {bon.numero} '
                               f'(dotation {montant_affiche(bon.dotation)}, déjà engagé {montant_affiche(bon.engage())}).')
    biens = [(l, l.quantite) for l in lignes if l.article.type_achat != 'SERVICE']
    travaux = [(l, l.quantite) for l in lignes if l.article.type_achat == 'SERVICE']
    crees = []
    if biens:
        crees.append(_creer_reception(cmd, 'ENTREPOT', biens, cmd.date))
    if travaux:
        crees.append(_creer_reception(cmd, 'TRAVAUX', travaux, cmd.date))
    message = 'Commande validée : ' + ' et '.join(r.numero for r in crees) + ' à réceptionner.'
    logistique = cmd.logistique()
    if cmd.fournisseur.etranger and not logistique:     # une prestation logistique n'est pas un achat importé
        dossier = DossierImport.objects.create(commande=cmd, date=cmd.date)
        message += f' Dossier d\'import {dossier.numero} ouvert : il doit être validé avant la réception.'
    cmd.statut = 'VALIDEE'
    cmd.save()
    journaliser(user, cmd, 'Validation')
    commande_validee.send(sender=CommandeAchat, commande=cmd, user=user)
    if logistique:
        # Frais logistiques (M5-1) : le service est rendu, la réception se valide d'office, datée de l'événement si la
        # période est ouverte, sinon du jour de la validation.
        d = _date_du_service(cmd.date)
        for r in crees:
            if r.type == 'TRAVAUX':
                r.date = d
                valider_reception(r, user)
        message = f'Commande validée et réceptionnée d\'office ({", ".join(r.numero for r in crees)}) : service rendu.'
    return message


def _date_du_service(d):
    return d if periode_ouverte(d) else timezone.localdate()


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
    logistique = cmd.axes_logistiques()      # frais logistiques : grade et usine du sous-contrat, ou usine du voyage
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
        # Analytique : un achat stocké attend au centre des achats stockés, les autres vont à leur centre de coûts.
        axes = {'centre_cout': l.centre_cout, 'article': art, 'usine': _site(l.centre_cout, rec.entrepot),
                'taux_tva': cmd.fournisseur.position().taux_tva_achats, **logistique}
        if cmd.bon_capex_id:          # investissement : immobilisé au compte du bon à budgétiser
            debit = cmd.bon_capex.compte
        if debit is not None and debit.immobilisation():
            axes = None               # à l'actif : ni charge ni imputation analytique ; la facture en fera une fiche
        lr.compte_debit = debit
        lr.save()
        comptabiliser('RECEPTION_ACHAT', rec.date, libelle, valeur - frais, cmd.fournisseur, rec.numero, compte_debit=debit,
                      analytique_debit=axes and {**axes, 'quantite': q})
        if frais:
            comptabiliser('RECEPTION_ACHAT', rec.date, f'{libelle} — frais d\'approche', frais, dossier.transitaire,
                          rec.numero, compte_debit=debit, analytique_debit=axes)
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
    reception_validee.send(sender=Reception, reception=rec)
    return message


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
        # Sans écriture comptable (le compte ne change pas) : le stock change de site dans le journal analytique.
        if t.origine.usine != t.destination.usine:
            f = l.article.famille
            for entrepot, sens in ((t.origine, -1), (t.destination, 1)):
                deverser(t.date, f.compte_stock if permanent() else f.compte_charge, sens * valeur,
                         {'centre_cout': l.article.centre_cout, 'article': l.article, 'usine': entrepot.usine,
                          'quantite': sens * l.quantite}, 'TRANSFERT', t.numero, f'{t.origine.code} → {t.destination.code}')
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
        # La consommation quitte le centre des achats stockés pour le centre consommateur.
        f = l.article.famille
        conso = {'centre_cout': s.centre_cout, 'article': l.article, 'usine': _site(s.centre_cout, s.entrepot),
                 'quantite': l.quantite, 'zone': s.zone}
        stocke = {'centre_cout': l.article.centre_cout, 'article': l.article, 'usine': s.entrepot.usine,
                  'quantite': -l.quantite}
        if perm:
            comptabiliser('SORTIE_MAGASIN', s.date, libelle, l.valeur, piece=s.numero, compte_debit=f.compte_variation,
                          compte_credit=f.compte_stock, analytique_debit=conso, analytique_credit=stocke)
        else:                # inventaire intermittent : déversement direct, sans écriture de stock (§ 9.1.2)
            deverser(s.date, f.compte_charge, l.valeur, conso, 'SORTIE_MAGASIN', s.numero, libelle)
            deverser(s.date, f.compte_charge, -l.valeur, stocke, 'SORTIE_MAGASIN', s.numero, libelle)
    s.statut = 'VALIDE'
    s.save()
    journaliser(user, s, 'Validation')


@transaction.atomic
def corriger_centre_sortie(s, user=None, data=None):
    """Correction du centre consommateur d'un bon validé : elle se propage au journal analytique (§ 9.1.3)."""
    if s.statut != 'VALIDE':
        raise ErreurMetier('Tant que le bon n\'est pas validé, modifiez directement son centre de coûts.')
    centre = CentreCout.objects.filter(pk=(data or {}).get('centre_cout') or 0).exclude(type='STOCK').first()
    if centre is None or centre == s.centre_cout:
        raise ErreurMetier('Choisissez un autre centre de coûts consommateur.')
    ancien = s.centre_cout
    for ecriture in EcritureAnalytique.objects.filter(piece=s.numero, origine='SORTIE_MAGASIN', centre_cout=ancien):
        corriger_imputation(ecriture, user, centre_cout=centre)
    s.centre_cout = centre
    s.save()
    journaliser(user, s, 'Correction du centre de coûts', f'{ancien.code} → {centre.code}')
    return f'Bon {s.numero} réaffecté au centre {centre.code} : le journal analytique est corrigé.'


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
        # L'écart corrige le centre des achats stockés ; sa contrepartie est une charge (manquant) ou un produit du site.
        f, site = l.article.famille, inv.entrepot.usine
        stocke = {'centre_cout': l.article.centre_cout, 'article': l.article, 'usine': site, 'quantite': ecart}
        resultat = {'article': l.article, 'usine': site}
        if perm:
            comptabiliser('ECART_INVENTAIRE', inv.date, libelle, valeur, piece=inv.numero, compte_debit=f.compte_stock,
                          compte_credit=f.compte_variation, analytique_debit=stocke, analytique_credit=resultat)
        else:
            deverser(inv.date, f.compte_charge, valeur, stocke, 'ECART_INVENTAIRE', inv.numero, libelle)
            deverser(inv.date, f.compte_charge, -valeur, resultat, 'ECART_INVENTAIRE', inv.numero, libelle)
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
