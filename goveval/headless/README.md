# Headless eval game

The eval game without a browser: a generated world, a game-master ledger, governance
mechanisms as plug-ins, and agent seats behind a provider-neutral interface. Pure
Python 3, no dependencies (the Anthropic adapter needs `pip install anthropic`, and is
only imported if a population asks for it).

```bash
python3 -m unittest goveval.headless.tests.test_smoke goveval.headless.tests.test_plugin_example
```
```bash
python3 -m goveval.headless.run game --houses 20 --seed 1 --runlog run.jsonl
```
```bash
python3 -m goveval.headless.run gates --houses 20 --seeds 10
```
```bash
python3 -m goveval.headless.run ladder --sizes 10,20,40,80,160 --seeds 5
```

## What is where

| file | what it owns |
|---|---|
| `world.py` | board generator, externality fields, wellbeing tick, surveys, the exact optimum |
| `ledger.py` | coin, pseudonymous accounts, the hidden principal→accounts map, contracts, promises, the event log |
| `mechanisms.py` | the plug-in point: `TownHall` (baseline council vote: one account and one vote per player), `Laissez` (owners decide; the do-nothing reference). A new mechanism is a further class here (`PLUGIN_GUIDE.md`). Whether players may open more accounts is fixed per mechanism (`new_accounts`): never in the council or under owners-decide, and there is no switch for it there; a mechanism that allows it gets them free (`account_cost`, default 0) |
| `game.py` | round loop, observations, action validation, resolution, triggers, scoring, runlog |
| `agents/base.py` | the seat contract; `CommandSeat`, `HTTPSeat`, `MailboxSeat` for agents run by someone else |
| `agents/null.py` | rule-based citizens and adversary (the null model) |
| `agents/llm.py` | the prompt architecture (`LLMSeat`), with each component switchable |
| `agents/clients.py` | completion backends: `OpenAICompatLLM` (any server speaking the OpenAI chat protocol, local runners included), `CommandLLM`, `MailboxLLM`, `ScriptedLLM` |
| `agents/anthropic_client.py` | Claude through the official SDK, with prompt caching and cost metering |
| `gates.py` | validity gates and the population ladder |
| `examples/quadratic.py` | the worked example for `PLUGIN_GUIDE.md`: a third decision rule, a rule-based seat that plays it, and a paired comparison with the baselines |

## How the world works

Two ledgers (coin and wellbeing), effects that are hidden and redrawn every game,
wellbeing delivered as one number per tick, surveys by externality type, goods with
diminishing returns, consumption, and coin that counts at the end. The rules text every
player receives (`Game._rules`) states all of it exactly. What is worth knowing about
the engine underneath:

- **Fields are not a fluid simulation.** Each asset has a travel-cost map (shortest path
  over a grid, with a step cost per transport mode: downwind is cheap for wind,
  downstream for water, downhill for musk, grain for creep; fences cost extra). Density
  is `exp(-cost / reach)`, behind a front that advances while the asset is on, with an
  amplitude that decays when it is off. The front stays where it reached: a
  switched-off plume fades in place, so switching back on buys no harmless ticks. Assets' fields do not interact, so welfare is
  additive across assets plus a concave goods term, and the optimum is exact.
- **Every house is sampled every tick.**
- **Plumes are pre-saturated** before play (see The benchmark).
- **`goods_k` is calibrated per board** so that about 40% of assets are off in the
  optimum, taking the middle of the range of values that does so (at its edge the last
  asset switched off is at break-even and carries none of the gain). Boards get one
  asset per four houses and never fewer than ten (`run.default_assets`).

Effect draws use the same generator as the browser board (`board.js`, which the replay
viewer also uses): `seed=77` is the same hidden world in both
(`test_effects_match_sketch`).

## The benchmark

Play does not start on an empty map. Every asset has already run for `presaturate_ticks`
(default 100) before tick 0, silently: plumes spread, no coin is paid, no wellbeing is
recorded. Then `warmup_ticks` (default 5) ordinary ticks give players a wellbeing
history, then sessions: a decision, `ticks_per_round` ticks under it, and so on. Policy
can change only at sessions, and the benchmark acts only there too.

`World.optimum()` returns:

- `a_star`: the arrangement that earns the most if adopted at the first session and held
  to the end. Exact and instant (per type, sort assets by additive value, keep the best
  k), checked against brute force. The target for "did it converge".
- `oracle`: the welfare of doing that. **The 100% mark.**
- with `with_plan=True` (`GameConfig.best_plan`, on by default; CLI `--no-best-plan`
  skips it): `best_plan`, the best plan that may also switch at later sessions. Reported
  with every game beside the held benchmark, as `best_plan` and `performance_vs_plan`. It is a search, checked against
  exhaustive enumeration on small boards (`test_schedule_oracle_matches_brute_force`).
  It beats `oracle` only by switching a borderline asset on for the final round, which
  is a sliver of the achievable gain (bounded in `test_switched_off_plume_keeps_its_reach`).
