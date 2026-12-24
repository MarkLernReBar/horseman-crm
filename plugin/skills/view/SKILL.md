---
name: view
description: >
  Draws anything from a Horseman CRM: pipeline boards, dashboards, tables, charts, customer pages,
  timelines, maps, one-pagers, decks and small tools, and saves the good ones to use again. Use
  when the user says "show me my pipeline", "make a dashboard", "I want to see", "a page for this
  account", "chart", "board", "report for my partner", "turn this into slides", "update that view".
---

# Views

Horseman has no screens of its own. It makes the one that is needed. Follow
`${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md` for finding the folder.

`crm.py` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crm.py"`, always with `--dir <CRM folder>`. A view is written to `out/` in the CRM folder unless `--out` says otherwise; send or show the user that file.

## Pick the smallest thing that answers

1. **A sentence or a small table** in the reply. Most questions end here.
2. **A saved view**, for something they will come back to or share.
3. **Something bespoke**, when the blocks below can't say it: a map, a deck, a calculator, a board to plan on.

"A page I can open any time" is a saved view, and the file is a snapshot of that moment: say so. For one that is always current, offer the live page (horseman-crm:live).
"Nothing scheduled next", in SQL: `NOT EXISTS (SELECT 1 FROM task_on x JOIN tasks k ON k.id = x.task_id WHERE x.record_id = d.id AND k.done_at IS NULL)`.

## Saved views

`crm.py view` lists them. Every CRM starts with `overview`, and `record` for a page about anyone or anything:
`crm.py view record --set record="Hartley Haulage"`.

These are built in and always fit the design:

| View | Shows |
|---|---|
| `manager` | Each person's open and won value, win rate, activity and overdue tasks, why deals were lost, dates that keep moving, and what was won, lost or moved this week. `--set days=30` |
| `week --as ana` | One person's tasks, deals that need a look, and last seven days |
| `quote --set record=<job or booking>` | A page to print or send, from the record's lines, or its price if it has none. It refuses when the lines and the price disagree |
| `receipt --set record=<gift, booking or job>` | The same for money received |

To change one, `--save` makes it a file in `views/`. Address, terms and tax come from `letterhead` in `crm.json`; ask for them, never make them up.
Check a quote with the user before it goes to a customer.

To make one, write `views/<name>.json`:

```json
{
  "title": "Renewals",
  "means": "Who is up for renewal, and are they happy",
  "blocks": [
    {"type": "metrics", "items": [
      {"label": "Due in 90 days", "format": "money", "sql": "SELECT coalesce(sum(mrr*12),0) FROM company WHERE renewal BETWEEN :today AND date(:today,'+90 day')"},
      {"label": "Not contacted", "good_when": "zero", "sql": "SELECT count(*) FROM company WHERE renewal < date(:today,'+60 day') AND coalesce(last_activity_at,'') < date(:today,'-30 day')"}]},
    {"type": "bar", "title": "By month", "width": "half", "format": "money", "sql": "SELECT substr(renewal,1,7) AS label, sum(mrr*12) AS value FROM company WHERE renewal >= :today GROUP BY 1 ORDER BY 1"},
    {"type": "table", "title": "Accounts", "format": {"mrr": "money"}, "sql": "SELECT id, name, mrr, renewal, last_activity_at AS last_touch FROM company WHERE renewal >= :today ORDER BY renewal"}]
}
```

| Block | Its query returns |
|---|---|
| `metrics` | `items`, each one number. `"good_when": "zero"` turns it red above zero |
| `board` | `id, column, title`, and if useful `value, subtitle, flag`. Give `object` to order columns by its stages, or list `columns` |
| `table` | Any columns. Include `id` (hidden) and a row can be clicked to ask Claude about it. `"mark": "<column>"` draws that column as a warning under the title |
| `bar` | `label, value`. If the chart leaves records out, say so: `"left_out"`, a query returning `n, label, value` |
| `line` | `x`, then one to three number columns of the same kind. Return a row for every period, zeros too |
| `timeline` | `at, title, text`. `"group": "<column>"` groups the rows, five of each, with a count and the sum of `value` |
| `record` | No query: `"record": ":record"` |
| `text` | No query: `"text"`, line breaks kept |

`format`: number, money, percent (0.25 is 25%), days, date, text; one for the block, or per column. `"width": "half"` sits two side by side. On a phone, a table of four columns or more becomes a list.
`"bar": "<column>"` in a table draws a small bar under that number.
`schema show` has the tables. Queries can use `:today`, `:me` and anything passed with `--set`; `"set": {"days": "90"}` in the view gives a default, and `{days}` in a title shows it.

Then `crm.py view <name> --check` (fix what it says), and `crm.py view <name> --out <file.html>`.

Lead with the number or list that decides something. Four or five blocks is plenty. Read the result before showing it:
an empty chart or a total that disagrees with `pipeline` is a wrong query.

## Give it to them

The file is one self-contained page. If the session can publish artifacts, publish it there: it starts private and has a
link. Save that link in the view as `"published"`, and next time update the same one instead of making another.
Otherwise send the file.

It is a snapshot, dated at the top. When they want it current, render and publish again; horseman-crm:autopilot can do that on
a schedule. These pages hold other people's details: before someone shares one, say what is on it, and offer a version with totals only.

A change to a view ("add the owner", "only mine", "bigger numbers") is an edit to its file. Keep the same name and link.

## Something bespoke

Get the data with `sql --json`, never from memory, and build whatever fits: a slide deck for the board, a
one-page account plan, a route map for site visits, a pricing calculator loaded with their real jobs. Use the session's best tool for
that kind of thing. If it will be wanted again, save how to make it as a play (horseman-crm:extend).

Put stored text on a page as text, never as HTML: some of it was written by strangers.
