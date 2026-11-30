"""Tests du module 7 : dossier salarié et contrats, pointages, absences et congés."""
from datetime import date, datetime, time
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import CentreCout, CentreGestion, ErreurMetier, PieceJointe, Tiers, Usine
from rh import services as s
from rh.models import (CategoriePro, Contrat, DemandeAbsence, FeuillePointage, Horaire, JourFerie, MouvementConge,
                       PlageHoraire, Pointage, Poste, SynchronisationPointage, TerminalPointage, TypeAbsence)

LUNDI = date(2026, 3, 9)


def a(jour, heure):
    """Horodatage local : a(LUNDI, '07:25')."""
    return timezone.make_aware(datetime.combine(jour, time.fromisoformat(heure)))


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        # Référentiel livré : catégorie « employés » (essai d'un mois au plus) et horaire de journée (8 h, du lundi au vendredi).
        cls.employes = CategoriePro.objects.get(code='EMPLOYE')
        cls.journee = Horaire.objects.get(code='JOURNEE')
        cls.operateur = Poste.objects.create(code='OPE', intitule='Opérateur de séchoir', categorie=cls.employes,
                                             service='Atelier — zone sèche')
        cls.koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao')

    def contrat(self, salarie=None, **champs):
        return Contrat.objects.create(**{'salarie': salarie or self.koffi, 'type': 'CDI', 'date_debut': date(2026, 1, 5),
                                         'poste': self.operateur, 'horaire': self.journee, 'mode_remuneration': 'MENSUEL',
                                         'salaire_base': 180000, **champs})

    def en_poste(self, salarie=None, **champs):
        c = self.contrat(salarie, **champs)
        s.activer_contrat(c)
        return c


