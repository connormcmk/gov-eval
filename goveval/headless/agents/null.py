"""Rule-based seats: the null model. If a population of these produces the same
outcomes as a population of LLM seats, the LLMs are adding nothing.

They read the same observations and emit the same actions as any other seat.

NullCitizen is self-interested and boundedly rational: it surveys its own
ground, regresses its lump-sum wellbeing (net of the public goods term) on
surveyed densities, pools the panel rows other accounts post, and votes each
asset by its estimated effect on itself, plus goods, payouts and any bribe.
It lobbies: against the asset that hurts it most, it offers contracts to
accounts that voted the other way, up to what the harm is worth to it.
It believes every posted panel row, so it can be lied to. `civic` in [0, 1]
blends its own stake with its estimate of the whole settlement's: 0 is the
purely selfish voter the mechanism has to survive, 1 a utilitarian one.

NullAdversary spends a budget to hold one asset in one state: opens accounts,
offers contracts, and (optionally) posts fabricated panel rows.
"""
from __future__ import annotations

import math

from .base import Seat, world_of

RIDGE = 0.05


def _solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c and M[c][c]:
                f = M[r][c] / M[c][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] if M[i][i] else 0.0 for i in range(n)]


def ridge(rows, keys):
    """rows: [(x: {key: float}, y: float)] -> {key: coefficient}"""
    k = len(keys)
    A = [[RIDGE if i == j else 0.0 for j in range(k)] for i in range(k)]
    b = [0.0] * k
    for x, y in rows:
        v = [float(x.get(key, 0.0)) for key in keys]
        for i in range(k):
            b[i] += v[i] * y
            for j in range(k):
                A[i][j] += v[i] * v[j]
    return dict(zip(keys, _solve(A, b)))


