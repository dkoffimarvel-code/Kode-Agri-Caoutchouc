from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path

import core.ecrans, planteurs.ecrans, achats.ecrans, immobilisations.ecrans, production.ecrans, ventes.ecrans  # noqa: F401,E401 — déclare les écrans
import frais.ecrans, rh.ecrans, compta.ecrans, gestion.ecrans, maintenance.ecrans, parc.ecrans  # noqa: F401,E401
from core import crud, interface, views as core_views
from achats import views as av
from compta import views as cv
from frais import views as fv
from rh import views as rv
from gestion import views as gv
from immobilisations import views as iv
from maintenance import views as mv
from parc import views as parcv
from planteurs import views as pv
from production import views as prodv
from ventes import views as vv

admin.site.site_header = 'ERP KODE — utilisateurs et profils'

urlpatterns = [
    path('', core_views.accueil, name='accueil'),
    path('connexion/', auth.LoginView.as_view(template_name='connexion.html'), name='login'),
    path('deconnexion/', auth.LogoutView.as_view(), name='logout'),
    path('admin/', admin.site.urls),
    path('tracabilite/', core_views.tracabilite, name='tracabilite'),
    path('notifications/', core_views.mes_notifications, name='mes-notifications'),
    path('fne/', core_views.fne_suivi, name='fne-suivi'),
    path('planteurs/import/', pv.import_tickets, name='import_tickets'),
    path('planteurs/import/modele/', pv.modele_import, name='modele_import'),
    path('planteurs/generation/', pv.generation_factures, name='generation_factures'),
    path('planteurs/paiements/', pv.generation_paiements, name='generation_paiements'),
    path('planteurs/encours/', pv.encours, name='encours'),
    path('planteurs/compte/<int:pk>/', pv.compte_courant, name='compte_courant'),
    path('planteurs/decompte/<int:pk>/', pv.decompte, name='decompte'),
    path('planteurs/bordereau/<int:pk>/', pv.bordereau_paiement, name='bordereau_paiement'),
    path('planteurs/virement/<int:pk>/', pv.fichier_virement, name='fichier_virement'),
    path('achats/comparatif/<int:pk>/', av.comparatif, name='comparatif'),
    path('achats/commande/<int:pk>/imprimer/', av.commande_imprimer, name='commande_imprimer'),
    path('achats/stocks/', av.etat_stocks, name='etat_stocks'),
    path('achats/regularisation-stocks/', av.regularisation_stocks, name='regularisation_stocks'),
    path('compta/a-facturer/', cv.receptions_a_facturer, name='receptions_a_facturer'),
    path('compta/releve/', cv.import_releve, name='import_releve'),
    path('compta/releve/<int:pk>/<slug:operation>/', cv.releve_action, name='releve_action'),
    path('compta/planning/', cv.planning_tresorerie, name='planning_tresorerie'),
    path('compta/arrete/', cv.arrete, name='arrete'),
    path('compta/balance/', cv.balance, name='balance'),
    path('compta/grand-livre/<int:pk>/', cv.grand_livre, name='grand_livre'),
    path('compta/balance-agee/', cv.balance_agee, name='balance_agee'),
    path('compta/facture-client/<int:pk>/colis/', cv.facture_client_colis, name='facture_client_colis'),
    path('compta/facture-client/<int:pk>/imprimer/', cv.facture_client_imprimer, name='facture_client_imprimer'),
    path('compta/facture-client/<int:pk>/livraison/', cv.bon_livraison, name='bon_livraison'),
    path('compta/avoir/<int:pk>/imprimer/', cv.avoir_imprimer, name='avoir_imprimer'),
    path('frais/a-rembourser/', fv.a_rembourser, name='frais-a-rembourser'),
    path('api/pointages/', rv.api_pointages, name='api-pointages'),
    path('rh/mon-espace/', rv.mon_espace, name='rh-mon-espace'),
    path('rh/temps/', rv.temps, name='rh-temps'),
    path('rh/soldes/', rv.soldes, name='rh-soldes'),
    path('rh/calendrier/', rv.calendrier, name='rh-calendrier'),
    path('rh/registre-absences/', rv.registre, name='rh-registre'),
    path('rh/pointeuse/', rv.borne, name='rh-borne'),
    path('rh/bulletin/<int:pk>/', rv.bulletin, name='rh-bulletin'),
    path('rh/paie/journal/', rv.journal_paie, name='rh-journal-paie'),
    path('rh/paie/declarations/', rv.declarations, name='rh-declarations'),
    path('rh/paie/masse-salariale/', rv.masse_salariale, name='rh-masse-salariale'),
    path('rh/missions/avances/', rv.avances_missions, name='rh-avances-missions'),
    path('rh/missions/couts/', rv.cout_missions, name='rh-cout-missions'),
    path('rh/recrutement/', rv.recrutement, name='rh-recrutement'),
    path('rh/formation/plan/', rv.plan_formation, name='rh-plan-formation'),
    path('rh/formation/suivi/', rv.suivi_formations, name='rh-suivi-formations'),
    path('rh/formation/<int:pk>/presences/', rv.presences, name='rh-presences'),
    path('rh/competences/', rv.competences, name='rh-competences'),
    path('rh/entretiens/', rv.registre_entretiens, name='rh-entretiens'),
    path('maintenance/plan-de-charge/', mv.plan_de_charge, name='maintenance-plan-de-charge'),
    path('maintenance/couts/', mv.couts, name='maintenance-couts'),
    path('maintenance/fiabilite/', mv.fiabilite, name='maintenance-fiabilite'),
    path('maintenance/pieces/', mv.pieces, name='maintenance-pieces'),
    path('maintenance/factures/', mv.factures, name='maintenance-factures'),
    path('parc/carburant/', parcv.carburant, name='parc-carburant'),
    path('parc/echeancier/', parcv.echeancier, name='parc-echeancier'),
    path('parc/couts/', parcv.couts, name='parc-couts'),
    path('parc/releves/<int:pk>/importer/', parcv.importer_releve, name='parc-import-releve'),
    path('parc/planning/', parcv.planning, name='parc-planning'),
    path('parc/missions/', parcv.missions, name='parc-missions'),
    path('parc/prestations/', parcv.prestations, name='parc-prestations'),
    path('immobilisations/', iv.parc, name='immobilisations-parc'),
    path('immobilisations/dotations/', iv.dotations, name='immobilisations-dotations'),
    path('immobilisations/inventaires/<int:pk>/feuille/', iv.feuille_comptage, name='immobilisations-feuille-comptage'),
    path('immobilisations/inventaires/<int:pk>/ecarts/', iv.ecarts_inventaire, name='immobilisations-ecarts-inventaire'),
    path('immobilisations/import/', iv.importer, name='immobilisations-import'),
    path('immobilisations/import/modele/', iv.modele_import, name='immobilisations-import-modele'),
    path('immobilisations/import/<int:pk>/supprimer/', iv.supprimer_import, name='immobilisations-import-supprimer'),
    path('gestion/', gv.tableau_de_bord, name='gestion-tableau-de-bord'),
    path('gestion/resultat/', gv.resultat, name='gestion-resultat'),
    path('gestion/couts/', gv.couts, name='gestion-couts'),
    path('gestion/repartition/', gv.repartition, name='gestion-repartition'),
    path('gestion/reconciliation/', gv.reconciliation, name='gestion-reconciliation'),
    path('gestion/suivi-budget/', gv.suivi_budget, name='gestion-suivi-budget'),
    path('gestion/budget/modele/', gv.budget_export, name='gestion-budget-modele'),
    path('gestion/budget/<int:pk>/', gv.budget_consolide, name='gestion-budget'),
    path('gestion/budget/<int:pk>/export/', gv.budget_export, name='gestion-budget-export'),
    path('gestion/tresorerie/', gv.tresorerie, name='gestion-tresorerie'),
    path('gestion/business-plan/', gv.business_plan, name='gestion-business-plan'),
    path('production/of/<int:pk>/colis/', prodv.declarer_colis, name='declarer_colis'),
    path('ventes/empotage/<int:pk>/<slug:operation>/', vv.empotage_action, name='empotage_action'),
    path('ventes/certificat/<int:pk>/', vv.certificat, name='certificat'),
    path('ventes/bordereau/<int:pk>/', vv.bordereau, name='bordereau'),
    path('ventes/transit/<int:pk>/', vv.ordre_transit, name='ordre_transit'),
    path('ventes/colisage/<int:pk>/', vv.colisage, name='colisage'),
    path('ventes/facture/<int:pk>/', vv.facture_export, name='facture_export'),
] + interface.urls + crud.urls
