"""Les écrans ouverts, en onglets : suivi au fil des pages, témoin signé, fermeture.

L'état des onglets tient dans un témoin signé, lié à l'utilisateur : ni session, ni table, ni requête SQL. Un témoin
altéré, d'un autre utilisateur ou d'une autre forme est ignoré ; une fermeture ne redirige que vers une adresse locale.
"""
import base64
import hashlib
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.core import signing
from django.db import connection
from django.http import HttpResponse
from django.template import Context, RequestContext, Template
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import resolve

from core import onglets
from core.crud import REGISTRE
from core.models import Compte
from core.tests_cadre import RACINE, Base

# onze écrans ouverts à l'administrateur, pour remplir la barre et la faire déborder
ECRANS = ('souches', 'fournisseurs', 'centres-gestion', 'usines', 'entrepots', 'articles', 'categories-articles',
          'centres-cout', 'zones-collecte', 'campagnes', 'parametres')
FERMER = '/interface/onglets/fermer/'
ACCUEIL_COURANT = '<a class="accueil" href="/" aria-current="page">'


def alea(graine, longueur):
    """Un texte d'adresse qui ne se comprime pas, toujours le même pour une graine."""
    octets = b''.join(hashlib.sha256(f'{graine}-{i}'.encode()).digest() for i in range(longueur // 32 + 1))
    return base64.urlsafe_b64encode(octets).decode()[:longueur]


def signer(etat, sel='kode.onglets'):
    return signing.dumps(etat, salt=sel, compress=True)


class Onglets(Base):
    def requete(self, utilisateur=None, temoin=None, chemin='/'):
        """Une requête de l'utilisateur, avec le témoin donné ou celui que le client d'essai a reçu."""
        requete = RequestFactory().get(chemin)
        requete.user = utilisateur or self.chef
        if temoin is None:
            recu = self.client.cookies.get(onglets.TEMOIN)
            temoin = recu.value if recu else ''
        if temoin:
            requete.COOKIES[onglets.TEMOIN] = temoin
        return requete

    def onglets(self, utilisateur=None):
        return onglets.lire(self.requete(utilisateur))

    def cles(self, utilisateur=None):
        return [o['cle'] for o in self.onglets(utilisateur)]

    def ouvrir(self, *slugs):
        for slug in slugs:
            self.client.get(f'/e/{slug}/')


class Suivi(Onglets):
    def test_un_ecran_visite_ouvre_un_onglet(self):
        page = self.client.get('/e/souches/')
        self.assertEqual([(o['cle'], o['titre'], o['url'], o['liste'], o['rang']) for o in self.onglets()],
                         [('e:souches', 'Souches de numérotation', '/e/souches/', '', 1)])
        self.assertContains(page, '<a href="/e/souches/" aria-current="page">Souches de numérotation</a>')
        self.assertContains(page, '<div class="onglet courant" data-cle="e:souches" title="Souches de numérotation">')

    def test_la_liste_et_la_fiche_partagent_l_onglet(self):
        self.client.get('/e/souches/?q=fac&page=1')
        self.client.get(f'/e/souches/{self.souche.pk}/')
        self.assertEqual([(o['cle'], o['url'], o['liste']) for o in self.onglets()],
                         [('e:souches', f'/e/souches/{self.souche.pk}/', 'q=fac&page=1')])
        accueil = self.client.get('/')
        self.assertContains(accueil, f'<a href="/e/souches/{self.souche.pk}/">Souches de numérotation</a>')
        self.assertContains(accueil, '<div class="onglet" data-cle="e:souches" title="Souches de numérotation">')

    def test_la_liste_cherchee_ne_retient_que_les_champs_remplis(self):
        """Le formulaire de la grille envoie tous ses champs, même vides : l'onglet garde la recherche, pas le reste."""
        self.client.get('/e/souches/?q=&c_code=&c_libelle=fact&c_prefixe=&c_annee=&c_longueur=&c_prochain=%20&c_raz='
                        '&c_active=&tri=-code&page=')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()],
                         [('/e/souches/?c_libelle=fact&tri=-code', 'c_libelle=fact&tri=-code')])
        self.client.get('/e/souches/?q=&c_libelle=&tri=')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()], [('/e/souches/', '')])
        self.assertEqual(onglets.remplis(self.requete(chemin='/?a=&b=1&b=&b=2&c=%20&d=x%20y').GET).urlencode(),
                         'b=1&b=2&d=x+y')

    def test_une_page_garde_ses_parametres_vides(self):
        """Hors d'une liste, un paramètre vide peut vouloir dire autre chose qu'un paramètre absent : il reste."""
        self.client.get('/compta/balance/?du=&au=')
        self.assertEqual([o['url'] for o in self.onglets()], ['/compta/balance/?du=&au='])

    def test_l_onglet_retient_la_vue_en_cartes(self):
        self.client.get('/e/souches/?vue=cartes&q=fact')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()],
                         [('/e/souches/?vue=cartes&q=fact', 'vue=cartes&q=fact')])

    def test_l_export_ne_touche_pas_aux_onglets(self):
        self.client.get('/e/souches/?q=fact&tri=-code')
        avant = self.client.cookies[onglets.TEMOIN].value
        reponse = self.client.get('/e/souches/?q=fact&tri=-code&export=csv')
        self.assertEqual((reponse.status_code, reponse['Content-Type']), (200, 'text/csv; charset=utf-8'))
        self.assertNotIn(onglets.TEMOIN, reponse.cookies)
        self.assertEqual(self.client.cookies[onglets.TEMOIN].value, avant)
        self.assertEqual([o['url'] for o in self.onglets()], ['/e/souches/?q=fact&tri=-code'])
        # un export que la liste ne connaît pas affiche la liste : l'onglet n'en garde pas la trace
        self.client.get('/e/souches/?q=fact&export=xls')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()], [('/e/souches/?q=fact', 'q=fact')])

    def test_la_saisie_et_la_modification_restent_dans_l_onglet(self):
        for adresse in ('/e/souches/nouveau/', f'/e/souches/{self.souche.pk}/modifier/'):
            self.assertEqual(self.client.get(adresse).status_code, 200, adresse)
            self.assertEqual([(o['cle'], o['url']) for o in self.onglets()], [('e:souches', adresse)])

    def test_le_retour_a_la_liste_reprend_sa_recherche(self):
        r = REGISTRE['souches']
        self.assertEqual(onglets.url_liste(self.requete(), r), '/e/souches/')
        self.client.get('/e/souches/?q=fac&page=1')
        self.client.get(f'/e/souches/{self.souche.pk}/')
        self.assertEqual(onglets.url_liste(self.requete(), r), '/e/souches/?q=fac&page=1')
        self.assertEqual(onglets.url_liste(self.requete(), REGISTRE['usines']), '/e/usines/')
        gabarit = Template('{% load interface %}<a href="{% url_liste r %}">')
        self.assertEqual(gabarit.render(RequestContext(self.requete(), {'r': r})),
                         '<a href="/e/souches/?q=fac&amp;page=1">')

    def test_une_liste_revue_sans_recherche_oublie_l_ancienne(self):
        self.client.get('/e/souches/?q=fac')
        self.client.get('/e/souches/')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()], [('/e/souches/', '')])

    def test_une_page_du_menu_prend_son_titre_du_menu(self):
        page = self.client.get('/tracabilite/')
        self.assertContains(page, '<title>Traçabilité — ERP KODE</title>')         # le titre de la page diffère
        self.assertEqual([(o['cle'], o['titre'], o['url']) for o in self.onglets()],
                         [('p:tracabilite', 'Traçabilité origine (EUDR)', '/tracabilite/')])

    def test_une_page_hors_menu_prend_le_titre_de_la_page(self):
        page = self.client.get('/notifications/')
        self.assertEqual([(o['cle'], o['titre']) for o in self.onglets()],
                         [('p:mes-notifications', 'Mes notifications')])
        self.assertContains(page, '<title>Mes notifications — ERP KODE</title>')

    def test_l_accueil_n_ouvre_pas_d_onglet_et_se_marque_courant(self):
        page = self.client.get('/')
        self.assertEqual(self.onglets(), [])
        self.assertNotIn(onglets.TEMOIN, page.cookies)
        self.assertContains(page, ACCUEIL_COURANT)
        self.assertNotContains(page, 'data-cle=')
        ecran = self.client.get('/e/souches/')
        self.assertNotContains(ecran, ACCUEIL_COURANT)
        self.assertContains(ecran, '<a class="accueil" href="/">')

    def test_une_page_sans_cadre_n_ouvre_pas_d_onglet(self):
        self.client.get('/e/souches/')
        avant = self.client.cookies[onglets.TEMOIN].value
        for adresse in ('/rh/pointeuse/', '/planteurs/import/modele/', '/connexion/'):
            page = self.client.get(adresse)
            self.assertEqual(page.status_code, 200, adresse)
            self.assertNotIn(onglets.TEMOIN, page.cookies, adresse)
        self.assertEqual(self.client.cookies[onglets.TEMOIN].value, avant)
        for gabarit in ('core/templates/impression.html', 'rh/templates/rh/borne.html',
                        'core/templates/connexion.html'):
            source = (RACINE / gabarit).read_text(encoding='utf-8')
            self.assertNotIn('{% onglets %}', source, gabarit)
            self.assertNotIn('base.html', source, gabarit)

    def test_sans_requete_sans_utilisateur_ou_sans_connexion_la_barre_ne_s_affiche_pas(self):
        """Une page rendue hors d'une requête, avant l'authentification ou pour un visiteur : pas d'onglets."""
        gabarit = Template('{% load interface %}{% onglets %}')
        nue, visiteur = RequestFactory().get('/e/souches/'), RequestFactory().get('/e/souches/')
        visiteur.user = AnonymousUser()
        for contexte in ({}, {'request': nue}, {'request': visiteur}):
            self.assertEqual(gabarit.render(Context(contexte)).strip(), '', list(contexte))

    def test_une_page_revue_a_l_identique_ne_renvoie_pas_le_temoin(self):
        self.assertIn(onglets.TEMOIN, self.client.get('/e/souches/').cookies)
        self.assertNotIn(onglets.TEMOIN, self.client.get('/e/souches/').cookies)
        self.assertIn(onglets.TEMOIN, self.client.get('/e/souches/?q=a').cookies)

    def test_les_onglets_restent_dans_l_ordre_d_ouverture(self):
        self.ouvrir(*ECRANS[:3], ECRANS[0])
        self.assertEqual([(o['cle'], o['rang']) for o in self.onglets()],
                         [('e:souches', 3), ('e:fournisseurs', 1), ('e:centres-gestion', 2)])

    def test_le_onzieme_onglet_ferme_le_moins_recemment_utilise(self):
        self.ouvrir(*ECRANS[:10])
        self.assertEqual(self.cles(), [f'e:{slug}' for slug in ECRANS[:10]])
        self.ouvrir(ECRANS[0], ECRANS[10])                 # le premier ouvert redevient récent : le deuxième sort
        self.assertEqual(self.cles(), [f'e:{slug}' for slug in (ECRANS[0],) + ECRANS[2:]])
        self.assertEqual(sorted(o['rang'] for o in self.onglets()), list(range(1, 11)))

    def test_une_adresse_trop_longue_se_reduit_a_son_chemin(self):
        base = '/e/souches/?q='
        self.client.get(base + (200 - len(base)) * 'x')                      # deux cents caractères : gardée
        self.assertEqual([(len(o['url']), o['liste']) for o in self.onglets()], [(200, 'q=' + 186 * 'x')])
        self.client.get(base + (201 - len(base)) * 'x')                      # un de plus : réduite à son chemin
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()], [('/e/souches/', '')])
        self.client.get(base + 250 * 'x')
        self.assertEqual([(o['url'], o['liste']) for o in self.onglets()], [('/e/souches/', '')])

    def test_une_adresse_que_le_temoin_refuserait_n_ouvre_pas_d_onglet(self):
        self.client.get('/e/souches/')
        for chemin in ('/notifications/' + 200 * 'a', '//ailleurs.example/'):
            requete = self.requete(chemin='/notifications/')
            requete.resolver_match = resolve('/notifications/')
            requete.path = chemin
            self.assertEqual(onglets.suivre(requete), (self.onglets(), None), chemin)
            reponse = HttpResponse()
            onglets.poser(reponse, requete)
            self.assertNotIn(onglets.TEMOIN, reponse.cookies, chemin)

    def test_le_temoin_tient_sous_sa_taille(self):
        ouverts = [{'cle': f'e:{slug}', 'titre': 60 * 'T', 'url': '/' + alea(slug, 199), 'liste': alea(slug + 'l', 200),
                    'rang': rang} for rang, slug in enumerate(ECRANS[:10], 1)]
        requete, reponse = self.requete(), HttpResponse()
        onglets.retenir(requete, ouverts)
        onglets.poser(reponse, requete)
        valeur = reponse.cookies[onglets.TEMOIN].value
        self.assertGreater(len(signer({'u': self.chef.pk, 'o': [list(o.values()) for o in ouverts]})),
                           onglets.MAX_OCTETS)                               # les dix ne tiendraient pas
        self.assertLessEqual(len(valeur), onglets.MAX_OCTETS)
        gardes = onglets.lire(self.requete(temoin=valeur))
        self.assertTrue(0 < len(gardes) < 10, len(gardes))
        self.assertEqual([o['cle'] for o in gardes], [f'e:{slug}' for slug in ECRANS[10 - len(gardes):10]])
        self.assertEqual([o['rang'] for o in gardes], list(range(1, len(gardes) + 1)))

    def test_un_temoin_qui_pese_juste_sa_taille_garde_tous_ses_onglets(self):
        ouverts = [{'cle': f'e:{slug}', 'titre': slug, 'url': f'/e/{slug}/', 'liste': '', 'rang': rang}
                   for rang, slug in enumerate(ECRANS[:5], 1)]

        def pose():
            requete, reponse = self.requete(), HttpResponse()
            onglets.retenir(requete, ouverts)
            onglets.poser(reponse, requete)
            return reponse.cookies[onglets.TEMOIN].value

        with mock.patch.object(onglets, 'MAX_OCTETS', len(pose())):          # la taille permise est juste atteinte
            self.assertEqual([o['cle'] for o in onglets.lire(self.requete(temoin=pose()))],
                             [f'e:{slug}' for slug in ECRANS[:5]])

    def test_dix_listes_filtrees_de_la_meme_facon_tiennent_dans_le_temoin(self):
        """Des adresses longues qui se ressemblent — le même filtre d'une liste à l'autre : le témoin se comprime."""
        filtre = ('c_date=2026-01-01..2026-12-31&c_statut=VALIDE&c_libelle=caoutchouc+naturel&c_montant=%3E1000000'
                  '&tri=-date&vue=cartes&q=plantation+de+Bonoua')
        ouverts = [{'cle': f'e:{slug}', 'titre': REGISTRE[slug].nom, 'url': f'/e/{slug}/?{filtre}', 'liste': filtre,
                    'rang': rang} for rang, slug in enumerate(ECRANS[:10], 1)]
        requete, reponse = self.requete(), HttpResponse()
        onglets.retenir(requete, ouverts)
        onglets.poser(reponse, requete)
        en_clair = signing.dumps({'u': self.chef.pk, 'o': [list(o.values()) for o in ouverts]}, salt=onglets.SEL)
        self.assertGreater(len(en_clair), onglets.MAX_OCTETS)                # écrits tels quels : trop lourds
        gardes = onglets.lire(self.requete(temoin=reponse.cookies[onglets.TEMOIN].value))
        self.assertEqual([(o['cle'], o['liste']) for o in gardes], [(f'e:{slug}', filtre) for slug in ECRANS[:10]])

    def test_un_titre_se_coupe(self):
        requete = self.requete(chemin='/notifications/')
        requete.resolver_match = resolve('/notifications/')
        ouverts, courant = onglets.suivre(requete, '  Un   titre\n ' + 80 * 'é')
        self.assertEqual(courant, 'p:mes-notifications')
        self.assertEqual([o['titre'] for o in ouverts], ['Un titre ' + 51 * 'é'])
        self.assertEqual(len(ouverts[0]['titre']), onglets.MAX_TITRE)

    def test_une_page_hors_menu_et_sans_titre_porte_le_nom_de_son_adresse(self):
        requete = self.requete(chemin='/notifications/')
        requete.resolver_match = resolve('/notifications/')
        ouverts, courant = onglets.suivre(requete)
        self.assertEqual(courant, 'p:mes-notifications')
        self.assertEqual([(o['cle'], o['titre']) for o in ouverts], [('p:mes-notifications', 'mes-notifications')])

    def test_le_nom_d_un_ecran_se_coupe_aussi(self):
        with mock.patch.object(REGISTRE['souches'], 'titre', 70 * 'N'):
            self.client.get('/e/souches/')
        self.assertEqual([(o['cle'], o['titre']) for o in self.onglets()], [('e:souches', onglets.MAX_TITRE * 'N')])

    def test_ce_que_rend_la_lecture_se_modifie_sans_toucher_aux_onglets_de_la_requete(self):
        self.ouvrir('souches')
        requete = self.requete()
        lus = onglets.lire(requete)
        lus[0]['titre'] = 'Autre'
        del lus[:]
        self.assertEqual([o['titre'] for o in onglets.lire(requete)], ['Souches de numérotation'])

    def test_le_titre_retenu_perd_les_balises_de_la_page(self):
        gabarit = Template('{% load interface %}{% titre_page %}<b>Achats</b> &amp; <i>ventes</i>{% endtitre_page %}'
                           '|{% titre_retenu %}')
        self.assertEqual(gabarit.render(Context({})), '<b>Achats</b> &amp; <i>ventes</i>|Achats &amp; ventes')

    def test_un_titre_s_echappe(self):
        compte = Compte.objects.order_by('pk').first()
        Compte.objects.filter(pk=compte.pk).update(numero='<b>&1')
        page = self.client.get(f'/compta/grand-livre/{compte.pk}/')
        self.assertEqual([(o['cle'], o['titre']) for o in self.onglets()], [('p:grand_livre', 'Grand livre <b>&1')])
        self.assertContains(page, 'aria-current="page">Grand livre &lt;b&gt;&amp;1</a>')
        self.assertContains(page, '<title>Grand livre &lt;b&gt;&amp;1 — ERP KODE</title>')

    def test_les_onglets_ne_coutent_aucune_requete(self):
        self.client.get('/e/souches/')                                       # les caches sont chauds
        del self.client.cookies[onglets.TEMOIN]
        with CaptureQueriesContext(connection) as sans:
            self.client.get('/e/souches/')
        self.ouvrir(*ECRANS[:10])
        self.assertEqual(len(self.onglets()), 10)
        with CaptureQueriesContext(connection) as avec:
            page = self.client.get('/e/souches/')
        self.assertEqual(len(avec), len(sans))
        self.assertEqual(page.content.decode().count('data-cle="e:'), 10)
        requete = self.requete(chemin='/e/usines/')
        requete.resolver_match = resolve('/e/usines/')
        with self.assertNumQueries(0):
            onglets.suivre(requete)
            onglets.poser(HttpResponse(), requete)
            onglets.url_liste(requete, REGISTRE['usines'])

    def test_la_barre_commande_la_fermeture_par_un_seul_formulaire(self):
        self.ouvrir('souches')
        seul = self.client.get('/e/souches/?q=a&b=<c>').content.decode()
        self.assertIn(f'<form id="onglets-commande" method="post" action="{FERMER}" hidden>', seul)
        self.assertIn('<input type="hidden" name="courant" value="e:souches">', seul)
        self.assertIn('<input type="hidden" name="suivant" value="/e/souches/?q=a&amp;b=%3Cc%3E">', seul)
        self.assertIn('<button class="croix" form="onglets-commande" name="cle" value="e:souches" '
                      'aria-label="Fermer l\'onglet Souches de numérotation" title="Fermer">', seul)
        self.assertNotIn('name="tous"', seul)                                # « tout fermer » dès deux onglets
        self.ouvrir('usines')
        deux = self.client.get('/').content.decode()
        self.assertIn('<button class="tout-fermer" form="onglets-commande" name="tous" value="1"', deux)
        self.assertIn('<input type="hidden" name="courant" value="">', deux)
        self.assertEqual(deux.count('<button class="croix" form="onglets-commande" name="cle"'), 2)
        self.assertEqual(deux.count('id="onglets-commande"'), 1)

    def test_le_menu_et_les_onglets_marquent_chacun_leur_entree(self):
        page = self.client.get(f'/e/souches/{self.souche.pk}/').content.decode()
        menu, barre = page.split('<nav class="onglets"')[0], page.split('<nav class="onglets"')[1].split('</nav>')[0]
        self.assertEqual((menu.count('aria-current="page"'), barre.count('aria-current="page"')), (1, 1))


