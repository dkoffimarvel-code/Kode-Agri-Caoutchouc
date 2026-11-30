"""Règles de gestion du module 6 : notes de frais."""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from core.crud import a_role
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.models import (ZERO, Campagne, CentreCout, EcritureAnalytique, ErreurMetier, PieceJointe, Tiers, ZoneCollecte,
                         acces_rh, compte_regle, corriger_imputation, date_saisie, ecrire, journal_regle, journaliser, lettrer,
                         mouvement_tresorerie, param)
from core.models import comptabiliser as ecrire_selon_regle
from .models import CategorieFrais, NoteFrais, position_locale

SUIVIES = ('APPROUVEE', 'COMPTABILISEE', 'REMBOURSEE')       # ce que la comptabilité traite


# ---------------------------------------------------------------- Qui fait quoi (§ 6.1, confidentialité RH)

def fiche(user):
    """Fiche salarié de l'utilisateur, s'il en a une (gardée en mémoire le temps de la requête)."""
    if not getattr(user, 'pk', None):
        return None
    if not hasattr(user, '_fiche_salarie'):
        user._fiche_salarie = Tiers.objects.filter(type='SALARIE', utilisateur=user).first()
    return user._fiche_salarie


def gestionnaire(user):
    """Service RH et administration : ils voient toutes les notes et en saisissent pour le compte des collaborateurs."""
    return acces_rh(user) or a_role(user, [ADMIN])


def hierarchie(collaborateur):
    """Responsables successifs du collaborateur, du plus proche au plus élevé."""
    vus, chaine, courant = {collaborateur.pk}, [], collaborateur.responsable
    while courant is not None and courant.pk not in vus:
        chaine.append(courant)
        vus.add(courant.pk)
        courant = courant.responsable
    return chaine


def approbateurs(collaborateur):
    """Comptes actifs des responsables hiérarchiques ; s'il n'y en a aucun, la direction approuve."""
    return [r.utilisateur for r in hierarchie(collaborateur) if r.utilisateur_id and r.utilisateur.is_active]


def peut_approuver(note, user):
    if note.collaborateur.utilisateur_id == user.pk:
        return False                                  # personne n'approuve sa propre note
    responsables = approbateurs(note.collaborateur)
    return user.is_superuser or (user in responsables if responsables else a_role(user, [DG]))


def _equipe(user):
    """Identifiants des collaborateurs placés sous l'utilisateur, à tous les niveaux."""
    moi = fiche(user)
    equipe, a_explorer = set(), {moi.pk} if moi else set()
    while a_explorer:
        suivants = set(Tiers.objects.filter(responsable_id__in=a_explorer).values_list('pk', flat=True)) - equipe
        equipe |= suivants
        a_explorer = suivants
    return equipe


def _sans_approbateur():
    """Identifiants des salariés dont aucun responsable n'a de compte actif (même règle qu'`approbateurs`, pour tous les
    salariés en une seule lecture)."""
    fiches = {pk: (responsable, actif) for pk, responsable, actif in Tiers.objects.filter(type='SALARIE').values_list(
        'pk', 'responsable_id', 'utilisateur__is_active')}

    def approuvable(pk):
        vus, courant = {pk}, fiches[pk][0]
        while courant in fiches and courant not in vus:
            if fiches[courant][1]:
                return True
            vus.add(courant)
            courant = fiches[courant][0]
        return False
    return {pk for pk in fiches if not approuvable(pk)}


def visibles(user):
    """Notes que l'utilisateur peut consulter : les siennes, celles de son équipe une fois soumises, celles que la
    comptabilité doit traiter. Le reste relève des données RH."""
    notes = NoteFrais.objects.all()
    if gestionnaire(user):
        return notes
    condition = Q(collaborateur__utilisateur=user) | Q(saisie_par=user)
    equipe = _equipe(user)
    if a_role(user, [DG]):                            # la direction approuve les notes de ceux qui n'ont pas de hiérarchie
        equipe |= _sans_approbateur()
    if equipe:
        condition |= Q(collaborateur_id__in=equipe) & ~Q(statut='BROUILLON')
    if a_role(user, [COMPTA]):
        condition |= Q(statut__in=SUIVIES)
    if a_role(user, [CDG]):                           # le contrôle de gestion corrige l'imputation des notes comptabilisées
        condition |= Q(statut__in=('COMPTABILISEE', 'REMBOURSEE'))
    return notes.filter(condition)


