"""Socle commun : numérotation, centres de gestion, tiers, articles, stock, comptabilité."""
from collections import namedtuple
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date as date_type
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import Min, Sum
from django.dispatch import Signal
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

    def clean(self):
        if self.cle in CLES_MODES_INVENTAIRE and (self.valeur or '').strip().upper() not in dict(MODES_INVENTAIRE):
            raise ValidationError({'valeur': 'Valeur attendue : PERMANENT ou INTERMITTENT.'})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        vider_cache_parametres()

    def delete(self, *args, **kwargs):
        resultat = super().delete(*args, **kwargs)
        vider_cache_parametres()
        return resultat


PARAMS_DEFAUT = {
    'DRC_REFERENCE': ('DRC de référence (%)', '60'),
    'POIDS_COLIS': ('Poids net d\'un colis (kg)', '1260'),
    'BALLES_PAR_COLIS': ('Nombre de balles par colis', '36'),
    'POIDS_BALLE': ('Poids d\'une balle (kg)', '35'),
    'POIDS_GODET': ('Poids d\'un godet de fond de tasse (kg)', '1000'),
    'CAPACITE_PALETTE': ('Colis par conteneur — palettisé', '16'),
    'CAPACITE_VRAC': ('Colis par conteneur — vrac', '17'),
    'PARAFISCALITE_KG': ('Parafiscalité (par kg)', '22'),
    'TS_DOUANE': ('TS douane par dossier', '20000'),
    'TAUX_AGIOS_TRESOR': ('Agios trésor (% des droits et taxes)', '0.2'),
    'TAUX_GESTION_CREDIT': ('Gestion crédit (% des droits et taxes)', '0.4'),
    'TAUX_DUS': ('Taux du DUS (% du prix de référence CAF du mois)', '1.5'),
    'FRANCHISE_JOURS': ('Jours de franchise au terre-plein', '10'),
    'MODE_INVENTAIRE': ('Mode d\'inventaire des achats stockés (PERMANENT ou INTERMITTENT)', 'PERMANENT'),
    'MODE_INVENTAIRE_FDT': ('Mode d\'inventaire du fond de tasse (PERMANENT ou INTERMITTENT)', 'PERMANENT'),
    'MODE_INVENTAIRE_PF': ('Mode d\'inventaire des produits finis (PERMANENT ou INTERMITTENT)', 'PERMANENT'),
    'FOURNISSEUR_DEMANDE_ACHAT': ('Fournisseur générique des demandes d\'achat (code du fournisseur)', ''),
    'PIECES_IMPORT_OBLIGATOIRES': ('Pièces jointes exigées pour valider un dossier d\'import', '1'),
    'TOLERANCE_FACTURE': ('Tolérance d\'écart facture / réception (%)', '2'),
    'TOLERANCE_RAPPROCHEMENT': ('Tolérance de montant au rapprochement bancaire (devise de la société)', '0'),
    'JOURS_RAPPROCHEMENT': ('Écart de date toléré au rapprochement bancaire (jours)', '5'),
    'SEUIL_TRESORERIE': ('Seuil d\'alerte du solde prévisionnel de trésorerie (devise de la société)', '5000000'),
    'DELAI_PAIEMENT': ('Délai de paiement par défaut (jours)', '30'),
    'HEURE_RECAPITULATIF': ('Heure d\'envoi du récapitulatif quotidien des tâches par courriel (0 à 23)', '7'),
    'DATE_VERROU': ('Période verrouillée jusqu\'au (AAAA-MM-JJ, vide : aucune)', ''),
    'EXTENSIONS_PIECES': ('Formats de pièces jointes acceptés', 'pdf,jpg,jpeg,png,doc,docx,xls,xlsx,csv'),
    'BUDGET_DOUBLONS': ('Import des budgets — lignes en doublon (FUSIONNER ou REJETER)', 'FUSIONNER'),
    'BUDGET_NON_DECAISSES': ('Budget — comptes sans flux de trésorerie (débuts de numéro, séparés par des virgules)',
                             '68,69,73'),
    'CAPEX_DEPASSEMENT': ('CAPEX — commande dépassant la dotation du bon (BLOQUER ou ALERTER)', 'BLOQUER'),
    'NDF_PIECES_OBLIGATOIRES': ('Justificatifs exigés pour soumettre une note de frais', '1'),
    'NDF_JUSTIFICATIF_PAR_LIGNE': ('Notes de frais — un justificatif exigé par dépense (OUI ou NON)', 'NON'),
    'POINTAGE_TOLERANCE_MINUTES': ('Pointage — tolérance de retard ou de départ anticipé (minutes)', '5'),
    'POINTAGE_DOUBLON_MINUTES': ('Pointage — deux pointages de même sens en moins de N minutes font un doublon', '5'),
    'POINTAGE_MARGE_HEURES': ('Pointage — avance maximale d\'une entrée sur l\'horaire théorique (heures)', '2'),
    'POINTAGE_PIN_ESSAIS': ('Borne de pointage — codes PIN erronés avant verrouillage', '5'),
    'POINTAGE_PIN_VERROU_MINUTES': ('Borne de pointage — durée du verrouillage (minutes)', '15'),
    'PAIE_HEURES_MENSUELLES': ('Paie — durée mensuelle de référence (heures)', '173.33'),
    'PAIE_HS_RANG1_HEURES': ('Paie — heures supplémentaires du premier rang, par semaine', '6'),
    'PAIE_JOURS_OUVRABLES_MOIS': ('Paie — jours ouvrables moyens du mois (salaire journalier)', '26'),
    'ITS_PARTS_SEUL': ('ITS — parts d\'une personne seule', '1'),
    'ITS_PARTS_MARIE': ('ITS — parts d\'un couple marié', '2'),
    'ITS_PART_ENFANT': ('ITS — part par enfant à charge', '0.5'),
    'ITS_PARTS_MAX': ('ITS — nombre de parts maximal', '5'),
    'RECRUTEMENT_SEUIL_DIRECTION': ('Recrutement — masse salariale annuelle à partir de laquelle la direction valide (devise de la société)',
                                    '6000000'),
    'RECRUTEMENT_DELAI_CNPS': ('Recrutement — délai de déclaration de l\'embauche à la CNPS (jours)', '8'),
    'RECRUTEMENT_ALERTE_ESSAI': ('Recrutement — alerte avant la fin de la période d\'essai sans visite médicale (jours)', '7'),
    'ENTRETIEN_ECHELLE': ('Entretiens de carrière — note globale maximale', '5'),
    'ENTRETIEN_PREAVIS': ('Entretiens de carrière — préparés ce nombre de jours avant leur échéance', '30'),
    'FDFP_RUBRIQUES': ('FDFP — codes des rubriques de paie de la taxe d\'apprentissage et de la formation continue', 'FDFP_TA,FDFP_FPC'),
    'CONGES_MOIS_REFERENCE': ('Congés — premier mois de la période de référence (1 : janvier)', '1'),
    'PERMISSIONS_JOURS_REMUNERES_AN': ('Permissions familiales — jours rémunérés par an (RG-7.3)', '10'),
    'MAINTENANCE_ANTICIPATION': ('Maintenance — jours d\'anticipation des OT préventifs à date (RG-10.1)', '15'),
    'PARC_TOLERANCE_CONSOMMATION': ('Parc automobile — tolérance de consommation de carburant avant dérive (%)', '15'),
}


# Inventaire permanent ou intermittent (M2-2) : un mode par famille de stock, chacun dans son paramètre.
MODES_INVENTAIRE = [('PERMANENT', 'Permanent'), ('INTERMITTENT', 'Intermittent')]
FAMILLES_STOCK = {'ACHATS': ('MODE_INVENTAIRE', 'Achats stockés'), 'FDT': ('MODE_INVENTAIRE_FDT', 'Fond de tasse'),
                  'PF': ('MODE_INVENTAIRE_PF', 'Produits finis')}
CLES_MODES_INVENTAIRE = {cle for cle, _ in FAMILLES_STOCK.values()}

# Le temps d'une requête (core.middleware.CacheParametres), chaque paramètre n'est lu qu'une fois ; l'enregistrement ou
# la suppression d'un paramètre vide le cache. Hors requête (commandes, tâches planifiées), tout est relu à chaque fois.
_CACHE_PARAMETRES = ContextVar('cache_parametres', default=None)


@contextmanager
def parametres_en_cache():
    jeton = _CACHE_PARAMETRES.set({})
    try:
        yield
    finally:
        _CACHE_PARAMETRES.reset(jeton)


def vider_cache_parametres():
    cache = _CACHE_PARAMETRES.get()
    if cache is not None:
        cache.clear()


def param_texte(cle):
    cache = _CACHE_PARAMETRES.get()
    if cache is not None and cle in cache:
        return cache[cle]
    try:
        valeur = Parametre.objects.get(cle=cle).valeur.strip()
    except Parametre.DoesNotExist:
        libelle, valeur = PARAMS_DEFAUT[cle]
        Parametre.objects.create(cle=cle, libelle=libelle, valeur=valeur)
    if cache is not None:
        cache[cle] = valeur
    return valeur


def mode_inventaire(famille):
    """PERMANENT ou INTERMITTENT : le mode d'inventaire en vigueur pour la famille de stock (clé de FAMILLES_STOCK)."""
    return 'INTERMITTENT' if param_texte(FAMILLES_STOCK[famille][0]).upper() == 'INTERMITTENT' else 'PERMANENT'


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


class CompteurSouche(models.Model):
    """Compteur d'une période passée : un document antidaté y reprend la suite, sans réutiliser de numéro."""
    souche = models.ForeignKey(Souche, on_delete=models.CASCADE, related_name='compteurs')
    periode = models.CharField(max_length=6)
    prochain = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['souche', 'periode'], name='un_compteur_par_periode')]


def _documents(base=None):
    """Tous les modèles de documents numérotés par souche."""
    for modele in (base or Document).__subclasses__():
        yield from _documents(modele)
        if not modele._meta.abstract:
            yield modele


def _dernier_numero_porte(souche, d):
    """Plus grand compteur déjà porté par une pièce de la période de `d` sur cette souche."""
    debut = souche._formater(d, 0)[:-souche.longueur]
    dernier = 0
    for modele in _documents():
        for numero in modele.objects.filter(numero__startswith=debut).values_list('numero', flat=True):
            if numero[len(debut):].isdigit():
                dernier = max(dernier, int(numero[len(debut):]))
    return dernier


def prochain_numero(code, d=None):
    """Attribue le prochain numéro de la souche, sans trou ni réutilisation.

    La souche porte le compteur de sa période la plus récente ; les périodes antérieures gardent le leur.
    """
    d = d or timezone.localdate()
    with transaction.atomic():
        try:
            s = Souche.objects.select_for_update().get(code=code)
        except Souche.DoesNotExist:
            raise ErreurMetier(f'La souche de numérotation « {code} » n\'est pas paramétrée.')
        if not s.active:
            raise ErreurMetier(f'La souche « {code} » est inactive : aucun numéro ne peut être attribué.')
        periode = {'ANNUELLE': f'{d:%Y}', 'MENSUELLE': f'{d:%Y%m}'}.get(s.raz, '')
        if s.periode_courante and periode < s.periode_courante:          # document antidaté
            compteur, cree = CompteurSouche.objects.select_for_update().get_or_create(souche=s, periode=periode)
            if cree:                     # période antérieure aux compteurs : la suite se déduit des pièces existantes
                compteur.prochain = _dernier_numero_porte(s, d) + 1
            n = compteur.prochain
            compteur.prochain = n + 1
            compteur.save()
            return s._formater(d, n)
        if periode != s.periode_courante:
            if s.periode_courante:                                       # nouvelle période : l'ancienne garde son compteur
                CompteurSouche.objects.update_or_create(souche=s, periode=s.periode_courante, defaults={'prochain': s.prochain})
                s.prochain = 1
            s.periode_courante = periode
        n = s.prochain
        s.prochain = n + 1
        s.save()
        return s._formater(d, n)


