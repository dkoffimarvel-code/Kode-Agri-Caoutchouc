"""Formules de paie (§ 7.3.2) : un petit langage d'expressions — nombres, données nommées, opérations, comparaisons,
condition « a if test else b » et quelques fonctions. Une formule est analysée puis calculée par ce module : elle n'est
jamais exécutée comme du code, et tout ce qui n'est pas un calcul est refusé."""
import ast
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation

LONGUEUR_MAXIMALE = 500


class ErreurFormule(ValueError):
    pass


def _arrondi(valeur, decimales=None):
    """arrondi(x) : aux décimales de la devise de tenue (le franc en XOF, le centime en EUR) ; arrondi(x, n) : à n."""
    if decimales is None:
        from core.models import devise_societe          # le module reste sans base de données à l'import
        decimales = devise_societe().decimales
    return Decimal(valeur).quantize(Decimal(1).scaleb(-int(decimales)), ROUND_HALF_UP)


FONCTIONS = {'min': min, 'max': max, 'abs': abs, 'arrondi': _arrondi}
OPERATIONS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
              ast.Div: lambda a, b: a / b}
COMPARAISONS = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b,
                ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}
AUTORISES = (ast.Expression, ast.Load, ast.Name, ast.Constant, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
             ast.Call, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, *OPERATIONS, *COMPARAISONS)


def _analyser(formule):
    """Arbre de la formule, après avoir vérifié qu'elle ne contient que des constructions de calcul."""
    texte = (formule or '').strip()
    if not texte:
        raise ErreurFormule('La formule est vide.')
    if len(texte) > LONGUEUR_MAXIMALE:
        raise ErreurFormule(f'La formule dépasse {LONGUEUR_MAXIMALE} caractères.')
    try:
        arbre = ast.parse(texte, mode='eval')
    except (SyntaxError, ValueError, RecursionError):
        raise ErreurFormule('La formule est mal écrite : vérifiez les parenthèses et les opérateurs.')
    for noeud in ast.walk(arbre):
        calcul = isinstance(noeud, AUTORISES)
        if isinstance(noeud, ast.Constant):             # des nombres seulement : ni texte, ni vrai ou faux
            calcul = isinstance(noeud.value, (int, float)) and not isinstance(noeud.value, bool)
        elif isinstance(noeud, ast.Call):               # une fonction nommée (un argument nommé n'est pas admis)
            calcul = isinstance(noeud.func, ast.Name)
        if not calcul:
            raise ErreurFormule('Une formule ne contient que des nombres, des données, les opérations + - * /, des '
                                'comparaisons, « a if condition else b » et des fonctions.')
    return arbre


def _appels(arbre):
    return {noeud.func.id for noeud in ast.walk(arbre) if isinstance(noeud, ast.Call)}


def noms(formule):
    """Données dont dépend la formule (sans ses fonctions)."""
    arbre = _analyser(formule)
    return {noeud.id for noeud in ast.walk(arbre) if isinstance(noeud, ast.Name)} - _appels(arbre)


def verifier(formule, donnees_connues, fonctions_connues=()):
    """Contrôle à la saisie : la formule est bien écrite et ne s'appuie que sur des données et des fonctions connues."""
    arbre = _analyser(formule)
    inconnues = sorted(_appels(arbre) - set(FONCTIONS) - set(fonctions_connues))
    if inconnues:
        raise ErreurFormule(f'Fonction inconnue : {", ".join(inconnues)}.')
    inconnues = sorted(noms(formule) - set(donnees_connues))
    if inconnues:
        raise ErreurFormule(f'Donnée inconnue : {", ".join(inconnues)}.')


