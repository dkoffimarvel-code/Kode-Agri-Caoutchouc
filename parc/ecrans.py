"""Écrans du module 11 — gestion du parc automobile."""
from django.urls import reverse

from core.crud import Action, Lignes, Ressource, enregistrer, page
from core.ecrans import ACHATS, ADMIN, CDG, COLLECTE, COMPTA, DG, LOG, MAINT, P, PARC, RESP_MAINT
from core.models import CentreCout, Tiers
from maintenance import services as ms
from maintenance.models import OrdreTravail
from . import indicateurs as ind
from . import services as ps
from .models import Plein, ReleveCarburant, TypeDocument, Vehicule

G = 'Parc automobile'
GESTIONNAIRES = ps.GESTIONNAIRES
ATELIER = [MAINT, RESP_MAINT]
LECTEURS = ATELIER + [CDG, DG, COMPTA, ACHATS, COLLECTE, LOG]


@enregistrer
class Vehicules(Ressource):
    """Écran 11.1 — fiche véhicule : identité, usage, compteur, documents réglementaires, pleins, entretien et coût."""
    modele = Vehicule
    slug = 'vehicules'
    groupe = G
    titre = 'Véhicules et engins'
    pieces = True
    colonnes = ('immatriculation', 'designation', 'categorie', 'conducteur', 'releve_affiche', 'etat')
    recherche = ('immatriculation', 'marque', 'modele', 'conducteur__nom')
    filtres = ('categorie', 'type', 'actif')
    champs = ['immatriculation', 'type', 'categorie', 'marque', 'modele', 'numero_chassis', 'annee', 'compteur', 'capacite', 'carburant',
              'reservoir', 'consommation_reference', 'usine', 'centre_cout', 'zone', 'immobilisation', 'criticite', 'conducteur', 'actif']
    sections = [('Identification', ['immatriculation', 'type', 'marque', 'modele', 'numero_chassis', 'annee', 'etat']),
                ('Usage et capacité', ['categorie', 'capacite', 'conducteur', 'zone']),
                ('Compteur et carburant', ['compteur', 'releve_affiche', 'carburant', 'reservoir', 'consommation_affichee']),
                ('Rattachement', ['usine', 'centre_cout', 'immobilisation', 'criticite', 'actif'])]
    lignes = [
        Lignes('Documents réglementaires', 'documents', ('type', 'numero', 'delivre_par', 'date_debut', 'date_echeance', 'montant', 'statut'),
               champs=['type', 'numero', 'delivre_par', 'date_debut', 'date_echeance', 'montant']),
        Lignes('Conducteurs titulaires', 'titularites', ('conducteur', 'debut', 'fin'), ajout=False, supprimable=False),
    ]
    actions = [Action('relever', 'Relever le compteur', ps.relever, roles=GESTIONNAIRES + ATELIER,
                      champs=[('date', 'Date du relevé', 'date', True), ('valeur', 'Kilométrage ou heures-moteur (cumul)', 'number', True)])]
    roles = GESTIONNAIRES
    lecteurs = LECTEURS
    gabarit = 'parc/_vehicule.html'

    def queryset(self, request):
        return Vehicule.objects.select_related('conducteur', 'centre_cout', 'usine', 'zone', 'equipement')

    def formulaire(self, form, request, obj):
        form.fields['conducteur'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['centre_cout'].queryset = CentreCout.objects.filter(type__in=('PRINCIPAL', 'INDIRECT'), actif=True)

    def liens(self, obj):
        return [('Signaler une panne', reverse('creer', args=['demandes-intervention']) + f'?equipement={obj.equipement_id}'),
                ('Saisir un plein', reverse('creer', args=['pleins']) + f'?vehicule={obj.pk}')]

    def contexte(self, obj, request):
        jour = ms.aujourd_hui()
        ordres = OrdreTravail.objects.filter(equipement=obj.equipement).select_related('type', 'technicien')
        pleins = list(obj.pleins.filter(statut='VALIDE').order_by('-compteur', '-id')[:10])
        return {'non_conformites': obj.non_conformites(jour), 'plans': obj.equipement.plans.select_related('type', 'compteur'),
                'ordres': ordres[:20], 'pleins': [(p, ind.consommation(p), ind.derive(p)) for p in pleins], 'unite_conso': ind.unite_conso(obj),
                'cout': ind.cout_de_revient(obj, jour.replace(month=1, day=1), jour)}


@enregistrer
class Pleins(Ressource):
    """Écran 11.3 — plein de carburant : à la cuve (sortie de stock), à la carte ou au bon, ou en espèces."""
    modele = Plein
    slug = 'pleins'
    groupe = G
    colonnes = ('numero', 'date', 'vehicule', 'quantite', 'compteur', 'source', 'montant', 'statut')
    recherche = ('numero', 'vehicule__immatriculation', 'carte')
    filtres = ('statut', 'source', 'vehicule')
    periode = 'date'
    totaux = ('quantite', 'montant')
    champs = ['vehicule', 'date', 'compteur', 'quantite', 'complet', 'source', 'fournisseur', 'carte', 'prix_unitaire', 'conducteur',
              'zone']
    sections = [('Plein', ['numero', 'vehicule', 'date', 'compteur', 'quantite', 'complet', 'statut']),
                ('Source et coût', ['source', 'fournisseur', 'carte', 'prix_unitaire', 'montant', 'sortie']),
                ('Imputation', ['conducteur', 'zone', 'saisi_par'])]
    actions = [Action('valider', 'Valider le plein', ps.valider_plein, lambda p: p.statut == 'SAISI', style='primaire')]
    roles = GESTIONNAIRES
    lecteurs = [RESP_MAINT, CDG, DG, COMPTA]
    suppression = True

    def queryset(self, request):
        return Plein.objects.select_related('vehicule', 'fournisseur', 'conducteur', 'zone')

    def modifiable(self, obj):
        return obj.statut == 'SAISI'

    def initial(self, request):
        return {'date': ms.aujourd_hui(), **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['vehicule'].queryset = Vehicule.objects.filter(actif=True)
        form.fields['fournisseur'].queryset = Tiers.objects.filter(type='FRAIS_GENERAUX', actif=True)
        form.fields['conducteur'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)


@enregistrer
class RelevesCarburant(Ressource):
    """§ 11.3 — relevé des pleins à la carte ou au bon : importé, rapproché des pleins saisis, puis facturé."""
    modele = ReleveCarburant
    slug = 'releves-carburant'
    groupe = G
    titre = 'Relevés de cartes carburant'
    colonnes = ('numero', 'date', 'fournisseur', 'reference', 'total', 'statut')
    recherche = ('numero', 'reference', 'fournisseur__nom')
    filtres = ('statut',)
    champs = ['fournisseur', 'reference', 'date']
    sections = [('Relevé', ['numero', 'fournisseur', 'reference', 'date', 'total', 'statut', 'facture'])]
    lignes = [Lignes('Lignes du relevé', 'lignes', ('date', 'immatriculation', 'carte', 'quantite', 'montant', 'plein', 'ecart'),
                     champs=['date', 'immatriculation', 'carte', 'quantite', 'montant'], editable=lambda r: r.statut == 'A_RAPPROCHER')]
    actions = [Action('rapprocher', 'Rapprocher des pleins', ps.rapprocher, lambda r: r.statut != 'FACTURE', style='primaire',
                      roles=GESTIONNAIRES + ps.COMPTABLES),
               Action('facturer', 'Préparer la facture', ps.facturer, lambda r: r.statut == 'RAPPROCHE', style='primaire',
                      roles=ps.COMPTABLES)]
    roles = GESTIONNAIRES + ps.COMPTABLES
    lecteurs = [CDG, DG]

    def modifiable(self, obj):
        return obj.statut == 'A_RAPPROCHER'

    def formulaire(self, form, request, obj):
        form.fields['fournisseur'].queryset = Tiers.objects.filter(type='FRAIS_GENERAUX', actif=True)

    def liens(self, obj):
        if obj.statut == 'A_RAPPROCHER':
            return [('Importer le fichier du relevé', reverse('parc-import-releve', args=[obj.pk]))]
        return []


@enregistrer
class TypesDocuments(Ressource):
    modele = TypeDocument
    slug = 'types-documents'
    groupe = P
    titre = 'Documents réglementaires des véhicules'
    colonnes = ('code', 'libelle', 'concerne', 'a_echeance', 'obligatoire', 'delai_alerte', 'actif')
    champs = ['code', 'libelle', 'concerne', 'a_echeance', 'obligatoire', 'delai_alerte', 'actif']
    roles = GESTIONNAIRES
    lecteurs = [RESP_MAINT, DG]


page(G, 'Consommation de carburant', 'parc-carburant', GESTIONNAIRES + [RESP_MAINT, CDG, DG, COMPTA])
page(G, 'Échéancier des documents', 'parc-echeancier', GESTIONNAIRES + [DG, LOG, COLLECTE])
page(G, 'Coût de revient des véhicules', 'parc-couts', GESTIONNAIRES + [CDG, DG, COMPTA])
