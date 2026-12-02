"""Frais logistiques (corrections M5-1 à M5-3) : contrats logistiques, commandes d'appel, DUS et parafiscalité."""
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.ecrans import DG, LOG
from core.models import ErreurMetier, Tiers
from ventes.contrats import clore_contrat, signer_contrat, tarif
from ventes.models import ContratLogistique, TarifLogistique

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
