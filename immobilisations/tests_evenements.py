"""Tests du lot 4 (module 3, § 5.3) : valeurs issues des événements d'une fiche et recalcul du plan, dépréciation,
réévaluation, unités d'œuvre, plusieurs factures, inventaire physique, import du parc et annulations."""
import io
from datetime import date, timedelta
from decimal import Decimal

import openpyxl

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.db.models import Count, Sum
from django.test import TestCase
from django.utils import timezone

from compta import services as cs
from compta.models import FactureFournisseur, LigneFacture
from core import approbations as ap
from core.crud import nombre
from core.ecrans import ACHATS, ADMIN, CDG, COMPTA, DG
from core.models import (CentreCout, CircuitApprobation, Compte, Ecriture, EcritureAnalytique, ErreurMetier, EtapeCircuit,
                         Historique, LigneEcriture, Parametre, Tiers, Usine)
from core.notifications import demandeurs
from immobilisations import services as s
from immobilisations.importation import COLONNES, importer_parc, modele_import, supprimer_import
from immobilisations.models import (CategorieImmobilisation, ComplementValeur, DemandeAnnulationImmobilisation,
                                    DepreciationImmobilisation, Immobilisation,
                                    ImportParc, InventaireImmobilisations, LigneInventaireImmobilisation,
                                    ReevaluationImmobilisation, SortieImmobilisation)
from immobilisations.tests import AidesFacture, Base, solde
from maintenance.models import Compteur, Equipement, Releve
from parc.models import Vehicule


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom, f'{nom}@example.com', 'x')
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


def lignes(ecriture):
    return sorted((l.compte.numero, l.debit, l.credit) for l in ecriture.lignes.all())


class Valeurs(Base):
    """§ 5.3.1 — les chiffres d'une fiche découlent de ses événements ; un événement recalcule le reste du plan."""

    def test_replanifier_sans_evenement_ne_change_rien(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.replanifier(i, date(2026, 4, 15)), 117)          # ramenée au 1er du mois
        e = list(i.echeances.order_by('date'))
        self.assertEqual([x.statut for x in e[:4]], ['COMPTABILISEE'] * 3 + ['PREVUE'])
        self.assertEqual({x.montant for x in e}, {100000})
        self.assertEqual((e[3].cumul, e[3].vnc, e[-1].date), (400000, 11600000, date(2035, 12, 31)))
        i.refresh_from_db()
        self.assertEqual((i.base_plan, i.date_effet_plan), (11700000, date(2026, 4, 1)))

    def test_replanifier_ne_recree_pas_un_mois_comptabilise(self):
        """Dotations passées jusqu'en mai ; un recalcul demandé au 1er avril repart de juin."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 5, 1))
        self.assertEqual(s.replanifier(i, date(2026, 4, 1)), 115)
        self.assertEqual(i.echeances.filter(date=date(2026, 4, 30)).count(), 1)
        i.refresh_from_db()
        self.assertEqual((i.base_plan, i.date_effet_plan), (11500000, date(2026, 6, 1)))

    def test_valeurs_de_la_fiche(self):
        i = self.en_service(amortissements_anterieurs=1200000, date_reprise=date(2026, 1, 1))
        s.comptabiliser_dotations(date(2026, 2, 1))                        # 2 × 90 000
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.depreciation(), i.vnc()),
                         (12000000, 1380000, 0, 10620000))
        annotee = Immobilisation.objects.avec_valeurs().get(pk=i.pk)
        with self.assertNumQueries(0):                                     # la liste lit les sommes annotées
            self.assertEqual((annotee.valeur_brute(), annotee.amortissements_cumules(), annotee.vnc()),
                             (12000000, 1380000, 10620000))

    def test_sortie_dans_un_mois_anterieur_au_recalcul(self):
        """Plan recalculé à partir d'avril, mars encore à comptabiliser : une sortie au 20 mars compte vingt jours de
        l'échéance de mars."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 2, 1))
        s.replanifier(i, date(2026, 4, 1))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 20), type='REBUT')
        self.assertEqual(sortie.apercu()['complement'], 66667)
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (266667, 11733333))

    def test_le_parc_ne_depend_pas_du_nombre_de_fiches(self):
        """Liste des fiches et page du parc : quatre fiches de plus, dotées, ne changent pas le nombre de requêtes."""
        self.client.force_login(User.objects.create_superuser('controle', 'controle@example.com', 'x'))
        pages = (reverse('liste', args=['immobilisations']), reverse('immobilisations-parc'))

        def requetes():
            nombres = []
            for adresse in pages:
                with CaptureQueriesContext(connection) as capture:
                    self.assertEqual(self.client.get(adresse).status_code, 200)
                nombres.append(len(capture))
            return nombres

        self.en_service()
        s.comptabiliser_dotations(date(2026, 1, 1))
        avant = requetes()
        for n in range(4):
            self.en_service(designation=f'Presse {n}', valeur=6000000)
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur')
        f = FactureFournisseur.objects.create(fournisseur=fournisseur, date=date(2026, 2, 10), reference='F-OPTIONS')
        for i in Immobilisation.objects.filter(designation__startswith='Presse '):
            LigneFacture.objects.create(facture=f, libelle=f'Option — {i.designation}', quantite=1, prix_unitaire=500000,
                                        categorie_immobilisation=self.materiel, immobilisation=i)
        cs.valider_facture(f)                                         # un complément de valeur sur chacune (§ 5.3.5)
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(requetes(), avant)


