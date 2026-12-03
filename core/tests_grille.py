"""La vue liste, à la manière d'Axelor : tri par en-tête, recherche sous chaque colonne, barre d'outils, pied.

Le tri et les recherches passent par le jeu d'objets de l'écran : ils ne montrent que ce que la liste montrait. Seules
les colonnes que l'écran déclare sont acceptées ; une valeur incomprise ne filtre pas, se signale, et ne casse rien.
"""
import csv
import io
import re
from datetime import date, datetime, time
from decimal import Decimal as D
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.db.models import Q
from django.db.models.lookups import Exact, IsNull
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.html import escape

from achats.models import CommandeAchat, DemandeAchat, Reception
from compta.models import LigneFacture
from core import grille
from core.crud import REGISTRE, libelle_colonne, valeur_cellule
from core.models import Article, Historique, Souche, Tiers
from core.templatetags.kode import cellule, lien
from immobilisations.models import Immobilisation
from parc.models import Plein
from planteurs.models import TicketPesee
from production.models import Colis, ControleReception

INVALIDE = 'class="invalide" aria-invalid="true"'
# plus de cinquante balises imbriquées : Django refuse de les retirer (SuspiciousOperation, la page répondrait 400)
PIEGE = '<' * 51 + 's>' * 51
SAISIE = r'<(?:input|select|button)\b[^>]*>'


def grille_racine():
    return Path(__file__).resolve().parent.parent


def colonne(page, chemin):
    return next(c for c in page.context['colonnes'] if c['chemin'] == chemin)


def cles(page):
    return [o.pk for o in page.context['page_obj']]


def compte(page):
    return page.context['page_obj'].paginator.count


def tableur(reponse):
    """(les octets, les lignes) d'un export, relues comme le ferait un tableur."""
    contenu = b''.join(reponse.streaming_content)
    return contenu, list(csv.reader(io.StringIO(contenu.decode('utf-8-sig'), newline=''), delimiter=';'))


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


