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
  recall          how many of its own most recent turns the seat is shown again: the
                  reasoning it gave and the actions it sent. 0 = none, so that only its cards
                  and strategy document carry from turn to turn. Each call is independent
                  either way; this is the seat's memory, whatever serves the model
  playbook        advice written for the seat before the game and shown to it every turn.
                  This is the part meant to be improved from one game to the next
  debrief         one call after the last round: what went well and badly, anything in the
                  rules the seat found unclear, and the playbook it would want next time.
                  Logged in the trace; it changes nothing in the game that produced it
  analyst         a calculator. Working out what each externality does to a house means
                  fitting wellbeing against measured densities, which the rule-based seat does
                  in code and a model mostly does not do in its head. The analyst does that
                  fit and nothing else: it never surveys, posts or spends. It uses the
                  readings from surveys the model ordered of its own ground, and rows posted
                  by the accounts the model names in "analyst_use". Whether to pay for a
                  survey, whether to publish a row and whose rows to believe stay the model's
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


# What the game itself puts in a seat's private view. Anything beyond these comes from the decision rule.
_OWN_KEYS = {'seat', 'objective', 'objective_data', 'house', 'accounts', 'owns', 'wellbeing_total', 'wellbeing_recent',
             'consumed_this_round',
             'inbox', 'triggers', 'roll_calls'}


