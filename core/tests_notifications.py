"""Notifications par courriel, comme dans les ERP du marché.

- une décision arrive dans les tâches d'un utilisateur : il reçoit un courriel (relevé périodique de la commande
  « notifier ») ;
- une alerte apparaît (gestion, détention des conteneurs, résultats du laboratoire) : les rôles concernés la reçoivent
  une fois ;
- chaque matin, un récapitulatif de ce qui reste à traiter ;
- une décision est prise sur un document soumis : son demandeur en est informé ;
- les courriels passent par une file d'envoi journalisée, avec reprise après un échec ; chacun règle ses notifications.
"""
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from achats.models import DemandeAchat
from core import notifications as n
from core import taches as t
from core.ecrans import ACHATS, ADMIN, CDG, COLLECTE, COMPTA, DG, LABO, LOG, PROD
from core.models import Courriel, Entrepot, ProfilNotification, Tiers
from planteurs.models import Avance, TypeAvance


def utilisateur(nom, *roles, email=True):
    u = User.objects.create_user(nom, email=f'{nom}@kode.test' if email else '', password='x', first_name=nom.capitalize())
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def heure(jour, h, m=0):
    return timezone.make_aware(datetime(2026, 3, jour, h, m))


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.planteur = Tiers.objects.create(type='PLANTEUR', nom='Planteur Koffi', rib='CI001')
        cls.type_avance = TypeAvance.objects.create(code='P', libelle='Préfinancement', nature='NUMERAIRE', taux=30)

    def avance(self, statut='SOUMISE'):
        a = Avance.objects.create(tiers=self.planteur, type=self.type_avance, date=date(2026, 3, 2), montant=50000)
        Avance.objects.filter(pk=a.pk).update(statut=statut)
        a.refresh_from_db()
        return a


