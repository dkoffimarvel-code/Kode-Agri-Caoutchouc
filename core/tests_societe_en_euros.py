"""Lot 6a (M6-1) : une société dont la comptabilité est tenue en euros, domaine par domaine. Les montants se tiennent au
centime, les messages et les pages portent le symbole €, jamais le franc CFA."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from achats import services as acs
from achats.models import CommandeAchat, DemandeAchat, LigneCommande, LigneDemande, Offre
from compta import services as s
from compta.models import FactureClient, FactureFournisseur, LigneFactureClient, PlanPeriodique, Reglement
from core.crud import nombre
from core.fabrique import fdt_en_stock
from core.models import (FAMILLES_STOCK, Article, CategorieArticle, Compte, CompteTresorerie, ConfigurationFNE, Entrepot,
                         ErreurMetier, LigneEcriture, MouvementTresorerie, Parametre, Parcelle, Societe, Tiers, Usine)
from core.tests_devises import passer_en
from planteurs import services as ps
from planteurs.models import CommandeAchatFDT, LotFDT, PrixApromac, TicketPesee
from ventes import services as vs
from ventes.models import ChargeLogistique, ContratVente, FactureVente, PrixReferenceCAF, SousContrat

J = date(2026, 3, 10)


def solde(numero, tiers=None):
    qs = LigneEcriture.objects.filter(compte__numero=numero)
    if tiers:
        qs = qs.filter(tiers=tiers)
    t = qs.aggregate(d=Sum('debit'), c=Sum('credit'))
    return (t['d'] or 0) - (t['c'] or 0)


class EnEuros(TestCase):
    """Une installation dont la devise de tenue est l'euro, choisie avant toute écriture."""

    @classmethod
    def setUpTestData(cls):
        passer_en('EUR')
        call_command('initialiser', verbosity=0)
        cls.direction = User.objects.create_superuser('direction', password='x')

    def page(self, url):
        """La page répond, et ne parle jamais de francs CFA."""
        self.client.force_login(self.direction)
        reponse = self.client.get(url)
        self.assertEqual(reponse.status_code, 200, url)
        contenu = reponse.content.decode()
        self.assertNotIn('FCFA', contenu, url)
        return contenu


