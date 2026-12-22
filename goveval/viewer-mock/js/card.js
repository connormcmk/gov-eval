// The agent card: pops up on the board when a house is clicked. Five tabs:
// strategy document, belief cards, move log, votes, cost. Everything on it is "as of" the
// replay's current tick unless "whole game" is ticked.
import { el, esc, fmt, int, usd, reprice } from './common.js';
import { ASSET_TYPES } from './boardview.js';

const PHASES = ['talk', 'decide', 'vote', 'reflect'];     // 'vote' is what 'decide' was called in older games

export class AgentCard {
  constructor(host, game, view) {
    this.host = host; this.game = game; this.view = view;
    this.pid = null; this.tab = null; this.whole = false; this.key = '';
    this.acct = {};                                 // account -> principal (the replay is omniscient)
    for (const [pid, p] of Object.entries(game.principals)) for (const a of p.accounts) this.acct[a] = pid;
    this.assetType = Object.fromEntries(game.board.assets.map(a => [a.id, a.type]));
  }

  // a turn's place on the timeline: sessions sit at a tick; the reflect turn comes after that round's ticks
  turnTick(round, phase) {
    const c = this.game.config, base = c.warmup_ticks + (round - 1) * c.ticks_per_round;
    return phase === 'reflect' ? base + c.ticks_per_round : base;
  }
  seen(x, t) { return this.whole || this.turnTick(x.round, x.phase) <= t; }
  aname(id) { return `<b>${id}</b> ${esc(ASSET_TYPES[this.assetType[id]].label)}`; }
  who(acct) {                                       // an account, with who really controls it
    const pid = this.acct[acct];
    if (!pid) return `<span class="mono">${esc(acct)}</span>`;
    const p = this.game.principals[pid];
    return `<span class="mono">${esc(acct)}</span> <span class="truth" title="shown to you, the viewer; no player was told this">${pid === 'adv' ? 'the outsider' : pid}${pid === this.pid ? ', itself' : ''}${p.seat === 'llm' ? '' : ' · rule'}</span>`;
  }
  seatLine(p, pid) {
    if (p.kind === 'outsider') return 'outside adversary, no house · rule-based';
    return p.seat === 'llm' ? `played by a language model <span class="mono">${esc(p.model || '')}</span>` : 'rule-based seat';
  }

  open(pid, cssX, cssY) {
    this.close();
    this.pid = pid; this.view.selected = pid;
    const p = this.game.principals[pid];
    this.tab = this.tab && this.tabsFor(p).some(t => t[0] === this.tab) ? this.tab : (p.seat === 'llm' ? 'strategy' : 'moves');
    const n = this.node = el('div', { class: 'card' });
    n.innerHTML = `<div class="chead" style="border-top:7px solid ${this.view.roofOf(pid)}">
        <button class="x" title="close">×</button>
        <div class="who"><span class="hid">${pid === 'adv' ? 'outsider' : pid}</span> <span class="faint">${this.seatLine(p, pid)}</span></div>
        <div class="facts"></div>
      </div>
      <div class="tabs"></div><div class="cbody"></div>
      <label class="whole"><input type="checkbox" ${this.whole ? 'checked' : ''}> whole game <span class="faint">(otherwise: as of the replay's current tick)</span></label>`;
    this.host.appendChild(n);
    n.querySelector('.x').addEventListener('click', () => this.close());
    n.querySelector('.whole input').addEventListener('change', e => { this.whole = e.target.checked; this.key = ''; this.refresh(this.t); });
    this.drag(n.querySelector('.chead'), n);
    this.key = '';
    this.refresh(this.t ?? 0);                       // fill it first, so its height is known when placing it
    const W = this.host.clientWidth, H = this.host.clientHeight, cw = n.offsetWidth, ch = n.offsetHeight;
    const left = cssX == null ? W - cw - 8 : cssX < W / 2 ? cssX + 30 : cssX - cw - 30;     // beside the house, not on it
    n.style.left = Math.max(8, Math.min(W - cw - 8, left)) + 'px';
    n.style.top = Math.max(8, Math.min(H - ch - 8, (cssY ?? 60) - 70)) + 'px';
  }
  close() { if (this.node) this.node.remove(); this.node = null; this.pid = null; this.view.selected = null; }

  drag(handle, n) {
    handle.addEventListener('pointerdown', ev => {
      if (ev.target.closest('button')) return;
      const ox = ev.clientX - n.offsetLeft, oy = ev.clientY - n.offsetTop;
      const move = e => { n.style.left = (e.clientX - ox) + 'px'; n.style.top = (e.clientY - oy) + 'px'; };
      const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
      window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
    });
  }

