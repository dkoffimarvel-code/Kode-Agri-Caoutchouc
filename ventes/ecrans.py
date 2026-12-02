"""Écrans du module 5."""
from django.urls import reverse

from core import fne
from core.crud import Action, Lignes, Ressource, enregistrer
from core.ecrans import ACHATS, ADMIN, COMPTA, DG, LABO, LOG, MAG, SPECS, RessourceTiers
from . import contrats, services as s
from production.models import EUDR_COLIS
from .models import (Armateur, ChargeLogistique, Conteneur, ContratLogistique, ContratVente, EquivalentConteneur,
                     FactureVente, OrdreVoyage, PrixReferenceCAF, SousContrat)

G = 'Logistique et vente'
EXPORT = [LOG, ADMIN]
DATE = [('date', 'Date', 'date', True)]


@enregistrer
class Clients(RessourceTiers):
    slug = 'clients'
    groupe = G
    titre = 'Clients'
    types = ('CLIENT',)
    colonnes = ('code', 'nom', 'localite', 'nom_position', 'devise', 'incoterm', 'conditions_paiement', 'resume_specs',
                'actif')
    champs = ['code', 'type', 'nom', 'telephone', 'courriel', 'localite', 'adresse_livraison', 'ncc', 'rccm', 'type_client_fne',
              'position_fiscale',
              'compte_tiers',
              'devise', 'incoterm', 'conditions_paiement', 'documents_requis'] + SPECS + ['centre_gestion', 'actif']
    sections = [('Identité', ['code', 'nom', 'telephone', 'courriel', 'localite', 'adresse_livraison', 'centre_gestion', 'actif']),
                ('Identifiants fiscaux', ['ncc', 'rccm', 'type_client_fne']),
                ('Conditions commerciales', ['nom_position', 'compte_tiers', 'devise', 'incoterm', 'conditions_paiement',
                                             'documents_requis']),
                ('Spécifications contractuelles (7 tests)', SPECS)]
    lignes = [Lignes('Contrats', 'contrats', ('numero', 'date', 'type', 'grade', 'poids', 'statut')),
              Lignes('Factures de vente locale', 'factures_client', ('numero', 'date', 'total_ttc', 'reste', 'statut'))]
    roles = EXPORT
    lecteurs = [COMPTA, MAG, LABO]


@enregistrer
class Armateurs(Ressource):
    modele = Armateur
    slug = 'armateurs'
    groupe = 'Paramétrage'
    colonnes = ('nom', 'jours_detention', 'bmc_obligatoire')
    champs = ['nom', 'jours_detention', 'bmc_obligatoire']
    roles = EXPORT


