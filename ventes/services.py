"""Règles de gestion du module 5."""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.crud import nombre_exact
from core.models import (Article, ErreurMetier, arrondi, comptabiliser, date_saisie, devise_societe, en_devise_societe,
                         entrepot, journaliser, montant_affiche, mouvement, param, stock)
from production.models import EUDR_COLIS, Colis
from production.services import _deplacer, sortir_colis
from .frais import Frais, commander_frais, resume
from .models import (ChargeLogistique, Conteneur, DocumentLiasse, EquivalentConteneur, FactureVente, LigneSousContrat,
                     PrixReferenceCAF, SousContrat, capacite_conteneur)

CENT = Decimal('0.01')


_date = date_saisie


# ---------------------------------------------------------------- Contrats

def soumettre_contrat(c, user=None, data=None):
    if c.statut not in ('BROUILLON', 'REFUSE'):
        raise ErreurMetier('Ce contrat a déjà été soumis.')
    c.statut = 'SOUMIS'
    c.save()
    journaliser(user, c, 'Soumission à la direction générale')


def approuver_contrat(c, user=None, data=None):
    if c.statut != 'SOUMIS':
        raise ErreurMetier('Seul un contrat soumis peut être approuvé.')
    c.statut = 'APPROUVE'
    c.save()
    journaliser(user, c, 'Approbation DG')


def refuser_contrat(c, user=None, data=None):
    if c.statut != 'SOUMIS':
        raise ErreurMetier('Seul un contrat soumis peut être refusé.')
    c.statut = 'REFUSE'
    c.save()
    journaliser(user, c, 'Refus DG', (data or {}).get('motif', ''))


def reprendre_specs_client(c, user=None, data=None):
    """RG-5.5 : met à jour les spécifications du contrat avec celles de la fiche client."""
    if c.statut not in ('BROUILLON', 'REFUSE'):
        raise ErreurMetier('Les spécifications ne sont modifiables que sur un contrat en brouillon.')
    c.copier_specs(c.client)
    c.save()
    return 'Spécifications reprises de la fiche client.'


# ---------------------------------------------------------------- Sous-contrats

def soumettre_sous_contrat(sc, user=None, data=None):
    if sc.statut != 'BROUILLON':
        raise ErreurMetier('Ce sous-contrat a déjà été soumis.')
    if not sc.lignes.exists():
        raise ErreurMetier('Rattachez au moins un contrat avec sa quantité à livrer.')
    if not sc.armateur_id:
        raise ErreurMetier('Renseignez l\'armateur.')
    if not sc.transitaire_id:
        raise ErreurMetier('Renseignez le transitaire : il reçoit les frais de transit, le DUS et la parafiscalité.')
    if manque := sc.completer_cours():
        raise ErreurMetier(manque)
    sc.statut = 'SOUMIS'
    sc.save()


@transaction.atomic
def valider_sous_contrat(sc, user=None, data=None):
    if sc.statut != 'SOUMIS':
        raise ErreurMetier('Seul un sous-contrat soumis peut être validé.')
    if not sc.documents.exists():
        client = sc.client()
        docs = [l.strip() for l in client.documents_requis.splitlines() if l.strip()] or \
               ['Connaissement (BL)', 'Facture commerciale', 'Liste de colisage', 'Certificat d\'analyse']
        if sc.phyto and not any('phyto' in d.lower() for d in docs):
            docs.append('Certificat phytosanitaire')
        if sc.certificat_garantie:
            docs.append('Certificat de garantie')
        for d in docs:
            DocumentLiasse.objects.create(sous_contrat=sc, libelle=d)
    sc.statut = 'VALIDE'
    sc.save()
    journaliser(user, sc, 'Validation')


# ---------------------------------------------------------------- Voyages et conteneurs

