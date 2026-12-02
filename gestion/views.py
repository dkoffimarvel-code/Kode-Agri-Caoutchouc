"""Pages du module 9 : tableaux de bord, états de gestion, routines."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.crud import role_requis
from core.models import ACTIVITES, RUBRIQUES, Campagne, EcritureAnalytique, Usine, ZoneCollecte, devise_societe, montant_affiche
from . import services as s
from .ecrans import CONTROLE, LECTURE
from .models import MOIS, MOIS_COURTS, AnalyseEcart, Budget, BusinessPlan, UniteOeuvre, fin_de_mois

EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _erreurs(request, e):
    for m in getattr(e, 'messages', [str(e)]):
        messages.error(request, m)


def _entier(valeur, defaut, mini, maxi):
    try:
        return min(max(int(valeur), mini), maxi)
    except (TypeError, ValueError):
        return defaut


def _objet(modele, pk):
    return modele.objects.filter(pk=_entier(pk, 0, 0, 10 ** 9)).first()


def _filtres(request, avec_zone=False, cumul_par_defaut=False):
    """Période (mois ou cumul depuis janvier) et axes croisés choisis dans la barre de filtres des états."""
    auj = timezone.localdate()
    annee, mois = _entier(request.GET.get('annee'), auj.year, 2000, 2100), _entier(request.GET.get('mois'), auj.month, 1, 12)
    cumul = request.GET.get('cumul', '1' if cumul_par_defaut and 'mois' not in request.GET else '') == '1'
    fin = fin_de_mois(date(annee, mois, 1))
    axes = {'campagne': _objet(Campagne, request.GET.get('campagne')), 'usine': _objet(Usine, request.GET.get('usine')),
            'grade': next((g for g in s.grades() if str(g.pk) == request.GET.get('grade')), None)}
    if avec_zone:
        axes['zone'] = _objet(ZoneCollecte, request.GET.get('zone'))
    annees = sorted({d.year for d in EcritureAnalytique.objects.dates('date', 'year')} | {auj.year, annee}, reverse=True)
    libelle = f'{"janvier à " if cumul and mois > 1 else ""}{MOIS[mois - 1].lower()} {annee}'
    return {'annee': annee, 'mois': mois, 'cumul': cumul, 'debut': date(annee, 1 if cumul else mois, 1), 'fin': fin,
            'axes': {k: v for k, v in axes.items() if v}, 'choisis': axes, 'libelle_periode': libelle,
            'options': {'annees': annees, 'mois': list(enumerate(MOIS, start=1)), 'campagnes': Campagne.objects.all(),
                        'usines': Usine.objects.all(), 'grades': s.grades(),
                        'zones': ZoneCollecte.objects.all() if avec_zone else None}}


def _zoom(f, **filtres):
    return s.url_journal(f['debut'], f['fin'], **{**f['axes'], **filtres})


@login_required
def tableau_de_bord(request):
    """Écran 9.5 — indicateurs clés comparés à leur cible et à la période précédente, alertes."""
    role_requis(request.user, LECTURE)
    f = _filtres(request, cumul_par_defaut=True)
    resultat = s.sous_totaux_periode(f['debut'], f['fin'], **f['axes'])
    return render(request, 'gestion/tableau_de_bord.html', {
        'f': f, 'indicateurs': s.indicateurs(f['debut'], f['fin'], **f['axes']), 'alertes': s.alertes(),
        'cascade': s.cascade(f['debut'], f['fin'], **f['axes']), 'resultat': resultat})


@login_required
def resultat(request):
    """Écran 9.6 — compte de résultat de gestion du mois et en cumul, comparé au budget et à l'exercice précédent."""
    role_requis(request.user, LECTURE)
    f = _filtres(request, avec_zone=True)
    mois = dict(f, debut=date(f['annee'], f['mois'], 1))
    cumul = dict(f, debut=date(f['annee'], 1, 1))
    lignes = s.compte_de_resultat(f['annee'], f['mois'], **f['axes'])
    for l in lignes:
        if not l['sous_total']:
            l['zoom_mois'], l['zoom_cumul'] = _zoom(mois, activite=l['code']), _zoom(cumul, activite=l['code'])
        for colonne in ('mois', 'cumul'):
            budget = l[f'budget_{colonne}']
            l[f'ecart_{colonne}'] = None if budget is None else l[colonne] - budget
    return render(request, 'gestion/resultat.html', {
        'f': f, 'lignes': lignes, 'budget': s.budget_de_reference(f['annee']), 'nom_mois': MOIS[f['mois'] - 1].lower(),
        'annee_precedente': str(f['annee'] - 1),
        'reconciliation': s.reconciliation(date(f['annee'], 1, 1), f['fin'])})


