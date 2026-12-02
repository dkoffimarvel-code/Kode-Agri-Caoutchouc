# Lot 6a — Devise de tenue paramétrable dans tout l'ERP et dépenses en devises : plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif** : la correction M6-1. La devise de tenue de la comptabilité se choisit à l'installation, puis se verrouille
à la première écriture ; tout l'ERP la suit : trésorerie, planning, factures, paie, documents. Une dépense de note de
frais se saisit dans n'importe quelle devise du référentiel et se comptabilise convertie dans la devise de tenue.

**Architecture** : un référentiel `Devise` dans `core` (code ISO en clé primaire, symbole, décimales, noms en toutes
lettres) et une clé `Societe.devise`. Six fonctions du socle (`devise_societe`, `code_devise_societe`, `arrondi`,
`est_locale`, `en_devise_societe`, `montant_affiche`) remplacent les « XOF », les arrondis au franc et les « FCFA » écrits
en dur. La devise de tenue est lue une fois par requête, dans le cache des paramètres. Les gabarits reçoivent son symbole
par le processeur de contexte et arrondissent par le filtre `montant`, qui remplace `fcfa`. Le balayage se fait
application par application ; une société installée en euros, démonstration comprise, sert de recette.

**Pile technique** : Django 5.2, SQLite.

**Conception** : `docs/superpowers/specs/2026-12-01-corrections-modules-2-a-6-design.md`, § 5.7 et § 5.6.1 (avec § 6
pour la mise à jour et § 7 pour la vérification).

## Contraintes globales

- **Cadre** : écrans par `core/crud.py` (`Ressource`, `Action`, `Lignes`, `page`) ; règles qui lèvent `ErreurMetier`.
- **Fonctions du socle** : elles vivent dans `core/models.py` (section « Devises ») et s'importent de `core.models`.
- **Référentiel chargé** : XOF, XAF, EUR, USD, GBP, CHF, CAD, JPY, CNY, GHS, NGN, MAD, ZAR (tableau de la tâche 1).
- **Devise de la société** : XOF par défaut. Elle se choisit librement tant que la comptabilité n'a aucune écriture,
  puis se verrouille avec le message « La comptabilité est tenue en <code> depuis <JJ/MM/AAAA> : la devise de tenue ne
  se change plus. », où la date est celle de la plus ancienne écriture.
- **Champs `montant_fcfa`** : ils gardent leur nom en base. Leur libellé devient « Contre-valeur (devise de la
  société) ».
- **FNE** : hors XOF, la transmission est refusée avec un message clair et le document se certifie à la main.
- **Non-régression XOF** : une société en XOF garde ses montants au franc près. Seule la forme des messages change :
  milliers séparés et symbole par `montant_affiche`. Les libellés deviennent neutres.
- **Requêtes** : la devise de tenue se lit une fois par requête. Les budgets de requêtes des lots 2 et 4 restent tenus.
  Dans une boucle hors requête (paie, échéanciers), la devise se lit une fois et se passe à `arrondi`.
- **Mise à jour** : une base existante passe par les migrations puis `initialiser`, sans perte.
  - La société prend XOF.
  - Le référentiel est chargé ; les codes déjà présents en base y sont ajoutés s'ils manquent.
  - Les dépenses reçoivent devise = XOF, montant en devise = montant et cours = 1.
- **Hors périmètre** : plafonds par catégorie et indemnités kilométriques (§ 2), conversion des barèmes de paramétrage
  (le README la signale), rapports dans une seconde devise.
- **Non-régression** : la suite actuelle, après la fusion du lot 5, reste verte. Un test qui fige l'ancien format d'un
  message (« 1180000 FCFA ») se met à jour vers le nouveau ; chaque mise à jour est notée au registre.
- **Commandes** :
  - elles se lancent depuis `/home/user/erp-kode-lot6a` ;
  - `exemples/*.csv`, régénérés par la démonstration, se restaurent par `git checkout -- exemples/` avant chaque
    commit ;
  - les commits sont rédigés en français et se terminent par les deux lignes d'attribution.
- **Tests** :
  - `core/tests_devises.py` : socle et affichage (tâches 1 et 2). Il fournit `passer_en(code)`, qui enregistre la
    devise de la société.
  - `core/tests_societe_en_euros.py` : une société en euros, domaine par domaine (tâches 3 à 7), puis la recette
    (tâche 8). Sa base `EnEuros` appelle `passer_en('EUR')` puis `initialiser`.
  - `frais/tests.py` : dépenses en devises (tâche 6).

## Règles du balayage

Chaque tâche de balayage (3 à 7) applique ces règles à ses applications. Elle part de la liste donnée par
`grep -rn "XOF\|FCFA\|franc\|quantize(Decimal('1')\|quantize(Decimal(1)\|quantize(UN\|FRANC\|fcfa" <application>`.

- **R1 — Codes** : un test ou un défaut « XOF » devient `est_locale(code)`, `code_devise_societe()` (défaut d'un
  champ) ou `code_devise_societe()` dans un filtre de requête.
- **R2 — Arrondis** :
  - un arrondi au franc d'un montant devient `arrondi(x)` ;
  - une conversion « montant × cours » arrondie au franc devient `en_devise_societe(montant, cours)` ;
  - les arrondis au centime (`CENT`) restent tels quels ;
  - les arrondis de quantités, de pourcentages et de jours ne changent pas.
- **R3 — Messages** :
  - `f'{x:.0f} FCFA'`, `f'{x:,.0f} FCFA'` et `_fcfa(x) + ' FCFA'` deviennent `montant_affiche(x)` ;
  - les formateurs locaux (`_fcfa`, `fcfa`, `_montant`) disparaissent au profit de `montant_affiche` ;
  - un montant dans une autre devise s'affiche par `montant_affiche(x, devise)`, avec le code de cette devise.
- **R4 — Libellés** :
  - « (FCFA) » → « (devise de la société) » ;
  - « (FCFA/kg) » → « (par kg) » ;
  - « (FCFA HT) » → « (HT) » ;
  - « Taux de change (FCFA pour 1 unité) » → « Cours (devise de la société pour 1 unité) » ;
  - une aide « en FCFA » → « dans la devise de la société ».
  Les commentaires et docstrings qui décrivent la démonstration en XOF restent.
- **R5 — Gabarits** : un « FCFA » littéral devient `{{ devise_societe.symbole }}`. Un « en FCFA » d'une phrase devient
  « en {{ devise_societe.symbole }} ».
- **R6 — Cours** :
  - chaque `taux_change` passe à `max_digits=18, decimal_places=8`, pour qu'un cours comme 0,00152449 EUR pour 1 XOF
    reste exact ;
  - un document dans la devise de la société a toujours un cours de 1, fixé à l'enregistrement : offre, commande,
    facture fournisseur, sous-contrat, dépense.
- **R7 — Migrations** : une migration par application touchée. Elle porte les libellés, les défauts
  (`code_devise_societe`), les validateurs (`valider_devise`) et les cours. Aucune donnée n'est réécrite, sauf celles
  de la tâche 6.

