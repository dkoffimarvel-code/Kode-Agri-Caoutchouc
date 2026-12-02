"""Module 2 — Achats de frais généraux et gestion de stock."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import (ZERO, Article, CentreCout, DemandeApprouvable, Document, Entrepot, Tiers, code_devise_societe,
                         en_devise_societe, est_locale, param_texte, stock, valider_devise)

FG = {'famille__isnull': False}
FOURNISSEURS = {'type__in': ('FRAIS_GENERAUX', 'TRANSITAIRE')}
CENT = Decimal('0.01')


# ---------------------------------------------------------------- Demande d'achat et appel d'offres

GENERIQUE = 'Le fournisseur générique des demandes d\'achat'


def fournisseur_generique():
    """Le fournisseur générique des demandes d'achat (paramètre FOURNISSEUR_DEMANDE_ACHAT), support du besoin."""
    code = param_texte('FOURNISSEUR_DEMANDE_ACHAT')
    return Tiers.objects.filter(code=code, type='FRAIS_GENERAUX').first() if code else None


def est_generique(tiers):
    g = fournisseur_generique()
    return tiers is not None and g is not None and tiers.pk == g.pk


class DemandeAchat(Document):
    SOUCHE = 'DA'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'En attente d\'approbation'), ('APPROUVEE', 'Approuvée — appel d\'offres'),
               ('REFUSEE', 'Refusée'), ('COMMANDEE', 'Commandée')]
    date = models.DateField('Date')
    demandeur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, editable=False,
                                  verbose_name='Demandeur')
    objet = models.CharField('Objet du besoin', max_length=200)
    fournisseur = models.ForeignKey(Tiers, null=True, on_delete=models.PROTECT, related_name='demandes_achat',
                                    limit_choices_to={'type': 'FRAIS_GENERAUX'}, verbose_name='Fournisseur de la demande',
                                    help_text='Par défaut le fournisseur générique ; l\'appel d\'offres désigne le fournisseur retenu.')
    date_besoin = models.DateField('Date de besoin', null=True, blank=True)
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Entrepôt destinataire')
    ordre_travail = models.ForeignKey('maintenance.OrdreTravail', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='demandes_achat', editable=False, verbose_name='Ordre de travail (maintenance)')
    affectation = models.ForeignKey('parc.Affectation', null=True, blank=True, on_delete=models.PROTECT, related_name='demandes_achat',
                                    editable=False, verbose_name='Tournée confiée (parc automobile)')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Demande d\'achat'
        verbose_name_plural = 'Demandes d\'achat'
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if not self.fournisseur_id:
            self.fournisseur = fournisseur_generique()
        super().save(*args, **kwargs)

    def offre_retenue(self):
        return self.offres.filter(retenue=True).first()
    offre_retenue.short_description = 'Offre retenue'


class LigneDemande(models.Model):
    demande = models.ForeignKey(DemandeAchat, on_delete=models.CASCADE, related_name='lignes')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=FG, verbose_name='Article')
    quantite = models.DecimalField('Quantité', max_digits=12, decimal_places=2)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name='Centre de coûts', help_text='Imposé pour les articles stockables.')
    commentaire = models.CharField('Précisions', max_length=200, blank=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.article.code} × {self.quantite.normalize():f}'

    def save(self, *args, **kwargs):
        if self.article.stockable or not self.centre_cout_id:
            self.centre_cout = self.article.centre_cout
        super().save(*args, **kwargs)

    def unite(self):
        return self.article.unite_achat
    unite.short_description = 'Unité'


