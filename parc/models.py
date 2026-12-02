"""Module 11 — gestion du parc automobile : fiche véhicule (§ 11.1), documents réglementaires (§ 11.4), carburant (§ 11.3).

Un véhicule est aussi un équipement du module 10 (niveau « véhicule ») : ses compteurs, ses plans d'entretien sur
kilométrage ou heures-moteur (RG-11.1), ses ordres de travail et leurs coûts y vivent, et l'atelier interne les exécute
avec la même logique que pour les machines.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction

from core.models import ZERO, Article, CentreCout, Document, Tiers, Usine, ZoneCollecte, arrondi
from maintenance.models import CRITICITES, Compteur, Equipement, quantite

SALARIES = {'type': 'SALARIE'}
FOURNISSEURS = {'type': 'FRAIS_GENERAUX'}
TYPES = [('CAMION', 'Camion'), ('4X4', 'Véhicule 4×4'), ('VL', 'Véhicule léger'), ('CHARIOT', 'Chariot élévateur'),
         ('CHARGEUR', 'Chargeur'), ('ENGIN', 'Engin de cour')]
ENGINS = ('CHARIOT', 'CHARGEUR', 'ENGIN')
CATEGORIES = [('COLLECTE', 'Collecte du fond de tasse'), ('LIAISON', 'Liaison'), ('MANUTENTION', 'Manutention usine'),
              ('COUR', 'Cour')]
COMPTEURS = [('KM', 'Kilomètres'), ('HEURES', 'Heures-moteur')]


def normaliser(immatriculation):
    """« 4521 JK 01 », « 4521JK01 » et « 4521-jk-01 » désignent le même véhicule."""
    return ''.join(c for c in immatriculation.upper() if c.isalnum())


# ---------------------------------------------------------------- Fiche véhicule (§ 11.1)

class Vehicule(models.Model):
    """Écran 11.1 — fiche véhicule : identité, usage, compteur, capacité, conducteur titulaire, immobilisation et centre de
    coûts. Les documents réglementaires, les pleins et l'historique d'entretien s'y rattachent."""
    immatriculation = models.CharField('Immatriculation', max_length=20, unique=True)
    type = models.CharField('Type', max_length=8, choices=TYPES)
    categorie = models.CharField('Catégorie d\'usage', max_length=11, choices=CATEGORIES)
    marque = models.CharField('Marque', max_length=60, blank=True)
    modele = models.CharField('Modèle', max_length=60, blank=True)
    numero_chassis = models.CharField('N° de châssis', max_length=40, blank=True)
    annee = models.PositiveSmallIntegerField('Année de mise en circulation', null=True, blank=True)
    compteur = models.CharField('Compteur', max_length=6, choices=COMPTEURS, default='KM',
                                help_text='Kilométrage, ou heures-moteur pour un engin : base de l\'entretien et du coût de revient.')
    capacite = models.DecimalField('Capacité (t)', max_digits=6, decimal_places=2, null=True, blank=True,
                                   help_text='Charge utile d\'un camion, capacité de levage d\'un engin.')
    carburant = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+', verbose_name='Carburant',
                                  limit_choices_to={'famille__code': 'CARBURANT'}, help_text='Article sorti de la cuve pour ses pleins.')
    reservoir = models.DecimalField('Réservoir (L)', max_digits=6, decimal_places=1, null=True, blank=True)
    consommation_reference = models.DecimalField(
        'Consommation de référence', max_digits=6, decimal_places=2, null=True, blank=True,
        help_text='L/100 km, ou L/h pour un engin : au-delà de la tolérance, un plein est signalé en dérive.')
    usine = models.ForeignKey(Usine, on_delete=models.PROTECT, related_name='vehicules', verbose_name='Site de rattachement')
    centre_cout = models.ForeignKey(CentreCout, on_delete=models.PROTECT, related_name='vehicules', verbose_name='Centre de coûts',
                                    limit_choices_to={'type__in': ('PRINCIPAL', 'INDIRECT')})
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte habituelle', help_text='Imputation de ses pleins, sauf zone indiquée au plein.')
    immobilisation = models.ForeignKey('immobilisations.Immobilisation', null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='vehicules', verbose_name='Immobilisation (module 3)')
    criticite = models.CharField('Criticité', max_length=10, choices=CRITICITES, default='IMPORTANT',
                                 help_text='Oriente la priorité de ses réparations.')
    conducteur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='vehicules_titulaire',
                                   limit_choices_to=SALARIES, verbose_name='Conducteur titulaire')
    actif = models.BooleanField('En service', default=True)
    equipement = models.OneToOneField(Equipement, null=True, on_delete=models.PROTECT, related_name='vehicule', editable=False,
                                      verbose_name='Équipement (maintenance)')

    class Meta:
        verbose_name = 'Véhicule'
        verbose_name_plural = 'Véhicules et engins'
        ordering = ['immatriculation']

    def __str__(self):
        return f'{self.immatriculation} — {self.designation()}'

    def designation(self):
        return ' '.join(p for p in (self.get_type_display(), self.marque, self.modele) if p)
    designation.short_description = 'Désignation'

    def unite(self):
        return 'h' if self.compteur == 'HEURES' else 'km'

    def engin(self):
        return self.type in ENGINS

    def clean(self):
        erreurs = {}
        self.immatriculation = (self.immatriculation or '').strip().upper()
        homonyme = Equipement.objects.filter(code=self.immatriculation[:20]).exclude(pk=self.equipement_id).first()
        if homonyme is not None:
            erreurs['immatriculation'] = ('Un véhicule porte déjà cette immatriculation.' if homonyme.niveau == 'VEHICULE'
                                          else 'Ce code est déjà celui d\'un équipement du parc industriel.')
        for champ, message in (('capacite', 'La capacité est positive.'), ('reservoir', 'Le réservoir est positif.'),
                               ('consommation_reference', 'La consommation de référence est positive.')):
            if getattr(self, champ) is not None and getattr(self, champ) <= 0:
                erreurs[champ] = message
        if erreurs:
            raise ValidationError(erreurs)

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.immatriculation = (self.immatriculation or '').strip().upper()    # aussi pour une fiche créée hors formulaire
        ancien = Vehicule.objects.filter(pk=self.pk).values_list('conducteur_id', flat=True).first() if self.pk else None
        e = self.equipement or Equipement(niveau='VEHICULE')
        e.code, e.designation = self.immatriculation[:20], self.designation()[:120]
        e.usine_id, e.centre_cout_id, e.immobilisation_id, e.criticite = self.usine_id, self.centre_cout_id, self.immobilisation_id, self.criticite
        e.marque, e.modele, e.numero_serie, e.annee_mise_en_service = self.marque, self.modele, self.numero_chassis, self.annee
        e.capacite, e.actif = f'{quantite(self.capacite)} t' if self.capacite else '', self.actif
        e.save()
        self.equipement = e
        super().save(*args, **kwargs)
        Compteur.objects.get_or_create(equipement=e, type=self.compteur)
        if ancien != self.conducteur_id:
            self._changer_de_titulaire()

    def _changer_de_titulaire(self):
        from maintenance.services import aujourd_hui
        jour = aujourd_hui()
        for t in self.titularites.filter(fin__isnull=True):
            t.fin = max(t.debut, jour - timedelta(days=1))
            t.save()
        if self.conducteur_id:
            Titularite.objects.create(vehicule=self, conducteur_id=self.conducteur_id, debut=jour)

    def compteur_principal(self):
        return self.equipement.compteurs.get(type=self.compteur)

    def releve(self):
        return self.compteur_principal().valeur()

    def releve_affiche(self):
        dernier = self.compteur_principal().dernier()
        return f'{quantite(dernier.valeur)} {self.unite()}' if dernier else '—'
    releve_affiche.short_description = 'Dernier relevé'

    def consommation_affichee(self):
        from parc.indicateurs import unite_conso
        if self.consommation_reference is None:
            return '—'
        return f'{quantite(self.consommation_reference)} {unite_conso(self)}'
    consommation_affichee.short_description = 'Consommation de référence'

    # Documents réglementaires (§ 11.4)
    def types_requis(self):
        concernes = ('TOUS', 'ENGINS' if self.engin() else 'ROUTIERS')
        return TypeDocument.objects.filter(actif=True, concerne__in=concernes)

    def documents_en_vigueur(self):
        """Le document le plus récent de chaque type : la dernière échéance, ou le dernier enregistré sans échéance."""
        retenus = {}
        for d in self.documents.select_related('type').order_by('type__code', 'date_echeance', 'id'):
            retenus[d.type_id] = d
        return sorted(retenus.values(), key=lambda d: d.type.code)

    def non_conformites(self, jour=None):
        """Documents obligatoires manquants ou échus : ils bloquent l'affectation du véhicule (§ 11.4)."""
        from maintenance.services import aujourd_hui
        jour = jour or aujourd_hui()
        en_vigueur = {d.type_id: d for d in self.documents_en_vigueur()}
        problemes = []
        for t in self.types_requis().filter(obligatoire=True).order_by('libelle'):
            d = en_vigueur.get(t.pk)
            if d is None:
                problemes.append(f'{t.libelle} : à fournir')
            elif t.a_echeance and d.date_echeance < jour:
                problemes.append(f'{t.libelle} : échéance du {d.date_echeance:%d/%m/%Y} dépassée')
        return problemes

    def conforme(self, jour=None):
        return not self.non_conformites(jour)
    conforme.short_description = 'Conforme'
    conforme.boolean = True

    def etat(self):
        if not self.actif:
            return 'Hors parc'
        if self.equipement.etat() == 'À l\'arrêt':
            return 'Immobilisé'
        return 'Disponible' if self.conforme() else 'Non conforme'
    etat.short_description = 'État'


