"""Tests des formules de paie (§ 7.3.2) : un langage d'expressions qui calcule, et rien d'autre."""
from decimal import Decimal as D

from django.test import SimpleTestCase

from rh.formules import ErreurFormule, evaluer, noms, verifier


class Formules(SimpleTestCase):
    VARIABLES = {'SALAIRE_BASE': D('180000'), 'ANCIENNETE': D('7'), 'HEURES_SUP': D('2.5'), 'TAUX_HORAIRE': D('1200'),
                 'ZERO': D('0')}

    def calcule(self, formule, **variables):
        return evaluer(formule, {**self.VARIABLES, **variables})

    def test_les_quatre_operations_respectent_les_priorites(self):
        self.assertEqual(self.calcule('SALAIRE_BASE * 2 + 1000'), 361000)
        self.assertEqual(self.calcule('1000 + SALAIRE_BASE * 2'), 361000)
        self.assertEqual(self.calcule('(1000 + SALAIRE_BASE) * 2'), 362000)
        self.assertEqual(self.calcule('SALAIRE_BASE / 30 - 1000'), 5000)
        self.assertEqual(self.calcule('-SALAIRE_BASE + +1'), -179999)
        self.assertEqual(self.calcule('TAUX_HORAIRE * HEURES_SUP * 1.15'), 3450)          # majoration de 15 %
        self.assertIsInstance(self.calcule('0.1 + 0.2'), D)
        self.assertEqual(self.calcule('0.1 + 0.2'), D('0.3'))            # en décimal exact, pas en flottant

    def test_une_formule_conditionnelle_choisit_selon_les_donnees(self):
        """Prime d'ancienneté : rien avant deux ans, puis un pour cent du salaire de base par année, plafonné à 25 %."""
        prime = '0 if ANCIENNETE < 2 else SALAIRE_BASE * min(ANCIENNETE, 25) / 100'
        self.assertEqual([self.calcule(prime, ANCIENNETE=D(a)) for a in (1, 2, 7, 30)], [0, 3600, 12600, 45000])
        self.assertEqual(self.calcule('100 if ANCIENNETE >= 5 and SALAIRE_BASE <= 180000 else 0'), 100)
        self.assertEqual(self.calcule('100 if ANCIENNETE > 7 or SALAIRE_BASE != 180000 else 50'), 50)
        self.assertEqual(self.calcule('100 if not ANCIENNETE == 7 else 50'), 50)
        self.assertEqual([self.calcule(f'1 if ANCIENNETE {op} 7 else 0') for op in ('<', '<=', '>', '>=', '==', '!=')],
                         [0, 1, 0, 1, 1, 0])                             # à la limite, chaque comparaison tranche
        self.assertEqual((self.calcule('1 if ANCIENNETE > 5 and ZERO > 0 else 2'), self.calcule('1 if ANCIENNETE > 5 or ZERO > 0 else 2')),
                         (2, 1))

    def test_les_fonctions_admises(self):
        self.assertEqual(self.calcule('min(SALAIRE_BASE, 70000)'), 70000)                # une base plafonnée
        self.assertEqual(self.calcule('max(SALAIRE_BASE - 200000, 0)'), 0)
        self.assertEqual(self.calcule('arrondi(SALAIRE_BASE / 7)'), 25714)               # 25 714,28…
        self.assertEqual(self.calcule('arrondi(SALAIRE_BASE / 7, 2)'), D('25714.29'))
        self.assertEqual(self.calcule('arrondi(2.5)'), 3)                # à la commerciale, pas « au pair »
        self.assertEqual(self.calcule('abs(ZERO - 5)'), 5)
        # La paie y ajoute les siennes : barème de l'impôt, réduction pour charges de famille…
        self.assertEqual(evaluer('DOUBLE(SALAIRE_BASE) + 1', self.VARIABLES, {'DOUBLE': lambda x: x * 2}), 360001)

    def test_les_noms_utilises_se_lisent_sans_evaluer(self):
        self.assertEqual(noms('SALAIRE_BASE * min(ANCIENNETE, 25) / 100 if PRESENT else 0'),
                         {'SALAIRE_BASE', 'ANCIENNETE', 'PRESENT'})

    def test_une_donnee_inconnue_ou_une_division_par_zero_est_signalee(self):
        with self.assertRaisesMessage(ErreurFormule, 'PRIME_INCONNUE'):
            self.calcule('SALAIRE_BASE + PRIME_INCONNUE')
        with self.assertRaisesMessage(ErreurFormule, 'zéro'):
            self.calcule('SALAIRE_BASE / ZERO')
        with self.assertRaisesMessage(ErreurFormule, 'INCONNUE'):
            self.calcule('INCONNUE(SALAIRE_BASE)')
        self.assertEqual(self.calcule('0 if ZERO == 0 else SALAIRE_BASE / ZERO'), 0)     # la branche écartée n'est pas calculée

    def test_une_formule_ne_fait_que_calculer(self):
        """Tout ce qui n'est pas un calcul est refusé à la saisie, avant toute évaluation."""
        for interdite in ('__import__("os").system("ls")', 'SALAIRE_BASE.real', 'SALAIRE_BASE.__class__', '[1, 2][0]',
                          '(lambda: 1)()', '2 ** 100000', '"texte" * 3', 'SALAIRE_BASE if', 'min(SALAIRE_BASE, key=abs)',
                          'x = 1', '1; 2', 'open', 'SALAIRE_BASE is None', '{1: 2}', 'f"{SALAIRE_BASE}"', '1 if True else 2',
                          'SALAIRE_BASE // 7', 'SALAIRE_BASE % 7', '', '   ', '1 +' * 400 + '1', 'min(1, 2)(3)',
                          '1 + ' * 125 + '1'):
            with self.assertRaises(ErreurFormule, msg=interdite):
                verifier(interdite, set(self.VARIABLES), set())
            with self.assertRaises(ErreurFormule, msg=interdite):
                evaluer(interdite, self.VARIABLES, {})

    def test_une_formule_tient_en_cinq_cents_caracteres(self):
        self.assertEqual(self.calcule('1 + ' * 124 + '1   '), 125)        # 497 caractères, puis des espaces retirés
        self.assertEqual(self.calcule(' 1+' * 166 + '11'), 177)           # 500 tout juste

    def test_la_verification_a_la_saisie_nomme_ce_qui_manque(self):
        verifier('SALAIRE_BASE * min(ANCIENNETE, 25) / 100', {'SALAIRE_BASE', 'ANCIENNETE'}, {'min'})
        with self.assertRaisesMessage(ErreurFormule, 'ANCIENETE'):
            verifier('SALAIRE_BASE * ANCIENETE', {'SALAIRE_BASE', 'ANCIENNETE'}, set())              # faute de frappe
        with self.assertRaisesMessage(ErreurFormule, 'bareme'):
            verifier('bareme(SALAIRE_BASE)', {'SALAIRE_BASE'}, {'min'})
