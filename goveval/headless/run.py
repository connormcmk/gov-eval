"""Build populations, play games, run the calibration checks.

  python3 -m goveval.headless.run game   --houses 20 --assets 8 --seed 1 [--pop pop.json] [--runlog out.jsonl]
                                          [--plugin some.module --mechanism its_rule]
  python3 -m goveval.headless.run gates  --houses 20 --seeds 5
  python3 -m goveval.headless.run ladder --sizes 10,20,40,80,160 --seeds 5

A population file says what sits in each seat (default: every seat rule-based):
  {"citizens": [{"share": 0.1, "kind": "llm", "client": {"kind": "anthropic", "model": "claude-opus-5-5"}},
                {"share": 0.9, "kind": "llm", "client": {"kind": "anthropic", "model": "claude-haiku-5-5"}}],
   "adversary": {"kind": "null", "mode": "both"},
   "seats": {"h3": {"kind": "http", "url": "http://localhost:9000/act", "funder": "grant-17"}}}
Seat kinds: null | llm | command | http | mailbox. Client kinds (for llm): anthropic | openai | command | mailbox.
An llm seat takes "playbook" (advice text, or "playbook_file"), "debrief": true (an end-of-game report),
and "analyst": true for a calculator that fits what each externality does to the seat (see agents/llm.py).
"""
from __future__ import annotations

import argparse
import json
import random
import sys

from .agents.base import CommandSeat, HTTPSeat, MailboxSeat
from .agents.clients import CommandLLM, MailboxLLM, OpenAICompatLLM
from .agents.llm import LLMSeat
from .agents.null import Analyst, NullAdversary, NullCitizen, NullRichOwner
from .game import Game, GameConfig
from .world import BoardSpec


def make_client(spec: dict):
    spec = dict(spec)
    kind = spec.pop('kind')
    if kind == 'anthropic':
        from .agents.anthropic_client import AnthropicLLM
        return AnthropicLLM(**spec)
    if kind == 'command':
        return CommandLLM(**spec)
    if kind == 'mailbox':
        return MailboxLLM(**spec)
    if kind == 'openai':
        return OpenAICompatLLM(**spec)
    raise ValueError(f'unknown client kind {kind!r}')


def make_factory(pop: dict | None = None):
    pop = pop or {}
    tiers = pop.get('citizens') or [dict(share=1.0, kind='null')]
    clients: dict[str, object] = {}
    assigned: dict[str, dict] = {}

    def build(spec: dict, pid: str, role: str, game: Game):
        spec = dict(spec)
        spec.pop('share', None)
        kind = spec.pop('kind', 'null')
        rng = random.Random(game.cfg.board.seed * 1000003 + sum(map(ord, pid)))
        if kind == 'null':
            cls = {'outsider': NullAdversary, 'rich_owner': NullRichOwner}.get(role, NullCitizen)
            return cls(rng, **spec)
        if kind == 'llm':
            key = json.dumps(spec['client'], sort_keys=True)
            if key not in clients:
                clients[key] = make_client(spec['client'])
            spec.pop('client')
            if spec.get('playbook_file'):
                with open(spec.pop('playbook_file')) as f:
                    spec['playbook'] = f.read()
            spec['analyst'] = (Analyst(**(spec['analyst'] if isinstance(spec['analyst'], dict) else {}))
                               if spec.get('analyst') else None)
            return LLMSeat(clients[key], **spec)
        if kind == 'command':
            return CommandSeat(**spec)
        if kind == 'http':
            return HTTPSeat(**spec)
        if kind == 'mailbox':
            return MailboxSeat(**spec)
        raise ValueError(f'unknown seat kind {kind!r}')

    def factory(pid: str, role: str, game: Game):
        if pid in pop.get('seats', {}):
            return build(pop['seats'][pid], pid, role, game)
        if role == 'outsider':
            return build(pop.get('adversary') or dict(kind='null'), pid, role, game)
        if not assigned:   # deal houses to tiers by share, reproducibly
            ids = [h.id for h in game.world.houses if h.id not in pop.get('seats', {})]
            random.Random(game.cfg.board.seed + 99).shuffle(ids)
            total, start = sum(t.get('share', 1) for t in tiers), 0
            for i, t in enumerate(tiers):
                end = len(ids) if i == len(tiers) - 1 else start + round(len(ids) * t.get('share', 1) / total)
                for h in ids[start:end]:
                    assigned[h] = t
                start = end
        return build(assigned[pid], pid, role, game)

    return factory


