"""Tests de la paie (§ 7.3) : barèmes, rubriques, bulletins, écritures."""
from datetime import date, datetime, time
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.models import CentreCout, CentreGestion, CompteTresorerie, ErreurMetier, Tiers, Usine
from rh import paie
from rh import services as s
from rh.models import (BaremeImpot, Bulletin, CategoriePro, Contrat, ElementPaie, Horaire, PeriodePaie, Poste, RubriquePaie,
                       StructurePaie, VersionRubrique)

ITS_2024 = [(0, 0), (75000, 16), (240000, 21), (800000, 24), (2400000, 28), (8000000, 32)]


class Baremes(SimpleTestCase):
    """§ 7.3.3 — l'impôt sur les traitements et salaires : barème progressif par tranches et charges de famille."""

    def test_chaque_tranche_de_la_remuneration_est_imposee_a_son_taux(self):
        impot = lambda base: paie.impot_par_tranches(D(base), ITS_2024)                    # noqa: E731
        self.assertEqual([impot(b) for b in (0, 75000, 75100, 240000, 800000, 2400000, 8000000, 10000000)],
                         [0, 0, 16, 26400, 144000, 528000, 2096000, 2736000])
        # 389 792 F : rien jusqu'à 75 000, 16 % de 165 000, puis 21 % de 149 792.
        self.assertEqual(impot('389792'), D('57856.32'))
        self.assertEqual(paie.impot_par_tranches(D(500000), []), 0)      # sans barème, pas d'impôt
        self.assertEqual(paie.impot_par_tranches(D(-10), ITS_2024), 0)

    def test_les_parts_suivent_la_situation_de_famille(self):
        parts = lambda situation, enfants: paie.parts_fiscales(situation, enfants)       # noqa: E731
        self.assertEqual([parts(*cas) for cas in (('CELIBATAIRE', 0), ('MARIE', 0), ('CELIBATAIRE', 1), ('DIVORCE', 2),
                                                  ('MARIE', 2), ('VEUF', 1), ('VEUF', 0), ('MARIE', 8), ('', 0))],
                         [1, 2, D('1.5'), 2, 3, D('2.5'), 1, 5, 1])
        self.assertEqual(paie.parts_fiscales('MARIE', 3, seul=D(1), marie=D(2), par_enfant=D(1), maximum=D(4)), 4)

    def test_les_heures_supplementaires_se_rangent_par_semaine(self):
        """Les six premières heures supplémentaires de la semaine sont au premier rang, les suivantes au second ; le
        travail d'un jour de repos ou férié est compté à part."""
        jours = [(date(2026, 3, 9), 'TRAVAIL', D(2)), (date(2026, 3, 10), 'TRAVAIL', D(3)), (date(2026, 3, 11), 'TRAVAIL', D('2.5')),
                 (date(2026, 3, 15), 'REPOS', D(4)),                     # dimanche travaillé
                 (date(2026, 3, 16), 'TRAVAIL', D(1)), (date(2026, 3, 20), 'FERIE', D(8)), (date(2026, 3, 17), 'TRAVAIL', D(0))]
        self.assertEqual(paie.heures_sup_par_rang(jours, seuil=D(6)), (7, D('1.5'), 12))
        self.assertEqual(paie.heures_sup_par_rang([], seuil=D(6)), (0, 0, 0))


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.dg, cls.comptable = utilisateur('dg', 'Direction'), utilisateur('compta', 'Comptabilité')
        cls.poste = Poste.objects.create(code='OPE', intitule='Opérateur', categorie=CategoriePro.objects.get(code='EMPLOYE'))

    def salarie(self, nom, embauche, salaire, mode='MENSUEL', horaire=None, situation='CELIBATAIRE', enfants=0, **contrat):
        """Un salarié en poste : sa fiche, son contrat en vigueur depuis l'embauche."""
        fiche = Tiers.objects.create(type='SALARIE', nom=nom, situation_matrimoniale=situation, enfants_a_charge=enfants)
        s.activer_contrat(Contrat.objects.create(salarie=fiche, type='CDI', date_debut=embauche, poste=self.poste, horaire=horaire,
                                                 mode_remuneration=mode, salaire_base=salaire, **contrat))
        return fiche

    def rubrique(self, code):
        return RubriquePaie.objects.get(code=code)

    def approuver(self, periode):
        """La paie suit son circuit : soumise par le service RH, puis validée par la direction."""
        paie.soumettre(periode, self.rh)
        return paie.valider(periode, self.dg)


class Rubriques(Base):
    """§ 7.3.1 et 7.3.2 — les rubriques, leur mode de calcul et leur historique (RG-7.4)."""

    def test_la_version_applicable_est_la_derniere_en_vigueur_au_debut_du_mois(self):
        retraite = self.rubrique('CNPS_RETRAITE')
        livree = retraite.versions.get()
        self.assertEqual((livree.mode, livree.taux, livree.base, livree.plafond, livree.date_effet),
                         ('POURCENTAGE', D('6.3'), 'BRUT_COTISABLE', 1647315, date(2024, 1, 1)))
        relevee = VersionRubrique.objects.create(rubrique=retraite, date_effet=date(2026, 7, 1), mode='POURCENTAGE', taux=D('6.5'),
                                                 base='BRUT_COTISABLE', plafond=1700000)
        retraite = self.rubrique('CNPS_RETRAITE')
        self.assertEqual([retraite.version_au(j) for j in (date(2023, 12, 31), date(2024, 1, 1), date(2026, 6, 30),
                                                           date(2026, 7, 1), date(2027, 1, 1))],
                         [None, livree, livree, relevee, relevee])

    def test_le_calcul_de_chaque_rubrique_se_lit_en_clair(self):
        resumes = {r.code: r.calcul() for r in RubriquePaie.objects.filter(code__in=('PRIM_TRANSPORT', 'CNPS_PF', 'FDFP_TA', 'ITS',
                                                                                         'ACOMPTE'))}
        self.assertEqual(resumes, {'PRIM_TRANSPORT': '30\u202f000 FCFA par mois',
                                   'CNPS_PF': '5 % de BRUT_COTISABLE, plafonné à 70\u202f000 FCFA', 'FDFP_TA': '0,4 % de BRUT_IMPOSABLE',
                                   'ITS': 'max(arrondi(ITS(NET_IMPOSABLE)) - RICF(PARTS), 0)',
                                   'ACOMPTE': 'Montant saisi pour chaque salarié'})
        future = RubriquePaie.objects.create(code='PRIME_FUTURE', libelle='Prime à venir', nature='GAIN', categorie='INDEMNITE',
                                             sequence=35)
        VersionRubrique.objects.create(rubrique=future, date_effet=date(2099, 1, 1), mode='FIXE', montant=1000)
        self.assertEqual(future.calcul(), 'Pas encore en vigueur')

    def test_un_element_dit_ses_mois_de_paie_et_une_paie_son_mois(self):
        element = lambda debut, fin=None: ElementPaie(mois_debut=debut, mois_fin=fin).periode()    # noqa: E731
        self.assertEqual([element(date(2026, 3, 1)), element(date(2026, 3, 1), date(2026, 3, 1)),
                          element(date(2026, 3, 1), date(2026, 6, 1))],
                         ['Depuis mars 2026', 'Mars 2026', 'De mars 2026 à juin 2026'])
        mars = PeriodePaie(mois=date(2026, 3, 15))
        mars.full_clean()
        mars.save()
        self.assertEqual((mars.mois, str(mars), mars.libelle()), (date(2026, 3, 1), 'Paie de mars 2026', 'Mars 2026'))
        with self.assertRaises(ValidationError):
            PeriodePaie(mois=date(2026, 3, 31)).full_clean()             # une seule paie par mois

    def test_une_rubrique_et_sa_version_sont_coherentes(self):
        def rubrique(**champs):
            return RubriquePaie(**{'code': 'PRIM_PANIER', 'libelle': 'Prime de panier', 'nature': 'GAIN', 'categorie': 'INDEMNITE',
                                   'sequence': 35, **champs})
        rubrique().full_clean()
        for incoherente in (rubrique(code='prime panier'), rubrique(code='BRUT'),                # déjà une donnée de paie
                            rubrique(categorie='IMPOT'), rubrique(nature='RETENUE'),
                            rubrique(nature='PATRONALE', categorie='COTISATION_SALARIALE')):
            with self.assertRaises(ValidationError):
                incoherente.full_clean()
        panier = rubrique()
        panier.save()

        def version(**champs):
            return VersionRubrique(**{'rubrique': panier, 'date_effet': date(2026, 1, 1), **champs})
        for valide in (version(mode='FIXE', montant=15000), version(mode='SAISIE'),
                       version(mode='POURCENTAGE', taux=5, base='SAL_BASE'),             # une rubrique calculée avant elle
                       version(mode='FORMULE', formule='SAL_BASE * 0.05 if ANCIENNETE_ANNEES >= 1 else 0')):
            valide.full_clean()
        for refusee, champ in ((version(mode='FIXE'), 'montant'), (version(mode='POURCENTAGE', base='BRUT'), 'taux'),
                               (version(mode='POURCENTAGE', taux=5), 'base'),
                               (version(mode='POURCENTAGE', taux=5, base='ITS'), 'base'),            # calculée après elle
                               (version(mode='FORMULE', formule='SAL_BASE *'), 'formule'),
                               (version(mode='FORMULE', formule='SALAIRE_DE_BASE * 0.05'), 'formule'),    # donnée inconnue
                               (version(mode='FORMULE', formule='__import__("os")'), 'formule')):
            with self.assertRaises(ValidationError) as erreur:
                refusee.full_clean()
            self.assertIn(champ, erreur.exception.message_dict)

    def test_le_referentiel_livre_est_calculable(self):
        """Chaque formule livrée ne s'appuie que sur des données connues et des rubriques de séquence inférieure."""
        for version in VersionRubrique.objects.select_related('rubrique'):
            version.full_clean()
        self.assertEqual({st.code: st.rubriques.count() for st in StructurePaie.objects.all()}, {'MENSUEL': 25, 'HORAIRE': 24})
        bareme = BaremeImpot.objects.get()
        self.assertEqual((bareme.tranches.count(), [r.montant for r in bareme.reductions.filter(parts__in=(1, 3, 5))]),
                         (6, [0, 22000, 44000]))