def evaluer(formule, donnees, fonctions=None):
    """Valeur de la formule pour ces données ; les fonctions fournies s'ajoutent à min, max, abs et arrondi."""
    fonctions = {**FONCTIONS, **(fonctions or {})}

    def valeur(noeud):
        if isinstance(noeud, ast.Constant):
            return Decimal(str(noeud.value))
        if isinstance(noeud, ast.Name):
            if noeud.id not in donnees:
                raise ErreurFormule(f'Donnée inconnue : {noeud.id}.')
            return donnees[noeud.id]
        if isinstance(noeud, ast.BinOp):
            return OPERATIONS[type(noeud.op)](valeur(noeud.left), valeur(noeud.right))
        if isinstance(noeud, ast.UnaryOp):
            operande = valeur(noeud.operand)
            return (not operande) if isinstance(noeud.op, ast.Not) else -operande if isinstance(noeud.op, ast.USub) else operande
        if isinstance(noeud, ast.IfExp):                # seule la branche retenue est calculée
            return valeur(noeud.body) if valeur(noeud.test) else valeur(noeud.orelse)
        if isinstance(noeud, ast.BoolOp):
            if isinstance(noeud.op, ast.And):
                return all(valeur(v) for v in noeud.values)
            return any(valeur(v) for v in noeud.values)
        if isinstance(noeud, ast.Compare):
            gauche = valeur(noeud.left)
            for operateur, suivant in zip(noeud.ops, noeud.comparators):
                droite = valeur(suivant)
                if not COMPARAISONS[type(operateur)](gauche, droite):
                    return False
                gauche = droite
            return True
        if noeud.func.id not in fonctions:              # ast.Call : le seul nœud restant après l'analyse
            raise ErreurFormule(f'Fonction inconnue : {noeud.func.id}.')
        return fonctions[noeud.func.id](*[valeur(a) for a in noeud.args])
    try:
        resultat = valeur(_analyser(formule).body)
    except (DivisionByZero, ZeroDivisionError):
        raise ErreurFormule('Division par zéro dans la formule.')
    except (InvalidOperation, TypeError, ArithmeticError):
        raise ErreurFormule('La formule ne peut pas être calculée avec ces données.')
    return Decimal(resultat) if not isinstance(resultat, bool) else Decimal(int(resultat))


# ---------------------------------------------------------------- Vocabulaire des formules de paie

DONNEES_PAIE = {
    'SALAIRE_MENSUEL': 'Salaire mensuel du contrat (taux horaire × heures mensuelles pour un contrat à l\'heure)',
    'TAUX_HORAIRE': 'Taux de l\'heure (salaire mensuel ÷ heures mensuelles pour un contrat au mois)',
    'HEURES_MENSUELLES': 'Durée mensuelle de référence (paramètre général)',
    'PRORATA': 'Part du mois passée sous contrat (1 pour un mois complet)',
    'PART_CONGES': 'Part du mois en congé payé, salaire maintenu',
    'PART_NON_PAYEE': 'Part du mois non rémunérée (absences sans maintien, demi-salaire compté pour moitié)',
    'JOURS_CONGES': 'Jours de congé payé pris dans le mois',
    'JOURS_NON_PAYES': 'Jours d\'absence non rémunérés dans le mois (un jour à demi-salaire compte pour 0,5)',
    'HEURES_THEORIQUES': 'Heures de l\'horaire théorique du mois',
    'HEURES_TRAVAILLEES': 'Heures pointées, heures supplémentaires comprises',
    'HEURES_NORMALES': 'Heures pointées hors heures supplémentaires',
    'HS_RANG1': 'Heures supplémentaires du premier rang (par semaine, jusqu\'au seuil paramétré)',
    'HS_RANG2': 'Heures supplémentaires au-delà du premier rang',
    'HS_REPOS': 'Heures travaillées un jour de repos ou férié',
    'HEURES_FERIEES': 'Heures de l\'horaire tombant un jour férié chômé',
    'HEURES_ABSENCE_PAYEES': 'Heures d\'absence dont le salaire est maintenu, au taux de maintien',
    'HEURES_MISSION': 'Heures de l\'horaire des jours passés en mission, où l\'on ne pointe pas',
    'ANCIENNETE_MOIS': 'Ancienneté en mois révolus à la fin du mois',
    'ANCIENNETE_ANNEES': 'Ancienneté en années révolues à la fin du mois',
    'ENFANTS': 'Enfants à charge',
    'PARTS': 'Parts fiscales (situation de famille et enfants à charge)',
    'JOURS_CONGES_DUS': 'Jours de congé acquis et non pris, à indemniser sur le dernier bulletin',
    'SALAIRE_JOURNALIER': 'Salaire mensuel ÷ jours ouvrables moyens du mois (paramètre général)',
}
AGREGATS = {
    'BRUT': 'Total des gains déjà calculés', 'BRUT_COTISABLE': 'Gains soumis aux cotisations sociales',
    'BRUT_IMPOSABLE': 'Gains soumis à l\'impôt', 'COTISATIONS_SALARIALES': 'Cotisations salariales déjà calculées',
    'NET_IMPOSABLE': 'Brut imposable moins cotisations salariales', 'IMPOT': 'Impôt déjà calculé',
    'AUTRES_RETENUES': 'Autres retenues déjà calculées',
}
FONCTIONS_PAIE = {'ITS': 'Impôt par tranches sur la base donnée (barème en vigueur)',
                  'RICF': 'Réduction d\'impôt pour charges de famille selon le nombre de parts'}
