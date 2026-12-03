"""Les favoris et les filtres enregistrés, à la manière d'Axelor.

Un favori est une adresse de cet ERP et le titre qu'on lui donne ; il n'appartient qu'à son auteur. Un filtre
enregistré est la recherche d'une liste, sous un nom ; partagé, il est proposé à tous ceux qui voient l'écran, et
l'appliquer n'ouvre que la liste : chacun n'y voit que ses droits. Les deux menus ne lisent la base qu'à leur
ouverture : les pages ne paient rien pour eux.
"""
import re

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from core.crud import REGISTRE
from core.interface import requete_de_filtre
from core.models import Favori, FiltreEnregistre, Souche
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

    def test_le_rang_d_un_favori_ne_compte_que_ceux_de_son_utilisateur(self):
        Favori.objects.create(utilisateur=self.autre, titre='Chez l\'autre', url='/e/usines/', ordre=7)
        self.ajouter('/e/souches/', 'Souches')
        self.assertEqual(Favori.objects.get(utilisateur=self.chef).ordre, 1)

    def test_le_titre_se_coupe_a_sa_longueur(self):
        self.ajouter('/e/souches/', 'T' * 200)
        self.assertEqual(self.titres(), ['T' * 80])
        self.ajouter('/e/usines/', 79 * 'U' + ' suite')                  # coupé sur un blanc, qui ne reste pas
        self.assertEqual(self.titres(), ['T' * 80, 'U' * 79])

    def test_un_favori_ajoute_apres_des_retraits_se_range_le_dernier(self):
        for n, url in enumerate(('/e/souches/', '/e/usines/', '/e/articles/'), 1):
            self.ajouter(url, f'Page {n}')
        for favori in Favori.objects.filter(utilisateur=self.chef)[:2]:
            self.operer(favori, 'retirer')
        self.ajouter('/e/entrepots/', 'Page 4')
        self.assertEqual(self.titres(), ['Page 3', 'Page 4'])

    def test_le_titre_se_nettoie(self):
        self.ajouter('/e/souches/', '  Souches \n de\tnumérotation\x00 ')
        self.ajouter('/e/usines/', ' \n ')                         # sans titre : l'adresse en tient lieu
        self.assertEqual(self.titres(), ['Souches de numérotation', '/e/usines/'])
        longue = '/e/articles/?q=' + 100 * 'a'
        self.ajouter(longue, '')                                   # … coupée à la longueur d'un titre
        self.assertEqual(self.titres()[2:], [longue[:80]])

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
        self.assertEqual([f.ordre for f in Favori.objects.filter(utilisateur=self.chef)], [1, 2, 3])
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

    def test_renommer_et_retirer_le_disent(self):
        self.ajouter('/e/souches/', 'Souches')
        adresse = reverse('favori-modifier', args=[Favori.objects.get(utilisateur=self.chef).pk])
        page = self.client.post(adresse, {'operation': 'renommer', 'titre': 'Les souches'}, follow=True)
        self.assertContains(page, '<li class="success">Favori renommé.</li>')
        page = self.client.post(adresse, {'operation': 'retirer'}, follow=True)
        self.assertContains(page, '<li class="success">Favori retiré.</li>')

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


MENU_FILTRES = '<details class="deroulant filtres-enregistres" data-distant="/interface/filtres/souches/menu/">'
ENREGISTRE = '<li class="success">Filtre « Factures » enregistré.</li>'
REMPLACE = '<li class="success">Filtre « Factures » remplacé par cette recherche.</li>'
SANS_NOM = '<li class="error">Donnez un nom à cette recherche.</li>'
RECHERCHE_LONGUE = ('<li class="error">Cette recherche est trop longue pour être enregistrée. Réduisez-la, puis '
                    'enregistrez-la.</li>')
RIEN = '<li class="error">Rien à enregistrer : filtrez ou triez la liste, puis enregistrez la recherche.</li>'


