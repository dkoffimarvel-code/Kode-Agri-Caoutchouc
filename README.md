# ERP KODE — filière caoutchouc naturel (fond de tasse)

Application web de gestion issue du cahier des charges « ERP KODE ». Sont couverts à ce jour, de la pesée du
planteur au conteneur embarqué et à sa traduction comptable :

| Domaine | Contenu |
|---|---|
| Données de référence | Tiers (planteurs, coopératives, clients, transitaires), parcelles géolocalisées, articles, entrepôts, souches de numérotation, centres de gestion, paramètres |
| Module 1 — Planteurs et coopératives | Import des tickets de pesée (CSV / Excel), commandes, réceptions par lot, prix Apromac mensuel, avances et récupérations, primes, retenues, décomptes, ordres de paiement, lettrage, encours et risque crédit, traçabilité EUDR |
| Module 2 — Achats et stock | Articles et catégories de frais généraux, centres de coûts, demandes d'achat, appels d'offres avec tableau comparatif, commandes, réceptions partielles et bons de réception de travaux, dossiers d'import avec ventilation des frais d'approche, transferts, bons de sortie magasin, inventaires, pièces jointes, inventaire permanent ou intermittent, journal analytique |
| Module 4 — Production et qualité | OF de mélange, de production et d'essai, paniers, colis sérialisés de 1 260 kg, consommation au DRC de référence et magasin « Écart DRC », laboratoire et classement TSR10 / TSR20 / OFFSPECS, déclassement, reconditionnement, clôture et coût de revient, contrôles qualité |
| Module 5 — Logistique et vente | Contrats Spot / Long terme, sous-contrats, ordres de voyage et conteneurs, empotage, contrôle à libération, bon d'expédition, transfert au port, départ navire, DUS et parafiscalité, facture export, clôture documentaire |
| Module 8 — Comptabilité et finance | Écritures automatiques dont le journal et les comptes se paramètrent tous (règles de comptabilisation, positions fiscales, compte de tiers par fiche), compte d'attente « biens reçus non facturés », facture fournisseur sur réception avec rapprochement à trois niveaux, factures clients de vente locale avec TVA collectée, règlements et encaissements avec écarts de change, comptes de caisse et de banque, rapprochement bancaire avec un format de relevé par banque, planning de trésorerie mensuel et hebdomadaire, position de change, régularisations avec extourne automatique, abonnements, charges à répartir, provisions, verrou de période, balance générale, grand livre, balance âgée clients |

Restent à développer : modules 3, 6, 7, 9, 10 et 11. Dans le module 8, les immobilisations (§ 8.4) et les notes de frais (§ 8.5.2) attendent les modules 3 et 6.

