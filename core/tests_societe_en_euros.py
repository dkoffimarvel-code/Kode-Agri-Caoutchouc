"""Lot 6a (M6-1) : une société dont la comptabilité est tenue en euros, domaine par domaine. Les montants se tiennent au
centime, les messages et les pages portent le symbole €, jamais le franc CFA."""
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from achats import services as acs
from achats.models import CommandeAchat, DemandeAchat, LigneCommande, LigneDemande, Offre
from compta import services as s
from compta.models import FactureClient, FactureFournisseur, LigneFactureClient, PlanPeriodique, Reglement
from core.crud import PAGES, REGISTRE, nombre
from core.fabrique import fdt_en_stock
from core.models import (FAMILLES_STOCK, Article, CategorieArticle, CentreCout, Compte, CompteTresorerie, ConfigurationFNE,
                         Entrepot, ErreurMetier, LigneEcriture, MouvementTresorerie, Parametre, Parcelle, Societe, Tiers, Usine,
                         code_devise_societe, montant_affiche)
from core.tests_devises import passer_en
from core.ecrans import PARC
from frais import services as fs
from frais.models import CategorieFrais, DepenseFrais, NoteFrais, RemboursementFrais
from gestion import services as gs
from immobilisations import services as ims
from immobilisations.models import CategorieImmobilisation, Immobilisation
from maintenance.models import Releve, TempsPasse
from maintenance.tests import utilisateur
from parc import services as pcs
from parc.models import Plein, Vehicule
from planteurs import services as ps
from planteurs.models import CommandeAchatFDT, FactureAchatFDT, LotFDT, PrixApromac, TicketPesee
from rh import missions as rm
from rh import paie
from rh import services as rs
from rh.formules import evaluer
from rh.models import BaremeMission, Bulletin, Contrat, OrdreMission, PeriodePaie, Poste, RubriquePaie
from rh.tests_paie import Base as BasePaie
from ventes import services as vs
from ventes.models import ChargeLogistique, ContratVente, EquivalentConteneur, FactureVente, PrixReferenceCAF, SousContrat

J = date(2026, 3, 10)


def solde(numero, tiers=None):
    qs = LigneEcriture.objects.filter(compte__numero=numero)
    if tiers:
        qs = qs.filter(tiers=tiers)
    t = qs.aggregate(d=Sum('debit'), c=Sum('credit'))
    return (t['d'] or 0) - (t['c'] or 0)


class EnEuros(TestCase):
    """Une installation dont la devise de tenue est l'euro, choisie avant toute écriture."""

    @classmethod
    def setUpTestData(cls):
        passer_en('EUR')
        call_command('initialiser', verbosity=0)
        cls.direction = User.objects.create_superuser('direction', password='x')

    def page(self, url):
        """La page répond, et ne parle jamais de francs CFA."""
        self.client.force_login(self.direction)
        reponse = self.client.get(url)
        self.assertEqual(reponse.status_code, 200, url)
        contenu = reponse.content.decode()
        self.assertNotIn('FCFA', contenu, url)
        self.assertNotRegex(contenu, r'\bF(?:/kg| par k| le kilo)', url)              # « F/kg », « F par kilo »…
        return contenu


