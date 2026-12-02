"""Avenants et annulations des commandes d'achat validées (correction M2-1).

Une commande validée ne se défait plus : on la modifie par un avenant (nouvelles quantités, nouveaux prix, lignes
nouvelles) ou l'on demande l'annulation de son reste ; la demande suit le circuit d'approbation et ne s'exécute qu'à la
dernière approbation. Ce qui est déjà reçu reste acquis.
"""
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats import avenants as av
from achats import services as s
from achats.models import AvenantCommande, CommandeAchat, LigneAvenant, LigneCommande, Reception
from core import approbations as ap
from core.ecrans import ACHATS, CDG, DG, MAGASIN
from core.models import Approbation, Article, CircuitApprobation, EtapeCircuit, Entrepot, ErreurMetier, Tiers


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, password='x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.acheteur = utilisateur('acheteuse', ACHATS)
        cls.direction = utilisateur('directeur', DG)
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.cfao = Tiers.objects.get(nom='CFAO Équipement')
        cls.a, cls.b = Article.objects.get(code='ROUL-6308'), Article.objects.get(code='COUR-B75')
        cls.c, cls.service = Article.objects.get(code='TAMIS-GR'), Article.objects.get(code='REV-SECH')

    def commande(self, lignes=None, **kw):
        cmd = CommandeAchat.objects.create(fournisseur=self.cfao, date=timezone.localdate(), entrepot=self.magasin, **kw)
        for art, q, p in lignes or ((self.a, 10, 1000), (self.b, 4, 2500)):
            LigneCommande.objects.create(commande=cmd, article=art, quantite=q, prix_unitaire=p)
        s.soumettre_commande(cmd)
        s.valider_commande(cmd, self.direction)
        return cmd

    def recevoir(self, cmd, quantites):
        """Valide la réception entrepôt en attente avec ces quantités reçues ({article: quantité})."""
        rec = cmd.receptions.get(statut='A_RECEVOIR', type='ENTREPOT')
        for lr in rec.lignes.select_related('ligne__article'):
            lr.quantite_recue = quantites.get(lr.ligne.article, lr.quantite_attendue)
            lr.save()
        s.valider_reception(rec, self.direction)
        return rec

    def avenant(self, cmd, motif='Besoin révisé'):
        av.preparer_avenant(cmd, self.acheteur, {'motif': motif})
        return cmd.avenants.get(statut='BROUILLON')

    def ligne(self, avenant, article):
        return avenant.lignes.get(article=article)

    def regler(self, avenant, article, **valeurs):
        la = self.ligne(avenant, article)
        for k, v in valeurs.items():
            setattr(la, k, v)
        la.save()


