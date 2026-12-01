"""Simulateur de la plateforme FNE de la DGI, pour les essais : il ne certifie rien.

Il répond comme l'API décrite dans la « Procédure d'interfaçage des entreprises par API » (mai 2025) :
- POST /ws/external/invoices/sign : facture de vente ou bordereau d'achat ; réponse 200 avec ncc, reference, token
  (lien de vérification), warning, balance_sticker et invoice (identifiants de la facture et de ses articles) ;
- POST /ws/external/invoices/{id}/refund : avoir par article et quantité ; réponse 201 ;
- 401 « Invalid API Key » sans la bonne clé, 400 « bad_request » pour une donnée invalide.
Il sert aux tests automatiques et à la démonstration (commande « simuler_fne »).
"""
import json
import re
import threading
import uuid
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAIEMENTS = {'cash', 'card', 'check', 'mobile-money', 'transfer', 'deferred'}
MODELES = {'B2B', 'B2C', 'B2G', 'B2F'}
TAXES = {'TVA': 18, 'TVAB': 9, 'TVAC': 0, 'TVAD': 0}
DEVISES = {'XOF', 'USD', 'EUR', 'JPY', 'CAD', 'GBP', 'AUD', 'CNH', 'CHF', 'HKD', 'NZD'}


class SimulateurFNE:
    def __init__(self, cle='cle-de-test', ncc='9606123E', solde=200, seuil=10, hote='127.0.0.1', port=0):
        self.cle, self.ncc, self.solde, self.seuil, self.solde_initial = cle, ncc, solde, seuil, solde
        self.hote, self.port = hote, port
        self.serveur = self.fil = None
        self.reinitialiser()
        self.factures, self.sequence, self.avoirs = {}, 0, 0

    # -------------------------------------------------------------- cycle de vie

    def demarrer(self):
        simulateur = self

        class Gestionnaire(BaseHTTPRequestHandler):
            def do_POST(self):
                longueur = int(self.headers.get('Content-Length') or 0)
                brut = self.rfile.read(longueur) if longueur else b''
                statut, reponse = simulateur.repondre(self.path, dict(self.headers.items()), brut)
                corps = reponse.encode() if isinstance(reponse, str) else json.dumps(reponse).encode()
                self.send_response(statut)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def log_message(self, *args):          # silencieux
                pass

        self.serveur = ThreadingHTTPServer((self.hote, self.port), Gestionnaire)
        self.port = self.serveur.server_address[1]
        self.racine = f'http://{self.hote}:{self.port}'
        self.url = self.racine + '/ws'
        self.fil = threading.Thread(target=self.serveur.serve_forever, daemon=True)
        self.fil.start()
        return self

    def arreter(self):
        if self.serveur:
            self.serveur.shutdown()
            self.serveur.server_close()

    def reinitialiser(self):
        self.requetes, self.refus, self.reponse_forcee = [], None, None
        self.solde = getattr(self, 'solde_initial', self.solde)

    # -------------------------------------------------------------- réponses

    @staticmethod
    def _erreur(message, statut=400, code='bad_request'):
        return statut, {'message': message, 'error': code, 'statusCode': statut}

    def repondre(self, chemin, entetes, brut):
        try:
            corps = json.loads(brut or b'null')
        except ValueError:
            corps = None
        self.requetes.append((chemin, entetes, corps))
        if entetes.get('Authorization') != f'Bearer {self.cle}':
            return self._erreur('Invalid API Key', 401, 'unauthorized_exception')
        if self.reponse_forcee:                  # (statut, texte brut) : une seule fois
            reponse, self.reponse_forcee = self.reponse_forcee, None
            return reponse
        if not isinstance(corps, dict):
            return self._erreur('Request body is required')
        if self.refus:
            message, self.refus = self.refus, None
            return self._erreur(message)
        if chemin == '/ws/external/invoices/sign':
            return self.certifier(corps)
        trouve = re.fullmatch(r'/ws/external/invoices/([^/]+)/refund', chemin)
        if trouve:
            return self.avoir(trouve.group(1), corps)
        return self._erreur('Not Found', 404, 'not_found')

    def certifier(self, d):
        if d.get('invoiceType') not in ('sale', 'purchase'):
            return self._erreur('Invoice type is not valid')
        if d.get('paymentMethod') not in PAIEMENTS:
            return self._erreur('Payment method is not valid')
        if d.get('template') not in MODELES:
            return self._erreur('Template is not valid')
        if d['invoiceType'] == 'sale' and d['template'] == 'B2B' and not d.get('clientNcc'):
            return self._erreur('Client NCC is required for B2B')
        for champ in ('clientCompanyName', 'clientPhone', 'clientEmail'):
            if not d.get(champ):
                return self._erreur(f'{champ} is required')
        if not d.get('pointOfSale'):
            return self._erreur('Point of sale is not valid')
        if not d.get('establishment'):
            return self._erreur('Establishment is not valid')
        if d.get('foreignCurrency'):
            if d['foreignCurrency'] not in DEVISES:
                return self._erreur('Foreign currency is not valid')
            if not d.get('foreignCurrencyRate') or d['foreignCurrencyRate'] <= 0:
                return self._erreur('Foreign currency rate is required')
        articles = d.get('items')
        if not articles:
            return self._erreur('Items are required')
        for a in articles:
            if not a.get('description') or not isinstance(a.get('quantity'), (int, float)) or a['quantity'] <= 0:
                return self._erreur('Item description and quantity are required')
            if not isinstance(a.get('amount'), (int, float)) or a['amount'] < 0:
                return self._erreur('Item amount is not valid')
            if d['invoiceType'] == 'sale' and (not a.get('taxes') or any(x not in TAXES for x in a['taxes'])):
                return self._erreur('Tax is not valid')
        self.sequence += 1
        self.solde -= 1
        identifiant, jeton = str(uuid.uuid4()), str(uuid.uuid4())
        items = [dict(a, id=str(uuid.uuid4())) for a in articles]
        self.factures[identifiant] = {i['id']: i['quantity'] for i in items}
        reference = f'{self.ncc}{date.today():%y}{self.sequence:09d}'          # 9606123E25000000019
        return 200, {'ncc': self.ncc, 'reference': reference, 'token': f'{self.racine}/fr/verification/{jeton}',
                     'warning': self.solde <= self.seuil, 'balance_sticker': self.solde,
                     'invoice': {'id': identifiant, 'parentId': None, 'parentReference': None, 'token': jeton,
                                 'reference': reference, 'type': 'invoice', 'subtype': 'normal',
                                 'template': d['template'], 'items': items}}

    def avoir(self, identifiant, d):
        facture = self.factures.get(identifiant)
        if facture is None:
            return self._erreur('Invoice not found')
        articles = d.get('items')
        if not articles:
            return self._erreur('Items are required')
        for a in articles:
            if a.get('id') not in facture:
                return self._erreur('Item not found')
            if not isinstance(a.get('quantity'), (int, float)) or not 0 < a['quantity'] <= facture[a['id']] + 1e-9:
                return self._erreur('Quantity is not valid')
        for a in articles:
            facture[a['id']] -= a['quantity']
        self.avoirs += 1
        self.solde -= 1
        jeton = str(uuid.uuid4())
        return 201, {'ncc': self.ncc, 'reference': f'A{self.ncc}{date.today():%y}{self.avoirs:08d}',     # A9606123E2500000006
                     'token': f'{self.racine}/fr/verification/{jeton}', 'warning': self.solde <= self.seuil,
                     'balance_sticker': self.solde}