@override_settings(KODE_URL='https://erp.kode.test')
class DecisionsAPrendre(Base):
    def setUp(self):
        self.dg, self.collecte = utilisateur('awa', DG), utilisateur('yao', COLLECTE)

    def test_le_premier_passage_retient_l_etat_sans_rien_envoyer(self):
        self.avance()
        n.notifier(heure(2, 6))
        self.assertEqual(mail.outbox, [])

    def test_une_nouvelle_decision_est_signalee_a_qui_peut_la_prendre_et_une_seule_fois(self):
        n.notifier(heure(2, 6))
        self.avance()
        n.notifier(heure(2, 6, 15))
        self.assertEqual([m.to for m in mail.outbox], [['awa@kode.test']])
        courriel = mail.outbox[0]
        self.assertEqual(courriel.subject, '[KODE] Une nouvelle décision à prendre')
        self.assertIn('Avances en attente d\'approbation : 1 (+1)', courriel.body)
        self.assertIn('https://erp.kode.test/e/avances/?statut=SOUMISE', courriel.body)
        self.assertIn('Bonjour Awa', courriel.body)
        n.notifier(heure(2, 6, 30))
        self.assertEqual(len(mail.outbox), 1)
        self.avance()
        n.notifier(heure(2, 6, 45))
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Avances en attente d\'approbation : 2 (+1)', mail.outbox[1].body)
        self.avance(), self.avance()
        n.notifier(heure(2, 6, 50))
        self.assertEqual(mail.outbox[2].subject, '[KODE] 2 nouvelles décisions à prendre')
        self.assertIn('Avances en attente d\'approbation : 4 (+2)', mail.outbox[2].body)

    def test_le_nom_affiche_est_le_prenom_sinon_l_identifiant(self):
        self.dg.last_name = 'Koné'
        self.dg.save()
        anonyme = User.objects.create_user('kouassi', email='kouassi@kode.test')
        anonyme.groups.add(Group.objects.get(name=DG))
        n.notifier(heure(2, 6))
        self.avance()
        n.notifier(heure(2, 6, 15))
        corps = {m.to[0]: m.body for m in mail.outbox}
        self.assertIn('Bonjour Awa,', corps['awa@kode.test'])
        self.assertIn('Bonjour kouassi,', corps['kouassi@kode.test'])

    def test_une_decision_traitee_puis_une_nouvelle_est_de_nouveau_signalee(self):
        n.notifier(heure(2, 6))
        a = self.avance()
        n.notifier(heure(2, 6, 15))
        Avance.objects.filter(pk=a.pk).update(statut='APPROUVEE')
        n.notifier(heure(2, 6, 30))
        self.avance()
        n.notifier(heure(2, 6, 45))
        self.assertEqual(len(mail.outbox), 2)

    def test_desabonne_inactif_ou_sans_adresse_ne_recoit_rien(self):
        ProfilNotification.objects.update_or_create(utilisateur=self.dg, defaults={'decisions': False})
        utilisateur('kone', DG, email=False)
        parti = utilisateur('parti', DG)
        parti.is_active = False
        parti.save()
        n.notifier(heure(2, 6))
        self.avance()
        n.notifier(heure(2, 6, 15))
        self.assertEqual(mail.outbox, [])
        self.assertFalse(ProfilNotification.objects.filter(utilisateur__username__in=('kone', 'parti')).exists())

    def test_le_recapitulatif_part_une_fois_par_jour_a_l_heure_dite(self):
        self.avance()
        n.notifier(heure(2, 6))
        self.assertEqual(mail.outbox, [])
        n.notifier(heure(2, 7, 5))
        self.assertEqual([m.to for m in mail.outbox], [['awa@kode.test']])
        self.assertIn('Récapitulatif', mail.outbox[0].subject)
        self.assertIn('Avances en attente d\'approbation : 1', mail.outbox[0].body)
        n.notifier(heure(2, 12))
        self.assertEqual(len(mail.outbox), 1)
        n.notifier(heure(3, 7, 5))
        self.assertEqual(len(mail.outbox), 2)

    def test_l_heure_du_recapitulatif_se_parametre(self):
        from core.models import Parametre
        n.param_texte('HEURE_RECAPITULATIF')
        Parametre.objects.filter(cle='HEURE_RECAPITULATIF').update(valeur='9')
        self.avance()
        n.notifier(heure(2, 8, 30))
        self.assertEqual(mail.outbox, [])
        n.notifier(heure(2, 9, 5))
        self.assertEqual(len(mail.outbox), 1)

    def test_rien_a_traiter_ni_alerte_pas_de_recapitulatif(self):
        # Sur une base vide, la direction a déjà une alerte réelle (trésorerie prévisionnelle sous le seuil) : on l'écarte.
        with mock.patch('gestion.services.alertes', return_value=[]):
            n.notifier(heure(2, 7, 5))
        self.assertEqual(mail.outbox, [])

    def test_recapitulatif_desactive(self):
        ProfilNotification.objects.update_or_create(utilisateur=self.dg, defaults={'recapitulatif': False})
        self.avance()
        n.notifier(heure(2, 7, 5))
        self.assertEqual(mail.outbox, [])


