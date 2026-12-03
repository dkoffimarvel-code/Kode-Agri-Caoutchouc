# Une ergonomie à la manière d'Axelor — conception

Date : 2 décembre 2026. Branche : `ergonomie-axelor`.

## 1. Intention

La demande : « présenter l'ergonomie de cet ERP comme celle de l'ERP Axelor ». L'utilisateur a ensuite répondu
« OK, vas-y avec tes choix » : **toutes les décisions de ce document sont donc les miennes**, à corriger s'il le souhaite.

Ce qu'on reprend d'Axelor, c'est son **organisation de l'écran et ses comportements** (page « Ergonomie » de sa
documentation), pas son code ni sa marque :

- un menu des modules à gauche, avec icônes, repliable, et une recherche dans le menu ;
- une barre en haut (bascule du menu, favoris, compte de l'utilisateur) ;
- les écrans ouverts sous forme d'**onglets** ; clic droit sur un onglet : actualiser, fermer, fermer les autres ;
- en haut de chaque écran, une **barre d'outils** : nouveau, modifier, supprimer, actualiser, recherche, pagination ;
- la **vue liste** (grille) : tri par l'en-tête de colonne, une recherche par colonne, filtres enregistrés et
  partagés, export, bascule grille / cartes ;
- la **vue fiche** (formulaire) : barre d'état du document, panneaux principaux sur 8 colonnes et panneau latéral
  sur 4, onglets internes pour les tableaux liés, fil d'historique.

Pourquoi : l'ERP compte 145 écrans de gestion et une soixantaine de pages d'états ; l'écran actuel n'offre ni tri, ni
recherche par colonne, ni retour à « où j'en étais ». Un utilisateur formé sur Axelor doit s'y retrouver sans
apprentissage.

## 2. Objectifs, hors périmètre, écueils

**Objectifs**

1. Le cadre (barre du haut, menu, onglets) sur toutes les pages qui utilisent `base.html` (64 gabarits).
2. La vue liste et la vue fiche à la manière d'Axelor sur **tous** les écrans du cadre générique (`core/crud.py`),
   sans rien déclarer écran par écran (145 écrans).
3. Favoris et filtres enregistrés par utilisateur ; filtres partageables.
4. Export CSV de la sélection d'une liste.
5. Un thème clair, neutre, à une couleur d'accent ; documentation et captures refaites.

**Hors périmètre** (présents dans Axelor, écartés ici, à proposer plus tard)

- modification en masse et archivage : chaque document a ses règles de statut, une action de masse les contournerait ;
- vues kanban, calendrier, regroupement par colonne : elles demandent une déclaration par écran ;
- enregistrement précédent / suivant depuis la fiche ; thème sombre ; personnalisation des colonnes par utilisateur ;
- onglets « vivants » qui gardent une saisie en cours (voir § 4, approche B).

**Écueils — l'ouvrage serait un échec, même s'il fonctionne, si :**

- une règle de gestion ou une règle de confidentialité devient contournable (filtre, tri, export ou favori qui
  montre ce que l'écran ne montrait pas) ;
- une page existante exécute des requêtes SQL en plus (les budgets de `core/tests_performance.py` tiennent) ;
- l'ERP dépend d'un CDN, d'une chaîne de construction ou de Node pour fonctionner ;
- une opération de gestion ne peut plus se faire sans JavaScript ;
- les documents imprimés (factures, bulletins, bordereaux) ou la borne de pointage changent d'aspect ;
- on copie du code, des images ou la marque d'Axelor.

## 3. Contraintes

- Django 5.2, gabarits rendus par le serveur, interface en français, SQLite ou PostgreSQL.
- Les 1 236 essais existants passent. Ce que lisent les essais reste en place :
  - contexte : `menu` = `[(groupe, [(titre, url)…])…]`, `entetes` (liste de libellés), `totaux`, `page_obj`
    (50 par page), `liens`, `actions`, `tableaux`, `sections`, `form` ;
  - balisage : `<li class="{{ m.tags }}">{{ m }}</li>` pour les messages (sans enfant ajouté), `<option value="…"
    selected>`, `<td class="num">`, un `<tbody>` dans la liste ;
  - libellés : « Nouveau », « Modifier », « Supprimer », « Ajouter une ligne », « Pièces jointes », « Joindre un
    fichier », « Historique », « Aucun élément. », « Aucune ligne. », « Aucune pièce jointe. ».
- Le cadre n'écrit jamais un mot dont un essai vérifie l'absence : notamment « Approuver », « Modifier »,
  « Annuler », « Comptabiliser », « Recalculer », « Régulariser », « Soumettre », « FCFA », « œuvre », ni `<svg`.
  Une commande que l'utilisateur ne peut pas employer n'est pas affichée (ni grisée).
- Noms de variables CSS conservés (`--trait`, `--doux`, `--ok`, `--ko`…) : 70 styles en ligne et 48 gabarits
  d'applications les emploient sans être retouchés.
- Lignes de code de 120 caractères au plus ; identifiants en français, comme le reste du dépôt.

## 4. Approches envisagées

**A — Pages rendues par le serveur, feuille de style réécrite, un fichier JavaScript d'appoint (retenue).**
On garde les vues et les gabarits ; le cadre générique donne d'un coup la nouvelle liste et la nouvelle fiche aux 145
écrans. Les onglets sont tenus par le serveur : chacun retient la dernière adresse vue dans son écran. Limite : passer
d'un onglet à l'autre recharge la page, donc une saisie non enregistrée n'est pas gardée (un avertissement la protège).

**B — Application monopage (React ou Vue) sur une API, comme Axelor lui-même.** La plus fidèle (onglets vivants),
mais elle réécrit 112 gabarits et toutes les vues, rend caducs les essais qui lisent les pages, et impose une chaîne
de construction. Disproportionné, et risqué pour des règles de gestion qui viennent d'être vérifiées.

**C — Navigation partielle (htmx, Turbo ou cadres `iframe` par onglet).** Onglets vivants à moindre coût apparent,
mais une dépendance JavaScript ou un cadre par onglet (mémoire, bouton « précédent », impression, messages après
redirection) ; état difficile à tenir juste.

Choix : **A**. C'est la seule qui tient les contraintes du § 3 ; ce qu'elle ne donne pas est listé hors périmètre.

## 5. Conception

### 5.1 Le cadre

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ☰  ERP KODE                                        ★ Favoris ▾    Awa K. ▾   │  barre du haut
├───────────────┬──────────────────────────────────────────────────────────────┤
│ 🔍 Rechercher │ Accueil │ Commandes fournisseurs × │ Tiers × │ Balance ×      │  onglets
│ ▸ Planteurs…  ├──────────────────────────────────────────────────────────────┤
│ ▾ Achats…     │ + Nouveau  ⟳   [rechercher…]  Filtres ▾  Exporter   1–50/213 ‹ › ▦ ▤ │ barre d'outils
│     Demandes  │                                                              │
│   ▌Commandes  │  contenu de l'écran                                          │
│ ▸ Production  │                                                              │
└───────────────┴──────────────────────────────────────────────────────────────┘
```

**Barre du haut** (fixe) : bouton de bascule du menu ; nom « ERP KODE » (lien vers l'accueil) ; menu « Favoris » ;
menu de l'utilisateur (son nom) avec « Mes notifications », « Utilisateurs et profils » pour le personnel
d'administration, « Déconnexion ». Les menus déroulants sont des `<details>` : ils s'ouvrent sans JavaScript.

**Menu latéral** : fond clair, une icône par groupe, les seize groupes actuels dans le même ordre, mêmes droits
(`contexte_menu` inchangé dans sa forme). Le groupe de l'écran courant est ouvert ; l'entrée courante est marquée,
**y compris sur une fiche** (aujourd'hui elle ne l'est que sur la liste) : l'entrée active est celle dont l'adresse est
le plus long préfixe du chemin courant. Champ « Rechercher un écran… » qui filtre les entrées à la frappe. Le bouton
de bascule replie le menu en une colonne d'icônes ; replié, il se déploie au survol ou au clavier, par-dessus la page.
L'état replié est gardé dans un témoin `kode_menu`, lu par le serveur : pas de saut à l'affichage. Sous 900 px de
large, le menu est un tiroir fermé par défaut.

**Onglets** : « Accueil », fixe, puis un onglet par écran ouvert, dans l'ordre d'ouverture. Un écran = une ressource
du cadre (`/e/<slug>/…` : liste, fiche, saisie partagent l'onglet) ou une page nommée (balance, planning…). Le
libellé est le nom de l'écran. Cliquer un onglet ramène à la **dernière adresse vue dans cet écran** (liste avec ses
filtres, son tri et sa page, ou fiche ouverte). Chaque onglet se ferme par sa croix ; clic droit : « Actualiser »,
« Fermer », « Fermer les autres », « Fermer tout ». Fermer l'onglet courant mène au dernier onglet utilisé, sinon à
l'accueil. Dix onglets au plus : le onzième ferme le moins récemment utilisé.

Tenue des onglets, côté serveur :

- état dans un témoin signé `kode_onglets` (`django.core.signing`, sel propre), lié à l'identifiant de
  l'utilisateur : un autre utilisateur sur le même poste repart de zéro ; un témoin altéré est ignoré ;
- par onglet : clé (`e:<slug>` ou `p:<nom d'URL>`), titre, dernière adresse, dernière requête de liste, rang
  d'utilisation ; adresses de plus de 200 caractères réduites à leur chemin ; si le témoin dépasse 3 500 octets,
  les onglets les moins récents sont fermés jusqu'à ce qu'il tienne ;
- l'état est mis à jour au rendu de `base.html` (balise `{% onglets %}`) et écrit par un intergiciel ; les pages
  sans cadre (impressions, borne, connexion, exports) n'ouvrent donc pas d'onglet ;
- un témoin d'une forme inattendue (ancienne version) est ignoré, sans erreur ;
- **aucune requête SQL** : ni session, ni table ;
- fermeture : `POST /interface/onglets/fermer/` (un onglet, les autres, tous), puis redirection.

### 5.2 La vue liste

Barre d'outils, de gauche à droite : « Nouveau » (si le profil crée) ; « Actualiser » ; champ de recherche globale
(`q`, comme aujourd'hui) ; menu « Filtres » (filtres enregistrés, enregistrer la recherche courante, effacer les
filtres) ; « Exporter » ; à droite, la position « 1 – 50 sur 213 » avec précédent / suivant, et la bascule grille /
cartes. Sous elle, quand l'écran en déclare : la plage de dates (`du`, `au`) et les filtres déclarés qui ne sont pas
des colonnes — mêmes paramètres qu'aujourd'hui.

Grille :

- **tri** : cliquer un en-tête trie par cette colonne, recliquer inverse, une troisième fois revient à l'ordre de
  l'écran ; paramètre `tri=<colonne>` ou `tri=-<colonne>` ; seules les colonnes qui sont des champs de la base se
  trient ; une colonne qui lie un autre document se trie dans l'ordre propre à ce document ;
- **recherche par colonne**, une ligne de saisie sous les en-têtes, selon le type du champ :

  | Champ | Saisie | Recherche |
  |---|---|---|
  | texte | texte | contient, sans tenir compte de la casse |
  | liste de choix, booléen | liste déroulante | égal |
  | date, horodatage | date | ce jour-là |
  | nombre | `1500`, `>1000`, `>=`, `<`, `<=`, `1000..2000` (virgule décimale admise) | comparaison |
  | lien vers un autre document | texte | « contient » sur le nom, le code ou le numéro du document lié |

  Une colonne calculée (propriété, méthode) n'a ni tri ni recherche. Un filtre déclaré qui est aussi une colonne
  s'affiche dans cette ligne, sous son nom de paramètre actuel ; les autres recherches de colonne passent par
  `c_<colonne>`. Une valeur incomprise (date impossible, nombre démesuré, caractère nul) ne filtre pas et le champ
  est signalé — jamais d'erreur. Une colonne liée ne se cherche **que** par les champs qui nomment le document lié
  (numéro, code, nom, libellé, désignation, intitulé, référence, numéro de série, immatriculation) : chercher par un
  champ que la liste n'affiche pas (téléphone, compte bancaire…) permettrait de le deviner ;
- pied : nombre d'éléments et totaux de la sélection (`totaux` actuels) ;
- **cartes** (`vue=cartes`) : une carte par élément — première colonne en titre et lien, statut en pastille, les
  colonnes suivantes en « libellé : valeur » ;
- **export** (`export=csv`) : toute la sélection filtrée et triée, colonnes de la liste, séparateur `;`, UTF-8 avec
  marque d'ordre, dates `jj/mm/aaaa`, nombres sans séparateur de milliers avec virgule décimale ; un texte qui
  commencerait par `=`, `+`, `-` ou `@` est précédé d'une apostrophe (injection de formule).

Tri, recherches de colonne et export passent par `queryset_liste` de l'écran : ils ne montrent que ce que la liste
montrait. Seules les colonnes déclarées par l'écran sont acceptées en paramètre.

### 5.3 La vue fiche

```
← Commandes fournisseurs   + Nouveau   Modifier   Supprimer   ⟳   Imprimer          Brouillon ▸ Soumise ▸ [Validée] ▸ Soldée
CF-2026-0012
┌─ Informations ─────────────────────────────────────┐  ┌─ Actions ───────────┐
│ Fournisseur   Date   Devise   …                    │  │ [ Réceptionner ]    │
└────────────────────────────────────────────────────┘  │ [ Solder ]          │
┌─ Conditions ───────────────────────────────────────┐  └─────────────────────┘
└────────────────────────────────────────────────────┘
(gabarit propre à l'écran, sur toute la largeur)
[ Lignes (4) ] [ Réceptions (2) ] [ Pièces jointes (1) ] [ Historique ]
```

- barre d'outils : retour à la liste **telle qu'on l'a laissée** (filtres, tri, page retenus par l'onglet),
  « Nouveau », « Modifier », « Supprimer », « Actualiser », puis les liens de l'écran (`liens`) ;
- **barre d'état** quand le modèle a un champ `statut` à choix : les statuts dans l'ordre de leur déclaration, le
  statut courant en évidence ; un statut d'échec (refusé, annulé, rejeté…) n'apparaît que s'il est le statut courant ;
- sections de la fiche en panneaux sur 8 colonnes ; panneau latéral « Actions » sur 4 colonnes avec les actions du
  circuit (mêmes formulaires, mêmes volets de saisie) ; sans action, les sections prennent toute la largeur ; sous
  1 100 px, une seule colonne ;
- le gabarit propre à l'écran (`gabarit`) reste sur toute la largeur, sans retouche ;
- **onglets internes** : un par tableau de lignes, puis « Pièces jointes », puis « Historique » (en fil : date,
  auteur, action, détail), avec le nombre d'éléments ; l'onglet choisi est retenu par écran. Sans JavaScript, les
  volets s'affichent l'un sous l'autre.

### 5.4 La saisie

Barre d'outils collante : « Enregistrer », retour sans enregistrer. Champs regroupés par les sections déclarées de
l'écran (`sections`), les autres dans un dernier panneau ; sans section, un seul panneau. Avec JavaScript :
avertissement avant de quitter une saisie modifiée, Ctrl+S enregistre.

### 5.5 Favoris et filtres enregistrés

- **Favori** (utilisateur, titre, adresse, ordre) : « Ajouter cette page » enregistre l'adresse courante avec le
  titre de la page ; page « Mes favoris » pour renommer, ordonner, retirer. Adresse locale uniquement.
- **Filtre enregistré** (utilisateur, écran, nom, requête, partagé) : « Enregistrer la recherche » retient les
  paramètres de la liste (hors page et export) ; un filtre partagé est proposé à tous ceux qui voient l'écran ; seul
  son auteur le retire. Appliquer un filtre, c'est ouvrir la liste avec ces paramètres : chacun n'y voit que ses
  droits.
- Les deux menus chargent leur contenu **à l'ouverture** (fragment HTML demandé par le script) : aucune requête
  ajoutée aux pages. Sans JavaScript, le menu mène à la page complète correspondante.

### 5.6 Apparence

- Thème clair : fond gris très clair, panneaux blancs, traits fins, texte anthracite ; **une** couleur d'accent, un
  bleu indigo, tenue dans la variable `--accent` (la changer suffit à reteinter l'ERP). Statuts : vert, ambre, rouge
  comme aujourd'hui. Densité d'un outil de gestion : 14 px, lignes de grille serrées.
- Icônes : sous-ensemble de Bootstrap Icons (licence MIT, jointe), converti en masques CSS dans
  `core/static/icones.css` — `<i class="ic ic-nom">`, aucune balise `<svg>` dans les pages, aucune requête réseau.
- Documents imprimés (`.feuille`) et borne (`body.borne`) : ancienne palette redéclarée localement, aspect inchangé.
  À l'impression d'une page de l'ERP, le cadre et les barres d'outils disparaissent.
- Page de connexion : même thème.

### 5.7 Accessibilité et petits écrans

Repères `header`, `nav`, `main` ; `aria-current` sur l'entrée et l'onglet courants ; nom accessible sur chaque bouton
à icône ; focus visible ; menus fermés par Échap ; contrastes AA ; animations coupées si le système le demande. Sous
900 px : menu en tiroir, barres d'outils sur plusieurs lignes, tableaux défilant horizontalement.

### 5.8 JavaScript

Un fichier `core/static/kode.js`, sans dépendance, chargé en différé : bascule et recherche du menu, fermeture des
menus au clic extérieur, chargement des menus distants, menu contextuel des onglets, onglets internes de la fiche,
envoi de la ligne de recherche au changement d'une liste, garde de saisie, Ctrl+S. Tout le reste est du HTML : liens
et formulaires.

### 5.9 Données et sécurité

- Migration `core` : modèles `Favori` et `FiltreEnregistre`. Aucune autre table ; aucune donnée existante touchée.
- Témoins : `kode_onglets` (signé, `HttpOnly`, `SameSite=Lax`), `kode_menu` (préférence d'affichage, sans donnée).
- Toute écriture (fermer un onglet, favori, filtre) est un `POST` avec jeton CSRF ; un utilisateur ne modifie que
  ses favoris et ses filtres ; les redirections n'acceptent qu'une adresse locale.

## 6. Essais et vérification

- Essais Django pour tout le comportement serveur : onglets (ouverture, rappel, fermeture, éviction, liaison à
  l'utilisateur, témoin altéré), menu actif, tri, recherche par type de champ, colonnes refusées, export (contenu,
  droits, injection), favoris, filtres (propriété, partage), barre d'état, panneaux, absence de requête ajoutée.
- Essais de navigateur (Playwright pour Python, ignorés s'il n'est pas installé) pour ce que fait le script.
- Vérification finale : suite complète sous SQLite et PostgreSQL ; parcours des 16 profils sur tous les écrans ;
  contrôle de débordement horizontal ; campagne de mutation sur le nouveau code Python ; migration de la base de
  démonstration livrée ; revue de la branche par un relecteur neuf.

## 7. Livraison

Captures d'écran toutes refaites (94) et nouvelles captures de l'interface ; section « Interface » du README ;
fusion après la livraison des corrections 2 à 6 ; poussée sur `erp-kode-django` ; archive ; compte rendu.

## 8. Laissé au réalisateur

Le détail des couleurs et des espacements, le choix de chaque icône, la mise en page des cartes, le découpage des
gabarits en fragments, les noms internes des fonctions tant qu'ils restent en français.

## 9. Décisions prises pendant la réalisation

- **Deux feuilles de style** (§ 5.6) : l'ancienne feuille est conservée telle quelle sous le nom `papier.css` ; elle
  habille les documents imprimés et la borne de pointage, dont l'aspect reste ainsi identique au pixel. `kode.css` est
  la feuille de l'interface. Cela remplace « l'ancienne palette redéclarée localement ».
- **Police** (§ 5.6) : Source Sans 3 (licence OFL, fichiers joints dans `core/static/polices/`), corps à 15 px ; sa
  hauteur d'x, plus petite que celle d'une police système, donne à 15 px la densité visée par les « 14 px ».
- **Barre d'outils d'une vue** : la classe est `.barre-outils` ; `.outils` reste la barre des pages imprimables.
- **Fermeture des onglets** (§ 5.1) : la barre porte un seul formulaire, `#onglets-commande` ; chaque croix et
  « Tout fermer » sont des boutons qui s'y rattachent par l'attribut `form`. Une page à dix onglets porte ainsi un
  jeton et non onze. Le menu contextuel (script) emploie le même formulaire.
- **Onglet courant toujours en vue** (§ 5.1) : quand la barre déborde, elle défile et l'onglet courant se colle au bord
  dont il sortirait (`position: sticky`) ; les autres onglets se resserrent jusqu'à 128 px, pas en deçà.
- **Témoin des onglets** (§ 5.1) : il dure autant que le témoin de session, suit son réglage `Secure`, et n'est renvoyé
  que si l'état a changé ; vide, il est retiré. Une seule entrée d'une forme inattendue fait ignorer le témoin entier.
  Sans utilisateur connecté — déconnexion, session finie —, il est retiré : signé mais lisible sans la clé, il porte
  des titres et des recherches qui n'ont pas à rester sur un poste partagé (revue d'ensemble).
- **Adresse locale** : un chemin de l'ERP (`/…`), jamais une adresse complète, même vers le même hôte ;
  `adresse_locale(url)` n'a donc pas besoin de la requête.
- **Liste, départage du tri** (§ 5.2) : à valeurs égales, l'ordre propre à l'écran départage, puis la clé ; les
  valeurs vides — nulles, ou texte laissé vide — viennent en dernier dans les deux sens ; un choix qui nomme sa
  valeur vide (« Non ») se trie comme les autres. Une colonne qui lie un document sans ordre propre (un utilisateur)
  se trie par son nom.
- **Liste, paramètres vides** (§ 5.2) : l'onglet d'une liste, ses liens de tri et de page ne retiennent que les
  paramètres remplis ; les autres pages gardent les leurs tels quels.
- **Liste, saisies incomprises** (§ 5.2) : la règle « ne filtre pas et se signale » vaut aussi pour les filtres
  déclarés (choix inconnu, clé de lien impossible, caractère nul) ; le champ porte `class="invalide"` et
  `aria-invalid`. Un choix dont la valeur est vide se cherche par « - ». Un nombre plus fin que sa colonne est ramené à
  ce qu'elle peut contenir ; au-delà de sa capacité ou de 10¹⁵, il est signalé. Une date se cherche au jour exact.
- **Liste, titre et pied** (§ 5.2) : le titre de l'écran reste dans la page (lecteurs d'écran, impression) mais ne
  s'affiche pas : l'onglet courant le porte. Le compte et les totaux sont au pied.
- **Liste, largeur de la grille** (§ 5.2) : les en-têtes passent à la ligne, ceux des nombres s'alignent à droite ;
  la grille dispose de 6,6 rem par colonne et, en deçà, défile dans son cadre plutôt que de replier ses colonnes.
- **Liste en cartes** (§ 5.2) : une carte n'a pas de ligne de saisie. Tous les filtres déclarés par l'écran passent
  donc dans le bandeau, et chaque recherche de colonne posée en grille reste active : elle s'affiche en puce
  « Libellé : valeur » dans le bandeau, et la cliquer la retire. Le tri, la recherche et la page suivent d'une vue à
  l'autre ; l'onglet retient la vue.
- **Export** (§ 5.2) : le fichier part par lots de 500 lignes, au fil de la lecture ; chaque lot rouvre le cache des
  paramètres, qui ne vit que le temps de la requête. Les en-têtes sont ceux de la liste, une colonne à choix donne
  son libellé, un document lié son nom. Un texte qui commence par une tabulation ou un retour chariot est neutralisé
  comme ceux qui commencent par `=`, `+`, `-` ou `@` ; un nombre négatif reste un nombre.
- **Paramètres `vue` et `export`** (§ 5.2) : toute autre valeur que `cartes` et `csv` est ignorée et ne suit ni dans
  les liens ni dans l'onglet.
- **Fiche, barre d'état** (§ 5.3) : elle est sur la ligne du titre, à droite, et non dans la barre d'outils — celle-ci
  reste collée en haut et quatre à six statuts aux libellés longs la feraient passer sur plusieurs lignes. Un statut
  d'échec courant garde la place que lui donnent les choix et s'affiche en rouge ; un statut inconnu des choix
  s'ajoute en dernier ; un statut vide ne désigne aucune étape.
- **Fiche, barre d'outils et actions** (§ 5.3) : « Modifier » est un bouton ordinaire ; le bouton mis en avant est
  l'action principale du circuit, dans le panneau « Actions ». Sous 1 100 px le panneau passe sous les sections.
  À l'impression, le panneau et les formulaires d'ajout disparaissent.
- **Fiche, volets** (§ 5.3) : chaque tableau, les pièces jointes et l'historique sont des `section.feuillet`
  (`data-titre`, `data-nombre`) — la classe `.volet` désigne déjà les panneaux déroulants. Le nombre d'éléments est
  écrit dans le titre du volet ; l'historique, limité aux quinze derniers mouvements, n'en porte pas.
- **Saisie, panneaux** (§ 5.4) : la saisie reprend les panneaux de la fiche, dans son ordre et sous ses titres. Un
  champ qu'aucune section ne nomme — la fiche le montre sous une autre forme : le « débit » d'une règle comptable
  pour son compte, le « tarif » d'un contrat pour ses trois montants — suit le champ saisi juste avant lui (le
  suivant, pour les tout premiers) au lieu d'aller dans un dernier panneau : quatorze écrans y auraient relégué
  leurs champs principaux sous « Autres informations ». Une section sans rien à saisir n'a pas de panneau ; si
  aucune ne nomme un champ, un seul panneau sans titre. Les panneaux suivent toutes les sections déclarées
  (`sections`), quel que soit l'état du document. La modification d'une ligne garde un seul panneau.
