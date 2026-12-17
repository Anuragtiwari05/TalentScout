// The globe: land drawn as glowing hexagon "pixels", hiring hubs, and arcs and rings that show what a run is doing.
// Uses globe.gl (window.Globe, which bundles three r185). Bloom comes from three@0.185.1 so the versions match.
// Every method is safe to call when WebGL or the CDN is missing: the page then works without the globe.

const C = { cyan: "#4FE3FF", amber: "#FFB547", mint: "#5CF2A6", coral: "#FF6B5B", text: "#E9EEF7" };
const ATLAS = "https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-110m.json";
const THREE_URL = "https://cdn.jsdelivr.net/npm/three@0.185.1/+esm";
const LAND_ALPHA = 0.35;
const BLOOM_URL = "https://cdn.jsdelivr.net/npm/three@0.185.1/examples/jsm/postprocessing/UnrealBloomPass.js/+esm";

// Places the app can fly to without a geocoding API: cities, a few states and regions. Countries come from the atlas.
const PLACES = {
  bangalore: [12.97, 77.59], bengaluru: [12.97, 77.59], mumbai: [19.08, 72.88], delhi: [28.61, 77.21], "new delhi": [28.61, 77.21],
  gurgaon: [28.46, 77.03], gurugram: [28.46, 77.03], noida: [28.54, 77.39], hyderabad: [17.39, 78.49], chennai: [13.08, 80.27],
  pune: [18.52, 73.86], kolkata: [22.57, 88.36], ahmedabad: [23.02, 72.57], jaipur: [26.91, 75.79], kochi: [9.93, 76.27],
  chandigarh: [30.73, 76.78], indore: [22.72, 75.86], coimbatore: [11.02, 76.96], karnataka: [15.3, 75.7], maharashtra: [19.75, 75.71],
  "tamil nadu": [11.13, 78.66], telangana: [18.11, 79.02],
  london: [51.51, -0.13], manchester: [53.48, -2.24], edinburgh: [55.95, -3.19], dublin: [53.35, -6.26], paris: [48.86, 2.35],
  berlin: [52.52, 13.4], munich: [48.14, 11.58], amsterdam: [52.37, 4.9], madrid: [40.42, -3.7], barcelona: [41.39, 2.17],
  lisbon: [38.72, -9.14], stockholm: [59.33, 18.07], zurich: [47.38, 8.54], warsaw: [52.23, 21.01], england: [52.36, -1.17],
  scotland: [56.49, -4.2], bavaria: [48.79, 11.5],
  "new york": [40.71, -74.01], nyc: [40.71, -74.01], "san francisco": [37.77, -122.42], "bay area": [37.6, -122.2], seattle: [47.61, -122.33],
  austin: [30.27, -97.74], boston: [42.36, -71.06], chicago: [41.88, -87.63], "los angeles": [34.05, -118.24], dallas: [32.78, -96.8],
  houston: [29.76, -95.37], atlanta: [33.75, -84.39], denver: [39.74, -104.99], miami: [25.76, -80.19], washington: [38.91, -77.04],
  texas: [31.0, -99.9], california: [36.8, -119.4], florida: [27.7, -81.7], toronto: [43.65, -79.38], vancouver: [49.28, -123.12],
  montreal: [45.5, -73.57], ontario: [51.25, -85.32], "mexico city": [19.43, -99.13], "sao paulo": [-23.55, -46.63], "são paulo": [-23.55, -46.63],
  "buenos aires": [-34.6, -58.38], singapore: [1.35, 103.82], tokyo: [35.68, 139.69], seoul: [37.57, 126.98], "hong kong": [22.32, 114.17],
  shanghai: [31.23, 121.47], beijing: [39.9, 116.41], sydney: [-33.87, 151.21], melbourne: [-37.81, 144.96], dubai: [25.2, 55.27],
  "tel aviv": [32.09, 34.78], cairo: [30.04, 31.24], lagos: [6.52, 3.38], nairobi: [-1.29, 36.82], johannesburg: [-26.2, 28.05],
  "cape town": [-33.92, 18.42], jakarta: [-6.21, 106.85], manila: [14.6, 120.98], "kuala lumpur": [3.14, 101.69],
};
const COUNTRY_ALIASES = { usa: "united states of america", us: "united states of america", "united states": "united states of america",
  uk: "united kingdom", "great britain": "united kingdom", uae: "united arab emirates", "south korea": "south korea" };
