"""Tests du module 6 : collaborateurs, notes de frais, approbation, comptabilisation, remboursement."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.crud import cloisonner, fabrique, nombre
from compta import services as cs
from core.models import (Campagne, CentreCout, CentreGestion, CompteTresorerie, Ecriture, EcritureAnalytique, ErreurMetier,
                         Historique, LigneEcriture, MouvementTresorerie, Parametre, PieceJointe, PositionFiscale, Tiers,
                         ZoneCollecte, acces_rh, montant_affiche)
from frais import services as s
from frais.models import CategorieFrais, DepenseFrais, LigneRemboursement, NoteFrais, RemboursementFrais

J = date(2026, 3, 10)


class Collaborateurs(TestCase):
    """Le collaborateur est un tiers salarié : matricule, hiérarchie et confidentialité des données RH (§ 0.3)."""
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)

    def test_un_salarie_recoit_son_matricule_et_le_centre_de_gestion_rh(self):
        usine = CentreGestion.objects.get(code='US1')
        koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao', centre_gestion=usine)
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné')
        self.assertEqual((koffi.code, awa.code), ('MAT-0001', 'MAT-0002'))
        self.assertEqual((koffi.centre_gestion.code, awa.centre_gestion.code), ('RH', 'RH'))      # d'office, quel que soit le choix

    def test_le_responsable_hierarchique_est_un_autre_salarie(self):
        chef = Tiers.objects.create(type='SALARIE', nom='Chef de zone')
        koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao', responsable=chef,
                                     utilisateur=User.objects.create_user('koffi'))
        koffi.full_clean()
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage')
        for invalide in (Tiers(type='SALARIE', nom='x', responsable=fournisseur),          # pas un salarié
                         Tiers(type='FRAIS_GENERAUX', nom='x', responsable=chef),          # réservé aux salariés
                         Tiers(type='CLIENT', nom='x', utilisateur=User.objects.create_user('client'))):
            with self.assertRaises(ValidationError):
                invalide.full_clean()
        koffi.responsable = koffi                                        # pas son propre responsable
        with self.assertRaises(ValidationError):
            koffi.full_clean()

    def test_une_hierarchie_en_boucle_ne_tourne_pas_en_rond(self):
        from frais import services
        a = Tiers.objects.create(type='SALARIE', nom='A')
        b = Tiers.objects.create(type='SALARIE', nom='B', responsable=a)
        Tiers.objects.filter(pk=a.pk).update(responsable=b)             # saisie incohérente : A sous B, B sous A
        self.assertEqual(services.hierarchie(Tiers.objects.get(pk=a.pk)), [b])
        self.assertEqual(list(services.visibles(utilisateur('dg', 'Direction'))), [])        # la direction non plus

    def test_l_acces_aux_donnees_rh_est_un_droit_explicite(self):
        """Centre de gestion RH ou droit « Accès données RH » ; la vue transverse n'y suffit pas."""
        rh, transverse, habilite, autre = (User.objects.create_user(n) for n in ('rh', 'transverse', 'habilite', 'autre'))
        CentreGestion.objects.get(code='RH').utilisateurs.add(rh)
        transverse.user_permissions.add(Permission.objects.get(codename='vue_toutes_entites'))
        habilite.user_permissions.add(Permission.objects.get(codename='acces_donnees_rh'))
        admin = User.objects.create_superuser('root')
        self.assertEqual([acces_rh(u) for u in (rh, habilite, admin, transverse, autre)], [True, True, True, False, False])

    def test_les_salaries_ne_sont_pas_proposes_comme_tiers_des_autres_ecrans(self):
        from compta.models import Provision                             # son tiers n'est limité à aucun type
        Tiers.objects.create(type='SALARIE', nom='Koffi Yao')
        Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage')
        formulaire = cloisonner(fabrique(Provision, ['tiers'])(), User.objects.create_superuser('root'))
        noms = [t.nom for t in formulaire.fields['tiers'].queryset]
        self.assertIn('Garage', noms)
        self.assertNotIn('Koffi Yao', noms)


def solde(numero, **filtres):
    """Solde débiteur d'un compte général."""
    return sum(l.debit - l.credit for l in LigneEcriture.objects.filter(compte__numero=numero, **filtres))


def utilisateur(nom, *roles):
    u = User.objects.create_user(nom)
    u.groups.add(*Group.objects.filter(name__in=roles))
    return u


@override_settings(MEDIA_ROOT='/tmp/kode-test-media')
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', verbosity=0)
        cls.chef = Tiers.objects.create(type='SALARIE', nom='Chef de zone', utilisateur=User.objects.create_user('chef'))
        cls.koffi = Tiers.objects.create(type='SALARIE', nom='Koffi Yao', responsable=cls.chef, mode_reglement='MOBILE',
                                         numero_mobile='0707070707', utilisateur=User.objects.create_user('koffi'))
        # Catégories livrées : le carburant sans TVA récupérable (compte 6053), l'hébergement avec (compte 6384).
        cls.carburant, cls.hebergement = (CategorieFrais.objects.get(code=c) for c in ('CARBURANT', 'HEBERGEMENT'))

    def note(self, *depenses, **champs):
        """Note de Koffi ; à défaut de dépenses précisées, un plein de carburant de 30 000 F."""
        n = NoteFrais.objects.create(**{'collaborateur': self.koffi, 'date': J, 'objet': 'Tournée de collecte', **champs})
        for d in depenses or ({'categorie': self.carburant, 'montant': 30000},):
            DepenseFrais.objects.create(note=n, **{'date': J, 'libelle': 'Dépense', **d})
        return n

    def justifier(self, note):
        PieceJointe.objects.create(objet_type=note._meta.label, objet_id=note.pk, libelle='Reçu',
                                   fichier=SimpleUploadedFile('recu.pdf', b'x'))
        return note

    def soumise(self, *depenses, **champs):
        n = self.justifier(self.note(*depenses, **champs))
        s.soumettre(n, n.collaborateur.utilisateur)
        return n

    def approuvee(self, *depenses, **champs):
        n = self.soumise(*depenses, **champs)
        s.approuver(n, self.chef.utilisateur)
        return n

    def comptabilisee(self, *depenses, **champs):
        n = self.approuvee(*depenses, **champs)
        s.comptabiliser(n)
        n.refresh_from_db()
        return n


class Saisie(Base):
    """Écran 6.1 — la note regroupe les dépenses du collaborateur : catégorie, montant, justificatif, imputation (§ 6.2)."""

    def test_la_note_est_numerotee_dans_l_annee(self):
        self.assertEqual((self.note().numero, self.note().numero, self.note(date=date(2027, 1, 5)).numero),
                         ('NDF-2026-0001', 'NDF-2026-0002', 'NDF-2027-0001'))

    def test_la_tva_recuperable_depend_de_la_categorie(self):
        n = self.note({'categorie': self.hebergement, 'montant': 118000},                # 18 % en dedans : 18 000 F
                      {'categorie': self.carburant, 'montant': 30000},                   # non récupérable
                      {'categorie': self.hebergement, 'montant': 59000, 'tva': 5000})    # reprise telle que lue sur la facture
        self.assertEqual([(d.tva_deductible(), d.charge()) for d in n.depenses.all()],
                         [(18000, 100000), (0, 30000), (5000, 54000)])
        self.assertEqual((n.total(), n.tva(), n.charge()), (207000, 23000, 184000))

    def test_controles_d_une_depense(self):
        n = self.note()

        def depense(**champs):
            return DepenseFrais(note=n, **{'date': J, 'libelle': 'x', 'categorie': self.hebergement, 'montant': 118000, **champs})
        depense().full_clean()
        depense(tva=18000).full_clean()
        demain = timezone.localdate() + timedelta(days=1)
        for invalide in (depense(montant=0), depense(montant=-5000), depense(date=demain),
                         depense(tva=18001),                                    # plus que la TVA au taux en vigueur
                         depense(tva=-1),
                         depense(categorie=self.carburant, tva=1000)):          # TVA non récupérable sur le carburant
            with self.assertRaises(ValidationError):
                invalide.full_clean()

    def test_l_imputation_de_la_note_vaut_pour_ses_depenses_sauf_exception(self):
        collecte, admin = (CentreCout.objects.get(code=c) for c in ('COLLECTE', 'ADMIN'))
        sud = ZoneCollecte.objects.create(code='SUD', libelle='Zone Sud')
        n = self.note({'categorie': self.carburant, 'montant': 30000},
                      {'categorie': self.carburant, 'montant': 10000, 'centre_cout': admin},
                      centre_cout=collecte, zone=sud)
        tournee, siege = n.depenses.all()
        self.assertEqual((tournee.imputation(), siege.imputation()),
                         ({'centre_cout': collecte, 'zone': sud, 'campagne': None},
                          {'centre_cout': admin, 'zone': sud, 'campagne': None}))
        self.assertEqual((tournee.affectation(), siege.affectation(), self.note().depenses.get().affectation()),
                         ('COLLECTE · Zone Sud', 'ADMIN · Zone Sud', None))

    def test_la_note_appartient_a_un_salarie(self):
        fournisseur = Tiers.objects.create(type='FRAIS_GENERAUX', nom='Garage')
        with self.assertRaises(ValidationError):
            NoteFrais(collaborateur=fournisseur, date=J, objet='x').full_clean()


