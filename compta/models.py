"""Module 8 — Comptabilité et finance : factures fournisseurs, règlements, trésorerie, arrêtés."""
import calendar
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

from core.models import (ZERO, CentreCout, CertifiableFNE, Compte, CompteTresorerie, Document, MouvementTresorerie, Tiers,
                         arrondi, code_devise_societe, en_devise_societe, est_locale, param, valider_devise)

CENT = Decimal('0.01')
FOURNISSEURS = {'type__in': ('FRAIS_GENERAUX', 'TRANSITAIRE')}


# ---------------------------------------------------------------- Facture fournisseur sur réception

class FactureFournisseur(Document):
    SOUCHE = 'FF'
    STATUTS = [('BROUILLON', 'Brouillon'), ('EN_CONTROLE', 'En attente de contrôle (écart)'), ('VALIDEE', 'Validée — à payer'),
               ('PAYEE', 'Payée')]
    fournisseur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='factures_fournisseur',
                                    limit_choices_to=FOURNISSEURS, verbose_name='Fournisseur')
    reference = models.CharField('N° de facture du fournisseur', max_length=60)
    date = models.DateField('Date de facture')
    echeance = models.DateField('Échéance', null=True, blank=True, help_text='Vide : délai de paiement par défaut.')
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, validators=[valider_devise])
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8,
                                      default=1)
    taux_tva = models.DecimalField('Taux de TVA (%)', max_digits=5, decimal_places=2, null=True, blank=True,
                                   help_text='Vide : déterminé par la position fiscale du fournisseur (local / étranger).')
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='BROUILLON', editable=False)
    ecart_accepte = models.BooleanField('Écart accepté après contrôle', default=False, editable=False)

    class Meta:
        verbose_name = 'Facture fournisseur'
        verbose_name_plural = 'Factures fournisseurs'
        unique_together = [('fournisseur', 'reference')]
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if est_locale(self.devise):
            self.taux_change = 1                    # une facture dans la devise de la société est toujours au cours 1
        if self.taux_tva is None:
            # RG-8.3 : la position fiscale du fournisseur fixe le taux (étranger : TVA et droits via le dossier d'import).
            self.taux_tva = self.fournisseur.position().taux_tva_achats
        if not self.echeance and self.date:
            self.echeance = self.date + timedelta(days=int(param('DELAI_PAIEMENT')))
        super().save(*args, **kwargs)

    def investissement(self):
        """Porte au moins une ligne immobilisable : sa dette et son paiement relèvent de l'investissement (§ 8.4.1)."""
        return self.lignes.filter(categorie_immobilisation__isnull=False).exists()

    def total_ht(self):
        return sum((l.montant() for l in self.lignes.all()), ZERO)
    total_ht.short_description = 'Total HT (devise)'

    def tva(self):
        return (self.total_ht() * self.taux_tva / 100).quantize(CENT)
    tva.short_description = 'TVA déductible'

    def total_ttc(self):
        return self.total_ht() + self.tva()
    total_ttc.short_description = 'Total TTC (devise)'

    def ecart(self):
        return sum((l.ecart() for l in self.lignes.all()), ZERO)
    ecart.short_description = 'Écart sur réceptions (devise)'

    def regle(self):
        return self.reglements.filter(statut='VALIDE').aggregate(t=Sum('montant'))['t'] or ZERO
    regle.short_description = 'Déjà réglé (devise)'

    def reste(self):
        return self.total_ttc() - self.regle()
    reste.short_description = 'Reste à payer (devise)'


