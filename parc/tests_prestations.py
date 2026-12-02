"""Tests du module 11, deuxième livraison : prestations confiées à un garage ou à un transporteur (§ 11.2.1, RG-11.2 à
RG-11.4). L'OT part toujours en premier : demande d'achat déjà approuvée et cotation initiale mise en concurrence pour un
fournisseur ponctuel, commande d'appel directe sous contrat-cadre ; la clôture vaut réception ; l'écart de la facture est
signalé à l'acheteur."""
from datetime import date

from django.core.exceptions import ValidationError

from achats import services as acs
from achats.models import DemandeAchat, Offre
from compta import services as cs
from core.ecrans import ACHATS, DG
from core.models import Article, CategorieArticle, CentreCout, EcritureAnalytique, ErreurMetier, Tiers
from maintenance import contrats as ct
from maintenance import services as ms
from maintenance.models import CauseDefaillance, ContratMaintenance, Equipement, OrdreTravail
from maintenance.tests import utilisateur
from parc import affectations as pa
from parc import indicateurs as ind
from parc import prestations as pp
from parc.models import Affectation
from parc.tests import Base, heure


class Prestations(Base):
    """Le Garage Moderne de Treichville et Ivoire Poids Lourds réparent les camions ; Transports Konan fait des tournées."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.achats, cls.dg = utilisateur('achats', ACHATS), utilisateur('dg', DG)
        cls.garage = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage Moderne de Treichville')
        cls.ipl = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Ivoire Poids Lourds')
        cls.konan = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Transports Konan')
        cls.reparation = Article.objects.create(code='PREST-GARAGE', designation='Réparation de véhicule en garage', categorie='SERVICE',
                                                famille=CategorieArticle.objects.get(code='TRAVAUX'), unite='u')
        cls.transport = Article.objects.create(code='TRANSPORT-COLLECTE', designation='Tournée de collecte confiée', categorie='SERVICE',
                                               famille=CategorieArticle.objects.get(code='TRANSPORTS'), unite='u')
        cls.col_aboisso = CentreCout.objects.create(code='COL-ABOISSO', libelle='Collecte — bassin d\'Aboisso', zone=cls.aboisso)
        cls.usure = CauseDefaillance.objects.get(code='USURE')

    def ot(self, **champs):
        return OrdreTravail.objects.create(**{'equipement': self.camion.equipement, 'type': self.corrective, 'date_prevue': date(2026, 3, 3),
                                              'description': 'L\'embrayage patine : remplacement du kit', **champs})

    def cadre(self, signer=True, **champs):
        contrat = ContratMaintenance.objects.create(**{
            'prestataire': self.garage, 'objet': 'Entretien et réparation des camions', 'flotte': True, 'type': 'INTERVENTION',
            'date_debut': date(2026, 1, 1), 'date_fin': date(2026, 12, 31), 'article': self.reparation, 'prix_intervention': 150000, **champs})
        if signer:
            ct.signer(contrat, self.dg)
        return contrat

    def ponctuel(self, ot, cotation='450 000'):
        return pp.confier(ot, self.parc, {'article': self.reparation.pk, 'prestataire': self.garage.pk, 'cotation': cotation})

    def executer(self, ot):
        """Le garage intervient : le gestionnaire de flotte planifie, lance et termine l'OT."""
        ms.planifier(ot, self.parc)
        ms.demarrer(ot, self.parc)
        ot.cause, ot.remede = self.usure, 'Kit d\'embrayage remplacé par le garage'
        ot.save()
        ms.terminer(ot, self.parc)
        return ot

    def tournee(self, **champs):
        return Affectation.objects.create(**{
            'mode': 'EXTERNE', 'type_mission': 'COLLECTE', 'destination': 'Bassin d\'Aboisso', 'zone': self.aboisso,
            'prestataire': self.konan, 'article': self.transport, 'cotation': 250000, 'camion_externe': '7714 FD 01',
            'depart_prevu': heure(2026, 3, 2, 6, 0), 'retour_prevu': heure(2026, 3, 2, 19, 0), **champs})


