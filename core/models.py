"""Socle commun : numérotation, centres de gestion, tiers, articles, stock, comptabilité."""
from datetime import date as date_type
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone

ZERO = Decimal('0')


class ErreurMetier(ValidationError):
    """Règle de gestion non respectée : le message est affiché tel quel à l'utilisateur."""


# ---------------------------------------------------------------- Paramètres

class Parametre(models.Model):
    cle = models.CharField('Clé', max_length=40, unique=True)
    libelle = models.CharField('Libellé', max_length=200)
    valeur = models.CharField('Valeur', max_length=100)

    class Meta:
        verbose_name = 'Paramètre'
        ordering = ['cle']

    def __str__(self):
        return f'{self.libelle} = {self.valeur}'


PARAMS_DEFAUT = {
    'DRC_REFERENCE': ('DRC de référence (%)', '60'),
    'POIDS_COLIS': ('Poids net d\'un colis (kg)', '1260'),
    'BALLES_PAR_COLIS': ('Nombre de balles par colis', '36'),
    'POIDS_BALLE': ('Poids d\'une balle (kg)', '35'),
    'POIDS_GODET': ('Poids d\'un godet de fond de tasse (kg)', '1000'),
    'CAPACITE_PALETTE': ('Colis par conteneur — palettisé', '16'),
    'CAPACITE_VRAC': ('Colis par conteneur — vrac', '17'),
    'PARAFISCALITE_KG': ('Parafiscalité (FCFA par kg)', '22'),
    'TS_DOUANE': ('TS douane par dossier (FCFA)', '20000'),
    'TAUX_AGIOS_TRESOR': ('Agios trésor (% des droits et taxes)', '0.2'),
    'TAUX_GESTION_CREDIT': ('Gestion crédit (% des droits et taxes)', '0.4'),
    'TAUX_DUS': ('Taux du DUS (% de la valeur CAF)', '1.5'),
    'FORFAIT_TRANSFERT_PORT': ('Transfert terre-plein → port, par conteneur (FCFA)', '75000'),
    'FORFAIT_FRANCHISE': ('Forfait franchise terre-plein, par conteneur (FCFA)', '25000'),
    'FRANCHISE_JOURS': ('Jours de franchise au terre-plein', '10'),
    'STOCKAGE_HORS_FRANCHISE': ('Stockage hors franchise, par jour et conteneur (FCFA)', '5000'),
    'FRAIS_TRANSIT_CONTENEUR': ('Frais de transit par conteneur (FCFA)', '120000'),
    'TARIF_VOYAGE_SIMPLE': ('Tarif voyage simple plateau (FCFA)', '150000'),
    'TARIF_VOYAGE_BITRAIN': ('Tarif voyage bi-train (FCFA)', '250000'),
    'MODE_INVENTAIRE': ('Mode d\'inventaire des achats stockés (PERMANENT ou INTERMITTENT)', 'PERMANENT'),
    'PIECES_IMPORT_OBLIGATOIRES': ('Pièces jointes exigées pour valider un dossier d\'import', '1'),
    'TAUX_TVA': ('Taux de TVA local (%)', '18'),
    'TOLERANCE_FACTURE': ('Tolérance d\'écart facture / réception (%)', '2'),
    'TOLERANCE_RAPPROCHEMENT': ('Tolérance de montant au rapprochement bancaire (FCFA)', '0'),
    'JOURS_RAPPROCHEMENT': ('Écart de date toléré au rapprochement bancaire (jours)', '5'),
    'SEUIL_TRESORERIE': ('Seuil d\'alerte du solde prévisionnel de trésorerie (FCFA)', '5000000'),
    'DELAI_PAIEMENT': ('Délai de paiement par défaut (jours)', '30'),
    'DATE_VERROU': ('Période verrouillée jusqu\'au (AAAA-MM-JJ, vide : aucune)', ''),
    'EXTENSIONS_PIECES': ('Formats de pièces jointes acceptés', 'pdf,jpg,jpeg,png,doc,docx,xls,xlsx,csv'),
}


def param_texte(cle):
    try:
        return Parametre.objects.get(cle=cle).valeur.strip()
    except Parametre.DoesNotExist:
        libelle, valeur = PARAMS_DEFAUT[cle]
        Parametre.objects.create(cle=cle, libelle=libelle, valeur=valeur)
        return valeur


def param(cle):
    """Valeur numérique d'un paramètre (créé avec sa valeur par défaut s'il manque)."""
    return Decimal(param_texte(cle).replace(',', '.'))


# ---------------------------------------------------------------- Souches