def saisit_pour_autrui(user):
    """Le service RH, l'administration et la comptabilité saisissent les notes des collaborateurs sans accès à l'ERP."""
    return gestionnaire(user) or a_role(user, [COMPTA])


def taches(user):
    """Notes qui attendent une action de l'utilisateur : [(libellé, nombre, adresse)] pour sa page d'accueil."""
    from django.urls import reverse
    liste, notes, moi = [], visibles(user), fiche(user)
    soumises = notes.filter(statut='SOUMISE').select_related('collaborateur__responsable')
    liste.append(('Notes de frais à approuver', sum(peut_approuver(n, user) for n in soumises),
                  reverse('liste', args=['notes-frais']) + '?statut=SOUMISE'))
    if a_role(user, [COMPTA]):
        liste += [('Notes de frais à comptabiliser', NoteFrais.objects.filter(statut='APPROUVEE').count(),
                   reverse('liste', args=['notes-frais']) + '?statut=APPROUVEE'),
                  ('Notes de frais à rembourser', NoteFrais.objects.filter(statut='COMPTABILISEE').count(),
                   reverse('frais-a-rembourser'))]
    if moi is not None:
        liste.append(('Notes de frais refusées à corriger', notes.filter(statut='REFUSEE', collaborateur=moi).count(),
                      reverse('liste', args=['notes-frais']) + '?statut=REFUSEE'))
    return liste


def _auteur(note, user):
    """Le collaborateur, celui qui a saisi la note pour lui, ou un gestionnaire."""
    return user is None or user.pk in (note.collaborateur.utilisateur_id, note.saisie_par_id) or gestionnaire(user)


def _exiger(condition, message):
    if not condition:
        raise ErreurMetier(message)


# ---------------------------------------------------------------- Circuit de validation (§ 6.1)

def soumettre(note, user=None, data=None):
    _exiger(note.statut == 'BROUILLON', 'Cette note a déjà été soumise.')
    _exiger(_auteur(note, user), 'Seul le collaborateur, ou la personne qui a saisi la note pour lui, peut la soumettre.')
    depenses = list(note.depenses.select_related('categorie'))
    _exiger(depenses, 'Saisissez au moins une dépense avant de soumettre la note.')
    for depense in depenses:
        try:
            depense.full_clean()
        except ValidationError as e:
            raise ErreurMetier(f'{depense.libelle} : ' + ' '.join(e.messages))
    exigees = int(param('NDF_PIECES_OBLIGATOIRES'))
    _exiger(PieceJointe.de(note).count() >= exigees,
            f'Joignez au moins {exigees} justificatif(s) à la note avant de la soumettre.')
    note.statut, note.motif_refus = 'SOUMISE', ''
    note.save()
    journaliser(user, note, 'Soumission', f'{note.total():.0f} FCFA')
    return f'Note {note.numero} soumise à l\'approbation.'


def approuver(note, user=None, data=None):
    _exiger(note.statut == 'SOUMISE', 'Cette note n\'est pas en attente d\'approbation.')
    if user is not None:
        _exiger(note.collaborateur.utilisateur_id != user.pk, 'Personne n\'approuve sa propre note de frais.')
        _exiger(peut_approuver(note, user), 'L\'approbation revient au responsable hiérarchique du collaborateur.')
    note.statut, note.approbateur = 'APPROUVEE', user if getattr(user, 'pk', None) else None
    note.save()
    journaliser(user, note, 'Approbation')
    return f'Note {note.numero} approuvée : elle peut être comptabilisée.'


def refuser(note, user=None, data=None):
    motif = ((data or {}).get('motif') or '').strip()
    if note.statut == 'SOUMISE':
        _exiger(user is None or peut_approuver(note, user), 'Le refus revient au responsable hiérarchique du collaborateur.')
    elif note.statut == 'APPROUVEE':                  # rejet à la comptabilisation
        _exiger(user is None or a_role(user, [COMPTA]), 'Seule la comptabilité rejette une note déjà approuvée.')
    else:
        raise ErreurMetier('Cette note ne peut plus être refusée.')
    _exiger(motif, 'Indiquez le motif du refus : le collaborateur doit savoir quoi corriger.')
    note.statut, note.motif_refus = 'REFUSEE', motif[:200]
    note.save()
    journaliser(user, note, 'Refus', motif)
    return f'Note {note.numero} refusée.'


