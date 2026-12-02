"""Pages spécifiques du module 8."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.crud import REGISTRE, role_requis
from core.ecrans import ADMIN, COMPTA, DG, LABO, LOG, MAG
from core.models import Compte, CompteTresorerie, LigneEcriture, Parametre, Tiers, param_texte, vider_cache_parametres
from . import services
from .models import FactureClient, LigneReleve, fin_de_mois

EQUIPE = [COMPTA, ADMIN]


@login_required
def receptions_a_facturer(request):
    role_requis(request.user, EQUIPE)
    from achats.models import fournisseur_generique
    fournisseurs = Tiers.objects.filter(type__in=('FRAIS_GENERAUX', 'TRANSITAIRE'), actif=True) \
        .exclude(pk=getattr(fournisseur_generique(), 'pk', None))        # le générique des demandes d'achat (M2-3)
    choisi = fournisseurs.filter(pk=request.GET.get('fournisseur') or request.POST.get('fournisseur') or 0).first()
    if request.method == 'POST' and choisi:
        try:
            f = services.creer_facture(choisi, request.POST.get('reference', '').strip() or 'À SAISIR',
                                       date.fromisoformat(request.POST['date']), request.POST.getlist('ligne'),
                                       request.POST.getlist('charge'), request.user)
            messages.success(request, 'Facture préparée : ajustez les quantités et les prix facturés, puis rapprochez.')
            return redirect(REGISTRE['factures-fournisseurs'].url(f))
        except (ValidationError, ValueError) as e:
            messages.error(request, getattr(e, 'messages', ['Date invalide.'])[0])
    lignes, charges = services.a_facturer(choisi) if choisi else ([], [])
    attente, total = services.biens_recus_non_factures()
    return render(request, 'compta/a_facturer.html', {'fournisseurs': fournisseurs, 'choisi': choisi, 'lignes': lignes,
                                                      'charges': charges, 'attente': attente, 'total_attente': total,
                                                      'aujourdhui': timezone.localdate()})


@login_required
def import_releve(request):
    role_requis(request.user, EQUIPE)
    if request.method == 'POST':
        ct = get_object_or_404(CompteTresorerie, pk=request.POST.get('compte'))
        fichier = request.FILES.get('fichier')
        try:
            if not fichier:
                raise ValidationError('Choisissez le fichier du relevé.')
            releve = services.importer_releve(ct, fichier, fichier.name)
            ignorees = f' {releve.lignes_ignorees} ligne(s) sans date ou sans montant ignorée(s).' if releve.lignes_ignorees else ''
            messages.success(request, f'{releve.nb_lignes()} ligne(s) importée(s), {releve.en_suspens()} en suspens.{ignorees}')
            return redirect(REGISTRE['releves'].url(releve))
        except ValidationError as e:
            messages.error(request, e.messages[0])
    comptes = CompteTresorerie.objects.filter(actif=True).exclude(type='CAISSE').select_related('format_releve')
    return render(request, 'compta/import_releve.html', {'comptes': comptes})


@login_required
def releve_action(request, pk, operation):
    role_requis(request.user, EQUIPE)
    ligne = get_object_or_404(LigneReleve, pk=pk)
    if request.method != 'POST':
        raise Http404
    try:
        if operation == 'associer':
            services.rapprocher_manuellement(ligne, request.POST.get('mouvement'))
        else:
            services.annuler_rapprochement(ligne)
    except ValidationError as e:
        messages.error(request, e.messages[0])
    return redirect(REGISTRE['releves'].url(ligne.releve))


@login_required
def planning_tresorerie(request):
    role_requis(request.user, EQUIPE + [DG])
    vue = 'semaine' if request.GET.get('vue') == 'semaine' else 'mois'
    ctx = services.planning(vue)
    ctx.update(vue=vue, comptes=CompteTresorerie.objects.filter(actif=True), positions=services.position_change())
    return render(request, 'compta/planning.html', ctx)


@login_required
def arrete(request):
    role_requis(request.user, EQUIPE)
    if request.method == 'POST':
        try:
            if 'generer' in request.POST:
                mois = date.fromisoformat(request.POST['mois'] + '-01')
                n = services.generer_plans(mois, request.user)
                messages.success(request, f'{n} écriture(s) d\'abonnement et d\'étalement générée(s) pour {mois:%m/%Y}.')
            elif 'verrouiller' in request.POST:
                role_requis(request.user, [ADMIN, DG, COMPTA])
                valeur = request.POST.get('verrou', '')
                if valeur:
                    date.fromisoformat(valeur)
                param_texte('DATE_VERROU')
                Parametre.objects.filter(cle='DATE_VERROU').update(valeur=valeur)
                vider_cache_parametres()
                messages.success(request, 'Période verrouillée.' if valeur else 'Verrou levé.')
        except ValidationError as e:
            messages.error(request, e.messages[0])
        except ValueError:
            messages.error(request, 'Date invalide.')
        return redirect('arrete')
    j = timezone.localdate()
    return render(request, 'compta/arrete.html', {'mois': f'{j:%Y-%m}', 'verrou': param_texte('DATE_VERROU')})


@login_required
def balance(request):
    role_requis(request.user, EQUIPE + [DG])
    j = timezone.localdate()
    try:
        debut = date.fromisoformat(request.GET.get('debut') or f'{j.year}-01-01')
        fin = date.fromisoformat(request.GET.get('fin') or str(fin_de_mois(j)))
    except ValueError:
        debut, fin = date(j.year, 1, 1), fin_de_mois(j)
    lignes, td, tc = services.balance(debut, fin)
    return render(request, 'compta/balance.html', {'lignes': lignes, 'total_debit': td, 'total_credit': tc,
                                                   'debut': debut, 'fin': fin})


@login_required
def grand_livre(request, pk):
    role_requis(request.user, EQUIPE + [DG])
    compte = get_object_or_404(Compte, pk=pk)
    solde, lignes = 0, []
    for l in LigneEcriture.objects.filter(compte=compte).select_related('ecriture', 'tiers').order_by('ecriture__date', 'id'):
        solde += l.debit - l.credit
        lignes.append((l, solde))
    return render(request, 'compta/grand_livre.html', {'compte': compte, 'lignes': lignes})


@login_required
def balance_agee(request):
    role_requis(request.user, EQUIPE + [DG])
    return render(request, 'compta/balance_agee.html', {'lignes': services.balance_agee_clients()})


@login_required
def facture_client_colis(request, pk):
    """Ajout de colis à une facture client locale, vendus à un prix au kilogramme."""
    role_requis(request.user, EQUIPE + [LOG])
    f = get_object_or_404(FactureClient, pk=pk)
    if request.method != 'POST':
        raise Http404
    try:
        services.ajouter_colis(f, request.POST.getlist('colis'), request.POST.get('prix'), request.user)
    except ValidationError as e:
        messages.error(request, e.messages[0])
    return redirect(REGISTRE['factures-clients'].url(f))


def _facture_client(request, pk):
    role_requis(request.user, EQUIPE + [LOG, MAG, LABO, DG])
    f = get_object_or_404(FactureClient.objects.select_related('client'), pk=pk)
    if f.statut == 'BROUILLON':
        raise Http404
    lignes = list(f.lignes.select_related('colis__article', 'colis__entrepot'))
    return {'f': f, 'lignes': lignes, 'colis': [l.colis for l in lignes if l.colis]}


@login_required
def facture_client_imprimer(request, pk):
    return render(request, 'compta/facture_client.html', _facture_client(request, pk))


@login_required
def bon_livraison(request, pk):
    return render(request, 'compta/bon_livraison.html', _facture_client(request, pk))


@login_required
def avoir_imprimer(request, pk):
    from .models import Avoir
    role_requis(request.user, EQUIPE + [LOG, DG])
    a = get_object_or_404(Avoir.objects.select_related('client', 'facture_client', 'facture_vente'), pk=pk)
    if a.statut == 'BROUILLON':
        raise Http404
    return render(request, 'compta/avoir.html', {'a': a, 'f': a.facture_origine(), 'lignes': list(a.lignes.all())})