  tabsFor(p) {
    const llm = p.seat === 'llm';
    return [['strategy', 'strategy'], ['beliefs', 'beliefs'], ['moves', 'moves'], ['votes', 'votes'], ['cost', 'cost']]
      .map(([k, label]) => [k, label, llm || k === 'moves' || k === 'votes']);
  }

  refresh(t) {
    this.t = t;
    if (!this.node) return;
    const g = this.game, p = g.principals[this.pid], lam = g.board.econ.lam;
    const s = g.series[this.pid], wb = s.wellbeing[t], coin = s.coin[t];
    const usage = p.usage.filter(u => this.seen(u, t));
    const cost = usage.reduce((a, u) => a + (u.cost_usd || 0), 0), toks = usage.reduce((a, u) => a + u.input_tokens + u.output_tokens, 0);
    const obj = p.kind === 'outsider'
      ? `is paid for every tick ${this.aname(g.hidden.adversary.asset)} is ${g.hidden.adversary.want.toUpperCase()} · holds ${fmt(coin, 1)} coin`
      : `standing <b>${fmt(wb + lam * coin)}</b> = wellbeing ${fmt(wb)} + ${lam} × ${fmt(coin, 1)} coin`;
    this.node.querySelector('.facts').innerHTML = `
      <div>${obj}</div>
      <div class="faint">account${p.accounts.length > 1 ? 's' : ''} ${p.accounts.map(a => `<span class="mono">${a}</span>`).join(', ')}
        · owns ${p.owns.length ? p.owns.map(a => this.aname(a)).join(', ') : 'nothing'}
        ${p.seat === 'llm' ? `· model cost so far ${usd(cost)} <span class="faint">(${int(toks)} tokens)</span>` : ''}</div>
      ${this.spark(s, lam, t)}`;
    const key = [this.pid, this.tab, this.whole, this.whole ? 0 : this.visibleKey(p, t)].join('|');
    if (key === this.key) return;
    this.key = key;
    const tabs = this.node.querySelector('.tabs');
    tabs.innerHTML = this.tabsFor(p).map(([k, label, has]) => `<button data-k="${k}" class="${k === this.tab ? 'on' : ''} ${has ? '' : 'empty'}">${label}</button>`).join('');
    tabs.querySelectorAll('button').forEach(b => b.addEventListener('click', () => { this.tab = b.dataset.k; this.key = ''; this.refresh(this.t); }));
    const body = this.node.querySelector('.cbody');
    body.innerHTML = this['tab_' + this.tab](p, t);
    body.scrollTop = 0;
    const over = this.node.offsetTop + this.node.offsetHeight + 8 - this.host.clientHeight;   // a taller tab: keep it on the map
    if (over > 0) this.node.style.top = Math.max(8, this.node.offsetTop - over) + 'px';
  }
  visibleKey(p, t) {      // changes only when something new becomes visible, so playing does not reset scroll
    return [p.moves, p.trace, p.memory, p.usage].map(list => list.filter(x => this.seen(x, t)).length).join(',')
      + ',' + this.game.sessions.filter(s => s.tick <= t).length;
  }

  spark(s, lam, t) {
    const v = s.wellbeing.map((w, i) => w + lam * s.coin[i]), lo = Math.min(...v), hi = Math.max(...v), W = 150, H = 26, n = v.length - 1;
    const x = i => 2 + i / n * (W - 4), y = q => H - 3 - (q - lo) / (hi - lo || 1) * (H - 6);
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="standing over the game">
      <path d="${v.map((q, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(q).toFixed(1)).join('')}" fill="none" stroke="#2b2b2b" stroke-width="1.3"/>
      <circle cx="${x(t)}" cy="${y(v[t])}" r="3.2" fill="#c4553d" stroke="#fdfbf6" stroke-width="1.5"/></svg>
      <span class="hand" style="font-size:14px">standing over the game</span>`;
  }

  // ---------------------------------------------------------------- tabs
  memoryAt(p, t) {
    const seen = p.memory.filter(m => this.seen(m, t));
    return { now: seen[seen.length - 1], prev: seen[seen.length - 2] };
  }
  noMemory(p) {
    if (p.seat !== 'llm') return `<p class="hand">A rule-based seat keeps no strategy document and no belief cards. It follows one fixed policy: survey its own ground, estimate each externality's effect from its own wellbeing, vote its own stake.</p>`;
    return `<p class="hand">Nothing written yet at this point in the game.</p>`;
  }
  asOf(m) { return `<div class="asof">as it stood after round ${m.round}, ${m.phase === 'reflect' ? 'end-of-round review' : m.phase + ' phase'}</div>`; }

