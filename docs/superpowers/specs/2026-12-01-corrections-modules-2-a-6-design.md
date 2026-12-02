# Corrections des modules 2 à 6 — conception

Date : 1er décembre 2026 · Branche : `erp-kode-django` · Statut : à approuver

## 1. Intention

La direction de KODE a relu les limites que j'avais signalées module par module, et demande de les lever. Elle veut un
ERP conforme au cahier des charges et aux usages des ERP du marché :
- les achats engagés passent par des commandes approuvées, et une commande validée ne se défait que sur approbation ;
- le stock et les immobilisations sont tenus selon le SYSCOHADA ;
- les écrans restent rapides quand les volumes grandissent ;
- les frais des collaborateurs sont saisis dans la devise payée, mais comptabilisés dans la devise de la société.

Les corrections demandées, dans l'ordre de la demande :

| Réf. | Module | Correction demandée |
|---|---|---|
| M2-1 | Achats | L'annulation ou la modification d'une commande validée passe par un flux d'approbation et ne s'exécute qu'après la dernière approbation. |
| M2-2 | Achats | Le choix entre inventaire permanent et intermittent concerne aussi le fond de tasse et les produits finis. |
| M2-3 | Achats | La demande d'achat se fait avec un fournisseur de demande d'achat paramétrable. |
| M3-1 | Immobilisations | Dépréciation et réévaluation. |
| M3-2 | Immobilisations | Amortissement par unités d'œuvre. |
| M3-3 | Immobilisations | Une fiche peut regrouper plusieurs factures. |
| M3-4 | Immobilisations | Inventaire physique des immobilisations et import en masse du parc existant. |
| M3-5 | Immobilisations | Annulation de la mise en service ou des dotations comptabilisées, par le même flux d'approbation que M2-1. |
| M4-1 | Production | Alléger la liste des colis (1 188 requêtes pour 22 colis). |
| M5-1 | Logistique | Seuls le DUS et la parafiscalité restent générés aux tarifs des paramètres généraux, sans commande d'achat. |
| M5-2 | Logistique | La parafiscalité, comme le DUS, est générée au compte du transitaire en charge du dossier de vente. |
| M5-3 | Logistique | Le taux du DUS est paramétrable ; il vaut aujourd'hui 1,5 % du CAF du mois. |
| M6-1 | Notes de frais | Plusieurs devises, avec une comptabilité tenue dans la devise de la société, qui se paramètre. |
| M6-2 | Notes de frais | Justificatifs joints à chaque ligne. |
| M6-3 | Notes de frais | Remboursement en plusieurs fois. |

## 2. Objectifs, hors périmètre, à éviter

**Objectifs** : les quinze corrections ci-dessus, chacune utilisable depuis les écrans, documentée dans le README,
présente dans la démonstration et couverte par des tests.

**Hors périmètre** :
- **Plafonds de dépense et indemnités kilométriques** : aucune correction n'est demandée, elles restent en l'état.
- **Changer la devise de tenue d'une comptabilité déjà commencée** : la devise se choisit à l'installation (§ 5.7) ;
  changer celle d'une société qui a déjà des écritures demanderait une conversion des livres, hors périmètre.
- **Retour fournisseur et annulation d'une facture fournisseur** : non demandés.
- **Validation des commandes** : elle garde son niveau unique (Direction) ; seuls les avenants et les annulations
  suivent le nouveau circuit.
- **Immobilisations** : pas d'amortissement dérogatoire ni d'approche par composants. Le virement de l'écart de
  réévaluation en réserves reste une décision manuelle de clôture.

**À éviter**, même si tout fonctionne techniquement :
- **Modifier une écriture déjà passée** : une annulation se fait toujours par une écriture inverse, datée dans une
  période ouverte.
- **Une demande qui agit avant la dernière approbation**, ou qu'approuve son demandeur.
- **Des comptes de stock faux sans que personne le voie**, par exemple après un changement de mode d'inventaire.
- **Un écart entre modes au contrôle de gestion** : à opérations égales, il doit afficher les mêmes coûts en
  permanent et en intermittent.
- **Perdre des données** à la mise à jour d'une base existante, ou faire échouer un des 846 tests actuels.

## 3. Contraintes

- **Socle technique** : Django 5.2, SQLite, interface en français.
  - **Écrans** : ils passent par le cadre générique de `core/crud.py` : `Ressource`, `Action`, `Lignes`, `Choix`,
    `page`, crochets `autorise`, `apres_action`, `liens`, `contexte`.
  - **Règles métier** : elles sont dans les `services.py` et lèvent `ErreurMetier`.
- **Comptabilité** :
  - les écritures passent par `comptabiliser` et `ecrire` (`core/models.py`) ;
  - les règles se paramètrent (`RegleComptable`, `SCHEMAS`) ; un nouvel événement demande une entrée dans
    `SCHEMAS`, une règle et une ligne dans les règles chargées par `initialiser` ;
  - l'analytique suit `imputer` et `deverser`. Une ligne de charge ou de produit sans axes va d'office à l'activité
    de son compte ; une liste d'axes vide (`[]`) n'impute rien.
  - aucune écriture ne peut être datée au plus tard à la date du paramètre `DATE_VERROU` (`verifier_periode`).
- **Numérotation** : les documents sont numérotés par souches (`Document`), et chaque souche nouvelle est créée par
  `initialiser`.
- **Commande `initialiser`** : elle doit rester rejouable. Avec `--demo`, elle doit montrer chaque nouveauté.
- **Rôles** existants : COLLECTE, PROD, LABO, LOG, MAG, COMPTA, DG, ADMIN, ACHATS, MAGASIN, CDG, MAINT, RESP_MAINT,
  PARC.
- **Notifications** : les tâches de l'accueil (`taches.py` de chaque module) alimentent aussi les courriels de
  « nouvelle décision à prendre ». Les cartes `SOUMISSIONS`, `DECISIONS` et `DEMANDEURS` de `core/notifications.py`
  préviennent le demandeur d'une décision.
- **Mise à jour** : une base existante doit se mettre à jour par les migrations, puis `initialiser`, sans perte.

## 4. Approches envisagées et choix

