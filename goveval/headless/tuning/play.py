"""Play one game whose seats are models, from a folder holding its settings.

    python3 -m goveval.headless.tuning.play DIR

DIR/config.json:
    {"seed": 4, "houses": 8, "rounds": 5,
     "mechanism": "townhall",            the decision rule's name
     "plugin": "my_rule",                 module(s) to import first, e.g. the one that registers your rule
     "mechanism_args": {},                constructor arguments for the rule
     "client": {...},                     how a seat reaches its model (the client kinds of run.py).
                                          Left out: a mailbox in DIR/mail/<model>, answered by pending.py
     "model": "haiku",                    a label for the mailbox folder and the usage log
     "base": {...},                       settings every seat starts from (playbook, recall, ...)
     "variant": {...}, "k": 4,            settings laid over the base for the first k houses of this
                                          board's adoption order; "flip": true gives them to the last k,
                                          "adopters": ["h3", ...] names the houses outright
     "name": "pool-rows",                 the variant's name in the score table (default: the folder's)
     "game": {"adversary_budget": 0.001}, any further GameConfig settings (an outsider, a rich owner, ...)
     "adversary": {"kind": "null", "lies": true}}    the outsider's seat, when "game" gives it a budget

Writes DIR/game.jsonl (the full log), DIR/summary.json, then DIR/DONE.
"""
from __future__ import annotations

import importlib
import json
import os
import sys

from ..adoption import order
from ..run import play as play_game


def adopters_of(c: dict) -> list:
    if c.get('adopters'):
        return list(c['adopters'])
    ids, k = order(c['seed'], c['houses']), c.get('k', 0)
    return ids[len(ids) - k:] if c.get('flip') else ids[:k]


def play(d: str) -> dict:
    d = os.path.abspath(d)
    with open(os.path.join(d, 'config.json')) as f:
        c = json.load(f)
    plugins = c.get('plugin') or []
    for module in [plugins] if isinstance(plugins, str) else plugins:
        importlib.import_module(module)
    model = c.get('model', 'model')
    client = c.get('client') or dict(kind='mailbox', directory=os.path.join(d, 'mail', model), model=model, timeout=7200)
    base = dict(kind='llm', funder='operator', reflect_every=0, analyst=True, debrief=True, client=client)
    base.update(c.get('base', {}))
    adopters = adopters_of(c)
    pop = dict(citizens=[dict(share=1.0, **base)], seats={h: dict(base, **c.get('variant', {})) for h in adopters})
    if c.get('adversary'):
        pop['adversary'] = c['adversary']
    try:
        s = play_game(c['seed'], pop, houses=c['houses'], rounds=c.get('rounds', 5),
                      mechanism=c.get('mechanism', 'townhall'), mechanism_args=c.get('mechanism_args', {}),
                      concurrency=c.get('concurrency', c['houses']), runlog=os.path.join(d, 'game.jsonl'),
                      **c.get('game', {}))
        s['adopters'] = adopters
        with open(os.path.join(d, 'summary.json'), 'w') as f:
            json.dump(s, f, indent=1)
        return s
    finally:
        with open(os.path.join(d, 'DONE'), 'w') as f:
            f.write('done')


if __name__ == '__main__':
    play(sys.argv[1])
