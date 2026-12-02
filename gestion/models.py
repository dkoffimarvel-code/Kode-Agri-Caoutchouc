"""Module 9 — Contrôle de gestion : répartition des charges indirectes, budget, standards, indicateurs."""
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

from core.models import (RUBRIQUES, ZERO, Article, Campagne, CentreCout, Compte, Document, ErreurMetier, Usine,
                         ZoneCollecte, activite_de, devise_societe, en_devise_societe, valider_devise)

MOIS = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre',
        'Décembre']
MOIS_COURTS = ['Janv.', 'Févr.', 'Mars', 'Avr.', 'Mai', 'Juin', 'Juil.', 'Août', 'Sept.', 'Oct.', 'Nov.', 'Déc.']


def fin_de_mois(d):
    return date(d.year + d.month // 12, d.month % 12 + 1, 1) - date.resolution


# ---------------------------------------------------------------- Affectation des coûts (§ 9.1.3)

class UniteOeuvre(models.Model):
    """Unités d'œuvre d'une charge indirecte, saisies au jour le jour par centre principal consommateur."""
    date = models.DateField('Date')
    charge = models.ForeignKey(CentreCout, on_delete=models.PROTECT, related_name='unites_oeuvre',
                               limit_choices_to={'type': 'INDIRECT'}, verbose_name='Charge indirecte')
    centre = models.ForeignKey(CentreCout, on_delete=models.PROTECT, related_name='unites_consommees',
                               limit_choices_to={'type': 'PRINCIPAL'}, verbose_name='Centre consommateur')
    quantite = models.DecimalField('Unités d\'œuvre', max_digits=14, decimal_places=2)
    commentaire = models.CharField('Commentaire', max_length=150, blank=True)

    class Meta:
        verbose_name = 'Unité d\'œuvre'
        verbose_name_plural = 'Unités d\'œuvre'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.date:%d/%m/%Y} — {self.charge.code} → {self.centre.code} : {self.quantite}'

    def clean(self):
        if self.charge_id and self.charge.type != 'INDIRECT':
            raise ValidationError({'charge': 'Les unités d\'œuvre se saisissent sur une charge indirecte à répartir.'})
        if self.centre_id and self.centre.type != 'PRINCIPAL':
            raise ValidationError({'centre': 'Le centre consommateur est un centre principal.'})
        if self.quantite is not None and self.quantite <= 0:
            raise ValidationError({'quantite': 'La quantité doit être positive.'})

    def unite(self):
        return self.charge.unite_oeuvre
    unite.short_description = 'Unité'


