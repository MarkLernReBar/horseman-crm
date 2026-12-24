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
