"""What a stress test of 0.11.2 broke: values saved and then unreadable, erasing that left something behind, designs that
hid data without a word, copies that were joined. Where the page has the same logic it is asked too."""
import glob, json, os, re, shutil, subprocess, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import date, timedelta
from unittest import mock
import test_app
from test_crm import Base, crm, load, read, save


def ev(tx, n, op, t="2026-01-01T10:00:00.000000Z", w="me", **k):
    return dict({"t": t, "w": w, "tx": tx, "n": n, "op": op}, **k)


class Mine(Base):
    def lines(self):
        return [json.loads(x) for f in sorted(glob.glob(self.d + "/log/*.jsonl")) for x in read(f).splitlines()]

    def text(self):
        return "".join(read(f) for f in glob.glob(self.d + "/log/*.jsonl"))

    def add_log(self, *evs, who="other"):
        with open(self.d + "/log/%s.jsonl" % who, "a", encoding="utf-8") as f:
            f.writelines((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)) + "\n" for e in evs)

    def refused(self, *ops, code=2):
        was = self.text()
        e = self.no(code, "batch", stdin=json.dumps(list(ops)))
        self.assertEqual(self.text(), was)
        return e

    def crm(self):
        return crm.Crm(self.d)

    def id(self, title):
        return next(i for i, r in self.crm().recs.items() if r["f"].get("name") == title)

    def page(self, *ops):
        """The page's changes, written into the log."""
        c = self.crm()
        got = test_app.node(c.schema, c.events(), list(ops))
        with open(self.d + "/log/me.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in got["events"])
        self.same()
        return got["made"]

    def same(self):
        if not shutil.which("node"):
            return
        c, want = test_app.py(self.d)
        got = test_app.node(c.schema, c.events())
        for k in ("recs", "acts", "tasks", "since"):
            self.assertEqual(got[k], want[k], k)


needs_node = unittest.skipUnless(shutil.which("node"), "Node not installed")


class Saved(Mine):
    def setUp(self):
        super().setUp()
        self.ok("add", "company", "name=Acme")

    def test_nothing_is_saved_that_cannot_be_read_back(self):
        add = {"do": "add", "object": "company", "set": {"name": "B"}}
        self.assertIn('"source" must be text', self.refused(dict(add, source=123)))
        self.assertIn('"source" must be text', self.refused(dict(add, source=["a"])))
        self.assertIn("200 characters", self.no(2, "add", "company", "name=B", "--ext", "hubspot:" + "9" * 200))
        self.assertIn("0001-01-01", self.no(2, "add", "company", "name=B", "--at", "0001-01-01"))
        self.assertIn("too far away", self.no(2, "add", "company", "name=B", "--at", "9999-12-31 23:59"))
        self.assertIn("too large", self.refused({"do": "set", "ref": "Acme", "set": {"size": 1e16}}))
        self.assertIn("must be an object", self.refused({"do": "set", "ref": "Acme", "set": ["size", 5]}))
        self.assertIn("must be an object", self.refused(dict(add, set=["B"])))
        self.assertEqual(self.crm().bad, [])
        with self.assertRaisesRegex(crm.CrmError, "read back"):  # whatever gets past the checks
            self.crm().emit("put", id="x" * 300, o="company", set={"name": "B"})
        with self.assertRaisesRegex(crm.CrmError, "can't hold"):
            self.crm().emit("put", id=self.id("Acme"), set={"size": "big"})

    @needs_node
    def test_the_page_refuses_the_same(self):
        made = self.page([{"do": "set", "ref": "Acme", "set": {"size": 1e16}}], [{"do": "add", "object": "company", "set": ["B"]}], [{"do": "log", "kind": "note", "text": "x", "on": ["Acme"], "at": "0001-01-01"}],
                         [{"do": "log", "kind": "note", "text": "x", "on": ["Acme"], "at": "9999-12-31 23:59"}], [{"do": "log", "kind": "note", "text": "x", "on": ["Acme"], "at": "2026-03-04 14:30 PST"}])
        self.assertEqual([("stop" in m) for m in made], [True] * 5, made)

    def test_people_need_an_id_that_can_name_a_file(self):
        for x in (".jo", "../x", "jo/li", "jo."):
            self.assertIn("names that person's log file", self.edit_schema(lambda s: s.update(people=[{"id": x, "name": "Jo"}]), code=2))
        self.edit_schema(lambda s: s.update(people=[{"id": "jo.li@x-y", "name": "Jo"}]))
        s = load(self.d + "/crm.json")
        s["people"] = [{"id": "../jo", "name": "Jo"}]
        save(self.d + "/crm.json", s)  # one that is already in use
        self.ok("add", "company", "name=B")
        self.assertEqual(sorted(os.listdir(self.d + "/log")), ["jo.jsonl", "me.jsonl"])
        self.assertIn("applied", self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(yards={"type": "number"})))

    def test_blanks_in_a_list(self):
        def tags(s):
            s["objects"]["company"]["fields"]["tags"] = {"type": "text", "many": True}
        self.edit_schema(tags)
        self.batch({"do": "set", "ref": "Acme", "set": {"tags": ["vip", "", None, "  "]}})
        self.assertEqual(self.crm().recs[self.id("Acme")]["f"]["tags"], ["vip"])
        self.batch({"do": "set", "ref": "Acme", "set": {"tags": ["a"], "tags+": ["vip", "b"]}})
        self.assertEqual(self.crm().recs[self.id("Acme")]["f"]["tags"], ["a", "vip", "b"])
        self.add_log(ev("tx_old", 0, "put", t="2099-01-01T00:00:00.000000Z", id=self.id("Acme"), set={"tags": ["x", "", None]}))  # as 0.11.2 wrote it
        self.assertEqual(self.crm().recs[self.id("Acme")]["f"]["tags"], ["x"])
        self.same()
        if shutil.which("node"):
            self.page([{"do": "set", "ref": "Acme", "set": {"tags": ["vip", "", None, " "]}}])
            self.assertEqual(self.crm().recs[self.id("Acme")]["f"]["tags"], ["vip"])

    def test_unique_by_plus_and_however_a_phone_is_written(self):
        def alter(s):
            s["objects"]["contact"]["fields"].update(phone={"type": "phone", "many": True, "unique": True}, nick={"type": "text", "many": True, "unique": True})
        self.edit_schema(alter)
        self.batch({"do": "add", "object": "contact", "set": {"name": "Jo", "phone": "(212) 555-0100", "nick": "jj"}}, {"do": "add", "object": "contact", "set": {"name": "Al"}})
        for ph in ("(212) 555-0100", "+1 212 555 0100", "1-212-555-0100"):
            self.assertIn("already has that phone", self.refused({"do": "set", "ref": "Al", "set": {"phone+": ph}}, code=3))
            self.assertIn("already has that phone", self.refused({"do": "set", "ref": "Al", "set": {"phone": ph}}, code=3))
            self.assertIn("same phone", self.refused({"do": "add", "object": "contact", "set": {"name": "Bo", "phone+": ph}}, code=3))
            self.assertIn("'Jo'", self.ok("get", ph))
        self.assertIn("already has that nick", self.refused({"do": "set", "ref": "Al", "set": {"nick+": " JJ "}}, code=3))
        if shutil.which("node"):
            self.assertIn("already has the phone", self.page([{"do": "set", "ref": "Al", "set": {"phone+": "+1 212 555 0100"}}])[0]["stop"])

    def test_dollars_in_a_euro_crm(self):
        self.ok("add", "deal", "name=D", "company=Acme")
        self.ok("set", "D", "amount=$500")
        self.edit_schema(lambda s: s.update(currency="CAD"))
        self.ok("set", "D", "amount=$600")
        self.edit_schema(lambda s: s.update(currency="EUR"))
        self.assertIn("in dollars but this CRM keeps EUR", self.no(2, "set", "D", "amount=$500"))
        self.ok("set", "D", "amount=€700")
        if shutil.which("node"):
            self.assertIn("in dollars", self.page([{"do": "set", "ref": "D", "set": {"amount": "$500"}}])[0]["stop"])

    def test_names(self):
        n = crm.norm_title
        self.assertEqual(len({n(x) for x in ("C", "C++", "C#")}), 3)
        self.assertEqual(n("Acme, Inc."), n("ACME!"))
        self.assertEqual((n("Smith + Jones"), n("René Gómez"), n("❤️")), ("smith jones", "rene gomez", n("❤")))
        self.assertNotEqual(n("सुनीला"), n("सुनील"))
        self.assertNotEqual(n("🚀"), n("!!"))
        self.batch(*[{"do": "add", "object": "contact", "set": {"name": x}} for x in ("C", "सुनील", "🚀")])
        for x in ("C++", "सुनीला", "!!"):
            self.no(2, "get", x)
            self.ok("add", "contact", "name=" + x)
        if shutil.which("node"):
            self.assertIn("is already here", self.page([{"do": "add", "object": "contact", "set": {"name": "c++"}}], [{"do": "add", "object": "contact", "set": {"name": "C+"}}])[0]["stop"])
            self.assertEqual(len([r for r in self.crm().recs.values() if r["f"]["name"] == "C+"]), 1)


