/* Threat map renderer. Gestures, zoom, level of detail and tiles are handled entirely here; Python only sends data
 * (AirMap.apply) and receives rare events: ready, camera (after a movement ends), tap, open, error. */
(function () {
'use strict';

function send(message) { console.log('AAMAP:' + JSON.stringify(message)); }
window.onerror = function (msg) { send({ t: 'error', msg: String(msg) }); };

const $ = id => document.getElementById(id);
const EMPTY = { type: 'FeatureCollection', features: [] };
const FONT = ['sans-serif'];  /* one stack: MapLibre's local rendering drew a "... Bold" stack at a fraction of the size */
const MAX_ZOOM = 12.5;
/* Level of detail (MapLibre zoom levels). Below DISTRICTS the country is a clean outline with major cities. */
const Z = { districts: 5.5, districtNames: 6.8, cities: 6.0, towns: 7.2, villages: 9.0, roadS: 6.0, roadR: 7.5 };
const EOX = 'https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg';
const CREDITS = {
  map: 'Населені пункти: © OpenStreetMap contributors (ODbL 1.0), КАТОТТГ.\nДороги: Natural Earth.\nРайони: slawomirmatuszak/ukrainian_geodata (CC BY 4.0).\nMapLibre GL JS (BSD-3).\nhttps://www.openstreetmap.org/copyright',
  satellite: '\nSentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH (https://eox.at) (Contains modified Copernicus Sentinel data 2016 & 2017), CC BY 4.0. Архівні знімки, не поточна картина.',
};

let map = null, loaded = false, state = null, pending = null;
let viewKey = null, homeBounds = null, worldBounds = null, villagesState = 0, tileErrors = 0, imagery = false, toastTimer = 0;

function setImagery(ok) {
  $('banner').hidden = ok || state.mode !== 'satellite';
  if (imagery === ok) return;
  imagery = ok;
  map.setLayoutProperty('country', 'visibility', state.mode === 'satellite' && ok ? 'none' : 'visible');
}

const fc = features => ({ type: 'FeatureCollection', features });
const point = (c, p) => ({ type: 'Feature', properties: p || {}, geometry: { type: 'Point', coordinates: c } });
const line = (c, p) => ({ type: 'Feature', properties: p || {}, geometry: { type: 'LineString', coordinates: c } });

function labelLayer(id, source, extra, layout, paint) {
  return Object.assign({
    id, type: 'symbol', source,
    layout: Object.assign({ 'text-field': ['get', 'n'], 'text-font': FONT, 'text-size': 11, 'text-padding': 4,
                            'text-variable-anchor': ['top', 'bottom', 'left', 'right'], 'text-radial-offset': 0.6 }, layout),
    paint: Object.assign({ 'text-color': '#C3CBDB', 'text-halo-color': '#0B0F17', 'text-halo-width': 1.4 }, paint),
  }, extra || {});
}

function style() {
  const geo = data => ({ type: 'geojson', data, tolerance: 0.4 });
  const B = window.MAP_BASE;
  const sources = {
    country: geo(B.country), regions: geo(B.regions), districts: geo(B.districts), districtNames: geo(B.districtNames),
    areas: geo(areaFeatures(B.regions)), areaLines: geo(areaFeatures(B.regions)), units: geo(unitFeatures(B)), roads: geo(B.roads), towns: geo(B.towns), villages: geo(EMPTY), corridor: geo(EMPTY), pins: geo(EMPTY),
    routes: geo(EMPTY), predictions: geo(EMPTY), trails: geo(EMPTY), heads: geo(EMPTY), targets: geo(EMPTY),
  };
  const dash = (id, source, width, opacity, pattern) => ({ id, type: 'line', source,
    paint: { 'line-color': ['coalesce', ['get', 'color'], '#38BDF8'], 'line-width': width, 'line-opacity': opacity, 'line-dasharray': pattern } });
  const road = (id, cls, minzoom, color, width) => ({ id, type: 'line', source: 'roads', minzoom,
    filter: ['==', ['get', 'c'], cls], paint: { 'line-color': color, 'line-width': width } });
  const dot = (id, source, minzoom, color, radius, filter) => Object.assign({ id, type: 'circle', source, minzoom,
    paint: { 'circle-color': color, 'circle-radius': radius } }, filter ? { filter } : {});
  const city = ['==', ['get', 'c'], 'M'], notCity = ['!=', ['get', 'c'], 'M'];
  /* "o" = rank in the app's list of frequently named places * 10 + category: the first 30 are the overview's cities. */
  const major = ['all', city, ['<', ['get', 'o'], 300]], minor = ['all', city, ['>=', ['get', 'o'], 300]];
  return { version: 8, sources, layers: [
    { id: 'bg', type: 'background', paint: { 'background-color': '#0B0F17' } },
    { id: 'country', type: 'fill', source: 'country', paint: { 'fill-color': '#1C2333' } },
    { id: 'country-line', type: 'line', source: 'country', paint: { 'line-color': '#FFFFFF', 'line-opacity': 0.4, 'line-width': 1.2 } },
    /* Oblast levels sit above the basemap / imagery and below districts, routes and targets. */
    { id: 'area', type: 'fill', source: 'areas', filter: ['boolean', false], paint: { 'fill-opacity': 0.3 } },
    { id: 'orange', type: 'fill', source: 'units', filter: ['in', ['get', 'k'], ['literal', []]],
      paint: { 'fill-color': '#FB923C', 'fill-opacity': 0.22 } },
    { id: 'region-line', type: 'line', source: 'regions', paint: { 'line-color': '#FFFFFF',
      'line-width': 1, 'line-opacity': ['interpolate', ['linear'], ['zoom'], 5, 0.04, 6, 0.22] } },
    { id: 'district-line', type: 'line', source: 'districts', minzoom: Z.districts, paint: { 'line-color': '#8B5CF6',
      'line-width': 0.8, 'line-opacity': ['interpolate', ['linear'], ['zoom'], Z.districts, 0, Z.districts + 0.5, 0.7, 9, 0.5] } },
    road('road-r', 'R', Z.roadR, '#4A5878', 0.8), road('road-s', 'S', Z.roadS, '#4A5878', 1.2),
    road('road-m', 'M', 4.5, '#7B8BB0', ['interpolate', ['linear'], ['zoom'], 5, 0.8, 11, 2.6]),
    { id: 'mask', type: 'fill', source: 'regions', filter: ['boolean', false], paint: { 'fill-color': '#0B0F17', 'fill-opacity': 0.82 } },
    { id: 'selected-line', type: 'line', source: 'regions', filter: ['boolean', false],
      paint: { 'line-color': '#FFFFFF', 'line-opacity': 0.8, 'line-width': 1.4 } },
    { id: 'area-line', type: 'line', source: 'areaLines', filter: ['boolean', false], paint: { 'line-width': 2 } },
    { id: 'orange-line', type: 'line', source: 'units', filter: ['in', ['get', 'k'], ['literal', []]],
      paint: { 'line-color': '#FB923C', 'line-width': 1.4 } },
    dot('village-dot', 'villages', Z.villages, '#9AA5BD', 1.8),
    dot('town-dot', 'towns', Z.towns, '#C3CBDB', 2.4, notCity), dot('city-dot', 'towns', Z.cities, '#E5E9F2', 2.6, minor),
    dot('major-dot', 'towns', 0, '#E5E9F2', 3, major),
    dash('trails', 'trails', 1.6, 0.35, [1, 0]), dash('predictions', 'predictions', 1.4, 0.32, [1.5, 3.5]),
    dash('routes', 'routes', 2.5, 0.95, [2.5, 1.6]),
    /* Labels: MapLibre places upper layers first, so the last ones here win collisions. */
    labelLayer('village-label', 'villages', { minzoom: Z.villages }, { 'text-size': 10 }, { 'text-color': '#9AA5BD' }),
    labelLayer('town-label', 'towns', { minzoom: Z.towns, filter: notCity }, { 'symbol-sort-key': ['get', 'o'] }),
    labelLayer('district-label', 'districtNames', { minzoom: Z.districtNames },
      { 'text-size': 10, 'text-variable-anchor': ['center'], 'text-radial-offset': 0 }, { 'text-color': '#A78BFA' }),
    labelLayer('city-label', 'towns', { minzoom: Z.cities, filter: minor }, { 'symbol-sort-key': ['get', 'o'] },
      { 'text-color': '#E5E9F2' }),
    labelLayer('major-label', 'towns', { filter: major }, { 'symbol-sort-key': ['get', 'o'], 'text-size': 12 },
      { 'text-color': '#E5E9F2' }),
    labelLayer('corridor-label', 'corridor', null, { 'text-size': 11 }, { 'text-color': '#BAE6FD' }),
    labelLayer('pin-label', 'pins', null, { 'text-radial-offset': 1.6, 'text-allow-overlap': true },
      { 'text-color': '#FFFFFF' }),
    { id: 'head', type: 'symbol', source: 'heads', layout: { 'icon-image': 'arrow', 'icon-rotate': ['get', 'a'],
      'icon-rotation-alignment': 'map', 'icon-allow-overlap': true, 'icon-ignore-placement': true },
      paint: { 'icon-color': ['coalesce', ['get', 'color'], '#38BDF8'] } },
    { id: 'ring', type: 'circle', source: 'targets', paint: { 'circle-radius': ['*', ['get', 's'], 0.6],
      'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': ['get', 'color'], 'circle-stroke-opacity': 0.45,
      'circle-stroke-width': 1, 'circle-translate': [0, 0] } },
    { id: 'target', type: 'symbol', source: 'targets', layout: { 'icon-image': ['get', 'i'],
      'icon-size': ['/', ['get', 's'], 48], 'icon-rotate': ['get', 'a'], 'icon-rotation-alignment': 'map',
      'icon-offset': ['get', 'off'], 'icon-allow-overlap': true } },
    { id: 'badge', type: 'symbol', source: 'targets', filter: ['>', ['get', 'count'], 1],
      layout: { 'text-field': ['concat', '×', ['to-string', ['get', 'count']]], 'text-size': 11,
                'text-offset': [1.4, -1.4], 'text-allow-overlap': true },
      paint: { 'text-color': ['get', 'color'], 'text-halo-color': '#0A0E14', 'text-halo-width': 2 } },
  ] };
}

function addImages() {
  const arrow = document.createElement('canvas');
  arrow.width = arrow.height = 24;
  const a = arrow.getContext('2d');
  a.fillStyle = '#FFFFFF'; a.beginPath(); a.moveTo(22, 12); a.lineTo(4, 4); a.lineTo(8, 12); a.lineTo(4, 20); a.fill();
  map.addImage('arrow', a.getImageData(0, 0, 24, 24), { pixelRatio: 2, sdf: true });  /* tinted per target via icon-color */
  return Promise.all(Object.entries(window.MAP_ICONS).map(([name, url]) => new Promise(resolve => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = c.height = 96;
      const x = c.getContext('2d');
      x.drawImage(img, 0, 0, 96, 96);
      map.addImage(name, x.getImageData(0, 0, 96, 96), { pixelRatio: 2 });
      resolve();
    };
    img.onerror = resolve;
    img.src = url;
  })));
}

