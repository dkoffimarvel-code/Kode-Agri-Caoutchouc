"""Factures d'avoir sur les ventes locales et export.

Corrige la limite « aucun avoir n'est géré, ni pour les factures locales ni pour les factures export ». Un avoir se fait
sur une facture validée, par quantité reprise sur ses lignes — c'est ainsi que la plateforme FNE de la DGI les certifie :
- retour de marchandise : le colis revient en stock, entier, et le coût des ventes est annulé ;
- réclamation sur le poids ou la qualité : quantité reprise sans mouvement de stock ;
- annulation de la facture : tout est repris ; une nouvelle facture se prépare d'un clic (erreur de prix…).
L'avoir crédite le client, annule le produit et la TVA collectée (et leur analytique), s'impute sur la facture d'origine ;
ce qui dépasse son reste à encaisser est remboursé (règlement) ou imputé sur une autre facture du client.
"""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase, override_settings

from compta import services as s
from compta.models import Avoir, FactureClient, LigneFactureClient, Reglement
from core.ecrans import COMPTA, LOG
from core.fabrique import colis_en_stock
from core.fne_simulateur import SimulateurFNE
from core.models import (Compte, CompteTresorerie, ConfigurationFNE, EcritureAnalytique, ErreurMetier, LigneEcriture, Societe,
                         Tiers, compte_regle, stock)

J = date(2026, 3, 2)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def solde(compte, tiers=None):
    lignes = LigneEcriture.objects.filter(compte=compte)
    if tiers is not None:
        lignes = lignes.filter(tiers=tiers)
    t = lignes.aggregate(d=Sum('debit'), c=Sum('credit'))
    return (t['d'] or 0) - (t['c'] or 0)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        c = ConfigurationFNE.courante()
        c.mode = 'DESACTIVEE'
        c.save()
        cls.client_sip = Tiers.objects.create(type='CLIENT', nom='Société Ivoirienne de Pneumatiques', ncc='0123456B',
                                              courriel='achats@sip.ci', telephone='0708091011')
        cls.produit = Compte.objects.filter(numero__startswith='70').first()
        cls.banque = CompteTresorerie.objects.get(code='BQ-XOF')

    def facture(self, quantite=1000, prix=1200, client=None, d=J):
        """Facture validée : 1 000 kg × 1 200 = 1 200 000 HT ; TVA 18 % = 216 000 ; TTC 1 416 000."""
        f = FactureClient.objects.create(client=client or self.client_sip, date=d, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='Caoutchouc TSR20 — balles de 35 kg', quantite=quantite,
                                          prix_unitaire=prix, compte=self.produit)
        s.valider_facture_client(f)
        return f

    def encaisser(self, f, montant):
        r = Reglement.objects.create(facture_client=f, date=J, compte_tresorerie=self.banque, montant=montant)
        s.valider_reglement(r)
        f.refresh_from_db()
        return r

    def avoir(self, f, nature='REFACTION', quantites=None, d=J, motif='Réclamation du client'):
        a = s.nouvel_avoir(f, nature, motif, d)
        if quantites is not None:
            for ligne, q in zip(a.lignes.order_by('id'), quantites):
                ligne.quantite = q
                ligne.save()
        return a


