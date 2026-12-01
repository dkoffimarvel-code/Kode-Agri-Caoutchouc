from django.apps import AppConfig


class ParcConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'parc'
    verbose_name = 'Parc automobile'

    def ready(self):
        from achats.signals import commande_creee
        from . import prestations
        commande_creee.connect(prestations.commande_creee, dispatch_uid='parc-tournee-commandee')