def _article_conteneur(armateur):
    code = ('CNT-' + ''.join(c for c in armateur.nom.upper() if c.isalnum()))[:20]
    return Article.objects.get_or_create(code=code, defaults=dict(
        designation=f'Conteneur {armateur.nom}', categorie='CONTENEUR', suivi='SERIE', unite='u'))[0]


@transaction.atomic
def affecter_conteneurs(voyage, user=None, data=None):
    """Prise des conteneurs au parc armateur : entrée en stock à coût zéro sur le dépôt d'expédition."""
    if voyage.statut != 'PLANIFIE':
        raise ErreurMetier('Les conteneurs de ce voyage sont déjà affectés.')
    conteneurs = list(voyage.conteneurs.select_related('sous_contrat__armateur'))
    if not conteneurs:
        raise ErreurMetier('Ajoutez au moins une ligne de conteneur (2 au maximum).')
    if not (voyage.date_prise and voyage.conducteur):
        raise ErreurMetier('Renseignez le conducteur et la date de prise des conteneurs (bouton Modifier).')
    for c in conteneurs:
        if not (c.numero_serie and c.plomb):
            raise ErreurMetier('Chaque conteneur doit porter son numéro de série et son numéro de plomb.')
        if c.sous_contrat.statut != 'VALIDE':
            raise ErreurMetier(f'Le sous-contrat {c.sous_contrat} n\'est pas validé.')
        c.statut, c.date_prise = 'VIDE', voyage.date_prise
        c.save()
        mouvement(voyage.date_prise, _article_conteneur(c.sous_contrat.armateur), entrepot('EXPEDITION', voyage.usine),
                  1, 0, voyage.numero, f'Prise du conteneur {c.numero_serie}')
    voyage.statut = 'AFFECTE'
    voyage.save()


def _maj_voyage(voyage):
    if voyage.statut == 'AFFECTE' and not voyage.conteneurs.filter(statut__in=('PREVU', 'VIDE', 'EMPOTAGE')).exists():
        voyage.statut = 'A_CLOTURER'      # RG-5.17
        voyage.save()


@transaction.atomic
def receptionner_terre_plein(conteneur, user=None, data=None):
    """Retour du chauffeur : la décharge contresignée donne la date d'entrée au parc terre-plein."""
    if conteneur.statut != 'EMPOTE':
        raise ErreurMetier('Seul un conteneur empoté et sorti de l\'usine peut être réceptionné au terre-plein.')
    conteneur.statut, conteneur.date_terre_plein = 'TERRE_PLEIN', _date(data)
    conteneur.save()


@transaction.atomic
def cloturer_voyage(voyage, user=None, data=None):
    """RG-5.18 / RG-5.19 : la clôture commande au transporteur le voyage et, s'il y a lieu, l'immobilisation du camion."""
    if voyage.statut != 'A_CLOTURER':
        raise ErreurMetier('Le voyage n\'est clôturable que lorsque tous ses conteneurs sont empotés.')
    if voyage.frais_immobilisation and not voyage.motif_immobilisation:
        raise ErreurMetier('Le motif de l\'immobilisation du camion est obligatoire.')
    frais = [Frais('VOYAGE_BITRAIN' if voyage.type_transport == 'BITRAIN' else 'VOYAGE_SIMPLE', 1,
                   f'Voyage {voyage.numero} ({voyage.get_type_transport_display()})')]
    if voyage.frais_immobilisation > 0:
        frais.append(Frais('IMMOBILISATION', 1, voyage.motif_immobilisation, voyage.frais_immobilisation))
    commandes = commander_frais(voyage.transporteur, timezone.localdate(), frais, voyage=voyage, user=user)
    voyage.statut = 'CLOTURE'
    voyage.save()
    journaliser(user, voyage, 'Clôture')
    return f'Voyage {voyage.numero} clôturé. {resume(commandes)}'


