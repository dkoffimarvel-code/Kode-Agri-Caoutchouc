# Lot 3 — Frais logistiques par commandes d'appel, DUS et parafiscalité : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : le voyage, le transfert au port et le transit deviennent des commandes d'achat au transporteur ou au
transitaire, appelées sur un contrat signé par la DG ou à compléter par les achats. Seuls le DUS et la parafiscalité
restent générés aux paramètres, au compte du transitaire du sous-contrat, sur le prix de référence CAF du mois et le
poids déclaré.

**Architecture** : un contrat logistique (souche CTL) porte la grille de tarifs d'un prestataire. Le nouveau module
`ventes/frais.py` transforme chaque événement (clôture du voyage, transfert au port, départ du navire) en commandes
d'appel, au plus trois par prestataire et par événement selon le cas de prix. Le circuit existant des commandes fait le
reste (soumission, validation, réception TRAVAUX, rapprochement de la facture), la réception de ces commandes étant
validée d'office. `ChargeLogistique` ne sert plus qu'au DUS et à la parafiscalité.

**Pile technique** : Django 5.2, SQLite.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.5 (avec § 5.2.1 pour
l'avenant et § 6 pour la mise à jour et la démonstration).

## Contraintes globales

- **Cadre** : écrans par `core/crud.py` (`Ressource`, `Action`, `Lignes`) ; règles dans les services, qui lèvent
  `ErreurMetier`.
- **Comptabilité** : écritures par `comptabiliser` ; aucune écriture datée au plus tard à `DATE_VERROU`
  (`verifier_periode`).
- **Imputation inchangée** : 6181, centre EXPORT, activité MISE_A_FOB, avec le grade et l'usine du sous-contrat, ou
  l'usine du voyage.
- **Numérotation** : la souche CTL est créée par `initialiser`.
- **`initialiser`** : il reste rejouable, et `--demo` montre chaque nouveauté.
- **Mise à jour** : une base existante passe par les migrations puis `initialiser`, sans perte.
- **Non-régression** : les 913 tests actuels restent verts.
- **Commandes** :
  - elles se lancent depuis `/home/user/erp-kode-lot3` ;
  - `exemples/*.csv`, régénérés par la démonstration, se restaurent par `git checkout -- exemples/` avant chaque
    commit et ne se commitent jamais ;
  - les commits sont rédigés en français et se terminent par les deux lignes d'attribution (voir le plan du lot 1).

## Points de vigilance

1. **Période verrouillée** : un événement saisi en retard dans une période verrouillée (Gate In, BL) ne doit pas
   bloquer sa commande. La réception est alors datée du jour de la validation. Test :
   `test_reception_datee_du_jour_si_la_periode_est_verrouillee` (tâche 2).
2. **Plusieurs transporteurs dans un même transfert au port** : chacun reçoit sa propre commande, avec ses conteneurs.
   Test : `test_un_transfert_commande_chaque_transporteur` (tâche 3).
3. **Contrat partiel** : un contrat qui tarife le transfert mais pas le hors-franchise donne deux commandes, l'une
   validée d'office, l'autre à compléter. Test : `test_prestation_sans_tarif_a_completer` (tâche 3).
4. **Numéro de déclaration corrigé après génération** : l'unicité tient au numéro enregistré sur la réception de frais,
   pas au numéro courant du sous-contrat. Test : `test_une_seule_fois_par_declaration` (tâche 4).
5. **Sous-contrat ancien sans transitaire**, à l'expédition ou au DUS : refus clair, et rien n'est écrit. Tests :
   `test_expedition_sans_transitaire_refusee` (tâche 3) et `test_dus_sans_transitaire_refuse` (tâche 4).

---

### Task 1: Contrats logistiques

**Files:**
- Modify: `ventes/models.py` (après `ChargeLogistique`)
- Create: `ventes/contrats.py`
- Modify: `ventes/ecrans.py`
- Modify: `core/management/commands/initialiser.py` (liste `SOUCHES`)
- Create: `ventes/migrations/0004_contrats_logistiques.py` (par `makemigrations`)
- Test: `ventes/tests_logistique.py` (nouveau)

**Interfaces:**
- Produces:
  - `ContratLogistique(Document)`, souche CTL :
    - champs : `prestataire` (FK `Tiers`, `limit_choices_to={'type': 'TRANSITAIRE'}`, `related_name='contrats_logistiques'`),
      `objet`, `date_debut`, `date_fin` ;
    - statut : BROUILLON « En préparation », SIGNE « Signé — en vigueur », CLOS « Clos » ;
    - champs non modifiables : `signe_par`, `date_signature` ;
    - méthodes : `en_vigueur(d) -> bool`, `date_numerotation()`, qui renvoie `date_debut`.
  - `TarifLogistique` :
    - champs : `contrat` (`related_name='tarifs'`), `prestation`, `prix_unitaire` ; unique sur (contrat, prestation) ;
      `clean` refuse un prix ≤ 0 ;
    - `PRESTATIONS` : VOYAGE_SIMPLE et VOYAGE_BITRAIN (par voyage), TRANSFERT_PORT et FRANCHISE (par conteneur),
      HORS_FRANCHISE (par conteneur et par jour), TRANSIT (par conteneur).
  - `ventes.contrats` :
    - `signer_contrat(contrat, user=None, data=None) -> str` et `clore_contrat(contrat, user=None, data=None) -> str` ;
    - `contrat_en_vigueur(prestataire, d) -> ContratLogistique | None` ;
    - `tarif(prestataire, prestation, d) -> tuple[ContratLogistique, Decimal] | None`.

- [ ] **Step 1: Write the failing tests** — `class Contrats(TestCase)` dans `ventes/tests_logistique.py`.
  - Données : `initialiser` sans démonstration, un `Tiers` TRANSITAIRE `kone`, un utilisateur du groupe DG et un du
    groupe LOG.
  - Assistant : `contrat(debut, fin, **tarifs)` crée le contrat en brouillon et ses tarifs.
  - `J = timezone.localdate()`.

```python
def test_la_direction_signe(self):
    c = self.contrat(J, J + timedelta(days=364), VOYAGE_SIMPLE=140000)
    with self.assertRaisesMessage(ErreurMetier, 'revient à la direction générale'):
        signer_contrat(c, self.log)
    signer_contrat(c, self.dg)
    c.refresh_from_db()
    self.assertEqual((c.statut, c.signe_par, c.date_signature), ('SIGNE', self.dg, J))
    self.assertTrue(c.numero.startswith('CTL-'))

def test_sans_tarif_pas_de_signature(self):
    with self.assertRaisesMessage(ErreurMetier, 'Saisissez au moins un tarif'):
        signer_contrat(self.contrat(J, J + timedelta(days=30)), self.dg)

def test_un_seul_contrat_signe_par_prestataire_a_une_date(self):
    a = self.contrat(J, J + timedelta(days=364), VOYAGE_SIMPLE=140000)
    signer_contrat(a, self.dg)
    with self.assertRaisesMessage(ErreurMetier, a.numero):
        signer_contrat(self.contrat(J + timedelta(days=100), J + timedelta(days=500), VOYAGE_SIMPLE=1), self.dg)
    signer_contrat(self.contrat(J + timedelta(days=365), J + timedelta(days=700), VOYAGE_SIMPLE=1), self.dg)  # à la suite
    clore_contrat(a, self.log)
    signer_contrat(self.contrat(J, J + timedelta(days=30), VOYAGE_SIMPLE=1), self.dg)   # un contrat clos ne bloque plus

def test_tarif_en_vigueur(self):
    c = self.contrat(J, J + timedelta(days=364), VOYAGE_SIMPLE=140000)
    self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', J))                    # en préparation
    signer_contrat(c, self.dg)
    self.assertEqual(tarif(self.kone, 'VOYAGE_SIMPLE', J + timedelta(days=10)), (c, 140000))
    self.assertIsNone(tarif(self.kone, 'TRANSIT', J))                          # prestation non tarifée
    self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', J - timedelta(days=1)))
    clore_contrat(c, self.log)
    self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', J))

def test_un_tarif_est_positif(self):
    with self.assertRaises(ValidationError):
        TarifLogistique(contrat=self.contrat(J, J), prestation='TRANSIT', prix_unitaire=0).full_clean()

def test_ecran_des_contrats(self):
    c = self.contrat(J, J + timedelta(days=30), TRANSIT=120000)
    self.client.force_login(self.log)
    self.assertEqual(self.client.get('/e/contrats-logistiques/').status_code, 200)
    self.client.force_login(self.dg)
    self.assertContains(self.client.get(f'/e/contrats-logistiques/{c.pk}/'), 'Signer')
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test ventes.tests_logistique.Contrats`
Expected: ERROR, avec un `ImportError` sur `ContratLogistique`.

- [ ] **Step 3: Implement the models, `ventes/contrats.py`, the screen and the souche**
  - **Messages de `signer_contrat`** :
    - « Ce contrat est déjà signé. » ;
    - « La signature d'un contrat logistique revient à la direction générale. » (rôles DG et ADMIN ; un `user` à
      `None` passe, comme pour un appel du système) ;
    - « Saisissez au moins un tarif avant de signer. » ;
    - en cas de chevauchement avec un autre contrat SIGNE du même prestataire : « Le contrat {numero} de {nom} est
      déjà signé pour une partie de cette période : clôturez-le ou changez les dates. »
  - **Signature** : statut SIGNE, `signe_par`, `date_signature` = aujourd'hui, `journaliser(… 'Signature')`.
  - **`clore_contrat`** : « Seul un contrat signé se clôt. », puis statut CLOS et `journaliser(… 'Clôture')`.
  - **`tarif`** : ignore un prix ≤ 0.
  - **Écran `ContratsLogistiques`** :
    - slug `contrats-logistiques`, groupe G, titre « Contrats logistiques » ;
    - `roles = [LOG, ACHATS, ADMIN]`, `lecteurs = [COMPTA]` ;
    - `modifiable` seulement en BROUILLON ; `Lignes('Tarifs', 'tarifs', …)` modifiables en BROUILLON ;
    - actions « Signer » (`roles=[DG, ADMIN]`, primaire) et « Clore » (`roles=[LOG, ACHATS, ADMIN, DG]`, avec
      confirmation) ;
    - le formulaire ne propose que les TRANSITAIRE actifs.
  - **Souche** : `('CTL', 'Contrat logistique', 'CTL-', 'AAAA', 4, 'ANNUELLE')`.
  - **Migration** : `python manage.py makemigrations ventes -n contrats_logistiques`.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test ventes.tests_logistique.Contrats && python manage.py test --parallel 4`
Expected: PASS, suite 919/919.

- [ ] **Step 5: Commit** — « Logistique : contrats logistiques signés par la direction, avec leur grille de tarifs ».

### Task 2: Commandes d'appel des frais logistiques

**Files:**
- Modify: `achats/models.py`
  - `CommandeAchat.fournisseur` prend `limit_choices_to=FOURNISSEURS`, déjà défini : FRAIS_GENERAUX et TRANSITAIRE.
  - `CommandeAchat` reçoit ses liens logistiques et ses méthodes.
  - `LigneCommande` reçoit `precision`.
- Create: `achats/migrations/0011_commandes_logistiques.py`
- Modify: `core/models.py` (`periode_ouverte`)
- Modify: `achats/services.py`, `achats/avenants.py`
- Create: `ventes/frais.py`
- Modify: `core/management/commands/initialiser.py`
  - catégorie LOGISTIQUE et ses huit articles, créés hors démonstration ;
  - contrats signés de démonstration.
- Test: `ventes/tests_logistique.py`

**Interfaces:**
- Consumes: `tarif(prestataire, prestation, d)` (tâche 1).
- Produces:
  - **`CommandeAchat`** :
    - `voyage` et `sous_contrat` (FK, `null`, `PROTECT`, `editable=False`, `related_name='commandes_frais'`) ;
    - `contrat_logistique` (`related_name='commandes'`) ;
    - `logistique() -> bool`, vrai si un voyage ou un sous-contrat est lié ;
    - `axes_logistiques() -> dict` : `{'grade', 'usine'}` du sous-contrat, `{'usine'}` du voyage, sinon `{}`.
  - **`LigneCommande.precision`** : `CharField('Précision', max_length=200, blank=True)`.
  - **`core.models.periode_ouverte(d) -> bool`** : `verifier_periode` s'appuie dessus.
  - **`ventes.frais`** :
    - `ARTICLES = {prestation: (code, désignation, unité)}` pour les six prestations, plus IMMOBILISATION et
      SUPPLEMENT ;
    - `Frais(prestation, quantite, precision, montant=None)` : `montant` est un montant saisi, et la ligne vaut alors
      1 × montant ;
    - `commander_frais(prestataire, d, frais, voyage=None, sous_contrat=None, user=None) -> list[CommandeAchat]` ;
    - `resume(commandes) -> str`.

- [ ] **Step 1: Write the failing tests**
  - Classe `Demo(TestCase)` : `initialiser --demo` dans `setUpTestData`.
  - Attributs : `j`, `sc` (le sous-contrat), `voyage`, `transporteur`, `transitaire`, et les utilisateurs `dg` et
    `achats`.
  - Classe `CommandesDAppel(Demo)` :

```python
def test_prestation_tarifee_validee_d_office(self):
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, 'Voyage test')], voyage=self.voyage)
    contrat = ContratLogistique.objects.get(prestataire=self.transporteur)
    self.assertEqual((cmd.statut, cmd.contrat_logistique, cmd.fournisseur), ('SOLDEE', contrat, self.transporteur))
    l = cmd.lignes.get()
    self.assertEqual((l.article.code, l.quantite, l.prix_unitaire, l.precision), ('LOG-VOYAGE-SIMPLE', 1, 150000, 'Voyage test'))
    r = cmd.receptions.get()
    self.assertEqual((r.type, r.statut, r.date), ('TRAVAUX', 'VALIDEE', self.j))
    debit = LigneEcriture.objects.get(ecriture__piece=r.numero, debit__gt=0)
    self.assertEqual((debit.compte.numero, debit.debit), ('6181', 150000))
    a = EcritureAnalytique.objects.get(piece=r.numero)
    self.assertEqual((a.activite, a.usine.code, a.grade), ('MISE_A_FOB', 'U01', None))
    self.assertIn(r.lignes.get(), [x['lr'] for x in a_facturer(self.transporteur)[0]])

