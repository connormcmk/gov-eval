"""Validity checks and the population ladder, runnable on any population.

Seeds are paired: a seed fixes the board, the hidden effects and the noise
stream, so two conditions on the same seed differ only in what was changed.
The run is the unit of analysis.

No adversary here. A majority vote among self-interested players fails without
one, and how much concentrated money a mechanism withstands is a question for
mechanisms that converge (see GameConfig.rich_owner).
"""
from __future__ import annotations

import math

from .game import GameConfig
from .run import play, default_assets
from .world import World, BoardSpec


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else float('nan')


def sd(xs):
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return float('nan')
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def paired_diff(a, b):
    """mean and standard error of b - a over paired runs"""
    d = [y - x for x, y in zip(a, b) if x is not None and y is not None]
    return mean(d), (sd(d) / math.sqrt(len(d)) if len(d) > 1 else float('nan'))


def performance(rows, gap='gap') -> float:
    """Pooled over runs: welfare gained over leaving everything on, as a share
    of what adopting the best arrangement at the first session and holding it
    gains (gap='gap_plan': of what the best switching plan gains). Pooling
    keeps one run with a tiny gap from dominating."""
    if any(r.get(gap) is None for r in rows):
        return float('nan')
    total = sum(r[gap] for r in rows)
    return sum(r['gain'] for r in rows) / total if total > 1e-9 else float('nan')


def metrics(s: dict) -> dict:
    return dict(performance=s['performance'], distance=s['final_hamming'] / s['assets'], off_final=s['off_final'],
                should_be_off=s['assets'] - len(s['a_star']), converge=s['rounds_to_converge'],
                gain=s['realized'] - s['status_quo'], gap=s['oracle'] - s['status_quo'],
                gap_plan=s['best_plan'] - s['status_quo'] if 'best_plan' in s else None)


def run_gates(seeds, houses=20, pop=None, **cfg) -> dict:
    seeds, lines, out = list(seeds), [], {}
    d = GameConfig()
    warm, tpr, rounds = (cfg.get('warmup_ticks', d.warmup_ticks), cfg.get('ticks_per_round', d.ticks_per_round),
                         cfg.get('rounds', d.rounds))

    # 1. reference lines: the same seeds under the majority vote and under owners deciding
    ref = {mech: [metrics(play(s, pop, houses=houses, mechanism=mech, **cfg)) for s in seeds]
           for mech in ('townhall', 'laissez')}
    out['reference'] = ref
    lines += ['## Reference', '', '| rule | performance | same, against the best switching plan | assets in the wrong state at end '
              '| assets off at end (should be) |', '|---|---|---|---|---|']
    for mech, rows in ref.items():
        lines.append(f'| {mech} | {performance(rows):.3f} | {performance(rows, "gap_plan"):.3f} | {mean([r["distance"] for r in rows]):.3f} '
                     f'| {mean([r["off_final"] for r in rows]):.2f} ({mean([r["should_be_off"] for r in rows]):.2f}) |')

    # 2. directional: externalities cost more -> more assets get shut (goods held fixed)
    base, harsh = [], []
    for s in seeds:
        n_assets = default_assets(houses)
        gk = World(BoardSpec(n_houses=houses, n_assets=n_assets, seed=s, ticks=warm + rounds * tpr, warmup=warm,
                             period=tpr, presat=cfg.get('presaturate_ticks', d.presaturate_ticks))).econ.goods_k
        base.append(metrics(play(s, pop, houses=houses, board=dict(goods_k=gk), **cfg)))
        harsh.append(metrics(play(s, pop, houses=houses, board=dict(goods_k=gk, econ=dict(effect_scale=5.2)), **cfg)))
    diff, se = paired_diff([r['off_final'] for r in base], [r['off_final'] for r in harsh])
    ok = diff > 2 * se if se == se else diff > 0
    verdict = 'PASS' if ok else ('WEAK (right sign, under 2 se)' if diff > 0 else 'FAIL')
    out['directional_externality'] = dict(base=base, harsh=harsh, diff=diff, se=se, passed=ok)
    lines += ['', '## Directional check: double the externality cost', '',
              f'assets off at end: {mean([r["off_final"] for r in base]):.2f} -> {mean([r["off_final"] for r in harsh]):.2f} '
              f'(paired diff {diff:+.2f} ± {se:.2f} se). Expected: more off. **{verdict}**']
    out['report'] = '\n'.join(lines)
    return out


def run_ladder(sizes, seeds, pop=None, **cfg) -> dict:
    """Population ladder: majority vote vs owners deciding at each size on paired
    seeds, then the rule for the smallest adequate N: each metric moves less
    than one seed-sd going to 2N, and the ordering of the two rules is the same
    at N and 2N."""
    seeds, table = list(seeds), {}
    for n in sizes:
        table[n] = {mech: [metrics(play(s, pop, houses=n, mechanism=mech, **cfg)) for s in seeds]
                    for mech in ('townhall', 'laissez')}
    lines = ['| houses | majority vote: performance (against best switching plan) | owners decide: performance (against best switching plan) '
             '| vote: assets in wrong state | vote: runs that settled on A* |', '|---|---|---|---|---|']
    for n in sizes:
        th, lz = table[n]['townhall'], table[n]['laissez']
        conv = [r['converge'] for r in th]
        lines.append(f'| {n} | {performance(th):.3f} ({performance(th, "gap_plan"):.3f}) | {performance(lz):.3f} ({performance(lz, "gap_plan"):.3f}) '
                     f'| {mean([r["distance"] for r in th]):.3f} '
                     f'| {sum(c is not None for c in conv)}/{len(conv)} |')
    chosen = None
    for n in sizes:
        if 2 * n not in table:
            continue
        stable = all(abs(mean([r[k] for r in table[n]['townhall']]) - mean([r[k] for r in table[2 * n]['townhall']]))
                     < sd([r[k] for r in table[n]['townhall']]) for k in ('performance', 'distance'))
        order = lambda k: performance(table[k]['townhall']) > performance(table[k]['laissez'])
        if stable and order(n) == order(2 * n):
            chosen = n
            break
    lines.append(f'\nSmallest N passing the stability rule: **{chosen}**' if chosen else
                 '\nNo N in this ladder passes the stability rule (metric still moving, or ordering flips).')
    return dict(table={str(k): v for k, v in table.items()}, chosen=chosen, report='\n'.join(lines))
