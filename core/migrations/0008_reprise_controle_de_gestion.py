"""Reprise des bases existantes à l'arrivée du contrôle de gestion (module 9)."""
from django.db import migrations

# Rubrique du compte de résultat de gestion des comptes du plan livré ; les autres charges et produits vont, à défaut,
# aux frais administratifs et se règlent ensuite dans Paramétrage → Comptes généraux.
ACTIVITES = {'6032': 'ACHAT_FDT', '7078': 'ACHAT_FDT', '6033': 'USINAGE', '6041': 'USINAGE', '6042': 'USINAGE',
             '6043': 'USINAGE', '605': 'USINAGE', '624': 'USINAGE', '6181': 'MISE_A_FOB', '676': 'FRAIS_VENTE',
             '776': 'FRAIS_VENTE', '7021': 'CA', '7022': 'CA', '736': 'STOCK_PF'}


def nature(numero):
    """Plan SYSCOHADA : classes 6 et 7, et classe 8 (charges aux sous-classes impaires, produits aux paires)."""
    classe, sous_classe = numero[:1], numero[1:2] or '0'
    if classe == '6' or (classe == '8' and sous_classe in '13579'):
        return 'CHARGE'
    if classe == '7' or (classe == '8' and sous_classe in '2468'):
        return 'PRODUIT'
    return 'BILAN'


def reprendre(apps, schema_editor):
    for compte in apps.get_model('core', 'Compte').objects.all():
        compte.nature = nature(compte.numero)
        compte.activite = '' if compte.nature == 'BILAN' else ACTIVITES.get(compte.numero, 'ADMINISTRATIF')
        compte.save()
    # Le centre des achats stockés est un centre de stock : son coût n'entre dans une activité qu'une fois consommé.
    apps.get_model('core', 'CentreCout').objects.filter(achats_stockes=True).update(type='STOCK')


class Migration(migrations.Migration):
    dependencies = [('core', '0007_controle_de_gestion')]
    operations = [migrations.RunPython(reprendre, migrations.RunPython.noop)]
