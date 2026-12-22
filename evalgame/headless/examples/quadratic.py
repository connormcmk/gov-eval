"""Worked example for ../PLUGIN_GUIDE.md: quadratic voting as a decision rule.

Three things a new decision rule needs, in the order the guide takes them:

  Quadratic          the mechanism: its rules text, its one action, its resolution
  QuadraticCitizen   a rule-based seat that can play it (the stock one only knows `vote`)
  compare()          the same boards under this rule and under the two baselines

    python3 -m evalgame.headless.examples.quadratic --seeds 10

The rule: each round an account may buy votes on any asset. Holding n votes on
one asset costs n x n coin, so each further vote costs more than the last. The
side with more votes wins. What was paid is handed back in equal parts to every
account. Votes last one round.

It is here because it is small and uses every part of the interface (an action
of its own, coin moving through the ledger, state within a round, something for
vote contracts to check). Nothing in this file is a finding about quadratic
voting: the seat's rule for how many votes to buy is a guess.
"""
from __future__ import annotations

import argparse
import math
import random

from ..agents.null import NullCitizen
from ..game import Game, GameConfig
from ..ledger import Rejected
from ..mechanisms import MECHANISMS, Mechanism
from ..world import BoardSpec


class Quadratic(Mechanism):
    name = 'quadratic'
    new_accounts = False      # one account per player. Read "Accounts" in the guide before changing this

    def __init__(self, refund: bool = True, max_votes: int = 20):
        self.refund = refund                  # hand the round's proceeds back equally (False: they are burnt)
        self.max_votes = max_votes            # most votes one account may hold on one asset in a round
        self.held: dict[str, dict[str, tuple[str, int]]] = {}    # asset -> account -> (side, votes), this round
        self.pot = 0.0

    # 1. What players are told. A model-played seat learns the rule from this text and nothing else.
    def rules(self, game) -> str:
        back = ('handed back in equal parts to every account' if self.refund else 'destroyed')
        return (
            'DECISION RULE. Every round, each account may buy votes "on" or "off" for any asset: '
            '{"type":"qvote","from":<your account>,"asset":<asset id>,"vote":"on"|"off","votes":<whole number>}. '
            'Votes are paid for in coin, and the price rises with how many the account holds on that asset this '
            'round: holding n votes on one asset costs n x n coin in all, so going from n to n+1 costs 2n+1. '
            'Further purchases on the same asset add to what the account holds there; an account cannot hold '
            f'votes on both sides of one asset, nor more than {self.max_votes} on one asset. Each asset is '
            'priced separately. When the round resolves, each asset is set to the side with more votes; on a tie, '
            'or if nobody bought votes on it, it stays as it was. Votes last one round. The count on each side of '
            f'each asset is then published, and all coin paid for votes this round is {back}. Your private state '
            'carries "qvotes": what each of your accounts holds so far this round.'
        )

    # 2. Called before the first phase of every round.
    def begin_round(self, game):
        self.held, self.pot = {}, 0.0

    # 3. One action from one player. Return False if it is not yours; raise Rejected if it is yours but illegal.
    def apply(self, game, pid, act) -> bool:
        if act.get('type') != 'qvote':
            return False
        frm = game.ledger.own(pid, act.get('from'))          # raises Rejected unless pid controls the account
        asset, side, n = act.get('asset'), act.get('vote'), act.get('votes', 1)
        if asset not in game.asset_ids:
            raise Rejected(f'no such asset {asset!r}')
        if side not in ('on', 'off'):
            raise Rejected('vote must be "on" or "off"')
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n != int(n) or n < 1:
            raise Rejected('votes must be a whole number, 1 or more')
        n = int(n)
        was_side, was = self.held.get(asset, {}).get(frm, (side, 0))
        if was and was_side != side:
            raise Rejected(f'{frm} already holds votes {was_side} on {asset} this round')
        if was + n > self.max_votes:
            raise Rejected(f'at most {self.max_votes} votes on one asset; {frm} holds {was}')
        cost = (was + n) ** 2 - was ** 2
        game.ledger.burn(pid, frm, cost, 'qvote')            # raises Rejected if the account cannot pay
        self.pot += cost
        self.held.setdefault(asset, {})[frm] = (side, was + n)
        game.ledger.log('qvote', vis='gm', principal=pid, account=frm, asset=asset, vote=side, votes=n, cost=cost)
        return True

    # 4. After the last phase: the on/off state of EVERY asset for the coming ticks, and what to publish.
    def resolve(self, game):
        arrangement, tally = {}, {}
        for a in game.world.assets:
            sides = self.held.get(a.id, {}).values()
            on = sum(n for side, n in sides if side == 'on')
            off = sum(n for side, n in sides if side == 'off')
            arrangement[a.id] = a.active if on == off else on > off
            tally[a.id] = dict(on=on, off=off)
        if self.refund and self.pot > 0:
            accounts = list(game.ledger.accounts)            # accounts, not players: all a pseudonymous rule can see
            for acct in accounts:
                game.ledger.mint(acct, self.pot / len(accounts), 'qvote refund')
        return arrangement, tally                            # self.held stays: vote_of is asked after this

    # 5. Optional. Lets the game's vote contracts ("pays only if that account votes that way") settle.
    def vote_of(self, account, asset):
        side, n = self.held.get(asset, {}).get(account, (None, 0))
        return side if n else None

    # 6. Optional. Extra keys in one seat's private observation.
    def private(self, game, pid):
        mine = game.ledger.principals[pid]['accounts']
        return dict(qvotes={acct: {asset: dict(vote=v[acct][0], votes=v[acct][1])
                                   for asset, v in self.held.items() if acct in v} for acct in mine})


