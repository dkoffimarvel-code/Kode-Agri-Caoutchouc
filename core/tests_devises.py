"""Tests du lot 6a (M6-1) : référentiel des devises, devise de tenue de la société, affichage et installation dans sa
devise."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.template import Context, Template
from django.test import TestCase

from achats.models import CommandeAchat
from core.ecrans import ADMIN
from core.lettres import en_lettres
from core.models import (Compte, CompteTresorerie, Devise, Entrepot, Historique, Societe, Tiers, arrondi, charger_devises,
                         code_devise_societe, completer_referentiel, devise_societe, ecrire, en_devise_societe, est_locale,
                         montant_affiche, parametres_en_cache)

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

    def test_la_devise_ne_change_plus_des_qu_un_document_est_saisi(self):
        """Une commande en XOF passerait en devise étrangère au cours 1, une commande en dollars garderait un cours
        exprimé en XOF : le changement attend leur suppression (les tiers et les comptes de trésorerie, eux, suivent)."""
        fournisseur = Tiers.objects.get(nom__startswith='Fournisseur à désigner')
        en_francs, en_dollars = (CommandeAchat.objects.create(fournisseur=fournisseur, date=date(2026, 1, 5), devise=devise,
                                                              taux_change=cours, entrepot=Entrepot.objects.get(code='PORT'))
                                 for devise, cours in (('XOF', 1), ('USD', 605)))
        message = ("Des documents sont déjà saisis : Commandes d'achat ({}). Ils sont évalués en XOF (cours, "
                   "contre-valeurs, montants) : supprimez-les avant de changer la devise de tenue.")
        societe = Societe.courante()
        societe.devise_id = 'EUR'
        with self.assertRaises(ValidationError) as e:
            societe.full_clean()
        self.assertEqual(e.exception.message_dict.get('devise'), [message.format(2)])
        en_francs.delete()
        with self.assertRaises(ValidationError) as e:
            societe.save()
        self.assertEqual(e.exception.message_dict.get('devise'), [message.format(1)])
        fournisseur.refresh_from_db()
        self.assertEqual((Societe.objects.get().devise_id, fournisseur.devise), ('XOF', 'XOF'))
        en_dollars.delete()
        passer_en('EUR')
        self.assertEqual(Societe.objects.get().devise_id, 'EUR')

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


class Affichage(TestCase):
    def rendre(self, gabarit, **contexte):
        return Template('{% load kode %}' + gabarit).render(Context(contexte))

    def test_filtre_montant(self):
        self.assertEqual(self.rendre('{{ v|montant }}', v=D('1234567.5')), '1\u202f234\u202f568')
        self.assertEqual(self.rendre("{{ v|montant:'USD' }}", v=D('1234.5')), '1\u202f234,50')
        self.assertEqual(self.rendre('{{ v|montant }}', v=None), '—')
        passer_en('EUR')
        self.assertEqual(self.rendre('{{ v|montant }}', v=D('1234567.5')), '1\u202f234\u202f567,50')

    def test_filtre_taux(self):
        self.assertEqual(self.rendre('{{ v|taux }}', v=D('655.95700000')), '655,957')
        self.assertEqual(self.rendre('{{ v|taux }}', v=D('0.00152449')), '0,00152449')

    def test_en_lettres_dans_la_devise_de_tenue_par_defaut(self):
        passer_en('EUR')
        self.assertEqual(self.rendre('{{ v|en_lettres }}', v=D('1180')), 'mille cent quatre-vingts euros')

    def test_les_fiches_affichent_le_cours_sans_zeros_inutiles(self):
        from types import SimpleNamespace

        from django.contrib.auth.models import AnonymousUser
        offre = SimpleNamespace(taux_change=D('0.00152449'), total=D('655.957'))
        self.assertEqual(self.rendre("{% valeur o 'taux_change' %} · {% valeur o 'total' %}", o=offre,
                                     request=SimpleNamespace(user=AnonymousUser())), '0,00152449 · 655,96')


class Ecrans(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.admin = User.objects.create_user('admin', password='x')
        cls.admin.groups.add(Group.objects.get(name=ADMIN))

    def setUp(self):
        self.client.force_login(self.admin)

    def test_le_symbole_est_dans_le_contexte(self):
        self.assertEqual(self.client.get('/').context['devise_societe'].symbole, 'FCFA')
        passer_en('EUR')
        self.assertEqual(self.client.get('/').context['devise_societe'].symbole, '€')

    def test_le_referentiel_se_complete_a_l_ecran(self):
        champs = dict(libelle='Dollar australien', symbole='$ AU', decimales=2, unite='dollar australien',
                      unites='dollars australiens', sous_unite='cent', sous_unites='cents', apres_million='de')
        self.assertEqual(self.client.post('/e/devises/nouveau/', dict(champs, code='AUD')).status_code, 302)
        aud = Devise.objects.get(code='AUD')
        self.assertEqual((aud.libelle, aud.symbole, aud.decimales), ('Dollar australien', '$ AU', 2))
        reponse = self.client.post('/e/devises/nouveau/', dict(champs, code='aud'))
        self.assertContains(reponse, 'Trois lettres majuscules (code ISO).')
        self.assertEqual(list(Devise.objects.filter(code__iexact='aud').values_list('code', flat=True)), ['AUD'])
        fiche = self.client.get(f'/e/devises/{aud.pk}/modifier/').context['form']
        self.assertNotIn('code', fiche.fields)                  # le code se saisit à la création, il ne se change plus

    def identite(self, **valeurs):
        societe = Societe.courante()
        return societe, self.client.post(f'/e/societe/{societe.pk}/modifier/', dict(
            raison_sociale='Kode Agri Caoutchouc', pays='Côte d\'Ivoire', regime_imposition='RNI', **valeurs))

    def test_l_identite_propose_la_devise_de_tenue(self):
        societe = Societe.courante()
        champ = self.client.get(f'/e/societe/{societe.pk}/modifier/').context['form'].fields['devise']
        self.assertFalse(champ.disabled)
        societe, reponse = self.identite(devise='EUR')
        self.assertEqual(reponse.status_code, 302)
        self.assertEqual(Societe.objects.get().devise_id, 'EUR')

    def test_le_verrou_resiste_a_un_envoi_force(self):
        ouvrir_la_comptabilite()
        societe = Societe.courante()
        champ = self.client.get(f'/e/societe/{societe.pk}/modifier/').context['form'].fields['devise']
        self.assertTrue(champ.disabled)
        self.assertEqual(champ.help_text, societe.verrou_devise())
        societe, reponse = self.identite(devise='EUR')
        self.assertEqual(reponse.status_code, 302)
        self.assertEqual(Societe.objects.get().devise_id, 'XOF')

    def test_le_changement_de_devise_nomme_ce_qui_l_a_suivie(self):
        """Les comptes de trésorerie et les tiers de l'ancienne devise suivent la nouvelle ; l'écran et l'historique les
        nomment, pour qu'un aller-retour se voie : au retour, le compte en dollars suit aussi."""
        aller = ('Devise de tenue passée de XOF à USD. Passés en USD avec elle : comptes de trésorerie BQ-XOF, CAISSE, '
                 'MOMO ; tiers Fournisseur à désigner (demande d\'achat).')
        retour = ('Devise de tenue passée de USD à XOF. Passés en XOF avec elle : comptes de trésorerie BQ-USD, BQ-XOF, '
                  'CAISSE, MOMO ; tiers Fournisseur à désigner (demande d\'achat).')
        for devise, message in (('USD', aller), ('XOF', retour)):
            societe, reponse = self.identite(devise=devise)
            self.assertEqual(reponse.status_code, 302)
            self.assertIn(message, [str(m) for m in get_messages(reponse.wsgi_request)])
        self.assertEqual(list(Historique.objects.filter(action='Changement de devise').order_by('pk')
                              .values_list('detail', flat=True)), [aller, retour])

    def test_les_devises_se_choisissent_dans_le_referentiel(self):
        from core.crud import SelectDevise
        form = self.client.get('/e/clients/nouveau/').context['form']
        self.assertIsInstance(form.fields['devise'].widget, SelectDevise)
        self.assertIn('<option value="EUR"', str(form['devise']))
        self.assertIn('<option value="">—</option>', str(form['devise']))         # la devise d'un tiers est facultative

    def test_un_code_inconnu_reste_affiche_et_se_refuse(self):
        tiers = Tiers.objects.create(type='CLIENT', nom='Client australien', devise='AUD')
        form = self.client.get(f'/e/clients/{tiers.pk}/modifier/').context['form']
        self.assertIn('<option value="AUD" selected>', str(form['devise']))
        donnees = {nom: valeur for nom, valeur in form.initial.items() if nom in form.fields and valeur is not None}
        reponse = self.client.post(f'/e/clients/{tiers.pk}/modifier/', donnees)
        self.assertContains(reponse, 'Devise inconnue : AUD. Ajoutez-la au référentiel des devises (Paramétrage).')
        tiers.refresh_from_db()
        self.assertEqual(tiers.devise, 'AUD')


class Installation(TestCase):
    def test_une_installation_en_euros(self):
        passer_en('EUR')
        call_command('initialiser', verbosity=0)
        comptes = {c.code: (c.compte.numero, c.devise) for c in CompteTresorerie.objects.select_related('compte')}
        self.assertEqual(comptes, {'CAISSE': ('571', 'EUR'), 'BQ-EUR': ('521', 'EUR'), 'BQ-USD': ('5212', 'USD'),
                                   'MOMO': ('5215', 'EUR')})
        self.assertEqual(Tiers.objects.get(nom__startswith='Fournisseur à désigner').devise, 'EUR')
        call_command('initialiser', verbosity=0)
        self.assertEqual(CompteTresorerie.objects.count(), 4)