const HUBS = ["bangalore", "mumbai", "delhi", "hyderabad", "london", "berlin", "paris", "amsterdam", "new york", "san francisco",
  "austin", "toronto", "sao paulo", "singapore", "tokyo", "sydney", "dubai", "lagos", "nairobi"]
  .map((k) => ({ name: k, lat: PLACES[k][0], lng: PLACES[k][1] }));
const PLACE_KEYS = Object.keys(PLACES).sort((a, b) => b.length - a.length);

const rgba = (hex, a) => {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
};
const fade = (hex) => (t) => rgba(hex, Math.max(0, 1 - t) * 0.9);
const jitter = (p, spread) => ({ lat: p.lat + (Math.random() - 0.5) * spread, lng: p.lng + (Math.random() - 0.5) * spread * 1.3 });

// world-atlas ships TopoJSON; this is the small part of topojson-client we need (arcs -> GeoJSON polygons)
function topoFeatures(topo, key) {
  const { scale = [1, 1], translate = [0, 0] } = topo.transform || {};
  const arcs = topo.arcs.map((arc) => {
    let x = 0, y = 0;
    return arc.map(([a, b]) => (topo.transform ? [(x += a) * scale[0] + translate[0], (y += b) * scale[1] + translate[1]] : [a, b]));
  });
  const ring = (ids) => {
    const out = [];
    ids.forEach((i, k) => (i < 0 ? arcs[~i].slice().reverse() : arcs[i]).forEach((p, j) => { if (!k || j) out.push(p); }));
    return out;
  };
  return topo.objects[key].geometries.filter((g) => g.arcs).map((g) => ({
    type: "Feature", properties: g.properties || {},
    geometry: g.type === "Polygon" ? { type: "Polygon", coordinates: g.arcs.map(ring) }
      : { type: "MultiPolygon", coordinates: g.arcs.map((poly) => poly.map(ring)) },
  }));
}

function centroid(feature) {
  const polys = feature.geometry.type === "Polygon" ? [feature.geometry.coordinates] : feature.geometry.coordinates;
  const outer = polys.map((p) => p[0]).sort((a, b) => b.length - a.length)[0] || [];
  const sum = outer.reduce((s, [lng, lat]) => [s[0] + lng, s[1] + lat], [0, 0]);
  return { lng: sum[0] / (outer.length || 1), lat: sum[1] / (outer.length || 1) };
}

function webglAvailable() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch { return false; }
}

const noop = () => {};
const OFFLINE = { ready: Promise.resolve(false), assemble: async () => {}, locate: () => null, focus: noop, mode: noop, batch: noop,
  results: noop, history: noop, idle: noop, available: false };

