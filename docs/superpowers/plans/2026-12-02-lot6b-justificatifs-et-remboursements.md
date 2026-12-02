# Lot 6b — Justificatifs par ligne et remboursement en plusieurs fois : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : les corrections M6-2 et M6-3. Un justificatif se joint à chaque dépense d'une note de frais. Un
remboursement peut ne payer qu'une partie de ce qui reste dû sur une note, et ce reste remplace le total partout où
l'ERP raisonne sur ce qui est à payer.

**Architecture** :
- Le cadre des écrans apprend les pièces jointes de ligne, `Lignes(pieces=True)` :
  - un champ fichier « Justificatif » sur le formulaire de ligne ;
  - une colonne de liens au tableau ;
  - un téléchargement contrôlé par l'écran parent.
- Le remboursement porte des lignes `LigneRemboursement(remboursement, note, montant)` au lieu du lien unique
  `NoteFrais.remboursement`.
- La note calcule `rembourse()` (lignes des remboursements payés) et `reste()`.
- Une fonction `dues()` donne les notes à rembourser. La tâche, la page, le compte du collaborateur, la préparation et
  le planning lisent leur reste.

**Pile technique** : Django 5.2, SQLite.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.6.2, § 5.6.3 et § 6.

## Contraintes globales

- **Cadre** : écrans par `core/crud.py` (`Ressource`, `Action`, `Lignes`, `page`) ; les règles lèvent `ErreurMetier`.
- **Montants** : dans la devise de tenue. Un montant saisi s'arrondit par `arrondi`, un message l'écrit par
  `montant_affiche` (règle R3 du lot 6a).
- **Une migration par application** (R7) : `frais/migrations/0004_justificatifs_et_remboursements.py`, créée à la
  tâche 1, régénérée à la tâche 2 puis complétée à la main de son `RunPython`.
- **Notes de mission** : inchangées. Elles ne reçoivent jamais de ligne de remboursement ; le décompte de la mission
  les solde.
- **Hors périmètre** : plafonds par catégorie et indemnités kilométriques (§ 2).
- **Non-régression** :
  - la suite après la fusion du lot 6a (1167 tests) reste verte ;
  - un test qui lit `NoteFrais.remboursement`, `RemboursementFrais.notes` ou `retirer_note`, ou un montant de la
    démonstration qui change, se met à jour ; chaque mise à jour est notée au registre.
- **Commandes** :
  - elles se lancent depuis `/home/user/erp-kode-lot6b` ;
  - `exemples/*.csv`, régénérés par la démonstration, se restaurent par `git checkout -- exemples/` avant chaque
    commit ;
  - les commits sont rédigés en français et se terminent par les deux lignes d'attribution.
- **Tests** :
  - `frais/tests_justificatifs.py` (tâche 1) ; il importe `Base` et `utilisateur` de `frais/tests.py`, qui n'ont pas de
    test propre ;
  - `frais/tests.py`, classes `Remboursement`, `EcranDuRemboursement` et `Ecrans` (tâches 2 et 3) ;
  - `frais/tests_mise_a_jour.py` (tâche 2).

## Points de vigilance (Review Focus)

1. **Confidentialité** : le justificatif d'une dépense ne se télécharge que par qui voit la note : refusé à un autre
   salarié, et au responsable tant que la note est en brouillon. Test :
   `test_le_justificatif_d_une_depense_suit_la_confidentialite_de_la_note` (tâche 1).
2. **Fichier refusé** (format, taille) : la dépense n'est ni créée ni modifiée, et le message « Justificatif : … » le
   dit. Tests : `test_un_justificatif_refuse_ne_cree_pas_la_depense`,
   `test_la_modification_d_une_depense_joint_un_justificatif` (tâche 1).
3. **Deux remboursements pour la même note**, validés l'un après l'autre : le second est refusé, jamais plus que le
   total n'est payé. Test : `test_la_validation_relit_le_reste_de_chaque_note` (tâche 2).