class AvoirLocal(Base):
    def test_l_avoir_reprend_les_lignes_de_la_facture(self):
        f = self.facture()
        a = self.avoir(f)
        self.assertEqual(a.statut, 'BROUILLON')
        self.assertEqual((a.client, a.facture_client, a.devise, a.taux_tva), (f.client, f, 'XOF', D('18')))
        ligne = a.lignes.get()
        self.assertEqual((ligne.libelle, ligne.quantite, ligne.prix_unitaire), ('Caoutchouc TSR20 — balles de 35 kg', 1000, 1200))

    def test_reclamation_partielle_credite_le_client_et_annule_produit_et_tva(self):
        f = self.facture()
        client_avant, produit_avant = solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client), solde(self.produit)
        tva = f.client.position().compte_tva_collectee
        tva_avant = solde(tva)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        a.refresh_from_db()
        # 200 kg × 1 200 = 240 000 HT ; TVA 43 200 ; TTC 283 200.
        self.assertEqual((a.total_ht(), a.tva(), a.total_ttc()), (240000, 43200, 283200))
        self.assertEqual(solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client) - client_avant, -283200)
        self.assertEqual(solde(self.produit) - produit_avant, 240000)
        self.assertEqual(solde(tva) - tva_avant, 43200)
        f.refresh_from_db()
        self.assertEqual((f.reste(), a.montant_impute, a.disponible(), a.statut), (1132800, 283200, 0, 'SOLDE'))
        self.assertTrue(a.numero.startswith('AV'))

    def test_l_analytique_des_ventes_est_diminuee(self):
        f = self.facture()
        ventes = lambda: EcritureAnalytique.objects.filter(compte=self.produit).aggregate(m=Sum('montant'), q=Sum('quantite'))
        avant = ventes()
        s.valider_avoir(self.avoir(f, quantites=[200]))
        apres = ventes()
        self.assertEqual(apres['m'] - avant['m'], 240000)        # un produit est négatif au journal analytique
        self.assertEqual(apres['q'] - avant['q'], -200)

    def test_les_quantites_reprises_sont_plafonnees(self):
        f = self.facture()
        s.valider_avoir(self.avoir(f, quantites=[700]))
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(self.avoir(f, quantites=[400]))
        a = self.avoir(f)                                        # ne propose plus que le reste
        self.assertEqual(a.lignes.get().quantite, 300)

    def test_un_avoir_sans_quantite_ou_sur_facture_brouillon_est_refuse(self):
        f = self.facture()
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(self.avoir(f, quantites=[0]))
        brouillon = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        with self.assertRaises(ErreurMetier):
            s.nouvel_avoir(brouillon, 'ANNULATION', 'Erreur')
        with self.assertRaises(ErreurMetier):
            self.avoir(f, d=date(2026, 3, 1))                    # antérieur à la facture

    def test_annulation_puis_nouvelle_facture(self):
        f = self.facture()
        a = self.avoir(f, 'ANNULATION', motif='Erreur de prix')
        s.valider_avoir(a)
        f.refresh_from_db()
        self.assertEqual((f.reste(), f.statut), (0, 'SOLDEE'))
        message = s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk=f.pk).get(client=f.client)
        self.assertIn(nouvelle.numero or 'nouvelle', message)
        self.assertEqual(nouvelle.statut, 'BROUILLON')
        self.assertEqual([(l.libelle, l.quantite, l.prix_unitaire) for l in nouvelle.lignes.all()],
                         [('Caoutchouc TSR20 — balles de 35 kg', 1000, 1200)])
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)                                     # une seule fois

    def test_la_refacturation_est_reservee_aux_annulations(self):
        a = self.avoir(self.facture(), quantites=[100])
        s.valider_avoir(a)
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)


class ApresEncaissement(Base):
    def test_avoir_sur_facture_encaissee_puis_remboursement(self):
        f = self.facture()
        self.encaisser(f, 1416000)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        a.refresh_from_db()
        self.assertEqual((a.montant_impute, a.disponible(), a.statut), (0, 283200, 'VALIDE'))
        banque_avant = self.banque.solde()
        r = Reglement.objects.create(avoir=a, date=J, compte_tresorerie=self.banque, montant=283200)
        s.valider_reglement(r)
        a.refresh_from_db()
        self.assertEqual((a.disponible(), a.statut, r.sens()), (0, 'SOLDE', 'Décaissement'))
        self.assertEqual(self.banque.solde() - banque_avant, -283200)
        self.assertEqual(solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client), 0)
        with self.assertRaises(ErreurMetier):
            s.valider_reglement(Reglement.objects.create(avoir=a, date=J, compte_tresorerie=self.banque, montant=1))

    def test_avoir_impute_sur_une_autre_facture(self):
        f = self.facture()
        self.encaisser(f, 1416000)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        autre = self.facture(quantite=100)                      # 141 600 TTC
        self.assertIn((autre.pk, f'{autre.numero} — reste {autre.reste():.0f} XOF'), s.factures_imputables(a))
        s.imputer_avoir(a, data={'facture': str(autre.pk)})
        a.refresh_from_db(), autre.refresh_from_db()
        self.assertEqual((autre.reste(), autre.statut), (0, 'SOLDEE'))
        self.assertEqual((a.disponible(), a.statut), (283200 - 141600, 'VALIDE'))
        with self.assertRaises(ErreurMetier):
            s.imputer_avoir(a, data={'facture': str(f.pk)})     # facture déjà soldée


class RetourDeColis(Base):
    def setUp(self):
        self.colis = colis_en_stock({})[0]
        self.f = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 20), taux_tva=D('18'))
        s.ajouter_colis(self.f, [self.colis.pk], 900)
        self.cout = stock(colis=self.colis)[1]
        s.valider_facture_client(self.f)
        self.colis.refresh_from_db()

    def test_le_colis_retourne_revient_en_stock_et_redevient_vendable(self):
        self.assertTrue(self.colis.expedie)
        a = s.nouvel_avoir(self.f, 'RETOUR', 'Colis refusé à la livraison', date(2026, 3, 21))
        s.valider_avoir(a)
        self.colis.refresh_from_db()
        self.assertFalse(self.colis.expedie)
        self.assertEqual(stock(colis=self.colis), (self.colis.poids, self.cout))
        self.assertTrue(self.f.lignes.get().retourne)
        self.assertEqual(solde(compte_regle('SORTIE_PF', 'debit')), 0)          # coût des ventes annulé
        nouvelle = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 22), taux_tva=D('18'))
        self.assertIn(self.colis, s.colis_vendables(nouvelle))
        s.ajouter_colis(nouvelle, [self.colis.pk], 950)
        s.valider_facture_client(nouvelle)
        self.colis.refresh_from_db()
        self.assertTrue(self.colis.expedie)

    def test_un_colis_revient_entier(self):
        a = s.nouvel_avoir(self.f, 'RETOUR', 'Retour', date(2026, 3, 21))
        ligne = a.lignes.get()
        ligne.quantite = ligne.quantite - 100
        ligne.save()
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(a)

    def test_une_reclamation_sur_le_poids_ne_bouge_pas_le_stock(self):
        a = s.nouvel_avoir(self.f, 'REFACTION', 'Écart de poids constaté', date(2026, 3, 21))
        ligne = a.lignes.get()
        ligne.quantite = 30
        ligne.save()
        s.valider_avoir(a)
        self.colis.refresh_from_db()
        self.assertTrue(self.colis.expedie)
        self.assertEqual(stock(colis=self.colis)[0], 0)


