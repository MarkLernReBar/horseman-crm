"""The unattended run, the first read of a mailbox and the handoff: what must hold when nobody is watching."""
import contextlib, datetime as D, glob, io, json, os, re, shutil, subprocess, sys, tempfile, unittest
from datetime import date, timedelta
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "plugin", "scripts")]
import test_crm
from test_crm import Base, PY, crm, read, save

sys.modules.setdefault("crm", crm)  # the parts of the script are handed its own module
WHEN = [None]


class Clock(D.datetime):
    @classmethod
    def now(cls, tz=None):
        return WHEN[0].astimezone(tz) if tz else WHEN[0].replace(tzinfo=None)


class Runs(Base):
    """In one process, with the clock set by hand, so a week takes a second."""
    people = [{"id": "ana", "name": "Ana Ruiz"}, {"id": "sam", "name": "Sam Okafor"}]

    def setUp(self):
        super().setUp()
        self.addCleanup(mock.patch.stopall)
        self.R = crm.part("run")
        mock.patch.object(crm, "datetime", Clock).start()
        mock.patch.object(self.R, "datetime", Clock).start()
        self.root = self.d
        self.at("01-28 17:00")
        self.do(dict(do="add", object="company", set={"name": "Hartley", "domain": "hartley.example"}), dict(do="add", object="contact", set={"name": "Dana Reyes", "email": "dana@hartley.example", "company": "hartley.example"}),
                dict(do="add", object="deal", set={"name": "Hartley rollout", "company": "hartley.example", "contacts": ["dana@hartley.example"], "amount": 40000}), src=None)

    def at(self, t):
        WHEN[0] = D.datetime.fromisoformat("2027-%s:00-05:00" % t)

    def go(self, *a, who="ana", code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            got = crm.main([a[0], "--dir", self.root, "--as", who, *a[1:]])
        self.assertEqual(got, code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def do(self, *ops, src=None, **k):
        p = os.path.join(self.tmp, "b.json")
        save(p, [dict(o, source=src) if src else o for o in ops])
        return self.go("batch", p, **k)

    def call(self, id, at, *more, text="They talked.", on=("dana@hartley.example", "Hartley rollout"), kind="call", **k):
        return self.do(dict(do="log", kind=kind, at="2027-%s:00-05:00" % at, on=list(on), text=text), *more, src=id, **k)

    def since(self, k):
        return re.search(r"^  %s +since (\S+)" % k, self.go("run"), re.M)[1]

    def test_cursors_are_each_sources_own(self):
        self.at("02-01 06:30")
        self.go("run", "start")
        self.assertIn("read before: the last 7 days", self.go("run"))
        self.go("run", "step", "calls"), self.go("run", "step", "mail", "--failed", "503"), self.go("run", "step", "granola", "--cursor", "2027-01-30T10:00:00Z")
        self.assertIn("FAILED mail: 503", self.go("run", "end"))
        self.at("02-01 12:00")
        self.go("log", "call", "By hand", "--on", "Hartley rollout", "--source", "call with Ted")  # neither a note by hand
        self.go("run", "start", who="sam"), self.go("run", "step", "mail", who="sam"), self.go("run", "end", who="sam")  # nor a colleague moves mine
        self.at("02-02 06:30")
        self.assertEqual((self.since("calls"), self.since("mail"), self.since("granola")), ("2027-01-31T11:30:00Z", "2027-01-26T11:30:00Z", "2027-01-29T10:00:00Z"))
        self.go("run", "step", "calendar", "--cursor", "2027-03-01T00:00:00Z")
        self.assertEqual(self.since("calendar"), "2027-02-01T11:30:00Z")  # a time to come is no time read

    def test_what_was_read_and_dropped_is_not_raised_again(self):
        self.at("02-01 06:30")
        self.assertNotIn("then: run start", self.go("run", "start"))  # a plain folder has nowhere to send it
        self.call("gmail:m2", "01-31 10:00", kind="email")
        self.do(dict(do="set", ref="Hartley rollout", set={"amount": 41000}), src="gmail:m1")
        self.go("run", "ask", "Which Chris?", "--source", "recorder:r2")
        self.assertIn("Questions open so far: 1", self.go("run"))
        self.go("run", "drop", "gmail:spam", "gmail:pie")
        self.go("run", "drop", "not an id", code=2)
        want = {"gmail:m2": "filed", "gmail:m1": "filed", "gmail:spam": "dropped", "gmail:pie": "dropped", "recorder:r2": "asked", "gmail:m9": "new"}
        got = {x.split()[1]: x.split()[0] for x in self.go("run", "new", *want).splitlines()}
        self.assertEqual(got, want)
        self.assertIn("new ", self.go("run", "new", "gmail:spam", who="sam"))  # each reads their own mail
        self.go("undo", [t for t, x in crm.Crm(self.root, "ana").txs.items() if x["events"][0].get("src") == "gmail:m1"][0])
        self.assertIn("removed", self.go("run", "new", "gmail:m1"))

    def test_one_run_at_a_time_and_after_a_crash(self):
        self.at("02-02 06:30")
        mine = re.search(r"tx_\w+", self.go("run", "start"))[0]
        self.assertIn("yours", self.go("run", "start", mine))
        self.assertIn("still at work", self.go("run", "start", code=3))
        self.go("run", "start", who="sam")  # someone else's is another matter
        self.call("recorder:1", "02-01 10:00", dict(do="set", ref="Hartley rollout", set={"stage": "evaluating", "amount": 48000, "problem": "Paper"}), dict(do="task", title="Send it", on=["Hartley rollout"]))
        self.go("run", "step", "calls"), self.go("run", "play", "after-proposal", "Hartley rollout")
        self.at("02-02 07:30")
        out = self.go("run", "start")
        for x in ("broke off. Done: calls", "after-proposal on Hartley rollout", "That was today"):
            self.assertIn(x, out)
        self.assertIn("already run", self.go("run", "play", "after-proposal", "Hartley rollout", code=3))
        self.assertIn("moved since the last run: 'Hartley rollout' to evaluating", self.go("run"))
        self.go("set", "Hartley rollout", "owner=sam")  # a hand at work meanwhile
        out = self.go("run", "end")
        for x in ("Also covers 2027-02-02 06:30", "call 1", "from recorder 1", "amount 40,000 -> 48,000", "stage qualifying -> evaluating", "Send it", "Not counted: 1"):
            self.assertIn(x, out)
        self.assertEqual(out, self.go("run", "end").split("\n", 1)[1])  # a lost report can be had again
        self.assertIn("is over", self.go("run", "start", code=3))
        self.go("undo", re.search(r"undo (tx_\w+)", out)[1])
        self.assertEqual(self.go("sql", "SELECT amount, stage FROM deal").split()[-2:], ["40000", "qualifying"])
        self.assertNotIn("moved since", self.go("run"))

    def test_a_quiet_run_is_told_later(self):
        self.at("02-02 10:00")
        self.go("run", "start"), self.call("recorder:1", "02-02 09:00"), self.go("run", "ask", "Who is Lee?", "--source", "recorder:1"), self.go("run", "end", "--quiet")
        self.at("02-03 06:30")
        self.go("run", "start")
        out = self.go("run", "end")
        self.assertIn("call 1", out)
        self.assertIn("1. Who is Lee?", out)

    def test_undo_and_recent_pass_over_the_notes(self):
        self.at("02-02 06:30")
        self.go("set", "Hartley rollout", "amount=1"), self.go("run", "start"), self.go("run", "step", "mail")
        self.assertNotIn("later runs", self.go("recent"))
        self.assertNotIn("memory", self.go("synced"))
        self.go("undo")
        self.assertIn("40000", self.go("sql", "SELECT amount FROM deal"))

    def test_questions(self):
        self.at("02-02 06:30")
        self.go("run", "start")
        self.go("run", "ask", "Harbor or Kestrel? Not logged.", "--source", "recorder:4", "--unfiled")
        self.assertIn("already asked, as number 1", self.go("run", "ask", "Which Chris Lee was it?", "--source", "recorder:4", "--unfiled"))
        self.go("run", "ask", "Change Dana's title?", "--on", "dana@hartley.example", "--source", "gmail:1"), self.go("run", "ask", "Mark it won?", "--on", "Hartley rollout", "--source", "recorder:5")
        self.call("recorder:5", "02-01 10:00")
        self.assertEqual([x.split()[0] for x in self.go("run", "new", "recorder:4", "recorder:5", "recorder:6").splitlines()], ["asked", "filed", "new"])
        self.assertIn("3. Mark it won?", self.go("run", "end"))
        self.go("run", "answer", "3", "not yet")
        for day, asked, open_ in (("02-03", (), 2), ("02-09", (1, 2), 2), ("02-16", (), 1), ("02-28", (), 1)):
            self.at(day + " 06:30")
            self.go("run", "start")
            self.assertEqual(self.go("run").partition("Waiting for an answer: ")[2][:1], str(open_), day)
            out = self.go("run", "end")
            self.assertEqual([i for i in (1, 2, 3) if "  %d. " % i in out], list(asked), day)
        self.assertIn("NOT FILED", self.go("run"))  # a call is never forgotten
        self.call("recorder:4", "02-01 09:30")
        self.assertNotIn("Waiting", self.go("run"))
        self.go("purge", "dana@hartley.example", "--confirm")
        self.assertNotIn("Dana", "".join(read(p) for p in glob.glob(self.d + "/log/*")))

    def test_an_older_call_and_a_meeting_from_two_places(self):
        self.at("02-02 12:00")
        self.go("set", "Hartley rollout", "amount=32000")
        self.at("02-03 06:30")
        self.go("run", "start")
        self.call("gcal:e1", "02-01 13:05", kind="meeting", text="Hartley, on the calendar.")
        self.call("recorder:5", "02-01 13:00", dict(do="set", ref="Hartley rollout", set={"amount": 30000}, at="2027-02-01T13:00:00-05:00"))
        out = self.go("run", "end")
        self.assertRegex(out, r"'Hartley rollout' amount: ana set it to 32,000 on 2027-02-02 12:00, after what recorder:5 says happened. It is now 30,000. Unless they agreed: undo tx_")
        self.assertIn("one meeting, logged twice", out)

    def test_a_damaged_log(self):
        with open(self.d + "/log/ana.jsonl", "a") as f:
            f.write('{"t":"2027-02-04T11:3\n')
        self.at("02-05 06:30")
        self.assertIn("was 0 before", self.go("run", "start", code=3))
        self.go("run", "start", "--force"), self.go("run", "end")
        self.at("02-06 06:30")
        self.go("run", "start")  # no worse than last time

    def test_notes_by_someone_else_do_no_harm(self):
        self.at("02-02 06:30")
        c = crm.Crm(self.d, "ana")
        for x in ("[1]", "{", '{"do":"ask","no":"x"}', '{"do":"end","asked":[9]}', '{"do":"answer","no":[1]}', '{"do":"ask","no":4,"text":{"a":1},"source":[2]}', '{"do":"step"}', '{"do":"play"}', '{"do":"start","bad":"x"}', '{"no":[1]}', None):
            c.emit("sync", system="memory", note=x)
        c.commit()
        self.at("02-02 09:30")
        for a in (["start"], [], ["step", "mail"], ["new", "a:b"], ["end"], ["end"]):
            self.go("run", *a)

    def git(self, *a, d=None):
        return subprocess.run(["git", "-C", d or self.root, "-c", "user.name=t", "-c", "user.email=t@example.com", *a], capture_output=True, text=True)

    def test_two_computers(self):
        """They share a repository; both begin, one breaks off unsent, both prepare calls. Nothing is lost, doubled or left half merged."""
        if not shutil.which("git"):
            self.skipTest("no git")
        one, two, hub = self.d, os.path.join(self.tmp, "two"), os.path.join(self.tmp, "hub.git")
        save(one + "/calls.json", json.dumps([], indent=2))  # as the version before this one wrote it
        self.git("init", "-qb", "main"), self.git("add", "-A"), self.git("commit", "-qm", "a")
        subprocess.run(["git", "clone", "-q", "--bare", one, hub]), subprocess.run(["git", "clone", "-q", hub, two])
        self.git("remote", "add", "origin", hub), self.git("fetch", "-q"), self.git("branch", "-qu", "origin/main")

        def send(d):
            self.git("add", "-A", d=d), self.git("commit", "-qm", "x", d=d)
            if self.git("push", "-q", d=d).returncode:
                got = self.git("pull", "-q", "--no-edit", "--no-rebase", d=d)
                self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
                self.assertEqual(self.git("push", "-q", d=d).returncode, 0)
        prep = lambda n: self.pipe("calls", "-", stdin=json.dumps([{"id": "gcal:%d" % n, "at": "2027-02-02T1%d:00:00-05:00" % n, "title": "Call %d" % n, "with": ["Hartley rollout", "lena@bluefern.example"], "goal": "Ask"}]))
        ids = {}
        self.at("02-02 06:30")
        for self.root in one, two:
            ids[self.root] = re.search(r"tx_\w+", self.go("run", "start"))[0]
        send(one)
        self.git("add", "-A", d=two), self.git("commit", "-qm", "x", d=two)
        self.assertNotEqual(self.git("push", "-q", d=two).returncode, 0)
        self.git("pull", "-q", "--no-edit", "--no-rebase", d=two)
        self.assertIn("another run has it", self.go("run", "start", ids[two], code=3))
        send(two)
        self.root = one
        self.assertIn("yours", self.go("run", "start", ids[one]))
        self.assertNotIn("Also covers", self.go("run"))
        file = lambda: self.call("recorder:1", "02-01 10:00", dict(do="task", title="Send it", on=["Hartley rollout"]))
        file(), prep(1)  # and the first one dies
        self.root = two
        self.at("02-02 08:00")
        self.go("run", "start"), file(), prep(2), self.go("run", "end"), send(two)
        self.at("02-03 06:30")
        self.root = one
        send(one)
        self.at("02-02 08:30")
        self.assertIn("Call 1", self.go("calls"))
        self.assertIn("Call 2", self.go("calls"))
        self.assertIn("lena@bluefern.example (not in the CRM)", self.go("calls"))
        self.at("02-03 06:30")
        out = self.go("run", "start")
        self.assertIn("Filed twice", out)
        self.go("undo", re.search(r"undo (tx_\w+) takes", out)[1])
        self.assertEqual(self.go("sql", "SELECT (SELECT count(*) FROM activities), (SELECT count(*) FROM tasks)").split()[-2:], ["1", "1"])
        self.assertNotIn("Filed twice", self.go("run", "end"))

    def pipe(self, *a, stdin):
        with mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            return self.go(*a)

    def test_a_guest_needs_an_address(self):
        self.at("02-02 06:30")
        x = {"id": "gcal:1", "at": "2027-02-02T14:00:00-05:00", "title": "New", "with": ["Hartley rolout"]}
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps([x]))):
            self.assertIn("nothing saved", self.go("calls", "-", code=2))


