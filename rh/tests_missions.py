"""Tests des missions (§ 7.4) : ordre, barème, avance, décompte et régularisation (RG-7.5)."""
from datetime import date, datetime, time
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import (CentreCout, CentreGestion, CompteTresorerie, EcritureAnalytique, ErreurMetier, LigneEcriture,
                         MouvementTresorerie, Parametre, Tiers, ZoneCollecte, param)
from frais import services as fs
from frais.models import CategorieFrais, DepenseFrais, NoteFrais
from rh import missions as m
from rh import paie
from rh import services as s
from rh.models import (BaremeMission, CategoriePro, Contrat, ElementPaie, FeuillePointage, Horaire, OrdreMission, PeriodePaie, Poste,
                       RubriquePaie, StructurePaie)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    """Awa, agent de maîtrise à la collecte, part trois jours en tournée (du mardi 10 au jeudi 12 mars 2026) : per diem de
    15 000 F et hébergement de 20 000 F la nuit pour sa catégorie, 10 000 F de transport — 95 000 F d'indemnités prévues.
    Son responsable est le chef de collecte ; nous sommes le lundi 2 mars."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.rh = utilisateur('rh')
        CentreGestion.objects.get(code='RH').utilisateurs.add(cls.rh)
        cls.dg, cls.comptable = utilisateur('dg', 'Direction'), utilisateur('compta', 'Comptabilité')
        maitrise, employes = (CategoriePro.objects.get(code=c) for c in ('MAITRISE', 'EMPLOYE'))
        cls.collecte = CentreCout.objects.get(code='COLLECTE')
        cls.aboisso = ZoneCollecte.objects.create(code='ABOISSO', libelle='Bassin d\'Aboisso')
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef de collecte', utilisateur=utilisateur('chef'))
        cls.awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné', utilisateur=utilisateur('awa'), responsable=cls.chef)
        cls.koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao', utilisateur=utilisateur('koffi'), responsable=cls.chef)
        for salarie, code, categorie, salaire, horaire in ((cls.awa, 'RESP', maitrise, 650000, None),
                                                           (cls.koffi, 'OPE', employes, 180000, Horaire.objects.get(code='JOURNEE'))):
            poste = Poste.objects.create(code=code, intitule=code, categorie=categorie)
            s.activer_contrat(Contrat.objects.create(salarie=salarie, type='CDI', date_debut=date(2022, 1, 3), poste=poste,
                                                     horaire=horaire, salaire_base=salaire, centre_cout=cls.collecte, zone=cls.aboisso))
        BaremeMission.objects.bulk_create([
            BaremeMission(destination='NATIONAL', duree_min=1, per_diem=10000, hebergement=15000),
            BaremeMission(categorie=maitrise, destination='NATIONAL', duree_min=1, per_diem=15000, hebergement=20000),
            BaremeMission(categorie=maitrise, destination='NATIONAL', duree_min=5, per_diem=12000, hebergement=20000),
            BaremeMission(categorie=CategoriePro.objects.get(code='CADRE_SUP'), destination='NATIONAL', duree_min=2, per_diem=30000,
                          hebergement=50000)])
        cls.caisse = CompteTresorerie.objects.get(code='CAISSE')

    def setUp(self):
        horloge = mock.patch.object(s, 'aujourd_hui', return_value=date(2026, 3, 2))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def mission(self, missionnaire=None, debut=date(2026, 3, 10), fin=date(2026, 3, 12), **champs):
        return OrdreMission.objects.create(**{
            'missionnaire': missionnaire or self.awa, 'objet': 'Tournée de collecte', 'destination': 'Aboisso',
            'zone_destination': 'NATIONAL', 'date_debut': debut, 'date_fin': fin, 'transport': 'VEHICULE_SERVICE',
            'frais_transport': 10000, 'avance_demandee': 80000, 'centre_cout': self.collecte, 'zone': self.aboisso, **champs})

    def approuvee(self, missionnaire=None, **champs):
        mission = self.mission(missionnaire, **champs)
        m.soumettre(mission, mission.missionnaire.utilisateur)
        m.approuver(mission, self.chef.utilisateur)
        return mission

    def avancee(self, missionnaire=None, **champs):
        mission = self.approuvee(missionnaire, **champs)
        m.verser_avance(mission, self.comptable, {'compte_tresorerie': self.caisse.pk, 'date': '2026-03-09'})
        return mission

    def compte_avances(self, salarie=None):
        """Solde du compte « avances sur missions » du salarié : débiteur tant que l'avance n'est pas régularisée."""
        lignes = LigneEcriture.objects.filter(tiers=salarie or self.awa, compte__numero='4211')
        return sum((l.debit - l.credit for l in lignes), D(0))

    def lettrage_des_avances(self, salarie=None):
        """(lignes du compte d'avances, lignes lettrées, codes de lettrage distincts)."""
        lignes = LigneEcriture.objects.filter(tiers=salarie or self.awa, compte__numero='4211')
        lettrees = lignes.exclude(lettrage='')
        return lignes.count(), lettrees.count(), lettrees.values('lettrage').distinct().count()


class Ordres(Base):
    """§ 7.4.1 et 7.4.2 — l'ordre de mission et le barème des indemnités."""

    def test_le_bareme_depend_de_la_categorie_de_la_destination_et_de_la_duree(self):
        jour = date(2026, 3, 10)
        self.assertEqual([m.bareme_pour(salarie, zone, jours, jour) for salarie, zone, jours in (
            (self.awa, 'NATIONAL', 3), (self.koffi, 'NATIONAL', 3), (self.awa, 'NATIONAL', 5), (self.awa, 'INTERNATIONAL', 3))],
            [(15000, 20000), (10000, 15000), (12000, 20000), (0, 0)])   # sa catégorie d'abord, puis le barème commun
        # La ligne des cadres, plus précise sur la durée, ne vaut que pour eux : Koffi relève du barème commun.

    def test_l_ordre_de_mission_est_demande_puis_approuve_par_la_hierarchie(self):
        mission = self.mission()
        self.assertEqual((mission.numero, mission.statut, mission.jours(), mission.nuits()), ('ODM-2026-0001', 'BROUILLON', 3, 2))
        with self.assertRaises(ErreurMetier):
            m.soumettre(mission, self.koffi.utilisateur)                 # chacun demande ses propres missions
        excessive = self.mission(avance_demandee=100000)
        with self.assertRaisesMessage(ErreurMetier, 'avance'):
            m.soumettre(excessive, self.awa.utilisateur)                 # l'avance ne dépasse pas les indemnités prévues
        m.soumettre(mission, self.awa.utilisateur)
        self.assertEqual((mission.statut, mission.per_diem, mission.hebergement, mission.indemnites_prevues()),
                         ('SOUMIS', 15000, 20000, 95000))                # 3 × 15 000 + 2 × 20 000 + 10 000 de transport
        with self.assertRaisesMessage(ErreurMetier, 'déjà été soumis'):
            m.soumettre(mission, self.awa.utilisateur)
        for intrus in (self.awa.utilisateur, self.rh, self.comptable):
            with self.assertRaises(ErreurMetier):
                m.approuver(mission, intrus)
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            m.refuser(mission, self.chef.utilisateur, {})
        for intrus in (self.awa.utilisateur, self.rh):
            with self.assertRaisesMessage(ErreurMetier, 'responsable hiérarchique'):
                m.refuser(mission, intrus, {'motif': 'Non'})
        m.approuver(mission, self.chef.utilisateur)
        self.assertEqual((mission.statut, mission.approbateur), ('APPROUVE', self.chef.utilisateur))
        for deja in (m.approuver, m.refuser):
            with self.assertRaisesMessage(ErreurMetier, 'n\'attend pas'):
                deja(mission, self.chef.utilisateur, {'motif': 'Trop tard'})                 # déjà approuvé
        # Un refus est motivé ; le service RH saisit pour un salarié sans compte.
        autre = self.mission(debut=date(2026, 4, 7), fin=date(2026, 4, 8), avance_demandee=50000)
        m.soumettre(autre, self.rh)
        m.refuser(autre, self.chef.utilisateur, {'motif': 'Tournée reportée après la campagne'})
        autre = OrdreMission.objects.get(pk=autre.pk)                    # tel qu'il est enregistré
        self.assertEqual((autre.statut, autre.motif_refus, autre.saisie_par), ('REFUSE', 'Tournée reportée après la campagne', self.rh))

    def test_une_mission_incoherente_est_ecartee(self):
        with self.assertRaises(ValidationError):
            self.mission(debut=date(2026, 3, 12), fin=date(2026, 3, 10)).full_clean()
        with self.assertRaises(ValidationError):
            self.mission(avance_demandee=-1).full_clean()
        with self.assertRaisesMessage(ErreurMetier, 'précéder le départ'):
            m.soumettre(self.mission(debut=date(2026, 3, 12), fin=date(2026, 3, 10), avance_demandee=0), self.awa.utilisateur)
        sans_contrat = self.mission(debut=date(2021, 5, 3), fin=date(2021, 5, 4))
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            m.soumettre(sans_contrat, self.awa.utilisateur)              # pas encore embauchée

    def test_une_mission_s_annule_tant_que_l_avance_n_est_pas_versee(self):
        mission = self.approuvee()
        with self.assertRaises(ErreurMetier):
            m.annuler(mission, self.koffi.utilisateur)
        m.annuler(mission, self.awa.utilisateur)
        self.assertEqual(mission.statut, 'ANNULE')
        payee = self.avancee(debut=date(2026, 3, 17), fin=date(2026, 3, 19))
        with self.assertRaisesMessage(ErreurMetier, 'avance'):
            m.annuler(payee, self.rh)                                    # l'avance versée se régularise par un décompte
        self.horloge.return_value = date(2026, 3, 20)
        m.decompter(payee, self.comptable, {})
        with self.assertRaisesMessage(ErreurMetier, 'ne peut plus être annulé'):
            m.annuler(payee, self.comptable, {'compte_tresorerie': self.caisse.pk})
        sans_avance = self.approuvee(debut=date(2026, 3, 24), fin=date(2026, 3, 24), avance_demandee=0)
        with self.assertRaisesMessage(ErreurMetier, 'Aucune avance'):
            m.verser_avance(sans_avance, self.comptable, {'compte_tresorerie': self.caisse.pk})

    def test_une_mission_ne_chevauche_ni_une_autre_mission_ni_une_absence(self):
        from rh.models import DemandeAbsence, TypeAbsence
        self.approuvee()                                                 # du 10 au 12 mars
        with self.assertRaisesMessage(ErreurMetier, 'déjà en mission'):
            m.soumettre(self.mission(debut=date(2026, 3, 12), fin=date(2026, 3, 13), avance_demandee=0), self.awa.utilisateur)
        m.soumettre(self.mission(debut=date(2026, 3, 13), fin=date(2026, 3, 13), avance_demandee=0), self.awa.utilisateur)
        m.soumettre(self.mission(self.koffi, avance_demandee=0), self.koffi.utilisateur)             # un autre salarié, mêmes dates

        def absence(debut, fin):
            return DemandeAbsence.objects.create(salarie=self.awa, type_absence=TypeAbsence.objects.get(code='EVT-PERSONNEL'),
                                                 date_debut=debut, date_fin=fin)
        s.soumettre_demande(absence(date(2026, 4, 6), date(2026, 4, 10)))
        with self.assertRaisesMessage(ErreurMetier, 'absence'):
            m.soumettre(self.mission(debut=date(2026, 4, 10), fin=date(2026, 4, 11), avance_demandee=0), self.awa.utilisateur)
        m.soumettre(self.mission(debut=date(2026, 4, 11), fin=date(2026, 4, 12), avance_demandee=0), self.awa.utilisateur)
        refusee = absence(date(2026, 4, 20), date(2026, 4, 21))
        s.soumettre_demande(refusee)
        s.refuser_demande(refusee, None, {'motif': 'Période chargée'})
        m.soumettre(self.mission(debut=date(2026, 4, 20), fin=date(2026, 4, 21), avance_demandee=0), self.awa.utilisateur)
        # Et réciproquement : on ne pose pas de congé sur les jours d'une mission.
        with self.assertRaisesMessage(ErreurMetier, 'mission'):
            s.soumettre_demande(absence(date(2026, 3, 9), date(2026, 3, 10)))
        s.soumettre_demande(absence(date(2026, 3, 16), date(2026, 3, 17)))

    def test_une_note_de_frais_ne_se_rattache_qu_a_la_mission_en_cours_de_son_collaborateur(self):
        mission = self.approuvee()

        def note(collaborateur=None, **champs):
            return NoteFrais(collaborateur=collaborateur or self.awa, date=date(2026, 3, 2), objet='Carburant', **champs)
        note(mission=mission).full_clean()
        note().full_clean()                                              # une note ordinaire, sans mission
        for refusee in (note(self.koffi, mission=mission),               # la mission d'un autre
                        note(mission=self.mission(debut=date(2026, 5, 4), fin=date(2026, 5, 5)))):       # pas encore approuvée
            with self.assertRaises(ValidationError) as erreur:
                refusee.full_clean()
            self.assertIn('mission', erreur.exception.message_dict)
        # Annulée, la mission rend ses notes au circuit ordinaire de remboursement.
        rattachee = note(mission=mission)
        rattachee.save()
        m.annuler(mission, self.awa.utilisateur)
        rattachee.refresh_from_db()
        self.assertEqual((mission.statut, rattachee.mission), ('ANNULE', None))
        with self.assertRaises(ValidationError):
            note(mission=mission).full_clean()

    def test_une_mission_annulee_apres_le_versement_de_l_avance_la_fait_rembourser(self):
        mission = self.avancee()                                         # 80 000 F versés le 9 mars
        with self.assertRaisesMessage(ErreurMetier, 'comptabilité'):
            m.annuler(mission, self.awa.utilisateur)                     # il y a de l'argent à reprendre
        with self.assertRaisesMessage(ErreurMetier, 'compte'):
            m.annuler(mission, self.comptable, {})
        self.assertIn('80\u202f000 FCFA d\'avance remboursés par CAISSE',
                      m.annuler(mission, self.comptable, {'compte_tresorerie': self.caisse.pk, 'date': '2026-03-09'}))
        remboursement = MouvementTresorerie.objects.filter(reference=mission.numero).order_by('id').last()
        self.assertEqual((mission.statut, mission.solde(), self.compte_avances(), remboursement.montant, remboursement.date),
                         ('ANNULE', 0, 0, 80000, date(2026, 3, 9)))
        self.assertEqual(self.lettrage_des_avances(), (2, 2, 1))
        self.assertEqual(m.suivi_des_avances(), [])


class Avances(Base):
    """§ 7.4.3 et RG-7.5 — l'avance au compte de tiers, le décompte au retour, la régularisation avant clôture."""

    def test_l_avance_est_portee_au_compte_d_avances_sur_missions(self):
        mission = self.mission()
        versement = {'compte_tresorerie': self.caisse.pk, 'date': '2026-03-09'}
        with self.assertRaisesMessage(ErreurMetier, 'approuvé'):
            m.verser_avance(mission, self.comptable, versement)          # pas d'avance sans ordre approuvé
        m.soumettre(mission, self.awa.utilisateur)
        m.approuver(mission, self.chef.utilisateur)
        with self.assertRaises(ErreurMetier):
            m.verser_avance(mission, self.rh, versement)                 # le décaissement revient à la comptabilité
        with self.assertRaisesMessage(ErreurMetier, 'avance demandée'):
            m.verser_avance(mission, self.comptable, {**versement, 'montant': '90000'})
        with self.assertRaisesMessage(ErreurMetier, 'compte'):
            m.verser_avance(mission, self.comptable, {'date': '2026-03-09'})
        mobile = CompteTresorerie.objects.get(code='MOMO')
        CompteTresorerie.objects.filter(pk=mobile.pk).update(actif=False)
        for refuse in (mobile, CompteTresorerie.objects.get(code='BQ-USD')):
            with self.assertRaisesMessage(ErreurMetier, 'en XOF qui verse l\'avance'):
                m.verser_avance(mission, self.comptable, {**versement, 'compte_tresorerie': refuse.pk})
        m.verser_avance(mission, self.comptable, versement)
        ligne = LigneEcriture.objects.get(tiers=self.awa, compte__numero='4211')
        mouvement = MouvementTresorerie.objects.get(reference=mission.numero)
        self.assertEqual((ligne.debit, ligne.ecriture.piece, ligne.ecriture.date, mission.avance_versee, mission.solde(),
                          mouvement.montant, mouvement.compte_tresorerie),
                         (80000, mission.numero, date(2026, 3, 9), 80000, 80000, -80000, self.caisse))
        with self.assertRaises(ErreurMetier):
            m.verser_avance(mission, self.comptable, versement)          # une seule avance par mission

    def test_le_decompte_compare_l_avance_aux_indemnites_et_aux_frais_justifies(self):
        """Avance de 80 000 F ; au retour : 95 000 F d'indemnités et 20 000 F de carburant sur note de frais. Il reste
        35 000 F à verser à Awa."""
        param('NDF_PIECES_OBLIGATOIRES')
        Parametre.objects.filter(cle='NDF_PIECES_OBLIGATOIRES').update(valeur='0')
        mission = self.avancee()
        note = NoteFrais.objects.create(collaborateur=self.awa, date=date(2026, 3, 12), objet='Carburant de la tournée', mission=mission)
        DepenseFrais.objects.create(note=note, date=date(2026, 3, 12), categorie=CategorieFrais.objects.get(code='CARBURANT'),
                                    libelle='Plein de gasoil', montant=20000)
        fs.soumettre(note, self.awa.utilisateur)
        fs.approuver(note, self.chef.utilisateur)
        self.horloge.return_value = date(2026, 3, 13)
        with self.assertRaisesMessage(ErreurMetier, note.numero):
            m.decompter(mission, self.comptable, {})                     # sa note de frais n'est pas encore comptabilisée
        fs.comptabiliser(note, self.comptable)
        with self.assertRaisesMessage(ErreurMetier, 'revient à la comptabilité'):
            m.decompter(mission, self.rh, {})
        self.assertEqual(fs.a_rembourser(), [])                          # rattachée à la mission : pas de remboursement à part
        from frais.models import RemboursementFrais
        remboursement = RemboursementFrais.objects.create(collaborateur=self.awa, date=date(2026, 3, 13), compte_tresorerie=self.caisse,
                                                          mode='CAISSE')
        self.assertEqual((fs.compte_collaborateur(self.awa)['du'], fs.rattacher_notes(remboursement)), (0, '0 note(s) reprise(s) sur le remboursement.'))
        remboursement.delete()
        refusee = NoteFrais.objects.create(collaborateur=self.awa, date=date(2026, 3, 12), objet='Dîner', mission=mission)
        DepenseFrais.objects.create(note=refusee, date=date(2026, 3, 12), categorie=CategorieFrais.objects.get(code='RESTAURATION'),
                                    libelle='Restaurant', montant=30000)
        fs.soumettre(refusee, self.awa.utilisateur)
        fs.refuser(refusee, self.chef.utilisateur, {'motif': 'Hors barème'})
        m.decompter(mission, self.comptable, {'date': '2026-03-13'})
        note.refresh_from_db()
        refusee.refresh_from_db()
        self.assertIsNone(refusee.mission)                               # reprise plus tard, elle suivra le circuit ordinaire
        self.assertEqual((mission.statut, mission.date_retour, mission.indemnites, mission.frais_imputes, mission.solde(),
                          note.statut), ('DECOMPTE', date(2026, 3, 12), 95000, 20000, -35000, 'REMBOURSEE'))
        # Les indemnités vont en charge, à l'activité de la mission ; la dette de la note s'impute sur l'avance.
        charge = EcritureAnalytique.objects.get(piece=mission.numero)
        self.assertEqual((charge.montant, charge.compte.numero, charge.centre_cout, charge.zone, charge.activite),
                         (95000, '6384', self.collecte, self.aboisso, 'ACHAT_FDT'))
        dette = LigneEcriture.objects.filter(tiers=self.awa, compte__numero='4286')
        self.assertEqual((sum(l.debit - l.credit for l in dette), dette.exclude(lettrage='').count(), self.compte_avances()),
                         (0, 2, -35000))
        m.regulariser(mission, self.comptable, {'mode': 'TRESORERIE', 'compte_tresorerie': self.caisse.pk, 'date': '2026-03-14'})
        complement = MouvementTresorerie.objects.filter(reference=mission.numero).order_by('id').last()
        self.assertEqual((mission.statut, mission.solde(), self.compte_avances(), complement.montant, complement.date),
                         ('CLOTURE', 0, 0, -35000, date(2026, 3, 14)))
        # Soldé, le compte d'avances se lettre : versement, indemnités, note imputée et complément, d'un seul tenant.
        self.assertEqual(self.lettrage_des_avances(), (4, 4, 1))

    def test_un_trop_percu_est_rembourse_par_le_collaborateur(self):
        """Rentrée dès le premier soir : 15 000 F de per diem et 10 000 F de transport pour 80 000 F d'avance."""
        mission = self.avancee()
        self.horloge.return_value = date(2026, 3, 11)
        with self.assertRaisesMessage(ErreurMetier, 'précéder le départ'):
            m.decompter(mission, self.comptable, {'date_retour': '2026-03-09'})
        with self.assertRaisesMessage(ErreurMetier, 'pas avant'):
            m.decompter(mission, self.comptable, {})                     # retour prévu le 12 : nous sommes le 11
        m.decompter(mission, self.comptable, {'date_retour': '2026-03-10'})
        self.assertEqual((mission.indemnites, mission.solde()), (25000, 55000))
        with self.assertRaisesMessage(ErreurMetier, 'mission approuvée'):
            m.decompter(mission, self.comptable, {'date_retour': '2026-03-10'})          # un seul décompte
        with self.assertRaisesMessage(ErreurMetier, 'qui encaisse le trop-perçu'):
            m.regulariser(mission, self.comptable, {'mode': 'TRESORERIE'})
        for sans_mode in ({'mode': 'AUTRE', 'mois': '2026-03'}, {'mois': '2026-03'}):
            with self.assertRaisesMessage(ErreurMetier, 'mode de régularisation'):
                m.regulariser(mission, self.comptable, sans_mode)
        with self.assertRaisesMessage(ErreurMetier, 'revient à la comptabilité'):
            m.regulariser(mission, self.rh, {'mode': 'TRESORERIE', 'compte_tresorerie': self.caisse.pk})
        m.regulariser(mission, self.comptable, {'mode': 'TRESORERIE', 'compte_tresorerie': self.caisse.pk, 'date': '2026-03-11'})
        remboursement = MouvementTresorerie.objects.filter(reference=mission.numero).order_by('id').last()
        self.assertEqual((mission.statut, mission.solde(), self.compte_avances(), remboursement.montant),
                         ('CLOTURE', 0, 0, 55000))
        with self.assertRaises(ErreurMetier):
            m.regulariser(mission, self.comptable, {'mode': 'TRESORERIE', 'compte_tresorerie': self.caisse.pk})     # déjà clôturée

    def test_un_trop_percu_peut_etre_retenu_sur_la_paie(self):
        """RG-7.5 — retenu sur la paie de mars, le trop-perçu ne solde l'avance qu'une fois cette paie comptabilisée."""
        mission = self.avancee()
        self.horloge.return_value = date(2026, 3, 11)
        m.decompter(mission, self.comptable, {'date_retour': '2026-03-10'})
        # Inscrite en paie, la retenue doit pouvoir y être reprise : Awa est sous contrat ce mois-là, et sa structure
        # de paie comporte la rubrique.
        with self.assertRaisesMessage(ErreurMetier, 'contrat'):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2021-12'})   # avant son embauche
        mensuel = StructurePaie.objects.get(code='MENSUEL')
        trop_percu = RubriquePaie.objects.get(code='RET_MISSION')
        mensuel.rubriques.remove(trop_percu)
        with self.assertRaisesMessage(ErreurMetier, 'structure de paie'):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-03'})
        mensuel.rubriques.add(trop_percu)
        for hors_jeu in ({'actif': False}, {'par_salarie': False}):
            RubriquePaie.objects.filter(pk=trop_percu.pk).update(**hors_jeu)
            with self.assertRaisesMessage(ErreurMetier, 'Aucune rubrique de paie'):
                m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-03'})
            RubriquePaie.objects.filter(pk=trop_percu.pk).update(actif=True, par_salarie=True)
        with self.assertRaisesMessage(ErreurMetier, 'mois de paie'):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': ''})
        fevrier = PeriodePaie.objects.create(mois=date(2026, 2, 1))
        PeriodePaie.objects.filter(pk=fevrier.pk).update(statut='SOUMISE')
        with self.assertRaisesMessage(ErreurMetier, 'déjà soumise ou validée'):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-02'})
        self.assertEqual(ElementPaie.objects.count(), 0)
        m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-03'})
        retenue = ElementPaie.objects.get(salarie=self.awa)
        self.assertEqual((mission.statut, retenue.rubrique.code, retenue.montant, retenue.mois_debut, retenue.mois_fin,
                          mission.solde()), ('DECOMPTE', 'RET_MISSION', 55000, date(2026, 3, 1), date(2026, 3, 1), 55000))
        with self.assertRaisesMessage(ErreurMetier, 'déjà inscrite en paie'):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-04'})  # RG-7.5 : on attend cette paie
        periode = PeriodePaie.objects.create(mois=date(2026, 3, 1))
        self.horloge.return_value = date(2026, 3, 28)
        Contrat.objects.filter(salarie=self.koffi).update(horaire=None)  # hors sujet ici : pas de feuille de pointage à valider
        paie.preparer(periode, self.rh)
        self.assertEqual(periode.bulletins.get(salarie=self.awa).autres_retenues, 55000)
        paie.soumettre(periode, self.rh)
        paie.valider(periode, self.dg)
        self.assertEqual(OrdreMission.objects.get(pk=mission.pk).statut, 'DECOMPTE')     # pas avant l'écriture de paie
        paie.comptabiliser(periode, self.comptable, {})
        mission.refresh_from_db()
        self.assertEqual((mission.statut, mission.solde(), self.compte_avances()), ('CLOTURE', 0, 0))
        self.assertEqual(self.lettrage_des_avances(), (3, 3, 1))         # l'avance, les indemnités, la retenue en paie
        # Mission suivante, même trop-perçu, retenu sur avril. Si la rubrique quitte entre-temps la structure de paie, le
        # bulletin d'avril ne le reprend pas : la mission reste à régulariser, la retenue de mars n'y change rien.
        self.horloge.return_value = date(2026, 4, 6)
        suivante = self.avancee(debut=date(2026, 4, 7), fin=date(2026, 4, 9))
        self.horloge.return_value = date(2026, 4, 8)
        m.decompter(suivante, self.comptable, {'date_retour': '2026-04-07'})
        m.regulariser(suivante, self.comptable, {'mode': 'PAIE', 'mois': '2026-04'})
        mensuel.rubriques.remove(trop_percu)
        avril = PeriodePaie.objects.create(mois=date(2026, 4, 1))
        self.horloge.return_value = date(2026, 4, 28)
        paie.preparer(avril, self.rh)
        paie.soumettre(avril, self.rh)
        paie.valider(avril, self.dg)
        paie.comptabiliser(avril, self.comptable, {})
        suivante.refresh_from_db()
        self.assertEqual((suivante.statut, suivante.solde(), self.compte_avances()), ('DECOMPTE', 55000, 55000))

    def test_un_complement_peut_etre_verse_avec_la_paie(self):
        mission = self.approuvee(avance_demandee=0)                      # partie sans avance : 95 000 F lui sont dus
        self.horloge.return_value = date(2026, 3, 12)                    # le jour même du retour
        m.decompter(mission, self.comptable, {})
        self.assertEqual((mission.solde(), self.compte_avances()), (-95000, -95000))
        with self.assertRaisesMessage(ErreurMetier, 'qui verse le complément'):
            m.regulariser(mission, self.comptable, {'mode': 'TRESORERIE'})
        m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-03'})
        gain = ElementPaie.objects.get(salarie=self.awa)
        self.assertEqual((gain.rubrique.code, gain.rubrique.nature, gain.montant), ('IND_MISSION', 'GAIN', 95000))
        periode = PeriodePaie.objects.create(mois=date(2026, 3, 1))
        Contrat.objects.filter(salarie=self.koffi).update(horaire=None)
        self.horloge.return_value = date(2026, 3, 28)
        paie.preparer(periode, self.rh)
        bulletin = periode.bulletins.get(salarie=self.awa)
        self.assertEqual((bulletin.brut - bulletin.brut_imposable, bulletin.lignes.get(rubrique__code='IND_MISSION').montant),
                         (30000 + 95000, 95000))                         # ni cotisations ni impôt sur le complément
        paie.soumettre(periode, self.rh)
        paie.valider(periode, self.dg)
        paie.comptabiliser(periode, self.comptable, {})
        mission.refresh_from_db()
        self.assertEqual((mission.statut, self.compte_avances()), ('CLOTURE', 0))

    def test_la_regularisation_passe_par_la_rubrique_qui_mouvemente_le_compte_d_avances(self):
        """D'autres rubriques tenues au nom du salarié — un remboursement de frais en paie, une charge sur le même
        compte — passent avant elle dans l'ordre de calcul : elles ne sont pas retenues."""
        from core.models import Compte
        avances, frais, charges = (Compte.objects.get(numero=n) for n in ('4211', '4286', '6641'))
        for code, nature, categorie, debit, credit in (('REMB_FRAIS', 'GAIN', 'INDEMNITE', frais, None),
                                                       ('AVANTAGE', 'PATRONALE', 'COTISATION_PATRONALE', avances, avances)):
            RubriquePaie.objects.create(code=code, libelle=code, nature=nature, categorie=categorie, sequence=5, par_salarie=True,
                                        compte_charge=debit or charges, compte_tiers=credit)
        trop_percu, complement = self.avancee(), self.approuvee(debut=date(2026, 3, 17), fin=date(2026, 3, 17), avance_demandee=0)
        self.horloge.return_value = date(2026, 3, 18)
        m.decompter(trop_percu, self.comptable, {'date_retour': '2026-03-10'})
        m.decompter(complement, self.comptable, {})
        for mission in (trop_percu, complement):
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': '2026-04'})
        self.assertEqual([OrdreMission.objects.get(pk=x.pk).element.rubrique.code for x in (trop_percu, complement)],
                         ['RET_MISSION', 'IND_MISSION'])

    def test_chaque_mission_n_est_soldee_que_par_la_retenue_de_son_missionnaire(self):
        """Mars : un trop-perçu à retenir pour Awa et pour Koffi, un autre pour Awa en avril. Entre-temps, la structure
        de paie d'Awa perd la rubrique : sa retenue de mars n'est pas faite, seule la mission de Koffi est soldée."""
        Contrat.objects.filter(salarie=self.koffi).update(horaire=None)   # hors sujet ici : pas de feuille de pointage
        sienne, sa_suivante = self.avancee(), self.avancee(debut=date(2026, 3, 24), fin=date(2026, 3, 25), avance_demandee=40000)
        de_koffi = self.avancee(self.koffi, avance_demandee=30000)       # 10 000 de per diem et 10 000 de transport par jour prévu
        self.horloge.return_value = date(2026, 3, 26)
        for mission, retour, mois in ((sienne, '2026-03-10', '2026-03'), (de_koffi, '2026-03-10', '2026-03'),
                                      (sa_suivante, '2026-03-24', '2026-04')):
            m.decompter(mission, self.comptable, {'date_retour': retour})
            m.regulariser(mission, self.comptable, {'mode': 'PAIE', 'mois': mois})
        self.assertEqual([x.solde() for x in (sienne, de_koffi, sa_suivante)], [55000, 10000, 15000])
        sans_retenue = StructurePaie.objects.create(code='SANS', libelle='Sans retenue de mission', mode='MENSUEL')
        sans_retenue.rubriques.set(StructurePaie.objects.get(code='MENSUEL').rubriques.exclude(code='RET_MISSION'))
        Contrat.objects.filter(salarie=self.awa).update(structure=sans_retenue)
        periode = PeriodePaie.objects.create(mois=date(2026, 3, 1))
        paie.preparer(periode, self.rh)
        paie.soumettre(periode, self.rh)
        paie.valider(periode, self.dg)
        paie.comptabiliser(periode, self.comptable, {})
        self.assertEqual([OrdreMission.objects.get(pk=x.pk).statut for x in (sienne, de_koffi, sa_suivante)],
                         ['DECOMPTE', 'CLOTURE', 'DECOMPTE'])

    def test_un_decompte_egal_a_l_avance_clot_la_mission(self):
        """Chaque avance soldée se lettre à part, sans attendre ni toucher celles qui courent encore — l'avance de Koffi
        reste ouverte tout du long."""
        de_koffi = self.avancee(self.koffi, debut=date(2026, 3, 17), fin=date(2026, 3, 18), avance_demandee=30000)
        mission = self.avancee(avance_demandee=95000)
        self.horloge.return_value = date(2026, 3, 13)
        m.decompter(mission, self.comptable, {})
        self.assertEqual((mission.statut, mission.solde(), self.compte_avances(), self.lettrage_des_avances()),
                         ('CLOTURE', 0, 0, (2, 2, 1)))
        suivante = self.avancee(debut=date(2026, 3, 24), fin=date(2026, 3, 25), avance_demandee=40000)
        self.assertEqual(self.lettrage_des_avances(), (3, 2, 1))         # elle court : le compte n'est pas soldé
        self.horloge.return_value = date(2026, 3, 26)
        m.decompter(suivante, self.comptable, {})                        # 2 jours, 1 nuit, le transport : 60 000 F
        m.regulariser(suivante, self.comptable, {'mode': 'TRESORERIE', 'compte_tresorerie': self.caisse.pk})
        self.assertEqual((self.compte_avances(), self.lettrage_des_avances()), (0, (5, 5, 2)))
        self.assertEqual((de_koffi.statut, self.lettrage_des_avances(self.koffi)), ('APPROUVE', (1, 0, 0)))


class Effets(Base):
    """§ 7.2.6 et 7.4.5 — la mission suspend le pointage ; les états suivent les avances et les coûts."""

    def test_une_mission_approuvee_suspend_le_pointage_sans_creer_d_absence(self):
        mission = self.mission(self.koffi, avance_demandee=0)            # Koffi pointe d'ordinaire du lundi au vendredi
        m.soumettre(mission, self.koffi.utilisateur)
        self.horloge.return_value = date(2026, 4, 1)
        feuille = s.feuille_du_mois(self.koffi, date(2026, 3, 10))
        s.consolider(feuille)
        etat = lambda: {j.date.day: (j.nature, j.anomalie) for j in feuille.jours.filter(date__day__in=(9, 10, 12, 13))}     # noqa: E731
        absent = ('TRAVAIL', 'Aucun pointage : absence à justifier')
        self.assertEqual(etat(), {9: absent, 10: absent, 12: absent, 13: absent})    # demandée seulement : rien ne change
        self.assertEqual([c['etat'] for c in s.calendrier([self.koffi], date(2026, 3, 1))['lignes'][0]['cases'][9:12]],
                         ['TRAVAIL', 'TRAVAIL', 'TRAVAIL'])
        m.approuver(mission, self.chef.utilisateur)
        self.assertEqual(etat(), {9: absent, 10: ('MISSION', ''), 12: ('MISSION', ''), 13: absent})
        calendrier = s.calendrier([self.koffi], date(2026, 3, 1))['lignes'][0]
        self.assertEqual(([c['etat'] for c in calendrier['cases'][8:13]], calendrier['absences']),
                         (['TRAVAIL', 'MISSION', 'MISSION', 'MISSION', 'TRAVAIL'], 0))   # en mission n'est pas absent
        m.annuler(mission, self.rh)
        self.assertEqual(etat()[10], absent)

    def test_une_mission_ne_touche_plus_un_mois_dont_la_feuille_est_validee(self):
        """Comme une absence, une mission approuvée ou annulée après coup changerait un mois déjà transmis à la paie."""
        mission = self.mission(self.koffi, avance_demandee=0)            # du 10 au 12 mars ; Koffi pointe du lundi au vendredi
        m.soumettre(mission, self.koffi.utilisateur)
        for j in range(1, 32):
            if date(2026, 3, j).weekday() < 5:
                for heure, sens in ((time(7, 25), 'ENTREE'), (time(16, 30), 'SORTIE')):
                    s.pointer(self.koffi, timezone.make_aware(datetime.combine(date(2026, 3, j), heure)), sens)
        self.horloge.return_value = date(2026, 4, 1)
        feuille = s.feuille_du_mois(self.koffi, date(2026, 3, 1))

        def valider_la_feuille(f=feuille):
            s.controler_feuille(f)
            s.valider_feuille(f)
        # La feuille validée d'un collègue, ou celle de Koffi pour le mois d'avant, ne regardent pas cette mission.
        for salarie, mois in ((self.awa, date(2026, 3, 1)), (self.koffi, date(2026, 2, 1))):
            autre = FeuillePointage.objects.create(salarie=salarie, mois=mois)
            if salarie == self.koffi:
                for j in range(1, 29):
                    if date(2026, 2, j).weekday() < 5:
                        for heure, sens in ((time(7, 25), 'ENTREE'), (time(16, 30), 'SORTIE')):
                            s.pointer(self.koffi, timezone.make_aware(datetime.combine(date(2026, 2, j), heure)), sens)
            valider_la_feuille(autre)
        FeuillePointage.objects.create(salarie=self.koffi, mois=date(2026, 4, 1), statut='VALIDE')
        m.approuver(mission, self.chef.utilisateur)
        m.annuler(mission, self.koffi.utilisateur)
        mission = self.mission(self.koffi, avance_demandee=0)
        m.soumettre(mission, self.koffi.utilisateur)
        valider_la_feuille()
        with self.assertRaisesMessage(ErreurMetier, 'feuille de pointage de 03/2026 est validée'):
            m.approuver(mission, self.chef.utilisateur)
        self.assertEqual(OrdreMission.objects.get(pk=mission.pk).statut, 'SOUMIS')
        s.rouvrir_feuille(feuille)
        m.approuver(mission, self.chef.utilisateur)
        self.assertEqual(feuille.jours.filter(nature='MISSION').count(), 3)
        valider_la_feuille()
        with self.assertRaisesMessage(ErreurMetier, 'feuille de pointage de 03/2026 est validée'):
            m.annuler(mission, self.rh)
        # Une demande pas encore approuvée ne pèse sur aucune feuille : elle se retire librement.
        autre = self.mission(self.koffi, debut=date(2026, 3, 17), fin=date(2026, 3, 17), avance_demandee=0)
        m.soumettre(autre, self.koffi.utilisateur)
        m.annuler(autre, self.koffi.utilisateur)
        self.assertEqual(autre.statut, 'ANNULE')

    def test_le_suivi_des_avances_et_le_cout_des_missions(self):
        en_cours = self.avancee()
        self.avancee(self.koffi, debut=date(2026, 3, 17), fin=date(2026, 3, 18), avance_demandee=30000)
        self.assertEqual([(a['mission'], a['a_justifier']) for a in m.suivi_des_avances()],
                         [(OrdreMission.objects.get(missionnaire=self.koffi), 30000), (en_cours, 80000)])
        self.horloge.return_value = date(2026, 3, 13)
        m.decompter(en_cours, self.comptable, {})
        suivi = {a['mission'].missionnaire.nom: (a['mission'].statut, a['a_justifier'], a['solde']) for a in m.suivi_des_avances()}
        self.assertEqual(suivi, {'Awa Koné': ('DECOMPTE', 0, -15000), 'Koffi Yao': ('APPROUVE', 30000, 30000)})
        couts = m.cout_des_missions(date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual([(c['missionnaire'], c['activite'], c['zone'], c['missions'], c['jours'], c['cout']) for c in couts['lignes']],
                         [(self.awa, 'ACHAT_FDT', self.aboisso, 1, 3, 95000)])       # seules les missions décomptées coûtent
        self.assertEqual((couts['total'], m.cout_des_missions(date(2026, 4, 1), date(2026, 4, 30))['lignes']), (95000, []))

    def test_l_avance_a_verser_figure_au_planning_de_tresorerie(self):
        """§ 8.6 — l'avance d'une mission approuvée est un décaissement à venir, au jour du départ ; les notes de frais
        rattachées à une mission, réglées par son décompte, n'en sont pas."""
        from compta import services as cs
        personnel = lambda: [(jour, montant) for jour, _, nature, montant, *_ in cs.flux_prevus(date(2026, 3, 2))     # noqa: E731
                             if nature == 'Personnel']
        mission = self.mission()
        m.soumettre(mission, self.awa.utilisateur)
        self.assertEqual(personnel(), [])                                # demandée seulement
        m.approuver(mission, self.chef.utilisateur)
        self.assertEqual(personnel(), [(date(2026, 3, 10), 80000)])
        sans_avance = self.approuvee(self.koffi, avance_demandee=0)
        self.assertEqual(personnel(), [(date(2026, 3, 10), 80000)])
        m.verser_avance(mission, self.comptable, {'compte_tresorerie': self.caisse.pk, 'date': '2026-03-09'})
        self.assertEqual((personnel(), sans_avance.statut), ([], 'APPROUVE'))
        Parametre.objects.filter(cle='NDF_PIECES_OBLIGATOIRES').update(valeur='0')
        note = NoteFrais.objects.create(collaborateur=self.awa, date=date(2026, 3, 12), objet='Carburant', mission=mission)
        DepenseFrais.objects.create(note=note, date=date(2026, 3, 12), categorie=CategorieFrais.objects.get(code='CARBURANT'),
                                    libelle='Plein de gasoil', montant=20000)
        fs.soumettre(note, self.awa.utilisateur)
        fs.approuver(note, self.chef.utilisateur)
        fs.comptabiliser(note, self.comptable)
        self.assertEqual(personnel(), [])

    def test_les_taches_d_accueil_suivent_le_cycle_de_la_mission(self):
        taches = lambda u: {libelle: n for libelle, n, _ in m.taches(u) if n}            # noqa: E731
        m.soumettre(self.mission(debut=date(2026, 4, 7), fin=date(2026, 4, 8), avance_demandee=0), self.awa.utilisateur)
        self.approuvee(self.koffi, debut=date(2026, 3, 17), fin=date(2026, 3, 18), avance_demandee=30000)
        partie = self.avancee()                                          # du 10 au 12 mars, avance versée
        self.approuvee(debut=date(2026, 3, 24), fin=date(2026, 3, 24), avance_demandee=0)        # rien à verser d'avance
        a_verser = {'Avances de mission à verser': 1}
        self.assertEqual([taches(u) for u in (self.chef.utilisateur, self.awa.utilisateur, self.rh, self.comptable)],
                         [{'Ordres de mission à approuver': 1}, {}, {}, a_verser])
        self.horloge.return_value = date(2026, 3, 13)                    # Awa est rentrée la veille
        self.assertEqual(taches(self.comptable), {**a_verser, 'Missions terminées à décompter': 1})
        m.decompter(partie, self.comptable, {})                          # 95 000 F justifiés pour 80 000 F d'avance
        self.assertEqual(taches(self.comptable), {**a_verser, 'Avances de mission à régulariser': 1})
        m.regulariser(partie, self.comptable, {'mode': 'PAIE', 'mois': '2026-03'})
        self.assertEqual(taches(self.comptable), a_verser)               # inscrite en paie : elle sera soldée avec elle

    def test_chacun_voit_ses_missions_et_celles_de_son_equipe(self):
        """Un brouillon n'est visible que de son auteur et du service RH, qui saisit pour les salariés sans compte."""
        brouillon = self.mission()                                       # d'Awa, pas encore demandée
        soumise = self.mission(self.koffi, avance_demandee=0)
        m.soumettre(soumise, self.koffi.utilisateur)
        visibles = lambda u: set(m.missions_visibles(u))                 # noqa: E731
        self.assertEqual([visibles(u) for u in (self.awa.utilisateur, self.koffi.utilisateur, self.chef.utilisateur, self.rh,
                                                self.comptable, self.dg, utilisateur('magasinier'))],
                         [{brouillon}, {soumise}, {soumise}, {brouillon, soumise}, {soumise}, {soumise}, set()])
