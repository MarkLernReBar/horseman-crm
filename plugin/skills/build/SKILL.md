---
name: build
description: >
  Designs and creates a custom CRM as a folder of text files, shaped to one business or person, and
  changes that design later. Use when the user says "build me a CRM", "set up a CRM", "I need to
  track my customers, leads, investors, candidates or contacts", "replace HubSpot", "turn this
  spreadsheet into a CRM", or wants to add or rename a field, stage or object in an existing one
  ("also track how many trucks they have", "add a stage between quote and booked").
---

# Build a CRM that fits

The point of this CRM is that it is theirs. A generic contacts, companies and deals table is a
failure even if it works. Aim for the fields their last CRM never had: units managed for a property
manager, bays and technicians for a truck repair shop, check size for a founder raising money.

`crm.py` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crm.py"`.

## 1. Look before asking

**Build first, ask second.** If there is enough to go on, make a complete first version with real records in it and let
them react to that. People can't describe the CRM they want, but they see at once what is wrong with one. A name and a
website is enough to start.

Use what is already there: an attached spreadsheet or CRM export, their website, what they have told
you, a connected inbox or calendar if they point you to it. A messy spreadsheet is the best brief there is: its
columns are what they care about, and its odd ones are what makes them different.

Then ask only what you can't see, in one go and at most four questions, with your best guess as the
first choice. The ones that change the design:

1. **What is the thing that moves?** A deal, a job, an application, a round. Some people have none:
   a personal network needs no pipeline.
2. **What happened with the last one you won, step by step?** Real steps, not the ones on a slide.
3. **What do you look at to decide if one is worth your time?** These become the fields that matter.
4. **Who else will use it, and is there anything one of them must not see?** A folder and a page show everyone everything; if the answer is yes, plan for a database (horseman-crm:grow) or leave that fact out.

If they say "just make one", pick from what you know, build it, and say what you assumed.

## 2. Design

Start from the closest file in `starters/` beside this skill, then change it. Never ship one as it is.
`references/schema.md` has every option.

| Starter | For |
|---|---|
| `b2b-sales.json` | Selling to companies |
| `quote-to-job.json` | Trades, repair shops, agencies, clinics: enquiry, quote, work, paid |
| `fundraising.json` | Raising a round |
| `event-booking.json` | Weddings, photography, venues, catering: a deposit holds a date, then the day itself |
| `recruiting.json` | Hiring |
| `personal-network.json` | Staying in touch; no pipeline |

Rules that keep it good:

- **An object** is something they have many of, that has a life of its own. Two to four is usual.
  If it is only ever a detail of something else, it is a field.
- **A field** earns its place if someone decides something by it or acts on it. Under ten each.
  They can add one in a sentence later, so leave out "might be useful".
- **A stage** is a fact about the other side ("has our price in writing"), not a chore of ours
  ("sent follow-up"). Chores are tasks.
- **`means`** goes on every stage and on any field two people could read differently. It is how you, and
  every future session, will fill it in the same way.
- **`needs`** is a gate: what must be known before a record enters a stage. One or two at most, only where
  they are burned without it.
- **`stale_days`** is how long silence is normal in that stage. This is what makes the daily brief useful.
- **Formulas** for numbers worked out from others (price per truck, lifetime value). **Rules** for what must always
  happen. Both are in `${CLAUDE_PLUGIN_ROOT}/skills/extend/SKILL.md`. Start with one or two that earn their place.
- **`on_enter`** creates a follow-up on its own. Use it where they always forget.
- **`choice`** for anything they will count or filter. Free text for their words.
- Set `currency`, `timezone`, `phone_prefix` ("+1") and `date_order` ("mdy" or "dmy").
- Take `unique` off phone where a household shares one (patients, pupils, tenants), or an import folds the family into one record. Leave it on email: mail is matched by it.
- Keep `do_not_contact` on people: lists for sending, call prep and the brief respect it by that name.
- With a team, list `people` with short ids, and give the moving object an `owner` of type `person`.
- Don't add fields for health, beliefs, ID or card numbers. In hiring, keep to job-related facts.

## 3. Show it, then make it

Show the design in plain words, not JSON: each object in a line, the stages in order with what each
one means, and the two or three fields that make it theirs. If you had to guess at how they
work, ask what is wrong with it before going on. If you built from their own data, or they said to just build it, go on
and show them the finished thing.

**Where it lives matters most.** It must still be there tomorrow. Recommend the first unless they have a reason not to:
- a live page (horseman-crm:live), which works on their phone and for a team with nothing to set up,
- a database (horseman-crm:grow), if they have Supabase connected or want other tools on it: any chat can work from it,
- a folder on their computer (in Claude Code, the project; elsewhere, a folder they connect),
- for a team, one shared private git repository, or a synced folder everyone has.

A cloud session's own workspace is temporary: a CRM left there is gone when the session is. Build there only on the way to one of these, and put it there
before you finish the reply that says it is done. A zip is a last resort, when none of them is possible: say plainly that it is only a backup, and which connection would give it a real home. Never put a CRM in a public repository.

If commands on their computer run in a different place from this plugin, copy the whole `scripts` folder and
your schema file to a temporary folder there and run `init` from it. It needs every file in `scripts`.

```bash
crm.py init --dir <folder>/crm --schema <your schema.json> --name "Their business"
```

`init` checks the schema and says exactly what is wrong. It writes the schema, a playbook, the log
folder, two starter views (more are built in), notes for other AI agents, and its own copy of the script, so the CRM still works without this plugin.

Then fill in `CRM.md`, editing the file directly: what they sell and to whom, what a good record looks like, their house rules,
in their words. Under a page. Delete headings you have nothing true to say under.

## 4. Prove it

An empty CRM proves nothing. Put in two or three real records from what they gave you, or ask
them to tell you about one live deal and enter it as they talk. If something has nowhere to go, the design is wrong:
fix it now. If they have a file or an old CRM, go on to horseman-crm:import.

Then render `overview` and show it to them (`${CLAUDE_PLUGIN_ROOT}/skills/view/SKILL.md`). Seeing their own business on it is when it becomes theirs.

End with what they can say next, using their own records: "just got off the phone with Dana",
"what's gone quiet?". Offer the two things that make it look after itself: connecting a system
they use (horseman-crm:connect) and autopilot (horseman-crm:autopilot).

## Changing it later

1. Copy `crm.json` to a temporary file and edit the copy.
2. **Renaming?** Add `"was": ["old_name"]` to the renamed object, field, stage or option. Without it, a rename looks
   like deleting one and adding another. Never move the records to a renamed stage by hand: that restarts their clocks and makes their follow-ups again.
   Then put the new name in any rule, formula or saved view that quotes the old one: `schema apply` names them.
3. `crm.py schema diff <file>` shows what changes and which existing data it affects.
4. `crm.py schema apply <file> --note "why"`. (`--additive` refuses anything but additions; `schema revert` puts the last design back.) If it stops, show the user the lines marked `!`
   and add `--confirm` only once they agree. The log keeps every value and the old schema.
5. If the change alters how they work, update `CRM.md` too.

A new field is empty on every old record. Offer to fill it from what is already in the notes, and mark
those values with a `source`.
