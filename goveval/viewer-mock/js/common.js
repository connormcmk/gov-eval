// Shared helpers for the viewer mock.
export const $ = (sel, root = document) => root.querySelector(sel);
export const el = (tag, attrs = {}, html = '') => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
  }
  if (html) n.innerHTML = html;
  return n;
};
export const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
export const getJSON = async path => { const r = await fetch(path); if (!r.ok) throw new Error(path + ' ' + r.status); return r.json(); };
export const param = k => new URLSearchParams(location.search).get(k);
// Runs marked `hidden` in index.json are superseded: left out everywhere unless the address carries ?all=1,
// or names one of them directly.
export const showAll = () => param('all') === '1';
export const shownRuns = index => index.runs.filter(r => !r.hidden || showAll());
export const fmt = (x, d = 2) => (x == null || Number.isNaN(x)) ? '—' : Number(x).toFixed(d);
export const int = x => x == null ? '—' : Math.round(x).toLocaleString('en-US');
export const usd = x => x == null ? '—' : '$' + (x < 0.995 ? x.toFixed(3) : x.toFixed(2));

export const RULE = {   // mechanism name in code -> plain name, color
  townhall: { name: 'majority vote', color: 'var(--vote)', hex: '#3b4a8c' },
  laissez: { name: 'owners decide', color: 'var(--owners)', hex: '#c4553d' },
};

// What a game assumed about identity. Figures are comparable only within one setting.
export const identity = g => g.new_accounts ? 'extra accounts free' : 'one account per player';

// Model usage of one game or run, summed per model. `models` is index.json's per-game map.
export function addUsage(into, models) {
  for (const [m, u] of Object.entries(models || {})) {
    const d = into[m] || (into[m] = { calls: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0, seats: 0, estimated: false, games: 0 });
    d.calls += u.calls; d.input_tokens += u.input_tokens; d.output_tokens += u.output_tokens; d.cost_usd += u.cost_usd || 0;
    d.seats += u.seats; d.estimated = d.estimated || u.estimated; d.games += 1;
  }
  return into;
}

// Example rates for re-pricing logged tokens, in $ per million tokens. Editable on the cost page; kept per browser.
export function rates() {
  try { return Object.assign({ in: 1, out: 5 }, JSON.parse(localStorage.getItem('viewer-mock-rates') || '{}')); } catch { return { in: 1, out: 5 }; }
}
export function setRates(r) { try { localStorage.setItem('viewer-mock-rates', JSON.stringify(r)); } catch { /* private window */ } }
export const reprice = (u, r = rates()) => (u.input_tokens * r.in + u.output_tokens * r.out) / 1e6;

export function tooltip() {
  const tip = el('div', { class: 'tip' });
  document.body.appendChild(tip);
  return {
    show(html, ev) {
      tip.innerHTML = html; tip.style.display = 'block';
      const x = Math.min(window.innerWidth - tip.offsetWidth - 8, ev.clientX + 14);
      tip.style.left = x + 'px'; tip.style.top = (ev.clientY + 14) + 'px';
    },
    hide() { tip.style.display = 'none'; },
  };
}

export function topbar(here) {
  const links = [['index.html', 'runs'], ['costs.html', 'costs']];
  return `<h1>Eval game viewer</h1><span class="stamp">mock</span>
    <span class="sub">real runlogs, sketch layout</span>
    <nav>${links.map(([h, t]) => `<a href="${h}" class="${t === here ? 'here' : ''}">${t}</a>`).join('')}</nav>`;
}