class Temoin(Onglets):
    def test_un_temoin_altere_est_ignore(self):
        self.client.get('/e/souches/')
        valeur = self.client.cookies[onglets.TEMOIN].value
        self.assertEqual([o['cle'] for o in onglets.lire(self.requete(temoin=valeur))], ['e:souches'])
        contenu, _, signature = valeur.rpartition(':')
        for altere in (contenu + ':' + signature[::-1], 'x' + valeur, valeur[5:], 'n-importe-quoi', ':::', ' '):
            self.assertEqual(onglets.lire(self.requete(temoin=altere)), [], altere)
        self.assertEqual(onglets.lire(self.requete(temoin=signer({'u': self.chef.pk, 'o': []}, sel='autre.sel'))), [])
        self.client.cookies[onglets.TEMOIN] = 'n-importe-quoi'
        page = self.client.get('/compta/balance/')                           # la page répond et repart de zéro
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'data-cle="e:souches"')
        self.assertEqual(self.cles(), ['p:balance'])

    def test_le_temoin_d_un_autre_utilisateur_est_ignore(self):
        self.client.get('/e/souches/')
        autre = User.objects.create_superuser('autre', password='x')
        self.assertEqual(self.onglets(autre), [])
        self.client.force_login(autre)                                       # le même poste, un autre utilisateur
        page = self.client.get('/compta/balance/')
        self.assertNotContains(page, 'data-cle="e:souches"')
        self.assertEqual(self.cles(autre), ['p:balance'])
        self.assertEqual(self.onglets(self.chef), [])

    def test_un_temoin_d_une_autre_forme_est_ignore(self):
        u, bon = self.chef.pk, ['e:souches', 'T', '/e/souches/', '', 1]
        self.assertEqual(onglets.lire(self.requete(temoin=signer({'u': u, 'o': [bon]}))),
                         [{'cle': 'e:souches', 'titre': 'T', 'url': '/e/souches/', 'liste': '', 'rang': 1}])
        for forme in ([], 'x', None, 3, {'u': u}, {'o': [bon]}, {'u': u, 'o': 'x'}, {'u': u, 'o': {'a': 1}},
                      {'u': u, 'o': [[1, 2]]}, {'u': u, 'o': [bon + ['de trop']]}, {'u': u, 'o': ['e:souches']},
                      {'u': str(u), 'o': [bon]},
                      {'u': u, 'o': [['e:souches', 'T', 'https://ailleurs.example/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', '//ailleurs.example/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', '/\\ailleurs.example/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', 'e/souches/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', '/e/souches/', '', 'un']]},
                      {'u': u, 'o': [['e:souches', 'T', '/e/souches/', 3, 1]]},
                      {'u': u, 'o': [['e:souches', None, '/e/souches/', '', 1]]},
                      {'u': u, 'o': [[7, 'T', '/e/souches/', '', 1]]},
                      {'u': u, 'o': [['', 'T', '/e/souches/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 61 * 'T', '/e/souches/', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', '/' + 200 * 'a', '', 1]]},
                      {'u': u, 'o': [['e:souches', 'T', '/e/souches/', 201 * 'a', 1]]},
                      {'u': u, 'o': [bon, bon]},
                      {'u': u, 'o': [[f'e:{i}', 'T', '/e/souches/', '', i] for i in range(1, 12)]}):
            self.assertEqual(onglets.lire(self.requete(temoin=signer(forme))), [], forme)

    def test_une_page_ignore_un_temoin_d_une_autre_forme(self):
        self.client.cookies[onglets.TEMOIN] = signer({'u': self.chef.pk, 'o': [
            ['e:souches', 'T', 'https://ailleurs.example/', '', 1]]})
        page = self.client.get('/e/usines/')
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'ailleurs.example')
        self.assertEqual(self.cles(), ['e:usines'])

    def test_le_temoin_est_inaccessible_aux_scripts(self):
        temoin = self.client.get('/e/souches/').cookies[onglets.TEMOIN]
        self.assertTrue(temoin['httponly'])
        self.assertEqual((temoin['samesite'], temoin['path'], temoin['secure']), ('Lax', '/', ''))
        with self.settings(SESSION_COOKIE_SECURE=True):
            self.assertTrue(self.client.get('/e/usines/').cookies[onglets.TEMOIN]['secure'])

    def test_le_temoin_dure_autant_que_la_session(self):
        self.assertEqual(self.client.get('/e/souches/').cookies[onglets.TEMOIN]['max-age'], 1209600)
        with self.settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True):
            self.assertEqual(self.client.get('/e/usines/').cookies[onglets.TEMOIN]['max-age'], '')


    def test_la_deconnexion_retire_le_temoin(self):
        # signé mais lisible sans la clé, il porte des titres et des recherches : il ne reste pas sur un poste partagé
        self.client.get('/e/souches/?q=confidentiel')
        self.assertTrue(self.client.cookies[onglets.TEMOIN].value)
        reponse = self.client.post('/deconnexion/')
        self.assertIn(onglets.TEMOIN, reponse.cookies)
        temoin = reponse.cookies[onglets.TEMOIN]
        self.assertEqual((temoin.value, temoin['max-age'], temoin['path'], temoin['samesite']), ('', 0, '/', 'Lax'))
        self.assertEqual(self.client.cookies[onglets.TEMOIN].value, '')

    def test_une_session_finie_retire_le_temoin(self):
        self.client.get('/e/souches/')
        visiteur = Client()                                        # le même poste, la session en moins
        visiteur.cookies[onglets.TEMOIN] = self.client.cookies[onglets.TEMOIN].value
        reponse = visiteur.get('/e/souches/')
        self.assertRedirects(reponse, '/connexion/?next=/e/souches/')
        self.assertIn(onglets.TEMOIN, reponse.cookies)
        self.assertEqual((reponse.cookies[onglets.TEMOIN].value, reponse.cookies[onglets.TEMOIN]['max-age']), ('', 0))
        self.assertNotIn(onglets.TEMOIN, Client().get('/connexion/').cookies)     # sans témoin, rien à retirer


