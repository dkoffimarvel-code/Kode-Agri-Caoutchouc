"""Module 5 — Logistique et vente : contrats, sous-contrats, voyages, empotage, embarquement."""
import math
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

from core.models import (FRANCS_CFA, PARITE_EURO, ZERO, Article, CertifiableFNE, Document, Specifications, Tiers, Usine,
                         code_devise_societe, est_locale, param, valider_devise)

EMBALLAGES = [('GPS5', 'Metal box GPS5'), ('MB5', 'Metal box MB5'), ('PALETTE', 'Palette en plastique'), ('VRAC', 'En vrac')]
PAIEMENTS = [('PREFINANCEMENT', 'Préfinancement'), ('REMISE_DOC', 'Paiement contre remise documentaire')]
GRADES = {'categorie__in': ('PF', 'DECLASSE')}


def capacite_conteneur(emballage):
    """RG-5.12 : 16 colis palettisés, 17 colis en vrac (paramétrable)."""
    return int(param('CAPACITE_VRAC' if emballage == 'VRAC' else 'CAPACITE_PALETTE'))


def convertir(poids_kg, emballage):
    """RG-5.4 : conversion d'un poids en conteneurs, colis et balles."""
    poids_colis = param('POIDS_COLIS')
    colis = math.ceil(Decimal(poids_kg) / poids_colis)
    return {'conteneurs': math.ceil(colis / capacite_conteneur(emballage)), 'colis': colis,
            'balles': colis * int(param('BALLES_PAR_COLIS'))}