class Offre(models.Model):
    """Offre d'un fournisseur en réponse à l'appel d'offres d'une demande d'achat."""
    demande = models.ForeignKey(DemandeAchat, on_delete=models.CASCADE, related_name='offres', verbose_name='Demande d\'achat',
                                limit_choices_to={'statut': 'APPROUVEE'})
    fournisseur = models.ForeignKey(Tiers, on_delete=models.PROTECT, limit_choices_to={'type': 'FRAIS_GENERAUX'},
                                    verbose_name='Fournisseur')
    date = models.DateField('Date de l\'offre')
    reference = models.CharField('Référence de l\'offre', max_length=60, blank=True)
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, validators=[valider_devise])
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8, default=1)
    delai_jours = models.PositiveSmallIntegerField('Délai de livraison (jours)', default=0)
    conditions = models.CharField('Conditions de paiement', max_length=120, blank=True)
    retenue = models.BooleanField('Retenue', default=False, editable=False)

    class Meta:
        verbose_name = 'Offre fournisseur'
        verbose_name_plural = 'Offres fournisseurs'
        unique_together = [('demande', 'fournisseur')]
        ordering = ['demande', 'id']

    def __str__(self):
        return f'Offre {self.fournisseur.nom} — {self.demande.numero}'

    def save(self, *args, **kwargs):
        if est_locale(self.devise):
            self.taux_change = 1                    # une offre dans la devise de la société est toujours au cours 1
        super().save(*args, **kwargs)

    def clean(self):
        if self.fournisseur_id and est_generique(self.fournisseur):
            raise ValidationError(f'{GENERIQUE} ne fait pas d\'offre : choisissez le fournisseur consulté.')

    def total(self):
        return sum((l.montant() for l in self.lignes.select_related('ligne')), ZERO)
    total.short_description = 'Total (devise)'

    def total_fcfa(self):
        return en_devise_societe(self.total(), self.taux_change)
    total_fcfa.short_description = 'Total (devise de la société)'

    def complete(self):
        return not self.lignes.filter(prix_unitaire=0).exists()


class LigneOffre(models.Model):
    offre = models.ForeignKey(Offre, on_delete=models.CASCADE, related_name='lignes')
    ligne = models.ForeignKey(LigneDemande, on_delete=models.CASCADE, related_name='offres', verbose_name='Ligne demandée')
    prix_unitaire = models.DecimalField('Prix unitaire (devise)', max_digits=14, decimal_places=2, default=ZERO)

    class Meta:
        unique_together = [('offre', 'ligne')]
        ordering = ['ligne_id']

    def article(self):
        return self.ligne.article
    article.short_description = 'Article'

    def quantite(self):
        return self.ligne.quantite
    quantite.short_description = 'Quantité'

    def montant(self):
        return (self.ligne.quantite * self.prix_unitaire).quantize(CENT)
    montant.short_description = 'Montant (devise)'


# ---------------------------------------------------------------- Commande et réception

