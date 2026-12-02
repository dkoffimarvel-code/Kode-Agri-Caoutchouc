"""Tests du module 3 : tableau d'amortissement, fiche, dotations, création depuis facture, sorties."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from compta import services as cs
from compta.models import FactureClient, FactureFournisseur, LigneFacture, Reglement
from core.models import (CentreCout, Compte, CompteTresorerie, Ecriture, EcritureAnalytique, ErreurMetier, LigneEcriture,
                         MouvementTresorerie, Parametre, Tiers)
from immobilisations import services as s
from core.crud import nombre
from immobilisations.models import CategorieImmobilisation, Immobilisation, SortieImmobilisation
from immobilisations.plan import echeancier, fin_de_mois

J = date(2026, 3, 10)


def par_exercice(plan):
    """Total des dotations par année civile."""
    annuites = {}
    for jour, montant in plan:
        annuites[jour.year] = annuites.get(jour.year, 0) + montant
    return annuites


class Tableau(TestCase):
    """Échéancier mensuel des dotations sur toute la durée d'utilité (§ 3.2), à l'arrondi de la devise de tenue : le
    franc d'une base en XOF."""

    def test_lineaire_mis_en_service_le_premier_du_mois(self):
        plan = echeancier(12000000, 10, 'LINEAIRE', date(2026, 1, 1))
        self.assertEqual((len(plan), plan[0], plan[-1]), (120, (date(2026, 1, 31), 100000), (date(2035, 12, 31), 100000)))
        self.assertEqual({montant for _, montant in plan}, {100000})

    def test_lineaire_au_prorata_des_jours_du_premier_mois(self):
        """Mis en service le 16 mars : 15 jours sur 30 le premier mois, le solde sur un 121e mois."""
        plan = echeancier(12000000, 10, 'LINEAIRE', date(2026, 3, 16))
        self.assertEqual(plan[:2], [(date(2026, 3, 31), 50000), (date(2026, 4, 30), 100000)])
        self.assertEqual((len(plan), plan[-1], sum(m for _, m in plan)), (121, (date(2036, 3, 31), 50000), 12000000))
        self.assertEqual(par_exercice(plan)[2026], 950000)              # 12 000 000 × 10 % × 285 jours / 360

    def test_le_31_compte_comme_le_30(self):
        plan = echeancier(12000000, 10, 'LINEAIRE', date(2026, 1, 31))
        self.assertEqual((plan[0], plan[-1], sum(m for _, m in plan)),
                         ((date(2026, 1, 31), 3333), (date(2036, 1, 31), 96667), 12000000))

    def test_les_arrondis_au_franc_ne_perdent_rien(self):
        plan = echeancier(1000000, 3, 'LINEAIRE', date(2026, 1, 1))
        self.assertEqual([m for _, m in plan[:3]], [27778, 27778, 27777])
        self.assertEqual((len(plan), sum(m for _, m in plan)), (36, 1000000))
        # Une valeur avec des centimes (acquisition en devise) : la dernière échéance les solde, sans jamais dépasser.
        for valeur, derniere in (('1000000.55', '27777.55'), ('999999.60', '27777.60'), ('1000000.40', '27777.40')):
            plan = echeancier(D(valeur), 3, 'LINEAIRE', date(2026, 1, 1))
            self.assertEqual((sum(m for _, m in plan), plan[-1][1], {m % 1 for _, m in plan[:-1]}), (D(valeur), D(derniere), {0}))
        self.assertEqual(sum(m for _, m in echeancier(D('0.60'), 1, 'LINEAIRE', date(2026, 1, 1))), D('0.60'))    # jamais au-delà
        degressif = echeancier(D('1000000.55'), 3, 'DEGRESSIF', date(2026, 1, 1))
        self.assertEqual((sum(m for _, m in degressif), degressif[-1][1] % 1), (D('1000000.55'), D('0.55')))
        # Un bien de 100 F sur dix ans : cent échéances d'un franc, aucune à zéro.
        infime = echeancier(100, 10, 'LINEAIRE', date(2026, 1, 1))
        self.assertEqual((len(infime), {m for _, m in infime}), (100, {1}))

    def test_prorata_de_la_dotation_du_mois_de_sortie(self):
        """En mois de 30 jours : sortie le 10 mai, 10 jours sur 30 ; le 31 vaut le mois entier ; un début dans le mois de
        la sortie (le 11) ne compte que ses jours, un début d'un autre mois est sans effet."""
        from immobilisations.plan import prorata
        self.assertEqual(prorata(30000, date(2026, 5, 20), date(2026, 5, 11)), 15000)        # 10 jours sur 20
        self.assertEqual(prorata(30000, date(2026, 5, 10), date(2026, 3, 16)), 10000)
        self.assertEqual((prorata(30000, date(2026, 5, 10)), prorata(30000, date(2026, 5, 31))), (10000, 30000))

    def test_la_devise_passee_par_l_appelant_donne_l_arrondi(self):
        """L'appelant peut passer la devise de l'arrondi : au centime en euros, quand la tenue est au franc."""
        from core.models import Devise
        plan = echeancier(1000000, 3, 'LINEAIRE', date(2026, 1, 1), devise=Devise(code='EUR', libelle='Euro', decimales=2))
        self.assertEqual(([m for _, m in plan[:3]], sum(m for _, m in plan)),
                         ([D('27777.78'), D('27777.78'), D('27777.77')], 1000000))

    def test_degressif_sur_cinq_ans_coefficient_deux_puis_lineaire(self):
        """40 % de la valeur nette chaque exercice, puis le linéaire sur les années restantes dès qu'il est plus fort."""
        plan = echeancier(10000000, 5, 'DEGRESSIF', date(2026, 1, 10))
        self.assertEqual(par_exercice(plan), {2026: 4000000, 2027: 2400000, 2028: 1440000, 2029: 1080000, 2030: 1080000})
        self.assertEqual((len(plan), plan[-1][0]), (60, date(2030, 12, 31)))

    def test_degressif_le_mois_d_acquisition_compte_en_entier(self):
        plan = echeancier(10000000, 5, 'DEGRESSIF', date(2026, 7, 15))
        self.assertEqual(par_exercice(plan), {2026: 2000000, 2027: 3200000, 2028: 1920000, 2029: 1440000, 2030: 1440000})
        self.assertEqual([m for _, m in plan[:6]], [333333, 333334, 333333, 333333, 333334, 333333])
        self.assertEqual((len(plan), plan[0][0]), (54, date(2026, 7, 31)))

    def test_le_coefficient_degressif_depend_de_la_duree(self):
        # 4 ans : 1,5 (37,5 %) ; 8 ans : 2,5 (31,25 %).
        self.assertEqual(par_exercice(echeancier(8000000, 4, 'DEGRESSIF', date(2026, 1, 1))),
                         {2026: 3000000, 2027: 1875000, 2028: 1562500, 2029: 1562500})
        self.assertEqual(par_exercice(echeancier(8000000, 8, 'DEGRESSIF', date(2026, 1, 1)))[2026], 2500000)
        # Aux bornes : 6 ans reste à 2 (33,33 %), 7 ans passe à 2,5 (35,71 %).
        self.assertEqual(par_exercice(echeancier(12000000, 6, 'DEGRESSIF', date(2026, 1, 1)))[2026], 4000000)
        self.assertEqual(par_exercice(echeancier(14000000, 7, 'DEGRESSIF', date(2026, 1, 1)))[2026], 5000000)
        # Un coefficient choisi sur la fiche l'emporte : 3 sur 5 ans, soit 60 %.
        self.assertEqual(par_exercice(echeancier(10000000, 5, 'DEGRESSIF', date(2026, 1, 1), coefficient=D('3')))[2026], 6000000)

    def test_reprise_d_une_immobilisation_existante_en_lineaire(self):
        """Le reste à amortir s'étale sur la durée d'utilité qui reste à courir depuis la date de reprise."""
        plan = echeancier(12000000, 10, 'LINEAIRE', date(2021, 1, 1), anterieurs=6000000, reprise=date(2026, 1, 1))
        self.assertEqual((len(plan), plan[0], plan[-1]), (60, (date(2026, 1, 31), 100000), (date(2030, 12, 31), 100000)))
        moins_amortie = echeancier(12000000, 10, 'LINEAIRE', date(2021, 1, 1), anterieurs=5400000, reprise=date(2026, 1, 1))
        self.assertEqual(({m for _, m in moins_amortie}, len(moins_amortie)), ({110000}, 60))

    def test_reprise_en_degressif(self):
        plan = echeancier(10000000, 5, 'DEGRESSIF', date(2024, 1, 10), anterieurs=6400000, reprise=date(2026, 1, 1))
        self.assertEqual(par_exercice(plan), {2026: 1440000, 2027: 1080000, 2028: 1080000})
        # Reprise en cours de dernier exercice : tout le reste part sur les six mois qui restent.
        dernier = echeancier(10000000, 5, 'DEGRESSIF', date(2022, 1, 10), anterieurs=9400000, reprise=date(2026, 7, 1))
        self.assertEqual(dernier, [(date(2026, m, j), 100000) for m, j in ((7, 31), (8, 31), (9, 30), (10, 31), (11, 30), (12, 31))])

    def test_une_immobilisation_deja_amortie_n_a_plus_d_echeance(self):
        self.assertEqual(echeancier(5000000, 5, 'LINEAIRE', date(2015, 1, 1), anterieurs=5000000, reprise=date(2026, 1, 1)), [])
        # Durée dépassée mais valeur restante : le solde part sur le premier mois.
        for methode in ('LINEAIRE', 'DEGRESSIF'):
            self.assertEqual(echeancier(5000000, 5, methode, date(2015, 1, 1), anterieurs=4000000, reprise=date(2026, 1, 1)),
                             [(date(2026, 1, 31), 1000000)])
            # Reprise le jour même où la durée s'achève (cinq ans après le 1er janvier 2021) : même traitement.
            self.assertEqual(echeancier(5000000, 5, methode, date(2021, 1, 1), anterieurs=4000000, reprise=date(2026, 1, 1)),
                             [(date(2026, 1, 31), 1000000)])


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.materiel = CategorieImmobilisation.objects.get(code='MATERIEL')        # linéaire, 10 ans, 2411 / 2841 / 6813

    def immobilisation(self, **champs):
        return Immobilisation.objects.create(**{'designation': 'Séchoir 3', 'categorie': self.materiel, 'valeur': 12000000,
                                                'date_acquisition': date(2026, 1, 1), **champs})

    def en_service(self, jour='2026-01-01', **champs):
        """Par défaut : 12 000 000 F sur 10 ans, soit 100 000 F de dotation par mois dès janvier 2026."""
        i = self.immobilisation(**champs)
        s.mettre_en_service(i, None, {'date': jour})
        return i


