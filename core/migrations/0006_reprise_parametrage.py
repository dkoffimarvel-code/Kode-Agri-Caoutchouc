"""Reprise des bases existantes après la refonte du paramétrage comptable."""
from django.db import migrations

# Côtés qu'une autre donnée détermine (catégorie d'articles, compte de trésorerie) : la règle ne les porte plus.
HORS_REGLE = {
    'AVANCE': ('compte_credit',), 'REGLEMENT_VIREMENT': ('compte_credit',), 'REGLEMENT_CHEQUE': ('compte_credit',),
    'REGLEMENT_CAISSE': ('compte_credit',), 'REGLEMENT_MOBILE': ('compte_credit',), 'RECEPTION_ACHAT': ('compte_debit',),
    'SORTIE_MAGASIN': ('compte_debit', 'compte_credit'), 'ECART_INVENTAIRE': ('compte_debit', 'compte_credit'),
}


def reprendre(apps, schema_editor):
    Regle = apps.get_model('core', 'RegleComptable')
    for evenement, cotes in HORS_REGLE.items():
        Regle.objects.filter(evenement=evenement).update(**{cote: None for cote in cotes})
    # Les comptes bancaires existants importaient le relevé à quatre colonnes : ils gardent ce format.
    comptes = apps.get_model('core', 'CompteTresorerie').objects.exclude(type='CAISSE').filter(format_releve__isnull=True)
    if comptes.exists():
        standard, _ = apps.get_model('core', 'FormatReleve').objects.get_or_create(
            nom='Standard — montant signé',
            defaults=dict(colonne_date=1, colonne_libelle=2, colonne_reference=3, mode_montant='UNIQUE', colonne_montant=4))
        comptes.update(format_releve=standard)


class Migration(migrations.Migration):
    dependencies = [('core', '0005_parametrage_comptable')]
    operations = [migrations.RunPython(reprendre, migrations.RunPython.noop)]
