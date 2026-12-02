"""Tests du lot 5 (M2-2) : inventaire permanent ou intermittent par famille de stock — achats stockés, fond de tasse,
produits finis ; valeur de référence, régularisation et changement de mode."""
import importlib
from datetime import date, timedelta
from decimal import Decimal as D

from django.apps import apps
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from compta import services as cs
from compta.models import FactureClient
from core.models import (FAMILLES_STOCK, Article, CategorieArticle, CentreCout, Compte, ConfigurationFNE, Ecriture,
                         EcritureAnalytique, Entrepot, ErreurMetier, Historique, LigneEcriture, MouvementStock, Parametre,
                         RegleComptable, Tiers, Usine, ZoneCollecte, comptabiliser_stock, ecrire, entrepot, famille_stock,
                         mode_inventaire, mouvement, stock)
from core.fabrique import colis_en_stock, fdt_en_stock
from core.ecrans import ADMIN, COMPTA, MAGASIN
from planteurs.models import TypePrime
from production import services as prs
from gestion import services as gs
from production.models import CentreCharge, Colis, OFProduction
from . import inventaire as inv
from . import services as acs
from .models import CommandeAchat, LigneCommande, LigneSortie, SortieStock

J, FIN = date(2026, 3, 10), date(2026, 3, 31)


def jour(n):
    return date(2026, 3, n)


class Base(TestCase):
    """Référentiel de base ; FNE désactivée ; un seul centre de charge coûte 50 000 F la tonne de TSR."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        fne = ConfigurationFNE.courante()
        fne.mode = 'DESACTIVEE'
        fne.save()
        cls.usine = Usine.objects.get(code='U01')
        CentreCharge.objects.update(temps_par_tonne=0)
        CentreCharge.objects.filter(pk=CentreCharge.objects.filter(usine=cls.usine).first().pk).update(
            unite_cout='QUANTITE', cout_direct=0, pct_indirect=0, frais_generaux=50000)
        cls.acheteur = Tiers.objects.create(type='CLIENT', nom='Acheteur local', devise='XOF')
        cls.fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Fournisseur local')
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.pneu = Article.objects.create(code='PNEU', designation='Pneu', categorie='FG', unite='u',
                                          famille=CategorieArticle.objects.get(code='PIECES'))

    def regler(self, famille, mode):
        Parametre.objects.filter(cle=FAMILLES_STOCK[famille][0]).update(valeur=mode)

    def solde(self, numero, d=None):
        """Solde débiteur (débit − crédit) du compte, toutes écritures datées au plus tard à d."""
        lignes = LigneEcriture.objects.filter(compte__numero=numero)
        if d:
            lignes = lignes.filter(ecriture__date__lte=d)
        r = lignes.aggregate(d=Sum('debit'), c=Sum('credit'))
        return (r['d'] or 0) - (r['c'] or 0)

    def analytique(self, champ, **filtres):
        """Solde du journal analytique par valeur d'un axe (None si l'axe est vide)."""
        return {cle: montant for cle, montant in EcritureAnalytique.objects.filter(**filtres).values_list(champ)
                .annotate(m=Sum('montant')).order_by(champ)}

    def vendre(self, colis, d, prix=1000):
        f = FactureClient.objects.create(client=self.acheteur, date=d)
        cs.ajouter_colis(f, [colis.pk], prix)
        cs.valider_facture_client(f)
        return f

    def retourner(self, facture, d):
        a = cs.nouvel_avoir(facture, 'RETOUR', 'Retour du client', d)
        cs.valider_avoir(a)
        return a

    def recevoir(self, quantite, prix, d):
        c = CommandeAchat.objects.create(fournisseur=self.fournisseur, date=d, entrepot=self.magasin)
        LigneCommande.objects.create(commande=c, article=self.pneu, quantite=quantite, prix_unitaire=prix)
        acs.soumettre_commande(c)
        acs.valider_commande(c)
        acs.valider_reception(c.receptions.get())

    def sortir(self, quantite, d):
        so = SortieStock.objects.create(date=d, entrepot=self.magasin, centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        LigneSortie.objects.create(sortie=so, article=self.pneu, quantite=quantite)
        acs.valider_sortie(so)

    def ligne(self, famille, d, compte=None):
        """Ligne de l'état de régularisation à la date d (achats stockés : celle du compte de stock indiqué)."""
        return next(l for l in inv.etat_regularisation(d)
                    if l['famille'] == famille and (compte is None or l['compte_stock'].numero == compte))