class Comptabilite(EnEuros):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.article = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local', devise='EUR')
        cls.etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', devise='USD')
        cls.banque = CompteTresorerie.objects.get(compte__numero='521')

    # Les aides de compta/tests.py (Base.reception, Base.facture), dans la devise de la société.
    def reception(self, quantite=10, prix=1000, fournisseur=None, taux=1, devise='EUR'):
        c = CommandeAchat.objects.create(fournisseur=fournisseur or self.local, date=J, entrepot=self.magasin,
                                         taux_change=taux, devise=devise)
        LigneCommande.objects.create(commande=c, article=self.article, quantite=quantite, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        r = c.receptions.get()
        acs.valider_reception(r)
        return r.lignes.get()

    def facture(self, lr, reference='F1'):
        return s.creer_facture(lr.reception.commande.fournisseur, reference, J, [lr.pk])

    def facture_validee(self):
        f = self.facture(self.reception(quantite=1, prix=D('1234.56')))
        s.valider_facture(f)
        f.refresh_from_db()
        return f

    def facture_en_dollars(self):
        """1 000 USD au cours 0,92345678 € : une dette de 923,46 €."""
        f = self.facture(self.reception(10, 100, self.etranger, taux=D('0.92345678'), devise='USD'), reference='FX')
        f.taux_tva = 0
        f.save()
        s.valider_facture(f)
        f.refresh_from_db()
        return f

    def test_facture_fournisseur_au_centime(self):
        f = self.facture_validee()
        self.assertEqual((f.devise, f.statut), ('EUR', 'VALIDEE'))
        self.assertEqual((f.total_ht(), f.tva(), f.total_ttc()), (D('1234.56'), D('222.22'), D('1456.78')))
        self.assertEqual(solde('4012', self.local), D('-1456.78'))

    def test_reglement_au_centime_dans_la_devise_de_la_societe(self):
        f = self.facture_validee()
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=D('1456.78'))
        s.valider_reglement(r)
        m = MouvementTresorerie.objects.get(compte_tresorerie=self.banque)
        self.assertEqual((m.montant, m.contre_valeur), (D('-1456.78'), D('-1456.78')))
        f.refresh_from_db()
        self.assertEqual(f.statut, 'PAYEE')

    def test_ecart_de_change_en_perte_au_centime(self):
        f = self.facture_en_dollars()
        self.assertEqual((f.devise, f.taux_change), ('USD', D('0.92345678')))
        self.assertEqual(solde('4012', self.etranger), D('-923.46'))
        r = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=1000,
                                     taux_change=D('0.93'))
        message = s.valider_reglement(r)
        r.refresh_from_db()
        self.assertEqual(r.ecart_change, D('-6.54'))
        self.assertTrue(message.endswith('écart de change de -6,54 €.'), message)
        self.assertEqual((solde('4012', self.etranger), solde('676')), (0, D('6.54')))

    def test_controles_de_devise_du_reglement(self):
        f = self.facture_validee()
        en_dollars = Reglement.objects.create(facture_fournisseur=f, date=J, montant=100,
                                              compte_tresorerie=CompteTresorerie.objects.get(code='BQ-USD'))
        with self.assertRaisesMessage(ErreurMetier, 'Le compte de trésorerie doit être en EUR ou dans la devise de la '
                                                    'facture.'):
            s.valider_reglement(en_dollars)
        au_cours = Reglement.objects.create(facture_fournisseur=f, date=J, compte_tresorerie=self.banque, montant=100,
                                            taux_change=D('1.1'))
        with self.assertRaisesMessage(ErreurMetier, 'Une facture en EUR se règle au taux 1.'):
            s.valider_reglement(au_cours)

    def test_un_document_dans_la_devise_de_la_societe_est_au_cours_1(self):
        f = FactureFournisseur.objects.create(fournisseur=self.local, reference='X', date=J, devise='EUR',
                                              taux_change=D('1.5'))
        f.refresh_from_db()
        self.assertEqual(f.taux_change, 1)
        self.assertEqual(FactureFournisseur(fournisseur=self.local).devise, 'EUR')        # défaut : la devise de tenue

    def test_vente_locale_en_euros(self):
        client = Tiers.objects.create(type='CLIENT', nom='Client local', devise='EUR')
        f = FactureClient.objects.create(client=client, date=J, taux_tva=18)
        LigneFactureClient.objects.create(facture=f, libelle='Prestation', quantite=1, prix_unitaire=D('1000.00'),
                                          compte=Compte.objects.filter(numero__startswith='70').first())
        self.assertEqual(f.devise, 'EUR')
        message = s.valider_facture_client(f)
        self.assertIn('1\u202f180 € TTC', message)
        impression = self.page(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertIn('mille cent quatre-vingts euros', impression)

    def test_planning_et_position_de_change(self):
        self.facture_en_dollars()
        flux = [(m, dv, md) for _, _, _, m, dv, md in s.flux_prevus(J) if dv == 'USD']
        self.assertEqual(flux, [(D('923.46'), 'USD', D('1000'))])
        self.page('/compta/planning/')
        position = s.position_change(J)
        self.assertEqual([(p['devise'], p['a_payer']) for p in position], [('USD', D('1000'))])

    def test_abonnement_au_centime(self):
        p = PlanPeriodique.objects.create(type='ABONNEMENT', libelle='Assurance', compte=Compte.objects.get(numero='625'),
                                          montant_total=D('1000.00'), nb_periodes=3, date_debut=J)
        self.assertEqual(p.quote_part(), D('333.33'))

    def test_contre_valeur_de_la_tresorerie(self):
        CompteTresorerie.objects.filter(pk=self.banque.pk).update(solde_initial=D('1000.50'))
        CompteTresorerie.objects.filter(code='BQ-USD').update(solde_initial=D('500'))
        self.assertEqual(CompteTresorerie.objects.get(pk=self.banque.pk).contre_valeur(), D('1000.50'))
        self.assertEqual(CompteTresorerie.objects.get(code='BQ-USD').contre_valeur(), 0)


class Achats(EnEuros):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.article = Article.objects.create(code='A', designation='Article A', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        cls.local = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Local', devise='EUR')
        cls.etranger = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', etranger=True,
                                            devise='USD')

    def test_commande_en_dollars_convertie_au_centime(self):
        c = CommandeAchat.objects.create(fournisseur=self.etranger, date=J, entrepot=self.magasin, devise='USD',
                                         taux_change=D('0.92345678'))
        LigneCommande.objects.create(commande=c, article=self.article, quantite=10, prix_unitaire=100)
        c.refresh_from_db()
        self.assertEqual((c.taux_change, c.total_fcfa()), (D('0.92345678'), D('923.46')))
        sans_devise = CommandeAchat.objects.create(fournisseur=self.local, date=J, entrepot=self.magasin)
        self.assertEqual(sans_devise.devise, 'EUR')                                     # défaut : la devise de tenue
        en_euros = CommandeAchat.objects.create(fournisseur=self.local, date=J, entrepot=self.magasin, devise='EUR',
                                                taux_change=D('1.5'))
        en_euros.refresh_from_db()
        self.assertEqual(en_euros.taux_change, 1)

    def test_comparatif_des_offres_en_euros(self):
        da = DemandeAchat.objects.create(date=J, objet='Besoin', entrepot=self.magasin)
        LigneDemande.objects.create(demande=da, article=self.article, quantite=10)
        acs.soumettre_demande(da)
        acs.approuver_demande(da)
        for fournisseur, devise, cours, prix in ((self.local, 'EUR', D('1.5'), D('95.50')),
                                                 (self.etranger, 'USD', D('0.92345678'), 100)):
            o = Offre.objects.create(demande=da, fournisseur=fournisseur, date=J, devise=devise, taux_change=cours)
            acs.preparer_offre(o)
            o.lignes.update(prix_unitaire=prix)
        self.assertEqual(da.offres.get(fournisseur=self.local).taux_change, 1)        # l'offre en euros est au cours 1
        comparatif = acs.comparatif(da)
        self.assertEqual({o.fournisseur: (t, mieux) for o, t, mieux in comparatif['offres']},
                         {self.local: (D('955.00'), False), self.etranger: (D('923.46'), True)})
        contenu = self.page(f'/achats/comparatif/{da.pk}/')
        self.assertIn('923,46', contenu)

    def test_regularisation_des_stocks_en_euros(self):
        """Le scénario de achats.tests_inventaire.Page.test_regulariser_depuis_la_page, en euros."""
        Parametre.objects.filter(cle=FAMILLES_STOCK['FDT'][0]).update(valeur='INTERMITTENT')
        fdt_en_stock(3000)
        self.client.force_login(self.direction)
        r = self.client.post(reverse('regularisation_stocks'), {'action': 'regulariser', 'date': '2026-03-31'},
                             follow=True)
        self.assertContains(r, 'Fond de tasse (321) 1\u202f050\u202f000 €')
        self.assertNotContains(r, 'FCFA')


class Ventes(TestCase):
    """La démonstration, puis la société passée en euros par une mise à jour directe de la fiche Identité : ce
    contournement du verrou de la devise de tenue est réservé au test."""
    page = EnEuros.page

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        fne = ConfigurationFNE.courante()
        fne.mode = 'DESACTIVEE'
        fne.save()
        Societe.courante()
        Societe.objects.update(devise='EUR')
        cls.direction = User.objects.get(username='admin')

    def declarer(self, sc, poids):
        SousContrat.objects.filter(pk=sc.pk).update(numero_declaration='D-TEST-1', date_declaration=timezone.localdate(),
                                                    poids_declare=poids)
        sc.refresh_from_db()

    def test_un_sous_contrat_dans_la_devise_de_la_societe_est_au_cours_1(self):
        sc = SousContrat.objects.get()
        self.assertEqual(sc.devise(), 'EUR')
        sc.statut = 'EXPEDIE'
        sc.save()
        sc.refresh_from_db()
        self.assertEqual(sc.taux_change, 1)
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = FactureVente.objects.get(sous_contrat=sc)
        self.assertEqual((f.taux_change, f.montant_fcfa), (1, f.montant_devise))

    def test_facture_export_en_dollars_au_centime(self):
        sc = SousContrat.objects.get()
        ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=sc).update(devise='USD')
        sc.statut, sc.taux_change = 'EXPEDIE', D('0.92345678')
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        f = FactureVente.objects.get(sous_contrat=sc)
        self.assertEqual((f.devise, f.taux_change), ('USD', D('0.92345678')))
        attendu = (f.montant_devise * D('0.92345678')).quantize(D('0.01'), ROUND_HALF_UP)
        self.assertEqual(f.montant_fcfa, attendu)
        self.assertNotEqual(attendu % 1, 0)                                              # des centimes
        impression = self.page(f'/ventes/facture/{f.pk}/')
        for texte in (f'Contre-valeur : {nombre(attendu)} € au taux de 0,92345678', 'dollars US'):
            self.assertIn(texte, impression)

    def test_un_sous_contrat_en_dollars_exige_son_cours(self):
        """Aucun cours n'est proposé d'office (la parité du franc CFA n'a pas de sens en euros) : hors de la devise de la
        société, le cours se saisit, et la facture le réclame plutôt que de convertir au hasard."""
        self.assertNotRegex(self.page('/e/sous-contrats/nouveau/'), r'655[.,]957')
        sc = SousContrat.objects.get()
        ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=sc).update(devise='USD')
        SousContrat.objects.filter(pk=sc.pk).update(statut='EXPEDIE', taux_change=None)
        sc.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'Indiquez le cours du sous-contrat : unités de EUR pour 1 USD.'):
            vs.facturer_sous_contrat(sc, data={'date': '2026-03-31'})
        self.assertFalse(FactureVente.objects.filter(sous_contrat=sc).exists())

    def test_parafiscalite_au_centime(self):
        Parametre.objects.filter(cle='PARAFISCALITE_KG').update(valeur='0.0335')
        sc = SousContrat.objects.get()
        self.declarer(sc, D('1000.5'))
        message = vs.generer_parafiscalite(sc)
        p = sc.charges.get(type='PARAFISCALITE')
        self.assertEqual(p.montant, D('33.52'))
        self.assertEqual(message, f'Parafiscalité générée : réception {p.numero} de 33,52 € au compte de {sc.transitaire}.')
        self.assertEqual(p.libelle, '1\u202f000,5 kg déclarés × 0,0335 €')

    def test_dus_au_centime(self):
        Parametre.objects.filter(cle__in=('TS_DOUANE', 'TAUX_AGIOS_TRESOR', 'TAUX_GESTION_CREDIT')).update(valeur='0')
        ChargeLogistique.objects.filter(type='DUS').delete()       # la démonstration a déjà généré le DUS de son sous-contrat
        sc = SousContrat.objects.get()
        self.declarer(sc, D('1000.5'))
        PrixReferenceCAF.objects.update_or_create(mois=timezone.localdate().replace(day=1), defaults={'prix': D('1.25')})
        message = vs.generer_dus(sc)
        dus = sc.charges.get(type='DUS')
        self.assertEqual(dus.montant, D('18.76'))                    # 1,5 % × 1,25 € × 1 000,5 kg = 18,759375 €
        self.assertTrue(dus.libelle.startswith('Déclaration D-TEST-1 : droits 18,76 € (1,5 % × 1,25 €/kg × '
                                               '1\u202f000,5 kg)'), dus.libelle)
        self.assertEqual(message, f'DUS généré : réception {dus.numero} de 18,76 € au compte de {sc.transitaire}.')


