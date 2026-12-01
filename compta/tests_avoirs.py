"""Factures d'avoir sur les ventes locales et export.

Corrige la limite « aucun avoir n'est géré, ni pour les factures locales ni pour les factures export ». Un avoir se fait
sur une facture validée, par quantité reprise sur ses lignes — c'est ainsi que la plateforme FNE de la DGI les certifie :
- retour de marchandise : le colis revient en stock, entier, et le coût des ventes est annulé ;
- réclamation sur le poids ou la qualité : quantité reprise sans mouvement de stock ;
- annulation de la facture : tout est repris ; une nouvelle facture se prépare d'un clic (erreur de prix…).
L'avoir crédite le client, annule le produit et la TVA collectée (et leur analytique), s'impute sur la facture d'origine ;
ce qui dépasse son reste à encaisser est remboursé (règlement) ou imputé sur une autre facture du client.
"""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase, override_settings

from compta import services as s
from compta.models import Avoir, FactureClient, LigneFactureClient, Reglement
from core.ecrans import COMPTA, LOG
from core.fabrique import colis_en_stock
from core.fne_simulateur import SimulateurFNE
from core.models import (Compte, CompteTresorerie, ConfigurationFNE, EcritureAnalytique, ErreurMetier, LigneEcriture, Societe,
                         Tiers, compte_regle, stock)

J = date(2026, 3, 2)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def solde(compte, tiers=None):
    lignes = LigneEcriture.objects.filter(compte=compte)
    if tiers is not None:
        lignes = lignes.filter(tiers=tiers)
    t = lignes.aggregate(d=Sum('debit'), c=Sum('credit'))
    return (t['d'] or 0) - (t['c'] or 0)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        c = ConfigurationFNE.courante()
        c.mode = 'DESACTIVEE'
        c.save()
        cls.client_sip = Tiers.objects.create(type='CLIENT', nom='Société Ivoirienne de Pneumatiques', ncc='0123456B',
                                              courriel='achats@sip.ci', telephone='0708091011')
        cls.produit = Compte.objects.filter(numero__startswith='70').first()
        cls.banque = CompteTresorerie.objects.get(code='BQ-XOF')

    def facture(self, quantite=1000, prix=1200, client=None, d=J):
        """Facture validée : 1 000 kg × 1 200 = 1 200 000 HT ; TVA 18 % = 216 000 ; TTC 1 416 000."""
        f = FactureClient.objects.create(client=client or self.client_sip, date=d, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='Caoutchouc TSR20 — balles de 35 kg', quantite=quantite,
                                          prix_unitaire=prix, compte=self.produit)
        s.valider_facture_client(f)
        return f

    def encaisser(self, f, montant):
        r = Reglement.objects.create(facture_client=f, date=J, compte_tresorerie=self.banque, montant=montant)
        s.valider_reglement(r)
        f.refresh_from_db()
        return r

    def avoir(self, f, nature='REFACTION', quantites=None, d=J, motif='Réclamation du client'):
        a = s.nouvel_avoir(f, nature, motif, d)
        if quantites is not None:
            for ligne, q in zip(a.lignes.order_by('id'), quantites):
                ligne.quantite = q
                ligne.save()
        return a


