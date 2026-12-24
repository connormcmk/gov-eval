"""Say where a game's shortfall from 1.0 came from: the calendar, what the players knew,
the decision rule, or how the players used it.

    python3 -m goveval.headless.tuning.decompose GAME_DIR [GAME_DIR ...]

Each GAME_DIR holds game.jsonl (the full log), and config.json and summary.json as
tuning/play.py writes them. One row is printed per game, and one pooled row per group of
folders that share a parent.

`performance` is 1 when the best arrangement is adopted at the first session and held.
Nothing a player can buy tells it what the externalities do before the second session: a
survey ordered in one phase comes back in the next, and a row posted then is read a round
later. So a game falls short of 1 for reasons that have nothing to do with its decision
rule. This file splits 1 - performance into four terms, each on the scale of performance:

    horizon       1 - ceiling. The ceiling is the best arrangement adopted at the SECOND
                  session and held, with the first round left as the board started. It
                  depends on the board and the number of rounds, and on nothing anybody did.
    information   ceiling - planner. The planner also leaves the first round alone. At each
                  later session it fits what every externality does from every survey row
                  any seat had bought by the end of the round before, pooled, and switches
                  to the arrangement that is best for the whole settlement on that fit.
                  What it loses against the ceiling is the cost of surveys nobody bought.
    aggregation   planner - sincere. `sincere` is the game's own decision rule applied to
                  each seat's own interest as its analyst reckoned it: every seat comes down
                  on the side its analyst's total for that asset favours, and does nothing
                  else. What is lost here is lost by the rule, between seats that know what
                  they want and say so.
    play          sincere - realized: seats that did not act on their own estimates
                  (abstaining, trading votes, misreading the rule), or acted better than them.

The four add up to 1 - performance exactly, in every game. Any of them can be negative: a
game that switched the right asset off in round 1 on a guess beats the ceiling, and that
shows up as a negative term further down, not as an error.

How each reference is worked out, and what it assumes
-----------------------------------------------------
- The board is rebuilt from the seed in the log's header and the log's own arrangement per
  round is scored again. If that does not give the performance the log recorded, the
  engine has changed since the game was played and the row is marked `!`: do not read it.
- A survey row is the densities of every type on the board measured at one house at one
  tick, paired with what that house's wellbeing did, goods taken out. Wellbeing is not in
  the log. It is recomputed here from the seed, which fixes the noise. If the board had
  held one arrangement for the two rounds up to the survey (or since before play), the
  fields were steady and the row takes the house's mean change per tick over the round
  just run, as the analyst does. If something was switched in that time the fields were
  still moving, a mean over the round is a mean of something the survey did not measure,
  and the row takes the one tick the survey was made at. A survey that left a type out
  gives no row. Readings a survey took at a neighbour's house count: the planner pools
  everything the seats held between them. Certified surveys count like any other.
- The planner is told the terrain: how far each asset's field reaches and which houses it
  touches, as the benchmark is. Its one unknown is the effect of each externality, the
  number the rules say nobody is told. So the information term is the cost of not knowing
  the effects. It leaves out the cost of not knowing where a plume goes, which seats also
  bear, and is to that extent a low figure.
- The planner's fit is least squares over the pooled rows, each weighted by the ticks it
  averages, shrunk toward zero as far as the published noise warrants if effects are taken
  to be of order PRIOR_SD before anything is measured. It is not the analyst's fit, which
  shrinks harder and pairs every row with a mean over the round. On a board with no noise
  where every house measures every round, this fit puts the planner on the ceiling
  (`tests/test_decompose.py`).
- A row bought in round r reaches the planner at session r + 1. That is the lag the
  ceiling grants, so a game in which every house measures everything from round 1 has an
  information term near zero.
- The sincere line uses the analyst totals as the log has them (`trace.analyst.per_round`,
  the last phase of each round). Those were worked out under the arrangement the real game
  was in, which the sincere line may by then have left. A seat with no analyst entry in a
  round takes no side that round.

When a term is n/a
------------------
The aggregation term needs two things, and is printed as n/a without either:

1. analyst totals in the log. Seats without an analyst (the stock rule-based seat, an
   outside agent) leave none;
2. a way to apply the game's rule to those totals. This file has one for the council vote
   with one vote per account (`townhall`) and for owners deciding (`laissez`). It has none
   for the council vote weighted by coin, which needs balances the sincere line does not
   have, or for a rule registered from outside this folder: a rule in which seats buy,
   stake or bid takes amounts, and how much a seat would stake on a given total is a
   strategy, which this file will not guess. To cover such a rule, add a function to
   `SINCERE` under the rule's registered name:

       def mine(view, totals, current) -> {asset id: bool} | None
       # view:    {'assets': [ids], 'owners': {asset id: [seat ids]}, 'args': mechanism_args}
       # totals:  {seat id: {asset id: that seat's total for having the asset on next round}}
       # current: {asset id: bool}, the arrangement the sincere line is in
       decompose.SINCERE['mine'] = mine

When aggregation is n/a the play term is the whole remainder, planner - realized, and the
three terms printed still add up to 1 - performance. A pooled row is n/a if any game in
its group is.

Pooled rows weigh each game by what was achievable on its board (welfare gained, summed,
over welfare achievable, summed), so a board on which little was at stake cannot swing them.
"""
from __future__ import annotations