class Avenant(Base):
    def test_avenant_modifie_quantites_prix_et_ajoute_une_ligne(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        self.assertEqual([(l.quantite_avant, l.prix_avant) for l in a.lignes.order_by('id')], [(10, 1000), (4, 2500)])
        self.regler(a, self.a, quantite=15)
        self.regler(a, self.b, quantite=3, prix_unitaire=2600)
        LigneAvenant.objects.create(avenant=a, article=self.c, quantite=2, prix_unitaire=500)
        ap.soumettre(a, self.acheteur)
        message = ap.approuver(a, self.direction)
        self.assertIn(f'Commande {cmd.numero} mise à jour.', message)
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'VALIDEE')
        self.assertEqual([(l.article, l.quantite, l.prix_unitaire) for l in cmd.lignes.order_by('id')],
                         [(self.a, 15, 1000), (self.b, 3, 2600), (self.c, 2, 500)])
        attendus = {lr.ligne.article: (lr.quantite_attendue, lr.quantite_recue)
                    for lr in cmd.receptions.get(statut='A_RECEVOIR').lignes.select_related('ligne__article')}
        self.assertEqual(attendus, {self.a: (15, 15), self.b: (3, 3), self.c: (2, 2)})
        self.assertEqual(a.statut, 'APPROUVEE')

    def test_une_prestation_ajoutee_recoit_un_bon_de_reception_de_travaux(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        LigneAvenant.objects.create(avenant=a, article=self.service, quantite=1, prix_unitaire=450000)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        travaux = cmd.receptions.get(statut='A_RECEVOIR', type='TRAVAUX')
        self.assertEqual([(lr.ligne.article, lr.quantite_attendue) for lr in travaux.lignes.all()], [(self.service, 1)])

    def test_rien_ne_change_avant_la_derniere_approbation(self):
        c = CircuitApprobation.objects.get(code='AVENANT_COMMANDE')
        c.etapes.all().delete()
        EtapeCircuit.objects.create(circuit=c, rang=1, role=Group.objects.get(name=CDG))
        EtapeCircuit.objects.create(circuit=c, rang=2, role=Group.objects.get(name=DG))
        cmd = self.commande()
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, utilisateur('controleuse', CDG))
        self.assertEqual(cmd.lignes.get(article=self.a).quantite, 10)
        ap.approuver(a, self.direction)
        self.assertEqual(cmd.lignes.get(article=self.a).quantite, 12)

    def test_quantite_sous_le_recu_refusee(self):
        cmd = self.commande()
        self.recevoir(cmd, {self.a: 6})
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=5)
        with self.assertRaisesMessage(ErreurMetier, 'ROUL-6308 : 5 est inférieur aux 6 déjà reçus.'):
            ap.soumettre(a, self.acheteur)

    def test_prix_fige_si_une_partie_est_recue(self):
        cmd = self.commande()
        self.recevoir(cmd, {self.a: 6, self.b: 0})
        a = self.avenant(cmd)
        self.regler(a, self.a, prix_unitaire=1100)
        with self.assertRaisesMessage(ErreurMetier, 'ROUL-6308 : le prix ne change plus, une partie est déjà reçue.'):
            ap.soumettre(a, self.acheteur)
        self.regler(a, self.a, prix_unitaire=1000)
        self.regler(a, self.b, prix_unitaire=2400)                   # rien de reçu sur cette ligne
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        self.assertEqual(cmd.lignes.get(article=self.b).prix_unitaire, 2400)

    def test_une_reception_validee_entre_temps_bloque_l_execution(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=8)
        ap.soumettre(a, self.acheteur)
        self.recevoir(cmd, {self.a: 10, self.b: 0})                  # 10 reçus avant la décision
        with self.assertRaisesMessage(ErreurMetier, 'ROUL-6308 : 8 est inférieur aux 10 déjà reçus.'):
            ap.approuver(a, self.direction)
        a.refresh_from_db()
        self.assertEqual((a.statut, a.etape), ('SOUMISE', 1))
        self.assertFalse(Approbation.objects.filter(objet_type='achats.avenantcommande', objet_id=a.pk).exists())

    def test_avenant_refuse_si_commande_n_est_plus_validee(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        self.recevoir(cmd, {})                                         # tout reçu : la commande est soldée
        with self.assertRaisesMessage(ErreurMetier, f'La commande {cmd.numero} n\'est plus en cours de réception'):
            ap.approuver(a, self.direction)

    def test_un_seul_avenant_ouvert_par_commande(self):
        cmd = self.commande()
        self.avenant(cmd)
        with self.assertRaisesMessage(ErreurMetier, 'Un avenant est déjà en cours sur cette commande'):
            av.preparer_avenant(cmd, self.acheteur, {'motif': 'Encore'})
        with self.assertRaises(ErreurMetier):
            av.demander_annulation(cmd, self.acheteur, {'motif': 'Encore'})

    def test_un_avenant_qui_ne_change_rien_est_refuse(self):
        a = self.avenant(self.commande())
        with self.assertRaisesMessage(ErreurMetier, 'L\'avenant ne change rien à la commande.'):
            ap.soumettre(a, self.acheteur)

    def test_le_motif_est_obligatoire(self):
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            av.preparer_avenant(self.commande(), self.acheteur, {'motif': ' '})

    def test_avenant_interdit_sur_commande_de_maintenance(self):
        from maintenance.models import ContratMaintenance
        cmd = self.commande()
        CommandeAchat.objects.filter(pk=cmd.pk).update(contrat_maintenance=ContratMaintenance.objects.first())
        cmd.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'la maintenance (module 10)'):
            av.preparer_avenant(cmd, self.acheteur, {'motif': 'Révision'})

    def test_modification_interdite_apres_dossier_d_import_valide(self):
        etranger = Tiers.objects.get(nom='Rubber Machinery Sdn Bhd')
        imp = CommandeAchat.objects.create(fournisseur=etranger, date=timezone.localdate(), entrepot=self.magasin,
                                           devise='USD', taux_change=D('605'))
        LigneCommande.objects.create(commande=imp, article=self.c, quantite=6, prix_unitaire=D('420'))
        s.soumettre_commande(imp)
        s.valider_commande(imp, self.direction)
        imp.dossier_import.statut = 'VALIDE'
        imp.dossier_import.save()
        with self.assertRaisesMessage(ErreurMetier, 'seule l\'annulation du reste est possible'):
            av.preparer_avenant(imp, self.acheteur, {'motif': 'Révision'})
        av.demander_annulation(imp, self.acheteur, {'motif': 'Fournisseur en rupture'})
        self.assertEqual(imp.avenants.get().statut, 'SOUMISE')


