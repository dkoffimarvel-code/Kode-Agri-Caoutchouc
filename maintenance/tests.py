"""Tests du module 10 — maintenance des engins et des machines : parc d'équipements (§ 10.1), plans préventifs
(§ 10.3, RG-10.1), ordre de travail (§ 10.4, RG-10.2), demande d'intervention (§ 10.5), coûts et indicateurs (§ 10.7)."""
from datetime import date, datetime
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats import services as acs
from achats.models import DemandeAchat, Offre
from core.ecrans import MAINT, PROD, RESP_MAINT
from core.models import (Article, CategorieArticle, CentreCout, EcritureAnalytique, Entrepot, ErreurMetier, Tiers, Usine,
                         mouvement, stock)
from maintenance import indicateurs as ind
from maintenance import services as s
from maintenance.models import (CauseDefaillance, Compteur, DemandeIntervention, Equipement, OrdreTravail, PieceCritique,
                                PieceOT, PiecePlan, PlanPreventif, Technicien, TempsPasse, TypeMaintenance)
from production.models import CentreCharge, PosteCharge


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def heure(*args):
    return timezone.make_aware(datetime(*args))


class Base(TestCase):
    """Usine 1, zone sèche : la ligne de séchage 1 porte le séchoir 1 (critique) et son brûleur. Le magasin général
    compte dix roulements 6308 à 18 500 F ; aucun joint de brûleur. Nous sommes le lundi 2 mars 2026, 8 h."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.resp, cls.tech, cls.prod = utilisateur('resp', RESP_MAINT), utilisateur('tech', MAINT), utilisateur('prod', PROD)
        cls.admin = User.objects.create_superuser('admin2', password='x')
        cls.u1 = Usine.objects.get(code='U01')
        cls.zone_seche = CentreCharge.objects.get(usine=cls.u1, code='CC03')
        cls.maint = CentreCout.objects.get(code='MAINT-U01')
        cls.ligne = Equipement.objects.create(code='L-SECH1', designation='Ligne de séchage 1', niveau='LIGNE', usine=cls.u1,
                                              atelier=cls.zone_seche, centre_cout=cls.maint)
        cls.sechoir = Equipement.objects.create(
            code='SECH-01', designation='Séchoir 1', niveau='MACHINE', parent=cls.ligne, criticite='CRITIQUE',
            poste_charge=PosteCharge.objects.get(centre=cls.zone_seche, code='PCC03-01'), marque='Kinkelder', modele='KD-2',
            puissance='90 kW', capacite='2,5 t/h', annee_mise_en_service=2020)
        cls.bruleur = Equipement.objects.create(code='SECH-01-BR', designation='Brûleur du séchoir 1', niveau='SOUS_ENSEMBLE',
                                                parent=cls.sechoir)
        cls.presse = Equipement.objects.create(code='PRESSE-01', designation='Presse à balles', niveau='MACHINE', parent=cls.ligne,
                                               criticite='IMPORTANT')
        cls.heures = Compteur.objects.create(equipement=cls.sechoir, type='HEURES')
        cls.ali = Technicien.objects.create(nom='Ali Konaté', utilisateur=cls.tech, taux_horaire=3000)
        cls.didier = Technicien.objects.create(nom='Didier Yao', utilisateur=cls.resp, taux_horaire=5000)
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        pieces = CategorieArticle.objects.get(code='PIECES')
        cls.roulement = Article.objects.create(code='ROUL-6308', designation='Roulement 6308', categorie='FG', famille=pieces, unite='u')
        cls.joint = Article.objects.create(code='JOINT-BR', designation='Joint de brûleur', categorie='FG', famille=pieces, unite='u')
        mouvement(date(2026, 2, 1), cls.roulement, cls.magasin, 10, 185000, 'STOCK-INIT', 'Stock initial')
        cls.fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='CFAO Équipement')
        types = TypeMaintenance.objects.in_bulk(field_name='code')
        cls.systematique, cls.conditionnelle, cls.corrective = types['SYSTEMATIQUE'], types['CONDITIONNELLE'], types['CORRECTIVE']
        cls.reglementaire, cls.ameliorative = types['REGLEMENTAIRE'], types['AMELIORATIVE']
        cls.usure = CauseDefaillance.objects.get(code='USURE')

    def setUp(self):
        horloge = mock.patch.object(s, 'maintenant', return_value=heure(2026, 3, 2, 8, 0))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def a(self, *instant):
        self.horloge.return_value = heure(*instant)

    def etat(self, equipement):
        """L'état de l'équipement, le même sur sa fiche et dans la liste du parc (annotée en une requête)."""
        fiche = Equipement.objects.get(pk=equipement.pk).etat()
        self.assertEqual(Equipement.avec_etat(Equipement.objects.filter(pk=equipement.pk)).get().etat(), fiche)
        return fiche

    def ot(self, **champs):
        return OrdreTravail.objects.create(**{'equipement': self.sechoir, 'type': self.corrective, 'description': 'Bruit anormal du ventilateur',
                                              'duree_estimee': 4, **champs})

    def pieces(self, ot, *lignes):
        for article, quantite in lignes:
            PieceOT.objects.create(ordre=ot, article=article, quantite_prevue=quantite)
        return ot

    def planifie(self, ot=None, technicien=None, jour=date(2026, 3, 3)):
        ot = ot or self.ot()
        ot.technicien, ot.date_prevue = technicien or self.ali, jour
        ot.save()
        s.planifier(ot, self.resp)
        return ot

    def commander(self, da, prix=25000):
        """Le circuit du module 2 jusqu'à la commande validée : approbation, offre retenue, validation."""
        acs.approuver_demande(da, self.admin)
        offre = Offre.objects.create(demande=da, fournisseur=self.fournisseur, date=date(2026, 3, 3))
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=prix)
        acs.retenir_offre(offre, self.admin)
        commande = da.commandes.get()
        acs.soumettre_commande(commande)
        acs.valider_commande(commande, self.admin)
        return commande

    def acheter(self, da, prix=25000):
        """Le circuit du module 2 jusqu'à la réception."""
        return acs.valider_reception(self.commander(da, prix).receptions.get(), self.admin)