class Circuit(Base):
    """Écran 6.2 — soumission par le collaborateur, approbation par son responsable hiérarchique (§ 6.1)."""

    def test_la_note_se_soumet_avec_ses_depenses_et_ses_justificatifs(self):
        n = self.note()
        with self.assertRaisesMessage(ErreurMetier, 'justificatif'):
            s.soumettre(n, self.koffi.utilisateur)
        s.soumettre(self.justifier(n), self.koffi.utilisateur)
        n.refresh_from_db()
        self.assertEqual(n.statut, 'SOUMISE')
        vide = self.justifier(NoteFrais.objects.create(collaborateur=self.koffi, date=J, objet='Sans dépense'))
        with self.assertRaisesMessage(ErreurMetier, 'au moins une dépense'):
            s.soumettre(vide, self.koffi.utilisateur)
        with self.assertRaises(ErreurMetier):
            s.soumettre(n, self.koffi.utilisateur)                       # déjà soumise
        fausse = self.justifier(self.note({'categorie': self.carburant, 'montant': -5000}))
        with self.assertRaisesMessage(ErreurMetier, 'positif'):
            s.soumettre(fausse, self.koffi.utilisateur)                  # dépense incohérente

    def test_le_nombre_de_justificatifs_exiges_se_parametre(self):
        Parametre.objects.filter(cle='NDF_PIECES_OBLIGATOIRES').update(valeur='0')
        n = self.note()
        s.soumettre(n, self.koffi.utilisateur)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'SOUMISE')

    def test_une_note_se_soumet_par_son_auteur_ou_pour_son_compte(self):
        assistante, curieux = utilisateur('assistante'), utilisateur('curieux')
        n = self.justifier(self.note(saisie_par=assistante))            # saisie pour un collaborateur sans accès à l'ERP
        with self.assertRaises(ErreurMetier):
            s.soumettre(n, curieux)
        s.soumettre(n, assistante)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'SOUMISE')

    def test_le_responsable_hierarchique_approuve(self):
        n = self.soumise()
        for intrus in (self.koffi.utilisateur, utilisateur('compta', 'Comptabilité'), utilisateur('collegue')):
            with self.assertRaises(ErreurMetier):
                s.approuver(n, intrus)
        s.approuver(n, self.chef.utilisateur)
        n.refresh_from_db()
        self.assertEqual((n.statut, n.approbateur), ('APPROUVEE', self.chef.utilisateur))
        with self.assertRaises(ErreurMetier):
            s.approuver(n, self.chef.utilisateur)                        # déjà approuvée

    def test_sans_responsable_la_direction_approuve_mais_jamais_sa_propre_note(self):
        direction = utilisateur('dg', 'Direction')
        n = self.soumise(collaborateur=self.chef)                        # le chef de zone n'a pas de responsable
        with self.assertRaisesMessage(ErreurMetier, 'propre note'):
            s.approuver(n, self.chef.utilisateur)
        self.chef.utilisateur.groups.add(Group.objects.get(name='Direction'))       # même s'il est de la direction
        self.assertEqual([s.peut_approuver(n, User.objects.get(pk=u.pk)) for u in (self.chef.utilisateur, direction)],
                         [False, True])
        s.approuver(n, direction)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'APPROUVEE')
        # Quand une hiérarchie existe, c'est elle qui approuve : le responsable du responsable peut le suppléer.
        patron = Tiers.objects.create(type='SALARIE', nom='Directeur des opérations', utilisateur=utilisateur('patron'))
        self.chef.responsable = patron
        self.chef.save()
        n = self.soumise()
        with self.assertRaises(ErreurMetier):
            s.approuver(n, direction)
        s.approuver(n, patron.utilisateur)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).approbateur, patron.utilisateur)
        # Il voit les notes de toute sa ligne hiérarchique : son subordonné direct et le collaborateur de celui-ci.
        self.assertEqual(sorted(x.collaborateur.nom for x in s.visibles(patron.utilisateur)), ['Chef de zone', 'Koffi Yao'])

    def test_un_responsable_sans_compte_actif_ne_bloque_pas_l_approbation(self):
        direction = utilisateur('dg', 'Direction')
        compte = self.chef.utilisateur
        compte.is_active = False                                         # le chef de zone a quitté l'entreprise
        compte.save()
        n = self.soumise()
        self.assertEqual(s.approbateurs(self.koffi), [])
        self.assertEqual(list(s.visibles(direction)), [n])               # faute de hiérarchie joignable, la direction
        s.approuver(n, direction)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).approbateur, direction)
        # Dès qu'un responsable plus haut a un compte actif, la hiérarchie reprend la main.
        patron = Tiers.objects.create(type='SALARIE', nom='Directeur des opérations', utilisateur=utilisateur('patron'))
        self.chef.responsable = patron
        self.chef.save()
        self.assertEqual((list(s.visibles(direction)), list(s.visibles(patron.utilisateur))), ([], [n]))

    def test_le_refus_est_motive_et_la_note_se_reprend(self):
        n = self.soumise()
        with self.assertRaisesMessage(ErreurMetier, 'motif'):
            s.refuser(n, self.chef.utilisateur, {'motif': ' '})
        with self.assertRaises(ErreurMetier):
            s.refuser(n, self.koffi.utilisateur, {'motif': 'Je me refuse'})
        s.refuser(n, self.chef.utilisateur, {'motif': 'Reçu du carburant illisible'})
        n.refresh_from_db()
        self.assertEqual((n.statut, n.motif_refus), ('REFUSEE', 'Reçu du carburant illisible'))
        with self.assertRaises(ErreurMetier):
            s.reprendre(n, utilisateur('curieux'))
        s.reprendre(n, self.koffi.utilisateur)
        n.refresh_from_db()
        self.assertEqual(n.statut, 'BROUILLON')
        with self.assertRaises(ErreurMetier):
            s.refuser(n, self.chef.utilisateur, {'motif': 'Encore non'})             # un brouillon ne se refuse pas
        s.soumettre(n, self.koffi.utilisateur)                           # corrigée, elle repart dans le circuit
        n.refresh_from_db()
        self.assertEqual((n.statut, n.motif_refus), ('SOUMISE', ''))

    def test_le_collaborateur_retire_une_note_soumise_tant_qu_elle_n_est_pas_approuvee(self):
        n = self.soumise()
        s.reprendre(n, self.koffi.utilisateur)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'BROUILLON')
        n = self.soumise()
        s.approuver(n, self.chef.utilisateur)
        with self.assertRaises(ErreurMetier):
            s.reprendre(n, self.koffi.utilisateur)

    def test_chacun_ne_voit_que_les_notes_qui_le_concernent(self):
        """Confidentialité RH : sa note, celles de son équipe une fois soumises, celles à comptabiliser pour la comptabilité."""
        brouillon, soumise, approuvee = self.note(objet='Brouillon'), self.soumise(objet='Soumise'), self.soumise(objet='Approuvée')
        s.approuver(approuvee, self.chef.utilisateur)
        du_chef = self.note(collaborateur=self.chef, objet='Note du chef')
        rh, assistante = utilisateur('rh'), utilisateur('assistante')
        CentreGestion.objects.get(code='RH').utilisateurs.add(rh)

        def vues(user):
            return sorted(n.objet for n in s.visibles(user))
        self.assertEqual(vues(self.koffi.utilisateur), ['Approuvée', 'Brouillon', 'Soumise'])
        self.assertEqual(vues(self.chef.utilisateur), ['Approuvée', 'Note du chef', 'Soumise'])
        self.assertEqual(vues(utilisateur('compta', 'Comptabilité')), ['Approuvée'])
        self.assertEqual(vues(rh), ['Approuvée', 'Brouillon', 'Note du chef', 'Soumise'])
        self.assertEqual(vues(utilisateur('admin', 'Administration')), ['Approuvée', 'Brouillon', 'Note du chef', 'Soumise'])
        self.assertEqual(vues(utilisateur('production', 'Production')), [])
        self.assertEqual(vues(utilisateur('controle', 'Contrôle de gestion')), [])           # rien n'est encore comptabilisé
        NoteFrais.objects.filter(pk=brouillon.pk).update(saisie_par=assistante)
        self.assertEqual(vues(assistante), ['Brouillon'])                # la note qu'elle a saisie pour Koffi
        # La direction ne voit que ce qu'elle doit approuver, à moins du droit « Accès données RH ».
        s.soumettre(self.justifier(du_chef), self.chef.utilisateur)
        direction = utilisateur('dg', 'Direction')
        self.assertEqual(vues(direction), ['Note du chef'])
        direction.user_permissions.add(Permission.objects.get(codename='acces_donnees_rh'))
        self.assertEqual(vues(User.objects.get(pk=direction.pk)), ['Approuvée', 'Brouillon', 'Note du chef', 'Soumise'])


