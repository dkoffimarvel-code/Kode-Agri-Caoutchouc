"""La vue liste, à la manière d'Axelor : tri par en-tête, recherche sous chaque colonne, barre d'outils, pied.

Le tri et les recherches passent par le jeu d'objets de l'écran : ils ne montrent que ce que la liste montrait. Seules
les colonnes que l'écran déclare sont acceptées ; une valeur incomprise ne filtre pas, se signale, et ne casse rien.
"""
import re
from datetime import date, datetime
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.db.models import Q
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from achats.models import CommandeAchat, DemandeAchat
from core import grille
from core.crud import REGISTRE, libelle_colonne
from core.models import Historique, Souche, Tiers
from parc.models import Plein

INVALIDE = 'class="invalide" aria-invalid="true"'


def colonne(page, chemin):
    return next(c for c in page.context['colonnes'] if c['chemin'] == chemin)


def cles(page):
    return [o.pk for o in page.context['page_obj']]


def compte(page):
    return page.context['page_obj'].paginator.count


class Demo(TestCase):
    """La base de démonstration, un administrateur, et trois souches dont l'ordre diffère selon la colonne."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.chef = User.objects.create_superuser('chef', password='x')
        cls.a = Souche.objects.create(code='ZZT-A', libelle='Essai Zebre', annee='AAAA', longueur=3, prochain=30,
                                      raz='ANNUELLE')
        cls.b = Souche.objects.create(code='ZZT-B', libelle='Essai Alpha', annee='AAAAMM', longueur=5, prochain=10,
                                      raz='MENSUELLE')
        cls.c = Souche.objects.create(code='ZZT-C', libelle='Essai Milieu', longueur=7, prochain=20, raz='JAMAIS',
                                      active=False)

    def setUp(self):
        self.client.force_login(self.chef)

    def souches(self, requete=''):
        """La page et les souches de l'essai qu'elle montre pour cette requête, dans l'ordre affiché."""
        page = self.client.get('/e/souches/?q=ZZT-' + requete)
        self.assertEqual(page.status_code, 200, requete)
        return page, [o.code[-1] for o in page.context['page_obj']]

    def cherchees(self, **parametres):
        page = self.client.get('/e/souches/', {'q': 'ZZT-', **parametres})
        self.assertEqual(page.status_code, 200, parametres)
        return page, [o.code[-1] for o in page.context['page_obj']]


