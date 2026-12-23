"""One step of answering a game played through a mailbox folder.

    python3 -m goveval.headless.tuning.pending DIR [DIR ...]

Each DIR is a game folder made by layout.py and being played by play.py. This promotes finished
answers (<n>.answer.txt becomes <n>.reply.txt, atomically, so the game never reads half a file),
waits up to about 90 s for the next questions, then prints one line per open question:

    PROMPT_FILE|ANSWER_FILE

Whoever answers writes the model's reply to ANSWER_FILE. Prints DONE when every game has finished
and WAIT when nothing arrived in time. Call it again after answering, until DONE.
"""
from __future__ import annotations

import glob
import os
import sys
import time


def promote(dirs):
    for d in dirs:
        for a in glob.glob(os.path.join(d, 'mail', '*', '*.answer.txt')):
            os.replace(a, a[:-len('.answer.txt')] + '.reply.txt')


def open_questions(dirs):
    out = []
    for d in dirs:
        for p in sorted(glob.glob(os.path.join(d, 'mail', '*', '*.prompt.txt'))):
            stem = p[:-len('.prompt.txt')]
            if not os.path.exists(stem + '.reply.txt') and not os.path.exists(stem + '.answer.txt'):
                out.append((p, stem + '.answer.txt'))
    return out


def step(dirs, wait: float = 90.0, settle: float = 2.0, poll: float = 0.5):
    """'DONE', 'WAIT', or the list of (prompt file, answer file) still open."""
    dirs = [os.path.abspath(d) for d in dirs]
    promote(dirs)
    deadline, last, since = time.time() + wait, None, time.time()
    while time.time() < deadline:
        q = open_questions(dirs)
        if not q and all(os.path.exists(os.path.join(d, 'DONE')) for d in dirs):
            return 'DONE'
        if q != last:
            last, since = q, time.time()
        elif q and time.time() - since > settle:      # the list has stopped growing: the whole phase is out
            return q
        time.sleep(poll)
    return 'WAIT'


if __name__ == '__main__':
    r = step(sys.argv[1:])
    print(r if isinstance(r, str) else '\n'.join(f'{p}|{a}' for p, a in r))