class Souche(models.Model):
    RAZ = [('JAMAIS', 'Jamais'), ('ANNUELLE', 'Chaque année'), ('MENSUELLE', 'Chaque mois')]
    ANNEE = [('', 'Non'), ('AAAA', 'Année (AAAA)'), ('AAAAMM', 'Année et mois (AAAAMM)')]
    code = models.CharField('Code souche', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    prefixe = models.CharField('Préfixe', max_length=20, blank=True)
    annee = models.CharField('Année dans le numéro', max_length=6, choices=ANNEE, blank=True)
    longueur = models.PositiveSmallIntegerField('Longueur du compteur', default=5)
    prochain = models.PositiveIntegerField('Prochain numéro', default=1)
    raz = models.CharField('Remise à zéro', max_length=10, choices=RAZ, default='ANNUELLE')
    periode_courante = models.CharField(max_length=6, blank=True, editable=False)
    active = models.BooleanField('Active', default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        if self.raz != 'JAMAIS' and not self.annee:
            raise ValidationError('Avec une remise à zéro, l\'année doit figurer dans le numéro.')
        if self.raz == 'MENSUELLE' and self.annee != 'AAAAMM':
            raise ValidationError('Une remise à zéro mensuelle exige le format AAAAMM.')
        if self.pk:
            ancien = Souche.objects.get(pk=self.pk)
            if ancien.code != self.code:
                raise ValidationError('Le code souche n\'est pas modifiable.')
            if self.prochain < ancien.prochain:
                raise ValidationError('Le prochain numéro ne peut être modifié qu\'à la hausse.')

    def exemple(self):
        return self._formater(timezone.localdate(), self.prochain)
    exemple.short_description = 'Prochain numéro attribué'

    def _formater(self, d, n):
        milieu = {'AAAA': f'{d:%Y}-', 'AAAAMM': f'{d:%Y%m}-'}.get(self.annee, '')
        return f'{self.prefixe}{milieu}{str(n).zfill(self.longueur)}'


def prochain_numero(code, d=None):
    """Attribue le prochain numéro de la souche, sans trou ni réutilisation."""
    d = d or timezone.localdate()
    with transaction.atomic():
        try:
            s = Souche.objects.select_for_update().get(code=code)
        except Souche.DoesNotExist:
            raise ErreurMetier(f'La souche de numérotation « {code} » n\'est pas paramétrée.')
        if not s.active:
            raise ErreurMetier(f'La souche « {code} » est inactive : aucun numéro ne peut être attribué.')
        periode = {'ANNUELLE': f'{d:%Y}', 'MENSUELLE': f'{d:%Y%m}'}.get(s.raz, '')
        if periode != s.periode_courante:
            if s.periode_courante or s.raz != 'JAMAIS':
                s.prochain = 1 if s.periode_courante else s.prochain
            s.periode_courante = periode
        n = s.prochain
        s.prochain = n + 1
        s.save()
        return s._formater(d, n)


class Document(models.Model):
    """Base des documents numérotés par souche."""
    SOUCHE = None
    numero = models.CharField('Numéro', max_length=40, unique=True, blank=True, editable=False)

    class Meta:
        abstract = True

    def code_souche(self):
        return self.SOUCHE

    def date_numerotation(self):
        d = getattr(self, 'date', None)
        return d if isinstance(d, date_type) else None

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = prochain_numero(self.code_souche(), self.date_numerotation())
        super().save(*args, **kwargs)

    def __str__(self):
        return self.numero


# ---------------------------------------------------------------- Organisation

class CentreGestion(models.Model):
    TYPES = [('USINE', 'Usine'), ('COLLECTE', 'Site de collecte'), ('SIEGE', 'Siège'), ('DIRECTION', 'Direction')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type = models.CharField('Type', max_length=10, choices=TYPES, default='USINE')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='enfants', verbose_name='Centre de gestion parent')
    utilisateurs = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='centres_gestion',
                                          verbose_name='Utilisateurs affectés')
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Centre de gestion'
        verbose_name_plural = 'Centres de gestion'
        ordering = ['code']
        permissions = [('vue_toutes_entites', 'Vue toutes entités')]

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        if self.pk and CentreGestion.objects.get(pk=self.pk).code != self.code:
            raise ValidationError('Le code n\'est pas modifiable après création.')


def centres_visibles(user):
    """Identifiants des centres visibles par l'utilisateur ; None = vue transverse."""
    if user.is_superuser or user.has_perm('core.vue_toutes_entites'):
        return None
    vus = set(user.centres_gestion.values_list('id', flat=True))
    a_explorer = set(vus)
    while a_explorer:
        enfants = set(CentreGestion.objects.filter(parent_id__in=a_explorer).values_list('id', flat=True)) - vus
        vus |= enfants
        a_explorer = enfants
    return vus


def filtrer_par_centre(qs, user, champ='centre_gestion'):
    vus = centres_visibles(user)
    if vus is None:
        return qs
    return qs.filter(models.Q(**{f'{champ}__isnull': True}) | models.Q(**{f'{champ}__in': vus}))


class Usine(models.Model):
    code = models.CharField('Code', max_length=10, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    centre_gestion = models.ForeignKey(CentreGestion, null=True, blank=True, on_delete=models.SET_NULL,
                                       verbose_name='Centre de gestion')

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


class Entrepot(models.Model):
    TYPES = [('FDT', 'Fond de tasse (carreau usine)'), ('ECART_DRC', 'Écart DRC'), ('PF', 'Produit fini'),
             ('QUARANTAINE', 'Quarantaine'), ('TERRE_PLEIN', 'Parc terre-plein'), ('PORT', 'Port'),
             ('EXPEDITION', 'Dépôt d\'expédition (conteneurs)'), ('MAGASIN', 'Magasin général (pièces, intrants)')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type = models.CharField('Type', max_length=12, choices=TYPES)
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Usine')

    class Meta:
        verbose_name = 'Entrepôt'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


def entrepot(type_, usine=None):
    qs = Entrepot.objects.filter(type=type_)
    e = (qs.filter(usine=usine).first() if usine else None) or qs.filter(usine__isnull=True).first() or qs.first()
    if not e:
        raise ErreurMetier(f'Aucun entrepôt de type « {dict(Entrepot.TYPES)[type_]} » n\'est paramétré.')
    return e


class CentreCout(models.Model):
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    centre_gestion = models.ForeignKey(CentreGestion, null=True, blank=True, on_delete=models.SET_NULL,
                                       verbose_name='Centre de gestion')
    achats_stockes = models.BooleanField('Centre des achats stockés', default=False,
                                         help_text='Imputé d\'office, sans modification possible, aux articles stockables.')
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Centre de coûts'
        verbose_name_plural = 'Centres de coûts'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


TYPES_ACHAT = [('STOCKABLE', 'Stockable'), ('CONSOMMABLE', 'Consommable'), ('SERVICE', 'Service / travaux')]


class CategorieArticle(models.Model):
    """Catégorie d'articles de frais généraux : règles héritées par les articles rattachés."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type_achat = models.CharField('Type', max_length=12, choices=TYPES_ACHAT, default='STOCKABLE')
    valorisation = models.CharField('Méthode de valorisation', max_length=6, default='CMUP',
                                    choices=[('CMUP', 'Coût moyen unitaire pondéré')])
    compte_stock = models.ForeignKey('Compte', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Compte de stock')
    compte_charge = models.ForeignKey('Compte', on_delete=models.PROTECT, related_name='+', verbose_name='Compte de charge')
    compte_variation = models.ForeignKey('Compte', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                         verbose_name='Compte de variation de stock')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name='Centre de coûts par défaut')

    class Meta:
        verbose_name = 'Catégorie d\'articles'
        verbose_name_plural = 'Catégories d\'articles'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        if self.type_achat == 'STOCKABLE' and not (self.compte_stock and self.compte_variation):
            raise ValidationError('Une catégorie stockable exige un compte de stock et un compte de variation de stock.')


class Article(models.Model):
    CATEGORIES = [('MP', 'Matière première (apport)'), ('ENCOURS', 'En-cours de production'),
                  ('PF', 'Produit fini'), ('DECLASSE', 'Produit déclassé'), ('CONTENEUR', 'Conteneur'),
                  ('FG', 'Frais généraux / stock'), ('SERVICE', 'Service')]
    SUIVIS = [('LOT', 'Par lot'), ('SERIE', 'Par numéro de série'), ('AUCUN', 'Aucun')]
    code = models.CharField('Code', max_length=20, unique=True)
    designation = models.CharField('Désignation', max_length=100)
    categorie = models.CharField('Nature', max_length=10, choices=CATEGORIES)
    suivi = models.CharField('Suivi', max_length=6, choices=SUIVIS, default='AUCUN')
    unite = models.CharField('Unité de stock', max_length=10, default='kg')
    # Frais généraux (module 2)
    famille = models.ForeignKey(CategorieArticle, null=True, blank=True, on_delete=models.PROTECT, related_name='articles',
                                verbose_name='Catégorie d\'articles')
    type_achat = models.CharField('Type', max_length=12, choices=TYPES_ACHAT, blank=True,
                                  help_text='Vide : repris de la catégorie.')
    unite_achat = models.CharField('Unité d\'achat', max_length=10, blank=True)
    poids_unitaire = models.DecimalField('Poids unitaire (kg)', max_digits=10, decimal_places=3, null=True, blank=True,
                                         help_text='Sert à la ventilation des frais d\'approche au poids.')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name='Centre de coûts')

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.code if not self.famille_id else f'{self.code} — {self.designation}'

    def save(self, *args, **kwargs):
        if self.famille_id:
            self.type_achat = self.type_achat or self.famille.type_achat
            self.unite_achat = self.unite_achat or self.unite
            if self.type_achat == 'STOCKABLE':
                # Règle générale : centre de coûts d'achats stockés imposé, non modifiable.
                self.centre_cout = CentreCout.objects.filter(achats_stockes=True).first() or self.centre_cout
            elif not self.centre_cout_id:
                self.centre_cout = self.famille.centre_cout
        super().save(*args, **kwargs)

    @property
    def stockable(self):
        return self.type_achat == 'STOCKABLE'

    def cmup(self):
        q, v = stock(article=self)
        return (v / q).quantize(Decimal('0.01')) if q > 0 else ZERO
    cmup.short_description = 'Coût moyen (CMUP)'

    def stock_total(self):
        return stock(article=self)[0]
    stock_total.short_description = 'Stock'


class Specifications(models.Model):
    """Les 7 tests qualité exigés (fiche client, contrat)."""
    p0_min = models.DecimalField('P0 mini', max_digits=6, decimal_places=2, null=True, blank=True)
    pri_min = models.DecimalField('PRI mini', max_digits=6, decimal_places=2, null=True, blank=True)
    ml_min = models.DecimalField('ML mini', max_digits=6, decimal_places=2, null=True, blank=True)
    ml_max = models.DecimalField('ML maxi', max_digits=6, decimal_places=2, null=True, blank=True)
    imp_max = models.DecimalField('Impuretés maxi', max_digits=6, decimal_places=3, null=True, blank=True)
    vm_max = models.DecimalField('Matières volatiles maxi', max_digits=6, decimal_places=3, null=True, blank=True)
    azote_max = models.DecimalField('Azote maxi', max_digits=6, decimal_places=3, null=True, blank=True)
    cendres_max = models.DecimalField('Cendres maxi', max_digits=6, decimal_places=3, null=True, blank=True)
    accepte_defaut_texture = models.BooleanField('Accepte les points blancs / défauts de texture', default=False)

    CHAMPS_SPEC = ['p0_min', 'pri_min', 'ml_min', 'ml_max', 'imp_max', 'vm_max', 'azote_max', 'cendres_max',
                   'accepte_defaut_texture']

    class Meta:
        abstract = True

    def copier_specs(self, source):
        for c in self.CHAMPS_SPEC:
            setattr(self, c, getattr(source, c))

    def a_des_specs(self):
        return any(getattr(self, c) is not None for c in self.CHAMPS_SPEC[:-1])

    def resume_specs(self):
        libs = [('p0_min', 'P0 ≥ {}'), ('pri_min', 'PRI ≥ {}'), ('ml_min', 'ML ≥ {}'), ('ml_max', 'ML ≤ {}'),
                ('imp_max', 'IMP ≤ {}'), ('vm_max', 'VM ≤ {}'), ('azote_max', 'N ≤ {}'), ('cendres_max', 'Cendres ≤ {}')]
        t = [f.format(format(getattr(self, c).normalize(), 'f')) for c, f in libs if getattr(self, c) is not None]
        if self.accepte_defaut_texture:
            t.append('défauts de texture acceptés')
        return ' · '.join(t) or '—'
    resume_specs.short_description = 'Spécifications'


class Tiers(Specifications):
    TYPES = [('PLANTEUR', 'Planteur'), ('COOPERATIVE', 'Coopérative'), ('FRAIS_GENERAUX', 'Fournisseur frais généraux'),
             ('TRANSITAIRE', 'Transitaire & transporteur'), ('CLIENT', 'Client')]
    MODES = [('VIREMENT', 'Virement bancaire'), ('CHEQUE', 'Chèque'), ('CAISSE', 'Caisse'), ('MOBILE', 'Mobile money')]
    SOUCHES = {'PLANTEUR': 'PLT', 'COOPERATIVE': 'COO', 'CLIENT': 'CLI', 'FRAIS_GENERAUX': 'FRN', 'TRANSITAIRE': 'TRS'}
    APPORTEURS = ('PLANTEUR', 'COOPERATIVE')

    code = models.CharField('Code', max_length=20, unique=True, blank=True,
                            help_text='Laisser vide pour une numérotation automatique.')
    nom = models.CharField('Nom', max_length=150)
    type = models.CharField('Type', max_length=15, choices=TYPES)
    cooperative = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='membres',
                                    limit_choices_to={'type': 'COOPERATIVE'}, verbose_name='Coopérative de rattachement')
    telephone = models.CharField('Téléphone', max_length=30, blank=True)
    localite = models.CharField('Localité / adresse', max_length=200, blank=True)
    mode_reglement = models.CharField('Mode de règlement', max_length=10, choices=MODES, default='VIREMENT')
    banque = models.CharField('Banque', max_length=100, blank=True)
    rib = models.CharField('RIB / IBAN', max_length=50, blank=True)
    numero_mobile = models.CharField('N° mobile money', max_length=30, blank=True)
    centre_gestion = models.ForeignKey(CentreGestion, null=True, blank=True, on_delete=models.SET_NULL,
                                       verbose_name='Centre de gestion')
    actif = models.BooleanField('Actif', default=True)
    # Clients
    devise = models.CharField('Devise', max_length=3, blank=True, default='EUR')
    incoterm = models.CharField('Incoterm', max_length=10, blank=True, default='FOB')
    conditions_paiement = models.CharField('Conditions de paiement', max_length=20, blank=True,
                                           choices=[('PREFINANCEMENT', 'Préfinancement'),
                                                    ('REMISE_DOC', 'Paiement contre remise documentaire')])
    adresse_livraison = models.CharField('Adresse de livraison', max_length=250, blank=True)
    documents_requis = models.TextField('Documents requis à l\'expédition (un par ligne)', blank=True)
    etranger = models.BooleanField('Fournisseur étranger (achats à l\'import)', default=False)

    class Meta:
        verbose_name_plural = 'Tiers'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.nom}'

    def clean(self):
        if self.pk:
            ancien = Tiers.objects.get(pk=self.pk)
            if ancien.code != self.code:
                raise ValidationError('Le code d\'un tiers est son identifiant : il n\'est pas modifiable.')
        if self.cooperative_id and self.type != 'PLANTEUR':
            raise ValidationError('Seul un planteur peut être rattaché à une coopérative.')

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = prochain_numero(self.SOUCHES[self.type])
        super().save(*args, **kwargs)

    @property
    def est_apporteur(self):
        return self.type in self.APPORTEURS

    def eudr(self):
        """Conforme EUDR si toutes ses parcelles géolocalisées sont conformes (et qu'il en a)."""
        parcelles = list(self.parcelles.all())
        return bool(parcelles) and all(p.conforme_eudr for p in parcelles)
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def solde_avances(self):
        return sum((a.solde() for a in self.avances.filter(statut='APPROUVEE')), ZERO)
    solde_avances.short_description = 'Solde d\'avances'


class Parcelle(models.Model):
    tiers = models.ForeignKey(Tiers, on_delete=models.CASCADE, related_name='parcelles')
    reference = models.CharField('Référence', max_length=40)
    latitude = models.DecimalField('Latitude', max_digits=9, decimal_places=6)
    longitude = models.DecimalField('Longitude', max_digits=9, decimal_places=6)
    superficie = models.DecimalField('Superficie (ha)', max_digits=8, decimal_places=2, null=True, blank=True)
    conforme_eudr = models.BooleanField('Conforme EUDR', default=False)

    class Meta:
        unique_together = [('tiers', 'reference')]
        ordering = ['reference']

    def __str__(self):
        return f'{self.reference} ({self.latitude}, {self.longitude})'


# ---------------------------------------------------------------- Stock

class MouvementStock(models.Model):
    date = models.DateField('Date')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, verbose_name='Article')
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Entrepôt')
    quantite = models.DecimalField('Quantité', max_digits=14, decimal_places=2)
    valeur = models.DecimalField('Valeur', max_digits=16, decimal_places=2, default=ZERO)
    lot = models.ForeignKey('planteurs.LotFDT', null=True, blank=True, on_delete=models.PROTECT,
                            related_name='mouvements', verbose_name='Lot')
    colis = models.ForeignKey('production.Colis', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='mouvements', verbose_name='N° de série')
    reference = models.CharField('Pièce', max_length=40)
    libelle = models.CharField('Libellé', max_length=150)

    class Meta:
        verbose_name = 'Mouvement de stock'
        verbose_name_plural = 'Mouvements de stock'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.reference} {self.article} {self.quantite}'


def mouvement(d, article, entrepot_, quantite, valeur, reference, libelle, lot=None, colis=None):
    if isinstance(article, str):
        article = Article.objects.get(code=article)
    return MouvementStock.objects.create(date=d, article=article, entrepot=entrepot_, quantite=quantite,
                                         valeur=Decimal(valeur).quantize(Decimal('0.01')), reference=reference,
                                         libelle=libelle, lot=lot, colis=colis)


def stock(**filtres):
    """(quantité, valeur) en stock pour les filtres donnés."""
    r = MouvementStock.objects.filter(**filtres).aggregate(q=Sum('quantite'), v=Sum('valeur'))
    return r['q'] or ZERO, r['v'] or ZERO


# ---------------------------------------------------------------- Comptabilité

class Compte(models.Model):
    numero = models.CharField('Numéro', max_length=12, unique=True)
    libelle = models.CharField('Libellé', max_length=120)

    class Meta:
        verbose_name = 'Compte général'
        verbose_name_plural = 'Comptes généraux'
        ordering = ['numero']

    def __str__(self):
        return f'{self.numero} {self.libelle}'


class Journal(models.Model):
    code = models.CharField('Code', max_length=6, unique=True)
    libelle = models.CharField('Libellé', max_length=80)

    class Meta:
        verbose_name_plural = 'Journaux'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


class RegleComptable(models.Model):
    EVENEMENTS = [
        ('AVANCE', 'Octroi d\'avance (numéraire)'), ('AVANCE_NATURE', 'Octroi d\'avance en nature'),
        ('FACTURE_FDT', 'Facture d\'achat du fond de tasse (décompte)'),
        ('RECUP_AVANCE', 'Récupération d\'avance'), ('RETENUE', 'Retenue coopérative'),
        ('REGLEMENT_VIREMENT', 'Règlement par virement'), ('REGLEMENT_CHEQUE', 'Règlement par chèque'),
        ('REGLEMENT_CAISSE', 'Règlement par caisse'), ('REGLEMENT_MOBILE', 'Règlement par mobile money'),
        ('CONSO_FDT', 'Consommation de fond de tasse en production'),
        ('ENTREE_PF', 'Entrée en stock du produit fini'),
        ('SORTIE_PF', 'Sortie de stock du produit fini expédié'),
        ('FACTURE_VENTE', 'Facture de vente export'),
        ('CHARGE_LOGISTIQUE', 'Réception de frais logistiques (charges à payer)'),
        ('RECEPTION_ACHAT', 'Réception d\'achat de frais généraux (biens reçus non facturés)'),
        ('SORTIE_MAGASIN', 'Sortie de stock magasin (consommation)'),
        ('ECART_INVENTAIRE', 'Écart d\'inventaire'),
        ('RECEPTION_FDT', 'Réception du fond de tasse (biens reçus non facturés)'),
        ('PRIME_FDT', 'Primes acquises ventilées sur le coût du fond de tasse'),
    ]
    evenement = models.CharField('Événement de gestion', max_length=20, choices=EVENEMENTS, unique=True)
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, verbose_name='Journal')
    compte_debit = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name='+', verbose_name='Compte débité')
    compte_credit = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name='+', verbose_name='Compte crédité')
    tiers_au_debit = models.BooleanField('Tiers porté au débit', default=False)
    tiers_au_credit = models.BooleanField('Tiers porté au crédit', default=False)

    class Meta:
        verbose_name = 'Règle de comptabilisation'
        verbose_name_plural = 'Règles de comptabilisation'
        ordering = ['evenement']

    def __str__(self):
        return self.get_evenement_display()