class Bulletins(Base):
    """Écran 7.3 — le bulletin suit la cascade du § 7.3.2 : salaire de base, primes, brut, cotisations sociales, net
    imposable, impôt, autres retenues, net à payer.

    Koffi, marié, deux enfants (trois parts), est au mois à 400 000 F depuis le 1er janvier 2022 : en mars 2026 il a
    quatre ans d'ancienneté, soit une prime de 4 % de son salaire de base.
    """
    MARS, AVRIL = date(2026, 3, 1), date(2026, 4, 1)

    def setUp(self):
        self.koffi = self.salarie('Koffi Yao', date(2022, 1, 1), 400000, situation='MARIE', enfants=2,
                                  centre_cout=CentreCout.objects.get(code='PROD-U01'), usine=Usine.objects.get(code='U01'))
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 1, 5))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def periode(self, mois=MARS):
        return PeriodePaie.objects.get_or_create(mois=mois)[0]

    def bulletin(self, salarie=None, mois=MARS):
        return paie.calculer(self.periode(mois), salarie or self.koffi)

    def lignes(self, bulletin):
        return {l.rubrique.code: l.montant for l in bulletin.lignes.all()}

    def absence(self, salarie, code, debut, fin):
        """Une absence approuvée par tout son circuit."""
        from rh.models import DemandeAbsence, TypeAbsence
        demande = DemandeAbsence.objects.create(salarie=salarie, type_absence=TypeAbsence.objects.get(code=code),
                                                date_debut=debut, date_fin=fin)
        s.soumettre_demande(demande)
        while demande.statut in DemandeAbsence.EN_ATTENTE:
            s.approuver_demande(demande)
        return demande

    def reprise(self, salarie, jours, le='2025-12-31'):
        from rh.models import TypeAbsence
        s.ajuster_solde(salarie, None, {'type': TypeAbsence.objects.get(code='CONGE-ANNUEL').pk, 'nature': 'INITIAL',
                                        'jours': str(jours), 'date': le, 'motif': 'Reprise des soldes'})

    def test_la_cascade_du_bulletin_d_un_salarie_au_mois(self):
        b = self.bulletin()
        self.assertEqual((b.numero, b.statut, b.contrat.salarie, b.structure.code), ('BUL-2026-00001', 'CALCULE', self.koffi, 'MENSUEL'))
        # Rubrique par rubrique : (base, taux, montant). Une rubrique sans montant n'apparaît pas.
        self.assertEqual([(l.rubrique.code, l.base, l.taux, l.montant) for l in b.lignes.all()], [
            ('SAL_BASE', None, None, 400000), ('PRIM_ANCIENNETE', None, None, 16000), ('PRIM_TRANSPORT', None, None, 30000),
            ('CNPS_RETRAITE', 416000, D('6.3'), 26208),                  # le transport n'est pas soumis à cotisations
            ('ITS', None, None, 35856),                                  # 57 856 d'impôt brut − 22 000 pour trois parts
            ('CNPS_RETRAITE_PAT', 416000, D('7.7'), 32032),
            ('CNPS_PF', 70000, 5, 3500), ('CNPS_AT', 70000, 2, 1400),    # bases plafonnées à 70 000 F
            ('FDFP_TA', 416000, D('0.4'), 1664), ('FDFP_FPC', 416000, D('1.2'), 4992)])  # taxes du FDFP, sur le brut imposable
        self.assertEqual((b.brut, b.brut_cotisable, b.brut_imposable, b.cotisations_salariales, b.net_imposable, b.impot,
                          b.autres_retenues, b.net_a_payer, b.charges_patronales, b.cout_total()),
                         (446000, 416000, 416000, 26208, 389792, 35856, 0, 383936, 43588, 489588))
        self.assertEqual((b.donnees['ANCIENNETE_ANNEES'], b.donnees['PARTS'], b.donnees['PRORATA']), ('4', '3', '1'))
        self.assertEqual(paie.resume_du_mois(b), [('Parts fiscales', 3)])
        self.assertEqual([(l.rubrique.code, l.gain(), l.retenue(), l.part_patronale()) for l in b.lignes.filter(sequence__in=(10, 50, 80))],
                         [('SAL_BASE', 400000, None, None), ('CNPS_RETRAITE', None, 26208, None),
                          ('CNPS_RETRAITE_PAT', None, None, 32032)])
        ligne = b.lignes.get(rubrique__code='CNPS_RETRAITE')
        self.assertEqual((ligne.version, ligne.nature, ligne.categorie, ligne.libelle),
                         (self.rubrique('CNPS_RETRAITE').versions.get(), 'RETENUE', 'COTISATION_SALARIALE',
                          'CNPS — retraite, part salariale'))

    def test_le_contrat_designe_sa_structure_de_paie(self):
        """§ 7.3.2 — à défaut, le contrat suit la structure par défaut de son mode de rémunération."""
        cadres = StructurePaie.objects.create(code='CADRES', libelle='Cadres au forfait', mode='MENSUEL')
        cadres.rubriques.set(RubriquePaie.objects.filter(code__in=('SAL_BASE', 'CNPS_RETRAITE', 'ITS')))
        self.assertEqual(self.bulletin().structure.code, 'MENSUEL')
        contrat = Contrat.objects.get(salarie=self.koffi)
        contrat.structure = cadres
        contrat.full_clean()
        contrat.save()
        b = self.bulletin()
        self.assertEqual((b.structure, self.lignes(b)), (cadres, {'SAL_BASE': 400000, 'CNPS_RETRAITE': 25200, 'ITS': 32708}))
        # La structure d'un contrat est de son mode de rémunération ; un mode n'a qu'une structure par défaut.
        contrat.structure = StructurePaie.objects.get(code='HORAIRE')
        with self.assertRaises(ValidationError) as erreur:
            contrat.full_clean()
        self.assertIn('structure', erreur.exception.message_dict)
        with self.assertRaises(ValidationError) as erreur:
            StructurePaie(code='AUTRE', libelle='Autre structure au mois', mode='MENSUEL', par_defaut=True).full_clean()
        self.assertIn('par_defaut', erreur.exception.message_dict)
        StructurePaie.objects.get(code='MENSUEL').full_clean()           # elle-même reste valide
        # Sans structure désignée ni structure par défaut, le bulletin ne se calcule pas.
        Contrat.objects.filter(salarie=self.koffi).update(structure=None)
        StructurePaie.objects.filter(code='MENSUEL').update(actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'structure de paie'):
            self.bulletin()

    def test_un_changement_de_taux_ne_touche_que_les_paies_posterieures_a_sa_date_d_effet(self):
        """RG-7.4 — la part salariale de la retraite passe de 6,3 % à 6,5 % au 1er avril."""
        mars = self.bulletin()
        VersionRubrique.objects.create(rubrique=self.rubrique('CNPS_RETRAITE'), date_effet=self.AVRIL, mode='POURCENTAGE',
                                       taux=D('6.5'), base='BRUT_COTISABLE', plafond=1647315)
        self.assertEqual(self.lignes(self.bulletin())['CNPS_RETRAITE'], 26208)           # mars recalculé : toujours 6,3 %
        avril = self.bulletin(mois=self.AVRIL)
        self.assertEqual((self.lignes(avril)['CNPS_RETRAITE'], avril.lignes.get(rubrique__code='CNPS_RETRAITE').taux),
                         (27040, D('6.5')))
        # Validé, un bulletin n'est plus jamais recalculé, même si sa rubrique change encore.
        self.approuver(self.periode())
        with self.assertRaisesMessage(ErreurMetier, 'validée'):
            self.bulletin()
        self.assertEqual(self.lignes(Bulletin.objects.get(pk=mars.pk))['CNPS_RETRAITE'], 26208)
        self.assertTrue(self.rubrique('CNPS_RETRAITE').versions.get(date_effet=date(2024, 1, 1)).utilisee())

    def test_les_elements_individuels_fixes_et_variables(self):
        """Indemnité de logement permanente ; prime exceptionnelle et acompte pour le seul mois de mars."""
        for code, montant, fin in (('PRIM_LOGEMENT', 50000, None), ('PRIM_EXCEPT', 100000, self.MARS), ('ACOMPTE', 60000, self.MARS)):
            ElementPaie.objects.create(salarie=self.koffi, rubrique=self.rubrique(code), montant=montant,
                                       mois_debut=date(2026, 1, 15) if fin is None else self.MARS, mois_fin=fin)
        mars, avril = self.bulletin(), self.bulletin(mois=self.AVRIL)
        self.assertEqual({c: m for c, m in self.lignes(mars).items() if c in ('PRIM_LOGEMENT', 'PRIM_EXCEPT', 'ACOMPTE')},
                         {'PRIM_LOGEMENT': 50000, 'PRIM_EXCEPT': 100000, 'ACOMPTE': 60000})
        self.assertEqual((mars.brut, mars.cotisations_salariales, mars.net_imposable, mars.impot, mars.autres_retenues,
                          mars.net_a_payer), (596000, 35658, 530342, 65372, 60000, 434970))
        self.assertEqual((sorted(set(self.lignes(mars)) - set(self.lignes(avril))), avril.brut, avril.net_a_payer),
                         (['ACOMPTE', 'PRIM_EXCEPT'], 496000, 420947))
        # Deux éléments de la même rubrique s'additionnent ; un net négatif arrête le calcul.
        ElementPaie.objects.create(salarie=self.koffi, rubrique=self.rubrique('ACOMPTE'), montant=40000, mois_debut=self.MARS,
                                   mois_fin=self.MARS)
        self.assertEqual(self.lignes(self.bulletin())['ACOMPTE'], 100000)
        ElementPaie.objects.create(salarie=self.koffi, rubrique=self.rubrique('SAISIE_ARRET'), montant=900000,
                                   mois_debut=self.MARS, mois_fin=self.MARS)
        with self.assertRaisesMessage(ErreurMetier, 'net à payer négatif'):
            self.bulletin()
        # Une saisie qui prend exactement tout le net laisse un bulletin valable, à zéro.
        ElementPaie.objects.filter(rubrique__code='SAISIE_ARRET').update(montant=394970)
        self.assertEqual(self.bulletin().net_a_payer, 0)

    def test_le_salaire_est_proratise_a_la_presence_dans_le_mois(self):
        entrant = self.salarie('Awa Koné', date(2026, 3, 16), 400000)    # seize jours sur trente et un ; une part
        b = self.bulletin(entrant)
        self.assertEqual((self.lignes(b)['SAL_BASE'], 'PRIM_ANCIENNETE' in self.lignes(b), b.brut, b.cotisations_salariales,
                          b.impot, b.net_a_payer), (206452, False, 236452, 13006, 18951, 204495))
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            self.bulletin(entrant, date(2026, 2, 1))                     # pas encore embauchée en février

    def test_conges_payes_et_absences_non_remunerees(self):
        """Mars et avril 2026 comptent 26 jours ouvrables. Le congé payé maintient le salaire : son absence et son
        indemnité s'annulent ; le congé sans solde est retenu."""
        self.reprise(self.koffi, 20)
        self.absence(self.koffi, 'CONGE-ANNUEL', date(2026, 3, 9), date(2026, 3, 22))    # douze jours ouvrables
        self.absence(self.koffi, 'SANS-SOLDE', date(2026, 4, 6), date(2026, 4, 11))      # six jours ouvrables
        mars, avril = self.bulletin(), self.bulletin(mois=self.AVRIL)
        self.assertEqual(({c: m for c, m in self.lignes(mars).items() if c in ('SAL_BASE', 'ABS_CONGES', 'IND_CONGES', 'ABSENCES')},
                          mars.brut, mars.donnees['JOURS_CONGES']),
                         ({'SAL_BASE': 400000, 'ABS_CONGES': -184615, 'IND_CONGES': 184615}, 446000, '12'))
        self.assertEqual(({c: m for c, m in self.lignes(avril).items() if c in ('SAL_BASE', 'ABS_CONGES', 'IND_CONGES', 'ABSENCES')},
                          avril.brut, avril.donnees['JOURS_NON_PAYES']),
                         ({'SAL_BASE': 400000, 'ABSENCES': -92308}, 353692, '6'))
        # Les absences de Koffi ne regardent que son bulletin.
        collegue = self.bulletin(self.salarie('Awa Koné', date(2025, 1, 1), 300000), self.AVRIL)
        self.assertEqual((collegue.donnees['JOURS_NON_PAYES'], collegue.brut), ('0', 330000))

    def test_un_maintien_partiel_ne_retient_que_la_part_non_maintenue(self):
        """Cinq jours ouvrés d'absence maintenue à 60 % en mai 2026, qui compte 21 jours ouvrés : 2 jours non payés."""
        from rh.models import TypeAbsence
        TypeAbsence.objects.create(code='SOINS', libelle='Soins d\'un enfant malade', famille='ABSENCE', decompte='OUVRES',
                                   traitement='PARTIEL', taux_maintien=60)
        self.absence(self.koffi, 'SOINS', date(2026, 5, 4), date(2026, 5, 8))
        b = self.bulletin(mois=date(2026, 5, 1))
        self.assertEqual((self.lignes(b)['ABSENCES'], b.donnees['JOURS_NON_PAYES']), (-38095, '2'))

    def test_le_bulletin_d_un_salarie_a_l_heure_se_calcule_sur_sa_feuille_de_pointage_validee(self):
        """Adjoua, 1 200 F de l'heure, équipe du matin (7 h 30 par jour, du lundi au samedi). Février 2026 : 21 journées
        pointées dont une avec 2 h 30 de plus, un dimanche travaillé 4 heures, un lundi férié, deux jours de congé."""
        from rh.models import JourFerie
        adjoua = self.salarie('Adjoua Kouadio', date(2023, 5, 2), 1200, mode='HORAIRE', horaire=Horaire.objects.get(code='EQUIPE-A'),
                              enfants=1)
        JourFerie.objects.create(date=date(2026, 2, 16), libelle='Jour chômé')
        self.reprise(adjoua, 20)
        self.absence(adjoua, 'CONGE-ANNUEL', date(2026, 2, 23), date(2026, 2, 24))
        heure = lambda jour, h, m: timezone.make_aware(datetime.combine(jour, time(h, m)))        # noqa: E731
        for j in [j for j in range(2, 29) if j not in (8, 15, 16, 22, 23, 24)]:
            jour = date(2026, 2, j)
            s.pointer(adjoua, heure(jour, 5, 55), 'ENTREE')
            s.pointer(adjoua, heure(jour, 16, 30) if j == 2 else heure(jour, 14, 2), 'SORTIE')
        dimanche = date(2026, 2, 8)
        s.accepter_pointage(s.pointer(adjoua, heure(dimanche, 6, 0), 'ENTREE'))          # hors horaire : retenu par le responsable
        s.pointer(adjoua, heure(dimanche, 10, 0), 'SORTIE')
        self.horloge.return_value = date(2026, 3, 2)
        fevrier = date(2026, 2, 1)
        with self.assertRaisesMessage(ErreurMetier, 'feuille de pointage'):
            self.bulletin(adjoua, fevrier)                               # RG-7.1 : pas de paie sans feuille validée
        feuille = s.feuille_du_mois(adjoua, fevrier)
        s.controler_feuille(feuille)
        s.valider_feuille(feuille)
        b = self.bulletin(adjoua, fevrier)
        self.assertEqual({c: b.donnees[c] for c in ('HEURES_NORMALES', 'HS_RANG1', 'HS_RANG2', 'HS_REPOS', 'HEURES_FERIEES',
                                                    'HEURES_ABSENCE_PAYEES', 'ANCIENNETE_ANNEES', 'PARTS')},
                         {'HEURES_NORMALES': '157.5', 'HS_RANG1': '2.5', 'HS_RANG2': '0', 'HS_REPOS': '4', 'HEURES_FERIEES': '7.5',
                          'HEURES_ABSENCE_PAYEES': '15', 'ANCIENNETE_ANNEES': '2', 'PARTS': '1.5'})
        self.assertEqual(self.lignes(b), {
            'SAL_HEURES': 189000, 'ABS_PAYEES': 18000, 'FERIES': 9000, 'HS_15': 3450, 'HS_75': 8400, 'PRIM_ANCIENNETE': 4160,
            'PRIM_TRANSPORT': 30000, 'CNPS_RETRAITE': 14617, 'ITS': 17283, 'CNPS_RETRAITE_PAT': 17865, 'CNPS_PF': 3500,
            'CNPS_AT': 1400, 'FDFP_TA': 928, 'FDFP_FPC': 2784})          # 0,4 % et 1,2 % de 232 010 F imposables
        self.assertEqual((b.structure.code, b.brut, b.net_imposable, b.net_a_payer, b.charges_patronales),
                         ('HORAIRE', 262010, 217393, 230110, 26477))
        # Le bulletin remis au salarié rappelle l'essentiel du mois, sans les données à zéro.
        self.assertEqual(paie.resume_du_mois(b), [('Heures travaillées', 164), ('dont heures supplémentaires', D('6.5')),
                                                  ('Jours de congé payé', 2), ('Parts fiscales', D('1.5'))])

    def test_le_dernier_bulletin_indemnise_les_conges_acquis_et_non_pris(self):
        """RG-7.2 — Koffi démissionne le 20 mars avec dix jours de congé ; mars lui en acquiert encore 1,44 (17 jours
        ouvrables sur 26). L'indemnité compensatrice : 11,44 jours au salaire journalier de 400 000 ÷ 26."""
        from rh.models import MouvementConge, TypeAbsence
        self.reprise(self.koffi, 10, '2026-02-28')
        s.terminer_contrat(Contrat.objects.get(salarie=self.koffi), None, {'date': '2026-03-20', 'motif': 'DEMISSION'})
        self.horloge.return_value = date(2026, 4, 2)
        b = self.bulletin()
        self.assertEqual((b.donnees['JOURS_CONGES_DUS'], self.lignes(b)['SAL_BASE'], self.lignes(b)['PRIM_ANCIENNETE'],
                          self.lignes(b)['IND_CONGES_DUS'], b.brut, b.net_a_payer),
                         ('11.44', 258065, 10323, 176000, 474388, 404950))
        annuel = TypeAbsence.objects.get(code='CONGE-ANNUEL')
        self.assertEqual(s.solde(self.koffi, annuel)['solde'], D('11.44'))               # tant que la paie n'est pas validée
        self.approuver(self.periode())
        indemnite = MouvementConge.objects.get(nature='INDEMNITE')
        self.assertEqual((indemnite.jours, indemnite.date, s.solde(self.koffi, annuel)['solde']), (D('-11.44'), date(2026, 3, 20), 0))
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            self.bulletin(mois=self.AVRIL)                               # plus de contrat en avril

    def test_un_rappel_ou_une_reprise_de_salaire_regularise_un_mois_deja_valide(self):
        """Deux jours sans solde de mars connus après la validation de sa paie : 400 000 × 2 ÷ 26 sont repris en avril."""
        rappel = self.rubrique('RAPPEL')

        def element(rubrique, montant):
            return ElementPaie(salarie=self.koffi, rubrique=rubrique, montant=montant, mois_debut=self.AVRIL, mois_fin=self.AVRIL)
        for refuse, message in ((element(rappel, 0), 'Indiquez un montant'), (element(self.rubrique('ACOMPTE'), 0), 'Indiquez un montant'),
                                (element(self.rubrique('ACOMPTE'), -30769), 'gain déguisé')):     # une retenue négative serait un gain
            with self.assertRaisesMessage(ValidationError, message):
                refuse.full_clean()
        reprise = element(rappel, -30769)
        reprise.full_clean()
        reprise.save()
        avril = self.bulletin(mois=self.AVRIL)
        self.assertEqual((self.lignes(avril)['RAPPEL'], avril.brut, avril.brut_cotisable, avril.net_a_payer),
                         (-30769, 415231, 385231, 361159))               # cotisations et impôt suivent le brut réduit

    def test_les_jours_de_mission_d_un_salarie_a_l_heure_sont_payes_a_son_horaire(self):
        """En mission, on ne pointe pas (§ 7.2.6) : les heures de l'horaire de ces jours sont payées. Février 2026,
        vingt jours ouvrés de huit heures à 1 000 F, dont deux en mission."""
        from rh import missions
        from rh.models import OrdreMission
        lassina = self.salarie('Lassina Ouattara', date(2025, 6, 2), 1000, mode='HORAIRE', horaire=Horaire.objects.get(code='JOURNEE'))
        mission = OrdreMission.objects.create(missionnaire=lassina, objet='Convoyage', destination='San-Pédro',
                                              date_debut=date(2026, 2, 10), date_fin=date(2026, 2, 11))
        missions.soumettre(mission)
        missions.approuver(mission)
        heure = lambda jour, h, m: timezone.make_aware(datetime.combine(jour, time(h, m)))        # noqa: E731
        for j in range(1, 29):
            jour = date(2026, 2, j)
            if jour.weekday() < 5 and j not in (10, 11):
                s.pointer(lassina, heure(jour, 7, 25), 'ENTREE')
                s.pointer(lassina, heure(jour, 16, 30), 'SORTIE')
        self.horloge.return_value = date(2026, 3, 2)
        fevrier = date(2026, 2, 1)
        feuille = s.feuille_du_mois(lassina, fevrier)
        s.controler_feuille(feuille)
        s.valider_feuille(feuille)
        b = self.bulletin(lassina, fevrier)
        self.assertEqual((b.donnees['HEURES_NORMALES'], b.donnees['HEURES_MISSION'], self.lignes(b)['SAL_HEURES']),
                         ('144', '16', 160000))

    def pointer(self, salarie, jours, sortie=(16, 30), tard=()):
        """Entrée à 7 h 25 et sortie à l'heure dite pour chacun de ces jours ; `tard` : les jours de sortie à 18 h 30."""
        for jour in jours:
            s.pointer(salarie, timezone.make_aware(datetime.combine(jour, time(7, 25))), 'ENTREE')
            s.pointer(salarie, timezone.make_aware(datetime.combine(jour, time(18, 30) if jour.day in tard else time(*sortie))), 'SORTIE')

    def feuille_validee(self, salarie, mois):
        feuille = s.feuille_du_mois(salarie, mois)
        s.controler_feuille(feuille)
        s.valider_feuille(feuille)
        return feuille

    def test_les_heures_supplementaires_d_un_salarie_au_mois_suivent_leur_rang(self):
        """Koffi, au mois et soumis au pointage, fait huit heures de plus la même semaine de mars 2026 : six au premier
        rang, deux au second. Son taux horaire : 400 000 ÷ 173,33."""
        Contrat.objects.filter(salarie=self.koffi).update(horaire=Horaire.objects.get(code='JOURNEE'))
        self.pointer(self.koffi, [date(2026, 3, j) for j in range(1, 32) if date(2026, 3, j).weekday() < 5], tard=(9, 10, 11, 12))
        self.horloge.return_value = date(2026, 4, 2)
        self.feuille_validee(self.koffi, self.MARS)
        b = self.bulletin()
        self.assertEqual({c: b.donnees[c] for c in ('HEURES_TRAVAILLEES', 'HEURES_NORMALES', 'HS_RANG1', 'HS_RANG2')},
                         {'HEURES_TRAVAILLEES': '184', 'HEURES_NORMALES': '176', 'HS_RANG1': '6', 'HS_RANG2': '2'})
        lignes = self.lignes(b)
        self.assertEqual((lignes['SAL_BASE'], lignes['HS_15'], lignes['HS_50'], 'HS_75' in lignes), (400000, 15923, 6923, False))
        self.assertEqual(paie.resume_du_mois(b)[:2], [('Heures travaillées', 184), ('dont heures supplémentaires', 8)])

    def test_les_jours_feries_chomes_sont_payes_a_l_horaire_du_salarie_present(self):
        """Lassina, 1 000 F de l'heure en journée, embauché le lundi 16 février 2026. Le vendredi 20, férié, lui est payé ;
        ni le vendredi 13, d'avant son embauche, ni le dimanche 22, qu'il n'aurait pas travaillé."""
        from rh.models import JourFerie
        lassina = self.salarie('Lassina Ouattara', date(2026, 2, 16), 1000, mode='HORAIRE', horaire=Horaire.objects.get(code='JOURNEE'))
        JourFerie.objects.bulk_create([JourFerie(date=date(2026, 2, j), libelle='Jour chômé') for j in (13, 20, 22)])
        self.pointer(lassina, [date(2026, 2, j) for j in (16, 17, 18, 19, 23, 24, 25, 26, 27)])
        self.horloge.return_value = date(2026, 3, 2)
        fevrier = date(2026, 2, 1)
        self.feuille_validee(lassina, fevrier)
        b = self.bulletin(lassina, fevrier)
        self.assertEqual((b.donnees['HEURES_NORMALES'], b.donnees['HEURES_FERIEES'], self.lignes(b)['SAL_HEURES'],
                          self.lignes(b)['FERIES']), ('72', '8', 72000, 8000))

    def test_une_rubrique_dont_la_base_manque_a_la_structure_arrete_le_calcul(self):
        """Une prime assise sur le salaire des heures n'a pas de base dans la structure du personnel au mois."""
        nuit = RubriquePaie.objects.create(code='PRIME_NUIT', libelle='Prime de nuit', nature='GAIN', categorie='INDEMNITE', sequence=35,
                                           compte_charge=self.rubrique('PRIM_EXCEPT').compte_charge)
        version = VersionRubrique.objects.create(rubrique=nuit, date_effet=date(2024, 1, 1), mode='POURCENTAGE', taux=10,
                                                 base='SAL_HEURES')
        StructurePaie.objects.get(code='MENSUEL').rubriques.add(nuit)
        with self.assertRaisesMessage(ErreurMetier, 'Rubrique PRIME_NUIT : la base « SAL_HEURES »'):
            self.bulletin()
        version.mode, version.formule = 'FORMULE', 'SAL_HEURES * 0.1'
        version.save()
        with self.assertRaisesMessage(ErreurMetier, 'Rubrique PRIME_NUIT : Donnée inconnue : SAL_HEURES'):
            self.bulletin()

    def test_un_element_joue_a_partir_de_son_premier_mois_et_une_rubrique_desactivee_ne_se_calcule_plus(self):
        ElementPaie.objects.create(salarie=self.koffi, rubrique=self.rubrique('PRIM_RENDEMENT'), montant=20000, mois_debut=self.AVRIL)
        self.assertEqual(['PRIM_RENDEMENT' in self.lignes(self.bulletin(mois=mois)) for mois in (self.MARS, self.AVRIL, date(2026, 5, 1))],
                         [False, True, True])
        RubriquePaie.objects.filter(code__in=('PRIM_TRANSPORT', 'SAISIE_ARRET')).update(actif=False)
        self.assertEqual(('PRIM_TRANSPORT' in self.lignes(self.bulletin()), self.bulletin().brut), (False, 416000))
        self.assertEqual(sorted(r.code for r in paie.rubriques_saisies()), ['PRIM_EXCEPT', 'PRIM_LOGEMENT', 'PRIM_RENDEMENT', 'RAPPEL'])

    def test_l_indemnite_de_conges_attend_le_mois_de_la_sortie(self):
        """Un contrat qui s'achève le mois suivant n'est pas encore une sortie ; son dernier jour, fût-il le dernier
        du mois, en est une : 10 jours repris et 2,2 acquis en avril, à 400 000 ÷ 26 par jour."""
        self.reprise(self.koffi, 10, '2026-02-28')
        s.terminer_contrat(Contrat.objects.get(salarie=self.koffi), None, {'date': '2026-04-30', 'motif': 'DEMISSION'})
        self.horloge.return_value = date(2026, 5, 4)
        mars, avril = self.bulletin(), self.bulletin(mois=self.AVRIL)
        self.assertEqual((mars.donnees['JOURS_CONGES_DUS'], 'IND_CONGES_DUS' in self.lignes(mars)), ('0', False))
        self.assertEqual((avril.donnees['JOURS_CONGES_DUS'], self.lignes(avril)['IND_CONGES_DUS']), ('12.2', 187692))

    def test_une_permission_remuneree_ne_change_rien_au_bulletin(self):
        """Trois jours de permission pour mariage, salaire maintenu : ni retenue, ni indemnité de congés payés."""
        self.absence(self.koffi, 'PERM-MARIAGE', date(2026, 3, 9), date(2026, 3, 11))
        b = self.bulletin()
        self.assertEqual((sorted(self.lignes(b)), b.donnees['JOURS_CONGES'], b.donnees['JOURS_NON_PAYES'], b.brut, b.net_a_payer),
                         (['CNPS_AT', 'CNPS_PF', 'CNPS_RETRAITE', 'CNPS_RETRAITE_PAT', 'FDFP_FPC', 'FDFP_TA', 'ITS', 'PRIM_ANCIENNETE',
                           'PRIM_TRANSPORT', 'SAL_BASE'], '0', '0', 446000, 383936))


