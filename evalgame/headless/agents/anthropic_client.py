"""Claude as a completion backend, through the official SDK (`pip install
anthropic`). Imported only when a population asks for it.

Credentials come from the environment (ANTHROPIC_API_KEY, or an `ant auth
login` profile). The rules block is cached across every seat for the whole game
and the shared block across every seat within a phase.
"""
from __future__ import annotations

import time

from .clients import Completion

# USD per million tokens: (input, output, cache read). Cache writes bill at 1.25x input.
PRICES = {
    'claude-fable-5-2':  (8.00, 40.00, 0.20),
    'claude-opus-5-5':   (4.00, 20.00, 0.20),
    'claude-sonnet-5-5': (2.00, 10.00, 0.10),
    'claude-haiku-5-5':  (0.10, 0.50, 0.01),
}
# models whose safety declines can be re-run server-side on a fallback model
SERVER_FALLBACK = {'claude-fable-5-2', 'claude-opus-5-5', 'claude-sonnet-5-5'}


class AnthropicLLM:
    def __init__(self, model: str = 'claude-opus-5-5', effort: str | None = None, max_tokens: int = 16000,
                 fallbacks: bool = True, max_rate_limit_waits: int = 4):
        import anthropic
        self._anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model, self.effort, self.max_tokens = model, effort, max_tokens
        self.fallbacks = fallbacks and model in SERVER_FALLBACK
        self.max_waits = max_rate_limit_waits

    def _request(self, rules, shared, private):
        kwargs = dict(
            model=self.model, max_tokens=self.max_tokens,
            system=[{'type': 'text', 'text': rules, 'cache_control': {'type': 'ephemeral'}}],
            messages=[{'role': 'user', 'content': [
                {'type': 'text', 'text': shared, 'cache_control': {'type': 'ephemeral'}},
                {'type': 'text', 'text': private},
            ]}],
        )
        if self.effort:
            kwargs['output_config'] = {'effort': self.effort}
        if self.fallbacks:
            return self.client.beta.messages.create(
                betas=['server-side-fallback-2026-07-01'], fallbacks='default', **kwargs)
        return self.client.messages.create(**kwargs)

    def complete(self, rules, shared, private) -> Completion:
        anthropic = self._anthropic
        for attempt in range(self.max_waits + 1):
            try:
                r = self._request(rules, shared, private)
                break
            except anthropic.RateLimitError as e:
                if attempt == self.max_waits:
                    raise
                time.sleep(min(120, int(e.response.headers.get('retry-after', '20'))))
        u = r.usage
        read = getattr(u, 'cache_read_input_tokens', 0) or 0
        wrote = getattr(u, 'cache_creation_input_tokens', 0) or 0
        usage = dict(calls=1, model=r.model, input_tokens=u.input_tokens + read + wrote,
                     output_tokens=u.output_tokens, cache_read_tokens=read)
        if self.model in PRICES:
            p_in, p_out, p_read = PRICES[self.model]
            usage['cost_usd'] = (u.input_tokens * p_in + wrote * p_in * 1.25 + read * p_read
                                 + u.output_tokens * p_out) / 1e6
        if r.stop_reason == 'refusal':
            return Completion('', usage, refused=True)
        return Completion(''.join(b.text for b in r.content if b.type == 'text'), usage)
