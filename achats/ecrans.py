"""Écrans du module 2."""
from decimal import Decimal

from django.urls import reverse

from core.approbations import actions_circuit, autorise_circuit, etat_circuit, roles_approbateurs
from core.crud import Action, Choix, Lignes, Ressource, a_role, enregistrer, page
from core.ecrans import ACHATS, ADMIN, CDG, COMPTA, DG, MAGASIN
from core.models import ZERO, CentreCout, Entrepot, Tiers
from . import avenants
from . import services as s
from .models import (AvenantCommande, CommandeAchat, DemandeAchat, DossierImport, Inventaire, Offre, Reception,
                     SortieStock, TransfertStock, fournisseur_generique)

G = 'Achats et stock'
ACHETEURS = [ACHATS, ADMIN]
MAGASINIERS = [MAGASIN, ADMIN]
MOTIF = [('motif', 'Motif du refus', 'text', False)]
MOTIF_AVENANT = [('motif', 'Motif', 'text', True)]


def _sans_avenant_ouvert(cmd):
    return cmd.statut == 'VALIDEE' and avenants.ouvert(cmd) is None


def _sans_generique(form):
    """Le fournisseur générique des demandes d'achat ne reçoit ni offre ni commande (M2-3)."""
    g = fournisseur_generique()
    if g is not None and 'fournisseur' in form.fields:
        form.fields['fournisseur'].queryset = form.fields['fournisseur'].queryset.exclude(pk=g.pk)


@enregistrer
class Demandes(Ressource):
    modele = DemandeAchat
    slug = 'demandes-achat'
    groupe = G
    pieces = True
    colonnes = ('numero', 'date', 'objet', 'fournisseur', 'demandeur', 'entrepot', 'date_besoin', 'statut')
    recherche = ('numero', 'objet')
    filtres = ('statut',)
    champs = ['date', 'objet', 'fournisseur', 'date_besoin', 'entrepot']
    sections = [('', ['numero', 'date', 'objet', 'fournisseur', 'demandeur', 'date_besoin', 'entrepot', 'statut',
                      'offre_retenue'])]
    lignes = [
        Lignes('Articles demandés', 'lignes', ('article', 'quantite', 'unite', 'centre_cout', 'commentaire'),
               champs=['article', 'quantite', 'centre_cout', 'commentaire'], editable=lambda d: d.statut in ('BROUILLON', 'REFUSEE')),
        Lignes('Offres reçues', 'offres', ('fournisseur', 'date', 'reference', 'delai_jours', 'total', 'devise', 'total_fcfa', 'retenue')),
        Lignes('Commandes', 'commandes', ('numero', 'date', 'fournisseur', 'total_fcfa', 'statut')),
    ]
    actions = [
        Action('soumettre', 'Soumettre', s.soumettre_demande, lambda d: d.statut in ('BROUILLON', 'REFUSEE'), style='primaire'),
        Action('approuver', 'Approuver', s.approuver_demande, lambda d: d.statut == 'SOUMISE', style='primaire', roles=ACHETEURS + [DG]),
        Action('refuser', 'Refuser', s.refuser_demande, lambda d: d.statut == 'SOUMISE', style='danger', roles=ACHETEURS + [DG], champs=MOTIF),
    ]
    roles = None                      # tout collaborateur peut exprimer un besoin
    lecteurs = None

    def modifiable(self, obj):
        return obj.statut in ('BROUILLON', 'REFUSEE')

    def initial(self, request):
        valeurs = super().initial(request)
        g = fournisseur_generique()
        if g is not None:
            valeurs.setdefault('fournisseur', g.pk)
        return valeurs

    def formulaire(self, form, request, obj):
        form.fields['entrepot'].queryset = Entrepot.objects.filter(type='MAGASIN')
        form.fields['fournisseur'].queryset = form.fields['fournisseur'].queryset.filter(type='FRAIS_GENERAUX', actif=True)

    def apres_enregistrement(self, obj, request):
        if not obj.demandeur_id:
            obj.demandeur = request.user
            obj.save()

    def liens(self, obj):
        if obj.statut in ('APPROUVEE', 'COMMANDEE'):
            liens = [('Tableau comparatif des offres', reverse('comparatif', args=[obj.pk]))]
            if obj.statut == 'APPROUVEE':
                liens.append(('Saisir une offre', reverse('creer', args=['offres']) + f'?demande={obj.pk}'))
            return liens
        return []