class CertifiableFNE(models.Model):
    """Document certifié par la plateforme de facture normalisée électronique (FNE) de la DGI : facture de vente, facture
    d'avoir, bordereau d'achat de produits agricoles. Les identifiants rendus par la plateforme sont conservés."""
    FNE_STATUTS = [('', 'Hors FNE'), ('A_CERTIFIER', 'À certifier'), ('CERTIFIEE', 'Certifiée par la FNE'),
                   ('MANUELLE', 'Certifiée sur la plateforme de la DGI (numéro saisi)'), ('ECHEC', 'Échec — à retransmettre')]
    fne_statut = models.CharField('Certification FNE', max_length=12, choices=FNE_STATUTS, default='', blank=True,
                                  editable=False)
    fne_reference = models.CharField('Numéro FNE', max_length=40, blank=True, editable=False)
    fne_token = models.CharField('Lien de vérification (QR code)', max_length=300, blank=True, editable=False)
    fne_id = models.CharField('Identifiant FNE', max_length=60, blank=True, editable=False)
    fne_items = models.JSONField('Articles certifiés', default=dict, blank=True, editable=False)
    fne_date = models.DateTimeField('Certifié le', null=True, blank=True, editable=False)
    fne_message = models.TextField('Message de la FNE', blank=True, editable=False)

    class Meta:
        abstract = True

    def certifiee(self):
        return self.fne_statut in ('CERTIFIEE', 'MANUELLE')
    certifiee.short_description = 'Certifié FNE'
    certifiee.boolean = True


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


def acces_rh(user):
    """Accès aux données individuelles des salariés (§ 0.3) : département RH (centre de gestion « RH ») ou droit explicite
    « Accès données RH ». La vue transverse sur toutes les entités n'y donne pas droit."""
    return user.is_superuser or user.has_perm('core.acces_donnees_rh') or user.centres_gestion.filter(code='RH').exists()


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


# Axe analytique principal (§ 9.1.1) : les cinq activités de la chaîne de valeur.
ACTIVITES = [('ACHAT_FDT', 'Coût d\'achat FDT'), ('USINAGE', 'Coût d\'usinage'), ('MISE_A_FOB', 'Frais de mise à FOB'),
             ('FRAIS_VENTE', 'Autres frais sur vente'), ('ADMINISTRATIF', 'Frais administratifs')]
# Le compte de résultat de gestion y ajoute les deux rubriques de produits.
RUBRIQUES = [('CA', 'Chiffre d\'affaires')] + ACTIVITES + [('STOCK_PF', 'Variation du stock de produits finis')]


class ZoneCollecte(models.Model):
    """Bassin de collecte (axe croisé § 9.1.2) : porté par la fiche de l'apporteur et par les centres de collecte."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Zone de collecte'
        verbose_name_plural = 'Zones de collecte'
        ordering = ['code']

    def __str__(self):
        return self.libelle


class Campagne(models.Model):
    """Campagne (axe croisé § 9.1.2) : chaque écriture analytique s'y rattache par sa date."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    date_debut = models.DateField('Début')
    date_fin = models.DateField('Fin')

    class Meta:
        ordering = ['-date_debut']

    def __str__(self):
        return self.libelle

    def clean(self):
        if self.date_debut and self.date_fin:
            if self.date_fin < self.date_debut:
                raise ValidationError('La campagne se termine avant d\'avoir commencé.')
            autre = Campagne.objects.exclude(pk=self.pk).filter(date_debut__lte=self.date_fin,
                                                                date_fin__gte=self.date_debut).first()
            if autre:
                raise ValidationError(f'Ces dates chevauchent la campagne « {autre.libelle} ».')


def campagne_du(d):
    return Campagne.objects.filter(date_debut__lte=d, date_fin__gte=d).first()


class CentreCout(models.Model):
    TYPES = [('PRINCIPAL', 'Centre principal'), ('INDIRECT', 'Charge indirecte à répartir'), ('STOCK', 'Centre de stock')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type = models.CharField('Type', max_length=10, choices=TYPES, default='PRINCIPAL',
                            help_text='Un centre principal porte une activité. Une charge indirecte (véhicule, énergie…) '
                                      'est répartie chaque mois sur les centres principaux selon ses unités d\'œuvre. '
                                      'Un centre de stock porte les achats et productions non encore consommés.')
    activite = models.CharField('Activité', max_length=15, choices=ACTIVITES, blank=True)
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Usine / site')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Zone de collecte')
    unite_oeuvre = models.CharField('Unité d\'œuvre', max_length=30, blank=True,
                                    help_text='Pour une charge indirecte : km, heures machine, tonnes transportées…')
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

    def _normaliser(self):
        if self.achats_stockes:
            self.type = 'STOCK'
        if self.type != 'PRINCIPAL':
            self.activite = ''               # son coût n'entre dans une activité qu'une fois consommé ou réparti

    def clean(self):
        self._normaliser()
        if self.type == 'PRINCIPAL' and not self.activite:
            raise ValidationError({'activite': 'Un centre principal se rattache à l\'une des cinq activités.'})
        if self.type == 'INDIRECT' and not self.unite_oeuvre:
            raise ValidationError({'unite_oeuvre': 'Indiquez l\'unité d\'œuvre qui servira à répartir cette charge.'})

    def save(self, *args, **kwargs):
        self._normaliser()
        super().save(*args, **kwargs)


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


# ---------------------------------------------------------------- Devises (M6-1)

# Référentiel livré : code, libellé, symbole, décimales, unité et unités en toutes lettres, sous-unité et sous-unités,
# liaison après un million exact (« un million de francs CFA », « un million d'euros »).
CHAMPS_DEVISE = ('code', 'libelle', 'symbole', 'decimales', 'unite', 'unites', 'sous_unite', 'sous_unites', 'apres_million')
DEVISES_COURANTES = [
    ('XOF', 'Franc CFA (UEMOA)', 'FCFA', 0, 'franc CFA', 'francs CFA', '', '', 'de'),
    ('XAF', 'Franc CFA (CEMAC)', 'FCFA', 0, 'franc CFA', 'francs CFA', '', '', 'de'),
    ('EUR', 'Euro', '€', 2, 'euro', 'euros', 'centime', 'centimes', "d'"),
    ('USD', 'Dollar des États-Unis', '$ US', 2, 'dollar US', 'dollars US', 'cent', 'cents', 'de'),
    ('GBP', 'Livre sterling', '£', 2, 'livre sterling', 'livres sterling', 'penny', 'pence', 'de'),
    ('CHF', 'Franc suisse', 'CHF', 2, 'franc suisse', 'francs suisses', 'centime', 'centimes', 'de'),
    ('CAD', 'Dollar canadien', '$ CA', 2, 'dollar canadien', 'dollars canadiens', 'cent', 'cents', 'de'),
    ('JPY', 'Yen', '¥', 0, 'yen', 'yens', '', '', 'de'),
    ('CNY', 'Yuan renminbi', 'CNY', 2, 'yuan', 'yuans', 'fen', 'fens', 'de'),
    ('GHS', 'Cedi', 'GH₵', 2, 'cedi', 'cedis', 'pesewa', 'pesewas', 'de'),
    ('NGN', 'Naira', '₦', 2, 'naira', 'nairas', 'kobo', 'kobos', 'de'),
    ('MAD', 'Dirham marocain', 'DH', 2, 'dirham', 'dirhams', 'centime', 'centimes', 'de'),
    ('ZAR', 'Rand', 'R', 2, 'rand', 'rands', 'cent', 'cents', 'de'),
]
FRANCS_CFA = ('XOF', 'XAF')
PARITE_EURO = Decimal('655.957')               # francs CFA pour 1 euro : parité fixe des deux zones


class Devise(models.Model):
    """Référentiel des devises : la devise de tenue de la société, celles des tiers, des documents et des comptes."""
    APRES_MILLION = [('de', 'de — un million de francs'), ("d'", 'd\' — un million d\'euros')]
    code = models.CharField('Code ISO', max_length=3, unique=True,
                            validators=[RegexValidator(r'^[A-Z]{3}$', 'Trois lettres majuscules (code ISO).')])
    libelle = models.CharField('Libellé', max_length=60)
    symbole = models.CharField('Symbole d\'affichage', max_length=10, help_text='FCFA, €, $ US…')
    decimales = models.PositiveSmallIntegerField('Décimales', default=2, validators=[MaxValueValidator(4)],
                                                 help_text='0 pour le franc CFA et le yen, 2 pour la plupart des devises.')
    unite = models.CharField('Unité en lettres (singulier)', max_length=40)
    unites = models.CharField('Unité en lettres (pluriel)', max_length=40)
    sous_unite = models.CharField('Sous-unité en lettres (singulier)', max_length=40, blank=True)
    sous_unites = models.CharField('Sous-unité en lettres (pluriel)', max_length=40, blank=True)
    apres_million = models.CharField('Après un million exact', max_length=2, choices=APRES_MILLION, default='de')

    class Meta:
        verbose_name = 'Devise'
        verbose_name_plural = 'Référentiel des devises'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        ancienne = Devise.objects.filter(pk=self.pk).values_list('decimales', flat=True).first()
        if ancienne is not None and ancienne != self.decimales and self.code == code_devise_societe() \
                and Ecriture.objects.exists():
            raise ValidationError({'decimales': 'Les décimales de la devise de tenue ne se changent plus : la '
                                                'comptabilité est ouverte.'})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        vider_cache_parametres()

    def delete(self, *args, **kwargs):
        resultat = super().delete(*args, **kwargs)
        vider_cache_parametres()
        return resultat


_CLE_DEVISE_SOCIETE = '__devise_societe__'


def devise_societe():
    """La devise de tenue de la comptabilité : celle de la fiche Identité, XOF tant que la fiche n'existe pas (sans la
    créer). Lue une fois par requête, dans le cache des paramètres."""
    cache = _CACHE_PARAMETRES.get()
    if cache is not None and _CLE_DEVISE_SOCIETE in cache:
        return cache[_CLE_DEVISE_SOCIETE]
    societe = Societe.objects.select_related('devise').order_by('pk').first()
    devise = societe.devise if societe else (Devise.objects.filter(code='XOF').first()
                                             or Devise(**dict(zip(CHAMPS_DEVISE, DEVISES_COURANTES[0]))))
    if cache is not None:
        cache[_CLE_DEVISE_SOCIETE] = devise
    return devise


def code_devise_societe():
    """Code de la devise de tenue : le défaut des champs « devise » des documents et des comptes locaux."""
    return devise_societe().code


def _devise(devise):
    """Le Devise désigné par un Devise, un code ou None (la devise de tenue) ; None pour un code hors du référentiel."""
    if devise is None:
        return devise_societe()
    if isinstance(devise, Devise):
        return devise
    societe = devise_societe()
    if devise == societe.code:
        return societe
    cache, cle = _CACHE_PARAMETRES.get(), ('devise', devise)
    if cache is not None and cle in cache:
        return cache[cle]
    trouvee = Devise.objects.filter(code=devise).first()
    if cache is not None:
        cache[cle] = trouvee
    return trouvee


def arrondi(montant, devise=None):
    """Le montant arrondi au plus proche, la moitié vers le haut, aux décimales de la devise : la devise de tenue par
    défaut, sinon un Devise ou un code ; un code hors du référentiel vaut deux décimales."""
    d = _devise(devise)
    return Decimal(montant).quantize(Decimal(1).scaleb(-(d.decimales if d is not None else 2)), rounding=ROUND_HALF_UP)


def est_locale(code):
    """Vrai si le code est celui de la devise de tenue."""
    return code == devise_societe().code


def en_devise_societe(montant, cours):
    """La conversion dans la devise de tenue (montant × cours), arrondie à ses décimales."""
    return arrondi(Decimal(montant) * Decimal(cours))


def montant_affiche(valeur, devise=None):
    """« 1 234 567 FCFA », « 1 234,50 € », « 45,73 EUR » : le montant arrondi à sa devise, suivi du symbole de la devise
    de tenue, ou du code ISO d'une autre devise."""
    from .crud import nombre
    societe = devise_societe()
    code = devise.code if isinstance(devise, Devise) else (devise or societe.code)
    return f'{nombre(arrondi(valeur, _devise(devise) or code))} {societe.symbole if code == societe.code else code}'


def valider_devise(code):
    """Validateur des champs « devise » : le code doit figurer au référentiel."""
    if code and not Devise.objects.filter(code=code).exists():
        raise ValidationError(f'Devise inconnue : {code}. Ajoutez-la au référentiel des devises (Paramétrage).')


def charger_devises():
    """Crée les devises courantes absentes du référentiel, sans toucher aux autres ; rend le nombre de devises créées."""
    return sum(Devise.objects.get_or_create(code=v[0], defaults=dict(zip(CHAMPS_DEVISE[1:], v[1:])))[1]
               for v in DEVISES_COURANTES)


def _modeles_a_devise():
    """Les modèles qui portent un code de devise dans un champ texte « devise » (hors modèles mandataires)."""
    from django.apps import apps
    for modele in apps.get_models():
        champ = next((f for f in modele._meta.concrete_fields if f.name == 'devise'), None)
        if isinstance(champ, models.CharField) and not modele._meta.proxy:
            yield modele


