"""tuning/decompose.py: the four terms add up to what a game fell short by, and each reference
is what its name says."""
import io
import json
import os
import random
import tempfile
import unittest
from contextlib import redirect_stdout

from goveval.headless.agents.null import NullCitizen
from goveval.headless.game import Game, GameConfig
from goveval.headless.tuning import decompose as dc
from goveval.headless.world import BoardSpec


class Traced(NullCitizen):
    """The stock rule-based seat, leaving in the log what a model seat's analyst leaves: what
    it reckons each asset is worth to it, every turn it decides."""

    def act(self, obs):
        out = super().act(obs)
        if obs['public']['phase'] == self.w['game']['phases'][-1]:
            out['trace'] = dict(analyst=self.estimates(obs))
        return out


def play(root, name, seat=NullCitizen, seed=3, mechanism='townhall', board=None, **seat_args):
    """One small game with rule-based seats, written to a folder the way tuning/play.py writes one."""
    d = os.path.join(root, name)
    os.makedirs(d)
    cfg = GameConfig(board=BoardSpec(n_houses=8, n_assets=10, seed=seed, **(board or {})), rounds=5,
                     mechanism=mechanism, best_plan=False, runlog=os.path.join(d, 'game.jsonl'))
    factory = lambda pid, role, game: seat(random.Random(seed * 1000003 + sum(map(ord, pid))), **seat_args)
    summary = Game(cfg, factory).run()
    with open(os.path.join(d, 'config.json'), 'w') as f:
        json.dump(dict(seed=seed, houses=8, rounds=5, mechanism=mechanism), f)
    with open(os.path.join(d, 'summary.json'), 'w') as f:
        json.dump(summary, f)
    return d, summary


class TestDecompose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = cls.tmp.name
        cls.vote, cls.vote_summary = play(cls.root, 'vote', Traced)
        cls.owners, _ = play(cls.root, 'owners', Traced, mechanism='laissez')
        cls.bare, cls.bare_summary = play(cls.root, 'bare')            # stock seats: no analyst totals in the log

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_four_terms_add_up_to_the_shortfall(self):
        for d in (self.vote, self.owners):
            r = dc.decompose(d)
            self.assertIsNotNone(r['aggregation'], d)
            self.assertAlmostEqual(r['horizon'] + r['information'] + r['aggregation'] + r['play'],
                                   1 - r['realized'], places=9)
        r = dc.decompose(self.vote)
        self.assertTrue(r['reproduced'])
        self.assertAlmostEqual(r['realized'], self.vote_summary['performance'], places=3)
        self.assertGreater(r['rows'], 0)
        self.assertTrue(0 < r['ceiling'] < 1)        # a round's delay costs something and not everything

    def test_without_analyst_totals_aggregation_is_not_guessed(self):
        r = dc.decompose(self.bare)
        self.assertIsNone(r['aggregation'])
        self.assertEqual(r['why'], dc.NO_TOTALS)
        self.assertAlmostEqual(r['horizon'] + r['information'] + r['play'], 1 - r['realized'], places=9)
        self.assertAlmostEqual(r['realized'], self.bare_summary['performance'], places=3)

    def test_a_rule_this_file_cannot_play_is_not_guessed(self):
        d = os.path.join(self.root, 'other')
        os.makedirs(d)
        with open(os.path.join(self.vote, 'game.jsonl')) as f:
            recs = [json.loads(line) for line in f]
        recs[0]['config']['mechanism'] = 'some_other_rule'          # the same game, as if another rule had made it
        with open(os.path.join(d, 'game.jsonl'), 'w') as f:
            f.write('\n'.join(json.dumps(r) for r in recs) + '\n')
        r = dc.decompose(d)                                          # also: a log on its own is enough
        self.assertIsNone(r['aggregation'])
        self.assertIn('some_other_rule', r['why'])
        self.assertAlmostEqual(r['horizon'] + r['information'] + r['play'], 1 - r['realized'], places=9)
        recs[0]['config']['mechanism'], recs[0]['config']['mechanism_args'] = 'townhall', dict(weight='coin')
        with open(os.path.join(d, 'game.jsonl'), 'w') as f:
            f.write('\n'.join(json.dumps(r) for r in recs) + '\n')
        self.assertIsNone(dc.decompose(d)['aggregation'])            # votes weighed by coin: needs balances

    def test_full_information_leaves_no_information_term(self):
        # No noise, every house able to pay, every house measuring every type every round: by the
        # second session the pooled rows give the effects, so the planner is the ceiling.
        d, _ = play(self.root, 'informed', board=dict(econ=dict(score_noise=0.0), endowment=300.0, endowment_sigma=0.0),
                    survey_rounds=(1, 2, 3, 4, 5), reserve=0.0)
        r = dc.decompose(d)
        self.assertGreaterEqual(r['rows'], 8 * 5)
        self.assertLess(abs(r['information']), 0.02)
        self.assertAlmostEqual(r['horizon'] + r['information'] + r['play'], 1 - r['realized'], places=9)
        # and with no survey bought at all the planner has nothing to go on: it leaves the board as it is
        d, _ = play(self.root, 'blind', survey_rounds=(), survey_every=0)
        r = dc.decompose(d)
        self.assertEqual(r['rows'], 0)
        self.assertAlmostEqual(r['planner'], 0.0, places=9)
        self.assertAlmostEqual(r['information'], r['ceiling'], places=9)

    def test_the_ceiling_with_no_delay_is_the_benchmark(self):
        game = dc.read(self.vote)
        w = dc.rebuild(game['header'])
        ids = {a.id for a in w.assets}
        opt = w.optimum()
        self.assertAlmostEqual(w.policy_welfare(dc.ceiling(w, ids, delay=0)), opt['oracle'], places=6)
        self.assertLess(w.policy_welfare(dc.ceiling(w, ids, delay=2)), w.policy_welfare(dc.ceiling(w, ids, delay=1)))

    def test_sincere_majority_and_owners(self):
        view = dict(assets=['a0', 'a1', 'a2'], owners=dict(a0=['h0'], a1=['h0', 'h1'], a2=['h2']), args={})
        totals = dict(h0=dict(a0=-1.0, a1=2.0, a2=-1.0), h1=dict(a0=-1.0, a1=-2.0, a2=1.0), h2=dict(a0=3.0))
        now = dict(a0=True, a1=True, a2=False)
        self.assertEqual(dc.SINCERE['townhall'](view, totals, now), dict(a0=False, a1=True, a2=False))   # a1, a2 tied: stay
        self.assertEqual(dc.SINCERE['laissez'](view, totals, now), dict(a0=False, a1=True, a2=False))    # a1: owners differ; a2: owner silent

    def test_the_table_has_a_row_per_game_and_one_pooled(self):
        out = io.StringIO()
        with redirect_stdout(out):
            print(dc.render([dc.decompose(d) for d in (self.vote, self.bare)]))
        text = out.getvalue()
        self.assertIn('| vote | townhall |', text)
        self.assertIn('| pooled (2) |', text)
        self.assertIn('n/a', text)                   # one game of the group has no totals, so the pooled row has none
        self.assertNotIn(' ! ', text)


if __name__ == '__main__':
    unittest.main()
