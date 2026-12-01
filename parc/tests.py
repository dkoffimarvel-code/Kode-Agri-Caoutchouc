"""Tests du module 11 — gestion du parc automobile, première livraison : fiche véhicule (§ 11.1), documents réglementaires
(§ 11.4), entretien sur compteur (§ 11.2, RG-11.1), carburant (§ 11.3), coût de revient (§ 11.6)."""
import io
from datetime import date, datetime
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from achats import services as acs
from achats.models import LigneSortie, SortieStock
from compta import services as cs
from compta.models import FactureFournisseur
from core.ecrans import COMPTA, MAINT, PARC, PROD, RESP_MAINT
from core.models import (Article, CategorieArticle, CentreCout, EcritureAnalytique, Entrepot, ErreurMetier, LigneEcriture, Tiers,
                         Usine, ZoneCollecte, mouvement, stock)
from maintenance import services as ms
from maintenance.models import (Compteur, Equipement, OrdreTravail, PieceOT, PlanPreventif, Releve, Technicien, TempsPasse,
                                TypeMaintenance)
from maintenance.tests import utilisateur
from parc import indicateurs as ind
from parc import services as ps
from parc.models import DocumentVehicule, LigneReleve, Plein, ReleveCarburant, TypeDocument, Vehicule


def heure(*args):
    return timezone.make_aware(datetime(*args))


class Base(TestCase):
    """Usine 1 : le camion de collecte 4521 JK 01 (84 000 km au 1er février, réservoir de 300 L, 32 L/100 km de référence)
    et le chariot élévateur CHAR-02 (1 200 heures, 4 L/h). Le magasin a 5 000 litres de gasoil à 650 F le litre. Nous
    sommes le lundi 2 mars 2026, 8 h."""

    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.parc, cls.resp, cls.tech = utilisateur('parc', PARC), utilisateur('resp', RESP_MAINT), utilisateur('tech', MAINT)
        cls.compta, cls.prod = utilisateur('compta', COMPTA), utilisateur('prod', PROD)
        cls.admin = User.objects.create_superuser('admin2', password='x')
        cls.u1 = Usine.objects.get(code='U01')
        cls.magasin = Entrepot.objects.get(code='U01-MAGA')
        cls.aboisso = ZoneCollecte.objects.create(code='ABOISSO', libelle='Zone d\'Aboisso')
        cls.bonoua = ZoneCollecte.objects.create(code='BONOUA', libelle='Zone de Bonoua')
        cls.centre_camion = CentreCout.objects.create(code='VH0001', libelle='Camion de collecte VH0001', type='INDIRECT',
                                                      unite_oeuvre='km')
        cls.centre_chariot = CentreCout.objects.create(code='CHAR-02', libelle='Chariot élévateur CHAR-02', type='INDIRECT')
        cls.gasoil = Article.objects.get(code='GASOIL')
        mouvement(date(2026, 2, 1), cls.gasoil, cls.magasin, 5000, 3250000, 'STOCK-INIT', 'Stock initial')
        cls.ibrahim = Tiers.objects.create(type='SALARIE', nom='Ibrahim Sanogo')
        cls.kone = Tiers.objects.create(type='SALARIE', nom='Seydou Koné')
        cls.petro = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Petro Ivoire')
        horloge = mock.patch.object(ms, 'maintenant', return_value=heure(2026, 3, 2, 8, 0))
        horloge.start()
        cls.camion = Vehicule.objects.create(
            immatriculation='4521 JK 01', type='CAMION', categorie='COLLECTE', marque='Renault', modele='Kerax 380', capacite=19,
            reservoir=300, consommation_reference=32, usine=cls.u1, centre_cout=cls.centre_camion, zone=cls.aboisso,
            criticite='CRITIQUE', conducteur=cls.ibrahim, carburant=cls.gasoil, numero_chassis='VF622GVA000112233')
        cls.chariot = Vehicule.objects.create(
            immatriculation='CHAR-02', type='CHARIOT', categorie='MANUTENTION', compteur='HEURES', marque='Toyota', modele='8FD30',
            capacite=3, reservoir=60, consommation_reference=4, usine=cls.u1, centre_cout=cls.centre_chariot, carburant=cls.gasoil)
        horloge.stop()
        Releve.objects.create(compteur=cls.camion.compteur_principal(), date=date(2026, 2, 1), valeur=84000)
        Releve.objects.create(compteur=cls.chariot.compteur_principal(), date=date(2026, 2, 1), valeur=1200)
        types = TypeMaintenance.objects.in_bulk(field_name='code')
        cls.conditionnelle, cls.corrective = types['CONDITIONNELLE'], types['CORRECTIVE']
        cls.ali = Technicien.objects.create(nom='Ali Konaté', utilisateur=cls.tech, taux_horaire=3000)

    def setUp(self):
        horloge = mock.patch.object(ms, 'maintenant', return_value=heure(2026, 3, 2, 8, 0))
        self.horloge = horloge.start()
        self.addCleanup(horloge.stop)

    def a(self, *instant):
        self.horloge.return_value = heure(*instant)

    def plein(self, vehicule=None, valider=True, **champs):
        vehicule = vehicule or self.camion
        plein = Plein.objects.create(**{'vehicule': vehicule, 'date': date(2026, 2, 15), 'compteur': 84600, 'quantite': 200,
                                        'source': 'CUVE', **champs})
        if valider:
            ps.valider_plein(plein, self.parc)
        return plein

    def carte(self, jour, compteur, quantite, complet=True, prix=715, vehicule=None):
        return self.plein(vehicule, date=jour, compteur=compteur, quantite=quantite, source='CARTE', fournisseur=self.petro,
                          prix_unitaire=prix, complet=complet, carte='PI-0042')

    def document(self, code, debut=None, echeance=None, vehicule=None, montant=0, **champs):
        return DocumentVehicule.objects.create(vehicule=vehicule or self.camion, type=TypeDocument.objects.get(code=code),
                                               date_debut=debut, date_echeance=echeance, montant=montant, **champs)


