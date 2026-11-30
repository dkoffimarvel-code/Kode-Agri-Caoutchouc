"""Écrans du module 9 : contrôle de gestion."""
from django.urls import reverse

from core.crud import Action, Choix, Lignes, Ressource, enregistrer, page
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.models import (RUBRIQUES, Article, Campagne, CentreCout, EcritureAnalytique, Usine, ZoneCollecte)
from . import services as s
from .models import (AnalyseEcart, AnneePlan, BonCapex, Budget, BusinessPlan, CoutStandard, Indicateur, LigneBudgetDetail,
                     Repartition, UniteOeuvre)

G = 'Contrôle de gestion'
CONTROLE = [CDG, ADMIN]                 # saisie et routines
LECTURE = [CDG, ADMIN, COMPTA, DG]      # consultation du reporting
INCHANGE = 'vide : inchangé'


def _choix(modele, **filtres):
    """Liste déroulante d'un axe pour une correction : « aucun » le vide, laisser vide ne le change pas."""
    return Choix(lambda: [(s.AUCUN, '— aucun —')] + [(o.pk, str(o)) for o in modele.objects.filter(**filtres)])


# ---------------------------------------------------------------- Comptabilité analytique (écran 9.1)

@enregistrer
class Analytique(Ressource):
    """Journal analytique : chaque écriture garde le détail de l'opération d'origine, exploitable en zoom."""
    modele = EcritureAnalytique
    slug = 'journal-analytique'
    groupe = G
    colonnes = ('date', 'piece', 'libelle', 'compte', 'activite', 'centre_cout', 'grade', 'quantite', 'montant', 'sequence')
    recherche = ('piece', 'libelle', 'ligne__ecriture__numero', 'compte__numero')
    filtres = ('activite', 'centre_cout', 'campagne', 'usine', 'zone', 'grade')
    periode = 'date'
    totaux = ('montant',)
    sections = [('Opération d\'origine', ['date', 'piece', 'origine_libelle', 'libelle', 'compte', 'article', 'quantite',
                                          'cout_unitaire', 'montant', 'montant_ttc', 'sequence', 'deversement_direct']),
                ('Axes analytiques', ['activite', 'centre_cout', 'campagne', 'usine', 'zone', 'grade'])]
    actions = [Action('corriger', 'Corriger l\'affectation', s.corriger, lambda e: e.origine != 'REPARTITION', champs=[
        ('centre_cout', f'Centre de coûts ({INCHANGE})', _choix(CentreCout, actif=True), False),
        ('activite', f'Activité ({INCHANGE})', [(s.AUCUN, '— celle du centre ou du compte —')] + RUBRIQUES, False),
        ('usine', f'Usine / site ({INCHANGE})', _choix(Usine), False),
        ('zone', f'Zone de collecte ({INCHANGE})', _choix(ZoneCollecte), False),
        ('grade', f'Grade ({INCHANGE})', _choix(Article, categorie__in=('PF', 'DECLASSE')), False),
        ('campagne', f'Campagne ({INCHANGE})', _choix(Campagne), False),
        ('montant', 'Montant à réaffecter (vide : toute l\'écriture)', 'number', False)])]
    roles = CONTROLE
    lecteurs = [COMPTA]

    def queryset(self, request):
        qs = EcritureAnalytique.objects.select_related('compte', 'centre_cout', 'grade', 'usine', 'ligne__ecriture')
        if request.GET.get('compte'):
            qs = qs.filter(compte_id=request.GET['compte'])
        if request.GET.get('attente'):                       # charges indirectes à répartir, achats stockés
            qs = qs.filter(activite='', compte__nature__in=s.RESULTAT)
        if request.GET.get('resultat'):                      # tout ce qui entre dans le résultat de gestion
            qs = qs.exclude(activite='')
        return qs

    def liens(self, obj):
        if not obj.ligne_id:
            return []
        return [('Imputations de cette écriture', reverse('liste', args=['journal-analytique']) + f'?q={obj.sequence()}'),
                ('Écriture comptable d\'origine', reverse('detail', args=['ecritures', obj.ligne.ecriture_id]))]


@enregistrer
class Unites(Ressource):
    """Écran 9.2 — saisie quotidienne des unités d'œuvre par charge indirecte et centre consommateur."""
    modele = UniteOeuvre
    slug = 'unites-oeuvre'
    groupe = G
    colonnes = ('date', 'charge', 'centre', 'quantite', 'unite', 'commentaire')
    filtres = ('charge', 'centre')
    periode = 'date'
    totaux = ('quantite',)
    champs = ['date', 'charge', 'centre', 'quantite', 'commentaire']
    suppression = True
    roles = CONTROLE