class Depreciations(Base):
    """§ 5.3.2 — dépréciation et reprise : écriture 6914 / 29x ou 29x / 7914, plan recalculé, sortie qui la solde."""

    def depreciation(self, i, montant, jour='2026-03-31', sens='DOTATION'):
        return DepreciationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour), sens=sens,
                                                         montant=montant, motif='Baisse de rendement')

    def deprecie(self):
        """Janvier à mars comptabilisés, puis 1 170 000 F de dépréciation au 31 mars : 90 000 F par mois dès avril."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        d = self.depreciation(i, 1170000)
        s.valider_depreciation(d)
        d.refresh_from_db()
        return i, d

    def test_dotation_6914_29x_avec_les_axes_et_plan_recalcule(self):
        i, d = self.deprecie()
        self.assertEqual(d.statut, 'VALIDEE')
        self.assertEqual(lignes(d.ecriture), [('2941', 0, 1170000), ('6914', 1170000, 0)])
        self.assertEqual((d.ecriture.journal.code, d.ecriture.piece, d.ecriture.date), ('OD', d.numero, date(2026, 3, 31)))
        a = EcritureAnalytique.objects.get(ligne__ecriture=d.ecriture)
        self.assertEqual((a.centre_cout.code, a.montant), ('PROD-U01', 1170000))
        self.assertEqual((i.depreciation(), i.vnc()), (1170000, 10530000))
        prevues = i.echeances.filter(statut='PREVUE').order_by('date')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}, prevues.first().date, prevues.last().date),
                         (117, {90000}, date(2026, 4, 30), date(2035, 12, 31)))
        self.assertEqual(Immobilisation.objects.avec_valeurs().get(pk=i.pk).depreciation(), 1170000)

    def test_reprise_7914_au_plus_le_solde(self):
        i, _ = self.deprecie()
        s.comptabiliser_dotations(date(2026, 4, 1))                       # avril : 90 000 F
        with self.assertRaisesMessage(ErreurMetier, 'solde'):
            s.valider_depreciation(self.depreciation(i, 1170001, '2026-04-30', 'REPRISE'))
        r = self.depreciation(i, 580000, '2026-04-30', 'REPRISE')
        s.valider_depreciation(r)
        r.refresh_from_db()
        self.assertEqual(lignes(r.ecriture), [('2941', 580000, 0), ('7914', 0, 580000)])
        self.assertEqual(EcritureAnalytique.objects.get(ligne__ecriture=r.ecriture).centre_cout.code, 'PROD-U01')
        self.assertEqual((i.depreciation(), i.vnc()), (590000, 11020000))
        self.assertEqual({e.montant for e in i.echeances.filter(statut='PREVUE')}, {95000})
        self.assertEqual(i.echeances.filter(statut='PREVUE').count(), 116)

    def test_les_dotations_anterieures_doivent_etre_comptabilisees(self):
        i = self.en_service()                                     # janvier à mars restent à comptabiliser
        with self.assertRaisesMessage(ErreurMetier, 'dotations'):
            s.valider_depreciation(self.depreciation(i, 100000))
        s.comptabiliser_dotations(date(2026, 2, 1))               # mars, daté du 31, reste dû au 31 mars
        with self.assertRaisesMessage(ErreurMetier, 'dotations'):
            s.valider_depreciation(self.depreciation(i, 100000))
        # Mars court encore au 15 : admise, au plus la valeur nette après la dotation de mars (11 700 000 F).
        with self.assertRaisesMessage(ErreurMetier, 'valeur nette'):
            s.valider_depreciation(self.depreciation(i, 11700001, '2026-03-15'))
        s.valider_depreciation(self.depreciation(i, 100000, '2026-03-15'))

    def test_controles(self):
        """Dotation au-delà de la valeur nette, montant nul, date future, période verrouillée, bien qui n'est pas en
        service : refusés, et rien n'est écrit."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))                       # valeur nette 11 700 000 F
        brouillon = self.immobilisation(designation='Presse')
        demain = (timezone.localdate() + timedelta(days=1)).isoformat()
        ecritures = Ecriture.objects.count()
        for document, message in ((self.depreciation(i, 11700001), 'valeur nette'), (self.depreciation(i, 0), 'positif'),
                                  (self.depreciation(i, 100000, demain), 'futur'),
                                  (self.depreciation(brouillon, 100000), 'en service')):
            with self.assertRaisesMessage(ErreurMetier, message):
                s.valider_depreciation(document)
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'valeur': '2026-03-31'})
        with self.assertRaisesMessage(ErreurMetier, 'verrouillée'):
            s.valider_depreciation(self.depreciation(i, 100000))
        self.assertEqual(Ecriture.objects.count(), ecritures)
        self.assertFalse(DepreciationImmobilisation.objects.filter(statut='VALIDEE').exists())
        self.assertEqual(i.echeances.filter(statut='PREVUE').count(), 117)

    def test_la_sortie_solde_la_depreciation(self):
        """Cession au 30/04/2026 à 10 000 000 F : valeur nette 10 440 000 F (12 000 000 − 390 000 − 1 170 000),
        moins-value 440 000 F ; l'écriture de sortie débite le 2941 de 1 170 000 F."""
        i, _ = self.deprecie()
        acheteur = Tiers.objects.create(type='CLIENT', nom='Repreneur de matériel', devise='XOF')
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), type='CESSION',
                                                     prix_cession=10000000, acquereur=acheteur)
        self.assertEqual(sortie.apercu(), {'brute': 12000000, 'complement': 90000, 'amortissements': 390000,
                                           'depreciation': 1170000, 'vnc': 10440000,
                                           'resultat': -440000})
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc, sortie.resultat), (390000, 10440000, -440000))
        self.assertEqual(lignes(Ecriture.objects.get(piece=sortie.numero)),
                         [('2411', 0, 12000000), ('2841', 390000, 0), ('2941', 1170000, 0), ('812', 10440000, 0)])
        i.refresh_from_db()
        self.assertEqual((i.amortissements_cumules(), i.depreciation(), i.vnc()), (10830000, 1170000, 0))

    def test_la_sortie_ne_precede_pas_une_depreciation(self):
        i, _ = self.deprecie()
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 20), type='REBUT')
        with self.assertRaisesMessage(ErreurMetier, 'dépréciation'):
            s.valider_sortie(sortie)

    def test_sortie_d_un_bien_sans_compte_de_depreciation(self):
        """Catégorie créée par l'utilisateur, sans compte 29x, et bien jamais déprécié : la mise au rebut passe, sans
        ligne de dépréciation."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        Immobilisation.objects.filter(pk=i.pk).update(compte_depreciation=None)
        CategorieImmobilisation.objects.filter(pk=self.materiel.pk).update(compte_depreciation=None)
        sortie = SortieImmobilisation.objects.create(immobilisation=Immobilisation.objects.get(pk=i.pk),
                                                     date=date(2026, 3, 31), type='REBUT', motif='Casse')
        s.valider_sortie(sortie)
        self.assertEqual(lignes(Ecriture.objects.get(piece=sortie.numero)),
                         [('2411', 0, 12000000), ('2841', 300000, 0), ('812', 11700000, 0)])

    def test_le_compte_de_la_categorie_rejoint_la_fiche_en_service(self):
        """Compte 29x renseigné sur la catégorie après la mise en service : la fiche le reprend à sa première
        dépréciation ; tant qu'il manque, le message renvoie à la catégorie, la fiche en service n'étant plus modifiable."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        Immobilisation.objects.filter(pk=i.pk).update(compte_depreciation=None)
        CategorieImmobilisation.objects.filter(pk=self.materiel.pk).update(compte_depreciation=None)
        with self.assertRaisesMessage(ErreurMetier, f'catégorie {self.materiel}'):
            s.valider_depreciation(self.depreciation(Immobilisation.objects.get(pk=i.pk), 1170000))
        CategorieImmobilisation.objects.filter(pk=self.materiel.pk).update(compte_depreciation=Compte.objects.get(numero='2941'))
        d = self.depreciation(Immobilisation.objects.get(pk=i.pk), 1170000)
        s.valider_depreciation(d)
        d.refresh_from_db()
        self.assertEqual(lignes(d.ecriture), [('2941', 0, 1170000), ('6914', 1170000, 0)])
        i.refresh_from_db()
        self.assertEqual(i.compte_depreciation.numero, '2941')

    def test_l_apercu_de_sortie_se_recoupe(self):
        """Rebut au 30/04/2026 après 1 170 000 F de dépréciation : valeur brute 12 000 000, amortissements 390 000,
        dépréciation soldée 1 170 000, valeur nette 10 440 000, avant comme après la validation."""
        i, _ = self.deprecie()
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), type='REBUT', motif='Casse')
        self.client.force_login(utilisateur('comptable', COMPTA))
        for etat in ('aperçu', 'validée'):
            page = self.client.get(reverse('detail', args=['sorties-immobilisations', sortie.pk])).content.decode()
            for libelle, montant in (('Valeur brute', 12000000), ('Amortissements cumulés à la sortie', 390000),
                                     ('Dépréciation soldée', 1170000), ('Valeur nette comptable', 10440000)):
                self.assertIn(f'<td>{libelle}</td><td class="num">{nombre(montant)}</td>', page, f'{etat} : {libelle}')
            if etat == 'aperçu':
                self.assertIn('la dépréciation soldée', page)
                s.valider_sortie(sortie)

    def test_le_parc_se_recoupe_apres_une_depreciation(self):
        """Page du parc et liste des fiches : valeur brute − amortissements − dépréciation = valeur nette."""
        self.deprecie()                         # brute 12 000 000, amortissements 300 000, dépréciation 1 170 000
        self.client.force_login(utilisateur('comptable', COMPTA))
        parc = self.client.get(reverse('immobilisations-parc')).content.decode()
        self.assertIn(f'<div class="v">{nombre(1170000)}</div><div class="l">Dépréciations</div>', parc)
        self.assertIn(''.join(f'<td class="num">{nombre(m)}</td>' for m in (12000000, 300000, 1170000, 10530000)), parc)
        self.assertIn('FCFA de valeur brute', parc)
        liste = self.client.get(reverse('liste', args=['immobilisations']))
        self.assertEqual(liste.context['entetes'][5:8], ['Valeur brute', 'Amortissements cumulés', 'Dépréciation'])

    def test_initialiser_complete_le_compte_de_depreciation(self):
        i = self.en_service()
        Immobilisation.objects.filter(pk=i.pk).update(compte_depreciation=None)
        self.materiel.__class__.objects.filter(pk=self.materiel.pk).update(compte_depreciation=None)
        call_command('initialiser', verbosity=0)
        i.refresh_from_db()
        self.materiel.refresh_from_db()
        self.assertEqual((i.compte_depreciation.numero, self.materiel.compte_depreciation.numero), ('2941', '2941'))

    def test_ecran_de_saisie_et_droits(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.client.force_login(utilisateur('comptable', COMPTA))
        fiche = self.client.get(reverse('detail', args=['immobilisations', i.pk]))
        creer = reverse('creer', args=['depreciations-immobilisations']) + f'?immobilisation={i.pk}'
        self.assertContains(fiche, creer.replace('&', '&amp;'))
        self.assertEqual(self.client.get(creer).status_code, 200)
        reponse = self.client.post(reverse('creer', args=['depreciations-immobilisations']), {
            'immobilisation': i.pk, 'date': '2026-03-31', 'sens': 'DOTATION', 'montant': '1170000', 'motif': 'Expertise'})
        d = DepreciationImmobilisation.objects.get()
        self.assertRedirects(reponse, reverse('detail', args=['depreciations-immobilisations', d.pk]),
                             fetch_redirect_response=False)
        self.client.post(reverse('action', args=['depreciations-immobilisations', d.pk, 'valider']))
        d.refresh_from_db()
        self.assertEqual(d.statut, 'VALIDEE')
        self.client.force_login(utilisateur('controleur', CDG))
        self.assertEqual(self.client.get(reverse('detail', args=['depreciations-immobilisations', d.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse('action', args=['depreciations-immobilisations', d.pk, 'valider'])).status_code,
                         403)


class Reevaluations(Base):
    """§ 5.3.3 — réévaluation : amortissements éliminés, écart au 106, plan recalculé sur la valeur réévaluée."""

    def reevaluation(self, i, valeur, jour='2026-06-30', reference='Expertise CABEX 2026-114'):
        return ReevaluationImmobilisation.objects.create(immobilisation=i, date=date.fromisoformat(jour),
                                                         valeur_reevaluee=valeur, reference=reference)

    def reevalue(self):
        """Janvier à juin comptabilisés (600 000 F), puis réévaluation à 13 110 000 F au 30 juin."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))
        r = self.reevaluation(i, 13110000)
        s.valider_reevaluation(r)
        r.refresh_from_db()
        return i, r

    def test_elimine_les_amortissements_et_porte_l_ecart_au_106(self):
        i, r = self.reevalue()
        self.assertEqual((r.statut, r.amortissements_elimines, r.ecart), ('VALIDEE', 600000, 1710000))
        self.assertEqual(lignes(r.ecriture), [('106', 0, 1710000), ('2411', 0, 600000), ('2411', 1710000, 0),
                                              ('2841', 600000, 0)])
        self.assertEqual((r.ecriture.journal.code, r.ecriture.piece, r.ecriture.date), ('OD', r.numero, date(2026, 6, 30)))
        self.assertFalse(EcritureAnalytique.objects.filter(ligne__ecriture=r.ecriture).exists())
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.vnc()), (13110000, 0, 13110000))
        prevues = i.echeances.filter(statut='PREVUE').order_by('date')
        self.assertEqual((prevues.count(), {e.montant for e in prevues}, prevues.first().date, prevues.last().date),
                         (114, {115000}, date(2026, 7, 31), date(2035, 12, 31)))
        fiche = Immobilisation.objects.avec_valeurs().get(pk=i.pk)
        with self.assertNumQueries(0):
            self.assertEqual((fiche.valeur_brute(), fiche.amortissements_cumules(), fiche.vnc()), (13110000, 0, 13110000))

    def test_refusee_sous_la_valeur_nette_sans_reference_ou_avec_une_depreciation(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))                        # valeur nette 11 400 000 F
        ecritures = Ecriture.objects.count()
        with self.assertRaisesMessage(ErreurMetier, 'dépréciation'):         # une baisse passe par une dépréciation
            s.valider_reevaluation(self.reevaluation(i, 11400000))
        with self.assertRaisesMessage(ErreurMetier, 'expertise'):
            s.valider_reevaluation(self.reevaluation(i, 13110000, reference=' '))
        s.valider_depreciation(DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 30),
                                                                         montant=100000, motif='Panne'))
        with self.assertRaisesMessage(ErreurMetier, 'reprenez'):
            s.valider_reevaluation(self.reevaluation(i, 13110000))
        self.assertEqual(Ecriture.objects.count(), ecritures + 1)              # la seule dépréciation
        self.assertFalse(ReevaluationImmobilisation.objects.filter(statut='VALIDEE').exists())

    def test_un_evenement_ne_precede_ni_le_dernier_ni_un_mois_deja_dote(self):
        i, r = self.reevalue()
        avant = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 15), montant=1000, motif='Choc')
        with self.assertRaisesMessage(ErreurMetier, f'la réévaluation {r.numero}'):
            s.valider_depreciation(avant)
        s.comptabiliser_dotations(date(2026, 7, 1))                         # juillet : 115 000 F
        with self.assertRaisesMessage(ErreurMetier, 'comptabilisées jusqu\'au 31/07/2026'):
            s.valider_reevaluation(self.reevaluation(i, 14000000, '2026-06-30'))
        nouvelle = self.reevaluation(i, 14000000, '2026-07-31')
        s.valider_reevaluation(nouvelle)
        nouvelle.refresh_from_db()
        self.assertEqual((nouvelle.amortissements_elimines, nouvelle.ecart), (115000, 1005000))
        self.assertEqual((i.valeur_brute(), i.amortissements_cumules(), i.vnc()), (14000000, 0, 14000000))

    def test_la_sortie_apres_reevaluation(self):
        """Mise au rebut au 31/07/2026 : 2411 crédité de 13 110 000, 2841 débité de 115 000, 812 de 12 995 000 ; le 106
        reste créditeur de 1 710 000."""
        i, r = self.reevalue()
        with self.assertRaisesMessage(ErreurMetier, f'la réévaluation {r.numero}'):
            s.valider_sortie(SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 20), type='REBUT'))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 7, 31), type='REBUT', motif='Incendie')
        s.valider_sortie(sortie)
        self.assertEqual(lignes(Ecriture.objects.get(piece=sortie.numero)),
                         [('2411', 0, 13110000), ('2841', 115000, 0), ('812', 12995000, 0)])
        solde = LigneEcriture.objects.filter(compte__numero='106').aggregate(c=Sum('credit'), d=Sum('debit'))
        self.assertEqual(solde['c'] - solde['d'], 1710000)

    def test_ecran_de_saisie(self):
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, 6, 1))
        self.client.force_login(utilisateur('comptable', COMPTA))
        creer = reverse('creer', args=['reevaluations-immobilisations']) + f'?immobilisation={i.pk}'
        self.assertContains(self.client.get(reverse('detail', args=['immobilisations', i.pk])), creer.replace('&', '&amp;'))
        self.client.post(reverse('creer', args=['reevaluations-immobilisations']), {
            'immobilisation': i.pk, 'date': '2026-06-30', 'valeur_reevaluee': '13110000', 'reference': 'Expertise CABEX'})
        r = ReevaluationImmobilisation.objects.get()
        self.client.post(reverse('action', args=['reevaluations-immobilisations', r.pk, 'valider']))
        r.refresh_from_db()
        self.assertEqual(r.statut, 'VALIDEE')
        self.assertContains(self.client.get(reverse('detail', args=['immobilisations', i.pk])), r.numero)


class UnitesDOeuvre(Base):
    """§ 5.3.4 — amortissement par unités d'œuvre : chaque dotation suit les relevés du compteur du bien."""

    def unites(self, **champs):
        i = self.immobilisation(**{'methode': 'UNITES', 'unites_prevues': 10000, **champs})
        eq = Equipement.objects.create(code='SECH-T', designation='Séchoir test', usine=Usine.objects.get(code='U01'),
                                       centre_cout=i.centre_cout, immobilisation=i)
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        i.save()
        return i

    def relever(self, i, jour, valeur):
        Releve.objects.create(compteur=i.compteur, date=date.fromisoformat(jour), valeur=valeur)

    def en_marche(self):
        """Relevé de départ 1 000 h au 01/01/2026, puis 1 500 h fin janvier et 2 100 h fin février."""
        i = self.unites(releve_depart=1000)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.relever(i, '2026-01-31', 1500)
        self.relever(i, '2026-02-28', 2100)
        return i

    def test_la_mise_en_service_exige_le_releve_de_depart(self):
        i = self.unites()
        with self.assertRaisesMessage(ErreurMetier, 'Saisissez le relevé de départ du compteur au 01/01/2026'):
            s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.releve_depart = 1000
        i.save()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.assertEqual((i.compteur.releves.get().valeur, i.compteur.releves.get().date), (1000, date(2026, 1, 1)))
        self.assertFalse(i.echeances.exists())                      # pas d'échéancier calculé d'avance
        self.assertIsNone(i.taux())

    def test_le_releve_de_depart_est_celui_du_compteur(self):
        """Un relevé du compteur à la date de départ l'emporte sur la valeur saisie ; sans compteur, refus."""
        i = self.unites(releve_depart=900)
        self.relever(i, '2025-12-20', 950)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        i.refresh_from_db()
        self.assertEqual((i.releve_depart, i.compteur.releves.count()), (950, 1))
        sans = self.immobilisation(methode='UNITES', unites_prevues=5000, releve_depart=0, designation='Presse')
        with self.assertRaisesMessage(ErreurMetier, 'compteur'):
            s.mettre_en_service(sans, None, {'date': '2026-01-01'})
        with self.assertRaises(ValidationError) as e:
            self.immobilisation(methode='UNITES', designation='Sans unités').full_clean()
        self.assertIn('unites_prevues', e.exception.message_dict)
        m = self.materiel                                    # la durée n'est pas exigée en unités d'œuvre
        CategorieImmobilisation(code='ENGINS', libelle='Engins à l\'heure', methode='UNITES', duree=None,
                                compte_immobilisation=m.compte_immobilisation, compte_amortissement=m.compte_amortissement,
                                compte_dotation=m.compte_dotation).full_clean()

    def test_la_dotation_suit_les_unites_du_mois(self):
        i = self.en_marche()
        self.relever(i, '2026-01-15', 1200)                         # le dernier relevé du mois fait ses unités
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant', 'statut')),
                         [(date(2026, 1, 31), 600000, 'COMPTABILISEE'), (date(2026, 2, 28), 720000, 'COMPTABILISEE')])
        self.assertEqual(list(i.echeances.values_list('unites', 'cumul', 'vnc')),
                         [(500, 600000, 11400000), (600, 1320000, 10680000)])
        self.assertEqual(lignes(i.echeances.first().ecriture), [('2841', 0, 600000), ('6813', 600000, 0)])

    def test_sans_releve_pas_de_dotation_puis_rattrapage(self):
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 3, 1))
        self.assertEqual(s.releves_manquants(date(2026, 3, 1)), [i])
        self.assertEqual(s.releves_manquants(date(2026, 2, 1)), [])
        self.assertEqual(i.echeances.count(), 2)
        u = utilisateur('compta', COMPTA)
        self.client.force_login(u)
        page = self.client.get(reverse('immobilisations-dotations') + '?mois=2026-03').content.decode()
        self.assertIn('Relevé manquant', page)
        self.assertIn(reverse('detail', args=['equipements', i.compteur.equipement_id]), page)
        self.relever(i, '2026-04-30', 3300)
        self.assertEqual([(l['immobilisation'], l['montant']) for l in s.apercu_dotations(date(2026, 4, 1))], [(i, 1440000)])
        self.assertEqual(i.echeances.count(), 2)                     # l'aperçu ne crée rien
        s.comptabiliser_dotations(date(2026, 4, 1))
        self.assertEqual(i.echeances.order_by('date').last().montant, 1440000)    # 10 680 000 × 1 200 ÷ 8 900

    def test_plafonnee_au_reste_a_amortir(self):
        """Relevé de 13 000 h fin mai, après avril : 9 240 000 F, toute la valeur nette ; il ne reste rien à amortir."""
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.relever(i, '2026-04-30', 3300)
        s.comptabiliser_dotations(date(2026, 4, 1))
        self.relever(i, '2026-05-31', 13000)
        s.comptabiliser_dotations(date(2026, 5, 1))
        self.assertEqual(i.echeances.order_by('date').last().montant, 9240000)
        self.assertEqual(i.vnc(), 0)
        self.relever(i, '2026-06-30', 14000)
        s.comptabiliser_dotations(date(2026, 6, 1))
        self.assertEqual((i.echeances.count(), s.releves_manquants(date(2026, 7, 1))), (4, []))

    def test_reprise_en_cours_de_vie(self):
        """Mise en service 2020, reprise au 01/01/2026 avec 4 000 000 F d'antérieurs, 8 000 h restantes, relevé de
        départ 20 000 h : 400 h en janvier donnent 400 000 F."""
        i = self.unites(unites_prevues=8000, releve_depart=20000, amortissements_anterieurs=4000000,
                        date_reprise=date(2026, 1, 1), date_acquisition=date(2020, 1, 1))
        s.mettre_en_service(i, None, {'date': '2020-01-01'})
        self.assertEqual(i.compteur.releves.get().date, date(2026, 1, 1))
        self.relever(i, '2026-01-31', 20400)
        s.comptabiliser_dotations(date(2026, 1, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant')), [(date(2026, 1, 31), 400000)])

    def test_la_sortie_utilise_les_releves_jusqu_a_sa_date(self):
        """Après février, relevé de 2 575 h le 15/03/2026 et cession ce jour-là : complément de 570 000 F ; un relevé
        postérieur à la sortie n'y compte pas."""
        i = self.en_marche()
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.relever(i, '2026-03-15', 2575)
        self.relever(i, '2026-03-20', 2700)
        acheteur = Tiers.objects.create(type='CLIENT', nom='Repreneur de matériel', devise='XOF')
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 3, 15), type='CESSION',
                                                     prix_cession=10000000, acquereur=acheteur)
        self.assertEqual((sortie.apercu()['complement'], sortie.apercu()['vnc']), (570000, 10110000))
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual(list(i.echeances.order_by('date').values_list('date', 'montant', 'unites', 'statut'))[-1],
                         (date(2026, 3, 15), 570000, 475, 'COMPTABILISEE'))
        self.assertEqual((sortie.amortissements, sortie.vnc), (1890000, 10110000))

    def test_compteur_d_un_autre_bien_refuse(self):
        """Le compteur d'un équipement relié à une autre fiche : ValidationError sur le compteur ; celui d'un véhicule
        relié à la fiche est admis."""
        autre = self.immobilisation(designation='Presse')
        eq = Equipement.objects.create(code='PRESSE', designation='Presse', usine=Usine.objects.get(code='U01'),
                                       centre_cout=autre.centre_cout, immobilisation=autre)
        i = self.unites()
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        with self.assertRaises(ValidationError) as e:
            i.full_clean()
        self.assertIn('compteur', e.exception.message_dict)
        centre = CentreCout.objects.create(code='VH-T', libelle='Camion test', type='INDIRECT')
        camion = Vehicule.objects.create(immatriculation='4521 JK 01', type='CAMION', categorie='COLLECTE',
                                         usine=Usine.objects.get(code='U01'), centre_cout=centre, immobilisation=i)
        i.compteur = camion.compteur_principal()
        i.full_clean()

    def test_le_formulaire_ne_propose_que_les_compteurs_du_bien(self):
        i = self.unites()
        autre = Equipement.objects.create(code='PRESSE', designation='Presse', usine=Usine.objects.get(code='U01'),
                                          centre_cout=i.centre_cout)
        etranger = Compteur.objects.create(equipement=autre, type='HEURES')
        self.client.force_login(utilisateur('compta', COMPTA))
        form = self.client.get(reverse('modifier', args=['immobilisations', i.pk])).context['form']
        self.assertEqual(list(form.fields['compteur'].queryset), [i.compteur])
        self.assertNotIn(etranger, form.fields['compteur'].queryset)

    def test_suivi_et_projection(self):
        """Relevés 1 000 h au 01/01 et 2 200 h au 01/03 : 1 200 h consommées sur 10 000, 600 h par mois en moyenne sur
        les douze mois qui précèdent le dernier relevé (mois de 30 jours, comme `plan.py`), 14,7 mois restants."""
        i = self.unites(releve_depart=1000)
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        self.relever(i, '2026-03-01', 2200)
        suivi = s.suivi_unites(i)
        self.assertEqual((suivi['consommees'], suivi['prevues'], suivi['moyenne'], suivi['mois_restants']),
                         (1200, 10000, 600, Decimal('14.7')))
        self.assertEqual((suivi['comptabilise'], suivi['base_restante']), (0, 12000000))
        self.client.force_login(utilisateur('compta', COMPTA))
        page = self.client.get(reverse('detail', args=['immobilisations', i.pk])).content.decode()
        self.assertIn('Suivi des unités d\'œuvre', page)

    def test_pas_de_suivi_avant_la_mise_en_service_ni_pour_un_bien_lineaire(self):
        """Le suivi des unités d'œuvre ne s'affiche ni sur un bien par unités encore en brouillon, ni sur un bien amorti
        en linéaire, même en service."""
        brouillon, lineaire = self.unites(releve_depart=1000), self.en_service(designation='Presse')
        self.client.force_login(utilisateur('compta', COMPTA))
        for i in (brouillon, lineaire):
            page = self.client.get(reverse('detail', args=['immobilisations', i.pk]))
            self.assertEqual((page.context['suivi'], i.methode), (None, 'UNITES' if i == brouillon else 'LINEAIRE'))
            self.assertNotContains(page, 'Suivi des unités d\'œuvre')

    def test_une_dotation_due_sur_les_releves_est_signalee_au_controle_de_gestion(self):
        """Janvier et février relevés mais pas dotés : 1 320 000 F manquent au coût de revient le 15 mars. Le relevé du
        10 mars n'y compte pas : mars, mois en cours, n'est pas en retard."""
        from gestion import services as gs
        self.relever(self.en_marche(), '2026-03-10', 2400)
        alerte = lambda: next((a['message'] for a in gs.alertes(date(2026, 3, 15)) if a['code'] == 'DOTATIONS'), '')  # noqa: E731
        self.assertEqual(alerte(), '1\u202f320\u202f000 FCFA de dotations aux amortissements des mois \u00e9coul\u00e9s ne sont pas '
                                   'comptabilis\u00e9s : ils manquent au co\u00fbt de revient.')
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(alerte(), '')

    def test_la_moyenne_porte_sur_les_douze_mois_avant_le_dernier_releve(self):
        """Départ 1 000 h au 01/01/2025, 1 100 h au 01/03/2025, 5 000 h au 01/09/2025, 8 300 h au 01/03/2026 : la
        moyenne part du relevé du 01/03/2025, 360 jours avant le dernier — (8 300 − 1 100) ÷ 12 = 600 h par mois — et
        il reste 2 700 h, soit 4,5 mois."""
        i = self.unites(releve_depart=1000, date_acquisition=date(2025, 1, 1))
        s.mettre_en_service(i, None, {'date': '2025-01-01'})
        for jour, valeur in (('2025-03-01', 1100), ('2025-09-01', 5000), ('2026-03-01', 8300)):
            self.relever(i, jour, valeur)
        suivi = s.suivi_unites(i)
        self.assertEqual((suivi['consommees'], suivi['moyenne'], suivi['mois_restants']), (7300, 600, Decimal('4.5')))

    def test_depreciation_d_un_bien_en_unites_exige_ses_dotations_a_jour(self):
        """Janvier relevé mais pas doté : une dépréciation au 15/02/2026 est refusée ; après la dotation de janvier, admise."""
        i = self.en_marche()
        d = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 2, 15), sens='DOTATION',
                                                      montant=100000, motif='Panne')
        with self.assertRaisesMessage(ErreurMetier, 'restent à comptabiliser'):
            s.valider_depreciation(d)
        s.comptabiliser_dotations(date(2026, 1, 1))
        self.assertIn('les prochaines dotations suivront les relevés du compteur', s.valider_depreciation(d))
        d.refresh_from_db()
        self.assertEqual(d.statut, 'VALIDEE')


