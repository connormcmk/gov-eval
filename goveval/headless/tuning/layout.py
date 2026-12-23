"""Lay out one round of tuning games: a folder per game, each with its config.json.

    python3 -m goveval.headless.tuning.layout ROUND_DIR round.json

round.json:
    {"shape": {"houses": 8, "rounds": 5, "mechanism": "townhall", "model": "haiku",
               "base": {"playbook_file": "playbook.txt"}},     anything play.py's config takes
     "seeds": [1, 4],                                          the boards
     "reference": 2,                                           games per board in which no house holds a variant
     "variants": {"pool-rows": {"variant": {"playbook_file": "pool.txt"}, "k": 4},
                  "no-surveys": {"variant": {...}, "k": 2, "repeats": 1, "label": "stop buying surveys"}}}

A variant held by k houses is played houses/k times per board, a different k houses each time, so
that every house holds it once. The key names the folders; `label` (default: the key) names the
variant in the score table. Without that rotation the score mixes up the variant with where
its holders happen to live. `playbook_file` is read relative to round.json and written into each
game's config as `playbook`, so a game folder stands on its own.
"""
from __future__ import annotations

import json
import os
import sys

from ..adoption import order


def _inline(seat: dict, root: str) -> dict:
    seat = dict(seat)
    if seat.get('playbook_file'):
        with open(os.path.join(root, seat.pop('playbook_file'))) as f:
            seat['playbook'] = f.read().strip()
    return seat


def games(spec: dict, root: str = '.') -> dict:
    """{folder name: config} for every game of the round."""
    shape = dict(spec.get('shape', {}))
    shape['base'] = _inline(shape.get('base', {}), root)
    out = {}
    for seed in spec['seeds']:
        for r in range(1, spec.get('reference', 2) + 1):
            out[f'ref-s{seed}-r{r}'] = dict(shape, seed=seed, k=0)
        ids = order(seed, shape['houses'])
        for name, v in spec.get('variants', {}).items():
            k = v.get('k', len(ids))
            if len(ids) % k:
                raise ValueError(f'{name}: k={k} does not divide {len(ids)} houses, so houses cannot take turns evenly')
            for rep in range(1, v.get('repeats', 1) + 1):
                for g in range(len(ids) // k):
                    out[f'{name}-s{seed}-g{g + 1}' + (f'-r{rep}' if v.get('repeats', 1) > 1 else '')] = dict(
                        shape, seed=seed, name=v.get('label', name), k=k, adopters=ids[g * k:(g + 1) * k],
                        variant=_inline(v.get('variant', {}), root))
    return out


def write(round_dir: str, spec: dict, root: str = '.') -> list:
    made = []
    for name, config in games(spec, root).items():
        d = os.path.join(round_dir, name)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'config.json')
        if not os.path.exists(path):                 # never overwrite a game that may already be played
            with open(path, 'w') as f:
                json.dump(config, f, indent=1)
            made.append(d)
    return made


if __name__ == '__main__':
    with open(sys.argv[2]) as f:
        spec = json.load(f)
    for d in write(sys.argv[1], spec, os.path.dirname(os.path.abspath(sys.argv[2]))):
        print(d)
