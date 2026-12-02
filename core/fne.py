"""Facture normalisée électronique (FNE) : KODE transmet ses documents à la plateforme de la DGI.

Interface conforme à la « Procédure d'interfaçage des entreprises par API » de la DGI (mai 2025) :
- POST {url}/external/invoices/sign : facture de vente (invoiceType « sale ») ou bordereau d'achat de produits agricoles
  (« purchase ») ;
- POST {url}/external/invoices/{id}/refund : facture d'avoir, par article de la facture d'origine et quantité ;
- en-têtes « Content-Type » et « Accept » en application/json, authentification « Authorization: Bearer <clé API> ».
La réponse donne le numéro fiscal (reference), le lien de vérification à mettre en QR code (token), le solde de stickers
(balance_sticker, warning) et, pour une facture, ses identifiants et ceux de ses articles, gardés pour un avoir.

Le modèle de la DGI est celui de la certification préalable : un document validé dans KODE attend sa certification
(« À certifier ») et s'imprime avec la mention « non certifié » tant qu'il ne l'a pas reçue. En mode manuel, ou si la
plateforme est indisponible, le numéro obtenu sur la plateforme web de la DGI se saisit dans KODE.
"""
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from .models import ConfigurationFNE, EchangeFNE, ErreurMetier, Societe, Tiers, code_devise_societe

PAIEMENTS = {'VIREMENT': 'transfer', 'CHEQUE': 'check', 'CAISSE': 'cash', 'MOBILE': 'mobile-money'}
EN_ATTENTE = ('A_CERTIFIER', 'ECHEC')
CHAMPS = ['fne_statut', 'fne_reference', 'fne_token', 'fne_id', 'fne_items', 'fne_date', 'fne_message']


class ErreurFNE(Exception):
    """La certification n'a pas pu se faire : donnée manquante, refus de la plateforme ou plateforme injoignable."""


def config():
    return ConfigurationFNE.courante()


# ---------------------------------------------------------------- Règles de correspondance

def modele_client(tiers):
    """Modèle de facturation de la DGI : B2F à l'international, B2B avec un NCC, B2C sinon ; B2G se choisit sur la fiche."""
    if tiers.type_client_fne:
        return tiers.type_client_fne
    if tiers.etranger:
        return 'B2F'
    return 'B2B' if tiers.ncc else 'B2C'


def code_taxe(taux, position=None):
    """Code de TVA de la DGI : celui de la position fiscale, sinon selon le taux (18 % TVA, 9 % TVAB, 0 % TVAC)."""
    if position is not None and position.code_fne:
        return position.code_fne
    taux = Decimal(taux or 0)
    return 'TVA' if taux >= 18 else 'TVAB' if taux > 0 else 'TVAC'


def _nombre(v, decimales=None):
    v = Decimal(v)
    if decimales is not None:
        v = v.quantize(Decimal(1).scaleb(-decimales))
    return int(v) if v == v.to_integral_value() else float(v)


def _paiement(mode, echeance=None, d=None):
    return 'deferred' if echeance and d and echeance > d else PAIEMENTS.get(mode, 'transfer')


def _entete(tiers, type_facture, paiement, modele=None):
    """Partie commune : client (ou fournisseur pour un bordereau d'achat), établissement et point de vente."""
    c, societe = config(), Societe.courante()
    modele = modele or modele_client(tiers)
    achat = type_facture == 'purchase'
    # Un planteur n'a souvent ni courriel ni téléphone : ceux de l'entreprise les remplacent sur le bordereau d'achat.
    courriel = tiers.courriel or (societe.courriel if achat else '')
    telephone = tiers.telephone or (societe.telephone if achat else '')
    manquants = []
    if not courriel:
        manquants.append(f'le courriel de {tiers.nom}')
    if not telephone:
        manquants.append(f'le téléphone de {tiers.nom}')
    if not achat and modele == 'B2B' and not tiers.ncc:
        manquants.append(f'le NCC de {tiers.nom}')
    if not (c.etablissement.strip() and c.point_de_vente.strip()):
        manquants.append('l\'établissement et le point de vente (configuration FNE)')
    if manquants:
        raise ErreurFNE('Renseignez ' + ', '.join(manquants) + ' : la FNE les exige.')
    d = {'invoiceType': type_facture, 'paymentMethod': paiement, 'template': modele, 'isRne': False,
         'clientCompanyName': tiers.nom, 'clientPhone': telephone, 'clientEmail': courriel,
         'pointOfSale': c.point_de_vente.strip(), 'establishment': c.etablissement.strip(),
         'foreignCurrency': '', 'foreignCurrencyRate': 0, 'discount': 0}
    if not achat and modele == 'B2B':
        d['clientNcc'] = tiers.ncc
    return d


