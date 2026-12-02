"""Tests du module 9 : journal analytique, répartition, cascade des coûts, budget, indicateurs."""
import io
from datetime import date
from decimal import Decimal as D

import openpyxl

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone

from compta import services as cs
from compta.models import (EcheanceTresorerie, FactureClient, FactureFournisseur, LigneFacture, PlanPeriodique, Provision,
                           Reglement, Regularisation)
from core.fabrique import colis_en_stock
from core.models import (Article, Campagne, CentreCout, Compte, CompteTresorerie, EcritureAnalytique, ErreurMetier,
                         Historique, Parametre, RegleComptable, Tiers, Usine, ZoneCollecte, comptabiliser, ecrire)
from gestion import services as gs
from gestion.models import (AnneePlan, BonCapex, Budget, BusinessPlan, CoutStandard, Indicateur, LigneBudgetDetail,
                            Repartition, UniteOeuvre, VolumePlan)
from planteurs.models import PrixApromac
from production import services as prs
from production.models import CentreCharge
from ventes import services as vs

MARS, FIN_MARS = date(2026, 3, 1), date(2026, 3, 31)
J = date(2026, 3, 10)


def soldes(ecritures, axe, valeur='montant'):
    """Total du journal analytique par valeur d'un axe (code du centre, du grade… ; None quand l'axe est vide)."""
    # SQLite additionne en flottants : le total est ramené au millième, précision des quantités.
    return {cle: total.quantize(D('0.001')) for cle, total in ecritures.values_list(axe).annotate(t=Sum(valeur)).order_by(axe)}


