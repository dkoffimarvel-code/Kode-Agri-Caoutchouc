"""Écrans du socle : paramétrage, stock, comptabilité."""
from .crud import Action, Lignes, Ressource, a_role, enregistrer, page
from django.contrib import messages
from django.db.models import Case, IntegerField, Value, When

from .models import (CLES_MODES_INVENTAIRE, SANS_JOURNAL, SCHEMAS, Article, Campagne, CategorieArticle, CentreCout,
                     CentreGestion,
                     CircuitApprobation, Compte, ConfigurationFNE, Courriel, Devise, EchangeFNE,
                     Ecriture,
                     Entrepot, FormatReleve, Historique, Journal, MouvementStock, Parametre, PositionFiscale, RegleComptable,
                     Societe, Souche, Tiers, Usine, ZoneCollecte, centres_visibles, filtrer_par_centre)

COLLECTE, PROD, LABO, LOG, MAG, COMPTA, DG, ADMIN, ACHATS, MAGASIN, CDG = (
    'Collecte', 'Production', 'Laboratoire', 'Logistique export', 'Magasin produit fini', 'Comptabilité',
    'Direction', 'Administration', 'Achats', 'Magasin général', 'Contrôle de gestion')
BORNE = 'Borne de pointage'                          # compte d'une borne en mode kiosque : il ne sert qu'à pointer (§ 7.2.1)
MAINT, RESP_MAINT = 'Maintenance', 'Responsable maintenance'     # module 10 : techniciens, et qui planifie et clôture
PARC = 'Parc automobile'                             # module 11 : le gestionnaire de la flotte
ROLES = [COLLECTE, PROD, LABO, LOG, MAG, COMPTA, DG, ADMIN, ACHATS, MAGASIN, CDG, BORNE, MAINT, RESP_MAINT, PARC]
SPECS = ['p0_min', 'pri_min', 'ml_min', 'ml_max', 'imp_max', 'vm_max', 'azote_max', 'cendres_max',
         'accepte_defaut_texture']

P = 'Paramétrage'
S = 'Stock et comptabilité'


class RessourceTiers(Ressource):
    modele = Tiers
    types = ()
    recherche = ('code', 'nom', 'localite')

    def queryset(self, request):
        return filtrer_par_centre(Tiers.objects.filter(type__in=self.types), request.user)

    def concerne(self, obj):
        return obj.type in self.types

    def formulaire(self, form, request, obj):
        if 'type' in form.fields:
            form.fields['type'].choices = [c for c in Tiers.TYPES if c[0] in self.types]
        if 'centre_gestion' in form.fields:
            vus = centres_visibles(request.user)
            if vus is not None:
                form.fields['centre_gestion'].queryset = CentreGestion.objects.filter(id__in=vus, actif=True)


@enregistrer
class Fournisseurs(RessourceTiers):
    slug = 'fournisseurs'
    groupe = 'Logistique et vente'
    titre = 'Transitaires, transporteurs et fournisseurs'
    types = ('TRANSITAIRE', 'FRAIS_GENERAUX')
    colonnes = ('code', 'nom', 'type', 'telephone', 'localite', 'nom_position', 'devise', 'actif')
    filtres = ('type', 'etranger')
    champs = ['code', 'type', 'nom', 'telephone', 'courriel', 'localite', 'ncc', 'rccm', 'position_fiscale', 'compte_tiers',
              'devise', 'mode_reglement', 'banque', 'rib', 'centre_gestion', 'actif']
    roles = [LOG, COMPTA, ACHATS, ADMIN]


@enregistrer
class Souches(Ressource):
    modele = Souche
    slug = 'souches'
    groupe = P
    titre = 'Souches de numérotation'
    colonnes = ('code', 'libelle', 'prefixe', 'annee', 'longueur', 'prochain', 'raz', 'exemple', 'active')
    recherche = ('code', 'libelle')
    champs = ['code', 'libelle', 'prefixe', 'annee', 'longueur', 'prochain', 'raz', 'active']
    roles = [ADMIN]


@enregistrer
class Centres(Ressource):
    modele = CentreGestion
    slug = 'centres-gestion'
    groupe = P
    colonnes = ('code', 'libelle', 'type', 'parent', 'actif')
    champs = ['code', 'libelle', 'type', 'parent', 'utilisateurs', 'actif']
    roles = [ADMIN]