class Repartition(Document):
    """Répartition mensuelle d'une charge indirecte : ses clés en %, puis la ventilation de chacun de ses comptes."""
    SOUCHE = 'REP'
    STATUTS = [('CLES', 'Clés calculées'), ('REPARTIE', 'Charges réparties')]
    mois = models.DateField('Mois')
    charge = models.ForeignKey(CentreCout, on_delete=models.PROTECT, related_name='repartitions',
                               verbose_name='Charge indirecte')
    statut = models.CharField('Statut', max_length=8, choices=STATUTS, default='CLES', editable=False)
    montant = models.DecimalField('Montant réparti', max_digits=16, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        verbose_name = 'Répartition de charge indirecte'
        verbose_name_plural = 'Répartitions des charges indirectes'
        ordering = ['-mois', 'charge__code']
        constraints = [models.UniqueConstraint(fields=['mois', 'charge'], name='une_repartition_par_mois_et_charge')]

    def date_numerotation(self):
        return self.mois

    def periode(self):
        return f'{MOIS[self.mois.month - 1]} {self.mois.year}'
    periode.short_description = 'Mois'

    def fin(self):
        return fin_de_mois(self.mois)

    def unites(self):
        return sum((c.unites for c in self.cles.all()), ZERO)
    unites.short_description = 'Unités d\'œuvre du mois'


class CleRepartition(models.Model):
    repartition = models.ForeignKey(Repartition, on_delete=models.CASCADE, related_name='cles')
    centre = models.ForeignKey(CentreCout, on_delete=models.PROTECT, related_name='+', verbose_name='Centre consommateur')
    unites = models.DecimalField('Unités d\'œuvre', max_digits=14, decimal_places=2)
    pourcentage = models.DecimalField('Clé (%)', max_digits=6, decimal_places=2)
    montant = models.DecimalField('Quote-part reçue', max_digits=16, decimal_places=2, default=ZERO)

    class Meta:
        ordering = ['id']


# ---------------------------------------------------------------- Budget (§ 9.2)

class Budget(Document):
    """Version de budget d'un exercice : initial, révisé ou simulation. Validé, il est verrouillé."""
    SOUCHE = 'BUD'
    TYPES = [('INITIAL', 'Budget initial'), ('REVISE', 'Budget révisé'), ('SIMULATION', 'Simulation')]
    STATUTS = [('BROUILLON', 'En préparation'), ('SOUMIS', 'Consolidé — soumis au comité de direction'),
               ('VALIDE_CODIR', 'Validé en comité de direction'), ('VALIDE', 'Validé — verrouillé')]
    annee = models.PositiveSmallIntegerField('Exercice')
    libelle = models.CharField('Libellé', max_length=120)
    type = models.CharField('Version', max_length=10, choices=TYPES, default='INITIAL')
    note_cadrage = models.TextField('Note de cadrage budgétaire', blank=True,
                                    help_text='Objectifs, hypothèses, calendrier, orientations et modalités de suivi fixés '
                                              'par la Direction générale.')
    revision_de = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='revisions',
                                    editable=False, verbose_name='Révision de')
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='BROUILLON', editable=False)
    reference = models.BooleanField('Budget de référence du suivi', default=False, editable=False)
    a_consolider = models.BooleanField('Consolidation à relancer', default=False, editable=False)
    motif_rejet = models.CharField('Motif du rejet', max_length=250, blank=True, editable=False)
    date_validation = models.DateField('Validé le', null=True, blank=True, editable=False)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   editable=False, related_name='+', verbose_name='Validé par')

    class Meta:
        ordering = ['-annee', '-id']

    def __str__(self):
        return f'{self.numero} — {self.libelle}'

    def date_numerotation(self):
        return date(self.annee, 1, 1)

    def modifiable(self):
        return self.statut == 'BROUILLON'

    def verifier_modifiable(self):
        if not self.modifiable():
            raise ErreurMetier(f'Le budget {self.numero} est « {self.get_statut_display()} » : il n\'est plus modifiable. '
                               'Toute évolution passe par une nouvelle version (révision).')

    def delete(self, *args, **kwargs):
        self.verifier_modifiable()
        return super().delete(*args, **kwargs)

    def _total(self, nature):
        return self.lignes.filter(compte__nature=nature).aggregate(t=Sum('montant'))['t'] or ZERO

    def produits(self):
        return self._total('PRODUIT')
    produits.short_description = 'Produits'

    def charges(self):
        return self._total('CHARGE')
    charges.short_description = 'Charges'

    def investissements(self):
        return self._total('BILAN')
    investissements.short_description = 'Investissements'

    def resultat(self):
        return self.produits() - self.charges()
    resultat.short_description = 'Résultat prévisionnel'


class AxesBudget(models.Model):
    """Clé d'une ligne budgétaire (§ 9.2.4) : centre budgétaire × compte général × activité et axes croisés × mois."""
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type': 'PRINCIPAL'}, verbose_name='Centre budgétaire')
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name='+', verbose_name='Compte général')
    activite = models.CharField('Activité', max_length=15, choices=RUBRIQUES, blank=True,
                                help_text='Vide : celle du centre budgétaire, à défaut celle du compte.')
    grade = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                              limit_choices_to={'categorie__in': ('PF', 'DECLASSE')}, verbose_name='Grade')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                              verbose_name='Usine / site')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte')
    mois = models.PositiveSmallIntegerField('Mois', choices=list(enumerate(MOIS, start=1)))
    quantite = models.DecimalField('Quantité', max_digits=16, decimal_places=3, default=ZERO)
    montant = models.DecimalField('Montant', max_digits=18, decimal_places=2, default=ZERO,
                                  help_text='Charges, produits et investissements se saisissent en positif.')

    class Meta:
        abstract = True

    CLE = ('centre_cout', 'compte', 'activite', 'grade', 'usine', 'zone', 'mois')

    def cle(self):
        return {axe: getattr(self, axe) for axe in self.CLE}

    def periode(self):
        return MOIS[self.mois - 1]
    periode.short_description = 'Mois'

    def prix(self):
        return (self.montant / self.quantite).quantize(Decimal('0.01')) if self.quantite else None
    prix.short_description = 'Prix unitaire'