class Ecriture(Document):
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, verbose_name='Journal')
    date = models.DateField('Date')
    libelle = models.CharField('Libellé', max_length=150)
    piece = models.CharField('Pièce d\'origine', max_length=40, blank=True)

    class Meta:
        verbose_name = 'Écriture comptable'
        verbose_name_plural = 'Écritures comptables'
        ordering = ['-date', '-id']

    def code_souche(self):
        code = f'JRN-{self.journal.code}'
        Souche.objects.get_or_create(code=code, defaults=dict(
            libelle=f'Pièces du journal {self.journal.code}', prefixe=f'{self.journal.code}-', annee='AAAA',
            longueur=5, raz='ANNUELLE'))
        return code

    def total(self):
        return self.lignes.aggregate(t=Sum('debit'))['t'] or ZERO
    total.short_description = 'Montant'


class LigneEcriture(models.Model):
    ecriture = models.ForeignKey(Ecriture, on_delete=models.CASCADE, related_name='lignes')
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, verbose_name='Compte')
    tiers = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='lignes_comptables',
                              verbose_name='Tiers')
    debit = models.DecimalField('Débit', max_digits=16, decimal_places=2, default=ZERO)
    credit = models.DecimalField('Crédit', max_digits=16, decimal_places=2, default=ZERO)
    lettrage = models.CharField('Lettrage', max_length=8, blank=True)

    class Meta:
        ordering = ['id']

    def date(self):
        return self.ecriture.date

    def libelle(self):
        return self.ecriture.libelle
    libelle.short_description = 'Libellé'