def _charge(type_, d, tiers, libelle, montant, sous_contrat=None, voyage=None, declaration='', ecriture=''):
    """Réception de frais générée aux taux des paramètres généraux : ne sert plus qu'au DUS et à la parafiscalité.
    `ecriture` : le libellé de l'écriture, quand le détail de la réception ne tient pas dans ses 150 caractères."""
    montant = arrondi(montant)
    if montant <= 0:
        return None
    ch = ChargeLogistique.objects.create(type=type_, date=d, tiers=tiers, libelle=libelle[:200], montant=montant,
                                         sous_contrat=sous_contrat, voyage=voyage, declaration=declaration)
    # Analytique : la charge suit le grade et le site du sous-contrat, ou le site du voyage.
    axes = {'grade': sous_contrat.grade, 'usine': sous_contrat.usine} if sous_contrat else \
        {'usine': voyage.usine} if voyage else None
    comptabiliser('CHARGE_LOGISTIQUE', d, ecriture or f'{ch.get_type_display()} — {libelle}', montant, tiers, ch.numero,
                  analytique_debit=axes)
    return ch


def facturer_charge(charge, user=None, data=None):
    if charge.statut != 'A_FACTURER':
        raise ErreurMetier('Cette réception est déjà facturée.')
    charge.statut = 'FACTUREE'
    charge.save()


# ---------------------------------------------------------------- Empotage et libération

def colis_eligibles(eq):
    """RG-5.11 / RG-5.15 : seules les palettes conformes aux spécifications du contrat sont proposées."""
    sc = eq.sous_contrat
    specs = sc.specs()
    # Un colis réservé par une facture de vente locale n'est plus disponible pour l'export.
    qs = Colis.objects.filter(article=sc.grade, specifie=True, equivalent__isnull=True, expedie=False,
                              of__usine=sc.usine, of__type='PRODUCTION').exclude(ventes_locales__retourne=False) \
        .select_related('of', 'article').prefetch_related(*EUDR_COLIS).order_by('date', 'id')
    exige_eudr = sc.eudr()
    return [c for c in qs if c.respecte(specs) and (not exige_eudr or c.eudr())]


def _modifiable(eq):
    if eq.statut in ('LIBERE', 'EMPOTE'):
        raise ErreurMetier('Cet équivalent conteneur est libéré : sa composition n\'est plus modifiable.')


@transaction.atomic
def ajouter_colis(eq, colis_ids, user=None):
    _modifiable(eq)
    eligibles = {c.id: c for c in colis_eligibles(eq)}
    choisis = [int(i) for i in colis_ids]
    if eq.nb_colis() + len(choisis) > eq.capacite():
        raise ErreurMetier(f'RG-5.12 : un équivalent conteneur {eq.sous_contrat.get_conditionnement_display().lower()} '
                           f'contient au plus {eq.capacite()} colis.')
    for i in choisis:
        if i not in eligibles:
            raise ErreurMetier('Un colis sélectionné ne répond pas aux spécifications du contrat ou n\'est plus disponible.')
        c = eligibles[i]
        c.equivalent = eq
        c.liberation = 'ATTENTE' if eq.statut == 'CONTROLE' else ''
        c.save()


def retirer_colis(eq, colis, user=None):
    _modifiable(eq)
    colis.equivalent, colis.liberation = None, ''
    colis.save()


def envoyer_liberation(eq, user=None, data=None):
    if eq.statut != 'PREPARATION':
        raise ErreurMetier('Cet équivalent conteneur est déjà au contrôle.')
    if not eq.nb_colis():
        raise ErreurMetier('Affectez d\'abord les colis.')
    eq.colis.update(liberation='ATTENTE')
    eq.statut = 'CONTROLE'
    eq.save()


def _maj_liberation(eq):
    etats = set(eq.colis.values_list('liberation', flat=True))
    if etats == {'CONFORME'}:
        eq.statut = 'LIBERE'
        eq.save()