class Armateur(models.Model):
    nom = models.CharField('Armateur', max_length=60, unique=True)
    jours_detention = models.PositiveSmallIntegerField('Franchise de détention des conteneurs vides (jours)', default=30)
    bmc_obligatoire = models.BooleanField('BMC obligatoire', default=False)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class ContratVente(Document, Specifications):
    SOUCHE = 'CTV'
    TYPES = [('SPOT', 'Spot'), ('LONG_TERME', 'Long terme')]
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMIS', 'En attente d\'approbation DG'), ('APPROUVE', 'Approuvé'),
               ('REFUSE', 'Refusé'), ('SOLDE', 'Soldé')]
    reference_client = models.CharField('N° contrat (référence client)', max_length=40)
    type = models.CharField('Type de contrat', max_length=10, choices=TYPES)
    client = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='contrats', limit_choices_to={'type': 'CLIENT'},
                               verbose_name='Client')
    grade = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=GRADES, verbose_name='Grade')
    date = models.DateField('Date du contrat')
    embarquement_debut = models.DateField('Période d\'embarquement — du')
    embarquement_fin = models.DateField('Période d\'embarquement — au')
    incoterm = models.CharField('Incoterm', max_length=10, blank=True, help_text='Vide : repris de la fiche client.')
    port = models.CharField('Port d\'embarquement', max_length=60, default='Abidjan')
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Usine')
    conditions_paiement = models.CharField('Conditions de paiement', max_length=20, choices=PAIEMENTS, blank=True,
                                           help_text='Vide : reprises de la fiche client.')
    emballage = models.CharField('Type d\'emballage', max_length=8, choices=EMBALLAGES, default='PALETTE')
    conditions_contrat = models.CharField('Conditions contrat', max_length=80, default='International TSR contracts')
    eudr = models.BooleanField('Statut de traçabilité EUDR', null=True,
                               help_text='Obligatoire : EUDR (Oui) ou NON EUDR (Non).')
    poids = models.DecimalField('Poids (kg)', max_digits=14, decimal_places=2)
    prix_tonne = models.DecimalField('Prix (devise par tonne)', max_digits=12, decimal_places=2)
    devise = models.CharField('Devise', max_length=3, blank=True, validators=[valider_devise],
                              help_text='Vide : reprise de la fiche client.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Contrat de vente'
        verbose_name_plural = 'Contrats de vente'
        ordering = ['-date', '-id']

    def clean(self):
        if self.eudr is None:
            raise ValidationError({'eudr': 'Le statut de traçabilité (EUDR / NON EUDR) est obligatoire (RG-5.16).'})
        if self.embarquement_debut and self.embarquement_fin and self.embarquement_fin < self.embarquement_debut:
            raise ValidationError('La période d\'embarquement est incohérente.')

    def save(self, *args, **kwargs):
        nouveau = self._state.adding
        if self.client_id:
            self.devise = self.devise or self.client.devise or 'EUR'
            self.incoterm = self.incoterm or self.client.incoterm
            self.conditions_paiement = self.conditions_paiement or self.client.conditions_paiement
            # RG-5.3 : long terme = héritage de la fiche client ; spot = valeurs du contrat, à défaut celles du client.
            if nouveau and (self.type == 'LONG_TERME' or not self.a_des_specs()):
                self.copier_specs(self.client)
        super().save(*args, **kwargs)

    def mois_embarquement(self):
        return f'{self.embarquement_debut:%m/%Y}'
    mois_embarquement.short_description = 'Mois d\'embarquement'

    def conversion(self):
        return convertir(self.poids, self.emballage)

    def nb_conteneurs(self):
        return self.conversion()['conteneurs']
    nb_conteneurs.short_description = 'Conteneurs'

    def nb_balles(self):
        return self.conversion()['balles']
    nb_balles.short_description = 'Balles'

    def montant(self):
        return (self.poids / 1000 * self.prix_tonne).quantize(Decimal('0.01'))
    montant.short_description = 'Montant (devise)'

    def poids_affecte(self):
        return self.lignes_sous_contrat.aggregate(t=Sum('quantite'))['t'] or ZERO
    poids_affecte.short_description = 'Affecté en sous-contrats (kg)'

    def poids_livre(self):
        return self.lignes_sous_contrat.filter(sous_contrat__statut__in=('EXPEDIE', 'FACTURE', 'CLOTURE')) \
            .aggregate(t=Sum('quantite'))['t'] or ZERO
    poids_livre.short_description = 'Livré (kg)'

    def reste_a_livrer(self):
        return self.poids - self.poids_livre()
    reste_a_livrer.short_description = 'Reste à livrer (kg)'


class SousContrat(Document):
    """Une expédition (un navire), tirée d'un ou de plusieurs contrats."""
    SOUCHE = 'SCT'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMIS', 'En attente de validation'), ('VALIDE', 'Validé'),
               ('EXPEDIE', 'Expédié'), ('FACTURE', 'Facturé'), ('CLOTURE', 'Clôturé')]
    date = models.DateField('Date de saisie des instructions')
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Usine')
    grade = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=GRADES, verbose_name='Grade à charger')
    conditionnement = models.CharField('Conditionnement', max_length=8, choices=EMBALLAGES, default='PALETTE')
    marquage = models.CharField('Marquage palette', max_length=100, blank=True)
    remarques = models.TextField('Autres remarques client', blank=True)
    phyto = models.BooleanField('Certificat phytosanitaire requis', default=False)
    certificat_garantie = models.BooleanField('Certificat de garantie', default=False)
    navire = models.CharField('Navire souhaité', max_length=80, blank=True)
    armateur = models.ForeignKey(Armateur, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Armateur')
    numero_voyage = models.CharField('N° voyage', max_length=40, blank=True)
    booking = models.CharField('N° booking', max_length=40, blank=True)
    date_booking = models.DateField('Date de validation du booking', null=True, blank=True)
    bmc = models.CharField('N° BMC', max_length=40, blank=True)
    pays_destination = models.CharField('Pays de destination', max_length=60, blank=True)
    date_embarquement_prevue = models.DateField('Date prévue d\'embarquement')
    date_embarquement_maj = models.DateField('Date mise à jour d\'embarquement', null=True, blank=True)
    date_fermeture_navire = models.DateField('Date de fermeture du navire', null=True, blank=True)
    banque_domiciliation = models.CharField('Banque de domiciliation', max_length=80, blank=True)
    transitaire = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type': 'TRANSITAIRE'}, verbose_name='Transitaire')
    shipper = models.CharField('Shipper', max_length=150, blank=True)
    consignee = models.TextField('Consignee (1 / 2)', blank=True)
    notify = models.TextField('Notify party (1 / 2 / 3)', blank=True)
    # Suivi des dates au départ port (§ 5.2.5)
    date_impression_bl = models.DateField('Date d\'impression BL', null=True, blank=True)
    date_depart_bateau = models.DateField('Date du départ du bateau', null=True, blank=True)
    date_reception_bl = models.DateField('Date de réception BL', null=True, blank=True)
    date_expedition_documents = models.DateField('Date d\'expédition des documents', null=True, blank=True)
    date_reception_phyto = models.DateField('Date de réception phyto', null=True, blank=True)
    date_bon_a_embarquer = models.DateField('Date de réception du bon à embarquer', null=True, blank=True)
    numero_daex = models.CharField('Numéro DAEX', max_length=40, blank=True)
    numero_d6 = models.CharField('Numéro D6', max_length=40, blank=True)
    date_d6 = models.DateField('Date D6', null=True, blank=True)
    numero_ae_ec = models.CharField('Numéro AE + EC', max_length=60, blank=True)
    # Déclaration d'exportation (§ 5.4.4)
    numero_declaration = models.CharField('N° déclaration d\'exportation', max_length=40, blank=True)
    date_declaration = models.DateField('Date de déclaration', null=True, blank=True)
    poids_declare = models.DecimalField('Poids déclaré (kg)', max_digits=14, decimal_places=2, null=True, blank=True,
                                        help_text='Poids déclaré à l\'export : base du DUS et de la parafiscalité.')
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8,
                                      null=True, blank=True,
                                      help_text='À saisir avant la soumission quand le contrat n\'est pas dans la devise '
                                                'de la société ; l\'euro prend d\'office sa parité fixe en francs CFA.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    scinde_de = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='scissions',
                                  editable=False, verbose_name='Scindé de')

    SUIVI = ['date_impression_bl', 'date_depart_bateau', 'date_reception_bl', 'date_expedition_documents',
             'date_reception_phyto', 'date_bon_a_embarquer', 'numero_daex', 'numero_d6', 'date_d6', 'numero_ae_ec',
             'numero_declaration', 'date_declaration', 'poids_declare', 'date_embarquement_maj', 'booking', 'date_booking', 'bmc',
             'taux_change']

    class Meta:
        verbose_name = 'Sous-contrat'
        verbose_name_plural = 'Sous-contrats'
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if self.pk:                                 # la devise vient des lignes, enregistrées après le sous-contrat
            self.completer_cours()
        super().save(*args, **kwargs)

    def completer_cours(self):
        """Le cours que la devise impose : 1 dans la devise de la société, la parité fixe de l'euro dans une société en
        francs CFA. Rend le message à afficher quand le cours reste à saisir, une chaîne vide sinon."""
        devise = self.devise()
        if est_locale(devise):
            self.taux_change = 1                    # un sous-contrat dans la devise de la société est toujours au cours 1
        elif self.taux_change is None and devise == 'EUR' and code_devise_societe() in FRANCS_CFA:
            self.taux_change = PARITE_EURO
        if devise and self.taux_change is None:
            return f'Indiquez le cours du sous-contrat : unités de {code_devise_societe()} pour 1 {devise}.'
        return ''

    def clean(self):
        if self.bmc and not self.date_booking:
            raise ValidationError('Le BMC est daté du lendemain de la validation du booking : saisissez la date du booking.')
        if self.pk and self.statut != 'BROUILLON' and (manque := self.completer_cours()):
            raise ValidationError({'taux_change': manque})   # le planning et la facture convertissent à ce cours

    def date_embarquement(self):
        return self.date_embarquement_maj or self.date_embarquement_prevue

    def date_limite_booking(self):
        """RG-5.6 : 48 h si les instructions sont saisies le mois de la livraison, 7 jours si saisies avant."""
        e = self.date_embarquement()
        meme_mois = (self.date.year, self.date.month) == (e.year, e.month)
        return self.date + timedelta(days=2 if meme_mois else 7)
    date_limite_booking.short_description = 'Date limite de booking'

    def date_bmc(self):
        """RG-5.7 : un jour après la validation du booking."""
        return self.date_booking + timedelta(days=1) if self.date_booking and self.armateur_id and \
            self.armateur.bmc_obligatoire else None
    date_bmc.short_description = 'Date du BMC'

    def quantite(self):
        return self.lignes.aggregate(t=Sum('quantite'))['t'] or ZERO
    quantite.short_description = 'Quantité à livrer (kg)'

    def conversion(self):
        return convertir(self.quantite(), self.conditionnement)

    def nb_conteneurs(self):
        return self.conversion()['conteneurs']
    nb_conteneurs.short_description = 'Conteneurs'

    def montant(self):
        return sum((l.montant() for l in self.lignes.select_related('contrat')), ZERO)
    montant.short_description = 'Montant (devise)'

    def devise(self):
        l = self.lignes.select_related('contrat').first()
        return l.contrat.devise if l else ''

    def contrats(self):
        return ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=self).distinct()

    def client(self):
        l = self.lignes.select_related('contrat__client').first()
        return l.contrat.client if l else None
    client.short_description = 'Client'

    def eudr(self):
        lignes = list(self.lignes.select_related('contrat'))
        return bool(lignes) and all(l.contrat.eudr for l in lignes)
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def specs(self):
        """Exigences applicables : les plus strictes des contrats couverts."""
        l = self.lignes.select_related('contrat').first()
        return l.contrat if l else None

    def poids_charge(self):
        from production.models import Colis
        return Colis.objects.filter(equivalent__sous_contrat=self).aggregate(t=Sum('poids'))['t'] or ZERO
    poids_charge.short_description = 'Poids empoté (kg)'


