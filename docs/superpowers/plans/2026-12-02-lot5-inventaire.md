# Lot 5 — Inventaire permanent ou intermittent par famille de stock : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : la correction M2-2. Le choix entre inventaire permanent et intermittent se fait par famille de stock : achats
stockés, fond de tasse, produits finis. En intermittent, les flux du fond de tasse et des produits finis ne passent plus
d'écriture de stock en comptabilité générale, mais le contrôle de gestion voit exactement les mêmes coûts. Une page
compare chaque famille à son compte de stock, régularise celles qui sont en intermittent et change de mode en alignant
d'abord le compte.

**Architecture** :
- **Socle** (`core/models.py`) :
  - trois paramètres, `mode_inventaire(famille)` et `famille_stock(article)` ;
  - chaque `MouvementStock` mémorise le mode de sa famille ;
  - `comptabiliser_stock(evenement, mode, …)` passe l'écriture de la règle en permanent. En intermittent, il écrit les
    mêmes lignes analytiques en déversement direct, portées l'une et l'autre par le compte de résultat de la règle. Le
    centre de stock garde la valeur en attente de régularisation.
- **Produits finis** : trois corrections préalables, en permanent. Sans elles, le 361 ne peut égaler aucune valeur de
  référence :
  - la date de clôture de l'OF est enregistrée ;
  - à la clôture, le coût complet des colis déjà sortis est complété ;
  - un colis d'OF d'essai ne touche jamais le 361.
- **Services** (`achats/inventaire.py`) : valeur de référence, état à une date, régularisation, changement de mode.
  Ils servent la page « Régularisation des stocks » du module 2.

**Pile technique** : Django 5.2, SQLite.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.2.2. Voir aussi le § 2
(« À éviter »), le § 3 (contraintes), le § 6 (mise à jour et démonstration) et le § 7 (vérification).

## Contraintes globales

- **Cadre** :
  - les écrans passent par `core/crud.py` ;
  - une page hors ressources est une vue fonction déclarée par `page()`, sur le modèle de
    `immobilisations/views.py: dotations` (`role_requis`, `messages`, redirection après POST) ;
  - les règles sont dans les services et lèvent `ErreurMetier`.
- **Comptabilité** :
  - les écritures passent par `ecrire` et `comptabiliser`, aucune n'étant datée au plus tard à `DATE_VERROU` ;
  - une écriture passée ne se modifie jamais ;
  - les événements nouveaux `ACHAT_FDT` et `REGULARISATION_STOCK` ont chacun leur entrée dans `SCHEMAS`, leur règle,
    leur ligne dans les `REGLES` d'`initialiser`, et la migration du champ `RegleComptable.evenement`.
- **Analytique** : en intermittent, chaque flux écrit exactement les lignes analytiques du permanent : même origine, même
  pièce, mêmes axes, mêmes quantités, mêmes montants. Seul change le compte de la jambe de stock : le compte de résultat
  de la règle remplace le compte de stock. Les chiffres du contrôle de gestion ne dépendent donc pas du mode.
- **Stock physique** : le mouvement de stock (quantité, valeur) est toujours enregistré. Le stock et sa valorisation ne
  dépendent pas du mode.
- **`initialiser`** :
  - il reste rejouable ;
  - il crée le compte 6021, les règles `ACHAT_FDT` et `REGULARISATION_STOCK`, et les paramètres `MODE_INVENTAIRE_FDT` et
    `MODE_INVENTAIRE_PF` ;
  - la démonstration reste en permanent.
- **Mise à jour**, par les migrations puis `initialiser`, sans perte :
  - les mouvements existants prennent le mode PERMANENT ; ceux des achats stockés prennent la valeur de
    `MODE_INVENTAIRE` ;
  - les OF clôturés reçoivent leur date de clôture.
- **Rôles** : la page est réservée à COMPTA et ADMIN.
- **Non-régression** : la suite actuelle (1045 tests) reste verte ; aucun test existant ne change d'attendu.
- **Commandes** :
  - elles se lancent depuis `/home/user/erp-kode-lot5` ;
  - avant chaque commit, `git checkout -- exemples/` ;
  - les commits sont en français et se terminent par les deux lignes d'attribution.
- **Tests** :
  - les nouveaux tests vont dans `achats/tests_inventaire.py`, sur la classe `Base` définie dans la tâche 1 ;
  - seul le test de la démonstration va dans `achats.tests.Ecrans`, qui charge déjà la démonstration ;
  - un colis de la fabrique (`core/fabrique.py`) coûte 735 000 F de matière (2 100 kg à 350 F) ;
  - avec le centre de charge de la `Base` (50 000 F la tonne), son coût opératoire est de 63 000 F (1,26 t), soit
    798 000 F de coût complet ;
  - les colis sont déclarés le 1er mars 2026 et le fond de tasse est reçu le 5 mars.

## Points de vigilance

1. **Colis vendu avant la clôture de son OF, puis retourné et revendu.** Le 361 égale la valeur de référence à chaque
   date, pas seulement à la fin. Tests : `test_colis_vendu_avant_la_cloture_est_complete_a_la_cloture` (tâche 4),
   `test_en_permanent_chaque_compte_de_stock_egale_sa_reference` (tâche 6).
2. **Retour d'une vente faite dans l'autre mode.** En permanent, le grand livre suit tout retour ; en intermittent, le
   retour suit sa vente. Test : `test_le_retour_suit_le_mode` (tâche 5).
3. **Période verrouillée en intermittent.** Un déversement ne contrôle pas le verrou : un flux intermittent doit être
   refusé comme le serait l'écriture du permanent. Tests : `test_intermittent_refuse_une_periode_verrouillee` (tâche 2),
   `test_date_de_cloture_controlee` (tâche 4).
4. **Compte de stock partagé.** Le 331 sert aux catégories PIECES, INTRANTS et CARBURANT. Si leurs comptes de variation
   diffèrent, la régularisation ne peut pas se ventiler seule. Test :
   `test_compte_partage_par_des_categories_aux_variations_differentes` (tâche 6).
5. **Dates de la régularisation et du changement de mode.** Le tableau suit chaque cas jusqu'à son test.

| Cas | Comportement | Test |
|---|---|---|
| Régularisation relancée à la même date | Elle ne passe que le reliquat. | `test_passe_l_ecart_des_familles_en_intermittent` (tâche 6) |
| Régularisation datée avant la précédente | Refusée. | `test_dates_de_regularisation_refusees` (tâche 6) |
| Changement de mode daté avant le dernier mouvement | Refusé. | `test_controles_du_changement_de_mode` (tâche 6) |
| Aller-retour de mode | L'invariant tient. | `test_un_aller_retour_de_mode_garde_l_invariant` (tâche 6) |

## Arbitrages rendus en préparant le plan

À recopier dans le registre (`Ruling:`) au démarrage.

**A1 — Analytique de la régularisation.** La ligne de variation de la régularisation et de l'alignement est imputée au
centre de stock de la famille (STK-FDT, STK-PF, ACHSTK), et non à « aucun axe » (`[]`) comme le prévoit le § 5.2.2.
- *Pourquoi* : sans axe, cette ligne de résultat serait « non imputée ». L'alerte NON_IMPUTEES se déclencherait, et
  `importer_ecritures` l'enverrait ensuite à l'activité de son compte (6032 vers ACHAT_FDT, 736 vers STOCK_PF). Les coûts
  seraient comptés deux fois, ce que la conception veut justement éviter. Au centre de stock, sans activité, la ligne
  solde la ligne « stocks » de la réconciliation.
- *Les deux lignes* portent le centre, pour que le total du centre de stock reste égal à la valeur du stock.
- *Coût si c'est faux* : la régularisation apparaît au journal analytique, au centre de stock, sans changer aucun chiffre
  de gestion.

