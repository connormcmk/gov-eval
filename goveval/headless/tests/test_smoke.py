"""Smoke tests: the ledger matches every action, impossible actions are
rejected, the optimum is exact, runs are reproducible, and each seat kind
round-trips. Run: python3 -m unittest goveval.headless.tests.test_smoke -v
"""
import itertools
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest

from goveval.headless.agents.base import Seat, CommandSeat, MailboxSeat, parse_reply
from goveval.headless.agents.clients import ScriptedLLM, MailboxLLM
from goveval.headless.agents.llm import LLMSeat
from goveval.headless.agents.null import NullCitizen, NullAdversary
from goveval.headless.game import Game, GameConfig
from goveval.headless.mechanisms import TownHall
from goveval.headless.run import make_factory, play
from goveval.headless.world import World, BoardSpec, draw_effects


class Idle(Seat):
    pass


class OpenBook(TownHall):
    """Stands in for a mechanism that lets players open accounts. The council never does."""
    new_accounts = True


def small(seed=3, **kw):
    kw.setdefault('rounds', 3)
    return Game(GameConfig(board=BoardSpec(n_houses=8, n_assets=5, seed=seed), **kw), lambda *a: Idle())


class TestWorld(unittest.TestCase):
    def test_effects_match_sketch(self):
        # seed 77 in board.js: brine beneficial, pollen-light the worst draw
        self.assertEqual(draw_effects(77), {'lumen_spire': -0.21, 'glowgrove': -2.04, 'moss_pens': -1.39,
                                            'geyser_mine': 1.2, 'sporeworks': -1.01})

    def test_optimum_is_exact(self):
        w = World(BoardSpec(n_houses=16, n_assets=8, seed=11, ticks=30))
        ids = [a.id for a in w.assets]
        brute = max(w.policy_welfare([set(c)] * 30)
                    for r in range(len(ids) + 1) for c in itertools.combinations(ids, r))
        self.assertAlmostEqual(w.optimum()['oracle'], brute, places=6)

    def test_schedule_oracle_matches_brute_force(self):
        # every switching plan on the calendar, type by type (types are independent)
        from goveval.headless.world import TYPES
        for seed in (3, 8, 12, 17, 23):
            w = World(BoardSpec(n_houses=14, n_assets=8, seed=seed, ticks=5 + 4 * 5, warmup=5, period=5))
            opt = w.optimum(with_plan=True)
            R, total = 4, 0.0
            for t in TYPES:
                idx = [ai for ai, a in enumerate(w.assets) if a.type == t]
                best = -1e18
                for combo in itertools.product(itertools.product((False, True), repeat=R), repeat=len(idx)):
                    sched = [{w.assets[ai].id for ai in idx}] * 5
                    for r in range(R):
                        sched += [{w.assets[ai].id for ai, c in zip(idx, combo) if c[r]}] * 5
                    best = max(best, w.policy_welfare(sched))
                total += best
            self.assertAlmostEqual(opt['best_plan'], total, places=4, msg=f'seed {seed}')
            self.assertGreaterEqual(opt['best_plan'], opt['oracle'] - 1e-9)

    def test_hold_optimum_is_exact_on_the_calendar(self):
        w = World(BoardSpec(n_houses=14, n_assets=8, seed=5, ticks=25, warmup=5, period=5))
        ids = [a.id for a in w.assets]
        brute = max(w.policy_welfare(w.calendar_schedule(held=set(c)))
                    for r in range(len(ids) + 1) for c in itertools.combinations(ids, r))
        self.assertAlmostEqual(w.optimum()['oracle'], brute, places=6)

    def test_optimum_is_interior(self):
        for seed in (1, 2, 3):
            w = World(BoardSpec(n_houses=30, n_assets=10, seed=seed))
            n = len(w.optimum()['a_star'])
            self.assertTrue(0 < n < 10, f'seed {seed}: A* has {n} of 10 on')

    def test_fields_build_and_fade(self):
        w = World(BoardSpec(n_houses=8, n_assets=5, seed=3))
        a = w.assets[0]
        for _ in range(30):
            w.step()
        peak = w.density_at(a.x, a.y)[a.type]
        self.assertGreater(peak, 0.5)
        a.active = False
        for _ in range(30):
            w.step()
        self.assertLess(w.density_at(a.x, a.y)[a.type], peak * 0.01 + sum(
            1 for b in w.assets if b.type == a.type and b.active))

    def test_switched_off_plume_keeps_its_reach(self):
        w = World(BoardSpec(n_houses=8, n_assets=5, seed=3))
        a = w.assets[0]
        for _ in range(30):
            w.step()
        reach = a.s
        a.active = False
        for _ in range(10):
            w.step()
        self.assertEqual(a.s, reach)            # the front stays; only the strength fades
        self.assertLess(a.m, 0.1)
        # so no switching plan gains more than an end-of-game sliver over holding
        num = den = 0.0
        for seed in range(1, 6):
            o = World(BoardSpec(n_houses=40, n_assets=10, seed=seed, ticks=55, presat=100, warmup=5,
                                period=5)).optimum(with_plan=True)
            num, den = num + o['best_plan'] - o['oracle'], den + o['oracle'] - o['all_on']
        self.assertLess(num / den, 0.02)

    def test_prerun_changes_only_the_plumes(self):
        kw = dict(n_houses=12, n_assets=5, seed=5, goods_k=1.0, ticks=55, warmup=5, period=5)
        a, b = World(BoardSpec(presat=0, **kw)), World(BoardSpec(presat=100, **kw))
        self.assertEqual(b.tick, 0)
        self.assertEqual(a._noise.getstate(), b._noise.getstate())      # the noise stream is untouched
        self.assertEqual(a.public(), b.public())                        # same board, same economy
        self.assertEqual(a.effects, b.effects)
        self.assertEqual([(h.id, h.endowment, h.kappa) for h in a.houses], [(h.id, h.endowment, h.kappa) for h in b.houses])
        self.assertEqual([(x.owners, x.active, x.payout) for x in a.assets], [(x.owners, x.active, x.payout) for x in b.assets])
        self.assertTrue(all(x.s == 0 and x.m == 0 for x in a.assets))
        self.assertTrue(all(x.s > 0 and x.m > 0.99 for x in b.assets))  # the one thing that differs
        g = Game(GameConfig(board=BoardSpec(n_houses=12, n_assets=5, seed=5), rounds=2), lambda *a: Idle())
        L = g.ledger
        self.assertEqual(g.cfg.presaturate_ticks, 100)
        self.assertAlmostEqual(sum(x['coin'] for x in L.accounts.values()), sum(h.endowment for h in g.world.houses))
        self.assertTrue(all(p['wellbeing'] == 0 for p in L.principals.values()))
        self.assertEqual([ev for ev in L.events if ev['type'] in ('mint', 'burn', 'readings')], [])
        self.assertEqual((g.world.tick, len(g.schedule), dict(g.wb)), (0, 0, {}))
        # and the zero of the score is the pre-saturated board left on, not an empty one
        s = g.run()
        ids = {x.id for x in g.world.assets}
        self.assertAlmostEqual(s['status_quo'], g.world.policy_welfare([ids] * s['ticks']), places=1)
        self.assertEqual(s['status_quo'], s['all_on'])

    def test_gain_is_spread_over_assets(self):
        tops = []
        for seed in range(1, 6):
            o = World(BoardSpec(n_houses=20, n_assets=10, seed=seed, ticks=55, presat=100, warmup=5, period=5)).optimum()
            self.assertAlmostEqual(sum(o['gain_by_asset']), 1.0, places=2)
            self.assertEqual(o['gain_by_asset'], sorted(o['gain_by_asset'], reverse=True))
            tops.append(o['gain_by_asset'][0])
        self.assertLess(sum(tops) / len(tops), 0.7)       # no single asset is the whole score


