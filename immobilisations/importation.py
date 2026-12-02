"""§ 5.3.7 — import en masse du parc existant : modèle à remplir, contrôles ligne à ligne, biens repris sans écriture, et
suppression d'un import tant qu'aucun de ses biens n'a vécu."""
import csv
import io
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import openpyxl
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from core.crud import nombre_exact
from core.models import ZERO, CentreCout, ErreurMetier, Tiers, Usine, journaliser
from maintenance.models import Compteur, Equipement
from parc.models import Vehicule
from . import services as s
from .models import METHODES, CategorieImmobilisation, Immobilisation, ImportParc

COLONNES = ['Désignation', 'Code catégorie', 'Code site', 'Localisation', 'N° de série', 'Code fournisseur',
            'Date d\'acquisition', 'Valeur', 'Date de mise en service', 'Amortissements antérieurs', 'Date de reprise',
            'Méthode', 'Durée', 'Coefficient', 'Centre de coûts', 'Équipement', 'Type de compteur', 'Relevé de départ',
            'Unités prévues']
CHAMPS = {'designation': 'Désignation', 'categorie': 'Code catégorie', 'usine': 'Code site', 'localisation': 'Localisation',
          'numero_serie': 'N° de série', 'fournisseur': 'Code fournisseur', 'date_acquisition': 'Date d\'acquisition',
          'valeur': 'Valeur', 'date_mise_en_service': 'Date de mise en service',
          'amortissements_anterieurs': 'Amortissements antérieurs', 'date_reprise': 'Date de reprise', 'methode': 'Méthode',
          'duree': 'Durée', 'coefficient': 'Coefficient', 'centre_cout': 'Centre de coûts',
          'releve_depart': 'Relevé de départ', 'unites_prevues': 'Unités prévues'}
DATES = ('date_acquisition', 'date_mise_en_service', 'date_reprise')
NOMBRES = ('valeur', 'amortissements_anterieurs', 'duree', 'coefficient', 'releve_depart', 'unites_prevues')
AIDE = [
    'Une ligne par bien, sous la ligne des colonnes de la feuille « Parc » : n\'en changez ni l\'ordre ni les libellés.',
    'Le classeur s\'importe tel quel (.xlsx), ou enregistré au format CSV avec le point-virgule pour séparateur.',
    'Obligatoires : Désignation, Code catégorie, Date d\'acquisition et Valeur (hors taxes). Dates au format jj/mm/aaaa.',
    'Codes catégorie, site, fournisseur, centre de coûts et équipement : ceux des référentiels de l\'ERP.',
    'Méthode, Durée, Coefficient et Centre de coûts vides : ceux de la catégorie. Méthode : LINEAIRE, DEGRESSIF ou UNITES.',
    'Bien en service (mise en service passée) : indiquez la date de reprise, à partir de laquelle l\'ERP calcule les '
    'dotations (la date de mise en service s\'il doit toutes les calculer), et les amortissements antérieurs cumulés à cette '
    'date. Le bien est créé en service avec son tableau d\'amortissement, sans écriture : sa valeur et ses amortissements '
    'arrivent avec la balance d\'ouverture.',
    'Bien sans date de mise en service, ou mis en service à une date à venir : créé à mettre en service.',
    'Équipement : le code de la fiche machine, ou l\'immatriculation du véhicule, à relier au bien.',
    'Unités d\'œuvre (méthode UNITES) : l\'équipement, son type de compteur (HEURES, TONNES, CYCLES ou KM), le relevé du '
    'compteur à la date de départ et les unités que le bien doit encore fournir. Ces trois colonnes ne servent qu\'à cette '
    'méthode.',
    'À la moindre erreur, rien n\'est importé : chaque erreur est listée avec le numéro de sa ligne.',
    'Un import se supprime, avec ses biens, tant qu\'aucun d\'eux n\'a de dotation comptabilisée ni d\'autre événement.',
]
EVENEMENTS = [({'echeances__statut': 'COMPTABILISEE'}, 'une dotation comptabilisée'),
              ({'depreciations__isnull': False}, 'une dépréciation'),
              ({'reevaluations__isnull': False}, 'une réévaluation'),
              ({'complements__isnull': False}, 'un complément de valeur'),
              ({'sorties__isnull': False}, 'une sortie'),
              ({'lignes_inventaire__isnull': False}, 'une ligne d\'inventaire'),
              ({'lignes_facture__isnull': False}, 'une facture rattachée'),
              ({'annulations__isnull': False}, 'une demande d\'annulation')]