def completer_referentiel():
    """Ajoute au référentiel chaque code déjà employé par un champ texte « devise » d'un modèle (libellé, symbole et
    unités égaux au code, deux décimales) ; rend les codes ajoutés, triés."""
    employes = set()
    for modele in _modeles_a_devise():
        employes.update(modele._default_manager.order_by().values_list('devise', flat=True).distinct())
    nouveaux = sorted(c for c in employes - set(Devise.objects.values_list('code', flat=True)) if c)
    for code in nouveaux:
        Devise.objects.create(code=code, libelle=code, symbole=code, decimales=2, unite=code, unites=code)
    return nouveaux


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
             ('TRANSITAIRE', 'Transitaire & transporteur'), ('CLIENT', 'Client'), ('SALARIE', 'Salarié')]
    MODES = [('VIREMENT', 'Virement bancaire'), ('CHEQUE', 'Chèque'), ('CAISSE', 'Caisse'), ('MOBILE', 'Mobile money')]
    SITUATIONS = [('CELIBATAIRE', 'Célibataire'), ('MARIE', 'Marié(e)'), ('DIVORCE', 'Divorcé(e)'), ('VEUF', 'Veuf ou veuve')]
    SOUCHES = {'PLANTEUR': 'PLT', 'COOPERATIVE': 'COO', 'CLIENT': 'CLI', 'FRAIS_GENERAUX': 'FRN', 'TRANSITAIRE': 'TRS',
               'SALARIE': 'MAT'}
    APPORTEURS = ('PLANTEUR', 'COOPERATIVE')

    code = models.CharField('Code', max_length=20, unique=True, blank=True,
                            help_text='Laisser vide pour une numérotation automatique.')
    nom = models.CharField('Nom', max_length=150)
    type = models.CharField('Type', max_length=15, choices=TYPES)
    cooperative = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='membres',
                                    limit_choices_to={'type': 'COOPERATIVE'}, verbose_name='Coopérative de rattachement')
    telephone = models.CharField('Téléphone', max_length=30, blank=True)
    localite = models.CharField('Localité / adresse', max_length=200, blank=True)
    courriel = models.EmailField('Courriel', blank=True)
    ncc = models.CharField('N° de compte contribuable (NCC)', max_length=20, blank=True,
                           help_text='Identifiant fiscal ivoirien ; exigé sur les factures aux entreprises (B2B).')
    rccm = models.CharField('N° RCCM', max_length=40, blank=True)
    type_client_fne = models.CharField('Modèle de facturation FNE', max_length=3, blank=True,
                                       choices=[('B2B', 'B2B — entreprise ou professionnel avec NCC'),
                                                ('B2C', 'B2C — particulier'), ('B2G', 'B2G — administration publique'),
                                                ('B2F', 'B2F — client à l\'international')],
                                       help_text='Vide : B2F à l\'étranger, B2B avec un NCC, B2C sinon.')
    mode_reglement = models.CharField('Mode de règlement', max_length=10, choices=MODES, default='VIREMENT')
    banque = models.CharField('Banque', max_length=100, blank=True)
    rib = models.CharField('RIB / IBAN', max_length=50, blank=True)
    numero_mobile = models.CharField('N° mobile money', max_length=30, blank=True)
    centre_gestion = models.ForeignKey(CentreGestion, null=True, blank=True, on_delete=models.SET_NULL,
                                       verbose_name='Centre de gestion')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Zone de collecte',
                             help_text='Bassin de collecte de l\'apporteur : axe d\'analyse du coût d\'achat.')
    actif = models.BooleanField('Actif', default=True)
    # Clients
    devise = models.CharField('Devise', max_length=3, blank=True, default='EUR', validators=[valider_devise])
    incoterm = models.CharField('Incoterm', max_length=10, blank=True, default='FOB')
    conditions_paiement = models.CharField('Conditions de paiement', max_length=20, blank=True,
                                           choices=[('PREFINANCEMENT', 'Préfinancement'),
                                                    ('REMISE_DOC', 'Paiement contre remise documentaire')])
    adresse_livraison = models.CharField('Adresse de livraison', max_length=250, blank=True)
    documents_requis = models.TextField('Documents requis à l\'expédition (un par ligne)', blank=True)
    etranger = models.BooleanField('Étranger (import / export)', default=False)
    position_fiscale = models.ForeignKey('PositionFiscale', null=True, blank=True, on_delete=models.PROTECT,
                                         verbose_name='Position fiscale',
                                         help_text='Détermine la TVA applicable. Vide : position par défaut.')
    compte_tiers = models.ForeignKey('Compte', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Compte de tiers',
                                     help_text='Compte fournisseur ou client propre à cette fiche. '
                                               'Vide : compte de la règle de comptabilisation.')
    # Salariés
    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='fiche_salarie', verbose_name='Compte utilisateur',
                                       help_text='Compte avec lequel le collaborateur saisit ses propres documents.')
    responsable = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='subordonnes',
                                    limit_choices_to={'type': 'SALARIE'}, verbose_name='Responsable hiérarchique',
                                    help_text='Il approuve les notes de frais, les congés et les feuilles de pointage '
                                              'du collaborateur.')
    date_naissance = models.DateField('Date de naissance', null=True, blank=True)
    sexe = models.CharField('Sexe', max_length=1, blank=True, choices=[('F', 'Féminin'), ('M', 'Masculin')])
    situation_matrimoniale = models.CharField('Situation matrimoniale', max_length=12, blank=True, choices=SITUATIONS)
    enfants_a_charge = models.PositiveSmallIntegerField('Enfants à charge', default=0)
    numero_cnps = models.CharField('N° CNPS', max_length=30, blank=True)
    date_embauche = models.DateField('Date d\'embauche', null=True, blank=True,
                                     help_text='Elle fait courir l\'ancienneté. Vide : la date du premier contrat.')
    badge = models.CharField('N° de badge ou identifiant de pointage', max_length=40, blank=True,
                             help_text='Badge, code RFID ou identifiant biométrique transmis par la pointeuse.')
    code_pin = models.CharField('Code PIN de pointage', max_length=128, blank=True, editable=False)
    pin_echecs = models.PositiveSmallIntegerField('Codes PIN erronés consécutifs', default=0, editable=False)
    pin_verrou = models.DateTimeField('Borne verrouillée jusqu\'à', null=True, blank=True, editable=False)

    class Meta:
        verbose_name_plural = 'Tiers'
        ordering = ['code']
        permissions = [('acces_donnees_rh', 'Accès données RH')]

    def __str__(self):
        return f'{self.code} — {self.nom}'

    def clean(self):
        if self.pk:
            ancien = Tiers.objects.get(pk=self.pk)
            if ancien.code != self.code:
                raise ValidationError('Le code d\'un tiers est son identifiant : il n\'est pas modifiable.')
        if self.cooperative_id and self.type != 'PLANTEUR':
            raise ValidationError('Seul un planteur peut être rattaché à une coopérative.')
        if self.type != 'SALARIE' and (self.utilisateur_id or self.responsable_id):
            raise ValidationError('Le compte utilisateur et le responsable hiérarchique sont réservés aux salariés.')
        if self.responsable_id and self.responsable_id == self.pk:
            raise ValidationError({'responsable': 'Le responsable hiérarchique est un autre salarié.'})
        if self.badge and Tiers.objects.filter(badge=self.badge).exclude(pk=self.pk).exists():
            raise ValidationError({'badge': 'Ce badge identifie déjà un autre salarié.'})

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = prochain_numero(self.SOUCHES[self.type])
        if self.type == 'SALARIE':                  # confidentialité RH : la fiche relève d'office du centre de gestion RH
            self.centre_gestion = CentreGestion.objects.filter(code='RH').first() or self.centre_gestion
        if self.position_fiscale_id:
            self.etranger = self.position_fiscale.etranger      # la position fiscale porte le caractère étranger
        super().save(*args, **kwargs)

    def _position(self):
        return self.position_fiscale or PositionFiscale.objects.filter(par_defaut=True, etranger=self.etranger).first()

    def position(self):
        """Position fiscale applicable (RG-8.3) : celle de la fiche, sinon la position par défaut."""
        p = self._position()
        if p is None:
            raise ErreurMetier(f'Aucune position fiscale par défaut pour les tiers {"étrangers" if self.etranger else "locaux"} : '
                               'créez-la dans Paramétrage → Positions fiscales, ou relancez la commande « initialiser ».')
        return p

    def nom_position(self):
        p = self._position()
        return p.libelle if p else None
    nom_position.short_description = 'Position fiscale'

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

def famille_stock(article):
    """Famille de stock de l'article (FAMILLES_STOCK) : fond de tasse, produits finis (en-cours et déclassés compris) ou
    achats stockés ; None pour un article hors stock comptable (service, conteneur, consommable non stocké)."""
    if article.categorie == 'MP':
        return 'FDT'
    if article.categorie in ('PF', 'ENCOURS', 'DECLASSE'):
        return 'PF'
    if article.famille_id and article.stockable:
        return 'ACHATS'
    return None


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
    mode = models.CharField('Mode d\'inventaire', max_length=12, choices=MODES_INVENTAIRE, default='PERMANENT',
                            editable=False, help_text='Mode de la famille de l\'article au moment du mouvement.')

    class Meta:
        verbose_name = 'Mouvement de stock'
        verbose_name_plural = 'Mouvements de stock'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.reference} {self.article} {self.quantite}'


def mouvement(d, article, entrepot_, quantite, valeur, reference, libelle, lot=None, colis=None, mode=None):
    """Mouvement de stock ; il garde le mode d'inventaire de la famille de l'article, sauf mode imposé (retour suivant sa
    vente d'origine)."""
    if isinstance(article, str):
        article = Article.objects.get(code=article)
    if not mode:
        famille = famille_stock(article)
        mode = mode_inventaire(famille) if famille else 'PERMANENT'
    return MouvementStock.objects.create(date=d, article=article, entrepot=entrepot_, quantite=quantite,
                                         valeur=Decimal(valeur).quantize(Decimal('0.01')), reference=reference,
                                         libelle=libelle, lot=lot, colis=colis, mode=mode)


def stock(**filtres):
    """(quantité, valeur) en stock pour les filtres donnés."""
    r = MouvementStock.objects.filter(**filtres).aggregate(q=Sum('quantite'), v=Sum('valeur'))
    return r['q'] or ZERO, r['v'] or ZERO


# ---------------------------------------------------------------- Comptabilité

class Compte(models.Model):
    NATURES = [('BILAN', 'Bilan'), ('CHARGE', 'Charge'), ('PRODUIT', 'Produit')]
    numero = models.CharField('Numéro', max_length=12, unique=True)
    libelle = models.CharField('Libellé', max_length=120)
    nature = models.CharField('Nature', max_length=7, choices=NATURES, blank=True,
                              help_text='Vide : déduite du numéro (classe 6 : charge, classe 7 : produit, classe 8 selon le '
                                        'compte, sinon bilan). Les charges et les produits alimentent le journal analytique.')
    activite = models.CharField('Activité par défaut', max_length=15, choices=RUBRIQUES, blank=True,
                                help_text='Rubrique du compte de résultat de gestion où va ce compte quand l\'opération '
                                          'ne porte pas de centre de coûts.')

    class Meta:
        verbose_name = 'Compte général'
        verbose_name_plural = 'Comptes généraux'
        ordering = ['numero']

    def __str__(self):
        return f'{self.numero} {self.libelle}'

    @staticmethod
    def nature_du_numero(numero):
        """Plan SYSCOHADA : classes 6 et 7, et classe 8 (charges aux sous-classes impaires, produits aux paires)."""
        classe, sous_classe = numero[:1], numero[1:2] or '0'
        if classe == '6' or (classe == '8' and sous_classe in '13579'):
            return 'CHARGE'
        if classe == '7' or (classe == '8' and sous_classe in '2468'):
            return 'PRODUIT'
        return 'BILAN'

    def immobilisation(self):
        """Compte d'investissement : la classe 2 du plan SYSCOHADA."""
        return self.numero[:1] == '2'

    def save(self, *args, **kwargs):
        self.nature = self.nature or self.nature_du_numero(self.numero)
        if self.nature == 'BILAN':
            self.activite = ''
        elif not self.activite:
            self.activite = 'ADMINISTRATIF'      # toute charge va à une activité : à défaut, les frais de structure
        super().save(*args, **kwargs)


class Journal(models.Model):
    code = models.CharField('Code', max_length=6, unique=True)
    libelle = models.CharField('Libellé', max_length=80)

    class Meta:
        verbose_name_plural = 'Journaux'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


