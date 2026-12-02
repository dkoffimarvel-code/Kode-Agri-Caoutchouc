# Lot 2 — Alléger la liste des colis et les écrans de la chaîne EUDR : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : faire passer la liste des colis de 1 188 requêtes pour 22 colis à moins de 20, indépendamment du nombre
de colis. Les mêmes corrections allègent l'empotage, la fiche OF, les colis éligibles et la traçabilité.

**Architecture** : trois corrections du cadre générique `core/crud.py`, qui profitent à toutes les listes, puis des
préchargements ciblés sur la chaîne EUDR (OF → mélange → lots → tickets → apporteurs → parcelles). Les méthodes `eudr()`
restent la seule règle et lisent ce qui est préchargé.

**Pile technique** : Django 5.2, SQLite.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.4.

## Contraintes globales

- **Rendu inchangé** : les pages affichent exactement les mêmes valeurs qu'avant, seul le nombre de requêtes baisse.
- **Une seule règle EUDR** : pas de copie de la règle en SQL, les `eudr()` existantes font foi.
- **Non-régression** : les 883 tests actuels restent verts.
- **Commandes** : depuis `/home/user/erp-kode`, et messages de commit en français terminés par les deux lignes
  d'attribution (voir le plan du lot 1).

## Points de vigilance

