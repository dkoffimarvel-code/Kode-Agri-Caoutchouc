"""Frais logistiques (corrections M5-1 à M5-3) : contrats logistiques, commandes d'appel, DUS et parafiscalité."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from achats import services as acs
from achats.avenants import preparer_avenant
from achats.models import CommandeAchat, DossierImport, LigneCommande
from achats.services import refuser_commande, soumettre_commande, valider_commande
from achats.taches import taches as achats_taches
from compta.services import a_facturer, creer_facture
from core.crud import REGISTRE
from core.ecrans import DG, LOG
from core.models import (PARAMS_DEFAUT, Ecriture, EcritureAnalytique, ErreurMetier, Historique, LigneEcriture, Parametre,
                         Tiers, montant_affiche, param, vider_cache_parametres)
from production.models import Colis
from ventes import services as vs
from ventes.contrats import ANCIENS_TARIFS, clore_contrat, reprendre_anciens_tarifs, signer_contrat, tarif
from ventes.frais import A_COMPLETER, SAISI, Frais, commander_frais, resume
from ventes.models import (ChargeLogistique, ContratLogistique, ContratVente, Conteneur, EquivalentConteneur,
                           FraisSupplementaire, LigneSousContrat, OrdreVoyage, PrixReferenceCAF, SousContrat, TarifLogistique)
from ventes.services import generer_dus, generer_parafiscalite, scinder_sous_contrat, soumettre_sous_contrat

class Contrats(TestCase):
    """Le contrat d'un transporteur ou d'un transitaire, signé par la direction, porte sa grille de tarifs."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.kone = Tiers.objects.create(type='TRANSITAIRE', nom='Transports Test')
        cls.dg = User.objects.create_user('dg-test')
        cls.dg.groups.add(Group.objects.get(name=DG))
        cls.log = User.objects.create_user('log-test')
        cls.log.groups.add(Group.objects.get(name=LOG))

    def setUp(self):
        self.j = timezone.localdate()           # lue à chaque test : une exécution qui passe minuit reste juste

    def jours(self, n):
        return self.j + timedelta(days=n)

    def contrat(self, debut, fin, **tarifs):
        c = ContratLogistique.objects.create(prestataire=self.kone, objet='Transport export', date_debut=debut, date_fin=fin)
        for prestation, prix in tarifs.items():
            TarifLogistique.objects.create(contrat=c, prestation=prestation, prix_unitaire=prix)
        return c

    def test_la_direction_signe(self):
        c = self.contrat(self.j, self.jours(364), VOYAGE_SIMPLE=140000)
        with self.assertRaisesMessage(ErreurMetier, 'revient à la direction générale'):
            signer_contrat(c, self.log)
        signer_contrat(c, self.dg)
        c.refresh_from_db()
        self.assertEqual((c.statut, c.signe_par, c.date_signature), ('SIGNE', self.dg, self.j))
        self.assertTrue(c.numero.startswith('CTL-'))

    def test_un_contrat_signe_ou_clos_ne_se_signe_plus(self):
        c = self.contrat(self.j, self.jours(364), VOYAGE_SIMPLE=140000)
        signer_contrat(c, self.dg)
        for statut in ('SIGNE', 'CLOS'):
            with self.assertRaisesMessage(ErreurMetier, 'Ce contrat est déjà signé.'):
                signer_contrat(c, self.dg)
            c.refresh_from_db()
            self.assertEqual(c.statut, statut)
            if statut == 'SIGNE':
                clore_contrat(c, self.log)

    def test_seul_un_contrat_signe_se_clot(self):
        c = self.contrat(self.j, self.jours(364), VOYAGE_SIMPLE=140000)
        for statut in ('BROUILLON', 'CLOS'):
            with self.assertRaisesMessage(ErreurMetier, 'Seul un contrat signé se clôt.'):
                clore_contrat(c, self.log)
            c.refresh_from_db()
            self.assertEqual(c.statut, statut)
            if statut == 'BROUILLON':
                signer_contrat(c, self.dg)
                clore_contrat(c, self.log)

    def test_la_fin_du_contrat_ne_precede_pas_son_debut(self):
        c = ContratLogistique(prestataire=self.kone, objet='Transport export', date_debut=self.j, date_fin=self.jours(-1))
        with self.assertRaisesMessage(ValidationError, 'La fin du contrat précède son début.'):
            c.clean()
        c.date_fin = self.j
        c.clean()                                       # un contrat d'un jour est admis

    def test_sans_tarif_pas_de_signature(self):
        with self.assertRaisesMessage(ErreurMetier, 'Saisissez au moins un tarif'):
            signer_contrat(self.contrat(self.j, self.jours(30)), self.dg)

    def test_un_seul_contrat_signe_par_prestataire_a_une_date(self):
        a = self.contrat(self.j, self.jours(364), VOYAGE_SIMPLE=140000)
        signer_contrat(a, self.dg)
        with self.assertRaisesMessage(ErreurMetier, a.numero):
            signer_contrat(self.contrat(self.jours(100), self.jours(500), VOYAGE_SIMPLE=1), self.dg)
        signer_contrat(self.contrat(self.jours(365), self.jours(700), VOYAGE_SIMPLE=1), self.dg)      # à la suite : accepté
        clore_contrat(a, self.log)
        signer_contrat(self.contrat(self.j, self.jours(30), VOYAGE_SIMPLE=1), self.dg)                 # un contrat clos ne bloque plus

    def test_tarif_en_vigueur(self):
        c = self.contrat(self.j, self.jours(364), VOYAGE_SIMPLE=140000)
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', self.j))                          # en préparation
        signer_contrat(c, self.dg)
        self.assertEqual(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(10)), (c, 140000))
        self.assertIsNone(tarif(self.kone, 'TRANSIT', self.j))                                # prestation non tarifée
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(-1)))                 # avant le début
        clore_contrat(c, self.log)
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', self.j))

    def test_un_contrat_echu_ne_tarife_plus(self):
        """Passé son terme, un contrat resté signé ne couvre plus rien ; le contrat qui lui succède prend le relais."""
        c = self.contrat(self.j, self.jours(30), VOYAGE_SIMPLE=140000)
        signer_contrat(c, self.dg)
        self.assertEqual(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(30)), (c, 140000))     # le dernier jour compte
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(31)))                 # le lendemain du terme
        suivant = self.contrat(self.jours(40), self.jours(70), VOYAGE_SIMPLE=150000)
        signer_contrat(suivant, self.dg)
        self.assertIsNone(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(35)))                 # entre les deux contrats
        self.assertEqual(tarif(self.kone, 'VOYAGE_SIMPLE', self.jours(40)), (suivant, 150000))

    def test_un_tarif_est_positif(self):
        with self.assertRaises(ValidationError):
            TarifLogistique(contrat=self.contrat(self.j, self.j), prestation='TRANSIT', prix_unitaire=0).full_clean()

    def test_un_tarif_en_double_est_refuse_sans_erreur(self):
        c = self.contrat(self.j, self.jours(30), TRANSIT=120000)
        self.client.force_login(self.log)
        ajout = reverse('ligne_ajouter', args=['contrats-logistiques', c.pk, 'tarifs'])
        reponse = self.client.post(ajout, {'tarifs-prestation': 'TRANSIT', 'tarifs-prix_unitaire': '130000'}, follow=True)
        self.assertContains(reponse, 'existe déjà')
        self.assertEqual(list(c.tarifs.values_list('prestation', 'prix_unitaire')), [('TRANSIT', 120000)])
        autre = TarifLogistique.objects.create(contrat=c, prestation='VOYAGE_SIMPLE', prix_unitaire=150000)
        modifier = reverse('ligne_modifier', args=['contrats-logistiques', c.pk, 'tarifs', autre.pk])
        reponse = self.client.post(modifier, {'prestation': 'TRANSIT', 'prix_unitaire': '150000'})
        self.assertContains(reponse, 'existe déjà')                      # formulaire réaffiché avec l'erreur
        autre.refresh_from_db()
        self.assertEqual(autre.prestation, 'VOYAGE_SIMPLE')

    def test_le_contrat_ne_se_passe_qu_avec_un_prestataire_actif(self):
        retire = Tiers.objects.create(type='TRANSITAIRE', nom='Transitaire retiré', actif=False)
        self.client.force_login(self.log)
        choix = self.client.get('/e/contrats-logistiques/nouveau/').context['form'].fields['prestataire'].queryset
        self.assertIn(self.kone, choix)
        self.assertNotIn(retire, choix)

    def test_ecran_des_contrats(self):
        c = self.contrat(self.j, self.jours(30), TRANSIT=120000)
        self.client.force_login(self.log)
        self.assertEqual(self.client.get('/e/contrats-logistiques/').status_code, 200)
        self.client.force_login(self.dg)
        self.assertContains(self.client.get(f'/e/contrats-logistiques/{c.pk}/'), 'Signer')