class PositionFiscale(models.Model):
    """Profil fiscal d'un tiers (RG-8.3) : il détermine les taux et les comptes de TVA de ses opérations."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    etranger = models.BooleanField('Étranger', default=False, help_text='Tiers étranger : import ou export.')
    par_defaut = models.BooleanField('Par défaut', default=False,
                                     help_text='Appliquée aux tiers dont la fiche ne précise pas de position : '
                                               'une par défaut pour les tiers locaux, une pour les tiers étrangers.')
    taux_tva_achats = models.DecimalField('TVA achats (%)', max_digits=5, decimal_places=2, default=ZERO)
    compte_tva_deductible = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                              verbose_name='Compte de TVA déductible')
    compte_tva_immobilisations = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                                   verbose_name='Compte de TVA récupérable sur immobilisations',
                                                   help_text='Vide : le compte de TVA déductible des achats.')
    taux_tva_ventes = models.DecimalField('TVA ventes (%)', max_digits=5, decimal_places=2, default=ZERO)
    code_fne = models.CharField('Code de taxe FNE des ventes', max_length=4, blank=True,
                                choices=[('TVA', 'TVA — taux normal de 18 %'), ('TVAB', 'TVAB — taux réduit de 9 %'),
                                         ('TVAC', 'TVAC — exonération conventionnelle (0 %)'),
                                         ('TVAD', 'TVAD — exonération légale (0 %), TEE et RME')],
                                help_text='Vide : selon le taux (18 % : TVA, 9 % : TVAB, 0 % : TVAC).')
    compte_tva_collectee = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                             verbose_name='Compte de TVA collectée')

    class Meta:
        verbose_name = 'Position fiscale'
        verbose_name_plural = 'Positions fiscales'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        if self.taux_tva_achats and not self.compte_tva_deductible_id:
            raise ValidationError('Un taux de TVA sur les achats exige un compte de TVA déductible.')
        if self.taux_tva_ventes and not self.compte_tva_collectee_id:
            raise ValidationError('Un taux de TVA sur les ventes exige un compte de TVA collectée.')
        if self.par_defaut and PositionFiscale.objects.filter(par_defaut=True, etranger=self.etranger).exclude(pk=self.pk).exists():
            raise ValidationError(f'Une autre position est déjà la position par défaut des tiers '
                                  f'{"étrangers" if self.etranger else "locaux"}.')


Schema = namedtuple('Schema', 'domaine code libelle origine_debit origine_credit tiers')
_TRESORERIE, _CATEGORIE = 'compte de trésorerie utilisé', 'la catégorie d\'articles'


def _schemas(domaine, *lignes):
    """(code, libellé, origine du débit, origine du crédit, tiers porté : 'D', 'C', 'DC' ou '')."""
    return [Schema(domaine, *l) for l in lignes]


# Toutes les écritures automatiques. Une origine vide : le compte se paramètre dans la règle ;
# sinon il est déterminé ailleurs (catégorie d'articles, compte de trésorerie, pièce) et la règle ne le porte pas.
SCHEMAS = {s.code: s for s in (
    _schemas('Planteurs et coopératives',
             ('AVANCE', 'Octroi d\'avance (numéraire)', '', 'compte de trésorerie du mode de règlement', 'D'),
             ('AVANCE_NATURE', 'Octroi d\'avance en nature', '', '', 'D'),
             ('RECEPTION_FDT', 'Réception du fond de tasse (biens reçus non facturés)', '', '', 'C'),
             ('FACTURE_FDT', 'Facture d\'achat du fond de tasse (décompte)', '', '', 'DC'),
             ('PRIME_FDT', 'Primes acquises ventilées sur le coût du fond de tasse', '', '', 'C'),
             ('ACHAT_FDT', 'Achat de fond de tasse en inventaire intermittent (compte débité à la réception et sur les primes)',
              '', 'compte crédité de la réception ou des primes', ''),
             ('RECUP_AVANCE', 'Récupération d\'avance', '', '', 'DC'),
             ('RETENUE', 'Retenue coopérative', '', '', 'D'),
             ('REGLEMENT_VIREMENT', 'Règlement par virement', '', _TRESORERIE, 'D'),
             ('REGLEMENT_CHEQUE', 'Règlement par chèque', '', _TRESORERIE, 'D'),
             ('REGLEMENT_CAISSE', 'Règlement par caisse', '', _TRESORERIE, 'D'),
             ('REGLEMENT_MOBILE', 'Règlement par mobile money', '', _TRESORERIE, 'D')) +
    _schemas('Achats et stock',
             ('RECEPTION_ACHAT', 'Réception d\'achat de frais généraux (biens reçus non facturés)',
              f'compte de stock ou de charge de {_CATEGORIE}', '', 'C'),
             ('SORTIE_MAGASIN', 'Sortie de stock magasin (consommation)',
              f'compte de variation de stock de {_CATEGORIE}', f'compte de stock de {_CATEGORIE}', ''),
             ('ECART_INVENTAIRE', 'Écart d\'inventaire',
              f'compte de stock de {_CATEGORIE}', f'compte de variation de stock de {_CATEGORIE}', ''),
             ('REGULARISATION_STOCK', 'Régularisation d\'un stock en inventaire intermittent (et alignement au changement de '
              'mode)', 'compte de stock de la famille', 'compte de variation de stock de la famille', '')) +
    _schemas('Production',
             ('CONSO_FDT', 'Consommation de fond de tasse en production', '', '', ''),
             ('ENTREE_PF', 'Entrée en stock du produit fini', '', '', '')) +
    _schemas('Ventes',
             ('SORTIE_PF', 'Sortie de stock du produit fini vendu', '', '', ''),
             ('FACTURE_VENTE', 'Facture de vente export', '', '', 'D'),
             ('FACTURE_CLIENT', 'Facture client — vente locale', '', '', 'D'),
             ('CHARGE_LOGISTIQUE', 'Réception de frais logistiques (charges à payer)', '', '', 'C')) +
    _schemas('Fournisseurs',
             ('FACTURE_FOURNISSEUR', 'Facture fournisseur sur réception', 'compte d\'attente crédité à la réception', '', 'DC'),
             ('ECART_ACHATS', 'Écart sur facture fournisseur (débit : défavorable ; crédit : favorable)', '', '', '')) +
    _schemas('Règlements',
             ('REGLEMENT_FOURNISSEUR', 'Règlement d\'une facture fournisseur',
              'compte du fournisseur porté par la facture', _TRESORERIE, 'D'),
             ('ENCAISSEMENT_CLIENT', 'Encaissement d\'une facture client', _TRESORERIE,
              'compte du client porté par la facture', 'C'),
             ('ECART_CHANGE', 'Écart de change au règlement (débit : perte ; crédit : gain)', '', '', '')) +
    _schemas('Arrêtés et provisions',
             ('REGUL_CCA', 'Charge constatée d\'avance', '', 'compte de charge régularisé', ''),
             ('REGUL_PCA', 'Produit constaté d\'avance', 'compte de produit régularisé', '', ''),
             ('REGUL_CAP', 'Charge à payer', 'compte de charge régularisé', '', 'C'),
             ('REGUL_PAR', 'Produit à recevoir', '', 'compte de produit régularisé', 'D'),
             ('ABONNEMENT', 'Abonnement mensuel d\'une charge', 'compte de charge de l\'abonnement', '', ''),
             ('ETALEMENT', 'Étalement d\'une charge à répartir', 'compte de dotation du plan', '', ''),
             ('PROVISION_RISQUES', 'Dotation — provision pour risques et charges', '', '', 'C'),
             ('PROVISION_STOCKS', 'Dotation — dépréciation des stocks', '', '', 'C'),
             ('PROVISION_CREANCES', 'Dotation — dépréciation des créances clients', '', '', 'C'),
             ('REPRISE_RISQUES', 'Reprise — provision pour risques et charges', 'compte de la provision reprise', '', 'D'),
             ('REPRISE_STOCKS', 'Reprise — dépréciation des stocks', 'compte de la provision reprise', '', 'D'),
             ('REPRISE_CREANCES', 'Reprise — dépréciation des créances clients', 'compte de la provision reprise', '', 'D')) +
    _schemas('Immobilisations',
             ('ACQUISITION_IMMOBILISATION', 'Acquisition d\'immobilisation (facture fournisseur)',
              'compte d\'immobilisation de la catégorie', '', 'C'),
             ('MISE_EN_SERVICE', 'Mise en service d\'une immobilisation en cours', 'compte d\'immobilisation de la fiche',
              'compte d\'immobilisation en cours de la fiche', ''),
             ('DOTATION_AMORTISSEMENT', 'Dotation aux amortissements', 'compte de dotation de la fiche',
              'compte d\'amortissement de la fiche', ''),
             ('DEPRECIATION_IMMOBILISATION', 'Dépréciation d\'une immobilisation (dotation)', '',
              'compte de dépréciation de la fiche', ''),
             ('REPRISE_DEPRECIATION_IMMO', 'Reprise de dépréciation d\'une immobilisation',
              'compte de dépréciation de la fiche', '', ''),
             ('REEVALUATION_IMMOBILISATION', 'Réévaluation d\'une immobilisation (écart de réévaluation)',
              'compte d\'immobilisation de la fiche', '', ''),
             ('SORTIE_IMMOBILISATION', 'Sortie d\'immobilisation (débit : valeur nette comptable)', '',
              'compte d\'immobilisation de la fiche', ''),
             ('CESSION_IMMOBILISATION', 'Cession d\'immobilisation (crédit : produit de cession)',
              'compte du client porté par la facture de cession', '', '')) +
    _schemas('Notes de frais',
             ('NOTE_DE_FRAIS', 'Note de frais approuvée (charge par nature et dette envers le salarié)',
              'compte de charge de la catégorie de frais', '', 'C'),
             ('REMBOURSEMENT_FRAIS', 'Remboursement d\'une note de frais',
              'compte du personnel porté par la note', _TRESORERIE, 'D')) +
    _schemas('Paie et missions',
             ('PAIE', 'Paie du mois (crédit : rémunérations dues au personnel)',
              'comptes de chaque rubrique de paie', '', 'C'),
             ('PAIEMENT_SALAIRES', 'Paiement des salaires', '', _TRESORERIE, 'D'),
             ('ACOMPTE_SALAIRE', 'Acompte sur salaire', '', _TRESORERIE, 'D'),
             ('AVANCE_MISSION', 'Avance de mission', '', _TRESORERIE, 'D'),
             ('DECOMPTE_MISSION', 'Décompte de mission (indemnités dues, imputées sur l\'avance)', '', '', 'C'),
             ('REGUL_MISSION', 'Régularisation d\'une avance de mission (trop-perçu remboursé ; complément : sens inverse)',
              _TRESORERIE, '', 'C'))
)}
# Les écarts s'ajoutent à l'écriture de la facture ou du règlement, l'acquisition et le produit de cession à celle de
# leur facture, l'achat de fond de tasse en intermittent à la réception et aux primes : ces règles n'ont pas de journal
# propre.
SANS_JOURNAL = {'ECART_ACHATS', 'ECART_CHANGE', 'ACQUISITION_IMMOBILISATION', 'CESSION_IMMOBILISATION', 'ACHAT_FDT'}


class RegleComptable(models.Model):
    """Journal et comptes d'une écriture automatique (RG-1.1) : le paramétrage comptable se fait ici."""
    EVENEMENTS = [(s.code, s.libelle) for s in SCHEMAS.values()]
    evenement = models.CharField('Événement de gestion', max_length=30, choices=EVENEMENTS, unique=True)
    journal = models.ForeignKey(Journal, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Journal')
    compte_debit = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Compte débité')
    compte_credit = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                      verbose_name='Compte crédité')
    centre_debit = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Centre de coûts du débit',
                                     help_text='Imputation analytique par défaut de la ligne débitée.')
    centre_credit = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                      verbose_name='Centre de coûts du crédit',
                                      help_text='Imputation analytique par défaut de la ligne créditée.')

    class Meta:
        verbose_name = 'Règle de comptabilisation'
        verbose_name_plural = 'Règles de comptabilisation'
        ordering = ['evenement']

    def __str__(self):
        return self.get_evenement_display()

    def origine(self, cote):
        """D'où vient le compte de ce côté quand il ne se paramètre pas dans la règle ('' sinon)."""
        schema = SCHEMAS.get(self.evenement)
        return getattr(schema, f'origine_{cote}') if schema else ''

    def _normaliser(self):
        # Un côté déterminé ailleurs ne garde aucun compte ici : rien d'affiché qui serait ignoré.
        for cote in ('debit', 'credit'):
            if self.origine(cote):
                setattr(self, f'compte_{cote}', None)
        if self.evenement in SANS_JOURNAL:
            self.journal = None

    def clean(self):
        self._normaliser()
        erreurs = {}
        for cote in ('debit', 'credit'):
            if not self.origine(cote) and getattr(self, f'compte_{cote}_id') is None:
                erreurs[f'compte_{cote}'] = 'Ce compte est obligatoire pour cet événement.'
        if self.evenement not in SANS_JOURNAL and self.journal_id is None:
            erreurs['journal'] = 'Le journal est obligatoire pour cet événement.'
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        self._normaliser()
        super().save(*args, **kwargs)

    def domaine(self):
        schema = SCHEMAS.get(self.evenement)
        return schema.domaine if schema else ''
    domaine.short_description = 'Domaine'

    def debit(self):
        return self.compte_debit or (f'↳ {self.origine("debit")}' if self.origine('debit') else None)
    debit.short_description = 'Compte débité'

    def credit(self):
        return self.compte_credit or (f'↳ {self.origine("credit")}' if self.origine('credit') else None)
    credit.short_description = 'Compte crédité'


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


