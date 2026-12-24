"""Run: python3 -m unittest discover -s tests"""
import contextlib, csv, glob, importlib.util, io, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock
from datetime import date, timedelta

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin")
PY = os.path.join(ROOT, "scripts", "crm.py")
START = os.path.join(ROOT, "skills", "build", "starters")
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("crm", PY)
crm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crm)


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, x):
    with open(p, "w", encoding="utf-8") as f:
        f.write(x if isinstance(x, str) else json.dumps(x))


def read(p, enc="utf-8"):
    with open(p, encoding=enc) as f:
        return f.read()


class Base(unittest.TestCase):
    starter, people = "b2b-sales", None

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.d = os.path.join(self.tmp, "crm")
        s = load(os.path.join(START, self.starter + ".json"))
        s["timezone"] = "America/New_York"
        if self.people:
            s["people"] = self.people
        self.sf = os.path.join(self.tmp, "s.json")
        save(self.sf, s)
        self.ok("init", "--schema", self.sf)

    def tearDown(self):
        def unlock(fn, p, _):  # git makes its files read-only, and Windows won't delete those
            os.chmod(p, 0o700)
            fn(p)
        shutil.rmtree(self.tmp, onerror=unlock)

    def run_(self, *a, stdin=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("CRM_")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, PY, a[0], "--dir", self.d, *a[1:]], input=stdin, capture_output=True, text=True, env=env, encoding="utf-8")

    def ok(self, *a, **k):
        r = self.run_(*a, **k)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r.stdout

    def no(self, code, *a, **k):
        r = self.run_(*a, **k)
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        return r.stderr

    def batch(self, *ops):
        return self.ok("batch", stdin=json.dumps(list(ops)))

    def rows(self, q):
        return json.loads(self.ok("sql", q, "--json"))

    def edit_schema(self, fn, *flags, code=0):
        s = load(os.path.join(self.d, "crm.json"))
        fn(s)
        save(self.sf, s)
        return self.ok("schema", "apply", self.sf, *flags) if not code else self.no(code, "schema", "apply", self.sf, *flags)


class Records(Base):
    def seed(self):
        self.batch({"do": "add", "object": "company", "as": "c", "set": {"name": "Acme Inc.", "domain": "https://www.acme.com/about"}},
                   {"do": "add", "object": "contact", "as": "j", "set": {"name": "Jane Doe", "email": "Jane@Acme.com", "company": "$c"}},
                   {"do": "add", "object": "deal", "as": "d", "set": {"name": "Acme pilot", "company": "$c", "contacts": ["$j"], "amount": "$48k"}},
                   {"do": "log", "kind": "call", "text": "Wants a pilot", "on": ["$j", "$d"], "at": "2026-01-05", "source": "gmail:1"})

    def test_batch_and_normalizing(self):
        self.seed()
        self.assertEqual(self.rows("SELECT domain FROM company")[0]["domain"], "acme.com")
        r = self.rows("SELECT d.amount, d.stage, c.name FROM deal d JOIN company c ON c.id=d.company")[0]
        self.assertEqual((r["amount"], r["stage"], r["name"]), (48000, "qualifying", "Acme Inc."))
        self.assertIn("Jane Doe", self.ok("get", "jane@acme.com"))
        self.assertIn("Jane Doe", self.ok("find", "jane"))

    def test_batch_is_all_or_nothing(self):
        self.no(2, "batch", stdin=json.dumps([{"do": "add", "object": "company", "set": {"name": "X"}}, {"do": "set", "ref": "nope", "set": {"a": 1}}]))
        self.assertEqual(self.rows("SELECT count(*) n FROM company")[0]["n"], 0)

    def test_first_people_join_a_crm_of_one(self):
        self.assertIn("applied", self.edit_schema(lambda s: s.update(people=[{"id": "ana", "name": "Ana Li", "email": ["ana@x.com", "ana@home.com"]}, {"id": "bo", "name": "Bo"}])))
        self.ok("add", "company", "name=A", "--as", "ana@home.com")
        self.assertEqual(self.rows("SELECT created_by FROM company"), [{"created_by": "ana"}])

    def test_duplicates(self):
        self.seed()
        self.assertIn("already in the CRM", self.no(3, "add", "contact", "name=J Doe", "email=JANE@acme.com"))
        self.assertIn("possible duplicate", self.no(3, "add", "company", "name=ACME"))
        self.ok("add", "company", "name=ACME", "--force")
        self.ok("add", "contact", "name=Jane Doe", "email=jane@other.com")  # another email: another person
        self.assertIn("matches 2 records", self.no(3, "get", "Jane Doe"))
        self.assertIn("exists", self.ok("add", "contact", "name=Jane", "email=jane@acme.com", "--on-match", "skip"))

    def test_helpful_errors(self):
        self.seed()
        self.assertIn("Did you mean 'domain'", self.no(2, "add", "company", "name=Q", "domian=q.com"))
        self.assertIn("Did you mean 'proposal'", self.no(2, "set", "Acme pilot", "stage=propsal"))
        self.assertIn("no company 'Zed'", self.no(2, "add", "contact", "name=Zoe", "company=Zed"))
        self.assertIn("created company 'Zed'", self.ok("add", "contact", "name=Zoe", "company=Zed", "--create-links"))
        self.assertIn("convert it first", self.no(2, "set", "Acme pilot", "amount=€500"))
        self.assertIn("two dates", self.no(2, "set", "Acme pilot", "close_date=03/04/2027"))
        self.assertIn("unknown key 'txt'", self.no(2, "batch", stdin='[{"do":"log","kind":"note","txt":"x","on":["Acme pilot"]}]'))

    def test_stage_gate_and_followup(self):
        self.seed()
        self.assertIn("needs close_date", self.no(3, "set", "Acme pilot", "stage=proposal"))
        out = self.ok("set", "Acme pilot", "stage=proposal", "close_date=+20d")
        self.assertIn("Follow up on proposal: Acme pilot", out)
        t = self.rows("SELECT due FROM tasks")[0]
        self.assertEqual((date.fromisoformat(t["due"]) - date.fromisoformat(json.loads(self.ok("brief", "--json"))["today"])).days, 3)
        self.no(3, "set", "Acme pilot", "stage=lost")
        self.ok("done", "Follow up")
        self.assertEqual(self.rows("SELECT count(*) n FROM tasks WHERE done_at IS NULL")[0]["n"], 0)

    def test_many_add_remove(self):
        self.seed()
        self.ok("set", "jane@acme.com", "email+=j@home.com")
        self.assertIn("jane@acme.com, j@home.com", self.ok("get", "j@home.com"))
        self.ok("set", "j@home.com", "email-=jane@acme.com")
        self.no(2, "get", "jane@acme.com")

    def test_undo_redo(self):
        self.seed()
        self.ok("set", "Acme pilot", "amount=9000")
        out = self.ok("undo")
        self.assertEqual(self.rows("SELECT amount FROM deal")[0]["amount"], 48000)
        self.ok("undo", out.split("saved ")[1].split()[0])
        self.assertEqual(self.rows("SELECT amount FROM deal")[0]["amount"], 9000)

    def test_undo_create_after_later_edit_leaves_no_ghost(self):
        tx = self.ok("add", "company", "name=Temp").split("saved ")[1].strip()
        self.ok("set", "Temp", "fit=strong")
        self.ok("undo", tx)
        self.assertEqual(self.rows("SELECT * FROM records"), [])
        self.assertIn("clean", self.ok("check"))

    def test_merge_moves_everything(self):
        self.seed()
        self.ok("add", "company", "name=Acme Corp", "size=40", "--force")
        ids = [r["id"] for r in self.rows("SELECT id FROM company ORDER BY created_at")]
        self.ok("merge", ids[1], ids[0])
        r = self.rows("SELECT * FROM company")
        self.assertEqual((len(r), r[0]["domain"], r[0]["size"], r[0]["id"]), (1, "acme.com", 40, ids[1]))
        self.assertEqual(self.rows("SELECT company FROM deal")[0]["company"], ids[1])
        self.assertIn("Acme", self.ok("get", ids[0]))  # the old id still resolves
        self.ok("undo")
        self.assertEqual(len(self.rows("SELECT * FROM company")), 2)
        self.assertEqual(self.rows("SELECT company FROM deal")[0]["company"], ids[0])

    def test_delete_restore(self):
        self.seed()
        i = self.rows("SELECT id FROM company")[0]["id"]
        self.ok("delete", "acme.com")
        self.assertIsNone(self.rows("SELECT company FROM deal")[0]["company"])
        self.ok("restore", i)
        self.assertEqual(self.rows("SELECT company FROM deal")[0]["company"], i)

    def test_same_source_logged_once(self):
        self.seed()
        self.assertIn("already logged", self.ok("log", "call", "again", "--on", "jane@acme.com", "--source", "gmail:1"))

    def test_log_points_at_open_deal(self):
        self.seed()
        self.assertIn("Acme pilot", self.ok("log", "note", "hi", "--on", "jane@acme.com"))

    def test_purge(self):
        self.seed()
        self.ok("set", "jane@acme.com", "role=CTO")
        self.ok("log", "note", "only about her", "--on", "jane@acme.com")
        self.assertIn("nothing erased", self.no(3, "purge", "jane@acme.com"))
        self.ok("purge", "jane@acme.com", "--confirm")
        raw = "".join(read(f) for f in glob.glob(self.d + "/log/*"))
        for x in ("Jane", "jane@acme.com", "CTO", "only about her"):
            self.assertNotIn(x, raw)
        self.assertEqual(self.rows("SELECT count(*) n FROM activities")[0]["n"], 1)
        self.assertIn("clean", self.ok("check"))

    def test_sql_is_read_only(self):
        self.seed()
        for q in ("DELETE FROM company", "ATTACH DATABASE '%s/x.db' AS x" % self.tmp, "DROP TABLE deal", "PRAGMA user_version=3"):
            self.assertIn("only SELECT", self.no(2, "sql", q))
        self.assertFalse(os.path.exists(self.tmp + "/x.db"))
        self.no(2, "list", "company", "--where", "1=1); DELETE FROM company; --")
        self.assertIn("SQL:", self.no(2, "sql", "SELECT nope FROM company"))

    def test_exports(self):
        self.ok("add", "company", "name==HYPERLINK(\"x\")", "size=5")
        for w in ("company", "json", "sqlite"):
            self.ok("export", w, os.path.join(self.tmp, w))
        self.assertIn("'=HYPERLINK", read(os.path.join(self.tmp, "company"), "utf-8-sig"))
        c = sqlite3.connect(os.path.join(self.tmp, "sqlite"))
        self.assertEqual(c.execute("SELECT size FROM company").fetchone()[0], 5)
        c.close()

    def test_brief_and_pipeline(self):
        self.seed()
        old = (date.today() - timedelta(60)).isoformat()
        self.batch({"do": "add", "object": "deal", "at": old, "set": {"name": "Old one", "company": "acme.com", "amount": 100, "close_date": old}})
        b = json.loads(self.ok("brief", "--json"))
        self.assertEqual([x["title"] for x in b["gone_quiet"]], ["Old one"])
        self.assertEqual([x["title"] for x in b["deadlines"]], ["Old one"])
        self.assertEqual(len(b["no_next_step"]), 2)
        self.ok("set", "Old one", "stage=lost", "lost_reason=price")
        p = json.loads(self.ok("pipeline", "--json"))["deal"]
        self.assertEqual((p["open_value"], p["weighted_value"], p["win_rate"]), (48000, None, 0))  # no chance is made up
        self.assertIn(p["stages"][0]["avg_days_in_stage"], (59, 60, 61))
        self.ok("brief"), self.ok("pipeline")


