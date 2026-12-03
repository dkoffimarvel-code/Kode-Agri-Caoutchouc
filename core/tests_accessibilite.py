"""Ce qu'un lecteur d'écran trouve sur chaque page (§ 5.7) : le nom de chaque champ et de chaque commande.

Les pages du menu, puis la liste, la fiche et la saisie de chaque écran : aucun champ sans étiquette, aucune commande
sans nom, aucun identifiant en double, un seul titre par page du cadre.
"""
from collections import Counter
from html.parser import HTMLParser

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.crud import REGISTRE


class Lecture(HTMLParser):
    """Une page lue sans la voir : ses champs sans étiquette, ses commandes sans nom, ses identifiants en double.

    Un champ est nommé par l'étiquette qui l'entoure, par celle qui le désigne (`for`), ou par lui-même (`aria-label`,
    `aria-labelledby`, `title`) — jamais par son seul texte indicatif, qui s'efface à la saisie. Une commande — lien,
    bouton, titre d'un volet — est nommée par son texte, par l'image qu'elle porte, ou par elle-même.
    """
    MUETS = {'hidden', 'submit', 'button', 'image', 'reset'}      # ce qu'un `input` de ces types n'a pas à étiqueter
    NOMS = ('aria-label', 'aria-labelledby', 'title')

    def __init__(self, contenu):
        super().__init__(convert_charrefs=True)
        self.champs, self.designes, self.identifiants = [], set(), Counter()
        self.etiquettes, self.ouvertes, self.sans_nom, self.titres = 0, [], [], 0
        self.feed(contenu)
        self.close()
        self.sans_etiquette = [champ for champ, cle, nomme in self.champs
                               if not nomme and (not cle or cle not in self.designes)]
        self.doubles = sorted(cle for cle, nombre in self.identifiants.items() if nombre > 1)

    def handle_starttag(self, balise, attributs):
        a = dict(attributs)
        nomme = any((a.get(nom) or '').strip() for nom in self.NOMS)
        decrit = balise + ''.join(f'[{cle}={a[cle]}]' for cle in ('name', 'href', 'class') if a.get(cle))
        if a.get('id'):
            self.identifiants[a['id']] += 1
        if balise == 'label':
            self.etiquettes += 1
            self.designes.add(a.get('for') or '')
        elif balise == 'h1':
            self.titres += 1
        elif balise in ('select', 'textarea') or balise == 'input' and a.get('type', 'text') not in self.MUETS:
            self.champs.append((decrit, a.get('id'), nomme or self.etiquettes > 0))
        elif balise == 'input' and a.get('type') in ('submit', 'button', 'reset') and not (nomme or a.get('value')):
            self.sans_nom.append(decrit)
        elif balise in ('button', 'summary') or balise == 'a' and 'href' in a:
            self.ouvertes.append([balise, decrit, nomme])
        elif balise == 'img' and self.ouvertes and (a.get('alt') or '').strip():
            self.ouvertes[-1][2] = True

    def handle_endtag(self, balise):
        if balise == 'label':
            self.etiquettes = max(self.etiquettes - 1, 0)
        elif self.ouvertes and self.ouvertes[-1][0] == balise:
            _balise, decrit, nomme = self.ouvertes.pop()
            if not nomme:
                self.sans_nom.append(decrit)

    def handle_data(self, texte):
        if self.ouvertes and texte.strip():
            self.ouvertes[-1][2] = True