class Titularite(models.Model):
    """Historique des conducteurs titulaires d'un véhicule."""
    vehicule = models.ForeignKey(Vehicule, on_delete=models.CASCADE, related_name='titularites')
    conducteur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='+', verbose_name='Conducteur')
    debut = models.DateField('Du')
    fin = models.DateField('Au', null=True, blank=True)

    class Meta:
        verbose_name = 'Conducteur titulaire'
        verbose_name_plural = 'Conducteurs titulaires'
        ordering = ['-debut', '-id']


# ---------------------------------------------------------------- Documents réglementaires (§ 11.4)

class TypeDocument(models.Model):
    CONCERNE = [('TOUS', 'Tous les véhicules et engins'), ('ROUTIERS', 'Véhicules routiers'), ('ENGINS', 'Engins')]
    code = models.CharField('Code', max_length=20, unique=True)
    libelle = models.CharField('Libellé', max_length=100)
    concerne = models.CharField('Concerne', max_length=8, choices=CONCERNE, default='TOUS')
    a_echeance = models.BooleanField('À échéance', default=True, help_text='Une carte grise n\'en a pas ; une assurance, oui.')
    obligatoire = models.BooleanField('Obligatoire', default=True,
                                      help_text='Manquant ou échu, il rend le véhicule non conforme et bloque son affectation.')
    delai_alerte = models.PositiveSmallIntegerField('Alerte (jours avant l\'échéance)', default=30)
    actif = models.BooleanField('Actif', default=True)

    class Meta:
        verbose_name = 'Type de document réglementaire'
        verbose_name_plural = 'Types de documents réglementaires'
        ordering = ['libelle']

    def __str__(self):
        return self.libelle


