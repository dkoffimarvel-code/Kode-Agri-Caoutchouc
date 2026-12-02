"""Tests du lot 4 (module 3, § 5.3) : valeurs issues des événements d'une fiche et recalcul du plan, dépréciation,
réévaluation, unités d'œuvre, plusieurs factures, inventaire physique, import du parc et annulations."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.ecrans import CDG, COMPTA
from django.db.models import Sum

from compta import services as cs
from compta.models import FactureFournisseur, LigneFacture
from core.models import (CentreCout, Compte, Ecriture, EcritureAnalytique, ErreurMetier, LigneEcriture, Parametre, Tiers,
                         Usine)
from immobilisations import services as s
from immobilisations.models import (CategorieImmobilisation, DepreciationImmobilisation, Immobilisation,
                                    ReevaluationImmobilisation,
                                    SortieImmobilisation)
from immobilisations.tests import AidesFacture, Base, solde
from maintenance.models import Compteur, Equipement, Releve
from parc.models import Vehicule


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
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur')
        f = FactureFournisseur.objects.create(fournisseur=fournisseur, date=date(2026, 2, 10), reference='F-OPTIONS')
        for i in Immobilisation.objects.filter(designation__startswith='Presse '):
            LigneFacture.objects.create(facture=f, libelle=f'Option — {i.designation}', quantite=1, prix_unitaire=500000,
                                        categorie_immobilisation=self.materiel, immobilisation=i)
        cs.valider_facture(f)                                         # un complément de valeur sur chacune (§ 5.3.5)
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


class UnitesDOeuvre(Base):
    """§ 5.3.4 — amortissement par unités d'œuvre : chaque dotation suit les relevés du compteur du bien."""

    def unites(self, **champs):
        i = self.immobilisation(**{'methode': 'UNITES', 'unites_prevues': 10000, **champs})
        eq = Equipement.objects.create(code='SECH-T', designation='Séchoir test', usine=Usine.objects.get(code='U01'),
                                       centre_cout=i.centre_cout, immobilisation=i)
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        i.save()
        return i

    def relever(self, i, jour, valeur):
        Releve.objects.create(compteur=i.compteur, date=date.fromisoformat(jour), valeur=valeur)

    def en_marche(self):
        """Relevé de départ 1 000 h au 01/01/2026, puis 1 500 h fin janvier et 2 100 h fin février."""
        i = self.unites(releve_depart=1000)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.relever(i, '2026-01-31', 1500)
        self.relever(i, '2026-02-28', 2100)
        return i

    def test_la_mise_en_service_exige_le_releve_de_depart(self):
        i = self.unites()
        with self.assertRaisesMessage(ErreurMetier, 'Saisissez le relevé de départ du compteur au 01/01/2026'):
            s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.releve_depart = 1000
        i.save()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.assertEqual((i.compteur.releves.get().valeur, i.compteur.releves.get().date), (1000, date(2026, 1, 1)))
        self.assertFalse(i.echeances.exists())                      # pas d'échéancier calculé d'avance
        self.assertIsNone(i.taux())

    def test_le_releve_de_depart_est_celui_du_compteur(self):
        """Un relevé du compteur à la date de départ l'emporte sur la valeur saisie ; sans compteur, refus."""
        i = self.unites(releve_depart=900)
        self.relever(i, '2025-12-20', 950)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.refresh_from_db()
        self.assertEqual((i.releve_depart, i.compteur.releves.count()), (950, 1))
        sans = self.immobilisation(methode='UNITES', unites_prevues=5000, releve_depart=0, designation='Presse')
        with self.assertRaisesMessage(ErreurMetier, 'compteur'):
            s.mettre_en_service(sans, None, {'date': '2026-01-01'})
        with self.assertRaises(ValidationError) as e:
            self.immobilisation(methode='UNITES', designation='Sans unités').full_clean()
        self.assertIn('unites_prevues', e.exception.message_dict)
        m = self.materiel                                    # la durée n'est pas exigée en unités d'œuvre
        CategorieImmobilisation(code='ENGINS', libelle='Engins à l\'heure', methode='UNITES', duree=None,
                                compte_immobilisation=m.compte_immobilisation, compte_amortissement=m.compte_amortissement,
                                compte_dotation=m.compte_dotation).full_clean()

    def test_la_dotation_suit_les_unites_du_mois(self):
        i = self.en_marche()
        self.relever(i, '2026-01-15', 1200)                         # le dernier relevé du mois fait ses unités
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant', 'statut')),
                         [(date(2026, 1, 31), 600000, 'COMPTABILISEE'), (date(2026, 2, 28), 720000, 'COMPTABILISEE')])
        self.assertEqual(list(i.echeances.values_list('unites', 'cumul', 'vnc')),
                         [(500, 600000, 11400000), (600, 1320000, 10680000)])
        self.assertEqual(lignes(i.echeances.first().ecriture), [('2841', 0, 600000), ('6813', 600000, 0)])

    def test_sans_releve_pas_de_dotation_puis_rattrapage(self):
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.releves_manquants(date(2026, 3, 1)), [i])
        self.assertEqual(s.releves_manquants(date(2026, 2, 1)), [])
        self.assertEqual(i.echeances.count(), 2)
        u = utilisateur('compta', COMPTA)
        self.client.force_login(u)
        page = self.client.get(reverse('immobilisations-dotations') + '?mois=2026-03').content.decode()
        self.assertIn('Relevé manquant', page)
        self.assertIn(reverse('detail', args=['equipements', i.compteur.equipement_id]), page)
        self.relever(i, '2026-04-30', 3300)
        self.assertEqual([(l['immobilisation'], l['montant']) for l in s.apercu_dotations(date(2026, 4, 1))], [(i, 1440000)])
        self.assertEqual(i.echeances.count(), 2)                     # l'aperçu ne crée rien
        s.comptabiliser_dotations(date(2026, 4, 1))
        self.assertEqual(i.echeances.order_by('date').last().montant, 1440000)    # 10 680 000 × 1 200 ÷ 8 900

    def test_plafonnee_au_reste_a_amortir(self):
        """Relevé de 13 000 h fin mai, après avril : 9 240 000 F, toute la valeur nette ; il ne reste rien à amortir."""
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.relever(i, '2026-04-30', 3300)
        s.comptabiliser_dotations(date(2026, 4, 1))
        self.relever(i, '2026-05-31', 13000)
        s.comptabiliser_dotations(date(2026, 5, 1))
        self.assertEqual(i.echeances.order_by('date').last().montant, 9240000)
        self.assertEqual(i.vnc(), 0)
        self.relever(i, '2026-06-30', 14000)
        s.comptabiliser_dotations(date(2026, 6, 1))
        self.assertEqual((i.echeances.count(), s.releves_manquants(date(2026, 7, 1))), (4, []))

    def test_reprise_en_cours_de_vie(self):
        """Mise en service 2020, reprise au 01/01/2026 avec 4 000 000 F d'antérieurs, 8 000 h restantes, relevé de
        départ 20 000 h : 400 h en janvier donnent 400 000 F."""
        i = self.unites(unites_prevues=8000, releve_depart=20000, amortissements_anterieurs=4000000,
                        date_reprise=date(2026, 1, 1), date_acquisition=date(2020, 1, 1))
        s.mettre_en_service(i, None, {'date': '2020-01-01'})
        self.assertEqual(i.compteur.releves.get().date, date(2026, 1, 1))
        self.relever(i, '2026-01-31', 20400)
        s.comptabiliser_dotations(date(2026, 1, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant')), [(date(2026, 1, 31), 400000)])

    def test_la_sortie_utilise_les_releves_jusqu_a_sa_date(self):
        """Après février, relevé de 2 575 h le 15/03/2026 et cession ce jour-là : complément de 570 000 F ; un relevé
        postérieur à la sortie n'y compte pas."""
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.relever(i, '2026-03-15', 2575)
        self.relever(i, '2026-03-20', 2700)
        acheteur = Tiers.objects.create(type='CLIENT', nom='Repreneur de matériel', devise='XOF')
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 15), type='CESSION',
                                                     prix_cession=10000000, acquereur=acheteur)
        self.assertEqual((sortie.apercu()['complement'], sortie.apercu()['vnc']), (570000, 10110000))
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual(list(i.echeances.order_by('date').values_list('date', 'montant', 'unites', 'statut'))[-1],
                         (date(2026, 3, 15), 570000, 475, 'COMPTABILISEE'))
        self.assertEqual((sortie.amortissements, sortie.vnc), (1890000, 10110000))

    def test_compteur_d_un_autre_bien_refuse(self):
        """Le compteur d'un équipement relié à une autre fiche : ValidationError sur le compteur ; celui d'un véhicule
        relié à la fiche est admis."""
        autre = self.immobilisation(designation='Presse')
        eq = Equipement.objects.create(code='PRESSE', designation='Presse', usine=Usine.objects.get(code='U01'),
                                       centre_cout=autre.centre_cout, immobilisation=autre)
        i = self.unites()
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        with self.assertRaises(ValidationError) as e:
            i.full_clean()
        self.assertIn('compteur', e.exception.message_dict)
        centre = CentreCout.objects.create(code='VH-T', libelle='Camion test', type='INDIRECT')
        camion = Vehicule.objects.create(immatriculation='4521 JK 01', type='CAMION', categorie='COLLECTE',
                                         usine=Usine.objects.get(code='U01'), centre_cout=centre, immobilisation=i)
        i.compteur = camion.compteur_principal()
        i.full_clean()

    def test_le_formulaire_ne_propose_que_les_compteurs_du_bien(self):
        i = self.unites()
        autre = Equipement.objects.create(code='PRESSE', designation='Presse', usine=Usine.objects.get(code='U01'),
                                          centre_cout=i.centre_cout)
        etranger = Compteur.objects.create(equipement=autre, type='HEURES')
        self.client.force_login(utilisateur('compta', COMPTA))
        form = self.client.get(reverse('modifier', args=['immobilisations', i.pk])).context['form']
        self.assertEqual(list(form.fields['compteur'].queryset), [i.compteur])
        self.assertNotIn(etranger, form.fields['compteur'].queryset)

    def test_suivi_et_projection(self):
        """Relevés 1 000 h au 01/01 et 2 200 h au 01/03 : 1 200 h consommées sur 10 000, 600 h par mois en moyenne sur
        les douze mois qui précèdent le dernier relevé (mois de 30 jours, comme `plan.py`), 14,7 mois restants."""
        i = self.unites(releve_depart=1000)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.relever(i, '2026-03-01', 2200)
        suivi = s.suivi_unites(i)
        self.assertEqual((suivi['consommees'], suivi['prevues'], suivi['moyenne'], suivi['mois_restants']),
                         (1200, 10000, 600, Decimal('14.7')))
        self.assertEqual((suivi['comptabilise'], suivi['base_restante']), (0, 12000000))
        self.client.force_login(utilisateur('compta', COMPTA))
        page = self.client.get(reverse('detail', args=['immobilisations', i.pk])).content.decode()
        self.assertIn('Suivi des unités d\'œuvre', page)

    def test_une_dotation_due_sur_les_releves_est_signalee_au_controle_de_gestion(self):
        """Janvier et février relevés mais pas dotés : 1 320 000 F manquent au coût de revient le 15 mars."""
        from gestion import services as gs
        self.en_marche()
        alerte = lambda: next((a['message'] for a in gs.alertes(date(2026, 3, 15)) if a['code'] == 'DOTATIONS'), '')  # noqa: E731
        self.assertIn('1\u202f320\u202f000 FCFA de dotations', alerte())
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(alerte(), '')

    def test_la_moyenne_porte_sur_les_douze_mois_avant_le_dernier_releve(self):
        """Départ 1 000 h au 01/01/2025, 1 100 h au 01/03/2025, 5 000 h au 01/09/2025, 8 300 h au 01/03/2026 : la
        moyenne part du relevé du 01/03/2025, 360 jours avant le dernier — (8 300 − 1 100) ÷ 12 = 600 h par mois — et
        il reste 2 700 h, soit 4,5 mois."""
        i = self.unites(releve_depart=1000, date_acquisition=date(2025, 1, 1))
        s.mettre_en_service(i, None, {'date': '2025-01-01'})
        for jour, valeur in (('2025-03-01', 1100), ('2025-09-01', 5000), ('2026-03-01', 8300)):
            self.relever(i, jour, valeur)
        suivi = s.suivi_unites(i)
        self.assertEqual((suivi['consommees'], suivi['moyenne'], suivi['mois_restants']), (7300, 600, Decimal('4.5')))

    def test_depreciation_d_un_bien_en_unites_exige_ses_dotations_a_jour(self):
        """Janvier relevé mais pas doté : une dépréciation au 15/02/2026 est refusée ; après la dotation de janvier, admise."""
        i = self.en_marche()
        d = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 2, 15), sens='DOTATION',
                                                      montant=100000, motif='Panne')
        with self.assertRaisesMessage(ErreurMetier, 'restent à comptabiliser'):
            s.valider_depreciation(d)
        s.comptabiliser_dotations(date(2026, 1, 1))
        self.assertIn('les prochaines dotations suivront les relevés du compteur', s.valider_depreciation(d))
        d.refresh_from_db()
        self.assertEqual(d.statut, 'VALIDEE')


