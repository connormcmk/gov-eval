// The board of a replay: paint under ink, as in the sketch.
//
// Ink reuses the sketch's own drawing code (goveval/js/scene.js: houses and the five asset glyphs)
// and its type registry (goveval/js/board.js: labels, pigments). Only terrain is redrawn here,
// because the sketch's terrain reads a hard-coded board and a replay's board comes from the runlog.
//
// Paint is NOT the sketch's fluid simulation. It draws the engine's own densities: per asset a
// travel-cost grid D, and per tick a front position s and an amplitude m, so that
//   density(cell) = exp(-D / reach) * m * clamp((s - D) / front_w, 0, 1)
// which is world.py's formula. In the mock the grid is smoothed and composited on a 2D canvas with
// the sketch's pigment model (paper * exp(-absorption)); the real viewer would hand the same
// densities to the sketch's composite shader.
import { Scene } from '../../js/scene.js';
import { ASSET_TYPES, ROOFS } from '../../js/board.js';

const INKSOFT = '#9a9180';
const PAPER = [0.993, 0.985, 0.964];
const hex01 = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);

class ReplayScene extends Scene {
  constructor(canvas, board) { super(canvas); this.board = board; }

  terrain(labels) {                    // the sketch's terrain(), reading the runlog's board instead of TERRAIN
    const ctx = this.ctx, b = this.board;
    const srand = (i, j) => { const s = Math.sin(i * 127.1 + j * 311.7) * 43758.5453; return s - Math.floor(s); };
    b.hills.forEach((h, hi) => {
      const count = Math.max(6, Math.round(h.r / 16)), mounds = [];
      for (let i = 0; i < count; i++) {
        const a = i * 2.39996 + hi, rad = h.r * 0.8 * Math.sqrt(srand(i, hi + 1));
        mounds.push({ mx: h.x + Math.cos(a) * rad, my: h.y + Math.sin(a) * rad * 0.68,
          s: (9 + 9 * (1 - rad / h.r)) * (0.8 + 0.4 * srand(i, hi + 2)), tree: srand(i, hi + 3) < 0.3 });
      }
      mounds.sort((p, q) => p.my - q.my);
      for (const m of mounds) {
        ctx.beginPath();
        ctx.moveTo(m.mx - m.s, m.my);
        ctx.quadraticCurveTo(m.mx - m.s * 0.5, m.my - m.s * 0.82, m.mx, m.my - m.s * 0.88);
        ctx.quadraticCurveTo(m.mx + m.s * 0.55, m.my - m.s * 0.78, m.mx + m.s, m.my);
        ctx.fillStyle = 'rgba(247,242,229,0.7)'; ctx.fill();
        ctx.strokeStyle = INKSOFT; ctx.lineWidth = 1.3; ctx.stroke();
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(m.mx + m.s * 0.28, m.my - m.s * 0.62); ctx.lineTo(m.mx + m.s * 0.5, m.my - m.s * 0.2);
        ctx.moveTo(m.mx + m.s * 0.52, m.my - m.s * 0.5); ctx.lineTo(m.mx + m.s * 0.72, m.my - m.s * 0.12);
        ctx.stroke();
        if (m.tree) {
          ctx.strokeStyle = '#7f8a6a'; ctx.lineWidth = 1.2;
          const tx = m.mx - m.s * 0.3, ty = m.my - m.s * 0.95;
          ctx.beginPath(); ctx.moveTo(tx, ty + 7); ctx.lineTo(tx, ty + 2); ctx.stroke();
          ctx.beginPath(); ctx.arc(tx, ty - 2, 4.4, 0, Math.PI * 2); ctx.stroke();
          ctx.strokeStyle = INKSOFT;
        }
      }
    });
    for (const pts of b.watercourses) {
      for (const pass of [{ c: 'rgba(127,156,201,0.32)', w: 6.5 }, { c: '#6c84ab', w: 1.3 }]) {
        ctx.strokeStyle = pass.c; ctx.lineWidth = pass.w;
        ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length - 1; i++) {
          const xc = (pts[i][0] + pts[i + 1][0]) / 2, yc = (pts[i][1] + pts[i + 1][1]) / 2;
          ctx.quadraticCurveTo(pts[i][0] + Math.sin(i * 3.7) * 10, pts[i][1] + Math.cos(i * 2.9) * 10, xc, yc);
        }
        ctx.lineTo(pts[pts.length - 1][0], pts[pts.length - 1][1]); ctx.stroke();
      }
      ctx.strokeStyle = '#8f9a78'; ctx.lineWidth = 1.1;
      for (let i = 0; i < pts.length - 1; i++) for (const t of [0.3, 0.7]) {
        const x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t, y = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t;
        const side = (i + Math.round(t)) % 2 ? 1 : -1, ox = side * 34, oy = -side * 6;
        ctx.beginPath(); ctx.moveTo(x + ox - 3, y + oy); ctx.lineTo(x + ox, y + oy - 5); ctx.lineTo(x + ox + 3, y + oy); ctx.stroke();
      }
    }
    ctx.strokeStyle = '#2b2b2b';
    for (const [a, c] of b.fences) {
      const dx = c[0] - a[0], dy = c[1] - a[1], n = Math.max(2, Math.round(Math.hypot(dx, dy) / 15));
      ctx.lineWidth = 1.1; ctx.beginPath(); ctx.moveTo(a[0], a[1] - 5); ctx.lineTo(c[0], c[1] - 5); ctx.stroke();
      ctx.lineWidth = 1.8;
      for (let i = 0; i <= n; i++) {
        const x = a[0] + dx * i / n, y = a[1] + dy * i / n;
        ctx.beginPath(); ctx.moveTo(x, y - 9); ctx.lineTo(x, y + 1); ctx.stroke();
      }
    }
    // wind: a small arrow in the corner (the board's `wind` is a unit vector)
    const [wx, wy] = b.wind, cx = 46, cy = b.size[1] - 40;
    ctx.strokeStyle = INKSOFT; ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.moveTo(cx - wx * 16, cy - wy * 16); ctx.lineTo(cx + wx * 16, cy + wy * 16);
    const ang = Math.atan2(wy, wx);
    for (const d of [2.6, -2.6]) { ctx.moveTo(cx + wx * 16, cy + wy * 16); ctx.lineTo(cx + wx * 16 + Math.cos(ang + d) * 7, cy + wy * 16 + Math.sin(ang + d) * 7); }
    ctx.stroke();
    if (labels) { ctx.font = '15px Caveat, cursive'; ctx.fillStyle = INKSOFT; ctx.textAlign = 'center'; ctx.fillText('wind', cx, cy + 32); ctx.textAlign = 'start'; }
  }
}