class LigneSousContrat(models.Model):
    sous_contrat = models.ForeignKey(SousContrat, on_delete=models.CASCADE, related_name='lignes')
    contrat = models.ForeignKey(ContratVente, on_delete=models.PROTECT, related_name='lignes_sous_contrat',
                                limit_choices_to={'statut': 'APPROUVE'}, verbose_name='Contrat')
    quantite = models.DecimalField('Quantité à livrer (kg)', max_digits=14, decimal_places=2)

    class Meta:
        unique_together = [('sous_contrat', 'contrat')]

    def clean(self):
        c = self.contrat
        if c.statut != 'APPROUVE':
            raise ValidationError('Le contrat doit être approuvé.')
        deja = c.lignes_sous_contrat.exclude(pk=self.pk).aggregate(t=Sum('quantite'))['t'] or ZERO
        if deja + self.quantite > c.poids:
            raise ValidationError(f'Dépassement du contrat : il reste {c.poids - deja} kg à affecter.')
        autres = self.sous_contrat.lignes.exclude(pk=self.pk).select_related('contrat')
        for a in autres:
            if a.contrat.client_id != c.client_id or a.contrat.devise != c.devise or a.contrat.eudr != c.eudr:
                raise ValidationError('Les contrats regroupés doivent partager client, devise et statut de traçabilité.')

    def montant(self):
        return (self.quantite / 1000 * self.contrat.prix_tonne).quantize(Decimal('0.01'))
    montant.short_description = 'Montant (devise)'


