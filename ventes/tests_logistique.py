"""Frais logistiques (corrections M5-1 à M5-3) : contrats logistiques, commandes d'appel, DUS et parafiscalité."""
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from achats.avenants import preparer_avenant
from achats.models import CommandeAchat, DossierImport
from achats.services import soumettre_commande, valider_commande
from compta.services import a_facturer
from core.ecrans import DG, LOG
from core.models import EcritureAnalytique, ErreurMetier, LigneEcriture, Parametre, Tiers, vider_cache_parametres
from ventes.contrats import clore_contrat, signer_contrat, tarif
from ventes.frais import Frais, commander_frais
from ventes.models import ContratLogistique, OrdreVoyage, SousContrat, TarifLogistique

J = timezone.localdate()


def _jours(n):
    return J + timedelta(days=n)


class Contrats(TestCase):
    """Le contrat d'un transporteur ou d'un transitaire, signé par la direction, porte sa grille de tarifs."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.kone = Tiers.objects.create(type='TRANSITAIRE', nom='Transports Test')
        cls.dg = User.objects.create_user('dg-test')
        cls.dg.groups.add(Group.objects.get(name=DG))
        cls.log = User.objects.create_user('log-test')
        cls.log.groups.add(Group.objects.get(name=LOG))

    def contrat(self, debut, fin, **tarifs):
        c = ContratLogistique.objects.create(prestataire=self.kone, objet='Transport export', date_debut=debut, date_fin=fin)
        for prestation, prix in tarifs.items():
            TarifLogistique.objects.create(contrat=c, prestation=prestation, prix_unitaire=prix)
        return c

    def test_la_direction_signe(self):
        c = self.contrat(J, _jours(364), VOYAGE_SIMPLE=140000)
        with self.assertRaisesMessage(ErreurMetier, 'revient à la direction générale'):
            signer_contrat(c, self.log)
        signer_contrat(c, self.dg)
        c.refresh_from_db()
        self.assertEqual((c.statut, c.signe_par, c.date_signature), ('SIGNE', self.dg, J))
        self.assertTrue(c.numero.startswith('CTL-'))

    def test_sans_tarif_pas_de_signature(self):
        with self.assertRaisesMessage(ErreurMetier, 'Saisissez au moins un tarif'):
            signer_contrat(self.contrat(J, _jours(30)), self.dg)

    def test_un_seul_contrat_signe_par_prestataire_a_une_date(self):
        a = self.contrat(J, _jours(364), VOYAGE_SIMPLE=140000)
        signer_contrat(a, self.dg)
        with self.assertRaisesMessage(ErreurMetier, a.numero):
            signer_contrat(self.contrat(_jours(100), _jours(500), VOYAGE_SIMPLE=1), self.dg)
        signer_contrat(self.contrat(_jours(365), _jours(700), VOYAGE_SIMPLE=1), self.dg)      # à la suite : accepté
        clore_contrat(a, self.log)
        signer_contrat(self.contrat(J, _jours(30), VOYAGE_SIMPLE=1), self.dg)                 # un contrat clos ne bloque plus

    def test_tarif_en_vigueur(self):
        c = self.contrat(J, _jours(364), VOYAGE_SIMPLE=140000)
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', J))                          # en préparation
        signer_contrat(c, self.dg)
        self.assertEqual(tarif(self.kone, 'VOYAGE_SIMPLE', _jours(10)), (c, 140000))
        self.assertIsNone(tarif(self.kone, 'TRANSIT', J))                                # prestation non tarifée
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', _jours(-1)))                 # avant le début
        clore_contrat(c, self.log)
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', J))

    def test_un_tarif_est_positif(self):
        with self.assertRaises(ValidationError):
            TarifLogistique(contrat=self.contrat(J, J), prestation='TRANSIT', prix_unitaire=0).full_clean()

    def test_ecran_des_contrats(self):
        c = self.contrat(J, _jours(30), TRANSIT=120000)
        self.client.force_login(self.log)
        self.assertEqual(self.client.get('/e/contrats-logistiques/').status_code, 200)
        self.client.force_login(self.dg)
        self.assertContains(self.client.get(f'/e/contrats-logistiques/{c.pk}/'), 'Signer')


class Demo(TestCase):
    """Le scénario de démonstration : un sous-contrat validé, un voyage, et les contrats signés du transporteur et du
    transitaire."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.j = timezone.localdate()
        self.sc, self.voyage = SousContrat.objects.get(), OrdreVoyage.objects.get()
        self.transporteur, self.transitaire = self.voyage.transporteur, self.sc.transitaire
        self.dg, self.achats, self.logistique = (User.objects.get(username=n) for n in ('dg', 'achats', 'logistique'))


