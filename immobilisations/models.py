"""Module 3 — Gestion des immobilisations : catégories, parc, tableaux d'amortissement, sorties."""
from datetime import date as date_type, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.models import (ZERO, CentreCout, Compte, CompteTresorerie, DemandeApprouvable, Document, Ecriture, ErreurMetier,
                         Tiers, Usine, param_texte, periode_ouverte)
from .plan import coefficient_degressif, echeancier, fin_de_mois, prorata

METHODES = [('LINEAIRE', 'Linéaire'), ('DEGRESSIF', 'Dégressif'), ('UNITES', 'Unités d\'œuvre')]
MONTANT = DecimalField(max_digits=18, decimal_places=2)


def fcfa(montant):
    return f'{montant:,.0f}'.replace(',', '\u202f')


def somme_de(modele, champ='montant', **filtres):
    """Sous-requête : somme d'un champ des lignes d'un modèle rattachées à la fiche ; zéro s'il n'y en a pas."""
    lignes = modele.objects.filter(immobilisation=OuterRef('pk'), **filtres).order_by() \
        .values('immobilisation').annotate(t=Sum(champ)).values('t')
    return Coalesce(Subquery(lignes, output_field=MONTANT), Value(ZERO), output_field=MONTANT)


def sommes_des_evenements():
    """Les sommes dont découlent les valeurs d'une fiche (§ 5.3.1), par nom d'annotation."""
    return {'somme_complements': somme_de(ComplementValeur),
            'somme_dotations': somme_de(EcheanceAmortissement, statut='COMPTABILISEE'),
            'somme_depreciations': somme_de(DepreciationImmobilisation, statut='VALIDEE', sens='DOTATION'),
            'somme_reprises': somme_de(DepreciationImmobilisation, statut='VALIDEE', sens='REPRISE'),
            'somme_ecarts': somme_de(ReevaluationImmobilisation, 'ecart', statut='VALIDEE'),
            'somme_elimines': somme_de(ReevaluationImmobilisation, 'amortissements_elimines', statut='VALIDEE')}


class ImmobilisationQuerySet(models.QuerySet):
    def avec_valeurs(self):
        """Annote les sommes des événements de chaque fiche : une liste lit leurs valeurs sans requête par fiche."""
        return self.annotate(**sommes_des_evenements())


class Regles(models.Model):
    """Règles d'amortissement et comptes : portés par la catégorie, hérités puis modifiables sur chaque fiche (§ 3.1)."""
    methode = models.CharField('Méthode d\'amortissement', max_length=9, choices=METHODES, blank=True)
    duree = models.PositiveSmallIntegerField('Durée d\'utilité (années)', null=True, blank=True)
    coefficient = models.DecimalField('Coefficient dégressif', max_digits=4, decimal_places=2, null=True, blank=True,
                                      help_text='Vide : 1,5 jusqu\'à 4 ans, 2 pour 5 ou 6 ans, 2,5 au-delà.')
    compte_immobilisation = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                              limit_choices_to={'numero__startswith': '2'},
                                              verbose_name='Compte d\'immobilisation')
    compte_en_cours = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                        limit_choices_to={'numero__startswith': '2'},
                                        verbose_name='Compte d\'immobilisation en cours',
                                        help_text='S\'il est renseigné, l\'acquisition y attend la mise en service.')
    compte_amortissement = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                             limit_choices_to={'nature': 'BILAN'},
                                             verbose_name='Compte d\'amortissement cumulé')
    compte_dotation = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                        limit_choices_to={'nature': 'CHARGE'}, verbose_name='Compte de dotation')
    compte_depreciation = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                            limit_choices_to={'numero__startswith': '29'},
                                            verbose_name='Compte de dépréciation',
                                            help_text='Crédité par une dépréciation du bien, débité par sa reprise (§ 5.3.2).')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    verbose_name='Compte analytique',
                                    help_text='Centre de coûts qui reçoit la dotation : il la rattache à une activité, '
                                              'ou la fait répartir s\'il s\'agit d\'une charge indirecte.')

    class Meta:
        abstract = True

    REGLES = ('methode', 'duree', 'coefficient', 'compte_immobilisation', 'compte_en_cours', 'compte_amortissement',
              'compte_dotation', 'compte_depreciation', 'centre_cout')

    def controler_regles(self):
        erreurs = {}
        if not self.methode:
            erreurs['methode'] = 'Choisissez la méthode d\'amortissement.'
        if not self.duree and self.methode != 'UNITES':          # en unités d'œuvre, les relevés font l'amortissement
            erreurs['duree'] = 'La durée d\'utilité est d\'au moins un an.'
        for champ in ('compte_immobilisation', 'compte_amortissement', 'compte_dotation'):
            if getattr(self, f'{champ}_id') is None:
                erreurs[champ] = 'Ce compte est obligatoire.'
        if self.coefficient is not None and self.coefficient < 1:
            erreurs['coefficient'] = 'Le coefficient dégressif est au moins égal à 1.'
        if erreurs:
            raise ValidationError(erreurs)

    def taux(self):
        """Taux annuel appliqué, en % : linéaire, ou linéaire × coefficient en dégressif."""
        if not self.duree or self.methode == 'UNITES':
            return None
        coefficient = (self.coefficient or coefficient_degressif(self.duree)) if self.methode == 'DEGRESSIF' else 1
        return (Decimal(100) * coefficient / self.duree).quantize(Decimal('0.01'))
    taux.short_description = 'Taux annuel (%)'