## Démarrage

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py initialiser --demo
python manage.py runserver
```

Puis ouvrir http://localhost:8000. Comptes de démonstration (mot de passe `kode2026`) : `admin`, `collecte`,
`production`, `labo`, `logistique`, `magasin`, `compta`, `dg`, `achats`, `magasinier`. Des fichiers d'essai sont créés dans `exemples/` :
`pesees_a_importer.csv` (pont-bascule), `releve_bancaire.csv` et `releve_bancaire_debit_credit.csv` (le même relevé
dans deux formats de banque, pour le rapprochement bancaire).

Sans `--demo`, seule la base de paramétrage est créée (souches, articles, comptes, grille des grades…).
En production : définir `KODE_SECRET_KEY`, `KODE_DEBUG=0`, `KODE_HOSTS` et les variables `KODE_DB_*` (PostgreSQL).

### Mettre à jour une base existante

```bash
python manage.py migrate
python manage.py initialiser
```

`initialiser` (sans `--demo`) ajoute le paramétrage manquant — nouvelles règles de comptabilisation, positions
fiscales, formats de relevé — sans toucher à ce qui existe déjà. Les deux commandes sont nécessaires après une
mise à jour : sans la seconde, les opérations dont la règle manque sont refusées avec un message qui le dit.

```bash
python manage.py test
```

## Organisation du code

- `core/` — socle : numérotation, tiers, stock, comptabilité, et `crud.py`, le cadre générique des écrans.
- `planteurs/`, `achats/`, `production/`, `ventes/`, `compta/` — un dossier par module : `models.py` (données),
  `services.py` (règles de gestion, référencées par leur numéro RG-x.y), `ecrans.py` (écrans), `views.py` (pages spécifiques).
- `core/fabrique.py` — fabriques de données réservées aux tests.

## Choix d'interprétation du cahier des charges

- **Grille des grades** : lue de façon cumulative (TSR10 si tous ses seuils sont tenus, sinon TSR20, sinon OFFSPECS).
  La lecture littérale du tableau du § 5.2.2 laisserait des valeurs sans grade. Modifiable dans Paramétrage → Grille des grades.
- **Défaut de texture** : le colis garde l'article de ses spécifications et porte le statut du défaut, en quarantaine
  (RG-4.11) ; il n'est proposé qu'aux contrats qui acceptent explicitement ces défauts (RG-5.15).
- **Numéro de série du colis** : usine + équipe, date, n° chronologique, séchoir (ex. `U01A-261110-000001-S01`).
- **Primes de période** : calculées quand la facturation couvre le mois jusqu'à son dernier jour.
- **Frais logistiques** (voyage, transfert au port, franchise, transit, DUS, parafiscalité) : générés comme
  « réceptions de frais » à facturer, aux tarifs des Paramètres généraux, en attendant le module Achats.
- **DUS** : le taux n'est pas donné dans le cahier ; il est paramétrable (1,5 % par défaut, à confirmer).
- **Demande d'achat** : le besoin est saisi sans fournisseur ; le « fournisseur générique de demande d'achat » du cahier
  n'est pas repris, les fournisseurs n'apparaissent qu'à l'appel d'offres.
- **Import** : la réception d'une commande étrangère est bloquée tant que son dossier d'import n'est pas validé,
  puisque c'est lui qui fixe le coût complet d'entrée en stock.
- **Journal analytique** : les réceptions, sorties, transferts et écarts d'inventaire y sont écrits dès maintenant ;
  le module 9 (contrôle de gestion) les exploitera. En inventaire intermittent, ils sont marqués « déversement direct ».
- **Mode d'inventaire** : paramètre général `MODE_INVENTAIRE` (PERMANENT ou INTERMITTENT) ; il ne concerne que les
  achats stockés, pas le fond de tasse ni les produits finis.
- **Comptes et journaux** : aucun numéro n'est écrit dans le code ; les valeurs livrées sont indicatives (§ 8.1.1) et se
  calent sur le plan SYSCOHADA de l'entreprise dans le menu Paramétrage :
  - *Comptes généraux* — renuméroter ou renommer un compte suffit, tout le reste suit ;
  - *Règles de comptabilisation* — le journal et les comptes de chaque écriture automatique. Quand un compte dépend
    d'une autre donnée (catégorie d'articles, compte de trésorerie, pièce d'origine), la règle l'indique et ne le porte pas ;
  - *Positions fiscales* — taux et comptes de TVA sur les achats et sur les ventes, selon le profil du tiers (RG-8.3) ;
  - la fiche d'un fournisseur ou d'un client peut porter son propre compte de tiers.
  Une opération dont le compte manque est refusée : rien n'est comptabilisé sur un compte par défaut (RG-8.2).
- **Changement de paramétrage en cours de route** : la facture d'une réception, un règlement ou une reprise de provision
  s'imputent sur le compte réellement mouvementé par la pièce d'origine, même si la règle a changé depuis.
- **Tolérance du rapprochement facture** : 2 % par ligne (paramètre) ; une quantité facturée supérieure au reçu est
  toujours mise en attente de contrôle. L'écart accepté va en charge s'il est défavorable, en produit s'il est favorable
  (règle « Écart sur facture fournisseur »).
- **Frais d'approche d'un import** : la facture du transitaire se saisit en ligne libre sur le compte d'attente.
- **Rapprochement bancaire** : une ligne n'est rapprochée seule que si la référence concorde, ou si un unique
  mouvement correspond en montant et en date ; sinon elle reste en suspens (RG-8.5).
- **Format de relevé** : un format par banque (Comptabilité → Formats de relevé bancaire), rattaché à chaque compte de
  trésorerie : séparateur, encodage, lignes d'en-tête et de pied à ignorer, colonnes, format de date, montant signé ou
  colonnes débit et crédit, séparateur décimal. Fichiers CSV ou Excel `.xlsx` ; l'ancien format `.xls` n'est pas lu.
  Les lignes sans date ou sans montant (soldes, sous-totaux) sont ignorées et comptées.
- **Planning de trésorerie** : décomptes fond de tasse, factures fournisseurs, réceptions non facturées, factures
  export et sous-contrats non facturés sont projetés automatiquement ; investissements, emprunts, crédits spots et
  impôts se saisissent en échéances.
- **Ventes locales** (non décrites par le cahier, qui ne détaille que l'export) : une facture client en FCFA porte des
  colis vendus entiers à un prix au kilogramme et des lignes libres sur un compte de produit ; la TVA collectée vient de
  la position fiscale du client. La validation de la facture sort les colis du stock et constate le coût des ventes
  (§ 8.3.1). Sont proposés les colis qualifiés par le laboratoire, libres de tout conteneur et conformes à la fiche du
  client ; il n'y a pas de contrôle à libération distinct comme à l'export. Un colis réservé par une facture n'est plus
  proposé à l'empotage et ne peut plus être déclassé ni reconditionné.
- **Avoirs** : aucun avoir n'est géré, ni pour les factures locales ni pour les factures export.
- **Documents imprimés** : leur en-tête (raison sociale, identifiants fiscaux) n'est pas encore paramétrable, et la
  facture locale n'est pas une facture normalisée.