def verifier_periode(d):
    """Refuse toute écriture datée dans une période verrouillée (clôture)."""
    verrou = param_texte('DATE_VERROU')
    if verrou and d <= date_type.fromisoformat(verrou):
        raise ErreurMetier(f'La période est verrouillée jusqu\'au {date_type.fromisoformat(verrou):%d/%m/%Y} : '
                           f'aucune écriture ne peut être datée du {d:%d/%m/%Y}.')


def compte(numero):
    if isinstance(numero, Compte):
        return numero
    try:
        return Compte.objects.get(numero=numero)
    except Compte.DoesNotExist:
        raise ErreurMetier(f'Le compte {numero} n\'existe pas au plan comptable.')


def ecrire(journal, d, libelle, lignes, piece=''):
    """Écriture à plusieurs lignes : [(compte, tiers, débit, crédit)]. Les lignes nulles sont ignorées."""
    verifier_periode(d)
    lignes = [(compte(c), t, Decimal(db).quantize(Decimal('0.01')), Decimal(cr).quantize(Decimal('0.01')))
              for c, t, db, cr in lignes]
    lignes = [l for l in lignes if l[2] or l[3]]
    if not lignes:
        return None
    if sum(l[2] for l in lignes) != sum(l[3] for l in lignes):
        raise ErreurMetier(f'Écriture déséquilibrée : {libelle}.')
    if not isinstance(journal, Journal):
        journal = Journal.objects.get(code=journal)
    e = Ecriture.objects.create(journal=journal, date=d, libelle=libelle, piece=piece)
    LigneEcriture.objects.bulk_create([LigneEcriture(ecriture=e, compte=c, tiers=t, debit=db, credit=cr)
                                       for c, t, db, cr in lignes])
    return e