class CategorieImmobilisation(Regles):
    """Écran 3.1c — la catégorie porte les règles par défaut des immobilisations qui lui sont rattachées."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    creation_automatique = models.BooleanField(
        'Création automatique depuis la facture fournisseur', default=True,
        help_text='Une ligne de facture marquée immobilisable dans cette catégorie crée sa fiche à la validation.')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Catégorie d\'immobilisations'
        verbose_name_plural = 'Catégories d\'immobilisations'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        self.controler_regles()


class Immobilisation(Regles, Document):
    """Écran 3.1 — fiche d'une immobilisation, de l'acquisition à la sortie."""
    SOUCHE = 'IMM'
    STATUTS = [('BROUILLON', 'À mettre en service'), ('EN_SERVICE', 'En service'), ('CEDEE', 'Cédée'),
               ('REBUT', 'Mise au rebut')]
    FIGES = ('categorie', 'valeur', 'date_mise_en_service', 'amortissements_anterieurs', 'date_reprise', 'methode', 'duree',
             'coefficient', 'compte_immobilisation', 'compte_en_cours', 'compte_amortissement', 'compte_dotation',
             'compte_depreciation', 'compteur', 'releve_depart', 'unites_prevues')
    designation = models.CharField('Désignation', max_length=150)
    categorie = models.ForeignKey(CategorieImmobilisation, on_delete=models.PROTECT, related_name='immobilisations',
                                  verbose_name='Catégorie')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Site')
    localisation = models.CharField('Atelier, ligne ou emplacement', max_length=100, blank=True)
    numero_serie = models.CharField('N° de série constructeur', max_length=60, blank=True)
    fournisseur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    verbose_name='Fournisseur')
    bon_capex = models.ForeignKey('gestion.BonCapex', null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='immobilisations', verbose_name='Bon à budgétiser (CAPEX)')
    date_acquisition = models.DateField('Date d\'acquisition')
    valeur = models.DecimalField('Valeur d\'acquisition (hors taxes)', max_digits=18, decimal_places=2)
    date_mise_en_service = models.DateField('Date de mise en service', null=True, blank=True)
    amortissements_anterieurs = models.DecimalField(
        'Amortissements antérieurs', max_digits=18, decimal_places=2, default=ZERO,
        help_text='Immobilisation existante reprise en cours de vie : cumul déjà amorti à la date de reprise.')
    date_reprise = models.DateField('Date de reprise', null=True, blank=True,
                                    help_text='Date à partir de laquelle l\'ERP calcule et comptabilise les dotations.')
    compteur = models.ForeignKey('maintenance.Compteur', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='immobilisations', verbose_name='Compteur des unités d\'œuvre',
                                 help_text='Unités d\'œuvre : le compteur d\'un équipement relié à la fiche (fiche machine ou '
                                           'véhicule) ; ses relevés font les dotations.')
    releve_depart = models.DecimalField('Relevé de départ', max_digits=12, decimal_places=1, null=True, blank=True,
                                        help_text='Valeur du compteur au début de l\'amortissement ; un relevé du compteur à '
                                                  'cette date l\'emporte.')
    unites_prevues = models.DecimalField('Unités d\'œuvre prévues', max_digits=12, decimal_places=1, null=True, blank=True,
                                         help_text='Unités que le bien doit fournir à partir du relevé de départ (pour une '
                                                   'reprise, celles qui restent à fournir) : elles répartissent sa valeur.')
    compte_acquisition = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                           editable=False, verbose_name='Compte débité à l\'acquisition')
    import_parc = models.ForeignKey('ImportParc', null=True, blank=True, on_delete=models.PROTECT, related_name='immobilisations',
                                    editable=False, verbose_name='Import du parc existant')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    base_plan = models.DecimalField('Base du plan en cours', max_digits=18, decimal_places=2, null=True, blank=True,
                                    editable=False, help_text='Valeur nette à amortir depuis le dernier recalcul du plan.')
    date_effet_plan = models.DateField('Plan recalculé à partir du', null=True, blank=True, editable=False)

    objects = ImmobilisationQuerySet.as_manager()

    class Meta:
        verbose_name = 'Immobilisation'
        verbose_name_plural = 'Immobilisations'
        ordering = ['-id']

    def __str__(self):
        return f'{self.numero} — {self.designation}'

    def heriter(self):
        """Règles laissées vides : celles de la catégorie, tant que la fiche n'est pas en service. Le compte de
        dépréciation fait exception : vide, il reprend celui de la catégorie à tout moment, puisqu'aucun solde 29x n'existe
        sans lui ; une catégorie créée par l'utilisateur le reçoit souvent après la mise en service de ses fiches."""
        for regle in self.REGLES if self.statut == 'BROUILLON' else ('compte_depreciation',):
            if getattr(self, regle) in (None, ''):
                setattr(self, regle, getattr(self.categorie, regle))

    def clean(self):
        if not self.categorie_id:
            return
        self.heriter()
        self.controler_regles()
        erreurs = {}
        if self.valeur is not None and self.valeur <= 0:
            erreurs['valeur'] = 'La valeur d\'acquisition doit être positive.'
        anterieurs = self.amortissements_anterieurs or ZERO
        if anterieurs < 0 or (self.valeur is not None and anterieurs > self.valeur):
            erreurs['amortissements_anterieurs'] = 'Les amortissements antérieurs sont compris entre zéro et la valeur d\'acquisition.'
        if anterieurs and not self.date_reprise:
            erreurs['date_reprise'] = 'Indiquez la date de reprise à laquelle ce cumul est arrêté.'
        if self.date_reprise and self.date_mise_en_service and self.date_reprise < self.date_mise_en_service:
            erreurs['date_reprise'] = 'La reprise ne peut pas précéder la mise en service.'
        if self.methode == 'UNITES' and not (self.unites_prevues and self.unites_prevues > 0):
            erreurs['unites_prevues'] = 'Indiquez les unités d\'œuvre que le bien doit fournir : elles répartissent sa valeur.'
        if self.releve_depart is not None and self.releve_depart < 0:
            erreurs['releve_depart'] = 'Le relevé de départ est positif.'
        if self.compteur_id and (self.pk is None or self.compteur.equipement.immobilisation_id != self.pk):
            erreurs['compteur'] = ('Ce compteur n\'est pas celui d\'un équipement relié à cette immobilisation : reliez la fiche '
                                   'machine (ou le véhicule) à la fiche, puis choisissez l\'un de ses compteurs.')
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        self.heriter()
        ancienne = Immobilisation.objects.filter(pk=self.pk).first() if self.pk else None
        if ancienne and ancienne.compte_acquisition_id and ancienne.valeur != self.valeur:
            raise ErreurMetier(f'{self.numero} vient d\'une facture fournisseur : sa valeur d\'acquisition est celle que la '
                               'facture a portée à l\'actif.')
        # Seul un compte de dépréciation encore vide peut être renseigné sur une fiche en service (`heriter`).
        figes = [c for c in self.FIGES if c != 'compte_depreciation' or (ancienne and ancienne.compte_depreciation_id)]
        if ancienne and ancienne.statut != 'BROUILLON' and any(getattr(ancienne, c) != getattr(self, c) for c in figes):
            raise ErreurMetier(f'{self.numero} est {self.get_statut_display().lower()} : sa valeur, ses dates et ses règles '
                               'd\'amortissement sont figées. Seul son rattachement (site, compte analytique, '
                               'emplacement) reste modifiable.')
        super().save(*args, **kwargs)

    def plan(self, arret=None):
        """Échéancier calculé d'après la fiche (§ 3.2) ; après un événement, le reste du plan recalculé depuis
        `date_effet_plan` sur `base_plan` (§ 5.3.1). `arret` l'interrompt à une date de sortie. En unités d'œuvre, pas
        d'échéancier d'avance : les dotations suivent les relevés du compteur (`dotations_unites`)."""
        if self.methode == 'UNITES':
            return []
        if self.date_effet_plan:
            return echeancier(self.base_plan, self.duree, self.methode, self.date_mise_en_service, self.coefficient, 0,
                              self.date_effet_plan, arret)
        return echeancier(self.valeur_brute(), self.duree, self.methode, self.date_mise_en_service, self.coefficient,
                          self.amortissements_anterieurs, self.date_reprise, arret)

    # ---- Valeurs de la fiche (§ 5.3.1) : elles découlent de ses événements. Chaque méthode accepte les sommes déjà
    # lues (`sommes()`), pour qu'un calcul qui en enchaîne plusieurs ne les relise pas.

    def sommes(self):
        """Sommes des événements de la fiche : celles annotées par `avec_valeurs()`, sinon lues en une requête."""
        noms = list(sommes_des_evenements())
        if all(hasattr(self, nom) for nom in noms):
            return {nom: getattr(self, nom) for nom in noms}
        if self.pk is None:
            return dict.fromkeys(noms, ZERO)
        return Immobilisation.objects.filter(pk=self.pk).annotate(**sommes_des_evenements()).values(*noms).get()

    def valeur_brute(self, sommes=None):
        """Valeur d'acquisition, compléments de valeur et réévaluations (écart moins amortissements éliminés)."""
        sommes = sommes or self.sommes()
        return self.valeur + sommes['somme_complements'] + sommes['somme_ecarts'] - sommes['somme_elimines']
    valeur_brute.short_description = 'Valeur brute'

    def depreciation(self, sommes=None):
        """Solde des dépréciations validées : dotations moins reprises."""
        sommes = sommes or self.sommes()
        return sommes['somme_depreciations'] - sommes['somme_reprises']
    depreciation.short_description = 'Dépréciation'

    def amortissements_cumules(self, sommes=None):
        """Amortissements antérieurs et dotations passées en comptabilité ; un bien sorti du parc l'est en entier."""
        sommes = sommes or self.sommes()
        if self.statut in ('CEDEE', 'REBUT'):
            return self.valeur_brute(sommes) - self.depreciation(sommes)
        return self.amortissements_anterieurs + sommes['somme_dotations'] - sommes['somme_elimines']
    amortissements_cumules.short_description = 'Amortissements cumulés'

    def vnc(self, sommes=None):
        sommes = sommes or self.sommes()
        return self.valeur_brute(sommes) - self.amortissements_cumules(sommes) - self.depreciation(sommes)
    vnc.short_description = 'Valeur nette comptable'

    def valeur_nette_au(self, jour):
        """Valeur nette comptable à cette date : celle comptabilisée, moins les dotations prévues jusqu'à la fin de son
        mois (le mois d'un événement est doté sur le plan d'avant, le plan recalculé part du mois suivant)."""
        fin = fin_de_mois(jour.year, jour.month)
        return self.vnc() - (self.echeances.filter(statut='PREVUE', date__lte=fin).aggregate(t=Sum('montant'))['t'] or ZERO)

    # ---- Événements datés d'une fiche en service : dépréciation, réévaluation (§ 5.3.2, § 5.3.3)

    def dotations_a_jour(self, jour):
        """Les échéances datées jusqu'à ce jour sont-elles toutes comptabilisées ? En unités d'œuvre, aucune dotation ne
        doit rester due sur les relevés des mois qui précèdent celui de ce jour."""
        if self.echeances.filter(statut='PREVUE', date__lte=jour).exists():
            return False
        return self.methode != 'UNITES' or not self.dotations_unites(jour.replace(day=1) - timedelta(days=1))

    def controler_evenement(self, jour, nature):
        """Contrôles communs aux événements datés du bien ; lève ValidationError. `nature` : « dépréciation »…"""
        if self.statut != 'EN_SERVICE':
            raise ValidationError(f'{self.numero} n\'est pas en service : {self.get_statut_display().lower()}.')
        debut = self.date_reprise or self.date_mise_en_service
        if jour > timezone.localdate():
            raise ValidationError({'date': f'Une {nature} se valide à sa date ou après : elle ne peut pas être datée dans le '
                                           'futur.'})
        if jour < debut:
            raise ValidationError({'date': f'Une {nature} ne peut pas précéder le début de l\'amortissement '
                                           f'({debut:%d/%m/%Y}).'})
        if not periode_ouverte(jour):
            verrou = date_type.fromisoformat(param_texte('DATE_VERROU'))
            raise ValidationError({'date': f'La période est verrouillée jusqu\'au {verrou:%d/%m/%Y} : une {nature} ne peut pas '
                                           f'être datée du {jour:%d/%m/%Y}.'})
        # Les valeurs du bien sont celles d'aujourd'hui : un événement ne remonte ni avant le dernier, ni avant un mois doté.
        operation = self.derniere_operation()
        if operation and jour < operation[0]:
            raise ValidationError({'date': f'Une {nature} ne peut pas précéder {operation[1]} du {operation[0]:%d/%m/%Y}.'})
        dotee = self.echeances.filter(statut='COMPTABILISEE').order_by('-date').first()
        if dotee and jour < dotee.date.replace(day=1):
            raise ValidationError({'date': f'Des dotations sont comptabilisées jusqu\'au {dotee.date:%d/%m/%Y} : une {nature} '
                                           'ne peut pas être antérieure à ce mois.'})
        if not self.dotations_a_jour(jour):
            raise ValidationError({'date': f'Des dotations aux amortissements datées jusqu\'au {jour:%d/%m/%Y} restent à '
                                           'comptabiliser : comptabilisez-les avant cette opération.'})

    def derniere_operation(self):
        """La dernière opération validée qui a changé la valeur du bien : (date, libellé), ou None."""
        operations = []
        d = self.depreciations.filter(statut='VALIDEE').order_by('-date', '-id').first()
        if d:
            operations.append((d.date, f'la {d.get_sens_display().lower()} de dépréciation {d.numero}'))
        r = self.reevaluations.filter(statut='VALIDEE').order_by('-date', '-id').first()
        if r:
            operations.append((r.date, f'la réévaluation {r.numero}'))
        c = self.complements.select_related('ligne_facture__facture').order_by('-date', '-id').first()
        if c:
            operations.append((c.date, f'le complément de valeur de la facture {c.ligne_facture.facture.numero}'))
        return max(operations, key=lambda o: o[0]) if operations else None

    def dotations_jusqu_au(self, jour):
        """Dotations qui resteraient à passer si l'immobilisation sortait ce jour-là : [(échéance, montant)].

        Les mois en retard sont dus en entier ; celui de la sortie compte les jours courus jusqu'à sa date, d'après le
        plan d'amortissement arrêté ce jour-là (le dernier jour du mois vaut le mois entier). Si ce mois précède le
        dernier recalcul du plan, son échéance vient du plan d'avant : elle compte au prorata de ses jours.
        En unités d'œuvre : les mois relevés non dotés, puis le dernier relevé à la date de sortie (échéances à créer).
        """
        if self.methode == 'UNITES':
            return [(EcheanceAmortissement(immobilisation=self, date=d, montant=montant, unites=unites), montant)
                    for d, montant, unites in self.dotations_unites(jour, arret=jour)]
        fin, mois_de_sortie = fin_de_mois(jour.year, jour.month), (jour.year, jour.month)
        echeances = list(self.echeances.filter(statut='PREVUE', date__lte=fin))
        if self.date_effet_plan and jour < self.date_effet_plan:
            debut = (self.date_reprise or self.date_mise_en_service) if self.methode == 'LINEAIRE' else None
            arrete = {mois_de_sortie: prorata(e.montant, jour, debut) for e in echeances
                      if (e.date.year, e.date.month) == mois_de_sortie}
        else:
            arrete = {(d.year, d.month): montant for d, montant in self.plan(arret=jour)}
        return [(e, arrete.get(mois_de_sortie, ZERO) if (e.date.year, e.date.month) == mois_de_sortie else e.montant)
                for e in echeances]

    # ---- Amortissement par unités d'œuvre (§ 5.3.4)

    def depart(self):
        """Début de l'amortissement par l'ERP : la reprise d'un bien repris en cours de vie, sinon la mise en service."""
        return self.date_reprise or self.date_mise_en_service

    def valeur_compteur_au(self, jour):
        """Le dernier relevé du compteur à cette date (cumul), ou None."""
        dernier = self.compteur.releves.filter(date__lte=jour).order_by('-date', '-id').first() if self.compteur_id else None
        return dernier.valeur if dernier else None

    def dotations_unites(self, mois, arret=None):
        """[(date, dotation, unités)] des mois non encore dotés jusqu'à celui de `mois` qui ont un relevé.

        Unités d'un mois : son dernier relevé moins les unités déjà dotées (relevé de départ et unités des échéances) ;
        un mois sans relevé n'est pas doté, ses unités passent au mois du relevé suivant. Dotation : valeur nette en début
        de mois × unités ÷ unités restantes, plafonnée au reste à amortir, au franc. `arret` (date de sortie) arrête le
        calcul au dernier relevé de ce jour-là.
        """
        if self.methode != 'UNITES' or self.statut != 'EN_SERVICE' or not self.compteur_id or self.releve_depart is None:
            return []
        deja = self.echeances.aggregate(unites=Sum('unites'), prevues=Sum('montant', filter=Q(statut='PREVUE')))
        derniere = self.echeances.order_by('-date', '-id').first()
        seuil = max(self.depart(), derniere.date) if derniere else self.depart()
        limite = arret or fin_de_mois(mois.year, mois.month)
        par_mois = {}
        for jour, valeur in self.compteur.releves.filter(date__gt=seuil, date__lte=limite).order_by('date', 'id') \
                .values_list('date', 'valeur'):
            par_mois[(jour.year, jour.month)] = valeur                  # le dernier relevé du mois
        dotees = deja['unites'] or ZERO
        base, restantes = self.releve_depart + dotees, (self.unites_prevues or ZERO) - dotees
        nette, dotations = self.vnc() - (deja['prevues'] or ZERO), []
        for (annee, numero), valeur in par_mois.items():
            unites = valeur - base
            if nette <= 0:
                break
            if unites <= 0:
                continue
            montant = nette if unites >= restantes else min(
                (nette * unites / restantes).quantize(Decimal(1), rounding=ROUND_HALF_UP), nette)
            if montant <= 0:
                continue
            dotations.append((min(fin_de_mois(annee, numero), limite), montant, unites))
            base, restantes, nette = base + unites, restantes - unites, nette - montant
        return dotations

    def fin_amortissement(self):
        derniere = self.echeances.order_by('-date').first()
        return derniere.date if derniere else None
    fin_amortissement.short_description = 'Fin d\'amortissement'

    def facture(self):
        """Facture fournisseur d'origine, quand la fiche en est issue (écran 3.1b) : celle de sa première ligne de facture."""
        ligne = self.lignes_facture.select_related('facture').order_by('id').first()
        return ligne.facture if ligne else None
    facture.short_description = 'Facture d\'origine'