class Fiche(Base):
    """Catégories, création manuelle et mise en service (§ 3.1, § 8.4.1)."""

    def test_la_fiche_herite_des_regles_de_sa_categorie(self):
        i = self.immobilisation()
        self.assertEqual((i.numero, i.statut, i.methode, i.duree, i.centre_cout.code), ('IMM-00001', 'BROUILLON', 'LINEAIRE', 10, 'PROD-U01'))
        self.assertEqual((i.compte_immobilisation.numero, i.compte_amortissement.numero, i.compte_dotation.numero),
                         ('2411', '2841', '6813'))

    def test_le_taux_annuel_suit_la_methode(self):
        self.assertEqual(self.immobilisation().taux(), D('10.00'))                               # linéaire sur 10 ans
        self.assertEqual(self.immobilisation(methode='DEGRESSIF', duree=5).taux(), D('40.00'))    # 20 % × coefficient 2
        self.assertEqual(self.immobilisation(methode='DEGRESSIF', duree=5, coefficient=D('3')).taux(), D('60.00'))

    def test_les_regles_restent_modifiables_sur_la_fiche(self):
        i = self.immobilisation(duree=5)                                 # saisie à la création : elle l'emporte
        i.methode = 'DEGRESSIF'
        i.save()
        i.refresh_from_db()
        self.assertEqual((i.duree, i.methode, self.materiel.duree), (5, 'DEGRESSIF', 10))

    def test_la_mise_en_service_valide_le_tableau_d_amortissement(self):
        i = self.immobilisation()
        s.mettre_en_service(i, None, {'date': '2026-03-16'})
        i.refresh_from_db()
        self.assertEqual((i.statut, i.date_mise_en_service, i.echeances.count()), ('EN_SERVICE', date(2026, 3, 16), 121))
        premiere, derniere = i.echeances.first(), i.echeances.last()
        self.assertEqual((premiere.date, premiere.montant, premiere.cumul, premiere.vnc, premiere.statut),
                         (date(2026, 3, 31), 50000, 50000, 11950000, 'PREVUE'))
        self.assertEqual((derniere.date, derniere.cumul, derniere.vnc), (date(2036, 3, 31), 12000000, 0))
        self.assertEqual((i.amortissements_cumules(), i.vnc()), (0, 12000000))      # rien n'est encore comptabilisé
        self.assertEqual(Ecriture.objects.count(), 0)          # créée à la main, elle est déjà à l'actif : aucune écriture
        with self.assertRaises(ErreurMetier):
            s.mettre_en_service(i, None, {'date': '2026-04-01'})                     # déjà en service
        s.comptabiliser_dotations(date(2026, 3, 1))
        i.refresh_from_db()
        with self.assertRaises(ErreurMetier):
            s.mettre_en_service(i)                                                   # même à la même date
        self.assertEqual(i.echeances.filter(statut='COMPTABILISEE').count(), 1)      # le tableau validé n'est pas refait

    def test_une_immobilisation_en_cours_passe_au_compte_de_service(self):
        batiments = CategorieImmobilisation.objects.get(code='BATIMENTS')            # en cours 239, en service 231
        i = Immobilisation.objects.create(designation='Hangar de stockage', categorie=batiments, valeur=30000000,
                                          date_acquisition=date(2026, 1, 10), compte_acquisition=Compte.objects.get(numero='239'))
        s.mettre_en_service(i, None, {'date': '2026-06-01'})
        e = Ecriture.objects.get()
        self.assertEqual((e.date, e.piece, e.journal.code), (date(2026, 6, 1), i.numero, 'OD'))
        self.assertEqual({(l.compte.numero, l.debit, l.credit) for l in e.lignes.all()}, {('231', 30000000, 0), ('239', 0, 30000000)})

    def test_reprise_d_une_immobilisation_existante(self):
        i = self.immobilisation(date_acquisition=date(2021, 1, 1), date_mise_en_service=date(2021, 1, 1),
                                amortissements_anterieurs=6000000, date_reprise=date(2026, 1, 1))
        s.mettre_en_service(i)
        premiere = i.echeances.first()
        self.assertEqual((i.echeances.count(), premiere.date, premiere.montant, premiere.cumul, premiere.vnc),
                         (60, date(2026, 1, 31), 100000, 6100000, 5900000))
        self.assertEqual((i.amortissements_cumules(), i.vnc()), (6000000, 6000000))

    def test_controles_de_la_fiche(self):
        def fiche(**champs):
            return Immobilisation(**{'designation': 'x', 'categorie': self.materiel, 'valeur': 1000000, 'date_acquisition': J,
                                     **champs})
        fiche().full_clean()
        for invalide in (fiche(valeur=0), fiche(duree=0), fiche(amortissements_anterieurs=500000),      # sans date de reprise
                         fiche(amortissements_anterieurs=2000000, date_reprise=J, date_mise_en_service=J),
                         fiche(date_mise_en_service=J, date_reprise=date(2025, 1, 1))):
            with self.assertRaises(ValidationError):
                invalide.full_clean()
        with self.assertRaises(ErreurMetier):
            s.mettre_en_service(self.immobilisation())                               # sans date de mise en service

    def test_une_fiche_en_service_garde_son_plan_mais_pas_son_rattachement(self):
        i = self.immobilisation()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.centre_cout = CentreCout.objects.get(code='ADMIN')            # le rattachement analytique peut évoluer
        i.save()
        i.valeur = 15000000
        with self.assertRaises(ErreurMetier):
            i.save()                                                     # la valeur et le plan sont figés

    def test_une_fiche_en_service_ne_suit_plus_les_changements_de_sa_categorie(self):
        i = self.en_service()
        self.materiel.compte_en_cours, self.materiel.coefficient = Compte.objects.get(numero='239'), D('3')
        self.materiel.centre_cout = CentreCout.objects.get(code='ADMIN')
        self.materiel.save()
        i = Immobilisation.objects.get(pk=i.pk)
        s.rattacher(i, None, {'localisation': 'Zone sèche'})             # la fiche reste utilisable…
        i.refresh_from_db()
        self.assertEqual((i.compte_en_cours, i.coefficient, i.centre_cout.code, i.localisation),
                         (None, None, 'PROD-U01', 'Zone sèche'))         # … avec ses propres règles
        nouvelle = self.immobilisation(designation='Presse')             # les nouvelles fiches, elles, héritent
        self.assertEqual((nouvelle.compte_en_cours.numero, nouvelle.coefficient, nouvelle.centre_cout.code), ('239', 3, 'ADMIN'))

    def test_le_changement_de_rattachement_est_reserve_aux_fiches_en_service(self):
        admin = CentreCout.objects.get(code='ADMIN')
        with self.assertRaises(ErreurMetier):
            s.rattacher(self.immobilisation(), None, {'centre_cout': admin.pk})      # un brouillon se modifie directement
        i = self.en_service()
        with self.assertRaises(ErreurMetier):
            s.rattacher(i, None, {'centre_cout': i.centre_cout.pk})                  # rien ne change
        s.rattacher(i, None, {'centre_cout': admin.pk})
        i.refresh_from_db()
        self.assertEqual(i.centre_cout, admin)

    def test_la_categorie_controle_ses_regles(self):
        compte = lambda n: Compte.objects.get(numero=n)                 # noqa: E731

        def categorie(**champs):
            return CategorieImmobilisation(**{'code': 'X', 'libelle': 'X', 'methode': 'LINEAIRE', 'duree': 5,
                                              'compte_immobilisation': compte('2411'), 'compte_amortissement': compte('2841'),
                                              'compte_dotation': compte('6813'), **champs})
        categorie().full_clean()
        categorie(methode='DEGRESSIF', coefficient=D('1.25')).full_clean()
        for invalide in (categorie(duree=0), categorie(compte_dotation=None), categorie(compte_immobilisation=compte('6813')),
                         categorie(compte_dotation=compte('2841')), categorie(compte_en_cours=compte('521')),
                         categorie(methode='DEGRESSIF', coefficient=D('0.5'))):
            with self.assertRaises(ValidationError):
                invalide.full_clean()


