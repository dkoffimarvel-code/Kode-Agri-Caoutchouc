"""Module 7 — Ressources humaines : dossier salarié, temps de travail, absences et congés."""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Count, Q, Sum
from django.utils import timezone

from core.models import (ZERO, Campagne, CentreCout, Compte, CompteTresorerie, Document, Ecriture, PieceJointe, Tiers, Usine,
                         ZoneCollecte, code_devise_societe, montant_affiche)
from .formules import AGREGATS, DONNEES_PAIE, FONCTIONS_PAIE, ErreurFormule, verifier

SALARIES = {'type': 'SALARIE'}


def comptes_de_paiement():
    """Les comptes de caisse ou de banque qui paient le personnel : actifs, dans la devise de la société."""
    return {'actif': True, 'devise': code_devise_societe()}


JOURS = [(0, 'Lundi'), (1, 'Mardi'), (2, 'Mercredi'), (3, 'Jeudi'), (4, 'Vendredi'), (5, 'Samedi'), (6, 'Dimanche')]
DIMANCHE = 6                                         # repos hebdomadaire : hors des jours ouvrables
MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']


def mois_en_lettres(d):
    """« octobre 2026 »."""
    return f'{MOIS[d.month - 1]} {d.year}'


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
    structure = models.ForeignKey('StructurePaie', null=True, blank=True, on_delete=models.PROTECT, related_name='contrats',
                                  limit_choices_to={'actif': True}, verbose_name='Structure de paie',
                                  help_text='Vide : la structure par défaut de ce mode de rémunération.')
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
        if self.structure_id and self.structure.mode != self.mode_remuneration:
            erreurs['structure'] = f'Cette structure de paie est celle des contrats « {self.structure.get_mode_display().lower()} ».'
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
    NATURES = [('TRAVAIL', 'Travail'), ('REPOS', 'Repos'), ('FERIE', 'Férié'), ('ABSENCE', 'Absence ou congé'),
               ('MISSION', 'En mission')]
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


# ---------------------------------------------------------------- Paie : rubriques, structures et barèmes (§ 7.3.1 à 7.3.3)

CODE_RUBRIQUE = re.compile(r'^[A-Z][A-Z0-9_]*$')