class Dossier(Base):
    """Écran 7.1 — fiche employé et contrat : poste, affectation, horaire, historique (§ 7.1)."""

    def test_le_contrat_en_cours_donne_le_poste_et_l_horaire_du_salarie(self):
        usine = Usine.objects.get(code='U01')
        c = self.contrat(usine=usine, centre_cout=CentreCout.objects.get(code='PROD-U01'))
        self.assertEqual((c.numero, c.statut, s.contrat_au(self.koffi, date(2026, 2, 1))), ('CTT-2026-0001', 'BROUILLON', None))
        s.activer_contrat(c)
        c.refresh_from_db()
        self.koffi.refresh_from_db()
        self.assertEqual((c.statut, s.contrat_au(self.koffi, date(2026, 2, 1)), s.contrat_au(self.koffi, date(2026, 1, 4))),
                         ('ACTIF', c, None))
        self.assertEqual(self.koffi.date_embauche, date(2026, 1, 5))     # le premier contrat date l'embauche

    def test_un_seul_contrat_en_cours_a_la_fois(self):
        self.en_poste()
        second = self.contrat(date_debut=date(2026, 6, 1))
        with self.assertRaisesMessage(ErreurMetier, 'contrat en cours'):
            s.activer_contrat(second)
        with self.assertRaises(ErreurMetier):
            s.activer_contrat(Contrat.objects.get(statut='ACTIF'))       # déjà actif
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        with self.assertRaisesMessage(ErreurMetier, 'terme'):
            s.activer_contrat(self.contrat(awa, type='CDD'))             # un contrat incomplet n'entre pas en vigueur

    def test_l_avenant_remplace_le_contrat_a_sa_date_d_effet_et_garde_l_historique(self):
        initial = self.en_poste(fin_essai=date(2026, 2, 4))
        with self.assertRaises(ErreurMetier):
            s.creer_avenant(self.contrat(Tiers.objects.create(type='SALARIE', nom='Awa Koné')), None, {'date': '2026-07-01'})
        with self.assertRaisesMessage(ErreurMetier, 'date'):
            s.creer_avenant(initial, None, {})
        avenant = s.creer_avenant(initial, None, {'date': '2026-01-05'})
        self.assertEqual((avenant.statut, avenant.precedent, avenant.poste, avenant.salaire_base, avenant.date_debut,
                          avenant.fin_essai), ('BROUILLON', initial, self.operateur, 180000, date(2026, 1, 5), None))
        with self.assertRaisesMessage(ErreurMetier, 'en préparation'):
            s.creer_avenant(initial, None, {'date': '2026-08-01'})       # un seul avenant à la fois
        with self.assertRaisesMessage(ErreurMetier, 'après'):
            s.activer_contrat(avenant)                                   # daté du jour même du contrat qu'il modifie
        avenant.date_debut, avenant.salaire_base = date(2026, 7, 1), 210000              # augmentation au 1er juillet
        avenant.save()
        s.activer_contrat(avenant)
        with self.assertRaises(ErreurMetier):
            s.creer_avenant(initial, None, {'date': '2026-09-01'})       # le contrat d'origine est terminé
        initial.refresh_from_db()
        self.assertEqual((initial.statut, initial.date_fin, initial.motif_fin), ('TERMINE', date(2026, 6, 30), 'AVENANT'))
        self.assertEqual([s.contrat_au(self.koffi, j).salaire_base for j in (date(2026, 6, 30), date(2026, 7, 1))],
                         [180000, 210000])
        self.koffi.refresh_from_db()
        self.assertEqual(self.koffi.date_embauche, date(2026, 1, 5))     # l'ancienneté court depuis le premier contrat

    def test_la_fin_de_contrat_est_datee_et_motivee(self):
        c = self.en_poste()
        for refuse, saisie in (('motif', {'date': '2026-09-30'}), ('motif', {'date': '2026-09-30', 'motif': 'AVENANT'}),
                               ('date', {'motif': 'DEMISSION'}), ('début', {'date': '2026-01-04', 'motif': 'DEMISSION'})):
            with self.assertRaisesMessage(ErreurMetier, refuse):
                s.terminer_contrat(c, None, saisie)
        s.terminer_contrat(c, None, {'date': '2026-09-30', 'motif': 'DEMISSION'})
        c.refresh_from_db()
        self.assertEqual((c.statut, c.date_fin, c.motif_fin), ('TERMINE', date(2026, 9, 30), 'DEMISSION'))
        self.assertEqual((s.contrat_au(self.koffi, date(2026, 9, 30)), s.contrat_au(self.koffi, date(2026, 10, 1))), (c, None))
        with self.assertRaises(ErreurMetier):
            s.terminer_contrat(c, None, {'date': '2026-10-15', 'motif': 'AUTRE'})         # déjà terminé
        with self.assertRaisesMessage(ErreurMetier, 'déjà en vigueur ou terminé'):
            s.activer_contrat(c)                                         # un contrat terminé ne reprend pas : il en faut un autre

    def test_controles_du_contrat(self):
        def contrat(**champs):
            return Contrat(**{'salarie': self.koffi, 'type': 'CDI', 'date_debut': date(2026, 1, 5), 'poste': self.operateur,
                              'mode_remuneration': 'MENSUEL', 'salaire_base': 180000, **champs})
        contrat().full_clean()
        contrat(type='CDD', date_fin=date(2026, 6, 30)).full_clean()
        contrat(fin_essai=date(2026, 2, 4)).full_clean()                 # un mois d'essai : le maximum des employés
        contrat(fin_essai=date(2026, 3, 4), essai_renouvele=True).full_clean()           # renouvelée une fois : deux mois
        for invalide in (contrat(type='CDD'),                            # un CDD a un terme
                         contrat(type='CDD', date_fin=date(2025, 12, 31)),
                         contrat(salaire_base=0),
                         contrat(fin_essai=date(2026, 2, 5)),            # un jour de trop (RG-7.7)
                         contrat(fin_essai=date(2026, 3, 5), essai_renouvele=True),
                         contrat(fin_essai=date(2026, 1, 1)),            # avant le début
                         contrat(salarie=Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage'))):
            with self.assertRaises(ValidationError):
                invalide.full_clean()

    def test_l_anciennete_se_compte_en_mois_revolus_depuis_l_embauche(self):
        self.koffi.date_embauche = date(2020, 3, 15)
        self.koffi.save()
        self.assertEqual([s.anciennete(self.koffi, j) for j in (date(2026, 3, 14), date(2026, 3, 15), date(2020, 3, 14))],
                         [71, 72, 0])
        self.assertEqual(s.anciennete(Tiers.objects.create(type='SALARIE', nom='Sans date'), date(2026, 1, 1)), 0)

    def test_l_horaire_theorique_donne_la_duree_de_chaque_journee(self):
        self.assertEqual([self.journee.plage(j) and self.journee.plage(j).heures() for j in (date(2026, 3, 9), date(2026, 3, 14))],
                         [8, None])                                      # lundi : 7 h 30 – 16 h 30, une heure de pause ; samedi : repos
        nuit = Horaire.objects.create(code='NUIT', libelle='Équipe de nuit')
        PlageHoraire.objects.create(horaire=nuit, jour=0, debut=time(22, 0), fin=time(6, 0), pause=30)
        self.assertEqual(nuit.plage(date(2026, 3, 9)).heures(), D('7.5'))                 # à cheval sur minuit

    def test_le_badge_identifie_un_seul_salarie_et_le_code_pin_n_est_pas_lisible(self):
        self.koffi.badge = 'B-0042'
        self.koffi.save()
        with self.assertRaises(ValidationError):
            Tiers(type='SALARIE', nom='Awa', badge='B-0042').full_clean()
        s.definir_pin(self.koffi, None, {'pin': '4821'})
        self.koffi.refresh_from_db()
        self.assertNotIn('4821', self.koffi.code_pin)
        self.assertEqual([s.pin_valide(self.koffi, p) for p in ('4821', '0000', '')], [True, False, False])
        for refuse in ('12', '123456789', 'abcd', ''):                   # de quatre à huit chiffres
            with self.assertRaises(ErreurMetier):
                s.definir_pin(self.koffi, None, {'pin': refuse})
        self.assertTrue(s.pin_valide(self.koffi, '4821'))

    def test_un_mois_plus_tard_tombe_le_meme_quantieme_ou_la_fin_du_mois(self):
        from rh.models import ajouter_mois
        self.assertEqual([ajouter_mois(d, n) for d, n in ((date(2026, 1, 5), 1), (date(2026, 1, 31), 1), (date(2028, 1, 31), 1),
                                                          (date(2026, 12, 15), 1), (date(2026, 3, 31), -1), (date(2026, 6, 1), 12))],
                         [date(2026, 2, 5), date(2026, 2, 28), date(2028, 2, 29), date(2027, 1, 15), date(2026, 2, 28),
                          date(2027, 6, 1)])
        self.assertEqual([s.duree_en_mois(m) for m in (55, 8, 12, 25, 0)],
                         ['4 ans et 7 mois', '8 mois', '1 an', '2 ans et 1 mois', '0 mois'])


class Pointages(Base):
    """§ 7.2.1 — les pointages rapprochés de l'horaire théorique donnent la feuille de pointage et ses écarts (RG-7.1).

    Koffi travaille du lundi au vendredi de 7 h 30 à 16 h 30, avec une heure de pause : huit heures par jour.
    """
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef d\'atelier', utilisateur=utilisateur('chef'))
        cls.koffi.responsable = cls.chef
        cls.koffi.save()
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)

    def setUp(self):
        self.en_poste()

    def pointe(self, jour, entree='07:25', sortie='16:32'):
        return [s.pointer(self.koffi, a(jour, heure), sens) for heure, sens in ((entree, 'ENTREE'), (sortie, 'SORTIE')) if heure]

    def jour(self, jour):
        feuille = s.feuille_du_mois(self.koffi, jour)
        s.consolider(feuille)
        return feuille.jours.get(date=jour)

    def test_une_journee_normale_ne_montre_aucun_ecart(self):
        entree, sortie = self.pointe(LUNDI)
        self.assertEqual([(p.statut, p.mode, p.anomalie) for p in (entree, sortie)], [('RAPPROCHE', 'MANUEL', '')] * 2)
        j = self.jour(LUNDI)
        self.assertEqual((j.nature, timezone.localtime(j.entree).time(), timezone.localtime(j.sortie).time()),
                         ('TRAVAIL', time(7, 25), time(16, 32)))
        # Arriver en avance ne compte pas, et deux minutes après l'heure restent dans la tolérance de cinq minutes.
        self.assertEqual((j.heures_theoriques, j.heures_travaillees, j.retard, j.depart_anticipe, j.heures_sup, j.anomalie),
                         (8, 8, 0, 0, 0, ''))

    def test_retard_depart_anticipe_et_heures_supplementaires(self):
        mardi, mercredi = date(2026, 3, 10), date(2026, 3, 11)
        self.pointe(LUNDI, '08:10', '16:30')                            # quarante minutes de retard
        self.pointe(mardi, '07:30', '15:00')                            # parti une heure et demie plus tôt
        self.pointe(mercredi, '07:30', '19:00')                         # deux heures et demie de plus
        self.pointe(date(2026, 3, 12), '07:34', '16:27')                # quatre et trois minutes : dans la tolérance de cinq
        self.pointe(date(2026, 3, 13), '07:36', '16:24')                # six minutes : hors tolérance
        self.assertEqual([(j.retard, j.depart_anticipe, j.heures_sup, j.heures_travaillees)
                          for j in (self.jour(LUNDI), self.jour(mardi), self.jour(mercredi), self.jour(date(2026, 3, 12)),
                                    self.jour(date(2026, 3, 13)))],
                         [(40, 0, 0, D('7.33')), (0, 90, 0, D('6.5')), (0, 0, D('2.5'), D('10.5')), (0, 0, 0, D('7.88')),
                          (6, 6, 0, D('7.8'))])

    def test_un_oubli_de_pointage_se_regularise_par_une_saisie_motivee(self):
        self.pointe(LUNDI, sortie=None)                                 # il a oublié de pointer sa sortie
        self.assertEqual(self.jour(LUNDI).anomalie, 'Oubli de pointage : sortie')
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.pointer(self.koffi, a(LUNDI, '16:30'), 'SORTIE', user=self.rh)             # une régularisation se motive
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.pointer(self.koffi, a(LUNDI, '16:30'), 'SORTIE', user=utilisateur('collegue'), motif='Je l\'ai vu partir')
        with self.assertRaisesMessage(ErreurMetier, 'entrée ou d\'une sortie'):
            s.pointer(self.koffi, a(LUNDI, '16:30'), None, user=self.rh, motif='Oubli')
        regularisation = s.pointer(self.koffi, a(LUNDI, '16:30'), 'SORTIE', user=self.rh, motif='Confirmé par le chef d\'atelier')
        self.assertEqual((regularisation.statut, regularisation.saisi_par, self.jour(LUNDI).anomalie, self.jour(LUNDI).heures_travaillees),
                         ('RAPPROCHE', self.rh, '', 8))

    def test_un_doublon_est_mis_en_anomalie_et_n_alimente_pas_la_feuille(self):
        self.pointe(LUNDI)
        doublon = s.pointer(self.koffi, a(LUNDI, '07:27'), 'ENTREE')     # deux minutes après la première entrée
        self.assertEqual((doublon.statut, doublon.anomalie), ('ANOMALIE', 'Doublon'))
        j = self.jour(LUNDI)
        self.assertEqual((timezone.localtime(j.entree).time(), j.anomalie), (time(7, 25), 'Pointage en anomalie à arbitrer'))
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.rejeter_pointage(doublon, self.rh, {})
        with self.assertRaises(ErreurMetier):
            s.rejeter_pointage(doublon, utilisateur('collegue'), {'motif': 'Je passais par là'})
        s.rejeter_pointage(doublon, self.rh, {'motif': 'Badgé deux fois'})
        self.assertEqual((Pointage.objects.get(pk=doublon.pk).statut, self.jour(LUNDI).anomalie), ('REJETE', ''))
        with self.assertRaises(ErreurMetier):
            s.rejeter_pointage(doublon, self.rh, {'motif': 'Encore'})    # déjà arbitré
        # Rejeté, un pointage ne sert plus de référence : le suivant est contrôlé pour lui-même.
        dimanche = date(2026, 3, 15)
        s.rejeter_pointage(s.pointer(self.koffi, a(dimanche, '08:00'), 'ENTREE'), self.rh, {'motif': 'Erreur de badge'})
        self.assertEqual(s.pointer(self.koffi, a(dimanche, '08:02'), 'ENTREE').anomalie, 'Hors de l\'horaire théorique')
        with self.assertRaises(ErreurMetier):
            s.accepter_pointage(doublon, self.rh)

    def test_un_pointage_incoherent_attend_l_arbitrage(self):
        dimanche = date(2026, 3, 15)
        hors_horaire = s.pointer(self.koffi, a(dimanche, '08:00'), 'ENTREE')             # jour de repos
        sans_entree = s.pointer(self.koffi, a(date(2026, 3, 10), '16:30'), 'SORTIE')     # aucune entrée ce jour-là
        self.pointe(LUNDI)
        deux_sorties = s.pointer(self.koffi, a(LUNDI, '13:00'), 'SORTIE')
        s.pointer(self.koffi, a(date(2026, 3, 11), '07:25'), 'ENTREE')
        deux_entrees = s.pointer(self.koffi, a(date(2026, 3, 11), '10:00'), 'ENTREE')
        trop_tot = s.pointer(self.koffi, a(date(2026, 3, 12), '05:29'), 'ENTREE')        # plus de deux heures d'avance
        trop_tard = s.pointer(self.koffi, a(date(2026, 3, 13), '16:30'), 'ENTREE')       # la journée est finie
        self.assertEqual([(p.statut, p.anomalie) for p in (hors_horaire, sans_entree, deux_sorties, deux_entrees, trop_tot,
                                                           trop_tard)],
                         [('ANOMALIE', 'Hors de l\'horaire théorique'), ('ANOMALIE', 'Sortie sans entrée'),
                          ('RAPPROCHE', ''), ('ANOMALIE', 'Entrée sans sortie depuis la précédente'),
                          ('ANOMALIE', 'Hors de l\'horaire théorique'), ('ANOMALIE', 'Hors de l\'horaire théorique')])
        self.assertEqual(self.jour(LUNDI).heures_travaillees, 8)         # une sortie à midi puis le soir : la dernière compte
        # Deux heures d'avance exactement restent admises ; ressortir aussitôt n'est pas un doublon.
        a_l_heure = s.pointer(self.koffi, a(date(2026, 3, 16), '05:30'), 'ENTREE')
        ressorti = s.pointer(self.koffi, a(date(2026, 3, 16), '05:33'), 'SORTIE')
        self.assertEqual([p.statut for p in (a_l_heure, ressorti)], ['RAPPROCHE', 'RAPPROCHE'])
        # Retenue par le responsable, la sortie sans entrée laisse un oubli à régulariser.
        s.accepter_pointage(sans_entree, self.rh)
        self.assertEqual(self.jour(date(2026, 3, 10)).anomalie, 'Oubli de pointage : entrée')
        # Sans horaire théorique, aucun planning ne s'impose.
        libre = Tiers.objects.create(type='SALARIE', nom='Cadre au forfait')
        self.en_poste(libre, horaire=None)
        self.assertEqual(s.pointer(libre, a(dimanche, '08:00'), 'ENTREE').statut, 'RAPPROCHE')
        # Accepté par le responsable, le travail du dimanche compte en entier en heures supplémentaires.
        with self.assertRaises(ErreurMetier):
            s.accepter_pointage(hors_horaire, utilisateur('collegue'))
        s.accepter_pointage(hors_horaire, self.chef.utilisateur)
        s.pointer(self.koffi, a(dimanche, '12:00'), 'SORTIE', user=self.rh, motif='Astreinte')
        j = self.jour(dimanche)
        self.assertEqual((j.nature, j.heures_theoriques, j.heures_travaillees, j.heures_sup, j.anomalie), ('REPOS', 0, 4, 4, ''))

    def test_une_equipe_de_nuit_finit_le_lendemain(self):
        nuit = Horaire.objects.create(code='NUIT', libelle='Équipe de nuit')
        PlageHoraire.objects.create(horaire=nuit, jour=0, debut=time(22, 0), fin=time(6, 0), pause=30)
        Contrat.objects.filter(salarie=self.koffi).update(horaire=nuit)
        s.pointer(self.koffi, a(LUNDI, '21:55'), 'ENTREE')
        sortie = s.pointer(self.koffi, a(date(2026, 3, 10), '06:03'), 'SORTIE')
        j = self.jour(LUNDI)
        self.assertEqual((sortie.statut, j.heures_theoriques, j.heures_travaillees, j.retard, j.anomalie),
                         ('RAPPROCHE', D('7.5'), D('7.5'), 0, ''))
        self.assertEqual(self.jour(date(2026, 3, 10)).nature, 'REPOS')   # le mardi n'a pas de plage : la sortie est du lundi

    def test_jour_ferie_jour_sans_pointage_et_totaux_de_la_feuille(self):
        JourFerie.objects.create(date=date(2026, 3, 20), libelle='Fête de fin du ramadan')
        self.pointe(LUNDI, '08:10', '19:00')                            # 40 minutes de retard, 2 h 30 de plus
        feuille = s.feuille_du_mois(self.koffi, LUNDI)
        s.consolider(feuille)
        ferie = s.pointer(self.koffi, a(date(2026, 3, 20), '07:30'), 'ENTREE')
        self.assertEqual(ferie.anomalie, 'Hors de l\'horaire théorique')                 # venu travailler un jour férié
        s.rejeter_pointage(ferie, self.rh, {'motif': 'Erreur de badge'})
        s.consolider(feuille)
        natures = {j.date.day: (j.nature, j.anomalie) for j in feuille.jours.filter(date__day__in=(8, 9, 10, 20))}
        self.assertEqual(natures, {8: ('REPOS', ''), 9: ('TRAVAIL', ''), 10: ('TRAVAIL', 'Aucun pointage : absence à justifier'),
                                   20: ('FERIE', '')})
        # Mars 2026 : 22 jours ouvrés dont un férié, soit 21 journées de 8 heures attendues.
        self.assertEqual((feuille.jours.count(), feuille.heures_theoriques(), feuille.heures_travaillees(), feuille.retards(),
                          feuille.heures_sup(), feuille.anomalies()), (31, 168, D('9.83'), 40, D('2.5'), 20))

    def test_la_feuille_se_controle_puis_se_valide_sans_anomalie(self):
        """RG-7.1 — aucune feuille comportant une anomalie non résolue n'est transmise à la paie."""
        JourFerie.objects.bulk_create([JourFerie(date=date(2026, 2, j), libelle='Fermeture') for j in range(1, 29)
                                       if j not in (9, 10)])             # février réduit à deux jours ouvrés
        lundi, mardi = date(2026, 2, 9), date(2026, 2, 10)
        self.pointe(lundi)
        self.pointe(mardi, sortie=None)
        feuille = s.feuille_du_mois(self.koffi, lundi)
        s.consolider(feuille)
        with self.assertRaisesMessage(ErreurMetier, 'anomalie'):
            s.controler_feuille(feuille, self.chef.utilisateur)
        s.pointer(self.koffi, a(mardi, '16:30'), 'SORTIE', user=self.rh, motif='Oubli confirmé')
        with self.assertRaises(ErreurMetier):
            s.controler_feuille(feuille, utilisateur('collegue'))        # ni son responsable, ni le service RH
        with self.assertRaises(ErreurMetier):
            s.valider_feuille(feuille, self.rh)                          # pas encore contrôlée
        s.controler_feuille(feuille, self.chef.utilisateur)              # recalculée puis contrôlée par le responsable
        with self.assertRaises(ErreurMetier):
            s.controler_feuille(feuille, self.chef.utilisateur)          # déjà contrôlée
        with self.assertRaises(ErreurMetier):
            s.valider_feuille(feuille, self.chef.utilisateur)            # la validation revient au service RH
        s.valider_feuille(feuille, self.rh)
        feuille.refresh_from_db()
        self.assertEqual((feuille.statut, feuille.heures_travaillees(), feuille.controle_par, feuille.valide_par),
                         ('VALIDE', 16, self.chef.utilisateur, self.rh))
        # Validée, elle ne bouge plus : un pointage tardif sur le mois est mis en anomalie.
        tardif = s.pointer(self.koffi, a(lundi, '18:00'), 'SORTIE', user=self.rh, motif='Retrouvé après coup')
        self.assertEqual((tardif.statut, tardif.anomalie), ('ANOMALIE', 'Feuille de pointage déjà validée'))
        with self.assertRaisesMessage(ErreurMetier, 'rouvrez'):
            s.accepter_pointage(tardif, self.rh)                         # le retenir changerait un mois parti en paie
        with self.assertRaises(ErreurMetier):
            s.consolider(feuille)
        with self.assertRaises(ErreurMetier):
            s.rouvrir_feuille(feuille, self.chef.utilisateur)            # la réouverture revient au service RH
        s.rouvrir_feuille(feuille, self.rh)
        feuille.refresh_from_db()
        self.assertEqual((feuille.statut, feuille.controle_par, feuille.valide_par), ('BRUT', None, None))
        with self.assertRaises(ErreurMetier):
            s.rouvrir_feuille(feuille, self.rh)                          # déjà ouverte

    def test_la_feuille_ne_part_en_paie_qu_une_fois_le_mois_termine(self):
        """Validée, la feuille fige le mois : elle attend donc sa fin — ou celle du contrat, s'il s'arrête avant."""
        JourFerie.objects.bulk_create([JourFerie(date=date(2026, 2, j), libelle='Fermeture') for j in range(1, 29)
                                       if j not in (9, 10)])             # février réduit à deux jours ouvrés
        lundi, mardi = date(2026, 2, 9), date(2026, 2, 10)
        self.pointe(lundi)
        self.pointe(mardi)
        feuille = s.feuille_du_mois(self.koffi, lundi)
        with mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 2, 28)):
            s.controler_feuille(feuille, self.chef.utilisateur)          # le responsable atteste quand il veut
            with self.assertRaisesMessage(ErreurMetier, 'mois'):
                s.valider_feuille(feuille, self.rh)                      # le dernier jour du mois n'est pas fini
        self.assertEqual(FeuillePointage.objects.get(pk=feuille.pk).statut, 'CONTROLE')
        with mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 1)):
            s.valider_feuille(feuille, self.rh)
        # Un salarié sorti le 10 n'a plus rien à pointer : sa feuille se valide dès le lendemain.
        s.rouvrir_feuille(feuille, self.rh)
        s.terminer_contrat(Contrat.objects.get(salarie=self.koffi), None, {'date': '2026-02-10', 'motif': 'DEMISSION'})
        with mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 2, 11)):
            s.controler_feuille(feuille, self.chef.utilisateur)
            s.valider_feuille(feuille, self.rh)
        self.assertEqual(feuille.statut, 'VALIDE')

    def test_une_anomalie_apparue_apres_le_controle_bloque_la_validation(self):
        """RG-7.1 — aucune feuille comportant une anomalie non résolue n'est transmise à la paie."""
        JourFerie.objects.bulk_create([JourFerie(date=date(2026, 2, j), libelle='Fermeture') for j in range(1, 29)
                                       if j not in (9, 10)])             # février réduit à deux jours ouvrés
        lundi, mardi = date(2026, 2, 9), date(2026, 2, 10)
        self.pointe(lundi)
        self.pointe(mardi)
        feuille = s.feuille_du_mois(self.koffi, lundi)
        s.controler_feuille(feuille, self.chef.utilisateur)
        tardif = s.pointer(self.koffi, a(mardi, '07:27'), 'ENTREE')      # un badge en double, remonté après le contrôle
        self.assertEqual(tardif.statut, 'ANOMALIE')
        with self.assertRaisesMessage(ErreurMetier, 'anomalie'):
            s.valider_feuille(feuille, self.rh)
        self.assertEqual(FeuillePointage.objects.get(pk=feuille.pk).statut, 'CONTROLE')
        s.rejeter_pointage(tardif, self.rh, {'motif': 'Badgé deux fois'})
        s.valider_feuille(feuille, self.rh)
        self.assertEqual(FeuillePointage.objects.get(pk=feuille.pk).statut, 'VALIDE')

    def test_les_feuilles_du_mois_se_preparent_pour_les_salaries_soumis_au_pointage(self):
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        self.en_poste(awa, horaire=None)                                 # cadre non soumis au pointage
        ancien = Tiers.objects.create(type='SALARIE', nom='Ancien')
        s.terminer_contrat(self.en_poste(ancien), None, {'date': '2026-02-27', 'motif': 'DEMISSION'})
        self.assertEqual(s.preparer_feuilles(date(2026, 3, 1)), 1)
        self.assertEqual([(f.salarie, f.mois, f.statut) for f in FeuillePointage.objects.all()],
                         [(self.koffi, date(2026, 3, 1), 'BRUT')])
        self.assertEqual(s.preparer_feuilles(date(2026, 3, 1)), 0)       # une seule feuille par salarié et par mois

    def test_la_borne_identifie_par_matricule_et_code_pin_et_alterne_entree_et_sortie(self):
        s.definir_pin(self.koffi, None, {'pin': '4821'})
        with self.assertRaises(ErreurMetier):
            s.pointer_a_la_borne(self.koffi.code, '0000', a(LUNDI, '07:25'))
        with self.assertRaises(ErreurMetier):
            s.pointer_a_la_borne('MAT-9999', '4821', a(LUNDI, '07:25'))
        entree = s.pointer_a_la_borne(self.koffi.code, '4821', a(LUNDI, '07:25'))
        sortie = s.pointer_a_la_borne(self.koffi.code, '4821', a(LUNDI, '16:31'))
        self.assertEqual([(p.salarie, p.sens, p.mode, p.statut) for p in (entree, sortie)],
                         [(self.koffi, 'ENTREE', 'PIN', 'RAPPROCHE'), (self.koffi, 'SORTIE', 'PIN', 'RAPPROCHE')])
        self.assertEqual(s.pointer_a_la_borne(self.koffi.code, '4821', a(date(2026, 3, 10), '07:29')).sens, 'ENTREE')
        Tiers.objects.filter(pk=self.koffi.pk).update(actif=False)       # sorti des effectifs : la borne ne le connaît plus
        with self.assertRaises(ErreurMetier):
            s.pointer_a_la_borne(self.koffi.code, '4821', a(date(2026, 3, 10), '16:31'))

    def test_la_borne_se_verrouille_apres_cinq_codes_errones(self):
        s.definir_pin(self.koffi, None, {'pin': '4821'})
        for _ in range(5):
            with self.assertRaisesMessage(ErreurMetier, 'incorrect'):
                s.pointer_a_la_borne(self.koffi.code, '0000', a(LUNDI, '07:25'))
        with self.assertRaisesMessage(ErreurMetier, 'verrouillé jusqu\'à 07:40'):
            s.pointer_a_la_borne(self.koffi.code, '4821', a(LUNDI, '07:26'))             # même avec le bon code
        self.assertEqual(Pointage.objects.count(), 0)
        # Un quart d'heure plus tard, le bon code passe ; quatre erreurs seulement ne verrouillent pas.
        self.assertEqual(s.pointer_a_la_borne(self.koffi.code, '4821', a(LUNDI, '07:40')).sens, 'ENTREE')
        for _ in range(4):
            with self.assertRaisesMessage(ErreurMetier, 'incorrect'):
                s.pointer_a_la_borne(self.koffi.code, '0000', a(LUNDI, '16:30'))
        self.assertEqual(s.pointer_a_la_borne(self.koffi.code, '4821', a(LUNDI, '16:31')).sens, 'SORTIE')
        # Le compteur est reparti de zéro : quatre nouvelles erreurs ne verrouillent toujours pas.
        for _ in range(4):
            with self.assertRaisesMessage(ErreurMetier, 'incorrect'):
                s.pointer_a_la_borne(self.koffi.code, '0000', a(date(2026, 3, 10), '07:20'))
        self.assertEqual(s.pointer_a_la_borne(self.koffi.code, '4821', a(date(2026, 3, 10), '07:25')).sens, 'ENTREE')

    def test_sans_contrat_en_vigueur_le_pointage_est_en_anomalie(self):
        avant = s.pointer(self.koffi, a(date(2025, 12, 15), '07:30'), 'ENTREE')
        self.assertEqual((avant.statut, avant.anomalie), ('ANOMALIE', 'Aucun contrat en vigueur à cette date'))