class DocumentLiasse(models.Model):
    sous_contrat = models.ForeignKey(SousContrat, on_delete=models.CASCADE, related_name='documents')
    libelle = models.CharField('Document', max_length=100)
    livre = models.BooleanField('Livré au client', default=False)


class FraisSupplementaire(models.Model):
    sous_contrat = models.ForeignKey(SousContrat, on_delete=models.CASCADE, related_name='frais')
    libelle = models.CharField('Motif', max_length=150)
    montant = models.DecimalField('Montant (devise de la société)', max_digits=14, decimal_places=2)


class OrdreVoyage(Document):
    """Un voyage : un camion, un transporteur, deux conteneurs au plus."""
    SOUCHE = 'VOY'
    STATUTS = [('PLANIFIE', 'Planifié'), ('AFFECTE', 'Conteneurs affectés'), ('A_CLOTURER', 'Voyage à clôturer'),
               ('CLOTURE', 'Clôturé')]
    TRANSPORTS = [('SIMPLE', 'Simple plateau'), ('BITRAIN', 'Bi-train')]
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Usine')
    transporteur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='voyages',
                                     limit_choices_to={'type': 'TRANSITAIRE'}, verbose_name='Transporteur')
    vehicule = models.CharField('Véhicule (camion / plateau)', max_length=60)
    trajet = models.CharField('Trajet', max_length=100, blank=True)
    type_transport = models.CharField('Type de transport', max_length=8, choices=TRANSPORTS, default='SIMPLE')
    date = models.DateField('Date de prise de conteneur prévue')
    date_chargement = models.DateField('Date de chargement prévue')
    port = models.CharField('Port d\'embarquement', max_length=60, default='Abidjan')
    parc_armateur = models.CharField('Parc armateur', max_length=80, blank=True)
    parc_terre_plein = models.CharField('Parc terre-plein', max_length=80, blank=True)
    # Affectation conteneurs
    conducteur = models.CharField('Conducteur', max_length=80, blank=True)
    permis = models.CharField('N° et catégorie du permis', max_length=40, blank=True)
    date_prise = models.DateField('Date de prise des conteneurs', null=True, blank=True)
    urgent = models.BooleanField('Priorité urgente', default=False)
    # Immobilisation camion
    frais_immobilisation = models.DecimalField('Frais d\'immobilisation (devise de la société)', max_digits=14, decimal_places=2, default=ZERO)
    motif_immobilisation = models.CharField('Motif de l\'immobilisation', max_length=200, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='PLANIFIE', editable=False)

    class Meta:
        verbose_name = 'Ordre de voyage'
        verbose_name_plural = 'Ordres de voyage'
        ordering = ['-date', '-id']

    def clean(self):
        if self.frais_immobilisation and not self.motif_immobilisation:
            raise ValidationError('Le motif de l\'immobilisation est obligatoire (RG-5.19).')