class Familles(Base):
    def test_un_mode_par_famille(self):
        self.assertEqual({f: mode_inventaire(f) for f in FAMILLES_STOCK},
                         {'ACHATS': 'PERMANENT', 'FDT': 'PERMANENT', 'PF': 'PERMANENT'})
        self.regler('FDT', 'intermittent')
        self.assertEqual((mode_inventaire('FDT'), mode_inventaire('PF')), ('INTERMITTENT', 'PERMANENT'))
        self.assertTrue(acs.permanent())
        self.regler('ACHATS', 'INTERMITTENT')
        self.assertFalse(acs.permanent())

    def test_famille_d_un_article(self):
        a = Article.objects.get
        self.assertEqual([famille_stock(a(code=c)) for c in ('FDT', 'TSR', 'TSR10', 'OFFSPECS')], ['FDT', 'PF', 'PF', 'PF'])
        self.assertEqual(famille_stock(self.pneu), 'ACHATS')
        service = Article.objects.create(code='SRV', designation='Travaux', categorie='FG', unite='u',
                                         famille=CategorieArticle.objects.get(code='TRAVAUX'))
        self.assertIsNone(famille_stock(service))

    def test_le_mouvement_garde_le_mode_de_sa_famille(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'T-1', 'Essai')
        pf = mouvement(J, 'TSR10', entrepot('PF', self.usine), 1260, 735000, 'T-1', 'Essai')
        force = mouvement(J, 'FDT', entrepot('FDT', self.usine), -10, -3500, 'T-1', 'Essai', mode='PERMANENT')
        self.assertEqual([m.mode for m in (fdt, pf, force)], ['INTERMITTENT', 'PERMANENT', 'PERMANENT'])

    def test_le_parametre_refuse_une_autre_valeur(self):
        p = Parametre.objects.get(cle='MODE_INVENTAIRE_PF')
        p.valeur = 'PERIODIQUE'
        with self.assertRaises(ValidationError):
            p.full_clean()
        p.valeur = 'Intermittent'
        p.full_clean()
        Parametre.objects.get(cle='DRC_REFERENCE').full_clean()         # les autres clés ne sont pas concernées

    def test_l_ecran_des_parametres_n_edite_plus_les_modes(self):
        self.client.force_login(User.objects.create_superuser('admin5', password='x'))
        for cle, attendu in (('MODE_INVENTAIRE', 302), ('MODE_INVENTAIRE_FDT', 302), ('MODE_INVENTAIRE_PF', 302),
                             ('DRC_REFERENCE', 200)):
            p = Parametre.objects.get(cle=cle)
            self.assertEqual(self.client.get(reverse('modifier', args=['parametres', p.pk])).status_code, attendu, cle)

    def test_initialiser_cree_le_referentiel(self):
        achat, regul = (RegleComptable.objects.get(evenement=e) for e in ('ACHAT_FDT', 'REGULARISATION_STOCK'))
        self.assertEqual((achat.journal, achat.compte_debit.numero, achat.compte_credit), (None, '6021', None))
        self.assertEqual((regul.journal.code, regul.compte_debit, regul.compte_credit), ('OD', None, None))
        self.assertEqual(Compte.objects.get(numero='6021').activite, 'ACHAT_FDT')
        self.assertEqual(set(Parametre.objects.filter(cle__startswith='MODE_INVENTAIRE').values_list('cle', 'valeur')),
                         {('MODE_INVENTAIRE', 'PERMANENT'), ('MODE_INVENTAIRE_FDT', 'PERMANENT'),
                          ('MODE_INVENTAIRE_PF', 'PERMANENT')})

    def test_migration_des_mouvements_existants(self):
        """Les mouvements existants prennent PERMANENT ; ceux des achats stockés, la valeur de MODE_INVENTAIRE."""
        self.regler('ACHATS', 'INTERMITTENT')
        achat = mouvement(J, self.pneu, self.magasin, 2, 2000, 'R-1', 'Réception', mode='PERMANENT')
        fdt = mouvement(J, 'FDT', entrepot('FDT', self.usine), 10, 3500, 'R-2', 'Réception', mode='PERMANENT')
        importlib.import_module('core.migrations.0020_modes_inventaire').remplir_modes(apps, None)
        achat.refresh_from_db()
        fdt.refresh_from_db()
        self.assertEqual((achat.mode, fdt.mode), ('INTERMITTENT', 'PERMANENT'))


