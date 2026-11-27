"""Écrans du socle : paramétrage, stock, comptabilité."""
from .crud import Lignes, Ressource, enregistrer
from .models import (Article, CentreGestion, Compte, Ecriture, Entrepot, Historique, Journal, MouvementStock,
                     Parametre, RegleComptable, Souche, Tiers, Usine, centres_visibles, filtrer_par_centre)

COLLECTE, PROD, LABO, LOG, MAG, COMPTA, DG, ADMIN = (
    'Collecte', 'Production', 'Laboratoire', 'Logistique export', 'Magasin produit fini', 'Comptabilité',
    'Direction', 'Administration')
ROLES = [COLLECTE, PROD, LABO, LOG, MAG, COMPTA, DG, ADMIN]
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
    colonnes = ('code', 'nom', 'type', 'telephone', 'localite', 'actif')
    filtres = ('type',)
    champs = ['code', 'type', 'nom', 'telephone', 'localite', 'mode_reglement', 'banque', 'rib', 'centre_gestion', 'actif']
    roles = [LOG, COMPTA, ADMIN]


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
    colonnes = ('code', 'designation', 'categorie', 'suivi', 'unite')
    champs = ['code', 'designation', 'categorie', 'suivi', 'unite']
    roles = [ADMIN]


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


@enregistrer
class Regles(Ressource):
    modele = RegleComptable
    slug = 'regles-comptables'
    groupe = P
    colonnes = ('evenement', 'journal', 'compte_debit', 'compte_credit')
    champs = ['evenement', 'journal', 'compte_debit', 'compte_credit', 'tiers_au_debit', 'tiers_au_credit']
    roles = [COMPTA, ADMIN]


@enregistrer
class Comptes(Ressource):
    modele = Compte
    slug = 'comptes'
    groupe = P
    colonnes = ('numero', 'libelle')
    recherche = ('numero', 'libelle')
    champs = ['numero', 'libelle']
    roles = [COMPTA, ADMIN]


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
