# ERP KODE — filière caoutchouc naturel (fond de tasse)

Application web de gestion issue du cahier des charges « ERP KODE ». Sont couverts à ce jour, de la pesée du
planteur au conteneur embarqué et à sa traduction comptable :

| Domaine | Contenu |
|---|---|
| Données de référence | Tiers (planteurs, coopératives, clients, transitaires), parcelles géolocalisées, articles, entrepôts, souches de numérotation, centres de gestion, paramètres |
| Module 1 — Planteurs et coopératives | Import des tickets de pesée (CSV / Excel), commandes, réceptions par lot, prix Apromac mensuel, avances et récupérations, primes, retenues, décomptes, ordres de paiement, lettrage, encours et risque crédit, traçabilité EUDR |
| Module 2 — Achats et stock | Articles et catégories de frais généraux, centres de coûts, demandes d'achat avec leur fournisseur (le fournisseur générique par défaut), appels d'offres avec tableau comparatif, commandes, avenants et annulation d'une commande validée par une demande approuvée selon son circuit, réceptions partielles et bons de réception de travaux, dossiers d'import avec ventilation des frais d'approche, transferts, bons de sortie magasin, inventaires, pièces jointes, inventaire permanent ou intermittent par famille (achats stockés, fond de tasse, produits finis) et régularisation des stocks |
| Module 3 — Immobilisations | Catégories portant les règles par défaut (méthode, durée, comptes, compte analytique), fiche créée à la main ou par une ligne de facture fournisseur marquée immobilisable, immobilisations en cours, tableau d'amortissement linéaire ou dégressif sur toute la durée d'utilité, reprise d'un parc existant, comptabilisation mensuelle des dotations avec leur rattachement analytique, cession et mise au rebut (valeur nette comptable, plus ou moins-value, facture de cession), dépréciation et réévaluation, amortissement par unités d'œuvre sur le compteur d'une machine, fiche regroupant plusieurs factures, inventaire physique avec état des écarts, import en masse du parc existant, annulation d'une mise en service ou de dotations par demande approuvée, vue d'ensemble du parc et indicateurs |
| Module 4 — Production et qualité | OF de mélange, de production et d'essai, paniers, colis sérialisés de 1 260 kg, consommation au DRC de référence et magasin « Écart DRC », laboratoire et classement TSR10 / TSR20 / OFFSPECS, déclassement, reconditionnement, clôture et coût de revient, contrôles qualité |
| Module 5 — Logistique et vente | Contrats Spot / Long terme, sous-contrats, ordres de voyage et conteneurs, empotage, contrôle à libération, bon d'expédition, transfert au port, départ navire, contrats logistiques signés par la direction et commandes d'appel aux transporteurs et aux transitaires, DUS sur le prix de référence CAF du mois et parafiscalité au compte du transitaire, facture export, clôture documentaire |
| Module 6 — Notes de frais | Fiches des collaborateurs avec leur hiérarchie, catégories de dépenses rattachées à un compte de charge, saisie de la note, de ses dépenses, en devises au besoin (cours et contre-valeur dans la devise de la société), et de ses justificatifs, joints à la note ou à chaque dépense, soumission, approbation par le responsable hiérarchique, refus motivé, comptabilisation de la charge, de la TVA récupérable et de la dette envers le salarié, imputation analytique par centre de coûts, zone ou campagne, correction d'imputation propagée, remboursement groupé par collaborateur, en une ou plusieurs fois, confidentialité des données RH |
| Module 7 — Ressources humaines | Fiche employé et contrats de travail avec avenants (poste, site, compte analytique, horaire théorique, rémunération, période d'essai), pointage dans KODE, à une borne en mode kiosque ou reçu d'un logiciel de pointage par une interface (API), feuilles de pointage rapprochées de l'horaire théorique (retards, départs anticipés, heures supplémentaires, oublis), arbitrage des anomalies, contrôle puis validation avant la paie, types de congé, de permission et d'absence paramétrables, acquisition mensuelle et soldes de congés, demandes avec leur circuit de validation (responsable hiérarchique puis service RH), barème de maintien du salaire en maladie, calendrier des jours fériés, calendrier de présence, registre des absences, espace personnel du collaborateur ; **paie** : rubriques de gain, de retenue et de charge patronale dont le calcul (montant fixe, pourcentage d'une base plafonnée, formule) vit dans des versions datées, structures de paie au mois et à l'heure, cotisations CNPS et barème de l'ITS paramétrables, éléments individuels et acomptes, paie du mois calculée par le service RH, soumise puis validée par la direction, comptabilisée avec son imputation analytique et payée, bulletin imprimable, journal de paie, déclarations sociales et fiscale, masse salariale ; **missions** : ordre de mission, barème des indemnités, approbation hiérarchique, avance, décompte au retour avec les notes de frais rattachées, régularisation par la trésorerie ou par la paie, suivi des avances et coût des missions ; **recrutement** : demande de personnel et son circuit d'approbation, ouverture du poste, pipeline des candidatures par étapes paramétrables avec évaluations partagées, proposition et décision d'embauche bornée par la période d'essai de la catégorie, création de la fiche employé et du contrat sans ressaisie, suivi de la prise de fonction (déclaration CNPS, visite médicale, certificat d'aptitude) ; **formation et carrière** : plan de formation, sessions, séances et présences, résultats et mise à jour des compétences, référentiel et matrice des compétences, entretiens de carrière et leur calendrier, contributions et financements du FDFP |
| Module 8 — Comptabilité et finance | Écritures automatiques dont le journal et les comptes se paramètrent tous (règles de comptabilisation, positions fiscales, compte de tiers par fiche), compte d'attente « biens reçus non facturés », facture fournisseur sur réception avec rapprochement à trois niveaux, factures clients de vente locale avec TVA collectée, factures d'avoir sur les ventes locales et export (retour de colis, réclamation, annulation, remboursement ou imputation), facture normalisée électronique (FNE) certifiée par la plateforme de la DGI, règlements et encaissements avec écarts de change, comptes de caisse et de banque, rapprochement bancaire avec un format de relevé par banque, planning de trésorerie mensuel et hebdomadaire, position de change, régularisations avec extourne automatique, abonnements, charges à répartir, provisions, verrou de période, balance générale, grand livre, balance âgée clients |
| Module 9 — Contrôle de gestion | Journal analytique alimenté par tous les modules (activité, grade, campagne, site, zone de collecte), routine d'import et réconciliation avec la comptabilité générale, correction des affectations, unités d'œuvre et répartition mensuelle des charges indirectes par compte général, cascade du coût de revient FOB et du coût complet, compte de résultat de gestion (mois, cumul, budget, exercice précédent), reporting des coûts par grade, site et zone, coûts standards et écarts, budget en deux couches (maquette depuis les réalisés, import Excel, validation en deux temps, verrouillage, révisions), suivi budget / réalisé avec écarts sur quantité et sur prix, bons à budgétiser CAPEX, indicateurs clés et alertes, tableau de trésorerie glissant sur treize semaines, business plan et scénarios |
| Module 10 — Maintenance des engins et des machines | Parc d'équipements en arborescence (site, atelier, ligne, machine, sous-ensemble) rattaché aux postes de charge de la production et aux immobilisations, compteurs et relevés, cinq types de maintenance paramétrables, plans préventifs à date ou sur compteur qui génèrent leurs ordres de travail, demandes d'intervention qualifiées par le responsable maintenance (traitement en urgence d'un équipement critique à l'arrêt), ordre de travail planifié (technicien, pièces réservées, arrêt négocié avec la production), exécuté (temps passés, pièces sorties du magasin, cause et remède) puis clôturé, demande d'achat et attente de pièce, coûts par équipement, atelier, site et période, disponibilité, MTBF, MTTR et part du préventif, causes récurrentes, plan de charge, pièces critiques et réapprovisionnement, arbitrage réparer ou remplacer ; **sous-traitance** : contrats de maintenance (périmètre, durée, coût forfaitaire ou à l'intervention, visites périodiques) signés par la direction, ordre de travail confié à un prestataire par l'un des trois circuits d'achat (demande pré-remplie au tarif du contrat convertie en commande à son approbation, appel d'offres sans contrat, commande de la visite contractuelle qui crée l'OT), clôture de l'OT qui vaut réception de la prestation, facture rapprochée de la commande et bloquée au-delà de la tolérance jusqu'à la validation du responsable maintenance, forfait facturé par période avec les OT pour justificatifs, suivi des factures et coût de sous-traitance par équipement |
| Module 11 — Parc automobile | Fiche véhicule ou engin (identité, catégorie d'usage, compteur kilométrique ou heures-moteur, capacité, conducteur titulaire et son historique, immobilisation, centre de coûts), documents réglementaires paramétrables avec échéances, alertes et conformité, entretien sur compteur par les plans et les ordres de travail du module 10 (déclenchés à l'approche du seuil), pleins de carburant à la cuve (sortie de stock), à la carte, au bon ou en espèces, consommation aux 100 km ou à l'heure et dérives, relevés des cartes carburant importés, rapprochés des pleins puis facturés, imputation par véhicule et par zone de collecte, coût de revient au kilomètre ou à l'heure par véhicule et par catégorie, affectations des conducteurs et des véhicules aux missions (un seul engagement à la fois, véhicule conforme et en service), kilomètres imputés au centre bénéficiaire, ordre de mission transmis au module RH et paie, incidents et sinistres, planning des affectations, véhicules confiés à un garage et tournées confiées à un transporteur (demande d'achat approuvée d'office et appel d'offres, ou commande d'appel d'un contrat-cadre ; clôture valant réception ; écart de facture signalé à l'acheteur) |

Les onze modules du cahier des charges sont développés ; leurs limites connues sont décrites plus bas, module par module.
S'y ajoutent des fonctions transverses : les tâches de l'accueil filtrées par rôle, les notifications par courriel,
l'identité de l'entreprise sur les documents imprimés, les factures d'avoir sur les ventes locales et export, la
facture normalisée électronique (FNE), certifiée par la plateforme de la DGI, les circuits d'approbation paramétrables
(avenants et annulations de commandes, annulations d'immobilisations) et la devise de tenue de la comptabilité, choisie
à l'installation. Les quinze corrections des modules 2 à 6 sont récapitulées en fin de document, avec les limites
qu'elles lèvent et celles qui restent.
L'interface — barre du haut, menu latéral, onglets, liste et fiche de chaque écran — se présente à la manière
d'Axelor : voir « Interface ».
Dans le module 9, la paie, les missions, les pièces consommées, les prestations reçues par la maintenance et le parc
automobile, le carburant et les kilomètres des véhicules alimentent le journal analytique.

## Démarrage

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py initialiser --demo
python manage.py runserver
```

Puis ouvrir http://localhost:8000. Comptes de démonstration (mot de passe `kode2026`) : `admin`, `collecte`,
`production`, `labo`, `logistique`, `magasin`, `compta`, `dg`, `achats`, `magasinier`, `controle`, `rh`, `maintenance`,
`technicien`, `parc`, et `borne`, le compte d'une borne de pointage, qui n'ouvre que la borne. Des fichiers d'essai
sont créés dans `exemples/` : `pesees_a_importer.csv` (pont-bascule), `releve_bancaire.csv` et
`releve_bancaire_debit_credit.csv` (le même relevé dans deux formats de banque, pour le rapprochement bancaire),
`budget_a_importer.xlsx` (le budget de l'exercice au format d'import) et `parc_a_importer.xlsx` (trois biens d'un parc
existant à reprendre, au format de l'import des immobilisations, dont un amorti en unités d'œuvre).

Pour le contrôle de gestion, le jeu de démonstration contient deux exercices d'historique (repris par un compte
d'attente, sans toucher aux comptes de tiers ni à la banque), un camion dont le dernier mois reste à répartir, un
budget validé et sa révision en préparation, un bon CAPEX et un business plan. L'ordre de fabrication du mois en cours
n'est pas clôturé : sa production n'est valorisée, et n'entre dans les coûts au kilo, qu'à sa clôture.

Pour les immobilisations, il contient un parc de neuf biens repris en cours de vie ou mis en service récemment (dont
un groupe électrogène en dégressif, un camion rattaché à une charge indirecte, le séchoir 1 amorti sur les heures de
son compteur — août dernier, oublié par le relevé, n'est pas doté — et un pont-bascule réunissant deux factures,
l'équipement puis son installation), leurs dotations comptabilisées mois par mois sauf celles du mois dernier, la
dépréciation de la presse à balles et la réévaluation du magasin de produits finis à la fin du mois d'avant, un
inventaire physique clôturé avec ses écarts (un bien manquant, un non répertorié, un hors service), un investissement
commandé sur le bon CAPEX, reçu et facturé, dont la fiche attend sa mise en service, et la cession d'un vieux chariot à
valider.

Pour les notes de frais, cinq collaborateurs sont rattachés à leur responsable (la direction, `collecte`, `logistique`
et `compta` ont une fiche ; un chauffeur n'a pas de compte et le service RH, `rh`, saisit pour lui), avec six notes : une
remboursée ; une comptabilisée, remboursée en partie, dont le reste est en préparation et dont chaque dépense porte son
reçu ; une approuvée à comptabiliser ; une soumise à approuver par la direction ; un brouillon et une note refusée à
corriger.

Pour les ressources humaines, le jeu compte neuf salariés avec leur contrat et leur responsable. `production` est le
chef d'atelier, Koffi Brou ; ses deux opérateurs n'ont pas de compte et pointent à la borne (connectez-vous avec
`borne`, puis matricule `MAT-0008` ou badge `B-0101` et code `1234` pour Adjoua Kouadio ; badge `B-0102` et code `5678`
pour Lassina Ouattara). Le mois dernier est entièrement pointé : la feuille d'Adjoua, qui a pris quatorze jours de
congé, est validée ; celle de Koffi est contrôlée et attend le service RH ; celle de Lassina garde un oubli de sortie
et un badge en double à arbitrer. Côté congés : une demande de `logistique` attend la validation de `rh`, une
permission saisie pour le chauffeur attend `collecte`, un congé de `collecte` a été refusé, `production` a un brouillon.
Toutes ces dates sont calculées par rapport au jour de l'initialisation.

Pour la paie, la paie d'il y a deux mois est payée (neuf bulletins) ; celle du mois dernier est en préparation au
service RH : sept bulletins sont calculés, ceux de Koffi et de Lassina attendent la validation de leur feuille de
pointage. Elle reprend un acompte versé au chauffeur et le trop-perçu d'une mission écourtée de `logistique` ; un
acompte reste à verser. Côté missions : une tournée de collecte est clôturée (avance, note de frais rattachée,
complément versé), une autre est terminée et attend son décompte par `compta`, l'avance d'une mission de `rh` reste à
verser, la demande saisie pour le chauffeur attend l'accord de `collecte`. Les montants du barème des missions sont
des exemples.

Pour le recrutement, `compta` a fait remplacer l'assistant comptable parti : Christelle Yapo a pris ses fonctions le
1er du mois, sa déclaration CNPS est faite mais sa visite médicale reste à passer ; `production` cherche un opérateur
de séchoir — cinq candidatures, dont une proposition en attente de l'embauche ; la création de deux postes d'agent de
pesée, demandée par `collecte`, attend la direction (`dg`). Pour la formation, la session « Sécurité incendie » du mois
dernier est validée (une participante acquise, un résultat en attente), une conduite défensive est programmée ;
l'entretien de carrière de la responsable de la collecte est réalisé, deux premiers entretiens à six mois sont échus.

Pour la maintenance, le parc de l'usine 1 compte deux lignes (séchage et pressage, granulation) et un groupe
électrogène, rattachés aux postes de charge et aux immobilisations ; `maintenance` est le responsable maintenance,
`technicien` un technicien. Le mois dernier : le graissage du séchoir 1 et une panne de son brûleur ; ce matin, le
ventilateur du séchoir réparé avec deux roulements sortis du magasin. En cours : la presse à balles fuit et est à
l'arrêt, le joint de porte du brûleur attend sa pièce (demande d'achat émise), la pose d'un détecteur de métaux sur le
shredder est à clôturer, une panne de la crêpeuse 3 signalée par `production` est à qualifier. Le relevé du groupe
électrogène a franchi le seuil de sa vidange ; deux plans à date ont généré leur ordre de travail, dont le graissage du
séchoir, planifié avec son arrêt négocié. Côté prestataires : Thermo Services CI entretient la ligne de séchage sous un
contrat à l'intervention signé par `dg` — sa visite trimestrielle est à commander par `achats`, et la vanne gaz du séchoir 2,
remplacée sous contrat et clôturée ce matin, a une facture 10 % au-dessus du tarif qui attend le responsable maintenance ;
Énergie Services entretient le groupe électrogène au forfait mensuel (facture du mois dernier comptabilisée, dépannage du
démarreur pour justificatif, vidange à venir confiée au prestataire) ; le rebobinage du moteur de la presse attend
l'appel d'offres des achats.

Pour le parc automobile, `parc` est la gestionnaire de flotte. Quatre véhicules : le camion de collecte 4521 JK 01 (sa
vidange est arrivée à échéance et son ordre de travail attend l'atelier, son dernier plein est en dérive, sa visite
technique est à renouveler), le camion 5120 KL 01 (en panne depuis hier, pris en urgence par l'atelier), le 4×4 de
liaison 2210 GH 01 (visite technique échue : non conforme) et le chariot élévateur CHAR-02 (vérification des engins de
levage à renouveler). Deux mois de pleins à la cuve de l'usine et à la carte Petro Ivoire ; le relevé de la carte du
mois dernier est rapproché et facturé, celui du mois en cours porte un plein du 4×4 qui n'a pas été saisi. Le premier
camion a fait deux tournées de collecte : celle d'avant-hier attend son ordre de mission, celle d'hier (un accrochage
déclaré) a transmis le sien au service RH. Le chariot est en mission ; demain, le camion part à Adiaké et le 4×4 au
port — mais sa visite échue bloquera le départ. Sous le contrat-cadre du Garage Moderne de Treichville, le second camion
est en réparation et la facture du 4×4, au-delà du tarif, est bloquée et signalée à l'acheteur (`achats`). La tournée de
Bonoua, faute du second camion, est confiée à un transporteur : deux offres sont en concurrence.

Pour les corrections transverses, l'identité de l'entreprise est remplie de valeurs fictives (à remplacer), chaque
compte de démonstration a une adresse en `@kode.local`, la facture locale validée porte un avoir de 25 kg pour un écart
de poids, et la FNE est en mode manuel : la facture et son avoir attendent leur certification.

Sans `--demo`, seule la base de paramétrage est créée (souches, articles, comptes, grille des grades…).

En production, définir dans l'environnement du serveur :

- `KODE_SECRET_KEY`, `KODE_DEBUG=0`, `KODE_HOSTS` et les variables `KODE_DB_*` (PostgreSQL) ;
- `KODE_URL` : l'adresse de l'ERP vue des utilisateurs, vers laquelle pointent les liens des courriels ;
- le serveur d'envoi des courriels : `KODE_EMAIL_HOST`, `KODE_EMAIL_PORT` (587 par défaut), `KODE_EMAIL_USER`,
  `KODE_EMAIL_PASSWORD`, `KODE_EMAIL_TLS` (1 par défaut) ou `KODE_EMAIL_SSL=1` (port 465), `KODE_EMAIL_FROM`
  (l'expéditeur). Sans serveur, les courriels sont préparés et journalisés mais s'affichent seulement dans la console ;
- `KODE_FNE_API_KEY` : la clé API de votre espace FNE (onglet « Paramétrage »), qui n'est jamais saisie dans la base.

Puis planifier ces deux commandes, par exemple toutes les cinq minutes (cron sous Linux, planificateur de tâches sous
Windows) :

```bash
python manage.py notifier
python manage.py certifier_fne
```

La première envoie les courriels (décisions à prendre, alertes, récapitulatif quotidien) ; la seconde retransmet à la
FNE ce qui attend sa certification (après une panne de la plateforme, par exemple).

### Devise de tenue de la comptabilité

La comptabilité est tenue en francs CFA (XOF) par défaut. Une autre devise se choisit à l'installation, avant la
première écriture : après `initialiser` (et `python manage.py createsuperuser` pour un premier compte, hors
démonstration), ouvrez Paramétrage → Identité de l'entreprise et choisissez la « Devise de tenue de la comptabilité ».

- **Tout l'ERP la suit** : écritures et arrondis (au franc en XOF, au centime en euros), caisse, banque et mobile
  money, règlements, planning de trésorerie et position de change, factures et leur montant en lettres, paie, notes de
  frais, missions, contrôle de gestion, immobilisations, maintenance, parc et documents imprimés. Les montants en devise
  (factures export, commandes et dépenses en devises) gardent leur devise et leur cours, en unités de la devise de tenue
  pour une unité de la devise étrangère ; leur « Contre-valeur (devise de la société) » est l'ancien montant en FCFA.
  Aucun cours n'est proposé d'office sur un sous-contrat : dans une société en francs CFA (XOF ou XAF), l'euro prend
  sa parité fixe (655,957) ; toute autre devise étrangère se saisit avant la soumission, et la facture export la
  réclame.
- **Choisie avant tout document, puis verrouillée** : la devise se change tant que la comptabilité n'a aucune écriture
  et qu'aucun document (commande, offre, facture, contrat de vente, dépense, business plan…) n'est saisi. Un document
  déjà saisi, quelle que soit sa devise, garde des cours et des montants évalués dans l'ancienne : le changement est
  alors refusé, documents comptés (« Des documents sont déjà saisis : Commandes d'achat (2)… »), jusqu'à leur
  suppression. Les comptes de trésorerie et les tiers de l'ancienne devise suivent la nouvelle (le compte bancaire
  créé par l'installation garde son code, `BQ-XOF`, qui se renomme sur sa fiche) ; le message de l'écran et
  l'historique les nomment, si bien qu'un aller-retour se voit : de retour en XOF après un essai en USD, le compte en
  dollars `BQ-USD` figure parmi ceux qui ont suivi, et se remet en USD sur sa fiche. Dès la première écriture, le
  champ se fige et son aide le dit : « La comptabilité est tenue en EUR depuis 05/01/2026 : la devise de tenue ne se
  change plus. » Changer de devise après coup mélangerait deux devises dans les mêmes comptes ; les décimales de la
  devise de tenue se figent au même moment.
- **Référentiel des devises** (Paramétrage → Devises, pour l'administration et la comptabilité) : treize devises
  courantes sont livrées — XOF, XAF, EUR, USD, GBP, CHF, CAD, JPY, CNY, GHS, NGN, MAD et ZAR —, chacune avec son
  symbole, ses décimales (0 pour XOF, XAF et JPY, 2 pour les autres) et ses noms en toutes lettres, qu'emploient les
  montants en lettres. Une autre s'ajoute à l'écran ; son code ISO, en trois majuscules, se saisit à la création et ne
  se change plus. Tous les champs « Devise » (tiers, comptes de trésorerie, commandes, offres, factures, dépenses…) se
  choisissent dans ce référentiel ; un code qui n'y est pas est refusé.
- **Démonstration dans une autre devise** : la devise se choisit avant `initialiser --demo`, qui crée des écritures.
  Les cours de la démonstration sont convertis, mais ses montants restent ceux de la version en francs CFA (le fond de
  tasse à 340 le kilo) : elle montre l'ERP dans la devise, pas des ordres de grandeur réalistes. Par exemple, en euros,
  sur une base neuve :

```bash
python manage.py migrate
python manage.py shell -c "from core.models import Societe; s = Societe.courante(); s.devise_id = 'EUR'; s.save()"
python manage.py initialiser --demo
```

**Limites connues de la devise de tenue** :

- **Montants de paramétrage** : barèmes de paie (rubriques, impôt sur les salaires, plafonds), prix APROMAC et prix de
  référence CAF, taxe de service douanière, tarifs des contrats, seuils des alertes… sont exprimés dans la devise de
  tenue. Ceux que livre `initialiser` sont en francs CFA : une installation hors XOF saisit des barèmes adaptés avant le
  premier usage.
- **FNE** : la plateforme de la DGI ne certifie que des montants en XOF. Hors XOF, toute transmission est refusée avec
  ce motif ; le document se certifie sur la plateforme, puis son numéro se saisit dans KODE.
- **Rapports** : ils sont dans la devise de tenue seulement, sans présentation dans une seconde devise.

### Mettre à jour une base existante

```bash
python manage.py migrate
python manage.py initialiser
```

`initialiser` (sans `--demo`) ajoute le paramétrage manquant — nouvelles règles de comptabilisation, positions
fiscales, formats de relevé, centres de stock, indicateurs, catégories d'immobilisations et de frais — sans toucher à
ce qui existe déjà. Les deux commandes sont nécessaires après une mise à jour : sans la seconde, les opérations dont
la règle manque sont refusées avec un message qui le dit.

À l'arrivée des corrections transverses, `initialiser` crée la souche des factures d'avoir (AV). Renseignez ensuite
Paramétrage → Identité de l'entreprise, Paramétrage → Facture normalisée électronique (mode, établissement, point de
vente), le NCC, le courriel et le téléphone des clients, et les adresses de courriel des utilisateurs (chacun dans
« Mes notifications », ou l'administration dans « Utilisateurs et profils »). Les factures validées avant la mise à
jour restent hors FNE ; celles validées après attendent leur certification.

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

À l'arrivée du module 7 (première livraison), `initialiser` crée les catégories professionnelles, quatre horaires
théoriques, treize types de congé, de permission et d'absence, les jours supplémentaires de congé et le barème de
maintien en maladie : tout se relit et s'adapte dans Paramétrage avant le premier usage. La fiche des collaborateurs
du module 6 devient la fiche employé (Ressources humaines → Employés), à la même adresse et avec les mêmes droits.
Reste à saisir : les postes, le calendrier des jours fériés, le contrat de chaque salarié (il porte son horaire
théorique ; sans horaire, le salarié n'est pas soumis au pointage) et son solde de congés à la date de reprise (fiche
employé → Ajuster un solde de congé → Solde de reprise). Pour une borne, créez un compte utilisateur rattaché au seul
profil « Borne de pointage » ; pour un logiciel de pointage, déclarez le terminal et générez son jeton (voir
« Interface de pointage » ci-dessous).

À l'arrivée de la paie et des missions (deuxième livraison du module 7), `initialiser` crée les comptes du personnel et
des organismes sociaux, le journal de paie, six règles de comptabilisation, vingt-huit rubriques de paie avec leur
version au 1er janvier 2024, deux structures de paie (au mois, à l'heure) et le barème de l'impôt sur les salaires :
**faites relire taux, plafonds, formules et comptes par votre comptable** (Paramétrage → Rubriques de paie, Barèmes de
l'impôt). Reste à saisir : le barème des indemnités de mission (livré vide), les éléments de paie propres à chaque
salarié (indemnité de logement, saisie-arrêt…), la situation de famille et le numéro CNPS sur les fiches. Une feuille
de pointage ne se valide désormais qu'une fois son mois terminé.

À l'arrivée du recrutement et de la formation (troisième livraison), `initialiser` crée les cinq étapes du pipeline
des candidatures et l'échelle des niveaux de compétence ; le référentiel de compétences se saisit dans le paramétrage.
Les entretiens de carrière se préparent depuis le registre des entretiens (bouton du service RH) : sans historique, un
collaborateur reçoit l'entretien de son échéance la plus proche, sans rattrapage des années passées.

À l'arrivée de la maintenance (module 10), `initialiser` crée les cinq types de maintenance, neuf causes de
défaillance, les rôles « Maintenance » (techniciens) et « Responsable maintenance » et les souches des demandes
d'intervention, des ordres de travail et des contrats de maintenance. Le parc, les compteurs, les plans préventifs, les
techniciens (avec leur coût horaire standard), les pièces critiques et les contrats se saisissent ensuite ; une prestation
s'achète sur un article de service (famille « Maintenance et travaux », compte 624, centre de la maintenance). Les ordres de travail préventifs à date se génèrent
depuis le plan de charge (bouton du responsable) ou chaque jour par une tâche planifiée :

```bash
python manage.py maintenance_preventive
```

À l'arrivée du parc automobile (module 11), `initialiser` crée le rôle « Parc automobile », la famille « Carburants et
lubrifiants » et l'article Gasoil (la cuve de l'usine se gère au magasin), les six documents réglementaires (carte
grise, assurance, visite technique, vignette, autorisation de transport, vérification des engins de levage) et les
souches des pleins et des relevés de cartes carburant. Les véhicules se saisissent ensuite au parc ; leurs plans
d'entretien, au kilométrage ou aux heures-moteur, se créent dans la maintenance. Avec la deuxième livraison, il ajoute
la souche des affectations, le compte 611 « Transports sur achats » et la famille « Transports confiés (tournées de
collecte) », pour les articles de service des tournées confiées à un transporteur. Un contrat de maintenance peut
désormais couvrir toute la flotte : c'est le contrat-cadre d'un garage ou d'un transporteur, que le gestionnaire de
flotte saisit et que la direction signe. Pour les ordres de mission des tournées, les conducteurs ont leur contrat de
travail dans le module 7.

À l'arrivée des corrections du module 5, les frais logistiques passent commande à leurs prestataires. Les six anciens
tarifs des paramètres généraux (`TARIF_VOYAGE_SIMPLE`, `TARIF_VOYAGE_BITRAIN`, `FORFAIT_TRANSFERT_PORT`,
`FORFAIT_FRANCHISE`, `STOCKAGE_HORS_FRANCHISE`, `FRAIS_TRANSIT_CONTENEUR`) disparaissent : `initialiser` en fait, pour
chaque transporteur des voyages et chaque transitaire des sous-contrats, un contrat logistique en brouillon aux mêmes
tarifs, que la direction relit et signe (Logistique et vente → Contrats logistiques). Tant qu'un prestataire n'a pas de
contrat signé, ses commandes d'appel attendent leur prix : c'est la tâche des achats « Commandes de frais logistiques à
compléter ». `initialiser` crée aussi la famille « Frais logistiques export » (compte 6181, centre EXPORT) et ses huit
articles de service. Avant de générer un DUS, saisissez le prix de référence CAF du mois (Logistique et vente → Prix de
référence CAF) et, sur le sous-contrat, le poids déclaré à l'export ; le transitaire est désormais exigé à la
soumission du sous-contrat. Un sous-contrat déjà expédié sans transitaire le reçoit par « Modifier » sur sa fiche (le
champ reste proposé tant qu'il est vide), puis génère son DUS et sa parafiscalité. Les réceptions de frais déjà générées
restent à facturer ; celles du DUS et de la parafiscalité reprennent le numéro de déclaration de leur sous-contrat.

À l'arrivée des corrections du module 3, `initialiser` crée les comptes de dépréciation (2931, 2941, 2944, 2945), les
comptes 6914, 7914 et 106 « Écarts de réévaluation », les règles de la dépréciation, de sa reprise et de la
réévaluation, et les souches des dépréciations, réévaluations, inventaires physiques et demandes d'annulation (DPI,
RVI, INI, DAI). Les quatre catégories livrées reçoivent leur compte de dépréciation, et leurs fiches qui n'en ont pas
celui de leur catégorie : à adapter au plan de comptes avant la première dépréciation. Une catégorie créée par
l'utilisateur reçoit le sien dans « Catégories d'immobilisations » ; ses fiches, même en service, le reprennent à leur
première dépréciation. Un bien jamais déprécié sort du parc sans compte de dépréciation. Les deux circuits d'annulation (mise en
service, dotations) sont créés avec ceux des commandes, la Direction seule. Les fiches gardent leurs factures d'origine
et leur tableau. Pour amortir un bien sur un compteur, reliez sa fiche machine au bien (module 10) et choisissez le
compteur sur la fiche avant sa mise en service.

À l'arrivée des corrections du module 2 sur l'inventaire, `initialiser` crée les paramètres `MODE_INVENTAIRE_FDT` et
`MODE_INVENTAIRE_PF` (inventaire permanent), le compte 6021 « Achats de fond de tasse » et les règles de l'achat de fond
de tasse en inventaire intermittent et de la régularisation des stocks. Les mouvements des achats stockés déjà saisis prennent le mode de
`MODE_INVENTAIRE`, et les OF déjà clôturés reçoivent leur date de clôture. Ouvrez ensuite Achats et stock →
Régularisation des stocks : en inventaire permanent, chaque compte de stock doit égaler sa valeur de référence. Un écart
vient de l'historique saisi avant la mise à jour, et la famille ne change pas de mode tant qu'il demeure. Sur les
produits finis (361), deux causes sont attendues :

- **la vente de colis d'OF d'essai** : l'ancienne version créditait le 361 de leur valeur à la sortie, alors qu'ils n'y
  étaient jamais entrés. L'écart compte la somme de ces sorties (écritures de vente ou d'expédition de ces colis) ;
- **les colis vendus avant la clôture de leur OF** : l'ancienne version ne leur passait pas, à la clôture, le complément
  entre leur valeur de sortie et leur coût complet. Ce complément est resté au 361 ; pour chaque OF concerné, c'est la
  différence entre le coût complet de ces colis et leur valeur de sortie, et il vient en déduction de l'écart.

Sans autre cause, l'écart affiché est la première somme moins la seconde. Un stock initial repris sans écriture est une
autre cause possible, sur toute famille. L'écart s'analyse, puis se corrige par une écriture d'OD (Stock et
comptabilité → Écritures comptables) au compte que retient la politique comptable : variation de stock de l'exercice,
ou correction des exercices antérieurs.

À l'arrivée de la devise de tenue (correction du module 6), la société prend XOF, la devise de toutes ses écritures :
rien ne change pour une base existante, et la devise ne se change plus puisque la comptabilité est ouverte. Le
référentiel des devises est chargé, et complété des codes déjà employés dans la base (tiers, comptes de trésorerie,
documents), avec leur code pour libellé et symbole et deux décimales : à compléter dans Paramétrage → Devises. Les
dépenses des notes de frais déjà saisies sont reprises en XOF au cours 1, leur montant payé égal à leur montant.

À l'arrivée des justificatifs par ligne et du remboursement en plusieurs fois (correction du module 6), chaque note
déjà portée par un remboursement en devient une ligne, pour son total : rien ne change pour les remboursements passés
ou en préparation. `initialiser` crée le paramètre `NDF_JUSTIFICATIF_PAR_LIGNE` à NON : les justificatifs joints à la
note suffisent, comme avant.

À l'arrivée de la nouvelle interface, `migrate` crée deux tables, vides : les favoris et les filtres enregistrés.
Aucune donnée existante n'est touchée et `initialiser` n'a rien à ajouter. Les adresses des écrans n'ont pas
changé : les liens gardés dans un courriel ou un signet restent valables. Le navigateur de chaque utilisateur
reçoit deux témoins : `kode_onglets` (ses onglets ouverts — signé, lié à son compte, retiré à la déconnexion) et
`kode_menu` (menu replié ou non). Les feuilles de style et le script de l'interface sont demandés sous une adresse
qui porte l'empreinte de leur contenu (`kode.css?v=…`) : après la mise à jour, aucun navigateur ne garde l'ancienne
présentation en cache.

```bash
python manage.py test
```

## Interface

L'ERP se présente comme Axelor : une barre en haut, un menu latéral qui se replie, un onglet par écran ouvert, et
pour chaque écran une liste et une fiche qui ont partout la même barre d'outils. Il en reprend l'organisation et les
habitudes — ni le code, ni les images, ni la marque. Rien ne se déclare écran par écran : les 145 écrans du cadre
générique (`core/crud.py`) et les pages propres aux modules en héritent d'un coup. Les règles de gestion, les droits
et les adresses n'ont pas changé.

![Une liste triée et cherchée, dans le cadre](docs/95-liste-triee-et-cherchee.png)

### Le cadre

- **Barre du haut** — le bouton qui replie le menu, « ERP KODE » (retour à l'accueil), le menu « Favoris » et le menu
  de l'utilisateur : « Mes notifications », « Utilisateurs et profils » pour l'administration, « Déconnexion ».
- **Menu latéral** — les mêmes groupes, dans le même ordre et avec les mêmes droits qu'avant, une icône par groupe.
  Le groupe de l'écran courant est ouvert et son entrée marquée, sur la fiche et la saisie comme sur la liste.
  « Rechercher un écran… » filtre les entrées à la frappe, sans tenir compte des accents ni de la casse ; Entrée ouvre
  le premier écran trouvé. Replié, le menu est une colonne d'icônes qui se déploie au survol ou au clavier ; le choix
  est retenu d'une page à l'autre. Sous 900 px de large, c'est un tiroir.
- **Onglets** — « Accueil », puis un onglet par écran ouvert : la liste, la fiche et la saisie d'un écran partagent le
  sien. Revenir sur un onglet ramène là où on l'avait laissé — la liste avec ses filtres, son tri et sa page, ou la
  fiche ouverte. Une croix ferme l'onglet, « Tout fermer » les ferme tous ; un clic droit propose « Actualiser »,
  « Fermer », « Fermer les autres », « Tout fermer ». Dix onglets au plus : le onzième ferme le moins récemment
  utilisé. Passer d'un onglet à l'autre recharge la page : une saisie en cours n'y est pas gardée, et l'ERP avertit
  avant qu'on la quitte.

### La liste

- **Barre d'outils** — « Nouveau », « Actualiser », la recherche de la liste, le menu « Filtres », « Exporter », puis
  la position (« 1 – 50 sur 213 ») avec la page précédente et la suivante, et le choix entre la grille et les cartes.
- **Tri** — cliquer un en-tête trie par cette colonne, recliquer inverse le sens, une troisième fois rend l'ordre de
  l'écran. Les cases vides viennent en dernier, dans les deux sens. Les colonnes calculées ne se trient pas.
- **Recherche par colonne** — une ligne de saisie sous les en-têtes : un texte se cherche par ce qu'il contient, une
  liste de choix par sa valeur, une date par son jour, un nombre par comparaison (`1500`, `>1000`, `<=2000`,
  `1000..2000`), un document lié par son numéro, son code ou son nom. Une saisie incomprise ne filtre pas et le champ
  le signale ; elle ne provoque jamais d'erreur.
- **Cartes** — la même sélection, une carte par élément : son titre, son statut, puis ses colonnes. Les recherches
  posées en grille restent actives et s'affichent en puces, qu'un clic retire.
- **Export** — « Exporter » remet en CSV toute la sélection filtrée et triée, et non la seule page affichée :
  séparateur `;`, UTF-8, dates `jj/mm/aaaa`, virgule décimale. Un texte qu'un tableur prendrait pour une formule est
  neutralisé.
- **Filtres enregistrés** — « Enregistrer la recherche » retient sous un nom les filtres et le tri de la liste ; on
  peut la partager avec ceux qui voient l'écran. Appliquer un filtre, c'est rouvrir la liste avec ces paramètres :
  chacun n'y voit que ce que ses droits lui montrent.

Le tri, la recherche et l'export passent par la sélection de l'écran : ils ne montrent rien que la liste ne montrait.

### La fiche et la saisie

- **Barre d'outils** — le retour à la liste telle qu'on l'a laissée, « Nouveau », « Modifier », « Supprimer »,
  « Actualiser », puis les liens de l'écran (imprimer, états…). Une commande que le profil ne peut pas employer n'est
  pas affichée.
- **Barre d'état** — quand le document a un statut, ses étapes s'alignent à droite du titre, l'étape courante en
  évidence ; un refus ou une annulation n'apparaît que s'il est le statut courant, en rouge.
- **Panneaux** — les sections de la fiche à gauche, le panneau « Actions » du circuit à droite (valider, approuver,
  comptabiliser… : les mêmes formulaires qu'avant). Dessous, un onglet par tableau de lignes, puis « Pièces jointes »
  et « Historique », avec le nombre d'éléments.
- **Saisie** — les mêmes panneaux que la fiche, « Enregistrer » et « Annuler » dans une barre qui reste en vue.
  Ctrl+S enregistre.

![Une fiche : barre d'état, panneaux, actions et volets](docs/98-fiche-et-barre-d-etat.png)

### Favoris

« Favoris → Ajouter cette page » retient l'adresse courante sous le titre de la page — une liste avec ses filtres,
par exemple. « Mes favoris » permet de les renommer, de les ordonner et de les retirer. Les favoris sont propres à
chaque utilisateur ; un filtre enregistré l'est aussi, tant que son auteur ne le partage pas.

### Ce qui est écarté

Présents dans Axelor, laissés de côté ici :

- la modification en masse et l'archivage — chaque document a ses règles de statut, qu'une action de masse
  contournerait ;
- les vues kanban et calendrier et le regroupement par colonne, qui demanderaient une déclaration par écran ;
- l'enregistrement précédent / suivant depuis la fiche, le thème sombre, le choix des colonnes par utilisateur ;
- les onglets « vivants », qui garderaient une saisie en cours : les pages sont rendues par le serveur, et changer
  d'onglet les recharge.

### Apparence, accessibilité, impression

- **Une couleur d'accent** — le thème est clair ; sa seule couleur d'accent tient dans la variable `--accent` de
  `core/static/kode.css`, avec ses deux nuances (`--accent-2`, plus sombre, et `--accent-f`, son fond pâle) : les
  changer reteinte l'ERP.
- **Police et icônes** — Source Sans 3 (licence OFL) et un sous-ensemble de Bootstrap Icons (licence MIT), tous deux
  livrés dans `core/static/` avec leur licence : aucune requête ne sort de l'ERP. `python manage.py icones DOSSIER`
  reconstruit `icones.css` depuis un dossier de Bootstrap Icons, pour ajouter une icône.
- **Sans script** — `core/static/kode.js`, sans dépendance, n'apporte que du confort (menu replié, recherche du menu,
  clic droit sur un onglet, volets en onglets, garde d'une saisie, Ctrl+S). Sans lui, tout reste utilisable : les
  commandes sont des liens et des formulaires.
- **Accessibilité** — repères de page, lien « Aller au contenu », un nom pour chaque champ et chaque commande, cerne
  visible au clavier, menus fermés par Échap, contrastes AA, animations coupées quand le système le demande.
- **Petits écrans** — sous 900 px le menu devient un tiroir et les barres d'outils passent sur plusieurs lignes ; un
  tableau trop large défile dans son cadre, la page ne s'élargit jamais.
- **Impression** — à l'impression d'une liste ou d'une fiche, le cadre et les barres d'outils disparaissent. Les
  documents imprimés (factures, bulletins, bordereaux…) et la borne de pointage gardent leur aspect d'avant : ils ont
  leur propre feuille de style, `papier.css`.

![Sur un petit écran](docs/101-petit-ecran.png)

### Essais de navigateur

Ce que fait le script, et ce que seule une page rendue montre (débordement, impression, ordre du clavier), est
vérifié dans un vrai navigateur par `core/tests_navigateur.py`. Ces essais demandent Playwright, qui n'est pas une
dépendance de l'ERP ; sans lui ils sont ignorés, et le reste de la suite passe.

```bash
pip install playwright
playwright install chromium
python manage.py test core.tests_navigateur
```

## Organisation du code

- `core/` — socle : numérotation, tiers, stock, comptabilité, et `crud.py`, le cadre générique des écrans.
- Coût des écrans : le cadre évalue chaque cellule une seule fois et joint d'office les clés étrangères des colonnes
  (`chemins_a_joindre`) ; un écran déclare les relations multiples que lisent ses colonnes calculées dans
  `Ressource.prefetch` (liste et fiche, les écritures n'en paient pas le coût) et `Lignes(prefetch=…)` (tableaux de la
  fiche). La chaîne EUDR (`production.models.EUDR_TICKET`, `EUDR_LOT`, `EUDR_MELANGE`, `EUDR_OF`, `EUDR_COLIS`) se
  précharge en une requête par niveau. Un paramètre n'est lu qu'une fois par requête (`core.middleware.CacheParametres`) ;
  `Parametre.save()` vide le cache — après un `update()` en cours de requête, appeler `vider_cache_parametres()`.
  Ordres de grandeur sur la démonstration : liste des colis 14 requêtes (1 188 auparavant), quel que soit le nombre de
  colis ; empotage 33 (468) ; fiche d'un OF 34 (248), quel que soit le nombre de paniers ; traçabilité 23 (86). Les listes
  et fiches des colis, des lots, des tickets, des OF de mélange, des contrôles de panier, des essais DRC et des tests de
  granulés ne dépendent plus du nombre de tickets de la chaîne.
- `planteurs/`, `achats/`, `immobilisations/`, `production/`, `ventes/`, `frais/`, `rh/`, `compta/`, `gestion/`,
  `maintenance/` — un dossier par module : `models.py` (données), `services.py` (règles de gestion, référencées par leur numéro RG-x.y),
  `ecrans.py` (écrans), `views.py` (pages spécifiques).
- Le journal analytique vit dans le socle : `core.models.ecrire` impute chaque ligne de charge ou de produit au moment
  où elle est comptabilisée ; un module précise ses axes (centre, grade, site, zone, quantité) sur la ligne elle-même.
- `core/hierarchie.py` — la hiérarchie des salariés, qui alimente les circuits de validation (notes de frais, congés,
  pointages, missions) et la confidentialité des données RH.
- `rh/paie.py`, `rh/missions.py` — règles de la paie et des missions ; `rh/formules.py` — le langage des formules de
  paie : une formule est analysée puis calculée, jamais exécutée comme du code ; `rh/recrutement.py`,
  `rh/carriere.py` — recrutement, formation et suivi de carrière.
- `maintenance/services.py` — règles du module 10 (relevés et plans préventifs, ordre de travail, pièces, demandes
  d'intervention) ; `maintenance/contrats.py` — contrats, prestataires et facturation de la sous-traitance (§ 10.6,
  RG-10.3) ; `maintenance/indicateurs.py` — coûts, fiabilité, plan de charge et pièces critiques. Le module 2 signale
  ses événements (`achats/signals.py` : demande approuvée, commande créée, commande validée, réception validée) : les OT
  en attente de pièce reprennent, la prestation d'un contrat se commande et la visite contractuelle crée son OT sans que
  les achats connaissent la maintenance.
- `parc/` — module 11 : `models.py` (véhicule, documents, pleins, relevés de cartes, affectations, incidents),
  `services.py` (pleins, relevés, facture du carburant), `affectations.py` (départ et retour, ordre de mission,
  immobilisation après un incident), `prestations.py` (garages et transporteurs : demande d'achat approuvée d'office,
  commande d'appel d'un contrat-cadre, réception à la clôture, écart signalé à l'acheteur, suivi), `indicateurs.py`
  (consommation, échéancier, coût de revient, planning, ordres de mission, tâches). Un véhicule est aussi un équipement
  du module 10 (niveau « véhicule ») : ses compteurs, ses plans d'entretien et ses ordres de travail y vivent.
- `core/approbations.py` — demandes soumises à un circuit d'approbation paramétrable (avenants de commande…) :
  soumission, décisions étape par étape, exécution à la dernière approbation ; `achats/avenants.py` — avenants et
  annulations des commandes validées.
- `core/taches.py` — le registre des tâches et des alertes de l'accueil : chaque module fournit les siennes
  (`<module>/taches.py`, ou ses indicateurs), filtrées selon le rôle ; l'accueil et les courriels s'en servent.
- `core/notifications.py` — courriels : relevé périodique (commande `notifier`), file d'envoi journalisée avec reprise,
  information du demandeur après une décision prise depuis un écran (crochet générique du cadre `crud.py`).
- `core/fne.py` — facture normalisée électronique : charges utiles conformes à la procédure de la DGI, appel de la
  plateforme, journal des échanges, cycle de certification ; `core/fne_simulateur.py` — un simulateur de la plateforme
  pour les tests et les essais (commande `simuler_fne`) ; `core/lettres.py` — montants en toutes lettres.
- Interface : `core/templates/base.html` (le cadre) et `core/templatetags/interface.py` (ses balises) ;
  `core/onglets.py` (les onglets, tenus dans un témoin signé : ni session, ni table, ni requête SQL) ;
  `core/grille.py` (tri, recherche par colonne et export d'une liste, toujours à partir de la sélection de
  l'écran) ; `core/fiche.py` (barre d'état, panneaux de la saisie) ; `core/interface.py` (fermeture des onglets,
  favoris, filtres enregistrés) ; `core/icones.py` (la feuille des icônes). Feuilles de style et script dans
  `core/static/` : `kode.css` (l'interface), `papier.css` (documents imprimés et borne), `icones.css`, `kode.js`.
- `core/fabrique.py` — fabriques de données réservées aux tests.

### Interface de pointage

Un logiciel de pointage transmet ses événements à KODE, un par un ou par lot, par une requête `POST` sur
`/api/pointages/`. Il s'authentifie par le jeton de son terminal (Paramétrage → Terminaux de pointage → Générer un
jeton ; il n'est affiché qu'une fois et KODE n'en garde que l'empreinte). En production, servez l'ERP en HTTPS pour que
l'échange soit chiffré.

```bash
curl -X POST https://erp.exemple.ci/api/pointages/ \
  -H "Authorization: Bearer <jeton>" -H "Content-Type: application/json" \
  -d '{"evenements": [{"id": "EVT-1042", "identifiant": "B-0101", "horodatage": "2026-03-09T07:25:00+00:00", "sens": "ENTREE"}]}'
```

`identifiant` est le numéro de badge ou le matricule ; `sens` (`ENTREE` ou `SORTIE`) et `mode` (`BADGE`, `PIN`,
`BIOMETRIE`) sont facultatifs. `id` identifie l'événement : un événement retransmis après une coupure réseau n'est
jamais repris deux fois. La réponse donne le statut de chaque événement (`RAPPROCHE`, `ANOMALIE`, `RECU` si l'employé
n'est pas reconnu, `REJETE` s'il est illisible), et chaque envoi est tracé au journal des synchronisations du terminal.

## Choix d'interprétation du cahier des charges

- **Grille des grades** : lue de façon cumulative (TSR10 si tous ses seuils sont tenus, sinon TSR20, sinon OFFSPECS).
  La lecture littérale du tableau du § 5.2.2 laisserait des valeurs sans grade. Modifiable dans Paramétrage → Grille des grades.
- **Défaut de texture** : le colis garde l'article de ses spécifications et porte le statut du défaut, en quarantaine
  (RG-4.11) ; il n'est proposé qu'aux contrats qui acceptent explicitement ces défauts (RG-5.15).
- **Numéro de série du colis** : usine + équipe, date, n° chronologique, séchoir (ex. `U01A-261110-000001-S01`).
- **Primes de période** : calculées quand la facturation couvre le mois jusqu'à son dernier jour.
- **Frais logistiques** : chaque événement — clôture du voyage, transfert au port, départ du navire — passe commande
  à son prestataire (transporteur du voyage, transitaire du sous-contrat) : une commande d'appel par cas de prix, une
  ligne par prestation.
  - *Tarif du contrat logistique signé par la direction* : la commande est validée et réceptionnée d'office.
  - *Sans contrat ni tarif* : elle attend son prix, que les achats complètent (seul le prix se modifie) avant
    l'approbation.
  - *Montant saisi par la logistique* (immobilisation du camion, frais supplémentaires) : elle part à l'approbation de
    la direction générale.
  - La réception passe 6181 / 4081 au compte du prestataire, puis se rapproche de sa facture comme tout achat ; le
    numéro de conteneur ou le motif de chaque ligne suit jusqu'à la facture.
  - Une commande d'appel dont personne ne veut, en brouillon ou refusée, s'abandonne motif à l'appui (« Abandonner ») ;
    elle garde au moins une ligne. Les commandes refusées par la direction restent dans les tâches des achats.
  - La fiche d'un contrat montre ses 20 dernières commandes d'appel ; le lien « Toutes ses commandes d'appel » ouvre
    la liste complète.
- **DUS et parafiscalité** : seuls frais encore générés aux taux des paramètres généraux, sans commande, en « réceptions
  de frais » au compte du transitaire du sous-contrat, une fois par déclaration d'exportation ; le transitaire se fige
  dès que l'un des deux est généré. Le DUS vaut `TAUX_DUS` %
  (1,5 % par défaut ; le cahier ne donne pas de taux) du prix de référence CAF du mois de la déclaration (par kg) × le
  poids déclaré à l'export, plus la taxe de service douanière, les agios du trésor et la gestion du crédit
  d'enlèvement ; la parafiscalité vaut `PARAFISCALITE_KG` par kg déclaré. Tous deux sont dans la devise de tenue.
- **Limites connues du module 5** : le prix de référence CAF se saisit chaque mois (pas d'import du barème publié) ;
  un contrat logistique tarifie chaque prestation à un prix unique, sans barème par distance ni par volume.
- **Demande d'achat** : elle porte un fournisseur, par défaut le « fournisseur générique de demande d'achat » du cahier,
  désigné par le paramètre `FOURNISSEUR_DEMANDE_ACHAT` (l'initialisation crée « Fournisseur à désigner (demande
  d'achat) ») : support du besoin en amont de l'appel d'offres, qui désigne ensuite le fournisseur retenu. Une demande qui
  nomme un vrai fournisseur voit son offre préparée à l'approbation, prix à compléter. Le générique ne reçoit ni offre,
  ni commande, ni facture.
- **Avenants et annulation des commandes** : une commande validée ne se défait que par une demande approuvée.
  - *Avenant* (« Préparer un avenant » sur la commande) : nouvelles quantités, nouveaux prix, lignes nouvelles ;
    *annulation du reste* (« Demander l'annulation du reste » sur la commande, ou « Demander l'annulation du
    reliquat » depuis une réception en attente, qui remplace l'ancien « Abandonner ce reliquat ») : chaque ligne
    ramenée à la quantité reçue au moment de l'approbation, une livraison validée entre-temps restant acquise. La
    liste Achats et stock → Avenants de commande les suit toutes ; elle ne crée rien.
  - La demande suit le circuit d'approbation de son type (Paramétrage → Circuits d'approbation : une étape par rôle, la
    Direction seule par défaut), figé à la soumission. Rien ne change avant la dernière approbation ; ni le demandeur
    ni l'auteur de la soumission ne décident de la demande, une même personne n'approuve qu'une étape,
    l'administration peut se substituer à tout rôle. La tâche « Demandes à approuver » prévient chaque approbateur, y
    compris d'un rôle retiré des circuits depuis la soumission. Une décision prise sur une page périmée est refusée.
  - Tant que rien n'est approuvé, l'acheteur peut abandonner la demande : elle reste consultable et ne bloque plus la
    commande. Un avenant se reprend en brouillon pour être corrigé ; une annulation, qui n'a rien à corriger, non.
  - Les avenants se consultent par les achats, la comptabilité, le magasin, le contrôle de gestion, la Direction et
    les rôles de leurs circuits. Une ligne de la commande garde son article et son centre de coûts.
  - Ce qui est reçu reste acquis : une quantité ne descend pas sous le reçu, le prix d'une ligne en partie reçue ne
    change plus ; les réceptions en attente sont ajustées, sans jamais augmenter une quantité reçue déjà portée. Une
    commande annulée sans aucune réception passe « Annulée » (elle sort de l'engagement d'un bon CAPEX), sinon
    « Soldée ». Sur une commande d'investissement, l'avenant qui augmente l'engagement est contrôlé sur la commande
    entière (lignes reprises ou non) ; une réduction passe toujours.
  - Le bon de commande s'imprime avec l'en-tête de l'entreprise et cite ses avenants appliqués.
  - Les commandes nées de la maintenance ou du parc se gèrent depuis leur module. Sur une commande d'import dont le
    dossier est validé, seule l'annulation du reste est possible ; les frais d'approche ventilés sur la partie annulée
    ne sont pas reventilés : le dossier affiche la part réellement ventilée, et l'écart sur la facture du transitaire
    passe par le contrôle de facture.
- **Import** : la réception d'une commande étrangère est bloquée tant que son dossier d'import n'est pas validé,
  puisque c'est lui qui fixe le coût complet d'entrée en stock.
- **Mode d'inventaire** (correction M2-2) : un mode par famille de stock, permanent ou intermittent — achats stockés
  (`MODE_INVENTAIRE`), fond de tasse (`MODE_INVENTAIRE_FDT`), produits finis (`MODE_INVENTAIRE_PF`). Chaque mouvement de
  stock garde le mode sous lequel il a été saisi.
  - *Permanent* : chaque opération passe son écriture de stock — réception, primes et consommation du fond de tasse ;
    entrée des colis à la clôture de l'OF, sortie à la vente ou à l'expédition, retour sur avoir. Le compte de stock
    suit sa valeur de référence.
  - *Intermittent* : la réception et les primes du fond de tasse vont au compte d'achat 6021 ; la consommation, l'entrée
    et la sortie des produits finis ne passent pas d'écriture générale, seulement leurs lignes analytiques (activités,
    grades, centre de stock). Le contrôle de gestion donne donc les mêmes chiffres dans les deux modes ; la valeur en
    attente sur les centres de stock apparaît dans la réconciliation. Les achats stockés gardent leur fonctionnement
    (RG-2.1) : en intermittent, la réception est passée en charge et le stock ne bouge qu'en analytique.
  - *Valeur de référence* : la valeur des mouvements de stock de la famille à la date — compte par compte pour les
    achats stockés (catégories stockables), le fond de tasse en stock, les colis des OF de production au coût complet
    à partir de la clôture de leur OF. Les colis d'un OF d'essai n'y entrent pas et ne touchent jamais le compte de
    stock.
  - *Achats et stock → Régularisation des stocks* (Comptabilité, Administration) : par compte de stock, la valeur de
    référence, le solde comptable, l'écart et l'état à la date choisie ; les catégories des achats stockés en
    sous-lignes. « Régulariser » passe l'écart des familles en intermittent contre leur compte de variation (journal OD,
    pièce REG-STK-AAAA-MM, au centre de stock) ; une régularisation ne dépasse pas aujourd'hui, ne peut précéder la
    précédente sur le même compte et s'inscrit à l'historique avec son auteur. En permanent, un écart s'analyse et se
    corrige par une écriture : il ne se régularise pas.
  - *Changement de mode* : sur la même page, famille par famille ; la fiche du paramètre y mène et le paramètre ne se
    modifie plus à la main. Le jour choisi suit la période verrouillée, ne dépasse pas aujourd'hui et n'est antérieur
    ni à la dernière opération qui change la valeur de la famille, ni à la dernière écriture de ses comptes de stock. Ce
    jour-là, les comptes de stock d'une famille en intermittent sont alignés sur leur valeur de référence ; une famille
    en permanent doit déjà l'être (son écart s'analyse et se corrige par une écriture d'OD), sinon le changement est
    refusé. Le changement est historisé.
  - *Produits finis, corrections préalables* : l'OF garde sa date de clôture, qui ne peut précéder la déclaration de
    son dernier colis. Un colis vendu avant la clôture est complété à son coût complet à la clôture ; un colis retourné
    après la clôture revient au coût complet. Un retour suit le mode de la sortie qu'il annule.
  - *Limites* : une opération saisie après un changement de mode suit le nouveau mode, quelle que soit sa date ; des
    catégories qui partagent un compte de stock avec des comptes de variation différents se régularisent à la main
    (la page l'indique et bloque le changement de mode tant que l'écart demeure).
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
  facturés et les cessions à encaisser (module 3) et le reste dû des notes de frais (module 6) ; emprunts,
  crédits spots, impôts et investissements seulement projetés se saisissent en échéances.
- **Ventes locales** (non décrites par le cahier, qui ne détaille que l'export) : une facture client dans la devise de
  tenue porte des colis vendus entiers à un prix au kilogramme et des lignes libres sur un compte de produit ; la TVA
  collectée vient de la position fiscale du client. La validation de la facture sort les colis du stock et constate le
  coût des ventes (§ 8.3.1). Sont proposés les colis qualifiés par le laboratoire, libres de tout conteneur et conformes
  à la fiche du client ; il n'y a pas de contrôle à libération distinct comme à l'export. Un colis réservé par une
  facture n'est plus proposé à l'empotage et ne peut plus être déclassé ni reconditionné.
- **Factures d'avoir** : elles se font sur une facture validée, locale ou export, par quantité reprise sur ses lignes,
  au prix et au taux de TVA de la facture — c'est ainsi que la plateforme FNE certifie les avoirs. Trois natures :
  retour de marchandise (le colis revient entier en stock et son coût des ventes est annulé), réclamation sur le poids
  ou la qualité (quantité reprise sans mouvement de stock), annulation (tout ce qui reste dû est repris, ligne par
  ligne ; « Préparer la nouvelle facture » reprend en brouillon ce que l'annulation a repris — lignes, quantités et
  colis, sans ce que d'autres avoirs avaient déjà repris —, pour corriger un prix par exemple ; un colis revendu
  entre-temps l'en empêche). Sur l'avoir en brouillon, une quantité mise à zéro écarte la ligne ; sa date et sa nature
  se corrigent aussi, et les contrôles de la création sont repris à la validation. L'avoir crédite le client
  au cours de la facture, annule le produit, la TVA collectée et leur analytique (grade, site, kilos), puis s'impute sur
  la facture d'origine ; ce qui dépasse son reste à encaisser se rembourse par un règlement (décaissement) ou s'impute
  sur une autre facture ouverte du client dans la même devise (l'écart de cours va en écart de change). Un colis
  retourné redevient vendable. Sur la facture d'une cession d'immobilisation, seule la réclamation (prix) est
  possible : un retour ou une annulation ne ferait pas revenir le bien à l'actif.
- **Identité de l'entreprise** (Paramétrage → Identité de l'entreprise, réservé à l'administration) : raison sociale,
  forme, capital, siège, contacts, RCCM, NCC, régime d'imposition, centre des impôts, n° employeur CNPS, banque, logo
  et mentions de pied de page, repris par l'en-tête et le pied de tous les documents imprimés. La facture locale porte
  en plus les identifiants du client (NCC, RCCM), les conditions de règlement, les coordonnées bancaires et la somme
  arrêtée en toutes lettres ; la facture normalisée elle-même est décrite plus bas.
- **Tâches de l'accueil** : chaque tâche et chaque alerte ne s'affichent qu'aux rôles qui peuvent la traiter — ceux de
  l'action ou de l'écran qui la résout (les avances à approuver à la direction et à la comptabilité, les colis à
  spécifier au laboratoire, la détention des conteneurs à la logistique, au magasin et à la direction…). Les achats, la
  comptabilité et le contrôle de gestion ont reçu les leurs (demandes d'achat à approuver, commandes à valider,
  factures bloquées, règlements à valider, documents à certifier par la FNE, budgets et bons CAPEX à valider…).

### Module 3 — Immobilisations

- **Règles héritées** : la fiche reprend la méthode, la durée, les comptes et le compte analytique de sa catégorie ;
  ils restent modifiables jusqu'à la mise en service. Ensuite la valeur, les dates et les règles sont figées : seul le
  rattachement (compte analytique, site, emplacement) évolue, par une action tracée qui vaut pour les dotations à venir.
  Modifier une catégorie ne change pas les fiches déjà en service.
- **Tableau d'amortissement** : une échéance par mois, datée du dernier jour du mois, à l'arrondi de la devise de
  tenue (au franc en XOF, au centime en euros) et sans perte d'arrondi (la dernière échéance solde le reste). Il se
  valide à la mise en service (écran 3.2), qui le fige ; avant, la fiche montre le tableau prévu.
  - *Linéaire* : au prorata des jours depuis la mise en service, sur une année de 360 jours (mois de 30 jours).
  - *Dégressif* : par exercice civil, taux linéaire × coefficient appliqué à la valeur nette (1,5 jusqu'à 4 ans, 2 pour
    5 ou 6 ans, 2,5 au-delà ; modifiable sur la catégorie ou la fiche) ; le mois de mise en service compte en entier
    et le linéaire sur les années restantes prend le relais dès qu'il est plus fort. Un seul plan est tenu : l'écart entre
    amortissement fiscal et amortissement économique (amortissement dérogatoire) n'est pas géré.
  - *Unités d'œuvre* : sur les relevés du compteur d'une machine reliée au bien (heures, tonnes, cycles ou kilomètres ;
    un véhicule par sa fiche machine). La fiche porte les unités qui restent à consommer à partir de son relevé de
    départ : le dernier relevé du compteur à la mise en service, ou à la date de reprise d'un bien repris ; sans relevé,
    la valeur saisie sur la fiche devient le premier relevé. Pas d'échéancier d'avance : chaque mois, la dotation vaut
    la valeur nette du début du mois × unités du mois ÷ unités restantes. Un mois sans relevé n'est pas doté — ses
    unités passent au mois du relevé suivant — et l'écran des dotations le signale « relevé manquant ». La fiche montre
    les unités consommées et une projection au rythme des douze derniers mois.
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
- **Dépréciation** (Immobilisations → Dépréciations d'immobilisations) : dotation (6914 / 29x) ou reprise (29x / 7914)
  sur un bien en service, au compte de dépréciation de sa catégorie et avec les axes analytiques de ses dotations. Une
  dotation ne dépasse pas la valeur nette du jour, une reprise le solde de dépréciation. Elle ne se date ni dans le
  futur ni dans une période verrouillée, les dotations aux amortissements doivent être à jour à sa date (celle du mois
  aussi, si elle est datée du dernier jour), et elle ne précède ni la dernière opération validée sur le bien ni le mois
  de sa dernière dotation comptabilisée. À la validation, le plan est recalculé sur la nouvelle valeur nette à partir
  du mois suivant, sans changer la date de fin ; une sortie solde aussi la dépréciation.
- **Réévaluation** (Réévaluations d'immobilisations) : la valeur réévaluée, à l'appui d'une expertise dont la référence
  est exigée, dépasse la valeur nette — une baisse passe par une dépréciation, et un solde de dépréciation se reprend
  d'abord. L'écriture élimine les amortissements cumulés (28x / 2x) et porte l'écart au compte 106 « Écarts de
  réévaluation » (2x / 106), sans analytique : le brut devient la valeur réévaluée, le cumul repart de zéro et le plan
  est recalculé sur la durée restante. Mêmes conditions de date que la dépréciation.
- **Plusieurs factures sur une fiche** : une ligne de facture immobilisable peut être rattachée à une fiche de même
  catégorie, ni cédée ni au rebut (champ « Rattacher à l'immobilisation »). Fiche à mettre en service : sa valeur
  augmente de celle de la ligne, et la mise en service virera le tout. Fiche en service : c'est un complément de valeur,
  débité directement au compte d'immobilisation, qui recalcule le plan à partir du mois de la facture ; il est refusé
  quand le plan est terminé (une nouvelle fiche s'impose). La fiche liste ses « Factures d'origine ».
- **Inventaire physique** (Inventaires physiques) : « Préparer » charge les biens en service du site (ou de tous les
  sites) ; pour chacun se notent trouvé ou non, la localisation constatée, l'état (bon, usagé, hors service) et une
  observation, et les biens non répertoriés s'ajoutent. La feuille de comptage s'imprime par localisation. La clôture
  reporte les localisations constatées sur les fiches et fige l'état des écarts : manquants, non répertoriés, hors
  service et biens déplacés. Chaque manquant y a un lien vers sa mise au rebut ; aucune sortie n'est automatique. La
  comptabilité agit, le contrôle de gestion et la direction consultent.
- **Import du parc existant** (Importer le parc existant) : un classeur Excel ou un CSV sur le modèle téléchargeable
  (feuille « Parc » et mode d'emploi avec les codes catégorie et site). Chaque ligne est contrôlée et les erreurs sont
  listées avec leur numéro ; à la moindre erreur, rien n'est importé. Un bien dont la mise en service est passée est
  créé en service avec son plan repris (date de reprise exigée), sans écriture : sa valeur et ses amortissements
  arrivent avec la balance d'ouverture. Les autres sont créés à mettre en service. Un import se supprime tant qu'aucun
  de ses biens n'a de dotation comptabilisée ni d'autre événement.
- **Annulation d'une mise en service ou de dotations** : depuis la fiche, la comptabilité demande l'annulation des
  dotations comptabilisées à partir d'un mois (toutes les suivantes avec), ou celle de la mise en service (toutes ses
  dotations avec). La demande suit son circuit (Paramétrage → Circuits d'approbation, la Direction seule par défaut) ;
  rien ne bouge avant la dernière approbation. Chaque dotation est contre-passée avec ses axes analytiques, à sa date si
  la période est ouverte, sinon au lendemain du verrou ; les échéances redeviennent à comptabiliser (en unités d'œuvre,
  la routine les recalcule sur les relevés). L'annulation de la mise en service inverse aussi son écriture de transfert,
  supprime le tableau et rend la fiche modifiable. Elle est refusée après une sortie validée et par-dessus une
  dépréciation, une réévaluation ou un complément de valeur (pour des dotations, ceux datés à partir du premier mois
  annulé).
- **Limites connues** : ni amortissement dérogatoire ni approche par composants ; l'écart de réévaluation reste au
  106, son virement en réserves étant une décision de clôture passée à la main. Une dépréciation, une réévaluation ou
  un complément de valeur ne s'annulent pas : une erreur se corrige par l'opération inverse (une reprise de
  dépréciation) ou par une écriture manuelle. Le compteur d'un bien amorti en unités d'œuvre ne se remplace pas : un
  compteur physique changé se relève en cumul (ancien total plus nouvel index), la maintenance refusant un relevé en
  baisse.

### Module 6 — Notes de frais

- **Collaborateur** : un tiers de type « salarié », numéroté par la souche des matricules (`MAT-0001`), qui porte le
  compte utilisateur du collaborateur, son responsable hiérarchique et ses coordonnées de remboursement. C'est aussi
  la fiche employé du module 7 (Ressources humaines → Employés), qui y ajoute l'identité, les contrats et les congés.
- **Confidentialité RH** (§ 0.3) : la fiche relève d'office du centre de gestion « RH ». Les fiches et toutes les notes
  ne sont visibles que des utilisateurs rattachés à ce centre, de ceux qui ont le droit « Accès données RH » et de
  l'administration ; la vue transverse sur toutes les entités n'y suffit pas. Les autres ne voient que ce qui les
  concerne : le collaborateur ses notes, un responsable celles de sa ligne hiérarchique une fois soumises, la
  comptabilité les notes à partir de leur approbation, le contrôle de gestion les notes comptabilisées. Les salariés ne
  sont jamais proposés comme tiers dans les autres écrans. La dette envers chaque salarié reste nominative en
  comptabilité (grand livre auxiliaire, § 8.5).
- **Saisie** : la note regroupe des dépenses ; chacune a une catégorie, qui donne son compte de charge, un montant payé
  toutes taxes comprises, sa devise et le numéro de son justificatif. Le collaborateur saisit ses propres notes ;
  le service RH, l'administration et la comptabilité saisissent pour un collaborateur sans accès à l'ERP.
- **Justificatifs** (§ 5.6.2) : ils se joignent à la note, ou à chaque dépense en même temps que sa saisie ou sa
  modification, aux formats et à la taille admis pour les pièces jointes. Ceux d'une dépense s'affichent sur sa ligne
  et ne se téléchargent qu'avec le droit de voir la note ; retirer la dépense les retire. Il en faut au moins un, sur
  la note ou ses dépenses, pour la soumettre (le nombre exigé est un paramètre général) ; le paramètre
  `NDF_JUSTIFICATIF_PAR_LIGNE` à OUI exige en plus un justificatif par dépense.
- **Dépenses en devises** (§ 5.6.1) : une dépense se saisit dans la devise payée, par défaut la devise de tenue. Hors de
  celle-ci, le cours est obligatoire (unités de la devise de tenue pour une unité de la devise de la dépense, jusqu'à
  huit décimales) et le montant converti est arrondi dans la devise de tenue : au franc en XOF, au centime en euros. Le
  tableau des dépenses montre le montant payé, sa devise, le cours et le montant converti ; la comptabilisation et le
  remboursement portent sur ce dernier.
- **TVA récupérable** : elle dépend de la catégorie (livrée récupérable pour l'hébergement et les fournitures, non
  récupérable pour le carburant, la restauration et le transport — à adapter). Elle se calcule « en dedans » au taux de
  TVA sur les achats de la position fiscale locale par défaut, ou se saisit telle que lue sur le justificatif. Elle ne
  se récupère que sur une dépense dans la devise de tenue : hors de celle-ci, elle vaut zéro et ne se saisit pas.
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
- **Remboursement** (§ 5.6.3) : un paiement par collaborateur, pour une ou plusieurs de ses notes comptabilisées, par
  caisse, banque ou mobile money dans la devise de tenue. Il reprend chaque note due pour ce qu'elle doit encore ; le
  comptable peut baisser le montant d'une ligne, jamais au-delà de ce reste, ou la retirer (« Reprendre les notes
  dues » la rend). Une note n'est en préparation que sur un remboursement à la fois. À la validation, le reste de
  chaque note est relu : la note payée en entier passe « Remboursée » et sa dette est lettrée ; une note payée en
  partie reste due pour la différence, que le message rappelle, et se reprend sur un paiement suivant. Le paiement ne
  crée qu'un mouvement de trésorerie, comme sur le relevé bancaire. La fiche de la note montre ce qui a déjà été
  remboursé, ce qui reste dû et ses remboursements. Le planning de trésorerie (nature « Personnel »), la tâche « Notes
  de frais à rembourser », la page « Remboursements à effectuer » et la fiche du collaborateur comptent ce reste ; la
  fiche tient le compte du collaborateur : ce qui lui reste dû et ses écritures, lettrées une fois la note soldée
  (§ 8.5).
- **Limites connues** : l'avance et l'ordre de mission relèvent du module 7, qui reprend les notes rattachées à une
  mission dans son décompte ; pas de plafond par catégorie ni d'indemnité kilométrique ; une note comptabilisée ne
  s'annule pas depuis le module, ni un remboursement validé.

### Module 7 — Ressources humaines (première livraison : personnel, temps, congés et absences)

- **Fiche employé et contrat** (§ 7.1) : la fiche porte l'identité, le responsable hiérarchique, le badge et le compte
  utilisateur ; le contrat porte le poste, le site, le compte analytique, l'horaire théorique et la rémunération. Un
  seul contrat est en vigueur à la fois ; une fois en vigueur il ne se modifie plus : un changement de poste, d'horaire
  ou de salaire passe par un **avenant** daté, qui clôt le contrat précédent la veille et garde l'historique. La fin de
  contrat est datée et motivée. La période d'essai est bornée par la catégorie professionnelle, doublée si elle est
  renouvelée (RG-7.7). L'ancienneté court depuis le premier contrat (ou la date d'embauche saisie pour une reprise).
- **Horaire théorique** : une plage par jour travaillé (début, fin, pause), équipes de nuit comprises — la sortie d'une
  équipe de nuit se rattache à la journée de son entrée. Sans horaire au contrat, le salarié n'est pas soumis au
  pointage. Quatre horaires sont livrés (journée et trois équipes), à adapter.
- **Pointage** (§ 7.2.1) : trois voies. Le collaborateur qui a un compte pointe depuis « Mon espace », à l'heure du
  serveur ; le personnel sans compte pointe à une **borne** (matricule ou badge, et code PIN) ; un logiciel de pointage
  transmet ses événements par l'**interface**. Entrée ou sortie se déduit du dernier pointage quand le sens n'est pas
  donné. Le compte d'une borne (profil « Borne de pointage ») n'ouvre que la borne ; après cinq codes erronés de suite,
  la borne refuse le matricule pendant un quart d'heure (deux paramètres généraux). Le code PIN n'est conservé que chiffré.
- **Anomalies** (RG-7.1) : un pointage est mis en anomalie s'il fait doublon (même sens à moins de cinq minutes), si
  c'est une sortie sans entrée ou une entrée sans sortie depuis la précédente, s'il tombe hors de l'horaire théorique
  (jour de repos, jour férié, plus de deux heures avant la prise de poste), pendant une absence approuvée, sans contrat
  en vigueur, ou sur un mois dont la feuille est déjà validée. Il n'alimente pas la feuille tant que le responsable
  hiérarchique ou le service RH ne l'a pas retenu ou rejeté (rejet motivé). Les seuils sont des paramètres généraux.
- **Feuille de pointage** : une par salarié et par mois. Chaque journée confronte l'horaire attendu aux pointages
  retenus : heures dans l'horaire, retard et départ anticipé au-delà d'une tolérance de cinq minutes, heures
  supplémentaires après l'heure de fin (un jour de repos ou férié travaillé compte en entier en heures
  supplémentaires). Un jour ouvré passé sans pointage, une entrée sans sortie sont des anomalies de la feuille : elles
  se lèvent par une régularisation motivée (jamais par l'intéressé) ou par une absence approuvée. Le responsable
  hiérarchique **contrôle** la feuille quand elle n'a plus d'anomalie, le service RH la **valide** une fois le mois
  terminé (ou le contrat, s'il s'arrête avant) : elle est alors figée et transmise à la paie. Le service RH peut la
  rouvrir tant que la paie du mois est en préparation.
- **Interface de pointage** (§ 7.2.2) : chaque terminal a son jeton. L'événement est rapproché de l'employé par son
  badge ou son matricule, puis contrôlé comme un pointage saisi ; un identifiant inconnu reste « reçu » jusqu'à ce que
  le service RH le rattache à un employé. Les modes « temps réel » et « par lot » sont le même échange, avec un ou
  plusieurs événements.
- **Types de congé, de permission et d'absence** (§ 7.2.3 à 7.2.5) : un seul paramétrage pour les trois demandes.
  Chaque type dit comment il se décompte (jours ouvrables du lundi au samedi, jours travaillés selon l'horaire du
  salarié, ou jours calendaires ; les jours fériés et chômés sont exclus sauf en jours calendaires), s'il est déduit
  d'un solde, son acquisition mensuelle, son traitement en paie (maintien, maintien partiel, retenue, barème maladie),
  s'il est assimilé à du travail effectif, le justificatif et son délai, le délai de prévenance et qui valide. Treize
  types sont livrés ; leurs durées reprennent les usages ivoiriens et **sont à confirmer** avec votre convention collective.
- **Acquisition et soldes** (§ 7.2.4) : le congé annuel s'acquiert à 2,2 jours ouvrables par mois, crédités une fois
  le mois écoulé au prorata du travail effectif (jours ouvrables sous contrat, hors absences non assimilées). Les jours
  supplémentaires d'ancienneté et de famille sont crédités en une fois, le mois anniversaire de l'embauche (barème
  livré : un jour de plus par an après 5 ans, jusqu'à 8 après 30 ans ; deux jours par enfant à charge à partir du
  quatrième pour les mères). Le solde de reprise se saisit sur la fiche et tient lieu des acquisitions antérieures. Le
  report au-delà de la période de référence (l'année civile, paramétrable) est illimité par défaut ; s'il est limité,
  le surplus expire à l'ouverture de la période suivante. Tout mouvement du compte de congés est tracé.
- **RG-7.2** : le congé annuel se demande pour une date où le salarié comptera douze mois de travail effectif. Un
  congé de moins de quatorze jours consécutifs est un fractionnement : il est accepté si une tranche de quatorze jours
  est déjà posée dans la période de référence, ou reste possible avec le solde restant et les jours encore à acquérir
  d'ici la fin de la période. La demande déposée par le collaborateur vaut son accord au fractionnement. À la fin du
  contrat, KODE annonce les jours acquis et non pris à indemniser ; l'indemnité compensatrice figure sur le dernier
  bulletin de paie.
- **RG-7.3** : les permissions familiales (mariage, naissance, décès — un type par événement, avec sa durée maximale)
  ne touchent pas au solde de congés et sont rémunérées dans la limite de dix jours par an (paramètre général), tous
  événements confondus ; au-delà, la permission est accordée sans rémunération. Un type distinct, non rémunéré, sert
  aux événements hors du foyer. Le plafond se consomme dans l'ordre des approbations.
- **Maladie** (§ 7.2.3) : le maintien du salaire suit le barème par ancienneté de l'exemple du cahier des charges, en
  jours calendaires par année civile — cinq jours à plein salaire avant un an d'ancienneté, un mois plein puis deux mois
  à demi-salaire de un à cinq ans, deux mois puis quatre au-delà. Le cahier des charges ne dit rien entre un mois et
  un an : **à confirmer**. La maladie n'est pas assimilée à du travail effectif (elle ne figure pas dans la liste du
  § 7.2.4) : elle réduit l'acquisition du mois et décale l'ancienneté ; une case du type suffit à en décider autrement.
- **Demandes** (§ 7.2.5) : le collaborateur dépose sa demande depuis son espace ; le service RH saisit pour un salarié
  sans compte. Selon le type, la décision revient au responsable hiérarchique seul (permissions), au responsable puis
  au service RH (congé annuel, congé sans solde, force majeure) ou au service RH seul (maladie, maternité, accident du
  travail). Une absence non justifiée ne se demande pas : le service RH la constate, et sa saisie vaut décision.
  Personne ne décide pour soi-même. Deux demandes d'un salarié ne se chevauchent pas. Hors délai de prévenance, la
  demande doit être accompagnée d'une pièce ; le justificatif exigé par le type se joint à la demande au plus tard à
  son échéance, faute de quoi elle ne peut plus être déposée ni approuvée et figure aux justificatifs en retard.
- **Effets de l'approbation** : le solde est débité, les jours décomptés sont enregistrés avec la part de salaire
  maintenue (ce que lira la paie), la feuille de pointage marque ces journées « absence ou congé » et n'y attend plus de
  pointage ; un pointage ces jours-là est mis en anomalie. Une demande en attente réduit déjà le solde disponible. Le
  demandeur retire une demande en attente ; approuvée, seul le service RH l'annule, tant que la feuille du mois n'est
  pas validée.
- **Confidentialité** (§ 0.3) : fiches, contrats (donc salaires), registre des absences et paramétrage sont réservés au
  service RH et à l'administration. Chacun voit ses propres pointages, feuilles et demandes ; un responsable voit ceux
  des salariés qu'il encadre, à tous les niveaux, mais pas leurs brouillons ; les états d'équipe (suivi des temps,
  soldes, calendrier de présence) sont limités à ce périmètre.
- **Limites connues** : pas de demi-journée ; le solde s'apprécie au jour de la demande, sans anticiper les droits à
  venir ; une absence approuvée après coup ne recalcule pas une acquisition déjà créditée (ajustement manuel) ; les
  fêtes mobiles se saisissent chaque année au calendrier ; pas de planning d'équipes tournantes (un horaire par
  contrat, modifiable par avenant).

### Module 7 — Ressources humaines (deuxième livraison : paie et missions)

- **Rubriques et versions** (§ 7.3.1, 7.3.2, RG-7.4) : une rubrique est un gain, une retenue ou une charge patronale ;
  elle porte sa catégorie, sa séquence de calcul, son assujettissement aux cotisations et à l'impôt, son affichage sur
  le bulletin et ses comptes. Son **mode de calcul vit dans des versions datées** : montant fixe, pourcentage d'une
  base (plafonnée ou non), formule, ou montant saisi pour chaque salarié. La version appliquée à une paie est la plus
  récente dont la date d'effet n'est pas postérieure au premier jour du mois. Une version qui a servi à un bulletin
  validé ne se modifie ni ne se supprime : un changement se saisit comme une nouvelle version. Même règle pour le
  barème de l'impôt, qui se duplique à la date d'effet de la loi de finances suivante.
- **Formules** : nombres, données du mois, opérations, comparaisons, « a if condition else b », `min`, `max`, `abs`,
  `arrondi`, et pour l'impôt `ITS(base)` et `RICF(parts)`. Une formule s'appuie sur les données listées à l'écran de
  la rubrique, sur les totaux déjà calculés (BRUT, BRUT_COTISABLE, NET_IMPOSABLE…) et sur les rubriques de séquence
  inférieure ; elle est vérifiée à la saisie. Ce n'est pas du code : tout ce qui n'est pas un calcul est refusé.
- **Structures de paie** : deux sont livrées — personnel au mois, personnel à l'heure — sur un socle commun de primes,
  de cotisations et d'impôt. Le contrat désigne sa structure ; à défaut, celle de son mode de rémunération.
- **Cascade du bulletin** (§ 7.3.2) : salaire de base, primes et indemnités, brut, cotisations salariales sur le brut
  soumis, net imposable (brut imposable moins cotisations salariales), impôt, autres retenues, net à payer ; les
  charges patronales à part. Chaque rubrique est arrondie dans la devise de tenue (au franc en XOF, au centime en
  euros). Une rubrique sans montant n'apparaît pas. Un net négatif arrête le calcul.
- **Données du mois** : salaire mensuel ou taux horaire du contrat (173,33 heures par mois, paramètre général) ;
  prorata calendaire pour une entrée ou une sortie en cours de mois ; congés payés (leur absence et leur indemnité
  s'annulent : le salaire est maintenu) et absences non rémunérées, au prorata des jours du mois dans le décompte du
  type ; pour un salarié soumis au pointage, les heures de sa **feuille validée** (RG-7.1), sans laquelle son bulletin
  ne se calcule pas ; pour un salarié à l'heure, les heures pointées, les heures d'absence maintenues, les jours fériés
  chômés et les jours de mission, payés à son horaire. Ancienneté et parts fiscales sont celles de la fin du mois.
- **Valeurs livrées, à faire confirmer** : heures supplémentaires majorées de 15 % pour les six premières de la semaine,
  de 50 % au-delà, de 75 % les jours de repos et fériés (elles se mesurent par rapport à l'horaire théorique du
  contrat, comme sur la feuille de pointage) ; prime d'ancienneté de 1 % du salaire de base par année à partir de deux
  ans, plafonnée à 25 % ; indemnité de transport de 30 000 F, non soumise ; CNPS retraite 6,3 % et 7,7 % sous
  1 647 315 F, prestations familiales 5 % et accidents du travail 2 % sous 70 000 F (le taux des accidents du travail
  dépend du secteur) ; taxe d'apprentissage 0,4 % et taxe de formation professionnelle continue 1,2 %, dues au FDFP,
  sur le brut imposable (§ 7.6.1) ; barème mensuel de l'ITS de la réforme de 2024 et réduction pour charges de famille de 5 500 F
  par demi-part au-delà d'une part, cinq parts au plus. L'impôt est calculé sur le net imposable, comme la cascade du
  cahier des charges l'indique.
- **Éléments individuels et acomptes** : un élément attache un montant à un salarié pour une rubrique « saisie », sans
  limite de durée ou pour quelques mois. Négatif, il reprend un gain versé à tort (rubrique « Rappel ou reprise de
  salaire ») — c'est ainsi que se régularise une absence connue après la validation de la paie du mois. L'acompte est
  demandé au service RH, versé par la comptabilité et retenu sur la paie du mois choisi ; il n'est pas versé si cette
  retenue ne pourra pas être reprise (paie déjà soumise, salarié sorti, rubrique absente de sa structure).
- **Circuit de la paie** (écran 7.3) : le service RH ouvre la paie du mois, calcule les bulletins (ceux qu'une feuille
  de pointage non validée retient sont listés avec leur motif), contrôle le journal, puis **soumet** la paie ; la
  direction la **valide** — ses bulletins sont figés — ou la renvoie en préparation ; la comptabilité la
  **comptabilise** puis **paie** les salaires. Qui prépare ne valide pas. Un bulletin dont le calcul ne donnerait plus
  le même résultat (acompte versé, absence approuvée, feuille rouverte, situation de famille ou paramètre modifiés
  depuis) bloque la soumission et la validation : il n'est jamais recalculé en silence, le service RH relance le calcul.
- **Écriture de paie** : les charges sont débitées par compte et par imputation du contrat (compte analytique, site,
  zone de collecte) et regroupées, de sorte que le journal analytique ne laisse pas lire un salaire individuel ; les
  cotisations et l'impôt sont crédités aux organismes ; le net est dû au nom de chaque salarié. Le paiement solde et
  lettre chaque dette en un seul mouvement de trésorerie. Acomptes et avances de mission repris par la paie soldent
  leur compte, qui se lettre.
- **Sortie d'un salarié** (RG-7.2) : son dernier bulletin acquiert le mois de sortie puis indemnise les jours de congé
  acquis et non pris, au salaire mensuel divisé par 26 (paramètre général) ; la validation de la paie les retire de son
  compte de congés.
- **États** (§ 7.3.5) : bulletins par période, par établissement ou par collaborateur ; journal des rubriques avec
  leurs bases ; déclarations du mois — cotisations et taxes par organisme (CNPS, FDFP), état nominatif, impôt retenu —
  sur la paie validée ;
  masse salariale et charges de personnel par compte analytique, site et zone.
- **Confidentialité** : la paie du mois et ses états sont ouverts au service RH, à la direction et à la comptabilité ;
  les bulletins et les éléments individuels au service RH et à la direction ; chaque salarié voit ses propres bulletins
  une fois validés. Un responsable d'équipe ne voit pas la paie de ses collaborateurs. Le contrôle de gestion voit la
  masse salariale et le coût des missions, pas les bulletins.
- **Ordre de mission** (§ 7.4.1, 7.4.2) : le collaborateur demande sa mission (le service RH saisit pour un salarié
  sans compte) ; les indemnités prévues — per diem par jour, hébergement par nuit, forfait de transport — viennent du
  **barème** : la ligne de sa catégorie professionnelle, à défaut la ligne commune, pour la destination (quatre zones)
  et la durée la plus longue atteinte. Elles sont arrêtées à la demande. L'avance demandée ne dépasse pas les
  indemnités prévues. Le responsable hiérarchique approuve ; personne n'approuve sa propre mission. Une mission ne
  chevauche ni une autre mission ni une absence du même salarié, et réciproquement.
- **Avance, décompte, régularisation** (§ 7.4.3, RG-7.5) : la comptabilité verse l'avance sur le compte « avances sur
  missions » du salarié. Au retour, le décompte constate les indemnités dues jusqu'à la date de retour effective, en
  charge sur le compte analytique, la zone et la campagne de la mission ; les notes de frais rattachées, une fois
  comptabilisées, s'imputent sur l'avance au lieu d'être remboursées à part. L'écart se régularise par la caisse ou la
  banque, ou par la paie d'un mois (retenue du trop-perçu, ou complément versé avec le salaire) : la mission n'est
  **clôturée** qu'une fois son avance soldée — au décompte s'il tombe juste, à la régularisation, ou quand la paie qui
  la porte est comptabilisée. Une mission dont l'avance est versée ne s'annule qu'en faisant rembourser l'avance.
- **Effets** : les jours d'une mission approuvée n'attendent pas de pointage et ne sont pas des absences (§ 7.2.6) ; le
  calendrier de présence les distingue. Une note de frais ne se rattache qu'à la mission approuvée, pas encore
  décomptée, de son collaborateur ; annulée, la mission rend ses notes au circuit ordinaire.
- **Limites connues** : pas de calcul rétroactif — une absence, un avenant ou un changement de situation connus après
  la validation d'une paie se régularisent par un rappel ou une reprise sur la paie suivante ; un avenant en cours de
  mois s'applique au mois entier ; pas de prêt au personnel avec échéancier (un élément
  borné dans le temps en tient lieu) ; pas de provision pour congés payés ; pas de fichier de virement ni de
  télédéclaration : les états se lisent à l'écran et s'impriment ; pas d'état annuel (DISA, état 301) ; une seule
  avance par mission, dans la devise de tenue ; le véhicule de mission est une immatriculation libre (l'ordre de
  mission d'une tournée du parc automobile reprend celle du véhicule).

### Module 7 — Ressources humaines (troisième livraison : recrutement, formation et carrière)

- **Demande de personnel** (§ 7.5.1, RG-7.6) : tout collaborateur exprime un besoin pour son service (le service RH
  peut la saisir pour lui) : poste, motif, effectif, rémunération prévue, ligne budgétaire (le compte analytique qui
  portera la masse salariale), horaire, type de contrat, date souhaitée, profil recherché. Elle est validée par la
  hiérarchie du demandeur, puis par le service RH, puis par la direction pour une création de poste — toujours — ou
  au-delà d'une masse salariale annuelle de 6 000 000 F (paramètre général). Sans hiérarchie joignable, elle va
  directement au service RH. Personne ne valide sa propre demande. Un refus se motive.
- **Ouverture du poste** : seule une demande approuvée s'ouvre, et seule une demande ouverte reçoit des candidatures
  (RG-7.6). Une création de poste s'ouvre sur le poste créé entre-temps au paramétrage, de la catégorie approuvée.
- **Pipeline des candidatures** (§ 7.5.2) : les étapes se paramètrent (livrées : nouvelle candidature, présélection,
  entretien, test ou mise en situation, proposition) et se franchissent dans l'ordre ; le service RH tient le
  pipeline. Les évaluateurs — le service RH, le demandeur et sa hiérarchie, qui voient les candidatures de leurs
  demandes — notent sur 20 et motivent leur avis. CV et lettre se joignent à la candidature. Un refus se motive (motif
  conservé pour les statistiques) ; un désistement se trace.
- **Proposition et embauche** (§ 7.5.3, RG-7.7) : l'offre fixe le contrat (CDI, ou CDD avec son terme), la rémunération
  — mensuelle ou horaire —, la période d'essai, au plus celle de la catégorie du poste (1 mois pour les employés,
  2 pour les agents de maîtrise, 6 pour les cadres, paramètres modifiables), et la prise de fonction. « Recruter » crée
  la fiche employé à partir de la candidature, sans ressaisie (identité, coordonnées, situation de famille, badge), sous
  la responsabilité du demandeur, et son contrat à mettre en vigueur, avec la fin de la période d'essai. Le poste
  pourvu, les autres candidatures sont closes au motif « poste pourvu ».
- **Prise de fonction** (§ 7.5.4) : déclaration à la CNPS (due dans les huit jours), visite médicale d'embauche (avant
  la fin de la période d'essai), certificat d'aptitude joint au dossier, matériel, accès, référent et plan
  d'intégration. Elle reste **incomplète** tant que le certificat d'aptitude n'est pas joint (RG-7.7) ; une déclaration
  CNPS en retard ou une visite médicale non passée à l'approche de la fin de l'essai sont signalées.
- **États du recrutement** (§ 7.5.6) : demandes par statut, pipeline par poste et par étape, délai moyen (de la
  soumission de la demande à la prise de fonction), registre des embauches, périodes d'essai en cours.
- **Plan de formation** (§ 7.6.1) : chaque action dit son origine (entretien, demande du responsable, obligation
  réglementaire ou de sécurité), son type, ses bénéficiaires — désignés, ou tous les titulaires d'un poste —, la
  compétence développée et le niveau visé, son coût prévu, son compte analytique, son éligibilité au FDFP et le suivi
  du dossier (financement demandé et obtenu).
- **Sessions** (§ 7.6.2, RG-7.8) : organisme, dates, séances, participants ; les présences se relèvent séance par
  séance ; chaque participant reçoit une évaluation à chaud, un résultat (validé, en attente, non acquis) et la
  référence de son attestation, jointe à la session. La validation d'une session **achevée** porte la compétence de
  chaque participant validé au niveau visé — jamais en dessous de son niveau actuel ; un résultat en attente se
  constate plus tard ; « non acquis » ne change rien.
- **Compétences et entretiens** (§ 7.6.3, RG-7.9) : référentiel par famille de métiers, échelle de niveaux
  paramétrable ; la fiche de compétences garde l'historique (formation, entretien, saisie du service RH), le plus
  récent fait foi. L'entretien de carrière vient six mois après la prise de fonction, six mois plus tard, puis chaque
  année ; il se prépare trente jours avant son échéance. Le collaborateur y rédige son auto-évaluation ; son
  responsable (ou le service RH) rédige l'évaluation, donne la note globale (sur 5, paramètre), évalue les compétences
  et fixe les objectifs — jamais l'intéressé. Réalisé, l'entretien met à jour la fiche de compétences ; une action de
  formation peut y être rattachée. Un entretien échu est signalé au responsable et au service RH.
- **États de la formation et de la carrière** (§ 7.6.5) : bilan du plan annuel et taux de réalisation (actions dont
  une session est validée), coûts prévus et réels, heures de formation ; suivi des présences et des certificats par
  collaborateur ; matrice des compétences par service ou par atelier (site d'affectation) ; registre des entretiens
  réalisés, à venir et échus ; contributions au FDFP (taxes des paies validées de l'année) et formations éligibles.
- **Confidentialité** : la prise de fonction, le plan de formation et ses sessions relèvent du service RH (la direction
  les consulte) ; chacun voit ses entretiens, ses formations et ses compétences dans son espace ; un responsable voit
  ceux de son équipe et la matrice de son équipe.
- **Limites connues** : pas de publication sur un site carrière ni de candidature en ligne (le recruteur saisit les
  candidatures reçues) ; une personne qui postule à deux postes a deux candidatures ; la grille d'entretien d'embauche
  se résume à une note et un avis par évaluateur ; le formulaire D1 et le contrat ne s'impriment pas encore ; le coût
  des formations n'est pas comptabilisé par KODE (la facture de l'organisme passe par la comptabilité fournisseurs,
  sur le compte analytique de l'action) ; pas de dossier FDFP généré.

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
  réparties, stocks en inventaire intermittent non régularisés) ; l'écran de clôture de gestion le détaille.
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
- **Limites connues** : pas de graphiques (tableaux uniquement) ; le flux de trésorerie prévisionnel du budget est une approche simplifiée (produits −
  charges − investissements) ; le business plan ne détaille pas le financement au-delà du besoin de campagne saisi.
- **Numérotation** : un document antidaté sur une période précédente reprend la suite de sa période (exemple : une
  écriture de décembre passée après l'extourne du 1ᵉʳ janvier), sans jamais réutiliser un numéro.

### Module 10 — Maintenance des engins et des machines

- **Parc d'équipements** (§ 10.1) : une fiche par équipement — code, désignation, numéro de série, marque, modèle,
  puissance, capacité, année de mise en service, criticité (critique, important, secondaire), centre de coûts (l'axe
  analytique de ses coûts), immobilisation associée (module 3) et temps requis par jour (base de la disponibilité : par
  défaut les postes de l'atelier, huit heures chacun, sinon 24 heures). L'arborescence suit le cahier : site → atelier
  (centre de charge de la production) → ligne → machine → sous-ensemble ; une machine se rattache à son poste de charge
  (module 4) et un sous-ensemble hérite du site, de l'atelier et du centre de coûts de sa machine. Photo, manuels,
  plans, garanties et contrats se joignent à la fiche.
- **Compteurs** : heures de marche, tonnage traité ou cycles, relevés en cumul ; un relevé ne recule pas, ne dépasse
  pas un relevé plus récent et ne se date pas dans le futur.
- **Types de maintenance** (§ 10.2) : préventive systématique (calendrier), préventive conditionnelle (compteur),
  corrective (panne), améliorative (décision), réglementaire (échéance légale) — paramétrables.
- **Plans préventifs** (§ 10.3, RG-10.1) : opération, périodicité en jours, semaines ou mois, ou intervalle de
  compteur ; gamme opératoire, pièces et durée estimée. L'ordre de travail est créé quinze jours avant l'échéance
  (paramètre général), ou dès le relevé qui franchit le seuil — le plan d'un sous-ensemble peut suivre le compteur de sa
  machine. Un seul OT ouvert par plan. L'échéance suivante part de la réalisation (fin de l'intervention, ou relevé à
  la remise en service) ; annuler l'OT d'un plan fait sauter l'occurrence.
- **Demande d'intervention** (§ 10.5) : la production, le laboratoire, les magasins ou la maintenance signalent une
  panne (symptôme, urgence, équipement à l'arrêt). Le responsable maintenance la convertit en ordre de travail — à
  planifier, ou traité en urgence si l'équipement est critique et à l'arrêt — ou la rejette avec un motif. La priorité
  suit la criticité de l'équipement, relevée d'un cran pour une demande urgente.
- **Ordre de travail** (§ 10.4) : planifié par le responsable (technicien, date, fenêtre d'arrêt négociée avec la
  production, pièces réservées), exécuté par l'équipe (début, temps passés, pièces sorties, observations), terminé —
  une panne se documente : cause et remède — puis clôturé par le responsable (validation technique, relevé du
  compteur, échéance suivante du plan) ou renvoyé en exécution. Un OT non démarré s'annule avec un motif. L'équipement
  est « à l'arrêt » de la panne signalée, ou du début de l'arrêt planifié, jusqu'à sa remise en service ; une machine
  l'est aussi quand l'un de ses sous-ensembles l'est, une ligne quand l'une de ses machines l'est.
- **Pièces** (RG-10.2) : la planification réserve les pièces disponibles au magasin du site (son stock, diminué des
  pièces prévues par les OT planifiés ou en cours) ; elles sortent par un bon de sortie magasin (module 2) au centre de
  coûts de l'équipement, qui porte la charge en comptabilité et en analytique. Une pièce indisponible déclenche une
  demande d'achat soumise au circuit du module 2 et met l'OT en attente ; la réception de la commande le libère
  automatiquement, les plus urgents d'abord.
- **Contrats de maintenance** (§ 10.6) : prestataire (un fournisseur du module 2), objet, périmètre dans le parc (un
  équipement et tout ce qui s'y rattache : une ligne couvre ses machines ; ou toute la flotte du parc automobile, pour
  le contrat-cadre d'un garage ou d'un transporteur — voir le module 11), durée, prestation achetée (un article de
  service, qui porte son compte de charge et son centre de coûts), coût à l'intervention ou forfait facturé par mois,
  trimestre ou année, visites périodiques. Préparé par le responsable maintenance, le contrat est signé par la
  direction : la signature vaut approbation des commandes qu'il encadre. Le contrat signé se joint à sa fiche.
- **Trois circuits d'achat** : l'OT se confie à un prestataire tant qu'il n'a pas commencé. (1) Sous un contrat à
  l'intervention qui couvre l'équipement, l'OT émet une demande d'achat pré-remplie avec le prestataire et le tarif du
  contrat ; son approbation (module 2) la convertit en commande, qui suit ensuite la validation habituelle. Sous un
  forfait, rien à commander : l'OT est rattaché au prestataire. (2) Sans contrat, la demande d'achat porte la prestation et,
  le cas échéant, le prestataire pressenti ; approuvée, elle part en appel d'offres, et la commande de l'offre retenue
  met à jour l'OT avec son fournisseur. (3) À l'approche d'une visite prévue au contrat (quinze jours, le paramètre des
  plans préventifs), les achats commandent la visite, sans demande d'achat ; la validation de la commande crée l'OT
  préventif externalisé à la date de la visite, sur le périmètre du contrat (une ligne entière si le contrat la couvre),
  et annonce la suivante. Chaque document référence le précédent ; un OT
  externalisé s'exécute sans technicien ni temps internes exigés ; il ne s'annule plus une fois sa prestation commandée
  (l'annulation retire la demande d'achat encore en attente).
- **De la commande à la comptabilisation** (RG-10.3) : la clôture de l'OT vaut réception de la prestation — elle valide
  le bon de réception de travaux de sa commande, à sa date, ce qui constate la charge (compte 624 « Entretien,
  réparations et maintenance », analytique au centre de coûts de l'équipement) et autorise la facture ; le magasin ne
  peut plus valider ce bon lui-même. La facture se rapproche de la commande et de la réception (module 8) ; au-delà de la
  tolérance (paramètre, 2 %), elle est bloquée jusqu'à la validation du responsable maintenance, qui seul accepte
  l'écart d'une facture de maintenance (la direction le garde pour les autres factures). Le forfait se facture par
  période, depuis la fiche du contrat, rapproché du montant du contrat ; sa charge va au compte et au centre de la
  prestation. Les OT clôturés de la période en sont le justificatif.
- **Coûts et indicateurs** (§ 10.7) : coût de l'OT = main-d'œuvre (heures × coût horaire standard du technicien, figé
  au jour de la saisie) + pièces sorties + sous-traitance (la prestation reçue, au montant facturé une fois la facture
  validée, au prix de la commande jusque-là) ; il se consolide par équipement (avec ce qui s'y rattache), atelier, site et
  période, chaque coût à sa date — la prestation à sa réception, le forfait à la date de sa facture, sur l'équipement du
  contrat. Disponibilité = (temps requis − arrêts) / temps requis ; MTBF = temps de marche /
  nombre de pannes ; MTTR = durée moyenne des réparations ; part du préventif = préventif et réglementaire face au
  correctif, parmi les OT démarrés dans la période ; causes récurrentes des pannes. Réparer ou remplacer : au-delà de la
  valeur nette comptable de l'immobilisation, le coût de maintenance des douze derniers mois signale un remplacement à
  étudier.
- **États** (§ 10.8) : plan de charge (heures estimées par technicien et par semaine, OT ouverts par priorité,
  calendrier préventif, arrêts négociés, disponibilité des postes de charge pour la production), carnet de santé sur la
  fiche machine, coûts, fiabilité, pièces critiques (stock, réservé, disponible, minimum, en commande) avec leur
  demande de réapprovisionnement, suivi des factures de maintenance (rapprochement commande / OT-réception / facture des
  prestations à l'intervention, factures des forfaits avec leurs OT, factures bloquées et validation de l'écart).
- **Rôles** : « Responsable maintenance » (qualification, planification, clôture, plans, paramétrage) et
  « Maintenance » (techniciens : exécution et relevés). La production suit le parc, les OT et le plan de charge ; le
  contrôle de gestion, les coûts et la fiabilité. La direction signe les contrats, les achats commandent les visites
  contractuelles, la comptabilité saisit les factures des forfaits.
- **Limites connues** : la main-d'œuvre est une valorisation de gestion, sans écriture (les salaires sont déjà
  comptabilisés par la paie) ; les compteurs se relèvent à la main ou à la clôture d'un OT, pas encore depuis les
  déclarations de production ; le disponible au magasin est calculé, sans réservation physique ; une commande de
  prestation validée ne s'annule pas (l'avenant et l'annulation du module 2 ne s'appliquent pas aux commandes nées d'un
  ordre de travail) ; un contrat a un
  prestataire, un périmètre et un tarif, sans barème par nature d'intervention ; les visites d'un forfait se planifient
  par un plan préventif, et l'OT se confie alors au prestataire du forfait ; la facture d'un forfait se saisit pour un
  mois (pour un forfait trimestriel ou annuel, le premier mois de la période), rapprochée du montant du forfait.

### Module 11 — Parc automobile

- **Fiche véhicule** (§ 11.1) : immatriculation, type (camion, 4×4, véhicule léger, chariot élévateur, chargeur, engin de
  cour), catégorie d'usage (collecte du fond de tasse, liaison, manutention usine, cour), marque, modèle, châssis, année,
  compteur (kilomètres, ou heures-moteur pour un engin), capacité (charge utile ou capacité de levage), carburant,
  réservoir, consommation de référence, site, centre de coûts, zone de collecte habituelle, immobilisation (module 3),
  criticité et conducteur titulaire, dont l'historique se garde. L'immatriculation s'enregistre en majuscules et ne peut
  être celle d'un autre véhicule ni d'un équipement de l'usine. Le véhicule est aussi un équipement du module 10 :
  l'atelier interne l'entretient avec la même logique que les machines, et ses coûts d'atelier s'y consolident.
- **Documents réglementaires** (§ 11.4) : types paramétrables (concernant tous les véhicules, les véhicules routiers ou les
  engins ; à échéance ou non ; obligatoires ou non ; délai d'alerte, 30 jours par défaut). Le document en vigueur d'un
  type est celui de la dernière échéance ; il est « à renouveler » dans le délai d'alerte, valable jusqu'au soir de son
  échéance, puis « échu ». Un document obligatoire manquant ou échu rend le véhicule non conforme : il ne part plus en
  mission. L'échéancier liste les documents manquants, échus, à renouveler et valides. Le coût
  d'un document à échéance (prime, taxe) se répartit au jour près sur sa validité, d'où l'obligation de saisir son début ;
  celui d'un document sans échéance (frais de carte grise) relève de l'acquisition du véhicule et n'entre pas dans le
  coût de la période.
- **Entretien** (§ 11.2, RG-11.1) : les plans d'entretien de la flotte sont des plans préventifs du module 10 sur le
  compteur du véhicule, avec une anticipation (par exemple 1 000 km avant le seuil d'une vidange) ; le relevé du compteur
  — saisi sur la fiche, ou à chaque plein — crée l'ordre de travail à l'approche du seuil, et l'échéance suivante part
  du relevé à la remise en service. Une panne se signale sur le véhicule ; tant que son arrêt n'est pas levé, il est
  « immobilisé ». Les pièces viennent du magasin.
- **Carburant** (§ 11.3) : un plein à la cuve de l'usine sort le gasoil du magasin sur le véhicule (bon de sortie au
  centre de coûts du véhicule, dans sa zone de collecte, au coût moyen du stock) ; à la carte ou au bon, il se valorise au
  prix payé et se rapproche du relevé de la compagnie ; en espèces, il est remboursé par la note de frais du conducteur.
  Chaque plein relève le compteur (il ne recule pas, ne se date pas dans le futur, ne dépasse pas le réservoir). La
  consommation se mesure d'un plein complet au suivant (les pleins partiels entre deux comptent) ; au-delà de la
  référence du véhicule plus la tolérance (15 %, paramètre), le plein est signalé en dérive.
- **Relevés des cartes carburant** : le fichier de la compagnie (CSV) s'importe ; chaque ligne retrouve son plein (même
  véhicule, même compagnie, plein à la carte ou au bon validé, à un jour près, à 2 % près sur les litres ; à défaut, le
  plus proche en date puis en litres) ; un plein ne se rapproche qu'une fois — une ligne facturée deux fois par la
  compagnie reste à justifier, comme une ligne sans plein saisi ou un plein payé en espèces. Un relevé vide ne se
  rapproche pas, et une même référence de facture ne se facture pas deux fois chez un fournisseur. Rapproché, le relevé
  devient la facture du fournisseur, une ligne par véhicule et par zone de collecte (compte 6053, centre de coûts du
  véhicule, montants de la pompe, TVA à vérifier par la comptabilité avant validation).
- **Coût de revient** (§ 11.6) : carburant (les pleins), entretien et réparations (les ordres de travail : temps passés,
  pièces, prestations), pneumatiques et consommables (sorties du magasin pour le véhicule, hors OT et hors carburant),
  amortissement (les échéances de l'immobilisation), assurance et taxes (les documents, au prorata) — rapportés aux
  kilomètres ou aux heures parcourus d'après les relevés, par véhicule et par catégorie d'usage (dans une catégorie, les
  véhicules au kilomètre et les engins à l'heure forment deux lignes : kilomètres et heures ne s'additionnent pas). Un
  véhicule sorti du parc n'y figure plus que s'il a coûté sur la période.
- **Affectations** (§ 11.5, écran 11.5) : mission (tournée de collecte, livraison interne, transfert vers le port,
  autre), destination et itinéraire, véhicule et conducteur (un salarié du module 7), zone de collecte, centre
  bénéficiaire (par défaut celui de la zone), départ et retour prévus. Au départ, le véhicule doit être en service,
  conforme (aucun document obligatoire manquant ou échu) et non immobilisé, et ni lui ni son conducteur ne peuvent être
  engagés sur une autre mission en cours (RG-11.5) ; le compteur est relevé au départ et au retour. Au retour, les
  kilomètres (ou heures) d'un véhicule dont le coût est une charge indirecte vont, en unités d'œuvre, au centre
  bénéficiaire (module 9). Une mission planifiée s'annule avec son motif.
- **Ordre de mission** (RG-11.6) : une fois la tournée en propre terminée, le bouton Mission génère l'ordre de mission
  du conducteur — véhicule, itinéraire, dates et kilométrage réels — et le soumet au module RH et paie, qui l'approuve
  et calcule les indemnités ; un seul par affectation. Le module 7 peut le refuser (pas de contrat en vigueur, mission
  ou absence qui chevauche) : rien n'est alors créé.
- **Incidents** : accident, sinistre, panne en mission, rattachés à l'affectation, au véhicule et au conducteur (repris
  de l'affectation) ; lieu, circonstances, tiers impliqué, n° de déclaration, coût estimé. Si les dégâts arrêtent le
  véhicule, l'incident émet une demande d'intervention avec arrêt : le véhicule est immobilisé jusqu'à sa réparation.
- **Prestations externes** (§ 11.2.1, RG-11.2, RG-11.3) : l'OT d'un véhicule part toujours en premier ; le gestionnaire
  de flotte (ou le responsable maintenance) le confie à un garage, à sa création ou au diagnostic. Sous contrat-cadre
  (contrat de maintenance de toute la flotte, ou du véhicule, signé par la direction), l'OT appelle directement la
  commande, au tarif du contrat, approuvée par la signature ; sous forfait, rien à commander. Auprès d'un garage
  ponctuel, il génère une demande d'achat déjà approuvée — la qualification de l'OT vaut justification — avec la
  cotation initiale du garage pressenti, que les achats mettent en concurrence avant de commander. L'exécution peut
  démarrer avant ; la clôture exige la commande approuvée et vaut réception (service fait, charge au centre du
  véhicule). Le gestionnaire de flotte conduit les OT de ses véhicules confiés à un garage ; l'atelier garde les siens.
- **Tournées confiées** (RG-11.4) : confiée à un transporteur, la tournée (prestation, transporteur pressenti, sa
  cotation, ou contrat-cadre) se commande selon le même circuit, n'engage ni véhicule ni conducteur de la flotte, peut
  partir dès la commande lancée, et ne se termine que sur sa commande approuvée, qu'elle réceptionne ; elle n'a pas
  d'ordre de mission. Son coût va au centre bénéficiaire (compte 611).
- **Factures des prestations** (RG-11.3) : la facture du garage ou du transporteur est rapprochée de la commande et de
  la réception ; un écart au-delà de la tolérance la bloque et il est signalé à l'acheteur, qui le valide une fois
  justifié (avoir obtenu, travaux supplémentaires acceptés) — ni la comptabilité, ni la direction, ni le responsable
  maintenance ne le valident à sa place. L'écart accepté va au compte d'écart sur achats de la règle de comptabilisation.
- **États** (§ 11.7) : fiche de vie et historique d'entretien, consommation et dérives (30 derniers jours par défaut),
  échéancier des documents, coût de revient (depuis le 1er janvier par défaut), planning des affectations des véhicules
  et des conducteurs (une semaine par défaut), suivi des ordres de mission générés et transmis, suivi des prestations
  externes (achats en cours, commandes à approuver, OT clôturés en attente de facture, factures bloquées) ; alertes de
  l'accueil du gestionnaire et de l'acheteur.
- **Rôles** : « Parc automobile » (le gestionnaire de flotte : véhicules, documents, pleins, relevés, affectations,
  incidents, signalement des pannes, OT de ses véhicules confiés à un garage, contrats-cadres de ses garages et
  transporteurs) ; l'atelier (module 10) crée les plans d'entretien et exécute ses ordres de travail ; les achats mettent
  en concurrence et commandent, et valident l'écart d'une facture du parc ; la direction signe les contrats et approuve
  les commandes ; la comptabilité prépare et valide les factures ; le contrôle de gestion consulte affectations,
  consommation et coûts.
- **Limites connues** : la correspondance d'une ligne de relevé se fait par l'immatriculation ; les sorties du magasin
  sans OT se rattachent au véhicule désigné sur le bon (pneumatiques, lubrifiants) ; un contrat de toute la flotte se
  paie à l'intervention (pas de forfait de flotte) ; une commande d'appel est au tarif du contrat, et l'écart de la
  facture se traite à la réception de celle-ci ; l'engagement d'un véhicule ou d'un conducteur se contrôle au départ
  (deux missions planifiées peuvent se chevaucher) ; l'écart accepté d'une facture n'est pas réimputé au centre du
  véhicule dans le journal analytique (seule la charge reçue l'est).

### Corrections transverses : notifications par courriel et facture normalisée électronique

- **Notifications par courriel**, comme dans les ERP du marché. Chacun règle son adresse et ce qu'il reçoit dans
  « Mes notifications » (en haut de chaque page), et peut s'y envoyer un courriel d'essai :
  - une nouvelle décision l'attend (une tâche de l'accueil dont le nombre augmente) : un courriel liste les nouvelles
    décisions, avec leur lien ;
  - une nouvelle alerte le concerne (alertes de gestion, détention des conteneurs, résultats du laboratoire, stock de
    stickers FNE) : elle est signalée une fois, de nouveau si elle disparaît puis revient ;
  - chaque matin, à l'heure du paramètre « Heure d'envoi du récapitulatif quotidien » (7 h), le récapitulatif de ce
    qui reste à traiter et des alertes en cours ;
  - une décision est prise depuis un écran (approuver, refuser, valider, renvoyer…) sur un document qu'il a soumis, ou
    qu'il a demandé (demande d'achat, note de frais, congé, ordre de mission, demande de personnel, demande
    d'intervention) : il en est informé, avec le motif.
  Le premier relevé retient l'état sans rien envoyer. Les courriels passent par une file d'envoi : un échec est retenté
  au passage suivant (cinq fois au plus) ; Paramétrage → Courriels envoyés (administration) en garde la trace.
- **Facture normalisée électronique (FNE)** : la saisie se fait dans KODE, qui transmet à la plateforme de la DGI selon
  sa « Procédure d'interfaçage des entreprises par API » (mai 2025) : factures locales (modèle B2B avec le NCC du
  client, B2C, B2G), factures export (B2F, avec la devise et le cours), avoirs (par article et quantité de la facture
  d'origine) et décomptes planteurs, transmis comme bordereaux d'achat de produits agricoles (livraisons au prix payé
  et primes ; les avances récupérées et les retenues ne changent pas le prix d'achat). KODE conserve le numéro fiscal,
  le lien de vérification et les identifiants rendus, et les imprime avec le QR code (et le visuel FNE s'il est chargé).
  Un document validé attend sa certification et s'imprime « non certifié » tant qu'il ne l'a pas reçue (modèle de
  certification préalable de la DGI). Le mode se choisit dans Paramétrage → Facture normalisée électronique :
  désactivé, manuel (le document est certifié sur la plateforme web de la DGI et son numéro saisi dans KODE),
  automatique en environnement de test ou en production. En mode automatique, la facture part juste après sa
  validation ; ce qui a échoué (plateforme injoignable, donnée refusée) repart depuis la fiche, depuis Paramétrage →
  Suivi de la certification FNE ou par la commande `certifier_fne`, et peut toujours être saisi à la main. Chaque
  échange est journalisé (Paramétrage → Échanges avec la FNE) ; le solde de stickers est relevé et une alerte prévient
  la comptabilité quand il baisse. Le code de taxe de chaque position fiscale (TVA, TVAB, TVAC, TVAD) et le modèle de
  facturation de chaque client se paramètrent ; un planteur sans courriel ni téléphone reçoit ceux de l'entreprise.
- **Raccorder KODE à la FNE**, selon la procédure de la DGI : inscription de l'entreprise sur l'environnement de test
  (http://54.247.95.108) ; dans KODE, mode « Automatique — environnement de test », établissement et point de vente
  tels que déclarés, clé de test dans `KODE_FNE_API_KEY` ; essais de factures de vente, d'avoirs et de bordereaux ;
  envoi des spécimens à support.fne@dgi.gouv.ci ; après validation, la DGI transmet l'adresse de production et la clé
  apparaît dans l'onglet « Paramétrage » de l'espace FNE : mode « Production », adresse et clé de production. Pour
  essayer sans la DGI : `python manage.py simuler_fne` lance un simulateur (adresse et clé affichées), qui ne
  certifie rien.
- **Limites connues** : la transmission suit la procédure publiée par la DGI et a été éprouvée contre le simulateur,
  pas contre la plateforme elle-même, faute d'accès : les essais en environnement de test restent à faire avec votre
  clé. La plateforme ne certifie que des montants en XOF : une comptabilité tenue dans une autre devise certifie ses
  documents à la main (voir « Devise de tenue de la comptabilité »). Deux points sont à confirmer avec la DGI pendant
  ces essais : les montants d'une facture export (transmis en FCFA au cours de la facture, ou dans sa devise si
  l'option est cochée) et la présentation du bordereau d'achat (primes en articles distincts). Les montants unitaires
  transmis sont arrondis à quatre décimales, si bien que le total certifié d'une facture export peut différer de
  quelques francs de celui de KODE. Un avoir certifié suppose une
  facture d'origine certifiée par la plateforme ; sinon il se certifie sur la plateforme web et son numéro se saisit.
  La FNE ne connaît pas de remise sans reprise de quantité : une erreur de prix se corrige par une annulation et une
  nouvelle facture. L'imputation d'un avoir sur une autre facture n'est pas lettrée automatiquement. Les courriels
  partent au passage de la commande `notifier`, à planifier sur le serveur ; les décisions prises hors des fiches
  (pages de génération, espace personnel) ne préviennent pas le demandeur. Les factures validées avant la mise à jour
  restent hors FNE.

### Corrections des modules 2 à 6

Quinze corrections ont suivi la livraison des onze modules. Chacune s'utilise depuis les écrans et est couverte par
des tests ; la démonstration les montre toutes sauf deux : M2-2, car elle reste en inventaire permanent (les tests
couvrent l'intermittent), et M3-5, qu'on essaie depuis n'importe quelle fiche en service. Le détail est dans les
paragraphes cités. Une base existante se met à jour par `migrate` puis `initialiser` (voir « Mettre à jour une base
existante »).

- **Circuits d'approbation** (socle commun, `core/approbations.py`) : Paramétrage → Circuits d'approbation, une étape
  par rôle, la Direction seule par défaut. Le circuit est figé à la soumission ; rien ne s'exécute avant la dernière
  approbation ; ni le demandeur ni l'auteur de la soumission ne décident de la demande. Il sert aux avenants et aux
  annulations de commandes, et aux annulations d'immobilisations.
- **Module 2 — Achats et stock** :
  - *M2-1* : une commande validée se modifie par un avenant (quantités, prix, lignes nouvelles) ou s'annule pour son
    reste, par une demande approuvée (« Préparer un avenant » ou « Demander l'annulation du reste » sur la commande,
    « Demander l'annulation du reliquat » depuis une réception en attente ; Achats et stock → Avenants de commande
    pour les suivre). Voir « Avenants et annulation des commandes ».
  - *M2-2* : inventaire permanent ou intermittent par famille de stock (achats stockés, fond de tasse, produits finis),
    avec la régularisation et le changement de mode (Achats et stock → Régularisation des stocks). Voir « Mode
    d'inventaire ».
  - *M2-3* : la demande d'achat porte un fournisseur, par défaut le fournisseur générique du paramètre
    `FOURNISSEUR_DEMANDE_ACHAT`. Voir « Demande d'achat ».
- **Module 3 — Immobilisations** (menu Immobilisations) : *M3-1* dépréciation, sa reprise, et réévaluation ; *M3-2*
  amortissement par unités d'œuvre sur le compteur d'une machine du module 10 ; *M3-3* plusieurs factures sur une
  fiche (complément de valeur une fois le bien en service) ; *M3-4* inventaire physique avec l'état des écarts, et
  import en masse du parc existant (modèle téléchargeable, essai dans `exemples/parc_a_importer.xlsx`) ; *M3-5*
  annulation d'une mise en service ou de dotations comptabilisées, par une demande approuvée. Voir « Module 3 —
  Immobilisations ».
- **Module 4 — Production** : *M4-1* la liste des colis et les écrans de la chaîne EUDR préchargent leurs données :
  14 requêtes pour la liste des colis de la démonstration au lieu de 1 188, quel que soit le nombre de colis. Des
  tests tiennent ces budgets de requêtes. Voir « Organisation du code ».
- **Module 5 — Logistique et vente** : *M5-1* les frais logistiques passent commande à leurs prestataires, au tarif
  des contrats logistiques signés par la direction (Logistique et vente → Contrats logistiques) ; seuls le DUS et la
  parafiscalité restent générés aux taux des paramètres généraux, sans commande ; *M5-2* la parafiscalité, comme le
  DUS, va au compte du transitaire du sous-contrat ; *M5-3* le taux du DUS est le paramètre `TAUX_DUS` (1,5 %),
  appliqué au prix de référence CAF du mois (Logistique et vente → Prix de référence CAF) × le poids déclaré à
  l'export. Voir « Frais logistiques » et « DUS et parafiscalité ».
- **Module 6 — Notes de frais** : *M6-1* dépenses en devises, converties au cours saisi, et comptabilité tenue dans la
  devise de la société, choisie à l'installation (Paramétrage → Identité de l'entreprise ; référentiel dans
  Paramétrage → Devises) — voir « Devise de tenue de la comptabilité » ; *M6-2* un justificatif par dépense, exigé
  quand `NDF_JUSTIFICATIF_PAR_LIGNE` vaut OUI ; *M6-3* remboursement en plusieurs fois, la note restant due pour la
  différence (Notes de frais → Remboursements à effectuer). Voir « Module 6 — Notes de frais ».
- **Limites levées** — celles que décrivait la version précédente :
  - une commande validée ne se modifiait ni ne s'annulait ; seul un reliquat s'abandonnait ;
  - le mode d'inventaire ne concernait que les achats stockés ;
  - la demande d'achat se saisissait sans fournisseur ;
  - immobilisations : ni dépréciation, ni réévaluation, ni unités d'œuvre, ni fiche à plusieurs factures, ni
    inventaire physique, ni import en masse ; une mise en service ou une dotation comptabilisée ne s'annulait pas ;
  - tous les frais logistiques étaient générés aux tarifs des paramètres généraux, en attendant le module Achats ;
  - les dépenses des notes de frais étaient en FCFA seulement, les justificatifs joints à la note seulement, et une
    note se remboursait en entier ; la comptabilité était tenue en FCFA seulement.
- **Limites connues**, détaillées dans les paragraphes cités :
  - hors périmètre des corrections : plafonds de dépense par catégorie et indemnités kilométriques ; retour
    fournisseur et annulation d'une facture fournisseur ; amortissement dérogatoire et approche par composants ;
  - la validation des commandes garde son niveau unique (Direction) ; l'avenant et l'annulation ne s'appliquent pas
    aux commandes nées de la maintenance, du parc ou de la logistique, qui se gèrent depuis leur module (une commande
    de prestation validée née d'un ordre de travail ne s'annule pas) ;
  - la devise de tenue ne se change plus après la première écriture ; les montants de paramétrage livrés sont en
    francs CFA ; la FNE ne certifie que des montants en XOF ; les rapports sont dans la devise de tenue seulement ;
  - une opération saisie après un changement de mode d'inventaire suit le nouveau mode, quelle que soit sa date ;
  - une dépréciation, une réévaluation ou un complément de valeur ne s'annulent pas (l'opération inverse corrige) ;
    l'écart de réévaluation se vire en réserves à la main ; le compteur d'un bien amorti en unités d'œuvre ne se
    remplace pas ;
  - le prix de référence CAF se saisit chaque mois ; un contrat logistique tarifie chaque prestation à un prix unique ;
  - une note de frais comptabilisée ne s'annule pas depuis le module, ni un remboursement validé.