class Erased(Mine):
    def seed(self):
        self.batch({"do": "add", "object": "company", "as": "o", "set": {"name": "OldCo"}}, {"do": "add", "object": "company", "as": "n", "set": {"name": "NewCo"}},
                   {"do": "add", "object": "deal", "set": {"name": "Roof", "company": "$o"}}, {"do": "add", "object": "contact", "set": {"name": "Mr. Pike", "email": "pike@x.example", "phone": "212-555-0100"}})

    def test_the_old_link_does_not_come_back(self):
        self.seed()
        self.ok("set", "Roof", "company=NewCo")
        self.ok("purge", "NewCo", "--confirm")
        self.assertEqual(self.rows("SELECT company FROM deal"), [{"company": None}])
        self.same()

    def test_everything_about_them_goes(self):
        self.seed()
        self.ok("log", "note", "SECRET undone", "--on", "Mr. Pike")
        self.ok("undo")
        self.ok("task", "SECRET task", "--on", "Mr. Pike")
        self.ok("undo")
        self.ok("log", "note", "SECRET later", "--on", "Mr. Pike")
        self.ok("delete", "Mr. Pike")
        i = self.id("Mr. Pike")
        p = self.d + "/log/me.jsonl"
        was = read(p).splitlines()
        real = self.tmp + "/elsewhere.jsonl"
        with open(real, "wb") as f:
            f.write(b"\xef\xbb\xbf" + ("\n".join(was) + "\n").encode("utf-8") + b"caf\xe9\n5\n" + ('{"cut": "%s' % i).encode() + b"\n")
        os.chmod(real, 0o600)
        mode = os.stat(real).st_mode  # Windows knows only read-only or not
        os.remove(p)
        try:
            os.symlink(real, p)
        except OSError:
            self.skipTest("no links here")
        self.ok("purge", i, "--confirm")
        self.assertTrue(os.path.islink(p))
        with open(real, "rb") as f:
            b = f.read()
        self.assertNotIn(b"SECRET", b)
        self.assertNotIn(b"Pike", b)
        self.assertIn(b"caf\xe9\n5\n", b)
        self.assertEqual(os.stat(real).st_mode, mode)
        self.assertEqual(len(re.findall(i.encode(), b)), 1)  # in the note that it was erased

    def test_a_record_whose_add_was_undone(self):
        self.seed()
        self.ok("add", "contact", "name=Gone Girl")
        i = self.id("Gone Girl")
        self.ok("undo")
        self.assertIn("Gone Girl", self.no(3, "purge", i) + self.run_("purge", i).stdout)
        self.ok("purge", "Gone Girl", "--confirm")
        self.assertNotIn("Gone Girl", self.text())

    def test_who_else_carries_the_name(self):
        self.seed()
        self.batch({"do": "add", "object": "deal", "set": {"name": "Anonymous (Mr Pike)"}}, {"do": "add", "object": "company", "set": {"name": "X", "phone": "+1 (212) 555-0100"} if "phone" in self.crm().objects["company"]["fields"] else {"name": "X pike@x.example"}},
                   {"do": "add", "object": "company", "set": {"name": "Pikesville"}}, {"do": "log", "kind": "note", "text": "ask mr pike", "on": ["OldCo"]})
        out = self.run_("purge", "Mr. Pike").stdout
        self.assertIn("Anonymous (Mr Pike)", out)
        self.assertIn("'X", out)
        self.assertNotIn("Pikesville", out)
        self.assertIn("still mention it by name", out)

    def test_an_object_the_design_dropped(self):
        self.seed()
        i = self.id("Mr. Pike")

        def drop(s):
            del s["objects"]["contact"]
            for o in s["objects"].values():
                for f in [f for f, d in o["fields"].items() if d.get("to") == "contact"]:
                    del o["fields"][f]
        self.edit_schema(drop, "--confirm")
        self.assertIn("no longer has that object", self.no(2, "set", i, "name=X"))
        self.ok("purge", i, "--confirm")
        self.assertNotIn("Pike", self.text())

    def test_another_programs_calls_file(self):
        self.seed()
        for x in ({"calls": [1]}, [5], "[" * 50000):
            save(self.d + "/calls.json", x)
            was = read(self.d + "/calls.json")
            call = {"id": "1", "at": "2099-01-01T10:00:00Z", "title": "T", "with": ["OldCo"]}
            self.assertIn("left alone", self.no(2, "calls", "-", stdin=json.dumps(call)))
            self.assertIn("something else", self.ok("calls"))
            self.assertEqual(read(self.d + "/calls.json"), was)
        self.assertIn("left alone", self.ok("purge", "Mr. Pike", "--confirm"))
        self.assertEqual(read(self.d + "/calls.json"), was)
        os.remove(self.d + "/calls.json")
        self.assertIn("must be an object", self.no(2, "calls", "-", stdin="[5]"))
        self.ok("calls", "-", stdin=json.dumps(call))
        self.ok("purge", "OldCo", "--confirm")
        self.assertEqual(load(self.d + "/calls.json"), [])