class Tri(Demo):
    def test_un_en_tete_trie_puis_inverse_puis_revient(self):
        page, ordre = self.souches()
        self.assertEqual((ordre, page.context['tri']), (['A', 'B', 'C'], ''))
        self.assertEqual((colonne(page, 'libelle')['tri'], colonne(page, 'libelle')['url_tri']),
                         ('', '?q=ZZT-&tri=libelle'))
        self.assertContains(page, '<th><a href="?q=ZZT-&amp;tri=libelle">Libellé</a></th>')
        page, ordre = self.souches('&tri=libelle')
        self.assertEqual((ordre, page.context['tri']), (['B', 'C', 'A'], 'libelle'))
        self.assertEqual((colonne(page, 'libelle')['tri'], colonne(page, 'libelle')['url_tri']),
                         ('asc', '?q=ZZT-&tri=-libelle'))
        self.assertEqual((colonne(page, 'code')['tri'], colonne(page, 'code')['url_tri']), ('', '?q=ZZT-&tri=code'))
        self.assertContains(page, '<th aria-sort="ascending"><a href="?q=ZZT-&amp;tri=-libelle">Libellé</a></th>')
        page, ordre = self.souches('&tri=-libelle')
        self.assertEqual((ordre, page.context['tri']), (['A', 'C', 'B'], '-libelle'))
        self.assertEqual((colonne(page, 'libelle')['tri'], colonne(page, 'libelle')['url_tri']), ('desc', '?q=ZZT-'))
        self.assertContains(page, '<th aria-sort="descending"><a href="?q=ZZT-">Libellé</a></th>')

    def test_sans_autre_parametre_le_troisieme_clic_revient_a_la_liste_nue(self):
        page = self.client.get('/e/souches/?tri=-code')
        self.assertEqual(colonne(page, 'code')['url_tri'], '?')

    def test_un_nombre_se_trie_comme_un_nombre(self):
        Souche.objects.filter(pk=self.a.pk).update(prochain=100)            # « 100 » après « 20 », non avant
        self.assertEqual(self.souches('&tri=prochain')[1], ['B', 'C', 'A'])
        self.assertEqual(self.souches('&tri=-prochain')[1], ['A', 'C', 'B'])

    def test_le_tri_garde_la_recherche_et_revient_en_premiere_page(self):
        page = self.client.get('/e/souches/?q=fa&page=2')
        self.assertEqual(colonne(page, 'libelle')['url_tri'], '?q=fa&tri=libelle')
        page = self.client.get('/e/souches/?q=fa&tri=code&c_libelle=a&page=3')
        self.assertEqual(colonne(page, 'libelle')['url_tri'], '?q=fa&tri=libelle&c_libelle=a')
        self.assertEqual(colonne(page, 'code')['url_tri'], '?q=fa&tri=-code&c_libelle=a')

    def test_les_champs_laisses_vides_ne_suivent_pas(self):
        """Le formulaire de la grille envoie tous ses champs : les liens n'en gardent que ceux qui sont remplis."""
        page = self.client.get('/e/souches/?q=&c_code=&c_libelle=a&c_raz=&tri=&page=')
        self.assertEqual(colonne(page, 'code')['url_tri'], '?c_libelle=a&tri=code')
        self.assertEqual(page.context['requete'], 'c_libelle=a')

    def test_une_colonne_calculee_ne_se_trie_pas(self):
        page, ordre = self.souches('&tri=exemple')
        self.assertEqual((ordre, page.context['tri']), (['A', 'B', 'C'], ''))
        self.assertEqual((colonne(page, 'exemple')['tri'], colonne(page, 'exemple')['url_tri']), ('', None))
        self.assertContains(page, '<th>Prochain numéro attribué</th>')
        self.assertNotContains(page, 'name="tri"')

    def test_un_tri_hors_des_colonnes_est_ignore(self):
        for tri in ('periode_courante', '-periode_courante', 'id', 'pk', 'code__x', 'code__icontains', '--code', '-',
                    'code,libelle', 'libelle\x00', ' libelle', 'LIBELLE', 'x' * 3000):
            page, ordre = self.cherchees(tri=tri)
            self.assertEqual((ordre, page.context['tri']), (['A', 'B', 'C'], ''), tri)

    def test_les_valeurs_nulles_viennent_en_dernier_dans_les_deux_sens(self):
        dates = sorted(d for d in DemandeAchat.objects.values_list('date_besoin', flat=True) if d)
        vides = DemandeAchat.objects.filter(date_besoin=None).count()
        self.assertTrue(len(set(dates)) > 1 and vides)
        croissant = [o.date_besoin for o in self.client.get('/e/demandes-achat/?tri=date_besoin').context['page_obj']]
        self.assertEqual(croissant, dates + vides * [None])
        inverse = [o.date_besoin for o in self.client.get('/e/demandes-achat/?tri=-date_besoin').context['page_obj']]
        self.assertEqual(inverse, dates[::-1] + vides * [None])

    def test_des_valeurs_egales_gardent_l_ordre_de_l_ecran(self):
        Souche.objects.create(code='ZZT-0', libelle='Essai pareil')         # créée en dernier, première par son code
        Souche.objects.filter(code__startswith='ZZT-').update(libelle='Essai pareil')
        self.assertEqual(self.souches('&tri=libelle')[1], ['0', 'A', 'B', 'C'])
        self.assertEqual(self.souches('&tri=-libelle')[1], ['0', 'A', 'B', 'C'])

    def test_une_colonne_liee_se_trie_dans_l_ordre_du_document_lie(self):
        """Les fournisseurs se rangent par leur code ; à fournisseur égal, l'ordre de l'écran : les plus récentes."""
        commandes = list(CommandeAchat.objects.select_related('fournisseur'))

        def de_l_ecran(c):
            return -c.date.toordinal(), -c.pk
        defaut = [c.pk for c in sorted(commandes, key=de_l_ecran)]
        croissant = [c.pk for c in sorted(commandes, key=lambda c: (c.fournisseur.code, de_l_ecran(c)))]
        inverse = [c.pk for c in sorted(sorted(commandes, key=de_l_ecran), key=lambda c: c.fournisseur.code,
                                        reverse=True)]
        self.assertEqual(len({tuple(defaut), tuple(croissant), tuple(inverse)}), 3, 'la démonstration les confond')
        self.assertTrue(len({c.fournisseur_id for c in commandes}) < len(commandes), 'aucun fournisseur en double')
        self.assertEqual(cles(self.client.get('/e/commandes-achat/')), defaut)
        self.assertEqual(cles(self.client.get('/e/commandes-achat/?tri=fournisseur')), croissant)
        self.assertEqual(cles(self.client.get('/e/commandes-achat/?tri=-fournisseur')), inverse)

    def test_un_lien_vide_vient_en_dernier(self):
        for tri in ('demande', '-demande'):
            demandes = [o.demande_id for o in self.client.get('/e/commandes-achat/?tri=' + tri).context['page_obj']]
            self.assertTrue(None in demandes and len([d for d in demandes if d]) > 1, tri)
            self.assertEqual(demandes, [d for d in demandes if d] + [d for d in demandes if not d], tri)

    def test_un_lien_vers_un_document_sans_ordre_se_trie_par_son_nom(self):
        """Un utilisateur n'a pas d'ordre propre : son identifiant de connexion le range, non son rang de création."""
        for tri, sens in (('utilisateur', False), ('-utilisateur', True)):
            page = self.client.get('/e/historique/?tri=' + tri)
            noms = [o.utilisateur.username for o in page.context['page_obj'] if o.utilisateur]
            self.assertEqual(len(noms), 50, tri)                      # les lignes sans utilisateur sont à la fin
            self.assertEqual(noms, sorted(noms, reverse=sens), tri)
            self.assertTrue(len(set(noms)) > 1, tri)


class Comparaison(SimpleTestCase):
    def test_une_saisie_de_nombre_se_lit(self):
        for texte, attendu in (('1500', [('exact', D(1500))]), (' 1 500,50 ', [('exact', D('1500.50'))]),
                               ('1 500', [('exact', D(1500))]), ('1\xa0500', [('exact', D(1500))]),
                               ('1.5', [('exact', D('1.5'))]), ('=7', [('exact', D(7))]), ('-5', [('exact', D(-5))]),
                               ('>1000', [('gt', D(1000))]), ('>= 1000', [('gte', D(1000))]),
                               ('<1000', [('lt', D(1000))]), ('<=1000', [('lte', D(1000))]),
                               ('<-2,5', [('lt', D('-2.5'))]),
                               ('1000..2000', [('gte', D(1000)), ('lte', D(2000))]),
                               ('-5 .. 5,5', [('gte', D(-5)), ('lte', D('5.5'))]),
                               ('1.5..2.5', [('gte', D('1.5')), ('lte', D('2.5'))]),
                               ('999999999999999', [('exact', D(999999999999999))])):
            self.assertEqual(grille.comparaison(texte), attendu, texte)

    def test_une_saisie_incomprise_ne_se_lit_pas(self):
        for texte in ('', ' ', 'abc', '>', '>=', '5..', '..5', '..', '1..2..3', '1...5', '1e5', 'nan', 'inf', '-inf',
                      'Infinity', '1.2.3', '1,2,3', '>>5', '=>5', '5>', '+', '+5', '-', '--5', '0x10', '5\x00', '１２',
                      '٣', '1000000000000000', '-1000000000000000', '99999999999999999999999',
                      '1..1000000000000000', '0,' + '1' * 100, '5' * 5000):
            self.assertIsNone(grille.comparaison(texte), texte[:30])