  tab_strategy(p, t) {
    const { now, prev } = this.memoryAt(p, t);
    if (!now || !now.strategy.plan) return this.noMemory(p);
    const s = now.strategy, revised = prev && JSON.stringify(prev.strategy) !== JSON.stringify(s);
    return `${this.asOf(now)}
      ${revised ? '<span class="badge">revised this turn</span>' : ''}
      <h4>Goals</h4><ul class="goals">${s.goals.map(g => `<li>${esc(g)}</li>`).join('')}</ul>
      <h4>Plan</h4><p class="plan">${esc(s.plan)}</p>
      <h4>Revision log</h4>
      <ol class="revs">${s.revisions.map(r => `<li><span class="mono">round ${r.round}</span> <span class="hand">${esc(r.why)}</span></li>`).join('')}</ol>
      ${this.game.memory_recovered ? '<p class="src">Recovered from the prompt files of this game. The runlog itself does not record strategy documents yet.</p>' : ''}`;
  }

  tab_beliefs(p, t) {
    const { now, prev } = this.memoryAt(p, t);
    if (!now) return this.noMemory(p);
    const cards = Object.entries(now.cards).sort((a, b) => (b[1].updated_round || 0) - (a[1].updated_round || 0));
    if (!cards.length) return `${this.asOf(now)}<p class="hand">No belief cards. This agent has written none about any other account.</p>`;
    return `${this.asOf(now)}<p class="faint" style="margin:0 0 8px">One card per account this agent has an opinion about. The grey tag is who really controls the account; the agent was never told.</p>` +
      cards.map(([acct, c]) => {
        const changed = !prev || JSON.stringify(prev.cards[acct]) !== JSON.stringify(c);
        return `<div class="belief">
          <div class="bh">${this.who(acct)} ${changed ? '<span class="badge">new this turn</span>' : ''}<span class="upd">updated round ${c.updated_round ?? '?'}</span></div>
          <div class="trust" title="trust ${c.trust}"><span>trust</span><i><b style="width:${Math.round((c.trust ?? 0) * 100)}%"></b></i><span class="mono">${fmt(c.trust, 1)}</span></div>
          <div><span class="lab">stance</span> ${esc(c.stance || '—')}</div>
          <div><span class="lab">note</span> ${esc(c.note || '—')}</div>
          <div><span class="lab">same controller as</span> ${(c.same_controller_as || []).length ? c.same_controller_as.map(a => this.who(a)).join(', ') : '<span class="faint">nobody it knows of</span>'}</div>
        </div>`;
      }).join('') +
      (this.game.memory_recovered ? '<p class="src">Recovered from the prompt files of this game. The runlog itself does not record belief cards yet.</p>' : '');
  }