class RubriquePaie(models.Model):
    """Ligne du bulletin de paie : un gain, une retenue ou une charge patronale. Son mode de calcul est porté par ses
    versions datées : aucune modification n'atteint un bulletin déjà établi (RG-7.4)."""
    NATURES = [('GAIN', 'Gain'), ('RETENUE', 'Retenue'), ('PATRONALE', 'Charge patronale')]
    CATEGORIES = [('BASE', 'Salaire de base'), ('INDEMNITE', 'Primes et indemnités'),
                  ('COTISATION_SALARIALE', 'Cotisations salariales'), ('COTISATION_PATRONALE', 'Cotisations patronales'),
                  ('IMPOT', 'Impôt'), ('AUTRE_RETENUE', 'Autres retenues')]
    CATEGORIES_PAR_NATURE = {'GAIN': ('BASE', 'INDEMNITE'), 'RETENUE': ('COTISATION_SALARIALE', 'IMPOT', 'AUTRE_RETENUE'),
                             'PATRONALE': ('COTISATION_PATRONALE',)}
    code = models.CharField('Code', max_length=30, unique=True,
                            help_text='En majuscules : il sert dans les formules des rubriques suivantes (PRIM_TRANSPORT).')
    libelle = models.CharField('Libellé', max_length=100, help_text='Intitulé affiché sur le bulletin.')
    nature = models.CharField('Nature', max_length=9, choices=NATURES)
    categorie = models.CharField('Catégorie', max_length=20, choices=CATEGORIES)
    sequence = models.PositiveSmallIntegerField(
        'Séquence', help_text='Ordre de calcul : une rubrique dispose des résultats de celles qui la précèdent.')
    soumis_cotisations = models.BooleanField('Soumise aux cotisations sociales', default=False)
    soumis_impot = models.BooleanField('Soumise à l\'impôt', default=False)
    affichage = models.BooleanField('Affichée sur le bulletin', default=True)
    compte_charge = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                      verbose_name='Compte débité',
                                      help_text='Compte de charge d\'un gain ou d\'une charge patronale.')
    compte_tiers = models.ForeignKey(Compte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='Compte crédité',
                                     help_text='Organisme ou compte de tiers crédité par une retenue ou une charge patronale.')
    par_salarie = models.BooleanField('Compte tenu au nom du salarié', default=False,
                                      help_text='Avance, acompte : le compte de tiers est mouvementé salarié par salarié.')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Rubrique de paie'
        verbose_name_plural = 'Rubriques de paie'
        ordering = ['sequence', 'code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'

    def clean(self):
        erreurs = {}
        if self.code and not CODE_RUBRIQUE.match(self.code):
            erreurs['code'] = 'Le code s\'écrit en majuscules, chiffres et tirets bas, sans espace : PRIM_TRANSPORT.'
        if self.code in DONNEES_PAIE or self.code in AGREGATS or self.code in FONCTIONS_PAIE:
            erreurs['code'] = 'Ce code est déjà le nom d\'une donnée de paie.'
        if self.nature and self.categorie and self.categorie not in self.CATEGORIES_PAR_NATURE[self.nature]:
            erreurs['categorie'] = f'Cette catégorie ne convient pas à une rubrique de nature « {self.get_nature_display()} ».'
        if erreurs:
            raise ValidationError(erreurs)

    def version_au(self, jour):
        """Version applicable à ce jour : la plus récente dont la date d'effet n'est pas postérieure (RG-7.4)."""
        return next((v for v in self.versions.all() if v.date_effet <= jour), None)

    def calcul(self):
        """Mode de calcul en vigueur aujourd'hui, en clair."""
        version = self.version_au(timezone.localdate())
        return version.resume() if version is not None else 'Pas encore en vigueur'
    calcul.short_description = 'Calcul en vigueur'


class VersionRubrique(models.Model):
    """Mode de calcul d'une rubrique à partir d'une date d'effet : un changement de taux, de plafond ou de formule se
    saisit comme une nouvelle version et ne s'applique qu'aux paies postérieures (RG-7.4)."""
    MODES = [('FIXE', 'Montant fixe'), ('POURCENTAGE', 'Pourcentage d\'une base'), ('FORMULE', 'Formule'),
             ('SAISIE', 'Montant saisi pour chaque salarié')]
    rubrique = models.ForeignKey(RubriquePaie, on_delete=models.CASCADE, related_name='versions')
    date_effet = models.DateField('Date d\'effet', help_text='S\'applique aux paies des mois qui commencent à partir de cette date.')
    mode = models.CharField('Mode de calcul', max_length=11, choices=MODES)
    montant = models.DecimalField('Montant fixe', max_digits=14, decimal_places=2, null=True, blank=True)
    taux = models.DecimalField('Taux (%)', max_digits=7, decimal_places=4, null=True, blank=True)
    base = models.CharField('Base de calcul', max_length=30, blank=True,
                            help_text='BRUT, BRUT_COTISABLE, BRUT_IMPOSABLE, NET_IMPOSABLE, SALAIRE_MENSUEL… ou le code '
                                      'd\'une rubrique de séquence inférieure.')
    plafond = models.DecimalField('Plafond de la base', max_digits=14, decimal_places=2, null=True, blank=True)
    formule = models.TextField('Formule', blank=True,
                               help_text='Exemple : 0 if ANCIENNETE_ANNEES < 2 else SALAIRE_MENSUEL * min(ANCIENNETE_ANNEES, 25) / 100')

    class Meta:
        verbose_name = 'Version de rubrique'
        verbose_name_plural = 'Versions de la rubrique'
        ordering = ['-date_effet']
        unique_together = [('rubrique', 'date_effet')]

    def __str__(self):
        return f'{self.rubrique.code} au {self.date_effet:%d/%m/%Y}'

    def resume(self):
        """Le calcul en clair : « 30 000 FCFA par mois », « 5 % de BRUT_COTISABLE, plafonné à 70 000 FCFA »…"""
        if self.mode == 'FIXE':
            return f'{montant_affiche(self.montant)} par mois'
        if self.mode == 'POURCENTAGE':
            taux = f'{self.taux.normalize():f}'.replace('.', ',')
            return f'{taux} % de {self.base}' + (f', plafonné à {montant_affiche(self.plafond)}' if self.plafond is not None else '')
        return self.formule if self.mode == 'FORMULE' else 'Montant saisi pour chaque salarié'

    def noms_connus(self):
        """Données, agrégats et rubriques calculées avant celle-ci, sur lesquels sa formule peut s'appuyer."""
        precedentes = RubriquePaie.objects.filter(sequence__lt=self.rubrique.sequence).values_list('code', flat=True)
        return set(DONNEES_PAIE) | set(AGREGATS) | set(precedentes)

    def clean(self):
        if self.pk and self.utilisee():
            raise ValidationError('Cette version a servi à des bulletins validés : pour changer un taux, un plafond ou une '
                                  'formule, créez une nouvelle version datée (RG-7.4).')
        erreurs = {}
        if self.mode == 'FIXE' and self.montant is None:
            erreurs['montant'] = 'Indiquez le montant fixe.'
        if self.mode == 'POURCENTAGE':
            if self.taux is None:
                erreurs['taux'] = 'Indiquez le taux.'
            if not self.base:
                erreurs['base'] = 'Indiquez la base sur laquelle porte le pourcentage.'
            elif self.rubrique_id and self.base not in self.noms_connus():
                erreurs['base'] = f'Base inconnue : {self.base}. Une rubrique ne sert de base qu\'à celles de séquence supérieure.'
        if self.mode == 'FORMULE' and self.rubrique_id:
            try:
                verifier(self.formule, self.noms_connus(), FONCTIONS_PAIE)
            except ErreurFormule as e:
                erreurs['formule'] = str(e)
        if erreurs:
            raise ValidationError(erreurs)

    def utilisee(self):
        """Une version qui a servi à un bulletin validé ne se modifie plus : on en crée une nouvelle (RG-7.4)."""
        return self.lignes.filter(bulletin__statut='VALIDE').exists()


class StructurePaie(models.Model):
    """Ensemble des rubriques appliquées à une catégorie de collaborateurs : opérateurs payés à l'heure, personnel au
    mois… Toutes partagent le socle de cotisations sociales et fiscales (§ 7.3.2)."""
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    mode = models.CharField('Rémunération', max_length=8, choices=Contrat.MODES,
                            help_text='Mode de rémunération des contrats auxquels elle s\'applique.')
    par_defaut = models.BooleanField('Structure par défaut', default=False,
                                     help_text='Appliquée aux contrats de ce mode de rémunération qui n\'en désignent pas.')
    rubriques = models.ManyToManyField(RubriquePaie, related_name='structures', blank=True, verbose_name='Rubriques')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Structure de paie'
        verbose_name_plural = 'Structures de paie'
        ordering = ['code']

    def __str__(self):
        return self.libelle

    def clean(self):
        autre = StructurePaie.objects.filter(mode=self.mode, par_defaut=True).exclude(pk=self.pk).first()
        if self.par_defaut and autre is not None:
            raise ValidationError({'par_defaut': f'« {autre.libelle} » est déjà la structure par défaut de ce mode de rémunération.'})


class ElementPaie(models.Model):
    """Montant propre à un salarié pour une rubrique « saisie » : permanent (prime de logement) ou limité à quelques
    mois (acompte, prime exceptionnelle, saisie-arrêt, trop-perçu de mission). Négatif, il reprend un gain versé à
    tort — une absence connue après la validation de la paie du mois, par exemple."""
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='elements_paie', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    rubrique = models.ForeignKey(RubriquePaie, on_delete=models.PROTECT, related_name='elements',
                                 limit_choices_to={'actif': True}, verbose_name='Rubrique')
    montant = models.DecimalField('Montant par mois', max_digits=14, decimal_places=2,
                                  help_text='Négatif pour reprendre un gain versé à tort.')
    mois_debut = models.DateField('À partir du mois')
    mois_fin = models.DateField('Jusqu\'au mois', null=True, blank=True, help_text='Vide : sans limite.')
    libelle = models.CharField('Précision', max_length=120, blank=True)

    class Meta:
        verbose_name = 'Élément de paie individuel'
        verbose_name_plural = 'Éléments de paie individuels'
        ordering = ['salarie__nom', 'rubrique__sequence', '-mois_debut']

    def __str__(self):
        return f'{self.rubrique.code} — {self.salarie.nom}'

    def clean(self):
        erreurs = {}
        if self.montant is not None and self.montant < 0 and self.rubrique_id and self.rubrique.nature != 'GAIN':
            erreurs['montant'] = 'Seul un gain se reprend par un montant négatif : une retenue négative serait un gain déguisé.'
        elif self.montant == 0:
            erreurs['montant'] = 'Indiquez un montant.'
        if self.mois_debut and self.mois_fin and self.mois_fin < self.mois_debut.replace(day=1):
            erreurs['mois_fin'] = 'Le dernier mois ne peut pas précéder le premier.'
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):                # un mois se repère par son premier jour
        self.mois_debut = self.mois_debut.replace(day=1)
        if self.mois_fin:
            self.mois_fin = self.mois_fin.replace(day=1)
        super().save(*args, **kwargs)

    def periode(self):
        if self.mois_fin is None:
            return f'Depuis {mois_en_lettres(self.mois_debut)}'
        if self.mois_fin == self.mois_debut:
            return mois_en_lettres(self.mois_debut).capitalize()
        return f'De {mois_en_lettres(self.mois_debut)} à {mois_en_lettres(self.mois_fin)}'
    periode.short_description = 'Mois de paie'

    def origine(self):
        """L'acompte ou la mission qui a inscrit cet élément en paie ; rien pour un élément saisi par le service RH."""
        return Acompte.objects.filter(element=self).first() or self.missions.first()
    origine.short_description = 'Inscrit par'


class BaremeImpot(models.Model):
    """Barème de l'impôt sur les traitements et salaires à une date d'effet : tranches progressives et réduction pour
    charges de famille. Chaque loi de finances s'enregistre comme un nouveau barème (§ 7.3.3)."""
    date_effet = models.DateField('Date d\'effet', unique=True)
    libelle = models.CharField('Libellé', max_length=100)

    class Meta:
        verbose_name = 'Barème de l\'impôt sur les salaires'
        verbose_name_plural = 'Barèmes de l\'impôt sur les salaires'
        ordering = ['-date_effet']

    def __str__(self):
        return f'{self.libelle} — au {self.date_effet:%d/%m/%Y}'

    def utilise(self):
        """Une paie validée relève de ce barème : il ne se modifie plus, le suivant s'enregistre à sa date (RG-7.4)."""
        suivant = BaremeImpot.objects.filter(date_effet__gt=self.date_effet).order_by('date_effet').first()
        periodes = PeriodePaie.objects.exclude(statut__in=PeriodePaie.EN_PREPARATION).filter(mois__gte=self.date_effet)
        if suivant is not None:
            periodes = periodes.filter(mois__lt=suivant.date_effet)
        return periodes.exists()
    utilise.short_description = 'A servi à des paies validées'


class LigneBareme(models.Model):
    """Ligne d'un barème de l'impôt : elle ne bouge plus une fois que son barème a servi."""

    class Meta:
        abstract = True

    def clean(self):
        if self.bareme_id and self.bareme.utilise():
            raise ValidationError('Ce barème a servi à des paies validées : pour une nouvelle loi de finances, préparez un '
                                  'nouveau barème daté (RG-7.4).')


