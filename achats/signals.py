"""Événements du module 2 auxquels les autres modules réagissent sans que les achats les connaissent."""
from django.dispatch import Signal

reception_validee = Signal()          # une réception est validée : la marchandise est entrée au magasin (argument : reception)
demande_approuvee = Signal()          # une demande d'achat est approuvée (arguments : demande, user)
commande_creee = Signal()             # une offre est retenue, sa commande créée (arguments : commande, user)
commande_validee = Signal()           # une commande est validée (arguments : commande, user)
