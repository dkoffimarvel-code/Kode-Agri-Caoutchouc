"""Module 1 — Planteurs et coopératives : pesées, avances, primes, décomptes, paiements."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

from core.models import ZERO, CertifiableFNE, Document, Tiers, Usine, stock

APPORTEURS = {'type__in': Tiers.APPORTEURS}


class PrixApromac(models.Model):
    mois = models.DateField('Mois (1er jour)', unique=True)
    prix_usine = models.DecimalField('Prix usine (FCFA/kg)', max_digits=10, decimal_places=2)
    prix_bord_champ = models.DecimalField('Prix bord champ (FCFA/kg)', max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = 'Prix Apromac mensuel'
        verbose_name_plural = 'Prix Apromac mensuels'
        ordering = ['-mois']

    def __str__(self):
        return f'{self.mois:%m/%Y}'

    def clean(self):
        if self.mois:
            self.mois = self.mois.replace(day=1)


class TypeAvance(models.Model):
    NATURES = [('NUMERAIRE', 'Numéraire (préfinancement)'), ('NATURE', 'En nature (intrants)'),
               ('PONCTUELLE', 'Ponctuelle / dépannage')]
    MODES = [('TOTAL', 'Récupération à 100 %'), ('TAUX', 'Taux fixe par livraison'),
             ('ECHEANCIER', 'Échéancier (montant fixe par décompte)')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    nature = models.CharField('Nature', max_length=10, choices=NATURES)
    mode_recuperation = models.CharField('Règle de récupération', max_length=10, choices=MODES, default='TAUX')
    taux = models.DecimalField('Taux (%)', max_digits=5, decimal_places=2, default=Decimal('30'))
    montant_echeance = models.DecimalField('Montant par échéance', max_digits=14, decimal_places=2, default=ZERO)
    plafond = models.DecimalField('Plafond de récupération par décompte', max_digits=14, decimal_places=2,
                                  null=True, blank=True)
    prioritaire = models.BooleanField('Récupération prioritaire', default=False)

    class Meta:
        verbose_name = 'Type d\'avance'
        verbose_name_plural = 'Types d\'avance'
        ordering = ['code']

    def __str__(self):
        return self.libelle


class Avance(Document):
    SOUCHE = 'AVA'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'En attente d\'approbation'), ('APPROUVEE', 'Approuvée'),
               ('REFUSEE', 'Refusée'), ('SOLDEE', 'Soldée')]
    tiers = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='avances', limit_choices_to=APPORTEURS,
                              verbose_name='Planteur / coopérative')
    type = models.ForeignKey(TypeAvance, on_delete=models.PROTECT, verbose_name='Type d\'avance')
    date = models.DateField('Date d\'octroi')
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)
    motif = models.CharField('Motif / désignation', max_length=200, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        ordering = ['-date', '-id']

    def recupere(self):
        return self.recuperations.aggregate(t=Sum('montant'))['t'] or ZERO
    recupere.short_description = 'Déjà récupéré'

    def solde(self):
        return self.montant - self.recupere() if self.statut in ('APPROUVEE', 'SOLDEE') else ZERO
    solde.short_description = 'Solde restant dû'

    def a_recuperer(self, base):
        """Montant à prélever sur un décompte dont les livraisons valent `base`."""
        t = self.type
        m = {'TOTAL': base, 'TAUX': base * t.taux / 100, 'ECHEANCIER': t.montant_echeance}[t.mode_recuperation]
        if t.plafond is not None:
            m = min(m, t.plafond)
        return max(min(m, self.solde()), ZERO).quantize(Decimal('1'))


class TypePrime(models.Model):
    FORMES = [('KG', 'Prime au kilogramme'), ('MENSUELLE', 'Prime mensuelle (palier de tonnage)'),
              ('VOLUME', 'Prime de fidélité / volume'), ('QUALITE', 'Prime de qualité')]
    ELIGIBILITES = [('TOUS', 'Tous les planteurs et coopératives'), ('PLANTEUR', 'Planteurs'),
                    ('COOPERATIVE', 'Coopératives'), ('TIERS', 'Un fournisseur désigné')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    forme = models.CharField('Forme', max_length=10, choices=FORMES)
    montant_kg = models.DecimalField('Montant par kg', max_digits=8, decimal_places=2, default=ZERO,
                                     help_text='Prime au kg : appliquée ticket par ticket.')
    seuil_kg = models.DecimalField('Seuil de tonnage du mois (kg)', max_digits=12, decimal_places=2, default=ZERO,
                                   help_text='Primes de période : cumul mensuel minimal pour y avoir droit.')
    montant_forfait = models.DecimalField('Montant forfaitaire', max_digits=14, decimal_places=2, default=ZERO)
    date_debut = models.DateField('Début d\'application')
    date_fin = models.DateField('Fin d\'application', null=True, blank=True)
    eligibilite = models.CharField('Éligibilité', max_length=12, choices=ELIGIBILITES, default='TOUS')
    tiers = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, limit_choices_to=APPORTEURS,
                              verbose_name='Fournisseur désigné')
    active = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Type de prime'
        verbose_name_plural = 'Types de prime'
        ordering = ['code']

    def __str__(self):
        return self.libelle

    def clean(self):
        if self.eligibilite == 'TIERS' and not self.tiers:
            raise ValidationError('Désignez le fournisseur éligible.')

    def concerne(self, tiers, d):
        if not self.active or d < self.date_debut or (self.date_fin and d > self.date_fin):
            return False
        return {'TOUS': True, 'TIERS': self.tiers_id == tiers.id}.get(self.eligibilite, self.eligibilite == tiers.type)


class NatureRetenue(models.Model):
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    taux = models.DecimalField('Taux sur les livraisons (%)', max_digits=5, decimal_places=2, default=ZERO)
    forfait = models.DecimalField('Forfait par décompte', max_digits=12, decimal_places=2, default=ZERO)
    cooperatives_seulement = models.BooleanField('Coopératives uniquement', default=True)
    active = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Nature de retenue'
        verbose_name_plural = 'Natures de retenue'

    def __str__(self):
        return self.libelle


class LotFDT(models.Model):
    """Lot de fond de tasse : attribué par le pont-bascule, jamais créé à la main (RG-1.5)."""
    numero = models.CharField('N° de lot', max_length=40, unique=True)
    date = models.DateField('Date d\'ouverture')
    usine = models.ForeignKey(Usine, null=True, on_delete=models.PROTECT, verbose_name='Usine')

    class Meta:
        verbose_name = 'Lot de fond de tasse'
        verbose_name_plural = 'Lots de fond de tasse'
        ordering = ['-date', '-id']

    def __str__(self):
        return self.numero

    def poids_livre(self):
        return self.tickets.aggregate(t=Sum('poids_net'))['t'] or ZERO
    poids_livre.short_description = 'Poids humide livré (kg)'

    def stock_kg(self):
        return stock(lot=self, entrepot__type='FDT')[0]
    stock_kg.short_description = 'Stock (kg)'

    def cout_moyen(self):
        q, v = stock(lot=self, entrepot__type='FDT', quantite__gte=0)
        return v / q if q else ZERO

    def eudr(self):
        """RG-1.12 : ET logique sur toutes les livraisons du lot."""
        tickets = list(self.tickets.all())
        return bool(tickets) and all(t.eudr() for t in tickets)
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def drc_estime(self):
        essais = [e.drc() for e in self.essais_drc.all()]
        return sum(essais) / len(essais) if essais else None
    drc_estime.short_description = 'DRC estimé (%)'

    def fournisseurs(self):
        return Tiers.objects.filter(tickets__lot=self).distinct()


class TicketPesee(models.Model):
    STATUTS = [('IMPORTE', 'Importé'), ('CONTROLE', 'Contrôlé'), ('VALIDE', 'Validé'),
               ('RECEPTIONNE', 'Réceptionné'), ('FACTURE', 'Facturé'), ('PAYE', 'Payé')]
    LIEUX = [('USINE', 'Pont de l\'usine'), ('BORD_CHAMP', 'Pont de proximité (bord champ)')]
    numero = models.CharField('N° ticket', max_length=40, unique=True)
    code_pesee = models.CharField('Code pesée', max_length=40, blank=True)
    date = models.DateField('Date de pesée')
    heure_p1 = models.CharField('Heure P1', max_length=10, blank=True)
    heure_p2 = models.CharField('Heure P2', max_length=10, blank=True)
    immatriculation = models.CharField('Immatriculation', max_length=30, blank=True)
    tiers = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='tickets', verbose_name='Fournisseur')
    lot = models.ForeignKey(LotFDT, on_delete=models.PROTECT, related_name='tickets', verbose_name='Lot')
    parcelle = models.ForeignKey('core.Parcelle', null=True, blank=True, on_delete=models.SET_NULL,
                                 verbose_name='Parcelle d\'origine')
    poids1 = models.DecimalField('Poids 1 (kg)', max_digits=12, decimal_places=2, default=ZERO)
    poids2 = models.DecimalField('Poids 2 (kg)', max_digits=12, decimal_places=2, default=ZERO)
    poids_brut = models.DecimalField('Poids brut (kg)', max_digits=12, decimal_places=2, default=ZERO)
    poids_net = models.DecimalField('Poids net humide (kg)', max_digits=12, decimal_places=2)
    lieu_livraison = models.CharField('Lieu de livraison', max_length=10, choices=LIEUX, default='USINE')
    code_site = models.CharField('Code site', max_length=20, blank=True)
    provenance = models.CharField('Provenance', max_length=100, blank=True)
    peseur = models.CharField('Peseur', max_length=60, blank=True)
    observations = models.CharField('Observations', max_length=250, blank=True)
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='IMPORTE')
    import_ref = models.CharField('Import', max_length=30, blank=True)

    class Meta:
        verbose_name = 'Ticket de pesée'
        verbose_name_plural = 'Tickets de pesée'
        ordering = ['-date', '-id']

    def __str__(self):
        return self.numero

    @property
    def supprimable(self):
        return self.statut in ('IMPORTE', 'CONTROLE')

    def eudr(self):
        """Une livraison de coopérative n'est EUDR que si ses planteurs contributeurs le sont aussi."""
        if not self.tiers.eudr():
            return False
        return all(r.planteur.eudr() for r in self.repartitions.all())
    eudr.short_description = 'EUDR'
    eudr.boolean = True


