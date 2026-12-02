"""Module 10 — Maintenance des engins et des machines : parc d'équipements (§ 10.1), types de maintenance (§ 10.2), plans
préventifs (§ 10.3), ordres de travail (§ 10.4), demandes d'intervention (§ 10.5), pièces critiques (§ 10.8)."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone

from core.models import ZERO, Article, CentreCout, Document, Tiers, Usine, arrondi, en_devise_societe, montant_affiche

STOCKABLES = {'type_achat': 'STOCKABLE'}
CRITICITES = [('CRITIQUE', 'Critique'), ('IMPORTANT', 'Important'), ('SECONDAIRE', 'Secondaire')]
PRIORITES = [('URGENTE', 'Urgente'), ('HAUTE', 'Haute'), ('NORMALE', 'Normale'), ('BASSE', 'Basse')]
HEURE = Decimal('0.01')


def heures(debut, fin):
    """Durée en heures entre deux instants, au centième."""
    return (Decimal((fin - debut).total_seconds()) / 3600).quantize(HEURE) if debut and fin else ZERO


def quantite(valeur):
    """« 1 402,5 » : milliers séparés, virgule décimale, sans zéros inutiles."""
    entier, _, decimales = f'{Decimal(valeur).normalize():f}'.partition('.')
    signe, entier = ('-', entier[1:]) if entier.startswith('-') else ('', entier)
    groupes = []
    while len(entier) > 3:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    return signe + ' '.join([entier] + groupes) + (f',{decimales}' if decimales else '')


def montant_recu(ligne_reception):
    """Une prestation reçue (HT, dans la devise de la société) : ce que ses factures validées en disent, sinon le prix de
    la commande."""
    factures = [lf for lf in ligne_reception.factures.select_related('facture') if lf.facture.statut not in ('BROUILLON', 'EN_CONTROLE')]
    if factures:
        return sum((en_devise_societe(lf.montant(), lf.facture.taux_change) for lf in factures), ZERO)
    return arrondi(ligne_reception.valeur())


def ajouter_mois(jour, n):
    import calendar
    mois = jour.month - 1 + n
    annee, mois = jour.year + mois // 12, mois % 12 + 1
    return jour.replace(year=annee, month=mois, day=min(jour.day, calendar.monthrange(annee, mois)[1]))


# ---------------------------------------------------------------- Parc d'équipements (§ 10.1)

class Equipement(models.Model):
    """Écran 10.1 — fiche machine. Le parc est une arborescence : site → atelier → ligne → machine → sous-ensemble ; un
    sous-ensemble (le brûleur d'un séchoir) reçoit ses interventions et consolide ses coûts sur sa machine."""
    NIVEAUX = [('LIGNE', 'Ligne de production'), ('MACHINE', 'Machine'), ('SOUS_ENSEMBLE', 'Sous-ensemble'),
               ('VEHICULE', 'Véhicule ou engin (parc automobile)')]
    code = models.CharField('Code équipement', max_length=20, unique=True)
    designation = models.CharField('Désignation', max_length=120)
    niveau = models.CharField('Niveau', max_length=13, choices=NIVEAUX, default='MACHINE')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='enfants',
                               verbose_name='Rattaché à', help_text='Machine : sa ligne (facultative). Sous-ensemble : sa machine.')
    usine = models.ForeignKey(Usine, blank=True, on_delete=models.PROTECT, related_name='equipements', verbose_name='Site',
                              help_text='Repris de l\'équipement de rattachement.')
    atelier = models.ForeignKey('production.CentreCharge', null=True, blank=True, on_delete=models.PROTECT, related_name='equipements',
                                verbose_name='Atelier', help_text='Centre de charge de la production (module 4).')
    poste_charge = models.ForeignKey('production.PosteCharge', null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='equipements', verbose_name='Poste de charge')
    numero_serie = models.CharField('N° de série constructeur', max_length=60, blank=True)
    marque = models.CharField('Marque', max_length=60, blank=True)
    modele = models.CharField('Modèle', max_length=60, blank=True)
    puissance = models.CharField('Puissance', max_length=40, blank=True)
    capacite = models.CharField('Capacité', max_length=40, blank=True)
    annee_mise_en_service = models.PositiveSmallIntegerField('Année de mise en service', null=True, blank=True)
    immobilisation = models.ForeignKey('immobilisations.Immobilisation', null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='equipements', verbose_name='Immobilisation (module 3)')
    criticite = models.CharField('Criticité', max_length=10, choices=CRITICITES, default='IMPORTANT',
                                 help_text='Oriente la priorité des interventions.')
    centre_cout = models.ForeignKey(CentreCout, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')}, verbose_name='Centre de coûts',
                                    help_text='Axe analytique des pièces consommées et des prestations.')
    heures_requises_jour = models.DecimalField(
        'Temps requis par jour (heures)', max_digits=4, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.1'))],
        help_text='Base du taux de disponibilité. Vide : les postes de l\'atelier (8 h chacun), à défaut 24 h.')
    actif = models.BooleanField('En service au parc', default=True)

    class Meta:
        verbose_name = 'Équipement'
        verbose_name_plural = 'Équipements'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.designation}'

    def heriter(self):
        """Le site, l'atelier et le centre de coûts de l'équipement de rattachement ; l'atelier du poste de charge."""
        if self.parent_id:
            self.usine_id = self.parent.usine_id
            self.atelier_id = self.atelier_id or self.parent.atelier_id
            self.centre_cout_id = self.centre_cout_id or self.parent.centre_cout_id
        if self.poste_charge_id and not self.atelier_id:
            self.atelier_id = self.poste_charge.centre_id

    def clean(self):
        self.heriter()
        erreurs = {}
        parent = self.parent if self.parent_id else None
        attendu = {'LIGNE': None, 'MACHINE': 'LIGNE', 'SOUS_ENSEMBLE': 'MACHINE'}.get(self.niveau)
        if self.niveau in ('LIGNE', 'VEHICULE') and parent is not None:
            erreurs['parent'] = 'Une ligne de production se rattache directement à son atelier ; un véhicule, à rien.'
        elif self.niveau == 'SOUS_ENSEMBLE' and (parent is None or parent.niveau != 'MACHINE'):
            erreurs['parent'] = 'Un sous-ensemble appartient à une machine.'
        elif self.niveau == 'MACHINE' and parent is not None and parent.niveau != attendu:
            erreurs['parent'] = 'Une machine se rattache à une ligne de production.'
        if not self.usine_id:
            erreurs['usine'] = 'Indiquez le site de l\'équipement.'
        if not self.centre_cout_id:
            erreurs['centre_cout'] = 'Indiquez le centre de coûts qui portera ses coûts de maintenance.'
        if self.atelier_id and self.usine_id and self.atelier.usine_id != self.usine_id:
            erreurs['atelier'] = f'Cet atelier appartient au site {self.atelier.usine.code}.'
        if self.poste_charge_id and self.atelier_id and self.poste_charge.centre_id != self.atelier_id:
            erreurs['poste_charge'] = f'Ce poste de charge relève de l\'atelier « {self.poste_charge.centre.libelle} ».'
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        self.heriter()
        super().save(*args, **kwargs)

    def ascendants(self):
        chaine, e = [], self.parent
        while e is not None:
            chaine.insert(0, e)
            e = e.parent
        return chaine

    def descendants(self):
        """L'équipement et tout ce qui s'y rattache, en profondeur, enfants par ordre de code."""
        liste = [self]
        for enfant in self.enfants.order_by('code'):
            liste += enfant.descendants()
        return liste

    def ids_descendants(self):
        """L'équipement et ce qui s'y rattache, en une requête : le parc a trois niveaux au plus sous l'atelier."""
        return set(Equipement.objects.filter(models.Q(pk=self.pk) | models.Q(parent=self.pk) | models.Q(parent__parent=self.pk))
                   .values_list('pk', flat=True))

    @staticmethod
    def avec_etat(queryset):
        """Annote l'arrêt en cours de chaque équipement (le sien ou celui de ce qui s'y rattache), pour une liste."""
        def sur(qs):
            return qs.filter(models.Q(equipement=models.OuterRef('pk')) | models.Q(equipement__parent=models.OuterRef('pk'))
                             | models.Q(equipement__parent__parent=models.OuterRef('pk')))
        ordres = OrdreTravail.objects.filter(arret_debut__isnull=False, arret_fin__isnull=True).exclude(statut='ANNULE')
        demandes = DemandeIntervention.objects.filter(arret=True, statut='NOUVELLE')
        return queryset.annotate(ot_en_arret=models.Exists(sur(ordres)), di_en_arret=models.Exists(sur(demandes)))

    def chemin(self):
        morceaux = [self.usine.code] + ([self.atelier.libelle] if self.atelier_id else [])
        return ' › '.join(morceaux + [e.designation for e in self.ascendants()] + [self.designation])
    chemin.short_description = 'Emplacement'

    def temps_requis_jour(self):
        if self.heures_requises_jour:
            return self.heures_requises_jour
        if self.atelier_id:
            return Decimal(self.atelier.postes_par_jour * 8)
        return Decimal(24)

    def arrets_ouverts(self):
        """Arrêts en cours sur l'équipement ou ce qui s'y rattache : OT dont l'arrêt n'est pas levé, pannes signalées à
        l'arrêt et pas encore qualifiées."""
        if hasattr(self, 'ot_en_arret'):              # annoté par avec_etat()
            return self.ot_en_arret or self.di_en_arret
        ids = self.ids_descendants()
        return (OrdreTravail.objects.filter(equipement_id__in=ids, arret_debut__isnull=False, arret_fin__isnull=True)
                .exclude(statut='ANNULE').exists()
                or DemandeIntervention.objects.filter(equipement_id__in=ids, arret=True, statut='NOUVELLE').exists())

    def etat(self):
        if not self.actif:
            return 'Hors parc'
        return 'À l\'arrêt' if self.arrets_ouverts() else 'En service'
    etat.short_description = 'État'

    def photo(self):
        from core.models import PieceJointe
        return PieceJointe.de(self).filter(type_piece='PHOTO').first()