4. **Montant partiel avec décimales** : en XOF, 10 000,4 devient 10 000 ; le montant ne dépasse jamais le reste. Test :
   `test_un_montant_ne_depasse_jamais_le_reste` (tâche 2).
5. **Reste nul ou non** : un paiement qui solde la note la lettre et la passe REMBOURSEE ; un paiement partiel ne
   lettre rien et la laisse COMPTABILISEE, au planning et dans les tâches pour son reste. Tests :
   `test_un_remboursement_partiel_laisse_le_reste_du`, `test_le_reste_du_remplace_le_total_partout` (tâche 2).

---

### Task 1: Justificatifs par ligne (§ 5.6.2)

**Files:**
- Modify: `core/crud.py`
  - **`Lignes`** : paramètre `pieces=False`, attribut `pieces` (chaque ligne reçoit ses justificatifs).
  - **`controle_fichier(fichier) -> str`** : le message d'erreur, ou `''` si le fichier est accepté. Les messages sont
    ceux de `piece_ajouter`, qui l'emploie désormais :
    - « Format non accepté. Formats autorisés : <formats séparés par « , »>. » ;
    - « Fichier trop volumineux (15 Mo au plus). ».
  - **`formulaire_de_ligne(l, modele, *args, **kwargs)`** : le formulaire de `fabrique(modele, l.champs)`. Avec
    `l.pieces`, il reçoit un champ `piece` : `forms.FileField(label='Justificatif', required=False)`, validé par
    `controle_fichier`. Il sert dans `detail`, `ligne_ajouter` et `ligne_modifier`.
  - **`ligne_ajouter`** lit `request.FILES` ; **`ligne_modifier`** lit `request.FILES or None`. Après
    `form.save()`, chacune appelle `joindre_a_la_ligne(request, fiche, ligne, fichier)`.
  - **`joindre_a_la_ligne`** : sans fichier, rien. Sinon :
    - `PieceJointe(objet_type=ligne._meta.label, objet_id=ligne.pk, fichier, auteur=request.user,
      libelle=fichier.name, type_piece='AUTRE')` ;
    - `journaliser(request.user, fiche, 'Pièce jointe ajoutée', f'{fichier.name} — {ligne}')`.
  - **`ligne_supprimer`** : avec `l.pieces`, les pièces de la ligne partent avec elle.
  - **`detail`** : chaque tableau reçoit `'pieces'`. Avec `l.pieces`, c'est `{pk de ligne: [pièces]}`, lu en une
    requête pour les lignes affichées ; sinon `None`. Les tuples de `objets` ne changent pas.
  - **`fiche_de_piece(piece) -> (Ressource, pk) | None`**, employée par `piece_telecharger`, qui garde ensuite le même
    contrôle (`peut_voir`, puis `queryset`). Elle cherche :
    - d'abord un écran à pièces dont le modèle est celui de la pièce ;
    - sinon un écran dont un `Lignes(pieces=True)` porte ce modèle. Le pk de la fiche se lit par la clé de la ligne
      vers elle : `rel = r.modele._meta.get_field(l.attr)`, puis `rel.field.attname` sur la ligne.
- Modify: `core/templates/detail.html`
  - le formulaire d'ajout de ligne prend `enctype="multipart/form-data"` quand `t.form.is_multipart` ;
  - quand `t.pieces` n'est pas `None`, une colonne « Justificatifs » montre un lien `piece_telecharger` par pièce (son
    libellé), ou « — ».
- Modify: `core/models.py` : `PARAMS_DEFAUT['NDF_JUSTIFICATIF_PAR_LIGNE'] = ('Notes de frais — un justificatif exigé par
  dépense (OUI ou NON)', 'NON')`.
- Modify: `frais/models.py` : `DepenseFrais.justificatif` prend le libellé « N° du justificatif » et l'aide « N° du
  reçu, du ticket ou de la facture. ». Le nom « Justificatif » revient au fichier.