def periode_ouverte(d):
    """Une écriture peut-elle être datée de ce jour (il suit la date du verrou de clôture) ?"""
    verrou = param_texte('DATE_VERROU')
    return not verrou or d > date_type.fromisoformat(verrou)


def verifier_periode(d):
    """Refuse toute écriture datée dans une période verrouillée (clôture)."""
    if not periode_ouverte(d):
        raise ErreurMetier(f'La période est verrouillée jusqu\'au {date_type.fromisoformat(param_texte("DATE_VERROU")):%d/%m/%Y} : '
                           f'aucune écriture ne peut être datée du {d:%d/%m/%Y}.')


def compte(numero):
    if isinstance(numero, Compte):
        return numero
    try:
        return Compte.objects.get(numero=numero)
    except Compte.DoesNotExist:
        raise ErreurMetier(f'Le compte {numero} n\'existe pas au plan comptable.')


class EcritureAnalytique(models.Model):
    """Journal analytique (§ 9.1) : l'imputation de chaque charge, produit ou mouvement de stock, avec le détail de
    l'opération d'origine. Montant = débit − crédit : une charge est positive, un produit négatif."""
    date = models.DateField('Date')
    activite = models.CharField('Activité', max_length=15, choices=RUBRIQUES, blank=True,
                                help_text='Vide : en attente (charge indirecte à répartir, achat ou production en stock).')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Centre de coûts')
    compte = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Compte général')
    campagne = models.ForeignKey(Campagne, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Campagne')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Usine / site')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Zone de collecte')
    grade = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Grade')
    article = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                verbose_name='Article')
    origine = models.CharField('Origine', max_length=30, blank=True)
    piece = models.CharField('Pièce', max_length=40, blank=True)
    libelle = models.CharField('Libellé', max_length=200)
    quantite = models.DecimalField('Quantité', max_digits=14, decimal_places=3, default=ZERO)
    montant = models.DecimalField('Montant HT', max_digits=16, decimal_places=2)
    montant_ttc = models.DecimalField('Montant TTC', max_digits=16, decimal_places=2, default=ZERO)
    ligne = models.ForeignKey('LigneEcriture', null=True, blank=True, on_delete=models.CASCADE, related_name='analytiques',
                              verbose_name='Ligne comptable')
    deversement_direct = models.BooleanField('Déversement direct', default=False,
                                             help_text='Sans écriture comptable : inventaire intermittent, répartition.')

    class Meta:
        verbose_name = 'Écriture analytique'
        verbose_name_plural = 'Journal analytique'
        ordering = ['-date', '-id']
        indexes = [models.Index(fields=['date', 'activite']), models.Index(fields=['piece'])]

    def __str__(self):
        return f'{self.piece or self.sequence() or self.origine} — {self.libelle}'[:90]

    def sequence(self):
        """Numéro de séquence comptable : il relie l'écriture analytique à son écriture d'origine."""
        return self.ligne.ecriture.numero if self.ligne_id else ''
    sequence.short_description = 'N° de séquence comptable'

    def cout_unitaire(self):
        return abs(self.montant / self.quantite).quantize(Decimal('0.01')) if self.quantite else None
    cout_unitaire.short_description = 'Coût unitaire'

    def origine_libelle(self):
        return SCHEMAS[self.origine].libelle if self.origine in SCHEMAS else ORIGINES_DIRECTES.get(self.origine, self.origine)
    origine_libelle.short_description = 'Origine'


# Origines sans événement comptable : routines et déversements directs du contrôle de gestion.
ORIGINES_DIRECTES = {'TRANSFERT': 'Transfert de stock entre sites', 'REPARTITION': 'Répartition des charges indirectes',
                     'REPRISE': 'Écriture antérieure au contrôle de gestion', 'IMPORT_COMPTA': 'Import des écritures comptables'}
AXES = ('centre_cout', 'activite', 'usine', 'zone', 'grade', 'article', 'quantite', 'campagne', 'taux_tva', 'part', 'libelle')


def activite_de(compte_, centre=None, choisie=''):
    """Activité d'une imputation : celle qui est choisie, sinon celle du centre de coûts principal, sinon celle du compte.

    Un compte de bilan, une charge indirecte et un centre de stock n'en portent pas : leur coût n'entre dans une activité
    qu'une fois consommé ou réparti.
    """
    if compte_ is None or compte_.nature == 'BILAN' or (centre is not None and centre.type != 'PRINCIPAL'):
        return ''
    return choisie or (centre.activite if centre is not None else '') or compte_.activite


def deverser(d, compte_, montant, axes=None, origine='', piece='', libelle='', ligne=None):
    """Écrit une ligne du journal analytique ; sans ligne comptable, c'est un déversement direct (inventaire
    intermittent, transfert entre sites, répartition)."""
    axes = axes or {}
    inconnus = set(axes) - set(AXES)
    if inconnus:
        raise ValueError(f'Axes analytiques inconnus : {sorted(inconnus)}')
    c, centre = compte(compte_), axes.get('centre_cout')
    activite = activite_de(c, centre, axes.get('activite') or '')
    montant = Decimal(montant).quantize(Decimal('0.01'))
    return EcritureAnalytique.objects.create(
        date=d, activite=activite, centre_cout=centre, compte=c, campagne=axes.get('campagne') or campagne_du(d),
        usine=axes.get('usine') or (centre.usine if centre is not None else None),
        zone=axes.get('zone') or (centre.zone if centre is not None else None),
        grade=axes.get('grade'), article=axes.get('article'), origine=origine, piece=piece,
        libelle=(axes.get('libelle') or libelle)[:200],          # une pièce collective détaille chaque ligne
        quantite=axes.get('quantite') or ZERO, montant=montant,
        montant_ttc=(montant * (1 + Decimal(axes.get('taux_tva') or 0) / 100)).quantize(Decimal('0.01')),
        ligne=ligne, deversement_direct=ligne is None)


def ventiler(total, axes):
    """[(montant, axes)] : `total` ventilé sur un dictionnaire d'axes (voir AXES) ou sur une liste de dictionnaires
    pondérés par « part », la dernière part absorbant les arrondis. Une part nulle sans quantité est omise."""
    ventilation = [axes] if isinstance(axes, dict) else list(axes)
    parts = sum((Decimal(str(v.get('part', 1))) for v in ventilation), ZERO)
    reste, resultat = total, []
    for i, v in enumerate(ventilation):
        dernier = i == len(ventilation) - 1
        montant = reste if dernier or not parts else (total * Decimal(str(v.get('part', 1))) / parts).quantize(Decimal('0.01'))
        reste -= montant
        if montant or v.get('quantite'):
            resultat.append((montant, v))
    return resultat


def imputer(ligne, axes=None, origine=''):
    """Journal analytique d'une ligne comptable.

    `axes` est un dictionnaire d'axes (voir AXES) ou une liste de dictionnaires pondérés par « part » : la ligne est alors
    ventilée (voir `ventiler`). Sans précision, une ligne de charge ou de produit va à l'activité de son compte et une
    ligne de bilan n'est pas imputée.
    """
    if axes is None:
        if ligne.compte.nature == 'BILAN':
            return []
        axes = {}
    e = ligne.ecriture
    return [deverser(e.date, ligne.compte, montant, v, origine, e.piece, e.libelle, ligne)
            for montant, v in ventiler(ligne.debit - ligne.credit, axes)]


def ecrire(journal, d, libelle, lignes, piece='', origine=''):
    """Écriture à plusieurs lignes : [(compte, tiers, débit, crédit[, axes analytiques])]. Les lignes nulles sont ignorées.

    Chaque ligne alimente le journal analytique (voir `imputer`) ; `origine` y porte l'événement de gestion.
    """
    verifier_periode(d)
    cent = Decimal('0.01')
    lignes = [(compte(l[0]), l[1], Decimal(l[2]).quantize(cent), Decimal(l[3]).quantize(cent), l[4] if len(l) > 4 else None)
              for l in lignes]
    lignes = [l for l in lignes if l[2] or l[3]]
    if not lignes:
        return None
    if sum(l[2] for l in lignes) != sum(l[3] for l in lignes):
        raise ErreurMetier(f'Écriture déséquilibrée : {libelle}.')
    if not isinstance(journal, Journal):
        journal = Journal.objects.get(code=journal)
    # Le libellé tient dans son champ : un libellé calculé peut le dépasser, et PostgreSQL refuserait l'écriture ; la
    # pièce d'origine garde le détail complet.
    e = Ecriture.objects.create(journal=journal, date=d, libelle=tenir(libelle, Ecriture._meta.get_field('libelle').max_length),
                                piece=piece)
    for c, t, db, cr, axes in lignes:
        imputer(LigneEcriture.objects.create(ecriture=e, compte=c, tiers=t, debit=db, credit=cr), axes, origine)
    return e


def tenir(texte, longueur):
    """Le texte tel quel s'il tient en `longueur` caractères ; sinon coupé au dernier espace qui laisse la place de « … »,
    pour ne couper ni un mot ni un montant (ses milliers sont séparés par une espace fine insécable), et signalé par
    « … »."""
    if len(texte) <= longueur:
        return texte
    debut = texte[:longueur - 1]
    espace = debut.rfind(' ')
    return (debut[:espace] if espace > 0 else texte[:longueur - 2]).rstrip() + ' …'


def regle(evenement):
    try:
        return RegleComptable.objects.select_related('journal', 'compte_debit', 'compte_credit', 'centre_debit',
                                                     'centre_credit').get(evenement=evenement)
    except RegleComptable.DoesNotExist:
        raise ErreurMetier(f'Aucune règle de comptabilisation pour « {SCHEMAS[evenement].libelle} » : créez-la dans '
                           'Paramétrage → Règles de comptabilisation, ou relancez la commande « initialiser ».')


def compte_regle(evenement, cote):
    """Compte paramétré d'un côté ('debit' ou 'credit') d'une règle ; jamais de compte par défaut."""
    c = getattr(regle(evenement), f'compte_{cote}')
    if c is None:
        raise ErreurMetier(f'Le compte {"débité" if cote == "debit" else "crédité"} de la règle '
                           f'« {SCHEMAS[evenement].libelle} » n\'est pas paramétré.')
    return c


def journal_regle(evenement):
    j = regle(evenement).journal
    if j is None:
        raise ErreurMetier(f'Le journal de la règle « {SCHEMAS[evenement].libelle} » n\'est pas paramétré.')
    return j


# Émis après chaque correction d'affectation : les routines qui en dépendent (répartition) se recalculent.
imputation_corrigee = Signal()
AXES_CORRIGIBLES = {'centre_cout': 'centre', 'activite': 'activité', 'usine': 'site', 'zone': 'zone', 'grade': 'grade',
                    'campagne': 'campagne'}


