// Run page: every run on the left, one run's games on the right (results chart + table). Click a game to replay it.
import { $, el, esc, getJSON, param, fmt, int, usd, RULE, addUsage, reprice, tooltip, topbar, showAll, shownRuns, identity } from './common.js';

$('#top').innerHTML = topbar('runs');
const tip = tooltip();
const index = await getJSON('data/index.json');
const listed = shownRuns(index);
const run = index.runs.find(r => r.id === param('run')) || listed[listed.length - 1];
const keep = showAll() ? '&all=1' : '';
const replay = g => `replay.html?game=${encodeURIComponent(g.id)}`;

// ---- left: the runs
for (const r of (listed.includes(run) ? listed : [...listed, run])) {
  const u = Object.values(r.games.reduce((acc, g) => addUsage(acc, g.models), {}));
  const calls = u.reduce((s, x) => s + x.calls, 0);
  $('#runs').appendChild(el('a', { class: 'runcard' + (r === run ? ' sel' : ''), href: `index.html?run=${r.id}${keep}` },
    `<div class="t">${esc(r.title)}${r.hidden ? ' <span class="faint" style="font-weight:400">· superseded</span>' : ''}</div>
     <div class="m">${r.date} · ${r.games.length} game${r.games.length > 1 ? 's' : ''} · ${calls ? int(calls) + ' model calls' : 'no model calls'}</div>`));
}
$('#runs').appendChild(el('div', { class: 'hand', style: 'padding:6px 4px' },
  'A run is a batch of games launched together. A game is one play of one board.'));
const hiddenRuns = index.runs.filter(r => r.hidden).length;
if (hiddenRuns) {
  $('#runs').appendChild(el('div', { class: 'faint', style: 'padding:6px 4px;font-size:12px' }, showAll()
    ? `<a href="index.html">Hide the ${hiddenRuns} superseded run${hiddenRuns > 1 ? 's' : ''}</a>`
    : `${hiddenRuns} earlier run${hiddenRuns > 1 ? 's are' : ' is'} hidden as superseded. <a href="index.html?all=1">Show</a>`));
}

// ---- right: the selected run
const games = run.games;
const usage = games.reduce((acc, g) => addUsage(acc, g.models), {});
const tot = Object.values(usage).reduce((s, u) => ({ cost: s.cost + u.cost_usd, re: s.re + reprice(u), calls: s.calls + u.calls }), { cost: 0, re: 0, calls: 0 });
const settled = games.filter(g => g.converge != null).length;
// A game is coloured by its rule. Where one run plays the same rule with model seats and with rule-based seats,
// the model-played games take a colour of their own.
const MODEL_HEX = '#2f7d62';
const mixed = m => new Set(games.filter(g => g.mechanism === m).map(g => g.condition)).size > 1;
const hexOf = g => (mixed(g.mechanism) && g.seats.llm) ? MODEL_HEX : RULE[g.mechanism].hex;
const condColor = c => hexOf(games.find(g => g.condition === c));