def test_sous_contrat_impute_grade_et_usine(self):
    [cmd] = commander_frais(self.transitaire, self.j, [Frais('TRANSIT', 1, '1 conteneur')], sous_contrat=self.sc)
    a = EcritureAnalytique.objects.get(piece=cmd.receptions.get().numero)
    self.assertEqual((a.grade.code, a.usine.code), ('TSR10', 'U01'))

def test_sans_contrat_commande_a_completer(self):
    ContratLogistique.objects.update(statut='CLOS')
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    self.assertEqual((cmd.statut, cmd.lignes.get().prix_unitaire), ('BROUILLON', 0))
    with self.assertRaisesMessage(ErreurMetier, 'Prix à compléter : LOG-VOYAGE-SIMPLE'):
        soumettre_commande(cmd, self.achats)
    cmd.lignes.update(prix_unitaire=160000)
    soumettre_commande(cmd, self.achats)
    valider_commande(cmd, self.dg)
    cmd.refresh_from_db()
    self.assertEqual((cmd.statut, cmd.receptions.get().statut, cmd.receptions.get().date), ('SOLDEE', 'VALIDEE', self.j))

def test_montant_saisi_soumis_a_la_dg(self):
    cmds = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, ''), Frais('IMMOBILISATION', 1, 'Attente au parc', 40000)],
                           voyage=self.voyage)
    self.assertEqual(sorted(c.statut for c in cmds), ['SOLDEE', 'SOUMISE'])
    soumise = next(c for c in cmds if c.statut == 'SOUMISE')
    self.assertEqual(soumise.lignes.get().prix_unitaire, 40000)
    valider_commande(soumise, self.dg)
    self.assertEqual(soumise.receptions.get().statut, 'VALIDEE')

