"""§ 6 — mise à jour d'une base existante : les liens des remboursements deviennent des lignes (§ 5.6.3)."""
from datetime import date

from django.core.management import call_command
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase

from core.models import CompteTresorerie, Tiers
from frais.models import CategorieFrais, LigneRemboursement, NoteFrais

AVANT = [('frais', '0003_depenses_en_devises')]
APRES = [('frais', '0004_justificatifs_et_remboursements')]
JOUR = date(2026, 3, 10)


class MiseAJour(TransactionTestCase):
    """La migration rejouée sur des données de l'ancienne version, puis défaite : la base revient ensuite aux dernières
    migrations."""
    serialized_rollback = True

    def setUp(self):
        call_command('initialiser', verbosity=0)
        self.koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao')
        self.banque = CompteTresorerie.objects.get(code='BQ-XOF')
        self.carburant = CategorieFrais.objects.get(code='CARBURANT')

    @staticmethod
    def migrer(cible):
        executor = MigrationExecutor(connection)
        executor.migrate(cible)
        return executor.loader.project_state(cible).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def remboursements(self, modeles, *statuts):
        """Les remboursements de Koffi aux statuts donnés, numérotés dans l'ordre, dans l'état `modeles` des migrations."""
        Remboursement = modeles.get_model('frais', 'RemboursementFrais')
        return [Remboursement.objects.create(numero=f'RBF-2026-{i:04d}', collaborateur_id=self.koffi.pk, date=JOUR,
                                             compte_tresorerie_id=self.banque.pk, statut=statut)
                for i, statut in enumerate(statuts, 1)]

    def note(self, modeles, numero, statut, montants, **champs):
        """Une note de Koffi et ses dépenses, dans l'état `modeles` des migrations."""
        note = modeles.get_model('frais', 'NoteFrais').objects.create(
            numero=numero, collaborateur_id=self.koffi.pk, date=JOUR, objet='Tournée de collecte', statut=statut, **champs)
        for montant in montants:
            modeles.get_model('frais', 'DepenseFrais').objects.create(
                note=note, date=JOUR, categorie_id=self.carburant.pk, libelle='Dépense', devise='XOF',
                montant_devise=montant, taux_change=1, montant=montant)
        return note

    def test_chaque_lien_devient_une_ligne_pour_le_total_de_la_note(self):
        anciens = self.migrer(AVANT)
        paye, prepare = self.remboursements(anciens, 'VALIDE', 'BROUILLON')
        self.note(anciens, 'NDF-2026-0001', 'REMBOURSEE', (30000, 118000), remboursement=paye)
        self.note(anciens, 'NDF-2026-0002', 'COMPTABILISEE', (5000,), remboursement=prepare)
        self.note(anciens, 'NDF-2026-0003', 'COMPTABILISEE', (7000,))
        self.migrer(APRES)
        self.assertEqual(sorted((l.remboursement.numero, l.note.numero, l.montant) for l in LigneRemboursement.objects.all()),
                         [('RBF-2026-0001', 'NDF-2026-0001', 148000), ('RBF-2026-0002', 'NDF-2026-0002', 5000)])
        self.assertEqual([n.reste() for n in NoteFrais.objects.order_by('numero')], [0, 5000, 7000])

    def test_le_retour_arriere_rend_a_chaque_note_son_remboursement(self):
        """Une note payée en une fois, pour son total, retrouve son remboursement dans l'ancienne version."""
        modeles = self.migrer(APRES)
        Ligne = modeles.get_model('frais', 'LigneRemboursement')
        paye, prepare = self.remboursements(modeles, 'VALIDE', 'BROUILLON')
        Ligne.objects.create(remboursement=paye, note=self.note(modeles, 'NDF-2026-0001', 'REMBOURSEE', (30000, 118000)),
                             montant=148000)
        Ligne.objects.create(remboursement=prepare, note=self.note(modeles, 'NDF-2026-0002', 'COMPTABILISEE', (5000,)),
                             montant=5000)
        self.note(modeles, 'NDF-2026-0003', 'COMPTABILISEE', (7000,))
        anciens = self.migrer(AVANT)
        self.assertEqual([(n.numero, n.remboursement and n.remboursement.numero)
                          for n in anciens.get_model('frais', 'NoteFrais').objects.order_by('numero')],
                         [('NDF-2026-0001', 'RBF-2026-0001'), ('NDF-2026-0002', 'RBF-2026-0002'), ('NDF-2026-0003', None)])

    def test_le_retour_arriere_refuse_une_note_payee_en_partie(self):
        """L'ancienne version ne connaît qu'un paiement par note, pour son total : une note payée en plusieurs fois, ou
        en partie, arrête le retour arrière, qui laisse la base telle quelle."""
        modeles = self.migrer(APRES)
        Ligne = modeles.get_model('frais', 'LigneRemboursement')
        paye, prepare, acompte, entier = self.remboursements(modeles, 'VALIDE', 'BROUILLON', 'VALIDE', 'BROUILLON')
        deux_fois = self.note(modeles, 'NDF-2026-0001', 'COMPTABILISEE', (30000,))
        Ligne.objects.create(remboursement=paye, note=deux_fois, montant=10000)
        Ligne.objects.create(remboursement=prepare, note=deux_fois, montant=20000)
        Ligne.objects.create(remboursement=acompte, note=self.note(modeles, 'NDF-2026-0002', 'COMPTABILISEE', (5000,)),
                             montant=2000)
        Ligne.objects.create(remboursement=entier, note=self.note(modeles, 'NDF-2026-0003', 'COMPTABILISEE', (7000,)),
                             montant=7000)
        with self.assertRaisesMessage(IrreversibleError, 'NDF-2026-0001, NDF-2026-0002.'):
            self.migrer(AVANT)
        self.assertIn(APRES[0], MigrationRecorder(connection).applied_migrations())
        self.assertEqual(sorted(LigneRemboursement.objects.values_list('montant', flat=True)), [2000, 7000, 10000, 20000])
