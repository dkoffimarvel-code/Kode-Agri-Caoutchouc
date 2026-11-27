"""Pages spécifiques du module 1."""
import csv
from datetime import date

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.crud import REGISTRE, role_requis
from core.ecrans import ADMIN, COLLECTE, COMPTA, DG
from core.models import ZERO, LigneEcriture, Tiers
from . import services
from .models import FactureAchatFDT, OrdrePaiement, TicketPesee

EQUIPE = [COLLECTE, ADMIN]


def _champ_date(label, initial=None):
    return forms.DateField(label=label, initial=initial, widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))


@login_required
def import_tickets(request):
    role_requis(request.user, EQUIPE)
    bilan = None
    if request.method == 'POST':
        if 'valider_tout' in request.POST:
            n = 0
            for t in TicketPesee.objects.filter(statut__in=('IMPORTE', 'CONTROLE')).order_by('date', 'id'):
                try:
                    if t.statut == 'IMPORTE':
                        services.controler_ticket(t)
                    services.valider_ticket(t, request.user)
                    n += 1
                except ValidationError as e:
                    messages.error(request, f'{t.numero} : {e.messages[0]}')
            messages.success(request, f'{n} ticket(s) validé(s) : commandes d\'achat générées.')
            return redirect('import_tickets')
        if 'supprimer_import' in request.POST:
            qs = TicketPesee.objects.filter(import_ref=request.POST['supprimer_import'], statut__in=('IMPORTE', 'CONTROLE'))
            n = qs.count()
            for t in qs:
                services.supprimer_ticket(t, request.user)
            messages.success(request, f'{n} ticket(s) supprimé(s) : le fichier peut être réimporté.')
            return redirect('import_tickets')
        fichier = request.FILES.get('fichier')
        if not fichier:
            messages.error(request, 'Choisissez un fichier CSV ou Excel.')
        else:
            try:
                bilan = services.importer_tickets(fichier, fichier.name, request.user)
            except ValidationError as e:
                messages.error(request, e.messages[0])
    en_attente = TicketPesee.objects.filter(statut__in=('IMPORTE', 'CONTROLE')).select_related('tiers', 'lot')
    return render(request, 'planteurs/import.html', {'bilan': bilan, 'en_attente': en_attente,
                                                     'colonnes': services.COLONNES_IMPORT})


@login_required
def modele_import(request):
    r = HttpResponse(content_type='text/csv; charset=utf-8')
    r['Content-Disposition'] = 'attachment; filename="modele_import_pesees.csv"'
    r.write('﻿')
    w = csv.writer(r, delimiter=';')
    w.writerow(services.COLONNES_IMPORT)
    t = Tiers.objects.filter(type__in=Tiers.APPORTEURS).first()
    j = timezone.localdate()
    w.writerow(['P-0001', f'{j:%d/%m/%Y}', '10:42', 'TK-EXEMPLE-0001', '1234 AB 01', 'FDT', 'Fond de tasse', 18500, 6200,
                12300, 18500, 'Réception', 'Externe', t.code if t else 'PLT-00001', t.nom if t else '', 'Usine 1',
                'Aboisso', '10:05', '', 'Peseur 1', 'U01', 'Usine 1', 'Planteur', f'LOT-{j:%Y}-00099', '', '', 'Usine'])
    return r


class FormGeneration(forms.Form):
    debut = _champ_date('Pesées du')
    fin = _champ_date('au')
    date_compta = _champ_date('Date de comptabilisation')


@login_required
def generation_factures(request):
    role_requis(request.user, EQUIPE + [COMPTA])
    j = timezone.localdate()
    form = FormGeneration(request.POST or None, initial={'debut': j.replace(day=1), 'fin': j, 'date_compta': j})
    bilan = None
    if request.method == 'POST' and form.is_valid():
        try:
            bilan = services.generer_receptions_factures(user=request.user, **form.cleaned_data)
            messages.success(request, f'{bilan["receptions"]} réception(s) et {len(bilan["factures"])} facture(s) générées.')
        except ValidationError as e:
            messages.error(request, e.messages[0])
    a_traiter = TicketPesee.objects.filter(statut='VALIDE').select_related('tiers', 'lot', 'commande')
    return render(request, 'planteurs/generation.html', {'form': form, 'bilan': bilan, 'a_traiter': a_traiter})