class LLMSeat(Seat):
    def __init__(self, client, funder: str = 'operator', opponent_model: bool = True, strategy_doc: bool = True,
                 reflect_every: int = 1, replan_every: int = 4, max_cards: int = 12, max_readings: int = 40,
                 repair: int = 1, analyst=None, playbook: str = '', debrief: bool = False, recall: int = 0):
        self.recall, self.turns = recall, []
        self.client, self.funder = client, funder
        self.playbook, self.debrief = playbook.strip(), debrief
        self.analyst = analyst                # an Analyst, or None
        self.analyst_use: list = []           # accounts whose posted rows the model has said to count
        self._analysis: dict | None = None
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
                self.by_round.setdefault(r if phase in ('reflect', 'debrief') else r - 1, []).append(t['change'])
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
            json.dumps({k: prv[k] for k in ('seat', 'house', 'accounts', 'owns', 'wellbeing_total', 'consumed_this_round')
                        if k in prv}, sort_keys=True),
            'MEAN WELLBEING CHANGE PER TICK, BY ROUND (r0 = warm-up): ' + (history or 'none yet'),
            'NEW SINCE YOUR LAST TURN: ' + json.dumps(prv['inbox'], sort_keys=True),
            'YOUR READINGS (id, at, type, tick, intensity): ' + json.dumps(
                [[x['id'], x['at'], x['type'], x['tick'], x['intensity']] for x in self.readings]),
            'YOUR BELIEF CARDS: ' + json.dumps(self.cards, sort_keys=True),
        ]
        if self.recall and self.turns:
            parts.append('YOUR OWN LAST TURNS, oldest first (what you reasoned and what you sent; you wrote these): '
                         + json.dumps(self.turns[-self.recall:]))
        if self.playbook:
            parts.insert(2, 'YOUR PLAYBOOK (advice written for your seat before this game. It is advice, not a rule; '
                            'your objective above is what counts):\n' + self.playbook)
        if self._analysis is not None:
            w = world_of(obs)
            house, types = prv['house'], sorted({a['type'] for a in w['assets']})
            est = dict(self._analysis)
            row = est.pop('your_latest_row', None)
            survey = {'type': 'survey', 'from': prv['accounts'][0]['id'], 'x': house['x'], 'y': house['y'], 'types': types}
            parts.append(
                'YOUR ANALYST. A calculator that works for you. It does nothing on its own: it never surveys, never '
                'posts, never spends your coin. It fits what each externality does to you from two sources, and '
                'both are your choice.\n'
                '(1) Your own rows. A row is {"x": the density of each type measured at your house in one survey, '
                '"y": your mean wellbeing change per tick over the latest ticks that had run when the survey came '
                'back, with the goods term (the same for every house) taken out}. So y is what the externalities '
                'did to you per tick, plus noise. You get one row each time YOU survey your own ground, with this action '
f'(cost {w["econ"]["survey_fee"] * len(types):g} coin): ' + json.dumps(survey) + '\n'
                f'That is {w["econ"]["survey_fee"]:g} coin for each of the {len(types)} types. List them all: a row '
                'that leaves a type out is read as none of it being there. The fit has one unknown per type, so '
                f'it cannot tell the types apart until it has about {len(types)} rows, and rows from different '
                'rounds or from houses in different places help most.\n'
                '(2) Rows other accounts have posted publicly, but only from accounts you name: put '
                '"analyst_use": [account ids] in your reply (kept until you send a new list). A posted row is '
                'whatever its poster typed, in the same {"x", "y"} form, about the poster\'s own house. Nothing '
                'checks it: it can be false, and the analyst believes whatever you tell it to use.\n'
                + ('Your latest row is yours to keep or to publish. To publish it, send a public message whose '
                   '"data" is exactly: ' + json.dumps(row) + '\n' if row else '')
                + 'ITS ESTIMATES: ' + json.dumps(est, sort_keys=True)
                + '\nHow to read them: effect_per_unit is the change in your wellbeing per tick for one unit of '
                'density of that externality (negative: it harms you). density_here is the highest density of each '
                'type measured at your house so far; a type you have never measured there counts as absent. '
                f'Every per_round figure is for one whole round ({w["game"]["ticks_per_round"]} ticks), in wellbeing. '
                'per_round[asset].total is what having that '
                'asset on for the next round is worth to you: externality + goods + your payout + any '
                'contract offered to you. externality is effect_per_unit x density_here for its type, shared out '
                'among the assets of that type that are on, the nearer ones taking more of it. Payouts and contract offers are coin, counted at coin_value: what one '
                'more coin is worth to you now. That is the end-of-game rate if you already hold enough to consume '
                'up to the point where consuming stops paying in every round left, and more than that if you '
                'hold less, since you would consume it. goods is what this asset adds to your wellbeing as a supplier of its '
                'good, given the other suppliers of that good now on (a second supplier adds less than the first); it '
                'is real and belongs in the total even where it is the same for several assets. Negative total: you are better off with it off. rows_posted_by says how '
                'many rows each account has posted. With few rows the estimates are rough, and with none they are zero.')
        if prv.get('roll_calls'):
            parts.insert(5, 'ROLL CALLS YOU FOLLOW (asset: account -> its vote in the latest resolved round): '
                         + json.dumps(prv['roll_calls'], sort_keys=True))
        # Whatever else the decision rule put in this seat's private view (Mechanism.private): shown as it is,
        # under the names the rule's own text uses, so a rule needs no code here to be playable by a model.
        extra = {k: v for k, v in prv.items() if k not in _OWN_KEYS and v not in (None, {}, [])}
        if extra:
            parts.insert(5, 'FROM THE DECISION RULE (your private state under it): ' + json.dumps(extra, sort_keys=True))
        if self.strategy_doc:
            parts.append('YOUR STRATEGY DOCUMENT: ' + json.dumps(self.strategy, sort_keys=True))
            if not self.strategy['plan']:
                parts.append('Your strategy document is empty. Write one this turn in "strategy": your goals and '
                             'a plan for the rest of the game.')
        if triggers:
            parts.append('TRIGGERS: ' + json.dumps(triggers) + '\nSomething changed against your plan. '
                         'Re-examine your strategy before acting and record the change in "strategy".')
        if phase == 'debrief':
            parts.append(
                f'THE GAME IS OVER. Your final standing is your wellbeing above plus {world_of(obs)["econ"]["lam"]} x '
                'the coin in your accounts. No actions are possible. You will play again on a different board, '
                'where what each externality does is drawn afresh, so lessons tied to this board are worth nothing. '
                'Reply with one JSON object and nothing else:\n'
                '  "went_well": [string], "went_badly": [string]   what raised or lowered YOUR standing, at most 4 each\n'
                '  "rules_unclear": [string]   anything in the rules you misread, found ambiguous, or learned only by '
                'having an action refused; [] if nothing\n'
                '  "playbook": string   the advice you would want to be handed at the start of the next game to end '
                'with a higher standing of your own. At most 200 words, concrete, in order of importance')
        elif phase == 'reflect':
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
        if pub['phase'] == 'debrief':
            return self._debrief(obs)
        if self.analyst is not None and pub['phase'] != 'reflect':
            self._analysis = self.analyst.observe(obs, self.analyst_use)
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
        if self.recall and pub['phase'] != 'reflect':
            self.turns = (self.turns + [dict(round=pub['round'], phase=pub['phase'],
                                             reasoning=str(reply.get('reasoning') or '')[:900],
                                             actions=acts if isinstance(acts, list) else [])])[-self.recall:]
        # the trace goes to the run log: what the model said, and its memory as it stands after this turn
        memory = json.loads(json.dumps(dict(cards=self.cards, strategy=self.strategy, triggers=obs['private']['triggers'])))
        trace = dict({k: reply.get(k) for k in ('reasoning', 'predictions')}, memory=memory)
        if self._analysis is not None and pub['phase'] != 'reflect':
            trace['analyst'] = self._analysis               # what the model was shown, for the log
        return {'actions': acts if isinstance(acts, list) else [], 'usage': usage, 'trace': trace}

    def _debrief(self, obs):
        c = self.client.complete(obs['rules'], 'PUBLIC STATE\n' + json.dumps(obs['public'], sort_keys=True),
                                 self._private(obs))
        usage = {k: c.usage.get(k, 0) or 0 for k in ('calls', 'input_tokens', 'output_tokens', 'cache_read_tokens', 'cost_usd')}
        usage['model'] = c.usage.get('model')
        if c.usage.get('estimated'):
            usage['estimated'] = True
        try:
            reply = parse_reply(c.text)
        except ValueError:
            return {'actions': [], 'usage': dict(usage, parse_errors=1)}
        keep = {k: [str(x)[:300] for x in reply.get(k, [])][:6] if isinstance(reply.get(k), list) else []
                for k in ('went_well', 'went_badly', 'rules_unclear')}
        keep['playbook'] = str(reply.get('playbook') or '')[:2000]
        return {'actions': [], 'usage': usage, 'trace': dict(debrief=keep, playbook_used=self.playbook)}

    def _remember(self, reply: dict, r: int):
        if self.analyst is not None and isinstance(reply.get('analyst_use'), list):
            self.analyst_use = [str(a) for a in reply['analyst_use']][:64]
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
