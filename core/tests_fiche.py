"""La fiche d'un document, à la manière d'Axelor : barre d'outils, barre d'état, panneaux, actions sur le côté, volets.

La fiche ne propose que ce que le profil peut faire, revient à la liste telle qu'on l'a laissée, et ne lit rien de plus
qu'avant dans la base. Sa saisie reprend ses panneaux, sans perdre un champ.
"""
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from achats.models import AvenantCommande, CommandeAchat, DemandeAchat
from core import fiche
from core.crud import REGISTRE, fabrique
from core.models import Historique, PieceJointe, Souche, Tiers
from frais.models import NoteFrais

OUTILS = '<div class="barre-outils">'
ETATS = '<ol class="etats" aria-label="Statut">'
COURANT = '<li class="courant" aria-current="step">{}</li>'
ECHEC = '<li class="courant ko" aria-current="step">{}</li>'
LATERAL = '<aside class="lateral">'
FEUILLET = '<section class="feuillet" data-titre="{0}" data-nombre="{1}"><h2>{0} <span class="nombre">({1})</span></h2>'
SAISIE = '<form method="post" class="fiche-saisie"'
ENREGISTRER = '<button class="btn primaire"><i class="ic ic-valider" aria-hidden="true"></i>Enregistrer</button>'
ANNULER = '<a class="btn" href="{}"><i class="ic ic-retour" aria-hidden="true"></i>Annuler</a>'
PANNEAU = '<div class="carte">'
CHAMP = '<div class="champ">'


def entre(contenu, debut, fin):
    """Le morceau de page qui va de `debut` jusqu'à `fin`, non compris."""
    i = contenu.index(debut)
    return contenu[i:contenu.index(fin, i)]


class Plan(HTMLParser):
    """L'emboîtement des blocs d'une page : dans quels blocs se trouve un texte, et si chaque bloc ouvert est refermé à
    sa place."""
    BLOCS = {'main', 'nav', 'div', 'section', 'aside', 'article', 'header', 'form', 'details', 'table', 'thead',
             'tbody', 'ol', 'ul', 'dl', 'select', 'h1', 'h2'}

    def __init__(self, contenu):
        super().__init__(convert_charrefs=True)
        self.pile, self.lieux, self.defauts = [], {}, []
        self.feed(contenu)
        self.close()
        self.defauts += [f'<{balise}> jamais fermé' for balise, _classe in self.pile]

    def handle_starttag(self, balise, attributs):
        if balise in self.BLOCS:
            self.pile.append((balise, dict(attributs).get('class') or ''))

    def handle_endtag(self, balise):
        if balise not in self.BLOCS:
            return
        if self.pile and self.pile[-1][0] == balise:
            self.pile.pop()
            return
        self.defauts.append(f'</{balise}> inattendu dans {[b for b, _classe in self.pile][-4:]}')
        ouverts = [b for b, _classe in self.pile]
        if balise in ouverts:                                      # reprend au bloc que cette balise ferme
            del self.pile[len(ouverts) - 1 - ouverts[::-1].index(balise):]

    def handle_data(self, texte):
        if texte.strip():
            self.lieux.setdefault(texte.strip(), []).append([classe for _balise, classe in self.pile])

    def blocs_de(self, texte):
        """Pour chaque endroit où ce texte se lit, les classes des blocs qui le contiennent, du plus large au plus
        proche."""
        return self.lieux.get(texte, [])


class Base(TestCase):
    """La base de démonstration, un administrateur, une acheteuse, un lecteur, et une commande remise en brouillon."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.chef = User.objects.create_superuser('chef', password='x')
        cls.acheteuse = User.objects.get(username='achats')
        cls.lecteur = User.objects.get(username='compta')
        cls.commande = CommandeAchat.objects.filter(statut='VALIDEE').order_by('pk').first()
        CommandeAchat.objects.filter(pk=cls.commande.pk).update(statut='BROUILLON')
        cls.commande.refresh_from_db()
        cls.souche = Souche.objects.order_by('pk').first()

    def setUp(self):
        self.client.force_login(self.chef)

    def passer(self, statut):
        CommandeAchat.objects.filter(pk=self.commande.pk).update(statut=statut)
        self.commande.refresh_from_db()

    def fiche(self, objet=None, slug='commandes-achat', utilisateur=None):
        """(la page, son contenu) de la fiche d'un document — la commande en brouillon par défaut."""
        if utilisateur is not None:
            self.client.force_login(utilisateur)
        page = self.client.get(reverse('detail', args=[slug, (objet or self.commande).pk]))
        self.assertEqual(page.status_code, 200, slug)
        return page, page.content.decode()


