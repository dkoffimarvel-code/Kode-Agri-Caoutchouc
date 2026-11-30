"""Module 7 — Ressources humaines : dossier salarié, temps de travail, absences et congés."""
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count, Q, Sum
from django.utils import timezone

from core.models import ZERO, CentreCout, Document, PieceJointe, Tiers, Usine, ZoneCollecte

SALARIES = {'type': 'SALARIE'}
JOURS = [(0, 'Lundi'), (1, 'Mardi'), (2, 'Mercredi'), (3, 'Jeudi'), (4, 'Vendredi'), (5, 'Samedi'), (6, 'Dimanche')]
DIMANCHE = 6                                         # repos hebdomadaire : hors des jours ouvrables
MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']


def ajouter_mois(d, n):
    """Même quantième n mois plus tard, ramené au dernier jour du mois s'il n'existe pas (31 janvier + 1 mois = 28 février)."""
    rang = d.year * 12 + d.month - 1 + n
    annee, mois = divmod(rang, 12)
    fin = (date(annee + (mois + 1) // 12, (mois + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return date(annee, mois + 1, min(d.day, fin))


# ---------------------------------------------------------------- Organisation (§ 7.1)

class CategoriePro(models.Model):
    """Catégorie professionnelle : elle borne la période d'essai (RG-7.7) et sert aux barèmes."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    essai_max_mois = models.PositiveSmallIntegerField('Période d\'essai maximale (mois)', default=1)

    class Meta:
        verbose_name = 'Catégorie professionnelle'
        verbose_name_plural = 'Catégories professionnelles'
        ordering = ['essai_max_mois', 'code']

    def __str__(self):
        return self.libelle


class Poste(models.Model):
    code = models.CharField('Code', max_length=20, unique=True)
    intitule = models.CharField('Intitulé', max_length=100)
    categorie = models.ForeignKey(CategoriePro, on_delete=models.PROTECT, related_name='postes',
                                  verbose_name='Catégorie professionnelle')
    service = models.CharField('Service ou atelier', max_length=100, blank=True)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.intitule


class Horaire(models.Model):
    """Horaire théorique d'un poste : une plage par jour travaillé de la semaine (§ 7.2.1)."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Horaire théorique'
        verbose_name_plural = 'Horaires théoriques'
        ordering = ['code']

    def __str__(self):
        return self.libelle

    def plage(self, jour):
        """Plage du jour demandé ; rien un jour de repos."""
        if not hasattr(self, '_plages'):
            self._plages = {p.jour: p for p in self.plages.all()}
        return self._plages.get(jour.weekday())

    def heures_hebdomadaires(self):
        return sum((p.heures() for p in self.plages.all()), ZERO)
    heures_hebdomadaires.short_description = 'Heures par semaine'


class PlageHoraire(models.Model):
    horaire = models.ForeignKey(Horaire, on_delete=models.CASCADE, related_name='plages')
    jour = models.PositiveSmallIntegerField('Jour', choices=JOURS)
    debut = models.TimeField('Début')
    fin = models.TimeField('Fin', help_text='Avant l\'heure de début pour une équipe de nuit : la journée finit le lendemain.')
    pause = models.PositiveSmallIntegerField('Pause (minutes)', default=0)

    class Meta:
        verbose_name = 'Plage horaire'
        ordering = ['jour']
        unique_together = [('horaire', 'jour')]

    def bornes(self, jour):
        """Début et fin théoriques pour la journée donnée ; la fin tombe le lendemain pour une équipe de nuit."""
        debut, fin = datetime.combine(jour, self.debut), datetime.combine(jour, self.fin)
        return debut, fin if fin > debut else fin + timedelta(days=1)

    def heures(self):
        debut, fin = self.bornes(date(2000, 1, 3))
        minutes = Decimal((fin - debut).seconds // 60 - self.pause)
        return (minutes / 60).quantize(Decimal('0.01')).normalize()
    heures.short_description = 'Heures'


# ---------------------------------------------------------------- Contrat (§ 7.1)

class Contrat(Document):
    """Contrat de travail : poste, affectation, horaire et rémunération. Un avenant le remplace à sa date d'effet."""
    SOUCHE = 'CTT'
    TYPES = [('CDI', 'Contrat à durée indéterminée'), ('CDD', 'Contrat à durée déterminée')]
    MODES = [('MENSUEL', 'Salaire mensuel'), ('HORAIRE', 'Taux horaire')]
    STATUTS = [('BROUILLON', 'En préparation'), ('ACTIF', 'En cours'), ('TERMINE', 'Terminé')]
    MOTIFS = [('AVENANT', 'Remplacé par un avenant'), ('FIN_CDD', 'Terme du contrat'), ('DEMISSION', 'Démission'),
              ('LICENCIEMENT', 'Licenciement'), ('RETRAITE', 'Départ à la retraite'), ('DECES', 'Décès'), ('AUTRE', 'Autre')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='contrats_travail', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    precedent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='avenants',
                                  editable=False, verbose_name='Contrat modifié')
    type = models.CharField('Type', max_length=3, choices=TYPES, default='CDI')
    date_debut = models.DateField('Date d\'effet')
    date_fin = models.DateField('Date de fin', null=True, blank=True, help_text='Terme d\'un CDD ; date de sortie.')
    poste = models.ForeignKey(Poste, on_delete=models.PROTECT, related_name='contrats', limit_choices_to={'actif': True},
                              verbose_name='Poste')
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Site')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')}, verbose_name='Compte analytique',
                                    help_text='Atelier, ligne ou zone de collecte qui porte les charges de personnel.')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte')
    horaire = models.ForeignKey(Horaire, null=True, blank=True, on_delete=models.PROTECT, related_name='contrats',
                                limit_choices_to={'actif': True}, verbose_name='Horaire théorique',
                                help_text='Sans horaire, le salarié n\'est pas soumis au pointage.')
    mode_remuneration = models.CharField('Rémunération', max_length=8, choices=MODES, default='MENSUEL')
    salaire_base = models.DecimalField('Salaire de base', max_digits=14, decimal_places=2,
                                       help_text='Montant mensuel, ou taux de l\'heure pour une rémunération horaire.')
    fin_essai = models.DateField('Fin de la période d\'essai', null=True, blank=True)
    essai_renouvele = models.BooleanField('Période d\'essai renouvelée', default=False,
                                          help_text='Un seul renouvellement, notifié par écrit au collaborateur.')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    motif_fin = models.CharField('Motif de fin', max_length=12, choices=MOTIFS, blank=True, editable=False)

    class Meta:
        verbose_name = 'Contrat de travail'
        verbose_name_plural = 'Contrats de travail'
        ordering = ['-date_debut', '-id']

    def date_numerotation(self):
        return self.date_debut

    def essai_maximal(self):
        """Dernier jour possible de la période d'essai : le maximum de la catégorie, doublé si elle est renouvelée (RG-7.7)."""
        mois = self.poste.categorie.essai_max_mois * (2 if self.essai_renouvele else 1)
        return ajouter_mois(self.date_debut, mois) - timedelta(days=1)
    essai_maximal.short_description = 'Période d\'essai — au plus tard jusqu\'au'

    def clean(self):
        erreurs = {}
        if self.type == 'CDD' and not self.date_fin:
            erreurs['date_fin'] = 'Un contrat à durée déterminée a un terme.'
        if self.date_fin and self.date_debut and self.date_fin < self.date_debut:
            erreurs['date_fin'] = 'Le contrat ne peut pas finir avant d\'avoir commencé.'
        if self.salaire_base is not None and self.salaire_base <= 0:
            erreurs['salaire_base'] = 'Le salaire de base doit être positif.'
        if self.fin_essai and self.date_debut and self.poste_id:
            if self.fin_essai < self.date_debut:
                erreurs['fin_essai'] = 'La période d\'essai commence avec le contrat.'
            elif self.fin_essai > self.essai_maximal():
                erreurs['fin_essai'] = (f'La période d\'essai des « {self.poste.categorie.libelle} » ne peut pas dépasser le '
                                        f'{self.essai_maximal():%d/%m/%Y} (RG-7.7).')
        if erreurs:
            raise ValidationError(erreurs)