class ComplementValeur(models.Model):
    """§ 5.3.5 — complément de valeur : une ligne de facture rattachée à la fiche une fois celle-ci en service. Il entre dans
    la valeur brute, et le plan est recalculé à partir de la date de la facture."""
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name='complements',
                                       verbose_name='Immobilisation')
    date = models.DateField('Date')
    montant = models.DecimalField('Montant', max_digits=18, decimal_places=2)
    ligne_facture = models.OneToOneField('compta.LigneFacture', on_delete=models.PROTECT, related_name='complement',
                                         verbose_name='Ligne de facture')

    class Meta:
        verbose_name = 'Complément de valeur'
        verbose_name_plural = 'Compléments de valeur'
        ordering = ['date', 'id']

    def __str__(self):
        return f'{self.immobilisation.numero} — complément du {self.date:%d/%m/%Y}'


class EcheanceAmortissement(models.Model):
    """Une ligne du tableau d'amortissement : la dotation d'un mois."""
    STATUTS = [('PREVUE', 'À comptabiliser'), ('COMPTABILISEE', 'Comptabilisée')]
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.CASCADE, related_name='echeances')
    date = models.DateField('Échéance')
    montant = models.DecimalField('Dotation', max_digits=18, decimal_places=2)
    cumul = models.DecimalField('Amortissements cumulés', max_digits=18, decimal_places=2)
    vnc = models.DecimalField('Valeur nette comptable', max_digits=18, decimal_places=2)
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='PREVUE')
    ecriture = models.ForeignKey(Ecriture, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                 verbose_name='Pièce comptable')
    unites = models.DecimalField('Unités d\'œuvre', max_digits=12, decimal_places=1, null=True, blank=True, editable=False,
                                 help_text='Amortissement par unités d\'œuvre : unités relevées que la dotation couvre.')

    class Meta:
        verbose_name = 'Échéance d\'amortissement'
        verbose_name_plural = 'Échéances d\'amortissement'
        ordering = ['date', 'id']

    def __str__(self):
        return f'{self.immobilisation.numero} — {self.date:%m/%Y}'

    def exercice(self):
        return self.date.year
    exercice.short_description = 'Exercice'


