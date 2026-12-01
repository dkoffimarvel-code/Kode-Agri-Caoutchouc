"""Tableau de bord et traçabilité."""
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.shortcuts import render
from django.utils import timezone

from planteurs.models import Avance, FactureAchatFDT, LotFDT, TicketPesee
from production.models import Colis, ControlePanier, OFProduction
from production.services import notifications_production
from ventes.models import ContratVente, EquivalentConteneur, SousContrat
from ventes.services import alertes_detention
from .crud import a_role
from .ecrans import ADMIN, CDG, COMPTA, DG, PROD
from .models import ZERO, stock


@login_required
def accueil(request):
    notifs = list(notifications_production()) if a_role(request.user, [PROD, ADMIN]) else []
    if request.method == 'POST' and notifs:
        ControlePanier.objects.filter(pk__in=[n.pk for n in notifs]).update(vu_production=True)
        notifs = []
    en_stock = Colis.objects.filter(expedie=False)
    par_article = en_stock.values('article__code').annotate(n=Count('id'), kg=Sum('poids')).order_by('article__code')
    taches = [
        ('Tickets de pesée à contrôler ou valider', TicketPesee.objects.filter(statut__in=('IMPORTE', 'CONTROLE')).count(), '/e/tickets/?statut=IMPORTE'),
        ('Tickets validés à réceptionner et facturer', TicketPesee.objects.filter(statut='VALIDE').count(), '/planteurs/generation/'),
        ('Avances en attente d\'approbation', Avance.objects.filter(statut='SOUMISE').count(), '/e/avances/?statut=SOUMISE'),
        ('Décomptes à payer', FactureAchatFDT.objects.filter(statut='VALIDEE').count(), '/planteurs/paiements/'),
        ('Contrôles panier à saisir (laboratoire)', ControlePanier.objects.filter(statut='DEMANDE').count(), '/e/controles-panier/?statut=DEMANDE'),
        ('Colis en attente de spécification', Colis.objects.filter(specifie=False).count(), '/e/colis/?specifie=0'),
        ('Colis en quarantaine', en_stock.filter(quarantaine=True).count(), '/e/colis/?quarantaine=1&expedie=0'),
        ('Équivalents conteneur en contrôle à libération', EquivalentConteneur.objects.filter(statut='CONTROLE').count(), '/e/empotage/?statut=CONTROLE'),
        ('Contrats en attente d\'approbation', ContratVente.objects.filter(statut='SOUMIS').count(), '/e/contrats/?statut=SOUMIS'),
        ('Sous-contrats en attente de validation', SousContrat.objects.filter(statut='SOUMIS').count(), '/e/sous-contrats/?statut=SOUMIS'),
    ]
    if a_role(request.user, [COMPTA, ADMIN]):
        from immobilisations.models import EcheanceAmortissement, Immobilisation, SortieImmobilisation
        en_retard = EcheanceAmortissement.objects.filter(statut='PREVUE', immobilisation__statut='EN_SERVICE',
                                                         date__lt=timezone.localdate().replace(day=1))
        taches += [('Immobilisations à mettre en service', Immobilisation.objects.filter(statut='BROUILLON').count(),
                    '/e/immobilisations/?statut=BROUILLON'),
                   ('Mois écoulés dont les dotations aux amortissements restent à comptabiliser',
                    en_retard.dates('date', 'month').count(), '/immobilisations/dotations/'),
                   ('Sorties d\'immobilisations à valider', SortieImmobilisation.objects.filter(statut='BROUILLON').count(),
                    '/e/sorties-immobilisations/?statut=BROUILLON')]
    from frais.services import taches as taches_frais
    taches += taches_frais(request.user)
    from rh import carriere, missions, paie, recrutement
    from rh.services import taches as taches_rh
    taches += taches_rh(request.user) + paie.taches(request.user) + missions.taches(request.user) + recrutement.taches(request.user) \
        + carriere.taches(request.user)
    from maintenance.indicateurs import taches as taches_maintenance
    from parc.indicateurs import taches as taches_parc
    taches += taches_maintenance(request.user) + taches_parc(request.user)
    q_fdt, v_fdt = stock(article__code='FDT', entrepot__type='FDT')
    # § 9.5.3 : les alertes de gestion sont notifiées aux responsables dès leur page d'accueil.
    alertes_gestion = []
    if a_role(request.user, [CDG, DG, ADMIN]):
        from gestion.services import alertes
        alertes_gestion = alertes()
    return render(request, 'accueil.html', {
        'stock_fdt': q_fdt, 'valeur_fdt': v_fdt, 'par_article': par_article,
        'of_en_cours': OFProduction.objects.filter(statut='LANCE').count(),
        'encours_avances': sum((a.solde() for a in Avance.objects.filter(statut='APPROUVEE')), ZERO),
        'reste_a_livrer': sum((c.reste_a_livrer() for c in ContratVente.objects.filter(statut='APPROUVE')), ZERO),
        'taches': [t for t in taches if t[1]], 'notifs': notifs, 'detention': alertes_detention(),
        'alertes_gestion': alertes_gestion,
        'aujourdhui': timezone.localdate()})


@login_required
def tracabilite(request):
    """Chaîne série → paniers → OF → mélange → lots → tickets → apporteurs → parcelles, dans les deux sens."""
    q = request.GET.get('q', '').strip()
    ctx = {'q': q}
    if q:
        colis = Colis.objects.filter(numero_serie__iexact=q).select_related('of', 'article').first()
        lot = LotFDT.objects.filter(numero__iexact=q).first()
        if colis:
            lots = colis.lots_origine()
            ctx.update(colis=colis, paniers=colis.paniers.select_related('panier__sechoir'),
                       melanges=[a.melange for a in colis.of.affectations.select_related('melange')])
        elif lot:
            lots = [lot]
            ctx.update(lot=lot, colis_issus=Colis.objects.filter(of__affectations__melange__lignes__lot=lot)
                       .distinct().select_related('of', 'article'))
        else:
            lots = []
            ctx['introuvable'] = True
        ctx['origines'] = [{'lot': l, 'tickets': l.tickets.select_related('tiers', 'parcelle')
                            .prefetch_related('repartitions__planteur__parcelles', 'tiers__parcelles')} for l in lots]
    return render(request, 'tracabilite.html', ctx)