@enregistrer
class Usines(Ressource):
    modele = Usine
    slug = 'usines'
    groupe = P
    colonnes = ('code', 'libelle', 'centre_gestion')
    champs = ['code', 'libelle', 'centre_gestion']
    roles = [ADMIN]


@enregistrer
class Entrepots(Ressource):
    modele = Entrepot
    slug = 'entrepots'
    groupe = P
    colonnes = ('code', 'libelle', 'type', 'usine')
    champs = ['code', 'libelle', 'type', 'usine']
    roles = [ADMIN]


@enregistrer
class Articles(Ressource):
    modele = Article
    slug = 'articles'
    groupe = P
    colonnes = ('code', 'designation', 'categorie', 'famille', 'type_achat', 'unite', 'centre_cout', 'stock_total', 'cmup')
    recherche = ('code', 'designation')
    filtres = ('categorie', 'famille')
    champs = ['code', 'designation', 'categorie', 'suivi', 'unite', 'famille', 'type_achat', 'unite_achat',
              'poids_unitaire', 'centre_cout']
    sections = [('Article', ['code', 'designation', 'categorie', 'suivi', 'unite']),
                ('Achats de frais généraux', ['famille', 'type_achat', 'unite_achat', 'poids_unitaire', 'centre_cout',
                                              'stock_total', 'cmup'])]
    roles = [ADMIN, ACHATS]

    def formulaire(self, form, request, obj):
        # Articles stockables : centre de coûts d'achats stockés imposé, non modifiable.
        if obj and obj.stockable:
            form.fields['centre_cout'].disabled = True
        form.fields['centre_cout'].help_text = 'Imposé (centre des achats stockés) pour les articles stockables.'


@enregistrer
class Categories(Ressource):
    modele = CategorieArticle
    slug = 'categories-articles'
    groupe = P
    colonnes = ('code', 'libelle', 'type_achat', 'valorisation', 'compte_stock', 'compte_charge', 'centre_cout')
    champs = ['code', 'libelle', 'type_achat', 'valorisation', 'compte_stock', 'compte_charge', 'compte_variation', 'centre_cout']
    roles = [ADMIN, ACHATS, COMPTA]


@enregistrer
class CentresCout(Ressource):
    """Centres principaux (une activité), charges indirectes à répartir et centres de stock (§ 9.1)."""
    modele = CentreCout
    slug = 'centres-cout'
    groupe = P
    colonnes = ('code', 'libelle', 'type', 'activite', 'usine', 'zone', 'unite_oeuvre', 'actif')
    filtres = ('type', 'activite')
    champs = ['code', 'libelle', 'type', 'activite', 'usine', 'zone', 'unite_oeuvre', 'centre_gestion', 'achats_stockes', 'actif']
    sections = [('Centre de coûts', ['code', 'libelle', 'type', 'activite', 'centre_gestion', 'actif']),
                ('Axes croisés et répartition', ['usine', 'zone', 'unite_oeuvre', 'achats_stockes'])]
    roles = [ADMIN, COMPTA, CDG]

    def queryset(self, request):
        return filtrer_par_centre(CentreCout.objects.all(), request.user)


@enregistrer
class Zones(Ressource):
    modele = ZoneCollecte
    slug = 'zones-collecte'
    groupe = P
    colonnes = ('code', 'libelle', 'actif')
    champs = ['code', 'libelle', 'actif']
    roles = [ADMIN, CDG, COLLECTE]


@enregistrer
class Campagnes(Ressource):
    modele = Campagne
    slug = 'campagnes'
    groupe = P
    colonnes = ('code', 'libelle', 'date_debut', 'date_fin')
    champs = ['code', 'libelle', 'date_debut', 'date_fin']
    roles = [ADMIN, CDG]


@enregistrer
class Parametres(Ressource):
    modele = Parametre
    slug = 'parametres'
    groupe = P
    titre = 'Paramètres généraux'
    colonnes = ('libelle', 'valeur', 'cle')
    champs = ['libelle', 'valeur']
    creation = False
    roles = [ADMIN]

    def modifiable(self, obj):
        # Un mode d'inventaire ne change qu'en alignant d'abord le compte de stock (page « Régularisation des stocks »).
        return obj.cle not in CLES_MODES_INVENTAIRE

    def liens(self, obj):
        if obj.cle not in CLES_MODES_INVENTAIRE:
            return []
        from django.urls import reverse
        return [('Changer de mode d\'inventaire', reverse('regularisation_stocks'))]