class SortieImmobilisation(Document):
    """Écran 3.3 — cession ou mise au rebut : la valeur nette comptable résiduelle et la plus ou moins-value."""
    SOUCHE = 'SOR'
    TYPES = [('CESSION', 'Cession'), ('REBUT', 'Mise au rebut')]
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDEE', 'Validée')]
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name='sorties',
                                       limit_choices_to={'statut': 'EN_SERVICE'}, verbose_name='Immobilisation')
    date = models.DateField('Date de sortie')
    type = models.CharField('Nature', max_length=7, choices=TYPES, default='CESSION')
    prix_cession = models.DecimalField('Prix de cession (hors taxes)', max_digits=18, decimal_places=2, default=ZERO)
    acquereur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                  limit_choices_to={'type': 'CLIENT'}, verbose_name='Acquéreur',
                                  help_text='Le prix de cession lui est facturé, avec la TVA de sa position fiscale.')
    compte_tresorerie = models.ForeignKey(CompteTresorerie, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                          verbose_name='Encaissé sur', help_text='Vide : la facture de cession reste à encaisser.')
    motif = models.CharField('Motif', max_length=200, blank=True)
    amortissements = models.DecimalField('Amortissements cumulés à la sortie', max_digits=18, decimal_places=2, null=True,
                                         editable=False)
    vnc = models.DecimalField('Valeur nette comptable', max_digits=18, decimal_places=2, null=True, editable=False)
    resultat = models.DecimalField('Plus ou moins-value', max_digits=18, decimal_places=2, null=True, editable=False)
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Sortie d\'immobilisation'
        verbose_name_plural = 'Sorties d\'immobilisations'
        ordering = ['-date', '-id']

    def controler(self):
        """Contrôles communs à la saisie et à la validation ; lève ValidationError."""
        immo, erreurs = self.immobilisation, {}
        if immo.statut != 'EN_SERVICE':
            raise ValidationError(f'{immo.numero} n\'est pas en service : {immo.get_statut_display().lower()}.')
        debut = immo.date_reprise or immo.date_mise_en_service
        if self.date > timezone.localdate():
            erreurs['date'] = 'Une sortie se valide à sa date ou après : elle ne peut pas être datée dans le futur.'
        elif self.date < debut:
            erreurs['date'] = f'La sortie ne peut pas précéder la mise en service ({debut:%d/%m/%Y}).'
        derniere = immo.echeances.filter(statut='COMPTABILISEE').order_by('-date').first()
        if derniere and self.date < derniere.date.replace(day=1):
            erreurs['date'] = (f'Des dotations sont comptabilisées jusqu\'au {derniere.date:%d/%m/%Y} : la sortie ne peut pas '
                               'être antérieure à ce mois.')
        operation = immo.derniere_operation()
        if 'date' not in erreurs and operation and self.date < operation[0]:
            erreurs['date'] = f'La sortie ne peut pas précéder {operation[1]} du {operation[0]:%d/%m/%Y}.'
        if self.prix_cession < 0 or (self.type == 'REBUT' and self.prix_cession):
            erreurs['prix_cession'] = 'Une mise au rebut n\'a pas de prix de cession ; un prix de cession est positif.'
        elif self.prix_cession and not self.acquereur_id:
            erreurs['acquereur'] = 'Indiquez l\'acquéreur : le prix de cession lui est facturé.'
        if erreurs:
            raise ValidationError(erreurs)

    def clean(self):
        if self.immobilisation_id and self.date and self.statut == 'BROUILLON':
            self.controler()

    def apercu(self):
        """Valeurs de la sortie si elle était validée aujourd'hui telle quelle (avant validation), ou valeurs figées."""
        immo = self.immobilisation
        sommes = immo.sommes()
        brute = immo.valeur_brute(sommes)
        if self.statut == 'VALIDEE':                  # la dépréciation soldée se déduit des valeurs figées à la sortie
            return {'brute': brute, 'complement': None, 'amortissements': self.amortissements,
                    'depreciation': brute - self.amortissements - self.vnc, 'vnc': self.vnc, 'resultat': self.resultat}
        complement = sum((montant for _, montant in immo.dotations_jusqu_au(self.date)), ZERO)
        amortissements = immo.amortissements_cumules(sommes) + complement
        depreciation = immo.depreciation(sommes)
        vnc = brute - depreciation - amortissements
        return {'brute': brute, 'complement': complement, 'amortissements': amortissements, 'depreciation': depreciation,
                'vnc': vnc, 'resultat': self.prix_cession - vnc}