class Demo(TestCase):
    """Le scénario de démonstration : un sous-contrat validé, un voyage, et les contrats signés du transporteur et du
    transitaire."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def setUp(self):
        self.j = timezone.localdate()
        self.sc, self.voyage = SousContrat.objects.get(), OrdreVoyage.objects.get()
        self.transporteur, self.transitaire = self.voyage.transporteur, self.sc.transitaire
        self.dg, self.achats, self.logistique = (User.objects.get(username=n) for n in ('dg', 'achats', 'logistique'))

    def au_terre_plein(self):
        """Le conteneur de démonstration, empoté et libéré, sort de l'usine et entre ce jour au terre-plein."""
        eq, conteneur = EquivalentConteneur.objects.get(sous_contrat=self.sc), self.sc.conteneurs.get()
        vs.envoyer_liberation(eq)
        vs.liberer_tout(eq)
        eq.refresh_from_db()
        eq.conteneur = conteneur
        eq.save()
        vs.apres_enregistrement_equivalent(eq)
        vs.valider_expedition(eq, data={'date': str(self.j)})
        conteneur.refresh_from_db()
        vs.receptionner_terre_plein(conteneur, data={'date': str(self.j)})
        self.voyage.refresh_from_db()


class CommandesDAppel(Demo):
    """Trois cas selon le prix : tarif du contrat, prix à compléter, montant saisi (§ 5.5.1)."""

    def test_prestation_tarifee_validee_d_office(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, 'Voyage test')], voyage=self.voyage)
        contrat = ContratLogistique.objects.get(prestataire=self.transporteur)
        self.assertEqual((cmd.statut, cmd.contrat_logistique, cmd.fournisseur), ('SOLDEE', contrat, self.transporteur))
        ligne = cmd.lignes.get()
        self.assertEqual((ligne.article.code, ligne.quantite, ligne.prix_unitaire, ligne.precision),
                         ('LOG-VOYAGE-SIMPLE', 1, 150000, 'Voyage test'))
        r = cmd.receptions.get()
        self.assertEqual((r.type, r.statut, r.date), ('TRAVAUX', 'VALIDEE', self.j))
        debit = LigneEcriture.objects.get(ecriture__piece=r.numero, debit__gt=0)
        self.assertEqual((debit.compte.numero, debit.debit), ('6181', 150000))
        credit = LigneEcriture.objects.get(ecriture__piece=r.numero, credit__gt=0)
        self.assertEqual((credit.compte.numero, credit.tiers), ('4081', self.transporteur))
        a = EcritureAnalytique.objects.get(piece=r.numero)
        self.assertEqual((a.activite, a.usine.code, a.grade), ('MISE_A_FOB', 'U01', None))
        self.assertIn(r.lignes.get(), [x['lr'] for x in a_facturer(self.transporteur)[0]])

    def test_la_commande_d_appel_nomme_son_contrat_et_son_prestataire(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, 'Voyage test')], voyage=self.voyage)
        self.client.force_login(self.achats)
        page = self.client.get(reverse('detail', args=['commandes-achat', cmd.pk]))
        self.assertContains(page, escape(f'{cmd.contrat_logistique.numero} — {self.transporteur.nom}'))

    def test_sous_contrat_impute_grade_et_usine(self):
        [cmd] = commander_frais(self.transitaire, self.j, [Frais('TRANSIT', 1, '1 conteneur')], sous_contrat=self.sc)
        a = EcritureAnalytique.objects.get(piece=cmd.receptions.get().numero)
        self.assertEqual((a.activite, a.grade.code, a.usine.code), ('MISE_A_FOB', 'TSR10', 'U01'))

    def test_sans_contrat_commande_a_completer(self):
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.assertEqual((cmd.statut, cmd.lignes.get().prix_unitaire, cmd.contrat_logistique), ('BROUILLON', 0, None))
        with self.assertRaisesMessage(ErreurMetier, 'Prix à compléter : LOG-VOYAGE-SIMPLE'):
            soumettre_commande(cmd, self.achats)
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        cmd.refresh_from_db()
        r = cmd.receptions.get()
        self.assertEqual((cmd.statut, r.statut, r.date), ('SOLDEE', 'VALIDEE', self.j))

    def test_montant_saisi_soumis_a_la_dg(self):
        cmds = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, ''),
                                                           Frais('IMMOBILISATION', 1, 'Attente au parc', 40000)],
                               voyage=self.voyage)
        self.assertEqual(sorted(c.statut for c in cmds), ['SOLDEE', 'SOUMISE'])
        soumise = next(c for c in cmds if c.statut == 'SOUMISE')
        ligne = soumise.lignes.get()
        self.assertEqual((ligne.article.code, ligne.prix_unitaire, ligne.precision), ('LOG-IMMOBILISATION', 40000, 'Attente au parc'))
        valider_commande(soumise, self.dg)
        self.assertEqual(soumise.receptions.get().statut, 'VALIDEE')

    def test_reception_datee_de_l_evenement(self):
        ContratLogistique.objects.update(statut='CLOS')
        passe = self.j - timedelta(days=5)
        [cmd] = commander_frais(self.transporteur, passe, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        self.assertEqual(cmd.receptions.get().date, passe)

    def test_reception_datee_du_jour_si_la_periode_est_verrouillee(self):
        ContratLogistique.objects.update(statut='CLOS')
        passe = self.j - timedelta(days=40)
        [cmd] = commander_frais(self.transporteur, passe, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur=str(self.j - timedelta(days=30)))
        vider_cache_parametres()
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        valider_commande(cmd, self.dg)
        self.assertEqual(cmd.receptions.get().date, self.j)

    def test_pas_d_avenant_sur_une_commande_logistique(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        CommandeAchat.objects.filter(pk=cmd.pk).update(statut='VALIDEE')
        cmd.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'se gère depuis la logistique (module 5)'):
            preparer_avenant(cmd, self.achats, {'motif': 'Erreur de tarif'})

    def test_prestataire_etranger_sans_dossier_d_import(self):
        Tiers.objects.filter(pk=self.transporteur.pk).update(etranger=True)
        self.transporteur.refresh_from_db()
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.assertFalse(DossierImport.objects.filter(commande=cmd).exists())
        self.assertEqual(cmd.statut, 'SOLDEE')

    def test_l_etat_de_la_commande_reste_au_journal_sans_etre_imprime(self):
        ContratLogistique.objects.update(statut='CLOS')
        cmds = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, ''),
                                                           Frais('IMMOBILISATION', 1, 'Attente au parc', 40000)],
                               voyage=self.voyage)
        for cmd, etat in zip(sorted(cmds, key=lambda c: c.statut), (A_COMPLETER, SAISI)):
            self.assertEqual(cmd.conditions, '')
            self.assertTrue(Historique.objects.filter(objet_type='Commande d\'achat', objet_id=str(cmd.pk), detail=etat).exists())
        brouillon = next(c for c in cmds if c.statut == 'BROUILLON')
        brouillon.lignes.update(prix_unitaire=160000)
        soumettre_commande(brouillon, self.achats)
        valider_commande(brouillon, self.dg)
        self.client.force_login(self.achats)
        self.assertNotContains(self.client.get(reverse('commande_imprimer', args=[brouillon.pk])), 'Prix à compléter')

    def test_le_numero_de_conteneur_suit_jusqu_a_la_facture(self):
        [cmd] = commander_frais(self.transitaire, self.j, [Frais('TRANSIT', 1, 'Conteneur MSCU4471203')], sous_contrat=self.sc)
        lr = cmd.receptions.get().lignes.get()
        self.client.force_login(User.objects.get(username='compta'))
        page = self.client.get(reverse('receptions_a_facturer') + f'?fournisseur={self.transitaire.pk}')
        self.assertContains(page, 'Conteneur MSCU4471203')
        facture = creer_facture(self.transitaire, 'FT-TEST-1', self.j, ligne_ids=[lr.pk])
        self.assertIn('Conteneur MSCU4471203', facture.lignes.get().libelle)

    def test_un_transitaire_se_commande(self):
        self.client.force_login(self.achats)
        self.assertContains(self.client.get(reverse('creer', args=['commandes-achat'])), self.transitaire.nom)

    def test_le_compte_rendu_donne_l_etat_de_chaque_commande(self):
        [tarifee] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.assertEqual(resume([tarifee]), f'Commandes de frais : {tarifee.numero} validée d\'office '
                                            f'(contrat {tarifee.contrat_logistique.numero}).')
        ContratLogistique.objects.update(statut='CLOS')
        a_completer, saisie = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, ''),
                                                                          Frais('IMMOBILISATION', 1, '', 40000)],
                                              voyage=self.voyage)
        self.assertEqual((a_completer.statut, saisie.statut), ('BROUILLON', 'SOUMISE'))
        self.assertEqual(resume([a_completer, saisie]), f'Commandes de frais : {a_completer.numero} à compléter par les '
                                                        f'achats ; {saisie.numero} soumise à la direction générale.')
        self.assertEqual(resume([]), '')


