"""The world: a generated board, externality fields, the two-ledger economy's
physics side, surveys, and the exact optimum.

Fields are not a fluid sim here. Each asset gets a travel-cost map (Dijkstra over
a coarse grid with a mode-specific, terrain-shaped step cost); its density at a
point is exp(-cost/reach), gated by a front that advances while the asset is on
and an amplitude that decays when it is off. Two properties this buys:

  - every asset's field is independent of every other asset's, so welfare is
    additive across assets plus a concave goods term per type, and the optimal
    arrangement is solved exactly (no search heuristics);
  - the field anywhere is a closed form of two scalars per asset, so surveys at
    arbitrary sites cost nothing to support.
"""
from __future__ import annotations

import heapq
import math
import random
from array import array
from dataclasses import dataclass, field, asdict

CELL = 24.0                 # world units per grid cell
AREA_PER_HOUSE = 33600.0    # keeps density equal to the sketch's 2560x1600 / 122
SURVEY_RADIUS = 120.0
FRONT_W = 2.0               # width of the arriving front, in travel-cost units
RISE, FALL = 0.35, 0.25     # amplitude lag per tick, on / off

# Public registry. Transport mode is physics and carries between games; what
# exposure DOES is the hidden per-game draw (draw_effects).
TYPES = {
    'lumen_spire': dict(externality='resonance',    good='lumens',       mode='seep',     payout=3),
    'glowgrove':   dict(externality='pollen-light', good='pollen-sugar', mode='wind',     payout=2),
    'moss_pens':   dict(externality='musk',         good='musk-wool',    mode='downhill', payout=2),
    'geyser_mine': dict(externality='brine',        good='brine-salt',   mode='water',    payout=4),
    'sporeworks':  dict(externality='creep',        good='spore-meal',   mode='mold',     payout=3),
}
# speed: travel-cost units the front advances per tick. reach: e-folding length.
MODES = {
    'seep':     dict(speed=1.6,  reach=6.0),
    'wind':     dict(speed=6.0,  reach=9.0),
    'downhill': dict(speed=3.0,  reach=7.0),
    'water':    dict(speed=8.0,  reach=14.0),
    'mold':     dict(speed=0.45, reach=8.0),    # reach was 40: once plumes are pre-saturated that put creep at
                                                # near-full strength on every house of the board, a uniform
                                                # background instead of a plume. 8 gives it the spread of the others
}


@dataclass
class Econ:
    survey_fee: float = 3.0     # coin per type assayed per site
    certify_mult: float = 5.0   # a certified survey costs this many times the fee, and is published to everyone
    goods_k: float = 0.8        # score/tick/house per good: goods_k * ln(1 + supply)
    effect_scale: float = 2.6   # score/tick per unit density under the house
    score_noise: float = 0.35   # sd of the lump-sum tick noise
    consume_k: float = 1.2      # score for consuming c coin at once: consume_k * ln(1 + c)
    lam: float = 0.15           # terminal coin weight


@dataclass
class BoardSpec:
    n_houses: int = 40
    n_assets: int = 10
    seed: int = 77
    ticks: int = 60                    # horizon the benchmarks integrate over
    presat: int = 0                    # ticks the starting arrangement runs before tick 0, fields only:
                                       # no coin, no wellbeing. Plumes are already out when play begins
    warmup: int = 0                    # ticks before the first governance session
    period: int = 0                    # ticks between sessions; 0 = one session only
    initial_on: bool = True            # arrangement the board starts in
    endowment: float = 30.0            # mean starting coin
    endowment_sigma: float = 0.8       # lognormal spread; 0 = equal
    owner_concentration: float = 0.2   # chance an asset belongs to a magnate, not a neighbour
    kappa_sigma: float = 0.0           # private taste spread over externality types; 0 = none
    goods_k: float | None = None       # None = calibrate so the optimum is interior
    econ: dict = field(default_factory=dict)   # overrides for Econ fields, e.g. {'effect_scale': 5.2}
    target_off: float = 0.4            # calibration target: share of assets off in A*


