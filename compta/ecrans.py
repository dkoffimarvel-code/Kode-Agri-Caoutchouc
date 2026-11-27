"""Écrans du module 8."""
from django.urls import reverse

from core.crud import Action, Choix, Lignes, Ressource, enregistrer, page
from core.ecrans import ADMIN, COMPTA, DG
from core.models import CompteTresorerie, MouvementTresorerie, Tiers
from ventes.models import FactureVente
from . import services as s
from .models import (EcheanceTresorerie, FactureFournisseur, PlanPeriodique, Provision, Regularisation, Reglement,
                     ReleveBancaire)

G = 'Comptabilité et trésorerie'
EQUIPE = [COMPTA, ADMIN]
MOTIF = [('motif', 'Motif', 'text', False)]


class _Compta(Ressource):
    groupe = G
    roles = EQUIPE
    lecteurs = []


@enregistrer
class Factures(_Compta):
    modele = FactureFournisseur
    slug = 'factures-fournisseurs'
    pieces = True
    colonnes = ('numero', 'reference', 'date', 'fournisseur', 'total_ht', 'tva', 'total_ttc', 'devise', 'ecart', 'echeance',
                'reste', 'statut')
    recherche = ('numero', 'reference', 'fournisseur__nom')
    filtres = ('statut',)
    champs = ['fournisseur', 'reference', 'date', 'echeance', 'devise', 'taux_change', 'taux_tva']
    sections = [('Facture', ['numero', 'fournisseur', 'reference', 'date', 'echeance', 'devise', 'taux_change', 'statut',
                             'ecart_accepte']),
                ('Rapprochement commande / réception / facture', ['total_ht', 'ecart', 'taux_tva', 'tva', 'total_ttc',
                                                                   'regle', 'reste'])]
    lignes = [
        Lignes('Lignes rapprochées', 'lignes',
               ('origine', 'libelle', 'quantite_attendue', 'prix_attendu', 'quantite', 'prix_unitaire', 'montant', 'attendu',
                'ecart', 'hors_tolerance'),
               champs=['libelle', 'compte', 'centre_cout', 'quantite', 'prix_unitaire'],
               editable=lambda f: f.statut == 'BROUILLON'),
        Lignes('Règlements', 'reglements', ('numero', 'date', 'compte_tresorerie', 'mode', 'montant', 'ecart_change', 'statut')),
    ]
    actions = [
        Action('valider', 'Rapprocher et valider', s.valider_facture, lambda f: f.statut == 'BROUILLON', style='primaire'),
        Action('accepter', 'Accepter l\'écart', s.accepter_ecart, lambda f: f.statut == 'EN_CONTROLE', style='primaire',
               roles=[DG, ADMIN], champs=MOTIF),
        Action('rejeter', 'Renvoyer en correction', s.rejeter_facture, lambda f: f.statut == 'EN_CONTROLE', champs=MOTIF),
    ]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def liens(self, obj):
        if obj.statut == 'VALIDEE':
            return [('Régler', reverse('creer', args=['reglements']) +
                     f'?facture_fournisseur={obj.pk}&montant={obj.reste()}&taux_change={obj.taux_change}'
                     f'&mode={obj.fournisseur.mode_reglement}')]
        return []


@enregistrer
class Reglements(_Compta):
    modele = Reglement
    slug = 'reglements'
    colonnes = ('numero', 'date', 'sens', 'tiers', 'compte_tresorerie', 'mode', 'montant', 'devise', 'taux_change',
                'ecart_change', 'statut')
    recherche = ('numero', 'reference')
    filtres = ('statut', 'compte_tresorerie')
    champs = ['facture_fournisseur', 'facture_vente', 'date', 'compte_tresorerie', 'mode', 'montant', 'taux_change', 'reference']
    sections = [('', ['numero', 'sens', 'tiers', 'facture_fournisseur', 'facture_vente', 'date', 'compte_tresorerie', 'mode',
                      'montant', 'devise', 'taux_change', 'reference', 'ecart_change', 'statut'])]
    actions = [Action('valider', 'Valider et comptabiliser', s.valider_reglement, lambda r: r.statut == 'BROUILLON',
                      style='primaire')]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def formulaire(self, form, request, obj):
        form.fields['facture_vente'].queryset = FactureVente.objects.filter(
            pk__in=[f.pk for f in FactureVente.objects.all() if not f.soldee()])
        form.fields['compte_tresorerie'].queryset = CompteTresorerie.objects.filter(actif=True)


@enregistrer
class Comptes(_Compta):
    modele = CompteTresorerie
    slug = 'tresorerie'
    colonnes = ('code', 'libelle', 'type', 'compte', 'devise', 'solde', 'non_rapproche', 'mode_defaut', 'actif')
    champs = ['code', 'libelle', 'type', 'compte', 'devise', 'solde_initial', 'mode_defaut', 'actif']
    sections = [('', ['code', 'libelle', 'type', 'compte', 'devise', 'solde_initial', 'solde', 'non_rapproche', 'mode_defaut', 'actif'])]
    lignes = [Lignes('Mouvements', 'mouvements', ('date', 'reference', 'libelle', 'montant', 'contre_valeur', 'rapproche'))]
    lecteurs = [DG]


