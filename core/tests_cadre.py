"""Le cadre de l'écran, à la manière d'Axelor : barre du haut, menu des modules à icônes, entrée active du menu.

Le cadre ne coûte aucune requête et n'écrit aucun mot dont un autre essai vérifie l'absence : une commande que
l'utilisateur ne peut pas employer n'est pas affichée.
"""
import re
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase

from core import icones
from core.crud import GROUPES, entree_active
from core.models import Souche
from core.templatetags.interface import icone_groupe

RACINE = Path(__file__).resolve().parent.parent
MOTS_RESERVES = ('Approuver', 'Modifier', 'Annuler', 'Comptabiliser', 'Recalculer', 'Régulariser', 'Soumettre', 'FCFA',
                 'œuvre', '<svg')


def requete_de(utilisateur, chemin='/'):
    requete = RequestFactory().get(chemin)
    requete.user = utilisateur
    return requete


def cadre(utilisateur, **contexte):
    """Le cadre seul : `base.html` sans contenu, avec un menu vide sauf indication."""
    return render_to_string('base.html', {'menu': [], 'actif': None, **contexte}, request=requete_de(utilisateur))


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.chef = User.objects.create_superuser('chef', password='x', first_name='Awa', last_name='Koné')
        cls.souche = Souche.objects.order_by('pk').first()

    def setUp(self):
        self.client.force_login(self.chef)


class Menu(Base):
    def test_l_entree_active_est_le_plus_long_prefixe(self):
        menu = [('G', [('A', '/gestion/'), ('B', '/gestion/resultat/')]), ('H', [('C', '/e/souches/'), ('D', '/')])]
        for chemin, attendu in (('/gestion/resultat/', '/gestion/resultat/'), ('/gestion/budget/3/', '/gestion/'),
                                ('/gestion/', '/gestion/'), ('/e/souches/12/modifier/', '/e/souches/'), ('/', None),
                                ('/ailleurs/', None), ('/e/souches-bis/', None)):
            self.assertEqual(entree_active(menu, chemin), attendu, chemin)

    def test_l_entree_du_menu_reste_marquee_sur_la_fiche(self):
        page = self.client.get(f'/e/souches/{self.souche.pk}/')
        self.assertEqual(page.context['actif'], '/e/souches/')
        self.assertContains(page, '<a class="item actif" href="/e/souches/" aria-current="page">')
        menu = page.content.decode().split('<nav class="menu"')[1].split('</nav>')[0]
        self.assertEqual(menu.count('aria-current="page"'), 1)

    def test_seul_le_groupe_de_l_ecran_courant_est_ouvert(self):
        fiche = self.client.get(f'/e/souches/{self.souche.pk}/').content.decode()
        self.assertEqual(len(re.findall(r'<details class="groupe" open>', fiche)), 1)
        ouvert = re.search(r'<details class="groupe" open>.*?</details>', fiche, re.S).group(0)
        self.assertIn('href="/e/souches/"', ouvert)
        accueil = self.client.get('/').content.decode()
        self.assertEqual(len(re.findall(r'<details class="groupe" open>', accueil)), 0)
        self.assertGreater(len(re.findall(r'<details class="groupe">', accueil)), 5)

    def test_la_forme_du_menu_ne_change_pas(self):
        menu = self.client.get('/').context['menu']
        self.assertTrue(menu)
        for groupe, entrees in menu:
            self.assertIn(groupe, GROUPES)
            self.assertTrue(entrees)
            for titre, url in entrees:
                self.assertIsInstance(titre, str)
                self.assertTrue(url.startswith('/'), url)

    def test_chaque_groupe_porte_son_icone(self):
        page = self.client.get('/').content.decode()
        for groupe, _entrees in self.client.get('/').context['menu']:
            self.assertIn(f'<summary><i class="ic ic-{icones.GROUPES[groupe]}" aria-hidden="true"></i>'
                          f'<span>{groupe}</span></summary>', page)

    def test_le_menu_du_compte(self):
        simple = User.objects.create_user('simple', password='x')
        gerant = User.objects.create_user('gerant', password='x', is_staff=True)
        for utilisateur, administre in ((simple, False), (gerant, True), (self.chef, True)):
            page = cadre(utilisateur)
            self.assertIn('<a href="/notifications/">Mes notifications</a>', page)
            self.assertIn('Déconnexion</button>', page)
            self.assertEqual('<a href="/admin/">Utilisateurs et profils</a>' in page, administre, utilisateur)
        self.assertIn('<span>Awa Koné</span>', cadre(self.chef))
        self.assertIn('<span>simple</span>', cadre(simple))

    def test_le_menu_replie_est_rendu_par_le_serveur(self):
        self.assertContains(self.client.get('/'), '<body>')
        self.client.cookies['kode_menu'] = 'replie'
        self.assertContains(self.client.get('/'), '<body class="menu-replie">')
        self.client.cookies['kode_menu'] = 'autre'
        self.assertContains(self.client.get('/'), '<body>')

    def test_le_cadre_n_ecrit_aucun_mot_reserve(self):
        page = cadre(User.objects.create_user('gerante', password='x', is_staff=True))
        self.assertIn('<header class="haut">', page)
        for mot in MOTS_RESERVES:
            self.assertNotIn(mot, page)

    def test_les_messages_gardent_leur_balisage(self):
        from django.contrib import messages
        requete = requete_de(self.chef)
        requete._messages = mock.Mock(__iter__=lambda s: iter([mock.Mock(tags='success', __str__=lambda s: 'Fait.')]),
                                      __len__=lambda s: 1)
        self.assertTrue(messages)                                   # le module reste employé par le gabarit
        page = render_to_string('base.html', {'menu': [], 'actif': None}, request=requete)
        self.assertIn('<ul class="messages"><li class="success">Fait.</li></ul>', page)

    def test_le_titre_de_la_page(self):
        self.assertContains(self.client.get('/e/souches/'), '<title>Souches de numérotation — ERP KODE</title>')

    def test_le_cadre_charge_le_script_en_differe(self):
        page = self.client.get('/e/souches/').content.decode()
        entete = page[:page.index('</head>')]
        # la classe `js` est posée avant le premier affichage, et retirée si le script ne se charge pas :
        # la page est alors celle « sans script », où tout reste utilisable
        self.assertIn("<script>document.documentElement.className='js'</script>", entete)
        self.assertIn('<script src="/static/kode.js" defer onerror="document.documentElement.className=\'\'"></script>',
                      entete)
        self.assertEqual(page.count('<script'), 2)