def controler_colis(eq, colis, conforme, user=None):
    """RG-4.12 : validation colis par colis."""
    if eq.statut != 'CONTROLE':
        raise ErreurMetier('Cet équivalent conteneur n\'est pas en contrôle à libération.')
    if conforme and colis.quarantaine and not eq.sous_contrat.specs().accepte_defaut_texture:
        raise ErreurMetier('Un colis en quarantaine ne peut pas être libéré.')
    colis.liberation = 'CONFORME' if conforme else 'BLOQUE'
    colis.save()
    journaliser(user, colis, 'Contrôle à libération', colis.get_liberation_display())
    _maj_liberation(eq)


def liberer_tout(eq, user=None, data=None):
    """Validation globale, possible seulement si aucun colis n'est bloqué."""
    if eq.statut != 'CONTROLE':
        raise ErreurMetier('Cet équivalent conteneur n\'est pas en contrôle à libération.')
    if eq.colis.filter(liberation='BLOQUE').exists():
        raise ErreurMetier('Des colis sont bloqués : ils doivent être remplacés par l\'agent d\'expédition.')
    for c in eq.colis.filter(liberation='ATTENTE'):
        controler_colis(eq, c, True, user)
    _maj_liberation(eq)
    return 'Équivalent conteneur libéré : le bon de libération et les documents d\'expédition sont disponibles.'


@transaction.atomic
def valider_expedition(eq, user=None, data=None):
    """Bon d'expédition : sortie du stock usine vers le parc terre-plein (RG-5.1)."""
    if eq.statut != 'LIBERE':
        raise ErreurMetier('RG-5.1 : seuls les colis libérés par la qualité peuvent être expédiés.')
    c = eq.conteneur
    if not c or c.statut not in ('VIDE', 'EMPOTAGE'):
        raise ErreurMetier('Affectez à cet équivalent un conteneur vide pris au parc armateur (bouton Modifier).')
    if c.sous_contrat_id != eq.sous_contrat_id:
        raise ErreurMetier('Le conteneur est prévu pour un autre sous-contrat.')
    d = _date(data)
    destination = entrepot('TERRE_PLEIN')
    for colis in eq.colis.all():
        _deplacer(colis, destination, d, eq.numero, f'Expédition conteneur {c.numero_serie}')
    eq.statut, eq.date_expedition = 'EMPOTE', d
    eq.save()
    c.statut = 'EMPOTE'
    c.save()
    _maj_voyage(c.voyage)
    journaliser(user, eq, 'Bon d\'expédition validé', c.numero_serie)


def apres_enregistrement_equivalent(eq):
    c = eq.conteneur
    if c and c.statut == 'VIDE':
        c.statut = 'EMPOTAGE'
        c.save()


# ---------------------------------------------------------------- Port, embarquement, facturation

@transaction.atomic
def transferer_port(sc, user=None, data=None):
    """RG-5.20 : transfert terre-plein → port des conteneurs présents ; une commande de frais par transporteur."""
    d = _date(data)
    conteneurs = list(sc.conteneurs.select_related('voyage__transporteur').filter(statut='TERRE_PLEIN'))
    if not conteneurs:
        raise ErreurMetier('Aucun conteneur de ce sous-contrat n\'est au terre-plein.')
    port = entrepot('PORT')
    franchise = int(param('FRANCHISE_JOURS'))
    frais = {}                      # transporteur → frais de ses conteneurs
    for c in conteneurs:
        if d < c.date_terre_plein:
            raise ErreurMetier('La date d\'entrée au port précède l\'entrée au terre-plein.')
        for colis in c.equivalent.colis.all():
            _deplacer(colis, port, d, sc.numero, f'Transfert au port — conteneur {c.numero_serie}')
        mouvement(d, _article_conteneur(sc.armateur), entrepot('EXPEDITION', c.voyage.usine), -1, 0, sc.numero,
                  f'Gate In conteneur {c.numero_serie}')
        c.statut, c.date_port = 'PORT', d
        c.save()
        lignes = frais.setdefault(c.voyage.transporteur, [])
        lignes += [Frais('TRANSFERT_PORT', 1, f'Conteneur {c.numero_serie}'), Frais('FRANCHISE', 1, f'Conteneur {c.numero_serie}')]
        depassement = (d - c.date_terre_plein).days - franchise
        if depassement > 0:
            lignes.append(Frais('HORS_FRANCHISE', depassement,
                                f'Conteneur {c.numero_serie} — {depassement} jour(s) au-delà de la franchise'))
    commandes = []
    for transporteur, lignes in frais.items():
        commandes += commander_frais(transporteur, d, lignes, sous_contrat=sc, user=user)
    return f'{len(conteneurs)} conteneur(s) transféré(s) au port. {resume(commandes)}'