class Flotte(Base):
    """§ 11.1 — la fiche véhicule, son équipement de maintenance et son compteur."""

    def test_la_fiche_vehicule_porte_son_equipement_et_son_compteur(self):
        e = self.camion.equipement
        self.assertEqual((e.code, e.niveau, e.designation, e.usine, e.centre_cout, e.criticite, e.marque, e.modele, e.numero_serie,
                          e.capacite), ('4521 JK 01', 'VEHICULE', 'Camion Renault Kerax 380', self.u1, self.centre_camion, 'CRITIQUE',
                                        'Renault', 'Kerax 380', 'VF622GVA000112233', '19 t'))
        self.assertEqual((str(self.camion), self.camion.unite(), self.chariot.unite(), self.chariot.compteur_principal().type),
                         ('4521 JK 01 — Camion Renault Kerax 380', 'km', 'h', 'HEURES'))
        self.assertEqual((self.camion.releve(), self.chariot.releve()), (84000, 1200))
        self.assertEqual(self.camion.releve_affiche(), '84 000 km')
        self.camion.full_clean()                                          # son propre équipement ne lui fait pas concurrence
        self.camion.centre_cout, self.camion.actif = self.centre_chariot, False
        self.camion.save()
        e.refresh_from_db()
        self.assertEqual((e.centre_cout, e.actif, Equipement.objects.filter(niveau='VEHICULE').count()), (self.centre_chariot, False, 2))

    def test_l_immatriculation_s_enregistre_en_majuscules_meme_hors_formulaire(self):
        voiture = Vehicule.objects.create(immatriculation=' 7788 hf 01 ', type='VL', categorie='LIAISON', usine=self.u1,
                                          centre_cout=self.centre_chariot)
        voiture.refresh_from_db()
        self.assertEqual((voiture.immatriculation, voiture.equipement.code), ('7788 HF 01', '7788 HF 01'))
        self.assertEqual(voiture.releve_affiche(), '—')                  # pas encore relevé

    def test_une_fiche_incomplete_ou_incoherente_est_ecartee(self):
        Equipement.objects.create(code='GE-01', designation='Groupe électrogène', niveau='MACHINE', usine=self.u1,
                                  centre_cout=self.centre_chariot)
        for champs, cle, message in ((dict(immatriculation='4521 jk 01'), 'immatriculation', 'Un véhicule porte déjà cette immatriculation.'),
                                     (dict(immatriculation='GE-01'), 'immatriculation', 'parc industriel'),
                                     (dict(capacite=0), 'capacite', 'La capacité est positive.'),
                                     (dict(reservoir=-1), 'reservoir', 'Le réservoir est positif.'),
                                     (dict(consommation_reference=0), 'consommation_reference', 'La consommation de référence est positive.')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                Vehicule(**{'immatriculation': '7788 HF 01', 'type': 'VL', 'categorie': 'LIAISON', 'usine': self.u1,
                            'centre_cout': self.centre_chariot, **champs}).full_clean()
            self.assertIn(message, ' '.join(erreur.exception.message_dict[cle]))
        Vehicule(immatriculation='7788 HF 01', type='4X4', categorie='LIAISON', usine=self.u1, centre_cout=self.centre_chariot).full_clean()

    def test_le_titulaire_change_et_l_historique_le_garde(self):
        self.assertEqual([(t.conducteur, t.debut, t.fin) for t in self.camion.titularites.all()], [(self.ibrahim, date(2026, 3, 2), None)])
        self.a(2026, 3, 9, 8, 0)
        self.camion.conducteur = self.kone
        self.camion.save()
        self.camion.save()                                                # sans changement : rien de nouveau
        self.assertEqual([(t.conducteur, t.debut, t.fin) for t in self.camion.titularites.order_by('debut')],
                         [(self.ibrahim, date(2026, 3, 2), date(2026, 3, 8)), (self.kone, date(2026, 3, 9), None)])
        self.a(2026, 3, 16, 8, 0)
        self.camion.conducteur = None
        self.camion.save()
        self.assertEqual([(t.conducteur, t.debut, t.fin) for t in self.camion.titularites.order_by('debut')],
                         [(self.ibrahim, date(2026, 3, 2), date(2026, 3, 8)), (self.kone, date(2026, 3, 9), date(2026, 3, 15))])

    def test_enregistrer_une_fiche_sans_changer_de_conducteur_garde_son_titulaire(self):
        self.chariot.conducteur = self.kone
        self.chariot.save()
        self.a(2026, 3, 9, 8, 0)
        self.chariot.save()
        self.assertEqual([(t.conducteur, t.debut, t.fin) for t in self.chariot.titularites.all()], [(self.kone, date(2026, 3, 2), None)])

    def test_un_vehicule_n_a_pas_de_parent_et_le_parc_ne_releve_que_ses_vehicules(self):
        ligne = Equipement.objects.create(code='L1', designation='Ligne 1', niveau='LIGNE', usine=self.u1, centre_cout=self.centre_chariot)
        equipement = self.camion.equipement
        equipement.parent = ligne
        with self.assertRaises(ValidationError) as erreur:
            equipement.full_clean()
        self.assertIn('parent', erreur.exception.message_dict)
        machine = Equipement.objects.create(code='SECH-01', designation='Séchoir', niveau='MACHINE', parent=ligne, usine=self.u1)
        with self.assertRaisesMessage(ErreurMetier, 'équipe de maintenance'):
            ms.enregistrer_releve(Compteur.objects.create(equipement=machine, type='HEURES'), date(2026, 3, 1), 100, self.parc)

    def test_le_releve_du_compteur_se_saisit_depuis_la_fiche(self):
        self.assertEqual(ps.relever(self.camion, self.parc, {'date': '2026-03-01', 'valeur': '85 120'}),
                         'Relevé enregistré : 85 120 km au 01/03/2026.')
        self.assertEqual(self.camion.releve(), 85120)
        with self.assertRaisesMessage(ErreurMetier, 'inférieur'):
            ps.relever(self.camion, self.parc, {'date': '2026-03-02', 'valeur': '85000'})
        with self.assertRaisesMessage(ErreurMetier, 'parc'):
            ps.relever(self.camion, self.prod, {'date': '2026-03-02', 'valeur': '85200'})


class Documents(Base):
    """§ 11.4 — documents réglementaires, échéances, alertes et conformité."""

    def test_la_conformite_suit_les_documents_obligatoires_en_vigueur(self):
        self.assertEqual(self.camion.non_conformites(), ['Assurance : à fournir', 'Carte grise : à fournir', 'Vignette : à fournir',
                                                         'Visite technique : à fournir'])
        self.assertEqual(self.chariot.non_conformites(), ['Assurance : à fournir', 'Vérification périodique des engins de levage : à fournir'])
        self.document('CARTE_GRISE', numero='CG-4521')
        self.document('ASSURANCE', date(2026, 1, 1), date(2026, 12, 31))
        visite = self.document('VISITE_TECHNIQUE', date(2025, 9, 1), date(2026, 3, 15))
        self.document('VIGNETTE', date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual((self.camion.non_conformites(), self.camion.conforme(), self.camion.etat()),
                         (['Vignette : échéance du 31/12/2025 dépassée'], False, 'Non conforme'))
        self.assertEqual([(d.type.code, d.statut()) for d in self.camion.documents_en_vigueur()],
                         [('ASSURANCE', 'Valide'), ('CARTE_GRISE', 'Sans échéance'), ('VIGNETTE', 'Échu'), ('VISITE_TECHNIQUE', 'À renouveler')])
        self.document('VIGNETTE', date(2026, 1, 1), date(2026, 12, 31))                  # renouvelée
        self.assertEqual((self.camion.conforme(), self.camion.etat()), (True, 'Disponible'))
        self.assertEqual(self.camion.non_conformites(date(2026, 3, 15)), [])                # valable jusqu'au soir de l'échéance
        self.assertEqual(self.camion.non_conformites(date(2026, 3, 16)), ['Visite technique : échéance du 15/03/2026 dépassée'])
        self.assertEqual(visite.statut(date(2026, 2, 13)), 'Valide')                   # au-delà du délai d'alerte de 30 jours
        self.assertEqual(visite.statut(date(2026, 2, 14)), 'À renouveler')
        self.assertEqual(visite.statut(date(2026, 3, 15)), 'À renouveler')             # échu le lendemain

    def test_un_document_non_obligatoire_ne_bloque_pas(self):
        for code in ('CARTE_GRISE', 'ASSURANCE', 'VISITE_TECHNIQUE', 'VIGNETTE'):
            self.document(code, date(2026, 1, 1), date(2026, 12, 31) if code != 'CARTE_GRISE' else None)
        self.document('CARTE_TRANSPORT', date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual(self.camion.non_conformites(), [])
        TypeDocument.objects.filter(code='CARTE_TRANSPORT').update(obligatoire=True)
        self.assertEqual(self.camion.non_conformites(), ['Autorisation de transport : échéance du 31/12/2025 dépassée'])
        TypeDocument.objects.filter(code='CARTE_TRANSPORT').update(actif=False)
        self.assertEqual(self.camion.non_conformites(), [])

    def test_un_document_incoherent_est_ecarte(self):
        assurance = TypeDocument.objects.get(code='ASSURANCE')
        for champs, cle in ((dict(date_echeance=None), 'date_echeance'), (dict(date_echeance=date(2025, 12, 31)), 'date_echeance'),
                            (dict(montant=-1), 'montant'), (dict(date_debut=None, montant=45000), 'date_debut')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                DocumentVehicule(**{'vehicule': self.camion, 'type': assurance, 'date_debut': date(2026, 1, 1),
                                    'date_echeance': date(2026, 12, 31), **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)
        DocumentVehicule(vehicule=self.camion, type=TypeDocument.objects.get(code='CARTE_GRISE')).full_clean()
        DocumentVehicule(vehicule=self.camion, type=assurance, date_debut=date(2026, 1, 1), date_echeance=date(2026, 1, 1)).full_clean()

    def test_le_cout_d_un_document_se_repartit_sur_sa_validite(self):
        assurance = self.document('ASSURANCE', date(2026, 1, 1), date(2026, 12, 31), montant=365000)
        self.assertEqual([assurance.cout_sur(*p) for p in ((date(2026, 2, 1), date(2026, 2, 28)), (date(2025, 1, 1), date(2025, 12, 31)))],
                         [28000, 0])
        # Une carte grise n'a pas d'échéance : ses frais relèvent de l'acquisition du véhicule, pas du coût de la période.
        annee = (date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual([self.document('CARTE_GRISE', *dates, montant=25000).cout_sur(*annee) for dates in ((), (date(2026, 1, 10),))],
                         [0, 0])
        ancienne = self.document('CARTE_GRISE', date(2020, 1, 1), date(2021, 1, 1))   # une fin saisie sur un document sans échéance
        self.assertEqual(ancienne.statut(), 'Sans échéance')

    def test_l_echeancier_et_les_alertes(self):
        self.document('ASSURANCE', date(2026, 1, 1), date(2026, 12, 31))
        self.document('VISITE_TECHNIQUE', date(2025, 9, 1), date(2026, 3, 15))
        self.document('VIGNETTE', date(2025, 1, 1), date(2025, 12, 31))
        self.document('ASSURANCE', date(2025, 4, 1), date(2026, 3, 31), vehicule=self.chariot)
        Vehicule.objects.create(immatriculation='0100 AA 01', type='VL', categorie='LIAISON', usine=self.u1, centre_cout=self.centre_chariot,
                                actif=False)                                        # vendu : hors parc, sans documents
        lignes = ind.echeancier()
        self.assertEqual([(l['vehicule'].immatriculation, l['type'].code, l['echeance'], l['statut']) for l in lignes], [
            ('4521 JK 01', 'CARTE_GRISE', None, 'Manquant'), ('CHAR-02', 'VGP', None, 'Manquant'),
            ('4521 JK 01', 'VIGNETTE', date(2025, 12, 31), 'Échu'), ('4521 JK 01', 'VISITE_TECHNIQUE', date(2026, 3, 15), 'À renouveler'),
            ('CHAR-02', 'ASSURANCE', date(2026, 3, 31), 'À renouveler'), ('4521 JK 01', 'ASSURANCE', date(2026, 12, 31), 'Valide')])
        self.assertEqual([l['statut'] for l in ind.echeancier(date(2026, 4, 1)) if l['echeance']], ['Échu', 'Échu', 'Échu', 'Valide'])
        self.assertEqual({l: n for l, n, _ in ind.taches(self.parc)}, {
            'Documents réglementaires à renouveler': 2, 'Véhicules non conformes (document échu ou manquant)': 2,
            'Pleins à valider': 0, 'Consommations en dérive (30 derniers jours)': 0, 'Relevés de carburant à rapprocher ou facturer': 0,
            'Affectations à démarrer (départ prévu passé)': 0, 'Missions en retard de retour': 0, 'Ordres de mission à générer': 0,
            'Tournées confiées à commander': 0, 'OT confiés à un garage à planifier': 0, 'OT confiés à un garage à clôturer (réception)': 0})
        self.assertEqual(ind.taches(self.prod), [])


class Entretien(Base):
    """§ 11.2, RG-11.1 — les plans d'entretien de la flotte se déclenchent à l'approche du seuil de kilométrage."""

    def plan(self, **champs):
        return PlanPreventif.objects.create(**{
            'equipement': self.camion.equipement, 'libelle': 'Vidange moteur et filtres', 'type': self.conditionnelle,
            'compteur': self.camion.compteur_principal(), 'intervalle': 10000, 'prochain_seuil': 90000, 'avance': 1000,
            'duree_estimee': 3, **champs})

    def test_le_plan_kilometrique_genere_l_ot_a_l_approche_du_seuil(self):
        plan = self.plan()
        self.assertEqual((plan.frequence(), plan.echeance()), ('Toutes les 10 000 km', '90 000 km'))
        self.assertEqual(ms.enregistrer_releve(self.camion.compteur_principal(), date(2026, 3, 1), 88990, self.parc), [])
        self.assertEqual(ms.plans_echus(), [])
        ot, = ms.enregistrer_releve(self.camion.compteur_principal(), date(2026, 3, 2), 89000, self.parc)
        self.assertEqual((ot.plan, ot.equipement, ot.statut, ot.priorite), (plan, self.camion.equipement, 'A_PLANIFIER', 'HAUTE'))
        self.assertEqual(ms.plans_echus(), [])                            # un seul OT ouvert par plan
        ot.technicien, ot.date_prevue = self.ali, date(2026, 3, 3)
        ot.save()
        ms.planifier(ot, self.resp)
        self.a(2026, 3, 3, 8, 0)
        ms.demarrer(ot, self.tech)
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 3, 3), heures=2)
        self.a(2026, 3, 3, 11, 0)
        ms.terminer(ot, self.tech)
        ms.cloturer(ot, self.resp, {'releve': '89 120'})
        plan.refresh_from_db()
        self.assertEqual((plan.prochain_seuil, self.camion.releve()), (99120, 89120))

    def test_un_plan_cree_dans_la_fenetre_d_anticipation_est_a_generer(self):
        ms.enregistrer_releve(self.camion.compteur_principal(), date(2026, 3, 1), 89500, self.parc)
        plan = self.plan()                                                # seuil 90 000 km, anticipé de 1 000 km
        self.assertEqual(ms.plans_echus(), [plan])

    def test_l_anticipation_se_compte_dans_l_unite_du_plan_et_reste_sous_l_intervalle(self):
        self.plan(avance=0)
        self.assertEqual(ms.enregistrer_releve(self.camion.compteur_principal(), date(2026, 3, 1), 89999, self.parc), [])
        for champs, cle in ((dict(avance=-1), 'avance'), (dict(avance=10000), 'avance')):
            with self.subTest(champs=champs), self.assertRaises(ValidationError) as erreur:
                PlanPreventif(**{'equipement': self.camion.equipement, 'libelle': 'Pneumatiques', 'type': self.conditionnelle,
                                 'compteur': self.camion.compteur_principal(), 'intervalle': 10000, 'prochain_seuil': 100000,
                                 'duree_estimee': 2, **champs}).full_clean()
            self.assertIn(cle, erreur.exception.message_dict)

    def test_un_vehicule_en_reparation_est_immobilise(self):
        for code in ('CARTE_GRISE', 'ASSURANCE', 'VISITE_TECHNIQUE', 'VIGNETTE'):
            self.document(code, date(2026, 1, 1), date(2026, 12, 31) if code != 'CARTE_GRISE' else None)
        self.assertEqual(self.camion.etat(), 'Disponible')
        di = ms.DemandeIntervention.objects.create(equipement=self.camion.equipement, symptome='Fuite d\'huile au pont arrière',
                                                   arret=True, emetteur=self.parc, date=heure(2026, 3, 2, 7, 0))
        self.assertEqual(self.camion.etat(), 'Immobilisé')
        ms.rejeter(di, self.resp, {'motif': 'Simple suintement : à surveiller'})
        self.assertEqual(self.camion.etat(), 'Disponible')
        self.camion.actif = False
        self.assertEqual(self.camion.etat(), 'Hors parc')


class Carburant(Base):
    """§ 11.3 — pleins, consommation aux 100 km ou à l'heure, dérives."""

    def test_un_plein_a_la_cuve_sort_le_gasoil_du_magasin_sur_le_vehicule(self):
        plein = self.plein(zone=self.bonoua)
        bon = plein.sortie
        self.assertEqual((plein.numero, plein.statut, plein.montant, plein.prix_unitaire), ('PLN-2026-00001', 'VALIDE', 130000, 650))
        self.assertEqual((bon.statut, bon.entrepot, bon.centre_cout, bon.zone, bon.vehicule, [(l.article, l.quantite) for l in bon.lignes.all()]),
                         ('VALIDE', self.magasin, self.centre_camion, self.bonoua, self.camion, [(self.gasoil, 200)]))
        self.assertEqual(stock(article=self.gasoil, entrepot=self.magasin)[0], 4800)
        conso = EcritureAnalytique.objects.filter(piece=bon.numero, centre_cout=self.centre_camion).get()
        self.assertEqual((conso.montant, conso.zone, conso.quantite), (130000, self.bonoua, 200))
        self.assertEqual(self.camion.releve(), 84600)                     # le compteur relevé au plein
        with self.assertRaisesMessage(ErreurMetier, 'déjà validé'):
            ps.valider_plein(plein, self.parc)

    def test_un_plein_en_station_se_paie_au_prix_saisi(self):
        plein = self.carte(date(2026, 2, 15), 84600, D('150.5'))
        self.assertEqual((plein.montant, plein.sortie, plein.zone), (107608, None, self.aboisso))   # la zone habituelle du camion
        self.assertEqual(stock(article=self.gasoil, entrepot=self.magasin)[0], 5000)

    def test_la_consommation_se_mesure_entre_deux_pleins_complets(self):
        premier = self.carte(date(2026, 2, 1), 84000, 150)
        cuve = self.plein()                                               # 84 600 km, 200 L
        partiel = self.carte(date(2026, 2, 20), 84800, 50, complet=False)
        dernier = self.carte(date(2026, 3, 1), 85100, 150)
        self.assertEqual([ind.consommation(p) for p in (premier, cuve, partiel, dernier)], [None, D('33.3'), None, D('40.0')])
        self.assertEqual([ind.derive(p) for p in (premier, cuve, partiel, dernier)], [False, False, False, True])   # 32 × 1,15 = 36,8
        suivi, = [l for l in ind.suivi_carburant(date(2026, 2, 1), date(2026, 3, 31)) if l['vehicule'] == self.camion]
        self.assertEqual((suivi['litres'], suivi['montant'], suivi['distance'], suivi['moyenne'], suivi['derives']),
                         (550, 107250 + 130000 + 35750 + 107250, 1100, D('36.4'), [dernier]))
        self.assertIn('dérive', ps.valider_plein(Plein.objects.create(vehicule=self.camion, date=date(2026, 3, 2), compteur=85300,
                                                                      quantite=90, source='CUVE'), self.parc))
        derives = lambda: dict((l, n) for l, n, _ in ind.taches(self.parc))['Consommations en dérive (30 derniers jours)']  # noqa: E731
        self.assertEqual(derives(), 2)
        self.a(2026, 4, 1, 8, 0)
        self.assertEqual(derives(), 1)                                    # celle du 1er mars a plus de trente jours

    def test_le_suivi_ne_retient_que_les_pleins_valides_de_la_periode_et_la_flotte_en_service(self):
        self.carte(date(2026, 2, 1), 84000, 150)
        self.plein(date=date(2026, 2, 10), compteur=84300, quantite=100, valider=False)      # saisi, pas encore validé
        dernier = self.plein(date=date(2026, 2, 15), compteur=84500, quantite=184)           # 36,8 L/100 km : la limite tolérée
        self.assertEqual((ind.consommation(dernier), ind.derive(dernier)), (D('36.8'), False))
        Vehicule.objects.filter(pk=self.chariot.pk).update(actif=False)
        suivi = ind.suivi_carburant(date(2026, 2, 2), date(2026, 2, 28))
        self.assertEqual([(l['vehicule'], l['pleins'], l['litres']) for l in suivi], [(self.camion, 1, 184)])

    def test_un_engin_consomme_a_l_heure(self):
        self.plein(self.chariot, date=date(2026, 2, 1), compteur=1200, quantite=40)
        second = self.plein(self.chariot, date=date(2026, 2, 20), compteur=1210, quantite=42)
        self.assertEqual((ind.consommation(second), ind.derive(second)), (D('4.2'), False))

    def test_un_plein_incoherent_est_refuse(self):
        self.carte(date(2026, 2, 15), 84600, 100)
        for champs, message in ((dict(compteur=84500), 'inférieur'), (dict(date=date(2026, 3, 3)), 'Un plein ne se date pas dans le futur.'),
                                (dict(quantite=320), 'réservoir'), (dict(source='CARTE', fournisseur=self.petro), 'prix'),
                                (dict(source='CARTE', prix_unitaire=700), 'station'), (dict(quantite=0), 'quantité'),
                                (dict(quantite=6000, compteur=86000), 'réservoir')):
            with self.subTest(champs=champs), self.assertRaisesMessage(ErreurMetier, message):
                self.plein(**{'date': date(2026, 2, 20), 'compteur': 84800, 'quantite': 100, **champs})
        self.chariot.reservoir = None
        self.chariot.save()
        with self.assertRaisesMessage(ErreurMetier, 'Stock insuffisant'):
            self.plein(self.chariot, date=date(2026, 2, 20), compteur=1300, quantite=6000)
        self.assertFalse(SortieStock.objects.filter(vehicule=self.chariot).exists())
        Vehicule.objects.filter(pk=self.camion.pk).update(actif=False)
        with self.assertRaisesMessage(ErreurMetier, 'hors parc'):
            self.plein(Vehicule.objects.get(pk=self.camion.pk), date=date(2026, 2, 21), compteur=84900, quantite=50)
        with self.assertRaisesMessage(ErreurMetier, 'parc automobile'):
            ps.valider_plein(Plein.objects.create(vehicule=self.chariot, date=date(2026, 2, 21), compteur=1300, quantite=10,
                                                  source='CUVE'), self.prod)

    def test_le_reservoir_entier_et_le_gasoil_par_defaut(self):
        self.camion.carburant = None
        self.camion.save()
        plein = self.plein(quantite=300)                                  # tout le réservoir
        self.assertEqual([(l.article, l.quantite) for l in plein.sortie.lignes.all()], [(self.gasoil, 300)])

    def test_la_consommation_ne_melange_pas_les_vehicules(self):
        second = Vehicule.objects.create(immatriculation='5120 KL 01', type='CAMION', categorie='COLLECTE', usine=self.u1,
                                         centre_cout=self.centre_camion, carburant=self.gasoil)
        Releve.objects.create(compteur=second.compteur_principal(), date=date(2026, 2, 1), valeur=84100)
        self.carte(date(2026, 2, 1), 84000, 150)
        self.plein(second, date=date(2026, 2, 5), compteur=84200, quantite=100)     # un autre camion, au même kilométrage
        self.assertEqual(ind.consommation(self.plein()), D('33.3'))

    def test_le_plein_qui_franchit_le_seuil_d_entretien_l_annonce(self):
        PlanPreventif.objects.create(equipement=self.camion.equipement, libelle='Vidange', type=self.conditionnelle,
                                     compteur=self.camion.compteur_principal(), intervalle=10000, prochain_seuil=85000, avance=500,
                                     duree_estimee=2)
        message = ps.valider_plein(Plein.objects.create(vehicule=self.camion, date=date(2026, 3, 1), compteur=84600, quantite=120,
                                                        source='CUVE'), self.parc)
        ot = OrdreTravail.objects.get(equipement=self.camion.equipement)
        self.assertIn(f'entretien : {ot.numero}', message)


class Releves(Base):
    """§ 11.3 — le relevé de la compagnie pétrolière se rapproche des pleins à la carte, puis se facture."""

    CSV = ('date;immatriculation;carte;litres;montant\n'
           '01/02/2026;4521 JK 01;PI-0042;150;107 250\n'
           '21/02/2026;4521JK01;PI-0042;50,4;36 036\n'
           '25/02/2026;4521 JK 01;PI-0042;80;57 200\n')

    def releve(self):
        releve = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-2026-02', date=date(2026, 3, 1))
        self.assertEqual(ps.importer_releve(releve, io.StringIO(self.CSV), self.parc), '3 ligne(s) importée(s).')
        return releve

    def test_le_releve_importe_se_rapproche_des_pleins_a_la_carte(self):
        premier = self.carte(date(2026, 2, 1), 84000, 150)
        partiel = self.carte(date(2026, 2, 20), 84800, 50, complet=False, prix=720)
        self.plein()                                                      # à la cuve : pas sur le relevé
        releve = self.releve()
        self.assertEqual(ps.rapprocher(releve, self.parc), '2 ligne(s) rapprochée(s) ; 1 à justifier.')
        self.assertEqual([(l.plein, l.ecart()) for l in releve.lignes.order_by('date')], [(premier, 0), (partiel, 36), (None, None)])
        self.assertEqual(releve.statut, 'A_RAPPROCHER')
        with self.assertRaisesMessage(ErreurMetier, '25/02/2026'):
            ps.facturer(releve, self.compta)                              # une ligne sans plein
        oublie = self.carte(date(2026, 2, 25), 85000, 80)                 # le plein oublié est saisi
        self.assertEqual(ps.rapprocher(releve, self.parc), '3 ligne(s) rapprochée(s) ; 0 à justifier.')
        releve.refresh_from_db()
        self.assertEqual((releve.statut, LigneReleve.objects.get(releve=releve, date=date(2026, 2, 25)).plein), ('RAPPROCHE', oublie))

    def test_chaque_ligne_retrouve_son_plein_et_un_seul(self):
        total = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Total Énergies')
        bon = self.carte(date(2026, 2, 10), 84300, 102)                   # 2 % d'écart sur les litres : le même plein
        self.carte(date(2026, 2, 12), 84500, D('102.5'))                  # 2,5 % : un autre plein
        self.carte(date(2026, 2, 14), 1210, 60, vehicule=self.chariot)    # un autre véhicule
        self.plein(date=date(2026, 2, 16), compteur=84700, quantite=70, source='CARTE', fournisseur=total, prix_unitaire=715)
        self.plein(date=date(2026, 2, 18), compteur=84800, quantite=80, source='CARTE', fournisseur=self.petro, prix_unitaire=715,
                   valider=False)                                         # pas encore validé
        self.carte(date(2026, 2, 20), 84900, 90)                          # deux jours avant la ligne
        double = self.carte(date(2026, 2, 24), 85100, 75)                 # facturé deux fois par la compagnie
        releve = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-2026-02', date=date(2026, 3, 1))
        ps.importer_releve(releve, io.StringIO('date;immatriculation;carte;litres;montant\n' + '\n'.join(
            f'{j}/02/2026;4521 JK 01;PI-0042;{l};{l * 715}' for j, l in
            ((10, 100), (12, 100), (14, 60), (16, 70), (18, 80), (22, 90), (24, 75), (24, 75)))), self.parc)
        self.assertEqual(ps.rapprocher(releve, self.parc), '2 ligne(s) rapprochée(s) ; 6 à justifier.')
        self.assertEqual([l.plein for l in releve.lignes.all()], [bon, None, None, None, None, None, double, None])
        self.carte(date(2026, 2, 11), 84400, 101)                         # un plein voisin saisi depuis : la ligne garde le sien
        ps.rapprocher(releve, self.parc)
        self.assertEqual(releve.lignes.first().plein, bon)

    def test_le_plein_paye_en_especes_ne_se_rapproche_pas_et_la_quantite_departage(self):
        self.plein(date=date(2026, 2, 10), compteur=84300, quantite=100, source='ESPECES', fournisseur=self.petro, prix_unitaire=715)
        matin = self.carte(date(2026, 2, 12), 84500, 100)
        soir = self.carte(date(2026, 2, 12), 84700, 101)
        releve = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-2026-02', date=date(2026, 3, 1))
        ps.importer_releve(releve, io.StringIO('date;immatriculation;carte;litres;montant\n'
                                               '10/02/2026;4521 JK 01;PI-0042;100;71500\n12/02/2026;4521 JK 01;PI-0042;101;72215\n'), self.parc)
        ps.rapprocher(releve, self.parc)
        self.assertEqual([l.plein for l in releve.lignes.all()], [None, soir])
        self.assertIsNone(getattr(matin, 'ligne_releve', None))

    def test_un_releve_se_traite_dans_l_ordre(self):
        vide = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-VIDE', date=date(2026, 3, 1))
        for etape, user in ((ps.rapprocher, self.parc), (ps.facturer, self.compta)):
            with self.subTest(etape=etape.__name__), self.assertRaisesMessage(ErreurMetier, 'aucune ligne'):
                etape(vide, user)
        self.carte(date(2026, 2, 1), 84000, 150)
        self.carte(date(2026, 2, 21), 84800, D('50.4'), complet=False)
        self.carte(date(2026, 2, 25), 85000, 80)
        releve = self.releve()
        ps.rapprocher(releve, self.parc)
        with self.assertRaisesMessage(ErreurMetier, 'déjà rapproché'):
            ps.importer_releve(releve, io.StringIO(self.CSV), self.parc)
        ps.facturer(releve, self.compta)
        with self.assertRaisesMessage(ErreurMetier, 'déjà facturé'):
            ps.rapprocher(releve, self.parc)

    def test_la_reference_de_la_facture_est_unique_chez_le_fournisseur(self):
        from compta.models import FactureFournisseur
        total = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Total Énergies')
        FactureFournisseur.objects.create(fournisseur=total, reference='PI-2026-02', date=date(2026, 3, 1))      # autre fournisseur
        FactureFournisseur.objects.create(fournisseur=self.petro, reference='PI-2026-01', date=date(2026, 2, 1))  # autre numéro
        self.carte(date(2026, 2, 1), 84000, 150)
        self.carte(date(2026, 2, 21), 84800, D('50.4'), complet=False)
        self.carte(date(2026, 2, 25), 85000, 80)
        releve = self.releve()
        ps.rapprocher(releve, self.parc)
        self.assertIn('FF-', ps.facturer(releve, self.compta))
        self.carte(date(2026, 2, 27), 85300, 60)
        doublon = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-2026-02', date=date(2026, 3, 2))
        ps.importer_releve(doublon, io.StringIO('date;immatriculation;carte;litres;montant\n27/02/2026;4521 JK 01;PI-0042;60;42900\n'),
                           self.parc)
        ps.rapprocher(doublon, self.parc)
        with self.assertRaisesMessage(ErreurMetier, 'existe déjà'):
            ps.facturer(doublon, self.compta)

    def test_le_releve_rapproche_devient_la_facture_du_fournisseur(self):
        self.carte(date(2026, 2, 1), 84000, 150)
        self.carte(date(2026, 2, 20), 84800, 50, complet=False)
        self.carte(date(2026, 2, 25), 85000, 80, vehicule=None)
        releve = self.releve()
        ps.rapprocher(releve, self.parc)
        with self.assertRaisesMessage(ErreurMetier, 'comptabilité'):
            ps.facturer(releve, self.parc)
        self.assertIn('FF-', ps.facturer(releve, self.compta))
        facture = releve.facture
        self.assertEqual((facture.fournisseur, facture.reference, facture.date, facture.taux_tva, releve.statut),
                         (self.petro, 'PI-2026-02', date(2026, 3, 1), 0, 'FACTURE'))
        self.assertEqual([(l.libelle, l.compte.numero, l.centre_cout, l.zone, l.montant()) for l in facture.lignes.all()],
                         [('Carburant 4521 JK 01 — 3 plein(s), 280,4 L', '6053', self.centre_camion, self.aboisso, 200486)])
        cs.valider_facture(facture, self.compta)
        facture.refresh_from_db()
        self.assertEqual(facture.statut, 'VALIDEE')
        charge = LigneEcriture.objects.filter(ecriture__piece=facture.numero, compte__numero='6053').get()
        self.assertEqual(charge.debit, 200486)
        analytique = EcritureAnalytique.objects.filter(piece=facture.numero).get()
        self.assertEqual((analytique.centre_cout, analytique.zone, analytique.montant), (self.centre_camion, self.aboisso, 200486))
        with self.assertRaisesMessage(ErreurMetier, 'facturé'):
            ps.facturer(releve, self.compta)

    def test_un_fichier_illisible_est_refuse_sans_rien_importer(self):
        releve = ReleveCarburant.objects.create(fournisseur=self.petro, reference='PI-2026-03', date=date(2026, 4, 1))
        for contenu, message in (('date;immatriculation;carte;litres;montant\n31/02/2026;4521 JK 01;;10;7000\n', 'ligne 2'),
                                 ('date;immatriculation;carte;litres;montant\n01/03/2026;4521 JK 01;;dix;7000\n', 'ligne 2'),
                                 ('date;vehicule\n01/03/2026;4521 JK 01\n', 'colonnes')):
            with self.subTest(contenu=contenu), self.assertRaisesMessage(ErreurMetier, message):
                ps.importer_releve(releve, io.StringIO(contenu), self.parc)
        self.assertEqual(releve.lignes.count(), 0)


class CoutDeRevient(Base):
    """§ 11.6 — février 2026 pour le camion : carburant, entretien, pneumatiques, amortissement, assurance et vignette."""

    def setUp(self):
        super().setUp()
        from immobilisations import services as ims
        from immobilisations.models import CategorieImmobilisation, Immobilisation
        immo = Immobilisation.objects.create(designation='Camion de collecte VH0001', categorie=CategorieImmobilisation.objects.get(code='TRANSPORT'),
                                             valeur=30000000, date_acquisition=date(2025, 1, 1), date_mise_en_service=date(2025, 1, 1),
                                             methode='LINEAIRE', duree=5, usine=self.u1)
        ims.mettre_en_service(immo, self.admin)
        self.camion.immobilisation = immo
        self.camion.save()
        self.carte(date(2026, 2, 1), 84000, 150)                         # 107 250
        self.plein()                                                      # 130 000 (cuve, le 15)
        self.carte(date(2026, 2, 20), 84800, 50, complet=False, prix=720)    # 36 000
        pieces = CategorieArticle.objects.get(code='PIECES')
        filtre = Article.objects.create(code='FILT-HUILE', designation='Filtre à huile', categorie='FG', famille=pieces, unite='u')
        pneu = Article.objects.create(code='PNEU-315', designation='Pneu 315/80 R22.5', categorie='FG', famille=pieces, unite='u')
        mouvement(date(2026, 2, 1), filtre, self.magasin, 10, 75000, 'STOCK-INIT', 'Stock initial')
        mouvement(date(2026, 2, 1), pneu, self.magasin, 6, 1080000, 'STOCK-INIT', 'Stock initial')
        ot = OrdreTravail.objects.create(equipement=self.camion.equipement, type=self.corrective, description='Vidange et filtres',
                                         technicien=self.ali, date_prevue=date(2026, 2, 16))
        PieceOT.objects.create(ordre=ot, article=filtre, quantite_prevue=2)
        ms.planifier(ot, self.resp)
        self.a(2026, 2, 16, 8, 0)
        ms.demarrer(ot, self.tech)
        ms.sortir_pieces(ot, self.tech)                                   # 15 000
        TempsPasse.objects.create(ordre=ot, technicien=self.ali, date=date(2026, 2, 16), heures=2)    # 6 000
        bon = SortieStock.objects.create(date=date(2026, 2, 18), entrepot=self.magasin, centre_cout=self.centre_camion, vehicule=self.camion)
        LigneSortie.objects.create(sortie=bon, article=pneu, quantite=2)  # 360 000
        acs.valider_sortie(bon, self.admin)
        self.document('ASSURANCE', date(2026, 1, 1), date(2026, 12, 31), montant=1460000)
        self.document('VIGNETTE', date(2026, 1, 1), date(2026, 12, 31), montant=73000)
        self.document('CARTE_GRISE')
        self.a(2026, 3, 2, 8, 0)

    def test_le_cout_de_revient_au_kilometre(self):
        Releve.objects.create(compteur=self.camion.compteur_principal(), date=date(2026, 4, 1), valeur=85900)   # après la période
        cout = ind.cout_de_revient(self.camion, date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual((cout['carburant'], cout['entretien'], cout['consommables'], cout['amortissement'], cout['assurance_taxes']),
                         (273250, 21000, 360000, 500000, 117600))
        self.assertEqual((cout['total'], cout['distance'], cout['unite'], cout['par_unite']), (1271850, 800, 'km', D('1589.81')))
        self.assertEqual(ind.distance(self.camion, date(2026, 1, 1), date(2026, 1, 31)), 0)     # avant le premier relevé
        mars = ind.cout_de_revient(self.camion, date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual((mars['carburant'], mars['entretien'], mars['consommables'], mars['distance'], mars['par_unite']),
                         (0, 0, 0, 0, None))

    def test_l_amortissement_est_celui_du_vehicule(self):
        from immobilisations import services as ims
        from immobilisations.models import CategorieImmobilisation, Immobilisation
        autre = Immobilisation.objects.create(designation='Camion VH0002', categorie=CategorieImmobilisation.objects.get(code='TRANSPORT'),
                                              valeur=24000000, date_acquisition=date(2025, 1, 1), date_mise_en_service=date(2025, 1, 1),
                                              methode='LINEAIRE', duree=5, usine=self.u1)
        ims.mettre_en_service(autre, self.admin)
        self.assertEqual(ind.cout_de_revient(self.camion, date(2026, 2, 1), date(2026, 2, 28))['amortissement'], 500000)

    def test_une_sortie_sur_ordre_de_travail_compte_une_fois_dans_l_entretien(self):
        bon = SortieStock.objects.create(date=date(2026, 2, 17), entrepot=self.magasin, centre_cout=self.centre_camion, vehicule=self.camion,
                                         ordre_travail=OrdreTravail.objects.get(equipement=self.camion.equipement))
        LigneSortie.objects.create(sortie=bon, article=Article.objects.get(code='FILT-HUILE'), quantite=1)    # 7 500
        acs.valider_sortie(bon, self.admin)
        cout = ind.cout_de_revient(self.camion, date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual((cout['entretien'], cout['consommables']), (28500, 360000))

    def test_le_cout_par_vehicule_et_par_categorie(self):
        self.plein(self.chariot, date=date(2026, 2, 10), compteur=1240, quantite=30)      # 19 500
        chargeuse = Vehicule.objects.create(immatriculation='CHARG-01', type='CHARGEUR', categorie='COLLECTE', compteur='HEURES',
                                            usine=self.u1, centre_cout=self.centre_chariot, carburant=self.gasoil)
        Releve.objects.create(compteur=chargeuse.compteur_principal(), date=date(2026, 2, 1), valeur=500)
        self.plein(chargeuse, date=date(2026, 2, 12), compteur=510, quantite=20)           # 13 000
        Vehicule.objects.create(immatriculation='0912 AB 01', type='VL', categorie='LIAISON', usine=self.u1, centre_cout=self.centre_chariot)
        Vehicule.objects.create(immatriculation='0100 AA 01', type='VL', categorie='LIAISON', usine=self.u1, centre_cout=self.centre_chariot,
                                actif=False)                                        # vendu, sans coût sur la période
        flotte = ind.couts_flotte(date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual([(l['vehicule'].immatriculation, l['total']) for l in flotte['vehicules']],
                         [('0912 AB 01', 0), ('4521 JK 01', 1271850), ('CHAR-02', 19500), ('CHARG-01', 13000)])
        # Les kilomètres et les heures-moteur ne s'additionnent pas : une ligne par unité dans la catégorie.
        self.assertEqual([(l['categorie'], l['unite'], l['vehicules'], l['total'], l['distance'], l['par_unite']) for l in flotte['categories']],
                         [('Collecte du fond de tasse', 'km', 1, 1271850, 800, D('1589.81')),
                          ('Collecte du fond de tasse', 'h', 1, 13000, 10, D('1300.00')), ('Liaison', 'km', 1, 0, 0, None),
                          ('Manutention usine', 'h', 1, 19500, 40, D('487.50'))])
        self.assertEqual(flotte['total'], 1304350)
