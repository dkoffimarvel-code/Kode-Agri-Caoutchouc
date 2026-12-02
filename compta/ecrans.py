"""Écrans du module 8."""
from django.urls import reverse

from core import fne
from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ADMIN, COMPTA, DG, LABO, LOG, MAG
from core.models import CompteTresorerie, MouvementTresorerie, Tiers
from ventes.models import FactureVente
from . import services as s
from .models import (Avoir, EcheanceTresorerie, FactureClient, FactureFournisseur, PlanPeriodique, Provision,
                     Regularisation, Reglement, ReleveBancaire)

G = 'Comptabilité et trésorerie'
EQUIPE = [COMPTA, ADMIN]
MOTIF = [('motif', 'Motif', 'text', False)]
# Établir un avoir sur une facture validée (locale ou export).
CHAMPS_AVOIR = [('nature', 'Nature de l\'avoir', Avoir.NATURES, True), ('motif', 'Motif', 'text', True),
                ('date', 'Date de l\'avoir (vide : aujourd\'hui)', 'date', False)]
LIGNES_AVOIRS = Lignes('Factures d\'avoir', 'avoirs', ('numero', 'date', 'nature', 'total_ttc', 'montant_impute', 'statut',
                                                     'fne_statut'))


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
                'ecart', 'hors_tolerance', 'categorie_immobilisation', 'immobilisation'),
               champs=['libelle', 'compte', 'centre_cout', 'categorie_immobilisation', 'immobilisation', 'quantite',
                       'prix_unitaire'],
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

    def formulaire(self, form, request, obj):
        from achats.models import fournisseur_generique
        if 'fournisseur' in form.fields:               # le générique des demandes d'achat ne reçoit pas de facture (M2-3)
            form.fields['fournisseur'].queryset = form.fields['fournisseur'].queryset.exclude(
                pk=getattr(fournisseur_generique(), 'pk', None))

    def formulaire_ligne(self, lignes, form, request, obj):
        if 'immobilisation' in form.fields:            # une fiche ni cédée ni au rebut (§ 5.3.5)
            form.fields['immobilisation'].queryset = form.fields['immobilisation'].queryset.exclude(
                statut__in=('CEDEE', 'REBUT'))

    def autorise(self, action, obj, user):
        """RG-10.3 — l'écart d'une facture de maintenance ne s'accepte qu'au responsable maintenance, depuis son suivi."""
        if action.code == 'accepter':                 # RG-11.3 : celui d'une facture du parc, à l'acheteur, depuis son suivi
            from maintenance.contrats import de_maintenance
            from parc.prestations import du_parc
            return a_role(user, [ADMIN]) or not (de_maintenance(obj) or du_parc(obj))
        return True

    def liens(self, obj):
        if obj.statut == 'VALIDEE':
            return [('Régler', reverse('creer', args=['reglements']) +
                     f'?facture_fournisseur={obj.pk}&montant={obj.reste()}&taux_change={obj.taux_change}'
                     f'&mode={obj.fournisseur.mode_reglement}')]
        if obj.statut == 'EN_CONTROLE':
            from maintenance.contrats import de_maintenance
            if de_maintenance(obj):
                return [('Écart à valider par le responsable maintenance', reverse('maintenance-factures'))]
        return []


