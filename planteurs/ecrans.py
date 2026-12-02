"""Écrans du module 1."""
from django.urls import reverse

from core import fne
from core.crud import Action, Lignes, Ressource, enregistrer, page
from core.ecrans import ADMIN, COLLECTE, COMPTA, DG, RessourceTiers
from production.models import EUDR_LOT, EUDR_TICKET
from . import services as s
from .models import (Avance, CommandeAchatFDT, FactureAchatFDT, LotFDT, NatureRetenue, OrdrePaiement, PrixApromac,
                     ReceptionFDT, TicketPesee, TypeAvance, TypePrime)

G = 'Planteurs et coopératives'
EQUIPE = [COLLECTE, ADMIN]
LECTEURS = [COMPTA]


@enregistrer
class Apporteurs(RessourceTiers):
    slug = 'apporteurs'
    groupe = G
    titre = 'Planteurs et coopératives'
    types = ('PLANTEUR', 'COOPERATIVE')
    colonnes = ('code', 'nom', 'type', 'cooperative', 'localite', 'zone', 'mode_reglement', 'eudr', 'solde_avances', 'actif')
    filtres = ('type', 'zone', 'mode_reglement')
    champs = ['code', 'type', 'nom', 'cooperative', 'telephone', 'courriel', 'localite', 'zone', 'ncc', 'rccm', 'mode_reglement',
              'banque', 'rib', 'numero_mobile', 'centre_gestion', 'actif']
    sections = [('Identité', ['code', 'type', 'nom', 'cooperative', 'telephone', 'courriel', 'localite', 'zone', 'centre_gestion',
                              'actif']),
                ('Identifiants fiscaux (coopératives)', ['ncc', 'rccm']),
                ('Règlement', ['mode_reglement', 'banque', 'rib', 'numero_mobile']),
                ('Situation', ['eudr', 'solde_avances'])]
    lignes = [
        Lignes('Parcelles géolocalisées (EUDR)', 'parcelles', ('reference', 'latitude', 'longitude', 'superficie', 'conforme_eudr'),
               champs=['reference', 'latitude', 'longitude', 'superficie', 'conforme_eudr']),
        Lignes('Planteurs membres', 'membres', ('code', 'nom', 'localite', 'eudr')),
        Lignes('Avances', 'avances', ('numero', 'date', 'type', 'montant', 'recupere', 'solde', 'statut')),
    ]
    roles = EQUIPE
    lecteurs = LECTEURS

    def liens(self, obj):
        return [('Compte courant', reverse('compte_courant', args=[obj.pk]))]


@enregistrer
class Prix(Ressource):
    modele = PrixApromac
    slug = 'prix-apromac'
    groupe = G
    colonnes = ('mois', 'prix_usine', 'prix_bord_champ')
    champs = ['mois', 'prix_usine', 'prix_bord_champ']
    roles = EQUIPE + [COMPTA]


@enregistrer
class Tickets(Ressource):
    pieces = True
    modele = TicketPesee
    slug = 'tickets'
    groupe = G
    colonnes = ('numero', 'date', 'tiers', 'lot', 'lieu_livraison', 'poids_net', 'eudr', 'statut')
    recherche = ('numero', 'tiers__nom', 'tiers__code', 'lot__numero', 'immatriculation')
    filtres = ('statut', 'lieu_livraison')
    creation = False
    sections = [('Pesée', ['numero', 'code_pesee', 'date', 'heure_p1', 'heure_p2', 'immatriculation', 'peseur', 'code_site',
                           'lieu_livraison', 'poids1', 'poids2', 'poids_brut', 'poids_net']),
                ('Origine', ['tiers', 'lot', 'parcelle', 'provenance', 'eudr', 'observations']),
                ('Suivi', ['statut', 'commande', 'controle_reception', 'import_ref'])]
    prefetch = EUDR_TICKET
    lignes = [Lignes('Répartition entre planteurs membres (livraison de coopérative)', 'repartitions',
                     ('planteur', 'poids', 'planteur__eudr'), champs=['planteur', 'poids'],
                     editable=lambda t: t.tiers.type == 'COOPERATIVE' and t.statut not in ('FACTURE', 'PAYE'))]
    actions = [
        Action('controler', 'Marquer contrôlé', s.controler_ticket, lambda t: t.statut == 'IMPORTE'),
        Action('valider', 'Valider et générer la commande', s.valider_ticket, lambda t: t.statut == 'CONTROLE', style='primaire'),
        Action('supprimer', 'Supprimer (pour réimport)', s.supprimer_ticket, lambda t: t.supprimable, style='danger',
               confirmer='Supprimer ce ticket ? Il pourra être réimporté.'),
    ]
    roles = EQUIPE
    lecteurs = LECTEURS

    def queryset(self, request):
        return TicketPesee.objects.select_related('tiers', 'lot')