class DepreciationImmobilisation(Document):
    """§ 5.3.2 — dépréciation d'une immobilisation en service (dotation 6914 / 29x), ou sa reprise (29x / 7914)."""
    SOUCHE = 'DPI'
    SENS = [('DOTATION', 'Dotation'), ('REPRISE', 'Reprise')]
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDEE', 'Validée')]
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name='depreciations',
                                       limit_choices_to={'statut': 'EN_SERVICE'}, verbose_name='Immobilisation')
    date = models.DateField('Date')
    sens = models.CharField('Sens', max_length=8, choices=SENS, default='DOTATION')
    montant = models.DecimalField('Montant', max_digits=18, decimal_places=2)
    motif = models.CharField('Motif', max_length=200, help_text='Indice de perte de valeur, expertise, test de dépréciation…')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    ecriture = models.ForeignKey(Ecriture, null=True, blank=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                 verbose_name='Pièce comptable')

    class Meta:
        verbose_name = 'Dépréciation d\'immobilisation'
        verbose_name_plural = 'Dépréciations d\'immobilisations'
        ordering = ['-date', '-id']

    def controler(self):
        """Contrôles communs à la saisie et à la validation ; lève ValidationError."""
        immo = self.immobilisation
        immo.controler_evenement(self.date, 'dépréciation')
        if self.montant is None or self.montant <= 0:
            raise ValidationError({'montant': 'Le montant d\'une dépréciation ou d\'une reprise est positif.'})
        immo.heriter()
        if not immo.compte_depreciation_id:
            raise ValidationError(f'Renseignez le compte de dépréciation (29) de la catégorie {immo.categorie} : '
                                  f'{immo.numero} le reprendra.')
        if self.sens == 'DOTATION':
            plafond = immo.valeur_nette_au(self.date)
            if self.montant > plafond:
                raise ValidationError({'montant': 'Une dépréciation ne dépasse pas la valeur nette comptable du bien à sa date : '
                                                  f'{fcfa(plafond)} FCFA.'})
        elif self.montant > immo.depreciation():
            raise ValidationError({'montant': 'Une reprise ne dépasse pas le solde de dépréciation du bien : '
                                              f'{fcfa(immo.depreciation())} FCFA.'})

    def clean(self):
        if self.immobilisation_id and self.date and self.montant is not None and self.statut == 'BROUILLON':
            self.controler()


