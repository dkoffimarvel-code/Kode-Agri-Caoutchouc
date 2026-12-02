"""Tableau d'amortissement (§ 3.2) : échéancier mensuel des dotations. Calcul pur : la seule lecture en base est la
devise de tenue, une fois par échéancier, quand l'appelant ne la passe pas.

Linéaire : au prorata des jours depuis la mise en service, sur une année de 360 jours (mois de 30 jours).
Dégressif : par exercice civil, taux linéaire × coefficient appliqué à la valeur nette ; le mois d'acquisition compte
en entier, et le linéaire sur les années restantes prend le relais dès qu'il est plus fort. Les dotations sont à
l'arrondi de la devise de tenue : au franc en XOF, au centime en euros.
Sortie du parc : le plan s'arrête à la date de sortie, le dernier jour d'un mois valant le mois entier.
"""
from datetime import date
from decimal import Decimal

UN = Decimal(1)


def devise_du_calcul(devise=None):
    """La devise dont un calcul prend l'arrondi : celle que l'appelant passe (un Devise), sinon la devise de tenue, lue
    une fois."""
    if devise is not None:
        return devise
    from core.models import devise_societe              # le module reste sans base de données à l'import
    return devise_societe()


def _arrondi(montant, devise):
    from core.models import arrondi
    return arrondi(montant, devise)


def fin_de_mois(annee, mois):
    return date(annee + mois // 12, mois % 12 + 1, 1) - date.resolution


def coefficient_degressif(duree):
    """Coefficient fiscal usuel : 1,5 jusqu'à 4 ans, 2 pour 5 ou 6 ans, 2,5 au-delà."""
    return Decimal('1.5') if duree <= 4 else Decimal(2) if duree <= 6 else Decimal('2.5')


def _jour(d):
    """Rang du jour dans un calendrier de 360 jours : le 31 compte comme le 30."""
    return d.year * 360 + (d.month - 1) * 30 + min(d.day, 30)


def jours_360(debut, fin):
    """Jours écoulés entre deux dates, en mois de 30 jours."""
    return _jour(fin) - _jour(debut)


def _quantieme(d):
    """Jour du mois d'une sortie, de 1 à 30 : le dernier jour du mois vaut le mois entier."""
    return 30 if d == fin_de_mois(d.year, d.month) else min(d.day, 30)


def prorata(montant, sortie, debut=None, devise=None):
    """Part d'une dotation mensuelle courue jusqu'à la date de sortie, en mois de 30 jours, à l'arrondi de la devise.
    `debut`, s'il tombe dans le mois de la sortie, est le premier jour que la dotation couvre (mise en service ou
    reprise en linéaire)."""
    premier = min(debut.day, 30) if debut and (debut.year, debut.month) == (sortie.year, sortie.month) else 1
    return _arrondi(Decimal(montant) * (_quantieme(sortie) - premier + 1) / (31 - premier), devise_du_calcul(devise))


def _lineaire(reste, jours, debut, arret=None):
    """Cumuls de fin de mois d'un reste à amortir étalé sur `jours` jours à compter de `debut`."""
    if jours <= 0:                                   # durée d'utilité déjà écoulée : le solde part d'un coup
        return [(fin_de_mois(debut.year, debut.month), reste)]
    veille, cibles = _jour(debut) - 1, []
    limite = jours if arret is None else min(jours, arret.year * 360 + (arret.month - 1) * 30 + _quantieme(arret) - veille)
    annee, mois = debut.year, debut.month
    while True:
        ecoules = min(annee * 360 + mois * 30 - veille, limite)
        cibles.append((fin_de_mois(annee, mois), reste * ecoules / jours))
        if ecoules >= limite:
            return cibles
        annee, mois = annee + mois // 12, mois % 12 + 1


def _degressif(reste, duree, taux, mise_en_service, debut, devise, arret=None):
    """Cumuls de fin de mois : une annuité par exercice civil, répartie sur les mois de l'exercice."""
    cibles, cumul = [], Decimal(0)
    annee, premier_mois = debut.year, debut.month
    if arret is not None and (arret.year, arret.month) < (annee, premier_mois):
        return cibles
    while reste > 0:
        restantes = duree - (annee - mise_en_service.year)           # exercices restants, celui-ci compris
        if restantes <= 0:                                           # durée d'utilité déjà écoulée : le solde part d'un coup
            return cibles + [(fin_de_mois(annee, premier_mois), cumul + reste)]
        mois = 13 - premier_mois
        if restantes <= 1:
            annuite = reste                                          # dernier exercice : tout le reste
        else:
            annuite = _arrondi(reste * max(taux, UN / restantes) * mois / 12, devise)
        for rang in range(1, mois + 1):
            courant = premier_mois + rang - 1
            if arret is not None and (annee, courant) == (arret.year, arret.month):          # mois de la sortie, au prorata
                cibles.append((fin_de_mois(annee, courant), cumul + annuite * (30 * rang - 30 + _quantieme(arret)) / (30 * mois)))
                return cibles
            cibles.append((fin_de_mois(annee, courant), cumul + annuite * rang / mois))
        cumul, reste = cumul + annuite, reste - annuite
        annee, premier_mois = annee + 1, 1
    return cibles


def echeancier(valeur, duree, methode, mise_en_service, coefficient=None, anterieurs=0, reprise=None, arret=None,
               devise=None):
    """Échéances [(fin de mois, dotation)] jusqu'à l'amortissement complet, à l'arrondi de `devise` (un Devise ; la
    devise de tenue par défaut).

    Pour une immobilisation existante reprise en cours de vie, `anterieurs` est le cumul déjà amorti à la date de
    `reprise` : le reste s'amortit sur la durée d'utilité qui reste à courir. `arret` est la date d'une sortie du parc :
    le plan s'y arrête, et sa dernière échéance ne compte que les jours courus jusque-là.
    """
    reste = Decimal(valeur) - Decimal(anterieurs or 0)
    if reste <= 0 or duree <= 0:
        return []
    devise, debut = devise_du_calcul(devise), reprise or mise_en_service
    if methode == 'DEGRESSIF':
        taux = Decimal(coefficient or coefficient_degressif(duree)) / duree
        cibles = _degressif(reste, duree, taux, mise_en_service, debut, devise, arret)
    else:
        cibles = _lineaire(reste, duree * 360 - (_jour(debut) - _jour(mise_en_service)), debut, arret)
    plan, deja = [], Decimal(0)
    for jour, cumul in cibles:                       # chaque échéance arrondit le cumul : rien ne se perd
        # La dernière solde le reste au centime près (valeur convertie d'une devise) ; aucune ne le dépasse.
        atteint = reste if cumul >= reste else min(_arrondi(cumul, devise), reste)
        if atteint > deja:
            plan.append((jour, atteint - deja))
            deja = atteint
    return plan
