"""Écrans du module 7 : dossier du personnel, temps de travail, congés et absences."""
from django.urls import reverse

from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import BORNE, P, RessourceTiers
from core.hierarchie import approbateurs, fiche, gestionnaire
from core.models import Tiers
from frais import services as fs
from . import services as s
from .models import (BaremeMaladie, CategoriePro, Contrat, DemandeAbsence, FeuillePointage, Horaire, JourFerie, Pointage, Poste,
                     TerminalPointage, TypeAbsence, avec_totaux)

G = 'Ressources humaines'


def _salaries():
    return [(t.pk, f'{t.code} — {t.nom}') for t in Tiers.objects.filter(type='SALARIE', actif=True)]


class RessourceRH(Ressource):
    """Dossiers du personnel et paramétrage : réservés au service RH et à l'administration (§ 0.3)."""

    def peut_agir(self, user):
        return gestionnaire(user)

    def peut_voir(self, user):
        return gestionnaire(user)


# ---------------------------------------------------------------- Dossier salarié et contrat (§ 7.1)

@enregistrer
class Employes(RessourceTiers):
    """Écran 7.1 — fiche employé : identité, place dans l'organisation, contrats, soldes de congés et compte de frais."""
    slug = 'collaborateurs'
    groupe = G
    titre = 'Employés'
    types = ('SALARIE',)
    colonnes = ('code', 'nom', 'telephone', 'responsable', 'date_embauche', 'utilisateur', 'actif')
    recherche = ('code', 'nom', 'badge')
    filtres = ('actif',)
    champs = ['type', 'nom', 'sexe', 'date_naissance', 'situation_matrimoniale', 'enfants_a_charge', 'telephone', 'numero_cnps',
              'utilisateur', 'responsable', 'date_embauche', 'badge', 'mode_reglement', 'banque', 'rib', 'numero_mobile',
              'compte_tiers', 'actif']
    sections = [('Identité', ['code', 'nom', 'sexe', 'date_naissance', 'situation_matrimoniale', 'enfants_a_charge', 'telephone',
                              'numero_cnps']),
                ('Organisation', ['utilisateur', 'responsable', 'centre_gestion', 'date_embauche', 'badge', 'actif']),
                ('Paiement et remboursement', ['mode_reglement', 'banque', 'rib', 'numero_mobile', 'compte_tiers'])]
    lignes = [Lignes('Contrats et avenants', 'contrats_travail', ('numero', 'type', 'poste', 'usine', 'date_debut', 'date_fin',
                                                                  'statut')),
              Lignes('Congés et absences', 'demandes_absence', ('numero', 'type_absence', 'date_debut', 'date_fin', 'jours',
                                                                'statut')),
              Lignes('Notes de frais', 'notes_frais', ('numero', 'date', 'objet', 'total', 'statut'))]
    actions = [
        Action('pin', 'Code PIN de pointage', s.definir_pin, champs=[('pin', 'Nouveau code — 4 à 8 chiffres', 'password', True)]),
        Action('solde', 'Ajuster un solde de congé', s.ajuster_solde,
               champs=[('type', 'Type de congé', Choix(lambda: [(t.pk, t.libelle) for t in s.types_en_solde()]), True),
                       ('nature', 'Nature', [('AJUSTEMENT', 'Ajustement'), ('INITIAL', 'Solde de reprise')], True),
                       ('jours', 'Jours — négatif pour en retirer', 'number', True),
                       ('date', 'Date d\'effet', 'date', True), ('motif', 'Motif', 'text', True)]),
    ]
    gabarit = 'rh/_employe.html'

    def peut_agir(self, user):                      # données RH : service RH et administration
        return gestionnaire(user)

    def peut_voir(self, user):
        return gestionnaire(user)

    def queryset(self, request):
        return Tiers.objects.filter(type='SALARIE').select_related('responsable', 'utilisateur')

    def initial(self, request):
        return {'type': 'SALARIE', **super().initial(request)}

    def formulaire(self, form, request, obj):
        super().formulaire(form, request, obj)
        salaries = Tiers.objects.filter(type='SALARIE')
        form.fields['responsable'].queryset = salaries.exclude(pk=obj.pk) if obj else salaries

    def liens(self, obj):
        return [('Nouveau contrat', reverse('creer', args=['contrats-travail']) + f'?salarie={obj.pk}'),
                ('Saisir un congé ou une absence', reverse('creer', args=['demandes-absence']) + f'?salarie={obj.pk}')]

    def contexte(self, obj, request):
        return {**fs.compte_collaborateur(obj), **s.situation(obj)}