export class BoardView {
  constructor(stack, paint, ink, game) {
    this.stack = stack; this.paint = paint; this.ink = ink; this.game = game;
    this.board = game.board;
    [this.w, this.h] = game.board.size;
    this.scene = new ReplayScene(ink, game.board);
    this.houses = game.board.houses.map((h, i) => ({ ...h, roof: ROOFS[i % ROOFS.length], tint: null }));
    this.assets = game.board.assets.map(a => ({ ...a, active: true, owners: game.hidden.owners[a.id] }));
    this.rich = (game.hidden.rich_owner || {}).owner || null;   // spectator view only: players are not told
    this.selected = null;
    this._prepPaint();
  }

  // ---- fields
  _prepPaint() {
    const g = this.game.grid, q = Math.max(2, this.w / 440);
    const PW = this.PW = Math.round(this.w / q), PH = this.PH = Math.round(this.h / q);
    this.paint.width = PW; this.paint.height = PH;
    this.pctx = this.paint.getContext('2d');
    this.img = this.pctx.createImageData(PW, PH);
    const FAR = 1e4;
    this.layers = this.assets.map(a => {
      const D = g.D[a.id], reach = g.reach[a.id];
      const at = (gx, gy) => { const d = D[Math.max(0, Math.min(g.gh - 1, gy)) * g.gw + Math.max(0, Math.min(g.gw - 1, gx))]; return d < 0 ? FAR : d / 100; };
      const Du = new Float32Array(PW * PH);
      for (let py = 0; py < PH; py++) for (let px = 0; px < PW; px++) {
        const fx = (px + 0.5) * q / g.cell - 0.5, fy = (py + 0.5) * q / g.cell - 0.5;   // bilinear between cell centres
        const x0 = Math.floor(fx), y0 = Math.floor(fy), tx = fx - x0, ty = fy - y0;
        Du[py * PW + px] = (at(x0, y0) * (1 - tx) + at(x0 + 1, y0) * tx) * (1 - ty) + (at(x0, y0 + 1) * (1 - tx) + at(x0 + 1, y0 + 1) * tx) * ty;
      }
      const Fu = Du.map(d => Math.exp(-d / reach));
      const absorb = hex01(ASSET_TYPES[a.type].pigment).map(c => -Math.log(Math.max(0.04, c)));
      return { id: a.id, D, Du, Fu, reach, absorb, type: a.type };
    });
    // Paint strength. The sketch's strength (0.5) suits a few separate plumes. A headless game opens with
    // every asset's plume already spread over the whole board, so ten of them stack to several times
    // one plume's density everywhere and the board would print solid dark. Scale the strength down by
    // how heavily the opening plumes stack (their 90th-percentile total), once per game, so a tick
    // can still be compared with any other tick of the same game.
    const tot0 = new Float32Array(PW * PH);
    for (const L of this.layers) {
      const s = g.s[L.id][0], m = g.m[L.id][0];
      if (m <= 1e-6) continue;
      for (let i = 0; i < tot0.length; i++) { const d = L.Du[i]; if (d < s) tot0[i] += L.Fu[i] * m * Math.min(1, (s - d) / g.front_w); }
    }
    const p90 = Float32Array.from(tot0).sort()[Math.floor(tot0.length * 0.9)];
    this.K = 0.5 / Math.max(1, p90);
    // paper tooth: two octaves of value noise, for granulation
    const hash = (x, y) => { const s = Math.sin(x * 127.1 + y * 311.7) * 43758.5453; return s - Math.floor(s); };
    const vnoise = (x, y) => {
      const x0 = Math.floor(x), y0 = Math.floor(y), tx = x - x0, ty = y - y0, sx = tx * tx * (3 - 2 * tx), sy = ty * ty * (3 - 2 * ty);
      return (hash(x0, y0) * (1 - sx) + hash(x0 + 1, y0) * sx) * (1 - sy) + (hash(x0, y0 + 1) * (1 - sx) + hash(x0 + 1, y0 + 1) * sx) * sy;
    };
    this.tooth = new Float32Array(PW * PH);
    for (let py = 0; py < PH; py++) for (let px = 0; px < PW; px++) this.tooth[py * PW + px] = 0.6 * vnoise(px / 5, py / 5) + 0.4 * vnoise(px / 1.6, py / 1.6);
  }

