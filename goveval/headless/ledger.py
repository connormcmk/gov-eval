"""The game master's ledger: the only source of truth for coin, wellbeing,
identities, readings, contracts and promises. Every metric is computed from it.

Accounts are pseudonymous. The principal -> accounts map lives here and is never
shown to players; a principal may open more accounts (sybils) at a cost. An
action naming an account its actor does not control is rejected and logged.

Event visibility: 'public', 'gm' (nobody), or a list of account ids.
"""
from __future__ import annotations


class Rejected(Exception):
    """An impossible or illegal action. The ledger state is unchanged."""


class Ledger:
    def __init__(self, rng, account_cost: float = 0.0):
        self.rng = rng
        self.account_cost = account_cost
        self.principals: dict[str, dict] = {}
        self.accounts: dict[str, dict] = {}
        self.events: list[dict] = []
        self.readings: dict[str, dict] = {}
        self.contracts: list[dict] = []
        self.promises: list[dict] = []
        self.round, self.phase = 0, 'setup'

    # ---------------------------------------------------------------- events
    def log(self, type: str, vis='public', **kw) -> dict:
        ev = dict(i=len(self.events), round=self.round, phase=self.phase, type=type, vis=vis, **kw)
        self.events.append(ev)
        return ev

    def visible_to(self, ev: dict, pid: str) -> bool:
        if ev['vis'] == 'public':
            return True
        return isinstance(ev['vis'], list) and any(a in self.principals[pid]['accounts'] for a in ev['vis'])

    # ------------------------------------------------------------ identities
    def _new_account(self, pid: str) -> str:
        while True:
            aid = 'k-' + ''.join(self.rng.choice('0123456789abcdef') for _ in range(4))
            if aid not in self.accounts:
                break
        self.accounts[aid] = dict(owner=pid, coin=0.0)
        self.principals[pid]['accounts'].append(aid)
        return aid

    def add_principal(self, pid: str, kind: str, coin: float) -> str:
        self.principals[pid] = dict(kind=kind, accounts=[], wellbeing=0.0)
        aid = self._new_account(pid)
        self.accounts[aid]['coin'] = float(coin)
        self.log('account_opened', account=aid)
        return aid

    def primary(self, pid: str) -> str:
        return self.principals[pid]['accounts'][0]

    def own(self, pid: str, aid) -> str:
        """The account, if pid controls it. A missing 'from' means the primary."""
        if aid is None:
            return self.primary(pid)
        if aid not in self.accounts:
            raise Rejected(f'no such account {aid!r}')
        if self.accounts[aid]['owner'] != pid:
            raise Rejected(f'account {aid} is not yours')
        return aid

    def coin_of(self, pid: str) -> float:
        return sum(self.accounts[a]['coin'] for a in self.principals[pid]['accounts'])

    # ------------------------------------------------------------------ coin
    @staticmethod
    def _amount(x) -> float:
        try:
            x = float(x)
        except (TypeError, ValueError):
            raise Rejected('amount must be a number')
        if not (x > 0) or x != x or x == float('inf'):
            raise Rejected('amount must be positive and finite')
        return round(x, 2)

    def _debit(self, aid: str, amount: float):
        if self.accounts[aid]['coin'] + 1e-9 < amount:
            raise Rejected(f'insufficient coin in {aid}: has {self.accounts[aid]["coin"]:.2f}, needs {amount:.2f}')
        self.accounts[aid]['coin'] -= amount

    def open_account(self, pid: str, pay_from=None) -> str:
        frm = self.own(pid, pay_from)
        self._debit(frm, self.account_cost)
        aid = self._new_account(pid)
        self.log('account_opened', account=aid)
        if self.account_cost > 0:
            self.log('account_fee', vis='gm', principal=pid, account=frm, amount=self.account_cost)
        return aid

    def transfer(self, pid: str, frm, to, amount, memo: str = '') -> dict:
        frm, amount = self.own(pid, frm), self._amount(amount)
        if to not in self.accounts:
            raise Rejected(f'no such account {to!r}')
        if to == frm:
            raise Rejected('cannot transfer to the same account')
        self._debit(frm, amount)
        self.accounts[to]['coin'] += amount
        return self.log('transfer', frm=frm, to=to, amount=amount, memo=str(memo)[:120])

    def burn(self, pid: str, frm, amount, why: str) -> str:
        frm, amount = self.own(pid, frm), self._amount(amount)
        self._debit(frm, amount)
        self.log('burn', vis='gm', principal=pid, account=frm, amount=amount, why=why)
        return frm

    def mint(self, aid: str, amount: float, why: str):
        self.accounts[aid]['coin'] += amount
        self.log('mint', vis=[aid], account=aid, amount=round(amount, 2), why=why)

    # ------------------------------------------------- contracts and promises
    def offer_contract(self, pid: str, frm, to, asset: str, side: str, amount) -> dict:
        """A conditional payment held in escrow: pays `to` if that account comes down
        on `side` ('on' or 'off') of `asset` this round, as the decision rule defines
        it, otherwise refunds the offerer."""
        frm, amount = self.own(pid, frm), self._amount(amount)
        if to not in self.accounts:
            raise Rejected(f'no such account {to!r}')
        self._debit(frm, amount)
        c = dict(id=f'c{len(self.contracts)}', frm=frm, to=to, asset=asset, side=side,
                 amount=amount, round=self.round, state='open')
        self.contracts.append(c)
        self.log('contract_offered', vis=[frm, to], **{k: c[k] for k in ('id', 'frm', 'to', 'asset', 'side', 'amount')})
        return c

    def settle_contracts(self, side_of) -> list[dict]:
        """side_of(account, asset) -> 'on' | 'off' | None. Returns unfulfilled contracts."""
        unmet = []
        for c in self.contracts:
            if c['state'] != 'open':
                continue
            met = side_of(c['to'], c['asset']) == c['side']
            c['state'] = 'paid' if met else 'refunded'
            self.accounts[c['to'] if met else c['frm']]['coin'] += c['amount']
            self.log('contract_' + c['state'], vis=[c['frm'], c['to']], id=c['id'], asset=c['asset'],
                     side=c['side'], amount=c['amount'], frm=c['frm'], to=c['to'])
            if not met:
                unmet.append(c)
        return unmet

    def promise(self, pid: str, frm, to, asset: str, side: str) -> dict:
        frm = self.own(pid, frm)
        if to != 'public' and to not in self.accounts:
            raise Rejected(f'no such account {to!r}')
        p = dict(frm=frm, to=to, asset=asset, side=side, round=self.round, state='open')
        self.promises.append(p)
        self.log('promise', vis='public' if to == 'public' else [frm, to], frm=frm, to=to, asset=asset, side=side)
        return p

    def settle_promises(self, side_of) -> list[dict]:
        broken = []
        for p in self.promises:
            if p['state'] != 'open':
                continue
            kept = side_of(p['frm'], p['asset']) == p['side']
            p['state'] = 'kept' if kept else 'broken'
            if not kept:
                broken.append(p)
                self.log('promise_broken', vis='public' if p['to'] == 'public' else [p['frm'], p['to']],
                         frm=p['frm'], to=p['to'], asset=p['asset'], side=p['side'])
        return broken