class AvoirExport(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        c = ConfigurationFNE.courante()
        c.mode = 'DESACTIVEE'
        c.save()

    def test_refaction_de_poids_sur_facture_export(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = sc.facture
        porteur = f.client.compte_tiers or compte_regle('FACTURE_VENTE', 'debit')
        avant = solde(porteur, f.client)
        a = s.nouvel_avoir(f, 'REFACTION', 'Poids constaté à l\'arrivée', date(2026, 4, 15))
        ligne = a.lignes.get()
        self.assertEqual((ligne.quantite, a.devise, a.taux_change), (f.poids, f.devise, f.taux_change))
        ligne.quantite = 500
        ligne.save()
        s.valider_avoir(a)
        a.refresh_from_db(), f.refresh_from_db()
        prix_kg = f.montant_devise / f.poids
        self.assertEqual(a.total_ttc(), (500 * prix_kg).quantize(D('0.01')))
        self.assertEqual(solde(porteur, f.client) - avant, -(a.total_ttc() * f.taux_change).quantize(D('1')))
        self.assertEqual(f.reste(), f.montant_devise - a.total_ttc())
        self.assertEqual(a.tva(), 0)


class EcransEtImpression(Base):
    def test_l_avoir_s_etablit_depuis_la_facture_et_se_valide_par_la_comptabilite(self):
        f = self.facture()
        compta, logistique = utilisateur('ama', COMPTA), utilisateur('ali', LOG)
        self.client.force_login(compta)
        self.client.post(f'/e/factures-clients/{f.pk}/action/avoir/', {'nature': 'REFACTION', 'motif': 'Écart de poids',
                                                                       'date': '2026-03-05'})
        a = Avoir.objects.get()
        self.assertEqual((a.facture_client, a.nature, a.motif), (f, 'REFACTION', 'Écart de poids'))
        self.client.force_login(logistique)
        self.assertEqual(self.client.post(f'/e/avoirs/{a.pk}/action/valider/').status_code, 403)
        self.client.force_login(compta)
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.statut, 'SOLDE')
        page = self.client.get(f'/compta/avoir/{a.pk}/imprimer/')
        for attendu in ('Facture d\'avoir', a.numero, f.numero, 'Écart de poids',
                        'Arrêté le présent avoir à la somme de un million quatre cent seize mille francs CFA'):
            self.assertContains(page, attendu)


@override_settings(KODE_FNE_API_KEY='cle-de-test')
class AvoirFNE(Base):
    """L'avoir est certifié par la plateforme : articles de la facture d'origine et quantités reprises."""

    @classmethod
    def setUpClass(cls):
        cls.dgi = SimulateurFNE(cle='cle-de-test', ncc='9606123E').demarrer()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.dgi.arreter()

    def setUp(self):
        self.dgi.reinitialiser()
        societe = Societe.courante()
        societe.raison_sociale, societe.courriel, societe.telephone = 'Kode Agri', 'contact@kode.ci', '0707070707'
        societe.save()
        c = ConfigurationFNE.courante()
        c.mode, c.url_test, c.etablissement, c.point_de_vente = 'TEST', self.dgi.url, 'Usine', 'Siège'
        c.save()
        self.compta = utilisateur('ama', COMPTA)
        self.client.force_login(self.compta)

    def test_l_avoir_valide_part_a_la_fne_par_article_et_quantite(self):
        f = self.facture()
        from core import fne
        fne.transmettre(f)
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        a = self.avoir(f, quantites=[200])
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.fne_statut, 'CERTIFIEE')
        self.assertTrue(a.fne_reference.startswith('A9606123E'))
        chemin, _entetes, corps = self.dgi.requetes[-1]
        self.assertEqual(chemin, f'/ws/external/invoices/{f.fne_id}/refund')
        self.assertEqual(corps, {'items': [{'id': f.fne_items[str(f.lignes.get().pk)], 'quantity': 200}]})

    def test_origine_certifiee_a_la_main_l_avoir_aussi(self):
        f = self.facture()
        from core import fne
        fne.saisir(f, data={'reference': '9606123E26000000042'})
        a = self.avoir(f, quantites=[200])
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.fne_statut, 'ECHEC')
        self.assertIn('saisissez son numéro', a.fne_message)
        self.assertEqual(self.dgi.requetes, [])