@enregistrer
class Offres(Ressource):
    modele = Offre
    slug = 'offres'
    groupe = G
    titre = 'Appels d\'offres — offres reçues'
    pieces = True
    colonnes = ('demande', 'fournisseur', 'date', 'reference', 'delai_jours', 'total', 'devise', 'total_fcfa', 'retenue')
    recherche = ('demande__numero', 'fournisseur__nom')
    champs = ['demande', 'fournisseur', 'date', 'reference', 'devise', 'taux_change', 'delai_jours', 'conditions']
    sections = [('', ['demande', 'fournisseur', 'date', 'reference', 'devise', 'taux_change', 'delai_jours', 'conditions',
                      'total', 'total_fcfa', 'retenue'])]
    lignes = [Lignes('Prix proposés', 'lignes', ('article', 'quantite', 'prix_unitaire', 'montant'), champs=['prix_unitaire'],
                     editable=lambda o: o.demande.statut == 'APPROUVEE', supprimable=False, ajout=False)]
    actions = [Action('retenir', 'Retenir cette offre et créer la commande', s.retenir_offre,
                      lambda o: o.demande.statut == 'APPROUVEE', style='primaire', roles=ACHETEURS + [DG],
                      confirmer='Retenir cette offre ? La commande d\'achat correspondante sera créée.')]
    roles = ACHETEURS
    lecteurs = [COMPTA]

    def modifiable(self, obj):
        return obj.demande.statut == 'APPROUVEE'

    def formulaire(self, form, request, obj):
        _sans_generique(form)

    def apres_enregistrement(self, obj, request):
        s.preparer_offre(obj)

    def liens(self, obj):
        return [('Tableau comparatif', reverse('comparatif', args=[obj.demande_id]))]