class Ecritures(Base):
    def lignes(self, piece):
        return sorted(EcritureAnalytique.objects.filter(piece=piece).values_list(
            'origine', 'activite', 'centre_cout__code', 'usine__code', 'quantite', 'montant'), key=repr)

    def test_permanent_passe_l_ecriture_de_la_regle(self):
        axes = {'usine': self.usine}
        comptabiliser_stock('CONSO_FDT', 'PERMANENT', J, 'Consommation', 1000, piece='P-1',
                            analytique_debit={**axes, 'quantite': 10}, analytique_credit={**axes, 'quantite': -10})
        self.assertEqual((self.solde('6032'), self.solde('321')), (1000, -1000))

    def test_intermittent_deverse_les_memes_lignes_analytiques(self):
        axes = {'usine': self.usine}
        for mode, piece in (('PERMANENT', 'P-1'), ('INTERMITTENT', 'P-2')):
            comptabiliser_stock('CONSO_FDT', mode, J, 'Consommation', 1000, piece=piece,
                                analytique_debit={**axes, 'quantite': 10}, analytique_credit={**axes, 'quantite': -10})
        self.assertEqual(self.lignes('P-2'), self.lignes('P-1'))
        self.assertFalse(Ecriture.objects.filter(piece='P-2').exists())
        directs = EcritureAnalytique.objects.filter(piece='P-2')
        self.assertEqual({(e.compte.numero, e.deversement_direct) for e in directs}, {('6032', True)})

    def test_intermittent_ventile_par_grade(self):
        tsr10, offspecs = Article.objects.get(code='TSR10'), Article.objects.get(code='OFFSPECS')
        parts = [{'grade': tsr10, 'usine': self.usine, 'part': 2, 'quantite': 2520},
                 {'grade': offspecs, 'usine': self.usine, 'part': 1, 'quantite': 1260}]
        comptabiliser_stock('ENTREE_PF', 'INTERMITTENT', J, 'Production', D('1000.01'), piece='P-3',
                            analytique_debit=parts, analytique_credit=parts)
        self.assertEqual(self.analytique('centre_cout__code', piece='P-3'), {None: D('-1000.01'), 'STK-PF': D('1000.01')})
        self.assertEqual(self.analytique('grade__code', piece='P-3', activite='STOCK_PF'),
                         {'OFFSPECS': D('-333.34'), 'TSR10': D('-666.67')})

    def test_intermittent_montant_negatif_ou_nul(self):
        self.assertEqual(comptabiliser_stock('SORTIE_PF', 'INTERMITTENT', J, 'Retour', 0, piece='P-4'), [])
        comptabiliser_stock('SORTIE_PF', 'INTERMITTENT', J, 'Retour', -500, piece='P-5')
        self.assertEqual(self.analytique('activite', piece='P-5'), {'': 500, 'STOCK_PF': -500})

    def test_intermittent_refuse_une_periode_verrouillee(self):
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            comptabiliser_stock('CONSO_FDT', 'INTERMITTENT', J, 'Consommation', 1000, piece='P-6')
        self.assertFalse(EcritureAnalytique.objects.filter(piece='P-6').exists())

    def test_intermittent_exige_un_centre_de_stock(self):
        """Sans centre de stock, la valeur en attente tomberait dans l'activité du compte et la consommation s'annulerait."""
        RegleComptable.objects.filter(evenement='CONSO_FDT').update(centre_credit=None)
        with self.assertRaises(ErreurMetier):
            comptabiliser_stock('CONSO_FDT', 'INTERMITTENT', J, 'Consommation', 1000, piece='P-7')
        self.assertFalse(EcritureAnalytique.objects.filter(piece='P-7').exists())


class FondDeTasse(Base):
    def test_reception_et_prime_au_compte_d_achat(self):
        self.regler('FDT', 'INTERMITTENT')
        TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
        zone = ZoneCollecte.objects.create(code='ZT', libelle='Zone du test')
        fdt_en_stock(3000, zone=zone)                     # 1 050 000 F reçus le 5 mars, 15 000 F de primes le 28
        self.assertEqual((self.solde('6021'), self.solde('321')), (1065000, 0))
        self.assertEqual(self.analytique('origine', centre_cout__code='STK-FDT', zone=zone, compte__numero='6021'),
                         {'PRIME_FDT': 15000, 'RECEPTION_FDT': 1050000})
        self.assertEqual(set(MouvementStock.objects.values_list('mode', flat=True)), {'INTERMITTENT'})

    def test_consommation_par_deversement(self):
        self.regler('FDT', 'INTERMITTENT')
        colis_en_stock({})                                 # 2 100 kg consommés : 735 000 F
        conso = EcritureAnalytique.objects.filter(origine='CONSO_FDT')
        self.assertFalse(LigneEcriture.objects.filter(compte__numero__in=('321', '6032')).exists())
        self.assertEqual(self.analytique('activite', origine='CONSO_FDT'), {'': -735000, 'ACHAT_FDT': 735000})
        quantites = {centre: q for centre, _, q in conso.order_by().values_list('centre_cout__code', 'activite')
                     .annotate(q=Sum('quantite'))}
        self.assertEqual(quantites, {'STK-FDT': -2100, None: 2100})          # −2 100 kg en stock, +2 100 kg consommés
        self.assertEqual({(e.compte.numero, e.deversement_direct) for e in conso}, {('6032', True)})