class Planteurs(EnEuros):
    def test_achat_de_fond_de_tasse_au_centime(self):
        mois = date(2026, 3, 1)
        PrixApromac.objects.create(mois=mois, prix_usine=D('0.50'), prix_bord_champ=D('0.45'))
        planteur = Tiers.objects.create(type='PLANTEUR', nom='Planteur', rib='CI000')
        Parcelle.objects.create(tiers=planteur, reference='P1', latitude=5, longitude=-3, conforme_eudr=True)
        lot = LotFDT.objects.create(numero='LOT-1', date=mois, usine=Usine.objects.get(code='U01'))
        ticket = TicketPesee.objects.create(numero='TK1', date=mois.replace(day=5), tiers=planteur, lot=lot,
                                            poids_net=1234, lieu_livraison='BORD_CHAMP', statut='CONTROLE')
        ps.valider_ticket(ticket)
        self.assertEqual(CommandeAchatFDT.objects.get(ticket=ticket).montant, D('555.30'))     # 1 234 kg × 0,45 €
        f = ps.generer_receptions_factures(mois, date(2026, 3, 28), date(2026, 3, 28))['factures'][0]
        self.assertEqual(f.montant_livraisons, D('555.30'))
        for url in (f'/planteurs/decompte/{f.pk}/', f'/planteurs/compte/{planteur.pk}/', '/planteurs/encours/'):
            self.page(url)


