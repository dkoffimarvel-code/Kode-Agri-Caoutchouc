"""Lot 6a (M6-1) : une société dont la comptabilité est tenue en euros, domaine par domaine. Les montants se tiennent au
centime, les messages et les pages portent le symbole €, jamais le franc CFA."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase

from achats import services as acs
from achats.models import CommandeAchat, LigneCommande
from compta import services as s
from compta.models import FactureClient, FactureFournisseur, LigneFactureClient, PlanPeriodique, Reglement
from core.models import (Article, CategorieArticle, Compte, CompteTresorerie, Entrepot, ErreurMetier, LigneEcriture,
                         MouvementTresorerie, Tiers)
from core.tests_devises import passer_en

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
        self.assertIn('1 180 € TTC', message)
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