class Comptabilite(EnEuros):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.article = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local', devise='EUR')
        cls.etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', devise='USD')
        cls.banque = CompteTresorerie.objects.get(compte__numero='521')

    # Les aides de compta/tests.py (Base.reception, Base.facture), dans la devise de la société.
    def reception(self, quantite=10, prix=1000, fournisseur=None, taux=1, devise='EUR'):
        c = CommandeAchat.objects.create(fournisseur=fournisseur or self.local, date=J, entrepot=self.magasin,
                                         taux_change=taux, devise=devise)
        LigneCommande.objects.create(commande=c, article=self.article, quantite=quantite, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        r = c.receptions.get()
        acs.valider_reception(r)
        return r.lignes.get()

    def facture(self, lr, reference='F1'):
        return s.creer_facture(lr.reception.commande.fournisseur, reference, J, [lr.pk])

    def facture_validee(self):
        f = self.facture(self.reception(quantite=1, prix=D('1234.56')))
        s.valider_facture(f)
        f.refresh_from_db()
        return f

    def facture_en_dollars(self):
        """1 000 USD au cours 0,92345678 € : une dette de 923,46 €."""
        f = self.facture(self.reception(10, 100, self.etranger, taux=D('0.92345678'), devise='USD'), reference='FX')
        f.taux_tva = 0
        f.save()
        s.valider_facture(f)
        f.refresh_from_db()
        return f

    def test_facture_fournisseur_au_centime(self):
        f = self.facture_validee()
        self.assertEqual((f.devise, f.statut), ('EUR', 'VALIDEE'))
        self.assertEqual((f.total_ht(), f.tva(), f.total_ttc()), (D('1234.56'), D('222.22'), D('1456.78')))
        self.assertEqual(solde('4012', self.local), D('-1456.78'))

    def test_reglement_au_centime_dans_la_devise_de_la_societe(self):
        f = self.facture_validee()
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=D('1456.78'))
        s.valider_reglement(r)
        m = MouvementTresorerie.objects.get(compte_tresorerie=self.banque)
        self.assertEqual((m.montant, m.contre_valeur), (D('-1456.78'), D('-1456.78')))
        f.refresh_from_db()
        self.assertEqual(f.statut, 'PAYEE')

    def test_ecart_de_change_en_perte_au_centime(self):
        f = self.facture_en_dollars()
        self.assertEqual((f.devise, f.taux_change), ('USD', D('0.92345678')))
        self.assertEqual(solde('4012', self.etranger), D('-923.46'))
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=1000,
                                     taux_change=D('0.93'))
        message = s.valider_reglement(r)
        r.refresh_from_db()
        self.assertEqual(r.ecart_change, D('-6.54'))
        self.assertTrue(message.endswith('écart de change de -6,54 €.'), message)
        self.assertEqual((solde('4012', self.etranger), solde('676')), (0, D('6.54')))

    def test_controles_de_devise_du_reglement(self):
        f = self.facture_validee()
        en_dollars = Reglement.objects.create(facture_fournisseur=f, date=J, montant=100,
                                              compte_tresorerie=CompteTresorerie.objects.get(code='BQ-USD'))
        with self.assertRaisesMessage(ErreurMetier, 'Le compte de trésorerie doit être en EUR ou dans la devise de la '
                                                    'facture.'):
            s.valider_reglement(en_dollars)
        au_cours = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=100,
                                            taux_change=D('1.1'))
        with self.assertRaisesMessage(ErreurMetier, 'Une facture en EUR se règle au taux 1.'):
            s.valider_reglement(au_cours)

    def test_un_document_dans_la_devise_de_la_societe_est_au_cours_1(self):
        f = FactureFournisseur.objects.create(fournisseur=self.local, reference='X', date=J, devise='EUR',
                                              taux_change=D('1.5'))
        f.refresh_from_db()
        self.assertEqual(f.taux_change, 1)
        self.assertEqual(FactureFournisseur(fournisseur=self.local).devise, 'EUR')        # défaut : la devise de tenue

    def test_vente_locale_en_euros(self):
        client = Tiers.objects.create(type='CLIENT', nom='Client local', devise='EUR')
        f = FactureClient.objects.create(client=client, date=J, taux_tva=18)
        LigneFactureClient.objects.create(facture=f, libelle='Prestation', quantite=1, prix_unitaire=D('1000.00'),
                                          compte=Compte.objects.filter(numero__startswith='70').first())
        self.assertEqual(f.devise, 'EUR')
        message = s.valider_facture_client(f)
        self.assertIn('1\u202f180 € TTC', message)
        impression = self.page(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertIn('mille cent quatre-vingts euros', impression)

    def test_planning_et_position_de_change(self):
        self.facture_en_dollars()
        flux = [(m, dv, md) for _, _, _, m, dv, md in s.flux_prevus(J) if dv == 'USD']
        self.assertEqual(flux, [(D('923.46'), 'USD', D('1000'))])
        self.page('/compta/planning/')
        position = s.position_change(J)
        self.assertEqual([(p['devise'], p['a_payer']) for p in position], [('USD', D('1000'))])

    def test_abonnement_au_centime(self):
        p = PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance', compte=Compte.objects.get(numero='625'),
                                          montant_total=D('1000.00'), nb_periodes=3, date_debut=J)
        self.assertEqual(p.quote_part(), D('333.33'))

    def test_contre_valeur_de_la_tresorerie(self):
        CompteTresorerie.objects.filter(pk=self.banque.pk).update(solde_initial=D('1000.50'))
        CompteTresorerie.objects.filter(code='BQ-USD').update(solde_initial=D('500'))
        self.assertEqual(CompteTresorerie.objects.get(pk=self.banque.pk).contre_valeur(), D('1000.50'))
        self.assertEqual(CompteTresorerie.objects.get(code='BQ-USD').contre_valeur(), 0)