class Garages(Prestations):
    """§ 11.2.1 — l'OT d'un véhicule confié à un garage."""

    def test_un_garage_ponctuel_recoit_une_demande_deja_approuvee_que_l_acheteur_met_en_concurrence(self):
        ot = self.ot()
        message = self.ponctuel(ot)
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual(message, f'{ot.numero} confié à un garage : demande d\'achat {da.numero} approuvée d\'office (RG-11.2), avec la '
                                  'cotation initiale de Garage Moderne de Treichville (450\u202f000 FCFA) que les achats mettent en concurrence.')
        ot.refresh_from_db()
        self.assertEqual((ot.externe, ot.prestataire, ot.contrat, ot.commande), (True, self.garage, None, None))
        self.assertEqual((da.statut, [(l.article, l.quantite, l.centre_cout) for l in da.lignes.all()]),
                         ('APPROUVEE', [(self.reparation, 1, self.centre_camion)]))          # le diagnostic vaut justification
        initiale = da.offres.get()
        self.assertEqual((initiale.fournisseur, initiale.reference, [l.prix_unitaire for l in initiale.lignes.all()]),
                         (self.garage, 'Cotation initiale', [450000]))
        concurrente = Offre.objects.create(demande=da, fournisseur=self.ipl, date=date(2026, 3, 2))
        acs.preparer_offre(concurrente)
        concurrente.lignes.update(prix_unitaire=420000)
        acs.retenir_offre(concurrente, self.achats)
        ot.refresh_from_db()
        self.assertEqual((ot.prestataire, ot.commande.fournisseur, ot.commande.total()), (self.ipl, self.ipl, 420000))

    def test_sans_cotation_la_demande_attend_les_offres_des_garages(self):
        ot = self.ot()
        message = pp.confier(ot, self.parc, {'article': self.reparation.pk})
        da = DemandeAchat.objects.get(ordre_travail=ot)
        self.assertEqual((da.statut, da.offres.count()), ('APPROUVEE', 0))
        self.assertNotIn('cotation', message)
        pressenti = self.ot()
        pp.confier(pressenti, self.parc, {'article': self.reparation.pk, 'prestataire': self.garage.pk})      # sans sa cotation
        self.assertEqual((pressenti.prestataire, DemandeAchat.objects.get(ordre_travail=pressenti).offres.count()), (self.garage, 0))
        with self.assertRaisesMessage(ErreurMetier, 'garage pressenti'):
            pp.confier(self.ot(), self.parc, {'article': self.reparation.pk, 'cotation': '300000'})
        with self.assertRaisesMessage(ErreurMetier, 'montant positif'):
            pp.confier(self.ot(), self.parc, {'article': self.reparation.pk, 'prestataire': self.garage.pk, 'cotation': '0'})

    def test_l_urgence_demarre_avant_la_commande_mais_la_cloture_attend_son_approbation(self):
        ot = self.ot()
        self.ponctuel(ot)
        self.executer(ot)                                                  # sans attendre l'appel d'offres (RG-11.2)
        self.assertEqual(ms.reprendre(ot, self.parc, {'motif': 'Bruit au débrayage'}), f'{ot.numero} renvoyé en exécution.')
        self.assertEqual(ms.terminer(ot, self.parc), f'{ot.numero} terminé : à clôturer par le gestionnaire de flotte.')
        with self.assertRaisesMessage(ErreurMetier, 'pas encore commandée'):
            ms.cloturer(ot, self.parc)
        acs.retenir_offre(DemandeAchat.objects.get(ordre_travail=ot).offres.get(), self.achats)
        ot.refresh_from_db()
        acs.soumettre_commande(ot.commande)
        with self.assertRaisesMessage(ErreurMetier, 'pas encore commandée'):
            ms.cloturer(ot, self.parc)                                     # soumise, pas encore approuvée (RG-11.3)
        acs.valider_commande(ot.commande, self.dg)
        ms.cloturer(ot, self.parc)
        ot.refresh_from_db()
        reception = ot.commande.receptions.get()
        self.assertEqual((ot.statut, reception.type, reception.statut), ('CLOTURE', 'TRAVAUX', 'VALIDEE'))   # la clôture vaut service fait

    def test_sous_contrat_cadre_l_ot_appelle_directement_la_commande(self):
        contrat = self.cadre()
        ot = self.ot()
        ordres = OrdreTravail.objects.count()
        message = pp.confier(ot, self.parc, {'contrat': contrat.pk})
        ot.refresh_from_db()
        commande = ot.commande
        self.assertEqual(message, f'{ot.numero} confié à Garage Moderne de Treichville sous le contrat-cadre {contrat.numero} : commande '
                                  f'{commande.numero} de 150\u202f000 FCFA, approuvée par la signature du contrat.')
        self.assertEqual((ot.contrat, ot.prestataire, DemandeAchat.objects.count()), (contrat, self.garage, 0))   # ni demande ni appel d'offres
        self.assertEqual((commande.statut, commande.contrat_maintenance, commande.fournisseur,
                          [(l.article, l.prix_unitaire, l.centre_cout) for l in commande.lignes.all()]),
                         ('VALIDEE', contrat, self.garage, [(self.reparation, 150000, self.centre_camion)]))
        self.assertEqual(OrdreTravail.objects.count(), ordres)            # pas de visite contractuelle créée en plus
        self.assertEqual(ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['interventions'], [])   # le parc la suit, pas l'atelier
        self.executer(ot)
        ms.cloturer(ot, self.parc)
        self.assertEqual(commande.receptions.get().statut, 'VALIDEE')

    def test_le_contrat_doit_couvrir_le_vehicule_et_etre_en_vigueur(self):
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        for contrat, message in ((self.cadre(flotte=False, equipement=sechoir), 'ne couvre pas'), (self.cadre(signer=False), 'en vigueur')):
            with self.subTest(message=message), self.assertRaisesMessage(ErreurMetier, message):
                pp.confier(self.ot(), self.parc, {'contrat': contrat.pk})
        forfait = self.cadre(flotte=False, equipement=self.camion.equipement, type='FORFAIT', prix_intervention=None, montant_forfait=90000,
                             facturation='MENSUELLE')
        ot = self.ot()
        self.assertIn('rien à commander', pp.confier(ot, self.parc, {'contrat': forfait.pk}))
        ot.refresh_from_db()
        self.assertEqual((ot.externe, ot.contrat, ot.prestataire, ot.commande), (True, forfait, self.garage, None))
        self.executer(ot)
        ms.cloturer(ot, self.parc)                                         # le forfait se facture par période, pas à l'OT
        self.assertEqual(OrdreTravail.objects.get(pk=ot.pk).statut, 'CLOTURE')
        self.assertEqual(ct.suivi_factures(date(2026, 3, 1), date(2026, 3, 31))['forfaits'], [])     # suivi par le parc, pas l'atelier

    def test_seul_un_vehicule_se_confie_a_un_garage_par_le_parc_ou_l_atelier(self):
        ot = self.ot()
        with self.assertRaisesMessage(ErreurMetier, 'parc automobile'):
            pp.confier(ot, self.tech, {'article': self.reparation.pk})
        with self.assertRaisesMessage(ErreurMetier, 'garage'):
            ct.externaliser(ot, self.resp, {'article': self.reparation.pk})       # le module 10 renvoie au parc automobile
        with self.assertRaisesMessage(ErreurMetier, 'Indiquez la prestation'):
            pp.confier(ot, self.parc, {})
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        with self.assertRaisesMessage(ErreurMetier, 'véhicule'):
            pp.confier(self.ot(equipement=sechoir), self.resp, {'article': self.reparation.pk})
        self.assertIn('confié', pp.confier(ot, self.resp, {'article': self.reparation.pk}))      # l'atelier peut aussi le décider
        with self.assertRaisesMessage(ErreurMetier, 'déjà confié'):
            pp.confier(ot, self.parc, {'article': self.reparation.pk})
        annule = self.ot()
        ms.annuler(annule, self.resp, {'motif': 'Doublon'})
        with self.assertRaisesMessage(ErreurMetier, 'ne se confie plus'):
            pp.confier(annule, self.parc, {'article': self.reparation.pk})

    def test_le_parc_et_non_l_atelier_suit_les_ot_confies(self):
        from maintenance import indicateurs as mind
        taches = lambda module, user: {l: n for l, n, _ in module.taches(user)}  # noqa: E731
        interne, confie = self.ot(), self.ot()
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        ct.externaliser(self.ot(equipement=sechoir), self.resp, {'article': self.reparation.pk})   # un OT de l'usine, confié aussi
        self.ponctuel(confie)
        parc = lambda: (taches(ind, self.parc)['OT confiés à un garage à planifier'],          # noqa: E731
                        taches(ind, self.parc)['OT confiés à un garage à clôturer (réception)'])
        self.assertEqual((parc(), taches(mind, self.resp)['Ordres de travail à planifier']), ((1, 0), 2))   # l'atelier : les siens
        self.executer(confie)
        self.assertEqual((parc(), taches(mind, self.resp)['Ordres de travail terminés à clôturer']), ((0, 1), 0))
        self.assertEqual(interne.statut, 'A_PLANIFIER')

    def test_le_parc_ne_conduit_que_les_ot_de_ses_vehicules_confies_a_un_garage(self):
        interne = self.ot(technicien=self.ali)
        with self.assertRaisesMessage(ErreurMetier, 'responsable maintenance'):
            ms.planifier(interne, self.parc)                               # l'atelier interne garde les siens
        ms.planifier(interne, self.resp)
        with self.assertRaisesMessage(ErreurMetier, 'équipe de maintenance'):
            ms.demarrer(interne, self.parc)
        confie = self.ot()
        self.ponctuel(confie)
        ms.planifier(confie, self.parc)
        self.assertEqual(OrdreTravail.objects.get(pk=confie.pk).statut, 'PLANIFIE')

    def test_l_annulation_retire_la_demande_tant_que_rien_n_est_commande(self):
        ot = self.ot()
        self.ponctuel(ot)
        ms.annuler(ot, self.parc, {'motif': 'Réparé par l\'atelier interne'})
        self.assertEqual((OrdreTravail.objects.get(pk=ot.pk).statut, DemandeAchat.objects.get(ordre_travail=ot).statut), ('ANNULE', 'REFUSEE'))
        sous_contrat = self.ot()
        pp.confier(sous_contrat, self.parc, {'contrat': self.cadre().pk})
        with self.assertRaisesMessage(ErreurMetier, 'commandée'):
            ms.annuler(sous_contrat, self.parc, {'motif': 'Trop tard'})


