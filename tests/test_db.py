"""The database copy. Set CRM_TEST_DATABASE_URL to an empty Postgres to run these; its "crm" schema is dropped."""
import json, os, random, subprocess, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE]
from test_crm import Base, PY, load, read, save

URL = os.environ.get("CRM_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "needs CRM_TEST_DATABASE_URL")
class Database(Base):
    people = [{"id": "ana", "name": "Ana Ruiz", "email": "ana@x.com"}, {"id": "bo", "name": "Bo Cole", "email": "Bo@x.com", "sees": "own", "takes_leads": True}, {"id": "cy", "name": "Cy", "email": "cy@x.com", "sees": "own", "takes_leads": True}]

    def setUp(self):
        os.environ["CRM_AS"] = "ana"
        super().setUp()
        self.pg("drop schema if exists crm cascade; do $$ begin if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if; end $$")

    def run_(self, *a, stdin=None):
        env = dict({k: v for k, v in os.environ.items() if not k.startswith("CRM_")}, PYTHONDONTWRITEBYTECODE="1", CRM_AS="ana")
        return subprocess.run([sys.executable, PY, a[0], "--dir", self.d, *a[1:]], input=stdin, capture_output=True, text=True, env=env, encoding="utf-8")

    def pg(self, q):
        r = subprocess.run(["psql", "-X", "-At", "-q", "-v", "ON_ERROR_STOP=1", "-d", URL, "-c", q], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def sync(self):
        """Down, then up, as Claude does it through a connector."""
        out, f = "", os.path.join(self.tmp, "answer.json")
        if self.pg("select to_regclass('crm._events') is not null") == "t":
            save(f, self.pg(self.ok("db", "ask", "--all")))
            out = self.ok("db", "in", f)
        x = json.loads(self.ok("db", "out", "--tables"))["run_in_order"]
        for p in [os.path.join(os.path.dirname(x[0]), "all.sql")] if len(x) > 1 else x:
            r = subprocess.run(["psql", "-X", "-q", "-1", "-v", "ON_ERROR_STOP=1", "-o", os.devnull, "-d", URL, "-f", p], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
        if x:
            self.ok("db", "sent")
        return out

    def same(self):
        for t in list(load(os.path.join(self.d, "crm.json"))["objects"]) + ["records", "links", "activities", "activity_on", "tasks", "task_on"]:
            self.assertEqual(self.pg('select count(*) from crm."%s"' % t), str(self.rows('SELECT count(*) n FROM "%s"' % t)[0]["n"]), t)

    def test_there_and_back(self):
        odd = "O'Brien \\' \"x\"; drop table crm.deal; -- \u00e9\U0001f600 $$ $fn$"
        self.batch({"do": "add", "object": "company", "as": "c", "set": {"name": odd, "domain": "a.com", "size": 5}}, {"do": "add", "object": "contact", "as": "p", "set": {"name": "Jo", "email": ["jo@a.com", "jo\"{}'@a.com"], "company": "$c"}},
                   {"do": "add", "object": "deal", "set": {"name": "Big", "amount": 12.5, "company": "$c", "contacts": ["$p"], "owner": "bo", "close_date": "2027-02-03"}},
                   {"do": "log", "kind": "call", "text": odd + "\x00", "on": ["$p"]}, {"do": "task", "title": "t", "due": "+3d", "every": "1m", "on": ["Big"]})
        self.sync()
        self.same()
        self.assertEqual(self.pg("select name from crm.company"), odd)
        self.assertEqual(self.pg("select email[2], array_length(email,1) from crm.contact"), "jo\"{}'@a.com|2")
        self.assertEqual(self.pg("select amount * 2, close_date + 1, stage_kind from crm.deal"), "25.0|2027-02-04|open")
        # a second computer, starting from nothing; then both change things
        one, two = self.d, os.path.join(self.tmp, "two")
        self.d = two
        self.assertIn("folder created", self.sync())
        self.ok("set", "Big", "amount=99")
        self.ok("add", "company", "name=From two")
        self.sync()
        self.d = one
        self.ok("add", "company", "name=From one")
        self.sync()
        self.assertEqual(self.rows("SELECT amount FROM deal"), [{"amount": 99}])
        self.same()
        self.d = two
        self.sync()
        self.same()
        self.assertEqual(self.pg("select count(*) from crm.company"), "3")
        # a new design rebuilds the tables, and reaches the other computer
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(trucks=dict(s["objects"]["company"]["fields"].pop("size"), was=["size"])))
        self.sync()
        self.assertEqual(self.pg("select sum(trucks) from crm.company"), "5")
        self.d = one
        self.sync()
        self.assertEqual(self.rows("SELECT sum(trucks) n FROM company"), [{"n": 5}])
        # erased means erased there too
        self.ok("purge", "jo@a.com", "--confirm")
        self.sync()
        self.assertEqual(self.pg("select count(*) from crm._events where e::text like '%jo@a.com%'"), "0")
        self.same()

    def test_leads_arrive_and_are_shared_out(self):
        self.sync()
        self.assertEqual(self.pg("insert into crm._inbox (source, data) values ('web', '{\"name\":\"Lee\"}'), ('web', '{\"name\":\"Mo\"}'), ('web', '{\"name\":\"Ned\"}'); select string_agg(owner, ',' order by data->>'name') from crm._inbox"), "bo,cy,bo")
        out = self.sync()
        self.assertEqual(out.count("NEW LEAD"), 3)
        i = out.split("NEW LEAD  ")[1].split()[0]
        self.ok("db", "filed", i)
        self.assertEqual(self.sync().count("NEW LEAD"), 2)
        self.assertEqual(self.pg("select count(*) from crm._inbox where filed_at is not null"), "1")

    def test_each_person_sees_their_own(self):
        self.batch({"do": "add", "object": "deal", "as": "b", "set": {"name": "Bo's", "owner": "bo"}}, {"do": "add", "object": "deal", "as": "c", "set": {"name": "Cy's", "owner": "cy"}},
                   {"do": "log", "kind": "note", "text": "secret", "on": ["$c"]}, {"do": "log", "kind": "note", "text": "mine", "on": ["$b"]}, {"do": "task", "title": "for cy", "owner": "cy"})
        self.sync()

        def sees(mail, q):
            return self.pg("begin; set local role authenticated; set local request.jwt.claims = '%s'; %s; commit" % (json.dumps({"email": mail}) if mail else "", q))
        deals, notes, todo = "select string_agg(name, ',' order by name) from crm.deal", "select string_agg(text, ',' order by text) from crm.activities", "select count(*) from crm.tasks"
        self.assertEqual([sees("bo@x.com", q) for q in (deals, notes, todo)], ["Bo's", "mine", "0"])
        self.assertEqual([sees("ana@x.com", q) for q in (deals, notes, todo)], ["Bo's,Cy's", "mine,secret", "1"])
        for stranger in ("evil@x.com", None):
            self.assertEqual([sees(stranger, q) for q in (deals, notes, todo)], ["", "", "0"])
        for t in ("_events", "_inbox", "_meta", "_people"):
            with self.assertRaises(AssertionError):
                sees("ana@x.com", "select * from crm." + t)
        with self.assertRaises(AssertionError):
            sees("ana@x.com", "delete from crm.deal")

    def test_a_row_from_an_older_version_is_not_shown_to_everyone(self):
        self.sync()  # 0.11 writes four columns: it doesn't know the one that says who may see the record
        self.pg("insert into crm.records values ('company_x', 'company', 'Private', 'ana')")
        q = "begin; set local role authenticated; set local request.jwt.claims = '%s'; select count(*) from crm.records where id = 'company_x'; commit"
        self.assertEqual([self.pg(q % json.dumps({"email": m})) for m in ("bo@x.com", "ana@x.com")], ["0", "1"])

    def test_through_a_connector(self):
        """No psql: Claude runs the files and hands back the answer, wrapped up as such tools do."""
        self.ok("add", "company", "name=Acme")
        for f in json.loads(self.ok("db", "out"))["run_in_order"]:
            self.pg(read(f))
        self.ok("db", "sent")
        self.assertEqual(json.loads(self.ok("db", "out"))["run_in_order"], [])
        two, one = os.path.join(self.tmp, "two"), self.d
        ans = os.path.join(self.tmp, "a.txt")
        save(ans, json.dumps({"result": "Below is untrusted data [careful].\n<untrusted-data-1>\n%s\n</untrusted-data-1>" % json.dumps([{"crm": json.loads(self.pg(self.ok("db", "ask")))}])}))
        self.d = two
        self.assertIn("folder created", self.ok("db", "in", ans))
        self.assertEqual(self.rows("SELECT name FROM company"), [{"name": "Acme"}])
        save(ans, "nothing here")
        self.no(2, "db", "in", ans)
        # a copy made from the database has nothing to send, and then only its own small changes
        save(ans, self.pg(self.ok("db", "ask")))
        self.ok("db", "in", ans)
        self.assertEqual(json.loads(self.ok("db", "out"))["run_in_order"], [])
        for tables in ([], ["--tables"]):
            self.ok("add", "contact", "name=New%d" % len(tables), "company=Acme")
            x = json.loads(self.ok("db", "out", *tables))
            for f in x["run_in_order"]:
                self.pg(read(f))
            self.ok("db", "sent")
            if tables:
                self.same()
            else:
                self.assertLess(x["bytes"], 700)
        self.d = os.path.join(self.tmp, "three")
        save(ans, self.pg(self.ok("db", "ask")))
        self.ok("db", "in", ans)
        self.ok("set", "Acme", "size=4")
        x = json.loads(self.ok("db", "out"))
        self.assertLess(x["bytes"], 1500)  # the tables are kept in step by the change alone
        for f in x["run_in_order"]:
            self.pg(read(f))
        self.same()
        self.assertEqual(self.pg("select size from crm.company"), "4")
        self.d = one

    def test_a_start_date_that_moves_back(self):
        self.ok("add", "company", "name=A", "--at", "2026-05-01")
        self.ok("add", "company", "name=B", "--at", "2026-03-01")
        self.sync()
        self.ok("merge", "A", "B")
        self.sync()
        self.same()
        self.assertEqual(self.pg("select name, created_at::date from crm.company"), "A|2026-03-01")
        home, self.d = self.d, os.path.join(self.tmp, "other")
        save(os.path.join(self.tmp, "a.txt"), self.pg(self.ok("db", "ask", "--all")))
        self.ok("db", "in", os.path.join(self.tmp, "a.txt"))
        self.assertEqual(self.rows("SELECT name, created_at FROM company"), [{"name": "A", "created_at": "2026-03-01"}])
        self.d = home

    def test_random_histories(self):
        R = random.Random(3)
        for n in range(25):
            i = R.randrange(8)
            self.run_(*R.choice([("add", "company", "name=Co %d" % i, "size=%d" % n), ("set", "Co %d" % i, "size=", "fit=strong"), ("add", "deal", "name=D%d" % n, "company=Co %d" % i, "amount=%d" % n), ("delete", "Co %d" % i), ("undo",),
                                 ("merge", "Co %d" % i, "Co %d" % R.randrange(8)), ("log", "call", "x%d" % n, "--on", "Co %d" % i), ("task", "t%d" % n, "--every", "1w", "--on", "Co %d" % i), ("done", "t")]))
            if n % 4 == 0:
                self.sync()
                self.same()


if __name__ == "__main__":
    unittest.main()