def reprendre(note, user=None, data=None):
    """Le collaborateur retire une note soumise, ou reprend une note refusée, pour la corriger."""
    _exiger(note.statut in ('SOUMISE', 'REFUSEE'), 'Seule une note soumise ou refusée se reprend en brouillon.')
    _exiger(_auteur(note, user), 'Seul le collaborateur, ou la personne qui a saisi la note pour lui, peut la reprendre.')
    note.statut = 'BROUILLON'
    note.save()
    journaliser(user, note, 'Reprise en brouillon')
    return f'Note {note.numero} reprise en brouillon.'


# ---------------------------------------------------------------- Comptabilisation (écran 6.3, § 8.5.2)

def _lignes_comptables(note):
    """Dépenses de la note et lignes de sa pièce : une charge par dépense, la TVA récupérable, la dette envers le salarié."""
    collaborateur = note.collaborateur
    depenses = list(note.depenses.select_related('categorie__compte', 'centre_cout', 'zone', 'campagne'))
    lignes, tva = [], ZERO
    for depense in depenses:
        charge, recuperable = depense.charge(), depense.tva_deductible()
        tva += recuperable
        axes = {axe: valeur for axe, valeur in depense.imputation().items() if valeur is not None}
        axes.update(libelle=f'{note.numero} — {depense.libelle}', taux_tva=recuperable * 100 / charge)
        lignes.append((depense.categorie.compte, None, charge, 0, axes))
    if tva:
        position = position_locale()
        _exiger(position is not None and position.compte_tva_deductible_id,
                'Aucun compte de TVA déductible sur la position fiscale locale par défaut : renseignez-le dans '
                'Paramétrage → Positions fiscales.')
        lignes.append((position.compte_tva_deductible, None, tva, 0))
    dette = collaborateur.compte_tiers or compte_regle('NOTE_DE_FRAIS', 'credit')
    lignes.append((dette, collaborateur, 0, note.total()))
    return depenses, lignes


def apercu_ecriture(note):
    """Pièce comptable de la note (écran 6.3) : celle qui est passée, sinon celle que la comptabilisation générera."""
    if note.ecriture_id:
        lignes = [{'compte': l.compte, 'tiers': l.tiers, 'debit': l.debit, 'credit': l.credit,
                   'centre_cout': next((a.centre_cout for a in l.analytiques.all()), None)}
                  for l in note.ecriture.lignes.select_related('compte', 'tiers').prefetch_related('analytiques__centre_cout')]
        journal = note.ecriture.journal
    else:
        try:
            lignes = [{'compte': l[0], 'tiers': l[1], 'debit': l[2], 'credit': l[3],
                       'centre_cout': l[4].get('centre_cout') if len(l) > 4 else None} for l in _lignes_comptables(note)[1]]
            journal = journal_regle('NOTE_DE_FRAIS')
        except ErreurMetier as e:
            return {'erreur': ' '.join(e.messages)}
    debit, credit = sum((l['debit'] for l in lignes), ZERO), sum((l['credit'] for l in lignes), ZERO)
    return {'lignes': lignes, 'journal': journal, 'debit': debit, 'credit': credit, 'equilibree': debit == credit,
            'passee': bool(note.ecriture_id)}


