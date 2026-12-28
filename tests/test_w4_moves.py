"""Moving in from Attio, Close and Airtable, and files whose letters are not UTF-8.

Where the column names below come from:
- Attio, from its help pages: "Record ID" and "Entry ID" come with every export, a column is called what the attribute is called ("Manage standard objects"
  lists those), enriched cells are blank. That linked records are names, lists have commas, dates are ISO and the file is UTF-8 is from a migration firm's page.
  A guess: "Primary location > City", the full time stamps, an amount as a bare number.
- Close, from its API pages: the 20 columns of opportunities, the fields of leads, the date format, ids like "lead_...". From its help page: ID, Lead Name, Status Label,
  Primary Contact Name, Title, Emails and Phone. A guess: that the file writes these in lower case with "_", the columns of contacts, "custom.", and whether value is in cents (it is in the API).
- Airtable, from its help pages: columns are the fields of the view, attachments are a name and a link. From its forum: a byte-order mark on most files, linked records as names,
  and quote marks around a value that has a comma. A guess: "checked" for a ticked box and a comma with no space between names.
"""
import json, os
import test_imp2  # not "from": its tests would run twice
from test_crm import Base, save


def uuid(n):
    return "%08x-1c2d-4e5f-8a9b-0123456789ab" % n


def cid(kind, n):
    return "%s_%s%03d" % (kind, "Qx7RtLm2ZbVn4KcWp9SdFg6HjYaUe3To8iBqNrXw", n)


