"""Les favoris, à la manière d'Axelor : chacun retient les pages où il revient souvent.

Un favori est une adresse de cet ERP et le titre qu'on lui donne ; il n'appartient qu'à son auteur. Le menu de la barre
du haut ne lit la base qu'à son ouverture : les pages ne paient rien pour lui.
"""
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Favori, Souche
from core.onglets import TEMOIN

MENU = '<details class="deroulant favoris" data-distant="/interface/favoris/menu/">'
AJOUTE = '<li class="success">Ajouté aux favoris.</li>'
DEJA = '<li class="info">Cette page est déjà dans vos favoris.</li>'
REFUS = '<li class="error">Cette adresse ne peut pas être ajoutée aux favoris.</li>'
TROP_LONGUE = ('<li class="error">Cette adresse est trop longue pour un favori. Réduisez la recherche de la page, puis '
               'ajoutez-la.</li>')


def entre(contenu, debut, fin):
    """Le morceau de page qui va de `debut` jusqu'à `fin`, non compris."""
    i = contenu.index(debut)
    return contenu[i:contenu.index(fin, i)]


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.chef = User.objects.create_superuser('chef', password='x')
        cls.autre = User.objects.create_superuser('autre', password='x')
        cls.souche = Souche.objects.order_by('pk').first()

    def setUp(self):
        self.client.force_login(self.chef)


