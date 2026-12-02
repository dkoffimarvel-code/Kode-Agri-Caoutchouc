"""Tests de bout en bout : règles de gestion du cahier des charges et parcours des écrans."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import Q
from django.test import TestCase
from django.utils import timezone

from achats.models import LigneCommande, Reception
from core.crud import REGISTRE
from core.models import (Article, EcritureAnalytique, ErreurMetier, LigneEcriture, Parcelle, Souche, Tiers, Usine,
                         prochain_numero, stock)
from planteurs import services as ps
from planteurs.models import (Avance, CommandeAchatFDT, FactureAchatFDT, LotFDT, NatureRetenue, PrixApromac,
                              TicketPesee, TypeAvance, TypePrime)
from production import services as prs
from production.models import Colis, OFMelange, OFProduction, OrdreReconditionnement, Panier, PosteCharge
from ventes import services as vs
from ventes.models import (ContratVente, EquivalentConteneur, OrdreVoyage, SousContrat, convertir)


class Ecritures(TestCase):
    """Le libellé d'une écriture tient dans son champ (150 caractères, que PostgreSQL impose) : un libellé calculé plus
    long se coupe entre deux mots, jamais au milieu d'un montant, et des points de suspension le signalent."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_un_libelle_trop_long_se_coupe_entre_deux_mots_et_le_signale(self):
        from core.models import ecrire
        lignes = [('521', None, 1000, 0), ('4081', None, 0, 1000)]
        libelle = 'Règlement des factures ' + ', '.join(f'F-{n:04d} de 1\u202f250\u202f000 FCFA' for n in range(8))
        self.assertGreater(len(libelle), 150)
        e = ecrire('OD', date(2026, 3, 10), libelle, lignes)
        self.assertLessEqual(len(e.libelle), 150)
        self.assertTrue(e.libelle.endswith(' …'), e.libelle)
        self.assertTrue(libelle.startswith(e.libelle[:-2] + ' '), e.libelle)            # coupé entre deux mots
        self.assertEqual(ecrire('OD', date(2026, 3, 10), 'Ouverture', lignes).libelle, 'Ouverture')


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.usine = Usine.objects.get(code='U01')
        cls.mois = date(2026, 3, 1)
        PrixApromac.objects.create(mois=cls.mois, prix_usine=350, prix_bord_champ=335)

    def planteur(self, nom='Planteur', eudr=True, **kw):
        t = Tiers.objects.create(type='PLANTEUR', nom=nom, rib='CI001', **kw)
        Parcelle.objects.create(tiers=t, reference='P1', latitude=5, longitude=-3, conforme_eudr=eudr)
        return t

    def ticket(self, tiers, poids, jour=5, lot='LOT-1', lieu='USINE'):
        lot, _ = LotFDT.objects.get_or_create(numero=lot, defaults=dict(date=self.mois, usine=self.usine))
        n = TicketPesee.objects.count() + 1
        t = TicketPesee.objects.create(numero=f'TK{n}', date=self.mois.replace(day=jour), tiers=tiers, lot=lot,
                                       poids_net=poids, lieu_livraison=lieu)
        ps.controler_ticket(t)
        ps.valider_ticket(t)
        return t

    def receptionner(self, fin=31):
        return ps.generer_receptions_factures(self.mois, self.mois.replace(day=fin), self.mois.replace(day=fin))