class TrancheImpot(LigneBareme):
    bareme = models.ForeignKey(BaremeImpot, on_delete=models.CASCADE, related_name='tranches')
    plancher = models.DecimalField('À partir de (par mois)', max_digits=14, decimal_places=2)
    taux = models.DecimalField('Taux (%)', max_digits=5, decimal_places=2)

    class Meta:
        verbose_name = 'Tranche'
        ordering = ['plancher']
        unique_together = [('bareme', 'plancher')]


class ReductionFamille(LigneBareme):
    bareme = models.ForeignKey(BaremeImpot, on_delete=models.CASCADE, related_name='reductions')
    parts = models.DecimalField('Nombre de parts', max_digits=3, decimal_places=1)
    montant = models.DecimalField('Réduction mensuelle (devise de la société)', max_digits=12, decimal_places=2)

    class Meta:
        verbose_name = 'Réduction pour charges de famille'
        ordering = ['parts']
        unique_together = [('bareme', 'parts')]


# ---------------------------------------------------------------- Paie : périodes et bulletins (§ 7.3, écran 7.3)

def avec_totaux_de_paie(periodes):
    """Paies accompagnées de leurs totaux, lus en une seule fois pour la liste."""
    return periodes.annotate(n_bulletins=Count('bulletins'), t_brut=Sum('bulletins__brut'),
                             t_net_a_payer=Sum('bulletins__net_a_payer'), t_charges_patronales=Sum('bulletins__charges_patronales'))


class PeriodePaie(models.Model):
    """Paie d'un mois : ses bulletins se calculent et se contrôlent au service RH, qui la soumet à la direction ;
    validée, elle est comptabilisée puis payée."""
    STATUTS = [('OUVERTE', 'En préparation'), ('SOUMISE', 'Soumise à la direction'), ('VALIDEE', 'Validée'),
               ('COMPTABILISEE', 'Comptabilisée'), ('PAYEE', 'Payée')]
    EN_PREPARATION = ('OUVERTE', 'SOUMISE')           # ses bulletins ne sont pas encore figés
    mois = models.DateField('Mois', unique=True)
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='OUVERTE', editable=False)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Validée par')
    ecriture = models.ForeignKey(Ecriture, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                 verbose_name='Pièce comptable')
    date_paiement = models.DateField('Payée le', null=True, editable=False)
    compte_tresorerie = models.ForeignKey(CompteTresorerie, null=True, on_delete=models.PROTECT, related_name='+',
                                          editable=False, verbose_name='Payée par')

    class Meta:
        verbose_name = 'Période de paie'
        verbose_name_plural = 'Périodes de paie'
        ordering = ['-mois']

    def __str__(self):
        return f'Paie de {mois_en_lettres(self.mois)}'

    def clean(self):                                # ramené au premier jour avant le contrôle d'unicité du mois
        if self.mois:
            self.mois = self.mois.replace(day=1)

    def save(self, *args, **kwargs):
        self.mois = self.mois.replace(day=1)
        super().save(*args, **kwargs)

    def libelle(self):
        return mois_en_lettres(self.mois).capitalize()
    libelle.short_description = 'Mois'

    def fin(self):
        return ajouter_mois(self.mois, 1) - timedelta(days=1)

    def _total(self, champ):
        """Total d'une colonne des bulletins : celui d'`avec_totaux_de_paie` s'il a déjà été lu, sinon une lecture."""
        total = getattr(self, f't_{champ}') if hasattr(self, f't_{champ}') else self.bulletins.aggregate(t=Sum(champ))['t']
        return Decimal(total or ZERO).quantize(Decimal('0.01'))       # SQLite additionne en flottants

    def oublier_totaux(self):
        """Après un calcul de bulletin, les totaux lus avec la liste ne valent plus : les suivants seront relus."""
        for nom in ('n_bulletins', 't_brut', 't_net_a_payer', 't_charges_patronales'):
            self.__dict__.pop(nom, None)

    def effectif(self):
        return self.n_bulletins if hasattr(self, 'n_bulletins') else self.bulletins.count()
    effectif.short_description = 'Bulletins'

    def brut(self):
        return self._total('brut')
    brut.short_description = 'Salaires bruts'

    def net_a_payer(self):
        return self._total('net_a_payer')
    net_a_payer.short_description = 'Net à payer'

    def charges_patronales(self):
        return self._total('charges_patronales')
    charges_patronales.short_description = 'Charges patronales'

    def cout_total(self):
        return self.brut() + self.charges_patronales()
    cout_total.short_description = 'Coût total employeur'