def _declaration(sc, type_):
    """Le DUS et la parafiscalité se génèrent une fois par déclaration complète, au compte du transitaire (M5-2)."""
    if not (sc.numero_declaration and sc.date_declaration and (sc.poids_declare or 0) > 0):
        raise ErreurMetier('Renseignez d\'abord le numéro, la date et le poids déclaré de la déclaration d\'exportation.')
    if not sc.transitaire_id:
        raise ErreurMetier('Renseignez le transitaire du sous-contrat : il reçoit le DUS et la parafiscalité.')
    nature = 'Le DUS' if type_ == 'DUS' else 'La parafiscalité'
    genere = 'généré' if type_ == 'DUS' else 'générée'
    if sc.charges.filter(type=type_).exists():
        raise ErreurMetier(f'{nature} de ce sous-contrat est déjà {genere}.')
    deja = ChargeLogistique.objects.filter(type=type_, declaration=sc.numero_declaration).select_related('sous_contrat').first()
    if deja:
        raise ErreurMetier(f'{nature} de la déclaration {sc.numero_declaration} est déjà {genere} ({deja.numero}, '
                           f'sous-contrat {deja.sous_contrat.numero if deja.sous_contrat else "—"}).')


@transaction.atomic
def generer_dus(sc, user=None, data=None):
    """DUS (M5-3) : TAUX_DUS % du prix de référence CAF du mois de la déclaration × le poids déclaré, plus la taxe de
    service douanière, les agios du trésor et la gestion du crédit d'enlèvement."""
    _declaration(sc, 'DUS')
    d = sc.date_declaration
    caf = PrixReferenceCAF.du_mois(d)
    if caf is None:
        raise ErreurMetier(f'Saisissez le prix de référence CAF de {d:%m/%Y}.')
    taux = param('TAUX_DUS')
    droits = taux / 100 * caf.prix * sc.poids_declare
    ts, agios, gestion = param('TS_DOUANE'), droits * param('TAUX_AGIOS_TRESOR') / 100, droits * param('TAUX_GESTION_CREDIT') / 100
    ch = _charge('DUS', d, sc.transitaire,
                 f'Déclaration {sc.numero_declaration} : droits {montant_affiche(droits)} ({nombre_exact(taux)} % × '
                 f'{montant_affiche(caf.prix)}/kg × {nombre_exact(sc.poids_declare)} kg) + TS douane {montant_affiche(ts)} + '
                 f'agios trésor {montant_affiche(agios)} + gestion crédit {montant_affiche(gestion)}',
                 droits + ts + agios + gestion, sc, declaration=sc.numero_declaration,
                 ecriture=f'DUS {sc.numero_declaration} : droits {montant_affiche(droits)} + TS {montant_affiche(ts)} + '
                          f'agios {montant_affiche(agios)} + gestion {montant_affiche(gestion)}')
    if ch is None:
        raise ErreurMetier('Montant nul : vérifiez les taux des paramètres généraux.')
    return f'DUS généré : réception {ch.numero} de {montant_affiche(ch.montant)} au compte de {sc.transitaire}.'