class Inbox(unittest.TestCase):
    def test_never_answered(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        m = lambda i, frm, subject, words, **k: {"id": str(i), "messages": [dict({"id": "m%d" % i, "sender": frm, "toRecipients": ["me@biz.example"], "date": "2026-12-%02dT10:00:00Z" % (i + 1), "subject": subject, "snippet": words}, **k)]}
        data = json.dumps({"threads": [m(1, "Nora Pell <nora@pell.example>", "New shed", "A price for a 12x20 shed? Budget about $8k"), m(2, "Yard Weekly <hello@news.yard.example>", "10 trends", "Unsubscribe"), m(3, "Kim <kim@growth.example>", "Your SEO", "A quick call?"),
                           m(4, "Forms <form-submission@forms.example>", "Form Submission - Contact", "Name: Al Email: al.ray@gmail.com How much for a deck?"), m(5, "no-reply@site.example", "New lead from your website", "Phone 555 0100"), m(6, "info@smallfirm.example", "Gate", "Could you look at our gate?"),
                           m(7, "info@bigco.example", "Our news", "We moved."), m(8, "P <p@x.example>", "Sale", "Interested?", labelIds=["CATEGORY_PROMOTIONS"]), m(9, "Bo <bo@bank.example>", "Hello", "Nice to meet you")]})
        save(d + "/a", data), save(d + "/cut", data[:900])
        run = lambda *a: subprocess.run([sys.executable, PY, "scan", *a, "--me", "me@biz.example"], capture_output=True, text=True, encoding="utf-8", cwd=d)
        got = [x["email"] for x in json.loads(run("a", "--json").stdout)["never_answered"]]
        self.assertEqual((set(got[:4]), got[4:]), ({"nora@pell.example", "al.ray@gmail.com", "no-reply@site.example", "info@smallfirm.example"}, ["bo@bank.example"]))
        self.assertIn("Budget about $8k", run("a").stdout)
        r = run("a", "cut")  # what was cut off is said, and the rest still shown
        self.assertEqual(r.returncode, 2)
        self.assertIn("nora@pell.example", r.stdout)
        self.assertIn("cut", r.stderr)


class Pass(Base):
    people = test_crm.Handoff.people
    for _k in ("give", "take", "deal", "lines", "one", "call"):
        locals()[_k] = getattr(test_crm.Handoff, _k)
    del _k

    def run_(self, *a, **k):
        return Base.run_(self, a[0], *(["--as", "sam"] if a[0] != "init" else []), *a[1:], **k)

    def setUp(self):
        Base.setUp(self)
        self.f = os.path.join(self.tmp, "h.json")
        self.batch({"do": "add", "object": "deal", "create_links": True, "set": {"name": "Hartley fleet rollout", "company": "Hartley Haulage", "amount": 38000, "owner": "sam"}},
                   {"do": "add", "object": "deal", "create_links": True, "set": {"name": "Second", "company": "Other Co"}})
        self.id = self.rows("SELECT id FROM deal WHERE name LIKE 'Hart%'")[0]["id"]

    def test_a_no_is_remembered(self):
        why = lambda s: {"because": {"amount": {"text": "fine", "source": s}, "facts.problem": {"text": "it takes days", "source": s}}}
        self.ok("set", self.id, "problem=old")
        x = dict(amount=41000, currency="USD", facts={"problem": "slow"})
        self.give(self.deal(**x, **why("fathom:1")))
        out = self.take("--refuse", "2", "--dry-run")
        self.assertIn("it takes days", out)  # facts.problem
        n = self.lines()
        self.take("--refuse", "2")
        self.assertEqual(self.lines(), n + 1)
        out = self.take()
        self.assertIn("refused before, not asked again: 1", out)
        self.assertIn("1 waiting", out)
        self.take("--yes", "amount")
        self.assertEqual(self.one("amount"), 38000)
        self.give(self.deal(**x, **why("fathom:2")))
        self.assertIn("[2] amount", self.take())  # said again on another call
        self.give(self.deal(**x, **why("fathom:1")))
        self.no(2, "handoff", "in", self.f, "--refuse", "2", "--accept", "2")
        self.take("--accept", "2")  # they changed their mind
        self.assertEqual(self.one("amount"), 41000)
        self.assertNotIn("memory", self.ok("synced"))

    def test_the_senders_own_id(self):
        self.give(dict(self.deal(), id="hubspot:9"))
        self.assertIn("now tied to ichabod:hubspot:9", self.take())
        self.give({"id": "ichabod:hubspot:9", "name": "Renamed"})
        self.assertIn(self.id, self.take())

    def test_one_call_two_deals_two_files(self):
        two = {"name": "Second", "account": "Other Co"}
        self.give(self.deal(log=[self.call()], tasks=[{"id": "ichabod:t1", "title": "Send"}]))
        self.take()
        self.give(self.deal(log=[self.call()]), dict(two, log=[self.call(text="Said for the second")]))
        self.assertIn("now tied to this one too", self.take())
        self.assertEqual(self.rows("SELECT (SELECT count(*) FROM activities) a, (SELECT count(*) FROM activity_on) b"), [{"a": 1, "b": 2}])
        self.assertIn("nothing to change", self.take())
        self.ok("undo")
        self.assertEqual(self.rows("SELECT (SELECT count(*) FROM activities) a, (SELECT count(*) FROM activity_on) b"), [{"a": 1, "b": 1}])
        both = [{"id": "ichabod:t2", "title": "Both"}]
        self.give(self.deal(tasks=both, log=[self.call(id="ichabod:c9")]), dict(two, tasks=both, log=[self.call(id="ichabod:c9", text="Other words")]))
        self.take()
        self.assertEqual(self.rows("SELECT count(*) n, (SELECT count(*) FROM task_on o JOIN tasks t ON t.id=o.task_id WHERE t.title='Both') m, (SELECT count(*) FROM activities WHERE source='ichabod:c9') c FROM tasks WHERE title='Both'"), [{"n": 1, "m": 2, "c": 1}])
        self.ok("edit_task", "Both", "--on", "Other Co")
        self.assertIn("nothing to change", self.take())  # moved by hand, still the same task

    def test_a_name_is_no_right_to_write(self):
        self.edit_schema(lambda s: s["objects"]["deal"]["fields"]["problem"].update({"from": "stripe"}))
        self.give(self.deal(facts={"problem": "x"}), {"name": "New", "account": "Hartley Haulage", "stage": "evaluating", "facts": {"problem": "x"}}, **{"from": "stripe"})
        self.assertIn("comes from stripe", self.take("--create"))
        self.assertEqual(self.rows("SELECT count(problem) n FROM deal"), [{"n": 0}])
        self.edit_schema(lambda s: s.update(systems={"stripe": {"owns": ["deal.problem"]}}))
        self.take()
        self.assertEqual(self.one("problem"), "x")

    def test_currency(self):
        self.give(self.deal(amount=41000))
        self.assertIn("no currency was sent; taken as USD", self.take())
        self.give(self.deal(currency="EUR", facts={"amount": "41000"}))
        self.assertIn("keeps USD", self.take("--yes", "amount"))
        self.assertEqual(self.one("amount"), 38000)

    def test_agreed_before_it_is_won(self):
        self.batch({"do": "set", "ref": self.id, "set": {"stage": "evaluating", "problem": "p"}, "at": str(date.today() - timedelta(3))})
        out = lambda *a: [(d["name"], d["status"], d["close"]) for d in json.loads(self.ok("handoff", "out", *a))["deals"]]
        want = [("Hartley fleet rollout", "won", str(date.today() - timedelta(3)))]
        self.assertEqual(out("--stage", "Evaluating"), want)
        self.ok("set", self.id, "stage=proposal", "amount=5", "--force")
        self.assertEqual((out("--stage", "evaluating"), out("--stage", "evaluating", "--since", "7d")[0][1], out("--stage", "evaluating", "--since", "1d")), ([], "won", []))
        self.assertIn("takes the name of a stage", self.no(2, "handoff", "out", "--stage", "booked"))
        self.ok("handoff", "out", "--stage", "proposal", "--out", self.f)
        self.assertIn("nothing to change", self.take())
