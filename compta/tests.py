"""Tests du module 8 : facture sur réception, règlements, change, rapprochement bancaire, planning, arrêtés."""
import io
from datetime import date, datetime, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase

from achats import services as acs
from achats.models import CommandeAchat, LigneCommande
from production.models import Colis
from django.core.exceptions import ValidationError

from core.models import (Article, CategorieArticle, Compte, CompteTresorerie, Ecriture, Entrepot, ErreurMetier,
                         FormatReleve, Journal,
                         LigneEcriture, MouvementTresorerie, Parametre, PositionFiscale, RegleComptable, Tiers,
                         comptabiliser, ecrire)
from core.fabrique import colis_en_stock
from core.models import MouvementStock, stock
from . import services as s
from .models import (EcheanceTresorerie, FactureClient, FactureFournisseur, LigneFacture, LigneFactureClient,
                     PlanPeriodique, Provision, Regularisation, Reglement, ReleveBancaire)

J = date(2026, 3, 10)


def solde(numero, tiers=None):
    qs = LigneEcriture.objects.filter(compte__numero=numero)
    if tiers:
        qs = qs.filter(tiers=tiers)
    t = qs.aggregate(d=Sum('debit'), c=Sum('credit'))
    return (t['d'] or 0) - (t['c'] or 0)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.article = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local')
        cls.banque = CompteTresorerie.objects.get(code='BQ-XOF')

    def reception(self, quantite=10, prix=1000, fournisseur=None, taux=1, devise='XOF'):
        c = CommandeAchat.objects.create(fournisseur=fournisseur or self.local, date=J, entrepot=self.magasin,
                                         taux_change=taux, devise=devise)
        LigneCommande.objects.create(commande=c, article=self.article, quantite=quantite, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        r = c.receptions.get()
        acs.valider_reception(r)
        return r.lignes.get()

    def facture(self, lr, prix=None, quantite=None, reference='F1'):
        f = s.creer_facture(lr.reception.commande.fournisseur, reference, J, [lr.pk])
        l = f.lignes.get()
        l.prix_unitaire, l.quantite = prix or l.prix_unitaire, quantite or l.quantite
        l.save()
        return f


class Fournisseurs(Base):
    def test_facture_sur_reception_solde_le_compte_d_attente(self):
        lr = self.reception()
        self.assertEqual(solde('4081', self.local), -10000)           # reçu, non facturé
        f = self.facture(lr, prix=1010)                               # écart de 1 % : dans la tolérance de 2 %
        s.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual(f.statut, 'VALIDEE')
        self.assertEqual((f.total_ht(), f.tva(), f.total_ttc()), (10100, 1818, 11918))   # TVA locale 18 %
        self.assertEqual(solde('4081', self.local), 0)
        self.assertEqual((solde('6588'), solde('4452'), solde('4012', self.local)), (100, 1818, -11918))
        self.assertEqual(s.a_facturer(self.local), ([], []))

    def test_rg_8_1_ecart_hors_tolerance_en_attente_de_controle(self):
        f = self.facture(self.reception(), prix=1200)
        avant = Ecriture.objects.count()
        s.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.count()), ('EN_CONTROLE', avant))    # rien n'est comptabilisé
        s.accepter_ecart(f)
        self.assertEqual((solde('4081', self.local), solde('6588')), (0, 2000))
        # Une quantité facturée supérieure au reçu est toujours bloquée.
        g = self.facture(self.reception(), quantite=12, reference='F2')
        s.valider_facture(g)
        g.refresh_from_db()
        self.assertEqual(g.statut, 'EN_CONTROLE')
        s.rejeter_facture(g)
        g.refresh_from_db()
        self.assertEqual(g.statut, 'BROUILLON')

    def test_facturation_partielle_et_fournisseur_etranger_sans_tva(self):
        lr = self.reception()
        s.valider_facture(self.facture(lr, quantite=6))
        lignes, _ = s.a_facturer(self.local)
        self.assertEqual(lignes[0]['reste'], 4)
        self.assertEqual(solde('4081', self.local), -4000)
        etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Étranger', etranger=True)
        f = FactureFournisseur.objects.create(fournisseur=etranger, reference='X', date=J)
        self.assertEqual(f.taux_tva, 0)                               # RG-8.3 : position fiscale
        self.assertEqual(f.echeance, J + timedelta(days=30))

    def test_reglement_lettrage_et_mouvement_de_tresorerie(self):
        f = self.facture(self.reception())
        s.valider_facture(f)
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=5000)
        s.valider_reglement(r)
        f.refresh_from_db()
        self.assertEqual((f.statut, f.reste()), ('VALIDEE', 6800))
        trop = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=9000)
        with self.assertRaises(ErreurMetier):
            s.valider_reglement(trop)
        r2 = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=6800)
        s.valider_reglement(r2)
        f.refresh_from_db()
        self.assertEqual(f.statut, 'PAYEE')
        self.assertTrue(all(l.lettrage for l in LigneEcriture.objects.filter(compte__numero='4012', tiers=self.local)))
        self.assertEqual(self.banque.solde(), -11800)

    def test_ecart_de_change_sur_dette_en_devise(self):
        etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', devise='USD')
        lr = self.reception(10, 100, etranger, taux=600, devise='USD')        # dette de 1 000 USD à 600
        f = s.creer_facture(etranger, 'FX', J, [lr.pk])
        f.taux_tva = 0
        f.save()
        s.valider_facture(f)
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=1000, taux_change=610)
        s.valider_reglement(r)
        self.assertEqual((r.ecart_change, solde('676'), solde('4012', etranger)), (-10000, 10000, 0))
        self.assertEqual(self.banque.solde(), -610000)


