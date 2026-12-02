"""Tableau de bord et traçabilité."""
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.shortcuts import render
from django.utils import timezone

from planteurs.models import Avance, LotFDT
from production.models import EUDR_COLIS, EUDR_LOT, Colis, ControlePanier, OFProduction
from production.services import notifications_production
from ventes.models import ContratVente
from ventes.services import alertes_detention
from .models import ZERO, stock


@login_required
def accueil(request):
    from . import taches as t
    notifs = list(notifications_production()) if t.voit_resultats_labo(request.user) else []
    if request.method == 'POST' and notifs:
        ControlePanier.objects.filter(pk__in=[n.pk for n in notifs]).update(vu_production=True)
        notifs = []
    en_stock = Colis.objects.filter(expedie=False)
    par_article = en_stock.values('article__code').annotate(n=Count('id'), kg=Sum('poids')).order_by('article__code')
    q_fdt, v_fdt = stock(article__code='FDT', entrepot__type='FDT')
    # § 9.5.3 : les alertes de gestion sont notifiées aux responsables dès leur page d'accueil.
    alertes_gestion = []
    if t.voit_alertes_gestion(request.user):
        from gestion.services import alertes
        alertes_gestion = alertes()
    return render(request, 'accueil.html', {
        'stock_fdt': q_fdt, 'valeur_fdt': v_fdt, 'par_article': par_article,
        'of_en_cours': OFProduction.objects.filter(statut='LANCE').count(),
        'encours_avances': sum((a.solde() for a in Avance.objects.filter(statut='APPROUVEE')), ZERO),
        'reste_a_livrer': sum((c.reste_a_livrer() for c in ContratVente.objects.filter(statut='APPROUVE')), ZERO),
        # Chaque tâche et chaque alerte ne s'affichent qu'aux rôles qui peuvent la traiter.
        'taches': t.a_traiter(request.user), 'notifs': notifs,
        'voit_detention': t.voit_detention(request.user),
        'detention': alertes_detention() if t.voit_detention(request.user) else [],
        'alertes_gestion': alertes_gestion,
        'aujourdhui': timezone.localdate()})


@login_required
def tracabilite(request):
    """Chaîne série → paniers → OF → mélange → lots → tickets → apporteurs → parcelles, dans les deux sens."""
    q = request.GET.get('q', '').strip()
    ctx = {'q': q}
    if q:
        colis = Colis.objects.filter(numero_serie__iexact=q).select_related('of', 'article').prefetch_related(*EUDR_COLIS).first()
        lot = LotFDT.objects.filter(numero__iexact=q).prefetch_related(*EUDR_LOT).first()
        if colis:
            lots = colis.lots_origine().prefetch_related(*EUDR_LOT)
            ctx.update(colis=colis, paniers=colis.paniers.select_related('panier__sechoir'),
                       melanges=[a.melange for a in colis.of.affectations.all()])       # chaîne déjà préchargée
        elif lot:
            lots = [lot]
            ctx.update(lot=lot, colis_issus=Colis.objects.filter(of__affectations__melange__lignes__lot=lot)
                       .distinct().select_related('of', 'article'))
        else:
            lots = []
            ctx['introuvable'] = True
        ctx['origines'] = [{'lot': l, 'tickets': l.tickets.all()} for l in lots]     # tickets, apporteurs et parcelles préchargés
    return render(request, 'tracabilite.html', ctx)


@login_required
def mes_notifications(request):
    """Chacun règle son adresse et ce qu'il reçoit par courriel, et peut s'envoyer un courriel d'essai."""
    from django.conf import settings
    from django.contrib import messages
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from django.shortcuts import redirect
    from . import notifications as n
    p = n.profil(request.user)
    if request.method == 'POST':
        if 'essai' in request.POST:
            c = n.mettre_en_file(request.user, 'AUTRE', 'Courriel d\'essai',
                                 f'Bonjour {n.nom(request.user)},\n\nCe courriel d\'essai confirme que vos notifications '
                                 'ERP KODE vous parviennent.' + n.pied())
            if c is None:
                messages.error(request, 'Indiquez d\'abord votre adresse de courriel.')
            elif n.envoyer(c):
                messages.success(request, f'Courriel d\'essai envoyé à {c.adresse}.')
            else:
                messages.error(request, f'Le courriel d\'essai n\'a pas pu partir : {c.erreur}')
            return redirect('mes-notifications')
        email = request.POST.get('email', '').strip()
        try:
            if email:
                validate_email(email)
        except ValidationError:
            messages.error(request, 'Adresse de courriel invalide.')
            return redirect('mes-notifications')
        request.user.email = email
        request.user.save(update_fields=['email'])
        for champ in ('decisions', 'alertes', 'recapitulatif', 'suivi'):
            setattr(p, champ, champ in request.POST)
        p.save()
        messages.success(request, 'Réglages des notifications enregistrés.')
        return redirect('mes-notifications')
    champs = [(c, p._meta.get_field(c).verbose_name, getattr(p, c)) for c in ('decisions', 'alertes', 'recapitulatif', 'suivi')]
    return render(request, 'notifications.html', {
        'profil': p, 'champs': champs, 'courriels': request.user.courriels.all()[:20],
        'heure': n.param_texte('HEURE_RECAPITULATIF'), 'serveur': bool(settings.EMAIL_HOST)})


@login_required
def fne_suivi(request):
    """Documents qui attendent leur certification FNE, raccordement et stock de stickers ; transmission groupée."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from . import fne
    from .crud import REGISTRE, role_requis
    from .ecrans import ADMIN, COMPTA
    role_requis(request.user, [COMPTA, ADMIN])
    if request.method == 'POST':                    # le seul formulaire de la page : « Transmettre maintenant »
        certifies, echecs = fne.retransmettre(request.user)
        (messages.success if not echecs else messages.warning)(
            request, f'{certifies} document(s) certifié(s), {echecs} en échec.')
        return redirect('fne-suivi')
    ecrans = {'compta.factureclient': 'factures-clients', 'ventes.facturevente': 'factures-export',
              'planteurs.factureachatfdt': 'factures-fdt', 'compta.avoir': 'avoirs'}
    documents = [(d, REGISTRE[ecrans[d._meta.label_lower]].url(d)) for d in fne.documents_en_attente()
                 if ecrans.get(d._meta.label_lower) in REGISTRE]
    return render(request, 'fne_suivi.html', {'config': fne.config(), 'documents': documents,
                                              'automatique': fne.config().automatique()})