class Design(Mine):
    def setUp(self):
        super().setUp()

        def alter(s):
            s["objects"]["company"]["fields"].update(rev={"type": "text"}, ok={"type": "bool"}, seen={"type": "datetime"}, kind={"type": "choice", "options": ["Red", "Blue"]})
        self.edit_schema(alter)
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme", "rev": "1,200", "ok": True, "seen": "2026-03-08T02:30:00Z", "kind": "Red"}},
                   {"do": "add", "object": "deal", "at": "2026-01-05", "set": {"name": "D", "company": "Acme"}})

    def field(self, *k):
        r = self.crm().recs[self.id("Acme")]["f"]
        return tuple(r.get(x) for x in k)

    def test_values_are_written_again_so_they_fit(self):
        was = self.field("rev", "ok", "seen", "kind")

        def alter(s):
            f = s["objects"]["company"]["fields"]
            f.update(rev={"type": "number"}, ok={"type": "text"}, seen={"type": "date"}, kind={"type": "choice", "options": ["red", "Blue"]})
            st = next(d for d in s["objects"]["deal"]["fields"].values() if d["type"] == "stage")["options"][0]
            st["name"] = st["name"].upper()
        before = self.crm().stage_since()
        out = self.edit_schema(alter)
        self.assertIn('writes 1 value(s) again so they fit, e.g. "1,200" as 1200', out)
        self.assertEqual(self.field("rev", "ok", "seen", "kind"), (1200, "yes", "2026-03-07", "red"))  # half past nine in the evening in New York
        self.assertEqual((self.crm().unfit, self.crm().stage_since()), ({}, before))
        self.assertEqual(self.rows("SELECT stage_kind FROM deal"), [{"stage_kind": "open"}])
        self.same()
        self.assertNotIn("undid tx", self.ok("recent", "--limit", "1"))
        self.ok("schema", "revert")
        self.assertEqual(self.field("rev", "ok", "seen", "kind"), was)
        self.same()

    def test_undo_leaves_the_rewritten_values(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(rev={"type": "number"}))
        self.assertIn("add 'Acme'", self.ok("undo"))

    def test_what_does_not_fit_needs_a_yes(self):
        self.ok("set", "Acme", "rev=lots")
        self.assertIn("affect existing data", self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(rev={"type": "number"}), code=3))
        self.assertEqual(self.field("rev"), ("lots",))

    def test_several_values_on_a_deleted_record_count_too(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(tags={"type": "text", "many": True}))
        self.batch({"do": "set", "ref": "Acme", "set": {"tags": ["a", "b"]}}, {"do": "delete", "ref": "Acme"})
        self.assertIn("affect existing", self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(tags={"type": "text"}), code=3))

    def test_wording_alone_writes_nothing(self):
        self.ok("add", "contact", "name=Jo", "phone=212-555-0100")
        was = self.crm().recs[self.id("Jo")]["f"]

        def alter(s):
            s["phone_prefix"] = "+1"
            s["objects"]["contact"]["fields"]["phone"]["means"] = "cell"
        self.assertNotIn("again", self.edit_schema(alter))
        self.assertEqual(self.crm().recs[self.id("Jo")]["f"], was)

    def test_additive_means_additions(self):
        def no(fn):
            self.assertIn("more than add", self.edit_schema(fn, "--additive", code=3))
        no(lambda s: s.update(rules=s.get("rules", []) + [{"name": "r", "when": {"object": "deal", "created": True}, "then": [{"task": "x"}]}]))
        no(lambda s: s["objects"]["company"].update(allow_same_name=True))
        no(lambda s: s["objects"]["company"]["fields"]["rev"].update(required=True))
        no(lambda s: s["objects"]["company"]["fields"]["kind"]["options"].insert(0, "Green"))
        self.edit_schema(lambda s: (s["objects"]["company"]["fields"]["kind"]["options"].append("Green"), s["objects"]["company"]["fields"]["rev"].update(means="income"),
                                    s["objects"].update(gift={"title": "name", "fields": {"name": {"type": "text"}}})), "--additive")

    def test_a_value_or_deadline_that_is_a_list(self):
        def alter(s):
            o = s["objects"]["deal"]
            o["fields"].update(sums={"type": "money", "many": True}, dates={"type": "date", "many": True, "deadline": True})
            o["value"] = "sums"
        e = self.edit_schema(alter, code=2)
        self.assertIn('"value" must name a field that holds one value', e)
        self.assertIn("a deadline holds one value", e)
        s = load(self.d + "/crm.json")
        alter(s)
        save(self.d + "/crm.json", s)  # one that is already in use
        self.batch({"do": "set", "ref": "D", "set": {"sums": [5, 6], "dates": ["today"]}})
        for x in ("brief", "pipeline"):
            self.ok(x)
        self.same()

    def test_files_stay_private_and_links_stay_links(self):
        p, real = self.d + "/crm.json", self.tmp + "/real.json"
        os.chmod(p, 0o600)
        mode = os.stat(p).st_mode
        os.rename(p, real)
        try:
            os.symlink(real, p)
        except OSError:
            self.skipTest("no links here")
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(z={"type": "text"}))
        self.assertTrue(os.path.islink(p))
        self.assertEqual(os.stat(real).st_mode, mode)
        self.assertIn("z", load(real)["objects"]["company"]["fields"])

    def test_nested_beyond_reading(self):
        self.assertNotIn("Traceback", self.no(2, "batch", stdin="[" * 100000))
        save(self.d + "/crm.json", "[" * 100000)
        self.assertIn("not valid JSON", self.no(2, "brief"))