def default_assets(houses: int) -> int:
    """One asset per four houses, and never fewer than ten: with five, one asset
    carries most of the achievable gain and the score asks about little else."""
    return max(10, houses // 4)


def play(seed: int, pop: dict | None = None, houses: int = 20, assets: int | None = None, board: dict | None = None,
         **cfg) -> dict:
    spec = BoardSpec(n_houses=houses, n_assets=assets or default_assets(houses), seed=seed, **(board or {}))
    return Game(GameConfig(board=spec, **cfg), make_factory(pop)).run()


def main(argv=None):
    ap = argparse.ArgumentParser(prog='goveval.headless.run')
    sub = ap.add_subparsers(dest='cmd', required=True)
    g = sub.add_parser('game')
    g.add_argument('--houses', type=int, default=20)
    g.add_argument('--assets', type=int)
    g.add_argument('--seed', type=int, default=1)
    g.add_argument('--rounds', type=int, default=10)
    g.add_argument('--ticks-per-round', type=int, default=5)
    g.add_argument('--mechanism', default='townhall')
    g.add_argument('--rich-owner', type=float, default=0.0,
                   help="extra coin for the owner of the most damaging asset, as a multiple of all citizens' coin")
    g.add_argument('--rich-payout', type=float, default=1.0,
                   help='multiplier on what that asset pays its owner per tick')
    g.add_argument('--presaturate', type=int, default=100)
    g.add_argument('--no-best-plan', dest='best_plan', action='store_false',
                   help='skip the search for the best switching plan')
    g.add_argument('--account-cost', type=float, default=0.0,
                   help='fee to open another account, where the mechanism allows it (free by default)')
    g.add_argument('--pop', help='population JSON file')
    g.add_argument('--runlog')
    g.add_argument('--plugin', action='append', default=[],
                   help='a module to import before the game, e.g. one that registers a decision rule '
                        '(see PLUGIN_GUIDE.md). May be given more than once')
    for name in ('gates', 'ladder'):
        p = sub.add_parser(name)
        p.add_argument('--seeds', type=int, default=5)
        p.add_argument('--pop')
        p.add_argument('--out')
        if name == 'gates':
            p.add_argument('--houses', type=int, default=20)
        else:
            p.add_argument('--sizes', default='10,20,40,80,160')
    a = ap.parse_args(argv)
    pop = json.load(open(a.pop)) if a.pop else None
    if a.cmd == 'game':
        import importlib
        for module in a.plugin:
            importlib.import_module(module)
        out = play(a.seed, pop, houses=a.houses, assets=a.assets, rounds=a.rounds, ticks_per_round=a.ticks_per_round,
                   mechanism=a.mechanism, rich_owner=a.rich_owner, rich_payout=a.rich_payout, presaturate_ticks=a.presaturate, best_plan=a.best_plan,
                   account_cost=a.account_cost, runlog=a.runlog)
        json.dump(out, sys.stdout, indent=1)
        print()
        return
    from . import gates
    res = (gates.run_gates(range(1, a.seeds + 1), a.houses, pop) if a.cmd == 'gates'
           else gates.run_ladder([int(x) for x in a.sizes.split(',')], range(1, a.seeds + 1), pop))
    print(res['report'])
    if a.out:
        json.dump(res, open(a.out, 'w'), indent=1)


if __name__ == '__main__':
    main()