class Dotations(Base):
    """Les dotations sont passées automatiquement à chaque échéance, avec leur rattachement analytique (§ 3.4, § 8.4.2)."""

    def camion(self, **champs):
        transport = CategorieImmobilisation.objects.get(code='TRANSPORT')            # linéaire, 5 ans, 245 / 2845
        return self.en_service(designation='Camion VH0001', categorie=transport, valeur=6000000, **champs)

    def test_la_dotation_du_mois_est_une_piece_equilibree_ligne_par_immobilisation(self):
        sechoir, camion = self.en_service(), self.camion()               # 100 000 F par mois chacun
        bilan = s.comptabiliser_dotations(date(2026, 1, 1))
        e = Ecriture.objects.get()
        self.assertEqual((e.journal.code, e.date, e.piece, e.total()), ('OD', date(2026, 1, 31), 'DOT-2026-01', 200000))
        self.assertEqual(sorted((l.compte.numero, l.debit, l.credit) for l in e.lignes.all()),
                         [('2841', 0, 100000), ('2845', 0, 100000), ('6813', 100000, 0), ('6813', 100000, 0)])
        self.assertEqual((bilan['montant'], bilan['immobilisations'], bilan['pieces']), (200000, 2, [e]))
        echeance = sechoir.echeances.first()
        self.assertEqual((echeance.statut, echeance.ecriture, sechoir.amortissements_cumules(), sechoir.vnc()),
                         ('COMPTABILISEE', e, 100000, 11900000))
        self.assertEqual(camion.echeances.filter(statut='PREVUE').count(), 59)

    def test_chaque_dotation_porte_son_rattachement_analytique(self):
        sechoir, camion = self.en_service(), self.camion()
        s.comptabiliser_dotations(date(2026, 1, 1))
        dotation = EcritureAnalytique.objects.get(libelle__contains=sechoir.numero)
        # Le séchoir relève du centre de production : sa dotation entre dans le coût d'usinage du site.
        self.assertEqual((dotation.centre_cout.code, dotation.activite, dotation.usine.code, dotation.compte.numero, dotation.montant,
                          dotation.origine, dotation.piece), ('PROD-U01', 'USINAGE', 'U01', '6813', 100000,
                                                              'DOTATION_AMORTISSEMENT', 'DOT-2026-01'))
        self.assertEqual(EcritureAnalytique.objects.count(), 2)          # les amortissements cumulés, au bilan, ne sont pas imputés
        # Sans compte analytique, la dotation suit l'activité de son compte ; la fiche lui donne son site.
        from core.models import Usine
        camion.usine = Usine.objects.get(code='U01')
        camion.save()
        s.comptabiliser_dotations(date(2026, 2, 1), immobilisation=camion)
        fevrier = EcritureAnalytique.objects.get(piece='DOT-2026-02')
        self.assertEqual((fevrier.centre_cout, fevrier.activite, fevrier.usine.code), (None, 'USINAGE', 'U01'))
        from gestion import services as gs
        self.assertEqual(gs.realise(date(2026, 1, 1), date(2026, 1, 31))['USINAGE'], -200000)

    def test_la_dotation_d_un_vehicule_attend_la_repartition_de_sa_charge_indirecte(self):
        vehicule = CentreCout.objects.create(code='VH0001', libelle='Camion', type='INDIRECT', unite_oeuvre='km')
        self.camion(centre_cout=vehicule)
        s.comptabiliser_dotations(date(2026, 1, 1))
        dotation = EcritureAnalytique.objects.get()
        self.assertEqual((dotation.centre_cout, dotation.activite, dotation.montant), (vehicule, '', 100000))

    def test_relancer_la_routine_ne_comptabilise_rien_deux_fois(self):
        self.en_service()
        s.comptabiliser_dotations(date(2026, 1, 1))
        bilan = s.comptabiliser_dotations(date(2026, 1, 1))
        self.assertEqual((bilan['montant'], bilan['pieces'], Ecriture.objects.count()), (0, [], 1))

    def test_les_echeances_en_retard_sont_rattrapees_chacune_a_sa_date(self):
        i = self.en_service()
        bilan = s.comptabiliser_dotations(date(2026, 3, 1))              # trois mois d'un coup
        self.assertEqual((bilan['immobilisations'], bilan['montant'], len(bilan['pieces'])), (1, 300000, 3))
        self.assertEqual(sorted(Ecriture.objects.values_list('date', 'piece')),
                         [(date(2026, 1, 31), 'DOT-2026-01'), (date(2026, 2, 28), 'DOT-2026-02'), (date(2026, 3, 31), 'DOT-2026-03')])
        self.assertEqual(i.amortissements_cumules(), 300000)

    def test_une_echeance_d_une_periode_verrouillee_passe_sur_le_mois_de_la_routine(self):
        i = self.en_service()
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-02-28')
        with self.assertRaises(ErreurMetier):
            s.comptabiliser_dotations(date(2026, 2, 1))                  # le mois de la routine est lui-même verrouillé
        self.assertEqual(i.amortissements_cumules(), 0)
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual([(e.date, e.total()) for e in Ecriture.objects.all()], [(date(2026, 3, 31), 300000)])
        self.assertEqual(i.amortissements_cumules(), 300000)

    def test_la_piece_affichee_garde_le_rattachement_du_jour_de_la_dotation(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 1, 1))
        s.rattacher(i, None, {'centre_cout': CentreCout.objects.get(code='ADMIN').pk})
        s.comptabiliser_dotations(date(2026, 2, 1))
        janvier, = s.pieces_du_mois(date(2026, 1, 1))
        fevrier, = s.pieces_du_mois(date(2026, 2, 1))
        # Le site imputé est celui du centre de coûts : l'usine 1 pour la production, aucun pour l'administration.
        self.assertEqual([(l['centre_cout'].code, l['usine'] and l['usine'].code, l['montant'])
                          for l in janvier['lignes'] + fevrier['lignes']],
                         [('PROD-U01', 'U01', 100000), ('ADMIN', None, 100000)])

    def test_le_controle_d_equilibre_signale_une_piece_alteree(self):
        self.en_service()
        s.comptabiliser_dotations(date(2026, 1, 1))
        piece, = s.pieces_du_mois(date(2026, 1, 1))
        self.assertEqual((piece['equilibree'], piece['debit'], piece['credit']), (True, 100000, 100000))
        LigneEcriture.objects.filter(credit=100000).update(credit=90000)             # altération hors de l'application
        piece, = s.pieces_du_mois(date(2026, 1, 1))
        self.assertEqual((piece['equilibree'], piece['debit'], piece['credit']), (False, 100000, 90000))

    def test_une_dotation_en_retard_est_signalee_au_controle_de_gestion(self):
        from gestion import services as gs
        self.en_service()
        codes = lambda: {a['code'] for a in gs.alertes(date(2026, 3, 15))}          # noqa: E731
        self.assertIn('DOTATIONS', codes())                              # janvier et février ne sont pas comptabilisés
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertNotIn('DOTATIONS', codes())                           # mars, mois en cours, n'est pas en retard

    def test_seules_les_immobilisations_en_service_sont_dotees(self):
        self.immobilisation(date_mise_en_service=date(2026, 1, 1))       # fiche préparée, tableau non validé
        self.assertEqual(s.comptabiliser_dotations(date(2026, 1, 1))['montant'], 0)

    def test_apercu_des_dotations_avant_comptabilisation(self):
        sechoir = self.en_service()
        self.camion(jour='2026-02-16')                                   # pas encore d'échéance en janvier
        ligne, = s.apercu_dotations(date(2026, 1, 1))
        self.assertEqual((ligne['immobilisation'], ligne['montant'], ligne['echeances']), (sechoir, 100000, 1))
        self.assertEqual(Ecriture.objects.count(), 0)                    # l'aperçu ne comptabilise rien
        fevrier = {l['immobilisation'].designation: (l['montant'], l['echeances']) for l in s.apercu_dotations(date(2026, 2, 1))}
        self.assertEqual(fevrier, {'Séchoir 3': (200000, 2), 'Camion VH0001': (50000, 1)})     # dont le retard de janvier