class Compteur(models.Model):
    """Compteur de la machine — base des plans préventifs conditionnels."""
    TYPES = [('HEURES', 'Heures de marche'), ('TONNES', 'Tonnage traité'), ('CYCLES', 'Cycles'), ('KM', 'Kilométrage')]
    UNITES = {'HEURES': 'h', 'TONNES': 't', 'CYCLES': 'cycles', 'KM': 'km'}
    equipement = models.ForeignKey(Equipement, on_delete=models.CASCADE, related_name='compteurs', verbose_name='Équipement')
    type = models.CharField('Compteur', max_length=6, choices=TYPES)

    class Meta:
        verbose_name = 'Compteur'
        unique_together = [('equipement', 'type')]
        ordering = ['equipement', 'type']

    def __str__(self):
        libelle = self.get_type_display()
        return f'{self.equipement.designation} — {libelle[:1].lower()}{libelle[1:]}'

    def unite(self):
        return self.UNITES[self.type]

    def dernier(self):
        return self.releves.order_by('-date', '-id').first()

    def valeur(self):
        dernier = self.dernier()
        return dernier.valeur if dernier else ZERO
    valeur.short_description = 'Valeur'


class Releve(models.Model):
    compteur = models.ForeignKey(Compteur, on_delete=models.CASCADE, related_name='releves', verbose_name='Compteur')
    date = models.DateField('Date du relevé')
    valeur = models.DecimalField('Valeur relevée (cumul)', max_digits=12, decimal_places=1)
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False)

    class Meta:
        verbose_name = 'Relevé de compteur'
        verbose_name_plural = 'Relevés de compteur'
        ordering = ['-date', '-id']


