"""Identité de l'entreprise : en-tête paramétrable des documents imprimés et mentions de la facture normalisée.

Corrige la limite « l'en-tête des documents imprimés (raison sociale, identifiants fiscaux) n'est pas paramétrable, et
la facture locale n'est pas une facture normalisée » : une fiche unique, tenue par l'administration, alimente l'en-tête
et le pied de tous les documents ; la facture porte les mentions exigées (identifiants du vendeur et du client, conditions
de règlement, coordonnées bancaires, somme arrêtée en lettres). La certification FNE elle-même est testée à part.
"""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase

from compta import services as cs
from compta.models import FactureClient, LigneFactureClient
from core.ecrans import ADMIN, COMPTA
from core.lettres import en_lettres, nombre_en_lettres
from core.models import Compte, Societe, Tiers

PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00'
       b'\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82')


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Lettres(TestCase):
    def test_nombres_selon_l_usage(self):
        cas = {0: 'zéro', 1: 'un', 16: 'seize', 17: 'dix-sept', 19: 'dix-neuf', 20: 'vingt', 21: 'vingt et un', 22: 'vingt-deux', 31: 'trente et un',
               70: 'soixante-dix', 71: 'soixante et onze', 72: 'soixante-douze', 77: 'soixante-dix-sept',
               80: 'quatre-vingts', 81: 'quatre-vingt-un', 90: 'quatre-vingt-dix', 91: 'quatre-vingt-onze',
               99: 'quatre-vingt-dix-neuf', 100: 'cent', 101: 'cent un', 180: 'cent quatre-vingts', 200: 'deux cents',
               201: 'deux cent un', 1000: 'mille', 1001: 'mille un', 2000: 'deux mille', 80000: 'quatre-vingt mille',
               200000: 'deux cent mille', 1000000: 'un million', 2000000: 'deux millions', 1001000: 'un million mille',
               200000000: 'deux cents millions', 1200000: 'un million deux cent mille', 1000000000: 'un milliard',
               3500250: 'trois millions cinq cent mille deux cent cinquante', 10 ** 12: 'mille milliards'}
        for n, texte in cas.items():
            self.assertEqual(nombre_en_lettres(n), texte, n)

    def test_montants_et_devises(self):
        self.assertEqual(en_lettres(D('1416000'), 'XOF'), 'un million quatre cent seize mille francs CFA')
        self.assertEqual(en_lettres(D('2000000'), 'XOF'), 'deux millions de francs CFA')
        self.assertEqual(en_lettres(D('1000000'), 'EUR'), 'un million d\'euros')
        self.assertEqual(en_lettres(D('1'), 'XOF'), 'un franc CFA')
        self.assertEqual(en_lettres(D('12500.50'), 'EUR'), 'douze mille cinq cents euros et cinquante centimes')
        self.assertEqual(en_lettres(D('2.01'), 'USD'), 'deux dollars US et un cent')
        self.assertEqual(en_lettres(D('-3'), 'XOF'), 'trois francs CFA')


def remplir_identite():
    s = Societe.courante()
    s.raison_sociale, s.forme_juridique, s.capital = 'Kode Agri Caoutchouc', 'SA', D('500000000')
    s.adresse, s.boite_postale, s.ville = 'Zone industrielle de Yopougon', '01 BP 1234 Abidjan 01', 'Abidjan'
    s.telephone, s.courriel = '+225 27 23 45 67 89', 'contact@kode.ci'
    s.rccm, s.ncc, s.regime_imposition, s.centre_impots = 'CI-ABJ-2015-B-12345', '1512345A', 'RNI', 'DGE'
    s.banque, s.rib = 'SGCI', 'CI008 01111 012345678901 23'
    s.save()
    return s