class ProduitsFinis(Base):
    def test_colis_vendu_avant_la_cloture_est_complete_a_la_cloture(self):
        a, b = colis_en_stock({}, {})
        self.vendre(a, jour(10))
        self.assertEqual(self.solde('361'), -735000)              # sorti à sa valeur de matière, OF ouvert
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        a.of.refresh_from_db()
        a.refresh_from_db()
        self.assertEqual((a.of.date_cloture, a.cout_revient), (jour(20), 798000))
        # Entrée 1 596 000, sortie de a 735 000 puis complément 63 000 : reste b, au coût complet.
        self.assertEqual((self.solde('361'), self.solde('736')), (798000, -798000))
        complement = EcritureAnalytique.objects.get(origine='SORTIE_PF', piece=a.of.numero, activite='STOCK_PF')
        self.assertEqual((complement.montant, complement.quantite, complement.grade.code), (63000, 0, 'TSR10'))

    def test_retour_apres_la_cloture_au_cout_complet(self):
        a, b = colis_en_stock({}, {})
        f = self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        self.retourner(f, jour(25))
        self.assertEqual(stock(colis=a), (1260, 798000))           # revenu à son coût complet, opératoire compris
        self.assertEqual(self.solde('361'), 1596000)

    def test_date_de_cloture_controlee(self):
        """Ni avant la déclaration du dernier colis (le 1er mars), ni dans une période verrouillée ; le jour même de la
        déclaration, oui."""
        (c,) = colis_en_stock({})
        refus = 'La date de clôture ne peut précéder la déclaration du dernier colis (01/03/2026).'
        with self.assertRaisesMessage(ErreurMetier, refus):
            prs.cloturer_of(c.of, data={'date': '2026-02-27'})
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            prs.cloturer_of(c.of, data={'date': '2026-03-20'})       # période verrouillée
        c.of.refresh_from_db()
        self.assertEqual((c.of.statut, c.of.date_cloture), ('LANCE', None))
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='')
        try:
            prs.cloturer_of(c.of, data={'date': '2026-03-01'})
        except ErreurMetier as e:
            self.fail(f'La clôture le jour même de la déclaration est refusée : {e}')
        c.of.refresh_from_db()
        self.assertEqual((c.of.statut, c.of.date_cloture), ('CLOTURE', date(2026, 3, 1)))

    def test_un_colis_d_essai_ne_touche_jamais_le_stock_comptable(self):
        (c,) = colis_en_stock({}, essai=True)
        prs.cloturer_of(c.of, data={'date': '2026-03-20'})
        f = self.vendre(c, jour(25))
        self.retourner(f, jour(26))
        self.assertFalse(EcritureAnalytique.objects.filter(origine__in=('ENTREE_PF', 'SORTIE_PF')).exists())
        self.assertEqual(self.solde('361'), 0)
        self.assertEqual(stock(colis=c), (1260, 735000))           # revenu au stock physique

    def test_migration_de_la_date_de_cloture(self):
        (a,), (e,) = colis_en_stock({}), colis_en_stock({}, essai=True)
        for of in (a.of, e.of):
            prs.cloturer_of(of, data={'date': '2026-03-20'})
        OFProduction.objects.update(date_cloture=None)
        importlib.import_module('production.migrations.0002_date_cloture').remplir_dates(apps, None)
        a.of.refresh_from_db()
        e.of.refresh_from_db()
        # Un OF d'essai n'a pas d'entrée en stock : sa date vient de l'historique « Clôture », daté du jour du test.
        self.assertEqual((a.of.date_cloture, e.of.date_cloture), (jour(20), timezone.localdate()))


class ProduitsFinisIntermittent(Base):
    def test_cloture_et_ventes_sans_ecriture_generale(self):
        self.regler('PF', 'INTERMITTENT')
        a, b, c = colis_en_stock({}, {}, {})                 # 2 394 000 F de coût complet, 798 000 F par colis
        self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        self.vendre(b, jour(25))
        self.assertFalse(LigneEcriture.objects.filter(compte__numero__in=('361', '736')).exists())
        self.assertEqual(self.analytique('activite', origine='ENTREE_PF'), {'': 2394000, 'STOCK_PF': -2394000})
        # Sorties : a à sa matière (735 000), son complément (63 000), b au coût complet (798 000).
        self.assertEqual(self.analytique('activite', origine='SORTIE_PF'), {'': -1596000, 'STOCK_PF': 1596000})
        self.assertEqual(self.analytique('grade__code', centre_cout__code='STK-PF'), {'TSR10': 798000})   # c, en stock

    def test_le_retour_suit_le_mode(self):
        a, b = colis_en_stock({}, {})
        prs.cloturer_of(a.of, data={'date': '2026-03-05'})
        fa = self.vendre(a, jour(10))                         # permanent : grand livre
        self.regler('PF', 'INTERMITTENT')
        fb = self.vendre(b, jour(11))                         # intermittent : déversement
        ra, rb = self.retourner(fa, jour(12)), self.retourner(fb, jour(13))
        self.assertEqual(LigneEcriture.objects.get(ecriture__piece=ra.numero, compte__numero='361').debit, 798000)
        self.assertFalse(LigneEcriture.objects.filter(ecriture__piece=rb.numero, compte__numero='361').exists())
        self.assertEqual([MouvementStock.objects.get(reference=r.numero).mode for r in (ra, rb)],
                         ['PERMANENT', 'INTERMITTENT'])
        fb2 = self.vendre(b, jour(14))                        # encore en intermittent
        self.regler('PF', 'PERMANENT')
        rb2 = self.retourner(fb2, jour(15))                   # en permanent, le retour passe au grand livre
        self.assertEqual(LigneEcriture.objects.get(ecriture__piece=rb2.numero, compte__numero='361').debit, 798000)