@login_required
def couts(request):
    """Reporting des coûts (§ 9.4.3) : cascade par grade, évolution mensuelle, sites, zones, écarts standard / réel."""
    role_requis(request.user, LECTURE)
    f = _filtres(request, cumul_par_defaut=True)
    axes = {k: v for k, v in f['axes'].items() if k != 'grade'}
    colonnes = [('Tous grades', s.cascade(f['debut'], f['fin'], **axes))] + \
        [(g.code, s.cascade(f['debut'], f['fin'], grade=g, **axes)) for g in s.grades()]
    lignes = [(libelle, cle, style, [c[cle] for _, c in colonnes]) for libelle, cle, style in (
        ('Prix de vente moyen', 'prix_vente', 'fort'), ('Matière — coût d\'achat FDT', 'matiere', ''),
        ('Coût d\'usinage', 'usinage', ''), ('Coût de production', 'cout_production', 'total'),
        ('Frais de mise à FOB', 'mise_a_fob', ''), ('Coût de revient FOB', 'cout_fob', 'total'),
        ('Autres frais sur vente', 'frais_vente', ''), ('Coût commercial', 'cout_commercial', 'total'),
        ('Frais administratifs', 'administratif', ''), ('Coût complet', 'cout_complet', 'total'),
        ('Marge nette par kilo', 'marge', 'fort'), ('Marge nette (%)', 'taux_marge', ''),
        ('Kilos vendus', 'kg_vendus', ''), ('Marge nette totale', 'marge_totale', 'fort'))]
    evolution = s.evolution(f['annee'], **axes)
    return render(request, 'gestion/couts.html', {
        'f': f, 'colonnes': [nom for nom, _ in colonnes], 'lignes': lignes,
        'evolution': [(libelle, [m[cle] for m in evolution]) for libelle, cle in (
            ('Matière', 'matiere'), ('Usinage', 'usinage'), ('Mise à FOB', 'mise_a_fob'), ('Coût de revient FOB', 'cout_fob'),
            ('Coût complet', 'cout_complet'), ('Prix de vente moyen', 'prix_vente'), ('Rendement usinage (%)', 'rendement'))],
        'mois': MOIS_COURTS,
        'sites': s.par_site(f['debut'], f['fin'], **axes), 'zones': s.achats_par_zone(f['debut'], f['fin'], **axes),
        'standards': s.ecarts_standard(f['debut'], f['fin'], **axes), 'standard': s.standard_de(f['debut'], axes.get('campagne')),
        'ofs': s.ecarts_par_of(f['debut'], f['fin'], **axes)})


def _mois(request):
    try:
        return date.fromisoformat((request.POST.get('mois') or request.GET.get('mois') or '') + '-01')
    except ValueError:
        return s.mois_a_repartir()


