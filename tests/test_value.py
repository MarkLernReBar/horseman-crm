"""Forecasts, slipping dates, duplicates, do-not-contact, handing over, rules, views and documents."""
import json, os, re, shutil, subprocess, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import date, timedelta
import test_crm, test_app
from test_crm import Base, PY, START, crm, load, read, save

TEAM = [{"id": "ana", "name": "Ana Ruiz", "email": "ana@example.com"}, {"id": "sam", "name": "Sam Ortiz"}, {"id": "tom", "name": "Tom Bell"}]
D = lambda n: (date.today() + timedelta(n)).isoformat()


class Rules(Base):
    def rules(self, *rs, **on_enter):
        def alter(s):
            s["people"], s["rules"] = TEAM, list(rs)
            s["objects"]["company"]["fields"]["renewal"] = {"type": "date"}
            s["objects"]["deal"]["fields"]["stage"]["options"][2]["on_enter"].update(on_enter)
        self.edit_schema(alter)

    def test_a_date_rule_fires_until_the_date_has_passed(self):
        self.rules({"name": "renew", "when": {"object": "company", "date": "renewal", "days_before": 60}, "then": [{"task": "Renew {title}"}]},
                   {"name": "after", "when": {"object": "company", "date": "renewal", "days_after": 5}, "then": [{"task": "Thank {title}"}]})
        self.batch_as(*[{"do": "add", "object": "company", "set": {"name": n, "renewal": D(k)}} for n, k in (("Soon", 5), ("Today", 0), ("Later", 59), ("Far", 61), ("Gone", -1))])
        self.ok("tick", "--as", "ana")
        self.assertEqual({r["title"] for r in self.rows("SELECT title FROM tasks")}, {"Renew Soon", "Renew Today", "Renew Later"})
        self.assertIn("0 rule(s)", self.ok("tick", "--as", "ana"))

    def batch_as(self, *ops):
        return self.ok("batch", "--as", "ana", stdin=json.dumps(list(ops)))

    def test_owner_of_the_task(self):
        big = {"name": "big", "when": {"object": "deal", "changed": "amount"}, "then": [{"task": "Check {title}", "owner": "{owner}"}, {"task": "Sign {title}", "owner": "tom"}]}
        self.rules(big, owner="Tom Bell")
        self.batch_as({"do": "add", "object": "company", "set": {"name": "Acme"}},
                      {"do": "add", "object": "deal", "set": {"name": "D", "company": "Acme", "owner": "sam", "amount": 5}}, {"do": "add", "object": "deal", "set": {"name": "Mine", "company": "Acme", "amount": 5}},
                      {"do": "set", "ref": "D", "set": {"stage": "proposal", "close_date": D(9)}})
        self.assertEqual({r["title"]: r["owner"] for r in self.rows("SELECT title, owner FROM tasks")},
                         {"Check D": "sam", "Sign D": "tom", "Check Mine": "ana", "Sign Mine": "tom", "Follow up on proposal: D": "tom"})
        # the page does the same
        c, _ = test_app.py(self.d)
        if shutil.which("node"):
            x = test_app.node(c.schema, c.events(), [[{"do": "set", "ref": "Mine", "set": {"owner": "sam", "amount": 7, "stage": "proposal", "close_date": D(9)}}]])
            self.assertTrue(x["made"][-1].get("ok"), x["made"])
            self.assertEqual(sorted(t[:3:2] for t in x["tasks"].values() if "Mine" in t[0] and t[0] != "Check Mine"), [["Follow up on proposal: Mine", "tom"], ["Sign Mine", "tom"], ["Sign Mine", "tom"]])
            self.assertEqual({t[2] for t in x["tasks"].values() if t[0] == "Check Mine"}, {"ana", "sam"})

    def test_owners_who_are_not_there(self):
        for own, want in (("bob", "not in the people list"), ("{amount}", "must be a person field"), ("{nope}", "must be a person field")):
            self.assertIn(want, self.edit_schema(lambda s: s.update(people=TEAM, rules=[{"name": "r", "when": {"object": "deal", "created": True}, "then": [{"task": "x", "owner": own}]}]), code=2))
        # a folder that already has one still opens, and the task goes to whoever has the record
        s = load(self.d + "/crm.json")
        s.update(people=TEAM, rules=[{"name": "r", "when": {"object": "deal", "created": True}, "then": [{"task": "x", "owner": "bob"}]}])
        save(self.d + "/crm.json", s)
        self.assertIn("'bob' is not in the people list", self.ok("add", "deal", "name=D", "owner=sam", "--as", "ana"))
        self.assertEqual(self.rows("SELECT owner FROM tasks"), [{"owner": "sam"}])