class Alertes(Base):
    ALERTE = {'code': 'TRESORERIE_PREVUE', 'message': 'Trésorerie prévisionnelle sous le seuil de sécurité.',
              'url': 'gestion-tresorerie'}

    def notifier(self, moment, alertes):
        with mock.patch('gestion.services.alertes', return_value=alertes):
            n.notifier(moment)

    def test_une_alerte_de_gestion_est_signalee_une_fois_aux_responsables(self):
        utilisateur('cdg', CDG), utilisateur('yao', COLLECTE)
        self.notifier(heure(2, 6), [])
        self.notifier(heure(2, 6, 15), [self.ALERTE])
        self.notifier(heure(2, 6, 30), [self.ALERTE])
        self.assertEqual([m.to for m in mail.outbox], [['cdg@kode.test']])
        self.assertEqual(mail.outbox[0].subject, '[KODE] Nouvelle alerte')
        self.assertIn('Une nouvelle alerte vous concerne', mail.outbox[0].body)
        self.assertIn('Trésorerie prévisionnelle sous le seuil de sécurité.', mail.outbox[0].body)
        self.assertIn('/gestion/tresorerie/', mail.outbox[0].body)
        # Levée puis réapparue, elle est signalée de nouveau.
        self.notifier(heure(2, 6, 45), [])
        self.notifier(heure(2, 6, 50), [self.ALERTE])
        self.assertEqual(len(mail.outbox), 2)

    def test_les_alertes_desactivees_ne_partent_pas(self):
        cdg = utilisateur('cdg', CDG)
        ProfilNotification.objects.update_or_create(utilisateur=cdg, defaults={'alertes': False})
        self.notifier(heure(2, 6), [])
        self.notifier(heure(2, 6, 15), [self.ALERTE])
        self.assertEqual(mail.outbox, [])

    def test_la_detention_des_conteneurs_va_a_la_logistique(self):
        utilisateur('ali', LOG), utilisateur('ama', COMPTA)

        class Conteneur:
            pk, armateur, voyage = 7, 'MSC', SimpleNamespace(pk=3)

            def __str__(self):
                return 'MSKU1234567'

        detention = [{'conteneur': Conteneur(), 'limite': date(2026, 3, 1), 'jours': -1}]
        with mock.patch('ventes.services.alertes_detention', return_value=[]):
            self.notifier(heure(2, 6), [])
        with mock.patch('ventes.services.alertes_detention', return_value=detention):
            self.notifier(heure(2, 6, 15), [])
            self.notifier(heure(2, 6, 30), [])
        self.assertEqual([m.to for m in mail.outbox], [['ali@kode.test']])
        self.assertIn('MSKU1234567', mail.outbox[0].body)
        self.assertIn('dépassée depuis le 01/03/2026', mail.outbox[0].body)

    def test_les_resultats_du_laboratoire_vont_a_la_production(self):
        prod, labo = utilisateur('koffi', PROD), utilisateur('mariam', LABO)
        controle = SimpleNamespace(pk=5, panier='Panier 12 — séchoir 1', p0=42, pri=75)
        with mock.patch('production.services.notifications_production', return_value=[controle]):
            cache = {}
            pour_la_production, pour_le_labo = t.alertes(prod, cache), t.alertes(labo, cache)
            self.assertEqual(t.alertes(prod, cache), pour_la_production)        # le relevé suivant reprend le cache
        self.assertEqual([a['cle'] for a in pour_la_production], ['LABO-5'])
        self.assertIn('Panier 12 — séchoir 1 : P0 42, PRI 75', pour_la_production[0]['message'])
        self.assertEqual(pour_le_labo, [])

    def test_l_alerte_de_detention_distingue_l_echeance_et_mene_au_voyage(self):
        logistique = utilisateur('ali', LOG)

        class Conteneur:
            pk, armateur = 7, 'MSC'

            def __init__(self, voyage):
                self.voyage = voyage

            def __str__(self):
                return 'MSKU1234567'

        detention = [{'conteneur': Conteneur(SimpleNamespace(pk=3)), 'limite': date(2026, 3, 2), 'jours': 0},
                     {'conteneur': Conteneur(None), 'limite': date(2026, 3, 1), 'jours': -1}]
        with mock.patch('ventes.services.alertes_detention', return_value=detention):
            proche, depassee = t.alertes(logistique)
        self.assertEqual((proche['cle'], proche['url']), ('DETENTION-7-PROCHE', '/e/voyages/3/'))
        self.assertIn('franchise de détention expire le 02/03/2026', proche['message'])
        self.assertEqual((depassee['cle'], depassee['url']), ('DETENTION-7-DEPASSEE', '/'))

    def test_le_recapitulatif_reprend_les_alertes_en_cours(self):
        utilisateur('cdg', CDG)
        self.notifier(heure(2, 7, 5), [self.ALERTE])
        recapitulatifs = [m for m in mail.outbox if 'Récapitulatif' in m.subject]
        self.assertEqual(len(recapitulatifs), 1)
        self.assertIn('Trésorerie prévisionnelle sous le seuil de sécurité.', recapitulatifs[0].body)

    def test_le_recapitulatif_separe_taches_et_alertes(self):
        utilisateur('awa', DG)
        self.avance()
        self.notifier(heure(2, 7, 5), [self.ALERTE, dict(self.ALERTE, code='NON_IMPUTEES', message='Lignes non imputées.')])
        corps = mail.outbox[0].body
        self.assertIn('?statut=SOUMISE\n\nAlertes en cours :\n\n- Trésorerie', corps)
        self.assertNotIn('\n\n\n', corps)

    def test_plusieurs_alertes_nouvelles(self):
        utilisateur('cdg', CDG)
        self.notifier(heure(2, 6), [])
        self.notifier(heure(2, 6, 15), [self.ALERTE, dict(self.ALERTE, code='NON_IMPUTEES', message='Lignes non imputées.')])
        self.assertEqual(mail.outbox[0].subject, '[KODE] 2 nouvelles alertes')
        self.assertIn('De nouvelles alertes vous concernent', mail.outbox[0].body)