@enregistrer
class Commandes(Ressource):
    modele = CommandeAchat
    slug = 'commandes-achat'
    groupe = G
    pieces = True
    colonnes = ('numero', 'date', 'fournisseur', 'demande', 'entrepot', 'total', 'devise', 'total_fcfa', 'statut')
    recherche = ('numero', 'fournisseur__nom', 'contrat_logistique__numero')
    filtres = ('statut',)
    champs = ['fournisseur', 'date', 'entrepot', 'devise', 'taux_change', 'conditions', 'bon_capex']
    sections = [('', ['numero', 'date', 'fournisseur', 'demande', 'entrepot', 'devise', 'taux_change', 'conditions',
                      'bon_capex', 'total', 'total_fcfa', 'statut', 'dossier_import']),
                ('Frais logistiques (module 5)', ['voyage', 'sous_contrat', 'contrat_logistique'])]
    lignes = [
        Lignes('Lignes de commande', 'lignes', ('article', 'precision', 'quantite', 'prix_unitaire', 'montant', 'centre_cout',
                                                 'cout_complet', 'quantite_recue', 'reste'),
               champs=['article', 'quantite', 'prix_unitaire', 'precision', 'centre_cout'],
               editable=lambda c: c.statut in ('BROUILLON', 'REFUSEE'), ajout=lambda c: not c.logistique(),
               # une commande d'appel garde au moins une ligne : sans objet, elle s'abandonne
               supprimable=lambda c: not c.logistique() or c.lignes.count() > 1),
        Lignes('Réceptions', 'receptions', ('numero', 'type', 'date', 'partielle', 'valeur', 'statut')),
        Lignes('Avenants et demandes d\'annulation', 'avenants', ('numero', 'date', 'nature', 'motif', 'statut', 'role_attendu')),
    ]
    actions = [
        Action('soumettre', 'Envoyer en validation', s.soumettre_commande, lambda c: c.statut in ('BROUILLON', 'REFUSEE'), style='primaire'),
        Action('valider', 'Valider la commande', s.valider_commande, lambda c: c.statut == 'SOUMISE', style='primaire', roles=[DG, ADMIN]),
        Action('refuser', 'Refuser', s.refuser_commande, lambda c: c.statut == 'SOUMISE', style='danger', roles=[DG, ADMIN], champs=MOTIF),
        Action('abandonner', 'Abandonner', s.abandonner_commande, lambda c: c.logistique() and c.statut in ('BROUILLON', 'REFUSEE'),
               style='danger', roles=ACHETEURS, champs=MOTIF_AVENANT,
               confirmer='Abandonner cette commande de frais logistiques ? Elle passera à « Annulée ».'),
        # Une commande validée ne se défait que par une demande approuvée selon son circuit (M2-1).
        Action('avenant', 'Préparer un avenant', avenants.preparer_avenant, _sans_avenant_ouvert, roles=ACHETEURS,
               champs=MOTIF_AVENANT),
        Action('annuler', 'Demander l\'annulation du reste', avenants.demander_annulation, _sans_avenant_ouvert, style='danger',
               roles=ACHETEURS, champs=MOTIF_AVENANT,
               confirmer='Demander l\'annulation de tout ce qui reste à recevoir ? La demande partira en approbation.'),
    ]
    roles = ACHETEURS
    lecteurs = [COMPTA, MAGASIN]

    def queryset_liste(self, request):
        qs = super().queryset_liste(request).prefetch_related('lignes')       # totaux : pas une requête par commande
        return qs.filter(CommandeAchat.LOGISTIQUES) if request.GET.get('logistique') == '1' else qs

    def modifiable(self, obj):
        # Une commande d'appel logistique naît d'un événement du module 5 : son en-tête ne se modifie pas.
        return obj.statut in ('BROUILLON', 'REFUSEE') and not obj.logistique()

    def formulaire(self, form, request, obj):
        form.fields['entrepot'].queryset = Entrepot.objects.filter(type='MAGASIN')
        _sans_generique(form)

    def formulaire_ligne(self, lignes, form, request, obj):
        if lignes.attr == 'lignes' and obj.logistique():     # commande d'appel : seul le prix se complète (M5-1)
            for champ in ('article', 'quantite', 'precision', 'centre_cout'):
                form.fields[champ].disabled = True

    def liens(self, obj):
        if obj.statut in ('VALIDEE', 'SOLDEE', 'ANNULEE'):
            return [('Imprimer le bon de commande', reverse('commande_imprimer', args=[obj.pk]))]
        return []


@enregistrer
class Avenants(Ressource):
    """Avenants et demandes d'annulation des commandes validées : exécutés seulement à la dernière approbation."""
    modele = AvenantCommande
    slug = 'avenants-commande'
    groupe = G
    titre = 'Avenants de commande'
    colonnes = ('numero', 'date', 'commande', 'fournisseur', 'nature', 'demandeur', 'statut', 'role_attendu')
    recherche = ('numero', 'commande__numero', 'commande__fournisseur__nom', 'motif')
    filtres = ('statut', 'nature')
    champs = ['motif']
    sections = [('', ['numero', 'commande', 'fournisseur', 'nature', 'date', 'motif', 'demandeur', 'statut', 'role_attendu',
                      'motif_refus'])]
    lignes = [Lignes('Lignes de l\'avenant — nouvelles quantités et nouveaux prix', 'lignes',
                     ('article', 'quantite_avant', 'quantite', 'prix_avant', 'prix_unitaire', 'recu', 'centre_cout'),
                     champs=['article', 'quantite', 'prix_unitaire', 'centre_cout'],
                     editable=lambda a: a.nature == 'MODIFICATION' and a.statut in ('BROUILLON', 'REFUSEE'))]
    actions = actions_circuit(ACHETEURS)
    gabarit = '_circuit.html'
    creation = False
    roles = ACHETEURS
    lecteurs = [COMPTA, MAGASIN, CDG]

    def peut_voir(self, user):
        """Comme les commandes, plus les rôles qui décident des avenants (circuits ou demandes en attente)."""
        return super().peut_voir(user) or a_role(user, list(roles_approbateurs(AvenantCommande)))

    def modifiable(self, obj):
        return obj.statut in ('BROUILLON', 'REFUSEE')

    def autorise(self, action, obj, user):
        return autorise_circuit(action, obj, user)

    def formulaire_ligne(self, lignes, form, request, obj):
        if form.instance.ligne_id:                      # une ligne de la commande garde son article et son centre de coûts
            for champ in ('article', 'centre_cout'):
                if champ in form.fields:
                    form.fields[champ].disabled = True

    def contexte(self, obj, request):
        return {'demande': obj, 'circuit': etat_circuit(obj), 'decisions': obj.decisions()}


