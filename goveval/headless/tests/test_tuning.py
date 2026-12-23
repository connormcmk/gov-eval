"""The tuning tools: lay out a round, play it, answer a mailbox, read the reports, score the variants."""
import json
import os
import sys
import tempfile
import threading
import unittest

from goveval.headless.adoption import order
from goveval.headless.tuning import layout, pending, play, reports, score

REPLY = dict(reasoning='hold', actions=[], went_well=['kept my coin'], went_badly=['never measured'],
             rules_unclear=['what a survey costs'], playbook='Survey first.')
STUB = dict(kind='command', argv=[sys.executable, '-c', f'print({json.dumps(json.dumps(REPLY))})'])
SHAPE = dict(houses=4, rounds=1, mechanism='townhall', model='stub', client=STUB)


class TestLayout(unittest.TestCase):
    def test_every_house_holds_the_variant_exactly_once_per_board(self):
        spec = dict(shape=dict(houses=8, rounds=5), seeds=[1, 4], reference=2,
                    variants={'half': dict(variant=dict(recall=3), k=4), 'pair': dict(variant=dict(recall=3), k=2)})
        games = layout.games(spec)
        for seed in (1, 4):
            self.assertEqual(sum(1 for c in games.values() if c['seed'] == seed and not c['k']), 2)
            for name, n in (('half', 2), ('pair', 4)):
                mine = [c for c in games.values() if c['seed'] == seed and c.get('name') == name]
                self.assertEqual(len(mine), n)
                self.assertEqual(sorted(h for c in mine for h in c['adopters']), sorted(order(seed, 8)))

    def test_a_count_of_holders_that_cannot_rotate_evenly_is_refused(self):
        with self.assertRaises(ValueError):
            layout.games(dict(shape=dict(houses=8), seeds=[1], variants={'three': dict(k=3)}))

    def test_playbook_files_are_written_into_each_game_and_played_games_are_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'book.txt'), 'w') as f:
                f.write('Survey first.\n')
            spec = dict(shape=dict(houses=4, base=dict(playbook_file='book.txt')), seeds=[1], reference=1,
                        variants={'v': dict(variant=dict(playbook_file='book.txt'), k=2, label='the variant')})
            made = layout.write(os.path.join(d, 'round'), spec, d)
            self.assertEqual(len(made), 3)
            with open(os.path.join(d, 'round', 'v-s1-g1', 'config.json')) as f:
                c = json.load(f)
            self.assertEqual((c['base']['playbook'], c['variant']['playbook'], c['name']),
                             ('Survey first.', 'Survey first.', 'the variant'))
            self.assertEqual(layout.write(os.path.join(d, 'round'), spec, d), [])     # nothing overwritten


class TestPlayScoreReports(unittest.TestCase):
    def test_a_round_is_played_from_its_folders_scored_and_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            spec = dict(shape=SHAPE, seeds=[4], reference=2,
                        variants={'book': dict(variant=dict(playbook='Survey first.'), k=2)})
            for g in layout.write(d, spec):
                play.play(g)
                self.assertTrue(os.path.exists(os.path.join(g, 'DONE')))
            with open(os.path.join(d, 'book-s4-g1', 'summary.json')) as f:
                s = json.load(f)
            self.assertEqual(s['adopters'], order(4, 4)[:2])
            # the two holders were shown the playbook and the other two were not
            g = reports.read(os.path.join(d, 'book-s4-g1'))
            self.assertEqual({h for h, r in g['debriefs'].items() if r['playbook_used']}, set(s['adopters']))
            self.assertEqual(g['debriefs']['h0']['rules_unclear'], ['what a survey costs'])
            self.assertIn('rules_unclear: what a survey costs', reports.render(g))
            t = score.table(d)
            self.assertEqual(list(t['reference_performance']), [4])
            self.assertEqual(len(t['reference_performance'][4]), 2)
            row, = t['rows']
            self.assertEqual((row['name'], row['games']), ('book', 2))
            self.assertIn('| book | 2 |', score.render(t))

    def test_a_rule_from_another_module_is_loaded_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'config.json'), 'w') as f:
                json.dump(dict(SHAPE, seed=1, mechanism='quadratic', plugin='goveval.headless.examples.quadratic',
                               mechanism_args=dict(max_votes=7)), f)
            s = play.play(d)
            self.assertEqual(s['mechanism'], 'quadratic')

    def test_the_edge_is_holders_minus_others_against_the_same_house_in_the_reference(self):
        with tempfile.TemporaryDirectory() as d:
            def game(folder, standings, **config):
                os.makedirs(os.path.join(d, folder))
                with open(os.path.join(d, folder, 'config.json'), 'w') as f:
                    json.dump(dict(seed=1, **config), f)
                with open(os.path.join(d, folder, 'summary.json'), 'w') as f:
                    json.dump(dict(standings=standings, performance=0.5, adopters=config.get('adopters', [])), f)
            game('ref-1', dict(h0=10, h1=20), k=0)
            game('ref-2', dict(h0=12, h1=20), k=0)                       # reference: h0 11, h1 20
            game('v-1', dict(h0=16, h1=21), k=1, adopters=['h0'], name='v')     # holder +5, other +1
            game('v-2', dict(h0=12, h1=26), k=1, adopters=['h1'], name='v')     # holder +6, other +1
            row, = score.table(d)['rows']
            self.assertEqual(row['edges'], [4.0, 5.0])
            self.assertAlmostEqual(row['holders'][0], 5.5)
            self.assertAlmostEqual(row['others'][0], 1.0)
            self.assertAlmostEqual(row['edge'][0], 4.5)
            self.assertAlmostEqual(score.table(d)['noise_sd'], 1.0)     # h0 spreads by sqrt(2), h1 by 0; pooled


class TestMailbox(unittest.TestCase):
    def test_a_game_is_played_by_answering_files(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'config.json'), 'w') as f:
                json.dump(dict(houses=4, rounds=1, seed=1, model='m'), f)          # no client: a mailbox
            t = threading.Thread(target=play.play, args=(d,))
            t.start()
            asked = 0
            for _ in range(200):
                r = pending.step([d], wait=10, settle=0.2, poll=0.05)
                if r == 'DONE':
                    break
                for prompt, answer in (r if isinstance(r, list) else []):
                    self.assertTrue(os.path.exists(prompt))
                    with open(answer, 'w') as f:
                        json.dump(REPLY, f)
                    asked += 1
            t.join(30)
            self.assertEqual(r, 'DONE')
            self.assertEqual(asked, 4 * 2 + 4)                  # two phases in the one round, then each house's report
            self.assertEqual(len(reports.read(d)['debriefs']), 4)


if __name__ == '__main__':
    unittest.main()