class Evenements(Demo):
    """Clôture du voyage, transfert au port et départ du navire passent commande au prestataire (§ 5.5.1)."""

    def test_cloture_du_voyage(self):
        self.au_terre_plein()
        self.voyage.frais_immobilisation, self.voyage.motif_immobilisation = 40000, 'Attente au parc armateur'
        self.voyage.save()
        message = vs.cloturer_voyage(self.voyage, self.logistique)
        lignes = LigneCommande.objects.filter(commande__voyage=self.voyage)
        self.assertEqual(sorted(lignes.values_list('article__code', 'commande__statut')),
                         [('LOG-IMMOBILISATION', 'SOUMISE'), ('LOG-VOYAGE-SIMPLE', 'SOLDEE')])
        self.assertEqual(lignes.get(article__code='LOG-IMMOBILISATION').precision, 'Attente au parc armateur')
        self.assertIn('validée d\'office', message)
        self.assertFalse(ChargeLogistique.objects.filter(voyage=self.voyage).exists())

    def test_transfert_au_port(self):
        self.au_terre_plein()
        Conteneur.objects.filter(sous_contrat=self.sc).update(date_terre_plein=self.j - timedelta(days=13))
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})
        cmd = CommandeAchat.objects.get(sous_contrat=self.sc)
        self.assertEqual(cmd.statut, 'SOLDEE')
        self.assertEqual(sorted(cmd.lignes.values_list('article__code', 'quantite', 'prix_unitaire')),
                         [('LOG-FRANCHISE', 1, 25000), ('LOG-HORS-FRANCHISE', 3, 5000), ('LOG-TRANSFERT-PORT', 1, 75000)])
        self.assertTrue(all('MSCU4471203' in p for p in cmd.lignes.values_list('precision', flat=True)))
        self.assertFalse(ChargeLogistique.objects.filter(sous_contrat=self.sc).exclude(type='DUS').exists())  # DUS : démo

    def test_prestation_sans_tarif_a_completer(self):
        TarifLogistique.objects.filter(prestation='HORS_FRANCHISE').delete()
        self.au_terre_plein()
        Conteneur.objects.filter(sous_contrat=self.sc).update(date_terre_plein=self.j - timedelta(days=13))
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})
        self.assertEqual(sorted(CommandeAchat.objects.filter(sous_contrat=self.sc).values_list('statut', flat=True)),
                         ['BROUILLON', 'SOLDEE'])

    def test_un_transfert_commande_chaque_transporteur(self):
        """Un second conteneur, venu par un autre transporteur sans contrat, attend au terre-plein."""
        self.au_terre_plein()
        autre = Tiers.objects.create(type='TRANSITAIRE', nom='Transports Bamba')
        v2 = OrdreVoyage.objects.create(usine=self.voyage.usine, transporteur=autre, vehicule='Camion 2', date=self.j,
                                        date_chargement=self.j)
        c2 = Conteneur.objects.create(voyage=v2, sous_contrat=self.sc, numero_serie='MSCU0000002')
        Conteneur.objects.filter(pk=c2.pk).update(statut='TERRE_PLEIN', date_terre_plein=self.j)
        EquivalentConteneur.objects.create(sous_contrat=self.sc, date=self.j, conteneur=c2)
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})
        self.assertEqual(dict(CommandeAchat.objects.filter(sous_contrat=self.sc).values_list('fournisseur__nom', 'statut')),
                         {self.transporteur.nom: 'SOLDEE', 'Transports Bamba': 'BROUILLON'})

    def test_depart_du_navire(self):
        self.au_terre_plein()
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})
        FraisSupplementaire.objects.create(sous_contrat=self.sc, libelle='Scellés supplémentaires', montant=15000)
        vs.expedier_sous_contrat(self.sc, self.logistique, {'date': str(self.j)})
        transit = LigneCommande.objects.get(commande__fournisseur=self.transitaire, article__code='LOG-TRANSIT')
        self.assertEqual((transit.quantite, transit.prix_unitaire, transit.commande.statut), (1, 120000, 'SOLDEE'))
        sup = LigneCommande.objects.get(article__code='LOG-SUPPLEMENT')
        self.assertEqual((sup.precision, sup.prix_unitaire, sup.commande.statut), ('Scellés supplémentaires', 15000, 'SOUMISE'))
        self.assertFalse(ChargeLogistique.objects.filter(sous_contrat=self.sc).exclude(type='DUS').exists())  # DUS : démo

    def test_expedition_sans_transitaire_refusee(self):
        self.au_terre_plein()
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})
        SousContrat.objects.filter(pk=self.sc.pk).update(transitaire=None)
        self.sc.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'Renseignez le transitaire'):
            vs.expedier_sous_contrat(self.sc, self.logistique, {'date': str(self.j)})
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.statut, 'VALIDE')
        self.assertFalse(Colis.objects.filter(equivalent__sous_contrat=self.sc, expedie=True).exists())


