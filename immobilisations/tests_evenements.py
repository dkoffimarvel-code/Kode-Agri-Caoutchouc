"""Tests du lot 4 (module 3, § 5.3) : valeurs issues des événements d'une fiche et recalcul du plan, dépréciation,
réévaluation, unités d'œuvre, plusieurs factures, inventaire physique, import du parc et annulations."""
from datetime import date

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from immobilisations import services as s
from immobilisations.models import Immobilisation, SortieImmobilisation
from immobilisations.tests import Base


class Valeurs(Base):
    """§ 5.3.1 — les chiffres d'une fiche découlent de ses événements ; un événement recalcule le reste du plan."""

    def test_replanifier_sans_evenement_ne_change_rien(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.replanifier(i, date(2026, 4, 15)), 117)          # ramenée au 1er du mois
        e = list(i.echeances.order_by('date'))
        self.assertEqual([x.statut for x in e[:4]], ['COMPTABILISEE'] * 3 + ['PREVUE'])
        self.assertEqual({x.montant for x in e}, {100000})
        self.assertEqual((e[3].cumul, e[3].vnc, e[-1].date), (400000, 11600000, date(2035, 12, 31)))
        i.refresh_from_db()
        self.assertEqual((i.base_plan, i.date_effet_plan), (11700000, date(2026, 4, 1)))

    def test_replanifier_ne_recree_pas_un_mois_comptabilise(self):
        """Dotations passées jusqu'en mai ; un recalcul demandé au 1er avril repart de juin."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 5, 1))
        self.assertEqual(s.replanifier(i, date(2026, 4, 1)), 115)
        self.assertEqual(i.echeances.filter(date=date(2026, 4, 30)).count(), 1)
        i.refresh_from_db()
        self.assertEqual((i.base_plan, i.date_effet_plan), (11500000, date(2026, 6, 1)))

    def test_valeurs_de_la_fiche(self):
        i = self.en_service(amortissements_anterieurs=1200000, date_reprise=date(2026, 1, 1))
        s.comptabiliser_dotations(date(2026, 2, 1))                        # 2 × 90 000
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.depreciation(), i.vnc()),
                         (12000000, 1380000, 0, 10620000))
        annotee = Immobilisation.objects.avec_valeurs().get(pk=i.pk)
        with self.assertNumQueries(0):                                     # la liste lit les sommes annotées
            self.assertEqual((annotee.valeur_brute(), annotee.amortissements_cumules(), annotee.vnc()),
                             (12000000, 1380000, 10620000))

    def test_sortie_dans_un_mois_anterieur_au_recalcul(self):
        """Plan recalculé à partir d'avril, mars encore à comptabiliser : une sortie au 20 mars compte vingt jours de
        l'échéance de mars."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 2, 1))
        s.replanifier(i, date(2026, 4, 1))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 20), type='REBUT')
        self.assertEqual(sortie.apercu()['complement'], 66667)
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (266667, 11733333))

    def test_le_parc_ne_depend_pas_du_nombre_de_fiches(self):
        """Liste des fiches et page du parc : quatre fiches de plus, dotées, ne changent pas le nombre de requêtes."""
        self.client.force_login(User.objects.create_superuser('controle', 'controle@example.com', 'x'))
        pages = (reverse('liste', args=['immobilisations']), reverse('immobilisations-parc'))

        def requetes():
            nombres = []
            for adresse in pages:
                with CaptureQueriesContext(connection) as capture:
                    self.assertEqual(self.client.get(adresse).status_code, 200)
                nombres.append(len(capture))
            return nombres

        self.en_service()
        s.comptabiliser_dotations(date(2026, 1, 1))
        avant = requetes()
        for n in range(4):
            self.en_service(designation=f'Presse {n}', valeur=6000000)
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(requetes(), avant)