class Reference(Base):
    def test_produits_finis_a_la_cloture_de_l_of(self):
        a, b = colis_en_stock({}, {})
        self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        dates = (jour(5), jour(10), jour(19), jour(20))
        self.assertEqual([inv.valeur_reference('PF', d) for d in dates], [0, -735000, -735000, 798000])
        self.assertEqual([self.solde('361', d) for d in dates], [0, -735000, -735000, 798000])

    def test_les_colis_d_essai_n_y_entrent_pas(self):
        colis_en_stock({}, essai=True)
        self.assertEqual(inv.valeur_reference('PF', FIN), 0)

    def test_fond_de_tasse_et_achats_stockes_par_compte(self):
        colis_en_stock({})                                     # consommé le 1er, reçu le 5
        self.assertEqual((inv.valeur_reference('FDT', jour(4)), inv.valeur_reference('FDT', FIN)), (-735000, 0))
        self.recevoir(10, 1000, jour(12))
        self.sortir(4, jour(15))
        l331, l335 = self.ligne('ACHATS', FIN, '331'), self.ligne('ACHATS', FIN, '335')
        self.assertEqual((l331['reference'], l335['reference']), (6000, 0))
        self.assertEqual([(c.code, v) for c, v in l331['categories']], [('CARBURANT', 0), ('INTRANTS', 0), ('PIECES', 6000)])