@enregistrer
class Circuits(Ressource):
    """Étapes d'approbation de chaque type de demande (avenants de commande, annulations d'immobilisations…)."""
    modele = CircuitApprobation
    slug = 'circuits-approbation'
    groupe = P
    titre = 'Circuits d\'approbation'
    colonnes = ('code', 'etapes_resume')
    sections = [('', ['code', 'etapes_resume'])]
    lignes = [Lignes('Étapes — chacune attend la décision d\'un rôle, dans l\'ordre des rangs', 'etapes', ('rang', 'role'),
                     champs=['rang', 'role'])]
    creation = False
    roles = [ADMIN]
    lecteurs = []


@enregistrer
class Regles(Ressource):
    """Journal et comptes de chaque écriture automatique : le plan comptable de l'entreprise se cale ici."""
    modele = RegleComptable
    slug = 'regles-comptables'
    groupe = P
    colonnes = ('evenement', 'domaine', 'journal', 'debit', 'credit', 'centre_debit', 'centre_credit')
    champs = ['evenement', 'journal', 'compte_debit', 'compte_credit', 'centre_debit', 'centre_credit']
    sections = [('', ['evenement', 'domaine', 'journal', 'debit', 'credit']),
                ('Imputation analytique par défaut', ['centre_debit', 'centre_credit'])]
    roles = [COMPTA, ADMIN]

    def queryset(self, request):
        # Dans l'ordre des domaines de gestion plutôt que par code d'événement.
        rang = Case(*[When(evenement=code, then=Value(i)) for i, code in enumerate(SCHEMAS)], default=Value(999),
                    output_field=IntegerField())
        return RegleComptable.objects.select_related('journal', 'compte_debit', 'compte_credit', 'centre_debit',
                                                     'centre_credit').annotate(rang=rang).order_by('rang')

    def formulaire(self, form, request, obj):
        form.fields['compte_debit'].help_text = form.fields['compte_credit'].help_text = \
            'Laisser vide si le compte est déterminé ailleurs (catégorie d\'articles, compte de trésorerie, pièce).'
        if not obj:
            return
        form.fields['evenement'].disabled = True
        for cote in ('debit', 'credit'):
            champ = form.fields[f'compte_{cote}']
            champ.disabled = bool(obj.origine(cote))
            champ.help_text = f'Non paramétrable ici : {obj.origine(cote)}.' if obj.origine(cote) else ''
        if obj.evenement in SANS_JOURNAL:
            form.fields['journal'].disabled = True
            form.fields['journal'].help_text = 'Ces écarts s\'ajoutent à l\'écriture de la facture ou du règlement.'


@enregistrer
class Positions(Ressource):
    modele = PositionFiscale
    slug = 'positions-fiscales'
    groupe = P
    colonnes = ('code', 'libelle', 'etranger', 'par_defaut', 'taux_tva_achats', 'compte_tva_deductible',
                'compte_tva_immobilisations', 'taux_tva_ventes', 'compte_tva_collectee', 'code_fne')
    champs = ['code', 'libelle', 'etranger', 'par_defaut', 'taux_tva_achats', 'compte_tva_deductible',
              'compte_tva_immobilisations', 'taux_tva_ventes', 'compte_tva_collectee', 'code_fne']
    roles = [COMPTA, ADMIN]


@enregistrer
class Formats(Ressource):
    modele = FormatReleve
    slug = 'formats-releve'
    groupe = 'Comptabilité et trésorerie'
    colonnes = ('nom', 'resume')
    champs = ['nom', 'separateur', 'encodage', 'lignes_entete', 'lignes_pied', 'colonne_date', 'format_date',
              'colonne_libelle', 'colonne_reference', 'mode_montant', 'colonne_montant', 'debit_positif', 'colonne_debit',
              'colonne_credit', 'separateur_decimal']
    sections = [('Fichier', ['nom', 'separateur', 'encodage', 'lignes_entete', 'lignes_pied']),
                ('Colonnes', ['colonne_date', 'format_date', 'colonne_libelle', 'colonne_reference']),
                ('Montant', ['mode_montant', 'colonne_montant', 'debit_positif', 'colonne_debit', 'colonne_credit',
                             'separateur_decimal'])]
    lignes = [Lignes('Comptes de trésorerie qui utilisent ce format', 'comptetresorerie_set', ('code', 'libelle', 'devise'))]
    roles = [COMPTA, ADMIN]