class AvoirLocal(Base):
    def test_l_avoir_reprend_les_lignes_de_la_facture(self):
        f = self.facture()
        a = self.avoir(f)
        self.assertEqual(a.statut, 'BROUILLON')
        self.assertEqual((a.client, a.facture_client, a.devise, a.taux_tva), (f.client, f, 'XOF', D('18')))
        ligne = a.lignes.get()
        self.assertEqual((ligne.libelle, ligne.quantite, ligne.prix_unitaire), ('Caoutchouc TSR20 — balles de 35 kg', 1000, 1200))

    def test_reclamation_partielle_credite_le_client_et_annule_produit_et_tva(self):
        f = self.facture()
        client_avant, produit_avant = solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client), solde(self.produit)
        tva = f.client.position().compte_tva_collectee
        tva_avant = solde(tva)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        a.refresh_from_db()
        # 200 kg × 1 200 = 240 000 HT ; TVA 43 200 ; TTC 283 200.
        self.assertEqual((a.total_ht(), a.tva(), a.total_ttc()), (240000, 43200, 283200))
        self.assertEqual(solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client) - client_avant, -283200)
        self.assertEqual(solde(self.produit) - produit_avant, 240000)
        self.assertEqual(solde(tva) - tva_avant, 43200)
        f.refresh_from_db()
        self.assertEqual((f.reste(), a.montant_impute, a.disponible(), a.statut), (1132800, 283200, 0, 'SOLDE'))
        self.assertTrue(a.numero.startswith('AV'))

    def test_l_analytique_des_ventes_est_diminuee(self):
        f = self.facture()
        ventes = lambda: EcritureAnalytique.objects.filter(compte=self.produit).aggregate(m=Sum('montant'), q=Sum('quantite'))
        avant = ventes()
        s.valider_avoir(self.avoir(f, quantites=[200]))
        apres = ventes()
        self.assertEqual(apres['m'] - avant['m'], 240000)        # un produit est négatif au journal analytique
        self.assertEqual(apres['q'] - avant['q'], -200)

    def test_un_avoir_ne_se_valide_qu_une_fois_meme_depuis_un_ecran_reste_ouvert(self):
        a = self.avoir(self.facture(), quantites=[200])
        reste_ouvert = Avoir.objects.get(pk=a.pk)               # une seconde fenêtre, restée sur le brouillon
        s.valider_avoir(a)
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(reste_ouvert)

    def test_les_quantites_reprises_sont_plafonnees(self):
        f = self.facture()
        self.avoir(f)                                            # un brouillon ne retient aucune quantité
        s.valider_avoir(self.avoir(f, quantites=[700]))
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(self.avoir(f, quantites=[400]))
        a = self.avoir(f)                                        # ne propose plus que le reste
        self.assertEqual(a.lignes.get().quantite, 300)

    def test_une_quantite_reprise_n_est_jamais_negative(self):
        from compta.models import LigneAvoir
        LigneAvoir(quantite=0).clean()                               # une ligne à zéro est simplement ignorée
        with self.assertRaises(ValidationError):
            LigneAvoir(quantite=-1).clean()

    def test_chaque_ligne_de_la_facture_a_son_propre_plafond(self):
        f = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='TSR20', quantite=1000, prix_unitaire=1200, compte=self.produit)
        LigneFactureClient.objects.create(facture=f, libelle='TSR10', quantite=500, prix_unitaire=1300, compte=self.produit)
        s.valider_facture_client(f)
        s.valider_avoir(self.avoir(f, quantites=[1000, 0]))
        self.assertEqual([l.quantite for l in self.avoir(f).lignes.order_by('id')], [500])     # seule la seconde ligne reste

    def test_un_avoir_sans_quantite_ou_sur_facture_brouillon_est_refuse(self):
        f = self.facture()
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(self.avoir(f, quantites=[0]))
        brouillon = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        with self.assertRaises(ErreurMetier):
            s.nouvel_avoir(brouillon, 'ANNULATION', 'Erreur')
        with self.assertRaises(ErreurMetier):
            self.avoir(f, d=date(2026, 3, 1))                    # antérieur à la facture

    def test_annulation_puis_nouvelle_facture(self):
        f = self.facture()
        a = self.avoir(f, 'ANNULATION', motif='Erreur de prix')
        self.client.force_login(utilisateur('ama', COMPTA))
        self.assertNotContains(self.client.get(f'/e/avoirs/{a.pk}/'), '/action/refacturer/')    # brouillon
        s.valider_avoir(a)
        self.assertContains(self.client.get(f'/e/avoirs/{a.pk}/'), '/action/refacturer/')
        f.refresh_from_db()
        self.assertEqual((f.reste(), f.statut), (0, 'SOLDEE'))
        lignes = LigneEcriture.objects.filter(compte=compte_regle('FACTURE_CLIENT', 'debit'), tiers=f.client)
        self.assertEqual((lignes.count(), lignes.filter(lettrage='').count()), (2, 0))      # facture et avoir lettrés
        with self.assertRaises(ErreurMetier):
            s.nouvel_avoir(f, 'REFACTION', 'Encore', J)                 # tout est déjà repris
        message = s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk=f.pk).get(client=f.client)
        self.assertIn(nouvelle.numero or 'nouvelle', message)
        self.assertEqual(nouvelle.statut, 'BROUILLON')
        self.assertEqual([(l.libelle, l.quantite, l.prix_unitaire) for l in nouvelle.lignes.all()],
                         [('Caoutchouc TSR20 — balles de 35 kg', 1000, 1200)])
        a.refresh_from_db()
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)                                     # une seule fois

    def test_la_refacturation_est_reservee_aux_annulations(self):
        a = self.avoir(self.facture(), quantites=[100])
        s.valider_avoir(a)
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)
        brouillon = self.avoir(self.facture(), 'ANNULATION')
        with self.assertRaises(ErreurMetier):
            s.refacturer(brouillon)                                     # pas avant la validation de l'avoir

    def test_une_annulation_reprend_toute_la_facture(self):
        f = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='TSR20', quantite=1000, prix_unitaire=1200, compte=self.produit)
        LigneFactureClient.objects.create(facture=f, libelle='TSR10', quantite=500, prix_unitaire=1300, compte=self.produit)
        s.valider_facture_client(f)
        s.valider_avoir(self.avoir(f, quantites=[200, 0]))           # une réclamation partielle d'abord
        a = self.avoir(f, 'ANNULATION', [800, 300], motif='Erreur de client')
        with self.assertRaisesMessage(ErreurMetier, 'Une annulation reprend toute la facture : reprenez 500.00 sur « TSR10 »'):
            s.valider_avoir(a)
        a.lignes.filter(ligne_facture__libelle='TSR10').update(quantite=500)
        s.valider_avoir(a)                                           # le reste de chaque ligne, en entier
        f.refresh_from_db()
        self.assertEqual((f.reste(), f.statut), (0, 'SOLDEE'))

    def test_la_nouvelle_facture_ne_reprend_que_ce_que_l_annulation_a_repris(self):
        f = self.facture()
        s.valider_avoir(self.avoir(f, quantites=[25]))               # réclamation de 25 kg acceptée
        a = self.avoir(f, 'ANNULATION', motif='Mauvais client')
        s.valider_avoir(a)
        s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk=f.pk).get(client=f.client)
        self.assertEqual([(l.libelle, l.quantite, l.prix_unitaire, l.compte) for l in nouvelle.lignes.all()],
                         [('Caoutchouc TSR20 — balles de 35 kg', 975, 1200, self.produit)])

    def test_une_ligne_reprise_entre_temps_n_est_ni_annulee_ni_refacturee(self):
        f = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='TSR20', quantite=1000, prix_unitaire=1200, compte=self.produit)
        LigneFactureClient.objects.create(facture=f, libelle='TSR10', quantite=500, prix_unitaire=1300, compte=self.produit)
        s.valider_facture_client(f)
        a = self.avoir(f, 'ANNULATION', motif='Erreur de client')    # brouillon : TSR20 1 000 et TSR10 500
        s.valider_avoir(self.avoir(f, quantites=[0, 500]))           # entre-temps, TSR10 est entièrement repris
        with self.assertRaisesMessage(ErreurMetier, '« TSR10 » : 0.00 au plus'):
            s.valider_avoir(a)
        a.lignes.filter(ligne_facture__libelle='TSR10').update(quantite=0)
        s.valider_avoir(a)
        s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk=f.pk).get(client=f.client)
        self.assertEqual([(l.libelle, l.quantite) for l in nouvelle.lignes.all()], [('TSR20', 1000)])

    def test_la_date_modifiee_au_brouillon_est_controlee_a_la_validation(self):
        a = self.avoir(self.facture(), quantites=[100])
        a.date = date(2026, 3, 1)                                    # corrigée sur la fiche : avant la facture
        a.save()
        with self.assertRaisesMessage(ErreurMetier, 'L\'avoir ne peut pas précéder la facture qu\'il corrige.'):
            s.valider_avoir(a)


