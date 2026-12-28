---
name: import
description: >
  Moves data into a Horseman CRM from a spreadsheet, CSV or an export of HubSpot, Salesforce,
  Pipedrive, Zoho, Attio, Close, Airtable or Notion, and gets data back out. Use when the user says "import
  my contacts", "move off HubSpot", "migrate from Salesforce", "here's my export", "load this CSV",
  "export my CRM" or "give me this as a spreadsheet".
---

# Move data in or out

Follow the crm skill (`${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md`) for finding the folder. If there is no CRM
yet, run horseman-crm:build first and let the file shape the design: columns that are mostly empty were never
used, and don't deserve a field.

`references/sources.md` says how to get each product's export and what goes wrong with it. Read the part for
theirs. For more than a few hundred records an export file is more complete than a connector.

## Steps

1. **Look.** `crm.py import <object> <file.csv>` with no map changes nothing, and works before there is a CRM. It shows each column,
   how full it is, its values, and a draft map. It reads CSV, Excel (`--sheet` picks the sheet) and a JSON list, such as
   what a connector returned. If it says the letters are a guess, read the names it shows and add the `--encoding` that is right. A `?` in the draft is a value you must place before it will run.
   It says when a file looks like a Pipedrive, Zoho CRM, Salesforce, HubSpot, Attio or Close export, and drafts the map in that product's own terms.
   Start from that draft. Then compare the columns that have no guess with the object's fields: opt-outs,
   renewal dates and custom columns are yours to place.