@enregistrer
class Comptes(Ressource):
    modele = Compte
    slug = 'comptes'
    groupe = P
    colonnes = ('numero', 'libelle', 'nature', 'activite')
    recherche = ('numero', 'libelle')
    filtres = ('nature', 'activite')
    champs = ['numero', 'libelle', 'nature', 'activite']
    roles = [COMPTA, ADMIN, CDG]


@enregistrer
class Journaux(Ressource):
    modele = Journal
    slug = 'journaux'
    groupe = P
    colonnes = ('code', 'libelle')
    champs = ['code', 'libelle']
    roles = [COMPTA, ADMIN]


@enregistrer
class Mouvements(Ressource):
    modele = MouvementStock
    slug = 'mouvements-stock'
    groupe = S
    colonnes = ('date', 'reference', 'libelle', 'article', 'entrepot', 'lot', 'colis', 'quantite', 'valeur')
    recherche = ('reference', 'libelle', 'lot__numero', 'colis__numero_serie')
    filtres = ('article', 'entrepot')
    sections = [('', ['date', 'reference', 'libelle', 'article', 'entrepot', 'lot', 'colis', 'quantite', 'valeur'])]
    roles = [COMPTA, ADMIN]

    def queryset(self, request):
        qs = MouvementStock.objects.select_related('article', 'entrepot', 'lot', 'colis')
        # Le magasin « Écart DRC » n'est pas visible de tous les utilisateurs.
        return qs if self.peut_agir(request.user) else qs.exclude(entrepot__type='ECART_DRC')


@enregistrer
class Ecritures(Ressource):
    modele = Ecriture
    slug = 'ecritures'
    groupe = S
    colonnes = ('numero', 'date', 'journal', 'libelle', 'piece', 'total')
    recherche = ('numero', 'libelle', 'piece')
    filtres = ('journal',)
    sections = [('', ['numero', 'date', 'journal', 'libelle', 'piece', 'total'])]
    lignes = [Lignes('Lignes', 'lignes', ('compte', 'tiers', 'debit', 'credit', 'lettrage'))]
    roles = [COMPTA]
    lecteurs = []


@enregistrer
class Historiques(Ressource):
    modele = Historique
    slug = 'historique'
    groupe = P
    colonnes = ('date', 'utilisateur', 'objet_type', 'objet_repr', 'action', 'detail')
    recherche = ('objet_repr', 'action', 'detail')
    sections = [('', ['date', 'utilisateur', 'objet_type', 'objet_repr', 'action', 'detail'])]
    roles = [ADMIN]
    lecteurs = []


def renvoyer_courriel(courriel, user=None, data=None):
    from .notifications import envoyer
    courriel.statut, courriel.tentatives = 'A_ENVOYER', 0
    if envoyer(courriel):
        return f'Courriel envoyé à {courriel.adresse}.'
    return f'Nouvel échec : {courriel.erreur}'


@enregistrer
class Courriels(Ressource):
    """Journal des courriels de notification : ce qui est parti, ce qui attend, ce qui a échoué et pourquoi."""
    modele = Courriel
    slug = 'courriels'
    groupe = P
    titre = 'Courriels envoyés'
    colonnes = ('cree_le', 'destinataire', 'adresse', 'nature', 'sujet', 'statut', 'tentatives', 'envoye_le')
    filtres = ('statut', 'nature')
    recherche = ('sujet', 'adresse')
    sections = [('', ['destinataire', 'adresse', 'nature', 'sujet', 'statut', 'tentatives', 'cree_le', 'envoye_le', 'erreur']),
                ('Message', ['corps'])]
    creation = False
    roles = [ADMIN]
    actions = [Action('renvoyer', 'Renvoyer maintenant', renvoyer_courriel, lambda c: c.statut != 'ENVOYE', style='primaire')]

    def peut_voir(self, user):
        # Les messages reprennent des décisions RH (congés, missions) : l'administration seule les consulte.
        return a_role(user, [ADMIN])