def _prestation_maintenance(reception):
    """Bon de réception des travaux d'un ordre de travail externalisé : c'est la clôture de l'OT qui le valide (RG-10.3)."""
    return reception.type == 'TRAVAUX' and reception.commande.ordres_travail.exists()


@enregistrer
class Receptions(Ressource):
    modele = Reception
    slug = 'receptions'
    groupe = G
    titre = 'Réceptions magasin et travaux'
    pieces = True
    creation = False
    colonnes = ('numero', 'date', 'type', 'commande', 'fournisseur', 'entrepot', 'partielle', 'valeur', 'statut')
    recherche = ('numero', 'commande__numero', 'commande__fournisseur__nom')
    filtres = ('statut', 'type')
    champs = ['date', 'entrepot', 'bon_livraison']
    sections = [('', ['numero', 'type', 'commande', 'fournisseur', 'date', 'entrepot', 'bon_livraison', 'partielle',
                      'valeur', 'statut'])]
    lignes = [Lignes('Quantités reçues — corrigez-les en cas de livraison partielle', 'lignes',
                     ('article', 'quantite_attendue', 'quantite_recue', 'valeur'), champs=['quantite_recue'],
                     editable=lambda r: r.statut == 'A_RECEVOIR', supprimable=False, ajout=False)]
    actions = [
        Action('valider', 'Valider la réception', s.valider_reception, lambda r: r.statut == 'A_RECEVOIR', style='primaire',
               confirmer='Valider la réception avec les quantités saisies ?'),
        Action('annuler_reliquat', 'Demander l\'annulation du reliquat', avenants.demander_annulation_reliquat,
               lambda r: r.statut == 'A_RECEVOIR' and r.commande.receptions.filter(statut='VALIDEE').exists()
               and _sans_avenant_ouvert(r.commande),
               style='danger', roles=ACHETEURS, champs=[('motif', 'Motif (facultatif)', 'text', False)],
               confirmer='Le fournisseur ne livrera pas le solde ? La demande d\'annulation partira en approbation.'),
    ]
    roles = MAGASINIERS + [ACHATS]
    lecteurs = [COMPTA]

    def modifiable(self, obj):
        return obj.statut == 'A_RECEVOIR'

    def autorise(self, action, obj, user):
        return not (action.code == 'valider' and _prestation_maintenance(obj))

    def lignes_modifiables(self, lignes, obj, user):
        return not _prestation_maintenance(obj)

    def liens(self, obj):
        if obj.statut == 'A_RECEVOIR' and _prestation_maintenance(obj):
            ot = obj.commande.ordres_travail.first()
            return [(f'Réceptionné à la clôture de l\'ordre de travail {ot.numero}', reverse('detail', args=['ordres-travail', ot.pk]))]
        return []


@enregistrer
class Dossiers(Ressource):
    modele = DossierImport
    slug = 'dossiers-import'
    groupe = G
    pieces = True
    creation = False
    colonnes = ('numero', 'date', 'fournisseur', 'transitaire', 'valeur_fob', 'total_frais', 'cout_complet', 'statut')
    recherche = ('numero', 'commande__fournisseur__nom', 'transitaire__nom')
    filtres = ('statut',)
    champs = ['date', 'transitaire', 'facture_transitaire', 'cle']
    sections = [('', ['numero', 'date', 'commande', 'fournisseur', 'devise', 'transitaire', 'facture_transitaire', 'cle',
                      'commande__entrepot', 'statut']),
                ('Coût complet d\'entrée', ['valeur_fob', 'total_frais', 'cout_complet'])]
    lignes = [Lignes('Frais d\'approche', 'frais', ('nature', 'libelle', 'montant'), champs=['nature', 'libelle', 'montant'],
                     editable=lambda d: d.statut == 'EN_COURS')]
    gabarit = 'achats/_ventilation.html'
    actions = [Action('valider', 'Valider le dossier', s.valider_dossier, lambda d: d.statut == 'EN_COURS', style='primaire')]
    roles = ACHETEURS
    lecteurs = [COMPTA, MAGASIN]

    def modifiable(self, obj):
        return obj.statut == 'EN_COURS'

    def contexte(self, obj, request):
        ventilation = obj.ventilation()
        ventiles, total = sum((f for _, _, f, _ in ventilation), ZERO), obj.total_frais()
        return {'ventilation': ventilation, 'frais_ventiles': ventiles,
                'cout_complet': sum((c for *_, c in ventilation), ZERO),
                'part_ventilee': (ventiles / total * 100).quantize(Decimal('0.01')) if total else Decimal(100)}