class Parc(Base):
    """§ 10.1 — la fiche machine, l'arborescence du parc et les compteurs."""

    def test_l_arborescence_site_atelier_ligne_machine_sous_ensemble(self):
        self.assertEqual(self.bruleur.chemin(), 'U01 › Zone sèche › Ligne de séchage 1 › Séchoir 1 › Brûleur du séchoir 1')
        self.assertEqual((self.bruleur.usine, self.bruleur.atelier, self.bruleur.centre_cout), (self.u1, self.zone_seche, self.maint))
        self.assertEqual([e.code for e in self.ligne.descendants()], ['L-SECH1', 'PRESSE-01', 'SECH-01', 'SECH-01-BR'])
        self.assertEqual([e.code for e in self.bruleur.ascendants()], ['L-SECH1', 'SECH-01'])

    def test_une_arborescence_incoherente_est_ecartee(self):
        autre_site = CentreCharge.objects.get(usine__code='U02', code='CC03')
        zone_humide = PosteCharge.objects.get(centre__usine=self.u1, code='PCC02-06')
        for champs, cle in ((dict(niveau='SOUS_ENSEMBLE'), 'parent'),                         # un sous-ensemble a sa machine
                            (dict(niveau='SOUS_ENSEMBLE', parent=self.ligne), 'parent'),
                            (dict(niveau='MACHINE', parent=self.sechoir), 'parent'),
                            (dict(niveau='LIGNE', parent=self.ligne), 'parent'),
                            (dict(niveau='MACHINE', atelier=autre_site), 'atelier'),            # l'atelier d'un autre site
                            (dict(niveau='MACHINE', atelier=self.zone_seche, poste_charge=zone_humide), 'poste_charge'),
                            (dict(niveau='MACHINE', usine=None), 'usine'),
                            (dict(niveau='MACHINE', centre_cout=None), 'centre_cout')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                Equipement(**{'code': 'X-01', 'designation': 'Essai', 'usine': self.u1, 'centre_cout': self.maint, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        Equipement(code='GE-01', designation='Groupe électrogène', niveau='MACHINE', usine=self.u1, centre_cout=self.maint).full_clean()

    def test_la_photo_de_la_fiche_se_distingue_de_sa_documentation(self):
        from core.models import PieceJointe

        def joindre(type_piece):
            return PieceJointe.objects.create(objet_type='maintenance.Equipement', objet_id=self.sechoir.pk, type_piece=type_piece,
                                              fichier=f'pieces/{type_piece.lower()}.pdf', libelle=type_piece.capitalize())
        joindre('MANUEL')
        self.assertIsNone(self.sechoir.photo())                           # le manuel du constructeur n'est pas une photo
        photo = joindre('PHOTO')
        self.assertEqual(self.sechoir.photo(), photo)

    def test_les_releves_d_un_compteur_ne_reculent_pas(self):
        s.enregistrer_releve(self.heures, date(2026, 2, 1), 1200, self.tech)
        s.enregistrer_releve(self.heures, date(2026, 3, 1), 1350, self.tech)
        self.assertEqual((self.heures.valeur(), str(self.heures)), (1350, 'Séchoir 1 — heures de marche'))
        for jour, valeur, message in ((date(2026, 3, 2), 1300, 'inférieur'), (date(2026, 2, 15), 1400, 'suivant'),
                                      (date(2026, 3, 3), 1400, 'futur')):
            with self.subTest(jour=jour), self.assertRaisesMessage(ErreurMetier, message):
                s.enregistrer_releve(self.heures, jour, valeur, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'maintenance'):
            s.enregistrer_releve(self.heures, date(2026, 3, 2), 1360, self.prod)
        s.enregistrer_releve(self.heures, date(2026, 2, 15), 1300, self.tech)            # un relevé oublié, entre ses voisins
        self.assertEqual([r.valeur for r in self.heures.releves.order_by('date')], [1200, 1300, 1350])

    def test_un_compteur_qui_n_a_pas_tourne_se_releve_a_l_identique(self):
        s.enregistrer_releve(self.heures, date(2026, 2, 1), 1200, self.tech)
        s.enregistrer_releve(self.heures, date(2026, 2, 20), 1200, self.tech)            # arrêt prolongé : même valeur
        s.enregistrer_releve(self.heures, date(2026, 3, 1), 1350, self.tech)
        s.enregistrer_releve(self.heures, date(2026, 2, 25), 1350, self.tech)            # relevé retardé, déjà au niveau suivant
        self.assertEqual(self.heures.releves.count(), 4)

    def test_le_releve_se_saisit_depuis_la_fiche(self):
        message = s.relever(self.heures, self.tech, {'date': '2026-03-02', 'valeur': '1 402,5'})
        self.assertEqual((self.heures.valeur(), message), (D('1402.5'), 'Relevé enregistré : 1 402,5 h au 02/03/2026.'))
        for donnees, message in (({'date': '2026-03-02', 'valeur': 'beaucoup'}, 'valeur'), ({'date': '', 'valeur': '1500'}, 'date')):
            with self.subTest(donnees=donnees), self.assertRaisesMessage(ErreurMetier, message):
                s.relever(self.heures, self.tech, donnees)


class Plans(Base):
    """§ 10.2, 10.3 et RG-10.1 — types de maintenance, plans préventifs et génération des OT."""

    def calendaire(self, **champs):
        plan = PlanPreventif.objects.create(**{
            'equipement': self.sechoir, 'libelle': 'Graissage des paliers et contrôle des courroies', 'type': self.systematique,
            'periodicite': 1, 'unite_periode': 'MOIS', 'prochaine_echeance': date(2026, 3, 20),
            'gamme': '1. Consigner le séchoir\n2. Graisser les paliers\n3. Contrôler la tension des courroies', 'duree_estimee': 3, **champs})
        PiecePlan.objects.create(plan=plan, article=self.roulement, quantite=2)
        return plan

    def sur_compteur(self, **champs):
        return PlanPreventif.objects.create(**{
            'equipement': self.sechoir, 'libelle': 'Révision du brûleur toutes les 500 h', 'type': self.conditionnelle,
            'compteur': self.heures, 'intervalle': 500, 'prochain_seuil': 1500, 'gamme': 'Révision complète du brûleur',
            'duree_estimee': 6, **champs})

    def realiser(self, ot, debut, fin, releve=None):
        """Exécute l'OT de bout en bout : planifié, démarré, terminé, clôturé."""
        self.a(*debut)
        if ot.statut == 'A_PLANIFIER':
            self.planifie(ot, jour=date(*debut[:3]))
        s.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(*debut[:3]), heures=2)
        self.a(*fin)
        s.terminer(ot, self.tech)
        s.cloturer(ot, self.resp, {'releve': releve} if releve is not None else {})
        return ot

    def test_les_cinq_types_de_maintenance(self):
        self.assertEqual([(t.code, t.famille, t.declencheur) for t in TypeMaintenance.objects.order_by('id')], [
            ('SYSTEMATIQUE', 'PREVENTIF', 'CALENDRIER'), ('CONDITIONNELLE', 'PREVENTIF', 'COMPTEUR'), ('CORRECTIVE', 'CORRECTIF', 'PANNE'),
            ('AMELIORATIVE', 'AMELIORATIF', 'DECISION'), ('REGLEMENTAIRE', 'REGLEMENTAIRE', 'ECHEANCE')])

    def test_un_plan_calendaire_genere_son_ot_a_l_approche_de_l_echeance(self):
        """RG-10.1 — quinze jours d'anticipation (paramètre) pour approvisionner les pièces et négocier l'arrêt."""
        plan = self.calendaire()
        self.assertEqual((plan.frequence(), plan.echeance()), ('Tous les mois', '20/03/2026'))
        self.a(2026, 3, 4, 8, 0)
        self.assertEqual(s.plans_echus(), [])
        self.a(2026, 3, 5, 8, 0)
        self.assertEqual(s.plans_echus(), [plan])
        self.assertEqual(s.generer_ot_preventifs(self.resp), '1 ordre(s) de travail préventif(s) créé(s).')
        ot = plan.ordres.get()
        self.assertEqual((ot.numero, ot.type, ot.origine, ot.equipement, ot.date_prevue, ot.duree_estimee, ot.priorite, ot.statut),
                         ('OT-2026-0001', self.systematique, 'PLAN', self.sechoir, date(2026, 3, 20), 3, 'HAUTE', 'A_PLANIFIER'))
        self.assertEqual((ot.description, [(p.article, p.quantite_prevue) for p in ot.pieces.all()]), (plan.gamme, [(self.roulement, 2)]))
        self.assertEqual((s.plans_echus(), s.generer_ot_preventifs(self.resp)), ([], 'Aucun plan préventif n\'est arrivé à échéance.'))
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.generer_ot_preventifs(self.tech)

    def test_la_commande_quotidienne_genere_les_ot_echus(self):
        """Une tâche planifiée lance chaque jour la génération, sans attendre le responsable."""
        from io import StringIO
        plan = self.calendaire(prochaine_echeance=date(2026, 3, 10))
        sortie = StringIO()
        call_command('maintenance_preventive', stdout=sortie)
        self.assertEqual((sortie.getvalue().strip(), plan.ordres.count()), ('1 ordre(s) de travail préventif(s) créé(s).', 1))

    def test_l_echeance_suivante_part_de_la_realisation(self):
        plan = self.calendaire(prochaine_echeance=date(2026, 3, 10))
        s.generer_ot_preventifs(self.resp)
        self.realiser(plan.ordres.get(), (2026, 3, 12, 8, 0), (2026, 3, 12, 11, 0))           # réalisé avec deux jours de retard
        plan.refresh_from_db()
        self.assertEqual(plan.prochaine_echeance, date(2026, 4, 12))
        self.assertEqual(plan.frequence(), 'Tous les mois')
        for periodicite, unite, attendu, frequence in ((2, 'SEMAINES', date(2026, 3, 26), 'Toutes les 2 semaines'),
                                                       (45, 'JOURS', date(2026, 4, 26), 'Tous les 45 jours')):
            plan.periodicite, plan.unite_periode = periodicite, unite
            self.assertEqual((plan.suivante(date(2026, 3, 12)), plan.frequence()), (attendu, frequence))

    def test_un_plan_sur_compteur_se_declenche_au_franchissement_du_seuil(self):
        s.enregistrer_releve(self.heures, date(2026, 2, 1), 1200, self.tech)
        plan = self.sur_compteur()
        self.assertEqual(s.enregistrer_releve(self.heures, date(2026, 2, 20), 1450, self.tech), [])
        ot, = s.enregistrer_releve(self.heures, date(2026, 3, 1), 1510, self.tech)
        self.assertEqual((ot.plan, ot.type, ot.date_prevue, ot.statut), (plan, self.conditionnelle, date(2026, 3, 1), 'A_PLANIFIER'))
        self.assertEqual(s.enregistrer_releve(self.heures, date(2026, 3, 2), 1520, self.tech), [])         # un seul OT ouvert
        self.realiser(ot, (2026, 3, 3, 8, 0), (2026, 3, 3, 14, 0), releve='1530')
        plan.refresh_from_db()
        self.assertEqual((plan.prochain_seuil, self.heures.valeur()), (2030, 1530))            # relevé à la remise en service
        self.assertEqual((plan.frequence(), plan.echeance()), ('Toutes les 500 h', '2 030 h'))

    def test_un_releve_ne_declenche_que_les_plans_conditionnels_actifs(self):
        inactif = self.sur_compteur(actif=False)
        a_date = self.calendaire(compteur=self.heures, prochain_seuil=1000)            # un plan à date garde un ancien compteur
        presse = Equipement.objects.create(code='PRESSE-02', designation='Presse 2', niveau='MACHINE', parent=self.ligne, actif=False)
        sur_presse = self.sur_compteur(equipement=presse, compteur=Compteur.objects.create(equipement=presse, type='HEURES'))
        self.assertEqual(s.enregistrer_releve(self.heures, date(2026, 3, 1), 1600, self.tech), [])
        s.enregistrer_releve(sur_presse.compteur, date(2026, 3, 1), 1600, self.tech)
        self.assertEqual([p.ordres.count() for p in (inactif, a_date, sur_presse)], [0, 0, 0])

    def test_le_seuil_atteint_tout_juste_rend_le_plan_echu(self):
        s.enregistrer_releve(self.heures, date(2026, 3, 1), 1500, self.tech)
        plan = self.sur_compteur()                                         # créé après le relevé : à la génération
        self.assertEqual(s.plans_echus(), [plan])

    def test_l_echeance_suivante_part_de_la_fin_de_l_intervention_et_non_de_sa_cloture(self):
        plan = self.calendaire(prochaine_echeance=date(2026, 3, 10))
        s.generer_ot_preventifs(self.resp)
        ot = plan.ordres.get()
        self.a(2026, 3, 12, 8, 0)
        self.planifie(ot, jour=date(2026, 3, 12))
        s.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 12), heures=2)
        self.a(2026, 3, 12, 11, 0)
        s.terminer(ot, self.tech)
        self.a(2026, 3, 14, 9, 0)                                          # validée deux jours plus tard
        s.cloturer(ot, self.resp)
        plan.refresh_from_db()
        self.assertEqual(plan.prochaine_echeance, date(2026, 4, 12))

    def test_sans_releve_a_la_cloture_le_seuil_suivant_part_du_dernier_releve(self):
        s.enregistrer_releve(self.heures, date(2026, 2, 1), 1200, self.tech)
        plan = self.sur_compteur()
        ot, = s.enregistrer_releve(self.heures, date(2026, 3, 1), 1505, self.tech)
        self.realiser(ot, (2026, 3, 3, 8, 0), (2026, 3, 3, 14, 0))
        plan.refresh_from_db()
        self.assertEqual(plan.prochain_seuil, 2005)

    def test_un_plan_incomplet_ou_incoherent_est_ecarte(self):
        for champs, cle in ((dict(periodicite=None), 'periodicite'), (dict(unite_periode=''), 'unite_periode'),
                            (dict(prochaine_echeance=None), 'prochaine_echeance'), (dict(type=self.corrective), 'type'),
                            (dict(duree_estimee=0), 'duree_estimee')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                PlanPreventif(**{'equipement': self.sechoir, 'libelle': 'Essai', 'type': self.systematique, 'periodicite': 1,
                                 'unite_periode': 'MOIS', 'prochaine_echeance': date(2026, 3, 20), 'duree_estimee': 1, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        autre = Compteur.objects.create(equipement=self.presse, type='CYCLES')
        for champs, cle in ((dict(compteur=None), 'compteur'), (dict(compteur=autre), 'compteur'), (dict(intervalle=0), 'intervalle'),
                            (dict(intervalle=None), 'intervalle'), (dict(intervalle=-500), 'intervalle'),
                            (dict(prochain_seuil=None), 'prochain_seuil')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                PlanPreventif(**{'equipement': self.sechoir, 'libelle': 'Essai', 'type': self.conditionnelle, 'compteur': self.heures,
                                 'intervalle': 500, 'prochain_seuil': 1500, 'duree_estimee': 1, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        self.calendaire(type=self.reglementaire, periodicite=12).full_clean()          # contrôle réglementaire annuel
        self.sur_compteur(equipement=self.bruleur).full_clean()           # le brûleur tourne aux heures de son séchoir

    def test_un_plan_dont_le_type_change_de_declencheur_attend_d_etre_complete(self):
        """Le type du graissage passe au déclenchement sur compteur, celui de la révision au calendrier : chaque plan, saisi
        avec un champ de l'autre déclenchement mais pas tous, ne s'affiche pas avec une fréquence ou une échéance fantôme."""
        graissage, revision = self.calendaire(intervalle=500), self.sur_compteur(periodicite=3)
        TypeMaintenance.objects.filter(pk=self.systematique.pk).update(declencheur='COMPTEUR')
        TypeMaintenance.objects.filter(pk=self.conditionnelle.pk).update(declencheur='CALENDRIER')
        for plan in PlanPreventif.objects.filter(pk__in=(graissage.pk, revision.pk)):
            self.assertEqual((plan.libelle, plan.frequence(), plan.echeance()), (plan.libelle, '—', '—'))

    def test_annuler_l_ot_d_un_plan_saute_l_echeance(self):
        """Le responsable renonce à une occurrence : le plan passe à l'échéance suivante, sans OT recréé aussitôt."""
        plan = self.calendaire(prochaine_echeance=date(2026, 3, 10))
        s.generer_ot_preventifs(self.resp)
        s.annuler(plan.ordres.get(), self.resp, {'motif': 'Arrêt annuel avancé : graissage fait pendant la révision'})
        plan.refresh_from_db()
        self.assertEqual((plan.prochaine_echeance, s.plans_echus()), (date(2026, 4, 10), []))
        compteur = self.sur_compteur()
        s.enregistrer_releve(self.heures, date(2026, 3, 1), 1510, self.tech)
        s.annuler(compteur.ordres.get(), self.resp, {'motif': 'Révision faite par le constructeur'})
        compteur.refresh_from_db()
        self.assertEqual(compteur.prochain_seuil, 2000)

    def test_un_equipement_ou_un_plan_inactif_ne_genere_rien(self):
        plan = self.calendaire(prochaine_echeance=date(2026, 3, 2))
        PlanPreventif.objects.filter(pk=plan.pk).update(actif=False)
        self.assertEqual(s.plans_echus(), [])
        PlanPreventif.objects.filter(pk=plan.pk).update(actif=True)
        Equipement.objects.filter(pk=self.sechoir.pk).update(actif=False)
        self.assertEqual(s.plans_echus(), [])


class Execution(Base):
    """§ 10.4 — planification, exécution et clôture de l'ordre de travail."""

    def test_la_planification_revient_au_responsable_et_exige_un_technicien_et_une_date(self):
        ot = self.ot()
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.planifier(ot, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'technicien'):
            s.planifier(ot, self.resp)
        ot.technicien, ot.date_prevue = self.ali, date(2026, 3, 3)
        for debut, fin in ((heure(2026, 3, 3, 12), heure(2026, 3, 3, 7)), (heure(2026, 3, 3, 7), heure(2026, 3, 3, 7))):
            ot.arret_prevu_debut, ot.arret_prevu_fin = debut, fin
            ot.save()
            with self.subTest(fin=fin), self.assertRaisesMessage(ErreurMetier, 'fenêtre'):
                s.planifier(ot, self.resp)                                # la fenêtre d'arrêt se contrôle à la planification
        ot.date_prevue = None
        ot.arret_prevu_debut, ot.arret_prevu_fin = heure(2026, 3, 3, 7), heure(2026, 3, 3, 12)
        ot.save()
        with self.assertRaisesMessage(ErreurMetier, 'date'):
            s.planifier(ot, self.resp)
        ot.date_prevue = date(2026, 3, 3)
        ot.save()
        self.assertEqual(s.planifier(ot, self.resp), f'{ot.numero} planifié le 03/03/2026 : Ali Konaté.')
        self.assertEqual(ot.statut, 'PLANIFIE')

    def test_l_execution_puis_la_cloture_par_le_responsable(self):
        ot = self.planifie(self.ot(arret_prevu_debut=heure(2026, 3, 3, 7), arret_prevu_fin=heure(2026, 3, 3, 12)))
        with self.assertRaisesMessage(ErreurMetier, 'maintenance'):
            s.demarrer(ot, self.prod)
        self.a(2026, 3, 3, 7, 15)
        s.demarrer(ot, self.tech)
        self.assertEqual((ot.statut, ot.debut, ot.arret_debut, self.etat(self.sechoir)),
                         ('EN_COURS', heure(2026, 3, 3, 7, 15), heure(2026, 3, 3, 7, 15), 'À l\'arrêt'))
        self.assertEqual((self.etat(self.bruleur), self.etat(self.ligne)), ('En service', 'À l\'arrêt'))   # la ligne s'arrête avec lui
        self.a(2026, 3, 3, 11, 0)
        with self.assertRaisesMessage(ErreurMetier, 'temps'):
            s.terminer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 3), heures=D('3.5'))
        with self.assertRaisesMessage(ErreurMetier, 'cause'):
            s.terminer(ot, self.tech)                                     # une panne se documente : cause et remède
        ot.cause = self.usure
        ot.save()
        with self.assertRaisesMessage(ErreurMetier, 'remède'):
            s.terminer(ot, self.tech)                                     # la cause sans le remède ne suffit pas
        ot.remede = 'Remplacement des roulements du ventilateur'
        ot.save()
        s.terminer(ot, self.tech)
        self.assertEqual((ot.statut, ot.fin, ot.arret_fin, ot.duree_arret(), ot.duree_intervention(), self.etat(self.sechoir)),
                         ('TERMINE', heure(2026, 3, 3, 11), heure(2026, 3, 3, 11), D('3.75'), D('3.75'), 'En service'))
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.cloturer(ot, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'reste à faire'):
            s.reprendre(ot, self.resp, {})
        s.reprendre(ot, self.resp, {'motif': 'Vibrations encore présentes'})                     # la validation technique refuse
        ot.refresh_from_db()
        self.assertEqual((ot.statut, ot.fin), ('EN_COURS', None))
        self.a(2026, 3, 3, 12, 0)
        s.terminer(ot, self.tech)
        self.a(2026, 3, 4, 9, 0)
        s.cloturer(ot, self.resp)
        self.assertEqual((ot.statut, ot.valide_par, ot.date_cloture), ('CLOTURE', self.resp, date(2026, 3, 4)))
        for action in (s.demarrer, s.terminer, s.cloturer, s.reprendre, s.annuler):
            with self.subTest(action=action.__name__), self.assertRaises(ErreurMetier):
                action(ot, self.resp, {'motif': 'x'})            # un OT clôturé est figé

    def test_un_ot_sans_arret_ne_rend_pas_l_equipement_indisponible(self):
        ot = self.planifie(self.ot(type=self.ameliorative, description='Pose d\'un capot de protection'))
        s.demarrer(ot, self.tech)
        self.assertEqual((ot.arret_debut, self.etat(self.sechoir)), (None, 'En service'))
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 2), heures=1)
        self.a(2026, 3, 2, 10, 0)
        s.terminer(ot, self.tech)                                         # hors panne : ni cause ni remède exigés
        self.assertEqual((ot.duree_arret(), ot.duree_intervention(), ot.arret_fin), (0, 2, None))

    def test_la_remise_en_service_peut_preceder_la_fin_de_l_intervention(self):
        """Le séchoir redémarre à 10 h 30 ; le technicien range et rédige son compte rendu jusqu'à 11 h."""
        ot = self.planifie(self.ot(arret_prevu_debut=heure(2026, 3, 3, 7), arret_prevu_fin=heure(2026, 3, 3, 12)))
        self.a(2026, 3, 3, 7, 15)
        s.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 3), heures=3)
        ot.cause, ot.remede, ot.arret_fin = self.usure, 'Roulements remplacés', heure(2026, 3, 3, 10, 30)
        ot.save()
        self.a(2026, 3, 3, 11, 0)
        s.terminer(ot, self.tech)
        self.assertEqual((ot.arret_fin, ot.duree_arret(), ot.duree_intervention()), (heure(2026, 3, 3, 10, 30), D('3.25'), D('3.75')))

    def test_une_intervention_saisie_apres_coup_demarre_et_se_termine_a_la_meme_minute(self):
        """Le technicien n'enregistre son intervention qu'une fois faite : début, fin, arrêt et remise en service coïncident."""
        ot = self.planifie(self.ot(type=self.ameliorative, arret_prevu_debut=heure(2026, 3, 3, 7), arret_prevu_fin=heure(2026, 3, 3, 12)))
        self.a(2026, 3, 3, 9, 0)
        s.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 3), heures=2)
        s.terminer(ot, self.tech)
        self.assertEqual((ot.statut, ot.arret_fin, ot.duree_arret(), ot.duree_intervention()), ('TERMINE', heure(2026, 3, 3, 9), 0, 0))

    def test_chaque_etape_suppose_l_etat_precedent(self):
        ot = self.planifie()
        for action, message in ((s.verifier_pieces, 'n\'attend pas de pièce'), (s.sortir_pieces, 'pendant l\'intervention')):
            with self.subTest(action=action.__name__), self.assertRaisesMessage(ErreurMetier, message):
                action(ot, self.tech)
        s.demarrer(ot, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'plus à planifier'):
            s.planifier(ot, self.resp)
        urgence = self.ot(priorite='URGENTE', statut='PLANIFIE', date_prevue=date(2026, 3, 2))
        with self.assertRaisesMessage(ErreurMetier, 'technicien'):
            s.demarrer(urgence, self.admin)                               # l'administrateur n'est pas technicien
        presse = self.planifie(self.ot(equipement=self.presse, type=self.ameliorative))
        s.demarrer(presse, self.tech)
        TempsPasse.objects.create(ordre=presse, technicien=self.ali, date=date(2026, 3, 2), heures=1)
        s.terminer(presse, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'pas de compteur'):
            s.cloturer(presse, self.resp, {'releve': '1200'})              # la presse n'a pas de compteur
        annule = self.ot()
        s.annuler(annule, self.resp, {'motif': 'Doublon'})
        with self.assertRaisesMessage(ErreurMetier, 'déjà clos'):
            s.annuler(annule, self.resp, {'motif': 'Encore'})

    def test_le_temps_passe_valorise_la_main_d_oeuvre_au_taux_du_jour(self):
        ot = self.planifie()
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 3), heures=D('2.5'))
        Technicien.objects.filter(pk=self.ali.pk).update(taux_horaire=3500)          # le taux change ensuite
        TempsPasse.objects.create(ordre=ot, technicien=Technicien.objects.get(pk=self.ali.pk), date=date(2026, 3, 4), heures=2)
        self.assertEqual(([t.taux_horaire for t in ot.temps.all()], ot.heures_passees()), ([3000, 3500], D('4.5')))
        self.assertEqual(ind.cout_ot(ot), {'main_oeuvre': 14500, 'pieces': 0, 'sous_traitance': 0, 'total': 14500})

    def test_l_urgence_se_demarre_sans_planification_par_le_premier_technicien(self):
        ot = self.ot(priorite='URGENTE', statut='PLANIFIE', date_prevue=date(2026, 3, 2))
        Technicien.objects.filter(pk=self.ali.pk).update(actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'technicien'):
            s.demarrer(ot, self.tech)                                     # un technicien sorti de l'équipe ne la prend plus
        Technicien.objects.filter(pk=self.ali.pk).update(actif=True)
        s.demarrer(ot, self.tech)
        self.assertEqual((ot.technicien, ot.statut), (self.ali, 'EN_COURS'))

    def test_seul_un_ot_non_demarre_s_annule_et_avec_un_motif(self):
        ot = self.ot()
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.annuler(ot, self.resp, {})
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.annuler(ot, self.tech, {'motif': 'Doublon'})
        s.annuler(ot, self.resp, {'motif': 'Doublon de l\'OT de la veille'})
        ot.refresh_from_db()
        self.assertEqual(ot.statut, 'ANNULE')
        en_cours = self.planifie()
        s.demarrer(en_cours, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'démarré'):
            s.annuler(en_cours, self.resp, {'motif': 'Trop tard'})


