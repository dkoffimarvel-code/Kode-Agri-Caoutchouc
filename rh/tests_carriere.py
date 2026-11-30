"""Tests de la formation et du suivi de carrière (§ 7.6) : plan de formation, sessions et présences, mise à jour des
compétences (RG-7.8), entretiens de carrière et leur périodicité (RG-7.9), FDFP."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from core.models import CentreCout, CentreGestion, ErreurMetier, Tiers, Usine
from rh import carriere as c
from rh import paie
from rh import services as s
from rh.models import (ActionFormation, CategoriePro, Competence, CompetenceSalarie, Contrat, EntretienCarriere,
                       EvaluationCompetence, NiveauCompetence, Participant, PeriodePaie, Poste, SeanceFormation, SessionFormation)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    """L'atelier : Koffi le dirige, Adjoua et Lassina conduisent les séchoirs. Nous sommes le lundi 2 mars 2026."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.dg = utilisateur('dg', 'Direction')
        cls.koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Brou', utilisateur=utilisateur('koffi'))
        cls.adjoua = Tiers.objects.create(type='SALARIE', nom='Adjoua Kouadio', utilisateur=utilisateur('adjoua'), responsable=cls.koffi)
        cls.lassina = Tiers.objects.create(type='SALARIE', nom='Lassina Ouattara', responsable=cls.koffi)
        employes, maitrise = (CategoriePro.objects.get(code=x) for x in ('EMPLOYE', 'MAITRISE'))
        cls.operateur = Poste.objects.create(code='OPE', intitule='Opérateur de séchoir', categorie=employes, service='Atelier')
        chef = Poste.objects.create(code='CHEF', intitule='Chef d\'atelier', categorie=maitrise, service='Atelier')
        for salarie, poste, embauche in ((cls.koffi, chef, date(2018, 4, 2)), (cls.adjoua, cls.operateur, date(2025, 9, 1)),
                                         (cls.lassina, cls.operateur, date(2024, 1, 15))):
            s.activer_contrat(Contrat.objects.create(salarie=salarie, type='CDI', date_debut=embauche, poste=poste, salaire_base=300000,
                                                     usine=Usine.objects.get(code='U01'), centre_cout=CentreCout.objects.get(code='PROD-U01')))
        cls.sechage = Competence.objects.create(code='SECHAGE', libelle='Conduite des séchoirs', famille='Atelier', type='TECHNIQUE')
        cls.incendie = Competence.objects.create(code='INCENDIE', libelle='Équipier de première intervention', famille='Atelier',
                                                 type='SECURITE')
        cls.notions, cls.pratique, cls.maitrise, cls.expertise = NiveauCompetence.objects.order_by('rang')

    def setUp(self):
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 2))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def action(self, **champs):
        return ActionFormation.objects.create(**{
            'annee': 2026, 'intitule': 'Sécurité incendie', 'origine': 'REGLEMENTAIRE', 'type': 'SECURITE', 'competence': self.incendie,
            'niveau_vise': self.pratique, 'cout_prevu': 600000, 'trimestre': 1, 'eligible_fdfp': True, **champs})

    def session(self, action=None, participants=None, **champs):
        session = SessionFormation.objects.create(**{
            'action': action or self.action(), 'organisme': 'Prévention Incendie CI', 'formateur': 'M. Diarra', 'lieu': 'Usine 1',
            'date_debut': date(2026, 3, 9), 'date_fin': date(2026, 3, 10), 'duree_heures': 14, 'cout': 550000, **champs})
        for salarie in participants or (self.adjoua, self.lassina):
            Participant.objects.create(session=session, salarie=salarie)
        return session

    def niveau(self, salarie, competence):
        return c.niveaux_actuels([salarie]).get((salarie.pk, competence.pk))


