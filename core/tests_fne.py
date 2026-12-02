"""Facture normalisée électronique (FNE) : la saisie se fait dans KODE, qui transmet à la plateforme de la DGI.

KODE envoie ses factures de vente locales (B2B, B2C, B2G), ses factures export (B2F) et ses décomptes planteurs
(bordereaux d'achat de produits agricoles) à la plateforme ; il conserve le numéro fiscal, le lien de vérification
(QR code) et les identifiants rendus, et les imprime. Les échanges suivent la « Procédure d'interfaçage des entreprises
par API » de la DGI (mai 2025). Un simulateur de la plateforme, lancé le temps des tests, joue la DGI.
"""
import os
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings

from compta.models import FactureClient, LigneFactureClient
from core import fne
from core import taches as t
from core.ecrans import ADMIN, COLLECTE, COMPTA, LOG
from core.fne_simulateur import SimulateurFNE
from core.models import Compte, ConfigurationFNE, EchangeFNE, ErreurMetier, PositionFiscale, Societe, Tiers

CLE = 'cle-de-test'


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def configurer(dgi, **valeurs):
    c = ConfigurationFNE.courante()
    valeurs.setdefault('url_test', dgi.url)
    valeurs.setdefault('etablissement', 'Usine de Yopougon')
    valeurs.setdefault('point_de_vente', 'Siège')
    for k, v in valeurs.items():
        setattr(c, k, v)
    c.save()
    return c


def identite():
    s = Societe.courante()
    s.raison_sociale, s.ncc, s.courriel, s.telephone = 'Kode Agri Caoutchouc', '9606123E', 'contact@kode.ci', '0707070707'
    s.save()


@override_settings(KODE_FNE_API_KEY=CLE)
class Base(TestCase):
    dgi = None

    @classmethod
    def setUpClass(cls):
        cls.dgi = SimulateurFNE(cle=CLE, ncc='9606123E').demarrer()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.dgi.arreter()

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        identite()
        configurer(cls.dgi, mode='TEST')
        cls.client_b2b = Tiers.objects.create(type='CLIENT', nom='Société Ivoirienne de Pneumatiques', ncc='0123456B',
                                              courriel='achats@sip.ci', telephone='0708091011', mode_reglement='VIREMENT')
        cls.compte_produit = Compte.objects.filter(numero__startswith='70').first()

    def setUp(self):
        self.dgi.reinitialiser()
        self.compta = utilisateur('ama', COMPTA)

    def facture(self, client=None, valider=False, echeance=None):
        f = FactureClient.objects.create(client=client or self.client_b2b, date=date(2026, 3, 2), taux_tva=D('18'),
                                         echeance=echeance)
        self.ligne = LigneFactureClient.objects.create(facture=f, libelle='Caoutchouc TSR20 — balles de 35 kg', quantite=1000,
                                                       prix_unitaire=1200, compte=self.compte_produit)
        if valider:
            self.client.force_login(self.compta)
            self.client.post(f'/e/factures-clients/{f.pk}/action/valider/')
            f.refresh_from_db()
        return f


