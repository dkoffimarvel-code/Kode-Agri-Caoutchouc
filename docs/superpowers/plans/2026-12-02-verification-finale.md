# Vérification finale des corrections 2 à 6 — plan

> **Pour l'exécutant :** superpowers:executing-plans, tâche par tâche ; toute correction trouvée suit
> superpowers:test-driven-development (test vu échouer, puis vert, puis suite complète).

**But :** vérifier l'ensemble des corrections des modules 2 à 6 (lots 1 à 6b, de 67f4265 à 639abf3) comme le demande
le § 7 de la spécification, corriger ce que la vérification trouve, puis livrer.

**Méthode :** les outils des vérifications précédentes (banc de mutations, parcours des écrans, rejeu à une autre
date, contrôle après mise à jour) sont repris dans le bloc-notes de la session, adaptés au code nouveau des
corrections. PostgreSQL, base de production, s'ajoute au § 7 : la relecture du lot 6b y a trouvé un défaut.

**Spécification :** docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md (§ 6 et § 7).

## Contraintes générales

- Interface et messages en français ; README en français.
- Toute correction : test vu échouer d'abord, puis suite complète verte (SQLite, `--parallel 4`).
- Les fichiers `exemples/*.csv` régénérés par les tests ne se commitent pas (`git checkout -- exemples/`).
- Aucun secret dans le code ; aucune base, aucun fichier média dans les commits.
- Branche `verification-finale`, fusionnée sans avance rapide dans `corrections-modules-2-a-6`, poussée sur
  `erp-kode-django`.

## Points d'attention

- Une migration de données passée sous SQLite peut échouer sous PostgreSQL (« pending trigger events ») : la mise à
  jour se rejoue aussi sous PostgreSQL, sur une base qui a des données.
- Un texte calculé peut dépasser la longueur de son champ : SQLite l'accepte, PostgreSQL le refuse.
- Une date de fin d'année, de fin de mois ou un 29 février peut faire basculer un calcul de période.

---

### Tâche 1 : PostgreSQL

- [ ] Suite complète sous PostgreSQL 16 (grappe jetable, pilote psycopg dans un environnement du bloc-notes).
      Attendu : chaque échec classé — code des corrections ou antérieur (rejoué sur 67f4265).
- [ ] Chaque échec du code des corrections : test qui le reproduit (rouge), correction, vert, suite complète.
      Connu : le libellé de l'écriture d'un DUS dépasse 150 caractères (`ventes/services.py`).
- [ ] `initialiser --demo` sur une base PostgreSQL neuve. Attendu : sans erreur.

### Tâche 2 : campagne de mutations

- [ ] Banc `mutations66.py` : mutations de l'arbre syntaxique limitées aux lignes ajoutées depuis 67f4265 dans le
      code Python des corrections (hors tests et migrations) ; pour chaque fichier, les tests des corrections qui le
      couvrent.
- [ ] Campagne sur trois copies. Attendu : chaque mutation survivante tuée par un test nouveau (rouge sur la
      mutation, vert sur le code) ou jugée équivalente, avec sa raison au registre.

### Tâche 3 : parcours de tous les écrans avec tous les profils

- [ ] Base de démonstration neuve, parcours des listes, fiches, formulaires et pages, y compris les pages des
      corrections, avec les seize profils. Attendu : aucune anomalie ; le plus grand nombre de requêtes noté.

### Tâche 4 : rejeu à huit dates et heures

- [ ] Tests des corrections rejoués à huit dates et heures (fin d'année, passage de minuit, 29 février, fin de
      mois…). Attendu : verts à chaque date.

### Tâche 5 : mise à jour depuis 67f4265

- [ ] Base de démonstration construite avec le code de 67f4265, puis migrations et `initialiser` avec le code final,
      sous SQLite et sous PostgreSQL. Attendu : aucune perte (comptes des tables), écritures équilibrées, reprises du
      § 6 faites, parcours des écrans sans anomalie sur la base mise à jour.

### Tâche 6 : livraison

- [ ] Captures des écrans nouveaux.
- [ ] README : limites levées, nouveautés, limites restantes.
- [ ] Fusion, poussée sur `erp-kode-django`, archive, compte rendu en français.
