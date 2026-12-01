"""Écrans du module 11 — gestion du parc automobile."""
from django.urls import reverse

from core.crud import Action, Lignes, Ressource, enregistrer, page
from core.ecrans import ACHATS, CDG, COLLECTE, COMPTA, DG, LOG, MAINT, P, RESP_MAINT
from core.models import CentreCout, Tiers
from maintenance import services as ms
from maintenance.models import OrdreTravail
from . import affectations as pa
from . import indicateurs as ind
from . import prestations as pp
from . import services as ps
from .models import Affectation, Incident, Plein, ReleveCarburant, TypeDocument, Vehicule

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
        Lignes('Affectations', 'affectations', ('numero', 'type_mission', 'depart_prevu', 'conducteur', 'destination', 'parcouru', 'statut'),
               ajout=False, supprimable=False),
        Lignes('Incidents et sinistres', 'incidents', ('date', 'nature', 'conducteur', 'lieu', 'description', 'demande'), ajout=False,
               supprimable=False),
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
                ('Saisir un plein', reverse('creer', args=['pleins']) + f'?vehicule={obj.pk}'),
                ('Affecter à une mission', reverse('creer', args=['affectations']) + f'?vehicule={obj.pk}&conducteur={obj.conducteur_id or ""}'),
                ('Déclarer un incident', reverse('creer', args=['incidents']) + f'?vehicule={obj.pk}')]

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


KM = [('km', 'Compteur (kilomètres ou heures-moteur)', 'number', False), ('date', 'Date (vide : aujourd\'hui)', 'date', False),
      ('heure', 'Heure (vide : maintenant)', 'time', False)]


