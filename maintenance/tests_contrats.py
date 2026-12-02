"""Tests du module 10, deuxième livraison : contrats de maintenance et prestataires externes (§ 10.6), clôture de l'OT
externalisé, rapprochement et blocage de la facture (RG-10.3), suivi des factures (§ 10.8)."""
from datetime import date
from decimal import Decimal as D

from django.core.exceptions import ValidationError

from achats import services as acs
from achats.models import DemandeAchat, Offre
from compta import services as cs
from compta.models import FactureFournisseur
from core.ecrans import ACHATS, COMPTA, DG
from core.models import Article, CategorieArticle, EcritureAnalytique, ErreurMetier, LigneEcriture, Tiers
from maintenance import contrats as ct
from maintenance import indicateurs as ind
from maintenance import services as s
from maintenance.models import ContratMaintenance, OrdreTravail, TempsPasse
from maintenance.tests import Base, utilisateur


class BaseContrats(Base):
    """Thermo Services CI entretient les séchoirs et leurs brûleurs ; Industrie Maintenance est un second prestataire."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.achats, cls.compta, cls.dg = utilisateur('achats', ACHATS), utilisateur('compta', COMPTA), utilisateur('dg', DG)
        cls.thermo = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Thermo Services CI')
        cls.autre = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Industrie Maintenance')
        cls.prestation = Article.objects.create(code='PREST-SECH', designation='Intervention sur séchoir', categorie='SERVICE',
                                                famille=CategorieArticle.objects.get(code='TRAVAUX'), unite='u')

    def contrat(self, signer=True, **champs):
        contrat = ContratMaintenance.objects.create(**{
            'prestataire': self.thermo, 'objet': 'Maintenance des séchoirs et de leurs brûleurs', 'equipement': self.sechoir,
            'type': 'INTERVENTION', 'date_debut': date(2026, 1, 1), 'date_fin': date(2026, 12, 31), 'article': self.prestation,
            'prix_intervention': 450000, **champs})
        if signer:
            ct.signer(contrat, self.dg)
        return contrat

    def commande_de(self, ot):
        """Le circuit du module 2 jusqu'à la commande validée."""
        acs.approuver_demande(DemandeAchat.objects.get(ordre_travail=ot), self.achats)
        ot.refresh_from_db()
        acs.soumettre_commande(ot.commande)
        acs.valider_commande(ot.commande, self.dg)
        return ot.commande

    def executer(self, ot, jour=date(2026, 3, 5)):
        """Le prestataire intervient : l'OT est daté, exécuté et terminé, sans temps passés internes."""
        ot.date_prevue = jour
        ot.save()
        s.planifier(ot, self.resp)
        self.a(jour.year, jour.month, jour.day, 8, 0)
        s.demarrer(ot, self.tech)
        ot.cause, ot.remede = self.usure, 'Révision par le prestataire'
        ot.save()
        self.a(jour.year, jour.month, jour.day, 15, 0)
        s.terminer(ot, self.tech)
        return ot

    def externalise(self, contrat=None, **champs):
        """Un OT correctif du brûleur confié au prestataire du contrat, commandé et exécuté."""
        ot = self.ot(**{'equipement': self.bruleur, **champs})
        ct.externaliser(ot, self.resp, {'contrat': (contrat or self.contrat()).pk})
        self.commande_de(ot)
        return self.executer(ot)