class LigneFacture(models.Model):
    """Ligne rapprochée d'une réception (module 2), d'une réception de frais logistiques (module 5), ou libre."""
    facture = models.ForeignKey(FactureFournisseur, on_delete=models.CASCADE, related_name='lignes')
    ligne_reception = models.ForeignKey('achats.LigneReception', null=True, blank=True, on_delete=models.PROTECT,
                                        related_name='factures', editable=False)
    charge = models.ForeignKey('ventes.ChargeLogistique', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='factures', editable=False)
    libelle = models.CharField('Désignation', max_length=200)
    compte = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Compte de charge',
                               help_text='Lignes libres uniquement (hors réception).')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Centre de coûts')
    quantite = models.DecimalField('Quantité facturée', max_digits=12, decimal_places=2, default=1)
    prix_unitaire = models.DecimalField('Prix unitaire facturé', max_digits=16, decimal_places=2)
    quantite_attendue = models.DecimalField('Reçu à facturer', max_digits=12, decimal_places=2, null=True, editable=False)
    prix_attendu = models.DecimalField('Prix commandé', max_digits=16, decimal_places=2, null=True, editable=False)
    contrat_maintenance = models.ForeignKey('maintenance.ContratMaintenance', null=True, blank=True, on_delete=models.PROTECT,
                                            related_name='lignes_facture', editable=False, verbose_name='Forfait de maintenance')
    periode = models.DateField('Période facturée', null=True, blank=True, editable=False)
    zone = models.ForeignKey('core.ZoneCollecte', null=True, blank=True, on_delete=models.PROTECT, related_name='+', editable=False,
                             verbose_name='Zone de collecte')
    categorie_immobilisation = models.ForeignKey(
        'immobilisations.CategorieImmobilisation', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        limit_choices_to={'actif': True}, verbose_name='Immobilisable — catégorie',
        help_text='Marque la ligne comme immobilisable : elle entre à l\'actif et crée sa fiche à la validation.')
    immobilisation = models.ForeignKey('immobilisations.Immobilisation', null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='lignes_facture', verbose_name='Rattacher à l\'immobilisation',
                                       help_text='Vide : une fiche est créée à la validation.')
    valeur_immobilisee = models.DecimalField('Valeur portée à la fiche', max_digits=18, decimal_places=2, null=True,
                                             blank=True, editable=False)

    class Meta:
        ordering = ['id']

    def controler_immobilisable(self):
        """Une ligne immobilisable est une ligne libre, ou la réception d'un investissement déjà portée à l'actif — et
        celle-ci doit porter sa catégorie, sans quoi le bien resterait à l'actif sans fiche. Rattachée à une fiche
        (§ 5.3.5), elle en a la catégorie, et la fiche n'est ni cédée ni au rebut."""
        if not self.categorie_immobilisation_id:
            if self.immobilisation_id:
                raise ValidationError({'categorie_immobilisation': (
                    f'« {self.libelle} » est rattachée à {self.immobilisation.numero} : indiquez sa catégorie '
                    f'd\'immobilisations, celle de la fiche (« {self.immobilisation.categorie} »).')})
            if self.ligne_reception_id and self.ligne_reception.immobilisable():
                raise ValidationError({'categorie_immobilisation': (
                    f'« {self.libelle} » a été reçu à l\'actif, au compte {self.ligne_reception.compte_debit.numero} : '
                    'indiquez sa catégorie d\'immobilisations.')})
            return
        if self.charge_id:
            raise ValidationError({'categorie_immobilisation': 'Des frais logistiques ne s\'immobilisent pas.'})
        if self.ligne_reception_id and not self.ligne_reception.immobilisable():
            raise ValidationError({'categorie_immobilisation': (
                f'« {self.libelle} » a été reçu en charge ou en stock, pas à l\'actif : pour l\'immobiliser, rattachez la '
                'commande à un bon à budgétiser (CAPEX) avant sa réception, ou saisissez l\'acquisition en ligne libre.')})
        immo = self.immobilisation
        if immo is None:
            return
        if immo.statut in ('CEDEE', 'REBUT'):
            raise ValidationError({'immobilisation': f'{immo.numero} est {immo.get_statut_display().lower()} : une facture ne '
                                                     's\'y rattache plus.'})
        if immo.categorie_id != self.categorie_immobilisation_id:
            raise ValidationError({'immobilisation': (
                f'{immo.numero} est de la catégorie « {immo.categorie} », la ligne de la catégorie '
                f'« {self.categorie_immobilisation} » : rattachez-la à une fiche de sa catégorie, ou changez sa catégorie.')})
        # En service, un complément s'amortit sur le reste du plan, dont la date de fin ne bouge pas (§ 5.3.1) : il faut
        # qu'il en reste. Les unités d'œuvre n'ont pas de plan : les relevés suivants amortiront le complément.
        mois = self.facture.date.replace(day=1)
        if immo.statut == 'EN_SERVICE' and immo.methode != 'UNITES' \
                and not immo.echeances.filter(statut='PREVUE', date__gte=mois).exists():
            fin = immo.fin_amortissement()
            raise ValidationError({'immobilisation': (
                f'{immo.numero} n\'a plus de dotation à courir à partir du {mois:%d/%m/%Y}'
                + (f' (fin d\'amortissement le {fin:%d/%m/%Y})' if fin else '') + ' : un complément de valeur ne s\'y '
                'amortirait plus. Laissez la ligne sans rattachement : elle créera sa propre fiche.')})

    def clean(self):
        if not (self.ligne_reception_id or self.charge_id or self.compte_id or self.categorie_immobilisation_id):
            raise ValidationError('Une ligne libre exige un compte de charge, ou une catégorie d\'immobilisations.')
        self.controler_immobilisable()

    def origine(self):
        if self.ligne_reception_id:
            r = self.ligne_reception.reception
            return f'{r.commande.numero} / {r.numero}'
        if self.contrat_maintenance_id:
            return f'Forfait {self.contrat_maintenance.numero} — {self.periode:%m/%Y}'
        return self.charge.numero if self.charge_id else 'Ligne libre'
    origine.short_description = 'Commande / réception'

    def montant(self):
        return (self.quantite * self.prix_unitaire).quantize(CENT)
    montant.short_description = 'Montant HT'

    def attendu(self):
        """Montant attendu d'après la commande et la réception (quantité plafonnée au reçu)."""
        if self.quantite_attendue is None:
            return self.montant()
        return (min(self.quantite, self.quantite_attendue) * self.prix_attendu).quantize(CENT)
    attendu.short_description = 'Attendu (commande × reçu)'

    def ecart(self):
        return self.montant() - self.attendu()
    ecart.short_description = 'Écart'

    def hors_tolerance(self):
        if self.quantite_attendue is None:
            return False
        if self.quantite > self.quantite_attendue:
            return True
        return abs(self.ecart()) > abs(self.attendu()) * param('TOLERANCE_FACTURE') / 100
    hors_tolerance.short_description = 'Hors tolérance'
    hors_tolerance.boolean = True