def _avenant(contrat, user=None, data=None):
    avenant = s.creer_avenant(contrat, user, data)
    return f'Avenant {avenant.numero} préparé : ajustez le poste, l\'horaire ou le salaire, puis mettez-le en vigueur.'


@enregistrer
class Contrats(RessourceRH):
    """Écran 7.1 — contrat de travail : poste, affectation, horaire théorique, rémunération, période d'essai."""
    modele = Contrat
    slug = 'contrats-travail'
    groupe = G
    colonnes = ('numero', 'salarie', 'type', 'poste', 'usine', 'date_debut', 'date_fin', 'statut')
    recherche = ('numero', 'salarie__nom', 'salarie__code', 'poste__intitule')
    filtres = ('statut', 'type', 'poste', 'usine')
    champs = ['salarie', 'type', 'date_debut', 'date_fin', 'poste', 'usine', 'centre_cout', 'zone', 'horaire', 'mode_remuneration',
              'salaire_base', 'fin_essai', 'essai_renouvele']
    sections = [('Contrat', ['numero', 'salarie', 'type', 'date_debut', 'date_fin', 'statut', 'motif_fin', 'precedent']),
                ('Poste et affectation', ['poste', 'poste__categorie', 'usine', 'centre_cout', 'zone', 'horaire']),
                ('Rémunération', ['mode_remuneration', 'salaire_base']),
                ('Période d\'essai', ['fin_essai', 'essai_renouvele', 'essai_maximal'])]
    lignes = [Lignes('Avenants', 'avenants', ('numero', 'date_debut', 'poste', 'horaire', 'salaire_base', 'statut'))]
    actions = [
        Action('activer', 'Mettre en vigueur', s.activer_contrat, lambda c: c.statut == 'BROUILLON', style='primaire',
               confirmer='Mettre ce contrat en vigueur ? Il ne sera plus modifiable : un changement passera par un avenant.'),
        Action('avenant', 'Préparer un avenant', _avenant, lambda c: c.statut == 'ACTIF',
               champs=[('date', 'Date d\'effet de l\'avenant', 'date', True)]),
        Action('terminer', 'Terminer le contrat', s.terminer_contrat, lambda c: c.statut == 'ACTIF', style='danger',
               champs=[('date', 'Date de sortie', 'date', True),
                       ('motif', 'Motif', [m for m in Contrat.MOTIFS if m[0] != 'AVENANT'], True)]),
    ]
    suppression = True

    def queryset(self, request):
        return Contrat.objects.select_related('salarie', 'poste', 'usine')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def champs_pour(self, obj):                     # un avenant reste celui du salarié dont il modifie le contrat
        return [c for c in self.champs if c != 'salarie'] if obj is not None and obj.precedent_id else self.champs

    def formulaire(self, form, request, obj):
        if 'salarie' in form.fields:
            form.fields['salarie'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)

    def initial(self, request):
        return {'date_debut': s.aujourd_hui(), **super().initial(request)}


# ---------------------------------------------------------------- Temps de travail (§ 7.2.1 et 7.2.2)

class RessourceTemps(Ressource):
    """Temps et demandes : chacun y voit ce qui le concerne, son responsable et le service RH y décident."""
    creation = False

    def peut_agir(self, user):
        return fiche(user) is not None or s.encadre(user)

    def peut_voir(self, user):
        return self.peut_agir(user)


