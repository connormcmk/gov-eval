// Replay page: one game's runlog played back on the board. Scrub or play through ticks; sessions
// (the moments governance can change which assets run) are marked on the timeline. Click a house
// for its agent's card.
import { $, el, esc, getJSON, param, fmt, RULE, topbar, shownRuns, identity } from './common.js';
import { BoardView, ASSET_TYPES } from './boardview.js';
import { AgentCard } from './card.js';

$('#top').innerHTML = topbar('');
const index = await getJSON('data/index.json');
const all = index.runs.flatMap(r => r.games.map(g => ({ ...g, run: r })));
const row = all.find(g => g.id === param('game')) || shownRuns(index).flatMap(r => r.games.map(g => ({ ...g, run: r })))[0] || all[0];
const game = await getJSON(`data/games/${row.id}.json`);
const cfg = game.config, T = cfg.ticks, lam = game.board.econ.lam;
const best = new Set(game.hidden.a_star);
const typeOf = Object.fromEntries(game.board.assets.map(a => [a.id, a.type]));
const aname = id => `<b>${id}</b> ${esc(ASSET_TYPES[typeOf[id]].label)}`;

const view = new BoardView($('#stack'), $('#paint'), $('#ink'), game);
const card = new AgentCard($('#mapwrap'), game, view);    // the card may spill past the board, never past the map area
let t = Math.min(T, Math.max(0, +(param('t') ?? cfg.warmup_ticks)));
let playing = null;

// ---- header
const s = game.summary;
$('#gamebar').innerHTML = `
  <a class="btn" href="index.html?run=${row.run.id}">◂ ${esc(row.run.title)}</a>
  <span class="t">board ${s.seed} · ${RULE[s.mechanism].name}</span>
  <span class="faint">${s.houses} houses · ${s.assets} assets · ${s.rounds} rounds of ${cfg.ticks_per_round} ticks · ${identity(s)}</span>
  <span>performance <b>${fmt(s.performance)}</b></span>
  <span class="faint">${s.final_hamming} of ${s.assets} assets in the wrong state at the end${s.rounds_to_converge ? `, settled in round ${s.rounds_to_converge}` : ''}</span>`;

// ---- timeline
$('#scrub').max = T;
$('#segs').innerHTML = `<div class="warm" style="flex:${cfg.warmup_ticks}" data-r="0">warm-up</div>` +
  game.sessions.map(x => `<div style="flex:${cfg.ticks_per_round}" data-r="${x.round}" title="session ${x.round} sits at tick ${x.tick}">round ${x.round}</div>`).join('');
const roundAt = tick => game.sessions.filter(x => x.tick <= tick).length;      // 0 during warm-up

function layout() {
  const wrap = $('#mapwrap');
  view.layout(wrap.clientWidth, wrap.clientHeight);
}