class LigneBudgetDetail(AxesBudget):
    """Couche de détail (§ 9.2.2) : les écritures et écritures articles qui justifient le budget au niveau le plus fin."""
    SOURCES = [('SAISIE', 'Saisie'), ('MAQUETTE', 'Maquette — réalisés'), ('IMPORT', 'Import Excel')]
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name='details', verbose_name='Budget')
    libelle = models.CharField('Libellé', max_length=200)
    article = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                verbose_name='Article')
    prix_unitaire = models.DecimalField('Prix unitaire', max_digits=18, decimal_places=4, default=ZERO)
    source = models.CharField('Origine', max_length=8, choices=SOURCES, default='SAISIE', editable=False)
    annee_source = models.PositiveSmallIntegerField('Exercice des réalisés', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'Ligne de détail du budget'
        verbose_name_plural = 'Budget — couche de détail'
        ordering = ['budget', 'compte__numero', 'mois', 'id']

    def __str__(self):
        return f'{self.budget.numero} — {self.compte.numero} — {self.periode()}'

    def normaliser(self):
        """Activité et montant déduits ; contrôles de la clé (centre principal, quantité × prix = montant)."""
        centre = self.centre_cout
        if centre is not None and centre.type != 'PRINCIPAL':
            raise ValidationError({'centre_cout': 'Le budget se construit sur les centres principaux : une charge indirecte '
                                                  'se budgète dans les centres qui la consomment.'})
        attendue = activite_de(self.compte, centre)
        if self.compte.nature == 'BILAN':
            if not self.compte.immobilisation():
                raise ValidationError({'compte': 'Un budget porte sur des comptes de charges, de produits ou '
                                                 'd\'immobilisations (classe 2), pas sur un autre compte de bilan.'})
            self.activite = ''                          # investissement : hors compte de résultat
        elif centre is not None and centre.activite and self.activite not in ('', centre.activite):
            raise ValidationError({'activite': f'Le centre {centre.code} relève de l\'activité '
                                               f'« {centre.get_activite_display()} ».'})
        else:
            self.activite = self.activite or attendue
        calcule = (Decimal(self.quantite) * Decimal(self.prix_unitaire)).quantize(Decimal('0.01'))
        if calcule and not self.montant:
            self.montant = calcule
        elif calcule and abs(calcule - self.montant) > 1:
            raise ValidationError({'montant': f'Quantité × prix unitaire = {calcule} : le montant saisi ne correspond pas.'})

    def clean(self):
        if self.compte_id:
            self.normaliser()

    def save(self, *args, **kwargs):
        self.budget.verifier_modifiable()
        self.normaliser()
        super().save(*args, **kwargs)
        Budget.objects.filter(pk=self.budget_id).update(a_consolider=True)

    def delete(self, *args, **kwargs):
        self.budget.verifier_modifiable()
        Budget.objects.filter(pk=self.budget_id).update(a_consolider=True)
        return super().delete(*args, **kwargs)


class LigneBudget(AxesBudget):
    """Couche consolidée (§ 9.2.2) : les détails agrégés par clé et mensualisés. C'est elle que suit le contrôle de gestion."""
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name='lignes', verbose_name='Budget')

    class Meta:
        verbose_name = 'Ligne budgétaire consolidée'
        verbose_name_plural = 'Budget — couche consolidée'
        ordering = ['compte__numero', 'mois', 'id']


