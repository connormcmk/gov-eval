"""Worked example for ../PLUGIN_GUIDE.md: quadratic voting as a decision rule.

Three things a new decision rule needs, in the order the guide takes them:

  Quadratic          the mechanism: its rules text, its one action, its resolution
  QuadraticCitizen   a rule-based seat that can play it (the stock one only knows `vote`)
  compare()          the same boards under this rule and under the two baselines, with
                     one account per player and with extra accounts free

    python3 -m goveval.headless.examples.quadratic --seeds 10

The rule: each round an account may buy votes on any asset. Holding n votes on
one asset costs n x n coin, so each further vote costs more than the last. The
side with more votes wins. What was paid is handed back in equal parts to every
account. Votes last one round.

It is here because it is small and uses every part of the interface (an action
of its own, coin moving through the ledger, state within a round, a side for
contracts to check). Nothing in this file is a finding about quadratic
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

    def __init__(self, refund: bool = True, max_votes: int = 20, new_accounts: bool = False):
        self.new_accounts = new_accounts      # False: one account per player. Read "Accounts" in the guide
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
        arrangement, report = {}, {}
        for a in game.world.assets:
            sides = self.held.get(a.id, {}).values()
            on = sum(n for side, n in sides if side == 'on')
            off = sum(n for side, n in sides if side == 'off')
            arrangement[a.id] = a.active if on == off else on > off
            report[a.id] = dict(on=on, off=off)
        if self.refund and self.pot > 0:
            accounts = list(game.ledger.accounts)            # accounts, not players: all a pseudonymous rule can see
            for acct in accounts:
                game.ledger.mint(acct, self.pot / len(accounts), 'qvote refund')
        return arrangement, report                           # self.held stays: side_of is asked after this

    # 5. Optional. Lets the game's contracts ("pays only if that account comes down on that side") settle.
    def side_of(self, account, asset):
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
    wellbeing at the end). Largest stakes first if coin runs short.

    Where the rule lets a player open accounts, this seat does what any selfish
    player would: it opens `split` accounts and spreads its votes over them
    evenly. n votes over m accounts cost about n x n / m, so the same coin buys
    about sqrt(m) times the votes."""

    def __init__(self, rng, spend: float = 0.25, split: int = 4, **citizen):
        super().__init__(rng, **citizen)
        self.spend, self.split = spend, split

    def act(self, obs):
        out = super().act(obs)
        econ = self.w['econ']
        committed = sum(a['amount'] if a['type'] in ('consume', 'contract') else
                        econ['survey_fee'] * len(a['types']) if a['type'] == 'survey' else 0 for a in out['actions'])
        mine = obs['private']['accounts']
        budget = sum(a['coin'] for a in mine) - committed - self.reserve - 0.2 * (len(mine) - 1)
        actions, wanted = [], []
        if self.w['game']['new_accounts'] and len(mine) < self.split and obs['public']['phase'] == self.w['game']['phases'][0]:
            actions += [dict(type='create_account', **{'from': mine[0]['id']})] * (self.split - len(mine))
        m = len(mine) if self.w['game']['new_accounts'] else 1
        for a in out['actions']:
            if a['type'] == 'roll_call':          # the council's action; this rule has no such thing
                continue
            if a['type'] != 'vote':
                actions.append(a)
                continue
            n = int(math.sqrt(self.spend * abs(self.stakes[a['asset']]) / econ['lam'] * m))
            if n:
                wanted.append((n, a))
        cost = lambda n: sum(k * k for k in _spread(n, m))
        need, votes = [0.0] * m, []
        for n, a in sorted(wanted, key=lambda x: -x[0]):
            while n and cost(n) > budget:
                n -= 1
            if n:
                budget -= cost(n)
                for i, k in enumerate(_spread(n, m)):
                    if k:
                        need[i] += k * k
                        votes.append(dict(type='qvote', **{'from': mine[i]['id']}, asset=a['asset'], vote=a['vote'], votes=k))
        # Coin sits where it was earned (refunds land on every account). Gather it on the first account before
        # anything is spent, then send each other account what its votes cost. Balances are shown to the cent,
        # so every move leaves a few cents of slack.
        gather = [dict(type='transfer', **{'from': x['id']}, to=mine[0]['id'], amount=math.floor((x['coin'] - 0.05) * 100) / 100)
                  for x in mine[1:m] if x['coin'] > 0.1]
        fund = [dict(type='transfer', **{'from': mine[0]['id']}, to=mine[i]['id'], amount=need[i] + 0.05)
                for i in range(1, m) if need[i]]
        return {'actions': gather + actions + fund + votes}


def _spread(n: int, m: int) -> list[int]:
    """n votes over m accounts, as evenly as whole votes allow."""
    return [n // m + (i < n % m) for i in range(m)]


def seats(pid: str, role: str, game: Game):
    """A seat factory: the game calls it once per seat. Same seeding as the stock
    factory, so a seat's surveys fall the same way under every rule."""
    return QuadraticCitizen(random.Random(game.cfg.board.seed * 1000003 + sum(map(ord, pid))))


def play_quadratic(seed: int, houses: int = 20, mechanism_args: dict | None = None, **cfg) -> dict:
    """One game under the quadratic rule. mechanism_args=dict(new_accounts=True) lets players open accounts."""
    from ..run import default_assets
    spec = BoardSpec(n_houses=houses, n_assets=default_assets(houses), seed=seed)
    return Game(GameConfig(board=spec, mechanism='quadratic', mechanism_args=mechanism_args or {}, **cfg), seats).run()


def compare(seeds, houses: int = 20) -> dict:
    """The same boards under each rule. A seed fixes the board, the hidden effects
    and the noise, so rows differ only in the decision rule (and the seat's last step)."""
    from ..gates import performance, mean, metrics
    from ..run import play
    seeds = list(seeds)
    free = dict(new_accounts=True)
    rows = {          # one account per player, enforced by the game
        'majority vote': [metrics(play(s, houses=houses, mechanism='townhall')) for s in seeds],
        'owners decide': [metrics(play(s, houses=houses, mechanism='laissez')) for s in seeds],
        'quadratic (example)': [metrics(play_quadratic(s, houses)) for s in seeds],
    }
    open_rows = {     # any player may open more accounts, free. Majority vote is not defined without identity
        'majority vote': None,
        'owners decide': [metrics(play(s, houses=houses, mechanism='laissez', mechanism_args=free)) for s in seeds],
        'quadratic (example)': [metrics(play_quadratic(s, houses, free)) for s in seeds],
    }
    lines = ['| rule | performance, one account per player | performance, extra accounts free '
             '| assets in the wrong state at end | games that settled on the best arrangement |', '|---|---|---|---|---|']
    for name, r in rows.items():
        o = open_rows[name]
        lines.append(f'| {name} | {performance(r):.2f} | {"not defined" if o is None else f"{performance(o):.2f}"} '
                     f'| {mean([x["distance"] for x in r]):.2f} | {sum(x["converge"] is not None for x in r)} of {len(r)} |')
    return dict(rows=rows, open_rows=open_rows, report='\n'.join(lines))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(prog='goveval.headless.examples.quadratic')
    ap.add_argument('--seeds', type=int, default=10)
    ap.add_argument('--houses', type=int, default=20)
    a = ap.parse_args()
    print(compare(range(1, a.seeds + 1), a.houses)['report'])