@enregistrer
class Identite(Ressource):
    """L'en-tête et les mentions légales de tous les documents imprimés (factures, décomptes, bulletins…)."""
    modele = Societe
    slug = 'societe'
    groupe = P
    titre = 'Identité de l\'entreprise'
    colonnes = ('raison_sociale', 'forme_juridique', 'ncc', 'rccm', 'regime_imposition', 'ville')
    champs = ['raison_sociale', 'sigle', 'forme_juridique', 'capital', 'devise', 'activite', 'adresse', 'boite_postale', 'ville',
              'pays', 'telephone', 'courriel', 'site_web', 'rccm', 'ncc', 'regime_imposition', 'centre_impots', 'cnps', 'banque',
              'rib', 'swift', 'logo', 'pied_de_page']
    sections = [('Identité', ['raison_sociale', 'sigle', 'forme_juridique', 'capital', 'devise', 'activite']),
                ('Siège et contacts', ['adresse', 'boite_postale', 'ville', 'pays', 'telephone', 'courriel', 'site_web']),
                ('Identifiants fiscaux et sociaux', ['rccm', 'ncc', 'regime_imposition', 'centre_impots', 'cnps']),
                ('Coordonnées bancaires imprimées sur les factures', ['banque', 'rib', 'swift']),
                ('Documents imprimés', ['logo', 'pied_de_page'])]
    creation = False
    roles = [ADMIN]

    def queryset(self, request):
        Societe.courante()
        return Societe.objects.all()

    def formulaire(self, form, request, obj):
        """La devise de tenue se choisit tant que la comptabilité est vide ; ensuite le champ est figé et son aide dit
        pourquoi (un envoi forcé garde la valeur enregistrée)."""
        verrou = obj.verrou_devise() if obj is not None and obj.pk else None
        if verrou and 'devise' in form.fields:
            form.fields['devise'].disabled = True
            form.fields['devise'].help_text = verrou

    def apres_enregistrement(self, obj, request):
        if getattr(obj, 'suivi', ''):                     # la devise de tenue a changé : ce qui l'a suivie
            messages.info(request, obj.suivi)


@enregistrer
class Devises(Ressource):
    """Le référentiel des devises : code ISO, symbole, décimales et noms en toutes lettres (montants des factures)."""
    modele = Devise
    slug = 'devises'
    groupe = P
    titre = 'Devises'
    colonnes = ('code', 'libelle', 'symbole', 'decimales')
    recherche = ('code', 'libelle')
    champs = ['code', 'libelle', 'symbole', 'decimales', 'unite', 'unites', 'sous_unite', 'sous_unites', 'apres_million']
    sections = [('Devise', ['code', 'libelle', 'symbole', 'decimales']),
                ('En toutes lettres', ['unite', 'unites', 'sous_unite', 'sous_unites', 'apres_million'])]
    roles = [ADMIN, COMPTA]

    def champs_pour(self, obj):
        """Le code est la clé de la devise : il se saisit à la création et ne se change plus."""
        return self.champs if obj is None else self.champs[1:]


@enregistrer
class ConfigurationFne(Ressource):
    """Raccordement à la plateforme FNE de la DGI : mode, adresses, établissement, point de vente. La clé API se définit
    dans l'environnement du serveur (KODE_FNE_API_KEY)."""
    modele = ConfigurationFNE
    slug = 'configuration-fne'
    groupe = P
    titre = 'Facture normalisée électronique (FNE)'
    colonnes = ('mode', 'etablissement', 'point_de_vente', 'cle', 'solde_stickers', 'solde_le')
    champs = ['mode', 'url_test', 'url_production', 'etablissement', 'point_de_vente', 'montants_devise', 'delai', 'visuel']
    sections = [('Raccordement', ['mode', 'url_test', 'url_production', 'cle', 'delai']),
                ('Émetteur déclaré à la DGI', ['etablissement', 'point_de_vente']),
                ('Factures', ['montants_devise', 'visuel']),
                ('Stickers', ['solde_stickers', 'alerte_stickers', 'solde_le'])]
    creation = False
    roles = [COMPTA, ADMIN]

    def queryset(self, request):
        ConfigurationFNE.courante()
        return ConfigurationFNE.objects.all()

    def liens(self, obj):
        from django.urls import reverse
        return [('Suivi de la certification', reverse('fne-suivi'))]


@enregistrer
class EchangesFne(Ressource):
    """Journal des échanges avec la plateforme FNE : chaque requête, sa réponse et son statut."""
    modele = EchangeFNE
    slug = 'echanges-fne'
    groupe = P
    titre = 'Échanges avec la FNE'
    colonnes = ('date', 'operation', 'document', 'statut_http', 'succes', 'utilisateur')
    filtres = ('operation', 'succes')
    recherche = ('document',)
    sections = [('', ['date', 'operation', 'document', 'url', 'statut_http', 'succes', 'utilisateur']),
                ('Requête et réponse', ['requete', 'reponse'])]
    creation = False
    roles = [COMPTA, ADMIN]
    lecteurs = []


page(P, 'Suivi de la certification FNE', 'fne-suivi', [COMPTA, ADMIN])