@transaction.atomic
def corriger_imputation(ecriture, user=None, montant=None, **axes):
    """Corrige l'affectation d'une écriture analytique (§ 9.1.3), retrouvée par son numéro de séquence comptable.

    Seuls les axes passés changent. Avec un montant partiel, l'écriture est scindée : la part corrigée reste rattachée à
    la même ligne comptable. La correction est tracée dans l'historique.
    """
    if ecriture.origine == 'REPARTITION':
        raise ErreurMetier('Cette écriture vient d\'une répartition : corrigez la charge d\'origine ou ses unités d\'œuvre, '
                           'puis relancez la répartition.')
    inconnus = set(axes) - set(AXES_CORRIGIBLES)
    if inconnus:
        raise ValueError(f'Axes non corrigibles : {sorted(inconnus)}')
    ancien_centre, avant = ecriture.centre_cout, {a: getattr(ecriture, a) for a in AXES_CORRIGIBLES}
    cible = ecriture
    if montant is not None and Decimal(montant) != ecriture.montant:
        montant = Decimal(montant).quantize(Decimal('0.01'))
        if montant == 0 or abs(montant) > abs(ecriture.montant) or (montant > 0) != (ecriture.montant > 0):
            raise ErreurMetier(f'Le montant à réaffecter doit être compris entre 0 et {ecriture.montant}.')
        part = montant / ecriture.montant
        cible = EcritureAnalytique.objects.get(pk=ecriture.pk)
        cible.pk, cible.montant = None, montant
        cible.quantite = (ecriture.quantite * part).quantize(Decimal('0.001'))
        cible.montant_ttc = (ecriture.montant_ttc * part).quantize(Decimal('0.01'))
        for champ in ('montant', 'quantite', 'montant_ttc'):
            setattr(ecriture, champ, getattr(ecriture, champ) - getattr(cible, champ))
        ecriture.save()
    for axe, valeur in axes.items():
        setattr(cible, axe, valeur or ('' if axe == 'activite' else None))
    centre = cible.centre_cout
    if axes.get('activite') and activite_de(cible.compte, centre) not in ('', axes['activite']) and centre is not None:
        raise ErreurMetier(f'Le centre {centre.code} relève de l\'activité « {centre.get_activite_display()} » : '
                           'pour changer d\'activité, changez de centre de coûts.')
    if axes.get('activite') and not activite_de(cible.compte, centre, axes['activite']):
        raise ErreurMetier('Cette écriture ne porte pas d\'activité : compte de bilan, charge indirecte à répartir '
                           'ou centre de stock.')
    if 'centre_cout' in axes and centre is not None:       # le nouveau centre apporte son site et sa zone
        cible.usine = axes.get('usine') or centre.usine or cible.usine
        cible.zone = axes.get('zone') or centre.zone or cible.zone
    choisie = axes.get('activite') or ('' if 'centre_cout' in axes else cible.activite)
    cible.activite = activite_de(cible.compte, centre, choisie)
    cible.save()
    apres = {a: getattr(cible, a) for a in AXES_CORRIGIBLES}
    detail = ' ; '.join(f'{AXES_CORRIGIBLES[a]} : {getattr(avant[a], "code", avant[a]) or "—"} → '
                        f'{getattr(apres[a], "code", apres[a]) or "—"}' for a in AXES_CORRIGIBLES if avant[a] != apres[a])
    if cible is not ecriture:
        detail = f'{cible.montant} sur {cible.montant + ecriture.montant} — {detail}'
        journaliser(user, ecriture, 'Correction d\'affectation',
                    f'{cible.montant} réaffectés ({detail}) ; il reste {ecriture.montant} sur cette écriture.'[:250])
    journaliser(user, cible, 'Correction d\'affectation', f'{cible.sequence() or cible.piece} — {detail}'[:250])
    imputation_corrigee.send(sender=EcritureAnalytique, ecriture=cible, centres={ancien_centre, centre} - {None}, user=user)
    return cible


def axes_de(piece, article=None):
    """Axes de l'imputation d'origine d'une pièce : une charge qui s'y rattache (écart de facturation) la suit."""
    origine = EcritureAnalytique.objects.filter(piece=piece).exclude(activite='')
    a = (origine.filter(article=article) if article is not None else origine).first()
    return {axe: getattr(a, axe) for axe in ('centre_cout', 'activite', 'usine', 'zone', 'grade', 'article')
            if a is not None and getattr(a, axe)} or None


def date_saisie(data, cle='date'):
    """Date saisie dans une action (format ISO) ; à défaut, aujourd'hui."""
    valeur = (data or {}).get(cle)
    return date_type.fromisoformat(valeur) if valeur else timezone.localdate()


def _axes_regle(axes, centre):
    """Complète l'imputation passée par l'appelant avec le centre de coûts de la règle."""
    if centre is None:
        return axes
    if axes is None:
        return {'centre_cout': centre}
    if isinstance(axes, dict):
        return {**axes, 'centre_cout': axes.get('centre_cout') or centre}
    return [{**v, 'centre_cout': v.get('centre_cout') or centre} for v in axes]


def comptabiliser(evenement, d, libelle, montant, tiers=None, piece='', compte_debit=None, compte_credit=None,
                  analytique_debit=None, analytique_credit=None):
    """Génère l'écriture d'un événement de gestion d'après sa règle paramétrée (RG-1.1).

    Les comptes déterminés ailleurs (catégorie d'articles, compte de trésorerie, fiche du tiers) sont passés par
    l'appelant ; un montant négatif inverse le sens de l'écriture. Les axes analytiques de chaque côté (voir `imputer`)
    sont complétés par le centre de coûts de la règle.
    """
    montant = Decimal(montant).quantize(Decimal('0.01'))
    if montant == 0:
        return None
    r, schema = regle(evenement), SCHEMAS[evenement]
    debit, credit = compte_debit or r.compte_debit, compte_credit or r.compte_credit
    for cote, c in (('debit', debit), ('credit', credit)):
        if c is None:
            origine = getattr(schema, f'origine_{cote}') or 'à paramétrer dans la règle de comptabilisation'
            raise ErreurMetier(f'« {schema.libelle} » : le compte {"débité" if cote == "debit" else "crédité"} '
                               f'n\'est pas défini ({origine}).')
    d_, c_ = (ZERO, -montant) if montant < 0 else (montant, ZERO)
    return ecrire(journal_regle(evenement), d, libelle, [
        (debit, tiers if 'D' in schema.tiers else None, d_, c_, _axes_regle(analytique_debit, r.centre_debit)),
        (credit, tiers if 'C' in schema.tiers else None, c_, d_, _axes_regle(analytique_credit, r.centre_credit))],
        piece, evenement)


def comptabiliser_stock(evenement, mode, d, libelle, montant, piece='', analytique_debit=None, analytique_credit=None):
    """Flux d'un stock tenu par famille (M2-2 : CONSO_FDT, ENTREE_PF, SORTIE_PF).

    En inventaire permanent, l'écriture de la règle. En intermittent, aucune écriture générale : les mêmes lignes
    analytiques (origine, pièce, axes, quantités, montants), en déversement direct sur le compte de résultat de la règle,
    qui remplace le compte de stock ; le centre de stock garde la valeur en attente de régularisation. Retourne l'écriture,
    ou la liste des lignes analytiques.
    """
    if mode != 'INTERMITTENT':
        return comptabiliser(evenement, d, libelle, montant, piece=piece, analytique_debit=analytique_debit,
                             analytique_credit=analytique_credit)
    montant = Decimal(montant).quantize(Decimal('0.01'))
    if montant == 0:
        return []
    verifier_periode(d)
    r, schema = regle(evenement), SCHEMAS[evenement]
    comptes = {'debit': r.compte_debit, 'credit': r.compte_credit}
    stock_ = [cote for cote, c in comptes.items() if c is not None and c.nature == 'BILAN']
    resultat = [c for c in comptes.values() if c is not None and c.nature != 'BILAN']
    if len(stock_) != 1 or len(resultat) != 1:
        raise ErreurMetier(f'« {schema.libelle} » : en inventaire intermittent, la règle doit porter un compte de stock et un '
                           'compte de résultat.')
    jambes = []
    for cote, signe, axes in (('debit', 1, analytique_debit), ('credit', -1, analytique_credit)):
        ventilation = ventiler(signe * montant, _axes_regle(axes, getattr(r, f'centre_{cote}')) or {})
        if cote == stock_[0] and any(v.get('centre_cout') is None or v['centre_cout'].type == 'PRINCIPAL'
                                     for _, v in ventilation):
            raise ErreurMetier(f'« {schema.libelle} » : en inventaire intermittent, le côté stock de la règle doit être '
                               'imputé à un centre de stock ; paramétrez-le dans la règle de comptabilisation.')
        jambes += ventilation
    return [deverser(d, resultat[0], m, v, evenement, piece, libelle) for m, v in jambes]


def _lettrer_si_soldees(lignes):
    tot = lignes.aggregate(d=Sum('debit'), c=Sum('credit'))
    if tot['d'] is not None and tot['d'] == tot['c']:
        n = LigneEcriture.objects.exclude(lettrage='').values('lettrage').distinct().count() + 1
        lignes.update(lettrage=f'L{n:05d}')


def lettrer(tiers, piece):
    """Lettre les lignes du tiers rattachées à une pièce si elles s'équilibrent."""
    lignes = LigneEcriture.objects.filter(tiers=tiers, ecriture__piece=piece, lettrage='')
    for compte_id in set(lignes.values_list('compte_id', flat=True)):
        _lettrer_si_soldees(lignes.filter(compte_id=compte_id))


def lettrer_solde(tiers, compte):
    """Lettre ensemble les lignes en attente du tiers sur ce compte dès qu'elles se soldent : une avance ou un acompte
    se régularise par d'autres pièces que celle de son versement (décompte, note de frais, paie)."""
    _lettrer_si_soldees(LigneEcriture.objects.filter(tiers=tiers, compte=compte, lettrage=''))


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
             ('PHOTO', 'Photo'), ('MANUEL', 'Manuel'), ('PLAN', 'Plan'), ('GARANTIE', 'Garantie'), ('AUTRE', 'Autre')]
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

class FormatReleve(models.Model):
    """Format du fichier de relevé d'une banque : où trouver la date, le libellé, la référence et le montant."""
    SEPARATEURS = [(';', 'Point-virgule'), (',', 'Virgule'), ('TAB', 'Tabulation'), ('|', 'Barre verticale')]
    ENCODAGES = [('auto', 'Détection automatique'), ('utf-8', 'UTF-8'), ('latin-1', 'Latin-1 (Windows)')]
    DATES = [('%d/%m/%Y', 'JJ/MM/AAAA'), ('%d/%m/%y', 'JJ/MM/AA'), ('%d-%m-%Y', 'JJ-MM-AAAA'), ('%d.%m.%Y', 'JJ.MM.AAAA'),
             ('%Y-%m-%d', 'AAAA-MM-JJ'), ('%Y%m%d', 'AAAAMMJJ'), ('%m/%d/%Y', 'MM/JJ/AAAA')]
    MODES = [('UNIQUE', 'Une colonne de montant signé'), ('DEBIT_CREDIT', 'Deux colonnes : débit et crédit')]
    DECIMALES = [(',', 'Virgule (1 234,56)'), ('.', 'Point (1,234.56)')]
    nom = models.CharField('Banque / format', max_length=80, unique=True)
    separateur = models.CharField('Séparateur de colonnes (fichier CSV)', max_length=3, choices=SEPARATEURS, default=';')
    encodage = models.CharField('Encodage (fichier CSV)', max_length=8, choices=ENCODAGES, default='auto')
    lignes_entete = models.PositiveSmallIntegerField('Lignes à ignorer en tête de fichier', default=1)
    lignes_pied = models.PositiveSmallIntegerField('Lignes à ignorer en fin de fichier', default=0)
    colonne_date = models.PositiveSmallIntegerField('Colonne de la date', default=1, help_text='1 = première colonne (A).')
    format_date = models.CharField('Format de la date', max_length=10, choices=DATES, default='%d/%m/%Y')
    colonne_libelle = models.PositiveSmallIntegerField('Colonne du libellé', default=2)
    colonne_reference = models.PositiveSmallIntegerField('Colonne de la référence', null=True, blank=True,
                                                         help_text='Vide : le relevé ne donne pas de référence.')
    mode_montant = models.CharField('Présentation du montant', max_length=12, choices=MODES, default='UNIQUE')
    colonne_montant = models.PositiveSmallIntegerField('Colonne du montant', null=True, blank=True)
    debit_positif = models.BooleanField('Dans la colonne unique, un débit (sortie) est positif', default=False)
    colonne_debit = models.PositiveSmallIntegerField('Colonne du débit', null=True, blank=True)
    colonne_credit = models.PositiveSmallIntegerField('Colonne du crédit', null=True, blank=True)
    separateur_decimal = models.CharField('Séparateur décimal', max_length=1, choices=DECIMALES, default=',')

    class Meta:
        verbose_name = 'Format de relevé bancaire'
        verbose_name_plural = 'Formats de relevé bancaire'
        ordering = ['nom']

    def __str__(self):
        return self.nom

    def clean(self):
        if self.mode_montant == 'UNIQUE' and not self.colonne_montant:
            raise ValidationError('Indiquez la colonne du montant.')
        if self.mode_montant == 'DEBIT_CREDIT' and not (self.colonne_debit and self.colonne_credit):
            raise ValidationError('Indiquez la colonne du débit et celle du crédit.')
        if 0 in (self.colonne_date, self.colonne_libelle, self.colonne_reference, self.colonne_montant,
                 self.colonne_debit, self.colonne_credit):
            raise ValidationError('Les colonnes se numérotent à partir de 1.')

    def delimiteur(self):
        return '\t' if self.separateur == 'TAB' else self.separateur

    def resume(self):
        montant = f'montant col. {self.colonne_montant}' if self.mode_montant == 'UNIQUE' else \
            f'débit col. {self.colonne_debit}, crédit col. {self.colonne_credit}'
        reference = f', référence col. {self.colonne_reference}' if self.colonne_reference else ''
        return (f'{self.lignes_entete} ligne(s) d\'en-tête ignorée(s) ; date col. {self.colonne_date} '
                f'({self.get_format_date_display()}), libellé col. {self.colonne_libelle}{reference}, {montant} ; '
                f'CSV séparé par « {self.get_separateur_display().lower()} » ou Excel (.xlsx)')
    resume.short_description = 'Lecture du fichier'