@login_required
def repartition(request):
    """Écran 9.2 — unités d'œuvre du mois, clés en % (routine mensuelle) et répartition par compte général."""
    role_requis(request.user, CONTROLE + ['Comptabilité'])
    mois = _mois(request)
    if request.method == 'POST':
        role_requis(request.user, CONTROLE)
        try:
            if 'cles' in request.POST:
                n = s.calculer_cles(mois, request.user)
                messages.success(request, f'Clés de répartition calculées pour {n} charge(s) indirecte(s). '
                                          'Lancez la répartition pour ventiler les charges.')
            else:
                montant = s.repartir(mois, request.user)
                messages.success(request, f'{montant_affiche(montant)} répartis sur les centres consommateurs.')
        except ValidationError as e:
            _erreurs(request, e)
        return redirect(f'{reverse("gestion-repartition")}?mois={mois:%Y-%m}')
    etat = s.etat_repartition(mois)
    for e in etat:
        e['unites'] = sum((c.unites for c in e['cles']), 0)
    return render(request, 'gestion/repartition.html', {
        'mois': mois, 'libelle': f'{MOIS[mois.month - 1]} {mois.year}', 'etat': etat, 'fin': fin_de_mois(mois),
        'unites': UniteOeuvre.objects.filter(date__range=(mois, fin_de_mois(mois))).select_related('charge', 'centre')[:200],
        'peut_agir': s.a_role(request.user, CONTROLE)})


@login_required
def reconciliation(request):
    """Clôture de gestion (§ 9.5.2) : routine d'import des écritures et réconciliation avec la comptabilité générale."""
    role_requis(request.user, CONTROLE + ['Comptabilité'])
    if request.method == 'POST':
        role_requis(request.user, CONTROLE)
        n = s.importer_ecritures()
        messages.success(request, f'{n} ligne(s) comptable(s) imputée(s) au journal analytique.' if n else
                         'Toutes les écritures comptables de charges et de produits sont déjà imputées.')
        return redirect(request.get_full_path())
    f = _filtres(request)
    debut = date(f['annee'], 1, 1) if f['cumul'] else f['debut']
    return render(request, 'gestion/reconciliation.html', {
        'f': f, 'r': s.reconciliation(debut, f['fin']), 'debut': debut, 'peut_agir': s.a_role(request.user, CONTROLE),
        'attente': s.url_journal(debut, f['fin']) + '&attente=1',
        'repartitions': [e for e in s.etat_repartition(date(f['annee'], f['mois'], 1)) if e['a_repartir']]})


@login_required
def suivi_budget(request):
    """Écran 9.4 — budget et réalisé par activité, écarts sur quantité et sur prix, commentaires et plans d'action."""
    role_requis(request.user, LECTURE)
    f = _filtres(request, avec_zone=True)
    budgets = Budget.objects.filter(statut='VALIDE').order_by('-annee', '-id')
    budget = _objet(Budget, request.GET.get('budget')) or s.budget_de_reference(f['annee']) or budgets.first()
    ctx = {'f': f, 'budgets': budgets, 'budget': budget}
    if budget:
        debut_mois = 1 if f['cumul'] else f['mois']
        f.update(annee=budget.annee, debut=date(budget.annee, debut_mois, 1), fin=fin_de_mois(date(budget.annee, f['mois'], 1)))
        lignes = s.suivi_budget(budget, debut_mois, f['mois'], **f['axes'])
        for l in lignes:
            if not l['sous_total']:
                l['zoom'] = _zoom(f, activite=l['code'])
        detail = request.GET.get('detail')
        ctx.update(lignes=lignes, detail=detail, libelle_detail=dict(RUBRIQUES).get(detail),
                   details=s.suivi_detail(budget, detail, debut_mois, f['mois'], **f['axes']) if detail in dict(RUBRIQUES) else [],
                   global_=s.ecart_budgetaire_global(budget, debut_mois, f['mois'], **f['axes']),
                   analyses=AnalyseEcart.objects.filter(budget=budget, mois__range=(debut_mois, f['mois'])),
                   couts=[c for c, _ in ACTIVITES])
    return render(request, 'gestion/suivi_budget.html', ctx)