class DusParafiscalite(Demo):
    """Seuls le DUS et la parafiscalité restent générés aux taux des paramètres, au compte du transitaire (M5-2, M5-3)."""

    def setUp(self):
        super().setUp()
        ChargeLogistique.objects.filter(type='DUS').delete()       # la démonstration a déjà généré le DUS de son sous-contrat
        SousContrat.objects.filter(pk=self.sc.pk).update(numero_declaration='D-TEST-1', date_declaration=self.j,
                                                         poids_declare=20000)
        self.sc.refresh_from_db()
        PrixReferenceCAF.objects.update_or_create(mois=self.j.replace(day=1), defaults={'prix': 1000})

    def au_port_et_a_quai(self):
        """Le conteneur de démonstration entre au port ; un second, prévu sur le même voyage, reste à quai."""
        self.au_terre_plein()
        Conteneur.objects.create(voyage=self.voyage, sous_contrat=self.sc, numero_serie='MSCU0000003')
        vs.transferer_port(self.sc, self.logistique, {'date': str(self.j)})

    def test_dus_au_prix_caf_du_mois(self):
        generer_dus(self.sc, self.logistique)
        droits = D('1.5') * 1000 * 20000 / 100
        attendu = (droits + param('TS_DOUANE') + droits * param('TAUX_AGIOS_TRESOR') / 100
                   + droits * param('TAUX_GESTION_CREDIT') / 100).quantize(D('1'))
        dus = self.sc.charges.get(type='DUS')
        self.assertEqual((dus.montant, dus.tiers, dus.declaration), (attendu, self.transitaire, 'D-TEST-1'))

    def test_l_ecriture_du_dus_porte_ses_montants_entiers(self):
        """Le libellé d'une écriture tient en 150 caractères (PostgreSQL refuse plus) : celle du DUS porte la déclaration
        et ses quatre montants, entiers, même pour un numéro de déclaration de 40 caractères et des droits de plusieurs
        millions ; la réception garde le détail du calcul (taux × prix CAF × poids)."""
        SousContrat.objects.filter(pk=self.sc.pk).update(numero_declaration='D' * 40, poids_declare=1000000)
        self.sc.refresh_from_db()
        generer_dus(self.sc, self.logistique)
        dus = self.sc.charges.get(type='DUS')
        droits = D('1.5') * 1000 * 1000000 / 100
        agios, gestion = droits * param('TAUX_AGIOS_TRESOR') / 100, droits * param('TAUX_GESTION_CREDIT') / 100
        self.assertEqual(Ecriture.objects.get(piece=dus.numero).libelle,
                         f'DUS {"D" * 40} : droits {montant_affiche(droits)} + TS {montant_affiche(param("TS_DOUANE"))} + '
                         f'agios {montant_affiche(agios)} + gestion {montant_affiche(gestion)}')
        self.assertIn(f'droits {montant_affiche(droits)} (1,5 % × {montant_affiche(1000)}/kg', dus.libelle)

    def test_dus_refuse_sans_prix_caf(self):
        PrixReferenceCAF.objects.all().delete()
        with self.assertRaisesMessage(ErreurMetier, f'Saisissez le prix de référence CAF de {self.j:%m/%Y}'):
            generer_dus(self.sc, self.logistique)

    def test_parafiscalite_au_transitaire_sur_le_poids_declare(self):
        generer_parafiscalite(self.sc, self.logistique)
        p = self.sc.charges.get(type='PARAFISCALITE')
        self.assertEqual((p.montant, p.tiers), (20000 * 22, self.transitaire))
        self.assertIn(p, a_facturer(self.transitaire)[1])

    def test_declaration_complete_exigee(self):
        SousContrat.objects.filter(pk=self.sc.pk).update(poids_declare=None)
        self.sc.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'poids déclaré'):
            generer_parafiscalite(self.sc, self.logistique)

    def test_dus_sans_transitaire_refuse(self):
        SousContrat.objects.filter(pk=self.sc.pk).update(transitaire=None)
        self.sc.refresh_from_db()
        with self.assertRaisesMessage(ErreurMetier, 'transitaire'):
            generer_dus(self.sc, self.logistique)
        self.assertFalse(self.sc.charges.exists())

    def test_une_seule_fois_par_declaration(self):
        generer_dus(self.sc, self.logistique)
        generer_parafiscalite(self.sc, self.logistique)
        SousContrat.objects.filter(pk=self.sc.pk).update(numero_declaration='D-TEST-2')     # numéro corrigé après coup
        self.sc.refresh_from_db()
        for generer, message in ((generer_dus, 'Le DUS de ce sous-contrat est déjà généré.'),
                                 (generer_parafiscalite, 'La parafiscalité de ce sous-contrat est déjà générée.')):
            with self.assertRaisesMessage(ErreurMetier, message):
                generer(self.sc, self.logistique)
        autre = SousContrat.objects.get(pk=self.sc.pk)
        autre.pk = autre.id = None
        autre.numero, autre.numero_declaration = '', 'D-TEST-1'
        autre.save()
        with self.assertRaisesMessage(ErreurMetier, 'D-TEST-1'):
            generer_dus(autre, self.logistique)

    def test_scission_recopie_la_declaration(self):
        # Un conteneur au port, un autre à quai : la scission reporte le second et recopie la déclaration.
        self.au_port_et_a_quai()
        generer_dus(self.sc, self.logistique)
        nouveau = scinder_sous_contrat(self.sc, self.logistique) and SousContrat.objects.get(scinde_de=self.sc)
        self.assertEqual((nouveau.numero_declaration, nouveau.poids_declare), ('D-TEST-1', 20000))
        with self.assertRaisesMessage(ErreurMetier, 'déjà généré'):
            generer_dus(nouveau, self.logistique)

    def test_generation_atomique(self):
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur=str(self.j))
        vider_cache_parametres()
        with self.assertRaises(ErreurMetier):
            generer_dus(self.sc, self.logistique)
        self.assertFalse(ChargeLogistique.objects.filter(type='DUS').exists())

    def test_transitaire_obligatoire_a_la_soumission_et_modifiable_jusqu_a_l_expedition(self):
        brouillon = SousContrat.objects.get(pk=self.sc.pk)
        brouillon.pk = brouillon.id = None
        brouillon.numero, brouillon.statut, brouillon.transitaire = '', 'BROUILLON', None
        brouillon.save()
        LigneSousContrat.objects.create(sous_contrat=brouillon, contrat=self.sc.lignes.first().contrat, quantite=1000)
        with self.assertRaisesMessage(ErreurMetier, 'Renseignez le transitaire'):
            soumettre_sous_contrat(brouillon, self.logistique)
        ecran = REGISTRE['sous-contrats']
        self.assertIn('transitaire', ecran.champs_pour(self.sc))              # validé
        self.sc.statut = 'EXPEDIE'
        self.assertNotIn('transitaire', ecran.champs_pour(self.sc))

    def test_transitaire_complete_sur_un_sous_contrat_expedie_sans_transitaire(self):
        """Un sous-contrat expédié avant la mise à jour, sans transitaire : on le renseigne une fois, puis on génère le DUS."""
        SousContrat.objects.filter(pk=self.sc.pk).update(statut='EXPEDIE', transitaire=None)
        self.sc.refresh_from_db()
        ecran = REGISTRE['sous-contrats']
        self.assertIn('transitaire', ecran.champs_pour(self.sc))
        self.client.force_login(self.logistique)
        self.assertIn('transitaire', self.client.get(reverse('modifier', args=['sous-contrats', self.sc.pk])).context['form'].fields)
        SousContrat.objects.filter(pk=self.sc.pk).update(transitaire=self.transitaire)
        self.sc.refresh_from_db()
        self.assertNotIn('transitaire', ecran.champs_pour(self.sc))         # renseigné : il ne change plus
        generer_dus(self.sc, self.logistique)
        self.assertEqual(self.sc.charges.get(type='DUS').tiers, self.transitaire)

    def test_transitaire_fige_une_fois_le_dus_ou_la_parafiscalite_generes(self):
        ecran = REGISTRE['sous-contrats']
        self.assertIn('transitaire', ecran.champs_pour(self.sc))
        generer_parafiscalite(self.sc, self.logistique)
        self.assertNotIn('transitaire', ecran.champs_pour(self.sc))

    def test_une_autre_charge_ne_fige_pas_le_transitaire(self):
        """Seuls le DUS et la parafiscalité, générés au compte du transitaire, le figent : pas un transfert au port."""
        ChargeLogistique.objects.create(type='TRANSFERT_PORT', date=timezone.localdate(), sous_contrat=self.sc,
                                        libelle='Transfert terre-plein → port', montant=150000)
        self.assertIn('transitaire', REGISTRE['sous-contrats'].champs_pour(self.sc))

    def test_ecran_des_prix_caf(self):
        self.client.force_login(self.logistique)
        self.assertEqual(self.client.get('/e/prix-reference-caf/').status_code, 200)

    def test_le_prix_caf_est_positif(self):
        for prix in (0, -1):
            with self.assertRaisesMessage(ValidationError, 'Le prix de référence CAF est positif.'):
                PrixReferenceCAF(mois=date(2030, 5, 1), prix=prix).full_clean()
        PrixReferenceCAF(mois=date(2030, 5, 1), prix=D('0.01')).full_clean()

    def test_le_prix_caf_se_ramene_au_premier_du_mois_et_reste_unique_dans_le_mois(self):
        prix = PrixReferenceCAF(mois=date(2030, 5, 15), prix=1200)
        prix.full_clean()
        prix.save()
        self.assertEqual(prix.mois, date(2030, 5, 1))
        with self.assertRaises(ValidationError) as e:
            PrixReferenceCAF(mois=date(2030, 5, 20), prix=1300).full_clean()
        self.assertIn('mois', e.exception.message_dict)