class Sessions(Base):
    """§ 7.6.2 et RG-7.8 — la session, ses présences et la mise à jour des compétences."""

    def test_la_validation_d_une_session_met_a_jour_les_competences_des_participants_valides(self):
        session = self.session()
        adjoua, lassina = session.participants.order_by('salarie__nom')
        adjoua.resultat, lassina.resultat = 'VALIDE', 'NON_ACQUIS'
        adjoua.save()
        lassina.save()
        with self.assertRaisesMessage(ErreurMetier, 'achevée'):
            c.valider_session(session, self.rh)                          # elle s'achève le 10 mars
        self.horloge.return_value = date(2026, 3, 11)
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            c.valider_session(session, self.koffi.utilisateur)
        c.valider_session(session, self.rh)
        self.assertEqual((session.statut, session.validee_par), ('VALIDEE', self.rh))
        historique = CompetenceSalarie.objects.get(salarie=self.adjoua)
        self.assertEqual((historique.competence, historique.niveau, historique.origine, historique.session, historique.date),
                         (self.incendie, self.pratique, 'FORMATION', session, date(2026, 3, 10)))
        self.assertIsNone(self.niveau(self.lassina, self.incendie))     # « non acquis » : rien ne change
        with self.assertRaisesMessage(ErreurMetier, 'déjà validée'):
            c.valider_session(session, self.rh)

    def test_un_resultat_en_attente_se_constate_apres_la_session(self):
        session = self.session(participants=[self.adjoua])
        participant = session.participants.get()
        with self.assertRaisesMessage(ErreurMetier, 'pas validée'):
            c.constater(participant, self.rh, {'resultat': 'VALIDE'})    # avant la validation, il se saisit sur sa ligne
        self.horloge.return_value = date(2026, 3, 11)
        c.valider_session(session, self.rh)
        participant.refresh_from_db()
        self.assertIsNone(self.niveau(self.adjoua, self.incendie))
        with self.assertRaisesMessage(ErreurMetier, 'résultat'):
            c.constater(participant, self.rh, {'resultat': 'ATTENTE'})
        c.constater(participant, self.rh, {'resultat': 'VALIDE'})        # le certificat est arrivé
        participant.refresh_from_db()
        self.assertEqual((participant.resultat, self.niveau(self.adjoua, self.incendie)), ('VALIDE', self.pratique))
        with self.assertRaisesMessage(ErreurMetier, 'déjà'):
            c.constater(participant, self.rh, {'resultat': 'NON_ACQUIS'})

    def test_une_formation_ne_fait_jamais_baisser_un_niveau_ni_ne_repete_celui_atteint(self):
        for salarie, niveau in ((self.adjoua, self.maitrise), (self.lassina, self.pratique)):
            CompetenceSalarie.objects.create(salarie=salarie, competence=self.incendie, niveau=niveau, date=date(2025, 6, 1),
                                             origine='SAISIE')
        session = self.session()                                         # elle vise le niveau « pratique »
        Participant.objects.filter(session=session).update(resultat='VALIDE')
        self.horloge.return_value = date(2026, 3, 11)
        self.assertEqual(c.valider_session(session, self.rh), f'Session {session.numero} validée : 0 fiche(s) de compétences mise(s) à jour.')
        self.assertEqual((self.niveau(self.adjoua, self.incendie), self.niveau(self.lassina, self.incendie),
                          CompetenceSalarie.objects.count()), (self.maitrise, self.pratique, 2))

    def test_seule_une_session_planifiee_achevee_et_garnie_se_valide(self):
        achevee_demain = self.session()
        self.horloge.return_value = date(2026, 3, 10)                    # son dernier jour
        with self.assertRaisesMessage(ErreurMetier, 'pas achevée'):
            c.valider_session(achevee_demain, self.rh)
        self.horloge.return_value = date(2026, 3, 11)
        vide = self.session()
        vide.participants.all().delete()
        with self.assertRaisesMessage(ErreurMetier, 'Inscrivez les participants'):
            c.valider_session(vide, self.rh)
        annulee = self.session()
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            c.annuler_session(annulee, self.koffi.utilisateur)
        c.annuler_session(annulee, self.rh)
        annulee.refresh_from_db()
        self.assertEqual(annulee.statut, 'ANNULEE')
        with self.assertRaisesMessage(ErreurMetier, 'session est annulée'):
            c.valider_session(annulee, self.rh)
        c.valider_session(achevee_demain, self.rh)
        for session in (annulee, achevee_demain):
            with self.assertRaisesMessage(ErreurMetier, 'Seule une session planifiée'):
                c.annuler_session(session, self.rh)
            with self.assertRaisesMessage(ErreurMetier, 'ne se modifient plus'):
                c.relever_presences(session, self.rh, {})

    def test_les_sessions_achevees_attendent_le_service_rh(self):
        achevee = self.session()
        self.session(date_debut=date(2026, 6, 1), date_fin=date(2026, 6, 2))
        self.horloge.return_value = date(2026, 3, 11)
        taches = lambda u: {libelle: n for libelle, n, _ in c.taches(u) if n}           # noqa: E731
        self.assertEqual((taches(self.rh), taches(self.koffi.utilisateur)), ({'Sessions de formation achevées à valider': 1}, {}))
        c.valider_session(achevee, self.rh)
        self.assertEqual(taches(self.rh), {})

    def test_les_presences_se_relevent_seance_par_seance(self):
        session = self.session()
        self.assertEqual(session.participants.first().presence(), '—')   # pas encore de séance
        lundi, mardi = (SeanceFormation.objects.create(session=session, date=date(2026, 3, j), heures=7) for j in (9, 10))
        adjoua, lassina = session.participants.order_by('salarie__nom')
        c.relever_presences(session, self.rh, {(lundi.pk, adjoua.pk): True, (lundi.pk, lassina.pk): True, (mardi.pk, adjoua.pk): True})
        self.assertEqual([(p.salarie.nom, p.assiduite(), p.presence()) for p in session.participants.order_by('salarie__nom')],
                         [('Adjoua Kouadio', (2, 2), '2 / 2'), ('Lassina Ouattara', (1, 2), '1 / 2')])
        c.relever_presences(session, self.rh, {(mardi.pk, lassina.pk): True})          # le relevé se corrige
        self.assertEqual(session.participants.get(salarie=self.lassina).assiduite(), (1, 2))
        with self.assertRaises(ErreurMetier):
            c.relever_presences(session, self.koffi.utilisateur, {})
        with self.assertRaises(ValidationError):
            SeanceFormation(session=session, date=date(2026, 3, 12), heures=7).full_clean()      # hors des dates de la session

    def test_une_session_incoherente_est_ecartee(self):
        self.session(date_fin=date(2026, 3, 9)).full_clean()             # une session d'une journée
        with self.assertRaises(ValidationError):
            self.session(date_fin=date(2026, 3, 8)).full_clean()
        session = self.session()
        with self.assertRaises(ValidationError):
            Participant(session=session, salarie=self.adjoua).full_clean()      # inscrite deux fois
        with self.assertRaises(ValidationError):
            Participant(session=session, salarie=self.koffi, satisfaction=6).full_clean()       # satisfaction de 1 à 5