/* 29 000 villages are read only when the user first zooms close enough to see them. */
function loadVillages() {
  if (villagesState || !loaded || state.mode === 'tactical' || map.getZoom() < Z.villages - 0.5) return;
  villagesState = 1;
  const script = document.createElement('script');
  script.src = 'data/villages.js';
  script.onload = () => { map.getSource('villages').setData(window.MAP_VILLAGES); window.MAP_VILLAGES = null; villagesState = 2; };
  script.onerror = () => { villagesState = 0; send({ t: 'error', msg: 'villages.js failed to load' }); };
  document.head.appendChild(script);
}

/* The oblast outlines do not cut cities out of the surrounding oblast, so filling Kyiv Oblast would also paint Kyiv
 * City, which has its own level. Each city's real outline becomes a hole in the polygon that contains it. */
function insideRing(p, ring) {
  return ring.reduce((hit, a, i) => {
    const b = ring[i ? i - 1 : ring.length - 1];
    return (a[1] > p[1]) !== (b[1] > p[1]) && p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0] ? !hit : hit;
  }, false);
}

/* `cut` (optional) maps an oblast name to extra rings (orange raions) that are removed from ITS fill, so that a
 * geographic unit is only ever painted once: RED > ORANGE > YELLOW, never two translucent fills stacked. */