class Money(Base):
    people = TEAM

    def b(self, *ops):
        return self.ok("batch", "--as", "ana", stdin=json.dumps(list(ops)))

    def seed(self):
        this = date.today()
        self.nxt = crm.later(this.replace(day=1), "1m")
        self.b({"do": "add", "object": "company", "set": {"name": "Acme"}}, *[{"do": "add", "object": "deal", "at": D(-40), "set": dict({"name": n, "company": "Acme"}, **x)} for n, x in (
            ("A", dict(owner="ana", amount=100, close_date=str(self.nxt))), ("B", dict(owner="sam", amount=50, close_date=str(self.nxt.replace(day=9)))), ("C", dict(owner="ana", amount=30)), ("P", dict(owner="ana", amount=7, close_date=D(-3))),
            ("N", dict(owner="sam", close_date=str(self.nxt))), ("Far", dict(owner="sam", amount=9, close_date=D(900))))], {"do": "add", "object": "deal", "set": {"name": "W", "company": "Acme", "owner": "ana", "amount": 40, "stage": "won"}})

    def test_forecast(self):
        self.seed()
        f = json.loads(self.ok("pipeline", "--by", "month", "--json"))["deal"]
        self.assertEqual([(p["open"], p["value"], p["won"], p["won_value"]) for p in f["periods"]], [(0, 0, 1, 40), (3, 150, 0, 0)])
        self.assertEqual((f["date_passed"]["open"], f["no_date"]["open"], f["later"]["open"], f["no_value"]), (1, 1, 1, 1))
        self.assertIsNone(f["periods"][1]["weighted"])  # nothing to go by yet
        mine = json.loads(self.ok("pipeline", "--by", "month", "--owner", "Ana", "--json"))["deal"]
        self.assertEqual(mine["periods"][1]["value"], 100)
        self.assertEqual(json.loads(self.ok("pipeline", "--owner", "sam", "--json"))["deal"]["open_value"], 59)
        out = self.ok("pipeline", "--as", "sam")
        self.assertIn("everyone's", out)
        self.assertIn("1 open have no close_date", out)
        self.assertNotIn("everyone's", self.ok("pipeline", "--owner", "sam", "--as", "sam"))
        for by in ("week", "quarter"):
            self.assertIn("open with no date", self.ok("pipeline", "--by", by))
        self.no(2, "pipeline", "company", "--by", "month")

    def test_weighted_by_what_really_happened(self):
        self.seed()
        self.b(*[{"do": "add", "object": "deal", "force": True, "set": {"name": "Z%d" % i, "company": "Acme"}} for i in range(9)])
        self.b(*[{"do": "set", "ref": "Z%d" % i, "force": True, "set": {"stage": "won" if i < 3 else "lost", "amount": 1}} for i in range(9)])
        self.assertIsNone(json.loads(self.ok("pipeline", "--json"))["deal"]["weighted_value"])  # nine closed
        self.b({"do": "set", "ref": "P", "set": {"stage": "lost", "lost_reason": "price"}})
        d = json.loads(self.ok("pipeline", "--json"))["deal"]
        self.assertEqual((d["chances"]["qualifying"]["p"], d["weighted_value"]), (.3, round(.3 * 189, 2)))
        self.assertIn("qualifying 30% (of 10 closed)", self.ok("pipeline", "--by", "month"))
        # a chance written in the design counts until there is history, and says so
        self.edit_schema(lambda s: s["objects"]["deal"]["fields"]["stage"]["options"][2].update(p=.5), "--as", "ana")
        self.assertIn("proposal 50% (a guess in the design, 0 closed so far)", self.ok("pipeline"))

    def test_targets(self):
        self.seed()
        self.edit_schema(lambda s: s.update(targets={"every": "month", "people": {"ana": 60, "sam": 20}}), "--as", "ana")
        self.assertRegex(self.ok("pipeline", "--by", "month"), r"80 +40\n")
        self.assertRegex(self.ok("pipeline", "--by", "month", "--owner", "ana"), r"60 +20\n")
        self.assertRegex(self.ok("pipeline", "--by", "quarter"), r"240 +200\n")
        self.assertIn("per month", self.ok("pipeline", "--by", "week"))
        self.assertIn("no target for tom", self.ok("pipeline", "--by", "month", "--owner", "tom"))
        for bad, want in (({"every": "year"}, "must be"), ({"team": "lots"}, "an amount"), ({"people": {"bob": 5}}, "'bob'"), ({"peple": {}}, 'Did you mean "people"'), ({"object": "job"}, "no object 'job'")):
            self.assertIn(want, self.edit_schema(lambda s: s.update(targets=bad), "--as", "ana", code=2))

    def test_total_over_several_pipelines(self):
        def two(s):
            s["objects"]["job"] = json.loads(json.dumps(s["objects"]["deal"]))
            s["targets"] = {"team": 500}
        self.edit_schema(two, "--as", "ana")
        self.seed()
        self.b({"do": "add", "object": "job", "set": {"name": "J", "company": "Acme", "amount": 1000, "close_date": str(self.nxt)}})
        self.assertIn("all together: open 1,196", self.ok("pipeline"))
        x = json.loads(self.ok("pipeline", "--by", "month", "--json"))
        self.assertEqual((x["_total"]["periods"][1]["value"], x["_target"]), (1150, 500))
        self.assertEqual(self.ok("pipeline", "--by", "month").count("still to win"), 1)

    def test_a_date_that_keeps_moving(self):
        self.seed()
        for d in (20, 40, 60):
            self.ok("set", "C", "close_date=" + D(d), "--as", "ana")
        self.ok("set", "C", "close_date=" + D(50), "--as", "ana")
        self.ok("set", "A", "close_date=" + D(90), "--as", "ana")
        first = crm.day_text(crm.Crm(self.d, "ana"), D(20))
        self.assertIn("close date moved 2 times, first " + first, self.ok("get", "C"))
        self.assertIn("moved once", self.ok("get", "A"))
        b = json.loads(self.ok("brief", "--json"))
        self.assertEqual([(x["title"], x["slipped"]["times"], x["slipped"]["first"]) for x in b["slipping"]], [("C", 2, D(20))])
        self.assertIn("SLIPPING (1)", self.ok("brief"))
        self.ok("set", "C", "stage=lost", "lost_reason=price", "--as", "ana")
        self.assertNotIn("SLIPPING", self.ok("brief"))

    def test_reassign(self):
        self.seed()
        self.b({"do": "set", "ref": "Acme", "set": {"owner": "sam"}}, {"do": "add", "object": "deal", "set": {"name": "Old", "company": "Acme", "owner": "sam", "amount": 1, "stage": "won"}},
               {"do": "task", "title": "open", "owner": "sam"}, {"do": "task", "title": "over", "owner": "sam"}, {"do": "done", "ref": "over"}, {"do": "task", "title": "hers", "owner": "tom"})
        dry = self.ok("reassign", "sam", "tom", "--dry-run", "--as", "ana")
        self.assertIn("1 company, 3 deal and 1 open task", dry)
        self.assertEqual(self.rows("SELECT count(*) n FROM deal WHERE owner='sam'"), [{"n": 4}])
        self.assertIn("1 won or lost stay with sam", self.ok("reassign", "sam", "tom", "--as", "ana"))
        self.assertEqual(self.rows("SELECT name FROM deal WHERE owner='sam'"), [{"name": "Old"}])
        self.assertEqual({(r["title"], r["owner"]) for r in self.rows("SELECT title, owner FROM tasks")}, {("open", "tom"), ("over", "sam"), ("hers", "tom")})
        self.ok("undo", "--as", "ana")
        self.assertEqual(self.rows("SELECT count(*) n FROM deal WHERE owner='sam'"), [{"n": 4}])
        self.assertEqual(self.rows("SELECT owner FROM tasks WHERE title='open'"), [{"owner": "sam"}])
        # someone already taken off the list can still be relieved of what they hold
        self.edit_schema(lambda s: s.update(people=[p for p in TEAM if p["id"] != "sam"]), "--as", "ana")
        self.assertIn("4 deal", self.ok("reassign", "sam", "tom", "--closed", "--as", "ana"))
        self.no(2, "reassign", "sam", "tom", "--as", "ana")
        self.no(2, "reassign", "ana", "bob", "--as", "ana")