# ---------------------------------------------------------------- Charges utiles

def _facture_client(f):
    position = f.client.position()
    lignes = list(f.lignes.select_related('colis', 'compte').order_by('id'))
    d = _entete(f.client, 'sale', _paiement(f.client.mode_reglement, f.echeance, f.date))
    d['items'] = [{'taxes': [code_taxe(f.taux_tva, position)],
                   'reference': l.colis.numero_serie if l.colis_id else (l.compte.numero if l.compte_id else ''),
                   'description': l.libelle, 'quantity': _nombre(l.quantite), 'amount': _nombre(l.prix_unitaire),
                   'discount': 0, 'measurementUnit': 'kg' if l.colis_id else ''} for l in lignes]
    return d, [str(l.pk) for l in lignes]


def _facture_vente(f):
    sc, c = f.sous_contrat, config()
    en_devise = c.montants_devise and f.devise != 'XOF'
    prix = (f.montant_devise if en_devise else f.montant_fcfa) / f.poids
    d = _entete(f.client, 'sale', _paiement(f.client.mode_reglement, f.echeance, f.date),
                modele=f.client.type_client_fne or 'B2F')
    if f.devise != 'XOF':
        d['foreignCurrency'], d['foreignCurrencyRate'] = f.devise, _nombre(f.taux_change)
    d['items'] = [{'taxes': [code_taxe(0, f.client.position())], 'reference': sc.grade.code,
                   'description': f'Caoutchouc naturel {sc.grade.code} — {sc.get_conditionnement_display()} — '
                                  f'sous-contrat {sc.numero}',
                   'quantity': _nombre(f.poids), 'amount': _nombre(prix, 4), 'discount': 0, 'measurementUnit': 'kg'}]
    return d, ['vente']


def _decompte(f):
    """Bordereau d'achat de produits agricoles : les livraisons au prix payé et les primes ; les avances récupérées et
    les retenues règlent d'autres dettes et ne changent pas le prix d'achat."""
    commandes = list(f.commandes.select_related('ticket').order_by('date', 'id'))
    primes = list(f.primes.select_related('type').order_by('id'))
    d = _entete(f.tiers, 'purchase', PAIEMENTS.get(f.tiers.mode_reglement, 'cash'))
    d['items'] = [{'reference': c.ticket.numero, 'description': f'Fond de tasse (caoutchouc naturel) — ticket '
                                                                f'{c.ticket.numero} du {c.date:%d/%m/%Y}',
                   'quantity': _nombre(c.poids), 'amount': _nombre(c.prix_unitaire), 'discount': 0,
                   'measurementUnit': 'kg'} for c in commandes]
    d['items'] += [{'reference': p.type.code, 'description': f'{p.type} — {p.mois:%m/%Y}',
                    'quantity': 1, 'amount': _nombre(p.montant), 'discount': 0, 'measurementUnit': ''} for p in primes]
    return d, [f'commande-{c.pk}' for c in commandes] + [f'prime-{p.pk}' for p in primes]


def _avoir(a):
    """Facture d'avoir : les articles de la facture d'origine certifiée et les quantités reprises."""
    origine = a.facture_origine()
    if not origine.certifiee() or not origine.fne_id:
        raise ErreurFNE('La facture d\'origine n\'a pas été certifiée par la plateforme : certifiez l\'avoir sur la '
                        'plateforme de la DGI et saisissez son numéro.')
    articles = []
    for cle, quantite in a.quantites_fne():
        identifiant = origine.fne_items.get(cle)
        if not identifiant:
            raise ErreurFNE('Un article de la facture d\'origine est inconnu de la plateforme : saisissez le numéro.')
        articles.append({'id': identifiant, 'quantity': _nombre(quantite)})
    return {'items': articles}, [], f'/external/invoices/{origine.fne_id}/refund'


def charge_utile(doc):
    """(requête, clés des articles, chemin) du document, selon sa nature."""
    nature = doc._meta.label_lower
    if nature == 'compta.avoir':
        return _avoir(doc)
    fabrique = {'compta.factureclient': _facture_client, 'ventes.facturevente': _facture_vente,
                'planteurs.factureachatfdt': _decompte}[nature]
    charge, cles = fabrique(doc)
    return charge, cles, '/external/invoices/sign'


# ---------------------------------------------------------------- Appel de la plateforme