# ---------------------------------------------------------------- Facture client (ventes locales)

class FactureClient(Document, CertifiableFNE):
    """Facture de vente locale dans la devise de la société : colis vendus depuis le stock et lignes libres, avec TVA
    collectée."""
    SOUCHE = 'FC'
    STATUTS = [('BROUILLON', 'Brouillon'), ('VALIDEE', 'Validée — à encaisser'), ('SOLDEE', 'Encaissée')]
    taux_change = Decimal(1)                         # même interface que les factures en devise, pour les règlements

    @property
    def devise(self):
        return code_devise_societe()
    client = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='factures_client',
                               limit_choices_to={'type': 'CLIENT'}, verbose_name='Client')
    date = models.DateField('Date de facture')
    echeance = models.DateField('Échéance', null=True, blank=True, help_text='Vide : délai de paiement par défaut.')
    objet = models.CharField('Objet', max_length=150, blank=True)
    sortie_immobilisation = models.OneToOneField('immobilisations.SortieImmobilisation', null=True, blank=True,
                                                 on_delete=models.PROTECT, related_name='facture_client', editable=False,
                                                 verbose_name='Cession d\'immobilisation')
    taux_tva = models.DecimalField('Taux de TVA (%)', max_digits=5, decimal_places=2, null=True, blank=True,
                                   help_text='Vide : déterminé par la position fiscale du client.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Facture client'
        verbose_name_plural = 'Factures clients (ventes locales)'
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if self.taux_tva is None:
            self.taux_tva = self.client.position().taux_tva_ventes      # RG-8.3 : position fiscale du client
        if not self.echeance and self.date:
            self.echeance = self.date + timedelta(days=int(param('DELAI_PAIEMENT')))
        super().save(*args, **kwargs)

    def total_ht(self):
        return sum((l.montant() for l in self.lignes.all()), ZERO)
    total_ht.short_description = 'Total HT'

    def tva(self):
        return (self.total_ht() * self.taux_tva / 100).quantize(CENT)
    tva.short_description = 'TVA collectée'

    def total_ttc(self):
        return self.total_ht() + self.tva()
    total_ttc.short_description = 'Total TTC'

    def poids(self):
        return self.lignes.filter(colis__isnull=False).aggregate(t=Sum('quantite'))['t'] or ZERO
    poids.short_description = 'Poids de caoutchouc (kg)'

    def encaisse(self):
        return self.reglements.filter(statut='VALIDE').aggregate(t=Sum('montant'))['t'] or ZERO
    encaisse.short_description = 'Encaissé'

    def credite(self):
        return credits_imputes(self)
    credite.short_description = 'Avoirs imputés'

    def reste(self):
        return self.total_ttc() - self.encaisse() - self.credite()
    reste.short_description = 'Reste à encaisser'

    def quantite_reprise(self, ligne):
        """Quantité déjà reprise par des avoirs validés sur une ligne de la facture."""
        return LigneAvoir.objects.filter(ligne_facture=ligne, avoir__statut__in=('VALIDE', 'SOLDE')) \
            .aggregate(t=Sum('quantite'))['t'] or ZERO


class LigneFactureClient(models.Model):
    """Un colis vendu au poids, ou une ligne libre sur un compte de produit."""
    facture = models.ForeignKey(FactureClient, on_delete=models.CASCADE, related_name='lignes')
    colis = models.ForeignKey('production.Colis', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='ventes_locales', editable=False, verbose_name='Colis')
    libelle = models.CharField('Désignation', max_length=200)
    compte = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Compte de produit',
                               help_text='Obligatoire pour une ligne libre. Vide pour un colis : compte de la règle '
                                         '« Facture client — vente locale ».')
    quantite = models.DecimalField('Quantité', max_digits=12, decimal_places=2, default=1,
                                   help_text='En kilogrammes pour un colis (son poids net, non modifiable).')
    prix_unitaire = models.DecimalField('Prix unitaire HT', max_digits=16, decimal_places=2)
    retourne = models.BooleanField('Colis retourné (avoir)', default=False, editable=False)

    class Meta:
        ordering = ['id']
        # Un colis n'est vendu qu'une fois, sauf s'il a été retourné par un avoir : il peut alors être revendu.
        constraints = [models.UniqueConstraint(fields=['colis'], condition=models.Q(colis__isnull=False, retourne=False),
                                               name='colis_vendu_une_seule_fois')]

    def clean(self):
        if self.colis_id:
            self.quantite = self.colis.poids                  # un colis se vend entier
        elif not self.compte_id:
            raise ValidationError('Une ligne libre doit désigner son compte de produit.')
        if self.quantite is not None and self.quantite <= 0:
            raise ValidationError('La quantité doit être positive.')

    def montant(self):
        return (self.quantite * self.prix_unitaire).quantize(CENT)
    montant.short_description = 'Montant HT'


