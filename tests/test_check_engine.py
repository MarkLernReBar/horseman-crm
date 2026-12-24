"""Found while checking 0.12.0: what an older design or program may still do, and what must not be lost without a word."""
import json, os, shutil, subprocess, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_app
from test_crm import Base, PY, crm, load, read, save

TWO = [{"id": "ana", "name": "Ana"}, {"id": "bo", "name": "Bo"}]


class Older(Base):
    def test_a_design_that_used_a_new_name_for_a_note_still_opens(self):
        p = os.path.join(self.d, "crm.json")
        was = load(p)
        for k, v in (("target", 500000), ("targets", 500000), ("targets", {"every": "year"}), ("letterhead", "Acme, 1 Main St")):
            save(p, dict(was, **{k: v}))
            self.ok("brief")
            self.ok("pipeline", "--by", "month")
            self.no(2, "schema", "apply", p)
        s = json.loads(json.dumps(was))
        s["objects"]["company"]["plurals"] = ["companies"]
        save(p, s)
        self.ok("brief")
        del was["currency"]
        save(p, dict(was, curency="USD"))
        self.assertIn('Did you mean "currency"', self.no(2, "brief"))

    def test_a_saved_page_with_nothing_to_draw_yet_is_still_drawn(self):
        save(self.d + "/views/t.json", {"title": "t", "blocks": [{"type": "line", "sql": "SELECT '2026-01' x, NULL y"}, {"type": "metrics", "items": [{"label": "n", "sql": "SELECT 7"}]}]})
        self.assertIn("wrote", self.ok("view", "t"))
        self.assertIn("every value is empty", self.no(2, "view", "t", "--check"))


class Kept(Base):
    def test_a_repeating_task_done_ahead_of_its_day_comes_back(self):
        self.ok("task", "Daily", "--due", "today", "--every", "1d")
        for _ in range(3):
            self.ok("done", "Daily")
            self.assertEqual(self.rows("SELECT count(*) n FROM tasks WHERE done_at IS NULL")[0]["n"], 1)
            self.ok("edit_task", "Daily", "--due", "today")
        t = self.rows("SELECT id FROM tasks WHERE done_at IS NOT NULL ORDER BY length(id) DESC")[0]["id"]
        self.ok("reopen", t)
        self.assertEqual(self.rows("SELECT id FROM tasks WHERE done_at IS NULL"), [{"id": t}])
        if shutil.which("node"):
            self.ok("edit_task", t, "--due", "today")
            c = crm.Crm(self.d)
            x = test_app.node(c.schema, c.events(), [{"do": "done", "ref": t}])["tasks"]
            self.assertEqual([v[3] is None for v in x.values()].count(True), 1)

    def test_what_a_reader_that_left_did_not_hear_is_saved(self):
        self.edit_schema(lambda s: s.update(rules=[{"name": "r", "when": {"object": "contact", "quiet_days": 20}, "then": [{"task": "Write to {title} " + "x" * 300}]}]))
        self.batch(*[{"do": "add", "object": "contact", "set": {"name": "P %d" % n, "email": "p%d@example.com" % n}, "at": "2026-01-05"} for n in range(300)])
        p = subprocess.Popen([sys.executable, "-u", PY, "tick", "--dir", self.d], stdout=subprocess.PIPE)
        p.stdout.read(1)
        p.stdout.close()
        self.assertEqual(p.wait(), 0)
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks")[0]["n"], 300)

    def test_a_value_added_to_a_hidden_one_is_kept(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(tags={"type": "text", "many": True}))
        self.ok("add", "company", "name=Acme", "tags=old")
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(tags={"type": "number", "many": True}), "--confirm")
        self.ok("set", "Acme", "tags+=5")
        self.assertEqual(self.rows("SELECT tags FROM company"), [{"tags": "[5]"}])

    def test_tying_a_call_to_a_second_deal_keeps_who_logged_it(self):
        self.edit_schema(lambda s: s.update(people=TWO))
        self.ok("batch", "--as", "ana", stdin=json.dumps([{"do": "add", "object": "company", "set": {"name": "Acme"}}, {"do": "add", "object": "deal", "as": "a", "set": {"name": "Fleet", "company": "Acme"}},
            {"do": "add", "object": "deal", "set": {"name": "Vans", "company": "Acme"}}, {"do": "log", "kind": "call", "text": "both", "on": ["$a"], "at": "2026-01-05", "source": "ichabod:c1"}]))
        h = os.path.join(self.tmp, "h.json")
        save(h, {"format": "handoff/1", "from": "ichabod", "deals": [{"name": "Vans", "account": "Acme", "log": [{"id": "ichabod:c1", "kind": "call", "at": "2026-01-05", "text": "both"}]}]})
        self.assertIn("now tied", self.ok("handoff", "in", h, "--as", "bo"))
        self.assertEqual(self.rows("SELECT by FROM activities"), [{"by": "ana"}])


class LeftAlone(Base):
    def test_nothing_is_prepared_for_who_asked_not_to_be_contacted(self):
        self.edit_schema(lambda s: s.update(rules=[{"name": "r", "when": {"object": "contact", "quiet_days": 20}, "then": [{"task": "Write to {title}"}]}]))
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme"}},
                   {"do": "add", "object": "contact", "as": "d", "set": {"name": "Dana Reyes", "email": "dana@example.com", "company": "Acme", "do_not_contact": True}, "at": "2026-01-05"},
                   {"do": "add", "object": "contact", "set": {"name": "Omar Li", "email": "omar@example.com", "company": "Acme"}, "at": "2026-01-05"},
                   {"do": "add", "object": "deal", "set": {"name": "Fleet", "company": "Acme", "contacts": ["$d"]}}, {"do": "add", "object": "deal", "set": {"name": "Vans", "company": "Acme"}},
                   {"do": "task", "title": "Ring her", "on": ["$d"]}, {"do": "task", "title": "Draw up terms", "on": ["Fleet"]})
        self.ok("tick")
        self.assertEqual({r["title"] for r in self.rows("SELECT title FROM tasks")}, {"Write to Omar Li", "Ring her", "Draw up terms"})
        r = self.run_("handoff", "out", "--open")
        x = {d["name"]: d for d in json.loads(r.stdout)["deals"]}
        self.assertNotIn("dana@example.com", r.stdout)
        self.assertNotIn("Ring her", r.stdout)
        self.assertIn("Ring her", r.stderr)
        self.assertEqual(x["Fleet"]["people"], [{"name": "Dana Reyes", "do_not_contact": True}])
        self.assertEqual([t["title"] for t in x["Fleet"]["tasks"]], ["Draw up terms"])
        self.assertEqual(x["Vans"]["people"], [{"name": "Omar Li", "email": "omar@example.com"}])


if __name__ == "__main__":
    unittest.main()
