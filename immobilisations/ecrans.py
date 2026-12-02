"""Écrans du module 3 : immobilisations."""
from django import forms
from django.db.models import Q
from django.urls import reverse

from core.approbations import actions_circuit, autorise_circuit, roles_approbateurs
from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.models import CentreCout, Usine
from maintenance.models import Compteur
from . import services as s
from .models import (CategorieImmobilisation, DemandeAnnulationImmobilisation, DepreciationImmobilisation,
                     EcheanceAmortissement, Immobilisation, InventaireImmobilisations, ReevaluationImmobilisation,
                     SortieImmobilisation)

G = 'Immobilisations'
EQUIPE = [COMPTA, ADMIN]                 # saisie, mise en service, dotations, sorties
LECTURE = [COMPTA, ADMIN, CDG, DG]
REGLES = ['methode', 'duree', 'coefficient', 'compte_immobilisation', 'compte_en_cours', 'compte_amortissement',
          'compte_dotation', 'compte_depreciation', 'centre_cout']


@enregistrer
class Categories(Ressource):
    """Écran 3.1c — règles par défaut héritées par les immobilisations de la catégorie."""
    modele = CategorieImmobilisation
    slug = 'categories-immobilisations'
    groupe = G
    colonnes = ('code', 'libelle', 'methode', 'duree', 'taux', 'compte_immobilisation', 'compte_amortissement',
                'compte_dotation', 'centre_cout', 'creation_automatique')
    champs = ['code', 'libelle'] + REGLES + ['creation_automatique', 'actif']
    sections = [('Catégorie', ['code', 'libelle', 'creation_automatique', 'actif']),
                ('Amortissement', ['methode', 'duree', 'coefficient', 'taux']),
                ('Comptes et rattachement analytique', ['compte_immobilisation', 'compte_en_cours', 'compte_amortissement',
                                                        'compte_dotation', 'compte_depreciation', 'centre_cout'])]
    lignes = [Lignes('Immobilisations de la catégorie', 'immobilisations',
                     ('numero', 'designation', 'usine', 'date_mise_en_service', 'valeur', 'vnc', 'statut'))]
    roles = EQUIPE
    lecteurs = [CDG]