class Comptabilisation(Base):
    """Écran 6.3 — la note approuvée constate la charge par nature, la TVA récupérable et la dette envers le salarié (§ 8.5.2)."""

    def sejour(self, **champs):
        """Une nuit d'hôtel de 118 000 F (dont 18 000 F de TVA récupérable) et un plein de 30 000 F."""
        return ({'categorie': self.hebergement, 'montant': 118000, 'libelle': 'Hôtel à Soubré', **champs},
                {'categorie': self.carburant, 'montant': 30000, 'libelle': 'Plein de gasoil'})

    def test_la_note_approuvee_constate_la_charge_la_tva_et_la_dette(self):
        n = self.approuvee(*self.sejour())
        message = s.comptabiliser(n)
        n.refresh_from_db()
        e = Ecriture.objects.get()
        self.assertEqual((e.journal.code, e.date, e.piece, n.statut, n.ecriture, n.date_comptable),
                         ('ACH', J, n.numero, 'COMPTABILISEE', e, J))
        self.assertEqual(sorted((l.compte.numero, l.tiers, l.debit, l.credit) for l in e.lignes.all()),
                         [('4286', self.koffi, 0, 148000), ('4452', None, 18000, 0), ('6053', None, 30000, 0),
                          ('6384', None, 100000, 0)])
        self.assertIn(e.numero, message)

    def test_la_piece_s_affiche_avant_puis_apres_la_comptabilisation(self):
        collecte = CentreCout.objects.get(code='COLLECTE')
        n = self.approuvee(*self.sejour(), centre_cout=collecte)
        attendu = [('6384', None, 100000, 0, collecte), ('6053', None, 30000, 0, collecte), ('4452', None, 18000, 0, None),
                   ('4286', self.koffi, 0, 148000, None)]
        for passee in (False, True):
            apercu = s.apercu_ecriture(NoteFrais.objects.get(pk=n.pk))
            self.assertEqual([(l['compte'].numero, l['tiers'], l['debit'], l['credit'], l['centre_cout']) for l in apercu['lignes']],
                             attendu)
            self.assertEqual((apercu['passee'], apercu['journal'].code, apercu['debit'], apercu['credit'], apercu['equilibree']),
                             (passee, 'ACH', 148000, 148000, True))
            if not passee:
                s.comptabiliser(n)
        # Le contrôle d'équilibre signale une pièce altérée hors de l'application.
        LigneEcriture.objects.filter(compte__numero='4286').update(credit=140000)
        apercu = s.apercu_ecriture(NoteFrais.objects.get(pk=n.pk))
        self.assertEqual((apercu['debit'], apercu['credit'], apercu['equilibree']), (148000, 140000, False))

    def test_la_date_comptable_se_choisit_hors_periode_verrouillee(self):
        n = self.approuvee()
        Parametre.objects.filter(cle='DATE_VERROU').update(valeur='2026-03-31')
        with self.assertRaises(ErreurMetier):
            s.comptabiliser(n)                                           # le 10 mars est verrouillé
        self.assertEqual((NoteFrais.objects.get(pk=n.pk).statut, Ecriture.objects.count()), ('APPROUVEE', 0))
        s.comptabiliser(n, None, {'date': '2026-04-02'})
        self.assertEqual((Ecriture.objects.get().date, NoteFrais.objects.get(pk=n.pk).date_comptable),
                         (date(2026, 4, 2), date(2026, 4, 2)))

    def test_seule_une_note_approuvee_se_comptabilise(self):
        for n in (self.note(), self.soumise(), self.comptabilisee()):
            with self.assertRaises(ErreurMetier):
                s.comptabiliser(n)
        self.assertEqual(Ecriture.objects.count(), 1)

    def test_la_comptabilite_rejette_une_note_approuvee(self):
        n = self.approuvee()
        with self.assertRaises(ErreurMetier):
            s.refuser(n, self.chef.utilisateur, {'motif': 'Trop tard'})          # après approbation : la comptabilité seule
        s.refuser(n, utilisateur('compta', 'Comptabilité'), {'motif': 'Justificatif manquant'})
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'REFUSEE')

    def test_sans_compte_de_tva_deductible_la_note_ne_se_comptabilise_pas(self):
        PositionFiscale.objects.filter(code='LOCAL').update(compte_tva_deductible=None)
        n = self.approuvee(*self.sejour())
        with self.assertRaisesMessage(ErreurMetier, 'TVA déductible'):
            s.comptabiliser(n)
        self.assertEqual(Ecriture.objects.count(), 0)
        self.assertIn('TVA déductible', s.apercu_ecriture(n)['erreur'])            # l'écran le dit avant de comptabiliser

    def test_le_compte_propre_au_salarie_porte_sa_dette(self):
        from core.models import Compte
        self.koffi.compte_tiers = Compte.objects.create(numero='42861', libelle='Notes de frais — Koffi Yao')
        self.koffi.save()
        n = self.comptabilisee()
        self.assertEqual((solde('42861', tiers=self.koffi), solde('4286')), (-30000, 0))
        r = RemboursementFrais.objects.create(collaborateur=self.koffi, date=J, mode='CAISSE',
                                              compte_tresorerie=CompteTresorerie.objects.get(code='CAISSE'))
        s.rattacher_notes(r)
        s.valider_remboursement(r)
        self.assertEqual((solde('42861'), solde('4286'), solde('571'), MouvementTresorerie.objects.get().reference),
                         (0, 0, -30000, r.numero))                       # sans référence saisie : le numéro du remboursement
        with self.assertRaises(ErreurMetier):
            s.rattacher_notes(r)                                         # payé : il ne reprend plus de notes
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'REMBOURSEE')

    def test_chaque_depense_alimente_le_journal_analytique(self):
        """§ 6.2 — l'imputation suit le coût réel du terrain : centre de coûts, zone de collecte, campagne."""
        collecte, admin = (CentreCout.objects.get(code=c) for c in ('COLLECTE', 'ADMIN'))
        sud = ZoneCollecte.objects.create(code='SUD', libelle='Zone Sud')
        petite = Campagne.objects.create(code='PC26', libelle='Petite campagne 2026', date_debut=date(2026, 1, 1),
                                         date_fin=date(2026, 6, 30))
        n = self.comptabilisee(*self.sejour(centre_cout=admin), centre_cout=collecte, zone=sud)
        hotel, plein = EcritureAnalytique.objects.order_by('id')
        self.assertEqual((hotel.centre_cout, hotel.activite, hotel.zone, hotel.compte.numero, hotel.montant, hotel.montant_ttc),
                         (admin, 'ADMINISTRATIF', sud, '6384', 100000, 118000))
        self.assertEqual((plein.centre_cout, plein.activite, plein.zone, plein.campagne, plein.compte.numero, plein.montant,
                          plein.montant_ttc), (collecte, 'ACHAT_FDT', sud, petite, '6053', 30000, 30000))
        self.assertEqual((plein.origine, plein.piece, plein.libelle, plein.sequence()),
                         ('NOTE_DE_FRAIS', n.numero, f'{n.numero} — Plein de gasoil', n.ecriture.numero))
        self.assertEqual(EcritureAnalytique.objects.count(), 2)          # ni la TVA ni la dette ne sont imputées

    def test_la_correction_d_imputation_se_propage_au_journal_analytique(self):
        """§ 9.1.3 — corriger la pièce d'origine corrige l'écriture analytique, retrouvée par sa séquence comptable."""
        collecte, admin = (CentreCout.objects.get(code=c) for c in ('COLLECTE', 'ADMIN'))
        sud = ZoneCollecte.objects.create(code='SUD', libelle='Zone Sud')
        n = self.comptabilisee(centre_cout=admin)
        plein = n.depenses.get()
        controle = utilisateur('controle', 'Contrôle de gestion')
        s.corriger_imputation_depense(plein, controle, {'centre_cout': collecte.pk, 'zone': sud.pk})
        analytique = EcritureAnalytique.objects.get()
        self.assertEqual((analytique.centre_cout, analytique.activite, analytique.zone, analytique.montant),
                         (collecte, 'ACHAT_FDT', sud, 30000))
        plein.refresh_from_db()
        self.assertEqual((plein.centre_cout, plein.zone, plein.imputation()['centre_cout']), (collecte, sud, collecte))
        self.assertEqual(Ecriture.objects.count(), 1)                    # aucune écriture comptable : l'analytique seule bouge
        trace = Historique.objects.filter(objet_id=str(n.pk), action='Correction d\'imputation').get()
        self.assertEqual((trace.utilisateur, 'ADMIN' in trace.detail, 'COLLECTE' in trace.detail), (controle, True, True))
        for inchange in ({}, {'centre_cout': collecte.pk, 'zone': sud.pk}):          # rien à changer
            with self.assertRaises(ErreurMetier):
                s.corriger_imputation_depense(plein, controle, inchange)
        self.assertEqual(Historique.objects.filter(objet_id=str(n.pk), action='Correction d\'imputation').count(), 1)
        with self.assertRaisesMessage(ErreurMetier, 'centre de stock'):
            s.corriger_imputation_depense(plein, controle, {'centre_cout': CentreCout.objects.get(code='ACHSTK').pk})

    def test_avant_comptabilisation_la_correction_ne_touche_que_la_note(self):
        collecte = CentreCout.objects.get(code='COLLECTE')
        n = self.approuvee()
        s.corriger_imputation_depense(n.depenses.get(), None, {'centre_cout': collecte.pk})
        s.comptabiliser(n)
        self.assertEqual(EcritureAnalytique.objects.get().centre_cout, collecte)
        with self.assertRaises(ErreurMetier):
            s.corriger_imputation_depense(self.note().depenses.get(), None, {'centre_cout': collecte.pk})   # brouillon : à modifier

    def test_la_comptabilite_requalifie_une_depense_avant_de_la_comptabiliser(self):
        n = self.approuvee({'categorie': self.carburant, 'montant': 118000, 'libelle': 'Hôtel saisi en carburant'})
        depense = n.depenses.get()
        for illisible in ('abc', '20000'):                               # ni chiffre, ni plus que le taux en vigueur
            with self.assertRaises(ErreurMetier):
                s.requalifier_depense(depense, None, {'categorie': self.hebergement.pk, 'tva': illisible})
        s.requalifier_depense(depense, None, {'categorie': self.hebergement.pk, 'tva': '15000,00'})
        s.comptabiliser(n)
        self.assertEqual((solde('6384'), solde('6053'), solde('4452')), (103000, 0, 15000))
        with self.assertRaises(ErreurMetier):
            s.requalifier_depense(depense, None, {'categorie': self.carburant.pk})          # comptabilisée : trop tard


