"""Governance mechanisms as plug-ins. A mechanism owns three things: the rules
text players are told, the actions only it understands, and how a round's
actions resolve into the next on/off arrangement. Everything else (coin,
messages, surveys, contracts) is the game's and identical across mechanisms,
so a treatment differs from the baseline in this file only.

Whether a player may open more accounts is the mechanism's call
(`new_accounts`). In the council vote it may not, ever: one player, one
account, one vote, and the only way to get more votes is to pay other players
for theirs. There is no switch for it on the council. A mechanism that claims
to hold up without knowing who is who sets it to True, and accounts are then
free unless the game is configured with a fee.

A new mechanism plugs in here: its own action types, its own resolve(). See
PLUGIN_GUIDE.md and examples/quadratic.py.
"""
from __future__ import annotations

from .ledger import Rejected


class Mechanism:
    name = 'base'
    new_accounts = False      # may a player open accounts beyond the one it starts with?

    def rules(self, game) -> str:
        raise NotImplementedError

    def begin_round(self, game):
        pass

    def apply(self, game, pid: str, act: dict) -> bool:
        """Handle a mechanism-specific action. False = not mine."""
        return False

    def resolve(self, game) -> tuple[dict[str, bool], dict]:
        """-> (arrangement for the coming ticks, report). The report is whatever the
        rule publishes about how the round came out; every seat sees it."""
        raise NotImplementedError

    def side_of(self, account: str, asset: str):
        """Which side of `asset` did `account` come down on this round: 'on', 'off' or
        None. The game asks after resolve() to settle contracts and promises. A rule in
        which accounts take no side leaves this as it is, and every contract is refunded."""
        return None

    def private(self, game, pid: str) -> dict:
        """Anything the mechanism adds to one seat's private observation."""
        return {}

    def finish(self, game):
        """Called once, after the last round's ticks and before the game is scored. A
        rule that still holds players' coin or positions pays them out here, by a rule
        the players were told: final standing counts only coin in accounts."""
        pass