class Module1(Base):
    def test_decompte_de_l_illustration_chiffree(self):
        """§ 1.5 : 420 000 + 6 000 − 126 000 − 5 000 = 295 000 ; nouveau solde d'avance 24 000."""
        p = self.planteur()
        prefi = TypeAvance.objects.create(code='P', libelle='Préfi', nature='NUMERAIRE', mode_recuperation='TAUX', taux=30)
        TypePrime.objects.create(code='KG', libelle='Prime kg', forme='KG', montant_kg=5, date_debut=date(2026, 1, 1))
        NatureRetenue.objects.create(code='COT', libelle='Cotisation', forfait=5000, cooperatives_seulement=False)
        a = Avance.objects.create(tiers=p, type=prefi, date=self.mois, montant=150000)
        ps.soumettre_avance(a)
        ps.approuver_avance(a)
        t = self.ticket(p, 1200)
        f = self.receptionner()['factures'][0]
        self.assertEqual((f.montant_livraisons, f.montant_primes, f.montant_avances, f.montant_retenues, f.net_a_payer),
                         (420000, 6000, 126000, 5000, 295000))
        self.assertEqual(p.solde_avances(), 24000)
        # Les primes entrent dans le coût de revient du fond de tasse (RG-1.9).
        self.assertEqual(stock(lot=t.lot), (1200, 426000))
        # Paiement : écritures et lettrage automatique, ticket « payé ».
        o = ps.generer_ordre_paiement(self.mois, self.mois.replace(day=31), 'VIREMENT', self.mois.replace(day=31))
        with self.assertRaises(ValidationError):
            ps.executer_ordre(o)                      # doit d'abord être validé
        ps.valider_ordre(o)
        ps.executer_ordre(o)
        t.refresh_from_db()
        self.assertEqual(t.statut, 'PAYE')
        lignes = LigneEcriture.objects.filter(tiers=p, compte__numero='4011')
        self.assertTrue(all(l.lettrage for l in lignes))
        self.assertEqual(sum(l.debit - l.credit for l in lignes), 0)

    def test_un_ticket_une_commande_au_prix_du_lieu(self):
        p = self.planteur()
        t = self.ticket(p, 1000, lieu='BORD_CHAMP')
        self.assertEqual(t.commande.prix_unitaire, 335)
        self.assertEqual(CommandeAchatFDT.objects.count(), 1)
        with self.assertRaises(ValidationError):
            ps.supprimer_ticket(t)                    # ticket validé : figé

    def test_rg_1_7_pas_de_facturation_sur_un_autre_mois(self):
        self.ticket(self.planteur(), 1000)
        with self.assertRaises(ErreurMetier):
            ps.generer_receptions_factures(self.mois, date(2026, 3, 31), date(2026, 4, 2))

    def test_prix_apromac_obligatoire(self):
        p = self.planteur()
        lot = LotFDT.objects.create(numero='L9', date=date(2026, 5, 1), usine=self.usine)
        t = TicketPesee.objects.create(numero='TKX', date=date(2026, 5, 3), tiers=p, lot=lot, poids_net=10, statut='CONTROLE')
        with self.assertRaises(ErreurMetier):
            ps.valider_ticket(t)

    def test_rg_1_12_eudr_du_lot_est_un_et_logique(self):
        self.ticket(self.planteur('A'), 1000, lot='LOT-E')
        lot = LotFDT.objects.get(numero='LOT-E')
        self.assertTrue(lot.eudr())
        self.ticket(self.planteur('B', eudr=False), 500, lot='LOT-E')
        self.assertFalse(lot.eudr())

    def test_recuperation_totale_plafonnee_au_du(self):
        p = self.planteur()
        ta = TypeAvance.objects.create(code='D', libelle='Dépannage', nature='PONCTUELLE', mode_recuperation='TOTAL')
        a = Avance.objects.create(tiers=p, type=ta, date=self.mois, montant=500000)
        ps.soumettre_avance(a)
        ps.approuver_avance(a)
        self.ticket(p, 1000)
        f = self.receptionner()['factures'][0]
        self.assertEqual((f.montant_avances, f.net_a_payer), (350000, 0))
        self.assertEqual(f.statut, 'PAYEE')
        self.assertEqual(p.solde_avances(), 150000)

    def test_chaque_ecriture_automatique_a_sa_regle_complete(self):
        """Une opération sans règle, ou une règle sans son compte, bloquerait la comptabilisation en exploitation."""
        from core.models import SCHEMAS, RegleComptable
        regles = {r.evenement: r for r in RegleComptable.objects.all()}
        self.assertEqual(set(regles), set(SCHEMAS))
        for r in regles.values():
            r.full_clean()

    def test_l_ancien_taux_de_tva_general_est_repris_par_la_position_locale(self):
        """Mise à jour d'une base antérieure aux positions fiscales : le taux personnalisé n'est pas perdu."""
        from core.models import Parametre, PositionFiscale
        PositionFiscale.objects.all().delete()
        Parametre.objects.create(cle='TAUX_TVA', libelle='Taux de TVA local (%)', valeur='9,5')
        call_command('initialiser', verbosity=0)
        locale = PositionFiscale.objects.get(code='LOCAL')
        self.assertEqual((locale.taux_tva_achats, locale.taux_tva_ventes), (D('9.5'), D('9.5')))
        self.assertFalse(Parametre.objects.filter(cle='TAUX_TVA').exists())

    def test_une_position_fiscale_incoherente_est_refusee(self):
        from core.models import PositionFiscale
        with self.assertRaises(ValidationError):          # un taux sans compte de TVA ne pourrait pas être comptabilisé
            PositionFiscale(code='TAUX-REDUIT', libelle='Taux réduit', taux_tva_achats=9).full_clean()
        with self.assertRaises(ValidationError):          # une seule position par défaut pour les tiers locaux
            PositionFiscale(code='AUTRE', libelle='Autre position locale', par_defaut=True).full_clean()
        PositionFiscale(code='SANS-TVA', libelle='Hors champ').full_clean()

    def test_souches(self):
        self.assertEqual(prochain_numero('CAF', date(2026, 3, 1)), 'CAF-2026-00001')
        self.assertEqual(prochain_numero('CAF', date(2026, 3, 2)), 'CAF-2026-00002')
        self.assertEqual(prochain_numero('CAF', date(2027, 1, 2)), 'CAF-2027-00001')
        # Un document antidaté reprend la suite de son exercice, sans jamais réutiliser un numéro.
        self.assertEqual(prochain_numero('CAF', date(2026, 12, 31)), 'CAF-2026-00003')
        self.assertEqual(prochain_numero('CAF', date(2027, 1, 3)), 'CAF-2027-00002')
        self.assertEqual(prochain_numero('CAF', date(2026, 12, 31)), 'CAF-2026-00004')
        s = Souche.objects.get(code='CAF')
        s.prochain = 1
        with self.assertRaises(ValidationError):
            s.full_clean()                            # jamais à la baisse

    def test_un_document_antidate_ne_reprend_pas_un_numero_deja_porte_par_une_piece(self):
        """Base antérieure aux compteurs par période : la suite se déduit des pièces existantes."""
        from core.models import Ecriture, Journal
        od = Journal.objects.get(code='OD')
        Ecriture.objects.create(journal=od, date=date(2025, 12, 30), libelle='Ancienne', numero='OD-2025-00007')
        Ecriture.objects.create(journal=od, date=date(2026, 1, 5), libelle='Courante')
        antidatee = Ecriture.objects.create(journal=od, date=date(2025, 12, 31), libelle='Antidatée')
        self.assertEqual(antidatee.numero, 'OD-2025-00008')