class ApresEncaissement(Base):
    def test_avoir_sur_facture_encaissee_puis_remboursement(self):
        f = self.facture()
        self.encaisser(f, 1416000)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        a.refresh_from_db()
        self.assertEqual((a.montant_impute, a.disponible(), a.statut), (0, 283200, 'VALIDE'))
        banque_avant = self.banque.solde()
        r = Reglement.objects.create(avoir=a, date=J, compte_tresorerie=self.banque, montant=283200)
        s.valider_reglement(r)
        a.refresh_from_db()
        self.assertEqual((a.disponible(), a.statut, r.sens()), (0, 'SOLDE', 'Décaissement'))
        self.assertEqual(self.banque.solde() - banque_avant, -283200)
        self.assertEqual(solde(compte_regle('FACTURE_CLIENT', 'debit'), f.client), 0)
        # Facture, encaissement, avoir et remboursement se lettrent ensemble.
        lignes = LigneEcriture.objects.filter(compte=compte_regle('FACTURE_CLIENT', 'debit'), tiers=f.client)
        self.assertEqual((lignes.count(), lignes.filter(lettrage='').count()), (4, 0))
        with self.assertRaises(ErreurMetier):
            s.valider_reglement(Reglement.objects.create(avoir=a, date=J, compte_tresorerie=self.banque, montant=1))

    def test_le_credit_a_rembourser_figure_au_planning_de_tresorerie(self):
        f = self.facture()
        self.encaisser(f, 1416000)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        flux = [x for x in s.flux_prevus(J) if x[2] == 'Remboursements d\'avoirs aux clients']
        self.assertEqual([(x[1], x[3]) for x in flux], [('CHARGES', 283200)])

    def test_avoir_impute_sur_une_autre_facture(self):
        f = self.facture()
        self.encaisser(f, 1416000)
        a = self.avoir(f, quantites=[200])
        s.valider_avoir(a)
        autre = self.facture(quantite=100)                      # 141 600 TTC
        self.facture(quantite=10, client=Tiers.objects.create(type='CLIENT', nom='Autre client'))    # pas le même client
        brouillon = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=brouillon, libelle='En préparation', quantite=1, prix_unitaire=1000,
                                          compte=self.produit)
        self.assertEqual(s.factures_imputables(a), [(autre.pk, f'{autre.numero} — reste {autre.reste():.0f} XOF')])
        self.client.force_login(utilisateur('ama', COMPTA))
        fiche = self.client.get(f'/e/avoirs/{a.pk}/')
        self.assertContains(fiche, f'{autre.numero} — reste')                      # choix de la fiche
        self.assertContains(fiche, f'/compta/avoir/{a.pk}/imprimer/')
        self.assertContains(fiche, f'/e/reglements/nouveau/?avoir={a.pk}')
        self.assertNotContains(fiche, '/action/refacturer/')                       # pas une annulation
        s.imputer_avoir(a, data={'facture': str(autre.pk)})
        self.assertContains(self.client.get(f'/e/avoirs/{a.pk}/'), autre.numero)    # le tableau des imputations
        self.assertEqual(a.imputations.get().facture(), autre)
        a.refresh_from_db(), autre.refresh_from_db()
        self.assertEqual((autre.reste(), autre.statut), (0, 'SOLDEE'))
        self.assertEqual((a.disponible(), a.statut), (283200 - 141600, 'VALIDE'))
        with self.assertRaises(ErreurMetier):
            s.imputer_avoir(a, data={'facture': str(f.pk)})     # facture déjà soldée