class CompteTresorerie(models.Model):
    TYPES = [('CAISSE', 'Caisse'), ('BANQUE', 'Compte bancaire'), ('MOBILE', 'Mobile money')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    type = models.CharField('Type', max_length=8, choices=TYPES)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, verbose_name='Compte général')
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, validators=[valider_devise])
    solde_initial = models.DecimalField('Solde initial', max_digits=18, decimal_places=2, default=ZERO)
    mode_defaut = models.CharField('Compte par défaut pour le mode de règlement', max_length=10, choices=Tiers.MODES,
                                   blank=True)
    format_releve = models.ForeignKey(FormatReleve, null=True, blank=True, on_delete=models.PROTECT,
                                      verbose_name='Format de relevé de la banque',
                                      help_text='Nécessaire pour importer les relevés de ce compte.')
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
        return self.solde_initial * (1 if est_locale(self.devise) else ZERO) + \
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
    # Nature du flux : lignes du tableau de trésorerie du contrôle de gestion (§ 9.4.2).
    NATURES = [('VENTES_EXPORT', 'Encaissements export'), ('VENTES_LOCALES', 'Encaissements des ventes locales'),
               ('ACHATS_FDT', 'Achats de fond de tasse'), ('FOURNISSEURS', 'Fournisseurs et charges'),
               ('DETTE', 'Service de la dette'), ('AUTRE', 'Impôts, investissements et autres flux')]
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='mouvements',
                                          verbose_name='Compte de trésorerie')
    nature = models.CharField('Nature du flux', max_length=15, choices=NATURES, default='AUTRE')
    date = models.DateField('Date')
    libelle = models.CharField('Libellé', max_length=150)
    reference = models.CharField('Référence de paiement', max_length=40)
    montant = models.DecimalField('Montant (devise du compte)', max_digits=18, decimal_places=2)
    contre_valeur = models.DecimalField('Contre-valeur (devise de la société)', max_digits=18, decimal_places=2)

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


def mouvement_tresorerie(ct, d, libelle, reference, montant, contre_valeur=None, nature='AUTRE'):
    return MouvementTresorerie.objects.create(compte_tresorerie=ct, date=d, libelle=libelle, reference=reference, nature=nature,
                                              montant=montant, contre_valeur=montant if contre_valeur is None else contre_valeur)


# ---------------------------------------------------------------- Notifications par courriel

class ProfilNotification(models.Model):
    """Ce que chaque utilisateur souhaite recevoir par courriel, et ce qui lui a déjà été signalé."""
    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profil_notification')
    decisions = models.BooleanField('Courriel quand une nouvelle décision m\'attend', default=True)
    alertes = models.BooleanField('Courriel quand une nouvelle alerte me concerne', default=True)
    recapitulatif = models.BooleanField('Récapitulatif quotidien de ce qui reste à traiter', default=True)
    suivi = models.BooleanField('Courriel quand une décision est prise sur ce que j\'ai soumis', default=True)
    etat_taches = models.JSONField('Tâches au dernier relevé', null=True, blank=True, editable=False)
    alertes_vues = models.JSONField('Alertes déjà signalées', default=list, blank=True, editable=False)
    dernier_recapitulatif = models.DateField('Dernier récapitulatif', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'Réglage des notifications'
        verbose_name_plural = 'Réglages des notifications'

    def __str__(self):
        return f'Notifications de {self.utilisateur}'


class Courriel(models.Model):
    """File d'envoi et journal des courriels : chaque message est conservé, avec son état et ses tentatives."""
    STATUTS = [('A_ENVOYER', 'À envoyer'), ('ENVOYE', 'Envoyé'), ('ECHEC', 'Échec — sera retenté')]
    NATURES = [('DECISIONS', 'Décisions à prendre'), ('ALERTES', 'Alertes'), ('RECAPITULATIF', 'Récapitulatif quotidien'),
               ('SUIVI', 'Décision prise sur un document soumis'), ('AUTRE', 'Autre')]
    destinataire = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='courriels',
                                     verbose_name='Destinataire')
    adresse = models.EmailField('Adresse')
    nature = models.CharField('Nature', max_length=15, choices=NATURES, default='AUTRE')
    sujet = models.CharField('Sujet', max_length=200)
    corps = models.TextField('Message')
    cree_le = models.DateTimeField('Créé le', auto_now_add=True)
    envoye_le = models.DateTimeField('Envoyé le', null=True, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='A_ENVOYER')
    tentatives = models.PositiveSmallIntegerField('Tentatives', default=0)
    erreur = models.TextField('Dernière erreur', blank=True)

    class Meta:
        verbose_name = 'Courriel'
        verbose_name_plural = 'Courriels envoyés'
        ordering = ['-cree_le', '-id']

    def __str__(self):
        return self.sujet


class Soumission(models.Model):
    """Qui a soumis un document à une décision : il sera informé de la décision prise."""
    objet_type = models.CharField(max_length=60)
    objet_id = models.CharField(max_length=40)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['objet_type', 'objet_id'])]


# ---------------------------------------------------------------- Circuits d'approbation (corrections des modules 2 et 3)

class CircuitApprobation(models.Model):
    """Les étapes d'approbation d'un type de demande : chaque étape attend la décision d'un rôle."""
    TYPES = [('AVENANT_COMMANDE', 'Avenant de commande d\'achat'),
             ('ANNULATION_COMMANDE', 'Annulation du reste d\'une commande d\'achat'),
             ('ANNULATION_MISE_EN_SERVICE', 'Annulation d\'une mise en service d\'immobilisation'),
             ('ANNULATION_DOTATIONS', 'Annulation de dotations aux amortissements comptabilisées')]
    code = models.CharField('Type de demande', max_length=30, unique=True, choices=TYPES)

    class Meta:
        verbose_name = 'Circuit d\'approbation'
        verbose_name_plural = 'Circuits d\'approbation'
        ordering = ['code']

    def __str__(self):
        return self.get_code_display()

    def etapes_resume(self):
        return ' → '.join(e.role.name for e in self.etapes.select_related('role')) or '(aucune étape)'
    etapes_resume.short_description = 'Étapes'


class EtapeCircuit(models.Model):
    circuit = models.ForeignKey(CircuitApprobation, on_delete=models.CASCADE, related_name='etapes')
    rang = models.PositiveSmallIntegerField('Rang')
    role = models.ForeignKey('auth.Group', on_delete=models.PROTECT, related_name='+', verbose_name='Rôle approbateur')

    class Meta:
        verbose_name = 'Étape de circuit'
        ordering = ['rang']
        unique_together = [('circuit', 'rang')]

    def __str__(self):
        return f'{self.rang}. {self.role.name}'


class Approbation(models.Model):
    """Journal des décisions prises sur une demande, étape par étape."""
    DECISIONS = [('APPROUVEE', 'Approuvée'), ('REFUSEE', 'Refusée')]
    objet_type = models.CharField(max_length=60)
    objet_id = models.PositiveIntegerField()
    etape = models.PositiveSmallIntegerField('Étape')
    role = models.CharField('Rôle', max_length=150)                  # le nom entier du profil (auth.Group)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    verbose_name='Par')
    date = models.DateTimeField('Le', auto_now_add=True)
    decision = models.CharField('Décision', max_length=10, choices=DECISIONS)
    commentaire = models.CharField('Commentaire', max_length=300, blank=True)

    class Meta:
        verbose_name = 'Décision d\'approbation'
        ordering = ['date', 'id']
        indexes = [models.Index(fields=['objet_type', 'objet_id'])]


class DemandeApprouvable(models.Model):
    """Demande soumise au circuit d'approbation de son type, exécutée seulement à la dernière approbation.

    Une sous-classe donne `type_circuit()`, `executer(user)` (ce que la demande fait une fois approuvée) et, au besoin,
    `controler()`, repris à la soumission puis juste avant l'exécution. Les services sont dans `core.approbations`.
    """
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'En attente d\'approbation'), ('APPROUVEE', 'Approuvée — exécutée'),
               ('REFUSEE', 'Refusée'), ('ABANDONNEE', 'Abandonnée')]
    demandeur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                  editable=False, verbose_name='Demandeur')
    soumis_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Soumise par',
                                   help_text='Auteur de la dernière soumission : il ne décide pas de la demande.')
    motif = models.TextField('Motif de la demande')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    etape = models.PositiveSmallIntegerField('Étape en cours', default=0, editable=False)
    roles_circuit = models.TextField('Circuit', blank=True, editable=False,
                                     help_text='Rôles des étapes, figés à la soumission.')   # sans limite : un nom par étape
    date_soumission = models.DateTimeField('Soumise le', null=True, editable=False)
    date_decision = models.DateTimeField('Décidée le', null=True, editable=False)
    motif_refus = models.TextField('Motif du refus', blank=True, editable=False)

    class Meta:
        abstract = True

    def type_circuit(self):
        raise NotImplementedError

    def controler(self):
        """Contrôles de la demande, à la soumission puis juste avant l'exécution : lève ErreurMetier."""

    def executer(self, user):
        raise NotImplementedError

    def peut_etre_reprise(self):
        """Vrai si la demande soumise peut revenir en brouillon pour être corrigée ; sinon, elle s'abandonne."""
        return True

    def verrouiller(self):
        """Réserve la demande dans l'état où elle a été lue (statut et étape) : faux si une autre décision l'a changée
        entre-temps. Dans une transaction, la ligne reste réservée jusqu'à la fin, même sous SQLite."""
        return type(self).objects.filter(pk=self.pk, statut=self.statut, etape=self.etape).update(etape=self.etape) == 1

    def roles(self):
        return [r for r in self.roles_circuit.split('|') if r]

    def role_attendu(self):
        roles = self.roles()
        return roles[self.etape - 1] if self.statut == 'SOUMISE' and 1 <= self.etape <= len(roles) else None
    role_attendu.short_description = 'Décision attendue de'

    def decisions(self):
        return Approbation.objects.filter(objet_type=self._meta.label_lower, objet_id=self.pk).order_by('date', 'id')


# ---------------------------------------------------------------- Identité de l'entreprise