@enregistrer
class Lots(Ressource):
    modele = LotFDT
    slug = 'lots'
    groupe = G
    colonnes = ('numero', 'date', 'usine', 'poids_livre', 'stock_kg', 'drc_estime', 'eudr')
    recherche = ('numero',)
    sections = [('', ['numero', 'date', 'usine', 'poids_livre', 'stock_kg', 'drc_estime', 'eudr'])]
    prefetch = EUDR_LOT
    lignes = [
        Lignes('Livraisons du lot', 'tickets', ('numero', 'date', 'tiers', 'poids_net', 'eudr', 'statut'), prefetch=EUDR_TICKET),
        Lignes('Essais DRC', 'essais_drc', ('date', 'poids_humide', 'poids_sec', 'drc'),
               champs=['date', 'poids_humide', 'poids_sec']),
        Lignes('Mélanges', 'melanges', ('of', 'parts', 'quantite_consommee', 'of__statut')),
    ]
    roles = [COLLECTE, ADMIN, 'Laboratoire', 'Production']

    def liens(self, obj):
        return [('Traçabilité', reverse('tracabilite') + f'?q={obj.numero}')]


@enregistrer
class Commandes(Ressource):
    pieces = True
    modele = CommandeAchatFDT
    slug = 'commandes-fdt'
    groupe = G
    colonnes = ('numero', 'date', 'tiers', 'ticket', 'poids', 'prix_unitaire', 'montant', 'facture', 'statut')
    recherche = ('numero', 'tiers__nom', 'ticket__numero')
    sections = [('', ['numero', 'date', 'tiers', 'ticket', 'poids', 'prix_unitaire', 'montant', 'reception', 'facture'])]
    roles = EQUIPE
    lecteurs = LECTEURS


@enregistrer
class Receptions(Ressource):
    pieces = True
    modele = ReceptionFDT
    slug = 'receptions-fdt'
    groupe = G
    colonnes = ('numero', 'date', 'commande', 'commande__tiers', 'lot', 'poids', 'valeur')
    recherche = ('numero', 'lot__numero', 'commande__tiers__nom')
    sections = [('', ['numero', 'date', 'commande', 'lot', 'poids', 'valeur'])]
    roles = EQUIPE
    lecteurs = LECTEURS


@enregistrer
class Factures(Ressource):
    pieces = True
    modele = FactureAchatFDT
    slug = 'factures-fdt'
    groupe = G
    colonnes = ('numero', 'date', 'tiers', 'poids', 'montant_livraisons', 'montant_primes', 'montant_avances',
                'montant_retenues', 'net_a_payer', 'statut')
    recherche = ('numero', 'tiers__nom', 'tiers__code')
    filtres = ('statut',)
    sections = [('Décompte', ['numero', 'tiers', 'date', 'periode_debut', 'periode_fin', 'poids', 'statut', 'ordre']),
                ('Net à payer = livraisons + primes − avances − retenues',
                 ['montant_livraisons', 'montant_primes', 'montant_avances', 'montant_retenues', 'net_a_payer']),
                ('Bordereau d\'achat — facture normalisée électronique (FNE)', fne.SECTION[1])]
    lignes = [
        Lignes('Livraisons', 'commandes', ('numero', 'date', 'ticket', 'ticket__lot', 'poids', 'prix_unitaire', 'montant')),
        Lignes('Primes acquises', 'primes', ('type', 'mois', 'base_kg', 'montant')),
        Lignes('Avances récupérées', 'recuperations', ('avance', 'avance__type', 'montant')),
        Lignes('Retenues', 'retenues', ('nature', 'montant')),
    ]
    actions = fne.actions(EQUIPE + [COMPTA])
    roles = EQUIPE
    lecteurs = LECTEURS

    def liens(self, obj):
        return [('Imprimer le décompte', reverse('decompte', args=[obj.pk]))]


