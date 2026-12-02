"""§ 5.3.5 — plusieurs factures sur une fiche : le lien un-à-un de la ligne vers sa fiche devient une clé étrangère (la
colonne reste : aucun lien ne se perd), et chaque ligne déjà liée reçoit la valeur qu'elle a portée à sa fiche — avant ce
lot, une fiche née d'une ligne avait la valeur de cette ligne, et elle seule."""
import django.db.models.deletion
from django.db import migrations, models


def renseigner_valeur_immobilisee(apps, schema_editor):
    LigneFacture = apps.get_model('compta', 'LigneFacture')
    for ligne in LigneFacture.objects.filter(immobilisation__isnull=False, valeur_immobilisee__isnull=True) \
            .select_related('immobilisation'):
        ligne.valeur_immobilisee = ligne.immobilisation.valeur
        ligne.save(update_fields=['valeur_immobilisee'])


class Migration(migrations.Migration):

    dependencies = [
        ("compta", "0008_factures_d_avoir"),
        ("immobilisations", "0005_unites_d_oeuvre"),
    ]

    operations = [
        migrations.AddField(
            model_name="lignefacture",
            name="valeur_immobilisee",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                editable=False,
                max_digits=18,
                null=True,
                verbose_name="Valeur portée à la fiche",
            ),
        ),
        migrations.AlterField(
            model_name="lignefacture",
            name="immobilisation",
            field=models.ForeignKey(
                blank=True,
                help_text="Vide : une fiche est créée à la validation.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="lignes_facture",
                to="immobilisations.immobilisation",
                verbose_name="Rattacher à l'immobilisation",
            ),
        ),
        migrations.RunPython(renseigner_valeur_immobilisee, migrations.RunPython.noop),
    ]
