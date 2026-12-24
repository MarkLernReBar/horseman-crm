"""The live page itself, in a real browser. Needs Node with Playwright and Chromium; skipped without them."""
import json, os, shutil, subprocess, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE]
from test_app import FakeDb
from test_crm import Base, ROOT, crm


@unittest.skipUnless(shutil.which("node"), "Node not installed")
class Page(Base):
    got = None

    def setUp(self):
        super().setUp()
        if Page.got is None:
            Page.got = {}  # one drive for all of them, even if it breaks
            Page.got = self.drive()
        if Page.got is False:
            self.skipTest("no Playwright browser here")
        g = Page.got.get(self._testMethodName[5:])
        self.assertFalse(isinstance(g, str) and g.startswith("STOPPED"), g)
        self.g = g

    def drive(self):
        def alter(s):
            s.update(people=[{"id": "ana", "name": "Ana Li"}, {"id": "bo", "name": "Bo Ray"}, {"id": "cy", "name": "Cy Fox"}], phone_prefix="+1")
            s["objects"]["contact"]["fields"].update(address={"type": "text"}, site={"type": "url", "many": True}, phone={"type": "phone", "many": True})
        self.edit_schema(alter)
        # x*90 is a name too long for a phone
        deal = lambda n, who, **x: {"do": "add", "object": "deal", "set": dict({"name": n, "company": "Acme", "owner": who, "amount": 1000, "problem": "x"}, **x)}
        self.ok("batch", "-", "--as", "ana", stdin=json.dumps([
            {"do": "add", "object": "company", "set": {"name": "Acme", "domain": "acme.com"}}, {"do": "add", "object": "company", "set": {"name": "x" * 90}},
            {"do": "add", "object": "contact", "set": {"name": "Jo", "company": "Acme", "email": ["jo+a@acme.com"], "phone": ["518 555 0134", "+44 20 7946 0958 x12"], "address": "1 Mill Lane & Co", "site": ["https://acme.com/jo", "http://plain.example.com"]}},
            deal("Pilot", "ana", close_date="+20d"), deal("Second", "bo"), deal("Third", "bo"),
            {"do": "task", "title": "Call Jo", "due": "today", "on": ["Pilot"]}, *[{"do": "task", "title": "Write %d" % i, "due": "today", "on": ["Pilot"]} for i in range(3)]]))
        db = FakeDb()
        db.write(json.loads(self.ok("cloud", "out")))
        c = crm.Crm(self.d)
        r = subprocess.run(["node", os.path.join(HERE, "page.js")], input=json.dumps({"app": os.path.join(ROOT, "app"), "docs": {k: v["data"] for k, v in db.d.items()}, "ids": {c.title(i): i for i in c.recs}}),
                           capture_output=True, text=True, encoding="utf-8", timeout=180)
        if r.returncode == 3:
            return False
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_errors(self):
        self.assertEqual(self.g, [])

    def test_undo(self):
        """The toast is inside the open record, so it can be pressed and is read out; focus stays in the note box."""
        self.assertEqual(self.g, {"said": "Note on Pilot: hello\nUndo", "focus": True, "heard": "Note on Pilot: hello", "after": False, "then": "Undone", "name": "Deal: Pilot"})

    def test_failed(self):
        self.assertIn("Not saved", self.g["said"])
        self.assertEqual((self.g["kept"], self.g["focus"]), (True, "f:problem"))

    def test_drafts(self):
        self.assertEqual(self.g, ["half a note", "half a note", ">half a note"])  # a teammate's change keeps the caret too

    def test_refused(self):
        self.assertEqual(self.g, ["12 thousand", True, "$12,000", "f:amount"])

    def test_closing(self):
        self.assertEqual(self.g, [None, True])

    def test_trail(self):
        self.assertEqual(self.g, ["Acme", "Pilot", None, "#b-deal"])

    def test_history(self):
        self.assertRegex(self.g, r"Ana Li, today .*, on this page\s+Amount: \$12,000, was \$1,000")
        self.assertIn("with Claude", self.g)

    def test_needs(self):
        self.assertIn("add the close date", self.g["asked"])
        self.assertEqual((self.g["focus"], self.g["said"], self.g["ask"], self.g["at"]), ("f:close_date", "Second moved to proposal\nUndo", 0, ["Second"]))

    def test_drop(self):
        self.assertEqual(self.g, ["Pilot"])

    def test_mine(self):
        self.assertEqual(self.g, ["3 open, $14,000", True, "1 open, $12,000", "1 open, $12,000"])

    def test_keyboard(self):
        self.assertEqual(self.g, ["Pilot", True, "half a thought"])

    def test_twice(self):
        self.assertEqual(self.g, [1, "and next"])

    def test_search(self):
        self.assertEqual(self.g, ["Contacts", ""])

    def test_links(self):
        self.assertEqual(self.g, [["Email", "mailto:jo%2Ba@acme.com", "jo+a@acme.com"], ["Call", "tel:+15185550134", "+1 518 555 0134"], ["Call", "tel:+442079460958,12", "+44 207 946 0958 x12"],
                                  ["Map", "https://www.google.com/maps/search/?api=1&query=1%20Mill%20Lane%20%26%20Co", "1 Mill Lane & Co"], ["Open", "https://acme.com/jo", "https://acme.com/jo"]])

    def test_phone(self):
        self.assertEqual(self.g, {"scroll": True, "seen": True, "wide": [390, 390], "gone": "You no longer have access to this CRM.", "errors": []})

    def test_claude(self):
        self.assertIn("Tell me that and I\u2019ll save it all.", self.g["refused"])
        self.assertEqual((self.g["words"], self.g["note"], self.g["stored"], self.g["errors"]), ("Spoke to Third", 1, False, []))
        self.assertIn("Third has been deleted", self.g["gone"])

    def test_people(self):
        self.assertEqual(self.g, ["Who are you?\nAna Li\nDee New\nCy Fox", "ana"])

    def test_unknown(self):
        self.assertEqual(self.g, [1, "", []])

    def test_overnight(self):
        self.assertEqual(self.g, [False, True])

    def test_odd(self):
        self.assertEqual(self.g, [False, "This CRM can\u2019t be opened right now. Close the page and try again later.", []])

    def test_adding(self):
        g = self.g
        self.assertEqual((g["start"], g["email"], g["kept"], g["still"]), ("new name", ["Jo already has the email jo+a@acme.com Open it", "new email"], "JO+a@acme.com", "New contact"))
        self.assertEqual(([x.split("\n")[0] for x in g["found"]], g["after"]), (["Acme acme.com", "Add \u201cacm\u201d as a new company"], "Remove"))
        self.assertEqual((g["offline"][0].split("\n")[0], g["offline"][1:]), ("Not saved. Check your connection and try again.", [None, 0]))
        rosa = "Rosa <img src=x onerror=alert(1)>"
        self.assertEqual((g["saved"][0].split("\n")[0], g["saved"][1]), (rosa + " added", 1))
        self.assertIn(rosa, g["saved"][3])
        e = g["event"][0]
        self.assertEqual((len(g["event"]), e["op"], e["w"], e["src"], e["o"], sorted(e["set"])), (1, "put", "bo", "page", "contact", ["company", "email", "name"]))
        self.assertEqual(g["form"], ["Acme", "bo", ["Name", "Company", "Contacts", "Owner", "Amount"]])
        self.assertEqual((g["same"], g["typed"], g["raced"]), ("Pilot is already here Open it Add anyway", "Fourth", "Fourth is already here Open it Add anyway"))
        self.assertEqual((g["back"][0], g["back"][1].split(" ")[0], g["back"][2]), ("Acme", "+deal", 2))
        self.assertEqual((g["missing"], g["neu"]), ("'Fifth' is missing company Save without it", ["Add \u201cZed\u201d as a new company"]))
        self.assertEqual((g["fifth"][0], g["twice"]), ({"name": "Zed"}, [None, 1]))
        self.assertEqual({k: v for k, v in g["fifth"][1].items() if k != "company"}, {"name": "Fifth", "owner": "bo", "stage": "qualifying", "amount": 5000})
        self.assertEqual(g["errors"], [])

    def test_notes(self):
        g = self.g
        self.assertLessEqual({"note", "call", "email", "meeting"}, set(g["kinds"]))
        self.assertRegex(g["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")
        self.assertEqual((g["plain"]["kind"], "at" in g["plain"]), ("note", False))  # now, as the script writes it
        self.assertEqual((g["met"]["kind"], g["met"]["at"], g["again"], g["errors"]), ("meeting", "2026-11-05T19:30:00.000000Z", "note", []))

    def test_clearing(self):
        self.assertEqual((self.g["order"][-1], self.g["company"].split("\n")[0], self.g["name"], self.g["errors"]), ("Name", "Fifth: company cleared. 'Fifth' is missing company", "A deal needs a name", []))

    def test_leaving(self):
        self.assertEqual(self.g, ["Saving", 1])


if __name__ == "__main__":
    unittest.main()