- Modify: `frais/services.py`, `soumettre` :
  - **compte des pièces** : celles de la note plus celles de ses dépenses. Le message devient « Joignez au moins <n>
    justificatif(s) à la note ou à ses dépenses avant de la soumettre. » ;
  - **`NDF_JUSTIFICATIF_PAR_LIGNE`** à OUI (`param_texte(...).upper() == 'OUI'`) : chaque dépense doit avoir une
    pièce, sinon « Joignez le justificatif de chaque dépense avant de soumettre la note. Sans justificatif : « Hôtel »,
    « Taxi ». » (libellés dans l'ordre des dépenses).
- Modify: `frais/ecrans.py` : `Lignes('Dépenses', …, pieces=True)`.
- Create: `frais/migrations/0004_justificatifs_et_remboursements.py` (`makemigrations frais --name
  justificatifs_et_remboursements`).
- Test: `frais/tests_justificatifs.py`, classes `Soumission(Base)` et `Ecrans(Base)`. Les écrans se jouent connecté en
  Koffi. La dépense s'ajoute par `POST /e/notes-frais/<pk>/lignes/depenses/ajouter/`, champs préfixés `depenses-`, dont
  `depenses-piece`.

**Interfaces:**
- Produces: `Lignes(pieces=True)`, `controle_fichier`, `formulaire_de_ligne`, `joindre_a_la_ligne`, `fiche_de_piece` ;
  la clé `'pieces'` des tableaux de `detail` ; le paramètre `NDF_JUSTIFICATIF_PAR_LIGNE`.

- [ ] **Step 1: Write the failing tests**
  - **`Soumission.test_les_justificatifs_des_depenses_comptent_pour_la_soumission`** :
    - `self.note()` sans pièce → `ErreurMetier` « Joignez au moins 1 justificatif(s) à la note ou à ses dépenses avant
      de la soumettre. » ;
    - une `PieceJointe` sur sa dépense → `soumettre` passe, statut SOUMISE.
  - **`Soumission.test_le_parametre_exige_un_justificatif_par_depense`** :
    - `initialiser` a créé le paramètre à « NON » ;
    - à « OUI », une note justifiée au niveau de la note, avec « Plein » (pièce) et « Hôtel » (sans pièce) →
      « Joignez le justificatif de chaque dépense avant de soumettre la note. Sans justificatif : « Hôtel ». » ;
    - une pièce sur l'hôtel → SOUMISE.
  - **`Ecrans.test_la_depense_se_saisit_avec_son_justificatif`** :
    - le formulaire d'ajout a `justificatif` (« N° du justificatif ») et `piece` (« Justificatif »), et la page
      contient `enctype="multipart/form-data" action="/e/notes-frais/<pk>/lignes/depenses/ajouter/"` ;
    - un POST avec `taxi.pdf` crée la dépense « Taxi » et sa pièce (libellé « taxi.pdf », auteur Koffi) ;
    - l'historique de la note porte « Pièce jointe ajoutée » ;
    - la fiche contient `<a href="/pieces/<pk>/">taxi.pdf</a>`.
  - **`Ecrans.test_un_justificatif_refuse_ne_cree_pas_la_depense`** : `taxi.exe` → aucune dépense « Taxi » ; message
    « Justificatif : Format non accepté. Formats autorisés : pdf, jpg, jpeg, png, doc, docx, xls, xlsx, csv. ».
  - **`Ecrans.test_la_modification_d_une_depense_joint_un_justificatif`** : la page de modification contient
    `enctype="multipart/form-data"` ; un POST avec `hotel.pdf` joint la pièce à cette dépense.
  - **`Ecrans.test_le_justificatif_d_une_depense_suit_la_confidentialite_de_la_note`** :
    - `GET /pieces/<pk>/` d'une pièce de dépense : Koffi 200, un autre salarié sans lien 403 ;
    - le responsable : 403 tant que la note est en brouillon, 200 une fois soumise.
  - **`Ecrans.test_retirer_une_depense_retire_ses_justificatifs`** : après le POST de suppression de la ligne, plus
    aucune `PieceJointe` `frais.DepenseFrais` de ce pk.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test frais.tests_justificatifs`
Expected: FAIL / ERROR — ancien message, `Parametre.DoesNotExist`, pas de champ `piece`, téléchargement refusé (403).

- [ ] **Step 3: Implement** as the Files say, puis
  `python manage.py makemigrations frais --name justificatifs_et_remboursements`.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test frais core && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Notes de frais : un justificatif par dépense ».

---

### Task 2: Remboursement en plusieurs fois (§ 5.6.3)

**Files:**
- Modify: `frais/models.py`
  - **`LigneRemboursement`** :
    - `remboursement` : FK `RemboursementFrais`, CASCADE, `related_name='lignes'` ;
    - `note` : FK `NoteFrais`, PROTECT, `related_name='lignes_remboursement'`, « Note de frais » ;
    - `montant` : « Montant remboursé », 14 chiffres, 2 décimales ;
    - Meta : « Note remboursée » / « Notes remboursées », ordre `id`, unicité (remboursement, note).
    - `clean()` arrondit `montant` (`arrondi`), puis le refuse s'il est nul ou négatif : « Le montant remboursé doit
      être positif. ». Au-delà de `note.reste()` : « Le montant ne dépasse pas le reste à rembourser de la note :
      <montant_affiche(reste)>. ».
  - **`NoteFrais`** :
    - le champ `remboursement` disparaît ;
    - `rembourse()` (« Déjà remboursé ») : somme des lignes dont le remboursement est VALIDE, lue par
      `lignes_remboursement.all()` pour profiter du préchargement ;
    - `reste()` (« Reste à rembourser ») : 0 pour une note REMBOURSEE (une note de mission soldée à son décompte),
      sinon `total() − rembourse()` ;
    - `en_preparation()` : le remboursement BROUILLON qui porte la note, ou `None`.
  - **`RemboursementFrais.total()`** : somme des montants de ses lignes.
- Regenerate: `frais/migrations/0004_justificatifs_et_remboursements.py`. Après `makemigrations`, insérer à la main
  `RunPython(lignes_des_remboursements, liens_des_remboursements)` entre `CreateModel` et `RemoveField` :
  - `lignes_des_remboursements` : chaque note qui a un `remboursement` en devient une ligne, pour la somme des
    `montant` de ses dépenses ;
  - `liens_des_remboursements` (retour arrière) : la note reprend le lien de sa dernière ligne.
- Modify: `frais/services.py`
  - **`dues(**filtres)`** : les notes COMPTABILISEE hors mission, préchargées (`depenses`,
    `lignes_remboursement__remboursement`).
  - **`taches`** : « Notes de frais à rembourser » compte `dues()`, comme la page.
  - **`compte_collaborateur`** : `du` est la somme des `reste()` de `dues(collaborateur=…)`.
  - **`a_rembourser`** : groupe `dues()` par collaborateur ; son `total` est la somme des restes.
  - **`liberer_notes_etrangeres`** : supprime les lignes dont la note n'est pas au collaborateur du remboursement.
  - **`rattacher_notes`** :
    - crée une ligne, montant = `reste()`, pour chaque note due du collaborateur au reste positif ;
    - écarte les notes déjà portées par un remboursement BROUILLON, celui-ci compris ;
    - rend « <n> note(s) reprise(s) sur le remboursement. ».
  - **`retirer_note`** disparaît : la ligne se retire par la suppression de ligne du cadre.
  - **`valider_remboursement`** (atomique) :
    - les contrôles actuels restent : statut, au moins une ligne (« … aucune note … »), même collaborateur, devise de
      la trésorerie ;
    - les notes des lignes sont lues `select_for_update()` ;
    - chaque ligne relit `reste = note.reste()` :
      - reste nul → « La note <numéro> est déjà entièrement remboursée : retirez-la de ce remboursement. » ;
      - montant au-delà du reste → « La note <numéro> ne doit plus que <montant_affiche(reste)> au collaborateur :
        ramenez sa ligne à ce montant. » ;
    - une écriture `REMBOURSEMENT_FRAIS` par ligne, pour son montant, pièce = numéro de la note, au débit du
      `compte_porteur` de la dette ;
    - si montant = reste : la note passe REMBOURSEE et `lettrer(collaborateur, note.numero)` ;
    - un seul `mouvement_tresorerie` pour le total ; le remboursement passe VALIDE ;
    - message : « <total> remboursés à <nom> pour <n> note(s). ». Si des notes gardent un reste, il est suivi de
      « Restent dus : <numéro> (<reste>), … ».
- Modify: `frais/ecrans.py`
  - **`Remboursements`** :
    - `Lignes('Notes remboursées', 'lignes', ('note', 'note__date', 'note__objet', 'note__total', 'montant'),
      champs=['montant'], editable=lambda r: r.statut == 'BROUILLON', ajout=False, prefetch=('note__depenses',))` ;
    - l'action « Retirer » disparaît (le cadre retire une ligne) ;
    - `apres_enregistrement` teste `obj.lignes.exists()`.
  - **`Notes`** :
    - « Suivi » perd `remboursement` ;
    - `sections_pour(obj)` ajoute, après « Montants », la section « Remboursement » (`rembourse`, `reste`) pour une
      note COMPTABILISEE ou REMBOURSEE hors mission ;
    - nouvelle `Lignes('Remboursements', 'lignes_remboursement', ('remboursement', 'remboursement__date',
      'remboursement__statut', 'montant'))`, en lecture seule ;
    - lien « Rembourser » : note COMPTABILISEE, hors mission, sans `en_preparation()`.
- Modify: `frais/templates/frais/a_rembourser.html` : colonnes « Montant de la note » et « Reste à rembourser » ; « en
  préparation » vient de `n.en_preparation`.
- Modify: `compta/services.py`, `flux_prevus` : les notes de `dues()`, pour leur `reste()`.
- Test:
  - `frais/tests.py`, classe `Remboursement` : tests existants mis à jour, puis tests nouveaux ;
  - `frais/tests.py`, classe `EcranDuRemboursement(Base)`, connecté en comptable
    (`utilisateur('fatou', 'Comptabilité')`) ;
  - `frais/tests_mise_a_jour.py`, classe `MiseAJour(TransactionTestCase)`, `serialized_rollback = True`, par
    `MigrationExecutor`.

**Interfaces:**
- Consumes: tâche 1 (`Lignes`, suppression de ligne du cadre).
- Produces: `LigneRemboursement`, `NoteFrais.rembourse()`, `reste()`, `en_preparation()`, `frais.services.dues()` ;
  `rattacher_notes(remboursement)` et `valider_remboursement(remboursement, user)` gardent leur signature.

- [ ] **Step 1: Update the existing tests** of `Remboursement`. Helper `lignes(r)` = `[(l.note, l.montant) for l in
  r.lignes.order_by('id')]`.
  - `test_un_seul_paiement_solde_les_notes_du_collaborateur` : `lignes(r)` = `[(plein, 30000), (sejour, 118000)]`.
  - `test_seules_les_notes_comptabilisees_du_collaborateur_sont_reprises` : `lignes` des deux remboursements
    `[(a_payer, 30000)]` et `[]`.
  - `test_une_note_se_retire_d_un_remboursement_en_preparation` : la ligne se supprime
    (`r.lignes.get(note=retiree).delete()`). Le refus sur un remboursement validé passe au test d'écran.
  - `test_un_remboursement_ne_paie_que_les_notes_de_son_collaborateur` : à la fin, aucune `LigneRemboursement` et
    aucun mouvement.

- [ ] **Step 2: Write the failing tests**
  - **`test_un_remboursement_partiel_laisse_le_reste_du`** (note de 30 000) :
    - le premier remboursement ramené à 10 000 se valide avec le message « <10 000> remboursés à Koffi Yao pour 1
      note(s). Restent dus : <numéro> (<20 000>). » ;
    - la note : (COMPTABILISEE, `rembourse()` 10 000, `reste()` 20 000) ;
    - solde 4286 de Koffi : −20 000, aucune ligne 4286 lettrée, mouvement −10 000 ;
    - le second remboursement reprend `[(note, 20000)]`, puis se valide avec « <20 000> remboursés à Koffi Yao pour 1
      note(s). » ;
    - la note est REMBOURSEE, son reste vaut 0, le solde 4286 est nul et ses trois lignes sont lettrées ;
    - deux écritures sur le 521 portent le numéro de la note.
  - **`test_un_montant_ne_depasse_jamais_le_reste`** (reste de 20 000 après un paiement de 10 000), par
    `full_clean()` de la ligne :
    - 20 001 → erreur sur `montant`, « Le montant ne dépasse pas le reste à rembourser de la note : <20 000>. » ;
    - 0 → « Le montant remboursé doit être positif. » ;
    - 10 000,4 → `montant` 10 000.
  - **`test_la_validation_relit_le_reste_de_chaque_note`** :
    - deux remboursements portant la même note de 30 000, le second par `LigneRemboursement.objects.create` : le
      premier validé, le second est refusé par « La note <numéro> est déjà entièrement remboursée : retirez-la de ce
      remboursement. » ; un seul mouvement ;
    - une autre note de 30 000, payée 10 000, puis portée par une ligne de 30 000 → « La note <numéro> ne doit plus que
      <20 000> au collaborateur : ramenez sa ligne à ce montant. ».
  - **`test_le_reste_du_remplace_le_total_partout`** (une note de 30 000 payée 10 000, une de 118 000) :
    - `a_rembourser()` : un collaborateur, deux notes, total 138 000 ;
    - `compte_collaborateur(koffi)['du']` : 138 000 ;
    - les montants de `flux_prevus(date(2026, 3, 21))` : 20 000 et 118 000 ;
    - les tâches d'un comptable : « Notes de frais à rembourser » vaut 2.
  - **`EcranDuRemboursement.test_le_comptable_baisse_un_montant_ou_retire_une_note`** :
    - le remboursement est créé par `POST /e/remboursements-frais/nouveau/` → lignes plein 30 000 et séjour 118 000 ;
      la fiche n'a pas de formulaire d'ajout ;
    - le séjour modifié à 118 001 (`.../lignes/lignes/<pk>/modifier/`) → page 200 avec « reste à rembourser de la
      note », la base inchangée ; puis à 50 000 → redirection, montant 50 000 ;
    - la ligne du plein supprimée, le paiement validé par l'écran → séjour COMPTABILISEE, reste 68 000 ;
    - la fiche du séjour contient « Reste à rembourser », `nombre(68000)`, le numéro du remboursement et le lien
      `?collaborateur=<pk de Koffi>` ;
    - supprimer la ligne restante du remboursement validé → 403.
  - **`MiseAJour.test_chaque_lien_devient_une_ligne_pour_le_total_de_la_note`** :
    - `initialiser`, puis un salarié créé par le modèle courant ;
    - migrer `frais` à `0003_depenses_en_devises` ;
    - par les modèles historiques, un remboursement VALIDE portant une note REMBOURSEE de 30 000 + 118 000, un
      BROUILLON portant une note de 5 000, et une note de 7 000 sans remboursement ;
    - migrer à `0004_justificatifs_et_remboursements` (nouvel exécuteur) → lignes
      `[(RBF payé, note 1, 148000), (RBF en préparation, note 2, 5000)]` ;
    - restes, par les modèles courants : 0, 5 000 et 7 000 ;
    - en fin de test, la base revient aux dernières migrations.

- [ ] **Step 3: Run them to verify they fail**

Run: `python manage.py test frais.tests.Remboursement frais.tests.EcranDuRemboursement frais.tests_mise_a_jour`
Expected: ERROR — `LigneRemboursement` et `RemboursementFrais.lignes` inconnus, migration 0004 sans ligne.

- [ ] **Step 4: Implement** as the Files say : modèle, migration régénérée et complétée, services, écrans, gabarit,
  planning.

- [ ] **Step 5: Run the tests and the suite**

Run: `python manage.py makemigrations --check --dry-run && python manage.py test frais rh compta core`, puis
`python manage.py test --parallel 4`
Expected: « No changes detected », puis PASS.

- [ ] **Step 6: Commit** — « Notes de frais : remboursement en plusieurs fois, sur le reste dû ».

---

### Task 3: Démonstration et documentation (§ 6)

**Files:**
- Modify: `core/management/commands/initialiser.py`, `demo_frais`, note de Serge « Mission au port d'Abidjan —
  embarquement » :
  - **justificatifs** : une pièce par dépense, libellée « Reçu n° <i> », au lieu de la pièce de la note. L'aide
    `note()` reçoit `par_ligne=False`.
  - **premier paiement** : VALIDE, par virement sur le compte de la devise de tenue au mode par défaut VIREMENT, à
    `jour(8)`, référence « VIR-SERGE-1 ». Montant : le total moins l'envoi express payé en euros (82 000 en XOF).
  - **second paiement** : en préparation à `jour(12)`, repris par `rattacher_notes`, pour le reste (29 997 en XOF).
- Modify: `README.md`
  - **démonstration** (§ « Pour les notes de frais ») : « une comptabilisée, remboursée en partie, dont le reste est
    en préparation » ;
  - **module 6, saisie** : justificatifs joints à la note ou à chaque dépense, et `NDF_JUSTIFICATIF_PAR_LIGNE` ;
  - **module 6, remboursement** : remboursement partiel, reste à rembourser, lettrage à la note soldée ; le planning,
    la tâche, le compte du collaborateur et la page lisent le reste ;
  - **limites** : retirer « les justificatifs sont joints à la note, pas à chaque ligne ; une note se rembourse en
    entier ; » ;
  - **mise à jour** : un paragraphe « À l'arrivée des justificatifs par ligne et du remboursement en plusieurs fois
    (correction du module 6) ». Chaque note déjà portée par un remboursement en devient une ligne, pour son total, et
    rien ne change pour les remboursements passés ou en préparation. `initialiser` crée `NDF_JUSTIFICATIF_PAR_LIGNE`
    à NON.
- Test: `frais/tests.py`, classe `Ecrans` :
  - **`test_la_note_de_mission_au_port_de_la_demonstration`**, qui remplace
    `test_la_demonstration_porte_une_depense_en_euros` :
    - la dépense en euros : (COMPTABILISEE, 45,73, 655,957, 29 997) ;
    - aucune pièce de note, une pièce par dépense (`[1, 1, 1, 1]`) ;
    - les lignes de remboursement `[('VALIDE', 82000), ('BROUILLON', 29997)]`, et `reste()` 29 997.
  - **`test_les_notes_et_les_fiches_sont_confidentielles`** : Serge (29 997, deux lignes 4286, non lettrées).
  - **`test_la_comptabilite_comptabilise_puis_rembourse`** :
    - la page montre Ibrahim et Serge, et « <numéro du brouillon></a> en préparation » ;
    - le brouillon de Serge validé à l'écran → sa note est REMBOURSEE, et ses lignes 4286 lettrées ;
    - Ibrahim :
      - le lien de sa note mène à un remboursement en caisse, de mode initial CAISSE ;
      - le remboursement créé reprend sa note ;
      - son collaborateur passé à Serge (plus rien de dû), puis revenu à Ibrahim, ses lignes suivent ;
      - validé → sa note est REMBOURSEE.
  - Les autres tests dont un montant suit la démonstration se mettent à jour (registre).

**Interfaces:**
- Consumes: tâches 1 et 2.

- [ ] **Step 1: Write the failing tests** (les trois tests d'`Ecrans` ci-dessus).

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test frais.tests.Ecrans`
Expected: FAIL — pièces sur la note et non sur les dépenses, pas de ligne de remboursement.

- [ ] **Step 3: Implement** la démonstration et le README.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test frais && python manage.py test --parallel 4`
Expected: PASS ; puis `python manage.py initialiser --demo` sur une base neuve, sans erreur.

- [ ] **Step 5: Commit** — « Notes de frais : démonstration et documentation des justificatifs par ligne et du
  remboursement en plusieurs fois ».
