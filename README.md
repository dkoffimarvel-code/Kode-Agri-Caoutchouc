# ERP KODE — filière caoutchouc naturel (fond de tasse)

Application web de gestion issue du cahier des charges « ERP KODE ». Sont couverts à ce jour, de la pesée du
planteur au conteneur embarqué et à sa traduction comptable :

| Domaine | Contenu |
|---|---|
| Données de référence | Tiers (planteurs, coopératives, clients, transitaires), parcelles géolocalisées, articles, entrepôts, souches de numérotation, centres de gestion, paramètres |
| Module 1 — Planteurs et coopératives | Import des tickets de pesée (CSV / Excel), commandes, réceptions par lot, prix Apromac mensuel, avances et récupérations, primes, retenues, décomptes, ordres de paiement, lettrage, encours et risque crédit, traçabilité EUDR |
| Module 2 — Achats et stock | Articles et catégories de frais généraux, centres de coûts, demandes d'achat, appels d'offres avec tableau comparatif, commandes, réceptions partielles et bons de réception de travaux, dossiers d'import avec ventilation des frais d'approche, transferts, bons de sortie magasin, inventaires, pièces jointes, inventaire permanent ou intermittent |
| Module 3 — Immobilisations | Catégories portant les règles par défaut (méthode, durée, comptes, compte analytique), fiche créée à la main ou par une ligne de facture fournisseur marquée immobilisable, immobilisations en cours, tableau d'amortissement linéaire ou dégressif sur toute la durée d'utilité, reprise d'un parc existant, comptabilisation mensuelle des dotations avec leur rattachement analytique, cession et mise au rebut (valeur nette comptable, plus ou moins-value, facture de cession), vue d'ensemble du parc et indicateurs |
| Module 4 — Production et qualité | OF de mélange, de production et d'essai, paniers, colis sérialisés de 1 260 kg, consommation au DRC de référence et magasin « Écart DRC », laboratoire et classement TSR10 / TSR20 / OFFSPECS, déclassement, reconditionnement, clôture et coût de revient, contrôles qualité |
| Module 5 — Logistique et vente | Contrats Spot / Long terme, sous-contrats, ordres de voyage et conteneurs, empotage, contrôle à libération, bon d'expédition, transfert au port, départ navire, DUS et parafiscalité, facture export, clôture documentaire |
| Module 6 — Notes de frais | Fiches des collaborateurs avec leur hiérarchie, catégories de dépenses rattachées à un compte de charge, saisie de la note et de ses justificatifs, soumission, approbation par le responsable hiérarchique, refus motivé, comptabilisation de la charge, de la TVA récupérable et de la dette envers le salarié, imputation analytique par centre de coûts, zone ou campagne, correction d'imputation propagée, remboursement groupé par collaborateur, confidentialité des données RH |
| Module 8 — Comptabilité et finance | Écritures automatiques dont le journal et les comptes se paramètrent tous (règles de comptabilisation, positions fiscales, compte de tiers par fiche), compte d'attente « biens reçus non facturés », facture fournisseur sur réception avec rapprochement à trois niveaux, factures clients de vente locale avec TVA collectée, règlements et encaissements avec écarts de change, comptes de caisse et de banque, rapprochement bancaire avec un format de relevé par banque, planning de trésorerie mensuel et hebdomadaire, position de change, régularisations avec extourne automatique, abonnements, charges à répartir, provisions, verrou de période, balance générale, grand livre, balance âgée clients |
| Module 9 — Contrôle de gestion | Journal analytique alimenté par tous les modules (activité, grade, campagne, site, zone de collecte), routine d'import et réconciliation avec la comptabilité générale, correction des affectations, unités d'œuvre et répartition mensuelle des charges indirectes par compte général, cascade du coût de revient FOB et du coût complet, compte de résultat de gestion (mois, cumul, budget, exercice précédent), reporting des coûts par grade, site et zone, coûts standards et écarts, budget en deux couches (maquette depuis les réalisés, import Excel, validation en deux temps, verrouillage, révisions), suivi budget / réalisé avec écarts sur quantité et sur prix, bons à budgétiser CAPEX, indicateurs clés et alertes, tableau de trésorerie glissant sur treize semaines, business plan et scénarios |