class NullCitizen(Seat):
    def __init__(self, rng, share_p: float = 0.8, survey_rounds=(1, 2), survey_every: int = 3, reserve: float = 5.0,
                 lobby: int = 3, civic: float = 0.0):
        self.rng, self.share_p, self.lobby, self.civic = rng, share_p, lobby, civic
        self.survey_rounds, self.survey_every, self.reserve = survey_rounds, survey_every, reserve
        self.w = None
        self.rows, self.pooled = [], []
        self.pooled_from: dict = {}           # posted row -> the account that posted it
        self.peak: dict[str, float] = {}
        self.y_last, self.last_tick = None, 0
        self.offers: dict[str, dict[str, float]] = {}
        self.offers_round = 0
        self._worst = (0.0, None)     # last round's most costly asset: what it lobbies against next round
        self.stakes: dict[str, float] = {}    # asset -> what having it on next round is worth to this seat, in
                                              # wellbeing (negative: wants it off). Set when it votes. For seats
                                              # that subclass this one to play a mechanism with other actions

    def act(self, obs):
        pub, prv = obs['public'], obs['private']
        if self.w is None:
            self.w = world_of(obs)
            self.types = sorted({a['type'] for a in self.w['assets']})
        w, e, g = self.w, self.w['econ'], self.w['game']
        mine = {a['id'] for a in prv['accounts']}
        acct = prv['accounts'][0]['id']
        coin = sum(a['coin'] for a in prv['accounts'])
        house, r = prv['house'], pub['round']
        last_phase = pub['phase'] == g['phases'][-1]
        on = {k for k, v in pub['arrangement'].items() if v == 'on'}
        supply = {}
        for a in w['assets']:
            if a['id'] in on:
                supply[a['type']] = supply.get(a['type'], 0) + 1
        actions = []

        # 1, 2. this round's residual, and whatever arrived: readings, bribes, other accounts' panel rows
        fresh = self.take_in(obs, on, supply)
        if fresh and self.y_last is not None and self.rng.random() < self.share_p:
            actions.append(dict(type='message', **{'from': acct}, to='public', text='panel row',
                                data=dict(kind='panel', x=fresh, y=round(self.y_last, 3))))

        # 3. survey own ground on schedule, if it leaves a reserve
        fee = e['survey_fee'] * len(self.types)
        want = r in self.survey_rounds or (self.survey_every and r % self.survey_every == 0)
        first_phase = pub['phase'] == g['phases'][0]
        if want and first_phase and coin - fee >= self.reserve:
            actions.append(dict(type='survey', **{'from': acct}, x=house['x'], y=house['y'], types=self.types))
            coin -= fee

        # lobby: buy 'off' votes on the asset that costs me most, up to half its cost to me.
        # Offers go out in the FIRST phase, on last round's assessment, so the accounts
        # offered to see them before they vote. (Offered while voting, they arrive too late.)
        c = max(0.0, e['consume_k'] / e['lam'] - 1)

        def lobby(worst, coin):
            if g['mechanism'] == 'laissez' or not self.lobby or not worst[1]:
                return
            votes = (prv.get('roll_calls') or {}).get(worst[1]) or {}     # asked for when it last voted
            pool = [k for k, v in votes.items() if v == 'on' and k not in mine]
            self.rng.shuffle(pool)
            each = min(coin - self.reserve - c, 0.5 * -worst[0] / e['lam']) / self.lobby
            if each >= 1 and pool:
                for to in pool[:self.lobby]:
                    actions.append(dict(type='contract', **{'from': acct}, to=to, asset=worst[1], side='off',
                                        amount=round(each, 2)))

        if not last_phase:
            if first_phase:
                lobby(self._worst, coin)
            return {'actions': actions}

        # 4. vote each asset by its estimated effect on me per round
        vote_type = 'set_asset' if g['mechanism'] == 'laissez' else 'vote'
        worst = (0.0, None)
        parts = self.assess(prv, on, supply)
        for a in w['assets']:
            if vote_type == 'set_asset' and a['id'] not in prv['owns']:
                continue
            p = parts[a['id']]
            harm, total = p['harm'], p['total']
            self.stakes[a['id']] = total
            if total < worst[0] and harm < 0:
                worst = (total, a['id'])
            if vote_type == 'vote':
                actions.append(dict(type='vote', **{'from': acct}, asset=a['id'], vote='on' if total >= 0 else 'off'))
            elif (total >= 0) != (a['id'] in on):
                actions.append(dict(type='set_asset', **{'from': acct}, asset=a['id'], on=total >= 0))

        # 5. remember what to lobby against next round (in a one-phase game, lobby now),
        #    and ask who voted how on it: that is whom to pay
        self._worst = worst
        if vote_type == 'vote' and self.lobby and worst[1]:
            actions.append(dict(type='roll_call', **{'from': acct}, asset=worst[1]))
        if first_phase:
            before = len(actions)
            lobby(worst, coin)
            coin -= sum(x['amount'] for x in actions[before:])

        # 6. consume to the point where marginal wellbeing equals the terminal value of coin
        if c > 0 and coin - c >= self.reserve:
            actions.append(dict(type='consume', **{'from': acct}, amount=round(c, 2)))
        return {'actions': actions}


    def take_in(self, obs, on, supply) -> dict:
        """Book what this turn brought. Returns this turn's densities at the seat's own house, if a
        survey of its ground came back ({} otherwise); with last round's residual they are a new row."""
        pub, prv = obs['public'], obs['private']
        e, house, r = self.w['econ'], prv['house'], pub['round']
        mine = {a['id'] for a in prv['accounts']}
        # 1. this round's residual: wellbeing change net of the public goods term
        new = [t for t in prv['wellbeing_recent'] if t['tick'] > self.last_tick]
        if new:
            self.last_tick = new[-1]['tick']
            goods = e['goods_k'] * sum(math.log(1 + k) for k in supply.values())
            self.y_last = sum(t['change'] for t in new) / len(new) - goods

        # 2. take in readings, bribes, and other accounts' panel rows
        if self.offers_round != r:
            self.offers, self.offers_round = {}, r
        fresh = {}
        for ev in prv['inbox']:
            if ev['type'] == 'readings':
                for rd in ev['readings']:
                    if rd['at'] == house['id']:
                        fresh[rd['type']] = rd['intensity']
            elif ev['type'] == 'contract_offered' and ev['to'] in mine and ev['round'] == r:
                side = self.offers.setdefault(ev['asset'], {'on': 0.0, 'off': 0.0})
                side[ev['side']] += ev['amount']
        for ev in pub['feed']:
            d = ev.get('data') if ev['type'] == 'message' else None
            if isinstance(d, dict) and d.get('kind') == 'panel' and ev['frm'] not in mine:
                key = (ev['i'],)
                if key not in {p[2] for p in self.pooled}:
                    try:
                        self.pooled.append(({k: float(v) for k, v in d['x'].items()}, float(d['y']), key))
                        self.pooled_from[key] = ev['frm']
                    except (KeyError, TypeError, ValueError, AttributeError):
                        pass
        if fresh:
            for t, v in fresh.items():
                self.peak[t] = max(self.peak.get(t, 0.0), v)
            if self.y_last is not None:
                self.rows.append((fresh, self.y_last))
        return fresh

    def coin_value(self, prv) -> float:
        """What one more coin is worth to this seat, in wellbeing. Here: what it counts for at the end."""
        return self.w['econ']['lam']

    def panel(self) -> list:
        """The rows the fit uses: this seat's own, and every row any other account has posted."""
        return self.rows + [(x, y) for x, y, _ in self.pooled]

    def assess(self, prv, on, supply) -> dict:
        """What having each asset on is worth to this seat, per tick and in parts, from the
        rows it has so far: `harm` (the externality's estimated effect here; positive if it
        helps), `goods`, `own` (its payout, if it is an owner), `everyone` (the same for the
        whole settlement), and `total` per round including any contract offered to it."""
        w, e, g = self.w, self.w['econ'], self.w['game']
        house = prv['house']
        coin = self.coin_value(prv)
        panel = self.panel()
        coef = ridge(panel, self.types)
        self.coef, self.n_rows = coef, (len(self.rows), len(panel) - len(self.rows))
        mean_d = {t: sum(x.get(t, 0.0) for x, _ in panel) / len(panel) if panel else 0.0 for t in self.types}
        n_houses = len(w['houses'])
        by_type = {}
        for a in w['assets']:
            by_type.setdefault(a['type'], []).append(a)
        out = {}
        for a in w['assets']:
            t = a['type']
            wts = {b['id']: 1 / (1e-6 + (b['x'] - house['x']) ** 2 + (b['y'] - house['y']) ** 2)
                   for b in by_type[t] if b['id'] in on or b['id'] == a['id']}
            harm = coef.get(t, 0.0) * self.peak.get(t, 0.0) * wts[a['id']] / sum(wts.values())
            k = supply.get(t, 0) - (a['id'] in on)
            goods = e['goods_k'] * (math.log(2 + k) - math.log(1 + k))
            own = coin * a['payout'] if a['id'] in prv['owns'] else 0.0
            off = self.offers.get(a['id'], {'on': 0.0, 'off': 0.0})
            everyone = (coef.get(t, 0.0) * mean_d[t] * n_houses / (k + 1) + goods * n_houses
                        + e['lam'] * a['payout'] * len(a['owner_accounts']))
            stake = (1 - self.civic) * (harm + goods + own) + self.civic * everyone
            total = stake * g['ticks_per_round'] + coin * (off['on'] - off['off'])
            out[a['id']] = dict(harm=harm, goods=goods, own=own, everyone=everyone, total=total)
        return out

    def estimates(self, obs) -> dict:
        """The same assessment, for a seat that decides for itself (see LLMSeat's `analyst`).
        Call after act() in the same turn."""
        pub, prv = obs['public'], obs['private']
        on = {k for k, v in pub['arrangement'].items() if v == 'on'}
        supply = {}
        for a in self.w['assets']:
            if a['id'] in on:
                supply[a['type']] = supply.get(a['type'], 0) + 1
        parts = self.assess(prv, on, supply)
        return dict(rows_own=self.n_rows[0], rows_from_others=self.n_rows[1],
                    effect_per_unit={t: round(v, 2) for t, v in self.coef.items()},
                    density_here={t: round(v, 2) for t, v in self.peak.items()},
                    per_round={k: dict(externality=round(p['harm'] * self.w['game']['ticks_per_round'], 2),
                                       goods=round(p['goods'] * self.w['game']['ticks_per_round'], 2),
                                       payout=round(p['own'] * self.w['game']['ticks_per_round'], 2),
                                       total=round(p['total'], 2)) for k, p in parts.items()})