class Icones(SimpleTestCase):
    LIVREE = RACINE / 'core' / 'static' / 'icones.css'
    FEUILLE = LIVREE.read_text(encoding='utf-8') if LIVREE.exists() else ''

    def definies(self):
        return set(re.findall(r'\.ic-([a-z0-9-]+)\{', self.FEUILLE))

    def test_chaque_groupe_du_menu_a_son_icone(self):
        for groupe in GROUPES:
            self.assertIn(icones.GROUPES[groupe], icones.ICONES, groupe)
            self.assertEqual(icone_groupe(groupe), icones.GROUPES[groupe])
        self.assertEqual(icone_groupe('Groupe inconnu'), icones.DEFAUT)
        self.assertIn(icones.DEFAUT, icones.ICONES)

    def test_la_feuille_livree_definit_les_icones_declarees(self):
        self.assertEqual(self.definies(), set(icones.ICONES))
        self.assertNotIn('<', self.FEUILLE)                         # les dessins sont encodés : aucune balise
        self.assertTrue((RACINE / 'core/static/icones-LICENCE.txt').read_text().startswith('The MIT License (MIT)'))

    def test_chaque_icone_employee_est_definie(self):
        fichiers = [*RACINE.glob('*/templates/**/*.html'), *RACINE.glob('core/static/*.js')]
        self.assertGreater(len(fichiers), 100)
        employees = {nom for f in fichiers for nom in re.findall(r'\bic-([a-z0-9-]+)', f.read_text())}
        self.assertTrue(employees)
        self.assertEqual(employees - self.definies(), set())

    def dossier(self, **dessins):
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for nom, contenu in dessins.items():
            (dossier / f'{nom.replace("_", "-")}.svg').write_text(contenu)
        return dossier

    PLUS = ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" class="bi bi-plus-lg" '
            'viewBox="0 0 16 16">\n  <path fill-rule="evenodd" d="M8 2a.5.5 0 0 1 .5.5v5h5a.5.5 0 0 1 0 1h-5v5a.5.5 '
            '0 0 1-1 0v-5h-5a.5.5 0 0 1 0-1h5v-5A.5.5 0 0 1 8 2"/>\n</svg>\n')
    MAISON = ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" class="bi bi-house" '
              'viewBox="0 0 16 16">\n  <path d="M8.707 1.5a1 1 0 0 0-1.414 0z"/>\n  <path d="M2 2h1v1H2z"/>\n</svg>\n')

    def test_la_feuille_se_construit_depuis_les_dessins(self):
        dossier = self.dossier(plus_lg=self.PLUS, house=self.MAISON, autre='<svg>ignoré</svg>')
        with mock.patch.dict(icones.ICONES, {'plus': 'plus-lg', 'maison': 'house'}, clear=True):
            feuille = icones.feuille(dossier)
        self.assertEqual(re.findall(r'\.ic-([a-z0-9-]+)\{', feuille), ['maison', 'plus'])       # ordre alphabétique
        self.assertIn('.ic{', feuille)
        self.assertIn(".ic-plus{--i:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
                      "viewBox='0 0 16 16'%3E%3Cpath fill-rule='evenodd' d='M8 2a.5.5 0 0 1 .5.5v5h5a.5.5 0 0 1 0 1h-5"
                      "v5a.5.5 0 0 1-1 0v-5h-5a.5.5 0 0 1 0-1h5v-5A.5.5 0 0 1 8 2'/%3E%3C/svg%3E\")}", feuille)
        self.assertIn("%3Cpath d='M8.707 1.5a1 1 0 0 0-1.414 0z'/%3E%3Cpath d='M2 2h1v1H2z'/%3E", feuille)
        self.assertNotIn('ignoré', feuille)
        self.assertNotIn('<', feuille)

    def test_un_dessin_qui_n_est_pas_un_simple_trace_est_refuse(self):
        tete = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
        for corps in ('<script>alert(1)</script>', '<path d="M0 0"/><script>alert(1)</script>',
                      '<image href="https://ailleurs.example/x.png"/>', '<use href="#a"/>',
                      '<path d="M0 0" onclick="alert(1)"/>',
                      '<path d="M0 0" style="fill:url(https://ailleurs.example)"/>',
                      '<path d="M0 0"/><foreignObject><b>x</b></foreignObject>', '', 'texte'):
            with self.assertRaises(ValueError, msg=corps):
                icones.dessin(tete + corps + '</svg>')
        for texte in ('', '<html></html>', '<svg onload="alert(1)" xmlns="http://www.w3.org/2000/svg" '
                      'viewBox="0 0 16 16"><path d="M0 0"/></svg>',
                      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M0 0"/></svg>'):
            with self.assertRaises(ValueError, msg=texte):
                icones.dessin(texte)
        self.assertEqual(icones.dessin(self.MAISON),
                         "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
                         "<path d='M8.707 1.5a1 1 0 0 0-1.414 0z'/><path d='M2 2h1v1H2z'/></svg>")

    def test_la_commande_ecrit_la_feuille(self):
        dossier = self.dossier(plus_lg=self.PLUS, house=self.MAISON)
        sortie = dossier / 'feuille.css'
        with mock.patch.dict(icones.ICONES, {'plus': 'plus-lg', 'maison': 'house'}, clear=True):
            call_command('icones', str(dossier), sortie=str(sortie), verbosity=0)
            self.assertEqual(sortie.read_text(), icones.feuille(dossier))
        with mock.patch.dict(icones.ICONES, {'absente': 'pas-la'}, clear=True):
            with self.assertRaisesMessage(CommandError, 'pas-la.svg'):
                call_command('icones', str(dossier), sortie=str(sortie), verbosity=0)
        (dossier / 'house.svg').write_text('<svg><script>x</script></svg>')
        with mock.patch.dict(icones.ICONES, {'maison': 'house'}, clear=True):
            with self.assertRaisesMessage(CommandError, 'house.svg'):
                call_command('icones', str(dossier), sortie=str(sortie), verbosity=0)


class Script(SimpleTestCase):
    """`kode.js`, le script d'appoint : ses comportements sont essayés dans un navigateur (`tests_navigateur.py`)."""

    def test_le_script_est_livre_et_seul_le_cadre_le_charge(self):
        script = (RACINE / 'core' / 'static' / 'kode.js').read_text(encoding='utf-8')
        self.assertIn("'use strict';", script)
        self.assertNotRegex(script, r'\b(import|require)\b')              # aucune dépendance
        self.assertIn("{% static 'kode.js' %}", (RACINE / 'core/templates/base.html').read_text(encoding='utf-8'))
        for gabarit in ('core/templates/connexion.html', 'core/templates/impression.html',
                        'rh/templates/rh/borne.html'):
            self.assertNotIn('kode.js', (RACINE / gabarit).read_text(encoding='utf-8'), gabarit)


class Feuilles(SimpleTestCase):
    """Deux feuilles : `kode.css` pour l'interface ; `papier.css`, l'ancienne, figée, pour l'imprimé et la borne."""
    STATIQUE = RACINE / 'core' / 'static'

    def test_les_documents_imprimes_et_la_borne_gardent_leur_feuille(self):
        for gabarit in ('core/templates/impression.html', 'rh/templates/rh/borne.html'):
            source = (RACINE / gabarit).read_text(encoding='utf-8')
            self.assertIn("{% static 'papier.css' %}", source, gabarit)
            self.assertNotIn('kode.css', source, gabarit)

    def test_la_feuille_de_papier_habille_les_documents_et_la_borne(self):
        papier = (self.STATIQUE / 'papier.css').read_text(encoding='utf-8')
        for regle in ('.feuille{', '.outils{', 'body.borne{'):
            self.assertIn(regle, papier)

    def test_les_fichiers_cites_par_la_feuille_de_l_interface_sont_livres(self):
        cites = re.findall(r'url\(([^)]+)\)', (self.STATIQUE / 'kode.css').read_text(encoding='utf-8'))
        self.assertEqual(sorted(cites), ['polices/source-sans-3-latin-ext.woff2', 'polices/source-sans-3-latin.woff2'])
        for chemin in cites:
            self.assertTrue((self.STATIQUE / chemin).is_file(), chemin)
        licence = (self.STATIQUE / 'polices' / 'LICENCE-source-sans-3.txt').read_text(encoding='utf-8')
        self.assertIn('SIL Open Font License', licence)
