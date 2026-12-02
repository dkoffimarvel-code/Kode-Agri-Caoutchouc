"""Écrans du module 7 : dossier du personnel, temps de travail, congés et absences, paie et missions."""
from django import forms
from django.urls import reverse

from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ADMIN, BORNE, COMPTA, DG, P, RessourceTiers
from core.hierarchie import approbateurs, approuve_pour, fiche, gestionnaire
from core.models import CompteTresorerie, Tiers, code_devise_societe, montant_affiche, param
from frais import services as fs
from . import carriere
from . import missions as ms
from . import paie
from . import recrutement as rc
from . import services as s
from .formules import AGREGATS, DONNEES_PAIE, FONCTIONS_PAIE
from .models import (Acompte, ActionFormation, BaremeImpot, BaremeMaladie, BaremeMission, Bulletin, Candidature, CategoriePro,
                     Competence, Contrat, DemandeAbsence, DemandePersonnel, ElementPaie, EntretienCarriere, EtapeRecrutement,
                     FeuillePointage, Horaire, JourFerie, NiveauCompetence, OrdreMission, PeriodePaie, Pointage, Poste,
                     PriseDeFonction, RubriquePaie, SessionFormation,
                     StructurePaie, TerminalPointage, TypeAbsence, ajouter_mois, avec_totaux, avec_totaux_de_paie,
                     mois_en_lettres)