@override_settings(KODE_URL='https://erp.kode.test')
class DecisionsRendues(Base):
    def setUp(self):
        self.dg, self.collecte = utilisateur('awa', DG), utilisateur('yao', COLLECTE)

    def agir(self, user, chemin, donnees=None):
        self.client.force_login(user)
        return self.client.post(chemin, donnees or {})

    def test_le_demandeur_est_prevenu_de_la_decision(self):
        a = self.avance('BROUILLON')
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        autre, collegue = self.avance('BROUILLON'), utilisateur('fatou', COLLECTE)      # plus récent que celui décidé
        self.agir(collegue, f'/e/avances/{autre.pk}/action/soumettre/')    # un autre document, un autre soumetteur
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        a.refresh_from_db()
        self.assertEqual(a.statut, 'APPROUVEE')
        n.envoyer_file()
        self.assertEqual([m.to for m in mail.outbox], [['yao@kode.test']])
        courriel = mail.outbox[0]
        self.assertIn(a.numero, courriel.subject)
        self.assertIn('Approuver', courriel.body)
        self.assertIn('Statut : Approuvée', courriel.body)
        self.assertIn('Awa', courriel.body)
        self.assertIn(f'https://erp.kode.test/e/avances/{a.pk}/', courriel.body)

    def test_le_motif_d_un_refus_est_transmis_au_demandeur_de_l_achat(self):
        demandeur, acheteur = utilisateur('fanta'), utilisateur('moussa', ACHATS)
        da = DemandeAchat.objects.create(demandeur=demandeur, objet='Roulements du séchoir', date=date(2026, 3, 2),
                                         entrepot=Entrepot.objects.first())
        DemandeAchat.objects.filter(pk=da.pk).update(statut='SOUMISE')
        self.agir(acheteur, f'/e/demandes-achat/{da.pk}/action/refuser/', {'motif': 'Stock suffisant au magasin'})
        n.envoyer_file()
        self.assertEqual([m.to for m in mail.outbox], [['fanta@kode.test']])
        self.assertIn('Refuser', mail.outbox[0].body)
        self.assertIn('Stock suffisant au magasin', mail.outbox[0].body)

    def test_une_soumission_d_un_autre_genre_de_document_ne_compte_pas(self):
        from core.models import Soumission
        a = self.avance('BROUILLON')
        etranger = utilisateur('moussa', ACHATS)
        Soumission.objects.create(objet_type='achats.demandeachat', objet_id=str(a.pk), utilisateur=etranger)
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        n.envoyer_file()
        self.assertEqual([m.to for m in mail.outbox], [['yao@kode.test']])

    def test_celui_qui_decide_n_est_pas_prevenu_de_sa_propre_decision(self):
        a = self.avance('BROUILLON')
        self.agir(self.dg, f'/e/avances/{a.pk}/action/soumettre/')
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        n.envoyer_file()
        self.assertEqual(mail.outbox, [])

    def test_une_action_qui_echoue_ne_previent_personne(self):
        a = self.avance('BROUILLON')
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        Avance.objects.filter(pk=a.pk).update(statut='APPROUVEE')
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        n.envoyer_file()
        self.assertEqual(mail.outbox, [])

    def test_un_demandeur_parti_n_est_plus_prevenu(self):
        a = self.avance('BROUILLON')
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        self.collecte.is_active = False
        self.collecte.save()
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        self.assertFalse(Courriel.objects.exists())

    def test_une_notification_en_echec_ne_fait_pas_echouer_l_operation(self):
        a = self.avance('BROUILLON')
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        with mock.patch('core.notifications.informer_demandeurs', side_effect=RuntimeError('panne')), \
                self.assertLogs('kode.notifications', 'ERROR'):
            self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        a.refresh_from_db()
        self.assertEqual(a.statut, 'APPROUVEE')

    def test_le_suivi_se_desactive(self):
        ProfilNotification.objects.update_or_create(utilisateur=self.collecte, defaults={'suivi': False})
        a = self.avance('BROUILLON')
        self.agir(self.collecte, f'/e/avances/{a.pk}/action/soumettre/')
        self.agir(self.dg, f'/e/avances/{a.pk}/action/approuver/')
        n.envoyer_file()
        self.assertEqual(mail.outbox, [])