class Parametrage(Base):
    """Comptes et journaux viennent du paramétrage, jamais d'un numéro écrit dans le code."""

    def test_le_plan_comptable_peut_etre_renumerote(self):
        for c in Compte.objects.all():
            c.numero += '00'
            c.save()
        lr = self.reception()
        self.assertEqual(s.biens_recus_non_factures()[1], 10000)
        f = self.facture(lr, prix=1010)
        s.valider_facture(f)
        s.valider_reglement(Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=11918))
        self.assertEqual((solde('408100', self.local), solde('401200', self.local), solde('658800'), solde('445200')),
                         (0, 0, 100, 1818))
        s.valider_regularisation(Regularisation.objects.create(type='CAP', date=J, libelle='Fret export', montant=1000,
                                                               compte=Compte.objects.get(numero='62500')))
        self.assertTrue(LigneEcriture.objects.filter(compte__numero='408200', credit=1000, ecriture__date=J).exists())
        abonnement = PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance', montant_total=1200000,
                                                   compte=Compte.objects.get(numero='62500'), date_debut=date(2026, 1, 1))
        PlanPeriodique.objects.create(type='ETALEMENT', libelle='Révision', montant_total=300000, nb_periodes=3,
                                      compte=Compte.objects.get(numero='681100'), date_debut=date(2026, 1, 1))
        s.generer_plans(date(2026, 1, 15))
        self.assertEqual((solde('408600'), solde('202100')), (-100000, -100000))
        s.solder_abonnement(abonnement, data={'fournisseur': self.local.pk, 'montant': '100000', 'date': '2026-02-01'})
        self.assertEqual((solde('408600'), solde('401200', self.local)), (0, -100000))
        prov = Provision.objects.create(type='RISQUES', date=J, libelle='Litige', montant=500000)
        s.doter_provision(prov)
        s.reprendre_provision(prov, data={'montant': '200000', 'date': '2026-04-01'})
        self.assertEqual((solde('19100'), solde('79100')), (-300000, -200000))

    def test_le_compte_fournisseur_de_la_regle_porte_la_dette_jusqu_au_reglement(self):
        locaux = Compte.objects.create(numero='401900', libelle='Fournisseurs locaux')
        RegleComptable.objects.filter(evenement='FACTURE_FOURNISSEUR').update(
            compte_credit=locaux, journal=Journal.objects.create(code='HA2', libelle='Achats bis'))
        f = self.facture(self.reception())
        s.valider_facture(f)
        self.assertEqual(Ecriture.objects.get(piece=f.numero).journal.code, 'HA2')
        self.assertEqual((solde('401900', self.local), solde('4012', self.local)), (-11800, 0))
        # Le paramétrage change ensuite : le règlement solde quand même le compte qui porte la dette.
        RegleComptable.objects.filter(evenement='FACTURE_FOURNISSEUR').update(compte_credit=Compte.objects.get(numero='4012'))
        s.valider_reglement(Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=11800))
        self.assertEqual((solde('401900', self.local), solde('4012', self.local)), (0, 0))
        self.assertTrue(all(l.lettrage for l in LigneEcriture.objects.filter(compte=locaux, tiers=self.local)))

    def test_la_facture_solde_le_compte_d_attente_reellement_credite_a_la_reception(self):
        lr = self.reception()                                           # reçu : 4081 crédité
        RegleComptable.objects.filter(evenement='RECEPTION_ACHAT').update(
            compte_credit=Compte.objects.create(numero='408900', libelle='Nouveau compte d\'attente'))
        s.valider_facture(self.facture(lr))
        self.assertEqual((solde('4081', self.local), solde('408900')), (0, 0))

    def test_la_facture_reelle_solde_le_compte_ou_l_abonnement_s_est_accumule(self):
        p = PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Loyer', compte=Compte.objects.get(numero='625'),
                                          montant_total=1200000, date_debut=date(2026, 1, 1))
        s.generer_plans(date(2026, 1, 15))                              # 100 000 accumulés sur 4086
        RegleComptable.objects.filter(evenement='ABONNEMENT').update(
            compte_credit=Compte.objects.create(numero='408700', libelle='Autre compte d\'abonnement'))
        s.solder_abonnement(p, data={'fournisseur': self.local.pk, 'montant': '100000', 'date': '2026-02-01'})
        self.assertEqual((solde('4086'), solde('408700')), (0, 0))

    def test_le_compte_de_tiers_de_la_fiche_prime_sur_celui_de_la_regle(self):
        self.local.compte_tiers = Compte.objects.create(numero='401777', libelle='Fournisseur stratégique')
        self.local.save()
        s.valider_facture(self.facture(self.reception()))
        self.assertEqual((solde('401777', self.local), solde('4012', self.local)), (-11800, 0))

    def test_ecart_favorable_porte_en_produit(self):
        s.valider_facture(self.facture(self.reception(), prix=990))    # 1 % moins cher que commandé
        self.assertEqual((solde('6588'), solde('7588'), solde('4081', self.local)), (0, -100, 0))

    def test_la_position_fiscale_fixe_le_taux_et_le_compte_de_tva(self):
        artisan = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Artisan non assujetti',
                                       position_fiscale=PositionFiscale.objects.get(code='LOCAL-EXO'))
        f = s.creer_facture(artisan, 'A1', J, [self.reception(fournisseur=artisan).pk])
        self.assertEqual(f.taux_tva, 0)
        PositionFiscale.objects.filter(code='LOCAL').update(
            taux_tva_achats=9, compte_tva_deductible=Compte.objects.create(numero='445400', libelle='TVA sur services'))
        g = self.facture(self.reception())
        s.valider_facture(g)
        self.assertEqual((g.tva(), solde('445400'), solde('4452')), (900, 900, 0))

    def test_un_fournisseur_de_position_etrangere_ouvre_un_dossier_d_import(self):
        from achats.models import DossierImport
        importateur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Import SA', devise='USD',
                                           position_fiscale=PositionFiscale.objects.get(code='ETRANGER'))
        c = CommandeAchat.objects.create(fournisseur=importateur, date=J, entrepot=self.magasin, devise='USD', taux_change=600)
        LigneCommande.objects.create(commande=c, article=self.article, quantite=1, prix_unitaire=10)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        self.assertTrue(DossierImport.objects.filter(commande=c).exists())

    def test_une_regle_ne_garde_pas_un_compte_determine_ailleurs(self):
        r = RegleComptable.objects.get(evenement='REGLEMENT_VIREMENT')
        r.compte_credit = Compte.objects.get(numero='521')              # c'est le compte de trésorerie qui fait foi
        r.save()
        r.refresh_from_db()
        self.assertIsNone(r.compte_credit)
        r = RegleComptable.objects.get(evenement='FACTURE_FOURNISSEUR')
        r.compte_credit = None                                          # alors que ce compte-ci est obligatoire
        with self.assertRaises(ValidationError):
            r.full_clean()

    def test_la_reprise_porte_sur_le_compte_reellement_provisionne(self):
        dormant = Compte.objects.create(numero='391900', libelle='Dépréciation des stocks dormants')
        RegleComptable.objects.filter(evenement='PROVISION_STOCKS').update(compte_credit=dormant)
        prov = Provision.objects.create(type='STOCKS', date=J, libelle='Stock dormant', montant=300000)
        s.doter_provision(prov)
        self.assertEqual((solde('391900'), solde('391')), (-300000, 0))
        RegleComptable.objects.filter(evenement='PROVISION_STOCKS').update(compte_credit=Compte.objects.get(numero='391'))
        s.reprendre_provision(prov, data={'date': '2026-04-01'})
        self.assertEqual((solde('391900'), solde('391')), (0, 0))