@login_required
def budget_consolide(request, pk):
    """Écrans 9.3 bis et ter — budget consolidé avec zoom sur les détails, états prévisionnels, import Excel."""
    role_requis(request.user, LECTURE)
    budget = get_object_or_404(Budget, pk=pk)
    bilan = None
    if request.method == 'POST':
        role_requis(request.user, CONTROLE)
        try:
            if not request.FILES.get('fichier'):
                raise ValidationError('Choisissez le classeur Excel à importer.')
            bilan = s.importer_budget(budget, request.FILES['fichier'], request.user, 'conserver' not in request.POST)
            messages.success(request, f'{bilan["lignes"]} ligne(s) importée(s), {len(bilan["rejets"])} rejet(s), '
                                      f'{len(bilan["alertes"])} alerte(s).')
        except ValidationError as e:
            _erreurs(request, e)
    return render(request, 'gestion/budget.html', {
        'budget': budget, 'groupes': s.matrice_budget(budget), 'etats': s.etats_previsionnels(budget), 'bilan': bilan,
        'mois': MOIS_COURTS, 'peut_agir': s.a_role(request.user, CONTROLE),
        'colonnes': s.COLONNES_BUDGET[:9]})


@login_required
def budget_export(request, pk=None):
    """La maquette du budget au format d'import, ou le modèle vide."""
    role_requis(request.user, LECTURE)
    budget = get_object_or_404(Budget, pk=pk) if pk else None
    reponse = HttpResponse(s.exporter_budget(budget), content_type=EXCEL)
    nom = f'budget_{budget.numero}' if budget else 'modele_import_budget'
    reponse['Content-Disposition'] = f'attachment; filename="{nom}.xlsx"'
    return reponse


@login_required
def tresorerie(request):
    """Écran 9.7 — tableau de trésorerie : réalisé des dernières semaines et prévisionnel glissant sur treize semaines."""
    role_requis(request.user, LECTURE)
    t = s.tresorerie_glissante()
    t['colonnes'] = list(zip(t['semaines'], t['flux'], t['soldes']))
    return render(request, 'gestion/tresorerie.html', {'t': t, 'couverture': s.couverture(timezone.localdate())})


@login_required
def business_plan(request):
    """§ 9.2.5 — projection pluriannuelle et simulation de scénarios : cours, tonnage collecté, taux de change."""
    role_requis(request.user, LECTURE)
    plans = BusinessPlan.objects.all()
    plan = _objet(BusinessPlan, request.GET.get('plan')) or plans.first()
    ctx = {'plans': plans, 'plan': plan}
    if plan:
        scenario = {c: _entier(request.GET.get(c), 0, -90, 300) for c in ('cours', 'tonnage', 'change')}
        try:
            base, simule = s.projeter(plan), s.projeter(plan, **scenario)
        except ValidationError as e:
            _erreurs(request, e)
        else:
            symbole = devise_societe().symbole
            ctx.update(scenario=scenario, simulation=any(scenario.values()), annees=list(zip(base, simule)),
                       unitaires=('cout_fob_kg', 'cout_complet_kg', 'taux_marge'), lignes=[
                (libelle, cle, style, [(b[cle], sim[cle]) for b, sim in zip(base, simule)]) for libelle, cle, style in (
                    ('Fond de tasse collecté (kg)', 'fdt', ''), ('Production (kg)', 'production', ''),
                    ('Chiffre d\'affaires FOB', 'chiffre_affaires', 'fort'), ('Coût d\'achat FDT', 'matiere', ''),
                    ('Coût d\'usinage', 'usinage', ''), ('Frais de mise à FOB', 'mise_a_fob', ''),
                    ('Coût de revient FOB', 'cout_fob', 'total'), (f'Coût de revient FOB ({symbole}/kg)', 'cout_fob_kg', 'fort'),
                    ('Autres frais sur vente', 'frais_vente', ''), ('Frais administratifs', 'administratif', ''),
                    ('Coût complet', 'cout_complet', 'total'), (f'Coût complet ({symbole}/kg)', 'cout_complet_kg', ''),
                    ('Marge nette', 'marge', 'fort'), ('Marge nette (%)', 'taux_marge', 'fort'),
                    ('Investissements', 'investissements', ''), ('Flux après investissements', 'flux', ''),
                    ('Financement de campagne', 'financement', ''))])
    return render(request, 'gestion/business_plan.html', ctx)