class MiseAJour(Demo):
    """Une base existante : ses anciens tarifs deviennent des contrats à signer ; les achats complètent les prix manquants."""

    def test_anciens_tarifs_repris_en_contrats_brouillon(self):
        ContratLogistique.objects.all().delete()
        for cle, valeur in (('TARIF_VOYAGE_SIMPLE', '160000'), ('FRAIS_TRANSIT_CONTENEUR', '130000')):
            Parametre.objects.create(cle=cle, libelle=cle, valeur=valeur)
        contrats = reprendre_anciens_tarifs()
        self.assertEqual({c.prestataire for c in contrats}, {self.transporteur, self.transitaire})
        self.assertTrue(all(c.statut == 'BROUILLON' for c in contrats))
        transport = ContratLogistique.objects.get(prestataire=self.transporteur)
        self.assertEqual(dict(transport.tarifs.values_list('prestation', 'prix_unitaire')),
                         {'VOYAGE_SIMPLE': 160000, 'VOYAGE_BITRAIN': 250000, 'TRANSFERT_PORT': 75000, 'FRANCHISE': 25000,
                          'HORS_FRANCHISE': 5000})
        self.assertEqual(dict(ContratLogistique.objects.get(prestataire=self.transitaire).tarifs
                              .values_list('prestation', 'prix_unitaire')), {'TRANSIT': 130000})
        self.assertFalse(Parametre.objects.filter(cle__in=ANCIENS_TARIFS).exists())
        self.assertEqual(reprendre_anciens_tarifs(), [])                    # rejouable
        self.assertFalse(set(ANCIENS_TARIFS) & set(PARAMS_DEFAUT))
        ContratLogistique.objects.all().delete()        # sans ancien tarif ni contrat : rien n'est repris
        self.assertEqual(reprendre_anciens_tarifs(), [])
        self.assertFalse(ContratLogistique.objects.exists())

    def test_un_ancien_tarif_nul_n_est_pas_repris(self):
        """Un forfait laissé à zéro dans les anciens paramètres ne devient pas un tarif : un tarif est positif."""
        ContratLogistique.objects.all().delete()
        for cle, valeur in (('TARIF_VOYAGE_SIMPLE', '160000'), ('FORFAIT_FRANCHISE', '0')):
            Parametre.objects.create(cle=cle, libelle=cle, valeur=valeur)
        reprendre_anciens_tarifs()
        transport = ContratLogistique.objects.get(prestataire=self.transporteur)
        self.assertEqual(dict(transport.tarifs.values_list('prestation', 'prix_unitaire')),
                         {'VOYAGE_SIMPLE': 160000, 'VOYAGE_BITRAIN': 250000, 'TRANSFERT_PORT': 75000,
                          'HORS_FRANCHISE': 5000})

    def test_la_reprise_garde_les_autres_parametres(self):
        """Seuls les anciens tarifs quittent les paramètres généraux : un réglage de la société garde sa valeur."""
        ContratLogistique.objects.all().delete()
        Parametre.objects.create(cle='TARIF_VOYAGE_SIMPLE', libelle='TARIF_VOYAGE_SIMPLE', valeur='160000')
        Parametre.objects.update_or_create(cle='TAUX_DUS', defaults={'libelle': PARAMS_DEFAUT['TAUX_DUS'][0],
                                                                     'valeur': '2,75'})
        self.assertTrue(reprendre_anciens_tarifs())
        self.assertEqual(list(Parametre.objects.filter(cle='TAUX_DUS').values_list('valeur', flat=True)), ['2,75'])

    def test_le_contrat_repris_court_un_an_jusqu_a_la_veille_du_meme_jour(self):
        from ventes.contrats import _veille_du_meme_jour_l_an_prochain as fin
        self.assertEqual(fin(date(2026, 12, 2)), date(2027, 12, 1))
        self.assertEqual(fin(date(2027, 3, 1)), date(2028, 2, 29))
        self.assertEqual(fin(date(2028, 2, 29)), date(2029, 2, 28))       # pas de 29 février l'an suivant
        ContratLogistique.objects.all().delete()
        Parametre.objects.create(cle='TARIF_VOYAGE_SIMPLE', libelle='TARIF_VOYAGE_SIMPLE', valeur='160000')
        contrats = reprendre_anciens_tarifs()
        self.assertTrue(contrats)
        self.assertEqual({(c.date_debut, c.date_fin) for c in contrats}, {(self.j, fin(self.j))})

    def test_tache_des_achats(self):
        ContratLogistique.objects.update(statut='CLOS')
        commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        [tache] = [t for t in achats_taches(self.achats) if t[0] == 'Commandes de frais logistiques à compléter']
        self.assertEqual(tache[1], 1)
        self.client.force_login(self.achats)
        page = self.client.get(tache[2])
        self.assertEqual(len(page.context['page_obj']), 1)

    def test_le_lien_de_la_tache_ne_liste_que_les_commandes_logistiques(self):
        ContratLogistique.objects.update(statut='CLOS')
        [appel] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        autre = CommandeAchat.objects.create(fournisseur=Tiers.objects.get(nom='CFAO Équipement'), date=self.j,
                                             entrepot=appel.entrepot)                          # brouillon hors logistique
        [tache] = [t for t in achats_taches(self.achats) if t[0] == 'Commandes de frais logistiques à compléter']
        self.client.force_login(self.achats)
        self.assertEqual(list(self.client.get(tache[2]).context['page_obj']), [appel])
        brouillons = list(self.client.get(reverse('liste', args=['commandes-achat']) + '?statut=BROUILLON').context['page_obj'])
        self.assertIn(appel, brouillons)
        self.assertIn(autre, brouillons)

    def test_une_commande_d_appel_refusee_reste_dans_les_taches(self):
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        refuser_commande(cmd, self.dg, {'motif': 'Tarif trop élevé'})
        [tache] = [t for t in achats_taches(self.achats) if t[0] == 'Commandes de frais logistiques refusées']
        self.assertEqual(tache[1], 1)
        self.client.force_login(self.achats)
        self.assertEqual([c.pk for c in self.client.get(tache[2]).context['page_obj']], [cmd.pk])

    def test_seul_le_prix_se_complete(self):
        """Sur une commande d'appel, seul le prix d'une ligne se complète ; sur une commande libre, toute la ligne."""
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        ecran, ligne = REGISTRE['commandes-achat'], cmd.lignes.get()
        self.assertFalse(ecran.modifiable(cmd))
        self.client.force_login(self.achats)
        form = self.client.get(reverse('ligne_modifier', args=['commandes-achat', cmd.pk, 'lignes', ligne.pk])).context['form']
        self.assertEqual({n for n, f in form.fields.items() if not f.disabled}, {'prix_unitaire'})
        libre = CommandeAchat.objects.create(fournisseur=self.transporteur, date=self.j, entrepot=cmd.entrepot)
        l = LigneCommande.objects.create(commande=libre, article=ligne.article, quantite=1, prix_unitaire=1000)
        url = reverse('ligne_modifier', args=['commandes-achat', libre.pk, 'lignes', l.pk])
        self.assertEqual({n for n, f in self.client.get(url).context['form'].fields.items() if f.disabled}, set())

    def test_pas_de_ligne_ajoutee_a_une_commande_d_appel(self):
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        libre = CommandeAchat.objects.create(fournisseur=self.transporteur, date=self.j, entrepot=cmd.entrepot)
        self.client.force_login(self.achats)
        ajout = reverse('ligne_ajouter', args=['commandes-achat', cmd.pk, 'lignes'])
        self.assertNotContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), ajout)
        self.assertContains(self.client.get(f'/e/commandes-achat/{libre.pk}/'),
                            reverse('ligne_ajouter', args=['commandes-achat', libre.pk, 'lignes']))
        article = cmd.lignes.get().article
        reponse = self.client.post(ajout, {'lignes-article': article.pk, 'lignes-quantite': '1',
                                           'lignes-prix_unitaire': '1000'})
        self.assertEqual(reponse.status_code, 403)
        self.assertEqual(cmd.lignes.count(), 1)

    def test_les_fiches_montrent_les_commandes_de_frais(self):
        [cmd] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        self.client.force_login(self.logistique)
        self.assertContains(self.client.get(f'/e/voyages/{self.voyage.pk}/'), cmd.numero)
        self.client.force_login(self.achats)
        self.assertContains(self.client.get(f'/e/contrats-logistiques/{cmd.contrat_logistique.pk}/'), cmd.numero)


