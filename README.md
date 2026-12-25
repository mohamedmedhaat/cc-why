# cc-why

See what really used up your Claude Code limit.

For people on a Claude plan who hit the limit and want to know the reason, not just the number.
`cc-why` reads the chat records that Claude Code already keeps on your computer and splits their
cost by cause. It only reads: no network, no account, no dependencies.

This is its output on made-up records (`examples/make_demo.py`):

```
$ cc-why --root demo
Last 7 days: weight $16.26 at API prices (a yardstick, not a bill)

CHATS: 97% of all use | 2 file(s), 218 steps, 150k tokens in an average step
    5.1%  thinking
   10.3%  writing answers and tool calls
   38.7%  re-reading the chat at each step
   43.0%  saving the chat to the cache
  -- what was re-read
   16.3%  result: file reads
    9.0%  Claude's own answers and tool calls
    6.8%  result: shell
    ...
  -- why it was saved
   18.3%  saved again: pause over 1 hour  (2x)
   10.7%  new: result: file reads
    ...
```

Here two breaks of more than an hour cost more than all the thinking and writing together, because
the whole chat had to be saved to the cache again after each one.

## Install

Python 3.10 or newer.

```
pipx install git+https://github.com/mohamedmedhaat/cc-why        # or: pip install git+...
```

## Use

```
cc-why                # the last 7 days
cc-why --days 1       # the last 24 hours
cc-why --json         # every cause, for your own charts
cc-why --root DIR     # records kept somewhere else (default ~/.claude/projects)
```

To try it without records of your own, in a copy of this repository: `python examples/make_demo.py demo && cc-why --root demo`

## How it differs from ccusage

[ccusage](https://github.com/ryoppippi/ccusage) tells you **how much**: tokens and cost per day,
week, month or session, for many coding tools. `cc-why` tells you **why**, for Claude Code only.
Use ccusage to follow your spending and `cc-why` to decide what to change.

## How it works

Claude Code sends the whole chat to the model again at every step. A file that was read once is
therefore paid for many times. For each chat, `cc-why` keeps a ledger of the context:

1. What arrived before a step (shell results, files, pictures, your messages, the tool list) is
   measured in characters.
2. The real token count of the step comes from the record. Its growth is shared among the new
   arrivals in proportion to their size.
3. The cost of re-reading is charged to everything in the ledger, and the cost of saving to what is
   new, or to the reason the whole chat was saved again (a pause, a summary, a model switch).

The code is in that order: `records.py` (reading), `ledger.py` (the calculation), `report.py`.

## What the numbers mean

- **The dollars are weights, not a bill.** They are what the same tokens would cost at
  [Anthropic's API prices](https://platform.claude.com/docs/en/about-claude/pricing), read on
  25 December 2026: for example $4 per million input tokens for Opus 5.6 and $20 for output, cache
  reads at 0.05x the input price, cache writes at 1.25x (5 minutes) or 2x (1 hour).
- Anthropic does not publish how a plan limit counts tokens. That it follows the API prices is an
  assumption. Compare the shares; do not read the total as a percentage of your limit.

## Limits

- Token totals are exact; the split **by source** is an estimate, because records hold text and not
  its token count. Every picture counts as 5,500 characters and every document as 20,000.
- The record format is not documented and changes. Sources it does not know appear as "app
  reminders" or "other".
- Prices live in `rates.py` and need an edit when they change. Steps by an unlisted model are left
  out and counted at the end of the report.
- A forked or resumed chat can repeat older steps in a second file. They are then counted twice.
- Only this computer is read. Use on the web or on another machine is missing.

## Tests

`pip install . && python -m unittest`. One test works out the cost of two steps by hand.

## Licence

MIT, see [LICENSE](LICENSE).
