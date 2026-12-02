"""Tests du module 2 : processus achat, import au coût complet, stock, modes d'inventaire, pièces jointes."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from django.db.models import Sum

from core.models import (Article, CategorieArticle, CentreCout, Ecriture, EcritureAnalytique, Entrepot, ErreurMetier,
                         LigneEcriture, Parametre, PieceJointe, Tiers, stock)
from . import inventaire as inv
from . import services as s
from .models import (CommandeAchat, DemandeAchat, FraisApproche, Inventaire, LigneCommande,
                     LigneDemande, LigneInventaire, LigneSortie, LigneTransfert, Offre, SortieStock, TransfertStock)

J = date(2026, 3, 10)


def analytique(champ, **filtres):
    """Solde du journal analytique par valeur d'un axe (code du centre, de l'usine… ; None si l'axe est vide)."""
    return {cle: montant for cle, montant in EcritureAnalytique.objects.filter(**filtres).values_list(champ)
            .annotate(m=Sum('montant')).order_by(champ)}


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.magasin2 = Entrepot.objects.get(code='U02-MAGA')
        cat = CategorieArticle.objects.get(code='PIECES')
        cls.a = Article.objects.create(code='A', designation='Article A', categorie='FG', famille=cat, unite='u', poids_unitaire=1)
        cls.b = Article.objects.create(code='B', designation='Article B', categorie='FG', famille=cat, unite='u', poids_unitaire=9)
        cls.service = Article.objects.create(code='SRV', designation='Travaux', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='TRAVAUX'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local')
        cls.etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Étranger', etranger=True, devise='USD')
        cls.transitaire = Tiers.objects.create(type='TRANSITAIRE', nom='Transit')

    def commande(self, fournisseur, lignes, taux=1, devise='XOF'):
        c = CommandeAchat.objects.create(fournisseur=fournisseur, date=J, entrepot=self.magasin, devise=devise,
                                         taux_change=taux)
        for art, q, prix in lignes:
            LigneCommande.objects.create(commande=c, article=art, quantite=q, prix_unitaire=prix)
        s.soumettre_commande(c)
        s.valider_commande(c)
        return c

    def en_stock(self, quantite=10, prix=1000):
        c = self.commande(self.local, [(self.a, quantite, prix)])
        s.valider_reception(c.receptions.get())


class Achats(Base):
    def test_centre_de_couts_des_articles_stockes_impose(self):
        autre = CentreCout.objects.get(code='ADMIN')
        self.a.centre_cout = autre
        self.a.save()
        self.assertEqual(self.a.centre_cout.code, 'ACHSTK')          # non modifiable
        self.assertEqual(self.service.centre_cout.code, 'MAINT-U01')  # hérité de la catégorie

    def test_de_la_demande_a_la_commande_par_le_comparatif(self):
        da = DemandeAchat.objects.create(date=J, objet='Besoin', entrepot=self.magasin)
        la = LigneDemande.objects.create(demande=da, article=self.a, quantite=10)
        LigneDemande.objects.create(demande=da, article=self.service, quantite=1)
        s.soumettre_demande(da)
        s.approuver_demande(da)
        autre = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Autre')
        for f, prix in ((self.local, (1000, 50000)), (autre, (900, 70000))):
            o = Offre.objects.create(demande=da, fournisseur=f, date=J)
            s.preparer_offre(o)
            for lo, p in zip(o.lignes.all(), prix):
                lo.prix_unitaire = p
                lo.save()
        comp = s.comparatif(da)
        self.assertEqual([(t, mieux) for _, t, mieux in comp['offres']], [(60000, True), (79000, False)])
        self.assertEqual(comp['lignes'][0]['cellules'], [(10000, False), (9000, True)])   # mieux-disant par ligne
        s.retenir_offre(da.offres.get(fournisseur=self.local))
        cmd = da.commandes.get()
        self.assertEqual((da.statut, cmd.total_fcfa(), cmd.lignes.get(article=self.a).centre_cout.code),
                         ('COMMANDEE', 60000, 'ACHSTK'))
        with self.assertRaises(ErreurMetier):
            s.retenir_offre(da.offres.get(fournisseur=autre))
        # La validation génère une réception entrepôt et un bon de réception de travaux.
        s.soumettre_commande(cmd)
        s.valider_commande(cmd)
        self.assertEqual(sorted(cmd.receptions.values_list('type', flat=True)), ['ENTREPOT', 'TRAVAUX'])

    def test_reception_partielle_et_reliquat(self):
        c = self.commande(self.local, [(self.a, 10, 1000), (self.b, 4, 500)])
        r = c.receptions.get()
        l = r.lignes.get(ligne__article=self.a)
        l.quantite_recue = 6
        l.save()
        s.valider_reception(r)
        self.assertEqual(stock(article=self.a), (6, 6000))
        self.assertEqual(stock(article=self.b), (4, 2000))
        c.refresh_from_db()
        self.assertEqual(c.statut, 'VALIDEE')
        reliquat = c.receptions.get(statut='A_RECEVOIR')
        self.assertEqual([(x.article().code, x.quantite_attendue) for x in reliquat.lignes.all()], [('A', 4)])
        s.valider_reception(reliquat)
        c.refresh_from_db()
        self.assertEqual((c.statut, stock(article=self.a)), ('SOLDEE', (10, 10000)))
        # Biens reçus non facturés : 331 débité, 4081 crédité au nom du fournisseur.
        credit = LigneEcriture.objects.filter(compte__numero='4081', tiers=self.local)
        self.assertEqual(sum(x.credit for x in credit), 12000)
        self.assertEqual(sum(x.debit for x in LigneEcriture.objects.filter(compte__numero='331')), 12000)

    def test_rg_8_2_pas_de_comptabilisation_sur_un_compte_par_defaut(self):
        CategorieArticle.objects.filter(code='PIECES').update(compte_stock=None)     # schéma de la catégorie incomplet
        c = self.commande(self.local, [(self.a, 10, 1000)])
        r = c.receptions.get()
        with self.assertRaises(ErreurMetier):
            s.valider_reception(r)
        r.refresh_from_db()
        self.assertEqual((r.statut, stock(article=self.a), Ecriture.objects.count()), ('A_RECEVOIR', (0, 0), 0))

    def test_service_passe_en_charge_sans_stock(self):
        c = self.commande(self.local, [(self.service, 1, 80000)])
        s.valider_reception(c.receptions.get(type='TRAVAUX'))
        self.assertEqual(stock(article=self.service), (0, 0))
        self.assertEqual(LigneEcriture.objects.get(compte__numero='624').debit, 80000)
        a = EcritureAnalytique.objects.get()            # la charge va à l'activité de son centre de coûts
        self.assertEqual((a.centre_cout.code, a.activite, a.compte.numero, a.montant, a.quantite, a.article),
                         ('MAINT-U01', 'USINAGE', '624', 80000, 1, self.service))

    @override_settings(MEDIA_ROOT='/tmp/kode-test-media')
    def test_dossier_d_import_au_cout_complet(self):
        c = self.commande(self.etranger, [(self.a, 100, 10), (self.b, 10, 100)], taux=600, devise='USD')   # 600 000 FOB chacun
        d = c.dossier_import
        r = c.receptions.get()
        with self.assertRaises(ErreurMetier):
            s.valider_reception(r)                    # le dossier fixe d'abord le coût complet
        FraisApproche.objects.create(dossier=d, nature='TRANSPORT', montant=200000)
        FraisApproche.objects.create(dossier=d, nature='DOUANE', montant=100000)
        self.assertEqual([(str(coef), frais) for _, coef, frais, _ in d.ventilation()], [('50.00', 150000), ('50.00', 150000)])
        d.cle = 'POIDS'                               # 100 kg contre 90 kg
        self.assertEqual([frais for _, _, frais, _ in d.ventilation()], [D('157894.74'), D('142105.26')])
        d.cle = 'QUANTITE'
        self.assertEqual([frais for _, _, frais, _ in d.ventilation()], [D('272727.27'), D('27272.73')])
        d.cle, d.transitaire, d.facture_transitaire = 'VALEUR', self.transitaire, 'FT-1'
        d.save()
        with self.assertRaises(ErreurMetier):
            s.valider_dossier(d)                      # RG-2.2 : pièce justificative exigée
        PieceJointe.objects.create(objet_type=d._meta.label, objet_id=d.pk, libelle='Facture',
                                   fichier=SimpleUploadedFile('f.pdf', b'x'))
        s.valider_dossier(d)
        self.assertEqual(d.cout_complet(), 1500000)
        s.valider_reception(r)
        self.assertEqual(stock(article=self.a), (100, 750000))        # FOB 600 000 + frais 150 000
        self.assertEqual(self.a.cmup(), 7500)
        d.refresh_from_db()
        self.assertEqual(d.statut, 'CLOTURE')
        # Les frais d'approche sont dus au transitaire, la valeur FOB au fournisseur étranger.
        du = lambda t: sum(x.credit for x in LigneEcriture.objects.filter(compte__numero='4081', tiers=t))   # noqa: E731
        self.assertEqual((du(self.etranger), du(self.transitaire)), (1200000, 300000))


class Stock(Base):
    def test_transfert_et_stock_insuffisant(self):
        self.en_stock(10, 1000)
        t = TransfertStock.objects.create(date=J, origine=self.magasin, destination=self.magasin2)
        l = LigneTransfert.objects.create(transfert=t, article=self.a, quantite=11)
        with self.assertRaises(ErreurMetier):
            s.valider_transfert(t)
        l.quantite = 4
        l.save()
        s.valider_transfert(t)
        self.assertEqual(stock(article=self.a, entrepot=self.magasin), (6, 6000))
        self.assertEqual(stock(article=self.a, entrepot=self.magasin2), (4, 4000))
        # Le centre des achats stockés suit le stock de chaque site, sans écriture en comptabilité générale.
        self.assertEqual(analytique('usine__code', centre_cout__code='ACHSTK'), {'U01': 6000, 'U02': 4000})
        self.assertEqual(Ecriture.objects.filter(piece=t.numero).count(), 0)

    def test_sortie_magasin_au_cout_moyen(self):
        self.en_stock(10, 1000)
        self.en_stock(10, 2000)                       # CMUP = 1 500
        so = SortieStock.objects.create(date=J, entrepot=self.magasin, centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        LigneSortie.objects.create(sortie=so, article=self.a, quantite=4)
        s.valider_sortie(so)
        self.assertEqual(stock(article=self.a), (16, 24000))
        self.assertEqual(LigneEcriture.objects.get(compte__numero='6033').debit, 6000)
        # Analytique : la consommation quitte le centre des achats stockés pour le centre consommateur.
        self.assertEqual(analytique('centre_cout__code', origine='SORTIE_MAGASIN'), {'ACHSTK': -6000, 'MAINT-U01': 6000})
        conso = EcritureAnalytique.objects.get(centre_cout__code='MAINT-U01')
        self.assertEqual((conso.activite, conso.compte.numero, conso.quantite, conso.cout_unitaire()), ('USINAGE', '6033', 4, 1500))
        # Le centre des achats stockés, sans activité, porte la valeur du stock restant.
        self.assertEqual(analytique('activite', centre_cout__code='ACHSTK'), {'': 24000})

    def test_inventaire_valorise_les_ecarts(self):
        self.en_stock(10, 1000)
        inv = Inventaire.objects.create(date=J, entrepot=self.magasin)
        s.charger_inventaire(inv)
        l = inv.lignes.get()
        self.assertEqual(l.quantite_theorique, 10)
        with self.assertRaises(ErreurMetier):
            s.valider_inventaire(inv)                 # tout doit être compté
        l.quantite_comptee = 8
        l.save()
        s.valider_inventaire(inv)
        self.assertEqual(stock(article=self.a), (8, 8000))
        self.assertEqual(inv.valeur_ecarts(), -2000)
        self.assertEqual(LigneEcriture.objects.get(compte__numero='6033').debit, 2000)

    def test_rg_2_1_inventaire_intermittent(self):
        Parametre.objects.filter(cle='MODE_INVENTAIRE').update(valeur='INTERMITTENT')
        self.en_stock(10, 1000)
        # L'achat stocké passe en charge : le compte de stock n'est pas mouvementé.
        self.assertFalse(LigneEcriture.objects.filter(compte__numero='331').exists())
        self.assertEqual(LigneEcriture.objects.get(compte__numero='6042').debit, 10000)
        avant = Ecriture.objects.count()
        so = SortieStock.objects.create(date=J, entrepot=self.magasin, centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        LigneSortie.objects.create(sortie=so, article=self.a, quantite=4)
        s.valider_sortie(so)
        t = TransfertStock.objects.create(date=J, origine=self.magasin, destination=self.magasin2)
        LigneTransfert.objects.create(transfert=t, article=self.a, quantite=2)
        s.valider_transfert(t)
        inv = Inventaire.objects.create(date=J, entrepot=self.magasin)
        LigneInventaire.objects.create(inventaire=inv, article=self.a, quantite_comptee=3)
        s.valider_inventaire(inv)
        self.assertEqual(Ecriture.objects.count(), avant)            # aucune écriture de stock en comptabilité générale
        directs = EcritureAnalytique.objects.filter(deversement_direct=True)
        self.assertEqual(set(directs.values_list('origine', flat=True)), {'SORTIE_MAGASIN', 'TRANSFERT', 'ECART_INVENTAIRE'})
        self.assertEqual(directs.aggregate(t=Sum('montant'))['t'], 0)      # un déversement direct ne crée ni charge ni produit
        self.assertEqual(stock(article=self.a), (5, 5000))            # 10 − 4 sortis − 1 manquant : le stock physique reste suivi
        # L'achat passé en charge attend au centre des achats stockés ; seul le consommé entre dans une activité.
        self.assertEqual(analytique('usine__code', centre_cout__code='ACHSTK'), {'U01': 3000, 'U02': 2000})
        self.assertEqual(analytique('activite'), {'': 5000, 'USINAGE': 5000})


@override_settings(MEDIA_ROOT='/tmp/kode-test-media')
class Ecrans(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def test_pieces_jointes(self):
        self.client.force_login(User.objects.get(username='achats'))
        cmd = CommandeAchat.objects.first()
        url = f'/e/commandes-achat/{cmd.pk}/pieces/ajouter/'
        self.client.post(url, {'fichier': SimpleUploadedFile('virus.exe', b'x')})
        self.assertEqual(PieceJointe.de(cmd).count(), 0)              # format refusé
        self.client.post(url, {'fichier': SimpleUploadedFile('devis.pdf', b'%PDF'), 'type_piece': 'DEVIS'})
        piece = PieceJointe.de(cmd).get()
        self.assertEqual((piece.auteur.username, piece.type_piece), ('achats', 'DEVIS'))
        self.assertEqual(self.client.get(f'/pieces/{piece.pk}/').status_code, 200)
        self.client.force_login(User.objects.get(username='production'))
        self.assertEqual(self.client.get(f'/pieces/{piece.pk}/').status_code, 403)   # pas d'accès au document

    def test_la_demonstration_est_alignee(self):
        lignes = inv.etat_regularisation(timezone.localdate())
        self.assertEqual({(l['famille'], l['mode']) for l in lignes},
                         {('ACHATS', 'PERMANENT'), ('FDT', 'PERMANENT'), ('PF', 'PERMANENT')})
        self.assertEqual([l['ecart'] for l in lignes], [0] * len(lignes))
        self.client.force_login(User.objects.get(username='compta'))
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 200)

    def test_pages_du_module(self):
        self.client.force_login(User.objects.get(username='admin'))
        da = DemandeAchat.objects.get(statut='COMMANDEE', ordre_travail__isnull=True)       # celle du module 2, pas la prestation d'un OT
        for url in (f'/achats/comparatif/{da.pk}/', '/achats/stocks/'):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.get(f'/achats/comparatif/{da.pk}/'), 'Retenue')
        self.assertContains(self.client.get('/achats/stocks/'), 'ROUL-6308')
        # L'état des stocks reste accessible depuis le menu.
        self.assertContains(self.client.get('/'), 'href="/achats/stocks/"')
