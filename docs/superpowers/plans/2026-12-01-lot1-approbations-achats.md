# Lot 1 — Circuit d'approbation, avenants de commande, fournisseur de demande d'achat : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : une commande validée se modifie ou s'annule par un avenant approuvé selon un circuit paramétrable, exécuté à
la dernière approbation. La demande d'achat porte un fournisseur, par défaut le fournisseur générique paramétré.

**Architecture**
- Un socle commun dans `core` porte le paramétrage des circuits, le journal des décisions et la demande abstraite
  `DemandeApprouvable`. Le service `core/approbations.py` réalise le circuit sur toute demande. Le lot 4 (immobilisations)
  le réutilisera.
- Les avenants vivent dans `achats` (modèle et `achats/avenants.py`).
- Les écrans passent par le cadre générique `core/crud.py`.

**Pile technique** : Django 5.2, SQLite, interface en français.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, §§ 5.1, 5.2.1 et 5.2.3.

## Contraintes globales

- **Langue** : tout texte visible est en français, y compris les messages d'`ErreurMetier`, les libellés et les
  historiques.
- **Règles métier** : elles sont dans les services, lèvent `core.models.ErreurMetier` et ne vérifient jamais les droits.
  Les droits sont dans les écrans : `Action(roles=…)` et `Ressource.autorise`.
- **Commandes** : toujours depuis `/home/user/erp-kode`. Tests : `python manage.py test <étiquette>`.
- **Messages de commit** : en français, terminés par :
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` et
  `Claude-Session: https://claude.ai/code/session_01FTo76ZBdvRWpjZYtJsH7Cs`.
- **Mise à jour** : une base existante doit passer par `migrate`, puis `initialiser`, sans perte.
- **Non-régression** : les 846 tests actuels restent verts.

## Points de vigilance

1. **Réception validée entre la soumission d'un avenant et sa dernière approbation**, qui fait passer une quantité de
   l'avenant sous le reçu : l'exécution reprend les contrôles, échoue proprement, et l'approbation est annulée (la
   demande reste à son étape). Test : `test_une_reception_validee_entre_temps_bloque_l_execution` (tâche 2).
2. **Commande soldée ou annulée pendant qu'un avenant attend** : l'exécution est refusée avec un message clair. Test :
   `test_avenant_refuse_si_commande_n_est_plus_validee` (tâche 2).
3. **Le demandeur ou un même approbateur sur deux étapes** : refusé. ADMIN peut se substituer à tout rôle, mais jamais
   au demandeur. Tests : `test_le_demandeur_n_approuve_pas_sa_demande` et `test_une_personne_n_approuve_qu_une_etape`
   (tâche 1).
4. **Circuit modifié pendant qu'une demande attend** : la demande suit les rôles figés à sa soumission. Test :
   `test_le_circuit_est_fige_a_la_soumission` (tâche 1).
5. **Fournisseur générique forcé par un formulaire trafiqué** (offre, commande) : refusé par le service, pas seulement
   masqué dans la liste. Tests : `test_le_generique_ne_recoit_ni_offre_ni_commande` (tâche 4).

---

### Tâche 1 : Socle du circuit d'approbation (`core`)

**Fichiers**
- Modifier `core/models.py` : modèles `CircuitApprobation`, `EtapeCircuit`, `Approbation` et `DemandeApprouvable`
  (abstrait), placés après `Soumission`.
- Créer `core/approbations.py` : services, tâche d'accueil, aides d'écran.
- Modifier `core/ecrans.py` : ressource « Circuits d'approbation ».
- Modifier `core/taches.py` : ajouter `'core.approbations'` en tête de `FOURNISSEURS`.
- Modifier `core/management/commands/initialiser.py` : circuits par défaut.
- Créer `core/templates/_circuit.html`, inclus par les fiches de demandes : étapes, étape en cours, journal des
  décisions.
- Migration : `core/migrations/0017_circuits_d_approbation.py`, générée par `makemigrations`.
- Tests : créer `core/tests_approbations.py`.

**Interfaces produites**
- `CircuitApprobation` :
  - `code` : CharField unique, choix `TYPES` = AVENANT_COMMANDE, ANNULATION_COMMANDE, ANNULATION_MISE_EN_SERVICE,
    ANNULATION_DOTATIONS.
  - `etapes` : relation inverse.
  - `__str__` : le libellé du type.
