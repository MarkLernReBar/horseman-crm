"""Moving a whole team in: nothing folded that the old system has as two, dates and authors kept, and a proof at the end."""
import csv, json, os, re, shutil, subprocess, sys, unittest, zipfile
from test_crm import Base, PY, crm, save, workbook
from test_app import node

PEOPLE = [{"id": "ana", "name": "Ana Ruiz", "email": "ana@x.com"}, {"id": "ben", "name": "Ben Ode"}]


class Moving(Base):
    def look(self, o, text, *a, name="x.csv"):
        f = os.path.join(self.tmp, name)
        if text is not None:
            save(f, text)
        out = self.ok("import", o, f, *a)
        return out, json.loads(out.split("draft map:")[1])

    def imp(self, o, text, map, *a, name="x.csv", code=0):
        f, m = os.path.join(self.tmp, name), os.path.join(self.tmp, "m.json")
        if text is not None:
            save(f, text)
        save(m, map)
        return self.ok("import", o, f, "--map", m, *a) if not code else self.no(code, "import", o, f, "--map", m, *a)

    def test_saved_before_it_is_said(self):
        f, m = os.path.join(self.tmp, "x.csv"), os.path.join(self.tmp, "m.json")
        save(f, "Name\n" + "\n".join("Co %d" % i for i in range(300)))
        save(m, {"Name": "name"})
        r, w = os.pipe()
        os.close(r)  # nobody listens
        subprocess.run([sys.executable, PY, "import", "company", f, "--map", m, "--dir", self.d], stdout=w, stderr=subprocess.DEVNULL)
        os.close(w)
        self.assertEqual(self.rows("SELECT count(*) n FROM company"), [{"n": 300}])

    def test_two_ids_are_two_records(self):
        self.imp("company", "Id,Name\n1,Acme\n", {"Id": "@id:hubspot", "Name": "name"})
        deals = "Id,Name,Co,Stage,Amount\n7,Pilot,1,won,100\n8,Pilot,1,lost,50\n9,Pilot,1,won,25\n"
        dm = {"Id": "@id:hubspot", "Name": "name", "Co": {"field": "company", "system": "hubspot"}, "Stage": "stage", "Amount": "amount"}
        out = self.imp("deal", deals, dm)
        self.assertIn("3 added", out)
        self.assertIn("2 rows share a name with an earlier row but not its hubspot id", out)
        self.assertNotIn("probably the same", out)  # two deals of one name are two
        self.assertRegex(out, r"won +2 +2 +125 +125\n")
        self.assertRegex(out, r"total +3 +3 +175 +175\n")
        self.assertNotIn("DIFFERS", out)
        self.assertIn("3 already there", self.imp("deal", deals, dm))
        # people: one name is not enough, one phone or address is
        out = self.imp("contact", "Id,Name,Phone,Email\n1,Jan Lee,212-555-0101,\n2,Jan Lee,,\n3,Jan Lee,+1 212 555 0101,\n4,Bo,,bo@x.com\n5,Bo Li,518-555-0102,BO@x.com\n6,Bo Li,,bo@x.com\n",
                       {"Id": "@id:hubspot", "Name": "name", "Phone": "phone", "Email": "email"})
        self.assertIn("6 rows: 3 added, 3 updated", out)
        self.assertIn("line 6 'Bo Li' -> 'Bo' (line 5), same email", out)
        self.assertIn("hubspot id: '5' added", out)
        self.assertIn("6 rows in the file are 3 contact records", out)
        # a later file: a namesake with an id of its own comes in, and is listed
        out = self.imp("contact", "Id,Name\n9,Jan Lee\n", {"Id": "@id:hubspot", "Name": "name"}, name="y.csv")
        self.assertIn("1 added", out)
        self.assertRegex(out, r"line 2 'Jan Lee' \[\w+\], one already here: hubspot id '9', not '1'")
        self.assertIn("stopped", self.no(3, "add", "contact", "name=Jan Lee"))  # by hand the question is still asked

    def test_deals_are_not_folded_by_a_shared_value(self):
        self.edit_schema(lambda s: s["objects"]["deal"]["fields"].update(quote={"type": "text", "unique": True}))
        out = self.imp("deal", "Id,Name,Quote,Amount\n1,One,Q1,10\n2,Two,Q1,20\n", {"Id": "@id:hubspot", "Name": "name", "Quote": "quote", "Amount": "amount"})
        self.assertIn("1 added, 0 updated, 0 already there, 1 not imported", out)
        self.assertIn("same quote as a record that is hubspot:1, but it is hubspot:2", out)
        self.assertRegex(out, r"total +2 +1 +30 +10 +DIFFERS")

    def test_a_record_does_not_change_its_id_in_a_batch(self):
        self.ok("add", "contact", "name=Jo", "email=jo@x.com", "--ext", "hubspot:1")
        op = {"do": "add", "object": "contact", "set": {"name": "Jo", "email": "jo@x.com", "role": "CEO"}, "ext": {"hubspot": "2"}}
        for how in ("fill", "update"):
            self.assertIn("same email as a record that is hubspot:1, but it is hubspot:2", self.no(3, "batch", stdin=json.dumps([{**op, "on_match": how}])))
        self.batch({**op, "ext": {"hubspot": "1"}, "on_match": "fill"})
        self.batch({**op, "ext": {"stripe": "2"}, "on_match": "fill"})
        self.assertEqual(self.rows("SELECT system, external_id FROM external ORDER BY 1"), [{"system": "hubspot", "external_id": "1"}, {"system": "stripe", "external_id": "2"}])

    def test_closed_on_the_day_it_closed(self):
        m = {"Id": "@id:hubspot", "Name": "name", "Stage": "stage", "Close": "close_date", "Began": "@at"}
        self.imp("deal", "Id,Name,Stage,Close,Began\n1,A,won,2026-03-04 10:00,2026-01-02\n2,B,proposal,2099-01-01,2026-01-02\n3,C,lost,,2026-01-02\n4,D,won,2099-01-01,2026-01-02\n", m)
        when = "SELECT name, stage, substr(created_at,1,10) c, substr(stage_since,1,10) s FROM deal ORDER BY name"
        self.assertEqual([tuple(x.values()) for x in self.rows(when)], [("A", "won", "2026-01-02", "2026-03-04"), ("B", "proposal", "2026-01-02", "2026-01-02"), ("C", "lost", "2026-01-02", "2026-01-02"), ("D", "won", "2026-01-02", "2026-01-02")])
        # the file again, some weeks on: what changed since changed when it closed, or now, and not when the deal began
        self.imp("deal", "Id,Name,Stage,Close,Began\n1,A2,won,2026-03-04,2026-01-02\n2,B,lost,2026-05-06,2026-01-02\n", m, "--on-match", "update")
        self.assertEqual([tuple(x.values()) for x in self.rows(when)][:2], [("A2", "won", "2026-01-02", "2026-03-04"), ("B", "lost", "2026-01-02", "2026-05-06")])
        now = self.rows("SELECT max(at) t FROM changes WHERE field='name' AND new='A2'")[0]["t"]
        self.assertGreater(now[:10], "2026-05-06")

    def test_authors_and_the_days_of_tasks(self):
        self.edit_schema(lambda s: s.update(people=PEOPLE))
        self.ok("add", "company", "name=Acme", "--as", "ana", "--ext", "hubspot:1")
        out, m = self.look("activities", "Record ID,Call notes,Call outcome,Call duration (HH:mm:ss),Activity date,Activity assigned to,Associated Company IDs\n"
                           "5,Hi,Busy,00:01:02,2026-01-05 10:00,Ben Ode,1\n6,Yo,Connected,,2026-01-06 10:00,Greg Olsen,1\n7,Ho,,,2026-01-07 10:00,Ana R (ana@x.com),1\n")
        self.assertEqual((m["=call"], m["Activity assigned to"]), ("kind", {"field": "by", "values": {"Ana R (ana@x.com)": "ana", "Ben Ode": "ben", "Greg Olsen": "Greg Olsen"}}))
        self.assertIn("--as", self.imp("activities", None, m, code=2))  # said once, not once for every row
        out = self.imp("activities", None, m, "--as", "ana")
        self.assertIn("1 activities: by someone who isn't in people, so the name is in the text, first is line 3", out)
        self.assertEqual([tuple(x.values()) for x in self.rows("SELECT kind, by, text FROM activities ORDER BY at")],
                         [("call", "ben", "Hi\nOutcome: Busy\nDuration: 00:01:02"), ("call", "ana", "Yo\nOutcome: Connected\nBy: Greg Olsen"), ("call", "ana", "Ho")])
        self.assertIn("3 already there", self.imp("activities", None, m, "--as", "ben"))
        _, m = self.look("tasks", "Record ID,Task Title,Task Status,Completed at,Due Date,Create Date,Assigned to,Associated Company IDs\n1,Old,Completed,2026-02-03 09:00,2026-02-01,2026-01-20 08:00,Ben Ode,1\n2,New,Not started,,2099-02-01,2026-01-21,Ben Ode,1\n")
        self.assertEqual({h: x for h, x in m.items() if h[:4] in ("Task", "Comp", "Crea")}, {"Task Title": "title", "Task Status": "done", "Completed at": "done_at", "Create Date": "at"})
        self.imp("tasks", None, m, "--as", "ana")
        self.assertEqual([tuple(x.values()) for x in self.rows("SELECT title, owner, substr(done_at,1,10) d, substr(created_at,1,10) c FROM tasks ORDER BY created_at")], [("Old", "ben", "2026-02-03", "2026-01-20"), ("New", "ben", None, "2026-01-21")])
        if shutil.which("node"):
            c = crm.Crm(self.d, "ana")
            self.assertEqual(sorted(x[3] for x in node(c.schema, c.events())["acts"].values()), ["ana", "ana", "ben"])

    def test_more_than_one_contact_on_a_deal(self):
        self.imp("contact", "Id,Name\nA,Ann\nB,Bo\nC,Cy\n", {"Id": "@id:salesforce", "Name": "name"})
        self.imp("deal", "Id,Name\nD1,Big\nD2,Small\n", {"Id": "@id:salesforce", "Name": "name"})
        out, m = self.look("deal", "Id,IsDeleted,OpportunityId,ContactId,Role,CreatedDate\n1,0,D1,A,Buyer,2026-01-01\n2,0,D1,B,CFO,2026-01-01\n3,0,D2,C,Buyer,2026-01-01\n4,1,D2,A,Buyer,2026-01-01\n")
        self.assertIn("who is on each deal", out)
        out = self.imp("deal", None, m)
        self.assertIn("rows that added to a field that holds several: contacts (1)", out)
        self.assertIn("contacts: 'Bo' also kept", out)
        self.assertEqual([tuple(x.values()) for x in self.rows("SELECT f.title a, t.title b FROM links l JOIN records f ON f.id=l.from_id JOIN records t ON t.id=l.to_id ORDER BY 1, 2")], [("Big", "Ann"), ("Big", "Bo"), ("Small", "Cy")])
        self.assertIn("0 added, 0 updated", self.imp("deal", None, m))
        self.assertIn("none here has the id salesforce:D9", self.imp("deal", "OpportunityId,ContactId\nD9,A\n", {"OpportunityId": "@id:salesforce"}))

    def test_export_links_by_id_and_comes_back(self):
        self.edit_schema(lambda s: s["objects"]["company"].update(allow_same_name=True))
        self.batch({"do": "add", "object": "company", "as": "a", "set": {"name": "Pell", "size": 1}}, {"do": "add", "object": "company", "as": "b", "set": {"name": "Pell", "size": 2}},
                   {"do": "add", "object": "contact", "as": "c", "set": {"name": "Jo", "company": "$b"}}, {"do": "add", "object": "deal", "set": {"name": "D", "company": "$b", "contacts": ["$c"], "amount": 5}},
                   {"do": "log", "kind": "call", "text": "hi", "on": ["$b", "$c"]}, {"do": "task", "title": "t", "on": ["$a"]})
        ask = ["SELECT c.name, o.size FROM contact c JOIN company o ON o.id=c.company", "SELECT d.amount, o.size FROM deal d JOIN company o ON o.id=d.company", "SELECT field, count(*) n FROM links GROUP BY 1",
               "SELECT title, size FROM activity_on JOIN records r ON r.id=record_id LEFT JOIN company o ON o.id=r.id ORDER BY 1", "SELECT size FROM task_on JOIN company o ON o.id=record_id"]
        want, all_ = [self.rows(x) for x in ask], ("company", "contact", "deal", "activities", "tasks")
        for o in all_:
            self.ok("export", o, os.path.join(self.tmp, o + ".csv"))
        with open(os.path.join(self.tmp, "contact.csv"), encoding="utf-8-sig", newline="") as h:
            r = next(csv.DictReader(h))
        self.assertEqual((r["company"], r["company_id"][:8]), ("Pell", "company_"))
        for o in all_:  # into the same CRM: every row finds itself
            out, m = self.look(o, None, name=o + ".csv")
            self.assertIn("this plugin's own export", out)
            self.assertIn("nothing to save", self.imp(o, None, m, name=o + ".csv"))
        there, self.d = self.d, os.path.join(self.tmp, "again")
        self.ok("init", "--schema", os.path.join(there, "crm.json"))
        for o in all_:
            self.assertIn(" 0 not imported", self.imp(o, None, self.look(o, None, name=o + ".csv")[1], name=o + ".csv"))
        self.assertEqual([self.rows(x) for x in ask], want)

    def test_a_hubspot_file_with_three_pipelines(self):
        def three(s):
            d = s["objects"]["deal"]["fields"]
            for n, st in (("renewal", ("upcoming", "renewed", "churned")), ("partnership", ("intro", "signed", "dropped"))):
                s["objects"][n] = {"title": "name", "value": "amount", "fields": {"name": {"type": "text"}, "amount": {"type": "money"}, "company": d["company"],
                                   "stage": {"type": "stage", "options": [{"name": st[0], "kind": "open"}, {"name": st[1], "kind": "won"}, {"name": st[2], "kind": "lost"}]}}}
            s["objects"]["contact"]["fields"]["roles"] = {"type": "choice", "many": True, "options": ["decision maker", "champion"]}
        self.edit_schema(three)
        co = "Record ID,Company name\n1,Acme\n2,Acme\n"
        self.imp("company", co, self.look("company", co)[1])
        _, m = self.look("contact", "Record ID,First Name,Last Name,Phone Number,Mobile Phone Number,Roles,Associated Company IDs,Associated Company\n1,Jo,Li,212-555-0101,212-555-0102,DECISION_MAKER;CHAMPION,2,Acme\n2,Al,Li,,,CHAMPION,1,Acme\n")
        self.assertEqual(m["Roles"]["values"], {"DECISION_MAKER": "decision maker", "CHAMPION": "champion"})
        self.imp("contact", None, m)
        self.assertEqual(self.rows("SELECT roles, phone, o.id=(SELECT record_id FROM external WHERE external_id='2' AND record_id LIKE 'company%') two FROM contact JOIN company o ON o.id=company WHERE contact.name='Jo Li'"),
                         [{"roles": '["decision maker", "champion"]', "phone": '["2125550101", "2125550102"]', "two": 1}])
        deals = ("Record ID,Deal Name,Deal Stage,Pipeline,Amount,Currency,Amount in company currency,Associated Company IDs,Associated Company\n"
                 "11,A,proposal,Sales Pipeline,100,EUR,108,2,Acme\n12,B,Renewed,Renewals,50,USD,50,2,Acme\n13,C,intro,Partnerships,,,,1,Acme\n")
        for o, n in (("deal", 1), ("renewal", 1), ("partnership", 1)):
            _, m = self.look(o, deals)
            self.assertEqual([k for k, x in m["Pipeline"]["values"].items() if x == ""], [{"deal": "Sales Pipeline", "renewal": "Renewals", "partnership": "Partnerships"}[o]])
            if o == "deal":  # the one with euros in it: the amount HubSpot converted
                self.assertEqual((m["Amount in company currency"], "Amount" in m, "Currency" in m), ("amount", False, False))
            self.assertIn("1 added", self.imp(o, None, m))
        self.assertEqual(self.rows("SELECT amount FROM deal"), [{"amount": 108}])
        notes = "Record ID,Note body,Activity date,Associated Deal IDs,Associated Company IDs\n1,x,2026-01-01,11,2\n2,y,2026-01-01,12,2\n3,z,2026-01-01,99,1\n"
        out = self.imp("activities", notes, self.look("activities", notes)[1])
        self.assertIn("1 activities are linked to only some of the records they were about; the rest aren't here, first is line 4: hubspot:99", out)
        self.assertEqual(self.rows("SELECT count(*) n FROM activity_on"), [{"n": 5}])

    def test_one_object_and_several_pipelines(self):
        self.assertIn("This file holds 2 pipelines (New: 2, Renewals: 1) and 'deal' has one set of stages", self.look("deal", "Record ID,Deal Name,Pipeline\n1,A,New\n2,B,New\n3,C,Renewals\n")[0])

    def test_salesforce_owners_are_not_dropped_in_silence(self):
        self.edit_schema(lambda s: s.update(people=PEOPLE))
        self.assertIn('"OwnerId": {"field": "owner", "values": {"005A": "?"}}', self.look("deal", "Id,IsDeleted,Name,StageName,OwnerId\n006,0,Big,won,005A\n")[0])

    def test_last_dates_are_nobodys_words(self):
        f = "Name,Last\n" + "".join("Co %d,2026-01-%02d\n" % (i, i % 28 + 1) for i in range(30))
        self.imp("company", f, {"Name": "name", "Last": "@last"})
        self.assertNotIn("Last in touch", self.ok("learn"))
        self.assertNotIn("activity kinds", self.ok("learn"))
        self.assertEqual(self.rows("SELECT count(*) n FROM company WHERE last_activity_at > '2026'"), [{"n": 30}])

    def test_lines_of_a_workbook_with_empty_rows(self):
        x = os.path.join(self.tmp, "x.xlsx")
        workbook(x, {"S": [["Name", "Size"], [], ["A", 1], [], [], ["B", "lots"]]})
        with zipfile.ZipFile(x) as z:
            parts = {n: re.sub(r'<row r="\d+"></row>', "", z.read(n).decode()) for n in z.namelist()}  # Excel leaves an empty row out
        with zipfile.ZipFile(x, "w") as z:
            for n, t in parts.items():
                z.writestr(n, t)
        self.assertIn("first is line 6", self.imp("company", None, {"Name": "name", "Size": "size"}, name="x.xlsx"))

    def test_the_same_list_twice(self):
        self.edit_schema(lambda s: s["objects"]["deal"].update(allow_same_name=True))
        f, m = "Name,Amount,Stage\nA,10,won\nB,20,proposal\nB,20,proposal\n", {"Name": "name", "Amount": "amount", "Stage": "stage"}
        self.assertIn("3 added", self.imp("deal", f, m))
        self.ok("set", self.rows("SELECT id FROM deal WHERE name='A'")[0]["id"], "stage=lost", "lost_reason=price")
        for name in ("x.csv", "x (1).csv"):  # also under the name a second download gets
            self.assertIn("would count them twice", self.imp("deal", f, m, name=name, code=3))
        self.assertEqual(self.rows("SELECT sum(amount) s FROM deal"), [{"s": 50}])
        self.assertIn("3 of them are here already", self.imp("deal", f, m, "--dry-run"))
        self.assertIn("3 added", self.imp("deal", f, m, "--force"))
        self.assertIn("1 added", self.imp("deal", "Name,Amount\nA,11\n", {"Name": "name", "Amount": "amount"}, name="new.csv"))


if __name__ == "__main__":
    unittest.main()
