"""Socle des demandes soumises à un circuit d'approbation (corrections des modules 2 et 3).

Une demande (avenant de commande, annulation d'une mise en service ou de dotations…) suit les étapes du circuit
paramétré pour son type ; elle ne s'exécute qu'à la dernière approbation. Le circuit est figé à la soumission ; le
demandeur n'approuve jamais sa propre demande, et une même personne n'approuve qu'une étape.
"""
from itertools import count

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase

from core import approbations as ap
from core.ecrans import ADMIN, CDG, COMPTA, DG
from core.models import Approbation, CircuitApprobation, DemandeApprouvable, EtapeCircuit, ErreurMetier

NUMEROS = count(1)


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Fausse:
    """Demande factice : les champs et la logique du mixin, sans table."""

    class _meta:
        label_lower = 'tests.fausse'
        verbose_name = 'demande'

    roles = DemandeApprouvable.roles
    role_attendu = DemandeApprouvable.role_attendu
    decisions = DemandeApprouvable.decisions
    peut_etre_reprise = DemandeApprouvable.peut_etre_reprise

    def __init__(self, demandeur, circuit='AVENANT_COMMANDE'):
        self.pk = next(NUMEROS)
        self.statut, self.etape, self.roles_circuit = 'BROUILLON', 0, ''
        self.demandeur, self.demandeur_id = demandeur, demandeur.pk
        self.date_soumission = self.date_decision = None
        self.motif_refus = ''
        self.circuit, self.executee, self.echec = circuit, 0, None
        self.soumis_par_id, self.perimee = None, False

    def verrouiller(self):
        return not self.perimee          # périmée : quelqu'un l'a changée depuis qu'elle a été lue

    def __str__(self):
        return f'Demande factice {self.pk}'

    def type_circuit(self):
        return self.circuit

    def controler(self):
        pass

    def executer(self, user):
        if self.echec:
            raise ErreurMetier(self.echec)
        self.executee += 1
        return 'Fait.'

    def save(self, *args, **kwargs):
        pass


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.demandeur = utilisateur('acheteuse', 'Achats')
        cls.dg = utilisateur('dg', DG)
        cls.cdg = utilisateur('cdg', CDG)

    def deux_etapes(self, code='AVENANT_COMMANDE'):
        c = CircuitApprobation.objects.get(code=code)
        c.etapes.all().delete()
        EtapeCircuit.objects.create(circuit=c, rang=1, role=Group.objects.get(name=CDG))
        EtapeCircuit.objects.create(circuit=c, rang=2, role=Group.objects.get(name=DG))


class Circuit(Base):
    def test_circuit_par_defaut_direction_seule(self):
        self.assertEqual(ap.roles_du_circuit('AVENANT_COMMANDE'), ['Direction'])
        self.assertEqual(set(CircuitApprobation.objects.values_list('code', flat=True)),
                         {'AVENANT_COMMANDE', 'ANNULATION_COMMANDE', 'ANNULATION_MISE_EN_SERVICE', 'ANNULATION_DOTATIONS'})

    def test_soumettre_fige_le_circuit_et_ouvre_l_etape_1(self):
        d = Fausse(self.demandeur)
        message = ap.soumettre(d, self.demandeur)
        self.assertEqual((d.statut, d.etape, d.roles()), ('SOUMISE', 1, ['Direction']))
        self.assertEqual(d.role_attendu(), 'Direction')
        self.assertEqual(message, 'Demande soumise : en attente de l\'approbation de Direction.')

    def test_le_circuit_est_fige_a_la_soumission(self):
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        EtapeCircuit.objects.create(circuit=CircuitApprobation.objects.get(code='AVENANT_COMMANDE'), rang=2,
                                    role=Group.objects.get(name=CDG))
        self.assertEqual(d.roles(), ['Direction'])
        ap.approuver(d, self.dg)
        self.assertEqual((d.statut, d.executee), ('APPROUVEE', 1))

    def test_circuit_vide_refuse_la_soumission(self):
        CircuitApprobation.objects.get(code='AVENANT_COMMANDE').etapes.all().delete()
        d = Fausse(self.demandeur)
        with self.assertRaisesMessage(ErreurMetier, 'Le circuit d\'approbation'):
            ap.soumettre(d, self.demandeur)
        self.assertEqual(d.statut, 'BROUILLON')


