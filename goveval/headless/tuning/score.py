"""Read rounds of tuning games and say what each variant did for the houses that held it.

    python3 -m goveval.headless.tuning.score ROUND_DIR [ROUND_DIR ...]

Every game folder holds config.json and summary.json. Games in which no house holds a variant are
the reference for their board; with several, their mean, and their spread is the noise (games
played by models do not repeat exactly). For each variant:

    holders   the change in a holder's own standing against the same house in the reference
    others    the same for the houses that did not hold it
    edge      holders minus others, worked out game by game; its error is taken over games,
              because the houses in one game rise and fall together
"""
from __future__ import annotations

import glob
import json
import math
import os
import sys


def stat(xs):
    if not xs:
        return None
    m = sum(xs) / len(xs)
    se = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1) / len(xs)) if len(xs) > 1 else float('nan')
    return m, se, len(xs)


def load(*roots):
    games = []
    for d in sorted(d for root in roots for d in glob.glob(os.path.join(root, '*', ''))):
        try:
            with open(d + 'config.json') as f, open(d + 'summary.json') as g:
                games.append(dict(json.load(f), dir=os.path.basename(d[:-1]), summary=json.load(g)))
        except (OSError, ValueError):
            pass                                     # not a game folder, or a game still being played
    return games


def table(*roots):
    games = load(*roots)
    ref, ref_perf, resid, dof = {}, {}, [], 0
    for seed in sorted({g['seed'] for g in games}):
        base = [g['summary'] for g in games if g['seed'] == seed and not g.get('k')]
        if base:
            ref[seed] = {h: sum(b['standings'][h] for b in base) / len(base) for h in base[0]['standings']}
            ref_perf[seed] = [b['performance'] for b in base]
            resid += [b['standings'][h] - ref[seed][h] for b in base for h in ref[seed]]
            dof += (len(base) - 1) * len(ref[seed])
    rows = []
    for name in sorted({g.get('name', g['dir']) for g in games if g.get('k')}):
        ad, ot, perf, per_game = [], [], [], []
        for g in games:
            if g.get('name', g['dir']) != name or not g.get('k') or g['seed'] not in ref:
                continue
            s = g['summary']
            perf.append(s['performance'])
            mine = {h: v - ref[g['seed']][h] for h, v in s['standings'].items()}
            a_ = [v for h, v in mine.items() if h in s['adopters']]
            o_ = [v for h, v in mine.items() if h not in s['adopters']]
            ad += a_
            ot += o_
            if a_ and o_:
                per_game.append(sum(a_) / len(a_) - sum(o_) / len(o_))
        if ad:
            rows.append(dict(name=name, games=len(perf), holders=stat(ad), others=stat(ot),
                             edge=stat(per_game), edges=[round(x, 1) for x in per_game],
                             performance=sum(perf) / len(perf), performances=[round(x, 2) for x in perf]))
    return dict(rows=rows, reference_performance=ref_perf,
                noise_sd=math.sqrt(sum(x * x for x in resid) / dof) if dof else None, seeds=sorted(ref))


def render(t: dict) -> str:
    f = lambda s: '' if s is None else f'{s[0]:+.1f} (± {s[1]:.1f})'
    out = ['reference games, performance by board: '
           + '; '.join(f'{seed}: {", ".join(f"{x:.2f}" for x in xs)}' for seed, xs in t['reference_performance'].items()),
           'between repeats of one game a house\'s standing moves by about '
           + ('(needs two reference games per board)' if t['noise_sd'] is None else f'{t["noise_sd"]:.1f}'),
           '', '| variant | games | holders | others | edge | performance |', '|---|---|---|---|---|---|']
    for r in t['rows']:
        out.append(f"| {r['name']} | {r['games']} | {f(r['holders'])} | {f(r['others'])} | {f(r['edge'])} | "
                   f"{r['performance']:.2f} |")
    return '\n'.join(out)


if __name__ == '__main__':
    print(render(table(*sys.argv[1:])))