class BarreDEtat(Base):
    SUITE = ['Brouillon', 'En attente de validation', 'Validée — en réception', 'Soldée']

    def test_les_etats_suivent_les_choix_du_statut(self):
        self.assertEqual(fiche.etats(self.commande), [(self.SUITE[0], True)] + [(e, False) for e in self.SUITE[1:]])
        _page, contenu = self.fiche()
        self.assertEqual(contenu.count('class="etats"'), 1)
        self.assertEqual(entre(contenu, ETATS, '</ol>'), ETATS + COURANT.format('Brouillon')
                         + '<li>En attente de validation</li><li>Validée — en réception</li><li>Soldée</li>')
        # le statut avance, la barre aussi
        self.passer('VALIDEE')
        self.assertEqual([libelle for libelle, courant in fiche.etats(self.commande) if courant], [self.SUITE[2]])
        _page, contenu = self.fiche()
        self.assertIn('<li>En attente de validation</li>' + COURANT.format('Validée — en réception'), contenu)
        self.assertEqual(contenu.count('aria-current="step"'), 1)

    def test_un_statut_d_echec_n_apparait_que_s_il_est_courant(self):
        for statut, libelle in (('REFUSEE', 'Refusée'), ('ANNULEE', 'Annulée')):
            self.passer(statut)
            self.assertEqual(fiche.etats(self.commande), [(e, False) for e in self.SUITE] + [(libelle, True)])
            _page, contenu = self.fiche()
            self.assertIn('<li>Soldée</li>' + ECHEC.format(libelle) + '</ol>', contenu)
            self.assertEqual(contenu.count('aria-current="step"'), 1)
        # un échec déclaré au milieu des choix y garde sa place
        demande = DemandeAchat.objects.order_by('pk').first()
        DemandeAchat.objects.filter(pk=demande.pk).update(statut='REFUSEE')
        demande.refresh_from_db()
        self.assertEqual(fiche.etats(demande), [
            ('Brouillon', False), ("En attente d'approbation", False), ("Approuvée — appel d'offres", False),
            ('Refusée', True), ('Commandée', False)])
        DemandeAchat.objects.filter(pk=demande.pk).update(statut='COMMANDEE')
        demande.refresh_from_db()
        self.assertEqual([libelle for libelle, _courant in fiche.etats(demande)],
                         ['Brouillon', "En attente d'approbation", "Approuvée — appel d'offres", 'Commandée'])

    def test_un_statut_hors_des_choix_s_affiche_quand_meme(self):
        self.passer('ARCHIVEE')
        self.assertEqual(fiche.etats(self.commande), [(e, False) for e in self.SUITE] + [('ARCHIVEE', True)])
        self.assertIn('<li>Soldée</li>' + COURANT.format('ARCHIVEE') + '</ol>', self.fiche()[1])
        # il est écrit tel quel, jamais interprété
        self.passer('<b>x')
        _page, contenu = self.fiche()
        self.assertIn(COURANT.format('&lt;b&gt;x'), contenu)
        self.assertNotIn('<b>x', contenu)

    def test_un_statut_vide_ne_designe_aucune_etape(self):
        self.passer('')
        self.assertEqual(fiche.etats(self.commande), [(e, False) for e in self.SUITE])
        _page, contenu = self.fiche()
        self.assertIn(ETATS + '<li>Brouillon</li>', contenu)
        self.assertNotIn('aria-current="step"', contenu)

    def test_pas_de_barre_sans_statut_a_choix(self):
        self.assertEqual(fiche.etats(self.souche), [])                      # pas de champ « statut »
        self.assertNotIn('class="etats"', self.fiche(self.souche, 'souches')[1])
        libre = SimpleNamespace(statut='OUVERT', _meta=SimpleNamespace(get_field=lambda nom: SimpleNamespace(
            choices=None, flatchoices=[])))
        self.assertEqual(fiche.etats(libre), [])                            # un statut en saisie libre
        # un « statut » qui lie un autre document n'a pas de choix déclarés : pas de barre non plus
        for slug, r in REGISTRE.items():
            champ = next((f for f in r.modele._meta.fields if f.name == 'statut'), None)
            if champ is not None and not champ.choices:
                self.assertEqual(fiche.etats(r.modele()), [], slug)