class Bulletin(Document):
    """Bulletin de paie d'un salarié pour un mois : ses lignes gardent la base, le taux et le montant calculés, avec la
    version de la rubrique qui a servi. Validé, il n'est plus jamais recalculé (RG-7.4)."""
    SOUCHE = 'BUL'
    STATUTS = [('CALCULE', 'Calculé'), ('VALIDE', 'Validé')]
    periode = models.ForeignKey(PeriodePaie, on_delete=models.PROTECT, related_name='bulletins', verbose_name='Période')
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='bulletins', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    contrat = models.ForeignKey(Contrat, on_delete=models.PROTECT, related_name='bulletins', verbose_name='Contrat')
    structure = models.ForeignKey(StructurePaie, on_delete=models.PROTECT, related_name='+', verbose_name='Structure de paie')
    statut = models.CharField('Statut', max_length=7, choices=STATUTS, default='CALCULE', editable=False)
    donnees = models.JSONField('Données du mois', default=dict, editable=False)
    brut = models.DecimalField('Salaire brut', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    brut_cotisable = models.DecimalField('Brut soumis à cotisations', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    brut_imposable = models.DecimalField('Brut imposable', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    cotisations_salariales = models.DecimalField('Cotisations salariales', max_digits=14, decimal_places=2, default=ZERO,
                                                 editable=False)
    net_imposable = models.DecimalField('Net imposable', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    impot = models.DecimalField('Impôt sur les salaires', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    autres_retenues = models.DecimalField('Autres retenues', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    net_a_payer = models.DecimalField('Net à payer', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    charges_patronales = models.DecimalField('Charges patronales', max_digits=14, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        verbose_name = 'Bulletin de paie'
        verbose_name_plural = 'Bulletins de paie'
        ordering = ['-periode__mois', 'salarie__nom']
        unique_together = [('periode', 'salarie')]

    def date_numerotation(self):
        return self.periode.mois

    def cout_total(self):
        return self.brut + self.charges_patronales
    cout_total.short_description = 'Coût total employeur'


class LigneBulletin(models.Model):
    """Rubrique appliquée à un bulletin, avec sa base de calcul : c'est le journal de contrôle avant validation (§ 7.3.5)."""
    bulletin = models.ForeignKey(Bulletin, on_delete=models.CASCADE, related_name='lignes')
    rubrique = models.ForeignKey(RubriquePaie, on_delete=models.PROTECT, related_name='lignes', verbose_name='Rubrique')
    version = models.ForeignKey(VersionRubrique, on_delete=models.PROTECT, related_name='lignes', verbose_name='Version appliquée')
    sequence = models.PositiveSmallIntegerField('Séquence')
    libelle = models.CharField('Libellé', max_length=100)
    nature = models.CharField('Nature', max_length=9, choices=RubriquePaie.NATURES)
    categorie = models.CharField('Catégorie', max_length=20, choices=RubriquePaie.CATEGORIES)
    base = models.DecimalField('Base', max_digits=14, decimal_places=2, null=True)
    taux = models.DecimalField('Taux (%)', max_digits=7, decimal_places=4, null=True)
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)
    soumis_cotisations = models.BooleanField('Soumise aux cotisations', default=False)
    soumis_impot = models.BooleanField('Soumise à l\'impôt', default=False)
    affichage = models.BooleanField('Affichée sur le bulletin', default=True)

    class Meta:
        verbose_name = 'Ligne de bulletin'
        ordering = ['sequence', 'id']

    def gain(self):
        return self.montant if self.nature == 'GAIN' else None
    gain.short_description = 'Gain'

    def retenue(self):
        return self.montant if self.nature == 'RETENUE' else None
    retenue.short_description = 'Retenue'

    def part_patronale(self):
        return self.montant if self.nature == 'PATRONALE' else None
    part_patronale.short_description = 'Part patronale'


class Acompte(Document):
    """Acompte sur salaire : versé en cours de mois, il est retenu sur la paie du mois indiqué (§ 7.3.1)."""
    SOUCHE = 'ACP'
    STATUTS = [('BROUILLON', 'À verser'), ('VERSE', 'Versé')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='acomptes', limit_choices_to=SALARIES,
                                verbose_name='Salarié')
    date = models.DateField('Date du versement')
    montant = models.DecimalField('Montant', max_digits=14, decimal_places=2)
    mois = models.DateField('Retenu sur la paie de', help_text='Un jour quelconque du mois de paie concerné.')
    compte_tresorerie = models.ForeignKey(CompteTresorerie, on_delete=models.PROTECT, related_name='+',
                                          limit_choices_to=comptes_de_paiement, verbose_name='Versé par')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    element = models.OneToOneField(ElementPaie, null=True, on_delete=models.SET_NULL, related_name='acompte', editable=False,
                                   verbose_name='Retenue en paie')

    class Meta:
        verbose_name = 'Acompte sur salaire'
        verbose_name_plural = 'Acomptes sur salaires'
        ordering = ['-date', '-id']

    def clean(self):
        if self.montant is not None and self.montant <= 0:
            raise ValidationError({'montant': 'Le montant de l\'acompte doit être positif.'})

    def save(self, *args, **kwargs):
        self.mois = self.mois.replace(day=1)
        super().save(*args, **kwargs)

    def paie(self):
        return mois_en_lettres(self.mois).capitalize()
    paie.short_description = 'Retenu sur la paie de'


# ---------------------------------------------------------------- Missions (§ 7.4)

class BaremeMission(models.Model):
    """Barème des indemnités de mission : per diem et hébergement selon la catégorie du collaborateur, la destination et
    la durée (§ 7.4.2). La ligne la plus précise s'applique : la catégorie avant le barème commun, puis la durée la
    plus longue atteinte."""
    DESTINATIONS = [('REGION', 'Dans la région'), ('NATIONAL', 'Ailleurs en Côte d\'Ivoire'),
                    ('AFRIQUE', 'Afrique de l\'Ouest'), ('INTERNATIONAL', 'Autres pays')]
    categorie = models.ForeignKey(CategoriePro, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                  verbose_name='Catégorie professionnelle', help_text='Vide : toutes les catégories.')
    destination = models.CharField('Destination', max_length=13, choices=DESTINATIONS)
    duree_min = models.PositiveSmallIntegerField('À partir de (jours de mission)', default=1)
    per_diem = models.DecimalField('Indemnité journalière', max_digits=12, decimal_places=2)
    hebergement = models.DecimalField('Hébergement par nuit', max_digits=12, decimal_places=2, default=ZERO)

    class Meta:
        verbose_name = 'Ligne du barème des missions'
        verbose_name_plural = 'Barème des indemnités de mission'
        ordering = ['destination', 'categorie__essai_max_mois', 'duree_min']
        unique_together = [('categorie', 'destination', 'duree_min')]

    def __str__(self):
        return f'{self.get_destination_display()} — {self.categorie or "toutes catégories"}'


class OrdreMission(Document):
    """Ordre de mission : l'autorisation préalable d'un déplacement, qui ouvre droit à une avance et, au retour, à un
    décompte. La mission n'est clôturée qu'une fois son avance régularisée (RG-7.5)."""
    SOUCHE = 'ODM'
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMIS', 'Soumis — à approuver'), ('APPROUVE', 'Approuvé — en cours'),
               ('REFUSE', 'Refusé'), ('DECOMPTE', 'Décompté — à régulariser'), ('CLOTURE', 'Clôturé'), ('ANNULE', 'Annulé')]
    TRANSPORTS = [('VEHICULE_SERVICE', 'Véhicule de service'), ('TRANSPORT_COMMUN', 'Transport en commun'),
                  ('VEHICULE_PERSONNEL', 'Véhicule personnel'), ('AUTRE', 'Autre')]
    EN_COURS = ('APPROUVE', 'DECOMPTE', 'CLOTURE')    # la mission a lieu : elle suspend l'obligation de pointage
    PREVUES = ('SOUMIS',) + EN_COURS                  # demandée ou accordée : ses jours sont pris au planning
    missionnaire = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='missions', limit_choices_to=SALARIES,
                                     verbose_name='Missionnaire')
    objet = models.CharField('Objet de la mission', max_length=200)
    destination = models.CharField('Lieu(x)', max_length=150)
    zone_destination = models.CharField('Destination pour le barème', max_length=13, choices=BaremeMission.DESTINATIONS,
                                        default='NATIONAL')
    itineraire = models.TextField('Itinéraire prévu', blank=True)
    date_debut = models.DateField('Départ')
    date_fin = models.DateField('Retour prévu')
    transport = models.CharField('Moyen de transport', max_length=18, choices=TRANSPORTS, default='VEHICULE_SERVICE')
    vehicule = models.CharField('Véhicule (immatriculation)', max_length=30, blank=True)
    frais_transport = models.DecimalField('Frais de transport prévus', max_digits=12, decimal_places=2, default=ZERO,
                                          help_text='Forfait de transport versé avec les indemnités.')
    avance_demandee = models.DecimalField('Avance demandée', max_digits=12, decimal_places=2, default=ZERO)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')}, verbose_name='Compte analytique',
                                    help_text='Activité à laquelle le coût de la mission est imputé.')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte')
    campagne = models.ForeignKey(Campagne, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                 verbose_name='Campagne')
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='BROUILLON', editable=False)
    per_diem = models.DecimalField('Per diem du barème', max_digits=12, decimal_places=2, default=ZERO, editable=False)
    hebergement = models.DecimalField('Hébergement du barème, par nuit', max_digits=12, decimal_places=2, default=ZERO,
                                      editable=False)
    saisie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                   editable=False, verbose_name='Saisi par')
    approbateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+',
                                    editable=False, verbose_name='Approuvé par')
    motif_refus = models.CharField('Motif du refus', max_length=200, blank=True, editable=False)
    avance_versee = models.DecimalField('Avance versée', max_digits=12, decimal_places=2, default=ZERO, editable=False)
    date_retour = models.DateField('Retour effectif', null=True, editable=False)
    indemnites = models.DecimalField('Indemnités dues', max_digits=12, decimal_places=2, default=ZERO, editable=False)
    frais_imputes = models.DecimalField('Notes de frais imputées sur l\'avance', max_digits=12, decimal_places=2, default=ZERO,
                                        editable=False)
    regularise = models.DecimalField('Régularisé', max_digits=12, decimal_places=2, default=ZERO, editable=False,
                                     help_text='Positif : trop-perçu récupéré ; négatif : complément versé.')
    element = models.ForeignKey(ElementPaie, null=True, on_delete=models.SET_NULL, related_name='missions', editable=False,
                                verbose_name='Régularisation par la paie')

    class Meta:
        verbose_name = 'Ordre de mission'
        verbose_name_plural = 'Ordres de mission'
        ordering = ['-date_debut', '-id']

    def date_numerotation(self):
        return self.date_debut

    def clean(self):
        erreurs = {}
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            erreurs['date_fin'] = 'Le retour ne peut pas précéder le départ.'
        for champ in ('frais_transport', 'avance_demandee'):
            if getattr(self, champ) is not None and getattr(self, champ) < 0:
                erreurs[champ] = 'Ce montant ne peut pas être négatif.'
        if erreurs:
            raise ValidationError(erreurs)

    def jours(self, fin=None):
        return ((fin or self.date_retour or self.date_fin) - self.date_debut).days + 1
    jours.short_description = 'Jours'

    def nuits(self, fin=None):
        return self.jours(fin) - 1
    nuits.short_description = 'Nuits'

    def indemnites_pour(self, fin=None):
        """Per diem des jours, hébergement des nuits et forfait de transport, jusqu'à la date de retour donnée."""
        return self.per_diem * self.jours(fin) + self.hebergement * self.nuits(fin) + self.frais_transport

    def indemnites_prevues(self):
        return self.indemnites_pour(self.date_fin)
    indemnites_prevues.short_description = 'Indemnités prévues'

    def cout(self):
        return self.indemnites + self.frais_imputes
    cout.short_description = 'Coût de la mission'

    def solde(self):
        """Avance restant à justifier ou à régulariser : positif, un trop-perçu à récupérer ; négatif, un complément dû
        au missionnaire (RG-7.5)."""
        return self.avance_versee - self.indemnites - self.frais_imputes - self.regularise
    solde.short_description = 'Solde de l\'avance'


def missions_sur(salarie, debut, fin):
    """Missions demandées ou accordées du salarié qui touchent la période, d'après leur retour effectif s'il est connu."""
    return OrdreMission.objects.filter(missionnaire=salarie, statut__in=OrdreMission.PREVUES, date_debut__lte=fin) \
        .filter(Q(date_retour__gte=debut) | Q(date_retour__isnull=True, date_fin__gte=debut))


# ---------------------------------------------------------------- Recrutement (§ 7.5)

class EtapeRecrutement(models.Model):
    """Étape du pipeline des candidatures, dans l'ordre où elles se franchissent (§ 7.5.2). L'étape de la proposition
    recueille les conditions de l'offre ; la décision finale — recrutée ou refusée — n'est pas une étape."""
    ordre = models.PositiveSmallIntegerField('Ordre', unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    proposition = models.BooleanField('Étape de la proposition d\'embauche', default=False,
                                      help_text='Elle se franchit en faisant l\'offre : contrat, salaire, période d\'essai.')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Étape de recrutement'
        verbose_name_plural = 'Étapes de recrutement'
        ordering = ['ordre']

    def __str__(self):
        return self.libelle

    def clean(self):
        if self.proposition and EtapeRecrutement.objects.filter(proposition=True).exclude(pk=self.pk).exists():
            raise ValidationError({'proposition': 'Une seule étape porte la proposition d\'embauche.'})


class DemandePersonnel(Document):
    """Écran 7.5.1 — demande de personnel : le besoin d'un responsable, validé par sa hiérarchie, le service RH et, pour
    une création de poste ou au-delà du seuil budgétaire, la direction (RG-7.6). Approuvée, elle ouvre le poste."""
    SOUCHE = 'DPE'
    MOTIFS = [('REMPLACEMENT', 'Remplacement d\'un départ'), ('MOBILITE', 'Remplacement après une mobilité interne'),
              ('CREATION', 'Création de poste')]
    STATUTS = [('BROUILLON', 'Brouillon'), ('SOUMISE', 'À valider par la hiérarchie'), ('VALIDATION_RH', 'À valider par le service RH'),
               ('VALIDATION_DG', 'À valider par la direction'), ('APPROUVEE', 'Approuvée — poste à ouvrir'),
               ('OUVERTE', 'Poste ouvert'), ('POURVUE', 'Pourvue'), ('REFUSEE', 'Refusée'), ('ANNULEE', 'Annulée')]
    EN_ATTENTE = ('SOUMISE', 'VALIDATION_RH', 'VALIDATION_DG')
    demandeur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='demandes_personnel', limit_choices_to=SALARIES,
                                  verbose_name='Demandeur', help_text='Responsable hiérarchique ou chef de service à l\'origine du besoin.')
    motif = models.CharField('Motif', max_length=12, choices=MOTIFS, default='REMPLACEMENT')
    remplace = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+', limit_choices_to=SALARIES,
                                 verbose_name='Salarié remplacé')
    poste = models.ForeignKey(Poste, null=True, blank=True, on_delete=models.PROTECT, related_name='demandes_personnel',
                              verbose_name='Poste', help_text='Vide pour une création : le poste est créé au paramétrage à son ouverture.')
    intitule = models.CharField('Intitulé du poste à créer', max_length=100, blank=True)
    categorie = models.ForeignKey(CategoriePro, on_delete=models.PROTECT, related_name='+', verbose_name='Catégorie professionnelle visée')
    service = models.CharField('Atelier ou service', max_length=100, blank=True)
    usine = models.ForeignKey(Usine, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Site')
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')}, verbose_name='Ligne budgétaire',
                                    help_text='Compte analytique qui portera la masse salariale du poste.')
    horaire = models.ForeignKey(Horaire, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                limit_choices_to={'actif': True}, verbose_name='Horaire théorique',
                                help_text='Vide : le poste n\'est pas soumis au pointage.')
    effectif = models.PositiveSmallIntegerField('Nombre de postes', default=1)
    salaire_mensuel = models.DecimalField('Rémunération mensuelle prévue, par poste', max_digits=14, decimal_places=2)
    type_contrat = models.CharField('Type de contrat', max_length=3, choices=Contrat.TYPES, default='CDI')
    duree_cdd_mois = models.PositiveSmallIntegerField('Durée du CDD (mois)', null=True, blank=True)
    date_souhaitee = models.DateField('Prise de fonction souhaitée')
    justification = models.TextField('Justification du besoin')
    profil = models.TextField('Profil recherché', blank=True, help_text='Le texte de l\'offre d\'emploi.')
    statut = models.CharField('Statut', max_length=13, choices=STATUTS, default='BROUILLON', editable=False)
    date_soumission = models.DateField('Soumise le', null=True, editable=False)
    saisie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                   verbose_name='Saisie par')
    approbateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                    verbose_name='Validée par la hiérarchie')
    valideur_rh = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                    verbose_name='Validée par le service RH')
    valideur_dg = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                    verbose_name='Validée par la direction')
    motif_refus = models.CharField('Motif du refus ou de l\'annulation', max_length=200, blank=True, editable=False)
    ouverte_le = models.DateField('Poste ouvert le', null=True, editable=False)
    pourvue_le = models.DateField('Pourvue le', null=True, editable=False)

    class Meta:
        verbose_name = 'Demande de personnel'
        verbose_name_plural = 'Demandes de personnel'
        ordering = ['-id']

    def __str__(self):
        return f'{self.numero} — {self.intitule_poste()}'

    def clean(self):
        erreurs = {}
        if self.effectif is not None and self.effectif < 1:
            erreurs['effectif'] = 'L\'effectif demandé est d\'au moins une personne.'
        if self.salaire_mensuel is not None and self.salaire_mensuel <= 0:
            erreurs['salaire_mensuel'] = 'Indiquez le salaire mensuel prévu.'
        if self.motif != 'CREATION' and not self.poste_id:
            erreurs['poste'] = 'Un remplacement porte sur un poste existant : choisissez-le.'
        if self.motif == 'CREATION' and not self.poste_id and not self.intitule.strip():
            erreurs['intitule'] = 'Donnez l\'intitulé du poste à créer.'
        if self.type_contrat == 'CDD' and not self.duree_cdd_mois:
            erreurs['duree_cdd_mois'] = 'Indiquez la durée prévue du contrat à durée déterminée.'
        if erreurs:
            raise ValidationError(erreurs)

    def intitule_poste(self):
        return self.poste.intitule if self.poste_id else self.intitule
    intitule_poste.short_description = 'Poste'

    def masse_salariale(self):
        """Masse salariale annuelle associée : la base du seuil de validation par la direction (RG-7.6)."""
        return self.effectif * self.salaire_mensuel * 12
    masse_salariale.short_description = 'Masse salariale annuelle'

    def recrutes(self):
        return self.candidatures.filter(statut='RECRUTEE').count()
    recrutes.short_description = 'Recrutés'

    def a_pourvoir(self):
        return self.effectif - self.recrutes()
    a_pourvoir.short_description = 'Postes à pourvoir'