function areaFeatures(regions, cut) {
  const cities = regions.features.filter(f => f.properties.r.startsWith('м. '))
    .flatMap(f => f.geometry.coordinates.map(polygon => ({ name: f.properties.r, ring: polygon[0] })));
  return fc(regions.features.map(f => {
    const extra = (cut && cut[f.properties.r]) || [];
    return { type: 'Feature', properties: f.properties, geometry: { type: 'MultiPolygon',
      coordinates: f.geometry.coordinates.map(polygon => polygon.concat(
        cities.filter(c => c.name !== f.properties.r && c.ring.every(p => insideRing(p, polygon[0]))).map(c => c.ring),
        extra.filter(ring => ring.every(p => insideRing(p, polygon[0])))))} };
  }));
}

/* Everything the orange level can name: the raions plus the two city units (Kyiv, Sevastopol), whose key is
 * `${city}|${city}` exactly as the phone sends it. The raion outlines are already clipped to their oblast. */
function unitFeatures(B) {
  const cities = B.regions.features.filter(f => f.properties.r.startsWith('м. '))
    .map(f => ({ type: 'Feature', properties: { r: f.properties.r, k: f.properties.r + '|' + f.properties.r }, geometry: f.geometry }));
  return fc(B.districts.features.concat(cities));
}