class Demonstration(Demo):
    def test_la_demonstration_montre_le_dus_sur_le_prix_caf(self):
        self.assertGreaterEqual(PrixReferenceCAF.objects.count(), 3)
        dus = ChargeLogistique.objects.get(type='DUS')
        self.assertEqual((dus.tiers, dus.declaration), (self.transitaire, self.sc.numero_declaration))
        self.assertEqual(ContratLogistique.objects.filter(statut='SIGNE').count(), 2)

    def test_les_contrats_de_demonstration_courent_douze_mois(self):
        for c in ContratLogistique.objects.filter(statut='SIGNE'):
            self.assertLessEqual(c.date_debut, self.j)
            self.assertGreaterEqual(c.date_fin, self.j + timedelta(days=364))


class Abandon(Demo):
    """Une commande d'appel dont personne ne veut s'abandonne, motif à l'appui ; elle garde au moins une ligne."""

    def a_completer(self, *frais):
        ContratLogistique.objects.update(statut='CLOS')
        [cmd] = commander_frais(self.transporteur, self.j, list(frais) or [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        return cmd

    def test_une_commande_d_appel_s_abandonne_avec_un_motif(self):
        cmd = self.a_completer()
        self.client.force_login(self.achats)
        url = reverse('action', args=['commandes-achat', cmd.pk, 'abandonner'])
        self.assertContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), url)
        self.client.post(url, {'motif': ''})
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'BROUILLON')
        self.client.post(url, {'motif': 'Voyage annulé par le client'})
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'ANNULEE')
        self.assertTrue(Historique.objects.filter(objet_type='Commande d\'achat', objet_id=str(cmd.pk), action='Abandon',
                                                  detail='Voyage annulé par le client').exists())
        [tache] = [t for t in achats_taches(self.achats) if t[0] == 'Commandes de frais logistiques à compléter']
        self.assertEqual(tache[1], 0)

    def test_une_commande_d_appel_refusee_s_abandonne(self):
        cmd = self.a_completer()
        cmd.lignes.update(prix_unitaire=160000)
        soumettre_commande(cmd, self.achats)
        refuser_commande(cmd, self.dg, {'motif': 'Tarif trop élevé'})
        acs.abandonner_commande(cmd, self.achats, {'motif': 'Prestation refusée par la direction'})
        cmd.refresh_from_db()
        self.assertEqual(cmd.statut, 'ANNULEE')

    def test_seule_une_commande_d_appel_en_brouillon_ou_refusee_s_abandonne(self):
        [soldee] = commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
        with self.assertRaisesMessage(ErreurMetier, 'brouillon ou refusée'):
            acs.abandonner_commande(soldee, self.achats, {'motif': 'Erreur'})
        libre = CommandeAchat.objects.create(fournisseur=self.transporteur, date=self.j, entrepot=soldee.entrepot)
        with self.assertRaisesMessage(ErreurMetier, 'frais logistiques'):
            acs.abandonner_commande(libre, self.achats, {'motif': 'Erreur'})
        self.client.force_login(self.achats)
        self.assertNotContains(self.client.get(f'/e/commandes-achat/{libre.pk}/'),
                               reverse('action', args=['commandes-achat', libre.pk, 'abandonner']))

    def test_la_derniere_ligne_d_une_commande_d_appel_reste(self):
        cmd = self.a_completer(Frais('TRANSFERT_PORT', 1, 'MSCU0000001'), Frais('TRANSFERT_PORT', 1, 'MSCU0000002'))
        premiere, derniere = cmd.lignes.order_by('pk')

        def retirer(ligne, commande=cmd):
            return reverse('ligne_supprimer', args=['commandes-achat', commande.pk, 'lignes', ligne.pk])
        self.client.force_login(self.achats)
        self.assertContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), retirer(premiere))
        self.client.post(retirer(premiere))
        self.assertEqual(list(cmd.lignes.all()), [derniere])
        self.assertNotContains(self.client.get(f'/e/commandes-achat/{cmd.pk}/'), retirer(derniere))
        self.client.post(retirer(derniere))
        self.assertEqual(list(cmd.lignes.all()), [derniere])
        libre = CommandeAchat.objects.create(fournisseur=self.transporteur, date=self.j, entrepot=cmd.entrepot)
        ligne = LigneCommande.objects.create(commande=libre, article=derniere.article, quantite=1, prix_unitaire=1000)
        self.client.post(retirer(ligne, libre))                              # une commande ordinaire : inchangé
        self.assertFalse(libre.lignes.exists())