class DocumentVehicule(models.Model):
    vehicule = models.ForeignKey(Vehicule, on_delete=models.CASCADE, related_name='documents', verbose_name='Véhicule')
    type = models.ForeignKey(TypeDocument, on_delete=models.PROTECT, related_name='documents', verbose_name='Document',
                             limit_choices_to={'actif': True})
    numero = models.CharField('Numéro', max_length=40, blank=True)
    delivre_par = models.CharField('Délivré par', max_length=100, blank=True, help_text='Assureur, centre de contrôle, administration…')
    date_debut = models.DateField('Valable du', null=True, blank=True)
    date_echeance = models.DateField('Échéance', null=True, blank=True)
    montant = models.DecimalField('Coût (devise de la société)', max_digits=14, decimal_places=2, default=ZERO,
                                  help_text='Prime, taxe ou redevance : réparti sur la période de validité dans le coût de revient.')

    class Meta:
        verbose_name = 'Document réglementaire'
        verbose_name_plural = 'Documents réglementaires'
        ordering = ['type__libelle', '-date_echeance', '-id']

    def __str__(self):
        return f'{self.type} — {self.vehicule.immatriculation}'

    def clean(self):
        erreurs = {}
        if self.type_id and self.type.a_echeance and not self.date_echeance:
            erreurs['date_echeance'] = 'Indiquez l\'échéance de ce document.'
        if self.date_debut and self.date_echeance and self.date_echeance < self.date_debut:
            erreurs['date_echeance'] = 'L\'échéance suit le début de validité.'
        if self.montant is not None and self.montant < 0:
            erreurs['montant'] = 'Le coût ne peut pas être négatif.'
        elif self.montant and self.type_id and self.type.a_echeance and not self.date_debut:
            erreurs['date_debut'] = 'Indiquez le début de validité : le coût du document se répartit jusqu\'à son échéance.'
        if erreurs:
            raise ValidationError(erreurs)

    def statut(self, jour=None):
        from maintenance.services import aujourd_hui
        if not self.type.a_echeance or not self.date_echeance:
            return 'Sans échéance'
        reste = (self.date_echeance - (jour or aujourd_hui())).days
        if reste < 0:
            return 'Échu'
        return 'À renouveler' if reste < self.type.delai_alerte else 'Valide'
    statut.short_description = 'Statut'

    def cout_sur(self, debut, fin):
        """Le coût du document au prorata des jours de validité compris dans la période."""
        if not self.montant or not (self.date_debut and self.date_echeance):
            return ZERO
        jours = max((min(fin, self.date_echeance) - max(debut, self.date_debut)).days + 1, 0)
        return arrondi(Decimal(self.montant) * jours / ((self.date_echeance - self.date_debut).days + 1))