## Points de vigilance

1. **Verrou contourné** : un envoi forcé d'une autre devise sur l'écran Identité, comptabilité ouverte. Le champ est
   désactivé, et `Societe.save()` refuse aussi. Test : `test_le_verrou_resiste_a_un_envoi_force` (tâche 2).
2. **Code hors référentiel déjà en base** : le formulaire le garde sélectionné au lieu de le remplacer. L'enregistrement
   le refuse avec un message clair. Test : `test_un_code_inconnu_reste_affiche_et_se_refuse` (tâche 2).
3. **Cours très petits** : 65 595,70 XOF à 0,00152449 donnent 100,00 EUR, et le cours s'affiche « 0,00152449 », jamais
   « 0 ». Tests : `test_filtre_taux` (tâche 2), `test_depense_en_francs_cfa_dans_une_societe_en_euros` (tâche 6).
4. **Montants négatifs** : un écart de change en perte garde son signe, ses centimes et le symbole (« -6,54 € »).
   Test : `test_ecart_de_change_en_perte_au_centime` (tâche 3).
5. **Cache de requête** : une devise changée se voit à la lecture suivante, dans la même requête comme après.
   Test : `test_le_cache_suit_le_changement_de_devise` (tâche 1).

---

### Task 1: Référentiel des devises et devise de la société

