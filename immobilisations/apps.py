from django.apps import AppConfig


class ImmobilisationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "immobilisations"

    def ready(self):
        from core import approbations
        demande = ('immobilisations.DemandeAnnulationImmobilisation', 'annulations-immobilisations')
        if demande not in approbations.MODELES_DEMANDES:
            approbations.MODELES_DEMANDES.append(demande)