- `EtapeCircuit` : `circuit` (CASCADE), `rang` (PositiveSmallInteger), `role` (FK `auth.Group`, PROTECT). Unicité
  (`circuit`, `rang`), ordre par `rang`.
- `Approbation`, le journal :
  - `objet_type` (label_lower), `objet_id` ;
  - `etape` (rang), `role` (nom du rôle) ;
  - `utilisateur` (SET_NULL), `date` (auto) ;
  - `decision` : APPROUVEE ou REFUSEE ;
  - `commentaire`.
- `DemandeApprouvable(models.Model)`, abstrait :
  - champs :
    - `demandeur` (FK utilisateur, SET_NULL, non éditable) ;
    - `motif` (TextField « Motif de la demande ») ;
    - `statut` (BROUILLON, SOUMISE, APPROUVEE, REFUSEE ; défaut BROUILLON ; non éditable) ;
    - `etape` (PositiveSmallInteger, 0 hors circuit) ;
    - `roles_circuit` (CharField 300, rôles séparés par `|`, figés à la soumission) ;
    - `date_soumission`, `date_decision` ;
    - `motif_refus`.
  - méthodes :
    - `type_circuit() -> str` (abstraite) ;
    - `controler() -> None` : lève `ErreurMetier` ; ne fait rien par défaut ;
    - `executer(user) -> str` (abstraite) ;
    - `roles() -> list[str]` ;
    - `role_attendu() -> str | None` ;
    - `decisions()` : QuerySet `Approbation` de la demande, par date.
- `core/approbations.py` :
  - `roles_du_circuit(code: str) -> list[str]` : noms des rôles par rang. Lève `ErreurMetier("Le circuit d'approbation
    « … » n'a aucune étape : complétez-le dans le paramétrage.")` s'il est vide.
  - `soumettre(demande, user=None, data=None) -> str` : depuis BROUILLON ou REFUSEE.
    1. Appelle `demande.controler()`.
    2. Fige `roles_circuit` et met `etape = 1` et `date_soumission`. Si la demande n'a pas encore de demandeur, `user`
       le devient.
    3. Message : « Demande soumise : en attente de l'approbation de <rôle>. »
  - `reprendre(demande, user=None, data=None) -> str` : depuis SOUMISE sans aucune décision approuvée. Retour en
    BROUILLON, `etape = 0`.
  - `peut_decider(demande, user) -> bool`, vrai si les quatre conditions suivantes sont réunies :
    - la demande est SOUMISE ;
    - `user` n'est pas le demandeur ;
    - `user` n'a pas déjà approuvé une étape de cette demande ;
    - `user` a le rôle attendu, ou est ADMIN ou superutilisateur.
  - `approuver(demande, user=None, data=None) -> str`, atomique.
    1. Enregistre l'`Approbation` de l'étape.
    2. Si une étape suit : `etape += 1`, et message « Étape approuvée : en attente de <rôle suivant>. ».
    3. Sinon : `controler()` puis `executer(user)`, statut APPROUVEE, `date_decision`, et message « Demande approuvée et
       exécutée. » suivi de celui d'`executer`.
    4. Une `ErreurMetier` levée par `controler` ou `executer` annule tout : l'`Approbation` est effacée et l'étape reste
       inchangée.
  - `refuser(demande, user=None, data=None) -> str` : motif obligatoire (`data['motif']`). Statut REFUSEE, `etape = 0`,
    `motif_refus`, et `Approbation` REFUSEE.
  - `MODELES_DEMANDES: list[str]` : étiquettes `app.Modele` des demandes concrètes. La tâche 2 ajoute
    `'achats.AvenantCommande'`, et le lot 4 complétera.
  - `taches(user) -> list[tuple[str, int, str]]` : une tâche « Demandes à approuver » qui compte les demandes SOUMISE
    où `peut_decider` est vrai. Elle pointe vers la liste du premier modèle qui en a, sinon vers celle des avenants.
  - `actions_circuit(roles_demandeurs) -> list[Action]` : les quatre actions `soumettre` (primaire), `reprendre`,
    `approuver` (primaire) et `refuser` (danger, champ `motif` obligatoire).
    - `soumettre` et `reprendre` sont réservées à `roles_demandeurs`.
    - `approuver` et `refuser` ont `roles=None`, car le droit vient d'`autorise`.
    - Toutes sont visibles selon le statut.
  - `autorise_circuit(action, obj, user) -> bool` : `peut_decider` pour `approuver` et `refuser` ; vrai sinon.