class Gabarits(TestCase):
    """Un identifiant écrit dans une page ne doit jamais recevoir de séparateur de milliers."""

    def test_un_identifiant_au_dela_de_999_reste_intact(self):
        from django.template import Context, Template
        rendu = Template('{% load kode %}<input value="{{ pk|id }}"><a href="?annee={{ annee|id }}&vide={{ rien|id }}">')
        self.assertEqual(rendu.render(Context({'pk': 1234, 'annee': 2026, 'rien': None})),
                         '<input value="1234"><a href="?annee=2026&vide=">')

    def test_aucun_gabarit_n_ecrit_un_identifiant_brut(self):
        import re
        from pathlib import Path
        from django.conf import settings
        brut = re.compile(r"\{\{ [a-z_.]*(?:\.pk|_id)(?:\|default:'')? \}\}")
        fautifs = {str(g.relative_to(settings.BASE_DIR)): brut.findall(g.read_text())
                   for g in Path(settings.BASE_DIR).glob('*/templates/**/*.html') if brut.search(g.read_text())}
        self.assertEqual(fautifs, {})


class Module4(Base):
    def setUp(self):
        self.p = self.planteur()
        self.ticket(self.p, 3000, lot='LOT-A')
        self.ticket(self.p, 3000, lot='LOT-B')
        self.receptionner()
        self.melange = OFMelange.objects.create(usine=self.usine, date=self.mois)
        for lot, parts in (('LOT-A', 1), ('LOT-B', 2)):
            self.melange.lignes.create(lot=LotFDT.objects.get(numero=lot), parts=parts)
        prs.lancer_melange(self.melange)
        self.of = OFProduction.objects.create(usine=self.usine, date=self.mois, grade_vise=Article.objects.get(code='TSR10'))
        aff = self.of.affectations.create(melange=self.melange, quantite_humide=6000)
        self.assertEqual(aff.tsr_estime(), 3600)      # RG-4.8
        prs.lancer_of(self.of)
        sechoir = PosteCharge.objects.filter(est_sechoir=True).first()
        self.panier = Panier.objects.create(of=self.of, numero_panier='1', sechoir=sechoir, date_production=self.mois,
                                            heure_sortie='08:00', cycle_sechage=200, nb_pains=120, nb_balles=120,
                                            temp_bruleur1=118, temp_bruleur2=112, temp_balles=60)
        prs.valider_panier(self.panier)

    def colis(self, motif=''):
        return prs.declarer_colis(self.of, [(self.panier, 36)], self.mois, motif)

    def specifier(self, c, **mesures):
        valeurs = dict(p0=D('35'), pri=D('70'), imp=D('0.05'), vm=D('0.5'), azote=D('0.4'), cendres=D('0.4'))
        valeurs.update(mesures)
        for k, v in valeurs.items():
            setattr(c, k, v)
        c.save()
        prs.valider_specification(c)
        c.refresh_from_db()
        return c

    def test_colis_de_36_balles_et_consommation_au_drc_de_reference(self):
        with self.assertRaises(ErreurMetier):
            prs.declarer_colis(self.of, [(self.panier, 30)], self.mois)
        c = self.colis()
        self.assertEqual(c.poids, 1260)
        self.assertEqual(self.panier.balles_restantes(), 84)
        # 1 260 kg / 60 % = 2 100 kg de fond de tasse, prélevés au prorata des parts (1 pour 2).
        a, b = self.melange.lignes.order_by('id')
        self.assertEqual((a.quantite_consommee, b.quantite_consommee), (700, 1400))
        self.assertEqual(c.cout_revient, 2100 * 350)

    def test_ecart_drc_quand_le_stock_des_lots_est_epuise(self):
        for _ in range(3):
            self.colis()                              # 6 300 kg nécessaires pour 6 000 kg en stock
        self.assertEqual(sum(l.lot.stock_kg() for l in self.melange.lignes.all()), 0)
        self.assertEqual(sum(l.quantite_ecart for l in self.melange.lignes.all()), 300)
        self.assertEqual(stock(entrepot__type='ECART_DRC')[0], 0)
        # Le DRC réel ne tient pas compte des ajustements « Écart DRC ».
        self.assertEqual(self.melange.drc_reel(), D('63.00'))

    def test_classement_et_reconditionnements(self):
        tsr10 = self.specifier(self.colis())
        self.assertEqual((tsr10.article.code, tsr10.statut_colis), ('TSR10', 'Standard'))
        self.assertEqual(self.specifier(self.colis(), pri=D('45')).article.code, 'TSR20')
        off = self.specifier(self.colis(), p0=D('22'))
        self.assertEqual(off.article.code, 'OFFSPECS')
        # Reconditionnement pour spécifications : l'article change, la série et l'historique sont conservés.
        o = OrdreReconditionnement.objects.create(colis=off, type='SPECS', date=self.mois, p0=D('33'), pri=D('66'),
                                                  imp=D('0.05'), vm=D('0.5'), azote=D('0.4'), cendres=D('0.4'))
        prs.valider_reconditionnement(o)
        off.refresh_from_db()
        self.assertEqual(off.article.code, 'TSR10')
        self.assertEqual(off.historique_specs.get().p0, 22)
        self.assertEqual(stock(colis=off, article__code='OFFSPECS')[0], 0)
        self.assertEqual(stock(colis=off, article__code='TSR10')[0], 1260)

    def test_declassement_texture_conserve_l_article(self):
        c = self.colis('POINTS_BLANCS')
        self.assertTrue(c.quarantaine)
        self.assertEqual(c.entrepot.type, 'QUARANTAINE')
        c = self.specifier(c)
        self.assertEqual((c.article.code, c.statut_colis, c.quarantaine), ('TSR10', 'Points blancs', True))
        o = OrdreReconditionnement.objects.create(colis=c, type='TEXTURE', date=self.mois)
        prs.valider_reconditionnement(o)
        c.refresh_from_db()
        self.assertEqual((c.article.code, c.statut_colis, c.quarantaine, c.entrepot.type), ('TSR10', 'Standard', False, 'PF'))

    def test_cloture_valorise_et_verrouille(self):
        c = self.colis()
        prs.cloturer_of(self.of)
        self.of.refresh_from_db()
        self.melange.refresh_from_db()
        c.refresh_from_db()
        self.assertEqual((self.of.statut, self.melange.statut), ('CLOTURE', 'CLOTURE'))
        # Dernier OF du mélange : le reliquat en machine est consommé, tout le fond de tasse est dans le coût matière.
        self.assertEqual(self.of.cout_matiere, 6000 * 350)
        self.assertGreater(self.of.cout_operatoire, 0)
        self.assertEqual(c.cout_revient, self.of.cout_revient())
        self.assertEqual(stock(colis=c)[1], c.cout_revient)
        with self.assertRaises(ErreurMetier):
            self.colis()

    def test_consommation_manuelle_exigee_avant_cloture(self):
        self.melange.mode_consommation = 'MANUEL'
        self.melange.save()
        self.colis()
        self.assertEqual(self.melange.quantite_consommee(), 0)
        with self.assertRaises(ErreurMetier):
            prs.cloturer_of(self.of)
        prs.consommer_melange(self.melange, data={'quantite': '2000'})
        prs.cloturer_of(self.of)
        self.of.refresh_from_db()
        self.assertEqual(self.of.cout_matiere, 2000 * 350)


