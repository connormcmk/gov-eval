"""The worked example in PLUGIN_GUIDE.md does what the guide says it does, and
every figure the guide quotes is asserted here.
Run: python3 -m unittest goveval.headless.tests.test_plugin_example -v
"""
import json
import unittest

from goveval.headless.agents.base import Seat
from goveval.headless.examples.quadratic import Quadratic, compare, play_quadratic, seats
from goveval.headless.game import Game, GameConfig
from goveval.headless.mechanisms import MECHANISMS
from goveval.headless.run import play
from goveval.headless.world import BoardSpec


class Idle(Seat):
    pass


class OpenQuadratic(Quadratic):
    """The same rule, declared to allow extra accounts."""
    name = 'quadratic-open'

    def __init__(self, **args):
        super().__init__(new_accounts=True, **args)


def small(mech=None, **args):
    """A game on a small board with idle seats, in round 1, ready to take actions."""
    g = Game(GameConfig(board=BoardSpec(n_houses=8, n_assets=5, seed=3), rounds=3, mechanism='quadratic',
                        mechanism_args=args), lambda *a: Idle())
    if mech:
        g.mechanism = mech
    g.ledger.round, g.ledger.phase = 1, 'vote'
    g.mechanism.begin_round(g)
    return g


def qvote(g, pid, asset, side, n, frm=None):
    g.apply(pid, dict(type='qvote', **{'from': frm or g.ledger.primary(pid)}, asset=asset, vote=side, votes=n))


def rejected(g):
    return [ev['reason'] for ev in g.ledger.events if ev['type'] == 'rejected']