# ---------------------------------------------------------------- Règlements et encaissements

class Reglement(Document):
    SOUCHE = 'RGL'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Validé')]
    facture_fournisseur = models.ForeignKey(FactureFournisseur, null=True, blank=True, on_delete=models.PROTECT,
                                            related_name='reglements', limit_choices_to={'statut': 'VALIDEE'},
                                            verbose_name='Facture fournisseur réglée')
    facture_vente = models.ForeignKey('ventes.FactureVente', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='reglements', verbose_name='Facture export encaissée')
    facture_client = models.ForeignKey(FactureClient, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='reglements', limit_choices_to={'statut': 'VALIDEE'},
                                       verbose_name='Facture client locale encaissée')
    avoir = models.ForeignKey('Avoir', null=True, blank=True, on_delete=models.PROTECT, related_name='reglements',
                              limit_choices_to={'statut': 'VALIDE'}, verbose_name='Avoir remboursé au client')
    date = models.DateField('Date')
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, verbose_name='Compte de trésorerie')
    mode = models.CharField('Moyen de paiement', max_length=10, choices=Tiers.MODES, default='VIREMENT')
    montant = models.DecimalField('Montant (devise de la facture)', max_digits=16, decimal_places=2)
    taux_change = models.DecimalField('Cours du jour (devise de la société pour 1 unité)', max_digits=18, decimal_places=8,
                                      default=1)
    reference = models.CharField('Référence de paiement', max_length=40, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    ecart_change = models.DecimalField('Écart de change (devise de la société)', max_digits=16, decimal_places=2, default=ZERO,
                                       editable=False)

    class Meta:
        verbose_name = 'Règlement / encaissement'
        verbose_name_plural = 'Règlements et encaissements'
        ordering = ['-date', '-id']

    def clean(self):
        if sum(map(bool, (self.facture_fournisseur_id, self.facture_vente_id, self.facture_client_id, self.avoir_id))) != 1:
            raise ValidationError('Rattachez le règlement à une seule pièce : facture fournisseur, export ou client locale, '
                                  'ou avoir à rembourser.')
        if self.montant is not None and self.montant <= 0:
            raise ValidationError('Le montant doit être positif.')

    @property
    def facture(self):
        return self.facture_fournisseur or self.facture_vente or self.facture_client or self.avoir

    def sens(self):
        return 'Décaissement' if self.facture_fournisseur_id or self.avoir_id else 'Encaissement'
    sens.short_description = 'Sens'

    def tiers(self):
        return self.facture_fournisseur.fournisseur if self.facture_fournisseur_id else self.facture.client
    tiers.short_description = 'Tiers'

    def devise(self):
        return self.facture.devise
    devise.short_description = 'Devise'


# ---------------------------------------------------------------- Rapprochement bancaire

class ReleveBancaire(models.Model):
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='releves',
                                          verbose_name='Compte de trésorerie')
    date_import = models.DateTimeField('Importé le', auto_now_add=True)
    fichier = models.CharField('Fichier', max_length=150)

    class Meta:
        verbose_name = 'Relevé bancaire'
        verbose_name_plural = 'Relevés bancaires'
        ordering = ['-id']

    def __str__(self):
        return f'Relevé {self.compte_tresorerie.code} du {self.date_import:%d/%m/%Y}'

    def nb_lignes(self):
        return self.lignes.count()
    nb_lignes.short_description = 'Lignes'

    def en_suspens(self):
        return self.lignes.filter(mouvement__isnull=True).count()
    en_suspens.short_description = 'En suspens'