class ReevaluationImmobilisation(Document):
    """§ 5.3.3 — réévaluation d'une immobilisation en service : les amortissements cumulés sont éliminés (28x / 2x) et
    l'écart entre la valeur réévaluée et la valeur nette va au 106 (2x / 106) ; le plan repart de la valeur réévaluée."""
    SOUCHE = 'RVI'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDEE', 'Validée')]
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name='reevaluations',
                                       limit_choices_to={'statut': 'EN_SERVICE'}, verbose_name='Immobilisation')
    date = models.DateField('Date')
    valeur_reevaluee = models.DecimalField('Valeur réévaluée', max_digits=18, decimal_places=2,
                                           help_text='Valeur actuelle du bien, d\'après l\'expertise.')
    reference = models.CharField('Expertise ou rapport', max_length=200,
                                 help_text='Référence du rapport d\'expertise qui fonde la valeur réévaluée.')
    amortissements_elimines = models.DecimalField('Amortissements éliminés', max_digits=18, decimal_places=2, null=True,
                                                  editable=False)
    ecart = models.DecimalField('Écart de réévaluation', max_digits=18, decimal_places=2, null=True, editable=False)
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    ecriture = models.ForeignKey(Ecriture, null=True, blank=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                 verbose_name='Pièce comptable')

    class Meta:
        verbose_name = 'Réévaluation d\'immobilisation'
        verbose_name_plural = 'Réévaluations d\'immobilisations'
        ordering = ['-date', '-id']

    def controler(self):
        """Contrôles communs à la saisie et à la validation ; lève ValidationError."""
        immo = self.immobilisation
        immo.controler_evenement(self.date, 'réévaluation')
        if not (self.reference or '').strip():
            raise ValidationError({'reference': 'Indiquez la référence de l\'expertise ou du rapport qui fonde la valeur.'})
        sommes = immo.sommes()
        depreciation = immo.depreciation(sommes)
        if depreciation:
            raise ValidationError(f'{immo.numero} porte une dépréciation de {fcfa(depreciation)} FCFA : reprenez-la d\'abord, '
                                  'la réévaluation part d\'une valeur nette sans dépréciation.')
        vnc = immo.vnc(sommes)
        if self.valeur_reevaluee is None or self.valeur_reevaluee <= vnc:
            raise ValidationError({'valeur_reevaluee': f'La valeur réévaluée doit dépasser la valeur nette comptable '
                                                       f'({fcfa(vnc)} FCFA) : une baisse de valeur passe par une dépréciation.'})

    def clean(self):
        if self.immobilisation_id and self.date and self.valeur_reevaluee is not None and self.statut == 'BROUILLON':
            self.controler()


