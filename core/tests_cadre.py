"""Le cadre de l'écran, à la manière d'Axelor : barre du haut, menu des modules à icônes, entrée active du menu.

Le cadre ne coûte aucune requête et n'écrit aucun mot dont un autre essai vérifie l'absence : une commande que
l'utilisateur ne peut pas employer n'est pas affichée.
"""
import hashlib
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
from core.templatetags.interface import icone_groupe, statique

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

    def test_le_cadre_commence_par_un_lien_vers_le_contenu(self):
        # § 5.7 : au clavier, le premier arrêt saute la barre du haut, le menu et les onglets
        page = self.client.get('/e/souches/').content.decode()
        corps = page[page.index('<body'):]
        self.assertTrue(corps[corps.index('>') + 1:].lstrip().startswith(
            '<a class="evitement" href="#contenu">Aller au contenu</a>'), corps[:200])
        cible = '<a id="contenu" tabindex="-1"></a>'
        self.assertEqual(page.count(cible), 1)
        self.assertLess(page.index('<nav class="onglets"'), page.index(cible))      # après les onglets,
        self.assertLess(page.index(cible), page.index('<div class="page">'))        # juste avant la page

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
        self.assertRegex(entete, r'<script src="/static/kode\.js\?v=[0-9a-f]{10}" defer '
                                 r'onerror="document\.documentElement\.className=\'\'"></script>')
        self.assertEqual(page.count('<script'), 2)

    def test_les_fichiers_du_cadre_portent_l_empreinte_de_leur_contenu(self):
        """Un navigateur garde une feuille en cache sous son adresse : l'adresse change quand le fichier change, et
        la page d'après la mise à jour ne s'habille pas de l'ancienne feuille."""
        def adresse(nom):
            empreinte = hashlib.sha1((RACINE / 'core' / 'static' / nom).read_bytes()).hexdigest()[:10]
            return f'/static/{nom}?v={empreinte}'
        page = self.client.get('/e/souches/').content.decode()
        entete = page[:page.index('</head>')]
        self.assertIn(f'<link rel="stylesheet" href="{adresse("kode.css")}">'
                      f'<link rel="stylesheet" href="{adresse("icones.css")}">', entete)
        self.assertIn(f'<script src="{adresse("kode.js")}" defer', entete)
        self.client.logout()
        self.assertContains(self.client.get('/connexion/'), f'<link rel="stylesheet" href="{adresse("kode.css")}">')

    def test_l_empreinte_d_un_fichier_suit_son_contenu(self):
        with tempfile.TemporaryDirectory() as dossier, self.settings(STATICFILES_DIRS=[dossier]):
            feuille = Path(dossier) / 'essai-empreinte.css'
            feuille.write_text('a{color:red}', encoding='utf-8')
            avant = statique('essai-empreinte.css')
            self.assertRegex(avant, r'^/static/essai-empreinte\.css\?v=[0-9a-f]{10}$')
            self.assertEqual(statique('essai-empreinte.css'), avant)             # stable tant que le fichier l'est
            feuille.write_text('a{color:blue}', encoding='utf-8')
            self.assertNotEqual(statique('essai-empreinte.css'), avant)
        self.assertEqual(statique('introuvable.css'), '/static/introuvable.css')  # servi d'ailleurs : l'adresse seule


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
        self.assertIn("{% statique 'kode.js' %}", (RACINE / 'core/templates/base.html').read_text(encoding='utf-8'))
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

    def gabarits_de_l_interface(self):
        """Le nom et la source de chaque gabarit habillé par `kode.css` : ni un document imprimé, ni la borne."""
        for gabarit in sorted(RACINE.glob('*/templates/**/*.html')):
            source = gabarit.read_text(encoding='utf-8')
            papier = "{% extends 'impression.html' %}" in source or gabarit.name in ('impression.html', 'borne.html')
            if not papier:
                yield gabarit.name, source

    def test_aucun_gabarit_de_l_interface_ne_pose_de_couleur_en_dur(self):
        # § 5.6 : une seule palette, celle de `kode.css` — une couleur écrite dans une page échapperait au thème
        vus = 0
        for nom, source in self.gabarits_de_l_interface():
            vus += 1
            for style in re.findall(r'style="([^"]*)"', source):
                self.assertIsNone(re.search(r'#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(', style), (nom, style))
        self.assertGreater(vus, 90)

    def test_dans_un_tableau_ecrit_a_la_main_la_cellule_d_un_numero_porte_la_classe_code(self):
        # un numéro de document ou un code, seul dans sa cellule — lié ou non — ne se coupe pas au trait d'union
        seul = re.compile(r'(?:\{\{ *(?:[\w.]*[._])?(?:numero|code) *\}\})+')
        oublis, vues = [], 0
        for nom, source in self.gabarits_de_l_interface():
            for attributs, contenu in re.findall(r'<td\b([^>]*)>((?:(?!</?td\b).)*?)</td>', source, re.S):
                if seul.fullmatch(re.sub(r'\{%.*?%\}|</?a\b[^>]*>', '', contenu).strip()):
                    vues += 1
                    if 'class="code"' not in attributs:
                        oublis.append((nom, contenu[:60]))
        self.assertEqual(oublis, [])
        self.assertGreater(vues, 15)

    def test_dans_un_tableau_ecrit_a_la_main_un_numero_accompagne_ne_se_coupe_pas_non_plus(self):
        # « OT-2026-0015 » suivi de « Garage », une suite de factures, un numéro dans une phrase : la cellule n'est
        # plus celle d'un numéro seul — c'est alors le numéro lui-même qui porte la classe « code » (ou « badge »)
        numero = re.compile(r'\{\{ *(?:[\w.]*[._])?numero(?:\|[^}]*)? *\}\}')
        protege = re.compile(r'<(span|a)\b[^>]*class="[^"]*\b(?:code|badge)\b[^"]*"[^>]*>.*?</\1>', re.S)
        oublis, vues = [], 0
        for nom, source in self.gabarits_de_l_interface():
            for attributs, contenu in re.findall(r'<td\b([^>]*)>((?:(?!</?td\b).)*?)</td>', source, re.S):
                if not numero.search(re.sub(r'<[^>]*>', '', contenu)):       # ni dans la cellule, ni hors d'un attribut
                    continue
                vues += 1
                a_nu = re.sub(r'<[^>]*>', '', protege.sub('', contenu))
                if 'class="code"' not in attributs and numero.search(a_nu):
                    oublis.append((nom, contenu[:70]))
        self.assertEqual(oublis, [])
        self.assertGreater(vues, 25)

    def test_les_fichiers_cites_par_la_feuille_de_l_interface_sont_livres(self):
        cites = re.findall(r'url\(([^)]+)\)', (self.STATIQUE / 'kode.css').read_text(encoding='utf-8'))
        self.assertEqual(sorted(cites), ['polices/source-sans-3-latin-ext.woff2', 'polices/source-sans-3-latin.woff2'])
        for chemin in cites:
            self.assertTrue((self.STATIQUE / chemin).is_file(), chemin)
        licence = (self.STATIQUE / 'polices' / 'LICENCE-source-sans-3.txt').read_text(encoding='utf-8')
        self.assertIn('SIL Open Font License', licence)