class LigneReleve(models.Model):
    releve = models.ForeignKey(ReleveBancaire, on_delete=models.CASCADE, related_name='lignes')
    date = models.DateField('Date de valeur')
    libelle = models.CharField('Libellé', max_length=200)
    reference = models.CharField('Référence', max_length=60, blank=True)
    montant = models.DecimalField('Montant', max_digits=18, decimal_places=2)
    mouvement = models.OneToOneField(MouvementTresorerie, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='ligne_releve', verbose_name='Mouvement rapproché')
    manuel = models.BooleanField('Rapprochement manuel', default=False)

    class Meta:
        ordering = ['date', 'id']


# ---------------------------------------------------------------- Planning de trésorerie

class EcheanceTresorerie(models.Model):
    """Échéance saisie pour le planning : investissements, emprunts, crédits spots, impôts, autres flux."""
    RUBRIQUES = [('CHARGES', 'Charges'), ('PRODUITS', 'Produits'), ('INVESTISSEMENT', 'Investissement'),
                 ('EMPRUNTS', 'Remboursements emprunts'), ('SPOTS', 'Remboursements spots'), ('IMPOTS', 'Impôts et taxes')]
    rubrique = models.CharField('Rubrique', max_length=15, choices=RUBRIQUES)
    nature = models.CharField('Nature', max_length=100)
    date = models.DateField('Échéance')
    montant = models.DecimalField('Montant (devise de la société)', max_digits=18, decimal_places=2,
                                  help_text='Toujours positif : le sens découle de la rubrique.')
    realisee = models.BooleanField('Réalisée (ne plus projeter)', default=False)

    class Meta:
        verbose_name = 'Échéance de trésorerie'
        verbose_name_plural = 'Échéances de trésorerie (saisies)'
        ordering = ['date']

    def __str__(self):
        return f'{self.nature} — {self.date:%d/%m/%Y}'