class Socle(TestCase):
    """Chaque charge et chaque produit de la comptabilité générale reçoit son imputation analytique."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.usine = Usine.objects.get(code='U01')

    def test_une_charge_sans_centre_prend_l_activite_de_son_compte(self):
        e = ecrire('OD', J, 'Assurance usine', [('625', None, 1000, 0), ('521', None, 0, 1000)], 'PIECE-1')
        a = EcritureAnalytique.objects.get()                # la banque, compte de bilan, n'est pas imputée
        self.assertEqual((a.compte.numero, a.activite, a.montant, a.centre_cout, a.piece), ('625', 'ADMINISTRATIF', 1000, None, 'PIECE-1'))
        self.assertEqual((a.ligne.ecriture, a.sequence()), (e, e.numero))    # numéro de séquence comptable

    def test_un_produit_est_impute_en_negatif(self):
        ecrire('VTE', J, 'Vente', [('4111', None, 5000, 0), ('7022', None, 0, 5000)])
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.activite, a.montant), ('CA', -5000))

    def test_le_centre_de_couts_fixe_l_activite_et_apporte_ses_axes(self):
        dabou = ZoneCollecte.objects.create(code='DABOU', libelle='Dabou')
        collecte = CentreCout.objects.create(code='COL-DABOU', libelle='Collecte zone Dabou', type='PRINCIPAL',
                                             activite='ACHAT_FDT', zone=dabou, usine=self.usine)
        ecrire('ACH', J, 'Gasoil', [('605', None, 3000, 0, {'centre_cout': collecte, 'quantite': 5}), ('521', None, 0, 3000)])
        a = EcritureAnalytique.objects.get()                # le compte 605 irait par défaut à l'usinage
        self.assertEqual((a.activite, a.zone, a.usine, a.quantite, a.cout_unitaire()), ('ACHAT_FDT', dabou, self.usine, 5, 600))

    def test_une_ligne_se_ventile_sans_perdre_un_franc(self):
        tsr10, tsr20 = Article.objects.get(code='TSR10'), Article.objects.get(code='TSR20')
        ecrire('VTE', J, 'Vente', [('4111', None, 100, 0), ('7022', None, 0, 100, [
            {'grade': tsr10, 'part': 1, 'quantite': 10}, {'grade': tsr20, 'part': 1}, {'grade': None, 'part': 1}])])
        montants = [a.montant for a in EcritureAnalytique.objects.order_by('id')]
        self.assertEqual(montants, [D('-33.33'), D('-33.33'), D('-33.34')])
        self.assertEqual(EcritureAnalytique.objects.get(grade=tsr10).quantite, 10)

    def test_la_campagne_vient_de_la_date(self):
        campagne = Campagne.objects.create(code='2026', libelle='Campagne 2026', date_debut=date(2026, 1, 1), date_fin=date(2026, 12, 31))
        for jour in (J, date(2027, 1, 5)):
            ecrire('OD', jour, 'Assurance', [('625', None, 1000, 0), ('521', None, 0, 1000)])
        self.assertEqual([a.campagne for a in EcritureAnalytique.objects.order_by('date')], [campagne, None])

    def test_la_regle_de_comptabilisation_peut_imputer_un_centre(self):
        transit = CentreCout.objects.create(code='TRANSIT', libelle='Transit', type='PRINCIPAL', activite='MISE_A_FOB')
        RegleComptable.objects.filter(evenement='CHARGE_LOGISTIQUE').update(centre_debit=transit)
        comptabiliser('CHARGE_LOGISTIQUE', J, 'Frais de transit', 1000)
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.centre_cout, a.activite, a.origine), (transit, 'MISE_A_FOB', 'CHARGE_LOGISTIQUE'))

    def test_un_centre_indirect_n_a_pas_d_activite_et_un_centre_principal_en_exige_une(self):
        camion = CentreCout.objects.create(code='VH0001', libelle='Camion de transport', type='INDIRECT', unite_oeuvre='km')
        ecrire('ACH', J, 'Carburant', [('605', None, 100, 0, {'centre_cout': camion}), ('521', None, 0, 100)])
        self.assertEqual(EcritureAnalytique.objects.get().activite, '')       # en attente de répartition
        with self.assertRaises(ValidationError):
            CentreCout(code='SANS', libelle='Sans activité', type='PRINCIPAL').full_clean()


class Chaine(TestCase):
    """De l'achat du fond de tasse à la vente, chaque module déverse ses écritures avec leurs axes."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        CentreCharge.objects.update(temps_par_tonne=0)              # produit fini valorisé à la seule matière
        PrixApromac.objects.create(mois=MARS, prix_usine=300, prix_bord_champ=285)
        cls.usine = Usine.objects.get(code='U01')
        cls.zone = ZoneCollecte.objects.create(code='ABOISSO', libelle='Aboisso')
        # Deux colis de 1 260 kg : 4 200 kg de fond de tasse à 300 F, soit 500 F de matière par kilo produit.
        cls.tsr10, cls.declasse = colis_en_stock({}, {'p0': D('20')}, zone=cls.zone)

    def test_la_reception_entre_au_centre_de_stock_avec_la_zone_de_l_apporteur(self):
        a = EcritureAnalytique.objects.get(origine='RECEPTION_FDT')
        self.assertEqual((a.centre_cout.code, a.activite, a.compte.numero, a.zone, a.usine, a.article.code, a.quantite, a.montant),
                         ('STK-FDT', '', '321', self.zone, self.usine, 'FDT', 4200, 1260000))

    def test_la_consommation_fait_le_cout_d_achat_et_vide_le_centre_de_stock(self):
        conso = EcritureAnalytique.objects.filter(origine='CONSO_FDT')
        self.assertEqual(soldes(conso, 'activite'), {'': -1260000, 'ACHAT_FDT': 1260000})
        self.assertEqual(soldes(conso.filter(activite='ACHAT_FDT'), 'usine__code', 'quantite'), {'U01': 4200})
        self.assertEqual(soldes(EcritureAnalytique.objects.filter(centre_cout__code='STK-FDT'), 'compte__numero'), {'321': 0})
        self.assertEqual(soldes(EcritureAnalytique.objects.filter(centre_cout__code='STK-FDT'), 'compte__numero', 'quantite'),
                         {'321': 0})                                  # 4 200 kg entrés, 4 200 kg consommés

    def test_la_cloture_de_l_of_valorise_la_production_par_grade(self):
        prs.cloturer_of(self.tsr10.of, data={'date': '2026-03-20'})
        production = EcritureAnalytique.objects.filter(origine='ENTREE_PF')
        self.assertEqual(set(production.values_list('date', flat=True)), {date(2026, 3, 20)})
        variation = production.filter(activite='STOCK_PF')
        self.assertEqual(soldes(variation, 'grade__code'), {'OFFSPECS': -630000, 'TSR10': -630000})
        self.assertEqual(soldes(variation, 'grade__code', 'quantite'), {'OFFSPECS': 1260, 'TSR10': 1260})
        self.assertEqual(soldes(production.filter(centre_cout__code='STK-PF'), 'usine__code'), {'U01': 1260000})

    def test_la_vente_locale_porte_le_grade_le_site_les_kilos_et_le_ttc(self):
        f = FactureClient.objects.create(client=Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF'), date=J)
        cs.ajouter_colis(f, [self.declasse.pk], 1000)
        cs.valider_facture_client(f)
        ca = EcritureAnalytique.objects.get(activite='CA')
        self.assertEqual((ca.compte.numero, ca.grade.code, ca.usine, ca.quantite, ca.montant, ca.montant_ttc, ca.cout_unitaire()),
                         ('7021', 'OFFSPECS', self.usine, 1260, -1260000, -1486800, 1000))
        sortie = EcritureAnalytique.objects.filter(origine='SORTIE_PF')
        self.assertEqual(soldes(sortie, 'activite'), {'': -630000, 'STOCK_PF': 630000})
        self.assertEqual(soldes(sortie.filter(activite='STOCK_PF'), 'grade__code', 'quantite'), {'OFFSPECS': 1260})

    def test_le_centre_de_stock_suit_le_stock_de_produits_finis_par_grade(self):
        prs.cloturer_of(self.tsr10.of, data={'date': '2026-03-20'})
        f = FactureClient.objects.create(client=Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF'), date=J)
        cs.ajouter_colis(f, [self.declasse.pk], 1000)
        cs.valider_facture_client(f)
        stock_pf = EcritureAnalytique.objects.filter(centre_cout__code='STK-PF')
        # Deux colis produits, le déclassé vendu : il reste le TSR10, en kilos comme en valeur.
        self.assertEqual(soldes(stock_pf, 'grade__code', 'quantite'), {'OFFSPECS': 0, 'TSR10': 1260})
        self.assertEqual(soldes(stock_pf, 'grade__code'), {'OFFSPECS': 0, 'TSR10': 630000})

    def test_une_charge_logistique_va_a_la_mise_a_fob(self):
        vs._charge('TRANSIT', J, Tiers.objects.create(type='TRANSITAIRE', nom='Transit'), 'Frais de transit', 25200)
        a = EcritureAnalytique.objects.get(origine='CHARGE_LOGISTIQUE')
        self.assertEqual((a.centre_cout.code, a.activite, a.compte.numero, a.montant), ('EXPORT', 'MISE_A_FOB', '6181', 25200))

    def test_une_retenue_cooperative_diminue_le_cout_d_achat_de_la_zone(self):
        cooperative = Tiers.objects.create(type='COOPERATIVE', nom='Coopérative', zone=self.zone)
        comptabiliser('RETENUE', J, 'Retenue', 5000, cooperative, 'FAF-1', analytique_credit={'zone': cooperative.zone})
        a = EcritureAnalytique.objects.get(origine='RETENUE')
        self.assertEqual((a.activite, a.zone, a.montant), ('ACHAT_FDT', self.zone, -5000))


class Comptabilite(TestCase):
    """Les pièces du module 8 portent leur centre de coûts jusqu'au journal analytique."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Assureur')
        cls.export = CentreCout.objects.get(code='EXPORT')
        cls.assurance = Compte.objects.get(numero='625')

    def test_la_ligne_libre_d_une_facture_fournisseur_suit_son_centre(self):
        f = FactureFournisseur.objects.create(fournisseur=self.fournisseur, reference='A-1', date=J)
        LigneFacture.objects.create(facture=f, libelle='Assurance fret', compte=self.assurance, centre_cout=self.export,
                                    quantite=2, prix_unitaire=50000)
        cs.valider_facture(f)
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.centre_cout, a.activite, a.montant, a.montant_ttc, a.quantite, a.piece, a.origine),
                         (self.export, 'MISE_A_FOB', 100000, 118000, 2, f.numero, 'FACTURE_FOURNISSEUR'))

    def test_l_ecart_sur_facture_suit_l_imputation_de_la_reception(self):
        from achats import services as acs
        from achats.models import CommandeAchat, LigneCommande
        from core.models import CategorieArticle, Entrepot
        travaux = Article.objects.create(code='SRV', designation='Travaux', categorie='FG', unite='u',
                                         famille=CategorieArticle.objects.get(code='TRAVAUX'))
        c = CommandeAchat.objects.create(fournisseur=self.fournisseur, date=J, entrepot=Entrepot.objects.get(code='U01-MAGA'))
        LigneCommande.objects.create(commande=c, article=travaux, quantite=1, prix_unitaire=80000)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        acs.valider_reception(c.receptions.get())
        lignes, _ = cs.a_facturer(self.fournisseur)
        f = cs.creer_facture(self.fournisseur, 'T-1', J, [l['lr'].pk for l in lignes])
        ligne = f.lignes.get()
        ligne.prix_unitaire = 81000                       # 1 000 F au-dessus de la commande : dans la tolérance
        ligne.save()
        cs.valider_facture(f)
        ecart = EcritureAnalytique.objects.get(piece=f.numero)
        self.assertEqual((ecart.centre_cout.code, ecart.activite, ecart.compte.numero, ecart.montant),
                         ('MAINT-U01', 'USINAGE', '6588', 1000))

    def test_regularisation_abonnement_et_provision_portent_leur_centre(self):
        cs.valider_regularisation(Regularisation.objects.create(type='CAP', date=J, libelle='Fret export', montant=1000,
                                                                compte=Compte.objects.get(numero='6181'), centre_cout=self.export))
        # La charge à payer et son extourne s'annulent sur le même centre.
        self.assertEqual([(a.centre_cout, a.montant) for a in EcritureAnalytique.objects.order_by('date')],
                         [(self.export, 1000), (self.export, -1000)])
        EcritureAnalytique.objects.all().delete()
        PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance', compte=self.assurance, montant_total=120000,
                                      nb_periodes=12, date_debut=date(2026, 1, 1), centre_cout=self.export)
        cs.generer_plans(MARS)
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.centre_cout, a.activite, a.montant), (self.export, 'MISE_A_FOB', 10000))
        EcritureAnalytique.objects.all().delete()
        commercial = CentreCout.objects.get(code='COMMERCIAL')
        cs.doter_provision(Provision.objects.create(type='RISQUES', date=J, libelle='Litige client', montant=500000,
                                                    centre_cout=commercial))
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.centre_cout, a.activite, a.montant), (commercial, 'FRAIS_VENTE', 500000))


class Fiabilisation(TestCase):
    """Routine d'import, réconciliation avec la comptabilité générale et correction des affectations."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.export = CentreCout.objects.get(code='EXPORT')

    def assurance(self):
        e = ecrire('OD', J, 'Assurance', [('625', None, 1000, 0), ('521', None, 0, 1000)], 'PIECE-1')
        return e, EcritureAnalytique.objects.get(ligne__ecriture=e)

    def test_la_routine_importe_les_ecritures_comptables_non_imputees(self):
        e, a = self.assurance()
        a.delete()                                           # comme une écriture antérieure au contrôle de gestion
        self.assertEqual(gs.reconciliation(MARS, FIN_MARS)['non_imputees'], 1000)
        self.assertEqual(gs.importer_ecritures(), 1)
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.activite, a.montant, a.sequence(), a.origine), ('ADMINISTRATIF', 1000, e.numero, 'IMPORT_COMPTA'))
        self.assertEqual((gs.importer_ecritures(), gs.reconciliation(MARS, FIN_MARS)['non_imputees']), (0, 0))

    def test_la_routine_reprend_le_centre_d_une_ecriture_de_l_ancien_journal(self):
        e, a = self.assurance()
        a.delete()
        ancienne = EcritureAnalytique.objects.create(date=J, centre_cout=self.export, origine='REPRISE', piece='PIECE-1',
                                                     libelle='Ancien journal', quantite=1, montant=1000)
        self.assertEqual(gs.importer_ecritures(), 1)
        a = EcritureAnalytique.objects.get()
        self.assertEqual((a.pk, a.activite, a.compte.numero, a.sequence()), (ancienne.pk, 'MISE_A_FOB', '625', e.numero))

    def test_la_reconciliation_explique_l_ecart_avec_le_resultat_comptable(self):
        camion = CentreCout.objects.create(code='VH0001', libelle='Camion', type='INDIRECT', unite_oeuvre='km')
        ecrire('VTE', J, 'Vente', [('4111', None, 5000, 0), ('7022', None, 0, 5000)])
        self.assurance()
        ecrire('ACH', J, 'Gasoil', [('605', None, 300, 0, {'centre_cout': camion}), ('521', None, 0, 300)])
        ecrire('ACH', date(2026, 4, 2), 'Hors période', [('605', None, 77, 0), ('521', None, 0, 77)])
        r = gs.reconciliation(MARS, FIN_MARS)
        # La charge du camion attend sa répartition : elle est dans le résultat comptable, pas encore dans celui de gestion.
        self.assertEqual((r['resultat_comptable'], r['a_repartir'], r['resultat_gestion'], r['ecart']), (3700, 300, 4000, 0))

    def test_corriger_une_affectation_garde_la_sequence_et_trace_la_correction(self):
        e, a = self.assurance()
        gs.corriger(a, None, {'centre_cout': str(self.export.pk)})
        a.refresh_from_db()
        self.assertEqual((a.centre_cout, a.activite, a.sequence()), (self.export, 'MISE_A_FOB', e.numero))
        trace = Historique.objects.get(action='Correction d\'affectation')
        self.assertIn('ADMINISTRATIF → MISE_A_FOB', trace.detail)

    def test_le_nouveau_centre_apporte_son_site_et_sa_zone(self):
        _, a = self.assurance()
        dabou = ZoneCollecte.objects.create(code='DABOU', libelle='Dabou')
        collecte = CentreCout.objects.create(code='COL-DABOU', libelle='Collecte Dabou', type='PRINCIPAL', activite='ACHAT_FDT',
                                             zone=dabou, usine=Usine.objects.get(code='U02'))
        gs.corriger(a, None, {'centre_cout': str(collecte.pk)})
        a.refresh_from_db()
        self.assertEqual((a.activite, a.zone, a.usine.code), ('ACHAT_FDT', dabou, 'U02'))

    def test_corriger_une_partie_du_montant_scinde_l_ecriture(self):
        e, a = self.assurance()
        gs.corriger(a, None, {'centre_cout': str(self.export.pk), 'montant': '400'})
        self.assertEqual(soldes(EcritureAnalytique.objects.all(), 'activite'), {'ADMINISTRATIF': 600, 'MISE_A_FOB': 400})
        self.assertEqual({x.sequence() for x in EcritureAnalytique.objects.all()}, {e.numero})
        # La scission est tracée sur les deux écritures : la part réaffectée et celle qui reste.
        self.assertEqual(Historique.objects.filter(action='Correction d\'affectation').count(), 2)
        with self.assertRaises(ErreurMetier):
            gs.corriger(a, None, {'centre_cout': str(self.export.pk), 'montant': '700'})     # il ne reste que 600

    def test_l_activite_d_un_centre_principal_ne_se_contredit_pas(self):
        _, a = self.assurance()
        gs.corriger(a, None, {'activite': 'FRAIS_VENTE'})                 # sans centre : l'activité se choisit
        a.refresh_from_db()
        self.assertEqual(a.activite, 'FRAIS_VENTE')
        gs.corriger(a, None, {'centre_cout': str(self.export.pk)})
        with self.assertRaises(ErreurMetier):
            gs.corriger(a, None, {'activite': 'USINAGE'})                 # le centre EXPORT impose la mise à FOB
        gs.corriger(a, None, {'centre_cout': gs.AUCUN})                    # sans centre : retour à l'activité du compte
        a.refresh_from_db()
        self.assertEqual((a.centre_cout, a.activite), (None, 'ADMINISTRATIF'))

    def test_la_correction_du_bon_de_sortie_se_propage_au_journal_analytique(self):
        from achats import services as acs
        from achats.models import CommandeAchat, LigneCommande, LigneSortie, SortieStock
        from core.models import CategorieArticle, Entrepot
        magasin = Entrepot.objects.get(code='U01-MAGA')
        piece = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                       famille=CategorieArticle.objects.get(code='PIECES'))
        c = CommandeAchat.objects.create(fournisseur=Tiers.objects.create(type='FRAIS_GENERAUX', nom='F'), date=J, entrepot=magasin)
        LigneCommande.objects.create(commande=c, article=piece, quantite=10, prix_unitaire=1000)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        acs.valider_reception(c.receptions.get())
        sortie = SortieStock.objects.create(date=J, entrepot=magasin, centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        LigneSortie.objects.create(sortie=sortie, article=piece, quantite=4)
        acs.valider_sortie(sortie)
        acs.corriger_centre_sortie(sortie, None, {'centre_cout': str(CentreCout.objects.get(code='ADMIN').pk)})
        sortie.refresh_from_db()
        self.assertEqual(sortie.centre_cout.code, 'ADMIN')
        self.assertEqual(soldes(EcritureAnalytique.objects.filter(piece=sortie.numero), 'centre_cout__code'),
                         {'ACHSTK': -4000, 'ADMIN': 4000})
        self.assertEqual(soldes(EcritureAnalytique.objects.filter(piece=sortie.numero), 'activite'),
                         {'': -4000, 'ADMINISTRATIF': 4000})


class Repartitions(TestCase):
    """Exemple du cahier des charges : le camion VH0001, réparti selon ses kilomètres (§ 9.1.3)."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        Compte.objects.create(numero='6052', libelle='Carburant')
        Compte.objects.create(numero='6242', libelle='Pneumatiques')
        dabou = ZoneCollecte.objects.create(code='DABOU', libelle='Dabou')
        cls.camion = CentreCout.objects.create(code='VH0001', libelle='Camion de transport', type='INDIRECT', unite_oeuvre='km')
        cls.dabou = CentreCout.objects.create(code='COL-DABOU', libelle='Collecte zone Dabou', type='PRINCIPAL',
                                              activite='ACHAT_FDT', zone=dabou)
        cls.transferts = CentreCout.objects.create(code='TRANSFERTS', libelle='Transferts inter-sites', type='PRINCIPAL',
                                                   activite='USINAGE')
        cls.export = CentreCout.objects.get(code='EXPORT')
        for compte, montant in (('6052', 100000), ('6242', 40000)):
            ecrire('ACH', J, 'Charge du camion', [(compte, None, montant, 0, {'centre_cout': cls.camion}), ('521', None, 0, montant)])
        # Kilomètres saisis au jour le jour, par centre consommateur.
        for jour, centre, km in ((2, cls.dabou, 200), (9, cls.dabou, 250), (12, cls.transferts, 300), (20, cls.export, 250)):
            UniteOeuvre.objects.create(date=date(2026, 3, jour), charge=cls.camion, centre=centre, quantite=km)

    def repartir(self):
        gs.calculer_cles(MARS)
        gs.repartir(MARS)
        return Repartition.objects.get()

    def test_les_cles_sont_les_pourcentages_des_unites_d_oeuvre_du_mois(self):
        UniteOeuvre.objects.create(date=date(2026, 4, 1), charge=self.camion, centre=self.export, quantite=999)   # avril
        self.assertEqual(gs.calculer_cles(MARS), 1)
        cles = {c.centre.code: (c.unites, c.pourcentage) for c in Repartition.objects.get().cles.all()}
        self.assertEqual(cles, {'COL-DABOU': (450, 45), 'TRANSFERTS': (300, 30), 'EXPORT': (250, 25)})

    def test_chaque_compte_general_est_reparti_separement(self):
        rep = self.repartir()
        recu = {(a.centre_cout.code, a.compte.numero): a.montant for a in EcritureAnalytique.objects.filter(piece=rep.numero)}
        self.assertEqual(recu, {('VH0001', '6052'): -100000, ('COL-DABOU', '6052'): 45000, ('TRANSFERTS', '6052'): 30000,
                                ('EXPORT', '6052'): 25000, ('VH0001', '6242'): -40000, ('COL-DABOU', '6242'): 18000,
                                ('TRANSFERTS', '6242'): 12000, ('EXPORT', '6242'): 10000})
        # Le camion est soldé ; chaque activité a reçu sa quote-part, datée de la fin du mois.
        self.assertEqual(soldes(EcritureAnalytique.objects.all(), 'activite'),
                         {'': 0, 'ACHAT_FDT': 63000, 'MISE_A_FOB': 35000, 'USINAGE': 42000})
        self.assertEqual(set(EcritureAnalytique.objects.filter(piece=rep.numero).values_list('date', flat=True)), {FIN_MARS})
        self.assertEqual((rep.statut, rep.montant), ('REPARTIE', 140000))
        self.assertEqual(EcritureAnalytique.objects.get(centre_cout=self.dabou, compte__numero='6052').zone.code, 'DABOU')

    def test_relancer_la_routine_ne_double_rien_et_prend_les_nouvelles_charges(self):
        self.repartir()
        ecrire('ACH', date(2026, 3, 30), 'Carburant', [('6052', None, 20000, 0, {'centre_cout': self.camion}), ('521', None, 0, 20000)])
        rep = self.repartir()
        self.assertEqual(soldes(EcritureAnalytique.objects.all(), 'activite'),
                         {'': 0, 'ACHAT_FDT': 72000, 'MISE_A_FOB': 40000, 'USINAGE': 48000})
        self.assertEqual((Repartition.objects.count(), rep.montant), (1, 160000))

    def test_les_arrondis_ne_perdent_pas_un_franc(self):
        UniteOeuvre.objects.all().delete()
        for centre in (self.dabou, self.transferts, self.export):
            UniteOeuvre.objects.create(date=J, charge=self.camion, centre=centre, quantite=1)
        # 100,01 F de plus : trois quotes-parts arrondies au centime en perdraient un, la dernière l'absorbe.
        ecrire('ACH', J, 'Péage', [('6052', None, D('100.01'), 0, {'centre_cout': self.camion}), ('521', None, 0, D('100.01'))])
        rep = self.repartir()
        self.assertEqual([c.pourcentage for c in rep.cles.order_by('id')], [D('33.33'), D('33.33'), D('33.34')])
        repartition = EcritureAnalytique.objects.filter(piece=rep.numero)
        self.assertEqual(soldes(repartition, 'centre_cout__code')['VH0001'], D('-140100.01'))
        # Ce qui quitte le camion arrive en totalité dans les centres consommateurs.
        self.assertEqual((soldes(repartition, 'origine'), rep.montant), ({'REPARTITION': 0}, D('140100.01')))

    def test_corriger_une_charge_deja_repartie_relance_la_repartition(self):
        self.repartir()
        pneus = EcritureAnalytique.objects.get(centre_cout=self.camion, compte__numero='6242', origine='')
        gs.corriger(pneus, None, {'centre_cout': str(self.export.pk)})            # les pneus n'étaient pas pour le camion
        self.assertEqual(soldes(EcritureAnalytique.objects.all(), 'activite'),
                         {'': 0, 'ACHAT_FDT': 45000, 'MISE_A_FOB': 65000, 'USINAGE': 30000})
        with self.assertRaises(ErreurMetier):                                       # une quote-part ne se corrige pas à la main
            gs.corriger(EcritureAnalytique.objects.filter(origine='REPARTITION').first(), None, {'activite': 'USINAGE'})

    def test_une_charge_indirecte_sans_unite_d_oeuvre_est_signalee(self):
        autre = CentreCout.objects.create(code='GE01', libelle='Groupe électrogène', type='INDIRECT', unite_oeuvre='heures')
        ecrire('ACH', J, 'Gasoil', [('6052', None, 5000, 0, {'centre_cout': autre}), ('521', None, 0, 5000)])
        self.repartir()
        etat = gs.etat_repartition(MARS)
        self.assertEqual([(l['charge'].code, l['charges'], l['a_repartir'], l['statut']) for l in etat],
                         [('GE01', 5000, 5000, 'SANS_UNITES'), ('VH0001', 140000, 0, 'REPARTIE')])

    def test_un_centre_consommateur_est_un_centre_principal(self):
        with self.assertRaises(ValidationError):
            UniteOeuvre(date=J, charge=self.camion, centre=CentreCout.objects.get(code='ACHSTK'), quantite=1).full_clean()
        with self.assertRaises(ValidationError):
            UniteOeuvre(date=J, charge=self.export, centre=self.dabou, quantite=1).full_clean()


class Scenario(TestCase):
    """Scénario commun aux tests de rentabilité et de pilotage.

    Mars 2026 : 4 200 kg de fond de tasse à 300 F donnent deux colis de 1 260 kg (500 F de matière au kilo) ;
    126 000 F d'usinage (50 F/kg produit) ; le colis déclassé est vendu 1 000 F le kilo ; 25 200 F de mise à FOB,
    12 600 F de frais de vente et 63 000 F de frais administratifs (20, 10 et 50 F par kilo vendu).
    """
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        CentreCharge.objects.update(temps_par_tonne=0)
        PrixApromac.objects.create(mois=MARS, prix_usine=300, prix_bord_champ=285)
        cls.zone = ZoneCollecte.objects.create(code='ABOISSO', libelle='Aboisso')
        cls.tsr10, cls.declasse = colis_en_stock({}, {'p0': D('20')}, zone=cls.zone)
        prs.cloturer_of(cls.tsr10.of, data={'date': '2026-03-20'})
        centre = lambda code: {'centre_cout': CentreCout.objects.get(code=code)}          # noqa: E731
        cls.acheteur = Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF')
        cls.vendre(cls.declasse, 1000)
        ecrire('ACH', J, 'Énergie', [('605', None, 126000, 0, centre('PROD-U01')), ('521', None, 0, 126000)])
        vs._charge('TRANSIT', J, Tiers.objects.create(type='TRANSITAIRE', nom='Transit'), 'Frais de transit', 25200)
        ecrire('ACH', J, 'Commission', [('625', None, 12600, 0, centre('COMMERCIAL')), ('521', None, 0, 12600)])
        ecrire('OD', J, 'Loyer du siège', [('625', None, 63000, 0), ('521', None, 0, 63000)])

    @classmethod
    def vendre(cls, colis, prix):
        f = FactureClient.objects.create(client=cls.acheteur, date=J)
        cs.ajouter_colis(f, [colis.pk], prix)
        cs.valider_facture_client(f)


class Rentabilite(Scenario):
    """Cascade du coût de revient, compte de résultat de gestion et reporting des coûts (§ 9.1.3, 9.4)."""

    def test_cascade_du_cout_de_revient(self):
        c = gs.cascade(MARS, FIN_MARS)
        self.assertEqual((c['kg_produits'], c['kg_vendus']), (2520, 1260))
        self.assertEqual([c[k] for k in ('matiere', 'usinage', 'cout_production', 'mise_a_fob', 'cout_fob')], [500, 50, 550, 20, 570])
        self.assertEqual([c[k] for k in ('frais_vente', 'cout_commercial', 'administratif', 'cout_complet')], [10, 580, 50, 630])
        self.assertEqual((c['prix_vente'], c['marge'], c['taux_marge']), (1000, 370, 37))

    def test_sans_production_ni_vente_la_cascade_ne_se_calcule_pas(self):
        c = gs.cascade(date(2026, 4, 1), date(2026, 4, 30))
        self.assertEqual((c['kg_produits'], c['matiere'], c['cout_fob'], c['marge']), (0, None, None, None))

    def test_une_charge_sans_grade_se_partage_au_prorata_des_kilos_vendus(self):
        self.vendre(self.tsr10, 1500)
        tsr10 = self.tsr10.article
        ecrire('ACH', J, 'Certification TSR10', [('6181', None, 12600, 0, {'grade': tsr10}), ('521', None, 0, 12600)])
        tous, premier, declasse = gs.cascade(MARS, FIN_MARS), gs.cascade(MARS, FIN_MARS, grade=tsr10), \
            gs.cascade(MARS, FIN_MARS, grade=self.declasse.article)
        # 25 200 F communs sur 2 520 kg vendus : 10 F ; les 12 600 F propres au TSR10 ajoutent 10 F à ses 1 260 kg.
        self.assertEqual((tous['mise_a_fob'], premier['mise_a_fob'], declasse['mise_a_fob']), (15, 20, 10))
        self.assertEqual((premier['kg_vendus'], premier['prix_vente'], declasse['prix_vente']), (1260, 1500, 1000))
        # Coûts de production conjoints : même coût au kilo pour tous les grades.
        self.assertEqual((premier['matiere'], premier['usinage'], declasse['matiere']), (500, 50, 500))
        self.assertEqual(premier['marge'], 1500 - (500 + 50 + 20 + 5 + 25))

    def test_compte_de_resultat_de_gestion_du_mois(self):
        r = {l['code']: l['mois'] for l in gs.compte_de_resultat(2026, 3)}
        self.assertEqual(r, {'CA': 1260000, 'ACHAT_FDT': -1260000, 'USINAGE': -126000, 'STOCK_PF': 630000,
                             'MARGE_PRODUCTION': 504000, 'MISE_A_FOB': -25200, 'MARGE_FOB': 478800, 'FRAIS_VENTE': -12600,
                             'ADMINISTRATIF': -63000, 'RESULTAT': 403200})
        # Réconcilié avec la comptabilité générale : rien en attente, aucun écart.
        rec = gs.reconciliation(MARS, FIN_MARS)
        self.assertEqual((rec['resultat_comptable'], rec['resultat_gestion'], rec['ecart']), (403200, 403200, 0))

    def test_cumul_et_exercice_precedent(self):
        ecrire('OD', date(2026, 2, 10), 'Loyer', [('625', None, 3200, 0), ('521', None, 0, 3200)])
        ecrire('VTE', date(2025, 3, 10), 'Vente N-1', [('4111', None, 900000, 0), ('7022', None, 0, 900000)])
        ecrire('VTE', date(2025, 1, 10), 'Vente N-1', [('4111', None, 100000, 0), ('7022', None, 0, 100000)])
        r = {l['code']: l for l in gs.compte_de_resultat(2026, 3)}
        self.assertEqual((r['RESULTAT']['mois'], r['RESULTAT']['cumul']), (403200, 400000))
        self.assertEqual((r['CA']['mois_n1'], r['CA']['cumul_n1'], r['RESULTAT']['cumul_n1']), (900000, 1000000, 1000000))

    def test_le_compte_de_resultat_se_decline_par_site(self):
        usine2 = Usine.objects.get(code='U02')
        r = {l['code']: l['mois'] for l in gs.compte_de_resultat(2026, 3, usine=usine2)}
        self.assertEqual((r['CA'], r['RESULTAT']), (0, 0))
        r = {l['code']: l['mois'] for l in gs.compte_de_resultat(2026, 3, usine=Usine.objects.get(code='U01'))}
        # Le site porte ses ventes, sa matière, son usinage et sa production ; pas les frais communs sans site.
        self.assertEqual((r['CA'], r['MARGE_PRODUCTION'], r['MISE_A_FOB'], r['ADMINISTRATIF']), (1260000, 504000, 0, 0))

    def test_performance_par_site(self):
        site, = [s for s in gs.par_site(MARS, FIN_MARS) if s['kg_produits']]
        self.assertEqual((site['usine'].code, site['kg_fdt'], site['kg_produits'], site['rendement']), ('U01', 4200, 2520, 60))
        self.assertEqual((site['matiere'], site['usinage'], site['cout_production']), (500, 50, 550))

    def test_cout_d_achat_par_zone_de_collecte(self):
        dabou = ZoneCollecte.objects.create(code='DABOU', libelle='Dabou')
        collecte = CentreCout.objects.create(code='COL-ABOISSO', libelle='Collecte Aboisso', type='PRINCIPAL',
                                             activite='ACHAT_FDT', zone=self.zone)
        ecrire('ACH', J, 'Carburant de collecte', [('605', None, 42000, 0, {'centre_cout': collecte}), ('521', None, 0, 42000)])
        zones = {z['zone']: z for z in gs.achats_par_zone(MARS, FIN_MARS)}
        z = zones[self.zone]
        self.assertEqual((z['kg'], z['achats'], z['prix_kg'], z['frais'], z['cout_kg']), (4200, 1260000, 300, 42000, 310))
        self.assertNotIn(dabou, zones)

    def test_evolution_mensuelle_des_couts_unitaires(self):
        mois = gs.evolution(2026)
        self.assertEqual(len(mois), 12)
        self.assertEqual((mois[2]['cout_fob'], mois[2]['cout_complet'], mois[1]['cout_fob']), (570, 630, None))


def classeur(*lignes):
    """Fichier Excel au format du modèle d'import des budgets."""
    wb = openpyxl.Workbook()
    wb.active.append(gs.COLONNES_BUDGET)
    for ligne in lignes:
        wb.active.append(list(ligne))
    fichier = io.BytesIO()
    wb.save(fichier)
    fichier.seek(0)
    return fichier


class Budgets(TestCase):
    """Budget en deux couches : maquette depuis les réalisés, import Excel, validation, écarts, CAPEX (§ 9.2)."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.tsr10 = Article.objects.get(code='TSR10')
        cls.prod = CentreCout.objects.get(code='PROD-U01')
        cls.realiser(2025, 3, 2000, 1000, [300000, 100000])
        cls.realiser(2025, 4, 0, 0, [250000])
        camion = CentreCout.objects.create(code='VH0001', libelle='Camion', type='INDIRECT', unite_oeuvre='km')
        ecrire('ACH', date(2025, 3, 5), 'Gasoil', [('605', None, 50000, 0, {'centre_cout': camion}), ('521', None, 0, 50000)])

    @classmethod
    def realiser(cls, annee, mois, kg, prix, energies):
        """Ventes export de TSR10 (kilos × prix) et factures d'énergie de l'usine 1 dans le mois."""
        if kg:
            ecrire('VTE', date(annee, mois, 10), 'Vente', [('4111', None, kg * prix, 0), (
                '7022', None, 0, kg * prix, {'grade': cls.tsr10, 'quantite': kg})])
        for montant in energies:
            ecrire('ACH', date(annee, mois, 12), 'Énergie', [('605', None, montant, 0, {'centre_cout': cls.prod}),
                                                             ('521', None, 0, montant)])

    def budget(self, **champs):
        return Budget.objects.create(**{'annee': 2026, 'libelle': 'Budget 2026', **champs})

    def ligne(self, b, compte, mois, montant, **champs):
        return LigneBudgetDetail.objects.create(budget=b, compte=Compte.objects.get(numero=compte), mois=mois, montant=montant,
                                                libelle='Ligne', **champs)

    def valider(self, b):
        gs.soumettre_budget(b)
        gs.valider_codir(b)
        gs.valider_budget(b)
        b.refresh_from_db()
        return b

    def test_la_maquette_reprend_les_realises_par_centre_compte_axe_et_mois(self):
        b = self.budget()
        gs.generer_maquette(b, None, {'annee_source': '2025'})
        details = {(d.compte.numero, d.mois): (d.centre_cout and d.centre_cout.code, d.activite, d.grade and d.grade.code,
                                               d.quantite, d.prix_unitaire, d.montant) for d in b.details.all()}
        # Le produit se budgète en positif ; la charge du camion, pas encore répartie, n'a pas d'activité : hors maquette.
        self.assertEqual(details, {('7022', 3): (None, 'CA', 'TSR10', 2000, 1000, 2000000),
                                   ('605', 3): ('PROD-U01', 'USINAGE', None, 0, 0, 400000),
                                   ('605', 4): ('PROD-U01', 'USINAGE', None, 0, 0, 250000)})
        energie = b.details.get(compte__numero='605', mois=3)
        self.assertEqual((energie.source, gs.ecritures_d_origine(energie).count()), ('MAQUETTE', 2))   # zoom sur l'origine
        gs.generer_maquette(b, None, {'annee_source': '2025', 'evolution': '10'})        # hypothèse : + 10 %
        vente = b.details.get(compte__numero='7022')
        self.assertEqual((b.details.count(), vente.quantite, vente.prix_unitaire, vente.montant), (3, 2000, 1100, 2200000))

    def test_la_consolidation_agrege_les_details_et_garde_le_zoom(self):
        b = self.budget()
        self.ligne(b, '605', 3, 400000, centre_cout=self.prod)
        self.ligne(b, '605', 3, 50000, centre_cout=self.prod, article=Article.objects.get(code='FDT'), quantite=10, prix_unitaire=5000)
        self.ligne(b, '605', 4, 250000, centre_cout=self.prod)
        b.refresh_from_db()
        self.assertTrue(b.a_consolider)
        gs.consolider(b)
        b.refresh_from_db()
        consolide = {l.mois: l for l in b.lignes.all()}
        self.assertEqual((b.a_consolider, consolide[3].montant, consolide[3].activite, consolide[4].montant),
                         (False, 450000, 'USINAGE', 250000))
        self.assertEqual(gs.details_de(consolide[3]).count(), 2)

    def test_la_ligne_mensualisee_se_repartit_par_douziemes_le_reste_en_decembre(self):
        b = self.budget()
        gs.ajouter_ligne_mensualisee(b, None, {'compte': str(Compte.objects.get(numero='605').pk), 'centre': str(self.prod.pk),
                                               'libelle': 'Énergie', 'quantite': '10', 'prix': '100000'})
        self.assertEqual(list(b.details.order_by('mois').values_list('mois', 'quantite', 'montant')),
                         [(m, D('0.833'), 83333) for m in range(1, 12)] + [(12, D('0.837'), 83337)])

    def test_une_ligne_de_budget_se_construit_sur_un_centre_principal(self):
        b = self.budget()
        with self.assertRaises(ValidationError):
            LigneBudgetDetail(budget=b, compte=Compte.objects.get(numero='605'), mois=1, montant=1, libelle='x',
                              centre_cout=CentreCout.objects.get(code='VH0001')).full_clean()
        with self.assertRaises(ValidationError):                                          # quantité × prix ≠ montant
            LigneBudgetDetail(budget=b, compte=Compte.objects.get(numero='605'), mois=1, quantite=10, prix_unitaire=100,
                              montant=5000, libelle='x').full_clean()
        ligne = LigneBudgetDetail(budget=b, compte=Compte.objects.get(numero='605'), mois=1, quantite=10, prix_unitaire=100,
                                  libelle='x')
        ligne.full_clean()
        self.assertEqual((ligne.montant, ligne.activite), (1000, 'USINAGE'))               # montant et activité déduits

    def test_import_excel_controle_les_referentiels_et_les_montants(self):
        b = self.budget()
        vente = ['', '7022', 'CA', 'TSR10', 'U01', '', 'Ventes export', 12000, 1500] + [1500000] * 12
        bilan = gs.importer_budget(b, classeur(
            ['PROD-U01', '605', '', '', '', '', 'Énergie', '', ''] + [100000] * 12,
            vente,
            ['PROD-U01', '999999', '', '', '', '', 'Compte inconnu', '', ''] + [1] * 12,
            ['INCONNU', '605', '', '', '', '', 'Centre inconnu', '', ''] + [1] * 12,
            ['PROD-U01', '605', 'MISE_A_FOB', '', '', '', 'Activité contraire au centre', '', ''] + [1] * 12,
            ['', '625', '', '', '', '', 'Arrondi', 3, D('333.33')] + [1000] + [0] * 11,
            ['', '625', '', '', '', '', 'Incohérent', 3, 500] + [1000] + [0] * 11,
            vente,                                                                           # doublon : fusionné
        ))
        self.assertEqual(bilan['lignes'], 4)
        self.assertEqual([n for n, _ in bilan['rejets']], [4, 5, 6, 8])
        self.assertIn('999999', bilan['rejets'][0][1])
        self.assertEqual([n for n, _ in bilan['alertes']], [7, 9])                           # arrondi signalé, doublon fusionné
        energie = b.details.filter(compte__numero='605')
        self.assertEqual((energie.count(), energie.first().activite, energie.first().source), (12, 'USINAGE', 'IMPORT'))
        mars = b.lignes.get(compte__numero='7022', mois=3)                                   # consolidé à l'import
        self.assertEqual((mars.montant, mars.quantite, mars.grade, mars.usine.code), (3000000, 2000, self.tsr10, 'U01'))
        # Paramétrage « rejeter les doublons » : la seconde ligne de vente est refusée ; l'import remplace le précédent.
        Parametre.objects.filter(cle='BUDGET_DOUBLONS').update(valeur='REJETER')
        bilan = gs.importer_budget(b, classeur(vente, vente))
        self.assertEqual((bilan['lignes'], [n for n, _ in bilan['rejets']]), (1, [3]))
        self.assertEqual(b.lignes.get(compte__numero='7022', mois=3).montant, 1500000)
        self.assertFalse(b.details.filter(compte__numero='605').exists())

    def test_le_modele_exporte_se_reimporte_a_l_identique(self):
        b = self.budget()
        gs.generer_maquette(b, None, {'annee_source': '2025'})
        avant = sorted(b.details.values_list('compte__numero', 'mois', 'quantite', 'montant'))
        autre = self.budget(libelle='Copie')
        bilan = gs.importer_budget(autre, io.BytesIO(gs.exporter_budget(b)))
        self.assertEqual((bilan['rejets'], sorted(autre.details.values_list('compte__numero', 'mois', 'quantite', 'montant'))),
                         ([], avant))

    def test_circuit_de_validation_et_verrouillage(self):
        b = self.budget()
        with self.assertRaises(ErreurMetier):
            gs.soumettre_budget(b)                                         # un budget vide ne se soumet pas
        ligne = self.ligne(b, '605', 3, 400000, centre_cout=self.prod)
        with self.assertRaises(ErreurMetier):
            gs.valider_budget(b)                                           # le comité de direction d'abord
        b = self.valider(b)
        self.assertEqual((b.statut, b.reference, b.lignes.count()), ('VALIDE', True, 1))
        # Verrouillé : ni modification, ni import, ni maquette, ni suppression.
        ligne.montant = 1
        for interdit in (ligne.save, ligne.delete, b.delete, lambda: gs.generer_maquette(b, None, {'annee_source': '2025'}),
                         lambda: gs.importer_budget(b, classeur()), lambda: gs.consolider(b)):
            with self.assertRaises(ErreurMetier):
                interdit()
        self.assertEqual(b.lignes.get().montant, 400000)

    def test_une_revision_est_une_nouvelle_version_qui_devient_la_reference(self):
        initial = self.budget()
        self.ligne(initial, '605', 3, 400000, centre_cout=self.prod)
        initial = self.valider(initial)
        gs.reviser_budget(initial)
        revision = Budget.objects.get(revision_de=initial)
        self.assertEqual((revision.type, revision.statut, revision.details.get().montant, revision.reference),
                         ('REVISE', 'BROUILLON', 400000, False))
        detail = revision.details.get()
        detail.montant = 500000
        detail.save()
        revision = self.valider(revision)
        initial.refresh_from_db()
        self.assertEqual((initial.reference, revision.reference, gs.budget_de_reference(2026)), (False, True, revision))
        simulation = self.budget(type='SIMULATION')
        self.ligne(simulation, '605', 3, 1, centre_cout=self.prod)
        self.assertFalse(self.valider(simulation).reference)               # une simulation ne sert jamais au suivi
        self.assertEqual(gs.budget_de_reference(2026), revision)

    def test_rejet_et_retour_en_preparation(self):
        b = self.budget()
        self.ligne(b, '605', 3, 400000, centre_cout=self.prod)
        gs.soumettre_budget(b)
        gs.rejeter_budget(b, None, {'motif': 'Charges à revoir'})
        b.refresh_from_db()
        self.assertEqual((b.statut, b.motif_rejet), ('BROUILLON', 'Charges à revoir'))

    def test_ecarts_sur_quantite_et_sur_prix(self):
        b = self.budget()
        self.ligne(b, '7022', 3, 2000000, grade=self.tsr10, quantite=2000, prix_unitaire=1000)
        self.ligne(b, '605', 3, 400000, centre_cout=self.prod)
        b = self.valider(b)
        self.realiser(2026, 3, 1800, 1100, [460000])
        suivi = {l['code']: l for l in gs.suivi_budget(b, 3, 3)}
        ca, usinage = suivi['CA'], suivi['USINAGE']
        # 200 kg de moins au prix budgété, 100 F de plus sur les kilos vendus : − 200 000 + 180 000.
        self.assertEqual((ca['budget'], ca['realise'], ca['ecart'], ca['ecart_quantite'], ca['ecart_prix'], ca['favorable']),
                         (2000000, 1980000, -20000, -200000, 180000, False))
        self.assertEqual((usinage['budget'], usinage['realise'], usinage['ecart'], usinage['taux'], usinage['favorable']),
                         (400000, 460000, 60000, 15, False))
        self.assertEqual((suivi['RESULTAT']['budget'], suivi['RESULTAT']['realise']), (1600000, 1520000))
        self.assertEqual(gs.ecart_budgetaire_global(b, 3, 3), 15)                       # charges : + 15 % sur le budget
        # Le compte de résultat de gestion se compare au budget de référence.
        r = {l['code']: l for l in gs.compte_de_resultat(2026, 3)}
        self.assertEqual((r['CA']['budget_mois'], r['USINAGE']['budget_mois'], r['RESULTAT']['budget_cumul']),
                         (2000000, -400000, 1600000))
        # Détail d'une activité par compte et centre budgétaire.
        detail, = gs.suivi_detail(b, 'USINAGE', 3, 3)
        self.assertEqual((detail['compte'].numero, detail['centre'], detail['ecart']), ('605', self.prod, 60000))

    def test_bons_a_budgetiser_capex(self):
        from achats import services as acs
        from achats.models import CommandeAchat, LigneCommande
        from core.models import CategorieArticle, Entrepot
        materiel = Compte.objects.get(numero='2411')
        b = self.budget()
        self.ligne(b, '605', 3, 400000, centre_cout=self.prod)
        sechoir = self.ligne(b, '2411', 6, 30000000)
        sechoir.libelle = 'Second séchoir'
        sechoir.save()
        with self.assertRaises(ErreurMetier):
            gs.planifier_capex(b)                                          # après la validation du budget seulement
        b = self.valider(b)
        self.assertEqual(gs.planifier_capex(b), 1)
        self.assertEqual(gs.planifier_capex(b), 0)                         # déjà planifié
        bon = BonCapex.objects.get()
        self.assertEqual((bon.libelle, bon.compte, bon.dotation, bon.statut, bon.periode), ('Second séchoir', materiel, 30000000,
                                                                                         'BROUILLON', date(2026, 6, 1)))
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur')
        equipement = Article.objects.create(code='SECHOIR', designation='Séchoir', categorie='FG', unite='u',
                                            famille=CategorieArticle.objects.get(code='TRAVAUX'))

        def commande(montant):
            c = CommandeAchat.objects.create(fournisseur=fournisseur, date=J, entrepot=Entrepot.objects.get(code='U01-MAGA'),
                                             bon_capex=bon)
            LigneCommande.objects.create(commande=c, article=equipement, quantite=1, prix_unitaire=montant)
            acs.soumettre_commande(c)
            return c
        premiere = commande(20000000)
        with self.assertRaises(ErreurMetier):
            acs.valider_commande(premiere)                                 # le bon n'est pas encore approuvé
        gs.approuver_capex(bon)
        acs.valider_commande(premiere)
        with self.assertRaises(ErreurMetier):
            acs.valider_commande(commande(15000000))                       # 20 + 15 > 30 millions de dotation
        self.assertEqual((bon.engage(), bon.realise(), bon.disponible()), (20000000, 0, 10000000))
        acs.valider_reception(premiere.receptions.get())
        self.assertFalse(EcritureAnalytique.objects.filter(piece__startswith='RCP').exists())   # un investissement n'est pas une charge
        from core.models import LigneEcriture
        self.assertEqual(LigneEcriture.objects.get(compte=materiel).debit, 20000000)
        lignes, _ = cs.a_facturer(fournisseur)
        cs.valider_facture(cs.creer_facture(fournisseur, 'F-1', J, [l['lr'].pk for l in lignes]))
        self.assertEqual((bon.engage(), bon.realise(), bon.disponible()), (20000000, 20000000, 10000000))


class Pilotage(Scenario):
    """Coûts standards, indicateurs clés, alertes et trésorerie glissante (§ 9.3, 9.4.2, 9.5)."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.campagne = Campagne.objects.create(code='2026', libelle='Campagne 2026', date_debut=date(2026, 1, 1),
                                               date_fin=date(2026, 12, 31))
        # Standard : fond de tasse à 250 F et 62,5 % de rendement, soit 400 F de matière par kilo produit.
        cls.standard = CoutStandard.objects.create(campagne=cls.campagne, prix_fdt=250, rendement=D('62.5'), usinage=45,
                                                   mise_a_fob=25, frais_vente=10, administratif=40)

    def test_le_standard_donne_sa_cascade(self):
        self.assertEqual((self.standard.matiere(), self.standard.cout_fob(), self.standard.cout_complet()), (400, 470, 520))

    def test_ecarts_entre_standard_et_reel_par_activite(self):
        e = {l['code']: l for l in gs.ecarts_standard(MARS, FIN_MARS)}
        # Matière : 100 F de plus au kilo sur 2 520 kg produits, dont le prix d'achat et dont le rendement.
        matiere = e['ACHAT_FDT']
        self.assertEqual((matiere['standard'], matiere['reel'], matiere['volume'], matiere['ecart']), (400, 500, 2520, 252000))
        self.assertEqual((matiere['ecart_prix'], matiere['ecart_quantite']), (210000, 42000))
        self.assertEqual((e['USINAGE']['ecart'], e['USINAGE']['favorable']), (12600, False))
        self.assertEqual((e['MISE_A_FOB']['volume'], e['MISE_A_FOB']['ecart'], e['MISE_A_FOB']['favorable']), (1260, -6300, True))
        self.assertEqual((e['COUT_FOB']['standard'], e['COUT_FOB']['reel']), (470, 570))

    def test_ecarts_matiere_par_ordre_de_fabrication(self):
        ligne, = gs.ecarts_par_of(MARS, FIN_MARS)
        self.assertEqual((ligne['of'], ligne['kg_fdt'], ligne['kg_produits'], ligne['rendement'], ligne['prix_fdt']),
                         (self.tsr10.of, 4200, 2520, 60, 300))
        self.assertEqual((ligne['ecart_prix'], ligne['ecart_quantite'], ligne['ecart']), (210000, 42000, 252000))

    def test_indicateurs_cles_compares_a_leur_cible(self):
        Indicateur.objects.filter(code='RENDEMENT').update(cible=62, seuil=61)          # alerte sous 61 %
        Indicateur.objects.filter(code='USINAGE').update(cible=45, seuil=55)            # alerte au-dessus de 55 F
        k = {i['code']: i for i in gs.indicateurs(MARS, FIN_MARS)}
        self.assertEqual([k[c]['valeur'] for c in ('COUT_FOB', 'MARGE', 'RENDEMENT', 'USINAGE')], [570, 37, 60, 50])
        self.assertEqual((k['RENDEMENT']['alerte'], k['USINAGE']['alerte'], k['RENDEMENT']['cible']), (True, False, 62))
        self.assertEqual((k['COUT_FOB']['standard'], k['COUT_FOB']['alerte']), (470, True))     # au-dessus du standard
        self.assertEqual((k['ECART_BUDGET']['valeur'], k['COUT_FOB']['precedent']), (None, None))   # ni budget, ni février

    def test_tresorerie_nette_et_couverture(self):
        CompteTresorerie.objects.filter(code='BQ-XOF').update(solde_initial=9000000)
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        # 2 700 000 F décaissés en 90 jours, soit 30 000 F par jour : les 7 200 000 F en banque couvrent 240 jours.
        from core.models import mouvement_tresorerie
        mouvement_tresorerie(banque, date(2026, 2, 10), 'Règlement', 'R1', -2700000, nature='FOURNISSEURS')
        mouvement_tresorerie(banque, date(2026, 2, 12), 'Encaissement', 'E1', 900000, nature='VENTES_LOCALES')
        k = {i['code']: i for i in gs.indicateurs(MARS, FIN_MARS)}
        self.assertEqual((k['TRESORERIE']['valeur'], k['COUVERTURE']['valeur']), (7200000, 240))

    def test_le_solde_initial_d_un_compte_en_devises_n_entre_pas_dans_la_position_en_francs(self):
        """Exprimé en dollars, il ne s'additionne pas aux francs : seuls les mouvements du compte y entrent, par leur
        contre-valeur."""
        CompteTresorerie.objects.filter(code='BQ-XOF').update(solde_initial=9000000)
        CompteTresorerie.objects.filter(code='BQ-USD').update(solde_initial=15000)
        self.assertEqual(gs.tresorerie_nette(FIN_MARS), 9000000)

    def test_tresorerie_glissante_sur_treize_semaines(self):
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        CompteTresorerie.objects.filter(code='BQ-XOF').update(solde_initial=10000000)
        facture = FactureClient.objects.get()
        cs.valider_reglement(Reglement.objects.create(facture_client=facture, date=J, compte_tresorerie=banque,
                                                      montant=facture.reste()))                # 1 486 800 F encaissés
        EcheanceTresorerie.objects.create(rubrique='EMPRUNTS', nature='Emprunt', date=date(2026, 4, 8), montant=9000000)
        t = gs.tresorerie_glissante(date(2026, 3, 18))
        self.assertEqual((len(t['semaines']), [s['realise'] for s in t['semaines']].count(True)), (17, 4))
        self.assertEqual((t['semaines'][0]['debut'], t['semaines'][4]['debut']), (date(2026, 2, 16), date(2026, 3, 16)))
        lignes = {l['code']: l['valeurs'] for l in t['lignes']}
        self.assertEqual(lignes['VENTES_LOCALES'][3], 1486800)                                  # semaine du 9 mars, réalisée
        # Prévu : la facture du planteur (28 mars), puis l'emprunt et le transit à 30 jours (semaine du 6 avril).
        self.assertEqual((lignes['ACHATS_FDT'][5], lignes['DETTE'][7], lignes['FOURNISSEURS'][7]), (-1260000, -9000000, -25200))
        self.assertEqual([t['soldes'][i] for i in (2, 3, 4, 6)], [10000000, 11486800, 11486800, 10226800])
        # Sous le seuil de sécurité (5 000 000 F) à l'échéance d'emprunt : alerte.
        self.assertEqual((t['soldes'][7], t['semaines'][7]['alerte'], t['semaines'][6]['alerte'], t['alerte']),
                         (1201600, True, False, True))

    def test_alertes_de_gestion(self):
        b = Budget.objects.create(annee=2026, libelle='Budget 2026')
        LigneBudgetDetail.objects.create(budget=b, compte=Compte.objects.get(numero='605'), mois=3, montant=100000,
                                         libelle='Énergie', centre_cout=CentreCout.objects.get(code='PROD-U01'))
        for etape in (gs.soumettre_budget, gs.valider_codir, gs.valider_budget):
            etape(b)
        codes = {a['code'] for a in gs.alertes(date(2026, 3, 31))}
        # Usinage : 126 000 F réalisés pour 100 000 F budgétés ; coût de revient au-dessus du standard.
        self.assertTrue({'BUDGET_USINAGE', 'COUT_FOB'} <= codes)
        self.assertNotIn('BUDGET_MISE_A_FOB', codes)                 # non budgété : pas d'alerte de dépassement


