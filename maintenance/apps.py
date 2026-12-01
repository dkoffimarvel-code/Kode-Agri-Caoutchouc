from django.apps import AppConfig


class MaintenanceConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'maintenance'
    verbose_name = 'Maintenance'

    def ready(self):
        from achats.signals import commande_creee, commande_validee, demande_approuvee, reception_validee
        from . import contrats
        from .services import liberer_ot_en_attente
        reception_validee.connect(liberer_ot_en_attente, dispatch_uid='maintenance-pieces-recues')
        demande_approuvee.connect(contrats.demande_approuvee, dispatch_uid='maintenance-prestation-approuvee')
        commande_creee.connect(contrats.commande_creee, dispatch_uid='maintenance-prestation-commandee')
        commande_validee.connect(contrats.commande_validee, dispatch_uid='maintenance-visite-confirmee')
