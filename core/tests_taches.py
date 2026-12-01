"""Tâches et alertes de l'accueil : chacun ne voit que ce que son rôle lui permet de traiter.

Corrige la limite « les tâches des modules 1, 4 et 5 s'affichent pour tous les profils » : chaque tâche est montrée aux
rôles qui peuvent agir sur ce qu'elle signale (ceux de l'action ou de l'écran qui la résout).
"""
from datetime import date

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase

from core import taches as t
from core.ecrans import ACHATS, ADMIN, BORNE, CDG, COLLECTE, COMPTA, DG, LABO, LOG, MAG, MAGASIN, PARC, PROD
from compta.models import FactureClient
from core.models import Tiers
from planteurs.models import Avance, TypeAvance

# Tâches des modules 1, 4 et 5, autrefois montrées à tous.
TICKETS = 'Tickets de pesée à contrôler ou valider'
A_FACTURER_FDT = 'Tickets validés à réceptionner et facturer'
AVANCES = 'Avances en attente d\'approbation'
DECOMPTES = 'Décomptes à payer'
CONTROLES = 'Contrôles panier à saisir (laboratoire)'
SPECIFICATION = 'Colis en attente de spécification'
QUARANTAINE = 'Colis en quarantaine'
LIBERATION = 'Équivalents conteneur en contrôle à libération'
CONTRATS = 'Contrats en attente d\'approbation'
SOUS_CONTRATS = 'Sous-contrats en attente de validation'
ANCIENNES = {TICKETS, A_FACTURER_FDT, AVANCES, DECOMPTES, CONTROLES, SPECIFICATION, QUARANTAINE, LIBERATION, CONTRATS,
             SOUS_CONTRATS}
