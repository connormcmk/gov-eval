"""The seat contract, and seats that hand the whole turn to something outside.

act(obs) receives the observation dict the game builds (protocol, rules, public,
private) and returns {"actions": [...]} and optionally {"usage": {...}}:
calls, input_tokens, output_tokens, cache_read_tokens, cost_usd, model. The game
records usage against the seat's `funder`, so whoever pays for a seat's
inference can be settled from the runlog. A seat that brings its own inference
reports nothing and costs the operator nothing.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request


class Seat:
    funder = 'operator'   # who pays for this seat's inference
    reflect = False       # True: also called once per round, after the ticks, with phase 'reflect'

    def act(self, obs: dict) -> dict:
        return {'actions': []}


def world_of(obs: dict) -> dict:
    """The machine-readable board description at the end of the rules text."""
    return json.loads(obs['rules'].split('\nWORLD ', 1)[1])


def parse_reply(text: str) -> dict:
    """The first JSON object in a model's reply; tolerant of code fences and prose."""
    start = text.find('{')
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == '\\') and not esc
                if ch == '"' and not esc:
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    try:
                        out = json.loads(text[start:i + 1])
                        if isinstance(out, dict):
                            return out
                    except json.JSONDecodeError:
                        pass
                    break
        start = text.find('{', start + 1)
    raise ValueError('no JSON object in reply')


class CommandSeat(Seat):
    """Runs a command per turn: observation JSON on stdin, reply JSON on stdout."""

    def __init__(self, argv: list[str], funder: str = 'external', timeout: float = 300):
        self.argv, self.funder, self.timeout = argv, funder, timeout

    def act(self, obs):
        p = subprocess.run(self.argv, input=json.dumps(obs), capture_output=True, text=True, timeout=self.timeout)
        return parse_reply(p.stdout)


class HTTPSeat(Seat):
    """POSTs the observation to a URL the seat's operator runs; the response body is the reply."""

    def __init__(self, url: str, funder: str = 'external', timeout: float = 300):
        self.url, self.funder, self.timeout = url, funder, timeout

    def act(self, obs):
        req = urllib.request.Request(self.url, data=json.dumps(obs).encode(),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return parse_reply(r.read().decode())


class MailboxSeat(Seat):
    """Writes obs-<round>-<phase>-<seat>.json into a directory and waits for the
    matching act-... file. Lets anything that can read and write files hold a seat."""

    def __init__(self, directory: str, funder: str = 'external', timeout: float = 3600, poll: float = 0.5):
        self.dir, self.funder, self.timeout, self.poll = directory, funder, timeout, poll
        os.makedirs(directory, exist_ok=True)

    def act(self, obs):
        tag = f'{obs["public"]["round"]}-{obs["public"]["phase"]}-{obs["private"]["seat"]}'
        out, tmp = os.path.join(self.dir, f'obs-{tag}.json'), os.path.join(self.dir, f'.obs-{tag}.tmp')
        with open(tmp, 'w') as f:
            json.dump(obs, f)
        os.replace(tmp, out)
        reply, deadline = os.path.join(self.dir, f'act-{tag}.json'), time.time() + self.timeout
        while time.time() < deadline:
            if os.path.exists(reply):
                with open(reply) as f:
                    return parse_reply(f.read())
            time.sleep(self.poll)
        return {'actions': [], 'error': 'mailbox timeout'}
