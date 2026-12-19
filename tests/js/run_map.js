// Runs the real app/map_web/map.js against a recording stub of MapLibre. Usage: node run_map.js <state.json>
// Prints {sources: {name: FeatureCollection}, layers: [...], images: {name: {sdf}}, messages: [...]}.
const fs = require('fs'), path = require('path'), vm = require('vm');
const root = path.join(__dirname, '..', '..', 'app', 'map_web');
const state = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const out = { sources: {}, layers: [], images: {}, messages: [], visibility: {} };
const generic = () => new Proxy(function () {}, { get: () => generic(), apply: () => generic() });
const el = () => { const e = generic(); e.hidden = false; e.style = {}; e.addEventListener = () => {}; return e; };
const loadHandlers = [];
class FakeMap {
  constructor(options) { out.layers = options.style.layers; this.sources = options.style.sources; this.zoom = 5; }
  on(event, handler) { if (event === 'load') loadHandlers.push(handler); }
  getSource(name) { return { setData: data => { out.sources[name] = data; }, setTiles() {} }; }
  addImage(name, _data, opts) { out.images[name] = { sdf: !!(opts && opts.sdf) }; }
  setLayoutProperty(id, prop, value) { if (prop === 'visibility') out.visibility[id] = value; }
  setPaintProperty() {} setFilter() {} setMinZoom() {} jumpTo() {} addSource() {} addLayer() {} setTiles() {}
  getZoom() { return this.zoom; } getMinZoom() { return 0; } getCenter() { return { lng: 31, lat: 49 }; }
  cameraForBounds() { return { zoom: 5, center: [31, 49] }; } getLayer() { return {}; }
  get touchZoomRotate() { return { disableRotation() {} }; }
}
class FakeImage { set src(_) { setTimeout(() => this.onload && this.onload(), 0); } }
const sandbox = {
  console: { log: m => out.messages.push(String(m)) }, setTimeout, Promise, JSON, Math, Object, String, Date, Image: FakeImage,
  document: { getElementById: el, documentElement: { style: { setProperty() {} } }, body: {}, head: { appendChild() {} },
              createElement: () => ({ width: 0, height: 0, getContext: () => ({ drawImage() {}, getImageData: () => ({}), beginPath() {}, moveTo() {}, lineTo() {}, fill() {} }) }) },
  maplibregl: { Map: FakeMap, Point: class {}, MercatorCoordinate: { fromLngLat: ([x, y]) => ({ x, y }) } },
};
sandbox.window = sandbox; sandbox.devicePixelRatio = 1;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(root, 'data', 'icons.js'), 'utf8'), sandbox);
sandbox.window.MAP_BASE = new Proxy({}, { get: () => ({ type: 'FeatureCollection', features: [] }) });
vm.runInContext(fs.readFileSync(path.join(root, 'map.js'), 'utf8'), sandbox);
sandbox.window.AirMap.apply(state);
setTimeout(() => { loadHandlers.forEach(h => h()); setTimeout(() => { console.log(JSON.stringify(out)); }, 20); }, 5);
process.stdout.write('');