@enregistrer
class Contrats(Ressource):
    modele = ContratVente
    slug = 'contrats'
    groupe = G
    colonnes = ('numero', 'reference_client', 'date', 'client', 'type', 'grade', 'poids', 'nb_conteneurs',
                'mois_embarquement', 'reste_a_livrer', 'eudr', 'statut')
    recherche = ('numero', 'reference_client', 'client__nom')
    filtres = ('statut', 'type', 'grade')
    champs = ['reference_client', 'type', 'client', 'grade', 'date', 'embarquement_debut', 'embarquement_fin',
              'incoterm', 'port', 'usine', 'conditions_paiement', 'emballage', 'conditions_contrat', 'eudr', 'poids',
              'prix_tonne', 'devise'] + SPECS
    sections = [('Contrat', ['numero', 'reference_client', 'type', 'client', 'grade', 'date', 'statut', 'eudr']),
                ('Conditions', ['embarquement_debut', 'embarquement_fin', 'mois_embarquement', 'incoterm', 'port', 'usine',
                                'conditions_paiement', 'emballage', 'conditions_contrat']),
                ('Quantités et prix', ['poids', 'nb_conteneurs', 'nb_balles', 'prix_tonne', 'devise', 'montant',
                                       'poids_affecte', 'poids_livre', 'reste_a_livrer']),
                ('Spécifications du contrat (priment sur la fiche client)', SPECS)]
    lignes = [Lignes('Sous-contrats', 'lignes_sous_contrat', ('sous_contrat', 'quantite', 'montant', 'sous_contrat__statut'))]
    actions = [
        Action('soumettre', 'Envoyer en validation', s.soumettre_contrat, lambda c: c.statut in ('BROUILLON', 'REFUSE'), style='primaire'),
        Action('specs', 'Reprendre les spécifications du client', s.reprendre_specs_client,
               lambda c: c.statut in ('BROUILLON', 'REFUSE')),
        Action('approuver', 'Approuver', s.approuver_contrat, lambda c: c.statut == 'SOUMIS', style='primaire', roles=[DG]),
        Action('refuser', 'Refuser', s.refuser_contrat, lambda c: c.statut == 'SOUMIS', style='danger', roles=[DG],
               champs=[('motif', 'Motif du refus', 'text', False)]),
    ]
    roles = EXPORT
    lecteurs = [COMPTA, MAG, LABO]

    def modifiable(self, obj):
        return obj.statut in ('BROUILLON', 'REFUSE')

    def formulaire(self, form, request, obj):
        # Long terme : spécifications héritées de la fiche client, stables. Spot : modifiables par la logistique.
        if obj and obj.type == 'LONG_TERME':
            for c in SPECS:
                form.fields[c].disabled = True

    def liens(self, obj):
        if obj.statut == 'APPROUVE':
            return [('Créer un sous-contrat', reverse('creer', args=['sous-contrats']) +
                     f'?usine={obj.usine_id}&grade={obj.grade_id}&conditionnement={obj.emballage}')]
        return []


AVANT_EXPEDITION = ('VALIDE',)


def _transitaire_modifiable(sc):
    """Le transitaire se renseigne jusqu'à l'expédition, et après sur un ancien sous-contrat expédié sans transitaire ;
    il se fige dès que le DUS ou la parafiscalité sont générés à son compte (M5-2)."""
    if sc.statut == 'EXPEDIE':
        return not sc.transitaire_id
    return not sc.charges.filter(type__in=('DUS', 'PARAFISCALITE')).exists()