class Codes(Demo):
    """Un code — numéro de document, référence : un mot à trait d'union, sans espace — ne se coupe pas."""

    def cellule(self, objet, chemin, lien=False):
        requete = RequestFactory().get('/')
        requete.user = self.chef
        return cellule({'request': requete}, objet, chemin, lien)

    def test_la_cellule_d_un_code_porte_la_classe_code(self):
        self.assertEqual(self.cellule(self.a, 'code'), '<td class="code">ZZT-A</td>')
        self.assertEqual(self.cellule(self.a, 'code', True),
                         f'<td class="code"><a href="/e/souches/{self.a.pk}/">ZZT-A</a></td>')

    def test_un_document_lie_designe_par_son_numero_ne_se_coupe_pas_non_plus(self):
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        commande = reception.commande
        self.assertRegex(str(commande), r'^\w+-\d{4}-\d+$')
        self.assertEqual(self.cellule(reception, 'commande'),
                         f'<td class="code"><a href="/e/commandes-achat/{commande.pk}/">{commande}</a></td>')

    def test_ce_qui_n_est_pas_un_code_garde_sa_classe(self):
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        fournisseur = valeur_cellule(reception, 'fournisseur')[0]
        self.assertIn(' ', str(fournisseur))                             # « FRN-0002 — CFAO Équipement » : il se coupe
        self.assertNotIn('class="code"', self.cellule(reception, 'fournisseur'))
        self.assertEqual(self.cellule(self.a, 'libelle'), '<td class="">Essai Zebre</td>')
        self.assertEqual(self.cellule(self.c, 'active'), '<td class="">Non</td>')      # un mot sans trait d'union
        self.assertRegex(self.cellule(reception, 'date'), r'^<td class="">\d\d/\d\d/\d{4}</td>$')
        self.assertTrue(self.cellule(reception, 'valeur').startswith('<td class="num">'))
        self.assertTrue(self.cellule(reception, 'statut').startswith('<td class=""><span class="badge'))

    def lien(self, objet, utilisateur=None):
        requete = RequestFactory().get('/')
        requete.user = utilisateur or self.chef
        return lien({'request': requete}, objet)

    def test_le_lien_vers_une_fiche_designee_par_son_code_ne_se_coupe_pas(self):
        # dans un tableau écrit à la main, « U01A-261202-000016-S02 » se coupait au trait d'union
        colis = Colis.objects.order_by('pk').first()
        self.assertRegex(str(colis), r'^\S+-\S+$')
        self.assertEqual(self.lien(colis), f'<span class="code"><a href="/e/colis/{colis.pk}/">{colis}</a></span>')
        ticket = TicketPesee.objects.order_by('pk').first()              # sa fiche ne s'ouvre pas à tout le monde
        self.assertRegex(str(ticket), r'^\S+-\S+$')
        self.assertEqual(self.lien(ticket, User.objects.create_user('sans-profil')),
                         f'<span class="code">{ticket}</span>')

    def test_le_lien_vers_une_fiche_designee_par_un_libelle_reste_tel_quel(self):
        fournisseur = Tiers.objects.get(code='FRN-0002')
        self.assertEqual(self.lien(fournisseur), f'<a href="/e/fournisseurs/{fournisseur.pk}/">{fournisseur}</a>')
        self.assertEqual(self.lien(None), '—')

    def test_un_renvoi_au_long_libelle_garde_sa_place(self):
        # « FRN-0002 — CFAO Équipement » : dans une colonne serrée, le libellé s'étirait sur quatre lignes
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        fournisseur = valeur_cellule(reception, 'fournisseur')[0]
        self.assertGreaterEqual(len(str(fournisseur)), 20)
        self.assertEqual(self.cellule(reception, 'fournisseur'),
                         f'<td class="renvoi"><a href="/e/fournisseurs/{fournisseur.pk}/">{fournisseur}</a></td>')

    def test_un_renvoi_sans_lien_garde_la_meme_place(self):
        # la fiche d'une catégorie d'immobilisations ne s'ouvre qu'à la comptabilité : sans elle, le libellé seul
        immobilisation = Immobilisation.objects.order_by('pk').first()
        self.assertGreaterEqual(len(str(immobilisation.categorie)), 20)
        self.assertEqual(self.cellule(immobilisation, 'categorie'),
                         f'<td class="renvoi"><a href="/e/categories-immobilisations/{immobilisation.categorie.pk}/">'
                         f'{immobilisation.categorie}</a></td>')
        requete = RequestFactory().get('/')
        requete.user = User.objects.create_user('sans-profil')
        self.assertEqual(cellule({'request': requete}, immobilisation, 'categorie'),
                         f'<td class="renvoi">{immobilisation.categorie}</td>')

    def test_un_renvoi_court_ou_un_long_texte_gardent_leur_classe(self):
        colis = Colis.objects.exclude(article=None).order_by('pk').first()
        self.assertLess(len(str(colis.article)), 20)                     # « TSR10 » tient déjà dans sa colonne
        self.assertEqual(self.cellule(colis, 'article'),
                         f'<td class=""><a href="/e/articles/{colis.article.pk}/">{colis.article}</a></td>')
        self.a.libelle = 'Un libellé de plus de vingt caractères'        # un texte n'est pas un renvoi
        self.assertEqual(self.cellule(self.a, 'libelle'), '<td class="">Un libellé de plus de vingt caractères</td>')

    def test_un_renvoi_de_vingt_caracteres_garde_deja_sa_place(self):
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        fournisseur = valeur_cellule(reception, 'fournisseur')[0]
        for longueur, classe in ((20, 'renvoi'), (19, '')):
            fournisseur.nom = (longueur - len(f'{fournisseur.code} — ')) * 'N'
            self.assertEqual(len(str(fournisseur)), longueur)
            self.assertEqual(self.cellule(reception, 'fournisseur'),
                             f'<td class="{classe}"><a href="/e/fournisseurs/{fournisseur.pk}/">{fournisseur}</a></td>')

    def test_dans_un_texte_un_numero_accompagne_reste_d_un_seul_tenant(self):
        # sur la fiche d'une facture, « CDA-2026-0001 / RCP-2026-0001 » se coupait au trait d'union dans sa colonne
        ligne = LigneFacture.objects.exclude(ligne_reception=None).order_by('pk').first()
        reception = ligne.ligne_reception.reception
        self.assertEqual(self.cellule(ligne, 'origine'),
                         f'<td class=""><span class="code">{reception.commande.numero}</span> / '
                         f'<span class="code">{reception.numero}</span></td>')
        self.a.libelle = "Prestation pour l'OT-2026-0011 — Presse à balles (2025-2026)"
        self.assertEqual(self.cellule(self.a, 'libelle'),
                         '<td class="">Prestation pour l&#x27;<span class="code">OT-2026-0011</span> — Presse à '
                         'balles (<span class="code">2025-2026</span>)</td>')
        self.a.libelle = 'Livraison du lot-2026-07 — pneus 315-80'             # un chiffre suffit, même en minuscules
        self.assertEqual(self.cellule(self.a, 'libelle'),
                         '<td class="">Livraison du <span class="code">lot-2026-07</span> — pneus '
                         '<span class="code">315-80</span></td>')
        self.a.libelle = 'PREST-GARAGE — Réparation de véhicule en garage'     # une référence sans chiffre
        self.assertEqual(self.cellule(self.a, 'libelle'),
                         '<td class=""><span class="code">PREST-GARAGE</span> — Réparation de véhicule en garage</td>')
        self.assertEqual(self.cellule(self.a, 'libelle', True),                # en première colonne : le lien
                         f'<td class=""><a href="/e/souches/{self.a.pk}/"><span class="code">PREST-GARAGE</span>'
                         ' — Réparation de véhicule en garage</a></td>')

    def test_un_mot_compose_se_coupe_comme_avant(self):
        for libelle in ('Camion Mercedes-Benz Actros 1840, sous contrat-cadre', 'Tournée - Bassin de Bonoua',
                        'Colis_A-1 et -2 ou 3-', 'Un reste à payer : -12', 'Fichier A-1_bis', 'Séries B-2- et C-'):
            self.a.libelle = libelle
            self.assertEqual(self.cellule(self.a, 'libelle'), f'<td class="">{libelle}</td>')

    def test_un_texte_hostile_reste_echappe_autour_de_ses_numeros(self):
        self.a.libelle = '<b>X-1</b> & <script>alert("A-2")</script> <span class="code">'
        self.assertEqual(self.cellule(self.a, 'libelle'),
                         '<td class="">&lt;b&gt;<span class="code">X-1</span>&lt;/b&gt; &amp; &lt;script&gt;'
                         'alert(&quot;<span class="code">A-2</span>&quot;)&lt;/script&gt; '
                         '&lt;span class=&quot;code&quot;&gt;</td>')

    def test_un_texte_qui_imite_trop_de_balises_reste_un_texte(self):
        self.a.libelle = PIEGE
        self.assertEqual(self.cellule(self.a, 'libelle'), f'<td class="">{escape(PIEGE)}</td>')
        self.assertEqual(self.cellule(self.a, 'libelle', True),
                         f'<td class=""><a href="/e/souches/{self.a.pk}/">{escape(PIEGE)}</a></td>')

    def test_un_texte_piege_ne_ferme_ni_la_liste_ni_la_fiche_ni_l_historique(self):
        """Quiconque écrit un champ de texte, ou motive un refus, ne ferme pas la page aux autres."""
        commande = Reception.objects.exclude(commande=None).order_by('pk').first().commande
        Tiers.objects.filter(pk=commande.fournisseur_id).update(localite=PIEGE)
        commande.lignes.update(precision=PIEGE)
        Historique.objects.create(utilisateur=self.chef, objet_type='Commande', objet_id=str(commande.pk),
                                  objet_repr=str(commande), action='Refus', detail=PIEGE)
        for adresse in (f'/e/fournisseurs/?q={commande.fournisseur.code}', f'/e/commandes-achat/{commande.pk}/',
                        '/e/historique/'):
            with self.subTest(adresse=adresse):
                self.assertContains(self.client.get(adresse), escape(PIEGE))

    def test_un_renvoi_garde_son_libelle_tel_quel(self):
        # son libellé a déjà sa place (classe « renvoi ») : « FRN-0002 — CFAO Équipement » reste un seul texte
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        self.assertNotIn('<span', self.cellule(reception, 'fournisseur'))

    def test_la_feuille_de_style_donne_sa_place_a_un_renvoi(self):
        feuille = (grille_racine() / 'core/static/kode.css').read_text(encoding='utf-8')
        self.assertIn('td.renvoi{min-width:10rem}', feuille)

    def test_un_statut_reste_un_statut_meme_ecrit_comme_un_code(self):
        self.a.statut = 'EN-COURS'                                       # un badge n'est jamais un code
        self.assertEqual(self.cellule(self.a, 'statut'),
                         '<td class=""><span class="badge neutre">EN-COURS</span></td>')

    def test_la_liste_et_les_volets_de_la_fiche_rendent_la_classe(self):
        page = self.client.get('/e/souches/?q=ZZT-')
        self.assertContains(page, f'<td class="code"><a href="/e/souches/{self.a.pk}/">ZZT-A</a></td>', html=False)
        reception = Reception.objects.exclude(commande=None).order_by('pk').first()
        fiche = self.client.get(f'/e/commandes-achat/{reception.commande_id}/')
        self.assertContains(fiche, f'<td class="code"><a href="/e/receptions/{reception.pk}/">{reception}</a></td>')

    def test_la_feuille_de_style_interdit_la_coupure_d_un_code(self):
        feuille = (grille_racine() / 'core/static/kode.css').read_text(encoding='utf-8')
        self.assertIn('td.code,span.code{white-space:nowrap}', feuille)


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

    def test_un_texte_laisse_vide_vient_en_dernier_dans_les_deux_sens(self):
        """Un texte laissé vide vaut '' dans la base, non NULL : à l'écran, c'est la même case vide."""
        Souche.objects.filter(pk=self.a.pk).update(prefixe='ZB')
        Souche.objects.filter(pk=self.c.pk).update(prefixe='ZA')
        self.assertEqual(self.souches('&tri=prefixe')[1], ['C', 'A', 'B'])
        self.assertEqual(self.souches('&tri=-prefixe')[1], ['A', 'C', 'B'])

    def test_un_choix_qui_nomme_sa_valeur_vide_se_trie_comme_les_autres(self):
        # « Année dans le numéro » : '' s'y lit « Non » — ce n'est pas une case vide
        self.assertEqual([o.annee for o in (self.a, self.b, self.c)], ['AAAA', 'AAAAMM', ''])
        self.assertEqual(self.souches('&tri=annee')[1], ['C', 'A', 'B'])
        self.assertEqual(self.souches('&tri=-annee')[1], ['B', 'A', 'C'])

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

    def test_une_colonne_atteinte_par_un_lien_se_trie(self):
        """Le contrôle à la réception montre le poids net de son ticket de pesée (« ticket__poids_net »)."""
        poids = sorted(ControleReception.objects.values_list('ticket__poids_net', flat=True))
        self.assertTrue(len(set(poids)) > 2, 'la démonstration les confond')
        for tri, attendus in (('ticket__poids_net', poids), ('-ticket__poids_net', poids[::-1])):
            page = self.client.get('/e/controles-reception/?tri=' + tri)
            self.assertEqual([o.ticket.poids_net for o in page.context['page_obj']], attendus, tri)
            self.assertEqual(page.context['tri'], tri)

    def test_seule_une_colonne_qui_peut_etre_vide_porte_le_terme_des_valeurs_nulles(self):
        """Une colonne toujours remplie se trie par elle seule : la base peut se servir de son index."""
        def termes(adresse):
            return self.client.get(adresse).context['page_obj'].paginator.object_list.query.order_by
        self.assertEqual(termes('/e/souches/?tri=code')[0], 'code')
        self.assertIsInstance(termes('/e/demandes-achat/?tri=date_besoin')[0], IsNull)
        self.assertEqual(termes('/e/souches/?tri=libelle')[0], 'libelle')          # un texte obligatoire non plus
        self.assertEqual(termes('/e/souches/?tri=annee')[0], 'annee')              # ni un choix qui nomme son vide
        self.assertIsInstance(termes('/e/souches/?tri=prefixe')[0], Exact)

    def test_un_tri_finit_toujours_par_la_cle(self):
        """Des lignes que ni la colonne ni l'ordre de l'écran ne départagent gardent leur place de page en page."""
        for adresse in ('/e/souches/?tri=libelle', '/e/demandes-achat/?tri=-date_besoin',
                        '/e/historique/?tri=utilisateur'):
            termes = self.client.get(adresse).context['page_obj'].paginator.object_list.query.order_by
            self.assertEqual(termes[-1], 'pk', adresse)