class Societe(models.Model):
    """Identité de l'entreprise : en-tête et mentions légales de tous les documents imprimés. Une seule fiche."""
    REGIMES = [('RNI', 'Régime du réel normal d\'imposition'), ('RSI', 'Régime du réel simplifié d\'imposition'),
               ('RME', 'Régime de la microentreprise'), ('TEE', 'Taxe d\'État de l\'entreprenant')]
    raison_sociale = models.CharField('Raison sociale', max_length=150)
    sigle = models.CharField('Sigle ou nom commercial', max_length=60, blank=True)
    forme_juridique = models.CharField('Forme juridique', max_length=60, blank=True, help_text='SA, SARL, SAS…')
    capital = models.DecimalField('Capital social (devise de la société)', max_digits=16, decimal_places=0, null=True,
                                  blank=True)
    activite = models.CharField('Activité', max_length=150, blank=True)
    adresse = models.CharField('Siège social', max_length=200, blank=True)
    boite_postale = models.CharField('Boîte postale', max_length=60, blank=True)
    ville = models.CharField('Ville', max_length=60, blank=True)
    pays = models.CharField('Pays', max_length=60, default='Côte d\'Ivoire')
    telephone = models.CharField('Téléphone', max_length=40, blank=True)
    courriel = models.EmailField('Courriel', blank=True)
    site_web = models.CharField('Site web', max_length=100, blank=True)
    rccm = models.CharField('N° RCCM', max_length=40, blank=True)
    ncc = models.CharField('N° de compte contribuable (NCC)', max_length=20, blank=True)
    regime_imposition = models.CharField('Régime d\'imposition', max_length=3, choices=REGIMES, blank=True)
    centre_impots = models.CharField('Centre des impôts de rattachement', max_length=100, blank=True)
    cnps = models.CharField('N° employeur CNPS', max_length=30, blank=True)
    banque = models.CharField('Banque des règlements clients', max_length=100, blank=True)
    rib = models.CharField('RIB / IBAN', max_length=60, blank=True)
    swift = models.CharField('Code SWIFT / BIC', max_length=20, blank=True)
    logo = models.FileField('Logo', upload_to='societe/', blank=True,
                            validators=[FileExtensionValidator(['png', 'jpg', 'jpeg', 'svg'])],
                            help_text='PNG, JPEG ou SVG ; imprimé en tête des documents.')
    pied_de_page = models.TextField('Mentions de pied de page', blank=True,
                                    help_text='Vide : composées à partir de l\'identité ci-dessus.')
    devise = models.ForeignKey(Devise, on_delete=models.PROTECT, to_field='code', default='XOF',
                               verbose_name='Devise de tenue de la comptabilité',
                               help_text='Se choisit tant que la comptabilité n\'a aucune écriture et qu\'aucun '
                                         'document n\'est saisi.')

    class Meta:
        verbose_name = 'Identité de l\'entreprise'
        verbose_name_plural = 'Identité de l\'entreprise'

    def __str__(self):
        return self.raison_sociale or 'Identité de l\'entreprise (à renseigner)'

    @classmethod
    def courante(cls):
        return cls.objects.order_by('pk').first() or cls.objects.create(raison_sociale='')

    def _devise_enregistree(self):
        return Societe.objects.filter(pk=self.pk).values_list('devise', flat=True).first() if self.pk else None

    def verrou_devise(self):
        """Le message du verrou de la devise de tenue si la comptabilité a déjà une écriture, sinon None."""
        premiere = Ecriture.objects.aggregate(d=Min('date'))['d']
        if premiere is None:
            return None
        code = self._devise_enregistree() or self.devise_id
        return f'La comptabilité est tenue en {code} depuis {premiere:%d/%m/%Y} : la devise de tenue ne se change plus.'

    def _controler_devise(self):
        """La devise enregistrée ; un changement est refusé dès que la comptabilité a une écriture, et tant que des
        documents sont saisis."""
        ancienne = self._devise_enregistree()
        if ancienne and ancienne != self.devise_id:
            verrou = self.verrou_devise() or _documents_saisis(ancienne)
            if verrou:
                raise ValidationError({'devise': verrou})
        return ancienne

    def clean(self):
        super().clean()
        self._controler_devise()

    def save(self, *args, **kwargs):
        """Un changement libre de la devise de tenue fait suivre les comptes de trésorerie et les tiers de l'ancienne ;
        `suivi` les nomme, pour l'historique et le message de l'écran : un aller-retour entre deux devises se voit."""
        self.suivi = ''
        with transaction.atomic():
            ancienne = self._controler_devise()
            super().save(*args, **kwargs)
            if ancienne and ancienne != self.devise_id:
                comptes = CompteTresorerie.objects.filter(devise=ancienne)
                tiers = Tiers.objects.filter(devise=ancienne)
                suivis = [f'{libelle} {_enumeration(noms)}' for libelle, noms in (
                    ('comptes de trésorerie', comptes.order_by('code').values_list('code', flat=True)),
                    ('tiers', tiers.order_by('nom').values_list('nom', flat=True))) if noms]
                self.suivi = f'Devise de tenue passée de {ancienne} à {self.devise_id}. ' + (
                    f'Passés en {self.devise_id} avec elle : {" ; ".join(suivis)}.' if suivis else
                    f'Aucun compte de trésorerie ni tiers n\'était en {ancienne}.')
                comptes.update(devise=self.devise_id)
                tiers.update(devise=self.devise_id)
                journaliser(None, self, 'Changement de devise', self.suivi)
        vider_cache_parametres()

    def nom(self):
        return self.raison_sociale or 'ERP KODE'

    def siege(self):
        return ' — '.join(x for x in (self.adresse, self.boite_postale, self.ville) if x)

    def identifiants(self):
        return ' · '.join(x for x in (f'RCCM {self.rccm}' if self.rccm else '', f'NCC {self.ncc}' if self.ncc else '',
                                      self.get_regime_imposition_display(), self.centre_impots) if x)

    def mentions(self):
        """Pied de page des documents : les mentions saisies, sinon celles composées à partir de l\'identité."""
        if self.pied_de_page.strip():
            return self.pied_de_page.strip()
        forme = self.forme_juridique
        if self.capital:
            forme = f'{forme or "Société"} au capital de {montant_affiche(self.capital)}'
        return ' — '.join(x for x in (self.raison_sociale, forme, f'Siège : {self.siege()}' if self.siege() else '',
                                      f'RCCM {self.rccm}' if self.rccm else '', f'NCC {self.ncc}' if self.ncc else '') if x)

    def logo_data_uri(self):
        """Le logo incorporé à la page imprimée : aucune configuration du serveur de fichiers n\'est nécessaire."""
        return _data_uri(self.logo)


def _documents_saisis(ancienne):
    """Le motif du refus d'un changement de devise de tenue tant que des documents sont saisis, quelle que soit leur
    devise : cours, contre-valeurs et montants y sont évalués dans l'ancienne (un document dans l'ancienne passerait en
    devise étrangère au cours 1). Les tiers et les comptes de trésorerie, eux, suivent la nouvelle devise."""
    nombres = [f'{modele._meta.verbose_name_plural} ({n})' for modele in _modeles_a_devise()
               if modele not in (Tiers, CompteTresorerie) and (n := modele._default_manager.count())]
    if not nombres:
        return ''
    return (f'Des documents sont déjà saisis : {", ".join(nombres)}. Ils sont évalués en {ancienne} (cours, '
            f'contre-valeurs, montants) : supprimez-les avant de changer la devise de tenue.')


def _enumeration(noms, limite=10):
    """Les noms séparés par des virgules ; au-delà de `limite`, le nombre des autres."""
    noms = list(noms)
    autres = len(noms) - limite
    return ', '.join(noms[:limite]) + (f' et {autres} autre{"s" if autres > 1 else ""}' if autres > 0 else '')


def _data_uri(fichier):
    """Une image incorporée à la page : data:<type>;base64,…"""
    if not fichier:
        return ''
    import base64
    import mimetypes
    try:
        with fichier.open('rb') as f:
            contenu = f.read()
    except (OSError, ValueError):
        return ''
    type_ = mimetypes.guess_type(fichier.name)[0] or 'image/png'
    return f'data:{type_};base64,' + base64.b64encode(contenu).decode()


# ---------------------------------------------------------------- Facture normalisée électronique (FNE)

class ConfigurationFNE(models.Model):
    """Raccordement à la plateforme FNE de la DGI. La clé API, secrète, se définit dans l'environnement du serveur
    (KODE_FNE_API_KEY) : elle n'est ni saisie ni conservée dans la base."""
    MODES = [('DESACTIVEE', 'Désactivée — aucune certification'),
             ('MANUELLE', 'Manuelle — certification sur la plateforme de la DGI, numéro saisi dans KODE'),
             ('TEST', 'Automatique — environnement de test de la DGI'),
             ('PRODUCTION', 'Automatique — production')]
    mode = models.CharField('Mode', max_length=12, choices=MODES, default='MANUELLE')
    url_test = models.CharField('Adresse de l\'environnement de test', max_length=200, default='http://54.247.95.108/ws')
    url_production = models.CharField('Adresse de production', max_length=200, blank=True,
                                      help_text='Transmise par la DGI après validation de vos spécimens de factures.')
    etablissement = models.CharField('Établissement', max_length=100, blank=True,
                                     help_text='Tel que déclaré dans votre espace FNE.')
    point_de_vente = models.CharField('Point de vente', max_length=100, blank=True,
                                      help_text='Tel que déclaré dans votre espace FNE.')
    montants_devise = models.BooleanField('Factures export : montants transmis dans la devise de la facture', default=False,
                                          help_text='Sinon en XOF, au cours de la facture. À confirmer lors des essais '
                                                    'avec la DGI.')
    visuel = models.FileField('Visuel FNE', upload_to='fne/', blank=True,
                              validators=[FileExtensionValidator(['png', 'jpg', 'jpeg', 'svg'])],
                              help_text='Le visuel officiel fourni par la DGI, imprimé à côté du QR code.')
    delai = models.PositiveSmallIntegerField('Délai d\'attente de la plateforme (secondes)', default=30)
    solde_stickers = models.IntegerField('Stickers restants', null=True, blank=True, editable=False)
    alerte_stickers = models.BooleanField('Alerte de stock de stickers', default=False, editable=False)
    solde_le = models.DateTimeField('Solde relevé le', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'Configuration FNE'
        verbose_name_plural = 'Configuration FNE'

    def __str__(self):
        return f'FNE — {self.get_mode_display()}'

    @classmethod
    def courante(cls):
        return cls.objects.order_by('pk').first() or cls.objects.create()

    def active(self):
        return self.mode != 'DESACTIVEE'

    def automatique(self):
        return self.mode in ('TEST', 'PRODUCTION')

    def url(self):
        return (self.url_test if self.mode == 'TEST' else self.url_production).strip().rstrip('/')

    def cle(self):
        return 'Définie' if getattr(settings, 'KODE_FNE_API_KEY', '') else 'Absente (variable KODE_FNE_API_KEY)'
    cle.short_description = 'Clé API'

    def clean(self):
        if self.mode == 'PRODUCTION' and not self.url_production.strip():
            raise ValidationError({'url_production': 'Indiquez l\'adresse de production transmise par la DGI.'})
        if self.automatique() and not (self.etablissement.strip() and self.point_de_vente.strip()):
            raise ValidationError('L\'établissement et le point de vente sont exigés par la FNE.')

    def visuel_data_uri(self):
        return _data_uri(self.visuel)


class EchangeFNE(models.Model):
    """Journal des échanges avec la plateforme FNE (surveillance des transactions demandée par la DGI)."""
    OPERATIONS = [('SIGN', 'Certification'), ('REFUND', 'Avoir')]
    date = models.DateTimeField('Date', auto_now_add=True)
    document = models.CharField('Document', max_length=150)
    objet_type = models.CharField(max_length=60)
    objet_id = models.CharField(max_length=40)
    operation = models.CharField('Opération', max_length=6, choices=OPERATIONS)
    url = models.CharField('Adresse', max_length=300)
    requete = models.JSONField('Requête', default=dict)
    statut_http = models.PositiveSmallIntegerField('Statut HTTP', null=True, blank=True)
    reponse = models.TextField('Réponse', blank=True)
    succes = models.BooleanField('Réussi', default=False)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    verbose_name='Utilisateur')

    class Meta:
        verbose_name = 'Échange avec la FNE'
        verbose_name_plural = 'Échanges avec la FNE'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'{self.get_operation_display()} — {self.document}'


class Favori(models.Model):
    """Une page de l'ERP que l'utilisateur veut retrouver d'un clic : son adresse, et le titre qu'il lui donne."""
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='favoris',
                                    verbose_name='Utilisateur')
    titre = models.CharField('Titre', max_length=80)
    url = models.CharField('Adresse', max_length=300)
    ordre = models.PositiveIntegerField('Ordre', default=0)

    class Meta:
        verbose_name = 'Favori'
        verbose_name_plural = 'Favoris'
        ordering = ['ordre', 'id']
        constraints = [models.UniqueConstraint(fields=['utilisateur', 'url'], name='favori_unique_par_utilisateur')]

    def __str__(self):
        return self.titre


class FiltreEnregistre(models.Model):
    """La recherche d'une liste, retenue sous un nom : l'écran et les paramètres de sa liste. Partagé, le filtre est
    proposé à tous ceux qui voient l'écran ; seul son auteur le retire."""
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                    related_name='filtres_enregistres', verbose_name='Utilisateur')
    ecran = models.CharField('Écran', max_length=60, db_index=True)
    nom = models.CharField('Nom', max_length=60)
    requete = models.CharField('Recherche', max_length=500)
    partage = models.BooleanField('Partagé', default=False)

    class Meta:
        verbose_name = 'Filtre enregistré'
        verbose_name_plural = 'Filtres enregistrés'
        ordering = ['nom', 'id']
        constraints = [models.UniqueConstraint(fields=['utilisateur', 'ecran', 'nom'],
                                               name='filtre_unique_par_utilisateur_et_ecran')]

    def __str__(self):
        return self.nom