class Decisions(Base):
    def test_deux_etapes_puis_execution(self):
        self.deux_etapes()
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        self.assertTrue(ap.peut_decider(d, self.cdg))
        self.assertFalse(ap.peut_decider(d, self.dg))                 # pas encore son étape
        self.assertEqual(ap.approuver(d, self.cdg), 'Étape approuvée : en attente de Direction.')
        self.assertEqual((d.statut, d.etape, d.executee), ('SOUMISE', 2, 0))
        self.assertTrue(ap.peut_decider(d, self.dg))
        self.assertEqual(ap.approuver(d, self.dg), 'Demande approuvée et exécutée. Fait.')
        self.assertEqual((d.statut, d.executee), ('APPROUVEE', 1))
        self.assertIsNotNone(d.date_decision)
        self.assertEqual([(a.etape, a.role, a.utilisateur, a.decision) for a in d.decisions()],
                         [(1, CDG, self.cdg, 'APPROUVEE'), (2, DG, self.dg, 'APPROUVEE')])

    def test_le_demandeur_n_approuve_pas_sa_demande(self):
        chef = utilisateur('chef', DG)
        d = Fausse(chef)
        ap.soumettre(d, chef)
        self.assertFalse(ap.peut_decider(d, chef))
        self.assertTrue(ap.peut_decider(d, self.dg))

    def test_une_personne_n_approuve_qu_une_etape(self):
        self.deux_etapes()
        cumul = utilisateur('cumul', CDG, DG)
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        ap.approuver(d, cumul)
        self.assertEqual(d.etape, 2)
        self.assertFalse(ap.peut_decider(d, cumul))
        self.assertTrue(ap.peut_decider(d, self.dg))

    def test_admin_se_substitue_a_tout_role(self):
        admin = utilisateur('administrateur', ADMIN)
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        self.assertTrue(ap.peut_decider(d, admin))
        self.assertFalse(ap.peut_decider(d, utilisateur('comptable', COMPTA)))
        ap.approuver(d, admin)
        self.assertEqual(d.statut, 'APPROUVEE')
        brouillon = Fausse(admin)
        ap.soumettre(brouillon, admin)
        self.assertFalse(ap.peut_decider(brouillon, admin))           # jamais sa propre demande

    def test_refus_exige_un_motif_et_remet_a_zero(self):
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            ap.refuser(d, self.dg, {'motif': '  '})
        ap.refuser(d, self.dg, {'motif': 'Prix non justifié'})
        self.assertEqual((d.statut, d.etape, d.motif_refus), ('REFUSEE', 0, 'Prix non justifié'))
        self.assertFalse(ap.peut_decider(d, self.dg))
        self.assertEqual([(a.decision, a.commentaire) for a in d.decisions()], [('REFUSEE', 'Prix non justifié')])
        ap.soumettre(d, self.demandeur)                                   # corrigée puis soumise de nouveau
        self.assertEqual((d.statut, d.etape, d.motif_refus), ('SOUMISE', 1, ''))
        self.assertTrue(ap.peut_decider(d, self.dg))

    def test_echec_d_execution_annule_l_approbation(self):
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        d.echec = 'Plus possible.'
        with self.assertRaisesMessage(ErreurMetier, 'Plus possible.'):
            ap.approuver(d, self.dg)
        self.assertEqual((d.statut, d.etape, d.executee), ('SOUMISE', 1, 0))
        self.assertFalse(Approbation.objects.filter(objet_type='tests.fausse', objet_id=d.pk).exists())

    def test_reprendre_avant_toute_approbation_seulement(self):
        self.deux_etapes()
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        ap.reprendre(d, self.demandeur)
        self.assertEqual((d.statut, d.etape), ('BROUILLON', 0))
        ap.soumettre(d, self.demandeur)
        ap.approuver(d, self.cdg)
        with self.assertRaises(ErreurMetier):
            ap.reprendre(d, self.demandeur)


class Ecrans(Base):
    def test_ecran_des_circuits_reserve_a_l_administration(self):
        self.client.force_login(utilisateur('admin2', ADMIN))
        page = self.client.get('/e/circuits-approbation/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Avenant de commande d&#x27;achat')
        self.client.force_login(utilisateur('comptable2', COMPTA))
        self.assertEqual(self.client.get('/e/circuits-approbation/').status_code, 403)

    def test_tache_demandes_a_approuver_selon_le_role(self):
        self.assertEqual(ap.taches(utilisateur('labo', 'Laboratoire')), [])
        libelles = [t[0] for t in ap.taches(self.dg)]
        self.assertEqual(libelles, ['Demandes à approuver'] if ap.MODELES_DEMANDES else [])


class Garanties(Base):
    """Quatre yeux, abandon, demandes qui ne se reprennent pas et décisions prises sur une page périmée."""

    def test_qui_soumet_ne_decide_pas(self):
        d = Fausse(self.demandeur)
        dg2 = utilisateur('dg2', DG)
        ap.soumettre(d, dg2)                    # soumise par un autre que son demandeur
        self.assertFalse(ap.peut_decider(d, dg2))
        self.assertTrue(ap.peut_decider(d, self.dg))

    def test_abandonner_tant_que_rien_n_est_approuve(self):
        d = Fausse(self.demandeur)
        ap.abandonner(d, self.demandeur)
        self.assertEqual(d.statut, 'ABANDONNEE')
        with self.assertRaisesMessage(ErreurMetier, 'abandonnée'):
            ap.soumettre(d, self.demandeur)
        self.deux_etapes()
        e = Fausse(self.demandeur)
        ap.soumettre(e, self.demandeur)
        ap.approuver(e, self.cdg)
        with self.assertRaisesMessage(ErreurMetier, 'approuvée'):
            ap.abandonner(e, self.demandeur)
        self.assertEqual(e.statut, 'SOUMISE')

    def test_une_demande_qui_ne_se_reprend_pas(self):
        d = Fausse(self.demandeur)
        d.peut_etre_reprise = lambda: False
        ap.soumettre(d, self.demandeur)
        with self.assertRaisesMessage(ErreurMetier, 'ne se reprend pas'):
            ap.reprendre(d, self.demandeur)
        self.assertEqual(d.statut, 'SOUMISE')

    def test_une_decision_sur_une_demande_perimee_est_refusee(self):
        d = Fausse(self.demandeur)
        ap.soumettre(d, self.demandeur)
        d.perimee = True
        for decider, data in ((ap.approuver, None), (ap.refuser, {'motif': 'Non'})):
            with self.assertRaisesMessage(ErreurMetier, 'rechargez'):
                decider(d, self.dg, data)
        self.assertFalse(Approbation.objects.filter(objet_type='tests.fausse', objet_id=d.pk).exists())
        self.assertEqual((d.statut, d.executee), ('SOUMISE', 0))
