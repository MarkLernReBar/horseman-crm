"""crm.py pull, and the copies on a page and in a database that go with it."""
import json, os, shutil, subprocess, sys, unittest
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__))]
from datetime import datetime, timedelta, timezone
from test_crm import Base, crm, load, read, save
from test_app import FakeDb
import test_db  # not "from": its tests would run twice

NOW = datetime.now(timezone.utc)
STAGES = {"a": "qualifying", "b": "evaluating", "c": "proposal", "won": "won"}


class Pull(Base):
    def setUp(self):
        super().setUp()
        s = load(self.sf)
        s["objects"]["company"]["fields"]["mrr"] = {"type": "money", "from": "stripe"}
        s["objects"]["deal"]["fields"]["amount"]["from"] = "hubspot"
        s["objects"]["contact"]["fields"]["phones"] = {"type": "phone", "many": True}
        s["rules"] = [{"name": "hello", "when": {"object": "deal", "created": True}, "then": [{"task": "Say hello to {title}"}]}]
        save(self.sf, s)
        self.ok("schema", "apply", self.sf, "--confirm")
        self.maps = {"company": {"name": "name", "domain": "domain"}, "contact": {"name": "name", "email": "email", "jobtitle": "role", "phone": "phones", "companies": "company", "createdate": "@at"},
                     "deal": {"dealname": "name", "amount": "amount", "dealstage": {"field": "stage", "values": STAGES}, "closedate": "close_date", "companies": "company"}}

    def row(self, i, links=None, **p):
        r = {"id": str(i), "properties": p, "createdAt": "2024-03-01T10:00:00Z", "updatedAt": "2024-03-01T10:00:00Z", "archived": False}
        if links:
            r["associations"] = {k: {"results": [{"id": str(x), "type": "x"} for x in v]} for k, v in links.items()}
        return r

    def pull(self, ob, *rows, more=False, code=0, system="hubspot", page=None, flags=("--complete",)):
        f, mf = os.path.join(self.tmp, "p.json"), os.path.join(self.tmp, "m.json")
        save(f, page if page is not None else dict({"results": list(rows)}, **({"paging": {"next": {"after": "9"}}} if more else {})))
        save(mf, self.maps[ob])
        return (self.ok if not code else lambda *a: self.no(code, *a))("pull", system, ob, f, "--map", mf, *flags)

    def one(self, ob="contact"):
        return self.rows("SELECT * FROM " + ob)

    def test_their_changes_come_in_and_ours_stay(self):
        self.pull("company", self.row(9, name="Acme", domain="acme.com"))
        jo = lambda **p: self.pull("contact", self.row(1, {"companies": [9]}, **dict(dict(name="Jo", email="jo@acme.com", jobtitle="Buyer", phone="+1 212 555 0100"), **p)))
        jo()
        self.assertIn("nothing to change", jo())
        self.assertIn("1 changed", jo(name="Jo Li", jobtitle="CEO"))
        self.assertEqual((self.one()[0]["name"], self.one()[0]["role"]), ("Jo Li", "CEO"))
        self.ok("set", "jo@acme.com", "role=Owner", "phones+=+1 212 555 0199")
        out = jo(name="Jo Li", jobtitle="CEO")
        self.assertIn("CHANGED ONLY HERE, KEPT (2)", out)
        out = jo(name="Jo Li", jobtitle="VP", phone="+1 212 555 0111")  # both; and a list takes both sides' changes
        self.assertIn("role: here 'Owner', there 'VP'; was CEO", out)
        self.assertEqual((self.one()[0]["role"], json.loads(self.one()[0]["phones"])), ("Owner", ["+12125550199", "+12125550111"]))
        self.assertIn("1 of these wait", out)
        now = dict(name="Jo Li", jobtitle="VP", phone="+1 212 555 0111")
        p = lambda *f: self.pull("contact", self.row(1, {"companies": [9]}, email="jo@acme.com", **now), flags=("--complete",) + f)
        self.assertIn("there is no conflict '1.nme'", self.no(2, "pull", "hubspot", "contact", os.path.join(self.tmp, "p.json"), "--map", os.path.join(self.tmp, "m.json"), "--keep", "1.nme"))
        self.assertNotIn("CONFLICTS", p("--keep", "1.role"))
        self.assertNotIn("CONFLICTS", p())
        self.assertEqual(self.one()[0]["role"], "Owner")
        now["jobtitle"] = "Chair"
        p("--take", "all")
        self.assertEqual(self.one()[0]["role"], "Chair")
        now.update(jobtitle="", phone=None)  # emptied there: emptied here, but not what was added here
        p()
        self.assertEqual((self.one()[0]["role"], json.loads(self.one()[0]["phones"])), (None, ["+12125550199"]))
        del now["phone"]  # a field they didn't send says nothing
        self.assertIn("the pages have no 'phone'", p())
        self.assertEqual(len(json.loads(self.one()[0]["phones"])), 1)

    def test_what_the_design_fills_in_is_not_theirs(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"]["name"] and s["objects"]["company"]["fields"].update(plan_name={"type": "text", "default": "Basic"}))
        self.maps["company"]["tier"] = "plan_name"
        for _ in range(2):
            self.pull("company", self.row(9, name="Acme", domain=None, tier=None))
        self.assertEqual(self.one("company")[0]["plan_name"], "Basic")

    def test_owned_fields_follow(self):
        self.pull("deal", self.row(5, dealname="Big", amount="100", dealstage="a", closedate=None))
        self.ok("set", "Big", "amount=5", "--force")
        self.pull("deal", self.row(5, dealname="Big", amount="100", dealstage="a", closedate=None))
        self.assertEqual(self.one("deal")[0]["amount"], 100)
        self.pull("deal", self.row(5, dealname="Big", amount="", dealstage="a", closedate=None))
        self.assertEqual(self.one("deal")[0]["amount"], None)
        self.maps["company"]["money"] = "mrr"
        self.assertIn("company.mrr comes from stripe", self.pull("company", self.row(9, name="A", money="1"), code=2))

    def test_history_first_then_rules(self):
        d = lambda i, st, **k: self.row(i, dealname="D%d" % i, amount=k.get("amount"), dealstage=st, closedate=None)
        out = self.pull("deal", d(1, "c"), d(2, "won"), more=True, flags=())
        self.assertIn("written as history", out)
        self.pull("deal", d(3, "c"), flags=("--cursor", "2026-01-01T00:00:00Z"))  # its second half is history too
        self.assertEqual(self.rows("SELECT * FROM tasks"), [])
        self.assertEqual({r["created_at"][:10] for r in self.one("deal")}, {"2024-03-01"})
        self.pull("deal", d(1, "won"), d(4, "c"), flags=("--cursor", "2026-01-02T00:00:00Z"))
        self.assertEqual(sorted(r["title"] for r in self.rows("SELECT title FROM tasks")), ["Follow up on proposal: D4", "Say hello to D4"])
        when = self.rows("SELECT at FROM changes WHERE field='stage' AND new='won' AND old='proposal'")[0]["at"]
        self.assertEqual(when[:10], NOW.strftime("%Y-%m-%d"))  # not the day the deal was made

    def test_nobody_is_guessed_at(self):
        self.ok("add", "contact", "name=Dana Reyes", "email=dana@acme.com", "role=Boss")
        self.ok("add", "contact", "name=Sam Li")
        rows = [self.row(1, name="D. Reyes", email="DANA@acme.com", jobtitle="CEO"), self.row(2, name="Sam Li", email=None), self.row(3, name="New One", email="n@acme.com")]
        out = self.pull("contact", *rows)
        self.assertIn("1 added, 0 changed, 0 tied, 0 merged, 0 the same, 2 held", out)
        dana = self.rows("SELECT id FROM contact WHERE name='Dana Reyes'")[0]["id"]
        self.assertIn("add --tie 1=%s" % dana, out)
        self.assertEqual(json.loads(self.ok("get", dana, "--json"))["ext"], [])
        out = self.pull("contact", *rows, flags=("--tie", "1=" + dana, "--tie", "2=new"))
        self.assertIn("1 added, 0 changed, 1 tied", out)
        self.assertIn("role: here 'Boss', there 'CEO'; never compared before", out)
        self.assertEqual(self.rows("SELECT count(*) n FROM contact")[0]["n"], 4)
        self.assertIn("0 held", self.pull("contact", *rows))
        self.assertIn("no 77 in these pages", self.pull("contact", *rows, code=2, flags=("--tie", "77=new")))
        self.assertIn("already hubspot:3", self.pull("contact", *rows, self.row(8, name="X"), flags=("--tie", "8=n@acme.com")))

    def test_values_that_move_between_two_of_theirs(self):
        p = lambda a, b, *more: self.pull("contact", self.row(1, name="A", email=a), self.row(2, name="B", email=b), *more)
        p("a@x.com", "b@x.com")
        p("b@x.com", "a@x.com")
        self.assertEqual({r["name"]: json.loads(r["email"]) for r in self.one()}, {"A": ["b@x.com"], "B": ["a@x.com"]})
        out = p("b@x.com", "c@x.com", self.row(3, name="C", email="a@x.com"), self.row(4, name="D", email="b@x.com"))
        self.assertIn("ALREADY ON ANOTHER RECORD, LEFT OUT (1)", out)
        self.assertEqual({r["name"]: json.loads(r["email"] or "[]") for r in self.one()}, {"A": ["b@x.com"], "B": ["c@x.com"], "C": ["a@x.com"], "D": []})

    def test_merged_gone_and_deleted(self):
        p = lambda *r, **k: self.pull("contact", *r, **k)
        two = [self.row(1, name="Jo", email="jo@x.com", jobtitle="A"), self.row(2, name="Joe", email="joe@x.com", jobtitle="B"), self.row(3, name="Cy", email="cy@x.com"), self.row(4, name="Di", email="di@x.com")]
        p(*two)
        self.ok("delete", "di@x.com")
        one = self.row(7, name="Joe", email="joe@x.com", jobtitle="B", hs_merged_object_ids="1;2")
        out = p(one, two[3])
        self.assertIn("1 merged", out)
        self.assertIn("GONE FROM THERE, STILL HERE (1)", out)
        self.assertIn("DELETED HERE, LEFT ALONE (1)", out)
        self.assertEqual(sorted((r["name"], r["role"]) for r in self.one()), [("Cy", None), ("Joe", "B")])
        self.assertIn("nothing to change", p(one, two[3]))
        self.assertIn("GONE FROM THERE", p(dict(two[2], archived=True), flags=()))
        self.assertIn("isn't the complete list", p(one, more=True, code=2))
        self.assertIn("GONE FROM THERE, STILL HERE (2)", p())  # an empty list is a list
        self.assertEqual(len(self.one()), 2)
        self.ok("purge", "cy@x.com", "--confirm")
        self.assertIn("DELETED HERE, LEFT ALONE", p(two[2], flags=()))
        self.assertNotIn("Cy", read(os.path.join(self.d, "log", "me.jsonl")))

    def test_links_wait_and_are_asked_for(self):
        jo = self.row(1, {"companies": [9]}, name="Jo", email="jo@x.com")
        out = self.pull("contact", jo, flags=("--cursor", "2026-01-01T00:00:00Z"))
        self.assertIn("LINKS TO RECORDS THAT AREN'T HERE YET (1)", out)
        self.assertEqual(self.one("company"), [])
        out = self.pull("contact", self.row(2, name="Al"), flags=("--cursor", "2026-01-02T00:00:00Z"))
        self.assertIn("read them by id: 1", out)
        self.pull("company", self.row(9, name="Acme", domain=None))
        self.pull("contact", jo, flags=())
        self.assertEqual(self.rows("SELECT c.name FROM contact p JOIN company c ON c.id=p.company"), [{"name": "Acme"}])
        self.assertNotIn("waiting", self.ok("synced"))
        # no links at all in a page, as a search gives them, doesn't mean there are none
        self.assertIn("HubSpot's search never returns links", self.pull("contact", self.row(1, name="Jo", email="jo@x.com"), flags=()))
        self.assertEqual(len(self.rows("SELECT 1 FROM contact WHERE company IS NOT NULL")), 1)
        self.pull("contact", self.row(1, name="Jo", email="jo@x.com"), self.row(2, {"companies": [9]}, name="Al"), flags=())
        self.assertEqual(self.rows("SELECT name FROM contact WHERE company IS NOT NULL"), [{"name": "Al"}])
        self.ok("delete", "Acme")
        self.assertIn("LINKS TO RECORDS DELETED HERE", self.pull("contact", self.row(2, {"companies": [9]}, name="Al"), flags=()))

    def test_one_undo_and_the_cursor(self):
        a, b = "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"
        self.pull("contact", self.row(1, name="Jo"), flags=("--cursor", a))
        before = self.ok("synced")
        self.pull("contact", self.row(1, name="Jo X"), self.row(2, name="Al"), flags=("--cursor", b))
        self.assertIn(b, self.ok("synced"))
        self.ok("undo")
        self.assertEqual([r["name"] for r in self.one()], ["Jo"])
        self.assertEqual(self.ok("synced"), before)
        self.assertIn("2 rows. 1 added, 1 changed", self.pull("contact", self.row(1, name="Jo X"), self.row(2, name="Al"), flags=("--cursor", b, "--dry-run")))
        self.assertEqual(self.ok("synced"), before)
        self.assertIn("the cursor was not moved", self.pull("contact", self.row(2, name="Al"), more=True, flags=("--cursor", b)))
        self.assertIn(a, self.ok("synced"))
        for bad in ("2099-01-01T00:00:00Z", "4070908800000", " "):
            self.pull("contact", self.row(2, name="Al"), code=2, flags=("--cursor", bad))
            self.no(2, "synced", "hubspot", "--cursor", bad)
        self.ok("synced", "hubspot", "--note", "looked")  # says nothing about the cursor, so it stays
        self.assertIn(a, self.ok("synced"))

    def test_money_and_times(self):
        self.maps["company"] = {"id": "@id", "name": "name", "email": "@like", "balance": "mrr", "created": "@at"}
        cus = lambda i, n, cur="usd": {"id": "cus_%d" % i, "object": "customer", "name": "C%d" % i, "email": None, "balance": n, "currency": cur, "created": 1700000000}
        out = self.pull("company", system="stripe", page={"object": "list", "has_more": False, "data": [cus(1, 12345), cus(2, 500, "eur"), cus(3, 0, None)]})
        self.assertIn("mrr: 123.45 there, 123.45 here; 1 in another currency not counted; read from cents", out)
        self.assertEqual({r["name"]: (r["mrr"], r["created_at"][:10]) for r in self.one("company")}, {"C1": (123.45, "2023-11-14"), "C2": (None, "2023-11-14"), "C3": (0, "2023-11-14")})
        self.pull("deal", self.row(1, dealname="S", amount="1200.50", dealstage="a", closedate="1798761600000"), self.row(2, dealname="T", amount=None, dealstage="zzz", closedate=1798761600))
        self.assertEqual([(r["amount"], r["close_date"], r["stage"]) for r in self.one("deal")], [(1200.5, "2027-01-01", "qualifying"), (None, "2027-01-01", "qualifying")])
        self.assertIn("read as USD", self.pull("deal", self.row(1, dealname="S", amount="1", dealstage="a", closedate=None)))

    def test_subscriptions_add_up(self):
        self.maps["company"] = {"id": "@id", "name": "name"}
        self.pull("company", system="stripe", page=[{"id": "cus_1", "name": "A"}, {"id": "cus_2", "name": "B"}])
        sub = lambda i, c, amt, every="month", st="active", q=1: {"id": "sub_%d" % i, "object": "subscription", "customer": c, "status": st, "currency": "usd", "items": {"data": [{"quantity": q, "price": {"nickname": "Pro", "unit_amount": amt, "recurring": {"interval": every, "interval_count": 1}}}]}}
        self.maps["company"] = {"customer": "@id", "monthly": {"field": "mrr", "sum": True}}
        page = [sub(1, "cus_1", 9900, q=2), sub(2, "cus_1", 120000, "year"), sub(3, "cus_2", 9900, st="canceled")]
        self.pull("company", system="stripe", page={"object": "list", "data": page, "has_more": False}, flags=())
        self.assertEqual({r["name"]: r["mrr"] for r in self.one("company")}, {"A": 298, "B": 0})

    def test_shapes_of_pages(self):
        r = [self.row(1, name="Jo", email="jo@x.com"), self.row(2, name="Al", email="al@x.com")]
        for n, page in enumerate((r, [{"results": r[:1], "paging": {"next": {"after": "1"}}}, {"results": r[1:]}], {"content": [{"type": "text", "text": json.dumps({"results": r})}]},
                                  "\n".join(json.dumps(dict(x, note="a\u2028b"), ensure_ascii=False) for x in r), [{"type": "text", "text": json.dumps(r[0])}, {"type": "text", "text": json.dumps(r[1])}], "id,name,email\n1,Jo,jo@x.com\n2,Al,al@x.com\n")):
            self.assertIn("2 rows. %d added" % (0 if n else 2), self.pull("contact", page=page, flags=()), n)
        self.assertIn("holds an error", self.pull("contact", page={"status": "error", "message": "rate limit"}, code=2))
        self.assertIn("cut off or damaged", self.pull("contact", page='{"results": [{"id": "1"', code=2))
        self.assertIn("which column is the id", self.pull("contact", page={"ok": 1}, code=2))
        r = [{"id": "rec1", "createdTime": "2026-01-01", "fields": {"name": "Z", "jobtitle": "CEO"}}, {"id": "rec2", "fields": {"name": "Y", "jobtitle": "VP"}}]  # Airtable leaves empty fields out
        self.pull("contact", page={"records": r}, system="airtable")
        del r[0]["fields"]["jobtitle"]
        self.pull("contact", page={"records": r}, system="airtable")
        self.assertEqual(self.rows("SELECT role FROM contact WHERE name='Z'"), [{"role": None}])

    def test_draft(self):
        f = os.path.join(self.tmp, "p.json")
        save(f, {"results": [self.row(5, {"companies": [9]}, dealname="Big", amount="5", dealstage="x1", closedate=None, hs_merged_object_ids=None)]})
        out = self.ok("pull", "hubspot", "deal", f)
        g = json.loads(out.split("for you to decide):\n")[1])
        self.assertEqual((g["id"], g["dealname"], g["dealstage"], g["companies"]), ("@id", "name", {"field": "stage", "values": {"x1": "?"}}, {"field": "company", "system": "hubspot"}))
        self.maps["deal"] = g
        self.assertIn("decide what these mean", self.pull("deal", code=2, page=load(f)))
        self.assertEqual(self.one("deal"), [])

    def test_a_record_tied_by_an_id_they_hold(self):
        self.pull("company", self.row(9, name="Acme", domain="acme.com"))
        self.maps["company"] = {"id": "@id", "ref": {"field": "@is", "system": "hubspot"}, "size": "size"}
        self.assertIn("1 tied", self.pull("company", system="desk", page=[{"id": 1, "ref": 9, "size": 4}]))
        self.assertEqual(self.one("company")[0]["size"], 4)

    def test_two_people_pull_at_once(self):
        shutil.copytree(self.d, self.d + "2")
        self.pull("contact", self.row(1, name="Jo", email="jo@x.com", jobtitle="A"))
        one, self.d = self.d, self.d + "2"
        self.pull("contact", self.row(1, name="Jo", email="jo@x.com", jobtitle="A"))
        shutil.copyfile(os.path.join(self.d, "log", "me.jsonl"), os.path.join(one, "log", "other.jsonl"))
        self.d = one
        self.assertEqual(len(self.one()), 2)
        self.assertIn("1 merged", self.pull("contact", self.row(1, name="Jo", email="jo@x.com", jobtitle="A")))
        self.assertEqual(len(self.one()), 1)

    def test_two_of_theirs_merged_here(self):
        rows = [self.row(1, name="Jo", email="jo@x.com", jobtitle="A"), self.row(2, name="Al", email="al@x.com", jobtitle="B")]
        self.pull("contact", *rows)
        self.ok("merge", "jo@x.com", "al@x.com")
        out = self.pull("contact", *rows)
        self.assertIn("TWO THERE, ONE RECORD HERE (2)", out)
        i = self.one()[0]["id"]
        self.pull("contact", self.row(1, name="Jo", email="jo@x.com", jobtitle="C"), rows[1], flags=("--tie", "1=" + i))
        out = self.pull("contact", self.row(1, name="Jo", email="jo@x.com", jobtitle="D"), rows[1])
        self.assertIn("it follows 1", out)
        self.assertEqual(self.one()[0]["role"], "D")


class Page(Base):
    def push(self, db, *a):
        plan = json.loads(self.ok("cloud", "out", *a))
        db.write(plan)
        if plan["write_files"]:
            self.ok("cloud", "sent")
        return [x["path"] for b in plan["write_files"] for x in b]

    def fill(self, a, b):
        self.batch(*[{"do": "add", "object": "company", "set": {"name": "Number %d of many\u2028x\x85" % i, "domain": "n%d.com" % i, "fit_reason": "z" * 300}} for i in range(a, b)])

    def count(self):
        return self.rows("SELECT count(*) n FROM company")[0]["n"]

    def lines(self, db):
        """Saved one document per line, with nothing escaped."""
        f = os.path.join(self.tmp, "lines.jsonl")
        save(f, "\n".join(json.dumps(x, ensure_ascii=False) for x in db.d.values()))
        return f

    def test_a_line_separator_inside_a_note(self):
        db = FakeDb()
        self.fill(0, 900)
        self.assertTrue([x for x in self.push(db) if x.startswith("base/")])
        self.d = self.d + "2"
        self.ok("cloud", "in", self.lines(db))
        self.assertEqual(self.count(), 900)

    def test_a_damaged_document_is_never_written_over(self):
        db, home = FakeDb(), self.d
        self.fill(0, 900)
        self.push(db)
        last = sorted(k for k in db.d if k.startswith("base/"))[-1]
        good = db.d[last]["data"]["j"]
        db.d[last]["data"]["j"] = good[:-5]
        self.d = home + "2"
        err = self.no(2, "cloud", "in", *db.dump(self.tmp))
        self.assertIn("1 of the page's documents are damaged", err)
        self.assertIn(last[5:], err)
        some = self.count()
        self.assertTrue(0 < some < 900)
        self.fill(1000, 1900)
        self.assertNotIn(last, self.push(db))
        self.assertEqual(db.d[last]["data"]["j"], good[:-5])
        n = self.rows("SELECT id FROM company LIMIT 1")[0]["id"]
        self.ok("purge", n, "--confirm")
        self.assertIn("new page", self.no(2, "cloud", "out"))
        # the copy that still has it puts it back
        self.d = home
        self.no(2, "cloud", "in", *db.dump(self.tmp))
        self.push(db)
        self.d = home + "3"
        self.no(2, "cloud", "in", *db.dump(self.tmp))
        self.assertEqual(self.count(), 1800)

    def test_two_people_pack_at_once(self):
        db, home = FakeDb(), self.d
        self.ok("add", "company", "name=First")
        self.push(db)
        self.d = home + "2"
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.fill(0, 900)
        one = json.loads(self.ok("cloud", "out"))
        self.d = home
        self.fill(900, 1800)
        self.push(db)
        db.write(one)
        self.d = home + "3"
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.assertEqual(self.count(), 1801)

    def test_files_that_are_something_else(self):
        db = FakeDb()
        self.ok("add", "company", "name=A")
        self.push(db)
        f, meta, base, log = os.path.join(self.tmp, "x.json"), *db.dump(self.tmp)
        for x, say in (('{"rows": [1]}', "holds no documents"), ("Error: not found", "holds no documents"), ('[{"id": "b00001", "version": 2}]', "only their names"), (read(log)[:-60], "cut off or damaged")):
            save(f, x)
            self.assertIn(say, self.no(2, "cloud", "in", meta, base, f))
        save(f, "[]")
        self.assertIn("no documents in those", self.no(2, "cloud", "in", f))
        self.assertIn("0 new", self.ok("cloud", "in", meta, base, log))
        save(f, json.dumps([load_doc for load_doc in db.d.values()], indent=2))  # one value over many lines, with a remark before it
        save(f, "Below is data [careful].\n[careful]\n" + read(f) + "\nthe end")
        self.assertIn("0 new", self.ok("cloud", "in", f))

    def test_moving_to_a_new_page(self):
        db, new = FakeDb(), FakeDb()
        self.ok("add", "company", "name=A")
        self.push(db, "--slug", "one")
        self.assertEqual(self.push(db, "--slug", "one"), [])
        self.ok("add", "company", "name=B")
        self.push(new, "--slug", "two")
        self.assertEqual(self.push(new), [])
        self.d += "2"
        self.ok("cloud", "in", *new.dump(self.tmp), "--slug", "two")
        self.assertEqual(self.count(), 2)

    def test_what_never_arrived_is_sent_again(self):
        db = FakeDb()
        self.ok("add", "company", "name=A")
        self.push(db)
        self.ok("add", "company", "name=B")
        plan = json.loads(self.ok("cloud", "out"))
        self.ok("cloud", "sent")  # said, but the write had failed
        meta, base, log = db.dump(self.tmp)
        self.assertNotIn("sends them again", self.ok("cloud", "in", meta, base))  # not everything: no conclusions
        self.assertEqual(json.loads(self.ok("cloud", "out"))["write_files"], [])
        self.assertIn("1 change(s) noted as sent are not on the page", self.ok("cloud", "in", meta, base, log))
        self.assertEqual(self.push(db), [x["path"] for b in plan["write_files"] for x in b])
        self.assertIn("0 new", self.ok("cloud", "in", *db.dump(self.tmp)))
        self.assertEqual(self.push(db), [])


@unittest.skipUnless(test_db.URL, "needs CRM_TEST_DATABASE_URL")
class Limited(Base):
    """Someone who sees only their own, on a real database."""
    people, run_, pg, sync = test_db.Database.people, test_db.Database.run_, test_db.Database.pg, test_db.Database.sync

    def setUp(self):
        super().setUp()
        self.pg("drop schema if exists crm cascade; do $$ begin if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if; end $$")

    def sees(self, who, q):
        return self.pg("begin; set local role authenticated; set local request.jwt.claims = '{\"email\": \"%s@x.com\"}'; %s; commit" % (who, q))

    def test_objects_without_a_person_follow_what_they_are_linked_to(self):
        def design(s):
            s["objects"].update(donor={"title": "name", "fields": {"name": {"type": "text"}, "keeper": {"type": "person"}}},
                                gift={"title": "name", "fields": {"name": {"type": "text"}, "donor": {"type": "link", "to": "donor"}, "amount": {"type": "money"}}},
                                receipt={"title": "name", "fields": {"name": {"type": "text"}, "gift": {"type": "link", "to": "gift"}}})
        self.edit_schema(design)
        add = lambda o, a, **f: {"do": "add", "object": o, "as": a, "set": f}
        self.batch(add("donor", "b", name="Bea", keeper="bo"), add("donor", "c", name="Cal", keeper="cy"), add("donor", "n", name="Nan"),
                   add("gift", "gb", name="Bea gave", donor="$b", amount=5), add("gift", "gc", name="Cal gave", donor="$c"), add("gift", "gn", name="Nan gave", donor="$n"), add("gift", "g0", name="Unknown gave"),
                   add("receipt", "rb", name="For Bea", gift="$gb"), add("receipt", "rc", name="For Cal", gift="$gc"),
                   add("company", "co", name="Cy Co", owner="cy"), add("contact", "p", name="Pat of Cy", company="$co"), add("contact", "q", name="Quin of a deal"), add("deal", "d", name="Bo deal", owner="bo", contacts=["$q"]),
                   {"do": "log", "kind": "note", "text": "about Cal's gift", "on": ["$gc"]}, {"do": "log", "kind": "note", "text": "about Bea's gift", "on": ["$gb"]}, {"do": "log", "kind": "note", "text": "about the unknown", "on": ["$g0"]},
                   {"do": "task", "title": "thank Cal", "on": ["$gc"]}, {"do": "task", "title": "thank Bea", "on": ["$gb"]})
        say = " ".join(json.loads(self.ok("db", "out", "--tables"))["who_sees_what"])
        self.assertIn("gift has no person field", say)
        self.assertIn("1 of 4 are linked to nobody's and hidden", say)
        self.assertIn("donor: 1 of 3 have nobody in 'keeper' and are shown to everyone", say)
        self.sync()
        names = lambda who, t, c="name": self.sees(who, "select coalesce(string_agg(%s, ',' order by %s), '') from crm.%s" % (c, c, t))
        self.assertEqual([names("bo", t) for t in ("donor", "gift", "receipt", "company", "contact")], ["Bea,Nan", "Bea gave,Nan gave", "For Bea", "", "Quin of a deal"])
        self.assertEqual(names("bo", "records", "title"), "Bea,Bea gave,Bo deal,For Bea,Nan,Nan gave,Quin of a deal")
        self.assertEqual((names("bo", "activities", "text"), names("bo", "tasks", "title")), ("about Bea's gift", "thank Bea"))
        self.assertEqual(names("cy", "gift"), "Cal gave,Nan gave")
        self.assertEqual([self.sees("bo", "select count(*) from crm." + t) for t in ("links", "activity_on", "task_on")], ["4", "1", "1"])
        self.assertEqual(names("ana", "gift"), "Bea gave,Cal gave,Nan gave,Unknown gave")
        self.ok("set", "Bea", "keeper=cy")  # what hangs on it goes with it
        self.sync()
        self.assertEqual((names("bo", "gift"), names("bo", "receipt"), names("cy", "gift")), ("Nan gave", "", "Bea gave,Cal gave,Nan gave"))

    def test_a_part_of_the_database_is_not_taken_for_all_of_it(self):
        self.batch(*[{"do": "add", "object": "company", "set": {"name": "C%d" % i}} for i in range(5200)])
        self.sync()
        self.d, f = self.d + "2", os.path.join(self.tmp, "a.json")
        save(f, self.pg(self.ok("db", "ask")))
        self.assertIn("MORE TO FETCH", self.ok("db", "in", f))
        self.assertIn("more to bring in first", self.no(2, "db", "out"))
        save(f, self.pg(self.ok("db", "ask")))
        self.assertNotIn("MORE", self.ok("db", "in", f))
        self.assertEqual(self.rows("SELECT count(*) n FROM company")[0]["n"], 5200)
        self.assertEqual(json.loads(self.ok("db", "out"))["run_in_order"], [])


if __name__ == "__main__":
    unittest.main()