@enregistrer
class Affectations(Ressource):
    """Écran 11.5 — affectation conducteur / mission : véhicule, conducteur, mission, période prévue et réelle, kilométrage,
    incidents, ordre de mission ; ou tournée confiée à un transporteur."""
    modele = Affectation
    slug = 'affectations'
    groupe = G
    titre = 'Affectations et missions'
    colonnes = ('numero', 'type_mission', 'depart_prevu', 'vehicule', 'conducteur', 'destination', 'statut')
    recherche = ('numero', 'destination', 'vehicule__immatriculation', 'conducteur__nom', 'prestataire__nom')
    filtres = ('statut', 'mode', 'type_mission', 'vehicule')
    periode = 'depart_prevu'
    champs = ['mode', 'type_mission', 'destination', 'itineraire', 'vehicule', 'conducteur', 'zone', 'beneficiaire', 'depart_prevu',
              'retour_prevu', 'prestataire', 'camion_externe', 'article', 'cotation', 'contrat']
    sections = [('Mission', ['numero', 'mode', 'type_mission', 'destination', 'itineraire', 'zone', 'beneficiaire', 'statut']),
                ('Véhicule et conducteur', ['vehicule', 'conducteur']),
                ('Période', ['depart_prevu', 'retour_prevu', 'depart_reel', 'retour_reel']),
                ('Kilométrage', ['km_depart', 'km_retour', 'parcouru']),
                ('Transporteur', ['prestataire', 'camion_externe', 'article', 'cotation', 'contrat', 'demande_achat', 'commande']),
                ('Ordre de mission (RG-11.6)', ['ordre_mission'])]
    lignes = [Lignes('Incidents', 'incidents', ('date', 'nature', 'lieu', 'description', 'declaration', 'demande'), ajout=False,
                     supprimable=False)]
    actions = [
        Action('commander', 'Commander la tournée au transporteur', pp.commander,
               lambda a: a.mode == 'EXTERNE' and a.statut in ('PLANIFIEE', 'EN_COURS') and not pp.engagee(a), style='primaire'),
        Action('demarrer', 'Démarrer la mission', pa.demarrer, lambda a: a.statut == 'PLANIFIEE', style='primaire', champs=KM),
        Action('terminer', 'Terminer la mission', pa.terminer, lambda a: a.statut == 'EN_COURS', style='primaire', champs=KM),
        Action('mission', 'Mission : générer l\'ordre de mission', pa.generer_mission,
               lambda a: a.mode == 'PROPRE' and a.statut == 'TERMINEE' and a.ordre_mission_id is None, style='primaire'),
        Action('annuler', 'Annuler', pa.annuler, lambda a: a.statut == 'PLANIFIEE', style='danger',
               champs=[('motif', 'Motif de l\'annulation', 'text', True)]),
    ]
    roles = GESTIONNAIRES
    lecteurs = [RESP_MAINT, CDG, DG, COLLECTE, LOG]

    def queryset(self, request):
        return Affectation.objects.select_related('vehicule', 'conducteur', 'zone', 'beneficiaire', 'prestataire', 'commande', 'ordre_mission')

    def modifiable(self, obj):
        return obj.statut == 'PLANIFIEE'

    def sections_pour(self, obj):
        """En propre, pas de transporteur ; confiée, ni véhicule, ni kilomètres, ni ordre de mission."""
        exclues = {'Transporteur'} if obj.mode == 'PROPRE' else {'Véhicule et conducteur', 'Kilométrage', 'Ordre de mission (RG-11.6)'}
        return [(titre, champs) for titre, champs in self.sections if titre not in exclues]

    def initial(self, request):
        return {'depart_prevu': ms.maintenant(), **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['vehicule'].queryset = Vehicule.objects.filter(actif=True)
        form.fields['conducteur'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['beneficiaire'].queryset = CentreCout.objects.filter(type='PRINCIPAL', actif=True)
        form.fields['prestataire'].queryset = Tiers.objects.filter(type='FRAIS_GENERAUX', actif=True)

    def liens(self, obj):
        if obj.statut in ('EN_COURS', 'TERMINEE'):
            return [('Déclarer un incident', reverse('creer', args=['incidents']) + f'?affectation={obj.pk}')]
        return []


@enregistrer
class Incidents(Ressource):
    """Accidents et sinistres, rattachés à l'affectation, au véhicule et au conducteur (RG-11.5)."""
    modele = Incident
    slug = 'incidents'
    groupe = G
    titre = 'Incidents et sinistres'
    colonnes = ('date', 'nature', 'vehicule', 'conducteur', 'affectation', 'lieu', 'demande')
    recherche = ('vehicule__immatriculation', 'conducteur__nom', 'lieu', 'description', 'declaration')
    filtres = ('nature', 'vehicule')
    periode = 'date'
    champs = ['affectation', 'vehicule', 'conducteur', 'date', 'nature', 'lieu', 'description', 'tiers_implique', 'declaration',
              'cout_estime']
    sections = [('Incident', ['date', 'nature', 'lieu', 'description', 'tiers_implique', 'declaration', 'cout_estime']),
                ('Rattachement', ['affectation', 'vehicule', 'conducteur', 'demande'])]
    actions = [Action('immobiliser', 'Immobiliser le véhicule (demande d\'intervention)', pa.immobiliser,
                      lambda i: i.demande_id is None and i.vehicule_id is not None, style='danger',
                      confirmer='Une demande d\'intervention avec arrêt part à la maintenance.')]
    roles = GESTIONNAIRES
    lecteurs = [RESP_MAINT, CDG, DG]

    def queryset(self, request):
        return Incident.objects.select_related('affectation', 'vehicule', 'conducteur', 'demande')

    def initial(self, request):
        return {'date': ms.maintenant(), **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['affectation'].queryset = Affectation.objects.exclude(statut='ANNULEE')
        form.fields['vehicule'].queryset = Vehicule.objects.filter(actif=True)
        form.fields['conducteur'].queryset = Tiers.objects.filter(type='SALARIE')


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
page(G, 'Planning des affectations', 'parc-planning', GESTIONNAIRES + [RESP_MAINT, DG, COLLECTE, LOG])
page(G, 'Suivi des ordres de mission', 'parc-missions', GESTIONNAIRES + [DG])
page(G, 'Prestations externes', 'parc-prestations', GESTIONNAIRES + pp.ACHETEURS + [RESP_MAINT, COMPTA, CDG, DG])