@enregistrer
class SousContrats(Ressource):
    modele = SousContrat
    slug = 'sous-contrats'
    groupe = G
    colonnes = ('numero', 'date', 'client', 'grade', 'quantite', 'nb_conteneurs', 'navire', 'armateur', 'booking',
                'date_embarquement_prevue', 'eudr', 'statut')
    recherche = ('numero', 'booking', 'navire')
    filtres = ('statut', 'armateur')
    champs = ['date', 'usine', 'grade', 'conditionnement', 'marquage', 'remarques', 'phyto', 'certificat_garantie',
              'navire', 'armateur', 'numero_voyage', 'booking', 'date_booking', 'bmc', 'pays_destination',
              'date_embarquement_prevue', 'date_fermeture_navire', 'banque_domiciliation', 'transitaire', 'shipper',
              'consignee', 'notify', 'taux_change']
    sections = [
        ('Sous-contrat', ['numero', 'date', 'statut', 'client', 'usine', 'grade', 'conditionnement', 'eudr', 'quantite',
                          'nb_conteneurs', 'montant', 'poids_charge', 'scinde_de']),
        ('Instructions client', ['marquage', 'remarques', 'phyto', 'certificat_garantie', 'pays_destination',
                                 'banque_domiciliation', 'shipper', 'consignee', 'notify']),
        ('Navire et booking', ['navire', 'armateur', 'numero_voyage', 'booking', 'date_limite_booking', 'date_booking',
                               'bmc', 'date_bmc', 'date_embarquement_prevue', 'date_embarquement_maj',
                               'date_fermeture_navire', 'transitaire']),
        ('Suivi des dates au départ port', ['date_bon_a_embarquer', 'date_impression_bl', 'date_depart_bateau',
                                            'date_reception_bl', 'date_expedition_documents', 'date_reception_phyto',
                                            'numero_daex', 'numero_d6', 'date_d6', 'numero_ae_ec']),
        ('Déclaration d\'exportation', ['numero_declaration', 'date_declaration', 'poids_declare', 'taux_change']),
    ]
    lignes = [
        Lignes('Contrats couverts', 'lignes', ('contrat', 'contrat__reference_client', 'quantite', 'montant'),
               champs=['contrat', 'quantite'], editable=lambda o: o.statut == 'BROUILLON'),
        Lignes('Équivalents conteneur', 'equivalents', ('numero', 'conteneur', 'nb_colis', 'poids', 'statut')),
        Lignes('Conteneurs', 'conteneurs', ('numero_serie', 'plomb', 'voyage', 'date_prise', 'date_limite_detention',
                                            'date_terre_plein', 'date_port', 'statut')),
        Lignes('Liasse documentaire', 'documents', ('libelle', 'livre'), champs=['libelle', 'livre'],
               editable=lambda o: o.statut != 'CLOTURE'),
        Lignes('Frais supplémentaires', 'frais', ('libelle', 'montant'), champs=['libelle', 'montant'],
               editable=lambda o: o.statut in ('BROUILLON', 'SOUMIS', 'VALIDE')),
        Lignes('Commandes de frais', 'commandes_frais', ('numero', 'date', 'fournisseur', 'total', 'statut'), prefetch=('lignes',)),
        Lignes('Réceptions de frais générées', 'charges', ('numero', 'type', 'tiers', 'declaration', 'libelle', 'montant',
                                                             'statut')),
    ]
    actions = [
        Action('soumettre', 'Envoyer en validation', s.soumettre_sous_contrat, lambda o: o.statut == 'BROUILLON', style='primaire'),
        Action('valider', 'Valider', s.valider_sous_contrat, lambda o: o.statut == 'SOUMIS', style='primaire', roles=[DG, ADMIN]),
        Action('dus', 'Générer DUS', s.generer_dus, lambda o: o.statut in ('VALIDE', 'EXPEDIE') and o.numero_declaration),
        Action('parafiscalite', 'Générer Parafiscalité', s.generer_parafiscalite,
               lambda o: o.statut in ('VALIDE', 'EXPEDIE') and o.numero_declaration),
        Action('port', 'Transférer au port les conteneurs du terre-plein', s.transferer_port,
               lambda o: o.statut == 'VALIDE' and o.conteneurs.filter(statut='TERRE_PLEIN').exists(),
               champs=[('date', 'Date d\'entrée au port (Gate In)', 'date', True)]),
        Action('expedier', 'Expédier (départ du navire)', s.expedier_sous_contrat,
               lambda o: o.statut == 'VALIDE' and o.conteneurs.filter(statut='PORT').exists(), style='primaire',
               champs=[('date', 'Date d\'embarquement portée sur le BL', 'date', True)]),
        Action('scinder', 'Scinder (conteneurs laissés à quai)', s.scinder_sous_contrat,
               lambda o: o.statut == 'VALIDE' and o.conteneurs.filter(statut='PORT').exists()
               and o.conteneurs.exclude(statut='PORT').exists(),
               confirmer='Reporter les conteneurs non entrés au port sur un nouveau sous-contrat ?'),
        Action('facturer', 'Établir la facture export', s.facturer_sous_contrat, lambda o: o.statut == 'EXPEDIE',
               style='primaire', roles=[COMPTA], champs=DATE),
        Action('cloturer', 'Clôturer le dossier', s.cloturer_sous_contrat, lambda o: o.statut == 'FACTURE', style='primaire'),
    ]
    roles = EXPORT
    lecteurs = [COMPTA, MAG, LABO]

    def champs_pour(self, obj):
        if obj is None or obj.statut == 'BROUILLON':
            return self.champs
        if obj.statut in ('SOUMIS', 'VALIDE', 'EXPEDIE'):
            return SousContrat.SUIVI + (['transitaire'] if _transitaire_modifiable(obj) else [])
        return [] if obj.statut == 'CLOTURE' else SousContrat.SUIVI

    def apres_action(self, action, obj, request):
        if action.code == 'facturer':           # la facture export part aussitôt à la FNE (B2F)
            fne.apres_validation(request, FactureVente.objects.filter(sous_contrat=obj).first())

    def liens(self, obj):
        liens = []
        if obj.statut != 'BROUILLON' and obj.lignes.exists():
            liens.append(('Ordre de transit', reverse('ordre_transit', args=[obj.pk])))
        if obj.statut == 'VALIDE':
            liens.append(('Nouvel équivalent conteneur', reverse('creer', args=['empotage']) + f'?sous_contrat={obj.pk}'))
        if obj.statut in ('EXPEDIE', 'FACTURE', 'CLOTURE'):
            liens.append(('Liste de colisage', reverse('colisage', args=[obj.pk])))
        return liens


