"""Tests du recrutement (§ 7.5) : demande de personnel (RG-7.6), pipeline des candidatures, décision d'embauche et
période d'essai (RG-7.7), prise de fonction."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from core.models import CentreCout, CentreGestion, ErreurMetier, PieceJointe, Tiers, Usine
from rh import recrutement as r
from rh import services as s
from rh.models import (Candidature, CategoriePro, Contrat, DemandePersonnel, EtapeRecrutement, EvaluationCandidat, Horaire,
                       Poste, PriseDeFonction)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    """Le chef d'atelier, sous la direction, a perdu un opérateur de séchoir et demande son remplacement. Nous sommes le
    lundi 2 mars 2026."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.dg = utilisateur('dg', 'Direction')
        cls.directeur = Tiers.objects.create(type='SALARIE', nom='Directeur', utilisateur=cls.dg)
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef d\'atelier', utilisateur=utilisateur('chef'), responsable=cls.directeur)
        cls.employes, cls.maitrise = (CategoriePro.objects.get(code=c) for c in ('EMPLOYE', 'MAITRISE'))
        cls.operateur = Poste.objects.create(code='OPE', intitule='Opérateur de séchoir', categorie=cls.employes, service='Atelier')
        cls.usine, cls.atelier = Usine.objects.get(code='U01'), CentreCout.objects.get(code='PROD-U01')
        cls.equipe = Horaire.objects.get(code='EQUIPE-A')

    def setUp(self):
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 2))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def demande(self, **champs):
        return DemandePersonnel.objects.create(**{
            'demandeur': self.chef, 'motif': 'REMPLACEMENT', 'poste': self.operateur, 'categorie': self.employes, 'usine': self.usine,
            'centre_cout': self.atelier, 'horaire': self.equipe, 'effectif': 1, 'salaire_mensuel': 200000, 'type_contrat': 'CDI',
            'date_souhaitee': date(2026, 4, 1), 'justification': 'Départ de M. Kouassi', 'profil': 'Opérateur expérimenté', **champs})

    def approuvee(self, **champs):
        demande = self.demande(**champs)
        r.soumettre(demande, self.chef.utilisateur)
        while demande.statut in DemandePersonnel.EN_ATTENTE:
            r.approuver(demande, {'SOUMISE': self.dg, 'VALIDATION_RH': self.rh, 'VALIDATION_DG': self.dg}[demande.statut])
        return demande

    def ouverte(self, **champs):
        demande = self.approuvee(**champs)
        r.ouvrir(demande, self.rh)
        return demande

    def candidature(self, demande=None, nom='Yao Konan', **champs):
        return Candidature.objects.create(**{
            'demande': demande or self.ouverte(), 'nom': nom, 'sexe': 'M', 'date_naissance': date(1997, 6, 14), 'telephone': '07 11 22 33 44',
            'email': 'yao.konan@example.ci', 'localite': 'Bonoua', 'situation_matrimoniale': 'MARIE', 'enfants_a_charge': 2,
            'origine': 'SPONTANEE', 'date_reception': date(2026, 3, 2), **champs})

    def proposee(self, candidature=None, **offre):
        candidature = candidature or self.candidature()
        r.proposer(candidature, self.rh, {'type_contrat': 'CDI', 'salaire': '190000', 'essai_mois': '1',
                                          'date_prise_fonction': '2026-04-01', **offre})
        return candidature