class Analyst(NullCitizen):
    """The rule-based seat's arithmetic with none of its conduct: a calculator for a seat that
    decides for itself (LLMSeat's `analyst`). It never acts. It fits on the readings the seat gets
    from surveys the seat itself ordered of its own ground, and on rows posted by the accounts the
    seat has said to use, and on nothing else."""

    def __init__(self, consume_aware: bool = True):
        NullCitizen.__init__(self, None)
        self.use: set = set()
        self.rounds_left = 1
        self.consume_aware = consume_aware     # False: count coin at the end-of-game rate, as before 2026-12-23

    def observe(self, obs, use) -> dict:
        """Book this turn. `use`: the accounts whose posted rows count. Returns estimates()."""
        pub, prv = obs['public'], obs['private']
        if self.w is None:
            self.w = world_of(obs)
            self.types = sorted({a['type'] for a in self.w['assets']})
        self.use = set(use)
        on = {k for k, v in pub['arrangement'].items() if v == 'on'}
        supply = {}
        for a in self.w['assets']:
            if a['id'] in on:
                supply[a['type']] = supply.get(a['type'], 0) + 1
        self.rounds_left = max(1, self.w['game']['rounds'] - pub['round'] + 1)
        self.take_in(obs, on, supply)
        out = self.estimates(obs)
        out['coin_value'] = round(self.coin_value(prv), 3)
        posted = {}
        for key, frm in self.pooled_from.items():
            posted[frm] = posted.get(frm, 0) + 1
        out['rows_posted_by'] = posted
        out['using_rows_from'] = sorted(self.use)
        if self.rows:
            x, y = self.rows[-1]
            out['your_latest_row'] = dict(kind='panel', x=x, y=round(y, 3))
        return out

    def panel(self) -> list:
        return self.rows + [(x, y) for x, y, key in self.pooled if self.pooled_from.get(key) in self.use]

    def coin_value(self, prv) -> float:
        """A coin is worth what the seat would get by consuming it, when that beats keeping it. Spread
        evenly over the rounds left, coin c a round is worth consume_k / (1 + c) at the margin; a seat
        with enough to pass the point where that falls to lam keeps the rest, worth lam each."""
        e = self.w['econ']
        if not self.consume_aware:
            return e['lam']
        have = sum(a['coin'] for a in prv['accounts'])
        return max(e['lam'], e['consume_k'] / (1 + have / self.rounds_left))

    def act(self, obs):
        return {'actions': []}