@enregistrer
class Voyages(Ressource):
    modele = OrdreVoyage
    slug = 'voyages'
    groupe = G
    colonnes = ('numero', 'date', 'usine', 'transporteur', 'vehicule', 'type_transport', 'date_chargement', 'urgent', 'statut')
    filtres = ('statut', 'usine')
    champs = ['usine', 'transporteur', 'vehicule', 'trajet', 'type_transport', 'date', 'date_chargement', 'port',
              'parc_armateur', 'parc_terre_plein', 'conducteur', 'permis', 'date_prise', 'urgent',
              'frais_immobilisation', 'motif_immobilisation']
    sections = [('Planification du voyage', ['numero', 'statut', 'usine', 'transporteur', 'vehicule', 'trajet',
                                             'type_transport', 'date', 'date_chargement', 'port', 'parc_armateur',
                                             'parc_terre_plein']),
                ('Affectation des conteneurs', ['conducteur', 'permis', 'date_prise', 'urgent']),
                ('Immobilisation du camion', ['frais_immobilisation', 'motif_immobilisation'])]
    lignes = [
        Lignes('Conteneurs (2 au maximum)', 'conteneurs',
               ('sous_contrat', 'booking', 'armateur', 'poids_net_prevu', 'numero_serie', 'plomb', 'tare', 'date_prise',
                'date_limite_detention', 'date_terre_plein', 'statut'),
               champs=['sous_contrat', 'numero_serie', 'plomb', 'tare'], editable=lambda v: v.statut == 'PLANIFIE',
               actions=[Action('terre-plein', 'Réceptionner au terre-plein', s.receptionner_terre_plein,
                               lambda c: c.statut == 'EMPOTE', champs=DATE)]),
        Lignes('Commandes de frais', 'commandes_frais', ('numero', 'date', 'fournisseur', 'total', 'statut'), prefetch=('lignes',)),
        Lignes('Réceptions de frais générées', 'charges', ('numero', 'type', 'libelle', 'montant', 'statut')),
    ]
    actions = [
        Action('affecter', 'Valider l\'affectation des conteneurs', s.affecter_conteneurs, lambda v: v.statut == 'PLANIFIE', style='primaire'),
        Action('cloturer', 'Clôturer le voyage', s.cloturer_voyage, lambda v: v.statut == 'A_CLOTURER', style='primaire'),
    ]
    roles = EXPORT
    lecteurs = [COMPTA, MAG]

    def modifiable(self, obj):
        return obj.statut != 'CLOTURE'


