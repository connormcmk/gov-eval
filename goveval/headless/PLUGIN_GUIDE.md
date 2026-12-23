# Bringing your own decision rule to the eval game

This guide is for someone who has a governance mechanism and wants to run it on the same
boards, against the same agents and the same score as the baselines here. You write one
Python class. The worked example, quadratic voting, is in `examples/quadratic.py` (about
80 lines for the rule itself) and is walked through below.

Every figure in this guide is asserted by `tests/test_plugin_example.py`.

```bash
python3 -m unittest goveval.headless.tests.test_plugin_example
```
```bash
python3 -m goveval.headless.examples.quadratic --seeds 10
```

## The game in one paragraph

A board has **houses** and **assets**. Each house is a player. Each asset is on or off;
while on it pays coin to its owners, adds to the supply of a good everyone benefits from,
and spreads an **externality** over the map that helps or harms the houses it reaches.
How much each kind of externality helps or harms is hidden and redrawn every game.
Players see only their own total wellbeing each **tick** (one step of the clock), and can
pay for surveys that measure how much of each externality is where. A game is ten
**rounds**. In each round the players talk, pay each other and act; then the **decision
rule** turns the round's actions into an on/off state for every asset; then five ticks
run under that arrangement. Every player's objective is its own wellbeing plus the coin it
ends with, and nothing else.

The decision rule is the only part you replace.

## Does your mechanism fit?

It fits if it can answer one question once per round: **which assets are on for the next
five ticks?** Three common cases:

- **Your mechanism produces amounts, weights or rankings.** Turn them into on/off inside
  your class (a threshold, the top k), and say in your rules text how.
- **Your mechanism accumulates over time** (support that builds, stakes that age). The
  class lives for the whole game, so keep state between rounds.
- **Your mechanism decides on its own schedule.** Return the current arrangement
  unchanged in rounds where nothing passes. The benchmark could have acted every round,
  so a rule that is slow to act scores lower for it. That is deliberate.

It does not fit, yet, if it needs to change something other than which assets run (taxes
on assets, payouts, who owns what, the rules themselves). Tell us; that is a change to
the game, not a plug-in.

## What you write

Subclass `Mechanism` (`mechanisms.py`). One instance is created per game.

| member | when it is called | what it does |
|---|---|---|
| `name` | | the key the rule is registered and reported under |
| `new_accounts` | | `True` if a player may hold more than one account under your rule; `False` if the game should enforce one each for you, which is an assumption your results then rest on. See "Accounts" |
| `__init__(**args)` | once | your parameters, passed from `GameConfig.mechanism_args` |
| `rules(game)` | once, at the start | the text every player is given about your rule, including the exact JSON of each action |
| `begin_round(game)` | before each round's first phase | reset whatever lasts one round |
| `apply(game, pid, act)` | once per action a player sends that the game does not know | return `False` if the action is not yours; raise `Rejected` if it is yours but illegal; otherwise change your state and return `True` |
| `resolve(game)` | once per round, after the last phase | return `(arrangement, report)`: `arrangement` maps **every** asset id to `True` (on) or `False`; `report` is whatever your rule publishes about how the round came out (counts, prices, weights, or nothing) |
| `side_of(account, asset)` | after `resolve` | optional. `'on'`, `'off'` or `None`: which side of that asset the account came down on this round, however your rule expresses that (a vote, a bid, a stake). See "Bribery" |
| `private(game, pid)` | each time a seat is shown the game | optional. Extra keys for that seat's private view |
| `finish(game)` | once, after the last round's ticks and before scoring | optional. If your rule still holds players' coin or positions when the game ends, pay them out here, by a rule your rules text states. Final standing counts only the coin in accounts |

Register it by adding it to the table: `MECHANISMS['yours'] = Yours`. Your module can do
that itself when imported, so nothing in the engine needs editing.

### The order of a round

This is the game's loop. It is the same for every rule and assumes nothing about how
yours decides, only that it decides once per round.

1. `begin_round`
2. For each phase (by default two, labelled `talk` and `decide`): every seat is shown the
   same snapshot and replies with a list of actions. The replies are then applied one
   seat at a time, in random order, and each action the game does not know is handed to
   your `apply`. The labels mean nothing to the game: any action is legal in any phase.
   Two phases exist so that players can react to each other once before the round
   closes. A seat may send at most (number of assets + 40) actions per phase.
3. `resolve`
4. The game settles contracts and promises by asking `side_of`. **So do not clear your
   round's state in `resolve`.** Clear it in `begin_round`.
5. The arrangement is applied, and your report is published to every seat as
   `public.last_resolution.report`.