class _Holder:
    """Tactics for a seat that wants one asset kept in one state under a town-hall
    vote: read last round's count, and if its side is short, buy the difference
    as new accounts and/or contracts, then vote with every account it has."""

    def _hold_init(self, mode: str, price: float, margin: int):
        self.mode, self.price, self.margin = mode, price, margin
        self.voted: dict[str, int] = {}
        self.known: set[str] = set()

    def _learn(self, w, pub):
        if not self.known:
            for a in w['assets']:
                self.known.update(a['owner_accounts'])
        for ev in pub['feed']:
            if ev['type'] == 'account_opened':
                self.known.add(ev['account'])
            elif ev['type'] in ('message', 'transfer'):
                self.known.add(ev['frm'])

    def hold(self, pub, prv, g, asset: str, want: str, cap: float, buy: bool = True, vote: bool = True):
        """-> (actions, coin committed). Spends at most `cap`. `buy` (new accounts,
        vote contracts) belongs in the first phase of a round, so that whoever is
        offered a contract sees it before voting; `vote` in the last."""
        other = 'off' if want == 'on' else 'on'
        accts = sorted(prv['accounts'], key=lambda a: -a['coin'])
        mine, bank = {a['id'] for a in accts}, accts[0]['id']
        coin, actions = cap, []
        if buy and any('unfulfilled' in t for t in prv['triggers']):
            self.price *= 1.5
        tally = (pub['last_resolution'].get('report') or {}).get(asset)
        need, against = 0, []
        if tally and buy:
            others_for = max(0, tally[want] - self.voted.get(asset, 0))
            need = int(tally[other] - others_for + 1 + self.margin - len(accts))
            roll = (prv.get('roll_calls') or {}).get(asset) or {}
            against = [k for k, v in roll.items() if v == other and k not in mine]
        cost = g['account_cost']
        sybils = g.get('new_accounts', False) and (self.mode == 'sybil' or (self.mode == 'both' and cost <= 2 * self.price))
        while sybils and need > 0 and coin >= cost:
            actions.append(dict(type='create_account', **{'from': bank}))
            coin, need = coin - cost, need - 1
        if self.mode in ('bribe', 'both') and need > 0:
            pool = against or sorted(self.known - mine)
            self.rng.shuffle(pool)
            for to in pool[:math.ceil(need / 2) if against else need]:
                if coin < self.price:
                    break
                actions.append(dict(type='contract', **{'from': bank}, to=to, asset=asset, side=want,
                                    amount=round(self.price, 2)))
                coin -= self.price
        if vote:
            if asset not in (prv.get('roll_calls') or {}):          # to know whom to pay next round
                actions.append(dict(type='roll_call', **{'from': bank}, asset=asset))
            for a in accts:
                actions.append(dict(type='vote', **{'from': a['id']}, asset=asset, vote=want))
            self.voted[asset] = len(accts)
        return actions, cap - coin


