"""What three first-time users ran into: a renamed stage, a first name left behind by purge, and smaller things."""
import os, unittest

import test_crm as t

FOLKS = [{"do": "add", "object": "company", "set": {"name": "Quay Dental"}},
         {"do": "add", "object": "contact", "set": {"name": "Dr. Ben Oduya", "email": "ben@quay.example", "company": "Quay Dental"}},
         {"do": "add", "object": "deal", "set": {"name": "Quay ads", "company": "Quay Dental", "contacts": ["Dr. Ben Oduya"]}}]


class RenamedStage(t.Base):
    def rename(self, old, new, was=True):
        def go(s):
            for x in s["objects"]["deal"]["fields"]["stage"]["options"]:
                if x["name"] == old:
                    x["name"] = new
                    if was:
                        x["was"] = [old]
        return go

    def setUp(self):
        super().setUp()
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme"}},
                   *({"do": "add", "object": "deal", "at": "2026-01-0%d" % n, "set": {"name": "D%d" % n, "company": "Acme", "stage": "proposal", "amount": 100, "close_date": "2026-03-01"}} for n in (1, 2, 3)),
                   {"do": "set", "ref": "D1", "at": "2026-01-20", "set": {"stage": "won"}})

    def test_records_follow_with_their_clocks_and_no_new_tasks(self):
        tasks, since = self.rows("SELECT count(*) n FROM tasks"), self.rows("SELECT name, stage_since FROM deal ORDER BY 1")
        quiet = self.ok("brief").split("GONE QUIET")[1].count("(limit")
        out = self.edit_schema(self.rename("proposal", "price sent"))
        self.assertIn("rename 'proposal' to 'price sent' in deal.stage", out)
        self.assertEqual([r["stage"] for r in self.rows("SELECT stage FROM deal ORDER BY name")], ["won", "price sent", "price sent"])
        self.assertEqual(self.rows("SELECT name, stage_since FROM deal ORDER BY 1"), since)
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), tasks)
        self.assertEqual(self.ok("brief").split("GONE QUIET")[1].count("(limit"), quiet)
        self.assertRegex(self.ok("pipeline"), r"price sent +2 +200 +19\.0 \(n=1\)")  # D1 was in it for 19 days, under its old name

    def test_won_deals_are_not_won_today(self):
        self.edit_schema(self.rename("won", "signed"))
        self.assertEqual(self.rows("SELECT substr(stage_since,1,10) d, stage_kind k FROM deal WHERE name='D1'"), [{"d": "2026-01-20", "k": "won"}])

    def test_old_name_is_still_understood_and_revert_goes_back(self):
        self.edit_schema(self.rename("proposal", "price sent"))
        self.assertIn("nothing to change", self.ok("set", "D2", "stage=proposal"))
        self.batch({"do": "add", "object": "deal", "set": {"name": "D4", "company": "Acme", "stage": "price sent", "amount": 5, "close_date": "2026-03-01"}})
        self.ok("schema", "revert")
        self.assertEqual([r["stage"] for r in self.rows("SELECT stage FROM deal ORDER BY name")], ["won", "proposal", "proposal", "proposal"])

    def test_without_was_it_says_how(self):
        self.assertIn('"was": ["proposal"]', self.edit_schema(self.rename("proposal", "price sent", was=False), code=3) + self.ok("schema", "diff", self.sf))

    def test_it_says_which_options_change(self):
        out = self.edit_schema(self.rename("evaluating", "comparing", was=False))  # nobody is in it
        self.assertIn("add 'comparing' to deal.stage", out)
        self.assertIn("remove 'evaluating' from deal.stage", out)

    def test_what_still_quotes_the_old_name_is_named(self):
        t.save(os.path.join(self.d, "views", "sent.json"), {"title": "Sent", "blocks": [{"type": "table", "title": "Sent", "sql": "SELECT id, name FROM deal WHERE stage='proposal'"}]})
        self.assertIn("the 'sent' view still says 'proposal', which is now 'price sent'", self.edit_schema(self.rename("proposal", "price sent")))

    def test_the_overview_nobody_changed_is_made_again(self):
        p = os.path.join(self.d, "views", "overview.json")
        out = self.edit_schema(self.rename("proposal", "price sent"))
        self.assertNotIn("still says", out)
        self.assertIn("'price sent'", t.read(p))
        self.assertNotIn("'proposal'", t.read(p))
        self.ok("view", "overview", "--check")
        t.save(p, dict(t.load(p), title="Mine"))
        self.assertIn("the 'overview' view still says 'price sent'", self.edit_schema(self.rename("price sent", "quoted")))
        self.assertEqual(t.load(p)["title"], "Mine")

    def test_a_plain_choice(self):
        self.ok("set", "Acme", "fit=strong")

        def go(s):
            f = s["objects"]["company"]["fields"]["fit"]
            f["options"] = [{"name": "ideal", "was": ["strong"]}] + f["options"][1:]
        self.edit_schema(go)
        self.assertEqual(self.rows("SELECT fit FROM company"), [{"fit": "ideal"}])
        self.ok("schema", "revert")
        self.assertEqual(self.rows("SELECT fit FROM company"), [{"fit": "strong"}])