class CommandeAchat(Document):
    SOUCHE = 'CDA'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'En attente de validation'), ('VALIDEE', 'Validée — en réception'),
               ('SOLDEE', 'Soldée'), ('REFUSEE', 'Refusée'), ('ANNULEE', 'Annulée')]
    # Un transitaire ou un transporteur reçoit les commandes de frais logistiques (M5-1).
    fournisseur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='commandes_achat',
                                    limit_choices_to=FOURNISSEURS, verbose_name='Fournisseur')
    date = models.DateField('Date')
    demande = models.ForeignKey(DemandeAchat, null=True, blank=True, on_delete=models.PROTECT, related_name='commandes',
                                editable=False, verbose_name='Demande d\'achat')
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Entrepôt destinataire')
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, validators=[valider_devise])
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8, default=1)
    conditions = models.CharField('Conditions de paiement', max_length=120, blank=True)
    contrat_maintenance = models.ForeignKey('maintenance.ContratMaintenance', null=True, blank=True, on_delete=models.PROTECT,
                                            related_name='commandes', editable=False, verbose_name='Contrat de maintenance')
    bon_capex = models.ForeignKey('gestion.BonCapex', null=True, blank=True, on_delete=models.PROTECT, related_name='commandes',
                                  limit_choices_to={'statut': 'APPROUVE'}, verbose_name='Bon à budgétiser (CAPEX)',
                                  help_text='Pour un investissement : la commande engage la dotation du bon.')
    # Commande d'appel d'un événement logistique (M5-1) : traçabilité et axes analytiques (grade, usine).
    voyage = models.ForeignKey('ventes.OrdreVoyage', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='commandes_frais', editable=False, verbose_name='Voyage')
    sous_contrat = models.ForeignKey('ventes.SousContrat', null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='commandes_frais', editable=False, verbose_name='Sous-contrat')
    contrat_logistique = models.ForeignKey('ventes.ContratLogistique', null=True, blank=True, on_delete=models.PROTECT,
                                           related_name='commandes', editable=False, verbose_name='Contrat logistique')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Commande d\'achat'
        verbose_name_plural = 'Commandes d\'achat'
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if est_locale(self.devise):
            self.taux_change = 1                    # une commande dans la devise de la société est toujours au cours 1
        super().save(*args, **kwargs)

    def logistique(self):
        """Commande née d'un événement logistique : elle se gère depuis le module 5."""
        return bool(self.voyage_id or self.sous_contrat_id)

    LOGISTIQUES = Q(voyage__isnull=False) | Q(sous_contrat__isnull=False)      # filtre des commandes d'appel logistiques

    def axes_logistiques(self):
        """La charge suit le grade et l'usine du sous-contrat, ou l'usine du voyage."""
        if self.sous_contrat_id:
            return {'grade': self.sous_contrat.grade, 'usine': self.sous_contrat.usine}
        if self.voyage_id:
            return {'usine': self.voyage.usine}
        return {}

    def total(self):
        return sum((l.montant() for l in self.lignes.all()), ZERO)
    total.short_description = 'Total (devise)'

    def total_fcfa(self):
        return en_devise_societe(self.total(), self.taux_change)
    total_fcfa.short_description = 'Total (devise de la société)'

    def import_(self):
        return self.fournisseur.etranger


class LigneCommande(models.Model):
    commande = models.ForeignKey(CommandeAchat, on_delete=models.CASCADE, related_name='lignes')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, limit_choices_to=FG, verbose_name='Article')
    quantite = models.DecimalField('Quantité', max_digits=12, decimal_places=2)
    prix_unitaire = models.DecimalField('Prix unitaire (devise)', max_digits=14, decimal_places=2)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name='Centre de coûts', help_text='Imposé pour les articles stockables.')
    frais_ventiles = models.DecimalField('Frais d\'approche ventilés (devise de la société)', max_digits=16, decimal_places=2,
                                         default=ZERO, editable=False)
    precision = models.CharField('Précision', max_length=200, blank=True,
                                 help_text='Conteneur, voyage ou motif d\'un frais logistique.')

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.commande.numero} / {self.article.code}'

    def clean(self):
        if self.quantite is not None and self.quantite <= 0:
            raise ValidationError('La quantité doit être positive.')

    def save(self, *args, **kwargs):
        if self.article.stockable or not self.centre_cout_id:
            self.centre_cout = self.article.centre_cout
        super().save(*args, **kwargs)

    def montant(self):
        return (self.quantite * self.prix_unitaire).quantize(CENT)
    montant.short_description = 'Montant (devise)'

    def valeur_fcfa(self):
        """Valeur d'achat (FOB pour un import) convertie dans la devise de la société."""
        return (self.montant() * self.commande.taux_change).quantize(CENT)
    valeur_fcfa.short_description = 'Valeur (devise de la société)'

    def cout_complet(self):
        return self.valeur_fcfa() + self.frais_ventiles
    cout_complet.short_description = 'Coût complet (devise de la société)'

    def cout_unitaire(self):
        return self.cout_complet() / self.quantite if self.quantite else ZERO

    def quantite_recue(self):
        return self.receptions.filter(reception__statut='VALIDEE').aggregate(t=Sum('quantite_recue'))['t'] or ZERO
    quantite_recue.short_description = 'Reçu'

    def reste(self):
        return self.quantite - self.quantite_recue()
    reste.short_description = 'Reste à recevoir'