class Recherche(Demo):
    def test_un_texte_cherche_ce_qu_il_contient_sans_casse(self):
        self.assertEqual(self.souches('&c_libelle=zEBR')[1], ['A'])
        self.assertEqual(self.souches('&c_libelle=essai')[1], ['A', 'B', 'C'])
        self.assertEqual(self.souches('&c_libelle=%20%20Alpha%20')[1], ['B'])          # espaces autour : ignorés
        self.assertEqual(self.souches('&c_libelle=absent')[1], [])
        page, _ = self.souches('&c_libelle=zEBR')
        self.assertEqual(colonne(page, 'libelle')['saisie'],
                         {'nom': 'c_libelle', 'type': 'texte', 'valeur': 'zEBR', 'options': [], 'invalide': False})
        self.assertContains(page, '<input type="search" form="grille" name="c_libelle" value="zEBR" '
                                  'aria-label="Rechercher dans Libellé">')
        self.assertContains(page, '<input type="search" form="grille" name="c_code" value="" '
                                  'aria-label="Rechercher dans Code souche">')

    def test_un_nombre_se_compare(self):
        for saisie, attendus in (('5', ['B']), ('>5', ['C']), ('>=5', ['B', 'C']), ('<5', ['A']), ('<=5', ['A', 'B']),
                                 ('4..6', ['B']), ('3..7', ['A', 'B', 'C']), (' 5,0 ', ['B']), ('=5', ['B']),
                                 ('5,5', []), ('>5,5', ['C']), ('>=4,5', ['B', 'C']), ('<5,5', ['A', 'B']),
                                 ('<=5,5', ['A', 'B']), ('<3', []), ('4,5..5,5', ['B']), ('8..9', []), ('7..3', []),
                                 ('-1', []), ('<0', []), ('>-1', ['A', 'B', 'C']), ('40000', []),
                                 ('<999999999999999', ['A', 'B', 'C']), ('>999999999999999', [])):
            page, ordre = self.cherchees(c_longueur=saisie)
            self.assertEqual(ordre, attendus, saisie)
            self.assertEqual(colonne(page, 'longueur')['saisie']['invalide'], False, saisie)
        self.assertContains(page, '<input type="search" form="grille" name="c_longueur" value="&gt;999999999999999" '
                                  'title="Exemples : 1500, &gt;1000, &lt;=2000, 1000..2000" '
                                  'aria-label="Rechercher dans Longueur du compteur">')

    def test_un_montant_se_compare(self):
        montants = sorted(Plein.objects.values_list('montant', flat=True))
        seuls = [m for m in montants if montants.count(m) == 1 and montants[0] < m < montants[-1]]
        seuil = seuls[len(seuls) // 2]                         # que rien n'égale ; ni le plus petit, ni le plus grand
        fin = seuil - D('0.001')                               # plus fin que le centime de la colonne
        for saisie, critere in ((f'>={seuil}', {'montant__gte': seuil}), (f'<{seuil}', {'montant__lt': seuil}),
                                (f'>{seuil}', {'montant__gt': seuil}), (f'<={seuil}', {'montant__lte': seuil}),
                                (str(seuil).replace('.', ','), {'montant': seuil}),
                                (f'{montants[0]}..{seuil}', {'montant__lte': seuil}),
                                (f'>{fin}', {'montant__gte': seuil}), (f'>={fin}', {'montant__gte': seuil}),
                                (f'<{fin}', {'montant__lt': seuil}), (f'<={fin}', {'montant__lt': seuil})):
            page = self.client.get('/e/pleins/', {'c_montant': saisie})
            self.assertEqual(compte(page), Plein.objects.filter(**critere).count(), saisie)
            self.assertTrue(0 < compte(page) < len(montants), saisie)
            self.assertEqual(colonne(page, 'montant')['saisie']['invalide'], False, saisie)
        for saisie in (str(fin), '999999999999', '-999999999999', '0,004'):       # un centime ne vaut jamais cela
            page = self.client.get('/e/pleins/', {'c_montant': saisie})
            self.assertEqual((page.status_code, compte(page), colonne(page, 'montant')['saisie']['invalide']),
                             (200, 0, False), saisie)

    def test_une_date_cherche_ce_jour(self):
        jour = date(2019, 3, 2)
        deux = list(CommandeAchat.objects.order_by('pk').values_list('pk', flat=True)[:2])
        CommandeAchat.objects.filter(pk__in=deux).update(date=jour)
        page = self.client.get('/e/commandes-achat/?c_date=2019-03-02')
        self.assertEqual(sorted(cles(page)), deux)
        self.assertEqual(cles(self.client.get('/e/commandes-achat/?c_date=2019-03-03')), [])
        self.assertContains(page, '<input type="date" form="grille" name="c_date" value="2019-03-02" '
                                  'aria-label="Rechercher dans Date">')

    def test_un_horodatage_cherche_toute_la_journee(self):
        premiers = list(Historique.objects.order_by('pk')[:3])
        for h, instant in zip(premiers, (datetime(2019, 3, 2, 0, 10), datetime(2019, 3, 2, 23, 50),
                                         datetime(2019, 3, 3, 0, 10))):
            Historique.objects.filter(pk=h.pk).update(date=timezone.make_aware(instant))
        page = self.client.get('/e/historique/?c_date=2019-03-02')
        self.assertEqual(sorted(cles(page)), sorted(h.pk for h in premiers[:2]))
        self.assertEqual(colonne(page, 'date')['saisie']['type'], 'date')

    def test_une_liste_de_choix_et_un_booleen(self):
        self.assertEqual(self.souches('&c_raz=JAMAIS')[1], ['C'])
        self.assertEqual(self.souches('&c_raz=ANNUELLE')[1], ['A'])
        self.assertEqual(self.souches('&c_active=0')[1], ['C'])
        self.assertEqual(self.souches('&c_active=1')[1], ['A', 'B'])
        page, _ = self.souches('&c_raz=JAMAIS&c_active=0')
        self.assertEqual(colonne(page, 'raz')['saisie'], {
            'nom': 'c_raz', 'type': 'choix', 'valeur': 'JAMAIS', 'invalide': False,
            'options': [('JAMAIS', 'Jamais'), ('ANNUELLE', 'Chaque année'), ('MENSUELLE', 'Chaque mois')]})
        self.assertEqual(colonne(page, 'active')['saisie']['options'], [('1', 'Oui'), ('0', 'Non')])
        self.assertContains(page, '<select form="grille" name="c_raz" aria-label="Rechercher dans Remise à zéro" '
                                  'onchange="this.form.submit()"><option value="">Tous</option>')
        self.assertContains(page, '<option value="JAMAIS" selected>Jamais</option>')
        self.assertContains(page, '<option value="ANNUELLE">Chaque année</option>')
        self.assertContains(page, '<option value="0" selected>Non</option>')

    def test_un_choix_a_valeur_vide_se_cherche_aussi(self):
        """« Année dans le numéro : Non » a une valeur vide, qui dans la requête voudrait dire « pas de recherche »."""
        self.assertEqual(self.souches('&c_annee=AAAA')[1], ['A'])
        page, ordre = self.souches('&c_annee=-')
        self.assertEqual(ordre, ['C'])
        self.assertEqual(colonne(page, 'annee')['saisie']['options'],
                         [('-', 'Non'), ('AAAA', 'Année (AAAA)'), ('AAAAMM', 'Année et mois (AAAAMM)')])
        self.assertContains(page, '<option value="-" selected>Non</option>')
        self.assertEqual(self.souches('&c_annee=')[1], ['A', 'B', 'C'])

    def test_un_lien_cherche_le_nom_du_document_lie(self):
        par_nom = CommandeAchat.objects.filter(fournisseur__nom__icontains='garage')
        self.assertTrue(0 < par_nom.count() < CommandeAchat.objects.count())
        page = self.client.get('/e/commandes-achat/?c_fournisseur=GARAGE')
        self.assertEqual(sorted(cles(page)), sorted(par_nom.values_list('pk', flat=True)))
        self.assertEqual(colonne(page, 'fournisseur')['saisie'], {
            'nom': 'c_fournisseur', 'type': 'texte', 'valeur': 'GARAGE', 'options': [], 'invalide': False})
        par_code = CommandeAchat.objects.filter(fournisseur__code='FRN-0004')
        self.assertTrue(par_code.exists())
        self.assertEqual(sorted(cles(self.client.get('/e/commandes-achat/?c_fournisseur=frn-0004'))),
                         sorted(par_code.values_list('pk', flat=True)))

    def test_un_lien_vers_un_utilisateur_se_cherche_par_son_nom(self):
        User.objects.filter(username='compta').update(first_name='Zyx', last_name='Achatou')

        def nommes(fragment):
            return Historique.objects.filter(Q(utilisateur__username__icontains=fragment)
                                             | Q(utilisateur__first_name__icontains=fragment)
                                             | Q(utilisateur__last_name__icontains=fragment)).count()
        par_identifiant = Historique.objects.filter(utilisateur__username__icontains='achat').count()
        self.assertTrue(0 < par_identifiant < nommes('achat') < Historique.objects.count())
        self.assertEqual(compte(self.client.get('/e/historique/?c_utilisateur=ACHAT')), nommes('achat'))
        du_comptable = Historique.objects.filter(utilisateur__username='compta').count()
        self.assertTrue(du_comptable and nommes('zyx') == du_comptable)
        self.assertEqual(compte(self.client.get('/e/historique/?c_utilisateur=zyx')), du_comptable)

    def test_un_lien_ne_se_cherche_pas_par_un_champ_qu_on_ne_voit_pas(self):
        commande = CommandeAchat.objects.order_by('pk').first()
        Tiers.objects.filter(pk=commande.fournisseur_id).update(
            nom='Atelier Visible', rib='CI93-SECRET-0042', telephone='0707-CACHE-42', localite='Lieudit-Introuvable',
            courriel='discret@exemple.ci', ncc='NCC-RESERVE')
        self.assertIn(commande.pk, cles(self.client.get('/e/commandes-achat/?c_fournisseur=visible')))
        for fragment in ('SECRET', 'CACHE', 'Introuvable', 'discret', 'RESERVE'):
            self.assertEqual(cles(self.client.get('/e/commandes-achat/?c_fournisseur=' + fragment)), [], fragment)

    def test_une_colonne_calculee_n_a_pas_de_saisie(self):
        page, ordre = self.souches('&c_exemple=x')
        self.assertEqual(ordre, ['A', 'B', 'C'])
        self.assertIsNone(colonne(page, 'exemple')['saisie'])
        self.assertNotContains(page, 'name="c_exemple"')
        self.assertFalse(self.client.get('/e/souches/?c_exemple=x').context['filtre_actif'])

    def test_une_colonne_que_l_ecran_ne_montre_pas_est_refusee(self):
        tous = compte(self.client.get('/e/fournisseurs/'))
        self.assertTrue(tous)
        for requete in ('c_courriel=x', 'c_rib=x', 'c_ncc=1', 'c_id=1', 'c_pk=1', 'c_nom__startswith=A', 'c_=x',
                        'c_nom__in=x', 'c_cooperative=a', 'c_cooperative__nom=a', 'c_etranger=1', 'c_type=CLIENT'):
            page = self.client.get('/e/fournisseurs/?' + requete)
            self.assertEqual((page.status_code, compte(page), page.context['filtre_actif']), (200, tous, False),
                             requete)

    def test_une_valeur_incomprise_ne_filtre_pas_et_se_signale(self):
        for ecran, parametre, saisies in (
                ('souches', 'c_longueur', ('abc', '99999999999999999999999', '>', '5..', '1..2..3', '1e5')),
                ('commandes-achat', 'c_date', ('2026-02-30', '0000-00-00', 'hier', '2026-13-01', '02/03/2026',
                                               '20260302', '2026-W10-1', '2026-3-2')),
                ('historique', 'c_date', ('2026-02-30', 'hier')),
                ('souches', 'c_raz', ('INCONNU', 'jamais')), ('souches', 'c_active', ('2', 'oui', 'true', '-')),
                ('souches', 'c_annee', ('AAA',)),
                ('pleins', 'c_montant', ('99999999999999', '>99999999999999', '-99999999999999..5', '1000000000000',
                                         'cher'))):
            tous = compte(self.client.get(f'/e/{ecran}/'))
            for saisie in saisies:
                page = self.client.get(f'/e/{ecran}/', {parametre: saisie})
                self.assertEqual((page.status_code, compte(page)), (200, tous), saisie)
                self.assertEqual(colonne(page, parametre[2:])['saisie']['invalide'], True, saisie)
                self.assertContains(page, f'name="{parametre}"')
                self.assertEqual(page.content.decode().count(INVALIDE), 1, saisie)
                self.assertTrue(page.context['filtre_actif'], saisie)
        page = self.client.get('/e/souches/', {'c_longueur': 'abc'})
        self.assertContains(page, f'<input type="search" form="grille" name="c_longueur" value="abc" {INVALIDE} ')
        self.assertNotContains(self.client.get('/e/souches/'), 'invalide')

    def test_un_filtre_declare_incompris_ne_filtre_pas_non_plus(self):
        for ecran, nom, saisies in (('fournisseurs', 'type', ('INCONNU', 'client', 'a\x00')),
                                    ('fournisseurs', 'etranger', ('2', 'oui', '\x00')),
                                    ('pleins', 'vehicule', ('abc', '1.5', '1\x00', '99999999999999999999999'))):
            tous = compte(self.client.get(f'/e/{ecran}/'))
            for saisie in saisies:
                page = self.client.get(f'/e/{ecran}/', {nom: saisie})
                self.assertEqual((page.status_code, compte(page)), (200, tous), saisie)
                filtre = next(f for f in page.context['filtres'] if f['nom'] == nom)
                self.assertEqual((filtre['valeur'], filtre['invalide']), ('', True), saisie)
                self.assertEqual(page.content.decode().count(INVALIDE), 1, saisie)
        page = self.client.get('/e/pleins/', {'vehicule': '999999'})                 # une clé, mais d'aucun véhicule
        self.assertEqual((page.status_code, compte(page), page.content.decode().count(INVALIDE)), (200, 0, 0))

    def test_une_saisie_hostile_ne_casse_pas_la_liste(self):
        Souche.objects.filter(pk=self.b.pk).update(libelle='Essai 100 % coton_bio \\ fin')
        for saisie, attendus in (('%', ['B']), ('_', ['B']), ('\\', ['B']), ("'", []), ('"', []), ('x' * 5000, []),
                                 ('%%', []), ('<script>', []), ('100 %', ['B']), ('a_b', []), ('coton_', ['B'])):
            page, ordre = self.cherchees(c_libelle=saisie)
            self.assertEqual(ordre, attendus, saisie[:20])
        for saisie in ('\x00', 'a\x00b'):                                    # caractère nul : valeur incomprise
            for parametre in ('c_libelle', 'c_longueur', 'c_raz', 'c_active'):
                page, ordre = self.cherchees(**{parametre: saisie})
                self.assertEqual(ordre, ['A', 'B', 'C'], parametre)
                self.assertEqual(colonne(page, parametre[2:])['saisie']['invalide'], True, parametre)
                self.assertNotIn('\x00', colonne(page, parametre[2:])['saisie']['valeur'])
            for ecran, parametre in (('commandes-achat', 'c_fournisseur'), ('commandes-achat', 'c_date'),
                                     ('historique', 'c_date'), ('historique', 'c_utilisateur')):
                page = self.client.get(f'/e/{ecran}/', {parametre: saisie})
                self.assertEqual((page.status_code, colonne(page, parametre[2:])['saisie']['invalide']), (200, True))
            page = self.client.get('/e/souches/', {'q': 'ZZ\x00T-', 'du': saisie, 'au': saisie, 'page': saisie})
            self.assertEqual((page.status_code, page.context['q'], compte(page)), (200, 'ZZT-', 3))
            self.assertEqual(self.client.get('/e/pleins/', {'du': saisie, 'au': saisie}).status_code, 200)
        page = self.client.get('/e/souches/', {'c_libelle': '<script>alert(1)</script>', 'q': '"><script>'})
        self.assertNotContains(page, '<script>alert')
        self.assertNotContains(page, '"><script>')

    def test_un_filtre_declare_en_colonne_garde_son_parametre(self):
        page = self.client.get('/e/fournisseurs/?type=FRAIS_GENERAUX')
        attendus = REGISTRE['fournisseurs'].queryset_liste(page.wsgi_request).filter(type='FRAIS_GENERAUX').count()
        self.assertTrue(0 < attendus < compte(self.client.get('/e/fournisseurs/')))
        self.assertEqual(compte(page), attendus)
        self.assertEqual(colonne(page, 'type')['saisie'], {
            'nom': 'type', 'type': 'choix', 'valeur': 'FRAIS_GENERAUX', 'invalide': False,
            'options': [(v, libelle) for v, libelle in Tiers.TYPES]})
        self.assertEqual({f['nom']: f['colonne'] for f in page.context['filtres']}, {'type': True, 'etranger': False})
        contenu = page.content.decode()
        self.assertEqual((contenu.count('name="type"'), contenu.count('name="etranger"')), (1, 1))
        avant_la_grille, dans_la_grille = contenu.split('<table class="grille"')
        self.assertIn('<label class="plage">Étranger (import / export) <select form="grille" name="etranger" '
                      'onchange="this.form.submit()"><option value="">Tous</option>', avant_la_grille)
        self.assertIn('<select form="grille" name="type" aria-label="Rechercher dans Type" '
                      'onchange="this.form.submit()"><option value="">Tous</option>', dans_la_grille)
        self.assertIn('<option value="FRAIS_GENERAUX" selected>Fournisseur frais généraux</option>', dans_la_grille)
        self.assertNotIn('name="c_type"', contenu)
        self.assertIn('>Filtrer</button>', avant_la_grille)
        self.assertNotIn('Filtrer', self.client.get('/e/souches/').content.decode())    # ni plage, ni filtre à part

    def test_un_lien_declare_en_filtre_propose_ses_documents(self):
        plein = Plein.objects.order_by('pk').first()
        page = self.client.get('/e/pleins/', {'vehicule': plein.vehicule_id})
        self.assertEqual(compte(page), Plein.objects.filter(vehicule=plein.vehicule_id).count())
        saisie = colonne(page, 'vehicule')['saisie']
        self.assertEqual((saisie['nom'], saisie['type'], saisie['valeur']),
                         ('vehicule', 'choix', str(plein.vehicule_id)))
        self.assertIn((str(plein.vehicule_id), str(plein.vehicule)), saisie['options'])
        self.assertContains(page, f'<option value="{plein.vehicule_id}" selected>')
        avant_la_grille = page.content.decode().split('<table class="grille"')[0]
        self.assertIn('name="du"', avant_la_grille)
        self.assertNotIn('<select', avant_la_grille)                        # les trois filtres sont des colonnes

    def test_les_recherches_se_combinent(self):
        page = self.client.get('/e/fournisseurs/?q=FRN&type=FRAIS_GENERAUX&etranger=0&c_nom=a&c_actif=1&tri=-nom')
        attendus = list(REGISTRE['fournisseurs'].queryset_liste(page.wsgi_request).filter(
            Q(code__icontains='FRN') | Q(nom__icontains='FRN') | Q(localite__icontains='FRN'),
            type='FRAIS_GENERAUX', etranger=False, nom__icontains='a', actif=True)
            .order_by('-nom', 'code').values_list('pk', flat=True)[:50])
        self.assertTrue(len(attendus) > 1)
        self.assertEqual(cles(page), attendus)

    def test_la_recherche_reste_dans_le_perimetre_de_l_ecran(self):
        r, toutes = REGISTRE['notes-frais'], REGISTRE['notes-frais'].modele.objects.count()
        for utilisateur in User.objects.filter(is_superuser=False):
            requete = RequestFactory().get('/e/notes-frais/')
            requete.user = utilisateur
            if r.peut_voir(utilisateur) and 0 < r.queryset_liste(requete).count() < toutes:
                break
        else:
            self.fail('la démonstration n\'a pas d\'utilisateur au périmètre restreint sur les notes de frais')
        visibles = set(r.queryset_liste(requete).values_list('pk', flat=True))
        self.client.force_login(utilisateur)
        for recherche in ('c_numero=N', 'c_collaborateur=a', 'c_objet=e', 'tri=-numero', 'tri=collaborateur',
                          'c_numero=NDF&tri=-date'):
            page = self.client.get('/e/notes-frais/?' + recherche)
            self.assertEqual(page.status_code, 200, recherche)
            self.assertLessEqual(set(cles(page)), visibles, recherche)
        for recherche in ('c_numero=NDF', 'tri=-numero', 'tri=collaborateur'):
            self.assertEqual(set(cles(self.client.get('/e/notes-frais/?' + recherche))), visibles, recherche)


class Barre(Demo):
    def test_la_position_et_les_pages(self):
        Souche.objects.bulk_create(Souche(code=f'PAG-{i:02d}', libelle='Pagination') for i in range(1, 61))
        page = self.client.get('/e/souches/?q=PAG-&tri=code')
        self.assertContains(page, '<span>1 – 50 sur 60</span>')
        self.assertContains(page, 'href="?q=PAG-&amp;tri=code&amp;page=2" aria-label="Page suivante"')
        self.assertNotContains(page, 'aria-label="Page précédente"')
        self.assertNotContains(page, 'page=0')
        page = self.client.get('/e/souches/?q=PAG-&tri=code&page=2')
        self.assertContains(page, '<span>51 – 60 sur 60</span>')
        self.assertContains(page, 'href="?q=PAG-&amp;tri=code&amp;page=1" aria-label="Page précédente"')
        self.assertNotContains(page, 'aria-label="Page suivante"')
        self.assertNotContains(page, 'page=3')
        self.assertEqual(page.context['requete'], 'q=PAG-&tri=code')
        self.assertEqual([o.code for o in page.context['page_obj']], [f'PAG-{i:02d}' for i in range(51, 61)])
        page = self.client.get('/e/souches/?q=PAG-')
        self.assertContains(page, 'href="?q=PAG-&amp;page=2"')
        self.assertNotContains(self.client.get('/e/souches/?q=ZZT-'), 'page=2')
        self.assertContains(self.client.get('/e/souches/'), 'href="?page=2"')

    def test_une_liste_vide_le_dit(self):
        page = self.client.get('/e/souches/?q=introuvable')
        self.assertContains(page, f'<td colspan="{len(REGISTRE["souches"].colonnes)}" class="vide">Aucun élément.</td>')
        self.assertContains(page, '<span>0 élément</span>')
        self.assertNotContains(page, ' sur 0')
        self.assertNotContains(page, 'page=')

    def test_le_pied_compte_et_totalise(self):
        page = self.client.get('/e/pleins/')
        pied = page.content.decode().split('<div class="pied">')[1].split('</div>')[0]
        self.assertIn(f'<span>{Plein.objects.count()} éléments</span>', pied)
        (_, quantite), (libelle, montant) = page.context['totaux']
        self.assertEqual(libelle, libelle_colonne(Plein, 'montant'))
        self.assertIn(f'<span>{libelle} : <b>', pied)
        self.assertEqual(montant, sum(Plein.objects.values_list('montant', flat=True)))
        self.assertEqual(quantite, sum(Plein.objects.values_list('quantite', flat=True)))
        seul = self.client.get('/e/souches/?q=ZZT-A')
        self.assertContains(seul, '<span>1 élément</span>')
        self.assertContains(seul, '<span>1 – 1 sur 1</span>')

    def test_les_totaux_suivent_la_recherche_de_colonne(self):
        plein = Plein.objects.order_by('pk').first()
        page = self.client.get('/e/pleins/', {'c_numero': plein.numero})
        self.assertEqual((compte(page), page.context['totaux'][1][1]), (1, plein.montant))

    def test_nouveau_n_apparait_qu_a_qui_peut_creer(self):
        lien = '<a class="btn primaire" href="/e/commandes-achat/nouveau/">'
        self.assertContains(self.client.get('/e/commandes-achat/'), lien)
        self.client.force_login(User.objects.get(username='achats'))
        self.assertContains(self.client.get('/e/commandes-achat/'), lien)
        self.client.force_login(User.objects.get(username='compta'))           # lecteur de l'écran
        page = self.client.get('/e/commandes-achat/')
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, '/e/commandes-achat/nouveau/')
        self.assertNotContains(page, 'Nouveau<')

    def test_effacer_les_filtres_n_apparait_que_filtre(self):
        lien = '<a class="btn" href="/e/souches/">Effacer les filtres</a>'
        for requete in ('', '?tri=code', '?page=1', '?q=', '?c_libelle=', '?c_libelle=%20', '?inconnu=1'):
            page = self.client.get('/e/souches/' + requete)
            self.assertFalse(page.context['filtre_actif'], requete)
            self.assertNotContains(page, 'Effacer les filtres', msg_prefix=requete)
        for requete in ('?q=a', '?c_libelle=a', '?c_longueur=abc', '?c_active=1', '?q=a&page=2'):
            page = self.client.get('/e/souches/' + requete)
            self.assertTrue(page.context['filtre_actif'], requete)
            self.assertEqual(page.context['url_sans_filtre'], '/e/souches/')
            self.assertContains(page, lien, msg_prefix=requete)
        for requete in ('?type=FRAIS_GENERAUX', '?etranger=1'):
            self.assertTrue(self.client.get('/e/fournisseurs/' + requete).context['filtre_actif'], requete)
        self.assertTrue(self.client.get('/e/pleins/?du=2026-01-01').context['filtre_actif'])
        self.assertFalse(self.client.get('/e/pleins/?du=jamais').context['filtre_actif'])
        self.assertFalse(self.client.get('/e/souches/?du=2026-01-01').context['filtre_actif'])    # écran sans plage
        page = self.client.get('/e/souches/?q=a&tri=-code')
        self.assertEqual(page.context['url_sans_filtre'], '/e/souches/?tri=-code')
        self.assertContains(page, '<a class="btn" href="/e/souches/?tri=-code">Effacer les filtres</a>')

    def test_la_recherche_garde_le_tri(self):
        page = self.client.get('/e/souches/?tri=-code')
        self.assertContains(page, '<input type="hidden" form="grille" name="tri" value="-code">')
        self.assertContains(page, '<form id="grille" method="get"></form>')
        self.assertNotContains(self.client.get('/e/souches/'), 'name="tri"')
        self.assertNotContains(self.client.get('/e/souches/?tri=exemple'), 'name="tri"')

    def test_chaque_saisie_se_rattache_au_formulaire_de_la_grille(self):
        contenu = self.client.get('/e/pleins/?q=a&tri=date').content.decode()
        barre_et_grille = contenu.split('<form id="grille"')[1].split('<div class="pied">')[0]
        saisies = re.findall(r'<(?:input|select|button)\b[^>]*>', barre_et_grille)
        self.assertEqual(len(saisies), 14, saisies)       # recherche, tri, plage (2), 8 colonnes, Actualiser, Filtrer
        for saisie in saisies:
            self.assertIn(' form="grille"', saisie)
        self.assertIn('<input type="search" form="grille" name="q" value="a"', barre_et_grille)
        for nom in ('q', 'tri', 'du', 'au', 'statut', 'source', 'vehicule', 'c_numero', 'c_date', 'c_quantite',
                    'c_compteur', 'c_montant'):
            self.assertEqual(barre_et_grille.count(f'name="{nom}"'), 1, nom)
        self.assertIn('<button class="btn" form="grille">', barre_et_grille)
        self.assertNotIn('<form', barre_et_grille)

    def test_les_entetes_restent_des_libelles(self):
        page = self.client.get('/e/souches/')
        r = REGISTRE['souches']
        self.assertEqual(page.context['entetes'], [libelle_colonne(r.modele, c) for c in r.colonnes])
        self.assertEqual([c['libelle'] for c in page.context['colonnes']], page.context['entetes'])
        self.assertEqual([c['chemin'] for c in page.context['colonnes']], list(r.colonnes))
        self.assertEqual(page.context['vue'], 'grille')
        contenu = page.content.decode()
        self.assertEqual((contenu.count('<tbody>'), contenu.count('<tr class="recherche">')), (1, 1))
        self.assertEqual(contenu.count('<h1>'), 1)
        self.assertContains(page, '<h1>Souches de numérotation</h1>')

    def test_l_en_tete_d_un_nombre_s_aligne_sur_ses_valeurs(self):
        page = self.client.get('/e/souches/')
        self.assertContains(page, '<th class="num"><a href="?tri=longueur">Longueur du compteur</a></th>')
        self.assertContains(page, '<th><a href="?tri=libelle">Libellé</a></th>')
        self.assertEqual({c['chemin']: c['nombre'] for c in page.context['colonnes']}['longueur'], True)
        self.assertEqual({c['chemin']: c['nombre'] for c in page.context['colonnes']}['libelle'], False)
        triee = self.client.get('/e/souches/?tri=-longueur')
        self.assertContains(triee, '<th class="num" aria-sort="descending"><a href="?">Longueur du compteur</a></th>')

    def test_la_liste_ne_coute_pas_une_requete_de_plus(self):
        self.client.get('/e/commandes-achat/')
        with CaptureQueriesContext(connection) as nue:
            self.client.get('/e/commandes-achat/')
        with CaptureQueriesContext(connection) as cherchee:
            self.client.get('/e/commandes-achat/?tri=fournisseur&c_numero=C&c_fournisseur=a&c_demande=D')
        self.assertTrue(len(nue) > 1)
        self.assertLessEqual(len(cherchee), len(nue))