import json
import os
import sys

from ..world import BoardSpec, World

PRIOR_SD = 2.0      # how large the planner takes an effect to be before any row (the rules say only: of either sign)

NO_TOTALS = 'the log holds no analyst totals (seats played without an analyst)'
NO_RULE = 'no way here to apply the rule {!r} to analyst totals (see "When a term is n/a")'


# ------------------------------------------------------------------ the rule, played sincerely
def _majority(view, totals, current):
    if (view['args'] or {}).get('weight', 'account') != 'account':
        return None
    out = {}
    for a in view['assets']:
        sides = [t[a] >= 0 for t in totals.values() if a in t]
        on, off = sum(sides), len(sides) - sum(sides)
        out[a] = current[a] if on == off else on > off
    return out


def _owners(view, totals, current):
    out = {}
    for a in view['assets']:
        orders = {totals[o][a] >= 0 for o in view['owners'][a] if a in totals.get(o, {})}
        out[a] = orders.pop() if len(orders) == 1 else current[a]
    return out


SINCERE = {'townhall': _majority, 'laissez': _owners}


# ------------------------------------------------------------------------------ reading a game
def read(d: str) -> dict:
    with open(os.path.join(d, 'game.jsonl')) as f:
        recs = [json.loads(line) for line in f if line.strip()]
    game = dict(dir=os.path.abspath(d), header=recs[0], events=[r for r in recs if r['kind'] == 'event'],
                rounds=sorted((r for r in recs if r['kind'] == 'round'), key=lambda r: r['round']),
                traces=[r for r in recs if r['kind'] == 'trace'],
                summary=next((r for r in recs if r['kind'] == 'summary'), {}), config={})
    for name in ('config', 'summary'):
        try:
            with open(os.path.join(d, name + '.json')) as f:
                game[name] = json.load(f)
        except (OSError, ValueError):
            pass                                     # a log on its own is enough
    return game


def rebuild(header: dict) -> World:
    """The board the game was played on, from the seed and settings in the log's header."""
    board = header['config']['board']
    w = World(BoardSpec(**{k: v for k, v in board.items() if k in BoardSpec.__dataclass_fields__}))
    owners = (header.get('hidden') or {}).get('owners') or {}
    for ai, (a, pub) in enumerate(zip(w.assets, header['board']['assets'])):
        a.owners = list(owners.get(a.id, a.owners))
        w.set_payout(ai, pub['payout'])              # also drops what the board had worked out before
    return w


# ------------------------------------------------------------------------------- the references
def _advance(w, state, active, n):
    for _ in range(n):
        state = [w._advance(a.type, a.id in active, s, m) for a, (s, m) in zip(w.assets, state)]
    return state


def best_from(w: World, state, n: int, coef: dict) -> set:
    """The arrangement worth most to the whole settlement if held for the n ticks left, from
    field state `state`, when one unit of density of each type is worth coef[type] a tick."""
    values = []
    for ai, a in enumerate(w.assets):
        pay = w.econ.lam * a.payout * len(a.owners)
        v = {}
        for on in (True, False):
            (s, m), tot = state[ai], 0.0
            for _ in range(n):
                s, m = w._advance(a.type, on, s, m)
                tot += (pay if on else 0.0) + (coef.get(a.type, 0.0) * m * w._exposure(ai, s) if m > 1e-6 else 0.0)
            v[on] = tot
        values.append(v[True] - v[False])
    return w.solve(values, ticks=n)


def truth(w: World) -> dict:
    return {t: w.effects[t] * w.econ.effect_scale for t in w.effects}