def test_reception_datee_du_jour_si_la_periode_est_verrouillee(self):
    ContratLogistique.objects.update(statut='CLOS')
    passe = self.j - timedelta(days=40)
    [cmd] = commander_frais(self.transporteur, passe, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    Parametre.objects.filter(cle='DATE_VERROU').update(valeur=str(self.j - timedelta(days=30)))
    vider_cache_parametres()
    cmd.lignes.update(prix_unitaire=160000)
    soumettre_commande(cmd, self.achats)
    valider_commande(cmd, self.dg)
    self.assertEqual(cmd.receptions.get().date, self.j)

def test_pas_d_avenant_sur_une_commande_logistique(self):
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    CommandeAchat.objects.filter(pk=cmd.pk).update(statut='VALIDEE')
    cmd.refresh_from_db()
    with self.assertRaisesMessage(ErreurMetier, 'se gère depuis la logistique (module 5)'):
        preparer_avenant(cmd, self.achats, {'motif': 'Erreur'})

def test_prestataire_etranger_sans_dossier_d_import(self):
    Tiers.objects.filter(pk=self.transporteur.pk).update(etranger=True)
    self.transporteur.refresh_from_db()
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    self.assertFalse(DossierImport.objects.filter(commande=cmd).exists())
    self.assertEqual(cmd.statut, 'SOLDEE')

def test_un_transitaire_se_commande(self):
    self.client.force_login(self.achats)
    self.assertContains(self.client.get('/e/commandes-achat/creer/'), self.transitaire.nom)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test ventes.tests_logistique.CommandesDAppel`
Expected: ERROR, avec un `ImportError` sur `ventes.frais`.

- [ ] **Step 3: Implement**
  - **`ventes/frais.py`** — articles :
    - codes : `LOG-VOYAGE-SIMPLE`, `LOG-VOYAGE-BITRAIN`, `LOG-TRANSFERT-PORT`, `LOG-FRANCHISE`, `LOG-HORS-FRANCHISE`,
      `LOG-TRANSIT`, `LOG-IMMOBILISATION`, `LOG-SUPPLEMENT` ;
    - unités : `voyage` pour les deux voyages, `jour` pour le hors-franchise, `conteneur` pour transfert, franchise
      et transit, `u` pour les deux autres.
  - **`commander_frais`** répartit les frais en trois commandes au plus :
    - **Prestation tarifée** :
      - aux prix du contrat, avec `contrat_logistique` ;
      - conditions « Contrat logistique {numero} » ;
      - `soumettre_commande`, puis `valider_commande(cmd, None)`, puis `journaliser(user, cmd, 'Approbation',
        'Contrat logistique … signé par la direction')`.
    - **Prestation sans tarif** :
      - prix 0, commande en BROUILLON ;
      - conditions « Prix à compléter par les achats : aucun contrat signé ne tarife ces prestations ».
    - **Montants saisis** :
      - conditions « Montant saisi par la logistique, à valider par la direction générale » ;
      - `soumettre_commande`.
    - **Commun aux trois** : date `d`, entrepôt `entrepot('EXPEDITION', (sous_contrat or voyage).usine)`, liens
      voyage et sous-contrat.
    - Un article manquant lève « L'article {code} manque : lancez la commande initialiser. »
  - **`resume`** :
    - forme : « Commandes de frais : CDA-… validée d'office (contrat CTL-…) ; CDA-… à compléter par les achats ;
      CDA-… soumise à la direction générale. » ;
    - avec une liste vide, la chaîne est vide.
  - **`achats/services.py`** :
    - **`soumettre_commande`**, pour une commande logistique : lignes à prix ≤ 0 refusées par « Prix à compléter :
      {codes}. »
    - **`valider_commande`**, pour une commande logistique :
      - pas de dossier d'import ;
      - chaque réception TRAVAUX créée est datée par `_date_du_service(cmd.date)`, puis validée par
        `valider_reception(r, user)` dans la même transaction.
    - **`_date_du_service(d)`** : `d` si `periode_ouverte(d)`, sinon aujourd'hui.
    - **`valider_reception`** : les axes reçoivent `cmd.axes_logistiques()`.
  - **`achats/avenants.py`** : `origine(cmd)` renvoie « la logistique (module 5) » pour une commande logistique.
  - **`initialiser`, hors démonstration** :
    - la catégorie `LOGISTIQUE` : « Frais logistiques export », SERVICE, compte de charge 6181, centre EXPORT ;
    - ses huit articles, créés par `get_or_create`.
  - **`initialiser`, démonstration**, dans le bloc des sous-contrats, signés par `dg` du 1er janvier au 31 décembre de
    l'année :
    - un contrat pour le transporteur : VOYAGE_SIMPLE 150 000, VOYAGE_BITRAIN 250 000, TRANSFERT_PORT 75 000,
      FRANCHISE 25 000, HORS_FRANCHISE 5 000 ;
    - un contrat pour le transitaire : TRANSIT 120 000.
  - **Migration** : `python manage.py makemigrations achats -n commandes_logistiques`.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test ventes.tests_logistique && python manage.py test --parallel 4`
Expected: PASS, suite 927/927.

- [ ] **Step 5: Commit** — « Logistique : commandes d'appel des frais aux prix du contrat, réception validée
  d'office ».

### Task 3: Les événements passent commande

**Files:**
- Modify: `ventes/services.py` (`cloturer_voyage`, `transferer_port`, `expedier_sous_contrat`)
- Modify: `core/tests.py` (`Module5.test_de_l_empotage_a_la_cloture`)
- Test: `ventes/tests_logistique.py`

**Interfaces:**
- Consumes: `commander_frais`, `Frais`, `resume` (tâche 2).
- Produces:
  - chacune des trois actions renvoie son message suivi de `resume(commandes)` ;
  - `_charge` ne sert plus qu'au DUS et à la parafiscalité.

- [ ] **Step 1: Write the failing tests** — classe `Evenements(Demo)`.
  - L'assistant `au_terre_plein(self)` reprend `test_de_l_empotage_a_la_cloture` :
    1. `envoyer_liberation`, puis `liberer_tout` ;
    2. rattachement du conteneur et `apres_enregistrement_equivalent` ;
    3. `valider_expedition` et `receptionner_terre_plein`, datés de `j`.

```python
def test_cloture_du_voyage(self):
    self.au_terre_plein()
    self.voyage.frais_immobilisation, self.voyage.motif_immobilisation = 40000, 'Attente au parc armateur'
    self.voyage.save()
    message = cloturer_voyage(self.voyage, self.logistique)
    lignes = LigneCommande.objects.filter(commande__voyage=self.voyage)
    self.assertEqual(sorted(lignes.values_list('article__code', 'commande__statut')),
                     [('LOG-IMMOBILISATION', 'SOUMISE'), ('LOG-VOYAGE-SIMPLE', 'SOLDEE')])
    self.assertEqual(lignes.get(article__code='LOG-IMMOBILISATION').precision, 'Attente au parc armateur')
    self.assertIn('validée d\'office', message)
    self.assertFalse(ChargeLogistique.objects.filter(voyage=self.voyage).exists())

def test_transfert_au_port(self):
    self.au_terre_plein()
    Conteneur.objects.filter(sous_contrat=self.sc).update(date_terre_plein=self.j - timedelta(days=13))
    transferer_port(self.sc, self.logistique, {'date': str(self.j)})
    cmd = CommandeAchat.objects.get(sous_contrat=self.sc)
    self.assertEqual(cmd.statut, 'SOLDEE')
    self.assertEqual(sorted(cmd.lignes.values_list('article__code', 'quantite', 'prix_unitaire')),
                     [('LOG-FRANCHISE', 1, 25000), ('LOG-HORS-FRANCHISE', 3, 5000), ('LOG-TRANSFERT-PORT', 1, 75000)])
    self.assertTrue(all('MSCU4471203' in p for p in cmd.lignes.values_list('precision', flat=True)))

def test_prestation_sans_tarif_a_completer(self):
    TarifLogistique.objects.filter(prestation='HORS_FRANCHISE').delete()
    self.au_terre_plein()
    Conteneur.objects.filter(sous_contrat=self.sc).update(date_terre_plein=self.j - timedelta(days=13))
    transferer_port(self.sc, self.logistique, {'date': str(self.j)})
    self.assertEqual(sorted(CommandeAchat.objects.filter(sous_contrat=self.sc).values_list('statut', flat=True)),
                     ['BROUILLON', 'SOLDEE'])

def test_un_transfert_commande_chaque_transporteur(self):
    """Un second conteneur, venu par un autre transporteur sans contrat, attend au terre-plein."""
    self.au_terre_plein()
    autre = Tiers.objects.create(type='TRANSITAIRE', nom='Transports Bamba')
    v2 = OrdreVoyage.objects.create(usine=self.voyage.usine, transporteur=autre, vehicule='Camion 2', date=self.j,
                                    date_chargement=self.j)
    c2 = Conteneur.objects.create(voyage=v2, sous_contrat=self.sc, numero_serie='MSCU0000002')
    Conteneur.objects.filter(pk=c2.pk).update(statut='TERRE_PLEIN', date_terre_plein=self.j)
    EquivalentConteneur.objects.create(sous_contrat=self.sc, date=self.j, conteneur=c2)
    transferer_port(self.sc, self.logistique, {'date': str(self.j)})
    self.assertEqual(dict(CommandeAchat.objects.filter(sous_contrat=self.sc).values_list('fournisseur__nom', 'statut')),
                     {self.transporteur.nom: 'SOLDEE', 'Transports Bamba': 'BROUILLON'})

def test_depart_du_navire(self):
    self.au_terre_plein()
    transferer_port(self.sc, self.logistique, {'date': str(self.j)})
    FraisSupplementaire.objects.create(sous_contrat=self.sc, libelle='Scellés supplémentaires', montant=15000)
    expedier_sous_contrat(self.sc, self.logistique, {'date': str(self.j)})
    transit = LigneCommande.objects.get(commande__fournisseur=self.transitaire, article__code='LOG-TRANSIT')
    self.assertEqual((transit.quantite, transit.prix_unitaire, transit.commande.statut), (1, 120000, 'SOLDEE'))
    sup = LigneCommande.objects.get(article__code='LOG-SUPPLEMENT')
    self.assertEqual((sup.precision, sup.prix_unitaire, sup.commande.statut), ('Scellés supplémentaires', 15000, 'SOUMISE'))

def test_expedition_sans_transitaire_refusee(self):
    self.au_terre_plein()
    transferer_port(self.sc, self.logistique, {'date': str(self.j)})
    SousContrat.objects.filter(pk=self.sc.pk).update(transitaire=None)
    self.sc.refresh_from_db()
    with self.assertRaisesMessage(ErreurMetier, 'Renseignez le transitaire'):
        expedier_sous_contrat(self.sc, self.logistique, {'date': str(self.j)})
    self.sc.refresh_from_db()
    self.assertEqual(self.sc.statut, 'VALIDE')
    self.assertFalse(Colis.objects.filter(equivalent__sous_contrat=self.sc, expedie=True).exists())
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test ventes.tests_logistique.Evenements`
Expected: FAIL. Des `ChargeLogistique` sont créées à la place des commandes.

- [ ] **Step 3: Implement**
  - **`cloturer_voyage`** :
    - frais : `VOYAGE_BITRAIN` ou `VOYAGE_SIMPLE`, 1, « Voyage {numero} ({type}) » ;
    - plus, si `frais_immobilisation` > 0 : `IMMOBILISATION`, 1, le motif, le montant ;
    - commande au transporteur, à la date du jour, avec `voyage=voyage`.
  - **`transferer_port`** :
    - frais regroupés par transporteur (`c.voyage.transporteur`) ;
    - par conteneur : TRANSFERT_PORT 1 et FRANCHISE 1, avec la précision « Conteneur {n°} » ;
    - si des jours dépassent la franchise : HORS_FRANCHISE pour ces jours, avec la précision « Conteneur {n°} — {k}
      jour(s) au-delà de la franchise » ;
    - une commande par transporteur, avec `sous_contrat=sc`.
  - **`expedier_sous_contrat`** :
    - refuse d'abord un sous-contrat sans transitaire : « Renseignez le transitaire du sous-contrat : il reçoit la
      commande des frais de transit. » ;
    - frais : TRANSIT pour le nombre de conteneurs, avec la précision « {n} conteneur(s) » ;
    - plus, pour chaque frais supplémentaire de montant > 0 : SUPPLEMENT, 1, son libellé, son montant.
  - **`core/tests.py`** remplace les assertions sur `ChargeLogistique` par :
    - la commande du voyage, SOLDEE ;
    - les codes d'articles des commandes du sous-contrat ;
    - l'analytique lue sur les pièces des réceptions de ces commandes et sur les réceptions de frais du sous-contrat,
      au compte 6181 :
      - activité MISE_A_FOB et usine U01 partout ;
      - une seule ligne sans grade, celle du voyage ;
      - TSR10 pour les autres.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test ventes.tests_logistique core.tests.Module5 && python manage.py test --parallel 4`
Expected: PASS, suite 933/933.

- [ ] **Step 5: Commit** — « Logistique : clôture du voyage, transfert au port et départ du navire passent
  commande ».

### Task 4: DUS et parafiscalité

**Files:**
- Modify: `ventes/models.py`
  - `PrixReferenceCAF` ;
  - `SousContrat.poids_declare`, ajouté à `SUIVI` ;
  - `ChargeLogistique.declaration`.
- Create: `ventes/migrations/0005_dus_parafiscalite.py`
  - `makemigrations`, puis un `RunPython` ;
  - il recopie `sous_contrat.numero_declaration` dans `declaration` pour les DUS et parafiscalités existants.
- Modify: `ventes/services.py` (`soumettre_sous_contrat`, `_declaration`, `generer_dus`, `generer_parafiscalite`)
- Modify: `ventes/ecrans.py`
  - `SousContrats` : section « Déclaration d'exportation » et `champs_pour` ;
  - nouvel écran `PrixCAF`.
- Modify: `core/models.py` (libellé de `TAUX_DUS`) et `initialiser` (mise à jour de ce libellé sur une base existante)
- Modify: `core/tests.py` (poids déclaré avant la parafiscalité)
- Test: `ventes/tests_logistique.py`

**Interfaces:**
- Produces:
  - `PrixReferenceCAF` :
    - `mois` unique, ramené au 1er du mois par `clean` ;
    - `prix` (FCFA/kg) et `observation` ;
    - `__str__` → « 11/2026 ».
  - `SousContrat.poids_declare` : `DecimalField('Poids déclaré (kg)', 14, 2, null, blank)`.
  - `ChargeLogistique.declaration` : `CharField(max_length=40, blank, editable=False)`.

- [ ] **Step 1: Write the failing tests** — classe `DusParafiscalite(Demo)`.
  - Dans `setUp`, le sous-contrat de démonstration reçoit :
    - `numero_declaration='D-TEST-1'` et `date_declaration=j` ;
    - `poids_declare=20000`.
  - Le mois de `j` reçoit un `PrixReferenceCAF` à 1 000.

```python
def test_dus_au_prix_caf_du_mois(self):
    generer_dus(self.sc, self.logistique)
    droits = D('1.5') * 1000 * 20000 / 100
    attendu = (droits + param('TS_DOUANE') + droits * param('TAUX_AGIOS_TRESOR') / 100
               + droits * param('TAUX_GESTION_CREDIT') / 100).quantize(D('1'))
    dus = self.sc.charges.get(type='DUS')
    self.assertEqual((dus.montant, dus.tiers, dus.declaration), (attendu, self.transitaire, 'D-TEST-1'))

def test_dus_refuse_sans_prix_caf(self):
    PrixReferenceCAF.objects.all().delete()
    with self.assertRaisesMessage(ErreurMetier, f'Saisissez le prix de référence CAF de {self.j:%m/%Y}'):
        generer_dus(self.sc, self.logistique)

def test_parafiscalite_au_transitaire_sur_le_poids_declare(self):
    generer_parafiscalite(self.sc, self.logistique)
    p = self.sc.charges.get(type='PARAFISCALITE')
    self.assertEqual((p.montant, p.tiers), (20000 * 22, self.transitaire))
    self.assertIn(p, a_facturer(self.transitaire)[1])

def test_declaration_complete_exigee(self):
    SousContrat.objects.filter(pk=self.sc.pk).update(poids_declare=None)
    self.sc.refresh_from_db()
    with self.assertRaisesMessage(ErreurMetier, 'poids déclaré'):
        generer_parafiscalite(self.sc, self.logistique)

def test_dus_sans_transitaire_refuse(self):
    SousContrat.objects.filter(pk=self.sc.pk).update(transitaire=None)
    self.sc.refresh_from_db()
    with self.assertRaisesMessage(ErreurMetier, 'transitaire'):
        generer_dus(self.sc, self.logistique)
    self.assertFalse(self.sc.charges.exists())

def test_une_seule_fois_par_declaration(self):
    generer_dus(self.sc, self.logistique)
    generer_parafiscalite(self.sc, self.logistique)
    SousContrat.objects.filter(pk=self.sc.pk).update(numero_declaration='D-TEST-2')     # numéro corrigé après coup
    self.sc.refresh_from_db()
    for generer in (generer_dus, generer_parafiscalite):
        with self.assertRaisesMessage(ErreurMetier, 'déjà généré'):
            generer(self.sc, self.logistique)
    autre = SousContrat.objects.get(pk=self.sc.pk)
    autre.pk = autre.id = None
    autre.numero, autre.numero_declaration = '', 'D-TEST-1'
    autre.save()
    with self.assertRaisesMessage(ErreurMetier, 'D-TEST-1'):
        generer_dus(autre, self.logistique)

def test_scission_recopie_la_declaration(self):
    # Un conteneur au port, un autre à quai : la scission reporte le second et recopie la déclaration.
    self.au_port_et_a_quai()
    generer_dus(self.sc, self.logistique)
    nouveau = scinder_sous_contrat(self.sc, self.logistique) and SousContrat.objects.get(scinde_de=self.sc)
    self.assertEqual((nouveau.numero_declaration, nouveau.poids_declare), ('D-TEST-1', 20000))
    with self.assertRaisesMessage(ErreurMetier, 'déjà généré'):
        generer_dus(nouveau, self.logistique)

def test_generation_atomique(self):
    Parametre.objects.filter(cle='DATE_VERROU').update(valeur=str(self.j))
    vider_cache_parametres()
    with self.assertRaises(ErreurMetier):
        generer_dus(self.sc, self.logistique)
    self.assertFalse(ChargeLogistique.objects.filter(type='DUS').exists())

def test_transitaire_obligatoire_a_la_soumission_et_modifiable_jusqu_a_l_expedition(self):
    brouillon = SousContrat.objects.get(pk=self.sc.pk)
    brouillon.pk = brouillon.id = None
    brouillon.numero, brouillon.statut, brouillon.transitaire = '', 'BROUILLON', None
    brouillon.save()
    LigneSousContrat.objects.create(sous_contrat=brouillon, contrat=self.sc.lignes.first().contrat, quantite=1000)
    with self.assertRaisesMessage(ErreurMetier, 'Renseignez le transitaire'):
        soumettre_sous_contrat(brouillon, self.logistique)
    ecran = REGISTRE['sous-contrats']
    self.assertIn('transitaire', ecran.champs_pour(self.sc))              # validé
    self.sc.statut = 'EXPEDIE'
    self.assertNotIn('transitaire', ecran.champs_pour(self.sc))

def test_ecran_des_prix_caf(self):
    self.client.force_login(self.logistique)
    self.assertEqual(self.client.get('/e/prix-reference-caf/').status_code, 200)
```

- `au_port_et_a_quai()` :
  1. il ajoute au voyage de démonstration un second conteneur, `PREVU` ;
  2. il amène le premier au terre-plein (`au_terre_plein`) ;
  3. il le transfère au port.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test ventes.tests_logistique.DusParafiscalite`
Expected: ERROR, avec un `ImportError` sur `PrixReferenceCAF`.

- [ ] **Step 3: Implement**
  - **`soumettre_sous_contrat`** : « Renseignez le transitaire : il reçoit les frais de transit, le DUS et la
    parafiscalité. »
  - **`_declaration(sc)`** :
    - si le numéro, la date ou le poids déclaré (> 0) manque : « Renseignez d'abord le numéro, la date et le poids
      déclaré de la déclaration d'exportation. » ;
    - sans transitaire : « Renseignez le transitaire du sous-contrat : il reçoit le DUS et la parafiscalité. »
  - **Unicité** :
    - un DUS ou une parafiscalité déjà généré pour ce sous-contrat est refusé : « Le DUS de ce sous-contrat est déjà
      généré. » ;
    - un DUS ou une parafiscalité déjà généré sous ce numéro de déclaration (`declaration=…`) est refusé, tous
      sous-contrats confondus : « Le DUS de la déclaration {n°} est déjà généré ({RCL-…}, sous-contrat {SCT-…}). » ;
    - même forme pour la parafiscalité.
  - **`generer_dus`** (`@transaction.atomic`) :
    - le prix est celui du `PrixReferenceCAF` du mois de `date_declaration`, sinon « Saisissez le prix de référence
      CAF de {mm/aaaa}. » ;
    - droits = `TAUX_DUS` / 100 × prix × poids déclaré ;
    - TS douane, agios trésor et gestion crédit restent calculés comme aujourd'hui ;
    - libellé : « Déclaration {n°} : droits {x} ({taux} % × {prix} FCFA/kg × {poids} kg) + TS douane … + agios trésor
      … + gestion crédit … » ;
    - la réception reçoit `declaration` et le transitaire.
  - **`generer_parafiscalite`** (`@transaction.atomic`) :
    - montant = `PARAFISCALITE_KG` × poids déclaré ;
    - libellé « {poids} kg déclarés × {taux} FCFA » ;
    - fournisseur : le transitaire.
  - **`_charge`** reçoit `declaration=''`.
  - **Écran `PrixCAF`** :
    - slug `prix-reference-caf`, groupe G, titre « Prix de référence CAF » ;
    - colonnes et champs `mois`, `prix`, `observation` ;
    - `roles = [LOG, COMPTA, ADMIN]`.
  - **`SousContrats`** :
    - `poids_declare` rejoint la section « Déclaration d'exportation » ;
    - `champs_pour` renvoie `SUIVI + ['transitaire']` en SOUMIS et VALIDE, et `SUIVI` jusqu'à la clôture.
  - **`Charges`** : la colonne `declaration` s'ajoute.
  - **`TAUX_DUS`** :
    - libellé « Taux du DUS (% du prix de référence CAF du mois) » ;
    - `initialiser` le réécrit sur une base existante, par `update`.
  - **`core/tests.py`** : `sc.poids_declare = 20160` avant la parafiscalité ; le montant attendu reste 20160 × 22.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test ventes.tests_logistique core.tests.Module5 && python manage.py test --parallel 4`
Expected: PASS, suite 943/943.

- [ ] **Step 5: Commit** — « Logistique : DUS sur le prix de référence CAF et parafiscalité au transitaire, une fois
  par déclaration ».

### Task 5: Mise à jour, tâche des achats et fiches

**Files:**
- Modify: `core/models.py`
  - `PARAMS_DEFAUT` perd `TARIF_VOYAGE_SIMPLE`, `TARIF_VOYAGE_BITRAIN`, `FORFAIT_TRANSFERT_PORT`, `FORFAIT_FRANCHISE`,
    `STOCKAGE_HORS_FRANCHISE` et `FRAIS_TRANSIT_CONTENEUR`.
- Modify: `ventes/contrats.py`
  - `ANCIENS_TARIFS = {clé: (prestation, valeur par défaut)}` ;
  - `reprendre_anciens_tarifs() -> list[ContratLogistique]`.
- Modify: `core/management/commands/initialiser.py` (appel de `reprendre_anciens_tarifs`, hors démonstration)
- Modify: `achats/taches.py`, `achats/ecrans.py`, `achats/templates/achats/commande.html`
- Modify: `ventes/ecrans.py`
  - `Voyages` et `SousContrats` : lignes « Commandes de frais » ;
  - `ContratsLogistiques` : lignes « Commandes d'appel ».
- Test: `ventes/tests_logistique.py`

**Interfaces:**
- Consumes: `ContratLogistique`, `TarifLogistique` (tâche 1) ; `CommandeAchat.logistique()`, `precision` (tâche 2).
- Produces:
  - la tâche « Commandes de frais logistiques à compléter », pour ACHATS et ADMIN ;
  - son lien : `/e/commandes-achat/?statut=BROUILLON&logistique=1`.

- [ ] **Step 1: Write the failing tests** — classe `MiseAJour(Demo)`.

```python
def test_anciens_tarifs_repris_en_contrats_brouillon(self):
    ContratLogistique.objects.all().delete()
    for cle, valeur in (('TARIF_VOYAGE_SIMPLE', '160000'), ('FRAIS_TRANSIT_CONTENEUR', '130000')):
        Parametre.objects.create(cle=cle, libelle=cle, valeur=valeur)
    contrats = reprendre_anciens_tarifs()
    self.assertEqual({c.prestataire for c in contrats}, {self.transporteur, self.transitaire})
    self.assertTrue(all(c.statut == 'BROUILLON' for c in contrats))
    transport = ContratLogistique.objects.get(prestataire=self.transporteur)
    self.assertEqual(dict(transport.tarifs.values_list('prestation', 'prix_unitaire')),
                     {'VOYAGE_SIMPLE': 160000, 'VOYAGE_BITRAIN': 250000, 'TRANSFERT_PORT': 75000, 'FRANCHISE': 25000,
                      'HORS_FRANCHISE': 5000})
    self.assertEqual(dict(ContratLogistique.objects.get(prestataire=self.transitaire).tarifs
                          .values_list('prestation', 'prix_unitaire')), {'TRANSIT': 130000})
    self.assertFalse(Parametre.objects.filter(cle__in=ANCIENS_TARIFS).exists())
    self.assertEqual(reprendre_anciens_tarifs(), [])                    # rejouable
    self.assertFalse(set(ANCIENS_TARIFS) & set(PARAMS_DEFAUT))

def test_tache_des_achats(self):
    ContratLogistique.objects.update(statut='CLOS')
    commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    [tache] = [t for t in achats_taches(self.achats) if t[0] == 'Commandes de frais logistiques à compléter']
    self.assertEqual(tache[1], 1)
    self.client.force_login(self.achats)
    page = self.client.get(tache[2])
    self.assertEqual(len(page.context['page_obj']), 1)

def test_seul_le_prix_se_complete(self):
    ContratLogistique.objects.update(statut='CLOS')
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    ecran, ligne = REGISTRE['commandes-achat'], cmd.lignes.get()
    self.assertFalse(ecran.modifiable(cmd))
    self.client.force_login(self.achats)
    form = self.client.get(f'/e/commandes-achat/{cmd.pk}/lignes/lignes/{ligne.pk}/').context['form']
    self.assertEqual({n for n, f in form.fields.items() if not f.disabled}, {'prix_unitaire'})

def test_les_fiches_montrent_les_commandes_de_frais(self):
    [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
    self.client.force_login(self.logistique)
    self.assertContains(self.client.get(f'/e/voyages/{self.voyage.pk}/'), cmd.numero)
    self.client.force_login(self.achats)
    self.assertContains(self.client.get(f'/e/contrats-logistiques/{cmd.contrat_logistique.pk}/'), cmd.numero)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test ventes.tests_logistique.MiseAJour`
Expected: ERROR, avec un `ImportError` sur `reprendre_anciens_tarifs`.

- [ ] **Step 3: Implement**
  - **`reprendre_anciens_tarifs`** :
    - s'il ne reste aucun ancien paramètre en base, elle ne fait rien ;
    - sinon, chaque transporteur des voyages et chaque transitaire des sous-contrats qui n'a encore aucun contrat
      logistique en reçoit un, en brouillon :
      - objet « Reprise des tarifs des paramètres généraux » ;
      - période : d'aujourd'hui à la veille du même jour de l'an prochain ;
      - tarifs : ceux de ses rôles (transporteur : voyages, transfert, franchise, hors-franchise ; transitaire :
        transit), à la valeur en base de l'ancien paramètre, ou à défaut à son ancienne valeur par défaut ;
    - les anciens paramètres sont ensuite supprimés.
  - **`achats/taches.py`** : la tâche compte les commandes logistiques en BROUILLON.
  - **`Commandes.queryset_liste`** : avec `logistique=1` dans la requête, elle ne garde que les commandes liées à un
    voyage ou à un sous-contrat.
  - **`Commandes`, fiche** :
    - colonne `precision` dans les lignes ;
    - `voyage`, `sous_contrat` et `contrat_logistique` dans la section.
  - **`Commandes`, modification** :
    - l'en-tête d'une commande logistique n'est pas `modifiable` ;
    - `formulaire_ligne` désactive `article`, `quantite`, `precision` et `centre_cout` pour une commande logistique.
  - **Bon de commande imprimé** : la précision suit la désignation.
  - **`Voyages` et `SousContrats`** :
    - `Lignes('Commandes de frais', 'commandes_frais', ('numero', 'date', 'fournisseur', 'total', 'statut'))` ;
    - les « Réceptions de frais générées » restent, pour le DUS, la parafiscalité et les réceptions anciennes.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test ventes.tests_logistique && python manage.py test --parallel 4`
Expected: PASS, suite 947/947.

- [ ] **Step 5: Commit** — « Logistique : anciens tarifs repris en contrats à signer, tâche des achats, commandes
  sur les fiches ».

### Task 6: Démonstration et documentation

**Files:**
- Modify: `core/management/commands/initialiser.py` (démonstration)
- Modify: `README.md`
- Test: `ventes/tests_logistique.py`

**Interfaces:**
- Consumes: tout ce qui précède.

- [ ] **Step 1: Write the failing test** — classe `Demonstration(Demo)`.

```python
def test_la_demonstration_montre_le_dus_sur_le_prix_caf(self):
    self.assertGreaterEqual(PrixReferenceCAF.objects.count(), 3)
    dus = ChargeLogistique.objects.get(type='DUS')
    self.assertEqual((dus.tiers, dus.declaration), (self.transitaire, self.sc.numero_declaration))
    self.assertEqual(ContratLogistique.objects.filter(statut='SIGNE').count(), 2)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python manage.py test ventes.tests_logistique.Demonstration`
Expected: FAIL, aucun prix CAF.

- [ ] **Step 3: Implement**
  - **Démonstration** :
    - des prix CAF pour les trois derniers mois, à 1 030, 1 045 et 1 060 FCFA/kg ;
    - le sous-contrat de démonstration reçoit la déclaration `D-{année}-0457`, datée du jour, de 20 160 kg ;
    - `generer_dus`.
  - **README, module 5** :
    - limites levées : contrats et commandes d'appel ; DUS au taux paramétrable sur le prix CAF du mois ;
      parafiscalité au transitaire ;
    - paramètres retirés ;
    - limites restantes, s'il y en a.

- [ ] **Step 4: Run the tests, the suite and a replay of `initialiser`**

Run: `python manage.py test ventes.tests_logistique core.tests.Module5 && python manage.py test --parallel 4`
Expected: PASS, suite 948/948.

Run, sur une base neuve :
`python manage.py migrate -v0 && python manage.py initialiser --demo && python manage.py initialiser && git checkout -- exemples/`
Expected: aucune erreur. Le second `initialiser` ne crée ni contrat ni article en double.

- [ ] **Step 5: Commit** — « Logistique : démonstration des contrats, des prix CAF et du DUS ; documentation ».
