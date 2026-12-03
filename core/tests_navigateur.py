"""L'interface dans un vrai navigateur : le script d'appoint (`kode.js`) et ce que seule une page rendue montre.

Sans script, l'ERP reste entièrement utilisable : liens, formulaires et `<details>`. Le script n'ajoute que du confort —
le menu qui se replie et se cherche, les menus qui se ferment et se chargent à leur ouverture, le clic droit sur un
onglet, les volets de la fiche en onglets, la garde d'une saisie, Ctrl+S. La page rendue, elle, montre ce qu'aucun
essai de gabarit ne voit : ce qui déborde, ce qui s'imprime, l'ordre du clavier.

Ces essais demandent Playwright et son navigateur, qui ne sont pas des dépendances de l'ERP : sans eux, ils sont
ignorés. La base de démonstration est chargée une fois pour toute la classe, et vidée à la fin.
"""
import io
import os
import re
import unittest

from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import Client

from achats.models import CommandeAchat, DemandeAchat
from compta.models import LigneFacture
from core.crud import REGISTRE
from core.models import Favori, FiltreEnregistre, Souche, journaliser

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:                                                 # sans Playwright : essais ignorés
    sync_playwright = None

ASYNC = 'DJANGO_ALLOW_ASYNC_UNSAFE'
REPLIE = re.compile(r'\bmenu-replie\b')
FICHE_DE_SOUCHE = re.compile(r'/e/souches/\d+/$')         # où mène une création enregistrée
DEBORDE = 'document.documentElement.scrollWidth - document.documentElement.clientWidth'     # ce qui élargit la page
CACHE = 'boite => boite.scrollWidth - boite.clientWidth'                                     # ce qui défile dedans
COMMANDES = 'a[href], button, summary, input:not([type=hidden]), select, textarea'
LIGNES = """elements => elements.map(element => {
  const plage = document.createRange();
  plage.selectNodeContents(element);
  return new Set([...plage.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size;
})"""                                                               # le nombre de lignes que prend chaque élément
CODES = """(() => {
  const code = /^[A-Z0-9][A-Z0-9./]*(-[A-Z0-9./]+)+$/, vus = [], coupes = [];
  const marche = document.createTreeWalker(document.querySelector('.page'), NodeFilter.SHOW_TEXT);
  for (let noeud = marche.nextNode(); noeud; noeud = marche.nextNode()) {
    const texte = noeud.textContent.trim();
    if (!code.test(texte) || !/\\d/.test(texte) || !noeud.parentElement.closest('td')) continue;
    const plage = document.createRange();
    plage.selectNodeContents(noeud);
    const hauts = new Set([...plage.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top)));
    if (!hauts.size) continue;
    vus.push(texte);
    if (hauts.size > 1) coupes.push(texte);
  }
  return {vus: vus.length, coupes};
})()"""                                     # les numéros de document écrits dans un tableau, et ceux qui se coupent
TRONQUES = """champs => champs.filter(champ => {
  const style = getComputedStyle(champ), toile = document.createElement('canvas').getContext('2d');
  toile.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  const place = champ.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  return champ.placeholder && toile.measureText(champ.placeholder).width > place + 1;
}).map(champ => champ.placeholder)"""                               # les textes indicatifs plus larges que leur champ
ARRET = """(() => {
  const e = document.activeElement, s = getComputedStyle(e), r = e.getBoundingClientRect();
  const classes = typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(' ').join('.') : '';
  return {quoi: e.tagName.toLowerCase() + classes,
          texte: (e.getAttribute('aria-label') || e.textContent || '').trim().replace(/\\s+/g, ' '),
          dans: e.closest('.page') !== null,
          visible: r.width > 0 && r.height > 0 && s.visibility === 'visible' && r.bottom > 0 && r.right > 0,
          cerne: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2};
})()"""