class Requetes(Demo):
    """Les listes de commandes d'appel ne coûtent pas une requête par commande (§ 5.4)."""

    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.get(username='admin'))
        self.contrat = ContratLogistique.objects.get(prestataire=self.transporteur)

    def commandes(self, n):
        for _ in range(n):
            commander_frais(self.transporteur, self.j, [Frais('VOYAGE_SIMPLE', 1, '')], voyage=self.voyage)
            commander_frais(self.transitaire, self.j, [Frais('TRANSIT', 1, '')], sous_contrat=self.sc)

    def requetes(self, url):
        with CaptureQueriesContext(connection) as q:
            self.assertEqual(self.client.get(url).status_code, 200)
        return len(q)

    def test_le_nombre_de_requetes_ne_depend_pas_du_nombre_de_commandes(self):
        self.commandes(1)
        urls = [f'/e/contrats-logistiques/{self.contrat.pk}/', f'/e/voyages/{self.voyage.pk}/',
                f'/e/sous-contrats/{self.sc.pk}/', '/e/commandes-achat/']
        avant = [self.requetes(u) for u in urls]
        self.commandes(11)
        self.assertEqual([self.requetes(u) for u in urls], avant)

    def test_le_contrat_montre_ses_20_dernieres_commandes(self):
        self.commandes(25)
        cmds = list(self.contrat.commandes.order_by('-date', '-id'))
        page = self.client.get(f'/e/contrats-logistiques/{self.contrat.pk}/').content.decode()
        self.assertIn(cmds[0].numero, page)
        self.assertIn(cmds[19].numero, page)
        self.assertNotIn(cmds[20].numero, page)
        lien = reverse('liste', args=['commandes-achat']) + f'?q={self.contrat.numero}'
        self.assertIn(lien, page)
        self.assertEqual(self.client.get(lien).context['page_obj'].paginator.count, len(cmds))