def _ouvrir(requete, delai):
    """Les adresses locales (simulateur) ne passent jamais par un mandataire réseau."""
    hote = urllib.parse.urlsplit(requete.full_url).hostname or ''
    try:
        locale = hote == 'localhost' or ipaddress.ip_address(hote).is_loopback
    except ValueError:
        locale = False
    ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({})) if locale else urllib.request.build_opener()
    return ouvreur.open(requete, timeout=delai)


def appeler(doc, chemin, charge, user=None):
    """Envoie la requête, journalise l'échange et rend la réponse décodée ; lève ErreurFNE sinon."""
    cle = getattr(settings, 'KODE_FNE_API_KEY', '')
    if not cle:
        raise ErreurFNE('Clé API FNE absente : définissez la variable d\'environnement KODE_FNE_API_KEY sur le serveur '
                        '(clé affichée dans votre espace FNE, onglet Paramétrage).')
    c = config()
    url = c.url() + chemin
    echange = EchangeFNE.objects.create(document=f'{doc._meta.verbose_name} {getattr(doc, "numero", doc.pk)}'[:150],
                                        objet_type=doc._meta.label_lower, objet_id=str(doc.pk),
                                        operation='REFUND' if chemin.endswith('/refund') else 'SIGN', url=url[:300],
                                        requete=charge, utilisateur=user if getattr(user, 'pk', None) else None)
    requete = urllib.request.Request(url, data=json.dumps(charge).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'Accept': 'application/json', 'Authorization': f'Bearer {cle}'})
    try:
        with _ouvrir(requete, c.delai) as r:
            statut, texte = r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        statut, texte = e.code, e.read().decode('utf-8', 'replace')
    except (urllib.error.URLError, OSError, ValueError) as e:
        echange.reponse = str(getattr(e, 'reason', e))[:2000]
        echange.save(update_fields=['reponse'])
        raise ErreurFNE(f'Plateforme FNE injoignable ({echange.reponse}) : le document reste à certifier.')
    echange.statut_http, echange.reponse = statut, texte[:20000]
    try:
        donnees = json.loads(texte)
    except ValueError:
        donnees = None
    if statut not in (200, 201) or not isinstance(donnees, dict) or not donnees.get('reference'):
        echange.save(update_fields=['statut_http', 'reponse'])
        message = donnees.get('message') if isinstance(donnees, dict) and donnees.get('message') else texte[:300]
        raise ErreurFNE(f'Refus de la plateforme FNE ({statut}) : {message}')
    echange.succes = True
    echange.save(update_fields=['statut_http', 'reponse', 'succes'])
    return donnees


def _enregistrer(doc, donnees, cles):
    facture = donnees.get('invoice') if isinstance(donnees.get('invoice'), dict) else {}
    articles = facture.get('items') or []
    doc.fne_statut, doc.fne_reference = 'CERTIFIEE', str(donnees['reference'])[:40]
    doc.fne_token, doc.fne_id = str(donnees.get('token') or '')[:300], str(facture.get('id') or '')[:60]
    doc.fne_items = {cle: a.get('id') for cle, a in zip(cles, articles)} if len(articles) == len(cles) else {}
    doc.fne_date = timezone.now()
    alerte = donnees.get('warning') not in (None, False, 'false', '', 0)
    doc.fne_message = 'Alerte de la plateforme : stock de stickers bas.' if alerte else ''
    doc.save(update_fields=CHAMPS)
    if donnees.get('balance_sticker') is not None:
        c = config()
        c.solde_stickers, c.alerte_stickers, c.solde_le = int(donnees['balance_sticker']), alerte, timezone.now()
        c.save(update_fields=['solde_stickers', 'alerte_stickers', 'solde_le'])


# ---------------------------------------------------------------- Cycle de certification

def a_certifier(doc):
    """À la validation d'un document : il attend sa certification, sauf si la FNE est désactivée."""
    if config().active() and not doc.certifiee():
        doc.fne_statut = 'A_CERTIFIER'


def hors_xof():
    """Le motif du refus de toute transmission quand la comptabilité n'est pas tenue en XOF, sinon None : la plateforme
    de la DGI ne certifie que des montants en francs CFA, et le document se certifie alors à la main."""
    devise = code_devise_societe()
    if devise != 'XOF':
        return (f'La plateforme FNE de la DGI ne certifie que des montants en XOF ; la comptabilité est tenue en {devise}. '
                'Certifiez ce document sur la plateforme, puis saisissez son numéro.')