def solde(numero, **filtres):
    """Solde débiteur d'un compte général."""
    lignes = LigneEcriture.objects.filter(compte__numero=numero, **filtres)
    return sum(l.debit - l.credit for l in lignes)


class AidesFacture(Base):
    """Factures, commandes et bon à budgétiser des tests d'acquisition depuis une facture fournisseur."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.constructeur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur')        # local : TVA à 18 %

    def facture(self, *lignes, jour=J):
        f = FactureFournisseur.objects.create(fournisseur=self.constructeur, date=jour,
                                              reference=f'F-{FactureFournisseur.objects.count() + 1}')
        for ligne in lignes:
            LigneFacture.objects.create(facture=f, **{'quantite': 1, **ligne})
        return f

    def presse(self, **champs):
        return {'libelle': 'Presse à balles', 'categorie_immobilisation': self.materiel, 'prix_unitaire': 8000000, **champs}

    def commande(self, montant, bon=None, famille='TRAVAUX'):
        """Commande d'un équipement, réceptionnée ; rattachée à un bon à budgétiser, c'est un investissement."""
        from achats import services as acs
        from achats.models import CommandeAchat, LigneCommande
        from core.models import Article, CategorieArticle, Entrepot
        equipement, _ = Article.objects.get_or_create(code='EQUIP', defaults=dict(
            designation='Équipement', categorie='FG', unite='u', famille=CategorieArticle.objects.get(code=famille)))
        c = CommandeAchat.objects.create(fournisseur=self.constructeur, date=J, entrepot=Entrepot.objects.get(code='U01-MAGA'),
                                         bon_capex=bon)
        LigneCommande.objects.create(commande=c, article=equipement, quantite=1, prix_unitaire=montant)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        acs.valider_reception(c.receptions.get())
        return c

    def facturer(self, commande):
        lignes, _ = cs.a_facturer(self.constructeur)
        return cs.creer_facture(self.constructeur, f'F-{commande.numero}', J, [l['lr'].pk for l in lignes])

    def bon(self):
        from gestion import services as gs
        from gestion.models import BonCapex, Budget, LigneBudgetDetail
        budget = Budget.objects.create(annee=2026, libelle='Budget 2026')
        LigneBudgetDetail.objects.create(budget=budget, compte=Compte.objects.get(numero='2411'), mois=6, montant=30000000,
                                         libelle='Second séchoir')
        for etape in (gs.soumettre_budget, gs.valider_codir, gs.valider_budget, gs.planifier_capex):
            etape(budget)
        bon = BonCapex.objects.get()
        gs.approuver_capex(bon)
        return bon


class DepuisFacture(AidesFacture):
    """Écran 3.1b — une ligne de facture marquée immobilisable entre à l'actif et crée sa fiche (§ 3.1, § 8.4.1)."""

    def test_une_ligne_libre_immobilisable_entre_a_l_actif_et_cree_la_fiche(self):
        f = self.facture(self.presse())
        cs.valider_facture(f)
        i = Immobilisation.objects.get()
        self.assertEqual((i.designation, i.categorie, i.valeur, i.date_acquisition, i.fournisseur, i.statut, i.facture()),
                         ('Presse à balles', self.materiel, 8000000, J, self.constructeur, 'BROUILLON', f))
        # Acquisition : immobilisation et TVA récupérable sur immobilisations, au crédit du fournisseur d'investissements.
        ecriture = Ecriture.objects.get(piece=f.numero)
        self.assertEqual(sorted((l.compte.numero, l.debit, l.credit) for l in ecriture.lignes.all()),
                         [('2411', 8000000, 0), ('4451', 1440000, 0), ('481', 0, 9440000)])
        self.assertFalse(EcritureAnalytique.objects.exists())            # un investissement n'est pas une charge
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual(Ecriture.objects.count(), 1)                    # acquise au compte de service : pas de transfert

    def test_la_valeur_d_une_fiche_issue_d_une_facture_est_celle_de_la_facture(self):
        cs.valider_facture(self.facture(self.presse()))
        i = Immobilisation.objects.get()
        i.valeur = 5000000                                               # l'actif porte 8 000 000 F en comptabilité
        with self.assertRaises(ErreurMetier):
            i.save()
        i.refresh_from_db()
        i.designation, i.numero_serie = 'Presse à balles n° 2', 'PB-2026-114'           # le reste de la fiche se complète
        i.save()
        i.refresh_from_db()
        self.assertEqual((i.valeur, i.designation), (8000000, 'Presse à balles n° 2'))

    def test_le_paiement_d_une_acquisition_est_un_flux_d_investissement(self):
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        acquisition, entretien = self.facture(self.presse()), self.facture(
            {'libelle': 'Entretien', 'compte': Compte.objects.get(numero='625'), 'prix_unitaire': 500000})
        for f in (acquisition, entretien):
            cs.valider_facture(f)
            cs.valider_reglement(Reglement.objects.create(facture_fournisseur=f, date=J, montant=f.reste(), compte_tresorerie=banque))
        self.assertEqual([(m.contre_valeur, m.nature) for m in MouvementTresorerie.objects.order_by('id')],
                         [(-9440000, 'AUTRE'), (-590000, 'FOURNISSEURS')])

    def test_les_lignes_non_immobilisables_ne_creent_pas_de_fiche(self):
        f = self.facture(self.presse(), {'libelle': 'Formation des opérateurs', 'compte': Compte.objects.get(numero='625'),
                                         'prix_unitaire': 500000})
        cs.valider_facture(f)
        self.assertEqual([i.designation for i in Immobilisation.objects.all()], ['Presse à balles'])
        # Chaque TVA sur son compte ; la facture entière est due au fournisseur d'investissements.
        self.assertEqual((solde('2411'), solde('625'), solde('4451'), solde('4452'), solde('481'), solde('4012')),
                         (8000000, 500000, 1440000, 90000, -10030000, 0))

    def test_une_acquisition_en_cours_attend_sa_mise_en_service(self):
        batiments = CategorieImmobilisation.objects.get(code='BATIMENTS')            # en cours 239, en service 231
        cs.valider_facture(self.facture({'libelle': 'Hangar', 'categorie_immobilisation': batiments, 'prix_unitaire': 30000000}))
        i = Immobilisation.objects.get()
        self.assertEqual((solde('239'), solde('231'), i.compte_acquisition.numero), (30000000, 0, '239'))
        s.mettre_en_service(i, None, {'date': '2026-06-01'})
        self.assertEqual((solde('239'), solde('231')), (0, 30000000))

    def test_sans_creation_automatique_la_ligne_entre_a_l_actif_sans_fiche(self):
        CategorieImmobilisation.objects.filter(code='MATERIEL').update(creation_automatique=False)
        cs.valider_facture(self.facture(self.presse()))
        self.assertEqual((Immobilisation.objects.count(), solde('2411')), (0, 8000000))

    def test_le_reglement_solde_le_fournisseur_d_investissements(self):
        f = self.facture(self.presse())
        cs.valider_facture(f)
        cs.valider_reglement(Reglement.objects.create(facture_fournisseur=f, date=J, montant=f.reste(),
                                                      compte_tresorerie=CompteTresorerie.objects.get(code='BQ-XOF')))
        self.assertEqual((solde('481'), solde('4012'), solde('521')), (0, 0, -9440000))

    def test_la_reception_d_un_investissement_s_immobilise_a_la_facture(self):
        bon = self.bon()
        f = self.facturer(self.commande(20000000, bon))
        ligne = f.lignes.get()
        self.assertEqual(ligne.categorie_immobilisation, self.materiel)  # proposée d'office : la réception est déjà à l'actif
        ligne.prix_unitaire = 20200000                                   # 1 % au-dessus de la commande : toléré
        ligne.save()
        cs.valider_facture(f)
        i = Immobilisation.objects.get()
        self.assertEqual((i.valeur, i.bon_capex, i.compte_acquisition.numero, i.usine.code), (20200000, bon, '2411', 'U01'))
        # L'écart de prix fait partie du coût d'acquisition : il va à l'actif, pas en écart sur achats.
        self.assertEqual((solde('2411'), solde('6588'), solde('4081'), solde('481')), (20200000, 0, 0, -23836000))
        self.assertEqual(list(bon.immobilisations.all()), [i])

    @override_settings(MEDIA_ROOT='/tmp/kode-test-media')
    def test_un_investissement_importe_s_immobilise_frais_d_approche_compris(self):
        from achats import services as acs
        from achats.models import CommandeAchat, FraisApproche, LigneCommande
        from core.models import Article, CategorieArticle, Entrepot, PieceJointe
        from django.core.files.uploadedfile import SimpleUploadedFile
        usine_allemande = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Maschinenbau', etranger=True, devise='EUR')
        machine = Article.objects.create(code='SECHOIR', designation='Séchoir', categorie='FG', unite='u',
                                         famille=CategorieArticle.objects.get(code='TRAVAUX'))
        c = CommandeAchat.objects.create(fournisseur=usine_allemande, date=J, entrepot=Entrepot.objects.get(code='U01-MAGA'),
                                         bon_capex=self.bon(), devise='EUR', taux_change=650)
        LigneCommande.objects.create(commande=c, article=machine, quantite=1, prix_unitaire=20000)     # 13 000 000 F
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        dossier = c.dossier_import
        FraisApproche.objects.create(dossier=dossier, nature='TRANSPORT', montant=1000000)
        dossier.transitaire, dossier.facture_transitaire = Tiers.objects.create(type='TRANSITAIRE', nom='Transit'), 'FT-1'
        dossier.save()
        PieceJointe.objects.create(objet_type=dossier._meta.label, objet_id=dossier.pk, libelle='Facture',
                                   fichier=SimpleUploadedFile('f.pdf', b'x'))
        acs.valider_dossier(dossier)
        acs.valider_reception(c.receptions.get())
        self.assertEqual(solde('2411'), 14000000)                        # valeur FOB et frais d'approche, à l'actif
        lignes, _ = cs.a_facturer(usine_allemande)
        f = cs.creer_facture(usine_allemande, 'RE-2026-77', J, [l['lr'].pk for l in lignes])
        f.taux_change = 660                                              # l'euro a monté entre la commande et la facture
        f.save()
        cs.valider_facture(f)
        i = Immobilisation.objects.get()
        # Coût d'acquisition : 20 000 € à 660 F, plus 1 000 000 F de frais d'approche ; l'écart de change est immobilisé.
        self.assertEqual((i.valeur, solde('2411'), solde('481', tiers=usine_allemande)), (14200000, 14200000, -13200000))

    def test_une_reception_a_l_actif_exige_sa_categorie(self):
        compte = lambda n: Compte.objects.get(numero=n)                 # noqa: E731
        outillage = CategorieImmobilisation.objects.create(
            code='OUTILLAGE', libelle='Outillage', methode='LINEAIRE', duree=5, compte_immobilisation=compte('2411'),
            compte_amortissement=compte('2841'), compte_dotation=compte('6813'))
        f = self.facturer(self.commande(20000000, self.bon()))
        ligne = f.lignes.get()
        self.assertIsNone(ligne.categorie_immobilisation)                # deux catégories utilisent le compte 2411 : à choisir
        with self.assertRaisesMessage(ErreurMetier, 'indiquez sa catégorie'):
            cs.valider_facture(f)                                        # sinon le bien resterait à l'actif sans fiche
        ligne.categorie_immobilisation = outillage
        ligne.save()
        cs.valider_facture(f)
        self.assertEqual((Immobilisation.objects.get().categorie, f.statut), (outillage, 'VALIDEE'))

    def test_une_reception_passee_en_charge_ne_s_immobilise_pas(self):
        f = self.facturer(self.commande(500000))                         # travaux d'entretien : reçus en charge
        ligne = f.lignes.get()
        self.assertIsNone(ligne.categorie_immobilisation)
        ligne.categorie_immobilisation = self.materiel
        with self.assertRaises(ValidationError):
            ligne.full_clean()
        ligne.save()
        with self.assertRaises(ErreurMetier):
            cs.valider_facture(f)
        self.assertEqual((Immobilisation.objects.count(), f.statut), (0, 'BROUILLON'))

    def test_une_ligne_libre_exige_un_compte_ou_une_categorie(self):
        f = self.facture()
        with self.assertRaises(ValidationError):
            LigneFacture(facture=f, libelle='Sans compte', quantite=1, prix_unitaire=1000).full_clean()
        LigneFacture(facture=f, libelle='Presse', quantite=1, prix_unitaire=1000, categorie_immobilisation=self.materiel).full_clean()

    def test_des_frais_logistiques_ne_s_immobilisent_pas(self):
        from ventes.models import ChargeLogistique
        transit = ChargeLogistique.objects.create(type='TRANSIT', date=J, tiers=self.constructeur, libelle='Transit', montant=50000)
        f = cs.creer_facture(self.constructeur, 'F-TRANSIT', J, charge_ids=[transit.pk])
        ligne = f.lignes.get()
        ligne.categorie_immobilisation = self.materiel
        with self.assertRaises(ValidationError):
            ligne.full_clean()
        ligne.save()                                                     # forcée hors écran : la validation la refuse aussi
        with self.assertRaises(ErreurMetier):
            cs.valider_facture(f)
        self.assertEqual((f.statut, Immobilisation.objects.count()), ('BROUILLON', 0))

    def test_l_acquisition_est_planifiee_en_tresorerie_a_la_rubrique_investissement(self):
        f = self.facture(self.presse())
        cs.valider_facture(f)
        self.assertEqual([(rubrique, montant) for _, rubrique, _, montant, *_ in cs.flux_prevus(J)], [('INVESTISSEMENT', 9440000)])
        # Reçu mais pas encore facturé : déjà un engagement d'investissement.
        self.commande(20000000, self.bon())
        self.assertEqual(sorted((rubrique, montant) for _, rubrique, _, montant, *_ in cs.flux_prevus(J)),
                         [('INVESTISSEMENT', 9440000), ('INVESTISSEMENT', 20000000)])