def _luminance(couleur):
    def lineaire(composante):
        return composante / 12.92 if composante <= 0.03928 else ((composante + 0.055) / 1.055) ** 2.4
    rouge, vert, bleu = (lineaire(int(couleur[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * rouge + 0.7152 * vert + 0.0722 * bleu


def contraste(a, b):
    """Le rapport de contraste du WCAG 2 entre deux couleurs écrites `#rrggbb`."""
    claire, sombre = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (claire + 0.05) / (sombre + 0.05)


class Contrastes(SimpleTestCase):
    """§ 5.7 : tout texte de l'interface se lit sur son fond — au moins 4,5 pour 1, le niveau AA du WCAG.

    La règle est tenue pour la feuille entière, sans inventaire des écrans : chaque couleur de texte sombre sur
    chaque fond clair que la feuille pose, le blanc sur chaque fond sombre, et chaque couple posé par une même règle.
    """
    AA = 4.5
    PARTAGE = 0.179                             # luminance où le noir et le blanc se lisent aussi bien l'un que l'autre
    HORS_COULEUR = {'inherit', 'none', '#111a2766'}     # le voile du tiroir, translucide, ne porte aucun texte

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        feuille = re.sub(r'/\*.*?\*/', '', (RACINE / 'core/static/kode.css').read_text(encoding='utf-8'), flags=re.S)
        variables = dict(re.findall(r'--([\w-]+):([^;}]+)', re.search(r':root\{([^}]*)\}', feuille).group(1)))

        def couleur(valeur):
            valeur = valeur.strip()
            while re.fullmatch(r'var\(--[\w-]+\)', valeur):
                valeur = variables[valeur[6:-1]].strip()
            if re.fullmatch(r'#[0-9a-f]{3}', valeur):
                valeur = '#' + ''.join(2 * chiffre for chiffre in valeur[1:])
            return valeur

        cls.textes, cls.fonds, cls.couples, cls.autres = {}, {}, [], set()
        for selecteur, corps in re.findall(r'([^{}]+)\{([^{}]*)\}', feuille):
            selecteur = ' '.join(selecteur.split())
            poses = {}
            for declaration in corps.split(';'):
                nom, _, valeur = declaration.partition(':')
                if nom.strip() in ('color', 'background', 'background-color'):
                    lue = couleur(valeur)
                    if re.fullmatch(r'#[0-9a-f]{6}', lue):
                        poses['texte' if nom.strip() == 'color' else 'fond'] = lue
                    else:
                        cls.autres.add(lue)
            if 'texte' in poses:
                cls.textes.setdefault(poses['texte'], selecteur)
            if 'fond' in poses:
                cls.fonds.setdefault(poses['fond'], selecteur)
            if len(poses) == 2:
                cls.couples.append((poses['texte'], poses['fond'], selecteur))

    def faibles(self, couples):
        return [f'{texte} sur {fond} ({ou}) : {contraste(texte, fond):.2f}' for texte, fond, ou in couples
                if contraste(texte, fond) < self.AA]

    def test_le_calcul_est_celui_du_wcag(self):
        self.assertAlmostEqual(contraste('#000000', '#ffffff'), 21, places=2)
        self.assertAlmostEqual(contraste('#ffffff', '#767676'), 4.54, places=2)      # le gris témoin du niveau AA

    def test_la_feuille_ne_pose_que_des_couleurs_que_l_essai_sait_lire(self):
        self.assertEqual(self.autres, self.HORS_COULEUR)

    def test_chaque_texte_sombre_se_lit_sur_chaque_fond_clair(self):
        textes = [t for t in self.textes if _luminance(t) < self.PARTAGE]
        fonds = [f for f in self.fonds if _luminance(f) >= self.PARTAGE]
        self.assertGreaterEqual(len(textes), 8)                  # la palette : texte, encre, doux, accent, ok, att, ko…
        self.assertGreaterEqual(len(fonds), 8)                   # papier, fond, creux et les fonds des états
        self.assertEqual(self.faibles((t, f, f'{self.textes[t]} ; {self.fonds[f]}') for t in textes for f in fonds), [])

    def test_le_blanc_se_lit_sur_chaque_fond_sombre(self):
        sombres = [f for f in self.fonds if _luminance(f) < self.PARTAGE]
        self.assertIn('#ffffff', self.textes)
        self.assertGreaterEqual(len(sombres), 3)                 # l'accent, son survol, l'état refusé
        self.assertEqual(self.faibles(('#ffffff', f, self.fonds[f]) for f in sombres), [])

    def test_chaque_couple_pose_par_une_meme_regle_se_lit(self):
        self.assertGreaterEqual(len(self.couples), 15)
        self.assertEqual(self.faibles(self.couples), [])
