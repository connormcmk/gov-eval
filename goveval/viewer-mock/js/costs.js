// Cost page: what each run cost, per model. Logged cost comes from the runlog's usage records;
// "at these rates" re-prices the logged tokens with rates typed here.
import { $, esc, getJSON, int, usd, addUsage, rates, setRates, reprice, topbar, shownRuns } from './common.js';

$('#top').innerHTML = topbar('costs');
const index = await getJSON('data/index.json');

function draw() {
  const r = rates();
  let body = '', grand = { calls: 0, in: 0, out: 0, cost: 0, re: 0 };
  for (const run of shownRuns(index)) {
    const usage = run.games.reduce((acc, g) => addUsage(acc, g.models), {});
    const models = Object.entries(usage);
    body += `<tr class="run"><td colspan="8"><a href="index.html?run=${run.id}">${esc(run.title)}</a>
      <span class="faint" style="font-weight:400"> · ${run.date} · ${run.games.length} game${run.games.length > 1 ? 's' : ''}</span></td></tr>`;
    if (!models.length) {
      body += `<tr><td class="sub faint" colspan="8">no model calls: every seat was rule-based</td></tr>`;
      continue;
    }
    for (const [m, u] of models) {
      const re = reprice(u, r);
      grand.calls += u.calls; grand.in += u.input_tokens; grand.out += u.output_tokens; grand.cost += u.cost_usd; grand.re += re;
      body += `<tr><td class="sub mono">${esc(m)}${u.estimated ? ' *' : ''}</td><td class="num">${u.games}</td><td class="num">${u.seats}</td>
        <td class="num">${int(u.calls)}</td><td class="num">${int(u.input_tokens)}</td><td class="num">${int(u.output_tokens)}</td>
        <td class="num">${usd(u.cost_usd)}</td><td class="num">${usd(re)}</td></tr>`;
    }
  }
  body += `<tr class="total"><td>all runs</td><td></td><td></td><td class="num">${int(grand.calls)}</td><td class="num">${int(grand.in)}</td>
    <td class="num">${int(grand.out)}</td><td class="num">${usd(grand.cost)}</td><td class="num">${usd(grand.re)}</td></tr>`;
  $('#rows').innerHTML = body;
}

$('#main').innerHTML = `
  <h2>Model cost</h2>
  <h3 style="font-size:19px">What each run cost, per model</h3>
  <div class="faint" style="max-width:820px">Every model turn is metered in the runlog against the seat that took it, so cost adds up per agent,
    per game, per run and per model. Per-agent cost is on the agent's card in a replay.</div>
  <div style="margin:14px 0 6px" class="mono">re-price logged tokens at
    $ <input class="rate" id="rin" type="number" step="0.05" min="0"> per million input,
    $ <input class="rate" id="rout" type="number" step="0.05" min="0"> per million output
    <span class="faint">(example rates; type the real ones)</span></div>
  <table>
    <thead><tr><th>run / model</th><th class="num">games</th><th class="num">agents</th><th class="num">model calls</th>
      <th class="num">input tokens</th><th class="num">output tokens</th><th class="num">logged cost</th><th class="num">at these rates</th></tr></thead>
    <tbody id="rows"></tbody>
  </table>
  <div class="note">* <b>subagent-haiku</b>: in the first live game each model turn was answered by a small-model subagent reading a prompt file.
    No price was charged through an API, so the logged cost is $0, and the token counts are estimates from text length, not provider counts.
    With an aggregator such as OpenRouter the logged column fills in from the cost it returns with each reply.</div>
  <div class="note">Also in the runlog and not drawn in this mock: who funds each seat, and how much input was read from cache.</div>`;
const r0 = rates();
$('#rin').value = r0.in; $('#rout').value = r0.out;
for (const id of ['rin', 'rout']) {
  $('#' + id).addEventListener('input', () => { setRates({ in: +$('#rin').value || 0, out: +$('#rout').value || 0 }); draw(); });
}
draw();