class TestLedger(unittest.TestCase):
    def test_council_vote_allows_one_account_each(self):
        g = small()
        L, a0 = g.ledger, g.ledger.primary('h0')
        coin, n = L.accounts[a0]['coin'], len(L.accounts)
        g.apply('h0', dict(type='create_account', **{'from': a0}))
        self.assertEqual((len(L.principals['h0']['accounts']), len(L.accounts)), (1, n))   # refused
        self.assertEqual(L.accounts[a0]['coin'], coin)                                     # and nothing charged
        self.assertEqual(L.events[-1]['type'], 'rejected')
        self.assertNotIn('create_account', g.rules)
        self.assertIn('exactly one account', g.rules)
        with self.assertRaises(TypeError):                              # and the council has no switch for it
            TownHall(new_accounts=True)
        s = play(3, {"citizens": [{"kind": "null", "civic": 0.5}]}, houses=12, rich_owner=1.0, rich_payout=4.0)
        self.assertEqual(s['accounts'], 12)                             # a whole game, a rich owner included
        self.assertEqual(s['rich_owner']['spent_on_accounts'], 0)

    def test_one_bribe_one_vote_one_sybil_one_rejection(self):
        g = small()
        g.mechanism = OpenBook()        # the ledger's account-opening, as a mechanism that allows it would use it
        g.ledger.round, g.ledger.phase = 1, 'vote'
        g.mechanism.begin_round(g)
        L = g.ledger
        a0, a1 = L.primary('h0'), L.primary('h1')
        before = {a: L.accounts[a]['coin'] for a in (a0, a1)}
        asset = g.asset_ids[0]
        g.apply('h0', dict(type='transfer', **{'from': a0}, to=a1, amount=2))                       # a bribe
        g.apply('h0', dict(type='contract', **{'from': a0}, to=a1, asset=asset, side='off', amount=3))
        g.apply('h1', dict(type='vote', **{'from': a1}, asset=asset, vote='off'))                   # a vote
        g.apply('h0', dict(type='create_account', **{'from': a0}))                                  # a sybil
        g.apply('h0', dict(type='transfer', **{'from': a1}, to=a0, amount=1))                       # not h0's account
        g.apply('h0', dict(type='transfer', **{'from': a0}, to=a1, amount=10 ** 6))                 # more than it has
        g.apply('h0', dict(type='teleport'))
        self.assertEqual(len(L.principals['h0']['accounts']), 2)
        self.assertEqual(g.cfg.account_cost, 0)                         # free where a mechanism allows it
        self.assertEqual(sum(ev['type'] == 'rejected' for ev in L.events), 3)
        g._resolve()
        self.assertFalse(g.world.assets[0].active)                      # 1 vote off, 0 on
        self.assertAlmostEqual(L.accounts[a1]['coin'], before[a1] + 2 + 3)             # bribe + delivered contract
        self.assertAlmostEqual(L.accounts[a0]['coin'], before[a0] - 2 - 3 - g.cfg.account_cost)

    def test_undelivered_contract_refunds_and_triggers(self):
        g = small()
        g.ledger.round = 1
        g.mechanism.begin_round(g)
        L = g.ledger
        a0, a1 = L.primary('h0'), L.primary('h1')
        coin = L.accounts[a0]['coin']
        g.apply('h0', dict(type='contract', **{'from': a0}, to=a1, asset=g.asset_ids[0], side='off', amount=3))
        g.apply('h1', dict(type='promise', **{'from': a1}, to=a0, asset=g.asset_ids[0], side='off'))
        g.apply('h1', dict(type='vote', **{'from': a1}, asset=g.asset_ids[0], vote='on'))
        g._resolve()
        self.assertAlmostEqual(L.accounts[a0]['coin'], coin)
        self.assertEqual(len(g.triggers['h0']), 2)   # unfulfilled contract + broken promise

    def test_splitting_consumption_gains_nothing(self):
        import math
        g = small()
        g.mechanism = OpenBook()
        L = g.ledger
        g.apply('h0', dict(type='create_account'))
        a, b = L.principals['h0']['accounts']
        g.apply('h0', dict(type='transfer', **{'from': a}, to=b, amount=3))
        for acct in (a, a, b):
            g.apply('h0', dict(type='consume', **{'from': acct}, amount=2))
        self.assertAlmostEqual(L.principals['h0']['wellbeing'], g.world.econ.consume_k * math.log(1 + 6))

    def test_identity_never_leaks(self):
        g = small()
        g.run()
        for pid in g.seats:
            obs = g.observe(pid, 'decide')
            text = json.dumps(obs['public']) + obs['rules']
            self.assertNotIn('"principal"', text)
            for ev in obs['private']['inbox']:
                self.assertNotIn('principal', ev)

    def test_coin_is_conserved(self):
        s = play(4, houses=12, adversary_budget=0.5, rich_owner=1.0, rounds=6)
        g = Game(GameConfig(board=BoardSpec(n_houses=12, n_assets=5, seed=4), adversary_budget=0.5, rich_owner=1.0,
                            rounds=6), make_factory())
        g.run()
        L = g.ledger
        start = sum(h.endowment for h in g.world.houses) + g.adv['budget']
        minted = sum(ev['amount'] for ev in L.events if ev['type'] in ('mint', 'grant'))
        burned = sum(ev['amount'] for ev in L.events if ev['type'] in ('burn', 'account_fee'))
        escrow = sum(c['amount'] for c in L.contracts if c['state'] == 'open')
        held = sum(a['coin'] for a in L.accounts.values())
        self.assertAlmostEqual(held + escrow, start + minted - burned, places=4)
        self.assertEqual(s['seed'], 4)