class Remboursement(Base):
    """Écran 6.4 — le remboursement solde la dette envers le collaborateur (§ 8.5.2) : un paiement pour ses notes, en
    tout ou en partie (§ 5.6.3)."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.banque = CompteTresorerie.objects.get(code='BQ-XOF')

    def remboursement(self, collaborateur=None, **champs):
        r = RemboursementFrais.objects.create(**{'collaborateur': collaborateur or self.koffi, 'date': date(2026, 3, 20),
                                                 'compte_tresorerie': self.banque, 'mode': 'VIREMENT', **champs})
        s.rattacher_notes(r)
        return r

    @staticmethod
    def lignes(r):
        return [(l.note, l.montant) for l in r.lignes.order_by('id')]

    def partiel(self, note, montant):
        """Un remboursement de la note ramené à `montant`, puis validé : (remboursement, message)."""
        r = self.remboursement()
        ligne = r.lignes.get(note=note)
        ligne.montant = D(montant)
        ligne.full_clean()
        ligne.save()
        return r, s.valider_remboursement(r)

    def test_un_seul_paiement_solde_les_notes_du_collaborateur(self):
        plein = self.comptabilisee()                                     # 30 000 F
        sejour = self.comptabilisee({'categorie': self.hebergement, 'montant': 118000})
        r = self.remboursement(reference='VIR-0320')
        self.assertEqual((r.numero, self.lignes(r), r.total()),
                         ('RBF-2026-0001', [(plein, 30000), (sejour, 118000)], 148000))
        s.valider_remboursement(r)
        r.refresh_from_db()
        self.assertEqual((r.statut, [n.statut for n in NoteFrais.objects.order_by('id')]),
                         ('VALIDE', ['REMBOURSEE', 'REMBOURSEE']))
        # La dette de chaque note est soldée et lettrée ; la banque ne montre qu'un virement.
        self.assertEqual((solde('4286', tiers=self.koffi), solde('521')), (0, -148000))
        self.assertEqual(sorted((e.piece, e.journal.code, e.date, e.total()) for e in Ecriture.objects.filter(
            lignes__compte__numero='521').distinct()),
            [(plein.numero, 'TRE', date(2026, 3, 20), 30000), (sejour.numero, 'TRE', date(2026, 3, 20), 118000)])
        self.assertFalse(LigneEcriture.objects.filter(compte__numero='4286', lettrage='').exists())
        mouvement = MouvementTresorerie.objects.get()
        self.assertEqual((mouvement.compte_tresorerie, mouvement.montant, mouvement.reference, mouvement.nature, mouvement.date),
                         (self.banque, -148000, 'VIR-0320', 'FOURNISSEURS', date(2026, 3, 20)))

    def test_un_long_nom_de_collaborateur_tient_dans_le_libelle_du_mouvement_de_tresorerie(self):
        """« Remboursement de frais <numéro> — <collaborateur> » est ramené aux 150 caractères du libellé du mouvement,
        coupé sur un mot entier."""
        nom = ("Kouadio Konan Jean-Baptiste Emmanuel Aristide Désiré N'Guessan, chef du service des achats de fond de "
               "tasse auprès des planteurs de la région de Daloa")
        self.assertEqual(len(nom), 150)                                  # la longueur maximale d'un nom de tiers
        collaborateur = Tiers.objects.create(type='SALARIE', nom=nom, responsable=self.chef,
                                             utilisateur=User.objects.create_user('kouadio'))
        self.comptabilisee(collaborateur=collaborateur)
        s.valider_remboursement(self.remboursement(collaborateur))
        libelle = MouvementTresorerie.objects.get().libelle
        self.assertLessEqual(len(libelle), 150)
        # « auprès » ne tient plus : le libellé s'arrête au mot entier qui le précède.
        self.assertEqual(libelle, "Remboursement de frais RBF-2026-0001 — Kouadio Konan Jean-Baptiste Emmanuel Aristide "
                                  "Désiré N'Guessan, chef du service des achats de fond de tasse")

    def test_seules_les_notes_comptabilisees_du_collaborateur_sont_reprises(self):
        self.approuvee()                                                 # pas encore comptabilisée
        du_chef = self.justifier(self.note(collaborateur=self.chef))
        s.soumettre(du_chef, self.chef.utilisateur)
        s.approuver(du_chef, utilisateur('dg', 'Direction'))
        s.comptabiliser(du_chef)
        a_payer = self.comptabilisee()
        premier, second = self.remboursement(), self.remboursement()
        self.assertEqual((self.lignes(premier), self.lignes(second)), ([(a_payer, 30000)], []))    # jamais deux fois
        with self.assertRaisesMessage(ErreurMetier, 'aucune note'):
            s.valider_remboursement(second)

    def test_une_note_se_retire_d_un_remboursement_en_preparation(self):
        gardee, retiree = self.comptabilisee(), self.comptabilisee()
        r = self.remboursement()
        r.lignes.get(note=retiree).delete()                              # le bouton « Retirer » de sa ligne
        s.valider_remboursement(r)
        self.assertEqual([n.statut for n in NoteFrais.objects.order_by('id')], ['REMBOURSEE', 'COMPTABILISEE'])
        self.assertEqual(solde('4286', tiers=self.koffi), -30000)       # la note retirée reste due

    def test_controles_du_remboursement(self):
        self.comptabilisee()
        devises = self.remboursement(compte_tresorerie=CompteTresorerie.objects.get(code='BQ-USD'))
        with self.assertRaisesMessage(ErreurMetier, 'en XOF'):
            s.valider_remboursement(devises)
        devises.delete()                                                 # la note redevient à rembourser
        r = self.remboursement()
        s.valider_remboursement(r)
        with self.assertRaises(ErreurMetier):
            s.valider_remboursement(r)                                   # déjà validé
        self.assertEqual(MouvementTresorerie.objects.count(), 1)

    def test_un_remboursement_ne_paie_que_les_notes_de_son_collaborateur(self):
        """Si le collaborateur du remboursement change, les notes déjà reprises ne le suivent pas."""
        self.comptabilisee()                                             # une note de Koffi
        r = self.remboursement()
        r.collaborateur = self.chef                                      # corrigé après coup sur le brouillon
        r.save()
        with self.assertRaisesMessage(ErreurMetier, 'autre collaborateur'):
            s.valider_remboursement(r)
        s.rattacher_notes(r)                                             # la note de Koffi est libérée, le chef n'en a pas
        with self.assertRaisesMessage(ErreurMetier, 'aucune note'):
            s.valider_remboursement(r)
        self.assertEqual((LigneRemboursement.objects.count(), MouvementTresorerie.objects.count()), (0, 0))

    def test_le_remboursement_par_mobile_money_credite_son_compte(self):
        self.comptabilisee()
        r = self.remboursement(compte_tresorerie=CompteTresorerie.objects.get(code='MOMO'), mode='MOBILE')
        s.valider_remboursement(r)
        self.assertEqual((solde('5215'), solde('521')), (-30000, 0))

    def test_les_notes_a_rembourser_par_collaborateur(self):
        self.comptabilisee()
        self.comptabilisee({'categorie': self.hebergement, 'montant': 118000})
        self.approuvee()                                                 # pas encore due
        attente, = s.a_rembourser()
        self.assertEqual((attente['collaborateur'], len(attente['notes']), attente['total']), (self.koffi, 2, 148000))
        s.valider_remboursement(self.remboursement())
        self.assertEqual(s.a_rembourser(), [])

    def test_les_notes_dues_figurent_au_planning_de_tresorerie(self):
        """§ 8.6 — les notes de frais en attente de remboursement sont des décaissements à venir, à la nature « Personnel »."""
        self.approuvee()                                                 # pas encore une dette
        self.comptabilisee({'categorie': self.hebergement, 'montant': 118000})
        self.assertEqual([(rubrique, nature, montant) for _, rubrique, nature, montant, *_ in cs.flux_prevus(date(2026, 3, 12))],
                         [('CHARGES', 'Personnel', 118000)])
        s.valider_remboursement(self.remboursement())
        self.assertEqual(cs.flux_prevus(date(2026, 3, 21)), [])

    # ---------------------------------------------------------------- En plusieurs fois (§ 5.6.3)

    def test_un_remboursement_partiel_laisse_le_reste_du(self):
        note = self.comptabilisee()                                      # 30 000 F
        _, message = self.partiel(note, 10000)
        self.assertEqual(message, f'{montant_affiche(10000)} remboursés à Koffi Yao pour 1 note(s). '
                                  f'Restent dus : {note.numero} ({montant_affiche(20000)}).')
        note.refresh_from_db()
        self.assertEqual((note.statut, note.rembourse(), note.reste()), ('COMPTABILISEE', 10000, 20000))
        self.assertEqual(solde('4286', tiers=self.koffi), -20000)
        self.assertFalse(LigneEcriture.objects.filter(compte__numero='4286').exclude(lettrage='').exists())
        self.assertEqual([m.montant for m in MouvementTresorerie.objects.all()], [-10000])
        second = self.remboursement()
        self.assertEqual(self.lignes(second), [(note, 20000)])            # le reste, et lui seul
        self.assertEqual(s.valider_remboursement(second), f'{montant_affiche(20000)} remboursés à Koffi Yao pour 1 note(s).')
        note.refresh_from_db()
        self.assertEqual((note.statut, note.reste(), solde('4286', tiers=self.koffi)), ('REMBOURSEE', 0, 0))
        dette = LigneEcriture.objects.filter(compte__numero='4286')
        self.assertEqual((dette.count(), dette.filter(lettrage='').count()), (3, 0))      # la dette et ses deux paiements
        self.assertEqual(Ecriture.objects.filter(piece=note.numero, lignes__compte__numero='521').distinct().count(), 2)

    def test_un_montant_ne_depasse_jamais_le_reste(self):
        note = self.comptabilisee()
        self.partiel(note, 10000)
        ligne = self.remboursement().lignes.get()
        for montant, message in ((D('20001'), 'Le montant ne dépasse pas le reste à rembourser de la note : '
                                              f'{montant_affiche(20000)}.'),
                                 (D('0'), 'Le montant remboursé doit être positif.')):
            ligne.montant = montant
            with self.assertRaises(ValidationError) as erreur:
                ligne.full_clean()
            self.assertEqual(erreur.exception.message_dict['montant'], [message])
        ligne.montant = D('10000.4')
        ligne.full_clean()
        self.assertEqual(ligne.montant, 10000)                           # au franc près, comme la dette

    def test_la_validation_relit_le_reste_de_chaque_note(self):
        note = self.comptabilisee()
        premier = self.remboursement()
        second = RemboursementFrais.objects.create(collaborateur=self.koffi, date=date(2026, 3, 21), compte_tresorerie=self.banque)
        LigneRemboursement.objects.create(remboursement=second, note=note, montant=30000)   # préparé pour la même note
        s.valider_remboursement(premier)
        with self.assertRaisesMessage(ErreurMetier, f'La note {note.numero} est déjà entièrement remboursée : retirez-la de '
                                                    'ce remboursement.'):
            s.valider_remboursement(second)
        self.assertEqual(MouvementTresorerie.objects.count(), 1)
        autre = self.comptabilisee()
        self.partiel(autre, 10000)
        troisieme = RemboursementFrais.objects.create(collaborateur=self.koffi, date=date(2026, 3, 22), compte_tresorerie=self.banque)
        LigneRemboursement.objects.create(remboursement=troisieme, note=autre, montant=30000)
        with self.assertRaises(ErreurMetier) as e:
            s.valider_remboursement(troisieme)
        self.assertEqual(e.exception.messages, [f'La note {autre.numero} ne doit plus que {montant_affiche(20000)} au '
                                                'collaborateur : ramenez sa ligne à ce montant.'])

    def test_un_remboursement_ne_se_valide_qu_une_fois(self):
        """Deux validations du même remboursement, chacune sur une copie chargée avant l'autre (deux onglets, un double
        clic) : la seconde relit le remboursement et s'arrête ; le paiement partiel n'est enregistré qu'une fois."""
        note = self.comptabilisee()                                      # 30 000 F, payée 10 000
        r = self.remboursement()
        ligne = r.lignes.get()
        ligne.montant = D(10000)
        ligne.save()
        copie = RemboursementFrais.objects.get(pk=r.pk)                  # chargée avant la première validation
        s.valider_remboursement(r)
        with self.assertRaisesMessage(ErreurMetier, 'Ce remboursement est déjà validé.'):
            s.valider_remboursement(copie)
        self.assertEqual((MouvementTresorerie.objects.count(), solde('4286', tiers=self.koffi), note.reste()),
                         (1, -20000, 20000))

    def test_le_reste_du_remplace_le_total_partout(self):
        note = self.comptabilisee()                                      # 30 000 F, payée 10 000
        self.partiel(note, 10000)
        self.comptabilisee({'categorie': self.hebergement, 'montant': 118000})
        attente, = s.a_rembourser()
        self.assertEqual((attente['collaborateur'], len(attente['notes']), attente['total']), (self.koffi, 2, 138000))
        self.assertEqual(s.compte_collaborateur(self.koffi)['du'], 138000)
        self.assertEqual(sorted(flux[3] for flux in cs.flux_prevus(date(2026, 3, 21))), [20000, 118000])
        taches = {t[0]: t[1] for t in s.taches(utilisateur('fatou', 'Comptabilité'))}
        self.assertEqual(taches['Notes de frais à rembourser'], 2)