# ---------------------------------------------------------------- Arrêtés et provisions

def _mois_entre(debut, fin):
    """Nombre de mois couverts, du mois de début au mois de fin inclus."""
    return (fin.year - debut.year) * 12 + fin.month - debut.month + 1


class Regularisation(Document):
    SOUCHE = 'REG'
    TYPES = [('CCA', 'Charge constatée d\'avance'), ('PCA', 'Produit constaté d\'avance'),
             ('CAP', 'Charge à payer'), ('PAR', 'Produit à recevoir')]
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Comptabilisée et extournée')]
    type = models.CharField('Type', max_length=3, choices=TYPES)
    date = models.DateField('Date de clôture')
    libelle = models.CharField('Libellé', max_length=150)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, verbose_name='Compte de charge ou de produit')
    tiers = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Tiers')
    montant = models.DecimalField('Montant à régulariser', max_digits=16, decimal_places=2, null=True, blank=True,
                                  help_text='Vide : calculé au prorata de la période couverte restant à courir.')
    montant_total = models.DecimalField('Montant total de la pièce', max_digits=16, decimal_places=2, null=True, blank=True)
    periode_debut = models.DateField('Période couverte — du', null=True, blank=True)
    periode_fin = models.DateField('Période couverte — au', null=True, blank=True)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Centre de coûts',
                                    help_text='Imputation analytique. Vide : activité par défaut du compte.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Régularisation d\'arrêté'
        verbose_name_plural = 'Régularisations d\'arrêté (CCA, PCA, CAP, PAR)'
        ordering = ['-date', '-id']

    def clean(self):
        if self.montant is None:
            if not (self.montant_total and self.periode_debut and self.periode_fin):
                raise ValidationError('Saisissez le montant, ou bien le montant total et la période couverte.')
            if not self.periode_debut <= self.date < self.periode_fin:
                raise ValidationError('La date de clôture doit être comprise dans la période couverte.')

    def save(self, *args, **kwargs):
        if self.montant is None and self.montant_total and self.periode_debut and self.periode_fin:
            total = _mois_entre(self.periode_debut, self.periode_fin)
            restants = _mois_entre(self.date, self.periode_fin) - 1
            self.montant = arrondi(self.montant_total * restants / total)
        super().save(*args, **kwargs)

    def date_extourne(self):
        return self.date + timedelta(days=1)
    date_extourne.short_description = 'Extourne le'


class PlanPeriodique(models.Model):
    """Abonnement d'une charge récurrente (§ 8.7.3) ou étalement d'une charge à répartir (§ 8.7.4)."""
    TYPES = [('ABONNEMENT', 'Abonnement de charge'), ('ETALEMENT', 'Charge à répartir')]
    type = models.CharField('Type', max_length=10, choices=TYPES)
    libelle = models.CharField('Libellé', max_length=150)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, verbose_name='Compte de charge',
                               help_text='Abonnement : la charge abonnée. Étalement : la dotation aux charges à répartir.')
    montant_total = models.DecimalField('Montant total', max_digits=16, decimal_places=2)
    nb_periodes = models.PositiveSmallIntegerField('Nombre de mois', default=12)
    date_debut = models.DateField('Premier mois')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Centre de coûts',
                                    help_text='Imputation analytique. Vide : activité par défaut du compte.')
    solde = models.BooleanField('Soldé', default=False, editable=False)

    class Meta:
        verbose_name = 'Abonnement / charge à répartir'
        verbose_name_plural = 'Abonnements et charges à répartir'
        ordering = ['-date_debut', '-id']

    def __str__(self):
        return self.libelle

    def quote_part(self):
        return arrondi(self.montant_total / self.nb_periodes)
    quote_part.short_description = 'Quote-part mensuelle'

    def cumul(self):
        return self.echeances.aggregate(t=Sum('montant'))['t'] or ZERO
    cumul.short_description = 'Cumul comptabilisé'

    def reste(self):
        return self.montant_total - self.cumul()
    reste.short_description = 'Reste à comptabiliser'