@enregistrer
class Parc(Ressource):
    """Écrans 3.1 et 3.1a — fiche immobilisation ; les règles viennent de la catégorie et restent modifiables."""
    modele = Immobilisation
    slug = 'immobilisations'
    groupe = G
    titre = 'Fiches immobilisations'
    colonnes = ('numero', 'designation', 'categorie', 'usine', 'date_mise_en_service', 'valeur_brute', 'amortissements_cumules',
                'depreciation', 'vnc', 'statut')
    recherche = ('numero', 'designation', 'numero_serie')
    filtres = ('statut', 'categorie', 'usine')
    totaux = ('valeur',)
    champs = ['designation', 'categorie', 'valeur', 'date_acquisition', 'date_mise_en_service', 'usine', 'localisation',
              'numero_serie', 'fournisseur', 'amortissements_anterieurs', 'date_reprise', 'unites_prevues', 'releve_depart',
              'compteur']
    sections = [('Immobilisation', ['numero', 'designation', 'categorie', 'statut', 'usine', 'localisation', 'numero_serie']),
                ('Acquisition', ['date_acquisition', 'valeur', 'valeur_brute', 'fournisseur', 'facture', 'bon_capex',
                                 'compte_acquisition', 'import_parc']),
                ('Amortissement', ['date_mise_en_service', 'methode', 'duree', 'coefficient', 'taux', 'amortissements_anterieurs',
                                   'date_reprise', 'amortissements_cumules', 'depreciation', 'vnc', 'fin_amortissement',
                                   'date_effet_plan']),
                ('Unités d\'œuvre', ['compteur', 'releve_depart', 'unites_prevues']),
                ('Comptes et rattachement analytique', ['compte_immobilisation', 'compte_en_cours', 'compte_amortissement',
                                                        'compte_dotation', 'compte_depreciation', 'centre_cout'])]
    lignes = [Lignes('Factures d\'origine', 'lignes_facture', ('facture', 'facture__fournisseur', 'libelle',
                                                              'valeur_immobilisee')),
              Lignes('Compléments de valeur', 'complements', ('date', 'montant', 'ligne_facture__facture',
                                                               'ligne_facture__libelle')),
              Lignes('Dépréciations', 'depreciations', ('numero', 'date', 'sens', 'montant', 'motif', 'statut')),
              Lignes('Réévaluations', 'reevaluations', ('numero', 'date', 'valeur_reevaluee', 'reference',
                                                         'amortissements_elimines', 'ecart', 'statut')),
              Lignes('Sorties', 'sorties', ('numero', 'date', 'type', 'prix_cession', 'vnc', 'resultat', 'statut')),
              Lignes('Demandes d\'annulation', 'annulations', ('numero', 'date', 'nature', 'mois', 'motif', 'statut',
                                                              'role_attendu'))]
    actions = [
        Action('service', 'Mettre en service', s.mettre_en_service, lambda i: i.statut == 'BROUILLON', style='primaire',
               champs=[('date', 'Date de mise en service (vide : celle de la fiche)', 'date', False)]),
        Action('rattacher', 'Changer le rattachement', s.rattacher, lambda i: i.statut == 'EN_SERVICE', champs=[
            ('centre_cout', 'Compte analytique', Choix(lambda: [(c.pk, str(c)) for c in CentreCout.objects.filter(actif=True)
                                                                 .exclude(type='STOCK')]), False),
            ('usine', 'Site', Choix(lambda: [(u.pk, str(u)) for u in Usine.objects.all()]), False),
            ('localisation', 'Atelier, ligne ou emplacement', 'text', False)]),
    ]
    suppression = True
    gabarit = 'immobilisations/_tableau.html'
    roles = EQUIPE
    lecteurs = [CDG]

    def queryset_liste(self, request):
        return super().queryset_liste(request).avec_valeurs()       # valeurs de chaque fiche lues dans la même requête

    def champs_pour(self, obj):
        if obj is None:                    # le compteur se choisit une fois la fiche reliée à sa fiche machine ou son véhicule
            return [c for c in self.champs if c != 'compteur']
        # Issue d'une facture, la fiche garde la valeur portée à l'actif et n'a pas d'amortissements antérieurs à reprendre.
        figes = ('valeur', 'amortissements_anterieurs', 'date_reprise') if obj.compte_acquisition_id else ()
        return [c for c in self.champs + REGLES if c not in figes]

    def sections_pour(self, obj):
        return [sec for sec in self.sections if sec[0] != 'Unités d\'œuvre' or obj.methode == 'UNITES']

    def formulaire(self, form, request, obj):
        if 'compteur' in form.fields:      # les compteurs des équipements reliés à la fiche (fiche machine ou véhicule)
            form.fields['compteur'].queryset = Compteur.objects.filter(equipement__immobilisation=obj).select_related(
                'equipement') if obj else Compteur.objects.none()

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def liens(self, obj):
        liens = []
        if obj.echeances.exists():
            liens.append(('Échéances mensuelles', reverse('liste', args=['echeances-amortissement']) + f'?immobilisation={obj.pk}'))
        if obj.statut == 'EN_SERVICE':
            liens.append(('Déprécier ou reprendre une dépréciation', reverse('creer', args=['depreciations-immobilisations'])
                          + f'?immobilisation={obj.pk}'))
            liens.append(('Réévaluer', reverse('creer', args=['reevaluations-immobilisations']) + f'?immobilisation={obj.pk}'))
        if obj.statut == 'EN_SERVICE' and not obj.sorties.filter(statut='BROUILLON').exists():
            liens.append(('Céder ou mettre au rebut', reverse('creer', args=['sorties-immobilisations'])
                          + f'?immobilisation={obj.pk}'))
        if obj.statut == 'EN_SERVICE':          # § 5.3.8 : par une demande approuvée selon son circuit
            demande = reverse('creer', args=['annulations-immobilisations']) + f'?immobilisation={obj.pk}&nature='
            if obj.echeances.filter(statut='COMPTABILISEE').exists():
                liens.append(('Demander l\'annulation de dotations', demande + 'DOTATIONS'))
            liens.append(('Demander l\'annulation de la mise en service', demande + 'MISE_EN_SERVICE'))
        return liens

    def contexte(self, obj, request):
        tableau = s.tableau_annuel(obj)
        return {'tableau': tableau, 'previsionnel': not tableau and bool(obj.date_mise_en_service) and s.tableau_previsionnel(obj),
                'suivi': s.suivi_unites(obj) if obj.methode == 'UNITES' and obj.statut != 'BROUILLON' else None}