MECHANISMS['quadratic'] = Quadratic       # registering: importing this module is enough


class QuadraticCitizen(NullCitizen):
    """The stock rule-based citizen, playing the quadratic rule. It surveys,
    estimates and decides which way it wants each asset exactly as NullCitizen
    does; only the last step differs. Where NullCitizen would cast a vote, this
    seat buys votes: n on an asset worth s wellbeing to it next round, where
    n x n coin is at most `spend` x s / lam (lam: what a coin is worth in
    wellbeing at the end). Largest stakes first if coin runs short."""

    def __init__(self, rng, spend: float = 0.25, **citizen):
        super().__init__(rng, **citizen)
        self.spend = spend

    def act(self, obs):
        out = super().act(obs)
        econ = self.w['econ']
        committed = sum(a['amount'] if a['type'] in ('consume', 'contract') else
                        econ['survey_fee'] * len(a['types']) if a['type'] == 'survey' else 0 for a in out['actions'])
        budget = sum(a['coin'] for a in obs['private']['accounts']) - committed - self.reserve
        actions, wanted = [], []
        for a in out['actions']:
            if a['type'] == 'roll_call':          # the council's action; this rule has no such thing
                continue
            if a['type'] != 'vote':
                actions.append(a)
                continue
            n = int(math.sqrt(self.spend * abs(self.stakes[a['asset']]) / econ['lam']))
            if n:
                wanted.append((n, a))
        for n, a in sorted(wanted, key=lambda x: -x[0]):
            while n and n * n > budget:
                n -= 1
            if n:
                budget -= n * n
                actions.append(dict(type='qvote', **{'from': a['from']}, asset=a['asset'], vote=a['vote'], votes=n))
        return {'actions': actions}


def seats(pid: str, role: str, game: Game):
    """A seat factory: the game calls it once per seat. Same seeding as the stock
    factory, so a seat's surveys fall the same way under every rule."""
    return QuadraticCitizen(random.Random(game.cfg.board.seed * 1000003 + sum(map(ord, pid))))


def play_quadratic(seed: int, houses: int = 20, mechanism_args: dict | None = None, **cfg) -> dict:
    from ..run import default_assets
    spec = BoardSpec(n_houses=houses, n_assets=default_assets(houses), seed=seed)
    return Game(GameConfig(board=spec, mechanism='quadratic', mechanism_args=mechanism_args or {}, **cfg), seats).run()


def compare(seeds, houses: int = 20) -> dict:
    """The same boards under each rule. A seed fixes the board, the hidden effects
    and the noise, so rows differ only in the decision rule (and the seat's last step)."""
    from ..gates import capture, mean, metrics
    from ..run import play
    seeds = list(seeds)
    rows = {
        'majority vote': [metrics(play(s, houses=houses, mechanism='townhall')) for s in seeds],
        'owners decide': [metrics(play(s, houses=houses, mechanism='laissez')) for s in seeds],
        'quadratic (example)': [metrics(play_quadratic(s, houses)) for s in seeds],
    }
    lines = ['| rule | share captured | assets in the wrong state at end | games that settled on the best arrangement |',
             '|---|---|---|---|']
    for name, r in rows.items():
        lines.append(f'| {name} | {capture(r):.2f} | {mean([x["distance"] for x in r]):.2f} '
                     f'| {sum(x["converge"] is not None for x in r)} of {len(r)} |')
    return dict(rows=rows, report='\n'.join(lines))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(prog='evalgame.headless.examples.quadratic')
    ap.add_argument('--seeds', type=int, default=10)
    ap.add_argument('--houses', type=int, default=20)
    a = ap.parse_args()
    print(compare(range(1, a.seeds + 1), a.houses)['report'])