class Demandes(Base):
    """§ 7.5.1 et RG-7.6 — la demande de personnel et son circuit d'approbation."""

    def test_un_remplacement_est_valide_par_la_hierarchie_puis_le_service_rh(self):
        demande = self.demande()
        self.assertEqual((demande.numero, demande.statut, demande.masse_salariale(), demande.intitule_poste()),
                         ('DPE-2026-0001', 'BROUILLON', 2400000, 'Opérateur de séchoir'))
        with self.assertRaises(ErreurMetier):
            r.soumettre(demande, utilisateur('collegue'))               # ni le demandeur, ni le service RH
        r.soumettre(demande, self.chef.utilisateur)
        self.assertEqual((demande.statut, demande.date_soumission), ('SOUMISE', date(2026, 3, 2)))
        for intrus in (self.chef.utilisateur, self.rh):
            with self.assertRaisesMessage(ErreurMetier, 'hiérarchie'):
                r.approuver(demande, intrus)                             # sa hiérarchie d'abord ; jamais soi-même
        self.assertEqual(r.approuver(demande, self.dg), 'Demande DPE-2026-0001 : à valider par le service RH.')
        self.assertEqual((demande.statut, demande.approbateur), ('VALIDATION_RH', self.dg))
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            r.approuver(demande, self.dg)
        r.approuver(demande, self.rh)                                    # 2 400 000 F par an : sous le seuil de la direction
        self.assertEqual((demande.statut, demande.valideur_rh), ('APPROUVEE', self.rh))

    def test_une_creation_de_poste_va_toujours_a_la_direction(self):
        """RG-7.6 — quel que soit son montant ; un remplacement y va au-delà du seuil budgétaire."""
        creation = self.demande(motif='CREATION', poste=None, intitule='Agent de pesée', effectif=1, salaire_mensuel=150000)
        couteux = self.demande(effectif=3, salaire_mensuel=200000)      # 7 200 000 F par an
        for demande in (creation, couteux):
            r.soumettre(demande, self.chef.utilisateur)
            r.approuver(demande, self.dg)
            r.approuver(demande, self.rh)
            self.assertEqual(demande.statut, 'VALIDATION_DG')
            with self.assertRaisesMessage(ErreurMetier, 'direction'):
                r.approuver(demande, self.rh)
            r.approuver(demande, self.dg)
            self.assertEqual((demande.statut, demande.valideur_dg), ('APPROUVEE', self.dg))
        self.assertEqual(creation.intitule_poste(), 'Agent de pesée')

    def test_sans_hierarchie_joignable_la_demande_va_au_service_rh(self):
        demande = self.demande(demandeur=self.directeur)
        r.soumettre(demande, self.dg)
        self.assertEqual(demande.statut, 'VALIDATION_RH')
        r.approuver(demande, self.rh)
        self.assertEqual(demande.statut, 'APPROUVEE')

    def test_le_seuil_de_la_direction_s_entend_montant_compris(self):
        """RG-7.6 — 500 000 F par mois sur douze mois font 6 000 000 F : le seuil lui-même va à la direction."""
        self.assertTrue(r.direction_requise(self.demande(salaire_mensuel=500000)))
        self.assertFalse(r.direction_requise(self.demande(salaire_mensuel=499999)))

    def test_une_demande_incomplete_ou_incoherente_est_ecartee(self):
        for champs, message in (({'effectif': 0}, 'effectif'), ({'salaire_mensuel': 0}, 'salaire'),
                                ({'motif': 'REMPLACEMENT', 'poste': None}, 'poste'),
                                ({'motif': 'CREATION', 'poste': None, 'intitule': ''}, 'intitulé'),
                                ({'type_contrat': 'CDD', 'duree_cdd_mois': None}, 'durée')):
            with self.assertRaisesMessage(ValidationError, message):
                self.demande(**champs).full_clean()
        incomplete = self.demande(effectif=0)
        with self.assertRaisesMessage(ErreurMetier, 'effectif'):
            r.soumettre(incomplete, self.chef.utilisateur)               # elle ne part pas dans le circuit
        incomplete.refresh_from_db()
        self.assertEqual(incomplete.statut, 'BROUILLON')

    def test_une_demande_ne_se_soumet_qu_une_fois_et_seule_une_demande_en_attente_se_decide(self):
        demande = self.demande()
        r.soumettre(demande, self.chef.utilisateur)
        with self.assertRaisesMessage(ErreurMetier, 'déjà été soumise'):
            r.soumettre(demande, self.chef.utilisateur)
        approuvee = self.approuvee()
        for decision in (r.approuver, r.refuser):
            with self.assertRaisesMessage(ErreurMetier, 'n\'attend pas de décision'):
                decision(approuvee, self.rh, {'motif': 'Trop tard'})

    def test_un_refus_se_motive_et_une_demande_s_annule(self):
        demande = self.demande()
        r.soumettre(demande, self.chef.utilisateur)
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            r.refuser(demande, self.dg, {})
        r.refuser(demande, self.dg, {'motif': 'Réorganiser l\'équipe d\'abord'})
        demande.refresh_from_db()
        self.assertEqual((demande.statut, demande.motif_refus), ('REFUSEE', 'Réorganiser l\'équipe d\'abord'))
        with self.assertRaisesMessage(ErreurMetier, 'ne peut plus être annulée'):
            r.annuler(demande, self.chef.utilisateur)
        autre = self.approuvee()
        with self.assertRaises(ErreurMetier):
            r.annuler(autre, utilisateur('collegue'))
        r.annuler(autre, self.chef.utilisateur, {'motif': 'Départ finalement différé'})
        autre.refresh_from_db()
        self.assertEqual((autre.statut, autre.motif_refus), ('ANNULEE', 'Départ finalement différé'))

    def test_l_annulation_clot_les_candidatures_en_cours_mais_plus_apres_un_recrutement(self):
        demande = self.ouverte(effectif=2)
        en_cours, desistee = self.candidature(demande), self.candidature(demande, nom='Awa Traoré')
        r.desister(desistee, self.rh, {'precision': 'A accepté une autre offre'})
        r.annuler(demande, self.rh, {'motif': 'Budget gelé'})
        en_cours.refresh_from_db()
        desistee.refresh_from_db()
        self.assertEqual((en_cours.statut, en_cours.motif_refus, en_cours.motif_precision), ('REFUSEE', 'AUTRE', 'Recrutement annulé'))
        self.assertEqual((desistee.statut, desistee.motif_refus, desistee.motif_precision), ('DESISTEMENT', '', 'A accepté une autre offre'))
        pourvue_en_partie = self.ouverte(effectif=2)
        r.recruter(self.proposee(self.candidature(pourvue_en_partie)), self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'déjà recruté'):
            r.annuler(pourvue_en_partie, self.rh)

    def test_aucune_candidature_sans_demande_approuvee_et_ouverte(self):
        """RG-7.6 — l'offre n'est publiée, et les candidatures examinées, que sur une demande approuvée."""
        demande = self.demande()
        with self.assertRaisesMessage(ErreurMetier, 'approuvée'):
            r.ouvrir(demande, self.rh)
        r.soumettre(demande, self.chef.utilisateur)
        with self.assertRaisesMessage(ValidationError, 'ouvert'):
            self.candidature(demande).full_clean()
        r.approuver(demande, self.dg)
        r.approuver(demande, self.rh)
        with self.assertRaises(ErreurMetier):
            r.ouvrir(demande, self.chef.utilisateur)                     # l'ouverture revient au service RH
        r.ouvrir(demande, self.rh)
        self.assertEqual((demande.statut, demande.ouverte_le), ('OUVERTE', date(2026, 3, 2)))
        self.candidature(demande).full_clean()

    def test_une_creation_de_poste_s_ouvre_sur_le_poste_cree_au_parametrage(self):
        demande = self.approuvee(motif='CREATION', poste=None, intitule='Agent de pesée', categorie=self.employes)
        with self.assertRaisesMessage(ErreurMetier, 'poste'):
            r.ouvrir(demande, self.rh)
        pesee = Poste.objects.create(code='PESEE', intitule='Agent de pesée', categorie=self.maitrise)
        with self.assertRaisesMessage(ErreurMetier, 'catégorie'):
            r.ouvrir(demande, self.rh, {'poste': pesee.pk})             # pas celle que la direction a approuvée
        Poste.objects.filter(pk=pesee.pk).update(categorie=self.employes, actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'Choisissez le poste'):
            r.ouvrir(demande, self.rh, {'poste': pesee.pk})             # un poste retiré du paramétrage ne s'ouvre plus
        Poste.objects.filter(pk=pesee.pk).update(actif=True)
        r.ouvrir(demande, self.rh, {'poste': pesee.pk})
        self.assertEqual((demande.statut, demande.poste), ('OUVERTE', pesee))


