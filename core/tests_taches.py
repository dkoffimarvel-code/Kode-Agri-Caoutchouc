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

    def test_la_detention_des_conteneurs_est_reservee_a_la_logistique_et_a_la_direction(self):
        self.assertNotContains(self.accueil(PARC), 'Détention des conteneurs vides')
        self.assertNotContains(self.accueil(COMPTA), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(LOG), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(MAG), 'Détention des conteneurs vides')
        self.assertContains(self.accueil(DG), 'Détention des conteneurs vides')