class Achats(EnEuros):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.article = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local', devise='EUR')
        cls.etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', etranger=True,
                                            devise='USD')

    def test_commande_en_dollars_convertie_au_centime(self):
        c = CommandeAchat.objects.create(fournisseur=self.etranger, date=J, entrepot=self.magasin, devise='USD',
                                         taux_change=D('0.92345678'))
        LigneCommande.objects.create(commande=c, article=self.article, quantite=10, prix_unitaire=100)
        c.refresh_from_db()
        self.assertEqual((c.taux_change, c.total_fcfa()), (D('0.92345678'), D('923.46')))
        sans_devise = CommandeAchat.objects.create(fournisseur=self.local, date=J, entrepot=self.magasin)
        self.assertEqual(sans_devise.devise, 'EUR')                                     # défaut : la devise de tenue
        en_euros = CommandeAchat.objects.create(fournisseur=self.local, date=J, entrepot=self.magasin, devise='EUR',
                                                taux_change=D('1.5'))
        en_euros.refresh_from_db()
        self.assertEqual(en_euros.taux_change, 1)

    def test_comparatif_des_offres_en_euros(self):
        da = DemandeAchat.objects.create(date=J, objet='Besoin', entrepot=self.magasin)
        LigneDemande.objects.create(demande=da, article=self.article, quantite=10)
        acs.soumettre_demande(da)
        acs.approuver_demande(da)
        for fournisseur, devise, cours, prix in ((self.local, 'EUR', D('1.5'), D('95.50')),
                                                 (self.etranger, 'USD', D('0.92345678'), 100)):
            o = Offre.objects.create(demande=da, fournisseur=fournisseur, date=J, devise=devise, taux_change=cours)
            acs.preparer_offre(o)
            o.lignes.update(prix_unitaire=prix)
        self.assertEqual(da.offres.get(fournisseur=self.local).taux_change, 1)        # l'offre en euros est au cours 1
        comparatif = acs.comparatif(da)
        self.assertEqual({o.fournisseur: (t, mieux) for o, t, mieux in comparatif['offres']},
                         {self.local: (D('955.00'), False), self.etranger: (D('923.46'), True)})
        contenu = self.page(f'/achats/comparatif/{da.pk}/')
        self.assertIn('923,46', contenu)

    def test_regularisation_des_stocks_en_euros(self):
        """Le scénario de achats.tests_inventaire.Page.test_regulariser_depuis_la_page, en euros."""
        Parametre.objects.filter(cle=FAMILLES_STOCK['FDT'][0]).update(valeur='INTERMITTENT')
        fdt_en_stock(3000)
        self.client.force_login(self.direction)
        r = self.client.post(reverse('regularisation_stocks'), {'action': 'regulariser', 'date': '2026-03-31'},
                             follow=True)
        self.assertContains(r, 'Fond de tasse (321) 1\u202f050\u202f000 €')
        self.assertNotContains(r, 'FCFA')