@enregistrer
class FacturesClients(Ressource):
    modele = FactureClient
    slug = 'factures-clients'
    groupe = 'Logistique et vente'
    pieces = True
    colonnes = ('numero', 'date', 'client', 'objet', 'poids', 'total_ht', 'tva', 'total_ttc', 'echeance', 'reste', 'statut')
    recherche = ('numero', 'client__nom', 'objet')
    filtres = ('statut',)
    champs = ['client', 'date', 'echeance', 'objet', 'taux_tva']
    sections = [('Facture', ['numero', 'client', 'client__nom_position', 'date', 'echeance', 'objet', 'statut']),
                ('Montants', ['poids', 'total_ht', 'taux_tva', 'tva', 'total_ttc', 'encaisse', 'reste']), fne.SECTION]
    lignes = [
        Lignes('Lignes de la facture', 'lignes', ('libelle', 'compte', 'quantite', 'prix_unitaire', 'montant'),
               champs=['libelle', 'compte', 'quantite', 'prix_unitaire'], editable=lambda f: f.statut == 'BROUILLON'),
        Lignes('Encaissements', 'reglements', ('numero', 'date', 'compte_tresorerie', 'mode', 'montant', 'statut')),
        LIGNES_AVOIRS,
    ]
    gabarit = 'compta/_vente_locale.html'
    actions = [Action('valider', 'Valider la facture', s.valider_facture_client, lambda f: f.statut == 'BROUILLON',
                      style='primaire', roles=EQUIPE,
                      confirmer='Valider ? Les colis sortiront du stock et la facture sera comptabilisée avec sa TVA.'),
               Action('avoir', 'Établir un avoir', s.etablir_avoir, lambda f: f.statut in ('VALIDEE', 'SOLDEE'), roles=EQUIPE,
                      champs=CHAMPS_AVOIR)] + fne.actions(EQUIPE)
    roles = EQUIPE + [LOG]
    lecteurs = [MAG, LABO]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def apres_action(self, action, obj, request):
        if action.code == 'valider':
            fne.apres_validation(request, obj)

    def formulaire(self, form, request, obj):
        # Les colis proposés dépendent des exigences du client : il ne change plus une fois la facture ouverte.
        if obj:
            form.fields['client'].disabled = True

    def contexte(self, obj, request):
        from core.crud import a_role
        from core.models import Article
        if obj.statut != 'BROUILLON' or not a_role(request.user, self.roles):
            return {}
        article = Article.objects.filter(pk=request.GET.get('article') or 0).first()
        return {'vendables': s.colis_vendables(obj, article), 'article_choisi': article,
                'grades': Article.objects.filter(categorie__in=('PF', 'DECLASSE'))}

    def liens(self, obj):
        if obj.statut == 'BROUILLON':
            return []
        liens = [('Imprimer la facture', reverse('facture_client_imprimer', args=[obj.pk]))]
        if obj.poids():
            liens.append(('Bon de livraison', reverse('bon_livraison', args=[obj.pk])))
        if obj.statut == 'VALIDEE':
            liens.append(('Encaisser', reverse('creer', args=['reglements']) + f'?facture_client={obj.pk}&montant={obj.reste()}'))
        return liens