@enregistrer
class Avances(Ressource):
    modele = Avance
    slug = 'avances'
    groupe = G
    colonnes = ('numero', 'date', 'tiers', 'type', 'montant', 'recupere', 'solde', 'statut')
    recherche = ('numero', 'tiers__nom', 'tiers__code')
    filtres = ('statut', 'type')
    champs = ['tiers', 'type', 'date', 'montant', 'motif']
    sections = [('', ['numero', 'tiers', 'type', 'date', 'montant', 'motif', 'recupere', 'solde', 'statut'])]
    lignes = [Lignes('Récupérations sur décomptes', 'recuperations', ('facture', 'date', 'montant'))]
    actions = [
        Action('soumettre', 'Soumettre à l\'approbation', s.soumettre_avance, lambda a: a.statut == 'BROUILLON', style='primaire'),
        Action('approuver', 'Approuver', s.approuver_avance, lambda a: a.statut == 'SOUMISE', style='primaire', roles=[DG, COMPTA]),
        Action('refuser', 'Refuser', s.refuser_avance, lambda a: a.statut == 'SOUMISE', style='danger', roles=[DG, COMPTA]),
    ]
    roles = EQUIPE
    lecteurs = LECTEURS

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


@enregistrer
class Ordres(Ressource):
    modele = OrdrePaiement
    slug = 'ordres-paiement'
    groupe = G
    colonnes = ('numero', 'date', 'mode', 'periode_debut', 'periode_fin', 'nb_beneficiaires', 'total', 'statut')
    filtres = ('statut', 'mode')
    sections = [('', ['numero', 'date', 'mode', 'periode_debut', 'periode_fin', 'nb_beneficiaires', 'total', 'statut'])]
    lignes = [Lignes('Bénéficiaires', 'factures', ('tiers', 'tiers__banque', 'tiers__rib', 'numero', 'net_a_payer'))]
    actions = [
        Action('valider', 'Valider l\'ordre', s.valider_ordre, lambda o: o.statut == 'BROUILLON', style='primaire', roles=[DG, COMPTA]),
        Action('executer', 'Exécuter (comptabiliser et lettrer)', s.executer_ordre, lambda o: o.statut == 'VALIDE',
               style='primaire', roles=[COMPTA], confirmer='Comptabiliser les règlements de cet ordre ?'),
        Action('annuler', 'Annuler l\'ordre', s.annuler_ordre, lambda o: o.statut != 'EXECUTE', style='danger',
               confirmer='Annuler cet ordre de paiement ?'),
    ]
    roles = [COMPTA, COLLECTE, ADMIN]
    lecteurs = []

    def liens(self, obj):
        return [('Bordereau de règlement', reverse('bordereau_paiement', args=[obj.pk])),
                ('Fichier de virement (CSV)', reverse('fichier_virement', args=[obj.pk]))]


class _Param(Ressource):
    groupe = 'Paramétrage'
    roles = EQUIPE + [COMPTA]


@enregistrer
class TypesAvance(_Param):
    modele = TypeAvance
    slug = 'types-avance'
    colonnes = ('code', 'libelle', 'nature', 'mode_recuperation', 'taux', 'montant_echeance', 'plafond', 'prioritaire')
    champs = ['code', 'libelle', 'nature', 'mode_recuperation', 'taux', 'montant_echeance', 'plafond', 'prioritaire']


@enregistrer
class TypesPrime(_Param):
    modele = TypePrime
    slug = 'types-prime'
    colonnes = ('code', 'libelle', 'forme', 'montant_kg', 'seuil_kg', 'montant_forfait', 'date_debut', 'date_fin',
                'eligibilite', 'active')
    champs = ['code', 'libelle', 'forme', 'montant_kg', 'seuil_kg', 'montant_forfait', 'date_debut', 'date_fin',
              'eligibilite', 'tiers', 'active']


@enregistrer
class Retenues(_Param):
    modele = NatureRetenue
    slug = 'natures-retenue'
    colonnes = ('code', 'libelle', 'taux', 'forfait', 'cooperatives_seulement', 'active')
    champs = ['code', 'libelle', 'taux', 'forfait', 'cooperatives_seulement', 'active']


page(G, 'Import des tickets de pesée', 'import_tickets', EQUIPE)
page(G, 'Génération réceptions et factures', 'generation_factures', EQUIPE + [COMPTA])
page(G, 'Génération des ordres de paiement', 'generation_paiements', [COMPTA, ADMIN])
page(G, 'Encours et risque crédit', 'encours', EQUIPE + [COMPTA, DG])
page(G, 'Traçabilité origine (EUDR)', 'tracabilite', None)