class Paie(BasePaie):
    """La paie d'une société dont la comptabilité est tenue en euros : rh.tests_paie.Base, la devise choisie avant
    l'installation."""
    page = EnEuros.page
    MARS = date(2026, 3, 1)

    @classmethod
    def setUpTestData(cls):
        passer_en('EUR')
        super().setUpTestData()
        cls.direction = User.objects.create_superuser('direction', password='x')

    def test_bulletin_au_centime(self):
        salarie = self.salarie('Awa Koné', date(2026, 1, 1), D('2345.67'))
        b = paie.calculer(PeriodePaie.objects.get_or_create(mois=self.MARS)[0], salarie)
        lignes = {l.rubrique.code: l.montant for l in b.lignes.all()}
        self.assertEqual((lignes['SAL_BASE'], lignes['CNPS_RETRAITE']), (D('2345.67'), D('147.78')))     # 6,3 % de 2 345,67 €
        montants = list(lignes.values()) + [b.brut, b.cotisations_salariales, b.impot, b.autres_retenues, b.net_a_payer]
        self.assertTrue(all(m == m.quantize(D('0.01')) for m in montants), montants)
        self.assertNotEqual(b.net_a_payer % 1, 0)                                   # le net garde ses centimes
        self.page(reverse('rh-bulletin', args=[b.pk]))

    def test_le_calcul_des_rubriques_se_lit_dans_la_devise(self):
        calculs = {r.code: r.calcul() for r in RubriquePaie.objects.filter(code__in=('PRIM_TRANSPORT', 'CNPS_PF'))}
        self.assertEqual(calculs, {'PRIM_TRANSPORT': '30\u202f000 € par mois',
                                   'CNPS_PF': '5 % de BRUT_COTISABLE, plafonné à 70\u202f000 €'})

    def test_formule_arrondie_aux_decimales_de_la_devise(self):
        self.assertEqual(evaluer('arrondi(x)', {'x': D('1.555')}), D('1.56'))
        self.assertEqual(evaluer('arrondi(x, 0)', {'x': D('1.555')}), 2)
        passer_en('XOF')
        self.assertEqual(evaluer('arrondi(x)', {'x': D('1.555')}), 2)

    def test_paiement_des_salaires_dans_la_devise_de_la_societe(self):
        from rh.ecrans import _comptes_de_paiement
        self.assertEqual({CompteTresorerie.objects.get(pk=pk).devise for pk, _ in _comptes_de_paiement()}, {'EUR'})
        self.salarie('Awa Koné', date(2026, 1, 1), D('2345.67'))
        periode = PeriodePaie.objects.create(mois=self.MARS)
        with mock.patch.object(rs, 'aujourd_hui', return_value=date(2026, 3, 28)):
            paie.preparer(periode, self.rh)
            self.approuver(periode)
            paie.comptabiliser(periode, self.comptable, {'date': '2026-03-30'})
        with self.assertRaisesMessage(ErreurMetier, 'Choisissez le compte de caisse ou de banque en EUR qui paie les salaires.'):
            paie.payer(periode, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-USD').pk})
        message = paie.payer(periode, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-EUR').pk,
                                                       'date': '2026-04-02'})
        self.assertTrue(message.startswith(f'{montant_affiche(periode.net_a_payer())} de salaires payés'), message)

    def test_avance_de_mission_en_euros(self):
        chef = Tiers.objects.create(type='SALARIE', nom='Chef de collecte', utilisateur=User.objects.create_user('chef'))
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné', utilisateur=User.objects.create_user('awa'),
                                   responsable=chef)
        collecte = CentreCout.objects.get(code='COLLECTE')
        rs.activer_contrat(Contrat.objects.create(salarie=awa, type='CDI', date_debut=date(2022, 1, 3), poste=self.poste,
                                                  salaire_base=2000, centre_cout=collecte))
        BaremeMission.objects.create(destination='NATIONAL', duree_min=1, per_diem=100, hebergement=80)
        with mock.patch.object(rs, 'aujourd_hui', return_value=date(2026, 3, 2)):
            mission = OrdreMission.objects.create(
                missionnaire=awa, objet='Tournée de collecte', destination='Aboisso', zone_destination='NATIONAL',
                date_debut=date(2026, 3, 10), date_fin=date(2026, 3, 12), transport='VEHICULE_SERVICE', frais_transport=10,
                avance_demandee=D('150.50'), centre_cout=collecte)
            rm.soumettre(mission, awa.utilisateur)
            rm.approuver(mission, chef.utilisateur)
            message = rm.verser_avance(mission, self.comptable, {'compte_tresorerie': CompteTresorerie.objects.get(code='CAISSE').pk,
                                                                 'date': '2026-03-09'})
        self.assertEqual(message, 'Avance de 150,50 € versée à Awa Koné.')