class EcheancePlan(models.Model):
    plan = models.ForeignKey(PlanPeriodique, on_delete=models.CASCADE, related_name='echeances')
    mois = models.DateField('Mois')
    montant = models.DecimalField('Montant', max_digits=16, decimal_places=2)

    class Meta:
        unique_together = [('plan', 'mois')]
        ordering = ['mois']


class Provision(Document):
    SOUCHE = 'PRV'
    TYPES = [('RISQUES', 'Provision pour risques et charges'), ('STOCKS', 'Dépréciation des stocks'),
             ('CREANCES', 'Dépréciation des créances clients')]
    STATUTS = [('BROUILLON', 'À valider'), ('DOTEE', 'Dotée'), ('REPRISE', 'Reprise en totalité')]
    type = models.CharField('Type', max_length=8, choices=TYPES)
    date = models.DateField('Date de clôture')
    libelle = models.CharField('Objet', max_length=150)
    tiers = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Tiers concerné')
    montant = models.DecimalField('Montant doté', max_digits=16, decimal_places=2)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, verbose_name='Centre de coûts',
                                    help_text='Imputation analytique. Vide : activité par défaut du compte.')
    repris = models.DecimalField('Montant repris', max_digits=16, decimal_places=2, default=ZERO, editable=False)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Provision'
        verbose_name_plural = 'Provisions'
        ordering = ['-date', '-id']

    def solde(self):
        return self.montant - self.repris if self.statut != 'BROUILLON' else ZERO
    solde.short_description = 'Provision restante'