def contrat_au(salarie, jour):
    """Contrat qui régit le salarié ce jour-là : en cours, ou terminé mais encore en vigueur à cette date."""
    return Contrat.objects.filter(salarie=salarie, date_debut__lte=jour).exclude(statut='BROUILLON') \
        .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=jour)).select_related('poste__categorie', 'horaire') \
        .order_by('-date_debut', '-id').first()


def contrats_sur(salarie, debut, fin):
    """Contrats en vigueur à un moment de la période, le plus récent d'abord."""
    return list(Contrat.objects.filter(salarie=salarie, date_debut__lte=fin).exclude(statut='BROUILLON')
                .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=debut)).select_related('horaire')
                .order_by('-date_debut', '-id'))


def couvre(contrat, jour):
    return contrat.date_debut <= jour and (contrat.date_fin is None or jour <= contrat.date_fin)


# ---------------------------------------------------------------- Temps de travail (§ 7.2.1)

class JourFerie(models.Model):
    """Calendrier des jours fériés et chômés, fêtes mobiles comprises : exclus des congés pris et du pointage attendu."""
    date = models.DateField('Date', unique=True)
    libelle = models.CharField('Libellé', max_length=100)

    class Meta:
        verbose_name = 'Jour férié'
        verbose_name_plural = 'Jours fériés et chômés'
        ordering = ['date']

    def __str__(self):
        return f'{self.date:%d/%m/%Y} — {self.libelle}'