class FormPaiement(forms.Form):
    debut = _champ_date('Décomptes comptabilisés du')
    fin = _champ_date('au')
    mode = forms.ChoiceField(label='Mode de règlement', choices=Tiers.MODES)
    date_ordre = _champ_date('Date de l\'ordre')


@login_required
def generation_paiements(request):
    role_requis(request.user, [COMPTA, ADMIN])
    j = timezone.localdate()
    form = FormPaiement(request.POST or None, initial={'debut': j.replace(day=1), 'fin': j, 'date_ordre': j})
    if request.method == 'POST' and form.is_valid():
        try:
            o = services.generer_ordre_paiement(user=request.user, **form.cleaned_data)
            messages.success(request, f'Ordre {o.numero} créé : {o.nb_beneficiaires()} bénéficiaire(s). Il reste à le valider.')
            return redirect(REGISTRE['ordres-paiement'].url(o))
        except ValidationError as e:
            messages.error(request, e.messages[0])
    a_payer = FactureAchatFDT.objects.filter(statut='VALIDEE').select_related('tiers')
    par_mode = a_payer.values('tiers__mode_reglement').annotate(total=Sum('net_a_payer'))
    libelles = dict(Tiers.MODES)
    return render(request, 'planteurs/paiements.html', {
        'form': form, 'a_payer': a_payer,
        'par_mode': [(libelles[m['tiers__mode_reglement']], m['total']) for m in par_mode]})


@login_required
def encours(request):
    role_requis(request.user, EQUIPE + [COMPTA, DG])
    lignes = services.encours_apporteurs()
    return render(request, 'planteurs/encours.html', {
        'lignes': lignes, 'total': sum((l['encours'] for l in lignes), ZERO),
        'non_couvert': sum((l['encours'] for l in lignes if l['inactif']), ZERO)})


@login_required
def compte_courant(request, pk):
    role_requis(request.user, EQUIPE + [COMPTA, DG])
    tiers = get_object_or_404(Tiers, pk=pk, type__in=Tiers.APPORTEURS)
    lignes = LigneEcriture.objects.filter(tiers=tiers).select_related('ecriture', 'compte').order_by('ecriture__date', 'id')
    comptes = {}
    for l in lignes:
        c = comptes.setdefault(l.compte, {'lignes': [], 'solde': ZERO})
        c['solde'] += l.debit - l.credit
        c['lignes'].append((l, c['solde']))
    return render(request, 'planteurs/compte.html', {'tiers': tiers, 'comptes': comptes.items()})


@login_required
def decompte(request, pk):
    role_requis(request.user, EQUIPE + [COMPTA, DG])
    f = get_object_or_404(FactureAchatFDT.objects.select_related('tiers'), pk=pk)
    return render(request, 'planteurs/decompte.html', {'f': f, 'solde_avances': f.tiers.solde_avances()})


@login_required
def bordereau_paiement(request, pk):
    role_requis(request.user, EQUIPE + [COMPTA, DG])
    o = get_object_or_404(OrdrePaiement, pk=pk)
    return render(request, 'planteurs/bordereau.html', {'o': o, 'factures': o.factures.select_related('tiers')})


@login_required
def fichier_virement(request, pk):
    role_requis(request.user, [COMPTA, ADMIN])
    o = get_object_or_404(OrdrePaiement, pk=pk)
    r = HttpResponse(content_type='text/csv; charset=utf-8')
    r['Content-Disposition'] = f'attachment; filename="{o.numero}.csv"'
    r.write('﻿')
    w = csv.writer(r, delimiter=';')
    w.writerow(['Ordre', 'Date', 'Code', 'Bénéficiaire', 'Banque', 'RIB / IBAN', 'N° mobile', 'Référence', 'Montant'])
    for f in o.factures.select_related('tiers'):
        t = f.tiers
        w.writerow([o.numero, f'{o.date:%d/%m/%Y}', t.code, t.nom, t.banque, t.rib, t.numero_mobile, f.numero, int(f.net_a_payer)])
    return r