class FacturesMultiples(AidesFacture):
    """§ 5.3.5 — plusieurs lignes, de plusieurs factures, pour une fiche : sa valeur augmente tant qu'elle est à mettre en
    service ; en service, c'est un complément de valeur, et le plan est recalculé à partir de la date de la facture."""

    def batiments(self):
        return CategorieImmobilisation.objects.get(code='BATIMENTS')            # en cours 239, en service 231, 20 ans

    def test_deux_factures_sur_une_fiche_a_mettre_en_service(self):
        f1 = self.facture(self.presse())                                       # 8 000 000
        cs.valider_facture(f1)
        i = Immobilisation.objects.get()
        f2 = self.facture(self.presse(libelle='Installation de la presse', prix_unitaire=4000000, immobilisation=i))
        cs.valider_facture(f2)
        i.refresh_from_db()
        self.assertEqual((Immobilisation.objects.count(), i.valeur), (1, 12000000))
        self.assertEqual(sorted(i.lignes_facture.values_list('valeur_immobilisee', flat=True)), [4000000, 8000000])
        self.assertEqual((i.facture(), solde('2411'), i.complements.count()), (f1, 12000000, 0))
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual(set(i.echeances.values_list('montant', flat=True)), {100000})    # 12 000 000 F sur 10 ans

    def test_la_mise_en_service_vire_ce_que_les_factures_ont_porte_a_l_en_cours(self):
        """Fiche saisie à la main pour 6 000 000 F, puis une facture de travaux reçus au 2411 (3 000 000 F) et d'une
        toiture (2 000 000 F), toutes deux rattachées : elles vont au 239, l'en-cours de la fiche, et sa valeur passe à
        11 000 000 F, qui ne se modifie plus à la main ; la mise en service vire au 231 les seuls 5 000 000 F du 239."""
        i = self.immobilisation(designation='Magasin', categorie=self.batiments(), valeur=6000000)
        f = self.facturer(self.commande(3000000, self.bon()))
        f.lignes.update(categorie_immobilisation=self.batiments(), immobilisation=i)
        LigneFacture.objects.create(facture=f, libelle='Toiture du magasin', quantite=1, prix_unitaire=2000000,
                                    categorie_immobilisation=self.batiments(), immobilisation=i)
        cs.valider_facture(f)
        i.refresh_from_db()
        self.assertEqual((i.valeur, i.compte_acquisition.numero, solde('2411'), solde('239')), (11000000, '239', 0, 5000000))
        i.valeur = 12000000
        with self.assertRaises(ErreurMetier):
            i.save()
        i.refresh_from_db()
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual((solde('239'), solde('231')), (0, 5000000))

    def test_complement_sur_une_fiche_en_service(self):
        """Bâtiment de 24 000 000 F (en cours 239), en service au 01/01/2026, dotations de janvier à mars passées ; une
        facture du 10/04/2026 de 2 370 000 F rattachée débite le 231 (pas le 239), crée un complément daté du 10/04 et
        recalcule le plan dès avril : 237 échéances de 110 000 F. Mis au rebut fin avril, le bien solde le 231,
        complément compris."""
        cs.valider_facture(self.facture({'libelle': 'Hangar', 'categorie_immobilisation': self.batiments(),
                                         'prix_unitaire': 24000000}, jour=date(2025, 12, 15)))
        i = Immobilisation.objects.get()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        s.comptabiliser_dotations(date(2026, 3, 1))
        f = self.facture({'libelle': 'Extension du hangar', 'categorie_immobilisation': self.batiments(),
                          'prix_unitaire': 2370000, 'immobilisation': i}, jour=date(2026, 4, 10))
        cs.valider_facture(f)
        self.assertEqual(lignes(Ecriture.objects.get(piece=f.numero)),
                         [('231', 2370000, 0), ('4451', 426600, 0), ('481', 0, 2796600)])
        complement = i.complements.get()
        self.assertEqual((complement.date, complement.montant, complement.ligne_facture),
                         (date(2026, 4, 10), 2370000, f.lignes.get()))
        i.refresh_from_db()
        self.assertEqual((i.valeur, i.valeur_brute(), i.vnc()), (24000000, 26370000, 26070000))
        d = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 5), sens='DOTATION',
                                                      montant=100000, motif='Fissures')
        with self.assertRaisesMessage(ErreurMetier, f'précéder le complément de valeur de la facture {f.numero}'):
            s.valider_depreciation(d)                                  # les valeurs du bien sont celles d'après le complément
        d.delete()
        prevues = i.echeances.filter(statut='PREVUE')
        self.assertEqual((prevues.count(), set(prevues.values_list('montant', flat=True)), prevues.first().date,
                          prevues.last().date), (237, {110000}, date(2026, 4, 30), date(2045, 12, 31)))
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), type='REBUT',
                                                     motif='Effondrement de la charpente')
        s.valider_sortie(sortie)
        sortie.refresh_from_db()
        self.assertEqual((sortie.amortissements, sortie.vnc), (410000, 25960000))
        self.assertEqual((solde('239'), solde('231'), solde('2831')), (0, 0, 0))

    def test_une_reception_rattachee_a_une_fiche_a_mettre_en_service_rejoint_son_en_cours(self):
        """Hangar facturé au 239 (en cours), puis travaux reçus au 2411 et rattachés au hangar : la même écriture les vire au
        239, où attend la valeur de la fiche ; la mise en service vire le tout au 231."""
        cs.valider_facture(self.facture({'libelle': 'Hangar', 'categorie_immobilisation': self.batiments(),
                                         'prix_unitaire': 24000000}))
        i = Immobilisation.objects.get()
        f = self.facturer(self.commande(3000000, self.bon()))
        ligne = f.lignes.get()
        ligne.categorie_immobilisation, ligne.immobilisation = self.batiments(), i
        ligne.save()
        cs.valider_facture(f)
        i.refresh_from_db()
        self.assertEqual((i.valeur, solde('2411'), solde('239')), (27000000, 0, 27000000))
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        self.assertEqual((solde('239'), solde('231')), (0, 27000000))

    def test_une_reception_rattachee_a_une_fiche_en_service_est_viree_a_son_compte(self):
        """Travaux reçus au 2411 sur une commande d'investissement, facturés pour un bâtiment en service (231) : la même
        écriture vire leur valeur du 2411 au 231, et le complément la porte."""
        i = self.en_service(designation='Hangar', categorie=self.batiments(), valeur=24000000)
        f = self.facturer(self.commande(3000000, self.bon()))
        ligne = f.lignes.get()
        ligne.categorie_immobilisation, ligne.immobilisation = self.batiments(), i
        ligne.save()
        cs.valider_facture(f)
        self.assertEqual((solde('2411'), solde('231'), i.complements.get().montant, Immobilisation.objects.count()),
                         (0, 3000000, 3000000, 1))

    def test_pas_de_complement_sur_un_bien_dont_le_plan_est_termine(self):
        """Presse en service depuis 2016, amortie sur dix ans jusqu'au 31/12/2025 : un complément facturé en 2026 ne s'y
        amortirait plus ; le rattachement est refusé, sans rien comptabiliser."""
        i = self.en_service('2016-01-01', designation='Presse de 2016', date_acquisition=date(2016, 1, 1))
        f = self.facture(self.presse(libelle='Moteur neuf', prix_unitaire=3000000, immobilisation=i))
        with self.assertRaises(ValidationError) as e:
            f.lignes.get().full_clean()
        self.assertIn('immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'plus de dotation à courir'):
            cs.valider_facture(f)
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists(), i.complements.count()),
                         ('BROUILLON', False, 0))

    def test_pas_de_complement_sur_un_bien_dont_les_dernieres_dotations_sont_comptabilisees(self):
        """Séchoir amorti sur un an jusqu'au 31/03/2026, dotations comptabilisées jusqu'en mars : une facture de mars ne
        trouve plus de dotation à courir, même si des échéances de mars existent ; le rattachement est refusé."""
        i = self.en_service('2025-04-01', date_acquisition=date(2025, 4, 1), duree=1)
        s.comptabiliser_dotations(date(2026, 3, 1), immobilisation=i)
        self.assertEqual((i.echeances.filter(date__gte=date(2026, 3, 1)).count(), i.echeances.filter(statut='PREVUE').count()),
                         (1, 0))
        f = self.facture(self.presse(libelle='Brûleur neuf', prix_unitaire=3000000, immobilisation=i))
        with self.assertRaisesMessage(ValidationError, 'plus de dotation à courir à partir du 01/03/2026 (fin '
                                                       'd\'amortissement le 31/03/2026) : un complément de valeur'):
            f.lignes.get().full_clean()

    def test_la_validation_d_une_facture_est_d_un_seul_tenant(self):
        """Un échec après l'écriture de la facture — simulé ici à l'immobilisation de sa ligne — n'en laisse rien :
        ni écriture, ni fiche, et la facture reste à valider."""
        from unittest import mock
        f = self.facture(self.presse())
        with mock.patch('immobilisations.services.immobiliser_ligne', side_effect=ErreurMetier('Panne simulée')):
            with self.assertRaises(ErreurMetier):
                cs.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists()), ('BROUILLON', False))

    def test_rattachement_controle(self):
        """Une fiche d'une autre catégorie, une fiche sortie du parc, ou une ligne rattachée sans catégorie : la ligne est
        refusée à la saisie, et la validation de la facture aussi. Le formulaire ne propose pas les fiches sorties."""
        hangar = self.immobilisation(designation='Hangar', categorie=self.batiments())
        f = self.facture(self.presse(immobilisation=hangar))
        ligne = f.lignes.get()
        with self.assertRaises(ValidationError) as e:
            ligne.full_clean()
        self.assertIn('immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'BATIMENTS'):
            cs.valider_facture(f)
        reformee = self.en_service(designation='Presse réformée')
        s.valider_sortie(SortieImmobilisation.objects.create(immobilisation=reformee, date=date(2026, 1, 31), type='REBUT',
                                                             motif='Casse'))
        ligne.immobilisation = reformee
        ligne.save()
        with self.assertRaisesMessage(ErreurMetier, 'mise au rebut'):
            cs.valider_facture(f)
        ligne.categorie_immobilisation, ligne.compte = None, Compte.objects.get(numero='625')
        ligne.immobilisation = self.immobilisation(designation='Presse neuve')
        ligne.save()
        with self.assertRaises(ValidationError) as e:
            ligne.full_clean()
        self.assertIn('categorie_immobilisation', e.exception.message_dict)
        with self.assertRaisesMessage(ErreurMetier, 'catégorie'):
            cs.valider_facture(f)
        f.refresh_from_db()
        self.assertEqual((f.statut, Ecriture.objects.filter(piece=f.numero).exists()), ('BROUILLON', False))
        self.client.force_login(utilisateur('compta', COMPTA))
        reponse = self.client.get(reverse('detail', args=['factures-fournisseurs', f.pk]))
        form = next(t['form'] for t in reponse.context['tableaux'] if t['l'].attr == 'lignes')
        self.assertNotIn(reformee, form.fields['immobilisation'].queryset)
        self.assertIn(hangar, form.fields['immobilisation'].queryset)

    def test_la_fiche_liste_ses_factures_d_origine(self):
        """La fiche montre ses factures — facture, fournisseur, ligne et valeur — et, en service, ses compléments."""
        f1 = self.facture(self.presse())
        cs.valider_facture(f1)
        i = Immobilisation.objects.get()
        f2 = self.facture(self.presse(libelle='Installation de la presse', prix_unitaire=4000000, immobilisation=i))
        cs.valider_facture(f2)
        i.refresh_from_db()
        s.mettre_en_service(i, None, {'date': '2026-04-01'})
        f3 = self.facture(self.presse(libelle='Capot insonorisant', prix_unitaire=600000, immobilisation=i),
                          jour=date(2026, 5, 6))
        cs.valider_facture(f3)
        self.client.force_login(utilisateur('compta', COMPTA))
        reponse = self.client.get(reverse('detail', args=['immobilisations', i.pk]))
        tableaux = {t['l'].titre: [o for o, _ in t['objets']] for t in reponse.context['tableaux']}
        self.assertEqual([(l.facture, l.facture.fournisseur, l.libelle, l.valeur_immobilisee)
                          for l in tableaux['Factures d\'origine']],
                         [(f1, self.constructeur, 'Presse à balles', 8000000),
                          (f2, self.constructeur, 'Installation de la presse', 4000000),
                          (f3, self.constructeur, 'Capot insonorisant', 600000)])
        self.assertEqual([(c.date, c.montant, c.ligne_facture.facture) for c in tableaux['Compléments de valeur']],
                         [(date(2026, 5, 6), 600000, f3)])
        page = reponse.content.decode()
        for texte in (f1.numero, f2.numero, f3.numero, 'Constructeur', 'Installation de la presse', '4\u202f000\u202f000'):
            self.assertIn(texte, page)

    def test_une_base_existante_garde_ses_liens(self):
        """Mise à jour : le lien d'une ligne vers la fiche née d'elle survit au passage en clé étrangère, et la migration
        lui donne la valeur que la ligne a portée à la fiche."""
        from importlib import import_module
        from django.apps import apps
        cs.valider_facture(self.facture(self.presse()))
        LigneFacture.objects.update(valeur_immobilisee=None)             # comme avant la migration
        import_module('compta.migrations.0009_plusieurs_factures_par_fiche').renseigner_valeur_immobilisee(apps, None)
        self.assertEqual(list(LigneFacture.objects.values_list('immobilisation__designation', 'valeur_immobilisee')),
                         [('Presse à balles', 8000000)])


class Inventaires(Base):
    """§ 5.3.6 — inventaire physique du parc : préparation, comptage, clôture et état des écarts."""

    def setUp(self):
        self.compta = utilisateur('compta', COMPTA)

    def parc_u01(self):
        """À U01 : le séchoir et la presse en service à l'« Atelier A », un broyeur à mettre en service ; à U02, un groupe
        électrogène en service."""
        u01 = Usine.objects.get(code='U01')
        sechoir = self.en_service(usine=u01, localisation='Atelier A')
        presse = self.en_service(designation='Presse', usine=u01, localisation='Atelier A', numero_serie='PR-778')
        self.immobilisation(designation='Broyeur', usine=u01, localisation='Atelier A')
        self.en_service(designation='Groupe électrogène', usine=Usine.objects.get(code='U02'), localisation='Local technique')
        return sechoir, presse

    def pompe(self):
        return self.en_service(designation='Pompe', usine=Usine.objects.get(code='U01'), localisation='Station')

    def inventaire(self, **champs):
        return InventaireImmobilisations.objects.create(**{'date': date(2026, 6, 30), 'usine': Usine.objects.get(code='U01'),
                                                           'responsable': self.compta, **champs})

    def compter(self, ligne, **champs):
        for nom, valeur in champs.items():
            setattr(ligne, nom, valeur)
        ligne.full_clean()
        ligne.save()

    def url(self, nom, *args):
        return reverse(nom, args=['inventaires-immobilisations', *args])

    def test_preparer_charge_les_biens_en_service_du_site(self):
        """Deux fiches en service à U01, une à mettre en service, une en service sur un autre site : deux lignes, à
        vérifier, avec leur localisation attendue. Sans site, l'inventaire couvre tout le parc en service."""
        sechoir, presse = self.parc_u01()
        inv = self.inventaire()
        self.assertEqual((inv.numero[:4], inv.statut), ('INI-', 'BROUILLON'))
        s.preparer_inventaire(inv, self.compta)
        inv.refresh_from_db()
        self.assertEqual(inv.statut, 'EN_COURS')
        self.assertEqual([(l.immobilisation, l.designation, l.localisation_attendue, l.trouve, l.localisation)
                          for l in inv.lignes.all()],
                         [(sechoir, 'Séchoir 3', 'Atelier A', 'A_VERIFIER', ''), (presse, 'Presse', 'Atelier A', 'A_VERIFIER', '')])
        with self.assertRaisesMessage(ErreurMetier, 'déjà préparé'):
            s.preparer_inventaire(inv, self.compta)
        tout = self.inventaire(usine=None)
        s.preparer_inventaire(tout, self.compta)
        self.assertEqual(sorted(l.designation for l in tout.lignes.all()), ['Groupe électrogène', 'Presse', 'Séchoir 3'])

    def test_cloture_reporte_les_localisations_et_liste_les_ecarts(self):
        """Trouvée à « Atelier B » : la fiche y passe. Non trouvée : manquante, avec le lien de mise au rebut. Un bien
        non répertorié et un bien hors service figurent à l'état des écarts. Aucune sortie n'est créée. La presse est
        saisie de façon contradictoire (non trouvée, avec une localisation et un état) : elle reste manquante, sans plus ;
        la pompe, hors service, est trouvée à sa place ; le compresseur non répertorié, hors service lui aussi, ne
        figure qu'aux non répertoriés."""
        sechoir, presse = self.parc_u01()
        pompe = self.pompe()
        bascule = self.en_service(designation='Bascule', usine=Usine.objects.get(code='U01'), localisation='Quai')
        inv = self.inventaire()
        s.preparer_inventaire(inv, self.compta)
        ligne = {l.immobilisation: l for l in inv.lignes.all()}
        self.compter(ligne[bascule], trouve='OUI')                  # localisation constatée vide : à sa place
        self.compter(ligne[sechoir], trouve='OUI', localisation='Atelier B', etat='USAGE')
        self.compter(ligne[presse], trouve='NON', localisation='Atelier C', etat='HORS_SERVICE')
        self.compter(ligne[pompe], trouve='OUI', localisation='Station', etat='HORS_SERVICE')
        inconnu = LigneInventaireImmobilisation(inventaire=inv, designation='Compresseur sans plaque', localisation='Atelier B',
                                                etat='HORS_SERVICE', observation='Aucune étiquette')
        self.compter(inconnu)
        self.assertEqual(inconnu.trouve, 'OUI')
        self.client.force_login(self.compta)
        ecarts = reverse('immobilisations-ecarts-inventaire', args=[inv.pk])
        rebut = reverse('creer', args=['sorties-immobilisations']) + f'?immobilisation={presse.pk}&type=REBUT'
        provisoire = self.client.get(ecarts).content.decode()
        self.assertIn('provisoire', provisoire)
        self.assertNotIn(rebut, provisoire)                  # la décision attend la clôture
        s.cloturer_inventaire(inv, self.compta)
        for objet in (inv, sechoir, presse, pompe, bascule):
            objet.refresh_from_db()
        self.assertEqual(inv.statut, 'CLOTURE')
        self.assertEqual((sechoir.localisation, presse.localisation, pompe.localisation, bascule.localisation),
                         ('Atelier B', 'Atelier A', 'Station', 'Quai'))
        self.assertEqual(list(Historique.objects.filter(action='Localisation inventoriée').values_list('objet_id', 'detail')),
                         [(str(sechoir.pk), f'Atelier A → Atelier B (inventaire {inv.numero})')])
        etat = s.ecarts_inventaire(inv)
        self.assertEqual({cle: [l.immobilisation or l.designation for l in lignes] for cle, lignes in etat.items()},
                         {'manquants': [presse], 'non_repertories': ['Compresseur sans plaque'], 'hors_service': [pompe],
                          'deplaces': [sechoir]})
        self.assertFalse(SortieImmobilisation.objects.exists())
        page = self.client.get(ecarts).content.decode()
        self.assertIn(rebut, page)
        for texte in ('Compresseur sans plaque', 'Aucune étiquette', 'Pompe', 'Atelier B'):
            self.assertIn(texte, page)
        self.assertEqual(self.client.get(rebut).context['form'].initial, {'immobilisation': str(presse.pk), 'type': 'REBUT'})
        self.client.force_login(utilisateur('cdg', CDG))                 # le contrôle de gestion consulte, sans décider
        self.assertNotIn(rebut, self.client.get(ecarts).content.decode())
        self.client.force_login(self.compta)
        Immobilisation.objects.filter(pk=presse.pk).update(statut='REBUT')     # sortie du parc depuis : plus de lien
        self.assertNotIn(rebut, self.client.get(ecarts).content.decode())

    def test_cloture_refusee_avec_des_lignes_a_verifier(self):
        sechoir, presse = self.parc_u01()
        inv = self.inventaire()
        s.preparer_inventaire(inv, self.compta)
        self.compter(inv.lignes.get(immobilisation=sechoir), trouve='OUI', localisation='Atelier B')
        with self.assertRaisesMessage(ErreurMetier, f'1 bien reste à vérifier ({presse.numero})'):
            s.cloturer_inventaire(inv, self.compta)
        inv.refresh_from_db()
        sechoir.refresh_from_db()
        self.assertEqual((inv.statut, sechoir.localisation), ('EN_COURS', 'Atelier A'))
        with self.assertRaisesMessage(ErreurMetier, 'préparez'):
            s.cloturer_inventaire(self.inventaire(), self.compta)

    def test_feuille_de_comptage_par_localisation(self):
        """Une section par localisation attendue, dans l'ordre des localisations puis des numéros ; les biens déjà saisis
        comme non répertoriés n'y figurent pas (la feuille sert au comptage). Liens depuis l'inventaire une fois préparé."""
        pompe = self.pompe()
        sechoir, presse = self.parc_u01()
        inv = self.inventaire()
        self.client.force_login(self.compta)
        self.assertNotIn(reverse('immobilisations-feuille-comptage', args=[inv.pk]),
                         self.client.get(self.url('detail', inv.pk)).content.decode())
        s.preparer_inventaire(inv, self.compta)
        LigneInventaireImmobilisation.objects.create(inventaire=inv, designation='Établi', localisation='Atelier A')
        r = self.client.get(reverse('immobilisations-feuille-comptage', args=[inv.pk]))
        self.assertTemplateUsed(r, 'impression.html')
        self.assertEqual([(section['localisation'], [l.immobilisation for l in section['lignes']]) for section in r.context['sections']],
                         [('Atelier A', [sechoir, presse]), ('Station', [pompe])])
        page = r.content.decode()
        for texte in (inv.numero, 'PR-778', 'Biens non répertoriés', 'Trouvé', 'Localisation constatée'):
            self.assertIn(texte, page)
        detail = self.client.get(self.url('detail', inv.pk)).content.decode()
        self.assertIn(reverse('immobilisations-feuille-comptage', args=[inv.pk]), detail)
        self.assertIn(reverse('immobilisations-ecarts-inventaire', args=[inv.pk]), detail)

    def test_inventaire_de_tous_les_sites(self):
        """Sans site, une « Station » à U01 et une autre à U02 font deux sections de la feuille, chacune avec son site ;
        l'état des écarts situe chaque manquant sur son site."""
        u01, u02 = Usine.objects.get(code='U01'), Usine.objects.get(code='U02')
        pompe = self.pompe()
        pompe2 = self.en_service(designation='Pompe de reprise', usine=u02, localisation='Station')
        tout = self.inventaire(usine=None)
        s.preparer_inventaire(tout, self.compta)
        self.client.force_login(self.compta)
        r = self.client.get(reverse('immobilisations-feuille-comptage', args=[tout.pk]))
        self.assertEqual([(section['site'], section['localisation'], [l.immobilisation for l in section['lignes']])
                          for section in r.context['sections']], [(u01, 'Station', [pompe]), (u02, 'Station', [pompe2])])
        self.assertIn(f'{u02} — Station', r.content.decode())
        self.assertIn('Site', self.client.get(self.url('detail', tout.pk)).context['tableaux'][0]['entetes'])
        tout.lignes.update(trouve='NON')
        page = self.client.get(reverse('immobilisations-ecarts-inventaire', args=[tout.pk])).content.decode()
        self.assertIn(f'{u02} — Station', page)
        site = self.inventaire()                                      # un seul site : ni section ni état ne le répètent
        s.preparer_inventaire(site, self.compta)
        r = self.client.get(reverse('immobilisations-feuille-comptage', args=[site.pk]))
        self.assertEqual([(section['site'], section['localisation']) for section in r.context['sections']], [(None, 'Station')])

    def test_saisie_des_lignes_a_l_ecran(self):
        """Un bien attendu garde sa désignation et ne se retire pas ; un bien non répertorié exige sa désignation, est
        trouvé d'office et se retire tant que l'inventaire n'est pas clôturé. Le site ne change plus après la préparation."""
        sechoir, presse = self.parc_u01()
        inv = self.inventaire()
        s.preparer_inventaire(inv, self.compta)
        self.client.force_login(self.compta)
        attendue = inv.lignes.get(immobilisation=sechoir)
        self.client.post(self.url('ligne_modifier', inv.pk, 'lignes', attendue.pk),
                         {'designation': 'Autre chose', 'trouve': 'OUI', 'localisation': 'Atelier B', 'etat': 'USAGE'})
        attendue.refresh_from_db()
        self.assertEqual((attendue.designation, attendue.trouve, attendue.localisation, attendue.etat),
                         ('Séchoir 3', 'OUI', 'Atelier B', 'USAGE'))
        ajout = self.url('ligne_ajouter', inv.pk, 'lignes')
        self.client.post(ajout, {'lignes-designation': ' ', 'lignes-localisation': 'Cour'})
        self.assertEqual(inv.lignes.count(), 2)
        for designation in ('Compresseur', 'Établi'):
            self.client.post(ajout, {'lignes-designation': designation, 'lignes-localisation': 'Cour', 'lignes-trouve': 'NON'})
        compresseur, etabli = inv.lignes.filter(immobilisation=None).order_by('id')
        self.assertEqual((compresseur.designation, compresseur.trouve), ('Compresseur', 'OUI'))
        retirer = lambda l: self.url('ligne_action', inv.pk, 'lignes', l.pk, 'retirer')   # noqa: E731
        page = self.client.get(self.url('detail', inv.pk)).content.decode()
        self.assertNotIn('name="lignes-trouve"', page)
        self.assertIn('name="lignes-designation"', page)
        self.assertIn(retirer(compresseur), page)
        self.assertNotIn(retirer(attendue), page)
        self.client.post(retirer(attendue))
        self.client.post(retirer(compresseur))
        self.assertEqual(list(inv.lignes.values_list('designation', flat=True)), ['Séchoir 3', 'Presse', 'Établi'])
        self.assertNotIn('usine', self.client.get(self.url('modifier', inv.pk)).context['form'].fields)
        self.compter(inv.lignes.get(immobilisation=presse), trouve='OUI')
        s.cloturer_inventaire(inv, self.compta)
        self.client.post(retirer(etabli))
        self.assertTrue(inv.lignes.filter(pk=etabli.pk).exists())
        self.assertNotIn(retirer(etabli), self.client.get(self.url('detail', inv.pk)).content.decode())
        self.assertEqual(self.client.post(self.url('supprimer', inv.pk)).status_code, 404)    # clôturé : il fait foi
        self.assertTrue(InventaireImmobilisations.objects.filter(pk=inv.pk).exists())
        en_cours = self.inventaire()
        s.preparer_inventaire(en_cours, self.compta)
        self.client.post(self.url('supprimer', en_cours.pk))
        self.assertFalse(InventaireImmobilisations.objects.filter(pk=en_cours.pk).exists())

    def test_les_pages_ne_dependent_pas_du_nombre_de_biens(self):
        u01 = Usine.objects.get(code='U01')

        def requetes(n):
            for k in range(n):
                self.en_service(designation=f'Bien {k}', usine=u01, localisation=f'Atelier {k % 2}')
            inv = self.inventaire(usine=None)
            s.preparer_inventaire(inv, self.compta)
            for k in range(n):
                LigneInventaireImmobilisation.objects.create(inventaire=inv, designation=f'Établi {k}')
            inv.lignes.filter(immobilisation__isnull=False).update(trouve='NON')
            comptes = []
            for url in (self.url('detail', inv.pk), reverse('immobilisations-feuille-comptage', args=[inv.pk]),
                        reverse('immobilisations-ecarts-inventaire', args=[inv.pk])):
                self.assertEqual(self.client.get(url).status_code, 200)     # l'en-tête d'impression se met en cache
                with CaptureQueriesContext(connection) as c:
                    self.client.get(url)
                comptes.append(len(c))
            return comptes

        self.client.force_login(self.compta)
        self.assertEqual(requetes(2), requetes(6))

    def test_le_responsable_propose_est_qui_cree_l_inventaire(self):
        self.client.force_login(self.compta)
        self.assertEqual(self.client.get(self.url('creer')).context['form'].fields['responsable'].initial, self.compta.pk)

    def test_le_site_se_choisit_tant_que_l_inventaire_est_en_brouillon(self):
        """À la création et en brouillon, le site se choisit ; une fois les biens chargés, il ne change plus."""
        self.parc_u01()
        brouillon, prepare = self.inventaire(), self.inventaire()
        s.preparer_inventaire(prepare, self.compta)
        self.client.force_login(self.compta)
        for url, propose in ((self.url('modifier', brouillon.pk), True), (self.url('modifier', prepare.pk), False),
                             (self.url('creer'), True)):
            self.assertEqual('usine' in self.client.get(url).context['form'].fields, propose, url)

    def test_droits(self):
        """CDG et DG consultent (200) mais ne préparent ni ne clôturent (403)."""
        self.parc_u01()
        inv, compte = self.inventaire(), self.inventaire()
        s.preparer_inventaire(compte, self.compta)
        compte.lignes.update(trouve='OUI')
        for nom, role in (('cdg', CDG), ('dg', DG)):
            self.client.force_login(utilisateur(nom, role))
            for url in (self.url('liste'), self.url('detail', compte.pk),
                        reverse('immobilisations-feuille-comptage', args=[compte.pk]),
                        reverse('immobilisations-ecarts-inventaire', args=[compte.pk])):
                self.assertEqual(self.client.get(url).status_code, 200, url)
            self.assertEqual(self.client.post(self.url('action', inv.pk, 'preparer')).status_code, 403)
            self.assertEqual(self.client.post(self.url('action', compte.pk, 'cloturer')).status_code, 403)
            self.assertEqual(self.client.get(self.url('creer')).status_code, 403)
        inv.refresh_from_db()
        compte.refresh_from_db()
        self.assertEqual((inv.statut, compte.statut), ('BROUILLON', 'EN_COURS'))
        self.client.force_login(self.compta)
        self.client.post(self.url('action', inv.pk, 'preparer'))
        self.client.post(self.url('action', compte.pk, 'cloturer'))
        inv.refresh_from_db()
        compte.refresh_from_db()
        self.assertEqual((inv.statut, compte.statut), ('EN_COURS', 'CLOTURE'))


class Import(Base):
    """§ 5.3.7 — import en masse du parc existant : modèle, contrôles ligne à ligne, biens repris sans écriture, suppression
    d'un import tant qu'aucun de ses biens n'a vécu."""

    LIGNE = {'Désignation': 'Séchoir 1', 'Code catégorie': 'MATERIEL', 'Code site': 'U01', 'Localisation': 'Atelier A',
             'Date d\'acquisition': date(2018, 1, 1), 'Valeur': 12000000, 'Date de mise en service': date(2018, 1, 1),
             'Amortissements antérieurs': 9600000, 'Date de reprise': date(2026, 1, 1)}

    def setUp(self):
        self.compta = utilisateur('compta', COMPTA)

    def machine(self, code):
        return Equipement.objects.create(code=code, designation=f'Séchoir {code[-1]}', usine=Usine.objects.get(code='U01'),
                                         centre_cout=CentreCout.objects.get(code='MAINT-U01'))

    def lignes(self, *lignes):
        return [[ligne.get(c) for c in COLONNES] for ligne in lignes]

    def classeur(self, *lignes, colonnes=COLONNES):
        wb = openpyxl.Workbook()
        wb.active.append(colonnes)
        for ligne in self.lignes(*lignes):
            wb.active.append(ligne)
        sortie = io.BytesIO()
        wb.save(sortie)
        sortie.seek(0)
        return sortie

    def csv(self, *lignes):
        texte = lambda v: v.strftime('%d/%m/%Y') if isinstance(v, date) else '' if v is None else str(v)   # noqa: E731
        contenu = '\n'.join(';'.join(texte(v) for v in ligne) for ligne in [COLONNES] + self.lignes(*lignes))
        return io.BytesIO(contenu.encode('utf-8-sig'))

    def importer(self, *lignes, nom='parc.xlsx'):
        return importer_parc(self.csv(*lignes) if nom.endswith('.csv') else self.classeur(*lignes), nom, self.compta)

    def test_modele_a_telecharger(self):
        classeur = openpyxl.load_workbook(io.BytesIO(modele_import()))
        self.assertEqual(classeur.sheetnames, ['Parc', 'Mode d\'emploi'])
        self.assertEqual([c.value for c in classeur['Parc'][1]], COLONNES)
        self.assertGreater(classeur['Mode d\'emploi'].max_row, 5)
        self.client.force_login(self.compta)
        r = self.client.get(reverse('immobilisations-import-modele'))
        self.assertEqual(openpyxl.load_workbook(io.BytesIO(r.content)).sheetnames, ['Parc', 'Mode d\'emploi'])

    def test_import_cree_les_biens_sans_ecriture(self):
        """Un bien en service depuis 2018 (9 600 000 F d'antérieurs, reprise au 01/01/2026) et un bien à mettre en
        service : le premier est EN_SERVICE avec ses échéances dès janvier 2026, le second BROUILLON ; aucune écriture.
        Un bien dont la mise en service est à venir est créé à mettre en service, avec sa date."""
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Équipementier', code='F-EQUIP', devise='XOF')
        ecritures = Ecriture.objects.count()
        bientot = timezone.localdate() + timedelta(days=30)
        imp = self.importer(self.LIGNE, {'Désignation': 'Broyeur neuf', 'Code catégorie': 'MATERIEL', 'Code site': 'U01',
                                         'N° de série': 'BR-2026-01', 'Code fournisseur': 'F-EQUIP',
                                         'Date d\'acquisition': date(2026, 11, 20), 'Valeur': 3000000},
                            {**self.LIGNE, 'Désignation': 'Presse', 'Date de mise en service': bientot,
                             'Amortissements antérieurs': None, 'Date de reprise': None})
        self.assertEqual((imp.reference, imp.nombre, imp.fichier, imp.utilisateur),
                         (f'IMPORT-{imp.pk}', 3, 'parc.xlsx', self.compta))
        sechoir, broyeur, presse = imp.immobilisations.order_by('id')
        self.assertEqual((sechoir.statut, sechoir.usine.code, sechoir.localisation, sechoir.methode, sechoir.duree),
                         ('EN_SERVICE', 'U01', 'Atelier A', 'LINEAIRE', 10))
        premiere = sechoir.echeances.order_by('date').first()
        self.assertEqual((premiere.date, premiere.montant, premiere.statut), (date(2026, 1, 31), 100000, 'PREVUE'))
        self.assertEqual((sechoir.amortissements_cumules(), sechoir.vnc()), (9600000, 2400000))
        self.assertEqual((broyeur.statut, broyeur.echeances.count(), broyeur.fournisseur, broyeur.numero_serie),
                         ('BROUILLON', 0, fournisseur, 'BR-2026-01'))
        self.assertEqual((presse.statut, presse.date_mise_en_service), ('BROUILLON', bientot))
        self.assertEqual(Ecriture.objects.count(), ecritures)
        self.assertTrue(Historique.objects.filter(objet_type='Immobilisation', objet_id=str(sechoir.pk), action='Création',
                                                  detail=f'Import du parc existant {imp.reference} (parc.xlsx), ligne 2').exists())
        self.assertTrue(Historique.objects.filter(objet_type='Import du parc existant', objet_id=str(imp.pk), action='Import',
                                                  detail='parc.xlsx — 3 biens créés').exists())
        self.client.force_login(self.compta)
        self.assertIn(imp.reference, self.client.get(reverse('detail', args=['immobilisations', sechoir.pk])).content.decode())

    def test_une_erreur_refuse_tout_le_lot(self):
        """Ligne 3 de catégorie inconnue : « Ligne 3 : catégorie inconnue « XYZ » », et aucun bien créé. Toutes les
        erreurs sont listées, une par ligne, chacune avec son numéro."""
        with self.assertRaises(ErreurMetier) as e:
            self.importer(self.LIGNE, {**self.LIGNE, 'Code catégorie': 'XYZ'}, {**self.LIGNE, 'Valeur': -5},
                          {**self.LIGNE, 'Date de reprise': None, 'Amortissements antérieurs': None},
                          {**self.LIGNE, 'Date d\'acquisition': 'le 3 mars'},
                          {**self.LIGNE, 'Code site': 'U09', 'Code fournisseur': 'F-INCONNU'})
        messages = e.exception.messages
        self.assertEqual(len(messages), 5, messages)
        self.assertEqual(messages[0], 'Ligne 3 : catégorie inconnue « XYZ ».')
        self.assertTrue(messages[1].startswith('Ligne 4 : ') and 'valeur' in messages[1].lower(), messages[1])
        self.assertTrue(messages[2].startswith('Ligne 5 : ') and 'date de reprise' in messages[2], messages[2])
        self.assertEqual(messages[3], 'Ligne 6 : date d\'acquisition illisible « le 3 mars » (jj/mm/aaaa).')
        self.assertEqual(messages[4], 'Ligne 7 : site inconnu « U09 » ; fournisseur inconnu « F-INCONNU ».')
        self.assertEqual((Immobilisation.objects.count(), ImportParc.objects.count()), (0, 0))
        with self.assertRaisesMessage(ErreurMetier, 'colonnes'):
            importer_parc(self.classeur(colonnes=['Désignation', 'Valeur']), 'autre.xlsx', self.compta)
        with self.assertRaisesMessage(ErreurMetier, 'aucun bien'):
            self.importer()
        with self.assertRaisesMessage(ErreurMetier, '.xlsx ou .csv'):
            importer_parc(self.classeur(self.LIGNE), 'parc.pdf', self.compta)

    def test_csv(self):
        imp = self.importer(self.LIGNE, {**self.LIGNE, 'Désignation': 'Séchoir 2', 'Valeur': '12 000 000,00',
                                         'Méthode': 'Dégressif', 'Durée': 10, 'Coefficient': '2,5',
                                         'Centre de coûts': 'MAINT-U01'}, nom='parc.csv')
        self.assertEqual([(i.designation, i.valeur, i.methode, i.coefficient, i.centre_cout.code, i.statut)
                          for i in imp.immobilisations.order_by('id')],
                         [('Séchoir 1', 12000000, 'LINEAIRE', self.materiel.coefficient, 'PROD-U01', 'EN_SERVICE'),
                          ('Séchoir 2', 12000000, 'DEGRESSIF', Decimal('2.5'), 'MAINT-U01', 'EN_SERVICE')])

    def test_unites_d_oeuvre(self):
        """Équipement et type de compteur : la fiche suit ce compteur, et l'équipement est relié à la fiche."""
        eq = self.machine('SECH-1')
        ligne = {**self.LIGNE, 'Méthode': 'UNITES', 'Équipement': 'SECH-1', 'Type de compteur': 'HEURES',
                 'Relevé de départ': 20000, 'Unités prévues': 8000}
        i = self.importer(ligne).immobilisations.get()
        eq.refresh_from_db()
        self.assertEqual((i.statut, i.compteur, eq.immobilisation), ('EN_SERVICE', eq.compteurs.get(type='HEURES'), i))
        self.assertEqual(list(i.compteur.releves.values_list('date', 'valeur')), [(date(2026, 1, 1), 20000)])
        with self.assertRaisesMessage(ErreurMetier, f'Ligne 2 : l\'équipement SECH-1 est déjà relié à {i}'):
            self.importer(ligne)
        with self.assertRaisesMessage(ErreurMetier, 'Ligne 2 : équipement inconnu « SECH-9 »'):
            self.importer({**ligne, 'Équipement': 'SECH-9'})
        with self.assertRaisesMessage(ErreurMetier, 'Ligne 2 : type de compteur inconnu « LITRES »'):
            self.importer({**ligne, 'Équipement': 'SECH-1', 'Type de compteur': 'LITRES'})
        self.machine('SECH-2')
        with self.assertRaisesMessage(ErreurMetier, 'Ligne 3 : l\'équipement SECH-2 figure déjà ligne 2'):
            self.importer({**ligne, 'Équipement': 'SECH-2'}, {**ligne, 'Équipement': 'SECH-2'})
        with self.assertRaises(ErreurMetier) as e:                          # erreur de la mise en service elle-même
            self.importer({**ligne, 'Équipement': 'SECH-2', 'Relevé de départ': None})
        self.assertEqual(e.exception.messages, ['Ligne 2 : saisissez le relevé de départ du compteur au 01/01/2026 : les '
                                                'dotations partent de ce relevé.'])
        with self.assertRaisesMessage(ErreurMetier, 'Ligne 2 : unités d\'œuvre'):
            self.importer({**ligne, 'Équipement': None, 'Type de compteur': None})
        futur = self.importer({**ligne, 'Équipement': 'SECH-2', 'Date de mise en service': timezone.localdate() + timedelta(days=30),
                               'Date de reprise': None, 'Amortissements antérieurs': None}).immobilisations.get()
        self.assertEqual((futur.statut, futur.compteur), ('BROUILLON', Compteur.objects.get(equipement__code='SECH-2')))

    def test_releve_de_depart_deja_au_compteur(self):
        """Le relevé de départ que la mise en service a porté au compteur reste après la suppression de l'import (c'est
        une lecture de la machine) : un nouvel import qui en donne un autre est refusé, plutôt que de prendre en silence
        celui du compteur ; vide ou égal, il est admis."""
        eq = self.machine('SECH-1')
        ligne = {**self.LIGNE, 'Méthode': 'UNITES', 'Équipement': 'SECH-1', 'Type de compteur': 'HEURES',
                 'Relevé de départ': 20000, 'Unités prévues': 8000}
        supprimer_import(self.importer(ligne), self.compta)
        self.assertEqual(list(eq.compteurs.get().releves.values_list('date', 'valeur')), [(date(2026, 1, 1), 20000)])
        with self.assertRaises(ErreurMetier) as e:
            self.importer({**ligne, 'Relevé de départ': 21000})
        self.assertEqual(len(e.exception.messages), 1)
        self.assertTrue(e.exception.messages[0].startswith('Ligne 2 : le compteur'), e.exception.messages)
        self.assertIn('a déjà un relevé de 20\u202f000 h au 01/01/2026', e.exception.messages[0])
        supprimer_import(self.importer(ligne), self.compta)
        i = self.importer({**ligne, 'Relevé de départ': None}).immobilisations.get()
        self.assertEqual((i.releve_depart, i.compteur.releves.count()), (20000, 1))

    def test_lecture_du_classeur_enregistre_par_le_tableur(self):
        """Le modèle rempli puis enregistré : la feuille « Parc » est lue même si le mode d'emploi est la feuille active,
        les nombres issus d'une formule sont lus comme le tableur les affiche, les codes valent quelle que soit leur casse,
        dans le fichier comme au référentiel, et une ligne vide ne décale pas les numéros des erreurs. Un CSV enregistré au jeu de caractères de Windows est lu aussi, avec ses
        en-têtes en capitales, un séparateur en fin de ligne et une ligne arrêtée avant les colonnes facultatives."""
        def classeur(*lignes):
            wb = openpyxl.load_workbook(io.BytesIO(modele_import()))
            for ligne in lignes:
                wb['Parc'].append([ligne.get(c) for c in COLONNES])
            wb.active = 1
            sortie = io.BytesIO()
            wb.save(sortie)
            sortie.seek(0)
            return sortie
        Tiers.objects.create(type='FRAIS_GENERAUX', nom='Équipementier', code='F-Equip', devise='XOF')
        calculee = {**self.LIGNE, 'Désignation': 'Séchoir 2', 'Code catégorie': 'materiel', 'Code site': 'u01',
                    'Code fournisseur': 'F-EQUIP', 'Valeur': 12000000.0, 'Amortissements antérieurs': 0.1 * 3 * 32000000}     # 9 600 000,000000002
        with self.assertRaises(ErreurMetier) as e:
            importer_parc(classeur(self.LIGNE, {}, calculee, {**self.LIGNE, 'Code catégorie': 'XYZ'}), 'parc.xlsx', self.compta)
        self.assertEqual(e.exception.messages, ['Ligne 5 : catégorie inconnue « XYZ ».'])
        imp = importer_parc(classeur(self.LIGNE, {}, calculee), 'parc.xlsx', self.compta)
        deuxieme = imp.immobilisations.get(designation='Séchoir 2')
        self.assertEqual((deuxieme.amortissements_anterieurs, deuxieme.usine.code, deuxieme.fournisseur.code, deuxieme.vnc()),
                         (9600000, 'U01', 'F-Equip', 2400000))
        entete, ligne = self.csv({**self.LIGNE, 'Désignation': 'Presse à balles'}).getvalue().decode('utf-8-sig').split('\n')
        courte = ';'.join(ligne.split(';')[:11]).replace('balles', 'paquets')     # sans les colonnes facultatives de la fin
        texte = '\n'.join([entete.upper() + ';', ligne + ';', courte])
        imp = importer_parc(io.BytesIO(texte.encode('cp1252')), 'parc.csv', self.compta)
        self.assertEqual(sorted(imp.immobilisations.values_list('designation', flat=True)),
                         ['Presse à balles', 'Presse à paquets'])

    def test_controles_des_colonnes(self):
        """Durée non entière, méthode inconnue, nombre illisible, catégorie inactive, colonnes des unités d'œuvre remplies
        pour un bien amorti autrement, date impossible, désignation vide : chaque erreur est listée sur sa ligne, une seule
        fois (une colonne illisible ne produit pas en plus les erreurs de la fiche qui en découlent)."""
        ancienne = CategorieImmobilisation.objects.get(pk=self.materiel.pk)
        ancienne.pk, ancienne.code, ancienne.actif = None, 'ANCIENNE', False
        ancienne.save()
        with self.assertRaises(ErreurMetier) as e:
            self.importer({**self.LIGNE, 'Durée': '2,5'},
                          {**self.LIGNE, 'Méthode': 'Annuités', 'Type de compteur': 'HEURES', 'Unités prévues': 8000},
                          {**self.LIGNE, 'Valeur': 'douze millions'}, {**self.LIGNE, 'Code catégorie': 'ANCIENNE'},
                          {**self.LIGNE, 'Type de compteur': 'HEURES', 'Unités prévues': 8000},
                          {**self.LIGNE, 'Durée': 'Inf'}, {**self.LIGNE, 'Date de reprise': '31/02/2026'},
                          {**self.LIGNE, 'Désignation': None})
        self.assertEqual(e.exception.messages, [
            'Ligne 2 : durée illisible « 2,5 » (nombre entier d\'années attendu).',
            'Ligne 3 : méthode inconnue « Annuités » (LINEAIRE, DEGRESSIF ou UNITES).',
            'Ligne 4 : valeur illisible « douze millions » (nombre attendu).',
            'Ligne 5 : catégorie inactive « ANCIENNE ».',
            'Ligne 6 : type de compteur, relevé de départ et unités prévues ne servent qu\'à l\'amortissement par unités '
            'd\'œuvre (méthode UNITES).',
            'Ligne 7 : durée illisible « Inf » (nombre entier d\'années attendu).',
            'Ligne 8 : date de reprise illisible « 31/02/2026 » (jj/mm/aaaa).',
            'Ligne 9 : Désignation — ce champ ne peut pas être vide.'])

    def test_vehicule_relie(self):
        """L'immatriculation d'un véhicule dans la colonne Équipement : le véhicule est relié au bien, et sa fiche machine
        avec lui ; la suppression de l'import les délie tous deux."""
        camion = Vehicule.objects.create(immatriculation='4521 JK 01', type='CAMION', categorie='COLLECTE',
                                         usine=Usine.objects.get(code='U01'), centre_cout=CentreCout.objects.get(code='MAINT-U01'))
        i = self.importer({**self.LIGNE, 'Désignation': 'Camion de collecte', 'Équipement': '4521 jk 01'}).immobilisations.get()
        camion.refresh_from_db()
        self.assertEqual((camion.immobilisation, camion.equipement.immobilisation), (i, i))
        camion.save()                                       # une modification du véhicule garde le lien
        self.assertEqual(Equipement.objects.get(pk=camion.equipement_id).immobilisation, i)
        supprimer_import(i.import_parc, self.compta)
        camion.refresh_from_db()
        self.assertEqual((camion.immobilisation, Equipement.objects.get(pk=camion.equipement_id).immobilisation), (None, None))

    def test_suppression_tant_qu_aucun_evenement(self):
        """Supprimable juste après l'import, avec ses biens (l'équipement reste, délié) ; refusée dès qu'un bien a une
        sortie, une ligne d'inventaire ou une dotation comptabilisée."""
        eq = self.machine('SECH-1')
        imp = self.importer({**self.LIGNE, 'Équipement': 'SECH-1'})
        eq.refresh_from_db()
        self.assertEqual(eq.immobilisation, imp.immobilisations.get())          # relié même hors unités d'œuvre
        self.assertIn(imp.reference, supprimer_import(imp, self.compta))
        eq.refresh_from_db()
        self.assertEqual((Immobilisation.objects.count(), ImportParc.objects.count(), eq.immobilisation), (0, 0, None))
        self.assertTrue(Historique.objects.filter(objet_type='Import du parc existant', action='Suppression',
                                                  detail='1 bien supprimé').exists())
        imp = self.importer(self.LIGNE)
        i = imp.immobilisations.get()
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 1, 15), type='REBUT')
        with self.assertRaisesMessage(ErreurMetier, f'{i.numero} a une sortie'):
            supprimer_import(imp, self.compta)
        sortie.delete()
        inv = InventaireImmobilisations.objects.create(date=date(2026, 6, 30), responsable=self.compta)
        s.preparer_inventaire(inv, self.compta)
        with self.assertRaisesMessage(ErreurMetier, f'{i.numero} a une ligne d\'inventaire'):
            supprimer_import(imp, self.compta)
        inv.delete()
        s.comptabiliser_dotations(date(2026, 1, 1))
        with self.assertRaisesMessage(ErreurMetier, f'{i.numero} a une dotation comptabilisée'):
            supprimer_import(imp, self.compta)
        self.assertEqual(Immobilisation.objects.count(), 1)

    def test_suppression_refusee_par_chaque_evenement(self):
        """Une dépréciation, une réévaluation, un complément de valeur, une facture rattachée ou une demande
        d'annulation, même en brouillon, interdisent la suppression de l'import, avec un message qui nomme le bien et
        l'événement."""
        imp = self.importer(self.LIGNE)
        i = imp.immobilisations.get()
        facture = FactureFournisseur.objects.create(fournisseur=Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur'),
                                                    date=date(2026, 2, 15), reference='F-1')
        ligne = lambda **champs: LigneFacture.objects.create(facture=facture, libelle='Révision', prix_unitaire=1000, **champs)  # noqa: E731
        for creer, evenement in (
                (lambda: DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 2, 15), montant=1000,
                                                                   motif='Choc'), 'une dépréciation'),
                (lambda: ReevaluationImmobilisation.objects.create(immobilisation=i, date=date(2026, 2, 15),
                                                                   valeur_reevaluee=3000000, reference='Expertise'), 'une réévaluation'),
                (lambda: ComplementValeur.objects.create(immobilisation=i, date=date(2026, 2, 15), montant=1000,
                                                         ligne_facture=ligne()), 'un complément de valeur'),
                (lambda: ligne(immobilisation=i), 'une facture rattachée'),
                (lambda: DemandeAnnulationImmobilisation.objects.create(immobilisation=i, nature='MISE_EN_SERVICE',
                                                                        motif='Reprise erronée'), 'une demande d\'annulation')):
            objet = creer()
            with self.assertRaisesMessage(ErreurMetier, f'Suppression impossible : {i.numero} a {evenement}.'):
                supprimer_import(imp, self.compta)
            objet.delete()
        self.assertIn(imp.reference, supprimer_import(imp, self.compta))

    def test_page_d_import(self):
        """La page reçoit le fichier, liste les erreurs ligne par ligne et les imports passés, qu'elle supprime sur envoi du
        formulaire seulement ; la fiche d'un bien importé montre son import ; CDG n'y a pas accès."""
        url = reverse('immobilisations-import')
        self.client.force_login(utilisateur('cdg', CDG))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.compta)
        fichier = self.classeur(self.LIGNE, {**self.LIGNE, 'Code catégorie': 'XYZ'})
        fichier.name = 'parc.xlsx'
        page = self.client.post(url, {'fichier': fichier}, follow=True).content.decode()
        self.assertIn('Ligne 3 : catégorie inconnue « XYZ ».', page)
        self.assertFalse(ImportParc.objects.exists())
        fichier = self.classeur(self.LIGNE)
        fichier.name = 'parc.xlsx'
        page = self.client.post(url, {'fichier': fichier}, follow=True).content.decode()
        imp = ImportParc.objects.get()
        self.assertIn(imp.reference, page)
        self.assertIn(reverse('immobilisations-import-supprimer', args=[imp.pk]), page)
        fiche = imp.immobilisations.get()
        self.assertIn(str(imp), self.client.get(reverse('detail', args=['immobilisations', fiche.pk])).content.decode())
        self.assertInHTML(f'<td>{imp.reference}</td>', self.client.get(url).content.decode())    # sans le message de l'import
        self.client.get(reverse('immobilisations-import-supprimer', args=[imp.pk]))
        self.assertTrue(ImportParc.objects.exists())             # un lien suivi ne supprime rien
        self.client.post(reverse('immobilisations-import-supprimer', args=[imp.pk]))
        self.assertFalse(ImportParc.objects.exists())

    def test_le_message_d_import_ne_compte_en_service_que_les_biens_mis_en_service(self):
        """Un bien sans date de mise en service s'importe en brouillon : le message ne le compte pas parmi les biens en
        service."""
        self.client.force_login(self.compta)
        fichier = self.classeur(self.LIGNE, {'Désignation': 'Broyeur neuf', 'Code catégorie': 'MATERIEL', 'Code site': 'U01',
                                             "Date d'acquisition": date(2026, 11, 20), 'Valeur': 3000000})
        fichier.name = 'parc.xlsx'
        reponse = self.client.post(reverse('immobilisations-import'), {'fichier': fichier}, follow=True)
        imp = ImportParc.objects.get()
        self.assertEqual([str(m) for m in reponse.context['messages']],
                         [f'{imp.reference} : 2 biens importés, dont 1 en service avec leur tableau d\'amortissement, '
                          'sans écriture.'])