class Regularisation(Base):
    def test_passe_l_ecart_des_familles_en_intermittent(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)                                     # 1 050 000 F au 6021, rien au 321
        l = self.ligne('FDT', FIN)
        self.assertEqual((l['reference'], l['solde'], l['ecart'], l['etat']), (1050000, 0, 1050000, 'à régulariser'))
        message = inv.regulariser_stocks(FIN)
        self.assertIn('Fond de tasse', message)
        self.assertNotIn('à la main', message)
        e = Ecriture.objects.get(piece='REG-STK-2026-03')
        self.assertEqual(sorted(LigneEcriture.objects.filter(ecriture=e).values_list('compte__numero', 'debit', 'credit')),
                         [('321', 1050000, 0), ('6032', 0, 1050000)])
        self.assertEqual(set(EcritureAnalytique.objects.filter(ligne__ecriture=e).values_list('centre_cout__code', 'activite')),
                         {('STK-FDT', '')})
        self.assertEqual(gs.reconciliation(date(2026, 3, 1), FIN)['stockes'], 0)
        self.assertIn('aucune écriture', inv.regulariser_stocks(FIN))      # relancée : rien à passer
        self.assertEqual(Ecriture.objects.filter(piece='REG-STK-2026-03').count(), 1)

    def test_un_ecart_en_permanent_s_analyse_sans_se_regulariser(self):
        ecrire('OD', J, 'Saisie erronée', [('361', None, 1000, 0), ('4081', None, 0, 1000)])
        l = self.ligne('PF', FIN)
        self.assertEqual((l['mode'], l['ecart'], l['regularisable'], l['etat']), ('PERMANENT', -1000, False, 'écart à analyser'))
        message = inv.regulariser_stocks(FIN)       # seule la famille en écart est citée, pas les familles alignées
        self.assertEqual(message, 'Les stocks en inventaire intermittent sont alignés au 31/03/2026 : aucune écriture. '
                                  f'Écart à analyser en inventaire permanent : {l["libelle"]} (361) -1 000 FCFA.')
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())

    def test_compte_partage_par_des_categories_aux_variations_differentes(self):
        self.regler('ACHATS', 'INTERMITTENT')
        CategorieArticle.objects.filter(code='INTRANTS').update(compte_variation=Compte.objects.get(numero='6032'))
        self.recevoir(10, 1000, J)
        l = self.ligne('ACHATS', FIN, '331')
        self.assertEqual((l['ecart'], l['regularisable'], l['etat']), (10000, False, 'à régulariser à la main'))
        self.assertIn('INTRANTS', l['motif'])
        self.assertIn('partagent ce compte de stock avec des comptes de variation différents', l['motif'])
        message = inv.regulariser_stocks(FIN)
        self.assertTrue(message.endswith(' À régulariser à la main : Achats stockés (331) 10\u202f000 FCFA.'), message)
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())

    def test_une_date_future_est_refusee(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        aujourdhui = timezone.localdate()
        demain = aujourdhui + timedelta(days=1)
        with self.assertRaises(ErreurMetier) as e:
            inv.regulariser_stocks(demain)
        self.assertEqual(e.exception.messages,
                         [f'La régularisation ne peut pas être datée après aujourd\'hui ({aujourdhui:%d/%m/%Y}).'])
        with self.assertRaises(ErreurMetier) as e:
            inv.changer_mode('FDT', 'PERMANENT', demain)
        self.assertEqual(e.exception.messages,
                         [f'Le changement de mode ne peut pas être daté après aujourd\'hui ({aujourdhui:%d/%m/%Y}).'])
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())
        self.assertEqual(mode_inventaire('FDT'), 'INTERMITTENT')
        inv.regulariser_stocks(FIN)                                        # la famille reste libre
        inv.changer_mode('FDT', 'PERMANENT', FIN)

    def test_la_regularisation_est_historisee(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        comptable = User.objects.create_user('comptable', password='x')
        inv.regulariser_stocks(FIN, comptable)
        h = Historique.objects.get(action='Régularisation des stocks')
        e = Ecriture.objects.get(piece='REG-STK-2026-03')
        self.assertEqual((h.utilisateur, h.objet_id, h.detail),
                         (comptable, str(e.pk), 'Fond de tasse (321) : 1\u202f050\u202f000 FCFA au 31/03/2026'))

    def test_dates_de_regularisation_refusees(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            inv.regulariser_stocks(FIN)                                    # période verrouillée
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='')
        inv.regulariser_stocks(FIN)
        with self.assertRaises(ErreurMetier):
            inv.regulariser_stocks(jour(20))                               # avant la régularisation du 31


class ChangementDeMode(Base):
    def test_aligne_le_compte_puis_change_le_parametre(self):
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)                                     # 1 050 000 F au 6021, rien au 321
        message = inv.changer_mode('FDT', 'PERMANENT', FIN)
        self.assertEqual(mode_inventaire('FDT'), 'PERMANENT')
        e = Ecriture.objects.get(piece='REG-STK-2026-03')
        self.assertEqual(sorted(LigneEcriture.objects.filter(ecriture=e).values_list('compte__numero', 'debit', 'credit')),
                         [('321', 1050000, 0), ('6032', 0, 1050000)])
        self.assertEqual(self.ligne('FDT', FIN)['ecart'], 0)
        self.assertTrue(Historique.objects.filter(action='Changement de mode d\'inventaire').exists())
        self.assertIn('permanent', message)

    def test_controles_du_changement_de_mode(self):
        fdt_en_stock(3000)                                     # dernier mouvement : 5 mars
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'PERMANENT', FIN)                       # déjà en permanent
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'INTERMITTENT', jour(4))                # avant le dernier mouvement
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('FDT', 'INTERMITTENT', FIN)                    # période verrouillée
        self.assertEqual(mode_inventaire('FDT'), 'PERMANENT')

    def test_un_ecart_en_permanent_bloque_le_changement(self):
        ecrire('OD', J, 'Sortie d\'un colis d\'essai (avant la mise à jour)', [('361', None, 0, 735000), ('4081', None, 735000, 0)])
        with self.assertRaises(ErreurMetier) as e:
            inv.changer_mode('PF', 'INTERMITTENT', FIN)
        self.assertEqual(e.exception.messages, [
            'Alignez d\'abord à la main : Produits finis (361) 735\u202f000 FCFA — écart d\'inventaire permanent : '
            'analysez-le et corrigez-le par une écriture d\'OD.'])
        self.assertEqual(mode_inventaire('PF'), 'PERMANENT')
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())
        ecrire('OD', FIN, 'Correction après analyse', [('361', None, 735000, 0), ('4081', None, 0, 735000)])
        self.assertIn('aucune écriture', inv.changer_mode('PF', 'INTERMITTENT', FIN))

    def test_compte_a_regulariser_a_la_main_bloque_le_changement(self):
        CategorieArticle.objects.filter(code='INTRANTS').update(compte_variation=Compte.objects.get(numero='6032'))
        ecrire('OD', J, 'Saisie erronée', [('331', None, 1000, 0), ('4081', None, 0, 1000)])
        with self.assertRaises(ErreurMetier):
            inv.changer_mode('ACHATS', 'INTERMITTENT', FIN)
        self.assertEqual(mode_inventaire('ACHATS'), 'PERMANENT')
        self.assertFalse(Ecriture.objects.filter(piece__startswith='REG-STK').exists())

    def test_seuls_les_mouvements_des_achats_stockes_bornent_leur_changement_de_mode(self):
        """Un article sans catégorie, même marqué stockable, est hors stock comptable : son mouvement postérieur ne
        borne pas le changement de mode des achats stockés ; celui d'un article d'une catégorie stockable, si."""
        vrac = Article.objects.create(code='VRAC', designation='Sans catégorie', categorie='FG', unite='u',
                                      type_achat='STOCKABLE')
        self.assertIsNone(famille_stock(vrac))
        mouvement(jour(20), vrac, self.magasin, 5, 5000, 'BR-VRAC', 'Entrée hors stock comptable')
        try:
            inv.changer_mode('ACHATS', 'INTERMITTENT', J)
        except ErreurMetier as e:
            self.fail(f'Le mouvement d\'un article hors stock comptable borne le changement de mode : {e}')
        self.assertEqual(mode_inventaire('ACHATS'), 'INTERMITTENT')
        mouvement(jour(25), self.pneu, self.magasin, 2, 3000, 'BR-PNEU', 'Entrée de pneus')
        with self.assertRaisesMessage(ErreurMetier, 'dernier mouvement de stock ou la dernière écriture de ses comptes '
                                                    'de stock (25/03/2026)'):
            inv.changer_mode('ACHATS', 'PERMANENT', jour(22))

    def test_un_colis_d_essai_ne_borne_pas_le_changement_de_mode_des_produits_finis(self):
        """Un colis d'essai n'entre jamais au stock comptable : ses mouvements valorisés, postérieurs, ne bornent pas le
        changement de mode des produits finis."""
        (c,) = colis_en_stock({}, essai=True)                       # déclaré le 1er mars
        self.assertTrue(MouvementStock.objects.filter(colis=c, date__gt=date(2026, 2, 27)).exclude(valeur=0).exists())
        try:
            inv.changer_mode('PF', 'INTERMITTENT', date(2026, 2, 27))
        except ErreurMetier as e:
            self.fail(f'Un mouvement de colis d\'essai borne le changement de mode : {e}')
        self.assertEqual(mode_inventaire('PF'), 'INTERMITTENT')


