"""Module 6 — Notes de frais : catégories, notes et dépenses, remboursements."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.models import (ZERO, Campagne, CentreCout, Compte, CompteTresorerie, Document, Ecriture, LigneEcriture,
                         PositionFiscale, Tiers, ZoneCollecte, arrondi, code_devise_societe, en_devise_societe, est_locale,
                         montant_affiche, valider_devise)

CENT = Decimal('0.01')
IMPUTABLES = {'type__in': ('PRINCIPAL', 'INDIRECT')}          # une dépense ne s'impute pas à un centre de stock


def position_locale():
    """Position fiscale des dépenses courantes : elle donne le taux et le compte de la TVA récupérable."""
    return PositionFiscale.objects.filter(par_defaut=True, etranger=False).select_related('compte_tva_deductible').first()


class CategorieFrais(models.Model):
    """§ 6.2 — chaque catégorie de dépense se rattache à un compte de charge."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name='+', limit_choices_to={'nature': 'CHARGE'},
                               verbose_name='Compte de charge')
    tva_recuperable = models.BooleanField(
        'TVA récupérable', default=False,
        help_text='Si oui, la TVA du justificatif est déduite de la charge et portée au compte de TVA déductible.')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Catégorie de frais'
        verbose_name_plural = 'Catégories de frais'
        ordering = ['code']

    def __str__(self):
        return self.libelle


class NoteFrais(Document):
    """Écran 6.1 — la note regroupe les dépenses engagées par un collaborateur pour le compte de l'entreprise."""
    SOUCHE = 'NDF'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'Soumise — à approuver'), ('APPROUVEE', 'Approuvée — à comptabiliser'),
               ('REFUSEE', 'Refusée'), ('COMPTABILISEE', 'Comptabilisée — à rembourser'), ('REMBOURSEE', 'Remboursée')]
    collaborateur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='notes_frais',
                                      limit_choices_to={'type': 'SALARIE'}, verbose_name='Collaborateur')
    date = models.DateField('Date de la note')
    objet = models.CharField('Objet', max_length=150, help_text='Mission, tournée ou période couverte par la note.')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to=IMPUTABLES, verbose_name='Compte analytique',
                                    help_text='Centre de coûts imputé à toutes les dépenses de la note, sauf exception '
                                              'sur la ligne. Vide : l\'activité du compte de charge.')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte')
    campagne = models.ForeignKey(Campagne, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                 verbose_name='Campagne', help_text='Vide : la campagne de la date comptable.')
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='BROUILLON', editable=False)
    saisie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Saisie par')
    approbateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    editable=False, verbose_name='Approuvée par')
    motif_refus = models.CharField('Motif du refus', max_length=200, blank=True, editable=False)
    date_comptable = models.DateField('Date comptable', null=True, editable=False)
    ecriture = models.ForeignKey(Ecriture, null=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                 verbose_name='Pièce comptable')
    mission = models.ForeignKey('rh.OrdreMission', null=True, blank=True, on_delete=models.PROTECT, related_name='notes_frais',
                                verbose_name='Ordre de mission',
                                help_text='Frais réels d\'une mission : ils sont repris à son décompte et imputés sur son '
                                          'avance, sans remboursement séparé.')

    class Meta:
        verbose_name = 'Note de frais'
        verbose_name_plural = 'Notes de frais'
        ordering = ['-date', '-id']

    def clean(self):
        if self.mission_id:
            if self.collaborateur_id and self.mission.missionnaire_id != self.collaborateur_id:
                raise ValidationError({'mission': 'Cet ordre de mission n\'est pas celui du collaborateur de la note.'})
            if self.mission.statut != 'APPROUVE':
                raise ValidationError({'mission': 'Seule une mission approuvée et pas encore décomptée reçoit des notes de frais.'})

    def total(self):
        """Montant payé par le collaborateur, toutes taxes comprises : c'est ce qui lui est dû."""
        return sum((d.montant for d in self.depenses.all()), ZERO)
    total.short_description = 'Total à rembourser'

    def rembourse(self):
        """Ce que les remboursements payés ont déjà versé pour la note (§ 5.6.3)."""
        return sum((l.montant for l in self.lignes_remboursement.all() if l.remboursement.statut == 'VALIDE'), ZERO)
    rembourse.short_description = 'Déjà remboursé'

    def reste(self):
        """Ce que la note doit encore au collaborateur : rien une fois remboursée, y compris la note d'une mission
        soldée à son décompte."""
        return ZERO if self.statut == 'REMBOURSEE' else self.total() - self.rembourse()
    reste.short_description = 'Reste à rembourser'

    def en_preparation(self):
        """Le remboursement en préparation qui porte la note, s'il y en a un."""
        return next((l.remboursement for l in self.lignes_remboursement.all() if l.remboursement.statut == 'BROUILLON'),
                    None)

    def tva(self):
        return sum((d.tva_deductible() for d in self.depenses.select_related('categorie')), ZERO)
    tva.short_description = 'TVA récupérable'

    def charge(self):
        return self.total() - self.tva()
    charge.short_description = 'Charge hors TVA récupérable'


