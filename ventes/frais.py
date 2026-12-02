"""Frais logistiques (M5-1) : chaque événement passe commande à son prestataire.

- Prestation tarifée par le contrat signé en vigueur : commande d'appel aux prix du contrat, approuvée par sa signature,
  validée et réceptionnée d'office (service rendu).
- Prestation sans contrat ou sans tarif : commande en brouillon, dont les achats complètent le prix ; la DG la valide.
- Montant saisi par la logistique (immobilisation du camion, frais supplémentaires) : commande soumise à la DG.

La réception de chaque commande passe 6181 / 4081 au compte du prestataire et se rapproche ensuite de sa facture.
"""
from collections import namedtuple
from decimal import Decimal

from core.models import ZERO, Article, ErreurMetier, entrepot, journaliser

from .contrats import tarif

# Prestation → article de la catégorie « Frais logistiques export » (code, désignation, unité).
ARTICLES = {
    'VOYAGE_SIMPLE': ('LOG-VOYAGE-SIMPLE', 'Voyage simple plateau', 'voyage'),
    'VOYAGE_BITRAIN': ('LOG-VOYAGE-BITRAIN', 'Voyage bi-train', 'voyage'),
    'TRANSFERT_PORT': ('LOG-TRANSFERT-PORT', 'Transfert terre-plein → port', 'conteneur'),
    'FRANCHISE': ('LOG-FRANCHISE', 'Forfait franchise terre-plein', 'conteneur'),
    'HORS_FRANCHISE': ('LOG-HORS-FRANCHISE', 'Stockage hors franchise (par conteneur et par jour)', 'jour'),
    'TRANSIT': ('LOG-TRANSIT', 'Transit (par conteneur)', 'conteneur'),
    'IMMOBILISATION': ('LOG-IMMOBILISATION', 'Immobilisation de camion', 'u'),
    'SUPPLEMENT': ('LOG-SUPPLEMENT', 'Frais logistiques supplémentaires', 'u'),
}

# Un frais à commander ; `montant` est un montant saisi par la logistique (la ligne vaut alors 1 × montant).
Frais = namedtuple('Frais', 'prestation quantite precision montant', defaults=(None,))

A_COMPLETER = 'Prix à compléter par les achats : aucun contrat signé ne tarife ces prestations'
SAISI = 'Montant saisi par la logistique, à valider par la direction générale'


def _article(prestation):
    code = ARTICLES[prestation][0]
    article = Article.objects.filter(code=code).first()
    if article is None:
        raise ErreurMetier(f'L\'article {code} manque : lancez la commande initialiser.')
    return article


def _commande(prestataire, d, lignes, voyage, sous_contrat, conditions, contrat=None):
    from achats.models import CommandeAchat, LigneCommande
    cmd = CommandeAchat.objects.create(fournisseur=prestataire, date=d, entrepot=entrepot('EXPEDITION', (sous_contrat or voyage).usine),
                                       voyage=voyage, sous_contrat=sous_contrat, contrat_logistique=contrat,
                                       conditions=conditions[:120])
    for f, prix in lignes:
        LigneCommande.objects.create(commande=cmd, article=_article(f.prestation), quantite=f.quantite, prix_unitaire=prix,
                                     precision=(f.precision or '')[:200])
    return cmd


def commander_frais(prestataire, d, frais, voyage=None, sous_contrat=None, user=None):
    """Les commandes d'un événement à un prestataire : au plus une par cas de prix. Renvoie les commandes créées."""
    from achats import services as acs
    tarifees, a_completer, saisies, contrat = [], [], [], None
    for f in frais:
        if f.montant is not None:
            saisies.append((Frais(f.prestation, 1, f.precision), Decimal(f.montant)))
            continue
        t = tarif(prestataire, f.prestation, d)
        if t is None:
            a_completer.append((f, ZERO))
        else:
            contrat = t[0]
            tarifees.append((f, t[1]))
    commandes = []
    if tarifees:
        cmd = _commande(prestataire, d, tarifees, voyage, sous_contrat, f'Contrat logistique {contrat.numero}', contrat)
        acs.soumettre_commande(cmd)
        acs.valider_commande(cmd, None)
        journaliser(user, cmd, 'Approbation', f'Contrat logistique {contrat.numero}, signé par la direction')
        commandes.append(cmd)
    if a_completer:
        cmd = _commande(prestataire, d, a_completer, voyage, sous_contrat, '')    # l'état reste au journal, pas au bon
        journaliser(user, cmd, 'Commande d\'appel', A_COMPLETER)
        commandes.append(cmd)
    if saisies:
        cmd = _commande(prestataire, d, saisies, voyage, sous_contrat, '')
        acs.soumettre_commande(cmd)
        journaliser(user, cmd, 'Commande d\'appel', SAISI)
        commandes.append(cmd)
    return commandes


def resume(commandes):
    """Le compte rendu des commandes d'un événement, pour le message de l'action."""
    etats = []
    for c in commandes:
        if c.contrat_logistique_id:
            etats.append(f'{c.numero} validée d\'office (contrat {c.contrat_logistique.numero})')
        elif c.statut == 'BROUILLON':
            etats.append(f'{c.numero} à compléter par les achats')
        else:
            etats.append(f'{c.numero} soumise à la direction générale')
    return 'Commandes de frais : ' + ' ; '.join(etats) + '.' if etats else ''
