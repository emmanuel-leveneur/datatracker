/* Descriptions de colonnes : bulle d'aide (ⓘ) et champ de saisie repliable.
 *
 * Bulle : tout bouton `.dt-col-help[data-col-help]` affiche son texte au survol, au
 * focus clavier ou au toucher (le tap épingle la bulle, un second tap ou Échap la ferme).
 * Délégation sur document : fonctionne aussi pour le contenu injecté par htmx (fiche
 * détail, formulaires). La bulle est ajoutée à <body> pour ne pas polluer le texte des
 * en-têtes de tableau (lu par DataTables pour les exports et le menu « Colonnes »).
 *
 * Formulaires de table : `toggleColumnDescription(btn)` déplie/replie le champ
 * `col_descriptions` de la ligne, avec un compteur de caractères.
 */
(function () {
  'use strict';

  var tip = null;
  var current = null;   // bouton dont la bulle est affichée
  var pinned = false;   // ouverte par clic/tap : ne se ferme pas au mouseleave

  function ensureTip() {
    if (tip) return tip;
    tip = document.createElement('div');
    tip.id = 'dt-col-help-tip';
    tip.className = 'dt-col-help-tip';
    tip.setAttribute('role', 'tooltip');
    tip.hidden = true;
    document.body.appendChild(tip);
    return tip;
  }

  function position(btn) {
    var r = btn.getBoundingClientRect();
    var t = ensureTip();
    var margin = 8;
    t.style.left = '0px';
    t.style.top = '0px';
    var w = t.offsetWidth;
    var h = t.offsetHeight;
    var left = Math.min(Math.max(margin, r.left + r.width / 2 - w / 2), window.innerWidth - w - margin);
    var top = r.bottom + 6;
    if (top + h > window.innerHeight - margin && r.top - h - 6 > margin) top = r.top - h - 6;
    t.style.left = left + 'px';
    t.style.top = top + 'px';
  }

  function show(btn, pin) {
    var text = btn.getAttribute('data-col-help');
    if (!text) return;
    if (current && current !== btn) hide();
    var t = ensureTip();
    t.textContent = text;
    t.hidden = false;
    current = btn;
    pinned = !!pin;
    btn.setAttribute('aria-describedby', t.id);
    btn.setAttribute('aria-expanded', 'true');
    position(btn);
  }

  function hide() {
    if (!current) return;
    current.removeAttribute('aria-describedby');
    current.setAttribute('aria-expanded', 'false');
    if (tip) tip.hidden = true;
    current = null;
    pinned = false;
  }

  function helpButton(target) {
    return target && target.closest ? target.closest('.dt-col-help[data-col-help]') : null;
  }

  // Capture : passe avant le onclick du <th> (tri) pour ne pas déclencher de tri
  document.addEventListener('click', function (e) {
    var btn = helpButton(e.target);
    if (btn) {
      e.preventDefault();
      e.stopPropagation();
      if (current === btn && pinned) hide();
      else show(btn, true);
      return;
    }
    if (current && !(tip && tip.contains(e.target))) hide();
  }, true);

  document.addEventListener('mouseover', function (e) {
    var btn = helpButton(e.target);
    if (btn && !pinned) show(btn, false);
  });

  document.addEventListener('mouseout', function (e) {
    var btn = helpButton(e.target);
    if (btn && btn === current && !pinned && !btn.contains(e.relatedTarget)) hide();
  });

  document.addEventListener('focusin', function (e) {
    var btn = helpButton(e.target);
    if (btn && !pinned) show(btn, false);
  });

  document.addEventListener('focusout', function (e) {
    var btn = helpButton(e.target);
    if (btn && btn === current) hide();
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && current) hide();
  });

  // Défilement ou redimensionnement : la position fixe deviendrait fausse
  window.addEventListener('scroll', hide, true);
  window.addEventListener('resize', hide);

  // Contenu htmx remplacé : le bouton d'origine peut avoir disparu
  document.addEventListener('htmx:beforeSwap', hide);

  // Aide tronquée à 2 lignes sous un libellé de formulaire : clic pour tout lire
  document.addEventListener('click', function (e) {
    var hint = e.target && e.target.closest ? e.target.closest('.dt-col-hint') : null;
    if (hint) hint.classList.toggle('is-expanded');
  });

  // ── Champ description dans les formulaires de création/modification de table ──
  function updateCounter(input) {
    var row = input.closest('.col-row');
    var counter = row && row.querySelector('.col-desc-counter');
    if (counter) counter.textContent = input.value.length + '/' + input.maxLength;
  }

  function syncToggleLabel(row) {
    var btn = row.querySelector('.col-desc-toggle');
    var field = row.querySelector('.col-desc-field');
    var input = row.querySelector('input[name="col_descriptions"]');
    if (!btn || !field || !input) return;
    var open = !field.classList.contains('hidden');
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    btn.textContent = open ? '− Description' : (input.value.trim() ? '✓ Description' : '+ Description');
  }

  window.toggleColumnDescription = function (btn) {
    var row = btn.closest('.col-row');
    var field = row.querySelector('.col-desc-field');
    var input = row.querySelector('input[name="col_descriptions"]');
    field.classList.toggle('hidden');
    if (!field.classList.contains('hidden')) {
      updateCounter(input);
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    }
    syncToggleLabel(row);
  };

  document.addEventListener('input', function (e) {
    if (e.target && e.target.name === 'col_descriptions') updateCounter(e.target);
  });

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.col-row').forEach(function (row) {
      var input = row.querySelector('input[name="col_descriptions"]');
      if (input) updateCounter(input);
      syncToggleLabel(row);
    });
  });

  window.DTColumnHelp = { show: show, hide: hide };
})();