class People(Base):
    def test_possible_duplicates(self):
        self.batch({"do": "add", "object": "company", "set": {"name": "Hartley Haulage"}}, {"do": "add", "object": "company", "set": {"name": "Blue Ridge"}},
                   *[{"do": "add", "object": "contact", "force": True, "set": dict(name=n, company=co, **x)} for n, co, x in (
                       ("Bob Lee", "Hartley Haulage", {"phone": "518 555 0101", "email": "bob@example.com"}), ("Lee, Robert J.", "Hartley Haulage", {"phone": "+1 518-555-0101", "email": "robert@example.com"}),
                       ("Dana Reyes", "Hartley Haulage", {"email": "d1@example.com"}), ("Dana Reyes", "Hartley Haulage", {"email": "d2@example.com"}),
                       ("Tom Blake", "Hartley Haulage", {"email": "t1@example.com"}), ("Thomas Blake", "Blue Ridge", {"email": "t2@example.com"}),  # two companies: two people
                       ("Ruth Shah", "Blue Ridge", {"phone": "518 555 0199"}), ("Omar Shah", "Blue Ridge", {"phone": "518 555 0199"}))])  # one office phone
        p = [x["problem"] for x in json.loads(self.ok("check", "--json")) if x["kind"] == "possible duplicate"]
        self.assertEqual(len(p), 2, p)
        self.assertTrue(any("Bob Lee" in x and "Robert" in x and "same phone and company" in x for x in p), p)
        self.assertTrue(any(x.count("Dana Reyes") == 2 and "same company" in x for x in p), p)
        self.ok("add", "contact", "name=Bill Orr", "phone=518 555 0101", "company=Hartley Haulage")  # never in the way

    def test_two_records_with_one_outside_id(self):
        self.batch({"do": "add", "object": "company", "set": {"name": "One"}}, {"do": "add", "object": "company", "set": {"name": "Two"}})
        with open(self.d + "/log/other.jsonl", "w") as f:  # two copies that each pulled the same company
            for n, i in enumerate(r["id"] for r in self.rows("SELECT id FROM company")):
                f.write(json.dumps({"t": "2026-01-01T00:00:0%d.000000Z" % n, "w": "x", "tx": "t%d" % n, "n": 0, "op": "put", "id": i, "o": "company", "set": {"name": "N%d" % n}, "ext": ["hubspot:9"]}) + "\n")
        self.assertIn("share hubspot:9", self.ok("check"))

    def test_do_not_contact(self):
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme"}}, {"do": "add", "object": "contact", "set": {"name": "Dana", "email": "d@example.com", "company": "Acme"}},
                   {"do": "add", "object": "contact", "set": {"name": "Jo", "email": "j@example.com", "company": "Acme"}}, {"do": "add", "object": "contact", "set": {"name": "Nomail"}},
                   {"do": "add", "object": "deal", "at": D(-60), "set": {"name": "Big", "company": "Acme", "contacts": ["Dana"]}})
        self.ok("set", "Dana", "do_not_contact=yes")
        self.assertIn("DO NOT CONTACT: Dana", self.ok("get", "Big"))
        self.assertIn("DO NOT CONTACT Dana", self.ok("brief"))
        self.assertIn("'Dana' asked not to be contacted", self.ok("task", "Ring her", "--on", "Dana", "--due", "today"))
        out = self.ok("list", "contact", "--sendable", "--where", "company IS NOT NULL OR 1=1")
        self.assertIn("1 shown", out)
        self.assertIn("Jo", out)
        self.ok("export", "contact", self.tmp + "/x.csv", "--sendable")
        self.assertEqual(len(read(self.tmp + "/x.csv").strip().split("\n")), 2)
        self.no(2, "list", "company", "--sendable")
        at = (date.today() + timedelta(1)).isoformat() + "T14:00:00-05:00"
        r = self.run_("calls", "-", stdin=json.dumps([{"id": "1", "at": at, "title": "With Dana", "with": ["Dana"]}, {"id": "2", "at": at, "title": "With Jo", "with": ["Jo", "Big"]}]))
        self.assertIn("With Jo", r.stdout)
        self.assertNotIn("With Dana", r.stdout)
        self.assertIn("left out: With Dana", r.stderr)
        self.assertNotIn("contacted anyway", self.ok("check").lower())
        self.ok("log", "email", "Wrote to her", "--on", "Dana", "--at", D(1))
        self.assertIn("asked not to be contacted on", self.ok("check"))
        self.ok("merge", "Jo", "Dana")
        self.assertEqual(self.rows("SELECT do_not_contact d FROM contact WHERE name='Jo'"), [{"d": 1}])

    def test_someone_left_alone_never_goes_quiet(self):
        self.edit_schema(lambda s: s["objects"]["contact"].update(stale_days=5))
        self.batch({"do": "add", "object": "contact", "at": D(-50), "set": {"name": "Dana", "do_not_contact": True}}, {"do": "add", "object": "contact", "at": D(-50), "set": {"name": "Jo"}})
        c, b = test_app.py(self.d)
        self.assertEqual([c.title(i) for i, _ in b["brief"]["quiet"]], ["Jo"])
        if shutil.which("node"):
            self.assertEqual(test_app.node(c.schema, c.events())["brief"]["quiet"], b["brief"]["quiet"])