class TerminalPointage(models.Model):
    """Pointeuse ou logiciel de pointage externe autorisé à transmettre ses événements par l'API (§ 7.2.2)."""
    MODES = [('TEMPS_REEL', 'Temps réel — à chaque pointage'), ('LOT', 'Synchronisation périodique — par lot')]
    code = models.CharField('Code', max_length=30, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Site')
    transmission = models.CharField('Mode de transmission', max_length=10, choices=MODES, default='LOT')
    jeton = models.CharField('Jeton d\'authentification (empreinte)', max_length=64, blank=True, editable=False)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Terminal de pointage'
        verbose_name_plural = 'Terminaux de pointage'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def derniere_synchronisation(self):
        derniere = self.synchronisations.first()
        return derniere.date if derniere else None
    derniere_synchronisation.short_description = 'Dernière synchronisation'


class SynchronisationPointage(models.Model):
    """Journal des échanges avec un terminal : chaque envoi reçu y laisse sa trace."""
    terminal = models.ForeignKey(TerminalPointage, on_delete=models.CASCADE, related_name='synchronisations')
    date = models.DateTimeField('Reçue le', auto_now_add=True)
    recus = models.PositiveIntegerField('Événements reçus', default=0)
    rapproches = models.PositiveIntegerField('Rapprochés', default=0)
    anomalies = models.PositiveIntegerField('En anomalie', default=0)
    rejetes = models.PositiveIntegerField('Rejetés', default=0)
    deja_recus = models.PositiveIntegerField('Déjà reçus (retransmission)', default=0)
    detail = models.TextField('Rejets', blank=True)

    class Meta:
        verbose_name = 'Synchronisation'
        ordering = ['-date', '-id']


class Pointage(models.Model):
    """Entrée ou sortie d'un salarié. Seul un pointage rapproché et cohérent alimente la feuille de pointage (RG-7.1)."""
    SENS = [('ENTREE', 'Entrée'), ('SORTIE', 'Sortie')]
    MODES = [('BADGE', 'Badge'), ('PIN', 'Code PIN'), ('BIOMETRIE', 'Biométrie'), ('MANUEL', 'Saisie manuelle'),
             ('API', 'Import du logiciel de pointage')]
    STATUTS = [('RECU', 'Reçu — employé à identifier'), ('RAPPROCHE', 'Rapproché'), ('ANOMALIE', 'En anomalie — à arbitrer'),
               ('REJETE', 'Rejeté')]
    salarie = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='pointages',
                                limit_choices_to=SALARIES, verbose_name='Salarié')
    identifiant = models.CharField('Identifiant reçu', max_length=40, blank=True,
                                   help_text='Badge, code RFID ou identifiant biométrique transmis par la pointeuse.')
    horodatage = models.DateTimeField('Horodatage')
    sens = models.CharField('Sens', max_length=6, choices=SENS)
    mode = models.CharField('Mode de saisie', max_length=9, choices=MODES, default='MANUEL')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='RAPPROCHE', editable=False)
    anomalie = models.CharField('Anomalie', max_length=100, blank=True, editable=False)
    motif = models.CharField('Motif de la régularisation', max_length=200, blank=True)
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                  editable=False, verbose_name='Saisi par')
    terminal = models.ForeignKey(TerminalPointage, null=True, on_delete=models.PROTECT, related_name='pointages',
                                 editable=False, verbose_name='Terminal')
    reference = models.CharField('Identifiant de l\'événement', max_length=60, blank=True, editable=False)

    class Meta:
        ordering = ['-horodatage', '-id']
        indexes = [models.Index(fields=['salarie', 'horodatage'])]
        constraints = [models.UniqueConstraint(fields=['terminal', 'reference'], condition=~models.Q(reference=''),
                                               name='pointage_unique_par_terminal')]

    def __str__(self):
        return f'{self.get_sens_display()} du {timezone.localtime(self.horodatage):%d/%m/%Y %H:%M}'