class Plan(TestCase):
    """Business plan pluriannuel et scénarios (§ 9.2.5)."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.plan = BusinessPlan.objects.create(libelle='Plan 2027-2029', devise='USD', taux_change=600, indexation_fdt=60,
                                               marge_cible=30)
        # 10 000 t de fond de tasse à 60 % : 6 000 t produites, dont 80 % de TSR10 à 1 700 $ et 20 % de TSR20 à 1 600 $.
        annee = AnneePlan.objects.create(plan=cls.plan, annee=2027, tonnage_fdt=10000000, rendement=60, prix_fdt=300,
                                         usinage_variable=50, usinage_fixe=300000000, mise_a_fob=20, frais_vente=10,
                                         administratif=240000000, investissements=500000000)
        VolumePlan.objects.create(annee_plan=annee, grade=Article.objects.get(code='TSR10'), part=80, prix_vente=1700)
        VolumePlan.objects.create(annee_plan=annee, grade=Article.objects.get(code='TSR20'), part=20, prix_vente=1600)

    def test_projection_de_base(self):
        a, = gs.projeter(self.plan)
        self.assertEqual((a['production'], a['chiffre_affaires'], a['matiere'], a['usinage']),
                         (6000000, 6048000000, 3000000000, 600000000))
        self.assertEqual((a['cout_fob'], a['cout_fob_kg'], a['cout_complet'], a['cout_complet_kg']),
                         (3720000000, 620, 4020000000, 670))
        self.assertEqual((a['marge'], a['taux_marge'], a['cible_atteinte']), (2028000000, D('33.53'), True))
        self.assertEqual([(v['grade'].code, v['kg']) for v in a['volumes']], [('TSR10', 4800000), ('TSR20', 1200000)])

    def test_une_baisse_du_tonnage_releve_le_cout_de_revient_par_les_charges_fixes(self):
        a, = gs.projeter(self.plan, tonnage=-20)
        self.assertEqual((a['production'], a['usinage'], a['cout_fob_kg']), (4800000, 540000000, D('632.5')))

    def test_le_cours_agit_sur_les_ventes_et_en_partie_sur_le_prix_du_fond_de_tasse(self):
        a, = gs.projeter(self.plan, cours=-10)
        # − 10 % sur les prix de vente, dont 60 % répercutés sur le fond de tasse : 282 F au lieu de 300.
        self.assertEqual((a['chiffre_affaires'], a['matiere'], a['cout_fob_kg'], a['marge']),
                         (5443200000, 2820000000, 590, 1603200000))
        self.assertEqual((a['taux_marge'], a['cible_atteinte']), (D('29.45'), False))

    def test_le_taux_de_change_n_agit_que_sur_les_ventes(self):
        a, = gs.projeter(self.plan, change=5)
        self.assertEqual((a['chiffre_affaires'], a['cout_complet']), (6350400000, 4020000000))

    def test_le_mix_des_grades_doit_faire_cent_pour_cent(self):
        annee = self.plan.annees.get()
        annee.volumes.filter(grade__code='TSR20').update(part=10)
        with self.assertRaises(ErreurMetier):
            gs.projeter(self.plan)


class Ecrans(TestCase):
    """Les pages du module sur le jeu de démonstration : affichage, routines lancées à l'écran, droits d'accès."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.client.force_login(User.objects.get(username='controle'))

    def test_toutes_les_pages_s_affichent(self):
        budget = Budget.objects.get(reference=True)
        for url in ('/gestion/', '/gestion/?mois=3&cumul=', '/gestion/resultat/', '/gestion/couts/', '/gestion/repartition/',
                    '/gestion/reconciliation/', '/gestion/suivi-budget/', '/gestion/suivi-budget/?detail=USINAGE',
                    f'/gestion/budget/{budget.pk}/', '/gestion/tresorerie/', '/gestion/business-plan/',
                    '/gestion/business-plan/?cours=-10&tonnage=5&change=3', '/e/journal-analytique/?attente=1',
                    f'/e/budget-details/?cle=1&budget={budget.pk}&compte={budget.lignes.first().compte_id}&mois=3'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_les_alertes_sont_notifiees_des_l_accueil_aux_responsables(self):
        attendue = 'Charges indirectes'                               # le dernier mois du camion reste à répartir
        self.assertContains(self.client.get('/'), attendue)
        self.client.force_login(User.objects.get(username='dg'))
        self.assertContains(self.client.get('/'), attendue)
        self.client.force_login(User.objects.get(username='production'))
        self.assertNotContains(self.client.get('/'), attendue)

    def test_le_jeu_de_demonstration_est_reconcilie(self):
        r = gs.reconciliation(date(timezone.localdate().year - 1, 1, 1), timezone.localdate())
        self.assertEqual((r['ecart'], r['nb_non_imputees']), (0, 0))

    def test_la_repartition_se_lance_a_l_ecran(self):
        mois = Repartition.objects.filter(statut='CLES').get().mois           # le dernier mois est laissé à répartir
        reponse = self.client.post('/gestion/repartition/', {'mois': f'{mois:%Y-%m}', 'repartir': ''}, follow=True)
        self.assertContains(reponse, 'FCFA répartis')
        self.assertEqual(Repartition.objects.get(mois=mois).statut, 'REPARTIE')

    def test_import_et_export_du_budget_a_l_ecran(self):
        revision = Budget.objects.get(statut='BROUILLON')
        export = self.client.get(f'/gestion/budget/{revision.pk}/export/')
        self.assertEqual(export['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        fichier = io.BytesIO(export.content)
        fichier.name = 'budget.xlsx'
        avant = revision.details.count()
        reponse = self.client.post(f'/gestion/budget/{revision.pk}/', {'fichier': fichier, 'conserver': 'on'})
        self.assertContains(reponse, 'ligne(s) importée(s), 0 rejet(s)')
        self.assertEqual(revision.details.count(), 2 * avant)                  # ajouté à l'existant
        verrouille = Budget.objects.get(reference=True)
        fichier.seek(0)
        self.assertContains(self.client.post(f'/gestion/budget/{verrouille.pk}/', {'fichier': fichier}), 'plus modifiable')

    def test_la_correction_d_affectation_passe_par_l_ecran(self):
        ecriture = EcritureAnalytique.objects.filter(activite='ADMINISTRATIF', centre_cout__isnull=True).first()
        export = CentreCout.objects.get(code='EXPORT')
        self.client.post(f'/e/journal-analytique/{ecriture.pk}/action/corriger/', {'centre_cout': export.pk})
        ecriture.refresh_from_db()
        self.assertEqual((ecriture.centre_cout, ecriture.activite), (export, 'MISE_A_FOB'))

    def test_droits_saisie_validation_consultation(self):
        revision = Budget.objects.get(statut='BROUILLON')
        self.client.post(f'/e/budgets/{revision.pk}/action/soumettre/')
        # Le contrôleur de gestion prépare et soumet ; la validation revient à la direction.
        self.assertEqual(self.client.post(f'/e/budgets/{revision.pk}/action/codir/').status_code, 403)
        self.client.force_login(User.objects.get(username='dg'))
        self.assertEqual(self.client.get('/gestion/').status_code, 200)                       # consultation du reporting
        self.client.post(f'/e/budgets/{revision.pk}/action/codir/')
        self.client.post(f'/e/budgets/{revision.pk}/action/valider/')
        revision.refresh_from_db()
        self.assertEqual((revision.statut, revision.reference), ('VALIDE', True))
        self.assertEqual(self.client.post('/gestion/repartition/', {'mois': '2026-01', 'cles': ''}).status_code, 403)
        # La comptabilité consulte les routines de clôture sans pouvoir les lancer.
        self.client.force_login(User.objects.get(username='compta'))
        self.assertEqual(self.client.get('/gestion/repartition/').status_code, 200)
        self.assertEqual(self.client.post('/gestion/repartition/', {'mois': '2026-01', 'repartir': ''}).status_code, 403)
        self.assertEqual(self.client.post('/gestion/reconciliation/').status_code, 403)
        self.client.force_login(User.objects.get(username='production'))
        self.assertEqual(self.client.get('/gestion/').status_code, 403)
        self.assertEqual(self.client.get('/e/journal-analytique/').status_code, 403)

    def test_le_zoom_d_un_montant_du_compte_de_resultat_retrouve_ses_ecritures(self):
        """Chaque montant réalisé du compte de résultat renvoie au journal analytique filtré, dont le total est le sien."""
        an, mois = timezone.localdate().year - 1, 3                  # un mois d'historique complet
        page = self.client.get(f'/gestion/resultat/?annee={an}&mois={mois}')
        lignes = [l for l in page.context['lignes'] if not l['sous_total']]
        self.assertEqual(len(lignes), 7)
        for l in lignes:
            with self.subTest(rubrique=l['code']):
                journal = self.client.get(l['zoom_mois'])
                self.assertEqual(-journal.context['totaux'][0][1], l['mois'])
        self.assertNotEqual(sum(l['mois'] for l in lignes), 0)
