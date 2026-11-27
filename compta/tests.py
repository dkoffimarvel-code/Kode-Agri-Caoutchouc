"""Tests du module 8 : facture sur réception, règlements, change, rapprochement bancaire, planning, arrêtés."""
import io
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase

from achats import services as acs
from achats.models import CommandeAchat, LigneCommande
from core.models import (Article, CategorieArticle, Compte, CompteTresorerie, Ecriture, Entrepot, ErreurMetier,
                         LigneEcriture, MouvementTresorerie, Parametre, Tiers, comptabiliser, ecrire)
from . import services as s
from .models import (EcheanceTresorerie, FactureFournisseur, LigneFacture, PlanPeriodique, Provision, Regularisation,
                     Reglement)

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
        self.assertEqual((solde('6058'), solde('4452'), solde('4012', self.local)), (100, 1818, -11918))
        self.assertEqual(s.a_facturer(self.local), ([], []))

    def test_rg_8_1_ecart_hors_tolerance_en_attente_de_controle(self):
        f = self.facture(self.reception(), prix=1200)
        avant = Ecriture.objects.count()
        s.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.count()), ('EN_CONTROLE', avant))    # rien n'est comptabilisé
        s.accepter_ecart(f)
        self.assertEqual((solde('4081', self.local), solde('6058')), (0, 2000))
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


class Ecrans(TestCase):
    def test_pages_du_module(self):
        call_command('initialiser', demo=True, verbosity=0)
        self.client.force_login(User.objects.get(username='compta'))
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