class AnalyseEcart(models.Model):
    """Commentaire d'un écart significatif et plan d'action associé (§ 9.2.6)."""
    STATUTS = [('OUVERT', 'Plan d\'action en cours'), ('CLOS', 'Clos')]
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name='analyses', verbose_name='Budget')
    mois = models.PositiveSmallIntegerField('Mois analysé', choices=list(enumerate(MOIS, start=1)))
    activite = models.CharField('Activité', max_length=15, choices=RUBRIQUES)
    compte = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                               verbose_name='Compte général')
    ecart = models.DecimalField('Écart constaté', max_digits=18, decimal_places=2, default=ZERO)
    commentaire = models.TextField('Analyse de l\'écart')
    plan_action = models.TextField('Plan d\'action', blank=True)
    responsable = models.CharField('Responsable', max_length=100, blank=True)
    echeance = models.DateField('Échéance', null=True, blank=True)
    statut = models.CharField('Statut', max_length=6, choices=STATUTS, default='OUVERT')

    class Meta:
        verbose_name = 'Analyse d\'écart'
        verbose_name_plural = 'Analyses d\'écarts et plans d\'action'
        ordering = ['-budget__annee', '-mois', 'activite']

    def __str__(self):
        return f'{self.get_activite_display()} — {MOIS[self.mois - 1]} {self.budget.annee}'


class BonCapex(Document):
    """Bon à budgétiser (§ 9.2.3) : la dotation d'un investissement approuvé, support de son engagement et de son suivi."""
    SOUCHE = 'CPX'
    STATUTS = [('BROUILLON', 'À approuver'), ('APPROUVE', 'Approuvé — en exécution'), ('CLOTURE', 'Clôturé')]
    budget = models.ForeignKey(Budget, on_delete=models.PROTECT, related_name='bons_capex',
                               limit_choices_to={'statut': 'VALIDE'}, verbose_name='Budget validé')
    libelle = models.CharField('Investissement', max_length=200)
    nature = models.CharField('Nature de l\'immobilisation', max_length=120, blank=True)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name='+', limit_choices_to={'numero__startswith': '2'},
                               verbose_name='Compte d\'immobilisation')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Usine / site')
    dotation = models.DecimalField('Dotation', max_digits=18, decimal_places=2)
    periode = models.DateField('Période prévue')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Bon à budgétiser (CAPEX)'
        verbose_name_plural = 'Bons à budgétiser (CAPEX)'
        ordering = ['-periode', '-id']

    def __str__(self):
        return f'{self.numero} — {self.libelle}'

    def date_numerotation(self):
        return self.periode

    def clean(self):
        if self.budget_id and self.budget.statut != 'VALIDE':
            raise ValidationError({'budget': 'Les bons à budgétiser se planifient sur un budget validé.'})
        if self.compte_id and not self.compte.immobilisation():
            raise ValidationError({'compte': 'Un investissement s\'impute sur un compte d\'immobilisation (classe 2).'})
        if self.dotation is not None and self.dotation <= 0:
            raise ValidationError({'dotation': 'La dotation doit être positive.'})

    def engage(self):
        """Commandes validées rattachées au bon, dans la devise de la société."""
        return sum((c.total_fcfa() for c in self.commandes.filter(statut__in=('VALIDEE', 'SOLDEE'))), ZERO)
    engage.short_description = 'Engagé'

    def realise(self):
        """Factures fournisseurs validées sur ces commandes, dans la devise de la société, hors taxes."""
        from compta.models import LigneFacture
        lignes = LigneFacture.objects.filter(ligne_reception__reception__commande__bon_capex=self,
                                             facture__statut__in=('VALIDEE', 'PAYEE')).select_related('facture')
        return sum((en_devise_societe(l.montant(), l.facture.taux_change) for l in lignes), ZERO)
    realise.short_description = 'Réalisé'

    def disponible(self):
        return self.dotation - self.engage()
    disponible.short_description = 'Disponible'


# ---------------------------------------------------------------- Coûts standards et indicateurs (§ 9.3, 9.5.1)