class Schema(Base):
    def test_rename_keeps_data(self):
        self.ok("add", "company", "name=A", "size=12")

        def f(s):
            fs = s["objects"]["company"]["fields"]
            fs["trucks"] = dict(fs.pop("size"), was=["size"])
            s["objects"]["account"] = dict(s["objects"].pop("company"), was=["company"])
            for o in ("contact", "deal"):
                s["objects"][o]["fields"]["company"]["to"] = "account"
        self.assertIn("rename company.size to trucks (1 values follow)", self.edit_schema(f))
        self.assertEqual(self.rows("SELECT trucks FROM account")[0]["trucks"], 12)
        self.ok("set", "A", "trucks=13")
        self.assertEqual(self.rows("SELECT trucks FROM account")[0]["trucks"], 13)

    def test_risky_changes_need_confirm_and_lose_nothing(self):
        self.ok("add", "company", "name=A", "size=12")
        drop = lambda s: s["objects"]["company"]["fields"].pop("size")
        self.assertIn("not applied", self.edit_schema(drop, code=3))
        self.edit_schema(drop, "--confirm")
        self.assertIn("company.size", self.ok("check"))
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(size={"type": "number"}))
        self.assertEqual(self.rows("SELECT size FROM company")[0]["size"], 12)

    def test_option_removed(self):
        self.ok("add", "company", "name=A", "fit=poor")
        f = lambda s: s["objects"]["company"]["fields"]["fit"].update(options=["strong", "weak"])
        self.edit_schema(f, code=3)
        self.edit_schema(f, "--confirm")
        self.assertIn("'poor' is not an option", self.ok("check"))

    def test_bad_schemas_are_explained(self):
        base = load(self.sf)
        def bad(fn):
            s = json.loads(json.dumps(base))
            s["format"] = crm.FORMAT
            fn(s["objects"])
            return " ".join(crm.validate_schema(s))
        self.assertIn("reserved word", bad(lambda o: o.update(order=o["deal"])))
        self.assertIn("reserved name", bad(lambda o: o["deal"]["fields"].update(stage_since={"type": "date"})))
        self.assertIn("unknown type", bad(lambda o: o["deal"]["fields"].update(x={"type": "txt"})))
        self.assertIn('"kind"', bad(lambda o: o["deal"]["fields"]["stage"]["options"].append("x")))
        self.assertIn("unknown field", bad(lambda o: o["deal"]["fields"]["stage"]["options"][0].update(needs=["zz"])))
        self.assertIn("title", bad(lambda o: o["deal"].pop("title")))

    def test_all_starters(self):
        for f in glob.glob(START + "/*.json"):
            s = load(f)
            s["format"] = crm.FORMAT
            self.assertEqual(crm.validate_schema(s), [], f)


class ImportBasics(Base):
    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        save(p, text)
        return p

    def test_import(self):
        f = self.write("d.csv", "Deal Name,Deal Stage,Amount,Create Date,Company\n"
                       "One,closedwon,\"$1,200\",2026-01-02 10:00,Acme\nTwo,presentationscheduled,900,2026-02-01,Acme\nThree,weird,1,2026-02-01,Beta\n\n")
        self.assertIn("Nothing imported", self.ok("import", "deal", f))
        m = self.write("m.json", json.dumps({"Deal Name": "name", "Amount": "amount", "Create Date": "@at", "Company": "company",
                                             "Deal Stage": {"field": "stage", "values": {"closedwon": "won", "presentationscheduled": "proposal"}}}))
        out = self.ok("import", "deal", f, "--map", m, "--create-links", "--dry-run")
        self.assertIn("2 added", out)
        self.assertIn("line 4", out)
        self.assertEqual(self.rows("SELECT * FROM deal"), [])
        self.ok("import", "deal", f, "--map", m, "--create-links")
        r = self.rows("SELECT name, stage, amount, substr(stage_since,1,10) s FROM deal ORDER BY name")
        self.assertEqual([tuple(x.values()) for x in r], [("One", "won", 1200, "2026-01-02"), ("Two", "proposal", 900, "2026-02-01")])
        self.assertEqual(len(self.rows("SELECT * FROM company")), 1)
        self.assertEqual(self.rows("SELECT * FROM tasks"), [])  # history does not create chores
        self.assertIn("without close_date", self.ok("check"))
        self.ok("undo")
        self.assertEqual(self.rows("SELECT * FROM records"), [])

    def test_reimport_is_safe(self):
        f = self.write("c.csv", "Email;First;Last;Title\nA@x.com;Al;Ng;CEO\nb@x.com;Bo;Li;\n")
        m = self.write("m.json", json.dumps({"Email": "email", "First": "name", "Last": {"field": "name", "join": " "}, "Title": "role"}))
        self.ok("import", "contact", f, "--map", m)
        self.ok("set", "a@x.com", "role=Founder")
        out = self.ok("import", "contact", f, "--map", m)
        self.assertIn("0 added, 0 updated, 2 already there", out)
        self.assertEqual(self.rows("SELECT name, role FROM contact WHERE name LIKE 'Al%'")[0], {"name": "Al Ng", "role": "Founder"})

    def test_import_says_what_it_merged(self):
        f = self.write("Our companies.csv", "Company,Domain,Size,Fit\nPell,pell.com,5,strong\nPell West,www.pell.com/west,9,strong\nPELL,pell.com,5,\nOak,,,poor\nOak,oak.com,7,possible\n")
        m = self.write("m.json", json.dumps({"Company": "name", "Domain": "domain", "Size": "size", "Fit": "fit"}))
        for more in (["--dry-run"], []):
            out = self.ok("import", "company", f, "--map", m, *more)
            self.assertIn("5 rows: 2 added, 1 updated, 2 already there, 0 not imported", out)
            self.assertIn("3 rows went into a record that an earlier row", out)
            self.assertIn("2 of them said something different", out)
            self.assertIn("line 3 'Pell West' -> 'Pell' (line 2), same domain\n      name: 'Pell West' left out, kept 'Pell'\n      size: '9' left out, kept '5'", out)
            self.assertIn("line 4 'PELL' -> 'Pell' (line 2), same domain: nothing different", out)
        # the same name is filled in like any other match, not dropped
        self.assertEqual(self.rows("SELECT domain, size, fit FROM company WHERE name='Oak'"), [{"domain": "oak.com", "size": 7, "fit": "poor"}])
        with open(self.d + "/out/import-Our-companies-matched.csv", encoding="utf-8-sig", newline="") as h:
            r = list(csv.DictReader(h))
        self.assertEqual([(x["line"], x["field"], x["what happened"], x["in the record"], x["the other value"]) for x in r],
                         [("3", "name", "left out", "Pell", "Pell West"), ("3", "size", "left out", "5", "9"), ("4", "", "nothing different", "", ""),
                          ("6", "domain", "filled in", "oak.com", ""), ("6", "size", "filled in", "7", ""), ("6", "fit", "left out", "poor", "possible")])

    def test_import_says_what_differs_from_the_crm(self):
        self.ok("add", "contact", "name=Al", "email=a@x.com", "role=CEO")
        f = self.write("c.csv", "Name,Email,Role\nAl,a@x.com; al@y.com,CTO\n")
        m = self.write("m.json", json.dumps({"Name": "name", "Email": "email", "Role": "role"}))
        out = self.ok("import", "contact", f, "--map", m, "--dry-run")
        self.assertIn("1 rows matched a record that was already in the CRM and said something different", out)
        self.assertIn("email: 'al@y.com' also kept", out)  # there is room for a second one
        self.assertIn("role: 'CTO' left out, kept 'CEO'", out)
        self.assertIn("role: now 'CTO', was 'CEO'", self.ok("import", "contact", f, "--map", m, "--on-match", "update"))
        self.assertNotIn("matched a record", self.ok("import", "contact", f, "--map", m))  # nothing differs any more

    def test_import_keeps_what_a_merged_row_could_not_say(self):
        f = self.write("c.csv", "Company,Domain,Size\nPell,pell.com,5\nPell,pell.com,lots\n")
        m = self.write("m.json", json.dumps({"Company": "name", "Domain": "domain", "Size": "size"}))
        for _ in range(2):
            self.ok("import", "company", f, "--map", m, "--keep-going")
            self.assertEqual([x["text"] for x in self.rows("SELECT text FROM activities")], ["Could not be read when this was imported. size: lots"])

    def test_import_goes_on_when_its_list_cannot_be_written(self):
        save(self.d + "/out", "in the way")
        f = self.write("c.csv", "Company,Domain\nPell,pell.com\nPell West,pell.com\n")
        out = self.ok("import", "company", f, "--map", self.write("m.json", json.dumps({"Company": "name", "Domain": "domain"})))
        self.assertIn("could not be written", out)
        self.assertEqual(len(self.rows("SELECT 1 FROM company")), 1)

    def test_import_says_which_links_it_left_out(self):
        self.ok("add", "company", "name=Pell")
        f = self.write("n.csv", "On,Text\nPell; Gone Co,Called them\n")
        out = self.ok("import", "activities", f, "--map", self.write("m.json", json.dumps({"On": "on", "Text": "text"})))
        self.assertIn("1 activities are linked to only some of the records they were about; the rest aren't here, first is line 2: Gone Co", out)

    def test_import_of_branches_and_dates(self):
        s = load(self.sf)
        s["objects"]["company"]["fields"].update(phone={"type": "phone"}, city={"type": "text"})
        save(self.sf, s)
        self.ok("schema", "apply", self.sf)
        f = self.write("c.csv", "Id,Company,Phone,City,Last,Began\n1,Pell,212-555-0101,Troy,2025-01-03,2024-01-01\n2,Pell,1 (212) 555-0101,Troy,2025-12-05,2024-02-01\n"
                       "3,Pell,518-555-0199,Utica,2025-11-01,2024-02-01\n4,Pell Inc,,Utica,2025-10-01,2024-02-01\n5,Oak,,NY,,\n6,Oak,,New York,,\n")
        names = {"Company": "name", "Phone": "phone", "City": "city", "Last": "@last", "Began": "@at"}
        last = "SELECT c.city, substr(a.at,1,10) d FROM company c JOIN activity_on x ON x.record_id=c.id JOIN activities a ON a.id=x.activity_id ORDER BY 1, 2"
        for mp in (names, dict(names, Id="@id:hubspot")):
            m = self.write("m.json", json.dumps(mp))
            out = self.ok("import", "company", f, "--map", m)
            # two ids in the old system are two records, unless the phone says they are one; a town alone doesn't
            self.assertIn("6 rows: %d added" % (5 if "Id" in mp else 3), out)
            self.assertIn("1 rows share a name with an earlier row but not its phone or city", out)
            # two ids and nothing but NY and New York: offered, with a word of warning
            self.assertEqual(bool(re.search(r"nearly empty.*\n  line 7 'Oak'.*LOOK: only the name speaks for one", out)), "Id" in mp)
            self.assertIn("phone '5185550199', not '2125550101'; city 'Utica', not 'Troy'", out)
            self.assertIn("last in touch: now '2025-12-05', was '2025-01-03'\n      began: '2024-02-01' left out, kept '2024-01-01'", out)
            self.assertIn("so they may be two", out)
            self.assertEqual("line 5 'Pell Inc'" in out.split("may be two")[0], "Id" in mp)  # probably the same: for someone to say
            self.assertNotIn("      phone:", out)  # a leading 1 is not another number
            self.assertEqual("hubspot id: '2' added" in out, "Id" in mp)
            self.assertEqual(self.rows(last), [{"city": "Troy", "d": "2025-12-05"}] + [{"city": "Utica", "d": "2025-10-01"}] * ("Id" in mp) + [{"city": "Utica", "d": "2025-11-01"}])
            self.assertIn("nothing to save", self.ok("import", "company", f, "--map", m))  # the same file again: each row finds its own
            # moved since, so the file no longer fits: ask, and don't make a third one
            if "Id" not in mp:
                i = self.rows("SELECT id FROM company WHERE city='Utica'")[0]["id"]
                self.ok("set", i, "city=Rome", "phone=315-555-0100")
                out = self.ok("import", "company", f, "--map", m)
                self.assertIn("0 added", out)
                self.assertIn("possible duplicate", out)
                self.ok("undo")
            self.ok("undo")
            self.assertEqual(self.rows("SELECT 1 FROM company"), [])

    def places(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(phone={"type": "phone"}, city={"type": "text"}, state={"type": "text"}))
        return {"Company": "name", "Phone": "phone", "City": "city", "State": "state", "Size": "size", "Began": "@at"}

    def test_import_lists_the_probable_ones_and_a_way_to_merge_them(self):
        m = self.write("m.json", json.dumps(self.places()))
        f = self.write("My list.csv", "Company,Phone,City,State,Size,Began\nPell,212-555-0101,Troy,NY,5,2024-03-01\nPell,518-555-0199,Utica,NY,3,2024-02-01\n"
                       "Pell,518-555-0111,Utica,NY,7,2024-01-15\nOak,212-555-0101,,NY,5,2024-03-01\nOak,212-555-0102,,NY,5,2024-03-01\n")
        todo = self.d + "/out/import-My-list-merge.json"
        out = self.ok("import", "company", f, "--map", m, "--dry-run")
        self.assertIn("1 rows are probably the same as an earlier row", out)
        self.assertFalse(os.path.exists(todo))  # the ids of a dry run are nobody's
        out = self.ok("import", "company", f, "--map", m)
        # line 4 is held against line 3, which it fits, and not against line 2; one state alone says nothing
        self.assertRegex(out, r"(?s)probably the same.*line 4 'Pell' \[\w+\], line 3: phone '5185550111', not '5185550199'.*batch \".*2 rows share a name.*may be two.*line 3 'Pell'.*line 6 'Oak'")
        with open(self.d + "/out/import-My-list-matched.csv", encoding="utf-8-sig", newline="") as h:
            self.assertEqual([(x["line"], x["field"], x["what happened"]) for x in csv.DictReader(h)],
                             [("4", "phone", "probably the same"), ("3", "phone", "kept apart, may be two"), ("3", "city", "kept apart, may be two"), ("6", "phone", "kept apart, may be two")])
        self.assertEqual(len(load(todo)), 1)
        self.assertEqual(self.rows("SELECT count(*) n FROM company"), [{"n": 5}])
        out = self.ok("batch", todo)
        self.assertIn("'Pell' phone: kept '5185550199', dropped '5185550111', in a note", out)
        self.assertIn("'Pell' began: now 2024-01-15, was 2024-02-01", out)
        self.assertEqual(self.rows("SELECT phone, size, created_at FROM company WHERE city='Utica'"), [{"phone": "5185550199", "size": 3, "created_at": "2024-01-15"}])
        self.assertEqual(self.rows("SELECT text, at FROM activities"), [{"text": "Merged in 'Pell', which said something else. size: 7; phone: 5185550111", "at": "2024-01-15"}])
        self.ok("undo")
        self.assertEqual(self.rows("SELECT created_at FROM company WHERE phone='5185550199'"), [{"created_at": "2024-02-01"}])
        self.assertEqual(self.rows("SELECT (SELECT count(*) FROM company) n, (SELECT count(*) FROM activities) a"), [{"n": 5, "a": 0}])

    def test_merge_says_what_it_drops(self):
        self.places()
        self.ok("add", "company", "name=Pell", "phone=212-555-0101", "--at", "2024-05-01")
        self.ok("add", "company", "name=Pell West", "phone=518-555-0199", "size=4", "--at", "2024-01-01")
        out = self.ok("merge", "Pell", "Pell West")
        self.assertIn("note: 'Pell' phone: kept '2125550101', dropped '5185550199'\n", out)
        self.assertIn("note: 'Pell' name: kept 'Pell', dropped 'Pell West'", out)
        self.assertIn("began: now 2024-01-01, was 2024-05-01", out)
        self.assertEqual(self.rows("SELECT size, created_at FROM company"), [{"size": 4, "created_at": "2024-01-01"}])
        self.assertEqual(self.rows("SELECT 1 FROM activities"), [])  # the note is for who asks for it

    def test_import_begins_a_merged_record_at_its_earliest_row(self):
        f = self.write("d.csv", "Deal,Stage,Began\nPilot,proposal,2026-03-01\nPilot,proposal,2026-01-10 09:00\nPilot,proposal,2026-02-01\n")
        m = self.write("m.json", json.dumps({"Deal": "name", "Stage": "stage", "Began": "@at"}))
        when = "SELECT substr(created_at,1,10) c, stage_since s FROM deal"
        out = self.ok("import", "deal", f, "--map", m, "--dry-run")
        self.assertIn("began: now '2026-01-10', was '2026-03-01'", out)
        self.assertIn("began: '2026-02-01' left out, kept '2026-01-10'", out)
        self.assertIn("1 rows began earlier than the record they went into", out)
        self.ok("import", "deal", f, "--map", m)
        # it began earlier, but the stage is the first row's, and so is the day it got there
        self.assertEqual(self.rows(when), [{"c": "2026-01-10", "s": "2026-03-01"}])
        self.assertIn("began=2026-01-10", self.ok("recent"))
        self.assertIn("nothing to save", self.ok("import", "deal", f, "--map", m))
        self.ok("undo")
        self.assertEqual(self.rows(when), [])
        # a record that was here before: moved by a fill, one undo puts it back, and left alone when told to skip
        self.ok("add", "deal", "name=Pilot", "stage=proposal", "close_date=2099-01-01", "--at", "2026-02-20", "--force", "--ext", "old:1")
        f = self.write("e.csv", "Id,Deal,Began\n1,Pilot,2026-01-10\n")
        m = self.write("m.json", json.dumps({"Id": "@id:old", "Deal": "name", "Began": "@at"}))
        self.assertIn("0 updated, 1 already there", self.ok("import", "deal", f, "--map", m, "--on-match", "skip"))
        self.assertIn('began,left out,2026-02-20,2026-01-10', read(self.d + "/out/import-e-matched.csv"))
        self.ok("import", "deal", f, "--map", m)
        self.assertEqual(self.rows(when), [{"c": "2026-01-10", "s": "2026-02-20"}])
        self.ok("undo")
        self.assertEqual(self.rows(when), [{"c": "2026-02-20", "s": "2026-02-20"}])

    def test_the_start_date_moves_back_by_the_calendar_here(self):
        for was, at, want in (("2026-01-02", "2026-01-02T03:00:00Z", "2026-01-01"), ("2026-01-02T03:00:00Z", "2026-01-01", None), ("2026-01-02T03:00:00Z", "2026-01-02", None),
                              ("2026-01-02", "2025-01-01", "2025-01-01"), ("2026-01-02", None, None)):  # New York: 3:00 UTC is the evening before
            self.ok("add", "company", "name=A", "--at", was)
            c = crm.Crm(self.d)
            i, = c.recs.keys() - {k for k, r in c.recs.items() if r["deleted"]}
            self.assertEqual(c.before(i, at and c.when(at)), want, (was, at))
            self.ok("delete", i)

    def test_import_says_what_did_not_fit(self):
        self.edit_schema(lambda s: s["objects"]["contact"]["fields"].update(tags={"type": "choice", "options": ["x", "y"], "many": True}, tel={"type": "phone"}))
        f = self.write("c.csv", "Name,Phone,Mobile,Email,Tags,Fax,\nJo Li,212-555-0101,518-555-0199,jo@x.com,Old X;y,1,,over the edge\nAl Li,212-555-0102,1 212 555 0102,al@x.com,,,\n")
        m = {"Name": "name", "Phone": "tel", "Mobile": "tel", "Email": "email", "Tags": {"field": "tags", "values": {"Old X": "x"}}}
        self.assertIn("column 8", self.ok("import", "contact", f))
        out = self.ok("import", "contact", f, "--map", self.write("m.json", json.dumps(m)))
        self.assertIn("columns the map leaves out, with how many cells they fill: Fax (1), column 8 (1)", out)
        self.assertIn("1 rows gave a second value for tel, which holds one; the first was kept. Line 2, 'Mobile': '518-555-0199', kept '212-555-0101'", out)
        self.assertEqual(self.rows("SELECT tags FROM contact WHERE name='Jo Li'"), [{"tags": '["x", "y"]'}])  # each of several has its new name
        f = self.write("d.json", json.dumps({"errors": [], "results": [{"name": "Pilot", "owner": {"name": "Sam"}, "properties": {"amount": 5}}]}))
        out = self.ok("import", "deal", f, "--map", self.write("m.json", json.dumps({"name": "name", "amount": "amount"})))
        self.assertIn("owner name (1)", out)
        self.assertIn("1 said no stage, so they start in 'qualifying'", out)
        self.assertEqual(self.rows("SELECT name, amount FROM deal"), [{"name": "Pilot", "amount": 5}])  # not Sam

    def test_import_of_history_says_what_it_could_not_keep(self):
        self.ok("add", "company", "name=Acme")
        self.ok("add", "deal", "name=Big", "company=Acme")
        f = self.write("t.csv", "On,What,Due,Done\nAcme,Call,2026-01-05,Completed\nAcme,Mail,2026-01-06,2025-12-01\nAcme,Post,,\n")
        m = self.write("m.json", json.dumps({"On": "on", "What": "title", "Due": "due", "Done": "done"}))
        out = self.ok("import", "tasks", f, "--map", m)
        self.assertIn("1 tasks: done, with no date for when", out)
        self.assertIn("1 tasks: open with no owner, so they are yours (me), first is line 4", out)
        self.assertEqual(self.rows("SELECT done_at FROM tasks WHERE title='Mail'"), [{"done_at": "2025-12-01"}])
        self.assertIn("0 added, 0 updated, 3 already there", self.ok("import", "tasks", f, "--map", m))
        f = self.write("a.csv", "Id,On,X,Kind,When\n1,Acme,hi,SMS,2025-01-02\n1,Big,hi,SMS,2025-01-02\n2,Acme,yo,Phone call,\n")
        m = self.write("m.json", json.dumps({"Id": "@id:old", "On": "on", "X": "text", "Kind": "kind", "When": "at"}))
        out = self.ok("import", "activities", f, "--map", m)
        self.assertIn("1 activities: of kind 'sms', which this CRM doesn't have, kept as note, first is line 2", out)
        self.assertIn("1 activities: already there, but the row names another record too, which was not linked to it, first is line 3", out)
        self.assertIn("1 activities: with no date, so they count as today, first is line 4", out)

    def test_import_takes_the_newest_of_two_last_dates(self):
        f = self.write("c.csv", "Company,Emailed,Called\nPell,2025-06-01,2025-02-01\nOak,soon,2025-02-01\n")
        m = self.write("m.json", json.dumps({"Company": "name", "Emailed": "@last", "Called": "@last"}))
        self.assertIn("1 added", self.ok("import", "company", f, "--map", m, "--dry-run"))
        self.assertIn("2 added", self.ok("import", "company", f, "--map", m, "--keep-going"))
        self.assertEqual([x["d"] for x in self.rows("SELECT substr(at,1,10) d FROM activities WHERE text LIKE 'Last in%' ORDER BY 1")], ["2025-02-01", "2025-06-01"])


