"""What three first-time users ran into: a renamed stage, a first name left behind by purge, and smaller things."""
import json, os, shutil, unittest
from datetime import date, timedelta

import test_app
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

    def agree(self, want):
        """No path leaves a deal in a stage that is gone, here or on the page, and check would say so."""
        self.assertEqual({r["name"]: r["stage"] for r in self.rows("SELECT name, stage FROM deal")}, want)
        self.assertNotIn("DOESN'T FIT", self.ok("check"))
        if shutil.which("node"):
            c = t.crm.Crm(self.d)
            page = test_app.node(c.schema, c.events())
            self.assertEqual({r["f"]["name"]: r["f"].get("stage") for r in page["recs"].values() if r["o"] == "deal"}, want)
            self.assertEqual(page["since"], c.stage_since())

    def tx(self, *ops):
        return self.batch(*ops).strip().split("saved ")[1].split()[0]

    def test_undo_after_a_rename_lands_in_the_new_name(self):
        i = self.tx({"do": "set", "ref": "D2", "set": {"stage": "evaluating", "problem": "slow"}})
        self.edit_schema(self.rename("proposal", "quoted"))
        self.ok("undo", i)
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_undoing_a_merge_after_a_rename(self):
        self.ok("merge", "D2", "D3")
        i = t.crm.Crm(self.d).log[-1]["tx"]
        self.edit_schema(self.rename("proposal", "quoted"))
        self.ok("undo", i)
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_a_copy_that_had_not_heard_of_the_rename(self):
        self.ok("set", "D3", "stage=evaluating", "problem=slow")
        i = t.crm.Crm(self.d).lookup("D3")[0]
        self.edit_schema(self.rename("proposal", "quoted"))
        e = {"t": "2099-01-01T00:00:00Z", "w": "bo", "tx": "tx_bo", "n": 0, "op": "put", "id": i, "set": {"stage": "proposal"}}
        t.save(os.path.join(self.d, "log", "bo.jsonl"), json.dumps(e) + "\n")
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_an_earlier_change_can_still_be_undone(self):
        self.ok("set", "D2", "stage=evaluating", "problem=slow")
        i = self.tx({"do": "set", "ref": "D2", "set": {"stage": "proposal"}})
        self.edit_schema(self.rename("proposal", "quoted"))
        self.ok("undo", i)
        self.agree({"D1": "won", "D2": "evaluating", "D3": "quoted"})

    def test_renamed_twice_and_back(self):
        i = self.tx({"do": "set", "ref": "D2", "set": {"stage": "evaluating", "problem": "slow"}})
        self.edit_schema(self.rename("proposal", "quoted"))
        self.edit_schema(self.rename("quoted", "price sent"))  # says only that it was "quoted"
        self.ok("undo", i)
        self.agree({"D1": "won", "D2": "price sent", "D3": "price sent"})
        self.ok("schema", "revert")
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_a_list_of_choices(self):
        def field(s):
            s["objects"]["deal"]["fields"]["kinds"] = {"type": "choice", "many": True, "options": ["web", "social", "print"]}
        self.edit_schema(field)
        self.ok("set", "D2", "kinds=web", "kinds=social")
        i = self.tx({"do": "set", "ref": "D2", "set": {"kinds-": "web"}})

        def one(s):
            s["objects"]["deal"]["fields"]["kinds"]["options"] = [{"name": "digital", "was": ["web", "social"]}, "print"]
        self.edit_schema(one)
        self.ok("undo", i)
        self.ok("set", "D3", "kinds+=Web")
        self.assertEqual([r["kinds"] for r in self.rows("SELECT kinds FROM deal WHERE name<>'D1' ORDER BY name")], ['["digital"]'] * 2)
        self.agree({"D1": "won", "D2": "proposal", "D3": "proposal"})

    def test_an_old_name_used_again_for_something_new(self):
        self.edit_schema(self.rename("proposal", "quoted"))

        def again(s):
            ops = s["objects"]["deal"]["fields"]["stage"]["options"]
            q = next(x for x in ops if x["name"] == "quoted")
            del q["was"]
            ops.insert(0, {"name": "proposal", "kind": "open"})
        self.edit_schema(again)
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_a_copy_that_does_not_know_was_on_options(self):
        """0.12.2 and pages published then read the log as it is written."""
        since = {r["name"]: r["stage_since"] for r in self.rows("SELECT name, stage_since FROM deal")}
        self.edit_schema(self.rename("proposal", "quoted"))
        c, seen = t.crm.Crm(self.d), {}
        for e in c.log:
            if e["op"] == "put" and "stage" in (e.get("set") or {}):
                seen[c.title(e["id"])] = (e["set"]["stage"], c.local_day(e.get("at") or e["t"]))
        self.assertEqual({k: v[0] for k, v in seen.items()}, {"D1": "won", "D2": "quoted", "D3": "quoted"})
        self.assertEqual({k: str(v[1]) for k, v in seen.items()}, {k: v[:10] for k, v in since.items()})
        i = c.log[-1]["tx"]
        self.ok("undo", i)
        self.agree({"D1": "won", "D2": "quoted", "D3": "quoted"})

    def test_two_stages_joined_come_apart_again(self):
        self.batch({"do": "add", "object": "deal", "set": {"name": "D5", "company": "Acme", "stage": "evaluating", "problem": "slow"}})

        def join(s):
            f = s["objects"]["deal"]["fields"]["stage"]
            f["options"] = [x for x in f["options"] if x["name"] != "proposal"]
            next(x for x in f["options"] if x["name"] == "evaluating")["was"] = ["proposal"]
        self.edit_schema(join)
        self.agree({"D1": "won", "D2": "evaluating", "D3": "evaluating", "D5": "evaluating"})
        self.ok("set", "D3", "stage=qualifying")
        self.ok("set", "D3", "stage=evaluating", "problem=slow")
        self.ok("schema", "revert")
        self.agree({"D1": "won", "D2": "proposal", "D3": "evaluating", "D5": "evaluating"})

    def test_two_choices_of_a_list_come_apart_again(self):
        def field(s):
            s["objects"]["deal"]["fields"]["kinds"] = {"type": "choice", "many": True, "options": ["web", "social", "print"]}
        self.edit_schema(field)
        self.ok("set", "D2", "kinds=web", "kinds=social")
        self.ok("set", "D3", "kinds=social", "kinds=print")

        def one(s):
            s["objects"]["deal"]["fields"]["kinds"]["options"] = [{"name": "digital", "was": ["web", "social"]}, "print"]
        self.edit_schema(one)
        self.ok("schema", "revert")
        self.assertEqual([json.loads(r["kinds"]) for r in self.rows("SELECT kinds FROM deal WHERE name<>'D1' ORDER BY name")], [["web", "social"], ["social", "print"]])

    def test_it_says_which_copies_to_bring_up_to_date(self):
        p = os.path.join(self.d, "crm.py")
        self.assertNotIn("every copy", self.edit_schema(self.rename("proposal", "quoted")))
        t.save(p, t.read(p).replace('VERSION = "%s"' % t.crm.VERSION, 'VERSION = "0.12.2"'))
        t.save(os.path.join(self.d, ".cloud.json"), {"slug": "abc"})
        out = self.edit_schema(self.rename("quoted", "priced"))
        self.assertIn("run upgrade, the script in this folder is 0.12.2, and publish the live page", out)
        self.assertNotIn("every copy", self.edit_schema(lambda s: s["objects"]["deal"].update(means="x")))

    def test_a_swap_and_a_double_claim_are_refused(self):
        def swap(s):
            for x in s["objects"]["deal"]["fields"]["stage"]["options"]:
                new = {"proposal": "evaluating", "evaluating": "proposal"}.get(x["name"])
                if new:
                    x.update(was=[x["name"]], name=new)
        self.assertIn("can't be swapped", self.edit_schema(swap, code=2))

        def both(s):
            for x in s["objects"]["deal"]["fields"]["stage"]["options"][:2]:
                x["was"] = ["old"]
        self.assertIn("two options claim to have been 'old'", self.edit_schema(both, code=2))

    def test_check_flags_a_stage_that_is_gone(self):
        self.edit_schema(self.rename("proposal", "quoted", was=False), "--confirm")
        self.assertIn("DOESN'T FIT", self.ok("check"))
        self.assertIn("'proposal' is not an option", self.ok("check"))

    def test_the_page_understands_the_old_name(self):
        if not shutil.which("node"):
            self.skipTest("Node not installed")
        self.edit_schema(self.rename("proposal", "quoted"))
        c = t.crm.Crm(self.d)
        got = test_app.node(c.schema, c.events(), [[{"do": "set", "ref": "D1", "set": {"stage": "Proposal"}}]])
        self.assertNotIn("stop", got["made"][0])
        self.assertEqual([e["set"]["stage"] for e in got["events"] if e["op"] == "put" and "stage" in e["set"]][-1], "quoted")

    def test_a_rule_that_says_not_the_old_name(self):
        self.edit_schema(lambda s: s.update(rules=[{"name": "big", "when": {"object": "deal", "changed": "amount"}, "if": {"stage": "!=proposal"}, "then": [{"task": "Look"}]}]))
        self.assertIn("the 'big' rule still says 'proposal'", self.edit_schema(self.rename("proposal", "quoted")))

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

    def test_an_apostrophe_is_part_of_a_name(self):
        for text, hit in (("O\u2019Neil's roof", True), ("Spoke to O'Neil", True), ("O dear", False), ("the oneil", False)):
            self.assertEqual(t.crm.first_name_in({"o'neil"}, None, text), hit, text)
        for text in ("Ben's roof", "Ben'll call", "Ben\u2019s"):
            self.assertTrue(t.crm.first_name_in({"ben"}, None, text), text)

    def test_tick_does_not_write_an_erased_task_again(self):
        self.edit_schema(lambda s: s.update(rules=[{"name": "due", "when": {"object": "deal", "date": "close_date", "days_before": 60}, "then": [{"task": "Ring Ben about {title}"}]}]))
        self.ok("set", "Quay ads", "close_date=" + str(date.today() + timedelta(9)))
        self.ok("tick")
        self.ok("purge", self.rows("SELECT id FROM tasks WHERE title LIKE 'Ring Ben%'")[0]["id"], "--confirm")
        self.assertIn("0 rule(s) fired", self.ok("tick"))
        self.assertNotIn("Ring Ben about Quay", "".join(t.read(os.path.join(self.d, "log", f)) for f in os.listdir(os.path.join(self.d, "log"))))

    def test_a_business_has_no_first_name(self):
        self.assertNotIn("first name", self.look("Quay Dental"))

    def test_first_names(self):
        for v, want in (("Ortega, Marisol", {"marisol"}), ("Dr. Ben Oduya", {"ben"}), ("Priya Nair & Tom Wells", {"priya", "tom"}), ("Ren\u00e9e Roy", {"renee"}), ("Sam Lee, Jr", {"sam"}), ("O'Neil Shea", {"o'neil"}), ("D\u2019Arcy Lee", {"d'arcy"}), ("J Li", set()), ("", set())):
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