2. **Decide what not to bring** (`@skip` does it). Old CRMs are mostly dead weight. Say what you see ("2,100 of 3,400
   contacts have no activity since 2024") and recommend a cut. It is the user's choice.
3. **Map.** Write a JSON file, column to field:

```json
{
  "Record ID": "@id:hubspot",
  "First Name": "name",
  "Last Name": {"field": "name", "join": " "},
  "Email": "email",
  "Associated Company IDs": {"field": "company", "system": "hubspot"},
  "Deal Stage": {"field": "stage", "values": {"closedwon": "won", "appointmentscheduled": "qualifying"}},
  "Create Date": "@at"
}
```

   - `values` translates old options to new ones; `A;B` is translated item by item. Map every distinct value, and show the user the stage
     mapping: it is where meaning gets lost.
   - **Several pipelines**: different stages need an object each (`deal`, `renewal`), imported from the same file once per object, with
     `Pipeline` skipping the others: `{"field": "@skip", "values": {"Renewals": "yes"}}`. A bare `"Pipeline": "@skip"` leaves out every row. The same stages: one object with a `pipeline` field.
   - `@at` is when the record really began; merged rows keep the earliest. Won and lost count from the close date, so map it.
   - `@last` is when they were last in touch, such as HubSpot's "Last Activity Date". Without it everyone looks quiet.
   - `@note` keeps a column as a note on the record. For Notes, Comments and facts with no field.
   - `@skip` leaves a row out: `"Status": {"field": "@skip", "values": {"Unqualified": "yes"}}`. With no `values`, any cell with something in it does.
   - `"=call": "kind"` gives every row the same value, when no column says it.
   - A currency column goes right after its amount, as `{"field": "amount", "join": " "}`. A deal in another currency is then refused.
   - An owner who isn't in `people` shows as `?`. Map them to someone, to `""` for nobody, or add them to `people` first.
   - One column can feed several fields: `"Customer": ["customer", {"field": "name", "join": " - "}]` after `"Job": "name"` gives "Rewire - Mrs Patel".
   - `values` works for links too: `"Customer": {"field": "customer", "values": {"patel": "Mrs Patel"}}`. Creating the link instead makes a duplicate.
   - Two columns mapped to one `many` field are both kept. `"split": ","` cuts a cell that uses commas.
   - For a source with ids, map the id column to `"@id:hubspot"`. It makes re-runs safe. A column of linked
     records' ids takes `"system"`, as above: names repeat, ids don't.
4. **Order.** Companies, then people, then deals. A link must point at something that is really in, for a dry run too.
   `--create-links` makes missing ones from the name alone; good for a flat spreadsheet, bad when
   a companies file is coming.
5. **Try.** Add `--dry-run`. Read every reason for rows not imported and fix the map or the schema. Don't force past them.
   For the few that are left ("TBD" as a price), `--keep-going` keeps what couldn't be read as a note on the record.
   It also names phone numbers that an older version ran together with "press 1": it prints the line that sets each right.
6. **Import**, one object at a time. A matching email, domain or other unique value fills only the empty fields
   (`--on-match update` overwrites instead) and adds to fields that hold several, so a second contact or phone is kept. One `undo` reverses a whole import.
   With no last-contact date in the file, "gone quiet" counts from when the record began. Tell them.
7. **Say what was merged.** Rows that match an earlier row, or a record already here, go into it. The import names them, says what they matched on,
   and shows each detail filled in, left out or replaced, with the full list in `out/import-<file>-matched.csv`. So does the dry run: read it then.
   It also counts what the map or the design had no room for. Fix the map for those that matter and run the dry run again.
   Tell the user how many, and go through the ones with a different phone, owner or name. A detail worth keeping: `set` or `log` it.
   Rows that share only a name are kept apart when their phone or place (city, state, address, zip) differs, or when the old system gave them
   two ids and no phone or email says they are one. Two deals with two ids are always two. They come in three lists:
   - **Probably the same**: the same town, address or zip, and only the phone or the old id differs. Show these first and ask for one yes to all of them.
     The import wrote the merges to `out/import-<file>-merge.json`. After the yes, take out the lines they said no to and run `crm.py batch` on it.
     Each merge keeps what the dropped row said differently in a note, and one `undo` reverses the batch.
     Never run it before the yes. A dry run writes no such file.
   - **One of the two is nearly empty**: no place, phone, email or web address disagrees, and one of them has hardly any. Old CRMs are full of these. Show them, first the ones marked LOOK with the reason, say that they fit but nothing proves it,
     and ask for one yes. Its file is `out/import-<file>-merge-nearly-empty.json`, used the same way.
   - **May be two**: branches, or two businesses with one name. Leave them unless the user says otherwise; then `merge <keep> <drop> --note`.
   So map the ids, the phone and the city: without them, two branches look like one. A link by name alone then fits both, and is refused:
   link by old id, which the draft does, or by domain or email.
   Branches that share one web domain do become one record: add those by hand without the domain, with the row's own details, and check what
   was filled in on the first one.
8. **Prove it.** The import ends with PROOF: rows, records and money per stage in the file against the CRM. Show it, and explain every
   DIFFERS. Compare the total with what the old CRM shows. Then run `check`, and offer to merge the certain ones.

Imported history doesn't trip stage rules or create tasks. `check` lists records that sit in a stage without
what it needs.

## Notes, calls and tasks

Import records first, with their old ids. Then `crm.py import activities notes.csv` and `crm.py import tasks tasks.csv` work the same way.
Activities take `on`, `text`, `at`, `kind` and `by` (who wrote it; a name that isn't in `people` stays in the text). Tasks take `title`,
`on`, `due`, `done`, `done_at`, `at` (when it was made) and `owner`:

```json
{"Record ID": "@id:hubspot", "Activity date": "at", "Note body": "text", "Type": "kind",
 "Associated Contact IDs": {"field": "on", "system": "hubspot", "object": "contact"},
 "Associated Deal IDs": {"field": "on", "system": "hubspot", "object": "deal"}}
```

Pipedrive's activities and Salesforce's `Task.csv` hold what happened and what is still to do. Import them twice, as `activities` and as
`tasks`: the draft for each leaves the other half out with `@skip`.

Several columns can point at `on`. Name the `object`, because a contact and a deal can have the same old id; deals split over several objects
take a list with one entry for each. Rows about records that weren't imported are counted and left out, and running it twice adds nothing.

## Before they cancel the old one

Say plainly what doesn't come across: workflows, email sequences, forms, web tracking, reports, email attachments.
If any are in use, they need a replacement first. Suggest running both for two weeks, and keep the full export.

## Out

`crm.py export <object> file.csv` for a spreadsheet (also `activities` and `tasks`), `export json file.json` for everything,
`export sqlite file.db` for a real database. The spreadsheet carries ids, so one edited in Excel comes back with its own draft and `--on-match update`.
