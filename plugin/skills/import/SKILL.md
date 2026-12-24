---
name: import
description: >
  Moves data into a Horseman CRM from a spreadsheet, CSV or an export of HubSpot, Salesforce,
  Pipedrive, Zoho, Attio, Airtable or Notion, and gets data back out. Use when the user says "import
  my contacts", "move off HubSpot", "migrate from Salesforce", "here's my export", "load this CSV",
  "export my CRM" or "give me this as a spreadsheet".
---

# Move data in or out

Follow the crm skill (`${CLAUDE_PLUGIN_ROOT}/skills/crm/SKILL.md`) for finding the folder. If there is no CRM
yet, run horseman-crm:build first and let the file shape the design: columns that are mostly empty were never
used, and don't deserve a field.

`references/sources.md` says how to get each product's export and what goes wrong with it. Read the part for
theirs. If its connector is available you can read records through that instead, but for more than a few hundred an export file
is more complete.

## Steps

1. **Look.** `crm.py import <object> <file.csv>` with no map changes nothing, and works before there is a CRM. It shows each column,
   how full it is, its values, and a draft map. It reads CSV, Excel (`--sheet` picks the sheet) and a JSON list, such as
   what a connector returned. A `?` in the draft is a value you must place before it will run.
   It says when a file looks like a Pipedrive, Zoho CRM, Salesforce or HubSpot export, and drafts the map in that product's own terms:
   old ids and links, closed deals, currencies. Start from that draft and change what is wrong; don't write one from nothing.
2. **Decide what not to bring.** Old CRMs are mostly dead weight. Say what you see ("2,100 of 3,400
   contacts have no activity since 2024") and recommend a cut. It is the user's choice.
3. **Map.** Write a JSON file, column to field:

```json
{
  "Record ID": "@id:hubspot",
  "First Name": "name",
  "Last Name": {"field": "name", "join": " "},
  "Email": "email",
  "Associated Company": "company",
  "Deal Stage": {"field": "stage", "values": {"closedwon": "won", "appointmentscheduled": "qualifying"}},
  "Create Date": "@at"
}
```

   - `values` translates old options to new ones. Map every distinct value, and show the user the stage mapping:
     it is where meaning gets lost.
   - `@at` is when the record really began, so ages are right.
   - `@last` is when they were last in touch, such as HubSpot's "Last Activity Date". Without it everyone who isn't in the notes looks quiet. When rows are merged, the newest date is kept.
   - `@note` keeps a column as a note on the record. Use it for Notes and Comments, and for facts with no field that they want kept.
   - `@skip` leaves a row out: `"Status": {"field": "@skip", "values": {"Unqualified": "yes"}}`. With no `values`, any cell with something in it does.
     Use it for the dead weight from step 2.
   - A currency column goes right after its amount, as `{"field": "amount", "join": " "}`. A deal in another currency is then refused, not read as this one.
   - An owner who isn't in `people` shows as `?`. Map them to someone, to `""` for nobody, or add them to `people` first.
   - One column can feed several fields: `"Customer": ["customer", {"field": "name", "join": " - "}]` after `"Job": "name"` gives "Rewire - Mrs Patel". Do this when job names alone would repeat.
   - `values` works for links too. When the first import merged "patel" into Mrs Patel, map it: `"Customer": {"field": "customer", "values": {"patel": "Mrs Patel"}}`. Don't create the link: that makes a duplicate.
   - Two columns mapped to one `many` field are both kept. `"split": ","` cuts a cell that uses commas.
   - For a source with ids, map the id column to `"@id:hubspot"`. It makes re-runs safe. A column holding the ids of
     linked records takes `"system"`: `"Associated Company IDs": {"field": "company", "system": "hubspot"}`.
4. **Order.** Companies, then people, then deals. A link must point at something that exists.
   `--create-links` makes missing ones from the name alone; good for a flat spreadsheet, bad when
   a companies file is coming.
5. **Try.** Add `--dry-run`. Read every reason for rows not imported and fix the map or the schema. Don't force past them.
   Jobs can only be tried once their customers are really in: a link needs something to point at.
   For the few that are left ("TBD" as a price), `--keep-going` brings the record in and keeps what couldn't be read as a note on it.
6. **Import**, one object at a time. A matching email, domain or other unique value fills only the empty fields
   (`--on-match update` overwrites instead). One `undo` reverses a whole import.
   With no last-contact date in the file, "gone quiet" counts from when the record began. Tell them.
7. **Say what was merged.** Rows that match an earlier row, or a record already here, go into it. The import names them, says what they matched on,
   and shows each detail that was filled in, left out or replaced, with the full list in `out/import-<file>-matched.csv`. The dry run shows the same, so read it then.
   Tell the user how many, and go through the ones with a different phone, owner or name. A detail worth keeping: `set` it or `log` it as a note.
   Rows that share only a name are kept apart when their phone or place (city, state, address, zip) differs, and listed as such; merge the ones the user says are the same.
   So map the phone and the city before importing companies: without them, two branches look like one.
   After that a link by name alone fits both, and is refused. Link by old id, or by domain or email.
   Branches that share one web domain do become one record: add those by hand with the domain left off, and put the row's own details on them.
   Check what was filled in on the first one too, since it may belong to the branch. Never call the import complete without this.
8. **Prove it.** Compare counts and money totals per stage with the source, using `sql` and `pipeline --days 3650`,
   and show both side by side. Then run `check`: imports bring in duplicates. Offer to merge
   the certain ones.

Imported history doesn't trip stage rules or create tasks. `check` lists records that sit in a stage without
what it needs.

## Notes, calls and tasks

Import records first, with their old ids. Then `crm.py import activities notes.csv` and `crm.py import tasks tasks.csv` work the same way.
Activities take `on`, `text`, `at` and `kind`; tasks take `title`, `on`, `due`, `done` and `owner`:

```json
{"Record ID": "@id:hubspot", "Activity date": "at", "Note body": "text", "Type": "kind",
 "Associated Contact IDs": {"field": "on", "system": "hubspot", "object": "contact"},
 "Associated Deal IDs": {"field": "on", "system": "hubspot", "object": "deal"}}
```

Some products keep what happened and what is still to do in one file: Pipedrive's activities, Salesforce's `Task.csv`. Import it twice,
as `activities` and as `tasks`. The draft for each leaves the other half out with `@skip`.

Several columns can point at `on`. Name the `object`, because a contact and a deal can have the same old id. Rows about records that
weren't imported are counted and left out, web page code is turned into plain text, and running it twice adds nothing.

## Before they cancel the old one

Say plainly what doesn't come across: workflows, email sequences, forms, web tracking, reports, logged
email attachments. If any are in use, they need a replacement first. Suggest running both for two weeks, and
keep the full export.

## Out

`crm.py export <object> file.csv` for a spreadsheet (also `activities` and `tasks`), `export json file.json` for everything,
`export sqlite file.db` for a real database that other tools can open. Nothing is locked in.