class Fermeture(Onglets):
    def fermer(self, **champs):
        return self.client.post(FERMER, champs)

    def test_fermer_l_onglet_courant_mene_au_dernier_utilise(self):
        self.ouvrir('souches', 'usines', 'entrepots', 'usines', 'souches')
        reponse = self.fermer(cle='e:souches', courant='e:souches', suivant='/e/souches/')
        self.assertRedirects(reponse, '/e/usines/', fetch_redirect_response=False)
        self.assertEqual(self.cles(), ['e:usines', 'e:entrepots'])

    def test_fermer_l_onglet_courant_ramene_a_la_derniere_adresse_de_l_autre(self):
        self.client.get('/e/usines/?q=a')
        self.ouvrir('souches')
        reponse = self.fermer(cle='e:souches', courant='e:souches', suivant='/e/souches/')
        self.assertRedirects(reponse, '/e/usines/?q=a', fetch_redirect_response=False)

    def test_fermer_le_dernier_onglet_mene_a_l_accueil(self):
        self.ouvrir('souches')
        reponse = self.fermer(cle='e:souches', courant='e:souches', suivant='/e/souches/')
        self.assertRedirects(reponse, '/', fetch_redirect_response=False)
        self.assertEqual(self.onglets(), [])
        self.assertEqual(reponse.cookies[onglets.TEMOIN].value, '')          # le témoin vide est retiré
        self.assertNotContains(self.client.get('/'), 'data-cle=')

    def test_fermer_un_autre_onglet_laisse_sur_la_page(self):
        self.ouvrir('souches', 'usines')
        reponse = self.fermer(cle='e:souches', courant='e:usines', suivant='/e/usines/?q=a')
        self.assertRedirects(reponse, '/e/usines/?q=a', fetch_redirect_response=False)
        self.assertEqual(self.cles(), ['e:usines'])

    def test_fermer_depuis_l_accueil_y_laisse(self):
        self.ouvrir('souches', 'usines')
        reponse = self.fermer(cle='e:usines', courant='', suivant='/')
        self.assertRedirects(reponse, '/', fetch_redirect_response=False)
        self.assertEqual(self.cles(), ['e:souches'])

    def test_fermer_un_onglet_inconnu_ne_change_rien(self):
        self.ouvrir('souches', 'usines')
        for champs in ({'cle': 'e:inconnu'}, {'autres': 'e:inconnu'}, {}):
            reponse = self.fermer(courant='e:usines', suivant='/e/usines/', **champs)
            self.assertRedirects(reponse, '/e/usines/', fetch_redirect_response=False)
            self.assertEqual(self.cles(), ['e:souches', 'e:usines'], champs)

    def test_fermer_les_autres(self):
        self.ouvrir('souches', 'usines', 'entrepots')
        reponse = self.fermer(autres='e:entrepots', courant='e:entrepots', suivant='/e/entrepots/?q=a')
        self.assertRedirects(reponse, '/e/entrepots/?q=a', fetch_redirect_response=False)    # depuis l'onglet gardé
        self.assertEqual(self.cles(), ['e:entrepots'])
        self.client.get('/e/souches/?q=b')
        self.ouvrir('usines')
        reponse = self.fermer(autres='e:souches', courant='e:usines', suivant='/e/usines/')
        self.assertRedirects(reponse, '/e/souches/?q=b', fetch_redirect_response=False)      # depuis un autre
        self.assertEqual(self.cles(), ['e:souches'])

    def test_tout_fermer(self):
        self.ouvrir('souches', 'usines')
        reponse = self.fermer(tous='1', courant='e:usines', suivant='/e/usines/')
        self.assertRedirects(reponse, '/', fetch_redirect_response=False)
        self.assertEqual(self.onglets(), [])

    def test_la_redirection_n_accepte_qu_une_adresse_locale(self):
        for suivant in ('https://ailleurs.example/', '//ailleurs.example/', '/\\ailleurs.example',
                        'https:ailleurs.example', 'javascript:alert(1)', 'e/usines/', ' /e/usines/', ''):
            self.ouvrir('souches', 'usines')
            reponse = self.fermer(cle='e:souches', courant='e:usines', suivant=suivant)
            self.assertRedirects(reponse, '/', fetch_redirect_response=False, msg_prefix=repr(suivant))
            self.assertEqual(self.cles(), ['e:usines'], suivant)

    def test_la_fermeture_exige_un_post_et_une_session(self):
        self.ouvrir('souches')
        self.assertEqual(self.client.get(FERMER).status_code, 405)
        self.assertEqual(self.cles(), ['e:souches'])
        self.client.logout()
        reponse = self.fermer(tous='1')
        self.assertRedirects(reponse, f'/connexion/?next={FERMER}', fetch_redirect_response=False)
        self.assertNotIn(onglets.TEMOIN, reponse.cookies)

    def test_la_fermeture_exige_le_jeton_du_formulaire(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.chef)
        page = client.get('/e/souches/')
        self.assertEqual(client.post(FERMER, {'tous': '1'}).status_code, 403)
        jeton = page.context['csrf_token']
        reponse = client.post(FERMER, {'tous': '1', 'csrfmiddlewaretoken': str(jeton)})
        self.assertRedirects(reponse, '/', fetch_redirect_response=False)
