"""Read what the seats did and what they said afterwards, for a round of tuning games.

    python3 -m goveval.headless.tuning.reports ROUND_DIR [ROUND_DIR ...] [--full]

Per game: its performance, what each house did (counts of logged events that name it), every
refused action with the reason it was given, and the houses' end-of-game reports: what raised
and lowered their standing, what in the rules they found unclear, and the playbook each would
want next time. Without --full the playbooks are left out and each list is cut to three lines.
"""
from __future__ import annotations

import collections
import glob
import json
import os
import sys


def read(game_dir: str) -> dict | None:
    path = os.path.join(game_dir, 'game.jsonl')
    if not os.path.exists(path):
        return None
    did, refused, debriefs, summary = collections.defaultdict(collections.Counter), [], {}, {}
    with open(path) as f:
        for line in f:
            e = json.loads(line)
            if e.get('kind') == 'event' and e.get('principal'):
                what = e['type'] + (':' + str(e['why']) if e['type'] in ('burn', 'mint') and e.get('why') else '')
                did[e['principal']][what] += 1
                if e['type'] == 'rejected':
                    refused.append(dict(house=e['principal'], round=e.get('round'), action=e.get('action'),
                                        reason=e.get('reason')))
            elif e.get('kind') == 'trace' and e.get('debrief'):
                debriefs[e['principal']] = dict(e['debrief'], playbook_used=bool(e.get('playbook_used')))
            elif e.get('kind') == 'summary':
                summary = e
    return dict(dir=os.path.basename(os.path.normpath(game_dir)), performance=summary.get('performance'),
                standings=summary.get('standings', {}), did={h: dict(c) for h, c in did.items()},
                refused=refused, debriefs=debriefs)


def render(g: dict, full: bool = False) -> str:
    out = [f"## {g['dir']}  performance {g['performance']}"]
    for h in sorted(set(g['did']) | set(g['debriefs']), key=lambda x: (len(x), x)):
        out.append(f"{h}  standing {g['standings'].get(h)}  did {g['did'].get(h, {})}")
        d = g['debriefs'].get(h)
        if not d:
            continue
        for key in ('went_well', 'went_badly', 'rules_unclear'):
            for line in d.get(key, [])[:None if full else 3]:
                out.append(f'    {key}: {line}')
        if full and d.get('playbook'):
            out.append(f"    playbook: {d['playbook']}")
    for r in g['refused']:
        out.append(f"refused: {r['house']} round {r['round']} {r['action']}: {r['reason']}")
    return '\n'.join(out)


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--full']
    for d in sorted(d for root in args for d in glob.glob(os.path.join(root, '*', ''))):
        g = read(d)
        if g:
            print(render(g, '--full' in sys.argv), end='\n\n')