const tiles = [
  ['games', games.length, `${games[0].houses} houses, ${games[0].assets} assets, ${games[0].rounds} rounds each`],
  ...run.conditions.map(c => ['performance', fmt(run.pooled[c]), `<span class="dot" style="background:${condColor(c)}"></span>${esc(c)}, pooled`]),
  ['settled on the best', `${settled} of ${games.length}`, 'games that reached the best arrangement and stayed'],
  ['model cost', tot.calls ? usd(tot.cost) : '—', tot.calls ? `logged · ${usd(tot.re)} at example rates` : 'no language model in this run'],
];
$('#run').innerHTML = `
  <h2>Run</h2>
  <h3 style="font-size:19px">${esc(run.title)}</h3>
  ${run.hidden ? `<div class="off" style="max-width:820px;margin:4px 0">Superseded. ${esc(run.hidden_why || '')}</div>` : ''}
  <div class="faint" style="max-width:820px">${esc(run.note)}</div>
  <div class="tiles">${tiles.map(([k, v, n]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="n">${n}</div></div>`).join('')}</div>
  <section>
    <h2>Performance, game by game</h2>
    <div class="legend">${run.conditions.map(c => `<span><span class="dot" style="background:${condColor(c)}"></span>${esc(c)}</span>`).join('')}
      <span class="faint">a dashed line is that rule's pooled figure · click a dot to replay the game</span></div>
    <div id="chart"></div>
  </section>
  <section>
    <h2>Games</h2>
    <table id="games"></table>
  </section>
  <section class="defs">
    <p><b>One account per player / extra accounts free.</b> What the game enforced about identity. With one account per player a rule is handed an identity system for free; figures are comparable only between games played under the same setting.</p>
    <p><b>Performance.</b> Welfare the game gained over leaving every asset on, divided by what the best held arrangement would have gained. 0 = governance achieved nothing, 1 = it matched the best held arrangement, above 1 = it also timed its switches well.</p>
    <p><b>Best held arrangement.</b> The set of assets that earns the most if switched to at the first session and never changed. The engine solves it exactly.</p>
    <p><b>Assets in the wrong state.</b> How many assets are on when the best held arrangement has them off, or the reverse. The strip shows this after each round: blank = none wrong, darker = more wrong.</p>
    <p><b>Pooled.</b> Summed over the games before dividing, so one board with a tiny possible gain cannot dominate.</p>
  </section>`;

// ---- chart: one row per board, one dot per rule, joined (the same board under both rules)
{
  const seeds = [...new Set(games.map(g => g.seed))].sort((a, b) => a - b);
  const W = 860, L = 86, R = 30, rowH = 26, top = 26, H = top + seeds.length * rowH + 30;
  const hi = Math.max(1.05, ...games.map(g => g.performance ?? 0)), lo = Math.min(0, ...games.map(g => g.performance ?? 0));
  const x = v => L + (v - lo) / (hi - lo) * (W - L - R);
  const y = s => top + seeds.indexOf(s) * rowH + rowH / 2;
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Performance per game">`;
  for (const t of [0, 0.25, 0.5, 0.75, 1]) {
    s += `<line x1="${x(t)}" x2="${x(t)}" y1="${top - 4}" y2="${H - 26}" stroke="#ddd5c2" stroke-width="${t === 0 || t === 1 ? 1.4 : 1}"/>
          <text x="${x(t)}" y="${H - 10}" text-anchor="middle" font-family="IBM Plex Mono" font-size="11" fill="#6a665c">${t}</text>`;
  }
  s += `<text x="${x(0)}" y="12" text-anchor="middle" font-family="Caveat" font-size="15" fill="#6a665c">nothing gained</text>
        <text x="${x(1)}" y="12" text-anchor="middle" font-family="Caveat" font-size="15" fill="#6a665c">best held arrangement</text>`;
  run.conditions.forEach((c, i) => {
    const p = run.pooled[c], hex = condColor(c);
    if (p == null || games.filter(g => g.condition === c).length < 2) return;      // one game: its dot says it all
    s += `<line x1="${x(p)}" x2="${x(p)}" y1="${top - 4}" y2="${H - 26}" stroke="${hex}" stroke-width="1.6" stroke-dasharray="5 5"/>
          <text x="${x(p) + (i ? 5 : -5)}" y="${top + 6}" text-anchor="${i ? 'start' : 'end'}" font-family="IBM Plex Mono" font-size="11" fill="#2b2b2b">${fmt(p)}</text>`;
  });
  for (const sd of seeds) {
    const row = games.filter(g => g.seed === sd && g.performance != null);
    s += `<text x="${L - 12}" y="${y(sd) + 4}" text-anchor="end" font-family="IBM Plex Mono" font-size="11.5" fill="#2b2b2b">board ${sd}</text>`;
    if (row.length > 1) {
      const xs = row.map(g => x(g.performance));
      s += `<line x1="${Math.min(...xs)}" x2="${Math.max(...xs)}" y1="${y(sd)}" y2="${y(sd)}" stroke="#9a9180" stroke-width="2"/>`;
    }
    row.forEach(g => {
      const same = row.filter(o => Math.abs(o.performance - g.performance) < 0.012);      // two dots on one spot: nudge apart
      const dy = same.length > 1 ? (same.indexOf(g) - (same.length - 1) / 2) * 9 : 0;
      s += `<a href="${replay(g)}"><circle class="hit" data-id="${g.id}" cx="${x(g.performance)}" cy="${y(sd) + dy}" r="6" fill="${hexOf(g)}" stroke="#fdfbf6" stroke-width="2"/></a>`;
    });
  }
  s += '</svg>';
  $('#chart').innerHTML = s;
  $('#chart').querySelectorAll('.hit').forEach(c => {
    const g = games.find(o => o.id === c.dataset.id);
    c.addEventListener('mousemove', ev => tip.show(
      `board ${g.seed} · ${esc(g.condition)}<br>performance ${fmt(g.performance)}<br>${g.final_hamming} of ${g.assets} assets wrong at end<br>click to replay`, ev));
    c.addEventListener('mouseleave', tip.hide);
  });
}