class Pieces(Base):
    """RG-10.2 — pièces réservées à la planification, sorties du magasin à l'exécution, demande d'achat si indisponibles."""

    def test_la_planification_reserve_les_pieces_disponibles(self):
        premier = self.planifie(self.pieces(self.ot(), (self.roulement, 4)))
        self.assertEqual((premier.statut, s.disponible(self.roulement, self.magasin)), ('PLANIFIE', 6))
        self.assertEqual(s.disponible(self.roulement, self.magasin, sauf=premier), 10)
        second = self.planifie(self.pieces(self.ot(equipement=self.presse), (self.roulement, 6)))
        self.assertEqual((second.statut, s.disponible(self.roulement, self.magasin)), ('PLANIFIE', 0))

    def test_une_piece_indisponible_declenche_une_demande_d_achat_et_l_attente(self):
        ot = self.planifie(self.pieces(self.ot(), (self.roulement, 12), (self.joint, 2)))
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual((ot.statut, da.statut, da.entrepot, da.date_besoin, [(l.article, l.quantite) for l in da.lignes.all()]),
                         ('ATTENTE_PIECE', 'SOUMISE', self.magasin, date(2026, 3, 3), [(self.roulement, 2), (self.joint, 2)]))   # 12 − 10 en stock
        self.assertIn(ot.numero, da.objet)
        self.assertEqual(s.disponible(self.roulement, self.magasin), 10)        # en attente, il ne retient rien
        with self.assertRaisesMessage(ErreurMetier, 'Joint de brûleur'):
            s.verifier_pieces(ot, self.tech)
        self.acheter(da)                                                        # la réception libère l'OT
        ot.refresh_from_db()
        self.assertEqual((ot.statut, stock(article=self.joint, entrepot=self.magasin)[0]), ('PLANIFIE', 2))

    def test_la_consommation_sort_les_pieces_sur_le_centre_de_l_equipement(self):
        ot = self.planifie(self.pieces(self.ot(equipement=self.bruleur), (self.roulement, 4)))
        s.demarrer(ot, self.tech)
        self.assertEqual(s.sortir_pieces(ot, self.tech), f'Pièces sorties du magasin : {ot.sorties.get().numero}.')
        sortie = ot.sorties.get()
        self.assertEqual((sortie.statut, sortie.entrepot, sortie.centre_cout, [(l.article, l.quantite, l.valeur) for l in sortie.lignes.all()]),
                         ('VALIDE', self.magasin, self.maint, [(self.roulement, 4, 74000)]))
        self.assertEqual(stock(article=self.roulement, entrepot=self.magasin)[0], 6)
        imputation = EcritureAnalytique.objects.filter(piece=sortie.numero, centre_cout=self.maint)
        self.assertEqual(sum(e.montant for e in imputation), 74000)              # la consommation à l'axe de l'équipement
        self.assertEqual([(p.article, p.quantite_sortie(), p.reste()) for p in ot.pieces.all()], [(self.roulement, 4, 0)])
        self.assertEqual(ind.cout_ot(ot)['pieces'], 74000)
        with self.assertRaisesMessage(ErreurMetier, 'Aucune pièce'):
            s.sortir_pieces(ot, self.tech)

    def test_une_rupture_en_cours_d_intervention_met_l_ot_en_attente_jusqu_a_la_reception(self):
        ot = self.planifie(self.pieces(self.ot(), (self.roulement, 4)))
        s.demarrer(ot, self.tech)
        PieceOT.objects.create(ordre=ot, article=self.joint, quantite_prevue=1)        # découverte en démontant
        message = s.sortir_pieces(ot, self.tech)
        self.assertIn('demande d\'achat', message)
        self.assertEqual([(l.article.code, l.quantite) for l in ot.sorties.get().lignes.all()], [('ROUL-6308', 4)])
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual((ot.statut, [(p.article.code, p.quantite_sortie()) for p in ot.pieces.order_by('id')]),
                         ('ATTENTE_PIECE', [('ROUL-6308', 4), ('JOINT-BR', 0)]))
        self.acheter(da)
        ot.refresh_from_db()
        self.assertEqual(ot.statut, 'EN_COURS')                                 # l'intervention reprend où elle était
        s.sortir_pieces(ot, self.tech)
        self.assertEqual([p.reste() for p in ot.pieces.all()], [0, 0])

    def test_une_sortie_partielle_demande_le_juste_complement(self):
        ot = self.ot()
        self.pieces(ot, (self.roulement, 12))
        ot.technicien, ot.date_prevue, ot.statut = self.ali, date(2026, 3, 2), 'EN_COURS'    # en cours, sans réservation préalable
        ot.save()
        s.sortir_pieces(ot, self.tech)
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual(([(l.quantite) for l in ot.sorties.get().lignes.all()], [(l.article, l.quantite) for l in da.lignes.all()]),
                         ([10], [(self.roulement, 2)]))

    def test_ce_qui_est_deja_commande_pour_l_ot_ne_se_redemande_pas(self):
        """La demande d'un OT ne compte que ses propres commandes : un réapprovisionnement du magasin ne la remplace pas."""
        self.commander(s.demande_achat('Réapprovisionnement des joints', self.magasin, [(self.joint, 5)]))   # commandés, pas reçus
        s.demande_achat('Réapprovisionnement des joints', self.magasin, [(self.joint, 5)])                  # demandés
        ot = self.planifie(self.pieces(self.ot(), (self.joint, 2)))
        premiere = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual([(l.article, l.quantite) for l in premiere.lignes.all()], [(self.joint, 2)])
        mouvement(date(2026, 3, 2), self.joint, self.magasin, 2, 50000, 'TRANSFERT', 'Reçu d\'un autre site')
        s.verifier_pieces(ot, self.tech)                                  # arrivé par un autre chemin
        mouvement(date(2026, 3, 2), self.joint, self.magasin, -2, -50000, 'CASSE', 'Joints abîmés au déballage')
        s.demarrer(ot, self.tech)
        message = s.sortir_pieces(ot, self.tech)
        self.assertEqual((ot.statut, DemandeAchat.objects.filter(ordre_travail=ot).count()), ('ATTENTE_PIECE', 1))
        self.assertIn('déjà en commande', message)

    def test_les_pieces_recues_liberent_d_abord_l_intervention_la_plus_proche(self):
        tardive = self.planifie(self.pieces(self.ot(), (self.joint, 2)), jour=date(2026, 3, 20))
        proche = self.planifie(self.pieces(self.ot(equipement=self.presse), (self.joint, 2)), jour=date(2026, 3, 5))
        self.assertEqual((tardive.statut, proche.statut), ('ATTENTE_PIECE', 'ATTENTE_PIECE'))
        en_cours = self.planifie(self.ot(type=self.ameliorative))
        s.demarrer(en_cours, self.tech)
        mouvement(date(2026, 3, 2), self.joint, self.magasin, 2, 50000, 'RECEPTION', 'Deux joints')
        s.liberer_ot_en_attente()
        tardive.refresh_from_db()
        proche.refresh_from_db()
        en_cours.refresh_from_db()
        self.assertEqual((proche.statut, tardive.statut, en_cours.statut), ('PLANIFIE', 'ATTENTE_PIECE', 'EN_COURS'))

    def test_les_reservations_d_un_autre_site_ne_pesent_pas_sur_ce_magasin(self):
        u2 = Usine.objects.get(code='U02')
        mouvement(date(2026, 2, 1), self.roulement, Entrepot.objects.get(code='U02-MAGA'), 5, 92500, 'STOCK-INIT', 'Stock initial')
        ge = Equipement.objects.create(code='GE-02', designation='Groupe électrogène usine 2', niveau='MACHINE', usine=u2,
                                       centre_cout=self.maint)
        self.planifie(self.pieces(self.ot(equipement=ge), (self.roulement, 3)))
        self.assertEqual((s.disponible(self.roulement, self.magasin), s.disponible(self.roulement, Entrepot.objects.get(code='U02-MAGA'))),
                         (10, 2))

    def test_une_piece_d_un_equipement_d_un_autre_site_sort_de_son_magasin(self):
        u2 = Usine.objects.get(code='U02')
        ge = Equipement.objects.create(code='GE-02', designation='Groupe électrogène usine 2', niveau='MACHINE', usine=u2,
                                       centre_cout=self.maint)
        ot = self.planifie(self.pieces(self.ot(equipement=ge), (self.roulement, 1)))
        self.assertEqual((ot.statut, DemandeAchat.objects.get(ordre_travail=ot).entrepot.code), ('ATTENTE_PIECE', 'U02-MAGA'))

    def test_un_bon_de_sortie_en_preparation_ne_compte_pas(self):
        from achats.models import LigneSortie, SortieStock
        ot = self.pieces(self.planifie(), (self.roulement, 2))
        bon = SortieStock.objects.create(date=date(2026, 3, 3), entrepot=self.magasin, centre_cout=self.maint, ordre_travail=ot)
        LigneSortie.objects.create(sortie=bon, article=self.roulement, quantite=2)
        piece = ot.pieces.get()
        self.assertEqual((piece.quantite_sortie(), piece.reste(), ot.cout_pieces()), (0, 2, 0))