class Annulations(Base):
    """§ 5.3.8 — annulation de dotations comptabilisées ou d'une mise en service : une demande soumise au circuit de sa
    nature (la Direction par défaut), exécutée seulement à la dernière approbation ; ses écritures portent son numéro."""

    def setUp(self):
        self.compta, self.dg = utilisateur('compta', COMPTA), utilisateur('dg', DG)

    def doter(self, mois=6):
        """Bien en service au 01/01/2026 (100 000 F par mois), dotations comptabilisées jusqu'au mois donné."""
        i = self.en_service()
        s.comptabiliser_dotations(date(2026, mois, 1))
        return i

    def hangar(self):
        """Bâtiment né d'une facture (en cours 239), 30 000 000 F sur 20 ans (125 000 F par mois), en service au
        01/01/2026 : sa mise en service a viré sa valeur du 239 au 231."""
        h = Immobilisation.objects.create(designation='Hangar de stockage', categorie=CategorieImmobilisation.objects.get(code='BATIMENTS'),
                                          valeur=30000000, date_acquisition=date(2025, 12, 10),
                                          compte_acquisition=Compte.objects.get(numero='239'))
        s.mettre_en_service(h, None, {'date': '2026-01-01'})
        return h

    def unites(self):
        """Unités d'œuvre (10 000 h prévues), départ 1 000 h au 01/01/2026 : 1 500 h fin janvier et 2 100 h fin février,
        soit 600 000 F et 720 000 F de dotations comptabilisées."""
        i = self.immobilisation(methode='UNITES', unites_prevues=10000, releve_depart=1000)
        eq = Equipement.objects.create(code='SECH-A', designation='Séchoir A', usine=Usine.objects.get(code='U01'),
                                       centre_cout=i.centre_cout, immobilisation=i)
        i.compteur = Compteur.objects.create(equipement=eq, type='HEURES')
        i.save()
        s.mettre_en_service(i, None, {'date': '2026-01-01'})
        for jour, valeur in ((date(2026, 1, 31), 1500), (date(2026, 2, 28), 2100)):
            Releve.objects.create(compteur=i.compteur, date=jour, valeur=valeur)
        s.comptabiliser_dotations(date(2026, 2, 1))
        return i

    def demander(self, i, nature='DOTATIONS', mois=date(2026, 4, 1), par=None):
        par = par or self.compta
        d = DemandeAnnulationImmobilisation.objects.create(immobilisation=i, nature=nature, mois=mois, demandeur=par,
                                                           motif='Plan d\'amortissement erroné')
        ap.soumettre(d, par)
        return d

    def annuler(self, i, **demande):
        d = self.demander(i, **demande)
        message = ap.approuver(d, self.dg)
        d.refresh_from_db()
        i.refresh_from_db()
        return d, message

    def test_annule_les_dotations_a_partir_d_un_mois(self):
        """Dotations de janvier à juin passées ; demande à partir d'avril, soumise par le comptable, approuvée par la
        DG : trois écritures 2841 / 6813 de 100 000 F datées des 30/04, 31/05 et 30/06, mêmes axes que les dotations
        (même si le bien a changé de rattachement depuis, et sans ceux d'un autre bien de la même pièce), listées par
        `demande.ecritures()` ; les trois échéances redeviennent PREVUE ; amortissements cumulés 300 000 F. La routine
        les repasse, sur le nouveau rattachement."""
        i = self.en_service()
        self.en_service(designation='Groupe électrogène', centre_cout=CentreCout.objects.get(code='ADMIN'))
        s.comptabiliser_dotations(date(2026, 6, 1))
        s.rattacher(i, None, {'centre_cout': CentreCout.objects.get(code='MAINT-U01').pk})
        d, message = self.annuler(i)
        self.assertEqual(d.statut, 'APPROUVEE')
        self.assertIn('3 dotations annulées à partir de 04/2026', message)
        mois = [date(2026, 4, 30), date(2026, 5, 31), date(2026, 6, 30)]
        ecritures = list(d.ecritures())
        self.assertEqual([(e.date, e.piece, e.journal.code, lignes(e)) for e in ecritures],
                         [(jour, d.numero, 'OD', [('2841', 100000, 0), ('6813', 0, 100000)]) for jour in mois])
        self.assertEqual(sorted((a.date, a.centre_cout.code, a.montant)
                                for a in EcritureAnalytique.objects.filter(ligne__ecriture__in=ecritures)),
                         [(jour, 'PROD-U01', -100000) for jour in mois])
        self.assertEqual(list(i.echeances.filter(date__lte=mois[-1]).values_list('statut', flat=True)),
                         ['COMPTABILISEE'] * 3 + ['PREVUE'] * 3)
        self.assertFalse(i.echeances.filter(statut='PREVUE', ecriture__isnull=False).exists())
        self.assertEqual((i.amortissements_cumules(), i.vnc(), solde('2841'), solde('6813')),
                         (300000, 11700000, -900000, 900000))
        self.assertTrue(Historique.objects.filter(objet_type='Immobilisation', objet_id=str(i.pk),
                                                  action='Annulation de dotations', detail__startswith=d.numero).exists())
        s.comptabiliser_dotations(date(2026, 6, 1))
        self.assertEqual(i.amortissements_cumules(), 600000)
        avril = EcritureAnalytique.objects.filter(compte__numero='6813', date=mois[0]).order_by()
        self.assertEqual(dict(avril.values_list('centre_cout__code').annotate(t=Sum('montant'))),
                         {'PROD-U01': 0, 'MAINT-U01': 100000, 'ADMIN': 100000})

    def test_axes_de_la_fiche_a_defaut(self):
        """Une dotation passée sans journal analytique (base reprise d'avant le module 9) est contre-passée sur les axes
        de la fiche : son compte analytique et son site, même quand ce compte n'est pas celui d'un site."""
        i = self.doter()
        EcritureAnalytique.objects.filter(compte__numero='6813').delete()
        s.rattacher(i, None, {'centre_cout': CentreCout.objects.get(code='ADMIN').pk, 'usine': Usine.objects.get(code='U01').pk})
        d, _ = self.annuler(i, mois=date(2026, 6, 1))
        self.assertEqual([(a.centre_cout.code, a.usine.code if a.usine else None, a.montant)
                          for a in EcritureAnalytique.objects.filter(ligne__ecriture__in=d.ecritures())],
                         [('ADMIN', 'U01', -100000)])

    def test_rien_avant_la_derniere_approbation(self):
        """Circuit en deux étapes (contrôle de gestion puis Direction) : après la première approbation, rien n'a bougé ;
        une seconde demande sur le bien attend que la première soit décidée ; refusée, la demande laisse les dotations
        en place, et se soumet à nouveau. Le mois demandé est gardé à son premier jour ; sans mois, pas de demande. Une
        demande encore en brouillon sur le bien n'attend rien et ne bloque rien ; le demandeur est prévenu des décisions,
        même s'il n'a pas soumis depuis l'écran."""
        EtapeCircuit.objects.filter(circuit__code='ANNULATION_DOTATIONS').delete()
        circuit = CircuitApprobation.objects.get(code='ANNULATION_DOTATIONS')
        for rang, role in enumerate((CDG, DG), 1):
            EtapeCircuit.objects.create(circuit=circuit, rang=rang, role=Group.objects.get(name=role))
        i = self.doter()
        ecritures = Ecriture.objects.count()
        with self.assertRaisesMessage(ErreurMetier, 'Indiquez le premier mois dont la dotation est annulée.'):
            self.demander(i, mois=None)
        DemandeAnnulationImmobilisation.objects.create(immobilisation=i, nature='MISE_EN_SERVICE', demandeur=self.compta,
                                                       motif='À l\'étude')
        d = self.demander(i, mois=date(2026, 4, 15))
        self.assertEqual((d.mois, demandeurs(d)), (date(2026, 4, 1), {self.compta}))
        ap.approuver(d, utilisateur('cdg', CDG))
        d.refresh_from_db()
        self.assertEqual((d.statut, d.role_attendu(), Ecriture.objects.count()), ('SOUMISE', DG, ecritures))
        self.assertEqual(i.echeances.filter(statut='COMPTABILISEE').count(), 6)
        with self.assertRaisesMessage(ErreurMetier, f'Une demande d\'annulation est déjà en attente d\'approbation sur '
                                                    f'{i.numero} : {d.numero}.'):
            self.demander(i, nature='MISE_EN_SERVICE')
        ap.refuser(d, self.dg, {'motif': 'Le plan est juste'})
        d.refresh_from_db()
        self.assertEqual((d.statut, Ecriture.objects.count(), i.echeances.filter(statut='COMPTABILISEE').count()),
                         ('REFUSEE', ecritures, 6))
        ap.soumettre(d, self.compta)
        d.refresh_from_db()
        self.assertEqual((d.statut, d.etape), ('SOUMISE', 1))

    def test_annulation_datee_au_lendemain_du_verrou(self):
        """DATE_VERROU au 31/05/2026 : avril et mai sont annulés le 01/06/2026, juin à sa date ; l'écriture de mise en
        service d'un bâtiment, du 01/01/2026, est inversée le 01/06/2026."""
        i, hangar = self.en_service(), self.hangar()
        s.comptabiliser_dotations(date(2026, 6, 1))
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'valeur': '2026-05-31'})
        total = lambda e: sum(l.debit for l in e.lignes.all())                                            # noqa: E731
        d, _ = self.annuler(i)
        self.assertEqual([(e.date, total(e)) for e in d.ecritures()], [(date(2026, 6, 1), 200000), (date(2026, 6, 30), 100000)])
        self.assertEqual(i.amortissements_cumules(), 300000)
        d, _ = self.annuler(hangar, nature='MISE_EN_SERVICE')
        self.assertEqual([(e.date, total(e)) for e in d.ecritures()],
                         [(date(2026, 6, 1), 625000), (date(2026, 6, 1), 30000000), (date(2026, 6, 30), 125000)])

    def test_une_dotation_passee_apres_le_verrou_s_annule_a_la_date_de_son_ecriture(self):
        """Avril, verrouillé avant d'être doté, est passé le 31/05/2026 avec mai : son annulation est datée du 31/05,
        date de l'écriture annulée, et non du 01/05 (lendemain du verrou), qui la placerait avant cette écriture."""
        i = self.doter(3)
        Parametre.objects.update_or_create(cle='DATE_VERROU', defaults={'valeur': '2026-04-30'})
        s.comptabiliser_dotations(date(2026, 5, 1))
        self.assertEqual(list(i.echeances.filter(date__gte=date(2026, 4, 1), statut='COMPTABILISEE').order_by('date')
                              .values_list('date', 'ecriture__date')),
                         [(date(2026, 4, 30), date(2026, 5, 31)), (date(2026, 5, 31), date(2026, 5, 31))])
        d, _ = self.annuler(i)
        self.assertEqual([(e.date, sum(l.debit for l in e.lignes.all())) for e in d.ecritures()],
                         [(date(2026, 5, 31), 200000)])

    def test_refusee_apres_une_sortie_ou_une_depreciation(self):
        """Une dépréciation validée au 31/05 bloque une annulation à partir d'avril et celle de la mise en service, pas
        une annulation à partir de juin, que ni une dépréciation ni une sortie encore à valider ne bloquent ; sans
        dotation comptabilisée à partir du mois, rien à annuler ; une sortie validée bloque tout."""
        i = self.doter(mois=5)
        dpi = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 5, 31), sens='DOTATION',
                                                        montant=1000000, motif='Choc')
        s.valider_depreciation(dpi)
        s.comptabiliser_dotations(date(2026, 6, 1))
        with self.assertRaisesMessage(ErreurMetier, f'La dotation de dépréciation {dpi.numero} du 31/05/2026 ne s\'annule '
                                                    'pas : les dotations comptabilisées avant cette opération non plus.'):
            self.demander(i)
        with self.assertRaisesMessage(ErreurMetier, f'La dotation de dépréciation {dpi.numero} du 31/05/2026 ne s\'annule '
                                                    f'pas : la mise en service de {i.numero} non plus.'):
            self.demander(i, nature='MISE_EN_SERVICE')
        with self.assertRaisesMessage(ErreurMetier, f'Aucune dotation de {i.numero} n\'est comptabilisée à partir de '
                                                    '07/2026 : il n\'y a rien à annuler.'):
            self.demander(i, mois=date(2026, 7, 1))
        brouillon = DepreciationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 30), sens='DOTATION',
                                                              montant=100000, motif='À l\'étude')
        sortie = SortieImmobilisation.objects.create(immobilisation=i, date=date(2026, 7, 15), type='REBUT', motif='Incendie')
        d, _ = self.annuler(i, mois=date(2026, 6, 1))
        juin = [('2841', 91304, 0), ('6813', 0, 91304)]          # 10 500 000 F de valeur nette sur 115 mois
        self.assertEqual([lignes(e) for e in d.ecritures()], [juin])
        brouillon.delete()
        s.valider_sortie(sortie)
        for nature in ('DOTATIONS', 'MISE_EN_SERVICE'):
            with self.assertRaisesMessage(ErreurMetier, f'{i.numero} est sorti du parc (mise au rebut {sortie.numero} du '
                                                        '15/07/2026) : ses dotations et sa mise en service ne s\'annulent plus.'):
                self.demander(i, nature=nature, mois=date(2026, 6, 1))

    def test_refusee_apres_une_reevaluation_ou_un_complement(self):
        """Le refus nomme la première opération qui a changé la valeur du bien à partir du premier mois annulé : une
        réévaluation validée au 30/04 bloque à partir d'avril, un complément de valeur du 15/05 à partir de mai ; juin
        reste annulable, même avec une réévaluation à valider au 30/06."""
        i = self.doter()
        rvi = ReevaluationImmobilisation.objects.create(immobilisation=i, date=date(2026, 4, 30), valeur_reevaluee=13000000,
                                                        reference='Expertise', statut='VALIDEE')
        facture = FactureFournisseur.objects.create(fournisseur=Tiers.objects.create(type='FRAIS_GENERAUX', nom='Constructeur'),
                                                    date=date(2026, 5, 15), reference='F-1')
        ComplementValeur.objects.create(immobilisation=i, date=date(2026, 5, 15), montant=500000, ligne_facture=LigneFacture.objects.create(
            facture=facture, libelle='Révision', prix_unitaire=500000))
        with self.assertRaisesMessage(ErreurMetier, f'La réévaluation {rvi.numero} du 30/04/2026 ne s\'annule pas'):
            self.demander(i)
        with self.assertRaisesMessage(ErreurMetier, f'Le complément de valeur de la facture {facture.numero} du 15/05/2026 '
                                                    'ne s\'annule pas'):
            self.demander(i, mois=date(2026, 5, 1))
        ReevaluationImmobilisation.objects.create(immobilisation=i, date=date(2026, 6, 30), valeur_reevaluee=14000000,
                                                  reference='Contre-expertise')
        self.assertEqual(self.demander(i, mois=date(2026, 6, 1)).statut, 'SOUMISE')

    def test_annulation_de_la_mise_en_service(self):
        """Bâtiment né d'une facture (en cours 239), en service au 01/01/2026, trois dotations passées : elles sont
        annulées, l'écriture de mise en service est inversée (239 / 231), les échéances disparaissent, la fiche revient
        à mettre en service et redevient modifiable ; il n'y a plus de mise en service à annuler. Remis en service puis
        annulé de nouveau, seule la seconde mise en service est inversée."""
        i = self.hangar()
        s.comptabiliser_dotations(date(2026, 3, 1))
        d, message = self.annuler(i, nature='MISE_EN_SERVICE')
        detail = '3 dotations annulées (375 000 FCFA), écriture de mise en service inversée'
        self.assertEqual(message, f'Demande approuvée et exécutée. {i.numero} revient à mettre en service : {detail} ; '
                                  'son tableau d\'amortissement est supprimé.')
        dotation = [('2831', 125000, 0), ('6813', 0, 125000)]
        self.assertEqual([(e.date, lignes(e)) for e in d.ecritures()],
                         [(date(2026, 1, 1), [('231', 0, 30000000), ('239', 30000000, 0)]), (date(2026, 1, 31), dotation),
                          (date(2026, 2, 28), dotation), (date(2026, 3, 31), dotation)])
        self.assertEqual([solde(c) for c in ('231', '239', '2831', '6813')], [0, 0, 0, 0])
        self.assertEqual((i.statut, i.echeances.count(), i.base_plan, i.date_effet_plan, i.date_mise_en_service, d.mois),
                         ('BROUILLON', 0, None, None, date(2026, 1, 1), None))
        self.assertEqual(d.ecriture_mise_en_service.piece, i.numero)
        self.assertTrue(Historique.objects.filter(objet_type='Immobilisation', objet_id=str(i.pk),
                                                  detail=f'{d.numero} — {detail}',
                                                  action='Annulation de la mise en service').exists())
        with self.assertRaisesMessage(ErreurMetier, f'{i.numero} n\'est pas en service : il n\'y a pas de mise en service '
                                                    'à annuler.'):
            self.demander(i, nature='MISE_EN_SERVICE')
        i.duree = 25                                                       # de nouveau modifiable
        i.save()
        s.mettre_en_service(i, None, {'date': '2026-02-01'})
        self.assertEqual((solde('231'), solde('239'), i.echeances.first().montant), (30000000, -30000000, 100000))
        d2, _ = self.annuler(i, nature='MISE_EN_SERVICE')
        self.assertEqual([(e.date, lignes(e)) for e in d2.ecritures()],
                         [(date(2026, 2, 1), [('231', 0, 30000000), ('239', 30000000, 0)])])
        self.assertEqual((solde('231'), solde('239')), (0, 0))

    def test_une_mise_en_service_n_est_inversee_qu_une_fois(self):
        """La mise en service du hangar, annulée, a été inversée ; remis en service sans écriture (son compte
        d'immobilisation est devenu celui de son acquisition), le hangar s'annule sans inverser la première de nouveau."""
        hangar = self.hangar()
        self.annuler(hangar, nature='MISE_EN_SERVICE')
        hangar.compte_immobilisation = Compte.objects.get(numero='239')
        hangar.save()
        s.mettre_en_service(hangar, None, {'date': '2026-01-01'})
        d, message = self.annuler(hangar, nature='MISE_EN_SERVICE')
        self.assertEqual((d.ecritures().count(), d.ecriture_mise_en_service, solde('231'), solde('239')), (0, None, 0, 0))
        self.assertNotIn('écriture de mise en service inversée', message)

    def test_unites_les_echeances_annulees_disparaissent(self):
        """Unités d'œuvre : l'annulation de février supprime son échéance au lieu de la remettre à comptabiliser ; la
        routine la recalcule sur le relevé corrigé. L'annulation de la mise en service supprime toutes les échéances ;
        les relevés du compteur restent."""
        i = self.unites()
        d, message = self.annuler(i, mois=date(2026, 2, 1))
        self.assertIn('1 dotation annulée à partir de 02/2026', message)
        self.assertEqual([lignes(e) for e in d.ecritures()], [[('2841', 720000, 0), ('6813', 0, 720000)]])
        self.assertEqual(list(i.echeances.values_list('date', 'statut')), [(date(2026, 1, 31), 'COMPTABILISEE')])
        Releve.objects.filter(compteur=i.compteur, date=date(2026, 2, 28)).update(valeur=2000)
        s.comptabiliser_dotations(date(2026, 2, 1))
        self.assertEqual(list(i.echeances.values_list('date', 'montant', 'statut')),
                         [(date(2026, 1, 31), 600000, 'COMPTABILISEE'), (date(2026, 2, 28), 600000, 'COMPTABILISEE')])
        d2, _ = self.annuler(i, nature='MISE_EN_SERVICE')
        self.assertEqual((i.statut, i.echeances.count(), d2.ecritures().count(), i.compteur.releves.count()),
                         ('BROUILLON', 0, 2, 3))
        self.assertEqual(solde('6813'), 0)

    def test_le_demandeur_n_approuve_pas_sa_demande(self):
        """Ni le demandeur, même administrateur, ni l'auteur de la soumission ne décident de la demande : l'écran leur
        refuse l'approbation ; la Direction, elle, décide."""
        i = self.doter()
        admin = utilisateur('admin', COMPTA, ADMIN)
        d = self.demander(i, par=admin)
        self.assertFalse(ap.peut_decider(d, admin))
        self.client.force_login(admin)
        self.assertEqual(self.client.post(reverse('action', args=['annulations-immobilisations', d.pk, 'approuver'])).status_code,
                         403)
        d.refresh_from_db()
        self.assertEqual(d.statut, 'SOUMISE')
        self.assertTrue(ap.peut_decider(d, self.dg))

    def test_la_demande_ne_porte_que_sur_un_bien_en_service(self):
        en_service, a_mettre_en_service = self.en_service(), self.immobilisation(designation='Presse à mettre en service')
        self.client.force_login(self.compta)
        formulaire = self.client.get(reverse('creer', args=['annulations-immobilisations'])).context['form']
        self.assertIn(en_service, formulaire.fields['immobilisation'].queryset)
        self.assertNotIn(a_mettre_en_service, formulaire.fields['immobilisation'].queryset)

    def test_l_approbateur_du_circuit_voit_la_demande(self):
        """Un rôle étranger au module, que le circuit désigne (Achats), voit la demande qui l'attend et la décide."""
        EtapeCircuit.objects.filter(circuit__code='ANNULATION_MISE_EN_SERVICE').update(role=Group.objects.get(name=ACHATS))
        d = self.demander(self.en_service(), nature='MISE_EN_SERVICE')
        self.client.force_login(utilisateur('acheteur', ACHATS))
        self.assertEqual(self.client.get(reverse('detail', args=['annulations-immobilisations', d.pk])).status_code, 200)
        self.client.post(reverse('action', args=['annulations-immobilisations', d.pk, 'approuver']))
        d.refresh_from_db()
        self.assertEqual(d.statut, 'APPROUVEE')

    def test_l_approbateur_d_un_autre_type_de_demande_ne_voit_pas_les_annulations(self):
        """Le rôle que désigne le seul circuit des avenants de commande (Achats, étranger au module) ne voit pas les
        demandes d'annulation d'immobilisations : chaque écran s'ouvre aux approbateurs de ses propres circuits."""
        EtapeCircuit.objects.filter(circuit__code='AVENANT_COMMANDE').update(role=Group.objects.get(name=ACHATS))
        self.assertFalse(EtapeCircuit.objects.filter(circuit__code__in=DemandeAnnulationImmobilisation.CIRCUITS,
                                                     role__name=ACHATS).exists())
        self.assertNotIn(ACHATS, ap.roles_approbateurs(DemandeAnnulationImmobilisation))
        self.assertIn(ACHATS, ap.roles_approbateurs())
        self.client.force_login(utilisateur('acheteur', ACHATS))
        self.assertEqual(self.client.get(reverse('liste', args=['annulations-immobilisations'])).status_code, 403)

    def test_depuis_la_fiche(self):
        """La fiche en service propose l'annulation de la mise en service et, si des dotations sont comptabilisées,
        celle de dotations, une fiche à mettre en service aucune ; la demande préremplie, sans mois, est refusée ; créée
        par le comptable, elle se soumet ; la Direction la trouve dans ses tâches, la voit et l'approuve depuis l'écran ;
        exécutée, elle montre ses écritures, son demandeur est prévenu de la décision et elle ne se modifie plus."""
        i = self.doter()
        neuve = self.en_service(designation='Presse neuve')
        self.client.force_login(self.compta)
        creer = reverse('creer', args=['annulations-immobilisations'])
        fiche = self.client.get(reverse('detail', args=['immobilisations', i.pk])).content.decode()
        for nature in ('DOTATIONS', 'MISE_EN_SERVICE'):
            self.assertIn(f'{creer}?immobilisation={i.pk}&amp;nature={nature}', fiche)
        fiche = self.client.get(reverse('detail', args=['immobilisations', neuve.pk])).content.decode()
        self.assertIn(f'{creer}?immobilisation={neuve.pk}&amp;nature=MISE_EN_SERVICE', fiche)
        self.assertNotIn('nature=DOTATIONS', fiche)
        brouillon = self.immobilisation(designation='Presse à l\'étude')
        fiche = self.client.get(reverse('detail', args=['immobilisations', brouillon.pk])).content.decode()
        self.assertNotIn(f'{creer}?immobilisation={brouillon.pk}', fiche)
        self.assertContains(self.client.get(f'{creer}?immobilisation={i.pk}&nature=DOTATIONS'), 'type="month"')
        sans_mois = self.client.post(creer, {'immobilisation': i.pk, 'nature': 'DOTATIONS', 'motif': 'Plan erroné'})
        self.assertContains(sans_mois, 'Indiquez le premier mois dont la dotation est annulée.')
        self.client.post(creer, {'immobilisation': i.pk, 'nature': 'DOTATIONS', 'mois': '2026-04', 'motif': 'Plan erroné'})
        d = DemandeAnnulationImmobilisation.objects.get()
        self.assertEqual((d.statut, d.demandeur, d.mois), ('BROUILLON', self.compta, date(2026, 4, 1)))
        self.client.post(reverse('action', args=['annulations-immobilisations', d.pk, 'soumettre']))
        self.client.force_login(self.dg)
        self.assertEqual(ap.taches(self.dg), [('Demandes à approuver', 1,
                                               reverse('liste', args=['annulations-immobilisations']) + '?statut=SOUMISE')])
        page = reverse('detail', args=['annulations-immobilisations', d.pk])
        self.assertEqual(self.client.get(page).status_code, 200)
        self.client.post(reverse('action', args=['annulations-immobilisations', d.pk, 'approuver']))
        d.refresh_from_db()
        self.assertEqual((d.statut, d.ecritures().count()), ('APPROUVEE', 3))
        contenu = self.client.get(page).content.decode()
        for e in d.ecritures():
            self.assertIn(reverse('detail', args=['ecritures', e.pk]), contenu)
        self.assertEqual(demandeurs(d), {self.compta})
        self.client.force_login(self.compta)
        self.assertRedirects(self.client.get(reverse('modifier', args=['annulations-immobilisations', d.pk])), page)

    def test_une_demande_refusee_garde_son_bien(self):
        """Une demande refusée se modifie encore, sur son bien même s'il n'est plus en service (sa mise en service a été
        annulée entre-temps) : le formulaire le garde."""
        i = self.doter()
        d = self.demander(i)
        ap.refuser(d, self.dg, {'motif': 'Le plan est juste'})
        self.annuler(i, nature='MISE_EN_SERVICE')
        self.client.force_login(self.compta)
        page = self.client.get(reverse('modifier', args=['annulations-immobilisations', d.pk])).content.decode()
        self.assertIn(f'<option value="{i.pk}" selected>', page)
        self.assertIn('value="2026-04"', page)


