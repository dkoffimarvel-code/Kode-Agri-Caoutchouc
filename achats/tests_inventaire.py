"""Tests du lot 5 (M2-2) : inventaire permanent ou intermittent par famille de stock — achats stockés, fond de tasse,
produits finis ; valeur de référence, régularisation et changement de mode."""
import importlib
from datetime import date
from decimal import Decimal as D

from django.apps import apps
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from compta import services as cs
from compta.models import FactureClient
from core.models import (FAMILLES_STOCK, Article, CategorieArticle, CentreCout, Compte, ConfigurationFNE, EcritureAnalytique,
                         Entrepot, LigneEcriture, Parametre, RegleComptable, Tiers, Usine, entrepot, famille_stock,
                         mode_inventaire, mouvement)
from production.models import CentreCharge
from . import services as acs
from .models import CommandeAchat, LigneCommande, LigneSortie, SortieStock

J, FIN = date(2026, 3, 10), date(2026, 3, 31)


def jour(n):
    return date(2026, 3, n)


class Base(TestCase):
    """Référentiel de base ; FNE désactivée ; un seul centre de charge coûte 50 000 F la tonne de TSR."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        fne = ConfigurationFNE.courante()
        fne.mode = 'DESACTIVEE'
        fne.save()
        cls.usine = Usine.objects.get(code='U01')
        CentreCharge.objects.update(temps_par_tonne=0)
        CentreCharge.objects.filter(pk=CentreCharge.objects.filter(usine=cls.usine).first().pk).update(
            unite_cout='QUANTITE', cout_direct=0, pct_indirect=0, frais_generaux=50000)
        cls.acheteur = Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF')
        cls.fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur local')
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.pneu = Article.objects.create(code='PNEU', designation='Pneu', categorie='FG', unite='u',
                                          famille=CategorieArticle.objects.get(code='PIECES'))

    def regler(self, famille, mode):
        Parametre.objects.filter(cle=FAMILLES_STOCK[famille][0]).update(valeur=mode)

    def solde(self, numero, d=None):
        """Solde débiteur (débit − crédit) du compte, toutes écritures datées au plus tard à d."""
        lignes = LigneEcriture.objects.filter(compte__numero=numero)
        if d:
            lignes = lignes.filter(ecriture__date__lte=d)
        r = lignes.aggregate(d=Sum('debit'), c=Sum('credit'))
        return (r['d'] or 0) - (r['c'] or 0)

    def analytique(self, champ, **filtres):
        """Solde du journal analytique par valeur d'un axe (None si l'axe est vide)."""
        return {cle: montant for cle, montant in EcritureAnalytique.objects.filter(**filtres).values_list(champ)
                .annotate(m=Sum('montant')).order_by(champ)}

    def vendre(self, colis, d, prix=1000):
        f = FactureClient.objects.create(client=self.acheteur, date=d)
        cs.ajouter_colis(f, [colis.pk], prix)
        cs.valider_facture_client(f)
        return f

    def retourner(self, facture, d):
        a = cs.nouvel_avoir(facture, 'RETOUR', 'Retour du client', d)
        cs.valider_avoir(a)
        return a

    def recevoir(self, quantite, prix, d):
        c = CommandeAchat.objects.create(fournisseur=self.fournisseur, date=d, entrepot=self.magasin)
        LigneCommande.objects.create(commande=c, article=self.pneu, quantite=quantite, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        acs.valider_reception(c.receptions.get())

    def sortir(self, quantite, d):
        so = SortieStock.objects.create(date=d, entrepot=self.magasin, centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        LigneSortie.objects.create(sortie=so, article=self.pneu, quantite=quantite)
        acs.valider_sortie(so)


class Familles(Base):
    def test_un_mode_par_famille(self):
        self.assertEqual({f: mode_inventaire(f) for f in FAMILLES_STOCK},
                         {'ACHATS': 'PERMANENT', 'FDT': 'PERMANENT', 'PF': 'PERMANENT'})
        self.regler('FDT', 'intermittent')
        self.assertEqual((mode_inventaire('FDT'), mode_inventaire('PF')), ('INTERMITTENT', 'PERMANENT'))
        self.assertTrue(acs.permanent())
        self.regler('ACHATS', 'INTERMITTENT')
        self.assertFalse(acs.permanent())

    def test_famille_d_un_article(self):
        a = Article.objects.get
        self.assertEqual([famille_stock(a(code=c)) for c in ('FDT', 'TSR', 'TSR10', 'OFFSPECS')], ['FDT', 'PF', 'PF', 'PF'])
        self.assertEqual(famille_stock(self.pneu), 'ACHATS')
        service = Article.objects.create(code='SRV', designation='Travaux', categorie='FG', unite='u',
                                         famille=CategorieArticle.objects.get(code='TRAVAUX'))
        self.assertIsNone(famille_stock(service))

    def test_le_mouvement_garde_le_mode_de_sa_famille(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'T-1', 'Essai')
        pf = mouvement(J, 'TSR10', entrepot('PF', self.usine), 1260, 735000, 'T-1', 'Essai')
        force = mouvement(J, 'FDT', entrepot('FDT', self.usine), -10, -3500, 'T-1', 'Essai', mode='PERMANENT')
        self.assertEqual([m.mode for m in (fdt, pf, force)], ['INTERMITTENT', 'PERMANENT', 'PERMANENT'])

    def test_le_parametre_refuse_une_autre_valeur(self):
        p = Parametre.objects.get(cle='MODE_INVENTAIRE_PF')
        p.valeur = 'PERIODIQUE'
        with self.assertRaises(ValidationError):
            p.full_clean()
        p.valeur = 'Intermittent'
        p.full_clean()
        Parametre.objects.get(cle='DRC_REFERENCE').full_clean()         # les autres clés ne sont pas concernées

    def test_l_ecran_des_parametres_n_edite_plus_les_modes(self):
        self.client.force_login(User.objects.create_superuser('admin5', password='x'))
        for cle, attendu in (('MODE_INVENTAIRE', 302), ('MODE_INVENTAIRE_FDT', 302), ('MODE_INVENTAIRE_PF', 302),
                             ('DRC_REFERENCE', 200)):
            p = Parametre.objects.get(cle=cle)
            self.assertEqual(self.client.get(reverse('modifier', args=['parametres', p.pk])).status_code, attendu, cle)

    def test_initialiser_cree_le_referentiel(self):
        achat, regul = (RegleComptable.objects.get(evenement=e) for e in ('ACHAT_FDT', 'REGULARISATION_STOCK'))
        self.assertEqual((achat.journal, achat.compte_debit.numero, achat.compte_credit), (None, '6021', None))
        self.assertEqual((regul.journal.code, regul.compte_debit, regul.compte_credit), ('OD', None, None))
        self.assertEqual(Compte.objects.get(numero='6021').activite, 'ACHAT_FDT')
        self.assertEqual(set(Parametre.objects.filter(cle__startswith='MODE_INVENTAIRE').values_list('cle', 'valeur')),
                         {('MODE_INVENTAIRE', 'PERMANENT'), ('MODE_INVENTAIRE_FDT', 'PERMANENT'),
                          ('MODE_INVENTAIRE_PF', 'PERMANENT')})

    def test_migration_des_mouvements_existants(self):
        """Les mouvements existants prennent PERMANENT ; ceux des achats stockés, la valeur de MODE_INVENTAIRE."""
        self.regler('ACHATS', 'INTERMITTENT')
        achat = mouvement(J, self.pneu, self.magasin, 2, 2000, 'R-1', 'Réception', mode='PERMANENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'R-2', 'Réception', mode='PERMANENT')
        importlib.import_module('core.migrations.0020_modes_inventaire').remplir_modes(apps, None)
        achat.refresh_from_db()
        fdt.refresh_from_db()
        self.assertEqual((achat.mode, fdt.mode), ('INTERMITTENT', 'PERMANENT'))
