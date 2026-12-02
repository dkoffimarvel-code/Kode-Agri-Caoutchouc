"""Libellés calculés : tenir() les ramène à la longueur de leur champ, coupés à une frontière de mot.

Un libellé qui reprend un nom de tiers peut dépasser son champ ; SQLite l'enregistre quand même, PostgreSQL le refuse.
"""
from datetime import date

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from core.models import Ecriture, ecrire, tenir


class Tenir(SimpleTestCase):
    def test_le_texte_est_coupe_a_une_frontiere_de_mot(self):
        texte = 'Vente locale — Semelles du Sud'                                 # 30 caractères
        for longueur, attendu in ((30, texte),                                   # il tient : entier
                                  (26, 'Vente locale — Semelles du'),            # « du » finit sur la limite : gardé
                                  (25, 'Vente locale — Semelles')):              # « du » serait coupé : retiré
            with self.subTest(longueur=longueur):
                self.assertEqual(tenir(texte, longueur), attendu)

    def test_un_mot_plus_long_que_la_limite_est_coupe_net(self):
        self.assertEqual(tenir('Haut-Sassandra', 4), 'Haut')

    def test_le_texte_coupe_ne_finit_pas_par_une_espace(self):
        self.assertEqual(tenir('Semelles  du Sud', 10), 'Semelles')             # double espace saisie dans un nom


class LibelleDEcriture(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_le_libelle_trop_long_est_coupe_a_la_longueur_du_champ(self):
        libelle = ("Prime d'assurance multirisque des séchoirs, des presses, des cribles et des magasins de stockage de "
                   "l'usine de Gagnoa pour toute la campagne 2026 révisée au 1er avril")      # 166 caractères
        e = ecrire('OD', date(2026, 3, 10), libelle, [('625', None, 1000, 0), ('521', None, 0, 1000)])
        enregistre = Ecriture.objects.get(pk=e.pk).libelle
        self.assertLessEqual(len(enregistre), 150)
        # « révisée » ne tient plus dans les 150 caractères : le libellé s'arrête au mot entier qui le précède.
        attendu = ("Prime d'assurance multirisque des séchoirs, des presses, des cribles et des magasins de stockage de "
                   "l'usine de Gagnoa pour toute la campagne 2026")
        self.assertEqual(enregistre, attendu)