# ---------------------------------------------------------------- Carburant (§ 11.3)

class Plein(Document):
    """Écran 11.3 — un plein ou une dotation de carburant : à la cuve de l'usine (une sortie de stock), à la carte ou au bon
    d'une compagnie pétrolière (rapproché de son relevé), ou payé par le conducteur (note de frais)."""
    SOUCHE = 'PLN'
    SOURCES = [('CUVE', 'Cuve de l\'usine (stock)'), ('CARTE', 'Carte carburant'), ('BON', 'Bon carburant'),
               ('ESPECES', 'Espèces (note de frais)')]
    STATION = ('CARTE', 'BON')
    STATUTS = [('SAISI', 'À valider'), ('VALIDE', 'Validé')]
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name='pleins', verbose_name='Véhicule',
                                 limit_choices_to={'actif': True})
    date = models.DateField('Date')
    compteur = models.DecimalField('Compteur au plein', max_digits=10, decimal_places=1, help_text='Kilométrage ou heures-moteur.')
    quantite = models.DecimalField('Quantité (L)', max_digits=8, decimal_places=2)
    complet = models.BooleanField('Plein complet', default=True, help_text='Base de la consommation : d\'un plein complet au suivant.')
    source = models.CharField('Source', max_length=7, choices=SOURCES, default='CUVE')
    fournisseur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+', limit_choices_to=FOURNISSEURS,
                                    verbose_name='Station ou compagnie pétrolière')
    carte = models.CharField('N° de carte ou de bon', max_length=30, blank=True)
    prix_unitaire = models.DecimalField('Prix au litre', max_digits=10, decimal_places=2, null=True, blank=True,
                                        help_text='À la cuve : le coût moyen du stock, calculé à la validation.')
    montant = models.DecimalField('Montant (devise de la société)', max_digits=14, decimal_places=2, default=ZERO, editable=False)
    conducteur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+', limit_choices_to=SALARIES,
                                   verbose_name='Conducteur')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte', help_text='Vide : la zone habituelle du véhicule.')
    sortie = models.ForeignKey('achats.SortieStock', null=True, on_delete=models.PROTECT, related_name='pleins', editable=False,
                               verbose_name='Bon de sortie de la cuve')
    statut = models.CharField('Statut', max_length=6, choices=STATUTS, default='SAISI', editable=False)
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False,
                                  verbose_name='Validé par')

    class Meta:
        verbose_name = 'Plein de carburant'
        verbose_name_plural = 'Pleins de carburant'
        ordering = ['-date', '-id']