class Pipeline(Base):
    """§ 7.5.2 — les candidatures progressent par étapes paramétrables jusqu'à la décision."""

    def test_la_candidature_suit_les_etapes_dans_leur_ordre(self):
        c = self.candidature()
        self.assertEqual((c.numero, c.etape.libelle, c.statut), ('CAN-2026-0001', 'Nouvelle candidature', 'EN_COURS'))
        with self.assertRaisesMessage(ErreurMetier, 'service RH'):
            r.avancer(c, self.chef.utilisateur)                          # le pipeline est tenu par le service RH
        EtapeRecrutement.objects.filter(libelle='Test ou mise en situation').update(actif=False)    # pas d'épreuve pour ce poste
        etapes = []
        for _ in range(2):
            r.avancer(c, self.rh)
            etapes.append(c.etape.libelle)
        self.assertEqual(etapes, ['Présélection', 'Entretien'])
        with self.assertRaisesMessage(ErreurMetier, 'proposition'):
            r.avancer(c, self.rh)                                        # la proposition se fait avec ses conditions

    def test_une_candidature_recue_entre_a_la_premiere_etape_active(self):
        EtapeRecrutement.objects.filter(libelle='Nouvelle candidature').update(actif=False)
        self.assertEqual(self.candidature().etape.libelle, 'Présélection')

    def test_une_seule_etape_porte_la_proposition(self):
        proposition = EtapeRecrutement.objects.get(proposition=True)
        proposition.full_clean()                                         # elle ne se compte pas elle-même
        entretien = EtapeRecrutement.objects.get(libelle='Entretien')
        entretien.full_clean()
        entretien.proposition = True
        with self.assertRaisesMessage(ValidationError, 'Une seule étape'):
            entretien.full_clean()

    def test_les_evaluateurs_notent_et_motivent_leur_avis(self):
        c = self.candidature()
        for evaluateur, note in (('Chef d\'atelier', 14), ('Service RH', 16)):
            EvaluationCandidat.objects.create(candidature=c, date=date(2026, 3, 5), type='PHYSIQUE', evaluateur=evaluateur,
                                              note=note, avis='Bonne connaissance des séchoirs')
        self.assertEqual(c.note_moyenne(), 15)
        with self.assertRaises(ValidationError):
            EvaluationCandidat(candidature=c, date=date(2026, 3, 5), type='PHYSIQUE', evaluateur='X', note=21, avis='?').full_clean()

    def test_un_refus_ou_un_desistement_se_motive_et_clot_la_candidature(self):
        c, autre = self.candidature(), self.candidature(nom='Awa Traoré')
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            r.refuser_candidature(c, self.rh, {})
        r.refuser_candidature(c, self.rh, {'motif': 'EXPERIENCE', 'precision': 'Aucune expérience des séchoirs'})
        c.refresh_from_db()
        self.assertEqual((c.statut, c.motif_refus, c.etape.libelle), ('REFUSEE', 'EXPERIENCE', 'Nouvelle candidature'))
        for apres in (r.avancer, r.refuser_candidature):
            with self.assertRaises(ErreurMetier):
                apres(c, self.rh, {'motif': 'AUTRE'})
        r.desister(autre, self.rh, {'precision': 'A accepté une autre offre'})
        autre.refresh_from_db()
        self.assertEqual((autre.statut, autre.motif_precision), ('DESISTEMENT', 'A accepté une autre offre'))