Restent à développer : modules 7, 10 et 11. Dans le module 9, la paie, la maintenance et le parc automobile
alimenteront le journal analytique à leur arrivée, par le même mécanisme que les modules existants.

## Démarrage

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py initialiser --demo
python manage.py runserver
```

Puis ouvrir http://localhost:8000. Comptes de démonstration (mot de passe `kode2026`) : `admin`, `collecte`,
`production`, `labo`, `logistique`, `magasin`, `compta`, `dg`, `achats`, `magasinier`, `controle`, `rh`. Des fichiers d'essai
sont créés dans `exemples/` : `pesees_a_importer.csv` (pont-bascule), `releve_bancaire.csv` et
`releve_bancaire_debit_credit.csv` (le même relevé dans deux formats de banque, pour le rapprochement bancaire),
`budget_a_importer.xlsx` (le budget de l'exercice au format d'import).

Pour le contrôle de gestion, le jeu de démonstration contient deux exercices d'historique (repris par un compte
d'attente, sans toucher aux comptes de tiers ni à la banque), un camion dont le dernier mois reste à répartir, un
budget validé et sa révision en préparation, un bon CAPEX et un business plan. L'ordre de fabrication du mois en cours
n'est pas clôturé : sa production n'est valorisée, et n'entre dans les coûts au kilo, qu'à sa clôture.

Pour les immobilisations, il contient un parc de huit biens repris en cours de vie ou mis en service récemment (dont
un groupe électrogène en dégressif et un camion rattaché à une charge indirecte), leurs dotations comptabilisées mois
par mois sauf celles du mois dernier, un investissement commandé sur le bon CAPEX, reçu et facturé, dont la fiche
attend sa mise en service, et la cession d'un vieux chariot à valider.

Pour les notes de frais, cinq collaborateurs sont rattachés à leur responsable (la direction, `collecte`, `logistique`
et `compta` ont une fiche ; un chauffeur n'a pas de compte et le service RH, `rh`, saisit pour lui), avec six notes : une
remboursée, une comptabilisée à rembourser, une approuvée à comptabiliser, une soumise à approuver par la direction, un
brouillon et une note refusée à corriger.

Sans `--demo`, seule la base de paramétrage est créée (souches, articles, comptes, grille des grades…).
En production : définir `KODE_SECRET_KEY`, `KODE_DEBUG=0`, `KODE_HOSTS` et les variables `KODE_DB_*` (PostgreSQL).

### Mettre à jour une base existante

```bash
python manage.py migrate
python manage.py initialiser
```

`initialiser` (sans `--demo`) ajoute le paramétrage manquant — nouvelles règles de comptabilisation, positions
fiscales, formats de relevé, centres de stock, indicateurs, catégories d'immobilisations et de frais — sans toucher à
ce qui existe déjà. Les deux commandes sont nécessaires après une mise à jour : sans la seconde, les opérations dont
la règle manque sont refusées avec un message qui le dit.

À l'arrivée du module 9, les comptes reçoivent leur nature et leur activité par défaut, et l'ancien journal analytique
du module 2 est conservé. Lancer ensuite, une fois, **Contrôle de gestion → Clôture de gestion → Importer les écritures
comptables** : les charges et produits déjà comptabilisés entrent dans le journal analytique (par activité, sans les
axes croisés ni les quantités, qui n'existaient pas) et les anciennes lignes du module 2 retrouvent leur centre de coûts.

À l'arrivée du module 3, `initialiser` crée quatre catégories d'immobilisations, leurs comptes et les cinq règles de
comptabilisation du domaine, à adapter au plan de comptes de l'entreprise avant la première mise en service. Les
réceptions d'investissement déjà validées sur un bon CAPEX et pas encore facturées sont reprises : leur facture
proposera la catégorie et créera la fiche. Les immobilisations déjà au bilan se saisissent une à une, avec leurs
amortissements antérieurs et la date de reprise.

À l'arrivée du module 6, `initialiser` crée cinq catégories de frais, leurs comptes et les deux règles de
comptabilisation du domaine. Créez ensuite les fiches des collaborateurs (Notes de frais → Collaborateurs) avec leur
compte utilisateur et leur responsable hiérarchique. Cet écran est réservé au service RH : rattachez ses utilisateurs
au centre de gestion « RH », ou donnez-leur le droit « Accès données RH » dans l'administration des utilisateurs
(`/admin`).

```bash
python manage.py test
```

## Organisation du code

- `core/` — socle : numérotation, tiers, stock, comptabilité, et `crud.py`, le cadre générique des écrans.
- `planteurs/`, `achats/`, `immobilisations/`, `production/`, `ventes/`, `frais/`, `compta/`, `gestion/` — un dossier
  par module : `models.py` (données), `services.py` (règles de gestion, référencées par leur numéro RG-x.y),
  `ecrans.py` (écrans), `views.py` (pages spécifiques).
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
  export et sous-contrats non facturés sont projetés automatiquement, de même que les investissements reçus ou
  facturés et les cessions à encaisser (module 3) et les notes de frais dues au personnel (module 6) ; emprunts,
  crédits spots, impôts et investissements seulement projetés se saisissent en échéances.
- **Ventes locales** (non décrites par le cahier, qui ne détaille que l'export) : une facture client en FCFA porte des
  colis vendus entiers à un prix au kilogramme et des lignes libres sur un compte de produit ; la TVA collectée vient de
  la position fiscale du client. La validation de la facture sort les colis du stock et constate le coût des ventes
  (§ 8.3.1). Sont proposés les colis qualifiés par le laboratoire, libres de tout conteneur et conformes à la fiche du
  client ; il n'y a pas de contrôle à libération distinct comme à l'export. Un colis réservé par une facture n'est plus
  proposé à l'empotage et ne peut plus être déclassé ni reconditionné.
- **Avoirs** : aucun avoir n'est géré, ni pour les factures locales ni pour les factures export.
- **Documents imprimés** : leur en-tête (raison sociale, identifiants fiscaux) n'est pas encore paramétrable, et la
  facture locale n'est pas une facture normalisée.

### Module 3 — Immobilisations

- **Règles héritées** : la fiche reprend la méthode, la durée, les comptes et le compte analytique de sa catégorie ;
  ils restent modifiables jusqu'à la mise en service. Ensuite la valeur, les dates et les règles sont figées : seul le
  rattachement (compte analytique, site, emplacement) évolue, par une action tracée qui vaut pour les dotations à venir.
  Modifier une catégorie ne change pas les fiches déjà en service.
- **Tableau d'amortissement** : une échéance par mois, datée du dernier jour du mois, au franc près et sans perte
  d'arrondi (la dernière solde les centimes d'une valeur convertie d'une devise). Il se valide à la mise en service
  (écran 3.2), qui le fige ; avant, la fiche montre le tableau prévu.
  - *Linéaire* : au prorata des jours depuis la mise en service, sur une année de 360 jours (mois de 30 jours).
  - *Dégressif* : par exercice civil, taux linéaire × coefficient appliqué à la valeur nette (1,5 jusqu'à 4 ans, 2 pour
    5 ou 6 ans, 2,5 au-delà ; modifiable sur la catégorie ou la fiche) ; le mois de mise en service compte en entier
    et le linéaire sur les années restantes prend le relais dès qu'il est plus fort. Un seul plan est tenu : l'écart entre
    amortissement fiscal et amortissement économique (amortissement dérogatoire) n'est pas géré.
- **Reprise du parc existant** : la fiche créée à la main porte ses amortissements antérieurs et la date de reprise ;
  le reste s'amortit sur la durée d'utilité qui reste à courir. Elle ne génère aucune écriture d'acquisition : le bien
  est réputé déjà à l'actif (bilan d'ouverture ou apport comptabilisé par ailleurs).
- **Création depuis une facture fournisseur** (§ 8.4.1) : une ligne est immobilisable quand elle porte une catégorie.
  C'est une ligne libre — elle débite alors le compte d'immobilisation de la catégorie, ou son compte d'immobilisation
  en cours — ou la réception d'une commande passée sur un bon CAPEX, déjà entrée à l'actif à la réception : l'écart de
  prix avec la commande et les frais d'approche font partie du coût d'acquisition. Une ligne reçue en charge ou en stock
  ne s'immobilise pas après coup, et une réception d'investissement ne se facture pas sans sa catégorie (proposée
  d'office quand une seule catégorie utilise son compte). Chaque ligne crée une fiche, quelle que soit sa quantité ; la
  valeur de la fiche est celle que la facture a portée à l'actif et ne se ressaisit pas. La TVA de ces lignes va au
  compte de TVA récupérable sur immobilisations de la position fiscale, et la facture entière est due au compte des
  fournisseurs d'investissements dès qu'elle porte une ligne immobilisable. Si la catégorie désactive la création
  automatique, la ligne entre à l'actif sans fiche.
- **Immobilisation en cours** : acquise sur le compte d'en-cours de sa catégorie, elle passe au compte d'immobilisation
  en service à sa mise en service, par une écriture de transfert.
- **Dotations** (§ 3.4, § 8.4.2) : l'écran « Dotations aux amortissements » montre ce qui est à comptabiliser, génère
  en un clic la pièce du mois — une ligne de débit et une de crédit par immobilisation — et affiche le contrôle
  d'équilibre. La routine n'est pas planifiée : tant qu'un mois écoulé n'est pas passé, la page d'accueil le rappelle
  au comptable, et une alerte au contrôle de gestion et à la direction. Une échéance en retard est comptabilisée à sa
  propre date, ou sur le mois de la routine si sa période est verrouillée ; un mois à venir ne se comptabilise pas
  d'avance. La pièce garde le rattachement analytique du jour où elle a été passée.
- **Rattachement analytique** : la dotation va au compte analytique de la fiche — un centre principal l'intègre au coût
  de revient de son activité, une charge indirecte (un véhicule) la fait répartir avec le reste de la charge — et au
  site de la fiche. Sans compte analytique, elle suit l'activité par défaut du compte de dotation.
- **Sorties** (§ 3.3) : cession ou mise au rebut. La validation comptabilise la dotation complémentaire jusqu'au jour
  de la sortie (les jours courus du mois ; un mois déjà comptabilisé reste acquis), solde l'immobilisation et ses
  amortissements, porte la valeur nette comptable en charge et facture le prix de cession à l'acquéreur, avec la TVA
  de sa position fiscale, par une facture client que l'on encaisse aussitôt ou plus tard. La plus ou moins-value est
  la différence entre le produit de cession et la valeur nette : elle ne fait pas l'objet d'une écriture distincte.
  Une sortie ne se date pas dans le futur.
- **Trésorerie** : le paiement d'une facture d'investissement et l'encaissement d'une cession sont classés en flux
  d'investissement, hors charges fournisseurs et hors ventes locales.
- **Limites connues** : pas de dépréciation ni de réévaluation, pas d'amortissement par unités d'œuvre, pas de
  regroupement de plusieurs factures dans une même fiche, pas d'inventaire physique des immobilisations ni d'import en
  masse du parc existant. Une mise en service ou une dotation comptabilisée ne s'annule pas depuis le module.

### Module 6 — Notes de frais

- **Collaborateur** : un tiers de type « salarié », numéroté par la souche des matricules (`MAT-0001`), qui porte le
  compte utilisateur du collaborateur, son responsable hiérarchique et ses coordonnées de remboursement. Le dossier
  complet du salarié (contrat, poste, affectation) viendra avec le module 7 et s'appuiera sur cette fiche.
- **Confidentialité RH** (§ 0.3) : la fiche relève d'office du centre de gestion « RH ». Les fiches et toutes les notes
  ne sont visibles que des utilisateurs rattachés à ce centre, de ceux qui ont le droit « Accès données RH » et de
  l'administration ; la vue transverse sur toutes les entités n'y suffit pas. Les autres ne voient que ce qui les
  concerne : le collaborateur ses notes, un responsable celles de sa ligne hiérarchique une fois soumises, la
  comptabilité les notes à partir de leur approbation, le contrôle de gestion les notes comptabilisées. Les salariés ne
  sont jamais proposés comme tiers dans les autres écrans. La dette envers chaque salarié reste nominative en
  comptabilité (grand livre auxiliaire, § 8.5).
- **Saisie** : la note regroupe des dépenses ; chacune a une catégorie, qui donne son compte de charge, un montant payé
  toutes taxes comprises et la référence de son justificatif. Le collaborateur saisit ses propres notes ; le service RH,
  l'administration et la comptabilité saisissent pour un collaborateur sans accès à l'ERP. Les justificatifs se joignent
  à la note (au moins un pour la soumettre ; le nombre exigé est un paramètre général).
- **TVA récupérable** : elle dépend de la catégorie (livrée récupérable pour l'hébergement et les fournitures, non
  récupérable pour le carburant, la restauration et le transport — à adapter). Elle se calcule « en dedans » au taux de
  TVA sur les achats de la position fiscale locale par défaut, ou se saisit telle que lue sur le justificatif.
- **Imputation analytique** (§ 6.2) : centre de coûts, zone de collecte et campagne se choisissent sur la note et valent
  pour toutes ses dépenses, sauf exception sur une ligne. Sans centre de coûts, la dépense suit l'activité de son compte
  de charge ; sur une charge indirecte (un véhicule), elle attend la répartition du mois.
- **Circuit** (§ 6.1) : la note soumise est approuvée par le responsable hiérarchique du collaborateur ou, à défaut, par
  celui qui se trouve au-dessus de lui. Quand aucun responsable n'a de compte actif, la direction approuve. Personne
  n'approuve sa propre note. Le refus est motivé : par la hiérarchie avant l'approbation, par la comptabilité ensuite ;
  le collaborateur reprend alors sa note en brouillon, comme il peut retirer une note soumise pas encore approuvée.
- **Comptabilisation** (§ 8.5.2) : par la comptabilité, à la date de la note ou à une date comptable choisie. La pièce
  porte une ligne de charge par dépense, la TVA récupérable au compte de TVA déductible de la position fiscale locale
  et la dette au compte « Personnel — notes de frais à payer » de la règle, ou au compte propre à la fiche du
  collaborateur. Avant de comptabiliser, la comptabilité peut requalifier une dépense (catégorie, TVA).
- **Correction d'imputation** (§ 9.1.3) : sur la dépense, dès l'approbation ; si la note est comptabilisée, la
  correction se propage au journal analytique. Le compte de charge, lui, ne change plus après la comptabilisation.
- **Remboursement** : un paiement par collaborateur, pour une ou plusieurs de ses notes comptabilisées, par caisse,
  banque ou mobile money en FCFA. Il solde et lettre la dette de chaque note, et ne crée qu'un mouvement de trésorerie,
  comme sur le relevé bancaire. Les notes dues figurent au planning de trésorerie, à la nature « Personnel ». La fiche
  du collaborateur tient son compte : ce qui lui reste dû et ses écritures, lettrées une fois payées (§ 8.5).
- **Limites connues** : dépenses en FCFA seulement ; pas d'avance sur frais ni d'ordre de mission (module 7) ; pas de
  plafond par catégorie ni d'indemnité kilométrique ; les justificatifs sont joints à la note, pas à chaque ligne ; une
  note se rembourse en entier ; pas de notification par courriel (les notes à traiter s'affichent à l'accueil) ; une
  note comptabilisée ne s'annule pas depuis le module.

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
  tout ou partie du montant), ou sur la pièce d'origine, qui la propage : le bon de sortie magasin validé, la dépense
  d'une note de frais comptabilisée. Chaque correction est tracée.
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
  l'engage, sa réception est immobilisée au compte du bon (hors charges), sa facture en fait le réalisé et crée la
  fiche d'immobilisation (module 3), que le bon liste. Une commande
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