@enregistrer
class Feuilles(RessourceTemps):
    """Écran 7.2.1 — feuille de pointage : suivi des écarts, régularisation des oublis, contrôle puis validation."""
    modele = FeuillePointage
    slug = 'feuilles-pointage'
    groupe = G
    colonnes = ('periode', 'salarie', 'heures_theoriques', 'heures_travaillees', 'heures_sup', 'retards', 'anomalies', 'statut')
    recherche = ('salarie__nom', 'salarie__code')
    filtres = ('statut',)
    periode = 'mois'
    sections = [('Feuille de pointage', ['salarie', 'affectation', 'periode', 'statut', 'controle_par', 'valide_par']),
                ('Totaux du mois', ['heures_theoriques', 'heures_travaillees', 'heures_sup', 'retards', 'jours_absence',
                                    'anomalies'])]
    lignes = [Lignes('Journées', 'jours', ('jour', 'nature', 'horaire', 'arrivee', 'depart', 'travaille', 'en_retard',
                                           'parti_avant', 'supplementaires', 'observation'))]
    actions = [
        Action('recalculer', 'Recalculer', s.consolider, lambda f: f.statut != 'VALIDE'),
        Action('regulariser', 'Régulariser un pointage', s.regulariser, lambda f: f.statut != 'VALIDE',
               champs=[('date', 'Date', 'date', True), ('heure', 'Heure', 'time', True),
                       ('sens', 'Sens', Pointage.SENS, True), ('motif', 'Motif de la régularisation', 'text', True)]),
        Action('controler', 'Contrôler', s.controler_feuille, lambda f: f.statut == 'BRUT', style='primaire'),
        Action('valider', 'Valider et transmettre à la paie', s.valider_feuille, lambda f: f.statut == 'CONTROLE', style='primaire'),
        Action('rouvrir', 'Rouvrir', s.rouvrir_feuille, lambda f: f.statut != 'BRUT',
               confirmer='Rouvrir cette feuille ? Elle devra être contrôlée et validée à nouveau.'),
    ]
    gabarit = 'rh/_feuille.html'

    def queryset(self, request):                    # les totaux de chaque feuille sont lus avec la liste, en une fois
        return avec_totaux(FeuillePointage.objects.filter(salarie__in=s.suivis(request.user)).select_related('salarie')) \
            .order_by('-mois', 'salarie__nom')

    def autorise(self, action, obj, user):
        if action.code in ('valider', 'rouvrir'):
            return gestionnaire(user)
        if action.code in ('controler', 'regulariser'):
            return s.suit(obj.salarie, user) and obj.salarie.utilisateur_id != user.pk
        return True

    def liens(self, obj):                           # les pointages du mois, avec leur mode de saisie
        return [('Pointages du mois', reverse('liste', args=['pointages']) +
                 f'?q={obj.salarie.code}&du={obj.mois:%Y-%m-%d}&au={obj.fin():%Y-%m-%d}')]

    def contexte(self, obj, request):
        debut, fin = s.bornes_du_mois(obj.mois)
        return {'a_arbitrer': Pointage.objects.filter(salarie=obj.salarie, statut='ANOMALIE', horodatage__gte=debut,
                                                      horodatage__lt=fin)}


@enregistrer
class Pointages(RessourceTemps):
    """Pointages reçus, saisis ou importés ; ceux en anomalie attendent l'arbitrage du responsable ou du service RH (RG-7.1)."""
    modele = Pointage
    slug = 'pointages'
    groupe = G
    colonnes = ('horodatage', 'salarie', 'sens', 'mode', 'statut', 'anomalie', 'identifiant', 'terminal')
    recherche = ('salarie__nom', 'salarie__code', 'identifiant')
    filtres = ('statut', 'sens', 'mode')
    periode = 'horodatage'
    sections = [('Pointage', ['salarie', 'horodatage', 'sens', 'mode', 'statut', 'anomalie']),
                ('Origine', ['identifiant', 'terminal', 'reference', 'saisi_par', 'motif'])]
    actions = [
        Action('accepter', 'Retenir ce pointage', s.accepter_pointage, lambda p: p.statut == 'ANOMALIE', style='primaire'),
        Action('rejeter', 'Rejeter', s.rejeter_pointage, lambda p: p.statut in ('ANOMALIE', 'RECU'), style='danger',
               champs=[('motif', 'Motif du rejet', 'text', True)]),
        Action('rapprocher', 'Rapprocher d\'un employé', s.rapprocher_pointage, lambda p: p.statut == 'RECU', style='primaire',
               champs=[('salarie', 'Employé', Choix(_salaries), True)]),
    ]

    def queryset(self, request):
        pointages = Pointage.objects.select_related('salarie', 'terminal')
        return pointages if gestionnaire(request.user) else pointages.filter(salarie__in=s.suivis(request.user))

    def autorise(self, action, obj, user):
        if obj.salarie is None:                     # badge inconnu : seul le service RH le voit (queryset)
            return True
        return s.suit(obj.salarie, user) and obj.salarie.utilisateur_id != user.pk


# ---------------------------------------------------------------- Congés, permissions et absences (§ 7.2.3 à 7.2.5)