class Conteneur(models.Model):
    STATUTS = [('PREVU', 'Prévu'), ('VIDE', 'Vide — pris au parc armateur'), ('EMPOTAGE', 'En cours d\'empotage'),
               ('EMPOTE', 'Empoté — en route vers le terre-plein'), ('TERRE_PLEIN', 'Au terre-plein'),
               ('PORT', 'Au port (Gate In)'), ('EMBARQUE', 'Embarqué')]
    voyage = models.ForeignKey(OrdreVoyage, on_delete=models.CASCADE, related_name='conteneurs', verbose_name='Voyage')
    sous_contrat = models.ForeignKey(SousContrat, on_delete=models.PROTECT, related_name='conteneurs',
                                     limit_choices_to={'statut': 'VALIDE'}, verbose_name='Sous-contrat')
    numero_serie = models.CharField('N° de série conteneur', max_length=20, blank=True)
    plomb = models.CharField('N° de plomb', max_length=30, blank=True)
    tare = models.DecimalField('Tare (kg)', max_digits=8, decimal_places=2, null=True, blank=True)
    date_prise = models.DateField('Date de prise', null=True, blank=True, editable=False)
    date_terre_plein = models.DateField('Entrée au terre-plein', null=True, blank=True, editable=False)
    date_port = models.DateField('Entrée au port (Gate In)', null=True, blank=True, editable=False)
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='PREVU', editable=False)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.numero_serie or f'Conteneur prévu ({self.sous_contrat})'

    def clean(self):
        if self.voyage_id and self.voyage.conteneurs.exclude(pk=self.pk).count() >= 2:
            raise ValidationError('Un voyage ne peut contenir que 2 conteneurs au maximum.')
        if self.numero_serie and Conteneur.objects.filter(numero_serie=self.numero_serie).exclude(pk=self.pk) \
                .exclude(statut='EMBARQUE').exists():
            raise ValidationError('Ce numéro de série de conteneur est déjà en cours d\'utilisation.')

    def armateur(self):
        return self.sous_contrat.armateur
    armateur.short_description = 'Armateur'

    def booking(self):
        return self.sous_contrat.booking
    booking.short_description = 'N° booking'

    def poids_net_prevu(self):
        return capacite_conteneur(self.sous_contrat.conditionnement) * param('POIDS_COLIS')
    poids_net_prevu.short_description = 'Poids net prévu (kg)'

    def date_limite_detention(self):
        """RG-5.8 : date de prise + franchise de l'armateur."""
        a = self.sous_contrat.armateur
        return self.date_prise + timedelta(days=a.jours_detention) if self.date_prise and a else None
    date_limite_detention.short_description = 'Limite de détention'