@enregistrer
class Repartitions(Ressource):
    modele = Repartition
    slug = 'repartitions'
    groupe = G
    au_menu = False
    colonnes = ('numero', 'periode', 'charge', 'unites', 'montant', 'statut')
    filtres = ('charge',)
    sections = [('', ['numero', 'periode', 'charge', 'unites', 'montant', 'statut'])]
    lignes = [Lignes('Clé de répartition', 'cles', ('centre', 'unites', 'pourcentage', 'montant'))]
    creation = False
    roles = CONTROLE
    lecteurs = [COMPTA]

    def liens(self, obj):
        return [('Écritures de répartition', reverse('liste', args=['journal-analytique']) + f'?q={obj.numero}'),
                ('Affectation des coûts du mois', reverse('gestion-repartition') + f'?mois={obj.mois:%Y-%m}')]


# ---------------------------------------------------------------- Budget (écrans 9.3)

def _brouillon(b):
    return b.statut == 'BROUILLON'


@enregistrer
class Budgets(Ressource):
    """Écran 9.3 — budget : élaboration, validation en deux temps, verrouillage, révision."""
    modele = Budget
    slug = 'budgets'
    groupe = G
    colonnes = ('numero', 'annee', 'libelle', 'type', 'produits', 'charges', 'resultat', 'investissements', 'statut', 'reference')
    filtres = ('type', 'statut')
    champs = ['annee', 'libelle', 'type', 'note_cadrage']
    sections = [('Budget', ['numero', 'annee', 'libelle', 'type', 'revision_de', 'statut', 'reference', 'motif_rejet',
                            'date_validation', 'valide_par']),
                ('Note de cadrage budgétaire', ['note_cadrage']),
                ('Couche consolidée', ['produits', 'charges', 'resultat', 'investissements', 'a_consolider'])]
    suppression = True
    gabarit = 'gestion/_budget.html'
    actions = [
        Action('maquette', 'Générer la maquette', s.generer_maquette, _brouillon, champs=[
            ('annee_source', 'Exercice des réalisés (vide : l\'exercice précédent)', 'number', False),
            ('centre', 'Centre budgétaire (vide : tous)', Choix(lambda: [(c.pk, str(c)) for c in CentreCout.objects.filter(
                type='PRINCIPAL', actif=True)]), False),
            ('evolution', 'Évolution appliquée aux montants (%)', 'number', False)]),
        Action('ligne', 'Ajouter une ligne mensualisée', s.ajouter_ligne_mensualisee, _brouillon, champs=[
            ('compte', 'Compte général', Choix(s.comptes_budgetables), True),
            ('centre', 'Centre budgétaire', Choix(lambda: [(c.pk, str(c)) for c in CentreCout.objects.filter(
                type='PRINCIPAL', actif=True)]), False),
            ('grade', 'Grade', Choix(lambda: [(a.pk, str(a)) for a in s.grades()]), False),
            ('usine', 'Usine / site', Choix(lambda: [(u.pk, str(u)) for u in Usine.objects.all()]), False),
            ('libelle', 'Libellé', 'text', True),
            ('quantite', 'Quantité annuelle', 'number', False), ('prix', 'Prix unitaire', 'number', False),
            ('montant', 'Montant annuel (vide : quantité × prix)', 'number', False),
            ('mois', 'Mois (vide : réparti sur les douze mois)', [(i, m) for i, m in enumerate(s.MOIS, start=1)], False)]),
        Action('consolider', 'Consolider', s.consolider, _brouillon),
        Action('soumettre', 'Consolider et soumettre', s.soumettre_budget, _brouillon, style='primaire',
               confirmer='Soumettre ce budget au comité de direction ? Il ne sera plus modifiable pendant sa validation.'),
        Action('codir', 'Valider en comité de direction', s.valider_codir, lambda b: b.statut == 'SOUMIS', style='primaire',
               roles=[DG, ADMIN]),
        Action('valider', 'Valider (conseil d\'administration)', s.valider_budget, lambda b: b.statut == 'VALIDE_CODIR',
               style='primaire', roles=[DG, ADMIN],
               confirmer='Valider ce budget ? Il sera verrouillé : toute évolution passera par une révision.'),
        Action('rejeter', 'Renvoyer en préparation', s.rejeter_budget, lambda b: b.statut in ('SOUMIS', 'VALIDE_CODIR'),
               champs=[('motif', 'Arbitrage demandé', 'text', True)], roles=[DG, ADMIN]),
        Action('reviser', 'Réviser (nouvelle version)', s.reviser_budget, lambda b: b.statut == 'VALIDE'),
        Action('capex', 'Planifier les bons CAPEX', s.planifier_bons_capex, lambda b: b.statut == 'VALIDE'),
    ]
    roles = CONTROLE
    lecteurs = [COMPTA]

    def modifiable(self, obj):
        return obj.modifiable()

    def liens(self, obj):
        liens = [('Budget consolidé et états', reverse('gestion-budget', args=[obj.pk])),
                 ('Couche de détail', reverse('liste', args=['budget-details']) + f'?budget={obj.pk}'),
                 ('Exporter (Excel)', reverse('gestion-budget-export', args=[obj.pk]))]
        if obj.statut == 'VALIDE':
            liens.append(('Suivi budget / réalisé', reverse('gestion-suivi-budget') + f'?budget={obj.pk}'))
        return liens