class Tresorerie(Base):
    def test_fond_de_tasse_passe_par_le_compte_d_attente(self):
        from planteurs import services as ps
        from planteurs.models import LotFDT, PrixApromac, TicketPesee
        from core.models import Parcelle, Usine
        p = Tiers.objects.create(type='PLANTEUR', nom='P', rib='X')
        PrixApromac.objects.create(mois=date(2026, 3, 1), prix_usine=350, prix_bord_champ=335)
        lot = LotFDT.objects.create(numero='L', date=J, usine=Usine.objects.first())
        t = TicketPesee.objects.create(numero='T', date=J, tiers=p, lot=lot, poids_net=1000, statut='CONTROLE')
        ps.valider_ticket(t)
        ps.generer_receptions_factures(date(2026, 3, 1), date(2026, 3, 31), date(2026, 3, 31))
        self.assertEqual((solde('321'), solde('4081', p), solde('4011', p)), (350000, 0, -350000))
        o = ps.generer_ordre_paiement(date(2026, 3, 1), date(2026, 3, 31), 'VIREMENT', date(2026, 3, 31))
        ps.valider_ordre(o)
        ps.executer_ordre(o)
        m = MouvementTresorerie.objects.get()
        self.assertEqual((m.compte_tresorerie.code, m.montant, m.reference), ('BQ-XOF', -350000, o.numero))

    def test_rg_8_5_rapprochement_bancaire(self):
        def mvt(ref, montant, jour=10):
            return MouvementTresorerie.objects.create(compte_tresorerie=self.banque, date=date(2026, 3, jour), libelle=ref,
                                                      reference=ref, montant=montant, contre_valeur=montant)
        a, b, c, d = mvt('RGL-1', -5000), mvt('RGL-2', -7000), mvt('RGL-3', -7000), mvt('RGL-4', -900, 1)
        releve = s.importer_releve(self.banque, io.StringIO(
            'Date;Libellé;Référence;Montant\n'
            '11/03/2026;VIR RGL-1 FOURNISSEUR;RGL-1;-5 000\n'       # montant, date et référence concordent
            '11/03/2026;VIR DIVERS;;-7000\n'                        # deux mouvements possibles : en suspens
            '12/03/2026;FRAIS BANCAIRES;;-1500\n'                   # aucun mouvement : en suspens
            '25/03/2026;VIR;;-900\n'), 'releve.csv')                # date hors tolérance : en suspens
        lignes = list(releve.lignes.order_by('id'))
        self.assertEqual([l.mouvement for l in lignes], [a, None, None, None])
        self.assertEqual((releve.en_suspens(), self.banque.non_rapproche()), (3, 3))
        self.assertEqual(set(s.candidats(lignes[1])), {b, c})
        s.rapprocher_manuellement(lignes[1], b.pk)
        with self.assertRaises(ErreurMetier):
            s.rapprocher_manuellement(lignes[2], b.pk)               # déjà rapproché
        self.assertEqual(releve.en_suspens(), 2)

    def test_planning_de_tresorerie_et_alerte(self):
        self.banque.solde_initial = 6000000
        self.banque.save()
        f = self.facture(self.reception(1000, 1000))                 # 1 180 000 TTC à 30 jours
        s.valider_facture(f)
        EcheanceTresorerie.objects.create(rubrique='EMPRUNTS', nature='Emprunt usine', date=J + timedelta(days=40), montant=2000000)
        p = s.planning('mois', aujourdhui=J)
        charges = p['rubriques'][0]
        self.assertEqual(charges['natures'], [('Achats et frais généraux', [0, 1180000, 0, 0, 0, 0])])
        self.assertEqual(p['rubriques'][3]['totaux'][1], 2000000)
        self.assertEqual([x for x, _ in p['soldes']][:2], [6000000, 2820000])
        self.assertEqual([bas for _, bas in p['soldes']][:2], [False, True])      # sous le seuil de 5 000 000
        self.assertTrue(p['alerte'])
        self.assertEqual(len(s.planning('semaine', aujourdhui=J)['libelles']), 8)


