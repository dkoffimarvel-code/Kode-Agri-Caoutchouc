# Une ergonomie à la manière d'Axelor : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : donner à l'ERP l'organisation d'écran d'Axelor — barre du haut, menu à icônes, écrans en onglets, vue
liste (tri, recherche par colonne, filtres enregistrés, export, cartes), vue fiche (barre d'état, panneaux, onglets
internes), favoris — sans toucher aux règles de gestion ni aux droits.

**Architecture** :
- Les pages restent rendues par le serveur. Le cadre générique `core/crud.py` porte la nouvelle liste et la nouvelle
  fiche : les 145 écrans en héritent sans déclaration.
- Modules neufs, un rôle chacun : `core/onglets.py` (état des onglets dans un témoin signé), `core/grille.py` (tri,
  recherche par colonne, export), `core/fiche.py` (barre d'état, panneaux de saisie), `core/interface.py` (vues et
  adresses : fermer un onglet, favoris, filtres), `core/icones.py` (noms et feuille d'icônes),
  `core/templatetags/interface.py` (balises).
- `core/static/kode.css` est réécrit ; `core/static/kode.js`, sans dépendance, n'apporte que du confort : tout
  fonctionne par liens et formulaires.

**Pile technique** : Django 5.2, SQLite ou PostgreSQL ; CSS et JavaScript sans dépendance ; Playwright pour Python
(facultatif) pour les essais de navigateur.

**Conception** : `docs/superpowers/specs/2026-12-02-ergonomie-axelor-design.md`

## Contraintes globales

- **Aucune requête SQL ajoutée** aux pages existantes ; `core/tests_performance.py` passe sans retouche.
- **Contexte lu par les essais, à garder tel quel** : `menu` = `[(groupe, [(titre, url)…])…]`, `entetes` (libellés),
  `totaux`, `page_obj` (50 par page), `liens`, `actions`, `tableaux`, `sections`, `form`.
- **Balisage à garder** : `<li class="{{ m.tags }}">{{ m }}</li>` sans enfant ajouté ; `<option value="…" selected>` ;
  `<td class="num">` ; un seul `<tbody>` dans la liste.
- **Libellés à garder** : « Nouveau », « Modifier », « Supprimer », « Ajouter une ligne », « Ajouter », « Retirer »,
  « Pièces jointes », « Joindre un fichier », « Joindre », « Historique », « Justificatifs », « Aucun élément. »,
  « Aucune ligne. », « Aucune pièce jointe. », « Enregistrer », « Mes notifications », « Utilisateurs et profils »,
  « Déconnexion », « Filtrer ».
- **Mots que le cadre n'écrit jamais** : « Approuver », « Modifier », « Annuler », « Comptabiliser », « Recalculer »,
  « Régulariser », « Soumettre », « FCFA », « œuvre », `<svg`. Une commande interdite à l'utilisateur n'est pas
  affichée.
- **Variables CSS** : les noms actuels restent définis (`--encre --foret --foret-2 --latex --papier --trait --texte
  --doux --accent --ok --ok-f --att --att-f --ko --ko-f --neutre-f`). `.feuille`, `.outils` d'impression et
  `body.borne` gardent l'ancienne palette : leur rendu ne change pas d'un pixel.
- **Aucune dépendance à l'exécution** : ni CDN, ni Node, ni paquet Python nouveau dans `requirements.txt`.
- **Code** : lignes de 120 caractères au plus ; identifiants en français ; une migration par modèle ajouté.
- **Un essai existant qui casse** : on corrige le code, pas l'essai — sauf s'il décrit l'ancienne présentation ;
  chaque retouche d'essai est une décision notée au registre.
- **Commandes** : depuis `/home/user/erp-kode-ergo` ; `git checkout -- exemples/` avant chaque commit ; message de
  commit par fichier (`git commit -q -F`), terminé par les deux lignes d'attribution de la session.
- **Fin de tâche** : `python3 manage.py test --noinput --parallel 4` (suite complète) passe.

## Points de vigilance (Review Focus)

1. **Saisie hostile dans une recherche de colonne** — caractère nul, texte très long, `%` et `_` : la liste répond
   200 sous PostgreSQL comme sous SQLite (essai en tâche 3).
2. **Nombre démesuré ou date impossible** — `c_longueur=99999999999999999999999`, `c_date=2026-02-30` : valeur
   incomprise, pas d'erreur 500 (tâche 3).
3. **Tous les écrans** — trier et chercher chaque colonne de chacun des 145 écrans ne lève aucune exception (jeux
   d'objets annotés, `distinct`, chemins par un lien nul) (tâche 3).
4. **Aucun champ de saisie perdu** — pour chaque écran, les panneaux de saisie rendent chaque champ du formulaire
   exactement une fois ; un champ oublié serait vidé à l'enregistrement (tâche 6).
5. **Témoin d'onglets inattendu et redirection** — forme d'une autre version, témoin d'un autre utilisateur, adresse
   `//ailleurs`, `/\ailleurs`, `https:ailleurs` : ignorés, jamais suivis (tâche 2).

---

### Task 1: Le cadre — barre du haut, menu à icônes, thème (§ 5.1, § 5.6, § 5.7)

**Files:**
- Create: `core/icones.py`, `core/management/commands/icones.py`, `core/static/icones.css`,
  `core/static/icones-LICENCE.txt`, `core/templatetags/interface.py`, `core/tests_cadre.py`
- Modify: `core/crud.py` (`contexte_menu`), `core/templates/base.html`, `core/templates/connexion.html`,
  `core/static/kode.css` (réécriture)

**Interfaces:**
- Produces:
  - `core.crud.entree_active(menu, chemin) -> str | None` : l'adresse du menu qui est le plus long préfixe de
    `chemin` (égalité exigée pour `/`) ; `contexte_menu` ajoute la clé `actif`.
  - `core.icones.GROUPES: dict[str, str]` (groupe du menu → nom d'icône), `core.icones.ICONES: dict[str, str]`
    (nom français → nom Bootstrap Icons), `core.icones.feuille(dossier) -> str` (la feuille CSS), commande
    `python3 manage.py icones <dossier des SVG>` qui écrit `core/static/icones.css`.
  - filtre de gabarit `icone_groupe` (bibliothèque `interface`).
  - Classes du cadre, contrat avec les tâches suivantes : `header.haut` (`.bascule`, `.marque`, `.ressort`),
    `details.deroulant > summary + .volet`, `nav.menu#menu` (`input.cherche-menu`, `details.groupe`, `a.item.actif`),
    `main > .page`, `body.menu-replie` (témoin `kode_menu=replie`), `.outils` (barre d'outils d'une vue), `.btn.icone`,
    `i.ic.ic-<nom>`.

- [ ] **Step 1: Écrire les essais** (`core/tests_cadre.py`, base : `call_command('initialiser', verbosity=0)`,
  utilisateur `admin`)

```python
class Menu(Base):
    def test_l_entree_active_est_le_plus_long_prefixe(self):
        menu = [('G', [('A', '/gestion/'), ('B', '/gestion/resultat/')]), ('H', [('C', '/e/souches/')])]
        for chemin, attendu in (('/gestion/resultat/', '/gestion/resultat/'), ('/gestion/budget/3/', '/gestion/'),
                                ('/e/souches/12/modifier/', '/e/souches/'), ('/', None), ('/ailleurs/', None),
                                ('/e/souches-bis/', None)):
            self.assertEqual(entree_active(menu, chemin), attendu, chemin)

    def test_l_entree_du_menu_reste_marquee_sur_la_fiche(self):
        page = self.client.get(f'/e/souches/{Souche.objects.first().pk}/')
        self.assertEqual(page.context['actif'], '/e/souches/')
        self.assertContains(page, '<a class="item actif" href="/e/souches/" aria-current="page">')

    def test_seul_le_groupe_de_l_ecran_courant_est_ouvert(self):      # un seul <details class="groupe" open>
    def test_la_forme_du_menu_ne_change_pas(self):                    # [(str, [(str, str)…])…]
    def test_le_menu_du_compte(self):   # « Mes notifications », « Déconnexion » ; « Utilisateurs et profils » au seul personnel
    def test_le_menu_replie_est_rendu_par_le_serveur(self):
        self.client.cookies['kode_menu'] = 'replie'
        self.assertContains(self.client.get('/'), '<body class="menu-replie">')
        self.client.cookies['kode_menu'] = 'autre'
        self.assertNotContains(self.client.get('/'), 'menu-replie">')

    def test_le_cadre_n_ecrit_aucun_mot_reserve(self):
        cadre = render_to_string('base.html', request=requete_de(self.admin))      # le cadre seul, bloc de contenu vide
        for mot in ('Approuver', 'Modifier', 'Annuler', 'Comptabiliser', 'Recalculer', 'Régulariser', 'Soumettre',
                    'FCFA', 'œuvre', '<svg'):
            self.assertNotIn(mot, cadre)


class Icones(SimpleTestCase):
    def test_chaque_groupe_du_menu_a_son_icone(self):                 # GROUPES (crud) ⊂ icones.GROUPES, valeurs ∈ ICONES
    def test_chaque_icone_employee_par_un_gabarit_est_definie(self):  # « ic-<nom> » des gabarits et de kode.js ⊂ icones.css
    def test_la_feuille_se_construit_depuis_les_dessins(self):
        # dossier temporaire avec plus-lg.svg et house.svg : la feuille définit .ic-plus et .ic-maison par une
        # url("data:image/svg+xml,…") et rien d'autre ; un nom d'ICONES sans fichier lève CommandError
    def test_un_dessin_qui_n_est_pas_un_simple_trace_est_refuse(self):   # <script>, <image>, <use href>, attribut on…
```

- [ ] **Step 2: Lancer, constater l'échec** — `python3 manage.py test core.tests_cadre` ; Expected : ImportError
  (`entree_active`, `core.icones`).
- [ ] **Step 3: `entree_active` et `contexte_menu`** (`core/crud.py`).
- [ ] **Step 4: Icônes** — `npm pack bootstrap-icons@1.13.2` dans un dossier neuf du bac à sable, archive extraite
  dans un autre dossier neuf (donnée non fiable : lue comme texte, jamais exécutée) ; `core/icones.py` (`ICONES`,
  `GROUPES`, `feuille`) : un dessin n'est accepté que s'il ne contient que `<svg>` et `<path>` et aucun attribut
  `on*`, `href`, `style` ; commande `icones` ; `icones.css` engendrée ; licence MIT copiée dans
  `icones-LICENCE.txt`.
- [ ] **Step 5: `base.html`** — cadre du § 5.1 (sans les onglets ni les favoris, tâches 2 et 7) ; `<title>` inchangé
  dans sa forme ; messages inchangés ; `connexion.html` au même thème.
- [ ] **Step 6: `kode.css`** — charger d'abord la compétence `frontend-design:frontend-design`. Jetons de couleur
  (accent indigo dans `--accent`), cadre, boutons, cartes, tableaux, formulaires, pastilles, messages, `.entete`,
  `.filtres`, `.kpis` ; ancienne palette redéclarée pour `.feuille`, l'impression et `body.borne` ; `@media print` ;
  tiroir sous 900 px.
- [ ] **Step 7: Lancer les essais** — `python3 manage.py test core.tests_cadre` ; Expected : OK.
- [ ] **Step 8: Contrôle visuel** — captures avant / après (branche de départ sur le port 8766, branche courante sur
  8768) : accueil, une liste, une fiche, une page de gestion, connexion à 1400 px et 800 px ; la borne
  (`/rh/pointeuse/`) et trois documents imprimés (facture client, bulletin, bon de commande) **identiques au pixel**
  avant et après.
- [ ] **Step 9: Suite complète, commit** — « Interface : cadre à la manière d'Axelor (barre du haut, menu à icônes) ».

### Task 2: Les onglets (§ 5.1)

**Files:**
- Create: `core/onglets.py`, `core/interface.py`, `core/templates/_onglets.html`, `core/tests_onglets.py`
- Modify: `core/middleware.py` (classe `Onglets`), `kode/settings.py` (`MIDDLEWARE`, en dernier), `kode/urls.py`
  (`*interface.urls`), `core/templatetags/interface.py`, `core/templates/base.html`, `core/static/kode.css`

**Interfaces:**
- Consumes: le cadre de la tâche 1 (`main > .page`), `core.crud.REGISTRE`, `PAGES`.
- Produces:
  - `core.onglets` : `TEMOIN = 'kode_onglets'`, `MAX_ONGLETS = 10`, `MAX_OCTETS = 3500`, `MAX_ADRESSE = 200`,
    `MAX_TITRE = 60` ;
    `lire(request) -> list[dict]` (clés `cle`, `titre`, `url`, `liste`, `rang` ; ordre d'ouverture ; `[]` si le
    témoin manque, est altéré, d'une autre forme ou d'un autre utilisateur) ;
    `suivre(request, titre_page='') -> (list[dict], str | None)` ; `retenir(request, onglets)` ;
    `poser(reponse, request)` ; `fermer(onglets, courant, cle='', autres='', tous=False) -> (list[dict], str | None)`
    (l'adresse où aller, `None` = rester) ; `url_liste(request, r) -> str`.
  - Clé d'onglet : `e:<slug>` pour les adresses nommées `liste`, `creer`, `detail`, `modifier`, `ligne_modifier` ;
    `p:<nom d'URL>` pour les autres ; aucune pour `accueil`. Titre : `r.nom` ; sinon le titre de `PAGES` ; sinon le
    titre de la page.
  - `core.interface.adresse_locale(url, request) -> bool` ; `core.interface.urls` avec
    `interface/onglets/fermer/` nommée `onglet-fermer` (POST : `cle` | `autres` | `tous`, `courant`, `suivant`).
  - Balises : `{% titre_page %}…{% endtitre_page %}`, `{% onglets %}` (rend `_onglets.html`), `{% url_liste r %}`.
  - `_onglets.html` : `nav.onglets` ; « Accueil » fixe ; par onglet `div.onglet[data-cle]` avec son lien
    (`aria-current="page"` s'il est courant) et son formulaire de fermeture (`button.croix`) ; formulaire
    `#onglets-commande` (jeton, `courant`, `suivant`) dont se sert le menu contextuel ; bouton « tout fermer » dès
    deux onglets.

- [ ] **Step 1: Écrire les essais** (`core/tests_onglets.py` ; aide `self.onglets()` qui relit le témoin du client par
  `onglets.lire`)

```python
class Suivi(Base):
    def test_un_ecran_visite_ouvre_un_onglet(self):
        page = self.client.get('/e/souches/')
        self.assertEqual([(o['cle'], o['titre'], o['url']) for o in self.onglets()],
                         [('e:souches', 'Souches de numérotation', '/e/souches/')])
        self.assertContains(page, '<a href="/e/souches/" aria-current="page">Souches de numérotation</a>')

    def test_la_liste_et_la_fiche_partagent_l_onglet(self):
        self.client.get('/e/souches/?q=fac&page=1')
        self.client.get(f'/e/souches/{self.souche.pk}/')
        (o,) = self.onglets()
        self.assertEqual((o['url'], o['liste']), (f'/e/souches/{self.souche.pk}/', 'q=fac&page=1'))
        self.assertContains(self.client.get('/'), f'<a href="/e/souches/{self.souche.pk}/">Souches de numérotation</a>')

    def test_le_retour_a_la_liste_reprend_sa_recherche(self):         # url_liste == '/e/souches/?q=fac&page=1' ; sans onglet : '/e/souches/'
    def test_une_page_du_menu_prend_son_titre_du_menu(self):          # /compta/balance/ → ('p:balance', 'Balance générale')
    def test_une_page_hors_menu_prend_le_titre_de_la_page(self):      # /notifications/ → ('p:mes-notifications', 'Mes notifications')
    def test_l_accueil_n_ouvre_pas_d_onglet_et_se_marque_courant(self):
    def test_une_page_sans_cadre_n_ouvre_pas_d_onglet(self):          # /rh/pointeuse/ et une impression : témoin inchangé
    def test_les_onglets_restent_dans_l_ordre_d_ouverture(self):      # revisiter le premier ne le déplace pas
    def test_le_onzieme_onglet_ferme_le_moins_recemment_utilise(self):
    def test_une_adresse_trop_longue_se_reduit_a_son_chemin(self):    # ?q= + 250 × 'x' → url '/e/souches/', liste ''
    def test_le_temoin_tient_sous_sa_taille(self):                    # 10 onglets, adresses et listes de 200 caractères :
                                                                      # len(valeur) <= 3500, les plus récents gardés
    def test_un_titre_se_coupe_et_s_echappe(self):                    # 60 caractères au plus ; « <b> » rendu échappé
    def test_les_onglets_ne_coutent_aucune_requete(self):             # même nombre de requêtes avec dix onglets que sans


class Temoin(Base):
    def test_un_temoin_altere_est_ignore(self):
    def test_le_temoin_d_un_autre_utilisateur_est_ignore(self):       # et sa page ne montre pas l'onglet de l'autre
    def test_un_temoin_d_une_autre_forme_est_ignore(self):
        for forme in ([], 'x', {'u': self.admin.pk}, {'u': self.admin.pk, 'o': [[1, 2]]},
                      {'u': self.admin.pk, 'o': [['e:souches', 'T', 'https://ailleurs.example/', '', 1]]}):
            ...                                                       # signé du bon sel : lire() == []
    def test_le_temoin_est_inaccessible_aux_scripts(self):            # httponly, samesite Lax


class Fermeture(Base):
    def test_fermer_l_onglet_courant_mene_au_dernier_utilise(self):   # A, B, C, retour sur A ; fermer A → adresse de C
    def test_fermer_le_dernier_onglet_mene_a_l_accueil(self):
    def test_fermer_un_autre_onglet_laisse_sur_la_page(self):         # redirection vers « suivant »
    def test_fermer_les_autres(self):                                 # depuis l'onglet gardé : on reste ; depuis un autre : on y va
    def test_tout_fermer(self):
    def test_la_redirection_n_accepte_qu_une_adresse_locale(self):
        for suivant in ('https://ailleurs.example/', '//ailleurs.example/', '/\\ailleurs.example', 'https:ailleurs.example',
                        'javascript:alert(1)', ''):
            ...                                                       # redirigé vers '/'
    def test_la_fermeture_exige_un_post_et_une_session(self):         # GET → 405 ; anonyme → connexion
```

- [ ] **Step 2: Lancer, constater l'échec** — Expected : ImportError (`core.onglets`).
- [ ] **Step 3: `core/onglets.py`** — état `{'u': id, 'o': [[cle, titre, url, liste, rang]…]}` par
  `signing.dumps(…, salt='kode.onglets', compress=True)` ; rangs renumérotés de 1 à n à chaque écriture ; `lire`
  n'accepte que des entrées de cinq éléments aux types attendus dont les adresses commencent par `/` et pas par `//` ;
  résultat mémorisé sur la requête.
- [ ] **Step 4: Intergiciel, vue, adresses, balises, `_onglets.html`, `base.html`**
  (`<title>{% titre_page %}{% block titre %}ERP KODE{% endblock %}{% endtitre_page %} — ERP KODE</title>`).
- [ ] **Step 5: Styles de la barre d'onglets.**
- [ ] **Step 6: Lancer les essais** — `python3 manage.py test core.tests_onglets core.tests_cadre` ; Expected : OK.
- [ ] **Step 7: Suite complète, commit** — « Interface : écrans ouverts en onglets ».

### Task 3: La liste — barre d'outils, tri, recherche par colonne (§ 5.2)

**Files:**
- Create: `core/grille.py`, `core/tests_grille.py`
- Modify: `core/crud.py` (`liste`), `core/templates/liste.html`, `core/static/kode.css`

**Interfaces:**
- Consumes: `core.crud` (`champ_du_chemin`, `libelle_colonne`, `initiale`).
- Produces (`core.grille`) :
  - `CHAMPS_DE_NOM = ('numero', 'code', 'nom', 'libelle', 'designation', 'intitule', 'reference', 'numero_serie',
    'immatriculation')` ; pour `auth.User` : `('username', 'first_name', 'last_name')`.
  - `nature(modele, chemin) -> str | None` : `'texte'`, `'choix'`, `'date'`, `'nombre'`, `'lien'` ou `None` (colonne
    calculée, relation inverse, lien sans champ de nom).
  - `comparaison(texte) -> list[tuple[str, Decimal]] | None` : `'1500'` → `[('exact', 1500)]`, `'>1000'`, `'>='`,
    `'<'`, `'<='`, `'1000..2000'` → `[('gte', 1000), ('lte', 2000)]` ; virgule décimale et espaces admis ; `None` si
    incompris ou si la valeur absolue atteint 10¹⁵.
  - `rechercher(r, request, qs) -> (qs, saisies)` où `saisies = {chemin: {'valeur': str, 'invalide': bool}}` pour
    les paramètres `c_<chemin>` des colonnes de `r.colonnes`.
  - `trier(r, request, qs) -> (qs, tri)` : `tri` = `''`, `'<chemin>'` ou `'-<chemin>'` ; valeurs nulles en dernier ;
    un lien se trie par `order_by('<chemin>')` (ordre propre au modèle lié) ; `pk` départage.
  - `colonnes(r, request, filtres, tri, saisies) -> list[dict]` : `chemin`, `libelle`, `tri` (`''`, `'asc'`,
    `'desc'`), `url_tri` (`'?…'` ou `None`), `saisie` (`None` ou `{'nom', 'type', 'valeur', 'options', 'invalide'}` ;
    `type` ∈ `texte`, `choix`, `date`, `nombre`).
- Contexte de `liste` : s'ajoutent `colonnes`, `tri`, `vue` (`'grille'`), `requete` (paramètres sans `page` ni
  `export`), `filtre_actif`, `url_sans_filtre` ; chaque entrée de `filtres` reçoit `colonne` (booléen).
- `liste.html` : formulaire vide `form#grille[method=get]` auquel chaque saisie se rattache par `form="grille"`
  (champs cachés `tri` et `vue`) ; `.outils` ; `.filtres` (plage et filtres déclarés hors colonnes, bouton
  « Filtrer ») ; `table.grille` avec la ligne `tr.recherche` ; `.pied` (compte et totaux).

- [ ] **Step 1: Écrire les essais** (`core/tests_grille.py`)

```python
class Tri(Base):                                           # écran « souches », trois souches A, B, C créées par l'essai
    def test_un_en_tete_trie_puis_inverse_puis_revient(self):
        # sans tri : url_tri de « code » == '?tri=code' ; ?tri=code → codes croissants, tri 'asc', url_tri '?tri=-code' ;
        # ?tri=-code → décroissants, tri 'desc', url_tri '?'
    def test_le_tri_garde_la_recherche_et_revient_en_premiere_page(self):   # ?q=fa&page=2 → '?q=fa&tri=libelle'
    def test_une_colonne_calculee_ne_se_trie_pas(self):                     # « exemple » : url_tri None ; ?tri=exemple ignoré
    def test_un_tri_hors_des_colonnes_est_ignore(self):                     # ?tri=periode_courante, ?tri=id, ?tri=code__x
    def test_les_valeurs_nulles_viennent_en_dernier_dans_les_deux_sens(self):
    def test_une_colonne_liee_se_trie_dans_l_ordre_du_document_lie(self):   # commandes-achat ?tri=fournisseur


class Recherche(Base):
    def test_un_texte_cherche_ce_qu_il_contient_sans_casse(self):           # ?c_libelle=FACT
    def test_un_nombre_se_compare(self):
        for saisie, attendus in (('5', {b}), ('>5', {c}), ('>=5', {b, c}), ('<5', {a}), ('<=5', {a, b}),
                                 ('4..6', {b}), (' 5,0 ', {b})):
            ...                                                             # longueurs 3, 5, 7
    def test_une_date_cherche_ce_jour(self):                                # commandes-achat ?c_date=2026-03-02
    def test_un_horodatage_cherche_toute_la_journee(self):                  # historique ?c_date=…
    def test_une_liste_de_choix_et_un_booleen(self):                        # souches ?c_raz=ANNUELLE ; ?c_active=0
    def test_un_lien_cherche_le_nom_du_document_lie(self):                  # commandes-achat ?c_fournisseur=<fragment du nom>
    def test_un_lien_ne_se_cherche_pas_par_un_champ_qu_on_ne_voit_pas(self):   # fragment du téléphone : aucun résultat
    def test_une_colonne_calculee_n_a_pas_de_saisie(self):                  # « exemple » ; ?c_exemple=x ignoré
    def test_une_colonne_que_l_ecran_ne_montre_pas_est_refusee(self):       # fournisseurs ?c_courriel=x : sélection inchangée
    def test_une_valeur_incomprise_ne_filtre_pas_et_se_signale(self):
        for saisie in ('abc', '99999999999999999999999', '>', '5..', '1..2..3'):   # c_longueur
            ...                                           # 200, sélection entière, saisie['invalide'], class="invalide"
        for saisie in ('2026-02-30', '0000-00-00', 'hier'):                 # c_date (commandes-achat)
            ...
        # choix inconnu : ?c_raz=JAMAIS, ?c_active=2
    def test_une_saisie_hostile_ne_casse_pas_la_liste(self):
        for saisie in ('\x00', 'a\x00b', '%', '_', '\\', "'", 'x' * 5000):  # c_libelle : 200 à chaque fois
            ...
    def test_un_filtre_declare_en_colonne_garde_son_parametre(self):
        # fournisseurs : la saisie de « type » se nomme 'type', ses options sont les choix ; « etranger », hors
        # colonnes, a colonne == False et reste dans .filtres (name="etranger")
    def test_les_recherches_se_combinent(self):                             # q + c_… + filtre déclaré + tri
    def test_la_recherche_reste_dans_le_perimetre_de_l_ecran(self):         # écran dont queryset() restreint l'utilisateur


class Barre(Base):
    def test_la_position_et_les_pages(self):                # 60 souches : « 1 – 50 sur N », page 2 « 51 – N sur N », liens gardant les paramètres
    def test_le_pied_compte_et_totalise(self):              # écran « pleins » : compte et « Montant : <b>…</b> »
    def test_nouveau_n_apparait_qu_a_qui_peut_creer(self):
    def test_effacer_les_filtres_n_apparait_que_filtre(self):               # lien vers '/e/souches/'
    def test_la_recherche_garde_le_tri(self):               # <input type="hidden" form="grille" name="tri" value="-code">
    def test_les_entetes_restent_des_libelles(self):


class TousLesEcrans(Demo):                                  # base de démonstration, super-utilisateur
    def test_trier_et_chercher_chaque_colonne_de_chaque_ecran(self):
        # pour chaque écran de REGISTRE et chaque colonne : nature() ne lève rien ; si elle se trie, list(trier(…)[:3]) ;
        # si elle se cherche, list(rechercher(…)[:3]) avec une valeur du type ('a', '1', '2026-01-01', premier choix)
```

- [ ] **Step 2: Lancer, constater l'échec** — Expected : ImportError (`core.grille`).
- [ ] **Step 3: `core/grille.py`.** Un caractère nul dans une saisie la rend incomprise.
- [ ] **Step 4: `crud.liste` et `liste.html`** — l'ordre : recherche globale, filtres déclarés, plage, recherches de
  colonne, totaux, tri, pagination.
- [ ] **Step 5: Styles** (barre d'outils, grille serrée, ligne de recherche, tri, pied).
- [ ] **Step 6: Lancer les essais** — `python3 manage.py test core.tests_grille core.tests_performance` ; Expected : OK.
- [ ] **Step 7: Suite complète, commit** — « Interface : liste triable, recherche sous chaque colonne ».

### Task 4: La liste — cartes et export (§ 5.2)

**Files:**
- Modify: `core/grille.py`, `core/crud.py` (`liste`), `core/templates/liste.html`, `core/static/kode.css`,
  `core/tests_grille.py`

**Interfaces:**
- Produces : `grille.exporter(r, qs) -> StreamingHttpResponse` ; `grille.valeur_d_export(brute, affichee) -> str` ;
  paramètres `vue=cartes` et `export=csv` ; contexte `vue` ∈ `grille`, `cartes`.

- [ ] **Step 1: Écrire les essais**

```python
class Cartes(Base):
    def test_la_vue_en_cartes(self):                 # ?vue=cartes : vue == 'cartes', <div class="cartes">, pas de <table class="grille">,
                                                     # première colonne en lien vers la fiche, statut en pastille
    def test_la_bascule_et_les_pages_gardent_la_vue(self):
    def test_une_vue_inconnue_revient_a_la_grille(self):


class Export(Base):
    def test_l_export_reprend_la_selection_filtree_et_triee(self):
        r = self.client.get('/e/souches/?c_libelle=fact&tri=-code&export=csv')
        self.assertEqual(r['Content-Type'], 'text/csv; charset=utf-8')
        self.assertEqual(r['Content-Disposition'], f'attachment; filename="souches-{date.today():%Y%m%d}.csv"')
        contenu = b''.join(r.streaming_content)
        self.assertTrue(contenu.startswith(b'\xef\xbb\xbf'))
        lignes = list(csv.reader(io.StringIO(contenu.decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(lignes[0], ['Code souche', 'Libellé', …])          # les en-têtes de la liste
        self.assertEqual([l[0] for l in lignes[1:]], […])                   # codes attendus, décroissants
    def test_l_export_ne_pagine_pas(self):                                  # 60 lignes + l'en-tête
    def test_les_valeurs_s_ecrivent_pour_un_tableur(self):
        for brute, affichee, attendu in ((None, None, ''), (True, True, 'Oui'), (False, False, 'Non'),
                                         (D('1200.50'), D('1200.50'), '1200,50'), (1200000, 1200000, '1200000'),
                                         (D('-5'), D('-5'), '-5'), (date(2026, 3, 2), date(2026, 3, 2), '02/03/2026'),
                                         ('ANNUELLE', 'Chaque année', 'Chaque année')):
            self.assertEqual(valeur_d_export(brute, affichee), attendu)
    def test_un_texte_qui_commence_comme_une_formule_est_neutralise(self):
        for texte in ('=1+1', '+33 1', '-5', '@a', '\t=1', '\r=1'):
            self.assertEqual(valeur_d_export(texte, texte), "'" + texte)
    def test_un_point_virgule_un_guillemet_un_retour_a_la_ligne(self):      # la ligne se relit telle quelle par csv.reader
    def test_l_export_exige_le_droit_de_voir_l_ecran(self):                 # 403
    def test_l_export_reste_dans_le_perimetre_de_l_ecran(self):
    def test_l_export_ne_touche_pas_aux_onglets(self):                      # la liste retenue ne devient pas « export=csv »
```

- [ ] **Step 2: Lancer, constater l'échec.**
- [ ] **Step 3: `exporter`, `valeur_d_export`, branches `vue` et `export` de `liste`, gabarit, styles des cartes.**
- [ ] **Step 4: Lancer les essais** — `python3 manage.py test core.tests_grille` ; Expected : OK.
- [ ] **Step 5: Suite complète, commit** — « Interface : liste en cartes, export de la sélection ».

### Task 5: La fiche — barre d'outils, barre d'état, panneaux, volets (§ 5.3)

**Files:**
- Create: `core/fiche.py`, `core/tests_fiche.py`
- Modify: `core/templatetags/interface.py`, `core/templates/detail.html`, `core/static/kode.css`

**Interfaces:**
- Consumes: `{% url_liste r %}` (tâche 2), `core.templatetags.kode._ton`.
- Produces :
  - `core.fiche.etats(objet) -> list[tuple[str, bool]]` : (libellé, courant) des choix du champ `statut`, dans
    l'ordre déclaré ; un statut de ton « ko » n'y figure que s'il est courant ; un statut hors des choix s'ajoute en
    dernier, courant ; `[]` sans champ `statut` à choix.
  - balise `{% barre_etat objet %}` : `<ol class="etats">` avec `<li class="courant" aria-current="step">` ; rien
    sans états.
  - `detail.html` : `.outils` (retour par `{% url_liste r %}`, « Nouveau », « Modifier », « Supprimer »,
    « Actualiser », `liens`) ; `.fiche-corps` avec `.principal` (sections en `.carte`) et `aside.lateral` (panneau
    « Actions ») — `aside` absent sans action ; gabarit de l'écran en pleine largeur ; `section.volet[data-titre]
    [data-nombre]` pour chaque tableau, les pièces jointes et l'historique.

- [ ] **Step 1: Écrire les essais** (`core/tests_fiche.py`, base de démonstration)

```python
class BarreDEtat(Base):
    def test_les_etats_suivent_les_choix_du_statut(self):        # commande en brouillon : libellés de STATUTS sans les « ko »,
                                                                 # seul « Brouillon » courant ; <li class="courant" aria-current="step">Brouillon</li>
    def test_un_statut_d_echec_n_apparait_que_s_il_est_courant(self):
    def test_un_statut_hors_des_choix_s_affiche_quand_meme(self):
    def test_pas_de_barre_sans_statut_a_choix(self):             # fiche d'une souche : pas de class="etats"


class Fiche(Base):
    def test_le_retour_a_la_liste_reprend_la_recherche(self):    # href="/e/souches/?q=fac&amp;page=1"
    def test_les_actions_du_circuit_sont_dans_le_panneau_lateral(self):   # acheteuse : <aside class="lateral"> contient
                                                                 # « Envoyer en validation » ; lecteur sans action : pas d'aside
    def test_chaque_tableau_est_un_volet(self):                  # data-titre et data-nombre des lignes, pièces jointes, historique
    def test_la_fiche_ne_propose_rien_d_interdit(self):          # lecteur : ni « Modifier », ni « Supprimer », ni lien de création,
                                                                 # ni « Joindre un fichier », ni « Ajouter une ligne »
    def test_la_fiche_ne_lit_rien_de_plus(self):                 # même nombre de requêtes qu'avant la tâche (valeur relevée à l'étape 2)
```

- [ ] **Step 2: Lancer, constater l'échec** ; relever le nombre de requêtes de la fiche d'une commande et de la fiche
  d'une souche sur le code d'avant, valeurs attendues de `test_la_fiche_ne_lit_rien_de_plus`.
- [ ] **Step 3: `core/fiche.py`, balise, `detail.html`, styles** (barre d'état en chevrons, 8 / 4 colonnes, une
  colonne sous 1 100 px, volets empilés avec leur titre sans JavaScript).
- [ ] **Step 4: Lancer les essais** — `python3 manage.py test core.tests_fiche core.tests_performance` ; Expected : OK.
- [ ] **Step 5: Suite complète, commit** — « Interface : fiche à barre d'état, panneaux et volets ».

### Task 6: La saisie — panneaux par section (§ 5.4)

**Files:**
- Modify: `core/fiche.py`, `core/crud.py` (`_formulaire`, `ligne_modifier`), `core/templates/formulaire.html`,
  `core/static/kode.css`, `core/tests_fiche.py`

**Interfaces:**
- Produces : `core.fiche.panneaux_de_saisie(r, form) -> list[tuple[str, list[BoundField]]]` — un panneau par
  section de `r.sections` qui contient des champs du formulaire (dans l'ordre du formulaire), puis les champs
  restants (« Autres informations », ou sans titre s'il est seul) ; contexte `panneaux` ; `ligne_modifier` passe
  un seul panneau.

- [ ] **Step 1: Écrire les essais**

```python
class Saisie(Base):
    def test_les_champs_se_regroupent_par_section(self):         # commandes-achat/nouveau/ : [('', ['fournisseur', 'date', 'entrepot',
                                                                 # 'devise', 'taux_change', 'conditions', 'bon_capex'])]
    def test_sans_section_un_seul_panneau(self):                 # souches
    def test_les_champs_hors_section_vont_dans_un_dernier_panneau(self):   # sections réduites par mock.patch.object
    def test_la_modification_d_une_ligne_garde_un_panneau(self):
    def test_aucun_champ_n_est_perdu_ni_double_sur_aucun_ecran(self):
        for r in REGISTRE.values():
            if r.champs:
                form = fabrique(r.modele, r.champs)()
                rendus = [c.name for _t, champs in panneaux_de_saisie(r, form) for c in champs]
                self.assertEqual(sorted(rendus), sorted(form.fields), r.slug)
    def test_une_saisie_enregistre_toujours(self):               # POST complet de création d'une souche : créée, redirigée
```

- [ ] **Step 2: Lancer, constater l'échec.**
- [ ] **Step 3: `panneaux_de_saisie`, vues, `formulaire.html`** (barre d'outils collante : « Enregistrer », retour ;
  erreurs et aides inchangées ; `enctype` inchangé), styles.
- [ ] **Step 4: Lancer les essais** — `python3 manage.py test core.tests_fiche` ; Expected : OK.
- [ ] **Step 5: Suite complète, commit** — « Interface : saisie en panneaux ».

### Task 7: Les favoris (§ 5.5)

**Files:**
- Create: `core/migrations/0023_favoris.py`, `core/templates/interface/favoris.html`,
  `core/templates/interface/_favoris_menu.html`, `core/tests_interface.py`
- Modify: `core/models.py` (`Favori`), `core/interface.py`, `core/templates/base.html`, `core/static/kode.css`

**Interfaces:**
- Consumes: `adresse_locale` (tâche 2), `details.deroulant` (tâche 1), le titre de page retenu par `{% titre_page %}`.
- Produces :
  - `Favori(utilisateur, titre[80], url[300], ordre)` ; ordre `ordre, id` ; unique `(utilisateur, url)`.
  - Adresses : `interface/favoris/` (`favoris`, page « Mes favoris »), `interface/favoris/menu/` (`favoris-menu`,
    fragment sans cadre), `interface/favoris/ajouter/` (`favori-ajouter`, POST `titre`, `url`),
    `interface/favoris/<pk>/` (`favori-modifier`, POST `operation` ∈ `renommer` (+ `titre`), `monter`, `descendre`,
    `retirer`).
  - Dans la barre du haut : `details.deroulant[data-distant]` « Favoris » dont le volet porte le formulaire
    « Ajouter cette page » et le lien « Mes favoris » ; le script y charge le fragment à l'ouverture (tâche 9).

- [ ] **Step 1: Écrire les essais**

```python
class Favoris(Base):
    def test_ajouter_la_page_aux_favoris(self):                  # redirigé vers l'adresse ; message « Ajouté aux favoris. »
    def test_le_titre_se_coupe_a_sa_longueur(self):              # 200 caractères → 80
    def test_une_adresse_qui_n_est_pas_locale_est_refusee(self):
        for url in ('https://ailleurs.example/', '//ailleurs.example/', '/\\ailleurs.example', 'javascript:alert(1)', '',
                    '/' + 'x' * 300):
            ...                                                  # aucun favori créé, message d'erreur
    def test_la_meme_page_ne_s_ajoute_pas_deux_fois(self):
    def test_chacun_ne_voit_que_ses_favoris(self):               # page et fragment
    def test_renommer_ordonner_retirer(self):
    def test_on_ne_touche_pas_au_favori_d_un_autre(self):        # 404, inchangé
    def test_le_fragment_est_sans_cadre_et_n_ouvre_pas_d_onglet(self):
    def test_les_pages_ne_lisent_pas_les_favoris(self):          # aucune requête sur core_favori en rendant '/' et une liste
    def test_les_ecritures_exigent_un_post(self):                # GET → 405
```

- [ ] **Step 2: Lancer, constater l'échec.**
- [ ] **Step 3: Modèle et migration** (`python3 manage.py makemigrations core -n favoris`), vues, gabarits, menu.
- [ ] **Step 4: Lancer les essais** — `python3 manage.py test core.tests_interface core.tests_cadre` ; Expected : OK.
- [ ] **Step 5: Suite complète, commit** — « Interface : favoris ».

### Task 8: Les filtres enregistrés (§ 5.5)

**Files:**
- Create: `core/migrations/0024_filtres_enregistres.py`, `core/templates/interface/filtres.html`,
  `core/templates/interface/_filtres_menu.html`
- Modify: `core/models.py` (`FiltreEnregistre`), `core/interface.py`, `core/templates/liste.html`,
  `core/static/kode.css`, `core/tests_interface.py`

**Interfaces:**
- Consumes: contexte `requete` de la liste (tâche 3).
- Produces :
  - `FiltreEnregistre(utilisateur, ecran[60], nom[60], requete[500], partage)` ; ordre `nom, id` ; unique
    `(utilisateur, ecran, nom)`.
  - Adresses : `interface/filtres/<slug>/` (`filtres`), `interface/filtres/<slug>/menu/` (`filtres-menu`),
    `interface/filtres/<slug>/enregistrer/` (`filtre-enregistrer`, POST `nom`, `partage`, `requete`),
    `interface/filtres/<pk>/retirer/` (`filtre-retirer`, POST).
  - `core.interface.requete_de_filtre(texte) -> str` : la requête sans `page` ni `export`, 500 caractères au plus
    (au-delà : refus).
  - Dans la barre d'outils de la liste : `details.deroulant[data-distant]` « Filtres ».

- [ ] **Step 1: Écrire les essais**

```python
class FiltresEnregistres(Base):
    def test_enregistrer_la_recherche_courante(self):            # requete 'q=fac&tri=code&page=3&export=csv' → 'q=fac&tri=code' ;
                                                                 # redirigé vers '/e/souches/?q=fac&tri=code'
    def test_le_meme_nom_remplace_le_filtre(self):
    def test_un_nom_vide_ou_une_requete_trop_longue_sont_refuses(self):
    def test_un_filtre_partage_est_propose_aux_autres_un_filtre_prive_non(self):
    def test_seul_son_auteur_retire_un_filtre(self):             # un autre : 404
    def test_les_filtres_d_un_ecran_exigent_de_le_voir(self):    # page, fragment, enregistrement : 403
    def test_un_ecran_inconnu(self):                             # 404
    def test_la_liste_ne_lit_pas_les_filtres(self):              # aucune requête sur core_filtreenregistre
    def test_le_filtre_applique_ne_montre_que_ses_droits(self):  # le lien n'est qu'une adresse de liste
```

- [ ] **Step 2: Lancer, constater l'échec.**
- [ ] **Step 3: Modèle et migration, vues, gabarits, menu de la liste.**
- [ ] **Step 4: Lancer les essais** — `python3 manage.py test core.tests_interface core.tests_grille` ; Expected : OK.
- [ ] **Step 5: Suite complète, commit** — « Interface : filtres enregistrés et partagés ».

### Task 9: Le script et les essais de navigateur (§ 5.8)

**Files:**
- Create: `core/static/kode.js`, `core/tests_navigateur.py`
- Modify: `core/templates/base.html` (script différé ; classe `js` posée sur `<html>`), `core/static/kode.css`

**Interfaces:**
- Consumes: toutes les classes des tâches 1 à 8.
- Produces : comportements du § 5.8. Essais de navigateur dans `StaticLiveServerTestCase`, ignorés si
  `playwright` ne s'importe pas ou si le navigateur ne se lance pas.

- [ ] **Step 1: Environnement d'essai** — environnement virtuel du bac à sable avec les dépendances du dépôt et
  `playwright==1.63.0` (même version que celle du poste : le navigateur déjà installé convient, rien à télécharger).
- [ ] **Step 2: Écrire les essais** (`core/tests_navigateur.py`)

```python
class Navigateur(StaticLiveServerTestCase):
    def test_la_bascule_replie_le_menu_et_s_en_souvient(self):   # classe menu-replie, témoin kode_menu, gardé au rechargement
    def test_la_recherche_du_menu_filtre_sans_tenir_compte_des_accents(self):   # « parametrage » trouve « Paramétrage »
    def test_echap_et_le_clic_dehors_ferment_les_menus(self):
    def test_le_menu_des_favoris_se_charge_a_l_ouverture(self):
    def test_le_menu_des_filtres_se_charge_a_l_ouverture(self):
    def test_le_clic_droit_sur_un_onglet_ferme_les_autres(self):
    def test_les_volets_de_la_fiche_deviennent_des_onglets_retenus(self):
    def test_choisir_dans_la_ligne_de_recherche_lance_la_recherche(self):
    def test_quitter_une_saisie_modifiee_avertit_enregistrer_non(self):
    def test_ctrl_s_enregistre(self):
    def test_sans_script_tout_reste_utilisable(self):            # JavaScript coupé : menus, fermeture d'onglet, recherche, volets visibles
```

- [ ] **Step 3: Lancer, constater l'échec** — `<venv>/bin/python manage.py test core.tests_navigateur` ; Expected :
  échecs (pas de script).
- [ ] **Step 4: `kode.js`** (un bloc par comportement, délégation d'événements sur `document`), balise de script,
  styles des états.
- [ ] **Step 5: Lancer les essais** — même commande ; Expected : OK. Avec `python3` (sans Playwright) : ignorés.
- [ ] **Step 6: Suite complète, commit** — « Interface : script d'appoint et essais de navigateur ».

### Task 10: Revue de toutes les pages (§ 5.6, § 5.7)

**Files:**
- Modify: `core/static/kode.css`, les gabarits des applications qu'un défaut constaté impose de retoucher (noté au
  registre), `core/templates/accueil.html`

- [ ] **Step 1: Parcours** — les 16 profils de la démonstration sur toutes les adresses du menu et une fiche par
  écran : 200 partout, aucun gabarit en erreur.
- [ ] **Step 2: Débordement** — aucune page ne déborde horizontalement à 1 400 px ni à 1 024 px (hors tableaux
  défilants).
- [ ] **Step 3: Regard** — captures de quarante pages réparties sur les douze applications, relues une à une ;
  défauts corrigés.
- [ ] **Step 4: Accessibilité** — contrastes AA calculés pour chaque paire texte / fond de la palette ; parcours au
  clavier du cadre, d'une liste et d'une fiche ; `prefers-reduced-motion`.
- [ ] **Step 5: Impression** — une liste et une fiche imprimées sans cadre ni barre d'outils ; documents `.feuille`
  et borne toujours identiques au pixel à la branche de départ.
- [ ] **Step 6: Suite complète, commit** — « Interface : revue de toutes les pages ».

### Task 11: Documentation et captures (§ 7)

**Files:**
- Modify: `README.md` (section « Interface »), `docs/*.png` (94 captures refaites), nouvelles captures
  `docs/94-…` à `docs/1xx-…`

- [ ] **Step 1: README** — l'interface (cadre, onglets, liste, fiche, favoris, filtres), ce qui est écarté, la
  couleur d'accent, les essais de navigateur et leur installation, la licence des icônes.
- [ ] **Step 2: Captures** — les 94 existantes refaites aux mêmes adresses et profils ; nouvelles : cadre replié,
  liste triée et cherchée, liste en cartes, menu des filtres, fiche avec barre d'état, saisie, favoris, petit écran.
- [ ] **Step 3: Suite complète, commit** — « Interface : documentation et captures ».

### Task 12: Vérification d'ensemble (§ 6)

**Files:**
- Modify: ce que les contrôles imposent de corriger (chaque correction : un essai d'abord)

- [ ] **Step 1: PostgreSQL** — la suite complète, essais de navigateur compris, sur PostgreSQL 16.
- [ ] **Step 2: Mutations** — campagne sur `core/onglets.py`, `core/grille.py`, `core/fiche.py`,
  `core/interface.py`, `core/icones.py`, `core/templatetags/interface.py` et les fonctions retouchées de
  `core/crud.py` ; chaque survivante est tuée par un essai ou jugée équivalente, motif au registre.
- [ ] **Step 3: Mise à niveau** — la base de démonstration livrée (branche `erp-kode-django`) migre sans erreur ;
  ses pages s'ouvrent ; les deux tables neuves sont vides.
- [ ] **Step 4: Suite complète, commit** — « Interface : vérification d'ensemble ».