@enregistrer
class DetailsBudget(Ressource):
    """Couche de détail : écritures et écritures articles, saisies, importées ou reprises des réalisés."""
    modele = LigneBudgetDetail
    slug = 'budget-details'
    groupe = G
    au_menu = False
    titre = 'Budget — couche de détail'
    colonnes = ('budget', 'compte', 'centre_cout', 'activite', 'grade', 'usine', 'periode', 'libelle', 'quantite',
                'prix_unitaire', 'montant', 'source')
    recherche = ('libelle', 'compte__numero', 'compte__libelle')
    filtres = ('budget', 'centre_cout', 'activite', 'mois', 'source')
    totaux = ('montant',)
    champs = ['budget', 'compte', 'centre_cout', 'activite', 'grade', 'usine', 'zone', 'article', 'mois', 'libelle',
              'quantite', 'prix_unitaire', 'montant']
    sections = [('Ligne de détail', ['budget', 'libelle', 'periode', 'quantite', 'prix_unitaire', 'montant', 'source',
                                     'annee_source']),
                ('Clé budgétaire', ['compte', 'centre_cout', 'activite', 'grade', 'usine', 'zone', 'article'])]
    suppression = True
    roles = CONTROLE
    lecteurs = [COMPTA]

    def queryset(self, request):
        qs = LigneBudgetDetail.objects.select_related('budget', 'compte', 'centre_cout', 'grade', 'usine')
        if request.GET.get('cle'):                           # zoom depuis un montant consolidé : la clé exacte
            for axe in ('compte', 'centre_cout', 'grade', 'usine', 'zone'):
                qs = qs.filter(**{f'{axe}_id': request.GET.get(axe) or None})
        return qs

    def modifiable(self, obj):
        return obj.budget.modifiable()

    def formulaire(self, form, request, obj):
        form.fields['budget'].queryset = Budget.objects.filter(statut='BROUILLON')
        form.fields['montant'].required = False

    def liens(self, obj):
        if obj.source != 'MAQUETTE':
            return []
        return [(f'Écritures analytiques d\'origine ({s.ecritures_d_origine(obj).count()})', s.url_origine(obj))]


@enregistrer
class Analyses(Ressource):
    """Écran 9.4 — chaque écart significatif est commenté et rattaché à un plan d'action."""
    modele = AnalyseEcart
    slug = 'analyses-ecarts'
    groupe = G
    colonnes = ('budget', 'mois', 'activite', 'compte', 'ecart', 'responsable', 'echeance', 'statut')
    filtres = ('budget', 'activite', 'statut')
    champs = ['budget', 'mois', 'activite', 'compte', 'ecart', 'commentaire', 'plan_action', 'responsable', 'echeance', 'statut']
    suppression = True
    roles = CONTROLE
    lecteurs = [COMPTA]


def _disponible(b):
    return b.statut == 'APPROUVE'


@enregistrer
class BonsCapex(Ressource):
    """Écran 9.3 quater — bons à budgétiser : dotation, engagé, réalisé, disponible."""
    modele = BonCapex
    slug = 'bons-capex'
    groupe = G
    colonnes = ('numero', 'libelle', 'compte', 'periode', 'dotation', 'engage', 'realise', 'disponible', 'statut')
    recherche = ('numero', 'libelle')
    filtres = ('statut', 'budget')
    totaux = ('dotation',)
    champs = ['budget', 'libelle', 'nature', 'compte', 'usine', 'dotation', 'periode']
    sections = [('Investissement', ['numero', 'budget', 'libelle', 'nature', 'compte', 'usine', 'periode', 'statut']),
                ('Suivi', ['dotation', 'engage', 'realise', 'disponible'])]
    lignes = [Lignes('Commandes rattachées (engagement)', 'commandes', ('numero', 'date', 'fournisseur', 'total_fcfa', 'statut')),
              Lignes('Immobilisations créées', 'immobilisations', ('numero', 'designation', 'categorie', 'valeur', 'statut'))]
    actions = [Action('approuver', 'Approuver', s.approuver_capex, lambda b: b.statut == 'BROUILLON', style='primaire',
                      roles=[DG, ADMIN]),
               Action('cloturer', 'Clôturer', s.cloturer_capex, _disponible,
                      confirmer='Clôturer ce bon ? Plus aucune commande ne pourra l\'engager.')]
    suppression = True
    roles = CONTROLE
    lecteurs = [COMPTA, 'Achats']

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


