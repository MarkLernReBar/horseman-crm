"""What a check of imports, pulls and purges found: nothing lost, shifted or brought back without a word."""
import json, os
from test_crm import Base, load, read, save
import test_imp2  # not "from": its tests would run twice
from test_app import FakeDb


class Checked(Base):
    look, imp = test_imp2.Moving.look, test_imp2.Moving.imp

    def test_a_quote_that_never_closes(self):
        text = 'Name,Size,Web\nAcme,"12 inch,a.com\nBeta,4,b.com\nGamma,5,c.com\nDelta,"6",d.com\n'
        m = {"Name": "name", "Web": "domain"}
        self.assertIn("LOOK AT LINE 2: its 'Size' holds whole rows", self.look("company", text)[0])
        self.assertIn("LOOK AT LINE 2", self.imp("company", text, m, "--dry-run"))
        with open(os.path.join(self.tmp, "w.csv"), "wb") as f:  # with the line ends of Windows, on every system
            f.write(text.replace("\n", "\r\n").encode())
        self.assertIn("LOOK AT LINE 2", self.look("company", None, name="w.csv")[0])
        self.assertNotIn("LOOK AT", self.imp("company", 'Name,Size,Web\nAcme,"12 Main St,\nTroy",a.com\n', m, "--dry-run"))

    def test_one_damaged_byte(self):
        with open(os.path.join(self.tmp, "x.csv"), "wb") as f:
            f.write("Name\nCaf\u00e9 Zo\u00eb\n".encode("utf-8") + b"Nu\xf1ez\n")
        self.imp("company", None, {"Name": "name"})
        self.assertEqual([r["name"] for r in self.rows("SELECT name FROM company ORDER BY 1")], ["Caf\u00e9 Zo\u00eb", "Nu\u00f1ez"])

    def test_a_point_that_may_be_thousands(self):
        m = {"Name": "name", "Amount": "amount"}
        self.assertIn("line 2, 'Amount': '12.500' could be thousands or a decimal", self.imp("deal", "Name,Amount\nA,12.500\nB,950\n", m, code=2))
        self.imp("deal", "Name,Amount\nA,12.500\nB,9.50\nC,0.125\n", m)
        self.assertEqual(self.rows("SELECT sum(amount) n FROM deal"), [{"n": 22.125}])

        # the others in the column say which mark is which
        out = self.imp("deal", 'Name,Amount\nD,12.500\nE,"1.250,00"\n', m)
        self.assertIn("'12.500' is read as 12500 (1 like it)", out)
        self.imp("deal", 'Name,Amount\nF,12.500\nG,"$1,200"\n', m)
        self.assertEqual(self.rows("SELECT name, amount FROM deal WHERE name > 'C' ORDER BY 1"), [{"name": "D", "amount": 12500}, {"name": "E", "amount": 1250}, {"name": "F", "amount": 12.5}, {"name": "G", "amount": 1200}])
        self.assertIn("read as 12500", self.imp("deal", 'Name,Amount\nK,12.500\nL,1.200.000\n', m, "--dry-run"))
        self.imp("deal", 'Name,Amount\nH,12.500\nI,"1.250,00"\nJ,"$1,200"\n', m, code=2)  # they contradict each other

    def test_a_nearly_empty_twin_is_offered(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(phone={"type": "phone"}, city={"type": "text"}, state={"type": "text"}))
        m = {"Id": "@id:hubspot", "Name": "name", "Web": "domain", "Phone": "phone", "City": "city", "State": "state"}
        out = self.imp("company", "Id,Name,Web,Phone,City,State\n1,Oak,oak.example,212-555-0101,Troy,NY\n2,Oak,,,,\n3,Elm,,,,\n4,Elm,elm.example,,Rome,NY\n"
                       "5,Ash,ash.example,212-555-0103,Troy,NY\n6,Ash,,212-555-0199,Utica,NY\n7,Ash,,,,\n8,Fir,,212-555-0104,,\n9,Fir,fir.example,212-555-0105,Troy,NY\n", m)
        self.assertIn("2 rows share a name with an earlier row, and one of the two is nearly empty", out)
        # Ash 7 could be either of two, and the numbers of Fir disagree
        near, two = out.split("nearly empty:")[1].split("so they may be two")
        self.assertEqual([x in near for x in ("line 3 'Oak'", "line 5 'Elm'", "'Ash'", "'Fir'")], [True, True, False, False])
        self.assertEqual([x in two for x in ("line 7 'Ash'", "line 8 'Ash'", "line 10 'Fir'")], [True] * 3)
        self.ok("batch", self.d + "/out/import-x-merge-nearly-empty.json")
        self.assertEqual(self.rows("SELECT name, domain, city FROM company WHERE name IN ('Oak', 'Elm') ORDER BY 1"),
                         [{"name": "Elm", "domain": "elm.example", "city": "Rome"}, {"name": "Oak", "domain": "oak.example", "city": "Troy"}])
        self.ok("undo")
        self.assertEqual(self.rows("SELECT count(*) n FROM company"), [{"n": 9}])

    def test_what_an_old_crm_fills_in_by_itself_is_no_detail(self):
        """HubSpot gives every company a count of decision makers and a traffic source, so no row of a real export is empty."""
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(
            phone={"type": "phone"}, city={"type": "text"}, state={"type": "text"}, linkedin_page={"type": "url"}, decision_makers={"type": "number"}, traffic={"type": "text"}, units={"type": "number"}))
        m = {"Record ID": "@id:hubspot", "Company name": "name", "Web": "domain", "Phone": "phone", "City": "city", "State": "state", "Makers": "decision_makers", "Source": "traffic", "Units": "units"}
        out = self.imp("company", "Record ID,Company name,Web,Phone,City,State,Makers,Source,Units\n"
                       "1,Oak,oak.example,212-555-0101,Troy,NY,1,Organic Search,\n2,Oak,,,,,0,Offline Sources,\n"
                       "3,Elm,elm.example,,Rome,NY,2,Direct Traffic,99\n4,Elm,,,,New York,0,Offline Sources,3\n"
                       "5,Ash,ash.example,,,,0,Offline Sources,\n6,Ash,,,Troy,,1,Direct Traffic,\n"
                       "7,Fir,fir.example,,Troy,NY,0,Offline Sources,\n8,Fir,,,,,0,Offline Sources,\n9,Fir,,,,,1,Offline Sources,\n"
                       "10,Yew,yew.example,,Troy,NY,0,Offline Sources,\n11,Yew,,,Utica,,0,Offline Sources,\n", m)
        self.assertIn("5 rows share a name with an earlier row, and one of the two is nearly empty", out)
        near = out.split("nearly empty:")[1].split("may be two")[0]
        self.assertRegex(near, r"line 3 'Oak'.*LOOK: traffic 'Offline Sources', not 'Organic Search'\n")
        self.assertRegex(near, r"line 5 'Elm'.*LOOK: .*units '3', not '99'")
        self.assertRegex(near, r"line 7 'Ash'.*LOOK: only the name links them: one has just city, the other domain")
        self.assertRegex(near, r"line 9 'Fir'.*LOOK: 3 records have this name")
        self.assertRegex(out, r"1 rows share a name with an earlier row but not its city.*\n  line 12 'Yew'")
        self.ok("batch", self.d + "/out/import-x-merge-nearly-empty.json")
        self.assertEqual(self.rows("SELECT name, count(*) n FROM company GROUP BY 1 ORDER BY 1"), [{"name": "Ash", "n": 1}, {"name": "Elm", "n": 1}, {"name": "Fir", "n": 1}, {"name": "Oak", "n": 1}, {"name": "Yew", "n": 2}])
        self.assertIn("units: 3", " ".join(x["text"] for x in self.rows("SELECT text FROM activities")))
        self.assertEqual(self.rows("SELECT decision_makers n FROM company WHERE name IN ('Ash', 'Fir', 'Oak') ORDER BY name"), [{"n": 1}, {"n": 1}, {"n": 1}])  # a real count wins over 0
        self.ok("undo")
        self.assertEqual(self.rows("SELECT count(*) n FROM company"), [{"n": 11}])

    def test_a_number_an_older_version_ran_together(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(phone={"type": "phone"}))
        self.ok("add", "company", "name=Oak", "phone=21255501011", "domain=oak.example"), self.ok("add", "company", "name=Elm", "phone=2125550102", "domain=elm.example")
        self.ok("add", "company", "name=Ash", "phone=21255501034", "domain=ash.example")
        self.assertIn('phone="(212) 555-0103"', self.imp("company", "Name,Web,Phone\nAsh,ash.example,(212) 555-0103 (front desk 4)\n", {"Name": "name", "Web": "domain", "Phone": "phone"}, "--keep-going"))
        out = self.imp("company", "Name,Web,Phone\nOak,oak.example,212-555-0101 press 1\nElm,elm.example,212-555-0102 press 2\n", {"Name": "name", "Web": "domain", "Phone": "phone"}, "--keep-going")
        self.assertIn('phone="212-555-0101"', out)
        self.assertRegex(out, r"(?s)1 phone numbers in the CRM have something else.*'Oak' .*21255501011; line 2 says '212-555-0101 press 1'")

    def test_first_and_last_are_a_name(self):
        """Unless they are the days of the first and the last talk."""
        for text, joined in (("First,Last,Email\nJo,Ash,jo@x.com\n", True), ("Name,Last,Email\nJo,2026-01-02,jo@x.com\n", False),
                             ("Name,First,Last,Email\nJo Li,Jo,Li,jo@x.com\n", False), ("First,Last,Email\nJo,2026-11-02,jo@x.com\n", False)):
            self.assertEqual("join" in str(self.look("contact", text)[1]), joined, text)
        for o, head in (("company", "Company"), ("company", "Account Name"), ("deal", "Deal name")):
            self.assertNotIn("join", str(self.look(o, head + ",First,Last,City\nBirch,Jo,Li,Troy\n")[1]), head)
        self.assertIn("join", str(self.look("contact", "Company,First,Last\nBirch,Jo,Li\n")[1]))

    def test_addresses_in_a_note_stay(self):
        with open(os.path.join(self.tmp, "x.csv"), "wb") as f:  # the same line ends on every system
            f.write(b'Name,Notes\nA,"From: Al <a.smith@x.com>\nSee <https://x.com/7>"\nB,<p>Hi <b>Jo</b><br>bye</p>\n')
        self.imp("company", None, {"Name": "name", "Notes": "@note"})
        self.assertEqual(sorted(r["text"] for r in self.rows("SELECT text FROM activities")), ["From: Al <a.smith@x.com>\nSee <https://x.com/7>", "Hi Jo\nbye"])

    def test_an_opt_out_always_comes_in(self):
        self.edit_schema(lambda s: s["objects"]["contact"]["fields"].update(do_not_contact={"type": "bool"}))
        m = {"Name": "name", "Email": "email", "Out": "do_not_contact"}
        self.imp("contact", "Name,Email,Out\nJo,jo@x.com,false\nAl,al@x.com,true\n", m)
        out = self.imp("contact", "Name,Email,Out\nJo,jo@x.com,true\nAl,al@x.com,false\n", m, name="y.csv")
        self.assertIn("do_not_contact: now 'yes', was 'no'", out)
        self.assertEqual(self.rows("SELECT sum(do_not_contact) n FROM contact"), [{"n": 2}])

    def test_purge_on_every_copy(self):
        db, name = FakeDb(), "Zedekiah Pike"
        self.ok("add", "contact", "name=" + name, "email=zed@x.com")
        self.ok("add", "contact", "name=Kim", "role=assistant of " + name)
        self.ok("set", "Kim", "role=CEO")
        self.ok("synced", "memory", "--note", "Is %s the same as Zed?" % name)
        save(os.path.join(self.tmp, "c.json"), [{"id": "c1", "at": "2090-01-05T10:00:00Z", "title": "Call " + name, "with": [name]}])
        self.ok("calls", os.path.join(self.tmp, "c.json"))

        def up():
            db.write(json.loads(self.ok("cloud", "out")))
            self.ok("cloud", "sent")
        up()
        home, other = self.d, os.path.join(self.tmp, "other")
        self.d = other
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.d = home
        save(os.path.join(home, "out", "list.csv"), name)
        out = self.ok("purge", name, "--confirm")
        self.assertIn("an earlier version of these carries it", out)
        self.assertIn("these files still hold it, delete or make them again: %s\n" % os.path.join("out", "list.csv"), out)
        self.assertNotIn(name, read(os.path.join(home, ".cloud.json")))
        self.ok("cloud", "in", *db.dump(self.tmp))  # down once more before going up
        up()
        self.d = other
        self.ok("cloud", "in", *db.dump(self.tmp))
        for d in (home, other):
            self.assertNotIn(name, read(os.path.join(d, "calls.json")))
            log = "".join(read(os.path.join(d, "log", f)) for f in os.listdir(os.path.join(d, "log")))
            self.assertNotIn("same as Zed", log)
        self.assertNotIn("same as Zed", json.dumps(db.d))