class Identite(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_une_seule_fiche(self):
        self.assertEqual(Societe.courante().pk, Societe.courante().pk)
        self.assertEqual(Societe.objects.count(), 1)
        s = Societe.courante()
        self.assertEqual((str(s), s.nom()), ('Identité de l\'entreprise (à renseigner)', 'ERP KODE'))
        s.raison_sociale = 'Kode Agri Caoutchouc'
        self.assertEqual((str(s), s.nom()), ('Kode Agri Caoutchouc', 'Kode Agri Caoutchouc'))

    def test_seule_l_administration_la_modifie(self):
        s = Societe.courante()
        self.client.force_login(utilisateur('ama', COMPTA))
        self.assertEqual(self.client.get(f'/e/societe/{s.pk}/modifier/').status_code, 403)
        self.client.force_login(utilisateur('chef', ADMIN))
        reponse = self.client.post(f'/e/societe/{s.pk}/modifier/', {
            'raison_sociale': 'Kode Agri Caoutchouc', 'pays': 'Côte d\'Ivoire', 'ncc': '1512345A', 'regime_imposition': 'RNI',
            'devise': 'XOF', 'logo': SimpleUploadedFile('logo.png', PNG, content_type='image/png')})
        self.assertEqual(reponse.status_code, 302)
        s.refresh_from_db()
        self.assertEqual((s.raison_sociale, s.ncc), ('Kode Agri Caoutchouc', '1512345A'))
        self.assertTrue(s.logo_data_uri().startswith('data:image/png;base64,'))

    def test_le_logo_imprime_garde_son_type_d_image(self):
        from django.core.files.base import ContentFile
        from core.models import _data_uri
        self.assertTrue(_data_uri(ContentFile(b'\xff\xd8\xff\xe0', name='logo.jpg')).startswith('data:image/jpeg;base64,'))
        self.assertTrue(_data_uri(ContentFile(PNG, name='logo')).startswith('data:image/png;base64,'))     # type inconnu

    def test_les_mentions_de_pied_se_composent_de_l_identite(self):
        s = remplir_identite()
        mentions = s.mentions()
        for attendu in ('Kode Agri Caoutchouc', 'SA au capital de 500\u202f000\u202f000 FCFA', 'RCCM CI-ABJ-2015-B-12345',
                        'NCC 1512345A', 'Abidjan'):
            self.assertIn(attendu, mentions)
        s.pied_de_page = 'Mentions libres'
        self.assertEqual(s.mentions(), 'Mentions libres')
        self.assertEqual(s.identifiants(), 'RCCM CI-ABJ-2015-B-12345 · NCC 1512345A · Régime du réel normal d\'imposition · DGE')
        self.assertEqual(s.siege(), 'Zone industrielle de Yopougon — 01 BP 1234 Abidjan 01 — Abidjan')

    def test_les_tiers_portent_leurs_identifiants(self):
        client = Tiers.objects.create(type='CLIENT', nom='Société Ivoirienne de Pneumatiques', ncc='0123456B',
                                      rccm='CI-ABJ-2010-B-999', courriel='achats@sip.ci')
        self.assertEqual((client.ncc, client.rccm, client.courriel), ('0123456B', 'CI-ABJ-2010-B-999', 'achats@sip.ci'))


class FactureImprimee(TestCase):
    """La facture locale imprimée porte l'en-tête paramétré et les mentions d'une facture normalisée."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        remplir_identite()
        cls.client_sip = Tiers.objects.create(type='CLIENT', nom='Société Ivoirienne de Pneumatiques', ncc='0123456B',
                                              rccm='CI-ABJ-2010-B-999', localite='Bouaké', courriel='achats@sip.ci',
                                              mode_reglement='VIREMENT')
        cls.facture = FactureClient.objects.create(client=cls.client_sip, date=date(2026, 3, 2), taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=cls.facture, libelle='Caoutchouc TSR20 — balles de 35 kg', quantite=1000,
                                          prix_unitaire=1200, compte=Compte.objects.filter(numero__startswith='70').first())
        cs.valider_facture_client(cls.facture)

    def test_en_tete_et_pied_parametres(self):
        self.client.force_login(utilisateur('ama', COMPTA))
        page = self.client.get(f'/compta/facture-client/{self.facture.pk}/imprimer/')
        for attendu in ('Kode Agri Caoutchouc', 'RCCM CI-ABJ-2015-B-12345', 'NCC 1512345A',
                        'Régime du réel normal d&#x27;imposition', 'DGE', '01 BP 1234 Abidjan 01', '+225 27 23 45 67 89'):
            self.assertContains(page, attendu)
        self.assertNotContains(page, 'Caoutchouc naturel</span>')

    def test_mentions_de_la_facture(self):
        self.client.force_login(utilisateur('ama', COMPTA))
        page = self.client.get(f'/compta/facture-client/{self.facture.pk}/imprimer/')
        for attendu in ('Société Ivoirienne de Pneumatiques', 'NCC client : 0123456B', 'RCCM : CI-ABJ-2010-B-999',
                        'Bouaké', 'Virement', 'SGCI', 'CI008 01111 012345678901 23',
                        # 1 000 kg × 1 200 = 1 200 000 HT ; TVA 18 % = 216 000 ; TTC 1 416 000
                        'Arrêtée la présente facture à la somme de un million quatre cent seize mille francs CFA'):
            self.assertContains(page, attendu)

    def test_tous_les_documents_imprimes_heritent_de_l_en_tete(self):
        self.client.force_login(utilisateur('ama', COMPTA))
        self.assertContains(self.client.get(f'/compta/facture-client/{self.facture.pk}/livraison/'), 'NCC 1512345A')
