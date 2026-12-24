---
name: extend
description: >
  Teaches a Horseman CRM new tricks, and lets it improve its own design: automation rules,
  calculated fields and scores, playbooks for how this business does things, and a regular review of what the
  data says should change. Use when the user says "whenever a deal closes, do", "remind me 60 days before renewal",
  "score my leads", "calculate", "this is how we onboard a customer", "automate", "what should we change about our CRM",
  "improve it", or corrects the same thing twice.
---

# Extend

Follow `${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md` for finding the folder. Rules, formulas and fields live in
`crm.json`: change them as `${CLAUDE_PLUGIN_ROOT}/skills/build/SKILL.md` describes under "Changing it later".

| They want | Use |
|---|---|
| "Whenever X, do Y", with no judgment needed | A **rule**. The script runs it, every time |
| A number worked out from other facts | A **formula** |
| "This is how we do X", with judgment in it | A **play**. Claude reads and follows it |
| To see it | A view (horseman-crm:view) |
| To hold a new kind of fact | A field or object (horseman-crm:build) |

## Rules

```json
"rules": [
  {"name": "kickoff",  "when": {"object": "deal", "enters": "won"}, "then": [{"task": "Book kickoff with {company}", "in_days": 1}]},
  {"name": "renewal",  "when": {"object": "company", "date": "renewal", "days_before": 60}, "then": [{"task": "Start renewal talk: {title}"}]},
  {"name": "sign-off", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": ">=50000"}, "then": [{"task": "Get Sam's sign-off on {title} at {amount}", "owner": "sam"}]},
  {"name": "cooling",  "when": {"object": "deal", "quiet_days": 21}, "then": [{"set": {"temperature": "cold"}}]}
]
```

- `when`: an `object`, and one of `created`, `enters` (a stage), `changed` (a field), `logged` (an activity kind), `date` with `days_before`
  or `days_after`, or `quiet_days`. With `days_before` it still fires late, until the date has passed.
- `if`: fields that must hold: a value, `>=50000`, `!=lost`, `set`, `empty`. All must be true.
- `then`: any of `task` (with `in_days`, and `owner`: a person or a field such as `{owner}`; without it, whoever has the record), `set`, `add` (`{"object","set"}`). `{title}`, `{today}` and `{field}` are filled in.

Rules never set off other rules. The first four kinds run the moment it happens, on the live page too. `date` and `quiet_days` wait for `crm.py tick`, which runs
with the brief and autopilot, and fires each one once. For a stage that always makes one task, `on_enter` on the stage is simpler, and fills in `{title}` and `{field}` too.
A rule can't send, post or pay: it makes a task, and a person or a play does the rest.

## Formulas

```json
"per_truck": {"type": "formula", "as": "money", "sql": "price * 1.0 / trucks"},
"lifetime":  {"type": "formula", "as": "money", "sql": "(SELECT sum(price) FROM job j WHERE j.fleet = fleet.id AND j.status_kind = 'won')"},
"score":     {"type": "formula", "means": "0 to 100. Fit, size, and heard from lately", "sql": "coalesce(fit='strong',0)*50 + min(coalesce(trucks,0),100)*0.3 + coalesce(last_activity_at > date('now','-30 day'),0)*20"}
```

One empty part makes the whole sum empty, so put `coalesce(x,0)` around each. Any SQL expression over the record's own columns, or a subquery over other objects. It is worked out fresh each time, so it is never stale, and it works in
`list --sort`, views and `sql`. Build a score from what separated wins from losses, show the user the reasoning, and check it against closed deals before anyone trusts it.

## Plays

A markdown file in `plays/`, named for the job: `onboard-customer.md`, `win-back.md`, `weekly-report.md`. Write it when the user explains how something is done, or
when you have done it the same way twice. Say when to use it, the steps, what good looks like, and what needs their yes. Half a page.

```markdown
# Onboard a customer
Use when a deal is won.
1. Read the deal's notes. List every promise made in the sale.
2. Make tasks: kickoff within 3 days, first inspection within 10.
3. Draft the welcome email from the promises. Show it; don't send it.
Good: they never have to repeat something they told us while buying.
```

A play can use anything Claude can reach. It never gives permission for something they haven't agreed to.

## Improve itself

`crm.py learn` shows what the data says about the design: fields nobody fills, text that is really a list of choices, stages never used, real win rates next to the assumed ones,
how long silence is normal, and recent notes. Read those notes for the important thing: **facts people keep writing down that have no field.** "Two yards" three times means locations matter here.

Turn it into at most three changes, each with its evidence: "9 of your last 25 calls mention fuel cards. Track which one they use?"

- **Additions** (a field, an option, a view, a formula, a clearer `means`) you may make alone if `CRM.md` says so. Use `schema apply <file> --additive`, which refuses anything more. Rewording a `means` counts as more.
- **Anything else**, such as removing, renaming, changing stages, `p` or `stale_days`, and any new rule, needs their yes.

After adding a field, fill it from the notes already there, with a `source`. `schema revert` puts the last design back.

**When corrected, learn.** If the user fixes how you filed something, fix the record and then the cause: a clearer `means`, or a line in `CRM.md`. They should never have to say it twice.
