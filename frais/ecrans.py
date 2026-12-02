"""Écrans du module 6 : notes de frais."""
from django.urls import reverse
from django.utils import timezone

from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.models import Campagne, CentreCout, CompteTresorerie, Tiers, ZoneCollecte, code_devise_societe
from rh.models import OrdreMission
from . import services as s
from .models import CategorieFrais, NoteFrais, RemboursementFrais

G = 'Notes de frais'
COMPTABLES = [COMPTA, ADMIN]


def _choix(modele, **filtres):
    return Choix(lambda: [(o.pk, str(o)) for o in modele.objects.filter(**filtres)])


@enregistrer
class Notes(Ressource):
    """Écrans 6.1 à 6.3 — la note de frais, de sa saisie par le collaborateur à sa comptabilisation."""
    modele = NoteFrais
    slug = 'notes-frais'
    groupe = G
    colonnes = ('numero', 'date', 'collaborateur', 'objet', 'total', 'statut')
    recherche = ('numero', 'objet', 'collaborateur__nom')
    filtres = ('statut',)
    periode = 'date'
    champs = ['collaborateur', 'date', 'objet', 'mission', 'centre_cout', 'zone', 'campagne']
    sections = [('Note de frais', ['numero', 'collaborateur', 'date', 'objet', 'mission', 'statut', 'motif_refus']),
                ('Imputation analytique par défaut', ['centre_cout', 'zone', 'campagne']),
                ('Montants', ['total', 'tva', 'charge']),
                ('Suivi', ['saisie_par', 'approbateur', 'date_comptable', 'ecriture'])]
    lignes = [Lignes(
        'Dépenses', 'depenses',
        ('date', 'categorie', 'libelle', 'justificatif', 'montant_devise', 'devise', 'taux_change', 'montant', 'tva_deductible',
         'charge', 'affectation'),
        champs=['date', 'categorie', 'libelle', 'devise', 'montant_devise', 'taux_change', 'tva', 'justificatif', 'centre_cout',
                'zone', 'campagne'],
        # Treize colonnes : en-têtes courts, sans quoi le tableau déborde même d'un écran de 1920 pixels.
        entetes={'montant_devise': 'Montant payé', 'taux_change': 'Cours', 'montant': 'Contre-valeur'},
        editable=lambda n: n.statut == 'BROUILLON', pieces=True,
        actions=[
            Action('requalifier', 'Catégorie et TVA', s.requalifier_depense, lambda d: d.note.statut == 'APPROUVEE',
                   roles=COMPTABLES, champs=[('categorie', 'Catégorie', _choix(CategorieFrais, actif=True), False),
                                             ('tva', 'TVA récupérable (vide : calculée)', 'number', False)]),
            Action('imputer', 'Imputation', s.corriger_imputation_depense, lambda d: d.note.statut in s.SUIVIES,
                   roles=COMPTABLES + [CDG],
                   champs=[('centre_cout', 'Compte analytique', _choix(CentreCout, actif=True, type__in=('PRINCIPAL', 'INDIRECT')),
                            False),
                           ('zone', 'Zone de collecte', _choix(ZoneCollecte, actif=True), False),
                           ('campagne', 'Campagne', _choix(Campagne), False)])]),
              Lignes('Remboursements', 'lignes_remboursement',
                     ('remboursement', 'remboursement__date', 'remboursement__statut', 'montant'))]
    actions = [
        Action('soumettre', 'Soumettre', s.soumettre, lambda n: n.statut == 'BROUILLON', style='primaire'),
        Action('reprendre', 'Reprendre en brouillon', s.reprendre, lambda n: n.statut in ('SOUMISE', 'REFUSEE')),
        Action('approuver', 'Approuver', s.approuver, lambda n: n.statut == 'SOUMISE', style='primaire'),
        Action('refuser', 'Refuser', s.refuser, lambda n: n.statut in ('SOUMISE', 'APPROUVEE'), style='danger',
               champs=[('motif', 'Motif du refus', 'text', True)]),
        Action('comptabiliser', 'Comptabiliser', s.comptabiliser, lambda n: n.statut == 'APPROUVEE', style='primaire',
               roles=COMPTABLES, champs=[('date', 'Date comptable (vide : date de la note)', 'date', False)]),
    ]
    suppression = True
    pieces = True
    gabarit = 'frais/_note.html'

    def queryset(self, request):
        return s.visibles(request.user).select_related('collaborateur')

    def peut_agir(self, user):
        """Saisir ou compléter une note : avoir une fiche de salarié, ou saisir pour le compte des collaborateurs."""
        return s.fiche(user) is not None or s.saisit_pour_autrui(user)

    def peut_voir(self, user):                      # ce que chacun y voit est filtré note par note (queryset)
        return self.peut_agir(user) or a_role(user, [CDG, DG])

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def sections_pour(self, obj):
        """Une note due ou remboursée montre ce qui a été payé et ce qui reste dû (§ 5.6.3) ; pas celle d'une mission,
        réglée à son décompte."""
        if obj.statut not in ('COMPTABILISEE', 'REMBOURSEE') or obj.mission_id:
            return self.sections
        rang = next(i for i, (titre, _champs) in enumerate(self.sections) if titre == 'Montants') + 1
        return self.sections[:rang] + [('Remboursement', ['rembourse', 'reste'])] + self.sections[rang:]

    def autorise(self, action, obj, user):
        if action.code in ('soumettre', 'reprendre'):
            return s._auteur(obj, user)
        if action.code == 'approuver' or (action.code == 'refuser' and obj.statut == 'SOUMISE'):
            return s.peut_approuver(obj, user)
        if action.code == 'refuser':                  # note approuvée : le rejet revient à la comptabilité
            return a_role(user, [COMPTA])
        return True

    def initial(self, request):
        moi = s.fiche(request.user)
        initial = {'date': timezone.localdate(), **({'collaborateur': moi.pk} if moi else {}), **super().initial(request)}
        mission = OrdreMission.objects.filter(pk=initial['mission']).first() if str(initial.get('mission', '')).isdigit() else None
        if mission is not None:                     # les frais d'une mission suivent son imputation analytique
            for champ in ('centre_cout', 'zone', 'campagne'):
                initial.setdefault(champ, getattr(mission, f'{champ}_id'))
        return initial

    def formulaire(self, form, request, obj):
        salaries = Tiers.objects.filter(type='SALARIE', actif=True)
        if not s.saisit_pour_autrui(request.user):                    # un collaborateur ne saisit que ses propres notes
            salaries = salaries.filter(utilisateur=request.user)
        if 'collaborateur' in form.fields:
            form.fields['collaborateur'].queryset = salaries
        # Seule une mission approuvée et pas encore décomptée reçoit des frais (§ 7.4.3).
        form.fields['mission'].queryset = OrdreMission.objects.filter(statut='APPROUVE', missionnaire__in=salaries)
        for champ in ('centre_cout', 'zone'):
            form.fields[champ].queryset = form.fields[champ].queryset.filter(actif=True)

    def apres_enregistrement(self, obj, request):
        if obj.saisie_par_id is None:
            obj.saisie_par = request.user
            obj.save()

    def liens(self, obj):
        liens = []
        if obj.statut == 'COMPTABILISEE' and obj.mission_id is None and obj.en_preparation() is None:
            liens.append(('Rembourser', reverse('creer', args=['remboursements-frais']) + f'?collaborateur={obj.collaborateur_id}'))
        return liens

    def contexte(self, obj, request):
        return {'apercu': s.apercu_ecriture(obj) if obj.statut in s.SUIVIES else None,
                'approbateurs': s.approbateurs(obj.collaborateur) if obj.statut == 'SOUMISE' else None}