class CoutStandard(models.Model):
    """Coûts standards d'une campagne, définis à son ouverture : matière, usinage, logistique, structure."""
    campagne = models.OneToOneField(Campagne, on_delete=models.CASCADE, related_name='standard', verbose_name='Campagne')
    prix_fdt = models.DecimalField('Prix d\'achat du fond de tasse (F par kg humide)', max_digits=12, decimal_places=2)
    rendement = models.DecimalField('Rendement usinage (%)', max_digits=5, decimal_places=2,
                                    help_text='Kilos de caoutchouc produits pour 100 kg de fond de tasse traités.')
    usinage = models.DecimalField('Coût d\'usinage (F par kg produit)', max_digits=12, decimal_places=2)
    mise_a_fob = models.DecimalField('Frais de mise à FOB (F par kg vendu)', max_digits=12, decimal_places=2)
    frais_vente = models.DecimalField('Autres frais sur vente (F par kg vendu)', max_digits=12, decimal_places=2, default=ZERO)
    administratif = models.DecimalField('Frais administratifs (F par kg vendu)', max_digits=12, decimal_places=2, default=ZERO)

    class Meta:
        verbose_name = 'Coûts standards'
        verbose_name_plural = 'Coûts standards par campagne'
        ordering = ['-campagne__date_debut']

    def __str__(self):
        return f'Standards — {self.campagne}'

    def clean(self):
        if self.rendement is not None and not 0 < self.rendement <= 100:
            raise ValidationError({'rendement': 'Le rendement est un pourcentage entre 0 et 100.'})

    def matiere(self):
        return (self.prix_fdt * 100 / self.rendement).quantize(Decimal('0.01'))
    matiere.short_description = 'Matière (F par kg produit)'

    def cout_production(self):
        return self.matiere() + self.usinage
    cout_production.short_description = 'Coût de production'

    def cout_fob(self):
        return self.cout_production() + self.mise_a_fob
    cout_fob.short_description = 'Coût de revient FOB'

    def cout_commercial(self):
        return self.cout_fob() + self.frais_vente

    def cout_complet(self):
        return self.cout_commercial() + self.administratif
    cout_complet.short_description = 'Coût complet'


class Indicateur(models.Model):
    """Cible et seuil d'alerte d'un indicateur clé du tableau de bord (§ 9.3)."""
    # code : (libellé, unité — {devise} y devient le symbole de la devise de tenue —, l'alerte se déclenche au-dessus du
    # seuil ?, définition)
    DEFINITIONS = {
        'COUT_FOB': ('Coût de revient FOB', '{devise}/kg', True, 'Cascade matière + usinage + mise à FOB'),
        'MARGE': ('Marge nette', '%', False, '(Prix de vente − coût complet) / prix de vente'),
        'RENDEMENT': ('Rendement usinage', '%', False, 'Tonnage produit / tonnage de fond de tasse traité'),
        'USINAGE': ('Coût d\'usinage', '{devise}/kg', True, 'Charges de transformation / tonnage produit'),
        'ECART_BUDGET': ('Écart budgétaire global', '%', True, '(Réalisé − budget) / budget, sur les charges, en cumul'),
        'TRESORERIE': ('Trésorerie nette', '{devise}', False, 'Position consolidée des comptes de trésorerie'),
        'COUVERTURE': ('Couverture de trésorerie', 'jours', False,
                       'Trésorerie nette / décaissement quotidien moyen des 90 derniers jours'),
    }
    code = models.CharField('Indicateur', max_length=15, unique=True, choices=[(c, d[0]) for c, d in DEFINITIONS.items()])
    cible = models.DecimalField('Cible', max_digits=18, decimal_places=2, null=True, blank=True)
    seuil = models.DecimalField('Seuil d\'alerte', max_digits=18, decimal_places=2, null=True, blank=True)

    class Meta:
        verbose_name = 'Indicateur clé'
        verbose_name_plural = 'Indicateurs clés — cibles et seuils d\'alerte'
        ordering = ['id']

    def __str__(self):
        return self.get_code_display()

    def unite(self):
        return unite_indicateur(self.code)
    unite.short_description = 'Unité'

    def sens(self):
        return 'Alerte au-dessus du seuil' if self.DEFINITIONS[self.code][2] else 'Alerte en dessous du seuil'
    sens.short_description = 'Déclenchement'

    def definition(self):
        return self.DEFINITIONS[self.code][3]
    definition.short_description = 'Définition'


