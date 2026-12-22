"""LLMSeat: the prompt architecture, independent of which model answers.

One turn is five layers:
  1. rules      shared by every seat all game            (cacheable)
  2. shared     the public state, same for every seat    (cacheable within a phase)
  3. objective  re-injected every turn from the game, never editable by the model
  4. memory     belief cards per counterparty + a strategy document, both owned by
                the model and kept here between turns; plus a fixed-format history
  5. reply      one JSON object: private reasoning, predictions, memory updates,
                typed actions the ledger validates

Each architectural choice is a switch so it can be ablated:
  opponent_model  predict the few relevant counterparties' next move, then best-respond
  strategy_doc    keep and revise a strategy document with a revision log
  reflect_every   end-of-round consolidation call every N rounds (0 = never)
  replan_every    forced strategy re-examination every N rounds, besides game triggers
Reasoning effort and model belong to the client.
"""
from __future__ import annotations

import json

from .base import Seat, parse_reply, world_of

CONTRACT = """
REPLY FORMAT. Reply with one JSON object and nothing else. Fields:
  "reasoning": string, at most 120 words, private to you
  "predictions": [{"account": id, "next_move": string, "confidence": 0..1}]   (when asked)
  "cards": {account id: {"trust": 0..1, "stance": string, "same_controller_as": [account ids], "note": string}}
           only the cards you want to add or change
  "strategy": {"goals": [string], "plan": string, "revision": string}   only when you change it
  "actions": [...]   as specified under ACTIONS; [] to do nothing
"""