class RepartitionCoop(models.Model):
    """Planteurs membres ayant contribué à une livraison de coopérative (RG-1.4)."""
    ticket = models.ForeignKey(TicketPesee, on_delete=models.CASCADE, related_name='repartitions')
    planteur = models.ForeignKey(Tiers, on_delete=models.PROTECT, limit_choices_to={'type': 'PLANTEUR'},
                                 verbose_name='Planteur membre')
    poids = models.DecimalField('Poids (kg)', max_digits=12, decimal_places=2)

    def clean(self):
        if self.ticket.tiers.type != 'COOPERATIVE':
            raise ValidationError('La répartition ne concerne que les livraisons de coopérative.')
        if self.planteur.cooperative_id != self.ticket.tiers_id:
            raise ValidationError('Ce planteur n\'est pas membre de la coopérative du ticket.')


class FactureAchatFDT(Document, CertifiableFNE):
    """Décompte de livraisons : consolide les commandes d'une période pour un fournisseur."""
    SOUCHE = 'FAF'
    STATUTS = [('VALIDEE', 'À payer'), ('EN_PAIEMENT', 'En ordre de paiement'), ('PAYEE', 'Payée')]
    tiers = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='factures_fdt', verbose_name='Fournisseur')
    date = models.DateField('Date de comptabilisation')
    periode_debut = models.DateField('Du')
    periode_fin = models.DateField('Au')
    montant_livraisons = models.DecimalField('Montant des livraisons', max_digits=16, decimal_places=2, default=ZERO)
    montant_primes = models.DecimalField('Primes acquises', max_digits=16, decimal_places=2, default=ZERO)
    montant_avances = models.DecimalField('Avances récupérées', max_digits=16, decimal_places=2, default=ZERO)
    montant_retenues = models.DecimalField('Retenues', max_digits=16, decimal_places=2, default=ZERO)
    net_a_payer = models.DecimalField('Net à payer', max_digits=16, decimal_places=2, default=ZERO)
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='VALIDEE')
    ordre = models.ForeignKey('OrdrePaiement', null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='factures', verbose_name='Ordre de paiement')

    class Meta:
        verbose_name = 'Facture d\'achat / décompte'
        verbose_name_plural = 'Factures d\'achat / décomptes'
        ordering = ['-date', '-id']

    def poids(self):
        return self.commandes.aggregate(t=Sum('poids'))['t'] or ZERO
    poids.short_description = 'Poids (kg)'