/* Bearing on the Web-Mercator screen, in MapLibre's clockwise degrees (icons are drawn nose-right). */
function screenAngle(from, to) {
  const a = maplibregl.MercatorCoordinate.fromLngLat(from), b = maplibregl.MercatorCoordinate.fromLngLat(to);
  return Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI;
}

function setMovements() {
  const routes = [], predictions = [], trails = [], heads = [], targets = [], pins = [];
  const sizeBoost = state.fullscreen ? 1.2 : 0.75;
  for (const m of state.movements) {
    let at = m.from || m.to, angle = -90;
    if (m.from && m.to) {
      angle = screenAngle(m.from, m.to);
      at = [(m.from[0] + m.to[0]) / 2, (m.from[1] + m.to[1]) / 2];
      routes.push(line([m.from, m.to], { color: m.color }));
      heads.push(point(m.to, { a: angle, color: m.color }));
      predictions.push(line([m.to, [m.to[0] + (m.to[0] - m.from[0]) * 0.35, m.to[1] + (m.to[1] - m.from[1]) * 0.35]], { color: m.color }));
    }
    if (m.hist.length && at) trails.push(line(m.hist.concat([at]), { color: m.color }));
    if (at) targets.push(point(at, { id: m.id, i: m.icon, a: angle, s: m.size * sizeBoost, count: m.count, off: m.off, color: m.color }));
    if (m.from && m.fromName) pins.push(point(m.from, { n: m.fromName }));
    if (m.to && m.toName) pins.push(point(m.to, { n: m.toName }));
  }
  const corridor = state.mode === 'tactical' ? [] : state.corridor.map(c => point([c[0], c[1]], { n: c[2] }));
  const sets = { routes, predictions, trails, heads, targets, pins, corridor };
  for (const name in sets) map.getSource(name).setData(fc(sets[name]));
}