class DepenseFrais(models.Model):
    """Une dépense de la note : sa catégorie donne le compte de charge, son imputation le coût réel du terrain (§ 6.2)."""
    note = models.ForeignKey(NoteFrais, on_delete=models.CASCADE, related_name='depenses')
    date = models.DateField('Date')
    categorie = models.ForeignKey(CategorieFrais, on_delete=models.PROTECT, related_name='+', limit_choices_to={'actif': True},
                                  verbose_name='Catégorie')
    libelle = models.CharField('Libellé', max_length=150)
    devise = models.CharField('Devise', max_length=3, default=code_devise_societe, validators=[valider_devise])
    montant_devise = models.DecimalField('Montant payé (TTC, devise de la dépense)', max_digits=14, decimal_places=2)
    taux_change = models.DecimalField('Cours (devise de la société pour 1 unité)', max_digits=18, decimal_places=8, null=True,
                                      blank=True, help_text='Obligatoire hors devise de la société ; 1 sinon.')
    montant = models.DecimalField('Montant (devise de la société)', max_digits=14, decimal_places=2, editable=False)
    tva = models.DecimalField('TVA récupérable', max_digits=14, decimal_places=2, null=True, blank=True,
                              help_text='Vide : calculée au taux de TVA sur les achats quand la catégorie la rend '
                                        'récupérable. Sinon, le montant lu sur le justificatif.')
    justificatif = models.CharField('N° du justificatif', max_length=60, blank=True,
                                    help_text='N° du reçu, du ticket ou de la facture.')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to=IMPUTABLES, verbose_name='Compte analytique',
                                    help_text='Vide : celui de la note.')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte', help_text='Vide : celle de la note.')
    campagne = models.ForeignKey(Campagne, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                 verbose_name='Campagne', help_text='Vide : celle de la note.')
    ligne_comptable = models.ForeignKey(LigneEcriture, null=True, on_delete=models.SET_NULL, related_name='+', editable=False)

    class Meta:
        verbose_name = 'Dépense'
        ordering = ['id']

    def __str__(self):
        return f'{self.note.numero} — {self.libelle}'

    def tva_maximale(self):
        """TVA contenue dans le montant payé, au taux de TVA sur les achats (calcul « en dedans »)."""
        position = position_locale()
        taux = position.taux_tva_achats if position else ZERO
        return (self.montant * taux / (100 + taux)).quantize(CENT)

    def tva_deductible(self):
        if not self.categorie.tva_recuperable or not est_locale(self.devise):      # § 5.6.1 : pas de TVA hors de la devise
            return ZERO
        return self.tva if self.tva is not None else self.tva_maximale()
    tva_deductible.short_description = 'TVA récupérable'

    def charge(self):
        return self.montant - self.tva_deductible()
    charge.short_description = 'Charge'

    def imputation(self):
        """Axes analytiques de la dépense : les siens, sinon ceux de sa note."""
        return {axe: getattr(self, axe) or getattr(self.note, axe) for axe in ('centre_cout', 'zone', 'campagne')}

    def affectation(self):
        """Imputation effective en clair, pour le tableau des dépenses."""
        axes = self.imputation()
        parties = (axes['centre_cout'] and axes['centre_cout'].code, axes['zone'] and str(axes['zone']),
                   axes['campagne'] and axes['campagne'].code)
        return ' · '.join(p for p in parties if p) or None
    affectation.short_description = 'Imputation'

    def _convertir(self):
        """Le montant dans la devise de la société (§ 5.6.1) : au cours 1 dans cette devise, au cours saisi sinon.
        Une dépense créée par son seul montant est dans la devise de la société."""
        if self.montant_devise is None and self.montant is not None:
            self.montant_devise, self.devise = self.montant, code_devise_societe()
        self.devise = self.devise or code_devise_societe()
        if est_locale(self.devise):
            self.taux_change = Decimal(1)
            if self.montant_devise is not None:
                self.montant = arrondi(self.montant_devise)
        elif self.montant_devise is not None and self.taux_change:
            self.montant = en_devise_societe(self.montant_devise, self.taux_change)

    def clean_fields(self, exclude=None):
        self._convertir()
        super().clean_fields(exclude)

    def save(self, *args, **kwargs):
        self._convertir()
        super().save(*args, **kwargs)

    def clean(self):
        erreurs, societe = {}, code_devise_societe()
        locale = est_locale(self.devise)
        if self.date and self.date > timezone.localdate():
            erreurs['date'] = 'Une dépense déjà engagée ne se date pas dans le futur.'
        if not locale and (self.taux_change is None or self.taux_change <= 0):
            erreurs['taux_change'] = f'Indiquez le cours : unités de {societe} pour 1 {self.devise}.'
        if self.montant_devise is not None and self.montant_devise <= 0:
            erreurs['montant_devise'] = 'Le montant de la dépense doit être positif.'
        elif not locale:
            if self.tva:
                erreurs['tva'] = f'La TVA ne se récupère que sur une dépense en {societe} : laissez ce champ vide.'
        elif self.tva is not None and self.categorie_id and self.montant is not None:
            if not self.categorie.tva_recuperable:
                if self.tva:
                    erreurs['tva'] = f'La TVA des dépenses « {self.categorie.libelle} » n\'est pas récupérable : laissez ce champ vide.'
            elif not 0 <= self.tva <= self.tva_maximale():
                erreurs['tva'] = (f'La TVA récupérable est comprise entre 0 et {montant_affiche(self.tva_maximale())} (taux en '
                                  'vigueur sur ce montant).')
        if erreurs:
            raise ValidationError(erreurs)


