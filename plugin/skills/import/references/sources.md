# Getting data out of other CRMs

Menus move. If a step doesn't match what the user sees, check the product's current help page. Exporting everything
usually needs an admin.

**HubSpot.** Contacts, Companies and Deals each have an Export on their list page. Choose CSV, *All properties and associations on records*
and *All associated records* (the default stops at 1,000 for each record). Associated records come as an ids column and a names column; the draft uses the ids. *Amount* is in each deal's own currency:
with several, map *Amount in company currency* and keep the original in a text field. Deal stages may export as internal names or labels.
Calls have their own export. Notes don't: use an activity report, or a connector that reads them.

**Salesforce.** Data Export in Setup gives a zip with one CSV per object. Ids are 18 characters: map them to
`"@id:salesforce"`, which the draft does. `OwnerId` holds ids too: `User.csv` says whose, and the look prints a line to fill in. Leads and Contacts are separate; people in both
share an email, so import Contacts first and Leads after with the default matching. `OpportunityContactRole.csv` says
who is on each deal: import it into the deal object, last.

**Pipedrive.** Export organizations, people, deals, activities and notes, each as CSV, from the export settings. If the export
offers a choice of columns, take the ID ones: without them, records are tied together by name. Columns come out as `Deal - Title`. A person's several emails are in separate
columns, all mapped to `email`. A closed deal keeps its last open stage, with *Status* saying won or lost, so the draft puts Status before Stage and
*Won time* before *Expected close date*. In both pairs the first one that says something wins.

**Zoho CRM.** Export each module as CSV: Accounts, Contacts, Deals. *Record Id* is the record's own id, and each linked record has a name
column and an `.id` column, such as *Account Name.id*. The draft uses the ids. Zoho has several kinds of lost ("Closed Lost to Competition"); all go to the lost stage.

**Attio.** Show every column you want in a table view, then *Import / Export > Export view as CSV*; an admin can export the whole workspace from the settings.
*Record ID* always comes with it. What Attio looked up by itself (descriptions, sizes, places) comes out blank. Linked records are names, and several
values in one cell have commas between them: the draft splits those. Import companies, people, then deals.

**Close.** On the Leads page choose *... > Export*, CSV, *All fields*, once for each type: Leads, Contacts, Opportunities. Import them in that order, as companies,
people and deals: the draft ties them by Close's own ids, and names each deal after its lead. Without the Contacts file, import Leads a second time as people, for the first contact of each.
The amounts may be in cents, and Close doesn't say: compare one with the user, then answer the draft's `"cents": "?"` with `true` or `false`.
*value_period* says which amounts are monthly or annual. Those are not one-time sums: ask, and keep it in a field. Notes, calls and emails come only as JSON or through their support tools.

**Airtable, Notion.** Export each table as CSV: in Airtable a grid view with nothing hidden or filtered, *Download CSV*. Linked records come out as names. The link
Notion puts after each name is dropped by itself. Several values in one cell have commas between them: the draft adds `"split": ","` where it can tell, for links
once the linked records are in; elsewhere add it. Airtable gives record ids only through a formula field, `RECORD_ID()`: worth adding, named Record ID. Links to attachments stop working after a few hours, so download the files.

**Google Contacts, LinkedIn.** Google exports CSV. LinkedIn's connections export starts with a few lines of notes, which are
skipped. It leaves out most emails, so match on the profile address.

**A spreadsheet.** One row often mixes a person, a company and a deal. Import the same file once per object with a
different map each time. Facts hidden in cell colors and comments don't come across; ask about them.

## What goes wrong

- Dates like 03/04/2027 are refused until `date_order` is set. Check which it is against a day above 12.
- Two currencies in one column are refused. Convert first, and keep the original in a text field.
- Names like "RenŽe" or "Pawe³": the file is from an older Mac or a Central European Windows. The look says so and shows how `--encoding mac_roman` and `--encoding cp1250` read
  them. Pick the one where every name is right, and use it for the import too.
- Owners who have left: add them to `people`, or leave owner empty. Don't give their records to someone silently.
- One shared inbox address on many people: put it on the company, not the people.