class Candidature(Document):
    """Écran 7.5.2 — candidature à un poste ouvert : elle franchit les étapes du pipeline jusqu'à la décision."""
    SOUCHE = 'CAN'
    ORIGINES = [('SITE', 'Site carrière'), ('SPONTANEE', 'Candidature spontanée'), ('COOPTATION', 'Cooptation'),
                ('COURRIEL', 'Courriel'), ('INTERNE', 'Mobilité interne'), ('AUTRE', 'Autre')]
    STATUTS = [('EN_COURS', 'En cours'), ('RECRUTEE', 'Recrutée'), ('REFUSEE', 'Refusée'), ('DESISTEMENT', 'Désistement')]
    MOTIFS_REFUS = [('PROFIL', 'Profil inadapté'), ('EXPERIENCE', 'Expérience insuffisante'),
                    ('ENTRETIEN', 'Entretien non concluant'), ('EPREUVE', 'Épreuve non réussie'),
                    ('PRETENTIONS', 'Prétentions salariales'), ('POSTE_POURVU', 'Poste pourvu'), ('AUTRE', 'Autre motif')]
    demande = models.ForeignKey(DemandePersonnel, on_delete=models.PROTECT, related_name='candidatures', verbose_name='Poste visé',
                                limit_choices_to={'statut': 'OUVERTE'})
    nom = models.CharField('Nom et prénoms', max_length=150)
    sexe = models.CharField('Sexe', max_length=1, blank=True, choices=[('F', 'Féminin'), ('M', 'Masculin')])
    date_naissance = models.DateField('Date de naissance', null=True, blank=True)
    telephone = models.CharField('Téléphone', max_length=30, blank=True)
    email = models.EmailField('Adresse électronique', blank=True)
    localite = models.CharField('Lieu de résidence', max_length=100, blank=True)
    situation_matrimoniale = models.CharField('Situation de famille', max_length=11, blank=True,
                                              choices=Tiers._meta.get_field('situation_matrimoniale').choices)
    enfants_a_charge = models.PositiveSmallIntegerField('Enfants à charge', default=0)
    origine = models.CharField('Origine', max_length=10, choices=ORIGINES, default='SPONTANEE')
    coopte_par = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                   limit_choices_to=SALARIES, verbose_name='Coopté par')
    date_reception = models.DateField('Reçue le')
    etape = models.ForeignKey(EtapeRecrutement, on_delete=models.PROTECT, related_name='candidatures', editable=False,
                              verbose_name='Étape')
    statut = models.CharField('Statut', max_length=11, choices=STATUTS, default='EN_COURS', editable=False)
    motif_refus = models.CharField('Motif de refus', max_length=12, choices=MOTIFS_REFUS, blank=True, editable=False)
    motif_precision = models.CharField('Précision', max_length=200, blank=True, editable=False)
    # Proposition et décision d'embauche (§ 7.5.3)
    type_contrat = models.CharField('Contrat proposé', max_length=3, choices=Contrat.TYPES, blank=True, editable=False)
    date_fin_cdd = models.DateField('Terme du CDD', null=True, editable=False)
    mode_remuneration = models.CharField('Rémunération proposée', max_length=8, choices=Contrat.MODES, blank=True, editable=False)
    salaire_propose = models.DecimalField('Salaire proposé', max_digits=14, decimal_places=2, null=True, editable=False,
                                          help_text='Mensuel, ou taux de l\'heure pour une rémunération horaire.')
    essai_mois = models.PositiveSmallIntegerField('Période d\'essai (mois)', null=True, editable=False)
    date_prise_fonction = models.DateField('Prise de fonction', null=True, editable=False)
    salarie = models.OneToOneField(Tiers, null=True, on_delete=models.PROTECT, related_name='candidature', editable=False,
                                   verbose_name='Fiche employé')

    class Meta:
        verbose_name = 'Candidature'
        verbose_name_plural = 'Candidatures'
        ordering = ['-date_reception', '-id']

    def save(self, *args, **kwargs):
        if not self.etape_id:                         # une candidature reçue entre à la première étape
            self.etape = EtapeRecrutement.objects.filter(actif=True).first()
        super().save(*args, **kwargs)

    def clean(self):
        if self.demande_id and self.statut == 'EN_COURS' and self.demande.statut != 'OUVERTE':
            raise ValidationError({'demande': 'Une candidature se rattache à un poste ouvert : la demande de personnel doit être '
                                              'approuvée et le poste ouvert (RG-7.6).'})

    def note_moyenne(self):
        notes = [e.note for e in self.evaluations.all()]
        return (sum(notes) / len(notes)).quantize(Decimal('0.1')) if notes else None
    note_moyenne.short_description = 'Note moyenne (sur 20)'