class RemboursementFrais(Document):
    """Écran 6.4 — un paiement au collaborateur pour une ou plusieurs de ses notes comptabilisées."""
    SOUCHE = 'RBF'
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Payé')]
    collaborateur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='remboursements_frais',
                                      limit_choices_to={'type': 'SALARIE'}, verbose_name='Collaborateur')
    date = models.DateField('Date du paiement')
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='+',
                                          limit_choices_to={'actif': True}, verbose_name='Payé par',
                                          help_text='Caisse, banque ou mobile money, dans la devise de la société.')
    mode = models.CharField('Moyen de paiement', max_length=10, choices=Tiers.MODES, default='VIREMENT')
    reference = models.CharField('Référence de paiement', max_length=40, blank=True,
                                 help_text='Vide : le numéro du remboursement. Elle sert au rapprochement bancaire.')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        verbose_name = 'Remboursement de frais'
        verbose_name_plural = 'Remboursements de frais'
        ordering = ['-date', '-id']

    def total(self):
        return sum((l.montant for l in self.lignes.all()), ZERO)
    total.short_description = 'Montant payé'


class LigneRemboursement(models.Model):
    """Une note payée par le remboursement, en tout ou en partie : jamais au-delà de ce qu'elle doit encore (§ 5.6.3)."""
    remboursement = models.ForeignKey(RemboursementFrais, on_delete=models.CASCADE, related_name='lignes')
    note = models.ForeignKey(NoteFrais, on_delete=models.PROTECT, related_name='lignes_remboursement',
                             verbose_name='Note de frais')
    montant = models.DecimalField('Montant remboursé', max_digits=14, decimal_places=2)

    class Meta:
        verbose_name = 'Note remboursée'
        verbose_name_plural = 'Notes remboursées'
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['remboursement', 'note'], name='une_ligne_par_note_et_remboursement')]

    def __str__(self):
        return f'{self.remboursement.numero} — {self.note.numero}'

    def clean(self):
        if self.montant is None or not self.note_id:
            return
        self.montant = arrondi(self.montant)                # aux décimales de la devise de tenue, comme la dette
        if self.montant <= 0:
            raise ValidationError({'montant': 'Le montant remboursé doit être positif.'})
        reste = self.note.reste()
        if self.montant > reste:
            raise ValidationError({'montant': 'Le montant ne dépasse pas le reste à rembourser de la note : '
                                              f'{montant_affiche(reste)}.'})