class ReleveCarburant(Document):
    """Relevé des pleins à la carte ou au bon envoyé par la compagnie pétrolière : rapproché des pleins saisis, il devient la
    facture du fournisseur."""
    SOUCHE = 'RCB'
    STATUTS = [('A_RAPPROCHER', 'À rapprocher'), ('RAPPROCHE', 'Rapproché — à facturer'), ('FACTURE', 'Facturé')]
    fournisseur = models.ForeignKey(Tiers, on_delete=models.PROTECT, related_name='+', limit_choices_to=FOURNISSEURS,
                                    verbose_name='Compagnie pétrolière')
    reference = models.CharField('N° du relevé (facture)', max_length=60)
    date = models.DateField('Date du relevé')
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default='A_RAPPROCHER', editable=False)
    facture = models.ForeignKey('compta.FactureFournisseur', null=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                verbose_name='Facture fournisseur')

    class Meta:
        verbose_name = 'Relevé de carte carburant'
        verbose_name_plural = 'Relevés de cartes carburant'
        ordering = ['-date', '-id']

    def total(self):
        return sum((l.montant for l in self.lignes.all()), ZERO)
    total.short_description = 'Total (devise de la société)'


class LigneReleve(models.Model):
    releve = models.ForeignKey(ReleveCarburant, on_delete=models.CASCADE, related_name='lignes')
    date = models.DateField('Date')
    immatriculation = models.CharField('Immatriculation', max_length=20)
    carte = models.CharField('Carte', max_length=30, blank=True)
    quantite = models.DecimalField('Quantité (L)', max_digits=8, decimal_places=2)
    montant = models.DecimalField('Montant (devise de la société)', max_digits=14, decimal_places=2)
    plein = models.OneToOneField(Plein, null=True, blank=True, on_delete=models.SET_NULL, related_name='ligne_releve', editable=False,
                                 verbose_name='Plein rapproché')

    class Meta:
        ordering = ['date', 'id']

    def ecart(self):
        return self.montant - self.plein.montant if self.plein_id else None
    ecart.short_description = 'Écart (devise de la société)'


# ---------------------------------------------------------------- Affectations et missions (§ 11.5)

