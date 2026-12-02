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
from core.models import (Article, CategorieArticle, Entrepot, ErreurMetier, Parametre, Tiers, code_devise_societe,
                         param_texte)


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

    def test_un_fournisseur_retire_n_est_plus_propose_a_la_demande(self):
        retire = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur retiré', actif=False)
        self.client.force_login(self.acheteur)
        choix = self.client.get('/e/demandes-achat/nouveau/').context['form'].fields['fournisseur'].queryset
        self.assertIn(self.cfao, choix)
        self.assertNotIn(retire, choix)

    def test_sans_generique_parametre_l_offre_et_la_commande_se_saisissent(self):
        """Paramètre vidé : plus de fournisseur générique à écarter, les deux formulaires s'ouvrent quand même."""
        Parametre.objects.filter(cle='FOURNISSEUR_DEMANDE_ACHAT').update(valeur='')
        self.assertIsNone(fournisseur_generique())
        self.client.force_login(self.acheteur)
        for adresse in ('/e/offres/nouveau/', '/e/commandes-achat/nouveau/'):
            try:
                page = self.client.get(adresse)
            except AttributeError as e:
                self.fail(f'{adresse} : {e!r}')
            self.assertIn(self.cfao, page.context['form'].fields['fournisseur'].queryset, adresse)

    def test_le_generique_n_est_pas_propose_a_la_facturation_des_receptions(self):
        """Sans commande, le générique n'a rien à facturer : la page des réceptions à facturer ne le propose pas."""
        from core.ecrans import COMPTA
        self.client.force_login(utilisateur('comptable', COMPTA))
        fournisseurs = self.client.get('/compta/a-facturer/').context['fournisseurs']
        self.assertNotIn(fournisseur_generique(), fournisseurs)
        self.assertIn(self.cfao, fournisseurs)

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

    def test_l_offre_preparee_est_dans_la_devise_de_la_societe_sauf_pour_un_fournisseur_etranger(self):
        """Un fournisseur local fait son offre dans la devise de la société, quelle que soit la devise de sa fiche
        (« EUR » par défaut) ; un fournisseur étranger dans la sienne."""
        local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Quincaillerie du Plateau', localite='Abidjan',
                                     devise='EUR')
        etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Rubber Tools Inc.', localite='Houston',
                                        etranger=True, devise='USD')
        for fournisseur, devise in ((local, code_devise_societe()), (etranger, 'USD')):
            da = self.demande(fournisseur=fournisseur)
            s.soumettre_demande(da)
            s.approuver_demande(da, self.acheteur)
            self.assertEqual(da.offres.get().devise, devise, fournisseur.nom)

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


class Cloisonnement(Base):
    def test_le_fournisseur_generique_ne_recoit_pas_de_facture(self):
        from compta import services as cs
        from compta.models import FactureFournisseur, LigneFacture
        from core.ecrans import COMPTA
        from core.models import CentreCout, Compte
        g = fournisseur_generique()
        self.client.force_login(utilisateur('comptable', COMPTA))
        self.assertNotContains(self.client.get('/e/factures-fournisseurs/nouveau/'), 'Fournisseur à désigner')
        f = FactureFournisseur.objects.create(fournisseur=g, reference='X-1', date=timezone.localdate())
        LigneFacture.objects.create(facture=f, libelle='Divers', compte=Compte.objects.filter(numero__startswith='62').first(),
                                    centre_cout=CentreCout.objects.first(), quantite=1, prix_unitaire=50000)
        with self.assertRaisesMessage(ErreurMetier, 'générique'):
            cs.valider_facture(f)
        with self.assertRaisesMessage(ErreurMetier, 'générique'):
            cs.creer_facture(g, 'X-2', timezone.localdate())

    def test_les_fournisseurs_proposes_respectent_le_cloisonnement(self):
        from core.models import CentreGestion
        ici = CentreGestion.objects.create(code='ICI', libelle='Ici')
        ailleurs = CentreGestion.objects.create(code='AILLEURS', libelle='Ailleurs')
        Tiers.objects.create(type='FRAIS_GENERAUX', nom='Quincaillerie lointaine', centre_gestion=ailleurs)
        ici.utilisateurs.add(self.acheteur)
        self.client.force_login(self.acheteur)
        page = self.client.get('/e/demandes-achat/nouveau/')
        self.assertContains(page, 'CFAO Équipement')
        self.assertNotContains(page, 'Quincaillerie lointaine')
