"""Écrans du module 10 — maintenance des engins et des machines."""
from django.db.models import Q
from django.utils import timezone

from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ADMIN, CDG, COMPTA, DG, LABO, MAG, MAGASIN, ACHATS, MAINT, P, PARC, PROD, RESP_MAINT
from core.models import Article, CentreCout, Tiers
from production.models import CentreCharge, PosteCharge
from . import contrats as ct
from . import services as s
from .models import (CauseDefaillance, ContratMaintenance, DemandeIntervention, Equipement, OrdreTravail, PieceCritique, PlanPreventif,
                     Technicien, TypeMaintenance)

G = 'Maintenance'
RESPONSABLES = [RESP_MAINT, ADMIN]
EQUIPE = [MAINT, RESP_MAINT, ADMIN]
LECTEURS = [PROD, CDG, DG]                               # la production suit ses machines, le contrôle de gestion les coûts
SIGNALEMENT = [PROD, LABO, MAG, MAINT, RESP_MAINT, PARC, ADMIN]     # qui signale une panne


def _types_qualification():
    return [('', 'Corrective (par défaut)')] + [(t.pk, t.libelle) for t in TypeMaintenance.objects.filter(
        actif=True, famille__in=('CORRECTIF', 'AMELIORATIF'))]


@enregistrer
class Equipements(Ressource):
    """Écran 10.1 — fiche machine : identité technique, place dans le parc, compteurs, plans et carnet de santé."""
    modele = Equipement
    slug = 'equipements'
    groupe = G
    titre = 'Parc d\'équipements'
    colonnes = ('code', 'designation', 'niveau', 'parent', 'usine', 'atelier', 'poste_charge', 'criticite', 'etat')
    recherche = ('code', 'designation', 'numero_serie', 'marque', 'modele')
    filtres = ('niveau', 'criticite', 'usine', 'actif')
    champs = ['code', 'designation', 'niveau', 'parent', 'usine', 'atelier', 'poste_charge', 'criticite', 'centre_cout',
              'numero_serie', 'marque', 'modele', 'puissance', 'capacite', 'annee_mise_en_service', 'immobilisation',
              'heures_requises_jour', 'actif']
    sections = [('Identification', ['code', 'designation', 'niveau', 'numero_serie', 'etat', 'actif']),
                ('Rattachement', ['chemin', 'parent', 'usine', 'atelier', 'poste_charge', 'centre_cout']),
                ('Caractéristiques techniques', ['marque', 'modele', 'puissance', 'capacite', 'annee_mise_en_service',
                                                 'heures_requises_jour']),
                ('Criticité et immobilisation', ['criticite', 'immobilisation'])]
    lignes = [
        Lignes('Compteurs', 'compteurs', ('type', 'valeur'), champs=['type'],
               actions=[Action('relever', 'Relever', s.relever, roles=EQUIPE,
                               champs=[('date', 'Date du relevé', 'date', True), ('valeur', 'Valeur relevée (cumul)', 'number', True)])]),
        Lignes('Sous-ensembles et machines rattachés', 'enfants', ('code', 'designation', 'niveau', 'criticite', 'etat'), ajout=False),
        Lignes('Plans de maintenance préventive', 'plans', ('libelle', 'type', 'frequence', 'echeance', 'duree_estimee', 'actif'),
               ajout=False),
    ]
    roles = RESPONSABLES
    lecteurs = EQUIPE + LECTEURS + [COMPTA]
    suppression = True
    pieces = True
    gabarit = 'maintenance/_equipement.html'

    def queryset(self, request):
        return Equipement.avec_etat(Equipement.objects.select_related('parent', 'usine', 'atelier', 'poste_charge', 'centre_cout'))

    def formulaire(self, form, request, obj):
        form.fields['niveau'].choices = [c for c in Equipement.NIVEAUX if c[0] != 'VEHICULE']   # un véhicule naît au parc automobile
        form.fields['parent'].queryset = Equipement.objects.filter(niveau__in=('LIGNE', 'MACHINE'), actif=True).exclude(
            pk=obj.pk if obj else None)
        form.fields['atelier'].queryset = CentreCharge.objects.select_related('usine')
        form.fields['poste_charge'].queryset = PosteCharge.objects.select_related('centre__usine')
        form.fields['centre_cout'].queryset = CentreCout.objects.filter(type__in=('PRINCIPAL', 'INDIRECT'), actif=True)

    def contexte(self, obj, request):
        from . import indicateurs as ind
        jour = s.aujourd_hui()
        ordres = OrdreTravail.objects.filter(equipement_id__in=obj.ids_descendants()).select_related('type', 'cause', 'technicien', 'equipement')
        return {'ordres': ordres[:30], 'arbitrage': ind.arbitrage(obj), 'photo': obj.photo(),
                'fiabilite': ind.fiabilite(obj, jour.replace(month=1, day=1), jour) if obj.niveau != 'LIGNE' else None,
                'pieces_critiques': obj.pieces_critiques.select_related('article')}