6. Five ticks run.

What the loop does fix: decisions come in rounds, and each round ends with every asset
either on or off. See "Does your mechanism fit?" above.

### What you may use from `game`

| you may read or call | for |
|---|---|
| `game.asset_ids`; `game.world.assets` (each has `id`, `type`, `active`, `owners`, `payout`, `x`, `y`) | the assets and their current state |
| `game.world.houses` (each has `id`, `x`, `y`) | where players live |
| `game.cfg` | rounds, ticks per round, and the rest of the configuration |
| `game.ledger.own(pid, account)` | checks that this player controls the account it named, and returns it. Raises `Rejected` otherwise. Call it first in `apply` |
| `game.ledger.accounts[account]['coin']` | a balance |
| `game.ledger.burn(pid, account, amount, why)` | take coin out of play. Raises `Rejected` if the account cannot pay |
| `game.ledger.transfer(pid, frm, to, amount)`; `game.ledger.mint(account, amount, why)` | move coin; put coin into play |
| `game.ledger.log(type, vis=..., **fields)` | record an event. `vis='public'` puts it in every seat's feed, a list of accounts puts it in those accounts' inboxes, `vis='gm'` keeps it for the run log only |

Three things a rule must not do, because the comparison stops meaning anything if it does:

- **Read the hidden truth.** `game.world.effects`, `game.opt`, `World.optimum()` and the
  externality fields are the answers. A rule decides from what players do.
- **Link accounts to players.** Accounts are pseudonymous. `ledger.own()` is how a player
  proves control of an account, and `private()` may look up a seat's own accounts to show
  that seat its own position. Beyond that, treat accounts as all you can see.
- **Change the world or other players' coin outside a stated rule.** Anything your rule
  charges, pays or returns must be in your rules text.

What players can prove to each other is fixed by the game, and your rule may rely on it. An
ordinary survey is private to its buyer, and whatever the buyer says about it afterwards is
a statement nobody can check. A **certified survey** (`"certified": true` on the survey
action) costs `certify_mult` times as much, five by default, and its readings are published
to every seat at once as a public `certified_readings` event. Those are the only readings a
rule can treat as fact.

Log every decision action with `vis='gm'` and `principal=pid`, as the example does. The
game strips `principal` from anything players see; the run log keeps it, and that is what
lets a run be analysed afterwards.

## The worked example: quadratic voting

The rule: each round an account may buy votes on any asset. Holding n votes on one asset
costs n × n coin. The side with more votes wins; a tie or no votes leaves the asset as it
was. The coin paid is handed back in equal parts to every account. Votes last one round.

It was chosen because it is short and uses every part of the interface, not because we
have a view on it.

**The rules text** is how a model-played seat learns your rule; it gets no other
description. State the action as literal JSON and state every limit you enforce:

```python
def rules(self, game) -> str:
    return ('DECISION RULE. Every round, each account may buy votes "on" or "off" for any asset: '
            '{"type":"qvote","from":<your account>,"asset":<asset id>,"vote":"on"|"off","votes":<whole number>}. '
            'Votes are paid for in coin, and the price rises ... holding n votes on one asset costs n x n coin ...')
```

**The action.** Check, charge, record, log, in that order, so that a refused action
leaves nothing behind:

```python
def apply(self, game, pid, act) -> bool:
    if act.get('type') != 'qvote':
        return False                                   # not mine: the game reports it as unknown
    frm = game.ledger.own(pid, act.get('from'))        # raises Rejected unless pid controls it
    ...                                                # validate asset, side, whole number, cap
    was_side, was = self.held.get(asset, {}).get(frm, (side, 0))
    if was and was_side != side:
        raise Rejected(f'{frm} already holds votes {was_side} on {asset} this round')
    cost = (was + n) ** 2 - was ** 2
    game.ledger.burn(pid, frm, cost, 'qvote')          # raises Rejected if it cannot pay
    self.pot += cost
    self.held.setdefault(asset, {})[frm] = (side, was + n)
    game.ledger.log('qvote', vis='gm', principal=pid, account=frm, asset=asset, vote=side, votes=n, cost=cost)
    return True
```

A `Rejected` is not an error in your code. The game catches it, changes nothing, and tells
the player privately why. Players, and language models especially, will send malformed
actions; the test file sends eight kinds and checks that none of them costs anything.

**The resolution** returns a state for every asset, including the ones nobody acted on:

```python
def resolve(self, game):
    arrangement, report = {}, {}
    for a in game.world.assets:
        sides = self.held.get(a.id, {}).values()
        on = sum(n for side, n in sides if side == 'on')
        off = sum(n for side, n in sides if side == 'off')
        arrangement[a.id] = a.active if on == off else on > off
        report[a.id] = dict(on=on, off=off)
    if self.refund and self.pot > 0:
        accounts = list(game.ledger.accounts)          # accounts, not players
        for acct in accounts:
            game.ledger.mint(acct, self.pot / len(accounts), 'qvote refund')
    return arrangement, report
```

The refund goes to accounts because accounts are all a pseudonymous rule can see. Whether
that is safe depends on the next section.

## Accounts: say what your rule assumes about identity

Accounts are always pseudonymous: nobody, your rule included, is told which player is
behind one. `new_accounts` settles a different question, whether a player can be behind
several.

- `False`: the game enforces one account per player for you. That is a working identity
  system, handed to your rule for nothing. The majority-vote baseline runs this way, and
  is not defined any other way; the only way to get more votes there is to pay other
  players for theirs.
- `True`: any player may open more accounts, at no cost by default. Use this if your
  mechanism claims to hold up without knowing who is who.

**A result earned with `False` and a result earned with `True` are not answers to the
same question**, and must not be set side by side as if they were. Every run's summary
records `new_accounts`, and the comparison below gives each rule one column per setting.

The example shows the size of the difference. The test `test_extra_accounts_make_votes_cheap`
has a player who wants four votes on an asset open three more accounts and pay 4 coin
instead of 16; the equal refund per account is farmed the same way. Played by seats that
all do this, the example's performance falls from 0.75 to 0.66 (table below).

Neither setting is right in general. What matters is that the setting matches what your
mechanism would face where you mean to use it, and that the reader of your result is
told which one it was.

## Bribery

Bribery belongs to the game, not to your rule, and a rule cannot switch it off. Every
player can make plain transfers, and can offer a **contract**: coin held in escrow that
pays another account only if that account comes down on a named side of a named asset
this round, and is refunded otherwise. The game decides whether a contract was honoured
by calling your `side_of(account, asset)`.

- If your rule has something that counts as coming down on one side of an asset (a vote,
  a bid, a stake), return it. In the example, an account that bought at least one vote
  "off" has come down "off".
- If accounts take no side under your rule (a lottery, a price nobody is tied to), leave
  `side_of` out. Every contract is then refunded, and bribes have to be plain transfers,
  on trust. That is a legitimate property of a mechanism, but say so when you report: it
  removes the enforceable bribe by construction, so "nobody was bribed" is not then
  evidence that the rule resists bribery.

## Seats: who plays your rule

A **seat** is whatever answers for one player: a rule, a language model, or a process
someone else runs. This is the part most likely to go wrong.

**The stock rule-based seat only knows the baselines' actions.** Put it under a new rule
and every vote it sends is refused, nothing is ever decided, and the game scores 0. (The
command line seats it by default, and the test `test_command_line_loads_a_plugin` pins
exactly this.) You have three ways to seat players under your rule:

1. **Model-played seats.** They read your rules text, so they need no code. A population
   file assigns them; see "The seat protocol" in `README.md`. Give them `"analyst": true`
   unless you mean to test the model's arithmetic: it gives the seat a calculator that
   fits what each externality does to it, from surveys the model chooses to buy and
   posted rows the model chooses to believe, and leaves every decision to the model. Without it,
   expect model seats to score far below rule-based ones for reasons unrelated to your
   rule. Any model works, including one served on your own machine. Then:

   ```bash
   python3 -m goveval.headless.run game --plugin your.module --mechanism yours --pop pop.json
   ```

   Left to themselves model seats play badly under any rule: they hardly measure, so they
   do not know what they want. `TUNING_GUIDE.md` is the procedure for improving them under
   your rule and for telling an improvement from noise. Use it before you compare rules
   on model-played games.

2. **A rule-based seat of your own.** Cheap, fast and reproducible, which is what you
   want for the first hundred games. The example subclasses the stock citizen, keeps
   everything it does to learn about the board, and replaces only its last step. After
   it has decided, `self.stakes[asset]` holds what having that asset on next round is
   worth to this seat, in wellbeing (negative if it wants it off):

   ```python
   class QuadraticCitizen(NullCitizen):
       def act(self, obs):
           out = super().act(obs)                      # surveys, estimates, and a `vote` per asset
           ...
           for a in out['actions']:
               if a['type'] != 'vote':
                   keep(a); continue
               n = int(math.sqrt(self.spend * abs(self.stakes[a['asset']]) / econ['lam']))
               ...                                     # buy n votes that way, largest stakes first
   ```

   Seats are handed to a game by a factory, a function the game calls once per seat:

   ```python
   def seats(pid, role, game):                         # role: 'house', 'rich_owner' or 'outsider'
       return QuadraticCitizen(random.Random(game.cfg.board.seed * 1000003 + sum(map(ord, pid))))

   Game(GameConfig(board=BoardSpec(n_houses=20, n_assets=10, seed=1), mechanism='quadratic'), seats).run()
   ```