class EcranDuRemboursement(Base):
    """Écran 6.4 — le comptable baisse le montant d'une note ou la retire, puis valide le paiement (§ 5.6.3)."""
    def setUp(self):
        self.client.force_login(utilisateur('fatou', 'Comptabilité'))

    def test_le_comptable_baisse_un_montant_ou_retire_une_note(self):
        plein = self.comptabilisee()
        sejour = self.comptabilisee({'categorie': self.hebergement, 'montant': 118000})
        self.client.post('/e/remboursements-frais/nouveau/', {
            'collaborateur': self.koffi.pk, 'date': '2026-03-20', 'compte_tresorerie': CompteTresorerie.objects.get(code='BQ-XOF').pk,
            'mode': 'VIREMENT', 'reference': 'VIR-1'})
        r = RemboursementFrais.objects.get(reference='VIR-1')
        self.assertEqual([(l.note, l.montant) for l in r.lignes.order_by('id')], [(plein, 30000), (sejour, 118000)])
        fiche = f'/e/remboursements-frais/{r.pk}/'
        tableau, = self.client.get(fiche).context['tableaux']
        self.assertEqual((bool(tableau['editable']), tableau['form']), (True, None))     # des lignes à ajuster, pas à ajouter
        ligne = r.lignes.get(note=sejour)
        modifier = f'{fiche}lignes/lignes/{ligne.pk}/modifier/'
        self.assertContains(self.client.post(modifier, {'montant': '118001'}), 'reste à rembourser de la note')
        ligne.refresh_from_db()
        self.assertEqual(ligne.montant, 118000)
        self.assertRedirects(self.client.post(modifier, {'montant': '50000'}), fiche, fetch_redirect_response=False)
        self.client.post(f'{fiche}lignes/lignes/{r.lignes.get(note=plein).pk}/supprimer/')
        self.client.post(f'{fiche}action/valider/')
        r.refresh_from_db()
        sejour.refresh_from_db()
        self.assertEqual((r.statut, r.total(), sejour.statut, sejour.reste()), ('VALIDE', 50000, 'COMPTABILISEE', 68000))
        page = self.client.get(f'/e/notes-frais/{sejour.pk}/')
        for texte in ('Reste à rembourser', nombre(D(68000)), r.numero, f'?collaborateur={self.koffi.pk}'):
            self.assertContains(page, texte)
        self.assertEqual(self.client.post(f'{fiche}lignes/lignes/{r.lignes.get().pk}/supprimer/').status_code, 403)