class CommandeAchatFDT(Document):
    """RG-1.6 : un ticket = une commande = une réception."""
    SOUCHE = 'CAF'
    ticket = models.OneToOneField(TicketPesee, on_delete=models.PROTECT, related_name='commande', verbose_name='Ticket')
    tiers = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='commandes_fdt', verbose_name='Fournisseur')
    date = models.DateField('Date')
    poids = models.DecimalField('Poids humide (kg)', max_digits=12, decimal_places=2)
    prix_unitaire = models.DecimalField('Prix Apromac (FCFA/kg)', max_digits=10, decimal_places=2)
    montant = models.DecimalField('Montant', max_digits=16, decimal_places=2)
    facture = models.ForeignKey(FactureAchatFDT, null=True, blank=True, on_delete=models.PROTECT,
                                related_name='commandes', verbose_name='Facture')

    class Meta:
        verbose_name = 'Commande d\'achat fond de tasse'
        verbose_name_plural = 'Commandes d\'achat fond de tasse'
        ordering = ['-date', '-id']

    def statut(self):
        return self.ticket.get_statut_display()


class ReceptionFDT(Document):
    SOUCHE = 'RCF'
    commande = models.OneToOneField(CommandeAchatFDT, on_delete=models.PROTECT, related_name='reception',
                                    verbose_name='Commande')
    date = models.DateField('Date')
    lot = models.ForeignKey(LotFDT, on_delete=models.PROTECT, related_name='receptions', verbose_name='Lot')
    poids = models.DecimalField('Poids humide (kg)', max_digits=12, decimal_places=2)
    valeur = models.DecimalField('Valeur', max_digits=16, decimal_places=2)

    class Meta:
        verbose_name = 'Réception fond de tasse'
        verbose_name_plural = 'Réceptions fond de tasse'
        ordering = ['-date', '-id']


