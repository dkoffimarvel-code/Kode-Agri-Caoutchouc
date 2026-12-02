"""Module 4 — Production et qualité : OF de mélange, de production et d'essai, colis, laboratoire."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum

from core.models import ZERO, Article, Document, Entrepot, Usine, param
from planteurs.models import LotFDT, TicketPesee

TESTS = ['p0', 'pri', 'ml', 'imp', 'vm', 'azote', 'cendres']
LIBELLES_TESTS = {'p0': 'P0', 'pri': 'PRI', 'ml': 'Viscosité Mooney (ML)', 'imp': 'Impuretés', 'vm': 'Matières volatiles',
                  'azote': 'Azote', 'cendres': 'Cendres'}
MOTIFS = [('POINTS_BLANCS', 'Points blancs'), ('CONTAMINE', 'Contaminé'), ('HUMIDE', 'Humide'), ('AUTRE', 'Autre')]


# ---------------------------------------------------------------- Paramétrage

class CentreCharge(models.Model):
    UNITES = [('TEMPS', 'Temps (heure)'), ('QUANTITE', 'Quantité (tonne)')]
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, related_name='centres_charge', verbose_name='Usine')
    code = models.CharField('Code', max_length=10)
    libelle = models.CharField('Libellé', max_length=80)
    cout_direct = models.DecimalField('Coût unitaire direct', max_digits=12, decimal_places=2, default=ZERO)
    pct_indirect = models.DecimalField('% coût indirect', max_digits=6, decimal_places=2, default=ZERO)
    frais_generaux = models.DecimalField('Frais généraux (forfait)', max_digits=12, decimal_places=2, default=ZERO)
    unite_cout = models.CharField('Unité de coût', max_length=8, choices=UNITES, default='TEMPS')
    temps_par_tonne = models.DecimalField('Temps d\'exécution (h par tonne de TSR)', max_digits=8, decimal_places=3,
                                          default=ZERO, help_text='Gamme opératoire : sert au coût opératoire des OF.')
    postes_par_jour = models.PositiveSmallIntegerField('Postes de 8 h par jour', default=3)

    class Meta:
        verbose_name = 'Centre de charge'
        verbose_name_plural = 'Centres de charge'
        unique_together = [('usine', 'code')]
        ordering = ['usine', 'code']

    def __str__(self):
        return f'{self.usine.code} / {self.code} {self.libelle}'

    def cout_unitaire(self):
        """Coût unitaire = coût direct × (1 + % indirect) + frais généraux."""
        return self.cout_direct * (1 + self.pct_indirect / 100) + self.frais_generaux
    cout_unitaire.short_description = 'Coût unitaire'

    def cout_par_tonne(self):
        return self.cout_unitaire() * (self.temps_par_tonne if self.unite_cout == 'TEMPS' else 1)

    def cadence(self):
        return (1 / self.temps_par_tonne).quantize(Decimal('0.01')) if self.temps_par_tonne else None
    cadence.short_description = 'Cadence (t/h)'


class PosteCharge(models.Model):
    centre = models.ForeignKey(CentreCharge, on_delete=models.CASCADE, related_name='postes', verbose_name='Centre de charge')
    code = models.CharField('Code', max_length=12)
    libelle = models.CharField('Libellé', max_length=80)
    est_sechoir = models.BooleanField('Séchoir', default=False)

    class Meta:
        verbose_name = 'Poste de charge'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} {self.libelle}'


class SeuilGrade(models.Model):
    """Grille standard de classement : un colis prend le premier grade (par ordre) dont il respecte tous les seuils."""
    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name='seuils', verbose_name='Grade',
                                limit_choices_to={'categorie': 'PF'})
    ordre = models.PositiveSmallIntegerField('Ordre d\'évaluation', default=1)
    test = models.CharField('Test', max_length=8, choices=list(LIBELLES_TESTS.items()))
    minimum = models.DecimalField('Minimum', max_digits=8, decimal_places=3, null=True, blank=True)
    maximum = models.DecimalField('Maximum', max_digits=8, decimal_places=3, null=True, blank=True)

    class Meta:
        verbose_name = 'Seuil de grade'
        verbose_name_plural = 'Grille des grades'
        unique_together = [('article', 'test')]
        ordering = ['ordre', 'article', 'test']


class StatutColis(models.Model):
    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name='statuts_colis', verbose_name='Article')
    libelle = models.CharField('Statut de colis', max_length=40)
    par_defaut = models.BooleanField('Statut par défaut de l\'article', default=False)

    class Meta:
        verbose_name = 'Statut de colis'
        verbose_name_plural = 'Statuts de colis par article'
        unique_together = [('article', 'libelle')]
        ordering = ['article', '-par_defaut', 'libelle']

    def __str__(self):
        return self.libelle


def statut_defaut(article):
    s = article.statuts_colis.filter(par_defaut=True).first()
    return s.libelle if s else article.code


# ---------------------------------------------------------------- OF de mélange

class OFMelange(Document):
    SOUCHE = 'OFM'
    STATUTS = [('BROUILLON', 'Brouillon'), ('LANCE', 'Lancé'), ('CLOTURE', 'Clôturé')]
    MODES = [('AUTO', 'Automatique (DRC de référence, à la déclaration des colis)'),
             ('MANUEL', 'Manuelle (saisie des quantités consommées)')]
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Usine')
    date = models.DateField('Date')
    mode_consommation = models.CharField('Consommation du fond de tasse', max_length=6, choices=MODES, default='AUTO')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    consomme = models.BooleanField('Consommation manuelle effectuée', default=False, editable=False)

    class Meta:
        verbose_name = 'OF de mélange'
        verbose_name_plural = 'OF de mélange'
        ordering = ['-date', '-id']

    def eudr(self):
        lignes = list(self.lignes.all())
        return bool(lignes) and all(l.lot.eudr() for l in lignes)
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def quantite_engagee(self):
        return sum((l.lot.poids_livre() for l in self.lignes.all()), ZERO)
    quantite_engagee.short_description = 'Fond de tasse engagé (kg)'

    def quantite_consommee(self):
        return self.lignes.aggregate(t=Sum('quantite_consommee'))['t'] or ZERO
    quantite_consommee.short_description = 'Fond de tasse consommé (kg)'

    def tsr_produit(self, essais=True):
        qs = Colis.objects.filter(of__affectations__melange=self).distinct()
        return qs.aggregate(t=Sum('poids'))['t'] or ZERO
    tsr_produit.short_description = 'TSR produit (kg)'

    def drc_reel(self):
        """DRC réel = TSR produit / fond de tasse des lots consommé (hors ajustements « Écart DRC »)."""
        conso = self.quantite_consommee()
        return (self.tsr_produit() / conso * 100).quantize(Decimal('0.01')) if conso else None
    drc_reel.short_description = 'DRC réel (%)'


class LigneMelange(models.Model):
    of = models.ForeignKey(OFMelange, on_delete=models.CASCADE, related_name='lignes')
    lot = models.ForeignKey(LotFDT, on_delete=models.PROTECT, related_name='melanges', verbose_name='Lot de fond de tasse')
    parts = models.PositiveSmallIntegerField('Part (godets par alimentation)', default=1)
    quantite_consommee = models.DecimalField('Consommé (kg)', max_digits=14, decimal_places=2, default=ZERO)
    valeur_consommee = models.DecimalField('Valeur consommée', max_digits=16, decimal_places=2, default=ZERO, editable=False)
    quantite_ecart = models.DecimalField('Écart DRC (kg)', max_digits=14, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        unique_together = [('of', 'lot')]
        ordering = ['id']

    def clean(self):
        autre = LigneMelange.objects.filter(lot=self.lot, of__statut__in=('BROUILLON', 'LANCE')).exclude(pk=self.pk)
        if self.of_id:
            autre = autre.exclude(of=self.of)
        if autre.exists():
            raise ValidationError(f'Le lot {self.lot} est déjà engagé dans le mélange {autre.first().of}.')

    def lot_eudr(self):
        return self.lot.eudr()
    lot_eudr.short_description = 'EUDR'
    lot_eudr.boolean = True

    def stock_lot(self):
        return self.lot.stock_kg()
    stock_lot.short_description = 'Stock du lot (kg)'


# ---------------------------------------------------------------- OF de production / d'essai

class OFProduction(Document):
    STATUTS = [('BROUILLON', 'Brouillon'), ('LANCE', 'Lancé'), ('CLOTURE', 'Clôturé')]
    TYPES = [('PRODUCTION', 'OF de production'), ('ESSAI', 'OF d\'essai')]
    type = models.CharField('Type', max_length=10, choices=TYPES, default='PRODUCTION')
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, verbose_name='Usine')
    date = models.DateField('Date')
    equipe = models.CharField('Équipe', max_length=2, default='A')
    grade_vise = models.ForeignKey(Article, on_delete=models.PROTECT, related_name='+', verbose_name='Grade visé',
                                   limit_choices_to={'categorie__in': ('PF', 'DECLASSE')})
    of_rattache = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='essais',
                                    limit_choices_to={'type': 'PRODUCTION'}, verbose_name='OF de production de rattachement',
                                    help_text='OF d\'essai uniquement.')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    date_cloture = models.DateField('Date de clôture', null=True, blank=True, editable=False)
    cout_matiere = models.DecimalField('Coût matière', max_digits=16, decimal_places=2, default=ZERO, editable=False)
    cout_operatoire = models.DecimalField('Coût opératoire', max_digits=16, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        verbose_name = 'OF de production'
        verbose_name_plural = 'OF de production et d\'essai'
        ordering = ['-date', '-id']

    def code_souche(self):
        return 'ESS' if self.type == 'ESSAI' else 'OFC'

    def eudr(self):
        aff = list(self.affectations.all())
        return bool(aff) and all(a.melange.eudr() for a in aff)
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def tsr_estime(self):
        return sum((a.tsr_estime() for a in self.affectations.all()), ZERO)
    tsr_estime.short_description = 'TSR estimé (kg)'

    def colis_previsionnels(self):
        return int(self.tsr_estime() // param('POIDS_COLIS'))
    colis_previsionnels.short_description = 'Colis prévisionnels'

    def tsr_produit(self):
        return self.colis.aggregate(t=Sum('poids'))['t'] or ZERO
    tsr_produit.short_description = 'TSR produit (kg)'

    def nb_colis(self):
        return self.colis.count()
    nb_colis.short_description = 'Colis déclarés'

    def cout_revient(self):
        return self.cout_matiere + self.cout_operatoire
    cout_revient.short_description = 'Coût de revient'


class AffectationMelange(models.Model):
    of = models.ForeignKey(OFProduction, on_delete=models.CASCADE, related_name='affectations')
    melange = models.ForeignKey(OFMelange, on_delete=models.PROTECT, related_name='affectations', verbose_name='Mélange',
                                limit_choices_to={'statut': 'LANCE'})
    quantite_humide = models.DecimalField('Quantité humide affectée (kg)', max_digits=14, decimal_places=2)

    class Meta:
        unique_together = [('of', 'melange')]

    def clean(self):
        if self.of_id and self.melange_id and self.melange.usine_id != self.of.usine_id:
            raise ValidationError('Le mélange et l\'OF doivent appartenir à la même usine.')

    def tsr_estime(self):
        """RG-4.8 : TSR estimé = quantité humide × DRC de référence."""
        return (self.quantite_humide * param('DRC_REFERENCE') / 100).quantize(Decimal('0.01'))
    tsr_estime.short_description = 'TSR estimé (kg)'

    def melange_eudr(self):
        return self.melange.eudr()
    melange_eudr.short_description = 'EUDR'
    melange_eudr.boolean = True


class Panier(models.Model):
    STATUTS = [('BROUILLON', 'Brouillon'), ('CONTROLE', 'En contrôle qualité'), ('VALIDE', 'Validé')]
    of = models.ForeignKey(OFProduction, on_delete=models.CASCADE, related_name='paniers', verbose_name='OF')
    chrono = models.PositiveIntegerField('N° chronologique', editable=False)
    numero_panier = models.CharField('N° panier', max_length=20)
    sechoir = models.ForeignKey(PosteCharge, on_delete=models.PROTECT, limit_choices_to={'est_sechoir': True},
                                verbose_name='Séchoir')
    date_production = models.DateField('Date de production')
    heure_sortie = models.TimeField('Heure de sortie du séchoir')
    cycle_sechage = models.DecimalField('Cycle de séchage (min)', max_digits=6, decimal_places=1)
    nb_pains = models.PositiveSmallIntegerField('Nombre de pains')
    nb_balles = models.PositiveSmallIntegerField('Nombre de balles')
    temp_bruleur1 = models.DecimalField('Température brûleur 1 (°C)', max_digits=6, decimal_places=1)
    temp_bruleur2 = models.DecimalField('Température brûleur 2 (°C)', max_digits=6, decimal_places=1)
    temp_balles = models.DecimalField('Température des balles (°C)', max_digits=6, decimal_places=1)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)

    class Meta:
        unique_together = [('of', 'chrono')]
        ordering = ['of', 'chrono']

    def __str__(self):
        return f'{self.of.numero} / panier {self.chrono} (n° {self.numero_panier})'

    def save(self, *args, **kwargs):
        if not self.chrono:
            self.chrono = (self.of.paniers.aggregate(m=models.Max('chrono'))['m'] or 0) + 1
        super().save(*args, **kwargs)

    def balles_utilisees(self):
        return sum(a.nb_balles for a in self.affectations_colis.all())     # profite d'un préchargement des affectations

    def balles_restantes(self):
        return self.nb_balles - self.balles_utilisees()
    balles_restantes.short_description = 'Balles restantes'

    def poids_balles(self):
        return self.nb_balles * param('POIDS_BALLE')
    poids_balles.short_description = 'Poids des balles (kg)'

    def dernier_controle(self):
        c = max((c for c in self.controles.all() if c.statut == 'SAISI'), key=lambda c: c.pk, default=None)  # préchargeable
        return f'P0 {c.p0} / PRI {c.pri}' if c else '—'
    dernier_controle.short_description = 'Dernier contrôle'


class ControlePanier(Document):
    """Contrôle qualité de type process (P0, PRI) : sans impact stock (RG-4.5)."""
    SOUCHE = 'CQ'
    STATUTS = [('DEMANDE', 'À saisir par le laboratoire'), ('SAISI', 'Résultats disponibles'), ('ANNULE', 'Annulé')]
    panier = models.ForeignKey(Panier, on_delete=models.CASCADE, related_name='controles', verbose_name='Panier')
    date = models.DateField('Date')
    p0 = models.DecimalField('P0', max_digits=6, decimal_places=2, null=True, blank=True)
    pri = models.DecimalField('PRI', max_digits=6, decimal_places=2, null=True, blank=True)
    statut = models.CharField('Statut', max_length=8, choices=STATUTS, default='DEMANDE', editable=False)
    vu_production = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = 'Contrôle panier (P0 / PRI)'
        verbose_name_plural = 'Contrôles panier (P0 / PRI)'
        ordering = ['-id']

    def eudr(self):
        return self.panier.of.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True


class Mesures(models.Model):
    p0 = models.DecimalField('P0', max_digits=6, decimal_places=2, null=True, blank=True)
    pri = models.DecimalField('PRI', max_digits=6, decimal_places=2, null=True, blank=True)
    ml = models.DecimalField('Viscosité Mooney (ML)', max_digits=6, decimal_places=2, null=True, blank=True)
    imp = models.DecimalField('Impuretés', max_digits=6, decimal_places=3, null=True, blank=True)
    vm = models.DecimalField('Matières volatiles', max_digits=6, decimal_places=3, null=True, blank=True)
    azote = models.DecimalField('Azote', max_digits=6, decimal_places=3, null=True, blank=True)
    cendres = models.DecimalField('Cendres', max_digits=6, decimal_places=3, null=True, blank=True)

    class Meta:
        abstract = True

    def mesures(self):
        return {t: getattr(self, t) for t in TESTS}

    def resume_mesures(self):
        return ' · '.join(f'{t.upper()} {format(v.normalize(), "f")}' for t, v in self.mesures().items() if v is not None) or '—'
    resume_mesures.short_description = 'Spécifications laboratoire'


# Chaîne EUDR d'un OF (RG-1.12) : mélanges → lots → tickets → apporteurs (ou planteurs d'une coopérative) → parcelles.
# Préchargée, elle ne coûte qu'une requête par niveau, quel que soit le nombre de colis ou d'OF affichés.
EUDR_TICKET = ('tiers__parcelles', 'repartitions__planteur__parcelles')
EUDR_LOT = tuple(f'tickets__{chemin}' for chemin in EUDR_TICKET)
EUDR_MELANGE = tuple(f'lignes__lot__{chemin}' for chemin in EUDR_LOT)
EUDR_OF = tuple(f'affectations__melange__{chemin}' for chemin in EUDR_MELANGE)
EUDR_COLIS = tuple(f'of__{chemin}' for chemin in EUDR_OF)


class Colis(Mesures):
    """Colis sérialisé de 1 260 kg (36 balles de 35 kg)."""
    LIBERATIONS = [('', '—'), ('ATTENTE', 'En attente de contrôle'), ('CONFORME', 'Conforme'), ('BLOQUE', 'Bloqué')]
    numero_serie = models.CharField('N° de série', max_length=40, unique=True)
    of = models.ForeignKey(OFProduction, on_delete=models.PROTECT, related_name='colis', verbose_name='OF')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, verbose_name='Article')
    statut_colis = models.CharField('Statut de colis', max_length=40)
    date = models.DateField('Date de déclaration')
    poids = models.DecimalField('Poids net (kg)', max_digits=10, decimal_places=2)
    quarantaine = models.BooleanField('En quarantaine', default=False)
    motif_declassement = models.CharField('Motif de déclassement', max_length=14, choices=MOTIFS, blank=True)
    specifie = models.BooleanField('Spécifications validées', default=False)
    entrepot = models.ForeignKey(Entrepot, null=True, on_delete=models.PROTECT, verbose_name='Emplacement')
    cout_revient = models.DecimalField('Coût de revient', max_digits=16, decimal_places=2, default=ZERO)
    equivalent = models.ForeignKey('ventes.EquivalentConteneur', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='colis', verbose_name='Équivalent conteneur')
    liberation = models.CharField('Contrôle à libération', max_length=8, choices=LIBERATIONS, blank=True)
    expedie = models.BooleanField('Expédié', default=False)

    class Meta:
        verbose_name = 'Colis'
        verbose_name_plural = 'Colis'
        ordering = ['-date', '-id']

    def __str__(self):
        return self.numero_serie

    def eudr(self):
        return self.of.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True

    def nb_balles(self):
        return sum(p.nb_balles for p in self.paniers.all())          # profite d'un préchargement des paniers
    nb_balles.short_description = 'Balles'

    @property
    def libere(self):
        return self.liberation == 'CONFORME'

    def lots_origine(self):
        return LotFDT.objects.filter(melanges__of__affectations__of=self.of).distinct()

    def respecte(self, specs):
        """Vrai si le colis satisfait des exigences (contrat ou fiche client) — RG-5.11 et RG-5.15."""
        if self.motif_declassement and not specs.accepte_defaut_texture:
            return False
        bornes = [('p0', specs.p0_min, None), ('pri', specs.pri_min, None), ('ml', specs.ml_min, specs.ml_max),
                  ('imp', None, specs.imp_max), ('vm', None, specs.vm_max), ('azote', None, specs.azote_max),
                  ('cendres', None, specs.cendres_max)]
        for test, mini, maxi in bornes:
            v = getattr(self, test)
            if (mini is not None or maxi is not None) and v is None:
                return False
            if mini is not None and v < mini or maxi is not None and v > maxi:
                return False
        return True


class ColisPanier(models.Model):
    colis = models.ForeignKey(Colis, on_delete=models.CASCADE, related_name='paniers')
    panier = models.ForeignKey(Panier, on_delete=models.PROTECT, related_name='affectations_colis', verbose_name='Panier')
    nb_balles = models.PositiveSmallIntegerField('Balles utilisées')

    def chrono(self):
        return self.panier.chrono
    chrono.short_description = 'N° chronologique'

    def sechoir(self):
        return self.panier.sechoir
    sechoir.short_description = 'Séchoir'


class HistoriqueSpec(Mesures):
    colis = models.ForeignKey(Colis, on_delete=models.CASCADE, related_name='historique_specs')
    date = models.DateField('Remplacées le')
    article = models.ForeignKey(Article, on_delete=models.PROTECT, verbose_name='Ancien article')
    origine = models.CharField('Ordre', max_length=40)

    class Meta:
        ordering = ['-id']


class OrdreReconditionnement(Document, Mesures):
    SOUCHE = 'RCD'
    TYPES = [('TEXTURE', 'Texture (levée du défaut, article conservé)'),
             ('SPECS', 'Spécifications (nouvelles mesures, changement d\'article possible)')]
    STATUTS = [('BROUILLON', 'À valider'), ('VALIDE', 'Validé')]
    colis = models.ForeignKey(Colis, on_delete=models.PROTECT, related_name='reconditionnements', verbose_name='Colis')
    type = models.CharField('Type de reconditionnement', max_length=8, choices=TYPES)
    date = models.DateField('Date')
    actions = models.TextField('Actions de correction menées', blank=True)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='BROUILLON', editable=False)
    article_avant = models.ForeignKey(Article, null=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                      verbose_name='Article avant')
    article_apres = models.ForeignKey(Article, null=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                      verbose_name='Article après')

    class Meta:
        verbose_name = 'Ordre de reconditionnement'
        verbose_name_plural = 'Ordres de reconditionnement'
        ordering = ['-id']


# ---------------------------------------------------------------- Contrôles à la réception et process

class TypeContaminant(models.Model):
    libelle = models.CharField('Type de contaminant', max_length=60, unique=True)

    class Meta:
        verbose_name = 'Type de contaminant'
        verbose_name_plural = 'Types de contaminant'

    def __str__(self):
        return self.libelle


class ControleReception(models.Model):
    """Généré automatiquement pour chaque ticket de pesée ; non bloquant."""
    ticket = models.OneToOneField(TicketPesee, on_delete=models.CASCADE, related_name='controle_reception',
                                  verbose_name='Ticket de pesée')
    observations = models.CharField('Observations', max_length=250, blank=True)

    class Meta:
        verbose_name = 'Contrôle à la réception'
        verbose_name_plural = 'Contrôles à la réception'
        ordering = ['-id']

    def __str__(self):
        return f'Contrôle réception {self.ticket.numero}'

    def poids_contaminants(self):
        return self.contaminants.aggregate(t=Sum('poids'))['t'] or ZERO
    poids_contaminants.short_description = 'Contaminants (kg)'

    def taux(self):
        net = self.ticket.poids_net
        return (self.poids_contaminants() / net * 100).quantize(Decimal('0.01')) if net else ZERO
    taux.short_description = 'Taux de contaminants (%)'

    def eudr(self):
        return self.ticket.tiers.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True


class LigneContaminant(models.Model):
    controle = models.ForeignKey(ControleReception, on_delete=models.CASCADE, related_name='contaminants')
    type = models.ForeignKey(TypeContaminant, on_delete=models.PROTECT, verbose_name='Contaminant')
    poids = models.DecimalField('Poids (kg)', max_digits=10, decimal_places=2)


class EssaiDRC(models.Model):
    """RG-4.13 : un essai porte sur un seul lot ; un lot peut avoir plusieurs essais."""
    lot = models.ForeignKey(LotFDT, on_delete=models.CASCADE, related_name='essais_drc', verbose_name='Lot de fond de tasse')
    date = models.DateField('Date')
    poids_humide = models.DecimalField('Poids humide de l\'échantillon (g)', max_digits=10, decimal_places=2)
    poids_sec = models.DecimalField('Poids sec (g)', max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = 'Essai DRC'
        verbose_name_plural = 'Essais DRC'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'Essai DRC {self.lot} du {self.date:%d/%m/%Y}'

    def clean(self):
        if self.poids_humide and self.poids_sec and self.poids_sec > self.poids_humide:
            raise ValidationError('Le poids sec ne peut pas dépasser le poids humide.')

    def drc(self):
        return (self.poids_sec / self.poids_humide * 100).quantize(Decimal('0.01'))
    drc.short_description = 'DRC (%)'

    def eudr(self):
        return self.lot.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True


class TestGranule(models.Model):
    of = models.ForeignKey(OFProduction, on_delete=models.CASCADE, related_name='tests_granules', verbose_name='OF')
    date = models.DateField('Date')
    heure = models.TimeField('Heure')
    taille_mm = models.DecimalField('Taille moyenne des granulés (mm)', max_digits=6, decimal_places=2)
    conforme = models.BooleanField('Conforme', default=True)
    observations = models.CharField('Observations', max_length=250, blank=True)

    class Meta:
        verbose_name = 'Test de granulés'
        verbose_name_plural = 'Tests de granulés'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'Test granulés {self.of} {self.date:%d/%m/%Y}'

    def eudr(self):
        return self.of.eudr()
    eudr.short_description = 'EUDR'
    eudr.boolean = True