@enregistrer
class Annulations(Ressource):
    """§ 5.3.8 — demandes d'annulation de dotations comptabilisées ou d'une mise en service, préparées depuis la fiche et
    exécutées seulement à la dernière approbation de leur circuit ; elles montrent leurs écritures d'annulation."""
    modele = DemandeAnnulationImmobilisation
    slug = 'annulations-immobilisations'
    groupe = G
    titre = 'Annulations d\'immobilisations'
    colonnes = ('numero', 'date', 'immobilisation', 'nature', 'mois', 'demandeur', 'statut', 'role_attendu')
    recherche = ('numero', 'immobilisation__numero', 'immobilisation__designation', 'motif')
    filtres = ('statut', 'nature')
    champs = ['immobilisation', 'nature', 'mois', 'motif']
    sections = [('', ['numero', 'immobilisation', 'nature', 'mois', 'date', 'motif', 'demandeur', 'statut', 'role_attendu',
                      'motif_refus', 'ecriture_mise_en_service'])]
    actions = actions_circuit(EQUIPE)
    gabarit = '_circuit.html'
    roles = EQUIPE
    lecteurs = [CDG]

    def peut_voir(self, user):
        """Comme les fiches, plus les rôles qui décident des annulations (circuits ou demandes en attente)."""
        return super().peut_voir(user) or a_role(user, list(roles_approbateurs(DemandeAnnulationImmobilisation)))

    def modifiable(self, obj):
        return obj.statut in ('BROUILLON', 'REFUSEE')

    def autorise(self, action, obj, user):
        return autorise_circuit(action, obj, user)

    def formulaire(self, form, request, obj):
        if 'immobilisation' in form.fields:      # un bien en service (celui de la demande, s'il ne l'est plus)
            form.fields['immobilisation'].queryset = Immobilisation.objects.filter(
                Q(statut='EN_SERVICE') | Q(pk=getattr(obj, 'immobilisation_id', None)))
        if 'mois' in form.fields:                # un mois se choisit comme tel (AAAA-MM)
            champ = form.fields['mois']
            champ.widget = forms.DateInput(attrs={'type': 'month', 'placeholder': 'AAAA-MM'}, format='%Y-%m')
            champ.input_formats = ['%Y-%m', '%Y-%m-%d']

    def apres_enregistrement(self, obj, request):
        if not obj.demandeur_id:
            obj.demandeur = request.user
            obj.save(update_fields=['demandeur'])

    def liens(self, obj):
        return [(f'Écriture {e.numero} du {e.date:%d/%m/%Y}', reverse('detail', args=['ecritures', e.pk])) for e in obj.ecritures()]


