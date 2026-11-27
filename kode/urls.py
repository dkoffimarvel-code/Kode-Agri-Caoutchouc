from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path

import core.ecrans, planteurs.ecrans, achats.ecrans, production.ecrans, ventes.ecrans, compta.ecrans  # noqa: F401,E401 — déclare les écrans
from core import crud, views as core_views
from achats import views as av
from compta import views as cv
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
    path('achats/stocks/', av.etat_stocks, name='etat_stocks'),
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
    path('production/of/<int:pk>/colis/', prodv.declarer_colis, name='declarer_colis'),
    path('ventes/empotage/<int:pk>/<slug:operation>/', vv.empotage_action, name='empotage_action'),
    path('ventes/certificat/<int:pk>/', vv.certificat, name='certificat'),
    path('ventes/bordereau/<int:pk>/', vv.bordereau, name='bordereau'),
    path('ventes/transit/<int:pk>/', vv.ordre_transit, name='ordre_transit'),
    path('ventes/colisage/<int:pk>/', vv.colisage, name='colisage'),
    path('ventes/facture/<int:pk>/', vv.facture_export, name='facture_export'),
] + crud.urls
