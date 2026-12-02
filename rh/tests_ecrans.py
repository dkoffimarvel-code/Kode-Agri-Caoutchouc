"""Écrans de la paie et des missions (§ 7.3 et 7.4) sur le jeu de démonstration.

Le jeu compte neuf salariés. La paie d'il y a deux mois est payée ; celle du mois dernier est en préparation : sept
bulletins sont calculés, ceux de Koffi et de Lassina attendent leur feuille de pointage. Serge y rend un trop-perçu de
mission de 35 000 F, Ibrahim un acompte de 50 000 F. Côté missions : une tournée d'Awa est clôturée, une autre est
terminée et attend son décompte, l'avance de Nadia reste à verser, la demande d'Ibrahim attend l'accord d'Awa.
"""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import CentreCout, CompteTresorerie, MouvementTresorerie, Tiers, Usine
from rh.ecrans import _comptes_de_paiement as Choix_comptes
from frais.models import NoteFrais
from rh import paie
from rh import services as s
from rh.models import (Acompte, BaremeImpot, BaremeMission, Bulletin, ElementPaie, FeuillePointage, OrdreMission, PeriodePaie,
                       Pointage, RubriquePaie, StructurePaie, ajouter_mois)


class Demo(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)
        cls.aujourd_hui = timezone.localdate()
        cls.ce_mois = cls.aujourd_hui.replace(day=1)
        cls.mois_dernier, cls.avant_dernier = ajouter_mois(cls.ce_mois, -1), ajouter_mois(cls.ce_mois, -2)

    def connecter(self, nom):
        self.client.force_login(User.objects.get(username=nom))

    def salarie(self, nom):
        return Tiers.objects.get(type='SALARIE', nom=nom)

    def codes(self, *adresses):
        return [self.client.get(a).status_code for a in adresses]

    def poster(self, adresse, donnees=None):
        """Réponse suivie jusqu'à la page d'arrivée, avec ses messages."""
        reponse = self.client.post(adresse, donnees or {}, follow=True)
        return reponse, ' '.join(str(m) for m in reponse.context['messages']) if reponse.context else ''

    def menu(self, groupe):
        return next((sorted(t for t, _ in entrees) for g, entrees in self.client.get('/').context['menu'] if g == groupe), [])

    def taches(self):
        return {libelle: n for libelle, n, _ in self.client.get('/').context['taches']}