- **Saisie, barre d'outils** (§ 5.4) : « Enregistrer » puis « Annuler ». La barre s'écrit après les champs — la
  tabulation mène du dernier champ à « Enregistrer », comme avant la refonte — et la feuille de style la remonte
  en haut, collée sous les onglets à toutes les largeurs (la liste et la fiche la laissent défiler sous 900 px).
  « Annuler » sur une création revient à la liste telle qu'on l'a laissée, sur une modification à la fiche.
- **Saisie, en-tête et erreurs** (§ 5.4) : la modification d'un document garde l'en-tête de sa fiche, barre d'état
  comprise. L'erreur d'ensemble s'annonce dans un bandeau au-dessus des panneaux ; l'erreur et l'aide d'un champ
  restent sous lui. Le formulaire porte la classe `fiche-saisie`, que le script de la tâche 9 reconnaît.
- **Favoris** (§ 5.5) : le volet du menu « Favoris » porte, dans l'ordre, la liste — chargée à l'ouverture par le
  script, dans son élément `.distant` —, « Ajouter cette page », puis « Mes favoris ». L'adresse retenue pour une
  liste est celle que retient son onglet : ses seuls paramètres remplis, sans l'export. Une adresse de plus de 300
  caractères est refusée avec son propre message, et l'on reste sur la page ; une adresse qui mène hors de l'ERP,
  ou qui porte un caractère invisible, est refusée. Le titre est nettoyé de ses caractères invisibles et coupé à
  80 caractères ; vide, l'adresse en tient lieu. Une page déjà retenue ne l'est pas deux fois. Sur « Mes
  favoris », renommer passe par un panneau, monter et descendre par deux boutons ; retirer ne demande pas de
  confirmation. Le fragment du menu n'est jamais mis en cache. Sans script, le menu mène à « Mes favoris ».
  Sous 560 px, la barre du haut ne garde de « Favoris » que l'étoile, abrège le nom du compte et ouvre ses menus
  sur la largeur de l'écran.