class Affectation(Document):
    """Écran 11.5 — affectation d'un conducteur et d'un véhicule à une mission : tournée de collecte, livraison interne,
    transfert vers le port. Une tournée peut aussi être confiée à un transporteur (RG-11.4) : elle suit alors le circuit
    des achats, et sa clôture vaut réception de la prestation."""
    SOUCHE = 'AFF'
    MODES = [('PROPRE', 'Camion en propre'), ('EXTERNE', 'Confiée à un transporteur')]
    MISSIONS = [('COLLECTE', 'Tournée de collecte'), ('LIVRAISON', 'Livraison interne'), ('PORT', 'Transfert vers le port'),
                ('AUTRE', 'Autre mission')]
    STATUTS = [('PLANIFIEE', 'Planifiée'), ('EN_COURS', 'En cours'), ('TERMINEE', 'Terminée'), ('ANNULEE', 'Annulée')]
    mode = models.CharField('Réalisation', max_length=7, choices=MODES, default='PROPRE')
    type_mission = models.CharField('Mission', max_length=9, choices=MISSIONS, default='COLLECTE')
    destination = models.CharField('Destination', max_length=150)
    itineraire = models.TextField('Itinéraire', blank=True)
    vehicule = models.ForeignKey(Vehicule, null=True, blank=True, on_delete=models.PROTECT, related_name='affectations',
                                 verbose_name='Véhicule')
    conducteur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='affectations_parc',
                                   limit_choices_to=SALARIES, verbose_name='Conducteur')
    zone = models.ForeignKey(ZoneCollecte, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                             verbose_name='Zone de collecte')
    beneficiaire = models.ForeignKey(CentreCout, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     limit_choices_to={'type': 'PRINCIPAL'}, verbose_name='Centre bénéficiaire',
                                     help_text='Le centre principal qui reçoit les kilomètres du véhicule (unités d\'œuvre) ; '
                                               'vide : celui de la zone de collecte.')
    depart_prevu = models.DateTimeField('Départ prévu')
    retour_prevu = models.DateTimeField('Retour prévu')
    depart_reel = models.DateTimeField('Départ réel', null=True, editable=False)
    retour_reel = models.DateTimeField('Retour réel', null=True, editable=False)
    km_depart = models.DecimalField('Compteur au départ', max_digits=12, decimal_places=1, null=True, editable=False)
    km_retour = models.DecimalField('Compteur au retour', max_digits=12, decimal_places=1, null=True, editable=False)
    statut = models.CharField('Statut', max_length=9, choices=STATUTS, default='PLANIFIEE', editable=False)
    # Tournée confiée à un transporteur (RG-11.4, § 11.2.1)
    prestataire = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    limit_choices_to=FOURNISSEURS, verbose_name='Transporteur',
                                    help_text='Pressenti : l\'appel d\'offres peut en retenir un autre.')
    camion_externe = models.CharField('Camion du transporteur', max_length=30, blank=True)
    article = models.ForeignKey(Article, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                limit_choices_to={'type_achat': 'SERVICE'}, verbose_name='Prestation de transport')
    cotation = models.DecimalField('Cotation initiale (HT)', max_digits=14, decimal_places=2, null=True, blank=True,
                                   help_text='Le prix annoncé par le transporteur pressenti, que l\'appel d\'offres met en concurrence.')
    contrat = models.ForeignKey('maintenance.ContratMaintenance', null=True, blank=True, on_delete=models.PROTECT,
                                related_name='affectations', verbose_name='Contrat-cadre')
    commande = models.ForeignKey('achats.CommandeAchat', null=True, on_delete=models.PROTECT, related_name='affectations',
                                 editable=False, verbose_name='Commande')
    ordre_mission = models.OneToOneField('rh.OrdreMission', null=True, on_delete=models.PROTECT, related_name='affectation_parc',
                                         editable=False, verbose_name='Ordre de mission')

    class Meta:
        verbose_name = 'Affectation'
        verbose_name_plural = 'Affectations et missions'
        ordering = ['-depart_prevu', '-id']

    def date_numerotation(self):
        from django.utils import timezone
        return timezone.localtime(self.depart_prevu).date() if self.depart_prevu else None

    def clean(self):
        erreurs = {}
        if self.depart_prevu and self.retour_prevu and self.retour_prevu < self.depart_prevu:
            erreurs['retour_prevu'] = 'Le retour prévu suit le départ.'
        if self.mode == 'PROPRE':
            if not self.vehicule_id:
                erreurs['vehicule'] = 'Indiquez le véhicule de la mission.'
            if not self.conducteur_id:
                erreurs['conducteur'] = 'Indiquez le conducteur.'
        else:
            if self.vehicule_id or self.conducteur_id:
                erreurs['vehicule'] = 'Une tournée confiée à un transporteur n\'engage ni véhicule ni conducteur de la flotte.'
            if not self.article_id and not self.contrat_id:
                erreurs['article'] = 'Indiquez la prestation de transport à commander, ou le contrat-cadre du transporteur.'
        if self.cotation is not None and self.cotation <= 0:
            erreurs['cotation'] = 'La cotation est un montant positif.'
        elif self.cotation is not None and not self.prestataire_id:
            erreurs['prestataire'] = 'Indiquez le transporteur pressenti dont la cotation est saisie.'
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        if self.beneficiaire_id is None and self.zone_id is not None:      # par défaut, le centre de la zone de collecte
            self.beneficiaire = CentreCout.objects.filter(type='PRINCIPAL', zone_id=self.zone_id, actif=True).order_by('code').first()
        super().save(*args, **kwargs)

    def unite(self):
        return self.vehicule.unite() if self.vehicule_id else 'km'

    def distance(self):
        return self.km_retour - self.km_depart if self.km_retour is not None and self.km_depart is not None else None
    distance.short_description = 'Parcouru'

    def parcouru(self):
        distance = self.distance()
        return f'{quantite(distance)} {self.unite()}' if distance is not None else '—'
    parcouru.short_description = 'Parcouru'

    def demande_achat(self):
        """La demande d'achat de la tournée confiée (retirée si la tournée est annulée)."""
        return self.demandes_achat.order_by('-id').first()
    demande_achat.short_description = 'Demande d\'achat'


