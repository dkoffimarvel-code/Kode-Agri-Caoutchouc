"""Crée le référentiel de base ; avec --demo, ajoute un jeu de données de démonstration.

    python manage.py initialiser --demo
"""
import csv
import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.ecrans import ADMIN, CDG, COLLECTE, COMPTA, DG, LABO, LOG, MAG, PROD, ROLES
from core.models import (PARAMS_DEFAUT, Article, Campagne, CentreCout, CentreGestion, Compte, Entrepot, Journal, Parametre,
                         Parcelle, PositionFiscale, RegleComptable, Souche, Tiers, Usine, ZoneCollecte, arrondi,
                         code_devise_societe, devise_societe, ecrire)

# Cours de démonstration, en francs CFA pour une unité : ceux d'une autre devise de tenue s'en déduisent (cours_demo).
COURS_EN_XOF = {'XOF': D(1), 'EUR': D('655.957'), 'USD': D('605')}


def cours_demo(code):
    """Le cours de démonstration d'une devise : unités de la devise de tenue pour une unité de `code`, à huit décimales.
    Une devise de tenue absente de COURS_EN_XOF garde les cours en francs CFA."""
    return (COURS_EN_XOF[code] / COURS_EN_XOF.get(code_devise_societe(), D(1))).quantize(D('0.00000001'))


# Relevés du compteur d'heures du séchoir 1 par le technicien : (il y a N jours, heures cumulées).
RELEVES_SECHOIR = ((60, 4820), (30, 5380), (2, 5935))

SOUCHES = [  # code, libellé, préfixe, année, longueur, remise à zéro
    ('PLT', 'Fiche planteur', 'PLT-', '', 5, 'JAMAIS'), ('COO', 'Fiche coopérative', 'COO-', '', 5, 'JAMAIS'),
    ('CLI', 'Fiche client', 'CLI-', '', 4, 'JAMAIS'), ('FRN', 'Fiche fournisseur', 'FRN-', '', 4, 'JAMAIS'),
    ('TRS', 'Fiche transitaire / transporteur', 'TRS-', '', 4, 'JAMAIS'),
    ('CAF', 'Commande d\'achat fond de tasse', 'CAF-', 'AAAA', 5, 'ANNUELLE'),
    ('RCF', 'Réception fond de tasse', 'RCF-', 'AAAA', 5, 'ANNUELLE'),
    ('FAF', 'Facture d\'achat fond de tasse', 'FAF-', 'AAAA', 5, 'ANNUELLE'),
    ('OPY', 'Ordre de paiement', 'OPY-', 'AAAA', 5, 'ANNUELLE'), ('AVA', 'Avance', 'AVA-', 'AAAA', 4, 'ANNUELLE'),
    ('OFM', 'OF mélange', 'OFM-', '', 4, 'JAMAIS'), ('OFC', 'OF production', 'OFC-', '', 4, 'JAMAIS'),
    ('ESS', 'OF d\'essai', 'ESS-TSR-', '', 6, 'JAMAIS'),
    ('COLIS', 'Colis (n° chronologique de série)', '', 'AAAA', 6, 'ANNUELLE'),
    ('CQ', 'Ordre de contrôle qualité', 'CQ-', 'AAAA', 5, 'ANNUELLE'),
    ('RCD', 'Ordre de reconditionnement', 'RCD-', 'AAAA', 4, 'ANNUELLE'),
    ('CTV', 'Contrat de vente', 'CTV-', 'AAAA', 4, 'ANNUELLE'), ('SCT', 'Sous-contrat', 'SCT-', 'AAAA', 4, 'ANNUELLE'),
    ('VOY', 'Ordre de voyage', 'VOY-', 'AAAA', 4, 'ANNUELLE'),
    ('EQC', 'Équivalent conteneur / expédition', 'EXP-', 'AAAA', 4, 'ANNUELLE'),
    ('RCL', 'Réception de frais logistiques', 'RCL-', 'AAAA', 4, 'ANNUELLE'),
    ('CTL', 'Contrat logistique', 'CTL-', 'AAAA', 4, 'ANNUELLE'),
    ('FEX', 'Facture export', 'FEX-', 'AAAA', 4, 'ANNUELLE'),
    ('FF', 'Facture fournisseur', 'FF-', 'AAAA', 4, 'ANNUELLE'), ('FC', 'Facture client', 'FC-', 'AAAA', 4, 'ANNUELLE'), ('RGL', 'Règlement / encaissement', 'RGL-', 'AAAA', 5, 'ANNUELLE'),
    ('REG', 'Régularisation d\'arrêté', 'REG-', 'AAAA', 4, 'ANNUELLE'), ('PRV', 'Provision', 'PRV-', 'AAAA', 4, 'ANNUELLE'),
    ('DA', 'Demande d\'achat', 'DA-', 'AAAA', 4, 'ANNUELLE'), ('CDA', 'Commande d\'achat frais généraux', 'CDA-', 'AAAA', 4, 'ANNUELLE'),
    ('AVC', 'Avenant de commande d\'achat', 'AVC-', 'AAAA', 4, 'ANNUELLE'),
    ('RCP', 'Réception frais généraux', 'RCP-', 'AAAA', 4, 'ANNUELLE'), ('IMP', 'Dossier d\'import', 'IMP-', 'AAAA', 4, 'ANNUELLE'),
    ('TRF', 'Transfert de stock', 'TRF-', 'AAAA', 4, 'ANNUELLE'), ('BSM', 'Bon de sortie magasin', 'BSM-', 'AAAA', 4, 'ANNUELLE'),
    ('INV', 'Commande d\'inventaire', 'INV-', 'AAAA', 4, 'ANNUELLE'),
    ('REP', 'Répartition de charges indirectes', 'REP-', 'AAAA', 4, 'ANNUELLE'),
    ('BUD', 'Budget', 'BUD-', 'AAAA', 2, 'ANNUELLE'), ('CPX', 'Bon à budgétiser CAPEX', 'CPX-', 'AAAA', 4, 'ANNUELLE'),
    ('IMM', 'Fiche immobilisation', 'IMM-', '', 5, 'JAMAIS'), ('SOR', 'Sortie d\'immobilisation', 'SOR-', 'AAAA', 4, 'ANNUELLE'),
    ('DPI', 'Dépréciation d\'immobilisation', 'DPI-', 'AAAA', 4, 'ANNUELLE'),
    ('RVI', 'Réévaluation d\'immobilisation', 'RVI-', 'AAAA', 4, 'ANNUELLE'),
    ('INI', 'Inventaire physique des immobilisations', 'INI-', 'AAAA', 4, 'ANNUELLE'),
    ('DAI', 'Demande d\'annulation d\'immobilisation', 'DAI-', 'AAAA', 4, 'ANNUELLE'),
    ('MAT', 'Matricule salarié', 'MAT-', '', 4, 'JAMAIS'), ('NDF', 'Note de frais', 'NDF-', 'AAAA', 4, 'ANNUELLE'),
    ('RBF', 'Remboursement de notes de frais', 'RBF-', 'AAAA', 4, 'ANNUELLE'),
    ('CTT', 'Contrat de travail', 'CTT-', 'AAAA', 4, 'ANNUELLE'),
    ('ABS', 'Demande de congé ou d\'absence', 'ABS-', 'AAAA', 4, 'ANNUELLE'),
    ('BUL', 'Bulletin de paie', 'BUL-', 'AAAA', 5, 'ANNUELLE'),
    ('ACP', 'Acompte sur salaire', 'ACP-', 'AAAA', 4, 'ANNUELLE'),
    ('ODM', 'Ordre de mission', 'ODM-', 'AAAA', 4, 'ANNUELLE'),
    ('DPE', 'Demande de personnel', 'DPE-', 'AAAA', 4, 'ANNUELLE'),
    ('CAN', 'Candidature', 'CAN-', 'AAAA', 4, 'ANNUELLE'),
    ('SFO', 'Session de formation', 'SFO-', 'AAAA', 4, 'ANNUELLE'),
    ('ENT', 'Entretien de carrière', 'ENT-', 'AAAA', 4, 'ANNUELLE'),
    ('DI', 'Demande d\'intervention', 'DI-', 'AAAA', 4, 'ANNUELLE'), ('OT', 'Ordre de travail', 'OT-', 'AAAA', 4, 'ANNUELLE'),
    ('CTM', 'Contrat de maintenance', 'CTM-', 'AAAA', 4, 'ANNUELLE'),
    ('PLN', 'Plein de carburant', 'PLN-', 'AAAA', 5, 'ANNUELLE'), ('RCB', 'Relevé de carte carburant', 'RCB-', 'AAAA', 4, 'ANNUELLE'),
    ('AFF', 'Affectation de véhicule', 'AFF-', 'AAAA', 4, 'ANNUELLE'),
    ('AV', 'Facture d\'avoir', 'AV-', 'AAAA', 5, 'ANNUELLE'),
]
def _pdf(texte):
    """Un PDF d'une page portant une ligne de texte : justificatif factice du jeu de démonstration."""
    contenu = f'BT /F1 14 Tf 40 100 Td ({texte}) Tj ET'.encode('latin-1')
    objets = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
              b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 420 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
              b'<</Length %d>>stream\n' % len(contenu) + contenu + b'\nendstream',
              b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
    pdf, positions = b'%PDF-1.4\n', []
    for i, objet in enumerate(objets, start=1):
        positions.append(len(pdf))
        pdf += b'%d 0 obj' % i + objet + b'endobj\n'
    table = len(pdf)
    pdf += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objets) + 1) + b''.join(b'%010d 00000 n \n' % p for p in positions)
    return pdf + b'trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (len(objets) + 1, table)


ARTICLES = [('FDT', 'Fond de tasse', 'MP', 'LOT'), ('TSR', 'TSR — en attente de spécification', 'ENCOURS', 'SERIE'),
            ('TSR10', 'Caoutchouc de première qualité', 'PF', 'SERIE'), ('TSR20', 'Caoutchouc de seconde qualité', 'PF', 'SERIE'),
            ('OFFSPECS', 'Caoutchouc déclassé', 'DECLASSE', 'SERIE')]
COMPTES = [('321', 'Stock de fond de tasse'), ('322', 'Stock d\'intrants'), ('361', 'Stock de produits finis'),
           ('4011', 'Fournisseurs — planteurs et coopératives'), ('4081', 'Fournisseurs — factures non parvenues'),
           ('4091', 'Avances aux planteurs et coopératives'), ('4111', 'Clients'), ('521', 'Banque'),
           ('5215', 'Mobile money'), ('571', 'Caisse'), ('6021', 'Achats de fond de tasse'),
           ('6032', 'Variation des stocks de matières premières'),
           ('6181', 'Transports et frais sur ventes'), ('611', 'Transports sur achats'), ('7021', 'Ventes de produits finis — marché local'),
           ('7022', 'Ventes de produits finis — export'), ('4431', 'TVA facturée sur ventes'),
           ('331', 'Stock de matières consommables et pièces'), ('335', 'Stock d\'emballages'),
           ('6033', 'Variation des stocks d\'autres approvisionnements'), ('6041', 'Achats de matières consommables'),
           ('6042', 'Achats de pièces de rechange'), ('6043', 'Achats d\'emballages'), ('605', 'Autres achats non stockés'),
           ('624', 'Entretien, réparations et travaux'),
           ('4012', 'Fournisseurs de frais généraux'), ('4082', 'Charges à payer'), ('4086', 'Charges à payer sur abonnement'),
           ('4181', 'Clients — factures à établir'), ('4452', 'TVA récupérable sur achats'), ('476', 'Charges constatées d\'avance'),
           ('477', 'Produits constatés d\'avance'), ('5212', 'Banque — compte en devises (USD)'),
           ('191', 'Provisions pour risques et charges'), ('2021', 'Charges à répartir sur plusieurs exercices'),
           ('391', 'Dépréciation des stocks'), ('491', 'Dépréciation des comptes clients'),
           ('6588', 'Autres charges diverses — écarts défavorables sur achats'),
           ('7588', 'Autres produits divers — écarts favorables sur achats'), ('625', 'Primes d\'assurance'), ('676', 'Pertes de change'),
           ('6811', 'Dotations aux charges à répartir'), ('6911', 'Dotations aux provisions'),
           ('776', 'Gains de change'), ('791', 'Reprises de provisions'),
           ('7078', 'Retenues coopératives'), ('736', 'Variation des stocks de produits finis'),
           ('2411', 'Matériel et outillage industriel'), ('231', 'Bâtiments et installations'),
           ('239', 'Bâtiments et installations en cours'), ('2441', 'Matériel de bureau et informatique'),
           ('245', 'Matériel de transport'), ('2831', 'Amortissements des bâtiments et installations'),
           ('2841', 'Amortissements du matériel et outillage industriel'),
           ('2844', 'Amortissements du matériel de bureau et informatique'), ('2845', 'Amortissements du matériel de transport'),
           ('4451', 'TVA récupérable sur immobilisations'), ('481', 'Fournisseurs d\'investissements'),
           ('6813', 'Dotations aux amortissements des immobilisations corporelles'),
           ('812', 'Valeurs comptables des cessions d\'immobilisations'), ('822', 'Produits des cessions d\'immobilisations'),
           ('2931', 'Dépréciations des bâtiments et installations'),
           ('2941', 'Dépréciations du matériel et outillage industriel'),
           ('2944', 'Dépréciations du matériel de bureau et informatique'), ('2945', 'Dépréciations du matériel de transport'),
           ('6914', 'Dotations aux dépréciations des immobilisations corporelles'),
           ('7914', 'Reprises de dépréciations des immobilisations corporelles'), ('106', 'Écarts de réévaluation'),
           ('6053', 'Carburants et autres énergies'), ('6055', 'Fournitures de bureau non stockables'),
           ('6183', 'Déplacements du personnel'), ('6383', 'Réceptions et restauration'), ('6384', 'Missions — hébergement'),
           ('4286', 'Personnel — notes de frais à payer'),
           ('6611', 'Appointements, salaires et commissions'), ('6612', 'Primes et gratifications'), ('6613', 'Congés payés'),
           ('6631', 'Indemnités de logement'), ('6634', 'Indemnités de transport'),
           ('6641', 'Charges sociales sur rémunérations du personnel'), ('4211', 'Personnel — avances sur missions'),
           ('4212', 'Personnel — acomptes sur salaires'), ('422', 'Personnel — rémunérations dues'),
           ('427', 'Personnel — oppositions et saisies-arrêts'), ('4311', 'CNPS — prestations familiales'),
           ('4312', 'CNPS — accidents du travail'), ('4313', 'CNPS — retraite'),
           ('4472', 'État — impôt sur les salaires retenu à la source'), ('4428', 'FDFP — taxes sur les salaires'),
           ('6414', 'Taxe d\'apprentissage'), ('6415', 'Taxe de formation professionnelle continue')]
CATEGORIES_FRAIS = [  # code, libellé, compte de charge, TVA récupérable
    ('CARBURANT', 'Carburant', '6053', False), ('HEBERGEMENT', 'Hébergement', '6384', True),
    ('RESTAURATION', 'Restauration', '6383', False), ('FOURNITURES', 'Fournitures', '6055', True),
    ('TRANSPORT', 'Transport et péages', '6183', False),
]
CATEGORIES_IMMOBILISATIONS = [  # code, libellé, durée, immobilisation, en cours, amortissement, dotation, analytique, dépréciation
    ('BATIMENTS', 'Bâtiments et installations', 20, '231', '239', '2831', '6813', None, '2931'),
    ('MATERIEL', 'Matériel et outillage industriel', 10, '2411', None, '2841', '6813', 'PROD-U01', '2941'),
    ('TRANSPORT', 'Matériel de transport', 5, '245', None, '2845', '6813', None, '2945'),
    ('BUREAU', 'Matériel de bureau et informatique', 3, '2441', None, '2844', '6813', 'ADMIN', '2944'),
]
# Rubrique du compte de résultat de gestion de chaque compte de charge ou de produit (à défaut : frais administratifs).
ACTIVITES_COMPTES = {'6021': 'ACHAT_FDT', '6032': 'ACHAT_FDT', '7078': 'ACHAT_FDT', '6033': 'USINAGE', '6041': 'USINAGE', '6042': 'USINAGE',
                     '6043': 'USINAGE', '605': 'USINAGE', '624': 'USINAGE', '6813': 'USINAGE', '6914': 'USINAGE', '7914': 'USINAGE', '6181': 'MISE_A_FOB', '676': 'FRAIS_VENTE',
                     '776': 'FRAIS_VENTE', '7021': 'CA', '7022': 'CA', '736': 'STOCK_PF'}
TYPES_MAINTENANCE = [  # code, libellé, famille, déclencheur, objet (§ 10.2)
    ('SYSTEMATIQUE', 'Préventive systématique', 'PREVENTIF', 'CALENDRIER', 'Entretien planifié : graissage, vidange, remplacement d\'usure'),
    ('CONDITIONNELLE', 'Préventive conditionnelle', 'PREVENTIF', 'COMPTEUR', 'Intervention au seuil atteint (ex. révision toutes les 500 h)'),
    ('CORRECTIVE', 'Corrective', 'CORRECTIF', 'PANNE', 'Remise en état après arrêt ou dysfonctionnement'),
    ('AMELIORATIVE', 'Améliorative', 'AMELIORATIF', 'DECISION', 'Modification pour fiabiliser ou augmenter la performance'),
    ('REGLEMENTAIRE', 'Réglementaire', 'REGLEMENTAIRE', 'ECHEANCE', 'Contrôle obligatoire : appareils sous pression, levage, électricité'),
]
TYPES_DOCUMENTS = [  # code, libellé, véhicules concernés, à échéance, obligatoire (§ 11.4)
    ('CARTE_GRISE', 'Carte grise', 'ROUTIERS', False, True), ('ASSURANCE', 'Assurance', 'TOUS', True, True),
    ('VISITE_TECHNIQUE', 'Visite technique', 'ROUTIERS', True, True), ('VIGNETTE', 'Vignette', 'ROUTIERS', True, True),
    ('CARTE_TRANSPORT', 'Autorisation de transport', 'ROUTIERS', True, False),
    ('VGP', 'Vérification périodique des engins de levage', 'ENGINS', True, True),
]
CAUSES_DEFAILLANCE = [('USURE', 'Usure normale'), ('MECANIQUE', 'Casse ou défaut mécanique'), ('ELECTRIQUE', 'Défaut électrique'),
                      ('HYDRAULIQUE', 'Fuite ou défaut hydraulique ou pneumatique'), ('THERMIQUE', 'Surchauffe ou défaut de combustion'),
                      ('CORPS_ETRANGER', 'Corps étranger dans la matière'), ('UTILISATION', 'Mauvaise utilisation ou réglage'),
                      ('GRAISSAGE', 'Défaut de graissage ou d\'entretien'), ('AUTRE', 'Autre cause')]
CENTRES_COUT = [  # code, libellé, type, activité, centre de gestion, usine
    ('ACHSTK', 'Achats stockés', 'STOCK', '', None, None), ('STK-FDT', 'Stock de fond de tasse', 'STOCK', '', None, None),
    ('STK-PF', 'Stock de produits finis', 'STOCK', '', None, None),
    ('COLLECTE', 'Collecte et achat du fond de tasse', 'PRINCIPAL', 'ACHAT_FDT', None, None),
    ('PROD-U01', 'Production usine 1', 'PRINCIPAL', 'USINAGE', 'US1', 'U01'),
    ('MAINT-U01', 'Maintenance usine 1', 'PRINCIPAL', 'USINAGE', 'US1', 'U01'),
    ('EXPORT', 'Logistique export et mise à FOB', 'PRINCIPAL', 'MISE_A_FOB', None, None),
    ('COMMERCIAL', 'Frais commerciaux et financiers sur ventes', 'PRINCIPAL', 'FRAIS_VENTE', None, None),
    ('ADMIN', 'Administration et siège', 'PRINCIPAL', 'ADMINISTRATIF', None, None),
]
# Centre de coûts imputé d'office par une règle : (événement, côté) → centre. Les stocks attendent dans un centre de stock.
CENTRES_REGLES = {('RECEPTION_FDT', 'debit'): 'STK-FDT', ('PRIME_FDT', 'debit'): 'STK-FDT', ('CONSO_FDT', 'credit'): 'STK-FDT',
                  ('ENTREE_PF', 'debit'): 'STK-PF', ('SORTIE_PF', 'credit'): 'STK-PF', ('CHARGE_LOGISTIQUE', 'debit'): 'EXPORT'}
REGLES = [  # événement, journal, compte débité, compte crédité — None : déterminé ailleurs (voir core.models.SCHEMAS)
    ('AVANCE', 'TRE', '4091', None), ('AVANCE_NATURE', 'OD', '4091', '322'),
    ('RECEPTION_FDT', 'ACH', '321', '4081'), ('FACTURE_FDT', 'ACH', '4081', '4011'), ('PRIME_FDT', 'ACH', '321', '4011'),
    ('ACHAT_FDT', None, '6021', None),
    ('RECUP_AVANCE', 'ACH', '4011', '4091'), ('RETENUE', 'ACH', '4011', '7078'),
    ('REGLEMENT_VIREMENT', 'TRE', '4011', None), ('REGLEMENT_CHEQUE', 'TRE', '4011', None),
    ('REGLEMENT_CAISSE', 'TRE', '4011', None), ('REGLEMENT_MOBILE', 'TRE', '4011', None),
    ('RECEPTION_ACHAT', 'ACH', None, '4081'), ('SORTIE_MAGASIN', 'STK', None, None), ('ECART_INVENTAIRE', 'STK', None, None),
    ('REGULARISATION_STOCK', 'OD', None, None),
    ('CONSO_FDT', 'STK', '6032', '321'), ('ENTREE_PF', 'STK', '361', '736'), ('SORTIE_PF', 'STK', '736', '361'),
    ('FACTURE_VENTE', 'VTE', '4111', '7022'), ('FACTURE_CLIENT', 'VTE', '4111', '7021'),
    ('ENCAISSEMENT_CLIENT', 'TRE', None, None), ('CHARGE_LOGISTIQUE', 'ACH', '6181', '4081'),
    ('FACTURE_FOURNISSEUR', 'ACH', None, '4012'), ('ECART_ACHATS', None, '6588', '7588'),
    ('REGLEMENT_FOURNISSEUR', 'TRE', None, None), ('ECART_CHANGE', None, '676', '776'),
    ('REGUL_CCA', 'OD', '476', None), ('REGUL_PCA', 'OD', None, '477'), ('REGUL_CAP', 'OD', None, '4082'),
    ('REGUL_PAR', 'OD', '4181', None), ('ABONNEMENT', 'OD', None, '4086'), ('ETALEMENT', 'OD', None, '2021'),
    ('PROVISION_RISQUES', 'OD', '6911', '191'), ('PROVISION_STOCKS', 'OD', '6911', '391'),
    ('PROVISION_CREANCES', 'OD', '6911', '491'), ('REPRISE_RISQUES', 'OD', None, '791'),
    ('REPRISE_STOCKS', 'OD', None, '791'), ('REPRISE_CREANCES', 'OD', None, '791'),
    ('ACQUISITION_IMMOBILISATION', None, None, '481'), ('MISE_EN_SERVICE', 'OD', None, None),
    ('DOTATION_AMORTISSEMENT', 'OD', None, None), ('SORTIE_IMMOBILISATION', 'OD', '812', None),
    ('DEPRECIATION_IMMOBILISATION', 'OD', '6914', None), ('REPRISE_DEPRECIATION_IMMO', 'OD', None, '7914'),
    ('REEVALUATION_IMMOBILISATION', 'OD', None, '106'),
    ('CESSION_IMMOBILISATION', None, None, '822'),
    ('NOTE_DE_FRAIS', 'ACH', None, '4286'), ('REMBOURSEMENT_FRAIS', 'TRE', None, None),
    ('PAIE', 'PAI', None, '422'), ('PAIEMENT_SALAIRES', 'TRE', '422', None), ('ACOMPTE_SALAIRE', 'TRE', '4212', None),
    ('AVANCE_MISSION', 'TRE', '4211', None), ('DECOMPTE_MISSION', 'OD', '6384', '4211'), ('REGUL_MISSION', 'TRE', None, '4211'),
]
TVA_IMMOBILISATIONS = {'LOCAL': '4451'}          # compte de TVA récupérable sur immobilisations, par position fiscale
POSITIONS = [  # code, libellé, étranger, par défaut, taux achats, compte de TVA déductible, taux ventes, compte de TVA collectée
    ('LOCAL', 'Local — assujetti à la TVA', False, True, 18, '4452', 18, '4431'),
    ('LOCAL-EXO', 'Local — non assujetti ou exonéré', False, False, 0, None, 0, None),
    ('ETRANGER', 'Étranger — import et export', True, True, 0, None, 0, None),
]
# Grille standard, lue de façon cumulative : un colis qui ne tient pas le TSR10 est évalué en TSR20, sinon OFFSPECS.
GRILLE = {'TSR10': (1, {'p0': (30, None), 'pri': (50, None), 'imp': (None, D('0.10')), 'vm': (None, D('0.80')),
                        'azote': (None, D('0.60')), 'cendres': (None, D('0.75'))}),
          'TSR20': (2, {'p0': (30, None), 'pri': (40, None), 'imp': (None, D('0.20')), 'vm': (None, 1),
                        'azote': (None, D('0.90')), 'cendres': (None, 1)})}