def avec_totaux(feuilles):
    """Feuilles accompagnées de leurs totaux, calculés en une seule lecture pour les listes et les états."""
    return feuilles.annotate(
        t_heures_theoriques=Sum('jours__heures_theoriques'), t_heures_travaillees=Sum('jours__heures_travaillees'),
        t_heures_sup=Sum('jours__heures_sup'), t_retard=Sum('jours__retard'),
        n_anomalies=Count('jours', filter=~Q(jours__anomalie='')), n_absences=Count('jours', filter=Q(jours__nature='ABSENCE')))


class FeuillePointage(models.Model):
    """Pointages d'un salarié sur un mois, rapprochés de son horaire théorique ; validée, elle est transmise à la paie."""
    STATUTS = [('BRUT', 'Brut'), ('CONTROLE', 'Contrôlé'), ('VALIDE', 'Validé')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='feuilles_pointage', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    mois = models.DateField('Mois')
    statut = models.CharField('Statut', max_length=8, choices=STATUTS, default='BRUT', editable=False)
    controle_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                     editable=False, verbose_name='Contrôlée par')
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Validée par')

    class Meta:
        verbose_name = 'Feuille de pointage'
        verbose_name_plural = 'Feuilles de pointage'
        ordering = ['-mois', 'salarie__nom']
        unique_together = [('salarie', 'mois')]

    def __str__(self):
        return f'{self.salarie.nom} — {self.periode()}'

    def periode(self):
        return f'{MOIS[self.mois.month - 1]} {self.mois.year}'
    periode.short_description = 'Mois'

    def fin(self):
        return ajouter_mois(self.mois, 1) - timedelta(days=1)

    def affectation(self):
        """Poste et site de rattachement du salarié pendant le mois (son contrat le plus récent du mois)."""
        contrat = next(iter(contrats_sur(self.salarie, self.mois, self.fin())), None)
        if contrat is None:
            return ''
        return f'{contrat.poste}' + (f' — {contrat.usine.libelle}' if contrat.usine_id else '')
    affectation.short_description = 'Affectation'

    def oublier_totaux(self):
        """Après un recalcul des journées, les totaux lus avec la feuille ne valent plus : ils seront relus."""
        for attribut in [a for a in vars(self) if a.startswith(('t_', 'n_'))]:
            delattr(self, attribut)

    def _total(self, champ):
        """Total d'une colonne des journées : celui d'`avec_totaux` s'il a déjà été lu, sinon une lecture."""
        total = getattr(self, f't_{champ}') if hasattr(self, f't_{champ}') else self.jours.aggregate(t=Sum(champ))['t']
        total = total or ZERO                                         # SQLite additionne en flottants
        return total.quantize(Decimal('0.01')) if isinstance(total, Decimal) else total

    def jours_absence(self):
        return self.n_absences if hasattr(self, 'n_absences') else self.jours.filter(nature='ABSENCE').count()
    jours_absence.short_description = 'Jours de congé ou d\'absence'

    def heures_theoriques(self):
        return self._total('heures_theoriques')
    heures_theoriques.short_description = 'Heures théoriques'

    def heures_travaillees(self):
        return self._total('heures_travaillees')
    heures_travaillees.short_description = 'Heures travaillées'

    def heures_sup(self):
        return self._total('heures_sup')
    heures_sup.short_description = 'Heures supplémentaires'

    def retards(self):
        return int(self._total('retard'))
    retards.short_description = 'Retards (min)'

    def anomalies(self):
        return self.n_anomalies if hasattr(self, 'n_anomalies') else self.jours.exclude(anomalie='').count()
    anomalies.short_description = 'Jours en anomalie'


