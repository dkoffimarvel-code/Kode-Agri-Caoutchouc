"""Allègement des écrans (correction M4-1) : la liste des colis lançait 1 188 requêtes pour 22 colis.

Le cadre des écrans évalue chaque cellule une seule fois, joint d'office les clés étrangères des colonnes, et les écrans
de la chaîne EUDR (OF → mélange → lots → tickets → apporteurs → parcelles) la préchargent : le nombre de requêtes ne
dépend plus du nombre de lignes. Les pages affichent exactement les mêmes valeurs qu'avant.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import RequestFactory, TestCase

from production.models import Colis


class Demo(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.admin = User.objects.get(username='admin')
        self.client.force_login(self.admin)


class Cellules(Demo):
    def test_chaque_cellule_est_evaluee_une_fois(self):
        appels, vraie = [], Colis.eudr

        def compteur(colis):
            appels.append(colis.pk)
            return vraie(colis)
        compteur.short_description, compteur.boolean = vraie.short_description, True
        with mock.patch.object(Colis, 'eudr', compteur):
            page = self.client.get('/e/colis/')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(appels), min(Colis.objects.count(), 50))

    def test_la_classe_suit_la_valeur_brute_et_l_affichage_le_libelle(self):
        from achats.models import CommandeAchat
        from core.crud import valeur_cellule
        from core.templatetags.kode import cellule
        cmd = CommandeAchat.objects.filter(statut='VALIDEE').first()
        self.assertEqual(valeur_cellule(cmd, 'statut'), ('VALIDEE', 'Validée — en réception'))
        requete = RequestFactory().get('/')
        requete.user = self.admin
        contexte = {'request': requete}
        colis = Colis.objects.first()
        self.assertTrue(cellule(contexte, colis, 'poids').startswith('<td class="num">'))
        self.assertTrue(cellule(contexte, cmd, 'statut').startswith('<td class="">'))
        self.assertIn('Validée — en réception', cellule(contexte, cmd, 'statut'))
        self.assertIn(f'/e/colis/{colis.pk}/', cellule(contexte, colis, 'numero_serie', True))


class Jointures(Demo):
    def test_chemins_a_joindre(self):
        from compta.models import LigneFactureClient
        from core.crud import chemins_a_joindre
        from production.ecrans import LesColis
        self.assertEqual(chemins_a_joindre(Colis, LesColis.colonnes), ['of', 'article', 'entrepot', 'equivalent'])
        self.assertEqual(chemins_a_joindre(LigneFactureClient, ('facture', 'facture__client', 'montant')), ['facture__client'])
        self.assertEqual(chemins_a_joindre(Colis, ('eudr', 'poids')), [])

    def test_les_cles_etrangeres_ne_coutent_plus_une_requete_par_ligne(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from achats.models import CommandeAchat
        from core.crud import REGISTRE

        def compter():
            with CaptureQueriesContext(connection) as q:
                self.assertEqual(self.client.get('/e/commandes-achat/').status_code, 200)
            return len(q)
        colonnes = ('numero', 'date', 'fournisseur', 'demande', 'entrepot', 'devise', 'statut')
        with mock.patch.object(REGISTRE['commandes-achat'], 'colonnes', colonnes):
            avant = compter()
            modele = CommandeAchat.objects.exclude(demande=None).first()
            for _ in range(4):
                CommandeAchat.objects.create(fournisseur=modele.fournisseur, date=modele.date, entrepot=modele.entrepot,
                                             demande=modele.demande)
            self.assertEqual(compter(), avant)


class Budgets(Demo):
    """Les écrans de la chaîne EUDR tiennent dans un nombre de requêtes qui ne dépend plus du nombre de colis."""

    def requetes(self, url):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as q:
            self.assertEqual(self.client.get(url).status_code, 200)
        return len(q)

    def test_liste_des_colis_sous_20_requetes(self):
        self.assertLess(self.requetes('/e/colis/'), 20)

    def test_liste_des_colis_constante(self):
        avant = self.requetes('/e/colis/')
        for c in list(Colis.objects.all()):
            c.pk, c.numero_serie = None, c.numero_serie + '-BIS'
            c.save()
        self.assertEqual(Colis.objects.count(), 44)
        self.assertEqual(self.requetes('/e/colis/'), avant)

    def test_empotage_sous_50_requetes(self):
        from ventes.models import EquivalentConteneur
        eq = EquivalentConteneur.objects.filter(colis__isnull=False).order_by('pk').first()
        self.assertLess(self.requetes(f'/e/empotage/{eq.pk}/'), 50)

    def test_fiche_of_sous_100_requetes(self):
        from django.db.models import Count
        from production.models import OFProduction
        of = OFProduction.objects.annotate(n=Count('colis')).order_by('-n').first()
        self.assertLess(self.requetes(f'/e/of-production/{of.pk}/'), 100)

    def test_fiche_of_ne_depend_pas_du_nombre_de_paniers(self):
        from django.db.models import Count
        from production.models import OFProduction, Panier
        of = OFProduction.objects.annotate(n=Count('colis')).order_by('-n').first()
        avant = self.requetes(f'/e/of-production/{of.pk}/')
        modele = of.paniers.filter(statut='VALIDE').order_by('pk').first()
        for i in range(3):
            p = Panier.objects.get(pk=modele.pk)
            p.pk, p.chrono, p.numero_panier = None, None, f'X{i}'
            p.save()
        self.assertEqual(self.requetes(f'/e/of-production/{of.pk}/'), avant)

    def test_la_chaine_eudr_ne_depend_pas_du_nombre_de_tickets(self):
        """Listes et fiches qui remontent la chaîne OF → mélange → lots → tickets : 3 tickets de plus par lot n'y changent rien."""
        from datetime import time
        from django.utils import timezone
        from planteurs.models import LotFDT, TicketPesee
        from production.models import ControlePanier, EssaiDRC, OFMelange, TestGranule
        of, j = Colis.objects.order_by('pk').first().of, timezone.localdate()   # la démo n'a ni essai DRC ni test de granulés
        EssaiDRC.objects.create(lot=LotFDT.objects.filter(melanges__of__affectations__of=of).first(), date=j,
                                poids_humide=1000, poids_sec=550)
        TestGranule.objects.create(of=of, date=j, heure=time(8), taille_mm=5)
        ecrans = {'colis': Colis, 'controles-panier': ControlePanier, 'lots': LotFDT, 'of-melange': OFMelange,
                  'essais-drc': EssaiDRC, 'tests-granules': TestGranule, 'tickets': TicketPesee}
        urls = [u for slug, modele in ecrans.items()
                for u in (f'/e/{slug}/', f'/e/{slug}/{modele.objects.order_by("pk").first().pk}/')]
        avant = {u: self.requetes(u) for u in urls}
        for lot in LotFDT.objects.all():
            modele = lot.tickets.order_by('pk').first()
            for i in range(3 if modele else 0):
                t = TicketPesee.objects.get(pk=modele.pk)
                t.pk, t.numero = None, f'{modele.numero}-X{i}'
                t.save()
        self.assertEqual({u: self.requetes(u) for u in urls}, avant)

    def test_tracabilite_allegee(self):
        self.assertLess(self.requetes(f'/tracabilite/?q={Colis.objects.order_by("pk").first().numero_serie}'), 45)

    def test_la_tracabilite_prechargee_trouve_le_lot_cherche(self):
        """Le préchargement garde la recherche : le lot cherché, quelle que soit la casse, et rien pour un numéro inconnu."""
        from planteurs.models import LotFDT
        lot = LotFDT.objects.exclude(pk=LotFDT.objects.first().pk).order_by('-pk').first()
        self.assertEqual(self.client.get(f'/tracabilite/?q={lot.numero.lower()}').context.get('lot'), lot)
        inconnu = self.client.get('/tracabilite/?q=LOT-INCONNU-999').context
        self.assertEqual((inconnu.get('lot'), inconnu.get('introuvable')), (None, True))

    def test_la_tracabilite_prechargee_trouve_le_colis_cherche(self):
        """De même pour le colis : celui dont on donne le numéro de série, et aucun pour un numéro inconnu."""
        colis = Colis.objects.exclude(pk=Colis.objects.first().pk).order_by('-pk').first()
        self.assertEqual(self.client.get(f'/tracabilite/?q={colis.numero_serie.lower()}').context.get('colis'), colis)
        self.assertIsNone(self.client.get('/tracabilite/?q=COLIS-INCONNU-999').context.get('colis'))

    def test_le_dernier_controle_d_un_panier_est_le_dernier_saisi(self):
        """La colonne « Dernier contrôle » des paniers, lue dans le préchargement, retient le dernier contrôle saisi : un
        contrôle demandé ensuite, encore sans résultat, ne la change pas."""
        from production.models import ControlePanier, Panier
        saisi = ControlePanier.objects.filter(statut='SAISI').order_by('-pk').first()
        ControlePanier.objects.create(panier=saisi.panier, date=saisi.date)              # demandé, sans résultat
        panier = Panier.objects.prefetch_related('controles').get(pk=saisi.panier_id)
        self.assertEqual(panier.dernier_controle(), f'P0 {saisi.p0} / PRI {saisi.pri}')

    def test_rendu_identique(self):
        import re
        from production.ecrans import LesColis

        def corps():
            return re.search(r'<tbody>.*</tbody>', self.client.get('/e/colis/').content.decode(), re.S).group(0)
        prechargee = corps()
        with mock.patch.object(LesColis, 'queryset_liste', lambda self, request: self.queryset(request)):
            self.assertEqual(corps(), prechargee)

    def test_un_parametre_modifie_est_relu(self):
        from core.models import Parametre, param, parametres_en_cache
        with parametres_en_cache():
            self.assertEqual(param('POIDS_BALLE'), 35)
            with self.assertNumQueries(0):
                self.assertEqual(param('POIDS_BALLE'), 35)       # lu une seule fois dans la requête
            p = Parametre.objects.get(cle='POIDS_BALLE')
            p.valeur = '36'
            p.save()
            self.assertEqual(param('POIDS_BALLE'), 36)
        Parametre.objects.filter(cle='POIDS_BALLE').update(valeur='37')
        self.assertEqual(param('POIDS_BALLE'), 37)