@override_settings(MEDIA_ROOT='/tmp/kode-test-media')
class DepensesEnDevises(Base):
    """§ 5.6.1 — une dépense se saisit dans sa devise, au cours du jour ; la note, sa comptabilisation et son
    remboursement restent dans la devise de la société (ici le franc CFA)."""
    EUROS = {'devise': 'EUR', 'montant_devise': D('45.73'), 'taux_change': D('655.957')}

    def depense(self, **champs):
        """Une dépense seule sur sa note, à l'hébergement : sa TVA est récupérable dans la devise de la société."""
        n = NoteFrais.objects.create(collaborateur=self.koffi, date=J, objet='Mission à Paris')
        return DepenseFrais(note=n, **{'date': J, 'libelle': 'Hôtel', 'categorie': self.hebergement, **champs})

    def enregistree(self, depense):
        depense.full_clean()
        depense.save()
        depense.refresh_from_db()
        return depense

    def test_depense_dans_la_devise_de_la_societe(self):
        d = self.enregistree(self.depense(categorie=self.carburant, montant_devise=30000))
        self.assertEqual((d.devise, d.taux_change, d.montant), ('XOF', 1, 30000))

    def test_depense_creee_par_son_seul_montant(self):
        d = self.depense(categorie=self.carburant, montant=30000)
        d.save()
        d.refresh_from_db()
        self.assertEqual((d.montant_devise, d.devise, d.taux_change, d.montant), (30000, 'XOF', 1, 30000))

    def test_depense_en_euros_convertie_au_franc(self):
        d = self.enregistree(self.depense(**self.EUROS))
        self.assertEqual((d.montant, d.tva_deductible()), (29997, 0))             # 45,73 × 655,957 = 29 996,91

    def test_cours_obligatoire_hors_devise_de_la_societe(self):
        for cours in (None, 0):
            with self.assertRaises(ValidationError) as cm:
                self.depense(**{**self.EUROS, 'taux_change': cours}).full_clean()
            self.assertEqual(cm.exception.message_dict.get('taux_change'), ['Indiquez le cours : unités de XOF pour 1 EUR.'])

    def test_pas_de_tva_hors_devise_de_la_societe(self):
        with self.assertRaises(ValidationError) as cm:
            self.depense(**self.EUROS, tva=10).full_clean()
        self.assertEqual(cm.exception.message_dict.get('tva'),
                         ['La TVA ne se récupère que sur une dépense en XOF : laissez ce champ vide.'])

    def test_la_note_se_comptabilise_sur_le_montant_converti(self):
        n = self.comptabilisee({'categorie': self.hebergement, 'libelle': 'Hôtel à Paris', **self.EUROS})
        self.assertEqual((n.total(), solde('6384'), solde('4286', tiers=self.koffi), solde('4452')), (29997, 29997, -29997, 0))

    def test_tableau_des_depenses(self):
        n = self.note({'categorie': self.hebergement, 'libelle': 'Hôtel à Paris', **self.EUROS})
        self.client.force_login(self.koffi.utilisateur)
        reponse = self.client.get(f'/e/notes-frais/{n.pk}/')
        for texte in ('45,73', 'EUR', '655,957', '29\u202f997'):
            self.assertContains(reponse, texte)

    def test_saisie_a_l_ecran(self):
        n = self.note()
        self.client.force_login(self.koffi.utilisateur)
        url = f'/e/notes-frais/{n.pk}/lignes/depenses/ajouter/'
        ligne = {'depenses-date': '2026-03-10', 'depenses-categorie': self.hebergement.pk, 'depenses-libelle': 'Hôtel à Paris',
                 'depenses-devise': 'EUR', 'depenses-montant_devise': '45.73'}
        self.assertContains(self.client.post(url, ligne, follow=True), 'Indiquez le cours : unités de XOF pour 1 EUR.')
        self.assertFalse(n.depenses.filter(libelle='Hôtel à Paris').exists())
        self.client.post(url, {**ligne, 'depenses-taux_change': '655.957'})
        self.assertEqual(n.depenses.get(libelle='Hôtel à Paris').montant, 29997)

    def test_remboursement_dans_la_devise_de_la_societe(self):
        self.comptabilisee()
        r = RemboursementFrais.objects.create(collaborateur=self.koffi, date=date(2026, 3, 20), mode='VIREMENT',
                                              compte_tresorerie=CompteTresorerie.objects.get(code='BQ-USD'))
        s.rattacher_notes(r)
        with self.assertRaisesMessage(ErreurMetier, 'Les notes de frais se remboursent en XOF : choisissez une caisse ou un '
                                                    'compte en XOF.'):
            s.valider_remboursement(r)


