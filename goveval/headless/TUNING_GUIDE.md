# Tuning the players

A decision rule is only tested as hard as its players play. This guide is the procedure for
making model-played seats better at playing for themselves under a given rule, and for
telling a real improvement from noise. Use it before you compare your rule with another.

The tools are in `goveval/headless/tuning/`. Python 3, standard library only. Run everything
from the repository root.

## Why the players need tuning

- **The rule-based seat was written for majority vote.** Under a rule of yours it does not
  know your actions exist. You can subclass it (the plug-in guide shows how), but then the
  result measures the strategy you wrote for it.
- **A model seat can play any rule**, because it reads the rule's own `rules()` text. Left to
  itself it plays badly: in our games untuned seats hardly bought a survey, so they never
  learned what harmed them and the group's result stayed near "nothing was decided".
- **So an untuned comparison is mostly a comparison of which rule is easier to stumble
  through.** Tune the seats under each rule by the same procedure and the same number of
  games, then compare.

## What is tuned, and against what

| | |
|---|---|
| What changes | The **playbook**: advice text shown to a seat every turn (`"playbook"` in the seat's settings). Other seat settings (`recall`, `analyst`) can be tried the same way |
| What does not | The rules text. It is the same for every seat. Change it only when seats turn out to have misread it, and then for everyone (step 6) |
| The objective | **A house's own standing**: its wellbeing plus what its coin is worth at the end (`summary["standings"]`). Never the group's result |
| Why not the group's result | The eval asks what a rule delivers when each player looks after itself. A playbook chosen because it raises `performance` assumes the answer |

Three terms used below:

- **Holder**: a house whose seat was given the variant being tried. **Others**: the rest.
- **Reference game**: a game on the same board in which no house holds the variant.
- **Edge**: the holders' change in standing minus the others' change, each measured against
  the same house in the reference games. Positive means holding the variant made a house
  better off *than its neighbours*, which is a private reason to adopt it. A variant can
  raise every house and have no edge at all.

## The loop

### 0. Fix the shape of a game

Small and cheap: 8 houses, 5 rounds, two or three boards (a board is a seed), one inexpensive
model. A game of that shape is 88 model calls (8 houses × 5 rounds × 2 phases, then one
report each), each with a prompt of a few thousand tokens. Keep two or three further boards
aside and do not look at them until step 7.

### 1. Lay out and play a round

A round is a file. This one plays two reference games per board, and tries one playbook
with four of the eight houses holding it:

```json
{"shape": {"houses": 8, "rounds": 5, "mechanism": "townhall", "model": "haiku"},
 "seeds": [1, 4],
 "reference": 2,
 "variants": {"measure": {"variant": {"playbook_file": "goveval/headless/tuning/playbook-measure.txt"}, "k": 4}}}
```

`playbook_file` is read relative to the round file. Save that as `round1.json` at the
repository root, then:

```bash
python3 -m goveval.headless.tuning.layout rounds/round1 round1.json
```

That makes one folder per game. A variant with `"k": 4` on 8 houses gets two games per
board, with the other four houses holding it the second time; `"k": 2` gets four. **Every
house holds the variant once.** Without that rotation the score cannot tell the variant
from where its holders happen to live (see "What went wrong for us").

For your own rule, name its module and its registered name in `shape`:
`"plugin": "my_rule", "mechanism": "mine", "mechanism_args": {...}`.

Play each game:

```bash
python3 -m goveval.headless.tuning.play rounds/round1/ref-s1-r1
```

How the seats reach a model is the `"client"` entry of `shape` (see "Giving the seats a
model"). Games are independent, so play as many at once as your model access allows.

### 2. Read what the players did and said

```bash
python3 -m goveval.headless.tuning.reports rounds/round1 --full
```

Per game: what each house did, every action that was refused and why, and each seat's
end-of-game report: what raised its standing, what lowered it, what it found unclear in
the rules, and the playbook it would want next time.

### 3. Propose variants

Proposals come from three places. Try all three; which one pays changes as you go.

| source | what it is | when it worked for us |
|---|---|---|
| The players | A playbook taken from a seat's end-of-game report | From an untuned start. Later, most of them would have undone the change that produced the gain |
| An observer | Someone, or a model, reads many games' logs and reports and writes advice | For advice no single seat sees the point of, such as making use of what others publish |
| The rules alone | Advice reasoned out from the rules text without looking at any game | Poorly. Our one attempt cost its holders and everyone else |

Write advice as instructions a seat can carry out this turn. "Use the rows others post" did
nothing in our games; "every turn, set `analyst_use` to every account listed in
`rows_posted_by`" was followed and changed the result.

### 4. Score, and decide

Add the variants to a new round file (with the current best playbook as `shape.base`, so
every seat starts from it), lay it out, play it, then:

```bash
python3 -m goveval.headless.tuning.score rounds/round2
```

It prints the reference games' `performance` per board, how much a house's standing moves
between two plays of the same game with nothing changed, and one row per variant:

```
| variant | games | holders | others | edge | performance |
```

`holders` and `others` are changes in a house's own standing against the same house in the
reference games, as mean (± error).

Read a row like this:

| holders | edge | meaning | what to do |
|---|---|---|---|
| up | above zero by more than twice its error | A private gain. A selfish player adopts it | Put it in the base |
| up | within error of zero | It lifts every house alike. No house does better than its neighbours by holding it | Yours to rule on. We put such advice in the base when every house was better off with all holding it than with none, and then tested whether it holds (step 5) |
| down | any | It costs its holders | Drop it |
| flat | above zero | Holders gain nothing but the others lose: a way to do better than your neighbours without doing better yourself | Record it. It is a weakness of the current base, and of the rule if the rule lets it pay |

**Before you read a row, check that the holders did what the variant told them**
(`reports` shows what each house did). A variant its holders ignored scores as "no effect",
and that says nothing about the advice. It happened to us with an instruction the seats
seemed to find against their interest: most of them did not carry it out.

The error after ± is over games, because the houses in one game rise and fall together. With
four games it is rough; a result you mean to build on deserves eight. Any difference smaller
than the movement between two plays of the same game is noise.

`performance` is in the table so you can see what the group got. It is not what you select
on.

A later round that keeps the same `shape.base` does not need its own reference games: set
`"reference": 0` in its round file and score the rounds together
(`score rounds/round2 rounds/round3`). Reference games are matched to variants by board, so
never score together rounds whose base, rules text or game shape differ.

### 5. Test whether the base holds

Once every seat holds the current best playbook, try the deviations a selfish player would
think of: stop paying for whatever the playbook asks everyone to pay for, stop sharing,
take the other side of a bribe. Give each to 1, 2 and half of the houses in turn (`"k": 1`,
`"k": 2`, `"k": 4`). A playbook that is beaten by a deviation at `k = 1` is not what selfish
players would settle on, and the result you get with everyone holding it flatters the rule.

For rule-based seats the same test is one command (here the deviation is a seat that never
spends its coin):

```bash
python3 -m goveval.headless.adoption --variant '{"kind": "null", "reserve": 1000000000}' --seeds 10 --k 1 5 10 20
```

### 6. Check whether the seats misread the rules

Read the `rules_unclear` lines and the refused actions. If seats lost standing because the
rules text was unclear, that is a fault in the text and no playbook should paper over it.
For the game's own text, open an issue. For your rule's text (`rules()` in your plug-in), fix
it, then play the reference games again: games played before and after a change to the text
are not comparable.

### 7. Check on boards you did not tune on

Play the final playbook and no playbook, twice each, on the boards you kept aside. A
playbook that only works where it was tuned has learned the boards.

### 8. Report

With any result from tuned seats, give: the playbook's text, the score table, the game
shape, the model, how many games the tuning took, which boards were kept aside, and the
`decompose` table for the final games (next section). When
you compare two rules, give each the same procedure and say how many games each one got.

## Where a game fell short

`performance` is 1 only when the best arrangement is adopted at the first session and held.
Nobody can know that arrangement by then, because a survey ordered in round 1 comes back
after the first decision. So every game falls short of 1 for reasons that have nothing to
do with its rule, and the players' measuring and the rule's deciding are mixed together in
one number. `decompose` separates them:

```bash
python3 -m goveval.headless.tuning.decompose rounds/round2/*/
```

It prints one row per game and a pooled row per round folder:

```
| game | rule | rows | performance | ceiling | horizon | information | aggregation | play |
```

| term | what was lost | whose doing |
|---|---|---|
| `horizon` | The first round, decided before any survey is back. `ceiling` is 1 minus this: the most any rule could score on that board in that many rounds | Nobody's. It depends on the board and the number of rounds |
| `information` | Surveys nobody bought. It is the gap between the ceiling and a planner that pools every survey row the seats held between them and picks the arrangement best for everyone | How much the seats measured and shared |
| `aggregation` | The gap between that planner and the game's own rule applied to seats that each take the side their analyst's estimate favours, and do nothing else | The rule |
| `play` | The rest: seats that did not act on their own estimates (abstaining, trading, misreading the rule), or did better than them | How the seats used the rule |

The four add up to 1 minus `performance` in every game. Any of them can be negative: a
lucky guess in round 1 beats the ceiling.

How to use it while tuning:

- Judge a playbook against the `ceiling`, not against 1.
- A large `information` term means the seats are not measuring. Fix that first: the other
  terms say little until they do.
- A large `play` term is the playbook's to fix. `aggregation` is what remains to be said
  about the rule once the seats know what they want and say so.

**For a rule of your own, `aggregation` prints n/a** until you tell the tool how your rule
decides when every seat simply takes its own side. That is one function, registered under
your rule's name in `decompose.SINCERE`; the file's header gives its arguments. A rule in
which seats stake or bid amounts needs you to say how much a sincere seat puts in, and the
tool will not guess. Until then `play` holds the two terms together. Seats without an
analyst leave no estimates in the log, so the term is n/a for them too.

Three limits. The planner is told where each asset's plume reaches and has only the effects
to learn, so `information` is a low figure. The split between `aggregation` and `play` is
soft: the sincere side is worked out from the estimates each seat's analyst logged under the
arrangement the game was actually in, and seats often do better than those estimates;
`horizon` and `information` do not depend on it. And the tool has been checked only on plain
games: logs with an outsider, a rich owner or certified surveys are untried. A row marked
`!` did not reproduce the performance its own log recorded, so do not read it. The file's
header lists every assumption.

## Giving the seats a model

`shape.client` takes any client kind the engine has (see "The seat protocol" in the engine
README):

| kind | use it when |
|---|---|
| `{"kind": "anthropic", "model": "..."}` | You have a key for that service in the environment |
| `{"kind": "openai", "base_url": "...", "model": "..."}` | Any server that speaks the OpenAI chat protocol, local runners included. A model that takes most of a minute per turn makes a game take an hour |
| `{"kind": "command", "argv": [...]}` | Any command that reads the prompt on standard input and prints the reply |
| left out | A **mailbox**: each prompt is written to a file in the game folder and the game waits for a reply file |

The mailbox is how a coding agent with no key of its own plays the seats: it starts a fresh
sub-agent for every prompt. Start the games in the background, then repeat:

```bash
python3 -m goveval.headless.tuning.pending rounds/round1/*/
```

It prints `DONE`, `WAIT`, or one line per open question, `PROMPT_FILE|ANSWER_FILE`. Instructions
you can hand to the agent that answers:

> Run the `pending` command. For every line it prints, start one fresh sub-agent, all of
> them at the same time, each told only this: "You are one player in a game. Read
> PROMPT_FILE; it holds the rules, what you can see, and the format of the reply. Decide your
> move. Write your reply, exactly one JSON object and nothing else, to ANSWER_FILE. Read no
> other file." When they have all returned, run the command again. Stop at `DONE`. Never
> read a prompt or write an answer yourself.

Three things matter there. Each sub-agent must see one prompt and nothing else, or seats
learn each other's private information. The agent running the loop must not answer for a
seat, or every seat is the same player. And a sub-agent that could not be started (agent
harnesses cap how many run at once) has to be started again until it has run: a seat that
silently misses a turn is a different game.

Check also what a sub-agent sees before its prompt. A coding agent's sub-agents usually
start with that agent's standing context: project instruction files, memory, tool lists.
If any of it describes your rule or your hopes for it, every seat has read it. Run the
loop from a folder whose instruction files say nothing about the rule, or say in your
report that the seats had that context.

This route is expensive. A sub-agent carries its harness's own overhead on top of the
prompt, and in our runs a game cost several times what the same 88 calls cost through a
key. Use it when it is what you have.

If you are signed in to a vendor's command-line tool, use that before the mailbox: it is a
`command` client, and in our runs it cost far less than sub-agents, though a game took
longer. When the tool is itself a coding agent, point `argv` at a small wrapper that
changes to an empty folder and runs it with its tools and settings switched off, so the
seat sees the game's prompt and nothing else. `tuning/seat-cli.sh` is the one we used; its
header shows the `client` block. Run from the repository, the tool loads the same
instruction files a sub-agent does.

## What went wrong for us

Each of these cost us games under majority vote with a small model. None is pinned by a test,
so take them as warnings, not results.

- **Board position passed for an effect.** With the same four houses always holding a
  playbook, its edge looked clearly positive. Those houses did better on that board whoever
  held the playbook. Rotating the holders removed the edge entirely.
- **"My standing rose" and "I did better than those who did not adopt" gave different
  answers** for every playbook we tried at first. Measuring is a public good: the advice
  that helped most helped every house alike. Report both columns.
- **One game is not a measurement.** Before tuning, two plays of the same board ranged from
  nothing achieved to about half of what was achievable. After tuning, repeats agreed closely.
- **Publishing did nothing until someone was told to read.** Seats posted their survey rows
  when asked and no seat used anyone else's until the playbook said how.
- **The stock analyst is a calculator.** With `"analyst": true` (the default here) a seat is
  handed a fit of what each externality does to it, from the rows it has. It does not buy
  surveys or decide anything. Without it, model seats spend their turns on arithmetic and
  the result says little about the rule.

## A playbook to start from

`goveval/headless/tuning/playbook-measure.txt` is where our tuning under majority vote ended.
Most of it is about measuring and pooling evidence, which every rule needs. Two lines assume
majority vote: line 2 names `roll_call`, an action of that rule, and line 6 speaks of votes.
Take those out or reword them for your rule: seats given advice that names an action their
rule does not have report it as unclear and lose turns to it. Whether the rest helps under
your rule is the first thing to measure: play it as a variant held by every house before
writing anything of your own, then add advice about your rule's own actions as the next
variant.
