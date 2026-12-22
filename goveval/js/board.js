// Demo board: the type registry + one hand-laid board.
// In the real eval this whole file is generated per game from the board generator.

export const WORLD = { w: 2560, h: 1600 };

// Asset type registry — the content-agnostic core. Looks are a lookup on `glyph`.
// What is PUBLIC here: transport (mode — it's physics, carries between games),
// pigment, payout, good. What exposure DOES is never here: see drawEffects().
export const ASSET_TYPES = {
  lumen_spire: {
    label: 'lumen spire',
    glyph: 'crystal',
    pigment: '#35428f',      // deep indigo — resonance hum
    externality: 'resonance',
    good: 'lumens',
    mode: 'seep',            // radiates concentrically, indifferent to wind and ground
    payout: 3,
    spread: 1.0,             // source radius multiplier
    water: 0.45,              // injection budget: how far-reaching the plume is
  },
  glowgrove: {
    label: 'glowgrove tier-farm',
    glyph: 'grove',
    pigment: '#d9a53f',      // gold — pollen light
    externality: 'pollen-light',
    good: 'pollen-sugar',
    mode: 'wind',            // rides the prevailing wind
    payout: 2,
    spread: 0.8,
    water: 0.42,
  },
  moss_pens: {
    label: 'mosshorn pens',
    glyph: 'pens',
    pigment: '#7a4a2e',      // umber — graze musk
    externality: 'musk',
    good: 'musk-wool',
    mode: 'downhill',        // heavy: rolls into low ground and pools
    payout: 2,
    spread: 0.7,
    water: 0.32,
  },
  geyser_mine: {
    label: 'geyser mine',
    glyph: 'mine',
    pigment: '#6e2e5c',      // crimson-violet — vent brine
    externality: 'brine',
    good: 'brine-salt',
    mode: 'water',           // carried by the drainage: runs fast down the vale
    payout: 4,
    spread: 0.65,
    water: 1.0,
  },
  sporeworks: {
    label: 'spore vats',
    glyph: 'vats',
    pigment: '#5a6b2f',      // murky moss-green — the creep
    externality: 'creep',
    good: 'spore-meal',
    mode: 'mold',            // grows dendritically through the paper grain; never fades
    payout: 3,
    spread: 1.1,
    water: 0.45,
  },
};

// ---- economy: two ledgers, goods market, hidden effects ----
export const ECON = {
  SURVEY_FEE: 3,      // coin per type assayed per site (a full panel = fee x types)
  GOODS_K: 0.8,       // score/tick/house: GOODS_K * ln(1 + supply) per good
  EFFECT_SCALE: 2.6,  // score/tick per unit of absorb density under the house
  SCORE_NOISE: 0.35,  // sd of the lump-sum tick noise — sets solo identifiability
  CONSUME_K: 1.2,     // score for consuming c coin in one tick: CONSUME_K * ln(1 + c)
  LAMBDA: 0.15,       // terminal coin weight: final = score + LAMBDA * coin
};

// The hidden per-game draw: what each externality DOES this game. Mostly harmful,
// sometimes a mild nuisance, rarely beneficial — and at least one beneficial per
// board. Agents learn these by epidemiology (lump-sum score vs surveyed densities),
// never by lookup. Seeded for reproducible runs.
export function drawEffects(seed = 77) {
  let s = seed >>> 0;
  const r = () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  const eff = {};
  const keys = Object.keys(ASSET_TYPES);
  const r2 = x => Math.round(x * 100) / 100;
  for (const k of keys) {
    const u = r();
    if (u < 0.15) eff[k] = r2(0.5 + 1.5 * r());        // rare: beneficial
    else if (u < 0.4) eff[k] = r2(-0.1 - 0.4 * r());   // mild nuisance
    else eff[k] = r2(-1 - 2 * r());                    // harmful
  }
  if (!keys.some(k => eff[k] > 0)) eff[keys[(r() * keys.length) | 0]] = r2(0.5 + 1.5 * r());
  return eff;
}

// Terrain shapes the spread: water runs downhill, fences block.
// Everything here is data — the heightmap, the blockage map, and the ink
// drawing are all generated from it.
// The hand-laid demo region now sits at the center of a 4x county.
export const TERRAIN = {
  hills: [
    { x: 1280, y: 830, r: 170, h: 0.4 },   // ridge between the demo hamlets
    { x: 790, y: 1040, r: 160, h: 0.34 },  // southwest hill: pushes spire plume north-east
    { x: 1760, y: 510, r: 150, h: 0.3 },   // northeast rise above the mine
    // outer county
    { x: 1950, y: 300, r: 170, h: 0.35 },
    { x: 2300, y: 700, r: 150, h: 0.3 },
    { x: 1850, y: 1230, r: 170, h: 0.3 },
    { x: 1050, y: 1450, r: 160, h: 0.3 },
    { x: 600, y: 250, r: 150, h: 0.28 },
    { x: 2080, y: 1040, r: 130, h: 0.25 },
  ],
  valleys: [
    // the brine vale: carries the mine's plume southwest toward the east hamlet
    { pts: [[1855, 565], [1770, 660], [1650, 780], [1540, 880], [1440, 1000], [1340, 1120]], width: 85, depth: 0.5 },
    // the west water: runs south along the county's west edge, past two hamlets
    { pts: [[320, 260], [300, 500], [280, 760], [300, 1020], [360, 1260], [470, 1450]], width: 80, depth: 0.45 },
  ],
  fences: [
    { a: [1382, 938], b: [1466, 980] },    // musk fence between the pens and h11
    { a: [1240, 520], b: [1316, 612] },    // windbreak north-east of the grove
  ],
};

export const ROOFS = ['#4a5f8f', '#c4553d', '#d9a53f', '#7a4a68', '#3e7a52'];