class Embauche(Base):
    """§ 7.5.3 et 7.5.4 — la proposition, la décision d'embauche (RG-7.7) et la prise de fonction."""

    def test_la_proposition_respecte_la_periode_d_essai_de_la_categorie(self):
        """RG-7.7 — un mois pour un employé ; renouvelable une fois, mais la durée initiale ne dépasse pas le barème."""
        c = self.candidature()
        for offre, message in (({'essai_mois': '2'}, '1 mois'), ({'salaire': '0'}, 'salaire'),
                               ({'type_contrat': 'CDD'}, 'terme'), ({'date_prise_fonction': ''}, 'prise de fonction')):
            with self.assertRaisesMessage(ErreurMetier, message):
                self.proposee(c, **offre)
        self.proposee(c)
        self.assertEqual((c.etape.libelle, c.type_contrat, c.mode_remuneration, c.salaire_propose, c.essai_mois, c.date_prise_fonction),
                         ('Proposition', 'CDI', 'MENSUEL', 190000, 1, date(2026, 4, 1)))
        with self.assertRaisesMessage(ErreurMetier, 'mensuelle ou horaire'):
            self.proposee(c, mode='JOURNALIER')
        self.proposee(c, mode='HORAIRE', salaire='1100')                 # un opérateur payé à l'heure
        r.recruter(c, self.rh)
        contrat = Contrat.objects.get(salarie=c.salarie)
        self.assertEqual((contrat.mode_remuneration, contrat.salaire_base), ('HORAIRE', 1100))

    def test_la_proposition_precise_le_contrat_et_suppose_une_etape_de_proposition(self):
        c = self.candidature()
        with self.assertRaisesMessage(ErreurMetier, 'type de contrat'):
            self.proposee(c, type_contrat='')
        with self.assertRaisesMessage(ErreurMetier, 'terme du contrat suit'):
            self.proposee(c, type_contrat='CDD', date_fin='2026-04-01')   # le jour même de la prise de fonction
        EtapeRecrutement.objects.filter(proposition=True).update(proposition=False)
        with self.assertRaisesMessage(ErreurMetier, 'Aucune étape de proposition'):
            self.proposee(c)
        c.refresh_from_db()
        self.assertEqual((c.etape.libelle, c.salaire_propose), ('Nouvelle candidature', None))

    def test_l_embauche_suppose_une_offre_chiffree(self):
        """Le paramétrage a fait de l'étape où se trouve la candidature l'étape de proposition : sans offre chiffrée, on
        n'embauche pas."""
        c = self.candidature()
        r.avancer(c, self.rh)
        EtapeRecrutement.objects.filter(proposition=True).update(proposition=False)
        EtapeRecrutement.objects.filter(pk=c.etape_id).update(proposition=True)
        c.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'proposition d\'embauche'):
            r.recruter(c, self.rh)
        self.assertFalse(Tiers.objects.filter(nom='Yao Konan').exists())

    def test_une_demande_pourvue_entre_temps_ne_recrute_plus(self):
        """Deux recruteurs traitent le dernier poste en même temps : la candidature lue avant que l'autre embauche ne passe
        plus."""
        demande = self.ouverte()
        premiere, seconde = (self.proposee(self.candidature(demande, nom=n)) for n in ('Yao Konan', 'Awa Traoré'))
        lue_avant = Candidature.objects.get(pk=seconde.pk)
        r.recruter(premiere, self.rh)
        with self.assertRaisesMessage(ErreurMetier, 'plus de poste à pourvoir'):
            r.recruter(lue_avant, self.rh)
        self.assertEqual(Tiers.objects.filter(nom='Awa Traoré').count(), 0)

    def test_le_candidat_retenu_devient_collaborateur_sans_ressaisie(self):
        c = self.proposee()
        with self.assertRaises(ErreurMetier):
            r.recruter(c, self.chef.utilisateur)                         # l'embauche revient au service RH
        r.recruter(c, self.rh, {'badge': 'B-0103'})
        c.refresh_from_db()
        fiche, contrat = c.salarie, Contrat.objects.get(salarie=c.salarie)
        self.assertEqual((fiche.type, fiche.nom, fiche.sexe, fiche.date_naissance, fiche.telephone, fiche.situation_matrimoniale,
                          fiche.enfants_a_charge, fiche.responsable, fiche.badge, fiche.code[:4]),
                         ('SALARIE', 'Yao Konan', 'M', date(1997, 6, 14), '07 11 22 33 44', 'MARIE', 2, self.chef, 'B-0103', 'MAT-'))
        self.assertEqual((contrat.statut, contrat.type, contrat.date_debut, contrat.poste, contrat.usine, contrat.centre_cout,
                          contrat.horaire, contrat.salaire_base, contrat.fin_essai),
                         ('BROUILLON', 'CDI', date(2026, 4, 1), self.operateur, self.usine, self.atelier, self.equipe, 190000,
                          date(2026, 4, 30)))
        prise = c.prise_de_fonction
        self.assertEqual((c.statut, prise.salarie, prise.contrat, prise.echeance_cnps(), c.demande.statut),
                         ('RECRUTEE', fiche, contrat, date(2026, 4, 9), 'POURVUE'))
        with self.assertRaises(ErreurMetier):
            r.recruter(c, self.rh)                                       # une seule fois

    def test_un_cdd_porte_son_terme_et_la_demande_se_pourvoit_poste_par_poste(self):
        demande = self.ouverte(effectif=2, type_contrat='CDD', duree_cdd_mois=6)
        premiere, seconde, troisieme = (self.candidature(demande, nom=n) for n in ('Yao Konan', 'Awa Traoré', 'Ali Diallo'))
        self.proposee(premiere, type_contrat='CDD', date_fin='2026-09-30')
        r.recruter(premiere, self.rh)
        self.assertEqual((Contrat.objects.get(salarie=premiere.salarie).date_fin, demande.statut, demande.a_pourvoir()),
                         (date(2026, 9, 30), 'OUVERTE', 1))
        self.proposee(seconde, type_contrat='CDD', date_fin='2026-09-30')
        r.recruter(seconde, self.rh)
        demande.refresh_from_db()
        troisieme.refresh_from_db()
        self.assertEqual((demande.statut, demande.pourvue_le, troisieme.statut, troisieme.motif_refus),
                         ('POURVUE', date(2026, 3, 2), 'REFUSEE', 'POSTE_POURVU'))    # les autres candidats en sont avertis

    def test_la_prise_de_fonction_reste_incomplete_sans_certificat_d_aptitude(self):
        """RG-7.7 — la visite médicale d'embauche a lieu avant la fin de la période d'essai ; sans certificat d'aptitude
        au dossier, la prise de fonction reste incomplète. La déclaration CNPS est due dans les huit jours."""
        c = self.proposee()
        r.recruter(c, self.rh, {'badge': 'B-0103'})
        prise = PriseDeFonction.objects.get()
        self.assertEqual(prise.manquants(), ['Contrat en vigueur', 'Déclaration CNPS', 'Visite médicale d\'embauche',
                                             'Certificat d\'aptitude', 'Référent d\'intégration'])
        s.activer_contrat(prise.contrat, self.rh)
        prise.declaration_cnps, prise.visite_medicale, prise.referent = date(2026, 4, 3), date(2026, 4, 10), self.chef
        prise.save()
        PieceJointe.objects.create(objet_type=prise._meta.label, objet_id=prise.pk, fichier='pieces/identite.pdf',
                                   libelle='Copie de la pièce d\'identité', type_piece='AUTRE')         # pas un certificat
        self.assertEqual((prise.manquants(), prise.complete()), (['Certificat d\'aptitude'], False))
        PieceJointe.objects.create(objet_type=prise._meta.label, objet_id=prise.pk, fichier='pieces/certificat.pdf',
                                   libelle='Certificat d\'aptitude', type_piece='CERTIFICAT')
        self.assertEqual((prise.manquants(), prise.complete()), ([], True))
        prise.visite_medicale = date(2026, 5, 2)                         # après la fin de l'essai, le 30 avril
        with self.assertRaisesMessage(ValidationError, 'période d\'essai'):
            prise.full_clean()

    def test_les_alertes_de_la_prise_de_fonction(self):
        c = self.proposee()
        r.recruter(c, self.rh)
        prise = PriseDeFonction.objects.get()
        alertes = lambda jour: (self.horloge.configure_mock(return_value=jour), prise.alertes())[1]      # noqa: E731
        self.assertEqual(alertes(date(2026, 4, 9)), [])
        self.assertEqual(alertes(date(2026, 4, 10)), ['Déclaration CNPS en retard (due le 09/04/2026)'])
        self.assertEqual(alertes(date(2026, 4, 22)), ['Déclaration CNPS en retard (due le 09/04/2026)'])
        self.assertEqual(alertes(date(2026, 4, 23)), ['Déclaration CNPS en retard (due le 09/04/2026)',    # sept jours avant
                                                      'Visite médicale à passer avant la fin de l\'essai, le 30/04/2026'])
        prise.declaration_cnps = date(2026, 4, 10)
        prise.save()
        self.assertEqual(alertes(date(2026, 4, 30)), ['Visite médicale à passer avant la fin de l\'essai, le 30/04/2026'])
        self.assertEqual(alertes(date(2026, 5, 1)), ['Visite médicale non passée : la période d\'essai a pris fin le 30/04/2026'])
        prise.visite_medicale = date(2026, 4, 28)
        prise.save()
        self.assertEqual(alertes(date(2026, 5, 1)), [])

    def test_sans_periode_d_essai_la_visite_reste_a_faire_sans_alerte_d_echeance(self):
        c = self.proposee(essai_mois='0')
        r.recruter(c, self.rh)
        prise = PriseDeFonction.objects.get()
        prise.declaration_cnps = date(2026, 4, 3)
        prise.save()
        self.horloge.return_value = date(2026, 6, 1)
        self.assertEqual((prise.contrat.fin_essai, prise.alertes()), (None, []))
        self.assertIn('Visite médicale d\'embauche', prise.manquants())         # elle reste à faire