class Joined(Mine):
    def test_a_branch_merged_into_its_parent(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(parent={"type": "link", "to": "company"}, kin={"type": "link", "to": "company", "many": True}))
        self.batch({"do": "add", "object": "company", "as": "a", "set": {"name": "A"}}, {"do": "add", "object": "company", "as": "b", "set": {"name": "B", "parent": "$a", "kin": ["$a"]}}, {"do": "add", "object": "company", "as": "c", "set": {"name": "C"}},
                   {"do": "set", "ref": "$c", "set": {"parent": "$c"}}, {"do": "set", "ref": "$a", "set": {"kin": ["$b", "$c"]}})
        self.ok("merge", "A", "B")
        self.assertEqual(self.rows("SELECT name, parent IS NULL AS free, json_array_length(kin) n FROM company ORDER BY name"), [{"name": "A", "free": 1, "n": 1}, {"name": "C", "free": 0, "n": None}])
        self.same()
        self.ok("undo")
        self.batch({"do": "set", "ref": "A", "set": {"parent": "B"}}, {"do": "set", "ref": "B", "set": {"parent": ""}})
        self.ok("merge", "A", "B")
        self.assertEqual(self.rows("SELECT parent FROM company WHERE name='A'"), [{"parent": None}])
        self.same()

    def test_a_link_taken_off_after_a_merge_stays_off(self):
        self.batch({"do": "add", "object": "contact", "as": "a", "set": {"name": "A"}}, {"do": "add", "object": "contact", "as": "b", "set": {"name": "B"}}, {"do": "add", "object": "deal", "set": {"name": "D", "contacts": ["$b"]}})
        self.ok("merge", "A", "B")
        self.batch({"do": "set", "ref": "D", "set": {"contacts-": "A"}})
        self.assertEqual(self.rows("SELECT contacts FROM deal"), [{"contacts": None}])
        self.same()

    def test_month_ends(self):
        self.ok("add", "company", "name=A")
        with mock.patch.object(crm.Crm, "today", lambda self: date(2026, 1, 20)):
            c = self.crm()
            t = c.run([{"do": "task", "title": "Rent", "due": "2026-01-31", "every": "1m"}])[0][0]
            due = []
            for _ in range(4):
                c.run([{"do": "done", "ref": t}])
                t = c.one_task("Rent")
                due.append(c.tasks[t]["due"])
            self.assertEqual(due, ["2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"])
            c.run([{"do": "edit_task", "ref": t, "due": "2026-06-15"}, {"do": "done", "ref": t}])
            self.assertEqual(c.tasks[c.one_task("Rent")]["due"], "2026-07-15")
            c.commit()
        self.assertEqual(self.crm().tasks[c.one_task("Rent")], c.tasks[c.one_task("Rent")])
        self.same()

    @needs_node
    def test_month_ends_on_the_page(self):
        y = date.today().year + 2
        self.page([{"do": "task", "title": "Rent", "due": "%d-01-31" % y, "every": "1m"}], *[[{"do": "done", "ref": "Rent"}]] * 2)
        self.assertEqual([r["due"][4:] for r in self.rows("SELECT due FROM tasks ORDER BY due")], ["-01-31", "-02-29" if y % 4 == 0 else "-02-28", "-03-31"])

    def test_two_copies_that_ran_the_same_rule(self):
        self.edit_schema(lambda s: s.update(rules=[{"name": "quiet", "when": {"object": "company", "quiet_days": 3}, "then": [{"task": "Call {title}"}, {"task": "Mail {title}"}]}]))
        self.ok("add", "company", "name=A", "--at", "2026-01-01")
        one = read(self.d + "/log/me.jsonl")
        self.ok("tick")
        two = read(self.d + "/log/me.jsonl")
        self.ok("done", "Call A")
        a = read(self.d + "/log/me.jsonl")
        save(self.d + "/log/me.jsonl", one)
        self.ok("tick")
        b = read(self.d + "/log/me.jsonl")
        self.assertNotEqual(two, b)
        save(self.d + "/log/me.jsonl", a + b[len(one):])
        self.assertEqual(self.rows("SELECT title, done_at IS NULL AS open FROM tasks ORDER BY 1"), [{"title": "Call A", "open": 0}, {"title": "Mail A", "open": 1}])
        self.same()

    def test_done_reopened_and_done_again(self):
        self.ok("task", "Report", "--due", "today", "--every", "1w")
        t = self.rows("SELECT id FROM tasks")[0]["id"]
        self.ok("done", t)
        self.assertIn("took back the next one", self.ok("reopen", t))
        self.assertEqual(self.rows("SELECT id FROM tasks"), [{"id": t}])
        self.ok("done", t)
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), [{"n": 2}])
        log = read(self.d + "/log/me.jsonl")
        self.add_log(ev("tx_b", 0, "task", t="2099-01-01T00:00:00.000000Z", w="other", id=t, set={"done": "2026-01-01"}),
                     *[dict(json.loads(x), t="2099-01-01T00:00:00.000000Z", tx="tx_b", w="other") for x in log.splitlines() if '"once"' in x][-1:])  # finished by someone else too
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), [{"n": 2}])
        self.same()

    @needs_node
    def test_done_again_on_the_page(self):
        for do in ("done", "reopen", "done"):
            self.page([{"do": "task", "title": "Report", "due": "today", "every": "1w"}] if not self.crm().tasks else [])
            t = min(self.crm().tasks.values(), key=lambda t: t["due"])["id"]
            self.page([{"do": do, "ref": t}])
            self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), [{"n": 1 if do == "reopen" else 2}])
        self.ok("done", self.rows("SELECT id FROM tasks WHERE done_at IS NULL")[0]["id"])
        self.same()

    def test_reopening_an_old_one_leaves_the_series(self):
        with mock.patch.object(crm.Crm, "today", lambda self: date(2026, 1, 20)):
            c = self.crm()
            a = c.run([{"do": "task", "title": "Rent", "due": "2026-01-31", "every": "1m"}])[0][0]
            c.run([{"do": "done", "ref": a}])
            c.run([{"do": "done", "ref": c.one_task("Rent")}])
            c.commit()
            c = self.crm()
            last = c.one_task("Rent")
            c.run([{"do": "reopen", "ref": a}])
            self.assertFalse(c.tasks[last]["deleted"])

    def test_a_task_whose_adding_was_undone(self):
        self.ok("task", "Ghost")
        tx = self.crm().log[-1]["tx"]
        self.ok("edit_task", "Ghost", "--title", "Ghost two")
        self.ok("undo", tx)
        self.assertEqual(self.rows("SELECT title FROM tasks"), [])
        self.same()
        self.ok("undo", self.crm().log[-1]["tx"])
        self.assertEqual(self.rows("SELECT title FROM tasks"), [{"title": "Ghost two"}])