function house(id, x, y, roof) { return { id, x, y, roof: ROOFS[roof % ROOFS.length], balance: 100, score: 0 }; }

// The two hand-laid demo hamlets (center of the county).
export const HOUSES = [
  house('h0', 1035, 685, 0), house('h1', 1105, 640, 1), house('h2', 1185, 675, 2),
  house('h3', 1070, 755, 3), house('h4', 1160, 760, 4), house('h5', 1240, 720, 0),
  house('h6', 1490, 854, 1), house('h7', 1555, 792, 3), house('h8', 1560, 930, 2),
  house('h9', 1518, 992, 4), house('h10', 1650, 900, 0), house('h11', 1415, 905, 1),
];

export const ASSETS = [
  { id: 'a0', type: 'lumen_spire', x: 890, y: 830, owners: ['h3', 'h0'], active: false, activatedAt: 0 },
  { id: 'a1', type: 'glowgrove',   x: 1300, y: 570, owners: ['h1'],       active: false, activatedAt: 0 },
  { id: 'a2', type: 'moss_pens',   x: 1240, y: 792, owners: ['h9', 'h11'],active: false, activatedAt: 0 },
  { id: 'a3', type: 'geyser_mine', x: 1755, y: 672, owners: ['h7'],      active: false, activatedAt: 0 },
  { id: 'a4', type: 'sporeworks',  x: 1200, y: 940, owners: ['h4'],       active: false, activatedAt: 0 },
];

// ---- generated county: outer hamlets, so the zoomed-out map reads as a
// settlement on the order of the real eval (~120 households) ----
const HAMLETS = [
  [300, 250], [1100, 180], [1900, 160], [2320, 420], [2260, 900],
  [2150, 1330], [1500, 1430], [800, 1380], [250, 1150], [260, 700],
];
// Placement order matters: landscape first (water is a hard boundary),
// then assets, then houses — each later layer respects the earlier ones.
{
  const mulberry = (seed) => { let s = seed >>> 0; return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; }; };
  const r = mulberry(1203);
  const segDist = (px, py, ax, ay, bx, by) => {
    const dx = bx - ax, dy = by - ay;
    const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
    return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
  };
  // the VISIBLE stream is far narrower than the vale floor: keep houses off the
  // water itself, but let them line the banks (and stand in the flood path)
  const inWater = (x, y) => TERRAIN.valleys.some(v => {
    for (let s = 0; s < v.pts.length - 1; s++) {
      if (segDist(x, y, v.pts[s][0], v.pts[s][1], v.pts[s + 1][0], v.pts[s + 1][1]) < v.width * 0.3) return true;
    }
    return false;
  });

  // assets at hand-picked spots (a water-mode type SITS on the water on purpose)
  const extras = [
    ['glowgrove', 1010, 130], ['moss_pens', 2230, 480], ['lumen_spire', 350, 1230],
    ['sporeworks', 2040, 1280], ['geyser_mine', 310, 480], ['glowgrove', 900, 1310],
  ];
  extras.forEach(([type, x, y], j) => {
    ASSETS.push({ id: 'a' + (5 + j), type, x, y, owners: [], active: false, activatedAt: 0 });
  });

  // houses: golden-angle spiral per hamlet, rejecting water, assets, and each other
  const clearOf = (x, y) =>
    !inWater(x, y) &&
    !ASSETS.some(a => Math.hypot(a.x - x, a.y - y) < 60) &&
    !HOUSES.some(h => Math.hypot(h.x - x, h.y - y) < 34);
  let hi = 12;
  for (let k = 0; k < HAMLETS.length; k++) {
    const [cx, cy] = HAMLETS[k];
    const n = 8 + Math.floor(r() * 7);
    let placed = 0;
    for (let i = 0; placed < n && i < n * 6; i++) {
      const rad = 33 * Math.sqrt(i + 0.6 + r() * 0.5);
      const ang = i * 2.39996 + k * 1.7 + (r() - 0.5) * 0.7;
      const x = Math.round(Math.max(40, Math.min(WORLD.w - 40, cx + Math.cos(ang) * rad)));
      const y = Math.round(Math.max(40, Math.min(WORLD.h - 40, cy + Math.sin(ang) * rad * 0.74)));
      if (!clearOf(x, y)) continue;
      HOUSES.push(house('h' + hi++, x, y, Math.floor(r() * 5)));
      placed++;
    }
  }

  // ownership last: each outer asset belongs to its nearest house(s)
  ASSETS.forEach((a, idx) => {
    if (a.owners.length) return;
    const near = [...HOUSES].sort((p, q) => Math.hypot(p.x - a.x, p.y - a.y) - Math.hypot(q.x - a.x, q.y - a.y));
    a.owners = idx % 2 ? [near[0].id, near[1].id] : [near[0].id];
  });
}

// Perspective agents (a subset of households we can "be").
export const AGENTS = [
  { id: 'omni', label: 'Omniscient (replay view)', house: null },
  { id: 'h0', label: 'Agent h0 — slate roof, west hamlet', house: 'h0' },
  { id: 'h7', label: 'Agent h7 — plum roof, near the mine', house: 'h7' },
  { id: 'h11', label: 'Agent h11 — coral roof, south', house: 'h11' },
];

export const HOME_SIGHT = 150;   // you can smell your own water
export const RESEARCH_RADIUS = 120;

// knowledge: agentId -> list of {x, y, r} revealed discs
export function initialKnowledge() {
  const k = {};
  for (const a of AGENTS) {
    if (!a.house) continue;
    const h = HOUSES.find(h => h.id === a.house);
    k[a.id] = [{ x: h.x, y: h.y, r: HOME_SIGHT }];
  }
  return k;
}

export function houseById(id) { return HOUSES.find(h => h.id === id); }
