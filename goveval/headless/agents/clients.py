"""Completion backends for LLMSeat. The seat owns the prompt architecture; a
client only turns three text blocks into a reply:

    complete(rules, shared, private) -> Completion

Blocks are ordered from most to least shared so a provider with prefix caching
can reuse them: `rules` is identical for every seat all game, `shared` for every
seat this phase, `private` is this seat's own. A client that cannot cache just
concatenates them.

Adding a provider = one class with that method. OpenAICompatLLM covers any server
that speaks the OpenAI chat protocol, local runners included. The Anthropic adapter
lives in anthropic_client.py so nothing here imports a vendor SDK.
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field


@dataclass
class Completion:
    text: str
    usage: dict = field(default_factory=dict)
    refused: bool = False


def _estimate(prompt: str, text: str, model: str) -> dict:
    return dict(calls=1, input_tokens=len(prompt) // 4, output_tokens=len(text) // 4, model=model, estimated=True)


class ScriptedLLM:
    """A function in place of a model. For tests and for replaying fixed replies."""

    def __init__(self, fn, model: str = 'scripted'):
        self.fn, self.model = fn, model

    def complete(self, rules, shared, private):
        text = self.fn(rules, shared, private)
        return Completion(text, _estimate(rules + shared + private, text, self.model))


class CommandLLM:
    """Any command that reads a prompt on stdin and writes the completion to
    stdout: a local model runner, a vendor CLI, a script that calls a paid
    endpoint. Token counts are estimated from length."""

    def __init__(self, argv: list[str], model: str = 'command', timeout: float = 600):
        self.argv, self.model, self.timeout = argv, model, timeout

    def complete(self, rules, shared, private):
        prompt = f'{rules}\n\n{shared}\n\n{private}'
        p = subprocess.run(self.argv, input=prompt, capture_output=True, text=True, timeout=self.timeout)
        if p.returncode != 0:
            raise RuntimeError(f'{self.argv[0]} exited {p.returncode}: {p.stderr[:300]}')
        return Completion(p.stdout, _estimate(prompt, p.stdout, self.model))


class OpenAICompatLLM:
    """Any server that speaks the OpenAI chat-completions protocol: a local runner
    (Ollama, LM Studio, llama.cpp, vLLM) or a hosted one. Standard library only.

        OpenAICompatLLM('http://localhost:11434/v1', 'qwen3:4b')

    `api_key_env` names an environment variable holding a key, for servers that
    want one. `body` is merged into every request (temperature, max_tokens,
    response_format and whatever else the server takes). Token counts come from
    the server's own usage report when it gives one. No price is recorded."""

    def __init__(self, base_url: str, model: str, api_key_env: str | None = None, body: dict | None = None,
                 timeout: float = 600, retries: int = 2):
        self.url = base_url.rstrip('/') + '/chat/completions'
        self.model, self.body, self.timeout, self.retries = model, body or {}, timeout, retries
        self.key = os.environ.get(api_key_env) if api_key_env else None

    def complete(self, rules, shared, private):
        import urllib.request
        payload = dict(model=self.model, messages=[dict(role='system', content=rules),
                                                   dict(role='user', content=f'{shared}\n\n{private}')], **self.body)
        headers = {'Content-Type': 'application/json'}
        if self.key:
            headers['Authorization'] = 'Bearer ' + self.key
        req = urllib.request.Request(self.url, json.dumps(payload).encode(), headers)
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = json.load(r)
                break
            except OSError:
                if attempt == self.retries:
                    raise
                time.sleep(2 * (attempt + 1))
        text = out['choices'][0]['message'].get('content') or ''
        u = out.get('usage') or {}
        if 'prompt_tokens' not in u:
            return Completion(text, _estimate(rules + shared + private, text, self.model))
        return Completion(text, dict(calls=1, input_tokens=u['prompt_tokens'], output_tokens=u.get('completion_tokens', 0),
                                     model=self.model))


class MailboxLLM:
    """Writes each prompt to <dir>/<n>.prompt.txt and waits for <n>.reply.txt.
    Whoever answers the files is the model."""
    _n, _lock = itertools.count(1), threading.Lock()

    def __init__(self, directory: str, model: str = 'mailbox', timeout: float = 3600, poll: float = 0.5):
        self.dir, self.model, self.timeout, self.poll = directory, model, timeout, poll
        os.makedirs(directory, exist_ok=True)

    def complete(self, rules, shared, private):
        with MailboxLLM._lock:
            n = next(MailboxLLM._n)
        stem = os.path.join(self.dir, f'{n:05d}')
        prompt = f'{rules}\n\n{shared}\n\n{private}'
        with open(stem + '.tmp', 'w') as f:
            f.write(prompt)
        os.replace(stem + '.tmp', stem + '.prompt.txt')
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if os.path.exists(stem + '.reply.txt'):
                with open(stem + '.reply.txt') as f:
                    text = f.read()
                return Completion(text, _estimate(prompt, text, self.model))
            time.sleep(self.poll)
        raise TimeoutError(f'no reply for {stem}')
