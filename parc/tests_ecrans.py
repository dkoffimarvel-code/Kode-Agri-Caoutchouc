"""Écrans du module 11 sur le jeu de démonstration.

La flotte de l'usine 1 : le camion de collecte 4521 JK 01 (sa vidange est arrivée à échéance, son dernier plein est en
dérive), le camion 5120 KL 01 (en panne : l'embrayage patine), le 4×4 de liaison 2210 GH 01 (visite technique échue) et
le chariot élévateur CHAR-02 (vérification des engins de levage à renouveler). Le relevé Petro Ivoire du mois dernier est
rapproché et facturé ; celui du mois en cours porte un plein du 4×4 qui n'a pas été saisi.

Deuxième livraison : le premier camion a fait deux tournées (avant-hier, dont l'ordre de mission reste à générer ; hier, avec
un accrochage et son ordre de mission transmis) ; le chariot est en mission ; demain, le camion part à Adiaké et le 4×4 au
port. Sous le contrat-cadre du Garage Moderne, le second camion est en réparation et la facture du 4×4 est bloquée par un
écart ; la tournée de Bonoua est confiée à un transporteur, en appel d'offres.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import CentreCout, Tiers
from maintenance.models import Equipement, OrdreTravail
from parc.models import Affectation, DocumentVehicule, Plein, ReleveCarburant, TypeDocument, Vehicule


class Demo(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.aujourd_hui = timezone.localdate()

    def connecter(self, nom):
        self.client.force_login(User.objects.get(username=nom))

    def codes(self, *adresses):
        return [self.client.get(a).status_code for a in adresses]

    def poster(self, adresse, donnees=None):
        reponse = self.client.post(adresse, donnees or {}, follow=True)
        return reponse, ' '.join(str(m) for m in reponse.context['messages']) if reponse.context else ''

    def menu(self, groupe):
        return next((sorted(t for t, _ in entrees) for g, entrees in self.client.get('/').context['menu'] if g == groupe), [])

    def taches(self):
        return {libelle: n for libelle, n, _ in self.client.get('/').context['taches'] if n}

    def vehicule(self, immatriculation):
        return Vehicule.objects.get(immatriculation=immatriculation)


class Flotte(Demo):
    """Écran 11.1 — la liste de la flotte et la fiche de vie du véhicule."""

    def test_la_liste_donne_l_etat_de_chaque_vehicule(self):
        self.connecter('parc')
        page = self.client.get('/e/vehicules/')
        self.assertEqual({v.immatriculation: v.etat() for v in page.context['page_obj']},
                         {'2210 GH 01': 'Non conforme', '4521 JK 01': 'Disponible', '5120 KL 01': 'Immobilisé', 'CHAR-02': 'Disponible'})

    def test_la_fiche_de_vie_du_camion(self):
        camion = self.vehicule('4521 JK 01')
        self.connecter('parc')
        page = self.client.get(f'/e/vehicules/{camion.pk}/')
        for texte in ('Fiche de vie', 'Coût de revient depuis le 1er janvier', 'Vidange moteur, filtres à huile et à gasoil',
                      'Historique d\'entretien', 'Documents réglementaires', 'Ibrahim Sanogo', 'dérive', 'Signaler une panne'):
            self.assertContains(page, texte)
        vidange = OrdreTravail.objects.get(equipement=camion.equipement, statut='A_PLANIFIER')
        self.assertIn(vidange, page.context['ordres'])
        self.assertEqual({o.equipement for o in page.context['ordres']}, {camion.equipement})    # ses OT, pas ceux de l'usine
        a_valider = Plein.objects.create(vehicule=camion, date=self.aujourd_hui, compteur=90300, quantite=50, source='CUVE')
        self.assertNotIn(a_valider, [p for p, _, _ in self.client.get(f'/e/vehicules/{camion.pk}/').context['pleins']])
        for texte in ('Dernier relevé', '32 L/100 km', '40,3 — dérive', '32,1', '1 000 km', '90 210</td>'):   # unités et milliers
            self.assertContains(page, texte)
        self.assertContains(page, f'/e/demandes-intervention/nouveau/?equipement={camion.equipement_id}')
        self.assertEqual(self.codes(f'/e/demandes-intervention/nouveau/?equipement={camion.equipement_id}'), [200])

    def test_le_gestionnaire_cree_un_vehicule_et_releve_son_compteur(self):
        self.connecter('parc')
        reponse, _ = self.poster('/e/vehicules/nouveau/', {
            'immatriculation': '0912 AB 01', 'type': 'VL', 'categorie': 'LIAISON', 'marque': 'Suzuki', 'modele': 'Swift', 'compteur': 'KM',
            'usine': self.vehicule('4521 JK 01').usine_id, 'centre_cout': self.vehicule('2210 GH 01').centre_cout_id,
            'criticite': 'SECONDAIRE', 'actif': 'on'})
        voiture = self.vehicule('0912 AB 01')
        self.assertEqual((voiture.equipement.niveau, voiture.equipement.code), ('VEHICULE', '0912 AB 01'))
        _, message = self.poster(f'/e/vehicules/{voiture.pk}/action/relever/', {'date': f'{self.aujourd_hui:%Y-%m-%d}', 'valeur': '12500'})
        self.assertIn('12 500 km', message)
        self.client.post(f'/e/vehicules/{voiture.pk}/lignes/documents/ajouter/', {
            'documents-type': TypeDocument.objects.get(code='ASSURANCE').pk, 'documents-numero': 'NSIA-2211',
            'documents-date_debut': f'{self.aujourd_hui:%Y-%m-%d}', 'documents-date_echeance': f'{self.aujourd_hui + timedelta(days=364):%Y-%m-%d}',
            'documents-montant': '320000'})
        self.assertEqual(DocumentVehicule.objects.get(vehicule=voiture).numero, 'NSIA-2211')
        self.assertEqual(voiture.non_conformites(), ['Carte grise : à fournir', 'Vignette : à fournir', 'Visite technique : à fournir'])
        self.connecter('controle')
        self.assertEqual(self.client.post(f'/e/vehicules/{voiture.pk}/modifier/', {}).status_code, 403)

    def test_le_parc_industriel_ne_cree_pas_de_vehicule(self):
        self.connecter('maintenance')
        formulaire = self.client.get('/e/equipements/nouveau/').context['form']
        self.assertNotIn('VEHICULE', [c for c, _ in formulaire.fields['niveau'].choices])
        self.assertEqual(Equipement.objects.filter(niveau='VEHICULE').count(), 4)


class Carburant(Demo):
    """Écran 11.3 — le plein, la consommation, le relevé de la carte carburant."""

    def test_le_plein_se_saisit_depuis_la_fiche_et_se_valide(self):
        chariot = self.vehicule('CHAR-02')
        self.connecter('parc')
        formulaire = self.client.get(f'/e/pleins/nouveau/?vehicule={chariot.pk}').context['form']
        self.assertEqual((formulaire.initial['vehicule'], formulaire.initial['date']), (str(chariot.pk), self.aujourd_hui))
        self.client.post('/e/pleins/nouveau/', {'vehicule': chariot.pk, 'date': f'{self.aujourd_hui:%Y-%m-%d}', 'compteur': '1261',
                                                'quantite': '47', 'complet': 'on', 'source': 'CUVE'})
        plein = Plein.objects.filter(vehicule=chariot).latest('id')
        self.assertEqual(plein.statut, 'SAISI')
        self.assertEqual(self.taches().get('Pleins à valider'), 1)
        _, message = self.poster(f'/e/pleins/{plein.pk}/action/valider/')
        plein.refresh_from_db()
        self.assertEqual((plein.statut, plein.sortie.vehicule, chariot.releve()), ('VALIDE', chariot, 1261))
        self.assertIn('L/h', message)
        self.connecter('technicien')
        self.assertEqual(self.codes('/e/pleins/'), [403])

    def test_le_releve_du_mois_s_importe_et_attend_le_plein_oublie(self):
        releve = ReleveCarburant.objects.get(statut='A_RAPPROCHER')
        self.connecter('parc')
        page = self.client.get(f'/e/releves-carburant/{releve.pk}/')
        self.assertContains(page, f'/parc/releves/{releve.pk}/importer/')
        fichier = SimpleUploadedFile('releve.csv', 'date;immatriculation;carte;litres;montant\n'.encode() +
                                     f'{self.aujourd_hui:%d/%m/%Y};4521 JK 01;PI-0001;80;57200\n'.encode())
        _, message = self.poster(f'/parc/releves/{releve.pk}/importer/', {'fichier': fichier})
        self.assertIn('1 ligne(s) importée(s)', message)
        _, message = self.poster(f'/e/releves-carburant/{releve.pk}/action/rapprocher/')
        self.assertIn('2 à justifier', message)
        self.connecter('compta')
        self.assertEqual(self.client.post(f'/e/releves-carburant/{releve.pk}/action/facturer/').status_code, 302)   # pas encore rapproché
        releve.refresh_from_db()
        self.assertEqual((releve.statut, releve.facture), ('A_RAPPROCHER', None))
        facture = ReleveCarburant.objects.get(statut='FACTURE').facture
        self.assertEqual((facture.statut, facture.taux_tva, facture.lignes.count()), ('VALIDEE', 0, 2))     # un camion, un 4×4

    def test_les_pages_carburant_echeancier_et_couts(self):
        self.connecter('parc')
        page = self.client.get('/parc/carburant/')
        camion = next(l for l in page.context['lignes'] if l['vehicule'].immatriculation == '4521 JK 01')
        self.assertEqual(len(camion['derives']), 1)
        echeancier = self.client.get('/parc/echeancier/')
        self.assertEqual([(l['vehicule'].immatriculation, l['type'].code, l['statut']) for l in echeancier.context['lignes'][:3]],
                         [('2210 GH 01', 'VISITE_TECHNIQUE', 'Échu'), ('CHAR-02', 'VGP', 'À renouveler'),
                          ('4521 JK 01', 'VISITE_TECHNIQUE', 'À renouveler')])
        debut = self.aujourd_hui - timedelta(days=60)
        self.assertContains(echeancier, 'rend le véhicule non conforme')
        couts = self.client.get(f'/parc/couts/?du={debut:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        self.assertEqual(len(couts.context['c']['vehicules']), 4)
        self.assertEqual([(l['categorie'], l['unite']) for l in couts.context['c']['categories']],
                         [('Collecte du fond de tasse', 'km'), ('Liaison', 'km'), ('Manutention usine', 'h')])
        self.assertContains(couts, ' / h</td>')
        self.assertGreater(next(l for l in couts.context['c']['vehicules'] if l['vehicule'].immatriculation == '4521 JK 01')['consommables'], 0)
        self.connecter('controle')
        self.assertEqual(self.codes('/parc/carburant/', '/parc/couts/', '/parc/echeancier/'), [200, 200, 403])


class Missions(Demo):
    """Écran 11.5 et états du § 11.7 : affectations, planning, ordres de mission et prestations externes."""

    def test_le_planning_de_la_semaine(self):
        self.connecter('parc')
        planning = self.client.get('/parc/planning/').context['planning']
        cellules = {l['vehicule'].immatriculation: [[a.numero for a in c] for c in l['cellules']] for l in planning['vehicules']}
        tournee, port = (Affectation.objects.get(vehicule__immatriculation=i, statut='PLANIFIEE') for i in ('4521 JK 01', '2210 GH 01'))
        en_cours = Affectation.objects.get(statut='EN_COURS')
        self.assertEqual((planning['jours'][0], len(planning['jours'])), (self.aujourd_hui, 7))
        apres_minuit = timezone.localtime(en_cours.retour_prevu).date() > self.aujourd_hui      # le soir, la mission passe minuit
        self.assertEqual({i: c[:2] for i, c in cellules.items()}, {
            '2210 GH 01': [[], [port.numero]], '4521 JK 01': [[], [tournee.numero]], '5120 KL 01': [[], []],
            'CHAR-02': [[en_cours.numero], [en_cours.numero] if apres_minuit else []]})
        self.assertEqual({l['vehicule'].immatriculation: l['etat'] for l in planning['vehicules']},
                         {'2210 GH 01': 'Non conforme', '4521 JK 01': 'Disponible', '5120 KL 01': 'Immobilisé', 'CHAR-02': 'Disponible'})
        _, message = self.poster(f'/e/affectations/{port.pk}/action/demarrer/', {'km': '63000'})
        self.assertIn('2210 GH 01 n\'est pas conforme : Visite technique', message)   # le 4×4 ne part pas avec sa visite échue

    def test_le_suivi_des_ordres_de_mission_et_les_taches(self):
        self.connecter('parc')
        lignes = self.client.get('/parc/missions/').context['lignes']
        self.assertEqual([(l['affectation'].destination, l['etape']) for l in lignes],
                         [('Bassin d\'Aboisso — Maféré', 'Soumis — à approuver'), ('Bassin d\'Aboisso — Ayamé', 'À générer')])
        self.assertEqual({l: n for l, n in self.taches().items() if l in (
            'Ordres de mission à générer', 'Missions en retard de retour', 'Affectations à démarrer (départ prévu passé)',
            'Tournées confiées à commander')}, {'Ordres de mission à générer': 1})
        hier = Affectation.objects.get(destination='Bassin d\'Aboisso — Maféré')
        page = self.client.get(f'/e/affectations/{hier.pk}/')
        for texte in ('185 km', 'Carrefour de Maféré', hier.ordre_mission.numero):
            self.assertContains(page, texte)

    def test_les_prestations_externes_et_l_ecart_signale_a_l_acheteur(self):
        self.connecter('parc')
        lignes = self.client.get('/parc/prestations/').context['s']['lignes']
        en_cours = next(l for l in lignes if l['etape'] == 'Commandé : en cours')
        self.assertEqual((en_cours['engage'], en_cours['factures'], en_cours['ecart']), (150000, [], None))   # rien de facturé : pas d'écart
        self.assertEqual(sorted((l['nature'], l['sujet'], l['etape']) for l in lignes), [
            ('Garage', 'Camion Mercedes-Benz Actros 1840', 'Commandé : en cours'),
            ('Garage', 'Véhicule 4×4 Toyota Hilux double cabine', 'Facture bloquée : écart signalé à l\'acheteur'),
            ('Tournée', 'Tournée de collecte — Bassin de Bonoua', 'Appel d\'offres en cours (2 offre(s))')])
        self.connecter('achats')
        self.assertEqual(self.taches().get('Factures de prestations du parc bloquées par un écart'), 1)
        facture = self.client.get('/parc/prestations/').context['s']['bloquees'][0]
        _, message = self.poster('/parc/prestations/', {'facture': facture.pk, 'motif': 'Disques remplacés en plus des plaquettes'})
        self.assertIn('comptabilisée', message)
        self.connecter('maintenance')                                    # l'atelier ne voit pas les factures du parc
        self.assertNotIn(facture, self.client.get('/maintenance/factures/').context['s']['bloquees'])


class Formulaires(Demo):
    """Les listes des formulaires ne proposent que les conducteurs, centres, véhicules et fournisseurs en activité."""

    def test_les_listes_des_formulaires_ne_proposent_que_l_utile(self):
        awa, ibrahim = Tiers.objects.get(type='SALARIE', nom='Awa Koné'), Tiers.objects.get(type='SALARIE', nom='Ibrahim Sanogo')
        petro, planteur = Tiers.objects.get(nom='Petro Ivoire'), Tiers.objects.filter(type='PLANTEUR').first()
        fermee = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Station fermée', actif=False)
        Tiers.objects.filter(pk=awa.pk).update(actif=False)
        CentreCout.objects.filter(code='VL0001').update(actif=False)
        Vehicule.objects.filter(immatriculation='5120 KL 01').update(actif=False)
        self.connecter('parc')
        champs = self.client.get('/e/vehicules/nouveau/').context['form'].fields
        conducteurs, centres = set(champs['conducteur'].queryset), {c.code for c in champs['centre_cout'].queryset}
        self.assertIn(ibrahim, conducteurs)
        self.assertFalse({awa, petro, planteur} & conducteurs)
        self.assertTrue({'VH0001', 'PROD-U01'} <= centres)
        self.assertFalse({'VL0001', 'STK-PF'} & centres)
        champs = self.client.get('/e/pleins/nouveau/').context['form'].fields
        self.assertEqual({v.immatriculation for v in champs['vehicule'].queryset}, {'4521 JK 01', '2210 GH 01', 'CHAR-02'})
        self.assertIn(petro, set(champs['fournisseur'].queryset))
        self.assertFalse({fermee, planteur} & set(champs['fournisseur'].queryset))
        self.assertFalse({awa, petro} & set(champs['conducteur'].queryset))
        champs = self.client.get('/e/releves-carburant/nouveau/').context['form'].fields
        self.assertIn(petro, set(champs['fournisseur'].queryset))
        self.assertFalse({fermee, planteur} & set(champs['fournisseur'].queryset))


class Profils(Demo):

    def test_le_menu_et_l_accueil_suivent_le_profil(self):
        self.connecter('parc')
        self.assertEqual(self.menu('Parc automobile'), [
            'Affectations et missions', 'Consommation de carburant', 'Coût de revient des véhicules', 'Incidents et sinistres',
            'Planning des affectations', 'Pleins de carburant', 'Prestations externes', 'Relevés de cartes carburant',
            'Suivi des ordres de mission',
            'Véhicules et engins', 'Échéancier des documents'])
        self.assertIn('Documents réglementaires des véhicules', self.menu('Paramétrage'))
        self.assertEqual({l: n for l, n in self.taches().items() if l in (
            'Documents réglementaires à renouveler', 'Véhicules non conformes (document échu ou manquant)',
            'Consommations en dérive (30 derniers jours)', 'Relevés de carburant à rapprocher ou facturer')},
                         {'Documents réglementaires à renouveler': 2, 'Véhicules non conformes (document échu ou manquant)': 1,
                          'Consommations en dérive (30 derniers jours)': 1, 'Relevés de carburant à rapprocher ou facturer': 1})
        self.assertIn('Demandes d\'intervention', self.menu('Maintenance'))      # le parc signale les pannes de ses véhicules
        self.connecter('technicien')
        self.assertEqual(self.menu('Parc automobile'), ['Véhicules et engins'])
        self.connecter('controle')
        self.assertEqual(self.menu('Parc automobile'), ['Affectations et missions', 'Consommation de carburant', 'Coût de revient des véhicules',
                                                        'Incidents et sinistres', 'Pleins de carburant', 'Prestations externes',
                                                        'Relevés de cartes carburant', 'Véhicules et engins'])
        self.connecter('rh')
        self.assertEqual(self.menu('Parc automobile'), [])