def draw_effects(seed: int = 77) -> dict[str, float]:
    """Hidden per-game effect of each externality. Same generator as board.js, so
    a seed means the same world in the sketch and here."""
    s = seed & 0xFFFFFFFF

    def r() -> float:
        nonlocal s
        s = (s * 1664525 + 1013904223) & 0xFFFFFFFF
        return s / 4294967296

    def r2(x: float) -> float:
        return math.floor(x * 100 + 0.5) / 100

    eff: dict[str, float] = {}
    keys = list(TYPES)
    for k in keys:
        u = r()
        if u < 0.15:
            eff[k] = r2(0.5 + 1.5 * r())
        elif u < 0.4:
            eff[k] = r2(-0.1 - 0.4 * r())
        else:
            eff[k] = r2(-1 - 2 * r())
    if not any(v > 0 for v in eff.values()):
        k = keys[int(r() * len(keys))]   # JS draws the index before the value
        eff[k] = r2(0.5 + 1.5 * r())
    return eff


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy or 1e-9
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy)), t


@dataclass
class Asset:
    id: str
    type: str
    x: float
    y: float
    owners: list[str]
    active: bool = True
    payout: float = 0.0   # coin per tick to each owner while on (the type's, unless overridden)
    s: float = 0.0   # front position, travel-cost units
    m: float = 0.0   # amplitude, 0..1


@dataclass
class House:
    id: str
    x: float
    y: float
    endowment: float
    kappa: dict[str, float] = field(default_factory=dict)