class RetourDeColis(Base):
    def setUp(self):
        self.colis = colis_en_stock({})[0]
        self.f = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 20), taux_tva=D('18'))
        s.ajouter_colis(self.f, [self.colis.pk], 900)
        self.cout = stock(colis=self.colis)[1]
        s.valider_facture_client(self.f)
        self.colis.refresh_from_db()

    def test_le_colis_retourne_revient_en_stock_et_redevient_vendable(self):
        self.assertTrue(self.colis.expedie)
        a = s.nouvel_avoir(self.f, 'RETOUR', 'Colis refusé à la livraison', date(2026, 3, 21))
        s.valider_avoir(a)
        self.colis.refresh_from_db()
        self.assertFalse(self.colis.expedie)
        self.assertEqual(stock(colis=self.colis), (self.colis.poids, self.cout))
        self.assertTrue(self.f.lignes.get().retourne)
        self.assertEqual(solde(compte_regle('SORTIE_PF', 'debit')), 0)          # coût des ventes annulé
        nouvelle = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 22), taux_tva=D('18'))
        self.assertIn(self.colis, s.colis_vendables(nouvelle))
        s.ajouter_colis(nouvelle, [self.colis.pk], 950)
        s.valider_facture_client(nouvelle)
        self.colis.refresh_from_db()
        self.assertTrue(self.colis.expedie)

    def test_chaque_colis_retourne_reprend_son_propre_cout(self):
        a_garder, a_rendre = colis_en_stock({}, {'p0': D('36')})
        couts = {c.pk: stock(colis=c)[1] for c in (a_garder, a_rendre)}
        f = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 20), taux_tva=D('18'))
        s.ajouter_colis(f, [a_garder.pk, a_rendre.pk], 900)
        s.valider_facture_client(f)
        a = s.nouvel_avoir(f, 'RETOUR', 'Un colis refusé', date(2026, 3, 21))
        a.lignes.filter(ligne_facture__colis=a_garder).update(quantite=0)
        s.valider_avoir(a)
        self.assertEqual(stock(colis=a_rendre), (a_rendre.poids, couts[a_rendre.pk]))
        self.assertEqual(stock(colis=a_garder)[0], 0)

    def test_la_nouvelle_facture_reprend_le_colis_annule(self):
        a = s.nouvel_avoir(self.f, 'ANNULATION', 'Erreur de prix', date(2026, 3, 21))
        s.valider_avoir(a)
        s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk=self.f.pk).get(client=self.client_sip)
        self.assertEqual([(l.colis, l.quantite, l.prix_unitaire) for l in nouvelle.lignes.all()], [(self.colis, self.colis.poids, 900)])
        s.valider_facture_client(nouvelle)
        self.colis.refresh_from_db()
        self.assertTrue(self.colis.expedie)

    def test_un_colis_deja_retourne_n_est_pas_refacture(self):
        x, y = colis_en_stock({}, {'p0': D('36')})
        f = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 20), taux_tva=D('18'))
        s.ajouter_colis(f, [x.pk, y.pk], 900)
        s.valider_facture_client(f)
        retour = s.nouvel_avoir(f, 'RETOUR', 'Un colis refusé', date(2026, 3, 21))
        retour.lignes.filter(ligne_facture__colis=y).update(quantite=0)
        s.valider_avoir(retour)
        autre = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 22), taux_tva=D('18'))
        s.ajouter_colis(autre, [x.pk], 950)                          # le colis retourné est revendu
        a = s.nouvel_avoir(f, 'ANNULATION', 'Erreur de prix', date(2026, 3, 23))
        s.valider_avoir(a)
        s.refacturer(a)
        nouvelle = FactureClient.objects.exclude(pk__in=[self.f.pk, f.pk, autre.pk]).get()
        y.refresh_from_db()
        self.assertEqual([(l.colis, l.quantite, l.prix_unitaire) for l in nouvelle.lignes.all()], [(y, y.poids, 900)])

    def test_un_colis_revendu_depuis_l_annulation_bloque_la_nouvelle_facture(self):
        from production.models import Colis
        a = s.nouvel_avoir(self.f, 'ANNULATION', 'Erreur de prix', date(2026, 3, 21))
        s.valider_avoir(a)
        autre = FactureClient.objects.create(client=self.client_sip, date=date(2026, 3, 22), taux_tva=D('18'))
        s.ajouter_colis(autre, [self.colis.pk], 950)
        avant = FactureClient.objects.count()
        with self.assertRaisesMessage(ErreurMetier, f'Le colis {self.colis.numero_serie} n\'est plus vendable à ce client'):
            s.refacturer(a)
        self.assertEqual(FactureClient.objects.count(), avant)
        a.refresh_from_db()
        self.assertFalse(a.refacture)
        autre.lignes.all().delete()
        Colis.objects.filter(pk=self.colis.pk).update(expedie=True)    # parti à l'export entre-temps
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)

    def test_un_colis_revient_entier(self):
        a = s.nouvel_avoir(self.f, 'RETOUR', 'Retour', date(2026, 3, 21))
        ligne = a.lignes.get()
        ligne.quantite = ligne.quantite - 100
        ligne.save()
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(a)

    def test_l_analytique_du_colis_repris_garde_son_grade_et_son_site(self):
        a = s.nouvel_avoir(self.f, 'REFACTION', 'Écart de poids constaté', date(2026, 3, 21))
        ligne = a.lignes.get()
        ligne.quantite = 30
        ligne.save()
        s.valider_avoir(a)
        ventes = EcritureAnalytique.objects.filter(libelle__startswith=f'Avoir {a.numero}', compte=compte_regle('FACTURE_CLIENT', 'credit'))
        self.assertEqual([(e.grade, e.usine, e.quantite, e.montant) for e in ventes],
                         [(self.colis.article, self.colis.of.usine, -30, 30 * 900)])

    def test_une_reclamation_sur_le_poids_ne_bouge_pas_le_stock(self):
        a = s.nouvel_avoir(self.f, 'REFACTION', 'Écart de poids constaté', date(2026, 3, 21))
        ligne = a.lignes.get()
        ligne.quantite = 30
        ligne.save()
        s.valider_avoir(a)
        self.colis.refresh_from_db()
        self.assertTrue(self.colis.expedie)
        self.assertEqual(stock(colis=self.colis)[0], 0)