@enregistrer
class Reglements(_Compta):
    modele = Reglement
    slug = 'reglements'
    colonnes = ('numero', 'date', 'sens', 'tiers', 'compte_tresorerie', 'mode', 'montant', 'devise', 'taux_change',
                'ecart_change', 'statut')
    recherche = ('numero', 'reference')
    filtres = ('statut', 'compte_tresorerie')
    champs = ['facture_fournisseur', 'facture_vente', 'facture_client', 'avoir', 'date', 'compte_tresorerie', 'mode', 'montant',
              'taux_change', 'reference']
    sections = [('', ['numero', 'sens', 'tiers', 'facture_fournisseur', 'facture_vente', 'facture_client', 'avoir', 'date',
                      'compte_tresorerie', 'mode', 'montant', 'devise', 'taux_change', 'reference', 'ecart_change', 'statut'])]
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
    colonnes = ('code', 'libelle', 'type', 'compte', 'devise', 'solde', 'non_rapproche', 'mode_defaut', 'format_releve',
                'actif')
    champs = ['code', 'libelle', 'type', 'compte', 'devise', 'solde_initial', 'mode_defaut', 'format_releve', 'actif']
    sections = [('', ['code', 'libelle', 'type', 'compte', 'devise', 'solde_initial', 'solde', 'non_rapproche', 'mode_defaut',
                      'format_releve', 'actif'])]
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
    champs = ['type', 'date', 'libelle', 'compte', 'centre_cout', 'tiers', 'montant', 'montant_total', 'periode_debut', 'periode_fin']
    sections = [('', ['numero', 'type', 'date', 'libelle', 'compte', 'centre_cout', 'tiers', 'montant', 'date_extourne', 'statut']),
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
    champs = ['type', 'libelle', 'compte', 'centre_cout', 'montant_total', 'nb_periodes', 'date_debut']
    sections = [('', ['type', 'libelle', 'compte', 'centre_cout', 'montant_total', 'nb_periodes', 'quote_part', 'date_debut', 'cumul',
                       'reste', 'solde'])]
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
    champs = ['type', 'date', 'libelle', 'tiers', 'centre_cout', 'montant']
    sections = [('', ['numero', 'type', 'date', 'libelle', 'tiers', 'centre_cout', 'montant', 'repris', 'solde', 'statut'])]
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


@enregistrer
class Avoirs(_Compta):
    """Factures d'avoir sur les ventes locales et export : quantités reprises sur les lignes de la facture corrigée."""
    modele = Avoir
    slug = 'avoirs'
    titre = 'Factures d\'avoir'
    colonnes = ('numero', 'date', 'client', 'facture_origine', 'nature', 'total_ttc', 'devise', 'montant_impute', 'disponible',
                'statut', 'fne_statut')
    recherche = ('numero', 'client__nom', 'motif')
    filtres = ('statut', 'nature')
    champs = ['date', 'nature', 'motif']
    sections = [('Avoir', ['numero', 'client', 'facture_client', 'facture_vente', 'date', 'nature', 'motif', 'statut']),
                ('Montants', ['total_ht', 'taux_tva', 'tva', 'total_ttc', 'devise', 'taux_change', 'montant_fcfa',
                              'montant_impute', 'rembourse', 'impute_ailleurs', 'disponible']), fne.SECTION]
    lignes = [Lignes('Quantités reprises', 'lignes', ('libelle', 'quantite', 'prix_unitaire', 'montant'), champs=['quantite'],
                     editable=lambda a: a.statut == 'BROUILLON', ajout=False, supprimable=False),     # zéro : non reprise
              Lignes('Remboursements', 'reglements', ('numero', 'date', 'compte_tresorerie', 'montant', 'statut')),
              Lignes('Imputations sur d\'autres factures', 'imputations', ('date', 'facture', 'montant', 'ecart_change'))]
    creation = False
    actions = [Action('valider', 'Valider l\'avoir', s.valider_avoir, lambda a: a.statut == 'BROUILLON', style='primaire',
                      confirmer='Valider ? L\'avoir sera comptabilisé et imputé ; les colis retournés reviendront en stock.'),
               Action('imputer', 'Imputer sur une autre facture', s.imputer_avoir, lambda a: a.statut == 'VALIDE',
                      champs=[('facture', 'Facture ouverte du client', Choix(s.factures_imputables, par_objet=True), True)]),
               Action('refacturer', 'Préparer la nouvelle facture', s.refacturer,
                      lambda a: a.nature == 'ANNULATION' and a.statut != 'BROUILLON' and a.facture_client_id and not a.refacture,
                      style='primaire')] + fne.actions(EQUIPE)
    lecteurs = [LOG, DG]

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def apres_action(self, action, obj, request):
        if action.code == 'valider':
            fne.apres_validation(request, obj)

    def liens(self, obj):
        if obj.statut == 'BROUILLON':
            return []
        liens = [('Imprimer l\'avoir', reverse('avoir_imprimer', args=[obj.pk]))]
        if obj.statut == 'VALIDE':
            liens.append(('Rembourser le client', reverse('creer', args=['reglements']) +
                          f'?avoir={obj.pk}&montant={obj.disponible()}&taux_change={obj.taux_change}'))
        return liens