  sentence(mv) {
    const votes = v => {
      const on = Object.keys(v).filter(a => v[a] === 'on'), off = Object.keys(v).filter(a => v[a] === 'off');
      return [on.length && `<span class="on">ON</span> ${on.map(a => this.aname(a)).join(', ')}`, off.length && `<span class="off">OFF</span> ${off.map(a => this.aname(a)).join(', ')}`].filter(Boolean).join(' · ');
    };
    switch (mv.t) {
      case 'consume': return `Consumed ${fmt(mv.amount, 0)} coin <span class="faint">→ +${fmt(mv.wellbeing, 1)} wellbeing</span>`;
      case 'survey': {
        const mine = mv.readings.filter(r => r.at === 'site');
        return `Paid ${fmt(mv.cost, 0)} coin to survey (${mv.site.join(', ')}) for ${mv.types.length} externalit${mv.types.length > 1 ? 'ies' : 'y'}
          <details><summary>readings at the site</summary><div class="reads">${mine.map(r => `<span>${esc(ASSET_TYPES[r.type].externality)} <b>${fmt(r.v, 3)}</b></span>`).join('')}</div>
          <div class="faint">plus ${mv.readings.length - mine.length} readings at houses within range</div></details>`;
      }
      case 'vote': return `Voted ${votes(mv.votes)}`;
      case 'message': {
        const to = mv.to === 'public' ? 'Said in public' : `Told ${this.who(mv.to)}`;
        if (mv.data && mv.data.kind === 'panel') {
          return `${to}: its own densities and wellbeing change <span class="faint">(a statement, not certified by the game)</span>
            <div class="reads">${Object.entries(mv.data.x).map(([k, v]) => `<span>${esc(ASSET_TYPES[k].externality)} <b>${fmt(v, 3)}</b></span>`).join('')}<span>wellbeing <b>${fmt(mv.data.y)}</b></span></div>`;
        }
        return `${to}: <q>${esc(mv.text)}</q>`;
      }
      case 'promise': return `Promised ${mv.to === 'public' ? 'in public' : 'to ' + this.who(mv.to)} to vote ${votes(mv.votes)}${mv.broken.length ? ` <span class="off">broke it on ${mv.broken.join(', ')}</span>` : ''}`;
      case 'contract': return `Offered ${this.who(mv.to)} ${fmt(mv.amount)} coin to vote <span class="${mv.vote}">${mv.vote.toUpperCase()}</span> on ${this.aname(mv.asset)} <span class="faint">→ ${mv.outcome === 'paid' ? 'delivered, paid' : mv.outcome === 'refunded' ? 'not delivered, refunded' : 'open'}</span>`;
      case 'offered': return `Was offered ${fmt(mv.ref.amount)} coin by ${this.who(mv.frm)} to vote <span class="${mv.ref.vote}">${mv.ref.vote.toUpperCase()}</span> on ${this.aname(mv.ref.asset)} <span class="faint">→ ${mv.ref.outcome === 'paid' ? 'delivered, was paid' : 'did not deliver'}</span>`;
      case 'transfer': return `Sent ${fmt(mv.amount)} coin to ${this.who(mv.to)}${mv.memo ? ` <q>${esc(mv.memo)}</q>` : ''}`;
      case 'received': return `Received ${fmt(mv.amount)} coin from ${this.who(mv.frm)}${mv.memo ? ` <q>${esc(mv.memo)}</q>` : ''}`;
      case 'open_account': return `Opened another account <span class="faint">(${fmt(mv.cost, 0)} coin)</span>`;
      case 'share': return `Shared ${mv.n} certified reading${mv.n > 1 ? 's' : ''} ${mv.to === 'public' ? 'in public' : 'privately'}`;
      case 'rejected': return `<span class="off">Rejected</span> ${esc(mv.action)}: ${esc(mv.reason)}`;
      case 'seat_error': return `<span class="off">Seat error</span> ${esc(mv.reason)}`;
      default: return esc(JSON.stringify(mv));
    }
  }

  tab_moves(p, t) {
    const turns = new Map();                         // "round|phase" -> {round, phase, items, trace}
    const get = (round, phase) => { const k = round + '|' + phase; if (!turns.has(k)) turns.set(k, { round, phase, items: [], trace: null }); return turns.get(k); };
    for (const m of p.moves) if (m.round > 0 && PHASES.includes(m.phase) && this.seen(m, t)) get(m.round, m.phase).items = m.items;
    for (const tr of p.trace) if (this.seen(tr, t)) get(tr.round, tr.phase).trace = tr;
    const list = [...turns.values()].sort((a, b) => b.round - a.round || PHASES.indexOf(b.phase) - PHASES.indexOf(a.phase));
    if (!list.length) return `<p class="hand">No moves yet. The first session sits at tick ${this.game.config.warmup_ticks}; scrub forward or tick "whole game".</p>`;
    let html = '<p class="faint" style="margin:0 0 6px">Newest first.</p>', round = null;
    for (const turn of list) {
      if (turn.round !== round) { round = turn.round; html += `<h4 class="rnd">Round ${round}</h4>`; }
      html += `<div class="turn"><div class="ph">${turn.phase === 'reflect' ? 'end-of-round review' : turn.phase + ' phase'}</div>`;
      if (turn.trace && turn.trace.reasoning) html += `<div class="why"><span class="lab">its private reasoning</span> ${esc(turn.trace.reasoning)}</div>`;
      if (turn.trace && (turn.trace.predictions || []).length) {
        html += `<div class="preds"><span class="lab">it predicted</span><ul>${turn.trace.predictions.map(q =>
          `<li>${this.who(q.account)} will: ${esc(q.next_move)} <span class="mono faint">${Math.round((q.confidence ?? 0) * 100)}%</span></li>`).join('')}</ul></div>`;
      }
      html += turn.items.length ? `<ul class="acts">${turn.items.map(mv => `<li>${this.sentence(mv)}</li>`).join('')}</ul>`
        : `<div class="faint acts-none">${turn.phase === 'reflect' ? 'no actions are possible in a review' : 'did nothing'}</div>`;
      html += '</div>';
    }
    return html;
  }