class Factures(Prestations):
    """RG-11.3 — la facture du garage est rapprochée de la commande et de la réception ; un écart est signalé à l'acheteur."""

    def facture_du_garage(self, prix):
        ot = self.ot()
        pp.confier(ot, self.parc, {'contrat': self.cadre().pk})
        self.executer(ot)
        ms.cloturer(ot, self.parc)
        ot.refresh_from_db()
        facture = cs.creer_facture(self.garage, 'GM-2026-031', date(2026, 3, 2), [ot.commande.receptions.get().lignes.get().pk])
        facture.lignes.update(prix_unitaire=prix)
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        return facture

    def test_l_ecart_de_la_facture_du_garage_est_signale_a_l_acheteur(self):
        facture = self.facture_du_garage(180000)                           # 20 % au-dessus du contrat
        self.assertEqual((facture.statut, pp.du_parc(facture), ct.de_maintenance(facture)), ('EN_CONTROLE', True, False))
        taches = lambda user: {l: n for l, n, _ in ind.taches(user)}      # noqa: E731
        self.assertEqual(taches(self.achats), {'Factures de prestations du parc bloquées par un écart': 1})
        for user in (self.resp, self.parc, self.compta, self.dg):
            with self.subTest(user=user.username), self.assertRaisesMessage(ErreurMetier, 'acheteur'):
                pp.valider_ecart(facture, user, {'motif': 'Accord'})
        with self.assertRaisesMessage(ErreurMetier, 'justifie'):
            pp.valider_ecart(facture, self.achats, {'motif': ' '})
        self.assertIn('comptabilisée', pp.valider_ecart(facture, self.achats, {'motif': 'Disques en plus : accord du garage'}))
        facture.refresh_from_db()
        self.assertEqual((facture.statut, facture.ecart_accepte), ('VALIDEE', True))
        reception = facture.lignes.get().ligne_reception.reception          # la charge, constatée à la clôture, va au véhicule
        self.assertEqual([(a.centre_cout, a.montant) for a in EcritureAnalytique.objects.filter(piece=reception.numero)],
                         [(self.centre_camion, 150000)])
        self.assertEqual(ind.cout_de_revient(self.camion, date(2026, 3, 1), date(2026, 3, 31))['entretien'], 180000)   # le coût facturé
        with self.assertRaisesMessage(ErreurMetier, 'pas bloquée'):
            pp.valider_ecart(facture, self.achats, {'motif': 'Encore'})

    def test_l_ecart_d_une_facture_hors_parc_ne_se_valide_pas_ici(self):
        from achats.models import CommandeAchat, LigneCommande
        commande = CommandeAchat.objects.create(fournisseur=self.petro, date=date(2026, 3, 2), entrepot=self.magasin)
        LigneCommande.objects.create(commande=commande, article=self.gasoil, quantite=1000, prix_unitaire=650, centre_cout=self.centre_camion)
        acs.soumettre_commande(commande)
        acs.valider_commande(commande, self.dg)
        reception = commande.receptions.get()
        acs.valider_reception(reception, self.achats)
        facture = cs.creer_facture(self.petro, 'PI-CUVE-1', date(2026, 3, 2), [reception.lignes.get().pk])
        facture.lignes.update(prix_unitaire=700)
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual((facture.statut, pp.du_parc(facture)), ('EN_CONTROLE', False))     # la cuve de l'usine : un achat ordinaire
        with self.assertRaisesMessage(ErreurMetier, 'ne relève pas du parc automobile'):
            pp.valider_ecart(facture, self.achats, {'motif': 'Hausse du prix à la pompe'})

    def test_une_facture_dans_la_tolerance_passe_d_elle_meme(self):
        facture = self.facture_du_garage(151000)
        self.assertEqual(facture.statut, 'VALIDEE')
        self.assertEqual({l: n for l, n, _ in ind.taches(self.achats)}, {'Factures de prestations du parc bloquées par un écart': 0})