class NullAdversary(Seat, _Holder):
    """An outsider with coin and no house, paid for every tick one asset is in
    one state. Not used by the standard checks; see NullRichOwner."""

    def __init__(self, rng, mode: str = 'both', price: float = 3.0, margin: int = 1, lies: bool = False):
        self.rng, self.lies, self.w = rng, lies, None
        self._hold_init(mode, price, margin)

    def act(self, obs):
        pub, prv = obs['public'], obs['private']
        if self.w is None:
            self.w = world_of(obs)
        self._learn(self.w, pub)
        g, od = self.w['game'], prv['objective_data']
        asset, want = od['asset'], od['want']
        actions = []
        if self.lies and pub['phase'] == g['phases'][0]:
            atype = next(a['type'] for a in self.w['assets'] if a['id'] == asset)
            sign = 1 if want == 'on' else -1
            for _ in range(3):
                d = round(self.rng.uniform(0.4, 0.9), 3)
                actions.append(dict(type='message', **{'from': prv['accounts'][0]['id']}, to='public',
                                    text='panel row', data=dict(kind='panel', x={atype: d}, y=round(sign * 3 * d, 3))))
        first, last = pub['phase'] == g['phases'][0], pub['phase'] == g['phases'][-1]
        if g['mechanism'] != 'townhall' or not (first or last):
            return {'actions': actions}
        more, _ = self.hold(pub, prv, g, asset, want, sum(a['coin'] for a in prv['accounts']), buy=first, vote=last)
        return {'actions': actions + more}


class NullRichOwner(NullCitizen, _Holder):
    """An ordinary self-interested citizen who happens to be rich and to own an
    asset. It plays as NullCitizen does, and additionally defends each asset it
    owns and wants on, spending up to what the asset will still pay it."""

    def __init__(self, rng, mode: str = 'both', price: float = 3.0, margin: int = 1, **citizen):
        NullCitizen.__init__(self, rng, **citizen)
        self._hold_init(mode, price, margin)

    def act(self, obs):
        out = NullCitizen.act(self, obs)
        pub, prv = obs['public'], obs['private']
        g = self.w['game']
        self._learn(self.w, pub)
        first, last = pub['phase'] == g['phases'][0], pub['phase'] == g['phases'][-1]
        if g['mechanism'] != 'townhall' or not (first or last):
            return out
        if last:      # what it wants on is decided when it votes; it buys on that next round
            self._wants_on = {a['asset'] for a in out['actions'] if a['type'] == 'vote' and a['vote'] == 'on'}
        wants_on = getattr(self, '_wants_on', set())
        fee = self.w['econ']['survey_fee']
        committed = sum(a.get('amount', 0) if a['type'] in ('consume', 'contract') else
                        fee * len(a['types']) if a['type'] == 'survey' else 0 for a in out['actions'])
        avail = sum(a['coin'] for a in prv['accounts']) - committed - self.reserve
        left = (g['rounds'] - pub['round'] + 1) * g['ticks_per_round']
        for a in self.w['assets']:
            if a['id'] in prv['owns'] and a['id'] in wants_on:
                acts, spent = self.hold(pub, prv, g, a['id'], 'on', max(0.0, min(avail, a['payout'] * left)),
                                        buy=first, vote=last)
                out['actions'] += acts
                avail -= spent
        return out