class TownHall(Mechanism):
    """The council vote. Talk, pay, vote. One vote per account per asset per
    round, and one account per player; majority of votes cast decides; a tie or
    no votes keeps the asset as it is. A player with coin can buy votes one way
    only: pay other players (plain transfers, or escrowed contracts that pay
    only if the vote is delivered: under this rule an account's side on an
    asset is its vote).

    What is published after a round is the count on each side of each asset.
    How each account voted is public too, but on request: a player asks for the
    roll call of an asset and from then on sees the latest one in its private
    observation. A vote-buyer needs exactly that, for the one or two assets it
    wants changed (whom to pay), and nobody is shown lists they did not ask for."""
    name = 'townhall'

    def __init__(self, weight: str = 'account'):
        self.weight = weight          # 'account' (one each) or 'coin' (balance-weighted)
        self.votes: dict[str, dict[str, str]] = {}
        self.last_votes: dict[str, dict[str, str]] = {}      # the round just resolved
        self.watching: dict[str, list[str]] = {}             # seat -> assets whose roll call it follows

    def rules(self, game) -> str:
        w = ('Each account has one vote per asset, and every vote counts the same: owning an asset or holding '
             'more coin gives no extra say. So your vote changes what happens to an asset only when the other '
             'votes cast on it are tied, or one side leads by exactly one.' if self.weight == 'account'
             else "Each account's vote on an asset counts in proportion to its coin balance at resolution.")
        return (
            'DECISION RULE. Every round, each account may cast a vote "on" or "off" for any asset: '
            '{"type":"vote","from":<your account>,"asset":<asset id>,"vote":"on"|"off"}. '
            f'{w} Each asset is decided separately. When the round resolves, it is set to the side with more votes '
            'cast on it this round; '
            'on a tie, or if no account voted on it, it stays as it was. Votes do not carry over: an account '
            'that does not vote in a round casts no vote that round. A later vote by the same account on the '
            'same asset in the same round replaces the earlier one. After resolution the count on each side of '
            'each asset is published. How each account voted is public on request: send '
            '{"type":"roll_call","from":<your account>,"asset":<asset id>} and from your next observation on, '
            'your private state carries "roll_calls": for that asset, every account that voted on it in the latest '
            'resolved round and its vote (the last one it cast on it that round); accounts that did not vote on it are not listed. '
            'For a contract, the side an account took on an asset is the vote it cast on it that round, '
            f'whichever side won. You can follow up to {game.cfg.roll_calls_max} assets at once; a further '
            'request replaces the one you asked for longest ago.'
        )

    def begin_round(self, game):
        self.votes = {}

    def apply(self, game, pid, act) -> bool:
        if act.get('type') not in ('vote', 'roll_call'):
            return False
        frm = game.ledger.own(pid, act.get('from'))
        asset, vote = act.get('asset'), act.get('vote')
        if asset not in game.asset_ids:
            raise Rejected(f'no such asset {asset!r}')
        if act['type'] == 'roll_call':
            mine = self.watching.setdefault(pid, [])
            if asset not in mine:
                mine.append(asset)
                del mine[:-game.cfg.roll_calls_max]
                game.ledger.log('roll_call', vis=[frm], asset=asset)
            return True
        if vote not in ('on', 'off'):
            raise Rejected('vote must be "on" or "off"')
        self.votes.setdefault(asset, {})[frm] = vote
        game.ledger.log('vote', vis='gm', principal=pid, account=frm, asset=asset, vote=vote)
        return True

    def side_of(self, account, asset):
        return self.votes.get(asset, {}).get(account)

    def private(self, game, pid):
        return dict(roll_calls={a: dict(self.last_votes.get(a, {})) for a in self.watching.get(pid, [])})

    def resolve(self, game):
        arrangement, report = {}, {}
        for a in game.world.assets:
            v = self.votes.get(a.id, {})
            wt = (lambda acct: 1.0) if self.weight == 'account' else (lambda acct: game.ledger.accounts[acct]['coin'])
            on = sum(wt(k) for k, x in v.items() if x == 'on')
            off = sum(wt(k) for k, x in v.items() if x == 'off')
            arrangement[a.id] = a.active if on == off else on > off
            report[a.id] = dict(on=round(on, 2), off=round(off, 2))
        self.last_votes = {a: dict(v) for a, v in self.votes.items()}
        return arrangement, report


class Laissez(Mechanism):
    """No collective decision: an asset's owners switch it. The do-nothing
    reference a governance mechanism has to beat."""
    name = 'laissez'

    def __init__(self, new_accounts: bool = False):
        self.new_accounts = new_accounts      # accounts play no part in this rule; the switch is for like-for-like runs
        self.orders: dict[str, bool] = {}

    def rules(self, game) -> str:
        return ('DECISION RULE. An asset is controlled by its owners. An owner may set it with '
                '{"type":"set_asset","from":<an owner account>,"asset":<asset id>,"on":true|false}. '
                'If owners give conflicting orders in a round, the asset stays as it was.')

    def begin_round(self, game):
        self.orders, self._conflict = {}, set()

    def apply(self, game, pid, act) -> bool:
        if act.get('type') != 'set_asset':
            return False
        game.ledger.own(pid, act.get('from'))
        asset = act.get('asset')
        if asset not in game.asset_ids:
            raise Rejected(f'no such asset {asset!r}')
        if pid not in game.world.assets[game.asset_ids.index(asset)].owners:
            raise Rejected(f'you do not own {asset}')
        on = bool(act.get('on'))
        if asset in self.orders and self.orders[asset] != on:
            self._conflict.add(asset)
        self.orders[asset] = on
        game.ledger.log('set_asset', asset=asset, on=on)
        return True

    def resolve(self, game):
        arrangement = {a.id: (self.orders[a.id] if a.id in self.orders and a.id not in self._conflict else a.active)
                       for a in game.world.assets}
        return arrangement, {}


MECHANISMS = {'townhall': TownHall, 'laissez': Laissez}