3. **Seats run by you**, over HTTP, a command, or a folder of files. Same protocol as
   any outside agent; see `README.md`.

A rule-based seat's way of using your rule is a modelling choice, and it moves the result.
In the example, how many votes a seat buys is a guess with one free parameter. Report
what your seats do as carefully as what your rule does.

## Compare on the same boards

A seed fixes the board, the hidden effects and the noise. Run every rule on the same
seeds and the rows differ only in the rule (and in the last step of the seat).
`examples/quadratic.py` has the whole comparison in `compare()`:

```bash
python3 -m goveval.headless.examples.quadratic --seeds 10
```

| rule | performance, one account per player | performance, extra accounts free | assets in the wrong state at end | games that settled on the best arrangement |
|---|---|---|---|---|
| majority vote | 0.67 | not defined | 0.14 | 2 of 10 |
| owners decide | 0.73 | 0.73 | 0.17 | 3 of 10 |
| quadratic (example) | 0.75 | 0.66 | 0.17 | 3 of 10 |

Ten boards of 20 houses and 10 assets, rule-based selfish seats, no attacker. The last
two columns are for one account per player.

Read the two performance columns separately. In the first the game guarantees one
account per player, so a rule is being scored with an identity system it did not have to
provide. In the second any player may open accounts for free, and the example's seat
does: each player spreads its votes over four accounts. Majority vote has no figure
there because one account, one vote is what it is. Owners decide scores the same in both
because accounts play no part in it.

**The quadratic row says nothing about quadratic voting.** It is there to show the
output. Its seat's buying rule is a guess and was never tuned.

How to read the columns:

- **Performance.** The **best arrangement** is the set of assets that gives the most
  total welfare if switched to at the first round and held; the game computes it exactly
  and no player is told it. Performance is the welfare a run gained over leaving every
  asset on, divided by what the best arrangement gains, pooled over boards. 0 means the
  rule achieved nothing, 1 means it matched the best arrangement, and it is negative when
  the rule did worse than leaving everything alone.
- **Assets in the wrong state at end.** The fraction of assets whose final state differs
  from the best arrangement.
- **Settled.** Games that reached the best arrangement and stayed there to the end.

Welfare here counts the goods, the externalities and the payouts that follow from which
assets ran. It leaves out transfers between players, fees and consumption. So coin your
rule burns does not lower performance; it shows up in `standings_total`, the sum of
every player's final standing, which each run also reports.

Each run returns a summary with these and more (`performance`, `hamming` per round,
`rounds_to_converge`, `off_final`, `standings_total`, `events`), and writes a full event
log if you pass `runlog=`.

## Before you report a number

- [ ] `events['rejected']` is near zero. A high count means seats are not speaking your
      rule, and the result is about that, not about the rule.
- [ ] The same seeds were run under `townhall` and `laissez`. On seeds 1 to 10 at 20
      houses their figures match the table above; if they do not, something else changed.
- [ ] `resolve` returns every asset id, and a game run twice with the same seed gives the
      same summary.
- [ ] Your rule reads nothing from the hidden truth and does not link accounts.
- [ ] Every figure is given with its `new_accounts` setting, and compared only with figures
      earned under the same one. You also state whether `side_of` is implemented and what
      your seats do, including whether they open accounts when they may.
- [ ] Coin is accounted for: everything your rule takes is burnt, held, or paid out by a
      rule the players were told.

## What the harness does not do for you yet

- **The money attack is written for the majority vote.** `rich_owner` gives the most
  harmful asset an absentee owner with a large balance, under any rule. But the stock
  seat that plays that owner knows how to defend its asset only by buying council votes.
  Under your rule, your factory is asked for a seat with role `'rich_owner'` and decides
  what plays it: a model, or a rule-based attacker you write. Until you supply one, the
  `rich_owner` block of the summary describes a rich player who does not fight.
- **The validity checks and the size ladder** (`run gates`, `run ladder`) compare the two
  baselines only. Use `compare()` in the example as the pattern for your own.
- **The replay viewer** is built around the two baselines: its agent cards show `vote`
  and `set_asset` actions, and its session panel expects a report of counts on each
  side. A rule's own events are in the run log but are not drawn.
- **Model-played seats have been run twice**, most recently in an eight-house game that
  is in the viewer. Expect rough edges.
