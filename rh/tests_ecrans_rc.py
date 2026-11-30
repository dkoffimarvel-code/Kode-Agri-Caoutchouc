"""Écrans du recrutement, de la formation et du suivi de carrière (§ 7.5 et 7.6) sur le jeu de démonstration.

Recrutement : la comptable (compte « compta ») a fait remplacer l'assistant comptable parti — Christelle Yapo a pris ses
fonctions le 1er du mois, sa visite médicale reste à passer ; le chef d'atelier (« production ») cherche un opérateur de
séchoir, cinq candidatures sont dans le pipeline ; la création de deux postes d'agent de pesée, demandée par la
responsable de la collecte (« collecte »), attend la direction.

Formation : la session « Sécurité incendie » du mois dernier est validée (Adjoua acquise, Lassina en attente) ; la
conduite défensive d'Ibrahim est programmée. Entretiens : celui d'Awa est réalisé, ceux de Lassina et d'Ibrahim sont
échus.
"""
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from django.utils.html import escape

from core.hierarchie import approbateurs
from core.models import CentreCout, Tiers, Usine, filtrer_par_centre
from rh import carriere
from rh.models import (ActionFormation, Candidature, CategoriePro, Competence, CompetenceSalarie, Contrat, DemandePersonnel,
                       EntretienCarriere, EvaluationCandidat, Horaire, NiveauCompetence, Participant, Poste, Presence,
                       PriseDeFonction, SessionFormation, ajouter_mois)