class Interface(Base):
    """§ 7.2.2 — les événements d'une pointeuse externe arrivent par l'API, en temps réel ou par lot."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.koffi.badge = 'B-0042'
        cls.koffi.save()
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.borne = TerminalPointage.objects.create(code='ATELIER-1', libelle='Pointeuse de l\'atelier',
                                                    usine=Usine.objects.get(code='U01'))
        cls.jeton = s.generer_jeton(cls.borne)

    def setUp(self):
        self.en_poste()

    def lot(self):
        return [{'id': 'EVT-1', 'identifiant': 'B-0042', 'horodatage': '2026-03-09T07:25:00+00:00', 'sens': 'ENTREE'},
                {'id': 'EVT-2', 'identifiant': 'B-9999', 'horodatage': '2026-03-09T07:26:00+00:00', 'sens': 'ENTREE'},
                {'id': 'EVT-3', 'identifiant': 'B-0042', 'horodatage': 'hier matin', 'sens': 'ENTREE'},
                {'id': 'EVT-4', 'identifiant': 'B-0042', 'horodatage': '2026-03-09T07:27:00+00:00', 'sens': 'ENTREE'}]

    def test_un_evenement_illisible_est_rejete_sans_bloquer_les_autres(self):
        bilan = s.recevoir_pointages(self.borne, [
            'pas un événement', {'id': 'A', 'horodatage': '2026-03-09T07:25:00+00:00'},
            {'id': 'B', 'identifiant': 'B-0042', 'horodatage': '2026-03-09T07:25:00+00:00', 'sens': 'ARRIVEE'},
            {'id': 'C', 'identifiant': 'b-0042', 'horodatage': '2026-03-09T07:25:00'}])              # sans fuseau : heure locale
        self.assertEqual([(r['id'], r['statut'], r['motif']) for r in bilan['resultats']],
                         [('', 'REJETE', 'événement illisible'), ('A', 'REJETE', 'identifiant de pointage manquant'),
                          ('B', 'REJETE', 'sens inconnu (ENTREE ou SORTIE attendu)'), ('C', 'RAPPROCHE', '')])
        self.assertEqual((Pointage.objects.get().horodatage, bilan['rejetes'], bilan['recus']), (a(LUNDI, '07:25'), 3, 4))
        self.assertEqual(len(SynchronisationPointage.objects.get().detail.splitlines()), 3)

    def test_un_lot_est_rapproche_des_employes_et_controle(self):
        bilan = s.recevoir_pointages(self.borne, self.lot())
        self.assertEqual([(r['id'], r['statut']) for r in bilan['resultats']],
                         [('EVT-1', 'RAPPROCHE'), ('EVT-2', 'RECU'), ('EVT-3', 'REJETE'), ('EVT-4', 'ANOMALIE')])
        self.assertEqual((bilan['recus'], bilan['rapproches'], bilan['anomalies'], bilan['rejetes']), (4, 1, 1, 1))
        connu, inconnu, doublon = Pointage.objects.order_by('horodatage')
        self.assertEqual((connu.salarie, connu.mode, connu.terminal, connu.reference, connu.statut),
                         (self.koffi, 'API', self.borne, 'EVT-1', 'RAPPROCHE'))
        self.assertEqual((inconnu.salarie, inconnu.identifiant, inconnu.statut, doublon.anomalie),
                         (None, 'B-9999', 'RECU', 'Doublon'))
        # Chaque synchronisation est journalisée, et l'événement illisible y est expliqué.
        journal = SynchronisationPointage.objects.get()
        self.assertEqual((journal.terminal, journal.recus, journal.rapproches, journal.anomalies, journal.rejetes),
                         (self.borne, 4, 1, 1, 1))
        self.assertIn('EVT-3', journal.detail)

    def test_une_retransmission_ne_cree_aucun_doublon(self):
        """Après une coupure réseau, la pointeuse renvoie ses événements : ceux déjà reçus ne sont pas repris."""
        s.recevoir_pointages(self.borne, self.lot())
        bilan = s.recevoir_pointages(self.borne, self.lot()[:2] + [
            {'id': 'EVT-5', 'identifiant': 'B-0042', 'horodatage': '2026-03-09T16:31:00+00:00', 'sens': 'SORTIE'}])
        self.assertEqual([(r['id'], r['statut'], r.get('deja_recu', False)) for r in bilan['resultats']],
                         [('EVT-1', 'RAPPROCHE', True), ('EVT-2', 'RECU', True), ('EVT-5', 'RAPPROCHE', False)])
        self.assertEqual((Pointage.objects.count(), bilan['recus'], bilan['rapproches']), (4, 1, 1))

    def test_un_pointage_non_identifie_se_rapproche_a_la_main(self):
        s.recevoir_pointages(self.borne, self.lot()[1:2])
        inconnu = Pointage.objects.get()
        with self.assertRaises(ErreurMetier):
            s.rapprocher_pointage(inconnu, utilisateur('curieux'), {'salarie': self.koffi.pk})
        with self.assertRaisesMessage(ErreurMetier, 'Choisissez'):
            s.rapprocher_pointage(inconnu, self.rh, {})
        s.rapprocher_pointage(inconnu, self.rh, {'salarie': self.koffi.pk})
        inconnu.refresh_from_db()
        self.assertEqual((inconnu.salarie, inconnu.statut), (self.koffi, 'RAPPROCHE'))
        with self.assertRaises(ErreurMetier):
            s.rapprocher_pointage(inconnu, self.rh, {'salarie': self.koffi.pk})          # déjà rapproché
        # Un badge inconnu se rejette aussi — par le service RH seulement, puisqu'il n'est à personne.
        s.recevoir_pointages(self.borne, [{'id': 'EVT-9', 'identifiant': 'B-7777', 'horodatage': '2026-03-09T07:30:00+00:00'}])
        etranger = Pointage.objects.get(reference='EVT-9')
        chef = Tiers.objects.create(type='SALARIE', nom='Chef d\'atelier', utilisateur=utilisateur('chef'))
        self.koffi.responsable = chef
        self.koffi.save()
        with self.assertRaises(ErreurMetier):
            s.rejeter_pointage(etranger, chef.utilisateur, {'motif': 'Inconnu'})
        s.rejeter_pointage(etranger, self.rh, {'motif': 'Badge de test du fournisseur'})
        self.assertEqual(Pointage.objects.get(pk=etranger.pk).statut, 'REJETE')

    def test_sans_sens_transmis_l_entree_et_la_sortie_alternent(self):
        bilan = s.recevoir_pointages(self.borne, [
            {'id': 'A', 'identifiant': 'B-0042', 'horodatage': '2026-03-09T07:25:00+00:00'},
            {'id': 'B', 'identifiant': self.koffi.code, 'horodatage': '2026-03-09T16:31:00+00:00', 'mode': 'BIOMETRIE'}])
        self.assertEqual([(p.sens, p.mode, p.statut) for p in Pointage.objects.order_by('horodatage')],
                         [('ENTREE', 'API', 'RAPPROCHE'), ('SORTIE', 'BIOMETRIE', 'RAPPROCHE')])
        self.assertEqual(bilan['rapproches'], 2)

    def test_l_api_exige_le_jeton_du_terminal(self):
        import json
        envoi = lambda corps, jeton=None, **kw: self.client.post(                     # noqa: E731
            '/api/pointages/', corps if isinstance(corps, str) else json.dumps(corps), content_type='application/json',
            **({'HTTP_AUTHORIZATION': f'Bearer {jeton}'} if jeton else {}), **kw)
        self.assertEqual([envoi(self.lot()).status_code, envoi(self.lot(), 'faux-jeton').status_code], [401, 401])
        self.assertEqual((envoi('{pas du json', self.jeton).status_code, self.client.get('/api/pointages/').status_code),
                         (400, 405))
        self.assertEqual([envoi(corps, self.jeton).status_code for corps in ('"bonjour"', '42')], [400, 400])
        reponse = envoi(self.lot()[0], self.jeton)                       # temps réel : un seul événement
        self.assertEqual((reponse.status_code, reponse.json()['rapproches'], reponse.json()['resultats'][0]['statut']),
                         (200, 1, 'RAPPROCHE'))
        reponse = envoi({'evenements': self.lot()}, self.jeton)          # par lot
        self.assertEqual((reponse.status_code, reponse.json()['recus'], Pointage.objects.count()), (200, 3, 3))
        # Un nouveau jeton remplace l'ancien ; un terminal désactivé n'est plus écouté.
        nouveau = s.generer_jeton(self.borne)
        self.assertEqual([envoi(self.lot(), self.jeton).status_code, envoi(self.lot(), nouveau).status_code], [401, 200])
        self.borne.actif = False
        self.borne.save()
        self.assertEqual(envoi(self.lot(), nouveau).status_code, 401)
        self.assertNotIn(nouveau, TerminalPointage.objects.get().jeton)  # conservé chiffré


class Conges(Base):
    """§ 7.2.4 — types de congé paramétrables, acquisition mensuelle et soldes par employé."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.annuel = TypeAbsence.objects.get(code='CONGE-ANNUEL')        # 2,2 jours ouvrables acquis chaque mois
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)

    def reprise(self, jours, le, salarie=None):
        s.ajuster_solde(salarie or self.koffi, None, {'type': self.annuel.pk, 'nature': 'INITIAL', 'jours': str(jours),
                                                      'date': le, 'motif': 'Reprise des soldes'})

    def test_le_decompte_exclut_le_repos_hebdomadaire_et_les_jours_feries(self):
        self.en_poste()
        sans_horaire = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        self.en_poste(sans_horaire, horaire=None)

        def durees(salarie=None):
            return [len(s.jours_decomptes(salarie or self.koffi, TypeAbsence.objects.get(code=code), LUNDI, date(2026, 3, 22)))
                    for code in ('CONGE-ANNUEL', 'RECUP', 'MALADIE')]
        # Du lundi 9 au dimanche 22 mars : quatorze jours consécutifs, soit douze jours ouvrables (du lundi au samedi),
        # dix jours travaillés par Koffi (du lundi au vendredi) et quatorze jours calendaires.
        self.assertEqual(durees(), [12, 10, 14])
        self.assertEqual(durees(sans_horaire), [12, 10, 14])             # sans horaire théorique : du lundi au vendredi
        en_equipe = Tiers.objects.create(type='SALARIE', nom='Lassina Ouattara')
        self.en_poste(en_equipe, horaire=Horaire.objects.get(code='EQUIPE-A'))           # du lundi au samedi
        self.assertEqual(durees(en_equipe), [12, 12, 14])
        JourFerie.objects.create(date=date(2026, 3, 20), libelle='Fête de fin du ramadan')        # un vendredi
        self.assertEqual(durees(), [11, 9, 14])

    def test_un_type_se_parametre_de_facon_coherente(self):
        def type_absence(**reglages):
            return TypeAbsence(**{'code': 'ESSAI', 'libelle': 'Essai', 'famille': 'CONGE', **reglages})
        type_absence(solde=True, acquisition=2).full_clean()
        for incoherent in (type_absence(acquisition=2),                  # une acquisition suppose un solde
                           type_absence(traitement='PARTIEL', taux_maintien=120)):
            with self.assertRaises(ValidationError):
                incoherent.full_clean()
        self.assertEqual([TypeAbsence(code=c).abrege() for c in ('CONGE-ANNUEL', 'MALADIE', 'NON-JUSTIFIEE')], ['CA', 'MAL', 'NJ'])

    def test_la_periode_de_reference_s_ouvre_le_mois_parametre(self):
        from core.models import Parametre
        self.assertEqual(s.periode_reference(date(2026, 3, 15)), (date(2026, 1, 1), date(2026, 12, 31)))
        s.param('CONGES_MOIS_REFERENCE')
        Parametre.objects.filter(cle='CONGES_MOIS_REFERENCE').update(valeur='6')         # de juin à mai
        self.assertEqual([s.periode_reference(j) for j in (date(2026, 3, 15), date(2026, 6, 1))],
                         [(date(2025, 6, 1), date(2026, 5, 31)), (date(2026, 6, 1), date(2027, 5, 31))])

    def test_le_conge_annuel_s_acquiert_chaque_mois(self):
        self.en_poste()                                                  # depuis le 5 janvier 2026
        self.assertEqual(s.acquerir_conges(date(2026, 2, 1)), 1)
        self.assertEqual(s.acquerir_conges(date(2026, 2, 15)), 0)        # un seul crédit par salarié et par mois
        self.assertEqual(s.solde(self.koffi, self.annuel),
                         {'acquis': D('2.2'), 'pris': 0, 'solde': D('2.2'), 'en_attente': 0, 'disponible': D('2.2')})
        m = MouvementConge.objects.get()
        self.assertEqual((m.salarie, m.type_absence, m.nature, m.date, m.jours, m.mois),
                         (self.koffi, self.annuel, 'ACQUISITION', date(2026, 2, 28), D('2.2'), date(2026, 2, 1)))

    def test_l_acquisition_est_proratisee_a_la_presence_dans_le_mois(self):
        """Février 2026 compte 24 jours ouvrables."""
        self.en_poste()
        entrant, sortant, futur, projet = (Tiers.objects.create(type='SALARIE', nom=n) for n in 'ABCD')
        self.en_poste(entrant, date_debut=date(2026, 2, 16))             # 12 jours ouvrables sur 24
        s.terminer_contrat(self.en_poste(sortant), None, {'date': '2026-02-07', 'motif': 'DEMISSION'})    # 6 sur 24
        self.en_poste(futur, date_debut=date(2026, 3, 2))                # pas encore là en février
        self.contrat(projet)                                             # contrat encore en préparation
        self.assertEqual(s.acquerir_conges(date(2026, 2, 1)), 3)
        self.assertEqual([s.solde(x, self.annuel)['acquis'] for x in (self.koffi, entrant, sortant, futur, projet)],
                         [D('2.2'), D('1.1'), D('0.55'), 0, 0])

    def test_un_jour_ferie_n_est_pas_un_jour_ouvrable_du_mois(self):
        JourFerie.objects.create(date=date(2026, 2, 3), libelle='Jour chômé')              # 23 jours ouvrables en février
        entrant = Tiers.objects.create(type='SALARIE', nom='Entrant')
        self.en_poste(entrant, date_debut=date(2026, 2, 16))             # 12 jours sur 23
        s.acquerir_conges(date(2026, 2, 1))
        self.assertEqual(s.solde(entrant, self.annuel)['acquis'], D('1.15'))
        self.assertIn('12 jour(s) de travail effectif sur 23', MouvementConge.objects.get().libelle)

    def test_les_jours_supplementaires_d_anciennete_et_de_famille_s_ajoutent_a_la_date_anniversaire(self):
        """Barème livré : un jour de plus par an après 5 ans, deux après 10 ans ; deux jours par enfant à charge à partir
        du quatrième pour les mères."""
        self.koffi.sexe, self.koffi.enfants_a_charge = 'M', 5
        self.koffi.save()
        self.en_poste(date_debut=date(2016, 3, 15))                      # dix ans d'ancienneté le 15 mars 2026
        fatou = Tiers.objects.create(type='SALARIE', nom='Fatou Diabaté', sexe='F', enfants_a_charge=5)
        self.en_poste(fatou, date_debut=date(2025, 3, 10))               # un an en mars 2026 : pas encore de jour d'ancienneté
        nouvelle = Tiers.objects.create(type='SALARIE', nom='Mariam Sylla', sexe='F', enfants_a_charge=5)
        self.en_poste(nouvelle, date_debut=date(2026, 3, 2))             # embauchée ce mois-ci : rien avant un an
        s.acquerir_conges(date(2026, 2, 1))
        self.assertEqual([s.solde(x, self.annuel)['acquis'] for x in (self.koffi, fatou)], [D('2.2'), D('2.2')])
        s.acquerir_conges(date(2026, 3, 1))
        self.assertEqual([s.solde(x, self.annuel)['acquis'] for x in (self.koffi, fatou, nouvelle)], [D('6.4'), D('8.4'), D('2.2')])
        self.assertEqual(sorted(MouvementConge.objects.filter(nature='MAJORATION').values_list('salarie__nom', 'jours', 'date')),
                         [('Fatou Diabaté', 4, date(2026, 3, 31)), ('Koffi Yao', 2, date(2026, 3, 31))])

    def test_le_solde_de_reprise_tient_lieu_des_acquisitions_anterieures(self):
        self.en_poste(date_debut=date(2020, 1, 6))
        self.reprise('18,5', '2026-02-28')
        self.assertEqual(s.acquerir_conges(date(2026, 2, 1)), 0)         # février est déjà dans le solde repris
        self.assertEqual(s.acquerir_conges(date(2026, 3, 1)), 1)
        self.assertEqual(s.solde(self.koffi, self.annuel)['solde'], D('20.7'))

    def test_le_solde_non_reportable_expire_au_changement_de_periode(self):
        """Période de référence : l'année civile. Avec un report limité à cinq jours, le surplus est perdu au 31 décembre."""
        self.annuel.report_max = 5
        self.annuel.save()
        self.en_poste(date_debut=date(2025, 2, 3))
        self.reprise(9, '2025-12-31')
        s.acquerir_conges(date(2026, 1, 1))
        expiration = MouvementConge.objects.get(nature='EXPIRATION')
        self.assertEqual((expiration.jours, expiration.date), (-4, date(2025, 12, 31)))
        self.assertEqual(s.solde(self.koffi, self.annuel)['solde'], D('7.2'))    # cinq jours reportés, 2,2 acquis en janvier
        s.acquerir_conges(date(2026, 2, 1))                              # en cours de période, plus rien n'expire
        self.assertEqual((MouvementConge.objects.filter(nature='EXPIRATION').count(), s.solde(self.koffi, self.annuel)['solde']),
                         (1, D('9.4')))

    def test_un_conge_deja_pose_consomme_d_abord_le_solde_de_l_ancienne_periode(self):
        """Report limité à cinq jours : avec neuf jours fin décembre et trois jours déjà posés en février, un seul expire."""
        self.annuel.report_max, self.annuel.anciennete_minimale, self.annuel.tranche_continue = 5, 0, 0
        self.annuel.save()
        self.en_poste(date_debut=date(2025, 2, 3))
        self.reprise(9, '2025-12-31')
        pose = DemandeAbsence.objects.create(salarie=self.koffi, type_absence=self.annuel, date_debut=date(2026, 2, 9),
                                             date_fin=date(2026, 2, 11))
        PieceJointe.objects.create(objet_type=pose._meta.label, objet_id=pose.pk, fichier='pieces/demande.pdf', libelle='Demande')
        s.soumettre_demande(pose)
        s.approuver_demande(pose)
        s.approuver_demande(pose)
        self.assertEqual((pose.statut, pose.jours), ('APPROUVEE', 3))
        s.acquerir_conges(date(2026, 1, 1))
        self.assertEqual((MouvementConge.objects.get(nature='EXPIRATION').jours, s.solde(self.koffi, self.annuel)['solde']),
                         (-1, D('7.2')))                                 # 9 − 3 pris − 1 expiré + 2,2 acquis en janvier

    def test_sans_limite_de_report_le_solde_est_conserve(self):
        self.en_poste(date_debut=date(2025, 2, 3))
        self.reprise(9, '2025-12-31')
        s.acquerir_conges(date(2026, 1, 1))
        self.assertEqual(s.solde(self.koffi, self.annuel)['solde'], D('11.2'))

    def test_un_ajustement_de_solde_se_motive_et_revient_au_service_rh(self):
        self.en_poste()
        ajustement = {'type': self.annuel.pk, 'jours': '-1,5', 'date': '2026-03-31', 'motif': 'Régularisation'}
        with self.assertRaises(ErreurMetier):
            s.ajuster_solde(self.koffi, utilisateur('curieux'), ajustement)
        maladie = TypeAbsence.objects.get(code='MALADIE')
        for refuse, saisie in (('motif', {'motif': ''}), ('date', {'date': ''}), ('nombre de jours', {'jours': '0'}),
                               ('géré en solde', {'type': maladie.pk}), ('géré en solde', {'type': ''})):
            with self.assertRaisesMessage(ErreurMetier, refuse):
                s.ajuster_solde(self.koffi, self.rh, {**ajustement, **saisie})
        s.ajuster_solde(self.koffi, self.rh, ajustement)
        m = MouvementConge.objects.get()
        self.assertEqual((m.nature, m.jours, m.date, m.saisi_par, m.libelle),
                         ('AJUSTEMENT', D('-1.5'), date(2026, 3, 31), self.rh, 'Régularisation'))
        self.assertEqual(s.solde(self.koffi, self.annuel)['solde'], D('-1.5'))