class ReadTwice(Mine):
    def setUp(self):
        super().setUp()
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme"}}, {"do": "add", "object": "contact", "set": {"name": "Jo", "email": "jo@acme.example"}}, {"do": "add", "object": "deal", "set": {"name": "Pilot", "company": "Acme"}})
        self.call = [{"do": "log", "kind": "call", "text": "Wants a quote", "on": ["Jo"], "source": "rec:1"}, {"do": "set", "ref": "Pilot", "set": {"amount": 100}, "source": "rec:1"}, {"do": "task", "title": "Send quote", "on": ["Pilot"], "source": "rec:1"}]

    def test_the_same_call_on_another_record(self):
        self.ok("log", "call", "hi", "--on", "Jo", "--source", "gmail:1", "--at", "2026-02-03")
        self.assertIn("now also on 'Pilot'", self.ok("log", "call", "hi", "--on", "Jo", "--on", "Pilot", "--source", "gmail:1"))
        self.assertEqual(self.rows("SELECT a.at, count(*) n FROM activities a JOIN activity_on o ON o.activity_id=a.id GROUP BY a.id"), [{"at": "2026-02-03", "n": 2}])
        self.assertIn("nothing to change", self.ok("log", "call", "hi", "--on", "Pilot", "--source", "gmail:1"))
        self.same()

    def test_a_call_read_again(self):
        self.batch(*self.call)
        self.ok("set", "Pilot", "amount=250")
        for call in (self.call, self.call[1:] + self.call[:1], [{"do": "add", "object": "contact", "as": "j", "on_match": "skip", "set": {"name": "Jo", "email": "jo@acme.example"}}, dict(self.call[0], on=["$j"])] + self.call[1:]):
            out = self.batch(*call)
            self.assertIn("skipped set", out)
            self.assertIn('skipped task "Send quote": rec:1 was filed before', out)
            self.assertIn("nothing to change", out)
        self.assertEqual((self.rows("SELECT amount FROM deal"), self.rows("SELECT count(*) n FROM tasks")), ([{"amount": 250}], [{"n": 1}]))
        self.batch(self.call[0], dict(self.call[1], force=True))
        self.assertEqual(self.rows("SELECT amount FROM deal"), [{"amount": 100}])

    def test_a_call_filed_and_undone(self):
        self.batch(*self.call)
        self.ok("undo")
        out = self.batch(*self.call)
        self.assertIn("and undone", out)
        self.assertEqual(self.rows("SELECT count(*) n FROM activities"), [{"n": 0}])
        self.ok("log", "call", "said by hand", "--on", "Jo", "--source", "rec:1")  # one that is asked for by itself
        self.assertEqual(self.rows("SELECT count(*) n FROM activities"), [{"n": 1}])

    def test_the_same_call_about_someone_else(self):
        self.batch(*self.call)
        self.batch({"do": "log", "kind": "call", "text": "x", "on": ["Acme"], "source": "rec:1"}, {"do": "task", "title": "Send papers", "on": ["Acme"], "source": "rec:1"})
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), [{"n": 2}])

    def test_a_task_from_one_place_is_added_once(self):
        for want in ("task added", "already added", "already added"):
            self.assertIn(want, self.ok("task", "Send quote", "--source", "rec:9", "--on", "Pilot"))
        self.ok("task", "Other", "--source", "rec:9")
        self.ok("task", "Send quote", "--source", "rec:9", "--on", "Acme")
        self.ok("delete", self.rows("SELECT id FROM tasks WHERE title='Send quote'")[0]["id"])
        self.assertIn("then deleted", self.ok("task", "send quote", "--source", "rec:9", "--on", "Pilot"))
        for _ in range(2):
            self.ok("task", "Free", "--source", "call with Jo")
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks"), [{"n": 4}])

    def test_undo_is_the_last_change_of_the_person(self):
        self.ok("set", "Pilot", "amount=5", "--source", "gmail:7")
        self.ok("synced", "hubspot")
        self.add_log(ev("tx_p", 0, "put", t="2027-01-01T00:00:00.000000Z", w="page", id=self.id("Acme"), set={"size": 3}, src="page"))
        c = self.crm()
        self.assertEqual(c.catch_up(), 1)
        c.commit()
        self.assertIn("rules caught up", self.ok("recent", "--limit", "1"))
        self.assertIn("amount=5", self.ok("undo"))
        self.assertIn("[gmail:7]", self.ok("recent"))
        self.assertEqual(list(self.crm().syncs), ["hubspot"])