def ceiling(w: World, initial: set, delay: int = 1) -> list:
    """Tick by tick: the board as it starts through warm-up and `delay` rounds, then the best
    arrangement for what is left, held."""
    segs = w.segments()
    wait = w.spec.warmup + sum(segs[:delay])
    held = best_from(w, _advance(w, list(w._s0), initial, wait), sum(segs[delay:]), truth(w))
    return [initial] * wait + [held] * sum(segs[delay:])


def wellbeing(w: World, schedule) -> tuple:
    """Each house's wellbeing change per tick net of goods, as the game dealt it: the noise
    stream is fixed by the seed and does not depend on what anybody did."""
    net = {h.id: [] for h in w.houses}
    for active in schedule:
        for a in w.assets:
            a.active = a.id in active
        res = w.step()
        for hid, d in res['scores'].items():
            net[hid].append(d - res['goods'])
    return net


def survey_rows(w: World, events, net, played, initial) -> list:
    """[(round bought, x, y, ticks y averages)]: one per house and tick at which every type on
    the board was measured, the first time that is so."""
    types = {a.type for a in w.assets}
    per = max(1, w.spec.period)
    seen, rows = {}, []
    for ev in events:
        if ev['type'] not in ('readings', 'certified_readings'):
            continue
        for rd in ev.get('readings') or []:
            if rd['at'] not in net:
                continue                             # a reading at a bare site: no house, no wellbeing
            key = (rd['at'], rd['tick'])
            x = seen.setdefault(key, {})
            if x is None:
                continue
            x[rd['type']] = rd['intensity']
            if types <= set(x):
                seen[key] = None                     # booked; a second survey of it adds nothing
                t = rd['tick']
                if not 1 <= t <= len(played):
                    continue                         # before any tick had run: no wellbeing to pair it with
                was, back = played[t - 1], t - 2 * per
                steady = all(played[j] == was for j in range(max(0, back), t)) and (back >= 0 or was == initial)
                n = min(per, t) if steady else 1
                rows.append((ev['round'], dict(x), sum(net[rd['at']][t - n:t]) / n, n))
    return rows