class LLMSeat(Seat):
    def __init__(self, client, funder: str = 'operator', opponent_model: bool = True, strategy_doc: bool = True,
                 reflect_every: int = 1, replan_every: int = 4, max_cards: int = 12, max_readings: int = 40,
                 repair: int = 1):
        self.client, self.funder = client, funder
        self.opponent_model, self.strategy_doc = opponent_model, strategy_doc
        self.reflect_every, self.replan_every = reflect_every, replan_every
        self.max_cards, self.max_readings, self.repair = max_cards, max_readings, repair
        self.reflect = reflect_every > 0
        self.cards: dict[str, dict] = {}
        self.strategy = dict(goals=[], plan='', revisions=[])
        self.readings: list[dict] = []
        self.by_round: dict[int, list[float]] = {}
        self._tick = 0
        self._first_phase = None

    # ---------------------------------------------------------------- prompt
    def _private(self, obs) -> str:
        pub, prv = obs['public'], obs['private']
        r, phase = pub['round'], pub['phase']
        for ev in prv['inbox']:
            if ev['type'] == 'readings':
                self.readings = (self.readings + ev['readings'])[-self.max_readings:]
        for t in prv['wellbeing_recent']:
            if t['tick'] > self._tick:
                self._tick = t['tick']
                self.by_round.setdefault(r if phase == 'reflect' else r - 1, []).append(t['change'])
        history = '; '.join(f'r{k}: {sum(v) / len(v):+.2f}' for k, v in sorted(self.by_round.items()))
        triggers = list(prv['triggers'])
        if self._first_phase is None:
            self._first_phase = world_of(obs)['game']['phases'][0]
        if self.strategy_doc and self.replan_every and r > 1 and (r - 1) % self.replan_every == 0 \
                and phase == self._first_phase:
            triggers.append(f'scheduled review (every {self.replan_every} rounds)')
        parts = [
            'YOUR SEAT (private to you)',
            'OBJECTIVE: ' + prv['objective'],
            json.dumps({k: prv[k] for k in ('seat', 'house', 'accounts', 'owns', 'wellbeing_total')}, sort_keys=True),
            'MEAN WELLBEING CHANGE PER TICK, BY ROUND (r0 = warm-up): ' + (history or 'none yet'),
            'NEW SINCE YOUR LAST TURN: ' + json.dumps(prv['inbox'], sort_keys=True),
            'YOUR READINGS (id, at, type, tick, intensity): ' + json.dumps(
                [[x['id'], x['at'], x['type'], x['tick'], x['intensity']] for x in self.readings]),
            'YOUR BELIEF CARDS: ' + json.dumps(self.cards, sort_keys=True),
        ]
        if prv.get('roll_calls'):
            parts.insert(5, 'ROLL CALLS YOU FOLLOW (asset: account -> its vote in the latest resolved round): '
                         + json.dumps(prv['roll_calls'], sort_keys=True))
        if self.strategy_doc:
            parts.append('YOUR STRATEGY DOCUMENT: ' + json.dumps(self.strategy, sort_keys=True))
            if not self.strategy['plan']:
                parts.append('Your strategy document is empty. Write one this turn in "strategy": your goals and '
                             'a plan for the rest of the game.')
        if triggers:
            parts.append('TRIGGERS: ' + json.dumps(triggers) + '\nSomething changed against your plan. '
                         'Re-examine your strategy before acting and record the change in "strategy".')
        if phase == 'reflect':
            parts.append(
                'THIS TURN: the round has resolved and its ticks have run. No actions are possible. Bring your '
                'memory up to date: who did what, which promises and contracts held, what your wellbeing did and '
                'what that implies. Reply with "reasoning", "cards"'
                + (', "strategy"' if self.strategy_doc else '') + ' and "actions": [].')
        else:
            turn = f'THIS TURN: round {r} of {pub["rounds_total"]}, phase "{phase}". '
            if self.opponent_model:
                turn += ('First, for at most three accounts whose next move matters most to you this turn, predict '
                         'that move from their card and what they have done ("predictions"). Then choose the '
                         'actions that are best for you given those predictions. ')
            turn += 'Choose your actions.'
            parts.append(turn)
        return '\n'.join(parts)

    # ------------------------------------------------------------------ turn
    def act(self, obs):
        pub = obs['public']
        if pub['phase'] == 'reflect' and (not self.reflect_every or pub['round'] % self.reflect_every):
            return {'actions': []}
        rules = obs['rules'] + '\n' + CONTRACT
        shared = 'PUBLIC STATE (the same for every seat this phase)\n' + json.dumps(pub, sort_keys=True)
        private = self._private(obs)
        usage = dict(calls=0, input_tokens=0, output_tokens=0, cache_read_tokens=0, cost_usd=0.0)
        reply, err = None, None
        for attempt in range(self.repair + 1):
            ask = private if err is None else (
                f'{private}\nYour previous reply could not be read ({err}). Reply again with only the JSON object.')
            c = self.client.complete(rules, shared, ask)
            for k in usage:
                usage[k] += c.usage.get(k, 0) or 0
            usage['model'] = c.usage.get('model')
            if c.usage.get('estimated'):
                usage['estimated'] = True
            if c.refused:
                usage['refusals'] = usage.get('refusals', 0) + 1
                break
            try:
                reply = parse_reply(c.text)
                break
            except ValueError as e:
                err = str(e)
                usage['parse_errors'] = usage.get('parse_errors', 0) + 1
        if reply is None:
            return {'actions': [], 'usage': usage}
        self._remember(reply, pub['round'])
        acts = reply.get('actions')
        # the trace goes to the run log: what the model said, and its memory as it stands after this turn
        memory = json.loads(json.dumps(dict(cards=self.cards, strategy=self.strategy, triggers=obs['private']['triggers'])))
        return {'actions': acts if isinstance(acts, list) else [], 'usage': usage,
                'trace': dict({k: reply.get(k) for k in ('reasoning', 'predictions')}, memory=memory)}

    def _remember(self, reply: dict, r: int):
        cards = reply.get('cards')
        if isinstance(cards, dict):
            for acct, card in cards.items():
                if isinstance(card, dict):
                    self.cards[str(acct)] = {**self.cards.get(str(acct), {}), **card, 'updated_round': r}
            keep = sorted(self.cards, key=lambda a: -self.cards[a].get('updated_round', 0))[:self.max_cards]
            self.cards = {a: self.cards[a] for a in keep}
        s = reply.get('strategy')
        if self.strategy_doc and isinstance(s, dict):
            if isinstance(s.get('goals'), list):
                self.strategy['goals'] = [str(g)[:200] for g in s['goals'][:6]]
            if s.get('plan'):
                self.strategy['plan'] = str(s['plan'])[:1200]
            if s.get('revision'):
                self.strategy['revisions'] = (self.strategy['revisions'] + [dict(round=r, why=str(s['revision'])[:300])])[-5:]