- Ressource `Circuits` (slug `circuits-approbation`, groupe Paramétrage, rôles `[ADMIN]`) :
  - colonnes `code` et `etapes_resume` ;
  - lignes `Lignes('Étapes', 'etapes', ('rang', 'role'), champs=['rang', 'role'])`.
  - pas de création : `initialiser` crée les quatre circuits.

**Étapes**

- [ ] **Étape 1 : écrire les tests qui échouent** dans `core/tests_approbations.py`.
  - La classe `Base(TestCase)` lance `initialiser` dans `setUpTestData`.
  - Une demande factice `Fausse` simule les attributs du mixin :
    - `pk`, et `_meta` avec `label_lower = 'tests.fausse'` et `verbose_name = 'demande'` ;
    - `statut`, `etape`, `roles_circuit`, `demandeur_id`, `date_soumission`, `date_decision`, `motif_refus` ;
    - `type_circuit()` → `'AVENANT_COMMANDE'` ;
    - `controler()` ne fait rien, `save()` aussi ;
    - `executer(user)` incrémente `self.executee` et rend `'Fait.'` ;
    - `roles()`, `role_attendu()` et `decisions()` reprennent la logique du mixin ;
    - `demandeur` est un `User`.
  - Tests :
    - `test_circuit_par_defaut_direction_seule` : `roles_du_circuit('AVENANT_COMMANDE') == ['Direction']`.
    - `test_soumettre_fige_le_circuit_et_ouvre_l_etape_1` : statut SOUMISE, `etape == 1`, `roles() == ['Direction']`.
    - `test_le_circuit_est_fige_a_la_soumission` : ajouter une étape « Contrôle de gestion » après la soumission ;
      `roles()` reste `['Direction']`.
    - `test_deux_etapes_puis_execution` : circuit CDG puis DG. Après l'approbation CDG, `etape == 2` et
      `executee == 0` ; après l'approbation DG, statut APPROUVEE et `executee == 1`. Deux `Approbation` APPROUVEE
      existent.
    - `test_le_demandeur_n_approuve_pas_sa_demande` : un demandeur qui a le rôle Direction donne
      `peut_decider` faux.
    - `test_une_personne_n_approuve_qu_une_etape` : un utilisateur à la fois CDG et DG approuve l'étape 1, puis
      `peut_decider` est faux à l'étape 2.
    - `test_admin_se_substitue_a_tout_role` : un ADMIN, qui n'est pas le demandeur, approuve l'étape Direction.
    - `test_refus_exige_un_motif_et_remet_a_zero` : sans motif → `ErreurMetier` ; avec motif → REFUSEE, `etape == 0`,
      `motif_refus` renseigné.
    - `test_echec_d_execution_annule_l_approbation` : `executer` lève `ErreurMetier('Plus possible.')`. `approuver`
      lève, aucune `Approbation` ne reste, statut SOUMISE et `etape == 1`.
    - `test_reprendre_avant_toute_approbation_seulement` : sur un circuit à deux étapes, `reprendre` remet en brouillon
      avant toute décision, et lève `ErreurMetier` après la première approbation.
    - `test_circuit_vide_refuse_la_soumission` : on supprime les étapes ; `soumettre` lève
      `ErreurMetier("Le circuit d'approbation…")`.
    - `test_ecran_des_circuits_reserve_a_l_administration` : GET `/e/circuits-approbation/` donne 200 pour ADMIN et 403
      pour COMPTA.
- [ ] **Étape 2** : lancer `python manage.py test core.tests_approbations`. Attendu : erreurs d'import, car les modèles
  et le module n'existent pas.
- [ ] **Étape 3 : réaliser.**
  - Les modèles dans `core/models.py`, puis `python manage.py makemigrations core -n circuits_d_approbation`.
  - `core/approbations.py`, la ressource `Circuits` et `'core.approbations'` dans `FOURNISSEURS`.
  - Dans `initialiser`, chaque `CircuitApprobation.TYPES` est créé par `get_or_create`, avec une étape (rang 1,
    groupe « Direction ») s'il n'en a aucune.
  - Le gabarit `_circuit.html` reçoit `demande` et liste les étapes ; il est inclus par les fiches de demandes de la
    tâche 2.
