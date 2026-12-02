"""§ 6 — mise à jour d'une base existante : les liens des remboursements deviennent des lignes (§ 5.6.3)."""
from datetime import date

from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from core.models import CompteTresorerie, Tiers
from frais.models import CategorieFrais, LigneRemboursement, NoteFrais

AVANT = [('frais', '0003_depenses_en_devises')]
APRES = [('frais', '0004_justificatifs_et_remboursements')]


class MiseAJour(TransactionTestCase):
    """La migration rejouée sur des données de l'ancienne version : la base revient ensuite aux dernières migrations."""
    serialized_rollback = True

    @staticmethod
    def migrer(cible):
        executor = MigrationExecutor(connection)
        executor.migrate(cible)
        return executor.loader.project_state(cible).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_chaque_lien_devient_une_ligne_pour_le_total_de_la_note(self):
        call_command('initialiser', verbosity=0)
        koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao')
        banque, carburant = CompteTresorerie.objects.get(code='BQ-XOF'), CategorieFrais.objects.get(code='CARBURANT')
        anciens = self.migrer(AVANT)
        Note, Depense, Remboursement = (anciens.get_model('frais', m) for m in ('NoteFrais', 'DepenseFrais', 'RemboursementFrais'))
        jour = date(2026, 3, 10)
        paye, prepare = (Remboursement.objects.create(numero=numero, collaborateur_id=koffi.pk, date=jour,
                                                      compte_tresorerie_id=banque.pk, statut=statut)
                         for numero, statut in (('RBF-2026-0001', 'VALIDE'), ('RBF-2026-0002', 'BROUILLON')))
        for numero, statut, remboursement, montants in (('NDF-2026-0001', 'REMBOURSEE', paye, (30000, 118000)),
                                                        ('NDF-2026-0002', 'COMPTABILISEE', prepare, (5000,)),
                                                        ('NDF-2026-0003', 'COMPTABILISEE', None, (7000,))):
            note = Note.objects.create(numero=numero, collaborateur_id=koffi.pk, date=jour, objet='Tournée de collecte',
                                       statut=statut, remboursement=remboursement)
            for montant in montants:
                Depense.objects.create(note=note, date=jour, categorie_id=carburant.pk, libelle='Dépense', devise='XOF',
                                       montant_devise=montant, taux_change=1, montant=montant)
        self.migrer(APRES)
        self.assertEqual(sorted((l.remboursement.numero, l.note.numero, l.montant) for l in LigneRemboursement.objects.all()),
                         [('RBF-2026-0001', 'NDF-2026-0001', 148000), ('RBF-2026-0002', 'NDF-2026-0002', 5000)])
        self.assertEqual([n.reste() for n in NoteFrais.objects.order_by('numero')], [0, 5000, 7000])