@enregistrer
class Echeances(Ressource):
    """Écran 3.2 — tableau d'amortissement détaillé, mois par mois."""
    modele = EcheanceAmortissement
    slug = 'echeances-amortissement'
    groupe = G
    au_menu = False
    titre = 'Échéances d\'amortissement'
    colonnes = ('date', 'immobilisation', 'montant', 'cumul', 'vnc', 'statut', 'ecriture')
    filtres = ('statut',)
    periode = 'date'
    totaux = ('montant',)
    sections = [('', ['immobilisation', 'date', 'montant', 'cumul', 'vnc', 'statut', 'ecriture'])]
    creation = False
    roles = EQUIPE
    lecteurs = [CDG]

    def queryset(self, request):
        echeances = EcheanceAmortissement.objects.select_related('immobilisation', 'ecriture')
        if request.GET.get('immobilisation', '').isdigit():
            echeances = echeances.filter(immobilisation_id=request.GET['immobilisation'])
        return echeances


@enregistrer
class Depreciations(Ressource):
    """§ 5.3.2 — dépréciation d'une immobilisation en service, ou reprise : écriture, puis plan recalculé."""
    modele = DepreciationImmobilisation
    slug = 'depreciations-immobilisations'
    groupe = G
    titre = 'Dépréciations d\'immobilisations'
    colonnes = ('numero', 'date', 'immobilisation', 'sens', 'montant', 'motif', 'statut', 'ecriture')
    recherche = ('numero', 'immobilisation__numero', 'immobilisation__designation')
    filtres = ('sens', 'statut')
    periode = 'date'
    champs = ['immobilisation', 'date', 'sens', 'montant', 'motif']
    sections = [('Dépréciation', ['numero', 'immobilisation', 'date', 'sens', 'montant', 'motif', 'statut', 'ecriture'])]
    actions = [Action('valider', 'Valider', s.valider_depreciation, lambda x: x.statut == 'BROUILLON', style='primaire',
                      confirmer='Valider ? L\'écriture est passée et le plan d\'amortissement du bien est recalculé à partir du '
                                'mois suivant.')]
    suppression = True
    roles = EQUIPE
    lecteurs = [CDG]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


@enregistrer
class Reevaluations(Ressource):
    """§ 5.3.3 — réévaluation d'une immobilisation en service : amortissements éliminés, écart au 106, plan recalculé."""
    modele = ReevaluationImmobilisation
    slug = 'reevaluations-immobilisations'
    groupe = G
    titre = 'Réévaluations d\'immobilisations'
    colonnes = ('numero', 'date', 'immobilisation', 'valeur_reevaluee', 'reference', 'amortissements_elimines', 'ecart',
                'statut', 'ecriture')
    recherche = ('numero', 'immobilisation__numero', 'immobilisation__designation', 'reference')
    filtres = ('statut',)
    periode = 'date'
    champs = ['immobilisation', 'date', 'valeur_reevaluee', 'reference']
    sections = [('Réévaluation', ['numero', 'immobilisation', 'date', 'valeur_reevaluee', 'reference', 'statut']),
                ('Écriture', ['amortissements_elimines', 'ecart', 'ecriture'])]
    actions = [Action('valider', 'Valider', s.valider_reevaluation, lambda x: x.statut == 'BROUILLON', style='primaire',
                      confirmer='Valider ? Les amortissements cumulés sont éliminés, l\'écart est porté au 106 et le plan '
                                'd\'amortissement repart de la valeur réévaluée le mois suivant.')]
    suppression = True
    roles = EQUIPE
    lecteurs = [CDG]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


@enregistrer
class Sorties(Ressource):
    """Écran 3.3 — cession ou mise au rebut."""
    modele = SortieImmobilisation
    slug = 'sorties-immobilisations'
    groupe = G
    colonnes = ('numero', 'date', 'immobilisation', 'type', 'prix_cession', 'vnc', 'resultat', 'statut')
    recherche = ('numero', 'immobilisation__numero', 'immobilisation__designation')
    filtres = ('type', 'statut')
    champs = ['immobilisation', 'date', 'type', 'prix_cession', 'acquereur', 'compte_tresorerie', 'motif']
    sections = [('Sortie', ['numero', 'immobilisation', 'date', 'type', 'motif', 'statut']),
                ('Cession', ['prix_cession', 'acquereur', 'compte_tresorerie', 'facture_client'])]
    actions = [Action('valider', 'Valider la sortie', s.valider_sortie, lambda x: x.statut == 'BROUILLON', style='primaire',
                      confirmer='Valider cette sortie ? Le bien quitte le parc, son amortissement s\'arrête et les écritures '
                                'de sortie sont comptabilisées.')]
    suppression = True
    gabarit = 'immobilisations/_sortie.html'
    roles = EQUIPE
    lecteurs = [CDG]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def contexte(self, obj, request):
        return {'apercu': obj.apercu()}