# Tâches ajoutées aux modules qui n'en avaient pas.
EXPORT_A_FACTURER = 'Sous-contrats expédiés à facturer'
DA = 'Demandes d\'achat à approuver'
COMMANDES = 'Commandes d\'achat à valider'
RECEPTIONS = 'Réceptions à valider'
BLOQUEES = 'Factures fournisseurs bloquées par un écart'
REGLEMENTS = 'Règlements à valider'
FACTURES_CLIENTS = 'Factures clients à valider'
RELEVES = 'Lignes de relevé bancaire en suspens'
CODIR = 'Budgets à valider en comité de direction'
CONSEIL = 'Budgets à valider par le conseil d\'administration'
CAPEX = 'Bons CAPEX à approuver'
IMMOS = 'Immobilisations à mettre en service'


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class TachesParRole(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def libelles(self, *roles):
        return {libelle for libelle, _n, _url in t.taches(utilisateur('-'.join(roles) or 'sans-role', *roles))}

    def verifier(self, vus, presents, absents):
        for libelle in presents:
            self.assertIn(libelle, vus)
        for libelle in absents:
            self.assertNotIn(libelle, vus)

    def test_la_collecte_traite_ses_tickets_sans_voir_les_decisions_des_autres(self):
        self.verifier(self.libelles(COLLECTE), [TICKETS, A_FACTURER_FDT], ANCIENNES - {TICKETS, A_FACTURER_FDT})

    def test_la_comptabilite_approuve_les_avances_et_paie_les_decomptes(self):
        self.verifier(self.libelles(COMPTA),
                      [AVANCES, DECOMPTES, A_FACTURER_FDT, EXPORT_A_FACTURER, REGLEMENTS, FACTURES_CLIENTS, RELEVES, IMMOS],
                      [TICKETS, CONTROLES, SPECIFICATION, QUARANTAINE, LIBERATION, CONTRATS, SOUS_CONTRATS, COMMANDES,
                       BLOQUEES, CODIR, CAPEX])

    def test_la_direction_tranche_les_approbations(self):
        self.verifier(self.libelles(DG),
                      [AVANCES, CONTRATS, SOUS_CONTRATS, DA, COMMANDES, BLOQUEES, CODIR, CONSEIL, CAPEX],
                      [TICKETS, A_FACTURER_FDT, DECOMPTES, CONTROLES, SPECIFICATION, QUARANTAINE, LIBERATION, REGLEMENTS,
                       RECEPTIONS, EXPORT_A_FACTURER])

    def test_le_laboratoire_qualifie_et_libere(self):
        self.verifier(self.libelles(LABO), [CONTROLES, SPECIFICATION, QUARANTAINE, LIBERATION],
                      ANCIENNES - {CONTROLES, SPECIFICATION, QUARANTAINE, LIBERATION})

    def test_la_production_suit_ses_colis_en_quarantaine(self):
        self.verifier(self.libelles(PROD), [QUARANTAINE], ANCIENNES - {QUARANTAINE})

    def test_achats_et_magasin(self):
        self.verifier(self.libelles(ACHATS), [DA, RECEPTIONS], [COMMANDES, BLOQUEES, REGLEMENTS] + sorted(ANCIENNES))
        self.verifier(self.libelles(MAGASIN), [RECEPTIONS], [DA, COMMANDES] + sorted(ANCIENNES))

    def test_le_controle_de_gestion_prepare_sans_valider(self):
        self.verifier(self.libelles(CDG), [], [CODIR, CONSEIL, CAPEX] + sorted(ANCIENNES))

    def test_logistique_parc_et_borne_ne_voient_aucune_tache_des_autres_modules(self):
        for role in (LOG, MAG, PARC, BORNE):
            self.verifier(self.libelles(role), [], sorted(ANCIENNES) + [DA, COMMANDES, BLOQUEES, REGLEMENTS, CODIR, CAPEX])

    def test_l_administrateur_garde_ses_validations(self):
        self.verifier(self.libelles(ADMIN), [TICKETS, DECOMPTES, CONTROLES, SPECIFICATION, LIBERATION, SOUS_CONTRATS,
                                             COMMANDES, BLOQUEES, REGLEMENTS, CODIR, CAPEX], [])

    def test_le_super_utilisateur_voit_tout(self):
        racine = User.objects.create_superuser('racine', password='x')
        vus = {libelle for libelle, _n, _url in t.taches(racine)}
        self.verifier(vus, sorted(ANCIENNES) + [EXPORT_A_FACTURER, DA, COMMANDES, RECEPTIONS, BLOQUEES, REGLEMENTS,
                                                FACTURES_CLIENTS, RELEVES, CODIR, CONSEIL, CAPEX, IMMOS], [])

    def test_chaque_tache_pointe_vers_une_adresse(self):
        racine = User.objects.create_superuser('racine', password='x')
        for libelle, n, url in t.taches(racine):
            self.assertTrue(url.startswith('/'), libelle)
            self.assertGreaterEqual(n, 0, libelle)


class AccueilParRole(TestCase):
    """La page d'accueil n'affiche plus que les tâches et les alertes du rôle de l'utilisateur."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        planteur = Tiers.objects.create(type='PLANTEUR', nom='Planteur Koffi', rib='CI001')
        type_avance = TypeAvance.objects.create(code='P', libelle='Préfinancement', nature='NUMERAIRE', taux=30)
        avance = Avance.objects.create(tiers=planteur, type=type_avance, date=date(2026, 3, 2), montant=50000)
        Avance.objects.filter(pk=avance.pk).update(statut='SOUMISE')

    def accueil(self, *roles):
        self.client.force_login(utilisateur('-'.join(roles), *roles))
        return self.client.get('/')

    def test_l_avance_soumise_n_apparait_qu_a_ceux_qui_l_approuvent(self):
        self.assertNotContains(self.accueil(COLLECTE), 'Avances en attente')
        self.assertContains(self.accueil(COMPTA), 'Avances en attente')

    def test_les_alertes_de_gestion_sont_reservees_aux_responsables(self):
        # Sur une base neuve, la trésorerie prévisionnelle est sous son seuil : l'alerte existe.
        self.assertContains(self.accueil(DG), 'Alertes de gestion')
        self.assertContains(self.accueil(CDG), 'Alertes de gestion')
        self.assertNotContains(self.accueil(COLLECTE), 'Alertes de gestion')

    def test_la_detention_des_conteneurs_est_reservee_a_la_logistique_et_a_la_direction(self):
        self.assertNotContains(self.accueil(PARC), 'Détention des conteneurs vides')
        self.assertNotContains(self.accueil(COMPTA), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(LOG), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(MAG), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(DG), 'Détention des conteneurs vides')


class ComptesDesTaches(TestCase):
    """Chaque tâche compte exactement ce qu'elle annonce : un document de la démonstration entre dans son critère, puis
    en sort, et le nombre affiché suit."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.racine = User.objects.create_superuser('racine', password='x')

    def compte(self, libelle):
        return {l: n for l, n, _u in t.taches(self.racine)}[libelle]

    def basculer(self, libelle, objet, dedans, dehors):
        """`dedans` (resp. `dehors`) : les valeurs qui font entrer (resp. sortir) le document du critère de la tâche."""
        type(objet).objects.filter(pk=objet.pk).update(**dehors)
        sans = self.compte(libelle)
        type(objet).objects.filter(pk=objet.pk).update(**dedans)
        self.assertEqual(self.compte(libelle), sans + 1, f'{libelle} : {dedans} / {dehors}')

    def test_planteurs(self):
        from planteurs.models import FactureAchatFDT, TicketPesee
        ticket = TicketPesee.objects.first()
        self.basculer(TICKETS, ticket, {'statut': 'IMPORTE'}, {'statut': 'FACTURE'})
        self.basculer(TICKETS, ticket, {'statut': 'CONTROLE'}, {'statut': 'VALIDE'})
        self.basculer(A_FACTURER_FDT, ticket, {'statut': 'VALIDE'}, {'statut': 'RECEPTIONNE'})
        self.basculer(AVANCES, Avance.objects.first(), {'statut': 'SOUMISE'}, {'statut': 'APPROUVEE'})
        self.basculer(DECOMPTES, FactureAchatFDT.objects.first(), {'statut': 'VALIDEE'}, {'statut': 'PAYEE'})

    def test_achats(self):
        from achats.models import CommandeAchat, DemandeAchat, Reception
        self.basculer(DA, DemandeAchat.objects.first(), {'statut': 'SOUMISE'}, {'statut': 'APPROUVEE'})
        self.basculer(COMMANDES, CommandeAchat.objects.first(), {'statut': 'SOUMISE'}, {'statut': 'VALIDEE'})
        r = Reception.objects.first()
        self.basculer(RECEPTIONS, r, {'statut': 'A_RECEVOIR', 'type': 'ENTREPOT'}, {'statut': 'VALIDEE', 'type': 'ENTREPOT'})
        # Un bon de réception de travaux se valide à la clôture de l'ordre de travail, pas au magasin.
        self.basculer(RECEPTIONS, r, {'statut': 'A_RECEVOIR', 'type': 'ENTREPOT'}, {'statut': 'A_RECEVOIR', 'type': 'TRAVAUX'})

    def test_immobilisations(self):
        from immobilisations.models import EcheanceAmortissement, Immobilisation, SortieImmobilisation
        self.basculer(IMMOS, Immobilisation.objects.first(), {'statut': 'BROUILLON'}, {'statut': 'EN_SERVICE'})
        self.basculer('Sorties d\'immobilisations à valider', SortieImmobilisation.objects.first(), {'statut': 'BROUILLON'},
                      {'statut': 'VALIDEE'})
        # Une dotation d'un mois sans autre retard : elle ne compte que si le bien est en service.
        echeance = EcheanceAmortissement.objects.first()
        EcheanceAmortissement.objects.filter(pk=echeance.pk).update(statut='PREVUE', date=date(2001, 1, 31))
        retard = 'Mois écoulés dont les dotations aux amortissements restent à comptabiliser'
        self.basculer(retard, echeance.immobilisation, {'statut': 'EN_SERVICE'}, {'statut': 'CEDEE'})
        self.basculer(retard, echeance, {'statut': 'PREVUE'}, {'statut': 'COMPTABILISEE'})

    def test_production(self):
        from production.models import Colis, ControlePanier
        self.basculer(CONTROLES, ControlePanier.objects.first(), {'statut': 'DEMANDE'}, {'statut': 'SAISI'})
        colis = Colis.objects.first()
        self.basculer(SPECIFICATION, colis, {'specifie': False}, {'specifie': True})
        self.basculer(QUARANTAINE, colis, {'quarantaine': True, 'expedie': False}, {'quarantaine': False, 'expedie': False})
        self.basculer(QUARANTAINE, colis, {'quarantaine': True, 'expedie': False}, {'quarantaine': True, 'expedie': True})

    def test_ventes(self):
        from ventes.models import ContratVente, EquivalentConteneur, SousContrat
        self.basculer(LIBERATION, EquivalentConteneur.objects.first(), {'statut': 'CONTROLE'}, {'statut': 'LIBERE'})
        self.basculer(CONTRATS, ContratVente.objects.first(), {'statut': 'SOUMIS'}, {'statut': 'APPROUVE'})
        sc = SousContrat.objects.first()
        self.basculer(SOUS_CONTRATS, sc, {'statut': 'SOUMIS'}, {'statut': 'VALIDE'})
        self.basculer(EXPORT_A_FACTURER, sc, {'statut': 'EXPEDIE'}, {'statut': 'FACTURE'})

    def test_comptabilite(self):
        from compta.models import FactureFournisseur, LigneReleve, Reglement, ReleveBancaire
        from core.models import CompteTresorerie, MouvementTresorerie
        # Les factures bloquées de la maintenance et du parc ont leur propre circuit : la direction ne les voit pas.
        self.assertEqual(FactureFournisseur.objects.filter(statut='EN_CONTROLE').count(), 2)
        self.assertEqual(self.compte(BLOQUEES), 0)
        autre = FactureFournisseur.objects.exclude(statut='EN_CONTROLE').first()
        self.basculer(BLOQUEES, autre, {'statut': 'EN_CONTROLE'}, {'statut': 'VALIDEE'})
        self.basculer(FACTURES_CLIENTS, FactureClient.objects.first(), {'statut': 'BROUILLON'}, {'statut': 'VALIDEE'})
        reglement = Reglement.objects.create(facture_client=FactureClient.objects.filter(statut='VALIDEE').first(),
                                             date=date(2026, 3, 2), compte_tresorerie=CompteTresorerie.objects.first(),
                                             montant=1000)
        self.basculer(REGLEMENTS, reglement, {'statut': 'BROUILLON'}, {'statut': 'VALIDE'})
        releve = ReleveBancaire.objects.create(compte_tresorerie=CompteTresorerie.objects.first(), fichier='essai.csv')
        ligne = LigneReleve.objects.create(releve=releve, date=date(2026, 3, 2), libelle='Virement', montant=1000)
        self.basculer(RELEVES, ligne, {'mouvement': None}, {'mouvement': MouvementTresorerie.objects.first()})

    def test_l_accueil_marque_lus_les_resultats_du_laboratoire_et_compte_le_reste_a_livrer(self):
        from production.models import ControlePanier
        from ventes.models import ContratVente
        lu = ControlePanier.objects.order_by('pk').first()
        ControlePanier.objects.filter(pk=lu.pk).update(statut='SAISI', vu_production=False)
        autre = ControlePanier.objects.create(panier=lu.panier, date=lu.date)            # demandé, sans résultat
        self.client.force_login(utilisateur('koffi', PROD))
        self.assertContains(self.client.get('/'), 'Résultats laboratoire disponibles')
        self.client.post('/')
        lu.refresh_from_db(), autre.refresh_from_db()
        self.assertEqual((lu.vu_production, autre.vu_production), (True, False))
        page = self.client.get('/')
        self.assertNotContains(page, 'Résultats laboratoire disponibles')
        contrat = ContratVente.objects.filter(statut='APPROUVE').first()
        avant = page.context['reste_a_livrer']
        ContratVente.objects.filter(pk=contrat.pk).update(statut='SOLDE')
        self.assertEqual(self.client.get('/').context['reste_a_livrer'], avant - contrat.reste_a_livrer())
        avance = Avance.objects.first()
        Avance.objects.filter(pk=avance.pk).update(statut='SOLDEE')
        sans = self.client.get('/').context['encours_avances']
        Avance.objects.filter(pk=avance.pk).update(statut='APPROUVEE')
        self.assertEqual(self.client.get('/').context['encours_avances'], sans + Avance.objects.get(pk=avance.pk).solde())
        from production.models import Colis, OFProduction
        colis, of = Colis.objects.filter(expedie=False).first(), OFProduction.objects.first()
        en_stock = lambda: {a['article__code']: a['n'] for a in self.client.get('/').context['par_article']}  # noqa: E731
        avant = en_stock()
        Colis.objects.filter(pk=colis.pk).update(expedie=True)
        self.assertEqual(en_stock().get(colis.article.code, 0), avant[colis.article.code] - 1)
        OFProduction.objects.filter(pk=of.pk).update(statut='CLOTURE')
        sans = self.client.get('/').context['of_en_cours']
        OFProduction.objects.filter(pk=of.pk).update(statut='LANCE')
        self.assertEqual(self.client.get('/').context['of_en_cours'], sans + 1)

    def test_la_logistique_voit_les_conteneurs_en_detention(self):
        from datetime import timedelta
        from django.utils import timezone
        from ventes.models import Conteneur
        conteneur = Conteneur.objects.filter(sous_contrat__armateur__isnull=False).first()
        Conteneur.objects.filter(pk=conteneur.pk).update(statut='VIDE', numero_serie='MSKU7654321',
                                                         date_prise=timezone.localdate() - timedelta(days=60))
        self.client.force_login(utilisateur('ali', LOG))
        page = self.client.get('/')
        self.assertContains(page, 'MSKU7654321')
        self.assertContains(page, 'dépassée depuis le')

    def test_controle_de_gestion(self):
        from gestion.models import BonCapex, Budget
        budget = Budget.objects.first()
        self.basculer(CODIR, budget, {'statut': 'SOUMIS'}, {'statut': 'BROUILLON'})
        self.basculer(CONSEIL, budget, {'statut': 'VALIDE_CODIR'}, {'statut': 'VALIDE'})
        self.basculer(CAPEX, BonCapex.objects.first(), {'statut': 'BROUILLON'}, {'statut': 'APPROUVE'})