class AvoirExport(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        c = ConfigurationFNE.courante()
        c.mode = 'DESACTIVEE'
        c.save()

    def test_refaction_de_poids_sur_facture_export(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = sc.facture
        porteur = f.client.compte_tiers or compte_regle('FACTURE_VENTE', 'debit')
        avant = solde(porteur, f.client)
        a = s.nouvel_avoir(f, 'REFACTION', 'Poids constaté à l\'arrivée', date(2026, 4, 15))
        ligne = a.lignes.get()
        self.assertEqual((ligne.quantite, a.devise, a.taux_change), (f.poids, f.devise, f.taux_change))
        ligne.quantite = 500
        ligne.save()
        s.valider_avoir(a)
        a.refresh_from_db(), f.refresh_from_db()
        prix_kg = f.montant_devise / f.poids
        self.assertEqual(a.total_ttc(), (500 * prix_kg).quantize(D('0.01')))
        self.assertEqual(solde(porteur, f.client) - avant, -(a.total_ttc() * f.taux_change).quantize(D('1')))
        self.assertEqual(f.reste(), f.montant_devise - a.total_ttc())
        self.assertEqual(a.tva(), 0)

    def test_le_poids_repris_sur_une_facture_export_est_plafonne(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = sc.facture
        s.nouvel_avoir(f, 'REFACTION', 'Brouillon resté en suspens', date(2026, 4, 2))     # un brouillon ne compte pas
        premier = s.nouvel_avoir(f, 'REFACTION', 'Poids', date(2026, 4, 2))
        self.assertEqual(premier.lignes.get().quantite, f.poids)
        premier.lignes.update(quantite=500)
        s.valider_avoir(premier)
        second = s.nouvel_avoir(f, 'REFACTION', 'Poids encore', date(2026, 4, 3))
        self.assertEqual(second.lignes.get().quantite, f.poids - 500)
        second.lignes.update(quantite=f.poids - 499)
        with self.assertRaises(ErreurMetier):
            s.valider_avoir(second)

    def test_annulation_d_une_facture_export(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = sc.facture
        a = s.nouvel_avoir(f, 'ANNULATION', 'Erreur sur le cours de change', date(2026, 4, 2))
        s.valider_avoir(a)
        a.refresh_from_db(), f.refresh_from_db()
        self.assertEqual((a.total_ttc(), f.reste(), a.statut), (f.montant_devise, 0, 'SOLDE'))
        with self.assertRaises(ErreurMetier):
            s.refacturer(a)                                             # la refacturation ne concerne que le local
        with self.assertRaises(ErreurMetier):
            s.nouvel_avoir(f, 'REFACTION', 'Encore', date(2026, 4, 3))  # tout le poids est repris

    def test_une_annulation_export_reprend_tout_le_poids(self):
        from ventes import services as vs
        from ventes.models import SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = sc.facture
        reclamation = s.nouvel_avoir(f, 'REFACTION', 'Poids constaté à l\'arrivée', date(2026, 4, 1))
        reclamation.lignes.update(quantite=500)
        s.valider_avoir(reclamation)
        a = s.nouvel_avoir(f, 'ANNULATION', 'Erreur sur le cours de change', date(2026, 4, 2))
        self.assertEqual(a.lignes.get().quantite, f.poids - 500)
        a.lignes.update(quantite=f.poids - 501)
        with self.assertRaisesMessage(ErreurMetier, 'Une annulation reprend toute la facture'):
            s.valider_avoir(a)
        a.lignes.update(quantite=f.poids - 500)
        s.valider_avoir(a)                                           # tout le poids encore dû après la réclamation
        a.refresh_from_db()
        self.assertNotEqual(a.statut, 'BROUILLON')

    def test_une_cession_d_immobilisation_ne_s_annule_pas_par_un_avoir(self):
        from immobilisations import services as ims
        from immobilisations.models import SortieImmobilisation
        sortie = SortieImmobilisation.objects.filter(statut='BROUILLON').first()
        ims.valider_sortie(sortie)
        f = FactureClient.objects.get(sortie_immobilisation=sortie)
        for nature in ('RETOUR', 'ANNULATION'):
            with self.assertRaises(ErreurMetier):
                s.nouvel_avoir(f, nature, 'Le bien revient', f.date)
        a = s.nouvel_avoir(f, 'REFACTION', 'Prix de cession revu', f.date)        # le prix, lui, se corrige
        self.assertEqual(a.lignes.get().quantite, 1)
        a.nature = 'RETOUR'                                          # nature changée sur la fiche du brouillon
        a.save()
        with self.assertRaisesMessage(ErreurMetier, 'La cession d\'une immobilisation ne s\'annule pas par un avoir'):
            s.valider_avoir(a)

    def test_credit_export_impute_sur_une_autre_facture_avec_ecart_de_change(self):
        from core.models import comptabiliser
        from ventes import services as vs
        from ventes.models import FactureVente, SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f1 = sc.facture
        banque = CompteTresorerie.objects.get(code='BQ-XOF')
        s.valider_reglement(Reglement.objects.create(facture_vente=f1, date=date(2026, 4, 30), compte_tresorerie=banque,
                                                     montant=f1.montant_devise, taux_change=f1.taux_change))
        a = s.nouvel_avoir(f1, 'REFACTION', 'Poids constaté à l\'arrivée', date(2026, 5, 4))
        ligne = a.lignes.get()
        ligne.quantite = 500
        ligne.save()
        s.valider_avoir(a)
        a.refresh_from_db()
        self.assertEqual((a.montant_impute, a.statut), (0, 'VALIDE'))         # la facture était encaissée
        # Une seconde facture du même client, en euros, à un autre cours.
        sc2 = SousContrat.objects.get(pk=sc.pk)
        sc2.pk, sc2.numero = None, ''
        sc2.save()
        f2 = FactureVente.objects.create(sous_contrat=sc2, client=f1.client, date=date(2026, 5, 2), poids=20160, devise=f1.devise,
                                         montant_devise=30000, taux_change=f1.taux_change + 5, montant_fcfa=0)
        comptabiliser('FACTURE_VENTE', f2.date, 'Facture', (30000 * f2.taux_change).quantize(D('1')), f2.client, f2.numero,
                      compte_debit=f2.client.compte_tiers)
        sc3 = SousContrat.objects.get(pk=sc.pk)
        sc3.pk, sc3.numero = None, ''
        sc3.save()
        FactureVente.objects.create(sous_contrat=sc3, client=f1.client, date=date(2026, 5, 2), poids=1000, montant_fcfa=0,
                                    devise='USD' if f1.devise != 'USD' else 'EUR', montant_devise=500, taux_change=600)
        sc4 = SousContrat.objects.get(pk=sc.pk)
        sc4.pk, sc4.numero = None, ''
        sc4.save()
        FactureVente.objects.create(sous_contrat=sc4, client=f1.client, date=date(2026, 5, 2), poids=1000, montant_fcfa=0,
                                    devise=f1.devise, montant_devise=0, taux_change=f1.taux_change)        # rien à imputer
        sc5 = SousContrat.objects.get(pk=sc.pk)
        sc5.pk, sc5.numero = None, ''
        sc5.save()
        FactureVente.objects.create(sous_contrat=sc5, client=Tiers.objects.filter(type='CLIENT', etranger=True).exclude(pk=f1.client.pk).first(),
                                    date=date(2026, 5, 2), poids=1000, montant_fcfa=0, devise=f1.devise, montant_devise=900,
                                    taux_change=f1.taux_change)                                    # un autre client
        self.assertEqual([pk for pk, _l in s.factures_imputables(a)], [f2.pk])      # même client, même devise, reste dû
        perte = compte_regle('ECART_CHANGE', 'debit')
        avant = solde(perte)
        credit = a.disponible()
        s.imputer_avoir(a, data={'facture': str(f2.pk)})
        a.refresh_from_db()
        self.assertEqual(a.imputations.get().facture(), f2)
        ecart = (credit * f2.taux_change).quantize(D('0.01')) - (credit * a.taux_change).quantize(D('0.01'))
        self.assertGreater(ecart, 0)
        self.assertEqual(a.imputations.get().ecart_change, ecart)
        self.assertEqual(solde(perte) - avant, ecart)
        self.assertEqual((f2.reste(), a.disponible(), a.statut), (30000 - credit, 0, 'SOLDE'))

    def test_un_credit_export_peut_solder_entierement_la_facture_cible(self):
        from ventes import services as vs
        from ventes.models import FactureVente, SousContrat
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f1 = sc.facture
        s.valider_reglement(Reglement.objects.create(facture_vente=f1, date=date(2026, 4, 30), montant=f1.montant_devise,
                                                     compte_tresorerie=CompteTresorerie.objects.get(code='BQ-XOF'),
                                                     taux_change=f1.taux_change))
        a = s.nouvel_avoir(f1, 'REFACTION', 'Poids', date(2026, 5, 4))
        ligne = a.lignes.get()
        ligne.quantite = 500
        ligne.save()
        s.valider_avoir(a)
        sc2 = SousContrat.objects.get(pk=sc.pk)
        sc2.pk, sc2.numero = None, ''
        sc2.save()
        f2 = FactureVente.objects.create(sous_contrat=sc2, client=f1.client, date=date(2026, 5, 2), poids=1000, devise=f1.devise,
                                         montant_devise=100, taux_change=f1.taux_change, montant_fcfa=0)
        s.imputer_avoir(a, data={'facture': str(f2.pk)})
        a.refresh_from_db()
        self.assertEqual((f2.reste(), a.statut), (0, 'VALIDE'))


class EcransEtImpression(Base):
    def test_l_avoir_s_etablit_depuis_la_facture_et_se_valide_par_la_comptabilite(self):
        f = self.facture()
        compta, logistique = utilisateur('ama', COMPTA), utilisateur('ali', LOG)
        self.client.force_login(compta)
        self.client.post(f'/e/factures-clients/{f.pk}/action/avoir/', {'nature': 'REFACTION', 'motif': 'Écart de poids',
                                                                       'date': '2026-03-05'})
        a = Avoir.objects.get()
        self.assertEqual((a.facture_client, a.nature, a.motif, a.date), (f, 'REFACTION', 'Écart de poids', date(2026, 3, 5)))
        self.client.force_login(logistique)
        self.assertEqual(self.client.post(f'/e/avoirs/{a.pk}/action/valider/').status_code, 403)
        self.client.force_login(compta)
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.statut, 'SOLDE')
        page = self.client.get(f'/compta/avoir/{a.pk}/imprimer/')
        for attendu in ('Facture d\'avoir', a.numero, f.numero, 'Écart de poids',
                        'Arrêté le présent avoir à la somme de un million quatre cent seize mille francs CFA'):
            self.assertContains(page, attendu)

    def test_une_ligne_d_avoir_ne_se_retire_pas_sa_quantite_se_met_a_zero(self):
        from django.urls import reverse
        a = self.avoir(self.facture())
        ligne = a.lignes.get()
        self.client.force_login(utilisateur('ama', COMPTA))
        retirer = reverse('ligne_supprimer', args=['avoirs', a.pk, 'lignes', ligne.pk])
        fiche = self.client.get(f'/e/avoirs/{a.pk}/')
        self.assertContains(fiche, reverse('ligne_modifier', args=['avoirs', a.pk, 'lignes', ligne.pk]))
        self.assertNotContains(fiche, retirer)
        self.client.post(retirer)
        self.assertTrue(a.lignes.filter(pk=ligne.pk).exists())

    def test_seuls_les_choix_propres_au_document_le_recoivent(self):
        from core.crud import Action, Choix, _lier
        fixe = Choix(lambda: [('1', 'Fixe')])
        propre = Choix(lambda obj: [(obj, 'Propre')], par_objet=True)
        sans = Action('x', 'X', None, champs=[('d', 'Date', 'date', False), ('c', 'Choix', fixe, True)])
        self.assertIs(_lier(sans, 'doc'), sans)                      # rien à lier : l'action telle quelle
        avec = Action('y', 'Y', None, champs=[('p', 'Propre', propre, True), ('c', 'Choix', fixe, True),
                                              ('d', 'Date', 'date', False)])
        lie = _lier(avec, 'doc')
        self.assertEqual([t for _n, _l, t, _r in lie.champs], [[('doc', 'Propre')], fixe, 'date'])
        self.assertIs(avec.champs[0][2], propre)                     # l'action déclarée reste intacte


@override_settings(KODE_FNE_API_KEY='cle-de-test')
class AvoirFNE(Base):
    """L'avoir est certifié par la plateforme : articles de la facture d'origine et quantités reprises."""

    @classmethod
    def setUpClass(cls):
        cls.dgi = SimulateurFNE(cle='cle-de-test', ncc='9606123E').demarrer()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.dgi.arreter()

    def setUp(self):
        self.dgi.reinitialiser()
        societe = Societe.courante()
        societe.raison_sociale, societe.courriel, societe.telephone = 'Kode Agri', 'contact@kode.ci', '0707070707'
        societe.save()
        c = ConfigurationFNE.courante()
        c.mode, c.url_test, c.etablissement, c.point_de_vente = 'TEST', self.dgi.url, 'Usine', 'Siège'
        c.save()
        self.compta = utilisateur('ama', COMPTA)
        self.client.force_login(self.compta)

    def test_l_avoir_valide_part_a_la_fne_par_article_et_quantite(self):
        f = self.facture()
        from core import fne
        fne.transmettre(f)
        f.refresh_from_db()
        self.assertEqual(f.fne_statut, 'CERTIFIEE')
        a = self.avoir(f, quantites=[200])
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.fne_statut, 'CERTIFIEE')
        self.assertTrue(a.fne_reference.startswith('A9606123E'))
        chemin, _entetes, corps = self.dgi.requetes[-1]
        self.assertEqual(chemin, f'/ws/external/invoices/{f.fne_id}/refund')
        self.assertEqual(corps, {'items': [{'id': f.fne_items[str(f.lignes.get().pk)], 'quantity': 200}]})

    def test_seules_les_quantites_reprises_partent_a_la_fne(self):
        from core import fne
        f = FactureClient.objects.create(client=self.client_sip, date=J, taux_tva=D('18'))
        LigneFactureClient.objects.create(facture=f, libelle='TSR20', quantite=1000, prix_unitaire=1200, compte=self.produit)
        LigneFactureClient.objects.create(facture=f, libelle='TSR10', quantite=500, prix_unitaire=1300, compte=self.produit)
        s.valider_facture_client(f)
        fne.transmettre(f)
        f.refresh_from_db()
        a = self.avoir(f, quantites=[200, 0])
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        premiere = f.lignes.order_by('id').first()
        self.assertEqual(self.dgi.requetes[-1][2], {'items': [{'id': f.fne_items[str(premiere.pk)], 'quantity': 200}]})

    def test_un_avoir_en_echec_se_retransmet_apres_sa_facture(self):
        from core import fne
        deja = self.facture()
        fne.transmettre(deja)                                           # certifiée : plus rien n'attend
        with self.settings(KODE_FNE_API_KEY=''):
            f = self.facture()
            a = self.avoir(f, quantites=[200])
            s.valider_avoir(a)
        self.assertEqual([d.numero for d in fne.documents_en_attente()], [f.numero, a.numero])
        self.assertEqual(fne.retransmettre(), (2, 0))
        a.refresh_from_db()
        self.assertEqual(a.fne_statut, 'CERTIFIEE')

    def test_origine_certifiee_a_la_main_l_avoir_aussi(self):
        f = self.facture()
        from core import fne
        fne.saisir(f, data={'reference': '9606123E26000000042'})
        a = self.avoir(f, quantites=[200])
        self.client.post(f'/e/avoirs/{a.pk}/action/valider/')
        a.refresh_from_db()
        self.assertEqual(a.fne_statut, 'ECHEC')
        self.assertIn('saisissez son numéro', a.fne_message)
        self.assertEqual(self.dgi.requetes, [])
