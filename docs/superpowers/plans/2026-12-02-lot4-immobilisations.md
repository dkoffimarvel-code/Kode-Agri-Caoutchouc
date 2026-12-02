# Lot 4 — Immobilisations : dépréciation, réévaluation, unités d'œuvre, factures, inventaire, import, annulations : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : les corrections M3-1 à M3-5 du module 3. Une immobilisation se déprécie, se réévalue, s'amortit au besoin
sur les relevés de son compteur, regroupe plusieurs factures, se compte lors d'un inventaire physique, s'importe en masse,
et sa mise en service ou ses dotations comptabilisées s'annulent par une demande approuvée.

**Architecture** : les chiffres d'une fiche découlent désormais de ses événements (`valeur_brute`,
`amortissements_cumules`, `depreciation`, `vnc`), calculés sur ses relations préchargeables. Chaque événement qui change
la valeur nette passe son écriture puis recalcule le reste du plan (`replanifier`), sans toucher aux échéances
comptabilisées ni à la date de fin. Les unités d'œuvre n'ont pas d'échéancier d'avance : la routine des dotations crée
chaque mois l'échéance des unités relevées. Les annulations passent par le circuit d'approbation du lot 1
(`DemandeApprouvable`) et s'exécutent par écritures inverses.

**Pile technique** : Django 5.2, SQLite, openpyxl.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.3 (avec § 5.1 pour le
circuit d'approbation, § 2 pour le hors périmètre, § 6 pour la mise à jour et la démonstration).

## Contraintes globales

- **Cadre** : écrans par `core/crud.py` (`Ressource`, `Action`, `Lignes`, `Choix`, `page`, `prefetch`) ; règles dans
  `immobilisations/services.py`, qui lèvent `ErreurMetier`.
- **Comptabilité** :
  - écritures par `ecrire` / `comptabiliser`, aucune datée au plus tard à `DATE_VERROU` (`verifier_periode`) ;
  - une écriture passée ne se modifie jamais : une annulation est une écriture inverse, datée dans une période ouverte ;
  - chaque événement nouveau a son entrée dans `SCHEMAS`, sa règle et sa ligne dans les règles d'`initialiser`.
- **Analytique** : les lignes 6914 et 7914 portent le centre de coûts et le site de la fiche, comme les dotations ; la
  réévaluation n'a pas d'analytique.
- **Numérotation** : souches DPI, RVI, INI et DAI créées par `initialiser`.
- **`initialiser`** : il reste rejouable, et `--demo` montre chaque nouveauté.
- **Mise à jour** : une base existante passe par les migrations puis `initialiser`, sans perte ; le lien un-à-un
  `LigneFacture.immobilisation` devient une clé étrangère sans perdre un lien.
- **Requêtes** : la liste des fiches et la page du parc gardent un nombre de requêtes indépendant du nombre de fiches et
  d'événements (`Ressource.prefetch` du lot 2).
- **Rôles** : COMPTA et ADMIN agissent ; CDG consulte ; DG consulte aussi l'inventaire.
- **Hors périmètre** : amortissement dérogatoire, approche par composants, virement de l'écart de réévaluation en
  réserves.
- **Non-régression** : la suite actuelle (après la fusion du lot 3) reste verte.
- **Commandes** :
  - elles se lancent depuis `/home/user/erp-kode-lot4` ;
  - `exemples/*.csv`, régénérés par la démonstration, se restaurent par `git checkout -- exemples/` avant chaque
    commit ; seul le nouveau fichier d'exemple de l'import (tâche 9) se commite, une fois ;
  - les commits sont rédigés en français et se terminent par les deux lignes d'attribution.
- **Tests** : les nouveaux tests vont dans `immobilisations/tests_evenements.py`, sur la base `Base` de
  `immobilisations/tests.py` (fiche de 12 000 000 F, matériel linéaire sur 10 ans, 100 000 F par mois dès janvier 2026).

## Points de vigilance

1. **Requêtes du parc** : des fiches nombreuses, avec dépréciations, réévaluations, compléments et dotations, ne
   multiplient pas les requêtes de la liste ni de la page du parc. Test : `test_le_parc_ne_depend_pas_du_nombre_de_fiches`
   (tâche 1), étendu à chaque relation ajoutée.
2. **Ordre des événements** : une dépréciation, une réévaluation ou une sortie ne laisse aucune dotation due avant sa
   date, y compris pour un bien en unités d'œuvre, qui n'a pas d'échéance prévue. Tests :
   `test_les_dotations_anterieures_doivent_etre_comptabilisees` (tâche 2),
   `test_depreciation_d_un_bien_en_unites_exige_ses_dotations_a_jour` (tâche 4).
3. **Période verrouillée** : un événement daté dans la période verrouillée est refusé ; une annulation y retrouve des
   dotations et se date au lendemain du verrou. Tests : `test_controles` (tâche 2),
   `test_annulation_datee_au_lendemain_du_verrou` (tâche 8).
4. **Sortie après événements** : valeur nette, écriture et résultat de cession tiennent compte de la dépréciation, de la
   réévaluation, des compléments et des unités. Tests : `test_la_sortie_solde_la_depreciation` (tâche 2),
   `test_la_sortie_apres_reevaluation` (tâche 3), `test_la_sortie_utilise_les_releves_jusqu_a_sa_date` (tâche 4),
   `test_complement_sur_une_fiche_en_service` (tâche 5).
5. **Base existante** : les fiches en service reçoivent le compte de dépréciation de leur catégorie ; les liens
   facture–fiche survivent au passage en clé étrangère. Tests :
   `test_initialiser_complete_le_compte_de_depreciation` (tâche 2), `test_la_fiche_liste_ses_factures_d_origine`
   (tâche 5), et la mise à jour de la vérification finale.

---

### Task 1: Valeurs d'une immobilisation et recalcul du plan (§ 5.3.1)

**Files:**
- Modify: `immobilisations/models.py`
  - `Immobilisation` : champs `base_plan` (« Base du plan en cours », décimal, vide, non éditable) et `date_effet_plan`
    (« Plan recalculé à partir du », date, vide, non éditable) ;
  - méthodes `valeur_brute()`, `amortissements_cumules()`, `depreciation()`, `vnc()` ;
  - `plan(arret=None)` part de `base_plan` à `date_effet_plan` quand ils sont renseignés ;
  - `SortieImmobilisation.apercu` passe par ces méthodes.
- Modify: `immobilisations/services.py` (`replanifier`, `parc`, `valider_sortie`, `tableau_annuel`)
- Modify: `immobilisations/ecrans.py` (`Parc.prefetch`, `valeur_brute` dans la section « Acquisition »)
- Modify: `maintenance/indicateurs.py` (`arbitrage` : `valeur_brute()` et `vnc()`)
- Create: migration `immobilisations/migrations/00xx_valeurs_et_plan.py`
- Test: `immobilisations/tests_evenements.py` (classe `Valeurs(Base)`)

**Interfaces:**
- Produces:
  - `Immobilisation.valeur_brute() -> Decimal` : `valeur` (complétée en tâches 3 et 5) ;
  - `Immobilisation.amortissements_cumules() -> Decimal` : antérieurs + échéances comptabilisées (complétée en
    tâche 3) ; un bien sorti du parc vaut `valeur_brute() − depreciation()` ;
  - `Immobilisation.depreciation() -> Decimal` : zéro (complétée en tâche 2) ;
  - `Immobilisation.vnc() -> Decimal` : `valeur_brute() − amortissements_cumules() − depreciation()`, nulle hors du parc ;
  - chaque méthode somme `relation.all()` en Python, pour que `prefetch_related` la serve ;
  - `services.replanifier(immo, date_effet) -> int` : nombre d'échéances PREVUE recalculées ;
  - `Parc.prefetch = ('echeances',)`, que les tâches suivantes complètent.

- [ ] **Step 1: Write the failing tests**

```python
class Valeurs(Base):
    def test_replanifier_sans_evenement_ne_change_rien(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.replanifier(i, date(2026, 4, 15)), 117)          # ramenée au 1er du mois
        e = list(i.echeances.order_by('date'))
        self.assertEqual([x.statut for x in e[:4]], ['COMPTABILISEE'] * 3 + ['PREVUE'])
        self.assertEqual({x.montant for x in e}, {100000})
        self.assertEqual((e[3].cumul, e[3].vnc, e[-1].date), (400000, 11600000, date(2035, 12, 31)))
        i.refresh_from_db()
        self.assertEqual((i.base_plan, i.date_effet_plan), (11700000, date(2026, 4, 1)))

    def test_valeurs_de_la_fiche(self):
        i = self.en_service(amortissements_anterieurs=1200000, date_reprise=date(2026, 1, 1))
        s.comptabiliser_dotations(date(2026, 2, 1))                        # 2 × 90 000
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.depreciation(), i.vnc()),
                         (12000000, 1380000, 0, 10620000))

    def test_le_parc_ne_depend_pas_du_nombre_de_fiches(self):
        """Liste des fiches et page du parc : 4 fiches de plus, dotées, ne changent pas le nombre de requêtes."""
```

Le dernier test mesure `/e/immobilisations/` et la page du parc (`reverse('immobilisations-parc')`) avec
`CaptureQueriesContext`, après `reset_queries()`, crée quatre fiches en service, comptabilise leurs dotations, mesure
de nouveau et compare.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Valeurs`
Expected: ERROR, `AttributeError` sur `replanifier` ou `valeur_brute`.

- [ ] **Step 3: Implement**
  - **`replanifier(immo, date_effet)`** (sans effet pour un bien en unités d'œuvre, tâche 4) :
    - la date d'effet est ramenée au 1er de son mois ;
    - les échéances PREVUE datées à partir de ce jour sont supprimées ; les comptabilisées restent ;
    - base = `vnc()` − les échéances PREVUE restantes (antérieures) ; `base_plan` et `date_effet_plan` sont enregistrés ;
    - le reste du plan est `echeancier(base, duree, methode, date_mise_en_service, coefficient, 0, date_effet)` : la
      durée qui reste court jusqu'à la date de fin initiale ;
    - les échéances recréées portent leur cumul et leur valeur nette d'affichage, à partir de
      `amortissements_cumules()` + les PREVUE antérieures.
  - **`plan(arret)`** : avec `date_effet_plan`, `echeancier(base_plan, …, 0, date_effet_plan, arret)` ; sinon, comme
    aujourd'hui. `dotations_jusqu_au` et la sortie suivent donc le plan en cours.
  - **Calculs existants** : `parc()` (lignes, regroupements, indicateurs), `valider_sortie` (crédit du compte
    d'immobilisation par `valeur_brute()`), `SortieImmobilisation.apercu` et `arbitrage` passent par les méthodes.
    `parc()` précharge les relations (`prefetch_related`) au lieu de son agrégat des dotations.
  - `generer_tableau` reste réservée à la mise en service.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS ; la suite reste verte.

- [ ] **Step 5: Commit** — « Immobilisations : valeurs issues des événements et recalcul du plan ».

---

### Task 2: Dépréciation (§ 5.3.2)

**Files:**
- Modify: `immobilisations/models.py`
  - `Regles.compte_depreciation` (« Compte de dépréciation », comptes commençant par 29, vide), dans `REGLES` ;
  - `DepreciationImmobilisation(Document)`, souche DPI : `immobilisation` (en service, `related_name='depreciations'`),
    `date`, `sens` (DOTATION, REPRISE), `montant`, `motif`, `statut` (BROUILLON → VALIDEE, non éditable), `ecriture`
    (non éditable) ;
  - `Immobilisation.depreciation()` = Σ dotations − Σ reprises validées.
- Modify: `immobilisations/services.py`
  - `controler_date_evenement(immo, jour)` ;
  - `valider_depreciation(dpi, user=None, data=None) -> str` ;
  - `valider_sortie` : solde du 29x.
- Modify: `immobilisations/ecrans.py`
  - écran `Depreciations` (slug `depreciations-immobilisations`) ;
  - sur la fiche : lignes « Dépréciations », lien « Déprécier ou reprendre », `compte_depreciation` et `depreciation`
    dans les sections ; `Parc.prefetch` reçoit `depreciations`.
- Modify: `immobilisations/taches.py` (« Dépréciations et réévaluations à valider »)
- Modify: `core/models.py` (`SCHEMAS` : `DEPRECIATION_IMMOBILISATION`, `REPRISE_DEPRECIATION_IMMOBILISATION`)
- Modify: `core/management/commands/initialiser.py`
  - comptes 2931, 2941, 2944, 2945, 6914 et 7914 ;
  - règles `('DEPRECIATION_IMMOBILISATION', 'OD', '6914', None)` et
    `('REPRISE_DEPRECIATION_IMMOBILISATION', 'OD', None, '7914')` ;
  - souche DPI ;
  - comptes de dépréciation des catégories (BATIMENTS 2931, MATERIEL 2941, BUREAU 2944, TRANSPORT 2945), puis des
    fiches qui n'en ont pas, d'après leur catégorie ; seulement là où le champ est vide.
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `Depreciations(Base)`)

**Interfaces:**
- Consumes: `vnc()`, `depreciation()`, `replanifier` (tâche 1).
- Produces:
  - `dotations_a_jour(immo, jour) -> bool` : aucune échéance PREVUE datée avant `jour` (étendu aux unités d'œuvre en
    tâche 4) ;
  - `controler_date_evenement(immo, jour)` : bien en service, date ni future ni antérieure au début de l'amortissement,
    période ouverte, et `dotations_a_jour(immo, jour)` ; lève `ErreurMetier`. La tâche 3 s'en sert.
  - `valider_depreciation` : écriture OD, puis `replanifier(immo, 1er du mois suivant)`.

- [ ] **Step 1: Write the failing tests**

```python
class Depreciations(Base):
    def depreciation(self, i, montant, jour='2026-03-31', sens='DOTATION'):
        return DepreciationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour), sens=sens,
                                                         montant=montant, motif='Baisse de rendement')

    def test_dotation_6914_29x_avec_les_axes_et_plan_recalcule(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        d = self.depreciation(i, 1170000)
        s.valider_depreciation(d)
        d.refresh_from_db()
        self.assertEqual({(l.compte.numero, l.debit, l.credit) for l in d.ecriture.lignes.all()},
                         {('6914', 1170000, 0), ('2941', 0, 1170000)})
        a = EcritureAnalytique.objects.get(ligne__ecriture=d.ecriture)
        self.assertEqual((a.centre_cout.code, a.montant), ('PROD-U01', 1170000))
        self.assertEqual((i.depreciation(), i.vnc()), (1170000, 10530000))
        prevues = i.echeances.filter(statut='PREVUE').order_by('date')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}, prevues.last().date),
                         (117, {90000}, date(2035, 12, 31)))

    def test_reprise_7914_au_plus_le_solde(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        s.valider_depreciation(self.depreciation(i, 1170000))
        with self.assertRaises(ErreurMetier):
            s.valider_depreciation(self.depreciation(i, 1170001, '2026-04-30', 'REPRISE'))
        r = self.depreciation(i, 580000, '2026-04-30', 'REPRISE')
        s.valider_depreciation(r)
        r.refresh_from_db()
        self.assertEqual({(l.compte.numero, l.debit, l.credit) for l in r.ecriture.lignes.all()},
                         {('2941', 580000, 0), ('7914', 0, 580000)})
        self.assertEqual(i.depreciation(), 590000)
        self.assertEqual({e.montant for e in i.echeances.filter(statut='PREVUE', date__gte=date(2026, 5, 1))}, {95000})

    def test_les_dotations_anterieures_doivent_etre_comptabilisees(self):
        i = self.en_service()                                     # janvier et février restent à comptabiliser
        with self.assertRaises(ErreurMetier):
            s.valider_depreciation(self.depreciation(i, 100000))

    def test_controles(self):
        """Dotation au-delà de la valeur nette, date future, période verrouillée : refusées, et rien n'est écrit."""

    def test_la_sortie_solde_la_depreciation(self):
        """Cession au 30/04/2026 à 10 000 000 F : valeur nette 10 440 000 F (12 000 000 − 390 000 − 1 170 000), moins-value
        440 000 F ; l'écriture de sortie débite le 2941 de 1 170 000 F."""

    def test_initialiser_complete_le_compte_de_depreciation(self):
        i = self.en_service()
        Immobilisation.objects.filter(pk=i.pk).update(compte_depreciation=None)
        call_command('initialiser', verbosity=0)
        i.refresh_from_db()
        self.assertEqual(i.compte_depreciation.numero, '2941')
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Depreciations`
Expected: ERROR, `ImportError` sur `DepreciationImmobilisation`.

- [ ] **Step 3: Implement**
  - **Contrôles** (`controle`, à la saisie et à la validation) : montant positif ; une dotation au plus égale à la
    valeur nette comptable à sa date, une reprise au plus égale au solde de dépréciation ; `controler_date_evenement`.
  - **Écriture** : journal de la règle, pièce = numéro du document ; dotation 6914 / 29x de la fiche, reprise 29x / 7914 ;
    la ligne de charge ou de produit porte `{'centre_cout', 'usine', 'libelle'}` comme une dotation.
  - **Sortie** : `valider_sortie` débite aussi le 29x du solde de dépréciation ; valeur nette et résultat en tiennent
    compte, de même que l'aperçu de la sortie.
  - **Écran** : saisie (immobilisation, date, sens, montant, motif), action « Valider » avec confirmation, suppression
    tant que BROUILLON ; création depuis la fiche par `?immobilisation=<pk>`.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : dépréciation et reprise, plan recalculé, sortie soldant la dépréciation ».

---

### Task 3: Réévaluation (§ 5.3.3)

**Files:**
- Modify: `immobilisations/models.py`
  - `ReevaluationImmobilisation(Document)`, souche RVI : `immobilisation` (en service, `related_name='reevaluations'`),
    `date`, `valeur_reevaluee`, `reference` (expertise ou rapport, obligatoire), `statut`, `ecriture`, et deux montants
    calculés à la validation : `amortissements_elimines` et `ecart` ;
  - `valeur_brute()` ajoute Σ (écart − amortissements éliminés) des réévaluations validées ;
  - `amortissements_cumules()` retranche Σ amortissements éliminés.
- Modify: `immobilisations/services.py` (`valider_reevaluation(rvi, user=None, data=None) -> str`)
- Modify: `immobilisations/ecrans.py` (écran `Reevaluations`, slug `reevaluations-immobilisations` ; lignes et lien sur la
  fiche ; `Parc.prefetch` reçoit `reevaluations`)
- Modify: `core/models.py` (`SCHEMAS` : `REEVALUATION_IMMOBILISATION`, débit « compte d'immobilisation de la fiche »,
  crédit « écarts de réévaluation »)
- Modify: `core/management/commands/initialiser.py` (compte 106 « Écarts de réévaluation » ; règle
  `('REEVALUATION_IMMOBILISATION', 'OD', None, '106')` ; souche RVI)
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `Reevaluations(Base)`)

**Interfaces:**
- Consumes: `controler_date_evenement`, `replanifier`, `depreciation()`.
- Produces: `valider_reevaluation` ; après elle, `valeur_brute()` vaut V et `amortissements_cumules()` zéro.

- [ ] **Step 1: Write the failing tests**

```python
class Reevaluations(Base):
    def reevaluation(self, i, valeur, jour='2026-06-30'):
        return ReevaluationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour),
                                                         valeur_reevaluee=valeur, reference='Expertise CABEX 2026-114')

    def test_elimine_les_amortissements_et_porte_l_ecart_au_106(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))
        r = self.reevaluation(i, 13110000)
        s.valider_reevaluation(r)
        r.refresh_from_db()
        self.assertEqual((r.amortissements_elimines, r.ecart), (600000, 1710000))
        self.assertEqual(sorted((l.compte.numero, l.debit, l.credit) for l in r.ecriture.lignes.all()),
                         [('106', 0, 1710000), ('2411', 0, 600000), ('2411', 1710000, 0), ('2841', 600000, 0)])
        self.assertFalse(EcritureAnalytique.objects.filter(ligne__ecriture=r.ecriture).exists())
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.vnc()), (13110000, 0, 13110000))
        prevues = i.echeances.filter(statut='PREVUE')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}), (114, {115000}))

    def test_refusee_sous_la_valeur_nette_ou_avec_une_depreciation(self):
        """V = valeur nette (11 400 000) : refusée ; avec un solde de dépréciation : refusée, « reprenez-la d'abord »."""

    def test_la_sortie_apres_reevaluation(self):
        """Mise au rebut au 31/07/2026 : 2411 crédité de 13 110 000, 2841 débité de 115 000, 812 de 12 995 000 ; le 106
        reste créditeur de 1 710 000."""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Reevaluations`
Expected: ERROR, `ImportError` sur `ReevaluationImmobilisation`.

- [ ] **Step 3: Implement**
  - **Contrôles** : V dépasse la valeur nette (une baisse passe par une dépréciation) ; aucun solde de dépréciation ;
    `controler_date_evenement`.
  - **Écriture** (A = amortissements cumulés, sans analytique) : 28x / 2x pour A, puis 2x / 106 pour V − (brut − A) ;
    pièce = numéro du document.
  - **Plan** : `replanifier(immo, 1er du mois suivant)`, sur V et la durée restante.
  - **Sortie** : l'écart reste au 106 (son virement en réserves est hors périmètre).

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : réévaluation, écart au 106 et plan recalculé sur la valeur réévaluée ».

---

### Task 4: Amortissement par unités d'œuvre (§ 5.3.4)

**Files:**
- Modify: `immobilisations/models.py`
  - `METHODES` reçoit `('UNITES', 'Unités d\'œuvre')` ; la durée n'est plus exigée pour cette méthode ;
  - `Immobilisation` : `compteur` (`maintenance.Compteur`, vide, `related_name='immobilisations'`), `releve_depart`
    (relevé de départ, vide), `unites_prevues` (vide) ; `compteur`, `releve_depart` et `unites_prevues` sont figés en
    service ;
  - `clean` : le compteur appartient à un équipement relié à la fiche (un véhicule passe par son équipement de niveau
    VEHICULE, déjà relié à son immobilisation) ; compteur et unités prévues sont exigés en unités d'œuvre ;
  - `plan()` est vide en unités d'œuvre ; `dotations_jusqu_au(jour)` calcule le complément sur les relevés.
- Modify: `immobilisations/services.py`
  - `mettre_en_service` : relevé de départ ;
  - `dotations_unites(immo, mois) -> list[(fin_de_mois, montant, unites)]` ;
  - `_dues`, `apercu_dotations` et `comptabiliser_dotations` y puisent ;
  - `releves_manquants(mois) -> list[Immobilisation]` ;
  - `suivi_unites(immo) -> dict` ;
  - `dotations_a_jour(immo, jour)` (tâche 2) étendu aux unités d'œuvre.
- Modify: `immobilisations/views.py`, `templates/immobilisations/dotations.html` (signal « relevé manquant ») et
  `_tableau.html` (suivi des unités)
- Modify: `immobilisations/ecrans.py` (champs et section « Unités d'œuvre » : compteur, relevé de départ, unités
  prévues ; le choix du compteur se limite aux équipements reliés à la fiche)
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `UnitesDOeuvre(Base)`)

**Interfaces:**
- Consumes: `vnc()`, `controler_date_evenement`.
- Produces:
  - date de départ = `date_reprise or date_mise_en_service` ;
  - `valeur_compteur_au(jour)` : le dernier relevé à cette date ;
  - `dotations_unites(immo, mois)` : pour chaque mois non doté jusqu'à `mois` et qui a un relevé, unités = valeur en fin
    de mois − valeur en fin du mois précédent (ou relevé de départ), dotation = valeur nette en début de mois × unités
    ÷ unités restantes, plafonnée au reste à amortir, au franc.

- [ ] **Step 1: Write the failing tests**

```python
class UnitesDOeuvre(Base):
    def unites(self, **champs):
        i = self.immobilisation(methode='UNITES', unites_prevues=10000, **champs)
        eq = Equipement.objects.create(code='SECH-T', designation='Séchoir test', usine=Usine.objects.get(code='U01'),
                                       immobilisation=i)
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        i.save()
        return i

    def relever(self, i, jour, valeur):
        Releve.objects.create(compteur=i.compteur, date=date.fromisoformat(jour), valeur=valeur)

    def en_marche(self):
        """Relevé de départ 1 000 h au 01/01/2026, puis 1 500 h fin janvier et 2 100 h fin février."""
        i = self.unites(releve_depart=1000)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.relever(i, '2026-01-31', 1500)
        self.relever(i, '2026-02-28', 2100)
        return i

    def test_la_mise_en_service_exige_le_releve_de_depart(self):
        i = self.unites()
        with self.assertRaises(ErreurMetier):
            s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.releve_depart = 1000
        i.save()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.assertEqual(i.compteur.releves.get().valeur, 1000)
        self.assertFalse(i.echeances.exists())                      # pas d'échéancier calculé d'avance

    def test_la_dotation_suit_les_unites_du_mois(self):
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant', 'statut')),
                         [(date(2026, 1, 31), 600000, 'COMPTABILISEE'), (date(2026, 2, 28), 720000, 'COMPTABILISEE')])

    def test_sans_releve_pas_de_dotation_puis_rattrapage(self):
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.releves_manquants(date(2026, 3, 1)), [i])
        self.assertEqual(i.echeances.count(), 2)
        self.relever(i, '2026-04-30', 3300)
        s.comptabiliser_dotations(date(2026, 4, 1))
        self.assertEqual(i.echeances.order_by('date').last().montant, 1440000)    # 10 680 000 × 1 200 ÷ 8 900

    def test_plafonnee_au_reste_a_amortir(self):
        """Relevé de 13 000 h fin mai, après avril : 9 240 000 F, toute la valeur nette ; il ne reste rien à amortir."""

    def test_reprise_en_cours_de_vie(self):
        """Mise en service 2020, reprise au 01/01/2026 avec 4 000 000 F d'antérieurs, 8 000 h restantes, relevé de
        départ 20 000 h : 400 h en janvier donnent 400 000 F."""

    def test_la_sortie_utilise_les_releves_jusqu_a_sa_date(self):
        """Après février, relevé de 2 575 h le 15/03/2026 et cession ce jour-là : complément de 570 000 F."""

    def test_compteur_d_un_autre_bien_refuse(self):
        """Le compteur d'un équipement relié à une autre fiche : ValidationError sur le compteur."""

    def test_suivi_et_projection(self):
        """Relevés 1 000 h au 01/01 et 2 200 h au 01/03 : 1 200 h consommées sur 10 000, 600 h par mois en moyenne sur
        les douze mois qui précèdent le dernier relevé (mois de 30 jours, comme `plan.py`), 14,7 mois restants."""

    def test_depreciation_d_un_bien_en_unites_exige_ses_dotations_a_jour(self):
        """Janvier relevé mais pas doté : une dépréciation au 15/02/2026 est refusée ; après la dotation de janvier, admise."""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.UnitesDOeuvre`
Expected: FAIL ou ERROR : méthode UNITES inconnue, champ `compteur` absent.

- [ ] **Step 3: Implement**
  - **Mise en service** : le relevé de départ est le dernier relevé du compteur à la date de départ ; sans relevé, la
    valeur saisie sur la fiche est enregistrée comme relevé du compteur à cette date ; sans l'un ni l'autre, refus
    (« Saisissez le relevé de départ du compteur au JJ/MM/AAAA »). Aucune échéance n'est créée.
  - **Routine** : `comptabiliser_dotations(mois)` crée d'abord, en PREVUE, les échéances de `dotations_unites` de chaque
    bien en unités d'œuvre en service, puis les comptabilise avec les autres, dans la pièce du mois (même règle de
    report pour une période verrouillée). L'aperçu les montre sans les créer.
  - **Relevé manquant** : un bien en unités d'œuvre en service, parti avant la fin du mois, sans relevé dans le mois.
    La page des dotations les liste avec un lien vers le compteur.
  - **Sortie** : le complément jusqu'à la date de sortie prend les mois relevés non dotés, puis le dernier relevé à la
    date de sortie ; `valider_sortie` et l'aperçu passent par `dotations_jusqu_au`.
  - **Suivi** (fiche) : comptabilisé, base restante (valeur nette), unités consommées sur le total, moyenne mensuelle et
    mois restants si des relevés existent.
  - **`dotations_a_jour(immo, jour)`** : aucune échéance PREVUE avant `jour` ; en unités d'œuvre, aucun relevé daté d'un
    mois antérieur à celui de `jour` après la dernière dotation.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations maintenance parc && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : amortissement par unités d'œuvre sur les relevés du compteur ».

---

### Task 5: Plusieurs factures sur une fiche (§ 5.3.5)

**Files:**
- Modify: `compta/models.py`
  - `LigneFacture.immobilisation` : clé étrangère (`related_name='lignes_facture'`), éditable, libellé « Rattacher à
    l'immobilisation », aide « Vide : une fiche est créée à la validation » ;
  - `LigneFacture.valeur_immobilisee` (non éditable, vide) : la valeur que la ligne a portée à la fiche ;
  - `controler_immobilisable` : une fiche rattachée a la catégorie de la ligne et n'est ni cédée ni au rebut ; elle
    exige une catégorie.
- Modify: `compta/services.py` (`_comptabiliser_facture`)
- Modify: `compta/ecrans.py` (champ `immobilisation` dans les lignes de facture, limité aux fiches ni cédées ni au rebut)
- Modify: `immobilisations/models.py`
  - `ComplementValeur` : `immobilisation` (`related_name='complements'`), `date`, `montant`, `ligne_facture` ;
  - `valeur_brute()` ajoute Σ compléments ;
  - `facture()` renvoie la facture de la première ligne.
- Modify: `immobilisations/services.py` (`creer_depuis_facture` devient `immobiliser_ligne(ligne, actif, valeur)`)
- Modify: `immobilisations/ecrans.py` (lignes « Factures d'origine » et « Compléments de valeur » sur la fiche ;
  `Parc.prefetch` reçoit `complements`)
- Create: migrations `compta` (AlterField, sans perte) et `immobilisations`
- Test: `immobilisations/tests_evenements.py` (classe `FacturesMultiples`, sur le modèle de `DepuisFacture`)

**Interfaces:**
- Consumes: `replanifier`, `valeur_brute()`.
- Produces: `immobiliser_ligne(ligne, actif, valeur) -> Immobilisation | None` (création, ajout ou complément).

- [ ] **Step 1: Write the failing tests**

```python
class FacturesMultiples(DepuisFacture):
    def test_deux_factures_sur_une_fiche_a_mettre_en_service(self):
        f1 = self.facture(self.presse())                                       # 8 000 000
        cs.valider_facture(f1)
        i = Immobilisation.objects.get()
        f2 = self.facture(self.presse(libelle='Installation de la presse', prix_unitaire=4000000, immobilisation=i))
        cs.valider_facture(f2)
        i.refresh_from_db()
        self.assertEqual((Immobilisation.objects.count(), i.valeur), (1, 12000000))
        self.assertEqual(sorted(i.lignes_facture.values_list('valeur_immobilisee', flat=True)), [4000000, 8000000])

    def test_complement_sur_une_fiche_en_service(self):
        """Bâtiment de 24 000 000 F (en cours 239), en service au 01/01/2026, dotations de janvier à mars passées ; une
        facture du 10/04/2026 de 2 370 000 F rattachée débite le 231 (pas le 239), crée un complément daté du 10/04 et
        recalcule le plan dès avril : 237 échéances de 110 000 F."""

    def test_rattachement_controle(self):
        """Une fiche d'une autre catégorie, ou cédée : la validation de la facture est refusée."""

    def test_la_fiche_liste_ses_factures_d_origine(self):
        """La fiche montre les deux factures, leur fournisseur, leur ligne et leur valeur."""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.FacturesMultiples`
Expected: FAIL ou ERROR : `immobilisation` n'est pas un champ de saisie, `valeur_immobilisee` absent.

- [ ] **Step 3: Implement**
  - **Sans rattachement** : une fiche est créée comme aujourd'hui ; `valeur_immobilisee` = valeur de la ligne.
  - **Fiche à mettre en service** : sa valeur augmente de celle de la ligne (mise à jour directe, la fiche née d'une
    facture restant non modifiable à la main) ; la ligne débite le compte d'en-cours comme aujourd'hui.
  - **Fiche en service** : la ligne débite le compte d'immobilisation de la fiche ; une ligne de réception
    d'investissement reçue sur un autre compte d'actif y est virée dans la même écriture ; `ComplementValeur` est créé à
    la date de la facture, puis `replanifier(fiche, date de la facture)`.
  - **Fiche** : la valeur d'une fiche née de factures reste non modifiable à la main.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations compta && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : plusieurs factures par fiche, complément de valeur sur une fiche en service ».

---

### Task 6: Inventaire physique (§ 5.3.6)

**Files:**
- Modify: `immobilisations/models.py`
  - `InventaireImmobilisations(Document)`, souche INI : `date`, `usine` (vide : tous les sites), `responsable`
    (utilisateur), `observation`, `statut` (BROUILLON → EN_COURS → CLOTURE, non éditable) ;
  - `LigneInventaireImmobilisation` : `inventaire` (`related_name='lignes'`), `immobilisation` (vide pour un bien non
    répertorié), `designation`, `localisation_attendue` (non éditable), `trouve` (OUI, NON, A_VERIFIER), `localisation`
    (constatée), `etat` (BON, USAGE, HORS_SERVICE), `observation`.
- Modify: `immobilisations/services.py` (`preparer_inventaire`, `cloturer_inventaire`, `ecarts_inventaire(inv) -> dict`)
- Modify: `immobilisations/ecrans.py` (écran `Inventaires`, slug `inventaires-immobilisations` : lignes modifiables
  EN_COURS, ajout des biens non répertoriés, actions « Préparer » et « Clôturer », liens vers la feuille de comptage et
  l'état des écarts ; rôles COMPTA et ADMIN, lecteurs CDG et DG)
- Modify: `immobilisations/views.py`, `urls` du module, gabarits `feuille_comptage.html` et `ecarts_inventaire.html`
- Modify: `core/management/commands/initialiser.py` (souche INI)
- Modify: `core/templatetags/kode.py` (couleurs des statuts EN_COURS et CLOTURE, s'il en manque)
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `Inventaires(Base)`)

**Interfaces:**
- Produces: `ecarts_inventaire(inv)` → `{'manquants': [lignes], 'non_repertories': [lignes], 'hors_service': [lignes]}` ;
  le lien de mise au rebut d'un manquant : `reverse('creer', args=['sorties-immobilisations']) + '?immobilisation=<pk>&type=REBUT'`.

- [ ] **Step 1: Write the failing tests**

```python
class Inventaires(Base):
    def test_preparer_charge_les_biens_en_service_du_site(self):
        """Deux fiches en service à U01, une à mettre en service, une en service sur un autre site : deux lignes, à
        vérifier, avec leur localisation attendue."""

    def test_cloture_reporte_les_localisations_et_liste_les_ecarts(self):
        """Trouvée à « Atelier B » : la fiche y passe. Non trouvée : manquante, avec le lien de mise au rebut. Un bien
        non répertorié et un bien hors service figurent à l'état des écarts. Aucune sortie n'est créée."""

    def test_cloture_refusee_avec_des_lignes_a_verifier(self): ...

    def test_feuille_de_comptage_par_localisation(self): ...

    def test_droits(self):
        """CDG et DG consultent (200) mais ne préparent ni ne clôturent (403)."""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Inventaires`
Expected: ERROR, `ImportError` sur `InventaireImmobilisations`.

- [ ] **Step 3: Implement** — selon le § 5.3.6 :
  - « Préparer » : une ligne par bien en service du site (ou de tous), localisation attendue = celle de la fiche ;
  - lignes « non répertoriées » : désignation obligatoire ;
  - « Clôturer » : refusée tant qu'une ligne est à vérifier ; les localisations constatées et différentes passent sur
    les fiches (journalisé) ; aucune sortie automatique ;
  - feuille de comptage imprimable, une section par localisation, colonnes à remplir à la main.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : inventaire physique, feuille de comptage et état des écarts ».

---

### Task 7: Import en masse du parc existant (§ 5.3.7)

**Files:**
- Create: `immobilisations/importation.py`
  - `COLONNES` : Désignation, Code catégorie, Code site, Localisation, N° de série, Code fournisseur, Date
    d'acquisition, Valeur, Date de mise en service, Amortissements antérieurs, Date de reprise, Méthode, Durée,
    Coefficient, Centre de coûts, Équipement, Type de compteur, Relevé de départ, Unités prévues ;
  - `modele_import() -> bytes` (classeur avec une feuille « Mode d'emploi », comme `exporter_budget`) ;
  - `importer_parc(fichier, nom, user) -> ImportParc` (.xlsx ou .csv séparé par des points-virgules) ;
  - `supprimer_import(imp, user=None, data=None) -> str`.
- Modify: `immobilisations/models.py` (`ImportParc` : date, utilisateur, nom du fichier, nombre de biens ; référence
  `IMPORT-<pk>` ; `Immobilisation.import_parc`, non éditable)
- Modify: `immobilisations/views.py`, urls, gabarit `importer.html` (page « Importer le parc existant » pour COMPTA et
  ADMIN : modèle à télécharger, envoi du fichier, erreurs listées par ligne, imports passés avec leur suppression)
- Modify: `immobilisations/ecrans.py` (`page(G, 'Importer le parc existant', …, [COMPTA, ADMIN])`)
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `Import(Base)`)

**Interfaces:**
- Produces: `importer_parc` lève `ErreurMetier` dont le message liste « Ligne N : … » pour chaque erreur, et n'écrit rien.

- [ ] **Step 1: Write the failing tests**

```python
class Import(Base):
    def test_modele_a_telecharger(self):
        classeur = openpyxl.load_workbook(io.BytesIO(modele_import()))
        self.assertEqual(classeur.sheetnames, ['Parc', 'Mode d\'emploi'])
        self.assertEqual([c.value for c in classeur['Parc'][1]], COLONNES)

    def test_import_cree_les_biens_sans_ecriture(self):
        """Un bien en service depuis 2018 (6 000 000 F d'antérieurs, reprise au 01/01/2026) et un bien à mettre en
        service : le premier est EN_SERVICE avec ses échéances dès janvier 2026, le second BROUILLON ; aucune écriture."""

    def test_une_erreur_refuse_tout_le_lot(self):
        """Ligne 3 de catégorie inconnue : « Ligne 3 : catégorie inconnue « XYZ » », et aucun bien créé."""

    def test_csv(self): ...

    def test_unites_d_oeuvre(self):
        """Équipement et type de compteur : la fiche suit ce compteur, et l'équipement est relié à la fiche."""

    def test_suppression_tant_qu_aucun_evenement(self):
        """Supprimable juste après l'import ; refusée dès qu'un bien a une dotation comptabilisée."""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Import`
Expected: ERROR, `ImportError` sur `immobilisations.importation`.

- [ ] **Step 3: Implement**
  - chaque ligne est contrôlée (références, `full_clean` de la fiche) et les erreurs sont listées avec leur numéro ;
    le lot entier est refusé à la moindre erreur (transaction) ;
  - un bien mis en service à une date passée est créé EN_SERVICE et son plan repris (`generer_tableau`), sans écriture :
    les soldes 2x et 28x arrivent avec la balance d'ouverture ; les autres sont créés à mettre en service ;
  - un import se supprime, avec ses biens, tant qu'aucun d'eux n'a de dotation comptabilisée ni d'autre événement
    (dépréciation, réévaluation, complément, sortie, ligne d'inventaire, demande d'annulation, facture rattachée).

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : import en masse du parc existant, avec modèle et annulation ».

---

### Task 8: Annulation d'une mise en service ou de dotations (§ 5.3.8)

**Files:**
- Modify: `immobilisations/models.py`
  - `DemandeAnnulationImmobilisation(Document, DemandeApprouvable)`, souche DAI : `immobilisation`
    (`related_name='annulations'`), `nature` (DOTATIONS, MISE_EN_SERVICE), `mois` (premier mois annulé, pour DOTATIONS) ;
  - `type_circuit()` : `ANNULATION_DOTATIONS` ou `ANNULATION_MISE_EN_SERVICE` ; `controler()` ; `executer(user)` ;
  - `ecritures()` : les écritures d'annulation (pièce = numéro de la demande), montrées sur la demande : c'est la
    référence que la demande garde (§ 5.3.8).
- Create: `immobilisations/annulations.py` (contrôle et exécution)
- Modify: `immobilisations/ecrans.py` (écran `Annulations`, slug `annulations-immobilisations`, `actions_circuit(EQUIPE)`,
  gabarit `_circuit.html`, `autorise_circuit`, `peut_voir` élargi aux approbateurs ; liens de la fiche « Demander
  l'annulation de dotations » et « … de la mise en service »)
- Modify: `core/notifications.py` (`DEMANDEURS` : `'immobilisations.demandeannulationimmobilisation': ('demandeur',)`)
- Modify: `core/management/commands/initialiser.py` (souche DAI ; les circuits existent depuis le lot 1)
- Create: migration
- Test: `immobilisations/tests_evenements.py` (classe `Annulations(Base)`)

**Interfaces:**
- Consumes: `core.approbations` (`soumettre`, `approuver`, `refuser`), `controler_date_evenement`.
- Produces: écritures d'annulation de pièce = numéro de la demande.

- [ ] **Step 1: Write the failing tests**

```python
class Annulations(Base):
    def test_annule_les_dotations_a_partir_d_un_mois(self):
        """Dotations de janvier à juin passées ; demande à partir d'avril, soumise par le comptable, approuvée par la
        DG : trois écritures 2841 / 6813 de 100 000 F datées des 30/04, 31/05 et 30/06, mêmes axes que les dotations,
        listées par `demande.ecritures()` ; les trois échéances redeviennent PREVUE ; amortissements cumulés 300 000 F."""

    def test_rien_avant_la_derniere_approbation(self): ...

    def test_annulation_datee_au_lendemain_du_verrou(self):
        """DATE_VERROU au 31/05/2026 : avril et mai sont annulés le 01/06/2026, juin à sa date."""

    def test_refusee_apres_une_sortie_ou_une_depreciation(self):
        """Une dépréciation validée au 31/05 bloque une annulation à partir d'avril ; une sortie validée bloque tout."""

    def test_annulation_de_la_mise_en_service(self):
        """Bâtiment né d'une facture (en cours 239), en service au 01/01/2026, trois dotations passées : elles sont
        annulées, l'écriture de mise en service est inversée (239 / 231), les échéances disparaissent, la fiche revient
        à mettre en service et redevient modifiable."""

    def test_unites_les_echeances_annulees_disparaissent(self): ...

    def test_le_demandeur_n_approuve_pas_sa_demande(self): ...
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test immobilisations.tests_evenements.Annulations`
Expected: ERROR, `ImportError` sur `DemandeAnnulationImmobilisation`.

- [ ] **Step 3: Implement**
  - **Refusée si** le bien a une sortie validée, ou une dépréciation ou réévaluation validée datée à partir du premier
    mois annulé ; DOTATIONS exige une dotation comptabilisée à partir de `mois`, et annule toutes les suivantes ;
    MISE_EN_SERVICE exige un bien en service.
  - **Exécution DOTATIONS** : une écriture inverse par date (journal de la dotation, pièce = numéro de la demande),
    28x / 6813 avec les axes de l'imputation d'origine (à défaut, ceux de la fiche) ; datée de l'échéance si la période
    est ouverte, sinon du lendemain du verrou ; les échéances redeviennent PREVUE (sans pièce), ou sont supprimées en
    unités d'œuvre.
  - **Exécution MISE_EN_SERVICE** : toutes les dotations comme ci-dessus ; l'écriture de mise en service, si elle existe,
    est inversée à la même règle de date ; les échéances PREVUE sont supprimées ; `base_plan` et `date_effet_plan` sont
    vidés ; la fiche revient BROUILLON.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test immobilisations core.tests_approbations && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Immobilisations : annulation d'une mise en service ou de dotations par demande approuvée ».

---

### Task 9: Démonstration et documentation

**Files:**
- Modify: `core/management/commands/initialiser.py` (démonstration)
- Create: `exemples/parc_a_importer.xlsx` (généré par la démonstration, commité une fois)
- Modify: `README.md`
- Test: `immobilisations/tests_evenements.py` (classe `Demonstration`)

- [ ] **Step 1: Write the failing test**

```python
class Demonstration(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def test_la_demonstration_montre_chaque_nouveaute(self):
        self.assertTrue(DepreciationImmobilisation.objects.filter(statut='VALIDEE').exists())
        self.assertTrue(ReevaluationImmobilisation.objects.filter(statut='VALIDEE').exists())
        sechoir = Immobilisation.objects.get(designation='Séchoir 1')
        self.assertEqual((sechoir.methode, sechoir.statut, sechoir.compteur.type), ('UNITES', 'EN_SERVICE', 'HEURES'))
        self.assertTrue(Immobilisation.objects.annotate(n=Count('lignes_facture')).filter(n=2).exists())
        self.assertTrue(InventaireImmobilisations.objects.filter(statut='CLOTURE').exists())
        self.assertTrue((settings.BASE_DIR / 'exemples' / 'parc_a_importer.xlsx').exists())
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python manage.py test immobilisations.tests_evenements.Demonstration`
Expected: FAIL, aucune dépréciation.

- [ ] **Step 3: Implement**
  - **Démonstration** :
    - une dépréciation validée (presse à balles) et une réévaluation validée (magasin de produits finis), datées de la
      fin du dernier mois comptabilisé ;
    - le séchoir 1 amorti en unités d'œuvre sur son compteur d'heures (relevé de départ à sa date de reprise) : les
      mois relevés sont dotés, les autres signalés « relevé manquant » ;
    - une fiche regroupant deux factures (équipement, puis installation) ;
    - une campagne d'inventaire clôturée, avec un manquant, un bien non répertorié et un bien hors service ;
    - le fichier d'exemple de l'import, annoncé à la fin de la démonstration comme celui des pesées.
  - **README, module 3** : limites levées (dépréciation, réévaluation, unités d'œuvre, plusieurs factures, inventaire,
    import, annulations) ; paragraphe de mise à jour (comptes, règles, souches, comptes de dépréciation complétés) ;
    limites restantes (dérogatoire, composants, virement de l'écart de réévaluation).

- [ ] **Step 4: Run the tests, the suite and a replay of `initialiser`**

Run: `python manage.py test immobilisations && python manage.py test --parallel 4`
Expected: PASS.

Run, sur une base neuve :
`python manage.py migrate -v0 && python manage.py initialiser --demo && python manage.py initialiser && git checkout -- exemples/*.csv`
Expected: aucune erreur ; le second `initialiser` ne crée rien en double.

- [ ] **Step 5: Commit** — « Immobilisations : démonstration des corrections du module 3 ; documentation ».