| Sujet | Approches envisagées | Retenue | Par qui |
|---|---|---|---|
| Approbation des avenants et annulations | (a) circuit d'étapes paramétrable par type de demande ; (b) Direction seule | (a) : chaque type a sa suite de rôles approbateurs, la Direction seule par défaut | la direction |
| Modification d'une commande validée | (a) avenant qui porte les nouvelles quantités et prix, appliqué à la dernière approbation ; (b) réouverture de la commande en brouillon puis nouvelle validation | (a) : l'approbateur voit ce qui change, et la commande reste valide entre-temps | la direction |
| Frais logistiques hors DUS et parafiscalité | (a) contrat par prestataire avec grille de tarifs signé par la DG, puis commande d'appel validée d'office à chaque événement ; (b) une commande à valider par événement ; (c) commandes ouvertes saisies d'avance | (a) : même principe que les contrats de la flotte (module 11) | la direction |
| Base du DUS | (a) prix de référence CAF du mois (FCFA/kg) × poids ; (b) valeur CAF du sous-contrat | (a) | la direction |
| Poids du DUS et de la parafiscalité | (a) poids déclaré à l'export, saisi avec la déclaration ; (b) quantité du sous-contrat ; (c) poids réellement chargé | (a) : une seule fois par déclaration, même après une scission | la direction |
| Devise de la société | (a) FCFA fixé une fois pour toutes ; (b) vraiment paramétrable, tout l'ERP suit la devise choisie | (b) : l'ERP doit fonctionner de bout en bout dans la devise choisie à l'installation | la direction |
| Mode d'inventaire | (a) un choix par famille de stock (achats stockés, fond de tasse, produits finis) ; (b) un seul choix global | (a) : plus souple, et (b) reste possible en réglant les trois pareil | mon choix |
| Lenteur de la liste des colis | (a) corrections du cadre (une évaluation par cellule, jointures automatiques) et préchargement de la chaîne EUDR ; (b) calcul EUDR en SQL ; (c) indicateur EUDR figé à la clôture de l'OF | (a) : ~14 requêtes mesurées, quel que soit le nombre de lignes, sans dupliquer la règle EUDR. (c) ne servirait pas aux OF ouverts et vieillirait. | mon choix |
| Cours des notes de frais en devise | (a) cours saisi sur chaque dépense, comme sur les factures export et fournisseurs ; (b) table des cours | (a) : c'est déjà l'usage de l'ERP | mon choix |

## 5. Conception

### 5.1 Socle commun : demandes soumises à un circuit d'approbation

Le circuit sert aux quatre types de demandes : `AVENANT_COMMANDE`, `ANNULATION_COMMANDE`,
`ANNULATION_MISE_EN_SERVICE` et `ANNULATION_DOTATIONS`.

**Paramétrage**
- `CircuitApprobation` (dans `core`) : un circuit par type de demande, avec un code, un libellé et ses étapes
  ordonnées (`EtapeCircuit` : rang et rôle approbateur, pris parmi les rôles).
- Écran Paramétrage → Circuits d'approbation, réservé à ADMIN.
- Par défaut, chaque circuit a une seule étape : la Direction (DG).