function setMode() {
  const satellite = state.mode === 'satellite', tactical = state.mode === 'tactical';
  const show = (id, on) => map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
  if (satellite && !map.getSource('satellite')) {
    map.addSource('satellite', { type: 'raster', tiles: [EOX], tileSize: 256, maxzoom: 13 });
    map.addLayer({ id: 'satellite', type: 'raster', source: 'satellite', paint: { 'raster-fade-duration': 100 } }, 'country');
  }
  if (map.getLayer('satellite')) show('satellite', satellite);
  show('country', !satellite || !imagery);
  for (const id of ['road-m', 'road-s', 'road-r']) show(id, state.mode === 'map');
  for (const id of ['village-dot', 'town-dot', 'city-dot', 'major-dot', 'village-label', 'town-label', 'city-label', 'major-label']) show(id, !tactical);
  map.setPaintProperty('district-line', 'line-color', satellite ? '#FFFFFF' : '#8B5CF6');
  if (!satellite) $('banner').hidden = true;
  $('short').textContent = satellite
    ? 'Архів 2016-17. Sentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016 & 2017) · © OpenStreetMap'
    : (tactical ? '' : '© OpenStreetMap');
  $('panel').textContent = CREDITS.map + (satellite ? CREDITS.satellite : '');
}

let lastCutKey = '[]';
function setSelection() {
  const ids = state.overview ? [] : state.selected;
  const within = ['in', ['get', 'r'], ['literal', ids]];
  map.setFilter('mask', ids.length ? ['!', within] : ['boolean', false]);
  map.setFilter('selected-line', ids.length ? within : ['boolean', false]);
  const areas = state.areas || {}, names = Object.keys(areas);
  const red = names.filter(n => areas[n] === 'red');
  const color = ['case', ['in', ['get', 'r'], ['literal', red]], '#EF4444', '#FACC15'];
  for (const [id, property] of [['area', 'fill-color'], ['area-line', 'line-color']]) {
    map.setFilter(id, ['in', ['get', 'r'], ['literal', names]]);
    map.setPaintProperty(id, property, color);
  }
  /* RED > ORANGE > YELLOW. Inside a red oblast no orange is drawn; an orange raion replaces (is cut out of) the
   * yellow fill of its oblast instead of being laid over it. */
  const oblastOf = k => k.split('|')[0];
  const shown = state.orange.filter(o => areas[oblastOf(o.k)] !== 'red');
  const orange = shown.map(o => o.k), strong = shown.filter(o => o.strong).map(o => o.k);
  const has = keys => ['in', ['get', 'k'], ['literal', keys]];
  const cut = {}, cutKeys = [];
  for (const h of window.MAP_BASE.districtHoles.features) {
    if (orange.includes(h.properties.k) && areas[h.properties.r] === 'yellow') {
      cutKeys.push(h.properties.k);
      (cut[h.properties.r] = cut[h.properties.r] || []).push(...h.geometry.coordinates.map(polygon => polygon[0]));
    }
  }
  const cutKey = JSON.stringify(cutKeys.sort());
  if (cutKey !== lastCutKey) {
    lastCutKey = cutKey;
    map.getSource('areas').setData(areaFeatures(window.MAP_BASE.regions, cut));
  }
  map.setFilter('orange', has(orange));
  map.setFilter('orange-line', has(orange));
  map.setPaintProperty('orange', 'fill-opacity', ['case', has(strong), 0.42, 0.22]);
  map.setPaintProperty('orange-line', 'line-width', ['case', has(strong), 1.8, 1.2]);
}

function updateButtons() {
  if (!map) return;
  $('zin').disabled = map.getZoom() >= MAX_ZOOM - 0.01;
  $('zout').disabled = map.getZoom() <= map.getMinZoom() + 0.01;
}

