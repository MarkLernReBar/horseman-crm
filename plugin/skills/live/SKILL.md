---
name: live
description: >
  Puts a Horseman CRM on a live private page that works on a phone, on any computer and with a team, and
  keeps it in step: a pipeline to drag cards on, everyone's history, and a box to say what happened. Use when the user
  says "use it on my phone", "make it live", "share the CRM with my team", "put it online", "open my CRM", or when the
  CRM they mean lives on a page and not in a folder. Needs Claude artifacts with a database.
---

# Live

The page is a private Claude artifact with its own database. The database holds the same log as a CRM folder, so any Claude session can pick the
CRM up from it, work, and put it back. For many people the page is the CRM, and no folder is kept anywhere.

By hand, without Claude, they can press Add on a list, the pipeline or a company, change any field, move cards, set tasks, and log a call, meeting, email or note with its time.

`crm.py` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crm.py"`. Tool names below may differ slightly in your session; if there is no way to publish
an artifact with a database here, say so and keep the CRM in a folder.

## Create it, once

1. Check they don't have one: look for an artifact named after their CRM.
2. Copy `${CLAUDE_PLUGIN_ROOT}/app/index.html`, `core.js` and `look.css` to your working folder. Don't edit them: they hold no data, and
   everything on the page comes from the database.
3. Publish all three files as one artifact, titled "<Business> CRM", with the database on. Use exactly this rule, so that someone who can only view the page
   can't read the data: `{"db": {"rules": [{"path": "", "read": "interact", "write": "interact"}]}}`
4. Then declare everything the page uses:
   `{"db": {"rules": [{"path": "", "read": "interact", "write": "interact"}]}, "sample": {}, "dictation": {}, "ui": {"claims": "all"}}`
5. Send the CRM up, as below. Read the page's `meta` collection back to be sure it arrived.
6. Tell them what it is and that only they can open it. On a phone: open it once in the Claude app or browser and keep it handy.

## Every time: down, work, up

**Down.** Read three collections, `meta`, `base` and `log`, all pages, saved to files and not shown. Then:

```bash
crm.py cloud in <the files> --dir ./crm --slug <artifact id>      # several people: --as <who this is>
```

It creates the folder if there isn't one, or adds what is new if there is. It then runs the CRM's rules on any change from the page that hasn't had them, such as one made on a page published before 0.11.0. Lines marked
**WAITING FOR YOU** were typed there without Claude: file each properly, then `delete` it.

**Work** in that folder as usual (`${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md`).

**Up**, before you finish the reply. Work that isn't sent is lost when the session ends.

```bash
crm.py cloud out --dir ./crm      # prints what to write, in batches
crm.py cloud sent --dir ./crm     # only after every batch succeeded
```

Write each list in `write_files` with the tool that writes database documents from files, one call at a time. Then make the `then_delete` calls, if any. If a write is
refused because a document changed, someone else got there first: go down again, then up. Changes can't overwrite each other; only the schema, playbook, views and plays can, and
the script says when both sides changed one.

**If it says documents are damaged**, stop and tell them: the rest came in, nothing there was overwritten, and what is missing may still be in a folder. The way out is a new page: publish one, then `cloud out --slug <new artifact id>` sends everything.

Read the collections once at the start of a conversation. Go down again only if time has passed or they say they changed something on the page.

## Sharing it

The owner shares it from the page. A teammate needs to be a **Contributor** to use it: a role Claude has only on Team and Enterprise plans (support.claude.com, December 2026).
On Pro and Max people can be invited by email as Viewer, Commenter or Editor. Claude's help doesn't say whether such an Editor can save data, and an Editor can change the page itself: try it with one person before relying on it, or share a folder or a database instead (horseman-crm:grow). For people outside the owner's organization, the box that uses Claude may not work. Viewers see an empty page by design. First add everyone to `people` in the schema,
so each change has a name on it; the page asks each person once who they are. Everyone who can use it can see all of it. Never suggest a public link.

## What the page can't do

A page holds up to 100 MB or 25,000 saved documents, whichever comes first. A change made there is one document until the next time up packs them. Long before that, suggest the database.

Formulas and views run here, not on the page: calculated values are as of the last time you went up. Rules that wait for a date or a silence run with `tick`, here. Rules that answer a change, stage requirements,
duplicates and follow-up tasks do work on the page, at once. Say this if it matters to what they are doing.

After `purge`, go up straight away: it rewrites the page's history without that person. Do it before telling them it is done.

If a new version of this plugin changes the page, publish the three files again to the same artifact. The data stays.