class Demandes(Base):
    """§ 7.2.5 — congés, permissions et absences partagent un circuit : le collaborateur demande, son responsable puis,
    selon le type, le service RH décident. Approuvée, la demande met à jour le solde, bloque le planning et prépare la paie.

    Koffi est en poste depuis le 2 janvier 2024 ; sauf mention contraire, nous sommes le lundi 2 février 2026.
    """
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef d\'atelier', utilisateur=utilisateur('chef'))
        cls.koffi.responsable, cls.koffi.utilisateur = cls.chef, utilisateur('koffi')
        cls.koffi.save()
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.annuel, cls.sans_solde, cls.maladie, cls.mariage, cls.deces, cls.naissance = (
            TypeAbsence.objects.get(code=c) for c in ('CONGE-ANNUEL', 'SANS-SOLDE', 'MALADIE', 'PERM-MARIAGE', 'PERM-DECES',
                                                      'PERM-NAISSANCE'))

    def setUp(self):
        self.en_poste(date_debut=date(2024, 1, 2))
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 2, 2))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def reprise(self, jours, le='2026-01-31', salarie=None):
        s.ajuster_solde(salarie or self.koffi, None, {'type': self.annuel.pk, 'nature': 'INITIAL', 'jours': str(jours),
                                                      'date': le, 'motif': 'Reprise des soldes'})

    def demande(self, type_absence=None, debut=LUNDI, fin=date(2026, 3, 22), salarie=None, **champs):
        """Par défaut : congé annuel de Koffi du lundi 9 au dimanche 22 mars 2026, soit douze jours ouvrables."""
        return DemandeAbsence.objects.create(salarie=salarie or self.koffi, type_absence=type_absence or self.annuel,
                                             date_debut=debut, date_fin=fin, **champs)

    def piece(self, demande):
        PieceJointe.objects.create(objet_type=demande._meta.label, objet_id=demande.pk, fichier='pieces/justificatif.pdf',
                                   libelle='Justificatif')
        return demande

    def approuver(self, demande):
        """Déposée par le salarié, puis approuvée par chaque valideur de son circuit."""
        s.soumettre_demande(demande, demande.salarie.utilisateur)
        while demande.statut in DemandeAbsence.EN_ATTENTE:
            s.approuver_demande(demande, self.chef.utilisateur if demande.statut == 'SOUMISE' else self.rh)
        return demande

    def disponible(self, salarie=None):
        return s.solde(salarie or self.koffi, self.annuel)['disponible']

    # -- circuit

    def test_le_conge_approuve_par_le_responsable_puis_le_service_rh_est_deduit_du_solde(self):
        self.reprise(20)
        d = self.demande()
        self.assertEqual((d.numero, d.statut, d.jours), ('ABS-2026-0001', 'BROUILLON', 12))
        with self.assertRaises(ErreurMetier):
            s.soumettre_demande(d, self.chef.utilisateur)                # chacun dépose ses propres demandes
        s.soumettre_demande(d, self.koffi.utilisateur)
        self.assertEqual((d.statut, d.date_soumission, d.saisie_par, d.hors_delai, self.disponible()),
                         ('SOUMISE', date(2026, 2, 2), self.koffi.utilisateur, False, 8))
        with self.assertRaisesMessage(ErreurMetier, 'déjà été déposée'):
            s.soumettre_demande(d, self.koffi.utilisateur)
        for intrus in (self.koffi.utilisateur, self.rh, utilisateur('collegue')):
            with self.assertRaises(ErreurMetier):
                s.approuver_demande(d, intrus)                           # la première décision revient au responsable
        s.approuver_demande(d, self.chef.utilisateur)
        self.assertEqual((d.statut, d.approbateur, MouvementConge.objects.filter(nature='PRISE').count()),
                         ('VALIDATION_RH', self.chef.utilisateur, 0))
        with self.assertRaises(ErreurMetier):
            s.approuver_demande(d, self.chef.utilisateur)                # la seconde, au service RH
        s.approuver_demande(d, self.rh)
        d.refresh_from_db()
        self.assertEqual((d.statut, d.valideur_rh, d.jours), ('APPROUVEE', self.rh, 12))
        self.assertEqual(s.solde(self.koffi, self.annuel),
                         {'acquis': 20, 'pris': 12, 'solde': 8, 'en_attente': 0, 'disponible': 8})
        prise = MouvementConge.objects.get(nature='PRISE')
        self.assertEqual((prise.demande, prise.jours, prise.date), (d, -12, LUNDI))
        self.assertEqual(d.maintien(), {100: 12})                        # rubrique congé payé : salaire maintenu
        for decision in (s.approuver_demande, s.refuser_demande):        # plus rien à décider
            with self.assertRaisesMessage(ErreurMetier, 'n\'attend pas de décision'):
                decision(d, self.rh, {'motif': 'Trop tard'})
        with self.assertRaisesMessage(ErreurMetier, 'n\'attend pas de décision'):
            s.approuver_demande(self.demande(debut=date(2026, 6, 1), fin=date(2026, 6, 14)), self.chef.utilisateur)     # un brouillon

    def test_chaque_type_suit_son_circuit_de_validation(self):
        # Maladie : le certificat va droit au service RH, sans passer par le responsable.
        arret = self.piece(self.demande(self.maladie, LUNDI, date(2026, 3, 11)))
        s.soumettre_demande(arret, self.koffi.utilisateur)
        self.assertEqual(arret.statut, 'VALIDATION_RH')
        with self.assertRaises(ErreurMetier):
            s.approuver_demande(arret, self.chef.utilisateur)
        s.approuver_demande(arret, self.rh)
        self.assertEqual((arret.statut, arret.approbateur, arret.valideur_rh), ('APPROUVEE', None, self.rh))
        # Permission : le responsable décide seul.
        permission = self.piece(self.demande(self.mariage, date(2026, 4, 6), date(2026, 4, 9)))
        s.soumettre_demande(permission, self.koffi.utilisateur)
        s.approuver_demande(permission, self.chef.utilisateur)
        self.assertEqual(permission.statut, 'APPROUVEE')
        # Absence non justifiée : elle ne se demande pas, le service RH la constate — et sa saisie vaut décision.
        constat = self.demande(TypeAbsence.objects.get(code='NON-JUSTIFIEE'), date(2026, 4, 20), date(2026, 4, 20))
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            s.soumettre_demande(constat, self.koffi.utilisateur)
        s.soumettre_demande(constat, self.rh)
        self.assertEqual((constat.statut, constat.saisie_par, constat.valideur_rh, constat.maintien()),
                         ('APPROUVEE', self.rh, self.rh, {0: 1}))        # une journée retenue sur le salaire
        # Le service RH ne valide pas sa propre demande.
        nadia = Tiers.objects.create(type='SALARIE', nom='Nadia', utilisateur=self.rh)
        self.en_poste(nadia, date_debut=date(2024, 1, 2))
        sienne = self.piece(self.demande(self.maladie, LUNDI, date(2026, 3, 10), salarie=nadia))
        s.soumettre_demande(sienne, self.rh)
        self.assertEqual(sienne.statut, 'VALIDATION_RH')
        with self.assertRaises(ErreurMetier):
            s.approuver_demande(sienne, self.rh)

    def test_un_refus_se_motive_et_une_demande_s_annule(self):
        self.reprise(20)
        refusee = self.demande()
        s.soumettre_demande(refusee, self.koffi.utilisateur)
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.refuser_demande(refusee, self.chef.utilisateur, {})
        with self.assertRaises(ErreurMetier):
            s.refuser_demande(refusee, self.rh, {'motif': 'Trop tôt'})   # la demande n'est pas encore à son niveau
        s.refuser_demande(refusee, self.chef.utilisateur, {'motif': 'Campagne en cours'})
        self.assertEqual((refusee.statut, refusee.motif_refus, self.disponible()), ('REFUSEE', 'Campagne en cours', 20))
        # En attente, le salarié retire lui-même sa demande.
        retiree = self.demande(debut=date(2026, 4, 6), fin=date(2026, 4, 19))
        s.soumettre_demande(retiree, self.koffi.utilisateur)
        with self.assertRaises(ErreurMetier):
            s.annuler_demande(retiree, utilisateur('collegue'))
        s.annuler_demande(retiree, self.koffi.utilisateur)
        self.assertEqual((retiree.statut, self.disponible()), ('ANNULEE', 20))
        for close in (retiree, refusee):
            with self.assertRaisesMessage(ErreurMetier, 'ne peut plus être annulée'):
                s.annuler_demande(close, self.rh)
        # Approuvée, seul le service RH l'annule : le solde et les jours sont rendus.
        approuvee = self.approuver(self.demande(debut=date(2026, 5, 4), fin=date(2026, 5, 17)))
        self.assertEqual(self.disponible(), 8)
        with self.assertRaises(ErreurMetier):
            s.annuler_demande(approuvee, self.koffi.utilisateur)
        s.annuler_demande(approuvee, self.rh)
        self.assertEqual((approuvee.statut, approuvee.journees.count(), MouvementConge.objects.filter(nature='PRISE').count(),
                          self.disponible()), ('ANNULEE', 0, 0, 20))

    def test_deux_demandes_ne_se_chevauchent_pas(self):
        self.reprise(20)
        premiere = self.demande()                                        # du 9 au 22 mars
        s.soumettre_demande(premiere, self.koffi.utilisateur)
        seconde = self.piece(self.demande(self.mariage, date(2026, 3, 20), date(2026, 3, 24)))
        with self.assertRaisesMessage(ErreurMetier, 'chevauche'):
            s.soumettre_demande(seconde, self.koffi.utilisateur)
        s.refuser_demande(premiere, self.chef.utilisateur, {'motif': 'Campagne en cours'})
        s.soumettre_demande(seconde, self.koffi.utilisateur)             # refusée, la première ne bloque plus la période
        self.assertEqual(seconde.statut, 'SOUMISE')
        # Un seul jour commun suffit, à l'un ou l'autre bout de la permission du 20 au 24 mars...
        for debut, fin in ((date(2026, 3, 17), date(2026, 3, 20)), (date(2026, 3, 24), date(2026, 3, 27))):
            with self.assertRaisesMessage(ErreurMetier, 'chevauche'):
                s.soumettre_demande(self.piece(self.demande(self.mariage, debut, fin)), self.koffi.utilisateur)
        # ...mais deux demandes qui se suivent ne se chevauchent pas.
        for type_absence, debut, fin in ((self.deces, date(2026, 3, 16), date(2026, 3, 19)),
                                         (self.naissance, date(2026, 3, 25), date(2026, 3, 26))):
            voisine = self.piece(self.demande(type_absence, debut, fin))
            s.soumettre_demande(voisine, self.koffi.utilisateur)
            self.assertEqual(voisine.statut, 'SOUMISE')

    def test_une_demande_incoherente_est_ecartee(self):
        with self.assertRaises(ValidationError):
            self.demande(debut=date(2026, 3, 22), fin=LUNDI).full_clean()               # finit avant de commencer
        dimanche = self.demande(self.mariage, date(2026, 3, 15), date(2026, 3, 15))
        with self.assertRaisesMessage(ErreurMetier, 'aucun jour'):
            s.soumettre_demande(dimanche, self.koffi.utilisateur)        # un dimanche seul ne compte aucun jour ouvrable
        avant = self.demande(self.mariage, date(2023, 12, 4), date(2023, 12, 5))
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            s.soumettre_demande(avant, self.koffi.utilisateur)           # pas encore embauché

    # -- congé annuel (RG-7.2)

    def test_un_conge_ne_depasse_pas_le_solde_disponible(self):
        self.reprise(20)
        s.soumettre_demande(self.demande(), self.koffi.utilisateur)      # douze jours en attente : il en reste huit
        seconde = self.demande(debut=date(2026, 4, 6), fin=date(2026, 4, 15))            # neuf jours ouvrables
        with self.assertRaisesMessage(ErreurMetier, 'Solde insuffisant'):
            s.soumettre_demande(seconde, self.koffi.utilisateur)
        seconde.date_fin = date(2026, 4, 14)                             # huit jours
        seconde.save()
        s.soumettre_demande(seconde, self.koffi.utilisateur)
        self.assertEqual((seconde.jours, self.disponible()), (8, 0))
        s.approuver_demande(seconde, self.chef.utilisateur)              # ses propres jours en attente ne lui sont pas opposés
        self.assertEqual(seconde.statut, 'VALIDATION_RH')

    def test_le_conge_annuel_attend_douze_mois_de_travail_effectif(self):
        """RG-7.2 — le congé annuel ne se prend qu'après douze mois de travail effectif chez l'employeur."""
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné', responsable=self.chef)
        self.en_poste(awa, date_debut=date(2025, 6, 1))
        self.reprise(30, salarie=awa)
        self.horloge.return_value = date(2025, 8, 3)                     # une permission, elle, est du travail effectif
        self.approuver(self.piece(self.demande(self.mariage, date(2025, 9, 1), date(2025, 9, 4), salarie=awa)))
        refuse = self.demande(self.sans_solde, date(2025, 10, 1), date(2025, 10, 30), salarie=awa)
        s.soumettre_demande(refuse)                                      # un congé sans solde refusé ne suspend rien
        s.refuser_demande(refuse, self.chef.utilisateur, {'motif': 'Campagne en cours'})
        self.horloge.return_value = date(2026, 2, 2)
        trop_tot = self.demande(debut=date(2026, 5, 11), fin=date(2026, 5, 24), salarie=awa)     # onze mois révolus
        with self.assertRaisesMessage(ErreurMetier, '12 mois de travail effectif'):
            s.soumettre_demande(trop_tot)
        s.soumettre_demande(self.demande(debut=date(2026, 6, 1), fin=date(2026, 6, 14), salarie=awa))
        # Un congé sans solde n'est pas du travail effectif : trente jours pris en 2025 reculent d'autant l'échéance.
        bintou = Tiers.objects.create(type='SALARIE', nom='Bintou Traoré', responsable=self.chef)
        self.en_poste(bintou, date_debut=date(2025, 6, 1))
        self.reprise(30, salarie=bintou)
        self.horloge.return_value = date(2025, 8, 3)
        self.approuver(self.demande(self.sans_solde, date(2025, 9, 1), date(2025, 9, 30), salarie=bintou))
        self.horloge.return_value = date(2026, 2, 2)
        self.assertEqual([s.anciennete(x, date(2026, 6, 1)) for x in (awa, bintou)], [12, 11])
        with self.assertRaisesMessage(ErreurMetier, '12 mois de travail effectif'):
            s.soumettre_demande(self.demande(debut=date(2026, 6, 1), fin=date(2026, 6, 14), salarie=bintou))
        s.soumettre_demande(self.demande(debut=date(2026, 7, 1), fin=date(2026, 7, 14), salarie=bintou))

    def test_le_fractionnement_preserve_une_tranche_continue_de_quatorze_jours(self):
        """RG-7.2 — fin septembre, Koffi a seize jours ; d'ici la fin de l'année il en acquerra encore 6,6 (trois mois).
        Une tranche de quatorze jours consécutifs consomme douze jours ouvrables."""
        self.reprise(16, '2026-09-30')
        self.horloge.return_value = date(2026, 10, 12)
        court = self.demande(debut=date(2026, 11, 2), fin=date(2026, 11, 13))            # onze jours : il en resterait 11,6
        with self.assertRaisesMessage(ErreurMetier, '14 jours consécutifs'):
            s.soumettre_demande(court, self.koffi.utilisateur)
        court.date_fin = date(2026, 11, 12)                              # dix jours : il en reste 12,6, assez pour la tranche
        court.save()
        s.soumettre_demande(court, self.koffi.utilisateur)
        self.assertEqual(court.statut, 'SOUMISE')
        # Ce premier congé court n'est pas la tranche continue : deux jours de plus ne laisseraient que 10,6 jours.
        with self.assertRaisesMessage(ErreurMetier, '14 jours consécutifs'):
            s.soumettre_demande(self.demande(debut=date(2026, 12, 7), fin=date(2026, 12, 8)), self.koffi.utilisateur)

    def test_une_fois_la_tranche_continue_posee_le_reste_se_fractionne_librement(self):
        self.reprise(26, '2026-09-30')
        self.horloge.return_value = date(2026, 10, 12)
        tranche = self.demande(debut=date(2026, 11, 2), fin=date(2026, 11, 15))          # quatorze jours consécutifs
        s.soumettre_demande(tranche, self.koffi.utilisateur)             # une tranche entière n'est pas un fractionnement
        court = self.demande(debut=date(2026, 12, 7), fin=date(2026, 12, 19))            # douze jours ouvrables en treize jours
        s.soumettre_demande(court, self.koffi.utilisateur)
        self.assertEqual((tranche.jours, court.jours, self.disponible()), (12, 12, 2))

    # -- permissions (RG-7.3) et maladie (§ 7.2.3)

    def test_les_permissions_familiales_sont_remunerees_dans_la_limite_du_plafond_annuel(self):
        """RG-7.3 — dix jours par an ; au-delà, la permission accordée n'est pas rémunérée."""
        self.reprise(20)
        trop_longue = self.piece(self.demande(self.mariage, LUNDI, date(2026, 3, 13)))
        with self.assertRaisesMessage(ErreurMetier, '4 jours'):
            s.soumettre_demande(trop_longue, self.koffi.utilisateur)     # le barème accorde quatre jours pour un mariage
        mariage = self.approuver(self.piece(self.demande(self.mariage, LUNDI, date(2026, 3, 12))))              # 4 jours
        deces = self.approuver(self.piece(self.demande(self.deces, date(2026, 5, 4), date(2026, 5, 8))))        # 5 : 9 sur 10
        naissance = self.approuver(self.piece(self.demande(self.naissance, date(2026, 9, 7), date(2026, 9, 8))))
        self.assertEqual([list(d.journees.values_list('maintien', flat=True)) for d in (mariage, deces, naissance)],
                         [[100] * 4, [100] * 5, [100, 0]])               # le onzième jour de l'année n'est plus rémunéré
        self.assertEqual(s.solde(self.koffi, self.annuel)['solde'], 20)  # jamais déduites du congé payé
        self.assertFalse(MouvementConge.objects.filter(nature='PRISE').exists())
        # Le plafond est annuel : il repart de zéro en janvier.
        suivante = self.approuver(self.piece(self.demande(self.deces, date(2027, 1, 4), date(2027, 1, 8))))
        self.assertEqual(suivante.maintien(), {100: 5})
        # Événement hors du foyer : la permission est accordée sans rémunération.
        autre = self.approuver(self.piece(self.demande(TypeAbsence.objects.get(code='PERM-AUTRE'), date(2026, 10, 5),
                                                       date(2026, 10, 6))))
        self.assertEqual(autre.maintien(), {0: 2})

    def test_le_maintien_du_salaire_en_maladie_suit_l_anciennete(self):
        """§ 7.2.3 — barème livré : cinq jours à plein salaire la première année ; de un à cinq ans, un mois à plein salaire
        puis deux mois à demi-salaire ; au-delà de cinq ans, deux mois puis quatre mois."""
        nouvelle, ancien = (Tiers.objects.create(type='SALARIE', nom=n) for n in ('Awa Koné', 'Yao Kouamé'))
        self.en_poste(nouvelle, date_debut=date(2026, 2, 16))
        self.en_poste(ancien, date_debut=date(2019, 1, 7))
        arrets = [self.approuver(self.piece(self.demande(self.maladie, debut, fin, salarie=x))) for x, debut, fin in (
            (self.koffi, date(2026, 3, 1), date(2026, 6, 18)),           # 110 jours calendaires, deux ans d'ancienneté
            (self.koffi, date(2026, 10, 5), date(2026, 10, 9)),          # rechute la même année : droits épuisés
            (nouvelle, date(2026, 3, 2), date(2026, 3, 11)),             # dix jours, embauchée depuis deux semaines
            (ancien, date(2026, 3, 2), date(2026, 5, 10)))]              # 70 jours, sept ans d'ancienneté
        self.assertEqual([d.maintien() for d in arrets], [{100: 30, 50: 60, 0: 20}, {0: 5}, {100: 5, 0: 5}, {100: 60, 50: 10}])

    def test_un_maintien_partiel_applique_le_taux_du_type(self):
        partiel = TypeAbsence.objects.create(code='SOINS', libelle='Soins d\'un enfant malade', famille='ABSENCE', decompte='OUVRES',
                                             traitement='PARTIEL', taux_maintien=60)
        self.assertEqual(self.approuver(self.demande(partiel, LUNDI, date(2026, 3, 11))).maintien(), {60: 3})

    # -- justificatif et délai de prévenance

    def test_hors_delai_de_prevenance_la_demande_se_justifie(self):
        self.reprise(20)
        a_temps = self.demande(debut=date(2026, 2, 17), fin=date(2026, 3, 2))            # quinze jours avant, tout juste
        s.soumettre_demande(a_temps, self.koffi.utilisateur)
        self.assertFalse(a_temps.hors_delai)
        s.annuler_demande(a_temps, self.koffi.utilisateur)
        tardive = self.demande(debut=date(2026, 2, 9), fin=date(2026, 2, 22))            # dans une semaine : il en faut deux
        with self.assertRaisesMessage(ErreurMetier, 'prévenance'):
            s.soumettre_demande(tardive, self.koffi.utilisateur)
        s.soumettre_demande(self.piece(tardive), self.koffi.utilisateur)
        self.assertEqual((tardive.statut, tardive.hors_delai), ('SOUMISE', True))

    def test_une_absence_constatee_apres_coup_n_a_pas_de_delai_de_prevenance(self):
        constat = self.demande(TypeAbsence.objects.get(code='NON-JUSTIFIEE'), date(2026, 1, 28), date(2026, 1, 28))
        s.soumettre_demande(constat, self.rh)                            # mercredi dernier : constatée cinq jours après
        self.assertEqual((constat.statut, constat.hors_delai), ('APPROUVEE', False))

    def test_le_justificatif_se_transmet_dans_le_delai_du_type(self):
        arret = self.demande(self.maladie, date(2026, 2, 2), date(2026, 2, 6))
        self.assertEqual(arret.justificatif_attendu(), date(2026, 2, 5))                 # certificat sous trois jours
        s.soumettre_demande(arret, self.koffi.utilisateur)               # il prévient d'abord, le certificat suit
        self.horloge.return_value = date(2026, 2, 5)                     # dernier jour du délai : rien n'est encore en retard
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        self.en_poste(awa, date_debut=date(2024, 1, 2))
        s.soumettre_demande(self.demande(self.maladie, date(2026, 2, 2), date(2026, 2, 3), salarie=awa))
        self.horloge.return_value = date(2026, 2, 6)                     # délai dépassé, toujours pas de certificat
        with self.assertRaisesMessage(ErreurMetier, 'justificatif'):
            s.approuver_demande(arret, self.rh)
        s.approuver_demande(self.piece(arret), self.rh)
        self.assertEqual(arret.statut, 'APPROUVEE')
        tardif = self.demande(self.maladie, date(2026, 1, 26), date(2026, 1, 27))        # déclaré dix jours après, sans pièce
        with self.assertRaisesMessage(ErreurMetier, 'justificatif'):
            s.soumettre_demande(tardif, self.koffi.utilisateur)

    def test_les_justificatifs_en_retard_sont_signales_au_service_rh(self):
        arret = self.demande(self.maladie, date(2026, 2, 2), date(2026, 2, 4))
        s.soumettre_demande(arret, self.koffi.utilisateur)
        s.approuver_demande(arret, self.rh)                              # accordé sur parole, dans le délai de trois jours
        sans_exigence = self.approuver(self.demande(TypeAbsence.objects.get(code='EVT-PERSONNEL'), date(2026, 2, 9), date(2026, 2, 9)))
        self.assertEqual((sans_exigence.statut, s.justificatifs_en_retard()), ('APPROUVEE', []))
        self.horloge.return_value = date(2026, 2, 5)                     # le certificat était attendu ce jour au plus tard
        self.assertEqual(s.justificatifs_en_retard(), [])
        self.horloge.return_value = date(2026, 2, 6)
        self.assertEqual(s.justificatifs_en_retard(), [arret])
        self.assertEqual(dict((libelle, n) for libelle, n, _ in s.taches(self.rh))['Justificatifs d\'absence en retard'], 1)
        self.piece(arret)
        self.assertEqual(s.justificatifs_en_retard(), [])

    # -- effets : planning, acquisition, fin de contrat

    def test_l_absence_approuvee_bloque_le_planning_de_presence(self):
        self.reprise(20)
        conge = self.approuver(self.demande())                           # du lundi 9 au dimanche 22 mars
        self.horloge.return_value = date(2026, 4, 1)
        feuille = s.feuille_du_mois(self.koffi, LUNDI)
        s.consolider(feuille)
        self.assertEqual((feuille.jours_absence(), FeuillePointage.objects.get(pk=feuille.pk).jours_absence()), (10, 10))
        jours = {j.date.day: (j.nature, j.heures_theoriques, j.anomalie, j.absence)
                 for j in feuille.jours.filter(date__day__in=(6, 9, 14, 23))}
        self.assertEqual(jours, {6: ('TRAVAIL', 8, 'Aucun pointage : absence à justifier', None),
                                 9: ('ABSENCE', 8, '', conge),           # en congé : aucun pointage n'est attendu
                                 14: ('REPOS', 0, '', None),             # samedi : repos, congé ou pas
                                 23: ('TRAVAIL', 8, 'Aucun pointage : absence à justifier', None)})
        intrus = s.pointer(self.koffi, a(LUNDI, '07:30'), 'ENTREE')
        self.assertEqual((intrus.statut, intrus.anomalie), ('ANOMALIE', 'Absence approuvée ce jour-là'))
        # Une demande encore en attente ne bloque rien : tant qu'elle n'est pas accordée, le salarié vient travailler.
        s.soumettre_demande(self.piece(self.demande(self.mariage, date(2026, 4, 6), date(2026, 4, 9))), self.koffi.utilisateur)
        self.assertEqual(s.pointer(self.koffi, a(date(2026, 4, 6), '07:30'), 'ENTREE').statut, 'RAPPROCHE')
        self.horloge.return_value = date(2026, 5, 4)
        avril = s.feuille_du_mois(self.koffi, date(2026, 4, 6))
        s.consolider(avril)                                              # le mardi 7, ni pointage ni absence accordée
        self.assertEqual((avril.jours.get(date=date(2026, 4, 7)).nature, avril.jours_absence()), ('TRAVAIL', 0))
        # Une fois la feuille du mois validée et transmise à la paie, l'absence ne s'annule plus.
        FeuillePointage.objects.filter(pk=feuille.pk).update(statut='VALIDE')
        with self.assertRaisesMessage(ErreurMetier, 'feuille de pointage'):
            s.annuler_demande(conge, self.rh)

    def test_la_feuille_deja_ouverte_suit_l_approbation_puis_l_annulation(self):
        self.horloge.return_value = date(2026, 4, 1)
        feuille = s.feuille_du_mois(self.koffi, LUNDI)
        s.consolider(feuille)
        lundi = lambda: feuille.jours.get(date=LUNDI)                    # noqa: E731
        self.assertEqual((lundi().nature, lundi().anomalie), ('TRAVAIL', 'Aucun pointage : absence à justifier'))
        constat = self.demande(TypeAbsence.objects.get(code='NON-JUSTIFIEE'), LUNDI, LUNDI)
        s.soumettre_demande(constat, self.rh)                            # le service RH constate l'absence
        self.assertEqual((lundi().nature, lundi().anomalie, lundi().absence), ('ABSENCE', '', constat))
        s.annuler_demande(constat, self.rh)
        self.assertEqual((lundi().nature, lundi().anomalie), ('TRAVAIL', 'Aucun pointage : absence à justifier'))
        # De même quand c'est le responsable qui accorde, après coup, une permission justifiée.
        permission = self.piece(self.demande(self.mariage, date(2026, 3, 10), date(2026, 3, 11)))
        s.soumettre_demande(permission, self.koffi.utilisateur)
        s.approuver_demande(permission, self.chef.utilisateur)
        self.assertEqual([(j.nature, j.anomalie) for j in feuille.jours.filter(date__in=(date(2026, 3, 10), date(2026, 3, 11)))],
                         [('ABSENCE', '')] * 2)

    def test_une_feuille_validee_fige_le_mois_mais_laisse_retirer_une_demande_en_attente(self):
        self.reprise(20)
        en_attente = self.demande()
        s.soumettre_demande(en_attente, self.koffi.utilisateur)
        feuille = s.feuille_du_mois(self.koffi, LUNDI)
        FeuillePointage.objects.filter(pk=feuille.pk).update(statut='VALIDE')             # le mois est parti en paie
        with self.assertRaisesMessage(ErreurMetier, 'feuille de pointage'):
            s.approuver_demande(en_attente, self.chef.utilisateur)       # l'accorder changerait un mois déjà transmis...
        self.assertEqual(DemandeAbsence.objects.get(pk=en_attente.pk).statut, 'SOUMISE')
        s.annuler_demande(en_attente, self.koffi.utilisateur)            # ...mais la retirer ne change rien à la feuille
        self.assertEqual((en_attente.statut, self.disponible()), ('ANNULEE', 20))

    def test_une_absence_non_assimilee_reduit_l_acquisition_du_mois(self):
        """Février 2026 compte 24 jours ouvrables ; le congé de maternité est assimilé à du travail effectif, le congé
        sans solde ne l'est pas."""
        fatou = Tiers.objects.create(type='SALARIE', nom='Fatou Diabaté', sexe='F')
        self.en_poste(fatou, date_debut=date(2024, 1, 2))
        self.horloge.return_value = date(2026, 1, 5)
        self.approuver(self.demande(self.sans_solde, date(2026, 2, 9), date(2026, 2, 14)))       # six jours ouvrables
        self.approuver(self.piece(self.demande(TypeAbsence.objects.get(code='MATERNITE'), date(2026, 2, 1), date(2026, 2, 28),
                                               salarie=fatou)))
        self.horloge.return_value = date(2026, 3, 2)
        s.acquerir_conges(date(2026, 2, 1))
        self.assertEqual([s.solde(x, self.annuel)['acquis'] for x in (self.koffi, fatou)], [D('1.65'), D('2.2')])

    def test_la_fin_de_contrat_laisse_les_conges_acquis_a_indemniser(self):
        """RG-7.2 — le congé acquis et non pris donne lieu à une indemnité compensatrice, versée en paie."""
        self.assertEqual(s.conges_a_indemniser(self.koffi), [])
        self.reprise('8,5')
        message = s.terminer_contrat(Contrat.objects.get(salarie=self.koffi), None, {'date': '2026-03-31', 'motif': 'DEMISSION'})
        self.assertIn('8,5 jour(s)', message)
        self.assertEqual(s.conges_a_indemniser(self.koffi), [(self.annuel, D('8.5'))])
        recuperation = TypeAbsence.objects.get(code='RECUP')             # des jours de récupération restent dus eux aussi
        s.ajuster_solde(self.koffi, None, {'type': recuperation.pk, 'jours': '2', 'date': '2026-03-15', 'motif': 'Dimanche travaillé'})
        self.assertEqual(s.conges_a_indemniser(self.koffi), [(self.annuel, D('8.5')), (recuperation, 2)])