/* The zoom floor is the whole country, whatever is selected. A selection decides where the camera STARTS (setView) and
 * where the focus button flies to; it must never decide how far the user may zoom out or where they may pan. */
function applyZoomFloor() {
  map.setMinZoom(0);
  const whole = map.cameraForBounds(worldBounds || homeBounds, { padding: 8 });
  if (whole) map.setMinZoom(Math.max(0, whole.zoom - 0.05));
}

/* The default view (selection / whole country). Applied only when it changes, never on a data update. */
function setView() {
  const key = JSON.stringify(state.bounds);
  homeBounds = state.bounds;
  worldBounds = state.worldBounds || state.bounds;
  if (key === viewKey) return;
  const first = viewKey === null;
  viewKey = key;
  map.setMinZoom(0);
  const home = map.cameraForBounds(homeBounds, { padding: 8 });
  if (!home) { viewKey = null; return; }  // the WebView has no size yet: retried on 'resize'
  if (first && state.camera) map.jumpTo({ center: [state.camera[0], state.camera[1]], zoom: state.camera[2] });
  else map.jumpTo(home);
  applyZoomFloor();
}

/* --- Focus button: fly to the SELECTED oblast(s) / district(s). A one-shot camera move, never a constraint. ---
 * Python sends only ids (state.focus = {kind, ids}); the outline comes from the bundled geodata (MAP_BASE), so the
 * camera is computed from the real polygon and nothing here is a hand-typed coordinate. */
const FOCUS_MAX_ZOOM = { oblast: 9, district: 11 };  /* caps for tiny units only; fitBounds itself picks the zoom */

function focusFeatures(target) {
  const B = window.MAP_BASE, ids = new Set(target.ids), found = [];
  if (target.kind === 'district') {
    for (const f of B.districts.features) if (ids.has(f.properties.k)) found.push(f);
    /* Kyiv City / Sevastopol are districts of themselves: their key is `${city}|${city}`, their outline the oblast-level one. */
    for (const id of ids) {
      const [a, b] = id.split('|');
      if (a === b) for (const f of B.regions.features) if (f.properties.r === a) found.push(f);
    }
  } else {
    for (const f of B.regions.features) if (ids.has(f.properties.r)) found.push(f);
  }
  return found;
}

function boundsOf(features) {
  let w = 180, s = 90, e = -180, n = -90;
  const walk = c => { if (typeof c[0] === 'number') { w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]); } else c.forEach(walk); };
  features.forEach(f => walk(f.geometry.coordinates));
  return w <= e && s <= n ? [[w, s], [e, n]] : null;
}

