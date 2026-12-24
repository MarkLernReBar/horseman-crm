---
name: start
description: >
  The first five minutes of Horseman CRM: reads the user's email and calendar and comes back with
  their own business already in a CRM, with live deals, who has gone quiet, and what they promised. Use when someone
  says "get started", "set me up", "build my CRM from my inbox", "fill my CRM from my email", "who am I forgetting",
  or has just installed Horseman and has no CRM yet. Without a mailbox, or to design from a description or a file, use horseman-crm:build.
---

# Start

The aim: they connect their mail, wait a few minutes, and see their own business. No typing, no form, no empty screen.
Speed and accuracy on the ten things that matter beat coverage of a thousand.

`crm.py` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crm.py"`. Do the work in a temporary folder until step 6.

## 1. One question at most

Say in a sentence what you will do: read their sent mail and calendar for the last year, only read, and show them what you found before keeping
anything. If they named their email or inbox, that is enough of a yes. If they only said "set me up" or "get started", wait for a yes before opening the mailbox. Ask one thing only if you can't tell: what the business does. Their domain's website and
the mail itself usually say.

No mail connector? Offer to connect one. If they'd rather not, go to horseman-crm:build.

## 2. Collect, without reading

Search sent mail for the last 12 months, all pages, and calendar events from 6 months back to 2 months ahead. Ask for the fewest fields the tool allows
(sender, recipients, date, subject), and have results saved to files, not shown. In Gmail: `in:sent newer_than:365d`. Sent mail is the point: a person the user
wrote to is a relationship. Then the inbox of the last 60 days, for the opposite: people who asked and never got an answer. In Gmail: `in:inbox newer_than:60d -category:promotions -category:social -category:forums`, with the snippet.

```bash
crm.py scan <saved files...> --me them@theirbusiness.com --me other@address.com
```

It counts, per person: threads, who wrote last, meetings, the next meeting, subjects. It leaves out robots and colleagues, and lists apart who **wrote and was never answered**, forms on their website included. It guesses who is real from the words: you decide.
It ends in an error if a file was cut off: fetch that one again.
Give every address they send from, or their own mail is counted as someone else's.

## 3. Leave their life out of it

A mailbox holds more than a business. Going by names and subjects, before opening anything, drop: family and friends, health, their own money, legal and tax matters, schools,
landlords, home services, job applications, dating, faith, politics. Also drop vendors selling to them. If you can't tell, leave it out.

Don't open those threads, don't list them, and don't describe them. Say only: "I left out 34 that looked personal."

**Nearly everything is personal, or there is hardly any business mail?** Then this is the wrong mailbox. Say so in one line, with the address you looked at.
Don't end there with nothing to show. If you know what the business is, from this chat, what you remember about them or their website:

1. Design the CRM for it (`${CLAUDE_PLUGIN_ROOT}/skills/build/SKILL.md` part 2), put in the few business contacts you did find, and show it in the temporary folder. Say it is a start,
   and which parts are your reading.
2. Offer the quickest way to fill it: connect the business mailbox, or give you any list they have, such as a CRM export, a spreadsheet or LinkedIn connections.
   They can also just name five people they are talking to now.

If they run more than one business and you can't tell which this is for, ask that first, and only that.

## 4. Read what matters

Open in full the threads that look like live business: about 30, newest first, starting with the never answered who ask for something, *you owe a reply*, a next meeting, or several threads. For each, note:
who and what company, what they want, where it stands, money and dates that were stated, what each side promised, and the message id. Quote nothing private.

Then work out how this business sells from what you just read: what moves (a deal, a job, a project), the steps the won ones really went through, the size that sets the price.
That is the schema. Follow `${CLAUDE_PLUGIN_ROOT}/skills/build/SKILL.md` part 2, starting from the closest starter.

## 5. Fill it

`init` in the temporary folder, then `batch`: companies, people, then deals or jobs, then activity, then tasks.

- Stated facts go in as facts. **A stage is your reading**: choose the earliest one the evidence supports, and add a note saying why.
- Amounts and dates only when someone wrote them. Otherwise leave them empty. An empty field is honest; a guess is a trap.
- A promise the user made and hasn't kept is a task, due when they said, or today if that has passed. This is the best thing you will find.
- One activity per thread per week, dated when it happened, with `source` set to the message id.
- About 40 people is plenty. The rest can come later.

Run `check`, then `brief`.

## 6. Show them

Lead with what they didn't know. In this order, short:

1. **"These asked and never heard back,"** then **"You owe these people something."** Up to five of each, with who, what was asked or promised, and when. Check for a reply from another address before you say never.
2. **"These went quiet."** The most valuable first, with how long and the last thing said.
3. **What's open**, by stage, with the total and how many have no amount.
4. How it is set up, in a sentence, and what you left out.

Then ask one question: "What's wrong here?" Fix it with them. They will correct two stages and tell you about a deal that isn't in the mail. That is them making it theirs.

In the same message, say that it isn't saved yet, and ask where it should live. Until then it exists only in this chat's temporary workspace and will be lost.
Don't wait for the corrections to be finished: save it on the first yes and correct it there. Recommend the first:

- **A live page** (horseman-crm:live): works on their phone and with their team, nothing to set up.
- **Their Supabase** (horseman-crm:grow), if it is connected: any chat can work from it.
- **A folder** on their computer or in a private git repository.

If they say no to keeping it, delete the temporary folder and the saved search files. Delete the search files in any case once you are done.

End by offering two things: drafts for the replies they owe, left in their drafts folder and never sent, and horseman-crm:autopilot to keep it current.