class Fiche(Base):
    RETOUR = '<a class="btn" href="{}"><i class="ic ic-retour" aria-hidden="true"></i>{}</a>'

    def test_le_retour_a_la_liste_reprend_la_recherche(self):
        _page, contenu = self.fiche(self.souche, 'souches')
        self.assertIn(self.RETOUR.format('/e/souches/', 'Souches de numérotation'), contenu)
        self.client.get('/e/souches/?q=fac&page=1')
        _page, contenu = self.fiche(self.souche, 'souches')
        self.assertIn(self.RETOUR.format('/e/souches/?q=fac&amp;page=1', 'Souches de numérotation'), contenu)
        # la liste d'un autre écran ne s'y mêle pas
        self.assertIn(self.RETOUR.format('/e/commandes-achat/', escape("Commandes d'achat")), self.fiche()[1])

    def test_la_barre_d_outils(self):
        _page, contenu = self.fiche()
        self.assertEqual(contenu.count(OUTILS), 1)
        barre = entre(contenu, OUTILS, '<div class="titre-fiche">')
        creer, modifier = reverse('creer', args=['commandes-achat']), reverse(
            'modifier', args=['commandes-achat', self.commande.pk])
        attendus = [self.RETOUR.format('/e/commandes-achat/', escape("Commandes d'achat")),
                    f'<a class="btn" href="{creer}"><i class="ic ic-plus" aria-hidden="true"></i>Nouveau</a>',
                    f'<a class="btn" href="{modifier}"><i class="ic ic-crayon" aria-hidden="true"></i>Modifier</a>',
                    f'<a class="btn icone" href="{reverse("detail", args=["commandes-achat", self.commande.pk])}" '
                    'aria-label="Actualiser" title="Actualiser"><i class="ic ic-actualiser" aria-hidden="true"></i>'
                    '</a>']
        places = [barre.find(a) for a in attendus]
        self.assertNotIn(-1, places, barre)
        self.assertEqual(places, sorted(places))                   # dans cet ordre
        # le titre du document, une seule fois, sous la barre, avec la barre d'état
        self.assertEqual(contenu.count('<h1>'), 1)
        self.assertIn(f'<div class="titre-fiche"><h1>{self.commande}</h1>{ETATS}', contenu)

    def test_supprimer_et_les_liens_de_l_ecran_sont_dans_la_barre(self):
        note = NoteFrais.objects.filter(statut='BROUILLON').order_by('pk').first()
        page, contenu = self.fiche(note, 'notes-frais')
        self.assertTrue(page.context['peut_supprimer'])
        barre = entre(contenu, OUTILS, '<div class="titre-fiche">')
        self.assertIn(f'action="{reverse("supprimer", args=["notes-frais", note.pk])}"', barre)
        self.assertIn('<button class="btn danger"><i class="ic ic-corbeille" aria-hidden="true"></i>Supprimer</button>',
                      barre)
        # les liens que l'écran déclare suivent
        premiers = ((slug, r, r.modele.objects.order_by('pk').first()) for slug, r in REGISTRE.items())
        slug, objet, liens = next((slug, o, r.liens(o)) for slug, r, o in premiers if o is not None and r.liens(o))
        _page, contenu = self.fiche(objet, slug)
        barre = entre(contenu, OUTILS, '<div class="titre-fiche">')
        for libelle, url in liens:
            self.assertIn(f'<a class="btn" href="{escape(url)}">{escape(libelle)}</a>', barre)

    def test_supprimer_ne_s_offre_que_la_ou_la_suppression_est_permise(self):
        page, contenu = self.fiche()                               # un écran sans suppression : rien, même au chef
        self.assertFalse(page.context['peut_supprimer'])
        self.assertNotIn('Supprimer</button>', contenu)
        note = NoteFrais.objects.exclude(statut='BROUILLON').order_by('pk').first()
        page, contenu = self.fiche(note, 'notes-frais')            # un document qui n'est plus modifiable : rien
        self.assertFalse(page.context['peut_supprimer'])
        self.assertNotIn('Supprimer</button>', contenu)
        r = REGISTRE['bareme-missions']                            # qui lit l'écran sans y agir ne supprime pas
        self.assertTrue(r.suppression)
        page, contenu = self.fiche(r.modele.objects.order_by('pk').first(), 'bareme-missions', self.lecteur)
        self.assertFalse(page.context['peut_agir'])
        self.assertFalse(page.context['peut_supprimer'])
        self.assertNotIn('Supprimer</button>', contenu)

    def actions_de_ligne(self, objet, slug, volet, utilisateur):
        """Les libellés des actions offertes sur les lignes d'un volet de la fiche, à ce profil."""
        page, _contenu = self.fiche(objet, slug, User.objects.get(username=utilisateur))
        tableau = next(t for t in page.context['tableaux'] if t['l'].titre == volet)
        self.assertTrue(tableau['objets'], volet)
        return {a.libelle for _ligne, offertes in tableau['objets'] for a in offertes}

    def test_une_action_de_ligne_suit_ses_roles_a_defaut_ceux_de_l_ecran(self):
        # sans rôles propres, ceux de l'écran : qui lit l'ordre de fabrication sans y agir n'a aucune action de ligne
        ordre = REGISTRE['of-production'].modele.objects.order_by('pk').first()
        ordre.paniers.update(statut='BROUILLON')
        paniers = 'Déclaration des paniers'
        self.assertEqual(self.actions_de_ligne(ordre, 'of-production', paniers, 'production'),
                         {'Passer au contrôle', 'Valider'})
        self.assertEqual(self.actions_de_ligne(ordre, 'of-production', paniers, 'compta'), set())
        # avec ses rôles propres, eux seuls : la note de frais s'ouvre à qui l'approuve, pas ses corrections comptables
        note = NoteFrais.objects.filter(statut='APPROUVEE').exclude(approbateur=None).order_by('pk').first()
        self.assertEqual(self.actions_de_ligne(note, 'notes-frais', 'Dépenses', 'compta'),
                         {'Catégorie et TVA', 'Imputation'})
        self.assertEqual(self.actions_de_ligne(note, 'notes-frais', 'Dépenses', note.approbateur.username), set())

    def test_les_actions_du_circuit_sont_dans_le_panneau_lateral(self):
        page, contenu = self.fiche(utilisateur=self.acheteuse)
        self.assertEqual([a.libelle for a in page.context['actions']], ['Envoyer en validation'])
        self.assertEqual(contenu.count(LATERAL), 1)
        panneau = entre(contenu, LATERAL, '</aside>')
        self.assertIn('<h2>Actions</h2>', panneau)
        self.assertIn('Envoyer en validation</button>', panneau)
        self.assertIn(f'action="{reverse("action", args=["commandes-achat", self.commande.pk, "soumettre"])}"', panneau)
        self.assertEqual(contenu.count('Envoyer en validation'), 1)             # nulle part ailleurs
        self.assertIn('<div class="fiche-corps avec-lateral">', contenu)
        # une action à saisie garde son volet de saisie
        self.passer('VALIDEE')
        page, contenu = self.fiche(utilisateur=self.acheteuse)
        a_saisie = [a.libelle for a in page.context['actions'] if a.champs]
        self.assertTrue(a_saisie)
        panneau = entre(contenu, LATERAL, '</aside>')
        self.assertEqual(panneau.count('<details class="saisie">'), len(a_saisie))
        self.assertEqual(panneau.count('class="volet"'), len(a_saisie))
        # sans action à faire, pas de panneau : les sections prennent toute la largeur
        page, contenu = self.fiche(utilisateur=self.lecteur)
        self.assertEqual(page.context['actions'], [])
        self.assertNotIn('<aside', contenu)
        self.assertIn('<div class="fiche-corps">', contenu)

    def test_les_sections_sont_des_panneaux(self):
        page, contenu = self.fiche()
        corps = entre(contenu, '<div class="fiche-corps', '<section class="feuillet"')
        principal = entre(corps, '<div class="principal">', LATERAL)
        sections = [(titre, champs) for titre, champs in page.context['sections'] if champs]
        self.assertEqual(len(sections), 2)
        self.assertEqual(principal.count('<div class="carte">'), 2)
        self.assertEqual(principal.count('<dl class="fiche">'), 2)
        self.assertIn('<div class="carte"><h2>Frais logistiques (module 5)</h2>', principal)
        for _titre, champs in sections:
            for libelle, _chemin in champs:
                self.assertIn(f'<dt>{escape(libelle)}</dt>', principal)

    def test_sans_section_la_fiche_montre_tous_les_champs_de_l_ecran(self):
        r = REGISTRE['souches']
        self.assertFalse(r.sections)
        page, contenu = self.fiche(self.souche, 'souches')
        sections = [(titre, [chemin for _libelle, chemin in champs]) for titre, champs in page.context['sections']]
        self.assertEqual(sections, [('', list(r.champs))])
        self.assertEqual((contenu.count('<dl class="fiche">'), contenu.count('<dt>')), (1, len(r.champs)))
        for libelle in ('Code souche', 'Libellé', 'Préfixe', 'Longueur du compteur'):
            self.assertIn(f'<dt>{libelle}</dt>', contenu)

    def test_le_gabarit_de_l_ecran_reste_en_pleine_largeur(self):
        avenant = AvenantCommande.objects.order_by('pk').first()
        page, contenu = self.fiche(avenant, 'avenants-commande')
        plan = Plan(contenu)
        self.assertEqual(plan.defauts, [])
        (blocs,) = plan.blocs_de("Circuit d'approbation")
        self.assertEqual(blocs[-2:], ['page', ''])                 # le titre du gabarit, directement dans la page
        libelle = next(libelle for _titre, champs in page.context['sections'] for libelle, _chemin in champs)
        dans_le_corps = [b for b in plan.blocs_de(libelle) if 'principal' in b]
        self.assertEqual(len(dans_le_corps), 1)
        self.assertEqual([c.split(' ')[0] for c in dans_le_corps[0][-5:]],
                         ['fiche-corps', 'principal', 'carte', 'fiche', ''])

    def test_chaque_tableau_est_un_volet(self):
        Historique.objects.create(objet_type=self.commande._meta.verbose_name.capitalize(),
                                  objet_id=str(self.commande.pk), action='Essai', detail='Un détail <i>brut</i>')
        page, contenu = self.fiche()
        tableaux = [(t['l'].titre, len(t['objets'])) for t in page.context['tableaux'] if t['objets'] or t['form']]
        self.assertEqual([titre for titre, _n in tableaux],
                         ['Lignes de commande', 'Réceptions', "Avenants et demandes d'annulation"])
        self.assertGreater(tableaux[0][1], 1)
        attendus = [FEUILLET.format(escape(titre), n) for titre, n in tableaux]
        attendus.append(FEUILLET.format('Pièces jointes', 0))
        attendus.append('<section class="feuillet" data-titre="Historique"><h2>Historique</h2>')
        places = [contenu.find(a) for a in attendus]
        self.assertNotIn(-1, places, attendus)
        self.assertEqual(places, sorted(places))                   # tableaux, pièces jointes, puis historique
        self.assertEqual(contenu.count('<section class="feuillet"'), len(attendus))
        self.assertEqual(contenu.count('</section>'), len(attendus))
        # chaque volet est un bloc de la page, hors des colonnes de la fiche
        plan = Plan(contenu)
        self.assertEqual(plan.defauts, [])
        for titre in ('Lignes de commande', 'Réceptions', 'Pièces jointes', 'Historique'):
            self.assertIn(['page', 'feuillet', ''], [b[-3:] for b in plan.blocs_de(titre)], titre)
        # l'historique se lit en fil : date, auteur, action, détail
        fil = entre(contenu, '<ol class="fil">', '</ol>')
        self.assertEqual(fil.count('<li>'), len(page.context['historique']))
        self.assertIn('<b>Essai</b>', fil)
        self.assertIn('Un détail &lt;i&gt;brut&lt;/i&gt;', fil)

    def test_les_justificatifs_d_une_ligne_ne_sont_que_les_siens(self):
        note = NoteFrais.objects.filter(depenses__isnull=False).order_by('pk').first()
        depense = note.depenses.order_by('pk').first()
        PieceJointe.objects.create(objet_type=depense._meta.label, objet_id=depense.pk, fichier='pieces/ticket.pdf',
                                   libelle='ticket.pdf')
        # la pièce d'un autre document qui porte le même identifiant ne s'y mêle pas
        PieceJointe.objects.create(objet_type=self.commande._meta.label, objet_id=depense.pk,
                                   fichier='pieces/intrus.pdf', libelle='intrus.pdf')
        # ni celle d'une dépense d'une autre note, que la fiche ne lit même pas
        ailleurs = type(depense).objects.exclude(note=note).order_by('pk').first()
        PieceJointe.objects.create(objet_type=depense._meta.label, objet_id=ailleurs.pk, fichier='pieces/autre.pdf',
                                   libelle='autre.pdf')
        page, contenu = self.fiche(note, 'notes-frais')
        pieces = next(t['pieces'] for t in page.context['tableaux'] if t['pieces'] is not None)
        self.assertEqual({cle: [p.libelle for p in liste] for cle, liste in pieces.items()},
                         {depense.pk: ['ticket.pdf']})
        self.assertIn('ticket.pdf</a>', contenu)
        self.assertNotIn('intrus.pdf', contenu)
        self.assertNotIn('autre.pdf', contenu)

    def test_l_historique_est_celui_du_document(self):
        genre = self.commande._meta.verbose_name.capitalize()
        ailleurs = CommandeAchat.objects.exclude(pk=self.commande.pk).order_by('pk').first()
        Historique.objects.create(objet_type=genre, objet_id=str(self.commande.pk), action='Ici')
        Historique.objects.create(objet_type=genre, objet_id=str(ailleurs.pk), action='Ailleurs')
        page = self.client.get(reverse('detail', args=['commandes-achat', self.commande.pk]))
        self.assertEqual({h.objet_id for h in page.context['historique']}, {str(self.commande.pk)})
        self.assertContains(page, '<b>Ici</b>')
        self.assertNotContains(page, '<b>Ailleurs</b>')

    def test_un_tableau_vide_sans_saisie_n_a_pas_de_volet(self):
        _page, contenu = self.fiche(self.souche, 'souches')        # ni lignes, ni pièces jointes, ni historique
        self.assertNotIn('<section', contenu)
        page, contenu = self.fiche(utilisateur=self.lecteur)       # le lecteur voit les lignes, sans formulaire
        self.assertTrue(all(t['form'] is None for t in page.context['tableaux']))
        self.assertIn(FEUILLET.format('Lignes de commande', len(page.context['tableaux'][0]['objets'])), contenu)

    def test_la_fiche_ne_propose_rien_d_interdit(self):
        _page, contenu = self.fiche()
        permis = ('Nouveau</a>', 'Modifier</a>', 'Joindre un fichier', 'Ajouter une ligne',
                  reverse('creer', args=['commandes-achat']))
        for texte in permis:
            self.assertIn(texte, contenu)                           # l'administrateur les voit
        page, contenu = self.fiche(utilisateur=self.lecteur)
        self.assertFalse(page.context['peut_creer'])
        for texte in ('Nouveau', 'Modifier', 'Supprimer', 'Joindre un fichier', 'Ajouter une ligne', 'Retirer',
                      reverse('creer', args=['commandes-achat'])):
            self.assertNotIn(texte, contenu, texte)
        self.assertNotIn('<form', entre(contenu, '<div class="page">', '</main>'))      # rien à envoyer
        # qui agit sur l'écran sans pouvoir créer n'a pas « Nouveau »
        sans_creation = next(slug for slug, r in REGISTRE.items() if not r.creation and r.modele.objects.exists())
        r = REGISTRE[sans_creation]
        page, contenu = self.fiche(r.modele.objects.order_by('pk').first(), sans_creation, self.chef)
        self.assertFalse(page.context['peut_creer'])
        self.assertNotIn('Nouveau</a>', contenu)
        # ni sur un écran qui n'a rien à saisir : sa page de création n'existe pas
        with mock.patch.object(REGISTRE['souches'], 'champs', None):
            page, contenu = self.fiche(self.souche, 'souches')
            self.assertEqual(self.client.get(reverse('creer', args=['souches'])).status_code, 404)
        self.assertFalse(page.context['peut_creer'])
        self.assertNotIn('Nouveau</a>', contenu)

    def test_la_fiche_ne_lit_rien_de_plus(self):
        # relevé sur le code d'avant la refonte : la présentation ne doit rien coûter à la base
        for nom, utilisateur, slug, objet, attendu in (
                ('administrateur', self.chef, 'commandes-achat', self.commande, 31),
                ('administrateur', self.chef, 'souches', self.souche, 5),
                ('acheteuse', self.acheteuse, 'commandes-achat', self.commande, 40),
                ('lecteur', self.lecteur, 'commandes-achat', self.commande, 35)):
            self.fiche(objet, slug, utilisateur)                   # la connexion et la première lecture
            with CaptureQueriesContext(connection) as requetes:
                self.fiche(objet, slug)
            self.assertEqual(len(requetes), attendu, (nom, slug))