**Files:**
- Modify: `core/models.py`
  - **`Devise`** (avant `Tiers`) :
    - `code` : clé primaire, `max_length=3`, `RegexValidator('^[A-Z]{3}$', 'Trois lettres majuscules (code ISO).')` ;
    - `libelle`, `symbole` ;
    - `decimales` : entier de 0 à 4 ;
    - `unite`, `unites`, et `sous_unite`, `sous_unites` (vides permis) ;
    - `apres_million` : choix `de` / `d'` (« un million de francs », « un million d'euros ») ;
    - `__str__` → « EUR — Euro » ; tri par code.
    - `clean()` : les décimales de la devise de tenue ne changent plus une fois une écriture passée. Message :
      « Les décimales de la devise de tenue ne se changent plus : la comptabilité est ouverte. »
    - `save()` et `delete()` vident le cache des paramètres.
  - **`DEVISES_COURANTES`** : le tableau ci-dessous.
  - **Fonctions** (section « Devises ») : voir Interfaces.
  - **`Societe.devise`** : clé vers `Devise`, `on_delete=PROTECT`, défaut `'XOF'`, libellé « Devise de tenue de la
    comptabilité ».
    - `Societe.verrou_devise()` : le message du verrou si une écriture existe, sinon `None`.
    - `clean()` : refuse un changement de devise quand le verrou est posé (erreur sur `devise`).
    - `save()` : il refuse aussi, par `ValidationError`. Un changement libre fait suivre les comptes de trésorerie et
      les tiers de l'ancienne devise. Il vide le cache des paramètres.
    - Libellé de `capital` : « Capital social (devise de la société) ».
    - La mention « au capital de » passe par `montant_affiche`.
  - **`Tiers.devise`** et **`CompteTresorerie.devise`** : `validators=[valider_devise]`.
    - Le défaut de `CompteTresorerie.devise` devient `code_devise_societe`.
    - `CompteTresorerie.contre_valeur()` compte le solde initial des comptes dont `est_locale(devise)`.
    - Libellé de `MouvementTresorerie.contre_valeur` : « Contre-valeur (devise de la société) ».
  - **`PARAMS_DEFAUT`** : libellés neutres.
    - `PARAFISCALITE_KG` : « Parafiscalité (par kg) » ;
    - `TS_DOUANE` : « TS douane par dossier » ;
    - `TOLERANCE_RAPPROCHEMENT`, `SEUIL_TRESORERIE` et `RECRUTEMENT_SEUIL_DIRECTION` : « (devise de la société) » à la
      place de « (FCFA) ».
  - Aide de `ConfigurationFNE.montants_devise` : « Sinon en XOF… ».
- Modify: `core/lettres.py` : `en_lettres(montant, devise=None)` lit le référentiel ; le dictionnaire `DEVISES`
  disparaît.
- Create: `core/migrations/00xx_devises.py`
  - `CreateModel(Devise)` ;
  - `RunPython` : charge les 13 devises (données recopiées dans la migration), puis ajoute les codes de `Tiers.devise`
    et `CompteTresorerie.devise` absents du référentiel ;
  - `AddField(Societe.devise, default='XOF')` ;
  - `AlterField` des libellés, défauts et validateurs.
- Test: `core/tests_devises.py` (nouveau) : `passer_en(code)`, classes `Referentiel`, `DeviseDeLaSociete`, `Lettres`.

| Code | Libellé | Symbole | Déc. | Unité / unités | Sous-unité / sous-unités | Après un million |
|---|---|---|---|---|---|---|
| XOF | Franc CFA (UEMOA) | FCFA | 0 | franc CFA / francs CFA | — | de |
| XAF | Franc CFA (CEMAC) | FCFA | 0 | franc CFA / francs CFA | — | de |
| EUR | Euro | € | 2 | euro / euros | centime / centimes | d' |
| USD | Dollar des États-Unis | $ US | 2 | dollar US / dollars US | cent / cents | de |
| GBP | Livre sterling | £ | 2 | livre sterling / livres sterling | penny / pence | de |
| CHF | Franc suisse | CHF | 2 | franc suisse / francs suisses | centime / centimes | de |
| CAD | Dollar canadien | $ CA | 2 | dollar canadien / dollars canadiens | cent / cents | de |
| JPY | Yen | ¥ | 0 | yen / yens | — | de |
| CNY | Yuan renminbi | CNY | 2 | yuan / yuans | fen / fens | de |
| GHS | Cedi | GH₵ | 2 | cedi / cedis | pesewa / pesewas | de |
| NGN | Naira | ₦ | 2 | naira / nairas | kobo / kobos | de |
| MAD | Dirham marocain | DH | 2 | dirham / dirhams | centime / centimes | de |
| ZAR | Rand | R | 2 | rand / rands | cent / cents | de |

**Interfaces:**
- Produces (dans `core.models`) :
  - `devise_societe() -> Devise` : la devise de tenue.
    - Une seule requête (`Societe` avec `select_related('devise')`), gardée dans le cache des paramètres le temps d'une
      requête.
    - XOF tant qu'aucune fiche Identité n'existe, sans la créer.
  - `code_devise_societe() -> str` : son code, défaut des champs `devise`.
  - `arrondi(montant, devise=None) -> Decimal` : arrondi au plus proche, moitié vers le haut (`ROUND_HALF_UP`), aux
    décimales de `devise`. `devise` est un `Devise`, un code ou `None` (la devise de tenue) ; un code inconnu vaut deux
    décimales.
  - `est_locale(code) -> bool` : vrai si le code est celui de la devise de tenue.
  - `en_devise_societe(montant, cours) -> Decimal` : `arrondi(Decimal(montant) * Decimal(cours))`.
  - `montant_affiche(valeur, devise=None) -> str` :
    - « 1 234 567 FCFA » ou « 1 234,50 € » : `nombre(arrondi(valeur, devise))`, une espace, puis le symbole de la
      devise de tenue ;
    - le code de la devise (« 45,73 EUR ») pour toute autre devise ;
    - `nombre` est importé dans la fonction, `core.crud` important `core.models`.
  - `valider_devise(code)` : `ValidationError` « Devise inconnue : <code>. Ajoutez-la au référentiel des devises
    (Paramétrage). »
  - `charger_devises() -> int` : crée les devises courantes qui manquent, sans toucher aux autres ; rend le nombre
    créé.
  - `completer_referentiel() -> list[str]` :
    - parcourt les champs `devise` de type texte de tous les modèles installés ;
    - crée chaque code absent du référentiel, avec libellé, symbole, unité et unités égaux au code, et deux décimales ;
    - rend les codes créés, triés.
  - `Societe.verrou_devise() -> str | None`.
- Produces (tests) : `core.tests_devises.passer_en(code)`.

- [ ] **Step 1: Write the failing tests**

```python
D = Decimal


def passer_en(code):
    societe = Societe.courante()
    societe.devise_id = code
    societe.save()


class Referentiel(TestCase):
    def test_les_devises_courantes_sont_chargees(self):
        codes = set(Devise.objects.values_list('code', flat=True))
        self.assertTrue({'XOF', 'XAF', 'EUR', 'USD', 'GBP', 'CHF', 'CAD', 'JPY', 'CNY', 'GHS', 'NGN', 'MAD', 'ZAR'} <= codes)
        xof, eur, jpy = (Devise.objects.get(code=c) for c in ('XOF', 'EUR', 'JPY'))
        self.assertEqual((xof.symbole, xof.decimales, eur.decimales, jpy.decimales, str(eur)), ('FCFA', 0, 2, 0, 'EUR — Euro'))

    def test_un_code_de_devise_est_controle(self):
        with self.assertRaises(ValidationError) as e:
            Tiers(type='CLIENT', nom='Client', devise='ZZZ').clean_fields()
        self.assertEqual(e.exception.message_dict['devise'],
                         ['Devise inconnue : ZZZ. Ajoutez-la au référentiel des devises (Paramétrage).'])

    def test_le_referentiel_se_complete_des_codes_deja_utilises(self):
        Tiers.objects.create(type='CLIENT', nom='Client australien', devise='AUD')
        self.assertEqual(completer_referentiel(), ['AUD'])
        aud = Devise.objects.get(code='AUD')
        self.assertEqual((aud.libelle, aud.symbole, aud.decimales), ('AUD', 'AUD', 2))
        self.assertEqual((completer_referentiel(), charger_devises()), ([], 0))


class DeviseDeLaSociete(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_xof_par_defaut(self):
        self.assertEqual((devise_societe().code, code_devise_societe(), Societe.courante().devise_id), ('XOF',) * 3)

    def test_fonctions_en_xof(self):
        self.assertEqual((arrondi(D('1234.5')), arrondi(D('1234.49'))), (1235, 1234))
        self.assertEqual(en_devise_societe(D('1234.56'), D('655.957')), 809818)
        self.assertEqual(montant_affiche(D('1234567.4')), '1 234 567 FCFA')
        self.assertEqual(montant_affiche(D('45.73'), 'EUR'), '45,73 EUR')
        self.assertEqual((est_locale('XOF'), est_locale('EUR')), (True, False))

    def test_fonctions_en_euros(self):
        passer_en('EUR')
        self.assertEqual((arrondi(D('1234.565')), arrondi(D('1500.4'), 'JPY')), (D('1234.57'), 1500))
        self.assertEqual(en_devise_societe(D('65595.70'), D('0.00152449')), D('100.00'))
        self.assertEqual((montant_affiche(D('-6.54')), montant_affiche(D('1234'))), ('-6,54 €', '1 234 €'))
        self.assertEqual((est_locale('EUR'), est_locale('XOF')), (True, False))

    def test_la_devise_se_choisit_tant_que_la_comptabilite_est_vide(self):
        passer_en('EUR')
        self.assertEqual(set(CompteTresorerie.objects.exclude(code='BQ-USD').values_list('devise', flat=True)), {'EUR'})
        self.assertEqual(CompteTresorerie.objects.get(code='BQ-USD').devise, 'USD')
        self.assertEqual(Tiers.objects.get(nom__startswith='Fournisseur à désigner').devise, 'EUR')
        nouveau = CompteTresorerie.objects.create(code='CAISSE-2', libelle='Caisse 2', type='CAISSE',
                                                  compte=Compte.objects.get(numero='571'))
        self.assertEqual(nouveau.devise, 'EUR')

    def test_la_devise_se_verrouille_a_la_premiere_ecriture(self):
        ecrire('OD', date(2026, 1, 5), 'Ouverture', [('521', None, 1000, 0), ('101', None, 0, 1000)])
        message = 'La comptabilité est tenue en XOF depuis 05/01/2026 : la devise de tenue ne se change plus.'
        societe = Societe.courante()
        self.assertEqual(societe.verrou_devise(), message)
        societe.devise_id = 'EUR'
        with self.assertRaises(ValidationError) as e:
            societe.full_clean()
        self.assertEqual(e.exception.message_dict['devise'], [message])
        with self.assertRaises(ValidationError):
            societe.save()
        self.assertEqual(Societe.objects.get().devise_id, 'XOF')

    def test_les_decimales_de_la_devise_de_tenue_se_figent(self):
        ecrire('OD', date(2026, 1, 5), 'Ouverture', [('521', None, 1000, 0), ('101', None, 0, 1000)])
        xof = Devise.objects.get(code='XOF')
        xof.decimales = 2
        with self.assertRaises(ValidationError) as e:
            xof.full_clean()
        self.assertEqual(e.exception.message_dict['decimales'],
                         ['Les décimales de la devise de tenue ne se changent plus : la comptabilité est ouverte.'])

    def test_le_cache_suit_le_changement_de_devise(self):
        with parametres_en_cache():
            with self.assertNumQueries(1):
                devise_societe(), devise_societe()
            passer_en('EUR')
            self.assertEqual(devise_societe().code, 'EUR')
        self.assertEqual(devise_societe().code, 'EUR')


class Lettres(TestCase):
    def test_en_lettres_lit_le_referentiel(self):
        self.assertEqual(en_lettres(D('2000000'), 'XOF'), 'deux millions de francs CFA')
        self.assertEqual(en_lettres(D('1000000'), 'EUR'), "un million d'euros")
        self.assertEqual(en_lettres(D('1234.56'), 'EUR'), 'mille deux cent trente-quatre euros et cinquante-six centimes')
        self.assertEqual(en_lettres(D('1.01'), 'USD'), 'un dollar US et un cent')
        self.assertEqual(en_lettres(D('1500.4'), 'JPY'), 'mille cinq cents yens')
        self.assertEqual(en_lettres(D('1000')), 'mille francs CFA')
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_devises`
Expected: ERROR, `ImportError` sur `Devise` ou `devise_societe`.

- [ ] **Step 3: Implement** the model, the functions, the migration and `en_lettres`, as the Files and Interfaces say.
  - `en_lettres` arrondit aux décimales de la devise : sans décimales, il n'écrit jamais de sous-unité.
  - Avec des décimales, il écrit « et <n> <sous-unité ou sous-unités> » quand la partie décimale n'est pas nulle.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test core.tests_devises && python manage.py test --parallel 4`
Expected: PASS ; la suite reste verte.

- [ ] **Step 5: Commit** — « Socle : référentiel des devises et devise de tenue de la société ».

---

### Task 2: Affichage, écrans et installation dans la devise de la société

**Files:**
- Modify: `core/templatetags/kode.py`
  - `montant(v, devise=None)` remplace `fcfa` : `nombre(arrondi(v, devise))`, « — » pour une valeur vide ;
  - `taux(v)` : le cours sans zéros inutiles, virgule décimale (655,957 ; 0,00152449) ;
  - `en_lettres(montant, devise=None)` : la devise de tenue par défaut ;
  - `ecart(valeur, reference, arrondir=False)` : arrondi de la devise de tenue sur demande ;
  - `_rendre` affiche les champs nommés `taux_change` par `taux`.
- Modify: tous les gabarits.
  - `|fcfa` devient `|montant` :
    `grep -rl '|fcfa' --include=*.html . | xargs sed -i 's/|fcfa/|montant/g'`.
  - L'appel du gabarit `gestion/business_plan.html` à `ecart` suit le nouveau paramètre.
  - `maintenance/tests_ecrans.py` importe `montant`.
- Modify: `core/contexte.py` : `devise_societe`, un `SimpleLazyObject(devise_societe)`.
- Modify: `core/crud.py`
  - `SelectDevise(forms.Select)` : propose les devises du référentiel, lues au rendu. Il garde en tête un code déjà
    enregistré qui n'y est pas.
  - `_champ_formulaire` donne ce widget aux champs texte nommés `devise`.
- Modify: `core/ecrans.py`
  - **Écran `Devises`** : slug `devises`, groupe Paramétrage, rôles ADMIN et COMPTA, création, pas de suppression.
    - Colonnes : code, libellé, symbole, décimales.
  - **`Identite`** : `devise` dans les champs et la section « Identité ».
    - `formulaire` désactive le champ quand `verrou_devise()` répond.
    - L'aide du champ devient alors ce message.
- Modify: `core/management/commands/initialiser.py` (hors démonstration)
  - **Devises** : `charger_devises()` au début, `completer_referentiel()` à la fin.
  - **Comptes de trésorerie** : `CAISSE` et `MOMO` dans la devise de la société.
    - Le compte bancaire d'exploitation se crée, si aucun compte de trésorerie ne porte le compte 521, avec le code
      `BQ-<devise>`. Une base en XOF garde donc `BQ-XOF`.
  - **Fournisseur générique** : dans la devise de la société.
- Test: `core/tests_devises.py` : classes `Affichage`, `Ecrans`, `Installation`.

**Interfaces:**
- Consumes: tâche 1.
- Produces:
  - filtres `montant` et `taux` ;
  - variable de gabarit `devise_societe` ;
  - écran `devises` ;
  - `core.crud.SelectDevise`.

- [ ] **Step 1: Write the failing tests**

```python
class Affichage(TestCase):
    def rendre(self, gabarit, **contexte):
        return Template('{% load kode %}' + gabarit).render(Context(contexte))

    def test_filtre_montant(self):
        self.assertEqual(self.rendre('{{ v|montant }}', v=D('1234567.5')), '1 234 568')
        self.assertEqual(self.rendre("{{ v|montant:'USD' }}", v=D('1234.5')), '1 234,50')
        self.assertEqual(self.rendre('{{ v|montant }}', v=None), '—')
        passer_en('EUR')
        self.assertEqual(self.rendre('{{ v|montant }}', v=D('1234567.5')), '1 234 567,50')

    def test_filtre_taux(self):
        self.assertEqual(self.rendre('{{ v|taux }}', v=D('655.95700000')), '655,957')
        self.assertEqual(self.rendre('{{ v|taux }}', v=D('0.00152449')), '0,00152449')
```

Les classes `Ecrans` (après `initialiser`, un administrateur du groupe ADMIN) et `Installation` portent :
- **`test_le_symbole_est_dans_le_contexte`** : la page d'accueil a `devise_societe.symbole` « FCFA » ; « € » après
  `passer_en('EUR')`.
- **`test_le_referentiel_se_complete_a_l_ecran`** :
  - un envoi sur `/e/devises/nouveau/` crée AUD (« Dollar australien », « $ AU », 2 décimales…) ;
  - le code « aud » est refusé.
- **`test_l_identite_propose_la_devise_de_tenue`** : le champ `devise` de `/e/societe/<pk>/modifier/` est actif ; un
  envoi avec EUR enregistre EUR.
- **`test_le_verrou_resiste_a_un_envoi_force`** :
  - après une écriture, le champ est désactivé et son aide est le message du verrou ;
  - un envoi avec EUR laisse la société en XOF.
- **`test_les_devises_se_choisissent_dans_le_referentiel`** : le champ `devise` du formulaire d'un tiers est un
  `SelectDevise` qui propose EUR.
- **`test_un_code_inconnu_reste_affiche_et_se_refuse`** :
  - un tiers créé en AUD (absent du référentiel) s'affiche avec `<option value="AUD" selected>` ;
  - son enregistrement inchangé est refusé par « Devise inconnue : AUD… », et le tiers garde AUD.
- **`test_une_installation_en_euros`** :
  - `passer_en('EUR')` puis `initialiser` donnent `CAISSE` et `MOMO` en EUR, le compte 521 en `BQ-EUR` / EUR,
    `BQ-USD` en USD et le fournisseur générique en EUR ;
  - un second `initialiser` ne crée aucun compte de trésorerie.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_devises`
Expected: FAIL ou ERROR sur les filtres `montant` et `taux`, l'écran `devises` et le champ `devise` de l'Identité.

- [ ] **Step 3: Implement** as the Files say.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test core && python manage.py test --parallel 4`
Expected: PASS ; la suite reste verte (le renommage du filtre ne change aucun affichage en XOF).

- [ ] **Step 5: Commit** — « Devise de tenue : affichage, référentiel à l'écran et installation ».

---

### Task 3: Comptabilité, trésorerie et FNE

**Files:**
- Modify: `compta/models.py`
  - **`FactureFournisseur`** :
    - `devise` : défaut `code_devise_societe`, validateur ;
    - `taux_change` (R6) : libellé « Cours (devise de la société pour 1 unité) » ;
    - cours 1 à l'enregistrement si la devise est locale.
  - **`FactureClient`** :
    - `devise` devient une propriété (`code_devise_societe()`) ; `taux_change` reste 1 ;
    - la docstring dit « dans la devise de la société ».
  - **`Reglement`** : `taux_change` (R6) « Cours du jour (devise de la société pour 1 unité) ».
  - **`Avoir`** : défaut de `devise`, cours (R6).
  - **Libellés** (R4) : `ecart_change`, `montant` de la ligne 389, `montant_fcfa.short_description`.
  - **Arrondis** (R2) :
    - prorata d'une régularisation : `arrondi` ;
    - `PlanPeriodique.quote_part()` : `arrondi` ;
    - `Avoir.montant_fcfa()` : `en_devise_societe`.
- Modify: `compta/services.py`
  - **R1** :
    - `creer_facture` : un mélange réceptions et frais s'autorise si la commande est locale ;
    - devise par défaut d'une facture créée : la devise de la société ;
    - flux de `flux_prevus` ;
    - `position_change` : exclut la devise de la société, pour les flux comme pour les comptes.
  - **`valider_reglement`** :
    - « Le compte de trésorerie doit être en <code> ou dans la devise de la facture. » ;
    - « Une facture en <code> se règle au taux 1. ».
  - **R3** : messages de la vente locale, de l'écart de change et de l'abonnement soldé.
  - **R2** :
    - arrondi final de `flux_prevus` : `arrondi` ;
    - `reste` converti de la balance âgée : `en_devise_societe`.
- Modify: `compta/templates/compta/`
  - `facture_client.html` : total TTC et `en_lettres:f.devise` ;
  - `balance_agee.html`, `a_facturer.html`, `planning.html` et `_vente_locale.html` : R5.
- Modify: `core/fne.py`
  - `transmettre` lève d'abord, hors XOF, `ErreurFNE` avec le message : « La plateforme FNE de la DGI ne certifie que
    des montants en XOF ; la comptabilité est tenue en <code>. Certifiez ce document sur la plateforme, puis saisissez
    son numéro. »
  - `visible_certifier` est faux hors XOF. `saisir` reste ouvert.
- Create: migration `compta`.
- Test:
  - `core/tests_societe_en_euros.py` (nouveau) : base `EnEuros` ; classe `Comptabilite(EnEuros)`.
    - Ses réceptions et factures reprennent les aides de `compta/tests.py` (`Base.reception`, `Base.facture`).
    - Le compte bancaire est celui du compte 521.
  - `core/tests_fne.py` : `test_transmission_refusee_hors_xof`.

**Interfaces:**
- Consumes: tâches 1 et 2.
- Produces: `core.tests_societe_en_euros.EnEuros` (`setUpTestData` : `passer_en('EUR')` puis `initialiser`), et sa
  méthode `page(url) -> str`, qui vérifie le statut 200 et l'absence de « FCFA ».

- [ ] **Step 1: Write the failing tests** (montants exacts)
  - **`test_facture_fournisseur_au_centime`** :
    - réception d'une ligne à 1 234,56 € HT, facturée et validée ;
    - `(total_ht, tva, total_ttc)` = (1234.56, 222.22, 1456.78) ;
    - solde du 4012 du fournisseur : -1456.78.
  - **`test_reglement_au_centime_dans_la_devise_de_la_societe`** :
    - règlement de 1 456,78 par la banque 521 ;
    - mouvement de trésorerie `(montant, contre_valeur)` = (-1456.78, -1456.78) ;
    - facture PAYEE.
  - **`test_ecart_de_change_en_perte_au_centime`** :
    - fournisseur étranger, commande de 1 000 USD au cours 0,92345678 ;
    - facture : dette de 923,46 € ;
    - règlement de 1 000 USD par la banque 521 au cours 0,93 : écart -6,54 ;
    - le message se termine par « écart de change de -6,54 €. ».
  - **`test_controles_de_devise_du_reglement`** :
    - une facture en EUR payée par `BQ-USD` : « Le compte de trésorerie doit être en EUR ou dans la devise de la
      facture. » ;
    - au cours 1,1 : « Une facture en EUR se règle au taux 1. ».
  - **`test_un_document_dans_la_devise_de_la_societe_est_au_cours_1`** : une facture fournisseur en EUR enregistrée au
    cours 1,5 garde le cours 1.
  - **`test_vente_locale_en_euros`** :
    - vente locale de lignes libres à 1 000,00 € HT, TVA 18 % ;
    - le message de validation contient « 1 180 € TTC » ;
    - la page d'impression contient « mille cent quatre-vingts euros » et pas « FCFA ».
  - **`test_planning_et_position_de_change`** :
    - une facture de 1 000 USD au cours 0,92345678 non réglée ;
    - un flux de `flux_prevus` (montant 923.46, devise USD, montant en devise 1000) ;
    - la page du planning est propre (`page`) ;
    - `position_change()` n'a qu'une ligne, USD, à payer 1000.
  - **`test_abonnement_au_centime`** : un abonnement de 1 000,00 € sur 3 mois a une quote-part de 333.33.
  - **`test_contre_valeur_de_la_tresorerie`** :
    - la banque 521 avec un solde initial de 1 000,50 : `contre_valeur()` = 1000.50 ;
    - `BQ-USD` avec un solde initial : son solde initial n'entre pas dans la contre-valeur.
  - **`test_transmission_refusee_hors_xof`** (`core/tests_fne.py`) :
    - en EUR, FNE active en transmission automatique ;
    - `transmettre(f)` rend `(False, <message>)` et laisse `fne_statut` à `ECHEC` ;
    - `visible_certifier(f)` est faux ;
    - `saisir(f, data={'reference': 'FNE-1'})` certifie à la main.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_societe_en_euros.Comptabilite core.tests_fne`
Expected: FAIL. Exemples : arrondi au franc (1457, 333), contrôle « XOF » du règlement, transmission FNE tentée.

- [ ] **Step 3: Implement** with rules R1 to R7.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test compta core && python manage.py test --parallel 4`
Expected: PASS ; la suite reste verte (messages d'anciens tests mis à jour, notés au registre).

- [ ] **Step 5: Commit** — « Devise de tenue : comptabilité, trésorerie et FNE ».

---

### Task 4: Achats, ventes et logistique, planteurs

**Files:**
- Modify: `achats/models.py`
  - `Offre` et `CommandeAchat` : défaut de `devise`, validateur, cours (R6) ;
  - `total_fcfa` et `valeur_fcfa` par `en_devise_societe` ;
  - libellés (R4).
- Modify: `achats/services.py`
  - devise d'une offre préparée : celle du fournisseur étranger, sinon celle de la société ;
  - comparatif par `en_devise_societe` ;
  - message de dépassement du bon (R3) ; docstring.
- Modify: `achats/avenants.py` : hausse par `en_devise_societe`, message (R3).
- Modify: `achats/inventaire.py` (lot 5) : `_montant` disparaît au profit de `montant_affiche`.
- Modify: `achats/templates/achats/` : `etat_stocks.html`, `_ventilation.html`, `comparatif.html` (R5).
- Modify: `ventes/models.py`
  - contrat (ligne 67) et `FactureVente` : validateur de `devise` ;
  - `SousContrat` et `FactureVente` : cours (R6) ;
  - `SousContrat.save()` : cours 1 si `est_locale(self.devise())` ;
  - libellé de `montant_fcfa` : « Contre-valeur (devise de la société) » ;
  - autres libellés (R4) : frais d'immobilisation, prix CAF « Prix de référence CAF (par kg) », prix unitaire « (HT) ».
- Modify: `ventes/services.py`
  - `_charge` : `arrondi` ;
  - libellés et messages du DUS et de la parafiscalité : `nombre` et `montant_affiche` (R3) ;
  - `facturer_sous_contrat` : `montant_fcfa = en_devise_societe(montant, sc.taux_change)`.
- Modify: `ventes/templates/ventes/facture.html` : « Contre-valeur : {{ f.montant_fcfa|montant }}
  {{ devise_societe.symbole }} au taux de {{ f.taux_change|taux }} ».
- Modify: `planteurs/models.py` : libellés des prix (R4) ; `arrondi` (ligne 84).
- Modify: `planteurs/services.py` : arrondis des montants (R2) aux lignes 150, 214, 222, 276 et 286. L'exposition, un
  pourcentage (ligne 394), ne change pas.
- Modify: `planteurs/templates/planteurs/` : `compte.html`, `decompte.html`, `bordereau.html`, `encours.html` (R5).
- Create: migrations `achats`, `ventes`, `planteurs`.
- Test: `core/tests_societe_en_euros.py` : classes `Achats(EnEuros)`, `Planteurs(EnEuros)` et `Ventes(TestCase)`.
  - `Ventes` charge la démonstration, puis passe la société en EUR par `Societe.objects.update(devise='EUR')`. Ce
    contournement du verrou est réservé au test.

**Interfaces:**
- Consumes: tâches 1 à 3 (`EnEuros`, `page`).

- [ ] **Step 1: Write the failing tests** (montants exacts)
  - **`Achats.test_commande_en_dollars_convertie_au_centime`** :
    - commande de 1 000 USD au cours 0,92345678 : `total_fcfa()` = 923.46 ;
    - une commande créée sans devise est en EUR ;
    - une commande en EUR enregistrée au cours 1,5 garde le cours 1.
  - **`Achats.test_comparatif_des_offres_en_euros`** :
    - deux offres, en EUR et en USD ;
    - la page du comparatif est propre (`page`) et montre le total converti « 923,46 ».
  - **`Achats.test_regularisation_des_stocks_en_euros`** : le scénario de
    `achats.tests_inventaire.Page.test_regulariser_depuis_la_page`, en euros ; le message porte « € » et pas « FCFA ».
  - **`Ventes.test_un_sous_contrat_dans_la_devise_de_la_societe_est_au_cours_1`** :
    - le sous-contrat de la démonstration (en EUR) enregistré prend le cours 1 ;
    - facturé, sa contre-valeur égale son montant en devise, au centime.
  - **`Ventes.test_facture_export_en_dollars_au_centime`** :
    - le contrat passe en USD, le sous-contrat au cours 0,92345678 ;
    - facturé, `montant_fcfa = en_devise_societe(montant_devise, 0.92345678)` a des centimes ;
    - l'impression montre la contre-valeur en €, le cours « 0,92345678 » et le montant en lettres en « dollars US », sans
      « FCFA ».
  - **`Ventes.test_parafiscalite_au_centime`** :
    - `PARAFISCALITE_KG` à 0,0335 ; poids déclaré 1 000,5 kg ;
    - réception de 33,52 € ;
    - message « Parafiscalité générée : réception <numéro> de 33,52 € au compte de <transitaire>. ».
  - **`Planteurs.test_achat_de_fond_de_tasse_au_centime`** :
    - prix bord champ 0,45 € ; ticket de 1 234 kg ;
    - montant de la ligne 555.30 ;
    - le décompte est propre (`page`).

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_societe_en_euros.Achats core.tests_societe_en_euros.Ventes core.tests_societe_en_euros.Planteurs`
Expected: FAIL. Exemples : 923 au lieu de 923.46, cours 655,957 gardé, « FCFA » dans les pages.

- [ ] **Step 3: Implement** with rules R1 to R7.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test achats ventes planteurs core && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Devise de tenue : achats, ventes et logistique, planteurs ».

---

### Task 5: Paie, missions et recrutement

**Files:**
- Modify: `rh/paie.py`
  - `FRANC` et `_franc` disparaissent : les lignes de bulletin s'arrondissent par `arrondi`, la devise étant lue une fois
    par calcul de période ;
  - `_fcfa` et ses messages (R3) ;
  - compte de paiement : comptes actifs de la devise de la société, message « Choisissez le compte de caisse ou de
    banque en <code> qui paie les salaires. ».
- Modify: `rh/formules.py` : `arrondi(x)` sans décimales précisées prend celles de la devise de tenue.
  - L'import se fait dans la fonction, le module restant sans base de données à l'import.
  - `arrondi(x, 0)` garde 0.
- Modify: `rh/services.py` : `fcfa` disparaît au profit de `montant_affiche`, aussi dans `rh/recrutement.py` et
  `rh/ecrans.py`.
- Modify: `rh/missions.py` : compte de trésorerie de la devise de la société (R1), messages (R3).
- Modify: `rh/ecrans.py` : choix et filtres des comptes de trésorerie (R1) ; message du recalcul (R3).
- Modify: `rh/models.py` : `limit_choices_to` du compte « Versé par » (R1) ; libellés du barème (R4).
- Modify: `rh/templates/rh/` : `_mission.html`, `mon_espace.html`, `_demande_personnel.html`, `bulletin.html` (R5).
- Create: migration `rh`.
- Test: `core/tests_societe_en_euros.py` : classe `Paie`, sur la base de `rh/tests_paie.py`.
  - `setUpTestData` appelle `passer_en('EUR')` avant `super().setUpTestData()`.

**Interfaces:**
- Consumes: tâches 1 à 3.

- [ ] **Step 1: Write the failing tests**
  - **`test_bulletin_au_centime`** :
    - un salarié à 2 345,67 € par mois, paie de mars 2026 calculée ;
    - la ligne du salaire de base vaut 2345.67, la retenue CNPS 6,3 % vaut 147.78 ;
    - chaque montant du bulletin a au plus deux décimales, et le net n'est pas arrondi à l'euro ;
    - la page du bulletin est propre (`page`).
  - **`test_formule_arrondie_aux_decimales_de_la_devise`** :
    - `evaluer('arrondi(x)', {'x': D('1.555')})` vaut 1.56 en EUR et 2 en XOF ;
    - `evaluer('arrondi(x, 0)', …)` vaut 2 en EUR.
  - **`test_paiement_des_salaires_dans_la_devise_de_la_societe`** :
    - le formulaire ne propose que les comptes en EUR ;
    - payer par `BQ-USD` est refusé par le message de la règle.
  - **`test_avance_de_mission_en_euros`** : une avance de 150,50 € versée ; message « Avance de 150,50 € versée à
    <salarié>. ».

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_societe_en_euros.Paie`
Expected: FAIL. Exemples : 2346 et 148, contrôle « XOF » du paiement.

- [ ] **Step 3: Implement** with rules R1 to R7.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test rh core && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Devise de tenue : paie, missions et recrutement ».

---

### Task 6: Dépenses de note de frais en devises (§ 5.6.1)

**Files:**
- Modify: `frais/models.py` (`DepenseFrais`)
  - **Nouveaux champs** :
    - `devise` : défaut `code_devise_societe`, validateur ;
    - `montant_devise` : « Montant payé (TTC, devise de la dépense) » ;
    - `taux_change` : « Cours (devise de la société pour 1 unité) », R6, vide permis, aide « Obligatoire hors devise
      de la société ; 1 sinon. ».
  - **`montant`** : « Montant (devise de la société) », non éditable. `save()` le calcule :
    - dans la devise de la société : cours 1, `montant = arrondi(montant_devise)` ;
    - sinon : `montant = en_devise_societe(montant_devise, taux_change)`.
  - **Compatibilité** : une dépense créée avec son seul `montant`, sans `montant_devise`, est dans la devise de la
    société (`montant_devise = montant`).
  - **TVA** : `tva_deductible()` est nulle hors devise de la société.
  - **`clean()`** :
    - le contrôle de positivité porte sur `montant_devise` ;
    - hors devise de la société, un cours manquant ou nul est refusé : « Indiquez le cours : unités de <société> pour
      1 <devise>. » ;
    - hors devise de la société, une TVA non nulle est refusée : « La TVA ne se récupère que sur une dépense en
      <société> : laissez ce champ vide. ».
  - **`RemboursementFrais.compte_tresorerie`** : aide « … dans la devise de la société. ».
- Modify: `frais/ecrans.py`
  - lignes des dépenses : champs `date, categorie, libelle, devise, montant_devise, taux_change, tva, justificatif,
    centre_cout, zone, campagne` ;
  - colonnes : montant en devise, devise, cours et montant converti ;
  - comptes de remboursement : ceux de la devise de la société (R1).
- Modify: `frais/services.py`
  - contrôle du compte de remboursement : « Les notes de frais se remboursent en <code> : choisissez une caisse ou un
    compte en <code>. » ;
  - messages (R3).
- Modify: `frais/templates/frais/` : `a_rembourser.html`, `_collaborateur.html` (R5).
- Modify: `core/management/commands/initialiser.py` : la démonstration ajoute une dépense en euros (devise EUR, 45,73
  au cours 655,957) à une note de frais (§ 6).
- Create: migration `frais`.
  - Ajout de `devise` (défaut littéral `'XOF'` pour les lignes existantes), de `montant_devise` (vide permis) et de
    `taux_change`.
  - `RunPython` recopie `montant` dans `montant_devise` et met le cours à 1.
  - Puis `montant_devise` devient obligatoire, et le défaut de `devise` devient `code_devise_societe`.
- Test:
  - `frais/tests.py` : classe `DepensesEnDevises(Base)` (société en XOF) ;
  - `core/tests_societe_en_euros.py` : classe `NotesDeFrais(EnEuros)`.

**Interfaces:**
- Consumes: tâches 1 et 2. `Base.note()` de `frais/tests.py` reste utilisable grâce à la compatibilité.

- [ ] **Step 1: Write the failing tests** (montants exacts)
  - **`test_depense_dans_la_devise_de_la_societe`** : `montant_devise` 30 000, sans devise ni cours → (devise, cours,
    montant) = ('XOF', 1, 30000).
  - **`test_depense_creee_par_son_seul_montant`** : `montant=30000` → `montant_devise` 30000, devise XOF.
  - **`test_depense_en_euros_convertie_au_franc`** :
    - hébergement (TVA récupérable), EUR, 45,73 au cours 655,957 ;
    - montant 29997, `tva_deductible()` 0.
  - **`test_cours_obligatoire_hors_devise_de_la_societe`** : EUR sans cours → erreur sur `taux_change`, « Indiquez le
    cours : unités de XOF pour 1 EUR. ».
  - **`test_pas_de_tva_hors_devise_de_la_societe`** : EUR avec une TVA de 10 → erreur sur `tva`, « La TVA ne se
    récupère que sur une dépense en XOF : laissez ce champ vide. ».
  - **`test_la_note_se_comptabilise_sur_le_montant_converti`** : la note portant la dépense en euros comptabilisée → la
    charge au 6384 et la dette au 4286 valent 29997.
  - **`test_tableau_des_depenses`** : la fiche de la note montre « 45,73 », « EUR », « 655,957 » et « 29 997 ».
  - **`test_remboursement_dans_la_devise_de_la_societe`** : un remboursement par `BQ-USD` est refusé par le message de
    la règle.
  - **`NotesDeFrais.test_depense_en_francs_cfa_dans_une_societe_en_euros`** :
    - XOF, 65 595,70 au cours 0,00152449 → montant 100.00 ;
    - la fiche de la note est propre (`page`) et montre « 65 595,70 », « XOF » et « 0,00152449 ».

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test frais.tests.DepensesEnDevises core.tests_societe_en_euros.NotesDeFrais`
Expected: ERROR, champs `devise`, `montant_devise` et `taux_change` inconnus.

- [ ] **Step 3: Implement** as the Files say. Les envois de formulaires des tests d'écran existants passent de
  `montant` à `montant_devise` (noté au registre).

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test frais rh core && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Notes de frais : dépenses en devises, converties dans la devise de la société ».

---

### Task 7: Contrôle de gestion, immobilisations, maintenance et parc

**Files:**
- Modify: `gestion/models.py`
  - engagement d'un bon CAPEX : `en_devise_societe` (R2) ;
  - business plan : cours (R6) et libellé ;
  - unités des indicateurs : `'{devise}/kg'` pour `COUT_FOB` et `USINAGE`, `'{devise}'` pour `TRESORERIE`.
- Modify: `gestion/services.py`
  - `_fcfa` disparaît (R3) ;
  - arrondis aux lignes 323, 800, 801, 816, 853 et 1013 (R2) ;
  - `tresorerie_nette` : soldes initiaux des comptes de la devise de la société (R1) ;
  - les indicateurs remplacent `{devise}` par le symbole ;
  - messages (R3).
- Modify: `gestion/views.py` : message de la répartition (R3).
- Modify: `gestion/templates/gestion/` : `business_plan.html`, `tableau_de_bord.html`, `tresorerie.html` (R5).
- Modify: `immobilisations/plan.py` : les dotations s'arrondissent par `arrondi`, la devise passée par l'appelant ou lue
  une fois par échéancier. La docstring dit « à l'arrondi de la devise de tenue ».
- Modify: `immobilisations/models.py` : `fcfa` disparaît (R3) ; arrondi des unités d'œuvre (R2).
- Modify: `immobilisations/services.py`, `immobilisations/annulations.py`, `immobilisations/views.py` : messages (R3).
- Modify: `immobilisations/templates/immobilisations/parc.html` (R5).
- Modify: `maintenance/models.py`
  - montants reçus et coût de main-d'œuvre : `en_devise_societe` et `arrondi` (R2) ;
  - libellés (R4) ;
  - affichage des contrats : `montant_affiche` (R3).
- Modify: `maintenance/indicateurs.py` (R2), `maintenance/contrats.py` (`_montant`, R3), `maintenance/ecrans.py`
  (libellés des actions, R4).
- Modify: `maintenance/templates/maintenance/` : `couts.html`, `_equipement.html` (R5).
- Modify: `parc/services.py`
  - `_fcfa` disparaît ;
  - montant du plein : `arrondi(quantite × prix)` ;
  - messages (R3).
- Modify: `parc/prestations.py` (`_fcfa`, R3) ; `parc/models.py` (libellés R4, prorata R2).
- Modify: `parc/templates/parc/` : `_vehicule.html`, `couts.html`, `carburant.html` (R5).
- Create: migrations `gestion`, `immobilisations` (si un libellé change), `maintenance`, `parc`.
- Test: `core/tests_societe_en_euros.py` : classe `GestionEtParcs(EnEuros)`. Ses fixtures reprennent les aides des
  tests de chaque application.

**Interfaces:**
- Consumes: tâches 1 à 3.

- [ ] **Step 1: Write the failing tests** (montants exacts)
  - **`test_plein_de_carburant_au_centime`** : 45,5 L à 1,789 €/L → montant 81.40, message « Plein <n> validé : 45,5 L,
    81,40 €. ».
  - **`test_dotation_au_centime`** :
    - une immobilisation de 12 345,67 €, linéaire sur 5 ans, mise en service le 1er janvier 2026 ;
    - première dotation mensuelle 205.76 ; la somme des échéances vaut 12345.67.
  - **`test_main_d_oeuvre_au_centime`** : 2,5 h au coût horaire de 37,35 € → 93.38.
  - **`test_tresorerie_nette_en_euros`** :
    - la banque 521 avec un solde initial de 1 000,50 : `tresorerie_nette(J)` vaut 1000.50 ;
    - la page du tableau de trésorerie est propre (`page`).
  - **`test_indicateurs_en_euros`** : le tableau de bord montre « €/kg » et pas « F/kg » ni « FCFA ».

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_societe_en_euros.GestionEtParcs`
Expected: FAIL. Exemples : 81, 206 et 93 au lieu de 81.40, 205.76 et 93.38, « FCFA » et « F/kg » dans les pages.

- [ ] **Step 3: Implement** with rules R1 to R7.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test gestion immobilisations maintenance parc core && python manage.py test --parallel 4`
Expected: PASS ; les budgets de requêtes du lot 4 tiennent.

- [ ] **Step 5: Commit** — « Devise de tenue : contrôle de gestion, immobilisations, maintenance et parc ».

---

### Task 8: Recette d'une société tenue en euros, et documentation

**Files:**
- Modify: `core/management/commands/initialiser.py` (démonstration). Elle s'installe dans la devise de la société :
  - les recherches de `BQ-XOF` passent par le compte bancaire d'exploitation (compte 521) ;
  - les tiers locaux (lignes 489, 1788, 1789) prennent la devise de la société.
- Modify: `core/tests_societe_en_euros.py` : classe `Recette(TestCase)`.
  - `setUpTestData` : `passer_en('EUR')` puis `initialiser --demo`.
  - Elle joue les sept parcours du § 5.7 dans cette société :
    1. trésorerie et règlements ;
    2. facture export en USD avec écart de change ;
    3. facture fournisseur ;
    4. note de frais en XOF ;
    5. bulletin de paie ;
    6. planning de trésorerie ;
    7. impression d'une facture avec le montant en lettres.
  - Elle parcourt aussi tous les écrans.
- Modify: `README.md`
  - **Devise de tenue** : le choix à l'installation, le verrou, le référentiel et son écran.
  - **Limites** :
    - les montants de paramétrage (barèmes de paie, prix APROMAC et CAF, TS douane, tarifs, seuils) sont dans la
      devise de tenue : une installation hors XOF saisit des barèmes adaptés ;
    - la FNE est réservée à XOF ;
    - les rapports n'existent pas dans une seconde devise.
  - **Notes de frais** : dépenses en devises, cours et TVA.
  - **Mise à jour** : migrations puis `initialiser`. La société prend XOF, le référentiel est chargé et complété des
    codes déjà utilisés, et les dépenses sont reprises en XOF au cours 1.
- Test: `core/tests_societe_en_euros.py` (`Recette`).

**Interfaces:**
- Consumes: tâches 1 à 7.

- [ ] **Step 1: Write the failing tests**
  - **`test_la_demonstration_s_installe_en_euros`** :
    - la démonstration est installée ; la société est en EUR et verrouillée ;
    - les comptes de trésorerie locaux sont en EUR.
  - **`test_aucun_ecran_ne_montre_le_franc_cfa`** : parcours de `core.tests.test_tous_les_ecrans_s_affichent`, connecté
    en administrateur. Il couvre :
    - les listes, fiches et formulaires du registre ;
    - les pages de `core.crud.PAGES` ;
    - les impressions des factures, de l'avoir, du bulletin, du décompte et du bordereau.
    Chaque réponse rend 200 et ne contient pas « FCFA ».
  - **Un test par parcours du § 5.7**, chacun avec ses montants au centime. Ils reprennent les scénarios des tâches 3 à
    6 sur les données de la démonstration en euros, plus l'impression d'une vente locale en lettres :
    - `test_parcours_tresorerie_et_reglements` ;
    - `test_parcours_facture_export_en_dollars` ;
    - `test_parcours_facture_fournisseur` ;
    - `test_parcours_note_de_frais_en_xof` ;
    - `test_parcours_bulletin_de_paie` ;
    - `test_parcours_planning_de_tresorerie` ;
    - `test_parcours_impression_en_lettres`.
  - **Écritures de chaque parcours** : aucune ligne n'est un multiple de 1 € quand son montant de départ ne l'est pas.

- [ ] **Step 2: Run them to verify they fail**

Run: `python manage.py test core.tests_societe_en_euros.Recette`
Expected: FAIL. La démonstration cherche `BQ-XOF`, et des « FCFA » restent sur des écrans non balayés.

- [ ] **Step 3: Implement**
  - Rendre la démonstration indépendante de la devise.
  - Corriger chaque « FCFA » que le parcours trouve, par les règles R1 à R7, et noter chacun au registre.
  - Écrire le README.

- [ ] **Step 4: Run the tests and the suite**

Run: `python manage.py test core && python manage.py test --parallel 4`
Expected: PASS.

- [ ] **Step 5: Commit** — « Devise de tenue : recette d'une société en euros et documentation ».
