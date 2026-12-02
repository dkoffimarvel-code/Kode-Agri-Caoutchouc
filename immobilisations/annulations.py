"""§ 5.3.8 — annulation de dotations comptabilisées ou d'une mise en service (correction M3-5).

La demande part de la fiche (COMPTA ou ADMIN) et suit le circuit de sa nature (Paramétrage → Circuits d'approbation) ;
rien ne bouge avant la dernière approbation, qui la contrôle à nouveau puis l'exécute.

- Dotations : toutes celles comptabilisées à partir du mois demandé, jusqu'à la dernière ; un mois intermédiaire ne
  s'annule pas seul. Chaque échéance annulée est contre-passée (28x / 68x) avec les axes analytiques de sa dotation, à la
  date de sa dotation si la période est ouverte, sinon au lendemain du verrou : une écriture par date, dans le journal de
  la dotation, avec le numéro de la demande pour pièce. Les échéances redeviennent à comptabiliser ; en unités d'œuvre,
  elles sont supprimées : la routine les recalcule sur les relevés.
- Mise en service : toutes les dotations comme ci-dessus, puis l'écriture de mise en service inversée à la même règle de
  date, s'il y en a une ; le tableau d'amortissement disparaît et la fiche revient à mettre en service, modifiable.

Une sortie validée interdit l'annulation, comme une dépréciation, une réévaluation ou un complément de valeur datés à
partir du premier mois annulé : ces opérations ne s'annulent pas, ni les dotations sur lesquelles elles reposent.
"""
from datetime import date, timedelta

from core.models import (ZERO, EcritureAnalytique, Ecriture, ErreurMetier, ecrire, journal_regle, journaliser, montant_affiche,
                         param_texte)
from .models import EcheanceAmortissement, Immobilisation
from .services import _pluriel


def en_attente(immo, sauf=None):
    """La demande d'annulation du bien qui attend une décision, s'il y en a une."""
    return immo.annulations.filter(statut='SOUMISE').exclude(pk=getattr(sauf, 'pk', None)).first()


def _a_annuler(demande):
    """Les échéances comptabilisées que la demande annule, de la plus ancienne à la plus récente."""
    echeances = demande.immobilisation.echeances.filter(statut='COMPTABILISEE')
    if demande.nature == 'DOTATIONS':
        echeances = echeances.filter(date__gte=demande.mois)
    return echeances.select_related('ecriture__journal').order_by('date', 'id')


def _operation(immo, debut):
    """La première opération validée qui a changé la valeur du bien à partir de `debut` (toutes si `debut` est None) :
    (date, libellé), ou None."""
    filtre = {} if debut is None else {'date__gte': debut}
    operations = []
    d = immo.depreciations.filter(statut='VALIDEE', **filtre).order_by('date', 'id').first()
    if d:
        operations.append((d.date, f'la {d.get_sens_display().lower()} de dépréciation {d.numero}'))
    r = immo.reevaluations.filter(statut='VALIDEE', **filtre).order_by('date', 'id').first()
    if r:
        operations.append((r.date, f'la réévaluation {r.numero}'))
    c = immo.complements.filter(**filtre).select_related('ligne_facture__facture').order_by('date', 'id').first()
    if c:
        operations.append((c.date, f'le complément de valeur de la facture {c.ligne_facture.facture.numero}'))
    return min(operations) if operations else None


def controler(demande):
    """Contrôles de la demande, à sa soumission puis juste avant son exécution : lève ErreurMetier."""
    immo = demande.immobilisation
    autre = en_attente(immo, sauf=demande)
    if autre:
        raise ErreurMetier(f'Une demande d\'annulation est déjà en attente d\'approbation sur {immo.numero} : {autre.numero}.')
    sortie = immo.sorties.filter(statut='VALIDEE').first()
    if sortie:
        raise ErreurMetier(f'{immo.numero} est sorti du parc ({sortie.get_type_display().lower()} {sortie.numero} du '
                           f'{sortie.date:%d/%m/%Y}) : ses dotations et sa mise en service ne s\'annulent plus.')
    if demande.nature == 'MISE_EN_SERVICE':
        if immo.statut != 'EN_SERVICE':
            raise ErreurMetier(f'{immo.numero} n\'est pas en service : il n\'y a pas de mise en service à annuler.')
        debut, suite = None, f'la mise en service de {immo.numero} non plus'
    else:
        if not demande.mois:
            raise ErreurMetier('Indiquez le premier mois dont la dotation est annulée.')
        if not _a_annuler(demande).exists():
            raise ErreurMetier(f'Aucune dotation de {immo.numero} n\'est comptabilisée à partir de {demande.mois:%m/%Y} : '
                               'il n\'y a rien à annuler.')
        debut, suite = demande.mois, 'les dotations comptabilisées avant cette opération non plus'
    operation = _operation(immo, debut)
    if operation:
        jour, libelle = operation
        raise ErreurMetier(f'{libelle[:1].upper()}{libelle[1:]} du {jour:%d/%m/%Y} ne s\'annule pas : {suite}.')


