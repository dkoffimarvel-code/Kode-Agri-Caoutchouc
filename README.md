# ERP KODE — filière caoutchouc naturel (fond de tasse)

Application web de gestion issue du cahier des charges « ERP KODE ». Sont couverts à ce jour, de la pesée du
planteur au conteneur embarqué et à sa traduction comptable :

| Domaine | Contenu |
|---|---|
| Données de référence | Tiers (planteurs, coopératives, clients, transitaires), parcelles géolocalisées, articles, entrepôts, souches de numérotation, centres de gestion, paramètres |
| Module 1 — Planteurs et coopératives | Import des tickets de pesée (CSV / Excel), commandes, réceptions par lot, prix Apromac mensuel, avances et récupérations, primes, retenues, décomptes, ordres de paiement, lettrage, encours et risque crédit, traçabilité EUDR |
| Module 2 — Achats et stock | Articles et catégories de frais généraux, centres de coûts, demandes d'achat, appels d'offres avec tableau comparatif, commandes, réceptions partielles et bons de réception de travaux, dossiers d'import avec ventilation des frais d'approche, transferts, bons de sortie magasin, inventaires, pièces jointes, inventaire permanent ou intermittent |
| Module 4 — Production et qualité | OF de mélange, de production et d'essai, paniers, colis sérialisés de 1 260 kg, consommation au DRC de référence et magasin « Écart DRC », laboratoire et classement TSR10 / TSR20 / OFFSPECS, déclassement, reconditionnement, clôture et coût de revient, contrôles qualité |
| Module 5 — Logistique et vente | Contrats Spot / Long terme, sous-contrats, ordres de voyage et conteneurs, empotage, contrôle à libération, bon d'expédition, transfert au port, départ navire, DUS et parafiscalité, facture export, clôture documentaire |
| Module 8 — Comptabilité et finance | Écritures automatiques dont le journal et les comptes se paramètrent tous (règles de comptabilisation, positions fiscales, compte de tiers par fiche), compte d'attente « biens reçus non facturés », facture fournisseur sur réception avec rapprochement à trois niveaux, factures clients de vente locale avec TVA collectée, règlements et encaissements avec écarts de change, comptes de caisse et de banque, rapprochement bancaire avec un format de relevé par banque, planning de trésorerie mensuel et hebdomadaire, position de change, régularisations avec extourne automatique, abonnements, charges à répartir, provisions, verrou de période, balance générale, grand livre, balance âgée clients |
| Module 9 — Contrôle de gestion | Journal analytique alimenté par tous les modules (activité, grade, campagne, site, zone de collecte), routine d'import et réconciliation avec la comptabilité générale, correction des affectations, unités d'œuvre et répartition mensuelle des charges indirectes par compte général, cascade du coût de revient FOB et du coût complet, compte de résultat de gestion (mois, cumul, budget, exercice précédent), reporting des coûts par grade, site et zone, coûts standards et écarts, budget en deux couches (maquette depuis les réalisés, import Excel, validation en deux temps, verrouillage, révisions), suivi budget / réalisé avec écarts sur quantité et sur prix, bons à budgétiser CAPEX, indicateurs clés et alertes, tableau de trésorerie glissant sur treize semaines, business plan et scénarios |

Restent à développer : modules 3, 6, 7, 10 et 11. Dans le module 8, les immobilisations (§ 8.4) et les notes de frais
(§ 8.5.2) attendent les modules 3 et 6 ; dans le module 9, les notes de frais, la paie, la maintenance et le parc
automobile alimenteront le journal analytique à leur arrivée, par le même mécanisme que les modules existants.