# ---------------------------------------------------------------- Types de maintenance (§ 10.2)

class TypeMaintenance(models.Model):
    FAMILLES = [('PREVENTIF', 'Préventif'), ('CORRECTIF', 'Correctif'), ('AMELIORATIF', 'Amélioratif'),
                ('REGLEMENTAIRE', 'Réglementaire')]
    DECLENCHEURS = [('CALENDRIER', 'Calendrier (périodicité fixe)'), ('COMPTEUR', 'Relevé de compteur'),
                    ('PANNE', 'Panne ou défaillance constatée'), ('DECISION', 'Décision d\'amélioration'),
                    ('ECHEANCE', 'Échéance légale')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=80)
    famille = models.CharField('Famille', max_length=13, choices=FAMILLES,
                               help_text='Le ratio préventif / correctif compte le préventif et le réglementaire face au correctif.')
    declencheur = models.CharField('Déclencheur', max_length=10, choices=DECLENCHEURS)
    objet = models.CharField('Objet', max_length=150, blank=True)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Type de maintenance'
        verbose_name_plural = 'Types de maintenance'
        ordering = ['id']

    def __str__(self):
        return self.libelle

    def planifiable(self):
        return self.famille in ('PREVENTIF', 'REGLEMENTAIRE')


class CauseDefaillance(models.Model):
    """Cause d'une défaillance : alimente l'analyse des causes récurrentes (§ 10.4)."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Cause de défaillance'
        verbose_name_plural = 'Causes de défaillance'
        ordering = ['libelle']

    def __str__(self):
        return self.libelle


class Technicien(models.Model):
    """Intervenant de l'équipe maintenance ; son coût horaire standard valorise la main-d'œuvre des OT, sans exposer les
    salaires (confidentiels, module 7)."""
    nom = models.CharField('Nom', max_length=100)
    salarie = models.OneToOneField(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='technicien',
                                   limit_choices_to={'type': 'SALARIE'}, verbose_name='Fiche employé')
    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='technicien', verbose_name='Compte utilisateur')
    specialite = models.CharField('Spécialité', max_length=60, blank=True)
    taux_horaire = models.DecimalField('Coût horaire standard (devise de la société)', max_digits=10, decimal_places=2,
                                       validators=[MinValueValidator(0)])
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Technicien'
        ordering = ['nom']

    def __str__(self):
        return self.nom


# ---------------------------------------------------------------- Plans de maintenance préventive (§ 10.3)

class PlanPreventif(models.Model):
    """Écran 10.3 — opérations récurrentes d'un équipement : à date (périodicité calendaire) ou au franchissement d'un seuil
    de compteur (RG-10.1). La gamme, les pièces et la durée passent dans l'OT généré."""
    UNITES = [('JOURS', 'Jours'), ('SEMAINES', 'Semaines'), ('MOIS', 'Mois')]
    equipement = models.ForeignKey(Equipement, on_delete=models.PROTECT, related_name='plans', verbose_name='Équipement')
    libelle = models.CharField('Opération', max_length=150)
    type = models.ForeignKey(TypeMaintenance, on_delete=models.PROTECT, related_name='+',
                             limit_choices_to={'famille__in': ('PREVENTIF', 'REGLEMENTAIRE')}, verbose_name='Type de maintenance')
    periodicite = models.PositiveSmallIntegerField('Périodicité', null=True, blank=True, help_text='Plan à date : tous les …')
    unite_periode = models.CharField('Unité', max_length=8, choices=UNITES, blank=True)
    prochaine_echeance = models.DateField('Prochaine échéance', null=True, blank=True)
    compteur = models.ForeignKey(Compteur, null=True, blank=True, on_delete=models.PROTECT, related_name='plans',
                                 verbose_name='Compteur', help_text='Plan sur compteur : celui de l\'équipement ou de sa machine.')
    intervalle = models.DecimalField('Intervalle', max_digits=10, decimal_places=1, null=True, blank=True,
                                     help_text='Plan sur compteur : toutes les … heures, tonnes ou cycles.')
    prochain_seuil = models.DecimalField('Prochain seuil', max_digits=12, decimal_places=1, null=True, blank=True)
    avance = models.DecimalField('Anticiper de', max_digits=10, decimal_places=1, default=ZERO,
                                 help_text='Plan sur compteur : l\'OT naît ce nombre d\'unités avant le seuil (1 000 km avant une vidange).')
    gamme = models.TextField('Gamme opératoire', blank=True)
    duree_estimee = models.DecimalField('Durée estimée (heures)', max_digits=6, decimal_places=2)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Plan de maintenance préventive'
        verbose_name_plural = 'Plans de maintenance préventive'
        ordering = ['equipement__code', 'libelle']

    def __str__(self):
        return f'{self.equipement.code} — {self.libelle}'

    def sur_compteur(self):
        return self.type_id is not None and self.type.declencheur == 'COMPTEUR'

    def clean(self):
        erreurs = {}
        if self.duree_estimee is not None and self.duree_estimee <= 0:
            erreurs['duree_estimee'] = 'Indiquez la durée estimée de l\'intervention.'
        if self.type_id and not self.type.planifiable():
            erreurs['type'] = 'Un plan porte une maintenance préventive ou réglementaire.'
        elif self.sur_compteur():
            if not self.compteur_id:
                erreurs['compteur'] = 'Un plan conditionnel se déclenche sur un compteur de l\'équipement.'
            elif self.compteur.equipement_id not in {self.equipement_id} | {e.pk for e in self.equipement.ascendants()}:
                erreurs['compteur'] = 'Ce compteur n\'est ni celui de l\'équipement, ni celui de la machine qui le porte.'
            if (self.intervalle or 0) <= 0:
                erreurs['intervalle'] = 'Indiquez l\'intervalle entre deux interventions.'
            elif not ZERO <= (self.avance or ZERO) < self.intervalle:
                erreurs['avance'] = 'L\'anticipation est positive et reste sous l\'intervalle entre deux interventions.'
            if self.prochain_seuil is None:
                erreurs['prochain_seuil'] = 'Indiquez le seuil de la prochaine intervention.'
        elif self.type_id:
            if not self.periodicite:
                erreurs['periodicite'] = 'Indiquez la périodicité du plan.'
            if not self.unite_periode:
                erreurs['unite_periode'] = 'Indiquez l\'unité de la périodicité.'
            if not self.prochaine_echeance:
                erreurs['prochaine_echeance'] = 'Indiquez la première échéance.'
        if erreurs:
            raise ValidationError(erreurs)

    def suivante(self, jour):
        """Échéance d'une périodicité après ce jour."""
        if self.unite_periode == 'MOIS':
            return ajouter_mois(jour, self.periodicite)
        return jour + timedelta(days=self.periodicite * (7 if self.unite_periode == 'SEMAINES' else 1))

    def echeance(self):
        if self.sur_compteur():
            return f'{quantite(self.prochain_seuil)} {self.compteur.unite()}' if self.prochain_seuil is not None else '—'
        return self.prochaine_echeance.strftime('%d/%m/%Y') if self.prochaine_echeance else '—'
    echeance.short_description = 'Prochaine échéance'

    def frequence(self):
        if self.sur_compteur():
            return f'Toutes les {quantite(self.intervalle)} {self.compteur.unite()}' if self.intervalle and self.compteur_id else '—'
        if not self.periodicite or not self.unite_periode:
            return '—'
        tous = 'Toutes les' if self.unite_periode == 'SEMAINES' else 'Tous les'
        if self.periodicite == 1:
            return f'{tous} {self.get_unite_periode_display().lower()}'
        return f'{tous} {self.periodicite} {self.get_unite_periode_display().lower()}'
    frequence.short_description = 'Périodicité'