**La demande**
- Un mixin abstrait `DemandeApprouvable` porte :
  - `demandeur` (l'utilisateur) et un `motif` obligatoire ;
  - `statut` : BROUILLON, SOUMISE, APPROUVEE (exécutée) ou REFUSEE ;
  - `etape`, le rang de l'étape en cours ;
  - les dates de soumission et de décision, et le motif d'un refus ;
  - les rôles du circuit figés à la soumission : une demande en cours garde son circuit même si le paramétrage
    change.
- Chaque décision est tracée dans un modèle `Approbation` : demande (étiquette du modèle et identifiant), étape,
  rôle, utilisateur, date, décision et commentaire. Le journal s'affiche sur la demande.

**Services** (`core/approbations.py`)
- `soumettre`.
- `reprendre` : le demandeur remet en brouillon une demande soumise, tant qu'aucune étape n'est approuvée.
- `approuver`.
- `refuser`, avec un motif obligatoire.

**Qui peut décider**
- L'approbateur d'une étape a le rôle de cette étape. ADMIN peut se substituer à tout rôle, comme ailleurs dans l'ERP.
- Le demandeur n'approuve jamais sa propre demande.
- Une même personne n'approuve qu'une étape d'une demande donnée.

**Exécution à la dernière approbation**
- Elle appelle la méthode `executer(user)` de la demande, dans la même transaction.
- Si l'exécution échoue (`ErreurMetier`, par exemple parce que la commande a été reçue entre-temps), toute
  l'approbation est annulée. L'approbateur voit le motif, et la demande reste à son étape.

**Intégration**
- Une tâche d'accueil « Demandes à approuver » compte, pour chaque utilisateur, les demandes dont l'étape en cours
  correspond à un de ses rôles.
- Le demandeur est prévenu de chaque décision via les cartes de `core/notifications.py` : codes d'action `approuver`
  et `refuser`, et `DEMANDEURS`.
- Les nouveaux statuts reçoivent leur couleur de badge (`core/templatetags/kode.py`).

### 5.2 Module 2 — Achats et stock

#### 5.2.1 Avenant et annulation d'une commande validée (M2-1)

**Le document**
- `AvenantCommande(Document, DemandeApprouvable)` (souche AVC, « AVC-AAAA-00001 », remise à zéro annuelle).
- Il porte la commande, la nature (MODIFICATION ou ANNULATION) et le motif.
- Ses lignes `LigneAvenant` portent :
  - la ligne de commande modifiée (vide pour une ligne nouvelle) ;
  - l'article, la nouvelle quantité commandée, le nouveau prix unitaire et le centre de coûts (ligne nouvelle) ;
  - pour l'affichage, la quantité et le prix avant l'avenant, ainsi que la quantité déjà reçue.

**Création**
- Deux actions sur une commande VALIDEE, pour les rôles ACHATS et ADMIN :
  - « Préparer un avenant » (MODIFICATION) : les lignes sont pré-remplies avec les valeurs actuelles, modifiables,
    et l'on peut ajouter des lignes ;
  - « Demander l'annulation du reste » (ANNULATION) : chaque ligne est ramenée à la quantité déjà reçue, sans
    modification possible.
- Un seul avenant ouvert (BROUILLON ou SOUMISE) par commande.
- Circuits : `AVENANT_COMMANDE` et `ANNULATION_COMMANDE`.

**Contrôles**, à la soumission puis de nouveau à l'exécution :
- **Quantités** : jamais sous la quantité déjà reçue (réceptions validées).
- **Prix** : inchangé sur une ligne qui a déjà une réception validée, car la partie reçue est valorisée et rapprochée
  des factures.
- **Contenu** : un avenant de modification doit changer quelque chose, et une ligne nouvelle suit les règles d'une
  ligne de commande (famille d'achat, centre de coûts).
- **CAPEX** : si la commande porte un bon, son nouveau total doit tenir dans le disponible du bon. L'ancien total de
  la commande est libéré, et le paramètre `CAPEX_DEPASSEMENT` s'applique comme à la validation.
- **Dossier d'import** : un dossier déjà validé (frais ventilés) interdit l'avenant.
- **Commandes nées ailleurs** : une commande liée à un ordre de travail, à une affectation du parc, à un contrat de
  maintenance ou à un événement logistique (§ 5.5) ne se modifie pas par avenant. Le message renvoie au module
  d'origine.

**Exécution** (dernière approbation)
- **Lignes** : celles de la commande prennent les nouvelles quantités et les nouveaux prix, et les lignes nouvelles
  sont créées.
- **Réceptions en attente** (A_RECEVOIR) : elles sont ajustées. Pour chaque ligne, l'attendu devient la quantité
  commandée moins la quantité reçue.
  - Une quantité reçue déjà saisie mais non validée est conservée, plafonnée au nouvel attendu.
  - Une réception est créée pour une ligne qui n'en a pas : ENTREPOT pour un bien, TRAVAUX pour une prestation.
  - Les lignes dont l'attendu tombe à zéro sont supprimées, ainsi que les réceptions vides.
- **Statut** : tout est reçu → SOLDEE ; rien n'a été reçu et toutes les quantités sont nulles → **ANNULEE** (statut
  nouveau) ; sinon la commande reste VALIDEE.
- **Traçabilité** : un historique sur la commande (« Avenant AVC-… appliqué »).
- **Comptabilité** : aucune écriture, les réceptions validées ne sont pas touchées.
- **Statut ANNULEE** : il est exclu des engagements CAPEX, des quantités en commande et des tâches.
- **Modules 10 et 11** : les commandes nées de la maintenance, du parc ou d'un événement logistique sont refusées par le
  contrôle d'avenant ; ces modules n'ont donc rien à changer.

**Le bouton « Abandonner ce reliquat »** (réception en attente) contourne aujourd'hui toute approbation. Il devient
« Demander l'annulation du reliquat » : il crée un avenant d'ANNULATION pré-rempli, qui suit le circuit.
- L'annulation du reste reste possible pour une commande d'import dont le dossier est validé. Les frais d'approche
  ventilés sur la partie jamais reçue ne sont pas reventilés : l'écart sur la facture du transitaire passe par le
  contrôle de facture existant (tolérance, puis acceptation de l'écart). Le README le dit.
- Seul l'avenant de MODIFICATION reste interdit après la validation du dossier d'import.

**Bon de commande imprimable** (nouveau) : la commande s'imprime avec l'en-tête de l'entreprise (§ identité
paramétrable). L'impression montre les lignes en vigueur et la liste des avenants appliqués, avec leur date et leur
motif.

#### 5.2.2 Inventaire permanent ou intermittent par famille de stock (M2-2)

**Familles et comptes**

| Famille | Articles | Compte de stock | Compte de variation | Achats (intermittent) |
|---|---|---|---|---|
| Achats stockés | articles d'une catégorie d'articles STOCKABLE | celui de la catégorie (331, 335) | celui de la catégorie (6033) | compte de charge de la catégorie (604x, 605x), comme aujourd'hui |
| Fond de tasse | `Article.categorie` = MP | 321 | 6032 | **6021 « Achats de fond de tasse »** (nouveau) |
| Produits finis | `Article.categorie` = PF, ENCOURS ou DECLASSE | 361 | 736 | sans objet (produits fabriqués) |

**Réglage**
- Trois paramètres : `MODE_INVENTAIRE` (achats stockés, existant), `MODE_INVENTAIRE_FDT` et `MODE_INVENTAIRE_PF`,
  valant PERMANENT ou INTERMITTENT.
- L'écran des paramètres refuse toute autre valeur et n'édite plus ces trois clés directement (voir « Changer de
  mode »).
- Chaque `MouvementStock` mémorise le mode appliqué, pour qu'une écriture inverse (retour par avoir) suive le
  traitement d'origine.

**Écritures par flux**

| Flux | Permanent (aujourd'hui) | Intermittent |
|---|---|---|
| Réception de fond de tasse | 321 / 4081 (RECEPTION_FDT) | 6021 / 4081, mêmes axes analytiques |
| Prime sur fond de tasse | 321 / 4011 (PRIME_FDT) | 6021 / 4011 |
| Consommation par l'OF | 6032 / 321 (CONSO_FDT) | aucune écriture générale ; versement analytique direct qui reproduit le transfert de coût du centre STK-FDT vers l'OF |
| Entrée de produits finis (clôture de l'OF) | 361 / 736 (ENTREE_PF) | aucune écriture générale ; versement analytique direct identique |
| Sortie de produits finis (vente locale, export) | 736 / 361 (SORTIE_PF) | aucune écriture générale ; versement analytique direct identique |
| Retour par avoir | inverse de la sortie | suit le mode du mouvement d'origine |
| Achats stockés | inchangé | inchangé |

Le mouvement de stock, en quantité et en valeur, est toujours enregistré : le stock physique et sa valorisation ne
dépendent pas du mode.

**Critère d'acceptation (contrôle de gestion)** : un même scénario joué en permanent puis en intermittent donne le même
coût de revient par OF et par grade et le même compte de résultat de gestion. Seule la ligne de réconciliation
« stockés » diffère.

**Valeur de référence d'une famille** : ce que son compte de stock porterait en inventaire permanent, à une date
donnée.
- **Achats stockés et fond de tasse** : la somme des `MouvementStock.valeur` des articles de la famille à cette date.
- **Produits finis** : la même somme, limitée aux colis dont l'OF est clôturé à cette date.
  - Les colis d'un OF ouvert sont des en-cours. En permanent, le 361 ne les reçoit qu'à la clôture de l'OF
    (ENTREE_PF) : les compter avant ferait débiter deux fois le 361.
  - Les colis d'un OF d'essai suivent le même traitement qu'en permanent. Le constructeur vérifie comment ils
    entrent et sortent du 361 aujourd'hui, et la valeur de référence s'y conforme.
- Un test garantit l'invariant : en permanent, le solde du compte de stock égale la valeur de référence, et un
  aller-retour de mode le laisse égal.

**Régularisation périodique** : page « Régularisation des stocks », pour COMPTA et ADMIN.
- On choisit une date de fin de période, postérieure au verrou.
- Pour chaque famille en intermittent (et chaque catégorie, pour les achats stockés), la page compare deux montants à
  cette date :
  - la valeur de référence de la famille ;
  - le solde du compte de stock en comptabilité générale.
- Elle passe la différence entre le compte de stock et le compte de variation : journal OD, pièce
  `REG-STK-AAAA-MM`, **sans analytique** (axes `[]`), sinon les coûts seraient comptés deux fois.
- Relancée pour la même date, elle ne passe que le reliquat (zéro si tout est aligné).

**Changer de mode** : sur la même page, « Passer [famille] en inventaire [mode] au [date] ».
1. La date doit être postérieure au verrou, et au dernier mouvement de stock ou à la dernière écriture de la famille.
   Un changement ne se date donc pas dans le passé : il n'y a ni historique daté des modes ni recomptabilisation.
2. L'ERP passe l'écriture d'alignement de la famille à cette date, pour que le compte de stock égale la valeur de
   référence.
3. Il change ensuite le paramètre.

#### 5.2.3 Fournisseur de demande d'achat (M2-3)

**Paramétrage**
- Paramètre `FOURNISSEUR_DEMANDE_ACHAT` : le code du fournisseur générique. La valeur saisie doit être un fournisseur
  de frais généraux actif.
- `initialiser` crée ce fournisseur : « Fournisseur à désigner (demande d'achat) ».

**Sur la demande d'achat**
- Champ `fournisseur` obligatoire, pris parmi les fournisseurs de frais généraux.
- Il vaut par défaut le fournisseur générique et reste modifiable en brouillon. Il s'affiche sur la demande et dans
  sa liste ; la demande d'achat reste un document interne, sans impression.

**Ce que le fournisseur générique ne peut pas faire** : faire une offre, recevoir une commande, porter une facture.
Il est exclu des listes de ces documents et refusé par leurs contrôles.

**Demande approuvée avec un vrai fournisseur** : une offre est préparée pour lui, prix à saisir. Les achats peuvent
ajouter d'autres offres, et le comparatif comme le choix de l'offre restent inchangés.

**Mise à jour** : les demandes existantes prennent le fournisseur générique.

### 5.3 Module 3 — Immobilisations

#### 5.3.1 Valeurs d'une immobilisation et recalcul du plan (socle de M3-1, M3-2, M3-3, M3-5)

**Aujourd'hui**
- La valeur nette comptable vaut `valeur − amortissements antérieurs − échéances comptabilisées`. Ce calcul est fait
  en plusieurs endroits : modèle, `parc()`, `valider_sortie`, `apercu` et `arbitrage` de la maintenance.
- `generer_tableau` efface toutes les échéances, même comptabilisées.

**Désormais, les chiffres découlent des événements du bien.**

| Méthode | Calcul |
|---|---|
| `valeur_brute()` | `valeur` (acquisition) + compléments de valeur (§ 5.3.5) + Σ (écart de réévaluation − amortissements éliminés) des réévaluations validées |
| `amortissements_cumules()` | antérieurs + échéances comptabilisées − Σ amortissements éliminés par les réévaluations |
| `depreciation()` | Σ dotations − Σ reprises de dépréciation validées |
| `vnc()` | `valeur_brute() − amortissements_cumules() − depreciation()` |

Tous les calculs existants utilisent désormais ces méthodes. Les champs `cumul` et `vnc` stockés sur les échéances ne
servent plus qu'à l'affichage et sont recalculés à chaque nouveau plan.

**`replanifier(immo, date_effet)`**
- Elle garde les échéances comptabilisées et supprime les échéances PREVUE postérieures à la date d'effet.
- Elle recalcule le reste du plan à partir de la valeur nette comptable après l'événement, sur la durée restante. La
  date de fin initiale ne bouge pas.
- Le calcul passe par `plan.echeancier` avec `anterieurs` et `reprise`, qui sait déjà reprendre un plan en cours de
  vie.
- `generer_tableau` reste réservée à la mise en service.

#### 5.3.2 Dépréciation (M3-1)

**Le document** : `DepreciationImmobilisation(Document)` (souche DPI), qui porte :
- l'immobilisation (EN_SERVICE), la date et le sens (DOTATION ou REPRISE) ;
- le montant, le motif et le statut (BROUILLON → VALIDEE) ;
- l'écriture.

**Comptes**
- Les catégories et les fiches reçoivent un champ `compte_depreciation` (29x) : BATIMENTS 2931, MATERIEL 2941,
  BUREAU 2944, TRANSPORT 2945.
- Deux règles nouvelles, en journal OD :
  - DEPRECIATION_IMMOBILISATION : 6914 / 29x ;
  - REPRISE_DEPRECIATION_IMMOBILISATION : 29x / 7914.
- Les lignes 6914 et 7914 portent les mêmes axes que les dotations (centre de coûts, usine).

**Contrôles**
- Une dotation est au plus égale à la valeur nette comptable à sa date, et une reprise au plus égale au solde de
  dépréciation.
- La date doit être postérieure au verrou, et toutes les échéances antérieures doivent être comptabilisées.

**Effets de la validation**
- L'écriture est passée, puis le plan est recalculé à partir du mois suivant (`replanifier`).
- À la sortie (cession ou rebut), l'écriture solde aussi le 29x, et le résultat de cession tient compte de la
  dépréciation.

#### 5.3.3 Réévaluation (M3-1)

**Le document** : `ReevaluationImmobilisation(Document)` (souche RVI). Il porte :
- l'immobilisation (EN_SERVICE), la date et la valeur réévaluée (valeur actuelle) ;
- la référence de l'expertise ou du rapport, le statut et l'écriture ;
- deux montants calculés à la validation : les amortissements éliminés et l'écart.

**Écriture** : règle REEVALUATION_IMMOBILISATION, journal OD, sans analytique. On note A le cumul des amortissements et
V la valeur réévaluée.
1. 28x / 2x pour A : élimination des amortissements cumulés.
2. 2x / **106 « Écarts de réévaluation »** (compte nouveau) pour V − (brut − A).

Après la validation, le brut vaut V et le cumul vaut zéro.

**Contrôles**
- V doit dépasser la valeur nette comptable. Une baisse de valeur passe par une dépréciation.
- Aucun solde de dépréciation ne doit subsister : il faut d'abord le reprendre.
- La date doit être postérieure au verrou, et toutes les échéances antérieures doivent être comptabilisées.

**Plan** : il est recalculé sur V, sur la durée restante.

**À la sortie** : l'écart reste au 106. Son virement en réserves est une décision de clôture, hors périmètre.

#### 5.3.4 Amortissement par unités d'œuvre (M3-2)

**Méthode** : `UNITES` (« unités d'œuvre »), qui s'ajoute à LINEAIRE et DEGRESSIF.

**Champs de la fiche**
- Compteur suivi : un `maintenance.Compteur` d'un équipement relié au bien, en heures, tonnes, cycles ou km. Les
  véhicules passent par leur équipement de niveau VEHICULE.
- Date de départ : la mise en service pour un bien neuf, la date de reprise pour un bien repris en cours de vie
  (amortissements antérieurs).
- Relevé de départ : la valeur du compteur à la date de départ. C'est le dernier relevé à cette date ; s'il n'y en a
  pas, la fiche en demande un, qui est alors enregistré comme relevé du compteur. La mise en service est refusée sans
  relevé de départ.
- Unités prévues : celles qui restent à consommer **à partir du relevé de départ**. C'est toute la vie pour un bien
  neuf, et le reste de sa vie pour un bien repris, dont les amortissements antérieurs couvrent déjà les heures passées.

**Pas d'échéancier calculé d'avance** : le tableau prévisionnel montre ce qui est comptabilisé, la base restante, les
unités consommées sur le total, et une projection sur la moyenne des 12 derniers mois si des relevés existent.

**Dotation mensuelle** (`comptabiliser_dotations`)
- Unités du mois = valeur du compteur en fin de mois − valeur en fin de mois précédent (ou relevé de départ). La valeur
  en fin de mois est le dernier relevé à cette date.
- Dotation = valeur nette comptable en début de mois × unités du mois ÷ unités restantes, plafonnée à ce qui reste à
  amortir. Cette forme tient compte d'elle-même des dépréciations et réévaluations.
- L'échéance est créée directement comptabilisée, dans l'écriture du mois.
- Sans relevé dans le mois, il n'y a pas de dotation, et la page des dotations signale « relevé manquant ».

**Sortie** : le complément jusqu'à la date de sortie utilise les relevés jusqu'à cette date.

#### 5.3.5 Plusieurs factures sur une fiche (M3-3)

**Lien entre facture et fiche**
- `LigneFacture.immobilisation` passe d'une relation un-à-un à une clé étrangère : plusieurs lignes, de plusieurs
  factures, pour une fiche.
- Une ligne de facture immobilisable reçoit le champ facultatif « Rattacher à l'immobilisation ». On y choisit une
  fiche de la même catégorie, ni cédée ni au rebut.
- Sans rattachement, une fiche est créée comme aujourd'hui.

**À la validation de la facture**
- **Fiche à mettre en service (BROUILLON)** : sa valeur augmente de celle de la ligne, qui débite le compte d'en-cours
  comme aujourd'hui.
- **Fiche en service** : c'est un complément de valeur. La ligne débite directement le compte d'immobilisation de la
  fiche, le complément est mémorisé, et le plan est recalculé à partir de la date de la facture.

**Sur la fiche**
- Un tableau « Factures d'origine » : facture, fournisseur, ligne et valeur.
- La valeur d'une fiche née de factures reste non modifiable à la main.

#### 5.3.6 Inventaire physique (M3-4)

**Le document** : `InventaireImmobilisations(Document)` (souche INI). Il porte la date, le site (vide : tous) et le
responsable. Son statut passe de BROUILLON à EN_COURS, puis CLOTURE.

**Ses lignes**
- Une ligne par bien attendu : les biens en service du site, chargés par l'action « Préparer ».
  - Trouvé : oui, non ou à vérifier.
  - Localisation constatée.
  - État : bon, usagé ou hors service.
  - Observation.
- Des lignes « biens non répertoriés » : désignation, localisation et observation.

**Impression** : une feuille de comptage par localisation.

**Clôture**
- Les localisations modifiées sont reportées sur les fiches.
- L'état des écarts est produit : manquants, non répertoriés, hors service.
- Chaque bien manquant a un lien vers la création d'une sortie (mise au rebut). Il n'y a aucune sortie automatique :
  c'est une décision comptable.

**Rôles** : COMPTA et ADMIN agissent, CDG et DG consultent.

#### 5.3.7 Import en masse du parc existant (M3-4)

**La page** : « Importer le parc existant », pour COMPTA et ADMIN. Elle lit un fichier Excel ou CSV et propose un
modèle à télécharger avec un mode d'emploi, comme l'import du budget.

**Colonnes du modèle**
- Désignation, code catégorie, code site, localisation, n° de série et code fournisseur (facultatif).
- Date d'acquisition, valeur, date de mise en service, amortissements antérieurs et date de reprise.
- Facultatifs : méthode, durée et coefficient ; centre de coûts.
- Pour les unités d'œuvre : équipement et type de compteur, relevé de départ et unités prévues (§ 5.3.4).

**Contrôles**
- Chaque ligne est contrôlée, et les erreurs sont listées avec leur numéro de ligne.
- Le lot entier est refusé à la moindre erreur, pour éviter un parc à moitié importé.

**Biens créés**
- Les biens déjà en service sont créés EN_SERVICE, avec leur plan repris (antérieurs et date de reprise). Il n'y a
  **aucune écriture** : les soldes 2x et 28x arrivent avec la balance d'ouverture.
- Les autres biens sont créés à mettre en service.

**Annulation** : chaque import porte une référence. Il peut être supprimé tant qu'aucun de ses biens n'a de dotation
comptabilisée ni d'autre événement.

#### 5.3.8 Annulation d'une mise en service ou de dotations (M3-5)

**La demande** : `DemandeAnnulationImmobilisation(Document, DemandeApprouvable)` (souche DAI).
- **Nature DOTATIONS** : elle annule toutes les dotations comptabilisées à partir d'un mois donné, jusqu'à la
  dernière. On ne peut pas annuler un mois intermédiaire seul. Circuit `ANNULATION_DOTATIONS`.
- **Nature MISE_EN_SERVICE** : elle annule aussi toutes les dotations comptabilisées. Circuit
  `ANNULATION_MISE_EN_SERVICE`.
- Elle se crée depuis la fiche, par COMPTA ou ADMIN.

**Refusée si** le bien a une sortie validée, ou une dépréciation ou réévaluation validée postérieure au premier mois
annulé (ces opérations ne s'annulent pas).

**Exécution** (dernière approbation)
- **Dotations** :
  - une écriture d'annulation inverse chaque échéance annulée (28x / 6813, mêmes axes analytiques) ;
  - elle est datée au plus tôt : la date d'origine si la période est ouverte, sinon le lendemain du verrou ;
  - les échéances redeviennent PREVUE. Pour les unités d'œuvre, elles sont supprimées ;
  - la demande garde la référence de son écriture d'annulation.
- **Mise en service** : en plus des dotations :
  - l'écriture de mise en service est inversée, si elle existe ;
  - les échéances PREVUE sont supprimées ;
  - le bien revient à mettre en service, et ses champs redeviennent modifiables.

### 5.4 Module 4 — Allègement de la liste des colis (M4-1)

**Mesure** (base de démonstration) : 1 188 requêtes pour 22 colis.
- 1 100 viennent de la colonne EUDR : chaque ligne reparcourt toute la chaîne (OF → mélange → lots → tickets →
  apporteurs → parcelles), et **deux fois**, car `classe_cellule` puis `valeur` évaluent chacune la cellule.
- 82 viennent de clés étrangères chargées une à une.

**Corrections du cadre**, qui profitent à toutes les listes :
- **Une seule évaluation par cellule** : un tag unique calcule la valeur et la classe CSS (`liste.html`, `detail.html`).
- **`select_related` automatique** des chemins de clés étrangères des colonnes, dans les listes et dans les tableaux de
  lignes des fiches.
- **Crochet `queryset_liste`**, propre à la liste. Il vaut `queryset` par défaut, pour précharger sans toucher aux
  fiches.

**Colis**
- La liste précharge la chaîne EUDR, et les méthodes `eudr()` n'utilisent que `.all()` et les clés étrangères.
- Même préchargement pour :
  - l'empotage (468 requêtes aujourd'hui) et les colis éligibles (`colis_eligibles`) ;
  - la fiche OF (248 requêtes) et la traçabilité (86).
- `param()` est mis en cache, et le cache est invalidé à l'enregistrement d'un paramètre.

**Budget, vérifié par des tests** : la liste des colis reste sous 20 requêtes, et ce nombre ne dépend pas du nombre de
colis (22 ou 44, même nombre). L'empotage reste sous 50 requêtes et la fiche OF sous 100.

### 5.5 Module 5 — Frais logistiques

#### 5.5.1 Contrats logistiques et commandes d'appel (M5-1)

**Le contrat**
- `ContratLogistique(Document)` (souche CTL) porte le prestataire (transitaire ou transporteur), l'objet et les
  dates de début et de fin.
- Son statut passe de BROUILLON à SIGNE (action « Signer », DG ou ADMIN : la signature vaut approbation), puis CLOS.
- Ses lignes `TarifLogistique` donnent un prix unitaire en FCFA par prestation : VOYAGE_SIMPLE et VOYAGE_BITRAIN (par
  voyage), TRANSFERT_PORT et FRANCHISE (par conteneur), HORS_FRANCHISE (par conteneur et par jour) et TRANSIT (par
  conteneur).
- Un seul contrat signé par prestataire à une date donnée.
- Écran : Ventes → Contrats logistiques, pour LOG, ACHATS et ADMIN ; la DG signe.

**Articles et comptabilité**
- `initialiser` crée la catégorie de prestations « Frais logistiques export » (SERVICE, compte 6181, centre EXPORT).
- Elle crée aussi ses articles : voyage simple, voyage bi-train, transfert au port, franchise terre-plein, stockage hors
  franchise, transit par conteneur, immobilisation de camion et frais supplémentaires.
- L'imputation reste celle d'aujourd'hui : 6181, centre EXPORT, activité MISE_A_FOB, avec le grade et l'usine du
  sous-contrat, ou l'usine du voyage.

**Commandes**
- `CommandeAchat` accepte désormais un fournisseur de type TRANSITAIRE, en plus des frais généraux.
- Elle reçoit des liens vers le voyage, le sous-contrat et le contrat logistique. Ils servent aux axes analytiques et à
  la traçabilité.
- Ces commandes ne se modifient pas par avenant (§ 5.2.1).

**Événements et lignes de frais**

| Événement | Prestataire | Lignes |
|---|---|---|
| Clôture du voyage | transporteur du voyage | voyage simple ou bi-train ; immobilisation du camion si un montant est saisi |
| Transfert au port | transporteur du voyage de chaque conteneur | par conteneur : transfert, franchise, et jours au-delà de `FRANCHISE_JOURS` (paramètre conservé) |
| Départ du navire | transitaire du sous-contrat | transit par conteneur ; une ligne par frais supplémentaire |

**Trois cas selon le prix**

| Cas | Commande | Réception |
|---|---|---|
| Prestation tarifée par un contrat signé en vigueur | commande d'appel aux prix du contrat, soumise et validée d'office (approuvée par la signature, comme au module 11) | validée aussitôt, à la date de l'événement (service rendu) |
| Prestation sans contrat ou sans tarif | commande en brouillon pour les achats, prix à compléter (un prix nul est refusé à la soumission), validée par la DG | validée automatiquement à la validation, datée de l'événement si la période est ouverte, sinon de la validation |
| Montant saisi (immobilisation du camion, frais supplémentaires) | commande soumise d'office, à valider par la DG | validée automatiquement à la validation, même règle de date |

Dans tous les cas, la réception validée passe 6181 / 4081 au compte du prestataire et apparaît dans « Réceptions à
facturer ». La facture se rapproche ensuite à trois niveaux (commande, réception, facture).

**Ce qui disparaît ou reste**
- Les paramètres de tarifs n'ont plus d'effet et sont retirés : `TARIF_VOYAGE_SIMPLE`, `TARIF_VOYAGE_BITRAIN`,
  `FORFAIT_TRANSFERT_PORT`, `FORFAIT_FRANCHISE`, `STOCKAGE_HORS_FRANCHISE`, `FRAIS_TRANSIT_CONTENEUR`.
- À la mise à jour, chaque transporteur ou transitaire présent sur les voyages et sous-contrats reçoit un contrat en
  brouillon, pré-rempli avec ces anciens tarifs. La DG n'a plus qu'à le relire et le signer.
- Les « réceptions de frais logistiques » existantes restent facturables. Ce modèle ne sert plus, à l'avenir, qu'au DUS
  et à la parafiscalité.
- Les fiches du voyage et du sous-contrat montrent leurs commandes de frais, avec leur statut.
- La tâche « Commandes de frais logistiques à compléter » est destinée aux achats.

#### 5.5.2 DUS et parafiscalité (M5-2, M5-3)

**Transitaire du sous-contrat**
- Il devient obligatoire à la soumission du sous-contrat.
- Il reste modifiable jusqu'à l'expédition, ce qui permet de compléter les sous-contrats existants.

**Fournisseur des deux frais** : le transitaire du sous-contrat. Sans transitaire, la génération est refusée avec un
message clair. La parafiscalité apparaît désormais dans « Réceptions à facturer ».

**Prix de référence CAF**
- `PrixReferenceCAF` : un prix par mois, en FCFA par kg, avec une observation.
- Écran : Ventes → Prix de référence CAF, pour LOG, COMPTA et ADMIN, sur le modèle des prix APROMAC.

**Poids déclaré** : le sous-contrat reçoit le champ `poids_declare` (kg), saisi avec le numéro et la date de la
déclaration d'exportation. Les trois champs sont obligatoires pour générer le DUS ou la parafiscalité.

**Parafiscalité** = `PARAFISCALITE_KG` × poids déclaré.

**Calcul du DUS**
- Droits = `TAUX_DUS` % × prix CAF du mois de la déclaration × poids déclaré (kg).
- Le libellé du paramètre devient « Taux du DUS (% du prix de référence CAF du mois) ».
- Si le prix du mois manque, la génération est refusée avec le message « Saisissez le prix de référence CAF de
  <mois> ».
- La TS douane, les agios trésor et la gestion crédit restent calculés comme aujourd'hui.

**Une seule fois par déclaration d'exportation** : au plus un DUS et une parafiscalité par numéro de déclaration, tous
sous-contrats confondus. La scission recopie la déclaration et son poids ; le sous-contrat issu de la scission ne
peut donc pas les générer une seconde fois, et le poids déclaré couvre déjà tout le chargement déclaré.

**Transaction** : `generer_dus` et `generer_parafiscalite` deviennent atomiques.

### 5.6 Module 6 — Notes de frais

#### 5.6.1 Devise de la société et dépenses en devises (M6-1)

**Devise de la société** : celle du § 5.7.

**Sur chaque dépense**
- `devise` (par défaut celle de la société), `montant_devise` et `taux_change` (unités de la devise de la société pour
  une unité de la devise de la dépense).
- Le cours est obligatoire hors devise de la société ; il vaut 1 sinon.
- `montant`, dans la devise de la société, est calculé et arrondi : au franc en XOF, au centime sinon.

**TVA** : elle n'est récupérable que sur une dépense dans la devise de la société. Hors de cette devise, elle vaut zéro
et n'est pas saisissable.

**Comptabilisation et remboursement** : inchangés, sur `montant`. Le collaborateur est remboursé dans la devise de la
société.

**Affichage** : le tableau des dépenses montre le montant en devise, le cours et le montant converti.

#### 5.6.2 Justificatifs par ligne (M6-2)

**Pièces jointes de ligne (cadre)**
- Les tableaux de lignes (`Lignes`) acceptent `pieces=True`.
- Le formulaire de ligne propose alors un fichier « Justificatif », ce qui demande que les vues de ligne lisent
  `request.FILES` et que le formulaire soit en multipart.
- Le fichier devient une `PieceJointe` de la ligne.
- Le tableau affiche un lien vers chaque pièce.
- `piece_telecharger` autorise les pièces d'une ligne dont l'écran parent l'autorise.

**Contrôle à la soumission**
- `NDF_PIECES_OBLIGATOIRES` compte les pièces de la note et celles de ses lignes.
- Le paramètre nouveau `NDF_JUSTIFICATIF_PAR_LIGNE` (NON par défaut) exige, à OUI, au moins une pièce par dépense.

#### 5.6.3 Remboursement en plusieurs fois (M6-3)

**Lignes du remboursement**
- `LigneRemboursement` (remboursement, note, montant) remplace le lien unique `NoteFrais.remboursement`.
- Le total du remboursement est la somme de ses lignes.

**Ce qui reste dû**
- Remboursé d'une note = somme des lignes de ses remboursements payés.
- Reste à rembourser = total − remboursé.
- La note passe REMBOURSEE quand le reste est nul ; sinon elle reste COMPTABILISEE, et la fiche affiche « Reste à
  rembourser ».

**Préparer un remboursement**
- Il propose les notes du collaborateur qui ont un reste, hors notes de mission, avec ce reste comme montant.
- Le comptable peut baisser un montant (remboursement partiel) ou retirer une note.
- Un montant ne dépasse jamais le reste.

**Valider un remboursement**
- Une écriture par ligne : 4286 / trésorerie, pièce = numéro de la note.
- Le lettrage se fait quand la note est entièrement payée, puis un seul mouvement de trésorerie est passé pour le
  total.

**Ce qui raisonne sur le reste à rembourser**, au lieu du total :
- le planning de trésorerie et la tâche « Notes de frais à rembourser » ;
- le compte du collaborateur et la page « Remboursements à effectuer ».

**Notes de mission** : inchangées. Le décompte de la mission les solde.

**Mise à jour** : chaque lien existant devient une ligne, pour le total de la note.

### 5.7 Devise de tenue de la comptabilité, paramétrable dans tout l'ERP (M6-1)

**Intention** : la direction veut que la devise de tenue se choisisse, et que tout l'ERP la suive : trésorerie,
planning, factures, paie, documents. Aujourd'hui, le FCFA est écrit en dur partout :
- 43 codes « XOF » et 173 mentions « FCFA » dans le code, et 42 dans les gabarits ;
- 34 arrondis au franc ;
- 21 usages des champs `montant_fcfa` et `contre_valeur`.

**Référentiel des devises**
- Modèle `Devise` (dans `core`). Il porte :
  - le code ISO, le libellé et le symbole d'affichage (« FCFA » pour XOF) ;
  - le nombre de décimales : 0 pour XOF, XAF et JPY, 2 pour les autres ;
  - les noms en toutes lettres : unité au singulier et au pluriel, sous-unité, et « de » ou « d' » après un million.
- `initialiser` charge les devises courantes : XOF, XAF, EUR, USD, GBP, CHF, CAD, JPY, CNY, GHS, NGN, MAD, ZAR. La
  liste se complète dans le paramétrage.
- Les champs `devise` existants (factures, commandes, offres, trésorerie, tiers…) restent des codes, mais sont
  contrôlés contre ce référentiel.

**Devise de la société**
- `Societe.devise` : la devise de tenue, XOF par défaut, sur l'écran « Identité de l'entreprise ».
- Elle se choisit librement tant que la comptabilité n'a aucune écriture. Ensuite, elle est verrouillée, avec le
  message : « La comptabilité est tenue en <devise> depuis <date> : la devise de tenue ne se change plus. »
- C'est la règle des ERP du marché : changer de devise après coup mélangerait deux devises dans les mêmes comptes.

**Fonctions du socle** (`core`)
- `devise_societe()` : la devise de tenue.
- `arrondi(montant)` : l'arrondi à ses décimales.
- `est_locale(code)` : vrai si le code est la devise de tenue.
- `en_devise_societe(montant, cours)` : la conversion, arrondie.
- `en_lettres` lit les noms de la devise dans le référentiel.

**Balayage de l'ERP**, application par application, pour les onze applications. La paie, le contrôle de gestion, le
socle et la comptabilité sont les plus touchés.
- **Codes en dur** : chaque test ou défaut « XOF » devient la devise de la société. C'est le cas notamment des :
  - défauts des comptes de trésorerie et `contre_valeur` ;
  - factures clients locales (`FactureClient.devise`) ;
  - contrôles de trésorerie des règlements, des notes de frais, des missions et de la paie ;
  - position de change et planning ;
  - trésorerie glissante.
- **Arrondis** : chaque arrondi au franc devient l'arrondi de la devise de la société.
- **Champs `montant_fcfa`** : ils gardent leur nom en base, pour éviter une migration lourde de données. Leur libellé
  devient « Contre-valeur (devise de la société) », et leur sens « montant converti dans la devise de tenue ».
- **Libellés** : les libellés de champs, d'aide et de paramètres qui disent « FCFA » deviennent neutres, par
  exemple « (devise de la société) » ou « par kg ».
- **Affichage** : les gabarits et les messages affichent le symbole de la devise de la société, via le processeur de
  contexte `core.contexte.societe`.
- **Montants de paramétrage** (barèmes de paie, prix APROMAC, prix CAF, TS douane, tarifs, seuils) : ils sont exprimés
  dans la devise de tenue. Changer celle-ci à l'installation demande donc de saisir des barèmes adaptés. Le README le
  dit.
- **FNE** : la plateforme de la DGI travaille en FCFA. Si la devise de tenue n'est pas XOF, la transmission est
  refusée avec un message clair, et la facture se certifie à la main.

**Critère d'acceptation** : une société installée en EUR fonctionne de bout en bout. Un jeu de tests dédié joue les
parcours suivants dans cette devise, sans aucune trace de FCFA ni d'arrondi au franc dans les écritures, les montants
et les documents :
- trésorerie et règlements ;
- facture export en USD avec écart de change ;
- facture fournisseur ;
- note de frais en XOF ;
- bulletin de paie ;
- planning de trésorerie ;
- impression d'une facture avec le montant en lettres.

## 6. Mise à jour, paramétrage initial et démonstration

**Migrations, sans perte**
- **Champs et modèles nouveaux.**
- **Fournisseur générique** : il est affecté aux demandes d'achat existantes.
- **Dépenses** : elles reçoivent devise = XOF, montant en devise = montant et cours = 1.
- **Remboursements** : leurs liens deviennent des lignes.
- **`LigneFacture.immobilisation`** : elle passe d'un-à-un à clé étrangère, sans perte.
- **Mouvements de stock existants** : ils prennent le mode PERMANENT, et la valeur du paramètre `MODE_INVENTAIRE` pour
  les achats stockés.
- **Devise** : la société prend XOF, déjà utilisé par toutes ses écritures. Le référentiel des devises est chargé, et
  les codes déjà présents dans la base y sont ajoutés s'ils manquent.

**Ce que crée `initialiser`**
- **Comptes** : 6021, 2931, 2941, 2944, 2945, 6914, 7914 et 106.
- **Règles** : DEPRECIATION_IMMOBILISATION, REPRISE_DEPRECIATION_IMMOBILISATION, REEVALUATION_IMMOBILISATION, ACHAT_FDT
  (réception en intermittent) et REGULARISATION_STOCK.
- **Souches** : AVC, DPI, RVI, INI, DAI et CTL.
- **Circuits d'approbation** : les quatre circuits par défaut (Direction).
- **Fournisseur générique** et **catégorie « Frais logistiques export »** avec ses articles.
- **Paramètres** : `MODE_INVENTAIRE_FDT`, `MODE_INVENTAIRE_PF`, `FOURNISSEUR_DEMANDE_ACHAT` et
  `NDF_JUSTIFICATIF_PAR_LIGNE`.

**Démonstration** (`--demo`)
- **Achats** : un avenant de commande appliqué et une demande d'annulation en attente d'approbation.
- **Logistique** : un contrat signé pour le transporteur et pour le transitaire de démonstration, des prix CAF pour les
  derniers mois et un DUS calculé sur le prix CAF.
- **Immobilisations** :
  - une dépréciation et une réévaluation ;
  - le séchoir 1 amorti en unités d'œuvre sur son compteur d'heures ;
  - une fiche regroupant deux factures ;
  - une campagne d'inventaire ;
  - un fichier d'exemple pour l'import.
- **Notes de frais** : une note avec une dépense en euros, des justificatifs sur les lignes et un remboursement en deux
  fois.
- **Inventaire** : la démonstration reste en permanent. Les tests couvrent l'intermittent.

## 7. Vérification attendue

- **Tests** :
  - développement piloté par les tests pour chaque correction ;
  - les 846 tests actuels restent verts ;
  - le budget de requêtes du § 5.4 est vérifié par des tests ;
  - le scénario permanent / intermittent du § 5.2.2 a son test ;
  - une société tenue en EUR passe les parcours du § 5.7.
- **Robustesse** : campagne de mutations sur le code nouveau, parcours de tous les écrans avec tous les profils, et
  rejeu des tests des corrections à huit dates et heures.
- **Mise à jour** : depuis la base actuelle (commit 67f4265), migrations puis `initialiser`, sans perte ni anomalie.
- **Livraison** :
  - captures des écrans nouveaux ;
  - README mis à jour : limites levées, nouveautés et limites restantes ;
  - poussée sur `erp-kode-django` et archive.

## 8. Laissé au constructeur

- Noms exacts des champs, libellés et mise en page des écrans, dans le style des écrans existants.
- Découpage en commits et ordre de réalisation.
- Codes exacts des nouveaux événements comptables.
- Technique de préchargement EUDR, pourvu que les budgets de requêtes soient tenus.
- Répartition du code entre modules, pourvu que le circuit d'approbation reste un socle commun dans `core`.