class Sorties(Base):
    """Écran 3.3 — cession ou mise au rebut : valeur nette comptable, plus ou moins-value, écritures de sortie (§ 3.3)."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.repreneur = Tiers.objects.create(type='CLIENT', nom='Repreneur de matériel', devise='XOF')      # local : TVA à 18 %

    def sortie(self, immobilisation, jour, **champs):
        return SortieImmobilisation.objects.create(immobilisation=immobilisation, date=jour, **champs)

    def test_cession_avec_plus_value(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 5, 1))                      # janvier à mai : 500 000 F
        sortie = self.sortie(i, date(2026, 6, 15), type='CESSION', prix_cession=12500000, acquereur=self.repreneur)
        self.assertEqual((sortie.apercu()['vnc'], sortie.apercu()['resultat']), (11450000, 1050000))        # avant validation
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        i.refresh_from_db()
        # Dotation complémentaire jusqu'au 15 juin : 15 jours sur 30, soit 50 000 F.
        self.assertEqual((sortie.statut, sortie.amortissements, sortie.vnc, sortie.resultat), ('VALIDEE', 550000, 11450000, 1050000))
        self.assertEqual((i.statut, i.echeances.filter(statut='PREVUE').count(), i.vnc()), ('CEDEE', 0, 0))
        complement = Ecriture.objects.get(piece='DOT-2026-06')
        self.assertEqual((complement.date, complement.total()), (date(2026, 6, 15), 50000))
        # Sortie du parc : l'amortissement cumulé et la valeur nette soldent la valeur d'origine.
        ecriture = Ecriture.objects.get(piece=sortie.numero)
        self.assertEqual((ecriture.date, ecriture.journal.code, sorted((l.compte.numero, l.debit, l.credit) for l in ecriture.lignes.all())),
                         (date(2026, 6, 15), 'OD', [('2411', 0, 12000000), ('2841', 550000, 0), ('812', 11450000, 0)]))
        self.assertEqual(solde('2841'), 0)
        # Le prix de cession est facturé à l'acquéreur, avec la TVA de sa position fiscale.
        facture = sortie.facture_client
        self.assertEqual((facture.client, facture.statut, facture.total_ht(), facture.tva()), (self.repreneur, 'VALIDEE', 12500000, 2250000))
        self.assertEqual((solde('822'), solde('4431'), solde('4111', tiers=self.repreneur)), (-12500000, -2250000, 14750000))
        # Tant qu'elle n'est pas encaissée, la cession est attendue en trésorerie, hors des ventes locales.
        self.assertEqual([(rubrique, nature, montant) for _, rubrique, nature, montant, *_ in cs.flux_prevus(date(2026, 6, 16))],
                         [('PRODUITS', 'Cessions d\'immobilisations', 14750000)])

    def test_l_encaissement_immediat_solde_la_facture_de_cession(self):
        i = self.en_service()
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        sortie = self.sortie(i, date(2026, 1, 30), type='CESSION', prix_cession=1000000, acquereur=self.repreneur, compte_tresorerie=banque)
        s.valider_sortie(sortie)
        facture = FactureClient.objects.get(sortie_immobilisation=sortie)            # relue en base, après l'encaissement
        self.assertEqual((facture.statut, solde('4111', tiers=self.repreneur), solde('521'), banque.solde()),
                         ('SOLDEE', 0, 1180000, 1180000))
        # En trésorerie, le prix de cession est un flux d'investissement, pas une vente.
        self.assertEqual(MouvementTresorerie.objects.get().nature, 'AUTRE')

    def test_mise_au_rebut_la_valeur_nette_est_perdue(self):
        from core.models import Usine
        i = self.en_service(usine=Usine.objects.get(code='U01'))        # aucune dotation encore comptabilisée
        sortie = self.sortie(i, date(2026, 3, 31), type='REBUT', motif='Incendie du séchoir')
        s.valider_sortie(sortie)
        perte = EcritureAnalytique.objects.get(compte__numero='812')    # la perte est une charge du site
        self.assertEqual((perte.montant, perte.usine.code, perte.origine), (11700000, 'U01', 'SORTIE_IMMOBILISATION'))
        sortie.refresh_from_db()
        i.refresh_from_db()
        # Les trois mois en retard sont dotés à leur date, puis la valeur nette passe en charge.
        self.assertEqual(sorted(Ecriture.objects.filter(piece__startswith='DOT').values_list('date', flat=True)),
                         [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)])
        self.assertEqual((i.statut, sortie.amortissements, sortie.vnc, sortie.resultat), ('REBUT', 300000, 11700000, -11700000))
        self.assertEqual((solde('812'), solde('822')), (11700000, 0))
        self.assertFalse(hasattr(sortie, 'facture_client'))

    def test_la_dotation_du_mois_de_sortie_deja_comptabilisee_reste_acquise(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))                      # janvier à juin : 600 000 F
        sortie = self.sortie(i, date(2026, 6, 15), type='REBUT')
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (600000, 11400000))

    def test_la_sortie_arrete_l_amortissement(self):
        i = self.en_service()
        sortie = self.sortie(i, date(2026, 2, 28), type='REBUT')
        s.valider_sortie(sortie)
        self.assertEqual((s.comptabiliser_dotations(date(2026, 12, 1))['montant'], i.echeances.count()), (0, 2))
        sortie.refresh_from_db()
        self.assertEqual(sortie.amortissements, 200000)                  # le 28 février, dernier jour du mois : février entier

    def test_sortie_pendant_le_mois_de_mise_en_service(self):
        """En service le 16 mars, sortie le 25 : dix jours d'amortissement, et non 25 trentièmes de la première échéance."""
        i = self.en_service('2026-03-16')                                # 12 000 000 F sur 3 600 jours
        sortie = self.sortie(i, date(2026, 3, 25), type='REBUT')
        self.assertEqual(sortie.apercu()['complement'], 33333)           # 12 000 000 × 10 / 3 600
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (33333, 11966667))

    def test_sortie_pendant_le_dernier_mois_du_plan(self):
        """Le plan s'achève le 15 mars 2026 : sa dernière échéance ne couvre que quinze jours."""
        i = self.en_service('2025-03-16', duree=1)                       # 12 000 000 F sur un an : 500 000 F en mars 2026
        s.comptabiliser_dotations(date(2026, 2, 1))                      # jusqu'à février 2026 : 11 500 000 F
        self.assertEqual(self.sortie(i, date(2026, 3, 6), type='REBUT').apercu()['complement'], 200000)       # 6 jours sur 360
        sortie = self.sortie(i, date(2026, 3, 20), type='REBUT')         # après le 15 : le bien est totalement amorti
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (12000000, 0))

    def test_sortie_d_une_immobilisation_en_degressif(self):
        i = self.en_service('2026-01-10', valeur=10000000, methode='DEGRESSIF', duree=5)       # 4 000 000 F sur 2026
        sortie = self.sortie(i, date(2026, 2, 15), type='REBUT')
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        # Janvier en entier (333 333 F) et quinze jours de février : un mois et demi sur douze, soit 500 000 F.
        self.assertEqual((sortie.amortissements, sortie.vnc), (500000, 9500000))

    def test_un_complement_nul_ne_laisse_pas_d_echeance_vide(self):
        i = self.en_service(valeur=360)                                  # 3 F par mois, soit 0,1 F par jour
        s.valider_sortie(self.sortie(i, date(2026, 1, 3), type='REBUT'))
        self.assertEqual((i.echeances.count(), Ecriture.objects.filter(piece__startswith='DOT').count()), (0, 0))
        self.assertEqual(solde('812'), 360)

    def test_le_rattrapage_d_une_periode_verrouillee_est_date_du_jour_de_la_sortie(self):
        i = self.en_service()
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'valeur': '2026-01-31'})
        s.valider_sortie(self.sortie(i, date(2026, 2, 15), type='REBUT'))
        # Janvier, verrouillé, se rattrape avec les quinze jours de février : la pièce ne peut pas être postérieure à la sortie.
        self.assertEqual([(e.date, e.total()) for e in Ecriture.objects.filter(piece__startswith='DOT')],
                         [(date(2026, 2, 15), 150000)])

    def test_controles_de_la_sortie(self):
        i = self.en_service(jour='2026-02-01')
        s.comptabiliser_dotations(date(2026, 6, 1))
        refusees = (self.sortie(i, date(2026, 1, 15), type='REBUT'),                      # avant la mise en service
                    self.sortie(i, date(2026, 5, 20), type='REBUT'),                      # juin est déjà doté
                    self.sortie(i, timezone.localdate() + timedelta(days=1), type='REBUT'),      # datée de demain
                    self.sortie(i, date(2026, 7, 1), type='CESSION', prix_cession=500000),     # un prix sans acquéreur
                    self.sortie(i, date(2026, 7, 1), type='REBUT', prix_cession=500000, acquereur=self.repreneur),
                    self.sortie(self.immobilisation(), date(2026, 7, 1), type='REBUT'))    # jamais mise en service
        for sortie in refusees:
            with self.assertRaises(ErreurMetier):
                s.valider_sortie(sortie)
        i.refresh_from_db()
        self.assertEqual((i.statut, Ecriture.objects.filter(piece__startswith='SOR').count()), ('EN_SERVICE', 0))
        valide = self.sortie(i, date(2026, 7, 1), type='REBUT')
        s.valider_sortie(valide)
        with self.assertRaisesMessage(ErreurMetier, 'déjà validée'):
            s.valider_sortie(valide)
        recente = self.en_service(jour='2026-02-01', designation='Presse')            # aucune dotation comptabilisée
        with self.assertRaisesMessage(ErreurMetier, 'ne peut pas précéder la mise en service'):
            s.valider_sortie(self.sortie(recente, date(2026, 1, 15), type='REBUT'))


