"""Avenants et annulations des commandes d'achat validées (correction M2-1).

Une commande validée ne se défait plus : on la modifie par un avenant (nouvelles quantités, nouveaux prix, lignes
nouvelles) ou l'on demande l'annulation de son reste ; la demande suit le circuit d'approbation et ne s'exécute qu'à la
dernière approbation. Ce qui est déjà reçu reste acquis.
"""
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats import avenants as av
from achats import services as s
from achats.models import AvenantCommande, CommandeAchat, LigneAvenant, LigneCommande, Reception
from core import approbations as ap
from core.ecrans import ACHATS, ADMIN, CDG, COLLECTE, COMPTA, DG, LABO, MAGASIN
from core.models import (Approbation, Article, CentreCout, CircuitApprobation, EtapeCircuit, Entrepot, ErreurMetier, Parametre,
                         Tiers)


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
        self.assertEqual(attendus, {self.a: (15, 10), self.b: (3, 3), self.c: (2, 2)})
        self.assertEqual(a.statut, 'APPROUVEE')

    def test_un_avenant_repris_revient_en_brouillon_et_se_resoumet_corrige(self):
        a = self.avenant(self.commande())
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        ap.reprendre(AvenantCommande.objects.get(pk=a.pk), self.acheteur)
        a = AvenantCommande.objects.get(pk=a.pk)
        self.assertEqual((a.statut, a.etape), ('BROUILLON', 0))
        self.regler(a, self.a, quantite=14)
        ap.soumettre(a, self.acheteur)
        ap.approuver(AvenantCommande.objects.get(pk=a.pk), self.direction)
        self.assertEqual(a.commande.lignes.get(article=self.a).quantite, 14)

    def test_une_ligne_attendue_en_double_ne_l_est_plus_qu_une_fois(self):
        """Une ligne attendue deux fois en réception (données reprises) : l'avenant n'en garde qu'une attente, pour ce qui
        reste à recevoir — ni plus ni moins."""
        cmd = self.commande()
        double = cmd.receptions.get(statut='A_RECEVOIR', type='ENTREPOT').lignes.get(ligne__article=self.a)
        double.pk = None
        double.save()
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=8)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        self.assertEqual([lr.quantite_attendue for r in cmd.receptions.filter(statut='A_RECEVOIR')
                          for lr in r.lignes.filter(ligne__article=self.a)], [8])

    def test_qui_prepare_l_avenant_en_est_le_demandeur(self):
        """Le demandeur d'un avenant est qui le prépare, dès le brouillon (la liste et la fiche l'affichent) : si un
        autre le soumet, celui qui l'a préparé ne décide pas pour autant de l'avenant."""
        cmd = self.commande()
        av.preparer_avenant(cmd, self.direction, {'motif': 'Besoin révisé'})
        a = cmd.avenants.get(statut='BROUILLON')
        self.assertEqual(a.demandeur, self.direction)
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        self.assertEqual((a.demandeur, a.soumis_par), (self.direction, self.acheteur))
        self.assertFalse(ap.peut_decider(a, self.direction))

    def test_une_prestation_ajoutee_recoit_un_bon_de_reception_de_travaux(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        LigneAvenant.objects.create(avenant=a, article=self.service, quantite=1, prix_unitaire=450000)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        travaux = cmd.receptions.get(statut='A_RECEVOIR', type='TRAVAUX')
        self.assertEqual([(lr.ligne.article, lr.quantite_attendue) for lr in travaux.lignes.all()], [(self.service, 1)])

    def test_la_ligne_nouvelle_appliquee_suit_sa_ligne_de_commande(self):
        """Appliquée, la ligne nouvelle de l'avenant renvoie à la ligne de commande qu'elle a créée : sur la fiche de
        l'avenant, son « Déjà reçu » suit les réceptions, comme celui des lignes reprises."""
        cmd = self.commande()
        a = self.avenant(cmd)
        nouvelle = LigneAvenant.objects.create(avenant=a, article=self.c, quantite=2, prix_unitaire=500)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        nouvelle.refresh_from_db()
        self.assertEqual(nouvelle.ligne, cmd.lignes.get(article=self.c))
        self.recevoir(cmd, {self.c: 2})
        self.assertEqual([la.recu() for la in a.lignes.order_by('id')], [10, 4, 2])

    def test_une_ligne_nouvelle_incomplete_ou_non_positive_est_refusee(self):
        """La soumission refuse une ligne nouvelle sans article, ou dont la quantité ou le prix sont nuls (l'écran les
        accepte) ou négatifs (l'écran les refuse déjà ; le service les refuse aussi)."""
        cmd = self.commande()
        a = self.avenant(cmd)
        nouvelle = LigneAvenant.objects.create(avenant=a, article=self.c, quantite=2, prix_unitaire=500)
        message = 'Une ligne nouvelle exige un article, une quantité et un prix positifs.'
        valide = {'article': self.c, 'quantite': 2, 'prix_unitaire': 500}
        for ecart in ({'article': None}, {'quantite': 0}, {'quantite': -2}, {'prix_unitaire': 0}, {'prix_unitaire': -500}):
            with self.subTest(**{k: str(v) for k, v in ecart.items()}):
                LigneAvenant.objects.filter(pk=nouvelle.pk).update(**{**valide, **ecart})
                with self.assertRaisesMessage(ErreurMetier, message):
                    ap.soumettre(AvenantCommande.objects.get(pk=a.pk), self.acheteur)
        LigneAvenant.objects.filter(pk=nouvelle.pk).update(**valide)
        ap.soumettre(AvenantCommande.objects.get(pk=a.pk), self.acheteur)
        self.assertEqual(AvenantCommande.objects.get(pk=a.pk).statut, 'SOUMISE')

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

    def test_le_deja_recu_de_chaque_ligne(self):
        """La colonne « Déjà reçu » de l'avenant : la quantité reçue de la ligne de commande ; rien pour une ligne
        nouvelle, que la fiche affiche sans erreur."""
        cmd = self.commande()
        self.recevoir(cmd, {self.a: 6, self.b: 0})
        a = self.avenant(cmd)
        self.assertEqual([(l.article, l.recu()) for l in a.lignes.order_by('id')], [(self.a, 6), (self.b, 0)])
        nouvelle = LigneAvenant.objects.create(avenant=a, article=self.c, quantite=2, prix_unitaire=500)
        self.assertEqual(nouvelle.recu(), 0)
        self.client.force_login(self.acheteur)
        self.assertContains(self.client.get(f'/e/avenants-commande/{a.pk}/'), 'TAMIS-GR')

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

    def test_l_annulation_du_reste_cloture_le_dossier_d_import(self):
        """Une commande d'import annulée ou soldée par une demande approuvée clôture son dossier d'import : il ne se
        valide plus et sort des dossiers en cours."""
        from achats.models import DossierImport
        etranger = Tiers.objects.get(nom='Rubber Machinery Sdn Bhd')
        imp = CommandeAchat.objects.create(fournisseur=etranger, date=timezone.localdate(), entrepot=self.magasin,
                                           devise='USD', taux_change=D('605'))
        LigneCommande.objects.create(commande=imp, article=self.c, quantite=6, prix_unitaire=D('420'))
        s.soumettre_commande(imp)
        s.valider_commande(imp, self.direction)
        av.demander_annulation(imp, self.acheteur, {'motif': 'Fournisseur en rupture'})
        ap.approuver(imp.avenants.get(), self.direction)
        self.assertEqual((CommandeAchat.objects.get(pk=imp.pk).statut, DossierImport.objects.get(commande=imp).statut),
                         ('ANNULEE', 'CLOTURE'))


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

    def test_l_annulation_du_reliquat_ne_se_propose_que_sur_un_reliquat_sans_avenant_en_cours(self):
        """Ni sur la première réception, rien n'étant livré, ni sur une réception validée, ni quand un avenant est en
        cours : seulement sur la réception qui attend le solde d'une livraison partielle."""
        self.client.force_login(self.acheteur)
        cmd = self.commande()
        action = lambda r: f'/e/receptions/{r.pk}/action/annuler_reliquat/'  # noqa: E731
        premiere = cmd.receptions.get(statut='A_RECEVOIR')
        self.assertNotContains(self.client.get(f'/e/receptions/{premiere.pk}/'), action(premiere))
        validee = self.recevoir(cmd, {self.a: 6})
        reliquat = cmd.receptions.get(statut='A_RECEVOIR')
        self.assertNotContains(self.client.get(f'/e/receptions/{validee.pk}/'), action(validee))
        self.assertContains(self.client.get(f'/e/receptions/{reliquat.pk}/'), action(reliquat))
        self.avenant(cmd)
        self.assertNotContains(self.client.get(f'/e/receptions/{reliquat.pk}/'), action(reliquat))

    def test_avenant_et_annulation_ne_se_proposent_que_sur_une_commande_validee_sans_avenant_en_cours(self):
        self.client.force_login(self.acheteur)
        brouillon = CommandeAchat.objects.create(fournisseur=self.cfao, date=timezone.localdate(), entrepot=self.magasin)
        en_cours = self.commande()
        self.avenant(en_cours)
        for cmd in (brouillon, en_cours):
            fiche = self.client.get(f'/e/commandes-achat/{cmd.pk}/')
            for action in ('avenant', 'annuler'):
                self.assertNotContains(fiche, f'/e/commandes-achat/{cmd.pk}/action/{action}/', msg_prefix=cmd.statut)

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

    def test_le_bon_de_commande_imprimable_omet_une_ligne_ramenee_a_zero(self):
        cmd = self.commande()
        a = self.avenant(cmd)
        self.regler(a, self.b, quantite=0)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        self.client.force_login(self.acheteur)
        page = self.client.get(f'/achats/commande/{cmd.pk}/imprimer/')
        self.assertEqual([l.article for l in page.context['lignes']], [self.a])

    def test_le_bon_de_commande_imprimable_ne_cite_que_les_avenants_approuves(self):
        cmd = self.commande()
        approuve = self.avenant(cmd)
        self.regler(approuve, self.a, quantite=12)
        ap.soumettre(approuve, self.acheteur)
        ap.approuver(approuve, self.direction)
        self.avenant(cmd, motif='En préparation')                     # brouillon : pas encore au bon de commande
        self.client.force_login(self.acheteur)
        page = self.client.get(f'/achats/commande/{cmd.pk}/imprimer/')
        self.assertEqual(list(page.context['avenants']), [approuve])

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


class ProfilsAuNomLong(Base):
    """Un profil se nomme sur 150 caractères (auth.Group) : le circuit figé et les décisions gardent son nom entier. Sous
    PostgreSQL, un champ trop court refuserait la soumission ou la décision ; SQLite ne contrôle pas les longueurs, d'où la
    validation des champs à la fin."""

    def test_un_circuit_de_profils_aux_noms_longs_se_soumet_et_se_decide(self):
        noms = [f'{debut} — engagements supérieurs à 50 millions FCFA'.ljust(150, '.')
                for debut in ('Direction administrative et financière', 'Direction technique', 'Direction générale adjointe')]
        circuit = CircuitApprobation.objects.get(code='AVENANT_COMMANDE')
        circuit.etapes.all().delete()
        approbateurs = []
        for rang, nom in enumerate(noms, 1):
            EtapeCircuit.objects.create(circuit=circuit, rang=rang, role=Group.objects.create(name=nom))
            approbateurs.append(utilisateur(f'approbateur{rang}', nom))
        a = self.avenant(self.commande())
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        for u in approbateurs:
            ap.approuver(AvenantCommande.objects.get(pk=a.pk), u)
        a = AvenantCommande.objects.get(pk=a.pk)
        self.assertEqual((a.statut, a.roles()), ('APPROUVEE', noms))
        decisions = list(a.decisions())
        self.assertEqual([d.role for d in decisions], noms)
        erreurs = []
        for objet, champ in [(a, 'roles_circuit')] + [(d, 'role') for d in decisions]:
            try:
                objet.clean_fields(exclude=[f.name for f in objet._meta.fields if f.name != champ])
            except ValidationError as e:
                erreurs += [f'{champ} : {m}' for m in e.messages]
        self.assertEqual(erreurs, [])


class Relecture(Base):
    """Défauts relevés par la relecture finale du lot 1 : chaque test reproduit l'un d'eux."""

    def annulation(self, cmd, motif='Rupture'):
        av.demander_annulation(cmd, self.acheteur, {'motif': motif})
        return cmd.avenants.get(nature='ANNULATION', statut='SOUMISE')

    def deux_etapes(self):
        c = CircuitApprobation.objects.get(code='AVENANT_COMMANDE')
        c.etapes.all().delete()
        EtapeCircuit.objects.create(circuit=c, rang=1, role=Group.objects.get(name=CDG))
        EtapeCircuit.objects.create(circuit=c, rang=2, role=Group.objects.get(name=DG))

    def test_l_annulation_du_reste_tient_compte_des_receptions_validees_entre_temps(self):
        cmd = self.commande()
        a = self.annulation(cmd)
        self.recevoir(cmd, {self.a: 6, self.b: 0})          # livraison partielle validée avant l'approbation
        ap.approuver(a, self.direction)
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'SOLDEE')
        self.assertEqual([(l.article, l.quantite) for l in cmd.lignes.order_by('id')], [(self.a, 6), (self.b, 0)])
        self.assertEqual(a.lignes.get(article=self.a).quantite, 6)
        self.assertFalse(cmd.receptions.filter(statut='A_RECEVOIR').exists())

    def test_une_annulation_ne_se_reprend_pas_en_brouillon(self):
        a = self.annulation(self.commande())
        with self.assertRaisesMessage(ErreurMetier, 'ne se reprend pas'):
            ap.reprendre(a, self.acheteur)
        self.client.force_login(self.acheteur)
        page = self.client.get(f'/e/avenants-commande/{a.pk}/')
        self.assertNotContains(page, '/action/reprendre/')
        self.assertContains(page, '/action/abandonner/')

    def test_les_lignes_ne_se_modifient_que_sur_un_avenant_en_brouillon_ou_refuse(self):
        """Les lignes d'un avenant soumis, comme celles d'une demande d'annulation, même refusée, ne se modifient plus ;
        celles d'un avenant en brouillon, oui."""
        soumis, brouillon = self.avenant(self.commande()), self.avenant(self.commande())
        self.regler(soumis, self.a, quantite=12)
        ap.soumettre(soumis, self.acheteur)
        refusee = self.annulation(self.commande())
        ap.refuser(refusee, self.direction, {'motif': 'Livraison maintenue'})
        self.client.force_login(self.acheteur)
        for demande, attendu in ((soumis, 403), (refusee, 403), (brouillon, 302)):
            l = demande.lignes.get(article=self.a)
            avant = l.quantite
            donnees = {'quantite': '3', 'prix_unitaire': '1000', 'centre_cout': l.centre_cout_id or ''}
            reponse = self.client.post(f'/e/avenants-commande/{demande.pk}/lignes/lignes/{l.pk}/modifier/', donnees)
            l.refresh_from_db()
            self.assertEqual((reponse.status_code, l.quantite), (attendu, 3 if attendu == 302 else avant),
                             f'{demande.nature} {demande.statut}')

    def test_la_fiche_suit_l_etat_de_chaque_etape_du_circuit(self):
        """En brouillon, les étapes du circuit en vigueur, toutes à venir ; soumise, l'étape en cours attend sa décision
        et les décisions du tour s'affichent."""
        self.deux_etapes()
        a = self.avenant(self.commande())
        self.regler(a, self.a, quantite=12)

        def etats():
            return [(e['rang'], e['role'], e['etat']) for e in ap.etat_circuit(a)]
        self.assertEqual(etats(), [(1, CDG, 'A_VENIR'), (2, DG, 'A_VENIR')])
        ap.soumettre(a, self.acheteur)
        self.assertEqual(etats(), [(1, CDG, 'EN_ATTENTE'), (2, DG, 'A_VENIR')])
        ap.approuver(a, utilisateur('cdg3', CDG))
        self.assertEqual(etats(), [(1, CDG, 'APPROUVEE'), (2, DG, 'EN_ATTENTE')])

    def test_une_demande_abandonnee_libere_la_commande(self):
        cmd = self.commande()
        a = self.avenant(cmd)                                # préparé puis oublié
        self.client.force_login(self.acheteur)
        self.assertEqual(self.client.post(f'/e/avenants-commande/{a.pk}/action/abandonner/').status_code, 302)
        a.refresh_from_db()
        self.assertEqual(a.statut, 'ABANDONNEE')
        b = self.annulation(cmd)                             # la commande accepte une nouvelle demande
        ap.abandonner(b, self.acheteur)                      # soumise, elle s'abandonne tant que rien n'est approuvé
        self.assertEqual(AvenantCommande.objects.get(pk=b.pk).statut, 'ABANDONNEE')
        self.assertContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), '/action/annuler/')

    def test_retirer_une_ligne_de_l_avenant_ne_contourne_pas_le_controle_capex(self):
        from gestion.models import BonCapex
        bon = BonCapex.objects.get()
        dispo = bon.disponible()
        cmd = self.commande([(self.service, 1, (dispo / 2).quantize(D('1'))), (self.service, 1, (dispo / 4).quantize(D('1')))],
                            bon_capex=bon)
        a = self.avenant(cmd)
        premiere, seconde = list(a.lignes.order_by('id'))
        self.client.force_login(self.acheteur)
        self.client.post(f'/e/avenants-commande/{a.pk}/lignes/lignes/{premiere.pk}/supprimer/')
        self.assertFalse(LigneAvenant.objects.filter(pk=premiere.pk).exists())   # la première ligne reste inchangée
        seconde.prix_unitaire = (dispo * D('0.6')).quantize(D('1'))
        seconde.save()
        with self.assertRaisesMessage(ErreurMetier, 'dépasse'):
            ap.soumettre(a, self.acheteur)

    def test_une_hausse_dans_le_disponible_du_bon_capex_passe(self):
        """L'avenant qui augmente l'engagement d'une commande d'investissement passe tant que la hausse tient dans le
        disponible du bon (seul ce qui dépasse est refusé)."""
        from gestion.models import BonCapex
        bon = BonCapex.objects.get()
        dispo = bon.disponible()
        cmd = self.commande([(self.service, 1, (dispo / 2).quantize(D('1')))], bon_capex=bon)
        a = self.avenant(cmd)
        nouveau_prix = (dispo * D('0.9')).quantize(D('1'))
        self.regler(a, self.service, prix_unitaire=nouveau_prix)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        self.assertEqual(cmd.lignes.get().prix_unitaire, nouveau_prix)
        self.assertLess(bon.engage(), bon.dotation)

    def test_une_ligne_nouvelle_compte_pour_son_montant_sur_le_bon_capex(self):
        """Une prestation ajoutée à une commande d'investissement engage quantité × prix : au-delà du disponible du bon,
        l'avenant est refusé."""
        from gestion.models import BonCapex
        bon = BonCapex.objects.get()
        moitie = (bon.disponible() / 2).quantize(D('1'))
        cmd = self.commande([(self.service, 1, moitie)], bon_capex=bon)
        a = self.avenant(cmd)
        LigneAvenant.objects.create(avenant=a, article=self.service, quantite=2, prix_unitaire=moitie)
        with self.assertRaisesMessage(ErreurMetier, f'le disponible du bon {bon.numero}'):
            ap.soumettre(a, self.acheteur)

    def test_une_reduction_reste_possible_sur_un_bon_deja_depasse(self):
        from gestion.models import BonCapex
        bon = BonCapex.objects.get()
        Parametre.objects.filter(cle='CAPEX_DEPASSEMENT').update(valeur='ALERTER')
        self.commande([(self.service, 1, bon.disponible() + 50000)], bon_capex=bon)     # une autre commande dépasse le bon
        cmd = self.commande([(self.service, 1, 10000)], bon_capex=bon)
        Parametre.objects.filter(cle='CAPEX_DEPASSEMENT').update(valeur='BLOQUER')
        ap.approuver(self.annulation(cmd, 'Réduire l\'engagement'), self.direction)
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'ANNULEE')

    def test_une_decision_prise_sur_une_page_perimee_est_refusee(self):
        cmd = self.commande()
        pk = self.annulation(cmd).pk
        vu_par_dg, vu_par_admin = AvenantCommande.objects.get(pk=pk), AvenantCommande.objects.get(pk=pk)
        ap.approuver(vu_par_dg, self.direction)
        with self.assertRaisesMessage(ErreurMetier, 'rechargez'):
            ap.refuser(vu_par_admin, utilisateur('adm', ADMIN), {'motif': 'Non'})
        a = AvenantCommande.objects.get(pk=pk)
        self.assertEqual(a.statut, 'APPROUVEE')
        self.assertFalse(a.decisions().filter(decision='REFUSEE').exists())

    def test_une_approbation_perimee_ne_ramene_pas_la_demande_en_arriere(self):
        self.deux_etapes()
        cmd = self.commande()
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        perimee = AvenantCommande.objects.get(pk=a.pk)          # page ouverte à l'étape 1
        ap.approuver(a, utilisateur('cdg1', CDG))
        ap.approuver(a, self.direction)
        with self.assertRaisesMessage(ErreurMetier, 'rechargez'):
            ap.approuver(perimee, utilisateur('cdg2', CDG))
        a.refresh_from_db()
        self.assertEqual(a.statut, 'APPROUVEE')
        self.assertIsNotNone(a.date_decision)

    def test_qui_soumet_n_approuve_pas(self):
        cmd = self.commande()
        a = self.avenant(cmd)                                # préparé par l'acheteuse
        admin = utilisateur('adm2', ADMIN)
        self.client.force_login(admin)
        l = a.lignes.get(article=self.a)
        self.client.post(f'/e/avenants-commande/{a.pk}/lignes/lignes/{l.pk}/modifier/',
                         {'quantite': '40', 'prix_unitaire': '1000', 'centre_cout': l.centre_cout_id or ''})
        self.client.post(f'/e/avenants-commande/{a.pk}/action/soumettre/')
        a.refresh_from_db()
        self.assertEqual((a.statut, a.soumis_par), ('SOUMISE', admin))
        self.assertFalse(ap.peut_decider(a, admin))
        self.assertEqual(self.client.post(f'/e/avenants-commande/{a.pk}/action/approuver/').status_code, 403)
        self.assertEqual(cmd.lignes.get(article=self.a).quantite, 10)

    def test_les_avenants_ne_se_lisent_que_par_les_roles_concernes(self):
        a = self.avenant(self.commande())
        url = f'/e/avenants-commande/{a.pk}/'
        for role, statut in ((COLLECTE, 403), (COMPTA, 200), (MAGASIN, 200), (CDG, 200), (DG, 200)):
            self.client.force_login(utilisateur(f'lecteur {role}', role))
            self.assertEqual(self.client.get(url).status_code, statut, role)
        self.client.force_login(utilisateur('laborantin', LABO))
        self.assertEqual(self.client.get(url).status_code, 403)
        c = CircuitApprobation.objects.get(code='AVENANT_COMMANDE')
        etape = EtapeCircuit.objects.create(circuit=c, rang=2, role=Group.objects.get(name=LABO))
        self.assertEqual(self.client.get(url).status_code, 200)          # approbateur d'un circuit des commandes
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        etape.delete()
        self.assertEqual(self.client.get(url).status_code, 200)          # une demande en attente l'attend encore

    def test_un_role_retire_des_circuits_garde_les_demandes_qui_l_attendent(self):
        self.deux_etapes()
        a = self.avenant(self.commande())
        self.regler(a, self.a, quantite=12)
        ap.soumettre(a, self.acheteur)
        EtapeCircuit.objects.filter(role__name=CDG).delete()
        self.assertEqual([(l, n) for l, n, _ in ap.taches(utilisateur('cdg9', CDG))], [('Demandes à approuver', 1)])

    def test_le_centre_de_couts_d_une_ligne_de_la_commande_ne_se_change_pas(self):
        cmd = self.commande([(self.service, 1, 1000)])
        a = self.avenant(cmd)
        l = a.lignes.get()
        autre = CentreCout.objects.exclude(pk=l.centre_cout_id).first()
        self.client.force_login(self.acheteur)
        self.client.post(f'/e/avenants-commande/{a.pk}/lignes/lignes/{l.pk}/modifier/',
                         {'quantite': '2', 'prix_unitaire': '1000', 'centre_cout': autre.pk})
        l.refresh_from_db()
        self.assertEqual((l.quantite, l.centre_cout_id), (2, cmd.lignes.get().centre_cout_id))

    def test_un_avenant_ne_gonfle_jamais_une_quantite_de_reception_en_attente(self):
        cmd = self.commande()
        rec = cmd.receptions.get(statut='A_RECEVOIR')       # le magasinier a compté 10 roulements arrivés
        a = self.avenant(cmd)
        self.regler(a, self.a, quantite=15)
        self.regler(a, self.b, quantite=3)
        ap.soumettre(a, self.acheteur)
        ap.approuver(a, self.direction)
        quantites = {lr.ligne.article: (lr.quantite_attendue, lr.quantite_recue) for lr in rec.lignes.select_related('ligne')}
        self.assertEqual(quantites, {self.a: (15, 10), self.b: (3, 3)})

    def test_le_dossier_d_import_montre_les_frais_reellement_ventiles_apres_une_annulation(self):
        from achats.models import FraisApproche
        etranger = Tiers.objects.get(nom='Rubber Machinery Sdn Bhd')
        imp = CommandeAchat.objects.create(fournisseur=etranger, date=timezone.localdate(), entrepot=self.magasin,
                                           devise='USD', taux_change=D('605'))
        LigneCommande.objects.create(commande=imp, article=self.c, quantite=10, prix_unitaire=D('100'))
        s.soumettre_commande(imp)
        s.valider_commande(imp, self.direction)
        d = imp.dossier_import
        d.transitaire, d.facture_transitaire = Tiers.objects.filter(type='TRANSITAIRE').first(), 'T-1'
        d.save()
        FraisApproche.objects.create(dossier=d, nature='TRANSPORT', montant=100000)
        Parametre.objects.filter(cle='PIECES_IMPORT_OBLIGATOIRES').update(valeur='0')
        s.valider_dossier(d)
        lr = imp.receptions.get(statut='A_RECEVOIR').lignes.get()
        lr.quantite_recue = 4
        lr.save()
        s.valider_reception(lr.reception, self.direction)
        ap.approuver(self.annulation(imp), self.direction)
        l = imp.lignes.get()
        self.assertEqual((l.quantite, l.frais_ventiles), (4, 40000))
        # 40 % des frais restent sur la ligne ; coût complet : 4 × 100 USD × 605 + 40 000 F de frais.
        self.assertEqual(d.ventilation()[0][1:], (D('40.00'), 40000, 282000))
        self.client.force_login(self.acheteur)
        page = self.client.get(f'/e/dossiers-import/{d.pk}/')
        self.assertContains(page, 'la part des quantités annulées')
        self.assertEqual((page.context['part_ventilee'], page.context['frais_ventiles']), (D('40.00'), 40000))
        self.assertContains(page, 'Total — 40 % des frais ventilés')