class JourPointage(models.Model):
    """Une journée de la feuille : l'horaire attendu, ce qui a été pointé et l'écart constaté."""
    NATURES = [('TRAVAIL', 'Travail'), ('REPOS', 'Repos'), ('FERIE', 'Férié'), ('ABSENCE', 'Absence ou congé')]
    feuille = models.ForeignKey(FeuillePointage, on_delete=models.CASCADE, related_name='jours')
    date = models.DateField('Date')
    nature = models.CharField('Journée', max_length=8, choices=NATURES)
    horaire = models.CharField('Horaire théorique', max_length=20, blank=True)
    heures_theoriques = models.DecimalField('Heures théoriques', max_digits=5, decimal_places=2, default=ZERO)
    entree = models.DateTimeField('Entrée', null=True)
    sortie = models.DateTimeField('Sortie', null=True)
    heures_travaillees = models.DecimalField('Heures travaillées', max_digits=5, decimal_places=2, default=ZERO)
    retard = models.PositiveSmallIntegerField('Retard (min)', default=0)
    depart_anticipe = models.PositiveSmallIntegerField('Départ anticipé (min)', default=0)
    heures_sup = models.DecimalField('Heures supplémentaires', max_digits=5, decimal_places=2, default=ZERO)
    anomalie = models.CharField('Anomalie', max_length=100, blank=True)
    absence = models.ForeignKey('DemandeAbsence', null=True, on_delete=models.SET_NULL, related_name='+',
                                verbose_name='Congé ou absence')

    class Meta:
        verbose_name = 'Journée pointée'
        ordering = ['date']
        unique_together = [('feuille', 'date')]

    def jour(self):
        return f'{JOURS[self.date.weekday()][1][:3].lower()}.\u00a0{self.date:%d/%m}'    # insécable : « lun. 09/03 »
    jour.short_description = 'Jour'

    def arrivee(self):
        return timezone.localtime(self.entree).time() if self.entree else None
    arrivee.short_description = 'Entrée'

    def depart(self):
        return timezone.localtime(self.sortie).time() if self.sortie else None
    depart.short_description = 'Sortie'

    def travaille(self):
        return self.heures_travaillees or None
    travaille.short_description = 'Travaillé (h)'

    def en_retard(self):
        return self.retard or None
    en_retard.short_description = 'Retard (min)'

    def parti_avant(self):
        return self.depart_anticipe or None
    parti_avant.short_description = 'Départ anticipé (min)'

    def supplementaires(self):
        return self.heures_sup or None
    supplementaires.short_description = 'Heures sup.'

    def observation(self):
        """L'anomalie à régulariser ou, à défaut, le congé ou l'absence qui couvre la journée."""
        return self.anomalie or (self.absence.type_absence.libelle if self.absence_id else '')
    observation.short_description = 'Anomalie, congé ou absence'


# ---------------------------------------------------------------- Absences et congés (§ 7.2.3 à 7.2.5)