@transaction.atomic
def generer_parafiscalite(sc, user=None, data=None):
    """Parafiscalité : PARAFISCALITE_KG (dans la devise de la société) par kg déclaré à l'export, au compte du
    transitaire."""
    _declaration(sc, 'PARAFISCALITE')
    taux = param('PARAFISCALITE_KG')
    ch = _charge('PARAFISCALITE', sc.date_declaration, sc.transitaire,
                 f'{nombre_exact(sc.poids_declare)} kg déclarés × {nombre_exact(taux)} {devise_societe().symbole}',
                 sc.poids_declare * taux, sc, declaration=sc.numero_declaration)
    if ch is None:
        raise ErreurMetier('Montant nul : vérifiez les taux des paramètres généraux.')
    return f'Parafiscalité générée : réception {ch.numero} de {montant_affiche(ch.montant)} au compte de {sc.transitaire}.'


@transaction.atomic
def expedier_sous_contrat(sc, user=None, data=None):
    """Départ du navire : sortie de stock, commande des frais de transit au transitaire (RG-5.21)."""
    if sc.statut != 'VALIDE':
        raise ErreurMetier('Le sous-contrat doit être validé et non encore expédié.')
    if not sc.transitaire_id:
        raise ErreurMetier('Renseignez le transitaire du sous-contrat : il reçoit la commande des frais de transit.')
    conteneurs = list(sc.conteneurs.all())
    if not conteneurs:
        raise ErreurMetier('Aucun conteneur n\'est rattaché à ce sous-contrat.')
    a_quai = [c for c in conteneurs if c.statut != 'PORT']
    if a_quai:
        raise ErreurMetier(f'{len(a_quai)} conteneur(s) ne sont pas entrés au port. S\'ils sont laissés à quai, '
                           'scindez le sous-contrat avant de l\'expédier.')
    d = _date(data)
    a_sortir = []
    for c in conteneurs:
        a_sortir += [(colis, f'Embarquement {sc.navire or ""} — conteneur {c.numero_serie}')
                     for colis in c.equivalent.colis.select_related('article', 'of__usine')]
        c.statut = 'EMBARQUE'
        c.save()
    sortir_colis(a_sortir, d, sc.numero, f'Sortie de stock — {sc.numero}')
    frais = [Frais('TRANSIT', len(conteneurs), f'{len(conteneurs)} conteneur(s)')]
    frais += [Frais('SUPPLEMENT', 1, f.libelle, f.montant) for f in sc.frais.all() if f.montant > 0]
    commandes = commander_frais(sc.transitaire, d, frais, sous_contrat=sc, user=user)
    sc.statut, sc.date_depart_bateau = 'EXPEDIE', d
    sc.save()
    journaliser(user, sc, 'Expédition', f'Embarqué le {d:%d/%m/%Y}')
    return f'Sous-contrat {sc.numero} expédié le {d:%d/%m/%Y}. {resume(commandes)}'