class Demo(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.aujourd_hui = timezone.localdate()
        cls.ce_mois = cls.aujourd_hui.replace(day=1)

    def connecter(self, nom):
        self.client.force_login(User.objects.get(username=nom))

    def salarie(self, nom):
        return Tiers.objects.get(type='SALARIE', nom=nom)

    def codes(self, *adresses):
        return [self.client.get(a).status_code for a in adresses]

    def poster(self, adresse, donnees=None):
        reponse = self.client.post(adresse, donnees or {}, follow=True)
        return reponse, ' '.join(str(m) for m in reponse.context['messages']) if reponse.context else ''

    def menu(self, groupe):
        return next((sorted(t for t, _ in entrees) for g, entrees in self.client.get('/').context['menu'] if g == groupe), [])

    def taches(self):
        return {libelle: n for libelle, n, _ in self.client.get('/').context['taches']}


class Recrutement(Demo):
    """Écrans 7.5.1 et 7.5.2, prise de fonction et tableau du recrutement."""

    def test_la_creation_de_poste_suit_son_circuit_jusqu_a_l_ouverture(self):
        """RG-7.6 — la direction valide la création ; le service RH crée le poste au paramétrage, puis l'ouvre."""
        creation = DemandePersonnel.objects.get(motif='CREATION')
        self.connecter('rh')
        page = self.client.get(f'/e/demandes-personnel/{creation.pk}/')
        self.assertContains(page, 'Décision attendue : la direction')
        self.assertNotContains(page, '/action/approuver/')
        self.connecter('dg')
        self.assertEqual(self.taches().get('Demandes de personnel à valider'), 1)
        self.poster(f'/e/demandes-personnel/{creation.pk}/action/approuver/')
        self.assertEqual(DemandePersonnel.objects.get(pk=creation.pk).statut, 'APPROUVEE')
        self.connecter('rh')
        self.assertEqual(self.taches().get('Postes approuvés à ouvrir'), 1)
        Poste.objects.create(code='RETIRE', intitule='Poste retiré du paramétrage', categorie=CategoriePro.objects.get(code='EMPLOYE'),
                             actif=False)
        page = self.client.get(f'/e/demandes-personnel/{creation.pk}/')
        self.assertContains(page, '/action/ouvrir/')
        self.assertNotContains(page, 'Poste retiré du paramétrage')
        _, message = self.poster(f'/e/demandes-personnel/{creation.pk}/action/ouvrir/', {'poste': ''})
        self.assertIn('créez-le d\'abord', message)
        self.client.post('/e/postes/nouveau/', {'code': 'AGENT-PESEE', 'intitule': 'Agent de pesée',
                                                'categorie': CategoriePro.objects.get(code='EMPLOYE').pk, 'service': 'Collecte',
                                                'actif': 'on'})
        pesee = Poste.objects.get(code='AGENT-PESEE')
        self.poster(f'/e/demandes-personnel/{creation.pk}/action/ouvrir/', {'poste': pesee.pk})
        creation.refresh_from_db()
        self.assertEqual((creation.statut, creation.poste), ('OUVERTE', pesee))
        self.assertContains(self.client.get(f'/e/demandes-personnel/{creation.pk}/'),
                            f'/e/candidatures/nouveau/?demande={creation.pk}'.replace('&', '&amp;'))

    def test_le_demandeur_saisit_et_soumet_son_besoin(self):
        serge = self.salarie('Serge Aka')
        self.connecter('logistique')
        formulaire = self.client.get('/e/demandes-personnel/nouveau/').context['form']
        self.assertEqual((list(formulaire.fields['demandeur'].queryset), formulaire.initial['demandeur']), ([serge], serge.pk))
        self.client.post('/e/demandes-personnel/nouveau/', {
            'demandeur': serge.pk, 'motif': 'REMPLACEMENT', 'poste': Poste.objects.get(code='RESP-LOGISTIQUE').pk,
            'categorie': CategoriePro.objects.get(code='MAITRISE').pk, 'effectif': '1', 'salaire_mensuel': '450000',
            'type_contrat': 'CDD', 'duree_cdd_mois': '6', 'date_souhaitee': f'{self.aujourd_hui + timedelta(days=45):%Y-%m-%d}',
            'justification': 'Renfort pendant la campagne d\'exportation'})
        demande = DemandePersonnel.objects.get(demandeur=serge)
        _, message = self.poster(f'/e/demandes-personnel/{demande.pk}/action/soumettre/')
        self.assertEqual(DemandePersonnel.objects.get(pk=demande.pk).statut, 'SOUMISE')
        attendus = ', '.join(u.get_full_name() or u.username for u in approbateurs(serge))      # sa hiérarchie, par son nom
        self.assertTrue(attendus)
        self.assertContains(self.client.get(f'/e/demandes-personnel/{demande.pk}/'), f'Décision attendue : {escape(attendus)}')
        # Ses collègues ne voient pas sa demande ; sa hiérarchie, le service RH et la direction, si.
        self.connecter('collecte')
        self.assertEqual(self.client.get(f'/e/demandes-personnel/{demande.pk}/').status_code, 404)
        self.connecter('production')
        self.assertEqual([d.demandeur.nom for d in self.client.get('/e/demandes-personnel/').context['page_obj']], ['Koffi Brou'])
        self.connecter('magasin')                                        # sans fiche de salarié
        self.assertEqual(self.codes('/e/demandes-personnel/', '/e/candidatures/', '/rh/recrutement/'), [403, 403, 403])

    def test_les_listes_de_choix_ne_proposent_que_ce_qui_est_en_activite(self):
        """Collaborateurs, postes, compétences, centres de coût et horaires retirés, actions du plan annulées : ils
        restent dans l'historique, mais ne se choisissent plus."""
        Tiers.objects.create(type='SALARIE', nom='Ancien collaborateur', actif=False)
        employes = CategoriePro.objects.get(code='EMPLOYE')
        Poste.objects.create(code='ANCIEN-POSTE', intitule='Ancien poste', categorie=employes, actif=False)
        Competence.objects.create(code='ANCIENNE', libelle='Ancienne compétence', famille='Atelier', actif=False)
        CentreCout.objects.filter(code='COMMERCIAL').update(actif=False)
        Horaire.objects.filter(pk=Horaire.objects.filter(actif=True).order_by('pk').last().pk).update(actif=False)
        ActionFormation.objects.create(annee=self.aujourd_hui.year, intitule='Action annulée', origine='RESPONSABLE', type='INTERNE',
                                       trimestre=4, annulee=True)
        salaries = set(Tiers.objects.filter(type='SALARIE', actif=True))
        centres = set(filtrer_par_centre(CentreCout.objects.filter(actif=True, type__in=('PRINCIPAL', 'INDIRECT')),
                                         User.objects.get(username='rh')))          # ceux de ses centres de gestion
        self.assertGreater(Tiers.objects.exclude(type='SALARIE').count(), 0)
        prise = PriseDeFonction.objects.get(salarie__nom='Christelle Yapo')
        entretien = EntretienCarriere.objects.filter(statut='A_REALISER').first()
        self.connecter('rh')
        for adresse, champ, attendus in (
                ('/e/demandes-personnel/nouveau/', 'demandeur', salaries),
                ('/e/demandes-personnel/nouveau/', 'poste', set(Poste.objects.filter(actif=True))),
                ('/e/demandes-personnel/nouveau/', 'centre_cout', centres),
                ('/e/demandes-personnel/nouveau/', 'horaire', set(Horaire.objects.filter(actif=True))),
                ('/e/candidatures/nouveau/', 'coopte_par', salaries),
                ('/e/candidatures/nouveau/', 'demande', set(DemandePersonnel.objects.filter(statut='OUVERTE'))),
                (f'/e/prises-de-fonction/{prise.pk}/modifier/', 'referent', salaries),
                ('/e/plan-formation/nouveau/', 'beneficiaires', salaries),
                ('/e/plan-formation/nouveau/', 'competence', set(Competence.objects.filter(actif=True))),
                ('/e/plan-formation/nouveau/', 'postes', set(Poste.objects.filter(actif=True))),
                ('/e/sessions-formation/nouveau/', 'action', set(ActionFormation.objects.filter(annulee=False))),
                (f'/e/entretiens/{entretien.pk}/modifier/', 'responsable', salaries)):
            with self.subTest(adresse=adresse, champ=champ):
                self.assertEqual(set(self.client.get(adresse).context['form'].fields[champ].queryset), attendus)
        competences = set(Competence.objects.filter(actif=True))
        session = SessionFormation.objects.get(statut='PLANIFIEE')
        for adresse, lignes, champ, attendus in ((f'/e/sessions-formation/{session.pk}/', 'participants', 'salarie', salaries),
                                                 (f'/e/entretiens/{entretien.pk}/', 'competences', 'competence', competences),
                                                 (f'/e/collaborateurs/{entretien.salarie_id}/', 'competences', 'competence', competences)):
            with self.subTest(adresse=adresse, champ=champ):
                formulaire, = [x['form'] for x in self.client.get(adresse).context['tableaux'] if x['l'].attr == lignes]
                self.assertEqual(set(formulaire.fields[champ].queryset), attendus)
        # La personne remplacée, elle, a souvent quitté l'entreprise : elle reste au choix.
        remplaces = self.client.get('/e/demandes-personnel/nouveau/').context['form'].fields['remplace'].queryset
        self.assertEqual(set(remplaces), set(Tiers.objects.filter(type='SALARIE')))
        self.assertIn('Ancien collaborateur', {t.nom for t in remplaces})
        # Et ce qui ne se choisit pas ne se saisit pas davantage : ni participant parti, ni compétence retirée.
        parti, retiree = Tiers.objects.get(nom='Ancien collaborateur'), Competence.objects.get(code='ANCIENNE')
        self.poster(f'/e/sessions-formation/{session.pk}/lignes/participants/ajouter/', {
            'participants-salarie': parti.pk, 'participants-resultat': 'ATTENTE'})
        self.poster(f'/e/collaborateurs/{entretien.salarie_id}/lignes/competences/ajouter/', {
            'competences-competence': retiree.pk, 'competences-niveau': NiveauCompetence.objects.first().pk,
            'competences-date': f'{self.aujourd_hui:%Y-%m-%d}'})
        self.assertEqual((session.participants.filter(salarie=parti).exists(), CompetenceSalarie.objects.filter(competence=retiree).exists()),
                         (False, False))

    def test_le_pipeline_se_tient_au_service_rh_et_les_evaluateurs_notent(self):
        demande = DemandePersonnel.objects.get(poste__code='OPE-SECHOIR')
        self.connecter('rh')
        liste = self.client.get(f'/e/candidatures/?demande={demande.pk}')
        self.assertEqual(liste.context['page_obj'].paginator.count, 5)
        yao = Candidature.objects.get(nom='Yao Konan')
        page = self.client.get(f'/e/candidatures/{yao.pk}/')
        for texte in ('Étape suivante', 'Faire une proposition', 'Refuser', 'Note moyenne', 'Évaluations', 'Pièces jointes'):
            self.assertContains(page, texte)
        self.assertNotContains(page, '/action/recruter/')                # on n'embauche qu'après la proposition
        self.assertContains(page, 'value="PROFIL"')
        self.assertNotContains(page, 'value="POSTE_POURVU"')              # motif réservé à la clôture automatique
        self.assertIsNone(page.context['prise'])
        # Le chef d'atelier, qui a demandé le poste, voit ses candidats et ajoute son évaluation ; il ne tient pas le pipeline.
        self.connecter('production')
        page = self.client.get(f'/e/candidatures/{yao.pk}/')
        self.assertNotContains(page, '/action/avancer/')
        self.assertEqual(self.client.post(f'/e/candidatures/{yao.pk}/action/avancer/').status_code, 403)
        self.client.post(f'/e/candidatures/{yao.pk}/lignes/evaluations/ajouter/', {
            'evaluations-date': f'{self.aujourd_hui:%Y-%m-%d}', 'evaluations-type': 'EPREUVE', 'evaluations-evaluateur': 'Koffi Brou',
            'evaluations-note': '17', 'evaluations-avis': 'Réglage du séchoir réussi du premier coup'})
        self.assertEqual(EvaluationCandidat.objects.filter(candidature=yao).count(), 3)
        self.connecter('collecte')                                       # étrangère à ce recrutement
        self.assertEqual(self.client.get(f'/e/candidatures/{yao.pk}/').status_code, 404)

    def test_la_proposition_acceptee_devient_une_embauche(self):
        rose = Candidature.objects.get(nom='Rose Ehui')
        self.connecter('rh')
        page = self.client.get(f'/e/candidatures/{rose.pk}/')
        self.assertContains(page, '/action/recruter/')
        self.assertNotContains(page, '/action/avancer/')                 # l'offre est faite : on embauche, on n'avance plus
        _, message = self.poster(f'/e/candidatures/{rose.pk}/action/recruter/', {'badge': 'B-0104'})
        self.assertIn('Rose Ehui est recruté', message)
        rose.refresh_from_db()
        fiche, contrat = rose.salarie, Contrat.objects.get(salarie=rose.salarie)
        self.assertEqual((fiche.badge, fiche.responsable.nom, contrat.statut, contrat.mode_remuneration, contrat.salaire_base,
                          contrat.horaire.code, rose.demande.statut),
                         ('B-0104', 'Koffi Brou', 'BROUILLON', 'HORAIRE', 1150, 'EQUIPE-A', 'POURVUE'))
        self.assertEqual(sorted(Candidature.objects.filter(demande=rose.demande, statut='REFUSEE').values_list('motif_refus', flat=True)),
                         ['EXPERIENCE', 'POSTE_POURVU', 'POSTE_POURVU', 'POSTE_POURVU'])
        page = self.client.get(f'/e/candidatures/{rose.pk}/')
        self.assertContains(page, f'/e/collaborateurs/{fiche.pk}/')
        self.assertContains(page, f'/e/prises-de-fonction/{rose.prise_de_fonction.pk}/')

    def test_la_prise_de_fonction_se_complete_avec_le_certificat_d_aptitude(self):
        prise = PriseDeFonction.objects.get(salarie__nom='Christelle Yapo')
        self.connecter('rh')
        page = self.client.get(f'/e/prises-de-fonction/{prise.pk}/')
        for texte in ('Visite médicale', 'Certificat', 'Prise de fonction incomplète'):
            self.assertContains(page, texte)
        self.client.post(f'/e/prises-de-fonction/{prise.pk}/modifier/', {
            'declaration_cnps': f'{prise.declaration_cnps:%Y-%m-%d}', 'visite_medicale': f'{self.aujourd_hui:%Y-%m-%d}',
            'materiel': 'on', 'acces': 'on', 'referent': prise.referent_id, 'plan_integration': prise.plan_integration})
        self.client.post(f'/e/prises-de-fonction/{prise.pk}/pieces/ajouter/', {
            'fichier': SimpleUploadedFile('aptitude.pdf', b'%PDF-1.4 certificat', content_type='application/pdf'),
            'libelle': 'Certificat d\'aptitude', 'type_piece': 'CERTIFICAT'})
        prise.refresh_from_db()
        self.assertEqual((prise.visite_medicale, prise.complete()), (self.aujourd_hui, True))
        self.assertContains(self.client.get(f'/e/prises-de-fonction/{prise.pk}/'), 'complète')
        self.connecter('compta')                                         # la demandeuse : pas le dossier médical
        self.assertEqual(self.client.get(f'/e/prises-de-fonction/{prise.pk}/').status_code, 403)

    def test_le_tableau_du_recrutement(self):
        self.connecter('rh')
        page = self.client.get('/rh/recrutement/')
        self.assertEqual(page.context['par_statut'], {'BROUILLON': 0, 'EN_ATTENTE': 1, 'APPROUVEE': 0, 'OUVERTE': 1})
        ligne, = page.context['pipeline']
        self.assertEqual([n for _, n in ligne['etapes']], [1, 1, 1, 0, 1])
        embauche, = page.context['embauches']
        self.assertEqual((embauche['prise'].salarie.nom, embauche['complete']), ('Christelle Yapo', False))
        self.assertEqual([e['contrat'].salarie.nom for e in page.context['essais']], ['Christelle Yapo'])
        self.assertGreater(page.context['delai'], 0)
        for texte in ('Délai moyen de recrutement', 'Pipeline des candidatures', 'Registre des embauches', 'Périodes d\'essai en cours'):
            self.assertContains(page, texte)


class Formation(Demo):
    """Écran 7.6.2 — sessions et présences ; plan de formation, suivi, FDFP ; paramétrage des compétences."""

    def test_la_session_releve_ses_presences_puis_se_valide(self):
        session = SessionFormation.objects.get(statut='PLANIFIEE')
        self.connecter('rh')
        page = self.client.get(f'/e/sessions-formation/{session.pk}/')
        for texte in ('Participants', 'Séances', 'Relever les présences', 'Valider la session'):
            self.assertContains(page, texte)
        # On inscrit un participant : seuls les salariés en activité sont proposés.
        choix = page.context['tableaux'][1]['form'].fields['salarie'].queryset
        self.assertEqual(({t.type for t in choix}, choix.filter(nom='Ibrahim Sanogo').exists()), ({'SALARIE'}, True))
        awa = self.salarie('Awa Koné')
        self.client.post(f'/e/sessions-formation/{session.pk}/lignes/participants/ajouter/', {'participants-salarie': awa.pk,
                                                                                             'participants-resultat': 'ATTENTE'})
        self.client.post(f'/e/sessions-formation/{session.pk}/lignes/seances/ajouter/', {
            'seances-date': f'{session.date_debut:%Y-%m-%d}', 'seances-heures': '7'})
        grille = self.client.get(f'/rh/formation/{session.pk}/presences/')
        seance, = grille.context['seances']
        ibrahim = session.participants.get(salarie__nom='Ibrahim Sanogo')
        self.client.post(f'/rh/formation/{session.pk}/presences/', {f'p-{seance.pk}-{ibrahim.pk}': 'on', 'csrfmiddlewaretoken': 'jeton',
                                                                    'p-tous': 'on', 'enregistrer': '1'})
        self.assertEqual([(p.salarie.nom, p.assiduite()) for p in session.participants.order_by('salarie__nom')],
                         [('Awa Koné', (0, 1)), ('Ibrahim Sanogo', (1, 1))])
        grille = self.client.get(f'/rh/formation/{session.pk}/presences/').context['grille']
        self.assertEqual(sorted((p.salarie.nom, [coche for _, coche in cases]) for p, cases in grille),
                         [('Awa Koné', [False]), ('Ibrahim Sanogo', [True])])
        _, message = self.poster(f'/e/sessions-formation/{session.pk}/action/valider/')
        self.assertIn('pas achevée', message)                           # elle a lieu le mois prochain
        self.connecter('production')
        self.assertEqual(self.codes(f'/e/sessions-formation/{session.pk}/', f'/rh/formation/{session.pk}/presences/'), [403, 403])

    def test_une_session_d_une_action_interne_est_animee_en_interne(self):
        self.connecter('rh')
        organisme = lambda action: self.client.get(f'/e/sessions-formation/nouveau/?action={action.pk}').context['form'].initial.get(  # noqa: E731
            'organisme')
        self.assertEqual((organisme(ActionFormation.objects.get(type='INTERNE')), organisme(ActionFormation.objects.get(type='EXTERNE'))),
                         ('Interne', ''))
        incendie = ActionFormation.objects.get(intitule__startswith='Sécurité incendie')
        page = self.client.get(f'/e/plan-formation/{incendie.pk}/')
        self.assertEqual(([t.nom for t in page.context['concernes']], [libelle for libelle, _ in page.context['liens']]),
                         (['Adjoua Kouadio', 'Lassina Ouattara'], ['Programmer une session']))
        ActionFormation.objects.filter(pk=incendie.pk).update(annulee=True)
        self.assertEqual(self.client.get(f'/e/plan-formation/{incendie.pk}/').context['liens'], [])

    def test_un_resultat_en_attente_se_constate_et_met_a_jour_la_fiche(self):
        """RG-7.8 — Lassina a reçu son attestation après la session : son acquis met à jour sa fiche de compétences."""
        validee = SessionFormation.objects.get(statut='VALIDEE')
        lassina = validee.participants.get(salarie__nom='Lassina Ouattara')
        self.connecter('rh')
        page = self.client.get(f'/e/sessions-formation/{validee.pk}/')
        self.assertContains(page, f'/lignes/participants/{lassina.pk}/action/constater/')
        adjoua = validee.participants.get(salarie__nom='Adjoua Kouadio')                  # son acquis est déjà validé
        self.assertNotContains(page, f'/lignes/participants/{adjoua.pk}/action/constater/')
        self.client.post(f'/e/sessions-formation/{validee.pk}/lignes/participants/{lassina.pk}/action/constater/', {'resultat': 'VALIDE'})
        incendie = Competence.objects.get(code='INCENDIE')
        self.assertEqual(carriere.niveaux_actuels([lassina.salarie]).get((lassina.salarie_id, incendie.pk)).libelle, 'Pratique')
        fiche = self.client.get(f'/e/collaborateurs/{lassina.salarie_id}/')
        for texte in ('Fiche de compétences', 'Formations suivies', 'Entretiens de carrière', 'Équipier de première intervention'):
            self.assertContains(fiche, texte)

    def test_le_bilan_du_plan_de_formation_et_le_suivi_fdfp(self):
        self.connecter('rh')
        page = self.client.get(f'/rh/formation/plan/?annee={self.aujourd_hui.year}')
        plan = page.context['plan']
        self.assertEqual((plan['prevues'], plan['realisees'], plan['taux']), (4, 1, 25))
        attendu = carriere.suivi_fdfp(self.aujourd_hui.year)['contributions']
        self.assertEqual(page.context['fdfp']['contributions'], attendu)
        for texte in ('Taux de réalisation', 'FDFP', 'Sécurité incendie', 'Conduite défensive',
                      f'Plan de formation {self.aujourd_hui.year}<'):          # l'année, sans séparateur de milliers
            self.assertContains(page, texte)
        # Le suivi d'une année : les sessions qui commencent dans l'année (en fin d'année, celle d'Ibrahim passe à la suivante).
        for annee in (self.aujourd_hui.year, self.aujourd_hui.year + 1):
            suivi = self.client.get(f'/rh/formation/suivi/?annee={annee}')
            attendus = Participant.objects.filter(session__date_debut__year=annee).values_list('salarie__nom', flat=True)
            self.assertEqual(sorted({p.salarie.nom for p in suivi.context['participations']}), sorted(set(attendus)))
        self.assertEqual(sorted(Participant.objects.values_list('salarie__nom', flat=True)),
                         ['Adjoua Kouadio', 'Ibrahim Sanogo', 'Lassina Ouattara'])
        self.connecter('controle')
        self.assertEqual(self.codes('/rh/formation/plan/', '/rh/formation/suivi/'), [403, 403])

    def test_le_suivi_ignore_les_sessions_annulees(self):
        session = SessionFormation.objects.get(statut='PLANIFIEE')
        carriere.annuler_session(session)
        self.connecter('rh')
        suivi = self.client.get(f'/rh/formation/suivi/?annee={session.date_debut.year}')
        self.assertNotIn('Ibrahim Sanogo', {p.salarie.nom for p in suivi.context['participations']})

    def test_la_matrice_des_competences_par_service(self):
        Poste.objects.filter(pk=Contrat.objects.filter(statut='ACTIF', poste__service='Logistique').first().poste_id).update(service='')
        laborantin = Poste.objects.create(code='LABO-QUALITE', intitule='Laborantin', categorie=CategoriePro.objects.get(code='EMPLOYE'),
                                          service='Laboratoire qualité')
        Contrat.objects.create(salarie=Tiers.objects.create(type='SALARIE', nom='Recrue du laboratoire'), type='CDI',
                               date_debut=self.ce_mois, poste=laborantin, salaire_base=150000)      # pas encore en vigueur
        self.connecter('rh')
        page = self.client.get('/rh/competences/?service=Atelier')
        self.assertEqual(('' in page.context['services'], 'Laboratoire qualité' in page.context['services']), (False, False))
        self.assertEqual([l['salarie'].nom for l in page.context['lignes']], ['Adjoua Kouadio', 'Koffi Brou', 'Lassina Ouattara'])
        self.assertIn('Conduite des séchoirs', [c.libelle for c in page.context['competences']])
        self.assertIn('Atelier', page.context['services'])
        # Le chef d'atelier voit son équipe ; la responsable de la collecte, la sienne.
        self.connecter('production')
        self.assertEqual([l['salarie'].nom for l in self.client.get('/rh/competences/?service=Atelier').context['lignes']],
                         ['Adjoua Kouadio', 'Lassina Ouattara'])
        self.connecter('magasin')
        self.assertEqual(self.codes('/rh/competences/'), [403])

    def test_la_matrice_des_competences_par_site(self):
        """« Par service ou par atelier » : la matrice se restreint aussi au site d'affectation des contrats en vigueur."""
        usine = Usine.objects.get(code='U01')
        attendus = sorted({c.salarie.nom for c in Contrat.objects.filter(statut='ACTIF', usine=usine)})
        self.connecter('rh')
        page = self.client.get(f'/rh/competences/?usine={usine.pk}')
        self.assertEqual(([l['salarie'].nom for l in page.context['lignes']], page.context['usine']), (attendus, usine))
        self.assertNotIn('Awa Koné', attendus)                           # la collecte n'est pas affectée à l'usine
        self.assertContains(page, f'<option value="{usine.pk}" selected>')
        deuxieme = Usine.objects.get(code='U02')                         # pas encore de personnel affecté
        page = self.client.get(f'/rh/competences/?usine={deuxieme.pk}')
        self.assertEqual((page.context['lignes'], page.context['usine']), ([], deuxieme))
        self.connecter('production')                                     # son équipe, sur ce site
        self.assertEqual([l['salarie'].nom for l in self.client.get(f'/rh/competences/?usine={usine.pk}').context['lignes']],
                         ['Adjoua Kouadio', 'Lassina Ouattara'])
        self.assertEqual(self.client.get('/rh/competences/?usine=abc').status_code, 200)       # un site illisible est ignoré


class Entretiens(Demo):
    """Écran 7.6.3 — l'entretien de carrière, sa fiche de compétences et son registre (RG-7.9)."""

    def test_le_responsable_conduit_l_entretien_et_met_a_jour_les_competences(self):
        entretien = EntretienCarriere.objects.get(salarie__nom='Lassina Ouattara')
        self.connecter('production')
        self.assertEqual(self.taches().get('Entretiens de carrière arrivés à échéance'), 1)
        page = self.client.get(f'/e/entretiens/{entretien.pk}/')
        for texte in ('Modifier', 'Compétences évaluées', '/action/realiser/', 'Fiche de compétences actuelle'):
            self.assertContains(page, texte)
        self.client.post(f'/e/entretiens/{entretien.pk}/modifier/', {
            'responsable': entretien.responsable_id, 'evaluation': 'Opérateur fiable, à former au réglage fin',
            'note_globale': '3.5', 'objectifs': 'Réglage du séchoir 2 en autonomie'})
        sechage, maitrise = Competence.objects.get(code='SECHAGE'), NiveauCompetence.objects.get(rang=3)
        retiree = Competence.objects.create(code='ANCIENNE', libelle='Conduite de l\'ancien séchoir', famille='Atelier', actif=False)
        _, message = self.poster(f'/e/entretiens/{entretien.pk}/lignes/competences/ajouter/', {
            'competences-competence': retiree.pk, 'competences-niveau': maitrise.pk})
        self.assertEqual((entretien.competences.count(), 'Compétence' in message), (0, True))    # retirée du référentiel
        self.client.post(f'/e/entretiens/{entretien.pk}/lignes/competences/ajouter/', {
            'competences-competence': sechage.pk, 'competences-niveau': maitrise.pk, 'competences-commentaire': 'Progrès nets'})
        _, message = self.poster(f'/e/entretiens/{entretien.pk}/action/realiser/')
        self.assertIn('fiche de compétences', message)
        entretien.refresh_from_db()
        self.assertEqual((entretien.statut, carriere.niveaux_actuels([entretien.salarie])[(entretien.salarie_id, sechage.pk)]),
                         ('REALISE', maitrise))
        self.assertNotIn('Entretiens de carrière arrivés à échéance', self.taches())

    def test_le_collaborateur_s_auto_evalue_sans_toucher_a_son_evaluation(self):
        serge = self.salarie('Serge Aka')
        entretien = EntretienCarriere.objects.create(salarie=serge, rang=4, type='ANNUEL', echeance=self.aujourd_hui + timedelta(days=10),
                                                     responsable=serge.responsable)
        self.connecter('logistique')
        self.assertEqual(self.taches().get('Mon entretien de carrière : auto-évaluation à remplir'), 1)
        page = self.client.get(f'/e/entretiens/{entretien.pk}/')
        self.assertContains(page, 'Auto-évaluation')
        for interdit in ('/modifier/', '/action/realiser/', 'lignes/competences/ajouter/'):
            self.assertNotContains(page, interdit)
        self.assertEqual([self.client.post(f'/e/entretiens/{entretien.pk}/{chemin}', donnees).status_code for chemin, donnees in (
            ('modifier/', {'evaluation': 'Excellent', 'note_globale': '5'}), ('action/realiser/', {}),
            ('lignes/competences/ajouter/', {'competences-competence': Competence.objects.first().pk,
                                              'competences-niveau': NiveauCompetence.objects.last().pk}))],
                         [403, 403, 403])
        self.poster(f'/e/entretiens/{entretien.pk}/action/auto_evaluer/', {'texte': 'Campagne d\'export menée sans retard'})
        entretien.refresh_from_db()
        self.assertEqual((entretien.auto_evaluation, entretien.evaluation), ('Campagne d\'export menée sans retard', ''))
        EntretienCarriere.objects.create(salarie=serge, rang=3, type='ANNUEL', echeance=self.aujourd_hui - timedelta(days=300),
                                         responsable=serge.responsable, statut='ANNULE')
        espace = self.client.get('/rh/mon-espace/')
        for texte in ('Mes entretiens de carrière', 'Mes formations', 'Mes compétences'):
            self.assertContains(espace, texte)
        self.assertEqual(list(espace.context['entretiens']), [entretien])          # l'entretien annulé n'y figure pas

    def test_l_entretien_rappelle_le_precedent_entretien_realise(self):
        awa = EntretienCarriere.objects.get(salarie__nom='Awa Koné', statut='REALISE')
        annule = EntretienCarriere.objects.create(salarie=awa.salarie, rang=awa.rang + 1, type='ANNUEL', statut='ANNULE',
                                                  echeance=ajouter_mois(awa.echeance, 12), responsable=awa.responsable)
        suivant = EntretienCarriere.objects.create(salarie=awa.salarie, rang=awa.rang + 2, type='ANNUEL',
                                                   echeance=ajouter_mois(annule.echeance, 12), responsable=awa.responsable)
        self.connecter('rh')
        self.assertEqual([self.client.get(f'/e/entretiens/{e.pk}/').context['precedent'] for e in (awa, suivant)], [None, awa])

    def test_le_registre_des_entretiens_et_leur_preparation(self):
        EntretienCarriere.objects.filter(salarie__nom='Awa Koné').update(echeance=self.aujourd_hui + timedelta(days=20))   # en avance
        self.connecter('rh')
        registre = self.client.get('/rh/entretiens/')
        self.assertEqual(list(registre.context['a_venir']), [])
        self.assertEqual(sorted(e.salarie.nom for e in registre.context['echus']), ['Ibrahim Sanogo', 'Lassina Ouattara'])
        self.assertEqual([e.salarie.nom for e in registre.context['realises']], ['Awa Koné'])
        _, message = self.poster('/rh/entretiens/', {'operation': 'preparer'})
        self.assertIn('entretien(s) préparé(s)', message)
        self.connecter('collecte')                                       # Awa : son équipe seulement
        self.assertEqual([e.salarie.nom for e in self.client.get('/rh/entretiens/').context['echus']], ['Ibrahim Sanogo'])
        self.assertEqual(self.client.post('/rh/entretiens/', {'operation': 'preparer'}).status_code, 403)

    def test_le_menu_et_le_parametrage_suivent_le_profil(self):
        self.connecter('rh')
        self.assertEqual(self.menu('Recrutement et carrière'), [
            'Bilan du plan de formation', 'Candidatures', 'Demandes de personnel', 'Entretiens de carrière', 'Matrice des compétences',
            'Plan de formation', 'Prises de fonction', 'Registre des entretiens', 'Sessions de formation', 'Suivi des formations',
            'Tableau du recrutement'])
        self.assertEqual(self.codes('/e/etapes-recrutement/', '/e/competences/', '/e/niveaux-competence/'), [200, 200, 200])
        self.connecter('collecte')
        self.assertEqual(self.menu('Recrutement et carrière'), ['Candidatures', 'Demandes de personnel', 'Entretiens de carrière',
                                                                'Matrice des compétences', 'Registre des entretiens'])
        self.assertEqual(self.codes('/e/etapes-recrutement/', '/e/competences/'), [403, 403])
        self.connecter('compta')                                         # elle encadre désormais l'assistante recrutée
        self.assertEqual(self.menu('Recrutement et carrière'), ['Candidatures', 'Demandes de personnel', 'Entretiens de carrière',
                                                                'Matrice des compétences', 'Registre des entretiens'])
        self.connecter('logistique')                                     # sans équipe : ses demandes et ses entretiens
        self.assertEqual(self.menu('Recrutement et carrière'), ['Demandes de personnel', 'Entretiens de carrière'])
        self.connecter('dg')
        self.assertIn('Tableau du recrutement', self.menu('Recrutement et carrière'))
