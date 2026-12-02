"""§ 5.6.2 — justificatifs par ligne : un fichier joint à chaque dépense de la note de frais."""
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import ErreurMetier, Historique, Parametre, PieceJointe, Tiers
from frais import services as s
from frais.models import NoteFrais
from frais.tests import J, Base


def joindre(objet, nom='recu.pdf'):
    return PieceJointe.objects.create(objet_type=objet._meta.label, objet_id=objet.pk, libelle=nom,
                                      fichier=SimpleUploadedFile(nom, b'%PDF-1.4'))


class Soumission(Base):
    """Le contrôle à la soumission compte les justificatifs de la note et ceux de ses dépenses."""

    def test_les_justificatifs_des_depenses_comptent_pour_la_soumission(self):
        n = self.note()
        with self.assertRaisesMessage(ErreurMetier, 'Joignez au moins 1 justificatif(s) à la note ou à ses dépenses avant '
                                                    'de la soumettre.'):
            s.soumettre(n, self.koffi.utilisateur)
        joindre(n.depenses.get())
        s.soumettre(n, self.koffi.utilisateur)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'SOUMISE')

    def test_le_parametre_exige_un_justificatif_par_depense(self):
        self.assertEqual(Parametre.objects.get(cle='NDF_JUSTIFICATIF_PAR_LIGNE').valeur, 'NON')
        Parametre.objects.filter(cle='NDF_JUSTIFICATIF_PAR_LIGNE').update(valeur='OUI')
        n = self.justifier(self.note({'categorie': self.carburant, 'montant': 30000, 'libelle': 'Plein'},
                                     {'categorie': self.hebergement, 'montant': 59000, 'libelle': 'Hôtel'}))
        plein, hotel = n.depenses.order_by('id')
        joindre(plein)
        with self.assertRaisesMessage(ErreurMetier, 'Joignez le justificatif de chaque dépense avant de soumettre la note. '
                                                    'Sans justificatif : « Hôtel ».'):
            s.soumettre(n, self.koffi.utilisateur)
        joindre(hotel)
        s.soumettre(n, self.koffi.utilisateur)
        self.assertEqual(NoteFrais.objects.get(pk=n.pk).statut, 'SOUMISE')