class EvaluationCandidat(models.Model):
    """Entretien ou épreuve : la grille partagée des évaluateurs, avec leur note et leur avis motivé."""
    TYPES = [('TELEPHONIQUE', 'Entretien téléphonique'), ('PHYSIQUE', 'Entretien'), ('EPREUVE', 'Test ou mise en situation')]
    candidature = models.ForeignKey(Candidature, on_delete=models.CASCADE, related_name='evaluations')
    date = models.DateField('Date')
    type = models.CharField('Type', max_length=12, choices=TYPES, default='PHYSIQUE')
    evaluateur = models.CharField('Évaluateur', max_length=100)
    note = models.DecimalField('Note sur 20', max_digits=4, decimal_places=1,
                               validators=[MinValueValidator(0), MaxValueValidator(20)])
    avis = models.TextField('Avis motivé')

    class Meta:
        verbose_name = 'Évaluation'
        ordering = ['date', 'id']


class PriseDeFonction(models.Model):
    """§ 7.5.4 — l'arrivée du collaborateur recruté : ses démarches d'embauche et son intégration. Elle reste incomplète
    tant que le certificat d'aptitude de la visite médicale n'est pas au dossier (RG-7.7)."""
    candidature = models.OneToOneField(Candidature, on_delete=models.PROTECT, related_name='prise_de_fonction', editable=False)
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='prises_de_fonction', editable=False,
                                verbose_name='Collaborateur')
    contrat = models.ForeignKey(Contrat, on_delete=models.PROTECT, related_name='+', editable=False, verbose_name='Contrat')
    date_prise_fonction = models.DateField('Prise de fonction', editable=False)
    declaration_cnps = models.DateField('Déclaration à la CNPS (formulaire D1) faite le', null=True, blank=True)
    visite_medicale = models.DateField('Visite médicale d\'embauche passée le', null=True, blank=True,
                                       help_text='Avant la fin de la période d\'essai ; joignez le certificat d\'aptitude.')
    materiel = models.BooleanField('Matériel remis', default=False)
    acces = models.BooleanField('Accès aux applications ouverts', default=False)
    referent = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', limit_choices_to=SALARIES,
                                 verbose_name='Référent d\'intégration')
    plan_integration = models.TextField('Plan d\'intégration', blank=True, help_text='Parcours d\'accueil et premiers points d\'étape.')

    class Meta:
        verbose_name = 'Prise de fonction'
        verbose_name_plural = 'Prises de fonction'
        ordering = ['-date_prise_fonction', '-id']

    def __str__(self):
        return f'{self.salarie.nom} — {self.date_prise_fonction:%d/%m/%Y}'

    def clean(self):
        fin = self.contrat.fin_essai if self.contrat_id else None
        if self.visite_medicale and fin and self.visite_medicale > fin:
            raise ValidationError({'visite_medicale': f'La visite médicale d\'embauche a lieu avant la fin de la période d\'essai, '
                                                      f'le {fin:%d/%m/%Y} (RG-7.7).'})

    def echeance_cnps(self):
        from core.models import param
        return self.date_prise_fonction + timedelta(days=int(param('RECRUTEMENT_DELAI_CNPS')))
    echeance_cnps.short_description = 'Déclaration CNPS due le'

    def certificat(self):
        return PieceJointe.de(self).filter(type_piece='CERTIFICAT').exists()
    certificat.short_description = 'Certificat d\'aptitude au dossier'

    def manquants(self):
        """Démarches restant à accomplir, dans l'ordre du dossier."""
        etapes = [('Contrat en vigueur', self.contrat.statut != 'BROUILLON'), ('Déclaration CNPS', self.declaration_cnps),
                  ('Visite médicale d\'embauche', self.visite_medicale), ('Certificat d\'aptitude', self.certificat()),
                  ('Référent d\'intégration', self.referent_id)]
        return [libelle for libelle, fait in etapes if not fait]

    def complete(self):
        return not self.manquants()
    complete.short_description = 'Complète'

    def alertes(self):
        """Échéances dépassées ou proches : la déclaration CNPS, dans les huit jours ; la visite médicale, avant la fin
        de la période d'essai (RG-7.7)."""
        from core.models import param
        from .services import aujourd_hui
        jour, liste = aujourd_hui(), []
        if not self.declaration_cnps and jour > self.echeance_cnps():
            liste.append(f'Déclaration CNPS en retard (due le {self.echeance_cnps():%d/%m/%Y})')
        fin = self.contrat.fin_essai
        if fin and not self.visite_medicale:
            if jour > fin:
                liste.append(f'Visite médicale non passée : la période d\'essai a pris fin le {fin:%d/%m/%Y}')
            elif jour >= fin - timedelta(days=int(param('RECRUTEMENT_ALERTE_ESSAI'))):
                liste.append(f'Visite médicale à passer avant la fin de l\'essai, le {fin:%d/%m/%Y}')
        return liste