## Démarrage

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py initialiser --demo
python manage.py runserver
```

Puis ouvrir http://localhost:8000. Comptes de démonstration (mot de passe `kode2026`) : `admin`, `collecte`,
`production`, `labo`, `logistique`, `magasin`, `compta`, `dg`, `achats`, `magasinier`, `controle`. Des fichiers d'essai
sont créés dans `exemples/` : `pesees_a_importer.csv` (pont-bascule), `releve_bancaire.csv` et
`releve_bancaire_debit_credit.csv` (le même relevé dans deux formats de banque, pour le rapprochement bancaire),
`budget_a_importer.xlsx` (le budget de l'exercice au format d'import).

Pour le contrôle de gestion, le jeu de démonstration contient deux exercices d'historique (repris par un compte
d'attente, sans toucher aux comptes de tiers ni à la banque), un camion dont le dernier mois reste à répartir, un
budget validé et sa révision en préparation, un bon CAPEX et un business plan. L'ordre de fabrication du mois en cours
n'est pas clôturé : sa production n'est valorisée, et n'entre dans les coûts au kilo, qu'à sa clôture.

Sans `--demo`, seule la base de paramétrage est créée (souches, articles, comptes, grille des grades…).
En production : définir `KODE_SECRET_KEY`, `KODE_DEBUG=0`, `KODE_HOSTS` et les variables `KODE_DB_*` (PostgreSQL).

### Mettre à jour une base existante

```bash
python manage.py migrate
python manage.py initialiser
```

`initialiser` (sans `--demo`) ajoute le paramétrage manquant — nouvelles règles de comptabilisation, positions
fiscales, formats de relevé, centres de stock, indicateurs — sans toucher à ce qui existe déjà. Les deux commandes
sont nécessaires après une mise à jour : sans la seconde, les opérations dont la règle manque sont refusées avec un
message qui le dit.

À l'arrivée du module 9, les comptes reçoivent leur nature et leur activité par défaut, et l'ancien journal analytique
du module 2 est conservé. Lancer ensuite, une fois, **Contrôle de gestion → Clôture de gestion → Importer les écritures
comptables** : les charges et produits déjà comptabilisés entrent dans le journal analytique (par activité, sans les
axes croisés ni les quantités, qui n'existaient pas) et les anciennes lignes du module 2 retrouvent leur centre de coûts.

```bash
python manage.py test
```

## Organisation du code

- `core/` — socle : numérotation, tiers, stock, comptabilité, et `crud.py`, le cadre générique des écrans.
- `planteurs/`, `achats/`, `production/`, `ventes/`, `compta/`, `gestion/` — un dossier par module : `models.py` (données),
  `services.py` (règles de gestion, référencées par leur numéro RG-x.y), `ecrans.py` (écrans), `views.py` (pages spécifiques).
- Le journal analytique vit dans le socle : `core.models.ecrire` impute chaque ligne de charge ou de produit au moment
  où elle est comptabilisée ; un module précise ses axes (centre, grade, site, zone, quantité) sur la ligne elle-même.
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

### Module 9 — Contrôle de gestion

- **Journal analytique** : chaque ligne de charge ou de produit de la comptabilité générale y est imputée au moment où
  elle est écrite, avec le détail de l'opération (compte, pièce, article, quantité, coût unitaire, hors taxes et TTC)
  et son numéro de séquence comptable. Montant = débit − crédit : une charge est positive, un produit négatif.
- **Activité d'une écriture** : celle du centre de coûts s'il est principal, sinon celle du compte général
  (Paramétrage → Comptes généraux ; à défaut, frais administratifs). Le compte de résultat de gestion ajoute aux cinq
  activités du cahier deux rubriques de produits : chiffre d'affaires et variation du stock de produits finis.
- **Trois types de centres de coûts** : *principal* (porte une activité), *charge indirecte* (véhicule, groupe
  électrogène… : sans activité tant qu'elle n'est pas répartie) et *centre de stock* (achats stockés, fond de tasse,
  produits finis : ce qui est acheté ou produit y attend d'être consommé ou vendu).
- **Campagne** : rattachée par la date de l'écriture. **Zone de collecte** : portée par la fiche de l'apporteur et par
  les centres de collecte ; elle suit les achats, pas la consommation, un lot mêlant les apports de plusieurs zones.
- **Transferts de stock** : entre deux sites, ils déplacent le stock d'un site à l'autre dans le journal analytique,
  sans écriture comptable.
- **Résultat de gestion et résultat comptable** : ils diffèrent des charges en attente (indirectes non encore
  réparties, achats stockés non consommés en inventaire intermittent) ; l'écran de clôture de gestion le détaille.
- **Répartition** : les clés du mois sont les pourcentages des unités d'œuvre saisies ; chaque compte général de la
  charge indirecte est réparti séparément, à la fin du mois. La routine se relance à volonté ; corriger une charge
  déjà répartie relance sa répartition. Une charge indirecte se répartit sur des centres principaux, pas en cascade.
- **Correction d'affectation** : directement sur l'écriture analytique (centre, activité, site, zone, grade, campagne,
  tout ou partie du montant), ou sur le bon de sortie magasin validé, qui la propage. Chaque correction est tracée.
  Les notes de frais suivront la même voie avec le module 6.
- **Cascade des coûts** : matière et usinage sont rapportés aux kilos produits (coûts conjoints : même coût au kilo
  pour tous les grades) ; mise à FOB, frais de vente et frais administratifs aux kilos vendus (une charge portant un
  grade lui est propre, les autres se partagent au prorata des kilos vendus). La production n'entre dans ces calculs
  qu'à la clôture de l'ordre de fabrication, qui la valorise.
- **Budget** : il se construit sur les centres principaux, les comptes de charges et de produits et, pour les
  investissements, les comptes d'immobilisations (classe 2). Les montants se saisissent en positif. La maquette reprend
  les réalisés analytiques après répartition, par centre × compte × activité × grade × site × zone × mois.
  Le modèle d'import Excel porte une ligne par clé et douze colonnes mensuelles ; quantité annuelle et prix unitaire
  sont facultatifs. Doublons de clé : fusionnés ou rejetés selon le paramètre « Import des budgets ».
- **Circuit de validation** : préparation → consolidé et soumis → validé en comité de direction → validé (conseil
  d'administration) et verrouillé. Le dernier budget validé de l'exercice, hors simulation, fait référence pour le suivi.
- **Écarts budgétaires** : écart sur quantité valorisé au prix budgété, écart sur prix appliqué à la quantité réelle,
  pour les comptes et grades budgétés en quantité ; le seuil d'alerte (2 % par défaut) se règle sur l'indicateur
  « Écart budgétaire global ».
- **CAPEX** : un bon à budgétiser par investissement du budget validé. Une commande d'achat rattachée à un bon approuvé
  l'engage, sa réception est immobilisée au compte du bon (hors charges), sa facture en fait le réalisé. Une commande
  qui dépasse le disponible est bloquée, ou seulement signalée, selon le paramètre « CAPEX ».
- **Coûts standards** : un jeu par campagne (prix du fond de tasse, rendement, usinage, mise à FOB, frais de vente,
  structure). L'écart matière se décompose en prix d'achat et en rendement, par période et par ordre de fabrication.
- **Trésorerie glissante** : le réalisé vient des mouvements de trésorerie, classés par nature ; le prévisionnel reprend
  les échéances du planning de trésorerie du module 8. La couverture rapporte la trésorerie nette au décaissement
  quotidien moyen des 90 derniers jours.
- **Business plan** : le cours de vente agit sur les prix et, à hauteur d'un taux d'indexation, sur le prix du fond de
  tasse ; les charges fixes d'usinage font varier le coût de revient au kilo avec le tonnage.
- **Limites connues** : pas de graphiques (tableaux uniquement) ; les alertes s'affichent à l'accueil et sur le tableau
  de bord, sans envoi de courriel ; le flux de trésorerie prévisionnel du budget est une approche simplifiée (produits −
  charges − investissements) ; le business plan ne détaille pas le financement au-delà du besoin de campagne saisi.
- **Numérotation** : un document antidaté sur une période précédente reprend la suite de sa période (exemple : une
  écriture de décembre passée après l'extourne du 1ᵉʳ janvier), sans jamais réutiliser un numéro.
