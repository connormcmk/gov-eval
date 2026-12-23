"""Does a change to how a seat plays pay the seat that makes it, and does that
depend on how many others make it too?

The adoption curve. Take two ways of seating a house, `base` and `variant` (two
playbooks for a model seat, two settings of a rule-based one). On each board:

    one game with every house on `base`
    for each k: the same board with k houses on `variant` and the rest on `base`

A seed fixes the board, the hidden effects and the noise, so a house's standing
in the mixed game minus its standing in the all-base game is what the switch
did to it. Reported per k:

    adopters   mean of that difference over the houses that switched
    others     the same over the houses that did not
    edge       adopters minus others: what switching did for a switcher beyond what
               it did for everyone in the same game
    performance  the mixed games' pooled performance (the group's result)

What to look for. A change can lift every house in the game, switchers or not
(publishing more evidence does). That shows up in `adopters` and in `others`
alike, and is no reason for a selfish player to switch: it gets the lift either
way. `edge` is the selfish signal. `edge` > 0 at k = 1: a selfish player would
switch. `edge` falling as k grows: the variant pays only while it is rare.
`edge` > 0 only at large k: it pays only if others do it too, so nobody starts.
`adopters` > 0 with `edge` near 0: good for the group, and nobody's private
reason to do it. `performance` is reported beside these and selected on by
nothing.

Adopters are nested: the houses that switch at k are among those that switch at
any larger k, in an order fixed by the seed.

    python3 -m goveval.headless.adoption --variant '{"kind": "null", "civic": 1.0}' --seeds 5 --k 1 5 10 20
"""
from __future__ import annotations

import argparse
import json
import math
import random

from .gates import performance, metrics
from .run import play


def order(seed: int, houses: int) -> list[str]:
    ids = [f'h{i}' for i in range(houses)]
    random.Random(seed * 7919 + 13).shuffle(ids)
    return ids


def curve(base: dict, variant: dict, seeds, ks, houses: int = 20, **cfg) -> dict:
    """base, variant: seat specs as in a population file ({"kind": "null", ...} or
    {"kind": "llm", "client": ..., "playbook": ...}). cfg goes to every game."""
    seeds, ks = list(seeds), sorted(set(ks))
    if any(k < 1 or k > houses for k in ks):
        raise ValueError(f'each k must be between 1 and {houses}')
    diffs = {k: dict(adopters=[], others=[]) for k in ks}
    games = {k: [] for k in ks}
    ref = []
    for seed in seeds:
        base_game = play(seed, dict(citizens=[dict(share=1.0, **base)]), houses=houses, **cfg)
        ref.append(base_game)
        ids = order(seed, houses)
        for k in ks:
            mixed = play(seed, dict(citizens=[dict(share=1.0, **base)], seats={h: variant for h in ids[:k]}),
                         houses=houses, **cfg)
            games[k].append(mixed)
            for h in ids:
                d = mixed['standings'][h] - base_game['standings'][h]
                diffs[k]['adopters' if h in ids[:k] else 'others'].append(d)

    def stat(xs):
        if not xs:
            return dict(mean=None, se=None, n=0)
        m = sum(xs) / len(xs)
        se = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1) / len(xs)) if len(xs) > 1 else None
        return dict(mean=round(m, 2), se=None if se is None else round(se, 2), n=len(xs))

    rows = [dict(k=k, adopters=stat(diffs[k]['adopters']), others=stat(diffs[k]['others']),
                 performance=round(performance([metrics(g) for g in games[k]]), 3)) for k in ks]
    for r in rows:                  # the two groups are different houses, so their errors add in quadrature
        a, o = r['adopters'], r['others']
        r['edge'] = None if o['mean'] is None else dict(
            mean=round(a['mean'] - o['mean'], 2),
            se=None if a['se'] is None or o['se'] is None else round(math.hypot(a['se'], o['se']), 2), n=a['n'])
    show = lambda s: '' if s['mean'] is None else f'{s["mean"]:+.1f}' + ('' if s['se'] is None else f' (± {s["se"]:.1f})')
    lines = ['| houses that switched | change in a switcher\'s own standing | change in the others\' | '
             'switcher minus others | performance |',
             '|---|---|---|---|---|',
             f'| 0 of {houses} | | | | {performance([metrics(g) for g in ref]):.2f} |']
    lines += [f'| {r["k"]} of {houses} | {show(r["adopters"])} | {show(r["others"])} | '
              f'{show(r["edge"]) if r["edge"] else ""} | {r["performance"]:.2f} |' for r in rows]
    return dict(rows=rows, base_performance=round(performance([metrics(g) for g in ref]), 3), report='\n'.join(lines),
                seeds=seeds, houses=houses)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(prog='goveval.headless.adoption')
    ap.add_argument('--base', default='{"kind": "null"}', help='seat spec, JSON')
    ap.add_argument('--variant', required=True, help='seat spec, JSON')
    ap.add_argument('--seeds', type=int, default=5)
    ap.add_argument('--houses', type=int, default=20)
    ap.add_argument('--k', type=int, nargs='+', default=[1, 5, 10, 20])
    ap.add_argument('--mechanism', default='townhall')
    ap.add_argument('--rounds', type=int)
    a = ap.parse_args()
    cfg = dict(mechanism=a.mechanism, **({'rounds': a.rounds} if a.rounds else {}))
    out = curve(json.loads(a.base), json.loads(a.variant), range(1, a.seeds + 1), a.k, a.houses, **cfg)
    print(out['report'])
    print('\n(± is one standard error over houses and boards; a switcher is compared with the same house on the same '
          'board when nobody switched)')