class InventaireImmobilisations(Document):
    """§ 5.3.6 — inventaire physique du parc : chaque bien en service du site est compté, puis la clôture reporte les
    localisations constatées sur les fiches et produit l'état des écarts. Aucune sortie n'en découle d'office."""
    SOUCHE = 'INI'
    STATUTS = [('BROUILLON', 'À préparer'), ('EN_COURS', 'Comptage en cours'), ('CLOTURE', 'Clôturé')]
    date = models.DateField('Date d\'inventaire')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Site',
                              help_text='Vide : tous les sites.')
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
                                    verbose_name='Responsable du comptage')
    observation = models.TextField('Observation', blank=True)
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Inventaire physique des immobilisations'
        verbose_name_plural = 'Inventaires physiques des immobilisations'
        ordering = ['-date', '-id']


class LigneInventaireImmobilisation(models.Model):
    """Un bien attendu (chargé par « Préparer ») ou un bien trouvé sans fiche (non répertorié, ajouté au comptage)."""
    TROUVE = [('A_VERIFIER', 'À vérifier'), ('OUI', 'Oui'), ('NON', 'Non')]
    ETATS = [('BON', 'Bon'), ('USAGE', 'Usagé'), ('HORS_SERVICE', 'Hors service')]
    inventaire = models.ForeignKey(InventaireImmobilisations, on_delete=models.CASCADE, related_name='lignes')
    immobilisation = models.ForeignKey(Immobilisation, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='lignes_inventaire', editable=False, verbose_name='Immobilisation')
    designation = models.CharField('Désignation', max_length=200, blank=True)
    localisation_attendue = models.CharField('Localisation attendue', max_length=100, blank=True, editable=False)
    trouve = models.CharField('Trouvé', max_length=10, choices=TROUVE, default='A_VERIFIER')
    localisation = models.CharField('Localisation constatée', max_length=100, blank=True,
                                    help_text='Vide : à la localisation attendue.')
    etat = models.CharField('État', max_length=12, choices=ETATS, blank=True)
    observation = models.CharField('Observation', max_length=200, blank=True)

    class Meta:
        verbose_name = 'Ligne d\'inventaire physique'
        verbose_name_plural = 'Lignes d\'inventaire physique'
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['inventaire', 'immobilisation'], name='un_bien_par_inventaire',
                                               condition=Q(immobilisation__isnull=False))]

    def __str__(self):
        return f'{self.immobilisation.numero} {self.designation}' if self.immobilisation_id else self.designation

    def clean(self):
        if not self.immobilisation_id and not (self.designation or '').strip():
            raise ValidationError({'designation': 'Indiquez la désignation du bien non répertorié.'})

    def save(self, *args, **kwargs):
        if not self.immobilisation_id:            # un bien non répertorié est, par définition, trouvé
            self.trouve = 'OUI'
        self.designation, self.localisation = (self.designation or '').strip(), (self.localisation or '').strip()
        super().save(*args, **kwargs)

    def deplace(self):
        """Bien attendu trouvé ailleurs qu'à sa localisation attendue."""
        return bool(self.immobilisation_id and self.trouve == 'OUI' and self.localisation
                    and self.localisation != self.localisation_attendue)