@enregistrer
class PlansPreventifs(Ressource):
    """Écran 10.3 — plan de maintenance préventive : opérations, périodicité ou seuil, gamme, pièces et durée (RG-10.1)."""
    modele = PlanPreventif
    slug = 'plans-preventifs'
    groupe = G
    colonnes = ('equipement', 'libelle', 'type', 'frequence', 'echeance', 'duree_estimee', 'actif')
    recherche = ('libelle', 'equipement__code', 'equipement__designation')
    filtres = ('type', 'actif')
    champs = ['equipement', 'libelle', 'type', 'periodicite', 'unite_periode', 'prochaine_echeance', 'compteur', 'intervalle',
              'prochain_seuil', 'avance', 'gamme', 'duree_estimee', 'actif']
    sections = [('Plan', ['equipement', 'libelle', 'type', 'actif']),
                ('Déclenchement', ['frequence', 'echeance', 'compteur', 'avance']),
                ('Gamme opératoire', ['gamme', 'duree_estimee'])]
    lignes = [Lignes('Pièces et consommables requis', 'pieces', ('article', 'quantite'), champs=['article', 'quantite']),
              Lignes('Ordres de travail générés', 'ordres', ('numero', 'date', 'date_prevue', 'technicien', 'statut'), ajout=False)]
    roles = RESPONSABLES
    lecteurs = EQUIPE + [CDG, DG]
    suppression = True

    def queryset(self, request):
        return PlanPreventif.objects.select_related('equipement', 'type', 'compteur')

    def formulaire(self, form, request, obj):
        form.fields['equipement'].queryset = Equipement.objects.filter(actif=True).exclude(niveau='LIGNE')