class Favoris(Base):
    def ajouter(self, url, titre='Souches', **options):
        return self.client.post(reverse('favori-ajouter'), {'titre': titre, 'url': url}, **options)

    def operer(self, favori, operation, **donnees):
        return self.client.post(reverse('favori-modifier', args=[favori.pk]), {'operation': operation, **donnees})

    def titres(self, utilisateur=None):
        return [f.titre for f in Favori.objects.filter(utilisateur=utilisateur or self.chef)]

    def test_ajouter_la_page_aux_favoris(self):
        page = self.ajouter('/e/souches/?q=fac', 'Souches de numérotation')
        self.assertRedirects(page, '/e/souches/?q=fac', fetch_redirect_response=False)
        favoris = list(Favori.objects.all())
        self.assertEqual([(f.utilisateur, f.titre, f.url, f.ordre) for f in favoris],
                         [(self.chef, 'Souches de numérotation', '/e/souches/?q=fac', 1)])
        self.assertEqual(str(favoris[0]), 'Souches de numérotation')
        self.assertContains(self.client.get('/e/souches/?q=fac'), AJOUTE, html=False)
        # le suivant se range après
        self.ajouter('/e/usines/', 'Usines')
        self.assertEqual([(f.titre, f.ordre) for f in Favori.objects.all()],
                         [('Souches de numérotation', 1), ('Usines', 2)])

    def test_le_titre_se_coupe_a_sa_longueur(self):
        self.ajouter('/e/souches/', 'T' * 200)
        self.assertEqual(self.titres(), ['T' * 80])

    def test_le_titre_se_nettoie(self):
        self.ajouter('/e/souches/', '  Souches \n de\tnumérotation\x00 ')
        self.ajouter('/e/usines/', ' \n ')                         # sans titre : l'adresse en tient lieu
        self.assertEqual(self.titres(), ['Souches de numérotation', '/e/usines/'])

    def test_une_adresse_qui_n_est_pas_locale_est_refusee(self):
        for url in ('https://ailleurs.example/', '//ailleurs.example/', '/\\ailleurs.example', 'javascript:alert(1)',
                    '', 'e/souches/', '/e/souches/\x00', '/e/souches/\nX'):
            page = self.ajouter(url, follow=True)
            self.assertEqual(Favori.objects.count(), 0, url)
            self.assertEqual(page.redirect_chain, [(reverse('favoris'), 302)], url)
            self.assertContains(page, REFUS)

    def test_une_adresse_trop_longue_est_refusee(self):
        longue = '/e/souches/?q=' + 'x' * (301 - len('/e/souches/?q='))   # un caractère de trop
        page = self.ajouter(longue, follow=True)
        self.assertEqual(Favori.objects.count(), 0)
        self.assertEqual(page.redirect_chain, [(longue, 302)])             # on reste sur la page, qui est de l'ERP
        self.assertContains(page, TROP_LONGUE)
        juste = '/e/souches/?q=' + 'x' * (300 - len('/e/souches/?q='))
        self.ajouter(juste)
        self.assertEqual([f.url for f in Favori.objects.all()], [juste])

    def test_la_meme_page_ne_s_ajoute_pas_deux_fois(self):
        self.ajouter('/e/souches/', 'Souches')
        page = self.ajouter('/e/souches/', 'Un autre titre', follow=True)
        self.assertContains(page, DEJA)
        self.assertEqual(self.titres(), ['Souches'])
        self.client.force_login(self.autre)                         # la même page, pour un autre : son favori à lui
        self.assertContains(self.ajouter('/e/souches/', 'Les souches', follow=True), AJOUTE)
        self.assertEqual(self.titres(self.autre), ['Les souches'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Favori.objects.create(utilisateur=self.autre, titre='Doublon', url='/e/souches/')

    def test_chacun_ne_voit_que_ses_favoris(self):
        self.ajouter('/e/souches/?q=fac', 'Mes souches')
        Favori.objects.create(utilisateur=self.autre, titre='Chez l\'autre', url='/e/usines/?a=1', ordre=1)
        for nom in ('favoris', 'favoris-menu'):
            page = self.client.get(reverse(nom))
            self.assertContains(page, '<a href="/e/souches/?q=fac">Mes souches</a>')
            self.assertNotContains(page, 'Chez l')
            self.assertNotContains(page, '/e/usines/?a=1')
        self.client.force_login(self.autre)
        for nom in ('favoris', 'favoris-menu'):
            page = self.client.get(reverse(nom))
            self.assertContains(page, '<a href="/e/usines/?a=1">Chez l&#x27;autre</a>')
            self.assertNotContains(page, 'Mes souches')
            self.assertNotContains(page, '/e/souches/?q=fac')

    def test_renommer_ordonner_retirer(self):
        for n, url in enumerate(('/e/souches/', '/e/usines/', '/e/articles/'), 1):
            self.ajouter(url, f'Page {n}')
        Favori.objects.create(utilisateur=self.autre, titre='À l\'autre', url='/e/usines/', ordre=7)
        un, deux, trois = Favori.objects.filter(utilisateur=self.chef)
        self.assertRedirects(self.operer(trois, 'monter'), reverse('favoris'), fetch_redirect_response=False)
        self.assertEqual(self.titres(), ['Page 1', 'Page 3', 'Page 2'])
        self.operer(trois, 'monter')
        self.assertEqual(self.titres(), ['Page 3', 'Page 1', 'Page 2'])
        self.operer(trois, 'monter')                                # déjà le premier
        self.assertEqual(self.titres(), ['Page 3', 'Page 1', 'Page 2'])
        self.operer(un, 'descendre')
        self.assertEqual(self.titres(), ['Page 3', 'Page 2', 'Page 1'])
        self.operer(un, 'descendre')                                # déjà le dernier
        self.assertEqual(self.titres(), ['Page 3', 'Page 2', 'Page 1'])
        page = self.operer(deux, 'renommer', titre='  Usines   du groupe\x00 ')
        self.assertRedirects(page, reverse('favoris'), fetch_redirect_response=False)
        self.assertEqual(self.titres(), ['Page 3', 'Usines du groupe', 'Page 1'])
        self.operer(deux, 'renommer', titre='U' * 200)
        self.assertEqual(self.titres()[1], 'U' * 80)
        page = self.client.post(reverse('favori-modifier', args=[deux.pk]), {'operation': 'renommer', 'titre': '  '},
                                follow=True)
        self.assertContains(page, '<li class="error">Saisissez un titre pour ce favori.</li>')
        self.assertEqual(self.titres()[1], 'U' * 80)
        self.operer(deux, 'retirer')
        self.assertEqual(self.titres(), ['Page 3', 'Page 1'])
        self.assertEqual(self.operer(un, 'effacer').status_code, 400)       # opération inconnue
        self.assertEqual(self.operer(un, '').status_code, 400)
        self.assertEqual(self.titres(), ['Page 3', 'Page 1'])
        autre = Favori.objects.get(utilisateur=self.autre)                  # rien n'a bougé chez l'autre
        self.assertEqual((autre.titre, autre.ordre), ('À l\'autre', 7))

    def test_on_ne_touche_pas_au_favori_d_un_autre(self):
        favori = Favori.objects.create(utilisateur=self.autre, titre='À l\'autre', url='/e/usines/', ordre=1)
        for operation in ('renommer', 'monter', 'descendre', 'retirer'):
            self.assertEqual(self.operer(favori, operation, titre='Pris').status_code, 404, operation)
        favori.refresh_from_db()
        self.assertEqual((favori.titre, favori.ordre, favori.utilisateur), ('À l\'autre', 1, self.autre))
        self.assertEqual(self.operer(Favori(pk=favori.pk + 100), 'retirer').status_code, 404)

    def test_la_page_de_mes_favoris(self):
        page = self.client.get(reverse('favoris'))
        self.assertContains(page, '<h1>Mes favoris</h1>')
        self.assertContains(page, '<p class="vide">Aucun favori pour l\'instant.</p>')
        self.assertNotContains(page, '<ol class="favoris">')
        self.ajouter('/e/souches/?q=<b>', 'Souches <b>& "Cie"')
        self.ajouter('/e/usines/', 'Usines')
        un, deux = Favori.objects.all()
        contenu = self.client.get(reverse('favoris')).content.decode()
        self.assertNotIn('Aucun favori', contenu)
        ligne = entre(contenu, f'<li data-favori="{un.pk}">', '</li>')
        # le favori s'ouvre d'ici : la page tient lieu de menu quand le script ne le charge pas
        self.assertIn('<a href="/e/souches/?q=&lt;b&gt;">Souches &lt;b&gt;&amp; &quot;Cie&quot;</a>', ligne)
        adresse = reverse('favori-modifier', args=[un.pk])
        renommer = entre(ligne, '<details class="saisie"><summary class="btn">Renommer</summary>', '</details>')
        self.assertIn(f'<form method="post" action="{adresse}" class="volet">', renommer)
        self.assertIn('<input type="hidden" name="operation" value="renommer">', renommer)
        self.assertIn('name="titre" value="Souches &lt;b&gt;&amp; &quot;Cie&quot;" maxlength="80" required>', renommer)
        ordre = ligne[ligne.index('</details>'):]
        self.assertIn(f'<form method="post" action="{adresse}">', ordre)
        # le premier ne monte pas, le dernier ne descend pas
        self.assertIn('name="operation" value="monter" aria-label="Monter" title="Monter" disabled>', ordre)
        self.assertIn('name="operation" value="descendre" aria-label="Descendre" title="Descendre">', ordre)
        self.assertIn('<button class="btn danger" name="operation" value="retirer">', ordre)
        self.assertIn('Retirer</button>', ordre)
        ligne = entre(contenu, f'<li data-favori="{deux.pk}">', '</li>')
        self.assertIn('name="operation" value="monter" aria-label="Monter" title="Monter">', ligne)
        self.assertIn('name="operation" value="descendre" aria-label="Descendre" title="Descendre" disabled>', ligne)
        self.assertLess(contenu.index(f'<li data-favori="{un.pk}">'), contenu.index(f'<li data-favori="{deux.pk}">'))

    def test_au_dela_de_999_la_cle_d_un_favori_s_ecrit_sans_separateur(self):
        favori = Favori.objects.create(pk=1234, utilisateur=self.chef, titre='Souches', url='/e/souches/', ordre=1)
        contenu = self.client.get(reverse('favoris')).content.decode()
        self.assertIn('<li data-favori="1234">', contenu)
        self.assertIn('<label for="titre-1234">Titre</label><input type="text" id="titre-1234" name="titre"', contenu)
        self.assertEqual(contenu.count('action="/interface/favoris/1234/"'), 2)
        self.assertEqual(self.operer(favori, 'retirer').status_code, 302)
        self.assertEqual(Favori.objects.count(), 0)

    def test_le_fragment_est_sans_cadre_et_n_ouvre_pas_d_onglet(self):
        self.ajouter('/e/souches/', 'Souches <b>')
        page = self.client.get(reverse('favoris-menu'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.content.decode().strip(), '<a href="/e/souches/">Souches &lt;b&gt;</a>')
        self.assertNotIn(TEMOIN, page.cookies)
        self.assertIn('no-store', page['Cache-Control'])            # relu à chaque ouverture du menu
        Favori.objects.all().delete()
        page = self.client.get(reverse('favoris-menu'))
        self.assertEqual(page.content.decode().strip(), '<p class="vide">Aucun favori pour l\'instant.</p>')
        # la page complète, elle, ouvre son onglet
        page = self.client.get(reverse('favoris'))
        self.assertIn(TEMOIN, page.cookies)
        self.assertContains(page, 'title="Mes favoris"')

    def test_le_menu_des_favoris_est_dans_la_barre_du_haut(self):
        contenu = self.client.get('/e/souches/?q=fac&tri=-code').content.decode()
        self.assertEqual(contenu.count(MENU), 1)
        menu = entre(contenu, MENU, '</details>')
        self.assertIn('<span>Favoris</span>', entre(menu, '<summary', '</summary>'))
        self.assertIn('<input type="hidden" name="titre" value="Souches de numérotation">', menu)
        self.assertIn('<input type="hidden" name="url" value="/e/souches/?q=fac&amp;tri=-code">', menu)
        # dans le volet : les favoris (chargés à l'ouverture), puis « Ajouter cette page », puis la page pour les ranger
        ordre = [menu.index(morceau) for morceau in (
            '<div class="volet">', '<div class="distant"></div>',
            f'<form method="post" action="{reverse("favori-ajouter")}">', 'Ajouter cette page</button>',
            f'<a href="{reverse("favoris")}">Mes favoris</a>')]
        self.assertEqual(ordre, sorted(ordre))
        self.assertLess(contenu.index(MENU), contenu.index('<details class="deroulant compte">'))
        # une liste se retient comme son onglet : ses seuls paramètres remplis, sans l'export
        contenu = self.client.get('/e/souches/?q=fac&tri=&c_code=&c_libelle=+&export=xls').content.decode()
        self.assertIn('<input type="hidden" name="url" value="/e/souches/?q=fac">', entre(contenu, MENU, '</details>'))
        # sur une fiche, le titre retenu est celui du document
        Souche.objects.filter(pk=self.souche.pk).update(libelle='Bons <b> & "Cie"')
        self.souche.refresh_from_db()
        contenu = self.client.get(f'/e/souches/{self.souche.pk}/').content.decode()
        menu = entre(contenu, MENU, '</details>')
        attendu = f'{self.souche.code} — Bons &lt;b&gt; &amp; &quot;Cie&quot;'
        self.assertIn(f'<input type="hidden" name="titre" value="{attendu}">', menu)
        self.assertIn(f'<input type="hidden" name="url" value="/e/souches/{self.souche.pk}/">', menu)

    def test_le_titre_propose_est_celui_qu_on_enregistre(self):
        # ce que le menu propose, renvoyé tel quel, donne le favori attendu
        Souche.objects.filter(pk=self.souche.pk).update(libelle='Bons <b> & "Cie"')
        self.souche.refresh_from_db()
        self.ajouter(f'/e/souches/{self.souche.pk}/', f'{self.souche.code} — Bons <b> & "Cie"')
        self.assertEqual(self.titres(), [f'{self.souche.code} — Bons <b> & "Cie"'])

    def test_les_pages_ne_lisent_pas_les_favoris(self):
        self.ajouter('/e/souches/', 'Souches')
        for adresse in ('/', '/e/souches/', f'/e/souches/{self.souche.pk}/', '/e/souches/nouveau/'):
            with CaptureQueriesContext(connection) as requetes:
                page = self.client.get(adresse)
            self.assertEqual(page.status_code, 200, adresse)
            self.assertEqual([r['sql'] for r in requetes if 'core_favori' in r['sql']], [], adresse)

    def test_les_ecritures_exigent_un_post(self):
        favori = Favori.objects.create(utilisateur=self.chef, titre='Souches', url='/e/souches/', ordre=1)
        page = self.client.get(reverse('favori-ajouter'), {'titre': 'x', 'url': '/e/usines/'})
        self.assertEqual(page.status_code, 405)
        adresse = reverse('favori-modifier', args=[favori.pk])
        self.assertEqual(self.client.get(adresse, {'operation': 'retirer'}).status_code, 405)
        self.assertEqual(self.titres(), ['Souches'])

    def test_les_favoris_exigent_une_connexion(self):
        favori = Favori.objects.create(utilisateur=self.chef, titre='Souches', url='/e/souches/', ordre=1)
        self.client.logout()
        for page in (self.client.get(reverse('favoris')), self.client.get(reverse('favoris-menu')),
                     self.ajouter('/e/usines/'), self.operer(favori, 'retirer')):
            self.assertEqual(page.status_code, 302)
            self.assertTrue(page['Location'].startswith('/connexion/'), page['Location'])
        self.assertEqual(self.titres(), ['Souches'])