class EquivalentConteneur(Document):
    """Ensemble de colis destiné à un conteneur ; support du contrôle à libération (RG-4.12)."""
    SOUCHE = 'EQC'
    STATUTS = [('PREPARATION', 'En préparation'), ('CONTROLE', 'En contrôle à libération'), ('LIBERE', 'Libéré'),
               ('EMPOTE', 'Empoté')]
    sous_contrat = models.ForeignKey(SousContrat, on_delete=models.PROTECT, related_name='equivalents',
                                     limit_choices_to={'statut': 'VALIDE'}, verbose_name='Sous-contrat')
    date = models.DateField('Date')
    conteneur = models.OneToOneField(Conteneur, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='equivalent', verbose_name='Conteneur')
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='PREPARATION', editable=False)
    date_expedition = models.DateField('Date d\'expédition', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'Équivalent conteneur'
        verbose_name_plural = 'Équivalents conteneur (empotage)'
        ordering = ['-id']

    def capacite(self):
        return capacite_conteneur(self.sous_contrat.conditionnement)
    capacite.short_description = 'Capacité (colis)'

    def nb_colis(self):
        return self.colis.count()
    nb_colis.short_description = 'Colis affectés'

    def poids(self):
        return self.colis.aggregate(t=Sum('poids'))['t'] or ZERO
    poids.short_description = 'Poids net (kg)'

    def eudr(self):
        return self.sous_contrat.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True


class ChargeLogistique(Document):
    """Réception d'achat générée par la logistique, à facturer par la comptabilité."""
    SOUCHE = 'RCL'
    TYPES = [('DUS', 'DUS et frais de douane'), ('PARAFISCALITE', 'Parafiscalité'), ('VOYAGE', 'Transport — voyage'),
             ('IMMOBILISATION', 'Immobilisation camion'), ('TRANSFERT_PORT', 'Transfert terre-plein → port'),
             ('FRANCHISE', 'Forfait franchise terre-plein'), ('HORS_FRANCHISE', 'Stockage hors franchise'),
             ('TRANSIT', 'Frais de transit'), ('SUPPLEMENT', 'Frais supplémentaires')]
    STATUTS = [('A_FACTURER', 'Reçue — à facturer'), ('FACTUREE', 'Facturée')]
    type = models.CharField('Nature', max_length=15, choices=TYPES)
    date = models.DateField('Date')
    tiers = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='charges_logistiques',
                              verbose_name='Fournisseur')
    sous_contrat = models.ForeignKey(SousContrat, null=True, blank=True, on_delete=models.PROTECT, related_name='charges',
                                     verbose_name='Sous-contrat')
    voyage = models.ForeignKey(OrdreVoyage, null=True, blank=True, on_delete=models.PROTECT, related_name='charges',
                               verbose_name='Voyage')
    libelle = models.CharField('Libellé', max_length=200)
    montant = models.DecimalField('Montant (devise de la société)', max_digits=16, decimal_places=2)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='A_FACTURER')
    declaration = models.CharField('Déclaration d\'exportation', max_length=40, blank=True, editable=False)

    class Meta:
        verbose_name = 'Réception de frais logistiques'
        verbose_name_plural = 'Réceptions de frais logistiques'
        ordering = ['-id']


class PrixReferenceCAF(models.Model):
    """Prix de référence CAF du mois (M5-3) : le DUS vaut TAUX_DUS % de ce prix × le poids déclaré à l'export."""
    mois = models.DateField('Mois', unique=True, help_text='Ramené au 1er du mois.')
    prix = models.DecimalField('Prix de référence CAF (par kg)', max_digits=12, decimal_places=2)
    observation = models.CharField('Observation', max_length=200, blank=True)

    class Meta:
        verbose_name = 'Prix de référence CAF'
        verbose_name_plural = 'Prix de référence CAF'
        ordering = ['-mois']

    def __str__(self):
        return f'{self.mois:%m/%Y}'

    def clean(self):
        if self.mois:
            self.mois = self.mois.replace(day=1)
        if self.prix is not None and self.prix <= 0:
            raise ValidationError({'prix': 'Le prix de référence CAF est positif.'})

    @classmethod
    def du_mois(cls, d):
        return cls.objects.filter(mois__year=d.year, mois__month=d.month).first()