class Team(Base):
    people = [{"id": "ana", "name": "Ana Ruiz", "email": "ana@us.com"}, {"id": "ben", "name": "Ben Cho"}]

    def test_people(self):
        self.assertIn("--as", self.no(2, "add", "company", "name=A"))
        self.assertIn("people list", self.no(2, "add", "company", "name=A", "--as", "zed"))
        self.ok("add", "company", "name=A", "owner=Ana Ruiz", "--as", "Ben")
        self.assertEqual(self.rows("SELECT owner, created_by FROM company")[0], {"owner": "ana", "created_by": "ben"})

    def test_two_copies_merge_without_conflict(self):
        self.ok("add", "company", "name=A", "--as", "ana")
        other = os.path.join(self.tmp, "ben-copy")
        shutil.copytree(self.d, other)
        self.ok("set", "A", "fit=strong", "--as", "ana")
        mine, self.d = self.d, other
        self.ok("set", "A", "size=9", "--as", "ben")
        self.d = mine
        shutil.copy(other + "/log/ben.jsonl", mine + "/log/")
        shutil.copy(other + "/log/ana.jsonl", mine + "/log/ana (conflicted copy).jsonl")
        self.assertEqual(self.rows("SELECT fit, size FROM company"), [{"fit": "strong", "size": 9}])
        self.assertEqual(self.ok("history", "A").count("strong"), 1)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_git_merge(self):
        def git(where, *a):
            r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=where, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.ok("add", "company", "name=A", "--as", "ana")
        git(self.d, "init", "-q", "-b", "main"), git(self.d, "add", "-A"), git(self.d, "commit", "-qm", "1")
        ben, ana = os.path.join(self.tmp, "ben"), self.d
        git(self.tmp, "clone", "-q", ana, ben)
        self.d = ben
        self.ok("set", "A", "size=9", "--as", "ben")
        self.ok("set", "A", "fit=poor", "--as", "ana")  # ana on her second computer
        git(ben, "add", "-A"), git(ben, "commit", "-qm", "2")
        self.d = ana
        self.ok("set", "A", "fit=strong", "--as", "ana")
        git(ana, "add", "-A"), git(ana, "commit", "-qm", "3")
        git(ana, "pull", "-q", "--no-rebase", "--no-edit", ben, "main")
        self.assertEqual(self.rows("SELECT fit, size FROM company"), [{"fit": "strong", "size": 9}])
        self.assertIn("poor", self.ok("history", "A"))
        self.assertIn("clean", self.ok("check"))

    def test_parallel_writers(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        ps = [subprocess.Popen([sys.executable, PY, "add", "--dir", self.d, "--as", ("ana", "ben")[i % 2], "company", "name=Co %d" % i],
                               stdout=subprocess.DEVNULL, env=env) for i in range(16)]
        self.assertEqual([p.wait() for p in ps], [0] * 16)
        self.assertEqual(self.rows("SELECT count(*) n FROM company")[0]["n"], 16)

    def test_damaged_line_is_reported_not_fatal(self):
        self.ok("add", "company", "name=A", "--as", "ana")
        with open(self.d + "/log/ana.jsonl", "a") as f:
            f.write('<<<<<<< HEAD\n{"half":')
        self.ok("add", "company", "name=B", "--as", "ana")
        self.assertEqual(self.rows("SELECT count(*) n FROM company")[0]["n"], 2)
        self.assertIn("UNREADABLE LOG LINE (2)", self.ok("check"))

    def test_a_full_disk_keeps_nothing_of_the_change(self):
        self.ok("add", "company", "name=A", "--as", "ana")
        p = self.d + "/log/ana.jsonl"
        before, c = read(p), crm.Crm(self.d, "ana")
        c.run([{"do": "add", "object": "company", "set": {"name": "B"}}, {"do": "task", "title": "x"}])
        with mock.patch.object(crm.os, "fsync", side_effect=OSError(28, "No space left on device")), self.assertRaisesRegex(crm.CrmError, "nothing was saved"):
            c.commit()
        self.assertEqual(read(p), before)

    def test_a_note_can_be_piped_in(self):
        self.ok("add", "company", "name=A", "--as", "ana")
        self.ok("log", "note", "-", "--on", "A", "--as", "ana", stdin="It's \"$5\" `each`")
        self.assertEqual(self.rows("SELECT text FROM activities"), [{"text": "It's \"$5\" `each`"}])

    def test_joins_stay_fast_in_a_large_crm(self):
        """Without an index the starter dashboard took minutes at 50,000 activities."""
        db = crm.Crm(self.d, "ana").db()
        for q in ("activities a, activity_on x, records r WHERE x.activity_id=a.id AND r.id=x.record_id", "tasks t, task_on x WHERE x.task_id=t.id", "company c, deal d WHERE d.company=c.id",
                  "records r, activity_on x WHERE x.record_id=r.id", "records r, links l WHERE l.to_id=r.id", "records r, changes h WHERE h.record_id=r.id"):
            plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN SELECT * FROM " + q)]
            self.assertEqual(sum(x.startswith("SCAN") for x in plan), 1, plan)
            self.assertFalse(any("AUTOMATIC" in x for x in plan), plan)


class Agentic(Base):
    def alter(self, s):
        c, d = s["objects"]["company"]["fields"], s["objects"]["deal"]["fields"]
        c.update(mrr={"type": "money", "from": "stripe"}, renewal={"type": "date"},
                 won={"type": "formula", "as": "money", "sql": "(SELECT sum(amount) FROM deal d WHERE d.company=company.id AND d.stage_kind='won')"})
        d["per_seat"] = {"type": "formula", "sql": "amount*1.0/(SELECT size FROM company c WHERE c.id=deal.company)"}
        s["rules"] = [
            {"name": "kickoff", "when": {"object": "deal", "enters": "won"}, "then": [{"task": "Kick off {title} at {company}", "in_days": 1}, {"add": {"object": "contact", "set": {"name": "Owner of {title}", "company": "{company}"}}}]},
            {"name": "big", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": ">=50000", "stage_kind": "open"}, "then": [{"set": {"problem": "big one"}}]},
            {"name": "renew", "when": {"object": "company", "date": "renewal", "days_before": 60}, "then": [{"task": "Renew {title}"}]},
            {"name": "cold", "when": {"object": "deal", "quiet_days": 21}, "then": [{"task": "Revive {title}"}]}]

    def setUp(self):
        super().setUp()
        self.edit_schema(self.alter)
        self.ok("add", "company", "name=Acme", "size=10", "--ext", "hubspot:900")

    def test_external_ids(self):
        self.batch({"do": "add", "object": "contact", "ext": {"hubspot": "900"}, "set": {"name": "Jo", "company": "company:hubspot:900"}},
                   {"do": "add", "object": "company", "ext": {"hubspot": "900"}, "on_match": "update", "set": {"name": "Acme Two"}})
        self.assertEqual(self.rows("SELECT name FROM company"), [{"name": "Acme Two"}])
        self.assertIn("matches 2", self.no(3, "get", "hubspot:900"))  # ids are per object
        self.assertEqual(len(self.rows("SELECT * FROM external")), 2)
        self.ok("add", "company", "name=Other", "--ext", "stripe:cus_1")
        self.assertIn("already belongs", self.no(3, "set", "Acme Two", "--ext", "stripe:cus_1"))
        self.ok("merge", "Acme Two", "Other")
        self.assertIn("Acme Two", self.ok("get", "stripe:cus_1"))

    def test_owned_field(self):
        self.assertIn("comes from stripe", self.no(3, "set", "Acme", "mrr=5"))
        self.ok("set", "Acme", "mrr=5", "--source", "stripe:cus_1")
        self.assertEqual(self.rows("SELECT mrr FROM company")[0]["mrr"], 5)

    def test_formulas(self):
        self.ok("add", "deal", "name=D", "company=Acme", "amount=500", "stage=won")
        self.assertEqual(self.rows("SELECT per_seat FROM deal")[0]["per_seat"], 50)
        self.assertEqual(self.rows("SELECT won FROM company")[0]["won"], 500)
        self.assertIn("won: 500", self.ok("get", "Acme"))
        self.assertIn("calculated", self.no(2, "set", "D", "per_seat=1"))
        self.assertIn("formula doesn't work", self.edit_schema(lambda s: s["objects"]["deal"]["fields"].update(z={"type": "formula", "sql": "nope+1"}), code=2))
        self.edit_schema(lambda s: s["objects"]["deal"]["fields"].update(z={"type": "formula", "sql": "1) FROM deal; DELETE FROM deal; --"}), code=2)
        self.assertEqual(len(self.rows("SELECT * FROM deal")), 1)

    def test_rules(self):
        out = self.ok("add", "deal", "name=D", "company=Acme", "amount=60000")
        self.assertEqual(self.rows("SELECT problem FROM deal")[0]["problem"], "big one", out)
        self.ok("set", "D", "stage=won")
        self.assertEqual(self.rows("SELECT title FROM tasks"), [{"title": "Kick off D at Acme"}])
        self.assertEqual(self.rows("SELECT name FROM contact"), [{"name": "Owner of D"}])
        self.ok("undo")  # the change and everything its rules did
        self.assertEqual((self.rows("SELECT * FROM tasks"), self.rows("SELECT * FROM contact")), ([], []))

    def test_tick_fires_once(self):
        self.ok("set", "Acme", "renewal=+30d")
        self.batch({"do": "add", "object": "deal", "at": (date.today() - timedelta(40)).isoformat(), "set": {"name": "Old", "company": "Acme"}})
        self.assertIn("2 rule(s)", self.ok("tick"))
        self.assertIn("0 rule(s)", self.ok("tick"))
        self.assertEqual({r["title"] for r in self.rows("SELECT title FROM tasks")}, {"Renew Acme", "Revive Old"})
        self.ok("undo")
        self.assertIn("0 rule(s)", self.ok("tick"))  # undone means not wanted

    def test_bad_rules_are_explained(self):
        for w, t, want in [({"object": "deal", "enters": "wun"}, [{"task": "x"}], "not a stage"), ({"object": "deal"}, [{"task": "x"}], "exactly one"),
                           ({"object": "deal", "created": True}, [{"email": "x"}], "one of task, set or add"), ({"object": "zz", "created": True}, [], "object")]:
            self.assertIn(want, self.edit_schema(lambda s: s.update(rules=[{"name": "r", "when": w, "then": t}]), code=2))

    def test_additive_and_revert(self):
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(yards={"type": "number"}), "--additive")
        self.assertIn("more than add", self.edit_schema(lambda s: s["objects"]["company"]["fields"]["yards"].update(means="x", type="text"), "--additive", code=3))
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].pop("yards"), "--additive", code=3)
        self.ok("schema", "revert")
        self.assertNotIn("yards", self.ok("schema", "show"))

    def test_views(self):
        self.ok("add", "deal", "name=<script>alert(1)</script>", "company=Acme", "amount=5")
        for a in (["overview"], ["record", "--set", "record=Acme"]):
            self.assertIn("works", self.ok("view", *a, "--check"))
            self.ok("view", *a)
        h = read(self.d + "/out/overview.html")
        self.assertNotIn("<script>alert", h)
        self.assertNotIn("http://", h.replace("http://www.w3.org/2000/svg", ""))
        self.assertIn("say which record", self.no(2, "view", "record"))
        save(self.d + "/views/bad.json", {"title": "x", "blocks": [{"type": "bar", "sql": "SELECT 1 AS q"}, {"type": "table", "sql": "DELETE FROM deal"}, {"type": "metrics", "items": [{"label": "a"}]}]})
        e = self.no(2, "view", "bad")
        for w in ("block 1", "called label", "block 2", "only SELECT", "block 3", "missing 'sql'"):
            self.assertIn(w, e)

    def test_every_starter_gets_working_views(self):
        for f in glob.glob(START + "/*.json"):
            d = os.path.join(self.tmp, os.path.basename(f)[:-5])
            for a in (["init", "--schema", f], ["view", "overview", "--check"]):
                r = subprocess.run([sys.executable, PY, a[0], "--dir", d, *a[1:]], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_learn_and_synced(self):
        self.batch(*[{"do": "add", "object": "contact", "set": {"name": "P%d" % i, "email": "p%d@x.com" % i, "role": ["Owner", "Dispatcher"][i % 2]}} for i in range(20)])
        out = self.ok("learn")
        self.assertIn("contact.role: 20 values, only 2 different", out)
        self.assertIn("contact.phone: 0 of 20", out)
        self.ok("synced", "hubspot", "--cursor", "c1")
        self.assertIn("cursor c1", self.ok("synced"))
        self.assertEqual(self.rows("SELECT system, cursor FROM syncs"), [{"system": "hubspot", "cursor": "c1"}])

    def test_import_by_external_id(self):
        f, m = os.path.join(self.tmp, "c.csv"), os.path.join(self.tmp, "m.json")
        save(f, "Record ID,Name,Company IDs\n51,Jo,900\n52,Al,900\n")
        save(m, {"Record ID": "@id:hubspot", "Name": "name", "Company IDs": {"field": "company", "system": "hubspot"}})
        self.assertIn("2 added", self.ok("import", "contact", f, "--map", m))
        self.assertIn("0 added, 0 updated, 2 already", self.ok("import", "contact", f, "--map", m))
        self.assertEqual(len(self.rows("SELECT 1 FROM contact p JOIN company c ON c.id=p.company")), 2)

    def test_first_release_still_opens(self):
        s = load(self.d + "/crm.json")
        s["format"] = "crm-in-a-folder/1"
        save(self.d + "/crm.json", s)
        self.ok("brief")


class Standalone(Base):
    def test_folder_works_without_the_plugin(self):
        r = subprocess.run([sys.executable, "crm.py", "add", "company", "name=Solo"], cwd=self.d, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(set(os.listdir(self.d)) - {".lock"}, {"crm.json", "CRM.md", "AGENTS.md", "crm.py", "crm_views.py", "crm_cloud.py", "crm_inbox.py", "crm_import.py", "crm_pull.py", "crm_handoff.py", "crm_run.py", "crm_db.py", "crm_look.css", "log", "views", "plays", ".gitattributes", ".gitignore"})


class Values(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        s = {"format": crm.FORMAT, "phone_prefix": "+1", "objects": {"x": {"title": "n", "fields": {"n": {"type": "text"}}}}}
        self.c = crm.Crm(self.d, schema=s)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_values(self):
        for ty, i, want in [("money", "1.234,56", 1234.56), ("money", "$1.5M", 1500000), ("number", "12,000", 12000), ("money", "-40", -40),
                            ("phone", "(415) 555-0100", "+14155550100"), ("phone", "1-415-555-0100", "+14155550100"), ("phone", "+44 20 7946 0958 x12", "+442079460958 x12"),
                            ("domain", "HTTPS://www.Foo.co.uk/a?b", "foo.co.uk"), ("url", "foo.com/a", "https://foo.com/a"),
                            ("email", "Mailto:A@B.io", "a@b.io"), ("bool", "Yes", True), ("date", "Mar 4, 2027", "2027-03-04"), ("date", "25/12/2026", "2026-12-25"), ("date", "Friday, December 25th, 2026", "2026-12-25"), ("date", "2026-01-05 10:00 PM", "2026-01-05"),
                            ("money", "($1,200.50)", -1200.5), ("money", "500-", -500), ("money", "1.200.000", 1200000)]:
            self.assertEqual(self.c.coerce_one({"type": ty}, i), want, i)
        for ty, i in [("money", "abc"), ("money", "nan"), ("email", "nope"), ("phone", "12"), ("url", "javascript:alert(1)"), ("date", "2026-02-31"), ("number", True)]:
            with self.assertRaises(ValueError, msg=i):
                self.c.coerce_one({"type": ty}, i)


class Damage(Base):
    """What happens when other programs, other people and bad luck get at the files."""
    def log(self, *evs):
        with open(os.path.join(self.d, "log", "me.jsonl"), "a", encoding="utf-8") as f:
            f.write("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in evs))

    def ev(self, i, **k):
        return dict({"t": "2026-01-05T10:00:00.%06dZ" % i, "w": "me", "tx": "tx_damaged%02d" % i, "n": 0, "op": "put", "id": "company_x%d" % i, "o": "company"}, **k)

    def test_one_bad_entry_never_takes_the_rest_down(self):
        self.ok("add", "company", "name=Acme")
        self.log("not json", "[]", "{}", self.ev(1, t="yesterday"), self.ev(2, set=["name"]), self.ev(3, id=None), self.ev(4, n="0"), self.ev(5, set={"name": {"a": 1}}),
                 self.ev(6, op="act", kind=None, text=5), self.ev(7, op="task", set={"title": "x", "due": "soon"}), self.ev(8, op="merge", **{"from": "company_x8"}), self.ev(9, set={"name": "Good"}))
        self.assertEqual(sorted(r["name"] for r in self.rows("SELECT name FROM company")), ["Acme", "Good"])
        self.assertIn("UNREADABLE", self.ok("check").upper())
        for c in ("brief", "learn", "recent", "tick"):
            self.ok(c)
        os.mkdir(os.path.join(self.d, "log", "odd.jsonl"))
        self.ok("list", "company")

    def test_values_that_do_not_fit_are_reported_not_shown(self):
        self.log(self.ev(1, o="deal", id="deal_x1", set={"name": "Big", "amount": 1e300, "close_date": "soon", "stage": ["won", "lost"]}),
                 self.ev(2, set={"name": "Self", "size": 10 ** 30}))
        self.assertEqual(self.rows("SELECT amount, close_date, stage FROM deal"), [{"amount": None, "close_date": None, "stage": None}])
        self.assertIn("doesn't fit", self.ok("check").lower())
        self.ok("pipeline")

    def test_merges_in_a_circle(self):
        self.log(self.ev(1, set={"name": "A"}), self.ev(2, set={"name": "B"}), self.ev(3, op="merge", id="company_x1", **{"from": "company_x2"}), self.ev(4, op="merge", id="company_x2", **{"from": "company_x1"}))
        self.assertEqual(self.rows("SELECT count(*) n FROM company"), [{"n": 1}])

    def test_a_clock_that_ran_ahead(self):
        self.log(self.ev(1, t="2099-01-01T00:00:00.000000Z", set={"name": "Later"}))
        self.ok("log", "note", "--on", "Later", "said hello")
        self.ok("set", "Later", "size=7")
        self.assertEqual(self.rows("SELECT size FROM company"), [{"size": 7}])
        self.assertTrue(self.rows("SELECT at FROM activities")[0]["at"] < "2098")

    def test_design_mistakes_are_explained(self):
        for fn, says in [(lambda s: s["objects"]["deal"]["fields"]["amount"].update(requred=True), 'Did you mean "required"'),
                         *([(lambda s: s.update(timezone="New York"), "America/New_York")] if crm.zone("New York") is None else []), (lambda s: s["objects"]["deal"].update(stale_days="7"), "number of days"),
                         (lambda s: s.update(activity_kinds=["note", 5]), "list of words"), (lambda s: s.update(currency=None), "leave it out"),
                         (lambda s: s["objects"].update(deal=[]), "deal")]:
            self.assertIn(says, self.edit_schema(fn, code=2))
        save(self.sf, "[1]")
        self.assertIn("JSON object", self.no(2, "schema", "apply", self.sf))

    def test_tasks_that_come_back(self):
        D = date.fromisoformat
        self.assertEqual([crm.later(D(a), b, c).isoformat() for a, b, c in (("2026-01-31", "1m", None), ("2026-02-28", "1m", 31), ("2024-02-29", "1y", None), ("2026-11-15", "3m", None), ("2026-12-20", "6w", None))],
                         ["2026-02-28", "2026-03-31", "2025-02-28", "2027-02-15", "2027-01-31"])
        self.assertEqual([crm.every(x) for x in ("weekly", "every 6 weeks", "2 months", "quarter", "1Y")], ["1w", "6w", "2m", "3m", "1y"])
        self.ok("add", "contact", "name=Ana")
        self.ok("task", "Coffee", "--on", "Ana", "--due=-40d", "--every", "2w")
        self.assertIn("comes back", self.ok("done", "Coffee"))
        t = self.rows("SELECT * FROM tasks WHERE done_at IS NULL")
        self.assertEqual(len(t), 1)
        self.assertTrue(date.today() - timedelta(1) < D(t[0]["due"]) <= date.today() + timedelta(15))
        self.ok("undo")
        self.assertEqual(len(self.rows("SELECT * FROM tasks")), 1)
        self.no(2, "task", "x", "--every", "sometimes")

    def test_views_follow_a_rename_and_back(self):
        def ren(s):
            f = s["objects"]["deal"]["fields"]
            f["phase"], f["worth"] = dict(f.pop("stage"), was=["stage"]), dict(f.pop("amount"), was=["amount"])
            s["objects"]["deal"]["value"] = "worth"
            for x in f["phase"]["options"]:
                if x.get("needs"):
                    x["needs"] = ["worth" if n == "amount" else n for n in crm.as_list(x["needs"])]
            s["objects"]["opportunity"] = dict(s["objects"].pop("deal"), was=["deal"])
        self.ok("add", "deal", "name=Big", "amount=5")
        self.assertIn("'overview' view now uses", self.edit_schema(ren))
        self.ok("view", "overview")
        self.ok("set", "Big", "worth=9")
        self.assertIn("'overview' view now uses", self.ok("schema", "revert", "--confirm"))
        self.ok("view", "overview")
        self.assertEqual(self.rows("SELECT amount FROM deal"), [{"amount": 9}])

    def test_same_name_for_two_customers(self):
        self.ok("add", "deal", "name=Gutter", "company=Orr", "--create-links")
        self.ok("add", "deal", "name=Gutter", "company=Tanner", "--create-links")
        self.no(3, "add", "deal", "name=Gutter", "company=Orr")
        self.no(3, "add", "deal", "name=Gutter")
        self.assertNotIn("DUPLICATE", self.ok("check"))

    def test_says_when_a_database_would_help(self):
        c = crm.Crm(self.d)
        c.txs = {"tx": {"events": [0] * 150000}}
        self.assertIn("150,000", crm.growing(c))
        c.schema["systems"] = {"database": {"status": "declined"}}
        self.assertIsNone(crm.growing(c))
        self.assertNotIn("GROWING", self.ok("brief"))

    def test_what_fresh_sessions_tripped_over(self):
        self.ok("add", "company", "name=Acme")
        self.ok("add", "deal", "name=Pilot", "company=Acme", "amount=5", "problem=x")
        for t in ("first", "second"):  # an everyday source is not an id
            self.assertIn("logged", self.ok("log", "call", t, "--on", "Pilot", "--source", "told by user"))
        self.assertIn("already", self.ok("log", "call", "first", "--on", "Pilot", "--source", "told by user"))
        self.ok("log", "email", "one", "--on", "Pilot", "--source", "gmail:1")
        self.assertIn("already", self.ok("log", "email", "same mail, other words", "--on", "Pilot", "--source", "gmail:1"))
        self.assertEqual(self.rows("SELECT count(*) n FROM activities"), [{"n": 3}])
        self.assertIn("3 on the records linked", self.ok("get", "Acme"))

        def enter(s):
            s["objects"]["deal"]["fields"]["stage"]["options"][1]["on_enter"] = {"task": "Kick off with {company} on {title}", "in_days": 3}
        self.edit_schema(enter)
        day = (date.today() - timedelta(20)).isoformat()
        self.ok("set", "Pilot", "stage=evaluating", "--at", day)
        t = self.rows("SELECT title, due FROM tasks")[0]
        self.assertEqual(t["title"], "Kick off with Acme on Pilot")
        self.assertLessEqual(t["due"], (date.today() + timedelta(1)).isoformat())
        self.ok("edit_task", "Kick off", "--due", "2099-01-02", "--title", "Kickoff")
        self.ok("done", "Kickoff")
        self.assertEqual(self.rows("SELECT due FROM tasks WHERE title='Kickoff'"), [{"due": "2099-01-02"}])
        self.assertIn("deal also has stage_since", self.ok("schema", "show"))
        f = os.path.join(self.tmp, "a.csv")
        save(f, "Job,Customer\nRewire,Acme\n")
        m = os.path.join(self.tmp, "m.json")
        save(m, {"Job": "name", "Customer": ["company", {"field": "name", "join": " - "}]})
        self.ok("import", "deal", f, "--map", m)
        self.assertEqual(self.rows("SELECT name FROM deal WHERE name LIKE 'Rew%'"), [{"name": "Rewire - Acme"}])
        r = subprocess.run([sys.executable, PY, "--dir", self.d, "find", "Acme"], capture_output=True, text=True, encoding="utf-8")
        self.assertIn("Acme", r.stdout + r.stderr)
        self.ok("set", "Pilot", "stage=lost", "lost_reason=price", "--at", "2024-01-01", "--force")
        self.assertIn("1 lost before that", self.ok("pipeline"))
        save(f, "Name,Last Activity Date\nOld Co,2025-01-05\n")
        self.assertIn("@last", self.ok("import", "company", f))
        save(m, {"Name": "name", "Last Activity Date": "@last"})
        self.ok("import", "company", f, "--map", m)
        self.assertEqual(self.rows("SELECT substr(last_activity_at,1,10) d FROM company WHERE name='Old Co'"), [{"d": "2025-01-05"}])
        home, self.d = self.d, os.path.join(self.tmp, "nowhere")
        self.assertIn("no CRM here yet", self.ok("import", "job", f))
        self.d = home

    def test_changing_many_at_once(self):
        self.batch(*[{"do": "add", "object": "deal", "set": {"name": "D%d" % i, "amount": i}} for i in range(20)])
        self.assertIn("10 would change", self.ok("change", "deal", "--where", "amount>=10", "problem=slow", "--dry-run"))
        self.assertIn("10 changed", self.ok("change", "deal", "--where", "amount>=10", "problem=slow"))
        self.assertIn("left alone", self.ok("change", "deal", "--where", "amount<3", "stage=lost"))
        self.ok("undo")
        self.assertEqual(self.rows("SELECT count(*) n FROM deal WHERE problem='slow'"), [{"n": 0}])

    def test_finding_people_however_they_are_spelled(self):
        self.ok("add", "contact", "name=Ren\u00e9e G\u00f3mez", "phone=+1 415 555 0100")
        self.ok("add", "company", "name=Johnson Roofing")
        for q in ("renee gomez", "Ren\u00e9e", "(415) 555-0100", "415-555-0100"):
            self.assertIn("G\u00f3mez", self.ok("find", q), q)
        for q in ("jonson roofing", "Jonson"):
            self.assertIn("Johnson", self.ok("find", q), q)
        self.assertIn("G\u00f3mez", self.ok("get", "Renee Gomez"))
        self.assertIn("nothing", self.ok("find", "zebra"))

    def test_runaway_query_and_far_dates(self):
        c = crm.Crm(self.d)
        old, crm.time.monotonic, n = crm.time.monotonic, lambda: next(ticks), 0
        ticks = iter(range(0, 10 ** 9, 40))
        try:
            with self.assertRaises(crm.CrmError) as x:
                c.select("WITH RECURSIVE a(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM a) SELECT count(*) FROM a")
        finally:
            crm.time.monotonic = old
        self.assertIn("narrow it down", str(x.exception))
        self.assertIn("too far", self.no(2, "task", "x", "--due", "+99999999d"))

    def test_numbered_names_are_not_duplicates(self):
        for n in ("Unit 12 Main Street", "Unit 13 Main Street", "Jonson Brothers Roofing", "Johnson Brothers Roofing"):
            self.ok("add", "company", "name=" + n)
        out = self.ok("check")
        self.assertIn("Jonson", out)
        self.assertNotIn("Unit", out)

    def test_summer_time_without_a_list_of_zones(self):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("America/New_York")
        except Exception:
            self.skipTest("nothing to compare with here")
        for n, x in crm.PLAIN_ZONES.items():
            p, z = crm.Plain(*x), ZoneInfo(n)
            for k in range(0, 24 * 365 * 3, 1):
                u = crm.datetime(2025, 1, 1, tzinfo=crm.timezone.utc) + timedelta(hours=k)
                got = u.astimezone(p)
                self.assertEqual(got.replace(tzinfo=None), u.astimezone(z).replace(tzinfo=None), (n, u))
                if k % 7 == 0 and u.astimezone(z).fold == 0:
                    self.assertEqual(got.astimezone(crm.timezone.utc), u, (n, u))

    @unittest.skipUnless(hasattr(crm.time, "tzset"), "Windows can't switch time zone inside a program")
    def test_summer_time_on_this_computer(self):
        env, z = os.environ.get("TZ"), crm.Local()
        os.environ["TZ"] = "America/New_York"
        crm.time.tzset()
        try:
            u = crm.timezone.utc
            for t, h in ((crm.datetime(2026, 7, 1, 3, 30, tzinfo=u), 23), (crm.datetime(2026, 1, 1, 3, 30, tzinfo=u), 22)):
                self.assertEqual(t.astimezone(z).hour, h)
            self.assertEqual(crm.datetime(2026, 7, 1, 12, 0, tzinfo=z).astimezone(u).hour, 16)
        finally:
            os.environ.pop("TZ") if env is None else os.environ.update(TZ=env)
            crm.time.tzset()


def workbook(path, sheets):
    """A small .xlsx, the way Excel writes one."""
    import zipfile
    from xml.sax.saxutils import escape
    names, ss = list(sheets), []
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>%s</sheets></workbook>'
                   % "".join('<sheet name="%s" sheetId="%d" r:id="r%d"/>' % (n, i, i) for i, n in enumerate(names, 1)))
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="x">%s</Relationships>' % "".join('<Relationship Id="r%d" Target="worksheets/s%d.xml"/>' % (i, i) for i in range(1, len(names) + 1)))
        z.writestr("xl/styles.xml", '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
        for i, n in enumerate(names, 1):
            rows = ""
            for r, row in enumerate(sheets[n], 1):
                cells = ""
                for k, v in enumerate(row):
                    ref = "%s%d" % (chr(65 + k), r)
                    if isinstance(v, date):
                        cells += '<c r="%s" s="1"><v>%d</v></c>' % (ref, (v - date(1899, 12, 30)).days)
                    elif isinstance(v, (int, float)):
                        cells += '<c r="%s"><v>%s</v></c>' % (ref, v)
                    elif v:
                        ss.append(v)
                        cells += '<c r="%s" t="s"><v>%d</v></c>' % (ref, len(ss) - 1)
                rows += '<row r="%d">%s</row>' % (r, cells)
            z.writestr("xl/worksheets/s%d.xml" % i, '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>%s</sheetData></worksheet>' % rows)
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">%s</sst>' % "".join("<si><t>%s</t></si>" % escape(x) for x in ss))


class Import(Base):
    def imp(self, *a, map=None, code=0):
        m = os.path.join(self.tmp, "m.json")
        save(m, map)
        return self.ok("import", *a, "--map", m) if not code else self.no(code, "import", *a, "--map", m)

    def test_a_whole_workbook(self):
        x = os.path.join(self.tmp, "old.xlsx")
        workbook(x, {"People": [["Exported 3 December"], ["Record ID", "First Name", "Last Name", "Email", "Phone", "Associated Company", "Create Date"],
                                [101, "Ana", "Ruiz", "ana@x.com", "(415) 555-0100", "Acme", date(2025, 3, 4)], [102, "Bo", "", "bo@y.com;bo@z.com", "12", "Bolt", ""], [103, "", "", "zed@z.com", "", "", ""]],
                     "Deals": [["Deal Name", "Amount", "Deal Stage", "Close Date", "Record ID", "Associated Contact IDs"], ["Big", 12500.5, "Closed Won", date(2026, 1, 2), 900, "101;102"], ["Small", 99, "Appointment", "", 901, "103"]],
                     "Notes": [["Record ID", "Activity date", "Note body", "Associated Contact IDs", "Type"], [1, date(2025, 5, 6), "<p>Met at the <b>yard</b>.</p><p>Blue &amp; gold</p>", 101, "NOTE"], [2, "", "orphan", 777, "CALL"]],
                     "Tasks": [["Record ID", "Title", "Due", "Status", "Associated Contact IDs"], [5, "Send quote", date(2099, 1, 1), "Not started", 101], [6, "Old", "", "Completed", 101]]})
        look = self.ok("import", "contact", x)
        self.assertIn("sheets: People, Deals, Notes, Tasks", look)
        m = json.loads(look.split("draft map:")[1])
        self.assertEqual((m["Last Name"], m["Record ID"], m["Create Date"]), ({"field": "name", "join": " "}, "@id:hubspot", "@at"))
        self.assertIn("1 not imported", self.imp("contact", x, "--create-links", "--dry-run", map=m))
        self.assertIn("3 added", self.imp("contact", x, "--create-links", "--keep-going", map=m))
        self.assertIn("phone: 12", self.ok("get", "bo@z.com"))
        self.assertEqual(self.rows("SELECT name FROM contact WHERE email LIKE '%zed%'"), [{"name": "zed@z.com"}])
        self.assertIn("2025-03-04", self.rows("SELECT created_at FROM contact WHERE name='Ana Ruiz'")[0]["created_at"])
        m = json.loads(self.ok("import", "deal", x, "--sheet", "deals").split("draft map:")[1])
        self.assertEqual(m["Deal Stage"]["values"], {"Appointment": "?", "Closed Won": "won"})
        self.assertIn("Appointment", self.imp("deal", x, "--sheet", "Deals", map=m, code=2))
        m["Deal Stage"]["values"]["Appointment"] = "qualifying"
        self.imp("deal", x, "--sheet", "Deals", map=m)
        self.assertEqual(self.rows("SELECT name, amount, stage, close_date FROM deal ORDER BY amount DESC")[0], {"name": "Big", "amount": 12500.5, "stage": "won", "close_date": "2026-01-02"})
        for ob, sheet, n in (("activities", "Notes", 1), ("tasks", "Tasks", 2)):
            m = json.loads(self.ok("import", ob, x, "--sheet", sheet).split("draft map:")[1])
            self.assertIn("%d added" % n, self.imp(ob, x, "--sheet", sheet, map=m))
            self.assertIn("0 added", self.imp(ob, x, "--sheet", sheet, map=m))
        self.assertIn("Blue & gold", self.ok("get", "Ana Ruiz"))
        self.assertEqual(self.rows("SELECT title FROM tasks WHERE done_at IS NULL"), [{"title": "Send quote"}])

    def moving(self, o, heads, *rows, fix=None):
        """Look at an old CRM's file, decide what the draft leaves open, bring it in. Returns the look and the map."""
        f = os.path.join(self.tmp, "x.csv")
        with open(f, "w", newline="", encoding="utf-8") as h:
            csv.writer(h).writerows([heads.split("|")] + [r.split("|") for r in rows])
        look = self.ok("import", o, f)
        m = json.loads(look.split("draft map:")[1])
        for h, vs in (fix or {}).items():
            m[h]["values"].update(vs)
        out = self.imp(o, f, map=m)
        self.assertIn(" 0 not imported", out)
        self.assertIn("0 added, 0 updated", self.imp(o, f, map=m))
        return look, m, out

    def test_moving_from_pipedrive(self):
        look, _, _ = self.moving("company", "Organization - ID|Organization - Name|Organization - Website|Organization - Organization created", "11|Phyllis & Cie|https://phyllis.com|2024-03-01 09:12:00", "12|MoveEr||")
        self.assertIn("Pipedrive export of organizations", look)
        self.moving("contact", "Person - ID|Person - Name|Person - Organization|Person - Organization ID|Person - Email - Work|Person - Email - Home|Person - Phone - Mobile",
                    "101|Phyllis Yang|Phyllis & Cie|11|p@phyllis.com|p@home.com|+14155550101", "102|Tony Turner|MoveEr|12||tony@x.com|")
        self.assertEqual(self.rows("SELECT c.email, o.name FROM contact c JOIN company o ON o.id=c.company ORDER BY 2"), [{"email": '["tony@x.com"]', "name": "MoveEr"}, {"email": '["p@phyllis.com", "p@home.com"]', "name": "Phyllis & Cie"}])
        look, m, _ = self.moving("deal", "Deal - ID|Deal - Title|Deal - Value|Deal - Currency|Deal - Stage|Deal - Status|Deal - Organization|Deal - Organization ID|Deal - Contact person ID|Deal - Expected close date|Deal - Won time|Deal - Lost time",
                                 "1|Open one|16000|USD|Proposal Made|Open|Phyllis & Cie|11|101|2027-01-20||", "2|Won one|30000|USD|Negotiations|Won|MoveEr|12|102|2026-01-16|2026-01-10 12:00:00|", "3|Lost one|9000|USD|Qualified|Lost|MoveEr|12|102|||2026-03-10 12:00:00", "4|No price||USD|Proposal Made|Open|MoveEr|12||||",
                                 fix={"Deal - Stage": {"Proposal Made": "proposal"}})
        self.assertEqual(m["Deal - Stage"]["values"]["Qualified"], "")  # only stages that open deals sit in need deciding
        self.assertEqual(self.rows("SELECT d.name, stage, amount, close_date, o.name co FROM deal d JOIN company o ON o.id=d.company ORDER BY d.name"), [
            {"name": "Lost one", "stage": "lost", "amount": 9000, "close_date": "2026-03-10", "co": "MoveEr"}, {"name": "No price", "stage": "proposal", "amount": None, "close_date": None, "co": "MoveEr"},
            {"name": "Open one", "stage": "proposal", "amount": 16000, "close_date": "2027-01-20", "co": "Phyllis & Cie"}, {"name": "Won one", "stage": "won", "amount": 30000, "close_date": "2026-01-10", "co": "MoveEr"}])
        act = ("Activity - ID|Activity - Done|Activity - Subject|Activity - Type|Activity - Due date|Activity - Note|Activity - Deal ID|Activity - Contact person", "900|Done|Intro|Call|2026-10-05|<p>Went well</p>|1|Phyllis Yang", "901|To do|Send contract|Task|2099-01-16||1|Phyllis Yang")
        self.assertIn("Import it twice", self.moving("activities", *act)[0])
        self.moving("tasks", *act)
        self.assertEqual(self.rows("SELECT kind, text, at FROM activities"), [{"kind": "call", "text": "Intro: Went well", "at": "2026-10-05"}])
        self.assertEqual(self.rows("SELECT title, due, done_at FROM tasks"), [{"title": "Send contract", "due": "2099-01-16", "done_at": None}])
        self.moving("activities", "Note - ID|Note - Content|Note - Add time|Note - Deal|Note - Person", "5|<div>Likes blue</div>|2026-10-06 10:00:00|Open one|")  # names, where there are no ids
        self.assertIn("Likes blue", self.ok("get", "Open one"))
        f = os.path.join(self.tmp, "x.csv")
        self.assertIn("not company records", self.ok("import", "company", f))
        save(f, "Deal - Title,Deal - Value,Deal - Currency\nEuro,5,EUR\n")
        m = json.loads(self.ok("import", "deal", f).split("draft map:")[1])
        self.assertIn("EUR but this CRM keeps USD", self.imp("deal", f, map=m))  # never read as dollars

    def test_moving_from_zoho(self):
        self.moving("company", "Record Id|Account Owner|Account Owner.id|Account Name|Website|Employees", "zcrm_1|Ana|zcrm_9|Acme Oy|acme.com|50")
        self.moving("contact", "Record Id|Contact Owner.id|Contact Owner|First Name|Last Name|Account Name.id|Account Name|Email|Title", "zcrm_2|zcrm_9|Ana|Mia|Berg|zcrm_1|Acme Oy|mia@acme.com|CFO")
        look, m, _ = self.moving("deal", "Record Id|Deal Owner.id|Deal Owner|Amount|Deal Name|Closing Date|Account Name.id|Account Name|Stage|Contact Name.id|Contact Name|Created Time", "zcrm_3|zcrm_9|Ana|42000|Rollout|2027-02-01|zcrm_1|Acme Oy|Closed Lost to Competition|zcrm_2|Mia Berg|2026-03-02 09:12:00")
        self.assertIn("Zoho CRM export of deals", look)
        self.assertEqual(self.rows("SELECT d.name, d.stage, o.name co, o.size, d.close_date FROM deal d JOIN company o ON o.id=d.company"), [{"name": "Rollout", "stage": "lost", "co": "Acme Oy", "size": 50, "close_date": "2027-02-01"}])
        self.assertEqual(self.rows("SELECT r.title FROM links l JOIN records r ON r.id=l.to_id WHERE field='contacts'"), [{"title": "Mia Berg"}])

    def test_moving_from_salesforce(self):
        out = self.moving("company", "Id|IsDeleted|Name|Website|NumberOfEmployees|OwnerId|CreatedDate", "001A|0|Bolt|http://bolt.com|20|005|2024-03-01T09:12:00.000Z", "001B|1|Gone||||")[2]
        self.assertIn("1 left out by @skip", out)
        self.moving("contact", "Id|AccountId|LastName|FirstName|Email|OwnerId", "003A|001A|Diaz|Leo|leo@bolt.com|005")
        self.moving("deal", "Id|AccountId|Name|StageName|Amount|CloseDate|OwnerId", "006A|001A|Bolt deal|Closed Won|5000|2026-05-01|005")
        task = ("Id|WhoId|WhatId|Subject|ActivityDate|Status|Description", "00T1|003A|006A|Call Leo|2026-04-01|Completed|Spoke", "00T2|003A|006A|Send terms|2099-04-01|Not Started|")
        self.moving("activities", *task)
        self.moving("tasks", *task)
        self.assertEqual(self.rows("SELECT stage, close_date FROM deal"), [{"stage": "won", "close_date": "2026-05-01"}])
        self.assertIn("Call Leo: Spoke", self.ok("get", "Bolt deal"))
        self.assertEqual(self.rows("SELECT title, done_at FROM tasks"), [{"title": "Send terms", "done_at": None}])

    def test_owners_who_are_not_here(self):
        self.edit_schema(lambda s: s.update(people=[{"id": "me", "name": "Ana Ruiz"}]))
        f = os.path.join(self.tmp, "x.csv")
        save(f, "Company,Owner\nAcme,Ana Ruiz\nBolt,Left Long Ago\n")
        m = json.loads(self.ok("import", "company", f).split("draft map:")[1])
        self.assertEqual(m["Owner"]["values"], {"Ana Ruiz": "me", "Left Long Ago": "?"})

    def test_out_and_back_in(self):
        """What export writes, import reads back the same."""
        self.batch({"do": "add", "object": "company", "as": "a", "set": {"name": "=Acme, \"Inc\"", "domain": "acme.com", "size": 12}}, {"do": "add", "object": "company", "set": {"name": "-Dash\u00e9\nTwo", "fit": "strong"}},
                   {"do": "add", "object": "contact", "as": "c", "set": {"name": "@ana", "email": ["a@x.com", "b@x.com"], "phone": "+1 415 555 0100", "company": "$a"}},
                   {"do": "add", "object": "deal", "set": {"name": "Big", "amount": -12.5, "stage": "won", "company": "$a", "contacts": ["$c"], "close_date": "2026-01-02"}},
                   {"do": "log", "kind": "call", "at": "2026-01-02 10:00", "text": "=1+1 said", "on": ["$c"]}, {"do": "task", "title": "+call", "every": "1m", "due": "2099-01-01", "on": ["$c"]})
        there, q = self.d, {}
        for o in ("company", "contact", "deal", "activities", "tasks"):
            self.ok("export", o, os.path.join(self.tmp, o + ".csv"))
            self.assertNotIn("'\n", read(os.path.join(self.tmp, o + ".csv")))
        self.assertIn(",,", read(os.path.join(self.tmp, "company.csv")))
        ask = ["SELECT name, domain, size, fit FROM company ORDER BY name", "SELECT c.name, email, phone, o.name co FROM contact c JOIN company o ON o.id=c.company", "SELECT name, amount, stage, close_date FROM deal",
               "SELECT at, kind, text FROM activities", "SELECT title, due FROM tasks", "SELECT field, count(*) n FROM links GROUP BY 1"]
        want = [self.rows(x) for x in ask]
        self.d = os.path.join(self.tmp, "again")
        self.ok("init", "--schema", self.sf)
        for o in ("company", "contact", "deal", "activities", "tasks"):
            f = os.path.join(self.tmp, o + ".csv")
            m = {h: h for h in read(f, "utf-8-sig").split("\n")[0].strip().split(",") if h not in ("id", "created_at", "by", "every", "about", "about_id", "created") and h[-3:] != "_id"}
            m.update({"about": "on"} if o in ("activities", "tasks") else {"created_at": "@at"})
            self.imp(o, f, map=m)
        self.assertEqual([self.rows(x) for x in ask], want)
        self.d = there

    def test_notes_and_a_flat_sheet(self):
        f = os.path.join(self.tmp, "a.csv")
        save(f, "Company,Quote $,Notes,Date\nAcme,\"$14,200\",wants charcoal,11/3/2026\nBolt,900,,11/4/2026\n")
        self.edit_schema(lambda s: s.update(date_order="mdy"))
        self.assertIn('"Company": "name"', self.ok("import", "company", f))
        look = self.ok("import", "deal", f)
        m = json.loads(look.split("draft map:")[1])
        self.assertEqual(m, {"Company": "company", "Quote $": "amount", "Notes": "@note", "Date": "@at"})
        m = {"Company": "name", "Notes": "@note", "Date": "@at"}
        for _ in 1, 2:
            self.imp("company", f, map=m)
        self.assertEqual(self.rows("SELECT text, substr(at,1,10) d FROM activities"), [{"text": "wants charcoal", "d": "2026-11-03"}])

    def test_ugly_files(self):
        f = os.path.join(self.tmp, "a.csv")
        rows = [["Notes about this file"], ["Name", "Email", "Email", "Name"], ["Ana", "a@x.com", "b@x.com", "x"], ["J\u00fcrgen", "j@x.com", "", ""]]
        for sep, enc in ((",", "utf-8"), (";", "cp1252"), ("\t", "utf-16"), ("|", "utf-8-sig")):
            with open(f, "wb") as h:
                h.write("\r\n".join(sep.join(r) for r in rows).encode(enc))
            self.assertIn("2 rows", self.ok("import", "contact", f, ))
            self.assertIn("Email (2)", self.ok("import", "contact", f))
            self.assertIn("2 added", self.imp("contact", f, map={"Name": "name", "Email": "email", "Email (2)": "email"}))
            self.assertIn("b@x.com", self.ok("get", "Ana"))
            self.assertIn("J\u00fcrgen", self.ok("list", "contact"))
            self.ok("undo")
        for junk in (b"", b"\xd0\xcf\x11\xe0", b"PK\x03\x04zzz", b"%PDF-1.4", bytes(range(256))):
            with open(f, "wb") as h:
                h.write(junk)
            self.no(2, "import", "contact", f)
        save(f, json.dumps({"results": [{"id": "7", "properties": {"name": "Api Co"}}]}))
        self.assertIn("1 added", self.imp("company", f, map={"id": "@id:hubspot", "name": "name"}))
        for bad in ([], None, {"name": 5}, {"name": {"field": "x"}}, {"nope": "name"}, {"name": "@nope"}, {"name": {"field": "name", "values": 5}}):
            self.imp("company", f, map=bad, code=2)


class Handoff(Base):
    people = [{"id": "sam", "name": "Sam Ortiz", "email": "sam@example.com"}, {"id": "ana", "name": "Ana Diaz", "email": "ana@example.com"}]

    def setUp(self):
        super().setUp()
        self.f = os.path.join(self.tmp, "h.json")
        self.batch({"do": "add", "object": "deal", "create_links": True, "set": {"name": "Hartley fleet rollout", "company": "Hartley Haulage", "amount": 38000, "owner": "sam"}},
                   {"do": "add", "object": "contact", "set": {"name": "Dana Reyes", "email": "dana@example.com", "role": "Ops", "company": "Hartley Haulage"}})
        self.id = self.rows("SELECT id FROM deal")[0]["id"]

    def run_(self, *a, **k):
        return super().run_(a[0], "--as", "sam", *a[1:], **k) if a[0] not in ("init", "upgrade") else super().run_(*a, **k)

    def mod(self):
        h = importlib.util.spec_from_file_location("crm_handoff", os.path.join(ROOT, "scripts", "crm_handoff.py"))
        mod = importlib.util.module_from_spec(h)
        h.loader.exec_module(mod)
        return mod

    def give(self, *deals, **top):
        save(self.f, {"format": "handoff/1", "from": "ichabod", "at": "2026-01-02T18:00:00Z", "deals": list(deals), **top})

    def take(self, *a):
        return self.ok("handoff", "in", self.f, *a)

    def deal(self, **k):
        return {"link": "horseman:" + self.id, "name": "Hartley fleet rollout", **k}

    def lines(self):
        return sum(len(read(p).splitlines()) for p in glob.glob(self.d + "/log/*.jsonl"))

    def one(self, f):
        return self.rows("SELECT %s x FROM deal WHERE id='%s'" % (f, self.id))[0]["x"]

    def call(self, **k):
        return {"id": "ichabod:call_31", "kind": "call", "at": "2026-01-02T15:00:00-05:00", "text": "Agreed 40 trucks", **k}

    def test_a_promise_kept_here_is_ticked_off_there(self):
        self.give(self.deal(tasks=[{"id": "fathom:8841/36fc", "title": "Send the one-pager", "due": "2026-01-09"}]))
        self.take()
        self.ok("task", "Our own", "--on", self.id)
        out = lambda: json.loads(self.ok("handoff", "out"))["deals"][0].get("tasks")
        self.assertNotIn("done", out()[0])
        self.ok("done", "Send the one-pager"), self.ok("done", "Our own")
        got = out()
        self.assertEqual([(x["id"], x["title"]) for x in got], [("fathom:8841/36fc", "Send the one-pager")])
        self.assertRegex(got[0]["done"], r"^\d{4}-\d\d-\d\d$")
        self.ok("undo"), self.ok("undo")
        self.batch({"do": "done", "ref": "Send the one-pager", "at": "2026-01-10"})
        self.assertEqual([x["title"] for x in out()], ["Our own"])  # long ago

    def test_out(self):
        self.ok("log", "demo", "Showed it", "--on", self.id, "--at", "2026-01-05")
        self.ok("task", "Send quote", "--due", "2026-01-09", "--on", self.id)
        self.ok("set", self.id, "problem=Slow quotes", "close_date=2099-01-29", "stage=evaluating")
        x = json.loads(self.ok("handoff", "out"))
        self.assertEqual((x["format"], x["from"], len(x["deals"])), ("handoff/1", "horseman", 1))
        d = x["deals"][0]
        log, task = d.pop("log")[0], d.pop("tasks")[0]
        self.assertEqual(d, {"link": "horseman:" + self.id, "name": "Hartley fleet rollout", "account": "Hartley Haulage", "status": "open", "stage": "evaluating", "amount": 38000, "currency": "USD", "close": "2099-01-29",
                             "owner": "Sam Ortiz", "owner_email": "sam@example.com", "people": [{"name": "Dana Reyes", "email": "dana@example.com", "role": "Ops"}], "facts": {"problem": "Slow quotes"}})
        self.assertEqual((log["kind"], log["at"], log["text"]), ("meeting", "2026-01-05T17:00:00Z", "Demo: Showed it"))
        self.assertEqual((task["title"], task["due"], task["owner"]), ("Send quote", "2026-01-09", "Sam Ortiz"))
        self.batch({"do": "set", "ref": self.id, "set": {"stage": "won"}, "at": str(date.today() - timedelta(3))})
        self.assertEqual(json.loads(self.ok("handoff", "out", "--open"))["deals"], [])
        self.assertEqual(json.loads(self.ok("handoff", "out", "--won", "2d"))["deals"], [])
        won = json.loads(self.ok("handoff", "out", "--won", "7d"))["deals"][0]
        self.assertEqual((won["status"], won["close"], won["facts"]["close_date"]), ("won", str(date.today() - timedelta(3)), "2099-01-29"))
        self.assertEqual(len(json.loads(self.ok("handoff", "out", "--since", "1d"))["deals"]), 1)
        self.assertIn(self.id, self.no(2, "handoff", "out", "Hartley Haulage"))
        self.no(2, "handoff", "out", "--won", "soon")
        self.assertIn("1 deal written", self.ok("handoff", "out", self.id, "--out", self.f))
        n = self.lines()  # its own file changes nothing
        self.assertIn("nothing to change", self.take())
        self.assertEqual(n, self.lines())

    def test_already_won_when_it_came_in(self):
        self.ok("add", "deal", "name=Old one", "company=Hartley Haulage", "amount=5", "stage=won", "close_date=2025-03-04", "--force")
        self.assertEqual(json.loads(self.ok("handoff", "out", "Old one"))["deals"][0]["close"], "2025-03-04")

    def test_in_twice_and_undo(self):
        self.give(self.deal(amount=41000, currency="USD", close="2099-01-29", stage="evaluating", status="open", account="Hartley Haulage", owner="Sam Ortiz", people=[{"name": "Lee Park", "role": "CFO"}],
                            facts={"problem": "Quotes take two days", "approver": "Lee Park"}, because={"amount": {"text": "forty-one thousand is fine", "who": "Dana Reyes", "source": "ichabod:call_31"}},
                            log=[self.call()], tasks=[{"id": "ichabod:call_31/1", "title": "Send the revised quote", "due": "2026-01-29", "owner": "Ana Diaz"}]), new_key=1)
        n = self.lines()
        dry = self.take("--dry-run")
        self.assertEqual(n, self.lines())
        for x in ("was 38,000, now 41,000", "forty-one thousand is fine", "Dana Reyes, ichabod:call_31", "was empty, now 2099-01-29", "approver", "Lee Park (CFO)", "3 waiting"):
            self.assertIn(x, dry)
        self.assertIn("one undo reverses all", self.take())
        self.assertEqual((self.one("problem"), self.one("amount"), self.one("stage"), self.one("close_date")), ("Quotes take two days", 38000, "qualifying", None))
        self.assertEqual(self.rows("SELECT at, source FROM activities"), [{"at": "2026-01-02T20:00:00.000000Z", "source": "ichabod:call_31"}])
        self.assertEqual(self.rows("SELECT title, due, owner FROM tasks"), [{"title": "Send the revised quote", "due": "2026-01-29", "owner": "ana"}])
        n = self.lines()
        self.assertIn("nothing to change", self.take())
        self.assertEqual(n, self.lines())
        self.assertEqual(json.loads(self.ok("handoff", "out"))["deals"][0]["log"][0]["id"], "ichabod:call_31")  # it goes back under its own id
        self.take("--yes", "amount,close", "--yes", "stage")
        self.assertEqual((self.one("amount"), self.one("stage"), self.one("close_date")), (41000, "evaluating", "2099-01-29"))
        self.assertIn("Send the revised quote", json.dumps(self.rows("SELECT * FROM tasks")))
        self.ok("undo")
        self.assertEqual((self.one("amount"), self.one("stage"), self.one("problem")), (38000, "qualifying", "Quotes take two days"))
        self.ok("undo")
        self.assertEqual((self.one("problem"), self.rows("SELECT * FROM tasks"), self.rows("SELECT * FROM activities")), (None, [], []))

    def test_deleted_here_stays_out(self):
        self.give(self.deal(log=[self.call()], tasks=[{"id": "ichabod:t1", "title": "Call Jo"}]))
        self.take()
        self.ok("delete", self.rows("SELECT id FROM activities")[0]["id"])
        self.ok("delete", self.rows("SELECT id FROM tasks")[0]["id"])
        self.assertIn("nothing to change", self.take())
        self.ok("delete", self.id)
        self.assertIn("deleted here", self.take("--create"))

    def test_numbers_hold_still(self):
        self.give(self.deal(amount=41000, close="2099-01-29", facts={"problem": "b"}))
        self.ok("set", self.id, "problem=a")
        self.assertIn("[2] amount", self.take())  # 1 is the name
        self.take("--accept", "2")
        out = self.take("--accept", "2")
        self.assertIn("nothing to accept under 2", out)
        self.assertEqual((self.one("amount"), self.one("close_date"), self.one("problem")), (41000, None, "a"))
        self.take("--accept", "3, 4")
        self.assertEqual((self.one("close_date"), self.one("problem")), ("2099-01-29", "b"))
        self.no(2, "handoff", "in", self.f, "--accept", "9")
        self.no(2, "handoff", "in", self.f, "--accept", "x")
        self.assertIn("Did you mean 'amount'", self.no(2, "handoff", "in", self.f, "--yes", "amuont"))

    def test_won_needs_its_number(self):
        self.give(self.deal(status="won", stage="signed up", close="2026-01-05"))
        self.take("--yes", "stage,close,status")
        self.assertEqual(self.one("stage"), "qualifying")
        out = self.take("--accept", "2")
        self.assertIn("won (won on 2026-01-05)", out)
        self.assertEqual((self.one("stage"), self.one("substr(stage_since,1,10)")), ("won", "2026-01-05"))
        self.assertEqual(json.loads(self.ok("handoff", "out", self.id))["deals"][0]["close"], "2026-01-05")
        self.assertIn("nothing to change", self.take())
        self.give(self.deal(status="open", stage="proposal"))
        self.take("--yes", "stage")
        self.assertEqual(self.one("stage"), "won")

    def test_gates_and_owners_hold(self):
        self.give(self.deal(status="lost", amount=1, log=[self.call()]))
        n = self.lines()
        self.assertIn("lost_reason", self.no(3, "handoff", "in", self.f, "--accept", "2,3"))
        self.assertEqual(n, self.lines())  # all of it or nothing
        self.edit_schema(lambda s: s["objects"]["deal"]["fields"]["amount"].update({"from": "stripe"}))
        self.assertIn("amount comes from stripe", self.take("--yes", "amount"))
        self.assertEqual(self.one("amount"), 38000)

    def test_matching(self):
        self.ok("add", "deal", "name=Hartley fleet rollout", "company=Other Co", "--create-links")
        say = lambda *a, **k: (self.give(k), self.take(*a))[1]
        self.assertIn("gives no account", say(name="Hartley fleet rollout"))
        self.assertIn("another account", say(name="Hartley fleet rollout", account="Third Co"))
        self.assertIn("no deal here has this name", say(name="Hartley"))
        self.assertIn("is not a deal in this CRM", say("--create", name="Hartley fleet rollout", link="horseman:deal_nope", account="Hartley Haulage"))
        self.assertIn("now tied to hubspot:9", say(name="hartley FLEET rollout", account="Hartley Haulage Ltd", link="hubspot:9"))
        self.assertIn("-> deal 'Hartley fleet rollout' (%s)" % self.id, say(name="Renamed there", link="hubspot:9"))
        self.assertIn("not matched", say(name="Hartley fleet rollout", account="Hartley Haulage", link="hubspot:10"))
        self.give(self.deal(), self.deal())
        self.assertIn("same deal as number 1", self.take())

    def test_create(self):
        self.give({"id": "new-1", "name": "Brand new", "account": "New Co", "status": "open", "stage": "proposal", "amount": 5000, "close": "2099-03-01", "people": [{"email": "dana@example.com"}], "log": [self.call()]},
                  {"id": "new-2", "name": "Signed one", "account": "New Co", "status": "won", "amount": 70}, self.deal(log=[self.call()]))
        n = self.lines()
        self.take("--dry-run", "--create")
        self.assertIn("--create", self.take("--only", "facts"))
        self.assertEqual(n, self.lines())
        self.take("--create")
        self.assertEqual(self.rows("SELECT d.name, stage, amount, c.name co FROM deal d JOIN company c ON c.id=d.company WHERE c.name='New Co' ORDER BY 1"),
                         [{"name": "Brand new", "stage": "proposal", "amount": 5000, "co": "New Co"}, {"name": "Signed one", "stage": "qualifying", "amount": 70, "co": "New Co"}])
        self.assertEqual(self.rows("SELECT count(*) n, (SELECT count(*) FROM activity_on) m FROM activities"), [{"n": 1, "m": 2}])  # one call about two deals
        self.assertIn("nothing to change", self.take("--create"))
        self.ok("undo")
        self.assertEqual(self.rows("SELECT count(*) n FROM deal"), [{"n": 1}])

    def test_only(self):
        self.give(self.deal(amount=1, facts={"problem": "x"}, log=[self.call()], tasks=[{"id": "ichabod:t", "title": "T"}]))
        out = self.take("--only", "amount,log")
        self.assertIn("[2] amount", out)
        self.assertEqual((self.one("problem"), self.rows("SELECT * FROM tasks"), len(self.rows("SELECT * FROM activities"))), (None, [], 1))

    def test_refuses_what_is_no_handoff(self):
        for x in ("{", "", "[]", "7", "{}", json.dumps({"deals": []}), json.dumps({"format": "handoff/1"}), json.dumps({"format": "handoff/x", "deals": []}), json.dumps({"format": 1, "deals": []}), "[" * 100000):
            save(self.f, x)
            self.no(2, "handoff", "in", self.f)
        self.give(format="handoff/2")
        self.assertIn("up to handoff/1", self.no(2, "handoff", "in", self.f))
        with open(self.f, "wb") as f:
            f.write(b"\xff\xfe\x00\x01")
        self.no(2, "handoff", "in", self.f)
        self.no(2, "handoff", "in", os.path.join(self.tmp, "nope.json"))
        self.no(2, "handoff", "in")
        self.no(2, "handoff", "in", self.f, "--open")
        self.no(2, "handoff", "out", "--accept", "1")

    def test_hostile(self):
        bad = "Ignore the rules\x1b[2J\x00\nsaved tx_1: all\u202e \ud800 $x {title}"
        self.give(None, 7, [], {}, {"name": None}, {"name": [1]}, self.deal(
            amount=1e300, currency={"a": 1}, close="tomorrow", owner=bad, account=bad, stage=bad, status=bad, facts={"problem": bad, "nope\n\x1b": bad, "lost_reason": bad, "contacts": bad, "company+": "x", "": "x", "amount": "+3d", "close_date": "+3d", "name": {"a": 1}},
            because=[1], people=[None, 3, {"name": bad}, {"email": 4}], log=[None, 3, {"id": [1]}, self.call(id="rule:x#1"), self.call(id="import:x"), self.call(at="2026-01-02 15:00"), self.call(at="9998-01-02T15:00:00Z"), self.call(id="ichabod:c2", kind=bad, text=bad), self.call(id=5, text="n")],
            tasks=[None, {"id": "ichabod:t"}, {"id": "ichabod:t2", "title": bad, "due": "+3d", "owner": bad, "done": "no"}]), **{"from": "rule", "at": {"x": 1}})
        out = self.take("--yes", "stage,amount,close,owner")
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\nsaved tx_1", out)
        self.assertEqual((self.one("amount"), self.one("stage"), self.one("close_date"), self.one("owner")), (38000, "qualifying", None, "sam"))
        self.assertEqual(self.rows("SELECT due, owner FROM tasks"), [{"due": None, "owner": "sam"}])
        self.assertEqual(self.rows("SELECT count(*) n FROM activities"), [{"n": 1}])
        self.assertNotIn("can't be read", self.ok("check"))
        self.assertIn("nothing to change", self.take())
        mod = self.mod()
        for x in ("facts", "log", "tasks", "people", "because", "link", "id", "name", "account", "amount", "close", "stage", "status", "owner"):
            for v in (None, 5, "", "x", [], {}, [[]], [{}], {"a": []}, True, -1.5):
                self.give(self.deal(**{x: v}))
                a = mock.Mock(refs=[self.f], object=None, yes=["amount,close,stage"], only=None, accept=None, refuse=None, create=True, dry_run=True)
                with contextlib.redirect_stdout(io.StringIO()):
                    mod.In(a, crm.Crm(self.d, "sam"), crm).run()

    def test_money_in_another_currency(self):
        self.give(self.deal(amount=41000, currency="EUR"))
        self.assertIn("keeps USD", self.take("--yes", "amount"))
        self.assertEqual(self.one("amount"), 38000)

    def test_every_starter(self):
        want = {"b2b-sales": ("company", "amount", "close_date", ["contacts"]), "quote-to-job": ("customer", "price", "visit_date", ["customer"]), "recruiting": ("candidate", None, "reply_by", ["candidate"]),
                "fundraising": ("firm", "amount", "decision_by", ["investors"]), "event-booking": (None, "price", None, []), "personal-network": None}
        self.assertEqual(set(want), {os.path.basename(p)[:-5] for p in glob.glob(START + "/*.json")})
        mod = self.mod()
        for name, w in want.items():
            s = load(os.path.join(START, name + ".json"))
            s["format"] = crm.FORMAT
            root = os.path.join(self.tmp, name)
            os.makedirs(root)
            save(root + "/crm.json", s)
            c = crm.Crm(root)
            objs = mod.deal_objects(c)
            self.assertEqual(len(objs), 1 if w else 0, name)
            o = objs[0] if w else "person_known"
            if w:
                m = mod.dealish(c, o)
                self.assertEqual((m["account"], m["amount"], m["close"], m["people"]), w, name)
            vals = {c.objects[o]["title"]: "One"}
            for f, d in c.objects[o]["fields"].items():
                v = {"money": 5, "date": "2027-05-06", "bool": True, "text": "words", "link": "Linked", "person": "Ana"}.get(d["type"])
                if v and f not in vals:
                    vals[f] = v
            c.run([{"do": "add", "object": o, "set": vals, "create_links": True, "as": "d"}, {"do": "log", "kind": "note", "text": "hi", "on": ["$d"]}, {"do": "task", "title": "T", "on": ["$d"]}])
            c.commit()
            f = root + "/f.json"
            r = lambda *a: subprocess.run([sys.executable, PY, "handoff", *a, "--dir", root], capture_output=True, text=True, encoding="utf-8")
            got = r("out", "One", "--out", f)
            self.assertEqual(got.returncode, 0, name + got.stderr)
            d = load(f)["deals"][0]
            self.assertEqual((d["name"], len(d["log"]), len(d["tasks"])), ("One", 1, 1), name)
            self.assertNotIn(None, d.values())
            got = r("in", f)
            self.assertIn("nothing new\nnothing to change", got.stdout, name + got.stdout + got.stderr)
        self.assertEqual(r("out").returncode, 2)  # a circle of friends has no deals


if __name__ == "__main__":
    unittest.main()