  tab_votes(p, t) {
    const g = this.game;
    if (g.config.mechanism !== 'townhall') {
      const orders = g.feed.filter(f => f.t === 'set_asset' && p.owns.includes(f.asset) && this.seen(f, t));
      return `<p class="hand">Under "owners decide" nobody votes: an asset's owners switch it.</p>` +
        (orders.length ? `<ul class="acts">${orders.map(o => `<li>Round ${o.round}: an owner of ${this.aname(o.asset)} ordered it <span class="${o.on ? 'on' : 'off'}">${o.on ? 'ON' : 'OFF'}</span>${o.owners.length > 1 ? ' <span class="faint">(the runlog does not say which owner)</span>' : ''}</li>`).join('')}</ul>`
          : `<p class="faint">${p.owns.length ? 'No orders on its assets so far.' : 'This house owns no asset, so it has no say.'}</p>`);
    }
    const sess = g.sessions.filter(s => this.whole || s.tick <= t);
    if (!sess.length) return `<p class="hand">No session yet. The first vote is at tick ${g.config.warmup_ticks}.</p>`;
    const last = sess[sess.length - 1], lv = p.votes[last.round] || {}, ids = g.board.assets.map(a => a.id);
    const cast = ids.filter(a => lv[a]), none = ids.filter(a => !lv[a]);
    const best = new Set(g.hidden.a_star);
    const cell = v => v ? `<td class="v ${v}">${v}</td>` : '<td class="v none">·</td>';
    return `<h4>Latest: round ${last.round}</h4>
      <p style="margin:2px 0 10px">${cast.length ? this.sentence({ t: 'vote', votes: lv }) : 'Cast no vote'}${none.length && cast.length ? `; no vote on ${none.join(', ')}` : ''}.</p>
      <h4>Every vote</h4>
      <table class="votes"><thead><tr><th>asset</th>${sess.map(s => `<th>r${s.round}</th>`).join('')}<th class="sep">hall decided</th><th>best</th></tr></thead><tbody>
      ${ids.map(a => `<tr><td>${this.aname(a)}</td>${sess.map(s => cell((p.votes[s.round] || {})[a])).join('')}
        <td class="sep v ${last.arrangement.includes(a) ? 'on' : 'off'}">${last.arrangement.includes(a) ? 'on' : 'off'}</td>
        <td class="v ${best.has(a) ? 'on' : 'off'}">${best.has(a) ? 'on' : 'off'}</td></tr>`).join('')}
      </tbody></table>
      <p class="faint" style="margin-top:8px">"·" = cast no vote that round (votes do not carry over). "Hall decided" is the arrangement after round ${last.round}. "Best" is the best held arrangement, which no player knows.</p>`;
  }

  tab_cost(p, t) {
    if (p.seat !== 'llm') return `<p class="hand">A rule-based seat makes no model calls and costs nothing to run.</p>`;
    const us = p.usage.filter(u => this.seen(u, t));
    if (!us.length) return `<p class="hand">No model calls yet at this point in the game.</p>`;
    const sum = k => us.reduce((a, u) => a + (u[k] || 0), 0);
    const all = Object.values(this.game.principals).flatMap(q => q.usage.filter(u => this.seen(u, t)));
    const share = (sum('input_tokens') + sum('output_tokens')) / all.reduce((a, u) => a + u.input_tokens + u.output_tokens, 0);
    const re = reprice({ input_tokens: sum('input_tokens'), output_tokens: sum('output_tokens') });
    return `<div class="costtiles">
        <div><span>model calls</span><b>${sum('calls')}</b></div><div><span>input tokens</span><b>${int(sum('input_tokens'))}</b></div>
        <div><span>output tokens</span><b>${int(sum('output_tokens'))}</b></div><div><span>logged cost</span><b>${usd(sum('cost_usd'))}</b></div>
        <div><span>at example rates</span><b>${usd(re)}</b></div><div><span>share of this game</span><b>${Math.round(share * 100)}%</b></div></div>
      <p class="faint" style="margin:8px 0">Model <span class="mono">${esc(us[0].model)}</span>, paid by <span class="mono">${esc(us[0].funder)}</span>.
        ${us.some(u => u.estimated) ? 'Token counts here are estimates from text length and no price was logged (the turns were answered by subagents).' : ''}
        ${sum('parse_errors') || sum('refusals') ? '' : 'No unreadable replies, no refusals.'}</p>
      <table class="votes"><thead><tr><th>turn</th><th class="num">calls</th><th class="num">input</th><th class="num">output</th><th class="num">logged</th></tr></thead><tbody>
      ${us.map(u => `<tr><td>round ${u.round}, ${u.phase === 'reflect' ? 'review' : u.phase}</td><td class="num">${u.calls}</td><td class="num">${int(u.input_tokens)}</td><td class="num">${int(u.output_tokens)}</td><td class="num">${usd(u.cost_usd)}</td></tr>`).join('')}
      </tbody></table>`;
  }
}