def fin_de_mois(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


# ---------------------------------------------------------------- Factures d'avoir (ventes locales et export)

def credits_imputes(facture):
    """Avoirs validés imputés sur une facture de vente : celui qui la corrige et ceux imputés depuis une autre facture."""
    champ = 'facture_client' if facture._meta.label_lower == 'compta.factureclient' else 'facture_vente'
    propres = Avoir.objects.filter(**{champ: facture}, statut__in=('VALIDE', 'SOLDE')).aggregate(t=Sum('montant_impute'))['t']
    autres = ImputationAvoir.objects.filter(**{champ: facture}).aggregate(t=Sum('montant'))['t']
    return (propres or ZERO) + (autres or ZERO)


class Avoir(Document, CertifiableFNE):
    """Facture d'avoir sur une facture de vente validée, locale ou export.

    Elle reprend des quantités des lignes de la facture, au prix et au taux de TVA de celle-ci : c'est ainsi que la
    plateforme FNE certifie les avoirs. Validée, elle crédite le client et s'impute sur la facture d'origine ; ce qui
    dépasse le reste à encaisser de celle-ci est remboursé ou imputé sur une autre facture du client.
    """
    SOUCHE = 'AV'
    NATURES = [('RETOUR', 'Retour de marchandise'), ('REFACTION', 'Réclamation sur le poids ou la qualité'),
               ('ANNULATION', 'Annulation de la facture')]
    STATUTS = [('BROUILLON', 'Brouillon'), ('VALIDE', 'Validé — crédit du client à rembourser ou imputer'),
               ('SOLDE', 'Soldé')]
    facture_client = models.ForeignKey(FactureClient, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='avoirs', editable=False, verbose_name='Facture locale corrigée')
    facture_vente = models.ForeignKey('ventes.FactureVente', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='avoirs', editable=False, verbose_name='Facture export corrigée')
    client = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='avoirs', editable=False, verbose_name='Client')
    date = models.DateField('Date de l\'avoir')
    nature = models.CharField('Nature', max_length=10, choices=NATURES)
    motif = models.TextField('Motif')
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, editable=False)
    taux_change = models.DecimalField('Cours de la facture', max_digits=18, decimal_places=8, default=1, editable=False)
    taux_tva = models.DecimalField('Taux de TVA (%)', max_digits=5, decimal_places=2, default=ZERO, editable=False)
    montant_impute = models.DecimalField('Imputé sur la facture d\'origine', max_digits=16, decimal_places=2, default=ZERO,
                                         editable=False)
    refacture = models.BooleanField('Nouvelle facture préparée', default=False, editable=False)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Facture d\'avoir'
        verbose_name_plural = 'Factures d\'avoir'
        ordering = ['-date', '-id']

    def facture_origine(self):
        return self.facture_client or self.facture_vente
    facture_origine.short_description = 'Facture corrigée'

    def total_ht(self):
        return sum((l.montant() for l in self.lignes.all()), ZERO)
    total_ht.short_description = 'Total HT'

    def tva(self):
        return (self.total_ht() * self.taux_tva / 100).quantize(CENT)
    tva.short_description = 'TVA'

    def total_ttc(self):
        return self.total_ht() + self.tva()
    total_ttc.short_description = 'Total TTC'

    def montant_fcfa(self):
        return en_devise_societe(self.total_ttc(), self.taux_change)
    montant_fcfa.short_description = 'Contre-valeur (devise de la société)'

    def rembourse(self):
        return self.reglements.filter(statut='VALIDE').aggregate(t=Sum('montant'))['t'] or ZERO
    rembourse.short_description = 'Remboursé'

    def impute_ailleurs(self):
        return self.imputations.aggregate(t=Sum('montant'))['t'] or ZERO
    impute_ailleurs.short_description = 'Imputé sur d\'autres factures'

    def disponible(self):
        """Crédit du client encore à rembourser ou à imputer."""
        if self.statut == 'BROUILLON':
            return ZERO
        return self.total_ttc() - self.montant_impute - self.rembourse() - self.impute_ailleurs()
    disponible.short_description = 'Reste à rembourser ou imputer'

    def reste(self):                    # interface des pièces réglées : ce qu'il reste à rembourser
        return self.disponible()

    def quantites_fne(self):
        """(clé de l'article certifié de la facture d'origine, quantité reprise) pour la plateforme FNE."""
        return [(str(l.ligne_facture_id) if l.ligne_facture_id else 'vente', l.quantite)
                for l in self.lignes.order_by('id') if l.quantite > 0]


class LigneAvoir(models.Model):
    """Quantité reprise sur une ligne de la facture d'origine (ou sur la facture export), à son prix."""
    avoir = models.ForeignKey(Avoir, on_delete=models.CASCADE, related_name='lignes')
    ligne_facture = models.ForeignKey(LigneFactureClient, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='avoirs', editable=False, verbose_name='Ligne de la facture')
    libelle = models.CharField('Désignation', max_length=200, editable=False)
    quantite = models.DecimalField('Quantité reprise', max_digits=14, decimal_places=2)
    prix_unitaire = models.DecimalField('Prix unitaire HT', max_digits=18, decimal_places=6, editable=False)

    class Meta:
        ordering = ['id']

    def clean(self):
        if self.quantite is not None and self.quantite < 0:
            raise ValidationError('La quantité reprise ne peut pas être négative.')

    def montant(self):
        return (self.quantite * self.prix_unitaire).quantize(CENT)
    montant.short_description = 'Montant HT'


class ImputationAvoir(models.Model):
    """Crédit d'un avoir déduit d'une autre facture du client (compensation)."""
    avoir = models.ForeignKey(Avoir, on_delete=models.PROTECT, related_name='imputations')
    facture_client = models.ForeignKey(FactureClient, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    facture_vente = models.ForeignKey('ventes.FactureVente', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    date = models.DateField('Date')
    montant = models.DecimalField('Montant (devise)', max_digits=16, decimal_places=2)
    ecart_change = models.DecimalField('Écart de change (devise de la société)', max_digits=16, decimal_places=2, default=ZERO)

    class Meta:
        verbose_name = 'Imputation d\'avoir'
        ordering = ['id']

    def facture(self):
        return self.facture_client or self.facture_vente