- [ ] **Étape 4** : lancer `python manage.py test core.tests_approbations core.tests_taches core.tests_notifications`.
  Attendu : OK.
- [ ] **Étape 5 : commit** « Socle : circuits d'approbation paramétrables et demandes exécutées à la dernière
  approbation ».

### Tâche 2 : Avenants et annulations de commande (M2-1)

**Fichiers**
- Modifier `achats/models.py` :
  - statut `ANNULEE` ajouté à `CommandeAchat.STATUTS` (libellé « Annulée ») ;
  - modèles `AvenantCommande(Document, DemandeApprouvable)` (SOUCHE `AVC`) et `LigneAvenant`.
- Créer `achats/avenants.py`, qui porte les services des avenants.
- Modifier `achats/ecrans.py` :
  - nouvelle ressource `Avenants` ;
  - deux actions sur `Commandes` et lignes « Avenants » ;
  - `Receptions` : l'action `solder` est remplacée par `annuler_reliquat`.
- Modifier `achats/services.py` : supprimer `solder_reception`, remplacée par
  `avenants.demander_annulation_reliquat`.
- Modifier `core/approbations.py` : `MODELES_DEMANDES` reçoit `'achats.AvenantCommande'`.
- Modifier `core/notifications.py` : `DEMANDEURS['achats.avenantcommande'] = ('demandeur',)`.
- Modifier `initialiser.py` : souche `('AVC', 'Avenant de commande d\'achat', 'AVC-', 'AAAA', 4, 'ANNUELLE')`.
- Migration : `achats/migrations/00xx_avenants.py`.
- Tests : créer `achats/tests_avenants.py`.