class Incident(models.Model):
    """Accident ou sinistre (RG-11.5) : rattaché à la fois à l'affectation, au véhicule et au conducteur."""
    NATURES = [('ACCIDENT', 'Accident'), ('SINISTRE', 'Sinistre (vol, incendie, dégât)'), ('PANNE', 'Panne en mission'),
               ('AUTRE', 'Autre incident')]
    affectation = models.ForeignKey(Affectation, null=True, blank=True, on_delete=models.PROTECT, related_name='incidents',
                                    verbose_name='Affectation')
    vehicule = models.ForeignKey(Vehicule, null=True, blank=True, on_delete=models.PROTECT, related_name='incidents',
                                 verbose_name='Véhicule', help_text='Vide : celui de l\'affectation.')
    conducteur = models.ForeignKey(Tiers, null=True, blank=True, on_delete=models.PROTECT, related_name='+', limit_choices_to=SALARIES,
                                   verbose_name='Conducteur', help_text='Vide : celui de l\'affectation.')
    date = models.DateTimeField('Survenu le')
    nature = models.CharField('Nature', max_length=8, choices=NATURES, default='ACCIDENT')
    lieu = models.CharField('Lieu', max_length=150, blank=True)
    description = models.TextField('Circonstances et dégâts')
    tiers_implique = models.CharField('Tiers impliqué', max_length=150, blank=True)
    declaration = models.CharField('N° de déclaration (assurance, constat)', max_length=50, blank=True)
    cout_estime = models.DecimalField('Coût estimé (devise de la société)', max_digits=14, decimal_places=2, null=True, blank=True)
    demande = models.ForeignKey('maintenance.DemandeIntervention', null=True, on_delete=models.PROTECT, related_name='+', editable=False,
                                verbose_name='Demande d\'intervention')

    class Meta:
        verbose_name = 'Incident'
        verbose_name_plural = 'Incidents et sinistres'
        ordering = ['-date', '-id']

    def __str__(self):
        from django.utils import timezone
        sujet = self.vehicule.immatriculation if self.vehicule_id else (self.affectation.numero if self.affectation_id else '')
        return f'{self.get_nature_display()} du {timezone.localtime(self.date):%d/%m/%Y} — {sujet}'

    def clean(self):
        from maintenance.services import maintenant
        erreurs = {}
        if not self.vehicule_id and not self.affectation_id:
            erreurs['vehicule'] = 'Indiquez le véhicule concerné, ou l\'affectation au cours de laquelle l\'incident est survenu.'
        if self.date and self.date > maintenant():
            erreurs['date'] = 'Un incident ne se date pas dans le futur.'
        if self.cout_estime is not None and self.cout_estime < 0:
            erreurs['cout_estime'] = 'Le coût estimé ne peut pas être négatif.'
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        if self.affectation_id:                        # l'incident suit le véhicule et le conducteur de la mission
            self.vehicule_id = self.affectation.vehicule_id or self.vehicule_id
            self.conducteur_id = self.affectation.conducteur_id or self.conducteur_id
        super().save(*args, **kwargs)