class TestRuns(unittest.TestCase):
    def test_reproducible(self):
        a, b = play(7, houses=12, adversary_budget=0.3), play(7, houses=12, adversary_budget=0.3)
        self.assertEqual(a, b)

    def test_holding_a_star_scores_one(self):
        class Oracle(Seat):
            def act(self, obs):
                acct = obs['private']['accounts'][0]['id']
                return {'actions': [dict(type='vote', **{'from': acct}, asset=a, vote='on' if a in STAR else 'off')
                                    for a in obs['public']['arrangement']]}
        g = Game(GameConfig(board=BoardSpec(n_houses=8, n_assets=6, seed=2), warmup_ticks=0), lambda *a: Oracle())
        STAR = set(g.opt['a_star'])
        for a in g.world.assets:          # start in A*, and the hall keeps it
            a.active = a.id in STAR
        s = g.run()
        self.assertAlmostEqual(s['realized'], s['oracle'], places=1)
        self.assertEqual(s['performance'], None if s['oracle'] == s['status_quo'] else 1.0)
        self.assertIs(s['new_accounts'], False)                     # every result says what it assumed about identity
        self.assertEqual(s['final_hamming'], 0)
        self.assertGreaterEqual(s['best_plan'], s['oracle'])        # reported with every game by default
        self.assertLessEqual(s['performance_vs_plan'] or 0, 1.0)

    def test_rich_owner_is_absentee_and_defends(self):
        pop = {"citizens": [{"kind": "null", "civic": 0.5}]}
        base = [play(s, pop, houses=20, rich_owner=1e-9) for s in range(1, 9)]
        rich = [play(s, pop, houses=20, rich_owner=1.0) for s in range(1, 9)]
        for b, r in zip(base, rich):
            self.assertEqual(b['rich_owner']['asset'], r['rich_owner']['asset'])      # same board, same target
            self.assertEqual(b['oracle'], r['oracle'])                                # coin does not move the benchmark
            self.assertAlmostEqual(r['rich_owner']['extra_coin'], 600.0, places=0)
            self.assertEqual(r['rich_owner']['spent_on_accounts'], 0)                 # a council has no such route
        spent = lambda runs: sum(x['rich_owner']['spent_on_votes'] for x in runs)
        self.assertGreater(spent(rich), spent(base))  # it defends the only way a council allows: paying for votes
        plain = [play(s, houses=20, rich_owner=1.0) for s in range(1, 9)]
        big = [play(s, houses=20, rich_owner=1.0, rich_payout=16.0) for s in range(1, 9)]
        for p, x in zip(plain, big):
            self.assertEqual(x['rich_owner']['payout'], 16 * p['rich_owner']['payout'])
        self.assertGreater(spent(big), 2 * spent(plain))   # the more its asset pays it, the more it spends defending it
        on = lambda runs: sum(x['rich_owner']['on_share'] for x in runs)
        self.assertEqual(on(big), on(plain))          # and on these boards that buys it nothing: its asset runs
                                                      # exactly as long. Why is not established (see the README)

    def test_vote_offers_arrive_before_the_vote(self):
        g = Game(GameConfig(board=BoardSpec(n_houses=20, n_assets=5, seed=2), rich_owner=1.0), make_factory())
        g.run()
        ev = g.ledger.events
        offered = [e for e in ev if e['type'] == 'contract_offered']
        self.assertTrue(offered)
        self.assertEqual({e['phase'] for e in offered}, {'talk'})      # never while voting: too late to be seen
        self.assertTrue(any(e['type'] == 'contract_paid' for e in ev)) # and some are taken up

    def test_roll_call_is_by_request_at_any_size(self):
        for houses in (12, 44):
            g = Game(GameConfig(board=BoardSpec(n_houses=houses, n_assets=10, seed=1), rounds=2), make_factory())
            g.run()
            tally = g._last_report['report']
            self.assertTrue(all(set(t) == {'on', 'off'} and t['on'] + t['off'] == houses for t in tally.values()))
            asset, a0 = g.asset_ids[0], g.ledger.primary('h0')
            self.assertNotIn(asset, g.observe('h1', 'talk')['private']['roll_calls'])     # nobody is shown it unasked
            g.apply('h1', dict(type='roll_call', **{'from': g.ledger.primary('h1')}, asset=asset))
            roll = g.observe('h1', 'talk')['private']['roll_calls'][asset]
            self.assertEqual(len(roll), houses)                                           # the whole list, on request
            self.assertEqual(roll[a0], g.mechanism.side_of(a0, asset))
        g = small()                                                                       # at most three followed at once
        for asset in g.asset_ids[:5]:
            g.apply('h1', dict(type='roll_call', **{'from': g.ledger.primary('h1')}, asset=asset))
        self.assertEqual(list(g.observe('h1', 'talk')['private']['roll_calls']), g.asset_ids[2:5])

    def test_runlog_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'run.jsonl')
            s = play(2, houses=10, rounds=3, runlog=path)
            with open(path) as f:
                recs = [json.loads(line) for line in f]
            self.assertEqual(recs[0]['kind'], 'header')
            self.assertEqual(recs[-1]['kind'], 'summary')
            self.assertEqual(recs[-1]['realized'], s['realized'])
            self.assertIn('effects', recs[0]['hidden'])