class Demandes(Base):
    """§ 10.5 — la demande d'intervention corrective et sa qualification."""

    def demande(self, **champs):
        return DemandeIntervention.objects.create(**{'equipement': self.sechoir, 'symptome': 'Le brûleur s\'éteint en cours de cycle',
                                                     'urgence': 'URGENTE', 'arret': True, 'emetteur': self.prod,
                                                     'date': heure(2026, 3, 2, 6, 30), **champs})

    def test_un_equipement_critique_a_l_arret_est_traite_en_urgence(self):
        di = self.demande()
        self.assertEqual((di.numero, self.etat(self.sechoir)), ('DI-2026-0001', 'À l\'arrêt'))       # signalé à l'arrêt
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.accepter(di, self.tech)
        self.assertIn('urgence', s.accepter(di, self.resp))
        ot = di.ordre
        self.assertEqual((di.statut, di.qualifie_par, ot.origine, ot.type, ot.priorite, ot.statut, ot.date_prevue, ot.arret_debut,
                          ot.description),
                         ('ACCEPTEE', self.resp, 'DEMANDE', self.corrective, 'URGENTE', 'PLANIFIE', date(2026, 3, 2),
                          heure(2026, 3, 2, 6, 30), 'Le brûleur s\'éteint en cours de cycle'))
        self.assertEqual(self.etat(self.sechoir), 'À l\'arrêt')                     # jusqu'à la remise en service

    def test_une_demande_se_numerote_a_l_annee_de_son_signalement(self):
        di = self.demande(date=heure(2025, 12, 31, 23, 30))
        self.assertEqual(di.numero, 'DI-2025-0001')

    def test_une_demande_ordinaire_devient_un_ot_a_planifier(self):
        di = self.demande(equipement=self.presse, urgence='NORMALE', arret=False, symptome='Fuite d\'huile au vérin')
        self.assertEqual(self.etat(self.presse), 'En service')           # signalée en marche : la presse tourne encore
        s.accepter(di, self.resp, {'type': self.ameliorative.pk})
        ot = di.ordre
        self.assertEqual((ot.statut, ot.priorite, ot.type, ot.arret_debut), ('A_PLANIFIER', 'NORMALE', self.ameliorative, None))

    def test_seul_un_type_actif_qualifie_la_demande(self):
        TypeMaintenance.objects.filter(pk=self.ameliorative.pk).update(actif=False)
        di = self.demande(equipement=self.presse, urgence='NORMALE', arret=False)
        s.accepter(di, self.resp, {'type': self.ameliorative.pk})
        self.assertEqual(di.ordre.type, self.corrective)                  # le type retiré ne se choisit plus
        TypeMaintenance.objects.filter(famille='CORRECTIF').update(actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'corrective'):
            s.accepter(self.demande(equipement=self.presse, urgence='NORMALE', arret=False), self.resp)

    def test_l_urgence_declaree_releve_la_priorite(self):
        for criticite, urgence, attendu in (('SECONDAIRE', 'NORMALE', 'BASSE'), ('SECONDAIRE', 'URGENTE', 'NORMALE'),
                                            ('IMPORTANT', 'URGENTE', 'HAUTE'), ('CRITIQUE', 'NORMALE', 'HAUTE'),
                                            ('CRITIQUE', 'URGENTE', 'URGENTE')):
            Equipement.objects.filter(pk=self.presse.pk).update(criticite=criticite)
            di = self.demande(equipement=Equipement.objects.get(pk=self.presse.pk), urgence=urgence, arret=False)
            s.accepter(di, self.resp)
            self.assertEqual((criticite, urgence, di.ordre.priorite, di.ordre.statut), (criticite, urgence, attendu, 'A_PLANIFIER'))

    def test_l_ot_annule_d_une_panne_signalee_ne_compte_plus(self):
        di = self.demande()
        s.accepter(di, self.resp)
        s.annuler(di.ordre, self.resp, {'motif': 'Fausse alerte : redémarré par l\'opérateur'})
        mars = ind.fiabilite(self.sechoir, date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual((mars['arrets'], mars['pannes'], self.etat(self.sechoir)), (0, 0, 'En service'))

    def test_un_rejet_se_motive_et_seule_une_demande_nouvelle_se_qualifie(self):
        di = self.demande()
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.rejeter(di, self.resp, {})
        s.rejeter(di, self.resp, {'motif': 'Arrêt volontaire pour nettoyage, pas de panne'})
        di.refresh_from_db()
        self.assertEqual((di.statut, di.motif_rejet, self.etat(self.sechoir)), ('REJETEE', 'Arrêt volontaire pour nettoyage, pas de panne', 'En service'))
        for decision in (s.accepter, s.rejeter):
            with self.assertRaisesMessage(ErreurMetier, 'qualifiée'):
                decision(di, self.resp, {'motif': 'x'})


class Indicateurs(Base):
    """§ 10.7 — coûts consolidés et indicateurs de fiabilité de mars 2026 sur le séchoir 1 (trois postes de huit heures
    par jour : 744 heures requises). Deux pannes (arrêts de 5 h et 3 h, réparations de 4 h et 2 h 30) et une révision
    préventive (arrêt de 4 h)."""

    def setUp(self):
        super().setUp()
        self.a(2026, 3, 1, 0, 0)
        self.panne1 = self.fait(self.corrective, (2026, 3, 3, 6), (2026, 3, 3, 7), (2026, 3, 3, 11), (2026, 3, 3, 11), self.ali, 4,
                                pieces=2, equipement=self.bruleur)
        self.panne2 = self.fait(self.corrective, (2026, 3, 17, 14), (2026, 3, 17, 14, 30), (2026, 3, 17, 17), (2026, 3, 17, 17), self.ali,
                                D('2.5'))
        self.revision = self.fait(self.systematique, (2026, 3, 10, 8), (2026, 3, 10, 8), (2026, 3, 10, 12), (2026, 3, 10, 12), self.didier,
                                  4, pieces=1)
        self.fait(self.corrective, (2026, 2, 26, 8), (2026, 2, 26, 8), (2026, 2, 26, 10), (2026, 2, 26, 10), self.ali, 2)   # février

    def fait(self, type_, arret, debut, fin, remise, technicien, heures, pieces=0, equipement=None):
        ot = self.ot(type=type_, equipement=equipement or self.sechoir, technicien=technicien, date_prevue=date(*debut[:3]),
                     statut='EN_COURS', arret_debut=heure(*arret), debut=heure(*debut), fin=heure(*fin), arret_fin=heure(*remise),
                     cause=self.usure, remede='Remis en état')
        TempsPasse.objects.create(ordre=ot, technicien=technicien, date=date(*debut[:3]), heures=heures)
        if pieces:
            self.pieces(ot, (self.roulement, pieces))
            self.a(*debut)
            s.sortir_pieces(ot, self.tech)
        OrdreTravail.objects.filter(pk=ot.pk).update(statut='CLOTURE')
        return OrdreTravail.objects.get(pk=ot.pk)

    def test_le_cout_de_l_ot_cumule_main_d_oeuvre_et_pieces(self):
        self.assertEqual(ind.cout_ot(self.panne1), {'main_oeuvre': 12000, 'pieces': 37000, 'sous_traitance': 0, 'total': 49000})
        self.assertEqual(self.panne1.cout_total(), 49000)

    def test_les_couts_se_consolident_dans_l_arborescence_et_par_periode(self):
        from achats.models import LigneSortie, SortieStock
        bon = SortieStock.objects.create(date=date(2026, 3, 20), entrepot=self.magasin, centre_cout=CentreCout.objects.get(code='ADMIN'))
        LigneSortie.objects.create(sortie=bon, article=self.roulement, quantite=1)          # une sortie sans OT
        acs.valider_sortie(bon, self.admin)
        prelavage = CentreCharge.objects.get(usine=self.u1, code='CC01')
        laveuse = Equipement.objects.create(code='LAV-01', designation='Laveuse', niveau='MACHINE', usine=self.u1, atelier=prelavage,
                                            centre_cout=self.maint)
        TempsPasse.objects.create(ordre=self.ot(equipement=laveuse), technicien=self.ali, date=date(2026, 3, 25), heures=1)
        mars = ind.couts(date(2026, 3, 1), date(2026, 3, 31))
        par_code = {l['equipement'].code: (l['main_oeuvre'], l['pieces'], l['total']) for l in mars['equipements']}
        self.assertEqual(par_code, {'SECH-01-BR': (12000, 37000, 49000), 'SECH-01': (39500, 55500, 95000),
                                    'L-SECH1': (39500, 55500, 95000), 'LAV-01': (3000, 0, 3000)})
        self.assertEqual([(l['atelier'], l['total']) for l in mars['ateliers']], [(prelavage, 3000), (self.zone_seche, 95000)])
        self.assertEqual([(l['usine'], l['total']) for l in mars['sites']], [(self.u1, 98000)])
        self.assertEqual(mars['total'], 98000)
        fevrier = ind.couts(date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual(fevrier['total'], 6000)

    def test_disponibilite_mtbf_mttr_et_ratio_preventif(self):
        mars = ind.fiabilite(self.sechoir, date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual((mars['requis'], mars['arrets'], mars['marche'], mars['pannes'], mars['preventifs'], mars['correctifs']),
                         (744, 12, 732, 2, 1, 2))
        self.assertEqual((mars['disponibilite'], mars['mtbf'], mars['mttr'], mars['ratio_preventif']),
                         (D('98.4'), D('366'), D('3.25'), D('33.3')))
        self.assertEqual(ind.fiabilite(self.presse, date(2026, 3, 1), date(2026, 3, 31))['mtbf'], None)    # aucune panne

    def test_une_reparation_en_cours_compte_comme_panne_mais_pas_dans_le_mttr(self):
        self.ot(type=self.corrective, statut='EN_COURS', arret_debut=heure(2026, 3, 30, 8), debut=heure(2026, 3, 30, 9))
        self.a(2026, 3, 31, 0, 0)
        mars = ind.fiabilite(self.sechoir, date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual((mars['pannes'], mars['mttr'], mars['arrets']), (3, D('3.25'), 28))      # 12 h + l'arrêt en cours, 16 h

    def test_une_panne_compte_a_l_instant_de_l_arret(self):
        self.ot(type=self.corrective, statut='PLANIFIE', arret_debut=heure(2026, 3, 31, 22))          # pas encore démarrée
        self.ot(type=self.corrective, statut='CLOTURE', arret_debut=heure(2026, 2, 28, 23), debut=heure(2026, 3, 1, 6),
                fin=heure(2026, 3, 1, 8), arret_fin=heure(2026, 3, 1, 8))                             # arrêtée en février
        self.a(2026, 4, 1, 0, 0)
        mars = ind.fiabilite(self.sechoir, date(2026, 3, 1), date(2026, 3, 31))
        fevrier = ind.fiabilite(self.sechoir, date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual((mars['pannes'], fevrier['pannes']), (3, 2))

    def test_l_arret_a_cheval_sur_deux_mois_se_partage(self):
        ot = self.ot(type=self.corrective, statut='CLOTURE', arret_debut=heure(2026, 3, 31, 20), arret_fin=heure(2026, 4, 1, 6),
                     debut=heure(2026, 3, 31, 21), fin=heure(2026, 4, 1, 6))
        self.assertEqual(ot.duree_arret(), 10)
        self.assertEqual(ind.fiabilite(self.sechoir, date(2026, 3, 1), date(2026, 3, 31))['arrets'], 16)    # 12 + 4 h en mars
        self.assertEqual(ind.fiabilite(self.sechoir, date(2026, 4, 1), date(2026, 4, 30))['arrets'], 6)

    def test_le_plan_de_charge_couvre_six_semaines_tout_juste(self):
        self.a(2026, 3, 2, 8, 0)                                          # un lundi
        self.ot(technicien=self.ali, date_prevue=date(2026, 3, 4), duree_estimee=3, statut='PLANIFIE')           # un mercredi
        derniere = self.ot(technicien=self.didier, date_prevue=date(2026, 4, 12), duree_estimee=2, statut='PLANIFIE')   # 6e dimanche
        self.ot(technicien=self.didier, date_prevue=date(2026, 4, 13), duree_estimee=5, statut='PLANIFIE')              # au-delà
        PlanPreventif.objects.create(equipement=self.presse, libelle='Dans l\'horizon', type=self.systematique, periodicite=1,
                                     unite_periode='MOIS', prochaine_echeance=date(2026, 4, 12), duree_estimee=1)
        PlanPreventif.objects.create(equipement=self.presse, libelle='Au-delà', type=self.systematique, periodicite=1,
                                     unite_periode='MOIS', prochaine_echeance=date(2026, 4, 13), duree_estimee=1)
        PlanPreventif.objects.create(equipement=self.presse, libelle='Plan suspendu', type=self.systematique, periodicite=1,
                                     unite_periode='MOIS', prochaine_echeance=date(2026, 3, 20), duree_estimee=1, actif=False)
        retire = Equipement.objects.create(code='SECH-09', designation='Séchoir retiré', niveau='MACHINE', parent=self.ligne, actif=False)
        PlanPreventif.objects.create(equipement=retire, libelle='Machine retirée', type=self.systematique, periodicite=1,
                                     unite_periode='MOIS', prochaine_echeance=date(2026, 3, 20), duree_estimee=1)
        bornes = [self.ot(statut='PLANIFIE', date_prevue=date(2026, 3, 2), arret_prevu_debut=debut, arret_prevu_fin=fin)
                  for debut, fin in ((heure(2026, 4, 12, 22), heure(2026, 4, 13, 4)), (heure(2026, 2, 28, 20), heure(2026, 3, 2, 6)))]
        charge = ind.plan_de_charge(date(2026, 3, 2))
        self.assertEqual(ind.plan_de_charge(date(2026, 3, 4))['lundis'][0], date(2026, 3, 2))         # la semaine commence le lundi
        self.assertEqual([l['technicien'] for l in charge['lignes']][:2], [self.ali, self.didier])
        self.assertEqual(charge['lignes'][0]['semaines'][0], 3)
        self.assertEqual(set(bornes) <= set(charge['arrets']), True)           # arrêts qui touchent les bornes de l'horizon
        didier = next(l for l in charge['lignes'] if l['technicien'] == self.didier)
        self.assertEqual((didier['semaines'], charge['lundis'][-1] <= derniere.date_prevue), ([0, 0, 0, 0, 0, 2], True))
        self.assertEqual([p.libelle for p in charge['echeances']], ['Dans l\'horizon'])
        avant = self.ot(statut='A_PLANIFIER', date_prevue=date(2026, 3, 20))
        apres = self.ot(statut='A_PLANIFIER', date_prevue=date(2026, 3, 10))
        ordres = ind.plan_de_charge(date(2026, 3, 2))['ordres']
        self.assertLess(ordres.index(apres), ordres.index(avant))           # même priorité : la date la plus proche d'abord

    def test_la_disponibilite_des_postes_ne_montre_que_les_arrets_a_venir(self):
        from production.models import PosteCharge
        self.ot(statut='PLANIFIE', date_prevue=date(2026, 4, 2), arret_prevu_debut=heure(2026, 4, 2, 6), arret_prevu_fin=heure(2026, 4, 2, 9))
        self.ot(statut='PLANIFIE', date_prevue=date(2026, 4, 3))                                   # sans arrêt
        self.ot(statut='ANNULE', arret_prevu_debut=heure(2026, 4, 5, 6), arret_prevu_fin=heure(2026, 4, 5, 9))
        self.ot(equipement=self.presse, statut='PLANIFIE', arret_prevu_debut=heure(2026, 4, 6, 6), arret_prevu_fin=heure(2026, 4, 6, 9))
        Equipement.objects.create(code='SECH-09', designation='Séchoir retiré', niveau='MACHINE', parent=self.ligne, actif=False,
                                  poste_charge=PosteCharge.objects.get(centre=self.zone_seche, code='PCC03-02'))
        lignes = ind.disponibilite_postes()
        self.assertEqual([(l['equipement'].code, [ot.arret_prevu_debut for ot in l['arrets']]) for l in lignes],
                         [('SECH-01', [heure(2026, 4, 2, 6)])])

    def test_les_causes_recurrentes(self):
        self.ot(type=self.corrective, statut='ANNULE', cause=self.usure, arret_debut=heure(2026, 3, 20, 8))
        self.assertEqual([(l['cause'], l['nombre'], l['arret'], l['equipements'])
                          for l in ind.causes_recurrentes(date(2026, 3, 1), date(2026, 3, 31))],
                         [(self.usure, 2, 8, {'Brûleur du séchoir 1', 'Séchoir 1'})])

    def test_sans_immobilisation_rien_a_arbitrer(self):
        self.a(2026, 3, 31, 18, 0)
        self.assertEqual(ind.arbitrage(self.sechoir), {'cout_12_mois': 101000, 'valeur': None, 'vnc': None, 'a_etudier': False})

    def test_le_tableau_de_fiabilite_par_site(self):
        Equipement.objects.create(code='GE-02', designation='Groupe usine 2', niveau='MACHINE', usine=Usine.objects.get(code='U02'),
                                  centre_cout=self.maint)
        Equipement.objects.create(code='GE-03', designation='Ancien groupe', niveau='MACHINE', usine=self.u1, centre_cout=self.maint,
                                  actif=False)
        tous = [l['equipement'].code for l in ind.tableau_fiabilite(date(2026, 3, 1), date(2026, 3, 31))]
        u2 = [l['equipement'].code for l in ind.tableau_fiabilite(date(2026, 3, 1), date(2026, 3, 31), Usine.objects.get(code='U02'))]
        self.assertEqual((sorted(tous), u2), (['GE-02', 'PRESSE-01', 'SECH-01'], ['GE-02']))

    def test_l_arbitrage_reparer_ou_remplacer_compare_au_bien_immobilise(self):
        from immobilisations.models import CategorieImmobilisation, Immobilisation
        immo = Immobilisation.objects.create(designation='Séchoir 1', categorie=CategorieImmobilisation.objects.get(code='MATERIEL'),
                                             valeur=80000, date_acquisition=date(2020, 1, 1), usine=self.u1)
        Equipement.objects.filter(pk=self.sechoir.pk).update(immobilisation=immo)
        sechoir = Equipement.objects.get(pk=self.sechoir.pk)
        ancienne = self.ot(statut='CLOTURE', debut=heure(2025, 3, 31, 8), fin=heure(2025, 3, 31, 9))
        TempsPasse.objects.create(ordre=ancienne, technicien=self.ali, date=date(2025, 3, 31), heures=1)   # il y a un an tout juste
        self.a(2026, 3, 31, 18, 0)
        arbitrage = ind.arbitrage(sechoir)
        self.assertEqual((arbitrage['cout_12_mois'], arbitrage['valeur'], arbitrage['vnc'], arbitrage['a_etudier']), (101000, 80000, 80000, True))
        Immobilisation.objects.filter(pk=immo.pk).update(valeur=101000)
        self.assertFalse(ind.arbitrage(Equipement.objects.get(pk=self.sechoir.pk))['a_etudier'])     # au niveau de la valeur nette


class PiecesCritiques(Base):
    """§ 10.8 — état des pièces critiques et alertes de réapprovisionnement."""

    def test_une_piece_critique_sous_son_minimum_se_reapprovisionne_une_fois(self):
        critique = PieceCritique.objects.create(article=self.roulement, usine=self.u1, stock_minimum=8, quantite_reappro=20)
        critique.equipements.add(self.sechoir)
        ailleurs = Entrepot.objects.get(code='U02-MAGA')                  # demandé, puis commandé, pour l'usine 2 : pas ici
        da = s.demande_achat('Roulements pour l\'usine 2', ailleurs, [(self.roulement, 7)])
        self.assertEqual((s.en_commande(self.roulement, ailleurs), s.en_commande(self.roulement, self.magasin)), (7, 0))
        acs.approuver_demande(da, self.admin)
        offre = Offre.objects.create(demande=da, fournisseur=self.fournisseur, date=date(2026, 3, 3))
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=18000)
        acs.retenir_offre(offre, self.admin)
        self.assertEqual((s.en_commande(self.roulement, ailleurs), s.en_commande(self.roulement, self.magasin)), (7, 0))
        refusee = da.commandes.get()
        acs.soumettre_commande(refusee)
        acs.refuser_commande(refusee, self.admin)                         # une commande refusée n'arrivera pas
        self.assertEqual(s.en_commande(self.roulement, ailleurs), 0)
        self.assertEqual([(l['stock'], l['reserve'], l['disponible'], l['alerte']) for l in ind.pieces_critiques()], [(10, 0, 10, False)])
        PieceCritique.objects.filter(pk=critique.pk).update(stock_minimum=10)
        self.assertFalse(ind.pieces_critiques()[0]['alerte'])                # au minimum tout juste
        PieceCritique.objects.filter(pk=critique.pk).update(stock_minimum=8)
        self.planifie(self.pieces(self.ot(), (self.roulement, 4)))
        self.assertEqual({l: n for l, n, _ in ind.taches(self.resp) if n}['Pièces critiques à réapprovisionner'], 1)
        ligne, = ind.pieces_critiques()
        self.assertEqual((ligne['stock'], ligne['reserve'], ligne['disponible'], ligne['alerte'], ligne['en_commande']), (10, 4, 6, True, 0))
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            s.reapprovisionner(critique, self.tech)
        s.reapprovisionner(critique, self.resp)
        da = DemandeAchat.objects.get(lignes__article=self.roulement, entrepot=self.magasin)
        self.assertEqual((da.statut, da.entrepot, [(l.article, l.quantite) for l in da.lignes.all()]), ('SOUMISE', self.magasin, [(self.roulement, 20)]))
        self.assertEqual(ind.pieces_critiques()[0]['en_commande'], 20)
        with self.assertRaisesMessage(ErreurMetier, 'déjà'):
            s.reapprovisionner(critique, self.resp)
        self.assertEqual(ind.pieces_critiques()[0]['alerte'], True)                 # toujours sous le minimum, mais commandée
        self.assertNotIn('Pièces critiques à réapprovisionner', {l: n for l, n, _ in ind.taches(self.resp) if n})


class Taches(Base):
    """Ce que la maintenance attend de chacun, à l'accueil."""

    def test_les_taches_suivent_le_circuit(self):
        taches = lambda u: {libelle: n for libelle, n, _ in ind.taches(u) if n}         # noqa: E731
        di = DemandeIntervention.objects.create(equipement=self.sechoir, symptome='Vibrations', urgence='NORMALE', arret=False,
                                                emetteur=self.prod, date=heure(2026, 3, 2, 7))
        self.assertEqual((taches(self.resp), taches(self.tech), taches(self.prod)),
                         ({'Demandes d\'intervention à qualifier': 1}, {}, {}))
        s.accepter(di, self.resp)
        self.assertEqual(taches(self.resp), {'Ordres de travail à planifier': 1})
        self.planifie(di.ordre)
        self.assertEqual((taches(self.resp), taches(self.tech)), ({}, {'Ordres de travail à exécuter': 1}))
        ot = di.ordre
        s.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 2), heures=1)
        ot.cause, ot.remede = self.usure, 'Resserrage'
        ot.save()
        s.terminer(ot, self.tech)
        self.assertEqual((taches(self.resp), taches(self.tech)), ({'Ordres de travail terminés à clôturer': 1}, {}))
        PlanPreventif.objects.create(equipement=self.sechoir, libelle='Graissage', type=self.systematique, periodicite=1,
                                     unite_periode='MOIS', prochaine_echeance=date(2026, 3, 5), duree_estimee=1)
        self.assertEqual(taches(self.resp)['Plans préventifs arrivés à échéance'], 1)
        self.ot(priorite='URGENTE', statut='PLANIFIE', date_prevue=date(2026, 3, 2))           # sans technicien
        self.assertNotIn('Ordres de travail à exécuter', taches(self.admin))      # l'administrateur n'est pas technicien