class FormatsDeReleve(Base):
    """Chaque banque a son format de fichier : il se paramètre et se rattache au compte de trésorerie."""

    def mouvement(self, reference, montant, jour=10):
        return MouvementTresorerie.objects.create(compte_tresorerie=self.banque, date=date(2026, 3, jour), libelle=reference,
                                                  reference=reference, montant=montant, contre_valeur=montant)

    def format(self, **parametres):
        self.banque.format_releve = FormatReleve.objects.create(**parametres)
        self.banque.save()

    def test_format_a_colonnes_debit_et_credit_avec_en_tete_et_pied(self):
        self.format(nom='Banque A', separateur=',', lignes_entete=3, lignes_pied=1, colonne_reference=1, colonne_date=2,
                    format_date='%d-%m-%Y', colonne_libelle=3, mode_montant='DEBIT_CREDIT', colonne_debit=4,
                    colonne_credit=5, separateur_decimal='.')
        paye, encaisse = self.mouvement('RGL-1', -5000), self.mouvement('ENC-9', D('12500.50'))
        releve = s.importer_releve(self.banque, io.StringIO(
            'BANQUE A - RELEVE DE COMPTE\n'
            'Compte 0123456789,,,,\n'
            'Reference,Date,Libelle,Debit,Credit\n'
            'RGL-1,11-03-2026,VIREMENT EMIS,"5,000.00",\n'
            'ENC-9,12-03-2026,VIREMENT RECU,,"12,500.50"\n'
            ',13-03-2026,FRAIS DE TENUE DE COMPTE,"1,500.00",\n'
            'TOTAL,31-03-2026,,"6,500.00","12,500.50"\n'), 'releve.csv')   # pied daté : seul le format l'écarte
        lignes = list(releve.lignes.order_by('id'))
        self.assertEqual([(l.date, l.reference, l.libelle, l.montant) for l in lignes],
                         [(date(2026, 3, 11), 'RGL-1', 'VIREMENT EMIS', -5000),
                          (date(2026, 3, 12), 'ENC-9', 'VIREMENT RECU', D('12500.50')),
                          (date(2026, 3, 13), '', 'FRAIS DE TENUE DE COMPTE', -1500)])
        self.assertEqual([l.mouvement for l in lignes], [paye, encaisse, None])

    def test_format_a_montant_unique_ou_un_debit_est_positif(self):
        self.format(nom='Banque B', separateur='TAB', lignes_entete=0, colonne_date=1, format_date='%Y%m%d',
                    colonne_libelle=2, mode_montant='UNIQUE', colonne_montant=3, debit_positif=True, separateur_decimal=',')
        releve = s.importer_releve(self.banque, io.StringIO(
            '20260311\tPAIEMENT FOURNISSEUR\t5.000,00\n'
            '20260312\tREMISE DE CHEQUES\t-2 500\n'), 'releve.txt')
        self.assertEqual([(l.date, l.montant) for l in releve.lignes.order_by('id')],
                         [(date(2026, 3, 11), -5000), (date(2026, 3, 12), 2500)])

    def test_l_encodage_du_fichier_suit_le_format(self):
        windows = 'Date;Libellé;Référence;Montant\n11/03/2026;PRÉLÈVEMENT;;-10\n'.encode('latin-1')
        releve = s.importer_releve(self.banque, io.BytesIO(windows), 'releve.csv')    # format standard : détection
        self.assertEqual(releve.lignes.get().libelle, 'PRÉLÈVEMENT')
        self.format(nom='Banque en UTF-8', encodage='utf-8', colonne_montant=4)
        with self.assertRaises(ErreurMetier):
            s.importer_releve(self.banque, io.BytesIO(windows), 'releve.csv')

    def test_un_format_incomplet_est_refuse(self):
        with self.assertRaises(ValidationError):                         # montant signé sans colonne de montant
            FormatReleve(nom='Incomplet', mode_montant='UNIQUE').full_clean()
        with self.assertRaises(ValidationError):                         # débit sans crédit
            FormatReleve(nom='Incomplet', mode_montant='DEBIT_CREDIT', colonne_debit=4).full_clean()
        FormatReleve(nom='Complet', mode_montant='DEBIT_CREDIT', colonne_debit=4, colonne_credit=5).full_clean()

    def test_releve_au_format_excel(self):
        from openpyxl import Workbook
        classeur = Workbook()
        feuille = classeur.active
        for rangee in (['Date', 'Libellé', 'Référence', 'Montant'], [date(2026, 3, 11), 'VIR RGL-1', 'RGL-1', -5000],
                       [datetime(2026, 3, 12, 9, 30), 'FRAIS', None, -1500.5]):
            feuille.append(rangee)
        fichier = io.BytesIO()
        classeur.save(fichier)
        fichier.seek(0)
        paye = self.mouvement('RGL-1', -5000)
        releve = s.importer_releve(self.banque, fichier, 'releve.xlsx')          # format standard du compte
        lignes = list(releve.lignes.order_by('id'))
        self.assertEqual([(l.date, l.reference, l.montant) for l in lignes],
                         [(date(2026, 3, 11), 'RGL-1', -5000), (date(2026, 3, 12), '', D('-1500.50'))])
        self.assertEqual(lignes[0].mouvement, paye)

    def test_les_lignes_sans_date_ou_sans_montant_sont_ignorees_et_comptees(self):
        releve = s.importer_releve(self.banque, io.StringIO(
            'Date;Libellé;Référence;Montant\n'
            ';SOLDE INITIAL;;1 250 000\n'
            '11/03/2026;VIREMENT EMIS;RGL-1;-5 000\n'
            '12/03/2026;AVIS SANS MONTANT;;\n'), 'releve.csv')
        self.assertEqual((releve.lignes.count(), releve.lignes_ignorees), (1, 2))

    def test_rien_n_est_importe_sans_format_ou_si_une_ligne_est_illisible(self):
        caisse = CompteTresorerie.objects.get(code='CAISSE')                     # aucun format de relevé
        with self.assertRaises(ErreurMetier):
            s.importer_releve(caisse, io.StringIO('Date;Libellé;Référence;Montant\n11/03/2026;X;;-1\n'), 'releve.csv')
        with self.assertRaisesRegex(ErreurMetier, 'Ligne 3'):
            s.importer_releve(self.banque, io.StringIO(
                'Date;Libellé;Référence;Montant\n11/03/2026;BON;;-1\n2026-03-12;DATE AU MAUVAIS FORMAT;;-2\n'), 'releve.csv')
        self.assertEqual(ReleveBancaire.objects.count(), 0)