**A2 — Produits finis vendus avant la clôture de leur OF.** La sortie (SORTIE_PF) reste passée à la vente, à la valeur du
colis à ce moment-là, celle de sa matière. À la clôture, une SORTIE_PF complémentaire est passée pour les colis déjà
sortis.
- *Complément* : pièce = numéro de l'OF, 0 kg ; montant = coût complet du colis moins sa valeur de production
  (mouvements de référence = numéro de l'OF).
- *Pourquoi* : aujourd'hui, cette différence reste au 361 pour toujours, alors que l'entrée (ENTREE_PF) porte le coût
  complet de tous les colis.
- *Tests existants* : aucun attendu ne change (ventes sur OF ouvert : `compta/tests.py`, `core/tests.py` Module5).

**A3 — Colis d'essai.** Un colis d'OF d'essai n'entre jamais au 361 : il n'a pas d'ENTREE_PF. Sa vente, son expédition et
son retour ne touchent donc plus le 361.
- *Aujourd'hui* : la vente crédite le 361, qui devient négatif, et la matière est comptée deux fois en gestion (CONSO_FDT
  puis STOCK_PF).
- *Valeur de référence* : elle les exclut. Le § 5.2.2 laissait cette vérification au constructeur.

**A4 — Date de clôture de l'OF.** `OFProduction.date_cloture` est enregistrée ; la valeur de référence à une date passée
en dépend.
- La clôture est refusée avant la déclaration du dernier colis de l'OF.
- Elle est aussi refusée en période verrouillée, même pour un OF d'essai ou en intermittent, qui ne passent pas
  d'écriture générale.

**A5 — Retours.** En permanent, un retour passe toujours au grand livre. En intermittent, il suit le mode de la vente
d'origine, comme le prévoit le tableau du § 5.2.2.
- *Pourquoi* : suivre la vente d'origine en permanent romprait l'égalité entre le compte de stock et la valeur de
  référence après un aller-retour de mode.

**A6 — Achats stockés.** Ils sont comparés par compte de stock : le 331 est partagé par trois catégories. Chaque
catégorie est listée avec sa valeur de référence.
- Si les catégories d'un même compte ont des comptes de variation différents, le compte ne se régularise pas seul : la
  page le signale « à régulariser à la main ».
- Le changement de mode est alors refusé tant qu'un écart y subsiste.

**A7 — Comptes d'une famille.** Ils sont lus dans la règle permanente qui porte à la fois le compte de stock et le compte
de variation.
| Famille | Règle | Compte de stock | Compte de variation | Centre de stock |
|---|---|---|---|---|
| Fond de tasse | CONSO_FDT | crédit (321) | débit (6032) | centre du crédit (STK-FDT) |
| Produits finis | ENTREE_PF | débit (361) | crédit (736) | centre du débit (STK-PF) |
| Achats stockés | catégorie d'articles | celui de la catégorie | celui de la catégorie | centre `achats_stockes` |

**A8 — Date d'un changement de mode.**
- Elle doit être :
  - postérieure au verrou ;
  - égale ou postérieure au dernier mouvement de la famille et à la dernière écriture de ses comptes de stock (le même
    jour est admis) ;
  - éventuellement future : le § 5.2.2 n'impose rien de plus.
- Une opération saisie après le changement suit le nouveau mode, quelle que soit sa date : il n'y a pas d'historique daté
  des modes (§ 5.2.2).
- L'égalité du compte de stock et de la valeur de référence est donc garantie à partir du dernier changement.

**A9 — Date d'une régularisation.** Elle doit être postérieure au verrou, et égale ou postérieure à la dernière
régularisation ou au dernier alignement du même compte.
- *Pourquoi* : une régularisation antérieure fausserait sans bruit le compte à la date plus récente (§ 2 : « des comptes
  de stock faux sans que personne le voie »).

**A10 — Démonstration.** Le stock initial du magasin (STOCK-INIT, 7 290 000 F) reçoit son écriture de reprise :
331 au débit, 4711 au crédit. Les comptes de la démonstration sont ainsi alignés.

**A11 — Réception de fond de tasse en intermittent.** La règle ACHAT_FDT ne porte que le compte débité (6021), sans
journal propre, comme ECART_ACHATS. L'écriture reste RECEPTION_FDT ou PRIME_FDT, et l'origine analytique ne change pas :
`achats_par_zone` reste identique.

**A12 — Libellé de la réconciliation.** La ligne devient « + Stocks en inventaire intermittent non régularisés ».

**A13 — Écran des paramètres.** Les trois clés de mode n'y sont plus modifiables, et leur fiche mène à la page.

---

### Task 1: Familles de stock, paramètres, mode des mouvements et référentiel du lot