class ToutesLesFiches(Base):
    def test_la_fiche_de_chaque_ecran_s_affiche(self):
        vues = 0
        for slug, r in REGISTRE.items():
            objet = r.modele.objects.order_by('pk').first()
            if objet is None:
                continue
            page = self.client.get(reverse('detail', args=[slug, objet.pk]))
            if page.status_code == 404:                            # hors du périmètre de l'écran
                continue
            self.assertEqual(page.status_code, 200, slug)
            contenu = page.content.decode()
            vues += 1
            self.assertEqual((contenu.count(OUTILS), contenu.count('<h1>'), contenu.count('<div class="fiche-corps'),
                              contenu.count('<div class="principal">')), (1, 1, 1, 1), slug)
            self.assertEqual(contenu.count('<section class="feuillet"'), contenu.count('</section>'), slug)
            self.assertEqual(contenu.count(LATERAL), 1 if page.context['actions'] else 0, slug)
            self.assertEqual(contenu.count('class="etats"'), 1 if fiche.etats(objet) else 0, slug)
            self.assertLessEqual(contenu.count('aria-current="step"'), 1, slug)
            self.assertEqual(Plan(contenu).defauts, [], slug)       # aucun bloc mal refermé
        self.assertGreater(vues, 100)


class Saisie(Base):
    """L'écran de saisie : une barre d'outils qui reste sous la main, les champs rangés dans les panneaux de la
    fiche."""

    def saisie(self, nom, *arguments, utilisateur=None):
        """(la page, le contenu de son formulaire) d'un écran de saisie."""
        if utilisateur is not None:
            self.client.force_login(utilisateur)
        page = self.client.get(reverse(nom, args=arguments))
        self.assertEqual(page.status_code, 200, arguments)
        return page, self.formulaire(page)

    def formulaire(self, page):
        contenu = page.content.decode()
        self.assertEqual(contenu.count(SAISIE), 1)
        return entre(contenu, SAISIE, '</form>')

    def panneaux(self, page):
        self.assertIn('panneaux', page.context)
        return [(titre, [champ.name for champ in champs]) for titre, champs in page.context['panneaux']]

    def test_les_champs_se_regroupent_par_section(self):
        page, saisie = self.saisie('creer', 'centres-cout')
        self.assertEqual(self.panneaux(page), [
            ('Centre de coûts', ['code', 'libelle', 'type', 'activite', 'centre_gestion', 'actif']),
            ('Axes croisés et répartition', ['usine', 'zone', 'unite_oeuvre', 'achats_stockes'])])
        # chaque panneau est une carte que son titre ouvre, ses champs dans l'ordre du formulaire
        self.assertEqual(saisie.count(PANNEAU), 2)
        self.assertEqual(saisie.count(CHAMP), 10)
        premier = entre(saisie, PANNEAU + '<h2>Centre de coûts</h2>', PANNEAU + '<h2>Axes croisés et répartition</h2>')
        self.assertEqual([premier.count(f'name="{nom}"') for nom in ('code', 'actif', 'usine')], [1, 1, 0])
        self.assertLess(premier.index('name="centre_gestion"'), premier.index('name="actif"'))
        second = saisie[saisie.index(PANNEAU + '<h2>Axes croisés et répartition</h2>'):]
        self.assertEqual([second.count(f'name="{nom}"') for nom in ('usine', 'achats_stockes', 'code')], [1, 1, 0])

    def test_une_section_sans_champ_a_saisir_n_a_pas_de_panneau(self):
        # la commande : sa seconde section, « Frais logistiques (module 5) », ne montre que des liens calculés
        page, saisie = self.saisie('creer', 'commandes-achat')
        self.assertEqual(self.panneaux(page), [('', ['fournisseur', 'date', 'entrepot', 'devise', 'taux_change',
                                                     'conditions', 'bon_capex'])])
        self.assertEqual((saisie.count(PANNEAU), saisie.count('<h2>')), (1, 0))
        self.assertNotIn('Frais logistiques', saisie)

    def test_sans_section_un_seul_panneau(self):
        page, saisie = self.saisie('creer', 'souches')
        self.assertEqual(self.panneaux(page), [('', ['code', 'libelle', 'prefixe', 'annee', 'longueur', 'prochain',
                                                     'raz', 'active'])])
        self.assertEqual((saisie.count(PANNEAU), saisie.count('<h2>'), saisie.count(CHAMP)), (1, 0, 8))

    def test_un_champ_que_la_fiche_montre_autrement_suit_son_voisin(self):
        # la fiche d'une règle montre « débit » et « crédit », calculés : les comptes se saisissent après le journal
        page, _saisie = self.saisie('creer', 'regles-comptables')
        self.assertEqual(self.panneaux(page), [
            ('', ['evenement', 'journal', 'compte_debit', 'compte_credit']),
            ('Imputation analytique par défaut', ['centre_debit', 'centre_credit'])])
        # les premiers champs, sans voisin avant eux, rejoignent le suivant ; les panneaux gardent l'ordre de la fiche
        sections = [('Compteur', ['prochain', 'exemple', 'longueur']), ('Numéro', ['prefixe'])]
        with mock.patch.object(REGISTRE['souches'], 'sections', sections):
            page, saisie = self.saisie('creer', 'souches')
        self.assertEqual(self.panneaux(page), [('Compteur', ['longueur', 'prochain', 'raz', 'active']),
                                               ('Numéro', ['code', 'libelle', 'prefixe', 'annee'])])
        self.assertLess(saisie.index('<h2>Compteur</h2>'), saisie.index('<h2>Numéro</h2>'))

    def test_un_champ_que_deux_sections_nomment_se_saisit_dans_la_premiere(self):
        sections = [('Numéro', ['code', 'prefixe']), ('Compteur', ['prefixe', 'prochain'])]
        with mock.patch.object(REGISTRE['souches'], 'sections', sections):
            page, _saisie = self.saisie('creer', 'souches')
        self.assertEqual(self.panneaux(page), [('Numéro', ['code', 'libelle', 'prefixe', 'annee', 'longueur']),
                                               ('Compteur', ['prochain', 'raz', 'active'])])

    def test_des_sections_sans_rien_a_saisir_laissent_un_seul_panneau(self):
        sections = [('Aperçu', ['exemple']), ('Suivi', ['periode_courante'])]
        with mock.patch.object(REGISTRE['souches'], 'sections', sections):
            page, saisie = self.saisie('creer', 'souches')
        self.assertEqual(self.panneaux(page), [('', ['code', 'libelle', 'prefixe', 'annee', 'longueur', 'prochain',
                                                     'raz', 'active'])])
        self.assertEqual((saisie.count(PANNEAU), saisie.count('<h2>')), (1, 0))

    def test_la_modification_d_une_ligne_garde_un_panneau(self):
        ligne = self.commande.lignes.order_by('pk').first()
        page, saisie = self.saisie('ligne_modifier', 'commandes-achat', self.commande.pk, 'lignes', ligne.pk)
        self.assertEqual(self.panneaux(page), [('', ['article', 'quantite', 'prix_unitaire', 'precision',
                                                     'centre_cout'])])
        self.assertEqual((saisie.count(PANNEAU), saisie.count('<h2>'), saisie.count(CHAMP)), (1, 0, 5))
        self.assertIn('<h1>Lignes de commande — modifier une ligne</h1>', saisie)
        self.assertIn(ANNULER.format(reverse('detail', args=['commandes-achat', self.commande.pk])), saisie)

    def test_la_modification_d_une_ligne_reste_dans_l_onglet_de_son_ecran(self):
        ligne = self.commande.lignes.order_by('pk').first()
        adresse = reverse('ligne_modifier', args=['commandes-achat', self.commande.pk, 'lignes', ligne.pk])
        page = self.client.get(adresse)
        self.assertContains(page, '<div class="onglet courant" data-cle="e:commandes-achat" ')
        self.assertEqual(page.content.decode().count('data-cle='), 1)

    def test_la_modification_d_une_ligne_enregistre_et_le_dit(self):
        ligne = self.commande.lignes.order_by('pk').first()
        adresse = reverse('ligne_modifier', args=['commandes-achat', self.commande.pk, 'lignes', ligne.pk])
        saisie = {'article': ligne.article_id, 'quantite': '7', 'prix_unitaire': '1250', 'precision': 'Essai',
                  'centre_cout': ligne.centre_cout_id or ''}
        page = self.client.post(adresse, {**saisie, 'quantite': 'sept'})     # une saisie refusée : rien ne change
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Saisissez un nombre.')
        self.assertContains(page, 'value="Essai"')                           # … et rien n'est perdu
        self.assertNotEqual(self.commande.lignes.get(pk=ligne.pk).precision, 'Essai')
        page = self.client.post(adresse, saisie, follow=True)
        self.assertRedirects(page, reverse('detail', args=['commandes-achat', self.commande.pk]))
        self.assertContains(page, '<li class="success">Ligne modifiée.</li>')
        ligne.refresh_from_db()
        self.assertEqual((ligne.quantite, ligne.prix_unitaire, ligne.precision), (7, 1250, 'Essai'))

    def test_aucun_champ_n_est_perdu_ni_double_sur_aucun_ecran(self):
        ecrans = 0
        for slug, r in REGISTRE.items():
            if not r.champs:
                continue
            form = fabrique(r.modele, r.champs)()
            panneaux = fiche.panneaux_de_saisie(r, form)
            rendus = [champ.name for _titre, champs in panneaux for champ in champs]
            self.assertEqual(sorted(rendus), sorted(form.fields), slug)
            self.assertNotIn([], [champs for _titre, champs in panneaux], slug)       # pas de panneau vide
            titres = [titre for titre, _champs in panneaux]
            self.assertEqual(len(titres), len(set(titres)), slug)
            declares = [titre for titre, _champs in r.sections or []]
            self.assertEqual(titres, [titre for titre in declares if titre in titres] or [''], slug)
            ecrans += 1
        self.assertGreater(ecrans, 100)

    def test_un_formulaire_sans_champ_n_a_pas_de_panneau(self):
        vide = fabrique(Souche, [])()
        self.assertEqual(fiche.panneaux_de_saisie(REGISTRE['souches'], vide), [])

    def test_la_barre_d_outils_de_la_saisie(self):
        _page, saisie = self.saisie('creer', 'souches')
        self.assertEqual(saisie.count(OUTILS), 1)
        barre = entre(saisie, OUTILS, '</div>')
        self.assertLess(barre.index(ENREGISTRER), barre.index(ANNULER.format(reverse('liste', args=['souches']))))
        self.assertEqual((barre.count('<button'), barre.count('<a ')), (1, 1))
        self.assertEqual(saisie.count('<button'), 1)                  # un seul « Enregistrer »
        self.assertIn('<div class="titre-fiche"><h1>Souches de numérotation — nouveau</h1></div>', saisie)
        # la barre s'écrit après les champs : la tabulation les parcourt, puis arrive sur « Enregistrer » ; la feuille
        # de style la remonte sous les onglets, où elle reste pendant qu'on fait défiler la saisie
        self.assertLess(saisie.index('<h1>'), saisie.index(PANNEAU))
        self.assertLess(saisie.rindex(CHAMP), saisie.index(OUTILS))
        self.assertTrue(saisie.rstrip().endswith('Annuler</a>\n</div>'), saisie[-120:])
        with open(finders.find('kode.css'), encoding='utf-8') as feuille:
            styles = feuille.read()
        self.assertIn('.fiche-saisie{display:flex;flex-direction:column}', styles)
        self.assertIn('.fiche-saisie>.barre-outils{order:-1}', styles)

    def test_la_modification_garde_l_en_tete_de_la_fiche(self):
        _page, saisie = self.saisie('modifier', 'commandes-achat', self.commande.pk)
        self.assertIn(ANNULER.format(reverse('detail', args=['commandes-achat', self.commande.pk])), saisie)
        entete = entre(saisie, '<div class="titre-fiche">', PANNEAU)
        self.assertIn(f'<h1>Modifier — {escape(str(self.commande))}</h1>', entete)
        self.assertIn(ETATS, entete)
        self.assertIn(COURANT.format('Brouillon'), entete)
        _page, saisie = self.saisie('modifier', 'souches', self.souche.pk)     # sans statut : pas de barre d'état
        self.assertNotIn('class="etats"', saisie)

    def test_annuler_une_creation_revient_a_la_liste_telle_qu_on_l_a_laissee(self):
        self.client.get(reverse('liste', args=['souches']), {'q': 'fac', 'tri': '-code'})
        _page, saisie = self.saisie('creer', 'souches')
        self.assertIn(ANNULER.format(reverse('liste', args=['souches']) + '?q=fac&amp;tri=-code'), saisie)

    def test_les_erreurs_et_les_aides_restent_a_leur_place(self):
        page = self.client.post(reverse('creer', args=['souches']), {
            'code': '', 'libelle': 'Souche d\'essai', 'longueur': '4', 'prochain': '1', 'raz': 'ANNUELLE', 'annee': ''})
        self.assertEqual(page.status_code, 200)
        saisie = self.formulaire(page)
        # l'erreur d'ensemble au-dessus des panneaux, celle d'un champ dans son bloc
        generale = ('<ul class="errorlist generales"><li>Avec une remise à zéro, l&#x27;année doit figurer dans le '
                    'numéro.</li></ul>')
        self.assertIn(generale, saisie)
        self.assertLess(saisie.index('<h1>'), saisie.index(generale))
        self.assertLess(saisie.index(generale), saisie.index(PANNEAU))
        bloc = entre(saisie, '<label for="id_code">', '<label for="id_libelle">')
        self.assertIn('<li>Ce champ est obligatoire.</li>', bloc)
        self.assertEqual(saisie.count('Ce champ est obligatoire.'), 1)
        self.assertIn('value="Souche d&#x27;essai"', saisie)          # la saisie n'est pas perdue
        self.assertIn('<label for="id_code">Code souche *</label>', saisie)
        self.assertIn('<label for="id_prefixe">Préfixe</label>', saisie)
        # le texte d'aide d'un champ reste sous lui
        _page, saisie = self.saisie('creer', 'vehicules')
        aide = escape('Kilométrage, ou heures-moteur pour un engin : base de l\'entretien et du coût de revient.')
        bloc = entre(saisie, '<label for="id_compteur">', '<label for="id_carburant">')
        self.assertIn(f'</select>\n<div class="aide">{aide}</div></div>', bloc)

    def test_une_saisie_enregistre_toujours(self):
        page = self.client.post(reverse('creer', args=['souches']), {
            'code': 'ESSAI', 'libelle': 'Souche d\'essai', 'prefixe': 'ES-', 'annee': '', 'longueur': '4',
            'prochain': '1', 'raz': 'JAMAIS', 'active': 'on'}, follow=True)
        souche = Souche.objects.filter(code='ESSAI').first()
        self.assertIsNotNone(souche)
        self.assertRedirects(page, reverse('detail', args=['souches', souche.pk]))
        self.assertContains(page, '<li class="success">Enregistré.</li>')        # et le dit, sur la fiche
        page = self.client.post(reverse('modifier', args=['souches', souche.pk]), {
            'code': 'ESSAI', 'libelle': 'Souche renommée', 'prefixe': 'ES-', 'annee': '', 'longueur': '4',
            'prochain': '1', 'raz': 'JAMAIS', 'active': 'on'}, follow=True)
        self.assertRedirects(page, reverse('detail', args=['souches', souche.pk]))
        self.assertContains(page, '<li class="success">Enregistré.</li>')
        souche.refresh_from_db()
        self.assertEqual(souche.libelle, 'Souche renommée')

    def test_le_journal_retient_la_creation_et_ce_qu_une_modification_change(self):
        donnees = {'code': 'ESSAI', 'libelle': 'Souche d\'essai', 'prefixe': 'ES-', 'annee': '', 'longueur': '4',
                   'prochain': '1', 'raz': 'JAMAIS', 'active': 'on'}
        self.client.post(reverse('creer', args=['souches']), donnees)
        souche = Souche.objects.get(code='ESSAI')
        adresse = reverse('modifier', args=['souches', souche.pk])
        self.client.post(adresse, donnees)                                   # enregistrée telle quelle : rien à noter
        self.client.post(adresse, {**donnees, 'libelle': 'Souche renommée', 'longueur': '5'})
        journal = Historique.objects.filter(objet_type=Souche._meta.verbose_name.capitalize(), objet_id=str(souche.pk))
        self.assertEqual([(h.action, h.detail, h.utilisateur) for h in journal.order_by('pk')], [
            ('Création', '', self.chef),
            ('Modification', 'Libellé : Souche d\'essai → Souche renommée ; Longueur du compteur : 4 → 5', self.chef)])

    def test_ce_que_le_modele_refuse_a_l_enregistrement_se_lit_sur_la_saisie(self):
        # sans souche active, un fournisseur ne reçoit pas de code : la règle s'affiche et la saisie n'est pas perdue
        Souche.objects.filter(code=Tiers.SOUCHES['FRAIS_GENERAUX']).update(active=False)
        page = self.client.post(reverse('creer', args=['fournisseurs']), {
            'type': 'FRAIS_GENERAUX', 'nom': 'Garage d\'essai', 'mode_reglement': 'VIREMENT', 'actif': 'on'})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '<li class="error">La souche « FRN » est inactive : aucun numéro ne peut être '
                                  'attribué.</li>')
        self.assertContains(page, 'value="Garage d&#x27;essai"')
        self.assertFalse(Tiers.objects.filter(nom='Garage d\'essai').exists())

    def test_la_saisie_ne_lit_rien_de_plus(self):
        # relevé sur le code d'avant la refonte : les panneaux ne doivent rien coûter à la base
        releve = []
        for utilisateur, nom, *arguments in (
                (self.chef, 'creer', 'commandes-achat'), (self.acheteuse, 'creer', 'commandes-achat'),
                (self.chef, 'modifier', 'commandes-achat', self.commande.pk),
                (self.acheteuse, 'modifier', 'commandes-achat', self.commande.pk),
                (self.chef, 'modifier', 'souches', self.souche.pk)):
            self.client.force_login(utilisateur)
            self.client.get(reverse(nom, args=arguments))                  # la connexion et la première lecture
            with CaptureQueriesContext(connection) as requetes:
                page = self.client.get(reverse(nom, args=arguments))
            self.assertEqual(page.status_code, 200, (nom, arguments))
            releve.append(len(requetes))
        self.assertEqual(releve, [10, 19, 10, 19, 4])


