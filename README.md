# Horseman CRM

**The headless CRM.** A free CRM that lives in Claude. No app to log in to, no seats, no bill.

You talk to Claude. Horseman builds a CRM around your business from your inbox, a spreadsheet or a sentence, keeps it current, and draws whatever you need to see.

![The live page: what to do today, who has gone quiet, and a box to say what happened. Made-up company](plugin/docs/live.png)

## Install

In Claude Code:

```
/plugin marketplace add MarkLernReBar/horseman-crm
/plugin install horseman-crm@horseman-crm
```

Then say **"set me up"**, or "build me a CRM" and a sentence about your business.

**[What it does, what it doesn't, and what happens to your data](plugin/README.md)**

## What is where

| Folder | |
|---|---|
| `plugin` | The plugin itself. This is all that gets installed |
| `tests` | `python3 -m unittest discover -s tests`. Node adds the checks that the page and the scripts agree; `CRM_TEST_DATABASE_URL`, an empty Postgres, adds the database |
| `quality` | How well does Claude actually use it? `python3 quality/run.py` gives it 56 messy real-world requests and checks the CRM afterwards, not just the reply. It uses your own Claude Code account |
| `tools` | The one style source for the page and every view, and the script that builds both |

## Contributing

Please run the quality tests with any change to a skill, and add a case for anything Claude got wrong for you. Starter designs for trades and industries we don't know are especially welcome in `plugin/skills/build/starters`.

MIT license. Not affiliated with any of the products named here.
