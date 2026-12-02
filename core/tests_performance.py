"""Allègement des écrans (correction M4-1) : la liste des colis lançait 1 188 requêtes pour 22 colis.

Le cadre des écrans évalue chaque cellule une seule fois, joint d'office les clés étrangères des colonnes, et les écrans
de la chaîne EUDR (OF → mélange → lots → tickets → apporteurs → parcelles) la préchargent : le nombre de requêtes ne
dépend plus du nombre de lignes. Les pages affichent exactement les mêmes valeurs qu'avant.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import RequestFactory, TestCase

from production.models import Colis


class Demo(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.admin = User.objects.get(username='admin')
        self.client.force_login(self.admin)


class Cellules(Demo):
    def test_chaque_cellule_est_evaluee_une_fois(self):
        appels, vraie = [], Colis.eudr

        def compteur(colis):
            appels.append(colis.pk)
            return vraie(colis)
        compteur.short_description, compteur.boolean = vraie.short_description, True
        with mock.patch.object(Colis, 'eudr', compteur):
            page = self.client.get('/e/colis/')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(appels), min(Colis.objects.count(), 50))

    def test_la_classe_suit_la_valeur_brute_et_l_affichage_le_libelle(self):
        from achats.models import CommandeAchat
        from core.crud import valeur_cellule
        from core.templatetags.kode import cellule
        cmd = CommandeAchat.objects.filter(statut='VALIDEE').first()
        self.assertEqual(valeur_cellule(cmd, 'statut'), ('VALIDEE', 'Validée — en réception'))
        requete = RequestFactory().get('/')
        requete.user = self.admin
        contexte = {'request': requete}
        colis = Colis.objects.first()
        self.assertTrue(cellule(contexte, colis, 'poids').startswith('<td class="num">'))
        self.assertTrue(cellule(contexte, cmd, 'statut').startswith('<td class="">'))
        self.assertIn('Validée — en réception', cellule(contexte, cmd, 'statut'))
        self.assertIn(f'/e/colis/{colis.pk}/', cellule(contexte, colis, 'numero_serie', True))


class Jointures(Demo):
    def test_chemins_a_joindre(self):
        from compta.models import LigneFactureClient
        from core.crud import chemins_a_joindre
        from production.ecrans import LesColis
        self.assertEqual(chemins_a_joindre(Colis, LesColis.colonnes), ['of', 'article', 'entrepot', 'equivalent'])
        self.assertEqual(chemins_a_joindre(LigneFactureClient, ('facture', 'facture__client', 'montant')), ['facture__client'])
        self.assertEqual(chemins_a_joindre(Colis, ('eudr', 'poids')), [])

    def test_les_cles_etrangeres_ne_coutent_plus_une_requete_par_ligne(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from achats.models import CommandeAchat
        from core.crud import REGISTRE

        def compter():
            with CaptureQueriesContext(connection) as q:
                self.assertEqual(self.client.get('/e/commandes-achat/').status_code, 200)
            return len(q)
        colonnes = ('numero', 'date', 'fournisseur', 'demande', 'entrepot', 'devise', 'statut')
        with mock.patch.object(REGISTRE['commandes-achat'], 'colonnes', colonnes):
            avant = compter()
            modele = CommandeAchat.objects.exclude(demande=None).first()
            for _ in range(4):
                CommandeAchat.objects.create(fournisseur=modele.fournisseur, date=modele.date, entrepot=modele.entrepot,
                                             demande=modele.demande)
            self.assertEqual(compter(), avant)