class ToutesLesSaisies(Base):
    def essayer(self, adresse, slug):
        """Le formulaire rendu à cette adresse montre chaque champ une fois ; False si la page n'est pas offerte."""
        page = self.client.get(adresse)
        if page.status_code != 200:
            self.assertIn(page.status_code, (302, 403, 404), adresse)
            return False
        contenu = page.content.decode()
        self.assertEqual((contenu.count(SAISIE), contenu.count(OUTILS), contenu.count('<h1>')), (1, 1, 1), adresse)
        saisie = entre(contenu, SAISIE, '</form>')
        form = page.context['form']
        rendus = [champ.name for _titre, champs in page.context['panneaux'] for champ in champs]
        self.assertEqual(sorted(rendus), sorted(form.fields), adresse)
        self.assertEqual(saisie.count(CHAMP), len(form.fields), adresse)
        for champ in form:
            self.assertEqual(saisie.count(f'<label for="{champ.id_for_label}">'), 1, (adresse, champ.name))
            self.assertIn(f'name="{champ.html_name}"', saisie, adresse)
        self.assertEqual(saisie.count(PANNEAU), len(page.context['panneaux']), adresse)
        self.assertEqual(saisie.count(ENREGISTRER), 1, adresse)
        self.assertEqual(Plan(contenu).defauts, [], adresse)              # aucun bloc mal refermé
        return True

    def test_la_saisie_de_chaque_ecran_montre_tous_ses_champs(self):
        creations = modifications = 0
        for slug, r in REGISTRE.items():
            if r.creation and r.champs:
                creations += self.essayer(reverse('creer', args=[slug]), slug)
            objet = r.modele.objects.order_by('pk').first()
            if objet is not None and r.champs:
                modifications += self.essayer(reverse('modifier', args=[slug, objet.pk]), slug)
        self.assertGreater(creations, 100)
        self.assertGreater(modifications, 60)

    def test_la_saisie_de_chaque_ligne_montre_tous_ses_champs(self):
        vues = 0
        for slug, r in REGISTRE.items():
            for l in r.lignes:
                if not l.champs:
                    continue
                for objet in r.modele.objects.order_by('pk')[:6]:
                    ligne = getattr(objet, l.attr).order_by('pk').first()
                    if ligne is None:
                        continue
                    if self.essayer(reverse('ligne_modifier', args=[slug, objet.pk, l.attr, ligne.pk]), slug):
                        vues += 1
                        break
        self.assertGreater(vues, 15)