class Moves(Base):
    look, imp = test_imp2.Moving.look, test_imp2.Moving.imp
    people = test_imp2.PEOPLE

    def run_(self, *a, **k):
        return super().run_(*a, *(("--as", "ana") if a[0] != "init" else ()), **k)

    def setUp(self):
        super().setUp()
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(city={"type": "text"}, tags={"type": "choice", "many": True, "options": ["B2B", "SaaS", "Wood"]}, vip={"type": "bool"}))

    def bring(self, o, text, want, name="x.csv", **answers):
        """Import with the draft as it is, but for the answers to its question marks."""
        out, g = self.look(o, text, name=name)
        self.assertIn(want, out)
        for h, x in answers.items():
            g[h] = {**g[h], **x}
        return self.imp(o, None, g, name=name), g

    def test_attio(self):
        t = "2025-01-02T09:00:00.000000000Z"
        self.bring("company", "Record ID,Name,Domains,Description,Categories,Primary location > City,Employee range,Team,Last interaction,Created at,Created by\n"
                   '%s,"Birch, Ray & Co","birch.example, birch.test",,,Troy,,"Zo\u00eb Ray, Al Fox",2026-11-02T10:11:12.123456789Z,%s,Ana Ruiz\n%s,Cedar,cedar.example,,,,,,,%s,Attio\n' % (uuid(1), t, uuid(2), t), "an Attio export of companies")
        self.assertEqual(self.rows("SELECT name, domain, city FROM company ORDER BY 1"), [{"name": "Birch, Ray & Co", "domain": "birch.example", "city": "Troy"}, {"name": "Cedar", "domain": "cedar.example", "city": None}])
        self.assertEqual(self.rows("SELECT DISTINCT system FROM external"), [{"system": "attio"}])  # it was taken for HubSpot
        self.assertEqual(self.rows("SELECT substr(at,1,10) d FROM activities"), [{"d": "2026-11-02"}])
        self.bring("contact", "Record ID,Name,Email addresses,Company,Job title,Phone numbers,Associated deals,Created at\n"
                   '%s,Zo\u00eb Ray,"zoe@birch.example, zoe@home.example","Birch, Ray & Co",CFO,"+12125550101, +12125550102",Pilot,%s\n%s,Al Fox,al@birch.example,,,,,%s\n' % (uuid(11), t, uuid(12), t), "of contacts")
        self.assertEqual([len(json.loads(x["email"])) + len(json.loads(x["phone"] or "[]")) for x in self.rows("SELECT email, phone FROM contact ORDER BY name DESC")], [4, 1])
        out, g = self.bring("deal", "Record ID,Deal name,Deal stage,Deal owner,Deal value,Associated company,Associated people,Created at\n"
                            '%s,Pilot,In Progress,Ana Ruiz,1200.5,"Birch, Ray & Co","Zo\u00eb Ray, Al Fox",%s\n%s,Pilot 2,Won \U0001f389,Ben Ode,300,Cedar,,%s\n' % (uuid(21), t, uuid(22), t), "of deals",
                            **{"Deal stage": {"values": {"In Progress": "evaluating", "Won \U0001f389": "won"}}})
        self.assertIn("2 added, 0 updated, 0 already there, 0 not imported", out)
        self.assertNotIn("DIFFERS", out)
        self.assertEqual(self.rows("SELECT name, stage, owner, amount FROM deal ORDER BY 1"), [{"name": "Pilot", "stage": "evaluating", "owner": "ana", "amount": 1200.5}, {"name": "Pilot 2", "stage": "won", "owner": "ben", "amount": 300}])
        self.assertEqual(len(json.loads(self.rows("SELECT contacts FROM deal WHERE name = 'Pilot'")[0]["contacts"])), 2)

    LEADS = ("id,name,display_name,description,url,status_id,status_label,primary_contact_name,primary_contact_title,primary_contact_emails,primary_contact_phone,custom.City,created_by,created_by_name,date_created,date_updated\n"
             + "".join("%s,%s,%s,,https://www.%s.example,stat_1,Potential,%s,CFO,%s@x.example,+1212555010%d,Troy,user_1,Ana Ruiz,2025-01-02 09:00:00.123456+00:00,2025-01-03 09:00:00.123456+00:00\n"
                       % (cid("lead", n), w, w, w.lower(), who, who.split()[0].lower(), n) for n, w, who in ((1, "Birch", "Zoe Ray"), (2, "Cedar", "Al Fox"))))
    OPPS = "confidence,contact_id,created_by,created_by_name,date_created,date_updated,date_won,id,lead_id,lead_name,note,status_id,status_label,status_type,updated_by,updated_by_name,user_id,user_name,value,value_period\n"

    def test_close(self):
        self.bring("company", self.LEADS, "a Close export of companies")
        self.assertEqual(self.rows("SELECT name, domain, city FROM company WHERE name = 'Birch'"), [{"name": "Birch", "domain": "birch.example", "city": "Troy"}])
        self.bring("contact", "id,lead_id,lead_name,name,title,emails,phones,date_created\n%s,%s,Birch,Zoe Ray,CFO,\"zoe@x.example,zoe@home.example\",+12125550101,2025-01-02 09:00:00.123456+00:00\n"
                   % (cid("cont", 1), cid("lead", 1)), "of contacts")
        self.assertEqual(self.rows("SELECT c.role, o.name FROM contact c JOIN company o ON o.id = c.company"), [{"role": "CFO", "name": "Birch"}])
        when = ",user_1,Ana Ruiz,2025-01-02 09:00:00.123456+00:00,2025-03-02 09:00:00.123456+00:00,"
        opps = self.OPPS + "".join("75,%s%s%s,%s,%s,Birch,%s,stat,%s,%s,user_1,Ana Ruiz,user_1,Ana Ruiz,%d,%s\n" % x for x in (
            (cid("cont", 1), when, "2099-03-04", cid("oppo", 1), cid("lead", 1), "Wants it", "Active", "active", 300000, "one_time"),
            ("", when, "2025-03-01", cid("oppo", 2), cid("lead", 1), "", "Signed!", "won", 5050, "monthly"),
            ("", when, "", cid("oppo", 3), cid("lead", 1), "", "Dead", "lost", 0, "annual")))
        out, g = self.look("deal", opps)
        self.assertEqual(g["status_label"], {"field": "stage", "values": {"Active": "?", "Signed!": "won", "Dead": "lost"}})
        self.assertEqual(g["value"], {"field": "amount", "cents": "?"})
        g["status_label"]["values"]["Active"] = "evaluating"
        self.assertIn("nothing in the file says whether 300000 is 300,000 or 3,000.00", self.imp("deal", None, g, code=2))
        g["value"]["cents"] = True
        out = self.imp("deal", None, g)
        self.assertIn("3 added", out)
        self.assertNotIn("DIFFERS", out)
        self.assertEqual(self.rows("SELECT d.name, d.stage, d.amount, d.close_date, d.owner, o.name company FROM deal d JOIN company o ON o.id = d.company ORDER BY amount DESC"),
                         [{"name": "Birch", "stage": "evaluating", "amount": 3000, "close_date": "2099-03-04", "owner": "ana", "company": "Birch"},
                          {"name": "Birch", "stage": "won", "amount": 50.5, "close_date": "2025-03-01", "owner": "ana", "company": "Birch"},
                          {"name": "Birch", "stage": "lost", "amount": 0, "close_date": None, "owner": "ana", "company": "Birch"}])
        self.assertIn("3 already there", self.imp("deal", None, g))
        g["value"]["cents"] = False
        self.assertIn("305,050", self.imp("deal", None, g, "--dry-run"))

    def test_a_pull_from_close_counts_in_cents(self):
        p, q = os.path.join(self.tmp, "p.json"), os.path.join(self.tmp, "m.json")
        save(p, {"data": [{"id": cid("oppo", 1), "lead_name": "Birch", "value": 300000, "status_label": "Won", "status_type": "won"}], "has_more": False})
        g = json.loads(self.ok("pull", "close", "deal", p).split("to decide):")[1])
        self.assertEqual(g["value"], {"field": "amount", "cents": True})
        save(q, {"id": "@id", "lead_name": "name", "value": g["value"]})
        self.ok("pull", "close", "deal", p, "--map", q)
        self.assertEqual(self.rows("SELECT amount FROM deal"), [{"amount": 3000}])

    def test_close_leads_as_people(self):
        self.bring("company", self.LEADS, "a Close export")
        self.bring("contact", self.LEADS, "A Close lead is a company with its first contact")
        self.assertEqual(self.rows("SELECT c.name, o.name company, c.role FROM contact c JOIN company o ON o.id = c.company ORDER BY 1"),
                         [{"name": "Al Fox", "company": "Cedar", "role": "CFO"}, {"name": "Zoe Ray", "company": "Birch", "role": "CFO"}])

    def test_airtable(self):
        self.bring("company", '\ufeffName,Website,Tags,VIP,Logo\n"Birch, Inc.",https://birch.example,"B2B,SaaS",checked,logo.png (https://v5.airtableusercontent.com/v3/u/1/x)\nCedar,,Wood,,\n', "Nothing imported")
        self.assertEqual(self.rows("SELECT name, tags, vip FROM company ORDER BY 1"), [{"name": "Birch, Inc.", "tags": '["B2B", "SaaS"]', "vip": 1}, {"name": "Cedar", "tags": '["Wood"]', "vip": None}])
        self.bring("contact", '\ufeffName,Email,Account\nZoe Ray,zoe@x.example,"""Birch, Inc."""\n"Al Fox, Jr.",al@x.example,Cedar\n', "Nothing imported")
        self.bring("deal", '\ufeffName,Account,Contacts,Stage,Amount,Close date,Created time\nPilot,"""Birch, Inc.""","Zoe Ray,""Al Fox, Jr.""",Won,"$1,200.00",2026-03-14,2025-01-02 9:30am\n', "Nothing imported")
        self.assertEqual(self.rows("SELECT d.amount, o.name, json_array_length(d.contacts) n, substr(d.created_at,1,10) c FROM deal d JOIN company o ON o.id = d.company"), [{"amount": 1200, "name": "Birch, Inc.", "n": 2, "c": "2025-01-02"}])
        self.assertIn("an Airtable export", self.look("company", "Record ID,Name\nrecA1b2C3d4E5f6G7,Fir\n")[0])

    def test_a_list_and_its_new_names(self):
        self.imp("company", 'Name,Tags\nA,"Software, Timber"\nB,"Timber, None"\n', {"Name": "name", "Tags": {"field": "tags", "split": ",", "values": {"Software": "SaaS", "Timber": "Wood", "None": ""}}})
        self.assertEqual(self.rows("SELECT tags FROM company ORDER BY name"), [{"tags": '["SaaS", "Wood"]'}, {"tags": '["Wood"]'}])

    def test_commas_that_part_nothing(self):
        g = self.look("contact", 'Name,Phone,Company\nA,"212-555-0101, ext 5","Birch, Ray"\n')[1]
        self.assertEqual(g, {"Name": "name", "Phone": "phone", "Company": "company"})

    def put(self, text, enc):
        with open(os.path.join(self.tmp, "x.csv"), "wb") as f:
            f.write(text.encode(enc))

    def test_letters_of_an_old_mac_and_of_central_europe(self):
        m = {"Name": "name"}
        for enc, names, wrong in (("mac_roman", ["Ren\u00e9e", "M\u00fcller", "Fran\u00e7ois", "S\u00f8rensen", "L\u00f3pez"], "'Ren\u017de'"),
                                  ("cp1250", ["Pawe\u0142", "\u0141ukasz", "Gda\u0144sk", "Dvo\u0159\u00e1k", "Kova\u010d", "Petrovi\u0107"], "'Pawe\u00b3'")):
            self.put("Name\r" + "\r".join(names) + "\r", enc)
            for x in (self.look("company", None)[0], self.imp("company", None, m, code=2), self.imp("company", None, m, "--dry-run", code=2)):
                self.assertIn(wrong, x)
                self.assertIn("which looks wrong", x)
                self.assertIn("--encoding %s reads" % enc, x)
            self.assertNotIn("Read as", self.look("company", None, "--encoding", enc)[0])
            self.imp("company", None, m, "--encoding", enc)
            self.assertEqual({x["name"] for x in self.rows("SELECT name FROM company")}, set(names))
            self.ok("undo")

    def test_what_cannot_be_told_is_said(self):
        self.put("Name\nErd\u0151s\n", "cp1250")
        out = self.imp("company", None, {"Name": "name"}, "--dry-run")
        self.assertIn("it says 'Erd\u00f5s'", out)
        self.assertIn("--encoding cp1250 reads 'Erd\u0151s'", out)

    def test_other_files_read_as_before(self):
        names = ["Fran\u00e7ois Lef\u00e8vre", "S\u00f8ren Kj\u00e6r", "L\u00e6s\u00f8", "\u0160imek", "O\u2019Brien", "B\u0153uf", "Acme\u2122 Ltd", "Jo\u00e3o Sim\u00f5es", "CAM\u00d5ES", "\u00bfQu\u00e9?", "1\u00ba M\u00aa", "25 m\u00b2", "Mc\u00c9voy", "Espa\u00f1a", "\u20ac5 \u2013 \u00a35"]
        for enc in ("cp1252", "utf-8", "utf-8-sig", "utf-16"):
            self.put("Name\n" + "\n".join(names) + "\n", enc)
            out = self.imp("company", None, {"Name": "name"})
            self.assertNotIn("looks wrong", out)
            self.assertEqual("isn't UTF-8" in out, enc == "cp1252")
            self.assertEqual({x["name"] for x in self.rows("SELECT name FROM company")}, set(names))
            self.ok("undo")

    def test_an_encoding_that_does_not_fit(self):
        self.put("Name\nRen\u00e9e\n", "mac_roman")
        self.assertIn("there is no encoding called 'macc'", self.imp("company", None, {"Name": "name"}, "--encoding", "macc", code=2))
        self.assertIn("can't be ascii", self.imp("company", None, {"Name": "name"}, "--encoding", "ascii", code=2))

    def test_a_western_file_is_never_stopped(self):
        odd = ["M\u00aaCarmen L\u00f3pez", "M\u00aaJos\u00e9", "R\u00e9sidence N\u00b0B", "\u00a3two thousand", "N\u00bareg", "Fa\u00f1ch", "Bio\u00c9nergie", "Van\u00d6sterreich", "Acme\u2122s", "Ba\u00e8", "Samu\u00f8", "25 m\u00b2", "Total\u00b3"]
        plain = ["Ren\u00e9e", "Mu\u00f1oz", "Fran\u00e7ois", "Jo\u00e3o", "S\u00f8ren", "H\u00e9l\u00e8ne"]
        for names in [[x] for x in odd] + [odd, odd + plain, plain + ["Pawe\u00b3 Ko\u00b3ek"]]:
            self.put("Name\n" + "\n".join(names) + "\n", "cp1252")
            out = self.imp("company", None, {"Name": "name"}, "--dry-run")
            self.assertIn("isn't UTF-8", out)
            self.assertNotIn("looks wrong", out)

    def test_an_id_an_older_version_called_by_another_name(self):
        """0.12.2 took Attio and Airtable for HubSpot, and Close for "old"."""
        for system, old, a, b in (("attio", "hubspot", uuid(1), uuid(2)), ("airtable", "hubspot", "recA1b2C3d4E5f6G7", "recA1b2C3d4E5f6G8"), ("close", "old", cid("oppo", 1), cid("oppo", 2))):
            head = "id" if system == "close" else "Record ID"
            text = "%s,Name,Amount\n%s,%s deal,100\n%s,%s deal,200\n" % (head, a, system, b, system)
            self.assertIn("2 added", self.imp("deal", text, {head: "@id:" + old, "Name": "name", "Amount": "amount"}))
            g = self.look("deal", None)[1]
            self.assertEqual(g[head], "@id:" + system)
            for _ in range(2):
                self.assertIn("2 rows: 0 added", self.imp("deal", None, g))
            self.assertEqual(self.rows("SELECT count(*) n, sum(amount) s FROM deal WHERE name = '%s deal'" % system), [{"n": 2, "s": 300}])
            self.assertIn("1 added", self.imp("activities", "Deal,Note\n%s,Hello\n" % b, {"Deal": {"field": "on", "system": system}, "Note": "text"}))
            # a link to a record that has only the older tag
            self.imp("company", "%s,Name\n%s,%s co\n" % (head, a[:-1] + "9", system), {head: "@id:" + old, "Name": "name"})
            self.imp("contact", "Name,Co\n%s person,%s\n" % (system, a[:-1] + "9"), {"Name": "name", "Co": {"field": "company", "system": system}})
        self.assertEqual(self.rows("SELECT count(company) n FROM contact"), [{"n": 3}])
        # a number is only an id where it comes from
        self.imp("deal", "Id,Name\n7,One\n", {"Id": "@id:hubspot", "Name": "name"})
        self.assertIn("1 added", self.imp("deal", "Id,Name\n7,Two\n", {"Id": "@id:attio", "Name": "name"}))

    def test_a_pull_from_close_with_its_usual_fields(self):
        p, q = os.path.join(self.tmp, "p.json"), os.path.join(self.tmp, "m.json")
        self.imp("company", self.LEADS, self.look("company", self.LEADS)[1])
        row = lambda n, v, shown, cur: {"id": cid("oppo", n), "organization_id": "orga_1", "value": v, "value_formatted": shown, "value_currency": cur, "value_period": "monthly", "lead_name": "Birch", "lead_id": cid("lead", 1), "status_label": "Won", "status_type": "won"}
        save(p, {"data": [row(1, 300000, "$3,000", "USD"), row(2, 5050, "$50.50 monthly", "USD"), row(3, 900, "\u20ac9", "EUR")], "has_more": False})
        g = json.loads(self.ok("pull", "close", "deal", p).split("to decide):")[1])
        self.assertEqual((g["value"], g["lead_id"]), ({"field": "amount", "cents": True}, {"field": "company", "system": "close"}))
        save(q, g)
        self.assertIn("'9.0 EUR'", self.ok("pull", "close", "deal", p, "--map", q))
        self.assertEqual(self.rows("SELECT d.amount, o.name FROM deal d JOIN company o ON o.id = d.company ORDER BY 1 DESC"), [{"amount": 3000, "name": "Birch"}, {"amount": 50.5, "name": "Birch"}, {"amount": None, "name": "Birch"}])

    def test_close_amounts_as_shown(self):
        head = "id,lead_name,value_formatted%s\n"
        g = self.look("deal", head % "" + "%s,Birch,$50.50 monthly\n%s,Birch,\"$1,200\"\n" % (cid("oppo", 1), cid("oppo", 2)))[1]
        self.imp("deal", None, dict(g, lead_name="name"))
        self.assertEqual(self.rows("SELECT sum(amount) n FROM deal"), [{"n": 1250.5}])
        for v, cents in (("120000", True), ("1200", False), ("55", "?")):  # beside each other the two say which it is
            g = self.look("deal", head % ",value" + "%s,Birch,\"$1,200\",%s\n" % (cid("oppo", 1), v))[1]
            self.assertEqual(g["value"], {"field": "amount", "cents": cents})

    def test_names_with_a_comma_among_several(self):
        self.imp("contact", 'Name\n"Fox, Al"\nZoe Ray\n', {"Name": "name"})
        deals = 'Name,Contacts\nA,"""Fox, Al"""\nB,"Zoe Ray,""Fox, Al"""\n'
        g = self.look("deal", deals)[1]
        self.assertEqual(g["Contacts"], {"field": "contacts", "split": ","})
        self.imp("deal", None, g)
        self.imp("deal", 'Name,Contacts\nC,"Fox, Al, Zoe Ray"\n', g)
        self.assertEqual([x["n"] for x in self.rows("SELECT json_array_length(contacts) n FROM deal ORDER BY name")], [1, 2, 2])
