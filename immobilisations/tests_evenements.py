"""Tests du lot 4 (module 3, § 5.3) : valeurs issues des événements d'une fiche et recalcul du plan, dépréciation,
réévaluation, unités d'œuvre, plusieurs factures, inventaire physique, import du parc et annulations."""
from datetime import date, timedelta

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.ecrans import CDG, COMPTA
from django.db.models import Sum

from core.models import Ecriture, EcritureAnalytique, ErreurMetier, LigneEcriture, Parametre, Tiers
from immobilisations import services as s
from immobilisations.models import (DepreciationImmobilisation, Immobilisation, ReevaluationImmobilisation,
                                    SortieImmobilisation)
from immobilisations.tests import Base


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, f'{nom}@example.com', 'x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def lignes(ecriture):
    return sorted((l.compte.numero, l.debit, l.credit) for l in ecriture.lignes.all())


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


class Depreciations(Base):
    """§ 5.3.2 — dépréciation et reprise : écriture 6914 / 29x ou 29x / 7914, plan recalculé, sortie qui la solde."""

    def depreciation(self, i, montant, jour='2026-03-31', sens='DOTATION'):
        return DepreciationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour), sens=sens,
                                                         montant=montant, motif='Baisse de rendement')

    def deprecie(self):
        """Janvier à mars comptabilisés, puis 1 170 000 F de dépréciation au 31 mars : 90 000 F par mois dès avril."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        d = self.depreciation(i, 1170000)
        s.valider_depreciation(d)
        d.refresh_from_db()
        return i, d

    def test_dotation_6914_29x_avec_les_axes_et_plan_recalcule(self):
        i, d = self.deprecie()
        self.assertEqual(d.statut, 'VALIDEE')
        self.assertEqual(lignes(d.ecriture), [('2941', 0, 1170000), ('6914', 1170000, 0)])
        self.assertEqual((d.ecriture.journal.code, d.ecriture.piece, d.ecriture.date), ('OD', d.numero, date(2026, 3, 31)))
        a = EcritureAnalytique.objects.get(ligne__ecriture=d.ecriture)
        self.assertEqual((a.centre_cout.code, a.montant), ('PROD-U01', 1170000))
        self.assertEqual((i.depreciation(), i.vnc()), (1170000, 10530000))
        prevues = i.echeances.filter(statut='PREVUE').order_by('date')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}, prevues.first().date, prevues.last().date),
                         (117, {90000}, date(2026, 4, 30), date(2035, 12, 31)))
        self.assertEqual(Immobilisation.objects.avec_valeurs().get(pk=i.pk).depreciation(), 1170000)

    def test_reprise_7914_au_plus_le_solde(self):
        i, _ = self.deprecie()
        s.comptabiliser_dotations(date(2026, 4, 1))                       # avril : 90 000 F
        with self.assertRaisesMessage(ErreurMetier, 'solde'):
            s.valider_depreciation(self.depreciation(i, 1170001, '2026-04-30', 'REPRISE'))
        r = self.depreciation(i, 580000, '2026-04-30', 'REPRISE')
        s.valider_depreciation(r)
        r.refresh_from_db()
        self.assertEqual(lignes(r.ecriture), [('2941', 580000, 0), ('7914', 0, 580000)])
        self.assertEqual(EcritureAnalytique.objects.get(ligne__ecriture=r.ecriture).centre_cout.code, 'PROD-U01')
        self.assertEqual((i.depreciation(), i.vnc()), (590000, 11020000))
        self.assertEqual({e.montant for e in i.echeances.filter(statut='PREVUE')}, {95000})
        self.assertEqual(i.echeances.filter(statut='PREVUE').count(), 116)

    def test_les_dotations_anterieures_doivent_etre_comptabilisees(self):
        i = self.en_service()                                     # janvier à mars restent à comptabiliser
        with self.assertRaisesMessage(ErreurMetier, 'dotations'):
            s.valider_depreciation(self.depreciation(i, 100000))
        s.comptabiliser_dotations(date(2026, 2, 1))               # mars, daté du 31, reste dû au 31 mars
        with self.assertRaisesMessage(ErreurMetier, 'dotations'):
            s.valider_depreciation(self.depreciation(i, 100000))
        # Mars court encore au 15 : admise, au plus la valeur nette après la dotation de mars (11 700 000 F).
        with self.assertRaisesMessage(ErreurMetier, 'valeur nette'):
            s.valider_depreciation(self.depreciation(i, 11700001, '2026-03-15'))
        s.valider_depreciation(self.depreciation(i, 100000, '2026-03-15'))

    def test_controles(self):
        """Dotation au-delà de la valeur nette, montant nul, date future, période verrouillée, bien qui n'est pas en
        service : refusés, et rien n'est écrit."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))                       # valeur nette 11 700 000 F
        brouillon = self.immobilisation(designation='Presse')
        demain = (timezone.localdate() + timedelta(days=1)).isoformat()
        ecritures = Ecriture.objects.count()
        for document, message in ((self.depreciation(i, 11700001), 'valeur nette'), (self.depreciation(i, 0), 'positif'),
                                  (self.depreciation(i, 100000, demain), 'futur'),
                                  (self.depreciation(brouillon, 100000), 'en service')):
            with self.assertRaisesMessage(ErreurMetier, message):
                s.valider_depreciation(document)
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'valeur': '2026-03-31'})
        with self.assertRaisesMessage(ErreurMetier, 'verrouillée'):
            s.valider_depreciation(self.depreciation(i, 100000))
        self.assertEqual(Ecriture.objects.count(), ecritures)
        self.assertFalse(DepreciationImmobilisation.objects.filter(statut='VALIDEE').exists())
        self.assertEqual(i.echeances.filter(statut='PREVUE').count(), 117)

    def test_la_sortie_solde_la_depreciation(self):
        """Cession au 30/04/2026 à 10 000 000 F : valeur nette 10 440 000 F (12 000 000 − 390 000 − 1 170 000),
        moins-value 440 000 F ; l'écriture de sortie débite le 2941 de 1 170 000 F."""
        i, _ = self.deprecie()
        acheteur = Tiers.objects.create(type='CLIENT', nom='Repreneur de matériel', devise='XOF')
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), type='CESSION',
                                                     prix_cession=10000000, acquereur=acheteur)
        self.assertEqual(sortie.apercu(), {'complement': 90000, 'amortissements': 390000, 'vnc': 10440000,
                                           'resultat': -440000})
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc, sortie.resultat), (390000, 10440000, -440000))
        self.assertEqual(lignes(Ecriture.objects.get(piece=sortie.numero)),
                         [('2411', 0, 12000000), ('2841', 390000, 0), ('2941', 1170000, 0), ('812', 10440000, 0)])
        i.refresh_from_db()
        self.assertEqual((i.amortissements_cumules(), i.depreciation(), i.vnc()), (10830000, 1170000, 0))

    def test_la_sortie_ne_precede_pas_une_depreciation(self):
        i, _ = self.deprecie()
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 20), type='REBUT')
        with self.assertRaisesMessage(ErreurMetier, 'dépréciation'):
            s.valider_sortie(sortie)

    def test_initialiser_complete_le_compte_de_depreciation(self):
        i = self.en_service()
        Immobilisation.objects.filter(pk=i.pk).update(compte_depreciation=None)
        self.materiel.__class__.objects.filter(pk=self.materiel.pk).update(compte_depreciation=None)
        call_command('initialiser', verbosity=0)
        i.refresh_from_db()
        self.materiel.refresh_from_db()
        self.assertEqual((i.compte_depreciation.numero, self.materiel.compte_depreciation.numero), ('2941', '2941'))

    def test_ecran_de_saisie_et_droits(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.client.force_login(utilisateur('comptable', COMPTA))
        fiche = self.client.get(reverse('detail', args=['immobilisations', i.pk]))
        creer = reverse('creer', args=['depreciations-immobilisations']) + f'?immobilisation={i.pk}'
        self.assertContains(fiche, creer.replace('&', '&amp;'))
        self.assertEqual(self.client.get(creer).status_code, 200)
        reponse = self.client.post(reverse('creer', args=['depreciations-immobilisations']), {
            'immobilisation': i.pk, 'date': '2026-03-31', 'sens': 'DOTATION', 'montant': '1170000', 'motif': 'Expertise'})
        d = DepreciationImmobilisation.objects.get()
        self.assertRedirects(reponse, reverse('detail', args=['depreciations-immobilisations', d.pk]),
                             fetch_redirect_response=False)
        self.client.post(reverse('action', args=['depreciations-immobilisations', d.pk, 'valider']))
        d.refresh_from_db()
        self.assertEqual(d.statut, 'VALIDEE')
        self.client.force_login(utilisateur('controleur', CDG))
        self.assertEqual(self.client.get(reverse('detail', args=['depreciations-immobilisations', d.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse('action', args=['depreciations-immobilisations', d.pk, 'valider'])).status_code,
                         403)


class Reevaluations(Base):
    """§ 5.3.3 — réévaluation : amortissements éliminés, écart au 106, plan recalculé sur la valeur réévaluée."""

    def reevaluation(self, i, valeur, jour='2026-06-30', reference='Expertise CABEX 2026-114'):
        return ReevaluationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour),
                                                         valeur_reevaluee=valeur, reference=reference)

    def reevalue(self):
        """Janvier à juin comptabilisés (600 000 F), puis réévaluation à 13 110 000 F au 30 juin."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))
        r = self.reevaluation(i, 13110000)
        s.valider_reevaluation(r)
        r.refresh_from_db()
        return i, r

    def test_elimine_les_amortissements_et_porte_l_ecart_au_106(self):
        i, r = self.reevalue()
        self.assertEqual((r.statut, r.amortissements_elimines, r.ecart), ('VALIDEE', 600000, 1710000))
        self.assertEqual(lignes(r.ecriture), [('106', 0, 1710000), ('2411', 0, 600000), ('2411', 1710000, 0),
                                              ('2841', 600000, 0)])
        self.assertEqual((r.ecriture.journal.code, r.ecriture.piece, r.ecriture.date), ('OD', r.numero, date(2026, 6, 30)))
        self.assertFalse(EcritureAnalytique.objects.filter(ligne__ecriture=r.ecriture).exists())
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.vnc()), (13110000, 0, 13110000))
        prevues = i.echeances.filter(statut='PREVUE').order_by('date')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}, prevues.first().date, prevues.last().date),
                         (114, {115000}, date(2026, 7, 31), date(2035, 12, 31)))
        fiche = Immobilisation.objects.avec_valeurs().get(pk=i.pk)
        with self.assertNumQueries(0):
            self.assertEqual((fiche.valeur_brute(), fiche.amortissements_cumules(), fiche.vnc()), (13110000, 0, 13110000))

    def test_refusee_sous_la_valeur_nette_sans_reference_ou_avec_une_depreciation(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))                        # valeur nette 11 400 000 F
        ecritures = Ecriture.objects.count()
        with self.assertRaisesMessage(ErreurMetier, 'dépréciation'):         # une baisse passe par une dépréciation
            s.valider_reevaluation(self.reevaluation(i, 11400000))
        with self.assertRaisesMessage(ErreurMetier, 'expertise'):
            s.valider_reevaluation(self.reevaluation(i, 13110000, reference=' '))
        s.valider_depreciation(DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 30),
                                                                         montant=100000, motif='Panne'))
        with self.assertRaisesMessage(ErreurMetier, 'reprenez'):
            s.valider_reevaluation(self.reevaluation(i, 13110000))
        self.assertEqual(Ecriture.objects.count(), ecritures + 1)              # la seule dépréciation
        self.assertFalse(ReevaluationImmobilisation.objects.filter(statut='VALIDEE').exists())

    def test_un_evenement_ne_precede_ni_le_dernier_ni_un_mois_deja_dote(self):
        i, r = self.reevalue()
        avant = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 15), montant=1000, motif='Choc')
        with self.assertRaisesMessage(ErreurMetier, f'la réévaluation {r.numero}'):
            s.valider_depreciation(avant)
        s.comptabiliser_dotations(date(2026, 7, 1))                         # juillet : 115 000 F
        with self.assertRaisesMessage(ErreurMetier, 'comptabilisées jusqu\'au 31/07/2026'):
            s.valider_reevaluation(self.reevaluation(i, 14000000, '2026-06-30'))
        nouvelle = self.reevaluation(i, 14000000, '2026-07-31')
        s.valider_reevaluation(nouvelle)
        nouvelle.refresh_from_db()
        self.assertEqual((nouvelle.amortissements_elimines, nouvelle.ecart), (115000, 1005000))
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.vnc()), (14000000, 0, 14000000))

    def test_la_sortie_apres_reevaluation(self):
        """Mise au rebut au 31/07/2026 : 2411 crédité de 13 110 000, 2841 débité de 115 000, 812 de 12 995 000 ; le 106
        reste créditeur de 1 710 000."""
        i, r = self.reevalue()
        with self.assertRaisesMessage(ErreurMetier, f'la réévaluation {r.numero}'):
            s.valider_sortie(SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 20), type='REBUT'))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 7, 31), type='REBUT', motif='Incendie')
        s.valider_sortie(sortie)
        self.assertEqual(lignes(Ecriture.objects.get(piece=sortie.numero)),
                         [('2411', 0, 13110000), ('2841', 115000, 0), ('812', 12995000, 0)])
        solde = LigneEcriture.objects.filter(compte__numero='106').aggregate(c=Sum('credit'), d=Sum('debit'))
        self.assertEqual(solde['c'] - solde['d'], 1710000)

    def test_ecran_de_saisie(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))
        self.client.force_login(utilisateur('comptable', COMPTA))
        creer = reverse('creer', args=['reevaluations-immobilisations']) + f'?immobilisation={i.pk}'
        self.assertContains(self.client.get(reverse('detail', args=['immobilisations', i.pk])), creer.replace('&', '&amp;'))
        self.client.post(reverse('creer', args=['reevaluations-immobilisations']), {
            'immobilisation': i.pk, 'date': '2026-06-30', 'valeur_reevaluee': '13110000', 'reference': 'Expertise CABEX'})
        r = ReevaluationImmobilisation.objects.get()
        self.client.post(reverse('action', args=['reevaluations-immobilisations', r.pk, 'valider']))
        r.refresh_from_db()
        self.assertEqual(r.statut, 'VALIDEE')
        self.assertContains(self.client.get(reverse('detail', args=['immobilisations', i.pk])), r.numero)