class Contrats(BaseContrats):
    """§ 10.6 — le contrat : périmètre, périodicité, coût forfaitaire ou à l'intervention."""

    def test_le_contrat_se_signe_par_la_direction_et_couvre_son_perimetre(self):
        contrat = self.contrat(signer=False)
        self.assertEqual((contrat.numero, contrat.statut, contrat.couvre(self.bruleur), contrat.tarif()),
                         ('CTM-2026-0001', 'BROUILLON', False, '450\u202f000 FCFA par intervention'))
        with self.assertRaisesMessage(ErreurMetier, 'direction'):
            ct.signer(contrat, self.resp)
        self.assertIn('31/12/2026', ct.signer(contrat, self.dg))
        self.assertEqual((contrat.statut, contrat.signe_par, contrat.date_signature), ('ACTIF', self.dg, date(2026, 3, 2)))
        with self.assertRaisesMessage(ErreurMetier, 'déjà signé'):
            ct.signer(contrat, self.dg)
        self.assertEqual([contrat.couvre(e) for e in (self.sechoir, self.bruleur, self.presse, self.ligne)], [True, True, False, False])
        self.assertEqual([contrat.couvre(self.sechoir, jour) for jour in (date(2025, 12, 31), date(2026, 1, 1), date(2026, 12, 31),
                                                                         date(2027, 1, 1))], [False, True, True, False])
        self.a(2027, 1, 2, 8, 0)
        self.assertFalse(contrat.couvre(self.sechoir))                    # échu
        with self.assertRaisesMessage(ErreurMetier, 'responsable maintenance'):
            ct.clore(contrat, self.tech)
        ct.clore(contrat, self.resp)
        self.assertEqual(contrat.statut, 'CLOS')
        with self.assertRaisesMessage(ErreurMetier, 'en vigueur'):
            ct.clore(contrat, self.dg)

    def test_un_contrat_incomplet_est_ecarte(self):
        for champs, cle in ((dict(prix_intervention=None), 'prix_intervention'),
                            (dict(type='FORFAIT', montant_forfait=None, facturation='MENSUELLE'), 'montant_forfait'),
                            (dict(type='FORFAIT', montant_forfait=300000, facturation=''), 'facturation'),
                            (dict(date_fin=date(2025, 12, 31)), 'date_fin'),
                            (dict(periodicite_visites=3, unite_visites='MOIS'), 'prochaine_visite'),
                            (dict(periodicite_visites=3, prochaine_visite=date(2026, 3, 10)), 'periodicite_visites'),
                            (dict(prochaine_visite=date(2026, 3, 10)), 'periodicite_visites'),
                            (dict(article=self.roulement), 'article')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                ContratMaintenance(**{'prestataire': self.thermo, 'objet': 'Essai', 'equipement': self.sechoir, 'type': 'INTERVENTION',
                                      'date_debut': date(2026, 1, 1), 'date_fin': date(2026, 12, 31), 'article': self.prestation,
                                      'prix_intervention': 450000, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        self.contrat(signer=False, date_fin=date(2026, 1, 1)).full_clean()         # un contrat d'un jour
        forfait = self.contrat(signer=False, type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='TRIMESTRIELLE')
        forfait.full_clean()
        self.assertEqual(forfait.tarif(), '300\u202f000 FCFA trimestrielle')
        incomplet = self.contrat(signer=False, prix_intervention=None)
        with self.assertRaisesMessage(ErreurMetier, 'prix'):
            ct.signer(incomplet, self.dg)                                 # la signature contrôle le contrat
        self.assertEqual(ContratMaintenance.objects.get(pk=incomplet.pk).statut, 'BROUILLON')

    def test_les_visites_se_succedent_selon_la_periodicite_du_contrat(self):
        for periodicite, unite, attendu in ((3, 'MOIS', date(2026, 5, 28)), (2, 'SEMAINES', date(2026, 3, 14)), (10, 'JOURS', date(2026, 3, 10))):
            contrat = ContratMaintenance(periodicite_visites=periodicite, unite_visites=unite)
            self.assertEqual(contrat.visite_suivante(date(2026, 2, 28)), attendu)


class Circuits(BaseContrats):
    """§ 10.6 — les trois circuits : commande directe sous contrat, appel d'offres, visite contractuelle."""

    def test_sous_contrat_l_ot_genere_une_demande_pre_remplie_qui_devient_commande_a_son_approbation(self):
        contrat = self.contrat()
        ot = self.ot(equipement=self.bruleur, description='Révision du brûleur par le constructeur', date_prevue=date(2026, 3, 9))
        with self.assertRaisesMessage(ErreurMetier, 'responsable'):
            ct.externaliser(ot, self.tech, {'contrat': contrat.pk})
        self.assertIn('pré-remplie au tarif du contrat (450\u202f000 FCFA)', ct.externaliser(ot, self.resp, {'contrat': contrat.pk}))
        da = DemandeAchat.objects.get(ordre_travail=ot)
        offre, = da.offres.all()
        self.assertEqual((ot.externe, ot.contrat, ot.prestataire, da.statut, da.date_besoin, da.entrepot, offre.fournisseur),
                         (True, contrat, self.thermo, 'SOUMISE', date(2026, 3, 9), self.magasin, self.thermo))
        self.assertEqual([(lo.ligne.article, lo.ligne.quantite, lo.prix_unitaire, lo.ligne.centre_cout) for lo in offre.lignes.all()],
                         [(self.prestation, 1, 450000, self.maint)])
        self.assertIn(ot.numero, da.objet)
        with self.assertRaisesMessage(ErreurMetier, 'déjà confié'):
            ct.externaliser(ot, self.resp, {'contrat': contrat.pk})
        acs.approuver_demande(da, self.achats)                             # approuvée : convertie en commande
        ot.refresh_from_db()
        self.assertEqual((ot.commande.fournisseur, ot.commande.statut, ot.commande.demande, da.offres.get().retenue,
                          ot.commande.contrat_maintenance), (self.thermo, 'BROUILLON', da, True, contrat))
        acs.soumettre_commande(ot.commande)
        acs.valider_commande(ot.commande, self.dg)
        self.assertEqual(OrdreTravail.objects.filter(commande=ot.commande).count(), 1)  # la commande d'un OT n'en crée pas d'autre
        self.assertEqual(ot.commande.receptions.get().type, 'TRAVAUX')

    def test_sans_contrat_l_appel_d_offres_choisit_le_prestataire_et_met_l_ot_a_jour(self):
        ot = self.ot(equipement=self.presse, description='Rebobinage du moteur de la presse')
        with self.assertRaisesMessage(ErreurMetier, 'article de service'):
            ct.externaliser(ot, self.resp, {'article': self.roulement.pk})         # une pièce n'est pas une prestation
        self.assertIn('pressenti : Thermo Services CI', ct.externaliser(ot, self.resp, {'article': self.prestation.pk,
                                                                                        'prestataire': self.thermo.pk}))
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual((ot.externe, ot.contrat, ot.prestataire, da.offres.count(), [(l.article, l.centre_cout) for l in da.lignes.all()]),
                         (True, None, self.thermo, 0, [(self.prestation, self.maint)]))
        acs.approuver_demande(da, self.achats)
        self.assertEqual(da.commandes.count(), 0)                         # pas de commande directe : mise en concurrence
        for fournisseur, prix in ((self.thermo, 520000), (self.autre, 480000)):
            offre = Offre.objects.create(demande=da, fournisseur=fournisseur, date=date(2026, 3, 3))
            acs.preparer_offre(offre)
            offre.lignes.update(prix_unitaire=prix)
        acs.retenir_offre(da.offres.get(fournisseur=self.autre), self.achats)
        ot.refresh_from_db()
        self.assertEqual((ot.prestataire, ot.commande, ot.commande.total(), ot.commande.contrat_maintenance),
                         (self.autre, da.commandes.get(), 480000, None))

    def test_l_annulation_de_l_ot_arrete_l_appel_d_offres_en_cours(self):
        ot = self.ot(equipement=self.presse)
        ct.externaliser(ot, self.resp, {'article': self.prestation.pk})
        da = DemandeAchat.objects.get(ordre_travail=ot)
        acs.approuver_demande(da, self.achats)                             # les achats consultent les prestataires
        s.annuler(ot, self.resp, {'motif': 'Réparé par l\'équipe interne'})
        da.refresh_from_db()
        self.assertEqual(da.statut, 'REFUSEE')

    def test_l_annulation_apres_une_commande_refusee_garde_la_demande_commandee(self):
        ot = self.ot(equipement=self.presse)
        ct.externaliser(ot, self.resp, {'article': self.prestation.pk})
        da = DemandeAchat.objects.get(ordre_travail=ot)
        acs.approuver_demande(da, self.achats)
        offre = Offre.objects.create(demande=da, fournisseur=self.thermo, date=date(2026, 3, 3))
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=520000)
        acs.retenir_offre(offre, self.achats)
        ot.refresh_from_db()
        acs.soumettre_commande(ot.commande)
        acs.refuser_commande(ot.commande, self.dg, {'motif': 'Trop cher'})
        s.annuler(ot, self.resp, {'motif': 'Réparé en interne'})
        da.refresh_from_db()
        self.assertEqual(da.statut, 'COMMANDEE')                          # l'historique de l'achat reste lisible

    def test_sans_prestataire_pressenti_l_appel_d_offres_reste_ouvert(self):
        ot = self.ot(equipement=self.presse)
        message = ct.externaliser(ot, self.resp, {'article': self.prestation.pk, 'prestataire': ''})
        self.assertNotIn('pressenti', message)
        self.assertEqual((ot.externe, ot.prestataire), (True, None))

    def test_seul_un_ot_qui_n_a_pas_commence_se_confie_a_un_prestataire(self):
        contrat = self.contrat()
        ot = self.planifie()
        s.demarrer(ot, self.tech)
        with self.assertRaisesMessage(ErreurMetier, 'pas commencé'):
            ct.externaliser(ot, self.resp, {'contrat': contrat.pk})
        planifie = self.planifie(self.ot(equipement=self.bruleur))
        ct.externaliser(planifie, self.resp, {'contrat': contrat.pk})       # planifié, il n'a pas commencé
        self.assertTrue(planifie.externe)

    def test_les_pieces_d_un_ot_externalise_ne_font_pas_sa_commande(self):
        """La commande des pièces d'un OT confié au prestataire ne remplace pas celle de sa prestation."""
        ot = self.ot(equipement=self.bruleur)
        ct.externaliser(ot, self.resp, {'contrat': self.contrat().pk})
        pieces = s.demande_achat('Pièces pour la révision', self.magasin, [(self.joint, 2)], ordre=ot)
        self.commander(pieces)
        ot.refresh_from_db()
        self.assertEqual((ot.commande, ot.prestataire), (None, self.thermo))

    def test_la_visite_contractuelle_se_commande_et_sa_confirmation_cree_l_ot(self):
        contrat = self.contrat(periodicite_visites=3, unite_visites='MOIS', prochaine_visite=date(2026, 3, 10))
        self.assertEqual(ct.visites_a_commander(), [contrat])
        reparation = self.ot(equipement=self.bruleur)
        ct.externaliser(reparation, self.resp, {'contrat': contrat.pk})
        acs.approuver_demande(DemandeAchat.objects.get(ordre_travail=reparation), self.achats)   # une prestation en commande
        self.assertEqual(ct.visites_a_commander(), [contrat])             # n'est pas la visite
        with self.assertRaisesMessage(ErreurMetier, 'achats'):
            ct.commander_visite(contrat, self.tech)
        self.assertIn('visite du 10/03/2026', ct.commander_visite(contrat, self.achats))
        commande = contrat.commandes.get(demande__isnull=True)
        self.assertEqual((commande.statut, commande.fournisseur, commande.demande, commande.entrepot,
                          [(l.article, l.quantite, l.prix_unitaire, l.centre_cout) for l in commande.lignes.all()]),
                         ('SOUMISE', self.thermo, None, self.magasin, [(self.prestation, 1, 450000, self.maint)]))
        self.assertEqual(ct.visites_a_commander(), [])                    # déjà commandée
        with self.assertRaisesMessage(ErreurMetier, 'déjà commandée'):
            ct.commander_visite(contrat, self.achats)
        acs.valider_commande(commande, self.dg)                           # la confirmation crée l'OT
        ot = OrdreTravail.objects.get(commande=commande)
        self.assertEqual((ot.origine, ot.externe, ot.contrat, ot.prestataire, ot.type, ot.statut, ot.date_prevue, ot.equipement,
                          ot.priorite), ('CONTRAT', True, contrat, self.thermo, self.systematique, 'PLANIFIE', date(2026, 3, 10),
                                         self.sechoir, 'HAUTE'))
        contrat.refresh_from_db()
        self.assertEqual(contrat.prochaine_visite, date(2026, 6, 10))
        self.assertEqual(ct.visites_a_commander(), [])                    # la suivante est loin
        self.a(2026, 5, 26, 8, 0)
        self.assertEqual(ct.visites_a_commander(), [contrat])             # quinze jours avant
        self.a(2026, 5, 25, 8, 0)
        self.assertEqual(ct.visites_a_commander(), [])
        self.a(2026, 6, 1, 8, 0)
        ct.clore(contrat, self.resp)
        self.assertEqual(ct.visites_a_commander(), [])                    # un contrat clos ne commande plus de visite

    def test_une_visite_refusee_ou_hors_contrat_ne_cree_rien(self):
        contrat = self.contrat(periodicite_visites=3, unite_visites='MOIS', prochaine_visite=date(2026, 3, 10),
                               type_visites=self.reglementaire)
        ct.commander_visite(contrat, self.achats)
        acs.refuser_commande(contrat.commandes.get(), self.dg, {'motif': 'Date à revoir avec le prestataire'})
        self.assertEqual(ct.visites_a_commander(), [contrat])             # la visite reste à commander
        ct.commander_visite(contrat, self.achats)
        commande = contrat.commandes.get(statut='SOUMISE')
        acs.valider_commande(commande, self.dg)
        self.assertEqual(OrdreTravail.objects.get(commande=commande).type, self.reglementaire)
        ContratMaintenance.objects.filter(pk=contrat.pk).update(prochaine_visite=date(2026, 12, 31))
        self.a(2026, 12, 20, 8, 0)
        self.assertEqual(ct.visites_a_commander(), [contrat])             # le dernier jour du contrat
        ContratMaintenance.objects.filter(pk=contrat.pk).update(prochaine_visite=date(2027, 1, 5))
        contrat.refresh_from_db()
        self.a(2026, 12, 28, 8, 0)
        self.assertEqual(ct.visites_a_commander(), [])                    # après la fin du contrat
        with self.assertRaisesMessage(ErreurMetier, 'sort du contrat'):
            ct.commander_visite(contrat, self.achats)
        forfait = self.contrat(type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='MENSUELLE',
                               periodicite_visites=1, unite_visites='MOIS', prochaine_visite=date(2026, 12, 30))
        self.assertEqual(ct.visites_a_commander(), [])
        with self.assertRaisesMessage(ErreurMetier, 'plan préventif'):
            ct.commander_visite(forfait, self.achats)

    def test_la_visite_prend_la_premiere_nature_preventive_a_date_active(self):
        from maintenance.models import TypeMaintenance
        contrat = self.contrat(periodicite_visites=6, unite_visites='MOIS', prochaine_visite=date(2026, 3, 10))
        TypeMaintenance.objects.filter(pk=self.systematique.pk).update(actif=False)
        TypeMaintenance.objects.create(code='AMELIO', libelle='Amélioration programmée', famille='AMELIORATIF', declencheur='CALENDRIER')
        visite = TypeMaintenance.objects.create(code='VISITE', libelle='Visite constructeur', famille='PREVENTIF', declencheur='CALENDRIER')
        ct.commander_visite(contrat, self.achats)
        acs.valider_commande(contrat.commandes.get(), self.dg)
        self.assertEqual(OrdreTravail.objects.get(contrat=contrat).type, visite)
        TypeMaintenance.objects.filter(pk=visite.pk).update(actif=False)
        ct.commander_visite(contrat, self.achats)
        commande = contrat.commandes.get(statut='SOUMISE')
        with self.assertRaisesMessage(ErreurMetier, 'Aucun type de maintenance préventive'):
            acs.valider_commande(commande, self.dg)
        commande.refresh_from_db()
        self.assertEqual(commande.statut, 'SOUMISE')                     # la validation n'a pas eu lieu

    def test_un_contrat_ne_couvre_que_son_perimetre_en_vigueur(self):
        contrat = self.contrat()
        with self.assertRaisesMessage(ErreurMetier, 'ne couvre pas'):
            ct.externaliser(self.ot(equipement=self.presse), self.resp, {'contrat': contrat.pk})
        ct.clore(contrat, self.resp)
        with self.assertRaisesMessage(ErreurMetier, 'vigueur'):
            ct.externaliser(self.ot(), self.resp, {'contrat': contrat.pk})
        brouillon = self.contrat(signer=False)
        with self.assertRaisesMessage(ErreurMetier, 'vigueur'):
            ct.externaliser(self.ot(), self.resp, {'contrat': brouillon.pk})


class Execution(BaseContrats):
    """L'OT confié à un prestataire : ni technicien ni temps internes exigés ; une prestation commandée ne s'annule plus."""

    def test_l_ot_externalise_s_execute_sans_technicien_ni_temps_internes(self):
        from core.models import Historique
        ot = self.ot(equipement=self.bruleur, date_prevue=date(2026, 3, 5))
        ct.externaliser(ot, self.resp, {'contrat': self.contrat().pk})
        self.assertEqual(s.planifier(ot, self.resp), f'{ot.numero} planifié le 05/03/2026 : Thermo Services CI.')
        self.executer(ot)
        self.assertEqual((ot.statut, ot.technicien, ot.temps.count()), ('TERMINE', None, 0))
        details = list(Historique.objects.filter(objet_type='Ordre de travail', objet_id=str(ot.pk)).values_list('action', 'detail'))
        self.assertIn(('Début de l\'intervention', 'Thermo Services CI'), details)
        self.assertFalse([d for _, d in details if 'None' in d])
        interne = self.ot(technicien=None, date_prevue=date(2026, 3, 5))
        with self.assertRaisesMessage(ErreurMetier, 'technicien'):
            s.planifier(interne, self.resp)                               # en interne, le technicien reste exigé

    def test_une_prestation_commandee_ne_s_annule_plus(self):
        contrat = self.contrat()
        commandee = self.ot(equipement=self.bruleur)
        ct.externaliser(commandee, self.resp, {'contrat': contrat.pk})
        self.commande_de(commandee)
        with self.assertRaisesMessage(ErreurMetier, 'commandée'):
            s.annuler(commandee, self.resp, {'motif': 'Plus nécessaire'})
        demandee = self.ot(equipement=self.bruleur)
        ct.externaliser(demandee, self.resp, {'contrat': contrat.pk})
        s.annuler(demandee, self.resp, {'motif': 'Réparé en interne'})   # la demande d'achat n'engage rien
        self.assertEqual((demandee.statut, DemandeAchat.objects.get(ordre_travail=demandee).statut), ('ANNULE', 'REFUSEE'))


class Facturation(BaseContrats):
    """RG-10.3 — la clôture de l'OT vaut réception de la prestation ; la facture se rapproche et un écart la bloque."""

    def test_la_cloture_vaut_reception_et_autorise_la_facturation(self):
        ot = self.externalise()
        self.assertEqual(cs.a_facturer(self.thermo)[0], [])                # rien à facturer avant la clôture
        self.a(2026, 3, 6, 9, 0)
        self.assertIn('clôturé', s.cloturer(ot, self.resp))
        reception = ot.commande.receptions.get()
        self.assertEqual((reception.statut, reception.date, ot.commande.statut), ('VALIDEE', date(2026, 3, 6), 'SOLDEE'))
        ligne, = cs.a_facturer(self.thermo)[0]
        self.assertEqual((ligne['reste'], ligne['montant']), (1, 450000))
        charge = LigneEcriture.objects.filter(ecriture__piece=reception.numero, compte__numero='624').get()
        self.assertEqual((charge.debit, charge.ecriture.date), (450000, date(2026, 3, 6)))
        self.assertEqual(sum(e.montant for e in EcritureAnalytique.objects.filter(piece=reception.numero, centre_cout=self.maint)), 450000)
        self.assertEqual(ind.cout_ot(ot), {'main_oeuvre': 0, 'pieces': 0, 'sous_traitance': 450000, 'total': 450000})
        self.assertEqual(ot.cout_total(), 450000)

    def test_la_cloture_ne_receptionne_que_la_prestation_et_une_seule_fois(self):
        from achats.models import LigneCommande
        ot = self.ot(equipement=self.bruleur)
        ct.externaliser(ot, self.resp, {'contrat': self.contrat().pk})
        acs.approuver_demande(DemandeAchat.objects.get(ordre_travail=ot), self.achats)
        ot.refresh_from_db()
        LigneCommande.objects.create(commande=ot.commande, article=self.joint, quantite=1, prix_unitaire=30000)   # le joint fourni avec
        acs.soumettre_commande(ot.commande)
        acs.valider_commande(ot.commande, self.dg)
        self.executer(ot)
        s.cloturer(ot, self.resp)
        self.assertEqual(sorted((r.type, r.statut) for r in ot.commande.receptions.all()), [('ENTREPOT', 'A_RECEVOIR'), ('TRAVAUX', 'VALIDEE')])
        deja = self.externalise()
        acs.valider_reception(deja.commande.receptions.get(), self.admin)  # réceptionnée avant la clôture
        s.cloturer(deja, self.resp)
        self.assertEqual(deja.statut, 'CLOTURE')

    def test_une_prestation_non_commandee_ne_se_receptionne_pas(self):
        ot = self.ot(equipement=self.bruleur)
        ct.externaliser(ot, self.resp, {'contrat': self.contrat().pk})
        self.executer(ot)
        with self.assertRaisesMessage(ErreurMetier, 'pas encore commandée'):
            s.cloturer(ot, self.resp)
        self.assertEqual(OrdreTravail.objects.get(pk=ot.pk).statut, 'TERMINE')

    def test_l_ecart_hors_tolerance_bloque_la_facture_jusqu_au_responsable_maintenance(self):
        ot = self.externalise()
        s.cloturer(ot, self.resp)
        lr = ot.commande.receptions.get().lignes.get()
        facture = cs.creer_facture(self.thermo, 'TS-2026-118', date(2026, 3, 6), [lr.pk])
        facture.lignes.update(prix_unitaire=500000)                        # 11 % au-dessus du tarif du contrat
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual((facture.statut, ct.de_maintenance(facture)), ('EN_CONTROLE', True))
        self.assertEqual([f for f in ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['bloquees']], [facture])
        with self.assertRaisesMessage(ErreurMetier, 'responsable maintenance'):
            ct.valider_ecart(facture, self.dg, {'motif': 'Accord'})
        with self.assertRaisesMessage(ErreurMetier, 'justifie'):
            ct.valider_ecart(facture, self.resp, {'motif': ' '})
        self.assertIn('comptabilisée', ct.valider_ecart(facture, self.resp, {'motif': 'Pièce d\'usure remplacée en plus, accord donné'}))
        facture.refresh_from_db()
        self.assertEqual((facture.statut, facture.ecart_accepte), ('VALIDEE', True))
        self.assertEqual(ind.cout_ot(ot)['sous_traitance'], 500000)        # le coût réel, une fois facturé
        with self.assertRaisesMessage(ErreurMetier, 'pas bloquée'):
            ct.valider_ecart(facture, self.resp, {'motif': 'Encore'})

    def test_une_facture_dans_la_tolerance_se_comptabilise_d_elle_meme(self):
        ot = self.externalise()
        s.cloturer(ot, self.resp)
        facture = cs.creer_facture(self.thermo, 'TS-2026-119', date(2026, 3, 6), [ot.commande.receptions.get().lignes.get().pk])
        facture.lignes.update(prix_unitaire=455000)                        # 1,1 % : dans la tolérance
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual(facture.statut, 'VALIDEE')
        suivi, = ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['interventions']
        self.assertEqual((suivi['ot'], suivi['engage'], suivi['facture_ht'], suivi['ecart'], suivi['etape']),
                         (ot, 450000, 455000, 5000, 'Facturé'))

    def test_le_suivi_montre_l_etape_de_chaque_prestation(self):
        contrat = self.contrat()
        a_valider = self.ot(equipement=self.bruleur)
        ct.externaliser(a_valider, self.resp, {'contrat': contrat.pk})
        acs.approuver_demande(DemandeAchat.objects.get(ordre_travail=a_valider), self.achats)
        en_cours = self.ot(equipement=self.bruleur)
        ct.externaliser(en_cours, self.resp, {'contrat': contrat.pk})
        self.commande_de(en_cours)
        recue = self.externalise()
        s.cloturer(recue, self.resp)
        etapes = {l['ot']: (l['etape'], l['factures'], l['ecart']) for l in ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['interventions']}
        self.assertEqual(etapes, {a_valider: ('Commande à valider', [], None), en_cours: ('Commandé : intervention en cours', [], None),
                                  recue: ('Réceptionné : à facturer', [], None)})
        avril = [l['ot'] for l in ct.suivi_factures(date(2026, 4, 1), date(2026, 4, 30))['interventions']]
        self.assertEqual(set(avril), {a_valider, en_cours})               # les ouvertes restent suivies ; la clôturée de mars, non

    def test_une_facture_hors_maintenance_reste_au_controle_habituel(self):
        da = s.demande_achat('Réapprovisionnement', self.magasin, [(self.roulement, 2)])
        reception = self.commander(da).receptions.get()
        acs.valider_reception(reception, self.admin)
        facture = cs.creer_facture(self.fournisseur, 'CFAO-77', date(2026, 3, 6), [reception.lignes.get().pk])
        facture.lignes.update(prix_unitaire=40000)
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual((facture.statut, ct.de_maintenance(facture)), ('EN_CONTROLE', False))
        with self.assertRaisesMessage(ErreurMetier, 'ne relève pas de la maintenance'):
            ct.valider_ecart(facture, self.resp, {'motif': 'x'})
        self.assertEqual(ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['bloquees'], [])

    def test_le_forfait_se_facture_par_periode_avec_les_ot_pour_justificatifs(self):
        contrat = self.contrat(type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='MENSUELLE')
        ot = self.ot(equipement=self.bruleur)
        self.assertIn('forfait', ct.externaliser(ot, self.resp, {'contrat': contrat.pk}))
        self.assertFalse(DemandeAchat.objects.filter(ordre_travail=ot).exists())    # pas d'achat par intervention
        self.executer(ot)
        s.cloturer(ot, self.resp)                                         # le service fait, sans réception
        donnees = {'reference': 'TS-F-03', 'date': '2026-03-31', 'periode': '2026-03', 'montant': '300 000'}
        with self.assertRaisesMessage(ErreurMetier, 'comptabilité'):
            ct.facturer_forfait(contrat, self.resp, donnees)
        self.assertIn('03/2026', ct.facturer_forfait(contrat, self.compta, donnees))
        facture = FactureFournisseur.objects.get(reference='TS-F-03')
        ligne = facture.lignes.get()
        self.assertEqual((facture.fournisseur, facture.date, ligne.contrat_maintenance, ligne.periode, ligne.prix_attendu, ligne.prix_unitaire,
                          ligne.centre_cout.code, ligne.compte.numero),
                         (self.thermo, date(2026, 3, 31), contrat, date(2026, 3, 1), 300000, 300000, 'MAINT-U01', '624'))
        self.assertTrue(ct.de_maintenance(facture))
        with self.assertRaisesMessage(ErreurMetier, 'déjà facturée'):
            ct.facturer_forfait(contrat, self.compta, {**donnees, 'reference': 'TS-F-03b'})
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual(facture.statut, 'VALIDEE')
        charge = LigneEcriture.objects.filter(ecriture__piece=facture.numero, compte__numero='624').get()
        self.assertEqual(charge.debit, 300000)
        self.assertEqual(sum(e.montant for e in EcritureAnalytique.objects.filter(piece=facture.numero, centre_cout=self.maint)), 300000)
        suivi = ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))
        forfait, = suivi['forfaits']
        self.assertEqual(([f.numero for f in forfait['factures']], [o.numero for o in forfait['ordres']]), ([facture.numero], [ot.numero]))
        avril, = ct.suivi_factures(date(2026, 4, 1), date(2026, 4, 30))['forfaits']
        self.assertEqual((avril['factures'], avril['ordres']), ([], []))   # ni la facture ni l'OT de mars
        self.assertEqual(suivi['interventions'], [])
        self.contrat(signer=False, type='FORFAIT', prix_intervention=None, montant_forfait=100000, facturation='MENSUELLE')
        self.assertEqual(len(ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['forfaits']), 1)   # pas le contrat non signé
        self.assertEqual(ct.suivi_factures(date(2025, 12, 1), date(2025, 12, 31))['forfaits'], [])     # avant le contrat
        self.assertEqual(ct.suivi_factures(date(2027, 1, 1), date(2027, 1, 31))['forfaits'], [])       # après
        mars = ind.couts(date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual((mars['detail']['sous_traitance'], {l['equipement'].code: l['sous_traitance'] for l in mars['equipements']}),
                         (300000, {'L-SECH1': 300000, 'SECH-01': 300000}))
        self.assertEqual(ind.couts(date(2026, 4, 1), date(2026, 4, 30))['detail']['sous_traitance'], 0)

    def test_un_forfait_se_facture_dans_son_contrat_et_pour_un_montant(self):
        contrat = self.contrat(type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='MENSUELLE',
                               date_debut=date(2026, 2, 10), date_fin=date(2026, 6, 30))
        for donnees, message in (({'periode': '2026-07'}, 'sort du contrat'), ({'periode': '2026-01'}, 'sort du contrat'),
                                 ({'periode': ''}, 'période'), ({'montant': 'trois cent mille'}, 'montant'), ({'montant': '0'}, 'positif'),
                                 ({'reference': ''}, 'numéro'), ({'date': '31/03/2026'}, 'date')):
            with self.subTest(donnees=donnees), self.assertRaisesMessage(ErreurMetier, message):
                ct.facturer_forfait(contrat, self.compta, {'reference': 'TS-F', 'date': '2026-03-31', 'periode': '2026-03', 'montant': '300000',
                                                          **donnees})
        ct.facturer_forfait(contrat, self.compta, {'reference': 'TS-F', 'date': '2026-02-28', 'periode': '2026-02', 'montant': '300000'})
        groupe = self.contrat(type='FORFAIT', prix_intervention=None, montant_forfait=200000, facturation='MENSUELLE', prestataire=self.autre)
        FactureFournisseur.objects.create(fournisseur=self.thermo, reference='IM-02', date=date(2026, 2, 28))     # même référence, autre fournisseur
        ct.facturer_forfait(groupe, self.compta, {'reference': 'IM-02', 'date': '2026-02-28', 'periode': '2026-02', 'montant': '200000'})
        self.assertEqual(FactureFournisseur.objects.filter(lignes__periode=date(2026, 2, 1)).count(), 2)     # chaque contrat son mois
        self.assertEqual({l['contrat']: [f.reference for f in l['factures']] for l in ct.suivi_factures(date(2026, 2, 1), date(2026, 2, 28))['forfaits']},
                         {contrat: ['TS-F'], groupe: ['IM-02']})
        with self.assertRaisesMessage(ErreurMetier, 'référence'):
            ct.facturer_forfait(contrat, self.compta, {'reference': 'TS-F', 'date': '2026-03-31', 'periode': '2026-03', 'montant': '300000'})
        a_l_intervention = self.contrat()
        with self.assertRaisesMessage(ErreurMetier, 'forfaitaire'):
            ct.facturer_forfait(a_l_intervention, self.compta, {'reference': 'X', 'date': '2026-03-31', 'periode': '2026-03', 'montant': '1'})
        brouillon = self.contrat(signer=False, type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='MENSUELLE')
        with self.assertRaisesMessage(ErreurMetier, 'non signé'):
            ct.facturer_forfait(brouillon, self.compta, {'reference': 'Y', 'date': '2026-03-31', 'periode': '2026-03', 'montant': '1'})

    def test_un_forfait_hors_tolerance_attend_aussi_le_responsable_maintenance(self):
        contrat = self.contrat(type='FORFAIT', prix_intervention=None, montant_forfait=300000, facturation='MENSUELLE')
        ct.facturer_forfait(contrat, self.compta, {'reference': 'TS-F-04', 'date': '2026-04-30', 'periode': '2026-04', 'montant': '360000'})
        facture = FactureFournisseur.objects.get(reference='TS-F-04')
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual(facture.statut, 'EN_CONTROLE')
        ct.valider_ecart(facture, self.resp, {'motif': 'Révision du tarif au 1er avril'})
        self.assertEqual(LigneEcriture.objects.filter(ecriture__piece=facture.numero, compte__numero='624').get().debit, 360000)

    def test_la_sous_traitance_compte_a_sa_reception_dans_les_couts(self):
        ot = self.externalise()
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 5), heures=2)    # l'accompagnement interne
        self.a(2026, 4, 2, 9, 0)
        s.cloturer(ot, self.resp)
        mars, avril = ind.couts(date(2026, 3, 1), date(2026, 3, 31)), ind.couts(date(2026, 4, 1), date(2026, 4, 30))
        self.assertEqual((mars['detail']['main_oeuvre'], mars['detail']['sous_traitance'], avril['detail']['sous_traitance']),
                         (6000, 0, 450000))
        self.assertEqual({l['equipement'].code: l['total'] for l in avril['equipements']},
                         {'L-SECH1': 450000, 'SECH-01': 450000, 'SECH-01-BR': 450000})
        self.assertEqual(ind.cout_ot(ot)['total'], D('456000'))