class Ecrans(Base):
    """La dépense se saisit avec son justificatif ; il se télécharge par qui voit la note."""

    def setUp(self):
        self.client.force_login(self.koffi.utilisateur)

    def saisie(self, fichier, prefixe='depenses-'):
        champs = {'date': f'{J:%Y-%m-%d}', 'categorie': self.carburant.pk, 'libelle': 'Taxi', 'devise': 'XOF',
                  'montant_devise': '5000', 'taux_change': '', 'tva': '', 'justificatif': 'Reçu n° 7', 'centre_cout': '',
                  'zone': '', 'campagne': '', 'piece': fichier}
        return {prefixe + champ: valeur for champ, valeur in champs.items()}

    def test_la_depense_se_saisit_avec_son_justificatif(self):
        n = self.note()
        fiche = f'/e/notes-frais/{n.pk}/'
        page = self.client.get(fiche)
        formulaire = page.context['tableaux'][0]['form']
        self.assertEqual((formulaire.fields['justificatif'].label, formulaire.fields['piece'].label),
                         ('N° du justificatif', 'Justificatif'))
        self.assertContains(page, f'enctype="multipart/form-data" action="/e/notes-frais/{n.pk}/lignes/depenses/ajouter/"')
        reponse = self.client.post(f'{fiche}lignes/depenses/ajouter/', self.saisie(SimpleUploadedFile('taxi.pdf', b'%PDF-1.4')))
        self.assertRedirects(reponse, fiche, fetch_redirect_response=False)
        taxi = n.depenses.get(libelle='Taxi')
        piece = PieceJointe.de(taxi).get()
        self.assertEqual((piece.libelle, piece.auteur), ('taxi.pdf', self.koffi.utilisateur))
        self.assertTrue(Historique.objects.filter(objet_type='Note de frais', objet_id=str(n.pk),
                                                  action='Pièce jointe ajoutée').exists())
        self.assertContains(self.client.get(fiche), f'<a href="/pieces/{piece.pk}/">taxi.pdf</a>')

    def test_le_tableau_des_depenses_prend_des_en_tetes_courts(self):
        """Treize colonnes : avec les libellés complets du formulaire, le tableau des dépenses débordait de l'écran, même
        en 1920 pixels. Ses en-têtes prennent une forme courte ; le formulaire garde les libellés complets."""
        tableau = self.client.get(f'/e/notes-frais/{self.note().pk}/').context['tableaux'][0]
        self.assertEqual(tableau['entetes'][4:8], ['Montant payé', 'Devise', 'Cours', 'Contre-valeur'])
        self.assertEqual((tableau['form'].fields['montant_devise'].label, tableau['form'].fields['taux_change'].label),
                         ('Montant payé (TTC, devise de la dépense)', 'Cours (devise de la société pour 1 unité)'))

    def test_un_justificatif_refuse_ne_cree_pas_la_depense(self):
        n = self.note()
        reponse = self.client.post(f'/e/notes-frais/{n.pk}/lignes/depenses/ajouter/',
                                   self.saisie(SimpleUploadedFile('taxi.exe', b'MZ')))
        self.assertFalse(n.depenses.filter(libelle='Taxi').exists())
        self.assertIn('Justificatif : Format non accepté. Formats autorisés : pdf, jpg, jpeg, png, doc, docx, xls, xlsx, csv.',
                      [str(m) for m in get_messages(reponse.wsgi_request)])

    def test_la_modification_d_une_depense_joint_un_justificatif(self):
        n = self.note()
        depense = n.depenses.get()
        adresse = f'/e/notes-frais/{n.pk}/lignes/depenses/{depense.pk}/modifier/'
        self.assertContains(self.client.get(adresse), 'enctype="multipart/form-data"')
        reponse = self.client.post(adresse, self.saisie(SimpleUploadedFile('hotel.pdf', b'%PDF-1.4'), prefixe=''))
        self.assertRedirects(reponse, f'/e/notes-frais/{n.pk}/', fetch_redirect_response=False)
        self.assertEqual([p.libelle for p in PieceJointe.de(depense)], ['hotel.pdf'])

    def test_un_nom_de_fichier_trop_long_est_raccourci(self):
        """Le nom du fichier sert de libellé à la pièce, limité à 120 caractères : un nom plus long est raccourci, et la
        dépense comme la pièce de la note sont enregistrées."""
        n = self.note()
        nom = 'facture-' + 'x' * 140 + '.pdf'
        self.client.post(f'/e/notes-frais/{n.pk}/lignes/depenses/ajouter/', self.saisie(SimpleUploadedFile(nom, b'%PDF-1.4')))
        self.client.post(f'/e/notes-frais/{n.pk}/pieces/ajouter/', {'fichier': SimpleUploadedFile(nom, b'%PDF-1.4')})
        taxi = n.depenses.get(libelle='Taxi')
        self.assertEqual([len(p.libelle) for p in (PieceJointe.de(taxi).get(), PieceJointe.de(n).get())], [120, 120])

    def test_le_justificatif_d_une_depense_suit_la_confidentialite_de_la_note(self):
        n = self.justifier(self.note())
        piece = joindre(n.depenses.get())
        adresse = f'/pieces/{piece.pk}/'
        self.assertEqual(self.client.get(adresse).status_code, 200)
        awa = Tiers.objects.create(type='SALARIE', nom='Awa Koné', utilisateur=User.objects.create_user('awa'))
        self.client.force_login(awa.utilisateur)                          # une collègue sans lien avec Koffi
        self.assertEqual(self.client.get(adresse).status_code, 403)
        self.client.force_login(self.chef.utilisateur)                    # son responsable : une fois la note soumise
        self.assertEqual(self.client.get(adresse).status_code, 403)
        s.soumettre(n, self.koffi.utilisateur)
        self.assertEqual(self.client.get(adresse).status_code, 200)

    def test_retirer_une_depense_retire_ses_justificatifs(self):
        n = self.note()
        depense = n.depenses.get()
        joindre(depense)
        self.client.post(f'/e/notes-frais/{n.pk}/lignes/depenses/{depense.pk}/supprimer/')
        self.assertFalse(n.depenses.exists())
        self.assertFalse(PieceJointe.objects.filter(objet_type='frais.DepenseFrais', objet_id=depense.pk).exists())