class Parc(Base):
    """Écran 3.1d — vue d'ensemble du parc et tableau d'amortissement par exercice."""

    def test_indicateurs_du_parc(self):
        transport = CategorieImmobilisation.objects.get(code='TRANSPORT')
        self.en_service()                                                # 12 000 000 F, dotée de 100 000 F ci-dessous
        self.immobilisation(designation='Presse', valeur=8000000)        # à mettre en service
        camion = self.en_service(designation='Camion', categorie=transport, valeur=6000000)
        s.comptabiliser_dotations(date(2026, 1, 1))
        s.valider_sortie(SortieImmobilisation.objects.create(immobilisation=camion, date=date(2026, 2, 28), type='REBUT'))
        p = s.parc()
        self.assertEqual((p['valeur_brute'], p['amortissements'], p['vnc']), (12000000, 100000, 11900000))
        self.assertEqual((p['en_service'], p['a_mettre_en_service'], p['sorties'], p['valeur_sortie']), (1, 1, 1, 6000000))
        self.assertEqual({l['immobilisation'].designation: (l['amortissements'], l['vnc']) for l in p['lignes']},
                         {'Séchoir 3': (100000, 11900000), 'Presse': (0, 8000000), 'Camion': (6000000, 0)})
        # Un bien repris en cours de vie compte ses amortissements antérieurs.
        self.en_service(designation='Hangar', valeur=5000000, amortissements_anterieurs=2000000, date_reprise=date(2026, 1, 1))
        self.assertEqual((s.parc()['valeur_brute'], s.parc()['amortissements'], s.parc()['vnc']), (17000000, 2100000, 14900000))
        self.assertEqual([(g['libelle'], g['nombre'], g['valeur_brute'], g['vnc']) for g in p['par_categorie']],
                         [('MATERIEL — Matériel et outillage industriel', 1, 12000000, 11900000)])
        self.assertEqual((s.parc(categorie=transport)['en_service'], s.parc(categorie=transport)['sorties']), (0, 1))

    def test_tableau_prevu_avant_la_mise_en_service(self):
        i = self.immobilisation(date_mise_en_service=date(2021, 1, 1), amortissements_anterieurs=6000000,
                                date_reprise=date(2026, 1, 1))           # reste 6 000 000 F sur cinq ans
        self.assertEqual([(l['exercice'], l['dotation'], l['cumul'], l['vnc'], l['comptabilise']) for l in s.tableau_previsionnel(i)],
                         [(2026, 1200000, 7200000, 4800000, 0), (2027, 1200000, 8400000, 3600000, 0),
                          (2028, 1200000, 9600000, 2400000, 0), (2029, 1200000, 10800000, 1200000, 0),
                          (2030, 1200000, 12000000, 0, 0)])
        self.assertEqual(i.echeances.count(), 0)                         # rien n'est écrit avant la validation

    def test_tableau_d_amortissement_par_exercice(self):
        i = self.en_service('2026-03-16')
        s.comptabiliser_dotations(date(2026, 4, 1))                      # mars (50 000 F) et avril (100 000 F)
        lignes = s.tableau_annuel(i)
        self.assertEqual((len(lignes), lignes[0]),
                         (11, {'exercice': 2026, 'dotation': 950000, 'cumul': 950000, 'vnc': 11050000, 'comptabilise': 150000}))
        self.assertEqual((lignes[-1]['exercice'], lignes[-1]['dotation'], lignes[-1]['vnc']), (2036, 250000, 0))


