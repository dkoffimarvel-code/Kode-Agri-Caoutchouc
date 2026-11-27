# ERP KODE — filière caoutchouc naturel (fond de tasse)

Application web de gestion issue du cahier des charges « ERP KODE ». Cette première tranche couvre le
scénario A du cahier — de la pesée du planteur au conteneur embarqué :

| Domaine | Contenu |
|---|---|
| Données de référence | Tiers (planteurs, coopératives, clients, transitaires), parcelles géolocalisées, articles, entrepôts, souches de numérotation, centres de gestion, paramètres |
| Module 1 — Planteurs et coopératives | Import des tickets de pesée (CSV / Excel), commandes, réceptions par lot, prix Apromac mensuel, avances et récupérations, primes, retenues, décomptes, ordres de paiement, lettrage, encours et risque crédit, traçabilité EUDR |
| Module 4 — Production et qualité | OF de mélange, de production et d'essai, paniers, colis sérialisés de 1 260 kg, consommation au DRC de référence et magasin « Écart DRC », laboratoire et classement TSR10 / TSR20 / OFFSPECS, déclassement, reconditionnement, clôture et coût de revient, contrôles qualité |
| Module 5 — Logistique et vente | Contrats Spot / Long terme, sous-contrats, ordres de voyage et conteneurs, empotage, contrôle à libération, bon d'expédition, transfert au port, départ navire, DUS et parafiscalité, facture export, clôture documentaire |
| Comptabilité (partiel) | Écritures générées automatiquement d'après des règles paramétrables, compte courant apporteur |

Restent à développer : modules 2, 3, 6, 7, 9, 10, 11 et le reste du module 8.

## Démarrage

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py initialiser --demo
python manage.py runserver
```

Puis ouvrir http://localhost:8000. Comptes de démonstration (mot de passe `kode2026`) : `admin`, `collecte`,
`production`, `labo`, `logistique`, `magasin`, `compta`, `dg`. Un fichier de pesées prêt à importer est
créé dans `exemples/pesees_a_importer.csv`.

Sans `--demo`, seule la base de paramétrage est créée (souches, articles, comptes, grille des grades…).
En production : définir `KODE_SECRET_KEY`, `KODE_DEBUG=0`, `KODE_HOSTS` et les variables `KODE_DB_*` (PostgreSQL).

```bash
python manage.py test
```

## Organisation du code

- `core/` — socle : numérotation, tiers, stock, comptabilité, et `crud.py`, le cadre générique des écrans.
- `planteurs/`, `production/`, `ventes/` — un dossier par module : `models.py` (données),
  `services.py` (règles de gestion, référencées par leur numéro RG-x.y), `ecrans.py` (écrans), `views.py` (pages spécifiques).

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