class TypeAbsence(models.Model):
    """Type de congé, de permission ou d'absence : son décompte, sa règle d'acquisition, son circuit de validation et
    son traitement en paie sont paramétrés ici."""
    FAMILLES = [('CONGE', 'Congé'), ('PERMISSION', 'Permission'), ('ABSENCE', 'Absence')]
    DECOMPTES = [('OUVRABLES', 'Jours ouvrables — du lundi au samedi, hors jours fériés'),
                 ('OUVRES', 'Jours travaillés — selon l\'horaire du salarié, hors jours fériés'),
                 ('CALENDAIRES', 'Jours calendaires')]
    TRAITEMENTS = [('MAINTIEN', 'Maintien intégral du salaire'), ('PARTIEL', 'Maintien partiel'),
                   ('RETENUE', 'Retenue sur salaire'), ('MALADIE', 'Barème de maintien selon l\'ancienneté')]
    CIRCUITS = [('RESPONSABLE', 'Responsable hiérarchique'), ('RESPONSABLE_RH', 'Responsable hiérarchique, puis service RH'),
                ('RH', 'Service RH')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    famille = models.CharField('Demande', max_length=10, choices=FAMILLES)
    decompte = models.CharField('Décompte', max_length=11, choices=DECOMPTES, default='OUVRABLES')
    solde = models.BooleanField('Déduit d\'un solde', default=False,
                                help_text='Les jours pris sont déduits du solde du salarié pour ce type.')
    acquisition = models.DecimalField('Acquisition mensuelle (jours)', max_digits=5, decimal_places=2, default=ZERO,
                                      help_text='Créditée chaque mois au prorata du travail effectif.')
    report_max = models.DecimalField('Report maximal (jours)', max_digits=5, decimal_places=2, null=True, blank=True,
                                     help_text='Solde conservé au changement de période de référence ; vide : sans limite.')
    anciennete_minimale = models.PositiveSmallIntegerField('Ancienneté requise (mois)', default=0)
    tranche_continue = models.PositiveSmallIntegerField(
        'Tranche continue obligatoire (jours consécutifs)', default=0,
        help_text='Le congé ne se fractionne que si une tranche de cette durée reste possible dans la période (RG-7.2).')
    duree_max = models.PositiveSmallIntegerField('Durée maximale d\'une demande (jours)', default=0, help_text='0 : sans limite.')
    traitement = models.CharField('Traitement en paie', max_length=8, choices=TRAITEMENTS, default='MAINTIEN')
    taux_maintien = models.PositiveSmallIntegerField('Maintien partiel (%)', default=50)
    plafonne = models.BooleanField('Compte dans le plafond annuel des permissions rémunérées', default=False,
                                   help_text='Au-delà du plafond, la permission accordée n\'est pas rémunérée (RG-7.3).')
    assimile_travail = models.BooleanField('Assimilé à du travail effectif', default=True,
                                           help_text='Pour l\'acquisition des congés et l\'ancienneté.')
    justificatif = models.BooleanField('Justificatif exigé', default=False)
    delai_justificatif = models.PositiveSmallIntegerField('Délai de transmission du justificatif (jours)', default=0,
                                                          help_text='À compter du premier jour d\'absence.')
    prevenance = models.PositiveSmallIntegerField('Délai de prévenance (jours)', default=0,
                                                  help_text='En deçà, la demande doit être justifiée par une pièce.')
    circuit = models.CharField('Validation', max_length=14, choices=CIRCUITS, default='RESPONSABLE')
    reserve_rh = models.BooleanField('Saisie réservée au service RH', default=False)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Type de congé ou d\'absence'
        verbose_name_plural = 'Types de congé et d\'absence'
        ordering = ['famille', 'code']

    def __str__(self):
        return self.libelle

    def abrege(self):
        """Sigle du type pour le calendrier de présence : CONGE-ANNUEL → CA, MALADIE → MAL."""
        mots = self.code.split('-')
        return ''.join(m[:1] for m in mots) if len(mots) > 1 else self.code[:3]

    def clean(self):
        erreurs = {}
        if self.acquisition and not self.solde:
            erreurs['acquisition'] = 'Un type qui s\'acquiert chaque mois est déduit d\'un solde.'
        if self.taux_maintien is not None and self.taux_maintien > 100:
            erreurs['taux_maintien'] = 'Le maintien partiel est un pourcentage du salaire.'
        if erreurs:
            raise ValidationError(erreurs)


class MajorationConge(models.Model):
    """Jours supplémentaires de congé liés à l'ancienneté ou à la situation familiale, crédités à la date anniversaire
    de l'embauche (§ 7.2.4)."""
    CRITERES = [('ANCIENNETE', 'Ancienneté — à partir de N années'), ('ENFANTS', 'Enfants à charge — au-delà de N enfants')]
    type_absence = models.ForeignKey(TypeAbsence, on_delete=models.CASCADE, related_name='majorations')
    critere = models.CharField('Critère', max_length=10, choices=CRITERES)
    seuil = models.PositiveSmallIntegerField('Seuil (N)')
    jours = models.DecimalField('Jours par an', max_digits=4, decimal_places=2,
                                help_text='Pour l\'ancienneté : jours du palier atteint. Pour les enfants : jours par enfant au-delà du seuil.')
    sexe = models.CharField('Réservé à', max_length=1, blank=True, choices=[('F', 'Femmes'), ('M', 'Hommes')])

    class Meta:
        verbose_name = 'Jours supplémentaires'
        ordering = ['critere', 'seuil']
        unique_together = [('type_absence', 'critere', 'seuil', 'sexe')]


class BaremeMaladie(models.Model):
    """Maintien du salaire pendant la maladie selon l'ancienneté (§ 7.2.3) : le palier le plus élevé atteint s'applique."""
    anciennete = models.PositiveSmallIntegerField('À partir de (mois d\'ancienneté)', unique=True)
    jours_plein = models.PositiveSmallIntegerField('Jours à plein salaire')
    jours_demi = models.PositiveSmallIntegerField('Jours à demi-salaire', default=0)

    class Meta:
        verbose_name = 'Palier de maintien en maladie'
        verbose_name_plural = 'Barème de maintien en maladie'
        ordering = ['anciennete']

    def __str__(self):
        return f'À partir de {self.anciennete} mois'


def jours_decomptes(salarie, type_absence, debut, fin):
    """Jours de la période qui comptent pour ce type d'absence. Le repos hebdomadaire et les jours fériés et chômés n'en
    font pas partie, sauf pour un décompte en jours calendaires."""
    jours = [debut + timedelta(days=i) for i in range((fin - debut).days + 1)]
    if type_absence.decompte == 'CALENDAIRES':
        return jours
    feries = set(JourFerie.objects.filter(date__range=(debut, fin)).values_list('date', flat=True))
    if type_absence.decompte == 'OUVRABLES':
        return [j for j in jours if j.weekday() != DIMANCHE and j not in feries]
    contrats = contrats_sur(salarie, debut, fin)

    def travaille(jour):
        horaire = next((c.horaire for c in contrats if couvre(c, jour)), None)
        return horaire.plage(jour) is not None if horaire is not None else jour.weekday() < 5
    return [j for j in jours if j not in feries and travaille(j)]


class DemandeAbsence(Document):
    """Demande de congé, de permission ou d'absence : un seul circuit, du collaborateur à son responsable puis, selon le
    type, au service RH (§ 7.2.5). Approuvée, elle met à jour le solde, bloque le planning et alimente la paie."""
    SOUCHE = 'ABS'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'En attente — responsable'), ('VALIDATION_RH', 'En attente — service RH'),
               ('APPROUVEE', 'Approuvée'), ('REFUSEE', 'Refusée'), ('ANNULEE', 'Annulée')]
    EN_ATTENTE = ('SOUMISE', 'VALIDATION_RH')
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='demandes_absence', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    type_absence = models.ForeignKey(TypeAbsence, on_delete=models.PROTECT, related_name='demandes',
                                     limit_choices_to={'actif': True}, verbose_name='Type')
    date_debut = models.DateField('Premier jour')
    date_fin = models.DateField('Dernier jour')
    motif = models.CharField('Motif ou précision', max_length=200, blank=True)
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='BROUILLON', editable=False)
    jours = models.DecimalField('Jours décomptés', max_digits=5, decimal_places=2, default=ZERO, editable=False)
    hors_delai = models.BooleanField('Hors délai de prévenance', default=False, editable=False)
    saisie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Saisie par')
    date_soumission = models.DateField('Soumise le', null=True, editable=False)
    approbateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    editable=False, verbose_name='Responsable')
    valideur_rh = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    editable=False, verbose_name='Service RH')
    motif_refus = models.CharField('Motif du refus', max_length=200, blank=True, editable=False)

    class Meta:
        verbose_name = 'Demande de congé ou d\'absence'
        verbose_name_plural = 'Demandes de congé et d\'absence'
        ordering = ['-date_debut', '-id']

    def date_numerotation(self):
        return self.date_debut

    def clean(self):
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            raise ValidationError({'date_fin': 'Le dernier jour ne peut pas précéder le premier.'})

    def save(self, *args, **kwargs):
        if self.statut == 'BROUILLON' and self.date_debut and self.date_fin:
            self.jours = len(jours_decomptes(self.salarie, self.type_absence, self.date_debut, self.date_fin))
        super().save(*args, **kwargs)

    def duree_calendaire(self):
        return (self.date_fin - self.date_debut).days + 1
    duree_calendaire.short_description = 'Jours consécutifs'

    def justificatif_fourni(self):
        return PieceJointe.de(self).exists()
    justificatif_fourni.short_description = 'Justificatif joint'

    def justificatif_attendu(self):
        """Date limite de transmission du justificatif, si ce type en exige un."""
        t = self.type_absence
        return self.date_debut + timedelta(days=t.delai_justificatif) if t.justificatif else None
    justificatif_attendu.short_description = 'Justificatif attendu le'

    def maintien(self):
        """Répartition des jours approuvés selon la part de salaire maintenue : {100: 4, 0: 1}."""
        parts = {}
        for taux in self.journees.values_list('maintien', flat=True):
            parts[taux] = parts.get(taux, 0) + 1
        return parts