class Invariant(Base):
    def verifier(self, *dates):
        for d in dates:
            for l in inv.etat_regularisation(d):
                self.assertEqual(l['solde'], l['reference'], f'{l["libelle"]} ({l["compte_stock"].numero}) au {d}')

    def test_en_permanent_chaque_compte_de_stock_egale_sa_reference(self):
        TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
        a, b, c = colis_en_stock({}, {}, {})
        fdt_en_stock(3000)
        fa = self.vendre(a, jour(10))
        prs.cloturer_of(a.of, data={'date': '2026-03-20'})
        self.vendre(b, jour(25))
        self.retourner(fa, jour(26))
        self.recevoir(10, 1000, jour(12))
        self.sortir(4, jour(15))
        self.verifier(*(jour(n) for n in range(1, 32)))

    def test_un_aller_retour_de_mode_garde_l_invariant(self):
        a, b, c = colis_en_stock({}, {}, {})
        prs.cloturer_of(a.of, data={'date': '2026-03-05'})
        inv.changer_mode('PF', 'INTERMITTENT', jour(6))
        inv.changer_mode('FDT', 'INTERMITTENT', jour(6))
        fa = self.vendre(a, jour(10))
        self.retourner(fa, jour(11))
        self.vendre(b, jour(12))
        fdt_en_stock(3000, mois=date(2026, 4, 1))              # reçu au 6021 le 5 avril
        inv.changer_mode('PF', 'PERMANENT', jour(20))
        inv.changer_mode('FDT', 'PERMANENT', date(2026, 4, 6))
        self.vendre(c, jour(25))
        fdt_en_stock(1000, mois=date(2026, 5, 1))
        self.verifier(date(2026, 4, 6), date(2026, 4, 30), date(2026, 5, 5), date(2026, 5, 31))


