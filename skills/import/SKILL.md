---
name: import
description: >
  Moves data into a Horseman CRM from a spreadsheet, CSV or an export of HubSpot, Salesforce,
  Pipedrive, Attio, Airtable or Notion, and gets data back out. Use when the user says "import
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

1. **Look.** `crm.py import <object> <file.csv>` with no map changes nothing. It shows each column,
   how full it is, its values, and a draft map. Turn an Excel sheet into CSV first.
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
   - For a source with ids, map the id column to `"@id:hubspot"`. It makes re-runs safe. A column holding the ids of
     linked records takes `"system"`: `"Associated Company IDs": {"field": "company", "system": "hubspot"}`.
4. **Order.** Companies, then people, then deals. A link must point at something that exists.
   `--create-links` makes missing ones from the name alone; good for a flat spreadsheet, bad when
   a companies file is coming.
5. **Try.** Add `--dry-run`. Read every reason for rows not imported and fix the map or the schema. Don't force past them.
6. **Import**, one object at a time. A matching email, domain or other unique value fills only the empty fields
   (`--on-match update` overwrites instead). One `undo` reverses a whole import.
7. **Prove it.** Compare counts and money totals per stage with the source, using `sql` and `pipeline`,
   and show both side by side. Then run `check`: imports bring in duplicates. Offer to merge
   the certain ones.

Imported history doesn't trip stage rules or create tasks. `check` lists records that sit in a stage without
what it needs.

## Notes, calls and tasks

`import` handles records. For activity history, write a short script that turns the export into `batch` operations
(`log` with `at`, `on` and `source` set to the old id), at most a few thousand to a batch. Bring what is on open deals and
current customers. Leave the rest in the export file, kept beside the CRM.

## Before they cancel the old one

Say plainly what doesn't come across: workflows, email sequences, forms, web tracking, reports, logged
email attachments. If any are in use, they need a replacement first. Suggest running both for two weeks, and
keep the full export.

## Out

`crm.py export <object> file.csv` for a spreadsheet, `export json file.json` for everything,
`export sqlite file.db` for a real database that other tools can open. Nothing is locked in.
