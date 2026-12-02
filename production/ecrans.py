"""Écrans du module 4."""
from django.urls import reverse

from core.crud import Action, Lignes, Ressource, enregistrer
from core.ecrans import ADMIN, COLLECTE, LABO, MAG, PROD
from . import services as s
from .models import (EUDR_COLIS, EUDR_LOT, EUDR_MELANGE, EUDR_OF, MOTIFS, TESTS, CentreCharge, Colis, ControlePanier, ControleReception, EssaiDRC,
                     OFMelange, OFProduction, OrdreReconditionnement, SeuilGrade, StatutColis, TestGranule, TypeContaminant)

G, Q, P = 'Production', 'Qualité', 'Paramétrage'
ATELIER = [PROD, ADMIN]
QUALITE = [LABO, ADMIN]


@enregistrer
class Melanges(Ressource):
    modele = OFMelange
    slug = 'of-melange'
    groupe = G
    colonnes = ('numero', 'date', 'usine', 'mode_consommation', 'quantite_consommee', 'tsr_produit', 'drc_reel', 'eudr', 'statut')
    filtres = ('statut', 'usine')
    champs = ['usine', 'date', 'mode_consommation']
    sections = [('', ['numero', 'usine', 'date', 'mode_consommation', 'statut', 'eudr']),
                ('Rendement', ['quantite_engagee', 'quantite_consommee', 'tsr_produit', 'drc_reel'])]
    prefetch = EUDR_MELANGE
    lignes = [
        Lignes('Lots de fond de tasse engagés', 'lignes',
               ('lot', 'lot_eudr', 'parts', 'stock_lot', 'quantite_consommee', 'quantite_ecart'),
               champs=['lot', 'parts'], editable=lambda o: o.statut == 'BROUILLON',
               prefetch=tuple(f'lot__{chemin}' for chemin in EUDR_LOT)),
        Lignes('OF alimentés par ce mélange', 'affectations', ('of', 'of__type', 'quantite_humide', 'tsr_estime', 'of__statut')),
    ]
    actions = [
        Action('lancer', 'Lancer le mélange', s.lancer_melange, lambda o: o.statut == 'BROUILLON', style='primaire'),
        Action('consommer', 'Consommer le fond de tasse', s.consommer_melange,
               lambda o: o.statut == 'LANCE' and o.mode_consommation == 'MANUEL',
               champs=[('quantite', 'Quantité à consommer (kg) — vide : tout le stock des lots', 'number', False)]),
    ]
    roles = ATELIER

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


def _ouvert(of):
    return of.statut == 'LANCE'


@enregistrer
class OFs(Ressource):
    modele = OFProduction
    slug = 'of-production'

    def queryset(self, request):
        return OFProduction.objects.prefetch_related(*EUDR_OF)     # colonne et fiche « EUDR » sans requête par niveau
    groupe = G
    colonnes = ('numero', 'type', 'date', 'usine', 'grade_vise', 'tsr_estime', 'nb_colis', 'tsr_produit', 'eudr', 'statut')
    filtres = ('statut', 'type', 'usine')
    recherche = ('numero',)
    champs = ['type', 'usine', 'date', 'equipe', 'grade_vise', 'of_rattache']
    sections = [('', ['numero', 'type', 'usine', 'date', 'equipe', 'grade_vise', 'of_rattache', 'statut', 'eudr']),
                ('Production', ['tsr_estime', 'colis_previsionnels', 'nb_colis', 'tsr_produit']),
                ('Valorisation (figée à la clôture)', ['cout_matiere', 'cout_operatoire', 'cout_revient'])]
    lignes = [
        Lignes('Mélanges à consommer', 'affectations', ('melange', 'melange_eudr', 'quantite_humide', 'tsr_estime'),
               champs=['melange', 'quantite_humide'], editable=lambda o: o.statut == 'BROUILLON',
               prefetch=tuple(c.removeprefix('affectations__') for c in EUDR_OF)),
        Lignes('Déclaration des paniers', 'paniers',
               ('chrono', 'numero_panier', 'sechoir', 'date_production', 'heure_sortie', 'cycle_sechage', 'nb_pains',
                'nb_balles', 'balles_restantes', 'poids_balles', 'temp_bruleur1', 'temp_bruleur2', 'temp_balles',
                'dernier_controle', 'statut'),
               champs=['numero_panier', 'sechoir', 'date_production', 'heure_sortie', 'cycle_sechage', 'nb_pains',
                       'nb_balles', 'temp_bruleur1', 'temp_bruleur2', 'temp_balles'],
               editable=_ouvert, supprimable=False, prefetch=('affectations_colis', 'controles'),
               actions=[
                   Action('controle', 'Passer au contrôle', s.envoyer_panier_controle, lambda p: p.statut == 'BROUILLON'),
                   Action('annuler-controle', 'Annuler le contrôle', s.annuler_controle_panier, lambda p: p.statut == 'CONTROLE'),
                   Action('valider', 'Valider', s.valider_panier, lambda p: p.statut != 'VALIDE'),
                   Action('annuler', 'Annuler la validation', s.annuler_validation_panier,
                          lambda p: p.statut == 'VALIDE' and not p.balles_utilisees()),
               ]),
        Lignes('Colis déclarés', 'colis', ('numero_serie', 'date', 'article', 'statut_colis', 'poids', 'nb_balles',
                                             'quarantaine', 'cout_revient'), prefetch=('paniers',)),
        Lignes('Tests de granulés', 'tests_granules', ('date', 'heure', 'taille_mm', 'conforme', 'observations'),
               champs=['date', 'heure', 'taille_mm', 'conforme', 'observations'], editable=_ouvert),
    ]
    actions = [
        Action('lancer', 'Lancer l\'OF', s.lancer_of, lambda o: o.statut == 'BROUILLON', style='primaire'),
        Action('cloturer', 'Clôturer l\'OF', s.cloturer_of, _ouvert, style='primaire',
               champs=[('date', 'Date de clôture (vide : aujourd\'hui)', 'date', False)],
               confirmer='Clôturer cet OF ? Il passera en lecture seule et son coût de revient sera figé.'),
    ]
    roles = ATELIER

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def liens(self, obj):
        return [('Déclarer un colis', reverse('declarer_colis', args=[obj.pk]))] if obj.statut == 'LANCE' else []