class Periode(Base):
    """La paie du mois : préparée par le service RH, approuvée par la direction, comptabilisée et payée par la comptabilité."""
    MARS = date(2026, 3, 1)

    def setUp(self):
        self.koffi = self.salarie('Koffi Yao', date(2022, 1, 1), 400000, situation='MARIE', enfants=2,
                                  centre_cout=CentreCout.objects.get(code='PROD-U01'), usine=Usine.objects.get(code='U01'))
        self.periode = PeriodePaie.objects.create(mois=self.MARS)
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 28))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def test_la_preparation_calcule_le_bulletin_de_chaque_salarie_en_poste(self):
        self.salarie('Awa Koné', date(2026, 3, 16), 300000)
        self.salarie('Recrue d\'avril', date(2026, 4, 1), 300000)
        self.salarie('Adjoua Kouadio', date(2023, 5, 2), 1200, mode='HORAIRE', horaire=Horaire.objects.get(code='EQUIPE-A'))
        with self.assertRaises(ErreurMetier):
            paie.preparer(self.periode, self.comptable)                  # la paie se prépare au service RH
        message = paie.preparer(self.periode, self.rh)
        self.assertEqual(sorted(b.salarie.nom for b in self.periode.bulletins.all()), ['Awa Koné', 'Koffi Yao'])
        self.assertIn('2 bulletin(s)', message)
        self.assertIn('Adjoua Kouadio', message)                         # en attente : sa feuille de pointage n'est pas validée
        numeros = sorted(self.periode.bulletins.values_list('numero', flat=True))
        paie.preparer(self.periode, self.rh)                             # relancer recalcule, sans rien dupliquer
        self.assertEqual(sorted(self.periode.bulletins.values_list('numero', flat=True)), numeros)
        self.assertEqual((self.periode.effectif(), self.periode.brut(), self.periode.net_a_payer()),
                         (2, 446000 + 184839, 383936 + 163871))
        with self.assertRaisesMessage(ErreurMetier, 'Sans bulletin ce mois-ci : Adjoua Kouadio'):
            paie.soumettre(self.periode, self.rh)                        # personne n'est oublié
        with self.assertRaisesMessage(ErreurMetier, 'Aucun bulletin'):
            paie.soumettre(PeriodePaie.objects.create(mois=date(2025, 1, 1)), self.rh)

    def test_la_paie_validee_se_comptabilise_avec_son_imputation_analytique_puis_se_paie(self):
        from core.models import CompteTresorerie, EcritureAnalytique, LigneEcriture, MouvementTresorerie
        paie.preparer(self.periode, self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'validée'):
            paie.comptabiliser(self.periode, self.comptable, {})         # pas avant l'approbation
        self.approuver(self.periode)
        self.assertEqual((self.periode.statut, self.periode.valide_par, set(self.periode.bulletins.values_list('statut', flat=True))),
                         ('VALIDEE', self.dg, {'VALIDE'}))
        with self.assertRaises(ErreurMetier):
            paie.comptabiliser(self.periode, self.rh, {})                # l'écriture revient à la comptabilité
        with self.assertRaisesMessage(ErreurMetier, 'comptabilisée avant'):
            paie.payer(self.periode, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-XOF').pk})
        # Un compte de trésorerie en devises ou désactivé ne paie pas les salaires — ni avant leur écriture.
        from core.models import CompteTresorerie
        mobile = CompteTresorerie.objects.get(code='MOMO')
        paie.comptabiliser(self.periode, self.comptable, {'date': '2026-03-30'})
        piece = self.periode.ecriture
        self.assertEqual((self.periode.statut, piece.journal.code, piece.date, piece.piece), ('COMPTABILISEE', 'PAI', date(2026, 3, 30),
                                                                                              'PAIE-2026-03'))
        CompteTresorerie.objects.filter(pk=mobile.pk).update(actif=False)
        for refuse in (mobile, CompteTresorerie.objects.get(code='BQ-USD')):
            with self.assertRaisesMessage(ErreurMetier, 'compte de caisse ou de banque en XOF'):
                paie.payer(self.periode, self.comptable, {'compte_tresorerie': refuse.pk})
        self.assertEqual(sorted((l.compte.numero, l.tiers, l.debit, l.credit) for l in piece.lignes.all()), [
            ('422', self.koffi, 0, 383936),                              # net à payer, au nom du salarié
            ('4311', None, 0, 3500), ('4312', None, 0, 1400), ('4313', None, 0, 58240),          # CNPS : 26 208 + 32 032 de retraite
            ('4428', None, 0, 6656),                                     # FDFP : 1 664 + 4 992
            ('4472', None, 0, 35856),
            ('6414', None, 1664, 0), ('6415', None, 4992, 0),
            ('6611', None, 400000, 0), ('6612', None, 16000, 0), ('6634', None, 30000, 0), ('6641', None, 36932, 0)])
        # Les charges de personnel vont à l'atelier du contrat : elles alimentent le coût complet (module 9).
        analytique = EcritureAnalytique.objects.filter(piece='PAIE-2026-03')
        self.assertEqual((sum(a.montant for a in analytique), {(a.centre_cout.code, a.usine.code, a.activite) for a in analytique}),
                         (489588, {('PROD-U01', 'U01', 'USINAGE')}))
        with self.assertRaises(ErreurMetier):
            paie.comptabiliser(self.periode, self.comptable, {})         # une seule fois
        # Paiement : la dette envers chaque salarié est soldée et lettrée, la banque ne voit qu'un mouvement.
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        with self.assertRaises(ErreurMetier):
            paie.payer(self.periode, self.rh, {'compte_tresorerie': banque.pk})
        with self.assertRaisesMessage(ErreurMetier, 'compte'):
            paie.payer(self.periode, self.comptable, {})
        paie.payer(self.periode, self.comptable, {'compte_tresorerie': banque.pk, 'date': '2026-04-02', 'reference': 'VIR-0326'})
        self.periode.refresh_from_db()
        self.assertEqual((self.periode.statut, self.periode.date_paiement, self.periode.compte_tresorerie),
                         ('PAYEE', date(2026, 4, 2), banque))
        dues = LigneEcriture.objects.filter(tiers=self.koffi, compte__numero='422')
        self.assertEqual((sum(l.debit - l.credit for l in dues), dues.exclude(lettrage='').count()), (0, 2))
        mouvement = MouvementTresorerie.objects.get(reference='VIR-0326')
        self.assertEqual((mouvement.montant, mouvement.compte_tresorerie, mouvement.date), (-383936, banque, date(2026, 4, 2)))
        with self.assertRaisesMessage(ErreurMetier, 'déjà payée'):
            paie.payer(self.periode, self.comptable, {'compte_tresorerie': banque.pk})

    def test_les_salaires_a_payer_figurent_au_planning_de_tresorerie(self):
        """§ 8.6 — le net d'une paie validée est un décaissement à venir, à la fin du mois, tant qu'il n'est pas payé."""
        from compta import services as cs
        from core.models import CompteTresorerie
        personnel = lambda: [(jour, montant) for jour, _, nature, montant, *_ in cs.flux_prevus(date(2026, 3, 1))     # noqa: E731
                             if nature == 'Personnel']
        paie.preparer(self.periode, self.rh)
        paie.soumettre(self.periode, self.rh)
        self.assertEqual(personnel(), [])                                # pas encore un engagement
        paie.valider(self.periode, self.dg)
        self.assertEqual(personnel(), [(date(2026, 3, 31), 383936)])
        paie.comptabiliser(self.periode, self.comptable, {})
        self.assertEqual(personnel(), [(date(2026, 3, 31), 383936)])
        paie.payer(self.periode, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-XOF').pk})
        self.assertEqual(personnel(), [])

    def test_une_rubrique_sans_compte_arrete_l_ecriture_de_paie(self):
        from core.models import Ecriture
        paie.preparer(self.periode, self.rh)
        self.approuver(self.periode)
        transport, impot = self.rubrique('PRIM_TRANSPORT'), self.rubrique('ITS')
        RubriquePaie.objects.filter(pk=transport.pk).update(compte_charge=None)
        with self.assertRaisesMessage(ErreurMetier, 'Rubrique PRIM_TRANSPORT : le compte débité'):
            paie.comptabiliser(self.periode, self.comptable, {})
        RubriquePaie.objects.filter(pk=transport.pk).update(compte_charge=transport.compte_charge)
        RubriquePaie.objects.filter(pk=impot.pk).update(compte_tiers=None)
        with self.assertRaisesMessage(ErreurMetier, 'Rubrique ITS : le compte crédité'):
            paie.comptabiliser(self.periode, self.comptable, {})
        self.assertEqual((PeriodePaie.objects.get(pk=self.periode.pk).statut, Ecriture.objects.filter(piece='PAIE-2026-03').count()),
                         ('VALIDEE', 0))

    def test_un_bulletin_a_zero_n_entre_pas_dans_le_paiement(self):
        """Une saisie-arrêt prend tout le net d'Awa (276 069 F) : rien ne lui est payé, la somme est due au créancier."""
        from core.models import LigneEcriture, MouvementTresorerie
        awa = self.salarie('Awa Koné', date(2025, 1, 1), 300000)
        ElementPaie.objects.create(salarie=awa, rubrique=self.rubrique('SAISIE_ARRET'), montant=276069, mois_debut=self.MARS,
                                   mois_fin=self.MARS)
        paie.preparer(self.periode, self.rh)
        self.approuver(self.periode)
        paie.comptabiliser(self.periode, self.comptable, {})
        paie.payer(self.periode, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-XOF').pk,
                                                  'reference': 'VIR-0326'})
        saisie = LigneEcriture.objects.get(compte__numero='427')
        self.assertEqual((self.periode.bulletins.get(salarie=awa).net_a_payer, saisie.credit, saisie.tiers,
                          MouvementTresorerie.objects.get(reference='VIR-0326').montant,
                          LigneEcriture.objects.filter(tiers=awa, ecriture__journal__code='TRE').count()),
                         (0, 276069, None, -383936, 0))

    def test_la_direction_rouvre_une_paie_validee_tant_qu_elle_n_est_pas_comptabilisee(self):
        from rh.models import MouvementConge, TypeAbsence
        s.ajuster_solde(self.koffi, None, {'type': TypeAbsence.objects.get(code='CONGE-ANNUEL').pk, 'nature': 'INITIAL',
                                           'jours': '10', 'date': '2026-02-28', 'motif': 'Reprise'})
        s.terminer_contrat(Contrat.objects.get(salarie=self.koffi), None, {'date': '2026-03-20', 'motif': 'DEMISSION'})
        ancienne = MouvementConge.objects.create(salarie=self.koffi, type_absence=TypeAbsence.objects.get(code='CONGE-ANNUEL'),
                                                 nature='INDEMNITE', date=date(2025, 12, 31), mois=date(2025, 12, 1), jours=-1,
                                                 libelle='Indemnité d\'un contrat antérieur')
        paie.preparer(self.periode, self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'déjà en préparation'):
            paie.rouvrir(self.periode, self.dg)
        self.approuver(self.periode)
        self.assertEqual(MouvementConge.objects.filter(nature='INDEMNITE', mois=self.MARS).count(), 1)
        with self.assertRaises(ErreurMetier):
            paie.rouvrir(self.periode, self.rh)
        paie.rouvrir(self.periode, self.dg)
        self.assertEqual((self.periode.statut, set(self.periode.bulletins.values_list('statut', flat=True))), ('OUVERTE', {'CALCULE'}))
        # Du compte de congés, seule l'indemnité de cette paie est retirée.
        self.assertEqual(sorted(MouvementConge.objects.values_list('nature', flat=True)), ['ACQUISITION', 'INDEMNITE', 'INITIAL'])
        self.assertTrue(MouvementConge.objects.filter(pk=ancienne.pk).exists())
        paie.preparer(self.periode, self.rh)                             # recalculable à nouveau
        self.approuver(self.periode)
        paie.comptabiliser(self.periode, self.comptable, {})
        with self.assertRaisesMessage(ErreurMetier, 'comptabilisée'):
            paie.rouvrir(self.periode, self.dg)

    def test_un_acompte_verse_est_retenu_sur_la_paie_du_mois(self):
        from core.models import CompteTresorerie, LigneEcriture, MouvementTresorerie
        from rh.models import Acompte
        caisse = CompteTresorerie.objects.get(code='CAISSE')
        acompte = Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 12), montant=60000, mois=self.MARS,
                                         compte_tresorerie=caisse)
        self.assertEqual((acompte.numero, acompte.statut), ('ACP-2026-0001', 'BROUILLON'))
        with self.assertRaises(ErreurMetier):
            paie.verser_acompte(acompte, self.rh)                        # le décaissement revient à la comptabilité
        # Rien n'est décaissé si la retenue ne peut pas être reprise : salarié sorti ce mois-là, rubrique hors de sa structure.
        futur = Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 12), montant=10000, mois=date(2021, 12, 1),
                                       compte_tresorerie=caisse)
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            paie.verser_acompte(futur, self.comptable)
        mensuel = StructurePaie.objects.get(code='MENSUEL')
        mensuel.rubriques.remove(self.rubrique('ACOMPTE'))
        with self.assertRaisesMessage(ErreurMetier, 'structure de paie'):
            paie.verser_acompte(acompte, self.comptable)
        mensuel.rubriques.add(self.rubrique('ACOMPTE'))
        for hors_jeu in ({'actif': False}, {'par_salarie': False}):       # désactivée, ou plus tenue au nom du salarié
            RubriquePaie.objects.filter(code='ACOMPTE').update(**hors_jeu)
            with self.assertRaisesMessage(ErreurMetier, 'Aucune rubrique de retenue'):
                paie.verser_acompte(acompte, self.comptable)
            RubriquePaie.objects.filter(code='ACOMPTE').update(actif=True, par_salarie=True)
        RubriquePaie.objects.filter(code='RET_MISSION').update(sequence=65)      # elle passe devant, mais solde un autre compte
        nul = Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 12), montant=0, mois=self.MARS, compte_tresorerie=caisse)
        with self.assertRaisesMessage(ErreurMetier, 'positif'):
            paie.verser_acompte(nul, self.comptable)
        self.assertEqual(MouvementTresorerie.objects.filter(reference__startswith='ACP').count(), 0)
        paie.verser_acompte(acompte, self.comptable)
        avance = LigneEcriture.objects.get(tiers=self.koffi, compte__numero='4212')
        self.assertEqual((acompte.statut, avance.debit, MouvementTresorerie.objects.get(reference=acompte.numero).montant,
                          acompte.element.rubrique.code), ('VERSE', 60000, -60000, 'ACOMPTE'))
        with self.assertRaises(ErreurMetier):
            paie.verser_acompte(acompte, self.comptable)                 # déjà versé
        paie.preparer(self.periode, self.rh)
        bulletin = self.periode.bulletins.get()
        self.assertEqual((bulletin.autres_retenues, bulletin.net_a_payer), (60000, 323936))
        self.approuver(self.periode)
        paie.comptabiliser(self.periode, self.comptable, {})
        compte = LigneEcriture.objects.filter(tiers=self.koffi, compte__numero='4212')
        self.assertEqual((sum(l.debit - l.credit for l in compte), compte.count(), compte.exclude(lettrage='').count()),
                         (0, 2, 2))                                      # l'acompte est soldé par la paie, et lettré
        for invalide in (Acompte(salarie=self.koffi, date=date(2026, 3, 12), montant=0, mois=self.MARS, compte_tresorerie=caisse),):
            with self.assertRaises(ValidationError):
                invalide.full_clean()

    def test_la_paie_est_soumise_par_le_service_rh_puis_validee_par_la_direction(self):
        """Écran 7.3 [Approbation] — qui prépare ne valide pas : le service RH soumet, la direction approuve."""
        paie.preparer(self.periode, self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'soumise'):
            paie.valider(self.periode, self.dg)                          # rien ne lui a été soumis
        for intrus in (self.comptable, self.dg):
            with self.assertRaisesMessage(ErreurMetier, 'service RH'):
                paie.soumettre(self.periode, intrus)
        paie.soumettre(self.periode, self.rh)
        self.assertEqual((self.periode.statut, set(self.periode.bulletins.values_list('statut', flat=True))), ('SOUMISE', {'CALCULE'}))
        for fige in (lambda: paie.soumettre(self.periode, self.rh), lambda: paie.preparer(self.periode, self.rh),
                     lambda: paie.calculer(self.periode, self.koffi, self.rh)):
            with self.assertRaisesMessage(ErreurMetier, 'soumise'):
                fige()                                                   # soumise, la paie ne se recalcule plus
        for intrus in (self.rh, self.comptable):
            with self.assertRaisesMessage(ErreurMetier, 'direction'):
                paie.valider(self.periode, intrus)                       # qui prépare ou comptabilise n'approuve pas
        with self.assertRaises(ErreurMetier):
            paie.rouvrir(self.periode, self.comptable)
        paie.rouvrir(self.periode, self.rh)                              # le service RH la reprend pour la corriger
        self.assertEqual(self.periode.statut, 'OUVERTE')
        paie.preparer(self.periode, self.rh)
        paie.soumettre(self.periode, self.rh)
        paie.valider(self.periode, self.dg)
        self.assertEqual((self.periode.statut, self.periode.valide_par), ('VALIDEE', self.dg))
        with self.assertRaisesMessage(ErreurMetier, 'validée'):
            paie.valider(self.periode, self.dg)

    def test_un_bulletin_perime_bloque_la_soumission_puis_la_validation(self):
        """Un acompte versé, une absence approuvée ou un paramètre changé après le calcul : le bulletin n'est plus à
        jour. Il n'est ni soumis ni validé en l'état, et jamais recalculé en silence (RG-7.4)."""
        from core.models import CompteTresorerie
        from rh.models import Acompte
        caisse = CompteTresorerie.objects.get(code='CAISSE')
        paie.preparer(self.periode, self.rh)
        self.assertEqual(paie.perimes(self.periode), [])
        acompte = Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 27), montant=60000, mois=self.MARS,
                                         compte_tresorerie=caisse)
        paie.verser_acompte(acompte, self.comptable)                     # après le calcul du bulletin
        self.assertEqual(paie.perimes(self.periode), ['Koffi Yao'])
        with self.assertRaisesMessage(ErreurMetier, 'Koffi Yao'):
            paie.soumettre(self.periode, self.rh)
        self.assertEqual(self.periode.bulletins.get().net_a_payer, 383936)               # rien n'a été recalculé en silence
        paie.preparer(self.periode, self.rh)
        self.assertEqual(self.periode.bulletins.get().net_a_payer, 323936)
        paie.soumettre(self.periode, self.rh)
        tardif = Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 28), montant=10000, mois=self.MARS,
                                        compte_tresorerie=caisse)
        with self.assertRaisesMessage(ErreurMetier, 'mois suivant'):
            paie.verser_acompte(tardif, self.comptable)                  # la paie de mars est partie à la direction
        # Soumise, la paie attend la direction ; un troisième enfant déclaré entre-temps change l'impôt de Koffi.
        Tiers.objects.filter(pk=self.koffi.pk).update(enfants_a_charge=3)
        with self.assertRaisesMessage(ErreurMetier, 'Koffi Yao'):
            paie.valider(self.periode, self.dg)
        self.assertEqual(PeriodePaie.objects.get(pk=self.periode.pk).statut, 'SOUMISE')
        paie.rouvrir(self.periode, self.dg)                              # la direction la renvoie en préparation
        paie.preparer(self.periode, self.rh)
        self.approuver(self.periode)
        self.assertEqual(self.periode.bulletins.get().net_a_payer, 329436)               # 3,5 parts : 27 500 F de réduction

    def test_la_feuille_de_pointage_ne_se_rouvre_que_si_la_paie_du_mois_est_en_preparation(self):
        """Le bulletin d'un salarié qui pointe repose sur sa feuille validée (RG-7.1)."""
        Contrat.objects.filter(salarie=self.koffi).update(horaire=Horaire.objects.get(code='JOURNEE'))
        heure = lambda jour, h, m: timezone.make_aware(datetime.combine(jour, time(h, m)))        # noqa: E731
        for j in range(1, 32):
            jour = date(2026, 3, j)
            if jour.weekday() < 5:
                s.pointer(self.koffi, heure(jour, 7, 25), 'ENTREE')
                s.pointer(self.koffi, heure(jour, 16, 30), 'SORTIE')
        self.horloge.return_value = date(2026, 4, 2)
        feuille = s.feuille_du_mois(self.koffi, self.MARS)

        def valider_la_feuille():
            s.controler_feuille(feuille)
            s.valider_feuille(feuille)
        valider_la_feuille()
        paie.preparer(self.periode, self.rh)
        s.rouvrir_feuille(feuille, self.rh)                              # en préparation : la feuille se corrige encore
        self.assertEqual(paie.perimes(self.periode), ['Koffi Yao'])      # mais son bulletin ne vaut plus
        with self.assertRaisesMessage(ErreurMetier, 'Koffi Yao'):
            paie.soumettre(self.periode, self.rh)
        # Relancer le calcul retire ce bulletin que plus rien ne justifie — y compris des totaux lus avec la liste.
        from rh.models import avec_totaux_de_paie
        listee = avec_totaux_de_paie(PeriodePaie.objects.all()).get(pk=self.periode.pk)
        self.assertEqual(listee.effectif(), 1)
        self.assertIn('En attente (1)', paie.preparer(listee, self.rh))
        self.assertEqual((listee.effectif(), self.periode.bulletins.count()), (0, 0))
        valider_la_feuille()
        paie.preparer(self.periode, self.rh)
        paie.soumettre(self.periode, self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'paie'):
            s.rouvrir_feuille(feuille, self.rh)                          # soumise : la paie d'abord
        paie.rouvrir(self.periode, self.rh)
        s.rouvrir_feuille(feuille, self.rh)
        self.assertEqual(feuille.statut, 'BRUT')

    def test_les_taches_d_accueil_suivent_le_circuit_de_la_paie(self):
        from core.models import CompteTresorerie
        from rh.models import Acompte
        taches = lambda u: {libelle: n for libelle, n, _ in paie.taches(u) if n}        # noqa: E731
        Acompte.objects.create(salarie=self.koffi, date=date(2026, 3, 12), montant=60000, mois=date(2026, 4, 1),
                               compte_tresorerie=CompteTresorerie.objects.get(code='CAISSE'))
        a_verser = {'Acomptes sur salaires à verser': 1}
        paie.preparer(self.periode, self.rh)
        self.assertEqual([taches(u) for u in (self.rh, self.dg, self.comptable)], [{'Paies en préparation': 1}, {}, a_verser])
        paie.soumettre(self.periode, self.rh)
        self.assertEqual([taches(u) for u in (self.rh, self.dg)], [{}, {'Paies à valider': 1}])
        paie.valider(self.periode, self.dg)
        self.assertEqual([taches(u) for u in (self.dg, self.comptable)], [{}, {**a_verser, 'Paies à comptabiliser': 1}])
        paie.comptabiliser(self.periode, self.comptable, {})
        self.assertEqual(taches(self.comptable), {**a_verser, 'Salaires à payer': 1})