class FileDEnvoi(Base):
    def setUp(self):
        self.dg = utilisateur('awa', DG)

    def test_un_echec_est_retente_puis_abandonne_apres_cinq_essais(self):
        n.mettre_en_file(self.dg, 'AUTRE', 'Essai', 'Corps du message')
        with mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('serveur injoignable')), \
                self.assertLogs('kode.notifications', 'WARNING'):
            self.assertEqual(n.envoyer_file(), (0, 1))
        c = Courriel.objects.get()
        self.assertEqual((c.statut, c.tentatives), ('ECHEC', 1))
        self.assertIn('serveur injoignable', c.erreur)
        self.assertEqual(n.envoyer_file(), (1, 0))
        c.refresh_from_db()
        self.assertEqual((c.statut, c.tentatives), ('ENVOYE', 2))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIsNotNone(c.envoye_le)
        n.mettre_en_file(self.dg, 'AUTRE', 'Essai 2', 'Corps')
        with mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('panne')):
            for _ in range(7):
                n.envoyer_file()
        self.assertEqual(Courriel.objects.get(sujet__endswith='Essai 2').tentatives, n.ESSAIS_MAX)

    def test_l_expediteur_et_le_sujet(self):
        n.mettre_en_file(self.dg, 'AUTRE', 'Essai', 'Corps')
        n.envoyer_file()
        self.assertTrue(mail.outbox[0].subject.startswith('[KODE] '))

    def test_la_commande_notifier_tourne(self):
        call_command('notifier', verbosity=0)


class Ecrans(Base):
    def test_chacun_regle_ses_notifications_et_s_envoie_un_essai(self):
        yao = utilisateur('yao', COLLECTE)
        self.client.force_login(yao)
        self.assertContains(self.client.get('/notifications/'), 'Mes notifications')
        self.client.post('/notifications/', {'email': 'yao.k@kode.test', 'decisions': 'on', 'alertes': 'on', 'suivi': 'on'})
        yao.refresh_from_db()
        profil = ProfilNotification.objects.get(utilisateur=yao)
        self.assertEqual(yao.email, 'yao.k@kode.test')
        self.assertEqual((profil.decisions, profil.alertes, profil.recapitulatif, profil.suivi), (True, True, False, True))
        page = self.client.post('/notifications/', {'essai': '1'}, follow=True)
        self.assertContains(page, 'Courriel d&#x27;essai envoyé à yao.k@kode.test.')
        self.assertEqual([m.to for m in mail.outbox], [['yao.k@kode.test']])
        self.assertContains(self.client.get('/notifications/'), 'Courriel d&#x27;essai')

    def test_une_adresse_invalide_est_refusee(self):
        yao = utilisateur('yao', COLLECTE)
        self.client.force_login(yao)
        self.client.post('/notifications/', {'email': 'pas-une-adresse'})
        yao.refresh_from_db()
        self.assertEqual(yao.email, 'yao@kode.test')

    def test_le_journal_des_courriels_est_reserve_a_l_administration(self):
        n.mettre_en_file(utilisateur('awa', DG), 'AUTRE', 'Essai', 'Corps')
        self.client.force_login(utilisateur('ama', COMPTA))
        self.assertIn(self.client.get('/e/courriels/').status_code, (403, 404))
        self.client.force_login(utilisateur('chef', ADMIN))
        self.assertContains(self.client.get('/e/courriels/'), 'Essai')

    def test_l_accueil_mene_aux_reglages(self):
        self.client.force_login(utilisateur('yao', COLLECTE))
        self.assertContains(self.client.get('/'), 'href="/notifications/"')