// ---- table
{
  const shade = n => n === 0 ? 'transparent' : `rgba(43,43,43,${0.18 + 0.22 * Math.min(3, n)})`;
  const seatText = s => [s.llm && `${s.llm} model`, s.rule && `${s.rule} rule-based`, s.outsider && `${s.outsider} outsider`].filter(Boolean).join(' · ');
  const rows = [...games].sort((a, b) => a.seed - b.seed || a.mechanism.localeCompare(b.mechanism)).map(g => {
    const u = Object.values(g.models), cost = u.reduce((s, m) => s + (m.cost_usd || 0), 0), calls = u.reduce((s, m) => s + m.calls, 0);
    const cap = g.performance, w = cap == null ? 0 : Math.max(0, Math.min(1.2, cap)) * 70;
    return `<tr class="click" data-href="${replay(g)}">
      <td class="mono">board ${g.seed}</td>
      <td><span class="dot" style="background:${hexOf(g)}"></span>${RULE[g.mechanism].name}<span class="faint"> · ${identity(g)}</span></td>
      <td class="num">${fmt(cap)} <span class="bar" style="width:${w}px;background:${hexOf(g)}"></span><span style="display:inline-block;width:${84 - w}px"></span></td>
      <td><span class="strip" title="assets in the wrong state after each round: ${g.hamming.join(', ')}">${g.hamming.map(n => `<i style="background:${shade(n)}"></i>`).join('')}</span></td>
      <td class="num">${g.final_hamming} of ${g.assets}</td>
      <td class="num">${g.converge == null ? '<span class="faint">never</span>' : 'round ' + g.converge}</td>
      <td class="faint">${seatText(g.seats)}</td>
      <td class="num">${calls ? usd(cost) + (u.some(m => m.estimated) ? '*' : '') : '<span class="faint">—</span>'}</td>
      <td><a class="btn" href="${replay(g)}">replay ▸</a></td></tr>`;
  });
  $('#games').innerHTML = `<thead><tr><th>board</th><th>rule</th><th class="num">performance</th><th>wrong, round by round</th>
    <th class="num">wrong at end</th><th class="num">settled</th><th>seats</th><th class="num">model cost</th><th></th></tr></thead>
    <tbody>${rows.join('')}</tbody>`;
  $('#games').querySelectorAll('tr.click').forEach(tr => tr.addEventListener('click', ev => {
    if (!ev.target.closest('a')) location.href = tr.dataset.href;
  }));
  if (games.some(g => Object.values(g.models).some(m => m.estimated))) {
    $('#games').after(el('div', { class: 'note' }, '* No price was logged for this game: its model turns were answered by subagents, and its token counts are estimates from text length. See the cost page.'));
  }
}