class TousLesEcrans(Demo):
    VALEURS = {'texte': 'a', 'lien': 'a', 'nombre': '1', 'date': '2026-01-01'}

    def requete(self, **parametres):
        requete = RequestFactory().get('/', parametres)
        requete.user = self.chef
        return requete

    def valeur(self, r, chemin):
        """Une valeur que la colonne comprend : son premier choix, ou un texte, un nombre, une date."""
        nature = grille.nature(r.modele, chemin)
        if nature == 'choix':
            return grille.options(grille.champ_de_colonne(r.modele, chemin))[0][0]
        return self.VALEURS[nature]

    def test_trier_et_chercher_chaque_colonne_de_chaque_ecran(self):
        tries = cherchees = 0
        for slug, r in REGISTRE.items():
            for chemin in r.colonnes:
                with self.subTest(ecran=slug, colonne=chemin):
                    nature = grille.nature(r.modele, chemin)
                    self.assertIn(nature, ('texte', 'choix', 'date', 'nombre', 'lien', None))
                    for sens in ('', '-'):
                        qs, tri = grille.trier(r, self.requete(tri=sens + chemin), r.queryset_liste(self.requete()))
                        list(qs[:3])
                        self.assertIn(tri, ('', sens + chemin))
                        tries += bool(tri)
                    if nature == 'choix':
                        valeurs = [v for v, _libelle in grille.options(grille.champ_de_colonne(r.modele, chemin))]
                        self.assertTrue(valeurs and '' not in valeurs and len(set(valeurs)) == len(valeurs), valeurs)
                    if nature and chemin not in r.filtres:
                        valeur = self.valeur(r, chemin)
                        qs, saisies = grille.rechercher(r, self.requete(**{'c_' + chemin: valeur}),
                                                        r.queryset_liste(self.requete()))
                        list(qs[:3])
                        self.assertEqual(saisies, {chemin: {'valeur': valeur, 'invalide': False}})
                        cherchees += 1
        self.assertGreater(tries, 1500)                    # plus de sept cent cinquante colonnes, dans les deux sens
        self.assertGreater(cherchees, 600)

    def test_chaque_ecran_s_affiche_trie_et_cherche(self):
        for slug, r in REGISTRE.items():
            with self.subTest(ecran=slug):
                colonnes = self.client.get(f'/e/{slug}/').context['colonnes']
                saisies = [c['saisie'] for c in colonnes if c['saisie']]
                parametres = {s['nom']: s['options'][0][0] if s['type'] == 'choix' else self.VALEURS[s['type']]
                              for s in saisies if s['type'] != 'choix' or s['options']}
                tri = next(('-' + c['chemin'] for c in reversed(colonnes) if c['url_tri']), '')
                page = self.client.get(f'/e/{slug}/', {**parametres, 'tri': tri})
                self.assertEqual(page.status_code, 200)
                self.assertEqual([c['saisie']['invalide'] for c in page.context['colonnes'] if c['saisie']],
                                 [False] * len(saisies))
                self.assertEqual(page.context['tri'], tri)
                self.assertTrue(page.context['filtre_actif'] or not parametres)