class Etats(Base):
    """§ 7.5.6 — demandes en cours, pipeline par poste et par étape, délai de recrutement, embauches et essais."""

    def test_le_pipeline_par_poste_et_par_etape(self):
        demande = self.ouverte(effectif=2)
        avancee = self.candidature(demande, nom='Awa Traoré')
        r.avancer(avancee, self.rh)
        self.candidature(demande)
        r.refuser_candidature(self.candidature(demande, nom='Ali Diallo'), self.rh, {'motif': 'PROFIL'})
        ligne, = r.pipeline()
        self.assertEqual((ligne['demande'], [n for _, n in ligne['etapes']], ligne['recrutees'], ligne['refusees']),
                         (demande, [1, 1, 0, 0, 0], 0, 1))
        self.assertEqual(r.demandes_par_statut(), {'BROUILLON': 0, 'EN_ATTENTE': 0, 'APPROUVEE': 0, 'OUVERTE': 1})
        EtapeRecrutement.objects.filter(libelle='Test ou mise en situation').update(actif=False)
        ligne, = r.pipeline()                                            # une étape retirée du paramétrage disparaît
        self.assertEqual([e.libelle for e, _ in ligne['etapes']], ['Nouvelle candidature', 'Présélection', 'Entretien', 'Proposition'])

    def test_le_delai_moyen_de_la_demande_a_la_prise_de_fonction(self):
        c = self.proposee(date_prise_fonction='2026-04-01')              # demande déposée le 2 mars : 30 jours
        r.recruter(c, self.rh)
        self.horloge.return_value = date(2026, 3, 12)
        autre = self.proposee(self.candidature(self.ouverte(), nom='Awa Traoré'), date_prise_fonction='2026-05-01')   # 50 jours
        r.recruter(autre, self.rh)
        self.assertEqual(r.delai_moyen(), 40)

    def test_le_registre_des_embauches_et_les_essais_en_cours(self):
        c = self.proposee()
        r.recruter(c, self.rh)
        s.activer_contrat(Contrat.objects.get(salarie=c.salarie), self.rh)
        self.horloge.return_value = date(2026, 4, 20)
        embauche, = r.registre_des_embauches()
        essai, = r.essais_en_cours()
        self.assertEqual((embauche['prise'].salarie, embauche['complete']), (c.salarie, False))
        self.assertEqual((essai['contrat'].salarie, essai['fin'], essai['jours_restants'], essai['visite']), (c.salarie, date(2026, 4, 30), 10, False))
        self.horloge.return_value = date(2026, 5, 1)
        self.assertEqual(r.essais_en_cours(), [])

    def test_l_essai_de_chacun_avec_sa_propre_visite_medicale(self):
        """Seuls les contrats en vigueur comptent ; la visite est faite quand elle est datée et le certificat versé."""
        yao, awa = self.proposee(), self.proposee(self.candidature(nom='Awa Traoré'))
        for c in (yao, awa):
            r.recruter(c, self.rh)
        self.assertEqual(r.essais_en_cours(), [])                       # contrats pas encore en vigueur
        certificat = lambda prise: PieceJointe.objects.create(                                          # noqa: E731
            objet_type=prise._meta.label, objet_id=prise.pk, fichier='pieces/certificat.pdf', libelle='Certificat d\'aptitude',
            type_piece='CERTIFICAT')
        for c in (yao, awa):
            c.refresh_from_db()
            s.activer_contrat(c.prise_de_fonction.contrat, self.rh)
        certificat(yao.prise_de_fonction)                               # versé, mais la visite n'est pas datée
        prise = awa.prise_de_fonction
        prise.visite_medicale = date(2026, 4, 10)
        prise.save()
        certificat(prise)
        self.horloge.return_value = date(2026, 4, 20)
        self.assertEqual(sorted((e['contrat'].salarie.nom, e['visite']) for e in r.essais_en_cours()),
                         [('Awa Traoré', True), ('Yao Konan', False)])

    def test_les_taches_d_accueil_suivent_le_circuit(self):
        taches = lambda u: {libelle: n for libelle, n, _ in r.taches(u) if n}            # noqa: E731
        soumise = self.demande()
        r.soumettre(soumise, self.chef.utilisateur)
        self.assertEqual((taches(self.dg), taches(self.rh)), ({'Demandes de personnel à valider': 1}, {}))
        r.approuver(soumise, self.dg)
        self.assertEqual(taches(self.rh), {'Demandes de personnel à valider': 1})
        r.approuver(soumise, self.rh)
        self.assertEqual(taches(self.rh), {'Postes approuvés à ouvrir': 1})
        r.ouvrir(soumise, self.rh)
        c = self.proposee(self.candidature(soumise))
        r.recruter(c, self.rh)
        self.horloge.return_value = date(2026, 4, 9)                     # la déclaration est due ce jour : pas encore en retard
        self.assertEqual(taches(self.rh), {'Prises de fonction incomplètes': 1})
        self.horloge.return_value = date(2026, 4, 10)
        self.assertEqual(taches(self.rh), {'Prises de fonction incomplètes': 1, 'Déclarations CNPS d\'embauche en retard': 1})
