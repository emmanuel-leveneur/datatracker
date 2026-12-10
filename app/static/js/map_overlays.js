/*
 * Couches « Zones protégées » de la carte : espaces protégés et inventaires de
 * La Réunion (INPN / OFB), lus dans des fichiers GeoJSON locaux (app/static/geo/inpn/,
 * produits par scripts/import_zones_protegees.py). Aucun appel à un service externe.
 *
 * Utilisation (après création de la carte et de son L.control.layers) :
 *     DTMapOverlays.attach(map, layersControl, { version: '...', toggleButton: el });
 *
 * Ajouter une couche = ajouter une entrée à OVERLAYS ci-dessous.
 *   id       identifiant stable (sert à la mémorisation dans le navigateur)
 *   label    libellé affiché à l'utilisateur
 *   file     fichier GeoJSON de app/static/geo/inpn/, sans extension
 *   filter   optionnel : ne garder que les zones dont les propriétés ont ces valeurs
 *   opacity  opacité par défaut du remplissage (0 à 1)
 *   color    couleur des zones (et de la pastille du sélecteur et de la légende)
 *   visible  affichée par défaut à la première visite (false pour toutes)
 */
(function (global) {
  'use strict';

  var OVERLAYS = [
    // ── Protections réglementaires ─────────────────────────────────────────
    { id: 'parc_coeur', label: 'Parc national – cœur', file: 'parcs_nationaux',
      filter: { zone: 'coeur' }, opacity: 0.4, color: '#5b6331', visible: false },
    { id: 'parc_adhesion', label: 'Parc national – aire d’adhésion', file: 'parcs_nationaux',
      filter: { zone: 'aire adhesion' }, opacity: 0.3, color: '#a3b01f', visible: false },
    { id: 'rnn', label: 'Réserves naturelles nationales', file: 'reserves_naturelles_nationales',
      opacity: 0.4, color: '#a80084', visible: false },
    { id: 'reserves_bio', label: 'Réserves biologiques', file: 'reserves_biologiques',
      opacity: 0.4, color: '#980c10', visible: false },
    { id: 'appb', label: 'Arrêtés de protection de biotope (APPB)', file: 'arretes_protection_biotope',
      opacity: 0.4, color: '#ff7800', visible: false },
    { id: 'conservatoire_littoral', label: 'Terrains du Conservatoire du littoral', file: 'conservatoire_littoral',
      opacity: 0.4, color: '#004da8', visible: false },
    { id: 'unesco', label: 'Patrimoine mondial UNESCO (Pitons, cirques et remparts)', file: 'patrimoine_mondial_unesco',
      opacity: 0.3, color: '#6b6b6b', visible: false },
    // ── Inventaires (pas de protection réglementaire en soi) ───────────────
    { id: 'znieff1', label: 'ZNIEFF type 1 – inventaire', file: 'znieff1',
      opacity: 0.3, color: '#4daf4a', visible: false },
    { id: 'znieff2', label: 'ZNIEFF type 2 – inventaire', file: 'znieff2',
      opacity: 0.25, color: '#008837', visible: false },
    { id: 'znieff1_mer', label: 'ZNIEFF marines type 1 – inventaire', file: 'znieff1_mer',
      opacity: 0.3, color: '#09d0f7', visible: false },
    { id: 'znieff2_mer', label: 'ZNIEFF marines type 2 – inventaire', file: 'znieff2_mer',
      opacity: 0.3, color: '#0a2bf5', visible: false }
  ];

  var DATA_DIR = '/static/geo/inpn/';
  var ATTRIBUTION = '© INPN / OFB';
  var DISCLAIMER = 'Données indicatives (INPN/OFB) – à confirmer auprès du Parc national ' +
                   'ou de la DEAL pour toute démarche réglementaire.';
  var STORAGE_KEY = 'dt_map_overlays';
  // Au-dessus des fonds de carte (tilePane, 200), sous les marqueurs OMT (markerPane, 600)
  var PANE = 'dtProtectedAreas';
  var PANE_Z = 350;

  // ── Mémorisation (localStorage indisponible = on continue sans) ──────────
  function loadState() {
    try {
      var raw = global.localStorage.getItem(STORAGE_KEY);
      var s = raw ? JSON.parse(raw) : null;
      if (s && typeof s === 'object') return s;
    } catch (e) {}
    return null;
  }

  function saveState(state) {
    try { global.localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function swatchHtml(color) {
    return '<span class="dt-ov-swatch" style="background:' + color + '"></span>';
  }

  function zoneStyle(color, opacity) {
    return { color: color, weight: 1, opacity: Math.min(1, opacity + 0.4),
             fillColor: color, fillOpacity: opacity };
  }

  function matchesFilter(filter, feature) {
    if (!filter) return true;
    var props = feature.properties || {};
    return Object.keys(filter).every(function (k) { return props[k] === filter[k]; });
  }

  function formatDate(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
    return m ? m[3] + '/' + m[2] + '/' + m[1] : '';
  }

  // Infobulle au clic sur une zone : son nom, la couche, le lien vers sa fiche INPN
  function popupContent(def, props) {
    var box = el('div', 'dt-ov-popup');
    box.appendChild(el('strong', null, props.nom || def.label));
    if (props.nom) box.appendChild(el('div', 'dt-ov-popup-layer', def.label));
    if (props.url && /^https:\/\/inpn\.mnhn\.fr\//.test(props.url)) {
      var link = el('a', null, 'Fiche INPN ↗');
      link.href = props.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      box.appendChild(link);
    }
    return box;
  }

  // ── Instance attachée à une carte ────────────────────────────────────────
  function Overlays(map, layersControl, options) {
    var self = this;
    this.map = map;
    this.control = layersControl;
    this.version = options.version || '';
    this.toggleButton = options.toggleButton || null;
    this.entries = [];      // [{ def, layer, opacity, status, extractedAt }]
    this.byLayerId = {};    // L.stamp(layer) → entrée
    this.files = {};        // fichier → promesse du GeoJSON (partagé entre couches)

    var saved = loadState() || {};
    var savedActive = Array.isArray(saved.active) ? saved.active : null;
    var savedOpacity = saved.opacity || {};
    this.collapsed = !!saved.collapsed;

    if (!map.getPane(PANE)) {
      map.createPane(PANE).style.zIndex = PANE_Z;
    }
    // Canvas : bien plus fluide que le SVG pour les centaines de contours des ZNIEFF
    var renderer = L.canvas({ pane: PANE });

    OVERLAYS.forEach(function (def) {
      var opacity = typeof savedOpacity[def.id] === 'number' ? savedOpacity[def.id] : def.opacity;
      // status : '' (jamais chargée) | 'loading' | 'ready' | 'failed'
      var entry = { def: def, layer: null, opacity: opacity, status: '', extractedAt: '' };
      var layer = entry.layer = L.geoJSON(null, {
        pane: PANE,
        renderer: renderer,
        attribution: ATTRIBUTION,
        style: function () { return zoneStyle(def.color, entry.opacity); },
        filter: function (feature) { return matchesFilter(def.filter, feature); },
        onEachFeature: function (feature, featureLayer) {
          featureLayer.bindPopup(function () { return popupContent(def, feature.properties || {}); });
        }
      });
      self.entries.push(entry);
      self.byLayerId[L.stamp(layer)] = entry;
      // Chargement à la première activation seulement
      layer.on('add', function () { self.load(entry); });
      layersControl.addOverlay(layer, swatchHtml(def.color) + '<span>' + def.label + '</span>');
    });

    this.addControlHeading();
    this.buildLegend();

    map.on('overlayadd overlayremove', function (e) {
      if (self.byLayerId[L.stamp(e.layer)]) self.onChange();
    });

    // Restauration : couches mémorisées, sinon celles marquées visibles par défaut
    this.entries.forEach(function (entry) {
      var on = savedActive ? savedActive.indexOf(entry.def.id) !== -1 : entry.def.visible;
      if (on) entry.layer.addTo(map);
    });

    if (this.toggleButton) {
      this.toggleButton.addEventListener('click', function (e) {
        e.stopPropagation();
        self.control.expand();
      });
    }
    this.onChange(true);
  }

  Overlays.prototype.fetchFile = function (file) {
    var self = this;
    if (!this.files[file]) {
      var url = DATA_DIR + file + '.geojson' + (this.version ? '?v=' + encodeURIComponent(this.version) : '');
      this.files[file] = fetch(url).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).catch(function (err) {
        delete self.files[file];   // nouvel essai à la prochaine activation
        throw err;
      });
    }
    return this.files[file];
  };

  Overlays.prototype.load = function (entry) {
    var self = this;
    if (entry.status === 'loading' || entry.status === 'ready') return;
    entry.status = 'loading';
    this.renderLegend();
    this.fetchFile(entry.def.file).then(function (data) {
      entry.layer.addData(data);
      entry.extractedAt = data.extracted_at || '';
      entry.status = 'ready';
      self.renderLegend();
    }).catch(function () {
      entry.status = 'failed';
      self.renderLegend();
    });
  };

  // Titre au-dessus des couches de superposition du sélecteur.
  // Inséré à côté de la liste (et non dedans) : Leaflet la reconstruit à chaque changement.
  Overlays.prototype.addControlHeading = function () {
    var container = this.control.getContainer && this.control.getContainer();
    var list = container && container.querySelector('.leaflet-control-layers-overlays');
    if (!list || list.parentNode.querySelector('.dt-ov-heading')) return;
    var heading = el('div', 'dt-ov-heading', 'Zones protégées et inventaires');
    list.parentNode.insertBefore(heading, list);
  };

  Overlays.prototype.active = function () {
    var map = this.map;
    return this.entries.filter(function (e) { return map.hasLayer(e.layer); });
  };

  Overlays.prototype.persist = function () {
    var opacity = {};
    this.entries.forEach(function (e) { opacity[e.def.id] = e.opacity; });
    saveState({
      active: this.active().map(function (e) { return e.def.id; }),
      opacity: opacity,
      collapsed: this.collapsed
    });
  };

  Overlays.prototype.onChange = function (skipSave) {
    var count = this.active().length;
    if (this.toggleButton) {
      var badge = this.toggleButton.querySelector('[data-overlay-count]');
      if (badge) {
        badge.textContent = String(count);
        badge.classList.toggle('hidden', count === 0);
      }
      this.toggleButton.setAttribute('aria-pressed', count > 0 ? 'true' : 'false');
    }
    this.renderLegend();
    if (!skipSave) this.persist();
  };

  // ── Légende : couches actives, opacité, mention réglementaire ────────────
  Overlays.prototype.buildLegend = function () {
    var Legend = L.Control.extend({
      options: { position: 'bottomright' },
      onAdd: function () {
        var box = el('div', 'leaflet-control dt-ov-legend');
        L.DomEvent.disableClickPropagation(box);
        L.DomEvent.disableScrollPropagation(box);
        return box;
      }
    });
    this.legend = new Legend().addTo(this.map);
    this.legendBox = this.legend.getContainer();
  };

  Overlays.prototype.renderLegend = function () {
    var self = this;
    var box = this.legendBox;
    if (!box) return;
    var active = this.active();
    box.innerHTML = '';
    box.style.display = active.length ? '' : 'none';
    if (!active.length) return;

    var header = el('button', 'dt-ov-legend-header');
    header.type = 'button';
    header.setAttribute('aria-expanded', this.collapsed ? 'false' : 'true');
    header.title = this.collapsed ? 'Afficher la légende' : 'Réduire la légende';
    header.appendChild(el('span', 'dt-ov-legend-title', 'Zones protégées (' + active.length + ')'));
    header.appendChild(el('span', 'dt-ov-legend-chevron', this.collapsed ? '▴' : '▾'));
    header.addEventListener('click', function () {
      self.collapsed = !self.collapsed;
      self.renderLegend();
      self.persist();
    });
    box.appendChild(header);

    if (!this.collapsed) {
      var list = el('ul', 'dt-ov-legend-list');
      active.forEach(function (entry) { list.appendChild(self.legendItem(entry)); });
      box.appendChild(list);
    }

    var note = el('p', 'dt-ov-disclaimer', DISCLAIMER);
    var dates = active.map(function (e) { return e.extractedAt; }).filter(Boolean).sort();
    if (dates.length) note.appendChild(el('span', 'dt-ov-date', 'Extraction INPN du ' + formatDate(dates[0]) + '.'));
    box.appendChild(note);
  };

  Overlays.prototype.legendItem = function (entry) {
    var self = this;
    var def = entry.def;
    var li = el('li', 'dt-ov-item');

    var row = el('div', 'dt-ov-row');
    var sw = el('span', 'dt-ov-swatch');
    sw.style.background = def.color;
    row.appendChild(sw);
    row.appendChild(el('span', 'dt-ov-label', def.label));
    var remove = el('button', 'dt-ov-remove', '×');
    remove.type = 'button';
    remove.title = 'Masquer cette couche';
    remove.setAttribute('aria-label', 'Masquer ' + def.label);
    remove.addEventListener('click', function () { self.map.removeLayer(entry.layer); });
    row.appendChild(remove);
    li.appendChild(row);

    if (entry.status === 'loading') {
      li.appendChild(el('p', 'dt-ov-status', 'Chargement…'));
    } else if (entry.status === 'failed') {
      li.appendChild(el('p', 'dt-ov-error',
        'Chargement impossible. Masquez puis réaffichez la couche pour réessayer.'));
    }

    var opRow = el('label', 'dt-ov-opacity');
    opRow.appendChild(el('span', null, 'Opacité'));
    var range = el('input');
    range.type = 'range';
    range.min = '5';
    range.max = '90';
    range.step = '5';
    range.value = String(Math.round(entry.opacity * 100));
    range.setAttribute('aria-label', 'Opacité de ' + def.label);
    range.addEventListener('input', function () {
      entry.opacity = parseInt(range.value, 10) / 100;
      entry.layer.setStyle(zoneStyle(def.color, entry.opacity));
    });
    range.addEventListener('change', function () { self.persist(); });
    opRow.appendChild(range);
    li.appendChild(opRow);
    return li;
  };

  // ── API publique ─────────────────────────────────────────────────────────
  // Idempotent : un second appel sur la même carte renvoie l'instance existante
  // (pas de couches ni de contrôles en double).
  function attach(map, layersControl, options) {
    if (!map || !layersControl) return null;
    if (map._dtOverlays) return map._dtOverlays;
    map._dtOverlays = new Overlays(map, layersControl, options || {});
    return map._dtOverlays;
  }

  global.DTMapOverlays = { attach: attach, OVERLAYS: OVERLAYS };
})(window);
