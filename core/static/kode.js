/* ERP KODE — script d'appoint du cadre de l'écran.
   Sans lui, tout reste utilisable : des liens, des formulaires et des <details>. Il n'ajoute que du confort —
   un bloc par comportement, à l'écoute du document. Aucune dépendance. */
(function () {
  'use strict';

  var corps = document.body;
  var PETIT = window.matchMedia('(max-width:900px)');          // en deçà, le menu des modules est un tiroir

  function tous(selecteur, racine) {
    return Array.prototype.slice.call((racine || document).querySelectorAll(selecteur));
  }

  /* ---------------------------------------------------------------------------------------------------------
     Le menu des modules : sur grand écran il se replie en un rail d'icônes, et le navigateur s'en souvient
     (témoin `kode_menu`, que le serveur lit pour rendre la page déjà repliée) ; sur petit écran c'est un
     tiroir, fermé à chaque page. */
  var menu = document.querySelector('nav.menu');
  var bascule = document.querySelector('.haut .bascule');

  function direLEtatDuMenu() {
    var deploye = PETIT.matches ? corps.classList.contains('menu-ouvert') : !corps.classList.contains('menu-replie');
    bascule.setAttribute('aria-expanded', deploye ? 'true' : 'false');
  }

  function fermerLeTiroir() {
    if (!corps.classList.contains('menu-ouvert')) return false;
    corps.classList.remove('menu-ouvert');
    direLEtatDuMenu();
    return true;
  }

  bascule.addEventListener('click', function () {
    if (PETIT.matches) {
      corps.classList.toggle('menu-ouvert');
    } else {
      var replie = corps.classList.toggle('menu-replie');
      document.cookie = 'kode_menu=' + (replie ? 'replie;max-age=31536000' : ';max-age=0') + ';path=/;samesite=lax';
    }
    direLEtatDuMenu();
  });
  PETIT.addEventListener('change', function () {
    corps.classList.remove('menu-ouvert');
    direLEtatDuMenu();
  });
  direLEtatDuMenu();

  /* ---------------------------------------------------------------------------------------------------------
     La recherche du menu : sans tenir compte des accents, de la casse ni des espaces ; ce qu'on saisit est un
     texte, jamais un motif. Le nom d'un groupe montre tous ses écrans. Entrée ouvre le premier écran trouvé,
     Échap efface la recherche ; le menu revient alors comme il était. */
  var cherche = menu.querySelector('.cherche-menu');

  function simple(texte) {
    // sans les accents (signes combinants, U+0300 à U+036F), l'apostrophe typographique ramenée à celle du clavier
    return texte.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[\u2019\u02bc]/g, "'").toLowerCase()
      .replace(/\s+/g, ' ').trim();
  }

  var groupes = tous('details.groupe', menu);
  var ouvertsAvant = null;                                      // les groupes ouverts avant la recherche
  var aucun = document.createElement('p');
  aucun.className = 'aucun';
  aucun.hidden = true;
  aucun.textContent = 'Aucun écran ne porte ce nom.';
  menu.appendChild(aucun);

  var chercher = function () {
    var mots = simple(cherche.value);
    if (!mots) {
      if (ouvertsAvant) {
        groupes.forEach(function (groupe, i) {
          groupe.hidden = false;
          groupe.open = ouvertsAvant[i];
          tous('a.item', groupe).forEach(function (ecran) { ecran.hidden = false; });
        });
        ouvertsAvant = null;
      }
      aucun.hidden = true;
      return;
    }
    if (!ouvertsAvant) ouvertsAvant = groupes.map(function (groupe) { return groupe.open; });
    var trouves = 0;
    groupes.forEach(function (groupe) {
      var entier = simple(groupe.querySelector('summary').textContent).indexOf(mots) >= 0;
      var vus = 0;
      tous('a.item', groupe).forEach(function (ecran) {
        var vu = entier || simple(ecran.textContent).indexOf(mots) >= 0;
        ecran.hidden = !vu;
        if (vu) vus += 1;
      });
      groupe.hidden = !vus;
      groupe.open = vus > 0;
      trouves += vus;
    });
    aucun.hidden = trouves > 0;
  };

  cherche.addEventListener('input', chercher);
  cherche.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') {
      var premier = menu.querySelector('details.groupe:not([hidden]) a.item:not([hidden])');
      if (simple(cherche.value) && premier) {
        e.preventDefault();
        window.location.href = premier.href;
      }
    } else if (e.key === 'Escape' && cherche.value) {
      e.preventDefault();
      e.stopPropagation();                                      // Échap efface d'abord la recherche
      cherche.value = '';
      chercher();
    }
  });

  /* ---------------------------------------------------------------------------------------------------------
     Un menu « distant » demande son contenu au serveur à chaque ouverture (favoris, filtres) : les pages ne
     paient rien pour lui. Une réponse qui n'est pas le fragment attendu — panne, ou session finie et renvoi
     vers la connexion — n'entre jamais dans la page ; si deux demandes se croisent, seule la dernière compte. */
  function charger(distant) {
    var cible = distant.querySelector('.distant');
    var tour = distant.kodeTour = (distant.kodeTour || 0) + 1;  // seule la dernière demande compte
    cible.setAttribute('aria-busy', 'true');
    fetch(distant.getAttribute('data-distant'), { credentials: 'same-origin' })
      .then(function (reponse) {
        if (!reponse.ok || reponse.redirected) throw new Error('fragment indisponible');
        return reponse.text();
      })
      .then(function (fragment) {
        if (tour === distant.kodeTour) cible.innerHTML = fragment;
      })
      .catch(function () {
        if (tour !== distant.kodeTour) return;
        var panne = document.createElement('p');
        panne.className = 'vide';
        panne.textContent = 'Liste indisponible pour le moment.';
        cible.textContent = '';
        cible.appendChild(panne);
      })
      .then(function () {
        if (tour === distant.kodeTour) cible.removeAttribute('aria-busy');
      });
  }

  document.addEventListener('toggle', function (e) {            // « toggle » ne remonte pas : on l'écoute en capture
    var ouvert = e.target;
    if (ouvert.matches('details[data-distant]') && ouvert.open) charger(ouvert);
  }, true);

  /* ---------------------------------------------------------------------------------------------------------
     Le clic droit sur un onglet : actualiser son écran, fermer celui-ci, les autres, ou tous. Les fermetures
     passent par le formulaire de la barre d'onglets, celui des croix. */
  var commande = document.getElementById('onglets-commande');
  var contextuel = null;
  var origine = null;                                           // le lien de l'onglet d'où l'on vient

  function retirerLeMenuContextuel(reprendre) {
    if (!contextuel) return false;
    contextuel.remove();
    contextuel = null;
    if (reprendre) origine.focus();
    origine = null;
    return true;
  }

  function fermerDesOnglets(nom, valeur) {
    var champ = document.createElement('input');
    champ.type = 'hidden';
    champ.name = nom;
    champ.value = valeur;
    commande.appendChild(champ);
    commande.submit();
  }

  function actualiser(onglet) {                                 // l'onglet courant : la page, telle quelle
    if (onglet.classList.contains('courant')) window.location.reload();
    else window.location.assign(onglet.querySelector('a').href);
  }

  document.addEventListener('contextmenu', function (e) {
    var onglet = e.target.closest('nav.onglets .onglet');
    retirerLeMenuContextuel(false);
    if (!onglet) return;
    e.preventDefault();
    var cle = onglet.getAttribute('data-cle');
    contextuel = document.createElement('div');
    contextuel.className = 'menu-contextuel';
    contextuel.setAttribute('role', 'menu');
    contextuel.setAttribute('aria-label', 'Onglet ' + onglet.getAttribute('title'));
    [['Actualiser', function () { actualiser(onglet); }],
     ['Fermer', function () { fermerDesOnglets('cle', cle); }],
     ['Fermer les autres', function () { fermerDesOnglets('autres', cle); }],
     ['Tout fermer', function () { fermerDesOnglets('tous', '1'); }]].forEach(function (c) {
      var bouton = document.createElement('button');
      bouton.type = 'button';
      bouton.setAttribute('role', 'menuitem');
      bouton.textContent = c[0];
      bouton.addEventListener('click', c[1]);
      contextuel.appendChild(bouton);
    });
    corps.appendChild(contextuel);
    // sous le pointeur, sans sortir de l'écran par la droite ; les onglets sont en haut : dessous, la place est là
    contextuel.style.left = Math.min(e.clientX, window.innerWidth - contextuel.offsetWidth - 8) + 'px';
    contextuel.style.top = e.clientY + 'px';
    origine = onglet.querySelector('a');
    contextuel.addEventListener('keydown', function (touche) {
      var boutons = tous('button', contextuel);
      var i = boutons.indexOf(document.activeElement);
      if (touche.key === 'ArrowDown' || touche.key === 'ArrowUp') {
        touche.preventDefault();
        boutons[(i + (touche.key === 'ArrowDown' ? 1 : boutons.length - 1)) % boutons.length].focus();
      } else if (touche.key === 'Tab') {
        touche.preventDefault();
        retirerLeMenuContextuel(true);
      }
    });
    contextuel.querySelector('button').focus();
  });
  window.addEventListener('resize', function () { retirerLeMenuContextuel(false); });
  window.addEventListener('scroll', function () { retirerLeMenuContextuel(false); }, true);

  /* ---------------------------------------------------------------------------------------------------------
     Les menus déroulants et les panneaux de saisie (<details>), le menu d'un onglet, le tiroir : un clic
     ailleurs ferme ce qui est ouvert — un seul menu ouvert à la fois, donc ; Échap aussi, et rend le clavier
     à l'endroit d'où l'on venait. */
  var VOLANTS = 'details.deroulant, details.saisie';

  document.addEventListener('click', function (e) {
    retirerLeMenuContextuel(false);                             // une commande du menu a déjà agi : il s'efface aussi
    tous(VOLANTS).forEach(function (volant) {
      if (volant.open && !volant.contains(e.target)) volant.open = false;
    });
    if (!menu.contains(e.target) && !bascule.contains(e.target)) fermerLeTiroir();
  });

  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (retirerLeMenuContextuel(true)) return;
    tous(VOLANTS).forEach(function (volant) {
      if (!volant.open) return;
      var dedans = volant.contains(document.activeElement);
      volant.open = false;
      if (dedans) volant.querySelector('summary').focus();
    });
    if (fermerLeTiroir()) bascule.focus();
  });

  /* ---------------------------------------------------------------------------------------------------------
     Les volets de la fiche (lignes, pièces jointes, historique…) deviennent des onglets dès qu'il y en a
     plusieurs. Le volet choisi est retenu par écran, le temps de la session du navigateur : après l'ajout
     d'une ligne, on retrouve le volet où l'on travaillait. À l'impression, tous les volets reviennent l'un
     sous l'autre (feuille de style). */
  var feuillets = tous('.page section.feuillet[data-titre]');

  if (feuillets.length > 1) {
    var cleDuVolet = 'kode.volet:' + window.location.pathname.replace(/\d+\/$/, '');
    var barre = document.createElement('div');
    barre.className = 'volets';
    barre.setAttribute('role', 'tablist');
    barre.setAttribute('aria-label', 'Volets de la fiche');
    var volets = feuillets.map(function (feuillet, i) {
      var volet = document.createElement('button');
      var titre = document.createElement('span');
      volet.type = 'button';
      volet.id = 'volet-' + (i + 1);
      volet.setAttribute('role', 'tab');
      titre.className = 'titre';
      titre.textContent = feuillet.getAttribute('data-titre');
      volet.appendChild(titre);
      if (feuillet.hasAttribute('data-nombre')) {
        var nombre = document.createElement('span');
        nombre.className = 'nombre';
        nombre.textContent = ' (' + feuillet.getAttribute('data-nombre') + ')';
        volet.appendChild(nombre);
      }
      feuillet.id = 'feuillet-' + (i + 1);
      feuillet.setAttribute('role', 'tabpanel');
      feuillet.setAttribute('aria-labelledby', volet.id);
      feuillet.classList.add('en-onglet');
      volet.setAttribute('aria-controls', feuillet.id);
      barre.appendChild(volet);
      return volet;
    });
    feuillets[0].parentNode.insertBefore(barre, feuillets[0]);

    var choisir = function (i) {
      volets.forEach(function (volet, j) {
        volet.setAttribute('aria-selected', j === i ? 'true' : 'false');
        volet.tabIndex = j === i ? 0 : -1;
        feuillets[j].hidden = j !== i;
      });
      try {
        window.sessionStorage.setItem(cleDuVolet, feuillets[i].getAttribute('data-titre'));
      } catch (refus) { /* stockage refusé par le navigateur : le volet n'est pas retenu, rien d'autre */ }
    };

    barre.addEventListener('click', function (e) {
      var volet = e.target.closest('[role=tab]');
      if (volet) choisir(volets.indexOf(volet));
    });
    barre.addEventListener('keydown', function (e) {
      var i = volets.indexOf(document.activeElement);
      var n = volets.length;
      var j;
      if (e.key === 'ArrowRight') j = (i + 1) % n;
      else if (e.key === 'ArrowLeft') j = (i + n - 1) % n;
      else if (e.key === 'Home') j = 0;
      else if (e.key === 'End') j = n - 1;
      else return;
      e.preventDefault();
      choisir(j);
      volets[j].focus();
    });

    var depart = 0;
    var retenu = null;
    try {
      retenu = window.sessionStorage.getItem(cleDuVolet);
    } catch (refus) { /* stockage refusé : on part du premier volet */ }
    feuillets.forEach(function (feuillet, i) {
      if (feuillet.getAttribute('data-titre') === retenu) depart = i;
    });
    choisir(depart);
  }

  /* ---------------------------------------------------------------------------------------------------------
     La saisie d'une fiche : avertir avant de quitter une saisie modifiée — ou refusée, car elle non plus n'est
     pas enregistrée ; Ctrl+S (⌘S) enregistre, par le bouton de la barre : les champs obligatoires sont
     contrôlés comme au clic. */
  var saisie = document.querySelector('form.fiche-saisie');

  if (saisie) {
    var modifiee = !!saisie.querySelector('.errorlist');
    saisie.addEventListener('input', function () { modifiee = true; });
    saisie.addEventListener('submit', function () { modifiee = false; });
    window.addEventListener('beforeunload', function (e) {
      if (!modifiee) return;
      e.preventDefault();
      e.returnValue = '';
    });
    document.addEventListener('keydown', function (e) {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== 's') return;
      e.preventDefault();
      saisie.querySelector('.barre-outils button').click();
    });
  }
})();