def comptabiliser(evenement, d, libelle, montant, tiers=None, piece='', compte_debit=None, compte_credit=None):
    """Génère l'écriture d'un événement de gestion d'après sa règle paramétrée (RG-1.1).

    Les comptes de la règle peuvent être remplacés (catégorie d'articles, compte de trésorerie) ; un montant
    négatif inverse le sens de l'écriture.
    """
    montant = Decimal(montant).quantize(Decimal('0.01'))
    if montant == 0:
        return None
    try:
        r = RegleComptable.objects.select_related('journal').get(evenement=evenement)
    except RegleComptable.DoesNotExist:
        raise ErreurMetier(f'Aucune règle de comptabilisation pour « {dict(RegleComptable.EVENEMENTS)[evenement]} ».')
    d_, c_ = (ZERO, -montant) if montant < 0 else (montant, ZERO)
    return ecrire(r.journal, d, libelle, [
        (compte_debit or r.compte_debit, tiers if r.tiers_au_debit else None, d_, c_),
        (compte_credit or r.compte_credit, tiers if r.tiers_au_credit else None, c_, d_)], piece)


def lettrer(tiers, piece):
    """Lettre les lignes du tiers rattachées à une pièce si elles s'équilibrent."""
    lignes = LigneEcriture.objects.filter(tiers=tiers, ecriture__piece=piece, lettrage='')
    comptes = set(lignes.values_list('compte_id', flat=True))
    for compte_id in comptes:
        sel = lignes.filter(compte_id=compte_id)
        tot = sel.aggregate(d=Sum('debit'), c=Sum('credit'))
        if (tot['d'] or ZERO) == (tot['c'] or ZERO):
            n = LigneEcriture.objects.exclude(lettrage='').values('lettrage').distinct().count() + 1
            sel.update(lettrage=f'L{n:05d}')


