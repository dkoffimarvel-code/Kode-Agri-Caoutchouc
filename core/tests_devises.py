"""Tests du lot 6a (M6-1) : référentiel des devises, devise de tenue de la société, affichage et installation dans sa
devise."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from core.lettres import en_lettres
from core.models import (Compte, CompteTresorerie, Devise, Societe, Tiers, arrondi, charger_devises, code_devise_societe,
                         completer_referentiel, devise_societe, ecrire, en_devise_societe, est_locale, montant_affiche,
                         parametres_en_cache)

D = Decimal


def passer_en(code):
    """Enregistre la devise de tenue de la société (la fiche Identité est créée au besoin)."""
    societe = Societe.courante()
    societe.devise_id = code
    societe.save()


def ouvrir_la_comptabilite():
    """Une première écriture, le 5 janvier 2026 : la devise de tenue se verrouille."""
    ecrire('OD', date(2026, 1, 5), 'Ouverture', [('521', None, 1000, 0), ('4081', None, 0, 1000)])


class Referentiel(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_les_devises_courantes_sont_chargees(self):
        codes = set(Devise.objects.values_list('code', flat=True))
        self.assertTrue({'XOF', 'XAF', 'EUR', 'USD', 'GBP', 'CHF', 'CAD', 'JPY', 'CNY', 'GHS', 'NGN', 'MAD', 'ZAR'} <= codes)
        xof, eur, jpy = (Devise.objects.get(code=c) for c in ('XOF', 'EUR', 'JPY'))
        self.assertEqual((xof.symbole, xof.decimales, eur.decimales, jpy.decimales, str(eur)), ('FCFA', 0, 2, 0, 'EUR — Euro'))

    def test_un_code_de_devise_est_controle(self):
        with self.assertRaises(ValidationError) as e:
            Tiers(type='CLIENT', nom='Client', devise='ZZZ').clean_fields()
        self.assertEqual(e.exception.message_dict['devise'],
                         ['Devise inconnue : ZZZ. Ajoutez-la au référentiel des devises (Paramétrage).'])

    def test_le_referentiel_se_complete_des_codes_deja_utilises(self):
        Tiers.objects.create(type='CLIENT', nom='Client australien', devise='AUD')
        self.assertEqual(completer_referentiel(), ['AUD'])
        aud = Devise.objects.get(code='AUD')
        self.assertEqual((aud.libelle, aud.symbole, aud.decimales), ('AUD', 'AUD', 2))
        self.assertEqual((completer_referentiel(), charger_devises()), ([], 0))


class DeviseDeLaSociete(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_xof_par_defaut(self):
        self.assertEqual((devise_societe().code, code_devise_societe(), Societe.courante().devise_id), ('XOF',) * 3)

    def test_fonctions_en_xof(self):
        self.assertEqual((arrondi(D('1234.5')), arrondi(D('1234.49'))), (1235, 1234))
        self.assertEqual(en_devise_societe(D('1234.56'), D('655.957')), 809818)
        self.assertEqual(montant_affiche(D('1234567.4')), '1 234 567 FCFA')
        self.assertEqual(montant_affiche(D('45.73'), 'EUR'), '45,73 EUR')
        self.assertEqual((est_locale('XOF'), est_locale('EUR')), (True, False))

    def test_fonctions_en_euros(self):
        passer_en('EUR')
        self.assertEqual((arrondi(D('1234.565')), arrondi(D('1500.4'), 'JPY')), (D('1234.57'), 1500))
        self.assertEqual(en_devise_societe(D('65595.70'), D('0.00152449')), D('100.00'))
        self.assertEqual((montant_affiche(D('-6.54')), montant_affiche(D('1234'))), ('-6,54 €', '1 234 €'))
        self.assertEqual((est_locale('EUR'), est_locale('XOF')), (True, False))

    def test_la_devise_se_choisit_tant_que_la_comptabilite_est_vide(self):
        passer_en('EUR')
        self.assertEqual(set(CompteTresorerie.objects.exclude(code='BQ-USD').values_list('devise', flat=True)), {'EUR'})
        self.assertEqual(CompteTresorerie.objects.get(code='BQ-USD').devise, 'USD')
        self.assertEqual(Tiers.objects.get(nom__startswith='Fournisseur à désigner').devise, 'EUR')
        nouveau = CompteTresorerie.objects.create(code='CAISSE-2', libelle='Caisse 2', type='CAISSE',
                                                  compte=Compte.objects.get(numero='571'))
        self.assertEqual(nouveau.devise, 'EUR')

    def test_la_devise_se_verrouille_a_la_premiere_ecriture(self):
        ouvrir_la_comptabilite()
        message = 'La comptabilité est tenue en XOF depuis 05/01/2026 : la devise de tenue ne se change plus.'
        societe = Societe.courante()
        self.assertEqual(societe.verrou_devise(), message)
        societe.devise_id = 'EUR'
        with self.assertRaises(ValidationError) as e:
            societe.full_clean()
        self.assertEqual(e.exception.message_dict['devise'], [message])
        with self.assertRaises(ValidationError):
            societe.save()
        self.assertEqual(Societe.objects.get().devise_id, 'XOF')

    def test_les_decimales_de_la_devise_de_tenue_se_figent(self):
        ouvrir_la_comptabilite()
        xof = Devise.objects.get(code='XOF')
        xof.decimales = 2
        with self.assertRaises(ValidationError) as e:
            xof.full_clean()
        self.assertEqual(e.exception.message_dict['decimales'],
                         ['Les décimales de la devise de tenue ne se changent plus : la comptabilité est ouverte.'])

    def test_le_cache_suit_le_changement_de_devise(self):
        Societe.courante()                                   # l'installation de base ne crée pas la fiche Identité
        with parametres_en_cache():
            with self.assertNumQueries(1):
                devise_societe(), devise_societe()
            passer_en('EUR')
            self.assertEqual(devise_societe().code, 'EUR')
        self.assertEqual(devise_societe().code, 'EUR')


class Lettres(TestCase):
    def test_en_lettres_lit_le_referentiel(self):
        self.assertEqual(en_lettres(D('2000000'), 'XOF'), 'deux millions de francs CFA')
        self.assertEqual(en_lettres(D('1000000'), 'EUR'), "un million d'euros")
        self.assertEqual(en_lettres(D('1234.56'), 'EUR'), 'mille deux cent trente-quatre euros et cinquante-six centimes')
        self.assertEqual(en_lettres(D('1.01'), 'USD'), 'un dollar US et un cent')
        self.assertEqual(en_lettres(D('1500.4'), 'JPY'), 'mille cinq cents yens')
        self.assertEqual(en_lettres(D('1000')), 'mille francs CFA')