class Arretes(Base):
    def test_cca_de_l_exemple_assurance_et_extourne(self):
        """§ 8.7.2 : prime de 1 200 000 du 1er octobre au 30 septembre ; 9/12 = 900 000 constatés d'avance au 31/12."""
        assurance = Compte.objects.get(numero='625')
        ecrire('ACH', date(2025, 10, 5), 'Assurance usine', [('625', None, 1200000, 0), ('4012', self.local, 0, 1200000)])
        reg = Regularisation(type='CCA', date=date(2025, 12, 31), libelle='Assurance usine', compte=assurance,
                             montant_total=1200000, periode_debut=date(2025, 10, 1), periode_fin=date(2026, 9, 30))
        reg.full_clean()
        reg.save()
        self.assertEqual(reg.montant, 900000)
        s.valider_regularisation(reg)
        charge = lambda fin: LigneEcriture.objects.filter(compte=assurance, ecriture__date__lte=fin) \
            .aggregate(t=Sum('debit') - Sum('credit'))['t']                                         # noqa: E731
        self.assertEqual(charge(date(2025, 12, 31)), 300000)         # l'exercice ne supporte que 3 mois
        self.assertEqual(charge(date(2026, 1, 1)), 1200000)          # RG-8.6 : extourne à l'ouverture
        self.assertEqual(solde('476'), 0)

    def test_abonnement_mensuel_puis_facture_reelle(self):
        p = PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance', compte=Compte.objects.get(numero='625'),
                                          montant_total=1200000, nb_periodes=12, date_debut=date(2026, 1, 1))
        for mois in (1, 2, 3):
            self.assertEqual(s.generer_plans(date(2026, mois, 15)), 1)
        self.assertEqual(s.generer_plans(date(2026, 3, 20)), 0)      # une seule fois par mois
        self.assertEqual((p.cumul(), solde('625'), solde('4086')), (300000, 300000, -300000))
        s.solder_abonnement(p, data={'fournisseur': self.local.pk, 'montant': '320000', 'date': '2026-04-02'})
        self.assertEqual((solde('4086'), solde('625'), solde('4012', self.local)), (0, 320000, -320000))

    def test_charge_a_repartir_et_provision(self):
        p = PlanPeriodique.objects.create(type='ETALEMENT', libelle='Grande révision séchoirs', nb_periodes=3,
                                          compte=Compte.objects.get(numero='6811'), montant_total=1000000, date_debut=date(2026, 1, 1))
        for mois in (1, 2, 3, 4):
            s.generer_plans(date(2026, mois, 1))
        p.refresh_from_db()
        self.assertEqual((p.cumul(), p.solde, solde('2021')), (1000000, True, -1000000))   # le dernier mois absorbe l'arrondi
        prov = Provision.objects.create(type='CREANCES', date=J, libelle='Client douteux', montant=500000)
        s.doter_provision(prov)
        s.reprendre_provision(prov, data={'montant': '200000', 'date': '2026-04-01'})
        self.assertEqual((prov.solde(), solde('491'), solde('791')), (300000, -300000, -200000))
        s.reprendre_provision(prov, data={'date': '2026-05-01'})
        self.assertEqual(prov.statut, 'REPRISE')

    def test_verrou_de_periode_et_balance(self):
        ecrire('OD', J, 'Test', [('625', None, 1000, 0), ('521', None, 0, 1000)])
        with self.assertRaises(ErreurMetier):
            ecrire('OD', J, 'Déséquilibrée', [('625', None, 1000, 0), ('521', None, 0, 900)])
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'libelle': 'Verrou', 'valeur': '2026-03-31'})
        with self.assertRaises(ErreurMetier):
            ecrire('OD', J, 'Hors période', [('625', None, 1000, 0), ('521', None, 0, 1000)])
        lignes, debit, credit = s.balance(date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual((debit, credit), (1000, 1000))
        self.assertEqual({l['compte__numero']: l['solde'] for l in lignes}, {'521': -1000, '625': 1000})


class Export(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def encaissement_export(self, taux):
        from ventes.models import FactureVente, SousContrat
        sc = SousContrat.objects.get()
        f = FactureVente.objects.create(sous_contrat=sc, client=sc.client(), date=J, poids=20160, devise='EUR',
                                        montant_devise=1000, taux_change=D('650'), montant_fcfa=650000, echeance=J)
        comptabiliser('FACTURE_VENTE', J, 'Facture', 650000, f.client, f.numero)
        r = Reglement.objects.create(facture_vente=f, date=J, compte_tresorerie=CompteTresorerie.objects.get(code='BQ-XOF'), montant=1000, taux_change=taux)
        s.valider_reglement(r)
        return f, r

    def test_encaissement_export_et_gain_de_change(self):
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        avant = banque.solde()
        f, r = self.encaissement_export(D('660'))
        self.assertEqual((r.ecart_change, solde('776'), solde('4111', f.client)), (10000, -10000, 0))
        self.assertEqual(banque.solde() - avant, 660000)
        self.assertTrue(f.soldee())
        self.assertTrue(all(l.lettrage for l in LigneEcriture.objects.filter(compte__numero='4111', tiers=f.client)))


    def test_la_facture_export_utilise_le_compte_de_tiers_du_client(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        client = sc.client()
        client.compte_tiers = Compte.objects.create(numero='411777', libelle='Client stratégique')
        client.save()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': str(J)})
        # 16 colis de 1 260 kg à 1 720 EUR la tonne, au taux de 655,957.
        self.assertEqual((solde('411777', client), solde('4111', client)), (22745440, 0))


class VentesLocales(TestCase):
    """Facture client locale : TVA collectée selon la position fiscale, sortie de stock, encaissement."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.tsr20, cls.offspecs, cls.tache, cls.brut = colis_en_stock(
            {'pri': D('45')}, {'p0': D('22')}, {'motif': 'POINTS_BLANCS'}, None)
        cls.acheteur = Tiers.objects.create(type='CLIENT', nom='Semelles du Sud')
        cls.banque = CompteTresorerie.objects.get(code='BQ-XOF')

    def facture(self, *colis, prix=D('500'), client=None):
        f = FactureClient.objects.create(client=client or self.acheteur, date=J)
        if colis:
            s.ajouter_colis(f, [c.pk for c in colis], prix)
        return f

    def test_la_facture_constate_creance_produit_et_tva_collectee(self):
        f = self.facture(self.tsr20)                                  # 1 260 kg à 500 FCFA le kg
        s.valider_facture_client(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, f.total_ht(), f.tva(), f.total_ttc()), ('VALIDEE', 630000, 113400, 743400))
        self.assertEqual((solde('4111', self.acheteur), solde('7021'), solde('4431')), (743400, -630000, -113400))

    def test_la_vente_sort_le_colis_du_stock_a_son_cout(self):
        f = self.facture(self.offspecs)
        s.valider_facture_client(f)
        self.offspecs.refresh_from_db()
        self.assertTrue(self.offspecs.expedie)
        self.assertEqual(stock(colis=self.offspecs), (0, 0))
        self.assertEqual((solde('736'), solde('361')), (735000, -735000))      # coût des ventes : 2 100 kg × 350
        self.assertEqual(self.offspecs.lots_origine().count(), 1)              # la traçabilité au lot reste entière

    def test_un_long_nom_de_client_tient_dans_le_libelle_de_la_sortie_de_stock(self):
        """« Vente locale — <client> » est ramené aux 150 caractères du libellé du mouvement, coupé sur un mot entier."""
        nom = ('Société coopérative agricole des producteurs de caoutchouc naturel de la région du Haut-Sassandra et du '
               'Gôh et des départements limitrophes de Bouaflé')
        self.assertEqual(len(nom), 150)                                  # la longueur maximale d'un nom de tiers
        f = self.facture(self.tsr20, client=Tiers.objects.create(type='CLIENT', nom=nom))
        s.valider_facture_client(f)
        libelle = MouvementStock.objects.get(reference=f.numero).libelle
        self.assertLessEqual(len(libelle), 150)
        # « limitrophes » ne tient plus : le libellé s'arrête au mot entier qui le précède.
        self.assertEqual(libelle, 'Vente locale — Société coopérative agricole des producteurs de caoutchouc naturel de '
                                  'la région du Haut-Sassandra et du Gôh et des départements')

    def test_seuls_les_colis_vendables_sont_proposes(self):
        self.assertEqual((self.tsr20.article.code, self.offspecs.article.code), ('TSR20', 'OFFSPECS'))
        f = self.facture()
        # Ni le colis à points blancs (client qui ne les accepte pas), ni le colis sans spécification laboratoire.
        self.assertEqual(set(s.colis_vendables(f)), {self.tsr20, self.offspecs})
        with self.assertRaises(ErreurMetier):
            s.ajouter_colis(f, [self.tache.pk], D('300'))
        preneur = Tiers.objects.create(type='CLIENT', nom='Recycleur', accepte_defaut_texture=True)
        g = self.facture(client=preneur)
        self.assertEqual(set(s.colis_vendables(g)), {self.tsr20, self.offspecs, self.tache})
        s.ajouter_colis(g, [self.tsr20.pk], D('500'))                 # réservé par le brouillon du recycleur
        self.assertEqual(set(s.colis_vendables(f)), {self.offspecs})
        self.assertEqual([c.pk for c in s.colis_vendables(g, article=self.tache.article)], [self.tache.pk])

    def test_client_exonere_et_ligne_libre_sur_son_compte_de_produit(self):
        exonere = Tiers.objects.create(type='CLIENT', nom='ONG', position_fiscale=PositionFiscale.objects.get(code='LOCAL-EXO'))
        f = self.facture(client=exonere)
        transport = Compte.objects.create(numero='7071', libelle='Ports et frais refacturés')
        LigneFactureClient.objects.create(facture=f, libelle='Transport refacturé', compte=transport, quantite=2, prix_unitaire=25000)
        s.valider_facture_client(f)
        self.assertEqual((f.tva(), solde('4111', exonere), solde('7071'), solde('4431')), (0, 50000, -50000, 0))
        with self.assertRaises(ValidationError):                      # une ligne libre doit désigner son compte de produit
            LigneFactureClient(facture=self.facture(), libelle='Divers', quantite=1, prix_unitaire=1000).full_clean()

    def test_l_encaissement_solde_et_lettre_la_facture(self):
        f = self.facture(self.tsr20)
        s.valider_facture_client(f)
        s.valider_reglement(Reglement.objects.create(facture_client=f, date=J, compte_tresorerie=self.banque, montant=743400))
        f.refresh_from_db()
        self.assertEqual((f.statut, f.reste(), solde('4111', self.acheteur), self.banque.solde()), ('SOLDEE', 0, 0, 743400))
        self.assertTrue(all(l.lettrage for l in LigneEcriture.objects.filter(compte__numero='4111', tiers=self.acheteur)))

    def test_la_facture_alimente_le_planning_et_la_balance_agee(self):
        f = self.facture(self.tsr20)
        s.valider_facture_client(f)                                   # échéance à 30 jours : avril
        produits = s.planning('mois', aujourdhui=J)['rubriques'][1]
        self.assertEqual(produits['natures'], [('Ventes locales', [0, 743400, 0, 0, 0, 0])])
        self.assertEqual(s.balance_agee_clients(aujourdhui=J),
                         [{'client': self.acheteur, 'tranches': [743400, 0, 0, 0, 0], 'total': 743400}])

    def test_rien_n_est_comptabilise_si_la_facture_est_vide_ou_un_colis_indisponible(self):
        with self.assertRaises(ErreurMetier):
            s.valider_facture_client(self.facture())
        f = self.facture(self.tsr20)
        Colis.objects.filter(pk=self.tsr20.pk).update(expedie=True)   # parti entre-temps par une autre voie
        ecritures = Ecriture.objects.count()
        with self.assertRaises(ErreurMetier):
            s.valider_facture_client(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.count()), ('BROUILLON', ecritures))

    def test_un_colis_se_vend_entier_et_a_un_prix(self):
        f = self.facture()
        for prix in ('0', '', 'abc'):
            with self.assertRaises(ErreurMetier):
                s.ajouter_colis(f, [self.tsr20.pk], prix)
        s.ajouter_colis(f, [self.tsr20.pk], '500')
        ligne = f.lignes.get()
        ligne.quantite = 100                                             # tentative de vendre une partie du colis
        ligne.full_clean()
        self.assertEqual(ligne.quantite, 1260)

    def test_l_encaissement_solde_le_compte_qui_porte_la_creance(self):
        self.acheteur.compte_tiers = Compte.objects.create(numero='411700', libelle='Client suivi à part')
        self.acheteur.save()
        f = self.facture(self.tsr20)
        s.valider_facture_client(f)
        self.assertEqual(solde('411700', self.acheteur), 743400)
        self.acheteur.compte_tiers = None                                # la fiche change après la facture
        self.acheteur.save()
        s.valider_reglement(Reglement.objects.create(facture_client=f, date=J, compte_tresorerie=self.banque, montant=743400))
        self.assertEqual((solde('411700', self.acheteur), solde('4111', self.acheteur)), (0, 0))

    def test_un_colis_reserve_par_une_facture_ne_change_plus_de_qualite(self):
        """Sinon la facture vendrait un grade ou un état qui n'est plus celui du colis livré."""
        from production import services as prs
        self.facture(self.tsr20)
        with self.assertRaises(ErreurMetier):
            prs.declasser_colis(self.tsr20, data={'motif': 'HUMIDE'})
        self.tsr20.refresh_from_db()
        self.assertEqual((self.tsr20.motif_declassement, self.tsr20.quarantaine), ('', False))

    def test_ecrans_de_la_vente_locale(self):
        self.client.force_login(User.objects.create_superuser('chef', password='x'))
        f = self.facture()
        self.assertContains(self.client.get(f'/e/factures-clients/{f.pk}/'), self.tsr20.numero_serie)   # colis proposé
        from django.contrib.auth.models import Group
        atelier = User.objects.create_user('atelier', password='x')
        atelier.groups.add(Group.objects.get(name='Production'))
        self.client.force_login(atelier)                                 # la production ne vend pas
        ajout = {'colis': [self.tsr20.pk], 'prix': '500'}
        self.assertEqual(self.client.post(f'/compta/facture-client/{f.pk}/colis/', ajout).status_code, 403)
        self.client.force_login(User.objects.get(username='chef'))
        self.client.post(f'/compta/facture-client/{f.pk}/colis/', ajout)
        self.assertEqual(f.total_ht(), 630000)
        s.valider_facture_client(f)
        for page in ('imprimer', 'livraison'):
            self.assertContains(self.client.get(f'/compta/facture-client/{f.pk}/{page}/'), self.tsr20.numero_serie)


class Ecrans(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.client.force_login(User.objects.get(username='compta'))

    def test_la_position_fiscale_se_choisit_sur_la_fiche_du_fournisseur(self):
        self.client.post('/e/fournisseurs/nouveau/', {
            'type': 'FRAIS_GENERAUX', 'nom': 'Machines du Monde', 'mode_reglement': 'VIREMENT', 'devise': 'USD',
            'actif': 'on', 'position_fiscale': PositionFiscale.objects.get(code='ETRANGER').pk})
        self.assertTrue(Tiers.objects.get(nom='Machines du Monde').etranger)

    def test_une_regle_se_modifie_a_l_ecran_sauf_son_evenement_et_ses_comptes_determines_ailleurs(self):
        regle = RegleComptable.objects.get(evenement='FACTURE_FOURNISSEUR')
        divers = Compte.objects.create(numero='401500', libelle='Fournisseurs divers')
        self.client.post(f'/e/regles-comptables/{regle.pk}/modifier/', {
            'evenement': 'AVANCE', 'journal': regle.journal_id, 'compte_credit': divers.pk,
            'compte_debit': Compte.objects.get(numero='4081').pk})
        regle.refresh_from_db()
        self.assertEqual((regle.evenement, regle.compte_debit, regle.compte_credit), ('FACTURE_FOURNISSEUR', None, divers))

    def test_l_import_d_un_releve_suit_le_format_du_compte(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.assertContains(self.client.get('/compta/releve/'), 'Standard — montant signé')

        def fichier():
            return SimpleUploadedFile('releve.csv', 'Date;Libellé;Référence;Montant\n11/03/2026;FRAIS;;-1500\n'.encode())
        self.client.post('/compta/releve/', {'compte': CompteTresorerie.objects.get(code='CAISSE').pk, 'fichier': fichier()})
        self.assertEqual(ReleveBancaire.objects.count(), 0)          # la caisse n'a pas de format de relevé
        reponse = self.client.post('/compta/releve/', {'compte': CompteTresorerie.objects.get(code='BQ-XOF').pk,
                                                       'fichier': fichier()})
        self.assertRedirects(reponse, f'/e/releves/{ReleveBancaire.objects.get().pk}/')

    def test_pages_du_module(self):
        fournisseur = Tiers.objects.get(nom='CFAO Équipement')
        for url in (f'/compta/a-facturer/?fournisseur={fournisseur.pk}', '/compta/releve/', '/compta/planning/',
                    '/compta/planning/?vue=semaine', '/compta/arrete/', '/compta/balance/', '/compta/balance-agee/',
                    f'/compta/grand-livre/{Compte.objects.get(numero="4081").pk}/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(s.a_facturer(fournisseur), ([], []))        # la première livraison est déjà facturée
        from achats.models import Reception
        acs.valider_reception(Reception.objects.get(commande__fournisseur=fournisseur, type='ENTREPOT', statut='A_RECEVOIR'))
        lignes, _ = s.a_facturer(fournisseur)
        self.assertEqual(len(lignes), 1)                              # le reliquat reçu devient facturable
        r = self.client.post('/compta/a-facturer/', {'fournisseur': fournisseur.pk, 'reference': 'FA-778', 'date': '2026-11-20',
                                                     'ligne': [l['lr'].pk for l in lignes]})
        f = FactureFournisseur.objects.get(reference='FA-778')
        self.assertRedirects(r, f'/e/factures-fournisseurs/{f.pk}/')
        self.client.force_login(User.objects.get(username='achats'))
        self.assertEqual(self.client.get('/compta/planning/').status_code, 403)