class EcransPaie(Demo):
    """Écran 7.3 — la paie du mois : calcul au service RH, validation par la direction, écriture et paiement."""

    def periode(self, mois=None):
        return PeriodePaie.objects.get(mois=mois or self.mois_dernier)

    def valider_les_feuilles(self):
        """Ce qui retient deux bulletins : la feuille de Koffi attend le service RH, celle de Lassina deux régularisations."""
        chef, rh = User.objects.get(username='production'), User.objects.get(username='rh')
        feuille = FeuillePointage.objects.get(salarie__nom='Lassina Ouattara', mois=self.mois_dernier)
        s.rejeter_pointage(Pointage.objects.get(statut='ANOMALIE'), chef, {'motif': 'Badgé deux fois'})
        oubli = feuille.jours.get(anomalie='Oubli de pointage : sortie')
        s.regulariser(feuille, chef, {'date': f'{oubli.date:%Y-%m-%d}', 'heure': '14:00', 'sens': 'SORTIE',
                                      'motif': 'Sortie confirmée par l\'équipe'})
        s.controler_feuille(feuille, chef)
        for feuille in FeuillePointage.objects.filter(mois=self.mois_dernier, statut='CONTROLE'):
            s.valider_feuille(feuille, rh)

    def soumise(self):
        """La paie du mois dernier, complète et soumise à la direction."""
        self.valider_les_feuilles()
        rh, periode = User.objects.get(username='rh'), self.periode()
        paie.preparer(periode, rh)
        paie.soumettre(periode, rh)
        return periode

    def test_le_service_rh_prepare_la_paie_du_mois_et_la_soumet_a_la_direction(self):
        periode = self.periode()
        self.connecter('rh')
        liste = self.client.get('/e/periodes-paie/')
        self.assertEqual([(p.statut, p.effectif()) for p in liste.context['page_obj']], [('OUVERTE', 7), ('PAYEE', 9)])
        page = self.client.get(f'/e/periodes-paie/{periode.pk}/')
        self.assertEqual(page.context['en_attente'], [(nom, f'La feuille de pointage de {self.mois_dernier:%m/%Y} n\'est pas validée (RG-7.1).')
                                                      for nom in ('Koffi Brou', 'Lassina Ouattara')])
        for texte in ('Calculer les bulletins', 'Soumettre à la direction', 'Journal de paie', 'Trop-perçu', 'Serge Aka'):
            self.assertContains(page, texte)
        for texte in ('Valider la paie', 'Comptabiliser', 'Payer les salaires'):
            self.assertNotContains(page, texte)                          # à la direction, puis à la comptabilité
        _, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/soumettre/')
        self.assertIn('Sans bulletin ce mois-ci : Koffi Brou, Lassina Ouattara', message)
        self.valider_les_feuilles()
        page, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/preparer/')
        self.assertIn('9 bulletin(s) calculé(s)', message)
        self.assertEqual((list(page.context['en_attente']), periode.effectif()), ([], 9))
        retenues = {b.salarie.nom: b.autres_retenues for b in periode.bulletins.filter(autres_retenues__gt=0)}
        self.assertEqual(retenues, {'Ibrahim Sanogo': 50000, 'Serge Aka': 35000})         # l'acompte et le trop-perçu de mission
        # Une prime saisie après le calcul : le bulletin n'est plus à jour, la paie ne part pas en l'état.
        self.client.post('/e/elements-paie/nouveau/', {
            'salarie': self.salarie('Koffi Brou').pk, 'rubrique': RubriquePaie.objects.get(code='PRIM_EXCEPT').pk,
            'montant': '25000', 'mois_debut': f'{self.mois_dernier:%Y-%m}', 'mois_fin': f'{self.mois_dernier:%Y-%m}',
            'libelle': 'Prime de fin de campagne'})
        prime = ElementPaie.objects.get(libelle='Prime de fin de campagne')
        self.assertEqual((prime.mois_debut, prime.mois_fin, prime.montant), (self.mois_dernier, self.mois_dernier, 25000))
        self.assertEqual(self.client.get(f'/e/periodes-paie/{periode.pk}/').context['perimes'], [])       # contrôle à la demande
        page = self.client.get(f'/e/periodes-paie/{periode.pk}/?controle=1')
        self.assertEqual(page.context['perimes'], ['Koffi Brou'])
        self.assertContains(page, 'Bulletins à recalculer : Koffi Brou')
        _, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/soumettre/')
        self.assertIn('Bulletins à recalculer : Koffi Brou', message)
        bulletin = periode.bulletins.get(salarie__nom='Koffi Brou')
        _, message = self.poster(f'/e/bulletins/{bulletin.pk}/action/recalculer/')
        self.assertEqual(bulletin.lignes.get(rubrique__code='PRIM_EXCEPT').montant, 25000)
        page, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/soumettre/')
        self.assertIn('soumise à la direction', message)
        self.assertEqual(self.periode().statut, 'SOUMISE')
        self.assertNotContains(page, 'Calculer les bulletins')
        self.assertContains(page, 'Renvoyer en préparation')
        self.assertEqual(self.client.post(f'/e/periodes-paie/{periode.pk}/action/valider/').status_code, 403)
        _, message = self.poster(f'/e/bulletins/{bulletin.pk}/action/recalculer/')
        self.assertIn('soumise à la direction', message)                 # soumise, la paie ne se recalcule plus
        self.poster(f'/e/periodes-paie/{periode.pk}/action/rouvrir/')    # le service RH la reprend
        self.assertEqual(self.periode().statut, 'OUVERTE')
        self.assertNotContains(self.client.get(f'/e/periodes-paie/{periode.pk}/'), 'Chaque bulletin correspond')  # contrôle à la demande
        # La paie du mois en cours s'ouvre en choisissant son mois ; sans bulletin, elle se corrige ou se supprime.
        formulaire = self.client.get('/e/periodes-paie/nouveau/').context['form']
        self.assertEqual(formulaire.initial['mois'], self.ce_mois)
        self.client.post('/e/periodes-paie/nouveau/', {'mois': f'{self.ce_mois:%Y-%m}'})
        nouvelle = PeriodePaie.objects.get(mois=self.ce_mois)
        doublon = self.client.post('/e/periodes-paie/nouveau/', {'mois': f'{self.ce_mois:%Y-%m}'})
        self.assertEqual((doublon.status_code, PeriodePaie.objects.filter(mois=self.ce_mois).count()), (200, 1))
        self.assertEqual([('Modifier' in self.client.get(f'/e/periodes-paie/{p.pk}/').content.decode()) for p in (nouvelle, periode)],
                         [True, False])                                  # celle du mois dernier a ses bulletins
        self.client.post(f'/e/periodes-paie/{periode.pk}/supprimer/')
        self.assertTrue(PeriodePaie.objects.filter(pk=periode.pk).exists())
        # Sans paie le mois dernier, c'est elle qui est proposée.
        PeriodePaie.objects.filter(pk=periode.pk).update(mois=self.mois_dernier.replace(year=2001))
        self.assertEqual(self.client.get('/e/periodes-paie/nouveau/').context['form'].initial['mois'], self.mois_dernier)

    def test_la_liste_des_paies_lit_ses_totaux_en_une_fois(self):
        """Les totaux de chaque paie viennent avec la liste : son coût ne dépend pas du nombre de mois affichés."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.connecter('rh')

        def lectures():
            with CaptureQueriesContext(connection) as requetes:
                page = self.client.get('/e/periodes-paie/')
            return len(requetes), [(p.effectif(), p.brut(), p.cout_total()) for p in page.context['page_obj']]
        avant, totaux = lectures()
        soldee = self.periode(self.avant_dernier)
        self.assertEqual(totaux[1], (9, soldee.bulletins.count() and sum(b.brut for b in soldee.bulletins.all()),
                                     sum(b.brut + b.charges_patronales for b in soldee.bulletins.all())))
        for n in range(3, 9):
            PeriodePaie.objects.create(mois=ajouter_mois(self.ce_mois, -n))
        apres, totaux = lectures()
        self.assertEqual((apres, len(totaux), totaux[-1]), (avant, 8, (0, 0, 0)))
        # Lus avec la liste, ces totaux ne survivent pas à un recalcul : la paie relue donne les montants du jour.
        periode = [p for p in self.client.get('/e/periodes-paie/').context['page_obj'] if p.mois == self.mois_dernier][0]
        brut = periode.brut()
        ElementPaie.objects.create(salarie=self.salarie('Serge Aka'), rubrique=RubriquePaie.objects.get(code='PRIM_EXCEPT'),
                                   montant=40000, mois_debut=self.mois_dernier, mois_fin=self.mois_dernier)
        paie.calculer(periode, self.salarie('Serge Aka'))
        self.assertEqual(periode.brut(), brut + 40000)

    def test_la_direction_valide_puis_la_comptabilite_ecrit_et_paie(self):
        periode, banque = self.soumise(), CompteTresorerie.objects.get(code='BQ-XOF')
        mission = OrdreMission.objects.get(missionnaire__nom='Serge Aka', statut='DECOMPTE')
        self.connecter('compta')
        self.assertEqual(self.client.post(f'/e/periodes-paie/{periode.pk}/action/valider/').status_code, 403)
        self.assertNotContains(self.client.get(f'/e/periodes-paie/{periode.pk}/'), 'Renvoyer en préparation')
        self.connecter('dg')
        self.assertEqual(self.taches().get('Paies à valider'), 1)
        page = self.client.get(f'/e/periodes-paie/{periode.pk}/')
        self.assertContains(page, 'Valider la paie')
        self.assertNotContains(page, 'Comptabiliser')
        _, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/valider/')
        self.assertIn('9 bulletin(s) figé(s)', message)
        self.connecter('rh')                                             # validée : seule la direction la rouvre
        self.assertNotContains(self.client.get(f'/e/periodes-paie/{periode.pk}/?controle=1'), 'Renvoyer en préparation')
        self.assertEqual(self.client.post(f'/e/periodes-paie/{periode.pk}/action/rouvrir/').status_code, 403)
        self.assertEqual(self.client.get(f'/e/periodes-paie/{periode.pk}/?controle=1').context['controle'], False)
        self.connecter('dg')
        self.assertEqual(self.client.post(f'/e/periodes-paie/{periode.pk}/action/comptabiliser/').status_code, 403)
        self.connecter('compta')
        self.assertEqual(self.taches().get('Paies à comptabiliser'), 1)
        page, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/comptabiliser/', {'date': ''})
        periode = self.periode()
        self.assertEqual((periode.statut, periode.ecriture.date, periode.ecriture.piece),
                         ('COMPTABILISEE', periode.fin(), f'PAIE-{self.mois_dernier:%Y-%m}'))
        self.assertContains(page, periode.ecriture.numero)
        self.assertEqual(OrdreMission.objects.get(pk=mission.pk).statut, 'CLOTURE')      # RG-7.5 : soldée par la retenue
        _, message = self.poster(f'/e/periodes-paie/{periode.pk}/action/payer/', {'date': f'{self.aujourd_hui:%Y-%m-%d}'})
        self.assertIn('compte de caisse ou de banque', message)
        self.poster(f'/e/periodes-paie/{periode.pk}/action/payer/', {
            'compte_tresorerie': banque.pk, 'date': f'{self.aujourd_hui:%Y-%m-%d}', 'reference': 'VIR-ESSAI'})
        periode = self.periode()
        self.assertEqual((periode.statut, periode.compte_tresorerie, MouvementTresorerie.objects.get(reference='VIR-ESSAI').montant),
                         ('PAYEE', banque, -periode.net_a_payer()))
        self.assertEqual({t: n for t, n in self.taches().items() if 'Paie' in t or 'Salaires' in t}, {})

    def test_le_bulletin_detaille_ses_rubriques_et_s_imprime(self):
        soldee, usine = self.periode(self.avant_dernier), Usine.objects.get(code='U01')
        adjoua = self.salarie('Adjoua Kouadio')
        bulletin = soldee.bulletins.get(salarie=adjoua)
        self.connecter('rh')
        liste = self.client.get(f'/e/bulletins/?periode={soldee.pk}')
        self.assertEqual((liste.context['page_obj'].paginator.count, dict(liste.context['totaux'])['Net à payer']),
                         (9, soldee.net_a_payer()))
        # Par établissement : Awa et Ibrahim, à la collecte, ne relèvent d'aucune usine.
        self.assertEqual(self.client.get(f'/e/bulletins/?periode={soldee.pk}&contrat__usine={usine.pk}').context['page_obj']
                         .paginator.count, 7)
        self.assertEqual(self.client.get(f'/e/bulletins/?q={adjoua.code}').context['page_obj'].paginator.count, 2)
        page = self.client.get(f'/e/bulletins/{bulletin.pk}/')
        for texte in ('Salaire des heures travaillées', 'Prime de rendement', 'CNPS — retraite, part salariale', 'Données du mois',
                      'Heures pointées hors heures supplémentaires', 'Bulletin à imprimer', 'CNPS — accidents du travail'):
            self.assertContains(page, texte)
        self.assertNotContains(page, 'Recalculer')                       # validé : figé (RG-7.4)
        _, message = self.poster(f'/e/bulletins/{bulletin.pk}/action/recalculer/')
        self.assertIn('ne se recalculent plus (RG-7.4)', message)
        self.assertEqual(bulletin.net_a_payer,
                         bulletin.brut - bulletin.cotisations_salariales - bulletin.impot - bulletin.autres_retenues)
        # Imprimé : les rubriques marquées « non affichées » n'y figurent pas.
        bulletin.lignes.filter(rubrique__code='CNPS_AT').update(affichage=False)
        imprime = self.client.get(f'/rh/bulletin/{bulletin.pk}/')
        for texte in ('Bulletin de paie', adjoua.nom, adjoua.numero_cnps, 'Opérateur de séchoir', 'Net à payer',
                      'CNPS — prestations familiales', 'Indemnité de transport'):
            self.assertContains(imprime, texte)
        self.assertNotContains(imprime, 'CNPS — accidents du travail')
        # La fiche de l'employé réunit ses bulletins et ses missions.
        fiche = self.client.get(f'/e/collaborateurs/{adjoua.pk}/')
        self.assertContains(fiche, 'Bulletins de paie')
        self.assertContains(fiche, bulletin.numero)

    def test_chacun_ne_voit_que_ses_propres_bulletins_valides(self):
        soldee, en_cours = self.periode(self.avant_dernier), self.periode()
        awa, koffi = self.salarie('Awa Koné'), self.salarie('Koffi Brou')
        sien, autre, a_venir = (soldee.bulletins.get(salarie=awa), soldee.bulletins.get(salarie=koffi),
                                en_cours.bulletins.get(salarie=awa))
        self.connecter('collecte')
        self.assertEqual(list(self.client.get('/e/bulletins/').context['page_obj']), [sien])
        self.assertEqual(self.codes(f'/e/bulletins/{sien.pk}/', f'/rh/bulletin/{sien.pk}/', f'/e/bulletins/{autre.pk}/',
                                    f'/rh/bulletin/{autre.pk}/', f'/e/bulletins/{a_venir.pk}/', f'/rh/bulletin/{a_venir.pk}/'),
                         [200, 200, 404, 404, 404, 404])                 # ni celui d'un collègue, ni le sien avant validation
        espace = self.client.get('/rh/mon-espace/')
        self.assertContains(espace, 'Mes bulletins de paie')
        self.assertContains(espace, f'/rh/bulletin/{sien.pk}/')
        self.assertEqual(self.codes('/e/periodes-paie/', f'/e/periodes-paie/{soldee.pk}/', '/rh/paie/journal/',
                                    '/rh/paie/declarations/', '/rh/paie/masse-salariale/', '/e/elements-paie/', '/e/acomptes/',
                                    '/e/rubriques-paie/', '/e/structures-paie/', '/e/baremes-impot/'), [403] * 10)
        # Un responsable d'équipe ne voit pas la paie de ses collaborateurs ; la comptable voit la paie du mois, pas les bulletins.
        self.connecter('production')
        self.assertEqual([b.salarie.nom for b in self.client.get('/e/bulletins/').context['page_obj']], ['Koffi Brou'])
        self.connecter('compta')
        self.assertEqual([b.salarie.nom for b in self.client.get('/e/bulletins/').context['page_obj']], ['Fatou Diabaté'])
        self.assertEqual(self.codes('/e/periodes-paie/', f'/e/periodes-paie/{soldee.pk}/', '/rh/paie/journal/',
                                    '/rh/paie/declarations/', '/rh/paie/masse-salariale/', '/e/acomptes/', '/e/rubriques-paie/',
                                    '/e/elements-paie/', f'/e/bulletins/{autre.pk}/'), [200] * 7 + [403, 404])
        from django.contrib.auth.models import Group
        sans_fiche = User.objects.create_user('directeur_adjoint')       # de la direction, sans fiche de salarié
        sans_fiche.groups.add(Group.objects.get(name='Direction'))
        self.client.force_login(sans_fiche)
        self.assertEqual(self.client.get('/e/bulletins/').context['page_obj'].paginator.count, 16)
        self.connecter('dg')                                             # la direction contrôle avant de valider
        self.assertEqual((self.client.get('/e/bulletins/').context['page_obj'].paginator.count,
                          self.codes(f'/e/bulletins/{a_venir.pk}/', f'/rh/bulletin/{autre.pk}/', '/rh/paie/journal/')),
                         (16, [200, 200, 200]))
        self.connecter('controle')                                       # le contrôle de gestion : des coûts, pas des salaires
        self.assertEqual(self.codes('/rh/paie/masse-salariale/', '/rh/missions/couts/', '/rh/paie/journal/', '/e/bulletins/',
                                    '/e/periodes-paie/'), [200, 200, 403, 403, 403])

    def test_les_etats_de_la_paie(self):
        soldee, en_cours = self.periode(self.avant_dernier), self.periode()
        self.connecter('rh')
        journal = self.client.get(f'/rh/paie/journal/?mois={self.avant_dernier:%Y-%m}')
        codes = [l['rubrique'].code for l in journal.context['rubriques']]
        self.assertEqual((codes[0], codes[-3:], journal.context['totaux']['net_a_payer'], len(journal.context['bulletins'])),
                         ('SAL_BASE', ['CNPS_AT', 'FDFP_TA', 'FDFP_FPC'], soldee.net_a_payer(), 9))
        transport = next(l for l in journal.context['rubriques'] if l['rubrique'].code == 'PRIM_TRANSPORT')
        self.assertEqual((transport['salaries'], transport['montant']), (9, 270000))     # 30 000 F chacun
        self.assertContains(journal, 'Indemnité de logement')
        # Sans mois choisi : la dernière paie, encore en préparation — c'est l'état de contrôle avant validation.
        self.assertEqual(self.client.get('/rh/paie/journal/').context['periode'], en_cours)
        declarations = self.client.get(f'/rh/paie/declarations/?mois={self.avant_dernier:%Y-%m}')
        totaux = soldee.bulletins.all()
        self.assertEqual(([l['rubrique'].code for l in declarations.context['cotisations']],
                          declarations.context['total_cotisations'], len(declarations.context['impot']),
                          declarations.context['total_impot']),
                         (['CNPS_RETRAITE', 'CNPS_RETRAITE_PAT', 'CNPS_PF', 'CNPS_AT', 'FDFP_TA', 'FDFP_FPC'],
                          sum(b.cotisations_salariales + b.charges_patronales for b in totaux), 9, sum(b.impot for b in totaux)))
        self.assertEqual([compte.numero for compte, _ in declarations.context['organismes']], ['4311', '4312', '4313', '4428'])
        self.assertContains(declarations, 'FDFP')
        self.assertContains(declarations, self.salarie('Awa Koné').numero_cnps)
        attente = self.client.get(f'/rh/paie/declarations/?mois={self.mois_dernier:%Y-%m}')
        self.assertEqual(attente.context['cotisations'], [])
        self.assertContains(attente, 'pas encore validée')
        masse = self.client.get(f'/rh/paie/masse-salariale/?du={self.avant_dernier:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        self.assertEqual(([(l['centre_cout'].code, l['bulletins']) for l in masse.context['lignes']], masse.context['total']),
                         ([('ADMIN', 3), ('COL-ABOISSO', 1), ('EXPORT', 1), ('PROD-U01', 3), ('VH0001', 1)], soldee.cout_total()))

    def test_le_parametrage_de_la_paie_garde_son_historique(self):
        """RG-7.4 — taux, plafonds, formules et barèmes se modifient par une nouvelle version datée."""
        retraite = RubriquePaie.objects.get(code='CNPS_RETRAITE')
        version = retraite.versions.get()
        suivant = ajouter_mois(self.ce_mois, 1)
        self.connecter('rh')
        self.assertEqual(self.client.get('/e/rubriques-paie/').context['page_obj'].paginator.count, 28)
        page = self.client.get(f'/e/rubriques-paie/{retraite.pk}/')
        for texte in ('Versions', 'BRUT_COTISABLE', '6,3', '4313'):
            self.assertContains(page, texte)
        ajouter = f'/e/rubriques-paie/{retraite.pk}/lignes/versions/ajouter/'
        self.client.post(ajouter, {'versions-date_effet': f'{suivant:%Y-%m-%d}', 'versions-mode': 'POURCENTAGE',
                                   'versions-taux': '6.5', 'versions-base': 'BRUT_COTISABLE', 'versions-plafond': '1647315'})
        retraite = RubriquePaie.objects.get(code='CNPS_RETRAITE')
        self.assertEqual([retraite.version_au(mois).taux for mois in (self.mois_dernier, suivant)], [D('6.3'), D('6.5')])
        # La version qui a servi à la paie validée ne se corrige plus, et ne se supprime pas.
        modifier = f'/e/rubriques-paie/{retraite.pk}/lignes/versions/{version.pk}/modifier/'
        refus = self.client.post(modifier, {'date_effet': '2024-01-01', 'mode': 'POURCENTAGE', 'taux': '7', 'base': 'BRUT_COTISABLE'})
        self.assertContains(refus, 'nouvelle version datée')
        self.client.post(f'/e/rubriques-paie/{retraite.pk}/lignes/versions/{version.pk}/supprimer/')
        self.assertEqual(retraite.versions.get(pk=version.pk).taux, D('6.3'))
        # Une formule ne fait que calculer, sur des données connues.
        prime = RubriquePaie.objects.get(code='PRIM_ANCIENNETE')
        for formule in ('__import__("os").system("ls")', 'SALAIRE_INCONNU * 2'):
            _, message = self.poster(f'/e/rubriques-paie/{prime.pk}/lignes/versions/ajouter/', {
                'versions-date_effet': f'{suivant:%Y-%m-%d}', 'versions-mode': 'FORMULE', 'versions-formule': formule})
            self.assertIn('Formule', message)
        self.assertEqual(prime.versions.count(), 1)
        self.assertEqual([st.rubriques.count() for st in StructurePaie.objects.order_by('code')], [24, 25])
        formulaire = self.client.get('/e/contrats-travail/nouveau/').context['form']
        self.assertEqual(sorted(st.code for st in formulaire.fields['structure'].queryset), ['HORAIRE', 'MENSUEL'])
        precedentes = dict(self.client.get(f'/e/rubriques-paie/{retraite.pk}/').context['precedentes'])
        self.assertEqual(('SAL_BASE' in precedentes, 'ITS' in precedentes, 'CNPS_RETRAITE' in precedentes), (True, False, False))
        RubriquePaie.objects.filter(code='PRIM_EXCEPT').update(actif=False)
        offertes = self.client.get(f'/e/structures-paie/{StructurePaie.objects.get(code="HORAIRE").pk}/modifier/').context['form']
        self.assertEqual((offertes.fields['rubriques'].queryset.filter(code='PRIM_EXCEPT').exists(),
                          offertes.fields['rubriques'].queryset.filter(code='SAL_BASE').exists()), (False, True))
        structure = self.client.get(f'/e/structures-paie/{StructurePaie.objects.get(code="HORAIRE").pk}/')
        self.assertContains(structure, 'Salaire des heures travaillées')
        self.assertNotContains(structure, 'Absence pour congés payés')
        # Le barème de l'impôt : figé par la paie validée, il se prépare pour la loi de finances suivante.
        bareme = BaremeImpot.objects.get()
        page = self.client.get(f'/e/baremes-impot/{bareme.pk}/')
        self.assertContains(page, 'a servi à des paies validées')
        self.assertEqual(self.client.post(f'/e/baremes-impot/{bareme.pk}/lignes/tranches/ajouter/',
                                          {'tranches-plancher': '50000', 'tranches-taux': '5'}).status_code, 403)
        effet = self.ce_mois.replace(year=self.ce_mois.year + 1, month=1)
        self.poster(f'/e/baremes-impot/{bareme.pk}/action/dupliquer/', {'date': f'{effet:%Y-%m-%d}', 'libelle': 'Loi de finances'})
        nouveau = BaremeImpot.objects.get(date_effet=effet)
        tranche = nouveau.tranches.get(plancher=75000)
        self.client.post(f'/e/baremes-impot/{nouveau.pk}/lignes/tranches/{tranche.pk}/modifier/', {'plancher': '80000', 'taux': '16'})
        self.assertEqual((nouveau.tranches.count(), nouveau.reductions.count(), nouveau.tranches.filter(plancher=80000).count(),
                          bareme.tranches.filter(plancher=75000).count()), (6, 9, 1, 1))
        # La comptabilité consulte le paramétrage — les comptes des rubriques la concernent — sans le modifier.
        self.connecter('compta')
        page = self.client.get(f'/e/rubriques-paie/{retraite.pk}/')
        self.assertNotContains(page, 'Modifier')
        self.assertEqual([self.client.post(a, {}).status_code for a in (f'/e/rubriques-paie/{retraite.pk}/modifier/', ajouter,
                                                                       f'/e/baremes-impot/{bareme.pk}/action/dupliquer/')],
                         [403, 403, 403])

    def test_les_elements_individuels_et_les_acomptes(self):
        koffi, lassina, caisse = self.salarie('Koffi Brou'), self.salarie('Lassina Ouattara'), CompteTresorerie.objects.get(code='CAISSE')
        self.connecter('rh')
        liste = self.client.get('/e/elements-paie/')
        self.assertEqual(sorted((e.salarie.nom, e.rubrique.code) for e in liste.context['page_obj']), [
            ('Adjoua Kouadio', 'PRIM_RENDEMENT'), ('Awa Koné', 'PRIM_LOGEMENT'), ('Désiré N\'Guessan', 'PRIM_LOGEMENT'),
            ('Ibrahim Sanogo', 'ACOMPTE'), ('Serge Aka', 'RET_MISSION')])
        # Seules les rubriques « saisies » se renseignent à la main ; l'acompte et la mission créent les leurs.
        formulaire = self.client.get('/e/elements-paie/nouveau/').context['form']
        self.assertEqual((formulaire.fields['salarie'].queryset.count(), {t.type for t in formulaire.fields['salarie'].queryset}),
                         (10, {'SALARIE'}))                              # dont la recrue du mois
        self.assertEqual(sorted(r.code for r in formulaire.fields['rubrique'].queryset),
                         ['PRIM_EXCEPT', 'PRIM_LOGEMENT', 'PRIM_RENDEMENT', 'RAPPEL', 'SAISIE_ARRET'])
        retenue = ElementPaie.objects.get(rubrique__code='ACOMPTE')
        page = self.client.get(f'/e/elements-paie/{retenue.pk}/')
        self.assertContains(page, Acompte.objects.get(statut='VERSE').numero)
        self.assertNotContains(page, 'Modifier')
        self.client.post(f'/e/elements-paie/{retenue.pk}/modifier/', {'montant': '1'})
        self.client.post(f'/e/elements-paie/{retenue.pk}/supprimer/')
        self.assertEqual(ElementPaie.objects.get(pk=retenue.pk).montant, 50000)
        logement = ElementPaie.objects.get(salarie__nom='Awa Koné')
        self.assertContains(self.client.get(f'/e/elements-paie/{logement.pk}/'), 'Modifier')
        # L'acompte : demandé au service RH, versé par la comptabilité, retenu sur la paie du mois choisi.
        a_verser = Acompte.objects.get(statut='BROUILLON')
        self.assertEqual((a_verser.salarie, self.client.get('/e/acomptes/').context['page_obj'].paginator.count), (lassina, 2))
        self.assertEqual(self.client.post(f'/e/acomptes/{a_verser.pk}/action/verser/').status_code, 403)
        self.client.post('/e/acomptes/nouveau/', {'salarie': koffi.pk, 'date': f'{self.aujourd_hui:%Y-%m-%d}', 'montant': '40000',
                                                  'mois': f'{self.ce_mois:%Y-%m}', 'compte_tresorerie': caisse.pk})
        demande = Acompte.objects.get(salarie=koffi)
        self.assertEqual((demande.mois, demande.statut), (self.ce_mois, 'BROUILLON'))
        self.connecter('compta')
        self.assertEqual(self.taches().get('Acomptes sur salaires à verser'), 2)
        _, message = self.poster(f'/e/acomptes/{a_verser.pk}/action/verser/')
        self.assertIn('Acompte de 30\u202f000 FCFA versé à Lassina Ouattara', message)
        a_verser.refresh_from_db()
        self.assertEqual((a_verser.statut, a_verser.element.rubrique.code, a_verser.element.mois_debut,
                          MouvementTresorerie.objects.get(reference=a_verser.numero).montant),
                         ('VERSE', 'ACOMPTE', self.ce_mois, -30000))
        self.connecter('production')
        self.assertEqual(self.codes('/e/acomptes/', f'/e/acomptes/{demande.pk}/', '/e/elements-paie/'), [403, 403, 403])
        # Les formulaires ne proposent que les salariés en activité et les comptes en FCFA.
        Tiers.objects.filter(pk=lassina.pk).update(actif=False)
        self.connecter('rh')
        for adresse in ('/e/elements-paie/nouveau/', '/e/acomptes/nouveau/'):
            self.assertEqual(self.client.get(adresse).context['form'].fields['salarie'].queryset.count(), 9)
        CompteTresorerie.objects.filter(code='MOMO').update(actif=False)
        comptes = self.client.get('/e/acomptes/nouveau/').context['form'].fields['compte_tresorerie'].queryset
        self.assertEqual(({c.devise for c in comptes}, comptes.filter(code__in=('BQ-USD', 'MOMO')).exists(), comptes.filter(code='CAISSE').exists()),
                         ({'XOF'}, False, True))
        self.assertNotIn(CompteTresorerie.objects.get(code='MOMO').pk, [v for v, _ in Choix_comptes()])


class EcransMissions(Demo):
    """Écran 7.4 — l'ordre de mission : autorisation, avance, décompte et régularisation."""

    def test_le_collaborateur_demande_sa_mission_et_son_responsable_l_approuve(self):
        serge, depart = self.salarie('Serge Aka'), self.aujourd_hui + timedelta(days=14)
        from core.models import ZoneCollecte
        ZoneCollecte.objects.create(code='FERMEE', libelle='Zone fermée', actif=False)
        Tiers.objects.filter(nom='Lassina Ouattara').update(actif=False)
        self.connecter('rh')                                             # pour un salarié sans compte : les salariés en activité
        formulaire = self.client.get('/e/missions/nouveau/').context['form']
        self.assertEqual((formulaire.fields['missionnaire'].queryset.count(), formulaire.fields['zone'].queryset.filter(code='FERMEE').exists(),
                          formulaire.fields['centre_cout'].queryset.filter(actif=False).exists()), (9, False, False))
        self.connecter('logistique')
        formulaire = self.client.get('/e/missions/nouveau/').context['form']
        self.assertEqual((list(formulaire.fields['missionnaire'].queryset), formulaire.initial['missionnaire']), ([serge], serge.pk))
        self.client.post('/e/missions/nouveau/', {
            'missionnaire': serge.pk, 'objet': 'Visite du transitaire', 'destination': 'Abidjan', 'zone_destination': 'NATIONAL',
            'date_debut': f'{depart:%Y-%m-%d}', 'date_fin': f'{depart + timedelta(days=1):%Y-%m-%d}', 'transport': 'TRANSPORT_COMMUN',
            'frais_transport': '10000', 'avance_demandee': '40000', 'centre_cout': CentreCout.objects.get(code='EXPORT').pk})
        mission = OrdreMission.objects.get(objet='Visite du transitaire')
        page = self.client.get(f'/e/missions/{mission.pk}/')
        # Agent de maîtrise, ailleurs en Côte d'Ivoire : 2 jours à 15 000 F, une nuit à 25 000 F, 10 000 F de transport.
        self.assertEqual((mission.statut, page.context['prevues'], page.context['per_diem'], page.context['hebergement']),
                         ('BROUILLON', 65000, 15000, 25000))
        for texte in ('Demander la mission', 'Indemnités prévues', '2 jours', '1 nuit'):
            self.assertContains(page, texte)
        page, message = self.poster(f'/e/missions/{mission.pk}/action/soumettre/')
        self.assertIn('65\u202f000 FCFA d\'indemnités prévues', message)
        self.assertContains(page, 'Décision attendue : Direction générale')
        self.assertNotContains(page, 'Approuver')
        self.assertEqual(self.client.post(f'/e/missions/{mission.pk}/action/approuver/').status_code, 403)
        self.assertEqual(sorted(m.statut for m in self.client.get('/e/missions/').context['page_obj']), ['DECOMPTE', 'SOUMIS'])
        self.assertEqual(self.client.get(f'/e/missions/{OrdreMission.objects.filter(missionnaire__nom="Awa Koné")[0].pk}/')
                         .status_code, 404)
        self.connecter('dg')
        self.assertEqual(self.taches().get('Ordres de mission à approuver'), 3)          # la sienne, et les deux d'Ibrahim
        self.poster(f'/e/missions/{mission.pk}/action/approuver/')
        mission.refresh_from_db()
        self.assertEqual((mission.statut, mission.approbateur.username), ('APPROUVE', 'dg'))
        # Awa voit ses missions et celles de son équipe ; elle approuve celle d'Ibrahim, jamais la sienne.
        ibrahim = OrdreMission.objects.get(missionnaire__nom='Ibrahim Sanogo', affectation_parc__isnull=True)
        # (l'autre est l'ordre de mission de sa tournée d'hier, transmis par le parc automobile : RG-11.6)
        self.connecter('collecte')
        self.assertEqual(sorted(m.missionnaire.nom for m in self.client.get('/e/missions/').context['page_obj']),
                         ['Awa Koné', 'Awa Koné', 'Ibrahim Sanogo', 'Ibrahim Sanogo'])
        self.assertEqual(self.taches().get('Ordres de mission à approuver'), 2)
        _, message = self.poster(f'/e/missions/{ibrahim.pk}/action/refuser/', {'motif': ''})
        self.assertIn('motif', message)
        self.poster(f'/e/missions/{ibrahim.pk}/action/approuver/')
        self.assertEqual(OrdreMission.objects.get(pk=ibrahim.pk).statut, 'APPROUVE')
        self.connecter('production')                                     # ni mission, ni équipe en mission
        self.assertEqual(self.client.get('/e/missions/').context['page_obj'].paginator.count, 0)

    def test_la_comptabilite_verse_l_avance_etablit_le_decompte_et_regularise(self):
        caisse = CompteTresorerie.objects.get(code='CAISSE')
        nadia, terminee = (OrdreMission.objects.get(missionnaire__nom=nom, statut='APPROUVE') for nom in ('Nadia Coulibaly', 'Awa Koné'))
        self.connecter('rh')
        self.assertEqual(self.client.post(f'/e/missions/{nadia.pk}/action/avance/', {'compte_tresorerie': caisse.pk}).status_code, 403)
        self.connecter('collecte')
        self.assertEqual(self.client.post(f'/e/missions/{terminee.pk}/action/decompter/').status_code, 403)
        self.connecter('compta')
        self.assertEqual({t: n for t, n in self.taches().items() if 'ission' in t},
                         {'Avances de mission à verser': 1, 'Missions terminées à décompter': 1})
        self.assertEqual(self.client.get('/e/missions/').context['page_obj'].paginator.count, 6)     # dont celle d'une tournée
        suivi = self.client.get('/rh/missions/avances/')
        self.assertEqual(sorted((a['mission'].missionnaire.nom, a['a_justifier'], a['solde']) for a in suivi.context['avances']),
                         [('Awa Koné', 80000, 80000), ('Serge Aka', 0, 35000)])
        self.assertEqual([suivi.context[k] for k in ('a_justifier', 'trop_percus', 'complements')], [80000, 35000, 0])
        # Selon l'étape, la comptabilité verse l'avance, ou fait rembourser celle d'une mission annulée.
        decomptee, cloturee = (OrdreMission.objects.get(statut=x) for x in ('DECOMPTE', 'CLOTURE'))
        boutons = lambda m: [b for b in ('/action/avance/', '/action/rembourser/', '/action/annuler/', '/action/decompter/')  # noqa: E731
                             if b in self.client.get(f'/e/missions/{m.pk}/').content.decode()]
        self.assertEqual([boutons(x) for x in (nadia, terminee, decomptee, cloturee)],
                         [['/action/avance/', '/action/decompter/'], ['/action/rembourser/', '/action/decompter/'], [], []])
        from rh import missions as ms
        sans_avance = OrdreMission.objects.create(missionnaire=self.salarie('Koffi Brou'), objet='Réception d\'un séchoir',
                                                  destination='San-Pédro', date_debut=self.aujourd_hui + timedelta(days=20),
                                                  date_fin=self.aujourd_hui + timedelta(days=20), avance_demandee=0)
        ms.soumettre(sans_avance)
        ms.approuver(sans_avance)
        self.assertEqual(boutons(sans_avance), ['/action/decompter/'])   # rien à verser d'avance
        choix = [v for v, _ in Choix_comptes()]
        self.assertEqual((CompteTresorerie.objects.get(code='BQ-USD').pk in choix, caisse.pk in choix), (False, True))
        self.assertContains(suivi, 'retenu sur la paie')
        page = self.client.get(f'/e/missions/{nadia.pk}/')
        self.assertContains(page, f'/e/missions/{nadia.pk}/action/avance/')
        self.assertNotContains(page, 'Régulariser')
        self.poster(f'/e/missions/{nadia.pk}/action/avance/', {'compte_tresorerie': caisse.pk, 'date': f'{self.aujourd_hui:%Y-%m-%d}'})
        self.assertEqual(OrdreMission.objects.get(pk=nadia.pk).avance_versee, 20000)
        # Au retour d'Awa : 105 000 F d'indemnités pour 80 000 F d'avance, soit 25 000 F à lui verser.
        page, message = self.poster(f'/e/missions/{terminee.pk}/action/decompter/', {'date_retour': '', 'date': ''})
        self.assertIn('complément de 25\u202f000 FCFA à verser', message)
        suivi = self.client.get('/rh/missions/avances/')
        self.assertEqual([suivi.context[k] for k in ('a_justifier', 'trop_percus', 'complements')], [20000, 35000, 25000])
        self.assertContains(page, 'Complément de 25\u202f000 FCFA à verser')       # espace fine insécable à l'écran
        self.assertContains(page, 'Régulariser')
        self.poster(f'/e/missions/{terminee.pk}/action/regulariser/', {'mode': 'TRESORERIE', 'compte_tresorerie': caisse.pk,
                                                                      'date': f'{self.aujourd_hui:%Y-%m-%d}', 'mois': ''})
        terminee.refresh_from_db()
        self.assertEqual((terminee.statut, terminee.solde(), MouvementTresorerie.objects.filter(reference=terminee.numero)
                          .order_by('id').last().montant), ('CLOTURE', 0, -25000))
        self.assertEqual({t: n for t, n in self.taches().items() if 'ission' in t}, {})
        suivi = self.client.get('/rh/missions/avances/')
        self.assertEqual([suivi.context[k] for k in ('a_justifier', 'trop_percus', 'complements')], [20000, 35000, 0])
        # Coût des missions décomptées, par collaborateur, activité et zone.
        couts = self.client.get(f'/rh/missions/couts/?du={self.avant_dernier:%Y-%m-%d}&au={self.aujourd_hui:%Y-%m-%d}')
        self.assertEqual(([(c['missionnaire'].nom, c['missions'], c['jours'], c['cout']) for c in couts.context['lignes']],
                          couts.context['total']), ([('Awa Koné', 2, 6, 235000), ('Serge Aka', 1, 1, 25000)], 260000))
        self.connecter('production')
        self.assertEqual(self.codes('/rh/missions/avances/', '/rh/missions/couts/'), [403, 403])

    def test_une_mission_dont_l_avance_est_versee_s_annule_en_la_remboursant(self):
        caisse = CompteTresorerie.objects.get(code='CAISSE')
        mission = OrdreMission.objects.get(missionnaire__nom='Awa Koné', statut='APPROUVE')
        self.connecter('collecte')
        self.assertNotContains(self.client.get(f'/e/missions/{mission.pk}/'), 'Annuler')
        self.assertEqual(self.client.post(f'/e/missions/{mission.pk}/action/annuler/').status_code, 403)
        self.connecter('compta')
        self.assertContains(self.client.get(f'/e/missions/{mission.pk}/'), 'Annuler et faire rembourser')
        self.poster(f'/e/missions/{mission.pk}/action/rembourser/', {'compte_tresorerie': caisse.pk, 'date': ''})
        mission.refresh_from_db()
        self.assertEqual((mission.statut, mission.solde()), ('ANNULE', 0))
        # Sans avance versée, c'est le missionnaire — ou le service RH — qui annule.
        nadia = OrdreMission.objects.get(missionnaire__nom='Nadia Coulibaly')
        self.assertEqual(self.client.post(f'/e/missions/{nadia.pk}/action/annuler/').status_code, 403)
        self.connecter('rh')
        self.poster(f'/e/missions/{nadia.pk}/action/annuler/')
        self.assertEqual(OrdreMission.objects.get(pk=nadia.pk).statut, 'ANNULE')
        self.assertNotContains(self.client.get(f'/e/missions/{nadia.pk}/'), '/action/annuler/')       # annulée, c'est fini

    def test_une_note_de_frais_se_rattache_a_la_mission_en_cours(self):
        awa = self.salarie('Awa Koné')
        mission = OrdreMission.objects.get(missionnaire=awa, statut='APPROUVE')
        self.connecter('collecte')
        page = self.client.get(f'/e/missions/{mission.pk}/')
        nouvelle = f'/e/notes-frais/nouveau/?collaborateur={awa.pk}&mission={mission.pk}'
        self.assertContains(page, nouvelle.replace('&', '&amp;'))
        formulaire = self.client.get(nouvelle).context['form']
        self.assertEqual((list(formulaire.fields['mission'].queryset), str(formulaire.initial['mission'])), ([mission], str(mission.pk)))
        self.assertEqual((formulaire.initial['centre_cout'], formulaire.initial['zone']), (mission.centre_cout_id, mission.zone_id))
        self.client.post('/e/notes-frais/nouveau/', {'collaborateur': awa.pk, 'date': f'{self.aujourd_hui:%Y-%m-%d}',
                                                     'objet': 'Péages de la tournée', 'mission': mission.pk})
        note = NoteFrais.objects.get(objet='Péages de la tournée')
        self.assertEqual(note.mission, mission)
        page = self.client.get(f'/e/missions/{mission.pk}/')
        self.assertContains(page, 'Notes de frais rattachées')
        self.assertContains(page, note.numero)
        self.assertContains(self.client.get(f'/e/notes-frais/{note.pk}/'), mission.numero)
        # Serge n'a plus de mission en cours : rien ne lui est proposé.
        self.connecter('logistique')
        self.assertEqual(list(self.client.get('/e/notes-frais/nouveau/').context['form'].fields['mission'].queryset), [])

    def test_le_bareme_des_missions_et_le_menu_suivent_le_profil(self):
        self.connecter('rh')
        self.assertEqual(self.client.get('/e/bareme-missions/').context['page_obj'].paginator.count, 8)
        self.client.post('/e/bareme-missions/nouveau/', {'destination': 'REGION', 'duree_min': '10', 'per_diem': '6000',
                                                         'hebergement': '12000'})
        self.assertEqual(BaremeMission.objects.filter(destination='REGION').count(), 2)
        self.assertEqual(self.menu('Paie et missions'), [
            'Acomptes sur salaires', 'Bulletins de paie', 'Coût des missions', 'Déclarations sociales et fiscale',
            'Journal de paie', 'Masse salariale', 'Ordres de mission', 'Paies du mois', 'Suivi des avances de mission',
            'Éléments de paie individuels'])
        self.assertEqual(self.taches().get('Paies en préparation'), 1)
        espace = self.client.get('/rh/mon-espace/')
        self.assertContains(espace, 'Mes missions')
        self.assertContains(espace, 'Salon de l')
        self.connecter('collecte')
        self.assertEqual(self.menu('Paie et missions'), ['Bulletins de paie', 'Ordres de mission'])
        self.assertEqual(self.codes('/e/bareme-missions/'), [403])
        self.connecter('controle')
        self.assertEqual(self.menu('Paie et missions'), ['Coût des missions', 'Masse salariale'])
        self.connecter('compta')
        self.assertEqual(self.menu('Paie et missions'), [
            'Acomptes sur salaires', 'Bulletins de paie', 'Coût des missions', 'Déclarations sociales et fiscale',
            'Journal de paie', 'Masse salariale', 'Ordres de mission', 'Paies du mois', 'Suivi des avances de mission'])
        self.connecter('magasin')
        self.assertEqual(self.menu('Paie et missions'), [])