function toast(text) {
  const el = $('toast');
  el.textContent = text; el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

function focusSelected() {
  if (!map || !loaded) return false;
  const target = state && state.focus;
  const box = target && boundsOf(focusFeatures(target));
  if (!box) { toast('Спершу оберіть область або район: Налаштування → Області та райони.'); return false; }
  const side = 16, right = ($('controls').offsetWidth || 40) + 2 * side;  /* keep the whole unit clear of the buttons */
  const options = { maxZoom: FOCUS_MAX_ZOOM[target.kind] || 9, duration: 400 };
  for (const padding of [{ top: side, bottom: 40, left: side, right }, { top: 8, bottom: 8, left: 8, right: 8 }]) {
    const camera = map.cameraForBounds(box, Object.assign({ padding }, options));
    if (camera) { map.easeTo(Object.assign({}, camera, { duration: options.duration })); return true; }
  }
  return false;
}

function updateFocusButton() {
  const has = !!(state && state.focus && state.focus.ids && state.focus.ids.length);
  $('focus').classList.toggle('idle', !has);
  $('focus').title = has ? 'Показати обрану область або район' : 'Спершу оберіть область або район';
}

function render(previous) {
  document.documentElement.style.setProperty('--btn', Math.round(40 * state.buttonScale) + 'px');
  if (!previous || previous.mode !== state.mode) setMode();
  setSelection();
  if (!previous || JSON.stringify([previous.movements, previous.corridor, previous.mode]) !==
      JSON.stringify([state.movements, state.corridor, state.mode])) setMovements();
  if (!previous || previous.textScale !== state.textScale) {
    const scale = state.textScale;
    for (const [id, size] of [['village-label', 10], ['town-label', 11], ['district-label', 10], ['city-label', 11], ['major-label', 12],
                              ['corridor-label', 11], ['pin-label', 11]]) map.setLayoutProperty(id, 'text-size', size * scale);
  }
  setView();
  loadVillages();
  updateButtons();
  updateFocusButton();
}

function tap(pixel) {
  $('panel').hidden = true;
  if (!state.fullscreen) { send({ t: 'open' }); return; }
  const pad = 14;
  const hits = map.queryRenderedFeatures([[pixel.x - pad, pixel.y - pad], [pixel.x + pad, pixel.y + pad]], { layers: ['target'] });
  const at = map.unproject(pixel);
  send({ t: 'tap', lat: at.lat, lon: at.lng, id: hits.length ? hits[0].properties.id : null });
}

function create() {
  document.body.className = state.fullscreen ? 'full' : 'card';
  map = new maplibregl.Map({
    container: 'map', style: style(), center: [31.2, 48.4], zoom: 4, maxZoom: MAX_ZOOM,
    interactive: state.fullscreen, attributionControl: false, dragRotate: false, pitchWithRotate: false,
    touchPitch: false, doubleClickZoom: false, renderWorldCopies: false, fadeDuration: 100,
    pixelRatio: Math.min(window.devicePixelRatio || 1, 2),
  });
  if (state.fullscreen) {
    map.touchZoomRotate.disableRotation();
    map.on('click', e => tap(e.point));
  } else {
    $('map').addEventListener('click', e => tap(new maplibregl.Point(e.clientX, e.clientY)));
  }
  map.on('error', e => {
    if (e.sourceId === 'satellite') { if (++tileErrors >= 3) setImagery(false); return; }
    send({ t: 'error', msg: String(e.error && e.error.message) });
  });
  map.on('sourcedata', e => { if (e.sourceId === 'satellite' && e.tile && e.tile.state === 'loaded') { tileErrors = 0; setImagery(true); } });
  map.on('zoom', updateButtons);
  map.on('resize', () => {
    if (!loaded) return;
    if (!state.fullscreen || viewKey === null) { viewKey = null; setView(); return; }
    applyZoomFloor();  // rotation: keep what the user is looking at, only move the zoom floor
  });
  map.on('moveend', () => {
    loadVillages();
    updateButtons();
    const c = map.getCenter();
    send({ t: 'camera', lng: c.lng, lat: c.lat, zoom: map.getZoom() });
  });
  map.on('load', () => addImages().then(() => { loaded = true; const s = pending || state; pending = null; state = s; render(null); }));
}

$('zin').onclick = () => map.zoomIn({ duration: 180 });
$('zout').onclick = () => map.zoomOut({ duration: 180 });
$('focus').onclick = focusSelected;
$('reset').onclick = () => map.fitBounds(homeBounds, { padding: 8, duration: 250 });
$('open').onclick = () => send({ t: 'open' });
$('info').onclick = () => { $('panel').hidden = !$('panel').hidden; };
$('retry').onclick = () => {
  tileErrors = 0; $('banner').hidden = true;
  map.getSource('satellite').setTiles([EOX + '?retry=' + Date.now()]);
};

window.AirMap = {
  apply(next) {
    const previous = state;
    if (!map) { state = next; create(); return; }
    if (!loaded) { pending = next; return; }
    state = next;
    render(previous);
  },
  get map() { return map; },
  get loaded() { return loaded; },
};
send({ t: 'ready' });
})();