class Lire(SimpleTestCase):
    """La lecture elle-même : ce qu'elle tient pour nommé, ce qu'elle relève."""

    def lire(self, contenu):
        lecture = Lecture(contenu)
        return lecture.sans_etiquette, lecture.sans_nom, lecture.doubles

    def test_un_champ_est_nomme_par_son_etiquette_ou_par_lui_meme(self):
        for contenu in ('<label for="a">Motif</label><input id="a" name="motif">',
                        '<input id="a" name="motif"><label for="a">Motif</label>',
                        '<label>Motif <input name="motif"></label>',
                        '<label>Usine <select name="usine"><option>Toutes</option></select></label>',
                        '<input name="motif" aria-label="Motif">', '<select name="usine" title="Usine"></select>',
                        '<textarea name="avis" aria-labelledby="titre"></textarea>',
                        '<input type="hidden" name="jeton"><input type="submit" value="Envoyer">'):
            self.assertEqual(self.lire(contenu), ([], [], []), contenu)

    def test_un_champ_sans_etiquette_est_releve(self):
        for contenu, champ in (('<label>Motif</label><input name="motif">', 'input[name=motif]'),
                               ('Du <input type="date" name="du">', 'input[name=du]'),
                               ('<input name="q" placeholder="Chercher">', 'input[name=q]'),
                               ('<label for="b">Motif</label><input id="a" name="motif">', 'input[name=motif]'),
                               ('<input name="motif" aria-label=" ">', 'input[name=motif]'),
                               ('<select name="usine" class="large"></select>', 'select[name=usine][class=large]'),
                               ('<label>Avis</label><textarea name="avis"></textarea>', 'textarea[name=avis]')):
            self.assertEqual(self.lire(contenu), ([champ], [], []), contenu)

    def test_une_commande_est_nommee_par_son_texte_son_image_ou_par_elle_meme(self):
        for contenu in ('<a href="/x/">Ouvrir</a>', '<button><i class="ic"></i>Enregistrer</button>',
                        '<button aria-label="Fermer"><i class="ic"></i></button>', '<a href="/x/" title="Aide"></a>',
                        '<a href="/"><img src="logo.svg" alt="KODE"></a>', '<summary><span>Favoris</span></summary>',
                        '<a>ancre sans adresse</a><a></a>'):
            self.assertEqual(self.lire(contenu), ([], [], []), contenu)

    def test_une_commande_sans_nom_est_relevee(self):
        for contenu, commande in (('<a href="/x/"><i class="ic ic-aide"></i></a>', 'a[href=/x/]'),
                                  ('<button class="croix"> </button>', 'button[class=croix]'),
                                  ('<summary><i class="ic"></i></summary>', 'summary'),
                                  ('<a href="/"><img src="logo.svg" alt=""></a>', 'a[href=/]'),
                                  ('<input type="submit">', 'input'),
                                  ('<button><i></i></button><a href="/y/">Suite</a>', 'button')):
            self.assertEqual(self.lire(contenu), ([], [commande], []), contenu)

    def test_un_identifiant_en_double_est_releve(self):
        self.assertEqual(self.lire('<p id="a"></p><p id="b"></p><p id="a"></p>'), ([], [], ['a']))


class Pages(TestCase):
    """Chaque page de l'ERP, lue par l'administrateur sur la base de démonstration."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.chef = User.objects.create_superuser('chef', password='x')

    def setUp(self):
        self.client.force_login(self.chef)
        self.defauts, self.lues = {}, 0

    def lire(self, adresse):
        """Relève les défauts de la page ; False si elle n'est pas offerte."""
        page = self.client.get(adresse)
        if page.status_code != 200:
            self.assertIn(page.status_code, (302, 403, 404), adresse)
            return False
        contenu = page.content.decode()
        lecture = Lecture(contenu)
        titres = [] if lecture.titres == 1 or '<header class="haut">' not in contenu else [f'{lecture.titres} titres']
        defauts = lecture.sans_etiquette + lecture.sans_nom + lecture.doubles + titres
        if defauts:
            self.defauts[adresse] = defauts
        self.lues += 1
        return True

    def bilan(self):
        """Les défauts relevés, une page par ligne : le message de l'essai qui échoue."""
        return '\n' + '\n'.join(f'{adresse} : {", ".join(defauts)}' for adresse, defauts in self.defauts.items())

    def test_les_pages_du_menu(self):
        menu = self.client.get('/').context['menu']
        adresses = [adresse for _groupe, entrees in menu for _titre, adresse in entrees]
        for adresse in ['/', reverse('favoris'), reverse('mes-notifications')] + adresses:
            self.assertTrue(self.lire(adresse), adresse)
        self.assertEqual(self.defauts, {}, self.bilan())
        self.assertGreater(self.lues, 190)

    def test_la_fiche_de_chaque_ecran(self):
        for slug, r in REGISTRE.items():
            objet = r.modele.objects.order_by('pk').first()
            if objet is not None:
                self.lire(reverse('detail', args=[slug, objet.pk]))
        self.assertEqual(self.defauts, {}, self.bilan())
        self.assertGreater(self.lues, 100)

    def test_la_saisie_de_chaque_ecran(self):
        for slug, r in REGISTRE.items():
            if r.creation and r.champs:
                self.lire(reverse('creer', args=[slug]))
            objet = r.modele.objects.order_by('pk').first()
            if objet is not None and r.champs:
                self.lire(reverse('modifier', args=[slug, objet.pk]))
        self.assertEqual(self.defauts, {}, self.bilan())
        self.assertGreater(self.lues, 160)