class RequeteDeFiltre(SimpleTestCase):
    """Ce qu'un filtre retient d'une recherche : ses paramètres remplis, sans la page ni l'export."""

    def test_la_page_et_l_export_ne_sont_pas_retenus(self):
        self.assertEqual(requete_de_filtre('q=fac&tri=code&page=3&export=csv'), 'q=fac&tri=code')

    def test_les_parametres_vides_ne_sont_pas_retenus(self):
        self.assertEqual(requete_de_filtre('q=&tri=code&statut=&r_code=+'), 'tri=code')
        self.assertEqual(requete_de_filtre(''), '')
        self.assertEqual(requete_de_filtre('page=2'), '')

    def test_la_requete_est_recodee(self):
        self.assertEqual(requete_de_filtre('q=café au lait'), 'q=caf%C3%A9+au+lait')
        self.assertEqual(requete_de_filtre('q=a%00b'), 'q=a%00b')           # jamais de caractère invisible en base
        self.assertEqual(requete_de_filtre('statut=a&statut=b'), 'statut=a&statut=b')
        self.assertEqual(requete_de_filtre('x=1#/../../admin/'), 'x=1%23%2F..%2F..%2Fadmin%2F')
        self.assertEqual(requete_de_filtre('https://ailleurs.example/?q=1'), 'https%3A%2F%2Failleurs.example%2F%3Fq=1')