@transaction.atomic
def comptabiliser(note, user=None, data=None):
    """Constate la charge par nature, la TVA récupérable et la dette envers le salarié ; chaque dépense alimente le
    journal analytique avec son imputation (§ 6.2)."""
    _exiger(note.statut == 'APPROUVEE', 'Seule une note approuvée se comptabilise.')
    jour = date_saisie(data) if (data or {}).get('date') else note.date
    collaborateur = note.collaborateur
    depenses, lignes = _lignes_comptables(note)
    piece = ecrire(journal_regle('NOTE_DE_FRAIS'), jour, f'Note de frais {note.numero} — {collaborateur.nom}', lignes,
                   note.numero, 'NOTE_DE_FRAIS')
    # Les premières lignes de la pièce sont les charges, dans l'ordre des dépenses : chacune garde le lien vers la sienne.
    for depense, ligne in zip(depenses, piece.lignes.order_by('id')):
        depense.ligne_comptable = ligne
        depense.save(update_fields=['ligne_comptable'])
    note.statut, note.date_comptable, note.ecriture = 'COMPTABILISEE', jour, piece
    note.save()
    journaliser(user, note, 'Comptabilisation', f'Pièce {piece.numero}')
    return (f'Note {note.numero} comptabilisée (pièce {piece.numero}) : {note.total():.0f} FCFA sont dus à '
            f'{collaborateur.nom}.')


AXES_NOTE = (('centre_cout', 'centre de coûts', CentreCout), ('zone', 'zone', ZoneCollecte), ('campagne', 'campagne', Campagne))


@transaction.atomic
def corriger_imputation_depense(depense, user=None, data=None):
    """Correction de l'affectation analytique sur la pièce d'origine (§ 9.1.3) : si la note est comptabilisée, elle se
    propage aux écritures analytiques de la dépense, retrouvées par leur ligne comptable."""
    note, data = depense.note, data or {}
    _exiger(note.statut in SUIVIES, 'Tant que la note n\'est pas approuvée, modifiez directement la dépense.')
    avant, nouveaux = depense.imputation(), {}
    for axe, _, modele in AXES_NOTE:
        valeur = modele.objects.filter(pk=data.get(axe) or 0).first()
        if axe == 'centre_cout' and valeur is not None and valeur.type == 'STOCK':
            raise ErreurMetier('Une dépense ne s\'impute pas à un centre de stock.')
        if valeur is not None and valeur != avant[axe]:
            nouveaux[axe] = valeur
    _exiger(nouveaux, 'Indiquez au moins un axe à changer : centre de coûts, zone ou campagne.')
    for axe, valeur in nouveaux.items():
        setattr(depense, axe, valeur)
    depense.save()
    if depense.ligne_comptable_id:
        for ecriture in EcritureAnalytique.objects.filter(ligne=depense.ligne_comptable):
            corriger_imputation(ecriture, user, **nouveaux)
    detail = ' ; '.join(f'{libelle} : {getattr(avant[axe], "code", None) or "—"} → {nouveaux[axe].code}'
                        for axe, libelle, _ in AXES_NOTE if axe in nouveaux)
    journaliser(user, note, 'Correction d\'imputation', f'{depense.libelle} — {detail}'[:250])
    suite = ' : le journal analytique est corrigé.' if depense.ligne_comptable_id else '.'
    return f'Imputation de « {depense.libelle} » modifiée{suite}'


def requalifier_depense(depense, user=None, data=None):
    """Contrôle comptable avant comptabilisation : la nature de la dépense et sa TVA récupérable."""
    note, data = depense.note, data or {}
    _exiger(note.statut == 'APPROUVEE', 'La catégorie et la TVA se corrigent sur une note approuvée, avant sa '
                                         'comptabilisation.')
    avant = (depense.categorie, depense.tva_deductible())
    if data.get('categorie'):
        depense.categorie = CategorieFrais.objects.filter(pk=data['categorie'], actif=True).first() or depense.categorie
    try:
        depense.tva = Decimal(str(data['tva']).replace(',', '.')) if data.get('tva') not in (None, '') else None
        depense.full_clean()
    except InvalidOperation:
        raise ErreurMetier('Montant de TVA illisible.')
    except ValidationError as e:
        raise ErreurMetier(' '.join(e.messages))
    depense.save()
    journaliser(user, note, 'Requalification d\'une dépense',
                f'{depense.libelle} — {avant[0]} (TVA {avant[1]:.0f}) → {depense.categorie} (TVA {depense.tva_deductible():.0f})'[:250])
    return f'« {depense.libelle} » : {depense.categorie}, TVA récupérable {depense.tva_deductible():.0f} FCFA.'


# ---------------------------------------------------------------- Remboursement (écran 6.4, § 8.5.2)