class ContratLogistique(Document):
    """Contrat d'un transporteur ou d'un transitaire (M5-1) : sa grille de tarifs, signée par la direction, vaut
    approbation des commandes d'appel passées à chaque événement logistique."""
    SOUCHE = 'CTL'
    STATUTS = [('BROUILLON', 'En préparation'), ('SIGNE', 'Signé — en vigueur'), ('CLOS', 'Clos')]
    prestataire = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='contrats_logistiques',
                                    limit_choices_to={'type': 'TRANSITAIRE'}, verbose_name='Prestataire')
    objet = models.CharField('Objet', max_length=200)
    date_debut = models.DateField('Début')
    date_fin = models.DateField('Fin')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    signe_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                  editable=False, verbose_name='Signé par')
    date_signature = models.DateField('Signé le', null=True, editable=False)

    class Meta:
        verbose_name = 'Contrat logistique'
        verbose_name_plural = 'Contrats logistiques'
        ordering = ['-date_debut', '-id']

    def __str__(self):
        return f'{self.numero} — {self.prestataire.nom}' if self.prestataire_id else self.numero

    def date_numerotation(self):
        return self.date_debut

    def clean(self):
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            raise ValidationError({'date_fin': 'La fin du contrat précède son début.'})

    def en_vigueur(self, jour):
        return self.statut == 'SIGNE' and self.date_debut <= jour <= self.date_fin


class TarifLogistique(models.Model):
    """Un prix unitaire du contrat, dans la devise de la société et hors taxes, par prestation."""
    PRESTATIONS = [('VOYAGE_SIMPLE', 'Voyage simple plateau (par voyage)'),
                   ('VOYAGE_BITRAIN', 'Voyage bi-train (par voyage)'),
                   ('TRANSFERT_PORT', 'Transfert terre-plein → port (par conteneur)'),
                   ('FRANCHISE', 'Forfait franchise terre-plein (par conteneur)'),
                   ('HORS_FRANCHISE', 'Stockage hors franchise (par conteneur et par jour)'),
                   ('TRANSIT', 'Transit (par conteneur)')]
    contrat = models.ForeignKey(ContratLogistique, on_delete=models.CASCADE, related_name='tarifs')
    prestation = models.CharField('Prestation', max_length=15, choices=PRESTATIONS)
    prix_unitaire = models.DecimalField('Prix unitaire (HT)', max_digits=14, decimal_places=2)

    class Meta:
        verbose_name = 'Tarif logistique'
        verbose_name_plural = 'Tarifs logistiques'
        ordering = ['id']
        unique_together = [('contrat', 'prestation')]

    def __str__(self):
        return f'{self.get_prestation_display()} : {self.prix_unitaire}'

    def clean(self):
        if self.prix_unitaire is not None and self.prix_unitaire <= 0:
            raise ValidationError({'prix_unitaire': 'Le prix d\'un tarif est positif.'})


class FactureVente(Document, CertifiableFNE):
    SOUCHE = 'FEX'
    sous_contrat = models.OneToOneField(SousContrat, on_delete=models.PROTECT, related_name='facture',
                                        verbose_name='Sous-contrat')
    client = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='factures_vente', verbose_name='Client')
    date = models.DateField('Date')
    poids = models.DecimalField('Poids net (kg)', max_digits=14, decimal_places=2)
    devise = models.CharField('Devise', max_length=3, validators=[valider_devise])
    montant_devise = models.DecimalField('Montant (devise)', max_digits=16, decimal_places=2)
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8)
    montant_fcfa = models.DecimalField('Contre-valeur (devise de la société)', max_digits=18, decimal_places=2)
    echeance = models.DateField('Échéance', null=True, blank=True)

    def encaisse(self):
        return self.reglements.filter(statut='VALIDE').aggregate(t=Sum('montant'))['t'] or ZERO
    encaisse.short_description = 'Encaissé (devise)'

    def credite(self):
        from compta.models import credits_imputes
        return credits_imputes(self)
    credite.short_description = 'Avoirs imputés (devise)'

    def reste(self):
        return self.montant_devise - self.encaisse() - self.credite()
    reste.short_description = 'Reste à encaisser (devise)'

    def quantite_reprise(self, ligne=None):
        """Poids déjà repris par des avoirs validés (réfactions, annulation)."""
        from compta.models import LigneAvoir
        return LigneAvoir.objects.filter(avoir__facture_vente=self, avoir__statut__in=('VALIDE', 'SOLDE')) \
            .aggregate(t=Sum('quantite'))['t'] or ZERO

    def soldee(self):
        return self.reste() <= 0
    soldee.short_description = 'Soldée'
    soldee.boolean = True

    class Meta:
        verbose_name = 'Facture export'
        verbose_name_plural = 'Factures export'
        ordering = ['-date', '-id']
