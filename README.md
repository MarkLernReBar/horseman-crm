# Horseman CRM

**The headless CRM.**

There is no app to log in to, no seats and no bill. You talk to Claude. Horseman builds a CRM around your business, keeps it current, and draws whatever you need to see.

> "Build me a CRM. Here's our website and the spreadsheet we've been using."
>
> "Just got off the phone with Dana at Hartley. Eleven trucks, wants them inspected before March, Sam signs off."
>
> "Whenever a job is paid, remind me to ask for a review."
>
> "Make me a page for Friday's meeting: what's open, what's stuck, what we won."

Or connect your email and say **"set me up"**. A few minutes later your own business is in it: live deals, who has gone quiet, and what you promised and forgot.

![The live page: what to do today, who has gone quiet, and a box to say what happened. Made-up company](docs/live.png)

![A saved view: a pipeline board, tasks and recent activity](docs/overview.png)

## What it does

- **Fills itself from your inbox.** It reads a year of sent mail and your calendar, works out who you do business with and where things stand, leaves your private life out, and shows you before keeping anything.
- **Lives on your phone.** Put it on a live private page with one request. Say what happened, check what it understood, save. Drag a deal. Share it, and your team works in the same one. No server to set up.
- **Learns from your calls.** Connect Zoom, Granola, Gong or Fireflies. After a call it writes the notes, adds what you promised as tasks, and moves the deal when the other side plainly agreed. It shows you the words behind each change, and any of it can be undone.
- **Prepares you for the next one.** It reads your calendar and has each call ready before you sit down: what to aim for, where you left off, what you still owe them, what to ask.
- **Builds itself.** Give it a website, a spreadsheet or a sentence. It designs the objects, fields and stages for your business, not a generic one: *trucks* and *bays* for a repair shop, *units managed* for a property manager.
- **Updates itself.** It logs your email, meetings and call notes through the connectors you already use. Put it on a schedule and it does that daily, asking only about what needs a decision.
- **Improves itself.** It notices the field nobody fills, the stage that never happens, and the fact you keep writing in notes that deserves a field of its own, then suggests the change with the evidence.
- **Draws anything.** Boards, dashboards, charts, customer pages. Save the ones you like. Ask for a deck, a quote or a calculator and it makes that from your data.
- **Connects if you want.** HubSpot, Stripe, a support desk, a spreadsheet: anything Claude can reach. You decide which system owns which fact. Nothing has to be connected.
- **Does what you tell it, every time.** Rules run in code, not from an AI's memory. For work that needs judgment, write down how you do it and Claude follows that.

## Install

In Claude Code:

```
/plugin marketplace add MarkLernReBar/horseman-crm
/plugin install horseman-crm@horseman-crm
```

It needs Python 3.8 or later, and nothing else. Then say **"build me a CRM"**.

## The skills

| Skill | For |
|---|---|
| `start` | The first five minutes: from your inbox to a working CRM |
| `live` | The live page, for your phone and your team |
| `build` | Creating the CRM, and changing its design later without losing data |
| `crm` | Every day: look up, add, log, follow up, ask |
| `capture` | Logging recorded calls, email and calendar |
| `connect` | Tying in other systems and keeping them in step |
| `import` | Moving in from HubSpot, Salesforce or a messy Excel sheet, with the notes, calls and tasks, and out again |
| `view` | Boards, dashboards, pages and anything else to look at |
| `grow` | A real database when it gets big, and the right tool for forms, sequences, routing, permissions and signatures |
| `extend` | Rules, calculated fields, scores, playbooks, and reviewing its own design |
| `brief` | What to do today, pipeline review, call prep, clean-up |
| `autopilot` | Doing the above on a schedule |

## How it works

Your CRM is a folder of text files that you own, or a private live page or a Postgres database that holds the same thing, or any of them kept in step:

```
crm/
  crm.json          the design: objects, fields, stages, rules, connected systems
  CRM.md            how you work, in plain words, and what Claude may do alone
  log/you.jsonl     every change ever made, one per line
  views/            saved views
  plays/            how you do things
  crm.py            the script that reads and writes it all
  AGENTS.md         instructions for any other AI agent
```

The log is the source of truth. Each command replays it into a temporary in-memory database, answers, and throws the database away. That gives you:

- **History and undo.** Who changed what, when, and where the fact came from. Any change can be reversed, with everything its rules did.
- **Teams without a server.** Each person writes only their own log file, so a shared private git repository or synced folder merges cleanly. (With git, use `git add -A`: a person's first change is a new file.)
- **No lock-in.** It works without this plugin and with other agents, and exports to CSV, JSON or SQLite.

The script does what a language model shouldn't be trusted to do from memory: stop duplicates, enforce your stage rules, protect facts another system owns, and add up money.

## What it doesn't do

- **Nothing happens by itself between runs.** No web forms, email sequences or instant lead routing of its own. When you need one, `grow` suggests a connector that does it, such as Tally, Reply.io or Zapier, and ties it in. Most need their own account.
- **Saved views are snapshots.** They show when they were made. The live page is always current, except for calculated fields and automation rules, which catch up when Claude next opens the CRM.
- **No per-person permissions in a folder or on a page.** Anyone who has it can read all of it. With a Supabase database, people can be limited to reading their own records.
- **It suits small teams.** In our test, with 33,000 records and 50,000 activities, everyday commands took two to three seconds. From about 100,000 entries it suggests a Postgres database such as Supabase and keeps it in step: questions there took milliseconds in the same test. Changes still take a few seconds.
- **It needs somewhere that lasts.** A live page, a database such as Supabase, a folder on your computer or a private git repository. Claude's cloud workspace is temporary. The live page needs a Claude plan and app that can publish artifacts with a database, and holds about 100 MB.
- **It can be wrong.** Claude reads your mail and notes and makes judgments. That is why every fact has a source and every change has an undo.

If you depend on something in this list, keep your hosted CRM. Horseman can sit beside it.

## Privacy

The scripts make no network connections, and there is no Horseman server, account or telemetry. Views are single files that load nothing from the web. What Claude reads from your CRM goes to Claude, as with anything you show it. The live page is a private artifact in your own Claude account: its data sits with Anthropic, not with us, and someone who can only view the page can't read it. What you type in its box goes to Claude with the records it seems to be about. Connected systems are reached through connectors you have turned on yourself. Writing to them happens only when you ask, or under a rule you have set.

No skill sends messages for you. `purge` erases a person from the folder, history included; it can't reach backups, synced copies or git history. Your CRM holds other people's details, so keep it out of public repositories, and look at a view before you share it.

## Use it without Claude

```
python3 crm.py --help
python3 crm.py view overview
python3 crm.py sql "SELECT stage, count(*), sum(amount) FROM deal GROUP BY stage"
```

## Contributing

The live page and every view share one style file. To restyle them, edit the source stylesheet in the tools folder and run the script beside it. The typefaces, Libre Caslon Condensed and Instrument Sans, are included under the SIL Open Font License.

Python standard library and plain JavaScript, nothing to install or build. Tests: `python3 -m unittest discover -s tests` (Node adds the checks that the page and the scripts agree).

How well does Claude actually use it? `python3 quality/run.py` gives it 56 messy real-world requests and checks the CRM afterwards, not just the reply. It uses your own Claude Code account. Please run it with any change to a skill, and add a case for anything it got wrong for you. Starter designs for trades and industries we don't know are especially welcome in `skills/build/starters`.

MIT license. Not affiliated with any of the products named here.
