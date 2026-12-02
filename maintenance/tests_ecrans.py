"""Écrans du module 10 sur le jeu de démonstration.

L'usine 1 a deux lignes (séchage et pressage, granulation) et un groupe électrogène. Le mois dernier : le graissage du
séchoir 1 et une panne de son brûleur ; ce matin, le ventilateur du séchoir réparé avec deux roulements. En cours : la
presse à balles fuit et est à l'arrêt (Didier, le responsable, intervient), le joint de porte du brûleur attend sa
pièce, la pose d'un détecteur de métaux sur le shredder est à clôturer, une panne de la crêpeuse 3 est à qualifier. Le
relevé du groupe électrogène a franchi le seuil de sa vidange et deux plans à date ont généré leur OT.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats.models import DemandeAchat
from core.models import Article, CentreCout, Tiers, Usine
from maintenance import indicateurs as ind
from compta.models import FactureFournisseur
from core.templatetags.kode import montant
from maintenance.models import (ContratMaintenance, DemandeIntervention, Equipement, OrdreTravail, PieceCritique, PlanPreventif, Releve,
                                Technicien, TempsPasse, TypeMaintenance)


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

    def equipement(self, code):
        return Equipement.objects.get(code=code)


class Parc(Demo):
    """Écran 10.1 — la fiche machine et son carnet de santé."""

    def test_la_fiche_du_sechoir_reunit_son_arborescence_ses_compteurs_et_son_carnet_de_sante(self):
        sechoir = self.equipement('SECH-01')
        self.connecter('maintenance')
        page = self.client.get(f'/e/equipements/{sechoir.pk}/')
        for texte in ('U01 › Zone sèche › Ligne de séchage et de pressage › Séchoir 1', 'Carnet de santé', 'Historique des interventions',
                      'Compteurs', 'Brûleur du séchoir 1', 'Graissage des paliers', 'Valeur nette comptable'):
            self.assertContains(page, texte)
        historique = [ot.equipement.code for ot in page.context['ordres']]
        self.assertIn('SECH-01-BRU', historique)                         # les interventions de ses sous-ensembles
        self.assertLessEqual(set(historique), {'SECH-01', 'SECH-01-BRU', 'SECH-01-VEN'})          # et seulement les siennes
        ligne = self.client.get(f'/e/equipements/{sechoir.parent_id}/')
        self.assertEqual((page.context['fiabilite']['equipement'], ligne.context['fiabilite']), (sechoir, None))   # par machine
        self.assertEqual(page.context['arbitrage']['vnc'], sechoir.immobilisation.vnc())
        heures = sechoir.compteurs.get(type='HEURES')
        self.assertContains(page, f'/lignes/compteurs/{heures.pk}/action/relever/')

    def test_la_liste_du_parc_donne_l_etat_de_chaque_equipement(self):
        self.connecter('production')
        page = self.client.get('/e/equipements/')
        etats = {e.code: e.etat() for e in page.context['page_obj']}
        self.assertEqual((etats['PRESSE-01'], etats['LS1'], etats['SECH-02'], etats['CREP-03']),
                         ('À l\'arrêt', 'À l\'arrêt', 'En service', 'En service'))
        self.assertTrue(all(hasattr(e, 'ot_en_arret') for e in page.context['page_obj']))
        self.assertContains(page, 'À l&#x27;arrêt')

    def test_le_technicien_releve_un_compteur_depuis_la_fiche(self):
        heures = self.equipement('SECH-01').compteurs.get(type='HEURES')
        self.connecter('technicien')
        _, message = self.poster(f'/e/equipements/{heures.equipement_id}/lignes/compteurs/{heures.pk}/action/relever/',
                                 {'date': f'{self.aujourd_hui:%Y-%m-%d}', 'valeur': '6 010'})
        self.assertIn('Relevé enregistré : 6 010 h', message)
        self.assertEqual(heures.valeur(), 6010)
        self.connecter('production')                                     # la production consulte, sans relever
        self.assertEqual(self.client.post(f'/e/equipements/{heures.equipement_id}/lignes/compteurs/{heures.pk}/action/relever/',
                                          {'date': f'{self.aujourd_hui:%Y-%m-%d}', 'valeur': '6020'}).status_code, 403)
        self.assertEqual(self.codes(f'/e/equipements/{heures.equipement_id}/', '/e/equipements/nouveau/'), [200, 403])

    def test_le_responsable_cree_une_machine_rattachee_a_sa_ligne(self):
        ligne = self.equipement('LH1')
        self.connecter('maintenance')
        CentreCout.objects.create(code='ANC-ATELIER', libelle='Ancien atelier', type='INDIRECT', actif=False)
        formulaire = self.client.get('/e/equipements/nouveau/').context['form']
        self.assertNotIn('SECH-01-BRU', {e.code for e in formulaire.fields['parent'].queryset})    # un sous-ensemble ne porte rien
        self.assertEqual({(c.type, c.actif) for c in formulaire.fields['centre_cout'].queryset}, {('PRINCIPAL', True), ('INDIRECT', True)})
        sechoir = self.equipement('SECH-01')
        modification = self.client.get(f'/e/equipements/{sechoir.pk}/modifier/').context['form']
        self.assertEqual(('LS1' in {e.code for e in modification.fields['parent'].queryset},
                          'SECH-01' in {e.code for e in modification.fields['parent'].queryset}), (True, False))   # pas son propre parent
        self.client.post('/e/equipements/nouveau/', {'code': 'CREP-08', 'designation': 'Crêpeuse 8', 'niveau': 'MACHINE',
                                                      'parent': ligne.pk, 'criticite': 'IMPORTANT', 'actif': 'on'})
        crepeuse = self.equipement('CREP-08')
        self.assertEqual((crepeuse.usine, crepeuse.atelier, crepeuse.centre_cout), (ligne.usine, ligne.atelier, ligne.centre_cout))


class Interventions(Demo):
    """Écrans 10.5 et 10.2 — de la panne signalée à l'OT clôturé."""

    def test_la_production_signale_une_panne_que_le_responsable_convertit(self):
        crepeuse = self.equipement('CREP-03')
        self.connecter('production')
        formulaire = self.client.get(f'/e/demandes-intervention/nouveau/?equipement={crepeuse.pk}').context['form']
        self.assertNotIn('LH1', {e.code for e in formulaire.fields['equipement'].queryset})          # pas une ligne entière
        self.client.post('/e/demandes-intervention/nouveau/', {
            'equipement': crepeuse.pk, 'date': timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
            'symptome': 'La crêpeuse 3 cale en charge', 'urgence': 'URGENTE', 'arret': 'on'})
        di = DemandeIntervention.objects.get(symptome='La crêpeuse 3 cale en charge')
        self.assertEqual((di.emetteur.username, di.statut, crepeuse.etat()), ('production', 'NOUVELLE', 'À l\'arrêt'))
        page = self.client.get(f'/e/demandes-intervention/{di.pk}/')
        self.assertNotContains(page, '/action/accepter/')                # la qualification revient au responsable
        self.assertEqual(self.client.post(f'/e/demandes-intervention/{di.pk}/action/accepter/').status_code, 403)
        self.assertEqual(self.codes(f'/e/demandes-intervention/{di.pk}/modifier/'), [200])         # l'émetteur corrige sa demande
        self.connecter('labo')
        self.assertEqual(self.codes(f'/e/demandes-intervention/{di.pk}/modifier/'), [403])         # pas celle d'un autre
        self.connecter('maintenance')
        self.assertEqual(self.taches().get('Demandes d\'intervention à qualifier'), 2)
        TypeMaintenance.objects.create(code='REFONTE', libelle='Refonte (retirée)', famille='AMELIORATIF', declencheur='DECISION', actif=False)
        accepter = next(a for a in self.client.get(f'/e/demandes-intervention/{di.pk}/').context['actions'] if a.code == 'accepter')
        self.assertEqual(sorted(libelle for _, libelle in accepter.champs[0][2]), ['Améliorative', 'Corrective', 'Corrective (par défaut)'])
        _, message = self.poster(f'/e/demandes-intervention/{di.pk}/action/accepter/', {'type': ''})
        di.refresh_from_db()
        self.assertIn(di.ordre.numero, message)
        self.assertEqual((di.statut, di.ordre.priorite, di.ordre.statut), ('ACCEPTEE', 'HAUTE', 'A_PLANIFIER'))

    def test_l_ot_se_planifie_s_execute_et_se_cloture(self):
        ot = OrdreTravail.objects.get(equipement__code='GE-01', statut='A_PLANIFIER')        # la vidange du groupe électrogène
        ali = Technicien.objects.get(nom='Ali Konaté')
        self.connecter('technicien')
        page = self.client.get(f'/e/ordres-travail/{ot.pk}/')
        self.assertNotContains(page, '/action/planifier/')
        self.assertEqual(self.client.get(f'/e/ordres-travail/{ot.pk}/modifier/').status_code, 403)       # la planification au responsable
        self.connecter('maintenance')
        formulaire = self.client.get(f'/e/ordres-travail/{ot.pk}/modifier/').context['form']
        self.assertEqual(formulaire.fields['arret_prevu_debut'].widget.input_type, 'datetime-local')
        debut = timezone.localtime().replace(second=0, microsecond=0) + timedelta(days=1)
        self.client.post(f'/e/ordres-travail/{ot.pk}/modifier/', {
            'equipement': ot.equipement_id, 'type': ot.type_id, 'priorite': 'NORMALE', 'description': ot.description,
            'duree_estimee': '2', 'technicien': ali.pk, 'date_prevue': f'{debut:%Y-%m-%d}',
            'arret_prevu_debut': f'{debut:%Y-%m-%dT%H:%M}', 'arret_prevu_fin': f'{debut + timedelta(hours=2):%Y-%m-%dT%H:%M}'})
        _, message = self.poster(f'/e/ordres-travail/{ot.pk}/action/planifier/')
        self.assertIn('planifié', message)
        ot.refresh_from_db()
        self.assertEqual((ot.statut, ot.technicien, ot.arret_prevu_debut), ('PLANIFIE', ali, debut))
        self.connecter('technicien')
        self.poster(f'/e/ordres-travail/{ot.pk}/action/demarrer/')
        self.client.post(f'/e/ordres-travail/{ot.pk}/lignes/temps/ajouter/', {
            'temps-technicien': ali.pk, 'temps-date': f'{self.aujourd_hui:%Y-%m-%d}', 'temps-heures': '1.5'})
        _, message = self.poster(f'/e/ordres-travail/{ot.pk}/action/terminer/')
        self.assertIn('à clôturer', message)
        self.assertNotContains(self.client.get(f'/e/ordres-travail/{ot.pk}/'), '/action/cloturer/')
        self.connecter('maintenance')
        _, message = self.poster(f'/e/ordres-travail/{ot.pk}/action/cloturer/', {'releve': '1262'})
        ot.refresh_from_db()
        plan = ot.plan
        self.assertEqual((ot.statut, ot.cout_main_oeuvre(), plan.prochain_seuil, plan.compteur.valeur()), ('CLOTURE', 5250, 1512, 1262))
        self.assertIn('1 512 h', message)

    def test_la_presse_en_cours_sort_ses_pieces_et_l_attente_de_piece_suit_la_demande_d_achat(self):
        porte = OrdreTravail.objects.get(statut='ATTENTE_PIECE')
        da = DemandeAchat.objects.get(ordre_travail=porte)
        self.connecter('maintenance')
        page = self.client.get(f'/e/ordres-travail/{porte.pk}/')
        self.assertContains(page, da.numero)
        self.assertContains(page, '/action/verifier/')
        _, message = self.poster(f'/e/ordres-travail/{porte.pk}/action/verifier/')
        self.assertIn('Joint de porte de brûleur', message)              # toujours manquant
        presse = OrdreTravail.objects.get(equipement__code='PRESSE-01', statut='EN_COURS')
        self.client.post(f'/e/ordres-travail/{presse.pk}/lignes/pieces/ajouter/', {
            'pieces-article': Article.objects.get(code='ROUL-6308').pk, 'pieces-quantite_prevue': '1'})
        _, message = self.poster(f'/e/ordres-travail/{presse.pk}/action/sortir/')
        presse.refresh_from_db()
        self.assertEqual((presse.sorties.get().statut, presse.cout_pieces() > 0), ('VALIDE', True))
        self.assertIn(presse.sorties.get().numero, message)