class Doublons(Demo):
    """Une ligne en double sur une fiche (même contrat couvert deux fois) se refuse sans erreur 500."""

    def test_un_contrat_couvert_en_double_est_refuse_sans_erreur(self):
        brouillon = SousContrat.objects.get(pk=self.sc.pk)
        brouillon.pk = brouillon.id = None
        brouillon.numero, brouillon.statut = '', 'BROUILLON'
        brouillon.save()
        contrat = self.sc.lignes.first().contrat
        LigneSousContrat.objects.create(sous_contrat=brouillon, contrat=contrat, quantite=1000)
        self.client.force_login(self.logistique)
        ajout = reverse('ligne_ajouter', args=['sous-contrats', brouillon.pk, 'lignes'])
        reponse = self.client.post(ajout, {'lignes-contrat': contrat.pk, 'lignes-quantite': '500'}, follow=True)
        self.assertContains(reponse, 'existe déjà')
        self.assertEqual(brouillon.lignes.count(), 1)


class CoursDuSousContrat(Demo):
    """Le cours d'un sous-contrat ne se propose plus d'office : dans une société en francs CFA, l'euro prend sa parité
    fixe ; toute autre devise étrangère se saisit avant la soumission, et ne s'efface plus ensuite."""

    def brouillon(self, devise):
        contrat = self.sc.lignes.first().contrat
        ContratVente.objects.filter(pk=contrat.pk).update(devise=devise)
        brouillon = SousContrat.objects.create(date=self.j, usine=self.sc.usine, grade=self.sc.grade, armateur=self.sc.armateur,
                                               transitaire=self.transitaire,
                                               date_embarquement_prevue=self.sc.date_embarquement_prevue)
        LigneSousContrat.objects.create(sous_contrat=brouillon, contrat=contrat, quantite=1000)
        return brouillon

    def test_l_euro_prend_sa_parite_fixe_a_la_soumission(self):
        brouillon = self.brouillon('EUR')
        self.assertIsNone(brouillon.taux_change)
        soumettre_sous_contrat(brouillon, self.logistique)
        brouillon.refresh_from_db()
        self.assertEqual((brouillon.statut, brouillon.taux_change), ('SOUMIS', D('655.957')))

    def test_une_autre_devise_exige_son_cours_avant_la_soumission(self):
        brouillon = self.brouillon('USD')
        with self.assertRaisesMessage(ErreurMetier, 'Indiquez le cours du sous-contrat : unités de XOF pour 1 USD.'):
            soumettre_sous_contrat(brouillon, self.logistique)
        brouillon.refresh_from_db()
        self.assertEqual((brouillon.statut, brouillon.taux_change), ('BROUILLON', None))
        brouillon.taux_change = D('605')
        brouillon.save()
        soumettre_sous_contrat(brouillon, self.logistique)
        brouillon.refresh_from_db()
        self.assertEqual((brouillon.statut, brouillon.taux_change), ('SOUMIS', D('605')))

    def test_le_cours_d_un_sous_contrat_valide_ne_s_efface_pas(self):
        ContratVente.objects.filter(lignes_sous_contrat__sous_contrat=self.sc).update(devise='USD')
        self.sc.taux_change = None
        with self.assertRaises(ValidationError) as e:
            self.sc.full_clean()
        self.assertEqual(e.exception.message_dict, {'taux_change': ['Indiquez le cours du sous-contrat : unités de XOF '
                                                                    'pour 1 USD.']})