class JourAbsence(models.Model):
    """Jour décompté d'une absence approuvée, avec la part du salaire maintenue : c'est ce que lit la paie (§ 7.3)."""
    demande = models.ForeignKey(DemandeAbsence, on_delete=models.CASCADE, related_name='journees')
    date = models.DateField('Date')
    maintien = models.PositiveSmallIntegerField('Salaire maintenu (%)', default=100)

    class Meta:
        verbose_name = 'Jour d\'absence'
        ordering = ['date']
        unique_together = [('demande', 'date')]
        indexes = [models.Index(fields=['date'])]


class MouvementConge(models.Model):
    """Compte de congés d'un salarié : acquisitions, jours pris, reports et ajustements. Le solde en est la somme."""
    NATURES = [('INITIAL', 'Solde de reprise'), ('ACQUISITION', 'Acquisition mensuelle'), ('MAJORATION', 'Jours supplémentaires'),
               ('PRISE', 'Congé pris'), ('AJUSTEMENT', 'Ajustement'), ('EXPIRATION', 'Solde non reporté'),
               ('INDEMNITE', 'Indemnité compensatrice')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='mouvements_conge', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    type_absence = models.ForeignKey(TypeAbsence, on_delete=models.PROTECT, related_name='mouvements', verbose_name='Type de congé')
    date = models.DateField('Date')
    nature = models.CharField('Mouvement', max_length=11, choices=NATURES)
    jours = models.DecimalField('Jours', max_digits=6, decimal_places=2)
    libelle = models.CharField('Libellé', max_length=200, blank=True)
    mois = models.DateField('Mois', null=True, editable=False)
    demande = models.ForeignKey(DemandeAbsence, null=True, on_delete=models.CASCADE, related_name='mouvements', editable=False,
                                verbose_name='Demande')
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                  editable=False, verbose_name='Saisi par')

    class Meta:
        verbose_name = 'Mouvement de congé'
        verbose_name_plural = 'Mouvements de congé'
        ordering = ['-date', '-id']
        constraints = [models.UniqueConstraint(fields=['salarie', 'type_absence', 'nature', 'mois'],
                                               condition=models.Q(mois__isnull=False), name='conge_un_mouvement_par_mois')]