**Interfaces**
- Utilisées : celles de la tâche 1 (`soumettre`, `approuver`, `refuser`, `actions_circuit`, `autorise_circuit`).
- Produites :
  - `AvenantCommande` :
    - champs : `commande` (FK, PROTECT, related `avenants`, non éditable), `nature` (MODIFICATION ou ANNULATION, non
      éditable) et `date` (défaut : le jour) ;
    - `type_circuit()` vaut `'AVENANT_COMMANDE'` ou `'ANNULATION_COMMANDE'` ;
    - `controler()` délègue à `avenants.controler_avenant(self)`, et `executer(user)` à
      `avenants.appliquer_avenant(self, user)`.
  - `LigneAvenant` :
    - champs : `avenant` (CASCADE, related `lignes`), `ligne` (FK `LigneCommande`, null, PROTECT, related
      `avenants`), `article` (FK, null, limité aux familles d'achat), `quantite`, `prix_unitaire`, `centre_cout`
      (null), et `quantite_avant` et `prix_avant` (non éditables, null pour une ligne nouvelle) ;
    - méthode `recu() -> Decimal` : vaut `ligne.quantite_recue()` pour une ligne existante, 0 sinon.
  - `achats/avenants.py` :
    - `preparer_avenant(cmd, user=None, data=None) -> str` : sur une commande VALIDEE, crée un avenant MODIFICATION en
      brouillon avec une `LigneAvenant` par ligne (valeurs actuelles). Le motif est `data['motif']`, obligatoire. Rend
      « Avenant AVC-… préparé : modifiez ses lignes puis soumettez-le. ».
    - `demander_annulation(cmd, user=None, data=None) -> str` : crée un avenant ANNULATION, chaque ligne à
      `max(recu, 0)` et au prix actuel, puis le soumet aussitôt (`approbations.soumettre`). Motif obligatoire.
    - `demander_annulation_reliquat(rec, user=None, data=None) -> str` : `demander_annulation(rec.commande, …)`, avec
      pour motif par défaut « Reliquat de <réception> non livré ».
    - `controler_avenant(av) -> None` : lève `ErreurMetier` dans les cas suivants.

      | Cas | Message |
      |---|---|
      | Commande non VALIDEE | « La commande <n°> n'est plus en cours de réception : l'avenant ne s'applique plus. » |
      | Autre avenant ouvert sur la commande | « Un avenant est déjà en cours sur cette commande : <n°>. » |
      | Quantité sous le reçu | « <article> : <q> est inférieur aux <r> déjà reçus. » |
      | Prix changé sur une ligne déjà reçue | « <article> : le prix ne change plus, une partie est déjà reçue. » |
      | MODIFICATION qui ne change rien | « L'avenant ne change rien à la commande. » |
      | Ligne nouvelle sans article, ou quantité ou prix nul | (message de saisie) |
      | Dépassement CAPEX | même message et même paramètre `CAPEX_DEPASSEMENT` que `valider_commande` |
      | MODIFICATION avec dossier d'import VALIDE | « Le dossier d'import est validé : seule l'annulation du reste est possible. » |
      | Commande liée à un ordre de travail, une affectation du parc, un contrat de maintenance ou un événement logistique | « Cette commande se gère depuis <module> : … » |

    - `appliquer_avenant(av, user) -> str` : met à jour les lignes, crée les lignes nouvelles et ajuste les réceptions
      A_RECEVOIR (§ 5.2.1 de la conception).
      - Statut de la commande : SOLDEE si plus rien n'est attendu et qu'une réception est validée ; ANNULEE si rien n'a
        été reçu et que toutes les quantités sont nulles ; sinon VALIDEE.
      - Écrit l'historique « Avenant AVC-… appliqué » sur la commande.
      - Rend « Commande <n°> mise à jour. » ou « Commande <n°> annulée. ».
- Écrans :
  - `Commandes` reçoit :
    - les actions `avenant` (« Préparer un avenant », champ motif) et `annuler` (« Demander l'annulation du reste »,
      champ motif, confirmation), pour `ACHETEURS`, visibles si VALIDEE et sans avenant ouvert ;
    - un tableau `Lignes('Avenants', 'avenants', ('numero', 'date', 'nature', 'statut', 'etape'))`.
  - `Avenants` (slug `avenants-commande`) :
    - fiche : `numero`, `commande`, `nature`, `date`, `motif`, `demandeur` et `statut` ;
    - lignes « Lignes de l'avenant » : `article`, `quantite_avant`, `quantite`, `prix_avant`, `prix_unitaire`,
      `recu` et `centre_cout`. Elles sont éditables en BROUILLON ou REFUSEE pour une MODIFICATION ; l'ajout de ligne
      est permis ; l'article ne change pas sur une ligne existante (`formulaire_ligne`) ;
    - `actions = actions_circuit(ACHETEURS)` et `autorise = autorise_circuit` ;
    - gabarit `_circuit.html` ;
    - `lecteurs` : `[COMPTA, MAGASIN, DG, CDG]`.

**Tests** (`achats/tests_avenants.py`)
- Données : `initialiser --demo`, puis une commande VALIDEE de deux lignes (A : 10 × 1 000 ; B : 4 × 2 500), réception
  ENTREPOT A_RECEVOIR. Une aide `approuver_par_dg(av)` crée un utilisateur Direction et approuve.

| Test | Ce qu'il vérifie |
|---|---|
| `test_avenant_modifie_quantites_prix_et_ajoute_une_ligne` | A passe à 15, B passe à 3 × 2 600, une ligne C de 2 × 500 est ajoutée. Après soumission et approbation : lignes à jour ; attendus de la réception 15 et 3 ; une réception pour C (ENTREPOT, ou TRAVAUX pour un service) ; commande VALIDEE. |
| `test_rien_ne_change_avant_la_derniere_approbation` | Sur un circuit CDG puis DG, après l'approbation CDG, les lignes de la commande sont inchangées. |
| `test_quantite_sous_le_recu_refusee` | Réception partielle de A pour 6, puis avenant A = 5 → `ErreurMetier` à la soumission. |
| `test_prix_fige_si_une_partie_est_recue` | Même situation : changer le prix de A est refusé, changer celui de B est accepté. |
| `test_une_reception_validee_entre_temps_bloque_l_execution` | Avenant A = 8 soumis, puis réception de 10 pour A validée avant l'approbation. `approuver` lève, l'avenant reste SOUMISE à l'étape 1, aucune `Approbation` ne reste. |
| `test_avenant_refuse_si_commande_n_est_plus_validee` | Commande SOLDEE avant l'approbation → `ErreurMetier`. |
| `test_annulation_sans_reception_annule_la_commande` | Après approbation : statut ANNULEE, plus aucune réception A_RECEVOIR. Une commande CAPEX annulée sort de `bon.engage()`. |
| `test_annulation_du_reliquat_solde_la_commande` | Réception partielle validée, puis action `annuler_reliquat` sur la réception restante et approbation → commande SOLDEE, quantités de commande = reçu. |
| `test_un_seul_avenant_ouvert_par_commande` | Second `preparer_avenant` → `ErreurMetier`. |
| `test_avenant_interdit_sur_commande_de_maintenance` | Commande avec `contrat_maintenance` → `ErreurMetier` qui nomme le module. |
| `test_modification_interdite_apres_dossier_d_import_valide` | MODIFICATION refusée, ANNULATION acceptée. |
| `test_ecrans_avenant` | Fiche de la commande VALIDEE : les deux actions apparaissent pour ACHATS, pas pour MAGASIN. Fiche de l'avenant : 200, montre le circuit. Le magasinier ne voit plus l'action « Abandonner ce reliquat ». |

**Étapes**
- [ ] **Étape 1 : écrire les tests ci-dessus.**
- [ ] **Étape 2** : `python manage.py test achats.tests_avenants`. Attendu : échec, les modèles n'existent pas.
- [ ] **Étape 3 : réaliser** les modèles et la migration, `achats/avenants.py`, les écrans, la souche,
  `DEMANDEURS` et `MODELES_DEMANDES`. Supprimer `solder_reception`, puis adapter les tests existants qui l'appellent
  (`grep -rn solder_reception`) au nouveau chemin.
- [ ] **Étape 4** : `python manage.py test achats core.tests_approbations core.tests_notifications gestion`. Attendu :
  OK.
- [ ] **Étape 5 : commit** « Achats : avenants et annulation des commandes validées par circuit d'approbation ».

### Tâche 3 : Bon de commande imprimable

**Fichiers**
- Modifier `achats/views.py` : `commande_imprimer(request, pk)`.
- Créer `achats/templates/achats/commande.html`, qui étend `impression.html`.
- Modifier `kode/urls.py` : `path('achats/commande/<int:pk>/imprimer/', av.commande_imprimer,
  name='commande_imprimer')`.
- Modifier `achats/ecrans.py` : lien « Imprimer le bon de commande » dans `Commandes.liens` pour une commande VALIDEE,
  SOLDEE ou ANNULEE.

**Interface** : rôles `[ACHATS, ADMIN, DG, COMPTA, MAGASIN]`. Une commande BROUILLON, SOUMISE ou REFUSEE donne 404.

**Contenu** : en-tête de l'entreprise, fournisseur, conditions, entrepôt de livraison, lignes en vigueur (article,
quantité, prix, montant), total en devise, puis « Avenants appliqués : AVC-… du jj/mm/aaaa — motif ».