# ---------------------------------------------------------------- Formation et suivi de carrière (§ 7.6)

class Competence(models.Model):
    """Référentiel de compétences, par famille de métiers (§ 7.6.3) : il sert aux entretiens, aux formations et à
    l'évaluation des candidats."""
    TYPES = [('TECHNIQUE', 'Savoir-faire technique'), ('SECURITE', 'Sécurité et habilitation'), ('GESTION', 'Gestion et encadrement'),
             ('COMPORTEMENT', 'Savoir-être')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=120)
    famille = models.CharField('Famille de métiers', max_length=60, help_text='Atelier, Collecte, Logistique, Administration…')
    type = models.CharField('Type', max_length=12, choices=TYPES, default='TECHNIQUE')
    actif = models.BooleanField('Active', default=True)

    class Meta:
        verbose_name = 'Compétence'
        verbose_name_plural = 'Compétences'
        ordering = ['famille', 'code']

    def __str__(self):
        return self.libelle


class NiveauCompetence(models.Model):
    """Échelle des niveaux de compétence, du plus faible au plus élevé."""
    rang = models.PositiveSmallIntegerField('Rang', unique=True)
    libelle = models.CharField('Libellé', max_length=60)

    class Meta:
        verbose_name = 'Niveau de compétence'
        verbose_name_plural = 'Niveaux de compétence'
        ordering = ['rang']

    def __str__(self):
        return f'{self.rang} — {self.libelle}'


class ActionFormation(models.Model):
    """§ 7.6.1 — une action du plan de formation : son origine, ses bénéficiaires, son coût et son financement."""
    ORIGINES = [('ENTRETIEN', 'Entretien de carrière'), ('RESPONSABLE', 'Demande du responsable'),
                ('REGLEMENTAIRE', 'Obligation réglementaire ou de sécurité')]
    TYPES = [('INTERNE', 'Interne'), ('EXTERNE', 'Externe'), ('CERTIFIANTE', 'Certifiante'), ('SECURITE', 'Sécurité ou habilitation')]
    TRIMESTRES = [(1, '1er trimestre'), (2, '2e trimestre'), (3, '3e trimestre'), (4, '4e trimestre')]
    annee = models.PositiveSmallIntegerField('Année du plan')
    intitule = models.CharField('Intitulé', max_length=150)
    origine = models.CharField('Origine du besoin', max_length=13, choices=ORIGINES, default='RESPONSABLE')
    type = models.CharField('Type de formation', max_length=11, choices=TYPES, default='INTERNE')
    competence = models.ForeignKey(Competence, null=True, blank=True, on_delete=models.PROTECT, related_name='actions',
                                   verbose_name='Compétence développée')
    niveau_vise = models.ForeignKey(NiveauCompetence, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    verbose_name='Niveau visé', help_text='Atteint par chaque participant dont l\'acquis est validé (RG-7.8).')
    beneficiaires = models.ManyToManyField(Tiers, blank=True, related_name='actions_formation', limit_choices_to=SALARIES,
                                           verbose_name='Bénéficiaires désignés')
    postes = models.ManyToManyField(Poste, blank=True, related_name='actions_formation', verbose_name='Postes concernés',
                                    help_text='Tous les titulaires de ces postes : les opérateurs d\'atelier, par exemple.')
    entretien = models.ForeignKey('EntretienCarriere', null=True, blank=True, on_delete=models.SET_NULL, related_name='formations',
                                  verbose_name='Entretien à l\'origine')
    trimestre = models.PositiveSmallIntegerField('Période prévue', choices=TRIMESTRES, null=True, blank=True)
    cout_prevu = models.DecimalField('Coût prévu', max_digits=14, decimal_places=2, default=ZERO)
    centre_cout = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')}, verbose_name='Compte analytique')
    eligible_fdfp = models.BooleanField('Éligible au financement du FDFP', default=False)
    dossier_fdfp = models.CharField('Référence du dossier FDFP', max_length=40, blank=True)
    financement_demande = models.DecimalField('Financement demandé au FDFP', max_digits=14, decimal_places=2, default=ZERO)
    financement_obtenu = models.DecimalField('Financement obtenu du FDFP', max_digits=14, decimal_places=2, default=ZERO)
    annulee = models.BooleanField('Annulée', default=False)

    class Meta:
        verbose_name = 'Action de formation'
        verbose_name_plural = 'Plan de formation'
        ordering = ['-annee', 'trimestre', 'intitule']

    def __str__(self):
        return f'{self.intitule} ({self.annee})'

    def clean(self):
        erreurs = {}
        if self.financement_obtenu and not self.eligible_fdfp:
            erreurs['financement_obtenu'] = 'Seule une action éligible au FDFP en reçoit un financement.'
        if (self.niveau_vise_id is None) != (self.competence_id is None):
            erreurs['niveau_vise'] = 'Une compétence développée va avec le niveau visé, et réciproquement.'
        if erreurs:
            raise ValidationError(erreurs)

    def realisee(self):
        return self.sessions.filter(statut='VALIDEE').exists()
    realisee.short_description = 'Réalisée'

    def cout_reel(self):
        return sum((x.cout for x in self.sessions.exclude(statut='ANNULEE')), ZERO)
    cout_reel.short_description = 'Coût réel'