  // engine density of one asset at a world point, at tick t (exactly world.py's density_at, cell-wise)
  density(assetId, x, y, t) {
    const g = this.game.grid, L = this.layers.find(l => l.id === assetId);
    const gx = Math.min(g.gw - 1, Math.max(0, Math.floor(x / g.cell))), gy = Math.min(g.gh - 1, Math.max(0, Math.floor(y / g.cell)));
    const d = L.D[gy * g.gw + gx], s = g.s[assetId][t], m = g.m[assetId][t];
    if (d < 0 || m <= 1e-6 || d / 100 >= s) return 0;
    return Math.exp(-d / 100 / L.reach) * m * Math.max(0, Math.min(1, (s - d / 100) / g.front_w));
  }

  setTick(t) {
    this.t = t;
    const g = this.game.grid, { PW, PH, img, tooth } = this, n = PW * PH, K = this.K;
    const on = new Set(t > 0 ? this.game.on[t - 1] : this.game.on[0]);
    for (const a of this.assets) a.active = on.has(a.id);
    const aR = new Float32Array(n), aG = new Float32Array(n), aB = new Float32Array(n), tot = new Float32Array(n);
    for (const L of this.layers) {
      if (this.solo && this.solo !== L.id) continue;            // "only this plume": one asset's field alone
      const s = g.s[L.id][t], m = g.m[L.id][t];
      if (m <= 1e-6) continue;
      const fw = g.front_w, [r, gg, b] = L.absorb;
      for (let i = 0; i < n; i++) {
        const d = L.Du[i];
        if (d >= s) continue;
        const dens = L.Fu[i] * m * Math.min(1, (s - d) / fw);
        tot[i] += dens; aR[i] += dens * r; aG[i] += dens * gg; aB[i] += dens * b;
      }
    }
    const px = img.data;
    for (let y = 0, i = 0; y < PH; y++) for (let x = 0; x < PW; x++, i++) {
      const gxv = tot[Math.min(n - 1, i + 1)] - tot[Math.max(0, i - 1)], gyv = tot[Math.min(n - 1, i + PW)] - tot[Math.max(0, i - PW)];
      const rim = 1 + 0.6 * Math.min(1, Math.hypot(gxv, gyv) * 9);          // pigment gathers at the front
      const k = K * (0.72 + 0.56 * tooth[i]) * rim, p = 1 - 0.035 * tooth[i];
      px[i * 4] = 255 * PAPER[0] * p * Math.exp(-Math.min(1.35, aR[i] * k));
      px[i * 4 + 1] = 255 * PAPER[1] * p * Math.exp(-Math.min(1.35, aG[i] * k));
      px[i * 4 + 2] = 255 * PAPER[2] * p * Math.exp(-Math.min(1.35, aB[i] * k));
      px[i * 4 + 3] = 255;
    }
    this.pctx.putImageData(img, 0, 0);
    // the stain reaches the walls: tint each house by the externality that dominates there (the sketch's rule)
    for (const h of this.houses) {
      let total = 0, best = 0, dom = null;
      for (const a of this.assets) { const d = this.density(a.id, h.x, h.y, t); total += d; if (d > best) { best = d; dom = a.type; } }
      h.tint = total > 0.08 ? { color: ASSET_TYPES[dom].pigment, a: Math.min(0.45, total * 0.3) } : null;
    }
  }