def compte_collaborateur(collaborateur):
    """Grand livre auxiliaire du collaborateur (§ 8.5) : ce qui lui reste dû et ses écritures, lettrées une fois soldées."""
    from core.models import LigneEcriture
    du = sum((n.total() for n in collaborateur.notes_frais.filter(statut='COMPTABILISEE').prefetch_related('depenses')), ZERO)
    ecritures = LigneEcriture.objects.filter(tiers=collaborateur).select_related('ecriture', 'compte') \
        .order_by('ecriture__date', 'id')
    return {'du': du, 'ecritures': list(ecritures)}


def a_rembourser():
    """Notes comptabilisées restant dues, regroupées par collaborateur."""
    attente = {}
    for note in NoteFrais.objects.filter(statut='COMPTABILISEE').select_related('collaborateur', 'remboursement') \
            .prefetch_related('depenses').order_by('collaborateur__nom', 'date', 'id'):
        a = attente.setdefault(note.collaborateur_id, {'collaborateur': note.collaborateur, 'notes': [], 'total': ZERO})
        a['notes'].append(note)
        a['total'] += note.total()
    return list(attente.values())


def liberer_notes_etrangeres(remboursement):
    """Le collaborateur d'un remboursement en préparation a changé : les notes de l'ancien redeviennent à rembourser."""
    remboursement.notes.exclude(collaborateur=remboursement.collaborateur).update(remboursement=None)


def rattacher_notes(remboursement, user=None, data=None):
    """Reprend sur le remboursement en préparation les notes dues au collaborateur qu'aucun autre paiement ne porte."""
    _exiger(remboursement.statut == 'BROUILLON', 'Ce remboursement est déjà validé.')
    liberer_notes_etrangeres(remboursement)
    n = NoteFrais.objects.filter(statut='COMPTABILISEE', collaborateur=remboursement.collaborateur,
                                 remboursement__isnull=True).update(remboursement=remboursement)
    return f'{n} note(s) reprise(s) sur le remboursement.'


def retirer_note(note, user=None, data=None):
    remboursement = note.remboursement
    _exiger(remboursement is not None and remboursement.statut == 'BROUILLON',
            'Cette note n\'est pas sur un remboursement en préparation.')
    note.remboursement = None
    note.save()
    return f'Note {note.numero} retirée : elle reste à rembourser.'


@transaction.atomic
def valider_remboursement(remboursement, user=None, data=None):
    """Solde la dette de chaque note et la lettre ; un seul mouvement de trésorerie, comme sur le relevé bancaire."""
    from compta.services import compte_porteur
    _exiger(remboursement.statut == 'BROUILLON', 'Ce remboursement est déjà validé.')
    notes = list(remboursement.notes.prefetch_related('depenses').order_by('id'))
    _exiger(notes, 'Ce remboursement ne porte aucune note : reprenez les notes dues au collaborateur.')
    tresorerie, collaborateur = remboursement.compte_tresorerie, remboursement.collaborateur
    _exiger(all(n.collaborateur_id == collaborateur.pk for n in notes),
            'Ce remboursement porte les notes d\'un autre collaborateur : reprenez les notes dues.')
    _exiger(tresorerie.devise == 'XOF', 'Les notes de frais se remboursent en FCFA : choisissez une caisse ou un compte '
                                         'en FCFA.')
    libelle, total = f'Remboursement de frais {remboursement.numero} — {collaborateur.nom}', ZERO
    for note in notes:
        # La dette se solde sur le compte qui la porte réellement, même si la règle a changé depuis.
        dette = compte_porteur(note.numero, collaborateur, 'credit')
        ecrire_selon_regle('REMBOURSEMENT_FRAIS', remboursement.date, libelle, note.total(), collaborateur, note.numero,
                           compte_debit=dette, compte_credit=tresorerie.compte)
        total += note.total()
        note.statut = 'REMBOURSEE'
        note.save()
        lettrer(collaborateur, note.numero)
    mouvement_tresorerie(tresorerie, remboursement.date, libelle, remboursement.reference or remboursement.numero, -total,
                         nature='FOURNISSEURS')
    remboursement.statut = 'VALIDE'
    remboursement.save()
    journaliser(user, remboursement, 'Validation', f'{len(notes)} note(s), {total:.0f} FCFA')
    return f'{total:.0f} FCFA remboursés à {collaborateur.nom} pour {len(notes)} note(s).'