- **Filtres enregistrés** (§ 5.5) : le menu « Filtres » se tient à côté de la recherche de la liste et son volet
  s'ouvre sous elle. Il porte, dans l'ordre, les filtres de l'écran par nom — les siens et ceux qu'on partage,
  ceux d'un autre avec le nom de leur auteur —, chargés à l'ouverture ; puis « Enregistrer la recherche » (un nom,
  et « Partager avec ceux qui voient cet écran ») ; puis « Gérer les filtres ». On n'enregistre qu'une liste
  filtrée ou triée : sans recherche, le menu le dit à la place de la saisie. La recherche retenue est celle
  qu'affiche la liste, sans la page ni l'export, recodée, 500 caractères au plus ; au-delà elle est refusée avec
  son propre message et l'on revient à la liste telle qu'elle était. Le nom est nettoyé de ses caractères
  invisibles et coupé à 60 caractères ; vide, il est refusé. Le même nom, pour le même écran, remplace le filtre.
  La page « Filtres — <écran> » liste ces filtres et permet de retirer les siens, sans confirmation. La page, le
  fragment et l'enregistrement exigent de voir l'écran (403), un écran inconnu répond 404 ; le fragment n'est
  jamais mis en cache. Sans script, le menu mène à cette page. Sous 560 px, le volet prend la largeur de la barre
  d'outils.