class Certification(Base):
    def test_la_validation_depuis_l_ecran_transmet_la_facture_et_enregistre_sa_certification(self):
        f = self.facture(valider=True)
        self.assertEqual(f.statut, 'VALIDEE')
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        self.assertTrue(f.fne_reference.startswith('9606123E'))
        self.assertTrue(f.fne_token.startswith(self.dgi.racine + '/fr/verification/'))
        self.assertTrue(f.fne_id)
        self.assertEqual(list(f.fne_items), [str(self.ligne.pk)])
        self.assertIsNotNone(f.fne_date)
        self.assertEqual(f.fne_message, '')
        echange = EchangeFNE.objects.get()
        self.assertTrue(echange.succes)
        self.assertEqual((echange.operation, echange.statut_http, echange.utilisateur), ('SIGN', 200, self.compta))
        self.assertNotIn(CLE, str(echange.requete))
        self.assertEqual(ConfigurationFNE.courante().solde_stickers, self.dgi.solde)

    def test_transmission_refusee_hors_xof(self):
        from core.tests_devises import passer_en
        passer_en('EUR')
        f = self.facture()
        f.statut, f.fne_statut = 'VALIDEE', 'A_CERTIFIER'
        f.save()
        message = ('La plateforme FNE de la DGI ne certifie que des montants en XOF ; la comptabilité est tenue en EUR. '
                   'Certifiez ce document sur la plateforme, puis saisissez son numéro.')
        self.assertEqual(fne.transmettre(f), (False, message))
        f.refresh_from_db()
        self.assertEqual((f.fne_statut, f.fne_message), ('ECHEC', message))
        self.assertEqual(self.dgi.requetes, [])                      # rien n'est parti vers la plateforme
        self.assertFalse(fne.visible_certifier(f))
        fne.saisir(f, data={'reference': 'FNE-1'})
        f.refresh_from_db()
        self.assertEqual((f.fne_statut, f.fne_reference), ('MANUELLE', 'FNE-1'))

    def test_la_requete_respecte_la_procedure_de_la_dgi(self):
        self.facture(valider=True)
        chemin, entetes, corps = self.dgi.requetes[-1]
        self.assertEqual(chemin, '/ws/external/invoices/sign')
        self.assertEqual(entetes['Authorization'], f'Bearer {CLE}')
        self.assertEqual((entetes['Content-Type'], entetes['Accept']), ('application/json', 'application/json'))
        attendu = {'invoiceType': 'sale', 'paymentMethod': 'deferred', 'template': 'B2B', 'isRne': False,
                   'clientNcc': '0123456B', 'clientCompanyName': 'Société Ivoirienne de Pneumatiques',
                   'clientPhone': '0708091011', 'clientEmail': 'achats@sip.ci', 'pointOfSale': 'Siège',
                   'establishment': 'Usine de Yopougon', 'foreignCurrency': '', 'foreignCurrencyRate': 0, 'discount': 0}
        self.assertEqual({k: corps[k] for k in attendu}, attendu)
        self.assertEqual(corps['items'], [{'taxes': ['TVA'], 'reference': self.compte_produit.numero,
                                           'description': 'Caoutchouc TSR20 — balles de 35 kg', 'quantity': 1000,
                                           'amount': 1200, 'discount': 0, 'measurementUnit': ''}])

    def test_la_validation_affiche_le_numero_fiscal(self):
        f = self.facture()
        self.client.force_login(self.compta)
        page = self.client.post(f'/e/factures-clients/{f.pk}/action/valider/', follow=True)
        f.refresh_from_db()
        self.assertContains(page, f'<li class="success">Certifié par la FNE : n° {f.fne_reference}.</li>', html=True)
        self.dgi.refus = 'Point of sale is not valid'
        g = self.facture()
        page = self.client.post(f'/e/factures-clients/{g.pk}/action/valider/', follow=True)
        self.assertContains(page, '<li class="warning">Refus de la plateforme FNE (400) : Point of sale is not valid</li>',
                            html=True)

    def test_l_action_de_transmission_rend_compte_du_resultat(self):
        with self.settings(KODE_FNE_API_KEY=''):
            f, g = self.facture(valider=True), self.facture(valider=True)
        self.assertIn('Certifié par la FNE', fne.certifier(f))
        self.dgi.refus = 'Establishment is not valid'
        with self.assertRaises(ErreurMetier):
            fne.certifier(g)

    def test_une_vente_au_comptant_porte_le_moyen_de_reglement_du_client(self):
        self.facture(valider=True, echeance=date(2026, 3, 2))
        self.assertEqual(self.dgi.requetes[-1][2]['paymentMethod'], 'transfer')

    def test_le_simulateur_local_ne_passe_pas_par_le_mandataire_reseau(self):
        mandataire = {'http_proxy': 'http://127.0.0.1:9', 'HTTP_PROXY': 'http://127.0.0.1:9', 'no_proxy': '', 'NO_PROXY': ''}
        with mock.patch.dict(os.environ, mandataire):
            f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'CERTIFIEE')

    def test_une_reponse_illisible_est_un_refus(self):
        self.dgi.reponse_forcee = (200, 'Service temporairement indisponible')
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertIn('Refus de la plateforme FNE (200) : Service temporairement indisponible', f.fne_message)

    def test_un_document_deja_certifie_ne_repart_pas(self):
        f = self.facture(valider=True)
        avant = len(self.dgi.requetes)
        fne.apres_validation(RequestFactory().post('/'), f)
        self.assertEqual(len(self.dgi.requetes), avant)

    def test_le_modele_de_facturation_suit_le_client(self):
        self.assertEqual(fne.modele_client(self.client_b2b), 'B2B')
        self.assertEqual(fne.modele_client(Tiers(nom='Particulier')), 'B2C')
        self.assertEqual(fne.modele_client(Tiers(nom='Acheteur étranger', etranger=True)), 'B2F')
        self.assertEqual(fne.modele_client(Tiers(nom='Ministère', ncc='1234567X', type_client_fne='B2G')), 'B2G')

    def test_le_code_de_taxe_suit_la_position_fiscale_ou_le_taux(self):
        p = PositionFiscale(code='X', libelle='X')
        self.assertEqual((fne.code_taxe(D('18'), p), fne.code_taxe(D('9'), p), fne.code_taxe(D('0'), p)), ('TVA', 'TVAB', 'TVAC'))
        p.code_fne = 'TVAD'
        self.assertEqual(fne.code_taxe(D('0'), p), 'TVAD')

    def test_un_particulier_est_facture_en_b2c_sans_ncc(self):
        particulier = Tiers.objects.create(type='CLIENT', nom='Kouassi Jean', courriel='jean@mail.ci', telephone='0101010101')
        self.facture(particulier, valider=True)
        corps = self.dgi.requetes[-1][2]
        self.assertEqual(corps['template'], 'B2C')
        self.assertNotIn('clientNcc', corps)

    def test_l_etablissement_et_le_point_de_vente_sont_exiges_avant_l_envoi(self):
        for champ in ('etablissement', 'point_de_vente'):
            configurer(self.dgi, **{champ: ''})
            f = self.facture(valider=True)
            self.assertEqual(f.fne_statut, 'ECHEC')
            self.assertIn('l\'établissement et le point de vente', f.fne_message)
            configurer(self.dgi, etablissement='Usine de Yopougon', point_de_vente='Siège')
        self.assertEqual(self.dgi.requetes, [])

    def test_les_identifiants_manquants_bloquent_avant_tout_envoi(self):
        sans_courriel = Tiers.objects.create(type='CLIENT', nom='Client sans courriel', ncc='0999999Z', telephone='01')
        f = self.facture(sans_courriel, valider=True)
        self.assertEqual(f.statut, 'VALIDEE')
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertIn('courriel de Client sans courriel', f.fne_message)
        self.assertEqual(self.dgi.requetes, [])

    @override_settings(KODE_FNE_API_KEY='')
    def test_sans_cle_api_la_facture_attend_sa_certification(self):
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertIn('KODE_FNE_API_KEY', f.fne_message)
        self.assertEqual(self.dgi.requetes, [])
        taches = {l: n for l, n, _u in t.taches(self.compta)}
        self.assertEqual(taches['Documents à certifier par la FNE'], 1)

    @override_settings(KODE_FNE_API_KEY='mauvaise-cle')
    def test_une_cle_refusee_par_la_dgi(self):
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertEqual(f.fne_message, 'Refus de la plateforme FNE (401) : Invalid API Key')
        self.assertEqual(EchangeFNE.objects.get().statut_http, 401)

    def test_un_refus_de_la_dgi_est_rapporte(self):
        self.dgi.refus = 'Point of sale is not valid'
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertIn('Point of sale is not valid', f.fne_message)
        self.assertFalse(EchangeFNE.objects.get().succes)

    def test_plateforme_injoignable_puis_retransmission(self):
        configurer(self.dgi, url_test='http://127.0.0.1:9/ws')
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'ECHEC')
        self.assertIn('injoignable', f.fne_message)
        configurer(self.dgi, url_test=self.dgi.url)
        self.assertEqual(fne.retransmettre(), (1, 0))
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')

    def test_la_retransmission_s_arrete_a_la_premiere_panne_mais_pas_sur_un_refus(self):
        with self.settings(KODE_FNE_API_KEY=''):
            self.facture(valider=True), self.facture(valider=True)
        configurer(self.dgi, url_test='http://127.0.0.1:9/ws')
        self.assertEqual(fne.retransmettre(), (0, 1))                       # injoignable : on n'insiste pas
        self.assertEqual(EchangeFNE.objects.count(), 1)
        self.assertTrue(EchangeFNE.objects.get().reponse)                    # la cause de la panne est gardée
        configurer(self.dgi, url_test=self.dgi.url)
        self.dgi.refus = 'Point of sale is not valid'
        self.assertEqual(fne.retransmettre(), (1, 1))                       # un refus n'arrête pas les suivants

    def test_la_transmission_se_relance_depuis_la_fiche(self):
        self.dgi.refus = 'Establishment is not valid'
        f = self.facture(valider=True)
        self.client.post(f'/e/factures-clients/{f.pk}/action/certifier/')
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        self.client.post(f'/e/factures-clients/{f.pk}/action/certifier/')
        self.assertEqual(len(self.dgi.requetes), 2)          # une facture certifiée ne repart pas

    def test_le_suivi_transmet_tout_ce_qui_attend(self):
        with self.settings(KODE_FNE_API_KEY=''):
            f1, f2 = self.facture(valider=True), self.facture(valider=True)
        page = self.client.get('/fne/')
        self.assertContains(page, f'<a href="/e/factures-clients/{f1.pk}/">')
        self.assertContains(page, f'<a href="/e/factures-clients/{f2.pk}/">')
        page = self.client.post('/fne/', {'transmettre': '1'}, follow=True)
        self.assertContains(page, '<li class="success">2 document(s) certifié(s), 0 en échec.</li>', html=True)
        f1.refresh_from_db(), f2.refresh_from_db()
        self.assertEqual((f1.fne_statut, f2.fne_statut), ('CERTIFIEE', 'CERTIFIEE'))

    def test_la_commande_de_retransmission(self):
        with self.settings(KODE_FNE_API_KEY=''):
            f = self.facture(valider=True)
        call_command('certifier_fne', verbosity=0)
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')

    def test_l_alerte_de_stock_de_stickers(self):
        self.dgi.solde = self.dgi.seuil + 1
        f = self.facture(valider=True)
        self.assertEqual(f.fne_message, 'Alerte de la plateforme : stock de stickers bas.')
        config = ConfigurationFNE.courante()
        self.assertTrue(config.alerte_stickers)
        messages = [a['message'] for a in t.alertes(self.compta)]
        self.assertTrue(any('stickers' in m for m in messages), messages)
        self.assertFalse(any('stickers' in m for m in (a['message'] for a in t.alertes(utilisateur('ali', LOG)))))