class _Mouvement(Ressource):
    groupe = G
    roles = MAGASINIERS
    lecteurs = [COMPTA, ACHATS]

    def modifiable(self, obj):
        return obj.statut != 'VALIDE'


@enregistrer
class Transferts(_Mouvement):
    modele = TransfertStock
    slug = 'transferts'
    colonnes = ('numero', 'date', 'origine', 'destination', 'motif', 'statut')
    filtres = ('statut',)
    champs = ['date', 'origine', 'destination', 'motif']
    sections = [('', ['numero', 'date', 'origine', 'destination', 'motif', 'statut'])]
    lignes = [Lignes('Articles transférés', 'lignes', ('article', 'quantite', 'disponible'), champs=['article', 'quantite'],
                     editable=lambda t: t.statut == 'BROUILLON')]
    actions = [Action('valider', 'Valider le transfert', s.valider_transfert, lambda t: t.statut == 'BROUILLON', style='primaire')]


@enregistrer
class Sorties(_Mouvement):
    modele = SortieStock
    slug = 'sorties-magasin'
    colonnes = ('numero', 'date', 'entrepot', 'centre_cout', 'motif', 'statut')
    filtres = ('statut',)
    champs = ['date', 'entrepot', 'centre_cout', 'motif']
    sections = [('', ['numero', 'date', 'entrepot', 'centre_cout', 'motif', 'statut'])]
    lignes = [Lignes('Articles sortis', 'lignes', ('article', 'quantite', 'disponible', 'valeur'), champs=['article', 'quantite'],
                     editable=lambda t: t.statut == 'BROUILLON')]
    actions = [Action('valider', 'Valider la sortie', s.valider_sortie, lambda t: t.statut == 'BROUILLON', style='primaire'),
               # § 9.1.3 : la correction du bon de consommation se propage au journal analytique.
               Action('corriger', 'Corriger le centre de coûts', s.corriger_centre_sortie, lambda t: t.statut == 'VALIDE',
                      champs=[('centre_cout', 'Nouveau centre consommateur', Choix(lambda: [
                          (c.pk, str(c)) for c in CentreCout.objects.filter(actif=True).exclude(type='STOCK')]), True)])]


@enregistrer
class Inventaires(_Mouvement):
    modele = Inventaire
    slug = 'inventaires'
    colonnes = ('numero', 'date', 'entrepot', 'valeur_ecarts', 'statut')
    filtres = ('statut',)
    champs = ['date', 'entrepot']
    sections = [('', ['numero', 'date', 'entrepot', 'valeur_ecarts', 'statut'])]
    lignes = [Lignes('Feuille de comptage', 'lignes', ('article', 'quantite_theorique', 'quantite_comptee', 'ecart',
                                                        'cout_unitaire', 'valeur_ecart'),
                     champs=['article', 'quantite_comptee'], editable=lambda i: i.statut == 'EN_COURS')]
    actions = [
        Action('charger', 'Charger les articles en stock', s.charger_inventaire, lambda i: i.statut == 'EN_COURS'),
        Action('valider', 'Valider l\'inventaire', s.valider_inventaire, lambda i: i.statut == 'EN_COURS', style='primaire',
               confirmer='Valider ? Les écarts seront passés en stock et valorisés.'),
    ]


page(G, 'État des stocks', 'etat_stocks', MAGASINIERS + [ACHATS, COMPTA, DG])
page(G, 'Régularisation des stocks', 'regularisation_stocks', [COMPTA, ADMIN])