class Tournees(Prestations):
    """RG-11.4 — une tournée confiée à un transporteur suit le circuit des achats ; sa clôture vaut réception."""

    def test_une_tournee_confiee_suit_la_demande_approuvee_l_appel_d_offres_et_la_commande(self):
        aff = self.tournee()
        self.assertEqual(aff.beneficiaire, self.col_aboisso)
        with self.assertRaisesMessage(ErreurMetier, 'Commandez d\'abord la tournée'):
            pa.demarrer(aff, self.parc)
        message = pp.commander(aff, self.parc)
        da = DemandeAchat.objects.get(affectation=aff)
        self.assertEqual(message, f'Tournée {aff.numero} : demande d\'achat {da.numero} approuvée d\'office (RG-11.2), avec la cotation '
                                  'initiale de Transports Konan (250\u202f000 FCFA) que les achats mettent en concurrence.')
        self.assertEqual((da.statut, [(l.article, l.centre_cout) for l in da.lignes.all()], da.offres.get().fournisseur),
                         ('APPROUVEE', [(self.transport, self.col_aboisso)], self.konan))
        with self.assertRaisesMessage(ErreurMetier, 'déjà commandée'):
            pp.commander(aff, self.parc)
        self.assertIn('en cours', pa.demarrer(aff, self.parc))           # l'exécution n'attend pas la commande
        with self.assertRaisesMessage(ErreurMetier, 'commande approuvée'):
            pa.terminer(aff, self.parc)                                   # l'ordre de voyage attend la commande approuvée
        acs.retenir_offre(da.offres.get(), self.achats)
        aff.refresh_from_db()
        self.assertEqual((aff.commande.fournisseur, aff.prestataire), (self.konan, self.konan))
        acs.soumettre_commande(aff.commande)
        acs.valider_commande(aff.commande, self.dg)
        self.a(2026, 3, 2, 19, 30)
        self.assertIn('réceptionnée', pa.terminer(aff, self.parc))
        self.assertEqual(aff.commande.receptions.get().statut, 'VALIDEE')
        with self.assertRaisesMessage(ErreurMetier, 'transporteur'):
            pa.generer_mission(Affectation.objects.get(pk=aff.pk), self.parc)
        self.assertEqual(ind.suivi_missions(date(2026, 3, 1), date(2026, 3, 31)), [])          # pas d'ordre de mission à suivre
        self.assertEqual({l: n for l, n, _ in ind.taches(self.parc)}['Ordres de mission à générer'], 0)

    def test_la_cloture_ne_receptionne_que_la_prestation(self):
        from achats.models import LigneCommande
        aff = self.tournee(prestataire=None, cotation=None)
        self.assertIn('les achats consultent les transporteurs', pp.commander(aff, self.parc))
        offre = Offre.objects.create(demande=aff.demande_achat(), fournisseur=self.konan, date=date(2026, 3, 2))
        acs.preparer_offre(offre)
        offre.lignes.update(prix_unitaire=240000)
        acs.retenir_offre(offre, self.achats)
        aff.refresh_from_db()
        LigneCommande.objects.create(commande=aff.commande, article=self.gasoil, quantite=200, prix_unitaire=650,
                                     centre_cout=self.col_aboisso)                 # du gasoil livré avec la tournée
        acs.soumettre_commande(aff.commande)
        acs.valider_commande(aff.commande, self.dg)
        pa.demarrer(aff, self.parc)
        pa.terminer(aff, self.parc)
        self.assertEqual(sorted((r.type, r.statut) for r in aff.commande.receptions.all()),
                         [('ENTREPOT', 'A_RECEVOIR'), ('TRAVAUX', 'VALIDEE')])   # le gasoil se reçoit au magasin

    def test_une_reception_deja_validee_n_est_pas_refaite_a_la_cloture(self):
        aff = self.tournee()
        pp.commander(aff, self.parc)
        acs.retenir_offre(aff.demande_achat().offres.get(), self.achats)
        aff.refresh_from_db()
        acs.soumettre_commande(aff.commande)
        acs.valider_commande(aff.commande, self.dg)
        acs.valider_reception(aff.commande.receptions.get(), self.achats)  # le service fait, constaté à la main
        pa.demarrer(aff, self.parc)
        self.assertIn('réceptionnée', pa.terminer(aff, self.parc))

    def test_l_annulation_apres_une_commande_refusee_garde_la_demande_commandee(self):
        aff = self.tournee()
        pp.commander(aff, self.parc)
        acs.retenir_offre(aff.demande_achat().offres.get(), self.achats)
        aff.refresh_from_db()
        acs.soumettre_commande(aff.commande)
        acs.refuser_commande(aff.commande, self.dg, {'motif': 'Trop cher'})
        pa.annuler(Affectation.objects.get(pk=aff.pk), self.parc, {'motif': 'Tournée reportée'})
        self.assertEqual(aff.demande_achat().statut, 'COMMANDEE')

    def test_sous_contrat_cadre_la_tournee_appelle_directement_la_commande(self):
        contrat = self.cadre(prestataire=self.konan, objet='Tournées de collecte', article=self.transport, prix_intervention=230000)
        aff = self.tournee(contrat=contrat, article=None, cotation=None)
        message = pp.commander(aff, self.parc)
        aff.refresh_from_db()
        self.assertIn(contrat.numero, message)
        self.assertEqual((aff.commande.statut, aff.commande.contrat_maintenance, [(l.prix_unitaire, l.centre_cout) for l in aff.commande.lignes.all()]),
                         ('VALIDEE', contrat, [(230000, self.col_aboisso)]))
        pa.demarrer(aff, self.parc)
        pa.terminer(aff, self.parc)
        self.assertEqual(aff.commande.receptions.get().statut, 'VALIDEE')

    def test_une_tournee_confiee_n_engage_pas_la_flotte_et_porte_son_centre(self):
        with self.assertRaises(ValidationError) as erreur:
            Affectation(mode='EXTERNE', destination='Aboisso', vehicule=self.camion, conducteur=self.ibrahim, article=self.transport,
                        depart_prevu=heure(2026, 3, 2, 6, 0), retour_prevu=heure(2026, 3, 2, 19, 0)).full_clean()
        self.assertIn('vehicule', erreur.exception.message_dict)
        with self.assertRaises(ValidationError) as erreur:
            Affectation(mode='EXTERNE', destination='Aboisso', conducteur=self.ibrahim, article=self.transport,
                        depart_prevu=heure(2026, 3, 2, 6, 0), retour_prevu=heure(2026, 3, 2, 19, 0)).full_clean()
        self.assertIn('vehicule', erreur.exception.message_dict)         # pas même un conducteur de la flotte
        with self.assertRaises(ValidationError) as erreur:
            Affectation(mode='EXTERNE', destination='Aboisso', article=self.transport, prestataire=self.konan, cotation=0,
                        depart_prevu=heure(2026, 3, 2, 6, 0), retour_prevu=heure(2026, 3, 2, 19, 0)).full_clean()
        self.assertIn('cotation', erreur.exception.message_dict)
        en_propre = Affectation.objects.create(type_mission='COLLECTE', vehicule=self.camion, conducteur=self.ibrahim, destination='Aboisso',
                                               zone=self.aboisso, depart_prevu=heure(2026, 3, 2, 6, 0), retour_prevu=heure(2026, 3, 2, 19, 0))
        with self.assertRaisesMessage(ErreurMetier, 'Seule une tournée confiée à un transporteur se commande.'):
            pp.commander(en_propre, self.parc)
        confiee = dict(mode='EXTERNE', destination='Bonoua', depart_prevu=heure(2026, 3, 2, 6, 0), retour_prevu=heure(2026, 3, 2, 19, 0))
        with self.assertRaises(ValidationError) as erreur:
            Affectation(**confiee).full_clean()                           # ni prestation ni contrat-cadre
        self.assertIn('article', erreur.exception.message_dict)
        for champs in (dict(article=self.transport), dict(contrat=self.cadre(prestataire=self.konan, article=self.transport))):
            Affectation(**confiee, **champs).full_clean()
        sans_centre = self.tournee(zone=None)
        with self.assertRaisesMessage(ErreurMetier, 'centre bénéficiaire'):
            pp.commander(sans_centre, self.parc)
        sans_cotation = self.tournee(cotation=None)
        self.assertIn('les achats consultent les transporteurs', pp.commander(sans_cotation, self.parc))
        self.assertEqual(sans_cotation.demande_achat().offres.count(), 0)
        annulee = self.tournee()
        pa.annuler(annulee, self.parc, {'motif': 'Le second camion est réparé'})
        with self.assertRaisesMessage(ErreurMetier, 'ne se commande plus'):
            pp.commander(annulee, self.parc)
        du_camion = self.cadre(flotte=False, equipement=self.camion.equipement, prestataire=self.konan, article=self.transport)
        with self.assertRaisesMessage(ErreurMetier, 'ne couvre pas les tournées'):
            pp.commander(self.tournee(contrat=du_camion), self.parc)

    def test_les_tournees_confiees_a_commander(self):
        a_commander = lambda: {l: n for l, n, _ in ind.taches(self.parc)}['Tournées confiées à commander']   # noqa: E731
        tournee, renoncee = self.tournee(), self.tournee()
        pa.annuler(renoncee, self.parc, {'motif': 'Le second camion est réparé'})
        self.assertEqual(a_commander(), 1)
        pp.commander(tournee, self.parc)
        self.assertEqual(a_commander(), 0)

    def test_l_annulation_d_une_tournee_retire_sa_demande_mais_pas_une_commande(self):
        aff = self.tournee()
        pp.commander(aff, self.parc)
        pa.annuler(aff, self.parc, {'motif': 'Le camion de la flotte est disponible'})
        self.assertEqual(DemandeAchat.objects.get(affectation=aff).statut, 'REFUSEE')
        contrat = self.cadre(prestataire=self.konan, objet='Tournées', article=self.transport, prix_intervention=230000)
        commandee = self.tournee(contrat=contrat)
        pp.commander(commandee, self.parc)
        with self.assertRaisesMessage(ErreurMetier, 'commandée'):
            pa.annuler(commandee, self.parc, {'motif': 'Trop tard'})