class TestTheRule(unittest.TestCase):
    def test_registered_by_import(self):
        self.assertIs(MECHANISMS['quadratic'], Quadratic)

    def test_price_is_the_square_of_what_is_held(self):
        g = small(refund=False)
        L, a0, asset = g.ledger, g.ledger.primary('h0'), g.asset_ids[0]
        coin = L.accounts[a0]['coin']
        qvote(g, 'h0', asset, 'off', 2)
        self.assertAlmostEqual(L.accounts[a0]['coin'], coin - 4)
        qvote(g, 'h0', asset, 'off', 1)                      # the third vote costs 2 x 2 + 1
        self.assertAlmostEqual(L.accounts[a0]['coin'], coin - 9)
        qvote(g, 'h0', g.asset_ids[1], 'on', 1)              # another asset is priced from one again
        self.assertAlmostEqual(L.accounts[a0]['coin'], coin - 10)
        self.assertEqual(rejected(g), [])

    def test_illegal_actions_are_rejected_and_charge_nothing(self):
        g = small()
        L, a0, a1, asset = g.ledger, g.ledger.primary('h0'), g.ledger.primary('h1'), g.asset_ids[0]
        qvote(g, 'h0', asset, 'off', 1)
        coin = L.accounts[a0]['coin']
        qvote(g, 'h0', asset, 'on', 1)                       # both sides of one asset
        qvote(g, 'h0', 'nowhere', 'off', 1)                  # no such asset
        qvote(g, 'h0', asset, 'maybe', 1)                    # not a side
        qvote(g, 'h0', asset, 'off', 1.5)                    # not a whole number
        qvote(g, 'h0', asset, 'off', 0)
        qvote(g, 'h0', asset, 'off', 20)                     # 21 held would pass the cap
        qvote(g, 'h0', g.asset_ids[1], 'off', 19)            # 361 coin: more than it has
        qvote(g, 'h0', asset, 'off', 1, frm=a1)              # somebody else's account
        self.assertEqual(len(rejected(g)), 8)
        self.assertAlmostEqual(L.accounts[a0]['coin'], coin)
        self.assertEqual(g.mechanism.held, {asset: {a0: ('off', 1)}})

    def test_more_votes_wins_and_a_tie_changes_nothing(self):
        g = small()
        a, b, c = g.asset_ids[:3]
        qvote(g, 'h0', a, 'off', 2)
        qvote(g, 'h1', a, 'on', 1)
        qvote(g, 'h0', b, 'off', 1)
        qvote(g, 'h1', b, 'on', 1)
        arrangement, report = g.mechanism.resolve(g)
        self.assertEqual(set(arrangement), set(g.asset_ids))                 # every asset, voted on or not
        self.assertEqual((arrangement[a], arrangement[b], arrangement[c]), (False, True, True))
        self.assertEqual(report[a], dict(on=1, off=2))
        self.assertEqual(report[c], dict(on=0, off=0))

    def test_proceeds_are_handed_back_or_burnt(self):
        for refund, kept in ((True, 1.0), (False, 0.0)):
            g = small(refund=refund)
            L = g.ledger
            before = sum(a['coin'] for a in L.accounts.values())
            qvote(g, 'h0', g.asset_ids[0], 'off', 3)
            qvote(g, 'h1', g.asset_ids[0], 'on', 2)
            g._resolve()
            after = sum(a['coin'] for a in L.accounts.values())
            self.assertAlmostEqual(after, before - 13 * (1 - kept))
            if refund:                                                       # 13 coin over 8 accounts
                self.assertAlmostEqual(L.accounts[L.primary('h5')]['coin'] - g.world.houses[5].endowment, 13 / 8)

    def test_a_contract_pays_when_the_side_is_taken(self):
        g = small(refund=False)
        L, a0, a1, a2 = g.ledger, g.ledger.primary('h0'), g.ledger.primary('h1'), g.ledger.primary('h2')
        asset, coin = g.asset_ids[0], g.ledger.accounts[g.ledger.primary('h1')]['coin']
        for to in (a1, a2):
            g.apply('h0', dict(type='contract', **{'from': a0}, to=to, asset=asset, side='off', amount=3))
        qvote(g, 'h1', asset, 'off', 1)                      # h1 delivers; h2 buys nothing
        g._resolve()
        self.assertAlmostEqual(L.accounts[a1]['coin'], coin - 1 + 3)
        self.assertEqual([c['state'] for c in L.contracts], ['paid', 'refunded'])

    def test_private_observation_shows_what_a_seat_holds(self):
        g = small()
        qvote(g, 'h0', g.asset_ids[0], 'off', 2)
        a0 = g.ledger.primary('h0')
        self.assertEqual(g.observe('h0', 'decide')['private']['qvotes'], {a0: {g.asset_ids[0]: dict(vote='off', votes=2)}})
        self.assertEqual(g.observe('h1', 'decide')['private']['qvotes'], {g.ledger.primary('h1'): {}})

    def test_extra_accounts_make_votes_cheap(self):
        """What `new_accounts` is for. Four votes cost 16 from one account and 4 from four."""
        g = small(OpenQuadratic(refund=False))
        L, a0, asset = g.ledger, g.ledger.primary('h0'), g.asset_ids[0]
        coin = L.coin_of('h0')
        for _ in range(3):
            g.apply('h0', dict(type='create_account', **{'from': a0}))
        for acct in L.principals['h0']['accounts'][1:]:
            g.apply('h0', dict(type='transfer', **{'from': a0}, to=acct, amount=1))
        for acct in L.principals['h0']['accounts']:
            qvote(g, 'h0', asset, 'off', 1, frm=acct)
        self.assertEqual(rejected(g), [])
        self.assertEqual(g.mechanism.resolve(g)[1][asset], dict(on=0, off=4))
        self.assertAlmostEqual(L.coin_of('h0'), coin - 4)
        g = small(refund=False)                              # as shipped: one account each, so 16
        qvote(g, 'h0', g.asset_ids[0], 'off', 4)
        self.assertAlmostEqual(g.ledger.coin_of('h0'), coin - 16)
        g.apply('h0', dict(type='create_account'))
        self.assertEqual(len(g.ledger.principals['h0']['accounts']), 1)