class Reception(Document):
    """Réception entrepôt (articles stockables et consommables) ou bon de réception de travaux (services)."""
    SOUCHE = 'RCP'
    TYPES = [('ENTREPOT', 'Réception entrepôt'), ('TRAVAUX', 'Bon de réception de travaux')]
    STATUTS = [('A_RECEVOIR', 'À réceptionner'), ('VALIDEE', 'Validée')]
    commande = models.ForeignKey(CommandeAchat, on_delete=models.PROTECT, related_name='receptions', verbose_name='Commande')
    type = models.CharField('Type', max_length=8, choices=TYPES)
    date = models.DateField('Date de réception')
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Entrepôt')
    bon_livraison = models.CharField('N° de bon de livraison fournisseur', max_length=60, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='A_RECEVOIR', editable=False)

    class Meta:
        verbose_name = 'Réception'
        verbose_name_plural = 'Réceptions'
        ordering = ['-id']

    def fournisseur(self):
        return self.commande.fournisseur
    fournisseur.short_description = 'Fournisseur'

    def partielle(self):
        return any(l.quantite_recue < l.quantite_attendue for l in self.lignes.all())
    partielle.short_description = 'Partielle'
    partielle.boolean = True

    def valeur(self):
        return sum((l.valeur() for l in self.lignes.select_related('ligne__commande')), ZERO)
    valeur.short_description = 'Valeur reçue (devise de la société)'


class LigneReception(models.Model):
    reception = models.ForeignKey(Reception, on_delete=models.CASCADE, related_name='lignes')
    ligne = models.ForeignKey(LigneCommande, on_delete=models.PROTECT, related_name='receptions', verbose_name='Ligne de commande')
    quantite_attendue = models.DecimalField('Attendu', max_digits=12, decimal_places=2)
    quantite_recue = models.DecimalField('Quantité reçue', max_digits=12, decimal_places=2)
    compte_debit = models.ForeignKey('core.Compte', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     editable=False, verbose_name='Compte débité à la réception')

    class Meta:
        ordering = ['id']

    def immobilisable(self):
        """Reçue sur un compte d'immobilisation (commande d'investissement) : sa facture peut créer une fiche."""
        return self.compte_debit is not None and self.compte_debit.immobilisation()

    def clean(self):
        if self.quantite_recue < 0 or self.quantite_recue > self.quantite_attendue:
            raise ValidationError('La quantité reçue doit être comprise entre 0 et la quantité attendue.')

    def article(self):
        return self.ligne.article
    article.short_description = 'Article'

    def valeur(self):
        return (self.quantite_recue * self.ligne.cout_unitaire()).quantize(CENT)
    valeur.short_description = 'Valeur (devise de la société)'


# ---------------------------------------------------------------- Avenant et annulation d'une commande validée (M2-1)

class AvenantCommande(Document, DemandeApprouvable):
    """Modification ou annulation du reste d'une commande validée, exécutée seulement à la dernière approbation."""
    SOUCHE = 'AVC'
    NATURES = [('MODIFICATION', 'Modification de la commande'), ('ANNULATION', 'Annulation du reste à recevoir')]
    CIRCUITS = ('AVENANT_COMMANDE', 'ANNULATION_COMMANDE')
    commande = models.ForeignKey(CommandeAchat, on_delete=models.PROTECT, related_name='avenants', editable=False,
                                 verbose_name='Commande')
    nature = models.CharField('Nature', max_length=12, choices=NATURES, editable=False)
    date = models.DateField('Date', default=timezone.localdate, editable=False)

    class Meta:
        verbose_name = 'Avenant de commande'
        verbose_name_plural = 'Avenants de commande'
        ordering = ['-date', '-id']

    def type_circuit(self):
        return 'AVENANT_COMMANDE' if self.nature == 'MODIFICATION' else 'ANNULATION_COMMANDE'

    def peut_etre_reprise(self):
        return self.nature == 'MODIFICATION'          # une annulation n'a rien à corriger : elle s'abandonne

    def controler(self):
        from .avenants import controler_avenant
        controler_avenant(self)

    def executer(self, user):
        from .avenants import appliquer_avenant
        return appliquer_avenant(self, user)

    def fournisseur(self):
        return self.commande.fournisseur
    fournisseur.short_description = 'Fournisseur'