# ---------------------------------------------------------------- Historique

class Historique(models.Model):
    date = models.DateTimeField('Date', auto_now_add=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                    verbose_name='Utilisateur')
    objet_type = models.CharField('Objet', max_length=60)
    objet_id = models.CharField(max_length=40)
    objet_repr = models.CharField('Référence', max_length=150)
    action = models.CharField('Action', max_length=60)
    detail = models.TextField('Détail', blank=True)

    class Meta:
        verbose_name = 'Historique'
        verbose_name_plural = 'Historique des modifications'
        ordering = ['-date', '-id']


def journaliser(user, obj, action, detail=''):
    Historique.objects.create(utilisateur=user if getattr(user, 'pk', None) else None,
                              objet_type=obj._meta.verbose_name.capitalize(), objet_id=str(obj.pk),
                              objet_repr=str(obj)[:150], action=action, detail=detail)


# ---------------------------------------------------------------- Pièces jointes (RG-2.2)

class PieceJointe(models.Model):
    TYPES = [('FACTURE', 'Facture fournisseur'), ('BL', 'Bon de livraison'), ('DEVIS', 'Devis / offre'),
             ('CONTRAT', 'Contrat'), ('CERTIFICAT', 'Certificat'), ('DOUANE', 'Justificatif douanier'),
             ('PHOTO', 'Photo'), ('AUTRE', 'Autre')]
    objet_type = models.CharField(max_length=60)
    objet_id = models.PositiveIntegerField()
    fichier = models.FileField('Fichier', upload_to='pieces/%Y/%m/')
    libelle = models.CharField('Libellé', max_length=120)
    type_piece = models.CharField('Type de pièce', max_length=10, choices=TYPES, default='AUTRE')
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date']
        indexes = [models.Index(fields=['objet_type', 'objet_id'])]

    @staticmethod
    def de(obj):
        return PieceJointe.objects.filter(objet_type=obj._meta.label, objet_id=obj.pk)