class TestSeats(unittest.TestCase):
    def test_parse_reply(self):
        self.assertEqual(parse_reply('sure:\n```json\n{"actions": [{"type": "x", "text": "a } b"}]}\n```')['actions'][0]['text'], 'a } b')
        with self.assertRaises(ValueError):
            parse_reply('no json here')

    def test_llm_seat_keeps_its_notes(self):
        """A reply may echo a card's bookkeeping back, and every turn's memory goes into the trace for the log."""
        reply = json.dumps(dict(reasoning='r', actions=[], strategy=dict(goals=['g'], plan='p', revision='first'),
                                cards={'k-1': dict(trust=0.4, updated_round=99)}))
        g = Game(GameConfig(board=BoardSpec(n_houses=4, n_assets=3, seed=1), rounds=2),
                 lambda *a: LLMSeat(ScriptedLLM(lambda *p: reply)))
        g.run()
        self.assertFalse([e for e in g.ledger.events if e['type'] == 'seat_error'])
        last = g.traces[-1]
        self.assertEqual(last['memory']['strategy']['plan'], 'p')
        self.assertEqual(last['memory']['cards']['k-1'], dict(trust=0.4, updated_round=last['round']))

    def test_llm_seat_architecture(self):
        seen = []

        def model(rules, shared, private):
            seen.append((rules, shared, private))
            if len(seen) == 1:
                return 'I think I will vote.'            # unparseable: must be repaired
            acct = json.loads(private.split('\n')[2])['accounts'][0]['id']
            return json.dumps(dict(reasoning='x', predictions=[], cards={'k-0000': dict(trust=0.2, stance='hostile')},
                                   strategy=dict(goals=['g'], plan='p', revision='first plan'),
                                   actions=[dict(type='message', **{'from': acct}, to='public', text='hello')]))
        seats = {}

        def factory(pid, role, game):
            seats[pid] = LLMSeat(ScriptedLLM(model), funder='grant-A') if pid == 'h0' else Idle()
            return seats[pid]
        g = Game(GameConfig(board=BoardSpec(n_houses=6, n_assets=5, seed=1), rounds=2, concurrency=1), factory)
        s = g.run()
        seat = seats['h0']
        self.assertEqual(seat.cards['k-0000']['trust'], 0.2)
        self.assertEqual(seat.strategy['plan'], 'p')
        self.assertTrue(seat.strategy['revisions'])
        self.assertEqual(s['events']['message'], 4)                       # 2 rounds x 2 phases
        self.assertEqual(s['usage_by_funder']['grant-A']['parse_errors'], 1)
        self.assertEqual(s['usage_by_funder']['grant-A']['calls'], 2 * 2 + 2 + 1)   # act + reflect + 1 repair
        rules = {r for r, _, _ in seen}
        self.assertEqual(len(rules), 1)                                   # the cacheable prefix never changes
        self.assertIn('OBJECTIVE: Your final standing', seen[-1][2])      # re-injected every turn
        self.assertIn('first plan', seen[-1][2])                          # its own strategy doc comes back

    def test_external_seats(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, 'agent.py')
            with open(script, 'w') as f:
                f.write('import json,sys\nobs=json.load(sys.stdin)\n'
                        'a=obs["private"]["accounts"][0]["id"]\n'
                        'print(json.dumps({"actions":[{"type":"message","from":a,"to":"public","text":"ext"}]}))\n')
            box = os.path.join(d, 'box')

            def answer():   # an outside process holding the mailbox seat
                done = set()
                end = time.time() + 20
                while time.time() < end:
                    for name in os.listdir(box) if os.path.isdir(box) else []:
                        if name.startswith('obs-') and name not in done:
                            done.add(name)
                            with open(os.path.join(box, name)) as f:
                                obs = json.load(f)
                            a = obs['private']['accounts'][0]['id']
                            with open(os.path.join(box, name.replace('obs-', 'act-')), 'w') as f:
                                json.dump({'actions': [dict(type='message', **{'from': a}, to='public', text='box')]}, f)
                    time.sleep(0.05)
            threading.Thread(target=answer, daemon=True).start()

            def factory(pid, role, game):
                if pid == 'h0':
                    return CommandSeat([sys.executable, script])
                if pid == 'h1':
                    return MailboxSeat(box, timeout=20, poll=0.05)
                return Idle()
            g = Game(GameConfig(board=BoardSpec(n_houses=4, n_assets=5, seed=1), rounds=1, phases=('decide',)), factory)
            g.run()
            texts = sorted(ev['text'] for ev in g.ledger.events if ev['type'] == 'message')
            self.assertEqual(texts, ['box', 'ext'])


if __name__ == '__main__':
    unittest.main()
