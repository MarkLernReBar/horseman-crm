"""Views: what moved, what a chart leaves out, people who asked not to be contacted, and views saved by earlier versions."""
import json, os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_value
from test_crm import load, read, save
from test_value import D, TEAM, Base

ON = "SELECT group_concat(r.title, ', ') FROM task_on x JOIN records r ON r.id=x.record_id WHERE x.task_id=t.id"


class Views3(Base):
    people = TEAM
    b = test_value.Money.b

    def view(self, name, *a):
        return {x.get("title"): x for x in json.loads(self.ok("view", name, "--as", "ana", "--json", *a))}

    def rows_of(self, b):
        return [dict(zip(b["cols"], r)) for r in b["rows"]]

    def deals(self, *xs):
        self.b(*[{"do": "add", "object": "deal", "at": D(-40), "force": True, "set": dict({"owner": "ana"}, **x)} for x in xs])

    def move(self, ref, stage, **x):
        self.b({"do": "set", "ref": ref, "force": True, "set": dict({"stage": stage}, **x)})

    def test_what_moved_adds_up(self):
        self.deals(*[dict(name="W%d" % i, amount=10 * i + .5) for i in range(7)], dict(name="L", amount=3), dict(name="Fwd", amount=4), dict(name="Back", stage="proposal"),
                   dict(name="Round", amount=9), dict(name="Twice", amount=8), dict(name="Still", amount=1))
        for i in range(7):
            self.move("W%d" % i, "won")
        self.move("L", "lost", lost_reason="price")
        self.move("Fwd", "proposal")
        self.move("Back", "qualifying")
        self.move("Round", "proposal")  # there and back again
        self.move("Round", "qualifying")
        self.move("Twice", "evaluating")
        self.move("Twice", "proposal")
        self.b({"do": "add", "object": "deal", "set": {"name": "Fresh", "amount": 2, "owner": "sam"}})
        b = self.view("manager")["What moved this week"]
        g = {x["name"]: x for x in b["groups"]}
        self.assertEqual([(x["name"], x["count"]) for x in b["groups"]], [("Won", 7), ("Lost", 1), ("Moved forward", 2), ("Moved back", 1), ("New", 1)])
        self.assertEqual((len(g["Won"]["rows"]), g["Won"]["rows"][0][1]), (5, "W6"))  # the biggest five
        self.assertEqual(g["Moved forward"]["rows"][0][1:3], ["Twice", "Qualifying to proposal, $8, Ana Ruiz"])
        # the same as the pipeline says, and as SQL says
        p = {x["stage"]: x for x in json.loads(self.ok("pipeline", "--days", "7", "--json"))["deal"]["stages"]}
        self.assertEqual((g["Won"]["count"], g["Won"]["value"], g["Lost"]["count"], g["Lost"]["value"]), (p["won"]["count"], p["won"]["value"], p["lost"]["count"], p["lost"]["value"]))
        self.assertEqual(g["Won"]["value"], self.rows("SELECT sum(amount) n FROM deal WHERE stage_kind='won'")[0]["n"])
        # a stage renamed since keeps its place
        def rename(s):
            x = next(z for z in s["objects"]["deal"]["fields"]["stage"]["options"] if z["name"] == "proposal")
            x.update(name="offer", was="proposal")
        self.edit_schema(rename, "--as", "ana", "--confirm")
        for x in ("Fwd", "Twice"):
            self.move(x, "offer")
        self.assertEqual({x["name"]: x["count"] for x in self.view("manager")["What moved this week"]["groups"]}, {k: x["count"] for k, x in g.items()})

    def test_expected_by_month_says_what_it_leaves_out(self):
        self.deals(dict(name="Late", amount=100, close_date=D(-3)), dict(name="Late2", amount=5.5, close_date=D(-1)), dict(name="None", amount=30), dict(name="Bare"), dict(name="Far", amount=9, close_date=D(900)),
                   dict(name="Now", amount=7, close_date=D(0)), dict(name="Next", amount=8, close_date=D(40)))
        b = self.view("manager")["Expected by month"]
        self.assertEqual([tuple(x.values()) for x in b["left_out"]], [(2, "whose close date has passed", 105.5), (2, "with no close date", 30), (1, "with a later close date", 9)])
        f = json.loads(self.ok("pipeline", "--by", "month", "--json"))["deal"]
        self.assertEqual([(x["n"], x["value"]) for x in b["left_out"]], [(f[k]["open"], f[k]["value"]) for k in ("date_passed", "no_date", "later")])
        self.assertEqual(sum(r[1] for r in b["rows"]) + sum(x["value"] for x in b["left_out"]), self.rows("SELECT sum(amount) n FROM deal WHERE stage_kind='open'")[0]["n"])
        for d in ("Late", "Late2", "None", "Bare", "Far"):
            self.move(d, "lost", lost_reason="price")
        self.assertEqual(self.view("manager")["Expected by month"]["left_out"], [])

    def quiet(self):
        self.b({"do": "add", "object": "contact", "set": {"name": "Dana", "do_not_contact": True}}, {"do": "add", "object": "contact", "set": {"name": "Jo"}})
        self.deals(dict(name="Hers", contacts=["Dana", "Jo"], amount=5), dict(name="His", contacts=["Jo"], amount=4), dict(name="Due", contacts=["Dana"], close_date=D(-2), amount=3))
        self.b(*[{"do": "task", "title": "Ring %d" % i, "on": on, "owner": "ana", "due": D(i)} for i, on in enumerate((["Dana"], ["Jo"], ["Due"]))], {"do": "task", "title": "Loose", "owner": "ana", "due": D(3)})

    def test_do_not_contact_is_marked_and_not_nagged_about(self):
        self.quiet()
        marks = lambda b: {r["title"]: r["do_not_contact"] for r in self.rows_of(b)}
        want = {"Ring 0": "do not contact Dana", "Ring 1": None, "Ring 2": "do not contact Dana", "Loose": None}
        o, w, m = self.view("overview"), self.view("week"), self.view("manager")
        self.assertEqual((marks(o["Next up"]), marks(w["To do"])), (want, want))
        self.assertEqual(o["Next up"]["mark"], "do_not_contact")
        flags = {r["title"]: r["flag"] for r in self.rows_of(o["Deals by stage"])}
        self.assertEqual((flags["Hers"], flags["His"][:5]), ("do not contact Dana", "quiet"))
        look = {r["title"]: (r["why"], r["do_not_contact"]) for r in self.rows_of(w["Deals to look at"])}
        self.assertEqual((look.get("Hers"), look["His"][1], look["Due"]), (None, None, ("close date has passed", "do not contact Dana")))
        n = next(i["value"] for i in m[None]["items"] if i["label"] == "No next step")
        self.assertEqual(n, len(json.loads(self.ok("brief", "--json"))["no_next_step"]))
        self.assertIn("do not contact Dana", self.ok("view", "record", "--set", "record=Due", "--json", "--as", "ana"))

    def test_a_date_put_off_again_and_again_shows_on_the_board(self):
        self.deals(dict(name="Slip", amount=5), dict(name="Once", amount=4))
        self.b({"do": "log", "kind": "call", "text": "x", "on": ["Slip", "Once"]})
        for d in (10, 20, 30, 25):
            self.b({"do": "set", "ref": "Slip", "set": {"close_date": D(d)}})
        for d in (10, 20):
            self.b({"do": "set", "ref": "Once", "set": {"close_date": D(d)}})
        flags = {r["title"]: r["flag"] for r in self.rows_of(self.view("overview")["Deals by stage"])}
        self.assertEqual(flags, {"Slip": "close date moved 2 times", "Once": None})
        self.assertEqual([x["title"] for x in json.loads(self.ok("brief", "--json"))["slipping"]], ["Slip"])

    def test_an_overview_saved_by_an_earlier_version(self):
        self.quiet()
        days = "CAST(julianday(:today) - julianday(substr(max(coalesce(t.last_activity_at,''), coalesce(t.\"stage_since\",''), t.created_at),1,10)) AS INTEGER)"
        old = {"title": "Overview", "blocks": [  # as 0.11.2 and 0.12.0 wrote it
            {"type": "board", "title": "Deals", "object": "deal", "format": {"value": "money"},
             "sql": "SELECT t.id, t.\"stage\" AS \"column\", t.\"name\" AS title, t.\"amount\" AS value, NULL AS subtitle, CASE WHEN %s > CASE t.\"stage\" WHEN 'qualifying' THEN 14 END THEN 'quiet ' || %s || ' days' END AS flag FROM \"deal\" t WHERE t.\"stage_kind\"='open' ORDER BY value DESC" % (days, days)},
            {"type": "table", "title": "Next up", "width": "half", "sql": "SELECT t.due, t.title, (%s) AS \"about\", t.owner FROM tasks t WHERE t.done_at IS NULL ORDER BY t.due IS NULL, t.due LIMIT 15" % ON},
            {"type": "timeline", "title": "Moved", "sql": "SELECT x.at AS at, 'a' AS title, 'b' AS text FROM changes x"}, {"type": "table", "title": "Mine", "sql": "SELECT 'x' AS flag, 'y' AS mark"}]}
        p = self.d + "/views/overview.json"
        save(p, old)
        was, x = read(p), self.view("overview")
        self.assertEqual({r["title"]: r["flag"] for r in self.rows_of(x["Deals"])}, {"Hers": "do not contact Dana", "His": "quiet 40 days", "Due": "do not contact Dana"})
        self.assertEqual([r["do_not_contact"] for r in self.rows_of(x["Next up"])], ["do not contact Dana", None, "do not contact Dana", None])
        self.assertEqual((x["Mine"]["cols"], x["Mine"]["mark"]), (["flag", "mark"], None))
        self.assertNotIn("groups", x["Moved"])
        self.ok("view", "overview", "--as", "ana")
        self.assertEqual(read(p), was)

    def test_without_the_field_nothing_is_added(self):
        self.edit_schema(lambda s: [o["fields"].pop("do_not_contact", None) for o in s["objects"].values()], "--as", "ana")
        self.assertNotIn("do_not_contact", json.dumps([self.view(v) for v in ("overview", "week", "manager")]))

    def test_new_settings_are_checked(self):
        for x, want in (({"type": "timeline", "group": "g", "sql": "SELECT 1 AS at, 2 AS title"}, "no column called g"), ({"type": "bar", "left_out": "SELECT 1 AS n", "sql": "SELECT 'a' AS label, 1 AS value"}, "must return n, label"),
                        ({"type": "table", "mark": 5, "sql": "SELECT 1 AS a"}, '"mark" must be text')):
            save(self.d + "/views/t.json", {"title": "t", "blocks": [x]})
            self.assertIn(want, self.no(2, "view", "t", "--check", "--as", "ana"))

    def test_hostile_text_stays_text(self):
        x = "</script><img src=x onerror=alert(1)>"
        self.b({"do": "add", "object": "contact", "set": {"name": x, "do_not_contact": True}}, {"do": "add", "object": "deal", "set": {"name": "D" + x, "contacts": [x], "owner": "ana", "close_date": D(2)}}, {"do": "task", "title": "T" + x, "on": [x], "owner": "ana", "due": D(1)})
        for v in ("overview", "manager", "week"):
            self.ok("view", v, "--as", "ana")
            self.assertNotIn("<img", read(self.d + "/out/%s.html" % v))


if __name__ == "__main__":
    unittest.main()