class Ventes(TestCase):
    """La démonstration, puis la société passée en euros par une mise à jour directe de la fiche Identité : ce
    contournement du verrou de la devise de tenue est réservé au test."""
    page = EnEuros.page

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        fne = ConfigurationFNE.courante()
        fne.mode = 'DESACTIVEE'
        fne.save()
        Societe.courante()
        Societe.objects.update(devise='EUR')
        cls.direction = User.objects.get(username='admin')

    def declarer(self, sc, poids):
        SousContrat.objects.filter(pk=sc.pk).update(numero_declaration='D-TEST-1', date_declaration=timezone.localdate(),
                                                    poids_declare=poids)
        sc.refresh_from_db()

    def test_un_sous_contrat_dans_la_devise_de_la_societe_est_au_cours_1(self):
        sc = SousContrat.objects.get()
        self.assertEqual(sc.devise(), 'EUR')
        sc.statut = 'EXPEDIE'
        sc.save()
        sc.refresh_from_db()
        self.assertEqual(sc.taux_change, 1)
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = FactureVente.objects.get(sous_contrat=sc)
        self.assertEqual((f.taux_change, f.montant_fcfa), (1, f.montant_devise))

    def test_facture_export_en_dollars_au_centime(self):
        sc = SousContrat.objects.get()
        ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=sc).update(devise='USD')
        sc.statut, sc.taux_change = 'EXPEDIE', D('0.92345678')
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = FactureVente.objects.get(sous_contrat=sc)
        self.assertEqual((f.devise, f.taux_change), ('USD', D('0.92345678')))
        attendu = (f.montant_devise * D('0.92345678')).quantize(D('0.01'), ROUND_HALF_UP)
        self.assertEqual(f.montant_fcfa, attendu)
        self.assertNotEqual(attendu % 1, 0)                                              # des centimes
        impression = self.page(f'/ventes/facture/{f.pk}/')
        for texte in (f'Contre-valeur : {nombre(attendu)} € au taux de 0,92345678', 'dollars US'):
            self.assertIn(texte, impression)

    def test_parafiscalite_au_centime(self):
        Parametre.objects.filter(cle='PARAFISCALITE_KG').update(valeur='0.0335')
        sc = SousContrat.objects.get()
        self.declarer(sc, D('1000.5'))
        message = vs.generer_parafiscalite(sc)
        p = sc.charges.get(type='PARAFISCALITE')
        self.assertEqual(p.montant, D('33.52'))
        self.assertEqual(message, f'Parafiscalité générée : réception {p.numero} de 33,52 € au compte de {sc.transitaire}.')
        self.assertEqual(p.libelle, '1\u202f000,5 kg déclarés × 0,0335 €')

    def test_dus_au_centime(self):
        Parametre.objects.filter(cle__in=('TS_DOUANE', 'TAUX_AGIOS_TRESOR', 'TAUX_GESTION_CREDIT')).update(valeur='0')
        ChargeLogistique.objects.filter(type='DUS').delete()       # la démonstration a déjà généré le DUS de son sous-contrat
        sc = SousContrat.objects.get()
        self.declarer(sc, D('1000.5'))
        PrixReferenceCAF.objects.update_or_create(mois=timezone.localdate().replace(day=1), defaults={'prix': D('1.25')})
        message = vs.generer_dus(sc)
        dus = sc.charges.get(type='DUS')
        self.assertEqual(dus.montant, D('18.76'))                    # 1,5 % × 1,25 € × 1 000,5 kg = 18,759375 €
        self.assertTrue(dus.libelle.startswith('Déclaration D-TEST-1 : droits 18,76 € (1,5 % × 1,25 €/kg × '
                                               '1\u202f000,5 kg)'), dus.libelle)
        self.assertEqual(message, f'DUS généré : réception {dus.numero} de 18,76 € au compte de {sc.transitaire}.')


class Planteurs(EnEuros):
    def test_achat_de_fond_de_tasse_au_centime(self):
        mois = date(2026, 3, 1)
        PrixApromac.objects.create(mois=mois, prix_usine=D('0.50'), prix_bord_champ=D('0.45'))
        planteur = Tiers.objects.create(type='PLANTEUR', nom='Planteur', rib='CI000')
        Parcelle.objects.create(tiers=planteur, reference='P1', latitude=5, longitude=-3, conforme_eudr=True)
        lot = LotFDT.objects.create(numero='LOT-1', date=mois, usine=Usine.objects.get(code='U01'))
        ticket = TicketPesee.objects.create(numero='TK1', date=mois.replace(day=5), tiers=planteur, lot=lot,
                                            poids_net=1234, lieu_livraison='BORD_CHAMP', statut='CONTROLE')
        ps.valider_ticket(ticket)
        self.assertEqual(CommandeAchatFDT.objects.get(ticket=ticket).montant, D('555.30'))     # 1 234 kg × 0,45 €
        f = ps.generer_receptions_factures(mois, date(2026, 3, 28), date(2026, 3, 28))['factures'][0]
        self.assertEqual(f.montant_livraisons, D('555.30'))
        for url in (f'/planteurs/decompte/{f.pk}/', f'/planteurs/compte/{planteur.pk}/', '/planteurs/encours/'):
            self.page(url)