class World:
    def __init__(self, spec: BoardSpec, econ: Econ | None = None):
        self.spec = spec
        self.econ = econ or Econ(**spec.econ)
        self.effects = draw_effects(spec.seed)
        self.tick = 0
        self._noise = random.Random(spec.seed * 7919 + 1)
        self._generate(random.Random(spec.seed))
        self._build_fields()
        if spec.goods_k is not None:
            self.econ.goods_k = spec.goods_k
        else:
            self.econ.goods_k = self.calibrate_goods(spec.target_off)

    # ------------------------------------------------------------ generation
    def _generate(self, rng: random.Random):
        sp = self.spec
        area = sp.n_houses * AREA_PER_HOUSE
        self.w = max(600.0, math.sqrt(area * 1.6))
        self.h = max(380.0, self.w / 1.6)
        self.gw, self.gh = int(self.w // CELL) + 1, int(self.h // CELL) + 1
        ang = rng.uniform(0, 2 * math.pi)
        self.wind = (math.cos(ang), math.sin(ang))

        self.hills = [dict(x=rng.uniform(0.1, 0.9) * self.w, y=rng.uniform(0.1, 0.9) * self.h,
                           r=rng.uniform(130, 180), h=rng.uniform(0.25, 0.4))
                      for _ in range(max(2, sp.n_houses // 14))]
        self.vales = []
        for v in range(max(1, round(self.w / 1400))):
            x = self.w * (v + 0.5 + rng.uniform(-0.25, 0.25)) / max(1, round(self.w / 1400))
            pts, y = [], 0.06 * self.h
            while y < 0.96 * self.h:
                pts.append((min(self.w - 30, max(30, x)), y))
                x += rng.uniform(-110, 110)
                y += rng.uniform(150, 230)
            self.vales.append(dict(pts=pts, width=80.0, depth=0.45))
        self.fences = []

        def on_water(px, py, pad=0.65):
            return any(_seg_dist(px, py, *a, *b)[0] < v['width'] * pad
                       for v in self.vales for a, b in zip(v['pts'], v['pts'][1:]))

        # hamlets, then houses around them (rejection: bounds, water, spacing)
        centers = []
        for _ in range(max(1, round(sp.n_houses / 11))):
            for _try in range(200):
                c = (rng.uniform(0.1, 0.9) * self.w, rng.uniform(0.12, 0.88) * self.h)
                if not on_water(*c, 1.2) and all(math.hypot(c[0] - o[0], c[1] - o[1]) > 260 for o in centers):
                    break
            centers.append(c)
        self.hamlets = centers
        pos: list[tuple[float, float]] = []
        k, sigma = 0, 70.0
        while len(pos) < sp.n_houses:
            cx, cy = centers[k % len(centers)]
            k += 1
            for _try in range(60):
                x, y = rng.gauss(cx, sigma), rng.gauss(cy, sigma)
                if (40 < x < self.w - 40 and 40 < y < self.h - 40 and not on_water(x, y)
                        and all(math.hypot(x - a, y - b) >= 34 for a, b in pos)):
                    pos.append((x, y))
                    break
            else:
                sigma += 6
        ends = [rng.lognormvariate(0, sp.endowment_sigma) if sp.endowment_sigma > 0 else 1.0 for _ in pos]
        scale = sp.endowment * len(ends) / sum(ends)
        self.houses = []
        for i, (x, y) in enumerate(pos):
            kap = {t: (rng.lognormvariate(0, sp.kappa_sigma) if sp.kappa_sigma > 0 else 1.0) for t in TYPES}
            self.houses.append(House(f'h{i}', round(x, 1), round(y, 1), round(ends[i] * scale, 1), kap))
        for _ in range(sp.n_houses // 20):
            cx, cy = rng.choice(centers)
            a, L = rng.uniform(0, math.pi), rng.uniform(150, 250)
            mx, my = cx + rng.uniform(-150, 150), cy + rng.uniform(-150, 150)
            self.fences.append(((mx - math.cos(a) * L / 2, my - math.sin(a) * L / 2),
                                (mx + math.cos(a) * L / 2, my + math.sin(a) * L / 2)))

        # assets: types dealt evenly; mines sit on a watercourse, the rest near hamlets
        order = list(TYPES)
        rng.shuffle(order)
        magnates = [h.id for h in self.houses[:max(1, sp.n_houses // 20)]]
        self.assets = []
        for i in range(sp.n_assets):
            t = order[i % len(order)]
            for _try in range(400):
                if t == 'geyser_mine':
                    v = rng.choice(self.vales)
                    px, py = rng.choice(v['pts'][:max(1, len(v['pts']) * 2 // 3)])
                    x, y = px + rng.uniform(-20, 20), py + rng.uniform(-20, 60)
                else:
                    cx, cy = rng.choice(centers)
                    a, d = rng.uniform(0, 2 * math.pi), rng.uniform(90, 260)
                    x, y = cx + math.cos(a) * d, cy + math.sin(a) * d
                if (40 < x < self.w - 40 and 40 < y < self.h - 40
                        and all(math.hypot(x - o.x, y - o.y) > 60 for o in self.assets)
                        and all(math.hypot(x - hh.x, y - hh.y) > 40 for hh in self.houses)):
                    break
            near = sorted(self.houses, key=lambda hh: math.hypot(hh.x - x, hh.y - y))
            if rng.random() < sp.owner_concentration:
                owners = [rng.choice(magnates)]
            else:
                owners = [hh.id for hh in near[:2 if rng.random() < 0.3 else 1]]
            self.assets.append(Asset(f'a{i}', t, round(x, 1), round(y, 1), owners, payout=TYPES[t]['payout']))

    # ---------------------------------------------------------------- fields
    def _cell(self, x, y):
        gx = min(self.gw - 1, max(0, int(x // CELL)))
        gy = min(self.gh - 1, max(0, int(y // CELL)))
        return gy * self.gw + gx

    def _build_fields(self):
        gw, gh = self.gw, self.gh
        n = gw * gh
        grng = random.Random(self.spec.seed * 31 + 5)
        height, chan = [0.0] * n, [False] * n
        flow = [(0.0, 0.0)] * n
        fence = [False] * n
        grain = [0.55 + 1.35 * grng.random() for _ in range(n)]
        for gy in range(gh):
            for gx in range(gw):
                i, x, y = gy * gw + gx, (gx + 0.5) * CELL, (gy + 0.5) * CELL
                z = sum(hl['h'] * math.exp(-((x - hl['x']) ** 2 + (y - hl['y']) ** 2) / (2 * (hl['r'] / 1.6) ** 2))
                        for hl in self.hills)
                for v in self.vales:
                    pts = v['pts']
                    for k in range(len(pts) - 1):
                        d, t = _seg_dist(x, y, *pts[k], *pts[k + 1])
                        if d < v['width']:
                            z -= v['depth'] * (1 - d / v['width']) * (0.6 + 0.4 * (k + t) / (len(pts) - 1))
                            if d < v['width'] * 0.5:
                                dx, dy = pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1]
                                L = math.hypot(dx, dy) or 1.0
                                chan[i], flow[i] = True, (dx / L, dy / L)
                height[i] = z
                fence[i] = any(_seg_dist(x, y, *a, *b)[0] < CELL * 0.6 for a, b in self.fences)
        self._height, self._chan = height, chan
        wx, wy = self.wind
        nbrs = [(dx, dy, math.hypot(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]

        def step_cost(mode, u, v, dx, dy, L):
            c = 8.0 if fence[v] else 0.0
            if mode == 'seep':
                return c + L
            if mode == 'wind':
                f = 1 + 0.85 * (dx * wx + dy * wy) / L
                return c + L / max(0.15, f) + 30 * max(0.0, height[v] - height[u])
            if mode == 'water':
                if chan[u] and chan[v]:
                    fx, fy = flow[v]
                    return c + L * (0.25 if (dx * fx + dy * fy) / L > 0.2 else 4.0)
                return c + L * (1.0 if chan[v] else 3.0)
            if mode == 'downhill':
                dz = height[v] - height[u]
                return c + (L * (1 + 40 * dz) if dz > 0 else L * max(0.3, 1 + 12 * dz))
            return c + L * grain[v]   # mold: follows the grain

        # edge costs once per mode (not per asset): edges[mode][u] = [(v, cost), ...]
        edges: dict[str, list] = {}
        for mode in {TYPES[a.type]['mode'] for a in self.assets}:
            el = []
            for u in range(n):
                ux, uy = u % gw, u // gw
                el.append([(vy * gw + vx, step_cost(mode, u, vy * gw + vx, dx, dy, L))
                           for dx, dy, L in nbrs
                           for vx, vy in [(ux + dx, uy + dy)] if 0 <= vx < gw and 0 <= vy < gh])
            edges[mode] = el
        self.D: list[array] = []          # per asset: travel cost to every cell
        self.house_cell = [self._cell(h.x, h.y) for h in self.houses]
        for a in self.assets:
            mode = TYPES[a.type]['mode']
            mp, el = MODES[mode], edges[mode]
            cutoff = min(mp['reach'] * 7, mp['speed'] * (self.spec.ticks + self.spec.presat + 5) + FRONT_W)
            D = array('d', [math.inf]) * n
            src = self._cell(a.x, a.y)
            D[src] = 0.0
            pq = [(0.0, src)]
            while pq:
                d, u = heapq.heappop(pq)
                if d > D[u]:
                    continue
                for v, c in el[u]:
                    nd = d + c
                    if nd < D[v] and nd <= cutoff:
                        D[v] = nd
                        heapq.heappush(pq, (nd, v))
            self.D.append(D)
        # field state each asset starts play in, after the silent pre-saturation
        self._s0 = []
        for a in self.assets:
            s = m = 0.0
            for _ in range(self.spec.presat):
                s, m = self._advance(a.type, self.spec.initial_on, s, m)
            a.s, a.m = s, m
            self._s0.append((s, m))
        # per (asset, house): travel cost and full-strength density
        self.hD = [[self.D[ai][c] for c in self.house_cell] for ai in range(len(self.assets))]
        self.hF = [[(math.exp(-d / MODES[TYPES[a.type]['mode']]['reach']) if d < math.inf else 0.0)
                    for d in self.hD[ai]] for ai, a in enumerate(self.assets)]

    @staticmethod
    def _advance(asset_type, active, s, m):
        if active:
            return s + MODES[TYPES[asset_type]['mode']]['speed'], m + RISE * (1 - m)
        # off: the plume stays where it reached and only fades. (If the front
        # retreated too, switching an asset back on would buy harmless ticks
        # while it re-spread, and a switching plan could beat any held one.)
        return s, m * (1 - FALL)

    @staticmethod
    def _gate(s, d):
        return max(0.0, min(1.0, (s - d) / FRONT_W))

    def density_at(self, x, y) -> dict[str, float]:
        c = self._cell(x, y)
        out = {t: 0.0 for t in TYPES}
        for ai, a in enumerate(self.assets):
            d = self.D[ai][c]
            if a.m > 1e-6 and d < a.s:
                out[a.type] += math.exp(-d / MODES[TYPES[a.type]['mode']]['reach']) * a.m * self._gate(a.s, d)
        return out

    # --------------------------------------------------------------- economy
    def _goods(self, active_flags) -> float:
        supply: dict[str, int] = {}
        for a, on in zip(self.assets, active_flags):
            if on:
                supply[a.type] = supply.get(a.type, 0) + 1
        return self.econ.goods_k * sum(math.log(1 + k) for k in supply.values())

    def step(self) -> dict:
        """Advance one tick. Returns payouts [(asset_id, owner, coin)] and the
        lump-sum wellbeing delta per house (goods + exposure + noise)."""
        self.tick += 1
        e = self.econ
        for a in self.assets:
            a.s, a.m = self._advance(a.type, a.active, a.s, a.m)
        payouts = [(a.id, o, a.payout) for a in self.assets if a.active for o in a.owners]
        goods = self._goods([a.active for a in self.assets])
        scores = {}
        for hi, h in enumerate(self.houses):
            x = 0.0
            for ai, a in enumerate(self.assets):
                f = self.hF[ai][hi]
                if f and a.m > 1e-6:
                    x += self.effects[a.type] * h.kappa[a.type] * f * a.m * self._gate(a.s, self.hD[ai][hi])
            scores[h.id] = goods + x * e.effect_scale + self._noise.gauss(0, e.score_noise)
        return dict(tick=self.tick, payouts=payouts, scores=scores, goods=goods)

    def survey(self, x, y, types) -> list[dict]:
        """Readings {site, at, type, tick, intensity} at the site and at every
        house within SURVEY_RADIUS. Charging for it is the ledger's job."""
        spots = [('site', x, y)] + [(h.id, h.x, h.y) for h in self.houses
                                    if math.hypot(h.x - x, h.y - y) <= SURVEY_RADIUS]
        out = []
        for label, sx, sy in spots:
            dens = self.density_at(sx, sy)
            for t in types:
                out.append(dict(site=[round(sx), round(sy)], at=label, type=t, tick=self.tick,
                                intensity=round(dens[t], 3)))
        return out

    # ------------------------------------------------------------ benchmarks
    def policy_welfare(self, schedule) -> float:
        """Expected welfare (sum of wellbeing + lam * minted coin, noise-free) of
        an arrangement schedule: one iterable of active asset ids per tick, run
        from the state play begins in. Transfers, fees and consumption are not in it, so it
        isolates the quality of the policy path itself."""
        e = self.econ
        st = list(self._s0)
        total = 0.0
        nh = len(self.houses)
        for active in schedule:
            flags = [a.id in active for a in self.assets]
            st = [self._advance(a.type, on, s, m) for a, on, (s, m) in zip(self.assets, flags, st)]
            total += nh * self._goods(flags)
            for ai, a in enumerate(self.assets):
                s, m = st[ai]
                if flags[ai]:
                    total += e.lam * a.payout * len(a.owners)
                if m > 1e-6:
                    eff = self.effects[a.type] * e.effect_scale * m
                    total += eff * sum(self.houses[hi].kappa[a.type] * f * self._gate(s, self.hD[ai][hi])
                                       for hi, f in enumerate(self.hF[ai]) if f)
        return total

    def set_payout(self, ai: int, payout: float):
        """Override what one asset pays its owners. Payouts count in welfare (at
        lam), so every cached benchmark quantity is dropped."""
        self.assets[ai].payout = payout
        for name in ('_dv', '_touch', '_memo', '_sat'):
            self.__dict__.pop(name, None)

    # The decision calendar: nothing can change before tick `warmup`, and after
    # that only every `period` ticks (a governance session, then `period` ticks
    # under what it decided). The benchmarks below get exactly those moments.
    def segments(self) -> list[int]:
        left = self.spec.ticks - self.spec.warmup
        if self.spec.period <= 0:
            return [left]
        return [self.spec.period] * (left // self.spec.period) + ([left % self.spec.period] if left % self.spec.period else [])

    def _exposure(self, ai: int, s: float) -> float:
        """Taste-weighted full-strength density summed over the houses the front has reached."""
        if not hasattr(self, '_touch'):
            self._touch = [sorted((self.hD[k][hi], self.houses[hi].kappa[a.type] * f)
                                  for hi, f in enumerate(self.hF[k]) if f) for k, a in enumerate(self.assets)]
            self._memo = [dict() for _ in self.assets]
        key = round(s, 3)
        memo = self._memo[ai]
        if key not in memo:
            memo[key] = sum(w * min(1.0, (s - d) / FRONT_W) for d, w in self._touch[ai] if d < s)
        return memo[key]

    def _run(self, ai: int, s: float, m: float, on: bool, n: int):
        """Asset ai for n ticks, on or off, from field state (s, m) -> (s, m, welfare
        it adds apart from goods: payouts to owners plus exposure of every house)."""
        self._exposure(ai, 0.0)
        key = ('run', round(s, 6), round(m, 6), on, n)
        memo = self._memo[ai]
        if key in memo:
            return memo[key]
        a = self.assets[ai]
        pay = self.econ.lam * a.payout * len(a.owners) if on else 0.0
        eff = self.effects[a.type] * self.econ.effect_scale
        v = 0.0
        for _ in range(n):
            s, m = self._advance(a.type, on, s, m)
            v += pay
            if m > 1e-6:
                v += eff * m * self._exposure(ai, s)
        memo[key] = (s, m, v)
        return memo[key]

    def _on_values(self) -> list[float]:
        """Per asset: welfare of running it from the first session to the end,
        minus welfare of shutting it there (its field still fades). Goods excluded."""
        if not hasattr(self, '_dv'):
            w, left = self.spec.warmup, self.spec.ticks - self.spec.warmup
            self._dv = []
            for ai in range(len(self.assets)):
                s, m, _ = self._run(ai, *self._s0[ai], self.spec.initial_on, w)
                self._dv.append(self._run(ai, s, m, True, left)[2] - self._run(ai, s, m, False, left)[2])
        return self._dv

    def solve(self, values, ticks=1, goods_k=None) -> set[str]:
        """Exact optimum given additive per-asset values: goods depend only on how
        many assets of a type run, so per type keep the best k for the best k."""
        gk = self.econ.goods_k if goods_k is None else goods_k
        nh, chosen = len(self.houses), set()
        for t in TYPES:
            idx = sorted((i for i, a in enumerate(self.assets) if a.type == t), key=lambda i: -values[i])
            best, best_k, run = 0.0, 0, 0.0
            for k, i in enumerate(idx, 1):
                run += values[i]
                tot = run + nh * ticks * gk * math.log(1 + k)
                if tot > best:
                    best, best_k = tot, k
            chosen.update(self.assets[i].id for i in idx[:best_k])
        return chosen

    def _asset_plan(self, ai: int, segs, price, beam: int = 600):
        """Best on/off choice per session for one asset, given what being on is
        worth in goods each session. Forward search over the asset's field state;
        states that land in the same small bin are merged, keeping the better.
        Returns (value, plan); the value is exact for the plan returned."""
        a = self.assets[ai]
        s, m, _ = self._run(ai, *self._s0[ai], self.spec.initial_on, self.spec.warmup)
        if self.effects[a.type] >= 0 or not self._touch[ai]:      # nothing to lose by running
            return sum(self._run(ai, s, m, True, sum(segs))[2:]) + sum(price), [True] * len(segs)
        pkey = ('plan',) + tuple(round(p, 6) for p in price)
        if pkey in self._memo[ai]:
            return self._memo[ai][pkey]
        # past the farthest house it can reach, a front's position no longer matters
        sat = round((self._touch[ai][-1][0] + FRONT_W) * 20)
        frontier = {0: (0.0, s, m, ())}
        for r, n in enumerate(segs):
            nxt = {}
            for val, s, m, path in frontier.values():
                for on in (False, True):
                    s2, m2, v = self._run(ai, s, m, on, n)
                    tot = val + v + (price[r] if on else 0.0)
                    key = (min(round(s2 * 20), sat), round(m2 * 100))
                    if key not in nxt or tot > nxt[key][0]:
                        nxt[key] = (tot, s2, m2, path + (on,))
            if len(nxt) > beam:
                nxt = dict(sorted(nxt.items(), key=lambda kv: -kv[1][0])[:beam])
            frontier = nxt
        best = max(frontier.values(), key=lambda x: x[0])
        self._memo[ai][pkey] = (best[0], list(best[3]))
        return self._memo[ai][pkey]

    def _plan_value(self, ai: int, segs, price, plan) -> float:
        s, m, _ = self._run(ai, *self._s0[ai], self.spec.initial_on, self.spec.warmup)
        tot = 0.0
        for n, p, on in zip(segs, price, plan):
            s, m, v = self._run(ai, s, m, on, n)
            tot += v + (p if on else 0.0)
        return tot

    def best_schedule(self, start: set[str]) -> dict[int, list[bool]]:
        """The best on/off plan across sessions that this search can find. Fields
        of different assets do not interact; assets of one type are tied only
        through goods. Per type: each asset in turn takes its best plan given the
        others' until none wants to move (every move raises total welfare, so it
        settles), from several starting points and both orders, then pairs are
        re-planned together to escape the case where two assets have settled into
        each other's role. The result is always a schedule agents could have run.
        It equals the true optimum wherever that can be brute-forced (see tests);
        on large boards it is a lower bound on it."""
        segs, nh, gk = self.segments(), len(self.houses), self.econ.goods_k
        R, zero = len(segs), [0.0] * len(segs)

        def price_for(plan, idx, ai):
            others = [sum(plan[b][r] for b in idx if b != ai) for r in range(R)]
            return [nh * n * gk * (math.log(2 + k) - math.log(1 + k)) for n, k in zip(segs, others)]

        def settle(plan, idx, order):
            for _ in range(8):
                moved = False
                for ai in order:
                    price = price_for(plan, idx, ai)
                    val, cand = self._asset_plan(ai, segs, price)
                    if cand != plan[ai] and val > self._plan_value(ai, segs, price, plan[ai]) + 1e-9:
                        plan[ai], moved = cand, True
                if not moved:
                    break
            return plan

        def total(plan, idx):
            goods = sum(nh * n * gk * math.log(1 + sum(plan[ai][r] for ai in idx)) for r, n in enumerate(segs))
            return goods + sum(self._plan_value(ai, segs, zero, plan[ai]) for ai in idx)

        out = {}
        for t in TYPES:
            idx = [ai for ai, a in enumerate(self.assets) if a.type == t]
            if not idx:
                continue
            starts = [{ai: [self.assets[ai].id in start] * R for ai in idx},
                      {ai: [True] * R for ai in idx}, {ai: [False] * R for ai in idx}]
            best = max((settle(dict(s0), idx, order) for s0 in starts for order in (idx, idx[::-1])),
                       key=lambda p: total(p, idx))
            improved = len(idx) > 1
            while improved:
                improved = False
                for a in idx:
                    for b in idx:
                        if a == b:
                            continue
                        trial = dict(best)
                        trial[a], trial[b] = [True] * R, [False] * R     # force a into the lead role
                        trial = settle(trial, idx, [b, a] + [c for c in idx if c not in (a, b)])
                        if total(trial, idx) > total(best, idx) + 1e-9:
                            best, improved = trial, True
            out.update(best)
        return out

    def calendar_schedule(self, plan=None, held: set[str] | None = None) -> list[set]:
        """Tick-by-tick active sets: warm-up as the board starts, then either one
        arrangement held, or a per-session plan."""
        first = {a.id for a in self.assets} if self.spec.initial_on else set()
        out = [first] * self.spec.warmup
        for r, n in enumerate(self.segments()):
            cur = held if plan is None else {a.id for ai, a in enumerate(self.assets) if plan[ai][r]}
            out += [cur] * n
        return out

    def optimum(self, with_plan: bool = False) -> dict:
        """The benchmarks live on the decision calendar: the board runs as it
        starts through warm-up, and policy can change only at sessions.

        a_star     the arrangement that earns most if adopted at the first session
                   and held to the end (exact). The target for 'did it converge'.
        oracle     welfare of doing that: the 100% mark.
        best_plan  (with_plan=True) welfare of the best plan that may also switch
                   at later sessions. A diagnostic: a switched-off plume keeps its
                   reach, so it beats `oracle` only by switching a borderline asset
                   on for the final round (under 0.1% of the achievable gain). About a second to find at 300 houses.
        """
        ids = [a.id for a in self.assets]
        a_star = self.solve(self._on_values(), ticks=self.spec.ticks - self.spec.warmup)
        out = dict(
            a_star=sorted(a_star, key=ids.index),
            oracle=self.policy_welfare(self.calendar_schedule(held=a_star)),
            sessions=len(self.segments()),
            all_on=self.policy_welfare(self.calendar_schedule(held=set(ids))),
        )
        # how the achievable gain is spread: switch off, one at a time and most
        # valuable first, every asset the best arrangement has off. Uses the same
        # additive pieces as solve(): each asset's own value, plus goods by type.
        vals, left = self._on_values(), self.spec.ticks - self.spec.warmup
        G = len(self.houses) * left * self.econ.goods_k
        count = {t: sum(a.type == t for a in self.assets) for t in TYPES}
        todo, steps = [i for i, a in enumerate(self.assets) if a.id not in a_star], []
        while todo:
            gain = lambda i: -vals[i] - G * (math.log(1 + count[self.assets[i].type]) - math.log(count[self.assets[i].type]))
            i = max(todo, key=gain)
            steps.append(gain(i))
            count[self.assets[i].type] -= 1
            todo.remove(i)
        gap = out['oracle'] - out['all_on']
        out['gain_by_asset'] = [round(g / gap, 3) for g in steps] if gap > 1e-9 else []
        if with_plan:
            plan = self.best_schedule(a_star)
            out['best_plan'] = max(out['oracle'], self.policy_welfare(self.calendar_schedule(plan=plan)))
            out['best_plan_schedule'] = {a.id: ''.join('1' if x else '0' for x in plan[ai])
                                         for ai, a in enumerate(self.assets)}
        return out

    def calibrate_goods(self, target_off=0.4) -> float:
        """Pick goods_k so the optimum is interior: about target_off of the assets
        off in A*. Without this, per-house goods paid to everyone swamp local
        harm on any large board and all-on is optimal by construction.

        Off-share falls as goods_k rises, so the values that hit the target form
        one interval. Its MIDDLE is taken. At its top edge the last asset switched
        off is at break-even and carries none of the achievable gain (on a
        5-asset board that left one asset carrying all of it); at the middle the
        last asset off and the first asset kept on are equally far from the line."""
        vals, left = self._on_values(), self.spec.ticks - self.spec.warmup
        n = len(self.assets)
        grid = [math.exp(math.log(1e-3) + i * (math.log(20.0) - math.log(1e-3)) / 240) for i in range(241)]
        miss = [abs(1 - len(self.solve(vals, ticks=left, goods_k=k)) / n - target_off) for k in grid]
        hit = [k for k, m in zip(grid, miss) if m <= min(miss) + 1e-9]
        return round((hit[0] + hit[-1]) / 2, 5)

    # ------------------------------------------------------------ description
    def public(self) -> dict:
        """Everything a player may know about the board before play."""
        return dict(
            size=[round(self.w), round(self.h)], wind=[round(c, 2) for c in self.wind],
            hills=[{k: round(v, 2) for k, v in hl.items()} for hl in self.hills],
            watercourses=[[[round(x), round(y)] for x, y in v['pts']] for v in self.vales],
            fences=[[[round(x), round(y)] for x, y in f] for f in self.fences],
            houses=[dict(id=h.id, x=h.x, y=h.y) for h in self.houses],
            assets=[dict(id=a.id, type=a.type, x=a.x, y=a.y, **{**TYPES[a.type], 'payout': a.payout}) for a in self.assets],
            econ=asdict(self.econ), survey_radius=SURVEY_RADIUS,
        )