def _verrou():
    verrou = param_texte('DATE_VERROU')
    return date.fromisoformat(verrou) if verrou else None


def _date(jour, verrou):
    """Date d'une écriture d'annulation : celle de l'écriture annulée si sa période est ouverte, sinon le lendemain du
    verrou."""
    return verrou + timedelta(days=1) if verrou and jour <= verrou else jour


def _axes(immo, echeance):
    """Axes de la dotation d'origine de l'échéance, part par part (une imputation corrigée a pu être scindée) ; à défaut,
    ceux de la fiche."""
    libelle = f'Annulation de la dotation {immo.numero} — {echeance.date:%m/%Y}'
    origine = EcritureAnalytique.objects.filter(ligne__ecriture_id=echeance.ecriture_id, ligne__compte_id=immo.compte_dotation_id,
                                                libelle__startswith=f'Dotation {immo.numero} —').order_by('id')
    axes = [{'centre_cout': a.centre_cout, 'activite': a.activite, 'usine': a.usine, 'zone': a.zone, 'grade': a.grade,
             'campagne': a.campagne, 'libelle': libelle, 'part': a.montant} for a in origine]
    return axes or {'centre_cout': immo.centre_cout, 'usine': immo.usine, 'libelle': libelle}


def _contre_passer(demande, immo, echeances, verrou):
    """Une écriture par date et par journal : 28x au débit, 68x au crédit avec les axes de la dotation annulée."""
    groupes = {}
    for e in echeances:
        journal = e.ecriture.journal if e.ecriture_id else journal_regle('DOTATION_AMORTISSEMENT')
        jour = _date(e.ecriture.date if e.ecriture_id else e.date, verrou)
        groupes.setdefault((jour, journal.pk), (journal, []))[1].append(e)
    libelle = f'Annulation de dotations — {immo.numero} {immo.designation}'[:150]
    for (jour, _), (journal, groupe) in sorted(groupes.items(), key=lambda g: g[0]):
        lignes = []
        for e in groupe:
            lignes += [(immo.compte_amortissement, None, e.montant, 0), (immo.compte_dotation, None, 0, e.montant, _axes(immo, e))]
        ecrire(journal, jour, libelle, lignes, demande.numero, 'DOTATION_AMORTISSEMENT')


def _ecriture_de_mise_en_service(immo):
    """L'écriture qui a viré le bien de son compte d'acquisition à son compte d'immobilisation (pièce = numéro de la
    fiche) et qu'aucune annulation n'a encore inversée, si la mise en service en a passé une."""
    inversees = immo.annulations.filter(statut='APPROUVEE', ecriture_mise_en_service__isnull=False) \
        .values('ecriture_mise_en_service')
    return Ecriture.objects.filter(piece=immo.numero).exclude(pk__in=inversees).select_related('journal').order_by('-id').first()


def executer(demande, user=None):
    """Exécute la demande approuvée (dernière étape du circuit) ; renvoie le compte rendu."""
    immo, verrou = demande.immobilisation, _verrou()
    echeances = list(_a_annuler(demande))
    _contre_passer(demande, immo, echeances, verrou)
    total = sum((e.montant for e in echeances), ZERO)
    annulees = _pluriel(len(echeances), 'dotation annulée', 'dotations annulées')
    if demande.nature == 'DOTATIONS':
        detail = f'{annulees} à partir de {demande.mois:%m/%Y} ({montant_affiche(total)})'
        restantes = EcheanceAmortissement.objects.filter(pk__in=[e.pk for e in echeances])
        if immo.methode == 'UNITES':
            restantes.delete()
            suite = 'la routine les recalculera sur les relevés du compteur'
        else:
            restantes.update(statut='PREVUE', ecriture=None)
            suite = 'de nouveau à comptabiliser'
        journaliser(user, immo, 'Annulation de dotations', f'{demande.numero} — {detail}')
        return f'{detail} : {suite}.'
    mise_en_service = _ecriture_de_mise_en_service(immo)
    if mise_en_service is not None:
        ecrire(mise_en_service.journal, _date(mise_en_service.date, verrou),
               f'Annulation de la mise en service — {immo.numero} {immo.designation}'[:150],
               [(l.compte, l.tiers, l.credit, l.debit) for l in mise_en_service.lignes.select_related('compte', 'tiers')],
               demande.numero, 'MISE_EN_SERVICE')
        demande.ecriture_mise_en_service = mise_en_service
    immo.echeances.all().delete()
    immo.statut, immo.base_plan, immo.date_effet_plan = 'BROUILLON', None, None
    Immobilisation.objects.filter(pk=immo.pk).update(statut='BROUILLON', base_plan=None, date_effet_plan=None)
    detail = f'{annulees} ({montant_affiche(total)})' + (', écriture de mise en service inversée' if mise_en_service else '')
    journaliser(user, immo, 'Annulation de la mise en service', f'{demande.numero} — {detail}')
    return f'{immo.numero} revient à mettre en service : {detail} ; son tableau d\'amortissement est supprimé.'