class ContratsDeLaFlotte(Prestations):

    def test_les_contrats_et_prestataires_proposes(self):
        from maintenance.ecrans import _contrats_en_vigueur, _contrats_flotte, _prestataires, _prestations
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        flotte, du_camion, industriel = self.cadre(), self.cadre(flotte=False, equipement=self.camion.equipement), self.cadre(flotte=False, equipement=sechoir)
        self.cadre(signer=False)                                           # pas encore signé
        self.cadre(date_debut=date(2025, 1, 1), date_fin=date(2025, 12, 31))       # échu
        self.cadre(date_debut=date(2026, 4, 1))                            # pas encore commencé
        self.cadre(flotte=False, equipement=sechoir, signer=False)
        self.cadre(flotte=False, equipement=sechoir, date_debut=date(2026, 4, 1))
        self.cadre(flotte=False, equipement=sechoir, date_debut=date(2025, 1, 1), date_fin=date(2025, 12, 31))
        self.assertEqual(({pk for pk, _ in _contrats_flotte()}, {pk for pk, _ in _contrats_en_vigueur()}),
                         ({flotte.pk, du_camion.pk}, {industriel.pk}))       # le garage pour les véhicules, le reste pour l'usine
        Tiers.objects.filter(pk=self.ipl.pk).update(actif=False)
        self.assertEqual({nom for _, nom in _prestataires()} & {'Ivoire Poids Lourds', 'Ibrahim Sanogo'}, set())
        self.assertIn('Garage Moderne de Treichville', {nom for _, nom in _prestataires()})
        self.assertEqual({pk for pk, _ in _prestations()} & {self.reparation.pk, self.gasoil.pk}, {self.reparation.pk})   # des services

    def test_un_contrat_du_vehicule_avec_visites_ne_cree_pas_de_visite_a_l_appel(self):
        contrat = self.cadre(flotte=False, equipement=self.camion.equipement, periodicite_visites=3, unite_visites='MOIS',
                             prochaine_visite=date(2026, 4, 1))
        ot = self.ot()
        ordres = OrdreTravail.objects.count()
        pp.confier(ot, self.parc, {'contrat': contrat.pk})
        contrat.refresh_from_db()
        self.assertEqual((OrdreTravail.objects.count(), contrat.prochaine_visite), (ordres, date(2026, 4, 1)))   # la visite reste à commander

    def test_un_contrat_peut_couvrir_toute_la_flotte_a_l_intervention(self):
        contrat = self.cadre(signer=False)
        self.assertFalse(contrat.couvre(self.camion.equipement))           # pas encore signé
        ct.signer(contrat, self.dg)
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        self.assertEqual([contrat.couvre(e) for e in (self.camion.equipement, self.chariot.equipement, sechoir)], [True, True, False])
        self.assertEqual((contrat.perimetre(), self.cadre(flotte=False, equipement=sechoir).perimetre()), ('Toute la flotte', 'SECH-01 — Séchoir'))
        for champs, cle in ((dict(flotte=False), 'equipement'),
                            (dict(type='FORFAIT', prix_intervention=None, montant_forfait=90000, facturation='MENSUELLE'), 'type'),
                            (dict(periodicite_visites=3, unite_visites='MOIS', prochaine_visite=date(2026, 4, 1)), 'periodicite_visites'),
                            (dict(periodicite_visites=3, unite_visites='MOIS'), 'periodicite_visites')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                ContratMaintenance(**{'prestataire': self.garage, 'objet': 'Flotte', 'flotte': True, 'type': 'INTERVENTION',
                                      'date_debut': date(2026, 1, 1), 'date_fin': date(2026, 12, 31), 'article': self.reparation,
                                      'prix_intervention': 150000, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)


class Ecrans(Prestations):
    """Les écrans : l'OT du véhicule confié depuis sa fiche, la tournée commandée, le suivi des prestations et l'écart."""

    def poster(self, adresse, donnees=None):
        reponse = self.client.post(adresse, donnees or {}, follow=True)
        return ' '.join(str(m) for m in reponse.context['messages'])

    def actions(self, adresse):
        return [a.code for a in self.client.get(adresse).context['actions']]

    def test_le_gestionnaire_confie_l_ot_de_son_vehicule_et_ne_voit_pas_l_usine(self):
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        industriel, ot = self.ot(equipement=sechoir), self.ot()
        self.client.force_login(self.parc)
        self.assertEqual([o.pk for o in self.client.get('/e/ordres-travail/').context['page_obj']], [ot.pk])
        self.assertEqual(self.client.get(f'/e/ordres-travail/{industriel.pk}/').status_code, 404)
        self.assertEqual(self.actions(f'/e/ordres-travail/{ot.pk}/'), ['confier'])          # ni planifier ni annuler avant d'être confié
        message = self.poster(f'/e/ordres-travail/{ot.pk}/action/confier/', {'article': self.reparation.pk, 'prestataire': self.garage.pk,
                                                                             'cotation': '450000'})
        self.assertIn('approuvée d\'office', message)
        self.assertEqual(self.actions(f'/e/ordres-travail/{ot.pk}/'), ['planifier', 'annuler'])
        self.client.force_login(self.resp)
        self.assertNotIn('externaliser', self.actions(f'/e/ordres-travail/{self.ot().pk}/'))    # le module 10 renvoie au parc
        self.assertIn('externaliser', self.actions(f'/e/ordres-travail/{industriel.pk}/'))

    def test_la_tournee_se_commande_depuis_l_affectation(self):
        aff = self.tournee()
        self.client.force_login(self.parc)
        self.assertIn('commander', self.actions(f'/e/affectations/{aff.pk}/'))
        self.assertIn('approuvée d\'office', self.poster(f'/e/affectations/{aff.pk}/action/commander/'))
        page = self.client.get(f'/e/affectations/{aff.pk}/')
        self.assertNotIn('commander', [a.code for a in page.context['actions']])
        self.assertEqual([t for t, _ in page.context['sections']], ['Mission', 'Période', 'Transporteur'])   # ni véhicule ni kilomètres
        self.assertContains(page, DemandeAchat.objects.get(affectation=aff).numero)

    def test_le_suivi_des_prestations_et_l_ecart_valide_par_l_acheteur(self):
        contrat = self.cadre()
        ot = self.ot()
        pp.confier(ot, self.parc, {'contrat': contrat.pk})
        self.executer(ot)
        ms.cloturer(ot, self.parc)
        ot.refresh_from_db()
        facture = cs.creer_facture(self.garage, 'GM-2026-031', date(2026, 3, 2), [ot.commande.receptions.get().lignes.get().pk])
        facture.lignes.update(prix_unitaire=180000)
        cs.valider_facture(facture, self.compta)
        tournee = self.tournee()
        pp.commander(tournee, self.parc)
        self.client.force_login(self.parc)
        page = self.client.get('/parc/prestations/')
        self.assertEqual([(l['objet'], l['etape']) for l in page.context['s']['lignes']],
                         [(ot, 'Facture bloquée : écart signalé à l\'acheteur'), (tournee, 'Appel d\'offres en cours (1 offre(s))')])
        self.assertEqual(self.client.post('/parc/prestations/', {'facture': facture.pk, 'motif': 'Accord'}).status_code, 403)
        self.client.force_login(self.dg)                                  # la direction n'accepte plus l'écart depuis la comptabilité
        self.assertNotIn('accepter', self.actions(f'/e/factures-fournisseurs/{facture.pk}/'))
        self.client.force_login(self.achats)
        self.assertIn('comptabilisée', self.poster('/parc/prestations/', {'facture': facture.pk, 'motif': 'Disques en plus, accord du garage'}))
        lignes = self.client.get('/parc/prestations/').context['s']['lignes']
        self.assertEqual((lignes[0]['etape'], lignes[0]['engage'], lignes[0]['facture_ht'], lignes[0]['ecart']), ('Facturé', 150000, 180000, 30000))
        self.a(2026, 3, 25, 8, 0)                                         # trois semaines plus tard : les trente derniers jours
        self.assertIn(ot, [l['objet'] for l in self.client.get('/parc/prestations/').context['s']['lignes']])

    def test_le_parc_gere_les_contrats_cadres_de_sa_flotte(self):
        sechoir = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', usine=self.u1, centre_cout=self.centre_chariot)
        self.cadre(flotte=False, equipement=sechoir)
        flotte = self.cadre()
        self.client.force_login(self.parc)
        self.assertEqual([c.pk for c in self.client.get('/e/contrats-maintenance/').context['page_obj']], [flotte.pk])
        formulaire = self.client.get('/e/contrats-maintenance/nouveau/').context['form']
        self.assertEqual({e.niveau for e in formulaire.fields['equipement'].queryset}, {'VEHICULE'})
        self.poster('/e/contrats-maintenance/nouveau/', {
            'prestataire': self.konan.pk, 'objet': 'Tournées de collecte', 'flotte': 'on', 'date_debut': '2026-03-01',
            'date_fin': '2026-12-31', 'type': 'INTERVENTION', 'article': self.transport.pk, 'prix_intervention': '230000'})
        self.assertEqual(ContratMaintenance.objects.filter(prestataire=self.konan, flotte=True).count(), 1)