@enregistrer
class LesColis(Ressource):
    modele = Colis
    slug = 'colis'
    groupe = G
    titre = 'Colis (séries)'
    colonnes = ('numero_serie', 'date', 'of', 'article', 'statut_colis', 'poids', 'entrepot', 'eudr', 'quarantaine',
                'liberation', 'equivalent', 'expedie')
    recherche = ('numero_serie', 'of__numero')
    filtres = ('article', 'specifie', 'quarantaine', 'expedie')
    creation = False
    champs = TESTS
    sections = [('Colis', ['numero_serie', 'of', 'date', 'article', 'statut_colis', 'poids', 'nb_balles', 'entrepot', 'eudr',
                           'cout_revient']),
                ('Laboratoire — 7 spécifications', TESTS + ['specifie']),
                ('Qualité et expédition', ['quarantaine', 'motif_declassement', 'equivalent', 'liberation', 'expedie'])]
    prefetch = EUDR_COLIS
    lignes = [
        Lignes('Paniers consommés', 'paniers', ('chrono', 'panier__numero_panier', 'sechoir', 'nb_balles')),
        Lignes('Ordres de reconditionnement', 'reconditionnements', ('numero', 'date', 'type', 'article_avant', 'article_apres', 'statut')),
        Lignes('Anciennes spécifications', 'historique_specs', ('date', 'origine', 'article', 'resume_mesures')),
        Lignes('Vente locale', 'ventes_locales', ('facture', 'facture__client', 'facture__date', 'prix_unitaire', 'montant',
                                                  'facture__statut')),
    ]

    actions = [
        Action('specifier', 'Valider les spécifications', s.valider_specification, lambda c: not c.specifie,
               style='primaire', roles=QUALITE, confirmer='Valider ? L\'article définitif (TSR10, TSR20 ou OFFSPECS) sera créé.'),
        Action('declasser', 'Déclasser (défaut de texture)', s.declasser_colis,
               lambda c: not c.motif_declassement and not c.expedie, style='danger',
               champs=[('motif', 'Motif de déclassement', MOTIFS, True)], roles=[PROD, LABO, ADMIN]),
    ]
    roles = [LABO, PROD, ADMIN]

    def modifiable(self, obj):
        return not obj.specifie

    def liens(self, obj):
        liens = [('Traçabilité', reverse('tracabilite') + f'?q={obj.numero_serie}')]
        if not obj.expedie:
            liens.append(('Reconditionner', reverse('creer', args=['reconditionnements']) + f'?colis={obj.pk}'))
        return liens


@enregistrer
class Reconditionnements(Ressource):
    modele = OrdreReconditionnement
    slug = 'reconditionnements'
    groupe = Q
    colonnes = ('numero', 'date', 'colis', 'type', 'article_avant', 'article_apres', 'statut')
    filtres = ('statut', 'type')
    champs = ['colis', 'type', 'date', 'actions'] + TESTS
    sections = [('', ['numero', 'colis', 'type', 'date', 'actions', 'statut', 'article_avant', 'article_apres']),
                ('Nouvelles spécifications (reconditionnement pour spécifications)', TESTS)]
    actions = [Action('valider', 'Valider le reconditionnement', s.valider_reconditionnement,
                      lambda o: o.statut == 'BROUILLON', style='primaire')]
    roles = QUALITE

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def formulaire(self, form, request, obj):
        form.fields['colis'].queryset = Colis.objects.filter(expedie=False)