class Demonstration(TestCase):
    """Le jeu de démonstration montre chaque correction du module 3."""
    @classmethod
    def setUpTestData(cls):
        cls.sortie = io.StringIO()
        call_command('initialiser', demo=True, verbosity=0, stdout=cls.sortie)

    def test_la_demonstration_montre_chaque_nouveaute(self):
        auj = timezone.localdate()
        precedent = auj.replace(day=1) - timedelta(days=1)                  # le mois dernier, laissé à comptabiliser
        dernier = precedent.replace(day=1) - timedelta(days=1)             # la fin du dernier mois comptabilisé
        dpi = DepreciationImmobilisation.objects.get(statut='VALIDEE')
        rvi = ReevaluationImmobilisation.objects.get(statut='VALIDEE')
        self.assertEqual((dpi.immobilisation.designation, dpi.date, rvi.immobilisation.designation, rvi.date),
                         ('Presse à balles', dernier, 'Magasin de produits finis', dernier))
        # Le séchoir 1 s'amortit sur les heures de son compteur, relevé depuis la reprise : les mois relevés sont dotés ;
        # août de l'an dernier, oublié, est signalé « relevé manquant » et ses heures sont dotées avec septembre.
        sechoir = Immobilisation.objects.get(designation='Séchoir 1')
        self.assertEqual((sechoir.methode, sechoir.statut, sechoir.compteur.type, sechoir.compteur.equipement.code,
                          sechoir.releve_depart, sechoir.depart()),
                         ('UNITES', 'EN_SERVICE', 'HEURES', 'SECH-01', 0, date(auj.year - 1, 1, 1)))
        # Chaque mois clos depuis la reprise est doté sur ses relevés, sauf août dernier, sans relevé.
        dotes = {e.date.replace(day=1) for e in sechoir.echeances.filter(statut='COMPTABILISEE')}
        juillet, aout, septembre = (date(auj.year - 1, m, 1) for m in (7, 8, 9))
        mois, clos = date(auj.year - 1, 1, 1), set()
        while mois <= dernier:
            clos.add(mois)
            mois = (mois + timedelta(days=31)).replace(day=1)
        self.assertEqual(dotes, clos - {aout})
        self.assertEqual([sechoir in s.releves_manquants(m) for m in (juillet, aout, septembre)], [False, True, False])
        # Les relevés du technicien, que la maintenance exploite, gardent leurs dates, leurs valeurs et leur auteur.
        self.assertEqual(sorted((r.date, r.valeur) for r in sechoir.compteur.releves.filter(saisi_par__username='technicien')),
                         [(auj - timedelta(days=jours), valeur) for jours, valeur in ((60, 4820), (30, 5380), (2, 5935))])
        # Une fiche, deux factures : l'équipement, puis son installation.
        pont = Immobilisation.objects.annotate(n=Count('lignes_facture')).get(n=2)
        self.assertEqual((pont.designation, pont.statut, pont.valeur), ('Pont-bascule 60 t', 'EN_SERVICE', 24500000))
        # Une campagne d'inventaire clôturée : un manquant, un bien non répertorié, un bien hors service.
        e = s.ecarts_inventaire(InventaireImmobilisations.objects.get(statut='CLOTURE'))
        self.assertEqual(([l.immobilisation.designation for l in e['manquants']], [l.designation for l in e['non_repertories']],
                          [l.immobilisation.designation for l in e['hors_service']]),
                         (['Camion de collecte VH0001'], ['Compresseur d\'air mobile'], ['Presse à balles']))
        # Le fichier d'exemple de l'import, annoncé à la fin de la démonstration, s'importe tel quel.
        chemin = settings.BASE_DIR / 'exemples' / 'parc_a_importer.xlsx'
        self.assertIn(f'Fichier du parc à importer : {chemin}', self.sortie.getvalue())
        imp = importer_parc(io.BytesIO(chemin.read_bytes()), chemin.name, User.objects.get(username='compta'))
        self.assertEqual(imp.nombre, 3)