class LigneAvenant(models.Model):
    """Nouvelle quantité et nouveau prix d'une ligne de la commande, ou ligne nouvelle (sans ligne de commande)."""
    avenant = models.ForeignKey(AvenantCommande, on_delete=models.CASCADE, related_name='lignes')
    ligne = models.ForeignKey(LigneCommande, null=True, blank=True, on_delete=models.PROTECT, related_name='avenants',
                              editable=False, verbose_name='Ligne de commande')
    article = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, limit_choices_to=FG,
                                verbose_name='Article')
    quantite = models.DecimalField('Nouvelle quantité', max_digits=12, decimal_places=2)
    prix_unitaire = models.DecimalField('Nouveau prix unitaire (devise)', max_digits=14, decimal_places=2)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name='Centre de coûts', help_text='Imposé pour les articles stockables.')
    quantite_avant = models.DecimalField('Quantité avant', max_digits=12, decimal_places=2, null=True, editable=False)
    prix_avant = models.DecimalField('Prix avant', max_digits=14, decimal_places=2, null=True, editable=False)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.avenant.numero} / {self.article.code if self.article_id else "ligne nouvelle"}'

    def clean(self):
        if self.quantite is not None and self.quantite < 0:
            raise ValidationError('La quantité ne peut pas être négative.')
        if self.prix_unitaire is not None and self.prix_unitaire < 0:
            raise ValidationError('Le prix ne peut pas être négatif.')
        if not self.ligne_id and not self.article_id:
            raise ValidationError('Choisissez l\'article de la ligne nouvelle.')

    def save(self, *args, **kwargs):
        if self.ligne_id:
            self.article_id = self.ligne.article_id
        if self.article_id and (self.article.stockable or not self.centre_cout_id):
            self.centre_cout = self.article.centre_cout
        super().save(*args, **kwargs)

    def recu(self):
        return self.ligne.quantite_recue() if self.ligne_id else ZERO
    recu.short_description = 'Déjà reçu'


# ---------------------------------------------------------------- Dossier d'import