class NotesDeFrais(EnEuros):
    def test_depense_en_francs_cfa_dans_une_societe_en_euros(self):
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        n = NoteFrais.objects.create(collaborateur=awa, date=date(2026, 3, 10), objet='Mission à Abidjan')
        d = DepenseFrais(note=n, date=date(2026, 3, 10), libelle='Hôtel à Abidjan',
                         categorie=CategorieFrais.objects.get(code='HEBERGEMENT'), devise='XOF', montant_devise=D('65595.70'),
                         taux_change=D('0.00152449'))
        d.full_clean()
        d.save()
        d.refresh_from_db()
        self.assertEqual((d.montant, d.tva_deductible()), (D('100.00'), 0))      # 65 595,70 × 0,00152449 = 99,99998…
        contenu = self.page(f'/e/notes-frais/{n.pk}/')
        for texte in ('65\u202f595,70', 'XOF', '0,00152449'):
            self.assertIn(texte, contenu)


class GestionEtParcs(EnEuros):
    """Contrôle de gestion, immobilisations, maintenance et parc d'une société tenue en euros : les aides des tests de
    chaque application, montants au centime."""

    def test_plein_de_carburant_au_centime(self):
        centre = CentreCout.objects.create(code='VH0001', libelle='Camion de collecte VH0001', type='INDIRECT', unite_oeuvre='km')
        camion = Vehicule.objects.create(
            immatriculation='4521 JK 01', type='CAMION', categorie='COLLECTE', marque='Renault', modele='Kerax 380', capacite=19,
            reservoir=300, consommation_reference=32, usine=Usine.objects.get(code='U01'), centre_cout=centre,
            carburant=Article.objects.get(code='GASOIL'))
        Releve.objects.create(compteur=camion.compteur_principal(), date=date(2026, 2, 1), valeur=84000)
        plein = Plein.objects.create(vehicule=camion, date=date(2026, 2, 15), compteur=84600, quantite=D('45.5'), source='CARTE',
                                     fournisseur=Tiers.objects.create(type='FRAIS_GENERAUX', nom='Petro Ivoire'),
                                     prix_unitaire=D('1.789'), complet=True, carte='PI-0042')
        message = pcs.valider_plein(plein, utilisateur('parc', PARC))
        plein.refresh_from_db()
        self.assertEqual(plein.montant, D('81.40'))                                  # 45,5 × 1,789 = 81,3995
        self.assertTrue(message.startswith(f'Plein {plein.numero} validé : 45,5 L, 81,40 €.'), message)

    def test_dotation_au_centime(self):
        i = Immobilisation.objects.create(designation='Séchoir 3', categorie=CategorieImmobilisation.objects.get(code='MATERIEL'),
                                          valeur=D('12345.67'), duree=5, date_acquisition=date(2026, 1, 1))
        ims.mettre_en_service(i, None, {'date': '2026-01-01'})
        montants = list(i.echeances.order_by('date').values_list('montant', flat=True))
        self.assertEqual((len(montants), montants[0], sum(montants)), (60, D('205.76'), D('12345.67')))

    def test_main_d_oeuvre_au_centime(self):
        self.assertEqual(TempsPasse(heures=D('2.5'), taux_horaire=D('37.35')).cout(), D('93.38'))     # 93,375

    def test_tresorerie_nette_en_euros(self):
        CompteTresorerie.objects.filter(compte__numero='521').update(solde_initial=D('1000.50'))
        self.assertEqual(gs.tresorerie_nette(date(2026, 3, 31)), D('1000.50'))
        self.page('/gestion/tresorerie/')

    def test_indicateurs_en_euros(self):
        contenu = self.page('/gestion/')
        self.assertIn('€/kg', contenu)
        self.assertNotIn('F/kg', contenu)
        self.assertNotIn('F par kilo', contenu)
        self.assertIn('en € par kilo', self.page('/gestion/couts/'))