@enregistrer
class Remboursements(Ressource):
    """Écran 6.4 — remboursement du collaborateur : un paiement pour ses notes comptabilisées."""
    modele = RemboursementFrais
    slug = 'remboursements-frais'
    groupe = G
    colonnes = ('numero', 'date', 'collaborateur', 'compte_tresorerie', 'mode', 'reference', 'total', 'statut')
    recherche = ('numero', 'reference', 'collaborateur__nom')
    filtres = ('statut',)
    periode = 'date'
    champs = ['collaborateur', 'date', 'compte_tresorerie', 'mode', 'reference']
    sections = [('Remboursement', ['numero', 'collaborateur', 'date', 'compte_tresorerie', 'mode', 'reference', 'total', 'statut'])]
    # Le comptable baisse le montant d'une note ou la retire ; « Reprendre les notes dues » la rend (§ 5.6.3).
    lignes = [Lignes('Notes remboursées', 'lignes', ('note', 'note__date', 'note__objet', 'note__total', 'montant'),
                     champs=['montant'], editable=lambda r: r.statut == 'BROUILLON', ajout=False,
                     prefetch=('note__depenses',))]
    actions = [
        Action('reprendre', 'Reprendre les notes dues', s.rattacher_notes, lambda r: r.statut == 'BROUILLON'),
        Action('valider', 'Valider le paiement', s.valider_remboursement, lambda r: r.statut == 'BROUILLON', style='primaire',
               confirmer='Valider ce remboursement ? Les notes seront soldées et le paiement comptabilisé.'),
    ]
    suppression = True
    roles = COMPTABLES

    def peut_voir(self, user):                      # données individuelles : ni la direction ni les autres profils
        return self.peut_agir(user) or s.gestionnaire(user)

    def queryset(self, request):
        return RemboursementFrais.objects.select_related('collaborateur', 'compte_tresorerie')

    def modifiable(self, obj):
        return obj.statut == 'BROUILLON'

    def initial(self, request):
        initial = {'date': timezone.localdate(), **super().initial(request)}
        collaborateur = Tiers.objects.filter(type='SALARIE', pk=initial.get('collaborateur') or 0).first() \
            if str(initial.get('collaborateur', '')).isdigit() else None
        if collaborateur is not None:               # payé comme le collaborateur le souhaite
            initial.setdefault('mode', collaborateur.mode_reglement)
            compte = CompteTresorerie.objects.filter(actif=True, devise=code_devise_societe(),
                                                     mode_defaut=collaborateur.mode_reglement).first()
            if compte is not None:
                initial.setdefault('compte_tresorerie', compte.pk)
        return initial

    def formulaire(self, form, request, obj):
        form.fields['collaborateur'].queryset = Tiers.objects.filter(type='SALARIE')
        form.fields['compte_tresorerie'].queryset = CompteTresorerie.objects.filter(actif=True, devise=code_devise_societe())

    def apres_enregistrement(self, obj, request):
        s.liberer_notes_etrangeres(obj)             # si le collaborateur vient d'être changé
        if not obj.lignes.exists():
            s.rattacher_notes(obj)


@enregistrer
class Categories(Ressource):
    """§ 6.2 — catégories de dépenses et leur compte de charge."""
    modele = CategorieFrais
    slug = 'categories-frais'
    groupe = G
    colonnes = ('code', 'libelle', 'compte', 'tva_recuperable', 'actif')
    champs = ['code', 'libelle', 'compte', 'tva_recuperable', 'actif']
    roles = COMPTABLES
    lecteurs = [CDG]


page(G, 'Remboursements à effectuer', 'frais-a-rembourser', COMPTABLES)
