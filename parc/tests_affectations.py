"""Tests du module 11, deuxième livraison : affectations des conducteurs et des véhicules, incidents et ordres de mission
(§ 11.5, RG-11.4 à RG-11.6). Le camion 4521 JK 01 et son conducteur Ibrahim Sanogo partent en tournée de collecte dans le
bassin d'Aboisso, le lundi 2 mars 2026."""
from datetime import date

from core.models import CentreCout, ErreurMetier, Tiers
from gestion.models import UniteOeuvre
from maintenance.models import DemandeIntervention
from parc import affectations as pa
from parc.models import Affectation, DocumentVehicule, Incident, Vehicule
from parc.tests import Base, heure
from rh import services as rs
from rh.models import CategoriePro, Contrat, OrdreMission, Poste


class Contexte(Base):
    """Les deux conducteurs ont un contrat de travail ; le camion et le chariot ont leurs documents en règle."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.col_aboisso = CentreCout.objects.create(code='COL-ABOISSO', libelle='Collecte — bassin d\'Aboisso', zone=cls.aboisso)
        poste = Poste.objects.create(code='CHAUF', intitule='Chauffeur poids lourd', categorie=CategoriePro.objects.get(code='EMPLOYE'))
        for salarie in (cls.ibrahim, cls.kone):
            rs.activer_contrat(Contrat.objects.create(salarie=salarie, type='CDI', date_debut=date(2024, 1, 2), poste=poste,
                                                      salaire_base=180000))

    def setUp(self):
        super().setUp()
        for vehicule in (self.camion, self.chariot):
            for t in vehicule.types_requis().filter(obligatoire=True):
                self.document(t.code, date(2026, 1, 1), date(2026, 12, 31) if t.a_echeance else None, vehicule=vehicule)

    def affectation(self, **champs):
        return Affectation.objects.create(**{
            'type_mission': 'COLLECTE', 'vehicule': self.camion, 'conducteur': self.ibrahim, 'zone': self.aboisso,
            'destination': 'Bassin d\'Aboisso', 'itineraire': 'Usine 1 — Aboisso — Maféré — Usine 1',
            'depart_prevu': heure(2026, 3, 2, 7, 0), 'retour_prevu': heure(2026, 3, 2, 18, 0), **champs})


class Affectations(Contexte):

    def test_la_tournee_part_et_revient_avec_son_kilometrage(self):
        aff = self.affectation()
        self.assertEqual((aff.numero, aff.statut, aff.mode, aff.beneficiaire), ('AFF-2026-0001', 'PLANIFIEE', 'PROPRE', self.col_aboisso))
        self.assertEqual(self.affectation(depart_prevu=heure(2027, 1, 4, 6, 0), retour_prevu=heure(2027, 1, 4, 18, 0)).numero,
                         'AFF-2027-0001')                                  # numérotée à la date de son départ
        CentreCout.objects.create(code='A-CAMION', libelle='Camion d\'Aboisso', type='INDIRECT', zone=self.aboisso)
        CentreCout.objects.create(code='AA-COLLECTE', libelle='Ancienne collecte d\'Aboisso', zone=self.aboisso, actif=False)
        self.assertEqual(self.affectation().beneficiaire, self.col_aboisso)  # le centre principal en activité de la zone
        self.assertEqual(pa.demarrer(aff, self.parc, {'km': '84 050', 'heure': '07:10'}),
                         'Affectation AFF-2026-0001 en cours : départ à 07:10, 84 050 km.')
        aff.refresh_from_db()
        self.assertEqual((aff.statut, aff.depart_reel, aff.km_depart, self.camion.releve()),
                         ('EN_COURS', heure(2026, 3, 2, 7, 10), 84050, 84050))
        self.a(2026, 3, 2, 17, 45)
        self.assertEqual(pa.terminer(aff, self.parc, {'km': '84230'}), 'Affectation AFF-2026-0001 terminée : 180 km parcourus.')
        aff.refresh_from_db()
        self.assertEqual((aff.statut, aff.retour_reel, aff.km_retour, aff.distance(), self.camion.releve()),
                         ('TERMINEE', heure(2026, 3, 2, 17, 45), 84230, 180, 84230))
        uo = UniteOeuvre.objects.get()                 # les kilomètres du camion, imputés à la collecte d'Aboisso
        self.assertEqual((uo.date, uo.charge, uo.centre, uo.quantite), (date(2026, 3, 2), self.centre_camion, self.col_aboisso, 180))

    def test_un_vehicule_d_un_centre_principal_ne_produit_pas_d_unite_d_oeuvre(self):
        Vehicule.objects.filter(pk=self.camion.pk).update(centre_cout=CentreCout.objects.get(code='PROD-U01'))
        self.camion.refresh_from_db()
        aff = self.affectation()                                              # le centre d'Aboisso en bénéficiaire
        pa.demarrer(aff, self.parc, {'km': '84050'})
        self.assertEqual(pa.terminer(aff, self.parc, {'km': '84050'}), 'Affectation AFF-2026-0001 terminée : 0 km parcourus.')
        aff = self.affectation(depart_prevu=heure(2026, 3, 2, 7, 30))
        pa.demarrer(aff, self.parc, {'km': '84050'})
        pa.terminer(aff, self.parc, {'km': '84120'})
        self.assertFalse(UniteOeuvre.objects.exists())                       # son coût n'est pas une charge à répartir

    def test_seule_une_affectation_en_cours_se_termine(self):
        aff = self.affectation()
        with self.assertRaisesMessage(ErreurMetier, 'Seule une affectation en cours se termine.'):
            pa.terminer(aff, self.parc, {'km': '84230'})
        pa.demarrer(aff, self.parc, {'km': '84050'})
        pa.terminer(aff, self.parc, {'km': '84230'})
        with self.assertRaisesMessage(ErreurMetier, 'Seule une affectation en cours se termine.'):
            pa.terminer(aff, self.parc, {'km': '84400'})

    def test_un_engin_sans_centre_beneficiaire_ne_produit_pas_d_unite_d_oeuvre(self):
        aff = self.affectation(vehicule=self.chariot, type_mission='AUTRE', zone=None, destination='Cour de l\'usine')
        self.assertIsNone(aff.beneficiaire)
        pa.demarrer(aff, self.parc, {'km': '1200'})
        self.assertEqual(pa.terminer(aff, self.parc, {'km': '1204,5'}), 'Affectation AFF-2026-0001 terminée : 4,5 h de marche.')
        self.assertFalse(UniteOeuvre.objects.exists())

    def test_les_taches_du_gestionnaire(self):
        from parc import indicateurs as ind
        retard = self.affectation(retour_prevu=heure(2026, 3, 2, 7, 30))           # le retour était prévu à 7 h 30
        self.affectation(vehicule=self.chariot, conducteur=self.kone, type_mission='AUTRE', zone=None, destination='Cour',
                         depart_prevu=heure(2026, 3, 2, 7, 45))                     # le départ était prévu à 7 h 45
        self.affectation(depart_prevu=heure(2026, 3, 3, 7, 0), retour_prevu=heure(2026, 3, 3, 18, 0))
        pa.demarrer(retard, self.parc, {'km': '84050', 'heure': '07:00'})
        taches = lambda: {l: n for l, n, _ in ind.taches(self.parc)}             # noqa: E731
        self.assertEqual([taches()[l] for l in ('Affectations à démarrer (départ prévu passé)', 'Missions en retard de retour',
                                                 'Ordres de mission à générer')], [1, 1, 0])
        pa.terminer(retard, self.parc, {'km': '84230'})
        self.assertEqual(taches()['Ordres de mission à générer'], 1)
        pa.generer_mission(retard, self.parc)
        self.assertEqual([taches()[l] for l in ('Missions en retard de retour', 'Ordres de mission à générer')], [0, 0])

    def test_un_vehicule_et_un_conducteur_ne_sont_engages_que_sur_une_affectation_a_la_fois(self):
        premiere = self.affectation()
        meme_vehicule = self.affectation(conducteur=self.kone)                 # planifier deux tournées du camion est permis
        meme_conducteur = self.affectation(vehicule=self.chariot, type_mission='AUTRE', zone=None, destination='Cour de l\'usine')
        pa.demarrer(premiere, self.parc, {'km': '84050'})
        for aff, km, message in ((meme_vehicule, '84050', '4521 JK 01 est déjà engagé sur l\'affectation AFF-2026-0001'),
                                 (meme_conducteur, '1200', 'Ibrahim Sanogo est déjà engagé sur l\'affectation AFF-2026-0001')):
            with self.subTest(aff=aff.numero), self.assertRaisesMessage(ErreurMetier, message):
                pa.demarrer(aff, self.parc, {'km': km})
        pa.terminer(premiere, self.parc, {'km': '84230'})
        pa.demarrer(meme_vehicule, self.parc, {'km': '84230'})
        pa.demarrer(meme_conducteur, self.parc, {'km': '1205'})
        self.assertEqual(Affectation.objects.filter(statut='EN_COURS').count(), 2)

    def test_un_vehicule_non_conforme_immobilise_ou_hors_parc_ne_part_pas(self):
        aff = self.affectation()
        visite = DocumentVehicule.objects.filter(vehicule=self.camion, type__code='VISITE_TECHNIQUE')
        visite.update(date_echeance=date(2026, 2, 28))
        with self.assertRaisesMessage(ErreurMetier, '4521 JK 01 n\'est pas conforme : Visite technique : échéance du 28/02/2026 dépassée.'):
            pa.demarrer(aff, self.parc, {'km': '84050'})
        visite.update(date_echeance=date(2026, 12, 31))
        DemandeIntervention.objects.create(equipement=self.camion.equipement, symptome='L\'embrayage patine', arret=True,
                                           date=heure(2026, 3, 1, 18, 0))
        with self.assertRaisesMessage(ErreurMetier, '4521 JK 01 est immobilisé'):
            pa.demarrer(aff, self.parc, {'km': '84050'})
        DemandeIntervention.objects.update(statut='REJETEE')
        Vehicule.objects.filter(pk=self.camion.pk).update(actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'hors parc'):
            pa.demarrer(Affectation.objects.get(pk=aff.pk), self.parc, {'km': '84050'})
        self.assertEqual(Affectation.objects.get(pk=aff.pk).statut, 'PLANIFIEE')

    def test_le_compteur_se_releve_au_depart_et_au_retour(self):
        aff = self.affectation()
        for data, message in (({}, 'Indiquez le compteur au départ.'), ({'km': '83 900'}, 'inférieur'),
                              ({'km': '84050', 'heure': '09:30'}, 'Le départ ne se date pas dans le futur.')):
            with self.subTest(data=data), self.assertRaisesMessage(ErreurMetier, message):
                pa.demarrer(aff, self.parc, data)
        with self.assertRaisesMessage(ErreurMetier, 'parc automobile'):
            pa.demarrer(aff, self.prod, {'km': '84050'})
        pa.demarrer(aff, self.parc, {'km': '84050', 'heure': '07:10'})
        for data, message in (({}, 'Indiquez le compteur au retour.'), ({'km': '84000'}, 'inférieur au départ'),
                              ({'km': '84230', 'heure': '07:00'}, 'Le retour suit le départ (02/03/2026 à 07:10).'),
                              ({'km': '84230', 'date': '2026-03-03'}, 'Le retour ne se date pas dans le futur.')):
            with self.subTest(data=data), self.assertRaisesMessage(ErreurMetier, message):
                pa.terminer(aff, self.parc, data)
        self.assertEqual((Affectation.objects.get(pk=aff.pk).statut, self.camion.releve()), ('EN_COURS', 84050))
        with self.assertRaisesMessage(ErreurMetier, 'Seule une affectation planifiée'):
            pa.demarrer(aff, self.parc, {'km': '84050'})

    def test_une_affectation_planifiee_s_annule(self):
        aff = self.affectation()
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            pa.annuler(aff, self.parc, {})
        self.assertIn('annulée', pa.annuler(aff, self.parc, {'motif': 'Pluies : pistes impraticables'}))
        aff.refresh_from_db()
        self.assertEqual(aff.statut, 'ANNULEE')
        with self.assertRaisesMessage(ErreurMetier, 'planifiée'):
            pa.annuler(aff, self.parc, {'motif': 'Encore'})

    def test_une_affectation_incoherente_est_ecartee(self):
        from django.core.exceptions import ValidationError
        for champs, cle in ((dict(retour_prevu=heure(2026, 3, 2, 6, 0)), 'retour_prevu'), (dict(vehicule=None), 'vehicule'),
                            (dict(conducteur=None), 'conducteur')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                Affectation(**{'type_mission': 'COLLECTE', 'vehicule': self.camion, 'conducteur': self.ibrahim, 'destination': 'Aboisso',
                               'depart_prevu': heure(2026, 3, 2, 7, 0), 'retour_prevu': heure(2026, 3, 2, 18, 0), **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        Affectation(type_mission='AUTRE', vehicule=self.camion, conducteur=self.ibrahim, destination='Pesée', depart_prevu=heure(2026, 3, 2, 7, 0),
                    retour_prevu=heure(2026, 3, 2, 7, 0)).full_clean()      # un aller-retour sans durée prévue

    def test_l_ordre_de_mission_part_au_service_rh_une_fois_la_tournee_terminee(self):
        aff = self.affectation()
        with self.assertRaisesMessage(ErreurMetier, 'une fois l\'affectation terminée'):
            pa.generer_mission(aff, self.parc)
        pa.demarrer(aff, self.parc, {'km': '84050', 'heure': '07:10'})
        self.a(2026, 3, 3, 11, 0)
        pa.terminer(aff, self.parc, {'km': '84 410'})                      # retour le lendemain
        with self.assertRaisesMessage(ErreurMetier, 'parc automobile'):
            pa.generer_mission(aff, self.prod)
        message = pa.generer_mission(aff, self.parc)
        om = OrdreMission.objects.get()
        self.assertEqual(message, f'Ordre de mission {om.numero} transmis au service RH et paie : Ibrahim Sanogo, du 02/03/2026 au '
                                  '03/03/2026.')
        self.assertEqual((om.missionnaire, om.statut, om.objet, om.destination, om.date_debut, om.date_fin, om.transport, om.vehicule,
                          om.centre_cout, om.zone),
                         (self.ibrahim, 'SOUMIS', 'Tournée de collecte — AFF-2026-0001', 'Bassin d\'Aboisso', date(2026, 3, 2),
                          date(2026, 3, 3), 'VEHICULE_SERVICE', '4521 JK 01', self.col_aboisso, self.aboisso))
        self.assertIn('Usine 1 — Aboisso — Maféré — Usine 1', om.itineraire)
        self.assertIn('84 050 km au départ, 84 410 km au retour : 360 km', om.itineraire)
        aff.refresh_from_db()
        self.assertEqual(aff.ordre_mission, om)
        with self.assertRaisesMessage(ErreurMetier, f'existe déjà : {om.numero}'):
            pa.generer_mission(aff, self.parc)

    def test_l_ordre_de_mission_refuse_par_le_module_rh_n_est_pas_cree(self):
        inconnu = Tiers.objects.create(type='SALARIE', nom='Saisonnier sans contrat')
        aff = self.affectation(conducteur=inconnu)
        pa.demarrer(aff, self.parc, {'km': '84050'})
        pa.terminer(aff, self.parc, {'km': '84230'})
        with self.assertRaisesMessage(ErreurMetier, 'n\'a pas de contrat en vigueur'):
            pa.generer_mission(aff, self.parc)
        aff.refresh_from_db()
        self.assertEqual((OrdreMission.objects.count(), aff.ordre_mission), (0, None))

    def test_un_incident_se_rattache_a_l_affectation_au_vehicule_et_au_conducteur(self):
        aff = self.affectation()
        pa.demarrer(aff, self.parc, {'km': '84050', 'heure': '07:10'})
        incident = Incident.objects.create(affectation=aff, date=heure(2026, 3, 2, 7, 50), nature='ACCIDENT', lieu='Carrefour de Maféré',
                                           description='Accrochage avec un taxi-brousse : rétroviseur et aile avant droite',
                                           declaration='NSIA-S-2026-114')
        self.assertEqual((incident.vehicule, incident.conducteur, str(incident)),
                         (self.camion, self.ibrahim, 'Accident du 02/03/2026 — 4521 JK 01'))
        self.assertEqual((list(self.camion.incidents.all()), list(aff.incidents.all())), ([incident], [incident]))
        message = pa.immobiliser(incident, self.parc)
        incident.refresh_from_db()
        di = incident.demande
        self.assertEqual((di.equipement, di.arret, di.statut, di.emetteur, self.camion.etat()),
                         (self.camion.equipement, True, 'NOUVELLE', self.parc, 'Immobilisé'))
        self.assertIn('Accrochage avec un taxi-brousse', di.symptome)
        self.assertIn(di.numero, message)
        with self.assertRaisesMessage(ErreurMetier, 'déjà'):
            pa.immobiliser(incident, self.parc)

    def test_l_incident_d_une_tournee_confiee_n_immobilise_pas_la_flotte(self):
        from core.models import Article, CategorieArticle
        transport = Article.objects.create(code='TRANSPORT-T', designation='Tournée confiée', categorie='SERVICE', unite='u',
                                           famille=CategorieArticle.objects.get(code='TRANSPORTS'))
        tournee = Affectation.objects.create(mode='EXTERNE', destination='Bonoua', article=transport, depart_prevu=heure(2026, 3, 2, 6, 0),
                                             retour_prevu=heure(2026, 3, 2, 19, 0))
        perte = Incident.objects.create(affectation=tournee, date=heure(2026, 3, 2, 7, 0), nature='SINISTRE', description='Chargement mouillé')
        self.assertEqual((perte.vehicule, perte.conducteur, str(perte)),
                         (None, None, f'Sinistre (vol, incendie, dégât) du 02/03/2026 — {tournee.numero}'))
        with self.assertRaisesMessage(ErreurMetier, 'ne porte pas sur un véhicule de la flotte'):
            pa.immobiliser(perte, self.parc)

    def test_un_incident_sans_affectation_porte_sur_un_vehicule(self):
        from django.core.exceptions import ValidationError
        Incident(vehicule=self.camion, date=heure(2026, 3, 2, 8, 0), nature='AUTRE', description='Pare-brise fissuré',
                 cout_estime=0).full_clean()                                # à l'instant, sans coût
        with self.assertRaises(ValidationError) as erreur:
            Incident(vehicule=self.camion, date=heure(2026, 3, 2, 8, 0), nature='AUTRE', description='Pare-brise', cout_estime=-1).full_clean()
        self.assertIn('cout_estime', erreur.exception.message_dict)
        with self.assertRaises(ValidationError) as erreur:
            Incident(vehicule=self.camion, date=heure(2026, 3, 2, 8, 1), nature='AUTRE', description='Pare-brise fissuré').full_clean()
        self.assertIn('date', erreur.exception.message_dict)
        with self.assertRaises(ValidationError) as erreur:
            Incident(date=heure(2026, 3, 1, 10, 0), nature='SINISTRE', description='Vol de batterie').full_clean()
        self.assertIn('vehicule', erreur.exception.message_dict)
        vol = Incident.objects.create(vehicule=self.chariot, date=heure(2026, 3, 1, 10, 0), nature='SINISTRE', description='Vol de batterie')
        self.assertEqual((vol.vehicule, vol.conducteur, vol.affectation), (self.chariot, None, None))


class Ecrans(Contexte):
    """Écran 11.5 — affectation, incidents, planning et suivi des ordres de mission."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.parc)

    def poster(self, adresse, donnees=None):
        reponse = self.client.post(adresse, donnees or {}, follow=True)
        return ' '.join(str(m) for m in reponse.context['messages'])

    def test_le_gestionnaire_planifie_lance_et_clot_une_tournee_depuis_l_ecran(self):
        self.poster('/e/affectations/nouveau/', {
            'mode': 'PROPRE', 'type_mission': 'COLLECTE', 'destination': 'Bassin d\'Aboisso', 'vehicule': self.camion.pk,
            'conducteur': self.ibrahim.pk, 'zone': self.aboisso.pk, 'depart_prevu': '2026-03-02T07:00', 'retour_prevu': '2026-03-02T18:00'})
        aff = Affectation.objects.get()
        self.assertEqual((aff.beneficiaire, aff.depart_prevu), (self.col_aboisso, heure(2026, 3, 2, 7, 0)))
        actions = lambda: [a.code for a in self.client.get(f'/e/affectations/{aff.pk}/').context['actions']]   # noqa: E731
        self.assertNotIn('mission', actions())                               # le bouton Mission attend la fin de la tournée
        self.assertIn('en cours', self.poster(f'/e/affectations/{aff.pk}/action/demarrer/', {'km': '84050', 'heure': '07:05'}))
        self.assertEqual(actions(), ['terminer'])
        self.a(2026, 3, 2, 17, 0)
        self.assertIn('180 km', self.poster(f'/e/affectations/{aff.pk}/action/terminer/', {'km': '84230'}))
        self.assertEqual(actions(), ['mission'])
        self.assertIn('transmis au service RH', self.poster(f'/e/affectations/{aff.pk}/action/mission/'))
        aff.refresh_from_db()
        self.assertEqual((aff.statut, aff.ordre_mission.statut), ('TERMINEE', 'SOUMIS'))
        page = self.client.get(f'/e/affectations/{aff.pk}/')
        self.assertContains(page, aff.ordre_mission.numero)
        self.assertEqual([a.code for a in page.context['actions']], [])     # un seul ordre de mission par affectation
        self.assertEqual([t for t, _ in page.context['sections']], ['Mission', 'Véhicule et conducteur', 'Période', 'Kilométrage',
                                                                     'Ordre de mission (RG-11.6)'])     # pas de transporteur
        self.assertContains(self.client.get(f'/e/vehicules/{self.camion.pk}/'), aff.numero)        # sur la fiche du véhicule

    def test_un_incident_se_declare_depuis_l_affectation_et_immobilise_le_vehicule(self):
        aff = self.affectation()
        pa.demarrer(aff, self.parc, {'km': '84050', 'heure': '07:10'})
        self.assertContains(self.client.get(f'/e/affectations/{aff.pk}/'), f'/e/incidents/nouveau/?affectation={aff.pk}')
        formulaire = self.client.get(f'/e/incidents/nouveau/?affectation={aff.pk}').context['form']
        self.assertEqual(formulaire.initial['affectation'], str(aff.pk))
        self.poster('/e/incidents/nouveau/', {'affectation': aff.pk, 'date': '2026-03-02T07:50', 'nature': 'ACCIDENT',
                                              'description': 'Accrochage à Maféré : aile avant droite'})
        incident = Incident.objects.get()
        self.assertEqual((incident.vehicule, incident.conducteur), (self.camion, self.ibrahim))
        actions = lambda i: [a.code for a in self.client.get(f'/e/incidents/{i.pk}/').context['actions']]    # noqa: E731
        self.assertEqual(actions(incident), ['immobiliser'])
        self.assertIn('immobilisé', self.poster(f'/e/incidents/{incident.pk}/action/immobiliser/'))
        self.assertEqual(actions(incident), [])                               # une seule demande d'intervention
        sans_vehicule = Incident.objects.create(date=heure(2026, 3, 2, 7, 55), nature='AUTRE', description='Bidon de gasoil volé')
        self.assertEqual(actions(sans_vehicule), [])
        self.assertEqual(Vehicule.objects.get(pk=self.camion.pk).etat(), 'Immobilisé')
        self.assertContains(self.client.get(f'/e/vehicules/{self.camion.pk}/'), 'Accrochage à Maféré')

    def test_le_planning_montre_les_vehicules_et_les_conducteurs_jour_par_jour(self):
        tournee = self.affectation()
        port = self.affectation(vehicule=self.chariot, conducteur=self.kone, type_mission='AUTRE', zone=None, destination='Magasin du port',
                                depart_prevu=heure(2026, 3, 3, 6, 0), retour_prevu=heure(2026, 3, 4, 20, 0))
        annulee = self.affectation(depart_prevu=heure(2026, 3, 5, 6, 0), retour_prevu=heure(2026, 3, 5, 18, 0))
        pa.annuler(annulee, self.parc, {'motif': 'Pistes impraticables'})
        planning = self.client.get('/parc/planning/?du=2026-03-02&au=2026-03-05').context['planning']
        self.assertEqual(planning['jours'], [date(2026, 3, d) for d in (2, 3, 4, 5)])
        cellules = lambda lignes, cle, objet: [[a.numero for a in c] for c in next(l for l in lignes if l[cle] == objet)['cellules']]  # noqa: E731
        self.assertEqual(cellules(planning['vehicules'], 'vehicule', self.camion), [[tournee.numero], [], [], []])
        self.assertEqual(cellules(planning['vehicules'], 'vehicule', self.chariot), [[], [port.numero], [port.numero], []])
        self.assertEqual(cellules(planning['conducteurs'], 'conducteur', self.ibrahim), [[tournee.numero], [], [], []])
        self.assertEqual(cellules(planning['conducteurs'], 'conducteur', self.kone), [[], [port.numero], [port.numero], []])
        self.assertEqual(self.client.get('/parc/planning/').context['planning']['jours'][0], date(2026, 3, 2))   # à partir d'aujourd'hui
        apres = self.client.get('/parc/planning/?du=2026-03-06&au=2026-03-08').context['planning']
        self.assertEqual([l['conducteur'] for l in apres['conducteurs']], [self.ibrahim])   # le titulaire du camion, pas Koné
        Vehicule.objects.create(immatriculation='0100 AA 01', type='VL', categorie='LIAISON', usine=self.u1, centre_cout=self.centre_chariot,
                                actif=False)
        vehicules = self.client.get('/parc/planning/').context['planning']['vehicules']
        self.assertNotIn('0100 AA 01', [l['vehicule'].immatriculation for l in vehicules])                    # hors parc

    def test_le_planning_suit_la_mission_en_retard_jusqu_a_aujourd_hui(self):
        retard = self.affectation(retour_prevu=heure(2026, 3, 2, 18, 0))
        pa.demarrer(retard, self.parc, {'km': '84050', 'heure': '07:10'})
        prevue = self.affectation(vehicule=self.chariot, conducteur=self.kone, type_mission='AUTRE', zone=None, destination='Cour',
                                  depart_prevu=heure(2026, 3, 2, 7, 0), retour_prevu=heure(2026, 3, 2, 12, 0))   # jamais partie
        dernier_jour = self.affectation(conducteur=self.kone, depart_prevu=heure(2026, 3, 5, 6, 0), retour_prevu=heure(2026, 3, 5, 18, 0))
        self.a(2026, 3, 4, 9, 0)                                          # le camion n'est toujours pas rentré
        planning = self.client.get('/parc/planning/?du=2026-03-02&au=2026-03-05').context['planning']
        cellules = {l['vehicule'].immatriculation: [[a.numero for a in c] for c in l['cellules']] for l in planning['vehicules']}
        self.assertEqual(cellules['4521 JK 01'], [[retard.numero]] * 3 + [[dernier_jour.numero]])
        self.assertEqual(cellules['CHAR-02'], [[prevue.numero], [], [], []])

    def test_le_suivi_des_ordres_de_mission(self):
        aff = self.affectation()
        pa.demarrer(aff, self.parc, {'km': '84050'})
        pa.terminer(aff, self.parc, {'km': '84230'})
        lignes = self.client.get('/parc/missions/').context['lignes']
        self.assertEqual([(l['affectation'], l['ordre'], l['etape']) for l in lignes], [(aff, None, 'À générer')])
        pa.generer_mission(aff, self.parc)
        aff.refresh_from_db()
        lignes = self.client.get('/parc/missions/').context['lignes']
        self.assertEqual([(l['ordre'], l['etape']) for l in lignes], [(aff.ordre_mission, 'Soumis — à approuver')])
        self.assertEqual(self.client.get('/parc/missions/?du=2026-01-01&au=2026-02-28').context['lignes'], [])

    def test_les_listes_des_formulaires(self):
        Vehicule.objects.filter(pk=self.chariot.pk).update(actif=False)
        parti = Tiers.objects.create(type='SALARIE', nom='Ancien chauffeur', actif=False)
        ferme = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Transporteur disparu', actif=False)
        ancienne = CentreCout.objects.create(code='COL-FERMEE', libelle='Ancienne zone de collecte', actif=False)
        annulee = self.affectation()
        pa.annuler(annulee, self.parc, {'motif': 'Doublon'})
        en_cours = self.affectation()
        champs = self.client.get('/e/affectations/nouveau/').context['form'].fields
        self.assertEqual(list(champs['vehicule'].queryset), [self.camion])                    # en service
        self.assertIn(self.ibrahim, champs['conducteur'].queryset)
        self.assertFalse({parti, self.petro} & set(champs['conducteur'].queryset))
        self.assertIn(self.col_aboisso, champs['beneficiaire'].queryset)
        self.assertFalse({ancienne, self.centre_camion} & set(champs['beneficiaire'].queryset))     # un centre principal en activité
        self.assertIn(self.petro, champs['prestataire'].queryset)
        self.assertFalse({ferme, self.ibrahim} & set(champs['prestataire'].queryset))
        champs = self.client.get('/e/incidents/nouveau/').context['form'].fields
        self.assertEqual((list(champs['affectation'].queryset), list(champs['vehicule'].queryset)), ([en_cours], [self.camion]))
        self.assertIn(parti, champs['conducteur'].queryset)                                    # un ancien conducteur reste en cause
        self.assertNotIn(self.petro, champs['conducteur'].queryset)

    def test_les_profils(self):
        aff = self.affectation()
        self.client.force_login(self.tech)
        self.assertEqual([self.client.get(u).status_code for u in ('/e/affectations/', '/parc/planning/', '/parc/missions/', '/e/incidents/')],
                         [403, 403, 403, 403])
        self.client.force_login(self.resp)
        self.assertEqual(self.client.get(f'/e/affectations/{aff.pk}/').status_code, 200)
        self.assertEqual(self.client.post(f'/e/affectations/{aff.pk}/action/demarrer/', {'km': '84050'}).status_code, 403)
