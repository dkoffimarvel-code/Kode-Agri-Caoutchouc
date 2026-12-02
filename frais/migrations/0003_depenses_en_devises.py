"""§ 5.6.1 — dépenses en devises. Les dépenses existantes sont en XOF, la devise de toutes les écritures déjà passées :
leur montant devient leur montant en devise, au cours 1."""
import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F

import core.models


def dans_la_devise_de_la_societe(apps, schema_editor):
    apps.get_model('frais', 'DepenseFrais').objects.update(montant_devise=F('montant'), taux_change=1)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_devises'),
        ('frais', '0002_missions'),
    ]

    operations = [
        migrations.AddField(
            model_name='depensefrais',
            name='devise',
            field=models.CharField(default='XOF', max_length=3, validators=[core.models.valider_devise], verbose_name='Devise'),
        ),
        migrations.AddField(
            model_name='depensefrais',
            name='montant_devise',
            field=models.DecimalField(decimal_places=2, max_digits=14, null=True,
                                      verbose_name='Montant payé (TTC, devise de la dépense)'),
        ),
        migrations.AddField(
            model_name='depensefrais',
            name='taux_change',
            field=models.DecimalField(blank=True, decimal_places=8, help_text='Obligatoire hors devise de la société ; 1 sinon.',
                                      max_digits=18, null=True, verbose_name='Cours (devise de la société pour 1 unité)'),
        ),
        migrations.AlterField(
            model_name='depensefrais',
            name='montant',
            field=models.DecimalField(decimal_places=2, editable=False, max_digits=14, verbose_name='Montant (devise de la société)'),
        ),
        migrations.RunPython(dans_la_devise_de_la_societe, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='depensefrais',
            name='montant_devise',
            field=models.DecimalField(decimal_places=2, max_digits=14, verbose_name='Montant payé (TTC, devise de la dépense)'),
        ),
        migrations.AlterField(
            model_name='depensefrais',
            name='devise',
            field=models.CharField(default=core.models.code_devise_societe, max_length=3,
                                   validators=[core.models.valider_devise], verbose_name='Devise'),
        ),
        migrations.AlterField(
            model_name='remboursementfrais',
            name='compte_tresorerie',
            field=models.ForeignKey(help_text='Caisse, banque ou mobile money, dans la devise de la société.',
                                    limit_choices_to={'actif': True}, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='+', to='core.comptetresorerie', verbose_name='Payé par'),
        ),
    ]