# ---------------------------------------------------------------- Standards et indicateurs

@enregistrer
class Standards(Ressource):
    modele = CoutStandard
    slug = 'couts-standards'
    groupe = G
    colonnes = ('campagne', 'prix_fdt', 'rendement', 'matiere', 'usinage', 'mise_a_fob', 'cout_fob', 'cout_complet')
    champs = ['campagne', 'prix_fdt', 'rendement', 'usinage', 'mise_a_fob', 'frais_vente', 'administratif']
    sections = [('Standards de la campagne', ['campagne', 'prix_fdt', 'rendement', 'usinage', 'mise_a_fob', 'frais_vente',
                                             'administratif']),
                ('Cascade standard (F par kg)', ['matiere', 'cout_production', 'cout_fob', 'cout_complet'])]
    roles = CONTROLE


@enregistrer
class Indicateurs(Ressource):
    modele = Indicateur
    slug = 'indicateurs'
    groupe = G
    titre = 'Indicateurs — cibles et seuils d\'alerte'
    colonnes = ('code', 'unite', 'cible', 'seuil', 'sens', 'definition')
    champs = ['cible', 'seuil']
    sections = [('', ['code', 'definition', 'unite', 'cible', 'seuil', 'sens'])]
    creation = False
    roles = CONTROLE


# ---------------------------------------------------------------- Business plan (§ 9.2.5)

@enregistrer
class Plans(Ressource):
    modele = BusinessPlan
    slug = 'business-plans'
    groupe = G
    au_menu = False
    colonnes = ('libelle', 'devise', 'taux_change', 'indexation_fdt', 'marge_cible')
    champs = ['libelle', 'devise', 'taux_change', 'indexation_fdt', 'marge_cible', 'commentaire']
    lignes = [Lignes('Années du plan — cliquer sur une année pour ses volumes par grade', 'annees',
                     ('annee', 'tonnage_fdt', 'rendement', 'prix_fdt', 'usinage_variable', 'usinage_fixe', 'mise_a_fob',
                      'administratif', 'investissements', 'mix'),
                     champs=['annee', 'tonnage_fdt', 'rendement', 'prix_fdt', 'usinage_variable', 'usinage_fixe', 'mise_a_fob',
                             'frais_vente', 'administratif', 'investissements', 'financement_campagne'])]
    suppression = True
    roles = CONTROLE

    def liens(self, obj):
        return [('Projection et scénarios', reverse('gestion-business-plan') + f'?plan={obj.pk}')]


@enregistrer
class AnneesPlan(Ressource):
    modele = AnneePlan
    slug = 'annees-plan'
    groupe = G
    au_menu = False
    colonnes = ('plan', 'annee', 'tonnage_fdt', 'rendement', 'prix_fdt', 'mix')
    champs = ['annee', 'tonnage_fdt', 'rendement', 'prix_fdt', 'usinage_variable', 'usinage_fixe', 'mise_a_fob', 'frais_vente',
              'administratif', 'investissements', 'financement_campagne']
    sections = [('Hypothèses de l\'année', ['plan', 'annee', 'tonnage_fdt', 'rendement', 'prix_fdt', 'usinage_variable',
                                            'usinage_fixe', 'mise_a_fob', 'frais_vente', 'administratif', 'investissements',
                                            'financement_campagne'])]
    lignes = [Lignes('Volumes par grade', 'volumes', ('grade', 'part', 'prix_vente'), champs=['grade', 'part', 'prix_vente'])]
    creation = False
    roles = CONTROLE


for titre, nom in (('Tableau de bord de pilotage', 'gestion-tableau-de-bord'),
                   ('Compte de résultat de gestion', 'gestion-resultat'), ('Reporting des coûts', 'gestion-couts'),
                   ('Suivi budget / réalisé', 'gestion-suivi-budget'), ('Tableau de trésorerie glissant', 'gestion-tresorerie'),
                   ('Business plan et scénarios', 'gestion-business-plan')):
    page(G, titre, nom, LECTURE)
for titre, nom in (('Affectation des coûts — répartition', 'gestion-repartition'),
                   ('Clôture de gestion — réconciliation', 'gestion-reconciliation')):
    page(G, titre, nom, CONTROLE + [COMPTA])