- **Script d'appoint** (§ 5.8) : `kode.js`, sans dépendance, n'est chargé — en différé — que par le cadre
  (`base.html`). La classe `js` est posée sur `<html>` avant le premier affichage et retirée si le fichier ne se
  charge pas : la page est alors celle « sans script », où tout reste utilisable (liens, formulaires, `<details>`).
  Le menu se replie en rail (témoin `kode_menu`) ; sous 900 px c'est un tiroir, fermé à chaque page — sans script
  il reste empilé au-dessus de la page. La recherche du menu compare des textes, jamais des motifs, sans accents,
  casse ni espaces ; le nom d'un groupe montre ses écrans ; Entrée ouvre le premier écran trouvé, Échap efface.
  Un clic ailleurs ou Échap ferme menus, panneaux de saisie, menu d'un onglet et tiroir, et rend le clavier d'où
  l'on venait. Les menus distants se lisent à chaque ouverture ; une panne, une erreur ou un renvoi vers la
  connexion donnent « Liste indisponible pour le moment. », jamais la page de connexion dans le menu. Le clic
  droit sur un onglet propose « Actualiser », « Fermer », « Fermer les autres » et « Tout fermer » — le nom du
  bouton de la barre, préféré à « Fermer tout » —, au clavier aussi ; « Actualiser » recharge la page si l'onglet
  est le courant, sinon mène à sa dernière adresse. Les volets de la fiche deviennent des onglets dès qu'il y en a
  deux ; le volet choisi est retenu par écran le temps de la session du navigateur (après l'ajout d'une ligne, on
  retrouve son volet) ; à l'impression ils reviennent tous sous leur titre. Une saisie modifiée — ou refusée —
  avertit avant qu'on la quitte ; Ctrl+S (⌘S) enregistre par le bouton de la barre, avec les contrôles du
  navigateur. L'envoi de la ligne de recherche au changement d'une liste reste porté par le gabarit de la liste
  (tâche 3). Les essais de navigateur (`core/tests_navigateur.py`) demandent Playwright et son navigateur : sans
  eux ils sont ignorés, et la suite ordinaire vérifie seulement que le script est livré et chargé par le cadre.