class PiecePlan(models.Model):
    plan = models.ForeignKey(PlanPreventif, on_delete=models.CASCADE, related_name='pieces')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=STOCKABLES, verbose_name='Pièce ou consommable')
    quantite = models.DecimalField('Quantité', max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])

    class Meta:
        unique_together = [('plan', 'article')]
        ordering = ['id']


# ---------------------------------------------------------------- Contrat de maintenance (§ 10.6)

class ContratMaintenance(Document):
    """Écran 10.6 — contrat d'un prestataire externe (un fournisseur du module 2) : périmètre dans le parc, périodicité des
    visites, coût forfaitaire ou à l'intervention. Signé par la direction, il vaut approbation des commandes qu'il encadre."""
    SOUCHE = 'CTM'
    TYPES = [('INTERVENTION', 'À l\'intervention'), ('FORFAIT', 'Forfaitaire')]
    FACTURATIONS = [('MENSUELLE', 'Mensuelle'), ('TRIMESTRIELLE', 'Trimestrielle'), ('ANNUELLE', 'Annuelle')]
    STATUTS = [('BROUILLON', 'En préparation'), ('ACTIF', 'En vigueur'), ('CLOS', 'Clos')]
    prestataire = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='contrats_maintenance', verbose_name='Prestataire',
                                    limit_choices_to={'type': 'FRAIS_GENERAUX', 'actif': True})
    objet = models.CharField('Objet', max_length=200)
    equipement = models.ForeignKey(Equipement, null=True, blank=True, on_delete=models.PROTECT, related_name='contrats',
                                   verbose_name='Périmètre', limit_choices_to={'actif': True},
                                   help_text='L\'équipement couvert, avec tout ce qui s\'y rattache (une ligne couvre ses machines).')
    flotte = models.BooleanField('Toute la flotte', default=False,
                                 help_text='Contrat-cadre d\'un garage ou d\'un transporteur : il couvre tous les véhicules et engins '
                                           'du parc automobile (module 11).')
    type = models.CharField('Coût', max_length=12, choices=TYPES, default='INTERVENTION')
    date_debut = models.DateField('Début')
    date_fin = models.DateField('Fin')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, related_name='+', verbose_name='Prestation',
                                limit_choices_to={'type_achat': 'SERVICE'},
                                help_text='Article de service commandé et facturé (son compte de charge, son centre de coûts).')
    prix_intervention = models.DecimalField('Prix d\'une intervention (HT)', max_digits=14, decimal_places=2, null=True, blank=True)
    montant_forfait = models.DecimalField('Forfait par période (HT)', max_digits=14, decimal_places=2, null=True, blank=True)
    facturation = models.CharField('Facturation du forfait', max_length=13, choices=FACTURATIONS, blank=True)
    periodicite_visites = models.PositiveSmallIntegerField('Visites : tous les', null=True, blank=True)
    unite_visites = models.CharField('Unité', max_length=8, choices=PlanPreventif.UNITES, blank=True)
    prochaine_visite = models.DateField('Prochaine visite', null=True, blank=True)
    type_visites = models.ForeignKey(TypeMaintenance, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Nature des visites', limit_choices_to={'famille__in': ('PREVENTIF', 'REGLEMENTAIRE'), 'actif': True},
                                     help_text='Vide : préventive systématique.')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    signe_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                  verbose_name='Signé par')
    date_signature = models.DateField('Signé le', null=True, editable=False)

    class Meta:
        verbose_name = 'Contrat de maintenance'
        verbose_name_plural = 'Contrats de maintenance'
        ordering = ['-date_debut', '-id']

    def __str__(self):
        return f'{self.numero} — {self.prestataire.nom}' if self.prestataire_id else self.numero

    def date_numerotation(self):
        return self.date_debut

    def clean(self):
        erreurs = {}
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            erreurs['date_fin'] = 'Le contrat se termine après son début.'
        if self.article_id and self.article.type_achat != 'SERVICE':
            erreurs['article'] = 'La prestation est un article de service.'
        if self.type == 'INTERVENTION' and not self.prix_intervention:
            erreurs['prix_intervention'] = 'Indiquez le prix d\'une intervention.'
        if self.flotte:
            if self.equipement_id:
                erreurs['equipement'] = 'Un contrat de toute la flotte ne désigne pas d\'équipement particulier.'
            if self.type == 'FORFAIT':
                erreurs['type'] = 'Un contrat de toute la flotte se paie à l\'intervention.'
            if self.periodicite_visites or self.prochaine_visite:
                erreurs['periodicite_visites'] = 'L\'entretien périodique de la flotte suit les plans d\'entretien des véhicules.'
        elif not self.equipement_id:
            erreurs['equipement'] = 'Indiquez l\'équipement couvert, ou cochez « toute la flotte ».'
        if self.type == 'FORFAIT':
            if not self.montant_forfait:
                erreurs['montant_forfait'] = 'Indiquez le montant du forfait.'
            if not self.facturation:
                erreurs['facturation'] = 'Indiquez la périodicité de facturation du forfait.'
        if self.periodicite_visites or self.prochaine_visite:
            if not (self.periodicite_visites and self.unite_visites):
                erreurs['periodicite_visites'] = 'Indiquez la périodicité des visites.'
            if not self.prochaine_visite:
                erreurs['prochaine_visite'] = 'Indiquez la date de la première visite.'
        if erreurs:
            raise ValidationError(erreurs)

    def en_vigueur(self, jour):
        return self.statut == 'ACTIF' and self.date_debut <= jour <= self.date_fin

    def couvre(self, equipement, jour=None):
        """Le contrat en vigueur couvre l'équipement et tout ce qui s'y rattache."""
        from .services import aujourd_hui
        if not self.en_vigueur(jour or aujourd_hui()):
            return False
        if self.flotte:
            return equipement.niveau == 'VEHICULE'
        return equipement.pk in self.equipement.ids_descendants()

    def perimetre(self):
        return 'Toute la flotte' if self.flotte else str(self.equipement or '—')
    perimetre.short_description = 'Périmètre'

    def visite_suivante(self, jour):
        if self.unite_visites == 'MOIS':
            return ajouter_mois(jour, self.periodicite_visites)
        return jour + timedelta(days=self.periodicite_visites * (7 if self.unite_visites == 'SEMAINES' else 1))

    def tarif(self):
        if self.type == 'FORFAIT':
            return f'{montant_affiche(self.montant_forfait)} {self.get_facturation_display().lower()}' if self.montant_forfait else '—'
        return f'{montant_affiche(self.prix_intervention)} par intervention' if self.prix_intervention else '—'
    tarif.short_description = 'Tarif'