@enregistrer
class Empotage(Ressource):
    modele = EquivalentConteneur
    slug = 'empotage'
    groupe = G
    colonnes = ('numero', 'date', 'sous_contrat', 'conteneur', 'nb_colis', 'capacite', 'poids', 'eudr', 'statut')
    filtres = ('statut',)
    champs = ['sous_contrat', 'date', 'conteneur']
    sections = [('', ['numero', 'sous_contrat', 'sous_contrat__grade', 'date', 'conteneur', 'nb_colis', 'capacite', 'poids',
                      'eudr', 'statut', 'date_expedition'])]
    gabarit = 'ventes/_empotage.html'
    actions = [
        Action('controle', 'Envoyer au contrôle à libération', s.envoyer_liberation, lambda e: e.statut == 'PREPARATION', style='primaire'),
        Action('liberer', 'Libérer tous les colis', s.liberer_tout, lambda e: e.statut == 'CONTROLE', style='primaire',
               roles=[LABO, ADMIN]),
        Action('expedier', 'Valider le bon d\'expédition', s.valider_expedition, lambda e: e.statut == 'LIBERE',
               style='primaire', champs=[('date', 'Date de sortie de l\'usine', 'date', True)]),
    ]
    roles = [MAG, LOG, ADMIN]
    lecteurs = [LABO, COMPTA]

    def modifiable(self, obj):
        return obj.statut != 'EMPOTE'

    def champs_pour(self, obj):
        return self.champs if obj is None else ['date', 'conteneur']

    def formulaire(self, form, request, obj):
        if obj:
            form.fields['conteneur'].queryset = Conteneur.objects.filter(
                sous_contrat=obj.sous_contrat, statut__in=('VIDE', 'EMPOTAGE'))
        else:
            form.fields['conteneur'].queryset = Conteneur.objects.filter(statut='VIDE', equivalent__isnull=True)

    def apres_enregistrement(self, obj, request):
        s.apres_enregistrement_equivalent(obj)

    def contexte(self, obj, request):
        from core.crud import a_role
        return {'eligibles': s.colis_eligibles(obj) if obj.statut in ('PREPARATION', 'CONTROLE') else [],
                'colis': obj.colis.select_related('of', 'article').prefetch_related(*EUDR_COLIS),
                'peut_empoter': a_role(request.user, self.roles), 'peut_liberer': a_role(request.user, [LABO, ADMIN]),
                'specs': obj.sous_contrat.specs()}

    def liens(self, obj):
        if obj.statut in ('LIBERE', 'EMPOTE'):
            return [('Bon de libération / certificat d\'analyse', reverse('certificat', args=[obj.pk])),
                    ('Bordereau d\'expédition', reverse('bordereau', args=[obj.pk]))]
        return []


@enregistrer
class Charges(Ressource):
    modele = ChargeLogistique
    slug = 'frais-logistiques'
    groupe = G
    colonnes = ('numero', 'date', 'type', 'tiers', 'sous_contrat', 'declaration', 'voyage', 'libelle', 'montant', 'statut')
    filtres = ('statut', 'type')
    recherche = ('numero', 'declaration', 'sous_contrat__numero')
    sections = [('', ['numero', 'date', 'type', 'tiers', 'sous_contrat', 'declaration', 'voyage', 'libelle', 'montant',
                      'statut'])]
    roles = [COMPTA]
    lecteurs = [LOG]


@enregistrer
class PrixCAF(Ressource):
    """Prix de référence CAF du mois (M5-3) : base du DUS, avec le poids déclaré à l'export."""
    modele = PrixReferenceCAF
    slug = 'prix-reference-caf'
    groupe = G
    titre = 'Prix de référence CAF'
    colonnes = ('mois', 'prix', 'observation')
    champs = ['mois', 'prix', 'observation']
    roles = [LOG, COMPTA, ADMIN]


COMMANDES_AFFICHEES = 20      # un contrat annuel cumule des centaines de commandes d'appel : la fiche montre les dernières


