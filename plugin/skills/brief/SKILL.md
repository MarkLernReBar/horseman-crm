---
name: brief
description: >
  Reviews a Horseman CRM and says what to do about it: the morning brief, the weekly pipeline
  review, meeting prep, and data clean-up. Use when the user says "what should I do today",
  "morning brief", "what's gone quiet", "pipeline review", "how's the quarter looking", "prep me for my
  call with", "prepare my calls", "clean up my CRM", "find duplicates", or wants any of these on a schedule.
---

# Brief

The script finds facts. Your job is judgment: what matters, why, and what to do first.

Follow the crm skill (`${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md`) for finding the folder. Read `CRM.md`
and `schema show` first.

## Today

Run `tick` first, so date and silence rules have made their tasks. Then run `brief` (with `--owner` for one person on a team). Add today's calendar if it is connected, and `get` each record you
plan to mention.

Lead with the three things most worth doing, each with the reason and the next move: "Call Dana at Hartley. Quote's
been out 9 days, you usually hear back in 4, and it's your largest open job." Then meetings, with one line of
context each. Then anything else, briefly. If ten tasks are overdue, don't list ten: say which to do, which to move and which to drop,
and offer to make those changes.

Rank by what is lost if it waits another day, not by size alone. Offer to draft the messages. Don't send them.

## Before a call

Do this for every call in the user's calendar with someone outside their business, up to the end of the next working day, or as far ahead as `CRM.md` says, without being asked, whenever you run the morning brief or autopilot.

1. Read the calendar. Match guests by email, then by company domain. Someone new: say what the invitation and any earlier mail show about them, name them in the title, and suggest adding them. `with` takes their address.
2. For each call, `get` the person, their company and the open deal or job. Read the last three activities in full, and any mail since.
3. Write what a good colleague would say in the hallway, from the record only. Leave a part out if there is nothing true to put in it.
   - `goal`: the one thing that moves this forward, usually what the next stage `needs`
   - `last`: where you left off, with the date
   - `owed`: what the user promised and hasn't delivered. This comes first when you speak it.
   - `ask`: two or three questions worth asking, each answering something the CRM doesn't know
   - `watch`: a worry they raised, a slipped date, a second decision maker
4. Save them, so they show at the top of the live page: `crm.py calls -` with
   `[{"id":"gcal:<event id>","at":"2026-03-04T14:00:00-05:00","title":"Hartley: contract","with":["dana@hartley.com","Hartley rollout"],"goal":"...","last":"...","owed":["..."],"ask":["..."]}]`.
   A moved event keeps its id and is replaced. A cancelled one: leave it out by saving nothing, and it drops off after its time.

**Asked about one call** ("I'm calling Dana in ten minutes")? Do steps 2 and 3 for it and answer in half a page at most. No calendar is needed, and nothing is saved.

If the user owes something for a call today, say so first, and offer to draft it now.

## Pipeline review

Run `pipeline`, `pipeline --by month` (`--owner ana` for one person) and `brief --json`, and `changes` through `sql` for what moved since last time. Cover:

- **What moved**, forward, back, won and lost.
- **What is stuck**: over its silence limit, or in a stage far longer than usual. Look at the last activity and say what
  it suggests.
- **What isn't real**: close dates in the past or moved again and again (`slipping`), no next step, nobody on the other side replying. Say so directly.
  An honest smaller pipeline is more use.
- **One pattern**, if the numbers support it: where deals die, which source wins. Give the count. Under about ten
  closed deals, call it a hint.

The weighted total uses real win rates once ten closed deals went through a stage, and says when it is a guess. No weighted total means not enough history: say that, don't make one up.
`view manager` has all of this on one page for a team.

## Clean-up

Run `check`. Then:

- **Duplicates**: compare each pair with `get`. Same email or domain is certain. Same name alone is not, nor is anything listed as possible. List the
  merges you propose, saying which record survives, and wait for a yes.
- **Gaps**: fill them from the notes already in the CRM, with a source. Ask about the rest in one short list, only for open records.
- **Contacted anyway**: ask whether the person came back to them. If so, clear `do_not_contact`.
- **Stale**: propose closing them, with a reason for each.
- **Unreadable lines**: usually a merge conflict in the log. Take out the conflict markers and keep every line from both sides. This is
  the only time to touch `log/` by hand; copy the folder first.

## On a schedule

A scheduled run needs to reach the CRM: a live page, a database, a private repository, or a folder on a computer that is on. If it can't be reached, say that and stop.
Never report on an old copy. An unattended brief only reads, apart from `tick`. `run` shows questions still open from an autopilot; repeat them with their numbers.
To have the CRM update itself as well, use horseman-crm:autopilot.