# ---------------------------------------------------------------- Demande d'intervention (§ 10.5)

class DemandeIntervention(Document):
    """Écran 10.5 — la panne ou l'anomalie signalée par la production ou la maintenance, qualifiée par le responsable
    maintenance : convertie en OT planifié, ou traitée en urgence pour un équipement critique à l'arrêt."""
    SOUCHE = 'DI'
    URGENCES = [('NORMALE', 'Normale'), ('URGENTE', 'Urgente')]
    STATUTS = [('NOUVELLE', 'À qualifier'), ('ACCEPTEE', 'Convertie en OT'), ('REJETEE', 'Rejetée')]
    date = models.DateTimeField('Signalée le', default=timezone.now)
    emetteur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                 verbose_name='Émise par')
    equipement = models.ForeignKey(Equipement, on_delete=models.PROTECT, related_name='demandes', verbose_name='Équipement',
                                   limit_choices_to={'actif': True})
    symptome = models.TextField('Symptôme constaté')
    urgence = models.CharField('Urgence', max_length=8, choices=URGENCES, default='NORMALE')
    arret = models.BooleanField('Équipement à l\'arrêt', default=False)
    statut = models.CharField('Statut', max_length=8, choices=STATUTS, default='NOUVELLE', editable=False)
    qualifie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                     verbose_name='Qualifiée par')
    motif_rejet = models.CharField('Motif du rejet', max_length=200, blank=True, editable=False)

    class Meta:
        verbose_name = 'Demande d\'intervention'
        verbose_name_plural = 'Demandes d\'intervention'
        ordering = ['-date', '-id']

    def date_numerotation(self):
        return timezone.localtime(self.date).date() if self.date else None

    def ordre_travail(self):
        return getattr(self, 'ordre', None)
    ordre_travail.short_description = 'Ordre de travail'