class FirstNames(t.Base):
    def setUp(self):
        super().setUp()
        self.batch(*FOLKS,
                   {"do": "add", "object": "contact", "set": {"name": "Ben Marsh", "email": "marsh@x.example"}},
                   {"do": "add", "object": "contact", "set": {"name": "Will Tran", "email": "will@x.example"}},
                   {"do": "log", "kind": "call", "on": ["Dr. Ben Oduya", "Quay ads"], "text": "Ben's rival quote is lower."},
                   {"do": "log", "kind": "note", "on": ["Quay ads"], "text": "Lunch with Ben Marsh, no news."},
                   {"do": "log", "kind": "note", "on": ["Quay ads"], "text": "The benefits are clear. They will decide in May."},
                   {"do": "log", "kind": "note", "on": ["Will Tran", "Quay ads"], "text": "Will rang from the car."},
                   {"do": "task", "title": "Send Benjamin two case studies", "on": ["Quay ads"]},
                   {"do": "set", "ref": "Quay ads", "set": {"problem": "Ben says new chairs sit empty"}})

    def look(self, who):
        r = self.run_("purge", who)
        self.assertEqual(r.returncode, 3)
        return r.stdout

    def test_likely_mentions_are_listed_and_nothing_else(self):
        out = self.look("Dr. Ben Oduya")
        for x in ("Ben's rival quote is lower.", "Send Benjamin two case studies", "problem of 'Quay ads'", "'Ben Marsh'"):
            self.assertIn(x, out)
        for x in ("Lunch with", "benefits", "Will rang"):
            self.assertNotIn(x, out)
        self.assertLess(out.index("rival quote"), out.index("two case studies"))  # on the person first

    def test_a_name_that_is_a_word(self):
        out = self.look("Will Tran")
        self.assertIn("Will rang", out)
        self.assertNotIn("They will decide", out)

    def test_never_erased_by_guess_then_one_by_one(self):
        self.ok("purge", "Dr. Ben Oduya", "--confirm")
        log = "".join(t.read(os.path.join(self.d, "log", f)) for f in os.listdir(os.path.join(self.d, "log")))
        self.assertIn("rival quote", log)
        self.assertNotIn("Oduya", log)
        i = self.rows("SELECT id FROM activities WHERE text LIKE '%rival%'")[0]["id"]
        self.assertIn("nothing erased", self.no(3, "purge", i))
        self.ok("purge", i, "--confirm")
        k = self.rows("SELECT id FROM tasks WHERE title LIKE '%Benjamin%'")[0]["id"]
        self.ok("purge", k, "--confirm")
        log = "".join(t.read(os.path.join(self.d, "log", f)) for f in os.listdir(os.path.join(self.d, "log")))
        self.assertNotIn("rival quote", log)
        self.assertNotIn("Benjamin", log)
        self.assertEqual(self.rows("SELECT count(*) n FROM deal"), [{"n": 1}])

    def test_undone_ones_too(self):
        self.ok("task", "Call Ben about chairs", "--on", "Quay ads")
        self.ok("undo")
        self.assertIn("Call Ben about chairs", self.look("Dr. Ben Oduya"))

    def test_a_business_has_no_first_name(self):
        self.assertNotIn("first name", self.look("Quay Dental"))

    def test_first_names(self):
        for v, want in (("Ortega, Marisol", {"marisol"}), ("Dr. Ben Oduya", {"ben"}), ("Priya Nair & Tom Wells", {"priya", "tom"}), ("Ren\u00e9e Roy", {"renee"}), ("Sam Lee, Jr", {"sam"}), ("J Li", set()), ("", set())):
            self.assertEqual(t.crm.first_names(v), want, v)


class Small(t.Base):
    def test_today_in_sql_and_lists(self):
        self.batch(*FOLKS)
        self.assertRegex(self.rows("SELECT :today d")[0]["d"], r"^\d{4}-\d\d-\d\d$")
        self.assertIn("Quay ads", self.ok("list", "deal", "--where", "close_date IS NULL OR close_date < :today"))

    def test_and_is_an_ampersand(self):
        self.batch({"do": "add", "object": "company", "set": {"name": "Fern & Fig"}}, {"do": "add", "object": "company", "set": {"name": "FERN AND FIG"}})
        self.assertIn("Fern & Fig", self.ok("check"))


if __name__ == "__main__":
    unittest.main()