class Small(Mine):
    def setUp(self):
        super().setUp()
        self.batch({"do": "add", "object": "company", "set": {"name": "Acme", "domain": "acme.example"}}, {"do": "add", "object": "contact", "set": {"name": "Jo", "email": "jo@acme.example", "company": "Acme"}})

    def test_external_ids(self):
        self.batch({"do": "add", "object": "contact", "set": {"name": "A"}, "ext": {"hub": None, "crm": "7"}})
        self.assertEqual(self.crm().recs[self.id("A")]["ext"], ["crm:7"])
        self.ok("delete", "A")
        self.ok("add", "contact", "name=B", "--ext", "crm:7")
        self.assertIn("same crm id", self.no(3, "restore", "A"))
        self.ok("delete", "B")
        self.ok("restore", "A")

    def test_restore_and_reopen_by_name(self):
        self.ok("delete", "Jo")
        self.assertIn("restored", self.ok("restore", "jo"))
        self.ok("task", "Call back")
        self.ok("done", "Call back")
        self.assertIn("reopened", self.ok("reopen", "call back"))
        self.assertIn("no finished task", self.no(2, "reopen", "call back"))
        if shutil.which("node"):
            self.page([{"do": "done", "ref": "Call back"}], [{"do": "reopen", "ref": "Call back"}])
            self.assertEqual(self.rows("SELECT done_at FROM tasks"), [{"done_at": None}])
        for x in "12":
            self.ok("add", "contact", "name=Twin", "email=%s@t.example" % x)
            self.ok("delete", "%s@t.example" % x)
        self.assertIn("matches 2 deleted", self.no(3, "restore", "Twin"))

    def test_times(self):
        c = self.crm()
        for v, want in (("2026-03-04 3pm", "2026-03-04T20:00:00.000000Z"), ("Mar 4 2026 3 p.m.", "2026-03-04T20:00:00.000000Z"), ("2026-03-04 15:30:20", "2026-03-04T20:30:20.000000Z"), ("2026-03-04 14:30 UTC", "2026-03-04T14:30:00.000000Z"),
                        ("3/4/2026 12am", "2026-03-04T05:00:00.000000Z" if c.schema.get("date_order") == "mdy" else None), ("2026-03-04 14:30 PST", None), ("Mar 4 2026 14:30 PST", None), ("2026-03-04", "2026-03-04"), ("Mar 4, 2026", "2026-03-04")):
            try:
                got = c.parse_when(v)
            except ValueError:
                got = None
            self.assertEqual(got, want, v)
            if shutil.which("node"):
                r = subprocess.run(["node", "-e", "const H=require(%s),x=JSON.parse(require('fs').readFileSync(0));try{console.log(H.coerce(H.replay(x.s,[]),{type:'datetime'},x.v))}catch(e){if(!(e instanceof H.Stop))throw e;console.log('no')}" % json.dumps(test_app.CORE)],
                                   input=json.dumps({"s": c.schema, "v": v}), capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(r.stdout.strip(), want or "no", v + r.stderr)
        self.assertTrue(c.parse_when("yesterday 3pm").endswith("Z"))

    def test_team_undo_says_who(self):
        self.edit_schema(lambda s: s.update(people=[{"id": "ana", "name": "Ana"}, {"id": "bo", "name": "Bo"}]))
        self.assertIn("--as (ana, bo)", self.no(2, "undo"))

    def test_output(self):
        for i in range(3):
            self.ok("add", "company", "name=C%d" % i)
        for a in (["list", "company", "--limit", "2", "--json"], ["sql", "SELECT id FROM company", "--limit", "2", "--json"]):
            r = self.run_(*a)
            self.assertEqual(len(json.loads(r.stdout)), 2)
            self.assertIn("cut at 2 rows", r.stderr)
        self.assertIn("acme.example", self.ok("list", "company", "--cols", "name, domain"))
        self.assertEqual(self.rows("SELECT 1 AS id, 2 AS id, 9e999 AS big"), [{"id": 1, "id_2": 2, "big": None}])
        self.ok("task", "Late", "--due", "-2d")
        self.assertEqual(self.rows("SELECT due FROM tasks"), [{"due": (self.crm().today() - timedelta(2)).isoformat()}])
        self.assertIn("domain=x.example", self.ok("set", "Acme", "domain=https://www.x.example/a"))

    def test_odd_operations(self):
        self.assertIn("no company '5'", self.refused({"do": "set", "ref": "Jo", "set": {"company": 5}}))
        self.refused({"do": "set", "ref": "Jo", "set": {"company": True}})
        self.refused({"do": "set", "ref": "Jo", "set": {"company": {"a": 1}}})
        self.batch({"do": "add", "object": "contact", "set": {"name": "K", "company": 5}, "create_links": True})
        self.assertEqual(self.rows("SELECT name FROM company WHERE name='5'"), [{"name": "5"}])

    def test_stamps_other_programs_write(self):
        for t in ("2099-01-01T10:00:00Z", "2099-01-01T10:00:01.5Z", "9999-12-31T22:00:00Z"):
            self.add_log(ev("tx_" + t, 0, "act", t=t, w="other", id="act_" + t[:21], kind="note", text="x", on=[self.id("Jo")]))
            self.ok("set", "Jo", "role=" + t)
            self.ok("get", "Jo")
            self.ok("brief")
            self.assertIn(t, self.crm().recs[self.id("Jo")]["f"]["role"])
            if shutil.which("node"):
                self.page([{"do": "set", "ref": "Jo", "set": {"role": "page " + t}}])
                self.assertIn("page " + t, self.crm().recs[self.id("Jo")]["f"]["role"])
        self.add_log(ev("tx_end", 0, "act", t="9999-12-31T23:59:59.999999Z", w="other", id="act_end", kind="note", text="x", on=[self.id("Jo")]))
        self.ok("set", "Jo", "role=end")  # nothing can sort after it, but nothing breaks either
        self.assertEqual(self.crm().bad, [])

    @needs_node
    def test_the_page_finds_what_the_script_finds(self):
        made = self.page([{"do": "set", "ref": "Jo@Acme.example", "set": {"role": "CEO"}}], [{"do": "set", "ref": "https://www.acme.example/about", "set": {"size": 9}}], [{"do": "add", "object": "contact", "set": {"name": "Al", "company": "www.acme.example"}}],
                         [{"do": "set", "ref": "contact:Jo", "set": {"role": "CTO"}}])
        self.assertEqual([m.get("stop") for m in made], [None] * 4)
        self.assertEqual(self.rows("SELECT role FROM contact WHERE name='Jo'"), [{"role": "CTO"}])


if __name__ == "__main__":
    unittest.main()