# ---------------------------------------------------------------- Ordre de travail (§ 10.4)

class OrdreTravail(Document):
    """Écran 10.2 — l'ordre de travail trace une intervention de bout en bout : planification (technicien, pièces,
    fenêtre d'arrêt), exécution (temps, pièces sorties, observations), clôture par le responsable maintenance."""
    SOUCHE = 'OT'
    STATUTS = [('A_PLANIFIER', 'À planifier'), ('PLANIFIE', 'Planifié'), ('EN_COURS', 'En cours'),
               ('ATTENTE_PIECE', 'En attente de pièce'), ('TERMINE', 'Terminé — à clôturer'), ('CLOTURE', 'Clôturé'),
               ('ANNULE', 'Annulé')]
    OUVERTS = ('A_PLANIFIER', 'PLANIFIE', 'EN_COURS', 'ATTENTE_PIECE', 'TERMINE')
    ORIGINES = [('PLAN', 'Plan préventif'), ('DEMANDE', 'Demande d\'intervention'), ('MANUEL', 'Saisie directe'),
                ('CONTRAT', 'Visite contractuelle')]
    date = models.DateField('Créé le', default=timezone.localdate, editable=False)
    equipement = models.ForeignKey(Equipement, on_delete=models.PROTECT, related_name='ordres', verbose_name='Équipement',
                                   limit_choices_to={'actif': True}, help_text='Machine ou sous-ensemble concerné.')
    type = models.ForeignKey(TypeMaintenance, on_delete=models.PROTECT, related_name='ordres', verbose_name='Type',
                             limit_choices_to={'actif': True})
    priorite = models.CharField('Priorité', max_length=7, choices=PRIORITES, default='NORMALE')
    origine = models.CharField('Origine', max_length=7, choices=ORIGINES, default='MANUEL', editable=False)
    plan = models.ForeignKey(PlanPreventif, null=True, blank=True, on_delete=models.PROTECT, related_name='ordres', editable=False,
                             verbose_name='Plan préventif')
    demande = models.OneToOneField(DemandeIntervention, null=True, blank=True, on_delete=models.PROTECT, related_name='ordre',
                                   editable=False, verbose_name='Demande d\'intervention')
    description = models.TextField('Travaux à réaliser')
    duree_estimee = models.DecimalField('Durée estimée (heures)', max_digits=6, decimal_places=2, default=ZERO)
    # Planification
    technicien = models.ForeignKey(Technicien, null=True, blank=True, on_delete=models.PROTECT, related_name='ordres',
                                   limit_choices_to={'actif': True}, verbose_name='Technicien responsable')
    date_prevue = models.DateField('Date prévue', null=True, blank=True)
    arret_prevu_debut = models.DateTimeField('Arrêt négocié — début', null=True, blank=True)
    arret_prevu_fin = models.DateTimeField('Arrêt négocié — fin', null=True, blank=True)
    # Exécution
    debut = models.DateTimeField('Début de l\'intervention', null=True, blank=True)
    fin = models.DateTimeField('Fin de l\'intervention', null=True, blank=True)
    arret_debut = models.DateTimeField('Arrêt de l\'équipement', null=True, blank=True,
                                       help_text='Panne signalée à l\'arrêt, ou début de l\'arrêt planifié.')
    arret_fin = models.DateTimeField('Remise en service', null=True, blank=True)
    cause = models.ForeignKey(CauseDefaillance, null=True, blank=True, on_delete=models.PROTECT, related_name='ordres',
                              limit_choices_to={'actif': True}, verbose_name='Cause')
    remede = models.TextField('Remède apporté', blank=True)
    observations = models.TextField('Observations', blank=True)
    # Sous-traitance (§ 10.6)
    externe = models.BooleanField('Confié à un prestataire', default=False, editable=False)
    contrat = models.ForeignKey(ContratMaintenance, null=True, blank=True, on_delete=models.PROTECT, related_name='ordres', editable=False,
                                verbose_name='Contrat de maintenance')
    prestataire = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='ordres_travail', editable=False,
                                    verbose_name='Prestataire')
    commande = models.ForeignKey('achats.CommandeAchat', null=True, blank=True, on_delete=models.PROTECT, related_name='ordres_travail',
                                 editable=False, verbose_name='Commande de la prestation')
    # Clôture
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='A_PLANIFIER', editable=False)
    reprise = models.CharField('Statut à la reprise', max_length=13, blank=True, editable=False)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                   verbose_name='Clôturé par')
    date_cloture = models.DateField('Clôturé le', null=True, editable=False)

    class Meta:
        verbose_name = 'Ordre de travail'
        verbose_name_plural = 'Ordres de travail'
        ordering = ['-date', '-id']

    def clean(self):
        erreurs = {}
        if self.arret_prevu_debut and self.arret_prevu_fin and self.arret_prevu_fin <= self.arret_prevu_debut:
            erreurs['arret_prevu_fin'] = 'La fenêtre d\'arrêt se termine après son début.'
        if self.debut and self.fin and self.fin < self.debut:
            erreurs['fin'] = 'L\'intervention se termine après son début.'
        if self.arret_debut and self.arret_fin and self.arret_fin < self.arret_debut:
            erreurs['arret_fin'] = 'La remise en service suit l\'arrêt.'
        if erreurs:
            raise ValidationError(erreurs)

    def correctif(self):
        return self.type.famille == 'CORRECTIF'

    def duree_arret(self):
        return heures(self.arret_debut, self.arret_fin)
    duree_arret.short_description = 'Durée d\'arrêt (h)'

    def duree_intervention(self):
        return heures(self.debut, self.fin)
    duree_intervention.short_description = 'Durée de l\'intervention (h)'

    def instant_panne(self):
        return self.arret_debut or self.debut

    def heures_passees(self):
        return self.temps.aggregate(t=Sum('heures'))['t'] or ZERO
    heures_passees.short_description = 'Heures passées'

    def cout_main_oeuvre(self):
        return sum((t.cout() for t in self.temps.all()), ZERO)
    cout_main_oeuvre.short_description = 'Main-d\'œuvre (devise de la société)'

    def cout_pieces(self):
        from achats.models import LigneSortie
        return LigneSortie.objects.filter(sortie__ordre_travail=self, sortie__statut='VALIDE').aggregate(t=Sum('valeur'))['t'] or ZERO
    cout_pieces.short_description = 'Pièces (devise de la société)'

    def cout_sous_traitance(self):
        """La prestation reçue à la clôture de l'OT (RG-10.3) : au montant facturé une fois la facture validée, au prix de la
        commande jusque-là. Un forfait se facture par période, au contrat, pas à l'OT."""
        from achats.models import LigneReception
        if self.commande_id is None:
            return ZERO
        lignes = LigneReception.objects.filter(reception__commande_id=self.commande_id, reception__type='TRAVAUX',
                                               reception__statut='VALIDEE')
        return sum((montant_recu(lr) for lr in lignes.select_related('ligne__commande')), ZERO)
    cout_sous_traitance.short_description = 'Sous-traitance (devise de la société)'

    def cout_total(self):
        return self.cout_main_oeuvre() + self.cout_pieces() + self.cout_sous_traitance()
    cout_total.short_description = 'Coût total (devise de la société)'


