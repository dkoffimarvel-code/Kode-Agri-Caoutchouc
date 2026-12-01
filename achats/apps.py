from django.apps import AppConfig


class AchatsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "achats"

    def ready(self):
        from core import approbations
        if ('achats.AvenantCommande', 'avenants-commande') not in approbations.MODELES_DEMANDES:
            approbations.MODELES_DEMANDES.append(('achats.AvenantCommande', 'avenants-commande'))