@enregistrer
class Inventaires(Ressource):
    """§ 5.3.6 — inventaire physique : préparation, feuille de comptage, saisie du comptage, clôture et état des écarts."""
    modele = InventaireImmobilisations
    slug = 'inventaires-immobilisations'
    groupe = G
    titre = 'Inventaires physiques'
    colonnes = ('numero', 'date', 'usine', 'responsable', 'statut')
    recherche = ('numero', 'observation')
    filtres = ('statut', 'usine')
    periode = 'date'
    champs = ['date', 'usine', 'responsable', 'observation']
    sections = [('Inventaire', ['numero', 'date', 'usine', 'responsable', 'statut', 'observation'])]
    lignes = [Lignes('Biens à compter', 'lignes', ('immobilisation', 'immobilisation__usine', 'designation',
                                                  'localisation_attendue', 'trouve', 'localisation', 'etat', 'observation'),
                     champs=['designation', 'trouve', 'localisation', 'etat', 'observation'],
                     editable=lambda i: i.statut == 'EN_COURS', supprimable=False,
                     actions=[Action('retirer', 'Retirer', s.retirer_ligne_inventaire,
                                     lambda l: not l.immobilisation_id and l.inventaire.statut == 'EN_COURS', style='danger',
                                     confirmer='Retirer ce bien non répertorié de l\'inventaire ?')])]
    actions = [
        Action('preparer', 'Préparer', s.preparer_inventaire, lambda i: i.statut == 'BROUILLON', style='primaire',
               confirmer='Préparer ? Les biens en service du site sont chargés, à vérifier ; le site ne change plus.'),
        Action('cloturer', 'Clôturer', s.cloturer_inventaire, lambda i: i.statut == 'EN_COURS', style='primaire',
               confirmer='Clôturer ? Les localisations constatées passent sur les fiches et l\'état des écarts est arrêté ; '
                         'les lignes ne changent plus.'),
    ]
    suppression = True
    roles = EQUIPE
    lecteurs = [CDG, DG]

    def champs_pour(self, obj):
        # Une fois les biens chargés, le site ne change plus : les lignes sont celles de ce site.
        return self.champs if obj is None or obj.statut == 'BROUILLON' else [c for c in self.champs if c != 'usine']

    def modifiable(self, obj):
        return obj.statut != 'CLOTURE'

    def formulaire(self, form, request, obj):
        if obj is None and 'responsable' in form.fields:
            form.fields['responsable'].initial = request.user.pk

    def formulaire_ligne(self, lignes, form, request, obj):
        if form.instance.immobilisation_id:        # bien attendu : sa désignation est celle de sa fiche
            form.fields['designation'].disabled = True
        else:                                      # bien non répertorié : trouvé, par définition
            form.fields.pop('trouve', None)

    def liens(self, obj):
        if obj.statut == 'BROUILLON':
            return []
        return [('Feuille de comptage', reverse('immobilisations-feuille-comptage', args=[obj.pk])),
                ('État des écarts', reverse('immobilisations-ecarts-inventaire', args=[obj.pk]))]


page(G, 'Parc des immobilisations', 'immobilisations-parc', LECTURE)
page(G, 'Dotations aux amortissements', 'immobilisations-dotations', LECTURE)
page(G, 'Importer le parc existant', 'immobilisations-import', EQUIPE)