class TempsPasse(models.Model):
    ordre = models.ForeignKey(OrdreTravail, on_delete=models.CASCADE, related_name='temps')
    technicien = models.ForeignKey(Technicien, on_delete=models.PROTECT, limit_choices_to={'actif': True}, verbose_name='Technicien')
    date = models.DateField('Date')
    heures = models.DecimalField('Heures', max_digits=5, decimal_places=2, validators=[MinValueValidator(Decimal('0.25'))])
    taux_horaire = models.DecimalField('Coût horaire (devise de la société)', max_digits=10, decimal_places=2, editable=False)

    class Meta:
        verbose_name = 'Temps passé'
        verbose_name_plural = 'Temps passés'
        ordering = ['date', 'id']

    def save(self, *args, **kwargs):
        if self.taux_horaire is None:                 # le taux du jour, figé : un changement de taux ne réécrit pas le passé
            self.taux_horaire = self.technicien.taux_horaire
        super().save(*args, **kwargs)

    def cout(self):
        return arrondi(self.heures * self.taux_horaire)
    cout.short_description = 'Coût (devise de la société)'


class PieceOT(models.Model):
    """Pièce prévue sur l'OT : réservée dès la planification, sortie du magasin à l'exécution (RG-10.2)."""
    ordre = models.ForeignKey(OrdreTravail, on_delete=models.CASCADE, related_name='pieces')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=STOCKABLES, verbose_name='Pièce ou consommable')
    quantite_prevue = models.DecimalField('Quantité prévue', max_digits=10, decimal_places=2,
                                          validators=[MinValueValidator(Decimal('0.01'))])

    class Meta:
        unique_together = [('ordre', 'article')]
        ordering = ['id']

    def __str__(self):
        return f'{self.article.designation} × {quantite(self.quantite_prevue)}'

    def quantite_sortie(self):
        from achats.models import LigneSortie
        return LigneSortie.objects.filter(sortie__ordre_travail_id=self.ordre_id, sortie__statut='VALIDE',
                                          article_id=self.article_id).aggregate(t=Sum('quantite'))['t'] or ZERO
    quantite_sortie.short_description = 'Sortie du magasin'

    def reste(self):
        return max(self.quantite_prevue - self.quantite_sortie(), ZERO)
    reste.short_description = 'Reste à sortir'


class PieceCritique(models.Model):
    """Pièce de rechange critique d'un site : son stock disponible est surveillé (§ 10.8)."""
    article = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=STOCKABLES, verbose_name='Pièce')
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Site')
    stock_minimum = models.DecimalField('Stock minimum', max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    quantite_reappro = models.DecimalField('Quantité à commander', max_digits=10, decimal_places=2,
                                           validators=[MinValueValidator(Decimal('0.01'))])
    equipements = models.ManyToManyField(Equipement, blank=True, related_name='pieces_critiques', verbose_name='Équipements concernés')

    class Meta:
        verbose_name = 'Pièce critique'
        verbose_name_plural = 'Pièces critiques'
        unique_together = [('article', 'usine')]
        ordering = ['usine', 'article__code']

    def __str__(self):
        return f'{self.article.code} — {self.usine.code}'