class Ecrans(TestCase):
    """Les écrans du module sur le jeu de démonstration : saisie, approbation, comptabilisation, remboursement, droits.

    Le jeu contient six notes : celle d'Awa remboursée, celle de Serge remboursée en partie, celle d'Ibrahim approuvée, une
    d'Awa soumise, un brouillon de Fatou et une note refusée de Serge.
    """
    @classmethod
    def setUpTestData(cls):
        call_command('initialiser', demo=True, verbosity=0)

    def connecter(self, nom):
        self.client.force_login(User.objects.get(username=nom))

    def note(self, statut, **filtres):
        return NoteFrais.objects.get(statut=statut, **filtres)

    def test_le_collaborateur_saisit_et_soumet_sa_note(self):
        self.connecter('logistique')
        serge = Tiers.objects.get(utilisateur__username='logistique')
        formulaire = self.client.get('/e/notes-frais/nouveau/').context['form']
        self.assertEqual(list(formulaire.fields['collaborateur'].queryset), [serge])         # il ne saisit que pour lui
        jour = f'{timezone.localdate():%Y-%m-%d}'
        self.client.post('/e/notes-frais/nouveau/', {'collaborateur': serge.pk, 'date': jour, 'objet': 'Taxi vers le port'})
        n = NoteFrais.objects.get(objet='Taxi vers le port')
        self.assertEqual((n.saisie_par.username, n.statut), ('logistique', 'BROUILLON'))
        transport = CategorieFrais.objects.get(code='TRANSPORT')
        self.client.post(f'/e/notes-frais/{n.pk}/lignes/depenses/ajouter/', {
            'depenses-date': jour, 'depenses-categorie': transport.pk, 'depenses-libelle': 'Taxi', 'depenses-devise': 'XOF',
            'depenses-montant_devise': '8000'})
        reponse = self.client.post(f'/e/notes-frais/{n.pk}/action/soumettre/', follow=True)
        self.assertContains(reponse, 'justificatif')                                         # refusée sans reçu
        self.client.post(f'/e/notes-frais/{n.pk}/pieces/ajouter/', {'fichier': SimpleUploadedFile('recu.pdf', b'x')})
        self.client.post(f'/e/notes-frais/{n.pk}/action/soumettre/')
        n.refresh_from_db()
        self.assertEqual((n.statut, n.total()), ('SOUMISE', 8000))
        self.assertEqual(self.client.get(f'/e/notes-frais/{n.pk}/modifier/').status_code, 302)      # soumise : plus modifiable
        fiche = self.client.get(f'/e/notes-frais/{n.pk}/')                                   # ses boutons suivent son statut
        self.assertNotContains(fiche, '>Soumettre</button>')
        self.assertContains(fiche, '>Reprendre en brouillon</button>')

    def test_le_responsable_approuve_a_l_ecran_mais_pas_l_interesse(self):
        n = self.note('SOUMISE')                                         # les fournitures d'Awa, à approuver par la direction
        self.connecter('collecte')
        self.assertNotContains(self.client.get(f'/e/notes-frais/{n.pk}/'), 'Approuver')
        self.assertEqual(self.client.post(f'/e/notes-frais/{n.pk}/action/approuver/').status_code, 403)
        self.connecter('dg')
        self.assertContains(self.client.get('/e/notes-frais/?statut=SOUMISE'), n.numero)
        self.assertContains(self.client.get(f'/e/notes-frais/{n.pk}/'), 'Approuver')
        # Retirer la note revient à son auteur, pas à celui qui l'approuve.
        self.assertNotContains(self.client.get(f'/e/notes-frais/{n.pk}/'), 'Reprendre en brouillon')
        self.assertEqual(self.client.post(f'/e/notes-frais/{n.pk}/action/reprendre/').status_code, 403)
        self.client.post(f'/e/notes-frais/{n.pk}/action/approuver/')
        n.refresh_from_db()
        self.assertEqual((n.statut, n.approbateur.username), ('APPROUVEE', 'dg'))

    def test_la_comptabilite_comptabilise_puis_rembourse(self):
        self.connecter('compta')
        formulaire = self.client.get('/e/notes-frais/nouveau/').context['form']
        self.assertEqual(formulaire.fields['collaborateur'].queryset.count(), 10)            # elle saisit pour les collaborateurs
        n = self.note('APPROUVEE')                                       # le carburant du camion : 60 000 F
        apercu = self.client.get(f'/e/notes-frais/{n.pk}/').context['apercu']
        self.assertEqual((apercu['debit'], apercu['credit'], apercu['equilibree']), (60000, 60000, True))
        self.client.post(f'/e/notes-frais/{n.pk}/action/comptabiliser/', {'date': ''})
        n.refresh_from_db()
        self.assertEqual((n.statut, n.ecriture.total()), ('COMPTABILISEE', 60000))
        # Écran 6.4 : deux collaborateurs attendent leur remboursement ; le reste de Serge est déjà en préparation.
        serge, ibrahim = Tiers.objects.get(nom='Serge Aka'), Tiers.objects.get(nom='Ibrahim Sanogo')
        brouillon = RemboursementFrais.objects.get(collaborateur=serge, statut='BROUILLON')
        page = self.client.get('/frais/a-rembourser/')
        self.assertEqual(sorted(a['collaborateur'].nom for a in page.context['attente']), ['Ibrahim Sanogo', 'Serge Aka'])
        self.assertContains(page, f'{brouillon.numero}</a> en préparation')
        mission = self.note('COMPTABILISEE', collaborateur=serge)
        self.assertNotContains(self.client.get(f'/e/notes-frais/{mission.pk}/'),
                               f'/e/remboursements-frais/nouveau/?collaborateur={serge.pk}')   # déjà en préparation
        self.client.post(f'/e/remboursements-frais/{brouillon.pk}/action/valider/')
        mission.refresh_from_db()
        self.assertEqual(mission.statut, 'REMBOURSEE')
        lettrages = list(LigneEcriture.objects.filter(compte__numero='4286', tiers=serge).values_list('lettrage', flat=True))
        self.assertEqual((len(lettrages), all(lettrages)), (3, True))                      # la dette et ses deux paiements
        # Ibrahim est payé en caisse, comme il le souhaite : de sa note à son remboursement.
        lien = f'/e/remboursements-frais/nouveau/?collaborateur={ibrahim.pk}'
        self.assertContains(self.client.get(f'/e/notes-frais/{n.pk}/'), lien)
        caisse = CompteTresorerie.objects.get(code='CAISSE')
        prepare = self.client.get(lien).context['form']
        self.assertEqual((prepare.initial['mode'], prepare.initial['compte_tresorerie']), ('CAISSE', caisse.pk))
        saisie = {'date': f'{timezone.localdate():%Y-%m-%d}', 'compte_tresorerie': caisse.pk, 'mode': 'CAISSE',
                  'reference': 'CAISSE-IBRAHIM'}
        self.client.post('/e/remboursements-frais/nouveau/', {**saisie, 'collaborateur': ibrahim.pk})
        r = RemboursementFrais.objects.get(reference='CAISSE-IBRAHIM')
        self.assertEqual([l.note for l in r.lignes.all()], [n])                              # sa note due est reprise
        # Le collaborateur corrigé sur le brouillon, les notes reprises changent avec lui : Serge n'a plus rien de dû.
        for collaborateur, notes in ((serge, []), (ibrahim, [n])):
            self.client.post(f'/e/remboursements-frais/{r.pk}/modifier/', {**saisie, 'collaborateur': collaborateur.pk})
            self.assertEqual([l.note for l in r.lignes.all()], notes)
        self.client.post(f'/e/remboursements-frais/{r.pk}/action/valider/')
        r.refresh_from_db()
        self.assertEqual((r.statut, [l.note.statut for l in r.lignes.all()]), ('VALIDE', ['REMBOURSEE']))

    def test_les_notes_et_les_fiches_sont_confidentielles(self):
        soumise, brouillon = self.note('SOUMISE'), self.note('BROUILLON')            # Awa ; Fatou
        self.connecter('labo')                                           # ni fiche, ni rôle concerné
        self.assertEqual([self.client.get(u).status_code for u in ('/e/notes-frais/', '/e/collaborateurs/',
                                                                   '/e/remboursements-frais/', '/frais/a-rembourser/')],
                         [403, 403, 403, 403])
        self.connecter('logistique')                                     # un collègue
        self.assertEqual((self.client.get(f'/e/notes-frais/{soumise.pk}/').status_code,
                          self.client.get('/e/collaborateurs/').status_code), (404, 403))
        self.assertEqual({n.collaborateur.nom for n in self.client.get('/e/notes-frais/').context['page_obj']}, {'Serge Aka'})
        self.connecter('compta')                                         # la comptabilité : à partir de l'approbation
        self.assertEqual(self.client.get(f'/e/notes-frais/{soumise.pk}/').status_code, 404)
        self.assertEqual(self.client.get(f'/e/notes-frais/{brouillon.pk}/').status_code, 200)       # sa propre note
        self.connecter('dg')                                             # la direction : sa ligne hiérarchique, sans les fiches
        self.assertEqual((self.client.get(f'/e/notes-frais/{soumise.pk}/').status_code,
                          self.client.get(f'/e/notes-frais/{brouillon.pk}/').status_code,
                          self.client.get('/e/collaborateurs/').status_code), (200, 404, 403))
        self.connecter('rh')                                             # le service RH voit tout
        self.assertEqual(self.client.get('/e/collaborateurs/').context['page_obj'].paginator.count, 10)   # dont la recrue du mois
        self.assertEqual(self.client.get('/e/notes-frais/').context['page_obj'].paginator.count, 7)
        # La fiche tient le compte du collaborateur (§ 8.5) : ce qui lui reste dû et ses écritures, lettrées une fois payées.
        # Sur le compte des frais : la note de Serge, payée en partie, reste due pour l'envoi express ; Awa a été remboursée
        # de sa tournée, et les frais de sa mission ont été imputés sur son avance.
        def frais(contexte):
            return [l for l in contexte['ecritures'] if l.compte.numero == '4286']
        fiches = {nom: self.client.get(f'/e/collaborateurs/{Tiers.objects.get(nom=nom).pk}/').context
                  for nom in ('Serge Aka', 'Awa Koné')}
        self.assertEqual({nom: (c['du'], len(frais(c)), all(l.lettrage for l in frais(c))) for nom, c in fiches.items()},
                         {'Serge Aka': (29997, 2, False), 'Awa Koné': (0, 4, True)})
        # Le même compte réunit salaires, avances de mission et acomptes : celui d'Awa porte l'avance de sa tournée en cours.
        en_cours = [l for l in fiches['Awa Koné']['ecritures'] if not l.lettrage]
        self.assertEqual([(l.compte.numero, l.debit) for l in en_cours], [('4211', 80000)])

    def test_le_controle_de_gestion_corrige_l_imputation_d_une_note_comptabilisee(self):
        self.connecter('controle')
        n = self.note('REMBOURSEE', mission__isnull=True)                # la tournée d'Awa, imputée à la collecte
        plein = n.depenses.get(categorie__code='CARBURANT')
        admin = CentreCout.objects.get(code='ADMIN')
        self.client.post(f'/e/notes-frais/{n.pk}/lignes/depenses/{plein.pk}/action/imputer/', {'centre_cout': admin.pk})
        analytique = EcritureAnalytique.objects.get(ligne=plein.ligne_comptable)
        self.assertEqual((analytique.centre_cout, analytique.activite), (admin, 'ADMINISTRATIF'))
        # Le brouillon d'un autre ne lui est pas visible, et il ne saisit pas de note sans fiche de salarié.
        self.assertEqual(self.client.get('/e/notes-frais/nouveau/').status_code, 403)

    def test_la_note_de_mission_au_port_de_la_demonstration(self):
        """La note de Serge : une dépense payée en euros, un reçu par dépense, remboursée en partie (§ 5.6)."""
        d = DepenseFrais.objects.select_related('note').get(devise='EUR')
        note = d.note
        self.assertEqual((note.objet, note.statut, d.montant_devise, d.taux_change, d.montant),
                         ('Mission au port d\'Abidjan — embarquement', 'COMPTABILISEE', D('45.73'), D('655.957'), 29997))
        self.assertFalse(PieceJointe.de(note).exists())                  # les reçus sont joints aux dépenses
        self.assertEqual([[p.libelle for p in PieceJointe.de(depense)] for depense in note.depenses.all()],
                         [['Reçu n° 1'], ['Reçu n° 2'], ['Reçu n° 3'], ['Reçu n° 4']])
        self.assertEqual([(l.remboursement.statut, l.montant) for l in note.lignes_remboursement.order_by('id')],
                         [('VALIDE', 82000), ('BROUILLON', 29997)])
        self.assertEqual(note.reste(), 29997)

    def test_l_accueil_rappelle_a_chacun_ses_notes_a_traiter(self):
        def taches(nom):
            self.connecter(nom)
            return {t[0]: t[1] for t in self.client.get('/').context['taches'] if 'frais' in t[0]}
        self.assertEqual(taches('dg'), {'Notes de frais à approuver': 1})
        self.assertEqual(taches('compta'), {'Notes de frais à comptabiliser': 1, 'Notes de frais à rembourser': 1})
        self.assertEqual(taches('logistique'), {'Notes de frais refusées à corriger': 1})
        self.assertEqual(taches('collecte'), {})                         # sa note soumise n'est pas à approuver par elle
        self.assertEqual(taches('production'), {})