@enregistrer
class Demandes(RessourceTemps):
    """Écrans 7.2.4 et 7.2.5 — demande de congé, de permission ou d'absence : un seul circuit de validation."""
    modele = DemandeAbsence
    slug = 'demandes-absence'
    groupe = G
    titre = 'Congés et absences'
    colonnes = ('numero', 'salarie', 'type_absence', 'date_debut', 'date_fin', 'jours', 'statut')
    recherche = ('numero', 'salarie__nom', 'salarie__code')
    filtres = ('statut', 'type_absence')
    periode = 'date_debut'
    champs = ['salarie', 'type_absence', 'date_debut', 'date_fin', 'motif']
    sections = [('Demande', ['numero', 'salarie', 'type_absence', 'date_debut', 'date_fin', 'jours', 'duree_calendaire', 'motif',
                             'statut', 'motif_refus']),
                ('Circuit de validation', ['saisie_par', 'date_soumission', 'hors_delai', 'approbateur', 'valideur_rh'])]
    actions = [
        Action('soumettre', 'Déposer la demande', s.soumettre_demande, lambda d: d.statut == 'BROUILLON', style='primaire'),
        Action('approuver', 'Approuver', s.approuver_demande, lambda d: d.statut in DemandeAbsence.EN_ATTENTE, style='primaire'),
        Action('refuser', 'Refuser', s.refuser_demande, lambda d: d.statut in DemandeAbsence.EN_ATTENTE, style='danger',
               champs=[('motif', 'Motif du refus', 'text', True)]),
        Action('annuler', 'Annuler', s.annuler_demande, lambda d: d.statut in s.OUVERTES,
               confirmer='Annuler cette demande ? Le solde et le planning seront rendus.'),
    ]
    creation = True
    suppression = True
    pieces = True
    gabarit = 'rh/_demande.html'

    def queryset(self, request):
        return s.demandes_visibles(request.user).select_related('salarie', 'type_absence')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def autorise(self, action, obj, user):
        if action.code == 'soumettre':              # un brouillon n'est visible que de son auteur et du service RH
            return True
        if action.code == 'annuler':
            return gestionnaire(user) or (obj.salarie.utilisateur_id == user.pk and obj.statut != 'APPROUVEE')
        return s._decide(obj, user)

    def initial(self, request):
        moi = fiche(request.user)
        return {**({'salarie': moi.pk} if moi else {}), **super().initial(request)}

    def formulaire(self, form, request, obj):
        rh = gestionnaire(request.user)
        salaries = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['salarie'].queryset = salaries if rh else salaries.filter(utilisateur=request.user)
        types = TypeAbsence.objects.filter(actif=True)
        form.fields['type_absence'].queryset = types if rh else types.filter(reserve_rh=False)

    def contexte(self, obj, request):
        t = obj.type_absence
        attendus = None
        if obj.statut == 'SOUMISE':
            attendus = ', '.join(u.get_full_name() or u.username for u in approbateurs(obj.salarie)) or 'la direction'
        elif obj.statut == 'VALIDATION_RH':
            attendus = 'le service RH'
        ouvertes = DemandeAbsence.objects.filter(statut__in=s.OUVERTES, date_debut__lte=obj.date_fin, date_fin__gte=obj.date_debut)
        return {'solde': s.solde(obj.salarie, t) if t.solde else None, 'attendus': attendus, 'echeance': obj.justificatif_attendu(),
                'en_retard': obj.statut in s.OUVERTES and obj in s.justificatifs_en_retard(),
                'maintien': sorted(obj.maintien().items(), reverse=True),
                # Pour qui décide seulement : les absences des collègues ne regardent pas le demandeur.
                'collegues': ouvertes.filter(salarie__responsable_id=obj.salarie.responsable_id).exclude(salarie=obj.salarie)
                .select_related('salarie', 'type_absence')
                if obj.salarie.responsable_id and s.encadre(request.user) and obj.salarie.utilisateur_id != request.user.pk else []}


# ---------------------------------------------------------------- Paramétrage

@enregistrer
class Postes(RessourceRH):
    modele = Poste
    slug = 'postes'
    groupe = P
    titre = 'Postes de travail (RH)'
    colonnes = ('code', 'intitule', 'categorie', 'service', 'actif')
    recherche = ('code', 'intitule', 'service')
    champs = ['code', 'intitule', 'categorie', 'service', 'actif']