STATUTS = {'TSR': ['En attente de spécification'], 'TSR10': ['Standard', 'Conti', 'Goodyear', 'BKT'], 'TSR20': ['TSR20'],
           'OFFSPECS': ['OFFSPECS']}
POSTES = {'CC01': ('Prélavage', D('0.20'), ['BAC à EAU 1', 'SLAB CUTTER 1', 'BAC à EAU 2', 'SLAB CUTTER 2']),
          'CC02': ('Zone humide', D('0.55'), ['BAC à EAU 4', 'SLAB CUTTER 3', 'BAC ROND', 'PRE-BREAKER', 'BAC PRE-BREAKER',
                                              'SHREDDER A GRANULER', 'CREPEUSE 3', 'SHREDDER INTERMEDIAIRE',
                                              'BAC SHREDDER INTERMEDIAIRE', 'CREPEUSE 8', 'SHREDDER FINAL (4)',
                                              'BAC SHREDDER FINAL']),
          'CC03': ('Zone sèche', D('0.80'), ['SECHOIR 1', 'SECHOIR 2', 'PRESSAGE ET HABILLAGE', 'DETECTION', 'CONDITIONNEMENT']),
          'CC04': ('Mise en moule', D('0.15'), [])}


class Command(BaseCommand):
    help = 'Crée le référentiel de base de l\'ERP KODE (et, avec --demo, des données de démonstration).'

    def add_arguments(self, parser):
        parser.add_argument('--demo', action='store_true', help='Ajoute utilisateurs, tiers et un scénario de démonstration.')

    @transaction.atomic
    def handle(self, *args, **options):
        self.referentiel()
        self.stdout.write(self.style.SUCCESS('Référentiel de base créé.'))
        if options['demo']:
            from achats.models import fournisseur_generique
            # Le référentiel crée lui-même le fournisseur générique des demandes d'achat : il ne compte pas ici.
            if Tiers.objects.exclude(pk=getattr(fournisseur_generique(), 'pk', None)).exists():
                self.stdout.write('Des tiers existent déjà : données de démonstration non rejouées.')
                return
            self.demo()

    def referentiel(self):
        from core.models import CategorieArticle, CentreCout, charger_devises, code_devise_societe, completer_referentiel
        charger_devises()
        devise = code_devise_societe()
        from production.models import CentreCharge, PosteCharge, SeuilGrade, StatutColis, TypeContaminant
        from ventes.models import Armateur
        for nom in ROLES:
            Group.objects.get_or_create(name=nom)
        # Circuits d'approbation des demandes : la Direction seule par défaut, à compléter dans le paramétrage.
        from core.models import CircuitApprobation, EtapeCircuit
        for code, _lib in CircuitApprobation.TYPES:
            circuit = CircuitApprobation.objects.get_or_create(code=code)[0]
            if not circuit.etapes.exists():
                EtapeCircuit.objects.create(circuit=circuit, rang=1, role=Group.objects.get(name=DG))
        for code, lib, prefixe, annee, longueur, raz in SOUCHES:
            Souche.objects.get_or_create(code=code, defaults=dict(libelle=lib, prefixe=prefixe, annee=annee,
                                                                  longueur=longueur, raz=raz))
        for cle, (lib, valeur) in PARAMS_DEFAUT.items():
            Parametre.objects.get_or_create(cle=cle, defaults=dict(libelle=lib, valeur=valeur))
        # M5-3 : le DUS se calcule sur le prix de référence CAF du mois (le taux en vigueur est conservé).
        Parametre.objects.filter(cle='TAUX_DUS').update(libelle=PARAMS_DEFAUT['TAUX_DUS'][0])
        # M5-1 : les anciens tarifs logistiques des paramètres deviennent des contrats à signer par la direction.
        from ventes.contrats import reprendre_anciens_tarifs
        repris = reprendre_anciens_tarifs()
        if repris:
            self.stdout.write(f'{len(repris)} contrat(s) logistique(s) repris des anciens tarifs, à signer par la '
                              f'direction : {", ".join(c.numero for c in repris)}.')
        # Fournisseur générique des demandes d'achat (M2-3) : support du besoin en amont de l'appel d'offres.
        from achats.models import DemandeAchat
        generique = Tiers.objects.get_or_create(type='FRAIS_GENERAUX', nom='Fournisseur à désigner (demande d\'achat)',
                                                defaults=dict(localite='—', devise=devise))[0]
        Parametre.objects.filter(cle='FOURNISSEUR_DEMANDE_ACHAT', valeur='').update(valeur=generique.code)
        DemandeAchat.objects.filter(fournisseur__isnull=True).update(fournisseur=generique)
        for code, lib, cat, suivi in ARTICLES:
            Article.objects.get_or_create(code=code, defaults=dict(designation=lib, categorie=cat, suivi=suivi))
        direction, _ = CentreGestion.objects.get_or_create(code='DIRECTION', defaults=dict(libelle='Direction générale', type='DIRECTION'))
        CentreGestion.objects.get_or_create(code='RH', defaults=dict(libelle='Ressources humaines', type='SIEGE'))
        for n in (1, 2):
            cg, _ = CentreGestion.objects.get_or_create(code=f'US{n}', defaults=dict(libelle=f'Usine {n}', type='USINE', parent=direction))
            usine, cree = Usine.objects.get_or_create(code=f'U0{n}', defaults=dict(libelle=f'Usine {n}', centre_gestion=cg))
            for type_, lib in (('MAGASIN', 'Magasin général'), ('FDT', 'Carreau fond de tasse'), ('ECART_DRC', 'Écart DRC'), ('PF', 'Magasin produit fini'),
                               ('QUARANTAINE', 'Quarantaine'), ('EXPEDITION', 'Dépôt d\'expédition')):
                Entrepot.objects.get_or_create(code=f'{usine.code}-{type_[:4]}', defaults=dict(
                    libelle=f'{lib} — {usine.libelle}', type=type_, usine=usine))
            if cree:
                for code, (lib, temps, postes) in POSTES.items():
                    cc = CentreCharge.objects.create(usine=usine, code=code, libelle=lib, cout_direct=6000, pct_indirect=15,
                                                     frais_generaux=500, temps_par_tonne=temps)
                    for i, p in enumerate(postes, start=1):
                        PosteCharge.objects.create(centre=cc, code=f'P{code}-{i:02d}', libelle=p, est_sechoir='SECHOIR' in p)
        Entrepot.objects.get_or_create(code='TERRE-PLEIN', defaults=dict(libelle='Parc terre-plein', type='TERRE_PLEIN'))
        Entrepot.objects.get_or_create(code='PORT', defaults=dict(libelle='Port d\'Abidjan', type='PORT'))
        for numero, lib in COMPTES:
            Compte.objects.get_or_create(numero=numero, defaults=dict(libelle=lib, activite=ACTIVITES_COMPTES.get(numero, '')))
        for code, lib in (('ACH', 'Achats'), ('VTE', 'Ventes'), ('TRE', 'Trésorerie'), ('STK', 'Stocks'), ('OD', 'Opérations diverses'),
                          ('PAI', 'Paie')):
            Journal.objects.get_or_create(code=code, defaults=dict(libelle=lib))
        for code, lib, type_, activite, cg, usine in CENTRES_COUT:
            centre, cree = CentreCout.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, type=type_, activite=activite, achats_stockes=code == 'ACHSTK',
                centre_gestion=CentreGestion.objects.filter(code=cg).first(), usine=Usine.objects.filter(code=usine).first()))
            if not cree and centre.type == 'PRINCIPAL' and not centre.activite:
                # Base antérieure au contrôle de gestion : le centre reçoit son type, son activité et son site.
                centre.type, centre.activite = type_, activite
                centre.usine = centre.usine or Usine.objects.filter(code=usine).first()
                centre.save()
        c = lambda n: Compte.objects.get(numero=n)          # noqa: E731
        for code, lib, type_, stock_, charge, centre in (
                ('PIECES', 'Pièces de rechange', 'STOCKABLE', '331', '6042', None),
                ('INTRANTS', 'Intrants chimiques', 'STOCKABLE', '331', '6041', None),
                ('EMBALLAGES', 'Emballages', 'STOCKABLE', '335', '6043', None),
                ('CONSO', 'Consommables non stockés', 'CONSOMMABLE', None, '605', 'ADMIN'),
                ('TRAVAUX', 'Maintenance et travaux', 'SERVICE', None, '624', 'MAINT-U01'),
                ('CARBURANT', 'Carburants et lubrifiants', 'STOCKABLE', '331', '6053', None),
                ('TRANSPORTS', 'Transports confiés (tournées de collecte)', 'SERVICE', None, '611', None),
                ('LOGISTIQUE', 'Frais logistiques export', 'SERVICE', None, '6181', 'EXPORT')):
            CategorieArticle.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, type_achat=type_, compte_stock=c(stock_) if stock_ else None, compte_charge=c(charge),
                compte_variation=c('6033') if stock_ else None, centre_cout=CentreCout.objects.filter(code=centre).first()))
        # Frais logistiques (M5-1) : les prestations commandées aux transporteurs et aux transitaires.
        from ventes.frais import ARTICLES as ARTICLES_LOGISTIQUES
        logistique = CategorieArticle.objects.get(code='LOGISTIQUE')
        for code, designation, unite in ARTICLES_LOGISTIQUES.values():
            Article.objects.get_or_create(code=code, defaults=dict(designation=designation, categorie='SERVICE',
                                                                   famille=logistique, unite=unite))
        from core.models import CompteTresorerie, FormatReleve
        standard, _ = FormatReleve.objects.get_or_create(nom='Standard — montant signé', defaults=dict(
            colonne_date=1, colonne_libelle=2, colonne_reference=3, mode_montant='UNIQUE', colonne_montant=4))
        FormatReleve.objects.get_or_create(nom='Standard — débit et crédit séparés', defaults=dict(
            colonne_date=1, colonne_libelle=2, colonne_reference=3, mode_montant='DEBIT_CREDIT', colonne_debit=4,
            colonne_credit=5))
        # Comptes locaux dans la devise de tenue ; le compte bancaire d'exploitation (521) se crée sous le code BQ-<devise>
        # tant qu'aucun compte de trésorerie ne porte le 521 (une base en XOF garde donc BQ-XOF).
        for code, lib, type_, num, devise_compte, mode in (
                ('CAISSE', 'Caisse principale', 'CAISSE', '571', devise, 'CAISSE'),
                (f'BQ-{devise}', 'Banque — compte d\'exploitation', 'BANQUE', '521', devise, 'VIREMENT'),
                ('BQ-USD', 'Banque — compte en devises', 'BANQUE', '5212', 'USD', ''),
                ('MOMO', 'Mobile money', 'MOBILE', '5215', devise, 'MOBILE')):
            if num == '521' and CompteTresorerie.objects.filter(compte__numero='521').exists():
                continue
            CompteTresorerie.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, type=type_, compte=c(num), devise=devise_compte, mode_defaut=mode,
                format_releve=None if type_ == 'CAISSE' else standard))
        for evt, journal, debit, credit in REGLES:
            RegleComptable.objects.get_or_create(evenement=evt, defaults=dict(
                journal=Journal.objects.get(code=journal) if journal else None,
                compte_debit=c(debit) if debit else None, compte_credit=c(credit) if credit else None))
        from gestion.models import Indicateur
        for code in Indicateur.DEFINITIONS:                      # l'écart budgétaire alerte au-delà de 2 % (§ 9.3)
            Indicateur.objects.get_or_create(code=code, defaults=dict(seuil=2 if code == 'ECART_BUDGET' else None))
        for (evt, cote), code in CENTRES_REGLES.items():         # sans écraser un centre choisi par l'entreprise
            RegleComptable.objects.filter(evenement=evt, **{f'centre_{cote}__isnull': True}).update(
                **{f'centre_{cote}': CentreCout.objects.get(code=code)})
        # Base antérieure aux positions fiscales : son taux de TVA général devient celui de la position locale.
        ancien_taux = Parametre.objects.filter(cle='TAUX_TVA').first()
        for code, lib, etranger, defaut, taux_achats, deductible, taux_ventes, collectee in POSITIONS:
            if ancien_taux and code == 'LOCAL':
                taux_achats = taux_ventes = D(ancien_taux.valeur.replace(',', '.'))
            PositionFiscale.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, etranger=etranger, par_defaut=defaut, taux_tva_achats=taux_achats, taux_tva_ventes=taux_ventes,
                compte_tva_deductible=c(deductible) if deductible else None,
                compte_tva_collectee=c(collectee) if collectee else None))
        if ancien_taux:
            ancien_taux.delete()
        for code, numero in TVA_IMMOBILISATIONS.items():         # sans écraser un compte choisi par l'entreprise
            PositionFiscale.objects.filter(code=code, compte_tva_immobilisations__isnull=True).update(
                compte_tva_immobilisations=c(numero))
        self.referentiel_rh()
        self.referentiel_paie()
        from frais.models import CategorieFrais
        for code, lib, charge, recuperable in CATEGORIES_FRAIS:
            CategorieFrais.objects.get_or_create(code=code, defaults=dict(libelle=lib, compte=c(charge),
                                                                          tva_recuperable=recuperable))
        from immobilisations.models import CategorieImmobilisation, Immobilisation
        for code, lib, duree, immobilisation, en_cours, amortissement, dotation, centre, depreciation in CATEGORIES_IMMOBILISATIONS:
            CategorieImmobilisation.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, methode='LINEAIRE', duree=duree, compte_immobilisation=c(immobilisation),
                compte_en_cours=c(en_cours) if en_cours else None, compte_amortissement=c(amortissement),
                compte_dotation=c(dotation), compte_depreciation=c(depreciation),
                centre_cout=CentreCout.objects.filter(code=centre).first()))
            # Base existante : le compte de dépréciation, nouveau, complète la catégorie là où il manque (§ 5.3.2).
            CategorieImmobilisation.objects.filter(code=code, compte_depreciation__isnull=True).update(
                compte_depreciation=c(depreciation))
        for categorie in CategorieImmobilisation.objects.filter(compte_depreciation__isnull=False):
            Immobilisation.objects.filter(categorie=categorie, compte_depreciation__isnull=True).update(
                compte_depreciation=categorie.compte_depreciation)
        for code, (ordre, seuils) in GRILLE.items():
            for test, (mini, maxi) in seuils.items():
                SeuilGrade.objects.get_or_create(article=Article.objects.get(code=code), test=test,
                                                 defaults=dict(ordre=ordre, minimum=mini, maximum=maxi))
        for code, libelles in STATUTS.items():
            article = Article.objects.get(code=code)
            for i, lib in enumerate(libelles + ['Points blancs', 'Contaminé', 'Humide', 'Autre']):
                StatutColis.objects.get_or_create(article=article, libelle=lib, defaults=dict(par_defaut=i == 0))
        for lib in ('Fibre polypropylène', 'Sable', 'Caillou', 'Bois', 'Feuille'):
            TypeContaminant.objects.get_or_create(libelle=lib)
        for nom, jours, bmc in (('MAERSK', 13, True), ('CMA CGM', 30, False), ('MSC', 30, False)):
            Armateur.objects.get_or_create(nom=nom, defaults=dict(jours_detention=jours, bmc_obligatoire=bmc))
        self.referentiel_maintenance()
        self.referentiel_parc()
        # Mise à jour d'une base existante : les codes de devise déjà employés rejoignent le référentiel (M6-1).
        completer_referentiel()

    def referentiel_parc(self):
        """Module 11 : le gasoil de la cuve et les documents réglementaires des véhicules et des engins (§ 11.4)."""
        from core.models import CategorieArticle
        from parc.models import TypeDocument
        if not Article.objects.filter(code='GASOIL').exists():
            Article.objects.create(code='GASOIL', designation='Gasoil', categorie='FG', unite='L',
                                   famille=CategorieArticle.objects.get(code='CARBURANT'))
        for code, libelle, concerne, a_echeance, obligatoire in TYPES_DOCUMENTS:
            TypeDocument.objects.get_or_create(code=code, defaults=dict(libelle=libelle, concerne=concerne, a_echeance=a_echeance,
                                                                        obligatoire=obligatoire))

    def referentiel_maintenance(self):
        """Module 10 : les cinq natures d'intervention (§ 10.2) et les causes de défaillance de l'analyse de fiabilité."""
        from maintenance.models import CauseDefaillance, TypeMaintenance
        for code, libelle, famille, declencheur, objet in TYPES_MAINTENANCE:
            TypeMaintenance.objects.get_or_create(code=code, defaults=dict(libelle=libelle, famille=famille, declencheur=declencheur,
                                                                           objet=objet))
        for code, libelle in CAUSES_DEFAILLANCE:
            CauseDefaillance.objects.get_or_create(code=code, defaults=dict(libelle=libelle))

    # ------------------------------------------------------------ Démonstration

    def demo(self):
        from planteurs import services as ps
        from planteurs.models import Avance, NatureRetenue, PrixApromac, TicketPesee, TypeAvance, TypePrime
        from production import services as prs
        from production.models import Colis, OFMelange, OFProduction, Panier, PosteCharge
        from ventes import services as vs
        from ventes.models import Armateur, ContratVente, Conteneur, EquivalentConteneur, LigneSousContrat, OrdreVoyage, SousContrat

        auj = timezone.localdate()
        debut = auj.replace(day=1)
        jour = lambda n: min(debut + timedelta(days=n), auj)          # noqa: E731
        mdp = 'kode2026'
        admin = User.objects.create_superuser('admin', password=mdp, first_name='Administrateur')
        admin.groups.add(Group.objects.get(name=ADMIN))
        for login, role, prenom in (('collecte', COLLECTE, 'Awa (collecte)'), ('production', PROD, 'Koffi (production)'),
                                    ('labo', LABO, 'Mariam (laboratoire)'), ('logistique', LOG, 'Serge (logistique export)'),
                                    ('magasin', MAG, 'Yao (magasin PF)'), ('compta', COMPTA, 'Fatou (comptabilité)'),
                                    ('dg', DG, 'Direction générale'), ('controle', CDG, 'Inès (contrôle de gestion)')):
            u = User.objects.create_user(login, password=mdp, first_name=prenom)
            u.groups.add(Group.objects.get(name=role))
            CentreGestion.objects.get(code='DIRECTION').utilisateurs.add(u)

        u1 = Usine.objects.get(code='U01')
        zones = {nom: ZoneCollecte.objects.create(code=nom.upper().replace('É', 'E'), libelle=f'Bassin d\'{nom}' if nom[0] == 'A'
                                                  else f'Bassin de {nom}') for nom in ('Aboisso', 'Bonoua', 'Adiaké')}
        for mois in (debut, (debut - timedelta(days=1)).replace(day=1)):
            PrixApromac.objects.create(mois=mois, prix_usine=350, prix_bord_champ=335)
        prefi = TypeAvance.objects.create(code='PREFI', libelle='Préfinancement de campagne', nature='NUMERAIRE', mode_recuperation='TAUX', taux=30)
        TypeAvance.objects.create(code='INTRANTS', libelle='Intrants (engrais, outillage)', nature='NATURE', mode_recuperation='ECHEANCIER', montant_echeance=50000)
        TypeAvance.objects.create(code='DEPANNAGE', libelle='Dépannage / urgence sociale', nature='PONCTUELLE', mode_recuperation='TOTAL', prioritaire=True)
        TypePrime.objects.create(code='KG5', libelle='Prime au kilogramme', forme='KG', montant_kg=5, date_debut=debut - timedelta(days=365))
        TypePrime.objects.create(code='PALIER20T', libelle='Prime mensuelle — palier 20 t', forme='MENSUELLE', seuil_kg=20000,
                                 montant_forfait=100000, date_debut=debut - timedelta(days=365))
        NatureRetenue.objects.create(code='COTIS', libelle='Cotisation coopérative', forfait=5000)

        def tiers(type_, nom, localite, mode='VIREMENT', coop=None, parcelles=(), **kw):
            t = Tiers.objects.create(type=type_, nom=nom, localite=localite, mode_reglement=mode, cooperative=coop,
                                     banque='SGCI' if mode == 'VIREMENT' else '',
                                     zone=zones.get(localite) if type_ in Tiers.APPORTEURS else None, **kw)
            if mode == 'VIREMENT' and not t.rib:
                t.rib = f'CI008 01010 {t.pk:012d} 42'
                t.save()
            for i, conforme in enumerate(parcelles, start=1):
                Parcelle.objects.create(tiers=t, reference=f'{t.code}-P{i}', latitude=D('5.4') + D(t.pk) / 100,
                                        longitude=D('-3.2') - D(i) / 50, superficie=D('4.5'), conforme_eudr=conforme)
            return t

        coop_a = tiers('COOPERATIVE', 'Coopérative SCOOPS Aboisso', 'Aboisso', parcelles=[True])
        coop_b = tiers('COOPERATIVE', 'Coopérative Hévéa Bonoua', 'Bonoua', mode='CHEQUE', parcelles=[True])
        p1 = tiers('PLANTEUR', 'Kouassi Yao Bernard', 'Aboisso', parcelles=[True, True])
        p2 = tiers('PLANTEUR', 'Traoré Mamadou', 'Adiaké', mode='MOBILE', numero_mobile='07 08 09 10 11', parcelles=[True])
        p3 = tiers('PLANTEUR', 'N\'Guessan Akissi', 'Bonoua', mode='CAISSE', parcelles=[False])
        tiers('PLANTEUR', 'Aka Jean-Marc', 'Aboisso', coop=coop_a, parcelles=[True])
        tiers('PLANTEUR', 'Kouamé Adjoua', 'Aboisso', coop=coop_a, parcelles=[True])
        transitaire = tiers('TRANSITAIRE', 'Bolloré Transit Abidjan', 'Abidjan')
        transporteur = tiers('TRANSITAIRE', 'Transports Koné & Fils', 'Abidjan')
        export = PositionFiscale.objects.get(code='ETRANGER')
        client = tiers('CLIENT', 'Continental Reifen GmbH', 'Hanovre, Allemagne', devise='EUR', incoterm='FOB',
                       position_fiscale=export, conditions_paiement='REMISE_DOC', adresse_livraison='Port de Hambourg', p0_min=30, pri_min=60,
                       imp_max=D('0.08'), vm_max=D('0.80'), azote_max=D('0.60'), cendres_max=D('0.75'),
                       documents_requis='Connaissement (BL)\nFacture commerciale\nListe de colisage\nCertificat d\'analyse\nCertificat d\'origine')
        tiers('CLIENT', 'Weber & Schaer Trading', 'Hambourg, Allemagne', devise='USD', incoterm='CFR',
              position_fiscale=export, conditions_paiement='PREFINANCEMENT', p0_min=30, pri_min=40,
              accepte_defaut_texture=True)
        # Client local : position fiscale locale par défaut (TVA collectée), acheteur de caoutchouc déclassé.
        tiers('CLIENT', 'Plastiques et Semelles du Sud', 'Abidjan — Yopougon', devise=code_devise_societe(), incoterm='',
              adresse_livraison='Zone industrielle de Yopougon', accepte_defaut_texture=True)

        avance = Avance.objects.create(tiers=p1, type=prefi, date=debut, montant=150000, motif='Préfinancement de campagne')
        ps.soumettre_avance(avance)
        ps.approuver_avance(avance, admin)
        a2 = Avance.objects.create(tiers=coop_b, type=prefi, date=debut, montant=400000, motif='Avance groupée')
        ps.soumettre_avance(a2)

        # Pesées : un premier fichier importé, un second laissé à l'utilisateur dans exemples/.
        an = f'{auj:%Y}'
        livraisons = [(1, p1, 'L1', 1200, 'Usine'), (2, coop_a, 'L1', 11800, 'Usine'), (3, p2, 'L1', 7400, 'Bord champ'),
                      (4, coop_a, 'L2', 12600, 'Usine'), (5, p1, 'L2', 8200, 'Usine'), (6, p2, 'L2', 6900, 'Usine'),
                      (8, coop_b, 'L3', 9800, 'Usine'), (9, p3, 'L3', 5300, 'Bord champ'), (10, coop_a, 'L3', 10400, 'Usine')]

        def fichier(lignes, prefixe):
            sortie = io.StringIO()
            w = csv.writer(sortie, delimiter=';')
            w.writerow(ps.COLONNES_IMPORT)
            for n, (j, t, lot, net, lieu) in enumerate(lignes, start=1):
                d = jour(j)
                w.writerow([f'P{prefixe}{n:03d}', f'{d:%d/%m/%Y}', '10:42', f'TK-{d:%y%m}-{prefixe}{n:03d}', f'{1000 + n} HK 01',
                            'FDT', 'Fond de tasse', net + 6200, 6200, net, net + 6200, 'Réception', 'Externe', t.code, t.nom,
                            'Usine 1', t.localite, '10:05', '', 'Peseur 1', 'U01', 'Usine 1', t.get_type_display(),
                            f'LOT-{an}-{d:%m}{lot[1:]:0>3}', '', '', lieu])
            w.writerow(['PX', f'{jour(2):%d/%m/%Y}', '11:00', 'TK-HORS-FDT', '9 ZZ 01', 'GASOIL', 'Gasoil', 9000, 4000, 5000, 9000,
                        'Réception', '', '', '', '', '', '', '', '', 'U01', 'Usine 1', '', '', '', '', ''])
            return sortie.getvalue()

        bilan = ps.importer_tickets(io.StringIO(fichier(livraisons, 'A')), 'pesees.csv', admin)
        assert not bilan['erreurs'], bilan['erreurs']
        exemples = Path(settings.BASE_DIR) / 'exemples'
        exemples.mkdir(exist_ok=True)
        (exemples / 'pesees_a_importer.csv').write_text(
            '﻿' + fichier([(max(auj.day - 2, 0), p1, 'L4', 6400, 'Usine'), (max(auj.day - 2, 0), coop_a, 'L4', 13200, 'Usine'),
                                (max(auj.day - 1, 0), p2, 'L4', 7100, 'Bord champ')], 'B'), encoding='utf-8')
        for t in TicketPesee.objects.order_by('date', 'id'):
            ps.controler_ticket(t)
            if t.lot.numero.endswith('003') and t.tiers_id == coop_a.id:
                continue                      # un ticket laissé « contrôlé »
            ps.valider_ticket(t, admin)
        ps.generer_receptions_factures(debut, min(jour(7), auj), min(jour(7), auj), admin)   # lots 1 et 2 ; le lot 3 reste à facturer

        # Production : un mélange des lots 1 et 2, un OF, 22 colis.
        from planteurs.models import LotFDT
        lot1, lot2 = LotFDT.objects.order_by('numero')[:2]
        melange = OFMelange.objects.create(usine=u1, date=jour(8))
        melange.lignes.create(lot=lot1, parts=1)
        melange.lignes.create(lot=lot2, parts=2)
        prs.lancer_melange(melange, admin)
        of = OFProduction.objects.create(usine=u1, date=jour(9), equipe='A', grade_vise=Article.objects.get(code='TSR10'))
        of.affectations.create(melange=melange, quantite_humide=48100)
        prs.lancer_of(of, admin)
        sechoirs = list(PosteCharge.objects.filter(est_sechoir=True, centre__usine=u1))
        for i in range(11):
            p = Panier.objects.create(of=of, numero_panier=f'{40 + i}', sechoir=sechoirs[i % 2], date_production=jour(9 + i // 4),
                                      heure_sortie=time(6 + i, 15), cycle_sechage=D('210'), nb_pains=72, nb_balles=72,
                                      temp_bruleur1=D('118.5'), temp_bruleur2=D('112'), temp_balles=D('58'))
            if i == 0:
                prs.envoyer_panier_controle(p)
                c = p.controles.get()
                c.p0, c.pri = D('38'), D('72')
                c.save()
                prs.saisir_controle_panier(c)
            prs.valider_panier(p)
        mesures = dict(p0=D('36'), pri=D('71'), ml=D('82'), imp=D('0.05'), vm=D('0.45'), azote=D('0.42'), cendres=D('0.40'))
        for n in range(22):
            p = next(p for p in of.paniers.all() if p.balles_restantes() >= 36)
            colis = prs.declarer_colis(of, [(p, 36)], p.date_production, 'POINTS_BLANCS' if n == 20 else '', admin)
            if n >= 21:
                continue                      # un colis laissé en attente de spécification
            for k, v in mesures.items():
                setattr(colis, k, v)
            if n in (17, 18):
                colis.pri, colis.imp = D('46'), D('0.15')      # TSR20
            if n == 19:
                colis.p0 = D('24')                              # OFFSPECS : bas P0
            colis.save()
            prs.valider_specification(colis, admin)

        # Vente : contrat approuvé, sous-contrat validé, conteneur pris, empotage en cours.
        contrat = ContratVente.objects.create(
            reference_client='CONTI-PO-48213', type='SPOT', client=client, grade=Article.objects.get(code='TSR10'),
            date=jour(5), embarquement_debut=auj + timedelta(days=10), embarquement_fin=auj + timedelta(days=40),
            usine=u1, emballage='PALETTE', eudr=True, poids=40320, prix_tonne=D('1720'))
        vs.soumettre_contrat(contrat, admin)
        vs.approuver_contrat(contrat, admin)
        sc = SousContrat.objects.create(
            date=jour(10), usine=u1, grade=contrat.grade, conditionnement='PALETTE', marquage='CONTI / TSR10 / ABJ',
            navire='MSC ADELAIDE', armateur=Armateur.objects.get(nom='MSC'), numero_voyage='AZ648R', booking='MSCU7741205',
            date_booking=jour(11), pays_destination='Allemagne', date_embarquement_prevue=auj + timedelta(days=18),
            banque_domiciliation='SGCI', transitaire=transitaire, shipper='KODE Caoutchouc SA, Abidjan',
            consignee='Continental Reifen GmbH, Hanovre', notify='Continental Reifen GmbH — logistics', phyto=True,
            taux_change=cours_demo(contrat.devise))
        LigneSousContrat.objects.create(sous_contrat=sc, contrat=contrat, quantite=20160)
        vs.soumettre_sous_contrat(sc, admin)
        vs.valider_sous_contrat(sc, admin)
        voyage = OrdreVoyage.objects.create(usine=u1, transporteur=transporteur, vehicule='Camion 4521 JK 01 / plateau', trajet='Abidjan — Usine 1',
                                            date=auj - timedelta(days=2), date_chargement=auj, parc_armateur='Parc MSC Vridi',
                                            parc_terre_plein='Terre-plein SEPBA', conducteur='Koné Ibrahim', permis='CI-88421 / E',
                                            date_prise=auj - timedelta(days=2))
        Conteneur.objects.create(voyage=voyage, sous_contrat=sc, numero_serie='MSCU4471203', plomb='PL-99812', tare=2200)
        # Contrats logistiques signés par la DG (M5-1) : leurs tarifs valident d'office les commandes d'appel.
        from ventes.contrats import signer_contrat
        from ventes.models import ContratLogistique, TarifLogistique
        from maintenance.models import ajouter_mois
        for prestataire, objet, tarifs in (
                (transporteur, 'Transport des conteneurs export : voyages, transferts au port et terre-plein',
                 (('VOYAGE_SIMPLE', 150000), ('VOYAGE_BITRAIN', 250000), ('TRANSFERT_PORT', 75000), ('FRANCHISE', 25000),
                  ('HORS_FRANCHISE', 5000))),
                (transitaire, 'Transit et formalités export', (('TRANSIT', 120000),))):
            # du 1er janvier (les événements passés de la démonstration) à douze mois devant soi
            contrat = ContratLogistique.objects.create(prestataire=prestataire, objet=objet, date_debut=auj.replace(month=1, day=1),
                                                       date_fin=ajouter_mois(auj, 12))
            TarifLogistique.objects.bulk_create([TarifLogistique(contrat=contrat, prestation=p, prix_unitaire=v) for p, v in tarifs])
            signer_contrat(contrat, User.objects.get(username='dg'))
        # DUS (M5-3) : prix de référence CAF des trois derniers mois, puis la déclaration d'exportation du sous-contrat.
        from ventes.models import PrixReferenceCAF
        mois = auj.replace(day=1)
        for prix in (1060, 1045, 1030):
            PrixReferenceCAF.objects.create(mois=mois, prix=prix, observation='Prix de référence publié pour le caoutchouc naturel')
            mois = (mois - timedelta(days=1)).replace(day=1)
        sc.numero_declaration, sc.date_declaration, sc.poids_declare = f'D-{auj.year}-0457', auj, 20160
        sc.save()
        vs.generer_dus(sc, admin)
        vs.affecter_conteneurs(voyage, admin)
        eq = EquivalentConteneur.objects.create(sous_contrat=sc, date=auj)
        vs.ajouter_colis(eq, [c.id for c in vs.colis_eligibles(eq)[:16]], admin)

        self.demo_achats(admin, mdp, transitaire, auj)
        self.demo_compta(admin, auj, exemples)
        self.demo_ventes_locales(admin, auj)
        self.demo_gestion(admin, auj, zones, exemples)
        self.demo_frais(admin, auj, mdp)
        self.demo_rh(admin, auj, mdp)
        self.demo_paie(admin, auj)
        self.demo_carriere(admin, auj)
        self.demo_maintenance(admin, mdp)
        self.demo_parc(mdp)
        self.demo_parc_missions()
        self.demo_corrections()
        self.stdout.write(self.style.SUCCESS(
            f'Données de démonstration créées. Comptes (mot de passe « {mdp} ») : admin, collecte, production, labo, '
            f'logistique, magasin, compta, dg, achats, magasinier, controle, rh, maintenance, technicien, parc, '
            f'borne (borne de pointage).\n'
            f'Fichier de pesées à importer : {exemples / "pesees_a_importer.csv"}\n'
            f'Fichier du parc à importer : {exemples / "parc_a_importer.xlsx"}'))

    def demo_parc(self, mdp):
        """Module 11 : la flotte de l'usine 1 — deux camions de collecte, un 4×4 de liaison et un chariot élévateur —, leurs
        documents, deux mois de pleins à la cuve et à la carte Petro Ivoire, le relevé du mois dernier rapproché et facturé,
        celui du mois en cours avec un plein oublié, la vidange du premier camion arrivée à échéance, une consommation en dérive,
        le second camion en panne et le 4×4 dont la visite technique est échue."""
        import io
        from achats import services as acs
        from achats.models import LigneSortie, SortieStock
        from compta import services as cs
        from core.ecrans import PARC
        from core.models import CategorieArticle, ZoneCollecte, mouvement
        from immobilisations.models import Immobilisation
        from maintenance import services as ms
        from maintenance.models import DemandeIntervention, PlanPreventif, TypeMaintenance
        from parc import services as ps
        from parc.models import DocumentVehicule, Plein, ReleveCarburant, TypeDocument, Vehicule
        gestionnaire = User.objects.create_user('parc', password=mdp, first_name='Mariam (gestionnaire de flotte)')
        gestionnaire.groups.add(Group.objects.get(name=PARC))
        CentreGestion.objects.get(code='DIRECTION').utilisateurs.add(gestionnaire)
        resp, compta = User.objects.get(username='maintenance'), User.objects.get(username='compta')
        auj, u1, magasin = timezone.localdate(), Usine.objects.get(code='U01'), Entrepot.objects.get(code='U01-MAGA')
        jour = lambda n: auj - timedelta(days=n)          # noqa: E731
        gasoil = Article.objects.get(code='GASOIL')
        mouvement(jour(75), gasoil, magasin, 9000, 5850000, 'STOCK-INIT', 'Cuve de gasoil de l\'usine — stock initial')
        pieces = CategorieArticle.objects.get(code='PIECES')
        pneu = Article.objects.create(code='PNEU-315', designation='Pneu 315/80 R22.5', categorie='FG', famille=pieces, unite='u')
        mouvement(jour(75), pneu, magasin, 8, 1440000, 'STOCK-INIT', 'Stock initial')
        # En inventaire permanent, le compte de stock porte la valeur des mouvements : la reprise du stock initial y entre
        # contre le compte d'attente de la reprise d'historique (M2-2, compte 331 aligné sur sa valeur de référence).
        ecrire('OD', jour(75), 'Reprise du stock initial du magasin', [('331', None, 7290000, 0), ('4711', None, 0, 7290000)],
               'STOCK-INIT')
        petro = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Petro Ivoire', localite='Abidjan, Plateau')
        zones = {z.code: z for z in ZoneCollecte.objects.all()}
        ibrahim, awa, lassina = (Tiers.objects.get(type='SALARIE', nom=n) for n in ('Ibrahim Sanogo', 'Awa Koné', 'Lassina Ouattara'))
        centre = lambda code: CentreCout.objects.get(code=code)          # noqa: E731
        CentreCout.objects.create(code='VH0002', libelle='Camion de collecte VH0002', type='INDIRECT', unite_oeuvre='km',
                                  zone=zones['BONOUA'])
        CentreCout.objects.create(code='VL0001', libelle='Véhicule de liaison VL0001', type='INDIRECT', unite_oeuvre='km')
        flotte = {}
        for code, champs in (
                ('4521 JK 01', dict(type='CAMION', categorie='COLLECTE', marque='Renault', modele='Kerax 380', annee=auj.year - 4,
                                    capacite=19, reservoir=300, consommation_reference=32, centre_cout=centre('VH0001'),
                                    zone=zones['ABOISSO'], criticite='CRITIQUE', conducteur=ibrahim, numero_chassis='VF622GVA000112233',
                                    immobilisation=Immobilisation.objects.filter(designation='Camion de collecte VH0001').first())),
                ('5120 KL 01', dict(type='CAMION', categorie='COLLECTE', marque='Mercedes-Benz', modele='Actros 1840', annee=auj.year - 7,
                                    capacite=18, reservoir=390, consommation_reference=34, centre_cout=centre('VH0002'),
                                    zone=zones['BONOUA'], criticite='CRITIQUE')),
                ('2210 GH 01', dict(type='4X4', categorie='LIAISON', marque='Toyota', modele='Hilux double cabine', annee=auj.year - 3,
                                    capacite=1, reservoir=80, consommation_reference=11, centre_cout=centre('VL0001'), conducteur=awa)),
                ('CHAR-02', dict(type='CHARIOT', categorie='MANUTENTION', compteur='HEURES', marque='Toyota', modele='8FD30',
                                 annee=auj.year - 1, capacite=3, reservoir=60, consommation_reference=4, centre_cout=centre('PROD-U01'),
                                 conducteur=lassina))):
            flotte[code] = Vehicule.objects.create(immatriculation=code, usine=u1, carburant=gasoil, **champs)
        camion, camion2, hilux, chariot = flotte.values()
        for vehicule, valeur in ((camion, 84000), (camion2, 132400), (hilux, 61200), (chariot, 1180)):
            ms.enregistrer_releve(vehicule.compteur_principal(), jour(62), valeur, gestionnaire)

        # Les documents réglementaires : la visite technique du 4×4 est échue, celle du premier camion et la vérification du
        # chariot sont à renouveler.
        def document(vehicule, code, echeance=None, montant=0, numero=''):
            type_ = TypeDocument.objects.get(code=code)
            debut = (echeance - timedelta(days=364)) if echeance else None
            DocumentVehicule.objects.create(vehicule=vehicule, type=type_, numero=numero, date_debut=debut, date_echeance=echeance,
                                            montant=montant, delivre_par={'ASSURANCE': 'NSIA Assurances', 'VGP': 'Bureau Veritas'}.get(code, ''))
        for vehicule, echeances in ((camion, {'ASSURANCE': (200, 1460000), 'VISITE_TECHNIQUE': (18, 45000), 'VIGNETTE': (120, 73000),
                                              'CARTE_TRANSPORT': (240, 60000)}),
                                    (camion2, {'ASSURANCE': (150, 1380000), 'VISITE_TECHNIQUE': (95, 45000), 'VIGNETTE': (120, 73000)}),
                                    (hilux, {'ASSURANCE': (90, 650000), 'VISITE_TECHNIQUE': (-6, 25000), 'VIGNETTE': (120, 40000)}),
                                    (chariot, {'ASSURANCE': (300, 240000), 'VGP': (12, 85000)})):
            if not vehicule.engin():
                document(vehicule, 'CARTE_GRISE', numero=f'CG-{vehicule.immatriculation.replace(" ", "")}')
            for code, (dans, montant) in echeances.items():
                document(vehicule, code, auj + timedelta(days=dans), montant)

        # Les plans d'entretien sur compteur (RG-11.1) : la vidange du premier camion approche.
        conditionnelle = TypeMaintenance.objects.get(code='CONDITIONNELLE')
        for vehicule, libelle, intervalle, seuil, avance, duree in (
                (camion, 'Vidange moteur, filtres à huile et à gasoil', 10000, 90000, 1000, 3),
                (camion, 'Permutation et contrôle des pneumatiques', 20000, 100000, 1000, 2),
                (camion2, 'Vidange moteur, filtres à huile et à gasoil', 10000, 140000, 1000, 3),
                (hilux, 'Révision constructeur', 10000, 70000, 500, 4),
                (chariot, 'Entretien périodique (500 heures)', 500, 1500, 50, 3)):
            PlanPreventif.objects.create(equipement=vehicule.equipement, libelle=libelle, type=conditionnelle, intervalle=intervalle,
                                         compteur=vehicule.compteur_principal(), prochain_seuil=seuil, avance=avance, duree_estimee=duree)

        # Deux mois de pleins : à la cuve de l'usine et à la carte Petro Ivoire ; le dernier plein du camion est en dérive.
        def plein(vehicule, n, compteur, litres, source='CUVE', prix=None, complet=True):
            p = Plein.objects.create(vehicule=vehicule, date=jour(n), compteur=compteur, quantite=litres, source=source, complet=complet,
                                     fournisseur=petro if source == 'CARTE' else None, carte=f'PI-{vehicule.pk:04d}' if source == 'CARTE' else '',
                                     prix_unitaire=prix, conducteur=vehicule.conducteur)
            ps.valider_plein(p, gestionnaire)
            return p
        km = 84000
        for i, (n, parcouru, litres) in enumerate(((60, 0, 150), (53, 800, 254), (46, 820, 262), (39, 760, 245), (32, 790, 250),
                                                   (25, 800, 258), (18, 810, 261), (11, 780, 250), (4, 650, 262))):
            km += parcouru
            plein(camion, n, km, litres, *(('CARTE', 715) if i % 2 == 0 else ('CUVE',)))
        km = 132400
        for n, parcouru, litres in ((58, 0, 200), (49, 900, 305), (40, 880, 300), (31, 910, 312), (22, 870, 296), (13, 900, 305)):
            km += parcouru
            plein(camion2, n, km, litres)
        km = 61200
        for n, parcouru, litres in ((61, 0, 60), (47, 640, 70), (33, 610, 66), (19, 655, 72), (5, 590, 64)):
            km += parcouru
            plein(hilux, n, km, litres, 'CARTE', 720)
        heures = 1180
        for n, travail, litres in ((60, 0, 40), (50, 11, 45), (40, 12, 47), (30, 11, 45), (20, 12, 49), (10, 11, 44), (2, 12, 48)):
            heures += travail
            plein(chariot, n, heures, litres)

        # Les pneumatiques avant du premier camion, sortis du magasin pour lui.
        bon = SortieStock.objects.create(date=jour(35), entrepot=magasin, centre_cout=camion.centre_cout, vehicule=camion,
                                         motif='Remplacement des pneumatiques avant')
        LigneSortie.objects.create(sortie=bon, article=pneu, quantite=2)
        acs.valider_sortie(bon, gestionnaire)

        # Le relevé de la carte du mois dernier, rapproché puis facturé ; celui du mois en cours, avec un plein oublié.
        def releve(reference, pleins, de_plus=()):
            r = ReleveCarburant.objects.create(fournisseur=petro, reference=reference, date=max([p.date for p in pleins] + [jour(1)]))
            lignes = [f'{p.date:%d/%m/%Y};{p.vehicule.immatriculation};{p.carte};{p.quantite};{p.montant}' for p in pleins] + list(de_plus)
            ps.importer_releve(r, io.StringIO('date;immatriculation;carte;litres;montant\n' + '\n'.join(lignes)), gestionnaire)
            ps.rapprocher(r, gestionnaire)
            return r
        ce_mois = auj.replace(day=1)
        a_la_carte = Plein.objects.filter(source='CARTE').order_by('date', 'id')
        precedent = [p for p in a_la_carte if (ce_mois - timedelta(days=1)).replace(day=1) <= p.date < ce_mois]
        if precedent:
            r = releve(f'PI-{precedent[0].date:%Y%m}', precedent)
            ps.facturer(r, compta)
            cs.valider_facture(r.facture, compta)
        releve(f'PI-{auj:%Y%m}', [p for p in a_la_carte if p.date >= ce_mois],
               [f'{jour(1):%d/%m/%Y};2210 GH 01;PI-{hilux.pk:04d};35;25200'])

        # Le second camion est en panne depuis hier : la panne signalée par le parc est prise en urgence par l'atelier.
        panne = DemandeIntervention.objects.create(equipement=camion2.equipement, date=timezone.now() - timedelta(hours=26),
                                                   emetteur=gestionnaire, urgence='URGENTE', arret=True,
                                                   symptome='L\'embrayage patine en charge sur la piste de Bonoua.')
        ms.accepter(panne, resp)

    def demo_parc_missions(self):
        """Module 11, deuxième livraison : les tournées du premier camion (l'une avec son ordre de mission et un accrochage,
        l'autre dont l'ordre reste à générer), le chariot en mission, les affectations de demain ; le contrat-cadre du Garage
        Moderne, où le second camion est en réparation et dont la facture du 4×4 est bloquée par un écart ; la tournée de
        Bonoua confiée à un transporteur, en appel d'offres."""
        from achats.models import Offre
        from compta import services as cs
        from core.models import CategorieArticle, ZoneCollecte
        from maintenance import contrats as ct
        from maintenance import services as ms
        from maintenance.models import CauseDefaillance, ContratMaintenance, OrdreTravail, TypeMaintenance
        from parc import affectations as pa
        from parc import prestations as pp
        from parc.models import Affectation, Incident, Vehicule
        gestionnaire, dg, compta = (User.objects.get(username=n) for n in ('parc', 'dg', 'compta'))
        maintenant = timezone.now()
        auj = timezone.localdate(maintenant)
        a = lambda jours, h, m=0: timezone.make_aware(datetime.combine(auj + timedelta(days=jours), time(h, m)))   # noqa: E731
        camion, camion2, hilux, chariot = (Vehicule.objects.get(immatriculation=i) for i in ('4521 JK 01', '5120 KL 01', '2210 GH 01', 'CHAR-02'))
        zones = {z.code: z for z in ZoneCollecte.objects.all()}
        centre = lambda code: CentreCout.objects.get(code=code)          # noqa: E731

        # Les tournées en propre du premier camion : avant-hier et hier, retour à l'usine le soir.
        def tournee(jours, depart, retour, km, **champs):
            aff = Affectation.objects.create(**{'type_mission': 'COLLECTE', 'vehicule': camion, 'conducteur': camion.conducteur,
                                                'depart_prevu': a(-jours, 6), 'retour_prevu': a(-jours, 17, 30), **champs})
            jour = f'{auj - timedelta(days=jours):%Y-%m-%d}'
            pa.demarrer(aff, gestionnaire, {'date': jour, 'heure': depart, 'km': km[0]})
            pa.terminer(aff, gestionnaire, {'date': jour, 'heure': retour, 'km': km[1]})
            return aff
        tournee(3, '06:10', '16:40', ('90210', '90302'), zone=zones['ABOISSO'], destination='Bassin d\'Aboisso — Ayamé',
                itineraire='Usine 1 — Aboisso — Ayamé — Usine 1')
        hier = tournee(1, '05:55', '17:20', ('90302', '90487'), zone=zones['ABOISSO'], destination='Bassin d\'Aboisso — Maféré',
                       itineraire='Usine 1 — Aboisso — Maféré — Usine 1')
        Incident.objects.create(affectation=hier, date=a(-1, 9, 40), nature='ACCIDENT', lieu='Carrefour de Maféré',
                                description='Accrochage avec un taxi-brousse : rétroviseur et aile avant droite enfoncée, sans blessé.',
                                tiers_implique='Taxi-brousse 3305 EF 01', declaration='NSIA-S-2026-114', cout_estime=120000)
        pa.generer_mission(hier, gestionnaire)

        # Le chariot manutentionne au port depuis une heure ; demain, le camion à Adiaké, le 4×4 au port (sa visite est échue).
        depuis = timezone.localtime(maintenant - timedelta(hours=1))
        port = Affectation.objects.create(type_mission='LIVRAISON', vehicule=chariot, conducteur=chariot.conducteur, destination='Magasin d\'expédition',
                                          itineraire='Usine 1 — magasin d\'expédition', depart_prevu=maintenant - timedelta(hours=1),
                                          retour_prevu=maintenant + timedelta(hours=5), beneficiaire=centre('PROD-U01'))
        pa.demarrer(port, gestionnaire, {'date': f'{depuis:%Y-%m-%d}', 'heure': f'{depuis:%H:%M}', 'km': '1249'})
        Affectation.objects.create(type_mission='COLLECTE', vehicule=camion, conducteur=camion.conducteur, zone=zones['ADIAKE'],
                                   beneficiaire=centre('COLLECTE'), destination='Bassin d\'Adiaké', depart_prevu=a(1, 6),
                                   retour_prevu=a(1, 18))
        Affectation.objects.create(type_mission='PORT', vehicule=hilux, conducteur=hilux.conducteur, beneficiaire=centre('EXPORT'),
                                   destination='Port d\'Abidjan — transitaire', itineraire='Usine 1 — Abidjan (Treichville) — Usine 1',
                                   depart_prevu=a(1, 7), retour_prevu=a(1, 15))

        # Le contrat-cadre du Garage Moderne couvre toute la flotte : le second camion y est en réparation, le 4×4 en revient
        # avec une facture au-delà du tarif, bloquée et signalée à l'acheteur.
        garage = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage Moderne de Treichville', localite='Abidjan, Treichville')
        reparation = Article.objects.create(code='PREST-GARAGE', designation='Réparation de véhicule en garage', categorie='SERVICE',
                                            famille=CategorieArticle.objects.get(code='TRAVAUX'), unite='u')
        cadre = ContratMaintenance.objects.create(prestataire=garage, objet='Entretien et réparation des véhicules et engins',
                                                  flotte=True, type='INTERVENTION', date_debut=auj.replace(month=1, day=1),
                                                  date_fin=auj.replace(month=12, day=31), article=reparation, prix_intervention=150000)
        ct.signer(cadre, dg)
        embrayage = OrdreTravail.objects.get(equipement=camion2.equipement, statut='PLANIFIE')
        pp.confier(embrayage, gestionnaire, {'contrat': cadre.pk})
        ms.demarrer(embrayage, gestionnaire)
        freins = OrdreTravail.objects.create(equipement=hilux.equipement, type=TypeMaintenance.objects.get(code='CORRECTIVE'),
                                             description='Plaquettes et disques de frein avant usés', date_prevue=auj)
        pp.confier(freins, gestionnaire, {'contrat': cadre.pk})
        ms.planifier(freins, gestionnaire)
        ms.demarrer(freins, gestionnaire)
        freins.cause, freins.remede = CauseDefaillance.objects.get(code='USURE'), 'Plaquettes et disques remplacés par le garage'
        freins.save()
        ms.terminer(freins, gestionnaire)
        ms.cloturer(freins, gestionnaire)
        freins.refresh_from_db()
        facture = cs.creer_facture(garage, f'GM-{auj:%Y}-0412', auj, [freins.commande.receptions.get().lignes.get().pk])
        facture.lignes.update(prix_unitaire=182000)          # les disques, en plus des plaquettes
        cs.valider_facture(facture, compta)

        # La tournée de Bonoua, faute du second camion, est confiée à un transporteur : deux offres en concurrence.
        konan = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Transports Konan', localite='Bonoua')
        trans = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Trans-Ivoire Logistique', localite='Abidjan, Yopougon')
        transport = Article.objects.create(code='TRANSPORT-COLLECTE', designation='Tournée de collecte confiée à un transporteur',
                                           categorie='SERVICE', famille=CategorieArticle.objects.get(code='TRANSPORTS'), unite='u')
        bonoua = Affectation.objects.create(mode='EXTERNE', type_mission='COLLECTE', zone=zones['BONOUA'], destination='Bassin de Bonoua',
                                            prestataire=konan, article=transport, cotation=250000, camion_externe='7714 FD 01',
                                            depart_prevu=a(1, 6), retour_prevu=a(1, 19))
        pp.commander(bonoua, gestionnaire)
        offre = Offre.objects.create(demande=bonoua.demande_achat(), fournisseur=trans, date=auj, reference='TIL-2026-88')
        from achats import services as acs
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=235000)

    def demo_maintenance(self, admin, mdp):
        """Module 10 : le parc de l'usine 1, ses plans préventifs, un mois d'interventions et la journée en cours — une
        presse à l'arrêt, un brûleur en attente de pièce, une amélioration à clôturer, une panne signalée à qualifier."""
        from core.ecrans import MAINT, RESP_MAINT
        from core.models import CategorieArticle
        from immobilisations.models import Immobilisation
        from maintenance import services as ms
        from maintenance.models import (CauseDefaillance, Compteur, DemandeIntervention, Equipement, OrdreTravail, PieceCritique,
                                        PieceOT, PiecePlan, PlanPreventif, Releve, Technicien, TempsPasse, TypeMaintenance)
        from production.models import CentreCharge, PosteCharge
        maintenant = timezone.now()
        auj = timezone.localdate(maintenant)
        a = lambda jours, h, m=0: timezone.make_aware(datetime.combine(auj - timedelta(days=jours), time(h, m)))   # noqa: E731
        comptes = {}
        for login, role, prenom in (('maintenance', RESP_MAINT, 'Didier (responsable maintenance)'),
                                    ('technicien', MAINT, 'Ali (technicien de maintenance)')):
            u = User.objects.create_user(login, password=mdp, first_name=prenom)
            u.groups.add(Group.objects.get(name=role))
            CentreGestion.objects.get(code='DIRECTION').utilisateurs.add(u)
            comptes[login] = u
        resp, tech, prod = comptes['maintenance'], comptes['technicien'], User.objects.get(username='production')
        didier = Technicien.objects.create(nom='Didier Yao', utilisateur=resp, specialite='Mécanique', taux_horaire=5000)
        ali = Technicien.objects.create(nom='Ali Konaté', utilisateur=tech, specialite='Électromécanique', taux_horaire=3500)
        bamba = Technicien.objects.create(nom='Bamba Soro', specialite='Électricité', taux_horaire=3000)
        u1, prod_u1, maint_u1 = Usine.objects.get(code='U01'), CentreCout.objects.get(code='PROD-U01'), CentreCout.objects.get(code='MAINT-U01')
        atelier = lambda code: CentreCharge.objects.get(usine=u1, code=code)          # noqa: E731
        poste = lambda code: PosteCharge.objects.get(centre__usine=u1, code=code)         # noqa: E731
        immo = lambda designation: Immobilisation.objects.filter(designation=designation).first()          # noqa: E731
        types = TypeMaintenance.objects.in_bulk(field_name='code')
        cause = lambda code: CauseDefaillance.objects.get(code=code)           # noqa: E731

        # Le parc : deux lignes et le groupe électrogène.
        ls1 = Equipement.objects.create(code='LS1', designation='Ligne de séchage et de pressage', niveau='LIGNE', usine=u1,
                                        atelier=atelier('CC03'), centre_cout=prod_u1)
        sechoir = Equipement.objects.get(code='SECH-01')          # né avec la fiche du séchoir 1 et son compteur (module 3)
        for champ, valeur in dict(parent=ls1, poste_charge=poste('PCC03-01'), criticite='CRITIQUE', marque='Rubbertec', modele='RT-2500',
                                  puissance='110 kW', capacite='2,5 t/h', annee_mise_en_service=auj.year - 6,
                                  numero_serie='RT25-1188').items():
            setattr(sechoir, champ, valeur)
        sechoir.save()
        bruleur = Equipement.objects.create(code='SECH-01-BRU', designation='Brûleur du séchoir 1', niveau='SOUS_ENSEMBLE', parent=sechoir,
                                            criticite='CRITIQUE', marque='Riello', puissance='450 kW')
        ventilateur = Equipement.objects.create(code='SECH-01-VEN', designation='Ventilateur de soufflage du séchoir 1',
                                                niveau='SOUS_ENSEMBLE', parent=sechoir, criticite='IMPORTANT', puissance='37 kW')
        Equipement.objects.create(code='SECH-02', designation='Séchoir 2', parent=ls1, poste_charge=poste('PCC03-02'), criticite='CRITIQUE',
                                  immobilisation=immo('Séchoir 2'), marque='Rubbertec', modele='RT-3000', annee_mise_en_service=auj.year - 1)
        presse = Equipement.objects.create(code='PRESSE-01', designation='Presse à balles', parent=ls1, poste_charge=poste('PCC03-03'),
                                           criticite='IMPORTANT', immobilisation=immo('Presse à balles'), puissance='22 kW',
                                           capacite='35 kg par balle')
        lh1 = Equipement.objects.create(code='LH1', designation='Ligne de granulation', niveau='LIGNE', usine=u1, atelier=atelier('CC02'),
                                        centre_cout=prod_u1)
        shredder = Equipement.objects.create(code='SHRED-01', designation='Shredder à granuler', parent=lh1, poste_charge=poste('PCC02-06'),
                                             criticite='CRITIQUE', puissance='75 kW')
        crepeuse = Equipement.objects.create(code='CREP-03', designation='Crêpeuse 3', parent=lh1, poste_charge=poste('PCC02-07'),
                                             criticite='IMPORTANT', puissance='55 kW')
        groupe = Equipement.objects.create(code='GE-01', designation='Groupe électrogène 250 kVA', usine=u1, centre_cout=maint_u1,
                                           criticite='CRITIQUE', immobilisation=immo('Groupe électrogène 250 kVA'), puissance='250 kVA')
        heures_sechoir = sechoir.compteurs.get(type='HEURES')          # relevé dès le module 3, qui l'amortit sur ses heures
        heures_sechoir.releves.filter(date__in=[auj - timedelta(days=jours) for jours, _ in RELEVES_SECHOIR]).update(saisi_par=tech)
        heures_groupe = Compteur.objects.create(equipement=groupe, type='HEURES')
        cycles_presse = Compteur.objects.create(equipement=presse, type='CYCLES')
        for compteur, releves in ((heures_groupe, ((40, 1180),)), (cycles_presse, ((3, 182400),))):
            for jours, valeur in releves:
                Releve.objects.create(compteur=compteur, date=auj - timedelta(days=jours), valeur=valeur, saisi_par=tech)

        # Les pièces : un joint de brûleur sans stock ; roulements et courroies reçus au magasin (module 2).
        joint = Article.objects.create(code='JOINT-BRU', designation='Joint de porte de brûleur', categorie='FG',
                                       famille=CategorieArticle.objects.get(code='PIECES'), unite='u', poids_unitaire=D('0.4'))
        roulement, courroie, couteau, tamis = (Article.objects.get(code=c) for c in ('ROUL-6308', 'COUR-B75', 'COUT-SHR', 'TAMIS-GR'))
        for article, minimum, reappro, equipements in ((roulement, 12, 24, [sechoir]), (courroie, 6, 20, [sechoir]),
                                                       (couteau, 8, 40, [shredder]), (tamis, 2, 6, [shredder]), (joint, 2, 4, [bruleur])):
            critique = PieceCritique.objects.create(article=article, usine=u1, stock_minimum=minimum, quantite_reappro=reappro)
            critique.equipements.set(equipements)

        # Les plans préventifs.
        graissage = PlanPreventif.objects.create(
            equipement=sechoir, libelle='Graissage des paliers et contrôle des courroies', type=types['SYSTEMATIQUE'], periodicite=1,
            unite_periode='MOIS', prochaine_echeance=auj - timedelta(days=21), duree_estimee=3,
            gamme='1. Consigner le séchoir (cadenas)\n2. Graisser les paliers du ventilateur et du convoyeur\n'
                  '3. Contrôler la tension et l\'usure des courroies\n4. Remettre en service et contrôler les vibrations')
        PiecePlan.objects.create(plan=graissage, article=courroie, quantite=2)
        PlanPreventif.objects.create(
            equipement=bruleur, libelle='Révision du brûleur : électrodes, gicleur, réglage de combustion', type=types['CONDITIONNELLE'],
            compteur=heures_sechoir, intervalle=1000, prochain_seuil=6400, duree_estimee=6,
            gamme='1. Démonter et nettoyer la tête de combustion\n2. Remplacer les électrodes et le gicleur\n3. Régler la combustion (analyse des fumées)')
        PlanPreventif.objects.create(
            equipement=groupe, libelle='Vidange, filtres à huile et à gazole', type=types['CONDITIONNELLE'], compteur=heures_groupe,
            intervalle=250, prochain_seuil=1250, duree_estimee=2, gamme='Vidange, remplacement des filtres, contrôle des niveaux')
        PlanPreventif.objects.create(
            equipement=presse, libelle='Contrôle réglementaire du circuit hydraulique sous pression', type=types['REGLEMENTAIRE'],
            periodicite=12, unite_periode='MOIS', prochaine_echeance=auj + timedelta(days=45), duree_estimee=4,
            gamme='Inspection par l\'organisme agréé : accumulateurs, flexibles, soupapes de sûreté')
        PlanPreventif.objects.create(
            equipement=shredder, libelle='Retournement et affûtage des couteaux', type=types['SYSTEMATIQUE'], periodicite=2,
            unite_periode='SEMAINES', prochaine_echeance=auj + timedelta(days=3), duree_estimee=2,
            gamme='Retourner les couteaux, affûter la face usée, contrôler l\'entrefer')

        def ot(equipement, type_, description, **champs):
            return OrdreTravail.objects.create(equipement=equipement, type=types[type_], description=description,
                                               priorite=ms.PRIORITE_DE[equipement.criticite], **champs)

        def realise(ordre, temps, cloture=None):
            for technicien, jour, heures in temps:
                TempsPasse.objects.create(ordre=ordre, technicien=technicien, date=jour, heures=heures)
            OrdreTravail.objects.filter(pk=ordre.pk).update(statut='CLOTURE', valide_par=resp, date_cloture=cloture or timezone.localdate(ordre.fin))

        # Le mois écoulé : le graissage du séchoir 1 et une panne de son brûleur.
        precedent = ot(sechoir, 'SYSTEMATIQUE', graissage.gamme, origine='PLAN', plan=graissage, duree_estimee=3, technicien=ali,
                       date=auj - timedelta(days=21), date_prevue=auj - timedelta(days=21), debut=a(21, 7), fin=a(21, 10), arret_prevu_debut=a(21, 7),
                       arret_prevu_fin=a(21, 10), arret_debut=a(21, 7), arret_fin=a(21, 10), observations='Courroies en bon état.')
        realise(precedent, [(ali, auj - timedelta(days=21), 3)])
        graissage.prochaine_echeance = graissage.suivante(auj - timedelta(days=21))
        graissage.save()
        panne = DemandeIntervention.objects.create(equipement=bruleur, date=a(20, 6, 40), emetteur=prod, urgence='URGENTE', arret=True,
                                                   symptome='Le brûleur du séchoir 1 se met en sécurité en cours de cycle.')
        ms.accepter(panne, resp)
        reparation = panne.ordre
        reparation.date = reparation.date_prevue = auj - timedelta(days=20)
        reparation.technicien, reparation.debut, reparation.fin, reparation.arret_fin = ali, a(20, 7), a(20, 10, 30), a(20, 10, 30)
        reparation.cause, reparation.remede = cause('THERMIQUE'), 'Électrodes d\'allumage remplacées, combustion réglée.'
        reparation.save()
        realise(reparation, [(ali, auj - timedelta(days=20), D('3.5'))], cloture=auj - timedelta(days=19))

        # Ce matin : le ventilateur réparé avec deux roulements sortis du magasin.
        vibrations = DemandeIntervention.objects.create(equipement=ventilateur, date=maintenant - timedelta(hours=5), emetteur=prod,
                                                        symptome='Vibrations anormales du ventilateur de soufflage.')
        ms.accepter(vibrations, resp)
        ventilation = vibrations.ordre
        ventilation.technicien, ventilation.date_prevue = ali, auj
        ventilation.arret_prevu_debut, ventilation.arret_prevu_fin = maintenant - timedelta(hours=4), maintenant - timedelta(hours=1)
        ventilation.save()
        PieceOT.objects.create(ordre=ventilation, article=roulement, quantite_prevue=2)
        ms.planifier(ventilation, resp)
        ventilation.debut = ventilation.arret_debut = maintenant - timedelta(hours=4)
        ventilation.save()
        ms.demarrer(ventilation, tech)
        ms.sortir_pieces(ventilation, tech)
        for technicien, heures in ((ali, 2), (bamba, 1)):
            TempsPasse.objects.create(ordre=ventilation, technicien=technicien, date=auj, heures=heures)
        ventilation.fin = ventilation.arret_fin = maintenant - timedelta(hours=1)
        ventilation.cause, ventilation.remede = cause('USURE'), 'Roulements du palier côté moteur remplacés, alignement contrôlé.'
        ventilation.save()
        ms.terminer(ventilation, tech)
        ms.cloturer(ventilation, resp)

        # En cours : la presse fuit, à l'arrêt depuis ce matin.
        fuite = DemandeIntervention.objects.create(equipement=presse, date=maintenant - timedelta(hours=2), emetteur=prod, urgence='URGENTE',
                                                   arret=True, symptome='Fuite d\'huile au vérin principal de la presse.')
        ms.accepter(fuite, resp)
        verin = fuite.ordre
        verin.technicien, verin.date_prevue, verin.duree_estimee = didier, auj, 3
        verin.save()
        ms.planifier(verin, resp)
        verin.debut = maintenant - timedelta(hours=1)
        verin.save()
        ms.demarrer(verin, resp)
        TempsPasse.objects.create(ordre=verin, technicien=didier, date=auj, heures=1)

        # En attente de pièce : le joint de porte du brûleur (demande d'achat émise).
        porte = ot(bruleur, 'CORRECTIVE', 'Remplacer le joint de la porte du brûleur : fuite de chaleur.', technicien=ali,
                   date_prevue=auj + timedelta(days=2), duree_estimee=D('1.5'))
        PieceOT.objects.create(ordre=porte, article=joint, quantite_prevue=1)
        ms.planifier(porte, resp)

        # À clôturer : l'amélioration du shredder.
        detecteur = ot(shredder, 'AMELIORATIVE', 'Poser un détecteur de métaux en amont du shredder.', technicien=bamba,
                       date_prevue=auj - timedelta(days=1), duree_estimee=5)
        ms.planifier(detecteur, resp)
        detecteur.debut = a(1, 8)
        detecteur.save()
        ms.demarrer(detecteur, tech)
        TempsPasse.objects.create(ordre=detecteur, technicien=bamba, date=auj - timedelta(days=1), heures=5)
        detecteur.fin = a(1, 13)
        detecteur.save()
        ms.terminer(detecteur, tech)

        # Le relevé du groupe électrogène franchit le seuil de sa vidange ; les plans échus génèrent leurs OT.
        ms.enregistrer_releve(heures_groupe, auj, 1260, tech)
        ms.generer_ot_preventifs(resp)
        prochain = graissage.ordres.get(statut='A_PLANIFIER')
        prochain.technicien = ali
        prochain.arret_prevu_debut = timezone.make_aware(datetime.combine(prochain.date_prevue, time(6)))
        prochain.arret_prevu_fin = timezone.make_aware(datetime.combine(prochain.date_prevue, time(9)))
        prochain.save()
        ms.planifier(prochain, resp)

        # Une panne signalée ce matin par la production, à qualifier.
        DemandeIntervention.objects.create(equipement=crepeuse, date=maintenant - timedelta(minutes=30), emetteur=prod,
                                           symptome='Cliquetis au démarrage de la crêpeuse 3.')
        self.demo_sous_traitance(auj, a, ot, realise, cause, resp, tech, ls1, groupe)

    def demo_sous_traitance(self, auj, a, ot, realise, cause, resp, tech, ls1, groupe):
        """Module 10, prestataires externes (§ 10.6, RG-10.3) : un contrat à l'intervention pour la ligne de séchage, dont la
        prochaine visite est à commander et dont une prestation clôturée attend la validation de l'écart de sa facture ; un
        forfait pour le groupe électrogène, facturé le mois dernier ; un rebobinage mis en concurrence."""
        from achats import services as acs
        from compta import services as cs
        from core.models import CategorieArticle
        from maintenance import contrats as ct
        from maintenance import services as ms
        from maintenance.models import ContratMaintenance, Equipement, OrdreTravail, ajouter_mois
        achats, dg, compta = (User.objects.get(username=nom) for nom in ('achats', 'dg', 'compta'))
        travaux = CategorieArticle.objects.get(code='TRAVAUX')
        prestataire = lambda nom, localite: Tiers.objects.create(type='FRAIS_GENERAUX', nom=nom, localite=localite)   # noqa: E731
        thermo = prestataire('Thermo Services CI', 'Abidjan, zone industrielle de Yopougon')
        energie = prestataire('Énergie Services Côte d\'Ivoire', 'Abidjan, Vridi')
        bobinage = prestataire('Électro Bobinage Abidjan', 'Abidjan, Koumassi')
        service = lambda code, designation: Article.objects.create(code=code, designation=designation, categorie='SERVICE',   # noqa: E731
                                                                   famille=travaux, unite='u')
        intervention = service('PREST-SECH', 'Intervention de maintenance sur séchoir')
        entretien = service('FORF-GE', 'Forfait d\'entretien du groupe électrogène')
        rebobinage = service('PREST-BOB', 'Rebobinage de moteur électrique')
        debut, fin = date(auj.year - 1, auj.month, 1), date(auj.year + 1, auj.month, 1) - timedelta(days=1)
        sechage = ContratMaintenance.objects.create(
            prestataire=thermo, objet='Maintenance des séchoirs et de leurs brûleurs', equipement=ls1, type='INTERVENTION',
            date_debut=debut, date_fin=fin, article=intervention, prix_intervention=450000, periodicite_visites=3, unite_visites='MOIS',
            prochaine_visite=auj + timedelta(days=10))
        forfait = ContratMaintenance.objects.create(
            prestataire=energie, objet='Entretien et dépannage du groupe électrogène 250 kVA', equipement=groupe, type='FORFAIT',
            date_debut=debut, date_fin=fin, article=entretien, montant_forfait=300000, facturation='MENSUELLE')
        for contrat in (sechage, forfait):
            ct.signer(contrat, dg)

        # Sous contrat : la vanne gaz du séchoir 2, commandée, réalisée il y a huit jours et clôturée ce matin — sa facture
        # dépasse le tarif du contrat et attend le responsable maintenance.
        vanne = ot(Equipement.objects.get(code='SECH-02'), 'CORRECTIVE', 'Remplacer la vanne gaz du brûleur du séchoir 2.',
                   date_prevue=auj - timedelta(days=8), duree_estimee=6)
        ct.externaliser(vanne, resp, {'contrat': sechage.pk})
        acs.approuver_demande(vanne.demandes_achat.get(), achats)
        vanne.refresh_from_db()
        acs.soumettre_commande(vanne.commande)
        acs.valider_commande(vanne.commande, dg)
        ms.planifier(vanne, resp)
        vanne.debut = vanne.arret_debut = a(8, 7)
        vanne.save()
        ms.demarrer(vanne, tech)
        vanne.fin = vanne.arret_fin = a(8, 13)
        vanne.cause, vanne.remede = cause('THERMIQUE'), 'Vanne gaz remplacée par Thermo Services, combustion réglée.'
        vanne.save()
        ms.terminer(vanne, tech)
        ms.cloturer(vanne, resp)
        facture = cs.creer_facture(thermo, f'TS-{auj.year}-0418', auj, [vanne.commande.receptions.get().lignes.get().pk])
        facture.lignes.update(prix_unitaire=495000)                       # 10 % au-dessus du tarif : pièce d'usure en plus
        cs.valider_facture(facture, compta)

        # Sans contrat : le rebobinage du moteur de la presse, demandé aux achats pour un appel d'offres.
        moteur = ot(Equipement.objects.get(code='PRESSE-01'), 'CORRECTIVE', 'Rebobiner le moteur principal de la presse à balles.',
                    duree_estimee=8)
        ct.externaliser(moteur, resp, {'article': rebobinage.pk, 'prestataire': bobinage.pk})

        # Au forfait : le dépannage du mois dernier justifie la facture du mois, la vidange à venir est confiée au prestataire.
        mois_dernier = ajouter_mois(auj.replace(day=1), -1)
        dix = lambda h: timezone.make_aware(datetime.combine(mois_dernier + timedelta(days=9), time(h)))    # noqa: E731
        demarreur = ot(groupe, 'CORRECTIVE', 'Le groupe ne démarre plus : dépannage par le prestataire.', externe=True, contrat=forfait,
                       prestataire=energie, date_prevue=mois_dernier + timedelta(days=9), debut=dix(8), fin=dix(11), arret_debut=dix(7),
                       arret_fin=dix(11), cause=cause('ELECTRIQUE'), remede='Démarreur remplacé par Énergie Services.')
        realise(demarreur, [], cloture=mois_dernier + timedelta(days=9))
        ct.facturer_forfait(forfait, compta, {'reference': f'ES-{mois_dernier:%Y%m}', 'date': f'{auj.replace(day=1) - timedelta(days=1):%Y-%m-%d}',
                                              'periode': f'{mois_dernier:%Y-%m}', 'montant': '300000'})
        cs.valider_facture(forfait.lignes_facture.get().facture, compta)
        vidange = OrdreTravail.objects.get(equipement=groupe, statut='A_PLANIFIER')
        ct.externaliser(vidange, resp, {'contrat': forfait.pk})

    def referentiel_rh(self):
        """Module 7 : catégories professionnelles (période d'essai maximale, RG-7.7) et horaires théoriques de départ."""
        from rh.models import CategoriePro, Horaire, PlageHoraire
        for code, lib, essai in (('EMPLOYE', 'Employés', 1), ('MAITRISE', 'Techniciens et agents de maîtrise', 2),
                                 ('CADRE_SUP', 'Cadres supérieurs', 6)):
            CategoriePro.objects.get_or_create(code=code, defaults=dict(libelle=lib, essai_max_mois=essai))
        for code, lib, jours, debut, fin, pause in (
                ('JOURNEE', 'Journée — 7 h 30 à 16 h 30', range(5), time(7, 30), time(16, 30), 60),
                ('EQUIPE-A', 'Équipe du matin — 6 h à 14 h', range(6), time(6, 0), time(14, 0), 30),
                ('EQUIPE-B', 'Équipe de l\'après-midi — 14 h à 22 h', range(6), time(14, 0), time(22, 0), 30),
                ('EQUIPE-C', 'Équipe de nuit — 22 h à 6 h', range(6), time(22, 0), time(6, 0), 30)):
            horaire, cree = Horaire.objects.get_or_create(code=code, defaults=dict(libelle=lib))
            if cree:
                PlageHoraire.objects.bulk_create([PlageHoraire(horaire=horaire, jour=j, debut=debut, fin=fin, pause=pause)
                                                  for j in jours])
        self.referentiel_absences()
        from rh.models import EtapeRecrutement
        for ordre, libelle in enumerate(('Nouvelle candidature', 'Présélection', 'Entretien', 'Test ou mise en situation',
                                         'Proposition'), start=1):
            EtapeRecrutement.objects.get_or_create(ordre=ordre * 10, defaults=dict(libelle=libelle, proposition=libelle == 'Proposition'))
        from rh.models import NiveauCompetence
        for rang, libelle in ((1, 'Notions'), (2, 'Pratique'), (3, 'Maîtrise'), (4, 'Expertise')):
            NiveauCompetence.objects.get_or_create(rang=rang, defaults=dict(libelle=libelle))

    def referentiel_paie(self):
        """§ 7.3 : rubriques de paie et leurs versions en vigueur au 1er janvier 2024, structures des contrats au mois et à
        l'heure, barème de l'ITS et réduction pour charges de famille. Taux, plafonds, formules et comptes se modifient
        dans le paramétrage ; un changement se saisit comme une nouvelle version datée (RG-7.4)."""
        from rh.models import BaremeImpot, ReductionFamille, RubriquePaie, StructurePaie, TrancheImpot, VersionRubrique
        c = lambda n: Compte.objects.get(numero=n) if n else None        # noqa: E731
        effet = date(2024, 1, 1)
        anciennete = '0 if ANCIENNETE_ANNEES < 2 else SALAIRE_MENSUEL * PRORATA * min(ANCIENNETE_ANNEES, 25) / 100'
        rubriques = [  # code, libellé, nature, catégorie, séquence, cotisable, imposable, débit, crédit, par salarié, calcul
            ('SAL_BASE', 'Salaire de base', 'GAIN', 'BASE', 10, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='SALAIRE_MENSUEL * PRORATA')),
            ('SAL_HEURES', 'Salaire des heures travaillées', 'GAIN', 'BASE', 11, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='TAUX_HORAIRE * (HEURES_NORMALES + HEURES_MISSION)')),
            ('ABS_CONGES', 'Absence pour congés payés', 'GAIN', 'BASE', 12, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='0 - SALAIRE_MENSUEL * PART_CONGES')),
            ('IND_CONGES', 'Indemnité de congés payés', 'GAIN', 'BASE', 13, True, True, '6613', None, False,
             dict(mode='FORMULE', formule='SALAIRE_MENSUEL * PART_CONGES')),
            ('ABSENCES', 'Absences non rémunérées', 'GAIN', 'BASE', 14, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='0 - SALAIRE_MENSUEL * PART_NON_PAYEE')),
            ('ABS_PAYEES', 'Congés et absences rémunérés', 'GAIN', 'BASE', 15, True, True, '6613', None, False,
             dict(mode='FORMULE', formule='TAUX_HORAIRE * HEURES_ABSENCE_PAYEES')),
            ('FERIES', 'Jours fériés chômés payés', 'GAIN', 'BASE', 16, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='TAUX_HORAIRE * HEURES_FERIEES')),
            ('RAPPEL', 'Rappel ou reprise de salaire', 'GAIN', 'BASE', 18, True, True, '6611', None, False, dict(mode='SAISIE')),
            ('HS_15', 'Heures supplémentaires majorées de 15 %', 'GAIN', 'INDEMNITE', 20, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='TAUX_HORAIRE * HS_RANG1 * 1.15')),
            ('HS_50', 'Heures supplémentaires majorées de 50 %', 'GAIN', 'INDEMNITE', 21, True, True, '6611', None, False,
             dict(mode='FORMULE', formule='TAUX_HORAIRE * HS_RANG2 * 1.5')),
            ('HS_75', 'Heures des jours de repos et fériés, majorées de 75 %', 'GAIN', 'INDEMNITE', 22, True, True, '6611', None,
             False, dict(mode='FORMULE', formule='TAUX_HORAIRE * HS_REPOS * 1.75')),
            ('PRIM_ANCIENNETE', 'Prime d\'ancienneté', 'GAIN', 'INDEMNITE', 30, True, True, '6612', None, False,
             dict(mode='FORMULE', formule=anciennete)),
            ('PRIM_LOGEMENT', 'Indemnité de logement', 'GAIN', 'INDEMNITE', 32, True, True, '6631', None, False, dict(mode='SAISIE')),
            ('PRIM_RENDEMENT', 'Prime de rendement', 'GAIN', 'INDEMNITE', 33, True, True, '6612', None, False, dict(mode='SAISIE')),
            ('PRIM_EXCEPT', 'Prime exceptionnelle', 'GAIN', 'INDEMNITE', 34, True, True, '6612', None, False, dict(mode='SAISIE')),
            ('PRIM_TRANSPORT', 'Indemnité de transport', 'GAIN', 'INDEMNITE', 36, False, False, '6634', None, False,
             dict(mode='FIXE', montant=30000)),
            ('IND_CONGES_DUS', 'Indemnité compensatrice de congés payés', 'GAIN', 'INDEMNITE', 38, True, True, '6613', None, False,
             dict(mode='FORMULE', formule='JOURS_CONGES_DUS * SALAIRE_JOURNALIER')),
            ('IND_MISSION', 'Complément d\'indemnités de mission', 'GAIN', 'INDEMNITE', 39, False, False, '4211', None, True,
             dict(mode='SAISIE')),
            ('CNPS_RETRAITE', 'CNPS — retraite, part salariale', 'RETENUE', 'COTISATION_SALARIALE', 50, False, False, None, '4313',
             False, dict(mode='POURCENTAGE', taux=D('6.3'), base='BRUT_COTISABLE', plafond=1647315)),
            ('ITS', 'Impôt sur les traitements et salaires', 'RETENUE', 'IMPOT', 60, False, False, None, '4472', False,
             dict(mode='FORMULE', formule='max(arrondi(ITS(NET_IMPOSABLE)) - RICF(PARTS), 0)')),
            ('ACOMPTE', 'Acompte sur salaire', 'RETENUE', 'AUTRE_RETENUE', 70, False, False, None, '4212', True, dict(mode='SAISIE')),
            ('RET_MISSION', 'Trop-perçu d\'avance de mission', 'RETENUE', 'AUTRE_RETENUE', 71, False, False, None, '4211', True,
             dict(mode='SAISIE')),
            ('SAISIE_ARRET', 'Saisie-arrêt ou cession de salaire', 'RETENUE', 'AUTRE_RETENUE', 72, False, False, None, '427', False,
             dict(mode='SAISIE')),
            ('CNPS_RETRAITE_PAT', 'CNPS — retraite, part patronale', 'PATRONALE', 'COTISATION_PATRONALE', 80, False, False, '6641',
             '4313', False, dict(mode='POURCENTAGE', taux=D('7.7'), base='BRUT_COTISABLE', plafond=1647315)),
            ('CNPS_PF', 'CNPS — prestations familiales', 'PATRONALE', 'COTISATION_PATRONALE', 81, False, False, '6641', '4311',
             False, dict(mode='POURCENTAGE', taux=D('5'), base='BRUT_COTISABLE', plafond=70000)),
            ('CNPS_AT', 'CNPS — accidents du travail', 'PATRONALE', 'COTISATION_PATRONALE', 82, False, False, '6641', '4312',
             False, dict(mode='POURCENTAGE', taux=D('2'), base='BRUT_COTISABLE', plafond=70000)),
            # § 7.6.1 : les deux taxes versées au FDFP, assises sur la masse salariale imposable.
            ('FDFP_TA', 'FDFP — taxe d\'apprentissage', 'PATRONALE', 'COTISATION_PATRONALE', 85, False, False, '6414', '4428',
             False, dict(mode='POURCENTAGE', taux=D('0.4'), base='BRUT_IMPOSABLE')),
            ('FDFP_FPC', 'FDFP — taxe de formation professionnelle continue', 'PATRONALE', 'COTISATION_PATRONALE', 86, False, False,
             '6415', '4428', False, dict(mode='POURCENTAGE', taux=D('1.2'), base='BRUT_IMPOSABLE')),
        ]
        for code, lib, nature, categorie, sequence, cotisable, imposable, debit, credit, par_salarie, calcul in rubriques:
            rubrique, creee = RubriquePaie.objects.get_or_create(code=code, defaults=dict(
                libelle=lib, nature=nature, categorie=categorie, sequence=sequence, soumis_cotisations=cotisable,
                soumis_impot=imposable, compte_charge=c(debit), compte_tiers=c(credit), par_salarie=par_salarie))
            if creee:
                VersionRubrique.objects.create(rubrique=rubrique, date_effet=effet, **calcul)
        socle = ['RAPPEL', 'HS_15', 'HS_50', 'HS_75', 'PRIM_ANCIENNETE', 'PRIM_LOGEMENT', 'PRIM_RENDEMENT', 'PRIM_EXCEPT', 'PRIM_TRANSPORT',
                 'IND_CONGES_DUS', 'IND_MISSION', 'CNPS_RETRAITE', 'ITS', 'ACOMPTE', 'RET_MISSION', 'SAISIE_ARRET',
                 'CNPS_RETRAITE_PAT', 'CNPS_PF', 'CNPS_AT', 'FDFP_TA', 'FDFP_FPC']
        for code, lib, mode, propres in (
                ('MENSUEL', 'Personnel payé au mois', 'MENSUEL', ['SAL_BASE', 'ABS_CONGES', 'IND_CONGES', 'ABSENCES']),
                ('HORAIRE', 'Personnel payé à l\'heure', 'HORAIRE', ['SAL_HEURES', 'ABS_PAYEES', 'FERIES'])):
            structure, creee = StructurePaie.objects.get_or_create(code=code, defaults=dict(libelle=lib, mode=mode, par_defaut=True))
            if creee:
                structure.rubriques.set(RubriquePaie.objects.filter(code__in=propres + socle))
        bareme, cree = BaremeImpot.objects.get_or_create(date_effet=effet, defaults=dict(
            libelle='ITS — réforme du 1er janvier 2024'))
        if cree:
            TrancheImpot.objects.bulk_create([TrancheImpot(bareme=bareme, plancher=plancher, taux=taux) for plancher, taux in (
                (0, 0), (75000, 16), (240000, 21), (800000, 24), (2400000, 28), (8000000, 32))])
            ReductionFamille.objects.bulk_create([ReductionFamille(bareme=bareme, parts=D(parts) / 2, montant=5500 * (parts - 2))
                                                  for parts in range(2, 11)])        # 1 part : 0 ; 1,5 : 5 500 ; … ; 5 : 44 000

    def referentiel_absences(self):
        """§ 7.2.3 à 7.2.5 : types de congé, de permission et d'absence, jours supplémentaires et barème maladie de
        départ. Tout est modifiable depuis le paramétrage ; les durées suivent les usages ivoiriens à la date de rédaction."""
        from rh.models import BaremeMaladie, MajorationConge, TypeAbsence
        types = [  # code, libellé, famille, décompte, puis les réglages qui s'écartent du défaut
            ('CONGE-ANNUEL', 'Congé annuel payé', 'CONGE', 'OUVRABLES',
             dict(solde=True, acquisition=D('2.2'), anciennete_minimale=12, tranche_continue=14, prevenance=15,
                  circuit='RESPONSABLE_RH')),
            ('RECUP', 'Récupération', 'CONGE', 'OUVRES', dict(solde=True)),
            ('SANS-SOLDE', 'Congé sans solde', 'CONGE', 'OUVRABLES',
             dict(traitement='RETENUE', assimile_travail=False, prevenance=15, circuit='RESPONSABLE_RH')),
            ('MATERNITE', 'Congé de maternité', 'CONGE', 'CALENDAIRES', dict(justificatif=True, circuit='RH')),
            ('PERM-MARIAGE', 'Permission — mariage du salarié', 'PERMISSION', 'OUVRABLES',
             dict(plafonne=True, duree_max=4, justificatif=True, delai_justificatif=15, prevenance=7)),
            ('PERM-NAISSANCE', 'Permission — naissance d\'un enfant', 'PERMISSION', 'OUVRABLES',
             dict(plafonne=True, duree_max=2, justificatif=True, delai_justificatif=15)),
            ('PERM-DECES', 'Permission — décès du conjoint, d\'un enfant ou d\'un parent', 'PERMISSION', 'OUVRABLES',
             dict(plafonne=True, duree_max=5, justificatif=True, delai_justificatif=15)),
            ('PERM-AUTRE', 'Permission — événement familial hors du foyer', 'PERMISSION', 'OUVRABLES',
             dict(traitement='RETENUE', justificatif=True, delai_justificatif=15)),
            ('MALADIE', 'Maladie', 'ABSENCE', 'CALENDAIRES',
             dict(traitement='MALADIE', assimile_travail=False, justificatif=True, delai_justificatif=3, circuit='RH')),
            ('ACCIDENT-TRAVAIL', 'Accident du travail ou maladie professionnelle', 'ABSENCE', 'CALENDAIRES',
             dict(justificatif=True, delai_justificatif=3, circuit='RH')),
            ('FORCE-MAJEURE', 'Absence — force majeure', 'ABSENCE', 'OUVRES',
             dict(justificatif=True, delai_justificatif=3, circuit='RESPONSABLE_RH')),
            ('EVT-PERSONNEL', 'Absence — événement personnel', 'ABSENCE', 'OUVRES',
             dict(traitement='RETENUE', assimile_travail=False)),
            ('NON-JUSTIFIEE', 'Absence non justifiée', 'ABSENCE', 'OUVRES',
             dict(traitement='RETENUE', assimile_travail=False, circuit='RH', reserve_rh=True)),
        ]
        for code, lib, famille, decompte, reglages in types:
            TypeAbsence.objects.get_or_create(code=code, defaults=dict(libelle=lib, famille=famille, decompte=decompte, **reglages))
        annuel = TypeAbsence.objects.get(code='CONGE-ANNUEL')
        if not annuel.majorations.exists():
            MajorationConge.objects.bulk_create(
                [MajorationConge(type_absence=annuel, critere='ANCIENNETE', seuil=annees, jours=jours)
                 for annees, jours in ((5, 1), (10, 2), (15, 3), (20, 5), (25, 7), (30, 8))] +
                [MajorationConge(type_absence=annuel, critere='ENFANTS', seuil=3, jours=2, sexe='F')])
        for mois, plein, demi in ((0, 5, 0), (12, 30, 60), (60, 60, 120)):          # exemple du § 7.2.3
            BaremeMaladie.objects.get_or_create(anciennete=mois, defaults=dict(jours_plein=plein, jours_demi=demi))

    def demo_frais(self, admin, auj, mdp):
        """Module 6 : les collaborateurs et leur hiérarchie, et six notes de frais, une à chaque étape du circuit."""
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        from core.models import CompteTresorerie, PieceJointe
        from frais import services as fs
        from frais.models import CategorieFrais, DepenseFrais, NoteFrais, RemboursementFrais
        rh = User.objects.create_user('rh', password=mdp, first_name='Nadia (ressources humaines)')
        CentreGestion.objects.get(code='RH').utilisateurs.add(rh)

        def salarie(nom, login=None, responsable=None, **champs):
            return Tiers.objects.create(type='SALARIE', nom=nom, responsable=responsable,
                                        utilisateur=User.objects.get(username=login) if login else None, **champs)
        directeur = salarie('Désiré N\'Guessan', 'dg', banque='SGCI', rib='CI008 01010 000000112233 42')
        awa = salarie('Awa Koné', 'collecte', directeur, mode_reglement='MOBILE', numero_mobile='07 08 09 10 11')
        serge = salarie('Serge Aka', 'logistique', directeur, banque='SGCI', rib='CI008 01010 000000445566 42')
        fatou = salarie('Fatou Diabaté', 'compta', directeur, banque='SGCI', rib='CI008 01010 000000778899 42')
        ibrahim = salarie('Ibrahim Sanogo', None, awa, mode_reglement='CAISSE')        # chauffeur, sans accès à l'ERP
        centre = lambda code: CentreCout.objects.get(code=code)                         # noqa: E731
        debut = auj.replace(day=1)
        jour = lambda n: min(debut + timedelta(days=n), auj)                            # noqa: E731
        recu = 'pieces/demonstration/justificatif.pdf'                                  # un seul fichier pour tous les essais
        if not default_storage.exists(recu):
            default_storage.save(recu, ContentFile(_pdf('Justificatif de demonstration - ERP KODE')))

        def note(collaborateur, objet, n, depenses, saisie_par=None, justifiee=True, par_ligne=False, **champs):
            """Les reçus se joignent à la note, ou un à chaque dépense (`par_ligne`, § 5.6.2)."""
            note = NoteFrais.objects.create(collaborateur=collaborateur, date=jour(n), objet=objet,
                                            saisie_par=saisie_par or collaborateur.utilisateur, **champs)
            for i, (code, libelle, montant, *devise) in enumerate(depenses, start=1):     # devise : (code, cours)
                depense = DepenseFrais.objects.create(
                    note=note, date=jour(n), categorie=CategorieFrais.objects.get(code=code), libelle=libelle,
                    montant_devise=montant, justificatif=f'Reçu n° {i}' if justifiee else '',
                    **(dict(zip(('devise', 'taux_change'), devise[0])) if devise else {}))
                if justifiee and par_ligne:
                    PieceJointe.objects.create(objet_type=depense._meta.label, objet_id=depense.pk, fichier=recu,
                                               libelle=f'Reçu n° {i}', auteur=note.saisie_par)
            if justifiee and not par_ligne:
                PieceJointe.objects.create(objet_type=note._meta.label, objet_id=note.pk, fichier=recu,
                                           libelle='Reçus de la note', auteur=note.saisie_par)
            return note

        # Remboursée : une tournée de collecte imputée au centre de collecte de son bassin (§ 6.2).
        tournee = note(awa, 'Tournée de collecte — bassin d\'Aboisso', 3,
                       [('CARBURANT', 'Plein de gasoil — station de Bonoua', 45000),
                        ('RESTAURATION', 'Repas de l\'équipe de collecte', 12000), ('TRANSPORT', 'Péages', 6000)],
                       centre_cout=centre('COL-ABOISSO'))
        fs.soumettre(tournee, awa.utilisateur)
        fs.approuver(tournee, directeur.utilisateur)
        fs.comptabiliser(tournee, admin)
        paiement = RemboursementFrais.objects.create(collaborateur=awa, date=jour(8), mode='MOBILE', reference='MOMO-0711',
                                                     compte_tresorerie=CompteTresorerie.objects.get(code='MOMO'))
        fs.rattacher_notes(paiement)
        fs.valider_remboursement(paiement, admin)
        # Comptabilisée, remboursée en partie : une mission au port, un reçu par dépense, avec la TVA récupérable de
        # l'hôtel, et l'envoi des documents au client payé en euros, converti au cours du jour (§ 5.6.1).
        mission = note(serge, 'Mission au port d\'Abidjan — embarquement', 6,
                       [('HEBERGEMENT', 'Hôtel — une nuit', 59000), ('RESTAURATION', 'Repas', 15000),
                        ('TRANSPORT', 'Taxis port — hôtel', 8000),
                        ('TRANSPORT', 'Envoi express des documents d\'embarquement au client', D('45.73'),
                         ('EUR', cours_demo('EUR')))], par_ligne=True, centre_cout=centre('EXPORT'))
        fs.soumettre(mission, serge.utilisateur)
        fs.approuver(mission, directeur.utilisateur)
        fs.comptabiliser(mission, admin)
        # Un premier virement paie la note sauf l'envoi express, dont le reste est en préparation (§ 5.6.3).
        banque = CompteTresorerie.objects.filter(actif=True, devise=code_devise_societe(), mode_defaut='VIREMENT').first()
        virement = RemboursementFrais.objects.create(collaborateur=serge, date=jour(8), mode='VIREMENT',
                                                     reference='VIR-SERGE-1', compte_tresorerie=banque)
        fs.rattacher_notes(virement)
        ligne = virement.lignes.get()
        ligne.montant = mission.total() - mission.depenses.get(libelle__startswith='Envoi express').montant
        ligne.full_clean()
        ligne.save()
        fs.valider_remboursement(virement, admin)
        fs.rattacher_notes(RemboursementFrais.objects.create(collaborateur=serge, date=jour(12), mode='VIREMENT',
                                                             compte_tresorerie=banque))
        # Approuvée, à comptabiliser : saisie par le service RH pour un chauffeur, sur la charge indirecte du camion.
        plein = note(ibrahim, 'Carburant du camion de collecte VH0001', 9, [('CARBURANT', 'Plein de gasoil', 60000)],
                     saisie_par=rh, centre_cout=centre('VH0001'))
        fs.soumettre(plein, rh)
        fs.approuver(plein, awa.utilisateur)
        # Soumise, à approuver par la direction.
        fs.soumettre(note(awa, 'Fournitures du bureau de collecte', 10,
                          [('FOURNITURES', 'Registres et carnets de pesée', 23600)], centre_cout=centre('COL-ABOISSO')),
                     awa.utilisateur)
        # En préparation, et une note refusée à corriger.
        note(fatou, 'Déplacement à la banque', 11, [('TRANSPORT', 'Taxi', 5000)], justifiee=False)
        diner = note(serge, 'Dîner avec le transitaire', 7, [('RESTAURATION', 'Restaurant', 48000)])
        fs.soumettre(diner, serge.utilisateur)
        fs.refuser(diner, directeur.utilisateur, {'motif': 'Justificatif illisible : joindre la facture du restaurant.'})

    def demo_rh(self, admin, auj, mdp):
        """Module 7 : le personnel et ses contrats, un mois de pointages à l'atelier, des congés et des absences à chaque
        étape de leur circuit. Tout est daté par rapport au jour de l'initialisation."""
        from datetime import datetime
        from core.ecrans import BORNE
        from core.models import PieceJointe
        from rh import services as rs
        from rh.models import (CategoriePro, Contrat, DemandeAbsence, FeuillePointage, Horaire, JourFerie, Pointage, Poste,
                               TerminalPointage, TypeAbsence, ajouter_mois)
        rh = User.objects.get(username='rh')
        borne = User.objects.create_user('borne', password=mdp, first_name='Borne de l\'atelier')
        borne.groups.add(Group.objects.get(name=BORNE))
        u1 = Usine.objects.get(code='U01')
        for annee in (auj.year - 1, auj.year, auj.year + 1):          # jours fériés à date fixe ; les fêtes mobiles se saisissent
            JourFerie.objects.bulk_create([JourFerie(date=date(annee, m, j), libelle=lib) for m, j, lib in (
                (1, 1, 'Jour de l\'an'), (5, 1, 'Fête du travail'), (8, 7, 'Fête de l\'indépendance'), (8, 15, 'Assomption'),
                (11, 1, 'Toussaint'), (11, 15, 'Journée nationale de la paix'), (12, 25, 'Noël'))])
        feries = set(JourFerie.objects.values_list('date', flat=True))
        ce_mois = auj.replace(day=1)
        mois_dernier = (ce_mois - timedelta(days=1)).replace(day=1)
        avant_dernier = ajouter_mois(ce_mois, -2)

        # -- Le personnel : les collaborateurs du module 6, la responsable RH, le chef d'atelier et deux opérateurs.
        directeur, awa, serge, fatou, ibrahim = (Tiers.objects.get(type='SALARIE', nom=n) for n in (
            'Désiré N\'Guessan', 'Awa Koné', 'Serge Aka', 'Fatou Diabaté', 'Ibrahim Sanogo'))
        nadia = Tiers.objects.create(type='SALARIE', nom='Nadia Coulibaly', utilisateur=rh, responsable=directeur)
        koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Brou', responsable=directeur,
                                     utilisateur=User.objects.get(username='production'))
        adjoua = Tiers.objects.create(type='SALARIE', nom='Adjoua Kouadio', responsable=koffi, badge='B-0101', mode_reglement='MOBILE',
                                      numero_mobile='05 44 12 30 01')
        lassina = Tiers.objects.create(type='SALARIE', nom='Lassina Ouattara', responsable=koffi, badge='B-0102',
                                       mode_reglement='CAISSE')
        categorie = lambda code: CategoriePro.objects.get(code=code)                    # noqa: E731
        postes = {code: Poste.objects.create(code=code, intitule=lib, categorie=categorie(cat), service=service)
                  for code, lib, cat, service in (
                      ('DG', 'Directeur général', 'CADRE_SUP', 'Direction'),
                      ('RESP-COLLECTE', 'Responsable de la collecte', 'MAITRISE', 'Collecte'),
                      ('RESP-LOGISTIQUE', 'Responsable logistique export', 'MAITRISE', 'Logistique'),
                      ('COMPTABLE', 'Comptable', 'MAITRISE', 'Administration'),
                      ('RESP-RH', 'Responsable des ressources humaines', 'MAITRISE', 'Administration'),
                      ('CHAUFFEUR', 'Chauffeur de collecte', 'EMPLOYE', 'Collecte'),
                      ('CHEF-ATELIER', 'Chef d\'atelier', 'MAITRISE', 'Atelier'),
                      ('OPE-SECHOIR', 'Opérateur de séchoir', 'EMPLOYE', 'Atelier'))}
        journee, equipe_a = Horaire.objects.get(code='JOURNEE'), Horaire.objects.get(code='EQUIPE-A')
        centre = lambda code: CentreCout.objects.get(code=code)                         # noqa: E731
        aboisso = ZoneCollecte.objects.get(code='ABOISSO')
        fiches = [  # salarié, sexe, naissance, situation, enfants, CNPS — poste, embauche, salaire, mode, horaire, centre, zone
            (directeur, 'M', date(1972, 4, 12), 'MARIE', 3, 'DG', date(auj.year - 8, 3, 1), 2500000, 'MENSUEL', None, 'ADMIN', None),
            (awa, 'F', date(1986, 9, 3), 'MARIE', 2, 'RESP-COLLECTE', date(auj.year - 5, 9, 1), 650000, 'MENSUEL', None,
             'COL-ABOISSO', aboisso),
            (serge, 'M', date(1984, 1, 25), 'CELIBATAIRE', 0, 'RESP-LOGISTIQUE', date(auj.year - 3, 2, 1), 600000, 'MENSUEL', None,
             'EXPORT', None),
            (fatou, 'F', date(1990, 6, 18), 'MARIE', 4, 'COMPTABLE', date(auj.year - 6, 6, 1), 550000, 'MENSUEL', None, 'ADMIN', None),
            (nadia, 'F', date(1988, 11, 7), 'DIVORCE', 1, 'RESP-RH', date(auj.year - 2, 1, 15), 500000, 'MENSUEL', None, 'ADMIN', None),
            (ibrahim, 'M', date(1995, 2, 14), 'CELIBATAIRE', 0, 'CHAUFFEUR', ajouter_mois(ce_mois, -8), 180000, 'MENSUEL', None,
             'VH0001', aboisso),
            (koffi, 'M', date(1981, 7, 30), 'MARIE', 2, 'CHEF-ATELIER', date(auj.year - 4, 4, 1), 400000, 'MENSUEL', journee,
             'PROD-U01', None),
            (adjoua, 'F', date(1993, 12, 5), 'CELIBATAIRE', 1, 'OPE-SECHOIR', date(auj.year - 2, 5, 2), 1200, 'HORAIRE', equipe_a,
             'PROD-U01', None),
            (lassina, 'M', date(1998, 3, 22), 'CELIBATAIRE', 0, 'OPE-SECHOIR', ajouter_mois(ce_mois, -7), 1100, 'HORAIRE', equipe_a,
             'PROD-U01', None)]
        for i, (salarie, sexe, naissance, situation, enfants, poste, embauche, salaire, mode, horaire, cc, zone) in enumerate(fiches):
            salarie.sexe, salarie.date_naissance, salarie.situation_matrimoniale = sexe, naissance, situation
            salarie.enfants_a_charge, salarie.numero_cnps = enfants, f'1{naissance:%y%m}{4200 + 37 * i:05d}'
            salarie.save()
            cdd = salarie == ibrahim                                   # un an, pour un surcroît de collecte
            contrat = Contrat.objects.create(
                salarie=salarie, type='CDD' if cdd else 'CDI', date_debut=embauche, poste=postes[poste], horaire=horaire,
                date_fin=ajouter_mois(embauche, 12) - timedelta(days=1) if cdd else None, mode_remuneration=mode,
                salaire_base=salaire, centre_cout=centre(cc), zone=zone, usine=u1 if cc in ('PROD-U01', 'ADMIN', 'EXPORT') else None)
            rs.activer_contrat(contrat, admin)
        for salarie, pin in ((adjoua, '1234'), (lassina, '5678')):
            rs.definir_pin(salarie, admin, {'pin': pin})
        pointeuse = TerminalPointage.objects.create(code='ATELIER-U01', libelle='Pointeuse de l\'atelier — usine 1', usine=u1)

        # -- Congés et absences du mois dernier, enregistrés avant les pointages : ces jours-là n'en attendent pas.
        recu = 'pieces/demonstration/justificatif.pdf'
        type_absence = lambda code: TypeAbsence.objects.get(code=code)                  # noqa: E731

        def demande(salarie, code, debut, fin, motif='', piece=None):
            d = DemandeAbsence.objects.create(salarie=salarie, type_absence=type_absence(code), date_debut=debut, date_fin=fin,
                                              motif=motif)
            if piece:
                PieceJointe.objects.create(objet_type=d._meta.label, objet_id=d.pk, fichier=recu, libelle=piece, auteur=rh)
            return d

        def ouvres(horaire, debut, fin):
            return [j for j in (debut + timedelta(days=i) for i in range((fin - debut).days + 1))
                    if horaire.plage(j) is not None and j not in feries]
        veille = auj - timedelta(days=1)
        fin_dernier = ce_mois - timedelta(days=1)
        for salarie, jours in ((directeur, 22), (awa, 18), (serge, '14.5'), (fatou, 9), (nadia, 12), (ibrahim, '15.4'), (koffi, 20),
                               (adjoua, 24), (lassina, '13.2')):
            rs.ajuster_solde(salarie, admin, {'type': type_absence('CONGE-ANNUEL').pk, 'nature': 'INITIAL', 'jours': str(jours),
                                              'date': (mois_dernier - timedelta(days=1)).isoformat(),
                                              'motif': 'Reprise des soldes à la mise en service'})
        lundi = mois_dernier + timedelta(days=(7 - mois_dernier.weekday()) % 7)        # premier lundi du mois dernier
        conge = demande(adjoua, 'CONGE-ANNUEL', lundi, lundi + timedelta(days=13), 'Congé annuel au village',
                        'Demande signée, saisie par le service RH')
        rs.soumettre_demande(conge, rh)
        rs.approuver_demande(conge, koffi.utilisateur)
        rs.approuver_demande(conge, rh)
        arret = demande(fatou, 'MALADIE', lundi + timedelta(days=8), lundi + timedelta(days=10), 'Paludisme', 'Certificat médical')
        rs.soumettre_demande(arret, fatou.utilisateur)
        rs.approuver_demande(arret, rh)
        equipe = ouvres(equipe_a, mois_dernier, fin_dernier)
        retard, tardif, oubli, doublon, injustifie = (equipe[i] for i in (1, 3, 5, 7, 9))
        rs.soumettre_demande(demande(lassina, 'NON-JUSTIFIEE', injustifie, injustifie, 'Absent sans prévenir'), rh)

        # -- Pointages : les deux mois écoulés en entier, le mois en cours jusqu'à hier.
        def a(jour, heure, minute):
            return timezone.make_aware(datetime.combine(jour, time(heure, minute)))

        def badges(salarie, jours, entree, sortie, mode, sauf=()):
            Pointage.objects.bulk_create([
                Pointage(salarie=salarie, horodatage=a(j, h, m + j.day % 5), sens=sens, mode=mode, statut='RAPPROCHE',
                         identifiant=salarie.badge, terminal=pointeuse if mode == 'BADGE' else None,
                         saisi_par=None if mode == 'BADGE' else salarie.utilisateur)
                for j in jours if j not in sauf for sens, (h, m) in (('ENTREE', entree), ('SORTIE', sortie))])
        en_conge = {lundi + timedelta(days=i) for i in range(14)}
        avant = ouvres(equipe_a, avant_dernier, mois_dernier - timedelta(days=1))
        badges(adjoua, avant + equipe + ouvres(equipe_a, ce_mois, veille), (5, 52), (14, 0), 'BADGE', sauf=en_conge)
        badges(lassina, avant + equipe + ouvres(equipe_a, ce_mois, veille), (5, 54), (14, 0), 'BADGE',
               sauf={retard, tardif, oubli, injustifie})
        badges(koffi, ouvres(journee, avant_dernier, veille), (7, 21), (16, 30), 'MANUEL')
        for jour, entree, sortie in ((retard, (6, 25), (14, 2)), (tardif, (5, 55), (16, 30)), (oubli, (5, 56), None)):
            rs.pointer(lassina, a(jour, *entree), 'ENTREE', mode='BADGE', identifiant=lassina.badge)
            if sortie:
                rs.pointer(lassina, a(jour, *sortie), 'SORTIE', mode='BADGE', identifiant=lassina.badge)
        rs.pointer(lassina, a(doublon, 5, 59), 'ENTREE', mode='BADGE', identifiant=lassina.badge)      # badgé deux fois
        rs.recevoir_pointages(pointeuse, [{'id': 'EVT-DEMO-1', 'identifiant': 'B-0999', 'sens': 'ENTREE',
                                           'horodatage': a(equipe[-1], 5, 57).isoformat()}])           # badge inconnu
        for mois in (avant_dernier, mois_dernier, ce_mois):
            rs.preparer_feuilles(mois)
        for ancienne in FeuillePointage.objects.filter(mois=avant_dernier).select_related('salarie__responsable'):
            rs.controler_feuille(ancienne, ancienne.salarie.responsable.utilisateur)     # il y a deux mois : tout est validé
            rs.valider_feuille(ancienne, rh)
        feuille = lambda salarie: FeuillePointage.objects.get(salarie=salarie, mois=mois_dernier)     # noqa: E731
        rs.controler_feuille(feuille(adjoua), koffi.utilisateur)       # validée : prête pour la paie
        rs.valider_feuille(feuille(adjoua), rh)
        rs.controler_feuille(feuille(koffi), directeur.utilisateur)    # contrôlée : attend le service RH
        rs.acquerir_conges(mois_dernier, admin)

        # -- Demandes en cours, à chaque étape du circuit.
        prochain = auj + timedelta(days=21 + (7 - (auj + timedelta(days=21)).weekday()) % 7)           # un lundi, dans trois semaines
        a_valider = demande(serge, 'CONGE-ANNUEL', prochain, prochain + timedelta(days=13), 'Congé annuel')
        rs.soumettre_demande(a_valider, serge.utilisateur)
        rs.approuver_demande(a_valider, directeur.utilisateur)         # accord du responsable : attend le service RH
        rs.soumettre_demande(demande(ibrahim, 'PERM-NAISSANCE', prochain, prochain + timedelta(days=1), 'Naissance attendue'),
                             rh)                                       # saisie par le service RH : attend la responsable de collecte
        refusee = demande(awa, 'CONGE-ANNUEL', prochain + timedelta(days=7), prochain + timedelta(days=12), 'Fêtes de famille')
        rs.soumettre_demande(refusee, awa.utilisateur)
        rs.refuser_demande(refusee, directeur.utilisateur, {'motif': 'Pic de collecte : à reporter après la campagne.'})
        demande(koffi, 'CONGE-ANNUEL', prochain + timedelta(days=28), prochain + timedelta(days=41), 'Congé annuel')   # brouillon

    def demo_paie(self, admin, auj):
        """§ 7.3 et 7.4 : la paie d'il y a deux mois, payée ; celle du mois dernier, en préparation au service RH ; des
        missions à chaque étape de leur cycle, avec leur avance. Les montants du barème des missions sont des exemples."""
        from core.models import CompteTresorerie, PieceJointe
        from frais import services as fs
        from frais.models import CategorieFrais, DepenseFrais, NoteFrais
        from rh import missions as ms
        from rh import paie
        from rh.models import (Acompte, BaremeMission, CategoriePro, ElementPaie, OrdreMission, PeriodePaie, RubriquePaie,
                               ajouter_mois)
        rh, dg, compta = (User.objects.get(username=nom) for nom in ('rh', 'dg', 'compta'))
        ce_mois = auj.replace(day=1)
        mois_dernier, avant_dernier = ajouter_mois(ce_mois, -1), ajouter_mois(ce_mois, -2)
        directeur, awa, serge, nadia, ibrahim, adjoua, lassina = (Tiers.objects.get(type='SALARIE', nom=n) for n in (
            'Désiré N\'Guessan', 'Awa Koné', 'Serge Aka', 'Nadia Coulibaly', 'Ibrahim Sanogo', 'Adjoua Kouadio', 'Lassina Ouattara'))
        banque, caisse = CompteTresorerie.objects.get(compte__numero='521'), CompteTresorerie.objects.get(code='CAISSE')
        centre = lambda code: CentreCout.objects.get(code=code)                         # noqa: E731
        aboisso = ZoneCollecte.objects.get(code='ABOISSO')

        # -- Barème des indemnités de mission : la ligne commune, puis celles des agents de maîtrise et des cadres.
        maitrise, cadres = (CategoriePro.objects.get(code=code) for code in ('MAITRISE', 'CADRE_SUP'))
        BaremeMission.objects.bulk_create([
            BaremeMission(destination='REGION', per_diem=8000, hebergement=12000),
            BaremeMission(destination='NATIONAL', per_diem=12000, hebergement=20000),
            BaremeMission(destination='AFRIQUE', per_diem=40000, hebergement=50000),
            BaremeMission(destination='INTERNATIONAL', per_diem=60000, hebergement=80000),
            BaremeMission(categorie=maitrise, destination='NATIONAL', per_diem=15000, hebergement=25000),
            BaremeMission(categorie=maitrise, destination='NATIONAL', duree_min=5, per_diem=12000, hebergement=25000),
            BaremeMission(categorie=cadres, destination='NATIONAL', per_diem=25000, hebergement=40000),
            BaremeMission(categorie=cadres, destination='INTERNATIONAL', per_diem=90000, hebergement=110000)])

        def mission(missionnaire, objet, lieux, debut, jours, avance, cc, demandeur, approbateur=None, **champs):
            m = OrdreMission.objects.create(missionnaire=missionnaire, objet=objet, destination=lieux, date_debut=debut,
                                            date_fin=debut + timedelta(days=jours - 1), avance_demandee=avance,
                                            centre_cout=centre(cc), **champs)
            ms.soumettre(m, demandeur)
            if approbateur is not None:
                ms.approuver(m, approbateur)
            return m

        # -- Éléments de paie propres à un salarié : indemnités permanentes, prime d'un seul mois.
        rubrique = lambda code: RubriquePaie.objects.get(code=code)                     # noqa: E731
        for salarie, code, montant, debut, fin in ((directeur, 'PRIM_LOGEMENT', 200000, ajouter_mois(ce_mois, -12), None),
                                                   (awa, 'PRIM_LOGEMENT', 60000, ajouter_mois(ce_mois, -12), None),
                                                   (adjoua, 'PRIM_RENDEMENT', 15000, avant_dernier, avant_dernier)):
            ElementPaie.objects.create(salarie=salarie, rubrique=rubrique(code), montant=montant, mois_debut=debut, mois_fin=fin)

        # -- Il y a deux mois : une tournée de collecte menée à son terme. 130 000 F justifiés pour 80 000 F d'avance.
        depart = avant_dernier + timedelta(days=9)
        tournee = mission(awa, 'Tournée de collecte — bassin d\'Aboisso', 'Aboisso, Ayamé, Bianouan', depart, 3, 80000,
                          'COL-ABOISSO', awa.utilisateur, dg, zone=aboisso, vehicule='VH0001', frais_transport=10000)
        ms.verser_avance(tournee, compta, {'compte_tresorerie': caisse.pk, 'date': (depart - timedelta(days=1)).isoformat()})
        note = NoteFrais.objects.create(collaborateur=awa, date=tournee.date_fin, objet='Carburant de la tournée d\'Aboisso',
                                        mission=tournee, saisie_par=awa.utilisateur, centre_cout=centre('COL-ABOISSO'), zone=aboisso)
        DepenseFrais.objects.create(note=note, date=tournee.date_fin, categorie=CategorieFrais.objects.get(code='CARBURANT'),
                                    libelle='Plein de gasoil — station d\'Aboisso', montant=25000, justificatif='Reçu n° 1')
        PieceJointe.objects.create(objet_type=note._meta.label, objet_id=note.pk, fichier='pieces/demonstration/justificatif.pdf',
                                   libelle='Reçu de la station', auteur=awa.utilisateur)
        fs.soumettre(note, awa.utilisateur)
        fs.approuver(note, dg)
        fs.comptabiliser(note, compta, {'date': tournee.date_fin.isoformat()})
        lendemain = (tournee.date_fin + timedelta(days=1)).isoformat()
        ms.decompter(tournee, compta, {'date': lendemain})
        ms.regulariser(tournee, compta, {'mode': 'TRESORERIE', 'compte_tresorerie': caisse.pk, 'date': lendemain})

        # -- La paie d'il y a deux mois : préparée, soumise, validée, comptabilisée et payée.
        soldee = PeriodePaie.objects.create(mois=avant_dernier)
        paie.preparer(soldee, rh)
        paie.soumettre(soldee, rh)
        paie.valider(soldee, dg)
        paie.comptabiliser(soldee, compta, {})
        paie.payer(soldee, compta, {'compte_tresorerie': banque.pk, 'date': (mois_dernier + timedelta(days=2)).isoformat(),
                                    'reference': f'VIR-SALAIRES-{avant_dernier:%Y-%m}'})

        # -- Le mois dernier : une mission écourtée, dont le trop-perçu sera retenu sur la paie ; un acompte versé.
        depart = mois_dernier + timedelta(days=14)
        ecourtee = mission(serge, 'Contrôle d\'un chargement au port de San-Pédro', 'San-Pédro', depart, 2, 60000, 'EXPORT',
                           serge.utilisateur, dg, transport='TRANSPORT_COMMUN', frais_transport=10000)
        ms.verser_avance(ecourtee, compta, {'compte_tresorerie': caisse.pk, 'date': (depart - timedelta(days=1)).isoformat()})
        ms.decompter(ecourtee, compta, {'date_retour': depart.isoformat(), 'date': (depart + timedelta(days=1)).isoformat()})
        ms.regulariser(ecourtee, compta, {'mode': 'PAIE', 'mois': f'{mois_dernier:%Y-%m}'})
        paie.verser_acompte(Acompte.objects.create(salarie=ibrahim, date=depart, montant=50000, mois=mois_dernier,
                                                   compte_tresorerie=caisse), compta)
        paie.preparer(PeriodePaie.objects.create(mois=mois_dernier), rh)       # deux feuilles de pointage restent à valider

        # -- En cours : une tournée terminée à décompter, une avance à verser, une demande à approuver, un acompte à verser.
        depart = auj - timedelta(days=6)
        en_cours = mission(awa, 'Tournée de collecte — bassin d\'Aboisso', 'Aboisso, Maféré', depart, 3, 80000, 'COL-ABOISSO',
                           awa.utilisateur, dg, zone=aboisso, vehicule='VH0001', frais_transport=10000)
        ms.verser_avance(en_cours, compta, {'compte_tresorerie': caisse.pk, 'date': (depart - timedelta(days=1)).isoformat()})
        mission(nadia, 'Salon de l\'emploi et de la formation', 'Abidjan', auj + timedelta(days=10), 1, 20000, 'ADMIN', rh, dg,
                transport='TRANSPORT_COMMUN', frais_transport=10000)
        mission(ibrahim, 'Convoyage d\'un chargement de fonds de tasse', 'Bianouan', auj + timedelta(days=7), 2, 20000,
                'COL-ABOISSO', rh, zone_destination='REGION', zone=aboisso, vehicule='VH0001')
        Acompte.objects.create(salarie=lassina, date=auj, montant=30000, mois=ce_mois, compte_tresorerie=caisse)

    def demo_carriere(self, admin, auj):
        """§ 7.5 et 7.6 : trois recrutements à des étapes différentes, dont une embauche du mois ; un plan de formation
        avec une session validée et une autre programmée ; le référentiel de compétences et quelques entretiens."""
        from core.models import PieceJointe
        from rh import carriere as cs
        from rh import recrutement as rcs
        from rh import services as rs
        from rh.models import (ActionFormation, Candidature, CategoriePro, Competence, CompetenceSalarie, Contrat, DemandePersonnel,
                               EntretienCarriere, EvaluationCandidat, EvaluationCompetence, Horaire, NiveauCompetence, Participant,
                               Poste, Presence, PriseDeFonction, SeanceFormation, SessionFormation, ajouter_mois)
        rh, dg = User.objects.get(username='rh'), User.objects.get(username='dg')
        ce_mois = auj.replace(day=1)
        mois_dernier = ajouter_mois(ce_mois, -1)
        directeur, awa, serge, fatou, ibrahim, koffi, adjoua, lassina = (Tiers.objects.get(type='SALARIE', nom=n) for n in (
            'Désiré N\'Guessan', 'Awa Koné', 'Serge Aka', 'Fatou Diabaté', 'Ibrahim Sanogo', 'Koffi Brou', 'Adjoua Kouadio',
            'Lassina Ouattara'))
        employes = CategoriePro.objects.get(code='EMPLOYE')
        u1, admin_cc = Usine.objects.get(code='U01'), CentreCout.objects.get(code='ADMIN')

        def candidature(demande, nom, sexe, naissance, origine, jours, **champs):
            return Candidature.objects.create(demande=demande, nom=nom, sexe=sexe, date_naissance=naissance, origine=origine,
                                              telephone=f'07 {len(nom):02d} {jours:02d} 10 20', localite='Abidjan',
                                              date_reception=auj - timedelta(days=jours), **champs)

        # -- Pourvue : la comptable a fait remplacer l'assistant comptable parti ; la recrue a pris ses fonctions le 1er.
        assistant = Poste.objects.create(code='ASSIST-COMPTA', intitule='Assistant comptable', categorie=employes, service='Administration')
        pourvue = DemandePersonnel.objects.create(
            demandeur=fatou, motif='REMPLACEMENT', poste=assistant, categorie=employes, service='Administration', usine=u1,
            centre_cout=admin_cc, effectif=1, salaire_mensuel=220000, date_souhaitee=ce_mois, justification='Départ de l\'assistant comptable',
            profil='BTS finance-comptabilité, deux ans d\'expérience, maîtrise du SYSCOHADA')
        rcs.soumettre(pourvue, fatou.utilisateur)
        rcs.approuver(pourvue, dg)
        rcs.approuver(pourvue, rh)
        rcs.ouvrir(pourvue, rh)
        christelle = candidature(pourvue, 'Christelle Yapo', 'F', date(1996, 2, 11), 'SITE', 45, email='christelle.yapo@example.ci',
                                 situation_matrimoniale='CELIBATAIRE')
        rcs.refuser_candidature(candidature(pourvue, 'Hervé Kassi', 'M', date(1990, 7, 3), 'SPONTANEE', 44), rh,
                                {'motif': 'PROFIL', 'precision': 'Pas de formation comptable'})
        for evaluateur, note, avis in (('Fatou Diabaté', 16, 'Solide en rapprochement bancaire'), ('Service RH', 15, 'Motivée, posée')):
            EvaluationCandidat.objects.create(candidature=christelle, date=auj - timedelta(days=40), type='PHYSIQUE', evaluateur=evaluateur,
                                              note=note, avis=avis)
        for _ in range(3):
            rcs.avancer(christelle, rh)
        rcs.proposer(christelle, rh, {'type_contrat': 'CDI', 'mode': 'MENSUEL', 'salaire': '220000', 'essai_mois': '1',
                                      'date_prise_fonction': ce_mois.isoformat()})
        rcs.recruter(christelle, rh)
        prise = PriseDeFonction.objects.get(candidature=christelle)
        rs.activer_contrat(prise.contrat, rh)
        prise.declaration_cnps, prise.referent, prise.materiel, prise.acces = min(ce_mois + timedelta(days=3), auj), fatou, True, True
        prise.plan_integration = 'Semaine 1 : accueil, sécurité du site, présentation des journaux. Semaine 2 : rapprochements bancaires.'
        prise.save()
        DemandePersonnel.objects.filter(pk=pourvue.pk).update(date_soumission=ajouter_mois(ce_mois, -2),
                                                              ouverte_le=ajouter_mois(ce_mois, -2) + timedelta(days=5))

        # -- Ouverte : le chef d'atelier remplace un opérateur de séchoir ; cinq candidats dans le pipeline.
        ouverte = DemandePersonnel.objects.create(
            demandeur=koffi, motif='REMPLACEMENT', poste=Poste.objects.get(code='OPE-SECHOIR'), categorie=employes, service='Atelier',
            usine=u1, centre_cout=CentreCout.objects.get(code='PROD-U01'), horaire=Horaire.objects.get(code='EQUIPE-A'), effectif=1,
            salaire_mensuel=210000, date_souhaitee=ajouter_mois(ce_mois, 1), justification='Départ à la retraite d\'un opérateur',
            profil='Opérateur de séchoir, une première expérience en usine de caoutchouc')
        rcs.soumettre(ouverte, koffi.utilisateur)
        rcs.approuver(ouverte, dg)
        rcs.approuver(ouverte, rh)
        rcs.ouvrir(ouverte, rh)
        yao = candidature(ouverte, 'Yao Konan', 'M', date(1997, 6, 14), 'COOPTATION', 20, coopte_par=adjoua)
        for _ in range(2):
            rcs.avancer(yao, rh)
        for evaluateur, note, avis in (('Koffi Brou', 14, 'Connaît les séchoirs à claies'), ('Service RH', 13, 'Disponible pour l\'équipe du matin')):
            EvaluationCandidat.objects.create(candidature=yao, date=auj - timedelta(days=5), type='PHYSIQUE', evaluateur=evaluateur,
                                              note=note, avis=avis)
        rcs.avancer(candidature(ouverte, 'Awa Traoré', 'F', date(1999, 3, 8), 'SITE', 15), rh)
        candidature(ouverte, 'Ali Diallo', 'M', date(2001, 10, 30), 'SPONTANEE', 3)
        rcs.refuser_candidature(candidature(ouverte, 'Moussa Bamba', 'M', date(2002, 1, 19), 'SPONTANEE', 18), rh,
                                {'motif': 'EXPERIENCE', 'precision': 'Aucune expérience industrielle'})
        rose = candidature(ouverte, 'Rose Ehui', 'F', date(1994, 9, 2), 'SITE', 25, situation_matrimoniale='MARIE', enfants_a_charge=1)
        rcs.proposer(rose, rh, {'type_contrat': 'CDI', 'mode': 'HORAIRE', 'salaire': '1150', 'essai_mois': '1',
                                'date_prise_fonction': ajouter_mois(ce_mois, 1).isoformat()})

        # -- En attente de la direction : la création de deux postes d'agent de pesée.
        creation = DemandePersonnel.objects.create(
            demandeur=awa, motif='CREATION', intitule='Agent de pesée', categorie=employes, service='Collecte',
            centre_cout=CentreCout.objects.get(code='COL-ABOISSO'), effectif=2, salaire_mensuel=180000,
            date_souhaitee=ajouter_mois(ce_mois, 2), justification='Ouverture d\'un second point de pesée à Maféré',
            profil='Rigueur, aisance avec les balances électroniques')
        rcs.soumettre(creation, awa.utilisateur)
        rcs.approuver(creation, dg)
        rcs.approuver(creation, rh)

        # -- Compétences : le référentiel et les niveaux repris au démarrage.
        competences = {code: Competence.objects.create(code=code, libelle=libelle, famille=famille, type=type_)
                       for code, libelle, famille, type_ in (
                           ('SECHAGE', 'Conduite des séchoirs', 'Atelier', 'TECHNIQUE'),
                           ('INCENDIE', 'Équipier de première intervention', 'Atelier', 'SECURITE'),
                           ('CONSIGNATION', 'Consignation électrique', 'Atelier', 'SECURITE'),
                           ('PESEE', 'Pesée et classement du fond de tasse', 'Collecte', 'TECHNIQUE'),
                           ('CONDUITE', 'Conduite défensive', 'Collecte', 'SECURITE'),
                           ('SYSCOHADA', 'Comptabilité SYSCOHADA', 'Administration', 'TECHNIQUE'),
                           ('ENCADREMENT', 'Animation d\'équipe', 'Encadrement', 'GESTION'))}
        niveau = {n.rang: n for n in NiveauCompetence.objects.all()}
        reprise = ajouter_mois(ce_mois, -6)
        for salarie, code, rang in ((adjoua, 'SECHAGE', 3), (lassina, 'SECHAGE', 2), (koffi, 'SECHAGE', 4), (koffi, 'ENCADREMENT', 3),
                                    (awa, 'PESEE', 4), (awa, 'ENCADREMENT', 2), (ibrahim, 'CONDUITE', 2), (fatou, 'SYSCOHADA', 3)):
            CompetenceSalarie.objects.create(salarie=salarie, competence=competences[code], niveau=niveau[rang], date=reprise)

        # -- Entretiens : celui d'Awa réalisé ; ceux, échus, du premier semestre de Lassina et d'Ibrahim.
        rang = 1
        while cs.echeance(awa.date_embauche, rang + 1) <= auj:
            rang += 1
        entretien = EntretienCarriere.objects.create(salarie=awa, rang=rang, type=cs._type(rang),
                                                     echeance=cs.echeance(awa.date_embauche, rang), responsable=directeur)
        cs.auto_evaluer(entretien, awa.utilisateur, {'texte': 'Campagne menée sans rupture de collecte ; deux nouveaux points de pesée.'})
        for code, rang_niveau in (('PESEE', 4), ('ENCADREMENT', 3)):
            EvaluationCompetence.objects.create(entretien=entretien, competence=competences[code], niveau=niveau[rang_niveau])
        entretien.evaluation, entretien.note_globale = 'Très bonne année : équipe stable, objectifs de volume atteints.', D('4')
        entretien.objectifs = 'Former les deux futurs agents de pesée ; suivre une formation à l\'animation d\'équipe.'
        entretien.save()
        cs.realiser(entretien, dg)
        for salarie, responsable in ((lassina, koffi), (ibrahim, awa)):
            EntretienCarriere.objects.create(salarie=salarie, rang=1, type='SIX_MOIS', echeance=cs.echeance(salarie.date_embauche, 1),
                                             responsable=responsable)

        # -- Plan de formation de l'année.
        annee = auj.year
        incendie = ActionFormation.objects.create(
            annee=annee, intitule='Sécurité incendie — équipiers de première intervention', origine='REGLEMENTAIRE', type='SECURITE',
            competence=competences['INCENDIE'], niveau_vise=niveau[2], trimestre=(mois_dernier.month - 1) // 3 + 1, cout_prevu=600000,
            centre_cout=CentreCout.objects.get(code='PROD-U01'), eligible_fdfp=True, dossier_fdfp=f'FDFP-{annee}-0142',
            financement_demande=300000, financement_obtenu=250000)
        incendie.postes.add(Poste.objects.get(code='OPE-SECHOIR'))
        conduite = ActionFormation.objects.create(
            annee=annee, intitule='Conduite défensive des camions de collecte', origine='RESPONSABLE', type='EXTERNE',
            competence=competences['CONDUITE'], niveau_vise=niveau[3], trimestre=min((auj.month - 1) // 3 + 2, 4), cout_prevu=350000,
            centre_cout=CentreCout.objects.get(code='VH0001'), eligible_fdfp=True)
        conduite.beneficiaires.add(ibrahim)
        habilitation = ActionFormation.objects.create(
            annee=annee, intitule='Habilitation électrique BR', origine='REGLEMENTAIRE', type='CERTIFIANTE',
            competence=competences['CONSIGNATION'], niveau_vise=niveau[2], trimestre=4, cout_prevu=450000)
        habilitation.beneficiaires.add(koffi)
        equipe = ActionFormation.objects.create(
            annee=annee, intitule='Animation d\'équipe — chefs d\'équipe', origine='ENTRETIEN', type='INTERNE',
            competence=competences['ENCADREMENT'], niveau_vise=niveau[3], trimestre=4, entretien=entretien)
        equipe.beneficiaires.add(awa)
        # La session du mois dernier : validée, Adjoua acquise, Lassina en attente de son attestation.
        debut = mois_dernier + timedelta(days=8)
        session = SessionFormation.objects.create(action=incendie, organisme='Prévention Incendie CI', formateur='M. Diarra',
                                                  lieu='Usine 1', date_debut=debut, date_fin=debut + timedelta(days=1), duree_heures=14,
                                                  cout=550000)
        seances = [SeanceFormation.objects.create(session=session, date=debut + timedelta(days=i), heures=7) for i in range(2)]
        for salarie, resultat, satisfaction, quiz, attestation, absences in (
                (adjoua, 'VALIDE', 4, 16, 'ATT-EPI-0421', 0), (lassina, 'ATTENTE', 3, None, '', 1)):
            participant = Participant.objects.create(session=session, salarie=salarie, resultat=resultat, satisfaction=satisfaction,
                                                     quiz=quiz, attestation=attestation)
            for i, seance in enumerate(seances):
                Presence.objects.create(seance=seance, participant=participant, present=i < len(seances) - absences)
        PieceJointe.objects.create(objet_type=session._meta.label, objet_id=session.pk, fichier='pieces/demonstration/justificatif.pdf',
                                   libelle='Attestation d\'Adjoua Kouadio', type_piece='CERTIFICAT', auteur=rh)
        cs.valider_session(session, rh)
        # La conduite défensive d'Ibrahim : programmée dans trois semaines.
        prevue = SessionFormation.objects.create(action=conduite, organisme='Auto-école Professionnelle d\'Abidjan', lieu='Aboisso',
                                                 date_debut=auj + timedelta(days=20), date_fin=auj + timedelta(days=21), duree_heures=12,
                                                 cout=330000)
        Participant.objects.create(session=prevue, salarie=ibrahim)

    def demo_achats(self, admin, mdp, transitaire, auj):
        from achats import services as acs
        from achats.models import CommandeAchat, DemandeAchat, FraisApproche, LigneCommande, LigneDemande, Offre
        from core.ecrans import ACHATS, MAGASIN
        from core.models import CategorieArticle
        for login, role, prenom in (('achats', ACHATS, 'Aïcha (achats)'), ('magasinier', MAGASIN, 'Moussa (magasin général)')):
            u = User.objects.create_user(login, password=mdp, first_name=prenom)
            u.groups.add(Group.objects.get(name=role))
            CentreGestion.objects.get(code='DIRECTION').utilisateurs.add(u)
        magasin = Entrepot.objects.get(code='U01-MAGA')
        cat = lambda code: CategorieArticle.objects.get(code=code)          # noqa: E731

        def article(code, lib, famille, unite, poids=None):
            return Article.objects.create(code=code, designation=lib, categorie='FG', famille=cat(famille), unite=unite,
                                          poids_unitaire=poids)
        roulement = article('ROUL-6308', 'Roulement à billes 6308', 'PIECES', 'u', D('0.63'))
        courroie = article('COUR-B75', 'Courroie trapézoïdale B75', 'PIECES', 'u', D('0.35'))
        couteau = article('COUT-SHR', 'Couteau de shredder', 'PIECES', 'u', D('4.2'))
        tamis = article('TAMIS-GR', 'Tamis de granulateur', 'PIECES', 'u', D('11'))
        film = article('FILM-PE', 'Film polyéthylène pour balles', 'EMBALLAGES', 'kg', D('1'))
        article('ACIDE-F', 'Acide formique', 'INTRANTS', 'L', D('1.2'))
        article('GANTS', 'Gants de manutention', 'CONSO', 'paire')
        revision = article('REV-SECH', 'Révision des brûleurs du séchoir', 'TRAVAUX', 'u')

        def fournisseur(nom, localite, **kw):
            return Tiers.objects.create(type='FRAIS_GENERAUX', nom=nom, localite=localite, **kw)
        cfao = fournisseur('CFAO Équipement', 'Abidjan', devise=code_devise_societe())
        techni = fournisseur('Technibat Industrie', 'Abidjan', devise=code_devise_societe())
        siat = fournisseur('Rubber Machinery Sdn Bhd', 'Kuala Lumpur, Malaisie', devise='USD',
                           position_fiscale=PositionFiscale.objects.get(code='ETRANGER'))

        # Demande d'achat → deux offres comparées → commande → réception partielle → sortie magasin.
        da = DemandeAchat.objects.create(date=auj - timedelta(days=6), objet='Pièces d\'usure zone humide', entrepot=magasin,
                                         demandeur=admin, date_besoin=auj + timedelta(days=10))
        for art, q in ((roulement, 12), (courroie, 20), (revision, 1)):
            LigneDemande.objects.create(demande=da, article=art, quantite=q)
        acs.soumettre_demande(da)
        acs.approuver_demande(da, admin)
        for f, prix, delai in ((cfao, (18500, 9200, 450000), 5), (techni, (17900, 9800, 520000), 12)):
            o = Offre.objects.create(demande=da, fournisseur=f, date=auj - timedelta(days=4), delai_jours=delai,
                                     conditions='30 jours fin de mois')
            acs.preparer_offre(o)
            for lo, p in zip(o.lignes.all(), prix):
                lo.prix_unitaire = p
                lo.save()
        acs.retenir_offre(da.offres.get(fournisseur=cfao), admin)
        cmd = da.commandes.get()
        acs.soumettre_commande(cmd)
        acs.valider_commande(cmd, admin)
        rec = cmd.receptions.get(type='ENTREPOT')
        partielle = rec.lignes.get(ligne__article=courroie)
        partielle.quantite_recue = 12
        partielle.save()
        acs.valider_reception(rec, admin)
        # Avenant approuvé (M2-1) : la révision des brûleurs, pas encore réalisée, est réévaluée après expertise.
        from achats import avenants as acav
        from core import approbations
        acheteuse, direction = User.objects.get(username='achats'), User.objects.get(username='dg')
        acav.preparer_avenant(cmd, acheteuse, {'motif': 'Devis révisé après l\'expertise des brûleurs'})
        avenant = cmd.avenants.get()
        ligne_revision = avenant.lignes.get(ligne__article=revision)
        ligne_revision.prix_unitaire = D('480000')
        ligne_revision.save()
        approbations.soumettre(avenant, acheteuse)
        approbations.approuver(avenant, direction)
        # Une seconde demande reste en appel d'offres.
        da2 = DemandeAchat.objects.create(date=auj - timedelta(days=1), objet='Film d\'emballage — trimestre', entrepot=magasin,
                                          demandeur=admin)
        LigneDemande.objects.create(demande=da2, article=film, quantite=800)
        acs.soumettre_demande(da2)
        # Import : commande sur fournisseur étranger, dossier ouvert avec ses frais d'approche, à valider.
        imp = CommandeAchat.objects.create(fournisseur=siat, date=auj - timedelta(days=3), entrepot=magasin, devise='USD',
                                           taux_change=cours_demo('USD'), conditions='Lettre de crédit')
        LigneCommande.objects.create(commande=imp, article=couteau, quantite=40, prix_unitaire=D('85'))
        LigneCommande.objects.create(commande=imp, article=tamis, quantite=6, prix_unitaire=D('420'))
        acs.soumettre_commande(imp)
        acs.valider_commande(imp, admin)
        dossier = imp.dossier_import
        dossier.transitaire = transitaire
        dossier.save()
        for nature, lib, montant in (('TRANSPORT', 'Fret maritime Port Klang — Abidjan', 620000),
                                     ('DOUANE', 'Droits et taxes', 410000), ('ASSURANCE', 'Assurance transport', 45000)):
            FraisApproche.objects.create(dossier=dossier, nature=nature, libelle=lib, montant=montant)
        # Le fournisseur étranger annonce une rupture : l'annulation du reste attend la décision de la direction.
        acav.demander_annulation(imp, acheteuse, {'motif': 'Fournisseur en rupture de stock'})

    def demo_compta(self, admin, auj, exemples):
        from compta import services as cs
        from compta.models import EcheanceTresorerie, PlanPeriodique
        from core.models import CompteTresorerie, MouvementTresorerie
        CompteTresorerie.objects.filter(compte__numero='521').update(solde_initial=42000000)
        CompteTresorerie.objects.filter(code='CAISSE').update(solde_initial=1500000)
        CompteTresorerie.objects.filter(code='MOMO').update(solde_initial=3000000)
        # Facture sur réception : la livraison partielle de CFAO, avec un léger écart de prix dans la tolérance.
        cfao = Tiers.objects.get(nom='CFAO Équipement')
        lignes, _ = cs.a_facturer(cfao)
        f = cs.creer_facture(cfao, 'CFAO-2611-0457', auj - timedelta(days=2), [l['lr'].pk for l in lignes], user=admin)
        ligne = f.lignes.first()
        ligne.prix_unitaire += 150
        ligne.save()
        cs.valider_facture(f, admin)
        PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance usine', compte=Compte.objects.get(numero='625'),
                                      montant_total=1200000, nb_periodes=12, date_debut=auj.replace(month=1, day=1))
        for rubrique, nature, jours, montant in (('EMPRUNTS', 'Emprunt d\'équipement — échéance trimestrielle', 20, 12500000),
                                                 ('SPOTS', 'Crédit de campagne — remboursement', 45, 20000000),
                                                 ('IMPOTS', 'TVA et acompte d\'impôt', 18, 4200000),
                                                 ('INVESTISSEMENT', 'Second séchoir — acompte', 75, 30000000)):
            EcheanceTresorerie.objects.create(rubrique=rubrique, nature=nature, date=auj + timedelta(days=jours), montant=montant)
        # Relevé bancaire d'exemple : l'avance versée s'y retrouve, les frais bancaires resteront en suspens.
        lignes = ['Date;Libellé;Référence;Montant']
        for m in MouvementTresorerie.objects.filter(compte_tresorerie__compte__numero='521'):
            lignes.append(f'{m.date + timedelta(days=1):%d/%m/%Y};VIREMENT EMIS {m.reference};{m.reference};{arrondi(m.montant)}')
        lignes.append(f'{auj:%d/%m/%Y};FRAIS DE TENUE DE COMPTE;;-18500')
        (exemples / 'releve_bancaire.csv').write_text('\ufeff' + '\n'.join(lignes) + '\n', encoding='utf-8')
        # Le même relevé présenté en colonnes débit et crédit, pour essayer un autre format de banque.
        lignes = ['Date;Libellé;Référence;Débit;Crédit']
        for m in MouvementTresorerie.objects.filter(compte_tresorerie__compte__numero='521'):
            debit, credit = (f'{arrondi(-m.montant)}', '') if m.montant < 0 else ('', f'{arrondi(m.montant)}')
            lignes.append(f'{m.date + timedelta(days=1):%d/%m/%Y};VIREMENT {m.reference};{m.reference};{debit};{credit}')
        lignes.append(f'{auj:%d/%m/%Y};FRAIS DE TENUE DE COMPTE;;18500;')
        (exemples / 'releve_bancaire_debit_credit.csv').write_text('\ufeff' + '\n'.join(lignes) + '\n', encoding='utf-8')

    def demo_ventes_locales(self, admin, auj):
        """Une facture locale validée (colis déclassé, TVA collectée) et un brouillon à valider (deux colis TSR20)."""
        from compta import services as cs
        from compta.models import FactureClient
        acheteur = Tiers.objects.get(nom='Plastiques et Semelles du Sud')
        validee = FactureClient.objects.create(client=acheteur, date=auj - timedelta(days=3),
                                               objet='Caoutchouc déclassé — enlèvement usine')
        cs.ajouter_colis(validee, [c.pk for c in cs.colis_vendables(validee, Article.objects.get(code='OFFSPECS'))], D('380'), admin)
        cs.valider_facture_client(validee, admin)
        brouillon = FactureClient.objects.create(client=acheteur, date=auj, objet='TSR20 — marché local')
        cs.ajouter_colis(brouillon, [c.pk for c in cs.colis_vendables(brouillon, Article.objects.get(code='TSR20'))], D('520'), admin)

    def demo_corrections(self):
        """Identité de l'entreprise (en-tête des documents), adresses de courriel des comptes de démonstration et un avoir
        pour écart de poids sur la facture locale validée."""
        from compta import services as cs
        from compta.models import FactureClient
        from core.models import Societe
        s = Societe.courante()
        s.raison_sociale, s.sigle, s.forme_juridique, s.capital = 'Kode Agri Caoutchouc', 'KAC', 'SA', D('500000000')
        s.activite = 'Achat, usinage et exportation de caoutchouc naturel'
        s.adresse, s.boite_postale, s.ville = 'Zone industrielle de Yopougon', '01 BP 0000 Abidjan 01', 'Abidjan'
        s.telephone, s.courriel = '+225 27 00 00 00 00', 'contact@kode.local'
        s.rccm, s.ncc, s.regime_imposition, s.centre_impots = 'CI-ABJ-0000-B-00000', '0000000X', 'RNI', 'DGE'
        s.banque, s.rib = 'Banque de démonstration', 'CI000 00000 000000000000 00'
        s.save()
        # Les clients portent ce que la FNE exige : NCC (B2B), courriel et téléphone.
        Tiers.objects.filter(nom='Plastiques et Semelles du Sud').update(ncc='0000001A', rccm='CI-ABJ-0000-B-00001',
                                                                        courriel='achats@pss.local', telephone='0700000001')
        for client in Tiers.objects.filter(type='CLIENT', etranger=True, courriel=''):
            client.courriel, client.telephone = f'achats-{client.pk}@client.local', '+33100000000'
            client.save(update_fields=['courriel', 'telephone'])
        for u in User.objects.filter(email='').exclude(username='borne'):
            u.email = f'{u.username}@kode.local'
            u.save(update_fields=['email'])
        facture = FactureClient.objects.filter(statut='VALIDEE').order_by('id').first()
        if facture:
            avoir = cs.nouvel_avoir(facture, 'REFACTION', 'Écart de poids constaté à la réception par le client',
                                    max(facture.date, timezone.localdate()))
            for i, ligne in enumerate(avoir.lignes.order_by('id')):
                ligne.quantite = D('25') if i == 0 else 0
                ligne.save()
            cs.valider_avoir(avoir)

    def demo_gestion(self, admin, auj, zones, exemples):
        """Module 9 : deux exercices d'historique (repris par un compte d'attente), un camion à répartir, les standards,
        un budget validé avec sa révision en préparation, un bon CAPEX et un business plan."""
        from gestion import services as gs
        from gestion.models import (AnalyseEcart, AnneePlan, BonCapex, Budget, BusinessPlan, CoutStandard, LigneBudgetDetail,
                                    UniteOeuvre, VolumePlan)
        from immobilisations import services as ims
        dg = User.objects.get(username='dg')
        u1, an = Usine.objects.get(code='U01'), auj.year
        article = lambda code: Article.objects.get(code=code)          # noqa: E731
        centre = lambda code: CentreCout.objects.get(code=code)        # noqa: E731
        fdt, tsr10, tsr20 = article('FDT'), article('TSR10'), article('TSR20')
        for numero, lib, activite in (('4711', 'Compte d\'attente — reprise d\'historique', ''),
                                      ('6051', 'Eau et électricité', 'USINAGE'), ('6052', 'Carburants et lubrifiants', 'USINAGE'),
                                      ('661', 'Rémunérations du personnel', 'ADMINISTRATIF'),
                                      ('6311', 'Frais bancaires sur opérations export', 'FRAIS_VENTE')):
            Compte.objects.create(numero=numero, libelle=lib, activite=activite)
        collectes = [CentreCout.objects.create(code=f'COL-{z.code}', libelle=f'Collecte — b{z.libelle[1:]}', type='PRINCIPAL',
                                               activite='ACHAT_FDT', zone=z) for z in list(zones.values())[:2]]
        camion = CentreCout.objects.create(code='VH0001', libelle='Camion de transport VH0001', type='INDIRECT', unite_oeuvre='km')
        consommateurs = ((collectes[0], 450), (collectes[1], 275), (centre('EXPORT'), 225), (centre('PROD-U01'), 175))
        for annee, prix, rendement in ((an - 1, 330, 60), (an, 340, 60)):
            campagne = Campagne.objects.create(code=str(annee), libelle=f'Campagne {annee}', date_debut=date(annee, 1, 1),
                                               date_fin=date(annee, 12, 31))
            CoutStandard.objects.create(campagne=campagne, prix_fdt=prix, rendement=rendement, usinage=82, mise_a_fob=34,
                                        frais_vente=8, administratif=42)
        self.demo_immobilisations(admin, auj, camion)

        def charge(d, piece, libelle, compte, montant, axes=None):
            ecrire('OD', d, f'Historique — {libelle}', [(compte, None, montant, 0, axes), ('4711', None, 0, montant)], piece)

        def historique(annee, mois, volume, prix_fdt, prix_vente, rendement, entretien):
            """Un mois d'activité : achats par zone, production, ventes export et charges de chaque activité."""
            milieu, fin, piece = date(annee, mois, 15), date(annee, mois, 28), f'HIST-{annee}-{mois:02d}'
            kg_fdt = D(round(volume / 100)) * 100
            achats, produit = kg_fdt * prix_fdt, (kg_fdt * rendement / 100).quantize(D('1'))
            site = {'usine': u1, 'article': fdt}
            ecrire('ACH', milieu, 'Historique — achats de fond de tasse', [('321', None, achats, 0, [
                {'part': part, 'zone': z, 'centre_cout': centre('STK-FDT'), 'quantite': kg_fdt * part / 100, **site}
                for z, part in zip(zones.values(), (50, 30, 20))]), ('4711', None, 0, achats)], piece, 'RECEPTION_FDT')
            ecrire('STK', milieu, 'Historique — consommation de fond de tasse', [
                ('6032', None, achats, 0, {'quantite': kg_fdt, **site}),
                ('321', None, 0, achats, {'centre_cout': centre('STK-FDT'), 'quantite': -kg_fdt, **site})], piece, 'CONSO_FDT')
            grades = [(tsr10, produit * 80 / 100, prix_vente), (tsr20, produit - produit * 80 / 100, prix_vente - 70)]
            par_grade = lambda sens=1, **axes: [{'part': kg, 'grade': g, 'usine': u1, 'quantite': sens * kg, **axes}     # noqa: E731
                                                for g, kg, _ in grades]
            ecrire('STK', milieu, 'Historique — production valorisée', [
                ('361', None, achats, 0, par_grade(centre_cout=centre('STK-PF'))), ('736', None, 0, achats, par_grade())],
                piece, 'ENTREE_PF')
            ventes = sum(kg * p for _, kg, p in grades)
            ecrire('VTE', fin, 'Historique — ventes export', [('4711', None, ventes, 0), ('7022', None, 0, ventes, [
                {'part': kg * p, 'grade': g, 'usine': u1, 'quantite': kg} for g, kg, p in grades])], piece, 'FACTURE_VENTE')
            ecrire('STK', fin, 'Historique — sortie de stock des ventes', [
                ('736', None, achats, 0, par_grade()), ('361', None, 0, achats, par_grade(-1, centre_cout=centre('STK-PF')))],
                piece, 'SORTIE_PF')
            prod, maint = {'centre_cout': centre('PROD-U01')}, {'centre_cout': centre('MAINT-U01')}
            charge(milieu, piece, 'électricité de l\'usine', '6051', produit * 22, prod)
            charge(fin, piece, 'salaires de production', '661', 6500000, prod)
            charge(milieu, piece, 'entretien des séchoirs et de la zone humide', '624', entretien, maint)
            charge(fin, piece, 'transit et acheminement au port', '6181', produit * 33, [
                {'part': kg, 'grade': g, 'centre_cout': centre('EXPORT'), 'usine': u1} for g, kg, _ in grades])
            charge(fin, piece, 'frais bancaires export', '6311', arrondi(ventes * D('0.007')), {'centre_cout': centre('COMMERCIAL')})
            charge(fin, piece, 'salaires du siège', '661', 5200000, {'centre_cout': centre('ADMIN')})
            charge(fin, piece, 'assurances', '625', 900000)
            # Le camion : ses charges attendent la répartition mensuelle selon les kilomètres parcourus.
            charge(milieu, piece, 'carburant du camion VH0001', '6052', D(1800000) * volume / 360000, {'centre_cout': camion})
            if mois % 3 == 0:
                charge(fin, piece, 'pneumatiques du camion VH0001', '624', 450000, {'centre_cout': camion})
            for jour in (5, 12, 19, 26):
                for consommateur, km in consommateurs:
                    UniteOeuvre.objects.create(date=date(annee, mois, jour), charge=camion, centre=consommateur, quantite=km)

        saison = (0.85, 0.8, 0.9, 1.0, 1.05, 1.1, 1.0, 0.95, 1.0, 1.1, 1.15, 1.2)
        precedent = auj.replace(day=1) - timedelta(days=1)             # le mois dernier, laissé à répartir à l'écran
        for annee in (an - 1, an):
            for mois in range(1, 13 if annee < an else auj.month):      # l'exercice en cours s'arrête au mois dernier
                volume = D(str(saison[mois - 1])) * (349000 if annee < an else 360000)
                if annee < an:
                    historique(annee, mois, volume, 330, 1050, D('59.8'), 2100000)
                else:
                    historique(annee, mois, volume, 345, 1128, D('60.4') - D(mois % 3) / 2, 2700000)
                gs.calculer_cles(date(annee, mois, 1))
                if (annee, mois) != (precedent.year, precedent.month):      # clôture du mois : dotations, puis répartition
                    ims.comptabiliser_dotations(date(annee, mois, 1), admin)
                    gs.repartir(date(annee, mois, 1), admin)
        self.demo_evenements_immobilisations(admin, auj, precedent, exemples)

        # Budget de l'exercice : maquette des réalisés précédents + 6 %, un investissement, puis le circuit de validation.
        budget = Budget.objects.create(annee=an, libelle=f'Budget {an}', note_cadrage=(
            f'Objectifs {an} : + 6 % de tonnage usiné à effectif constant.\nHypothèses : fond de tasse à 340 {devise_societe().symbole} le kilo, '
            'rendement de 60 %, TSR10 à 1 720 EUR la tonne FOB.\nCalendrier : propositions des services en octobre, '
            'consolidation en novembre, comité de direction puis conseil d\'administration en décembre.\n'
            'Suivi : revue mensuelle des écarts par activité, alerte au-delà de 2 %.'))
        gs.generer_maquette(budget, admin, {'annee_source': str(an - 1), 'evolution': '6'})
        LigneBudgetDetail.objects.create(budget=budget, compte=Compte.objects.get(numero='2411'), usine=u1, mois=min(auj.month + 1, 12),
                                         libelle='Second séchoir — fourniture et installation', montant=45000000)
        for etape, acteur in ((gs.soumettre_budget, admin), (gs.valider_codir, dg), (gs.valider_budget, dg)):
            etape(budget, acteur)
        gs.planifier_capex(budget, admin)
        gs.approuver_capex(BonCapex.objects.get(), dg)
        self.demo_investissement(admin, auj, BonCapex.objects.get())
        gs.reviser_budget(budget, admin)                       # une révision reste en préparation
        if auj.month > 1:
            AnalyseEcart.objects.create(
                budget=budget, mois=auj.month - 1, activite='USINAGE', ecart=600000, responsable='Responsable maintenance',
                commentaire='Entretien des séchoirs au-dessus du budget : remplacement anticipé des brûleurs du séchoir 2.',
                plan_action='Contrat de maintenance préventive à négocier ; suivi mensuel des heures d\'arrêt.',
                echeance=auj + timedelta(days=45))
        (exemples / 'budget_a_importer.xlsx').write_bytes(gs.exporter_budget(budget))

        plan = BusinessPlan.objects.create(
            libelle=f'Plan {an + 1}-{an + 3}', devise='EUR', taux_change=cours_demo('EUR'), indexation_fdt=60, marge_cible=25,
            commentaire='Montée en charge de l\'usine 1 avec le second séchoir ; mix stable à 80 % de TSR10.')
        for i, (tonnage, investissement) in enumerate(((4600000, 45000000), (5100000, 120000000), (5700000, 20000000)), start=1):
            annee = AnneePlan.objects.create(
                plan=plan, annee=an + i, tonnage_fdt=tonnage, rendement=60, prix_fdt=340 + 5 * i, usinage_variable=30,
                usinage_fixe=110000000, mise_a_fob=34, frais_vente=8, administratif=75000000 + 3000000 * i,
                investissements=investissement, financement_campagne=350000000 + 40000000 * i)
            VolumePlan.objects.create(annee_plan=annee, grade=tsr10, part=80, prix_vente=1720)
            VolumePlan.objects.create(annee_plan=annee, grade=tsr20, part=20, prix_vente=1615)

    def demo_immobilisations(self, admin, auj, camion):
        """Module 3 : un parc repris en cours de vie, des mises en service récentes, un amortissement dégressif, le séchoir 1
        amorti sur les heures de son compteur et une cession en préparation. Les dotations sont comptabilisées avec
        l'historique, le dernier mois restant à passer."""
        from immobilisations import services as ims
        from immobilisations.models import CategorieImmobilisation, Immobilisation, SortieImmobilisation
        from immobilisations.plan import fin_de_mois
        from maintenance.models import Compteur, Equipement, Releve
        an = auj.year
        u1, reprise = Usine.objects.get(code='U01'), date(an - 1, 1, 1)
        categorie = lambda code: CategorieImmobilisation.objects.get(code=code)          # noqa: E731

        def parc(designation, code, valeur, service, anciennete=0, preparer=None, **champs):
            """Immobilisation mise en service ; `anciennete` : années déjà amorties à la reprise, au 1er janvier dernier ;
            `preparer(immo)` complète la fiche avant sa mise en service."""
            cat = categorie(code)
            if anciennete:
                champs.update(amortissements_anterieurs=D(valeur) * anciennete / cat.duree, date_reprise=reprise)
            champs.setdefault('usine', u1)
            immo = Immobilisation.objects.create(designation=designation, categorie=cat, valeur=valeur,
                                                 date_acquisition=service, date_mise_en_service=service, **champs)
            if preparer:
                preparer(immo)
            ims.mettre_en_service(immo, admin)
            return immo

        def compteur_d_heures(immo):
            """La fiche machine du séchoir 1 et son compteur d'heures naissent avec la fiche (le module 10 les complète).
            Compteur posé à la reprise (relevé de départ à zéro) ; les relevés du technicien, il y a 60, 30 et 2 jours, et
            d'ici là un relevé à chaque fin de mois, sur la droite qui les relie, sauf en août dernier, oublié. Tous
            précèdent la clôture des mois passés : chaque mois relevé est doté avec l'historique."""
            machine = Equipement.objects.create(code='SECH-01', designation='Séchoir 1', usine=u1, immobilisation=immo,
                                                centre_cout=CentreCout.objects.get(code='PROD-U01'))
            immo.compteur = Compteur.objects.create(equipement=machine, type='HEURES')
            immo.save()
            points = [(reprise, 0)] + [(auj - timedelta(days=jours), valeur) for jours, valeur in RELEVES_SECHOIR]
            releves, jour = dict(points[1:]), fin_de_mois(reprise.year, reprise.month)
            while jour < points[-1][0]:
                if (jour.year, jour.month) != (an - 1, 8) and jour not in releves:
                    (debut, a), (fin, b) = next((p, q) for p, q in zip(points, points[1:]) if q[0] > jour)
                    releves[jour] = a + (b - a) * (jour - debut).days // (fin - debut).days
                jour = fin_de_mois(jour.year + jour.month // 12, jour.month % 12 + 1)
            Releve.objects.bulk_create(Releve(compteur=immo.compteur, date=d, valeur=v) for d, v in sorted(releves.items()))

        parc('Séchoir 1', 'MATERIEL', 96000000, date(an - 6, 1, 1), 5, preparer=compteur_d_heures, methode='UNITES',
             unites_prevues=24000, releve_depart=0, localisation='Zone sèche — ligne 1')
        parc('Séchoir 2', 'MATERIEL', 120000000, date(an - 1, 7, 1), localisation='Zone sèche — ligne 2')
        parc('Presse à balles', 'MATERIEL', 36000000, date(an - 5, 1, 1), 4, localisation='Zone sèche — pressage')
        parc('Magasin de produits finis', 'BATIMENTS', 240000000, date(an - 11, 1, 1), 10)
        parc('Camion de collecte VH0001', 'TRANSPORT', 30000000, reprise, centre_cout=camion, numero_serie='4521 JK 01')
        parc('Groupe électrogène 250 kVA', 'MATERIEL', 20000000, date(an - 1, 1, 15), methode='DEGRESSIF', duree=5,
             localisation='Local technique')
        parc('Parc informatique du siège', 'BUREAU', 9000000, date(an - 1, 4, 1), usine=None)
        chariot = parc('Chariot élévateur — ancien modèle', 'MATERIEL', 8400000, date(an - 9, 1, 1), 8, localisation='Magasin')
        SortieImmobilisation.objects.create(
            immobilisation=chariot, date=timezone.localdate(), type='CESSION', prix_cession=1500000,
            acquereur=Tiers.objects.get(nom='Plastiques et Semelles du Sud'), motif='Remplacé par un chariot neuf')

    def demo_evenements_immobilisations(self, admin, auj, precedent, exemples):
        """Module 3, après l'historique : l'inventaire du site 1 trouve la presse à balles hors service, ne trouve pas le
        camion de collecte (en tournée) et relève un compresseur sans fiche ; la presse est dépréciée et le magasin de
        produits finis réévalué à la fin du dernier mois comptabilisé ; un pont-bascule réunit deux factures,
        l'équipement puis son installation ; un fichier d'exemple attend l'import du parc existant."""
        import openpyxl
        from compta import services as cs
        from compta.models import FactureFournisseur, LigneFacture
        from immobilisations import services as ims
        from immobilisations.importation import modele_import
        from immobilisations.models import (CategorieImmobilisation, DepreciationImmobilisation, Immobilisation,
                                            InventaireImmobilisations, LigneInventaireImmobilisation, ReevaluationImmobilisation)
        an, u1 = auj.year, Usine.objects.get(code='U01')
        dernier = precedent.replace(day=1) - timedelta(days=1)          # la fin du dernier mois comptabilisé
        immo = lambda designation: Immobilisation.objects.get(designation=designation)          # noqa: E731

        inv = InventaireImmobilisations.objects.create(date=dernier - timedelta(days=4), usine=u1, responsable=admin,
                                                       observation='Comptage annuel du site 1 par l\'équipe du magasin.')
        ims.preparer_inventaire(inv, admin)
        constats = {'Camion de collecte VH0001': {'trouve': 'NON', 'observation': 'En tournée de collecte le jour du comptage'},
                    'Presse à balles': {'trouve': 'OUI', 'etat': 'HORS_SERVICE', 'observation': 'Vérin principal hors d\'usage'}}
        for ligne in inv.lignes.select_related('immobilisation'):
            for champ, valeur in constats.get(ligne.immobilisation.designation, {'trouve': 'OUI', 'etat': 'BON'}).items():
                setattr(ligne, champ, valeur)
            ligne.save()
        LigneInventaireImmobilisation.objects.create(inventaire=inv, designation='Compresseur d\'air mobile', etat='BON',
                                                     localisation='Atelier de maintenance', observation='Sans plaque d\'inventaire')
        ims.cloturer_inventaire(inv, admin)

        dpi = DepreciationImmobilisation.objects.create(
            immobilisation=immo('Presse à balles'), date=dernier, sens='DOTATION', montant=4500000,
            motif=f'Vérin principal hors d\'usage (inventaire {inv.numero}) : cadence réduite jusqu\'à sa remise en état')
        ims.valider_depreciation(dpi, admin)
        rvi = ReevaluationImmobilisation.objects.create(immobilisation=immo('Magasin de produits finis'), date=dernier,
                                                        valeur_reevaluee=160000000,
                                                        reference=f'Rapport d\'expertise immobilière EXP-{dernier.year}-018')
        ims.valider_reevaluation(rvi, admin)

        materiel, pont = CategorieImmobilisation.objects.get(code='MATERIEL'), None
        for fournisseur, reference, jours, libelle, montant in (
                ('CFAO Équipement', 'CFAO-PB-0418', 18, 'Pont-bascule 60 t', 18000000),
                ('Technibat Industrie', 'TBI-PB-0052', 9, 'Génie civil et installation du pont-bascule', 6500000)):
            facture = FactureFournisseur.objects.create(fournisseur=Tiers.objects.get(nom=fournisseur), reference=reference,
                                                        date=auj - timedelta(days=jours))
            LigneFacture.objects.create(facture=facture, libelle=libelle, quantite=1, prix_unitaire=montant,
                                        categorie_immobilisation=materiel, immobilisation=pont)
            cs.valider_facture(facture, admin)
            pont = pont or immo(libelle)
        pont.refresh_from_db()
        pont.usine, pont.localisation = u1, 'Entrée de l\'usine — pesage'
        pont.save()
        ims.mettre_en_service(pont, admin, {'date': f'{max(auj - timedelta(days=5), auj.replace(day=1)):%Y-%m-%d}'})

        # Le parc existant d'un autre site se reprend par import : trois biens en service, dont un en unités d'œuvre.
        classeur = openpyxl.load_workbook(io.BytesIO(modele_import()))
        feuille, reprise = classeur['Parc'], date(an - 1, 1, 1)
        for ligne in (['Pont élévateur de l\'atelier de maintenance', 'MATERIEL', 'U01', 'Atelier de maintenance', 'PE4-1187',
                       '', date(an - 4, 3, 10), 6500000, date(an - 4, 4, 1), 1787500, reprise],
                      ['Shredder à granuler', 'MATERIEL', 'U01', 'Zone humide — granulation', 'SH750-0466', '',
                       date(an - 3, 1, 20), 45000000, date(an - 3, 2, 1), 8625000, reprise, '', '', '', '', 'SHRED-01'],
                      ['Crêpeuse 3', 'MATERIEL', 'U01', 'Zone humide — crêpage', 'CR3-0912', '', date(an - 5, 9, 1), 28000000,
                       date(an - 5, 10, 1), 9800000, reprise, 'UNITES', '', '', '', 'CREP-03', 'HEURES', 12400, 30000]):
            feuille.append(ligne)
            for cellule in feuille[feuille.max_row]:
                if isinstance(cellule.value, (date, datetime)):
                    cellule.number_format = 'DD/MM/YYYY'
        contenu = io.BytesIO()
        classeur.save(contenu)
        (exemples / 'parc_a_importer.xlsx').write_bytes(contenu.getvalue())

    def demo_investissement(self, admin, auj, bon):
        """De la commande d'investissement à la fiche : la réception entre à l'actif, la facture crée l'immobilisation."""
        from achats import services as acs
        from achats.models import CommandeAchat, LigneCommande
        from compta import services as cs
        from core.models import CategorieArticle
        genie_civil = Article.objects.create(code='GC-SECHOIR', designation='Génie civil et raccordements du second séchoir',
                                             categorie='FG', unite='u', famille=CategorieArticle.objects.get(code='TRAVAUX'))
        entreprise = Tiers.objects.get(nom='Technibat Industrie')
        commande = CommandeAchat.objects.create(fournisseur=entreprise, date=auj - timedelta(days=12), bon_capex=bon,
                                                entrepot=Entrepot.objects.get(code='U01-MAGA'), conditions='30 jours fin de mois')
        LigneCommande.objects.create(commande=commande, article=genie_civil, quantite=1, prix_unitaire=12000000)
        acs.soumettre_commande(commande)
        acs.valider_commande(commande, admin)
        acs.valider_reception(commande.receptions.get(), admin)
        lignes, _ = cs.a_facturer(entreprise)
        facture = cs.creer_facture(entreprise, 'TBI-2611-031', auj - timedelta(days=6), [l['lr'].pk for l in lignes], user=admin)
        cs.valider_facture(facture, admin)