@transaction.atomic
def scinder_sous_contrat(sc, user=None, data=None):
    """Conteneurs laissés à quai : ils passent sur un nouveau sous-contrat, à re-booker."""
    if sc.statut != 'VALIDE':
        raise ErreurMetier('Seul un sous-contrat validé et non expédié peut être scindé.')
    a_quai = list(sc.conteneurs.exclude(statut='PORT'))
    if not a_quai or len(a_quai) == sc.conteneurs.count():
        raise ErreurMetier('La scission suppose des conteneurs entrés au port et d\'autres laissés à quai.')
    nouveau = SousContrat.objects.get(pk=sc.pk)
    nouveau.pk = nouveau.id = None
    nouveau.numero, nouveau.booking, nouveau.date_booking, nouveau.bmc, nouveau.navire = '', '', None, '', ''
    nouveau.scinde_de, nouveau.date = sc, timezone.localdate()
    nouveau.save()
    a_deplacer = len(a_quai) * capacite_conteneur(sc.conditionnement) * param('POIDS_COLIS')
    for l in sc.lignes.order_by('-id'):
        q = min(l.quantite, a_deplacer)
        if q <= 0:
            continue
        LigneSousContrat.objects.create(sous_contrat=nouveau, contrat=l.contrat, quantite=q)
        l.quantite -= q
        a_deplacer -= q
        l.save() if l.quantite > 0 else l.delete()
    for c in a_quai:
        c.sous_contrat = nouveau
        c.save()
        EquivalentConteneur.objects.filter(conteneur=c).update(sous_contrat=nouveau)
    for doc in sc.documents.all():
        DocumentLiasse.objects.create(sous_contrat=nouveau, libelle=doc.libelle)
    journaliser(user, sc, 'Scission', f'{len(a_quai)} conteneur(s) reporté(s) sur {nouveau.numero}')
    return f'Sous-contrat {nouveau.numero} créé pour les {len(a_quai)} conteneur(s) laissés à quai : affectez-lui un nouveau booking.'


@transaction.atomic
def facturer_sous_contrat(sc, user=None, data=None):
    if sc.statut != 'EXPEDIE':
        raise ErreurMetier('La facture est établie après l\'expédition du sous-contrat.')
    if manque := sc.completer_cours():
        raise ErreurMetier(manque)
    poids = sc.poids_charge()
    prix_tonne = sc.montant() / sc.quantite() * 1000
    montant = (poids / 1000 * prix_tonne).quantize(CENT)
    d = _date(data)
    f = FactureVente(sous_contrat=sc, client=sc.client(), date=d, poids=poids, devise=sc.devise(),
                     montant_devise=montant, taux_change=sc.taux_change,
                     montant_fcfa=en_devise_societe(montant, sc.taux_change),
                     echeance=d + timedelta(days=int(param('DELAI_PAIEMENT'))))
    from core import fne
    fne.a_certifier(f)                  # facture normalisée électronique (B2F)
    f.save()
    comptabiliser('FACTURE_VENTE', d, f'Facture export {f.numero} — {f.client.nom}', f.montant_fcfa, f.client, f.numero,
                  compte_debit=f.client.compte_tiers,
                  analytique_credit={'grade': sc.grade, 'usine': sc.usine, 'quantite': poids})
    sc.statut = 'FACTURE'
    sc.save()
    return f'Facture {f.numero} établie : {montant} {f.devise}.'


@transaction.atomic
def cloturer_sous_contrat(sc, user=None, data=None):
    """RG-5.14 : clôture conditionnée à la livraison de toute la liasse documentaire."""
    if sc.statut != 'FACTURE':
        raise ErreurMetier('Le sous-contrat doit être facturé avant sa clôture.')
    manquants = list(sc.documents.filter(livre=False).values_list('libelle', flat=True))
    if manquants:
        raise ErreurMetier('Documents non encore livrés au client : ' + ', '.join(manquants) + '.')
    sc.statut = 'CLOTURE'
    sc.save()
    for c in sc.contrats():
        if c.poids_livre() >= c.poids and c.statut == 'APPROUVE':
            c.statut = 'SOLDE'
            c.save()
    journaliser(user, sc, 'Clôture documentaire')


def alertes_detention(aujourdhui=None):
    """RG-5.8 : conteneurs vides dont la franchise de détention expire sous 3 jours ou est dépassée."""
    aujourdhui = aujourdhui or timezone.localdate()
    alertes = []
    for c in Conteneur.objects.filter(statut__in=('VIDE', 'EMPOTAGE')).select_related('sous_contrat__armateur', 'voyage'):
        limite = c.date_limite_detention()
        if limite and limite - aujourdhui <= timedelta(days=3):
            alertes.append({'conteneur': c, 'limite': limite, 'jours': (limite - aujourdhui).days})
    return alertes