class Plan(Base):
    """§ 7.6.1 et 7.6.5 — le plan de formation, son taux de réalisation, les contributions et financements du FDFP."""

    def test_le_plan_annuel_et_son_taux_de_realisation(self):
        incendie = self.action()
        sechoirs = self.action(intitule='Conduite des séchoirs', origine='RESPONSABLE', type='INTERNE', competence=self.sechage,
                               cout_prevu=0, eligible_fdfp=False, trimestre=2)
        sechoirs.postes.add(self.operateur)                              # tous les opérateurs de séchoir
        sechoirs.beneficiaires.add(self.koffi)
        Contrat.objects.create(salarie=Tiers.objects.create(type='SALARIE', nom='Recrue'), type='CDI', date_debut=date(2026, 4, 1),
                               poste=self.operateur, salaire_base=200000)                # pas encore en vigueur
        self.action(intitule='Annulée', annulee=True)
        self.action(annee=2025, intitule='Plan de l\'an dernier')
        session = self.session(incendie)
        c.annuler_session(self.session(incendie, cout=300000, participants=[self.koffi]), self.rh)   # ni coût, ni bénéficiaire
        Participant.objects.filter(session=session).update(resultat='VALIDE')
        self.horloge.return_value = date(2026, 3, 11)
        c.valider_session(session, self.rh)
        plan = c.plan_de_formation(2026)
        self.assertEqual([(l['action'].intitule, l['beneficiaires'], l['realisee'], l['cout_reel']) for l in plan['actions']],
                         [('Sécurité incendie', 2, True, 550000), ('Conduite des séchoirs', 3, False, 0)])
        self.assertEqual((plan['prevues'], plan['realisees'], plan['taux'], plan['cout_prevu'], plan['cout_reel'], plan['heures']),
                         (2, 1, 50, 600000, 550000, 28))                 # 14 heures pour chacun des deux participants

    def test_une_action_du_plan_reste_coherente(self):
        """Seule une action éligible au FDFP en reçoit un financement ; compétence développée et niveau visé vont ensemble."""
        self.action(financement_obtenu=250000).full_clean()
        self.action(competence=None, niveau_vise=None, eligible_fdfp=False).full_clean()
        for champs, champ in (({'eligible_fdfp': False, 'financement_obtenu': 250000}, 'financement_obtenu'),
                              ({'niveau_vise': None}, 'niveau_vise'), ({'competence': None}, 'niveau_vise')):
            with self.assertRaises(ValidationError) as erreur:
                self.action(**champs).full_clean()
            self.assertEqual(list(erreur.exception.message_dict), [champ])

    def test_les_heures_de_formation_ne_comptent_que_les_sessions_validees_de_l_annee(self):
        incendie = self.action()
        realisee = self.session(incendie)
        self.session(incendie, date_debut=date(2026, 6, 1), date_fin=date(2026, 6, 2))              # encore planifiée
        an_dernier = self.session(self.action(annee=2025, intitule='Plan de l\'an dernier'), date_debut=date(2025, 11, 3),
                                  date_fin=date(2025, 11, 4))
        self.horloge.return_value = date(2026, 3, 11)
        self.assertEqual(c.plan_de_formation(2026)['taux'], 0)          # rien n'est encore réalisé
        for session in (realisee, an_dernier):
            c.valider_session(session, self.rh)
        plan = c.plan_de_formation(2026)
        self.assertEqual((plan['prevues'], plan['realisees'], plan['taux'], plan['heures']), (1, 1, 100, 28))

    def test_les_contributions_et_les_formations_eligibles_au_fdfp(self):
        """Les taxes versées au FDFP viennent des paies validées de l'année ; les actions éligibles, de leur dossier."""
        for mois in (date(2025, 12, 1), date(2026, 1, 1)):              # décembre 2025 relève de l'année précédente
            periode = PeriodePaie.objects.create(mois=mois)
            paie.preparer(periode, self.rh)
            paie.soumettre(periode, self.rh)
            paie.valider(periode, self.dg)
        paie.preparer(PeriodePaie.objects.create(mois=date(2026, 2, 1)), self.rh)        # en préparation : pas encore due
        incendie = self.action(financement_demande=300000, financement_obtenu=250000, dossier_fdfp='FDFP-2026-0142')
        self.action(intitule='Conduite des séchoirs', eligible_fdfp=False)
        self.action(intitule='Annulée', annulee=True, financement_demande=100000)
        self.action(annee=2025, intitule='Plan de l\'an dernier', financement_demande=100000, financement_obtenu=100000)
        suivi = c.suivi_fdfp(2026)
        # Brut imposable de janvier : 300 000 F chacun, plus la prime d'ancienneté de Koffi (7 %) et de Lassina (2 %).
        self.assertEqual(([(r.code, montant) for r, montant in suivi['taxes']], suivi['contributions']),
                         ([('FDFP_TA', 3708), ('FDFP_FPC', 11124)], 14832))      # 0,4 % et 1,2 % de 927 000 F
        self.assertEqual([(l.intitule, l.financement_obtenu) for l in suivi['eligibles']], [(incendie.intitule, 250000)])
        self.assertEqual((suivi['demande'], suivi['obtenu']), (300000, 250000))


