"""Run: python3 -m unittest discover -s tests"""
import glob, importlib.util, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
        shutil.rmtree(self.tmp)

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
        self.assertEqual((p["open_value"], p["weighted_value"], p["win_rate"]), (48000, 4800, 0))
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


class Import(Base):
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
        self.assertEqual(set(os.listdir(self.d)) - {".lock"}, {"crm.json", "CRM.md", "AGENTS.md", "crm.py", "crm_views.py", "crm_cloud.py", "crm_inbox.py", "crm_look.css", "log", "views", "plays", ".gitattributes", ".gitignore"})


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
                            ("email", "Mailto:A@B.io", "a@b.io"), ("bool", "Yes", True), ("date", "Mar 4, 2027", "2027-03-04"), ("date", "25/12/2026", "2026-12-25")]:
            self.assertEqual(self.c.coerce_one({"type": ty}, i), want, i)
        for ty, i in [("money", "abc"), ("money", "nan"), ("email", "nope"), ("phone", "12"), ("url", "javascript:alert(1)"), ("date", "2026-02-31"), ("number", True)]:
            with self.assertRaises(ValueError, msg=i):
                self.c.coerce_one({"type": ty}, i)


if __name__ == "__main__":
    unittest.main()