@unittest.skipIf(sync_playwright is None, "Playwright n'est pas installé")
class Navigateur(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.playwright = sync_playwright().start()
        except Exception as erreur:                                 # pilote absent ou incomplet
            raise unittest.SkipTest(f'Playwright ne démarre pas : {erreur}')
        cls.addClassCleanup(cls.playwright.stop)
        try:
            cls.chromium = cls.playwright.chromium.launch()
        except Exception as erreur:                                 # navigateur non installé
            raise unittest.SkipTest(f'le navigateur ne se lance pas : {erreur}')
        cls.addClassCleanup(cls.chromium.close)
        # Playwright tient une boucle d'événements dans le fil des essais : Django y refuserait la base de données.
        ancien = os.environ.get(ASYNC)
        os.environ[ASYNC] = 'true'
        cls.addClassCleanup(lambda: os.environ.pop(ASYNC) if ancien is None else os.environ.__setitem__(ASYNC, ancien))
        super().setUpClass()
        cls.addClassCleanup(call_command, 'flush', verbosity=0, interactive=False)
        call_command('initialiser', demo=True, verbosity=0, stdout=io.StringIO())
        cls.commande = CommandeAchat.objects.filter(statut='VALIDEE').order_by('pk').first()

    def _fixture_teardown(self):
        """Les données de la classe servent à tous ses essais : la base n'est vidée qu'à la fin de la classe."""

    def setUp(self):
        self.utilisateur = User.objects.create_superuser(self._testMethodName[5:60])
        self.erreurs = []

    def tearDown(self):
        self.assertEqual(self.erreurs, [], 'erreurs de script')

    def ouvrir(self, adresse, largeur=1400, script=True):
        """Une page de navigateur ouverte sur `adresse`, l'utilisateur de l'essai connecté."""
        contexte = self.chromium.new_context(viewport={'width': largeur, 'height': 900}, locale='fr-FR',
                                             java_script_enabled=script)
        self.addCleanup(contexte.close)
        client = Client()
        client.force_login(self.utilisateur)
        contexte.add_cookies([{'name': 'sessionid', 'value': client.cookies['sessionid'].value,
                               'url': self.live_server_url}])
        page = contexte.new_page()
        page.set_default_timeout(5000)
        expect.set_options(timeout=5000)
        page.on('pageerror', lambda erreur: self.erreurs.append(str(erreur)))
        page.on('console', lambda m: self.erreurs.append(m.text) if m.type == 'error' else None)
        self.aller(page, adresse)
        return page

    def aller(self, page, adresse):
        page.goto(self.live_server_url + adresse)

    def chemin(self, page):
        return page.url[len(self.live_server_url):]

    def temoin(self, page, nom):
        return {t['name']: t['value'] for t in page.context.cookies()}.get(nom)

    # ------------------------------------------------------------------ le menu

    def test_la_bascule_replie_le_menu_et_s_en_souvient(self):
        page = self.ouvrir('/')
        self.assertEqual(page.locator('html').get_attribute('class'), 'js')
        bascule, corps = page.locator('.haut .bascule'), page.locator('body')
        expect(corps).not_to_have_class(REPLIE)
        expect(bascule).to_have_attribute('aria-expanded', 'true')
        bascule.click()
        expect(corps).to_have_class(REPLIE)
        expect(bascule).to_have_attribute('aria-expanded', 'false')
        self.assertEqual(self.temoin(page, 'kode_menu'), 'replie')
        page.reload()                                              # le serveur le rend replié : rien ne saute
        expect(page.locator('body')).to_have_class(REPLIE)
        expect(page.locator('.haut .bascule')).to_have_attribute('aria-expanded', 'false')
        page.locator('.haut .bascule').click()
        expect(page.locator('body')).not_to_have_class(REPLIE)
        self.assertNotEqual(self.temoin(page, 'kode_menu'), 'replie')
        page.reload()
        expect(page.locator('body')).not_to_have_class(REPLIE)

    def test_sur_petit_ecran_le_menu_est_un_tiroir_ferme(self):
        page = self.ouvrir('/e/souches/', largeur=600)
        menu, bascule = page.locator('nav.menu'), page.locator('.haut .bascule')
        expect(menu).to_be_hidden()
        expect(bascule).to_have_attribute('aria-expanded', 'false')
        bascule.click()
        expect(menu).to_be_visible()
        expect(bascule).to_have_attribute('aria-expanded', 'true')
        cherche = page.locator('.cherche-menu')
        cherche.click()                                            # un clic dans le tiroir ne le ferme pas
        expect(menu).to_be_visible()
        cherche.fill('souches')
        cherche.press('Escape')                                    # Échap efface d'abord la recherche…
        expect(cherche).to_have_value('')
        expect(menu).to_be_visible()
        cherche.press('Escape')                                    # … puis ferme le tiroir et rend le clavier
        expect(menu).to_be_hidden()
        expect(bascule).to_be_focused()
        expect(bascule).to_have_attribute('aria-expanded', 'false')
        bascule.click()
        expect(menu).to_be_visible()
        page.mouse.click(560, 600)                                 # à côté du tiroir
        expect(menu).to_be_hidden()
        expect(bascule).to_have_attribute('aria-expanded', 'false')
        self.assertIsNone(self.temoin(page, 'kode_menu'))          # le tiroir ne se retient pas : il s'ouvre fermé
        bascule.click()
        page.set_viewport_size({'width': 1400, 'height': 900})     # redevenu large : le menu est là, déployé
        expect(menu).to_be_visible()
        expect(page.locator('body')).not_to_have_class(REPLIE)
        expect(bascule).to_have_attribute('aria-expanded', 'true')
        page.set_viewport_size({'width': 600, 'height': 900})      # redevenu étroit : le tiroir est fermé
        expect(menu).to_be_hidden()
        expect(bascule).to_have_attribute('aria-expanded', 'false')

    def test_la_recherche_du_menu_filtre_sans_tenir_compte_des_accents(self):
        page = self.ouvrir('/')
        cherche = page.locator('.cherche-menu')
        groupes = page.locator('nav.menu details.groupe')
        ecrans = page.locator('nav.menu a.item')
        tous = groupes.count()
        self.assertGreater(tous, 10)
        expect(page.locator('nav.menu details.groupe[open]')).to_have_count(0)
        cherche.fill('parametrage')                                # le nom d'un groupe : tous ses écrans
        expect(page.locator('nav.menu details.groupe:visible summary span')).to_have_text(['Paramétrage'])
        self.assertGreater(page.locator('nav.menu a.item:visible').count(), 20)
        cherche.fill('  SOUCHES   de numerotation ')               # un écran : lui seul, son groupe ouvert
        expect(page.locator('nav.menu a.item:visible')).to_have_text(['Souches de numérotation'])
        expect(page.locator('nav.menu details.groupe:visible summary span')).to_have_text(['Paramétrage'])
        cherche.fill('frais')                                      # un groupe entier, et un écran d'un autre groupe
        expect(page.locator('nav.menu details.groupe:visible summary span')).to_have_text(
            ['Logistique et vente', 'Notes de frais'])
        self.assertIn('Réceptions de frais logistiques', page.locator('nav.menu a.item:visible').all_inner_texts())
        self.assertNotIn('Contrats de vente', page.locator('nav.menu a.item:visible').all_inner_texts())
        cherche.fill('zzz')
        expect(page.locator('nav.menu a.item:visible')).to_have_count(0)
        expect(page.locator('nav.menu .aucun')).to_have_text('Aucun écran ne porte ce nom.')
        cherche.fill('')                                           # tout revient comme avant la recherche
        expect(page.locator('nav.menu details.groupe:visible')).to_have_count(tous)
        expect(page.locator('nav.menu details.groupe[open]')).to_have_count(0)
        expect(page.locator('nav.menu .aucun')).to_be_hidden()
        self.assertEqual(ecrans.count(), page.locator('nav.menu a.item:not([hidden])').count())
        cherche.press('Enter')                                     # recherche vide : Entrée ne mène nulle part
        page.wait_for_timeout(300)
        self.assertEqual(self.chemin(page), '/')
        cherche.fill('souches')
        cherche.press('Enter')                                     # Entrée ouvre le premier écran trouvé
        page.wait_for_url('**/e/souches/')

    def test_la_recherche_du_menu_prend_tout_caractere_pour_du_texte(self):
        page = self.ouvrir('/')
        cherche = page.locator('.cherche-menu')
        cherche.fill('.*')                                         # un texte, pas un motif
        expect(page.locator('nav.menu a.item:visible')).to_have_count(0)
        cherche.fill('([\\')
        expect(page.locator('nav.menu .aucun')).to_be_visible()
        cherche.fill('<b>')
        expect(page.locator('nav.menu .aucun')).to_be_visible()
        cherche.fill('d’achat')                                    # l'apostrophe du clavier comme celle du typographe
        self.assertIn("Commandes d'achat", page.locator('nav.menu a.item:visible').all_inner_texts())
        cherche.press('Escape')                                    # Échap efface la recherche
        expect(cherche).to_have_value('')
        expect(page.locator('nav.menu details.groupe[open]')).to_have_count(0)

    # ------------------------------------------------------------------ les menus déroulants

    def test_echap_et_le_clic_dehors_ferment_les_menus(self):
        page = self.ouvrir('/e/souches/')
        compte, favoris = page.locator('details.compte'), page.locator('details.favoris')
        compte.locator('summary').click()
        expect(compte).to_have_attribute('open', '')
        page.mouse.click(700, 24)                                        # un clic ailleurs, dans la barre du haut
        expect(compte).not_to_have_attribute('open', '')
        compte.locator('summary').click()
        page.keyboard.press('Escape')
        expect(compte).not_to_have_attribute('open', '')
        expect(compte.locator('summary')).to_be_focused()                # le clavier reprend où il était
        compte.locator('summary').click()
        page.locator('input[name=q]').focus()                            # le clavier est ailleurs : Échap l'y laisse
        page.keyboard.press('Escape')
        expect(compte).not_to_have_attribute('open', '')
        expect(page.locator('input[name=q]')).to_be_focused()
        favoris.locator('summary').click()
        compte.locator('summary').click()                                # un menu ouvert ferme l'autre
        expect(compte).to_have_attribute('open', '')
        expect(favoris).not_to_have_attribute('open', '')
        compte.locator('.volet a').first.click()                         # un clic dans le menu agit
        page.wait_for_url('**/notifications/')

    def test_le_panneau_d_une_saisie_se_ferme_comme_un_menu(self):
        Favori.objects.create(utilisateur=self.utilisateur, titre='Mes souches', url='/e/souches/', ordre=1)
        page = self.ouvrir('/interface/favoris/')
        panneau = page.locator('ol.favoris details.saisie')
        panneau.locator('summary').click()
        expect(panneau).to_have_attribute('open', '')
        panneau.locator('input[name=titre]').fill('Souches')
        page.keyboard.press('Escape')
        expect(panneau).not_to_have_attribute('open', '')
        expect(panneau.locator('summary')).to_be_focused()
        panneau.locator('summary').click()
        page.locator('h1').click()                                       # un clic ailleurs
        expect(panneau).not_to_have_attribute('open', '')

    def test_le_menu_des_favoris_se_charge_a_l_ouverture(self):
        Favori.objects.create(utilisateur=self.utilisateur, titre='Mes souches', url='/e/souches/?q=fac', ordre=1)
        Favori.objects.create(utilisateur=self.utilisateur, titre='Commandes <b>', url='/e/commandes-achat/', ordre=2)
        page = self.ouvrir('/')
        lus = []
        page.on('request', lambda demande: lus.append(demande.url) if '/favoris/menu/' in demande.url else None)
        favoris = page.locator('details.favoris')
        favoris.evaluate("menu => { window.bascules = 0; menu.addEventListener('toggle', () => window.bascules++); }")
        liens = favoris.locator('.distant a')
        expect(liens).to_have_count(0)                                   # rien n'est lu avant l'ouverture
        favoris.locator('summary').click()
        expect(liens).to_have_text(['Mes souches', 'Commandes <b>'])
        favoris.locator('summary').click()                               # refermé
        page.wait_for_function('window.bascules === 2')                  # la fermeture est passée : rien n'est relu
        self.assertEqual(len(lus), 1)
        Favori.objects.create(utilisateur=self.utilisateur, titre='Centres', url='/e/centres-cout/', ordre=3)
        favoris.locator('summary').click()                               # rouvert : relu
        expect(liens).to_have_text(['Mes souches', 'Commandes <b>', 'Centres'])
        expect(favoris.locator('.distant')).not_to_have_attribute('aria-busy', 'true')
        self.assertEqual(len(lus), 2)                                    # une lecture par ouverture, aucune en fermant
        liens.first.click()
        page.wait_for_url('**/e/souches/?q=fac')
        # « Ajouter cette page » retient la page où l'on est, sous son titre
        page.locator('details.favoris summary').click()
        page.locator('details.favoris button', has_text='Ajouter cette page').click()
        expect(page.locator('.messages')).to_contain_text('Cette page est déjà dans vos favoris.')

    def test_un_menu_qui_ne_se_charge_pas_le_dit(self):
        page = self.ouvrir('/')
        page.route('**/interface/favoris/menu/', lambda route: route.abort())
        page.locator('details.favoris summary').click()
        expect(page.locator('details.favoris .distant')).to_have_text('Liste indisponible pour le moment.')
        expect(page.locator('details.favoris a', has_text='Mes favoris')).to_be_visible()
        self.erreurs.clear()                                             # l'échec du réseau est voulu

    def test_une_reponse_d_erreur_n_entre_pas_dans_le_menu(self):
        page = self.ouvrir('/')
        page.route('**/interface/favoris/menu/', lambda route: route.fulfill(
            status=500, content_type='text/html', body='<p>Erreur du serveur</p>'))
        page.locator('details.favoris summary').click()
        distant = page.locator('details.favoris .distant')
        expect(distant).to_have_text('Liste indisponible pour le moment.')
        expect(distant).not_to_have_attribute('aria-busy', 'true')
        self.erreurs.clear()                                             # la réponse 500 est voulue

    def test_seule_la_derniere_ouverture_d_un_menu_compte(self):
        for tardive in ('réponse', 'panne'):
            with self.subTest(tardive=tardive):
                page = self.ouvrir('/')
                demandes = []
                page.route('**/interface/favoris/menu/', lambda route: demandes.append(route))   # on fera attendre
                sommaire = page.locator('details.favoris summary')
                distant = page.locator('details.favoris .distant')
                sommaire.click()
                expect(distant).to_have_attribute('aria-busy', 'true')   # en cours de chargement
                sommaire.click()                                         # refermé…
                sommaire.click()                                         # … et rouvert sans attendre la réponse
                for _ in range(50):
                    if len(demandes) == 2:
                        break
                    page.wait_for_timeout(100)
                self.assertEqual(len(demandes), 2)
                if tardive == 'panne':
                    demandes[0].abort()
                else:
                    demandes[0].fulfill(status=200, content_type='text/html', body='<a href="/">Première</a>')
                page.wait_for_timeout(300)
                expect(distant).to_have_text('')                         # la première demande n'entre pas dans la page
                expect(distant).to_have_attribute('aria-busy', 'true')   # la seconde est toujours attendue
                demandes[1].fulfill(status=200, content_type='text/html', body='<a href="/">Seconde</a>')
                expect(distant.locator('a')).to_have_text(['Seconde'])
                expect(distant).not_to_have_attribute('aria-busy', 'true')
                self.erreurs.clear()                                     # la panne est voulue

    def test_un_menu_ouvert_apres_la_fin_de_la_session_ne_montre_pas_la_connexion(self):
        Favori.objects.create(utilisateur=self.utilisateur, titre='Mes souches', url='/e/souches/', ordre=1)
        page = self.ouvrir('/')
        page.context.clear_cookies()                                     # la session a pris fin entre-temps
        page.locator('details.favoris summary').click()
        distant = page.locator('details.favoris .distant')
        expect(distant).to_have_text('Liste indisponible pour le moment.')
        expect(distant.locator('input, form')).to_have_count(0)          # la page de connexion ne s'y glisse pas

    def test_le_menu_des_filtres_se_charge_a_l_ouverture(self):
        FiltreEnregistre.objects.create(utilisateur=self.utilisateur, ecran='souches', nom='Factures', requete='q=fac')
        page = self.ouvrir('/e/souches/?tri=-code')
        filtres = page.locator('details.filtres-enregistres')
        expect(filtres.locator('.distant a')).to_have_count(0)
        filtres.locator('summary').click()
        expect(filtres.locator('.distant a')).to_have_text(['Factures'])
        filtres.locator('input[name=nom]').fill('Tri à rebours')
        filtres.locator('button', has_text='Enregistrer la recherche').click()
        page.wait_for_url('**/e/souches/?tri=-code')
        expect(page.locator('.messages')).to_contain_text('Filtre « Tri à rebours » enregistré.')
        page.locator('details.filtres-enregistres summary').click()
        expect(page.locator('details.filtres-enregistres .distant a')).to_have_text(['Factures', 'Tri à rebours'])
        page.locator('details.filtres-enregistres .distant a').first.click()
        page.wait_for_url('**/e/souches/?q=fac')

    # ------------------------------------------------------------------ les onglets

    def test_le_clic_droit_sur_un_onglet_ferme_celui_ci_les_autres_ou_tous(self):
        page = self.ouvrir('/e/souches/')
        self.aller(page, '/e/centres-cout/')
        self.aller(page, '/e/commandes-achat/')
        onglets = page.locator('nav.onglets .onglet')
        menu = page.locator('.menu-contextuel')
        expect(onglets).to_have_count(3)
        expect(menu).to_have_count(0)
        onglets.nth(1).click(button='right')
        expect(menu.locator('button')).to_have_text(['Actualiser', 'Fermer', 'Fermer les autres', 'Tout fermer'])
        expect(menu).to_have_attribute('aria-label', 'Onglet Centres de coûts')
        onglets.first.click(button='right')                              # sur un autre onglet : le menu le suit
        expect(menu).to_have_count(1)
        expect(menu).to_have_attribute('aria-label', 'Onglet Souches de numérotation')
        page.mouse.click(700, 24)                                        # un clic ailleurs le retire sans rien fermer
        expect(menu).to_have_count(0)
        expect(onglets).to_have_count(3)
        onglets.first.click(button='right')
        page.mouse.click(700, 24, button='right')                        # un clic droit ailleurs aussi : pas de menu
        expect(menu).to_have_count(0)
        onglets.first.click(button='right')
        menu.get_by_role('menuitem', name='Fermer', exact=True).click()  # lui seul ; on reste où l'on est
        expect(onglets.locator('a')).to_have_text(['Centres de coûts', "Commandes d'achat"])
        self.assertEqual(self.chemin(page), '/e/commandes-achat/')
        onglets.first.click(button='right')
        menu.locator('button', has_text='Fermer les autres').click()     # il ne reste que lui, et on y va
        expect(onglets.locator('a')).to_have_text(['Centres de coûts'])
        self.assertEqual(self.chemin(page), '/e/centres-cout/')
        self.aller(page, '/e/commandes-achat/')
        expect(onglets).to_have_count(2)
        onglets.first.click(button='right')
        menu.locator('button', has_text='Tout fermer').click()           # plus d'onglet : retour à l'accueil
        expect(onglets).to_have_count(0)
        self.assertEqual(self.chemin(page), '/')

    def test_actualiser_par_le_clic_droit_recharge_l_ecran_de_l_onglet(self):
        page = self.ouvrir('/e/centres-cout/')
        self.aller(page, '/e/souches/?q=&tri=code')
        onglets = page.locator('nav.onglets .onglet')
        actualiser = page.locator('.menu-contextuel').get_by_role('menuitem', name='Actualiser')
        page.evaluate('window.dejaLa = true')
        onglets.nth(1).click(button='right')                             # l'onglet courant : la page se recharge
        expect(actualiser).to_be_visible()
        with page.expect_navigation():
            actualiser.click()
        self.assertIsNone(page.evaluate('window.dejaLa'))
        self.assertEqual(self.chemin(page), '/e/souches/?q=&tri=code')   # telle quelle, à la même adresse
        expect(onglets).to_have_count(2)
        onglets.first.click(button='right')                              # un autre onglet : on y va, à neuf
        actualiser.click()
        page.wait_for_url('**/e/centres-cout/')
        expect(onglets).to_have_count(2)
        expect(page.locator('nav.onglets .onglet.courant a')).to_have_text('Centres de coûts')

    def test_le_menu_d_un_onglet_se_parcourt_au_clavier(self):
        page = self.ouvrir('/e/souches/')
        self.aller(page, '/e/centres-cout/')
        onglets = page.locator('nav.onglets .onglet')
        menu = page.locator('.menu-contextuel')
        boutons = menu.locator('button')
        onglets.first.click(button='right')
        expect(boutons.first).to_be_focused()
        page.keyboard.press('ArrowDown')
        expect(boutons.nth(1)).to_be_focused()
        page.keyboard.press('ArrowUp')
        expect(boutons.first).to_be_focused()
        page.keyboard.press('ArrowUp')                                   # du premier, on remonte au dernier
        expect(boutons.last).to_be_focused()
        page.keyboard.press('ArrowDown')                                 # du dernier, on revient au premier
        expect(boutons.first).to_be_focused()
        page.keyboard.press('Escape')                                    # Échap le retire et rend le clavier à l'onglet
        expect(menu).to_have_count(0)
        expect(onglets.first.locator('a')).to_be_focused()
        expect(onglets).to_have_count(2)
        compte = page.locator('details.compte')
        compte.locator('summary').click()
        onglets.first.click(button='right')                              # un menu ouvert, puis celui d'un onglet
        page.keyboard.press('Escape')                                    # Échap ferme d'abord le dernier venu
        expect(menu).to_have_count(0)
        expect(compte).to_have_attribute('open', '')
        page.keyboard.press('Escape')
        expect(compte).not_to_have_attribute('open', '')
        onglets.first.click(button='right')
        page.keyboard.press('Tab')                                       # Tab aussi : on ne sort pas du menu en douce
        expect(menu).to_have_count(0)
        expect(onglets.first.locator('a')).to_be_focused()
        onglets.first.click(button='right')
        page.keyboard.press('ArrowDown')
        page.keyboard.press('Enter')                                     # Entrée actionne la commande : « Fermer »
        expect(onglets.locator('a')).to_have_text(['Centres de coûts'])
        self.assertEqual(self.chemin(page), '/e/centres-cout/')

    def test_le_menu_d_un_onglet_reste_dans_l_ecran_et_s_efface_quand_la_page_bouge(self):
        page = self.ouvrir('/e/centres-cout/', largeur=360)
        self.aller(page, '/e/souches/')
        page.locator('nav.onglets .onglet.courant').click(button='right')
        expect(page.locator('.menu-contextuel')).to_have_count(1)
        page.set_viewport_size({'width': 400, 'height': 900})            # la fenêtre change : il s'efface
        expect(page.locator('.menu-contextuel')).to_have_count(0)
        page.set_viewport_size({'width': 360, 'height': 500})            # fenêtre basse : la page défile pour de bon
        page.mouse.move(180, 400)
        page.mouse.wheel(0, 300)                                         # page défilée : les onglets restent en haut
        page.wait_for_function('window.scrollY >= 200')
        menu = page.locator('.menu-contextuel')
        courant = page.locator('nav.onglets .onglet.courant')
        boite = courant.bounding_box()
        courant.click(button='right', position={'x': boite['width'] - 20, 'y': boite['height'] / 2})
        dans = menu.bounding_box()
        self.assertGreater(boite['x'] + boite['width'] - 20 + dans['width'], 360)    # il déborderait
        self.assertLessEqual(dans['x'] + dans['width'], 360)             # il est ramené dans l'écran
        self.assertAlmostEqual(dans['y'], boite['y'] + boite['height'] / 2, delta=2)    # à la hauteur du pointeur
        self.assertGreaterEqual(page.evaluate('window.scrollY'), 200)    # la page n'a pas bougé dessous
        expect(menu).to_have_count(1)
        page.mouse.wheel(0, -100)                                        # la page défile : il s'efface aussi
        expect(menu).to_have_count(0)

    def test_l_onglet_courant_reste_en_vue(self):
        page = self.ouvrir('/e/souches/', largeur=1024)
        for ecran in ('centres-cout', 'commandes-achat', 'demandes-achat', 'fournisseurs', 'devises', 'entrepots',
                      'articles', 'categories-articles', 'campagnes', 'clients', 'journaux', 'comptes'):
            self.aller(page, f'/e/{ecran}/')
        expect(page.locator('nav.onglets .onglet')).to_have_count(10)   # dix onglets au plus : il faut défiler
        boite = page.locator('nav.onglets .ouverts').bounding_box()
        courant = page.locator('nav.onglets .onglet.courant').bounding_box()
        self.assertGreaterEqual(courant['x'], boite['x'] - 1)
        self.assertLessEqual(courant['x'] + courant['width'], boite['x'] + boite['width'] + 1)

    # ------------------------------------------------------------------ la fiche

    def test_les_volets_de_la_fiche_deviennent_des_onglets_retenus(self):
        page = self.ouvrir(f'/e/commandes-achat/{self.commande.pk}/')
        volets = page.locator('section.feuillet')
        onglets = page.locator('.volets [role=tab]')
        self.assertGreaterEqual(volets.count(), 3)
        expect(onglets).to_have_count(volets.count())
        titres = [v.get_attribute('data-titre') for v in volets.all()]
        self.assertEqual([o.locator('.titre').inner_text() for o in onglets.all()], titres)
        expect(onglets.first).to_have_attribute('aria-selected', 'true')
        expect(page.locator('.volets')).to_have_attribute('role', 'tablist')
        expect(volets.first).to_have_attribute('role', 'tabpanel')
        expect(volets.first).to_have_attribute('aria-labelledby', onglets.first.get_attribute('id'))
        expect(onglets.first).to_have_attribute('aria-controls', volets.first.get_attribute('id'))
        self.assertEqual(len({v.get_attribute('id') for v in volets.all()}), volets.count())
        expect(page.locator('section.feuillet:visible')).to_have_count(1)
        expect(volets.first).to_be_visible()
        expect(volets.first.locator('h2')).to_be_hidden()                # le titre est dans l'onglet
        onglets.nth(1).click()
        expect(onglets.nth(1)).to_have_attribute('aria-selected', 'true')
        expect(onglets.nth(1)).to_have_attribute('tabindex', '0')        # un seul onglet dans l'ordre de tabulation
        expect(onglets.first).to_have_attribute('aria-selected', 'false')
        expect(onglets.first).to_have_attribute('tabindex', '-1')
        expect(volets.nth(1)).to_be_visible()
        expect(volets.first).to_be_hidden()
        page.reload()                                                    # retenu pour cet écran
        expect(page.locator('.volets [role=tab]').nth(1)).to_have_attribute('aria-selected', 'true')
        expect(page.locator('section.feuillet').nth(1)).to_be_visible()
        onglets = page.locator('.volets [role=tab]')
        onglets.nth(1).focus()
        page.keyboard.press('ArrowRight')                                # au clavier : les flèches
        expect(onglets.nth(2)).to_be_focused()
        expect(onglets.nth(2)).to_have_attribute('aria-selected', 'true')
        page.keyboard.press('Home')
        expect(onglets.first).to_have_attribute('aria-selected', 'true')
        page.keyboard.press('ArrowLeft')                                 # du premier, on passe au dernier
        expect(onglets.last).to_be_focused()
        expect(onglets.last).to_have_attribute('aria-selected', 'true')
        expect(volets.last).to_be_visible()
        page.keyboard.press('ArrowRight')                                # du dernier, on revient au premier
        expect(onglets.first).to_have_attribute('aria-selected', 'true')
        page.keyboard.press('End')
        expect(onglets.last).to_have_attribute('aria-selected', 'true')
        page.keyboard.press('Home')
        # un volet porte son nombre d'éléments ; l'historique n'en porte pas
        self.assertRegex(onglets.first.inner_text(), r'\(\d+\)$')
        self.assertEqual(onglets.last.inner_text().strip(), 'Historique')

    def test_le_volet_choisi_est_retenu_par_ecran(self):
        autre = CommandeAchat.objects.exclude(pk=self.commande.pk).order_by('pk').first()
        demande = DemandeAchat.objects.filter(statut='COMMANDEE').order_by('pk').first()
        page = self.ouvrir(f'/e/commandes-achat/{self.commande.pk}/')
        choisi = page.locator('.volets [role=tab][aria-selected=true] .titre')
        expect(choisi).to_have_text('Lignes de commande')
        page.locator('.volets [role=tab]', has_text='Pièces jointes').click()
        expect(choisi).to_have_text('Pièces jointes')
        self.aller(page, f'/e/commandes-achat/{autre.pk}/')              # une autre fiche du même écran : même volet
        expect(choisi).to_have_text('Pièces jointes')
        expect(page.locator('section.feuillet:visible')).to_have_attribute('data-titre', 'Pièces jointes')
        self.aller(page, f'/e/demandes-achat/{demande.pk}/')             # un autre écran a sa propre mémoire
        expect(page.locator('.volets [role=tab]', has_text='Pièces jointes')).to_have_count(1)
        expect(choisi).to_have_text('Articles demandés')

    def test_un_navigateur_qui_refuse_le_stockage_garde_ses_volets(self):
        page = self.ouvrir('/')
        page.add_init_script("""Object.defineProperty(window, 'sessionStorage',
                                 { get: function () { throw new Error('stockage refusé'); } });""")
        self.aller(page, f'/e/commandes-achat/{self.commande.pk}/')
        onglets = page.locator('.volets [role=tab]')
        expect(onglets.first).to_have_attribute('aria-selected', 'true')
        onglets.nth(1).click()                                           # le volet change, sans être retenu
        expect(onglets.nth(1)).to_have_attribute('aria-selected', 'true')
        expect(page.locator('section.feuillet').nth(1)).to_be_visible()
        page.reload()
        expect(page.locator('.volets [role=tab]').first).to_have_attribute('aria-selected', 'true')

    def test_a_l_impression_tous_les_volets_reviennent(self):
        page = self.ouvrir(f'/e/commandes-achat/{self.commande.pk}/')
        volets = page.locator('section.feuillet')
        expect(page.locator('section.feuillet:visible')).to_have_count(1)
        page.emulate_media(media='print')
        expect(page.locator('section.feuillet:visible')).to_have_count(volets.count())
        expect(page.locator('.volets')).to_be_hidden()
        expect(volets.first.locator('h2')).to_be_visible()               # chaque volet reprend son titre
        expect(volets.last.locator('h2')).to_be_visible()

    def test_une_fiche_a_un_seul_volet_n_a_pas_d_onglets(self):
        souche = Souche.objects.order_by('pk').last()
        journaliser(self.utilisateur, souche, 'Essai')                   # son seul volet : l'historique
        page = self.ouvrir(f'/e/souches/{souche.pk}/')
        expect(page.locator('section.feuillet')).to_have_count(1)
        expect(page.locator('.volets')).to_have_count(0)
        expect(page.locator('section.feuillet h2')).to_be_visible()

    # ------------------------------------------------------------------ la liste

    def test_choisir_dans_la_ligne_de_recherche_lance_la_recherche(self):
        page = self.ouvrir('/e/commandes-achat/')
        page.locator('tr.recherche select[name=statut]').select_option('SOLDEE')
        page.wait_for_url('**/e/commandes-achat/?**statut=SOLDEE**')
        expect(page.locator('tr.recherche select[name=statut]')).to_have_value('SOLDEE')

    # ------------------------------------------------------------------ la saisie

    def test_la_barre_de_saisie_s_affiche_en_haut_et_se_tabule_en_dernier(self):
        page = self.ouvrir('/e/souches/nouveau/')
        barre = page.locator('form.fiche-saisie > .barre-outils').bounding_box()
        titre = page.locator('form.fiche-saisie .titre-fiche').bounding_box()
        self.assertLess(barre['y'], titre['y'])
        page.locator('form.fiche-saisie .champ input, form.fiche-saisie .champ select').last.focus()
        page.keyboard.press('Tab')
        expect(page.locator('form.fiche-saisie .barre-outils button')).to_be_focused()

    def test_quitter_une_saisie_modifiee_avertit_enregistrer_non(self):
        page = self.ouvrir('/e/souches/nouveau/')
        avertis = []

        def repondre(dialogue):
            avertis.append(dialogue.type)
            dialogue.dismiss() if len(avertis) == 1 else dialogue.accept()

        page.on('dialog', repondre)
        page.locator('nav.onglets a.accueil').click()                    # rien de saisi : on part sans avertissement
        page.wait_for_url(self.live_server_url + '/')
        self.assertEqual(avertis, [])
        self.aller(page, '/e/souches/nouveau/')
        page.locator('#id_code').fill('ZZ')
        page.locator('nav.onglets a.accueil').click()                    # saisie en cours : averti, on reste
        page.wait_for_timeout(300)
        self.assertEqual(avertis, ['beforeunload'])
        self.assertEqual(self.chemin(page), '/e/souches/nouveau/')
        page.locator('nav.onglets a.accueil').click()                    # averti, on confirme : on part
        page.wait_for_url(self.live_server_url + '/')
        self.assertEqual(avertis, ['beforeunload', 'beforeunload'])
        self.aller(page, '/e/souches/nouveau/')                          # enregistrer n'avertit pas
        page.locator('#id_code').fill('ZZN')
        page.locator('#id_libelle').fill('Souche de navigateur')
        page.locator('#id_prefixe').fill('ZZN-')
        page.locator('#id_annee').select_option('AAAA')
        page.locator('form.fiche-saisie button', has_text='Enregistrer').click()
        page.wait_for_url(FICHE_DE_SOUCHE)
        self.assertEqual(len(avertis), 2)
        self.assertTrue(Souche.objects.filter(code='ZZN').exists())

    def test_une_saisie_refusee_reste_gardee(self):
        page = self.ouvrir('/e/souches/nouveau/')
        avertis = []
        page.on('dialog', lambda dialogue: (avertis.append(dialogue.type), dialogue.accept()))
        page.locator('#id_code').fill('ZZR')                             # remise à zéro sans l'année : refusé
        page.locator('#id_libelle').fill('Souche refusée')
        page.locator('#id_prefixe').fill('ZZR-')
        page.locator('form.fiche-saisie button', has_text='Enregistrer').click()
        expect(page.locator('form.fiche-saisie .errorlist')).to_have_text(
            "Avec une remise à zéro, l'année doit figurer dans le numéro.")
        self.assertEqual(avertis, [])
        self.assertFalse(Souche.objects.filter(code='ZZR').exists())
        page.locator('nav.onglets a.accueil').click()                    # rien n'est enregistré : on est averti
        page.wait_for_url(self.live_server_url + '/')
        self.assertEqual(avertis, ['beforeunload'])

    def test_ctrl_s_enregistre(self):
        page = self.ouvrir('/e/souches/nouveau/')

        def saisir(code):
            page.locator('#id_code').fill(code)
            page.locator('#id_libelle').press_sequentially('Souche du clavier')    # la lettre seule s'écrit
            expect(page.locator('#id_libelle')).to_have_value('Souche du clavier')
            page.locator('#id_prefixe').fill(f'{code}-')
            page.locator('#id_annee').select_option('AAAA')

        saisir('ZZS')
        page.keyboard.press('Control+Shift+s')                           # une autre combinaison : rien ne part
        page.keyboard.press('Control+Alt+s')
        page.wait_for_timeout(300)
        self.assertEqual(self.chemin(page), '/e/souches/nouveau/')
        self.assertFalse(Souche.objects.filter(code='ZZS').exists())
        page.keyboard.press('Control+s')
        page.wait_for_url(FICHE_DE_SOUCHE)
        self.assertTrue(Souche.objects.filter(code='ZZS', libelle='Souche du clavier').exists())
        for code, touches in (('ZZT', 'Control+S'), ('ZZU', 'Meta+s')):  # majuscules verrouillées ; ⌘S du Mac
            self.aller(page, '/e/souches/nouveau/')
            saisir(code)
            page.keyboard.press(touches)
            page.wait_for_url(FICHE_DE_SOUCHE)
            self.assertTrue(Souche.objects.filter(code=code).exists())
        self.aller(page, '/e/souches/nouveau/')                          # un champ obligatoire manque : rien ne part
        page.keyboard.press('Control+s')
        page.wait_for_timeout(300)
        self.assertEqual(self.chemin(page), '/e/souches/nouveau/')
        expect(page.locator('form.fiche-saisie .errorlist')).to_have_count(0)   # retenu par le navigateur, pas envoyé
        self.assertEqual(Souche.objects.filter(code='').count(), 0)

    # ------------------------------------------------------------------ la page rendue

    def test_un_tableau_dans_une_carte_ne_fait_jamais_deborder_la_page(self):
        page = self.ouvrir('/maintenance/couts/', largeur=1024)
        cartes = page.locator('.deux .carte')
        # à 1 024 px, deux cartes de front seraient trop étroites pour leur tableau : l'une passe sous l'autre
        self.assertGreater(cartes.nth(1).bounding_box()['y'], cartes.nth(0).bounding_box()['y'])
        self.assertEqual(cartes.nth(1).evaluate(CACHE), 0)
        self.assertEqual(page.evaluate(DEBORDE), 0)
        page.set_viewport_size({'width': 1400, 'height': 900})           # la place revenue, elles se remettent de front
        self.assertEqual(cartes.nth(1).bounding_box()['y'], cartes.nth(0).bounding_box()['y'])
        self.assertEqual(cartes.nth(1).evaluate(CACHE), 0)
        page.set_viewport_size({'width': 360, 'height': 900})            # sur un téléphone, il défile dans sa carte
        self.assertGreater(cartes.nth(1).evaluate(CACHE), 0)
        self.assertEqual(page.evaluate(DEBORDE), 0)

    def test_dans_une_liste_une_cellule_liee_garde_la_place_de_son_libelle(self):
        # « FRN-0009 — Garage Moderne de Treichville » : serrée, la cellule s'étirait sur quatre lignes
        page = self.ouvrir('/e/commandes-achat/', largeur=1280)
        liees = page.locator('table.grille tbody td.renvoi')
        self.assertGreater(liees.count(), 5)
        dix_rem = page.evaluate('10 * parseFloat(getComputedStyle(document.documentElement).fontSize)')
        self.assertGreaterEqual(min(boite['width'] for boite in liees.evaluate_all(
            'cellules => cellules.map(cellule => cellule.getBoundingClientRect())')), dix_rem - 0.5)
        self.assertEqual(page.evaluate(DEBORDE), 0)                                 # la grille défile, pas la page

    def test_dans_un_tableau_ecrit_a_la_main_un_numero_tient_sur_une_ligne(self):
        # « OT-2026-0014 », « U01A-261202-000016-S02 » : serrés, ils se coupaient au trait d'union
        lignes = 'codes => codes.map(code => code.getClientRects().length)'
        page = self.ouvrir('/maintenance/plan-de-charge/', largeur=1280)
        numeros = page.locator('.page td.code a', has_text='OT-')
        self.assertGreater(numeros.count(), 3)
        self.assertEqual(set(numeros.evaluate_all(lignes)), {1})
        empotage = REGISTRE['empotage'].modele.objects.order_by('pk').first()
        self.aller(page, f'/e/empotage/{empotage.pk}/')
        series = page.locator('.page td span.code')
        self.assertGreater(series.count(), 3)
        self.assertEqual(set(series.evaluate_all(lignes)), {1})
        self.assertEqual(page.evaluate(DEBORDE), 0)

    def test_un_numero_accompagne_tient_lui_aussi_sur_une_ligne(self):
        # aux prestations externes du parc, « OT-2026-0015 » au-dessus de « Garage », « CDA-2026-0006 » ou un tiret, une
        # suite de factures ; ailleurs un numéro de lot, de dossier, d'ordre de mission : serrés, ils se coupaient
        for adresse in ('/parc/prestations/', '/parc/missions/', '/maintenance/factures/', '/planteurs/import/',
                        '/rh/formation/plan/'):
            codes = self.ouvrir(adresse).evaluate(CODES)
            self.assertGreater(codes['vus'], 0, adresse)
            self.assertEqual(codes['coupes'], [], adresse)

    def test_dans_un_volet_de_la_fiche_les_en_tetes_se_replient_avant_le_texte(self):
        # à la fiche d'une commande, « Coût complet (devise de la société) » tenait sur une ligne : l'article, serré,
        # s'étirait sur trois, et le tableau défilait dans son cadre alors qu'il y tient
        page = self.ouvrir(f'/e/commandes-achat/{self.commande.pk}/')
        volet = page.locator('section.feuillet[data-titre="Lignes de commande"]')
        expect(volet).to_be_visible()
        self.assertEqual(volet.locator('.tableau').evaluate(CACHE), 0)
        self.assertGreater(max(volet.locator('thead th').evaluate_all(LIGNES)), 1)
        self.assertLessEqual(max(volet.locator('tbody td.renvoi').evaluate_all(LIGNES)), 2)

    def test_dans_une_cellule_un_bouton_garde_son_libelle_sur_une_ligne(self):
        # aux pièces critiques, « Demander 24 » passait sur deux lignes dans une colonne serrée
        page = self.ouvrir('/maintenance/pieces/')
        boutons = page.locator('.page td button.btn')
        self.assertGreater(boutons.count(), 0)
        self.assertEqual(set(boutons.evaluate_all(LIGNES)), {1})

    def test_la_reference_d_une_facture_ne_se_coupe_pas_sur_un_ecran_etroit(self):
        # « GM-2026-0412 », le numéro que le fournisseur donne à sa facture, se coupait au trait d'union à 1 024 px
        for adresse in ('/parc/prestations/', '/maintenance/factures/'):
            page = self.ouvrir(adresse, largeur=1024)
            references = page.locator('.page table:has(th:text-is("Référence")) tbody td.code:nth-child(3)')
            self.assertGreater(references.count(), 0, adresse)
            self.assertEqual(set(references.evaluate_all(LIGNES)), {1}, adresse)
            self.assertEqual(page.evaluate(CODES)['coupes'], [], adresse)

    def test_dans_le_suivi_des_prestations_un_libelle_garde_sa_place(self):
        # « Véhicule 4×4 Toyota Hilux double cabine » s'étirait sur six lignes, un mot par ligne, dans un tableau qui
        # défilait déjà : l'objet et le prestataire y gardent la place d'un libellé, comme un renvoi dans une liste
        page = self.ouvrir('/parc/prestations/')
        libelles = page.locator('.page table:has(th:text-is("Objet")) tbody td.renvoi')
        self.assertGreater(libelles.count(), 0)
        self.assertLessEqual(max(libelles.evaluate_all(LIGNES)), 3)

    def test_dans_un_volet_un_numero_accompagne_tient_sur_une_ligne(self):
        # « CDA-2026-0001 / RCP-2026-0001 » : dans la colonne serrée d'une facture, chaque numéro se coupait en deux
        ligne = LigneFacture.objects.exclude(ligne_reception=None).order_by('pk').first()
        page = self.ouvrir(f'/e/factures-fournisseurs/{ligne.facture_id}/')
        numeros = page.locator('section.feuillet[data-titre="Lignes rapprochées"] tbody td span.code')
        self.assertGreaterEqual(numeros.count(), 2)
        self.assertEqual(set(numeros.evaluate_all(LIGNES)), {1})

    def test_le_texte_indicatif_d_une_recherche_se_lit_en_entier(self):
        # au parc des immobilisations, « N°, désignation ou n° de série… » dépassait de son champ
        for adresse in ('/immobilisations/', '/e/souches/'):
            page = self.ouvrir(adresse, largeur=1280)
            champs = page.locator('.page input[placeholder], nav.menu input[placeholder]')
            self.assertGreater(champs.count(), 1, adresse)
            self.assertEqual(champs.evaluate_all(TRONQUES), [], adresse)

    def test_une_alerte_ecrite_dans_la_page_s_aligne_sur_son_contenu(self):
        # au planning de trésorerie, l'alerte était en retrait des deux côtés : la marge du cadre, comptée deux fois
        page = self.ouvrir('/compta/planning/', largeur=1280)
        expect(page.locator('.page ul.messages li')).to_have_count(1)
        alerte = page.locator('.page ul.messages').bounding_box()
        tableau = page.locator('.page .tableau').first.bounding_box()
        self.assertEqual((alerte['x'], alerte['width']), (tableau['x'], tableau['width']))

    def test_un_champ_seul_dans_son_panneau_en_prend_la_largeur(self):
        # la note de cadrage d'un budget se lisait sur une demi-largeur, l'autre moitié du panneau restant vide
        budget = REGISTRE['budgets'].modele.objects.exclude(note_cadrage='').order_by('pk').first()
        page = self.ouvrir(f'/e/budgets/{budget.pk}/', largeur=1280)
        panneaux = page.locator('.principal .carte')
        note = panneaux.filter(has=page.locator('h2', has_text='Note de cadrage')).locator('dl.fiche')
        self.assertEqual(note.locator('> div').count(), 1)
        self.assertEqual(note.locator('> div').bounding_box()['width'], note.bounding_box()['width'])
        premier = panneaux.first.locator('dl.fiche')                     # plusieurs champs se partagent la ligne
        self.assertGreater(premier.locator('> div').count(), 3)
        self.assertLess(premier.locator('> div').first.bounding_box()['width'], premier.bounding_box()['width'] / 1.9)

    def test_un_tableau_dans_une_colonne_de_carte_defile_sur_un_telephone(self):
        page = self.ouvrir('/gestion/repartition/', largeur=360)
        colonnes = page.locator('.deux>div:has(>table)')
        self.assertGreater(colonnes.count(), 0)
        self.assertGreater(colonnes.first.evaluate(CACHE), 0)
        self.assertEqual(page.evaluate(DEBORDE), 0)

    def test_une_adresse_longue_se_coupe_plutot_que_d_elargir_la_page(self):
        terminal = REGISTRE['terminaux-pointage'].modele.objects.order_by('pk').first()
        page = self.ouvrir(f'/e/terminaux-pointage/{terminal.pk}/', largeur=320)
        adresse = page.locator('.carte p code', has_text='/api/')
        expect(adresse).to_be_visible()
        self.assertGreater(adresse.evaluate('code => code.getClientRects().length'), 1)      # sur plusieurs lignes
        self.assertEqual(page.evaluate(DEBORDE), 0)

    def arrets(self, page, nombre):
        """Les `nombre` arrêts suivants de la touche Tab : ce qui a le clavier, s'il se voit, s'il est cerné."""
        vus = []
        for _ in range(nombre):
            page.keyboard.press('Tab')
            vus.append(page.evaluate(ARRET))
        return vus

    def test_le_premier_arret_du_clavier_mene_droit_au_contenu(self):
        page = self.ouvrir('/e/souches/')
        lien = page.locator('a.evitement')
        self.assertLess(lien.bounding_box()['y'] + lien.bounding_box()['height'], 0)        # hors de vue au repos
        page.keyboard.press('Tab')
        expect(lien).to_be_focused()
        expect(lien).to_have_text('Aller au contenu')
        self.assertGreaterEqual(lien.bounding_box()['y'], 0)                                 # en vue avec le clavier
        self.assertTrue(page.evaluate(ARRET)['cerne'])
        page.keyboard.press('Enter')
        expect(page.locator('#contenu')).to_be_focused()
        self.assertEqual(self.chemin(page), '/e/souches/#contenu')
        page.keyboard.press('Tab')                                                           # l'arrêt suivant : la page
        expect(page.locator('.page').locator(COMMANDES).first).to_be_focused()

    def test_le_clavier_parcourt_le_cadre_une_liste_et_une_fiche(self):
        page = self.ouvrir('/e/souches/')
        cadre = self.arrets(page, 7)
        self.assertEqual([arret['quoi'] for arret in cadre[:6]],
                         ['a.evitement', 'button.bascule', 'a.marque', 'summary', 'summary', 'input.cherche-menu'])
        self.assertEqual([arret['texte'] for arret in cadre[3:5]], ['Favoris', self.utilisateur.username])
        self.assertEqual(cadre[6]['quoi'], 'summary')                                        # puis les modules du menu
        for adresse, attendus in (('/e/souches/', {'a.btn.primaire', 'input', 'summary.btn'}),
                                  (f'/e/commandes-achat/{self.commande.pk}/', {'a.btn', 'summary.btn', 'button'})):
            self.aller(page, adresse)
            page.keyboard.press('Tab')
            page.keyboard.press('Enter')                                                     # droit au contenu
            contenu = self.arrets(page, 14)
            for arret in cadre + contenu:
                self.assertTrue(arret['visible'] and arret['cerne'], (adresse, arret))
            self.assertEqual([arret for arret in contenu if not arret['dans']], [], adresse)
            self.assertLessEqual(attendus, {arret['quoi'] for arret in contenu}, (adresse, contenu))

    def test_les_animations_se_coupent_si_le_systeme_le_demande(self):
        page = self.ouvrir('/', largeur=600)
        duree = "getComputedStyle(document.querySelector('nav.menu')).transitionDuration"
        self.assertNotEqual(page.evaluate(duree), '0s')                                      # le tiroir glisse
        page.emulate_media(reduced_motion='reduce')
        self.assertEqual(page.evaluate(duree), '0s')

    def test_a_l_impression_le_cadre_et_les_outils_disparaissent(self):
        for adresse, caches in (('/e/souches/', ('tr.recherche', '.recherche-liste')),
                                (f'/e/commandes-achat/{self.commande.pk}/', ('.lateral', '.ajout'))):
            page = self.ouvrir(adresse)
            for cache in caches:                                   # présents — un volet d'ajout attend dans son onglet
                self.assertGreater(page.locator(cache).count(), 0, (adresse, cache))
            page.emulate_media(media='print')
            for cache in ('a.evitement', 'header.haut', 'nav.menu', 'nav.onglets', '.barre-outils .btn') + caches:
                expect(page.locator(f'{cache}:visible')).to_have_count(0)
            expect(page.locator('.page h1')).to_be_visible()                                  # le titre reste
            expect(page.locator('.page table').first).to_be_visible()

    # ------------------------------------------------------------------ sans script

    def test_sans_script_tout_reste_utilisable(self):
        Favori.objects.create(utilisateur=self.utilisateur, titre='Mes souches', url='/e/souches/?q=fac', ordre=1)
        page = self.ouvrir('/e/souches/', script=False)
        self.assertIsNone(page.locator('html').get_attribute('class'))
        expect(page.locator('.haut .bascule')).to_be_hidden()            # sans script, pas de commande sans effet
        expect(page.locator('.cherche-menu')).to_be_hidden()
        # les menus sont des <details> : ils s'ouvrent, et mènent aux pages complètes
        page.locator('details.favoris summary').click()
        page.locator('details.favoris a', has_text='Mes favoris').click()
        page.wait_for_url('**/interface/favoris/')
        expect(page.locator('ol.favoris li a').first).to_have_text('Mes souches')
        # le menu des modules se déploie groupe par groupe
        page.locator('nav.menu details.groupe summary', has_text='Paramétrage').click()
        page.locator('nav.menu a.item', has_text='Souches de numérotation').click()
        page.wait_for_url('**/e/souches/')
        # la recherche : on saisit, on valide
        page.locator('input[name=q]').fill('FAC')
        page.locator('input[name=q]').press('Enter')
        page.wait_for_url('**/e/souches/?**q=FAC**')
        # un onglet se ferme par sa croix
        self.aller(page, '/e/centres-cout/')
        expect(page.locator('nav.onglets .onglet')).to_have_count(3)
        page.locator('nav.onglets .onglet.courant .croix').click()
        expect(page.locator('nav.onglets .onglet')).to_have_count(2)
        # la fiche montre tous ses volets, l'un sous l'autre
        self.aller(page, f'/e/commandes-achat/{self.commande.pk}/')
        volets = page.locator('section.feuillet')
        self.assertGreaterEqual(volets.count(), 3)
        expect(page.locator('section.feuillet:visible')).to_have_count(volets.count())
        expect(page.locator('.volets')).to_have_count(0)

    def test_sans_script_le_menu_reste_dans_la_page_sur_petit_ecran(self):
        page = self.ouvrir('/e/souches/', largeur=600, script=False)
        expect(page.locator('nav.menu')).to_be_visible()
        expect(page.locator('nav.menu details.groupe summary').first).to_be_visible()

    def test_si_le_script_ne_se_charge_pas_la_page_reste_celle_sans_script(self):
        page = self.ouvrir('/', largeur=600)
        page.route(re.compile(r'/kode\.js(\?|$)'), lambda route: route.abort())    # l'adresse porte une empreinte
        self.aller(page, '/e/souches/')
        expect(page.locator('html')).not_to_have_class(re.compile(r'\bjs\b'))
        expect(page.locator('nav.menu')).to_be_visible()                 # pas de tiroir sans rien pour l'ouvrir
        expect(page.locator('.haut .bascule')).to_be_hidden()
        self.erreurs.clear()                                             # l'échec du réseau est voulu