@enregistrer
class Releves(_Compta):
    modele = ReleveBancaire
    slug = 'releves'
    creation = False
    colonnes = ('compte_tresorerie', 'date_import', 'fichier', 'nb_lignes', 'en_suspens')
    sections = [('', ['compte_tresorerie', 'date_import', 'fichier', 'nb_lignes', 'en_suspens'])]
    gabarit = 'compta/_releve.html'
    actions = [Action('rapprocher', 'Relancer le rapprochement automatique', s.rapprocher, lambda r: r.en_suspens())]

    def contexte(self, obj, request):
        return {'lignes_releve': [(l, list(s.candidats(l)) if not l.mouvement_id else [])
                                  for l in obj.lignes.select_related('mouvement')],
                'libres': MouvementTresorerie.objects.filter(compte_tresorerie=obj.compte_tresorerie, ligne_releve__isnull=True)}


@enregistrer
class Echeances(_Compta):
    modele = EcheanceTresorerie
    slug = 'echeances-tresorerie'
    colonnes = ('date', 'rubrique', 'nature', 'montant', 'realisee')
    filtres = ('rubrique', 'realisee')
    champs = ['rubrique', 'nature', 'date', 'montant', 'realisee']
    suppression = True


@enregistrer
class Regularisations(_Compta):
    modele = Regularisation
    slug = 'regularisations'
    colonnes = ('numero', 'date', 'type', 'libelle', 'compte', 'montant', 'date_extourne', 'statut')
    filtres = ('type', 'statut')
    champs = ['type', 'date', 'libelle', 'compte', 'tiers', 'montant', 'montant_total', 'periode_debut', 'periode_fin']
    sections = [('', ['numero', 'type', 'date', 'libelle', 'compte', 'tiers', 'montant', 'date_extourne', 'statut']),
                ('Calcul au prorata', ['montant_total', 'periode_debut', 'periode_fin'])]
    actions = [Action('valider', 'Comptabiliser (avec extourne automatique)', s.valider_regularisation,
                      lambda r: r.statut == 'BROUILLON', style='primaire')]
    suppression = True

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


def _fournisseurs():
    return [(t.pk, str(t)) for t in Tiers.objects.filter(type__in=('FRAIS_GENERAUX', 'TRANSITAIRE'), actif=True)]


@enregistrer
class Plans(_Compta):
    modele = PlanPeriodique
    slug = 'abonnements'
    colonnes = ('libelle', 'type', 'compte', 'montant_total', 'nb_periodes', 'quote_part', 'date_debut', 'cumul', 'reste', 'solde')
    filtres = ('type',)
    champs = ['type', 'libelle', 'compte', 'montant_total', 'nb_periodes', 'date_debut']
    sections = [('', ['type', 'libelle', 'compte', 'montant_total', 'nb_periodes', 'quote_part', 'date_debut', 'cumul', 'reste', 'solde'])]
    lignes = [Lignes('Quotes-parts comptabilisées', 'echeances', ('mois', 'montant'))]
    actions = [Action('solder', 'Solder à réception de la facture réelle', s.solder_abonnement,
                      lambda p: p.type == 'ABONNEMENT' and not p.solde and p.echeances.exists(),
                      champs=[('fournisseur', 'Fournisseur', Choix(_fournisseurs), True),
                              ('montant', 'Montant de la facture réelle', 'number', True), ('date', 'Date de la facture', 'date', True)])]

    def modifiable(self, obj):
        return not obj.echeances.exists()


@enregistrer
class Provisions(_Compta):
    modele = Provision
    slug = 'provisions'
    colonnes = ('numero', 'date', 'type', 'libelle', 'tiers', 'montant', 'repris', 'solde', 'statut')
    filtres = ('type', 'statut')
    champs = ['type', 'date', 'libelle', 'tiers', 'montant']
    sections = [('', ['numero', 'type', 'date', 'libelle', 'tiers', 'montant', 'repris', 'solde', 'statut'])]
    actions = [
        Action('doter', 'Comptabiliser la dotation', s.doter_provision, lambda p: p.statut == 'BROUILLON', style='primaire'),
        Action('reprendre', 'Reprendre', s.reprendre_provision, lambda p: p.statut == 'DOTEE',
               champs=[('montant', 'Montant repris (vide : totalité)', 'number', False), ('date', 'Date', 'date', True)]),
    ]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'


page(G, 'Réceptions à facturer', 'receptions_a_facturer', EQUIPE)
page(G, 'Import d\'un relevé bancaire', 'import_releve', EQUIPE)
page(G, 'Planning de trésorerie', 'planning_tresorerie', EQUIPE + [DG])
page(G, 'Arrêté mensuel', 'arrete', EQUIPE)
page(G, 'Balance générale', 'balance', EQUIPE + [DG])
page(G, 'Balance âgée clients', 'balance_agee', EQUIPE + [DG])