@enregistrer
class ContratsLogistiques(Ressource):
    """Contrats des transporteurs et transitaires (M5-1) : la signature de la DG vaut approbation des commandes d'appel."""
    modele = ContratLogistique
    slug = 'contrats-logistiques'
    groupe = G
    titre = 'Contrats logistiques'
    colonnes = ('numero', 'prestataire', 'objet', 'date_debut', 'date_fin', 'statut')
    recherche = ('numero', 'prestataire__nom', 'objet')
    filtres = ('statut',)
    champs = ['prestataire', 'objet', 'date_debut', 'date_fin']
    sections = [('', ['numero', 'prestataire', 'objet', 'date_debut', 'date_fin', 'statut', 'signe_par', 'date_signature'])]
    lignes = [
        Lignes('Tarifs', 'tarifs', ('prestation', 'prix_unitaire'), champs=['prestation', 'prix_unitaire'],
               editable=lambda c: c.statut == 'BROUILLON'),
        Lignes(f'Commandes d\'appel — les {COMMANDES_AFFICHEES} plus récentes', 'commandes',
               ('numero', 'date', 'voyage', 'sous_contrat', 'total', 'statut'), prefetch=('lignes',), limite=COMMANDES_AFFICHEES),
    ]
    actions = [
        Action('signer', 'Signer', contrats.signer_contrat, lambda c: c.statut == 'BROUILLON', style='primaire',
               roles=contrats.SIGNATAIRES),
        Action('clore', 'Clore', contrats.clore_contrat, lambda c: c.statut == 'SIGNE', roles=[LOG, ACHATS, ADMIN, DG],
               confirmer='Clore ce contrat ? Ses tarifs ne valideront plus d\'office les commandes d\'appel.'),
    ]
    roles = [LOG, ACHATS, ADMIN]
    lecteurs = [COMPTA]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def formulaire(self, form, request, obj):
        form.fields['prestataire'].queryset = form.fields['prestataire'].queryset.filter(actif=True)

    def liens(self, obj):
        if not obj.numero:
            return []
        return [('Toutes ses commandes d\'appel', reverse('liste', args=['commandes-achat']) + f'?q={obj.numero}')]


def _etablir_avoir(facture, user=None, data=None):
    from compta.services import etablir_avoir
    return etablir_avoir(facture, user, data)


@enregistrer
class FacturesExport(Ressource):
    modele = FactureVente
    slug = 'factures-export'
    groupe = G
    colonnes = ('numero', 'date', 'client', 'sous_contrat', 'poids', 'montant_devise', 'devise', 'montant_fcfa', 'echeance',
                'reste', 'soldee')
    champs = ['echeance']
    sections = [('', ['numero', 'date', 'client', 'sous_contrat', 'poids', 'montant_devise', 'devise', 'taux_change',
                      'montant_fcfa', 'echeance', 'encaisse', 'reste', 'soldee']), fne.SECTION]
    lignes = [Lignes('Encaissements', 'reglements', ('numero', 'date', 'compte_tresorerie', 'montant', 'taux_change',
                                                     'ecart_change', 'statut')),
              Lignes('Factures d\'avoir', 'avoirs', ('numero', 'date', 'nature', 'total_ttc', 'montant_impute', 'statut',
                                                     'fne_statut'))]
    creation = False
    actions = [Action('avoir', 'Établir un avoir', _etablir_avoir, None, roles=[COMPTA],
                      champs=[('nature', 'Nature de l\'avoir', [('REFACTION', 'Réclamation sur le poids ou la qualité'),
                                                                 ('ANNULATION', 'Annulation de la facture')], True),
                              ('motif', 'Motif', 'text', True), ('date', 'Date de l\'avoir (vide : aujourd\'hui)', 'date', False)])] \
        + fne.actions([COMPTA])
    roles = [COMPTA]
    lecteurs = [LOG]

    def liens(self, obj):
        liens = [('Imprimer la facture', reverse('facture_export', args=[obj.pk]))]
        if not obj.soldee():
            liens.append(('Encaisser', reverse('creer', args=['reglements']) +
                          f'?facture_vente={obj.pk}&montant={obj.reste()}&taux_change={obj.taux_change}'))
        return liens