class Views(Base):
    people = TEAM

    def test_built_in_views(self):
        Money.seed(self)
        self.ok("task", "Ring", "--on", "A", "--due", "today", "--as", "ana")
        out = self.ok("view")
        for v in ("manager", "week", "quote", "receipt"):
            self.assertRegex(out, r"(?m)^%s .*\(built in\)$" % v)
        b = json.loads(self.ok("view", "manager", "--json"))
        rep = next(x for x in b if x["title"] == "Person by person")
        ana = dict(zip(rep["cols"], next(r for r in rep["rows"] if r[0] == "Ana Ruiz")))
        self.assertEqual((ana["open"], ana["open_value"], ana["won_value"], ana["win_rate"]), (3, 137, 40, 1))
        self.assertIn("say whose week", self.no(2, "view", "week"))
        w = json.loads(self.ok("view", "week", "--as", "sam", "--json"))
        self.assertEqual(next(i["value"] for i in w[0]["items"] if i["label"] == "Open deals"), 59)
        self.ok("view", "manager", "--save", "--as", "ana")
        self.assertIn("last {days} days", read(self.d + "/views/manager.json"))
        self.assertIn("last 7 days", self.ok("view", "manager", "--set", "days=7", "--json"))

    b = Money.b

    def test_every_starter_and_kind_of_people(self):
        import glob
        for f in glob.glob(START + "/*.json"):
            for ppl in ([], TEAM):
                s = load(f)
                s["people"], d = ppl, os.path.join(self.tmp, os.path.basename(f)[:-5] + str(len(ppl)))
                save(self.sf, s)
                crm_ = lambda *a: subprocess.run([sys.executable, PY, a[0], "--dir", d, *a[1:]], capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(crm_("init", "--schema", self.sf).returncode, 0, f)
                self.assertNotIn('"p"', read(f))
                for v in [x.split(" ")[0] for x in crm_("view").stdout.split("\n") if "(built in)" in x or x.startswith("overview")]:
                    if v not in ("quote", "receipt"):
                        r = crm_("view", v, "--check", "--as", "ana")
                        self.assertEqual(r.returncode, 0, (f, v, r.stderr))

    def test_charts_refuse_text(self):
        for t, sql, want in (("bar", "SELECT 'a' AS label, 'much' AS value", "holds text ('much')"), ("line", "SELECT 1 x, 'a' y", "holds text"), ("line", "SELECT 1 x, NULL y", "every value is empty")):
            save(self.d + "/views/t.json", {"title": "t", "blocks": [{"type": t, "sql": sql}]})
            self.assertIn(want, self.no(2, "view", "t", "--check", "--as", "ana"))
        save(self.d + "/views/t.json", {"title": "t", "blocks": [{"type": "bar", "sql": "SELECT 'a' AS label, '12.5' AS value UNION ALL SELECT 'b', NULL"}]})
        self.ok("view", "t", "--check", "--as", "ana")

    def test_an_undated_import_is_not_today(self):
        self.ok("add", "company", "name=Acme", "--as", "ana")
        save(self.tmp + "/n.csv", "company,text,date\nAcme,Old note,\nAcme,Dated,2026-02-03 10:00\n")
        save(self.tmp + "/m.json", {"company": "on", "text": "text", "date": "at"})
        self.ok("import", "activities", self.tmp + "/n.csv", "--map", self.tmp + "/m.json", "--as", "ana")
        self.ok("log", "note", "Now", "--on", "Acme", "--as", "ana")
        got = {r[2]: r[0] for r in next(b for b in json.loads(self.ok("view", "overview", "--json")) if b["type"] == "timeline")["rows"]}
        self.assertIsNone(got["Old note"])
        self.assertTrue(got["Dated"].startswith("2026-02-03"))
        self.assertIsNotNone(got["Now"])


class Paper(Base):
    starter = "quote-to-job"

    def doc(self, kind, ref):
        return json.loads(self.ok("view", kind, "--set", "record=" + ref, "--json"))[0]["doc"]

    def seed(self, **head):
        self.edit_schema(lambda s: (s.update(letterhead=dict(lines=["1 <b>Road</b>"], **head)), s["objects"]["job"]["fields"].update(deposit_paid={"type": "money"})))
        self.batch({"do": "add", "object": "customer", "as": "c", "set": {"name": "Dana <i>Reyes</i>", "email": "d@example.com"}}, {"do": "add", "object": "job", "as": "j", "set": {"name": "Roof", "customer": "$c"}},
                   *[{"do": "add", "object": "quote_line", "set": dict({"item": i, "job": "$j", "price_each": e}, **({"quantity": n} if n else {}))} for i, n, e in (("Slate", 3, 33.335), ("Skip", None, .1), ("Lead", 1.5, 10.01))])

    def test_the_sums_are_right(self):
        self.seed(tax_name="VAT", tax_rate=.2, valid_days=30)
        x = self.doc("quote", "Roof")
        # each line as shown: 3 x 33.335 = 100.01 (half a cent up), .10, 15.02 (15.015)
        self.assertEqual([l["amount"] for l in x["lines"]], ["100.01", "0.10", "15.02"])
        self.assertEqual((x["net"], x["tax"], x["total"], x["tax_name"]), ("115.13", "23.03", "138.16", "VAT 20%"))
        self.assertEqual(x["to"], ["Dana <i>Reyes</i>", "d@example.com"])
        self.ok("set", "Roof", "price=138.16", "deposit_paid=38.16")
        x = self.doc("quote", "Roof")
        self.assertEqual((x["due"], x["paid"]), ("100.00", [["Deposit paid", "38.16"]]))
        self.assertEqual(self.doc("receipt", "Roof")["got"], "38.16")
        self.ok("view", "quote", "--set", "record=Roof")
        h = read(self.d + "/out/quote-Roof.html")
        self.assertNotIn("<i>Reyes", h)
        self.assertNotIn("<b>Road", h)
        self.assertIn("Dana &lt;i&gt;Reyes", h)
        self.assertNotIn("http://", h.replace("http://www.w3.org/2000/svg", ""))
        self.ok("set", "Roof", "price=100")
        self.assertIn("put one of them right first", self.no(2, "view", "quote", "--set", "record=Roof"))

    def test_tax_already_in_it_and_one_line(self):
        self.seed(tax_rate=.25, tax_included=True)
        x = self.doc("quote", "Roof")
        self.assertEqual((x["total"], x["tax"]), ("115.13", "23.03"))
        self.batch({"do": "add", "object": "job", "set": {"name": "Gutter", "customer": "d@example.com", "price": 50}}, {"do": "add", "object": "job", "set": {"name": "Bare", "customer": "d@example.com"}})
        self.assertEqual([(l["item"], l["amount"]) for l in self.doc("quote", "Gutter")["lines"]], [("Gutter", "50.00")])
        self.assertIn("no price yet", self.no(2, "view", "quote", "--set", "record=Bare"))
        self.assertIn("nothing received", self.no(2, "view", "receipt", "--set", "record=Gutter"))

    def test_a_gift(self):
        def gifts(s):
            s["objects"]["gift"] = {"title": "name", "value": "amount", "plural": "gifts of money", "fields": {"name": {"type": "text"}, "giver": {"type": "link", "to": "customer"}, "amount": {"type": "money"}, "came": {"type": "date"}, "private_note": {"type": "text"}}}
            s["currency"], s["date_order"], s["letterhead"] = "GBP", "dmy", {"tax_rate": .2}
        self.edit_schema(gifts)
        self.batch({"do": "add", "object": "customer", "set": {"name": "Jo"}}, {"do": "add", "object": "gift", "set": {"name": "G1", "giver": "Jo", "amount": 25, "came": "2026-02-03", "private_note": "wants a favour"}})
        x = self.doc("receipt", "G1")
        self.assertEqual((x["got"], x["to"], x["dates"][0], x["tax"]), ("25.00", ["Jo"], ["Received", "3 February 2026"], None))
        self.assertNotIn("favour", json.dumps(x))
        os.remove(self.d + "/views/overview.json")  # the one made before there were gifts
        self.assertIn("Gifts of money by month", self.ok("view", "overview", "--json"))


if __name__ == "__main__":
    unittest.main()