class DossierImport(Document):
    SOUCHE = 'IMP'
    STATUTS = [('EN_COURS', 'En cours (saisie / ventilation)'), ('VALIDE', 'Validé'), ('CLOTURE', 'Clôturé')]
    CLES = [('VALEUR', 'Valeur FOB'), ('POIDS', 'Poids'), ('QUANTITE', 'Quantité')]
    commande = models.OneToOneField(CommandeAchat, on_delete=models.PROTECT, related_name='dossier_import',
                                    verbose_name='Commande')
    date = models.DateField('Date')
    transitaire = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type': 'TRANSITAIRE'}, verbose_name='Transitaire')
    facture_transitaire = models.CharField('N° de facture du transitaire', max_length=60, blank=True)
    cle = models.CharField('Clé de ventilation', max_length=8, choices=CLES, default='VALEUR')
    statut = models.CharField('Statut', max_length=8, choices=STATUTS, default='EN_COURS', editable=False)

    class Meta:
        verbose_name = 'Dossier d\'import'
        verbose_name_plural = 'Dossiers d\'import'
        ordering = ['-id']

    def fournisseur(self):
        return self.commande.fournisseur
    fournisseur.short_description = 'Fournisseur étranger'

    def devise(self):
        return f'{self.commande.devise} — taux {self.commande.taux_change.normalize():f}'
    devise.short_description = 'Devise et taux de change'

    def valeur_fob(self):
        return sum((l.valeur_fcfa() for l in self.commande.lignes.all()), ZERO)
    valeur_fob.short_description = 'Valeur FOB (devise de la société)'

    def total_frais(self):
        return self.frais.aggregate(t=Sum('montant'))['t'] or ZERO
    total_frais.short_description = 'Frais d\'approche (devise de la société)'

    def cout_complet(self):
        return self.valeur_fob() + self.total_frais()
    cout_complet.short_description = 'Coût complet (devise de la société)'

    def ventilation(self):
        """Répartition des frais d'approche : [(ligne, coefficient, frais ventilés, coût complet)], total = 100 %.
        Le dossier validé montre les frais portés par ses lignes : après l'annulation d'une partie, la part des quantités
        annulées n'est pas reventilée sur le reste."""
        lignes = list(self.commande.lignes.select_related('article', 'commande'))
        if self.statut != 'EN_COURS':
            frais = self.total_frais()
            return [(l, (l.frais_ventiles / frais * 100).quantize(CENT) if frais else None, l.frais_ventiles,
                     l.valeur_fcfa() + l.frais_ventiles) for l in lignes]
        base = {'VALEUR': lambda l: l.valeur_fcfa(), 'QUANTITE': lambda l: l.quantite,
                'POIDS': lambda l: l.quantite * (l.article.poids_unitaire or ZERO)}[self.cle]
        bases = [base(l) for l in lignes]
        total, frais = sum(bases, ZERO), self.total_frais()
        if not total:
            return [(l, None, ZERO, l.valeur_fcfa()) for l in lignes]
        resultat, reste = [], frais
        for i, (l, b) in enumerate(zip(lignes, bases)):
            part = reste if i == len(lignes) - 1 else (frais * b / total).quantize(CENT)
            reste -= part
            resultat.append((l, (b / total * 100).quantize(CENT), part, l.valeur_fcfa() + part))
        return resultat


class FraisApproche(models.Model):
    NATURES = [('TRANSPORT', 'Transport'), ('DOUANE', 'Douane'), ('ASSURANCE', 'Assurance'), ('AUTRE', 'Autres')]
    dossier = models.ForeignKey(DossierImport, on_delete=models.CASCADE, related_name='frais')
    nature = models.CharField('Nature', max_length=10, choices=NATURES)
    libelle = models.CharField('Libellé', max_length=120, blank=True)
    montant = models.DecimalField('Montant (devise de la société)', max_digits=16, decimal_places=2)


# ---------------------------------------------------------------- Mouvements internes

class LigneArticle(models.Model):
    article = models.ForeignKey(Article, on_delete=models.PROTECT, verbose_name='Article',
                                limit_choices_to={'type_achat': 'STOCKABLE'})
    quantite = models.DecimalField('Quantité', max_digits=12, decimal_places=2)

    class Meta:
        abstract = True

    def clean(self):
        if self.quantite is not None and self.quantite <= 0:
            raise ValidationError('La quantité doit être positive.')