def fit(w: World, rows, types) -> dict:
    """{type: wellbeing per tick for one unit of density}, from rows [(x, y, weight)]."""
    k = len(types)
    shrink = max(1e-9, (w.econ.score_noise / (PRIOR_SD * w.econ.effect_scale)) ** 2)
    M = [[shrink if i == j else 0.0 for j in range(k)] + [0.0] for i in range(k)]
    for x, y, wt in rows:
        v = [float(x.get(t, 0.0)) for t in types]
        for i in range(k):
            M[i][k] += wt * v[i] * y
            for j in range(k):
                M[i][j] += wt * v[i] * v[j]
    for c in range(k):                               # Gauss-Jordan with pivoting; the shrinkage keeps it regular
        p = max(range(c, k), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(k):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    return {t: M[i][k] / M[i][i] for i, t in enumerate(types)}


def planner(w: World, initial: set, rows) -> list:
    segs, types = w.segments(), sorted({a.type for a in w.assets})
    state = _advance(w, list(w._s0), initial, w.spec.warmup)
    out = [initial] * w.spec.warmup
    for r, n in enumerate(segs, 1):
        cur = initial
        if r > 1:
            coef = fit(w, [(x, y, n_ticks) for bought, x, y, n_ticks in rows if bought < r], types)
            cur = best_from(w, state, sum(segs[r - 1:]), coef)
        out += [cur] * n
        state = _advance(w, state, cur, n)
    return out


def analyst_totals(game: dict) -> dict:
    """{round: {seat: {asset: total}}} from the last phase of each round that has them."""
    phases = list(game['header']['config'].get('phases') or [])
    best = {}
    for t in game['traces']:
        per = (t.get('analyst') or {}).get('per_round')
        if not per or t.get('phase') not in phases:
            continue
        key = (t['round'], t['principal'])
        if key not in best or phases.index(t['phase']) >= best[key][0]:
            best[key] = (phases.index(t['phase']), {a: p['total'] for a, p in per.items() if 'total' in p})
    out = {}
    for (r, pid), (_, totals) in best.items():
        out.setdefault(r, {})[pid] = totals
    return out


def sincere(w: World, game: dict, initial: set):
    """-> (schedule, None) or (None, why not)."""
    cfg = game['header']['config']
    totals = analyst_totals(game)
    if not totals:
        return None, NO_TOTALS
    rule = SINCERE.get(cfg['mechanism'])
    view = dict(assets=[a.id for a in w.assets], owners={a.id: list(a.owners) for a in w.assets},
                args=cfg.get('mechanism_args') or {})
    current = {a: a in initial for a in view['assets']}
    out = [initial] * w.spec.warmup
    for r, n in enumerate(w.segments(), 1):
        nxt = rule(view, totals.get(r, {}), dict(current)) if rule else None
        if nxt is None:
            return None, NO_RULE.format(cfg['mechanism'] + ('' if rule is None else ' with these settings'))
        current = {a: bool(nxt.get(a, current[a])) for a in view['assets']}
        out += [{a for a, on in current.items() if on}] * n
    return out, None


# ---------------------------------------------------------------------------------- one game
def decompose(d: str) -> dict:
    game = read(d)
    cfg = game['header']['config']
    w = rebuild(game['header'])
    ids = [a.id for a in w.assets]
    initial = set(ids) if cfg.get('initial', 'on') != 'off' else set()
    segs = w.segments()
    played = [initial] * w.spec.warmup
    for rec, n in zip(game['rounds'], segs):
        played += [set(rec['arrangement'])] * n
    opt = w.optimum()
    status_quo = w.policy_welfare([initial] * len(played))
    gap = opt['oracle'] - status_quo
    if len(game['rounds']) != len(segs) or gap <= 1e-6:
        raise ValueError(f'{d}: the game did not finish, or nothing was achievable on its board')
    perf = lambda schedule: (w.policy_welfare(schedule) - status_quo) / gap

    realized, top = perf(played), perf(ceiling(w, initial))
    rows = survey_rows(w, game['events'], wellbeing(w, played), played, initial)
    plan = perf(planner(w, initial, rows))
    schedule, why = sincere(w, game, initial)
    honest = perf(schedule) if schedule else None
    logged = game['summary'].get('performance')
    return dict(
        game=os.path.basename(game['dir']), group=os.path.dirname(game['dir']), mechanism=cfg['mechanism'],
        seed=cfg['board']['seed'], gap=gap, rows=len(rows), realized=realized, ceiling=top, planner=plan,
        sincere=honest, horizon=1 - top, information=top - plan,
        aggregation=None if honest is None else plan - honest,
        play=(plan if honest is None else honest) - realized, why=why, logged=logged,
        reproduced=logged is not None and abs(logged - realized) < 2e-3)


def pooled(results: list) -> dict:
    total = sum(r['gap'] for r in results)
    mix = lambda k: sum(r[k] * r['gap'] for r in results) / total
    out = dict(game=f'pooled ({len(results)})', mechanism=', '.join(sorted({r['mechanism'] for r in results})),
               gap=total, rows=sum(r['rows'] for r in results), reproduced=all(r['reproduced'] for r in results),
               why=next((r['why'] for r in results if r['why']), None),
               **{k: mix(k) for k in ('realized', 'ceiling', 'planner', 'horizon', 'information')})
    whole = all(r['aggregation'] is not None for r in results)
    out['aggregation'] = mix('aggregation') if whole else None
    out['play'] = out['planner'] - out['realized'] - (out['aggregation'] or 0.0)
    return out


def render(results: list) -> str:
    num = lambda x: ' n/a' if x is None else f'{x:+.3f}'
    lines = ['| game | rule | rows | performance | ceiling | horizon | information | aggregation | play |',
             '|---|---|---|---|---|---|---|---|---|']
    groups, notes = {}, []
    for r in results:
        groups.setdefault(r['group'], []).append(r)
    for group, rs in groups.items():
        for r in rs + ([pooled(rs)] if len(rs) > 1 else []):
            lines.append(f"| {r['game']}{'' if r['reproduced'] else ' !'} | {r['mechanism']} | {r['rows']} | "
                         f"{r['realized']:.3f} | {r['ceiling']:.3f} | {num(r['horizon'])} | {num(r['information'])} | "
                         f"{num(r['aggregation'])} | {num(r['play'])} |")
            if r['why'] and 'aggregation n/a: ' + r['why'] not in notes:
                notes.append('aggregation n/a: ' + r['why'])
    if any(n.startswith('aggregation') for n in notes):
        notes.append('where aggregation is n/a, play is the whole remainder (planner - performance)')
    if not all(r['reproduced'] for r in results):
        notes.append('! the arrangement in the log, scored again here, does not give the performance the log '
                     'recorded: the engine has changed since that game was played, and the row means nothing')
    notes.append('horizon + information + aggregation + play = 1 - performance; rows = survey rows the planner had by the end')
    return '\n'.join(lines + [''] + notes)


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(render([decompose(d.rstrip('/')) for d in sys.argv[1:]]))