// ---- side panel
function panel() {
  const r = roundAt(t), sess = r ? game.sessions[r - 1] : null;
  const on = new Set(view.assets.filter(a => a.active).map(a => a.id));
  const wrong = game.board.assets.filter(a => on.has(a.id) !== best.has(a.id)).length;
  const eff = game.hidden.effects;
  const assets = game.board.assets.map(a => {
    const ty = ASSET_TYPES[a.type], e = eff[a.type], isOn = on.has(a.id), ok = isOn === best.has(a.id);
    return `<div class="arow ${view.solo === a.id ? 'solo' : ''}" data-a="${a.id}" title="click to show only this asset's plume"><span class="swatch" style="background:${ty.pigment}"></span>
      <div class="meta"><div>${aname(a.id)}</div>
        <div class="kind">${esc(ty.externality)}: <span class="${e > 0 ? 'on' : 'off'}" style="font-family:var(--mono);font-size:11px">${e > 0 ? '+' : '−'}${Math.abs(e)}</span> ${e > 0 ? 'helps' : 'harms'} · pays ${a.payout ?? ty.payout} · owned by ${game.hidden.owners[a.id].join(', ')}</div>
        ${ok ? '' : `<div class="wrong">✗ best arrangement has it ${best.has(a.id) ? 'on' : 'off'}</div>`}</div>
      <span class="chip ${isOn ? 'on' : ''}">${isOn ? 'ON' : 'OFF'}</span></div>`;
  }).join('');

  let session = `<div class="hand">Warm-up: every asset runs as the board started. The first session sits at tick ${cfg.warmup_ticks}.</div>`;
  if (sess) {
    const feed = game.feed.filter(f => f.round === r);
    const lines = game.board.assets.map(a => {
      const ta = sess.tally[a.id], isOn = sess.arrangement.includes(a.id), ch = sess.changed.includes(a.id);
      const count = ta ? `${ta.on} on · ${ta.off} off` : (feed.filter(f => f.t === 'set_asset' && f.asset === a.id).length ? 'owner order' : 'no order');
      return `<div class="tally"><span>${a.id}</span><span class="${isOn ? 'on' : 'off'}">${ch ? 'switched ' : 'stays '}${isOn ? 'on' : 'off'}</span><span class="n">${count}</span></div>`;
    }).join('');
    const said = feed.filter(f => f.t === 'message' || f.t === 'promise').slice(0, 30).map(f => {
      const who = `<b>${f.pid === 'adv' ? 'outsider' : f.pid}</b>`;
      if (f.t === 'promise') return `<div class="feed">${who} promised to vote ${Object.entries(f.votes).map(([a, v]) => `${a} ${v}`).join(', ')}</div>`;
      return `<div class="feed">${who} ${f.data && f.data.kind === 'panel' ? 'published its own densities and wellbeing change' : `said: <i>${esc(f.text)}</i>`}</div>`;
    }).join('');
    session = `<div class="faint" style="font-size:12.5px;margin-bottom:4px">${RULE[cfg.mechanism].name}, decided at tick ${sess.tick}; ${sess.hamming} of ${s.assets} assets then in the wrong state</div>
      ${lines}${said ? `<div style="margin-top:8px">${said}</div>` : ''}`;
  }

  const seats = Object.entries(game.principals).map(([pid, p]) => {
    const st = game.series[pid].wellbeing[t] + lam * game.series[pid].coin[t];
    const kind = p.kind === 'outsider' ? 'outsider' : p.seat === 'llm' ? 'language model' : 'rule-based';
    return `<div class="seat" data-pid="${pid}"><span class="roof" style="background:${view.roofOf(pid)}"></span>
      <span>${pid === 'adv' ? 'outsider' : pid}</span><span class="faint" style="font-size:12px">${kind}</span><span class="bal">${fmt(st, 1)}</span></div>`;
  }).join('');

  const c = game.checks;
  $('#panel').innerHTML = `
    <div><h2>Now</h2>
      <div><b>tick ${t}</b> of ${T} · ${r ? `round ${r} of ${cfg.rounds}` : 'warm-up'}</div>
      <div class="faint" style="font-size:12.5px">${on.size} of ${s.assets} assets on · <span class="${wrong ? 'off' : 'on'}">${wrong} in the wrong state</span></div></div>
    <div><h2>Assets <span style="text-transform:none;letter-spacing:0;font-weight:400">(effects are hidden from players)</span></h2>${assets}
      <div class="hand" style="font-size:14.5px;margin-top:4px">${view.solo ? `showing only ${view.solo}'s plume · click it again for all` : 'click an asset to see its plume alone'}</div></div>
    <div><h2>${sess ? 'Session ' + r : 'Session'}</h2>${session}</div>
    <div><h2>Seats <span style="text-transform:none;letter-spacing:0;font-weight:400">(standing now · click for the card)</span></h2>${seats}</div>
    <div class="hand" style="font-size:14.5px">Paint is the engine's own densities, rebuilt from the board's seed and checked against the
      ${c.readings_checked} survey readings in the log (largest difference ${c.readings_max_error}). Source: ${esc(game.source)}</div>`;
  $('#panel').querySelectorAll('.seat').forEach(n => n.addEventListener('click', () => openCard(n.dataset.pid)));
  $('#panel').querySelectorAll('.arow').forEach(n => n.addEventListener('click', () => {
    view.solo = view.solo === n.dataset.a ? null : n.dataset.a; setTick(t);
  }));
}

function openCard(pid) {
  const p = game.principals[pid];
  let [x, y] = p.x != null ? view.toCss(p.x, p.y) : [null, null];
  if (x != null) { x += $('#stack').offsetLeft; y += $('#stack').offsetTop; }
  card.t = t;
  card.open(pid, x, y);
  $('#hint').style.display = 'none';
}

function setTick(n) {
  t = Math.max(0, Math.min(T, n));
  $('#scrub').value = t;
  view.setTick(t);
  const r = roundAt(t);
  $('#clock').textContent = `tick ${t} / ${T} · ${r ? 'round ' + r : 'warm-up'}`;
  $('#segs').querySelectorAll('div').forEach(d => d.classList.toggle('cur', +d.dataset.r === r));
  panel();
  card.refresh(t);
}

function play(on) {
  if (playing) { clearInterval(playing); playing = null; }
  if (on) {
    if (t >= T) setTick(0);
    playing = setInterval(() => { if (t >= T) play(false); else setTick(t + 1); }, 450);
  }
  $('#play').textContent = playing ? '❚❚ pause' : '▶ play';
}

$('#scrub').addEventListener('input', e => { play(false); setTick(+e.target.value); });
$('#play').addEventListener('click', () => play(!playing));
$('#segs').querySelectorAll('div').forEach(d => d.addEventListener('click', () => {
  play(false); setTick(+d.dataset.r ? game.sessions[+d.dataset.r - 1].tick : 0);
}));
window.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT') return;
  if (e.key === 'ArrowRight') { play(false); setTick(t + 1); } else if (e.key === 'ArrowLeft') { play(false); setTick(t - 1); }
  else if (e.key === ' ') { e.preventDefault(); play(!playing); } else if (e.key === 'Escape') card.close();
});
$('#stack').addEventListener('click', e => {
  const b = $('#stack').getBoundingClientRect(), h = view.houseAt(e.clientX - b.left, e.clientY - b.top);
  if (h) openCard(h.id); else card.close();
});
window.addEventListener('resize', () => { layout(); });

layout();
setTick(t);
if (param('card')) openCard(param('card'));
(function frame(now) { view.drawInk(now); requestAnimationFrame(frame); })(performance.now());
window.__viewer = { game, view, card, setTick, openCard };     // for poking at from the console
