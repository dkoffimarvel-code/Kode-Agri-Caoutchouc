"""Événements du module 2 auxquels les autres modules réagissent sans que les achats les connaissent."""
from django.dispatch import Signal

reception_validee = Signal()          # une réception est validée : la marchandise est entrée au magasin (argument : reception)
