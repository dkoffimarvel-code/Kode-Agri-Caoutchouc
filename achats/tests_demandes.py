"""Fournisseur de la demande d'achat (correction M2-3).

Comme le prévoit le cahier des charges, la demande d'achat est émise avec un fournisseur : par défaut le « fournisseur
générique » désigné dans les paramètres, support du besoin en amont de l'appel d'offres. L'appel d'offres désigne
ensuite le fournisseur retenu ; le fournisseur générique ne reçoit ni offre, ni commande, ni facture.
"""
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats import services as s
from achats.models import CommandeAchat, DemandeAchat, LigneCommande, LigneDemande, Offre, fournisseur_generique
from core.ecrans import ACHATS
from core.models import Article, CategorieArticle, Entrepot, ErreurMetier, Parametre, Tiers, param_texte


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.gants = Article.objects.create(code='GANTS-T', designation='Gants de manutention', categorie='FG',
                                           famille=CategorieArticle.objects.get(code='CONSO'), unite='paire')
        cls.cfao = Tiers.objects.create(type='FRAIS_GENERAUX', nom='CFAO Équipement', localite='Abidjan')
        cls.acheteur = utilisateur('acheteuse', ACHATS)

    def demande(self, **kw):
        da = DemandeAchat.objects.create(date=timezone.localdate(), objet='Gants', entrepot=self.magasin, **kw)
        LigneDemande.objects.create(demande=da, article=self.gants, quantite=50)
        return da


class FournisseurDeDemande(Base):
    def test_la_demande_prend_le_fournisseur_generique_par_defaut(self):
        generique = fournisseur_generique()
        self.assertEqual((generique.type, generique.nom), ('FRAIS_GENERAUX', 'Fournisseur à désigner (demande d\'achat)'))
        self.assertEqual(param_texte('FOURNISSEUR_DEMANDE_ACHAT'), generique.code)
        self.assertEqual(self.demande().fournisseur, generique)

    def test_le_generique_ne_recoit_ni_offre_ni_commande(self):
        generique = fournisseur_generique()
        da = self.demande()
        s.soumettre_demande(da)
        s.approuver_demande(da, self.acheteur)
        with self.assertRaisesMessage(ValidationError, 'fournisseur générique'):
            Offre(demande=da, fournisseur=generique, date=timezone.localdate()).full_clean()
        cmd = CommandeAchat.objects.create(fournisseur=generique, date=timezone.localdate(), entrepot=self.magasin)
        LigneCommande.objects.create(commande=cmd, article=self.gants, quantite=5, prix_unitaire=1000)
        with self.assertRaisesMessage(ErreurMetier, 'fournisseur générique'):
            s.soumettre_commande(cmd)
        self.client.force_login(self.acheteur)
        self.client.post('/e/offres/nouveau/', {'demande': da.pk, 'fournisseur': generique.pk,
                                                'date': timezone.localdate().isoformat(), 'devise': 'XOF',
                                                'taux_change': '1', 'delai_jours': '0'})
        self.assertFalse(Offre.objects.filter(fournisseur=generique).exists())

    def test_demande_avec_vrai_fournisseur_prepare_son_offre(self):
        da = self.demande(fournisseur=self.cfao)
        s.soumettre_demande(da)
        message = s.approuver_demande(da, self.acheteur)
        self.assertIn('CFAO Équipement', message)
        offre = da.offres.get()
        self.assertEqual((offre.fournisseur, offre.lignes.count()), (self.cfao, 1))
        generique = self.demande()
        s.soumettre_demande(generique)
        s.approuver_demande(generique, self.acheteur)
        self.assertFalse(generique.offres.exists())                  # le générique attend l'appel d'offres

    def test_formulaire_de_demande_propose_le_generique(self):
        self.client.force_login(self.acheteur)
        page = self.client.get('/e/demandes-achat/nouveau/')
        self.assertContains(page, f'<option value="{fournisseur_generique().pk}" selected>')
        page = self.client.get('/e/offres/nouveau/')
        self.assertNotContains(page, 'Fournisseur à désigner')

    def test_mise_a_jour_affecte_le_generique_aux_anciennes_demandes(self):
        self.demande()
        self.demande(fournisseur=self.cfao)
        DemandeAchat.objects.update(fournisseur=None)
        Parametre.objects.filter(cle='FOURNISSEUR_DEMANDE_ACHAT').update(valeur='')
        call_command('initialiser', verbosity=0)
        self.assertEqual(set(DemandeAchat.objects.values_list('fournisseur', flat=True)), {fournisseur_generique().pk})
        self.assertEqual(Tiers.objects.filter(nom='Fournisseur à désigner (demande d\'achat)').count(), 1)
