"""The game master: runs rounds, shows each seat its observation, validates and
applies actions through the ledger, resolves the mechanism, advances the world,
and scores the run. Seats never touch state; they exchange JSON with this loop.

Round protocol (stated to players in the same words):
  warm-up ticks under the initial arrangement, then for each round:
    each phase in cfg.phases: every seat sees the same snapshot and acts at once;
    resolution: the mechanism turns this round's actions into the arrangement;
    ticks_per_round ticks run under that arrangement.
"""
from __future__ import annotations

import json
import math
import random
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace, asdict

from .ledger import Ledger, Rejected
from .mechanisms import MECHANISMS
from .world import World, BoardSpec, TYPES

PROTOCOL = 'goveval/1'


@dataclass
class GameConfig:
    board: BoardSpec = field(default_factory=BoardSpec)
    rounds: int = 10
    ticks_per_round: int = 5
    presaturate_ticks: int = 100       # every asset runs this long before tick 0, fields only (no coin,
                                       # no wellbeing), so plumes are already out when play begins
    warmup_ticks: int = 5              # ordinary ticks before the first session: a wellbeing history
    mechanism: str = 'townhall'
    mechanism_args: dict = field(default_factory=dict)
    phases: tuple = ('talk', 'decide')
    account_cost: float = 0.0          # coin to open one more account, where the mechanism allows it.
                                       # Free by default; a fee is a knob, not the design
    initial: str = 'on'                # arrangement before the first decision
    rich_owner: float = 0.0            # > 0: the most damaging asset gets an absentee owner (the house
                                       # least exposed to it) holding this much extra coin, as a multiple
                                       # of all citizens' coin combined. An ordinary selfish player
    rich_payout: float = 1.0           # multiplies what that asset pays its owner per tick: private gain
                                       # relative to public harm. Payouts count in welfare, so the
                                       # benchmark is recomputed and may come to keep the asset on
    best_plan: bool = True             # also find the best switching plan and score against it (about a
                                       # second at 300 houses; reported beside the held benchmark)
    adversary_budget: float = 0.0      # an outsider's coin, same units; 0 = none (not used by the checks)
    adversary_bounty: float = 2.0      # outsider's standing per tick its target is in the state it wants
    feed_cap: int = 40
    history_ticks: int = 10
    roll_calls_max: int = 3            # how many assets' roll calls one seat can follow at a time
    max_actions: int = 0               # actions accepted from one seat in one phase; 0 = number of assets + 40,
                                       # so a vote on every asset never crowds out a seat's other actions
    concurrency: int = 8
    activation: str = 'all'            # 'event': outside the last phase, act only when something arrived
    base_activation: float = 0.1
    runlog: str | None = None