class Ecrans(TestCase):
    """Les écrans du module sur le jeu de démonstration : parc, fiche, dotations, sortie, droits."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.client.force_login(User.objects.get(username='compta'))

    def test_le_parc_affiche_ses_indicateurs_et_se_filtre(self):
        page = self.client.get('/immobilisations/')
        p = page.context['p']
        # Neuf biens en service, dont le pont-bascule réunissant deux factures (24 500 000 F) ; le magasin réévalué compte
        # pour sa valeur réévaluée : 559 400 000 − 240 000 000 + 160 000 000 + 24 500 000 F.
        self.assertEqual((p['en_service'], p['a_mettre_en_service'], p['valeur_brute']), (9, 1, 503900000))
        self.assertContains(page, 'Séchoir 2')
        transport = CategorieImmobilisation.objects.get(code='TRANSPORT')
        filtre = self.client.get(f'/immobilisations/?categorie={transport.pk}').context['p']
        self.assertEqual((filtre['en_service'], [l['immobilisation'].designation for l in filtre['lignes']]),
                         (1, ['Camion de collecte VH0001']))
        # Un filtre illisible dans l'adresse est ignoré, sans erreur.
        self.assertEqual(self.client.get('/immobilisations/?categorie=x&usine=y&statut=z').context['p']['en_service'], 9)
        # Recherche sur le numéro, la désignation ou le numéro de série (ici l'immatriculation du camion).
        for recherche in ('séchoir 2', 'IMM-00002', '4521 JK'):
            trouve = self.client.get('/immobilisations/', {'q': recherche}).context['p']
            self.assertEqual([l['immobilisation'].designation for l in trouve['lignes']],
                             ['Camion de collecte VH0001' if recherche == '4521 JK' else 'Séchoir 2'])

    def test_la_fiche_montre_son_tableau_et_sa_facture_d_origine(self):
        sechoir = Immobilisation.objects.get(designation='Séchoir 2')
        page = self.client.get(f'/e/immobilisations/{sechoir.pk}/')
        self.assertEqual(page.context['tableau'][0]['dotation'], 6000000)          # mis en service au 1er juillet : six mois
        achat = Immobilisation.objects.get(statut='BROUILLON')                     # née de la facture de génie civil
        page = self.client.get(f'/e/immobilisations/{achat.pk}/')
        self.assertContains(page, achat.facture().numero)
        self.assertContains(page, 'Mettre en service')
        # Sa valeur est celle que la facture a portée à l'actif : elle ne se ressaisit pas, à la différence d'une fiche manuelle.
        self.assertIn('duree', self.client.get(f'/e/immobilisations/{achat.pk}/modifier/').context['form'].fields)
        manuelle = Immobilisation.objects.create(designation='Apport', categorie=achat.categorie, valeur=1000000,
                                                 date_acquisition=timezone.localdate())
        formulaires = [self.client.get(f'/e/immobilisations/{i.pk}/modifier/').context['form'].fields for i in (achat, manuelle)]
        self.assertEqual(['valeur' in champs for champs in formulaires], [False, True])
        # Acquise à neuf par facture, elle n'a pas non plus d'amortissements antérieurs à reprendre.
        self.assertEqual([('amortissements_anterieurs' in champs, 'date_reprise' in champs) for champs in formulaires],
                         [(False, False), (True, True)])

    def test_le_compteur_se_choisit_une_fois_la_fiche_creee(self):
        """Le compteur se choisit une fois la fiche reliée à sa fiche machine ou à son véhicule ; la création propose
        tout le reste."""
        creation = self.client.get('/e/immobilisations/nouveau/').context['form'].fields
        achat = Immobilisation.objects.get(statut='BROUILLON')
        modification = self.client.get(f'/e/immobilisations/{achat.pk}/modifier/').context['form'].fields
        self.assertEqual(('compteur' in creation, 'compteur' in modification), (False, True))
        self.assertLessEqual({'designation', 'categorie', 'valeur', 'date_acquisition', 'usine'}, set(creation))

    def test_les_echeances_mensuelles_d_une_fiche(self):
        sechoir = Immobilisation.objects.get(designation='Séchoir 2')                # 120 échéances de 1 000 000 F
        page = self.client.get(f'/e/echeances-amortissement/?immobilisation={sechoir.pk}')
        self.assertEqual(page.context['page_obj'].paginator.count, 120)
        self.assertEqual(self.client.get('/e/echeances-amortissement/?immobilisation=x').status_code, 200)

    def test_la_mise_en_service_passe_par_l_ecran(self):
        achat = Immobilisation.objects.get(statut='BROUILLON')
        jour = timezone.localdate()
        self.client.post(f'/e/immobilisations/{achat.pk}/action/service/', {'date': f'{jour:%Y-%m-%d}'})
        achat.refresh_from_db()
        self.assertEqual((achat.statut, achat.date_mise_en_service, achat.echeances.exists()), ('EN_SERVICE', jour, True))
        # En service, la fiche ne se modifie plus ; seul son rattachement change, par une action tracée.
        self.assertEqual(self.client.get(f'/e/immobilisations/{achat.pk}/modifier/').status_code, 302)
        admin = CentreCout.objects.get(code='ADMIN')
        self.client.post(f'/e/immobilisations/{achat.pk}/action/rattacher/', {'centre_cout': admin.pk})
        achat.refresh_from_db()
        self.assertEqual(achat.centre_cout, admin)

    def test_l_accueil_du_comptable_rappelle_les_dotations_en_retard(self):
        rappel = 'Mois écoulés dont les dotations aux amortissements restent à comptabiliser'
        self.assertEqual([t[1] for t in self.client.get('/').context['taches'] if t[0] == rappel], [1])       # le mois dernier
        mois = s.mois_a_doter()
        self.client.post('/immobilisations/dotations/', {'mois': f'{mois:%Y-%m}'})
        self.assertNotContains(self.client.get('/'), rappel)

    def test_les_dotations_du_mois_se_comptabilisent_a_l_ecran(self):
        page = self.client.get('/immobilisations/dotations/')
        mois = page.context['mois']                                    # le mois dernier, laissé à passer
        lignes = {l['immobilisation'].designation: l['montant'] for l in page.context['apercu']}
        # En linéaire, par mois : 1 000 000 F (séchoir 2), 500 000 (camion), 250 000 (parc informatique) et 70 000 (chariot) ;
        # le groupe électrogène, en dégressif à 40 %, pèse 400 000 F cette année (12 000 000 × 40 % / 12) et 666 667 F l'an
        # dernier (20 000 000 × 40 % / 12) — le mois à passer est de l'an dernier quand le jeu d'essai est créé en janvier.
        fixes = {'Séchoir 2': 1000000, 'Camion de collecte VH0001': 500000, 'Parc informatique du siège': 250000,
                 'Chariot élévateur — ancien modèle': 70000,
                 'Groupe électrogène 250 kVA': 400000 if mois.year == timezone.localdate().year else 666667}
        self.assertEqual({d: lignes.get(d) for d in fixes}, fixes)
        # La presse, dépréciée, et le magasin, réévalué, à la fin du mois d'avant : leur nouvelle valeur nette s'étale sur
        # les mois qui leur restent.
        for designation in ('Presse à balles', 'Magasin de produits finis'):
            immo = Immobilisation.objects.get(designation=designation)
            self.assertAlmostEqual(lignes[designation], immo.vnc() / immo.echeances.filter(statut='PREVUE').count(), delta=1)
        # Le séchoir 1, en unités d'œuvre : sa valeur nette × heures du mois ÷ heures qui lui restaient.
        sechoir = Immobilisation.objects.get(designation='Séchoir 1')
        dotees = sum(e.unites for e in sechoir.echeances.all())
        heures = sechoir.compteur.releves.filter(date__lte=fin_de_mois(mois.year, mois.month)).first().valeur \
            - sechoir.releve_depart - dotees
        self.assertGreater(heures, 0)
        self.assertAlmostEqual(lignes['Séchoir 1'], sechoir.vnc() * heures / (sechoir.unites_prevues - dotees), delta=1)
        total = sum(lignes.values())
        self.assertEqual((page.context['total'], len(lignes)), (total, 8))
        reponse = self.client.post('/immobilisations/dotations/', {'mois': f'{mois:%Y-%m}'}, follow=True)
        self.assertContains(reponse, f'{nombre(total)} FCFA de dotations pour 8 immobilisation(s)')     # espaces fines insécables
        piece, = reponse.context['pieces']
        self.assertEqual((piece['equilibree'], piece['debit'], piece['credit'], len(piece['lignes'])), (True, total, total, 8))
        self.assertEqual(reponse.context['apercu'], [])
        # Plus rien en retard : l'écran s'ouvre sur le mois en cours, puis y reste une fois celui-ci comptabilisé.
        courant = timezone.localdate().replace(day=1)
        self.assertEqual(self.client.get('/immobilisations/dotations/').context['mois'], courant)
        self.client.post('/immobilisations/dotations/', {'mois': f'{courant:%Y-%m}'})
        self.assertEqual(self.client.get('/immobilisations/dotations/').context['mois'], courant)

    def test_les_dotations_d_un_mois_a_venir_ne_se_comptabilisent_pas(self):
        from immobilisations.models import EcheanceAmortissement
        jour = timezone.localdate()
        prochain = date(jour.year + jour.month // 12, jour.month % 12 + 1, 1)
        passees = EcheanceAmortissement.objects.filter(statut='COMPTABILISEE').count()
        page = self.client.get(f'/immobilisations/dotations/?mois={prochain:%Y-%m}')
        self.assertNotContains(page, 'Comptabiliser les dotations')                  # ni bouton…
        reponse = self.client.post('/immobilisations/dotations/', {'mois': f'{prochain:%Y-%m}'}, follow=True)
        self.assertContains(reponse, 'mois à venir')                                 # … ni comptabilisation forcée
        self.assertEqual(EcheanceAmortissement.objects.filter(statut='COMPTABILISEE').count(), passees)

    def test_la_cession_se_valide_a_l_ecran(self):
        sortie = SortieImmobilisation.objects.get()          # le vieux chariot (8 400 000 F), cédé 1 500 000 F ce jour
        apercu = self.client.get(f'/e/sorties-immobilisations/{sortie.pk}/').context['apercu']
        # La VNC dépend du jour de la cession (règles vérifiées dans Sorties) : l'écran annonce ce qui sera comptabilisé.
        self.assertEqual((apercu['amortissements'] + apercu['vnc'], apercu['resultat'] + apercu['vnc']), (8400000, 1500000))
        self.client.post(f'/e/sorties-immobilisations/{sortie.pk}/action/valider/')
        sortie.refresh_from_db()
        self.assertEqual((sortie.statut, sortie.immobilisation.statut, sortie.vnc, sortie.resultat),
                         ('VALIDEE', 'CEDEE', apercu['vnc'], apercu['resultat']))
        self.assertContains(self.client.get(f'/e/sorties-immobilisations/{sortie.pk}/'), sortie.facture_client.numero)

    def test_une_ligne_de_facture_se_marque_immobilisable_a_l_ecran(self):
        fournisseur = Tiers.objects.get(nom='Technibat Industrie')
        f = FactureFournisseur.objects.create(fournisseur=fournisseur, reference='TBI-PRESSE', date=timezone.localdate())
        materiel = CategorieImmobilisation.objects.get(code='MATERIEL')
        self.client.post(f'/e/factures-fournisseurs/{f.pk}/lignes/lignes/ajouter/', {
            'lignes-libelle': 'Presse hydraulique', 'lignes-categorie_immobilisation': materiel.pk, 'lignes-quantite': '1',
            'lignes-prix_unitaire': '8000000'})
        self.client.post(f'/e/factures-fournisseurs/{f.pk}/action/valider/')
        self.assertEqual(Immobilisation.objects.get(designation='Presse hydraulique').valeur, 8000000)

    def test_droits_d_acces(self):
        sortie = SortieImmobilisation.objects.get()
        self.client.force_login(User.objects.get(username='controle'))          # le contrôle de gestion consulte
        self.assertEqual(self.client.get('/immobilisations/').status_code, 200)
        self.assertEqual(self.client.get('/immobilisations/dotations/').status_code, 200)
        self.assertEqual(self.client.post('/immobilisations/dotations/', {'mois': '2026-01'}).status_code, 403)
        self.assertEqual(self.client.post(f'/e/sorties-immobilisations/{sortie.pk}/action/valider/').status_code, 403)
        self.client.force_login(User.objects.get(username='production'))
        self.assertEqual(self.client.get('/immobilisations/').status_code, 403)
        self.assertEqual(self.client.get('/immobilisations/dotations/').status_code, 403)
        self.assertEqual(self.client.get('/e/immobilisations/').status_code, 403)