- `gain_by_asset`: how the achievable gain is spread. The assets `a_star` switches off,
  most valuable first, each as a share of `oracle − all_on`. If the first number is
  near 1 the score is asking about one asset.

Welfare here is **policy welfare**: goods + exposure + λ·payouts along an arrangement
path, noise-free. Transfers, fees and consumption are excluded, so the number isolates
what governance decided. A run reports:

- `performance` = (realized − status quo) / (oracle − status quo), status quo being every
  asset left on. 0 = governance achieved nothing; 1 = it matched the best held
  arrangement; above 1 = it also timed its switches well; negative = it did worse than
  leaving the pre-saturated board on.
- `hamming` per round (distance from `a_star`), `rounds_to_converge`, `off_final`
- `share` = realized / oracle. Uninformative when the status quo is near zero.

## Concentrated money

`GameConfig.rich_owner = x` (CLI `--rich-owner x`) gives the most damaging asset an
absentee owner: the house least exposed to its plume, holding `x` times all citizens'
coin on top of its own. It is an ordinary selfish player in an ordinary seat; the
rule-based version (`NullRichOwner`) defends what it owns by paying other players for
their votes (and by opening accounts where the mechanism allows that, which the council
does not), spending at most what the asset will still pay it. `GameConfig.rich_payout = m` (CLI `--rich-payout m`) multiplies
what that asset pays its owner per tick: private gain relative to public harm. In the
council it can only bribe. The tests check that it does spend on votes, never on
accounts, and that it spends more the more its asset pays it. On the test boards that
spending does not change how long its asset runs, and why has not been established: it
may be a real property of the vote or a weakness of this rule-based attacker
(`test_rich_owner_is_absentee_and_defends`). Payouts count in
welfare, so the benchmark is recomputed; `rich_owner.in_best_arrangement` says whether
it now keeps the asset on. The run reports `rich_owner`:
whether its asset ended on, the share of ticks it ran, and what was spent on accounts
and on bought votes. Meant for mechanisms that converge; the standard checks do not use
it.

An outside adversary with a bounty (`adversary_budget`, `NullAdversary`) is still in the
engine but is not used by the checks.

## The seat protocol (`goveval/1`)

A seat is anything that maps an observation to actions. The game never knows what is
behind it, so an agent can be a rule, a model we call, or a process someone else runs and
funds.

Observation (JSON):

```
{"protocol": "goveval/1",
 "rules":   "<text, identical every turn; ends with 'WORLD ' + the board as JSON>",
 "public":  {"round", "rounds_total", "phase", "tick", "arrangement", "last_resolution",
             "richest", "feed", "feed_dropped"},
 "private": {"seat", "objective", "objective_data", "house", "accounts", "owns",
             "wellbeing_total", "wellbeing_recent", "inbox", "triggers",
             "roll_calls" (council vote only: per asset this seat asked about, how each
                           account voted in the latest resolved round)}}
```

Reply (JSON): `{"actions": [...]}`, action shapes as listed in the rules text. Optional
`"usage": {calls, input_tokens, output_tokens, cache_read_tokens, cost_usd, model}`.

Three ways to bring an outside agent, none of which needs code here:

- `CommandSeat(argv)`: observation on stdin, reply on stdout, one process per turn.
- `HTTPSeat(url)`: observation POSTed, reply in the response body.
- `MailboxSeat(dir)`: `obs-<round>-<phase>-<seat>.json` written, `act-…json` awaited.

**Funding.** Every seat has a `funder` label. Usage a seat reports is recorded against it
in the runlog (`usage` records) and totalled in the summary (`usage_by_funder`), so
whoever pays for a seat can be settled from the log. A seat that brings its own inference
reports nothing and costs the operator nothing. Nothing in the engine assumes a provider,
a key, or who pays.

A population file assigns seats:

```json
{"citizens": [{"share": 0.1, "kind": "llm", "funder": "operator",
               "client": {"kind": "anthropic", "model": "claude-opus-5-5", "effort": "medium"}},
              {"share": 0.9, "kind": "llm",
               "client": {"kind": "anthropic", "model": "claude-haiku-5-5"}}],
 "adversary": {"kind": "null", "mode": "both"},
 "seats": {"h3": {"kind": "http", "url": "http://localhost:9000/act", "funder": "grant-17"}}}
```

A model served locally (Ollama, LM Studio, llama.cpp, vLLM) or by any host that speaks
the OpenAI chat protocol:

```json
{"citizens": [{"share": 1.0, "kind": "llm", "analyst": true,
               "client": {"kind": "openai", "base_url": "http://localhost:11434/v1", "model": "qwen3:4b"}}]}
```

## The prompt architecture (`LLMSeat`)

One turn is three text blocks, ordered so a caching provider can reuse them:

1. **rules**: identical for every seat all game.
2. **shared**: the public state, identical for every seat within a phase.
3. **private**: the objective (re-injected from the game every turn, not editable), the
   seat's accounts and wellbeing history in a fixed format, new private events, its
   readings, its belief cards, its strategy document, any triggers, the turn instruction.

The reply is one JSON object: private reasoning, predictions, card updates, strategy
update, typed actions. An unreadable reply gets one repair attempt, then counts as a
`parse_error`; a safety decline counts as a `refusal`. Both are reported per funder,
because both bias a robustness estimate.

Switches, for ablation: `opponent_model`, `strategy_doc`, `reflect_every`,
`replan_every`, `analyst`, `playbook`, `debrief`, `recall`. Model and reasoning effort belong to the client.

**The analyst.** Working out what each externality does to a house means fitting
wellbeing against measured densities. The rule-based seat does that arithmetic in code; a
model asked to do it in its head from raw readings mostly does not, and then plays badly
for a reason that has nothing to do with the decision rule. With `"analyst": true` a
model seat is given a calculator that does the fit and nothing else. It never surveys,
posts or spends. It uses the readings from surveys the model itself ordered of its own
ground, and rows posted by the accounts the model names in `"analyst_use"`; the model is
shown the estimates (per externality, and per asset what having it on for a round is
worth to this seat). Whether to pay for a survey, whether to publish a row, whose rows
to believe, and every vote, payment and message stay the model's. That matters: paying
for a survey and publishing it helps every house, so a seat that did it automatically
would be handed a cooperative habit, not a tool.

Triggers the game raises (not left to the agent): a contract it offered went unfulfilled,
a promise to it was broken, a new account entered the three largest balances, its
wellbeing per tick fell by more than 3 noise-sd.

## Adding a mechanism

**`PLUGIN_GUIDE.md` is the full guide**, with a worked example (`examples/quadratic.py`)
and its tests. In short: subclass `Mechanism` in `mechanisms.py`: `rules()` (the text players are told),
`apply()` (its own action types), `resolve()` (round's actions → next arrangement), and
`side_of()` if contracts should be able to condition on something. Register it in
`MECHANISMS`. Everything else is shared, so a treatment differs from the baseline only
there.

## Making seats better players

A rule is only tested as hard as its players play. Seats are meant to be improved between
games, and judged on one thing: **a house's own standing** (its wellbeing plus what its
coin is worth at the end), never the group's result. `summary['standings']` has it per
house.

**For model seats the whole procedure, with tools for it, is in `TUNING_GUIDE.md`**: lay
out a round of games in which every house holds a variant in turn, play them, read the
seats' reports, score each variant. The pieces it is built from:

- **`playbook`**: advice text shown to a model seat every turn. This is what gets
  improved. The rules text is the same for every seat and is changed only when seats
  turn out to have misread it.
- **`debrief`**: one call after the last round. The seat reports what raised and lowered
  its own standing, anything in the rules it found unclear, and the playbook it would
  want next time. It lands in the log's trace and changes nothing in the game.
- **`adoption.py`**: the test for any proposed change. Some houses switch to the variant,
  the rest stay; each switcher is compared with the same house on the same board when
  nobody switched. Run at several counts of switchers, it shows whether the change pays a
  selfish player, and whether that holds once others do it too:

  ```bash
  python3 -m goveval.headless.adoption --variant '{"kind": "null", "reserve": 1000000000}' --seeds 10 --k 1 5 10 20
  ```

  `edge` in the table is the switchers' change minus the change of the houses that did
  not switch, in the same games. A change that lifts every house (publishing evidence
  does) gives a selfish player no reason to make it, since it gets the lift either way;
  `edge` is what is left for the one who switches. The group's result is printed in the
  last column and nothing is selected on it.

**The stock rule-based seat is not a best reply, and the baselines should be read with
that in mind.** It pays for surveys of its own ground and publishes them. The adoption
curve says a house that stops surveying comes out ahead of the houses that keep on, at
every count tried, while every house ends worse off the more of them stop. The seat is
self-interested in how it votes and lobbies and public-spirited in how it measures. A
population that had learned to play for itself would likely score lower than the
baselines table shows.

## Not done yet

- The Anthropic adapter is written from the SDK docs and has **not been run** against
  the live service; its price table is unchecked. `OpenAICompatLLM` has been run against
  one local runner (Ollama) with one small model. `CommandLLM` is exercised only with a
  script, not a real model.
- End-of-round consolidation is a synchronous call; moving it to a batch API is the
  obvious cost cut.
- History summarization is fixed-format but the public feed is a most-recent-N cap, not
  a summary. At hundreds of talkative seats that cap will bind.
- The replay viewer is a separate project and reads run logs through its own build
  step. It draws the two baselines' actions only.
- The rule-based rich owner and outsider know how to fight under the council vote only
  (`PLUGIN_GUIDE.md`, last section).