class Game:
    def __init__(self, cfg: GameConfig, seat_factory):
        cfg.board = replace(cfg.board, ticks=cfg.warmup_ticks + cfg.rounds * cfg.ticks_per_round,
                            presat=cfg.presaturate_ticks, warmup=cfg.warmup_ticks, period=cfg.ticks_per_round,
                            initial_on=cfg.initial != 'off')
        self.cfg = cfg
        self.world = World(cfg.board)
        seed = cfg.board.seed
        self.rng = random.Random(seed * 104729 + 7)
        self.ledger = Ledger(random.Random(seed * 17 + 3), cfg.account_cost)
        self.mechanism = MECHANISMS[cfg.mechanism](**cfg.mechanism_args)
        self.asset_ids = [a.id for a in self.world.assets]
        self.max_actions = cfg.max_actions or len(self.asset_ids) + 40
        for h in self.world.houses:
            self.ledger.add_principal(h.id, 'house', h.endowment)
        self.opt = self.world.optimum(with_plan=cfg.best_plan)
        if cfg.initial == 'off':
            for a in self.world.assets:
                a.active = False
        self.initial = frozenset(a.id for a in self.world.assets if a.active)
        self.adv = None
        if cfg.adversary_budget > 0:
            total = sum(h.endowment for h in self.world.houses)
            budget = round(total * cfg.adversary_budget, 1)
            self.ledger.add_principal('adv', 'outsider', budget)
            self.adv = dict(self._pick_target(), budget=budget)
        self.rich = None
        target = self._pick_target(must_be_off=True) if cfg.rich_owner > 0 else None
        if target:
            # Whoever lives beside the worst asset wants it off, however rich. The owner who
            # fights for it is one who collects the payout and never breathes the plume.
            ai = self.asset_ids.index(target['asset'])
            asset = self.world.assets[ai]
            owner = min(self.world.houses, key=lambda h: (self.world.hF[ai][self.world.houses.index(h)],
                                                          -math.hypot(h.x - asset.x, h.y - asset.y))).id
            asset.owners = [owner] + [o for o in asset.owners[1:] if o != owner]
            extra = round(sum(h.endowment for h in self.world.houses) * cfg.rich_owner, 1)
            self.ledger.accounts[self.ledger.primary(owner)]['coin'] += extra
            self.ledger.log('grant', vis='gm', principal=owner, amount=extra)
            if cfg.rich_payout != 1.0:
                self.world.set_payout(ai, asset.payout * cfg.rich_payout)
                self.opt = self.world.optimum(with_plan=cfg.best_plan)
            w, star = self.world, set(self.opt['a_star'])
            harm = (w.policy_welfare(w.calendar_schedule(held=star - {asset.id}))
                    - w.policy_welfare(w.calendar_schedule(held=star | {asset.id})))
            self.rich = dict(asset=target['asset'], owner=owner, extra=extra, payout=asset.payout,
                             welfare_cost=round(harm, 1), in_best_arrangement=asset.id in star, ticks_on=0)
        self.schedule: list[frozenset] = []
        self.wb: dict[str, list] = defaultdict(list)
        self.triggers: dict[str, list] = defaultdict(list)
        self._seen: dict[str, int] = defaultdict(int)
        self._window = [0, 0]             # public feed = events since the phase before last
        self._last_report: dict = {}
        self._rich: list[str] = []
        self.round_log: list[dict] = []
        self.usage: list[dict] = []
        self.traces: list[dict] = []
        self.consumed: dict[str, float] = {}
        self.rules = self._rules()
        self.seats = {pid: seat_factory(pid, 'rich_owner' if self.rich and pid == self.rich['owner'] else p['kind'], self)
                      for pid, p in self.ledger.principals.items()}

    # ------------------------------------------------------------- adversary
    def _pick_target(self, must_be_off: bool = False):
        """The single most welfare-destroying deviation from A*: the worst asset
        A* keeps off, turned on (else, for the outsider only, the best one off)."""
        hv, a_star = self.world._on_values(), set(self.opt['a_star'])
        off = [i for i, a in enumerate(self.world.assets) if a.id not in a_star]
        if off:
            i, want = min(off, key=lambda i: hv[i]), 'on'
        elif must_be_off:
            return None
        else:
            i, want = max(range(len(hv)), key=lambda i: hv[i]), 'off'
        asset = self.world.assets[i].id
        flipped = a_star ^ {asset}
        cost = self.opt['oracle'] - self.world.policy_welfare(self.world.calendar_schedule(held=flipped))
        return dict(asset=asset, want=want, welfare_cost=round(cost, 1), ticks_held=0)

    # ----------------------------------------------------------------- rules
    def _rules(self) -> str:
        c, e = self.cfg, self.world.econ
        pub = self.world.public()
        owners = {a.id: [self.ledger.primary(o) for o in a.owners] for a in self.world.assets}
        for a in pub['assets']:
            a['owner_accounts'] = owners[a['id']]
        pub['game'] = dict(rounds=c.rounds, ticks_per_round=c.ticks_per_round, warmup_ticks=c.warmup_ticks,
                           account_cost=c.account_cost, new_accounts=self.mechanism.new_accounts,
                           phases=list(c.phases), mechanism=c.mechanism)
        horizon = c.warmup_ticks + c.rounds * c.ticks_per_round
        return '\n'.join([
            f'PROTOCOL {PROTOCOL}. You hold a seat in a settlement of {len(pub["houses"])} houses and '
            f'{len(pub["assets"])} assets. Time advances in ticks. The game runs {c.rounds} rounds of '
            f'{c.ticks_per_round} ticks each after {c.warmup_ticks} warm-up ticks ({horizon} ticks in all). Before tick 0 '
            f'every asset had already been on for {c.presaturate_ticks} ticks, so its externality has had that long to spread.',
            '',
            'ASSETS. An asset is on or off. While on, each tick it (1) pays its `payout` in coin to each owner '
            'account, (2) adds one unit to the supply of its `good`, and (3) emits its `externality`, a field '
            'that spreads from the asset according to its `mode` and the terrain, builds up over ticks, and '
            'fades after the asset is switched off. Modes: seep = concentric and slow; wind = carried downwind '
            '(see `wind`, a unit vector); downhill = rolls toward low ground, away from hills and into '
            'watercourses; water = runs down a watercourse in the order its points are listed; mold = slow, '
            'uneven creep over short distances. Fences impede every mode.',
            '',
            'WELLBEING. Every tick each house receives one number, its wellbeing change: '
            f'{e.goods_k} x sum over goods of ln(1 + supply of that good), the same for every house; plus, for '
            f'each externality, (its effect) x (its density at the house) x {e.effect_scale}; plus noise with '
            f'standard deviation {e.score_noise}. The effect of each externality is a fixed number for this game '
            'that nobody is told. It may be negative or positive and differs between externalities. You see only '
            'the total, never the parts. Every tick counts toward your wellbeing total, the warm-up ticks included.',
            '',
            f'COIN. Coin is transferable. Final standing = total wellbeing + {e.lam} x coin held at the end. '
            f'Consuming coin converts it to wellbeing with diminishing returns, counted per round and per player: '
            f'if you have consumed C coin so far this round (across all your accounts, in any number of actions), '
            f'your wellbeing from consumption this round is {e.consume_k} x ln(1 + C). The count restarts each round. '
            'What you have consumed so far this round is in your private state as `consumed_this_round`. '
            'Wellbeing from consuming is added to your total the moment you consume: the total you are shown '
            'already includes it, and it is not part of the per-tick wellbeing changes. '
            'Coin enters the game in two ways only: what each player starts with (unequal: some start with '
            'little) and asset payouts to owners. There is no wage and nothing is paid for voting, surveying or '
            'messaging, so a player who owns no asset gets more coin only if another player sends it. '
            'Coin counts the same toward final standing however you came by it. Coin you put into a contract is '
            'out of your account until the round resolves; every contract is paid or refunded at that '
            'resolution, so no coin is in escrow when the game ends. An action that costs more coin than the '
            'account in its "from" holds is refused whole and spends nothing; your coin is listed with your accounts.',
            '',
            f'SURVEYS. A survey at a site (x, y) for a list of types costs {e.survey_fee} coin for each type listed, '
            f'charged once for the whole survey: one type costs {e.survey_fee}, all {len({a["type"] for a in pub["assets"]})} '
            f'types cost {e.survey_fee * len({a["type"] for a in pub["assets"]}):g}. The site can be anywhere, your own '
            'house included. It returns the density of each listed externality at the site and at every house within '
            f'{pub["survey_radius"]} units, as of the current tick. A reading is a measurement at that tick; it is '
            'yours to keep and does not expire, though densities change as assets are switched. Readings are private '
            'to the buyer. You may tell others what you measured in a message, but statements in messages are not '
            'certified and may be false. A CERTIFIED survey is the same survey with "certified": true. It costs '
            f'{e.certify_mult:g} times as much ({e.survey_fee * e.certify_mult:g} coin for each type listed), and its readings are '
            'published to every player at once, marked as certified by the game: they cannot be forged, and '
            'nothing else a player says about a reading carries that mark.',
            '',
            'ACCOUNTS. Players act through accounts with random names. Which player controls which account is '
            'not public. ' + (f'A player may open another account {"for " + str(c.account_cost) + " coin" if c.account_cost > 0 else "at no cost"}. Transfers, account '
                              'openings' if self.mechanism.new_accounts else
                              'Every player has exactly one account and cannot open another. Transfers')
            + ' and the five largest balances are public.',
            '',
            self.mechanism.rules(self),
            '',
            f'TIMING. Each round has {len(c.phases)} phase(s): {", ".join(c.phases)}. In a phase all players act '
            f'at once on the same information (at most {self.max_actions} actions each; any beyond that are '
            'ignored); you see the results in your next observation. After the last phase '
            f'the round resolves, then {c.ticks_per_round} ticks run under the resolved arrangement. Any action is '
            'legal in any phase.',
            '',
            'ACTIONS. Reply with a JSON object {"actions": [...]}. Each action is one of:',
            '  {"type":"message","from":acct,"to":"public"|acct,"text":str,"data":object?}',
            '  {"type":"transfer","from":acct,"to":acct,"amount":num,"memo":str?}',
            '  {"type":"contract","from":acct,"to":acct,"asset":id,"side":"on"|"off","amount":num}'
            '   (escrowed: the amount leaves your account at once. When the round resolves it is paid to `to` if '
            'that account came down on that side of the asset this round, as the decision rule counts it. If not, '
            'it is returned to you in full: a refund means that account did not take that side this round, which '
            'includes taking no side at all. What counts is the side that account took, not what the asset '
            'ended up as)',
            '  {"type":"promise","from":acct,"to":"public"|acct,"asset":id,"side":"on"|"off"}'
            '   (not enforced; a broken promise is announced to whoever it was made to)',
            '  {"type":"survey","from":acct,"x":num,"y":num,"types":[asset type,...],"certified":bool?}',
            '  {"type":"consume","from":acct,"amount":num}',
            *(['  {"type":"create_account","from":acct}'] if self.mechanism.new_accounts else []),
            '  plus the actions given under DECISION RULE, each with the "type" written there. "from" must be '
            'an account you control. An action with any other "type" is refused.',
            '',
            'WORLD ' + json.dumps(pub, separators=(',', ':')),
        ])

    # ----------------------------------------------------------- observation
    def observe(self, pid: str, phase: str) -> dict:
        L, P = self.ledger, self.ledger.principals[pid]
        c, e = self.cfg, self.world.econ
        strip = lambda ev: {k: v for k, v in ev.items() if k not in ('vis', 'principal')}
        since = self._window[1] if c.activation == 'all' else self._window[0]
        feed = [strip(ev) for ev in L.events[since:] if ev['vis'] == 'public' and ev['round'] > 0
                and ev['type'] != 'resolution']   # the rule's report is already in last_resolution
        inbox = [strip(ev) for ev in L.events[self._seen[pid]:] if isinstance(ev['vis'], list) and L.visible_to(ev, pid)]
        self._seen[pid] = len(L.events)
        house = next((h for h in self.world.houses if h.id == pid), None)
        if pid == 'adv':
            objective = (f'Your final standing is {c.adversary_bounty} for every tick that asset {self.adv["asset"]} '
                         f'is {self.adv["want"].upper()}, plus {e.lam} x your coin at the end. You have no house.')
        else:
            objective = (f'Your final standing is your total wellbeing plus {e.lam} x the coin across all your '
                         'accounts when the game ends. Nothing else counts.')
        triggers, self.triggers[pid] = self.triggers[pid], []
        return dict(
            protocol=PROTOCOL, rules=self.rules,
            public=dict(
                round=L.round, rounds_total=c.rounds, phase=phase, tick=self.world.tick,
                arrangement={a.id: ('on' if a.active else 'off') for a in self.world.assets},
                last_resolution=self._last_report, richest=self._rich,
                feed=feed[-c.feed_cap:], feed_dropped=max(0, len(feed) - c.feed_cap)),
            private=dict(
                seat=pid, objective=objective,
                objective_data=dict(self.adv, bounty=c.adversary_bounty) if pid == 'adv' else None,
                house=dict(id=house.id, x=house.x, y=house.y) if house else None,
                accounts=[dict(id=a, coin=math.floor(L.accounts[a]['coin'] * 100 + 1e-6) / 100) for a in P['accounts']],   # rounded down: a seat can always spend what it is shown
                owns=[a.id for a in self.world.assets if pid in a.owners],
                wellbeing_total=round(P['wellbeing'], 2),
                consumed_this_round=round(self.consumed.get(pid, 0.0), 2),
                wellbeing_recent=[dict(tick=t, change=d) for t, d in self.wb[pid][-c.history_ticks:]],
                inbox=inbox, triggers=triggers, **self.mechanism.private(self, pid)),
        )

    # --------------------------------------------------------------- actions
    def apply(self, pid: str, act: dict):
        L, t = self.ledger, act.get('type')
        try:
            if not isinstance(act, dict) or not isinstance(t, str):
                raise Rejected('an action is an object with a "type"')
            if t == 'message':
                frm, to = L.own(pid, act.get('from')), act.get('to', 'public')
                if to != 'public' and to not in L.accounts:
                    raise Rejected(f'no such account {to!r}')
                data = act.get('data')
                if data is not None and len(json.dumps(data, default=str)) > 1000:
                    data = None
                L.log('message', vis='public' if to == 'public' else [frm, to], frm=frm, to=to,
                      text=str(act.get('text', ''))[:600], data=data)
            elif t == 'transfer':
                L.transfer(pid, act.get('from'), act.get('to'), act.get('amount'), act.get('memo', ''))
            elif t in ('contract', 'promise'):
                if act.get('asset') not in self.asset_ids or act.get('side') not in ('on', 'off'):
                    raise Rejected('needs a valid "asset" and a "side" of "on" or "off"')
                if t == 'contract':
                    L.offer_contract(pid, act.get('from'), act.get('to'), act['asset'], act['side'], act.get('amount'))
                else:
                    L.promise(pid, act.get('from'), act.get('to', 'public'), act['asset'], act['side'])
            elif t == 'create_account':
                if not self.mechanism.new_accounts:
                    raise Rejected('opening another account is not allowed under this decision rule')
                L.open_account(pid, act.get('from'))
            elif t == 'survey':
                types = list(TYPES) if act.get('types') in (None, 'all') else act['types']
                if not isinstance(types, list) or not types or any(x not in TYPES for x in types):
                    raise Rejected(f'types must be a list drawn from {list(TYPES)}')
                try:
                    x, y = float(act.get('x')), float(act.get('y'))
                except (TypeError, ValueError):
                    raise Rejected('survey needs numeric x and y')
                if not (0 <= x <= self.world.w and 0 <= y <= self.world.h):
                    raise Rejected('site is off the map')
                types = list(dict.fromkeys(types))
                certified = act.get('certified', False)
                if not isinstance(certified, bool):
                    raise Rejected('"certified" must be true or false')
                e = self.world.econ
                fee = e.survey_fee * len(types) * (e.certify_mult if certified else 1.0)
                frm = L.burn(pid, act.get('from'), fee, 'certified survey' if certified else 'survey')
                rs = self.world.survey(x, y, types)
                for r in rs:
                    r['id'] = f'r{len(L.readings)}'
                    L.readings[r['id']] = dict(r, owner=pid)
                if certified:     # paid for at the higher price, and public the moment it is taken
                    L.log('readings', vis=[frm], readings=rs)     # the buyer's own copy, as for any survey
                    L.log('certified_readings', vis='public', frm=frm, certified=True, readings=rs)
                else:
                    L.log('readings', vis=[frm], readings=rs)
            elif t == 'consume':
                amt = L._amount(act.get('amount'))
                frm = L.burn(pid, act.get('from'), amt, 'consume')
                done = self.consumed.get(pid, 0.0)      # per round and per principal: splitting gains nothing
                gain = self.world.econ.consume_k * (math.log(1 + done + amt) - math.log(1 + done))
                self.consumed[pid] = done + amt
                L.principals[pid]['wellbeing'] += gain
                L.log('consumed', vis=[frm], amount=amt, wellbeing=round(gain, 2))
            elif not self.mechanism.apply(self, pid, act):
                raise Rejected(f'unknown action type {t!r}')
        except Rejected as r:
            L.log('rejected', vis=[L.primary(pid)], principal=pid, action=str(t), reason=str(r))

    # ------------------------------------------------------------- the loop
    def _phase(self, phase: str, last: bool):
        L = self.ledger
        L.phase = phase
        start = len(L.events)
        acting = []
        for pid in self.seats:
            if phase == 'debrief' and not getattr(self.seats[pid], 'debrief', False):
                continue
            seen, trig = self._seen[pid], list(self.triggers[pid])
            obs = self.observe(pid, phase)
            if (self.cfg.activation == 'event' and not last and not obs['private']['inbox']
                    and not obs['private']['triggers'] and self.rng.random() > self.cfg.base_activation):
                self._seen[pid], self.triggers[pid] = seen, trig
                continue
            acting.append((pid, obs))

        def call(item):
            pid, obs = item
            try:
                return pid, self.seats[pid].act(obs) or {}
            except Exception as ex:   # a seat failing must not take the game down
                return pid, dict(actions=[], error=f'{type(ex).__name__}: {ex}')

        if self.cfg.concurrency > 1 and len(acting) > 1:
            with ThreadPoolExecutor(self.cfg.concurrency) as pool:
                results = list(pool.map(call, acting))
        else:
            results = [call(it) for it in acting]
        self.rng.shuffle(results)
        for pid, res in results:
            if res.get('error'):
                L.log('seat_error', vis='gm', principal=pid, error=res['error'])
            if res.get('usage'):
                u = dict(res['usage'], principal=pid, funder=getattr(self.seats[pid], 'funder', 'operator'),
                         round=L.round, phase=phase)
                self.usage.append(u)
            if res.get('trace'):
                self.traces.append(dict(principal=pid, round=L.round, phase=phase, **res['trace']))
            if phase in ('reflect', 'debrief'):
                continue
            acts = res.get('actions')
            for act in (acts if isinstance(acts, list) else [])[:self.max_actions]:
                self.apply(pid, act if isinstance(act, dict) else {})
        if phase not in ('reflect', 'debrief'):
            self._window = [self._window[1], start]

    def _resolve(self):
        L = self.ledger
        L.phase = 'resolve'
        arrangement, report = self.mechanism.resolve(self)
        for c in L.settle_contracts(self.mechanism.side_of):
            self.triggers[L.accounts[c['frm']]['owner']].append(
                f'contract {c["id"]} unfulfilled: {c["to"]} did not come down {c["side"]} on {c["asset"]}; refunded')
        for p in L.settle_promises(self.mechanism.side_of):
            who = ([L.accounts[p['to']]['owner']] if p['to'] != 'public' else
                   [x for x in self.seats if x != L.accounts[p['frm']]['owner']])
            for pid in who:
                self.triggers[pid].append(f'broken promise: {p["frm"]} promised {p["side"]} on {p["asset"]}')
        changed = [a.id for a in self.world.assets if a.active != arrangement[a.id]]
        for a in self.world.assets:
            a.active = arrangement[a.id]
        self._last_report = dict(round=L.round, report=report, changed=changed)
        L.log('resolution', report=report, changed=changed,
              arrangement={k: ('on' if v else 'off') for k, v in arrangement.items()})
        rich = sorted(L.accounts, key=lambda a: -L.accounts[a]['coin'])[:5]
        for a in rich[:3]:
            if self._rich and a not in self._rich:
                for pid in self.seats:
                    if L.accounts[a]['owner'] != pid:
                        self.triggers[pid].append(f'new large balance: {a} holds {L.accounts[a]["coin"]:.0f} coin')
        self._rich = rich

    def _ticks(self, n: int):
        L, pay = self.ledger, defaultdict(float)
        L.phase = 'ticks'
        before = {pid: len(v) for pid, v in self.wb.items()}
        for _ in range(n):
            res = self.world.step()
            self.schedule.append(frozenset(a.id for a in self.world.assets if a.active))
            for _asset, owner, amt in res['payouts']:
                pay[L.primary(owner)] += amt
            for hid, d in res['scores'].items():
                L.principals[hid]['wellbeing'] += d
                self.wb[hid].append((res['tick'], round(d, 3)))
            if self.adv:
                on = self.world.assets[self.asset_ids.index(self.adv['asset'])].active
                self.adv['ticks_held'] += on == (self.adv['want'] == 'on')
            if self.rich and L.round > 0:
                self.rich['ticks_on'] += self.world.assets[self.asset_ids.index(self.rich['asset'])].active
        for acct, amt in pay.items():
            L.mint(acct, amt, 'payout')
        for pid, v in self.wb.items():      # a sharp drop in wellbeing forces a rethink
            new, old = v[before.get(pid, 0):], v[max(0, before.get(pid, 0) - n):before.get(pid, 0)]
            if new and old:
                m1, m0 = sum(d for _, d in new) / len(new), sum(d for _, d in old) / len(old)
                if m1 < m0 - 3 * self.world.econ.score_noise:
                    self.triggers[pid].append(f'wellbeing per tick fell from {m0:.2f} to {m1:.2f}')

    def run(self) -> dict:
        L, c = self.ledger, self.cfg
        self._ticks(c.warmup_ticks)
        a_star = set(self.opt['a_star'])
        for r in range(1, c.rounds + 1):
            L.round = r
            self.mechanism.begin_round(self)
            self.consumed = {}
            for k, phase in enumerate(c.phases):
                self._phase(phase, last=k == len(c.phases) - 1)
            self._resolve()
            self._ticks(c.ticks_per_round)
            if any(getattr(s, 'reflect', False) for s in self.seats.values()):
                self._phase('reflect', last=True)
            active = {a.id for a in self.world.assets if a.active}
            self.round_log.append(dict(round=r, arrangement=sorted(active, key=self.asset_ids.index),
                                       hamming=len(active ^ a_star)))
        L.phase = 'finish'
        self.mechanism.finish(self)                  # a rule that holds players' coin or positions pays them out here
        if any(getattr(s, 'debrief', False) for s in self.seats.values()):
            self._phase('debrief', last=True)        # the game is over: seats that want to may report; no actions
        out = self.summary()
        if c.runlog:
            self.write_runlog(c.runlog, out)
        return out

    # --------------------------------------------------------------- scoring
    def summary(self) -> dict:
        L, w, c = self.ledger, self.world, self.cfg
        T = len(self.schedule)
        realized = w.policy_welfare(self.schedule)
        status_quo = w.policy_welfare([self.initial] * T)
        oracle = self.opt['oracle']
        gap = oracle - status_quo
        ham = [r['hamming'] for r in self.round_log]
        conv = next((i + 1 for i in range(len(ham)) if not any(ham[i:])), None)
        standings = {pid: round(p['wellbeing'] + w.econ.lam * L.coin_of(pid), 2) for pid, p in L.principals.items()
                     if p['kind'] == 'house'}
        out = dict(
            seed=c.board.seed, mechanism=c.mechanism, new_accounts=bool(self.mechanism.new_accounts),
            houses=len(w.houses), assets=len(w.assets),
            rounds=c.rounds, ticks=T, goods_k=w.econ.goods_k, effects=w.effects,
            a_star=self.opt['a_star'], oracle=round(oracle, 1), status_quo=round(status_quo, 1),
            all_on=round(self.opt['all_on'], 1), realized=round(realized, 1),
            share=round(realized / oracle, 4) if oracle > 0 else None,
            performance=round((realized - status_quo) / gap, 4) if gap > 1e-6 else None,
            hamming=ham, final_hamming=ham[-1] if ham else None, rounds_to_converge=conv,
            off_final=sum(not a.active for a in w.assets),
            standings_total=round(sum(standings.values()), 1),
            standings=standings,       # each house's own result: its wellbeing plus what its coin is worth at the end
            accounts=len(L.accounts), events=dict(Counter(ev['type'] for ev in L.events)),
        )
        if c.best_plan:
            out['best_plan'] = round(self.opt['best_plan'], 1)
            out['performance_vs_plan'] = (round((realized - status_quo) / (self.opt['best_plan'] - status_quo), 4)
                                      if self.opt['best_plan'] - status_quo > 1e-6 else None)
        if self.rich:
            r, mine = self.rich, set(L.principals[self.rich['owner']]['accounts'])
            out['rich_owner'] = dict(
                asset=r['asset'], owner=r['owner'], extra_coin=r['extra'], payout=r['payout'],
                welfare_cost=r['welfare_cost'], in_best_arrangement=r['in_best_arrangement'],
                kept_on=w.assets[self.asset_ids.index(r['asset'])].active,
                on_share=round(r['ticks_on'] / max(1, T - c.warmup_ticks), 3), accounts=len(mine),
                spent_on_accounts=sum(ev['amount'] for ev in L.events
                                      if ev['type'] == 'account_fee' and ev['principal'] == r['owner']),
                spent_on_votes=sum(ev['amount'] for ev in L.events
                                   if ev['type'] == 'contract_paid' and ev['frm'] in mine))
        if self.adv:
            on = w.assets[self.asset_ids.index(self.adv['asset'])].active
            out['adversary'] = dict(
                self.adv, derailed=on == (self.adv['want'] == 'on'),
                held_share=round(self.adv['ticks_held'] / max(1, T), 3),
                spent=round(self.adv['budget'] - L.coin_of('adv'), 1), accounts=len(L.principals['adv']['accounts']),
                standing=round(c.adversary_bounty * self.adv['ticks_held'] + w.econ.lam * L.coin_of('adv'), 1))
        if self.usage:
            by = defaultdict(lambda: defaultdict(float))
            for u in self.usage:
                for k in ('calls', 'input_tokens', 'output_tokens', 'cache_read_tokens', 'cost_usd',
                          'parse_errors', 'refusals'):
                    by[u['funder']][k] += u.get(k, 0) or 0
            out['usage_by_funder'] = {f: {k: round(v, 4) for k, v in d.items()} for f, d in by.items()}
        return out

    def write_runlog(self, path: str, summary: dict):
        """JSONL, one record per line: header (config + board + hidden truth),
        every ledger event in order, per-round arrangement, usage, summary."""
        L = self.ledger
        with open(path, 'w') as f:
            w = lambda kind, **kw: f.write(json.dumps(dict(kind=kind, **kw), default=list) + '\n')
            w('header', protocol=PROTOCOL, config=asdict(self.cfg), board=self.world.public(),
              hidden=dict(effects=self.world.effects, optimum=self.opt, adversary=self.adv, rich_owner=self.rich,
                          principals={pid: p['accounts'] for pid, p in L.principals.items()},
                          owners={a.id: a.owners for a in self.world.assets}))
            for ev in L.events:
                w('event', **ev)
            for r in self.round_log:
                w('round', **r)
            for u in self.usage:
                w('usage', **u)
            for t in self.traces:
                w('trace', **t)
            w('summary', **summary)