@enregistrer
class CategoriesPro(RessourceRH):
    modele = CategoriePro
    slug = 'categories-professionnelles'
    groupe = P
    colonnes = ('code', 'libelle', 'essai_max_mois')
    champs = ['code', 'libelle', 'essai_max_mois']


@enregistrer
class Horaires(RessourceRH):
    """Horaires théoriques : rapprochés des pointages pour faire ressortir retards et heures supplémentaires (§ 7.2.1)."""
    modele = Horaire
    slug = 'horaires'
    groupe = P
    colonnes = ('code', 'libelle', 'heures_hebdomadaires', 'actif')
    champs = ['code', 'libelle', 'actif']
    lignes = [Lignes('Plages par jour', 'plages', ('jour', 'debut', 'fin', 'pause', 'heures'),
                     champs=['jour', 'debut', 'fin', 'pause'])]


@enregistrer
class JoursFeries(RessourceRH):
    modele = JourFerie
    slug = 'jours-feries'
    groupe = P
    colonnes = ('date', 'libelle')
    recherche = ('libelle',)
    periode = 'date'
    champs = ['date', 'libelle']
    suppression = True


@enregistrer
class TypesAbsence(RessourceRH):
    """§ 7.2.4 — types de congé, de permission et d'absence : acquisition, décompte, circuit, traitement en paie."""
    modele = TypeAbsence
    slug = 'types-absence'
    groupe = P
    colonnes = ('code', 'libelle', 'famille', 'decompte', 'acquisition', 'traitement', 'circuit', 'actif')
    recherche = ('code', 'libelle')
    filtres = ('famille', 'actif')
    champs = ['code', 'libelle', 'famille', 'decompte', 'solde', 'acquisition', 'report_max', 'anciennete_minimale',
              'tranche_continue', 'duree_max', 'traitement', 'taux_maintien', 'plafonne', 'assimile_travail', 'justificatif',
              'delai_justificatif', 'prevenance', 'circuit', 'reserve_rh', 'actif']
    sections = [('Type', ['code', 'libelle', 'famille', 'decompte', 'actif']),
                ('Solde et acquisition', ['solde', 'acquisition', 'report_max', 'anciennete_minimale', 'tranche_continue',
                                          'duree_max']),
                ('Traitement en paie', ['traitement', 'taux_maintien', 'plafonne', 'assimile_travail']),
                ('Circuit de la demande', ['circuit', 'reserve_rh', 'prevenance', 'justificatif', 'delai_justificatif'])]
    lignes = [Lignes('Jours supplémentaires — ancienneté et charges de famille', 'majorations', ('critere', 'seuil', 'jours', 'sexe'),
                     champs=['critere', 'seuil', 'jours', 'sexe'])]


@enregistrer
class Bareme(RessourceRH):
    modele = BaremeMaladie
    slug = 'bareme-maladie'
    groupe = P
    colonnes = ('anciennete', 'jours_plein', 'jours_demi')
    champs = ['anciennete', 'jours_plein', 'jours_demi']
    suppression = True


@enregistrer
class Terminaux(RessourceRH):
    """§ 7.2.2 — pointeuses et logiciels de pointage autorisés à transmettre leurs événements par l'API."""
    modele = TerminalPointage
    slug = 'terminaux-pointage'
    groupe = P
    colonnes = ('code', 'libelle', 'usine', 'transmission', 'derniere_synchronisation', 'actif')
    champs = ['code', 'libelle', 'usine', 'transmission', 'actif']
    lignes = [Lignes('Journal des synchronisations', 'synchronisations',
                     ('date', 'recus', 'rapproches', 'anomalies', 'rejetes', 'deja_recus', 'detail'))]
    actions = [Action('jeton', 'Générer un jeton', s.nouveau_jeton,
                      confirmer='Générer un nouveau jeton ? L\'ancien cessera aussitôt de fonctionner.')]
    gabarit = 'rh/_terminal.html'


page(G, 'Mon espace', 'rh-mon-espace', lambda u: fiche(u) is not None)
page(G, 'Suivi des temps', 'rh-temps', s.encadre)
page(G, 'Soldes de congés', 'rh-soldes', s.encadre)
page(G, 'Calendrier de présence', 'rh-calendrier', s.encadre)
page(G, 'Registre des absences', 'rh-registre', gestionnaire)
page(G, 'Borne de pointage', 'rh-borne', lambda u: gestionnaire(u) or a_role(u, [BORNE]))
