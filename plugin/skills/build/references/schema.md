# Schema reference

`crm.json`, top level:

| Key | What |
|---|---|
| `name` | The business or person |
| `currency` | One currency, e.g. `"GBP"`. Amounts in another are refused, not converted |
| `timezone` | e.g. `"America/New_York"`. Decides what "today" and "overdue" mean |
| `phone_prefix` | Added to numbers written without one, e.g. `"+1"` |
| `date_order` | `"mdy"` or `"dmy"`, for dates like 03/04/2027. Without it those are refused |
| `people` | `[{"id":"ana","name":"Ana Ruiz","email":"ana@x.com"}]`. With two or more, every write needs `--as`. For a database copy: `"sees": "own"`, `"takes_leads": true` (see the grow skill) |
| `activity_kinds` | What can be logged, e.g. `["note","call","email","site visit"]` |
| `rules` | What happens by itself: see the extend skill |
| `targets` | What should be won: `{"every": "month", "team": 60000, "people": {"ana": 25000}}`, or per `week` or `quarter`. `"object"` when only one pipeline counts. Shown by `pipeline --by` |
| `letterhead` | For quotes and receipts: `lines` (address, phone), `terms`, `receipt_note`, `valid_days`, and `tax_name`, `tax_rate` (0.2), `tax_included`. Only what they told you |
| `systems` | Connected systems and what each owns: see the connect skill |
| `objects` | The rest of this page |

## Objects

```json
"job": {
  "means": "One piece of work, from first enquiry to paid",
  "title": "name",
  "value": "price",
  "stale_days": 14,
  "allow_same_name": false,
  "was": ["project"],
  "fields": { }
}
```

- `title` (required): the text field people call it by.
- `plural`: when adding an s is wrong, e.g. `"people"`.
- `value`: the money or number field that `pipeline` adds up. Not a formula: use a field someone fills in.
- `stale_days`: silence limit for objects without stages, or stages without their own.
- `allow_same_name`: turn on for people when shared names are common.
- `was`: former names, so old entries follow.

Names use lowercase letters, digits and underscores. SQL words such as `order` and `group` are refused; use `work_order`.

## Fields

`{"type": "...", "means": "...", ...}`

| Type | Holds |
|---|---|
| `text` | Anything |
| `number`, `money` | Reads `12,000`, `$48k`, `1.234,56` |
| `date`, `datetime` | Also reads `today`, `+3d`, `+2w` |
| `bool` | yes or no |
| `email`, `phone`, `domain`, `url` | Cleaned to one form, so matches are found |
| `choice` | One of `options`: strings, or `{"name","means"}` |
| `stage` | The pipeline. One per object |
| `link` | Another record: `"to": "company"`, or several object names |
| `person` | Someone in `people` |
| `formula` | Worked out from other facts: `"sql": "price * 1.0 / units"`, and `"as": "money"` to show it as money. Never set by hand |

Add to any of them: `many` (a list), `unique` (blocks duplicates; also works as a way to look the record up),
`required` (reported when missing, does not block), `default`, `was`,
`from` (the system that owns it, e.g. `"stripe"`; only changes sourced from there are accepted).
Add to dates: `deadline` (appears in the brief from 14 days before until the record closes). A renewal is on a record that is already won: use a rule with `date` and `days_before` for it.

A `bool` called `do_not_contact` is respected by `brief`, `calls`, `merge` and `--sendable`, and `check` asks when someone was contacted after it was set.

## Stages

```json
{"name": "quoted", "kind": "open", "means": "They have a price in writing",
 "needs": ["price"], "stale_days": 5,
 "on_enter": {"task": "Chase quote: {title}", "in_days": 3, "owner": "{owner}"}}
```

`"was": ["old name"]` renames a stage, or an option of a `choice`, and its records follow. `kind` is `open`, `won` or `lost`, and is required. `p` is a chance of winning (0 to 1) they chose themselves;
leave it out, because an invented number makes an invented forecast. After ten closed records went through a stage, its real win rate is used instead. The task goes to the record's person unless `owner` names someone. `needs` blocks entry
until those fields are filled. The first stage listed is the default for new records.