class Page(Base):
    def entrer(self, *roles):
        u = User.objects.create_user(f'u{User.objects.count()}', password='x')
        u.groups.add(*Group.objects.filter(name__in=roles))
        self.client.force_login(u)

    def test_acces_reserve_a_la_comptabilite(self):
        self.entrer(MAGASIN)
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 403)
        self.entrer(COMPTA)
        self.assertEqual(self.client.get(reverse('regularisation_stocks')).status_code, 200)

    def test_affiche_les_familles_a_la_date(self):
        self.entrer(COMPTA)
        self.recevoir(10, 1000, J)
        r = self.client.get(reverse('regularisation_stocks') + '?date=2026-03-31')
        for texte in ('Achats stockés', 'Fond de tasse', 'Produits finis', '331', '335', 'PIECES', '10\u202f000'):
            self.assertContains(r, texte)

    def test_regulariser_depuis_la_page(self):
        self.entrer(COMPTA)
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        r = self.client.post(reverse('regularisation_stocks'), {'action': 'regulariser', 'date': '2026-03-31'}, follow=True)
        self.assertContains(r, 'Fond de tasse (321) 1\u202f050\u202f000 FCFA')     # espace fine insécable, comme à l'écran
        self.assertTrue(Ecriture.objects.filter(piece='REG-STK-2026-03').exists())

    def test_pas_de_regularisation_proposee_dans_le_futur(self):
        self.entrer(COMPTA)
        self.regler('FDT', 'INTERMITTENT')
        fdt_en_stock(3000)
        bouton = 'name="action" value="regulariser"'
        aujourdhui = timezone.localdate()
        self.assertContains(self.client.get(reverse('regularisation_stocks') + f'?date={aujourdhui:%Y-%m-%d}'), bouton)
        demain = aujourdhui + timedelta(days=1)
        self.assertNotContains(self.client.get(reverse('regularisation_stocks') + f'?date={demain:%Y-%m-%d}'), bouton)

    def test_chaque_famille_propose_l_autre_mode(self):
        self.entrer(COMPTA)
        self.regler('FDT', 'INTERMITTENT')
        familles = self.client.get(reverse('regularisation_stocks')).context['familles']
        self.assertEqual({f['code']: (f['mode'], f['autre']) for f in familles},
                         {'ACHATS': ('PERMANENT', 'INTERMITTENT'), 'FDT': ('INTERMITTENT', 'PERMANENT'),
                          'PF': ('PERMANENT', 'INTERMITTENT')})

    def test_changer_de_mode_depuis_la_page(self):
        self.entrer(ADMIN)
        self.client.post(reverse('regularisation_stocks'),
                         {'action': 'changer', 'famille': 'PF', 'mode': 'INTERMITTENT', 'date': '2026-03-31'})
        self.assertEqual(mode_inventaire('PF'), 'INTERMITTENT')

    def test_une_erreur_s_affiche_sans_rien_passer(self):
        self.entrer(COMPTA)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        r = self.client.post(reverse('regularisation_stocks'),
                             {'action': 'changer', 'famille': 'PF', 'mode': 'INTERMITTENT', 'date': '2026-03-31'},
                             follow=True)
        self.assertContains(r, 'verrouillée')
        self.assertEqual(mode_inventaire('PF'), 'PERMANENT')

    def test_la_fiche_du_parametre_mene_a_la_page(self):
        """Seules les fiches des modes d'inventaire mènent à la page (le menu y mène aussi : on lit les liens de la fiche)."""
        self.client.force_login(User.objects.create_superuser('admin7', password='x'))
        for cle, liens in (('MODE_INVENTAIRE_PF', [('Changer de mode d\'inventaire', reverse('regularisation_stocks'))]),
                           ('FOURNISSEUR_DEMANDE_ACHAT', [])):
            p = Parametre.objects.get(cle=cle)
            self.assertEqual(self.client.get(reverse('detail', args=['parametres', p.pk])).context['liens'], liens, cle)


class Annuler(Exception):
    pass


class DeuxModes(Base):
    def jouer(self, mode):
        """Le même mois joué dans un mode, puis annulé : les chiffres du contrôle de gestion et de la réconciliation."""
        chiffres = {}
        try:
            with transaction.atomic():
                self.regler('FDT', mode)
                self.regler('PF', mode)
                TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
                a, b, c = colis_en_stock({}, {}, {'p0': D('20')})        # c déclassé : deux grades
                fdt_en_stock(3000)
                self.vendre(a, jour(10))
                prs.cloturer_of(a.of, data={'date': '2026-03-20'})
                self.retourner(self.vendre(b, jour(25)), jour(26))
                debut = date(2026, 3, 1)
                chiffres['gestion'] = gs.realise(debut, FIN)
                chiffres['cascade'] = {g.code: gs.cascade(debut, FIN, grade=g) for g in gs.grades()}
                chiffres['ecarts'] = [(l['of'].numero, l['kg_fdt'], l['matiere']) for l in gs.ecarts_par_of(debut, FIN)]
                chiffres['couts'] = sorted(Colis.objects.values_list('numero_serie', 'cout_revient'))
                chiffres['avant'] = gs.reconciliation(debut, FIN)
                inv.regulariser_stocks(FIN)
                chiffres['apres'] = gs.reconciliation(debut, FIN)
                raise Annuler
        except Annuler:
            pass
        return chiffres

    def test_le_controle_de_gestion_ne_depend_pas_du_mode(self):
        p, i = self.jouer('PERMANENT'), self.jouer('INTERMITTENT')
        for cle in ('gestion', 'cascade', 'ecarts', 'couts'):
            self.assertEqual(p[cle], i[cle], cle)
        self.assertEqual((p['avant']['ecart'], i['avant']['ecart']), (0, 0))
        self.assertEqual(p['avant']['resultat_gestion'], i['avant']['resultat_gestion'])
        self.assertEqual(p['avant']['stockes'], 0)
        self.assertNotEqual(i['avant']['stockes'], 0)          # seuls les stocks en attente diffèrent…
        self.assertEqual(p['apres'], i['apres'])                # … et la régularisation les rapproche