def unite_indicateur(code, symbole=None):
    """L'unité d'un indicateur clé, dans la devise de tenue : « €/kg », « FCFA », « % »."""
    return Indicateur.DEFINITIONS[code][1].replace('{devise}', symbole or devise_societe().symbole)


# ---------------------------------------------------------------- Business plan pluriannuel (§ 9.2.5)

class BusinessPlan(models.Model):
    """Projection sur trois à cinq ans : cadre du budget annuel et support des simulations de scénarios."""
    libelle = models.CharField('Libellé', max_length=120)
    devise = models.CharField('Devise des prix de vente', max_length=3, default='USD', validators=[valider_devise])
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8)
    indexation_fdt = models.DecimalField('Indexation du fond de tasse sur le cours (%)', max_digits=5, decimal_places=2,
                                         default=ZERO, help_text='Part d\'une variation du cours de vente répercutée sur le '
                                                                 'prix d\'achat du fond de tasse dans les scénarios.')
    marge_cible = models.DecimalField('Marge nette cible (%)', max_digits=5, decimal_places=2, null=True, blank=True)
    commentaire = models.TextField('Hypothèses et commentaires', blank=True)

    class Meta:
        verbose_name = 'Business plan'
        verbose_name_plural = 'Business plans'
        ordering = ['-id']

    def __str__(self):
        return self.libelle


class AnneePlan(models.Model):
    plan = models.ForeignKey(BusinessPlan, on_delete=models.CASCADE, related_name='annees', verbose_name='Business plan')
    annee = models.PositiveSmallIntegerField('Année')
    tonnage_fdt = models.DecimalField('Fond de tasse collecté (kg)', max_digits=16, decimal_places=0)
    rendement = models.DecimalField('Rendement usinage (%)', max_digits=5, decimal_places=2)
    prix_fdt = models.DecimalField('Prix du fond de tasse (F par kg)', max_digits=12, decimal_places=2)
    usinage_variable = models.DecimalField('Usinage variable (F par kg produit)', max_digits=12, decimal_places=2)
    usinage_fixe = models.DecimalField('Usinage — charges fixes annuelles', max_digits=18, decimal_places=0, default=ZERO)
    mise_a_fob = models.DecimalField('Mise à FOB (F par kg)', max_digits=12, decimal_places=2)
    frais_vente = models.DecimalField('Autres frais sur vente (F par kg)', max_digits=12, decimal_places=2, default=ZERO)
    administratif = models.DecimalField('Frais administratifs annuels', max_digits=18, decimal_places=0, default=ZERO)
    investissements = models.DecimalField('Investissements', max_digits=18, decimal_places=0, default=ZERO,
                                          help_text='Capacité d\'usinage, séchage…')
    financement_campagne = models.DecimalField('Financement de campagne', max_digits=18, decimal_places=0, default=ZERO,
                                               help_text='Crédit de campagne à mobiliser pour les achats de matière.')

    class Meta:
        verbose_name = 'Année du business plan'
        verbose_name_plural = 'Années du business plan'
        ordering = ['annee']
        constraints = [models.UniqueConstraint(fields=['plan', 'annee'], name='une_annee_par_plan')]

    def __str__(self):
        return f'{self.plan.libelle} — {self.annee}'

    def mix(self):
        return ' · '.join(f'{v.grade.code} {v.part:.0f} %' for v in self.volumes.all()) or '—'
    mix.short_description = 'Volumes par grade'


class VolumePlan(models.Model):
    annee_plan = models.ForeignKey(AnneePlan, on_delete=models.CASCADE, related_name='volumes')
    grade = models.ForeignKey(Article, on_delete=models.PROTECT, related_name='+', verbose_name='Grade',
                              limit_choices_to={'categorie__in': ('PF', 'DECLASSE')})
    part = models.DecimalField('Part de la production (%)', max_digits=5, decimal_places=2)
    prix_vente = models.DecimalField('Prix de vente FOB (devise par tonne)', max_digits=12, decimal_places=2)

    class Meta:
        ordering = ['grade__code']
        constraints = [models.UniqueConstraint(fields=['annee_plan', 'grade'], name='un_grade_par_annee_de_plan')]
