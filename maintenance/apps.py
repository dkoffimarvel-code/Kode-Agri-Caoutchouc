from django.apps import AppConfig


class MaintenanceConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'maintenance'
    verbose_name = 'Maintenance'

    def ready(self):
        from achats.signals import reception_validee
        from .services import liberer_ot_en_attente
        reception_validee.connect(liberer_ot_en_attente, dispatch_uid='maintenance-pieces-recues')