class Annulation(Base):
    def test_annulation_sans_reception_annule_la_commande(self):
        cmd = self.commande()
        message = av.demander_annulation(cmd, self.acheteur, {'motif': 'Plus besoin'})
        a = cmd.avenants.get()
        self.assertEqual((a.nature, a.statut), ('ANNULATION', 'SOUMISE'))
        self.assertIn(a.numero, message)
        self.assertIn('Commande', ap.approuver(a, self.direction))
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'ANNULEE')
        self.assertFalse(cmd.receptions.filter(statut='A_RECEVOIR').exists())
        self.assertEqual(sorted(cmd.lignes.values_list('quantite', flat=True)), [0, 0])

    def test_une_commande_capex_annulee_sort_de_l_engage(self):
        from gestion.models import BonCapex
        bon = BonCapex.objects.get()
        avant = bon.engage()
        cmd = self.commande([(self.service, 1, 100000)], bon_capex=bon)
        self.assertEqual(bon.engage(), avant + 100000)
        av.demander_annulation(cmd, self.acheteur, {'motif': 'Projet reporté'})
        ap.approuver(cmd.avenants.get(), self.direction)
        self.assertEqual(bon.engage(), avant)

    def test_annulation_du_reliquat_solde_la_commande(self):
        cmd = self.commande()
        self.recevoir(cmd, {self.a: 6})
        reliquat = cmd.receptions.get(statut='A_RECEVOIR')
        self.client.force_login(self.acheteur)
        self.client.post(f'/e/receptions/{reliquat.pk}/action/annuler_reliquat/', {'motif': ''})
        a = cmd.avenants.get()
        self.assertEqual((a.nature, a.statut, a.motif), ('ANNULATION', 'SOUMISE', f'Reliquat de {reliquat.numero} non livré'))
        ap.approuver(a, self.direction)
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'SOLDEE')
        self.assertEqual(cmd.lignes.get(article=self.a).quantite, 6)
        self.assertFalse(Reception.objects.filter(pk=reliquat.pk).exists())

    def test_la_valeur_des_receptions_passees_ne_bouge_pas(self):
        cmd = self.commande()
        rec = self.recevoir(cmd, {self.a: 6, self.b: 0})
        valeur = rec.valeur()
        av.demander_annulation(cmd, self.acheteur, {'motif': 'Fin du besoin'})
        ap.approuver(cmd.avenants.get(), self.direction)
        rec.refresh_from_db()
        self.assertEqual(rec.valeur(), valeur)
        self.assertEqual(cmd.lignes.get(article=self.b).quantite, 0)


class Ecrans(Base):
    def test_ecrans_avenant(self):
        cmd = self.commande()
        self.client.force_login(self.acheteur)
        fiche = self.client.get(f'/e/commandes-achat/{cmd.pk}/')
        self.assertContains(fiche, f'/e/commandes-achat/{cmd.pk}/action/avenant/')
        self.assertContains(fiche, f'/e/commandes-achat/{cmd.pk}/action/annuler/')
        self.client.post(f'/e/commandes-achat/{cmd.pk}/action/avenant/', {'motif': 'Besoin révisé'})
        a = cmd.avenants.get()
        page = self.client.get(f'/e/avenants-commande/{a.pk}/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Circuit d\'approbation')
        self.assertContains(page, f'/e/avenants-commande/{a.pk}/action/soumettre/')
        self.client.force_login(utilisateur('magasinier2', MAGASIN))
        self.assertNotContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), '/action/avenant/')
        self.recevoir(cmd, {self.a: 6})
        reliquat = cmd.receptions.get(statut='A_RECEVOIR')
        self.assertNotContains(self.client.get(f'/e/receptions/{reliquat.pk}/'), '/action/annuler_reliquat/')
        self.assertNotContains(self.client.get(f'/e/receptions/{reliquat.pk}/'), 'Abandonner ce reliquat')

    def test_bon_de_commande_imprimable_cite_ses_avenants(self):
        cmd = self.commande()
        a = self.avenant(cmd, motif='Besoin révisé par la maintenance')
        self.regler(a, self.a, quantite=16)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        self.client.force_login(self.acheteur)
        self.assertContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), f'/achats/commande/{cmd.pk}/imprimer/')
        page = self.client.get(f'/achats/commande/{cmd.pk}/imprimer/')
        self.assertEqual(page.status_code, 200)
        for attendu in (cmd.numero, 'CFAO Équipement', 'Bon de commande', a.numero, 'Besoin révisé par la maintenance', '16'):
            self.assertContains(page, attendu)
        brouillon = CommandeAchat.objects.create(fournisseur=self.cfao, date=timezone.localdate(), entrepot=self.magasin)
        self.assertEqual(self.client.get(f'/achats/commande/{brouillon.pk}/imprimer/').status_code, 404)
        self.client.force_login(utilisateur('labo2', 'Laboratoire'))
        self.assertEqual(self.client.get(f'/achats/commande/{cmd.pk}/imprimer/').status_code, 403)

    def test_la_direction_approuve_depuis_l_ecran(self):
        cmd = self.commande()
        av.demander_annulation(cmd, self.acheteur, {'motif': 'Plus besoin'})
        a = cmd.avenants.get()
        self.client.force_login(self.acheteur)
        self.assertNotContains(self.client.get(f'/e/avenants-commande/{a.pk}/'), '/action/approuver/')
        self.assertEqual(self.client.post(f'/e/avenants-commande/{a.pk}/action/approuver/').status_code, 403)
        self.client.force_login(self.direction)
        self.assertContains(self.client.get(f'/e/avenants-commande/{a.pk}/'), '/action/approuver/')
        avant = ap.taches(self.direction)[0][1]
        self.client.post(f'/e/avenants-commande/{a.pk}/action/approuver/')
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'ANNULEE')
        self.assertEqual(ap.taches(self.direction)[0][1], avant - 1)