**Tests** (dans `achats/tests_avenants.py`)
- `test_bon_de_commande_imprimable_cite_ses_avenants` : après un avenant appliqué, la page vaut 200 et contient le
  numéro de commande, le nom du fournisseur et le numéro de l'avenant. Une commande BROUILLON donne 404.

**Étapes**
- [ ] Écrire le test.
- [ ] Le voir échouer.
- [ ] Réaliser.
- [ ] `python manage.py test achats.tests_avenants`. Attendu : OK.
- [ ] Commit « Achats : bon de commande imprimable ».

### Tâche 4 : Fournisseur de demande d'achat (M2-3)

**Fichiers**
- Modifier `core/models.py` : `PARAMS_DEFAUT['FOURNISSEUR_DEMANDE_ACHAT'] = ('Fournisseur générique des demandes
  d\'achat (code du fournisseur)', '')`.
- Modifier `achats/models.py` :
  - `DemandeAchat.fournisseur` : FK Tiers, `null=True`, `blank=False`, PROTECT, limitée à `{'type': 'FRAIS_GENERAUX'}`,
    libellé « Fournisseur de la demande », aide « Par défaut le fournisseur générique ; l'appel d'offres désigne le
    fournisseur retenu. » ;
  - fonction `fournisseur_generique() -> Tiers | None`, qui lit le paramètre ;
  - `DemandeAchat.save()` met le fournisseur générique si `fournisseur_id` est vide.
- Modifier `achats/services.py` :
  - `approuver_demande` : après le signal, si la demande est toujours APPROUVEE, que son fournisseur n'est pas le
    générique et qu'aucune offre n'existe pour lui, elle crée `Offre(demande, fournisseur, date=jour, conditions=...)`
    et appelle `preparer_offre`. Message : « Demande approuvée : l'offre de <fournisseur> est préparée, complétez ses
    prix. »
  - `retenir_offre` et `soumettre_commande` refusent le générique (`ErreurMetier`).