class LignePrime(models.Model):
    facture = models.ForeignKey(FactureAchatFDT, on_delete=models.CASCADE, related_name='primes')
    type = models.ForeignKey(TypePrime, on_delete=models.PROTECT, verbose_name='Prime')
    mois = models.DateField('Mois')
    base_kg = models.DecimalField('Base (kg)', max_digits=12, decimal_places=2)
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)


class LigneRetenue(models.Model):
    facture = models.ForeignKey(FactureAchatFDT, on_delete=models.CASCADE, related_name='retenues')
    nature = models.ForeignKey(NatureRetenue, on_delete=models.PROTECT, verbose_name='Nature')
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)


class RecuperationAvance(models.Model):
    avance = models.ForeignKey(Avance, on_delete=models.PROTECT, related_name='recuperations', verbose_name='Avance')
    facture = models.ForeignKey(FactureAchatFDT, on_delete=models.CASCADE, related_name='recuperations',
                                verbose_name='Décompte')
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)

    def date(self):
        return self.facture.date


class OrdrePaiement(Document):
    SOUCHE = 'OPY'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Validé — à exécuter'), ('EXECUTE', 'Exécuté')]
    mode = models.CharField('Mode de règlement', max_length=10, choices=Tiers.MODES)
    date = models.DateField('Date')
    periode_debut = models.DateField('Du')
    periode_fin = models.DateField('Au')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON')

    class Meta:
        verbose_name = 'Ordre de paiement'
        verbose_name_plural = 'Ordres de paiement'
        ordering = ['-date', '-id']

    def total(self):
        return self.factures.aggregate(t=Sum('net_a_payer'))['t'] or ZERO
    total.short_description = 'Total à régler'

    def nb_beneficiaires(self):
        return self.factures.values('tiers').distinct().count()
    nb_beneficiaires.short_description = 'Bénéficiaires'