@enregistrer
class DemandesIntervention(Ressource):
    """Écran 10.5 — demande d'intervention corrective : le symptôme et l'urgence, qualifiés par le responsable maintenance."""
    modele = DemandeIntervention
    slug = 'demandes-intervention'
    groupe = G
    colonnes = ('numero', 'date', 'equipement', 'symptome', 'urgence', 'arret', 'emetteur', 'statut')
    recherche = ('numero', 'equipement__code', 'equipement__designation', 'symptome')
    filtres = ('statut', 'urgence', 'arret')
    periode = 'date'
    champs = ['equipement', 'date', 'symptome', 'urgence', 'arret']
    sections = [('Demande', ['numero', 'date', 'emetteur', 'equipement', 'urgence', 'arret', 'statut']),
                ('Symptôme', ['symptome']), ('Qualification', ['qualifie_par', 'ordre_travail', 'motif_rejet'])]
    actions = [
        Action('accepter', 'Convertir en ordre de travail', s.accepter, lambda d: d.statut == 'NOUVELLE', style='primaire', roles=RESPONSABLES,
               champs=[('type', 'Nature de l\'intervention', Choix(_types_qualification), False)]),
        Action('rejeter', 'Rejeter', s.rejeter, lambda d: d.statut == 'NOUVELLE', style='danger', roles=RESPONSABLES,
               champs=[('motif', 'Motif du rejet', 'text', True)]),
    ]
    roles = SIGNALEMENT
    lecteurs = LECTEURS

    def queryset(self, request):
        return DemandeIntervention.objects.select_related('equipement', 'emetteur', 'qualifie_par')

    def modifiable(self, obj):
        return obj.statut == 'NOUVELLE'

    def peut_modifier(self, obj, user):
        return obj.emetteur_id == user.pk or a_role(user, RESPONSABLES)

    def initial(self, request):
        return {'date': timezone.localtime(s.maintenant()).strftime('%Y-%m-%dT%H:%M'), **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['equipement'].queryset = Equipement.objects.filter(actif=True).exclude(niveau='LIGNE')

    def apres_enregistrement(self, obj, request):
        if obj.emetteur_id is None:
            obj.emetteur = request.user
            obj.save()


def _contrats_en_vigueur():
    jour = s.aujourd_hui()
    return [(c.pk, f'{c.numero} — {c.prestataire.nom} — {c.perimetre()} ({c.get_type_display().lower()})')
            for c in ContratMaintenance.objects.filter(statut='ACTIF', date_debut__lte=jour, date_fin__gte=jour, flotte=False)
            .exclude(equipement__niveau='VEHICULE').select_related('prestataire', 'equipement')]


def _contrats_flotte():
    """Contrats-cadres en vigueur des garages : de toute la flotte, ou d'un véhicule."""
    jour = s.aujourd_hui()
    return [(c.pk, f'{c.numero} — {c.prestataire.nom} — {c.perimetre()} ({c.tarif()})')
            for c in ContratMaintenance.objects.filter(statut='ACTIF', date_debut__lte=jour, date_fin__gte=jour)
            .filter(Q(flotte=True) | Q(equipement__niveau='VEHICULE')).select_related('prestataire', 'equipement')]


def _confier(ot, user=None, data=None):
    from parc.prestations import confier
    return confier(ot, user, data)


def _du_parc_seulement(user):
    """Ni de l'atelier, ni lecteur, ni de la comptabilité, ni des achats : le gestionnaire de flotte, qui ne voit de la
    maintenance que ses véhicules (les autres profils n'ont pas accès à ces écrans)."""
    return not a_role(user, EQUIPE + LECTEURS + [COMPTA, ACHATS])


def _prestations():
    return [(a.pk, f'{a.code} — {a.designation}') for a in Article.objects.filter(type_achat='SERVICE').order_by('code')]


def _prestataires():
    return [(t.pk, t.nom) for t in Tiers.objects.filter(type='FRAIS_GENERAUX', actif=True).order_by('nom')]


def _champs_ot(obj):
    if obj is not None and obj.statut in ('EN_COURS', 'TERMINE'):
        return ['technicien', 'debut', 'fin', 'arret_debut', 'arret_fin', 'cause', 'remede', 'observations']
    return ['equipement', 'type', 'priorite', 'description', 'duree_estimee', 'technicien', 'date_prevue', 'arret_prevu_debut',
            'arret_prevu_fin']


@enregistrer
class OrdresTravail(Ressource):
    """Écran 10.2 — ordre de travail préventif ou correctif : planification, exécution, pièces, temps, clôture."""
    modele = OrdreTravail
    slug = 'ordres-travail'
    groupe = G
    colonnes = ('numero', 'date', 'equipement', 'type', 'priorite', 'technicien', 'date_prevue', 'statut')
    recherche = ('numero', 'equipement__code', 'equipement__designation', 'description')
    filtres = ('statut', 'priorite', 'type', 'technicien')
    periode = 'date'
    champs = _champs_ot(None)
    sections = [('Ordre de travail', ['numero', 'date', 'equipement', 'equipement__chemin', 'type', 'priorite', 'origine', 'plan',
                                      'demande', 'statut']),
                ('Travaux à réaliser', ['description', 'duree_estimee']),
                ('Planification', ['technicien', 'date_prevue', 'arret_prevu_debut', 'arret_prevu_fin']),
                ('Exécution', ['debut', 'fin', 'duree_intervention', 'arret_debut', 'arret_fin', 'duree_arret', 'cause', 'remede',
                               'observations']),
                ('Sous-traitance', ['externe', 'prestataire', 'contrat', 'commande']),
                ('Coûts et clôture', ['heures_passees', 'cout_main_oeuvre', 'cout_pieces', 'cout_sous_traitance', 'cout_total', 'valide_par',
                                      'date_cloture'])]
    lignes = [
        Lignes('Pièces et consommables', 'pieces', ('article', 'quantite_prevue', 'quantite_sortie', 'reste'),
               champs=['article', 'quantite_prevue'], editable=lambda o: o.statut in ('A_PLANIFIER', 'PLANIFIE', 'EN_COURS', 'ATTENTE_PIECE')),
        Lignes('Temps passés', 'temps', ('date', 'technicien', 'heures', 'taux_horaire', 'cout'), champs=['technicien', 'date', 'heures'],
               editable=lambda o: o.statut in ('EN_COURS', 'TERMINE')),
        Lignes('Sorties du magasin', 'sorties', ('numero', 'date', 'entrepot', 'centre_cout', 'statut'), ajout=False),
        Lignes('Demandes d\'achat', 'demandes_achat', ('numero', 'date', 'objet', 'statut'), ajout=False),
    ]
    actions = [
        Action('planifier', 'Planifier', s.planifier, lambda o: o.statut in ('A_PLANIFIER', 'PLANIFIE'), style='primaire',
               roles=RESPONSABLES + [PARC]),
        Action('externaliser', 'Confier à un prestataire', ct.externaliser,
               lambda o: o.statut in ('A_PLANIFIER', 'PLANIFIE') and not o.externe and o.equipement.niveau != 'VEHICULE',
               roles=RESPONSABLES, champs=[('contrat', 'Sous contrat de maintenance', Choix(_contrats_en_vigueur), False),
                                           ('article', 'Sinon, prestation à mettre en concurrence', Choix(_prestations), False),
                                           ('prestataire', 'Prestataire pressenti', Choix(_prestataires), False)]),
        Action('confier', 'Confier à un garage (RG-11.2)', _confier,
               lambda o: o.equipement.niveau == 'VEHICULE' and not o.externe and o.statut in ('A_PLANIFIER', 'PLANIFIE', 'EN_COURS'),
               roles=RESPONSABLES + [PARC], champs=[('contrat', 'Sous contrat-cadre (commande d\'appel directe)', Choix(_contrats_flotte), False),
                                                    ('article', 'Sinon, prestation à acheter', Choix(_prestations), False),
                                                    ('prestataire', 'Garage pressenti', Choix(_prestataires), False),
                                                    ('cotation', 'Sa cotation initiale (HT)', 'number', False)]),
        Action('demarrer', 'Démarrer l\'intervention', s.demarrer, lambda o: o.statut == 'PLANIFIE', style='primaire', roles=EQUIPE + [PARC]),
        Action('sortir', 'Sortir les pièces du magasin', s.sortir_pieces, lambda o: o.statut == 'EN_COURS'),
        Action('verifier', 'Vérifier les pièces', s.verifier_pieces, lambda o: o.statut == 'ATTENTE_PIECE'),
        Action('terminer', 'Terminer l\'intervention', s.terminer, lambda o: o.statut == 'EN_COURS', style='primaire', roles=EQUIPE + [PARC]),
        Action('cloturer', 'Clôturer (validation technique)', s.cloturer, lambda o: o.statut == 'TERMINE', style='primaire',
               roles=RESPONSABLES + [PARC], champs=[('releve', 'Relevé du compteur à la remise en service', 'number', False)]),
        Action('reprendre', 'Renvoyer en exécution', s.reprendre, lambda o: o.statut == 'TERMINE', roles=RESPONSABLES + [PARC],
               champs=[('motif', 'Ce qui reste à faire', 'text', True)]),
        Action('annuler', 'Annuler', s.annuler, lambda o: o.statut in ('A_PLANIFIER', 'PLANIFIE', 'ATTENTE_PIECE'), style='danger',
               roles=RESPONSABLES + [PARC], champs=[('motif', 'Motif de l\'annulation', 'text', True)]),
    ]
    roles = EQUIPE
    lecteurs = LECTEURS + [COMPTA, PARC]

    def queryset(self, request):
        qs = OrdreTravail.objects.select_related('equipement', 'type', 'technicien', 'cause', 'plan', 'demande', 'contrat', 'prestataire',
                                                 'commande')
        return qs.filter(equipement__niveau='VEHICULE') if _du_parc_seulement(request.user) else qs

    def autorise(self, action, obj, user):
        """Le gestionnaire de flotte confie l'OT d'un véhicule à un garage, puis le conduit ; l'atelier garde les siens."""
        if not _du_parc_seulement(user):
            return True
        return obj.equipement.niveau == 'VEHICULE' if action.code == 'confier' else s.pilote_du_parc(user, obj)

    def champs_pour(self, obj):
        return _champs_ot(obj)

    def modifiable(self, obj):
        return obj.statut in OrdreTravail.OUVERTS

    def peut_modifier(self, obj, user):         # la planification au responsable, l'exécution à l'équipe
        return a_role(user, RESPONSABLES) or obj.statut in ('EN_COURS', 'TERMINE')

    def formulaire(self, form, request, obj):
        if 'equipement' in form.fields:                # une machine ou un sous-ensemble ; la visite d'un contrat garde sa ligne
            form.fields['equipement'].queryset = Equipement.objects.filter(
                Q(actif=True) & ~Q(niveau='LIGNE') | Q(pk=obj.equipement_id if obj else None))
        form.fields['technicien'].queryset = Technicien.objects.filter(actif=True)


@enregistrer
class PiecesCritiques(Ressource):
    """§ 10.8 — pièces de rechange critiques : stock minimum surveillé et réapprovisionnement par demande d'achat."""
    modele = PieceCritique
    slug = 'pieces-critiques'
    groupe = P
    colonnes = ('article', 'usine', 'stock_minimum', 'quantite_reappro')
    recherche = ('article__code', 'article__designation')
    filtres = ('usine',)
    champs = ['article', 'usine', 'stock_minimum', 'quantite_reappro', 'equipements']
    actions = [Action('reapprovisionner', 'Demander le réapprovisionnement', s.reapprovisionner, style='primaire', roles=RESPONSABLES)]
    roles = RESPONSABLES
    lecteurs = EQUIPE + [MAGASIN, ACHATS, CDG]
    suppression = True

    def formulaire(self, form, request, obj):
        form.fields['equipements'].queryset = Equipement.objects.filter(actif=True).exclude(niveau='LIGNE')


# ---------------------------------------------------------------- Paramétrage

@enregistrer
class Techniciens(Ressource):
    modele = Technicien
    slug = 'techniciens'
    groupe = P
    titre = 'Techniciens de maintenance'
    colonnes = ('nom', 'specialite', 'salarie', 'utilisateur', 'taux_horaire', 'actif')
    champs = ['nom', 'specialite', 'salarie', 'utilisateur', 'taux_horaire', 'actif']
    roles = [RESP_MAINT, CDG, ADMIN]
    lecteurs = EQUIPE

    def formulaire(self, form, request, obj):
        form.fields['salarie'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)


@enregistrer
class TypesMaintenance(Ressource):
    modele = TypeMaintenance
    slug = 'types-maintenance'
    groupe = P
    colonnes = ('code', 'libelle', 'famille', 'declencheur', 'objet', 'actif')
    champs = ['code', 'libelle', 'famille', 'declencheur', 'objet', 'actif']
    roles = RESPONSABLES
    lecteurs = EQUIPE


@enregistrer
class CausesDefaillance(Ressource):
    modele = CauseDefaillance
    slug = 'causes-defaillance'
    groupe = P
    colonnes = ('code', 'libelle', 'actif')
    champs = ['code', 'libelle', 'actif']
    roles = RESPONSABLES
    lecteurs = EQUIPE


@enregistrer
class ContratsMaintenance(Ressource):
    """Écran 10.6 — contrat d'un prestataire externe : périmètre, durée, coût forfaitaire ou à l'intervention, visites."""
    modele = ContratMaintenance
    slug = 'contrats-maintenance'
    groupe = G
    titre = 'Contrats de maintenance'
    pieces = True
    colonnes = ('numero', 'prestataire', 'objet', 'perimetre', 'tarif', 'date_debut', 'date_fin', 'prochaine_visite', 'statut')
    recherche = ('numero', 'prestataire__nom', 'objet', 'equipement__code', 'equipement__designation')
    filtres = ('statut', 'type')
    champs = ['prestataire', 'objet', 'equipement', 'flotte', 'date_debut', 'date_fin', 'type', 'article', 'prix_intervention',
              'montant_forfait', 'facturation', 'periodicite_visites', 'unite_visites', 'prochaine_visite', 'type_visites']
    sections = [('Contrat', ['numero', 'prestataire', 'objet', 'perimetre', 'statut', 'signe_par', 'date_signature']),
                ('Durée et coût', ['date_debut', 'date_fin', 'type', 'article', 'tarif']),
                ('Visites contractuelles', ['periodicite_visites', 'unite_visites', 'prochaine_visite', 'type_visites'])]
    lignes = [Lignes('Ordres de travail confiés', 'ordres', ('numero', 'date', 'equipement', 'type', 'date_prevue', 'statut'), ajout=False),
              Lignes('Commandes', 'commandes', ('numero', 'date', 'total', 'statut'), ajout=False),
              Lignes('Factures du forfait', 'lignes_facture', ('facture', 'periode', 'prix_attendu', 'prix_unitaire'), ajout=False)]
    actions = [
        Action('signer', 'Signer le contrat', ct.signer, lambda c: c.statut == 'BROUILLON', style='primaire', roles=ct.SIGNATAIRES),
        Action('commander', 'Commander la visite', ct.commander_visite,
               lambda c: c.statut == 'ACTIF' and c.type == 'INTERVENTION' and c.prochaine_visite is not None, style='primaire',
               roles=ct.COMMANDE_VISITES),
        Action('facturer', 'Saisir la facture du forfait', ct.facturer_forfait, lambda c: c.type == 'FORFAIT' and c.statut != 'BROUILLON',
               roles=ct.FACTURATION, champs=[('reference', 'N° de la facture du prestataire', 'text', True),
                                             ('date', 'Date de la facture', 'date', True), ('periode', 'Mois facturé', 'month', True),
                                             ('montant', 'Montant HT (devise de la société)', 'number', True)]),
        Action('clore', 'Clore le contrat', ct.clore, lambda c: c.statut == 'ACTIF', style='danger', roles=RESPONSABLES + [DG],
               confirmer='Le contrat ne couvrira plus de nouvelle intervention.'),
    ]
    roles = RESPONSABLES + [PARC]
    lecteurs = EQUIPE + [DG, ACHATS, COMPTA, CDG]
    suppression = True

    def queryset(self, request):
        qs = ContratMaintenance.objects.select_related('prestataire', 'equipement', 'article', 'type_visites')
        if _du_parc_seulement(request.user):                 # le parc gère les contrats-cadres de ses garages et transporteurs
            qs = qs.filter(Q(flotte=True) | Q(equipement__niveau='VEHICULE'))
        return qs

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def formulaire(self, form, request, obj):
        form.fields['prestataire'].queryset = Tiers.objects.filter(type='FRAIS_GENERAUX', actif=True)
        form.fields['equipement'].queryset = Equipement.objects.filter(actif=True, **(
            {'niveau': 'VEHICULE'} if _du_parc_seulement(request.user) else {}))
        form.fields['article'].queryset = Article.objects.filter(type_achat='SERVICE')
        form.fields['type_visites'].queryset = TypeMaintenance.objects.filter(actif=True, famille__in=('PREVENTIF', 'REGLEMENTAIRE'))


page(G, 'Plan de charge', 'maintenance-plan-de-charge', EQUIPE + LECTEURS)
page(G, 'Coûts de maintenance', 'maintenance-couts', RESPONSABLES + [CDG, DG, COMPTA])
page(G, 'Fiabilité des équipements', 'maintenance-fiabilite', EQUIPE + [CDG, DG])
page(G, 'Pièces critiques et réapprovisionnement', 'maintenance-pieces', EQUIPE + [MAGASIN, ACHATS])
page(G, 'Factures de maintenance', 'maintenance-factures', RESPONSABLES + [ACHATS, COMPTA, CDG, DG])