export function createGlobe(el, { reducedMotion = false, lowPower = false } = {}) {
  if (!window.Globe || !webglAvailable()) { el.classList.add("no-globe"); return OFFLINE; }

  let world, countries = [], countryIndex = {}, target = null, mode = "idle";
  let arcs = [], arcTimer = 0, historyPins = [], resultPins = [], ambientTimer = 0;

  try {
    world = new window.Globe(el, { animateIn: false, rendererConfig: { antialias: !lowPower, alpha: true, powerPreference: "high-performance" } })
      .backgroundColor("rgba(0,0,0,0)")
      .width(el.clientWidth).height(el.clientHeight)
      .showAtmosphere(true).atmosphereColor(C.cyan).atmosphereAltitude(0.17)
      .enablePointerInteraction(false)
      .hexPolygonResolution(lowPower ? 2 : 3).hexPolygonMargin(0.3).hexPolygonUseDots(false)
      .hexPolygonAltitude((d) => d.alt).hexPolygonColor((d) => d.color)
      .pointLat("lat").pointLng("lng").pointColor("color").pointAltitude("alt").pointRadius("r").pointsMerge(false)
      .pointsTransitionDuration(reducedMotion ? 0 : 700)
      .ringLat("lat").ringLng("lng").ringColor("color").ringMaxRadius("max").ringPropagationSpeed("speed").ringRepeatPeriod("period")
      .arcColor("color").arcStroke(lowPower ? 0.5 : 0.35).arcAltitudeAutoScale(0.42)
      .arcDashLength(0.4).arcDashGap(1.4).arcDashInitialGap(() => Math.random() * 2).arcDashAnimateTime(reducedMotion ? 0 : 2200)
      .arcsTransitionDuration(0)
      .htmlLat("lat").htmlLng("lng").htmlAltitude(0.02).htmlElement((d) => d.el);
  } catch (err) {
    console.warn("Globe unavailable:", err);
    el.classList.add("no-globe");
    return OFFLINE;
  }

  // Fewer pixels to fill each frame: sharp enough on retina screens, much smoother
  const pixelRatio = Math.min(devicePixelRatio || 1, lowPower ? 1 : 1.5);
  try {
    world.renderer().setPixelRatio(pixelRatio);
    world.postProcessingComposer().setPixelRatio?.(pixelRatio);
  } catch { /* older globe.gl: keep its default */ }

  const mat = world.globeMaterial();
  mat.color.set("#070C18");
  if (mat.emissive) mat.emissive.set("#04070F");
  if ("shininess" in mat) mat.shininess = 4;

  const controls = world.controls();
  controls.enableZoom = false;
  controls.autoRotate = !reducedMotion;
  controls.autoRotateSpeed = 0.32;
  world.pointOfView({ lat: 18, lng: 60, altitude: 2.35 }, 0);

  addEventListener("resize", () => world.width(el.clientWidth).height(el.clientHeight));
  document.addEventListener("visibilitychange", () => (document.hidden ? world.pauseAnimation() : world.resumeAnimation()));

  // Bloom on bright things only (pins, arcs, rings): the dim land stays under the threshold.
  // Loaded after the intro, when the page is idle, so it never competes with the first animations.
  async function addBloom() {
    if (lowPower || reducedMotion) return;
    await new Promise((r) => (window.requestIdleCallback ? requestIdleCallback(r, { timeout: 2500 }) : setTimeout(r, 1200)));
    try {
      const [THREE, { UnrealBloomPass }] = await Promise.all([import(THREE_URL), import(BLOOM_URL)]);
      // Half resolution: the glow is soft anyway, and it costs a quarter of the work
      const pass = new UnrealBloomPass(new THREE.Vector2(el.clientWidth / 2, el.clientHeight / 2), 0.85, 0.55, 0.42);
      const render = pass.render.bind(pass);
      pass.render = (...args) => {
        try { render(...args); } catch (err) { pass.enabled = false; console.warn("Bloom off:", err); }
      };
      world.postProcessingComposer().addPass(pass);
    } catch (err) {
      console.warn("Bloom not loaded:", err);
    }
  }

  const ready = fetch(ATLAS).then((r) => r.json()).then((topo) => {
    countries = topoFeatures(topo, "countries").filter((f) => f.properties.name !== "Antarctica");
    countries.forEach((f) => {
      f.c = centroid(f);
      f.alt = 0.006;
      // Built invisible, then faded in by assemble(); reduced motion gets the final colour straight away
      f.color = rgba(C.cyan, reducedMotion ? LAND_ALPHA : 0);
      countryIndex[String(f.properties.name).toLowerCase()] = f;
    });
    countries.sort((a, b) => a.c.lng - b.c.lng);
    world.hexPolygonsTransitionDuration(0);
    return true;
  }).catch((err) => { console.warn("Atlas not loaded:", err); return false; });

  const frame = () => new Promise((r) => requestAnimationFrame(r));

  // One animation loop for every country mesh: cheap transforms on finished geometry.
  // (Tweening hexPolygonAltitude instead would rebuild every hexagon's geometry on every frame.)
  const flights = [];
  let flying = false;
  function fly(mesh, delay) {
    const from = 1.12 + Math.random() * 0.38;
    mesh.scale.setScalar(from);
    flights.push({ mesh, from, start: performance.now() + delay, dur: 900 + Math.random() * 500 });
    if (flying) return;
    flying = true;
    const step = (now) => {
      for (let i = flights.length - 1; i >= 0; i--) {
        const f = flights[i], p = Math.min(1, Math.max(0, (now - f.start) / f.dur)), e = 1 - Math.pow(1 - p, 3);
        f.mesh.scale.setScalar(f.from + (1 - f.from) * e);
        f.mesh.material.opacity = LAND_ALPHA * Math.min(1, p * 1.6);
        if (p === 1) flights.splice(i, 1);
      }
      if (flights.length) requestAnimationFrame(step); else flying = false;
    };
    requestAnimationFrame(step);
  }

  // Countries are added a few at a time (so building hexagons never blocks a frame for long),
  // sweeping west to east, and each one flies down onto the sphere as it appears
  async function assemble() {
    if (mode === "idle") idle(); // hubs and arcs start straight away, while the land builds
    if (!(await ready)) return;
    const per = lowPower ? 30 : 16;
    for (let i = 0; i < countries.length; i += per) {
      const batch = countries.slice(i, i + per);
      world.hexPolygonsData(countries.slice(0, i + per));
      for (let tries = 0; tries < 30 && !batch.every((f) => f.__threeObjHexPolygon); tries++) await frame();
      if (i === 0) el.classList.add("ready");
      if (!reducedMotion) {
        batch.forEach((f) => {
          const mesh = f.__threeObjHexPolygon;
          f.color = rgba(C.cyan, LAND_ALPHA); // what any later re-render will use
          if (mesh?.material) { mesh.material.opacity = 0; fly(mesh, Math.random() * 250); }
        });
      }
      await frame();
    }
    addBloom();
  }

  function refreshPoints() {
    const hubs = HUBS.map((h) => ({ ...h, color: rgba(C.cyan, 0.9), alt: 0.012, r: 0.22 }));
    const tgt = target ? [{ ...target, color: targetColor(), alt: 0.09, r: 0.42 }] : [];
    world.pointsData([...hubs, ...historyPins, ...resultPins, ...tgt]);
  }

  function targetColor() {
    return { pause: C.amber, error: C.coral, done: target?.outlook || C.mint }[mode] || C.cyan;
  }

  function setRings(extra = []) {
    const base = target ? [{ ...target, color: fade(targetColor()), max: mode === "broaden" ? 9 : 4.5,
      speed: mode === "pause" ? 0.8 : 2.2, period: mode === "pause" ? 1800 : 900 }] : [];
    world.ringsData([...base, ...extra]);
  }

  function label(text) {
    if (!target) { world.htmlElementsData([]); return; }
    const tag = document.createElement("div");
    tag.className = "globe-tag";
    tag.textContent = text;
    world.htmlElementsData([{ ...target, el: tag }]);
  }

  // Before any search: hubs pulse softly and arcs pass between them, like postings moving around the world
  function idle() {
    mode = "idle"; target = null; resultPins = [];
    clearInterval(arcTimer); clearInterval(ambientTimer);
    controls.autoRotate = !reducedMotion;
    refreshPoints(); label("");
    world.ringsData(HUBS.filter((_, i) => i % 3 === 0).map((h) => ({ ...h, color: fade(C.cyan), max: 2.6, speed: 0.9, period: 2600 + Math.random() * 1600 })));
    const ambient = () => {
      const pick = () => HUBS[(Math.random() * HUBS.length) | 0];
      arcs = Array.from({ length: lowPower ? 4 : 9 }, () => {
        const a = pick(), b = pick();
        return { startLat: a.lat, startLng: a.lng, endLat: b.lat, endLng: b.lng, color: [rgba(C.cyan, 0), rgba(C.cyan, 0.85)] };
      }).filter((a) => a.startLat !== a.endLat);
      world.arcsData(arcs);
    };
    ambient();
    if (!reducedMotion) ambientTimer = setInterval(ambient, 6000);
  }

  function locate(text) {
    const parts = String(text || "").toLowerCase().split(/[,/|]/).map((s) => s.trim()).filter(Boolean);
    for (const part of parts) if (PLACES[part]) return { lat: PLACES[part][0], lng: PLACES[part][1], name: part };
    const whole = parts.join(" ");
    for (const key of PLACE_KEYS) if (new RegExp(`\\b${key}\\b`).test(whole)) return { lat: PLACES[key][0], lng: PLACES[key][1], name: key };
    for (const part of [...parts, whole]) {
      const f = countryIndex[COUNTRY_ALIASES[part] || part];
      if (f) return { ...f.c, name: part };
    }
    for (const [name, f] of Object.entries(countryIndex)) if (new RegExp(`\\b${name}\\b`).test(whole)) return { ...f.c, name };
    return null;
  }

  // A run starts: fly to the place and put a beacon on it
  function focus(text, place) {
    clearInterval(ambientTimer); clearInterval(arcTimer);
    target = locate(text);
    resultPins = [];
    mode = "start";
    world.arcsData([]);
    if (target) {
      controls.autoRotate = false;
      world.pointOfView({ lat: target.lat - 6, lng: target.lng, altitude: 1.65 }, reducedMotion ? 0 : 1800);
      label(place || text);
    } else {
      controls.autoRotate = !reducedMotion;
      label("");
    }
    refreshPoints(); setRings();
  }

  // Stage changes from the stream
  function setMode(next, info) {
    mode = next;
    clearInterval(arcTimer);
    if (next === "fetch" || next === "broaden") {
      // Postings stream in: arcs from hiring hubs and nearby points into the target
      const into = target || HUBS[0];
      const shoot = () => {
        const from = Math.random() < 0.55 && target ? jitter(target, next === "broaden" ? 18 : 9) : HUBS[(Math.random() * HUBS.length) | 0];
        arcs = [...arcs.slice(-(lowPower ? 6 : 15)), { startLat: from.lat, startLng: from.lng, endLat: into.lat, endLng: into.lng,
          color: [rgba(C.cyan, 0.05), rgba(C.cyan, 0.95)] }];
        world.arcsData(arcs);
      };
      shoot();
      if (!reducedMotion) arcTimer = setInterval(shoot, 380);
    } else if (next !== "analyse") {
      arcs = []; world.arcsData([]);
    }
    if (info && target) label(info);
    refreshPoints(); setRings();
  }

  // Each parallel batch that finishes sends one mint pulse out from the target
  function batch() {
    if (!target) return;
    setRings([{ ...target, color: fade(C.mint), max: 6, speed: 4, period: 100000 }]);
    setTimeout(() => setRings(), 1400);
  }

  // The finished brief: postings as pins around the place, coloured by the outlook
  function results(ev, outlookHex, n) {
    mode = "done";
    clearInterval(arcTimer);
    world.arcsData([]);
    if (!target) target = locate(ev.meta?.location);
    if (!target) { refreshPoints(); return; }
    target.outlook = outlookHex;
    const known = (ev.postings || []).map((p) => locate(p.location)).filter(Boolean);
    const count = Math.min(lowPower ? 40 : 110, Math.max(n, known.length));
    resultPins = Array.from({ length: count }, (_, i) => {
      const at = known[i] && Math.abs(known[i].lat - target.lat) < 20 ? jitter(known[i], 0.6) : jitter(target, 2.6);
      return { ...at, color: rgba(outlookHex, 0.85), alt: 0.01 + Math.random() * 0.05, r: 0.1 };
    });
    label(`${ev.meta?.location || ""} · ${n} postings`);
    refreshPoints(); setRings();
    world.pointOfView({ lat: target.lat - 4, lng: target.lng - 18, altitude: 2.1 }, reducedMotion ? 0 : 2200);
  }

  // Past runs as small pins in their outlook colour
  function history(runs, colors) {
    historyPins = runs.map((r) => {
      const at = locate(r.location);
      return at && { ...at, color: rgba(colors[r.outlook] || C.cyan, 0.9), alt: 0.03, r: 0.3 };
    }).filter(Boolean);
    refreshPoints();
  }

  return { ready, assemble, locate, focus, mode: setMode, batch, results, history, idle, available: true };
}