- **Revue des pages, tableaux** (§ 5.7) : un tableau plus large que sa carte, ou que sa colonne de carte, y défile
  (`:has()`) ; la page, elle, ne s'élargit jamais. Deux cartes de front passent l'une sous l'autre dès que chacune
  aurait moins de 460 px. Un mot plus long que sa ligne — une adresse, un jeton — se coupe. Un code — un seul mot à
  trait d'union : numéro de document, référence — ne se coupe pas : la cellule d'une liste porte la classe `code`,
  la balise `lien` l'enveloppe d'un `span.code`, et dans un tableau écrit à la main la cellule d'un numéro ou d'un
  code porte cette classe (un essai le vérifie sur tous les gabarits de l'interface). Dans une liste, un renvoi vers
  une autre fiche dont le libellé a vingt caractères ou plus (« FRN-0009 — Garage Moderne de Treichville ») porte la
  classe `renvoi` et garde 10 rem : la grille défile dans son cadre plutôt que de l'étirer sur quatre lignes.
- **Revue des pages, accessibilité** (§ 5.7) : le premier arrêt du clavier est un lien « Aller au contenu », hors de
  vue tant qu'il n'a pas le clavier ; il mène à une ancre placée avant les messages. Chaque champ a un nom — une
  étiquette liée par `for`, ou `aria-label` quand le texte qui le désigne est écrit à côté — et chaque commande
  aussi : `core/tests_accessibilite.py` lit comme un lecteur d'écran les pages du menu, puis la fiche et la saisie
  de chaque écran. Les contrastes de la palette sont calculés par un essai (4,5 pour 1 au moins ; le vert passe à
  `#1a7447`). Le parcours au clavier du cadre, d'une liste et d'une fiche, et la coupure des animations sont
  vérifiés dans le navigateur. La borne de pointage garde sa page sans titre.
- **Revue des pages, impression** (§ 5.6) : à l'impression d'une liste ou d'une fiche, le lien d'évitement, le
  cadre, les boutons de la barre d'outils — ceux des pages et la bascule des vues compris —, la ligne de recherche,
  le panneau « Actions » et les formulaires d'ajout disparaissent ; le titre, le compte « 1 – 50 sur 70 » et le
  tableau restent. Les documents imprimés et la borne ont été comparés à ceux de la branche de départ, à l'écran et
  à l'impression : identiques à l'octet près pour onze documents sur quatorze et pour la borne ; la base de
  démonstration ne produit pas les trois autres, dont les gabarits n'ont pas changé.
- **Revue des pages, apparence** (§ 5.6) : aucun gabarit de l'interface n'écrit de couleur (`#…`, `rgb()`, `hsl()`)
  dans un attribut `style` — un essai le vérifie. Une alerte écrite dans la page s'aligne sur son contenu. Seul
  dans son panneau, un champ de la fiche en prend toute la largeur. Un champ de recherche montre en entier son
  texte indicatif.
- **Pages hors menu** (§ 5.1) : la page « Filtres — <écran> » marque son écran au menu latéral ; « Mes favoris »
  n'en marque aucun.
- **Saisie, panneaux relus** (§ 5.4) : relus sur captures, les quatre écrans où un champ se saisit dans le panneau
  voisin de celui où la fiche le montre — demandes de personnel, plans préventifs, clients, détails de budget —
  restent tels quels : chaque champ s'y lit à sa place.
- **Tableaux relus sur les captures** (§ 5.7, § 7) : un numéro accompagné reste lui aussi d'un seul tenant. Dans une
  liste ou un volet de fiche, la balise `cellule` enveloppe d'un `span.code` tout numéro écrit dans un texte — ni
  badge, ni renvoi vers une autre fiche — : « CDA-2026-0006 / RCP-2026-0008 », « Prestation pour l'OT-2026-0011 ». Un
  numéro porte un chiffre, ou s'écrit sans minuscule (« PREST-GARAGE ») ; un mot composé (« Mercedes-Benz ») se coupe
  comme avant. Le texte est échappé avant d'être enveloppé. Dans un tableau écrit à la main, c'est le numéro qui
  porte la classe `code` quand la cellule dit autre chose avec lui (un essai le vérifie sur tous les gabarits de
  l'interface) ; la référence que le fournisseur donne à sa facture est traitée comme un numéro. Dans une cellule, un
  bouton garde son libellé sur une ligne. Dans un volet de la fiche, les en-têtes passent à la ligne avant le texte
  des cellules. Au suivi des prestations externes, l'objet et le prestataire gardent 10 rem, comme un renvoi.
- **Captures** (§ 7) : les 94 captures sont refaites aux mêmes adresses et sous les mêmes profils, sur une base de
  démonstration neuve ; neuf s'y ajoutent (94 à 102) pour le cadre, la liste, la fiche, la saisie, les favoris, les
  filtres et le petit écran. Une capture est une fenêtre de 1 400 px dont la hauteur suit celle de la page — le
  menu et les barres collées y restent à leur place —, à la densité 2, dans un navigateur réglé en français ; le
  suivi des prestations externes, qui défile à cette largeur, est pris à 1 600 px. Le `README` reçoit une section
  « Interface » et montre trois de ces captures ; il n'en montrait aucune.
- **Revue d'ensemble** : quatre corrections. La cellule d'un tableau ne retire de balises que du balisage qu'elle a
  rendu (lien, badge) : le texte d'un document se lit tel quel et s'affiche échappé — un texte imitant plus de
  cinquante balises imbriquées faisait répondre 400 à la liste, à la fiche ou à l'historique. Le témoin des onglets
  est retiré dès qu'aucun utilisateur n'est connecté. Un texte laissé vide se trie comme une valeur nulle. Les
  fichiers de l'interface (`kode.css`, `icones.css`, `kode.js`) sont demandés sous une adresse qui porte l'empreinte
  de leur contenu (`?v=` et dix chiffres) : `kode.css` garde son nom alors que son contenu est réécrit, et un
  navigateur qui gardait l'ancienne feuille en cache aurait habillé la nouvelle page avec elle. `papier.css`, figée,
  garde son adresse.