**Files:**
- Modify: `core/models.py`
  - `PARAMS_DEFAUT` :
    - `MODE_INVENTAIRE_FDT` (« Mode d'inventaire du fond de tasse (PERMANENT ou INTERMITTENT) », `PERMANENT`) ;
    - `MODE_INVENTAIRE_PF` (« Mode d'inventaire des produits finis (PERMANENT ou INTERMITTENT) », `PERMANENT`).
  - `MODES_INVENTAIRE = [('PERMANENT', 'Permanent'), ('INTERMITTENT', 'Intermittent')]`.
  - `FAMILLES_STOCK = {'ACHATS': ('MODE_INVENTAIRE', 'Achats stockés'), 'FDT': ('MODE_INVENTAIRE_FDT', 'Fond de tasse'),
    'PF': ('MODE_INVENTAIRE_PF', 'Produits finis')}`.
  - `Parametre.clean()`.
  - `MouvementStock.mode` (« Mode d'inventaire », 12 caractères, `MODES_INVENTAIRE`, défaut PERMANENT, non éditable).
  - `mouvement(…, mode=None)`.
  - `SCHEMAS` :
    - `ACHAT_FDT`, après PRIME_FDT ;
    - `REGULARISATION_STOCK`, après ECART_INVENTAIRE ;
    - `ACHAT_FDT` va dans `SANS_JOURNAL`.
- Modify: `core/management/commands/initialiser.py`
  - `COMPTES` reçoit `('6021', 'Achats de fond de tasse')`, et `ACTIVITES_COMPTES` reçoit `'6021': 'ACHAT_FDT'` ;
  - `REGLES` reçoit `('ACHAT_FDT', None, '6021', None)` et `('REGULARISATION_STOCK', 'OD', None, None)`.
- Modify: `core/ecrans.py` (`Parametres.modifiable`).
- Modify: `achats/services.py` (`permanent()`) et `achats/views.py` (`etat_stocks`).
- Create: `core/migrations/0020_modes_inventaire.py`.
  - Contenu : AddField `mouvementstock.mode`, AlterField `regle comptable.evenement`, et RunPython `remplir_modes`
    (fonction de module).
  - `remplir_modes` passe à la valeur de `MODE_INVENTAIRE` les mouvements dont l'article a une catégorie, si cette valeur
    vaut INTERMITTENT.
- Modify: `core/fabrique.py`
  - `fdt_en_stock(kg, mois=date(2026, 3, 1), zone=None) -> LotFDT` : ticket du 5, réception et décompte du 28 ;
  - `colis_en_stock(…, essai=False)` s'en sert, et crée un OF d'essai quand `essai` est vrai.
- Create: `achats/tests_inventaire.py` (classes `Base` et `Familles`).

**Interfaces:**
- Produces:
  - `mode_inventaire(famille: str) -> str` :
    - INTERMITTENT si le paramètre de la famille vaut INTERMITTENT, sans tenir compte de la casse ;
    - PERMANENT sinon.
  - `famille_stock(article) -> str | None` :
    - `'FDT'` pour la catégorie MP ;
    - `'PF'` pour PF, ENCOURS et DECLASSE ;
    - `'ACHATS'` pour un article stockable rattaché à une catégorie d'articles ;
    - `None` sinon.
  - `mouvement(d, article, entrepot_, quantite, valeur, reference, libelle, lot=None, colis=None, mode=None)` : le mode
    vaut `mode`, sinon celui de la famille de l'article, sinon PERMANENT.
  - `MODES_INVENTAIRE` et `FAMILLES_STOCK`.
  - `core.fabrique.fdt_en_stock` et `colis_en_stock(…, essai=False)`.
  - `achats/tests_inventaire.Base`, avec :
    - `regler(famille, mode)` ;
    - `solde(numero, d=None) -> Decimal` (débit − crédit jusqu'à `d`) ;
    - `analytique(champ, **filtres) -> dict` (comme dans `achats/tests.py`) ;
    - `vendre(colis, d, prix=1000) -> FactureClient` (vente locale validée) ;
    - `retourner(facture, d) -> Avoir` (avoir RETOUR validé) ;
    - `recevoir(quantite, prix, d)` et `sortir(quantite, d)` : article `PNEU` de la catégorie PIECES, magasin U01-MAGA ;
    - `ligne(famille, d, compte=None) -> dict` (ligne de `etat_regularisation`, à partir de la tâche 6).

- [ ] **Step 1: Vérifier qu'aucune migration n'est en attente**

Run: `python manage.py makemigrations --check --dry-run`
Expected: « No changes detected ».

- [ ] **Step 2: Write the failing tests**

```python
J, FIN = date(2026, 3, 10), date(2026, 3, 31)


def jour(n):
    return date(2026, 3, n)


class Base(TestCase):
    """Référentiel de base ; FNE désactivée ; un seul centre de charge coûte 50 000 F la tonne de TSR."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        fne = ConfigurationFNE.courante()
        fne.mode = 'DESACTIVEE'
        fne.save()
        cls.usine = Usine.objects.get(code='U01')
        CentreCharge.objects.update(temps_par_tonne=0)
        CentreCharge.objects.filter(pk=CentreCharge.objects.filter(usine=cls.usine).first().pk).update(
            unite_cout='QUANTITE', cout_direct=0, pct_indirect=0, frais_generaux=50000)
        cls.acheteur = Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF')
        cls.fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur local')
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.pneu = Article.objects.create(code='PNEU', designation='Pneu', categorie='FG', unite='u',
                                          famille=CategorieArticle.objects.get(code='PIECES'))


class Familles(Base):
    def test_un_mode_par_famille(self):
        self.assertEqual({f: mode_inventaire(f) for f in FAMILLES_STOCK},
                         {'ACHATS': 'PERMANENT', 'FDT': 'PERMANENT', 'PF': 'PERMANENT'})
        self.regler('FDT', 'intermittent')
        self.assertEqual((mode_inventaire('FDT'), mode_inventaire('PF')), ('INTERMITTENT', 'PERMANENT'))
        self.regler('ACHATS', 'INTERMITTENT')
        self.assertFalse(acs.permanent())

    def test_famille_d_un_article(self):
        a = Article.objects.get
        self.assertEqual([famille_stock(a(code=c)) for c in ('FDT', 'TSR', 'TSR10', 'OFFSPECS')], ['FDT', 'PF', 'PF', 'PF'])
        self.assertEqual(famille_stock(self.pneu), 'ACHATS')
        service = Article.objects.create(code='SRV', designation='Travaux', categorie='FG', unite='u',
                                         famille=CategorieArticle.objects.get(code='TRAVAUX'))
        self.assertIsNone(famille_stock(service))

    def test_le_mouvement_garde_le_mode_de_sa_famille(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'T-1', 'Essai')
        pf = mouvement(J, 'TSR10', entrepot('PF', self.usine), 1260, 735000, 'T-1', 'Essai')
        force = mouvement(J, 'FDT', entrepot('FDT', self.usine), -10, -3500, 'T-1', 'Essai', mode='PERMANENT')
        self.assertEqual([m.mode for m in (fdt, pf, force)], ['INTERMITTENT', 'PERMANENT', 'PERMANENT'])

    def test_le_parametre_refuse_une_autre_valeur(self):
        p = Parametre.objects.get(cle='MODE_INVENTAIRE_PF')
        p.valeur = 'PERIODIQUE'
        with self.assertRaises(ValidationError):
            p.full_clean()
        p.valeur = 'Intermittent'
        p.full_clean()
        Parametre.objects.get(cle='DRC_REFERENCE').full_clean()         # les autres clés ne sont pas concernées

    def test_l_ecran_des_parametres_n_edite_plus_les_modes(self):
        self.client.force_login(User.objects.create_superuser('admin5', password='x'))
        for cle, attendu in (('MODE_INVENTAIRE', 302), ('MODE_INVENTAIRE_FDT', 302), ('MODE_INVENTAIRE_PF', 302),
                             ('DRC_REFERENCE', 200)):
            p = Parametre.objects.get(cle=cle)
            self.assertEqual(self.client.get(reverse('modifier', args=['parametres', p.pk])).status_code, attendu, cle)

    def test_initialiser_cree_le_referentiel(self):
        achat, regul = (RegleComptable.objects.get(evenement=e) for e in ('ACHAT_FDT', 'REGULARISATION_STOCK'))
        self.assertEqual((achat.journal, achat.compte_debit.numero, achat.compte_credit), (None, '6021', None))
        self.assertEqual((regul.journal.code, regul.compte_debit, regul.compte_credit), ('OD', None, None))
        self.assertEqual(Compte.objects.get(numero='6021').activite, 'ACHAT_FDT')
        self.assertEqual(set(Parametre.objects.filter(cle__startswith='MODE_INVENTAIRE').values_list('cle', 'valeur')),
                         {('MODE_INVENTAIRE', 'PERMANENT'), ('MODE_INVENTAIRE_FDT', 'PERMANENT'),
                          ('MODE_INVENTAIRE_PF', 'PERMANENT')})

    def test_migration_des_mouvements_existants(self):
        """Les mouvements existants prennent PERMANENT ; ceux des achats stockés, la valeur de MODE_INVENTAIRE."""
        self.regler('ACHATS', 'INTERMITTENT')
        achat = mouvement(J, self.pneu, self.magasin, 2, 2000, 'R-1', 'Réception', mode='PERMANENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'R-2', 'Réception', mode='PERMANENT')
        importlib.import_module('core.migrations.0020_modes_inventaire').remplir_modes(apps, None)
        achat.refresh_from_db()
        fdt.refresh_from_db()
        self.assertEqual((achat.mode, fdt.mode), ('INTERMITTENT', 'PERMANENT'))
```

`Base` reçoit en outre les aides listées dans les Interfaces (sauf `ligne`, ajoutée en tâche 6).
- `vendre` : `FactureClient.objects.create(client=self.acheteur, date=d)`, puis `cs.ajouter_colis(f, [colis.pk], prix)` et
  `cs.valider_facture_client(f)`.
- `retourner` : `cs.nouvel_avoir(f, 'RETOUR', 'Retour du client', d)`, puis `cs.valider_avoir(a)`.
- `recevoir` : commande, `soumettre_commande`, `valider_commande`, puis `valider_reception` de sa réception. La réception
  est datée `d` : régler sa date avant validation si elle n'hérite pas de celle de la commande.
- `sortir` : bon de sortie au centre MAINT-U01, puis `valider_sortie`.

- [ ] **Step 3: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire`
Expected: ERROR à l'import (`mode_inventaire`, `famille_stock`, `FAMILLES_STOCK` introuvables).

- [ ] **Step 4: Implement** ce qui est listé dans Files et Interfaces.
  - **`Parametre.clean()`** : pour les trois clés de `FAMILLES_STOCK`, une valeur autre que PERMANENT ou INTERMITTENT
    (casse indifférente) lève `ValidationError({'valeur': 'Valeur attendue : PERMANENT ou INTERMITTENT.'})`.
  - **`Parametres.modifiable(obj)`** : faux pour ces trois clés.
  - **`permanent()`** : `mode_inventaire('ACHATS') == 'PERMANENT'`.
  - **`etat_stocks`** : passe `mode_inventaire('ACHATS')` au gabarit.
  - **Schémas** :
    - `('ACHAT_FDT', 'Achat de fond de tasse en inventaire intermittent (compte débité à la réception et sur les primes)',
      '', 'compte crédité de la réception ou des primes', '')` ;
    - `('REGULARISATION_STOCK', 'Régularisation d\'un stock en inventaire intermittent (et alignement au changement de
      mode)', 'compte de stock de la famille', 'compte de variation de stock de la famille', '')`.
  - **Migration** : `makemigrations core --name modes_inventaire`, puis ajout de `remplir_modes` (`apps.get_model`, valeur
    lue dans `Parametre`) et du `RunPython(remplir_modes, migrations.RunPython.noop)`.

- [ ] **Step 5: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire && python manage.py test --parallel 4`
Expected: PASS ; 1045 + 7 tests verts.

- [ ] **Step 6: Commit** — « Stock : un mode d'inventaire par famille (achats stockés, fond de tasse, produits finis) ».

---

### Task 2: Écrire un flux de stock selon le mode (`comptabiliser_stock`)

**Files:**
- Modify: `core/models.py`
  - `ventiler(total, axes) -> list[tuple[Decimal, dict]]`, extrait d'`imputer` sans changer son comportement ;
  - `comptabiliser_stock(...)`.
- Test: `achats/tests_inventaire.py` (classe `Ecritures(Base)`).

**Interfaces:**
- Consumes: `regle`, `_axes_regle`, `deverser`, `verifier_periode`, `comptabiliser` (core).
- Produces:
  - **`ventiler(total, axes)`** :
    - `axes` est un dictionnaire ou une liste pondérée par « part » ;
    - la dernière part absorbe les arrondis ;
    - une part nulle sans quantité est omise ;
    - `imputer` s'en sert.
  - **`comptabiliser_stock(evenement, mode, d, libelle, montant, piece='', analytique_debit=None, analytique_credit=None)`**
    retourne l'écriture en permanent, ou la liste des lignes analytiques en intermittent :
    - **en permanent**, `comptabiliser(evenement, d, libelle, montant, piece=piece, analytique_debit=…,
      analytique_credit=…)` ;
    - **en intermittent** :
      - aucune écriture générale ; `verifier_periode(d)` d'abord ;
      - le compte de résultat de la règle (celui de ses deux comptes dont la nature n'est pas BILAN) porte deux jambes
        de déversements, origine = `evenement`, pièce = `piece` :
        - jambe du débit : `+montant`, sur les axes du débit complétés par le centre du débit de la règle ;
        - jambe du crédit : `−montant`, sur les axes du crédit complétés par le centre du crédit de la règle ;
      - chaque jambe est ventilée par `ventiler` ;
      - un montant nul ne crée rien ; une règle sans compte de résultat lève `ErreurMetier`.

- [ ] **Step 1: Write the failing tests**

```python
class Ecritures(Base):
    def lignes(self, piece):
        return sorted(EcritureAnalytique.objects.filter(piece=piece).values_list(
            'origine', 'activite', 'centre_cout__code', 'usine__code', 'quantite', 'montant'))

    def test_permanent_passe_l_ecriture_de_la_regle(self):
        axes = {'usine': self.usine}
        comptabiliser_stock('CONSO_FDT', 'PERMANENT', J, 'Consommation', 1000, piece='P-1',
                            analytique_debit={**axes, 'quantite': 10}, analytique_credit={**axes, 'quantite': -10})
        self.assertEqual((self.solde('6032'), self.solde('321')), (1000, -1000))

    def test_intermittent_deverse_les_memes_lignes_analytiques(self):
        axes = {'usine': self.usine}
        for mode, piece in (('PERMANENT', 'P-1'), ('INTERMITTENT', 'P-2')):
            comptabiliser_stock('CONSO_FDT', mode, J, 'Consommation', 1000, piece=piece,
                                analytique_debit={**axes, 'quantite': 10}, analytique_credit={**axes, 'quantite': -10})
        self.assertEqual(self.lignes('P-2'), self.lignes('P-1'))
        self.assertFalse(Ecriture.objects.filter(piece='P-2').exists())
        directs = EcritureAnalytique.objects.filter(piece='P-2')
        self.assertEqual({(e.compte.numero, e.deversement_direct) for e in directs}, {('6032', True)})

    def test_intermittent_ventile_par_grade(self):
        tsr10, offspecs = Article.objects.get(code='TSR10'), Article.objects.get(code='OFFSPECS')
        parts = [{'grade': tsr10, 'usine': self.usine, 'part': 2, 'quantite': 2520},
                 {'grade': offspecs, 'usine': self.usine, 'part': 1, 'quantite': 1260}]
        comptabiliser_stock('ENTREE_PF', 'INTERMITTENT', J, 'Production', D('1000.01'), piece='P-3',
                            analytique_debit=parts, analytique_credit=parts)
        self.assertEqual(self.analytique('centre_cout__code', piece='P-3'), {None: D('-1000.01'), 'STK-PF': D('1000.01')})
        self.assertEqual(self.analytique('grade__code', piece='P-3', activite='STOCK_PF'),
                         {'OFFSPECS': D('-333.34'), 'TSR10': D('-666.67')})

    def test_intermittent_montant_negatif_ou_nul(self):
        self.assertEqual(comptabiliser_stock('SORTIE_PF', 'INTERMITTENT', J, 'Retour', 0, piece='P-4'), [])
        comptabiliser_stock('SORTIE_PF', 'INTERMITTENT', J, 'Retour', -500, piece='P-5')
        self.assertEqual(self.analytique('activite', piece='P-5'), {'': 500, 'STOCK_PF': -500})

    def test_intermittent_refuse_une_periode_verrouillee(self):
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            comptabiliser_stock('CONSO_FDT', 'INTERMITTENT', J, 'Consommation', 1000, piece='P-6')
        self.assertFalse(EcritureAnalytique.objects.filter(piece='P-6').exists())
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.Ecritures`
Expected: ERROR, `ImportError` sur `comptabiliser_stock`.

- [ ] **Step 3: Implement** `ventiler` puis `comptabiliser_stock`, comme décrits dans Interfaces. `imputer` garde sa
  signature et son comportement ; la suite le vérifie.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Stock : écriture d'un flux selon le mode d'inventaire (déversement direct en intermittent) ».

---

### Task 3: Fond de tasse en inventaire intermittent

**Files:**
- Modify: `planteurs/services.py` (`generer_receptions_factures`).
  - En intermittent, RECEPTION_FDT et PRIME_FDT sont passées avec `compte_debit=compte_regle('ACHAT_FDT', 'debit')`.
  - En permanent, rien ne change.
- Modify: `production/services.py` (`_consommer`) : `comptabiliser_stock('CONSO_FDT', mode_inventaire('FDT'), …)`,
  mêmes axes qu'aujourd'hui.
- Test: `achats/tests_inventaire.py` (classe `FondDeTasse(Base)`).

**Interfaces:**
- Consumes: `mode_inventaire`, `comptabiliser_stock`, `fdt_en_stock`, `colis_en_stock`.

- [ ] **Step 1: Write the failing tests**

```python
class FondDeTasse(Base):
    def test_reception_et_prime_au_compte_d_achat(self):
        self.regler('FDT', 'INTERMITTENT')
        TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
        zone = ZoneCollecte.objects.create(code='ABOISSO', libelle='Aboisso')
        fdt_en_stock(3000, zone=zone)                     # 1 050 000 F reçus le 5 mars, 15 000 F de primes le 28
        self.assertEqual((self.solde('6021'), self.solde('321')), (1065000, 0))
        self.assertEqual(self.analytique('origine', centre_cout__code='STK-FDT', zone=zone, compte__numero='6021'),
                         {'PRIME_FDT': 15000, 'RECEPTION_FDT': 1050000})
        self.assertEqual(set(MouvementStock.objects.values_list('mode', flat=True)), {'INTERMITTENT'})

    def test_consommation_par_deversement(self):
        self.regler('FDT', 'INTERMITTENT')
        colis_en_stock({})                                 # 2 100 kg consommés : 735 000 F
        conso = EcritureAnalytique.objects.filter(origine='CONSO_FDT')
        self.assertFalse(LigneEcriture.objects.filter(compte__numero__in=('321', '6032')).exists())
        self.assertEqual(self.analytique('activite', origine='CONSO_FDT'), {'': -735000, 'ACHAT_FDT': 735000})
        quantites = dict(conso.order_by().values_list('centre_cout__code', 'activite').annotate(q=Sum('quantite'))
                         .values_list('centre_cout__code', 'q'))
        self.assertEqual(quantites, {'STK-FDT': -2100, None: 2100})          # −2 100 kg en stock, +2 100 kg consommés
        self.assertEqual({(e.compte.numero, e.deversement_direct) for e in conso}, {('6032', True)})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.FondDeTasse`
Expected: FAIL. La réception va au 321 (6021 vaut 0), et la consommation passe une écriture au 6032.

- [ ] **Step 3: Implement** comme indiqué dans Files.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire planteurs production gestion && python manage.py test --parallel 4`
Expected: PASS ; les tests du contrôle de gestion (permanent) sont inchangés.

- [ ] **Step 5: Commit** — « Fond de tasse : inventaire intermittent (achats au 6021, consommation par déversement) ».

---

### Task 4: Produits finis — clôture datée, colis déjà sortis, colis d'essai (corrections préalables, en permanent)

**Files:**
- Modify: `production/models.py` : `OFProduction.date_cloture` (« Date de clôture », date, vide, non éditable).
- Create: `production/migrations/0002_date_cloture.py`.
  - AddField, puis `RunPython(remplir_dates)` :
    - la date de l'analytique ENTREE_PF de pièce = numéro de l'OF ;
    - à défaut, celle de l'historique « Clôture » de l'OF (`objet_id`, action « Clôture », date locale) ;
    - à défaut, `of.date`.
  - Dépend de `core.0020`.
- Modify: `production/services.py`
  - `sortir_colis(colis_libelles, d, piece, libelle) -> Decimal` (nouveau) ;
  - `cloturer_of`.
- Modify: `ventes/services.py` (`expedier_sous_contrat`) et `compta/services.py` (`valider_facture_client`) : ils passent
  par `sortir_colis`.
- Modify: `compta/services.py` (`_comptabiliser_avoir_local`) : un colis d'essai revient au stock physique sans
  SORTIE_PF.
- Test: `achats/tests_inventaire.py` (classe `ProduitsFinis(Base)`).

**Interfaces:**
- Produces:
  - **`sortir_colis(colis_libelles, d, piece, libelle)`** :
    - `colis_libelles` = `[(colis, libellé du mouvement)]` ;
    - chaque colis sort à sa valeur de stock (mouvement de pièce `piece`) et passe à `expedie=True` ;
    - les colis d'OF de production font une seule SORTIE_PF : débit ventilé par grade, crédit ventilé par grade à kilos
      négatifs ;
    - retourne le coût sorti du stock comptable.
  - **`cloturer_of`** :
    - **contrôles** : `verifier_periode(d)` ; refus si `d` précède la plus récente date de déclaration des colis de l'OF,
      avec le message « La date de clôture ne peut précéder la déclaration du dernier colis (JJ/MM/AAAA). » ;
    - **date** : `date_cloture = d`, pour tout type d'OF ;
    - **OF de production** : pour chaque colis déjà sorti (`expedie`), complément = coût complet − Σ de ses mouvements de
      pièce = numéro de l'OF, mesuré avant la valorisation. La somme non nulle des compléments fait une SORTIE_PF :
      pièce = numéro de l'OF, libellé « Coût complet des colis déjà sortis — {numéro} », débit et crédit ventilés par
      `ventilation_par_grade(…, 0)` (0 kg).

- [ ] **Step 1: Write the failing tests**

```python
class ProduitsFinis(Base):
    def test_colis_vendu_avant_la_cloture_est_complete_a_la_cloture(self):
        a, b = colis_en_stock({}, {})
        self.vendre(a, jour(10))
        self.assertEqual(self.solde('361'), -735000)              # sorti à sa valeur de matière, OF ouvert
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        a.of.refresh_from_db()
        a.refresh_from_db()
        self.assertEqual((a.of.date_cloture, a.cout_revient), (jour(20), 798000))
        # Entrée 1 596 000, sortie de a 735 000 puis complément 63 000 : reste b, au coût complet.
        self.assertEqual((self.solde('361'), self.solde('736')), (798000, -798000))
        complement = EcritureAnalytique.objects.get(origine='SORTIE_PF', piece=a.of.numero, activite='STOCK_PF')
        self.assertEqual((complement.montant, complement.quantite, complement.grade.code), (63000, 0, 'TSR10'))

    def test_date_de_cloture_controlee(self):
        (c,) = colis_en_stock({})
        with self.assertRaises(ErreurMetier):
            prs.cloturer_of(c.of, data={'date': '2026-02-27'})       # avant la déclaration du 1er mars
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            prs.cloturer_of(c.of, data={'date': '2026-03-20'})       # période verrouillée
        c.of.refresh_from_db()
        self.assertEqual((c.of.statut, c.of.date_cloture), ('LANCE', None))

    def test_un_colis_d_essai_ne_touche_jamais_le_stock_comptable(self):
        (c,) = colis_en_stock({}, essai=True)
        prs.cloturer_of(c.of, data={'date': '2026-03-20'})
        f = self.vendre(c, jour(25))
        self.retourner(f, jour(26))
        self.assertFalse(EcritureAnalytique.objects.filter(origine__in=('ENTREE_PF', 'SORTIE_PF')).exists())
        self.assertEqual(self.solde('361'), 0)
        self.assertEqual(stock(colis=c), (1260, 735000))           # revenu au stock physique

    def test_migration_de_la_date_de_cloture(self):
        (a,), (e,) = colis_en_stock({}), colis_en_stock({}, essai=True)
        for of in (a.of, e.of):
            prs.cloturer_of(of, data={'date': '2026-03-20'})
        OFProduction.objects.update(date_cloture=None)
        importlib.import_module('production.migrations.0002_date_cloture').remplir_dates(apps, None)
        a.of.refresh_from_db()
        e.of.refresh_from_db()
        self.assertEqual((a.of.date_cloture, e.of.date_cloture), (jour(20), timezone.localdate()))
```

Le dernier attendu reflète le repli sur l'historique : un OF d'essai n'a pas d'ENTREE_PF, et son historique « Clôture »
est daté du jour du test.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.ProduitsFinis`
Expected:
- ERROR : `essai` ou `date_cloture` inconnus avant la fabrique ;
- puis FAIL : 361 = 861 000 au lieu de 798 000, et vente d'essai au 361.

- [ ] **Step 3: Implement** comme décrit dans Files et Interfaces. `expedier_sous_contrat` et `valider_facture_client`
  gardent leurs libellés de mouvement et d'écriture.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire production ventes compta core && python manage.py test --parallel 4`
Expected: PASS. Les attendus existants (`compta/tests.py:508-515`, `core/tests.py` Module5) sont inchangés.

- [ ] **Step 5: Commit** — « Produits finis : date de clôture, coût complet des colis sortis avant la clôture, colis d'essai hors du 361 ».

---

### Task 5: Produits finis en inventaire intermittent

**Files:**
- Modify: `production/services.py`
  - `cloturer_of` : ENTREE_PF et complément par `comptabiliser_stock(…, mode_inventaire('PF'), …)` ;
  - `sortir_colis` : SORTIE_PF par `comptabiliser_stock`.
- Modify: `compta/services.py` (`_comptabiliser_avoir_local`).
  - Le mode du retour vaut PERMANENT si les produits finis sont en permanent.
  - Sinon, il vaut le mode des mouvements de vente de la facture (pièce = numéro de facture).
  - Le mouvement de retour porte ce mode, et la SORTIE_PF inverse passe par `comptabiliser_stock` dans ce mode.
- Test: `achats/tests_inventaire.py` (classe `ProduitsFinisIntermittent(Base)`).

**Interfaces:**
- Consumes: `comptabiliser_stock`, `mode_inventaire`, `sortir_colis`, `MouvementStock.mode`.

- [ ] **Step 1: Write the failing tests**

```python
class ProduitsFinisIntermittent(Base):
    def test_cloture_et_ventes_sans_ecriture_generale(self):
        self.regler('PF', 'INTERMITTENT')
        a, b, c = colis_en_stock({}, {}, {})                 # 2 394 000 F de coût complet, 798 000 F par colis
        self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        self.vendre(b, jour(25))
        self.assertFalse(LigneEcriture.objects.filter(compte__numero__in=('361', '736')).exists())
        self.assertEqual(self.analytique('activite', origine='ENTREE_PF'), {'': 2394000, 'STOCK_PF': -2394000})
        # Sorties : a à sa matière (735 000), son complément (63 000), b au coût complet (798 000).
        self.assertEqual(self.analytique('activite', origine='SORTIE_PF'), {'': -1596000, 'STOCK_PF': 1596000})
        self.assertEqual(self.analytique('grade__code', centre_cout__code='STK-PF'), {'TSR10': 798000})   # c, en stock

    def test_le_retour_suit_le_mode(self):
        a, b = colis_en_stock({}, {})
        prs.cloturer_of(a.of, data={'date': '2026-03-05'})
        fa = self.vendre(a, jour(10))                         # permanent : grand livre
        self.regler('PF', 'INTERMITTENT')
        fb = self.vendre(b, jour(11))                         # intermittent : déversement
        ra, rb = self.retourner(fa, jour(12)), self.retourner(fb, jour(13))
        self.assertEqual(LigneEcriture.objects.get(ecriture__piece=ra.numero, compte__numero='361').debit, 798000)
        self.assertFalse(LigneEcriture.objects.filter(ecriture__piece=rb.numero, compte__numero='361').exists())
        self.assertEqual([MouvementStock.objects.get(reference=r.numero).mode for r in (ra, rb)],
                         ['PERMANENT', 'INTERMITTENT'])
        fb2 = self.vendre(b, jour(14))                        # encore en intermittent
        self.regler('PF', 'PERMANENT')
        rb2 = self.retourner(fb2, jour(15))                   # en permanent, le retour passe au grand livre
        self.assertEqual(LigneEcriture.objects.get(ecriture__piece=rb2.numero, compte__numero='361').debit, 798000)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.ProduitsFinisIntermittent`
Expected: FAIL. ENTREE_PF passe au 361 et au 736, et le retour de `fb` passe au grand livre.

- [ ] **Step 3: Implement** comme indiqué dans Files.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire production ventes compta && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Produits finis : inventaire intermittent (entrée, sorties et retours par déversement) ».

---

### Task 6: Valeur de référence, régularisation et changement de mode

**Files:**
- Create: `achats/inventaire.py`.
- Test: `achats/tests_inventaire.py`. Classes `Reference(Base)`, `Regularisation(Base)`, `ChangementDeMode(Base)` et
  `Invariant(Base)` ; `Base.ligne(famille, d, compte=None)`.

**Interfaces:**
- Consumes:
  - `mode_inventaire`, `FAMILLES_STOCK`, `regle`, `comptabiliser`, `periode_ouverte`, `journaliser` (core) ;
  - `OFProduction.date_cloture` (tâche 4).
- Produces:
  - **`valeur_reference(famille, d, compte_stock=None) -> Decimal`** : Σ `MouvementStock.valeur` datés au plus tard à `d` :
    - **FDT** : articles de catégorie MP ;
    - **PF** :
      - articles PF, ENCOURS, DECLASSE, colis d'OF de production ;
      - sans les mouvements de pièce = numéro de l'OF des colis dont l'OF n'est pas clôturé à `d` (`date_cloture` vide ou
        postérieure) ;
    - **ACHATS** : articles dont la catégorie a ce compte de stock.
  - **`solde_compte(compte, d) -> Decimal`** : débit − crédit des lignes datées au plus tard à `d`.
  - **`etat_regularisation(d) -> list[dict]`**.
    - Une ligne par compte de stock des catégories STOCKABLE (achats stockés, par numéro), puis FDT, puis PF.
    - Clés de chaque ligne :

      | Clé | Contenu |
      |---|---|
      | `famille`, `libelle`, `mode` | la famille et son mode |
      | `compte_stock`, `compte_variation`, `centre` | selon l'arbitrage A7 |
      | `categories` | `[(CategorieArticle, Decimal)]` pour les achats stockés, vide sinon |
      | `reference`, `solde`, `ecart` | `ecart` = référence − solde |
      | `regularisable` | intermittent, écart non nul, compte de variation unique et centre connus |
      | `motif` | pourquoi une ligne en écart ne se régularise pas |
      | `etat` | « aligné », « à régulariser », « écart à analyser » (permanent) ou « à régulariser à la main » |

  - **`regulariser_stocks(d, user=None) -> str`**.
    - Contrôles :
      - `periode_ouverte(d)` ;
      - une ligne à régulariser datée avant la dernière écriture `REG-STK-` de son compte de stock lève `ErreurMetier`.
    - Pour chaque ligne régularisable, une écriture `comptabiliser('REGULARISATION_STOCK', d, libellé, écart,
      piece=f'REG-STK-{d:%Y-%m}', compte_debit=stock, compte_credit=variation, analytique_debit={'centre_cout': centre},
      analytique_credit={'centre_cout': centre})`.
    - Le message nomme les familles régularisées, les écarts à analyser en permanent et les comptes à régulariser à la
      main. S'il n'y a rien à passer, il dit « … sont alignés au JJ/MM/AAAA : aucune écriture. ».
  - **`changer_mode(famille, mode, d, user=None) -> str`**.
    - Contrôles :
      - famille connue ; mode PERMANENT ou INTERMITTENT, différent du mode actuel ;
      - `periode_ouverte(d)` ;
      - `d` ≥ dernier mouvement de la famille et ≥ dernière ligne de ses comptes de stock.
    - Si une ligne de la famille est en écart sans pouvoir s'aligner seule, `ErreurMetier`.
    - Sinon, l'écriture d'alignement de chaque ligne en écart (même forme que la régularisation), puis le paramètre
      (`save()`) et `journaliser(user, parametre, 'Changement de mode d\'inventaire', 'PERMANENT → INTERMITTENT au
      JJ/MM/AAAA')`.
    - Le message dit « {Famille} en inventaire {mode} à compter du JJ/MM/AAAA. » et indique l'alignement passé, ou
      qu'il n'y en a pas.

- [ ] **Step 1: Write the failing tests**

```python
class Reference(Base):
    def test_produits_finis_a_la_cloture_de_l_of(self):
        a, b = colis_en_stock({}, {})
        self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        dates = (jour(5), jour(10), jour(19), jour(20))
        self.assertEqual([inv.valeur_reference('PF', d) for d in dates], [0, -735000, -735000, 798000])
        self.assertEqual([self.solde('361', d) for d in dates], [0, -735000, -735000, 798000])

    def test_les_colis_d_essai_n_y_entrent_pas(self):
        colis_en_stock({}, essai=True)
        self.assertEqual(inv.valeur_reference('PF', FIN), 0)

    def test_fond_de_tasse_et_achats_stockes_par_compte(self):
        colis_en_stock({})                                     # consommé le 1er, reçu le 5
        self.assertEqual((inv.valeur_reference('FDT', jour(4)), inv.valeur_reference('FDT', FIN)), (-735000, 0))
        self.recevoir(10, 1000, jour(12))
        self.sortir(4, jour(15))
        l331, l335 = self.ligne('ACHATS', FIN, '331'), self.ligne('ACHATS', FIN, '335')
        self.assertEqual((l331['reference'], l335['reference']), (6000, 0))
        self.assertEqual([(c.code, v) for c, v in l331['categories']], [('CARBURANT', 0), ('INTRANTS', 0), ('PIECES', 6000)])


class Regularisation(Base):
    def test_passe_l_ecart_des_familles_en_intermittent(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)                                     # 1 050 000 F au 6021, rien au 321
        l = self.ligne('FDT', FIN)
        self.assertEqual((l['reference'], l['solde'], l['ecart'], l['etat']), (1050000, 0, 1050000, 'à régulariser'))
        self.assertIn('Fond de tasse', inv.regulariser_stocks(FIN))
        e = Ecriture.objects.get(piece='REG-STK-2026-03')
        self.assertEqual(sorted(LigneEcriture.objects.filter(ecriture=e).values_list('compte__numero', 'debit', 'credit')),
                         [('321', 1050000, 0), ('6032', 0, 1050000)])
        self.assertEqual(set(EcritureAnalytique.objects.filter(ligne__ecriture=e).values_list('centre_cout__code', 'activite')),
                         {('STK-FDT', '')})
        self.assertEqual(gs.reconciliation(date(2026, 3, 1), FIN)['stockes'], 0)
        self.assertIn('aucune écriture', inv.regulariser_stocks(FIN))      # relancée : rien à passer
        self.assertEqual(Ecriture.objects.filter(piece='REG-STK-2026-03').count(), 1)

    def test_un_ecart_en_permanent_s_analyse_sans_se_regulariser(self):
        ecrire('OD', J, 'Saisie erronée', [('361', None, 1000, 0), ('4081', None, 0, 1000)])
        l = self.ligne('PF', FIN)
        self.assertEqual((l['mode'], l['ecart'], l['regularisable'], l['etat']), ('PERMANENT', -1000, False, 'écart à analyser'))
        inv.regulariser_stocks(FIN)
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())

    def test_compte_partage_par_des_categories_aux_variations_differentes(self):
        self.regler('ACHATS', 'INTERMITTENT')
        CategorieArticle.objects.filter(code='INTRANTS').update(compte_variation=Compte.objects.get(numero='6032'))
        self.recevoir(10, 1000, J)
        l = self.ligne('ACHATS', FIN, '331')
        self.assertEqual((l['ecart'], l['regularisable'], l['etat']), (10000, False, 'à régulariser à la main'))
        self.assertIn('variation', l['motif'])
        inv.regulariser_stocks(FIN)
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())

    def test_dates_de_regularisation_refusees(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            inv.regulariser_stocks(FIN)                                    # période verrouillée
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='')
        inv.regulariser_stocks(FIN)
        with self.assertRaises(ErreurMetier):
            inv.regulariser_stocks(jour(20))                               # avant la régularisation du 31


class ChangementDeMode(Base):
    def test_aligne_le_compte_puis_change_le_parametre(self):
        ecrire('OD', J, 'Saisie erronée', [('321', None, 1000, 0), ('4081', None, 0, 1000)])
        message = inv.changer_mode('FDT', 'INTERMITTENT', FIN)
        self.assertEqual(mode_inventaire('FDT'), 'INTERMITTENT')
        e = Ecriture.objects.get(piece='REG-STK-2026-03')
        self.assertEqual(sorted(LigneEcriture.objects.filter(ecriture=e).values_list('compte__numero', 'debit', 'credit')),
                         [('321', 0, 1000), ('6032', 1000, 0)])
        self.assertEqual(self.ligne('FDT', FIN)['ecart'], 0)
        self.assertTrue(Historique.objects.filter(action='Changement de mode d\'inventaire').exists())
        self.assertIn('intermittent', message)

    def test_controles_du_changement_de_mode(self):
        fdt_en_stock(3000)                                     # dernier mouvement : 5 mars
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'PERMANENT', FIN)                       # déjà en permanent
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'INTERMITTENT', jour(4))                # avant le dernier mouvement
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'INTERMITTENT', FIN)                    # période verrouillée
        self.assertEqual(mode_inventaire('FDT'), 'PERMANENT')


class Invariant(Base):
    def verifier(self, *dates):
        for d in dates:
            for l in inv.etat_regularisation(d):
                self.assertEqual(l['solde'], l['reference'], f'{l["libelle"]} ({l["compte_stock"].numero}) au {d}')

    def test_en_permanent_chaque_compte_de_stock_egale_sa_reference(self):
        TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
        a, b, c = colis_en_stock({}, {}, {})
        fdt_en_stock(3000)
        fa = self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        self.vendre(b, jour(25))
        self.retourner(fa, jour(26))
        self.recevoir(10, 1000, jour(12))
        self.sortir(4, jour(15))
        self.verifier(*(jour(n) for n in range(1, 32)))

    def test_un_aller_retour_de_mode_garde_l_invariant(self):
        a, b, c = colis_en_stock({}, {}, {})
        prs.cloturer_of(a.of, data={'date': '2026-03-05'})
        inv.changer_mode('PF', 'INTERMITTENT', jour(6))
        inv.changer_mode('FDT', 'INTERMITTENT', jour(6))
        fa = self.vendre(a, jour(10))
        self.retourner(fa, jour(11))
        self.vendre(b, jour(12))
        fdt_en_stock(3000, mois=date(2026, 4, 1))              # reçu au 6021 le 5 avril
        inv.changer_mode('PF', 'PERMANENT', jour(20))
        inv.changer_mode('FDT', 'PERMANENT', date(2026, 4, 6))
        self.vendre(c, jour(25))
        fdt_en_stock(1000, mois=date(2026, 5, 1))
        self.verifier(date(2026, 4, 6), date(2026, 4, 30), date(2026, 5, 5), date(2026, 5, 31))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.Reference achats.tests_inventaire.Regularisation
achats.tests_inventaire.ChangementDeMode achats.tests_inventaire.Invariant`
Expected: ERROR, `achats.inventaire` introuvable.

- [ ] **Step 3: Implement** `achats/inventaire.py` comme décrit dans Interfaces. Libellés :
  - régularisation : « Régularisation du stock — {libellé} au JJ/MM/AAAA » ;
  - alignement : « Alignement avant inventaire {mode} — {libellé} ».

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Stock : valeur de référence, régularisation périodique et changement de mode par famille ».

---

### Task 7: Page « Régularisation des stocks » et lien depuis les paramètres

**Files:**
- Modify: `achats/views.py`
  - `regularisation_stocks(request)` : GET `?date=`, POST `action` ∈ {`regulariser`, `changer`} ;
  - la date vaut celle du formulaire, sinon aujourd'hui.
- Create: `achats/templates/achats/regularisation_stocks.html`.
- Modify: `kode/urls.py` : `path('achats/regularisation-stocks/', av.regularisation_stocks, name='regularisation_stocks')`.
- Modify: `achats/ecrans.py` : `page(G, 'Régularisation des stocks', 'regularisation_stocks', [COMPTA, ADMIN])`.
- Modify: `core/ecrans.py` : `Parametres.liens(obj)` → `[('Changer de mode d\'inventaire',
  reverse('regularisation_stocks'))]` pour les trois clés de mode.
- Test: `achats/tests_inventaire.py` (classe `Page(Base)`).

**Interfaces:**
- Consumes: `etat_regularisation`, `regulariser_stocks`, `changer_mode` (tâche 6).
- Page :
  - **sous-titre** : rappel de la règle (valeur de référence, compte de stock, journal OD, pièce REG-STK-AAAA-MM) ;
  - **formulaire de date** ;
  - **tableau** : famille, mode, compte de stock, compte de variation, valeur de référence, solde comptable, écart, état.
    Les catégories des achats stockés y figurent en sous-lignes avec leur valeur de référence ;
  - **bouton** « Régulariser au JJ/MM/AAAA » quand une ligne est « à régulariser » ;
  - **par famille**, un formulaire « Passer en inventaire {autre mode} au [date] ».
  - Chaque POST demande une confirmation, comme les actions existantes.

- [ ] **Step 1: Write the failing tests**

```python
class Page(Base):
    def entrer(self, *roles):
        u = User.objects.create_user(f'u{User.objects.count()}', password='x')
        u.groups.add(*Group.objects.filter(name__in=roles))
        self.client.force_login(u)

    def test_acces_reserve_a_la_comptabilite(self):
        self.entrer(MAGASIN)
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 403)
        self.entrer(COMPTA)
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 200)

    def test_affiche_les_familles_a_la_date(self):
        self.entrer(COMPTA)
        self.recevoir(10, 1000, J)
        r = self.client.get(reverse('regularisation_stocks') + '?date=2026-03-31')
        for texte in ('Achats stockés', 'Fond de tasse', 'Produits finis', '331', '335', 'PIECES', '10 000'):
            self.assertContains(r, texte)

    def test_regulariser_depuis_la_page(self):
        self.entrer(COMPTA)
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        r = self.client.post(reverse('regularisation_stocks'), {'action': 'regulariser', 'date': '2026-03-31'}, follow=True)
        self.assertContains(r, 'Fond de tasse')
        self.assertTrue(Ecriture.objects.filter(piece='REG-STK-2026-03').exists())

    def test_changer_de_mode_depuis_la_page(self):
        self.entrer(ADMIN)
        self.client.post(reverse('regularisation_stocks'),
                         {'action': 'changer', 'famille': 'PF', 'mode': 'INTERMITTENT', 'date': '2026-03-31'})
        self.assertEqual(mode_inventaire('PF'), 'INTERMITTENT')

    def test_une_erreur_s_affiche_sans_rien_passer(self):
        self.entrer(COMPTA)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        r = self.client.post(reverse('regularisation_stocks'),
                             {'action': 'changer', 'famille': 'PF', 'mode': 'INTERMITTENT', 'date': '2026-03-31'},
                             follow=True)
        self.assertContains(r, 'verrouillée')
        self.assertEqual(mode_inventaire('PF'), 'PERMANENT')

    def test_la_fiche_du_parametre_mene_a_la_page(self):
        self.client.force_login(User.objects.create_superuser('admin7', password='x'))
        p = Parametre.objects.get(cle='MODE_INVENTAIRE_PF')
        self.assertContains(self.client.get(reverse('detail', args=['parametres', p.pk])), reverse('regularisation_stocks'))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.Page`
Expected: ERROR, `NoReverseMatch` sur `regularisation_stocks`.

- [ ] **Step 3: Implement** comme décrit dans Files et Interfaces. Le gabarit suit `immobilisations/dotations.html` :
  titre, sous-titre, tableau `.tableau`, formulaires POST avec `csrf_token`.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats.tests_inventaire core.tests && python manage.py test --parallel 4`
Expected: PASS. Le parcours de tous les écrans (`core.tests`) inclut la nouvelle page.

- [ ] **Step 5: Commit** — « Stock : page de régularisation des stocks et de changement de mode ».

---

### Task 8: Acceptation — scénario des deux modes, démonstration, contrôle de gestion et documentation

**Files:**
- Modify: `gestion/services.py` (docstring de `reconciliation`).
- Modify: `gestion/templates/gestion/reconciliation.html` et `gestion/templates/gestion/resultat.html` : libellé
  « + Stocks en inventaire intermittent non régularisés ».
- Modify: `core/management/commands/initialiser.py` (`demo_parc`) : après les deux mouvements STOCK-INIT,
  `ecrire('OD', jour(75), 'Reprise du stock initial du magasin', [('331', None, 7290000, 0), ('4711', None, 0, 7290000)],
  'STOCK-INIT')`.
- Modify: `achats/tests.py` (classe `Ecrans`, qui charge la démonstration) : `test_la_demonstration_est_alignee`.
- Modify: `README.md`. Il faut décrire :
  - la correction M2-2 : familles, modes, page, régularisation, changement de mode ;
  - les corrections préalables des produits finis ;
  - les limites restantes : une opération saisie après un changement de mode suit le nouveau mode quelle que soit sa
    date ; des catégories qui partagent un compte de stock avec des comptes de variation différents se régularisent à la
    main.
- Test: `achats/tests_inventaire.py` (classe `DeuxModes(Base)`).

**Interfaces:**
- Consumes: tout le lot ; `gestion.services` : `realise`, `cascade`, `grades`, `ecarts_par_of`, `reconciliation`.

- [ ] **Step 1: Write the failing tests**

```python
class Annuler(Exception):
    pass


class DeuxModes(Base):
    def jouer(self, mode):
        """Le même mois joué dans un mode, puis annulé : les chiffres du contrôle de gestion et de la réconciliation."""
        chiffres = {}
        try:
            with transaction.atomic():
                self.regler('FDT', mode)
                self.regler('PF', mode)
                TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
                a, b, c = colis_en_stock({}, {}, {'p0': D('20')})        # c déclassé : deux grades
                fdt_en_stock(3000)
                self.vendre(a, jour(10))
                prs.cloturer_of(a.of, data={'date': '2026-03-20'})
                self.retourner(self.vendre(b, jour(25)), jour(26))
                debut = date(2026, 3, 1)
                chiffres['gestion'] = gs.realise(debut, FIN)
                chiffres['cascade'] = {g.code: gs.cascade(debut, FIN, grade=g) for g in gs.grades()}
                chiffres['ecarts'] = [(l['of'].numero, l['kg_fdt'], l['matiere']) for l in gs.ecarts_par_of(debut, FIN)]
                chiffres['couts'] = sorted(Colis.objects.values_list('numero_serie', 'cout_revient'))
                chiffres['avant'] = gs.reconciliation(debut, FIN)
                inv.regulariser_stocks(FIN)
                chiffres['apres'] = gs.reconciliation(debut, FIN)
                raise Annuler
        except Annuler:
            pass
        return chiffres

    def test_le_controle_de_gestion_ne_depend_pas_du_mode(self):
        p, i = self.jouer('PERMANENT'), self.jouer('INTERMITTENT')
        for cle in ('gestion', 'cascade', 'ecarts', 'couts'):
            self.assertEqual(p[cle], i[cle], cle)
        self.assertEqual((p['avant']['ecart'], i['avant']['ecart']), (0, 0))
        self.assertEqual(p['avant']['resultat_gestion'], i['avant']['resultat_gestion'])
        self.assertEqual(p['avant']['stockes'], 0)
        self.assertNotEqual(i['avant']['stockes'], 0)          # seuls les stocks en attente diffèrent…
        self.assertEqual(p['apres'], i['apres'])                # … et la régularisation les rapproche
```

Dans `achats.tests.Ecrans` :

```python
    def test_la_demonstration_est_alignee(self):
        lignes = inv.etat_regularisation(timezone.localdate())
        self.assertEqual({(l['famille'], l['mode']) for l in lignes},
                         {('ACHATS', 'PERMANENT'), ('FDT', 'PERMANENT'), ('PF', 'PERMANENT')})
        self.assertEqual([l['ecart'] for l in lignes], [0] * len(lignes))
        self.client.force_login(User.objects.get(username='compta'))
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 200)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test achats.tests_inventaire.DeuxModes achats.tests.Ecrans.test_la_demonstration_est_alignee`
Expected:
- `DeuxModes` doit passer dès les tâches 3 à 6. S'il échoue, c'est un écart de mode à corriger dans la tâche fautive,
  avec un `Ruling:` au registre.
- Le test de la démonstration échoue sur le 331 : écart de 7 290 000.

- [ ] **Step 3: Implement** l'écriture de reprise de la démonstration, les libellés de la réconciliation et le README.

- [ ] **Step 4: Run the tests and the suite, then check the demo**

Run: `python manage.py test --parallel 4`
Expected: PASS. `gestion/tests.py` garde un écart et un nombre de lignes non imputées nuls sur la démonstration.

- [ ] **Step 5: Commit** — « Stock : scénario permanent / intermittent, démonstration alignée, documentation du lot 5 ».