class TransfertStock(Document):
    SOUCHE = 'TRF'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Validé')]
    date = models.DateField('Date')
    origine = models.ForeignKey(Entrepot, on_delete=models.PROTECT, related_name='+', verbose_name='Entrepôt d\'origine')
    destination = models.ForeignKey(Entrepot, on_delete=models.PROTECT, related_name='+', verbose_name='Entrepôt de destination')
    motif = models.CharField('Motif', max_length=150, blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Transfert entre entrepôts'
        verbose_name_plural = 'Transferts entre entrepôts'
        ordering = ['-id']

    def clean(self):
        if self.origine_id and self.origine_id == self.destination_id:
            raise ValidationError('L\'origine et la destination doivent être différentes.')


class LigneTransfert(LigneArticle):
    transfert = models.ForeignKey(TransfertStock, on_delete=models.CASCADE, related_name='lignes')

    def disponible(self):
        return stock(article=self.article, entrepot=self.transfert.origine)[0]
    disponible.short_description = 'Disponible à l\'origine'


class SortieStock(Document):
    """Expédition de stock au magasin : bon de sortie vers un centre de coûts consommateur."""
    SOUCHE = 'BSM'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Validé')]
    date = models.DateField('Date')
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Magasin')
    centre_cout = models.ForeignKey(CentreCout, on_delete=models.PROTECT, verbose_name='Centre de coûts destinataire',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')})
    motif = models.CharField('Motif / destinataire', max_length=150, blank=True)
    ordre_travail = models.ForeignKey('maintenance.OrdreTravail', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='sorties', editable=False, verbose_name='Ordre de travail (maintenance)')
    vehicule = models.ForeignKey('parc.Vehicule', null=True, blank=True, on_delete=models.PROTECT, related_name='sorties',
                                 verbose_name='Véhicule', help_text='Pneumatiques, lubrifiants ou carburant sortis pour un véhicule.')
    zone = models.ForeignKey('core.ZoneCollecte', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte', help_text='Vide : celle du centre de coûts.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Bon de sortie magasin'
        verbose_name_plural = 'Bons de sortie magasin'
        ordering = ['-id']


class LigneSortie(LigneArticle):
    sortie = models.ForeignKey(SortieStock, on_delete=models.CASCADE, related_name='lignes')
    valeur = models.DecimalField('Valeur (devise de la société)', max_digits=16, decimal_places=2, default=ZERO, editable=False)

    def disponible(self):
        return stock(article=self.article, entrepot=self.sortie.entrepot)[0]
    disponible.short_description = 'Disponible'


class Inventaire(Document):
    SOUCHE = 'INV'
    STATUTS = [('EN_COURS', 'Comptage en cours'), ('VALIDE', 'Validé')]
    date = models.DateField('Date d\'inventaire')
    entrepot = models.ForeignKey(Entrepot, on_delete=models.PROTECT, verbose_name='Entrepôt')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='EN_COURS', editable=False)

    class Meta:
        verbose_name = 'Commande d\'inventaire'
        verbose_name_plural = 'Commandes d\'inventaire'
        ordering = ['-id']

    def valeur_ecarts(self):
        return sum((l.valeur_ecart() for l in self.lignes.select_related('article')), ZERO)
    valeur_ecarts.short_description = 'Valeur des écarts (devise de la société)'


class LigneInventaire(models.Model):
    inventaire = models.ForeignKey(Inventaire, on_delete=models.CASCADE, related_name='lignes')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, verbose_name='Article',
                                limit_choices_to={'type_achat': 'STOCKABLE'})
    quantite_theorique = models.DecimalField('Stock théorique', max_digits=12, decimal_places=2, default=ZERO, editable=False)
    quantite_comptee = models.DecimalField('Quantité comptée', max_digits=12, decimal_places=2, null=True, blank=True)
    cout_unitaire = models.DecimalField('Coût unitaire', max_digits=16, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        unique_together = [('inventaire', 'article')]
        ordering = ['article__code']

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.quantite_theorique = stock(article=self.article, entrepot=self.inventaire.entrepot)[0]
            self.cout_unitaire = self.article.cmup()
        super().save(*args, **kwargs)

    def ecart(self):
        return None if self.quantite_comptee is None else self.quantite_comptee - self.quantite_theorique
    ecart.short_description = 'Écart'

    def valeur_ecart(self):
        return ((self.ecart() or ZERO) * self.cout_unitaire).quantize(CENT)
    valeur_ecart.short_description = 'Valeur de l\'écart'