class Recette(TestCase):
    """§ 5.7 — critère d'acceptation : la démonstration installée dans une société tenue en euros, la devise choisie
    avant l'installation. Les sept parcours s'y jouent au centime, et aucun écran ne parle de francs CFA."""
    page = EnEuros.page

    @classmethod
    def setUpTestData(cls):
        passer_en('EUR')
        call_command('initialiser', demo=True, verbosity=0)
        cls.direction = User.objects.get(username='admin')
        cls.jour = timezone.localdate()
        cls.banque = CompteTresorerie.objects.get(compte__numero='521')
        cls.article = Article.objects.create(code='RECETTE', designation='Article de la recette', categorie='FG', unite='u',
                                             famille=CategorieArticle.objects.get(code='PIECES'))
        # Le fournisseur en dollars de la démonstration est étranger : ses commandes passent par un dossier d'import.
        cls.en_dollars = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur en dollars', devise='USD')

    def assertAuCentime(self, *pieces):
        """Aucune ligne des écritures de ces pièces n'est un multiple de 1 € : leurs montants de départ ont des centimes."""
        montants = [l.debit or l.credit for l in LigneEcriture.objects.filter(ecriture__piece__in=pieces)]
        self.assertTrue(montants, pieces)
        self.assertEqual([m for m in montants if m % 1 == 0], [], pieces)

    def facture_fournisseur(self, fournisseur, prix, devise=None, taux=1, tva=None, reference='RECETTE-1'):
        """Une facture fournisseur validée, d'une commande d'une ligne reçue au magasin de l'usine 1."""
        c = CommandeAchat.objects.create(fournisseur=fournisseur, date=self.jour, entrepot=Entrepot.objects.get(code='U01-MAGA'),
                                         devise=devise or code_devise_societe(), taux_change=taux)
        LigneCommande.objects.create(commande=c, article=self.article, quantite=1, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c, self.direction)
        r = c.receptions.get()
        acs.valider_reception(r)
        f = s.creer_facture(fournisseur, reference, self.jour, [r.lignes.get().pk])
        if tva is not None:
            f.taux_tva = tva
            f.save()
        s.valider_facture(f)
        f.refresh_from_db()
        return f

    def test_la_demonstration_s_installe_en_euros(self):
        societe = Societe.courante()
        self.assertEqual((societe.devise_id, code_devise_societe()), ('EUR', 'EUR'))
        self.assertTrue(societe.verrou_devise().startswith('La comptabilité est tenue en EUR depuis'))
        locaux = CompteTresorerie.objects.filter(compte__numero__in=('521', '571', '5215'))
        self.assertEqual(sorted(locaux.values_list('code', 'devise')), [('BQ-EUR', 'EUR'), ('CAISSE', 'EUR'), ('MOMO', 'EUR')])
        self.assertFalse(Tiers.objects.filter(devise='XOF').exists())          # les tiers locaux sont dans la devise de tenue

    def test_aucun_ecran_ne_montre_le_franc_cfa(self):
        """Le parcours de core.tests.test_tous_les_ecrans_s_affichent, les pages hors registre et les impressions. Seul
        l'écran du référentiel des devises nomme le franc CFA : XOF et XAF y figurent avec leur symbole."""
        sc = SousContrat.objects.get()
        sc.statut = 'EXPEDIE'
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': self.jour.isoformat()})
        facture_client = FactureClient.objects.filter(statut='VALIDEE').first()
        avoir = s.nouvel_avoir(facture_client, 'REFACTION', 'Réclamation du client', self.jour)
        s.valider_avoir(avoir)
        eq = EquivalentConteneur.objects.first()
        decompte = FactureAchatFDT.objects.filter(statut='VALIDEE').exclude(tiers__mode_reglement='VIREMENT').first()
        ordre = ps.generer_ordre_paiement(decompte.date, decompte.date, decompte.tiers.mode_reglement, self.jour)
        urls = ['/', '/tracabilite/', '/planteurs/import/', '/planteurs/generation/', '/planteurs/paiements/',
                '/planteurs/encours/', f'/planteurs/compte/{Tiers.objects.get(nom__startswith="Kouassi").pk}/',
                f'/ventes/transit/{sc.pk}/', f'/ventes/certificat/{eq.pk}/', f'/ventes/bordereau/{eq.pk}/',
                f'/ventes/facture/{FactureVente.objects.get(sous_contrat=sc).pk}/',
                f'/compta/facture-client/{facture_client.pk}/imprimer/', f'/compta/facture-client/{facture_client.pk}/livraison/',
                f'/compta/avoir/{avoir.pk}/imprimer/', reverse('rh-bulletin', args=[Bulletin.objects.first().pk]),
                f'/planteurs/decompte/{decompte.pk}/', f'/planteurs/bordereau/{ordre.pk}/',
                f'/achats/commande/{CommandeAchat.objects.first().pk}/imprimer/']
        urls += [reverse(nom_url) for _, _, nom_url, _ in PAGES]
        demande = type('R', (), {'user': self.direction, 'GET': {}})()
        for r in REGISTRE.values():
            urls.append(r.url())
            obj = r.queryset(demande).first()
            if obj:
                urls.append(r.url(obj))
                if r.champs_pour(obj) and r.modifiable(obj):
                    urls.append(f'/e/{r.slug}/{obj.pk}/modifier/')
            if r.creation and r.champs:
                urls.append(f'/e/{r.slug}/nouveau/')
        for url in dict.fromkeys(urls):
            with self.subTest(url=url):
                if url.startswith('/e/devises/'):
                    self.client.force_login(self.direction)
                    self.assertEqual(self.client.get(url).status_code, 200, url)
                else:
                    self.page(url)

    def test_parcours_tresorerie_et_reglements(self):
        f = self.facture_fournisseur(Tiers.objects.get(nom='CFAO Équipement'), D('1234.56'))
        avant = self.banque.solde()
        r = Reglement.objects.create(facture_fournisseur=f, date=self.jour, compte_tresorerie=self.banque, montant=D('1456.78'))
        s.valider_reglement(r)
        m = MouvementTresorerie.objects.filter(compte_tresorerie=self.banque).latest('id')
        self.assertEqual((m.montant, m.contre_valeur), (D('-1456.78'), D('-1456.78')))
        self.assertEqual(self.banque.solde() - avant, D('-1456.78'))
        f.refresh_from_db()
        self.assertEqual(f.statut, 'PAYEE')
        self.assertAuCentime(f.numero, r.numero)
        self.page(f'/e/tresorerie/{self.banque.pk}/')

    def test_parcours_facture_export_en_dollars(self):
        """La facture au cours du sous-contrat, l'encaissement sur la banque en euros au cours du jour : l'écart de change
        au centime."""
        sc = SousContrat.objects.get()
        ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=sc).update(devise='USD')
        sc.statut, sc.taux_change = 'EXPEDIE', D('0.92345678')
        sc.save()
        vs.facturer_sous_contrat(sc, data={'date': self.jour.isoformat()})
        f = FactureVente.objects.get(sous_contrat=sc)
        attendu = (f.montant_devise * D('0.92345678')).quantize(D('0.01'), ROUND_HALF_UP)
        self.assertEqual((f.devise, f.taux_change, f.montant_fcfa), ('USD', D('0.92345678'), attendu))
        self.assertNotEqual(attendu % 1, 0)
        r = Reglement.objects.create(facture_vente=f, date=self.jour, compte_tresorerie=self.banque, montant=f.montant_devise,
                                     taux_change=D('0.93'))
        s.valider_reglement(r)
        r.refresh_from_db()
        ecart = (f.montant_devise * D('0.93')).quantize(D('0.01'), ROUND_HALF_UP) - attendu
        self.assertEqual(r.ecart_change, ecart)
        self.assertNotEqual(ecart % 1, 0)
        self.assertTrue(f.soldee())
        self.assertAuCentime(f.numero, r.numero)
        impression = self.page(f'/ventes/facture/{f.pk}/')
        for texte in (f'Contre-valeur : {nombre(attendu)} € au taux de 0,92345678', 'dollars US'):
            self.assertIn(texte, impression)

    def test_parcours_facture_fournisseur(self):
        f = self.facture_fournisseur(Tiers.objects.get(nom='CFAO Équipement'), D('1234.56'))
        self.assertEqual((f.devise, f.taux_change, f.statut), ('EUR', 1, 'VALIDEE'))
        self.assertEqual((f.total_ht(), f.tva(), f.total_ttc()), (D('1234.56'), D('222.22'), D('1456.78')))
        en_dollars = self.facture_fournisseur(self.en_dollars, D('1000'), devise='USD', taux=D('0.92345678'), tva=0,
                                              reference='RECETTE-USD')
        self.assertEqual((en_dollars.devise, en_dollars.total_ttc()), ('USD', D('1000')))
        self.assertEqual(LigneEcriture.objects.filter(ecriture__piece=en_dollars.numero).aggregate(t=Sum('debit'))['t'],
                         D('923.46'))
        self.assertAuCentime(f.numero, en_dollars.numero)
        self.page(f'/e/factures-fournisseurs/{f.pk}/')

    def test_parcours_note_de_frais_en_xof(self):
        """65 600 XOF au cours de 0,00152449 € : 100,01 €, comptabilisés puis remboursés par la banque."""
        Parametre.objects.filter(cle='NDF_PIECES_OBLIGATOIRES').update(valeur='0')
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        n = NoteFrais.objects.create(collaborateur=awa, date=self.jour, objet='Mission à Abidjan')
        d = DepenseFrais(note=n, date=self.jour, libelle='Hôtel à Abidjan', categorie=CategorieFrais.objects.get(code='HEBERGEMENT'),
                         devise='XOF', montant_devise=D('65600'), taux_change=D('0.00152449'))
        d.full_clean()
        d.save()
        self.assertEqual((d.montant, d.tva_deductible()), (D('100.01'), 0))
        fs.soumettre(n)
        fs.approuver(n)
        self.assertTrue(fs.comptabiliser(n).endswith('100,01 € sont dus à Awa Koné.'))
        r = RemboursementFrais.objects.create(collaborateur=awa, date=self.jour, mode='VIREMENT', compte_tresorerie=self.banque)
        fs.rattacher_notes(r)
        self.assertEqual(fs.valider_remboursement(r), '100,01 € remboursés à Awa Koné pour 1 note(s).')
        self.assertAuCentime(n.numero)
        contenu = self.page(f'/e/notes-frais/{n.pk}/')
        for texte in ('65\u202f600', 'XOF', '0,00152449', '100,01'):
            self.assertIn(texte, contenu)

    def test_parcours_bulletin_de_paie(self):
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        rs.activer_contrat(Contrat.objects.create(salarie=awa, type='CDI', date_debut=self.jour.replace(month=1, day=1),
                                                  poste=Poste.objects.first(), salaire_base=D('2345.67')))
        periode = PeriodePaie.objects.get_or_create(mois=self.jour.replace(day=1))[0]
        b = paie.calculer(periode, awa)
        lignes = {l.rubrique.code: l.montant for l in b.lignes.all()}
        self.assertEqual((lignes['SAL_BASE'], lignes['CNPS_RETRAITE']), (D('2345.67'), D('147.78')))     # 6,3 % de 2 345,67 €
        montants = list(lignes.values()) + [b.brut, b.cotisations_salariales, b.impot, b.autres_retenues, b.net_a_payer]
        self.assertTrue(all(m == m.quantize(D('0.01')) for m in montants), montants)
        self.assertNotEqual(b.net_a_payer % 1, 0)
        impression = self.page(reverse('rh-bulletin', args=[b.pk]))
        for texte in ('2\u202f345,67', '147,78', nombre(b.net_a_payer)):
            self.assertIn(texte, impression)

    def test_parcours_planning_de_tresorerie(self):
        """Une facture de 1 000 USD au cours de 0,92345678 € : 923,46 € à payer au planning et dans la position de change."""
        position = {p['devise']: p['a_payer'] for p in s.position_change(self.jour)}
        avant = Counter(s.flux_prevus(self.jour))
        f = self.facture_fournisseur(self.en_dollars, D('1000'), devise='USD', taux=D('0.92345678'), tva=0,
                                     reference='RECETTE-USD')
        nouveaux = Counter(s.flux_prevus(self.jour)) - avant
        self.assertEqual([(m, dv, md) for *_, m, dv, md in nouveaux.elements()], [(D('923.46'), 'USD', D('1000'))])
        apres = {p['devise']: p['a_payer'] for p in s.position_change(self.jour)}
        self.assertEqual(apres['USD'] - position.get('USD', 0), D('1000'))
        self.assertAuCentime(f.numero)
        self.page('/compta/planning/')

    def test_parcours_impression_en_lettres(self):
        acheteur = Tiers.objects.get(nom='Plastiques et Semelles du Sud')
        f = FactureClient.objects.create(client=acheteur, date=self.jour, taux_tva=18)
        LigneFactureClient.objects.create(facture=f, libelle='Prestation', quantite=1, prix_unitaire=D('1234.56'),
                                          compte=Compte.objects.filter(numero__startswith='70').first())
        self.assertEqual(f.devise, 'EUR')
        self.assertIn('1\u202f456,78 € TTC', s.valider_facture_client(f))
        impression = self.page(f'/compta/facture-client/{f.pk}/imprimer/')
        self.assertIn('mille quatre cent cinquante-six euros et soixante-dix-huit centimes', impression)
        self.assertAuCentime(f.numero)