class Entretiens(Base):
    """§ 7.6.3 et RG-7.9 — les entretiens de carrière, leur périodicité et la fiche de compétences."""

    def test_le_premier_entretien_vient_six_mois_apres_la_prise_de_fonction_puis_six_mois_plus_tard_puis_chaque_annee(self):
        """Adjoua a pris ses fonctions le 1er septembre 2025 : entretiens le 1er mars 2026, le 1er septembre 2026, puis
        chaque 1er septembre. Un entretien se prépare trente jours avant son échéance."""
        self.horloge.return_value = date(2026, 1, 29)
        self.assertEqual(c.generer_entretiens(), 1)                      # Lassina : son entretien annuel du 15 janvier
        self.horloge.return_value = date(2026, 1, 30)
        self.assertEqual(c.generer_entretiens(), 1)                      # celui d'Adjoua entre dans les trente jours
        premier = EntretienCarriere.objects.get(salarie=self.adjoua)
        self.assertEqual((premier.rang, premier.type, premier.echeance, premier.responsable, premier.statut),
                         (1, 'SIX_MOIS', date(2026, 3, 1), self.koffi, 'A_REALISER'))
        self.assertEqual(c.generer_entretiens(), 0)                      # un entretien en attente suffit
        premier.statut, premier.date_realisation = 'REALISE', date(2026, 3, 3)
        premier.save()
        self.horloge.return_value = date(2026, 8, 2)
        self.assertEqual(c.generer_entretiens(), 1)
        second = EntretienCarriere.objects.filter(salarie=self.adjoua).latest('rang')
        self.assertEqual((second.rang, second.type, second.echeance), (2, 'UN_AN', date(2026, 9, 1)))
        second.statut = 'REALISE'
        second.save()
        self.horloge.return_value = date(2027, 8, 2)
        c.generer_entretiens()
        troisieme = EntretienCarriere.objects.filter(salarie=self.adjoua).latest('rang')
        self.assertEqual((troisieme.rang, troisieme.type, troisieme.echeance), (3, 'ANNUEL', date(2027, 9, 1)))

    def test_un_collaborateur_sans_historique_commence_a_sa_derniere_echeance_annuelle(self):
        """Koffi, embauché le 2 avril 2018 : pas de rattrapage des années passées. Sans historique, seule une échéance
        de moins de trente jours, ou à venir dans les trente jours, donne un entretien."""
        self.horloge.return_value = date(2026, 1, 29)
        c.generer_entretiens()
        self.assertFalse(EntretienCarriere.objects.filter(salarie=self.koffi).exists())   # 2 avril 2025 : trop ancien
        self.horloge.return_value = date(2026, 3, 3)
        c.generer_entretiens()
        entretien = EntretienCarriere.objects.get(salarie=self.koffi)
        self.assertEqual((entretien.rang, entretien.type, entretien.echeance), (9, 'ANNUEL', date(2026, 4, 2)))

    def test_une_echeance_passee_depuis_trente_jours_exactement_donne_encore_son_entretien(self):
        self.horloge.return_value = date(2026, 2, 14)                    # l'entretien annuel de Lassina était le 15 janvier
        c.generer_entretiens()
        self.assertEqual(EntretienCarriere.objects.filter(salarie=self.lassina).values_list('rang', 'echeance').get(),
                         (3, date(2026, 1, 15)))

    def test_un_collaborateur_inactif_n_est_pas_convoque(self):
        Tiers.objects.filter(pk=self.lassina.pk).update(actif=False)
        self.horloge.return_value = date(2026, 2, 2)
        self.assertEqual((c.generer_entretiens(), EntretienCarriere.objects.get().salarie), (1, self.adjoua))

    def test_un_entretien_echu_est_signale_au_responsable_et_au_service_rh(self):
        """RG-7.9."""
        taches = lambda u: {libelle: n for libelle, n, _ in c.taches(u) if n}           # noqa: E731
        self.horloge.return_value = date(2026, 1, 10)
        c.generer_entretiens()                                           # Lassina, pour le 15 janvier
        self.assertEqual(taches(self.koffi.utilisateur), {})
        self.horloge.return_value = date(2026, 1, 31)
        c.generer_entretiens()                                           # Adjoua, pour le 1er mars
        self.horloge.return_value = date(2026, 3, 2)                     # l'échéance d'Adjoua était hier
        echus = {'Entretiens de carrière arrivés à échéance': 2}         # Lassina : depuis le 15 janvier
        self.assertEqual([taches(u) for u in (self.koffi.utilisateur, self.rh, self.adjoua.utilisateur, self.dg)],
                         [echus, echus, {'Mon entretien de carrière : auto-évaluation à remplir': 1}, {}])
        self.assertEqual([e.salarie.nom for e in c.entretiens_echus()], ['Lassina Ouattara', 'Adjoua Kouadio'])
        c.auto_evaluer(EntretienCarriere.objects.get(salarie=self.adjoua), self.adjoua.utilisateur, {'texte': 'Mon bilan'})
        self.assertEqual(taches(self.adjoua.utilisateur), {})

    def test_l_entretien_reunit_auto_evaluation_evaluation_et_competences(self):
        self.horloge.return_value = date(2026, 2, 2)
        c.generer_entretiens()
        entretien = EntretienCarriere.objects.get(salarie=self.adjoua)
        with self.assertRaisesMessage(ErreurMetier, 'collaboratrice ou au collaborateur'):
            c.auto_evaluer(entretien, self.koffi.utilisateur, {'texte': 'Bilan'})
        with self.assertRaisesMessage(ErreurMetier, 'Rédigez'):
            c.auto_evaluer(entretien, self.adjoua.utilisateur, {'texte': '   '})
        c.auto_evaluer(entretien, self.adjoua.utilisateur, {'texte': 'J\'ai appris à conduire le séchoir 2.'})
        EvaluationCompetence.objects.create(entretien=entretien, competence=self.sechage, niveau=self.maitrise)
        EvaluationCompetence.objects.create(entretien=entretien, competence=self.incendie, niveau=self.notions)
        with self.assertRaisesMessage(ErreurMetier, 'évaluation'):
            c.realiser(entretien, self.koffi.utilisateur)               # l'évaluation et la note d'abord
        entretien.evaluation, entretien.objectifs = 'Très bonne progression', 'Former un binôme'
        entretien.save()
        with self.assertRaisesMessage(ErreurMetier, 'note globale'):
            c.realiser(entretien, self.koffi.utilisateur)               # l'évaluation ne suffit pas : la note aussi
        entretien.note_globale = D('6')
        with self.assertRaisesMessage(ErreurMetier, '5'):
            c.realiser(entretien, self.koffi.utilisateur)               # la note se donne sur l'échelle paramétrée
        entretien.note_globale = D('4')
        entretien.save()
        for intrus in (self.adjoua.utilisateur, utilisateur('collegue'), self.dg):
            with self.assertRaises(ErreurMetier):
                c.realiser(entretien, intrus)                            # ni l'intéressée, ni un collègue
        c.realiser(entretien, self.koffi.utilisateur)
        self.assertEqual((entretien.statut, entretien.date_realisation), ('REALISE', date(2026, 2, 2)))
        self.assertEqual((self.niveau(self.adjoua, self.sechage), self.niveau(self.adjoua, self.incendie)), (self.maitrise, self.notions))
        self.assertEqual(CompetenceSalarie.objects.filter(entretien=entretien, origine='ENTRETIEN').count(), 2)
        with self.assertRaisesMessage(ErreurMetier, 'plus à réaliser'):
            c.realiser(entretien, self.koffi.utilisateur)               # une fois pour toutes
        with self.assertRaises(ErreurMetier):
            c.auto_evaluer(entretien, self.adjoua.utilisateur, {'texte': 'Trop tard'})
        # La note se donne sur l'échelle paramétrée (cinq par défaut).
        entretien.note_globale = D('6')
        with self.assertRaisesMessage(ValidationError, '5'):
            entretien.full_clean()

    def test_un_entretien_s_annule_tant_qu_il_n_est_pas_realise(self):
        self.horloge.return_value = date(2026, 2, 2)
        c.generer_entretiens()
        entretien = EntretienCarriere.objects.get(salarie=self.adjoua)
        a_remplir = lambda: dict((l, n) for l, n, _ in c.taches(self.adjoua.utilisateur))[      # noqa: E731
            'Mon entretien de carrière : auto-évaluation à remplir']
        self.assertEqual(a_remplir(), 1)
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            c.annuler_entretien(entretien, self.koffi.utilisateur)
        c.annuler_entretien(entretien, self.rh)
        entretien.refresh_from_db()
        self.assertEqual((entretien.statut, a_remplir()), ('ANNULE', 0))
        with self.assertRaisesMessage(ErreurMetier, 'plus à réaliser'):
            c.annuler_entretien(entretien, self.rh)

    def test_chacun_voit_ses_entretiens_et_ceux_de_son_equipe(self):
        self.horloge.return_value = date(2026, 3, 3)
        c.generer_entretiens()                                           # Adjoua (1er mars) et Koffi (2 avril)
        vus = lambda u: sorted(e.salarie.nom for e in c.entretiens_visibles(u))         # noqa: E731
        tous = ['Adjoua Kouadio', 'Koffi Brou']
        self.assertEqual([vus(u) for u in (self.koffi.utilisateur, self.adjoua.utilisateur, utilisateur('collegue'), self.rh, self.dg)],
                         [tous, ['Adjoua Kouadio'], [], tous, tous])

    def test_un_dossier_sans_date_d_embauche_est_laisse_de_cote(self):
        """La date d'embauche, effacée de la fiche de Lassina, ancre son calendrier : sans elle, pas d'entretien préparé —
        mais la préparation des autres se poursuit."""
        Tiers.objects.filter(pk=self.lassina.pk).update(date_embauche=None)
        self.horloge.return_value = date(2026, 2, 2)
        self.assertEqual(c.generer_entretiens(), 1)
        self.assertEqual(EntretienCarriere.objects.get().salarie, self.adjoua)

    def test_la_matrice_des_competences_par_service(self):
        CompetenceSalarie.objects.create(salarie=self.adjoua, competence=self.sechage, niveau=self.pratique, date=date(2025, 10, 1),
                                         origine='SAISIE')
        CompetenceSalarie.objects.create(salarie=self.adjoua, competence=self.sechage, niveau=self.maitrise, date=date(2026, 2, 2),
                                         origine='SAISIE')
        CompetenceSalarie.objects.create(salarie=self.lassina, competence=self.incendie, niveau=self.notions, date=date(2026, 1, 5),
                                         origine='SAISIE')
        # Hors de la matrice de l'atelier : une compétence retirée du référentiel, celle d'un collaborateur d'un autre
        # service, et une recrue dont le contrat n'est pas encore en vigueur.
        Competence.objects.create(code='ANCIENNE', libelle='Conduite de l\'ancien séchoir', famille='Atelier', type='TECHNIQUE',
                                  actif=False)
        peseur = Tiers.objects.create(type='SALARIE', nom='Peseur de la collecte')
        pesee = Competence.objects.create(code='PESEE', libelle='Pesée bord champ', famille='Collecte', type='TECHNIQUE')
        CompetenceSalarie.objects.create(salarie=peseur, competence=pesee, niveau=self.expertise, date=date(2026, 1, 5), origine='SAISIE')
        Contrat.objects.create(salarie=Tiers.objects.create(type='SALARIE', nom='Recrue'), type='CDI', date_debut=date(2026, 4, 1),
                               poste=self.operateur, salaire_base=200000, usine=Usine.objects.get(code='U01'),
                               centre_cout=CentreCout.objects.get(code='PROD-U01'))
        matrice = c.matrice('Atelier')
        self.assertEqual(matrice['competences'], [self.incendie, self.sechage])
        self.assertEqual([(l['salarie'].nom, [n and n.rang for n in l['niveaux']]) for l in matrice['lignes']],
                         [('Adjoua Kouadio', [None, 3]), ('Koffi Brou', [None, None]), ('Lassina Ouattara', [1, None])])
        self.assertEqual(c.matrice('Collecte')['lignes'], [])