@enregistrer
class ControlesPanier(Ressource):
    modele = ControlePanier
    slug = 'controles-panier'
    groupe = Q
    colonnes = ('numero', 'date', 'panier', 'panier__sechoir', 'p0', 'pri', 'eudr', 'statut')
    filtres = ('statut',)
    creation = False
    champs = ['p0', 'pri']
    sections = [('', ['numero', 'date', 'panier', 'panier__sechoir', 'panier__cycle_sechage', 'panier__temp_bruleur1',
                      'panier__temp_bruleur2', 'panier__temp_balles', 'p0', 'pri', 'eudr', 'statut'])]
    prefetch = tuple(f'panier__of__{chemin}' for chemin in EUDR_OF)
    actions = [Action('saisir', 'Valider les résultats', s.saisir_controle_panier, lambda c: c.statut == 'DEMANDE',
                      style='primaire')]
    roles = QUALITE

    def modifiable(self, obj):
        return obj.statut == 'DEMANDE'


@enregistrer
class ControlesReception(Ressource):
    modele = ControleReception
    slug = 'controles-reception'
    groupe = Q
    colonnes = ('ticket', 'ticket__date', 'ticket__tiers', 'ticket__poids_net', 'poids_contaminants', 'taux', 'eudr')
    recherche = ('ticket__numero', 'ticket__tiers__nom')
    creation = False
    champs = ['observations']
    sections = [('', ['ticket', 'ticket__tiers', 'ticket__lot', 'ticket__poids_net', 'poids_contaminants', 'taux', 'eudr',
                      'observations'])]
    lignes = [Lignes('Contaminants', 'contaminants', ('type', 'poids'), champs=['type', 'poids'])]
    roles = [LABO, COLLECTE, ADMIN]


@enregistrer
class EssaisDRC(Ressource):
    modele = EssaiDRC
    slug = 'essais-drc'
    groupe = Q
    colonnes = ('lot', 'date', 'poids_humide', 'poids_sec', 'drc', 'eudr')
    recherche = ('lot__numero',)
    champs = ['lot', 'date', 'poids_humide', 'poids_sec']
    sections = [('', ['lot', 'date', 'poids_humide', 'poids_sec', 'drc', 'eudr'])]
    prefetch = tuple(f'lot__{chemin}' for chemin in EUDR_LOT)
    suppression = True
    roles = QUALITE


@enregistrer
class TestsGranules(Ressource):
    modele = TestGranule
    slug = 'tests-granules'
    groupe = Q
    colonnes = ('of', 'date', 'heure', 'taille_mm', 'conforme', 'eudr')
    champs = ['of', 'date', 'heure', 'taille_mm', 'conforme', 'observations']
    sections = [('', ['of', 'date', 'heure', 'taille_mm', 'conforme', 'observations', 'eudr'])]
    prefetch = tuple(f'of__{chemin}' for chemin in EUDR_OF)
    roles = [LABO, PROD, ADMIN]


class _Param(Ressource):
    groupe = P
    roles = [ADMIN, PROD, LABO]


@enregistrer
class Centres(_Param):
    modele = CentreCharge
    slug = 'centres-charge'
    colonnes = ('usine', 'code', 'libelle', 'cout_direct', 'pct_indirect', 'frais_generaux', 'cout_unitaire',
                'unite_cout', 'temps_par_tonne', 'cadence')
    filtres = ('usine',)
    champs = ['usine', 'code', 'libelle', 'cout_direct', 'pct_indirect', 'frais_generaux', 'unite_cout',
              'temps_par_tonne', 'postes_par_jour']
    sections = [('', ['usine', 'code', 'libelle', 'postes_par_jour']),
                ('Coût opératoire', ['cout_direct', 'pct_indirect', 'frais_generaux', 'cout_unitaire', 'unite_cout',
                                     'temps_par_tonne', 'cadence'])]
    lignes = [Lignes('Postes de charge', 'postes', ('code', 'libelle', 'est_sechoir'), champs=['code', 'libelle', 'est_sechoir'])]


@enregistrer
class Seuils(_Param):
    modele = SeuilGrade
    slug = 'grille-grades'
    colonnes = ('ordre', 'article', 'test', 'minimum', 'maximum')
    filtres = ('article',)
    champs = ['article', 'ordre', 'test', 'minimum', 'maximum']
    suppression = True


@enregistrer
class Statuts(_Param):
    modele = StatutColis
    slug = 'statuts-colis'
    colonnes = ('article', 'libelle', 'par_defaut')
    filtres = ('article',)
    champs = ['article', 'libelle', 'par_defaut']
    suppression = True


@enregistrer
class Contaminants(_Param):
    modele = TypeContaminant
    slug = 'types-contaminant'
    colonnes = ('libelle',)
    champs = ['libelle']