# ---------------------------------------------------------------- Trésorerie

class CompteTresorerie(models.Model):
    TYPES = [('CAISSE', 'Caisse'), ('BANQUE', 'Compte bancaire'), ('MOBILE', 'Mobile money')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type = models.CharField('Type', max_length=8, choices=TYPES)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, verbose_name='Compte général')
    devise = models.CharField('Devise', max_length=3, default='XOF')
    solde_initial = models.DecimalField('Solde initial', max_digits=18, decimal_places=2, default=ZERO)
    mode_defaut = models.CharField('Compte par défaut pour le mode de règlement', max_length=10, choices=Tiers.MODES,
                                   blank=True)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Compte de trésorerie'
        verbose_name_plural = 'Comptes de caisse et de banque'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle} ({self.devise})'

    def solde(self):
        return self.solde_initial + (self.mouvements.aggregate(t=Sum('montant'))['t'] or ZERO)
    solde.short_description = 'Solde'

    def contre_valeur(self):
        return self.solde_initial * (ZERO if self.devise != 'XOF' else 1) + \
            (self.mouvements.aggregate(t=Sum('contre_valeur'))['t'] or ZERO)

    def non_rapproche(self):
        return self.mouvements.filter(ligne_releve__isnull=True).count()
    non_rapproche.short_description = 'Mouvements non rapprochés'