def transmettre(doc, user=None):
    """Tente la certification ; ne lève pas : rend (réussi, message). Le document garde l'échec et son motif."""
    try:
        if hors_xof():
            raise ErreurFNE(hors_xof())
        charge, cles, chemin = charge_utile(doc)
        donnees = appeler(doc, chemin, charge, user)
    except ErreurFNE as e:
        doc.fne_statut, doc.fne_message = 'ECHEC', str(e)
        doc.save(update_fields=['fne_statut', 'fne_message'])
        return False, str(e)
    _enregistrer(doc, donnees, cles)
    return True, f'Certifié par la FNE : n° {doc.fne_reference}.'


def certifier(doc, user=None, data=None):
    """Action « Transmettre à la FNE » d'une fiche."""
    c = config()
    if doc.certifiee():
        raise ErreurMetier('Ce document est déjà certifié.')
    if doc.fne_statut not in EN_ATTENTE:
        raise ErreurMetier('Seul un document validé attend sa certification.')
    if not c.automatique():
        raise ErreurMetier('La transmission automatique n\'est pas activée : certifiez le document sur la plateforme de la '
                           'DGI puis saisissez son numéro.')
    reussi, message = transmettre(doc, user)
    if not reussi:
        raise ErreurMetier(message)
    return message


def saisir(doc, user=None, data=None):
    """Action « Saisir la certification FNE » : numéro et lien obtenus sur la plateforme web de la DGI."""
    data = data or {}
    reference, lien = (data.get('reference') or '').strip(), (data.get('token') or '').strip()
    if doc.certifiee():
        raise ErreurMetier('Ce document est déjà certifié.')
    if doc.fne_statut not in EN_ATTENTE:
        raise ErreurMetier('Seul un document validé attend sa certification.')
    if not reference:
        raise ErreurMetier('Indiquez le numéro de la facture normalisée.')
    if lien and not lien.lower().startswith(('http://', 'https://')):
        raise ErreurMetier('Le lien de vérification est une adresse web (https://…), celle du QR code de la plateforme.')
    doc.fne_statut, doc.fne_reference, doc.fne_token = 'MANUELLE', reference[:40], lien[:300]
    doc.fne_date, doc.fne_message = timezone.now(), ''
    doc.save(update_fields=CHAMPS)
    from .models import journaliser
    journaliser(user, doc, 'Certification FNE saisie', reference)
    return f'Numéro de facture normalisée enregistré : {reference}.'


def visible_certifier(doc):
    return doc.fne_statut in EN_ATTENTE and config().automatique() and not hors_xof()


def visible_saisir(doc):
    return doc.fne_statut in EN_ATTENTE


def documents_en_attente():
    """Documents validés qui attendent leur certification, tous genres confondus."""
    from compta.models import FactureClient
    from planteurs.models import FactureAchatFDT
    from ventes.models import FactureVente
    modeles = [FactureClient, FactureVente, FactureAchatFDT]
    try:
        from compta.models import Avoir
        modeles.insert(1, Avoir)
    except ImportError:
        pass
    docs = []
    for m in modeles:
        docs += list(m.objects.filter(fne_statut__in=EN_ATTENTE).order_by('id'))
    return docs


def retransmettre(user=None):
    """Transmet tout ce qui attend ; s'arrête à la première panne de la plateforme. Rend (certifiés, en échec)."""
    if not config().automatique():
        return 0, 0
    certifies = echecs = 0
    for doc in documents_en_attente():
        reussi, message = transmettre(doc, user)
        if reussi:
            certifies += 1
        else:
            echecs += 1
            if 'injoignable' in message:
                break
    return certifies, echecs


# ---------------------------------------------------------------- Écrans

SECTION = ('Facture normalisée électronique (FNE)', ['fne_statut', 'fne_reference', 'fne_date', 'fne_message'])


def actions(roles):
    """Les deux actions des fiches certifiables : transmettre à la plateforme, ou saisir le numéro obtenu sur celle-ci."""
    from .crud import Action
    return [Action('certifier', 'Transmettre à la FNE', certifier, visible_certifier, style='primaire', roles=roles),
            Action('saisir-fne', 'Saisir la certification FNE', saisir, visible_saisir, roles=roles,
                   champs=[('reference', 'Numéro de la facture normalisée', 'text', True),
                           ('token', 'Lien de vérification (QR code)', 'text', False)])]


def apres_validation(request, doc):
    """Juste après la validation depuis la fiche : transmission immédiate si elle est automatique."""
    from django.contrib import messages
    if doc is None or doc.fne_statut not in EN_ATTENTE or not config().automatique():
        return
    reussi, message = transmettre(doc, request.user)
    (messages.success if reussi else messages.warning)(request, message)