class Etats(Demo):
    """§ 10.8 — plan de charge, coûts, fiabilité et pièces critiques."""

    def test_le_plan_de_charge_et_la_disponibilite_des_postes(self):
        self.connecter('maintenance')
        page = self.client.get('/maintenance/plan-de-charge/')
        ouverts = OrdreTravail.objects.filter(statut__in=('A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE', 'EN_COURS')).count()
        self.assertEqual(len(page.context['p']['ordres']), ouverts)
        self.assertEqual({l['technicien'].nom for l in page.context['p']['lignes'] if l['technicien']} >= {'Ali Konaté'}, True)
        etats = {l['equipement'].code: l['etat'] for l in page.context['postes']}
        self.assertEqual((etats['PRESSE-01'], etats['SECH-02']), ('À l\'arrêt', 'En service'))
        for texte in ('Charge par technicien', 'Calendrier des interventions préventives', 'Arrêts négociés', 'Disponibilité des postes de charge'):
            self.assertContains(page, texte)
        _, message = self.poster('/maintenance/plan-de-charge/')
        self.assertIn('Aucun plan préventif', message)                  # la démonstration les a déjà générés
        self.connecter('production')                                     # la production voit ses arrêts négociés
        self.assertEqual(self.codes('/maintenance/plan-de-charge/'), [200])
        self.assertEqual(self.client.post('/maintenance/plan-de-charge/').status_code, 403)

    def test_les_couts_et_la_fiabilite(self):
        self.connecter('controle')
        debut = self.aujourd_hui - timedelta(days=40)
        page = self.client.get(f'/maintenance/couts/?du={debut:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        attendu = ind.couts(debut, self.aujourd_hui)
        self.assertEqual((page.context['c']['total'], len(page.context['c']['equipements'])), (attendu['total'], len(attendu['equipements'])))
        self.assertGreater(attendu['detail']['pieces'], 0)                # les roulements du ventilateur
        self.assertContains(page, 'Séchoir 1')
        fiabilite = self.client.get(f'/maintenance/fiabilite/?du={debut:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        sechoir = next(l for l in fiabilite.context['lignes'] if l['equipement'].code == 'SECH-01')
        self.assertEqual(sechoir['pannes'], 2)                            # le brûleur et le ventilateur
        causes = [c['cause'].code for c in fiabilite.context['causes']]
        self.assertEqual((causes[0], 'USURE' in causes), ('THERMIQUE', True))   # les brûleurs des deux séchoirs, puis le ventilateur
        usine2 = Usine.objects.get(code='U02')
        site = self.client.get(f'/maintenance/fiabilite/?usine={usine2.pk}')
        self.assertEqual((site.context['usine'], site.context['lignes']), (usine2, []))       # le parc est à l'usine 1
        self.connecter('technicien')
        self.assertEqual(self.codes('/maintenance/couts/', '/maintenance/fiabilite/'), [403, 200])

    def test_les_pieces_critiques_sous_le_minimum_se_reapprovisionnent(self):
        roulement = PieceCritique.objects.get(article__code='ROUL-6308')
        self.connecter('maintenance')
        page = self.client.get('/maintenance/pieces/')
        ligne = next(l for l in page.context['lignes'] if l['piece'] == roulement)
        self.assertEqual((ligne['disponible'], ligne['a_commander']), (10, True))
        self.assertContains(page, 'Sous le minimum')
        _, message = self.poster('/maintenance/pieces/', {'piece': roulement.pk})
        self.assertIn('Demande d\'achat', message)
        self.assertTrue(DemandeAchat.objects.filter(lignes__article=roulement.article, statut='SOUMISE').exists())
        self.connecter('magasinier')
        self.assertEqual(self.codes('/maintenance/pieces/'), [200])
        self.assertEqual(self.client.post('/maintenance/pieces/', {'piece': roulement.pk}).status_code, 403)


class SousTraitance(Demo):
    """Écran 10.6 et RG-10.3 — Thermo Services entretient la ligne de séchage à l'intervention (une visite est à commander,
    la vanne gaz du séchoir 2 a été remplacée et sa facture dépasse le tarif) ; Énergie Services entretient le groupe
    électrogène au forfait ; le rebobinage du moteur de la presse attend l'appel d'offres."""

    def contrat(self, prestataire):
        return ContratMaintenance.objects.get(prestataire__nom__startswith=prestataire)

    def test_le_responsable_prepare_le_contrat_que_la_direction_signe(self):
        ligne = self.equipement('LH1')
        self.connecter('maintenance')
        formulaire = self.client.get('/e/contrats-maintenance/nouveau/').context['form']
        self.assertEqual(({t.type for t in formulaire.fields['prestataire'].queryset}, {a.type_achat for a in formulaire.fields['article'].queryset},
                          {t.famille for t in formulaire.fields['type_visites'].queryset}),
                         ({'FRAIS_GENERAUX'}, {'SERVICE'}, {'PREVENTIF', 'REGLEMENTAIRE'}))
        self.client.post('/e/contrats-maintenance/nouveau/', {
            'prestataire': Tiers.objects.get(nom='Thermo Services CI').pk, 'objet': 'Maintenance de la ligne de granulation',
            'equipement': ligne.pk, 'date_debut': f'{self.aujourd_hui:%Y-%m-%d}', 'date_fin': f'{self.aujourd_hui + timedelta(days=365):%Y-%m-%d}',
            'type': 'INTERVENTION', 'article': Article.objects.get(code='PREST-SECH').pk, 'prix_intervention': '380000'})
        contrat = ContratMaintenance.objects.get(equipement=ligne)
        self.assertEqual((contrat.statut, contrat.tarif()), ('BROUILLON', '380\u202f000 FCFA par intervention'))
        page = self.client.get(f'/e/contrats-maintenance/{contrat.pk}/')
        self.assertNotContains(page, '/action/signer/')                   # la signature revient à la direction
        self.assertEqual(self.client.post(f'/e/contrats-maintenance/{contrat.pk}/action/signer/').status_code, 403)
        self.connecter('dg')
        _, message = self.poster(f'/e/contrats-maintenance/{contrat.pk}/action/signer/')
        contrat.refresh_from_db()
        self.assertEqual((contrat.statut, contrat.signe_par.username), ('ACTIF', 'dg'))
        self.assertIn('signé', message)
        self.assertEqual(self.client.post(f'/e/contrats-maintenance/{contrat.pk}/modifier/').status_code, 403)
        self.connecter('technicien')
        self.assertEqual(self.codes(f'/e/contrats-maintenance/{contrat.pk}/', '/e/contrats-maintenance/nouveau/'), [200, 403])

    def test_l_ot_se_confie_au_prestataire_du_contrat_depuis_sa_fiche(self):
        ot = OrdreTravail.objects.create(equipement=self.equipement('SECH-01'), type=TypeMaintenance.objects.get(code='CORRECTIVE'),
                                         description='Brûleur : flamme instable', date_prevue=self.aujourd_hui + timedelta(days=3))
        self.connecter('maintenance')
        page = self.client.get(f'/e/ordres-travail/{ot.pk}/')
        confier = next(a for a in page.context['actions'] if a.code == 'externaliser')
        choix = {nom: [libelle for _, libelle in valeurs] for nom, _, valeurs, _ in confier.champs}
        self.assertEqual([l.split(' — ')[1] for l in choix['contrat']], ['Énergie Services Côte d\'Ivoire', 'Thermo Services CI'])
        self.assertIn('PREST-BOB — Rebobinage de moteur électrique', choix['article'])
        self.assertIn('Électro Bobinage Abidjan', choix['prestataire'])
        _, message = self.poster(f'/e/ordres-travail/{ot.pk}/action/externaliser/', {'contrat': self.contrat('Thermo').pk})
        ot.refresh_from_db()
        self.assertIn('pré-remplie', message)
        self.assertEqual((ot.externe, ot.prestataire.nom, ot.demandes_achat.get().statut), (True, 'Thermo Services CI', 'SOUMISE'))
        page = self.client.get(f'/e/ordres-travail/{ot.pk}/')
        self.assertContains(page, 'Sous-traitance')
        self.assertNotIn('externaliser', [a.code for a in page.context['actions']])
        self.connecter('technicien')
        self.assertEqual(self.client.post(f'/e/ordres-travail/{ot.pk}/action/externaliser/', {}).status_code, 403)

    def test_la_cloture_a_receptionne_la_prestation_que_le_magasin_ne_receptionne_pas(self):
        vanne = OrdreTravail.objects.get(equipement__code='SECH-02', externe=True)
        reception = vanne.commande.receptions.get()
        self.assertEqual((vanne.statut, reception.type, reception.statut, reception.date), ('CLOTURE', 'TRAVAUX', 'VALIDEE', vanne.date_cloture))
        self.assertEqual(vanne.cout_sous_traitance(), 450000)            # l'écart de la facture n'est pas encore validé
        visite = self.contrat('Thermo')
        self.connecter('achats')
        _, message = self.poster(f'/e/contrats-maintenance/{visite.pk}/action/commander/')
        self.assertIn('sa validation crée l\'ordre de travail', message)
        commande = visite.commandes.get(statut='SOUMISE')
        self.connecter('dg')
        self.poster(f'/e/commandes-achat/{commande.pk}/action/valider/')
        ot = OrdreTravail.objects.get(commande=commande)
        self.assertEqual((ot.origine, ot.statut, ot.date_prevue, ot.equipement.code), ('CONTRAT', 'PLANIFIE', self.aujourd_hui + timedelta(days=10), 'LS1'))
        self.connecter('maintenance')                                     # la visite porte sur toute la ligne du contrat
        formulaire = self.client.get(f'/e/ordres-travail/{ot.pk}/modifier/').context['form']
        self.assertIn('LS1', {e.code for e in formulaire.fields['equipement'].queryset})
        self.client.post(f'/e/ordres-travail/{ot.pk}/modifier/', {**{k: v for k, v in formulaire.initial.items() if v is not None},
                                                                 'equipement': ot.equipement_id, 'type': ot.type_id,
                                                                 'date_prevue': f'{ot.date_prevue:%Y-%m-%d}', 'duree_estimee': '5'})
        ot.refresh_from_db()
        self.assertEqual((ot.equipement.code, ot.duree_estimee), ('LS1', 5))
        travaux = commande.receptions.get()
        self.connecter('magasinier')
        page = self.client.get(f'/e/receptions/{travaux.pk}/')
        self.assertNotIn('valider', [a.code for a in page.context['actions']])
        self.assertContains(page, ot.numero)                              # la clôture de l'OT la réceptionnera
        self.assertEqual(self.client.post(f'/e/receptions/{travaux.pk}/action/valider/').status_code, 403)
        self.assertEqual(self.client.post(f'/e/receptions/{travaux.pk}/lignes/lignes/{travaux.lignes.get().pk}/modifier/',
                                          {'quantite_recue': '0'}).status_code, 403)
        travaux.refresh_from_db()
        self.assertEqual(travaux.statut, 'A_RECEVOIR')

    def test_la_facture_bloquee_attend_le_responsable_maintenance(self):
        facture = FactureFournisseur.objects.get(statut='EN_CONTROLE', fournisseur__nom='Thermo Services CI')
        self.connecter('dg')
        page = self.client.get(f'/e/factures-fournisseurs/{facture.pk}/')
        self.assertNotIn('accepter', [a.code for a in page.context['actions']])      # pas à la direction : RG-10.3
        self.assertContains(page, 'Écart à valider par le responsable maintenance')
        self.assertEqual(self.client.post(f'/e/factures-fournisseurs/{facture.pk}/action/accepter/', {'motif': 'Accord'}).status_code, 403)
        autre = FactureFournisseur.objects.exclude(pk=facture.pk).filter(statut='BROUILLON').first()
        self.connecter('compta')
        self.assertEqual(self.codes('/maintenance/factures/'), [200])
        self.assertEqual(self.client.post('/maintenance/factures/', {'facture': facture.pk, 'motif': 'Accord'}).status_code, 403)
        self.assertContains(self.client.get('/maintenance/factures/'), f'href="/e/factures-fournisseurs/{facture.pk}/"')
        self.connecter('maintenance')
        page = self.client.get('/maintenance/factures/')
        self.assertEqual(page.context['s']['bloquees'], [facture])
        self.assertNotContains(page, '/e/factures-fournisseurs/')          # il ne les ouvre pas : le détail est ici
        self.assertNotContains(page, '/e/commandes-achat/')
        self.assertContains(page, 'Intervention de maintenance sur séchoir')
        self.assertContains(page, f'Attendu : {montant(450000)}')            # la ligne : commandé × reçu, face au facturé
        ligne = next(l for l in page.context['s']['interventions'] if l['ot'].equipement.code == 'SECH-02')
        self.assertEqual((ligne['engage'], ligne['facture_ht'], ligne['ecart'], ligne['etape']),
                         (450000, 495000, 45000, 'Facture bloquée : écart à valider'))
        self.assertContains(page, 'Valider l\'écart')
        _, message = self.poster('/maintenance/factures/', {'facture': facture.pk, 'motif': ''})
        self.assertIn('justifie', message)
        _, message = self.poster('/maintenance/factures/', {'facture': facture.pk, 'motif': 'Joint de vanne remplacé en plus, accord donné'})
        facture.refresh_from_db()
        self.assertEqual(facture.statut, 'VALIDEE')
        self.assertIn('comptabilisée', message)
        self.assertEqual(OrdreTravail.objects.get(equipement__code='SECH-02', externe=True).cout_sous_traitance(), 495000)
        self.assertEqual(self.taches().get('Factures de maintenance bloquées par un écart'), None)
        self.connecter('technicien')
        self.assertEqual(self.codes('/maintenance/factures/'), [403])
        if autre is not None:
            self.connecter('dg')
            self.assertEqual(self.codes(f'/e/factures-fournisseurs/{autre.pk}/'), [200])

    def test_le_forfait_se_facture_chaque_mois_avec_ses_ot_pour_justificatifs(self):
        forfait = self.contrat('Énergie')
        mois_dernier = (self.aujourd_hui.replace(day=1) - timedelta(days=1)).replace(day=1)
        self.connecter('maintenance')
        page = self.client.get(f'/maintenance/factures/?du={mois_dernier:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        ligne, = page.context['s']['forfaits']
        self.assertEqual(([f.statut for f in ligne['factures']], [ot.equipement.code for ot in ligne['ordres']]), (['VALIDEE'], ['GE-01']))
        self.assertNotContains(self.client.get(f'/e/contrats-maintenance/{forfait.pk}/'), '/action/facturer/')
        self.connecter('compta')
        _, message = self.poster(f'/e/contrats-maintenance/{forfait.pk}/action/facturer/', {
            'reference': f'ES-{self.aujourd_hui:%Y%m}', 'date': f'{self.aujourd_hui:%Y-%m-%d}', 'periode': f'{self.aujourd_hui:%Y-%m}',
            'montant': '300000'})
        self.assertIn(f'{self.aujourd_hui:%m/%Y}', message)
        facture = FactureFournisseur.objects.get(reference=f'ES-{self.aujourd_hui:%Y%m}')
        self.assertEqual((facture.statut, facture.lignes.get().origine()), ('BROUILLON', f'Forfait {forfait.numero} — {self.aujourd_hui:%m/%Y}'))
        _, message = self.poster(f'/e/contrats-maintenance/{forfait.pk}/action/facturer/', {
            'reference': 'ES-BIS', 'date': f'{self.aujourd_hui:%Y-%m-%d}', 'periode': f'{self.aujourd_hui:%Y-%m}', 'montant': '300000'})
        self.assertIn('déjà facturée', message)
        self.connecter('maintenance')
        self.assertEqual(self.client.post(f'/e/contrats-maintenance/{forfait.pk}/action/facturer/', {}).status_code, 403)


class Profils(Demo):

    def test_le_menu_et_l_accueil_suivent_le_profil(self):
        self.connecter('maintenance')
        self.assertEqual(self.menu('Maintenance'), [
            'Contrats de maintenance', 'Coûts de maintenance', 'Demandes d\'intervention', 'Factures de maintenance',
            'Fiabilité des équipements', 'Ordres de travail', 'Parc d\'équipements', 'Pièces critiques et réapprovisionnement',
            'Plan de charge', 'Plans de maintenance préventive'])
        self.assertIn('Pièces critiques', self.menu('Paramétrage'))
        maintenance = {l for l, _, _ in ind.taches(User.objects.get(username='maintenance'))}
        self.assertEqual({l: n for l, n in self.taches().items() if l in maintenance}, {
            'Demandes d\'intervention à qualifier': 1, 'Ordres de travail à planifier': 4,          # dont la vidange d'un camion
            'Ordres de travail en attente de pièce': 1,
            'Ordres de travail terminés à clôturer': 1, 'Pièces critiques à réapprovisionner': 1, 'Ordres de travail à exécuter': 1,
            'Factures de maintenance bloquées par un écart': 1})
        self.assertEqual(self.codes('/e/types-maintenance/', '/e/causes-defaillance/', '/e/techniciens/'), [200, 200, 200])
        self.connecter('technicien')
        self.assertEqual(self.taches().get('Ordres de travail à exécuter'), 1)
        self.assertEqual(self.client.get('/e/techniciens/nouveau/').status_code, 403)
        self.connecter('production')
        self.assertEqual(self.menu('Maintenance'), ['Demandes d\'intervention', 'Ordres de travail', 'Parc d\'équipements', 'Plan de charge'])
        self.connecter('compta')
        self.assertEqual(self.menu('Maintenance'), ['Contrats de maintenance', 'Coûts de maintenance', 'Factures de maintenance',
                                                    'Ordres de travail', 'Parc d\'équipements'])
        self.connecter('achats')
        self.assertEqual(self.taches().get('Visites contractuelles à commander'), 1)
        self.assertEqual(self.menu('Maintenance'), ['Contrats de maintenance', 'Factures de maintenance',
                                                    'Pièces critiques et réapprovisionnement'])
        self.connecter('rh')
        self.assertEqual(self.menu('Maintenance'), [])

    def test_les_formulaires_ne_proposent_que_les_equipements_en_service_et_les_salaries_actifs(self):
        sechoir = self.equipement('SECH-01')
        Equipement.objects.create(code='SECH-09', designation='Séchoir retiré', niveau='MACHINE', parent=sechoir.parent, actif=False)
        Tiers.objects.create(type='SALARIE', nom='Ancien mécanicien', actif=False)
        self.connecter('maintenance')
        for adresse, champ in (('/e/plans-preventifs/nouveau/', 'equipement'), ('/e/pieces-critiques/nouveau/', 'equipements'),
                               ('/e/ordres-travail/nouveau/', 'equipement'), ('/e/demandes-intervention/nouveau/', 'equipement'),
                               ('/e/equipements/nouveau/', 'parent')):
            proposes = {e.code for e in self.client.get(adresse).context['form'].fields[champ].queryset}
            self.assertEqual((adresse, 'SECH-01' in proposes, 'LS1' in proposes, 'SECH-09' in proposes),
                             (adresse, True, champ == 'parent', False))   # une ligne ne fait que porter ses machines ; pas de machine retirée
        salaries = self.client.get('/e/techniciens/nouveau/').context['form'].fields['salarie'].queryset
        self.assertEqual(({(t.type, t.actif) for t in salaries}, salaries.filter(nom='Ancien mécanicien').exists()), ({('SALARIE', True)}, False))

    def test_le_cout_horaire_d_un_technicien_ne_se_choisit_que_parmi_les_actifs(self):
        Technicien.objects.create(nom='Ancien technicien', taux_horaire=2500, actif=False)
        ot = OrdreTravail.objects.get(equipement__code='GE-01', statut='A_PLANIFIER')
        self.connecter('maintenance')
        formulaire = self.client.get(f'/e/ordres-travail/{ot.pk}/modifier/').context['form']
        self.assertEqual(set(formulaire.fields['technicien'].queryset), set(Technicien.objects.filter(actif=True)))
        self.assertEqual(TempsPasse.objects.filter(technicien__actif=False).count(), 0)