G = 'Ressources humaines'
GP = 'Paie et missions'
COMPTABLES = [COMPTA, ADMIN]
DIRECTION = [DG, ADMIN]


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
              Lignes('Bulletins de paie', 'bulletins', ('numero', 'periode', 'brut', 'net_a_payer', 'statut')),
              Lignes('Missions', 'missions', ('numero', 'objet', 'date_debut', 'date_fin', 'avance_versee', 'statut')),
              Lignes('Notes de frais', 'notes_frais', ('numero', 'date', 'objet', 'total', 'statut')),
              Lignes('Fiche de compétences', 'competences', ('competence', 'niveau', 'date', 'origine', 'session', 'entretien'),
                     champs=['competence', 'niveau', 'date'], supprimable=False),
              Lignes('Formations suivies', 'formations_suivies', ('session', 'session__date_debut', 'session__duree_heures',
                                                                  'presence', 'resultat', 'attestation')),
              Lignes('Entretiens de carrière', 'entretiens', ('numero', 'type', 'echeance', 'responsable', 'note_globale',
                                                              'statut'))]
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

    def formulaire_ligne(self, lignes, form, request, obj):
        if lignes.attr == 'competences':
            form.fields['competence'].queryset = Competence.objects.filter(actif=True)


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
              'salaire_base', 'structure', 'fin_essai', 'essai_renouvele']
    sections = [('Contrat', ['numero', 'salarie', 'type', 'date_debut', 'date_fin', 'statut', 'motif_fin', 'precedent']),
                ('Poste et affectation', ['poste', 'poste__categorie', 'usine', 'centre_cout', 'zone', 'horaire']),
                ('Rémunération', ['mode_remuneration', 'salaire_base', 'structure']),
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


# ---------------------------------------------------------------- Paie (§ 7.3)

def _comptes_de_paiement():
    return [(c.pk, str(c)) for c in CompteTresorerie.objects.filter(actif=True, devise=code_devise_societe())]


def _mois(form, *champs):
    """Un mois de paie se choisit comme tel (AAAA-MM) ; il est gardé à son premier jour."""
    for nom in champs:
        champ = form.fields[nom]
        champ.widget = forms.DateInput(attrs={'type': 'month', 'placeholder': 'AAAA-MM'}, format='%Y-%m')
        champ.widget.is_required = champ.required
        champ.input_formats = ['%Y-%m', '%Y-%m-%d']


def _salaries_actifs(form, champ='salarie'):
    form.fields[champ].queryset = Tiers.objects.filter(type='SALARIE', actif=True)


class RessourcePaie(Ressource):
    """La paie : préparée au service RH, validée par la direction, écrite et payée par la comptabilité."""
    groupe = GP

    def peut_agir(self, user):
        return gestionnaire(user)

    def peut_voir(self, user):
        return paie.voit_la_paie(user)


@enregistrer
class Periodes(RessourcePaie):
    """Écran 7.3 — paie du mois : calcul des bulletins, soumission, validation, comptabilisation et paiement."""
    modele = PeriodePaie
    slug = 'periodes-paie'
    titre = 'Paies du mois'
    colonnes = ('libelle', 'statut', 'effectif', 'brut', 'net_a_payer', 'charges_patronales', 'cout_total')
    filtres = ('statut',)
    champs = ['mois']
    sections = [('Paie du mois', ['libelle', 'statut', 'valide_par', 'ecriture', 'date_paiement', 'compte_tresorerie']),
                ('Totaux', ['effectif', 'brut', 'net_a_payer', 'charges_patronales', 'cout_total'])]
    lignes = [Lignes('Bulletins', 'bulletins', ('numero', 'salarie__nom', 'brut', 'cotisations_salariales', 'impot',
                                                'autres_retenues', 'net_a_payer', 'charges_patronales', 'statut'))]
    actions = [
        Action('preparer', 'Calculer les bulletins', paie.preparer, lambda p: p.statut == 'OUVERTE', style='primaire'),
        Action('soumettre', 'Soumettre à la direction', paie.soumettre, lambda p: p.statut == 'OUVERTE',
               confirmer='Soumettre cette paie à la direction ? Ses bulletins ne se recalculeront plus sans son renvoi.'),
        Action('valider', 'Valider la paie', paie.valider, lambda p: p.statut == 'SOUMISE', style='primaire', roles=DIRECTION,
               confirmer='Valider cette paie ? Ses bulletins seront figés.'),
        Action('rouvrir', 'Renvoyer en préparation', paie.rouvrir, lambda p: p.statut in ('SOUMISE', 'VALIDEE'),
               confirmer='Renvoyer cette paie en préparation ? Elle devra être soumise et validée à nouveau.'),
        Action('comptabiliser', 'Comptabiliser', paie.comptabiliser, lambda p: p.statut == 'VALIDEE', style='primaire',
               roles=COMPTABLES, champs=[('date', 'Date comptable (vide : dernier jour du mois)', 'date', False)]),
        Action('payer', 'Payer les salaires', paie.payer, lambda p: p.statut == 'COMPTABILISEE', style='primaire', roles=COMPTABLES,
               champs=[('compte_tresorerie', 'Payés par', Choix(_comptes_de_paiement), True),
                       ('date', 'Date du paiement', 'date', True), ('reference', 'Référence (ordre de virement…)', 'text', False)]),
    ]
    suppression = True
    gabarit = 'rh/_periode.html'

    def queryset(self, request):                    # les totaux de chaque paie sont lus avec la liste, en une fois
        return avec_totaux_de_paie(PeriodePaie.objects.select_related('valide_par', 'ecriture', 'compte_tresorerie')) \
            .order_by('-mois')                      # une requête agrégée oublie l'ordre par défaut du modèle

    def modifiable(self, obj):                      # tant qu'aucun bulletin n'y est calculé, le mois se corrige
        return obj.statut == 'OUVERTE' and not obj.bulletins.exists()

    def autorise(self, action, obj, user):
        if action.code in ('preparer', 'soumettre'):
            return gestionnaire(user)
        if action.code == 'rouvrir':                # soumise : le service RH la reprend ; validée : la direction seule
            return a_role(user, DIRECTION) or (obj.statut == 'SOUMISE' and gestionnaire(user))
        return True

    def initial(self, request):                     # le mois écoulé, tant que sa paie n'est pas ouverte
        ce_mois = s.aujourd_hui().replace(day=1)
        dernier = ajouter_mois(ce_mois, -1)
        return {'mois': ce_mois if PeriodePaie.objects.filter(mois=dernier).exists() else dernier}

    def formulaire(self, form, request, obj):
        _mois(form, 'mois')

    def contexte(self, obj, request):
        en_preparation = obj.statut in PeriodePaie.EN_PREPARATION
        controle = en_preparation and 'controle' in request.GET      # recalculer chaque bulletin coûte : à la demande
        return {'en_attente': paie.en_attente(obj) if obj.statut == 'OUVERTE' else [],
                'controle': controle, 'perimes': paie.perimes(obj) if controle else [], 'en_preparation': en_preparation,
                # Des montants individuels : pour le service RH et la direction, pas pour la comptabilité.
                'elements': paie.elements_du_mois(obj.mois) if gestionnaire(request.user) or a_role(request.user, [DG]) else []}


def _recalculer(bulletin, user=None, data=None):
    bulletin = paie.calculer(bulletin.periode, bulletin.salarie, user)
    return f'Bulletin {bulletin.numero} recalculé : {montant_affiche(bulletin.net_a_payer)} nets à payer.'


@enregistrer
class Bulletins(Ressource):
    """Écran 7.3 — bulletin de paie : rubriques appliquées avec leur base, cascade du brut au net, données du mois."""
    modele = Bulletin
    slug = 'bulletins'
    groupe = GP
    colonnes = ('numero', 'periode', 'salarie', 'brut', 'cotisations_salariales', 'impot', 'autres_retenues', 'net_a_payer', 'statut')
    recherche = ('numero', 'salarie__nom', 'salarie__code')
    filtres = ('periode', 'contrat__usine', 'statut')
    totaux = ('brut', 'net_a_payer', 'charges_patronales')
    creation = False
    sections = [('Bulletin', ['numero', 'periode', 'salarie', 'contrat', 'contrat__poste', 'contrat__usine', 'structure', 'statut']),
                ('Du brut au net', ['brut', 'brut_cotisable', 'cotisations_salariales', 'brut_imposable', 'net_imposable', 'impot',
                                    'autres_retenues', 'net_a_payer']),
                ('Coût pour l\'employeur', ['charges_patronales', 'cout_total'])]
    lignes = [Lignes('Rubriques appliquées', 'lignes', ('rubrique__code', 'libelle', 'base', 'taux', 'gain', 'retenue',
                                                        'part_patronale'))]
    actions = [Action('recalculer', 'Recalculer', _recalculer, lambda b: b.periode.statut == 'OUVERTE')]
    gabarit = 'rh/_bulletin.html'

    def peut_agir(self, user):
        return gestionnaire(user)

    def peut_voir(self, user):                      # ce que chacun y voit est filtré bulletin par bulletin (queryset)
        return gestionnaire(user) or a_role(user, [DG]) or fiche(user) is not None

    def queryset(self, request):
        return paie.bulletins_visibles(request.user).select_related('periode', 'salarie', 'contrat__poste', 'contrat__usine',
                                                                    'structure')

    def autorise(self, action, obj, user):
        return gestionnaire(user)

    def liens(self, obj):
        return [('Bulletin à imprimer', reverse('rh-bulletin', args=[obj.pk]))]

    def contexte(self, obj, request):
        return {'donnees': paie.donnees_lisibles(obj)}


@enregistrer
class Elements(RessourcePaie):
    """§ 7.3.1 — éléments propres à un salarié : indemnité permanente, prime d'un mois, saisie-arrêt, rappel de salaire."""
    modele = ElementPaie
    slug = 'elements-paie'
    titre = 'Éléments de paie individuels'
    colonnes = ('salarie', 'rubrique', 'montant', 'periode', 'libelle')
    recherche = ('salarie__nom', 'salarie__code', 'rubrique__code', 'rubrique__libelle', 'libelle')
    filtres = ('rubrique',)
    champs = ['salarie', 'rubrique', 'montant', 'mois_debut', 'mois_fin', 'libelle']
    sections = [('Élément de paie', ['salarie', 'rubrique', 'montant', 'periode', 'libelle', 'origine'])]
    suppression = True

    def peut_voir(self, user):                      # des montants individuels : ni la comptabilité ni les autres profils
        return gestionnaire(user) or a_role(user, [DG])

    def queryset(self, request):
        return ElementPaie.objects.select_related('salarie', 'rubrique')

    def modifiable(self, obj):                      # l'acompte ou la mission qui l'a inscrit le tient à jour
        return obj.origine() is None

    def initial(self, request):
        return {'mois_debut': s.aujourd_hui().replace(day=1), **super().initial(request)}

    def formulaire(self, form, request, obj):
        _salaries_actifs(form)
        form.fields['rubrique'].queryset = paie.rubriques_saisies()
        _mois(form, 'mois_debut', 'mois_fin')


@enregistrer
class Acomptes(RessourcePaie):
    """§ 7.3.1 — acompte sur salaire : demandé au service RH, versé par la comptabilité, retenu sur la paie du mois."""
    modele = Acompte
    slug = 'acomptes'
    colonnes = ('numero', 'date', 'salarie', 'montant', 'paie', 'compte_tresorerie', 'statut')
    recherche = ('numero', 'salarie__nom', 'salarie__code')
    filtres = ('statut',)
    periode = 'date'
    totaux = ('montant',)
    champs = ['salarie', 'date', 'montant', 'mois', 'compte_tresorerie']
    sections = [('Acompte sur salaire', ['numero', 'salarie', 'date', 'montant', 'paie', 'compte_tresorerie', 'statut', 'element'])]
    actions = [Action('verser', 'Verser l\'acompte', paie.verser_acompte, lambda a: a.statut == 'BROUILLON', style='primaire',
                      roles=COMPTABLES, confirmer='Verser cet acompte ? Le décaissement sera comptabilisé.')]
    suppression = True

    def peut_agir(self, user):
        return gestionnaire(user) or a_role(user, COMPTABLES)

    def peut_voir(self, user):                      # la direction n'y intervient pas
        return self.peut_agir(user)

    def queryset(self, request):
        return Acompte.objects.select_related('salarie', 'compte_tresorerie')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def initial(self, request):
        jour = s.aujourd_hui()
        return {'date': jour, 'mois': jour.replace(day=1), **super().initial(request)}

    def formulaire(self, form, request, obj):
        _salaries_actifs(form)
        form.fields['compte_tresorerie'].queryset = CompteTresorerie.objects.filter(actif=True, devise=code_devise_societe())
        _mois(form, 'mois')


# ---------------------------------------------------------------- Missions (§ 7.4)

@enregistrer
class Missions(Ressource):
    """Écran 7.4 — ordre de mission : autorisation préalable, avance, décompte au retour et régularisation (RG-7.5)."""
    modele = OrdreMission
    slug = 'missions'
    groupe = GP
    colonnes = ('numero', 'missionnaire', 'objet', 'destination', 'date_debut', 'date_fin', 'avance_versee', 'solde', 'statut')
    recherche = ('numero', 'objet', 'destination', 'missionnaire__nom', 'missionnaire__code')
    filtres = ('statut', 'zone_destination')
    periode = 'date_debut'
    champs = ['missionnaire', 'objet', 'destination', 'zone_destination', 'itineraire', 'date_debut', 'date_fin', 'transport',
              'vehicule', 'frais_transport', 'avance_demandee', 'centre_cout', 'zone', 'campagne']
    sections = [('Ordre de mission', ['numero', 'missionnaire', 'objet', 'destination', 'zone_destination', 'itineraire', 'statut',
                                      'motif_refus']),
                ('Période et transport', ['date_debut', 'date_fin', 'date_retour', 'transport', 'vehicule']),
                ('Imputation analytique', ['centre_cout', 'zone', 'campagne']),
                ('Suivi', ['saisie_par', 'approbateur'])]
    lignes = [Lignes('Notes de frais rattachées', 'notes_frais', ('numero', 'date', 'objet', 'total', 'statut'))]
    actions = [
        Action('soumettre', 'Demander la mission', ms.soumettre, lambda m: m.statut == 'BROUILLON', style='primaire'),
        Action('approuver', 'Approuver', ms.approuver, lambda m: m.statut == 'SOUMIS', style='primaire'),
        Action('refuser', 'Refuser', ms.refuser, lambda m: m.statut == 'SOUMIS', style='danger',
               champs=[('motif', 'Motif du refus', 'text', True)]),
        Action('avance', 'Verser l\'avance', ms.verser_avance,
               lambda m: m.statut == 'APPROUVE' and m.avance_demandee > 0 and not m.avance_versee, style='primaire', roles=COMPTABLES,
               champs=[('compte_tresorerie', 'Versée par', Choix(_comptes_de_paiement), True),
                       ('date', 'Date du versement (vide : aujourd\'hui)', 'date', False),
                       ('montant', 'Montant (vide : l\'avance demandée)', 'number', False)]),
        Action('decompter', 'Établir le décompte', ms.decompter, lambda m: m.statut == 'APPROUVE', style='primaire', roles=COMPTABLES,
               champs=[('date_retour', 'Retour effectif (vide : le retour prévu)', 'date', False),
                       ('date', 'Date comptable (vide : aujourd\'hui)', 'date', False)]),
        Action('regulariser', 'Régulariser l\'avance', ms.regulariser, lambda m: m.statut == 'DECOMPTE' and m.element_id is None,
               style='primaire', roles=COMPTABLES,
               champs=[('mode', 'Mode', [('TRESORERIE', 'Par la caisse ou la banque'), ('PAIE', 'Sur la paie d\'un mois')], True),
                       ('compte_tresorerie', 'Caisse ou banque', Choix(_comptes_de_paiement), False),
                       ('date', 'Date du mouvement (vide : aujourd\'hui)', 'date', False),
                       ('mois', 'Mois de paie', 'month', False)]),
        Action('annuler', 'Annuler', ms.annuler, lambda m: m.statut in ('SOUMIS', 'APPROUVE') and not m.avance_versee,
               confirmer='Annuler cet ordre de mission ?'),
        Action('rembourser', 'Annuler et faire rembourser l\'avance', ms.annuler,
               lambda m: m.statut == 'APPROUVE' and m.avance_versee > 0, style='danger', roles=COMPTABLES,
               champs=[('compte_tresorerie', 'Avance encaissée par', Choix(_comptes_de_paiement), True),
                       ('date', 'Date du remboursement (vide : aujourd\'hui)', 'date', False)]),
    ]
    suppression = True
    pieces = True
    gabarit = 'rh/_mission.html'

    def peut_agir(self, user):                      # demander une mission : avoir une fiche, ou saisir pour les salariés
        return fiche(user) is not None or gestionnaire(user)

    def peut_voir(self, user):                      # ce que chacun y voit est filtré mission par mission (queryset)
        return self.peut_agir(user) or ms.voit_les_avances(user)

    def queryset(self, request):
        return ms.missions_visibles(request.user).select_related('missionnaire', 'element__rubrique')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def autorise(self, action, obj, user):
        if action.code in ('soumettre', 'annuler'):
            return not obj.avance_versee and (obj.missionnaire.utilisateur_id == user.pk or gestionnaire(user))
        if action.code in ('approuver', 'refuser'):
            return approuve_pour(obj.missionnaire, user)
        return True                                 # avance, décompte, régularisation : les rôles de la comptabilité

    def initial(self, request):
        moi, jour = fiche(request.user), s.aujourd_hui()
        return {'date_debut': jour, 'date_fin': jour, **({'missionnaire': moi.pk} if moi else {}), **super().initial(request)}

    def formulaire(self, form, request, obj):
        salaries = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['missionnaire'].queryset = salaries if gestionnaire(request.user) else salaries.filter(utilisateur=request.user)
        for champ in ('centre_cout', 'zone'):
            form.fields[champ].queryset = form.fields[champ].queryset.filter(actif=True)

    def liens(self, obj):
        if obj.statut != 'APPROUVE':
            return []
        return [('Saisir une note de frais de la mission',
                 reverse('creer', args=['notes-frais']) + f'?collaborateur={obj.missionnaire_id}&mission={obj.pk}')]

    def contexte(self, obj, request):
        per_diem, hebergement = obj.per_diem, obj.hebergement
        if obj.statut == 'BROUILLON':               # pas encore demandée : le barème du jour, à titre indicatif
            per_diem, hebergement = ms.bareme_pour(obj.missionnaire, obj.zone_destination, obj.jours(obj.date_fin), obj.date_debut)
        jours, nuits = obj.jours(obj.date_fin), obj.nuits(obj.date_fin)
        attendus = None
        if obj.statut == 'SOUMIS':
            attendus = ', '.join(u.get_full_name() or u.username for u in approbateurs(obj.missionnaire)) or 'la direction'
        return {'per_diem': per_diem, 'hebergement': hebergement, 'jours': jours, 'nuits': nuits,
                'prevues': per_diem * jours + hebergement * nuits + obj.frais_transport, 'attendus': attendus,
                'solde': obj.solde(), 'complement': -obj.solde(),
                'paie_prevue': mois_en_lettres(obj.element.mois_debut) if obj.element_id else ''}


# ---------------------------------------------------------------- Recrutement (§ 7.5)

GR = 'Recrutement et carrière'


def _postes():
    return [(p.pk, str(p)) for p in Poste.objects.filter(actif=True)]


@enregistrer
class DemandesPersonnel(Ressource):
    """Écran 7.5.1 — demande de personnel : le besoin, son budget, son circuit de validation (RG-7.6), l'ouverture du poste."""
    modele = DemandePersonnel
    slug = 'demandes-personnel'
    groupe = GR
    colonnes = ('numero', 'intitule_poste', 'demandeur', 'motif', 'effectif', 'date_souhaitee', 'statut')
    recherche = ('numero', 'intitule', 'poste__intitule', 'demandeur__nom')
    filtres = ('statut', 'motif')
    champs = ['demandeur', 'motif', 'remplace', 'poste', 'intitule', 'categorie', 'service', 'usine', 'centre_cout', 'horaire',
              'effectif', 'salaire_mensuel', 'type_contrat', 'duree_cdd_mois', 'date_souhaitee', 'justification', 'profil']
    sections = [('Demande', ['numero', 'demandeur', 'motif', 'remplace', 'justification', 'statut', 'motif_refus']),
                ('Poste et affectation', ['intitule_poste', 'categorie', 'service', 'usine', 'centre_cout', 'horaire']),
                ('Effectif et budget', ['effectif', 'salaire_mensuel', 'masse_salariale', 'type_contrat', 'duree_cdd_mois',
                                        'date_souhaitee']),
                ('Offre d\'emploi', ['profil', 'ouverte_le', 'recrutes', 'pourvue_le']),
                ('Circuit de validation', ['saisie_par', 'date_soumission', 'approbateur', 'valideur_rh', 'valideur_dg'])]
    lignes = [Lignes('Candidatures', 'candidatures', ('numero', 'nom', 'etape', 'note_moyenne', 'statut'))]
    actions = [
        Action('soumettre', 'Soumettre la demande', rc.soumettre, lambda d: d.statut == 'BROUILLON', style='primaire'),
        Action('approuver', 'Valider', rc.approuver, lambda d: d.statut in DemandePersonnel.EN_ATTENTE, style='primaire'),
        Action('refuser', 'Refuser', rc.refuser, lambda d: d.statut in DemandePersonnel.EN_ATTENTE, style='danger',
               champs=[('motif', 'Motif du refus', 'text', True)]),
        Action('ouvrir', 'Ouvrir le poste', rc.ouvrir, lambda d: d.statut == 'APPROUVEE', style='primaire',
               champs=[('poste', 'Poste ouvert (pour une création : le poste créé au paramétrage)', Choix(_postes), False)]),
        Action('annuler', 'Annuler la demande', rc.annuler, lambda d: d.statut not in ('POURVUE', 'REFUSEE', 'ANNULEE'),
               champs=[('motif', 'Motif de l\'annulation', 'text', False)]),
    ]
    suppression = True
    gabarit = 'rh/_demande_personnel.html'

    def peut_agir(self, user):                      # tout collaborateur exprime un besoin ; le service RH saisit pour lui
        return fiche(user) is not None or gestionnaire(user)

    def peut_voir(self, user):
        return self.peut_agir(user) or a_role(user, DIRECTION)

    def queryset(self, request):
        return rc.demandes_visibles(request.user).select_related('demandeur', 'poste')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def autorise(self, action, obj, user):
        if action.code in ('approuver', 'refuser'):
            return rc.decide(obj, user)
        if action.code == 'ouvrir':
            return gestionnaire(user)
        return obj.demandeur.utilisateur_id == user.pk or gestionnaire(user)

    def initial(self, request):
        moi = fiche(request.user)
        return {**({'demandeur': moi.pk} if moi else {}), **super().initial(request)}

    def formulaire(self, form, request, obj):
        salaries = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['demandeur'].queryset = salaries if gestionnaire(request.user) else salaries.filter(utilisateur=request.user)
        form.fields['remplace'].queryset = Tiers.objects.filter(type='SALARIE')
        form.fields['poste'].queryset = Poste.objects.filter(actif=True)
        form.fields['centre_cout'].queryset = form.fields['centre_cout'].queryset.filter(actif=True)    # l'horaire : par le modèle

    def liens(self, obj):
        return [('Saisir une candidature', reverse('creer', args=['candidatures']) + f'?demande={obj.pk}')] if obj.statut == 'OUVERTE' else []

    def contexte(self, obj, request):
        attendus = None
        if obj.statut == 'SOUMISE':
            attendus = ', '.join(u.get_full_name() or u.username for u in approbateurs(obj.demandeur))
        elif obj.statut in ('VALIDATION_RH', 'VALIDATION_DG'):
            attendus = 'le service RH' if obj.statut == 'VALIDATION_RH' else 'la direction'
        return {'attendus': attendus, 'direction': rc.direction_requise(obj), 'seuil': param('RECRUTEMENT_SEUIL_DIRECTION')}


def _motifs_refus():
    return [m for m in Candidature.MOTIFS_REFUS if m[0] != 'POSTE_POURVU']


@enregistrer
class Candidatures(Ressource):
    """Écran 7.5.2 — candidature : le pipeline du recrutement, les évaluations partagées, l'offre et l'embauche."""
    modele = Candidature
    slug = 'candidatures'
    groupe = GR
    colonnes = ('numero', 'nom', 'demande', 'etape', 'origine', 'date_reception', 'note_moyenne', 'statut')
    recherche = ('numero', 'nom', 'telephone', 'email')
    filtres = ('statut', 'etape', 'origine', 'demande')
    periode = 'date_reception'
    champs = ['demande', 'nom', 'sexe', 'date_naissance', 'telephone', 'email', 'localite', 'situation_matrimoniale',
              'enfants_a_charge', 'origine', 'coopte_par', 'date_reception']
    sections = [('Candidat', ['numero', 'nom', 'sexe', 'date_naissance', 'telephone', 'email', 'localite', 'situation_matrimoniale',
                              'enfants_a_charge']),
                ('Candidature', ['demande', 'origine', 'coopte_par', 'date_reception', 'etape', 'statut', 'motif_refus',
                                 'motif_precision', 'note_moyenne']),
                ('Proposition et décision d\'embauche', ['type_contrat', 'mode_remuneration', 'salaire_propose', 'essai_mois',
                                                         'date_prise_fonction', 'date_fin_cdd', 'salarie'])]
    lignes = [Lignes('Évaluations', 'evaluations', ('date', 'type', 'evaluateur', 'note', 'avis'),
                     champs=['date', 'type', 'evaluateur', 'note', 'avis'], editable=lambda c: c.statut == 'EN_COURS')]
    actions = [
        Action('avancer', 'Étape suivante', rc.avancer, lambda c: c.statut == 'EN_COURS' and not c.etape.proposition, style='primaire'),
        Action('proposer', 'Faire une proposition', rc.proposer, lambda c: c.statut == 'EN_COURS',
               champs=[('type_contrat', 'Contrat', Contrat.TYPES, True), ('mode', 'Rémunération', Contrat.MODES, True),
                       ('salaire', 'Salaire proposé — mensuel, ou de l\'heure', 'number', True),
                       ('essai_mois', 'Période d\'essai (mois)', 'number', False),
                       ('date_prise_fonction', 'Prise de fonction', 'date', True), ('date_fin', 'Terme d\'un CDD', 'date', False)]),
        Action('recruter', 'Recruter', rc.recruter, lambda c: c.statut == 'EN_COURS' and c.etape.proposition, style='primaire',
               champs=[('badge', 'Badge ou identifiant de pointage', 'text', False)]),
        Action('refuser', 'Refuser', rc.refuser_candidature, lambda c: c.statut == 'EN_COURS', style='danger',
               champs=[('motif', 'Motif', Choix(_motifs_refus), True), ('precision', 'Précision', 'text', False)]),
        Action('desister', 'Désistement du candidat', rc.desister, lambda c: c.statut == 'EN_COURS',
               champs=[('precision', 'Précision', 'text', False)]),
    ]
    pieces = True
    gabarit = 'rh/_candidature.html'

    def peut_agir(self, user):                      # le service RH tient le pipeline ; l'encadrement évalue ses candidats
        return gestionnaire(user) or s.encadre(user)

    def peut_voir(self, user):
        return self.peut_agir(user) or a_role(user, DIRECTION)

    def queryset(self, request):                    # les candidatures des demandes qu'il voit
        return Candidature.objects.select_related('demande__poste', 'etape').filter(demande__in=rc.demandes_visibles(request.user))

    def modifiable(self, obj):
        return obj.statut == 'EN_COURS'

    def autorise(self, action, obj, user):
        return gestionnaire(user)

    def initial(self, request):
        return {'date_reception': s.aujourd_hui(), **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['demande'].queryset = rc.demandes_visibles(request.user).filter(statut='OUVERTE')
        form.fields['coopte_par'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)

    def contexte(self, obj, request):
        categorie = obj.demande.poste.categorie          # celle qui borne la période d'essai (RG-7.7)
        prise = PriseDeFonction.objects.filter(candidature=obj).first()
        return {'essai_max': categorie.essai_max_mois, 'categorie': categorie, 'prise': prise}


@enregistrer
class PrisesDeFonction(RessourceRH):
    """§ 7.5.4 — prise de fonction : déclaration CNPS, visite médicale et certificat d'aptitude (RG-7.7), équipements et accès,
    plan d'intégration."""
    modele = PriseDeFonction
    slug = 'prises-de-fonction'
    groupe = GR
    colonnes = ('date_prise_fonction', 'salarie', 'contrat', 'declaration_cnps', 'visite_medicale', 'complete')
    recherche = ('salarie__nom', 'salarie__code')
    creation = False
    champs = ['declaration_cnps', 'visite_medicale', 'materiel', 'acces', 'referent', 'plan_integration']
    sections = [('Prise de fonction', ['salarie', 'candidature', 'contrat', 'date_prise_fonction', 'complete']),
                ('Démarches d\'embauche', ['declaration_cnps', 'echeance_cnps', 'visite_medicale', 'certificat']),
                ('Équipements et intégration', ['salarie__badge', 'materiel', 'acces', 'referent', 'plan_integration'])]
    pieces = True
    gabarit = 'rh/_prise_de_fonction.html'

    def queryset(self, request):
        return PriseDeFonction.objects.select_related('salarie', 'contrat', 'candidature')

    def formulaire(self, form, request, obj):
        form.fields['referent'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)

    def liens(self, obj):
        return [('Fiche de l\'employé', reverse('detail', args=['collaborateurs', obj.salarie_id])),
                ('Contrat', reverse('detail', args=['contrats-travail', obj.contrat_id]))]

    def contexte(self, obj, request):
        prochain = carriere.echeance(obj.date_prise_fonction, 1)
        return {'manquants': obj.manquants(), 'alertes': obj.alertes(), 'premier_entretien': prochain}


# ---------------------------------------------------------------- Formation et suivi de carrière (§ 7.6)

class RessourceFormation(Ressource):
    """La formation : tenue par le service RH, consultée par la direction."""
    groupe = GR

    def peut_agir(self, user):
        return gestionnaire(user)

    def peut_voir(self, user):
        return gestionnaire(user) or a_role(user, DIRECTION)

    def autorise(self, action, obj, user):
        return gestionnaire(user)


@enregistrer
class PlanFormation(RessourceFormation):
    """§ 7.6.1 — action du plan de formation : origine, bénéficiaires, coût, période, éligibilité au FDFP."""
    modele = ActionFormation
    slug = 'plan-formation'
    colonnes = ('annee', 'trimestre', 'intitule', 'origine', 'type', 'cout_prevu', 'eligible_fdfp', 'realisee')
    recherche = ('intitule',)
    filtres = ('origine', 'type', 'eligible_fdfp', 'annulee')
    champs = ['annee', 'intitule', 'origine', 'type', 'competence', 'niveau_vise', 'beneficiaires', 'postes', 'entretien', 'trimestre',
              'cout_prevu', 'centre_cout', 'eligible_fdfp', 'dossier_fdfp', 'financement_demande', 'financement_obtenu', 'annulee']
    sections = [('Action de formation', ['annee', 'trimestre', 'intitule', 'origine', 'type', 'entretien', 'annulee']),
                ('Compétence développée', ['competence', 'niveau_vise']),
                ('Coût et financement', ['cout_prevu', 'cout_reel', 'centre_cout', 'eligible_fdfp', 'dossier_fdfp',
                                         'financement_demande', 'financement_obtenu'])]
    lignes = [Lignes('Sessions', 'sessions', ('numero', 'organisme', 'date_debut', 'date_fin', 'duree_heures', 'cout', 'statut'))]
    gabarit = 'rh/_action_formation.html'

    def initial(self, request):
        return {'annee': s.aujourd_hui().year, **super().initial(request)}

    def formulaire(self, form, request, obj):
        form.fields['beneficiaires'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)
        form.fields['competence'].queryset = Competence.objects.filter(actif=True)
        form.fields['postes'].queryset = Poste.objects.filter(actif=True)
        for champ in ('beneficiaires', 'postes'):
            form.fields[champ].widget.attrs['size'] = 8

    def liens(self, obj):
        return [] if obj.annulee else [('Programmer une session', reverse('creer', args=['sessions-formation']) + f'?action={obj.pk}')]

    def contexte(self, obj, request):
        return {'concernes': Tiers.objects.filter(pk__in=carriere.beneficiaires(obj)).order_by('nom')}


def _constater_visible(participant):
    return participant.session.statut == 'VALIDEE' and participant.resultat == 'ATTENTE'


@enregistrer
class SessionsFormation(RessourceFormation):
    """Écran 7.6.2 — session de formation : séances, participants et présences, évaluation à chaud, résultat (RG-7.8)."""
    modele = SessionFormation
    slug = 'sessions-formation'
    colonnes = ('numero', 'action', 'organisme', 'date_debut', 'date_fin', 'duree_heures', 'cout', 'statut')
    recherche = ('numero', 'action__intitule', 'organisme')
    filtres = ('statut',)
    periode = 'date_debut'
    champs = ['action', 'organisme', 'formateur', 'lieu', 'date_debut', 'date_fin', 'duree_heures', 'cout']   # action : non annulée
    sections = [('Session', ['numero', 'action', 'action__competence', 'action__niveau_vise', 'organisme', 'formateur', 'lieu',
                             'statut', 'validee_par']),
                ('Dates et coût', ['date_debut', 'date_fin', 'duree_heures', 'cout'])]
    lignes = [Lignes('Séances', 'seances', ('date', 'heures'), champs=['date', 'heures'], editable=lambda x: x.statut == 'PLANIFIEE'),
              Lignes('Participants', 'participants', ('salarie', 'presence', 'resultat', 'satisfaction', 'quiz', 'attestation'),
                     champs=['salarie', 'resultat', 'satisfaction', 'quiz', 'attestation'], editable=lambda x: x.statut == 'PLANIFIEE',
                     actions=[Action('constater', 'Constater le résultat', carriere.constater, _constater_visible,
                                     champs=[('resultat', 'Résultat', [('VALIDE', 'Validé'), ('NON_ACQUIS', 'Non acquis')], True)])])]
    actions = [
        Action('valider', 'Valider la session', carriere.valider_session, lambda x: x.statut == 'PLANIFIEE', style='primaire',
               confirmer='Valider la session ? Les participants dont l\'acquis est validé verront leur fiche de compétences mise à jour.'),
        Action('annuler', 'Annuler la session', carriere.annuler_session, lambda x: x.statut == 'PLANIFIEE', style='danger',
               confirmer='Annuler cette session ?'),
    ]
    suppression = True
    pieces = True
    gabarit = 'rh/_session.html'

    def queryset(self, request):
        return SessionFormation.objects.select_related('action')

    def modifiable(self, obj):
        return obj.statut == 'PLANIFIEE'

    def initial(self, request):
        initial = super().initial(request)
        action = ActionFormation.objects.filter(pk=initial.get('action') or 0).first() if str(initial.get('action', '')).isdigit() else None
        return {'organisme': 'Interne' if action and action.type == 'INTERNE' else '', **initial}

    def formulaire_ligne(self, lignes, form, request, obj):
        if lignes.attr == 'participants':
            form.fields['salarie'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)

    def liens(self, obj):
        return [('Relever les présences', reverse('rh-presences', args=[obj.pk]))] if obj.statut == 'PLANIFIEE' else []


@enregistrer
class Entretiens(Ressource):
    """Écran 7.6.3 — entretien de carrière : auto-évaluation, évaluation du responsable, compétences, objectifs (RG-7.9)."""
    modele = EntretienCarriere
    slug = 'entretiens'
    groupe = GR
    titre = 'Entretiens de carrière'
    colonnes = ('numero', 'salarie', 'type', 'echeance', 'responsable', 'statut', 'date_realisation', 'note_globale')
    recherche = ('numero', 'salarie__nom', 'salarie__code')
    filtres = ('statut', 'type')
    periode = 'echeance'
    creation = False
    champs = ['responsable', 'evaluation', 'note_globale', 'objectifs']
    sections = [('Entretien', ['numero', 'salarie', 'type', 'echeance', 'responsable', 'statut', 'date_realisation']),
                ('Bilan', ['auto_evaluation', 'evaluation', 'note_globale', 'objectifs'])]
    lignes = [Lignes('Compétences évaluées', 'competences', ('competence', 'niveau', 'commentaire'),
                     champs=['competence', 'niveau', 'commentaire'], editable=lambda e: e.statut == 'A_REALISER'),
              Lignes('Actions de formation associées', 'formations', ('annee', 'intitule', 'type', 'realisee'))]
    actions = [
        Action('auto_evaluer', 'Auto-évaluation', carriere.auto_evaluer, lambda e: e.statut == 'A_REALISER',
               champs=[('texte', 'Votre bilan de la période écoulée', 'text', True)]),
        Action('realiser', 'Réaliser l\'entretien', carriere.realiser, lambda e: e.statut == 'A_REALISER', style='primaire',
               confirmer='Clore l\'entretien ? Les niveaux évalués seront portés à la fiche de compétences.'),
        Action('annuler', 'Annuler', carriere.annuler_entretien, lambda e: e.statut == 'A_REALISER', style='danger'),
    ]
    gabarit = 'rh/_entretien.html'

    def peut_agir(self, user):
        return fiche(user) is not None or gestionnaire(user)

    def peut_voir(self, user):
        return self.peut_agir(user) or a_role(user, DIRECTION)

    def queryset(self, request):
        return carriere.entretiens_visibles(request.user).select_related('salarie', 'responsable')

    def modifiable(self, obj):
        return obj.statut == 'A_REALISER'

    def peut_modifier(self, obj, user):             # l'évaluation revient au responsable, jamais à l'intéressé
        return carriere.conduit(obj, user)

    def lignes_modifiables(self, lignes, obj, user):
        return carriere.conduit(obj, user)

    def autorise(self, action, obj, user):
        if action.code == 'auto_evaluer':
            return obj.salarie.utilisateur_id == user.pk
        if action.code == 'realiser':
            return carriere.conduit(obj, user)
        return gestionnaire(user)

    def formulaire(self, form, request, obj):     # les compétences évaluées : actives, par le modèle
        form.fields['responsable'].queryset = Tiers.objects.filter(type='SALARIE', actif=True)

    def contexte(self, obj, request):
        niveaux = carriere.niveaux_actuels([obj.salarie])
        actuelles = sorted(((Competence.objects.get(pk=c), n) for (_, c), n in niveaux.items()), key=lambda x: (x[0].famille, x[0].code))
        precedent = obj.salarie.entretiens.filter(rang__lt=obj.rang, statut='REALISE').order_by('-rang').first()
        return {'actuelles': actuelles, 'precedent': precedent, 'formations': obj.salarie.formations_suivies.select_related('session__action'),
                'proposer': reverse('creer', args=['plan-formation']) + f'?entretien={obj.pk}&origine=ENTRETIEN'
                if gestionnaire(request.user) else None}


# ---------------------------------------------------------------- Paramétrage

class ParametragePaie(Ressource):
    """Paramétrage de la paie et des missions : tenu par le service RH, consulté par la comptabilité et la direction."""
    groupe = P

    def peut_agir(self, user):
        return gestionnaire(user)

    def peut_voir(self, user):
        return paie.voit_la_paie(user)

    def autorise(self, action, obj, user):
        return gestionnaire(user)


@enregistrer
class Rubriques(ParametragePaie):
    """§ 7.3.1 et 7.3.2 — rubriques de paie ; leur mode de calcul vit dans des versions datées (RG-7.4)."""
    modele = RubriquePaie
    slug = 'rubriques-paie'
    colonnes = ('sequence', 'code', 'libelle', 'nature', 'categorie', 'calcul', 'actif')
    recherche = ('code', 'libelle')
    filtres = ('nature', 'categorie', 'actif')
    champs = ['code', 'libelle', 'nature', 'categorie', 'sequence', 'soumis_cotisations', 'soumis_impot', 'affichage',
              'compte_charge', 'compte_tiers', 'par_salarie', 'actif']
    sections = [('Rubrique', ['code', 'libelle', 'nature', 'categorie', 'sequence', 'calcul', 'actif']),
                ('Assujettissement et affichage', ['soumis_cotisations', 'soumis_impot', 'affichage']),
                ('Comptabilisation', ['compte_charge', 'compte_tiers', 'par_salarie'])]
    lignes = [Lignes('Versions — mode de calcul par date d\'effet', 'versions',
                     ('date_effet', 'mode', 'montant', 'taux', 'base', 'plafond', 'formule'),
                     champs=['date_effet', 'mode', 'montant', 'taux', 'base', 'plafond', 'formule'])]
    gabarit = 'rh/_rubrique.html'

    def queryset(self, request):
        return RubriquePaie.objects.prefetch_related('versions')

    def contexte(self, obj, request):
        precedentes = RubriquePaie.objects.filter(sequence__lt=obj.sequence).values_list('code', 'libelle')
        return {'donnees': DONNEES_PAIE.items(), 'agregats': AGREGATS.items(), 'fonctions': FONCTIONS_PAIE.items(),
                'precedentes': precedentes, 'structures': obj.structures.all()}


@enregistrer
class Structures(ParametragePaie):
    """§ 7.3.2 — structures de paie : les rubriques appliquées à une catégorie de collaborateurs."""
    modele = StructurePaie
    slug = 'structures-paie'
    colonnes = ('code', 'libelle', 'mode', 'par_defaut', 'actif')
    champs = ['code', 'libelle', 'mode', 'par_defaut', 'rubriques', 'actif']
    sections = [('Structure de paie', ['code', 'libelle', 'mode', 'par_defaut', 'actif'])]
    lignes = [Lignes('Rubriques, dans l\'ordre du calcul', 'rubriques', ('sequence', 'code', 'libelle', 'nature', 'calcul'))]

    def formulaire(self, form, request, obj):
        form.fields['rubriques'].widget.attrs['size'] = 16
        form.fields['rubriques'].queryset = RubriquePaie.objects.filter(actif=True)


def _libre(bareme):
    return not bareme.utilise()


@enregistrer
class BaremesImpot(ParametragePaie):
    """§ 7.3.3 — barème de l'impôt sur les traitements et salaires et réduction pour charges de famille, par date d'effet."""
    modele = BaremeImpot
    slug = 'baremes-impot'
    colonnes = ('date_effet', 'libelle', 'utilise')
    champs = ['date_effet', 'libelle']
    sections = [('Barème', ['libelle', 'date_effet', 'utilise'])]
    lignes = [Lignes('Tranches mensuelles', 'tranches', ('plancher', 'taux'), champs=['plancher', 'taux'], editable=_libre),
              Lignes('Réduction d\'impôt pour charges de famille', 'reductions', ('parts', 'montant'), champs=['parts', 'montant'],
                     editable=_libre)]
    actions = [Action('dupliquer', 'Préparer le barème suivant', paie.dupliquer_bareme,
                      champs=[('date', 'Date d\'effet', 'date', True), ('libelle', 'Libellé — la loi de finances', 'text', True)])]
    suppression = True
    gabarit = 'rh/_bareme.html'

    def modifiable(self, obj):
        return _libre(obj)


@enregistrer
class BaremeMissions(ParametragePaie):
    """§ 7.4.2 — barème des indemnités de mission selon la catégorie, la destination et la durée."""
    modele = BaremeMission
    slug = 'bareme-missions'
    colonnes = ('destination', 'categorie', 'duree_min', 'per_diem', 'hebergement')
    filtres = ('destination', 'categorie')
    champs = ['destination', 'categorie', 'duree_min', 'per_diem', 'hebergement']
    suppression = True


@enregistrer
class EtapesRecrutement(RessourceRH):
    """§ 7.5.2 — étapes du pipeline des candidatures, dans leur ordre."""
    modele = EtapeRecrutement
    slug = 'etapes-recrutement'
    groupe = P
    colonnes = ('ordre', 'libelle', 'proposition', 'actif')
    champs = ['ordre', 'libelle', 'proposition', 'actif']


@enregistrer
class Competences(RessourceRH):
    """§ 7.6.3 — référentiel de compétences, par famille de métiers."""
    modele = Competence
    slug = 'competences'
    groupe = P
    colonnes = ('famille', 'code', 'libelle', 'type', 'actif')
    recherche = ('code', 'libelle', 'famille')
    filtres = ('type', 'actif')
    champs = ['code', 'libelle', 'famille', 'type', 'actif']


@enregistrer
class NiveauxCompetence(RessourceRH):
    modele = NiveauCompetence
    slug = 'niveaux-competence'
    groupe = P
    colonnes = ('rang', 'libelle')
    champs = ['rang', 'libelle']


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
page(GP, 'Journal de paie', 'rh-journal-paie', paie.voit_la_paie)
page(GP, 'Déclarations sociales et fiscale', 'rh-declarations', paie.voit_la_paie)
page(GP, 'Masse salariale', 'rh-masse-salariale', paie.voit_les_couts)
page(GP, 'Suivi des avances de mission', 'rh-avances-missions', ms.voit_les_avances)
page(GP, 'Coût des missions', 'rh-cout-missions', paie.voit_les_couts)
page(GR, 'Tableau du recrutement', 'rh-recrutement', lambda u: gestionnaire(u) or a_role(u, DIRECTION))
page(GR, 'Bilan du plan de formation', 'rh-plan-formation', lambda u: gestionnaire(u) or a_role(u, DIRECTION))
page(GR, 'Suivi des formations', 'rh-suivi-formations', lambda u: gestionnaire(u) or a_role(u, DIRECTION))
page(GR, 'Matrice des compétences', 'rh-competences', lambda u: gestionnaire(u) or s.encadre(u) or a_role(u, DIRECTION))
page(GR, 'Registre des entretiens', 'rh-entretiens', lambda u: gestionnaire(u) or s.encadre(u) or a_role(u, DIRECTION))