def compte_tresorerie(mode):
    ct = CompteTresorerie.objects.filter(mode_defaut=mode, actif=True).first()
    if not ct and mode == 'CHEQUE':          # les chèques sont tirés sur le compte bancaire d'exploitation
        ct = CompteTresorerie.objects.filter(mode_defaut='VIREMENT', actif=True).first()
    if not ct:
        raise ErreurMetier(f'Aucun compte de trésorerie par défaut pour le mode « {dict(Tiers.MODES)[mode]} ».')
    return ct


class MouvementTresorerie(models.Model):
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='mouvements',
                                          verbose_name='Compte de trésorerie')
    date = models.DateField('Date')
    libelle = models.CharField('Libellé', max_length=150)
    reference = models.CharField('Référence de paiement', max_length=40)
    montant = models.DecimalField('Montant (devise du compte)', max_digits=18, decimal_places=2)
    contre_valeur = models.DecimalField('Contre-valeur (FCFA)', max_digits=18, decimal_places=2)

    class Meta:
        verbose_name = 'Mouvement de trésorerie'
        verbose_name_plural = 'Mouvements de trésorerie'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.reference} {self.montant}'

    def rapproche(self):
        return hasattr(self, 'ligne_releve')
    rapproche.short_description = 'Rapproché'
    rapproche.boolean = True


def mouvement_tresorerie(ct, d, libelle, reference, montant, contre_valeur=None):
    return MouvementTresorerie.objects.create(compte_tresorerie=ct, date=d, libelle=libelle, reference=reference,
                                              montant=montant, contre_valeur=montant if contre_valeur is None else contre_valeur)
