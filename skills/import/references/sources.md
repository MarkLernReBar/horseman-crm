# Getting data out of other CRMs

Menus move. If a step doesn't match what the user sees, check the product's current help page. Exporting everything
usually needs an admin.

**HubSpot.** Contacts, Companies and Deals each have an Export on their list page. Choose *all properties* and *include
associations*, CSV. Associated records come as an ids column and a names column; use the ids with
`"system": "hubspot"` in the map. A deal with several contacts lists the ids separated by `;`, which a `many` link reads
as it is. Deal stages may export as internal names or labels. Notes, calls, meetings and tasks are separate exports.

**Salesforce.** Data Export in Setup gives a zip with one CSV per object. Ids are 18 characters: map them to
`"@id:salesforce"`. `AccountId` and `OwnerId` are ids, not names. Leads and Contacts are separate; people in both
share an email, so import Contacts first and Leads after with the default matching. `OpportunityContactRole.csv` holds
who is on each deal.

**Pipedrive.** Export from each list, or everything from the export settings. A person can have several emails in separate
columns; map them all to `email`. Lost deals keep their last stage, with *Status* saying lost: put Status first in the map, as
`{"field": "stage", "values": {"open": "", "won": "won", "lost": "lost"}}`, then Stage. The first one that says something wins.

**Attio, Airtable, Notion.** Export each table or view as CSV. Linked records come out as names. The link
Notion puts after each name is dropped by itself. Multi-select values are separated by commas: add `"split": ","`.

**Google Contacts, LinkedIn.** Google exports CSV. LinkedIn's connections export starts with a few lines of notes, which are
skipped. It leaves out most emails, so match on the profile address.

**A spreadsheet.** One row often mixes a person, a company and a deal. Import the same file once per object with a
different map each time. Facts hidden in cell colors and comments don't come across; ask about them.

## What goes wrong

- Dates like 03/04/2027 are refused until `date_order` is set. Check which it is against a day above 12.
- Two currencies in one column are refused. Convert first, and keep the original in a text field.
- Owners who have left: add them to `people`, or leave owner empty. Don't give their records to someone silently.
- One shared inbox address on many people: put it on the company, not the people.