class FacturesMultiples(AidesFacture):
    """§ 5.3.5 — plusieurs lignes, de plusieurs factures, pour une fiche : sa valeur augmente tant qu'elle est à mettre en
    service ; en service, c'est un complément de valeur, et le plan est recalculé à partir de la date de la facture."""

    def batiments(self):
        return CategorieImmobilisation.objects.get(code='BATIMENTS')            # en cours 239, en service 231, 20 ans

    def test_deux_factures_sur_une_fiche_a_mettre_en_service(self):
        f1 = self.facture(self.presse())                                       # 8 000 000
        cs.valider_facture(f1)
        i = Immobilisation.objects.get()
        f2 = self.facture(self.presse(libelle='Installation de la presse', prix_unitaire=4000000, immobilisation=i))
        cs.valider_facture(f2)
        i.refresh_from_db()
        self.assertEqual((Immobilisation.objects.count(), i.valeur), (1, 12000000))
        self.assertEqual(sorted(i.lignes_facture.values_list('valeur_immobilisee', flat=True)), [4000000, 8000000])
        self.assertEqual((i.facture(), solde('2411'), i.complements.count()), (f1, 12000000, 0))
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual(set(i.echeances.values_list('montant', flat=True)), {100000})    # 12 000 000 F sur 10 ans

    def test_la_mise_en_service_vire_ce_que_les_factures_ont_porte_a_l_en_cours(self):
        """Fiche saisie à la main pour 6 000 000 F, puis une facture de travaux reçus au 2411 (3 000 000 F) et d'une
        toiture (2 000 000 F), toutes deux rattachées : elles vont au 239, l'en-cours de la fiche, et sa valeur passe à
        11 000 000 F, qui ne se modifie plus à la main ; la mise en service vire au 231 les seuls 5 000 000 F du 239."""
        i = self.immobilisation(designation='Magasin', categorie=self.batiments(), valeur=6000000)
        f = self.facturer(self.commande(3000000, self.bon()))
        f.lignes.update(categorie_immobilisation=self.batiments(), immobilisation=i)
        LigneFacture.objects.create(facture=f, libelle='Toiture du magasin', quantite=1, prix_unitaire=2000000,
                                    categorie_immobilisation=self.batiments(), immobilisation=i)
        cs.valider_facture(f)
        i.refresh_from_db()
        self.assertEqual((i.valeur, i.compte_acquisition.numero, solde('2411'), solde('239')), (11000000, '239', 0, 5000000))
        i.valeur = 12000000
        with self.assertRaises(ErreurMetier):
            i.save()
        i.refresh_from_db()
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual((solde('239'), solde('231')), (0, 5000000))

    def test_complement_sur_une_fiche_en_service(self):
        """Bâtiment de 24 000 000 F (en cours 239), en service au 01/01/2026, dotations de janvier à mars passées ; une
        facture du 10/04/2026 de 2 370 000 F rattachée débite le 231 (pas le 239), crée un complément daté du 10/04 et
        recalcule le plan dès avril : 237 échéances de 110 000 F. Mis au rebut fin avril, le bien solde le 231,
        complément compris."""
        cs.valider_facture(self.facture({'libelle': 'Hangar', 'categorie_immobilisation': self.batiments(),
                                         'prix_unitaire': 24000000}, jour=date(2025, 12, 15)))
        i = Immobilisation.objects.get()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        s.comptabiliser_dotations(date(2026, 3, 1))
        f = self.facture({'libelle': 'Extension du hangar', 'categorie_immobilisation': self.batiments(),
                          'prix_unitaire': 2370000, 'immobilisation': i}, jour=date(2026, 4, 10))
        cs.valider_facture(f)
        self.assertEqual(lignes(Ecriture.objects.get(piece=f.numero)),
                         [('231', 2370000, 0), ('4451', 426600, 0), ('481', 0, 2796600)])
        complement = i.complements.get()
        self.assertEqual((complement.date, complement.montant, complement.ligne_facture),
                         (date(2026, 4, 10), 2370000, f.lignes.get()))
        i.refresh_from_db()
        self.assertEqual((i.valeur, i.valeur_brute(), i.vnc()), (24000000, 26370000, 26070000))
        d = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 5), sens='DOTATION',
                                                      montant=100000, motif='Fissures')
        with self.assertRaisesMessage(ErreurMetier, f'précéder le complément de valeur de la facture {f.numero}'):
            s.valider_depreciation(d)                                  # les valeurs du bien sont celles d'après le complément
        d.delete()
        prevues = i.echeances.filter(statut='PREVUE')
        self.assertEqual((prevues.count(), set(prevues.values_list('montant', flat=True)), prevues.first().date,
                          prevues.last().date), (237, {110000}, date(2026, 4, 30), date(2045, 12, 31)))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), type='REBUT',
                                                     motif='Effondrement de la charpente')
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (410000, 25960000))
        self.assertEqual((solde('239'), solde('231'), solde('2831')), (0, 0, 0))

    def test_une_reception_rattachee_a_une_fiche_a_mettre_en_service_rejoint_son_en_cours(self):
        """Hangar facturé au 239 (en cours), puis travaux reçus au 2411 et rattachés au hangar : la même écriture les vire au
        239, où attend la valeur de la fiche ; la mise en service vire le tout au 231."""
        cs.valider_facture(self.facture({'libelle': 'Hangar', 'categorie_immobilisation': self.batiments(),
                                         'prix_unitaire': 24000000}))
        i = Immobilisation.objects.get()
        f = self.facturer(self.commande(3000000, self.bon()))
        ligne = f.lignes.get()
        ligne.categorie_immobilisation, ligne.immobilisation = self.batiments(), i
        ligne.save()
        cs.valider_facture(f)
        i.refresh_from_db()
        self.assertEqual((i.valeur, solde('2411'), solde('239')), (27000000, 0, 27000000))
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual((solde('239'), solde('231')), (0, 27000000))

    def test_une_reception_rattachee_a_une_fiche_en_service_est_viree_a_son_compte(self):
        """Travaux reçus au 2411 sur une commande d'investissement, facturés pour un bâtiment en service (231) : la même
        écriture vire leur valeur du 2411 au 231, et le complément la porte."""
        i = self.en_service(designation='Hangar', categorie=self.batiments(), valeur=24000000)
        f = self.facturer(self.commande(3000000, self.bon()))
        ligne = f.lignes.get()
        ligne.categorie_immobilisation, ligne.immobilisation = self.batiments(), i
        ligne.save()
        cs.valider_facture(f)
        self.assertEqual((solde('2411'), solde('231'), i.complements.get().montant, Immobilisation.objects.count()),
                         (0, 3000000, 3000000, 1))

    def test_pas_de_complement_sur_un_bien_dont_le_plan_est_termine(self):
        """Presse en service depuis 2016, amortie sur dix ans jusqu'au 31/12/2025 : un complément facturé en 2026 ne s'y
        amortirait plus ; le rattachement est refusé, sans rien comptabiliser."""
        i = self.en_service('2016-01-01', designation='Presse de 2016', date_acquisition=date(2016, 1, 1))
        f = self.facture(self.presse(libelle='Moteur neuf', prix_unitaire=3000000, immobilisation=i))
        with self.assertRaises(ValidationError) as e:
            f.lignes.get().full_clean()
        self.assertIn('immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'plus de dotation à courir'):
            cs.valider_facture(f)
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists(), i.complements.count()),
                         ('BROUILLON', False, 0))

    def test_la_validation_d_une_facture_est_d_un_seul_tenant(self):
        """Un échec après l'écriture de la facture — simulé ici à l'immobilisation de sa ligne — n'en laisse rien :
        ni écriture, ni fiche, et la facture reste à valider."""
        from unittest import mock
        f = self.facture(self.presse())
        with mock.patch('immobilisations.services.immobiliser_ligne', side_effect=ErreurMetier('Panne simulée')):
            with self.assertRaises(ErreurMetier):
                cs.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists()), ('BROUILLON', False))

    def test_rattachement_controle(self):
        """Une fiche d'une autre catégorie, une fiche sortie du parc, ou une ligne rattachée sans catégorie : la ligne est
        refusée à la saisie, et la validation de la facture aussi. Le formulaire ne propose pas les fiches sorties."""
        hangar = self.immobilisation(designation='Hangar', categorie=self.batiments())
        f = self.facture(self.presse(immobilisation=hangar))
        ligne = f.lignes.get()
        with self.assertRaises(ValidationError) as e:
            ligne.full_clean()
        self.assertIn('immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'BATIMENTS'):
            cs.valider_facture(f)
        reformee = self.en_service(designation='Presse réformée')
        s.valider_sortie(SortieImmobilisation.objects.create(immobilisation=reformee, date=date(2026, 1, 31), type='REBUT',
                                                             motif='Casse'))
        ligne.immobilisation = reformee
        ligne.save()
        with self.assertRaisesMessage(ErreurMetier, 'mise au rebut'):
            cs.valider_facture(f)
        ligne.categorie_immobilisation, ligne.compte = None, Compte.objects.get(numero='625')
        ligne.immobilisation = self.immobilisation(designation='Presse neuve')
        ligne.save()
        with self.assertRaises(ValidationError) as e:
            ligne.full_clean()
        self.assertIn('categorie_immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'catégorie'):
            cs.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists()), ('BROUILLON', False))
        self.client.force_login(utilisateur('compta', COMPTA))
        reponse = self.client.get(reverse('detail', args=['factures-fournisseurs', f.pk]))
        form = next(t['form'] for t in reponse.context['tableaux'] if t['l'].attr == 'lignes')
        self.assertNotIn(reformee, form.fields['immobilisation'].queryset)
        self.assertIn(hangar, form.fields['immobilisation'].queryset)

    def test_la_fiche_liste_ses_factures_d_origine(self):
        """La fiche montre ses factures — facture, fournisseur, ligne et valeur — et, en service, ses compléments."""
        f1 = self.facture(self.presse())
        cs.valider_facture(f1)
        i = Immobilisation.objects.get()
        f2 = self.facture(self.presse(libelle='Installation de la presse', prix_unitaire=4000000, immobilisation=i))
        cs.valider_facture(f2)
        i.refresh_from_db()
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        f3 = self.facture(self.presse(libelle='Capot insonorisant', prix_unitaire=600000, immobilisation=i),
                          jour=date(2026, 5, 6))
        cs.valider_facture(f3)
        self.client.force_login(utilisateur('compta', COMPTA))
        reponse = self.client.get(reverse('detail', args=['immobilisations', i.pk]))
        tableaux = {t['l'].titre: [o for o, _ in t['objets']] for t in reponse.context['tableaux']}
        self.assertEqual([(l.facture, l.facture.fournisseur, l.libelle, l.valeur_immobilisee)
                          for l in tableaux['Factures d\'origine']],
                         [(f1, self.constructeur, 'Presse à balles', 8000000),
                          (f2, self.constructeur, 'Installation de la presse', 4000000),
                          (f3, self.constructeur, 'Capot insonorisant', 600000)])
        self.assertEqual([(c.date, c.montant, c.ligne_facture.facture) for c in tableaux['Compléments de valeur']],
                         [(date(2026, 5, 6), 600000, f3)])
        page = reponse.content.decode()
        for texte in (f1.numero, f2.numero, f3.numero, 'Constructeur', 'Installation de la presse', '4\u202f000\u202f000'):
            self.assertIn(texte, page)

    def test_une_base_existante_garde_ses_liens(self):
        """Mise à jour : le lien d'une ligne vers la fiche née d'elle survit au passage en clé étrangère, et la migration
        lui donne la valeur que la ligne a portée à la fiche."""
        from importlib import import_module
        from django.apps import apps
        cs.valider_facture(self.facture(self.presse()))
        LigneFacture.objects.update(valeur_immobilisee=None)             # comme avant la migration
        import_module('compta.migrations.0009_plusieurs_factures_par_fiche').renseigner_valeur_immobilisee(apps, None)
        self.assertEqual(list(LigneFacture.objects.values_list('immobilisation__designation', 'valeur_immobilisee')),
                         [('Presse à balles', 8000000)])