class Colonnes(SimpleTestCase):
    """Ce que la grille tient pour un champ de la base : lui seul se trie et se cherche."""

    def test_seul_un_lien_porte_par_le_document_mene_a_un_champ(self):
        """Du contrôle à la réception au ticket : un lien à valeur unique, que le contrôle porte. Ses contaminants
        (plusieurs valeurs) et, vu du ticket, son contrôle (lien inverse) ne mènent à rien : colonnes calculées."""
        self.assertEqual(grille.champ_de_colonne(ControleReception, 'ticket__poids_net'),
                         TicketPesee._meta.get_field('poids_net'))
        self.assertIsNone(grille.champ_de_colonne(ControleReception, 'contaminants__poids'))
        self.assertIsNone(grille.champ_de_colonne(TicketPesee, 'controle_reception__observations'))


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
                               ('999999999999999', [('exact', D(999999999999999))]),
                               (59 * '0' + '7', [('exact', D(7))])):        # soixante caractères : la limite
            self.assertEqual(grille.comparaison(texte), attendu, texte)

    def test_une_saisie_incomprise_ne_se_lit_pas(self):
        for texte in ('', ' ', 'abc', '>', '>=', '5..', '..5', '..', '1..2..3', '1...5', '1e5', 'nan', 'inf', '-inf',
                      'Infinity', '1.2.3', '1,2,3', '>>5', '=>5', '5>', '+', '+5', '-', '--5', '0x10', '5\x00', '１２',
                      '٣', '1000000000000000', '-1000000000000000', '99999999999999999999999',
                      '1..1000000000000000', '0,' + '1' * 100, '5' * 5000, 60 * '0' + '7'):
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
                                (f'<{fin}', {'montant__lt': seuil}), (f'<={fin}', {'montant__lt': seuil}),
                                (f'<{seuil + D("0.01")}', {'montant__lte': seuil})):     # au centime près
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

    def test_une_colonne_atteinte_par_un_lien_se_cherche(self):
        poids = sorted(ControleReception.objects.values_list('ticket__poids_net', flat=True))
        seuil = poids[len(poids) // 2]
        page = self.client.get('/e/controles-reception/', {'c_ticket__poids_net': f'>={seuil}'})
        self.assertEqual(sorted(o.ticket.poids_net for o in page.context['page_obj']), [p for p in poids if p >= seuil])
        self.assertTrue(0 < compte(page) < len(poids))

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

    def test_un_lien_declare_en_filtre_ne_propose_que_les_documents_permis(self):
        """La grille des grades ne porte que sur des produits finis : son filtre ne propose qu'eux."""
        finis = Article.objects.filter(categorie='PF')
        self.assertTrue(0 < finis.count() < Article.objects.count())
        filtre = next(f for f in self.client.get('/e/grille-grades/').context['filtres'] if f['nom'] == 'article')
        self.assertEqual(filtre['options'], [(str(a.pk), str(a)) for a in finis])

    def test_un_filtre_par_lien_propose_au_plus_trois_cents_documents(self):
        Article.objects.bulk_create(Article(code=f'ZZ-{n:03d}', designation=f'Grade d\'essai {n}', categorie='PF')
                                    for n in range(320))
        filtre = next(f for f in self.client.get('/e/grille-grades/').context['filtres'] if f['nom'] == 'article')
        self.assertEqual(len(filtre['options']), 300)

    def test_sans_recherche_la_liste_ne_pose_aucun_critere(self):
        """Une liste ouverte sans rien chercher lit sa table telle quelle : ni recherche vide, ni jointure."""
        self.assertFalse(self.client.get('/e/souches/').context['page_obj'].paginator.object_list.query.where)
        self.assertTrue(self.client.get('/e/souches/?q=ZZT').context['page_obj'].paginator.object_list.query.where)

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
        # le menu « Filtres » porte son propre formulaire, « Enregistrer la recherche » : on le met à part
        avant, menu = barre_et_grille.split('<details class="deroulant filtres-enregistres"')
        menu, apres = menu.split('</details>', 1)
        barre_et_grille = avant + apres
        saisies = re.findall(SAISIE, barre_et_grille)
        self.assertEqual(len(saisies), 14, saisies)       # recherche, tri, plage (2), 8 colonnes, Actualiser, Filtrer
        for saisie in saisies:
            self.assertIn(' form="grille"', saisie)
        self.assertIn('<input type="search" form="grille" name="q" value="a"', barre_et_grille)
        for nom in ('q', 'tri', 'du', 'au', 'statut', 'source', 'vehicule', 'c_numero', 'c_date', 'c_quantite',
                    'c_compteur', 'c_montant'):
            self.assertEqual(barre_et_grille.count(f'name="{nom}"'), 1, nom)
        self.assertIn('<button class="btn" form="grille">', barre_et_grille)
        self.assertNotIn('<form', barre_et_grille)

    def test_les_saisies_du_menu_des_filtres_n_appartiennent_qu_a_son_formulaire(self):
        contenu = self.client.get('/e/pleins/?q=a&tri=date').content.decode()
        menu = contenu.split('<details class="deroulant filtres-enregistres"')[1].split('</details>')[0]
        self.assertEqual(menu.count('<form'), 1)
        avant, formulaire = menu.split('<form method="post" action="/interface/filtres/pleins/enregistrer/">')
        formulaire, apres = formulaire.split('</form>')
        self.assertEqual(re.findall(SAISIE, avant + apres), [])
        saisies = re.findall(SAISIE, formulaire)
        self.assertEqual([re.search(r' name="(\w+)"', saisie).group(1) for saisie in saisies if ' name=' in saisie],
                         ['csrfmiddlewaretoken', 'requete', 'nom', 'partage'])
        self.assertEqual([saisie for saisie in saisies if ' name=' not in saisie], ['<button>'])
        for saisie in saisies:
            self.assertNotIn(' form=', saisie)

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


class Cartes(Demo):
    GRILLE = '<a class="btn icone{}" href="{}" aria-label="Vue en grille" title="Vue en grille"{}>'
    CARTES = '<a class="btn icone{}" href="{}" aria-label="Vue en cartes" title="Vue en cartes"{}>'
    COURANTE = (' actif', ' aria-current="true"')

    def test_la_vue_en_cartes(self):
        r = REGISTRE['commandes-achat']
        page = self.client.get('/e/commandes-achat/?vue=cartes')
        self.assertEqual((page.status_code, page.context['vue']), (200, 'cartes'))
        contenu = page.content.decode()
        self.assertEqual(contenu.count('<div class="cartes">'), 1)
        for absent in ('<table class="grille"', '<tr class="recherche">', '<tbody>'):
            self.assertNotIn(absent, contenu)
        self.assertEqual(contenu.count('<article class="vignette">'), compte(page))
        self.assertGreater(compte(page), 3)
        for cmd in page.context['page_obj']:
            # la première colonne en titre et en lien vers la fiche, puis le statut en pastille
            self.assertIn(f'<article class="vignette"><header><h2><a href="{r.url(cmd)}">{cmd.numero}</a></h2>'
                          f'<span class="badge ', contenu)
        # les autres colonnes en « libellé : valeur » ; ni le titre ni le statut ne sont répétés
        libelles = [c['libelle'] for c in page.context['colonnes']]
        self.assertEqual((libelles[0], libelles[-1]), ('Numéro', 'Statut'))
        for libelle in libelles[1:-1]:
            self.assertEqual(contenu.count(f'<dt>{escape(libelle)}</dt>'), compte(page), libelle)
        for libelle in ('Numéro', 'Statut'):
            self.assertNotIn(f'<dt>{libelle}</dt>', contenu)
        cmd = page.context['page_obj'][0]
        self.assertIn(f'<div><dt>Date</dt><dd>{cmd.date:%d/%m/%Y}</dd></div>', contenu)
        # le compte, les totaux et la barre restent ceux de la grille
        self.assertContains(page, f'<span>{compte(page)} éléments</span>')
        self.assertEqual(cles(page), cles(self.client.get('/e/commandes-achat/')))

    def test_un_ecran_sans_statut_et_une_liste_vide(self):
        page = self.client.get('/e/souches/?vue=cartes&q=ZZT-A')
        self.assertContains(page, f'<article class="vignette"><header><h2><a href="/e/souches/{self.a.pk}/">ZZT-A</a>'
                                  '</h2></header>')
        self.assertContains(page, '<div><dt>Libellé</dt><dd>Essai Zebre</dd></div>')
        self.assertContains(page, '<div><dt>Préfixe</dt><dd>—</dd></div>')
        vide = self.client.get('/e/souches/?vue=cartes&q=introuvable')
        self.assertContains(vide, '<div class="cartes"><p class="vide">Aucun élément.</p></div>')
        self.assertNotContains(vide, '<article')

    def test_un_statut_en_premiere_colonne_reste_le_titre_de_la_carte(self):
        """Le titre d'une carte n'est pas repris en pastille : il ne s'y lirait que deux fois."""
        statut, date_ = {'chemin': 'statut'}, {'chemin': 'date'}
        self.assertEqual(grille.carte([statut, date_]), {'titre': 'statut', 'statut': None, 'details': [date_]})
        self.assertEqual(grille.carte([date_, statut]), {'titre': 'date', 'statut': 'statut', 'details': []})

    def test_la_bascule_et_les_pages_gardent_la_vue(self):
        Souche.objects.bulk_create(Souche(code=f'PAG-{i:02d}', libelle='Pagination') for i in range(1, 61))
        en_grille = self.client.get('/e/souches/?q=PAG-&tri=code&page=2')
        self.assertContains(en_grille, self.GRILLE.format(self.COURANTE[0], '?q=PAG-&amp;tri=code', self.COURANTE[1]))
        self.assertContains(en_grille, self.CARTES.format('', '?q=PAG-&amp;tri=code&amp;vue=cartes', ''))
        self.assertNotContains(en_grille, 'name="vue"')
        en_cartes = self.client.get('/e/souches/?vue=cartes&q=PAG-&tri=code')
        self.assertContains(en_cartes, self.GRILLE.format('', '?q=PAG-&amp;tri=code', ''))
        self.assertContains(en_cartes, self.CARTES.format(self.COURANTE[0], '?q=PAG-&amp;tri=code&amp;vue=cartes',
                                                          self.COURANTE[1]))
        self.assertEqual(en_cartes.context['requete'], 'vue=cartes&q=PAG-&tri=code')
        self.assertContains(en_cartes,
                            'href="?vue=cartes&amp;q=PAG-&amp;tri=code&amp;page=2" aria-label="Page suivante"')
        self.assertEqual(len(en_cartes.context['page_obj']), 50)
        suite = self.client.get('/e/souches/?vue=cartes&q=PAG-&tri=code&page=2')
        self.assertEqual((suite.context['vue'], [o.code for o in suite.context['page_obj']]),
                         ('cartes', [f'PAG-{i:02d}' for i in range(51, 61)]))
        # la recherche globale garde la vue et le tri : ce sont des champs cachés du formulaire
        self.assertContains(en_cartes, '<input type="hidden" form="grille" name="tri" value="code">')
        self.assertContains(en_cartes, '<input type="hidden" form="grille" name="vue" value="cartes">')
        # sans autre paramètre
        self.assertContains(self.client.get('/e/souches/'), self.CARTES.format('', '?vue=cartes', ''))
        self.assertContains(self.client.get('/e/souches/?vue=cartes'), self.GRILLE.format('', '?', ''))

    def test_une_vue_inconnue_revient_a_la_grille(self):
        for vue in ('kanban', 'CARTES', '', 'grille', 'cartes ', 'cartes\x00'):
            page = self.client.get('/e/souches/', {'vue': vue, 'q': 'ZZT-'})
            self.assertEqual((page.status_code, page.context['vue']), (200, 'grille'), repr(vue))
            self.assertContains(page, '<table class="grille"')
            self.assertEqual(page.context['requete'], 'q=ZZT-', repr(vue))     # elle ne suit pas dans les liens
            self.assertNotContains(page, 'name="vue"')
        deux = self.client.get('/e/souches/?vue=cartes&vue=grille')            # la dernière valeur compte
        self.assertEqual((deux.context['vue'], deux.context['requete']), ('grille', ''))

    def test_en_cartes_les_filtres_declares_passent_tous_dans_la_bande(self):
        en_grille = self.client.get('/e/fournisseurs/?type=FRAIS_GENERAUX&c_nom=a')
        page = self.client.get('/e/fournisseurs/?vue=cartes&type=FRAIS_GENERAUX&c_nom=a')
        self.assertEqual(cles(page), cles(en_grille))
        self.assertTrue(cles(page))
        bande = page.content.decode().split('<div class="filtres">')[1].split('<div class="cartes">')[0]
        # « type » est une colonne : en grille il se range sous son en-tête ; sans colonnes, il rejoint la bande
        for nom in ('type', 'etranger'):
            self.assertIn(f'<select form="grille" name="{nom}"', bande)
        self.assertIn('<option value="FRAIS_GENERAUX" selected>', bande)
        # la recherche de colonne posée en grille reste appliquée et suit la recherche suivante
        self.assertContains(page, '<input type="hidden" form="grille" name="c_nom" value="a">')
        self.assertNotContains(page, 'name="c_code"')
        self.assertNotContains(en_grille, '<input type="hidden" form="grille" name="c_nom"')
        # « Effacer les filtres » garde la vue
        self.assertTrue(page.context['filtre_actif'])
        self.assertContains(page, '<a class="btn" href="/e/fournisseurs/?vue=cartes">Effacer les filtres</a>')
        triee = self.client.get('/e/fournisseurs/?vue=cartes&tri=-code&c_nom=a')
        self.assertEqual(triee.context['url_sans_filtre'], '/e/fournisseurs/?tri=-code&vue=cartes')

    def test_une_recherche_de_colonne_incomprise_suit_sans_filtrer(self):
        page = self.client.get('/e/souches/?vue=cartes&q=ZZT-&c_longueur=abc')
        self.assertEqual((page.status_code, compte(page), page.context['filtre_actif']), (200, 3, True))
        self.assertContains(page, '<input type="hidden" form="grille" name="c_longueur" value="abc">')

    def test_les_cartes_ne_coutent_pas_une_requete_de_plus(self):
        self.client.get('/e/commandes-achat/')
        with CaptureQueriesContext(connection) as en_grille:
            self.client.get('/e/commandes-achat/')
        with CaptureQueriesContext(connection) as en_cartes:
            self.client.get('/e/commandes-achat/?vue=cartes')
        self.assertEqual(len(en_cartes), len(en_grille))

    PUCE = '<a class="puce{}" href="{}" title="{}">{} : {}<i class="ic ic-croix" aria-hidden="true"></i></a>'

    def test_une_recherche_de_colonne_se_voit_en_cartes(self):
        # une carte n'a pas de ligne de saisie : chaque recherche posée en grille s'affiche en puce, qui la retire
        requete = 'vue=cartes&c_libelle=essai&c_raz=ANNUELLE&c_active=1&c_longueur=abc&tri=code'

        def sans(nom):
            return '?' + '&'.join(p for p in requete.split('&') if not p.startswith(nom + '='))

        page = self.client.get('/e/souches/?' + requete)
        self.assertEqual(page.context['recherches'], [
            {'libelle': 'Libellé', 'valeur': 'essai', 'invalide': False, 'url': sans('c_libelle')},
            {'libelle': 'Longueur du compteur', 'valeur': 'abc', 'invalide': True, 'url': sans('c_longueur')},
            {'libelle': 'Remise à zéro', 'valeur': 'Chaque année', 'invalide': False, 'url': sans('c_raz')},
            {'libelle': 'Active', 'valeur': 'Oui', 'invalide': False, 'url': sans('c_active')}])
        contenu = page.content.decode()
        bandeau = contenu[contenu.index('<div class="filtres">'):contenu.index('<div class="cartes">')]
        self.assertEqual(bandeau.count('class="puce'), 4)
        self.assertIn(self.PUCE.format('', sans('c_libelle').replace('&', '&amp;'), 'Retirer ce filtre',
                                       'Libellé', 'essai'), bandeau)
        self.assertIn(self.PUCE.format('', sans('c_raz').replace('&', '&amp;'), 'Retirer ce filtre',
                                       'Remise à zéro', 'Chaque année'), bandeau)
        self.assertIn(self.PUCE.format(' invalide', sans('c_longueur').replace('&', '&amp;'),
                                       'Valeur incomprise : retirer ce filtre', 'Longueur du compteur', 'abc'), bandeau)
        # ni plage ni filtre déclaré sur cet écran : rien à valider, pas de bouton
        self.assertNotIn('Filtrer</button>', bandeau)
        # retirer une puce garde les autres, le tri et la vue
        suite = self.client.get('/e/souches/' + sans('c_libelle'))
        self.assertEqual((suite.context['vue'], suite.context['tri']), ('cartes', 'code'))
        self.assertEqual([x['libelle'] for x in suite.context['recherches']],
                         ['Longueur du compteur', 'Remise à zéro', 'Active'])

    def test_une_puce_montre_la_valeur_comme_elle_se_lit(self):
        page = self.client.get('/e/commandes-achat/?vue=cartes&c_date=2026-03-02&c_fournisseur=%3Cb%3Ex')
        self.assertEqual([(x['libelle'], x['valeur'], x['invalide']) for x in page.context['recherches']],
                         [('Date', '02/03/2026', False), ('Fournisseur', '<b>x', False)])
        contenu = page.content.decode()
        self.assertIn('Fournisseur : &lt;b&gt;x<i class="ic ic-croix"', contenu)
        self.assertNotIn('<b>x', contenu)
        # avec un filtre déclaré, le bouton « Filtrer » reste, avant les puces
        bandeau = contenu[contenu.index('<div class="filtres">'):contenu.index('<div class="cartes">')]
        self.assertLess(bandeau.index('Filtrer</button>'), bandeau.index('class="puce'))
        for saisie, lue in (('2026-02-30', '2026-02-30'), ('hier', 'hier')):          # incomprise : telle que saisie
            page = self.client.get('/e/commandes-achat/', {'vue': 'cartes', 'c_date': saisie})
            self.assertEqual([(x['valeur'], x['invalide']) for x in page.context['recherches']], [(lue, True)])
        page = self.client.get('/e/souches/?vue=cartes&c_raz=PARFOIS&c_active=0')
        self.assertEqual([(x['valeur'], x['invalide']) for x in page.context['recherches']],
                         [('PARFOIS', True), ('Non', False)])
        page = self.client.get('/e/souches/?vue=cartes&c_raz=JAMAIS')
        self.assertEqual([(x['valeur'], x['invalide']) for x in page.context['recherches']], [('Jamais', False)])

    def test_en_grille_la_saisie_est_sous_la_colonne_sans_puce(self):
        page = self.client.get('/e/souches/?c_libelle=essai&c_raz=ANNUELLE')
        self.assertEqual(page.context['recherches'], [])
        self.assertNotIn('class="puce', page.content.decode())
        # en cartes, un filtre déclaré reste une liste déroulante du bandeau : pas de puce en double
        page = self.client.get('/e/fournisseurs/?vue=cartes&type=FRAIS_GENERAUX')
        self.assertEqual(page.context['recherches'], [])
        self.assertNotIn('class="puce', page.content.decode())
        # sans recherche ni filtre : pas de bandeau du tout
        self.assertNotIn('<div class="filtres">', self.client.get('/e/souches/?vue=cartes').content.decode())


class Export(Demo):
    def lignes(self, adresse):
        reponse = self.client.get(adresse)
        self.assertEqual(reponse.status_code, 200, adresse)
        return (reponse, *tableur(reponse))

    def test_l_export_reprend_la_selection_filtree_et_triee(self):
        reponse, contenu, lignes = self.lignes('/e/souches/?q=ZZT-&c_libelle=essai&tri=-code&export=csv')
        self.assertEqual(reponse['Content-Type'], 'text/csv; charset=utf-8')
        self.assertEqual(reponse['Content-Disposition'],
                         f'attachment; filename="souches-{date.today():%Y%m%d}.csv"')
        self.assertTrue(contenu.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(contenu.count(b'\xef\xbb\xbf'), 1)
        self.assertEqual(lignes[0], ['Code souche', 'Libellé', 'Préfixe', 'Année dans le numéro',
                                     'Longueur du compteur', 'Prochain numéro', 'Remise à zéro',
                                     'Prochain numéro attribué', 'Active'])
        self.assertEqual(lignes[0], self.client.get('/e/souches/').context['entetes'])
        self.assertEqual([l[0] for l in lignes[1:]], ['ZZT-C', 'ZZT-B', 'ZZT-A'])
        # une ligne entière : libellé des choix, « Oui » / « Non », nombres nus, colonne calculée
        calculee = str(valeur_cellule(self.c, REGISTRE['souches'].colonnes[7])[1])
        self.assertEqual(lignes[1], ['ZZT-C', 'Essai Milieu', '', 'Non', '7', '20', 'Jamais', calculee, 'Non'])
        self.assertEqual(lignes[3][3:7], ['Année (AAAA)', '3', '30', 'Chaque année'])
        self.assertTrue(calculee)
        # une recherche qui ne trouve rien : l'en-tête seul
        self.assertEqual(len(self.lignes('/e/souches/?q=introuvable&export=csv')[2]), 1)

    def test_l_export_ne_pagine_pas(self):
        Souche.objects.bulk_create(Souche(code=f'PAG-{i:02d}', libelle='Pagination') for i in range(1, 61))
        _reponse, _contenu, lignes = self.lignes('/e/souches/?q=PAG-&tri=code&page=2&export=csv')
        self.assertEqual(len(lignes), 61)
        self.assertEqual([l[0] for l in lignes[1:]], [f'PAG-{i:02d}' for i in range(1, 61)])

    def test_l_export_s_ecrit_par_lots(self):
        # un envoi pour l'en-tête, puis un par lot de lignes : ni un par ligne, ni tout le fichier en mémoire
        Souche.objects.bulk_create(Souche(code=f'ZZL-{i:02d}', libelle='Lots') for i in range(1, 61))
        for nombre, envois in ((60, 10), (14, 3), (8, 3), (7, 2), (1, 2), (0, 1)):
            Souche.objects.filter(code__startswith='ZZL-', code__gt=f'ZZL-{nombre:02d}').delete()
            with mock.patch.object(grille, 'LOT_D_EXPORT', 7):
                reponse = self.client.get('/e/souches/?q=ZZL-&tri=code&export=csv')
                ecrits = [envoi.decode() for envoi in reponse.streaming_content]
            self.assertEqual(len(ecrits), envois, nombre)
            self.assertTrue(all(ecrits), nombre)
            lignes = list(csv.reader(io.StringIO(''.join(ecrits).lstrip('\ufeff'), newline=''), delimiter=';'))
            self.assertEqual([l[0] for l in lignes[1:]], [f'ZZL-{i:02d}' for i in range(1, nombre + 1)])

    def test_l_export_ne_fait_pas_une_requete_par_ligne(self):
        self.lignes('/e/commandes-achat/?export=csv')
        with CaptureQueriesContext(connection) as avant:
            self.lignes('/e/commandes-achat/?export=csv')
        modele = CommandeAchat
        for cmd in list(modele.objects.all()):
            cmd.pk, cmd.numero = None, f'{cmd.numero}-B'
            cmd.save()
        with CaptureQueriesContext(connection) as apres:
            _reponse, _contenu, lignes = self.lignes('/e/commandes-achat/?export=csv')
        self.assertEqual(len(lignes) - 1, modele.objects.count())
        self.assertEqual(len(apres), len(avant))

    def test_les_valeurs_s_ecrivent_pour_un_tableur(self):
        for valeur, attendu in (
                (None, ''), ('', ''), (True, 'Oui'), (False, 'Non'),
                (D('1200.50'), '1200,50'), (1200000, '1200000'), (D('-5'), '-5'), (-5, '-5'), (D('1E+3'), '1000'),
                (D('0.0335'), '0,0335'), (0, '0'), (0.1, '0,1'), (-2.5, '-2,5'), (1e16, '10000000000000000'),
                (date(2026, 3, 2), '02/03/2026'), (datetime(2026, 3, 2, 14, 5), '02/03/2026 14:05'),
                (time(7, 30), '07:30'), ('Chaque année', 'Chaque année'), (self.a, str(self.a)),
                ('Texte simple', 'Texte simple'), ("'déjà", "'déjà")):
            self.assertEqual(grille.valeur_d_export(valeur), attendu, repr(valeur))
        instant = timezone.make_aware(datetime(2026, 3, 2, 23, 59))
        self.assertEqual(grille.valeur_d_export(instant), '02/03/2026 23:59')

    def test_un_texte_qui_commence_comme_une_formule_est_neutralise(self):
        for texte in ('=1+1', '+33 1', '-5', '@a', '\t=1', '\r=1', '=', '-'):
            self.assertEqual(grille.valeur_d_export(texte), "'" + texte, repr(texte))
        for texte in ('a=1', ' =1', '1-2', 'x@y'):                     # un signe ailleurs qu'en tête ne compte pas
            self.assertEqual(grille.valeur_d_export(texte), texte)
        # dans le fichier : le libellé d'une souche, et le document lié d'un plein
        Souche.objects.filter(pk=self.a.pk).update(libelle='=SOMME(A1:A9)')
        self.assertEqual(self.lignes('/e/souches/?q=ZZT-A&export=csv')[2][1][1], "'=SOMME(A1:A9)")
        plein = Plein.objects.select_related('vehicule').first()
        type(plein.vehicule).objects.filter(pk=plein.vehicule_id).update(immatriculation='@4521')
        colonne_vehicule = list(REGISTRE['pleins'].colonnes).index('vehicule')
        lignes = self.lignes(f'/e/pleins/?c_numero={plein.numero}&export=csv')[2]
        self.assertEqual(len(lignes), 2)
        self.assertTrue(lignes[1][colonne_vehicule].startswith("'@4521"), lignes[1])

    def test_un_point_virgule_un_guillemet_un_retour_a_la_ligne(self):
        libelle = 'Un ; point-virgule, un "guillemet"\net une autre ligne\r\nencore'
        Souche.objects.filter(pk=self.a.pk).update(libelle=libelle)
        _reponse, contenu, lignes = self.lignes('/e/souches/?q=ZZT-&tri=code&export=csv')
        self.assertEqual([l[1] for l in lignes[1:]], [libelle, 'Essai Alpha', 'Essai Milieu'])
        self.assertEqual({len(l) for l in lignes}, {9})
        self.assertTrue(contenu.endswith(b'\r\n'))

    def test_un_nombre_une_date_un_horodatage_un_document_lie(self):
        plein = Plein.objects.select_related('vehicule').order_by('pk').first()
        Plein.objects.filter(pk=plein.pk).update(montant=D('1234567.50'))
        colonnes = list(REGISTRE['pleins'].colonnes)
        ligne = self.lignes(f'/e/pleins/?c_numero={plein.numero}&export=csv')[2][1]
        valeurs = dict(zip(colonnes, ligne))
        self.assertEqual(valeurs['montant'], '1234567,50')
        self.assertEqual(valeurs['date'], f'{plein.date:%d/%m/%Y}')
        self.assertEqual(valeurs['vehicule'], str(plein.vehicule))
        self.assertEqual(valeurs['statut'], plein.get_statut_display())
        trace = Historique.objects.order_by('-pk').first()
        colonnes = list(REGISTRE['historique'].colonnes)
        lignes = self.lignes('/e/historique/?export=csv')[2]
        self.assertEqual(len(lignes) - 1, Historique.objects.count())
        horodatages = {l[colonnes.index('date')] for l in lignes[1:]}
        self.assertIn(f'{timezone.localtime(trace.date):%d/%m/%Y %H:%M}', horodatages)

    def test_un_horodatage_s_exporte_a_l_heure_de_la_societe(self):
        """L'export écrit l'heure que la liste affiche, non l'heure universelle où la base la garde."""
        instant = datetime(2026, 3, 1, 22, 30, tzinfo=ZoneInfo('UTC'))
        with timezone.override('Asia/Tokyo'):                                # neuf heures d'avance
            self.assertEqual(grille.valeur_d_export(instant), '02/03/2026 07:30')
        self.assertEqual(grille.valeur_d_export(datetime(2026, 3, 1, 22, 30)), '01/03/2026 22:30')

    def test_exporter_est_propose_avec_la_selection(self):
        bouton = '<a class="btn" href="{}"><i class="ic ic-exporter" aria-hidden="true"></i>Exporter</a>'
        page = self.client.get('/e/souches/?c_libelle=essai&tri=-code&page=1&q=')
        self.assertContains(page, bouton.format('?c_libelle=essai&amp;tri=-code&amp;export=csv'))
        self.assertContains(self.client.get('/e/souches/'), bouton.format('?export=csv'))
        self.assertContains(self.client.get('/e/souches/?vue=cartes'), bouton.format('?vue=cartes&amp;export=csv'))

    def test_un_export_inconnu_affiche_la_liste(self):
        for valeur in ('xls', 'CSV', '', 'csv ', 'csv\x00'):
            page = self.client.get('/e/souches/', {'export': valeur, 'q': 'ZZT-'})
            self.assertEqual(page.status_code, 200, repr(valeur))
            self.assertContains(page, '<table class="grille"')
            self.assertEqual(page.context['requete'], 'q=ZZT-', repr(valeur))

    def test_l_export_exige_le_droit_de_voir_l_ecran(self):
        sans_profil = User.objects.create_user('sans-profil', password='x')
        fermes = [slug for slug, r in REGISTRE.items() if not r.peut_voir(sans_profil)]
        self.assertGreater(len(fermes), 50)
        self.client.force_login(sans_profil)
        for slug in fermes[:5]:
            for adresse in (f'/e/{slug}/', f'/e/{slug}/?export=csv', f'/e/{slug}/?vue=cartes'):
                self.assertEqual(self.client.get(adresse).status_code, 403, adresse)
        self.client.logout()
        anonyme = self.client.get('/e/souches/?export=csv')
        self.assertEqual(anonyme.status_code, 302)
        self.assertIn('/connexion/', anonyme['Location'])

    def test_l_export_reste_dans_le_perimetre_de_l_ecran(self):
        r, toutes = REGISTRE['notes-frais'], REGISTRE['notes-frais'].modele.objects.count()
        for utilisateur in User.objects.filter(is_superuser=False):
            requete = RequestFactory().get('/e/notes-frais/')
            requete.user = utilisateur
            if r.peut_voir(utilisateur) and 0 < r.queryset_liste(requete).count() < toutes:
                break
        else:
            self.fail('la démonstration n\'a pas d\'utilisateur au périmètre restreint sur les notes de frais')
        visibles = sorted(r.queryset_liste(requete).values_list('numero', flat=True))
        self.client.force_login(utilisateur)
        for recherche in ('export=csv', 'export=csv&tri=-numero', 'export=csv&c_numero=N', 'export=csv&vue=cartes'):
            lignes = self.lignes('/e/notes-frais/?' + recherche)[2]
            self.assertEqual(sorted(l[0] for l in lignes[1:]), visibles, recherche)
        self.assertLess(len(visibles), toutes)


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

    def test_un_texte_piege_s_affiche_dans_chaque_colonne_de_texte(self):
        """Le pendant, pour l'affichage, de la recherche hostile : aucune cellule ne lève, quel que soit le texte."""
        contexte, rendues = {'request': self.requete()}, 0

        def rendre(objet, colonnes):
            textes = [c for c in colonnes if '__' not in c and grille.nature(type(objet), c) == 'texte']
            for chemin in textes:
                setattr(objet, chemin, PIEGE)
                for lien in (False, True):
                    self.assertIn(escape(PIEGE), cellule(contexte, objet, chemin, lien), chemin)
            return len(textes)
        for slug, r in REGISTRE.items():
            objet = r.queryset_liste(self.requete()).first()
            if objet is None:
                continue
            with self.subTest(ecran=slug):
                rendues += rendre(objet, r.colonnes)
                for l in r.lignes:
                    ligne = getattr(objet, l.attr).first()
                    if ligne is not None:
                        rendues += rendre(ligne, l.colonnes)
        self.assertGreater(rendues, 150)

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

    def test_chaque_ecran_s_affiche_en_cartes_et_s_exporte(self):
        for slug, r in REGISTRE.items():
            with self.subTest(ecran=slug):
                page = self.client.get(f'/e/{slug}/?vue=cartes')
                self.assertEqual((page.status_code, page.context['vue']), (200, 'cartes'))
                self.assertEqual(page.content.decode().count('<article class="vignette">'),
                                 len(page.context['page_obj']))
                reponse = self.client.get(f'/e/{slug}/?export=csv')
                self.assertEqual(reponse.status_code, 200)
                _contenu, lignes = tableur(reponse)
                self.assertEqual(lignes[0], page.context['entetes'])
                self.assertEqual(len(lignes) - 1, compte(page))
                self.assertEqual({len(l) for l in lignes}, {len(r.colonnes)})