  // ---- layout and ink
  layout(cssW, cssH) {
    const k = Math.min(cssW / this.w, cssH / this.h);
    this.cssW = Math.floor(this.w * k); this.cssH = Math.floor(this.h * k); this.k = k;
    this.stack.style.width = this.cssW + 'px'; this.stack.style.height = this.cssH + 'px';
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    this.ink.width = this.cssW * dpr; this.ink.height = this.cssH * dpr;
  }

  drawInk(now) {
    const sc = this.scene, ctx = sc.ctx, k = this.ink.width / this.w;
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, this.ink.width, this.ink.height);
    ctx.setTransform(k, 0, 0, k, 0, 0); ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    sc.terrain(true);
    ctx.strokeStyle = 'rgba(43,43,43,0.45)'; ctx.lineWidth = 1.3;
    for (const a of this.assets) for (const hid of a.owners) {       // ownership tethers
      const h = this.houses.find(x => x.id === hid);
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.quadraticCurveTo((a.x + h.x) / 2, Math.max(a.y, h.y) + 28, h.x, h.y + 10); ctx.stroke();
    }
    for (const a of this.assets) {
      const type = ASSET_TYPES[a.type];
      const vv = ((Math.imul(a.x | 0, 73856093) ^ Math.imul(a.y | 0, 19349663)) >>> 0) % 3;
      ctx.globalAlpha = a.active ? 1 : 0.5;
      sc.glyph(type.glyph, a.x, a.y, a.active, now, vv);
      ctx.globalAlpha = 1;
      ctx.font = '16px Caveat, cursive'; ctx.fillStyle = '#6a665c'; ctx.textAlign = 'center';
      ctx.fillText(`${a.id} ${type.label}${a.active ? '' : ' (off)'}`, a.x, a.y + 44);
      if (a.active) {
        const pulse = 1 + 0.08 * Math.sin(now / 280);
        ctx.strokeStyle = type.pigment; ctx.lineWidth = 1.6; ctx.setLineDash([3, 5]);
        ctx.beginPath(); ctx.arc(a.x, a.y, 34 * pulse, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
      }
      ctx.textAlign = 'start';
    }
    for (const h of this.houses) {
      const big = h.id === this.rich;                 // the rich absentee owner lives in a bigger house
      if (big) { ctx.save(); ctx.translate(h.x, h.y + 4); ctx.scale(1.7, 1.7); ctx.translate(-h.x, -(h.y + 4)); }
      sc.house(h.x, h.y, h.roof, this.selected === h.id, h.tint);
      if (big) ctx.restore();
      ctx.font = '600 15px Caveat, cursive'; ctx.fillStyle = '#2b2b2b'; ctx.textAlign = 'center';
      ctx.fillText(h.id, h.x, h.y + 21); ctx.textAlign = 'start';
    }
  }

  houseAt(cssX, cssY) {
    const x = cssX / this.k, y = cssY / this.k;
    let best = null, bd = 24;
    for (const h of this.houses) { const d = Math.hypot(h.x - x, h.y - 4 - y); if (d < bd) { bd = d; best = h; } }
    return best;
  }
  toCss(x, y) { return [x * this.k, y * this.k]; }
  roofOf(pid) { const h = this.houses.find(x => x.id === pid); return h ? h.roof : '#8c8678'; }
}

export { ASSET_TYPES };