HEURE = re.compile(r'(\S+)(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?')


def _cle(texte):
    """Texte comparable : sans accents ni casse, apostrophes et ligatures ramenées à l'ASCII."""
    texte = str(texte).replace('œ', 'oe').replace('Œ', 'OE').replace('’', '\'')
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', texte) if not unicodedata.combining(c)).upper().split())


METHODES_LUES = {**{_cle(code): code for code, _ in METHODES}, **{_cle(libelle): code for code, libelle in METHODES}}
COMPTEURS_LUS = {**{_cle(code): code for code, _ in Compteur.TYPES}, **{_cle(libelle): code for code, libelle in Compteur.TYPES}}


def _minuscule(texte):
    """Minuscule initiale d'un message repris après « Ligne N : », sauf devant un sigle ou un numéro."""
    return texte[:1].lower() + texte[1:] if texte[1:2].islower() else texte


def _texte(valeur):
    if valeur is None:
        return ''
    if isinstance(valeur, float) and valeur.is_integer():
        valeur = int(valeur)
    return str(valeur).strip()


def _date(valeur):
    """Date d'une cellule : une date du classeur, ou un texte jj/mm/aaaa (aaaa-mm-jj admis) ; None si vide."""
    if isinstance(valeur, datetime):
        return valeur.date()
    if isinstance(valeur, date):
        return valeur
    texte = _texte(valeur)
    if not texte:
        return None
    lu = HEURE.fullmatch(texte)
    for format in ('%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(lu.group(1), format).date()
        except (AttributeError, ValueError):
            pass
    raise ValueError(texte)


def _nombre(valeur):
    """Nombre d'une cellule : un nombre du classeur, lu comme le tableur l'affiche (15 chiffres significatifs), ou un texte
    comme « 12 000 000,50 » ; None si vide."""
    if isinstance(valeur, bool):
        raise ValueError(valeur)
    if isinstance(valeur, int):
        return Decimal(valeur)
    texte = f'{valeur:.15g}' if isinstance(valeur, float) else re.sub(r'\s', '', _texte(valeur))
    if not texte:
        return None
    if ',' in texte:
        texte = texte.replace('.', '').replace(',', '.')
    try:
        nombre = Decimal(texte)
    except InvalidOperation:
        raise ValueError(texte)
    if not nombre.is_finite():
        raise ValueError(texte)
    return nombre


def modele_import():
    """Classeur à remplir : la feuille « Parc », avec les colonnes de l'import, et son mode d'emploi."""
    wb = openpyxl.Workbook()
    feuille = wb.active
    feuille.title = 'Parc'
    feuille.append(COLONNES)
    for i, colonne in enumerate(COLONNES, start=1):
        feuille.cell(row=1, column=i).font = Font(bold=True)
        feuille.column_dimensions[get_column_letter(i)].width = max(14, len(colonne) + 4)
    feuille.freeze_panes = 'A2'
    aide = wb.create_sheet('Mode d\'emploi')
    for texte in AIDE + [
            'Codes catégorie : ' + ', '.join(f'{c.code} ({c.libelle})' for c in CategorieImmobilisation.objects.filter(actif=True)),
            'Codes site : ' + ', '.join(u.code for u in Usine.objects.all())]:
        aide.append([texte])
    aide.column_dimensions['A'].width = 150
    sortie = io.BytesIO()
    wb.save(sortie)
    return sortie.getvalue()


def _lire(fichier, nom):
    """[(numéro de ligne, {colonne: valeur})] des lignes non vides du fichier, après contrôle de ses colonnes."""
    extension = nom.lower().rsplit('.', 1)[-1] if '.' in nom else ''
    if extension == 'xlsx':
        try:
            classeur = openpyxl.load_workbook(fichier, data_only=True, read_only=True)
            feuille = classeur['Parc'] if 'Parc' in classeur.sheetnames else classeur.active
            lignes = [list(ligne) for ligne in feuille.iter_rows(values_only=True)]
            classeur.close()
        except Exception:
            raise ErreurMetier(f'« {nom} » n\'est pas un classeur Excel (.xlsx) lisible.')
    elif extension == 'csv':
        contenu = fichier.read()
        try:
            texte = contenu.decode('utf-8-sig')
        except UnicodeDecodeError:                  # enregistré par le tableur dans le jeu de caractères de Windows
            texte = contenu.decode('cp1252', errors='replace')
        lignes = list(csv.reader(io.StringIO(texte, newline=''), delimiter=';'))
    else:
        raise ErreurMetier(f'« {nom} » : importez le modèle rempli, enregistré au format .xlsx ou .csv (séparateur '
                           'point-virgule).')
    entete = [_texte(c) for c in (lignes[0] if lignes else [])]
    while entete and not entete[-1]:
        entete.pop()
    if [_cle(c) for c in entete] != [_cle(c) for c in COLONNES]:
        raise ErreurMetier('Les colonnes du fichier ne sont pas celles du modèle d\'import : ' + ', '.join(COLONNES)
                           + '. Téléchargez le modèle et gardez ses colonnes dans cet ordre (séparées par des points-virgules '
                             'dans un fichier .csv).')
    resultat = []
    for n, cellules in enumerate(lignes[1:], start=2):
        cellules = (list(cellules) + [None] * len(COLONNES))[:len(COLONNES)]
        if any(_texte(c) for c in cellules):
            resultat.append((n, dict(zip(COLONNES, cellules))))
    if not resultat:
        raise ErreurMetier('Le fichier ne contient aucun bien à importer : une ligne par bien, sous la ligne des colonnes.')
    return resultat


def _table(modele, codes):
    """Les fiches du référentiel dont le code figure dans le fichier, par code en capitales : la casse n'importe pas."""
    codes = {c.upper() for c in codes if c}
    if not codes:
        return {}
    pks = {code.upper(): pk for code, pk in modele.objects.values_list('code', 'pk') if code and code.upper() in codes}
    objets = modele.objects.in_bulk(pks.values())
    return {code: objets[pk] for code, pk in pks.items()}


def _referentiels(lignes):
    def codes(colonne):
        return {_texte(ligne[colonne]) for _, ligne in lignes}
    return {'categorie': _table(CategorieImmobilisation, codes('Code catégorie')), 'usine': _table(Usine, codes('Code site')),
            'fournisseur': _table(Tiers, codes('Code fournisseur')), 'centre_cout': _table(CentreCout, codes('Centre de coûts')),
            'equipement': _table(Equipement, codes('Équipement'))}


def _relier(equipement, fiche):
    """Relie la fiche machine au bien ; celle d'un véhicule suit son véhicule, relié avec elle."""
    Equipement.objects.filter(pk=equipement.pk).update(immobilisation=fiche)
    Vehicule.objects.filter(equipement=equipement).update(immobilisation=fiche)
    equipement.immobilisation = fiche


def _importer_ligne(imp, n, ligne, tables, equipements, user):
    """Contrôle puis crée le bien d'une ligne. Lève une ErreurMetier qui liste toutes les erreurs de la ligne."""
    texte = {colonne: _texte(valeur) for colonne, valeur in ligne.items()}
    erreurs, exclus, valeurs = [], set(), {}
    for champ, colonne, inconnu in (('categorie', 'Code catégorie', 'catégorie inconnue'), ('usine', 'Code site', 'site inconnu'),
                                    ('fournisseur', 'Code fournisseur', 'fournisseur inconnu'),
                                    ('centre_cout', 'Centre de coûts', 'centre de coûts inconnu'),
                                    ('equipement', 'Équipement', 'équipement inconnu')):
        valeurs[champ] = tables[champ].get(texte[colonne].upper()) if texte[colonne] else None
        if texte[colonne] and valeurs[champ] is None:
            erreurs.append(f'{inconnu} « {texte[colonne]} »')
            exclus.add(champ)
    if valeurs['categorie'] is not None and not valeurs['categorie'].actif:
        erreurs.append(f'catégorie inactive « {texte["Code catégorie"]} »')
    for champ in DATES:
        try:
            valeurs[champ] = _date(ligne[CHAMPS[champ]])
        except ValueError:
            erreurs.append(f'{_minuscule(CHAMPS[champ])} illisible « {texte[CHAMPS[champ]]} » (jj/mm/aaaa)')
            valeurs[champ] = None
            exclus.add(champ)
    for champ in NOMBRES:
        try:
            valeurs[champ] = _nombre(ligne[CHAMPS[champ]])
            if champ == 'duree' and valeurs[champ] is not None and valeurs[champ] != valeurs[champ].to_integral_value():
                raise ValueError(valeurs[champ])
        except ValueError:
            colonne = CHAMPS[champ]
            attendu = 'nombre entier d\'années attendu' if champ == 'duree' else 'nombre attendu'
            erreurs.append(f'{_minuscule(colonne)} illisible{"s" if colonne.split()[0].endswith("s") else ""} « {texte[colonne]} » '
                           f'({attendu})')
            valeurs[champ] = None
            exclus.add(champ)
    methode = ''
    if texte['Méthode']:
        methode = METHODES_LUES.get(_cle(texte['Méthode']), '')
        if not methode:
            erreurs.append(f'méthode inconnue « {texte["Méthode"]} » (LINEAIRE, DEGRESSIF ou UNITES)')
            exclus.add('methode')
    type_compteur = ''
    if texte['Type de compteur']:
        type_compteur = COMPTEURS_LUS.get(_cle(texte['Type de compteur']), '')
        if not type_compteur:
            erreurs.append(f'type de compteur inconnu « {texte["Type de compteur"]} » (HEURES, TONNES, CYCLES ou KM)')
    equipement = valeurs.pop('equipement')
    if equipement is not None:
        if equipement.pk in equipements:
            erreurs.append(f'l\'équipement {equipement.code} figure déjà ligne {equipements[equipement.pk]}')
        else:
            equipements[equipement.pk] = n
            if equipement.immobilisation_id:
                erreurs.append(f'l\'équipement {equipement.code} est déjà relié à {equipement.immobilisation}')
    unites = methode or (valeurs['categorie'].methode if valeurs['categorie'] is not None else '')
    if unites == 'UNITES' and not (texte['Équipement'] and texte['Type de compteur']):
        erreurs.append('unités d\'œuvre : indiquez l\'équipement et le type de compteur dont les relevés feront les dotations')
    elif unites not in ('', 'UNITES') and 'methode' not in exclus and (texte['Type de compteur'] or texte['Relevé de départ']
                                                                    or texte['Unités prévues']):
        erreurs.append('type de compteur, relevé de départ et unités prévues ne servent qu\'à l\'amortissement par unités '
                       'd\'œuvre (méthode UNITES)')
    service = valeurs['date_mise_en_service']
    en_service = service is not None and service <= timezone.localdate()
    if en_service and valeurs['date_reprise'] is None and 'date_reprise' not in exclus:
        erreurs.append(f'date de reprise manquante pour ce bien en service depuis le {service:%d/%m/%Y} : celle à partir de '
                       'laquelle l\'ERP calcule les dotations (la date de mise en service s\'il doit toutes les calculer), '
                       'avec les amortissements antérieurs cumulés à cette date')
    fiche = Immobilisation(designation=texte['Désignation'], localisation=texte['Localisation'], numero_serie=texte['N° de série'],
                           methode=methode, import_parc=imp, **{**valeurs, 'duree': valeurs['duree'] and int(valeurs['duree']),
                                                                'amortissements_anterieurs': valeurs['amortissements_anterieurs'] or ZERO})
    try:
        fiche.full_clean(exclude=exclus)
    except ValidationError as e:
        for champ, messages in e.message_dict.items():
            for message in messages if champ not in exclus else []:   # déjà signalée : illisible ou inconnue
                message = _minuscule(message.rstrip('.'))
                erreurs.append(message if champ == NON_FIELD_ERRORS else
                               f'{CHAMPS.get(champ) or fiche._meta.get_field(champ).verbose_name} — {message}')
    if en_service and unites == 'UNITES' and equipement is not None and type_compteur and fiche.releve_depart is not None:
        compteur = equipement.compteurs.filter(type=type_compteur).first()
        dernier = compteur.releves.filter(date__lte=fiche.depart()).order_by('-date', '-id').first() if compteur else None
        if dernier is not None and dernier.valeur != fiche.releve_depart:
            erreurs.append(f'le compteur {type_compteur} de {equipement.code} a déjà un relevé de {nombre_exact(dernier.valeur)} '
                           f'{compteur.unite()} au {dernier.date:%d/%m/%Y}, qui fait le relevé de départ : videz la colonne '
                           '« Relevé de départ », ou corrigez ce relevé sur la fiche de l\'équipement')
    if erreurs:
        raise ErreurMetier(erreurs)
    fiche.save()
    if equipement is not None:
        _relier(equipement, fiche)
        if type_compteur:
            fiche.compteur, _ = Compteur.objects.get_or_create(equipement=equipement, type=type_compteur)
            fiche.save()
    journaliser(user, fiche, 'Création', f'Import du parc existant {imp.reference} ({imp.fichier}), ligne {n}')
    if en_service:
        try:
            s.mettre_en_service(fiche, user)
        except ValidationError as e:
            raise ErreurMetier([_minuscule(m.rstrip('.')) for m in e.messages])


@transaction.atomic
def importer_parc(fichier, nom, user=None):
    """§ 5.3.7 — importe le parc décrit par le fichier (le modèle rempli, en .xlsx ou en .csv séparé par des
    points-virgules). Chaque ligne est contrôlée ; à la moindre erreur, rien n'est importé et l'ErreurMetier liste
    « Ligne N : … » pour chaque ligne en erreur. Un bien dont la mise en service est passée est créé en service, son plan
    repris à la date de reprise, sans écriture : sa valeur et ses amortissements arrivent avec la balance d'ouverture.
    Les autres sont créés à mettre en service."""
    lignes = _lire(fichier, nom)
    tables = _referentiels(lignes)
    imp = ImportParc.objects.create(utilisateur=user if getattr(user, 'pk', None) else None, fichier=nom[:200])
    erreurs, equipements = [], {}
    for n, ligne in lignes:
        try:
            with transaction.atomic():
                _importer_ligne(imp, n, ligne, tables, equipements, user)
        except ValidationError as e:
            erreurs.append(f'Ligne {n} : ' + ' ; '.join(m.rstrip('.') for m in e.messages) + '.')
    if erreurs:
        raise ErreurMetier(erreurs)
    imp.nombre = len(lignes)
    imp.save(update_fields=['nombre'])
    journaliser(user, imp, 'Import', f'{nom} — {s._pluriel(imp.nombre, "bien créé", "biens créés")}')
    return imp


@transaction.atomic
def supprimer_import(imp, user=None, data=None):
    """Supprime l'import et ses biens tant qu'aucun d'eux n'a vécu. Les fiches machines et les véhicules reliés restent,
    déliés ; les relevés des compteurs aussi : ce sont des lectures des machines."""
    biens = imp.immobilisations.all()
    for filtre, evenement in EVENEMENTS:
        bien = biens.filter(**filtre).order_by('id').first()
        if bien is not None:
            raise ErreurMetier(f'Suppression impossible : {bien.numero} a {evenement}. Un import ne se supprime que tant '
                               'qu\'aucun de ses biens n\'a vécu.')
    n = biens.count()
    Equipement.objects.filter(immobilisation__import_parc=imp).update(immobilisation=None)
    Vehicule.objects.filter(immobilisation__import_parc=imp).update(immobilisation=None)
    biens.delete()
    reference = imp.reference
    journaliser(user, imp, 'Suppression', s._pluriel(n, 'bien supprimé', 'biens supprimés'))
    imp.delete()
    return f'{reference} supprimé : {s._pluriel(n, "bien supprimé", "biens supprimés")}.'