1. **Choix numériques et classe de cellule** : une colonne à choix dont la valeur brute est un nombre garde sa classe
   `num` (calculée sur la valeur brute, l'affichage sur le libellé). Test :
   `test_la_classe_suit_la_valeur_brute_et_l_affichage_le_libelle` (tâche 1).
2. **Relation absente** (clé étrangère nulle, par exemple un colis sans équivalent) : la jointure automatique ne change
   rien, et la cellule affiche « — » comme avant. Couvert par le rendu de la liste des colis (6 colis sans équivalent
   dans la démonstration) dans `test_rendu_identique` (tâche 3).
3. **Préchargement périmé** : une fiche lue juste après une action voit les données à jour, car chaque requête recharge
   l'objet. Aucun cache ne survit à la requête : le cache des paramètres vit le temps d'une requête et se vide à
   l'enregistrement d'un paramètre. Test : `test_un_parametre_modifie_est_relu` (tâche 3).
4. **Plus de colis, autant de requêtes** : le nombre de requêtes de la liste ne dépend pas du nombre de lignes. Test :
   `test_liste_des_colis_constante` (22 colis, puis 44).
5. **Colonne calculée sans préchargement** (un autre écran qui appelle `eudr()` sans préchargement) : le résultat reste
   juste, seulement plus lent. Les tests existants des écrans le couvrent.

---

### Task 1: Une seule évaluation par cellule

**Fichiers**
- Modifier `core/crud.py` : fonction `valeur_cellule(obj, chemin) -> tuple[brute, affichee]`.
- Modifier `core/templatetags/kode.py` : nouvelle balise `cellule(context, obj, chemin, lien=False) -> SafeString`, qui
  rend `<td class="…">…</td>`. `valeur` et `cellule` partagent un rendu commun `_rendre(...)`. `classe_cellule`
  disparaît.
- Modifier `core/templates/liste.html` et `core/templates/detail.html` : `{% cellule o c forloop.first %}` remplace
  `<td class="{% classe_cellule o c %}">{% if forloop.first %}…{% endif %}</td>`.
- Tests : créer `core/tests_performance.py`.

**Interfaces produites**
- `valeur_cellule(obj, chemin)` parcourt le chemin comme `resoudre`. Sur le dernier segment :
  - pour un champ à choix, il rend la valeur brute du champ et `get_<nom>_display()` ;
  - pour une méthode, il l'appelle **une fois** et rend deux fois le même résultat ;
  - sinon, il rend la valeur et elle-même.
- La classe vaut `num` si la valeur brute est un nombre (ni booléen ni `None`), et `''` sinon.

**Tests**
- `test_chaque_cellule_est_evaluee_une_fois` : on remplace `production.models.Colis.eudr` par un compteur, puis on
  demande `/e/colis/` en administrateur. Le compteur égale le nombre de lignes affichées (22), et non 44.
- `test_la_classe_suit_la_valeur_brute_et_l_affichage_le_libelle` : `valeur_cellule(commande, 'statut')` vaut
  `('VALIDEE', 'Validée — en réception')`. Le rendu de `cellule` pour `poids` contient `class="num"`, pour `statut`
  `class=""`.

**Étapes**
- [ ] Écrire les tests.
- [ ] Les voir échouer : `valeur_cellule` n'existe pas.
- [ ] Réaliser.
- [ ] `python manage.py test core.tests_performance core.tests`. Attendu : OK.
- [ ] Commit « Cadre des écrans : une seule évaluation par cellule ».

### Task 2: Jointures automatiques, crochet de liste et préchargement des tableaux de lignes

**Fichiers**
- Modifier `core/crud.py` :
  - `chemins_a_joindre(modele, colonnes) -> list[str]` : pour chaque colonne, le plus long préfixe de chemin fait de
    clés étrangères ou de un-à-un directes (`'of'`, `'facture__client'`), sans doublon ni sous-chemin redondant ;
  - `Ressource.queryset_liste(request)`, qui vaut `queryset(request)` par défaut ;
  - `liste()` utilise `r.queryset_liste(request).select_related(*chemins_a_joindre(...))` ;
  - `Lignes(..., prefetch=())` : chemins préchargés sur le tableau ;
  - `detail()` applique aux tableaux de lignes `select_related(*chemins_a_joindre(...))` et `prefetch_related(*prefetch)`.
  - L'historique de la fiche passe par `select_related('utilisateur')`.
- Tests : `core/tests_performance.py`.

**Tests**
- `test_chemins_a_joindre` :
  - `chemins_a_joindre(Colis, LesColis.colonnes) == ['of', 'article', 'entrepot', 'equivalent']` ;
  - `chemins_a_joindre(LigneFactureClient, ('facture', 'facture__client', 'montant')) == ['facture__client']` ;
  - une colonne méthode (`eudr`) et une colonne champ simple (`poids`) ne donnent rien.
- `test_les_cles_etrangeres_ne_coutent_plus_une_requete_par_ligne` : liste des commandes d'achat. Avec 2 puis 6
  commandes, la différence du nombre de requêtes ne vient que des colonnes calculées. On compare avec une ressource dont
  on retire `total` et `total_fcfa` : le nombre de requêtes est identique à 2 et à 6 commandes.

**Étapes**
- [ ] Écrire les tests.
- [ ] Les voir échouer.
- [ ] Réaliser.
- [ ] `python manage.py test core.tests_performance core.tests achats`. Attendu : OK.
- [ ] Commit « Cadre des écrans : jointures automatiques et préchargement des tableaux ».

### Task 3: Chaîne EUDR préchargée et cache des paramètres par requête

**Fichiers**
- Modifier `production/models.py`, nouvelles constantes :
  - `EUDR_OF = ('affectations__melange__lignes__lot__tickets__tiers__parcelles',
    'affectations__melange__lignes__lot__tickets__repartitions__planteur__parcelles')` ;
  - `EUDR_COLIS`, la même chose préfixée par `of__`.
  - `Colis.nb_balles` additionne `self.paniers.all()`, pour profiter d'un préchargement.
- Modifier `production/ecrans.py` :
  - `LesColis.queryset_liste` → `prefetch_related(*EUDR_COLIS)` ;
  - la ressource des OF : liste et lignes « Colis » préchargent `EUDR_OF` et `paniers`.
- Modifier `ventes/services.py` : `colis_eligibles` précharge `EUDR_COLIS`.
- Modifier `ventes/ecrans.py` : le contexte de l'empotage précharge `EUDR_COLIS` sur `obj.colis`.
- Modifier `core/views.py` (traçabilité) : la chaîne du colis, des mélanges et des lots est préchargée.
- Modifier `core/models.py` : cache des paramètres par requête.
  - `param_texte` lit un dictionnaire porté par une `contextvars.ContextVar`, quand une requête en a ouvert un.
  - `Parametre.save` et `delete` le vident.
- Créer `core/middleware.py`, classe `CacheParametres`, qui ouvre et referme le cache autour de chaque requête.
  Modifier `kode/settings.py` : ajouter ce middleware.
- Tests : `core/tests_performance.py`, classe `Budgets`, sur la démonstration.

**Budgets de requêtes** (`assertNumQueries` ou `CaptureQueriesContext` ; administrateur connecté)

| Test | Budget |
|---|---|
| `test_liste_des_colis_sous_20_requetes` | `/e/colis/` : moins de 20 requêtes |
| `test_liste_des_colis_constante` | on duplique les 22 colis de la démonstration (44 colis, `page` 1 de 50) : même nombre de requêtes qu'à 22 |
| `test_empotage_sous_50_requetes` | fiche de l'équivalent conteneur de la démonstration : moins de 50 requêtes |
| `test_fiche_of_sous_100_requetes` | `/e/of-production/<pk>/` de l'OF de la démonstration : moins de 100 requêtes |
| `test_tracabilite_allegee` | `/tracabilite/?q=<n° de série>` : moins de 45 requêtes |

**Autres tests**
- `test_rendu_identique` : le corps du tableau de `/e/colis/` est identique, octet pour octet, avant et après le
  préchargement. On le compare au rendu obtenu avec un `queryset_liste` neutralisé.
- `test_un_parametre_modifie_est_relu` : dans une même requête simulée (cache ouvert), `param('POIDS_BALLE')` vaut 35 ;
  après `Parametre.save()` avec 36, il vaut 36. Hors requête, une modification par `update()` est relue aussitôt.

**Étapes**
- [ ] Écrire les tests.
- [ ] Les voir échouer, sur les budgets.
- [ ] Réaliser.
- [ ] `python manage.py test core.tests_performance production ventes core.tests`. Attendu : OK.
- [ ] Commit « Production et vente : chaîne EUDR préchargée, paramètres lus une fois par requête ».

### Task 4: Vérification, documentation et poussée du lot

**Étapes**
- [ ] Suite complète : `python manage.py test --parallel 4`. Attendu : OK.
- [ ] Parcours de tous les écrans sur une démonstration régénérée. Attendu : 0 anomalie. Relever le pire nombre de
  requêtes, qui était 1 188 sur `/e/colis/`.
- [ ] README :
  - organisation du code : `queryset_liste`, `Lignes(prefetch=…)`, cache des paramètres ;
  - limite levée.
- [ ] Commit « Lot 2 : documentation », puis avance rapide et poussée de `erp-kode-django`, et vérification avec
  `git ls-remote` que la branche Odoo est inchangée.