class Impression(Base):
    def test_la_facture_certifiee_porte_son_numero_fiscal_et_son_qr_code(self):
        f = self.facture(valider=True)
        page = self.client.get(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertContains(page, 'Facture normalisée électronique')
        self.assertContains(page, f.fne_reference)
        self.assertContains(page, '<svg')
        self.assertNotContains(page, 'non certifié')

    def test_le_visuel_fne_accompagne_le_qr_code(self):
        from django.core.files.base import ContentFile
        c = ConfigurationFNE.courante()
        c.visuel.save('visuel-fne.png', ContentFile(b'\x89PNG\r\n\x1a\n visuel'), save=True)
        f = self.facture(valider=True)
        page = self.client.get(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertContains(page, 'class="fne-visuel" src="data:image/png;base64,')

    def test_une_facture_non_certifiee_est_signalee(self):
        with self.settings(KODE_FNE_API_KEY=''):
            f = self.facture(valider=True)
        page = self.client.get(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertContains(page, 'Document non certifié par la DGI')
        self.assertNotContains(page, '<svg')


class ModeManuel(Base):
    def test_le_numero_obtenu_sur_la_plateforme_se_saisit_dans_kode(self):
        configurer(self.dgi, mode='MANUELLE')
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, 'A_CERTIFIER')
        self.assertEqual(self.dgi.requetes, [])
        page = self.client.get(f'/e/factures-clients/{f.pk}/')
        self.assertNotContains(page, '/action/certifier/')
        self.client.post(f'/e/factures-clients/{f.pk}/action/saisir-fne/',
                         {'reference': '9606123E26000000042', 'token': 'https://services.fne.dgi.gouv.ci/fr/verification/abc'})
        f.refresh_from_db()
        self.assertEqual((f.fne_statut, f.fne_reference), ('MANUELLE', '9606123E26000000042'))
        page = self.client.get(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertContains(page, '9606123E26000000042')
        self.assertContains(page, '<svg')

    def test_un_lien_de_verification_doit_etre_une_adresse(self):
        configurer(self.dgi, mode='MANUELLE')
        f = self.facture(valider=True)
        self.client.post(f'/e/factures-clients/{f.pk}/action/saisir-fne/', {'reference': '9606123E26000000042', 'token': 'abc'})
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'A_CERTIFIER')

    def test_fne_desactivee(self):
        configurer(self.dgi, mode='DESACTIVEE')
        f = self.facture(valider=True)
        self.assertEqual(f.fne_statut, '')
        page = self.client.get(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertNotContains(page, 'non certifié')
        self.assertNotContains(page, 'Facture normalisée électronique')


class Configuration(Base):
    def test_la_cle_api_n_est_jamais_affichee(self):
        c = ConfigurationFNE.courante()
        self.assertEqual(c.cle(), 'Définie')
        with self.settings(KODE_FNE_API_KEY=''):
            self.assertEqual(c.cle(), 'Absente (variable KODE_FNE_API_KEY)')
        self.client.force_login(utilisateur('chef', ADMIN))
        self.assertNotContains(self.client.get(f'/e/configuration-fne/{c.pk}/'), CLE)

    def test_le_mode_manuel_n_exige_ni_etablissement_ni_point_de_vente(self):
        for mode in ('MANUELLE', 'DESACTIVEE'):
            configurer(self.dgi, mode=mode, etablissement='', point_de_vente='').full_clean()

    def test_la_production_exige_son_adresse(self):
        c = configurer(self.dgi, mode='PRODUCTION', url_production='')
        with self.assertRaises(ValidationError):
            c.full_clean()

    def test_la_transmission_automatique_exige_etablissement_et_point_de_vente(self):
        c = configurer(self.dgi, point_de_vente='')
        with self.assertRaises(ValidationError):
            c.full_clean()

    def test_journal_des_echanges_reserve_a_la_comptabilite(self):
        self.facture(valider=True)
        self.assertContains(self.client.get('/e/echanges-fne/'), 'Certification')
        self.client.force_login(utilisateur('ali', LOG))
        self.assertIn(self.client.get('/e/echanges-fne/').status_code, (403, 404))
        self.client.force_login(utilisateur('chef', ADMIN))
        self.assertEqual(self.client.get('/e/configuration-fne/').status_code, 200)


class BordereauAchat(Base):
    """Les décomptes planteurs partent comme bordereaux d'achat de produits agricoles (invoiceType « purchase »)."""

    def decompte(self):
        from core.models import Parcelle, Usine
        from planteurs import services as ps
        from planteurs.models import FactureAchatFDT, LotFDT, PrixApromac, TicketPesee
        mois = date(2026, 3, 1)
        PrixApromac.objects.get_or_create(mois=mois, defaults=dict(prix_usine=350, prix_bord_champ=335))
        planteur = Tiers.objects.create(type='PLANTEUR', nom='Konan Yao', rib='CI001', mode_reglement='MOBILE')
        Parcelle.objects.create(tiers=planteur, reference='P1', latitude=5, longitude=-3, conforme_eudr=True)
        lot = LotFDT.objects.create(numero='LOT-FNE-1', date=mois, usine=Usine.objects.get(code='U01'))
        ticket = TicketPesee.objects.create(numero='TK-FNE-1', date=date(2026, 3, 5), tiers=planteur, lot=lot,
                                            poids_net=2100, statut='CONTROLE')
        ps.valider_ticket(ticket)
        ps.generer_receptions_factures(mois, date(2026, 3, 28), date(2026, 3, 28))
        return FactureAchatFDT.objects.get(tiers=planteur)

    def test_le_decompte_attend_sa_certification_puis_part_en_bordereau_d_achat(self):
        f = self.decompte()
        self.assertEqual(f.fne_statut, 'A_CERTIFIER')
        self.client.force_login(utilisateur('yao', COLLECTE))
        self.client.post(f'/e/factures-fdt/{f.pk}/action/certifier/')
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        corps = self.dgi.requetes[-1][2]
        self.assertEqual((corps['invoiceType'], corps['template'], corps['paymentMethod']), ('purchase', 'B2C', 'mobile-money'))
        # Le planteur n'a ni courriel ni téléphone : ceux de l'entreprise les remplacent.
        self.assertEqual((corps['clientEmail'], corps['clientPhone']), ('contact@kode.ci', '0707070707'))
        self.assertEqual(corps['clientCompanyName'], 'Konan Yao')
        self.assertEqual([(i['reference'], i['quantity'], i['amount'], i['measurementUnit']) for i in corps['items']],
                         [('TK-FNE-1', 2100, 350, 'kg')])
        self.assertTrue(all('taxes' not in i for i in corps['items']))
        page = self.client.get(f'/planteurs/decompte/{f.pk}/')
        self.assertContains(page, 'achat certifié (FNE)')
        self.assertContains(page, f.fne_reference)


@override_settings(KODE_FNE_API_KEY=CLE)
class FactureExport(TestCase):
    """La facture export part en B2F, avec sa devise et son cours ; les montants en FCFA, ou dans la devise si on le choisit."""

    @classmethod
    def setUpClass(cls):
        cls.dgi = SimulateurFNE(cle=CLE, ncc='9606123E').demarrer()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.dgi.arreter()

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        identite()
        configurer(cls.dgi, mode='TEST')

    def facturer(self):
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        client = sc.client()
        client.courriel, client.telephone = 'buying@tyres.example', '+33 1 23 45 67 89'
        client.save()
        sc.statut = 'EXPEDIE'
        sc.save()
        self.client.force_login(utilisateur('ama', COMPTA))
        self.client.post(f'/e/sous-contrats/{sc.pk}/action/facturer/', {'date': '2026-03-31'})
        sc.facture.refresh_from_db()
        return sc.facture

    def test_facture_export_certifiee_en_b2f_avec_sa_devise(self):
        f = self.facturer()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        corps = self.dgi.requetes[-1][2]
        self.assertEqual((corps['template'], corps['foreignCurrency']), ('B2F', f.devise))
        self.assertEqual(D(str(corps['foreignCurrencyRate'])), f.taux_change)
        article = corps['items'][0]
        self.assertEqual((D(str(article['quantity'])), article['measurementUnit']), (f.poids, 'kg'))
        self.assertEqual(D(str(article['amount'])), (f.montant_fcfa / f.poids).quantize(D('0.0001')))

    def test_un_client_export_non_marque_etranger_reste_en_b2f(self):
        from ventes.models import SousContrat
        client = SousContrat.objects.get().client()
        client.position_fiscale = PositionFiscale.objects.get(par_defaut=True, etranger=False)   # saisi comme un client local
        client.save()
        self.assertFalse(Tiers.objects.get(pk=client.pk).etranger)
        f = self.facturer()
        self.assertFalse(f.client.etranger)
        self.assertEqual((f.fne_statut, self.dgi.requetes[-1][2]['template']), ('CERTIFIEE', 'B2F'))

    def test_montants_dans_la_devise_si_on_le_choisit(self):
        configurer(self.dgi, montants_devise=True)
        f = self.facturer()
        article = self.dgi.requetes[-1][2]['items'][0]
        self.assertEqual(D(str(article['amount'])), (f.montant_devise / f.poids).quantize(D('0.0001')))