class Module5(TestCase):
    """Poursuit le scénario de démonstration jusqu'à la clôture documentaire."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def test_conversions_et_dates(self):
        self.assertEqual(convertir(20160, 'PALETTE'), {'conteneurs': 1, 'colis': 16, 'balles': 576})
        self.assertEqual(convertir(21420, 'VRAC'), {'conteneurs': 1, 'colis': 17, 'balles': 612})
        sc = SousContrat.objects.get()
        sc.date, sc.date_embarquement_prevue = date(2026, 3, 10), date(2026, 3, 25)
        self.assertEqual(sc.date_limite_booking(), date(2026, 3, 12))     # même mois : 48 h
        sc.date = date(2026, 2, 20)
        self.assertEqual(sc.date_limite_booking(), date(2026, 2, 27))     # mois précédent : 7 jours
        conteneur = sc.conteneurs.get()
        self.assertEqual(conteneur.date_limite_detention(), conteneur.date_prise + timedelta(days=30))   # MSC

    def test_contrat_spot_et_long_terme(self):
        c = ContratVente.objects.get()
        self.assertEqual(c.pri_min, 60)               # spot sans spécification propre : celles de la fiche client
        lt = ContratVente(reference_client='LT', type='LONG_TERME', client=c.client, grade=c.grade, date=c.date,
                          embarquement_debut=c.embarquement_debut, embarquement_fin=c.embarquement_fin, usine=c.usine,
                          poids=100000, prix_tonne=1700, pri_min=10)
        with self.assertRaises(ValidationError):
            lt.full_clean()                           # RG-5.16 : statut de traçabilité obligatoire
        lt.eudr = False
        lt.save()
        self.assertEqual(lt.pri_min, 60)              # long terme : hérité de la fiche client

    def test_de_l_empotage_a_la_cloture(self):
        j = timezone.localdate()
        sc, eq = SousContrat.objects.get(), EquivalentConteneur.objects.get()
        conteneur, voyage = sc.conteneurs.get(), OrdreVoyage.objects.get()
        self.assertEqual(eq.nb_colis(), 16)
        # RG-5.11 / RG-5.15 : ni TSR20, ni OFFSPECS, ni colis à points blancs parmi les colis proposés.
        self.assertTrue(all(c.article.code == 'TSR10' and not c.motif_declassement for c in vs.colis_eligibles(eq)))
        with self.assertRaises(ErreurMetier):
            vs.ajouter_colis(eq, [vs.colis_eligibles(eq)[0].id])          # RG-5.12 : 16 colis au plus
        with self.assertRaises(ErreurMetier):
            vs.valider_expedition(eq)                                     # RG-5.1 : pas d'expédition sans libération
        vs.envoyer_liberation(eq)
        bloque = eq.colis.first()
        vs.controler_colis(eq, bloque, False)
        with self.assertRaises(ErreurMetier):
            vs.liberer_tout(eq)                                           # RG-4.12 : bloquant
        vs.retirer_colis(eq, bloque)
        vs.ajouter_colis(eq, [vs.colis_eligibles(eq)[0].id])              # remplacement par l'agent d'expédition
        vs.liberer_tout(eq)
        eq.refresh_from_db()
        self.assertEqual(eq.statut, 'LIBERE')
        eq.conteneur = conteneur
        eq.save()
        vs.apres_enregistrement_equivalent(eq)
        vs.valider_expedition(eq, data={'date': str(j)})
        voyage.refresh_from_db()
        self.assertEqual(voyage.statut, 'A_CLOTURER')                     # RG-5.17
        self.assertEqual(stock(entrepot__type='TERRE_PLEIN')[0], 16 * 1260)
        conteneur.refresh_from_db()
        vs.receptionner_terre_plein(conteneur, data={'date': str(j)})
        vs.cloturer_voyage(voyage)
        self.assertEqual(voyage.commandes_frais.get().statut, 'SOLDEE')         # M5-1 : commande d'appel au transporteur
        vs.transferer_port(sc, data={'date': str(j)})
        self.assertEqual(stock(entrepot__type='PORT')[0], 16 * 1260)
        self.assertEqual(sorted(LigneCommande.objects.filter(commande__sous_contrat=sc).values_list('article__code', flat=True)),
                         ['LOG-FRANCHISE', 'LOG-TRANSFERT-PORT'])
        sc.numero_declaration, sc.date_declaration, sc.poids_declare = 'D-2026-001', j, 20160
        sc.save()
        vs.generer_parafiscalite(sc)                                      # M5-2 : sur le poids déclaré, au transitaire
        self.assertEqual(sc.charges.get(type='PARAFISCALITE').montant, 20160 * 22)
        vs.expedier_sous_contrat(sc, data={'date': str(j)})
        self.assertEqual(stock(entrepot__type='PORT')[0], 0)
        self.assertEqual(Colis.objects.filter(equivalent__sous_contrat=sc, expedie=True).count(), 16)
        vs.facturer_sous_contrat(sc, data={'date': str(j)})
        f = sc.facture
        self.assertEqual(f.montant_devise, D('20.16') * 1720)
        # Module 9 : la vente, la sortie de stock et les frais de mise à FOB portent le grade et le site du sous-contrat.
        ca = EcritureAnalytique.objects.get(activite='CA', piece=f.numero)
        self.assertEqual((ca.grade.code, ca.usine.code, ca.quantite, ca.montant), ('TSR10', 'U01', 20160, -f.montant_fcfa))
        sortie = EcritureAnalytique.objects.get(origine='SORTIE_PF', activite='STOCK_PF', piece=sc.numero)
        self.assertEqual((sortie.grade.code, sortie.usine.code, sortie.quantite), ('TSR10', 'U01', 20160))
        # Frais de mise à FOB : réceptions des commandes d'appel (voyage, port, transit), DUS et parafiscalité, au 6181.
        pieces = [*Reception.objects.filter(Q(commande__voyage=voyage) | Q(commande__sous_contrat=sc)).values_list('numero', flat=True),
                  *sc.charges.values_list('numero', flat=True)]
        fob = EcritureAnalytique.objects.filter(piece__in=pieces, compte__numero='6181')
        self.assertEqual(fob.count(), 6)        # voyage, transfert, franchise, transit, DUS (démonstration), parafiscalité
        self.assertEqual(set(fob.values_list('activite', 'usine__code')), {('MISE_A_FOB', 'U01')})
        self.assertEqual(fob.filter(grade__isnull=True).count(), 1)                     # le voyage n'a pas de grade
        self.assertEqual(set(fob.exclude(grade__isnull=True).values_list('grade__code', flat=True)), {'TSR10'})
        with self.assertRaises(ErreurMetier):
            vs.cloturer_sous_contrat(sc)                                  # RG-5.14 : liasse incomplète
        sc.documents.update(livre=True)
        vs.cloturer_sous_contrat(sc)
        sc.refresh_from_db()
        self.assertEqual(sc.statut, 'CLOTURE')
        # Traçabilité série → lot → apporteurs conservée après l'embarquement.
        colis = Colis.objects.filter(equivalent__sous_contrat=sc, expedie=True).first()
        self.assertTrue(Tiers.objects.filter(tickets__lot__in=colis.lots_origine()).exists())

    def test_un_colis_reserve_par_une_vente_locale_n_est_plus_propose_a_l_empotage(self):
        from compta import services as cs
        from compta.models import FactureClient
        eq = EquivalentConteneur.objects.get()
        libre = vs.colis_eligibles(eq)[0]
        acheteur = Tiers.objects.create(type='CLIENT', nom='Acheteur local')
        cs.ajouter_colis(FactureClient.objects.create(client=acheteur, date=timezone.localdate()), [libre.pk], D('600'))
        self.assertNotIn(libre, vs.colis_eligibles(eq))

    def test_tous_les_ecrans_s_affichent(self):
        self.client.force_login(User.objects.get(username='admin'))
        urls = ['/', '/tracabilite/', '/planteurs/import/', '/planteurs/import/modele/', '/planteurs/generation/',
                '/planteurs/paiements/', '/planteurs/encours/']
        colis = Colis.objects.first()
        urls += [f'/tracabilite/?q={colis.numero_serie}', f'/tracabilite/?q={LotFDT.objects.first().numero}',
                 f'/planteurs/compte/{Tiers.objects.get(nom__startswith="Kouassi").pk}/',
                 f'/planteurs/decompte/{FactureAchatFDT.objects.first().pk}/',
                 f'/production/of/{OFProduction.objects.first().pk}/colis/',
                 f'/ventes/transit/{SousContrat.objects.first().pk}/',
                 f'/ventes/certificat/{EquivalentConteneur.objects.first().pk}/',
                 f'/ventes/bordereau/{EquivalentConteneur.objects.first().pk}/']
        for r in REGISTRE.values():
            urls.append(r.url())
            obj = r.queryset(type('R', (), {'user': User.objects.get(username='admin'), 'GET': {}})()).first()
            if obj:
                urls.append(r.url(obj))
                if r.champs_pour(obj) and r.modifiable(obj):
                    urls.append(f'/e/{r.slug}/{obj.pk}/modifier/')
            if r.creation and r.champs:
                urls.append(f'/e/{r.slug}/nouveau/')
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_cloisonnement_par_profil(self):
        self.client.force_login(User.objects.get(username='production'))
        self.assertEqual(self.client.get('/e/apporteurs/').status_code, 403)       # réservé à la collecte
        self.assertEqual(self.client.get('/e/of-production/').status_code, 200)
        of = OFProduction.objects.first()
        self.assertEqual(self.client.post(f'/e/contrats/{ContratVente.objects.first().pk}/action/approuver/').status_code, 403)
        self.client.force_login(User.objects.get(username='labo'))
        self.assertEqual(self.client.post(f'/e/of-production/{of.pk}/action/cloturer/').status_code, 403)