class CommandesDAppel(Demo):
    """Trois cas selon le prix : tarif du contrat, prix à compléter, montant saisi (§ 5.5.1)."""

    def test_prestation_tarifee_validee_d_office(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, 'Voyage test')], voyage=self.voyage)
        contrat = ContratLogistique.objects.get(prestataire=self.transporteur)
        self.assertEqual((cmd.statut, cmd.contrat_logistique, cmd.fournisseur), ('SOLDEE', contrat, self.transporteur))
        ligne = cmd.lignes.get()
        self.assertEqual((ligne.article.code, ligne.quantite, ligne.prix_unitaire, ligne.precision),
                         ('LOG-VOYAGE-SIMPLE', 1, 150000, 'Voyage test'))
        r = cmd.receptions.get()
        self.assertEqual((r.type, r.statut, r.date), ('TRAVAUX', 'VALIDEE', self.j))
        debit = LigneEcriture.objects.get(ecriture__piece=r.numero, debit__gt=0)
        self.assertEqual((debit.compte.numero, debit.debit), ('6181', 150000))
        credit = LigneEcriture.objects.get(ecriture__piece=r.numero, credit__gt=0)
        self.assertEqual((credit.compte.numero, credit.tiers), ('4081', self.transporteur))
        a = EcritureAnalytique.objects.get(piece=r.numero)
        self.assertEqual((a.activite, a.usine.code, a.grade), ('MISE_A_FOB', 'U01', None))
        self.assertIn(r.lignes.get(), [x['lr'] for x in a_facturer(self.transporteur)[0]])

    def test_sous_contrat_impute_grade_et_usine(self):
        [cmd] = commander_frais(self.transitaire, self.j, [Frais('TRANSIT', 1, '1 conteneur')], sous_contrat=self.sc)
        a = EcritureAnalytique.objects.get(piece=cmd.receptions.get().numero)
        self.assertEqual((a.activite, a.grade.code, a.usine.code), ('MISE_A_FOB', 'TSR10', 'U01'))

    def test_sans_contrat_commande_a_completer(self):
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.assertEqual((cmd.statut, cmd.lignes.get().prix_unitaire, cmd.contrat_logistique), ('BROUILLON', 0, None))
        with self.assertRaisesMessage(ErreurMetier, 'Prix à compléter : LOG-VOYAGE-SIMPLE'):
            soumettre_commande(cmd, self.achats)
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        cmd.refresh_from_db()
        r = cmd.receptions.get()
        self.assertEqual((cmd.statut, r.statut, r.date), ('SOLDEE', 'VALIDEE', self.j))

    def test_montant_saisi_soumis_a_la_dg(self):
        cmds = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, ''),
                                                           Frais('IMMOBILISATION', 1, 'Attente au parc', 40000)],
                               voyage=self.voyage)
        self.assertEqual(sorted(c.statut for c in cmds), ['SOLDEE', 'SOUMISE'])
        soumise = next(c for c in cmds if c.statut == 'SOUMISE')
        ligne = soumise.lignes.get()
        self.assertEqual((ligne.article.code, ligne.prix_unitaire, ligne.precision), ('LOG-IMMOBILISATION', 40000, 'Attente au parc'))
        valider_commande(soumise, self.dg)
        self.assertEqual(soumise.receptions.get().statut, 'VALIDEE')

    def test_reception_datee_de_l_evenement(self):
        ContratLogistique.objects.update(statut='CLOS')
        passe = self.j - timedelta(days=5)
        [cmd] = commander_frais(self.transporteur, passe, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        self.assertEqual(cmd.receptions.get().date, passe)

    def test_reception_datee_du_jour_si_la_periode_est_verrouillee(self):
        ContratLogistique.objects.update(statut='CLOS')
        passe = self.j - timedelta(days=40)
        [cmd] = commander_frais(self.transporteur, passe, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur=str(self.j - timedelta(days=30)))
        vider_cache_parametres()
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        self.assertEqual(cmd.receptions.get().date, self.j)

    def test_pas_d_avenant_sur_une_commande_logistique(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        CommandeAchat.objects.filter(pk=cmd.pk).update(statut='VALIDEE')
        cmd.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'se gère depuis la logistique (module 5)'):
            preparer_avenant(cmd, self.achats, {'motif': 'Erreur de tarif'})

    def test_prestataire_etranger_sans_dossier_d_import(self):
        Tiers.objects.filter(pk=self.transporteur.pk).update(etranger=True)
        self.transporteur.refresh_from_db()
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.assertFalse(DossierImport.objects.filter(commande=cmd).exists())
        self.assertEqual(cmd.statut, 'SOLDEE')

    def test_un_transitaire_se_commande(self):
        self.client.force_login(self.achats)
        self.assertContains(self.client.get(reverse('creer', args=['commandes-achat'])), self.transitaire.nom)
