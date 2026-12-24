# gov-eval

The eval game: a testbed for governance mechanisms. It poses one problem with a known best answer, lets
you swap the decision rule while everything else stays fixed, and scores how close a
group of self-interested players gets.

- **Bring your own mechanism:** [`goveval/headless/PLUGIN_GUIDE.md`](goveval/headless/PLUGIN_GUIDE.md).
  You write one Python class. There is a worked example with tests.
- **Tune the players under your rule:** [`goveval/headless/TUNING_GUIDE.md`](goveval/headless/TUNING_GUIDE.md).
  Model-played seats can play any rule, and play it badly until they are tuned. This is the
  procedure and the tools.
- **Watch recorded games:** https://connormcmk.github.io/gov-eval/ (the replay viewer, described below)
- **Engine reference:** [`goveval/headless/README.md`](goveval/headless/README.md)

## The problem it poses

Here, governance means **managing externalities**. A board has houses and assets. Each
house is a player. Each asset is on or off. While on, it pays its owners, adds to a good
that everyone benefits from, and spreads something over the map that helps or harms the
houses it reaches. The owner collects the payout; the neighbours live with the rest. Each
round the players decide, under some decision rule, which assets run.

A decision rule is good to the extent that the group ends up running the right set.

## Design choices

| choice | why |
|---|---|
| Assets are invented, and what each externality does to a house is hidden and redrawn every game | Players, language models included, cannot lean on what they already believe about factories or farms. They have to find out who is harmed by what |
| Each player sees only its own total wellbeing per tick, and pays for surveys that measure how much of each externality is where | Evidence is private, partial and costly, so a rule has to pool it |
| Two ledgers: coin, which can be transferred, and wellbeing, which cannot. Coin converts to wellbeing at a diminishing rate | Harm lands on wellbeing, not on the wallet. The conversion is what makes a bribe worth taking |
| Every player's objective is its own wellbeing plus the coin it ends with | The question is what a rule delivers when nobody is public-spirited |
| The effects of different assets add up | The best arrangement can be computed exactly, so there is a right answer to score against |
| Each board is tuned so that some assets should be off and some on | Neither "keep everything" nor "shut everything" is right |
| The decision rule is a plug-in. The board, the money, the players and the score are shared | Two rules run on the same seed differ only in the rule |
| Accounts are pseudonymous, and each rule declares whether a player may open more | A rule states what it assumes about identity instead of leaving it implicit |
| Bribes can be made enforceable: coin in escrow that pays only if the other account comes down on the agreed side | Bribery belongs to the game and is available under every rule, so resisting it has to be earned |

## What is measured

| property | how |
|---|---|
| Finds the right arrangement | **Performance**: the welfare a game gained over leaving every asset on, divided by what the best arrangement gains. 0 means the rule achieved nothing, 1 means it matched the best arrangement, negative means it did worse than doing nothing |
| Gets there and stays | Assets in the wrong state after each round; the round from which the arrangement stays right |
| Withstands concentrated money | `rich_owner`: the most harmful asset is given an absentee owner with a large balance. Reported: whether its asset stayed on, for what share of the game, and what it spent |
| Withstands made-up identities | `new_accounts`, declared per rule and recorded with every result. `False`: the game enforces one account per player, which gives the rule an identity system for free. `True`: extra accounts are free. Figures are compared only within one setting |
| Holds as the board grows | `run ladder`: the same comparison at increasing numbers of houses, and the smallest size at which results stop moving |
| The test itself responds as it should | `run gates`: make externalities cost more and more assets should end off |

Two baselines are included. On ten boards of 20 houses, with rule-based selfish players
and no attacker:

| rule | performance, one account per player | performance, extra accounts free |
|---|---|---|
| majority vote (one account and one vote per player) | 0.67 | not defined |
| owners decide (no collective decision) | 0.73 | 0.73 |

Majority vote assumes identity, so it has no figure without it. Owners decide makes no
use of accounts, so it is the baseline a rule that claims to work without identity has
to beat.

These are asserted by `goveval/headless/tests/test_plugin_example.py`. They describe
rule-based players, not people and not language models.

## Run it

Python 3, standard library only. Developed on Python 3.14. Run from the repository root.

```bash
python3 -m unittest goveval.headless.tests.test_smoke goveval.headless.tests.test_plugin_example goveval.headless.tests.test_tuning goveval.headless.tests.test_decompose
```
```bash
python3 -m goveval.headless.run game --houses 20 --seed 1
```
```bash
python3 -m goveval.headless.run gates --houses 20 --seeds 10
```
```bash
python3 -m goveval.headless.examples.quadratic --seeds 10
```

The first runs the tests. The second plays one game under majority vote and prints its
summary. The third runs the validity check on ten boards. The fourth runs the worked
example from the plug-in guide beside the two baselines.

## Players

A seat is anything that turns an observation into actions, exchanged as JSON. It can be a
rule (included), a language model, or a process you run yourselves over HTTP, a command or
a folder of files. Model usage is metered per funder, so whoever pays for a seat can be
settled from the log. See "The seat protocol" in the engine reference.

## Status and limits

- Two baseline rules and one worked example. No other mechanism has been run here yet.
- Almost every recorded game uses rule-based players. One recorded game is played entirely
  by language models (eight houses; it is in the viewer).
- The adapter for Claude is written from documentation and has not been run against the
  live service. Its price table is unchecked.
- The rule-based rich owner knows how to defend its asset under majority vote only. Under
  another rule you supply the attacker; the plug-in guide says how.
- Comments that mention "the sketch" refer to an earlier browser version of the board.
  Its drawing code is in the replay viewer (`goveval/js/`).

## The replay viewer

https://connormcmk.github.io/gov-eval/ plays recorded games back. It is served from this
repository: the pages are in `goveval/viewer-mock/` and the recordings in
`goveval/viewer-mock/data/`.

- **Runs.** Each run is a batch of games with a chart of results. Click a game to replay it.
- **Replay.** One game played back on the board, tick by tick. Sessions are marked on the
  timeline. Click an asset in the side panel to see its plume alone.
- **Agent card.** Click a house for that player's moves, votes, and (for model-played
  houses) its strategy notes and beliefs.
- **Costs.** Model usage per run.

Every asset has been running for a long time before a game starts, so its plume already
covers the ground it will ever cover. During a replay plumes do not spread or flow: when
an asset is switched off its plume fades where it lies, and when it is switched back on
it returns in the same place.

The viewer only plays recordings back; games are played in the engine. It is a working
sketch built on real game logs, not a finished product, and the scripts that turn a run
log into a recording are not in this repository yet.

## About this repository

It is generated from the authors' working repository, so changes made here directly are
overwritten at the next release. Please open an issue instead of a pull request.

## License

MIT. See `LICENSE`.