class FiltresEnregistres(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.sans_profil = User.objects.create_user('sans-profil', password='x')
        cls.ferme = next(slug for slug, r in REGISTRE.items() if not r.peut_voir(cls.sans_profil))

    def enregistrer(self, requete, nom='Factures', ecran='souches', partage=False, **options):
        """Enregistre la recherche et suit le retour à la liste, qui affiche le message et le fait ainsi disparaître."""
        donnees = {'nom': nom, 'requete': requete}
        if partage:
            donnees['partage'] = 'on'
        options.setdefault('follow', True)
        return self.client.post(reverse('filtre-enregistrer', args=[ecran]), donnees, **options)

    def filtres(self, utilisateur=None):
        siens = FiltreEnregistre.objects.filter(utilisateur=utilisateur or self.chef)
        return [(f.ecran, f.nom, f.requete, f.partage) for f in siens]

    def test_enregistrer_la_recherche_courante(self):
        page = self.enregistrer('q=fac&tri=code&page=3&export=csv', follow=True)
        self.assertEqual(self.filtres(), [('souches', 'Factures', 'q=fac&tri=code', False)])
        self.assertEqual(page.redirect_chain, [('/e/souches/?q=fac&tri=code', 302)])
        self.assertContains(page, ENREGISTRE)

    def test_le_meme_nom_remplace_le_filtre(self):
        self.enregistrer('q=fac')
        page = self.enregistrer('q=avoir&tri=-code', partage=True, follow=True)
        self.assertEqual(self.filtres(), [('souches', 'Factures', 'q=avoir&tri=-code', True)])
        self.assertContains(page, REMPLACE)
        self.enregistrer('q=avoir&tri=-code')                      # réenregistré sans le partage : il redevient privé
        self.assertEqual(self.filtres(), [('souches', 'Factures', 'q=avoir&tri=-code', False)])
        self.enregistrer('q=x', ecran='centres-cout')              # le même nom, sur un autre écran : un autre filtre
        self.client.force_login(self.autre)
        self.assertContains(self.enregistrer('q=y', follow=True), ENREGISTRE)   # et pour un autre : le sien
        self.assertEqual(self.filtres(self.autre), [('souches', 'Factures', 'q=y', False)])
        self.assertEqual(self.filtres(), [('souches', 'Factures', 'q=avoir&tri=-code', False),
                                          ('centres-cout', 'Factures', 'q=x', False)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            FiltreEnregistre.objects.create(utilisateur=self.autre, ecran='souches', nom='Factures', requete='q=z')

    def test_un_nom_vide_ou_une_requete_trop_longue_sont_refuses(self):
        for nom in ('', '   ', '\x00\n\t'):
            page = self.enregistrer('q=fac&page=2', nom=nom, follow=True)
            self.assertContains(page, SANS_NOM)
            self.assertEqual(page.redirect_chain, [('/e/souches/?q=fac', 302)], repr(nom))   # la recherche est gardée
        longue = 'q=' + 'x' * 499                                           # 501 caractères : un de trop
        page = self.enregistrer(longue, follow=True)
        self.assertContains(page, RECHERCHE_LONGUE)
        self.assertEqual(page.redirect_chain, [(f'/e/souches/?{longue}', 302)])
        accents = 'q=' + '%C3%A9' * 100                                    # « é » cent fois : 602 caractères recodés
        page = self.enregistrer('q=' + 'é' * 100, follow=True)
        self.assertContains(page, RECHERCHE_LONGUE)
        self.assertEqual(page.redirect_chain, [(f'/e/souches/?{accents}', 302)])
        self.assertEqual(FiltreEnregistre.objects.count(), 0)
        juste = 'q=' + 'x' * 498
        self.enregistrer(juste)
        self.assertEqual(self.filtres(), [('souches', 'Factures', juste, False)])

    def test_sans_recherche_il_n_y_a_rien_a_enregistrer(self):
        for requete in ('', 'page=2', 'q=&export=csv'):
            page = self.enregistrer(requete, follow=True)
            self.assertContains(page, RIEN)
            self.assertEqual(page.redirect_chain, [('/e/souches/', 302)], requete)
        self.assertEqual(FiltreEnregistre.objects.count(), 0)

    def test_le_nom_se_nettoie(self):
        self.enregistrer('q=a', nom='  Factures\x00 de \n\t mars  ')
        self.enregistrer('q=b', nom='N' * 200)
        self.assertEqual([nom for _ecran, nom, _requete, _partage in self.filtres()],
                         ['Factures de mars', 'N' * 60])

    def test_une_requete_hostile_reste_une_recherche_de_la_liste(self):
        self.enregistrer('q=%00%27%3B--&tri=;drop&r_code=%00&https://ailleurs.example/=1#x', nom='Hostile')
        filtre = FiltreEnregistre.objects.get()
        self.assertTrue(filtre.requete.isprintable() and filtre.requete.isascii(), filtre.requete)
        fragment = self.client.get(reverse('filtres-menu', args=['souches']))
        self.assertContains(fragment, f'<a href="/e/souches/?{escape(filtre.requete)}">Hostile</a>')
        self.assertEqual(self.client.get(f'/e/souches/?{filtre.requete}').status_code, 200)

    def test_un_filtre_partage_est_propose_aux_autres_un_filtre_prive_non(self):
        self.enregistrer('q=fac', nom='Les factures', partage=True)
        self.enregistrer('q=avoir', nom='Mes avoirs')
        fragment = self.client.get(reverse('filtres-menu', args=['souches']))
        self.assertContains(fragment, '<a href="/e/souches/?q=fac">Les factures</a>')
        self.assertContains(fragment, '<a href="/e/souches/?q=avoir">Mes avoirs</a>')
        self.client.force_login(self.autre)
        for adresse in (reverse('filtres', args=['souches']), reverse('filtres-menu', args=['souches'])):
            page = self.client.get(adresse)
            self.assertContains(page, '<a href="/e/souches/?q=fac">Les factures', msg_prefix=adresse)
            self.assertContains(page, 'partagé par chef', msg_prefix=adresse)
            self.assertNotContains(page, 'Mes avoirs', msg_prefix=adresse)
            self.assertNotContains(page, 'q=avoir', msg_prefix=adresse)

    def test_les_filtres_d_un_autre_ecran_ne_sont_pas_proposes(self):
        self.enregistrer('q=fac', nom='Les factures', partage=True)
        for adresse in (reverse('filtres', args=['centres-cout']), reverse('filtres-menu', args=['centres-cout'])):
            page = self.client.get(adresse)
            self.assertNotContains(page, 'Les factures')
            self.assertContains(page, '<p class="vide">Aucun filtre enregistré pour cet écran.</p>')

    def test_un_filtre_partage_porte_le_nom_de_son_auteur(self):
        """Le nom de la personne quand son compte le porte ; à défaut, son identifiant de connexion."""
        User.objects.filter(pk=self.chef.pk).update(first_name='Awa', last_name='Koné')
        self.enregistrer('q=fac', nom='Les factures', partage=True)
        self.client.force_login(self.autre)
        for adresse in (reverse('filtres', args=['souches']), reverse('filtres-menu', args=['souches'])):
            self.assertContains(self.client.get(adresse), 'partagé par Awa Koné', msg_prefix=adresse)

    def test_seul_son_auteur_retire_un_filtre(self):
        self.enregistrer('q=fac', partage=True)
        filtre = FiltreEnregistre.objects.get()
        retirer = reverse('filtre-retirer', args=[filtre.pk])
        self.client.force_login(self.autre)
        # pour un autre que son auteur : pas de bouton, et l'adresse lui répond qu'il n'y a rien
        self.assertNotContains(self.client.get(reverse('filtres', args=['souches'])), retirer)
        self.assertEqual(self.client.post(retirer).status_code, 404)
        self.assertEqual(FiltreEnregistre.objects.count(), 1)
        self.client.force_login(self.chef)
        self.assertContains(self.client.get(reverse('filtres', args=['souches'])), f'action="{retirer}"')
        page = self.client.post(retirer, follow=True)
        self.assertEqual(page.redirect_chain, [('/interface/filtres/souches/', 302)])
        self.assertContains(page, '<li class="success">Filtre « Factures » retiré.</li>')
        self.assertEqual(FiltreEnregistre.objects.count(), 0)
        self.assertEqual(self.client.post(retirer).status_code, 404)

    def test_les_filtres_d_un_ecran_exigent_de_le_voir(self):
        self.enregistrer('q=a', nom='Partagé', ecran=self.ferme, partage=True)
        self.client.force_login(self.sans_profil)
        for adresse in (reverse('filtres', args=[self.ferme]), reverse('filtres-menu', args=[self.ferme])):
            self.assertEqual(self.client.get(adresse).status_code, 403, adresse)
        self.assertEqual(self.enregistrer('q=a', nom='À moi', ecran=self.ferme).status_code, 403)
        self.assertEqual(self.filtres(self.sans_profil), [])

    def test_un_ecran_inconnu(self):
        for adresse in (reverse('filtres', args=['nulle-part']), reverse('filtres-menu', args=['nulle-part'])):
            self.assertEqual(self.client.get(adresse).status_code, 404, adresse)
        self.assertEqual(self.enregistrer('q=a', ecran='nulle-part').status_code, 404)
        self.assertEqual(FiltreEnregistre.objects.count(), 0)
        self.assertLessEqual(max(map(len, REGISTRE)), FiltreEnregistre._meta.get_field('ecran').max_length)

    def test_la_liste_ne_lit_pas_les_filtres(self):
        self.enregistrer('q=fac', partage=True)
        with CaptureQueriesContext(connection) as lues:
            page = self.client.get('/e/souches/?q=fac')
        self.assertContains(page, MENU_FILTRES)
        self.assertFalse([q['sql'] for q in lues if 'core_filtreenregistre' in q['sql']])

    def test_le_filtre_applique_ne_montre_que_ses_droits(self):
        self.enregistrer('q=a', nom='Partagé', ecran=self.ferme, partage=True)
        fragment = self.client.get(reverse('filtres-menu', args=[self.ferme]))
        self.assertContains(fragment, f'<a href="/e/{self.ferme}/?q=a">Partagé</a>')     # rien qu'une adresse de liste
        self.assertEqual(self.client.get(f'/e/{self.ferme}/?q=a').status_code, 200)
        self.client.force_login(self.sans_profil)
        self.assertEqual(self.client.get(f'/e/{self.ferme}/?q=a').status_code, 403)

    def test_le_menu_de_la_liste(self):
        page = self.client.get('/e/souches/?q=fac&tri=code&page=1')
        menu = entre(page.content.decode(), MENU_FILTRES, '</details>')
        self.assertIn('<summary class="btn"><i class="ic ic-filtre" aria-hidden="true"></i>Filtres', menu)
        self.assertIn('<form method="post" action="/interface/filtres/souches/enregistrer/"', menu)
        self.assertIn('<input type="hidden" name="requete" value="q=fac&amp;tri=code">', menu)
        self.assertIn('<input type="text" id="nom-du-filtre" name="nom" maxlength="60" required>', menu)
        self.assertIn('<input type="checkbox" name="partage">', menu)
        self.assertIn('Enregistrer la recherche</button>', menu)
        self.assertIn('<a href="/interface/filtres/souches/">Gérer les filtres</a>', menu)
        # La liste d'abord (le script l'y charge), puis l'enregistrement, puis la page des filtres.
        self.assertLess(menu.index('<div class="distant"></div>'), menu.index('<form'))
        self.assertLess(menu.index('</form>'), menu.index('Gérer les filtres'))
        barre = entre(page.content.decode(), '<div class="barre-outils">', '<div class="position">')
        self.assertLess(barre.index('name="q"'), barre.index(MENU_FILTRES))
        self.assertLess(barre.index(MENU_FILTRES), barre.index('Exporter'))

    def test_sans_recherche_le_menu_ne_propose_pas_d_enregistrer(self):
        for adresse in ('/e/souches/', '/e/souches/?page=1', '/e/souches/?q='):
            menu = entre(self.client.get(adresse).content.decode(), MENU_FILTRES, '</details>')
            self.assertNotIn('<form', menu, adresse)
            self.assertIn('<p class="note">Filtrez ou triez la liste pour enregistrer cette recherche.</p>', menu)
            self.assertIn('<a href="/interface/filtres/souches/">Gérer les filtres</a>', menu)

    def test_la_page_des_filtres_marque_son_ecran_au_menu(self):
        # la page n'est pas au menu : c'est l'entrée de son écran qui y reste marquée, son module ouvert
        page = self.client.get(reverse('filtres', args=['souches'])).content.decode()
        self.assertIn('<a class="item actif" href="/e/souches/" aria-current="page">Souches de numérotation</a>', page)
        self.assertEqual(page.count('<details class="groupe" open>'), 1)

    def test_la_page_des_filtres(self):
        self.client.force_login(self.autre)
        self.enregistrer('tri=-code', nom='Tri à rebours', partage=True)
        self.client.force_login(self.chef)
        self.enregistrer('q=avoir', nom='Mes avoirs')
        self.enregistrer('q=fac', nom='Les factures', partage=True)
        # par nom, et non dans l'ordre où on les a enregistrés — dans le menu comme sur la page
        fragment = self.client.get(reverse('filtres-menu', args=['souches'])).content.decode()
        self.assertEqual(re.findall(r'<a href="[^"]*">([^<]*)', fragment),
                         ['Les factures', 'Mes avoirs', 'Tri à rebours'])
        page = self.client.get(reverse('filtres', args=['souches']))
        self.assertContains(page, '<title>Filtres — Souches de numérotation — ERP KODE</title>')
        self.assertContains(page, '<h1>Filtres — Souches de numérotation</h1>')
        # « Retour à la liste » ramène à la liste telle qu'on l'a laissée : ici, à la dernière recherche enregistrée
        self.assertContains(page, '<a class="btn" href="/e/souches/?q=fac"><i class="ic ic-retour" aria-hidden="true">'
                                  '</i>Retour à la liste</a>')
        self.assertEqual([f.nom for f in page.context['filtres']], ['Les factures', 'Mes avoirs', 'Tri à rebours'])
        contenu = page.content.decode()
        partage = entre(contenu, '<a href="/e/souches/?q=fac">Les factures</a>', '</li>')
        self.assertIn('<span class="note">partagé</span>', partage)
        self.assertIn('Retirer</button>', partage)
        prive = entre(contenu, '<a href="/e/souches/?q=avoir">Mes avoirs</a>', '</li>')
        self.assertNotIn('partagé', prive)
        self.assertIn('Retirer</button>', prive)
        d_un_autre = entre(contenu, '<a href="/e/souches/?tri=-code">Tri à rebours</a>', '</li>')
        self.assertIn('<span class="note">partagé par autre</span>', d_un_autre)
        self.assertNotIn('Retirer', d_un_autre)

    def test_le_fragment_est_sans_cadre_et_n_ouvre_pas_d_onglet(self):
        self.enregistrer('q=fac')
        self.client.get('/e/souches/')
        avant = self.client.cookies[TEMOIN].value
        fragment = self.client.get(reverse('filtres-menu', args=['souches']))
        self.assertNotContains(fragment, '<html')
        self.assertNotContains(fragment, 'class="haut"')
        self.assertIn('no-store', fragment['Cache-Control'])
        self.assertEqual(self.client.cookies[TEMOIN].value, avant)

    def test_les_ecritures_exigent_un_post(self):
        self.enregistrer('q=fac')
        filtre = FiltreEnregistre.objects.get()
        for adresse in (reverse('filtre-enregistrer', args=['souches']), reverse('filtre-retirer', args=[filtre.pk])):
            self.assertEqual(self.client.get(adresse).status_code, 405, adresse)
        self.assertEqual(FiltreEnregistre.objects.count(), 1)

    def test_il_faut_etre_connecte(self):
        self.enregistrer('q=fac')
        filtre = FiltreEnregistre.objects.get()
        self.client.logout()
        for adresse in (reverse('filtres', args=['souches']), reverse('filtres-menu', args=['souches'])):
            self.assertEqual(self.client.get(adresse).status_code, 302, adresse)
        for adresse in (reverse('filtre-enregistrer', args=['souches']), reverse('filtre-retirer', args=[filtre.pk])):
            reponse = self.client.post(adresse, {'nom': 'X', 'requete': 'q=a'})
            self.assertEqual(reponse.status_code, 302, adresse)
            self.assertIn('/connexion/', reponse['Location'])
        self.assertEqual(self.filtres(), [('souches', 'Factures', 'q=fac', False)])