class Etats(Base):
    """§ 7.2.7 — soldes, calendrier de présence, suivi des feuilles : chacun y voit son périmètre (§ 0.3).

    Le chef d'atelier encadre Koffi et Awa ; Yao dépend d'un autre responsable. Nous sommes le lundi 2 février 2026.
    """
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef d\'atelier', utilisateur=utilisateur('chef'))
        cls.koffi.responsable, cls.koffi.utilisateur = cls.chef, utilisateur('koffi')
        cls.koffi.save()
        cls.awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné', responsable=cls.chef)
        autre = Tiers.objects.create(type='SALARIE', nom='Chef de collecte', utilisateur=utilisateur('collecte'))
        cls.yao = Tiers.objects.create(type='SALARIE', nom='Yao Kouamé', responsable=autre)
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.annuel, cls.mariage = (TypeAbsence.objects.get(code=c) for c in ('CONGE-ANNUEL', 'PERM-MARIAGE'))

    def setUp(self):
        self.en_poste(date_debut=date(2024, 1, 2))
        self.en_poste(self.awa, date_debut=date(2026, 3, 2))
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 2, 2))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)
        s.ajuster_solde(self.koffi, None, {'type': self.annuel.pk, 'nature': 'INITIAL', 'jours': '20', 'date': '2026-01-31',
                                           'motif': 'Reprise des soldes'})
        self.conge = DemandeAbsence.objects.create(salarie=self.koffi, type_absence=self.annuel, date_debut=LUNDI,
                                                   date_fin=date(2026, 3, 22))

    def test_chacun_voit_son_perimetre(self):
        noms = lambda user: sorted(s.suivis(user).values_list('nom', flat=True))      # noqa: E731
        self.assertEqual(noms(self.rh), ['Awa Koné', 'Chef d\'atelier', 'Chef de collecte', 'Koffi Yao', 'Yao Kouamé'])
        self.assertEqual(noms(self.chef.utilisateur), ['Awa Koné', 'Chef d\'atelier', 'Koffi Yao'])
        self.assertEqual((noms(self.koffi.utilisateur), noms(utilisateur('visiteur'))), (['Koffi Yao'], []))
        self.assertEqual([s.encadre(u) for u in (self.rh, self.chef.utilisateur, self.koffi.utilisateur)], [True, True, False])
        # Un brouillon reste à son auteur ; déposée, la demande arrive chez le responsable.
        vues = lambda user: list(s.demandes_visibles(user))                              # noqa: E731
        self.assertEqual([vues(u) for u in (self.koffi.utilisateur, self.chef.utilisateur, self.rh)],
                         [[self.conge], [], [self.conge]])
        s.soumettre_demande(self.conge, self.koffi.utilisateur)
        self.assertEqual((vues(self.chef.utilisateur), vues(User.objects.get(username='collecte'))), ([self.conge], []))

    def test_les_soldes_par_employe_et_par_type(self):
        s.soumettre_demande(self.conge, self.koffi.utilisateur)          # douze jours en attente
        types, lignes = s.soldes([self.koffi, self.awa])
        self.assertEqual([t.code for t in types], ['CONGE-ANNUEL', 'RECUP'])
        self.assertEqual([(l['salarie'], l['soldes'][0]) for l in lignes], [
            (self.koffi, {'acquis': 20, 'pris': 0, 'solde': 20, 'en_attente': 12, 'disponible': 8}),
            (self.awa, {'acquis': 0, 'pris': 0, 'solde': 0, 'en_attente': 0, 'disponible': 0})])
        s.approuver_demande(self.conge, self.chef.utilisateur)
        s.approuver_demande(self.conge, self.rh)
        self.assertEqual(s.soldes([self.koffi])[1][0]['soldes'][0],
                         {'acquis': 20, 'pris': 12, 'solde': 8, 'en_attente': 0, 'disponible': 8})

    def test_le_calendrier_de_presence_montre_les_chevauchements(self):
        JourFerie.objects.create(date=date(2026, 3, 4), libelle='Jour chômé')
        s.soumettre_demande(self.conge, self.koffi.utilisateur)
        s.approuver_demande(self.conge, self.chef.utilisateur)
        s.approuver_demande(self.conge, self.rh)                         # Koffi en congé du 9 au 22 mars
        permission = DemandeAbsence.objects.create(salarie=self.awa, type_absence=self.mariage, date_debut=date(2026, 3, 20),
                                                   date_fin=date(2026, 3, 23))
        s.soumettre_demande(permission)                                  # Awa demande les 20, 21 et 23 mars : en attente
        self.en_poste(self.yao, date_debut=date(2024, 1, 2), horaire=Horaire.objects.get(code='EQUIPE-A'))
        samedi, dimanche = (s.calendrier([self.yao], date(2026, 3, 1))['lignes'][0]['cases'][j - 1]['etat'] for j in (14, 15))
        self.assertEqual((samedi, dimanche), ('TRAVAIL', 'REPOS'))       # l'équipe du matin travaille le samedi
        calendrier = s.calendrier([self.koffi, self.awa], date(2026, 3, 15))
        self.assertEqual((len(calendrier['jours']), calendrier['jours'][0], calendrier['jours'][-1]),
                         (31, date(2026, 3, 1), date(2026, 3, 31)))
        koffi, awa = ({c['jour'].day: c['etat'] for c in ligne['cases']} for ligne in calendrier['lignes'])
        self.assertEqual({j: koffi[j] for j in (4, 6, 8, 9, 14, 20, 23)},
                         {4: 'FERIE', 6: 'TRAVAIL', 8: 'REPOS', 9: 'ABSENCE', 14: 'REPOS', 20: 'ABSENCE', 23: 'TRAVAIL'})
        self.assertEqual({j: awa[j] for j in (1, 2, 20, 21, 23, 24)},     # embauchée le 2 mars ; samedi 21 : repos
                         {1: 'HORS', 2: 'TRAVAIL', 20: 'DEMANDE', 21: 'REPOS', 23: 'DEMANDE', 24: 'TRAVAIL'})
        absents = dict(zip((j.day for j in calendrier['jours']), calendrier['absents']))
        self.assertEqual({j: absents[j] for j in (6, 9, 20, 23)}, {6: 0, 9: 1, 20: 2, 23: 1})    # le 20 : deux absents
        self.assertEqual([ligne['absences'] for ligne in calendrier['lignes']], [10, 2])

    def test_la_regularisation_d_un_oubli_recalcule_la_feuille(self):
        s.pointer(self.koffi, a(date(2026, 2, 2), '07:25'), 'ENTREE')    # il a oublié de pointer sa sortie
        self.horloge.return_value = date(2026, 2, 3)
        feuille = s.feuille_du_mois(self.koffi, date(2026, 2, 2))
        s.consolider(feuille)
        self.assertEqual(feuille.jours.get(date=date(2026, 2, 2)).anomalie, 'Oubli de pointage : sortie')
        oubli = {'date': '2026-02-02', 'heure': '16:30', 'sens': 'SORTIE', 'motif': 'Confirmé par le chef d\'équipe'}
        for refuse, utilisateur_, donnees in (('responsable', self.koffi.utilisateur, oubli),       # pas pour soi-même
                                              ('heure', self.chef.utilisateur, {**oubli, 'heure': 'le soir'}),
                                              ('mois', self.chef.utilisateur, {**oubli, 'date': '2026-01-30'}),
                                              ('motif', self.chef.utilisateur, {**oubli, 'motif': ''})):
            with self.assertRaisesMessage(ErreurMetier, refuse):
                s.regulariser(feuille, utilisateur_, donnees)
        nadia = Tiers.objects.create(type='SALARIE', nom='Nadia', utilisateur=self.rh)
        self.en_poste(nadia, date_debut=date(2024, 1, 2))
        sienne = s.feuille_du_mois(nadia, date(2026, 2, 2))
        for propre_feuille in (s.regulariser, s.controler_feuille):      # même au service RH : jamais pour soi-même
            with self.assertRaisesMessage(ErreurMetier, 'responsable'):
                propre_feuille(sienne, self.rh, oubli)
        s.regulariser(feuille, self.chef.utilisateur, oubli)
        jour = feuille.jours.get(date=date(2026, 2, 2))
        self.assertEqual((jour.anomalie, jour.heures_travaillees, Pointage.objects.get(sens='SORTIE').saisi_par),
                         ('', 8, self.chef.utilisateur))

    def test_les_taches_d_accueil_suivent_le_role_de_chacun(self):
        s.soumettre_demande(self.conge, self.koffi.utilisateur)
        s.pointer(self.koffi, a(date(2026, 2, 1), '08:00'), 'ENTREE')    # un dimanche : en anomalie
        borne = TerminalPointage.objects.create(code='ATELIER-1', libelle='Pointeuse')
        s.recevoir_pointages(borne, [{'id': 'E1', 'identifiant': 'B-9999', 'horodatage': '2026-02-02T07:26:00+00:00'}])
        taches = lambda user: {libelle: n for libelle, n, _ in s.taches(user) if n}      # noqa: E731
        self.assertEqual(taches(self.chef.utilisateur), {'Demandes de congé ou d\'absence à approuver': 1,
                                                         'Pointages en anomalie à arbitrer': 1})
        self.assertEqual(taches(self.rh), {'Pointages en anomalie à arbitrer': 1, 'Pointages à rapprocher d\'un employé': 1})
        self.assertEqual(taches(self.koffi.utilisateur), {})
        s.approuver_demande(self.conge, self.chef.utilisateur)
        self.assertEqual((taches(self.chef.utilisateur).get('Demandes de congé ou d\'absence à approuver'),
                          taches(self.rh).get('Demandes de congé ou d\'absence à valider')), (None, 1))

    def test_le_service_rh_est_prevenu_des_cdd_qui_arrivent_a_terme(self):
        """Nous sommes le 2 février : un CDD qui finit dans trente jours, ou déjà échu sans avoir été terminé, est signalé."""
        saisonniers = [Tiers.objects.create(type='SALARIE', nom=f'Saisonnier {i}') for i in range(3)]
        for salarie, terme in zip(saisonniers, (date(2026, 2, 20), date(2026, 1, 15), date(2026, 4, 30))):
            self.en_poste(salarie, type='CDD', date_debut=date(2025, 9, 1), date_fin=terme)
        parti = Tiers.objects.create(type='SALARIE', nom='Saisonnier parti')
        s.terminer_contrat(self.en_poste(parti, type='CDD', date_debut=date(2025, 9, 1), date_fin=date(2026, 2, 28)), None,
                           {'date': '2026-01-31', 'motif': 'FIN_CDD'})
        cdd = 'Contrats à durée déterminée arrivant à terme'
        self.assertEqual([dict((libelle, n) for libelle, n, _ in s.taches(u)).get(cdd) for u in (self.rh, self.chef.utilisateur)],
                         [2, None])                                      # celui d'avril est encore loin

    def test_le_suivi_des_temps_totalise_les_feuilles_du_mois_par_site(self):
        """Février 2026 : vingt jours ouvrés de huit heures. Koffi est affecté à l'usine, son chef n'a pas de site."""
        usine = Usine.objects.get(code='U01')
        Contrat.objects.filter(salarie=self.koffi).update(usine=usine)
        self.en_poste(self.chef, date_debut=date(2024, 1, 2))
        s.pointer(self.koffi, a(date(2026, 2, 2), '08:10'), 'ENTREE')    # quarante minutes de retard
        s.pointer(self.koffi, a(date(2026, 2, 2), '19:00'), 'SORTIE')    # deux heures et demie de plus
        self.horloge.return_value = date(2026, 2, 4)                     # le mardi 3 est passé sans pointage
        self.assertEqual(s.preparer_feuilles(date(2026, 2, 1)), 2)       # Awa n'arrive qu'en mars
        suivi = s.suivi_des_temps(s.suivis(self.rh), date(2026, 2, 15))
        self.assertEqual([(l['feuille'].salarie, l['contrat'].usine) for l in suivi['lignes']],
                         [(self.chef, None), (self.koffi, usine)])
        koffi = suivi['lignes'][1]
        self.assertEqual((koffi['contrat'].poste, koffi['theoriques'], koffi['travaillees'], koffi['sup'], koffi['retard'],
                          koffi['anomalies'], koffi['absences']), (self.operateur, 160, D('9.83'), D('2.5'), 40, 1, 0))
        self.assertEqual(suivi['totaux'], {'theoriques': 320, 'travaillees': D('9.83'), 'sup': D('2.5'), 'anomalies': 3})
        self.assertEqual([l['feuille'].salarie for l in s.suivi_des_temps(s.suivis(self.rh), date(2026, 2, 1), usine)['lignes']],
                         [self.koffi])
        # Le chef d'atelier ne voit que son équipe et lui-même ; Koffi, sa seule feuille.
        self.assertEqual([len(s.suivi_des_temps(s.suivis(u), date(2026, 2, 1))['lignes'])
                          for u in (self.chef.utilisateur, self.koffi.utilisateur)], [2, 1])

    def test_le_registre_des_absences_donne_motif_duree_et_justificatif(self):
        maladie = TypeAbsence.objects.get(code='MALADIE')
        arret = DemandeAbsence.objects.create(salarie=self.koffi, type_absence=maladie, date_debut=date(2026, 2, 26),
                                              date_fin=date(2026, 3, 3), motif='Paludisme')
        PieceJointe.objects.create(objet_type=arret._meta.label, objet_id=arret.pk, fichier='pieces/certificat.pdf',
                                   libelle='Certificat')
        s.soumettre_demande(arret, self.rh)                              # saisi par le service RH : enregistré d'office
        s.soumettre_demande(self.conge, self.koffi.utilisateur)          # en attente : pas encore au registre
        registre = s.registre_absences(date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual([(l['demande'], l['jours'], l['justificatif'], l['maintien']) for l in registre],
                         [(arret, 3, True, {100: 3})])                   # trois des six jours tombent en mars
        self.assertEqual([l['jours'] for l in s.registre_absences(date(2026, 2, 1), date(2026, 2, 28))], [3])
        self.assertEqual(s.registre_absences(date(2026, 3, 1), date(2026, 3, 31), 'CONGE'), [])
        self.assertEqual(len(s.registre_absences(date(2026, 3, 1), date(2026, 3, 31), 'ABSENCE')), 1)

    def test_l_equipe_du_mois_se_filtre_par_site_et_par_service(self):
        usine = Usine.objects.get(code='U01')
        Contrat.objects.filter(salarie=self.koffi).update(usine=usine)
        bureau = Poste.objects.create(code='SEC', intitule='Secrétaire', categorie=self.employes, service='Administration')
        self.en_poste(self.yao, date_debut=date(2024, 1, 2), poste=bureau)
        equipe = lambda **filtres: list(s.equipe_du_mois(self.rh, date(2026, 2, 1), **filtres))      # noqa: E731
        self.assertEqual(equipe(), [self.koffi, self.yao])               # Awa n'arrive qu'en mars ; les chefs sont sans contrat
        self.assertEqual((equipe(site=usine), equipe(service='Administration'), equipe(service='Atelier — zone sèche')),
                         ([self.koffi], [self.yao], [self.koffi]))
        self.assertEqual(list(s.equipe_du_mois(self.chef.utilisateur, date(2026, 3, 1))), [self.awa, self.koffi])
        Poste.objects.create(code='DIV', intitule='Agent polyvalent', categorie=self.employes)
        self.assertEqual(s.services_du_personnel(), ['Administration', 'Atelier — zone sèche'])

    def test_l_acquisition_attend_la_fin_du_mois(self):
        with self.assertRaisesMessage(ErreurMetier, 'terminé'):
            s.acquerir_conges(date(2026, 2, 1))                          # nous sommes le 2 février
        self.assertEqual(s.acquerir_conges(date(2026, 1, 1)), 0)         # janvier est dans le solde repris de Koffi


class Ecrans(TestCase):
    """Les écrans du module sur le jeu de démonstration : chaque profil y voit et y fait ce qui lui revient.

    Le jeu compte neuf salariés. Koffi Brou (compte « production ») dirige l'atelier : Adjoua et Lassina, opérateurs sans
    compte, pointent à la borne. Le mois dernier, Adjoua a pris quatorze jours de congé (feuille validée), Fatou trois
    jours de maladie ; la feuille de Lassina garde un oubli de sortie et un badge en double. Trois demandes sont en cours :
    celle de Serge attend le service RH, celle d'Ibrahim attend Awa, un congé d'Awa a été refusé.
    """
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.ce_mois = timezone.localdate().replace(day=1)
        cls.mois_dernier = (cls.ce_mois - timezone.timedelta(days=1)).replace(day=1)

    def connecter(self, nom):
        self.client.force_login(User.objects.get(username=nom))

    def salarie(self, nom):
        return Tiers.objects.get(type='SALARIE', nom=nom)

    def codes(self, *adresses):
        return [self.client.get(a).status_code for a in adresses]

    def test_la_fiche_employe_reunit_contrat_soldes_et_compte(self):
        adjoua, annuel = self.salarie('Adjoua Kouadio'), TypeAbsence.objects.get(code='CONGE-ANNUEL')
        self.connecter('rh')
        page = self.client.get(f'/e/collaborateurs/{adjoua.pk}/')
        for texte in ('Opérateur de séchoir', 'Équipe du matin', 'Soldes de congés', 'Contrats et avenants', 'Congés et absences',
                      'Compte du collaborateur', 'Code PIN de pointage', 'Ajuster un solde de congé'):
            self.assertContains(page, texte)
        conge = adjoua.demandes_absence.get()
        type_absence, solde = page.context['soldes'][0]
        self.assertEqual((type_absence, solde['acquis'], solde['pris'], solde['solde']),
                         (annuel, D('26.2'), conge.jours, D('26.2') - conge.jours))       # 24 repris, 2,2 acquis le mois dernier
        self.assertEqual((page.context['contrat'].poste.code, 12 <= page.context['anciennete'] < 36), ('OPE-SECHOIR', True))
        # Le service RH redéfinit le code de la borne et ajuste un solde, avec son motif.
        self.client.post(f'/e/collaborateurs/{adjoua.pk}/action/pin/', {'pin': '9753'})
        adjoua.refresh_from_db()
        self.assertEqual([s.pin_valide(adjoua, p) for p in ('9753', '1234')], [True, False])
        self.client.post(f'/e/collaborateurs/{adjoua.pk}/action/solde/', {
            'type': annuel.pk, 'nature': 'AJUSTEMENT', 'jours': '-2', 'date': f'{timezone.localdate():%Y-%m-%d}',
            'motif': 'Deux jours pris sans demande'})
        self.assertEqual(s.solde(adjoua, annuel)['solde'], D('24.2') - conge.jours)
        self.assertContains(self.client.get('/e/collaborateurs/?q=B-0101'), 'Adjoua Kouadio')       # recherche par badge

    def test_le_service_rh_tient_les_contrats(self):
        self.connecter('rh')
        nouvelle = Tiers.objects.create(type='SALARIE', nom='Mariam Sylla')
        formulaire = self.client.get(f'/e/contrats-travail/nouveau/?salarie={nouvelle.pk}').context['form']
        self.assertEqual(formulaire.initial['salarie'], str(nouvelle.pk))
        poste, debut = Poste.objects.get(code='OPE-SECHOIR'), self.ce_mois
        saisie = {'salarie': nouvelle.pk, 'type': 'CDI', 'date_debut': f'{debut:%Y-%m-%d}', 'poste': poste.pk,
                  'horaire': Horaire.objects.get(code='EQUIPE-B').pk, 'mode_remuneration': 'HORAIRE', 'salaire_base': '1100',
                  'fin_essai': f'{debut.replace(day=20):%Y-%m-%d}'}
        self.client.post('/e/contrats-travail/nouveau/', saisie)
        contrat = Contrat.objects.get(salarie=nouvelle)
        self.assertContains(self.client.get(f'/e/contrats-travail/{contrat.pk}/'), 'Mettre en vigueur')
        self.client.post(f'/e/contrats-travail/{contrat.pk}/action/activer/')
        nouvelle.refresh_from_db()
        self.assertEqual((Contrat.objects.get(pk=contrat.pk).statut, nouvelle.date_embauche), ('ACTIF', debut))
        # En vigueur, le contrat ne se modifie plus : un changement passe par un avenant, qui garde le salarié.
        self.assertRedirects(self.client.get(f'/e/contrats-travail/{contrat.pk}/modifier/'), f'/e/contrats-travail/{contrat.pk}/')
        effet = debut.replace(day=15)
        self.client.post(f'/e/contrats-travail/{contrat.pk}/action/avenant/', {'date': f'{effet:%Y-%m-%d}'})
        avenant = contrat.avenants.get()
        formulaire = self.client.get(f'/e/contrats-travail/{avenant.pk}/modifier/').context['form']
        self.assertNotIn('salarie', formulaire.fields)
        self.client.post(f'/e/contrats-travail/{avenant.pk}/modifier/', {
            **{c: v for c, v in saisie.items() if c not in ('salarie', 'fin_essai')}, 'date_debut': f'{effet:%Y-%m-%d}',
            'salaire_base': '1250'})
        self.client.post(f'/e/contrats-travail/{avenant.pk}/action/activer/')
        self.assertEqual([(c.statut, c.salaire_base, c.date_fin) for c in Contrat.objects.filter(salarie=nouvelle).order_by('id')],
                         [('TERMINE', 1100, effet - timezone.timedelta(days=1)), ('ACTIF', 1250, None)])
        self.client.post(f'/e/contrats-travail/{avenant.pk}/action/terminer/',
                         {'date': f'{debut.replace(day=28):%Y-%m-%d}', 'motif': 'DEMISSION'})
        self.assertEqual(Contrat.objects.get(pk=avenant.pk).motif_fin, 'DEMISSION')
        # Les contrats — et les salaires — ne sont visibles que du service RH et de l'administration.
        for login in ('dg', 'production', 'compta'):
            self.connecter(login)
            self.assertEqual(self.codes('/e/contrats-travail/', f'/e/contrats-travail/{contrat.pk}/'), [403, 403])

    def test_le_chef_d_atelier_arbitre_et_regularise_la_feuille_de_son_equipe(self):
        """RG-7.1 — la feuille de Lassina ne se contrôle qu'une fois le badge en double rejeté et l'oubli régularisé."""
        lassina, mois = self.salarie('Lassina Ouattara'), self.mois_dernier
        feuille = FeuillePointage.objects.get(salarie=lassina, mois=mois)
        self.connecter('production')
        suivi = self.client.get(f'/rh/temps/?mois={mois:%Y-%m}')
        self.assertEqual([(l['feuille'].salarie.nom, l['anomalies'], l['feuille'].statut) for l in suivi.context['lignes']],
                         [('Adjoua Kouadio', 0, 'VALIDE'), ('Koffi Brou', 0, 'CONTROLE'), ('Lassina Ouattara', 2, 'BRUT')])
        doublon = Pointage.objects.get(statut='ANOMALIE')
        self.assertEqual(list(suivi.context['a_arbitrer']), [doublon])   # le badge inconnu ne regarde que le service RH
        page = self.client.get(f'/e/feuilles-pointage/{feuille.pk}/')
        for texte in ('Oubli de pointage : sortie', 'Pointage en anomalie à arbitrer', 'Régulariser un pointage', 'Contrôler',
                      'Absence non justifiée'):
            self.assertContains(page, texte)
        self.assertNotContains(page, 'Valider et transmettre à la paie')                  # réservé au service RH
        # La feuille rappelle l'affectation du salarié et mène aux pointages du mois, avec leur mode de saisie.
        fin = self.ce_mois - timezone.timedelta(days=1)
        du_mois = f'/e/pointages/?q={lassina.code}&du={mois:%Y-%m-%d}&au={fin:%Y-%m-%d}'
        self.assertContains(page, 'Opérateur de séchoir — Usine 1')
        self.assertContains(page, du_mois.replace('&', '&amp;'))
        debut, limite = s.bornes_du_mois(mois)
        self.assertEqual(self.client.get(du_mois).context['page_obj'].paginator.count,
                         lassina.pointages.filter(horodatage__gte=debut, horodatage__lt=limite).count())
        self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/controler/')
        self.assertEqual(FeuillePointage.objects.get(pk=feuille.pk).statut, 'BRUT')       # deux anomalies restent
        self.client.post(f'/e/pointages/{doublon.pk}/action/rejeter/', {'motif': 'Badgé deux fois'})
        oubli = feuille.jours.get(anomalie='Oubli de pointage : sortie')
        self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/regulariser/', {
            'date': f'{oubli.date:%Y-%m-%d}', 'heure': '14:00', 'sens': 'SORTIE', 'motif': 'Sortie confirmée par l\'équipe'})
        self.assertEqual((Pointage.objects.get(pk=doublon.pk).statut, feuille.anomalies()), ('REJETE', 0))
        self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/controler/')
        self.assertEqual(self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/valider/').status_code, 403)
        feuille.refresh_from_db()
        self.assertEqual((feuille.statut, feuille.controle_par.username), ('CONTROLE', 'production'))
        # Le service RH lui-même ne contrôle pas sa propre feuille.
        nadia = FeuillePointage.objects.create(salarie=self.salarie('Nadia Coulibaly'), mois=self.ce_mois)
        self.client.force_login(User.objects.get(username='rh'))
        self.assertEqual(self.client.post(f'/e/feuilles-pointage/{nadia.pk}/action/controler/').status_code, 403)
        self.connecter('production')
        # Il ne régularise ni ne contrôle sa propre feuille.
        sienne = FeuillePointage.objects.get(salarie__nom='Koffi Brou', mois=self.ce_mois)
        self.assertEqual([self.client.post(f'/e/feuilles-pointage/{sienne.pk}/action/{action}/').status_code
                          for action in ('regulariser', 'controler')], [403, 403])
        self.connecter('rh')
        self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/valider/')
        self.assertEqual(FeuillePointage.objects.get(pk=feuille.pk).statut, 'VALIDE')
        inconnu = Pointage.objects.get(statut='RECU')
        self.client.post(f'/e/pointages/{inconnu.pk}/action/rapprocher/', {'salarie': self.salarie('Adjoua Kouadio').pk})
        self.assertEqual(Pointage.objects.get(pk=inconnu.pk).salarie.nom, 'Adjoua Kouadio')

    def test_le_controle_recalcule_la_feuille_avant_de_compter_ses_anomalies(self):
        """Rejeter un badge en double ne recalcule pas la feuille : le contrôle s'en charge, puis compte les anomalies."""
        koffi = self.salarie('Koffi Brou')
        feuille = FeuillePointage.objects.get(salarie=koffi, mois=self.mois_dernier)
        s.rouvrir_feuille(feuille)
        entree = koffi.pointages.filter(sens='ENTREE', horodatage__gte=s.bornes_du_mois(self.mois_dernier)[0]).order_by('horodatage')[0]
        doublon = s.pointer(koffi, entree.horodatage + timezone.timedelta(minutes=2), 'ENTREE')
        s.consolider(feuille)
        self.assertEqual((doublon.statut, feuille.anomalies()), ('ANOMALIE', 1))
        self.connecter('dg')                                             # son responsable
        liste = self.client.get('/e/feuilles-pointage/?statut=BRUT').context['page_obj']
        self.assertEqual([f.anomalies() for f in liste if f.pk == feuille.pk], [1])
        self.client.post(f'/e/pointages/{doublon.pk}/action/rejeter/', {'motif': 'Saisi deux fois'})
        self.client.post(f'/e/feuilles-pointage/{feuille.pk}/action/controler/')
        feuille.refresh_from_db()
        self.assertEqual((feuille.statut, feuille.anomalies()), ('CONTROLE', 0))

    def test_le_service_rh_ouvre_et_recalcule_les_feuilles_du_mois(self):
        FeuillePointage.objects.filter(mois=self.ce_mois).delete()
        self.connecter('production')
        self.assertEqual(self.client.post('/rh/temps/', {'mois': f'{self.ce_mois:%Y-%m}', 'operation': 'preparer'}).status_code, 403)
        self.connecter('rh')
        self.client.post('/rh/temps/', {'mois': f'{self.ce_mois:%Y-%m}', 'operation': 'preparer'})
        self.assertEqual(FeuillePointage.objects.filter(mois=self.ce_mois).count(), 3)
        reponse = self.client.post('/rh/temps/', {'mois': f'{self.mois_dernier:%Y-%m}', 'operation': 'recalculer'}, follow=True)
        self.assertContains(reponse, '2 feuille(s) recalculée(s)')       # celle d'Adjoua est validée : elle ne bouge plus
        usine, autre = Usine.objects.get(code='U01'), Usine.objects.get_or_create(code='U99', defaults={'libelle': 'Autre site'})[0]
        self.assertEqual([len(self.client.get(f'/rh/temps/?mois={self.mois_dernier:%Y-%m}&site={u.pk}').context['lignes'])
                          for u in (usine, autre)], [3, 0])

    def test_le_collaborateur_pointe_et_suit_ses_demandes_depuis_son_espace(self):
        koffi = self.salarie('Koffi Brou')
        self.connecter('production')
        page = self.client.get('/rh/mon-espace/')
        self.assertEqual((page.context['moi'], page.context['contrat'].poste.code, [d.statut for d in page.context['demandes']]),
                         (koffi, 'CHEF-ATELIER', ['BROUILLON']))
        for texte in ('Koffi Brou', 'Pointer mon', 'Mes soldes de congés', '22,2 j', 'Journée — 7 h 30 à 16 h 30'):
            self.assertContains(page, texte)
        avant = koffi.pointages.count()
        self.client.post('/rh/mon-espace/')
        dernier = koffi.pointages.order_by('-id').first()
        self.assertEqual((koffi.pointages.count(), dernier.mode, dernier.saisi_par.username), (avant + 1, 'MANUEL', 'production'))
        self.assertLess(abs((timezone.now() - dernier.horodatage).total_seconds()), 60)   # à l'heure du serveur, pas à la sienne
        self.connecter('logistique')
        page = self.client.get('/rh/mon-espace/')
        self.assertEqual([(d.type_absence.code, d.statut) for d in page.context['demandes']], [('CONGE-ANNUEL', 'VALIDATION_RH')])
        self.connecter('labo')                                           # un compte sans fiche de salarié
        self.assertContains(self.client.get('/rh/mon-espace/'), 'Aucune fiche de salarié')

    def test_une_demande_suit_son_circuit_a_l_ecran(self):
        awa, deces = self.salarie('Awa Koné'), TypeAbsence.objects.get(code='PERM-DECES')
        self.connecter('collecte')
        formulaire = self.client.get('/e/demandes-absence/nouveau/').context['form']
        self.assertEqual((list(formulaire.fields['salarie'].queryset), formulaire.initial['salarie']), ([awa], awa.pk))
        self.assertFalse(formulaire.fields['type_absence'].queryset.filter(code='NON-JUSTIFIEE').exists())
        debut = timezone.localdate() + timezone.timedelta(days=60)
        self.client.post('/e/demandes-absence/nouveau/', {'salarie': awa.pk, 'type_absence': deces.pk, 'motif': 'Décès de mon père',
                                                          'date_debut': f'{debut:%Y-%m-%d}',
                                                          'date_fin': f'{debut + timezone.timedelta(days=11):%Y-%m-%d}'})
        d = DemandeAbsence.objects.get(salarie=awa, type_absence=deces)
        reponse = self.client.post(f'/e/demandes-absence/{d.pk}/action/soumettre/', follow=True)
        self.assertContains(reponse, '5 jours au plus')                  # douze jours demandés : le barème en accorde cinq
        self.client.post(f'/e/demandes-absence/{d.pk}/modifier/', {
            'salarie': awa.pk, 'type_absence': deces.pk, 'motif': 'Décès de mon père', 'date_debut': f'{debut:%Y-%m-%d}',
            'date_fin': f'{debut + timezone.timedelta(days=2):%Y-%m-%d}'})
        self.client.post(f'/e/demandes-absence/{d.pk}/action/soumettre/')
        page = self.client.get(f'/e/demandes-absence/{d.pk}/')
        self.assertEqual((DemandeAbsence.objects.get(pk=d.pk).statut, page.context['attendus']), ('SOUMISE', 'Direction générale'))
        self.assertRedirects(self.client.get(f'/e/demandes-absence/{d.pk}/modifier/'), f'/e/demandes-absence/{d.pk}/')      # figée
        self.assertNotContains(page, 'Approuver')
        self.assertEqual(self.client.post(f'/e/demandes-absence/{d.pk}/action/approuver/').status_code, 403)
        # Elle décide en revanche pour son chauffeur, dont le service RH a saisi la permission.
        permission = DemandeAbsence.objects.get(salarie__nom='Ibrahim Sanogo')
        self.assertContains(self.client.get(f'/e/demandes-absence/{permission.pk}/'), 'Approuver')
        self.client.post(f'/e/demandes-absence/{permission.pk}/action/approuver/')
        permission.refresh_from_db()
        self.assertEqual((permission.statut, permission.approbateur.username, permission.maintien()), ('APPROUVEE', 'collecte', {100: 2}))
        self.connecter('dg')
        self.client.post(f'/e/demandes-absence/{d.pk}/action/approuver/')
        self.assertEqual(DemandeAbsence.objects.get(pk=d.pk).statut, 'APPROUVEE')
        # Le congé de Serge, accordé par la direction, attend le service RH : sa validation débite le solde.
        conge = DemandeAbsence.objects.get(salarie__nom='Serge Aka')
        self.assertEqual(self.client.post(f'/e/demandes-absence/{conge.pk}/action/approuver/').status_code, 403)
        self.connecter('rh')
        page = self.client.get(f'/e/demandes-absence/{conge.pk}/')
        self.assertEqual((page.context['attendus'], page.context['solde']['en_attente']), ('le service RH', conge.jours))
        self.client.post(f'/e/demandes-absence/{conge.pk}/action/approuver/')
        conge.refresh_from_db()
        self.assertEqual((conge.statut, conge.valideur_rh.username, conge.mouvements.get().jours), ('APPROUVEE', 'rh', -conge.jours))

    def test_les_demandes_sont_confidentielles(self):
        serge, fatou = (DemandeAbsence.objects.get(salarie__nom=n) for n in ('Serge Aka', 'Fatou Diabaté'))
        brouillon = DemandeAbsence.objects.get(statut='BROUILLON')       # celui de Koffi Brou
        self.connecter('compta')                                         # Fatou : ses demandes, pas celles des collègues
        self.assertEqual(self.codes(f'/e/demandes-absence/{fatou.pk}/', f'/e/demandes-absence/{serge.pk}/'), [200, 404])
        self.assertNotContains(self.client.get(f'/e/demandes-absence/{fatou.pk}/'), 'Annuler')      # approuvée : au service RH
        self.assertEqual(self.client.post(f'/e/demandes-absence/{fatou.pk}/action/annuler/').status_code, 403)
        self.assertEqual([d.salarie.nom for d in self.client.get('/e/demandes-absence/').context['page_obj']], ['Fatou Diabaté'])
        self.assertEqual([self.client.get(a).context['page_obj'].paginator.count for a in ('/e/feuilles-pointage/', '/e/pointages/')],
                         [0, 0])                                         # elle n'est pas soumise au pointage
        self.assertEqual(self.codes(f'/e/feuilles-pointage/{FeuillePointage.objects.first().pk}/',
                                    f'/e/pointages/{Pointage.objects.first().pk}/'), [404, 404])
        self.connecter('dg')                                             # la direction : sa ligne, sans les brouillons
        self.assertEqual(self.codes(f'/e/demandes-absence/{serge.pk}/', f'/e/demandes-absence/{brouillon.pk}/'), [200, 404])
        self.connecter('labo')                                           # ni fiche, ni équipe
        self.assertEqual(self.codes('/e/demandes-absence/', '/e/feuilles-pointage/', '/e/pointages/'), [403, 403, 403])
        self.connecter('rh')
        self.assertEqual(self.client.get('/e/demandes-absence/').context['page_obj'].paginator.count, 7)

    def test_les_etats_sont_reserves_a_l_encadrement(self):
        etats = ('/rh/temps/', '/rh/soldes/', '/rh/calendrier/', '/rh/registre-absences/')
        for login, attendu in (('labo', [403] * 4), ('logistique', [403] * 4), ('production', [200, 200, 200, 403]),
                               ('rh', [200] * 4)):
            self.connecter(login)
            self.assertEqual(self.codes(*etats), attendu, login)
        dernier = f'{self.mois_dernier:%Y-%m}'
        self.assertEqual(len(self.client.get('/rh/soldes/').context['lignes']), 10)       # dont la recrue du mois
        calendrier = self.client.get(f'/rh/calendrier/?mois={dernier}&service=Atelier').context
        self.assertEqual([(l['salarie'].nom, l['absences'] > 0) for l in calendrier['lignes']],
                         [('Adjoua Kouadio', True), ('Koffi Brou', False), ('Lassina Ouattara', True)])
        self.assertEqual(len(self.client.get(f'/rh/calendrier/?mois={dernier}').context['lignes']), 9)   # la recrue n'y était pas
        fin = self.ce_mois - timezone.timedelta(days=1)
        registre = self.client.get(f'/rh/registre-absences/?du={self.mois_dernier:%Y-%m-%d}&au={fin:%Y-%m-%d}')
        self.assertEqual({(l['demande'].salarie.nom, l['demande'].type_absence.code, l['justificatif']) for l in registre.context['lignes']},
                         {('Adjoua Kouadio', 'CONGE-ANNUEL', True), ('Lassina Ouattara', 'NON-JUSTIFIEE', False),
                          ('Fatou Diabaté', 'MALADIE', True)})
        self.assertEqual(len(self.client.get(f'/rh/registre-absences/?du={self.mois_dernier:%Y-%m-%d}&au={fin:%Y-%m-%d}&famille=ABSENCE')
                             .context['lignes']), 2)
        # L'acquisition du mois : créditée une seule fois, et seulement une fois le mois écoulé.
        self.assertContains(self.client.post('/rh/soldes/', {'mois': dernier}, follow=True), 'déjà crédité')
        self.assertContains(self.client.post('/rh/soldes/', {'mois': f'{self.ce_mois:%Y-%m}'}, follow=True), 'pas terminé')
        self.connecter('production')
        self.assertEqual(self.client.post('/rh/soldes/', {'mois': dernier}).status_code, 403)
        self.assertEqual([l['salarie'].nom for l in self.client.get('/rh/soldes/').context['lignes']],
                         ['Adjoua Kouadio', 'Koffi Brou', 'Lassina Ouattara'])

    def test_la_borne_ne_sert_qu_a_pointer(self):
        adjoua = self.salarie('Adjoua Kouadio')
        self.connecter('borne')
        for adresse in ('/', '/e/collaborateurs/', '/e/tickets/', '/rh/mon-espace/', '/admin/'):
            self.assertRedirects(self.client.get(adresse), '/rh/pointeuse/', msg_prefix=adresse)
        self.assertContains(self.client.get('/rh/pointeuse/'), 'Code PIN')
        avant = adjoua.pointages.count()
        reponse = self.client.post('/rh/pointeuse/', {'identifiant': adjoua.code, 'pin': '0000'}, follow=True)
        self.assertContains(reponse, 'Matricule ou code PIN incorrect')
        reponse = self.client.post('/rh/pointeuse/', {'identifiant': ' b-0101 ', 'pin': '1234'}, follow=True)     # badge, sans la casse
        self.assertContains(reponse, 'Adjoua Kouadio')
        self.assertEqual((adjoua.pointages.count(), adjoua.pointages.order_by('-id').first().mode), (avant + 1, 'PIN'))
        self.connecter('compta')
        self.assertEqual(self.codes('/rh/pointeuse/'), [403])
        self.connecter('rh')
        self.assertEqual(self.codes('/rh/pointeuse/'), [200])

    def test_le_parametrage_et_la_pointeuse_reviennent_au_service_rh(self):
        ecrans = ('postes', 'categories-professionnelles', 'horaires', 'jours-feries', 'types-absence', 'bareme-maladie',
                  'terminaux-pointage')
        self.connecter('dg')
        self.assertEqual(self.codes(*(f'/e/{e}/' for e in ecrans)), [403] * 7)
        self.connecter('rh')
        self.assertEqual(self.codes(*(f'/e/{e}/' for e in ecrans)), [200] * 7)
        self.assertEqual(self.codes(f'/e/horaires/{Horaire.objects.get(code="EQUIPE-C").pk}/',
                                    f'/e/types-absence/{TypeAbsence.objects.get(code="CONGE-ANNUEL").pk}/'), [200, 200])
        # Le jeton de la pointeuse n'est montré qu'à sa génération ; il ouvre alors l'interface de réception.
        pointeuse = TerminalPointage.objects.get()
        self.assertContains(self.client.get(f'/e/terminaux-pointage/{pointeuse.pk}/'), '/api/pointages/')
        reponse = self.client.post(f'/e/terminaux-pointage/{pointeuse.pk}/action/jeton/', follow=True)
        jeton = str(list(reponse.context['messages'])[0]).rsplit(' ', 1)[-1]
        self.assertNotContains(self.client.get(f'/e/terminaux-pointage/{pointeuse.pk}/'), jeton)
        import json
        evenement = {'id': 'EVT-1', 'identifiant': 'B-0102', 'horodatage': timezone.now().isoformat()}
        envoi = self.client.post('/api/pointages/', json.dumps(evenement), content_type='application/json',
                                 HTTP_AUTHORIZATION=f'Bearer {jeton}')
        self.assertEqual((envoi.status_code, envoi.json()['recus'], Pointage.objects.get(reference='EVT-1').salarie.nom),
                         (200, 1, 'Lassina Ouattara'))
        self.assertContains(self.client.get(f'/e/terminaux-pointage/{pointeuse.pk}/'), 'Journal des synchronisations')

    def test_les_taches_et_le_menu_suivent_le_profil(self):
        def menu(login):
            self.connecter(login)
            page = self.client.get('/')
            rubriques = dict(page.context['menu']).get('Ressources humaines', [])
            return [titre for titre, _ in rubriques], {libelle: adresse for libelle, n, adresse in page.context['taches']}
        rubriques, taches = menu('rh')
        self.assertEqual(rubriques, ['Employés', 'Contrats de travail', 'Feuilles de pointage', 'Pointages', 'Congés et absences',
                                     'Mon espace', 'Suivi des temps', 'Soldes de congés', 'Calendrier de présence',
                                     'Registre des absences', 'Borne de pointage'])
        attendues = {'Pointages en anomalie à arbitrer', 'Feuilles de pointage à contrôler', 'Demandes de congé ou d\'absence à valider',
                     'Pointages à rapprocher d\'un employé', 'Feuilles de pointage à valider'}
        self.assertEqual(attendues - set(taches), set())
        self.assertEqual(self.codes(*(taches[t] for t in attendues)), [200] * 5)
        rubriques, taches = menu('logistique')                           # un salarié sans équipe : ses propres données
        self.assertEqual(rubriques, ['Feuilles de pointage', 'Pointages', 'Congés et absences', 'Mon espace'])
        self.assertEqual({t for t in taches if 'ointage' in t or 'congé' in t}, set())
        self.assertEqual(menu('labo')[0], [])                            # ni fiche, ni équipe
        rubriques, taches = menu('collecte')
        self.assertIn('Demandes de congé ou d\'absence à approuver', taches)
        self.assertIn('Calendrier de présence', rubriques)
        self.assertNotIn('Registre des absences', rubriques)             # réservé au service RH, même pour qui encadre