class ImportParc(models.Model):
    """§ 5.3.7 — un import en masse du parc existant : ses biens se suppriment avec lui tant qu'aucun d'eux n'a vécu."""
    date = models.DateTimeField('Importé le', auto_now_add=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+', verbose_name='Importé par')
    fichier = models.CharField('Fichier', max_length=200)
    nombre = models.PositiveIntegerField('Nombre de biens', default=0)

    class Meta:
        verbose_name = 'Import du parc existant'
        verbose_name_plural = 'Imports du parc existant'
        ordering = ['-id']

    def __str__(self):
        return f'{self.reference} — {self.fichier}'

    @property
    def reference(self):
        return f'IMPORT-{self.pk}'


class DemandeAnnulationImmobilisation(Document, DemandeApprouvable):
    """§ 5.3.8 — annulation des dotations comptabilisées à partir d'un mois, ou de la mise en service d'un bien avec
    toutes ses dotations : soumise au circuit de sa nature, exécutée seulement à la dernière approbation. Ses écritures
    d'annulation portent son numéro : c'est la référence qu'elle garde (voir `immobilisations.annulations`)."""
    SOUCHE = 'DAI'
    NATURES = [('DOTATIONS', 'Annulation de dotations comptabilisées'), ('MISE_EN_SERVICE', 'Annulation de la mise en service')]
    CIRCUITS = ('ANNULATION_DOTATIONS', 'ANNULATION_MISE_EN_SERVICE')
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name='annulations',
                                       verbose_name='Immobilisation')
    nature = models.CharField('Nature', max_length=15, choices=NATURES, default='DOTATIONS')
    mois = models.DateField('Annuler à partir du mois de', null=True, blank=True,
                            help_text='Annulation de dotations : le premier mois annulé. Toutes les dotations comptabilisées '
                                      'qui le suivent le sont avec lui : un mois intermédiaire ne s\'annule pas seul.')
    date = models.DateField('Date de la demande', default=timezone.localdate, editable=False)
    ecriture_mise_en_service = models.ForeignKey(Ecriture, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                                 editable=False, verbose_name='Écriture de mise en service inversée')

    class Meta:
        verbose_name = 'Demande d\'annulation d\'immobilisation'
        verbose_name_plural = 'Demandes d\'annulation d\'immobilisations'
        ordering = ['-id']

    def clean(self):
        if self.nature == 'DOTATIONS' and not self.mois:
            raise ValidationError({'mois': 'Indiquez le premier mois dont la dotation est annulée.'})

    def save(self, *args, **kwargs):
        # Un mois se garde à son premier jour ; l'annulation d'une mise en service annule toutes les dotations.
        self.mois = self.mois.replace(day=1) if self.mois and self.nature == 'DOTATIONS' else None
        super().save(*args, **kwargs)

    def type_circuit(self):
        return 'ANNULATION_DOTATIONS' if self.nature == 'DOTATIONS' else 'ANNULATION_MISE_EN_SERVICE'

    def controler(self):
        from .annulations import controler
        controler(self)

    def executer(self, user):
        from .annulations import executer
        return executer(self, user)

    def ecritures(self):
        """Les écritures d'annulation : leur pièce est le numéro de la demande."""
        return Ecriture.objects.filter(piece=self.numero).select_related('journal').order_by('date', 'id')