class TestAGame(unittest.TestCase):
    def test_with_accounts_free_every_seat_splits_its_votes(self):
        """The seat that plays the example opens accounts when the rule allows it, and nothing it sends is refused."""
        g = Game(GameConfig(board=BoardSpec(n_houses=20, n_assets=10, seed=1), mechanism='quadratic',
                            mechanism_args=dict(new_accounts=True)), seats)
        s = g.run()
        self.assertEqual(rejected(g), [])
        self.assertEqual({len(p['accounts']) for p in g.ledger.principals.values()}, {4})
        self.assertIs(s['new_accounts'], True)               # a result carries what it assumed about identity
        self.assertIs(Game(GameConfig(board=BoardSpec(n_houses=8, n_assets=5, seed=3), rounds=1, mechanism='quadratic'),
                           seats).run()['new_accounts'], False)

    def test_rule_based_seats_play_it_without_a_rejected_action(self):
        g = Game(GameConfig(board=BoardSpec(n_houses=20, n_assets=10, seed=1), mechanism='quadratic'), seats)
        s = g.run()
        kinds = [ev['type'] for ev in g.ledger.events]
        self.assertNotIn('rejected', kinds)
        self.assertGreater(kinds.count('qvote'), 100)
        self.assertEqual(s['mechanism'], 'quadratic')
        self.assertEqual(len(s['hamming']), 10)

    def test_command_line_loads_a_plugin(self):
        import contextlib, io
        from goveval.headless.run import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(['game', '--houses', '8', '--rounds', '2', '--seed', '3', '--no-best-plan',
                  '--plugin', 'goveval.headless.examples.quadratic', '--mechanism', 'quadratic'])
        s = json.loads(buf.getvalue())
        self.assertEqual(s['mechanism'], 'quadratic')
        # the command line seats the stock rule-based citizen, which only knows the council's `vote`:
        # every one is refused and nothing is decided. The guide says so under "Seats".
        self.assertGreater(s['events']['rejected'], 0)
        self.assertEqual(s['performance'], 0.0)

    def test_reproducible(self):
        self.assertEqual(play_quadratic(5, houses=12), play_quadratic(5, houses=12))

    def test_same_board_and_benchmark_as_the_baseline(self):
        q, t = play_quadratic(2), play(2, mechanism='townhall')
        for k in ('a_star', 'oracle', 'status_quo', 'effects', 'goods_k'):
            self.assertEqual(q[k], t[k])

    def test_identity_never_leaks(self):
        g = Game(GameConfig(board=BoardSpec(n_houses=8, n_assets=5, seed=3), rounds=3, mechanism='quadratic'), seats)
        g.run()
        for pid in g.seats:
            obs = g.observe(pid, 'decide')
            self.assertNotIn('"principal"', json.dumps(obs['public']) + obs['rules'])

    def test_figures_quoted_in_the_guide(self):
        """PLUGIN_GUIDE.md, "Compare on the same boards": ten boards of 20 houses, rule-based seats."""
        from goveval.headless.gates import performance, mean
        both = compare(range(1, 11))
        rows = both['rows']
        got = {k: (round(performance(r), 2), round(mean([x['distance'] for x in r]), 2),
                   sum(x['converge'] is not None for x in r)) for k, r in rows.items()}
        self.assertEqual(got, {'majority vote': (0.67, 0.14, 2), 'owners decide': (0.73, 0.17, 3),
                               'quadratic (example)': (0.75, 0.17, 3)})
        # the same boards with extra accounts free. Majority vote is not run that way: it is defined by identity
        free = {k: r and round(performance(r), 2) for k, r in both['open_rows'].items()}
        self.assertEqual(free, {'majority vote': None, 'owners decide': 0.73, 'quadratic (example)': 0.66})


if __name__ == '__main__':
    unittest.main()
