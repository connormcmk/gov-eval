// Ink layer: everything drawn ON the paper, above the paint.
import { WORLD, ASSET_TYPES, TERRAIN, houseById } from './board.js';

const INK = '#2b2b2b';

export class Scene {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.coins = [];   // {path:[ax,ay,bx,by,cx,cy], t0, dur, label, color}
    this.floats = [];  // {x, y, t0, text, color}
  }

  resize(cssW, cssH, dpr) {
    this.canvas.width = cssW * dpr;
    this.canvas.height = cssH * dpr;
    this.scale = (cssW * dpr) / WORLD.w;
  }

  spawnPayment(asset, houseId, amount) {
    const h = houseById(houseId);
    const mx = (asset.x + h.x) / 2, my = Math.min(asset.y, h.y) - 60;
    this.coins.push({ a: [asset.x, asset.y - 20], c: [mx, my], b: [h.x, h.y - 26], t0: performance.now(), dur: 850 });
    this.floats.push({ x: h.x, y: h.y - 40, t0: performance.now() + 850, text: `+${amount}`, color: '#8a6520' });
  }

  draw(state, view) {
    const { ctx } = this;
    const now = performance.now();
    view = view || { left: 0, top: 0, w: WORLD.w, h: WORLD.h };
    this.view = view;
    this.zf = WORLD.w / view.w;                   // zoom factor (1 = whole world)
    const k = this.canvas.width / view.w;         // canvas px per world unit
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.setTransform(k, 0, 0, k, -view.left * k, -view.top * k);
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    const labels = this.zf > 1.45;                // zoomed out: ink only, no handwriting

    this.terrain(labels);

    // research boundaries for current perspective (pencil, dashed):
    // live home sight plus surveyed snapshot discs
    if (state.perspective !== 'omni') {
      const discs = [...(state.knowledge[state.perspective] || []),
                     ...((state.surveys || {})[state.perspective] || [])];
      ctx.strokeStyle = '#b4ab97'; ctx.lineWidth = 1.4; ctx.setLineDash([7, 7]);
      for (const d of discs) {
        ctx.beginPath(); ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.setLineDash([]);
      // footnote pinned to the canvas corner, not the world
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.font = '26px Caveat, cursive'; ctx.fillStyle = '#8c8678';
      ctx.fillText('beyond the dashes: not yet painted (for you)', 24, this.canvas.height - 22);
      ctx.restore();
    }

    // ownership tethers
    ctx.strokeStyle = 'rgba(43,43,43,0.45)'; ctx.lineWidth = 1.3;
    for (const a of state.assets) {
      for (const hid of a.owners) {
        const h = houseById(hid);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.quadraticCurveTo((a.x + h.x) / 2, Math.max(a.y, h.y) + 28, h.x, h.y + 10);
        ctx.stroke();
      }
    }

    // assets
    for (const a of state.assets) {
      const type = ASSET_TYPES[a.type];
      // each instance gets one of three builds of its type, fixed by its spot
      const vv = ((Math.imul(a.x | 0, 73856093) ^ Math.imul(a.y | 0, 19349663)) >>> 0) % 3;
      this.glyph(type.glyph, a.x, a.y, a.active, now, vv);
      if (labels) {
        ctx.font = '16px Caveat, cursive';
        ctx.fillStyle = '#6a665c'; ctx.textAlign = 'center';
        ctx.fillText(type.label, a.x, a.y + 44);
      }
      if (a.active) {
        const pulse = 1 + 0.08 * Math.sin(now / 280);
        ctx.strokeStyle = type.pigment; ctx.lineWidth = 1.6; ctx.setLineDash([3, 5]);
        ctx.beginPath(); ctx.arc(a.x, a.y, 34 * pulse, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.textAlign = 'start';
    }

    // houses (always above paint — the stain creeps under them, and onto them)
    for (const h of state.houses) {
      this.house(h.x, h.y, h.roof, state.perspective === h.id, h.tint);
    }

    // payment coins in flight
    this.coins = this.coins.filter(c => now - c.t0 < c.dur);
    for (const c of this.coins) {
      const t = Math.min(1, (now - c.t0) / c.dur);
      const u = 1 - t;
      const x = u * u * c.a[0] + 2 * u * t * c.c[0] + t * t * c.b[0];
      const y = u * u * c.a[1] + 2 * u * t * c.c[1] + t * t * c.b[1];
      ctx.beginPath(); ctx.arc(x, y, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = '#e3b23f'; ctx.fill();
      ctx.strokeStyle = INK; ctx.lineWidth = 1.1; ctx.stroke();
    }

    // floating +N labels
    this.floats = this.floats.filter(f => now - f.t0 < 1100 && now >= f.t0 - 20);
    for (const f of this.floats) {
      const t = Math.max(0, (now - f.t0) / 1100);
      ctx.globalAlpha = 1 - t;
      ctx.font = '600 18px Caveat, cursive'; ctx.fillStyle = f.color;
      ctx.fillText(f.text, f.x + 8, f.y - t * 26);
      ctx.globalAlpha = 1;
    }
  }

  terrain(labels) {
    const ctx = this.ctx;
    const srand = (i, j) => { const s = Math.sin(i * 127.1 + j * 311.7) * 43758.5453; return s - Math.floor(s); };
    const INKSOFT = '#9a9180';

    // hills: clusters of mound profiles (classic map convention), trees on some
    for (let hi = 0; hi < TERRAIN.hills.length; hi++) {
      const h = TERRAIN.hills[hi];
      const count = Math.max(6, Math.round(h.r / 16));
      const mounds = [];
      for (let i = 0; i < count; i++) {
        const a = i * 2.39996 + hi;                      // golden-angle scatter
        const rad = h.r * 0.8 * Math.sqrt(srand(i, hi + 1));
        const mx = h.x + Math.cos(a) * rad;
        const my = h.y + Math.sin(a) * rad * 0.68;
        const s = (9 + 9 * (1 - rad / h.r)) * (0.8 + 0.4 * srand(i, hi + 2));
        mounds.push({ mx, my, s, tree: srand(i, hi + 3) < 0.3 });
      }
      mounds.sort((a, b) => a.my - b.my);                // back to front
      for (const m of mounds) {
        ctx.beginPath();
        ctx.moveTo(m.mx - m.s, m.my);
        ctx.quadraticCurveTo(m.mx - m.s * 0.5, m.my - m.s * 0.82, m.mx, m.my - m.s * 0.88);
        ctx.quadraticCurveTo(m.mx + m.s * 0.55, m.my - m.s * 0.78, m.mx + m.s, m.my);
        ctx.fillStyle = '#f7f2e5'; ctx.fill();
        ctx.strokeStyle = INKSOFT; ctx.lineWidth = 1.3; ctx.stroke();
        // hachure shading on the lee (south-east) face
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
    }

    // the vale: a stream meandering down its floor, tufts on the banks
    for (const v of TERRAIN.valleys) {
      const pts = v.pts;
      ctx.lineCap = 'round';
      // water underlay then ink line
      for (const pass of [{ c: 'rgba(127,156,201,0.32)', w: 6.5 }, { c: '#6c84ab', w: 1.3 }]) {
        ctx.strokeStyle = pass.c; ctx.lineWidth = pass.w;
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length - 1; i++) {
          const xc = (pts[i][0] + pts[i + 1][0]) / 2, yc = (pts[i][1] + pts[i + 1][1]) / 2;
          ctx.quadraticCurveTo(pts[i][0] + Math.sin(i * 3.7) * 10, pts[i][1] + Math.cos(i * 2.9) * 10, xc, yc);
        }
        ctx.lineTo(pts[pts.length - 1][0], pts[pts.length - 1][1]);
        ctx.stroke();
      }
      // bank tufts: little grass checks alternating sides
      ctx.strokeStyle = '#8f9a78'; ctx.lineWidth = 1.1;
      for (let i = 0; i < pts.length - 1; i++) {
        for (const t of [0.3, 0.7]) {
          const x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t;
          const y = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t;
          const side = (i + Math.round(t)) % 2 ? 1 : -1;
          const ox = side * (v.width * 0.42), oy = -side * 6;
          ctx.beginPath();
          ctx.moveTo(x + ox - 3, y + oy); ctx.lineTo(x + ox, y + oy - 5); ctx.lineTo(x + ox + 3, y + oy);
          ctx.stroke();
        }
      }
      if (labels && v === TERRAIN.valleys[0]) {
        const mid = pts[(pts.length / 2) | 0];
        ctx.font = '15px Caveat, cursive'; ctx.fillStyle = '#9a9180';
        ctx.save(); ctx.translate(mid[0] + v.width * 0.75, mid[1] - 6); ctx.rotate(0.72); ctx.fillText('the brine vale', 0, 0); ctx.restore();
      }
    }

    // fences: posts and a rail
    ctx.strokeStyle = '#2b2b2b';
    for (const f of TERRAIN.fences) {
      const dx = f.b[0] - f.a[0], dy = f.b[1] - f.a[1];
      const len = Math.hypot(dx, dy);
      const n = Math.max(2, Math.round(len / 15));
      ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(f.a[0], f.a[1] - 5); ctx.lineTo(f.b[0], f.b[1] - 5); ctx.stroke();
      ctx.lineWidth = 1.8;
      for (let i = 0; i <= n; i++) {
        const x = f.a[0] + (dx * i) / n, y = f.a[1] + (dy * i) / n;
        ctx.beginPath(); ctx.moveTo(x, y - 9); ctx.lineTo(x, y + 1); ctx.stroke();
      }
    }
  }

  // Storybook elevation: flat front, swayed gable with kicked eaves.
  house(x, y, roof, highlight, tint) {
    const ctx = this.ctx;
    ctx.save();
    ctx.translate(x - 14, y - 20);
    // ground shadow (rooted, never legs)
    ctx.beginPath(); ctx.ellipse(14, 24, 16, 4, 0, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(60,50,30,0.14)'; ctx.fill();
    // chimney (behind the roof cap)
    ctx.beginPath(); ctx.rect(19, -6, 4, 9);
    ctx.fillStyle = '#e6d4c2'; ctx.fill();
    ctx.strokeStyle = INK; ctx.lineWidth = 1.3; ctx.stroke();
    ctx.beginPath(); ctx.rect(18.2, -7.6, 5.6, 2);
    ctx.fillStyle = '#e6d4c2'; ctx.fill(); ctx.stroke();
    // walls
    ctx.beginPath(); ctx.moveTo(4, 10); ctx.lineTo(24, 10); ctx.lineTo(24, 24); ctx.lineTo(4, 24); ctx.closePath();
    ctx.fillStyle = '#f6ecdd'; ctx.fill();
    // exposure stain: the externality marks the walls themselves
    if (tint) {
      ctx.globalAlpha = tint.a;
      ctx.fillStyle = tint.color;
      ctx.fill();
      ctx.globalAlpha = 1;
    }
    ctx.strokeStyle = INK; ctx.lineWidth = 1.4; ctx.stroke();
    // roof: a thick colored cap, slopes sagging in, eaves kicked up
    ctx.beginPath();
    ctx.moveTo(-1, 11.5);
    ctx.quadraticCurveTo(6, 3.2, 14, -3);
    ctx.quadraticCurveTo(22, 3.2, 29, 11.5);
    ctx.quadraticCurveTo(14, 8.4, -1, 11.5);
    ctx.closePath();
    ctx.fillStyle = roof; ctx.fill();
    ctx.lineWidth = 1.5; ctx.stroke();
    // arched door
    ctx.beginPath();
    ctx.moveTo(9, 24); ctx.lineTo(9, 17.5);
    ctx.quadraticCurveTo(9, 14.8, 11.75, 14.8);
    ctx.quadraticCurveTo(14.5, 14.8, 14.5, 17.5);
    ctx.lineTo(14.5, 24); ctx.closePath();
    ctx.fillStyle = 'rgba(43,43,43,0.82)'; ctx.fill();
    // round window with a cross mullion
    ctx.beginPath(); ctx.arc(19.8, 16.5, 2.4, 0, Math.PI * 2);
    ctx.fillStyle = '#fdfbf6'; ctx.fill();
    ctx.lineWidth = 1.1; ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(19.8, 14.1); ctx.lineTo(19.8, 18.9);
    ctx.moveTo(17.4, 16.5); ctx.lineTo(22.2, 16.5);
    ctx.lineWidth = 0.7; ctx.stroke();
    // a couple of foundation stones
    ctx.lineWidth = 0.9;
    ctx.beginPath();
    ctx.moveTo(5.4, 22.4); ctx.lineTo(7.4, 22.4);
    ctx.moveTo(23, 21.8); ctx.lineTo(23, 23.4);
    ctx.stroke();
    if (highlight) {
      ctx.strokeStyle = INK; ctx.lineWidth = 1.2; ctx.setLineDash([2, 3]);
      ctx.strokeRect(-5, -11, 38, 39); ctx.setLineDash([]);
    }
    ctx.restore();
  }

  glyph(kind, x, y, active, now, vv = 0) {
    const ctx = this.ctx;
    ctx.save(); ctx.translate(x, y);
    // each kind seats its own shadow at its footprint, or it looks airborne
    const shadow = (sy, srx, sry) => {
      ctx.beginPath(); ctx.ellipse(0, sy, srx, sry || Math.max(2.6, srx * 0.2), 0, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(60,50,30,0.12)'; ctx.fill();
    };
    ctx.strokeStyle = INK; ctx.lineWidth = 1.6;
    if (kind === 'crystal') {
      shadow(21, [19, 18, 22][vv]);
      const shard = (dx, s, tilt) => {
        ctx.save(); ctx.translate(dx, 0); ctx.rotate(tilt); ctx.scale(s, s);
        ctx.beginPath(); ctx.moveTo(0, -30); ctx.lineTo(8, -8); ctx.lineTo(5, 20); ctx.lineTo(-5, 20); ctx.lineTo(-8, -8); ctx.closePath();
        ctx.fillStyle = '#e3e8f6'; ctx.fill(); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(0, -30); ctx.lineTo(8, -8); ctx.lineTo(0, 20);
        ctx.fillStyle = active ? '#9fb0e4' : '#c3cdea'; ctx.fill();
        ctx.restore();
      };
      if (vv === 0) {            // the trio
        shard(-13, 0.62, -0.18); shard(12, 0.72, 0.16); shard(0, 1, 0);
      } else if (vv === 1) {     // one leaning monolith with attendants
        shard(-14, 0.5, -0.28); shard(8, 0.45, 0.4); shard(-3, 1.3, 0.1);
      } else {                   // a fan of needles
        shard(-17, 0.55, -0.3); shard(-7, 0.85, -0.08); shard(18, 0.45, 0.34);
        shard(10, 0.7, 0.2); shard(1, 1, 0.05);
      }
    } else if (kind === 'grove') {
      // three builds: the classic, a tall five-shelf, a broad two-shelf
      const GV = [
        { top: -28, tiers: [[16, 21], [1, 16], [-13, 11.5]],
          fruits: [[-12, 17.2, 2.1], [7, 17.8, 1.8], [-6, 2.6, 2], [10, 2.2, 1.7], [2, -11.4, 1.8]] },
        { top: -34, tiers: [[18, 16], [6, 13], [-6, 11], [-18, 9], [-28, 6.5]],
          fruits: [[-9, 19.4, 1.8], [7, 7.4, 1.7], [-6, -4.6, 1.6], [5, -16.6, 1.5]] },
        { top: -20, tiers: [[14, 24], [-3, 17.5]],
          fruits: [[-16, 15.4, 2.2], [-2, 15.8, 2], [12, 15, 2.1], [-9, -1.4, 1.9], [8, -1.8, 1.8]] },
      ][vv];
      shadow(22.5, GV.tiers[0][1] - 2);
      // trunk, slightly leaning
      ctx.strokeStyle = INK; ctx.lineWidth = 2.4;
      ctx.beginPath(); ctx.moveTo(-1.5, 22); ctx.quadraticCurveTo(-0.5, 0, 0, GV.top); ctx.stroke();
      const fruit = (fx, fy, r) => {
        ctx.strokeStyle = INK; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(fx, fy); ctx.lineTo(fx, fy + 2.6); ctx.stroke();
        ctx.beginPath(); ctx.arc(fx, fy + 2.6 + r, r, 0, Math.PI * 2);
        ctx.fillStyle = active ? '#e3b23f' : '#ecd9a0'; ctx.fill(); ctx.stroke();
      };
      const tier = (cy, rx) => {
        // farm struts bracing the shelf to the trunk
        ctx.strokeStyle = '#8a6f4b'; ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(-rx * 0.7, cy + 1); ctx.lineTo(0, cy + 8);
        ctx.moveTo(rx * 0.7, cy + 1); ctx.lineTo(0, cy + 8);
        ctx.stroke();
        // canopy: domed top, scalloped underside
        const b = rx / 3, dip = Math.max(3.5, rx * 0.24);
        ctx.beginPath();
        ctx.moveTo(-rx, cy);
        ctx.quadraticCurveTo(-rx * 0.55, cy - rx * 0.52, 0, cy - rx * 0.55);
        ctx.quadraticCurveTo(rx * 0.55, cy - rx * 0.52, rx, cy);
        for (let k = 0; k < 3; k++) {
          ctx.quadraticCurveTo(rx - b * (2 * k + 1), cy + dip, rx - 2 * b * (k + 1), cy);
        }
        ctx.closePath();
        ctx.fillStyle = '#cfe3a8'; ctx.fill();
        ctx.strokeStyle = INK; ctx.lineWidth = 1.4; ctx.stroke();
      };
      for (const [tc, tr] of GV.tiers) tier(tc, tr);
      for (const [fx2, fy2, fr2] of GV.fruits) fruit(fx2, fy2, fr2);
      // sprout finial
      const T = GV.top;
      ctx.strokeStyle = INK; ctx.lineWidth = 1.3;
      ctx.beginPath();
      ctx.moveTo(0, T); ctx.quadraticCurveTo(-5, T - 4, -6.5, T - 9);
      ctx.moveTo(0, T); ctx.quadraticCurveTo(4, T - 5, 5, T - 10);
      ctx.stroke();
      if (active) {
        ctx.fillStyle = '#e3b23f';
        for (let i = 0; i < 5; i++) {
          const a = (now / 600 + i * 1.3) % (Math.PI * 2);
          ctx.beginPath(); ctx.arc(Math.cos(a) * 22, -2 + Math.sin(a) * 14, 1.8, 0, Math.PI * 2); ctx.fill();
        }
      }
    } else if (kind === 'pens') {
      // post-and-rail corral: back half, beasts, front half (so beasts sit inside)
      // three builds: the oval, a long paddock, a crowded round pen
      const PV = [
        { rx: 27, ry: 12, n: 12, gate: 3, herd: [[-10, 5, 0.95, 0], [8, 9, 0.75, 1], [0, 0.5, 0.55, 0]] },
        { rx: 31, ry: 9.5, n: 14, gate: 5, herd: [[-13, 4, 0.9, 1], [7, 7, 0.82, 0]] },
        { rx: 22, ry: 13, n: 10, gate: 2, herd: [[-8, 2.5, 0.7, 0], [8, 5, 0.65, 1], [-1, 10, 0.6, 0], [2, -3.5, 0.5, 1]] },
      ][vv];
      const cy = 8, prx = PV.rx, pry = PV.ry, N = PV.n, GATE = PV.gate;
      shadow(cy + 1.5, prx + 3, pry * 0.55 + 1);
      const pts = [];
      for (let i = 0; i < N; i++) {
        const a = (i / N) * Math.PI * 2;
        pts.push({ x: Math.cos(a) * prx, y: cy + Math.sin(a) * pry });
      }
      const post = (p) => {
        ctx.strokeStyle = INK; ctx.lineWidth = 1.7;
        ctx.beginPath(); ctx.moveTo(p.x, p.y - 9); ctx.lineTo(p.x, p.y + 1); ctx.stroke();
      };
      const seg = (i, front) => {
        const p = pts[i], q = pts[(i + 1) % N];
        if ((((p.y + q.y) / 2) > cy) !== front) return;
        ctx.strokeStyle = '#8a6f4b'; ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.moveTo(p.x, p.y - 8); ctx.lineTo(q.x, q.y - 8);
        ctx.moveTo(p.x, p.y - 4); ctx.lineTo(q.x, q.y - 4);
        if (i === GATE) { // X-braced gate on the front rail
          ctx.moveTo(p.x, p.y - 8); ctx.lineTo(q.x, q.y - 1);
          ctx.moveTo(p.x, p.y - 1); ctx.lineTo(q.x, q.y - 8);
        }
        ctx.stroke();
      };
      const beast = (bx, by, s, graze) => {
        const bw = k => Math.max(0.55, k * s);  // ink weight follows the animal's size
        // far-side legs, lighter
        ctx.strokeStyle = 'rgba(43,43,43,0.55)'; ctx.lineWidth = bw(0.9);
        ctx.beginPath();
        ctx.moveTo(bx - 4.2 * s, by + 3.5 * s); ctx.lineTo(bx - 4.8 * s, by + 7.4 * s);
        ctx.moveTo(bx + 4.4 * s, by + 3.5 * s); ctx.lineTo(bx + 4.9 * s, by + 7.4 * s);
        ctx.stroke();
        // near legs with hooves
        ctx.strokeStyle = INK; ctx.lineWidth = bw(1.0);
        ctx.beginPath();
        ctx.moveTo(bx - 5.4 * s, by + 3 * s); ctx.lineTo(bx - 5.8 * s, by + 8 * s);
        ctx.moveTo(bx + 3 * s, by + 3.6 * s); ctx.lineTo(bx + 2.6 * s, by + 8 * s);
        ctx.stroke();
        ctx.lineWidth = bw(1.6);
        ctx.beginPath();
        ctx.moveTo(bx - 6.3 * s, by + 8 * s); ctx.lineTo(bx - 5.3 * s, by + 8 * s);
        ctx.moveTo(bx + 2.1 * s, by + 8 * s); ctx.lineTo(bx + 3.1 * s, by + 8 * s);
        ctx.stroke();
        // body: haunch, dipped back, chest, belly
        ctx.beginPath();
        ctx.moveTo(bx - 7 * s, by + 1 * s);
        ctx.quadraticCurveTo(bx - 7.8 * s, by - 3.8 * s, bx - 3.2 * s, by - 4.2 * s);
        ctx.quadraticCurveTo(bx + 0.8 * s, by - 5.2 * s, bx + 4.6 * s, by - 3.8 * s);
        ctx.quadraticCurveTo(bx + 7.6 * s, by - 2.6 * s, bx + 7.2 * s, by + 1.2 * s);
        ctx.quadraticCurveTo(bx + 4.4 * s, by + 4.6 * s, bx - 0.4 * s, by + 4.4 * s);
        ctx.quadraticCurveTo(bx - 5.2 * s, by + 4.6 * s, bx - 7 * s, by + 1 * s);
        ctx.closePath();
        ctx.fillStyle = '#ece4d0'; ctx.fill();
        ctx.lineWidth = bw(1.15); ctx.stroke();
        // tail tuft
        ctx.lineWidth = bw(0.9);
        ctx.beginPath();
        ctx.moveTo(bx - 7.2 * s, by - 1.4 * s);
        ctx.quadraticCurveTo(bx - 9.6 * s, by - 1 * s, bx - 8.8 * s, by + 1.8 * s);
        ctx.stroke();
        // moss saddle grown over the back
        ctx.beginPath();
        ctx.moveTo(bx - 6.2 * s, by - 2.4 * s);
        ctx.quadraticCurveTo(bx - 3 * s, by - 5.8 * s, bx + 0.6 * s, by - 5.2 * s);
        ctx.quadraticCurveTo(bx + 3.4 * s, by - 4.8 * s, bx + 4.6 * s, by - 3.4 * s);
        ctx.quadraticCurveTo(bx, by - 3.2 * s, bx - 6.2 * s, by - 2.4 * s);
        ctx.closePath();
        ctx.fillStyle = '#9aa86f'; ctx.fill();
        ctx.strokeStyle = '#7f8a6a'; ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(bx - 2.4 * s, by - 5 * s); ctx.lineTo(bx - 1.6 * s, by - 7 * s);
        ctx.moveTo(bx + 1.2 * s, by - 4.6 * s); ctx.lineTo(bx + 2.2 * s, by - 6.4 * s);
        ctx.stroke();
        // head on the chest; grazing drops the muzzle to the grass
        const hx = bx + (graze ? 7.4 : 8.4) * s, hy = by + (graze ? 4.6 : -3.6) * s;
        ctx.save(); ctx.translate(hx, hy); ctx.rotate(graze ? 1.05 : 0.12);
        // far horn peeking past the crown
        ctx.strokeStyle = 'rgba(43,43,43,0.5)'; ctx.lineWidth = Math.max(0.55, 0.8 * s);
        ctx.beginPath(); ctx.arc(-0.4 * s, -3 * s, 2 * s, Math.PI * 0.3, Math.PI * 1.45); ctx.stroke();
        // head: crown, brow, snout, jaw, cheek
        ctx.strokeStyle = INK;
        ctx.beginPath();
        ctx.moveTo(-3 * s, -1.8 * s);
        ctx.quadraticCurveTo(0.6 * s, -3.6 * s, 3.2 * s, -1.2 * s);
        ctx.quadraticCurveTo(5.5 * s, 0.2 * s, 5 * s, 1.9 * s);
        ctx.quadraticCurveTo(3.2 * s, 3 * s, 1.2 * s, 2.6 * s);
        ctx.quadraticCurveTo(-2.8 * s, 2.6 * s, -3 * s, -1.8 * s);
        ctx.closePath();
        ctx.fillStyle = '#ece4d0'; ctx.fill(); ctx.lineWidth = Math.max(0.6, 1.0 * s); ctx.stroke();
        // ear
        ctx.lineWidth = Math.max(0.6, 0.9 * s);
        ctx.beginPath();
        ctx.moveTo(-2.4 * s, -1.9 * s);
        ctx.quadraticCurveTo(-4.6 * s, -3 * s, -4.2 * s, -1 * s);
        ctx.quadraticCurveTo(-3.6 * s, -0.2 * s, -2.4 * s, -1.9 * s);
        ctx.stroke();
        // eye and nostril
        ctx.fillStyle = INK;
        ctx.beginPath(); ctx.arc(0.9 * s, -0.5 * s, 0.55 * s, 0, Math.PI * 2); ctx.fill();
        ctx.beginPath(); ctx.arc(4.1 * s, 1.3 * s, 0.32 * s, 0, Math.PI * 2); ctx.fill();
        // near horn: a proper ram curl
        ctx.lineWidth = Math.max(0.7, 1.05 * s);
        ctx.beginPath(); ctx.arc(-1 * s, -3.4 * s, 2.5 * s, Math.PI * 0.15, Math.PI * 1.6); ctx.stroke();
        ctx.lineWidth = Math.max(0.55, 0.8 * s);
        ctx.beginPath(); ctx.arc(-1.2 * s, -3 * s, 1.3 * s, Math.PI * 1.1, Math.PI * 2.4); ctx.stroke();
        ctx.restore();
      };
      for (let i = 0; i < N; i++) seg(i, false);
      for (const p of pts) if (p.y <= cy) post(p);
      for (const [bx2, by2, bs2, gz2] of PV.herd) beast(bx2, by2, bs2, !!gz2);
      for (let i = 0; i < N; i++) seg(i, true);
      for (const p of pts) if (p.y > cy) post(p);
    } else if (kind === 'vats') {
      const vat = (vx, vy, s) => {
        ctx.beginPath(); ctx.ellipse(vx, vy - 10 * s, 9 * s, 3.5 * s, 0, 0, Math.PI * 2);
        ctx.fillStyle = '#6d7c3e'; ctx.fill();
        ctx.beginPath();
        ctx.moveTo(vx - 9 * s, vy - 10 * s);
        ctx.lineTo(vx - 8 * s, vy + 6 * s);
        ctx.quadraticCurveTo(vx, vy + 10 * s, vx + 8 * s, vy + 6 * s);
        ctx.lineTo(vx + 9 * s, vy - 10 * s);
        ctx.fillStyle = '#e8e2cf'; ctx.fill();
        ctx.strokeStyle = INK; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.beginPath(); ctx.ellipse(vx, vy - 10 * s, 9 * s, 3.5 * s, 0, 0, Math.PI * 2);
        ctx.stroke();
        // speckles
        ctx.fillStyle = '#5a6b2f';
        ctx.beginPath(); ctx.arc(vx - 3 * s, vy - 2 * s, 1.1, 0, Math.PI * 2); ctx.fill();
        ctx.beginPath(); ctx.arc(vx + 4 * s, vy + 2 * s, 1.1, 0, Math.PI * 2); ctx.fill();
      };
      // three builds: the cluster, a pair of big brewers, a row of four
      const VV = [
        [[-12, 4, 1], [10, 8, 0.85], [2, -6, 0.7]],
        [[-9, 7, 1.2], [11, 3, 0.95]],
        [[-16, 3, 0.72], [-5, 8, 0.88], [5, 1, 0.7], [14, 7, 0.62]],
      ][vv];
      shadow(
        Math.max(...VV.map(v => v[1] + 8 * v[2])) + 1.5,
        Math.max(...VV.map(v => Math.abs(v[0]) + 9 * v[2])) + 1
      );
      for (const [vx2, vy2, vs2] of VV) vat(vx2, vy2, vs2);
      if (active) {
        ctx.strokeStyle = '#5a6b2f'; ctx.lineWidth = 1.2;
        const o = (now / 700) % 1;
        ctx.globalAlpha = 0.9 - o * 0.8;
        ctx.beginPath(); ctx.arc(0, 0, 18 + o * 14, 0.3, 2.4); ctx.stroke();
        ctx.globalAlpha = 1;
      }
    } else if (kind === 'mine') {
      const rock = (rxp, ryp, s, rot) => {
        ctx.save(); ctx.translate(rxp, ryp); ctx.rotate(rot);
        ctx.beginPath();
        ctx.moveTo(-5 * s, 2 * s);
        ctx.lineTo(-3.5 * s, -3 * s); ctx.lineTo(0, -4.5 * s); ctx.lineTo(4 * s, -2.5 * s); ctx.lineTo(5 * s, 2 * s);
        ctx.closePath();
        ctx.fillStyle = '#e8dcc4'; ctx.fill();
        ctx.strokeStyle = INK; ctx.lineWidth = 1.3; ctx.stroke();
        ctx.restore();
      };
      // three builds: the rig, a tall narrow derrick, a squat wide one
      const MV = [
        { vw: 11, fw: 15, apex: -24, bars: [-4, 6], pipe: 1,
          rocks: [[-12, 9, 1.1, -0.2], [12, 10, 1, 0.25], [-4, 7.5, 0.8, 0.1], [5, 8, 0.7, -0.15]],
          fore: [[-10, 17, 0.6, 0.3], [10.5, 17, 0.55, -0.2]] },
        { vw: 8.5, fw: 10, apex: -31, bars: [-12, 1], pipe: -1,
          rocks: [[-10, 8, 0.9, -0.25], [10, 9, 0.85, 0.2], [3, 7, 0.65, 0.1]],
          fore: [[-8, 16, 0.5, 0.3], [12, 15.5, 0.7, -0.2], [1, 18, 0.45, 0.1]] },
        { vw: 13.5, fw: 19, apex: -14, bars: [2, 9.5], pipe: 1,
          rocks: [[-15, 9, 1.25, -0.2], [14, 10, 1.15, 0.25], [-5, 7, 0.9, 0.1], [6, 8, 0.8, -0.15]],
          fore: [[-12, 17, 0.7, 0.3], [12, 17.5, 0.65, -0.2], [0, 19, 0.5, 0.15]] },
      ][vv];
      shadow(15.5, MV.fw + 7);
      // vent pool and rim rocks
      ctx.beginPath(); ctx.ellipse(0, 13, MV.vw, MV.vw * 0.42, 0, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(43,43,43,0.88)'; ctx.fill();
      for (const rr of MV.rocks) rock(rr[0], rr[1], rr[2], rr[3]);
      // A-frame headframe straddling the vent
      ctx.strokeStyle = '#6b543a'; ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(-MV.fw, 17); ctx.lineTo(0, MV.apex);
      ctx.moveTo(MV.fw, 17); ctx.lineTo(0, MV.apex);
      for (const by2 of MV.bars) {
        const bx2 = MV.fw * (by2 - MV.apex) / (17 - MV.apex);
        ctx.moveTo(-bx2, by2); ctx.lineTo(bx2, by2);
      }
      ctx.stroke();
      // winch wheel, rope into the vent, bucket
      ctx.strokeStyle = INK; ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.arc(0, MV.apex, 3.4, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(0, MV.apex, 1.1, 0, Math.PI * 2); ctx.fillStyle = INK; ctx.fill();
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(0, MV.apex + 3.4); ctx.lineTo(0, 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(-3, 2); ctx.lineTo(3, 2); ctx.lineTo(2.2, 7); ctx.lineTo(-2.2, 7); ctx.closePath();
      ctx.fillStyle = '#e8dcc4'; ctx.fill(); ctx.lineWidth = 1.2; ctx.stroke();
      // foreground rocks and the brine pipe on trestles
      for (const rr of MV.fore) rock(rr[0], rr[1], rr[2], rr[3]);
      const pd = MV.pipe;
      ctx.strokeStyle = '#8a6f4b'; ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(12 * pd, 12); ctx.lineTo(33 * pd, 18);
      ctx.moveTo(12 * pd, 14.5); ctx.lineTo(33 * pd, 20.5);
      ctx.moveTo(33 * pd, 18); ctx.lineTo(33 * pd, 20.5);
      ctx.moveTo(20 * pd, 15.8); ctx.lineTo(20 * pd, 20);
      ctx.moveTo(28 * pd, 18); ctx.lineTo(28 * pd, 22.5);
      ctx.stroke();
      if (active) {
        // geyser spurts rising between the frame legs
        const spurt = (ph, lean) => {
          const o = ((now / 520) + ph) % 1;
          ctx.globalAlpha = 0.85 * (1 - o);
          ctx.strokeStyle = '#6e2e5c'; ctx.lineWidth = 2.6 * (1 - 0.5 * o);
          const yb = 10 - o * 36;
          ctx.beginPath();
          ctx.moveTo(lean * o, yb);
          ctx.quadraticCurveTo(lean * o + 3, yb - 7, lean * o - 1, yb - 13);
          ctx.stroke();
        };
        spurt(0, 2); spurt(0.37, -3); spurt(0.71, 1);
        ctx.fillStyle = '#6e2e5c';
        const d = (now / 640) % 1;
        ctx.globalAlpha = 0.7 * (1 - d);
        ctx.beginPath(); ctx.arc(-8 - d * 4, 2 - d * 22, 1.5, 0, Math.PI * 2); ctx.fill();
        ctx.beginPath(); ctx.arc(9 + d * 3, -2 - d * 18, 1.2, 0, Math.PI * 2); ctx.fill();
        ctx.globalAlpha = 1;
      }
    }
    ctx.restore();
  }
}