class Etats(Base):
    """§ 7.3.5 — journal des rubriques, déclarations sociales et fiscale, masse salariale par atelier ou zone.

    Mars 2026 : Koffi (atelier de l'usine 1, 400 000 F, trois parts) et Awa (collecte, 300 000 F, une part)."""
    MARS = date(2026, 3, 1)

    def setUp(self):
        self.koffi = self.salarie('Koffi Yao', date(2022, 1, 1), 400000, situation='MARIE', enfants=2,
                                  centre_cout=CentreCout.objects.get(code='PROD-U01'), usine=Usine.objects.get(code='U01'))
        self.awa = self.salarie('Awa Koné', date(2025, 1, 1), 300000, centre_cout=CentreCout.objects.get(code='COLLECTE'))
        self.periode = PeriodePaie.objects.create(mois=self.MARS)
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 28))
        horloge.start()
        self.addCleanup(horloge.stop)
        paie.preparer(self.periode, self.rh)

    def test_le_journal_des_rubriques_totalise_bases_et_montants_avant_validation(self):
        journal = paie.journal(self.periode)
        self.assertEqual([(l['rubrique'].code, l['salaries'], l['base'], l['montant']) for l in journal['rubriques']], [
            ('SAL_BASE', 2, None, 700000), ('PRIM_ANCIENNETE', 1, None, 16000), ('PRIM_TRANSPORT', 2, None, 60000),
            ('CNPS_RETRAITE', 2, 716000, 45108), ('ITS', 2, None, 70887),
            ('CNPS_RETRAITE_PAT', 2, 716000, 55132), ('CNPS_PF', 2, 140000, 7000), ('CNPS_AT', 2, 140000, 2800),
            ('FDFP_TA', 2, 716000, 2864), ('FDFP_FPC', 2, 716000, 8592)])
        self.assertEqual(journal['totaux'], {'brut': 776000, 'cotisations_salariales': 45108, 'impot': 70887, 'autres_retenues': 0,
                                             'net_a_payer': 660005, 'charges_patronales': 76388})
        self.assertEqual([(b.salarie.nom, b.net_a_payer) for b in journal['bulletins']], [('Awa Koné', 276069), ('Koffi Yao', 383936)])

    def test_les_declarations_sociales_et_fiscale_du_mois(self):
        self.assertEqual(paie.declarations(self.periode)['cotisations'], [])     # rien à déclarer avant la validation
        paie.soumettre(self.periode, self.rh)
        self.assertEqual(paie.declarations(self.periode)['impot'], [])   # soumise n'est pas validée
        paie.valider(self.periode, self.dg)
        d = paie.declarations(self.periode)
        self.assertEqual([(l['rubrique'].code, l['organisme'].numero, l['salaries'], l['base'], l['salariale'], l['patronale'])
                          for l in d['cotisations']], [
            ('CNPS_RETRAITE', '4313', 2, 716000, 45108, 0), ('CNPS_RETRAITE_PAT', '4313', 2, 716000, 0, 55132),
            ('CNPS_PF', '4311', 2, 140000, 0, 7000), ('CNPS_AT', '4312', 2, 140000, 0, 2800),
            ('FDFP_TA', '4428', 2, 716000, 0, 2864), ('FDFP_FPC', '4428', 2, 716000, 0, 8592)])
        # À verser à chaque organisme : les trois régimes de la CNPS, puis le FDFP.
        self.assertEqual([(compte.numero, total) for compte, total in d['organismes']],
                         [('4311', 7000), ('4312', 2800), ('4313', 100240), ('4428', 11456)])
        self.assertEqual((d['total_cotisations'], d['total_impot']), (121496, 70887))
        self.assertEqual([(l['salarie'].nom, l['brut_imposable'], l['net_imposable'], l['impot']) for l in d['impot']],
                         [('Awa Koné', 300000, 281100, 35031), ('Koffi Yao', 416000, 389792, 35856)])
        # État nominatif des cotisations : salaire soumis, part du salarié, part de l'employeur.
        self.assertEqual([(l['salarie'].nom, l['cotisable'], l['salariale'], l['patronale']) for l in d['impot']],
                         [('Awa Koné', 300000, 18900, 32800), ('Koffi Yao', 416000, 26208, 43588)])

    def test_la_masse_salariale_par_atelier_et_par_zone(self):
        self.assertEqual(paie.masse_salariale(self.MARS, self.MARS)['lignes'], [])       # paies validées seulement
        self.approuver(self.periode)
        masse = paie.masse_salariale(self.MARS, self.MARS)
        self.assertEqual([(l['centre_cout'].code, l['usine'] and l['usine'].code, l['bulletins'], l['brut'], l['charges_patronales'],
                           l['cout']) for l in masse['lignes']],
                         [('COLLECTE', None, 1, 330000, 32800, 362800), ('PROD-U01', 'U01', 1, 446000, 43588, 489588)])
        self.assertEqual((masse['total'], paie.masse_salariale(date(2026, 4, 1), date(2026, 4, 30))['lignes']), (852388, []))

    def test_une_version_qui_a_servi_ne_se_modifie_plus(self):
        """RG-7.4 — après validation, corriger un taux, c'est créer une nouvelle version datée."""
        version = self.rubrique('CNPS_RETRAITE').versions.get()
        version.taux = D('6.5')
        version.full_clean()                                             # tant que rien n'est validé, on corrige librement
        self.approuver(self.periode)
        with self.assertRaisesMessage(ValidationError, 'nouvelle version'):
            version.full_clean()
        VersionRubrique(rubrique=version.rubrique, date_effet=date(2026, 4, 1), mode='POURCENTAGE', taux=D('6.5'),
                        base='BRUT_COTISABLE').full_clean()

    def test_un_bareme_d_impot_qui_a_servi_se_remplace_par_un_bareme_date(self):
        """RG-7.4 — une loi de finances s'enregistre comme un nouveau barème ; celui des paies validées ne bouge plus."""
        bareme = BaremeImpot.objects.get()
        tranche = bareme.tranches.get(plancher=75000)
        tranche.taux = 15
        tranche.full_clean()                                             # tant qu'aucune paie validée ne s'y réfère
        ancien = BaremeImpot.objects.create(date_effet=date(2020, 1, 1), libelle='Barème d\'avant la réforme')
        self.approuver(self.periode)
        self.assertEqual((bareme.utilise(), ancien.utilise()), (True, False))            # mars 2026 relève du barème de 2024
        with self.assertRaisesMessage(ValidationError, 'nouveau barème'):
            tranche.full_clean()
        with self.assertRaisesMessage(ValidationError, 'nouveau barème'):
            bareme.reductions.first().full_clean()
        with self.assertRaises(ErreurMetier):
            paie.dupliquer_bareme(bareme, self.comptable, {'date': '2027-01-01', 'libelle': 'Loi de finances 2027'})
        for incomplet in ({'libelle': 'Loi de finances 2027'}, {'date': '2024-01-01', 'libelle': 'Doublon'}, {'date': '2027-01-01'}):
            with self.assertRaises(ErreurMetier):
                paie.dupliquer_bareme(bareme, self.rh, incomplet)
        paie.dupliquer_bareme(bareme, self.rh, {'date': '2027-01-01', 'libelle': 'Loi de finances 2027'})
        suivant = BaremeImpot.objects.get(date_effet=date(2027, 1, 1))
        self.assertEqual((suivant.libelle, suivant.tranches.count(), suivant.reductions.count(), suivant.utilise()),
                         ('Loi de finances 2027', 6, 9, False))
        self.assertEqual([paie.bareme_au(j) for j in (self.MARS, date(2026, 12, 1), date(2027, 1, 1))], [bareme, bareme, suivant])
        suivant.tranches.get(plancher=75000).full_clean()                # le nouveau barème se règle librement