class SessionFormation(Document):
    """Écran 7.6.2 — une session de l'action : organisme, dates, séances, participants et leur résultat. Sa validation
    met à jour les compétences des participants dont l'acquis est validé (RG-7.8)."""
    SOUCHE = 'SFO'
    STATUTS = [('PLANIFIEE', 'Planifiée'), ('VALIDEE', 'Validée'), ('ANNULEE', 'Annulée')]
    action = models.ForeignKey(ActionFormation, on_delete=models.PROTECT, related_name='sessions', verbose_name='Action du plan',
                               limit_choices_to={'annulee': False})
    organisme = models.CharField('Organisme', max_length=120, help_text='Prestataire externe, ou « Interne ».')
    formateur = models.CharField('Formateur', max_length=100, blank=True)
    lieu = models.CharField('Lieu', max_length=100, blank=True)
    date_debut = models.DateField('Du')
    date_fin = models.DateField('Au')
    duree_heures = models.DecimalField('Durée (heures)', max_digits=6, decimal_places=1)
    cout = models.DecimalField('Coût réel', max_digits=14, decimal_places=2, default=ZERO)
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='PLANIFIEE', editable=False)
    validee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                    verbose_name='Validée par')

    class Meta:
        verbose_name = 'Session de formation'
        verbose_name_plural = 'Sessions de formation'
        ordering = ['-date_debut', '-id']

    def date_numerotation(self):
        return self.date_debut

    def clean(self):
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            raise ValidationError({'date_fin': 'La session ne peut pas finir avant d\'avoir commencé.'})


class SeanceFormation(models.Model):
    session = models.ForeignKey(SessionFormation, on_delete=models.CASCADE, related_name='seances')
    date = models.DateField('Date')
    heures = models.DecimalField('Heures', max_digits=4, decimal_places=1)

    class Meta:
        verbose_name = 'Séance'
        ordering = ['date']
        unique_together = [('session', 'date')]

    def __str__(self):
        return f'{self.date:%d/%m/%Y}'

    def clean(self):
        session = self.session
        if self.date and not session.date_debut <= self.date <= session.date_fin:
            raise ValidationError({'date': f'La séance a lieu pendant la session, du {session.date_debut:%d/%m/%Y} au '
                                           f'{session.date_fin:%d/%m/%Y}.'})


class Participant(models.Model):
    """Un participant de la session : sa présence séance par séance, son évaluation à chaud, son résultat."""
    RESULTATS = [('ATTENTE', 'En attente'), ('VALIDE', 'Validé'), ('NON_ACQUIS', 'Non acquis')]
    session = models.ForeignKey(SessionFormation, on_delete=models.CASCADE, related_name='participants')
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='formations_suivies', limit_choices_to=SALARIES,
                                verbose_name='Participant')
    resultat = models.CharField('Résultat', max_length=10, choices=RESULTATS, default='ATTENTE')
    satisfaction = models.PositiveSmallIntegerField('Satisfaction (1 à 5)', null=True, blank=True,
                                                    validators=[MinValueValidator(1), MaxValueValidator(5)])
    quiz = models.DecimalField('Quiz de validation (sur 20)', max_digits=4, decimal_places=1, null=True, blank=True,
                               validators=[MinValueValidator(0), MaxValueValidator(20)])
    attestation = models.CharField('Certificat ou attestation', max_length=80, blank=True,
                                   help_text='Référence du document délivré, joint à la session.')

    class Meta:
        verbose_name = 'Participant'
        ordering = ['salarie__nom']
        unique_together = [('session', 'salarie')]

    def __str__(self):
        return f'{self.salarie.nom} — {self.session}'

    def assiduite(self):
        """(séances suivies, séances de la session)."""
        return self.presences.filter(present=True).count(), self.session.seances.count()

    def presence(self):
        suivies, seances = self.assiduite()
        return f'{suivies} / {seances}' if seances else '—'
    presence.short_description = 'Séances suivies'


class Presence(models.Model):
    seance = models.ForeignKey(SeanceFormation, on_delete=models.CASCADE, related_name='presences')
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE, related_name='presences')
    present = models.BooleanField('Présent', default=False)

    class Meta:
        unique_together = [('seance', 'participant')]


class EntretienCarriere(Document):
    """Écran 7.6.3 — entretien de carrière : auto-évaluation du collaborateur, évaluation de son responsable, niveaux
    de compétence, objectifs et formations. Six mois après la prise de fonction, six mois plus tard, puis chaque année
    (RG-7.9)."""
    SOUCHE = 'ENT'
    TYPES = [('SIX_MOIS', 'Premier entretien — six mois'), ('UN_AN', 'Second entretien — un an'), ('ANNUEL', 'Entretien annuel')]
    STATUTS = [('A_REALISER', 'À réaliser'), ('REALISE', 'Réalisé'), ('ANNULE', 'Annulé')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='entretiens', limit_choices_to=SALARIES,
                                verbose_name='Collaborateur')
    rang = models.PositiveSmallIntegerField('Rang', editable=False)
    type = models.CharField('Type', max_length=8, choices=TYPES, editable=False)
    echeance = models.DateField('Échéance', editable=False)
    responsable = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', limit_choices_to=SALARIES,
                                    verbose_name='Conduit par')
    auto_evaluation = models.TextField('Auto-évaluation', blank=True, editable=False)
    evaluation = models.TextField('Évaluation du responsable', blank=True)
    note_globale = models.DecimalField('Note globale', max_digits=3, decimal_places=1, null=True, blank=True)
    objectifs = models.TextField('Objectifs et plan de développement', blank=True)
    date_realisation = models.DateField('Réalisé le', null=True, editable=False)
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default='A_REALISER', editable=False)

    class Meta:
        verbose_name = 'Entretien de carrière'
        verbose_name_plural = 'Entretiens de carrière'
        ordering = ['echeance', 'id']
        unique_together = [('salarie', 'rang')]

    def date_numerotation(self):
        return self.echeance

    def clean(self):
        from core.models import param
        echelle = param('ENTRETIEN_ECHELLE')
        if self.note_globale is not None and not 0 <= self.note_globale <= echelle:
            raise ValidationError({'note_globale': f'La note globale se donne de 0 à {echelle:.0f}.'})


class EvaluationCompetence(models.Model):
    """Niveau atteint pour une compétence, évalué pendant l'entretien : il met à jour la fiche de compétences."""
    entretien = models.ForeignKey(EntretienCarriere, on_delete=models.CASCADE, related_name='competences')
    competence = models.ForeignKey(Competence, on_delete=models.PROTECT, related_name='+', limit_choices_to={'actif': True},
                                   verbose_name='Compétence')
    niveau = models.ForeignKey(NiveauCompetence, on_delete=models.PROTECT, related_name='+', verbose_name='Niveau atteint')
    commentaire = models.CharField('Commentaire', max_length=200, blank=True)

    class Meta:
        verbose_name = 'Compétence évaluée'
        ordering = ['competence__famille', 'competence__code']
        unique_together = [('entretien', 'competence')]


class CompetenceSalarie(models.Model):
    """Historique des niveaux de compétence d'un collaborateur : le plus récent fait foi (fiche de compétences)."""
    ORIGINES = [('FORMATION', 'Formation validée'), ('ENTRETIEN', 'Entretien de carrière'), ('SAISIE', 'Saisie du service RH')]
    salarie = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='competences', limit_choices_to=SALARIES,
                                verbose_name='Collaborateur')
    competence = models.ForeignKey(Competence, on_delete=models.PROTECT, related_name='niveaux', verbose_name='Compétence')
    niveau = models.ForeignKey(NiveauCompetence, on_delete=models.PROTECT, related_name='+', verbose_name='Niveau')
    date = models.DateField('Date')
    origine = models.CharField('Origine', max_length=9, choices=ORIGINES, default='SAISIE')
    session = models.ForeignKey(SessionFormation, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                verbose_name='Session')
    entretien = models.ForeignKey(EntretienCarriere, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
                                  verbose_name='Entretien')

    class Meta:
        verbose_name = 'Niveau de compétence du collaborateur'
        verbose_name_plural = 'Fiche de compétences'
        ordering = ['-date', '-id']
