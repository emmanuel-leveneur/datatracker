/* Filtres par colonne à badges (liste, carte, calendrier) : partials/col_filter.html.

   Chaque filtre (.colf) porte des badges, un par terme, chacun avec un champ caché
   filter_<id>. Plusieurs termes d'une colonne se cumulent en OU côté serveur.
   - texte : la saisie filtre en direct (le champ visible s'appelle aussi filter_<id>),
     Entrée fige le terme en badge, Retour arrière dans un champ vide retire le dernier ;
   - choix (liste, booléen) : menu des valeurs non encore choisies, filtrable au clavier.

   Après chaque ajout ou retrait, l'événement « colf-change » part du champ visible
   (il remonte) : la liste le reçoit via hx-trigger, la carte et le calendrier l'écoutent.

   API (window.DTColFilters), où container est l'élément qui contient les filtres :
   getState / setState (recopie entre vues), clearAll, chips (résumé des filtres
   actifs), appendParams (paramètres d'URL, toutes valeurs comprises). */
(function () {
  'use strict';

  var menu = null;       // menu des choix, unique, rattaché à <body>
  var menuFor = null;    // filtre (.colf) pour lequel le menu est ouvert
  var activeIdx = -1;    // option surlignée au clavier

  function rootOf(el) { return el && el.closest ? el.closest('.colf') : null; }
  function inputOf(c) { return c.querySelector('.colf-input'); }
  function badgesOf(c) { return Array.prototype.slice.call(c.querySelectorAll('.colf-badge')); }
  function valuesOf(c) { return badgesOf(c).map(function (b) { return b.dataset.value; }); }
  function isChoice(c) { return c.dataset.kind === 'choice'; }
  function choicesOf(c) {
    if (!c._choices) {
      try { c._choices = JSON.parse(c.dataset.choices || '[]'); } catch (e) { c._choices = []; }
    }
    return c._choices;
  }
  function labelOf(c, value) {
    var ch = choicesOf(c).filter(function (x) { return x.value === value; })[0];
    return ch ? ch.label : value;
  }
  function filtersIn(container) {
    return container ? Array.prototype.slice.call(container.querySelectorAll('.colf')) : [];
  }

  function notify(c) {
    inputOf(c).dispatchEvent(new CustomEvent('colf-change', { bubbles: true }));
  }

  function makeBadge(c, value, label) {
    var badge = document.createElement('span');
    badge.className = 'colf-badge';
    badge.dataset.value = value;
    var text = document.createElement('span');
    text.className = 'colf-badge-label';
    text.textContent = label;
    text.title = label;
    var remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'colf-remove';
    remove.tabIndex = -1;
    remove.setAttribute('aria-label', 'Retirer « ' + label + ' »');
    remove.textContent = '×';
    var hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = 'filter_' + c.dataset.colId;
    hidden.value = value;
    badge.appendChild(text);
    badge.appendChild(remove);
    badge.appendChild(hidden);
    return badge;
  }

  function addValue(c, value, silent) {
    if (!value || valuesOf(c).indexOf(value) !== -1) return false;
    var label = isChoice(c) ? labelOf(c, value) : value;
    c.querySelector('.colf-box').insertBefore(makeBadge(c, value, label), inputOf(c));
    if (!silent) notify(c);
    return true;
  }

  function removeBadge(c, badge, silent) {
    if (!badge) return;
    badge.remove();
    if (!silent) notify(c);
    if (menuFor === c) renderMenu();
  }

  function clearFilter(c) {
    badgesOf(c).forEach(function (b) { b.remove(); });
    inputOf(c).value = '';
  }

  // ── Menu des choix ─────────────────────────────────────────────────────────
  function ensureMenu() {
    if (menu) return menu;
    menu = document.createElement('div');
    menu.className = 'colf-menu';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    // Garder le focus dans le champ pendant le clic sur une option
    menu.addEventListener('mousedown', function (e) { e.preventDefault(); });
    menu.addEventListener('click', function (e) {
      var opt = e.target.closest('.colf-option');
      if (opt && menuFor) pick(menuFor, opt.dataset.value);
    });
    document.body.appendChild(menu);
    return menu;
  }

  function availableChoices(c) {
    var chosen = valuesOf(c);
    var typed = inputOf(c).value.trim().toLowerCase();
    return choicesOf(c).filter(function (ch) {
      return chosen.indexOf(ch.value) === -1 && (!typed || ch.label.toLowerCase().indexOf(typed) !== -1);
    });
  }

  function renderMenu() {
    if (!menu || !menuFor) return;
    var items = availableChoices(menuFor);
    menu.innerHTML = '';
    if (!items.length) {
      var empty = document.createElement('div');
      empty.className = 'colf-option-empty';
      empty.textContent = choicesOf(menuFor).length && !inputOf(menuFor).value.trim()
        ? 'Toutes les valeurs sont choisies' : 'Aucune valeur';
      menu.appendChild(empty);
    }
    if (activeIdx >= items.length) activeIdx = items.length - 1;
    items.forEach(function (ch, i) {
      var opt = document.createElement('div');
      opt.className = 'colf-option' + (i === activeIdx ? ' is-active' : '');
      opt.setAttribute('role', 'option');
      opt.dataset.value = ch.value;
      opt.textContent = ch.label;
      menu.appendChild(opt);
    });
    positionMenu();
  }

  function positionMenu() {
    if (!menu || !menuFor) return;
    var r = menuFor.querySelector('.colf-box').getBoundingClientRect();
    menu.style.minWidth = r.width + 'px';
    menu.style.left = r.left + 'px';
    menu.style.top = (r.bottom + 2) + 'px';
    // Pas de place en dessous : ouvrir au-dessus
    var h = menu.offsetHeight;
    if (r.bottom + 2 + h > window.innerHeight && r.top - 2 - h > 0) {
      menu.style.top = (r.top - 2 - h) + 'px';
    }
  }

  function openMenu(c) {
    ensureMenu();
    if (menuFor && menuFor !== c) closeMenu();
    menuFor = c;
    activeIdx = -1;
    menu.hidden = false;
    inputOf(c).setAttribute('aria-expanded', 'true');
    renderMenu();
  }

  function closeMenu() {
    if (!menu || menu.hidden) return;
    menu.hidden = true;
    if (menuFor) inputOf(menuFor).setAttribute('aria-expanded', 'false');
    menuFor = null;
    activeIdx = -1;
  }

  function pick(c, value) {
    inputOf(c).value = '';
    addValue(c, value);
    activeIdx = -1;
    renderMenu();   // le menu reste ouvert pour en choisir d'autres
  }

  // ── Événements (délégués : valables pour tous les filtres de la page) ──────
  document.addEventListener('mousedown', function (e) {
    var remove = e.target.closest && e.target.closest('.colf-remove');
    if (remove) e.preventDefault();   // le focus reste où il est
  });

  // En capture : le filtre arrête la propagation du clic (pas de tri de la colonne)
  document.addEventListener('click', function (e) {
    var c = rootOf(e.target);
    if (!c) {
      if (menu && !menu.contains(e.target)) closeMenu();
      return;
    }
    var remove = e.target.closest('.colf-remove');
    if (remove) {
      removeBadge(c, remove.closest('.colf-badge'));
      return;
    }
    var input = inputOf(c);
    if (document.activeElement !== input) input.focus();
    if (isChoice(c)) openMenu(c);
  }, true);

  document.addEventListener('focusin', function (e) {
    var c = rootOf(e.target);
    if (c && e.target === inputOf(c) && isChoice(c)) openMenu(c);
    else if (menuFor && !rootOf(e.target)) closeMenu();
  });

  document.addEventListener('focusout', function (e) {
    var c = rootOf(e.target);
    if (!c || c !== menuFor) return;
    setTimeout(function () {
      if (menuFor === c && document.activeElement !== inputOf(c)) closeMenu();
    }, 0);
  });

  document.addEventListener('input', function (e) {
    var c = rootOf(e.target);
    if (c && isChoice(c) && e.target === inputOf(c)) {
      if (menuFor !== c) openMenu(c);
      activeIdx = 0;
      renderMenu();
    }
  });

  document.addEventListener('keydown', function (e) {
    var c = rootOf(e.target);
    if (!c || e.target !== inputOf(c)) return;
    var input = e.target;

    if (e.key === 'Backspace' && !input.value) {
      var badges = badgesOf(c);
      if (badges.length) {
        e.preventDefault();
        removeBadge(c, badges[badges.length - 1]);
      }
      return;
    }

    if (!isChoice(c)) {
      if (e.key === 'Enter') {
        e.preventDefault();
        var term = input.value.trim();
        if (!term) return;
        input.value = '';
        if (!addValue(c, term)) notify(c);   // déjà présent : le champ vidé suffit à rafraîchir
      }
      return;
    }

    if (e.key === 'Escape') {
      if (menuFor === c) { e.preventDefault(); closeMenu(); }
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (menuFor !== c) openMenu(c);
      var n = availableChoices(c).length;
      if (!n) return;
      activeIdx = e.key === 'ArrowDown' ? (activeIdx + 1) % n : (activeIdx <= 0 ? n - 1 : activeIdx - 1);
      renderMenu();
      var active = menu.querySelector('.is-active');
      if (active) active.scrollIntoView({ block: 'nearest' });
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      if (menuFor !== c) { openMenu(c); return; }
      var items = availableChoices(c);
      var chosen = items[activeIdx >= 0 ? activeIdx : 0];
      if (chosen && (activeIdx >= 0 || input.value.trim())) pick(c, chosen.value);
    }
  });

  window.addEventListener('scroll', function (e) {
    if (menu && e.target instanceof Node && menu.contains(e.target)) return;
    closeMenu();
  }, true);
  window.addEventListener('resize', closeMenu);

  // ── API ────────────────────────────────────────────────────────────────────
  window.DTColFilters = {
    // { colId: { values: [...], text: '...' } } pour les filtres du conteneur
    getState: function (container) {
      var state = {};
      filtersIn(container).forEach(function (c) {
        state[c.dataset.colId] = { values: valuesOf(c), text: isChoice(c) ? '' : inputOf(c).value };
      });
      return state;
    },
    // Remplace les filtres du conteneur (sans événement) ; colonnes absentes = vidées
    setState: function (container, state) {
      filtersIn(container).forEach(function (c) {
        var st = (state || {})[c.dataset.colId] || { values: [], text: '' };
        clearFilter(c);
        st.values.forEach(function (v) { addValue(c, v, true); });
        if (!isChoice(c)) inputOf(c).value = st.text || '';
      });
    },
    // Vide tous les filtres du conteneur (sans événement)
    clearAll: function (container) {
      filtersIn(container).forEach(clearFilter);
      closeMenu();
    },
    // Filtres actifs : [{ name, label, remove() }], un par badge et par saisie en cours
    chips: function (container) {
      var chips = [];
      filtersIn(container).forEach(function (c) {
        var name = c.dataset.colName;
        badgesOf(c).forEach(function (b) {
          chips.push({
            name: name,
            label: b.querySelector('.colf-badge-label').textContent,
            remove: function () { removeBadge(c, b); },
          });
        });
        var input = inputOf(c);
        if (!isChoice(c) && input.value.trim()) {
          chips.push({
            name: name,
            label: input.value,
            remove: function () {
              input.value = '';
              input.dispatchEvent(new Event('input', { bubbles: true }));
            },
          });
        }
      });
      return chips;
    },
    // Ajoute les filtres du conteneur à un URLSearchParams (toutes les valeurs)
    appendParams: function (container, params) {
      if (!container) return params;
      container.querySelectorAll('[name^="filter_"]').forEach(function (el) {
        if (el.value) params.append(el.name, el.value);
      });
      return params;
    },
  };
})();