- Modifier `achats/models.py`, `Offre.clean()` : refuse le générique.
- Modifier `achats/ecrans.py` :
  - `Demandes` : `fournisseur` dans `champs`, `colonnes` et `sections`, avec la valeur par défaut dans `initial` ;
  - `Offres.formulaire` et `Commandes.formulaire` : générique exclu de la liste des fournisseurs.
- Modifier `compta/views.py` : générique exclu de la liste des fournisseurs de « Réceptions à facturer ».
- Modifier `initialiser.py` : `Tiers` « Fournisseur à désigner (demande d'achat) » (FRAIS_GENERAUX, `get_or_create`
  par nom). Le paramètre prend son code s'il est vide, et `DemandeAchat.objects.filter(fournisseur=None)` reçoit le
  générique.
- Migration : `achats/migrations/00xx_fournisseur_demande.py`.
- Tests : créer `achats/tests_demandes.py`.

**Tests**

| Test | Ce qu'il vérifie |
|---|---|
| `test_la_demande_prend_le_fournisseur_generique_par_defaut` | Une `DemandeAchat` créée sans fournisseur porte le générique, et le paramètre égale son code. |
| `test_le_generique_ne_recoit_ni_offre_ni_commande` | `Offre(...).full_clean()` sur le générique → `ValidationError`. Une commande au générique, soumise par `soumettre_commande` → `ErreurMetier`. Un POST forcé sur `/e/offres/nouveau/` avec le générique ne crée aucune offre. |
| `test_demande_avec_vrai_fournisseur_prepare_son_offre` | Une demande au fournisseur CFAO, approuvée, porte une offre CFAO avec une ligne de prix par article. |
| `test_formulaire_de_demande_propose_le_generique` | GET `/e/demandes-achat/nouveau/` contient le nom du générique, sélectionné. |
| `test_mise_a_jour_affecte_le_generique_aux_anciennes_demandes` | Après `DemandeAchat.objects.update(fournisseur=None)` puis `initialiser`, toutes portent le générique. |

**Étapes**
- [ ] Écrire les tests.
- [ ] Les voir échouer.
- [ ] Réaliser, migration comprise.
- [ ] `python manage.py test achats compta.tests`. Attendu : OK.
- [ ] Commit « Achats : fournisseur de demande d'achat paramétrable ».

### Tâche 5 : Démonstration, documentation et vérification du lot

**Fichiers**
- Modifier `core/management/commands/initialiser.py`, dans `demo_achats` :
  - la commande CFAO reçoit un avenant appliqué : +6 roulements, motif « Besoin révisé par la maintenance » ;
  - la commande d'import reçoit une demande d'annulation du reste, laissée SOUMISE, motif « Fournisseur en rupture ».
- Modifier `README.md` :
  - module 2 : avenants, annulation, circuit, bon de commande, fournisseur générique ;
  - « Choix » : circuits d'approbation ;
  - limites de M2-1 et M2-3 retirées ;
  - nouvelle limite : les frais d'approche de la partie annulée d'une commande d'import ne sont pas reventilés.
- Modifier la conception, § 5.2.1 : remplacer la puce « Modules 10 et 11 » par « Les commandes nées des modules 10, 11
  et 5 sont refusées par le contrôle d'avenant ; ces modules n'ont donc rien à changer ».

**Étapes**
- [ ] **Étape 1** : `python manage.py test --parallel 4` sur une copie figée. Attendu : OK, 846 tests + ceux du lot.
- [ ] **Étape 2** : régénérer la base de démonstration et parcourir tous les écrans avec les 16 profils
  (`parcoursC.py`). Attendu : 0 anomalie, et les pages `/e/avenants-commande/…`, `/e/circuits-approbation/` et
  `/achats/commande/<pk>/imprimer/` vues.
- [ ] **Étape 3** : `python manage.py makemigrations --check --dry-run`. Attendu : « No changes detected ».
- [ ] **Étape 4** : commit « Lot 1 : démonstration et documentation », puis
  `git checkout erp-kode-django && git merge --ff-only master && git push -u origin erp-kode-django && git checkout
  master`, et vérifier avec `git ls-remote` que la branche Odoo est inchangée.
