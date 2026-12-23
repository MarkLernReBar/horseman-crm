"""The live page and the script must agree about every log. Needs Node; skipped without it."""
import json, os, random, shutil, subprocess, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "plugin", "scripts")]
from datetime import datetime, timedelta, timezone
import test_crm
from test_crm import Base, ROOT, crm, load, save

CORE = os.path.join(ROOT, "app", "core.js")
JS = """const H=require(%s),fs=require('fs');const x=JSON.parse(fs.readFileSync(0));let s=H.replay(x.schema,x.events);const made=[];
for(const o of x.ops||[]){try{const c=o.undo?H.undo(s,o.undo,'me'):H.run(s,o,'me','page');for(const d of H.docs(c))x.events.push(...JSON.parse(d.data.j));made.push({ok:1,tx:c.tx,docs:H.docs(c)});s=H.replay(x.schema,x.events)}catch(e){if(!(e instanceof H.Stop))throw e;made.push({stop:e.message})}}
const recs={};for(const r of H.live(s))recs[r.id]={o:r.o,f:r.f,c:r.created,x:r.ext};
const pick=(m,k)=>Object.fromEntries(Object.values(m).filter(a=>!a.deleted).map(a=>[a.id,k.map(y=>a[y]??null)]));
const b=H.brief(s);console.log(JSON.stringify({recs,acts:pick(s.acts,['at','kind','text','by','on']),tasks:pick(s.tasks,['title','due','owner','done','on']),since:H.times(s).since,made,events:x.events,
brief:{overdue:b.overdue.map(t=>t.id),quiet:b.quiet.map(q=>[q.id,q.days]),dates:b.dates.map(q=>[q.id,q.days])}}))"""


def node(schema, events, ops=None):
    r = subprocess.run(["node", "-e", JS % json.dumps(CORE)], input=json.dumps({"schema": schema, "events": events, "ops": ops}), capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def py(root):
    c = crm.Crm(root)
    live = {i: r for i, r in c.recs.items() if not r["deleted"] and r["o"] in c.objects}
    pick = lambda m, ks: {i: [a[k] for k in ks] for i, a in m.items() if not a["deleted"]}
    b = crm.brief_data(c)
    return c, {"recs": {i: {"o": r["o"], "f": r["f"], "c": r["created"], "x": r["ext"]} for i, r in live.items()}, "acts": pick(c.acts, ["at", "kind", "text", "by", "on"]),
               "tasks": pick(c.tasks, ["title", "due", "owner", "done", "on"]), "since": c.stage_since(),
               "brief": {"overdue": [t["id"] for t in b["overdue"]], "quiet": sorted([q["id"], q["days"]] for q in b["gone_quiet"]), "dates": sorted([q["id"], q["days"]] for q in b["deadlines"])}}


@unittest.skipUnless(shutil.which("node"), "Node not installed")
class Agree(Base):
    def same(self):
        c, want = py(self.d)
        got = node(c.schema, c.events())
        for k in ("quiet", "dates"):
            got["brief"][k].sort()
        for k in want:
            self.assertEqual(got[k], want[k], k)
        return c

    def test_page_and_views_share_one_look(self):
        with open(os.path.join(ROOT, "app", "look.css"), encoding="utf-8") as a, open(os.path.join(ROOT, "scripts", "crm_look.css"), encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read(), "run tools/look.py")

    def test_random_histories(self):
        R = random.Random(7)
        self.batch(*[{"do": "add", "object": "company", "set": {"name": "Co %d" % i, "domain": "c%d.com" % i, "size": i}, "at": "2026-0%d-11" % (i % 8 + 1)} for i in range(12)])
        self.batch(*[{"do": "add", "object": "contact", "set": {"name": "P %d" % i, "email": ["p%d@x.com" % i, "q%d@x.com" % i], "company": "c%d.com" % (i % 12)}} for i in range(12)])
        self.batch(*[{"do": "add", "object": "deal", "set": {"name": "D %d" % i, "company": "c%d.com" % i, "contacts": ["p%d@x.com" % i], "amount": i * 10}, "at": "2026-11-0%d" % (i % 9 + 1)} for i in range(12)])
        for n in range(90):
            i, j = R.randrange(12), R.randrange(12)
            a = R.choice([("set", "D %d" % i, "stage=" + R.choice(["evaluating", "proposal", "qualifying"]), "problem=x%d" % n, "close_date=+%dd" % R.randrange(-9, 20)),
                          ("set", "p%d@x.com" % i, "email-=q%d@x.com" % i), ("set", "p%d@x.com" % i, "email+=z%d@x.com" % n), ("set", "D %d" % i, "contacts+=p%d@x.com" % j),
                          ("log", "call", "said %d é ✓" % n, "--on", "D %d" % i, "--at", "2026-11-2%d" % (n % 10)), ("task", "t%d" % n, "--on", "D %d" % i, "--due", "%+dd" % R.randrange(-5, 9)),
                          ("merge", "c%d.com" % i, "c%d.com" % j), ("delete", "D %d" % i), ("undo",), ("done", "t%d" % (n - 1)), ("task", "again%d" % n, "--every", "6w"), ("done", "again"), ("set", "Co %d" % i, "size=", "fit=strong")])
            self.run_(*a)
        self.assertGreater(len(self.same().changes), 60)

        def ren(s):
            f = s["objects"]["company"]["fields"]
            f["trucks"] = dict(f.pop("size"), was=["size"])
            s["objects"]["opp"] = dict(s["objects"].pop("deal"), was=["deal"])
        self.edit_schema(ren)
        self.same()

    def test_page_writes_what_the_script_reads(self):
        self.ok("add", "company", "name=Acme", "domain=acme.com")
        c = crm.Crm(self.d)
        ops = [[{"do": "add", "object": "contact", "as": "j", "set": {"name": "Jo", "email": "JO@acme.com", "company": "Acme"}}, {"do": "add", "object": "deal", "as": "d", "set": {"name": "Pilot", "company": "Acme", "contacts": ["$j"], "amount": "$48k"}},
                {"do": "log", "kind": "call", "text": "hi", "on": ["$j", "$d"]}, {"do": "task", "title": "Send terms", "due": "+2d", "on": ["$d"]}],
               [{"do": "set", "ref": "Pilot", "set": {"stage": "proposal"}}],                               # gate
               [{"do": "set", "ref": "Pilot", "set": {"stage": "proposal", "close_date": "+9d"}}],          # follow-up task
               [{"do": "add", "object": "company", "set": {"name": "ACME Inc"}}],                            # duplicate
               [{"do": "add", "object": "contact", "set": {"name": "X", "email": "jo@acme.com"}}],          # duplicate email
               [{"do": "done", "ref": "Send terms"}], [{"do": "set", "ref": "Nobody", "set": {"role": "x"}}], [{"do": "purge", "ref": "Pilot"}],
               [{"do": "set", "ref": "Pilot", "set": {"company": ""}}],
               [{"do": "task", "title": "Check in with Jo", "due": "2026-01-31", "every": "monthly", "on": ["Jo"]}], [{"do": "done", "ref": "Check in"}],
               [{"do": "edit_task", "ref": "Check in", "due": "2099-05-05", "every": ""}], [{"do": "task", "title": "x", "every": "often"}],
               [{"do": "log", "kind": "note", "text": "wrong", "on": ["Jo"], "as": "n"}, {"do": "delete", "ref": "$n"}]]
        got = node(c.schema, c.events(), ops)
        self.assertEqual(["stop" in m for m in got["made"]], [False, True, False, True, True, False, True, True, False, False, False, False, True, False])
        self.assertIn("close date", got["made"][1]["stop"])
        with open(self.d + "/log/me.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in got["events"])
        _, want = py(self.d)
        for k in ("recs", "acts", "tasks", "since"):
            self.assertEqual(got[k], want[k], k)
        self.assertEqual(self.rows("SELECT title FROM tasks WHERE done_at IS NULL"), [{"title": "Follow up on proposal: Pilot"}, {"title": "Check in with Jo"}])
        self.assertEqual(self.rows("SELECT due, repeats FROM tasks WHERE done_at IS NULL AND title LIKE 'Check%'"), [{"due": "2099-05-05", "repeats": None}])
        self.assertEqual(self.rows("SELECT text FROM activities WHERE text='wrong'"), [])
        self.assertIn("1 problem", self.ok("check"))  # only the company it was left without


class FakeDb:
    """What the database tools would do with the files the script prepares."""
    def __init__(self):
        self.d = {}

    def write(self, plan):
        for b in plan["write_files"]:
            assert len(b) <= 50 and sum(os.path.getsize(x["file_path"]) for x in b) <= 960 * 1024
            for x in b:
                old = self.d.get(x["path"])
                assert (old["version"] if old else None) == x.get("ifVersion"), x
                assert os.path.getsize(x["file_path"]) < 256 * 1024
                self.d[x["path"]] = {"id": x["path"].split("/")[1], "data": load(x["file_path"]), "version": (old["version"] if old else 0) + 1}
        for b in plan["then_delete"]:
            for x in b:
                assert self.d[x["path"]]["version"] == x["ifVersion"]
                del self.d[x["path"]]

    def dump(self, tmp):
        out = []
        for k in ("meta", "base", "log"):
            p = os.path.join(tmp, "read-%s.txt" % k)
            rows = [v for q, v in self.d.items() if q.startswith(k + "/")]
            save(p, json.dumps({"count": len(rows), "nextCursor": None}) + "\n<untrusted-document-x>\n" + "\n".join(json.dumps(r) for r in rows) + "\n</untrusted-document-x>\nreminder")
            out.append(p)
        return out


class Cloud(Base):
    def push(self, db, d=None):
        self.d, keep = d or self.d, self.d
        plan = json.loads(self.ok("cloud", "out"))
        db.write(plan)
        if plan["write_files"]:
            self.ok("cloud", "sent")
        self.d = keep
        return plan

    def test_round_trip_through_a_page(self):
        db = FakeDb()
        self.edit_schema(lambda s: s.update(rules=[{"name": "big", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": ">=1000"}, "then": [{"task": "Check {title}"}]}]))
        self.ok("add", "company", "name=Acme", "size=5")
        self.push(db)
        self.assertEqual(self.push(db)["write_files"], [])
        phone = os.path.join(self.tmp, "elsewhere")  # another session, starting from nothing
        self.d, home = phone, self.d
        self.assertIn("folder created", self.ok("cloud", "in", *db.dump(self.tmp), "--slug", "abc"))
        self.assertEqual(self.rows("SELECT name, size FROM company"), [{"name": "Acme", "size": 5}])
        self.assertTrue(os.path.isfile(phone + "/views/overview.json"))
        self.ok("set", "Acme", "size=9")
        self.push(db)
        # someone types on the page
        t = crm.utc(datetime.now(timezone.utc))
        ev = [{"t": t, "w": "me", "tx": "tx_pagepage1", "n": 0, "op": "put", "id": "deal_page11111", "o": "deal", "set": {"name": "Big", "stage": "qualifying", "amount": 5000}, "src": "page"},
              {"t": t, "w": "me", "tx": "tx_pagepage1", "n": 1, "op": "act", "id": "act_page11111", "kind": "inbox", "text": "call Bo back", "on": [], "src": "page"}]
        db.d["log/tx_pagepage1"] = {"id": "tx_pagepage1", "data": {"t": t, "w": "me", "j": json.dumps(ev)}, "version": 1}
        self.d = home
        out = self.ok("cloud", "in", *db.dump(self.tmp))
        self.assertIn("WAITING FOR YOU", out)
        self.assertEqual(self.rows("SELECT size FROM company")[0]["size"], 9)
        self.assertEqual(self.rows("SELECT title FROM tasks"), [{"title": "Check Big"}])
        self.push(db)
        self.d = phone
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.assertEqual(len(self.rows("SELECT * FROM tasks")), 1)  # rules ran once, not once per session
        self.assertIn("1 problem", self.ok("check"))  # only the company it was left without

    def test_big_and_packed(self):
        db = FakeDb()
        self.batch(*[{"do": "add", "object": "company", "set": {"name": "Company number %d" % i, "size": i}} for i in range(4000)])
        self.push(db)
        self.assertTrue(any(p.startswith("base/") for p in db.d))
        c = crm.Crm(self.d)
        for i in range(crm.part("cloud").PACK_AT + 5):
            c.tx, c.t = "tx_s%08d" % i, None
            c.run([{"do": "set", "ref": "Company number %d" % i, "set": {"fit": "poor"}}])
            c.commit()
        self.push(db)
        self.assertEqual(sum(p.startswith("log/") for p in db.d), 0)
        self.ok("set", "Company number 1", "size=77")
        self.push(db)
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.d = os.path.join(self.tmp, "new")
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.assertEqual(self.rows("SELECT count(*) n, sum(fit='poor') p, max(size) m FROM company"), [{"n": 4000, "p": crm.part("cloud").PACK_AT + 5, "m": 3999}])

    def test_purge_reaches_the_page(self):
        db = FakeDb()
        self.ok("add", "contact", "name=Secret Person", "email=s@p.com")
        self.ok("add", "contact", "name=Other")
        self.push(db)
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.ok("purge", "s@p.com", "--confirm")
        self.push(db)
        self.assertNotIn("Secret", json.dumps(db.d))
        self.assertIn("Other", json.dumps(db.d))

    def test_erased_people_do_not_come_back(self):
        db = FakeDb()
        self.ok("add", "contact", "name=Jo", "email=jo@acme.com")
        self.push(db)
        home, other = self.d, os.path.join(self.tmp, "other")
        self.d = other
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.d = home
        self.ok("purge", "jo@acme.com", "--confirm")
        self.ok("cloud", "in", *db.dump(self.tmp))  # the page still has her
        self.assertNotIn("jo@acme", test_crm.read(os.path.join(self.d, "log", "me.jsonl")))
        self.push(db)
        self.d = other  # and another copy forgets her too
        self.ok("cloud", "in", *db.dump(self.tmp))
        self.assertNotIn("jo@acme", test_crm.read(os.path.join(self.d, "log", "me.jsonl")))
        self.d = home

    def test_prepared_calls_travel_and_are_forgotten(self):
        self.ok("add", "company", "name=Acme", "domain=acme.com")
        self.ok("add", "contact", "name=Jo Marsh", "email=jo@acme.com", "company=Acme")
        self.ok("add", "contact", "name=Bo", "email=bo@acme.com", "company=Acme")
        soon = crm.utc(datetime.now(timezone.utc) + timedelta(days=1))
        call = lambda i, who, at=soon: {"id": i, "at": at, "title": "Terms", "with": [who], "goal": "Agree a start date", "owed": ["The security doc"]}
        self.assertIn("no time zone", self.no(2, "calls", "-", stdin=json.dumps([call("a", "jo@acme.com", "2030-01-01T10:00:00")])))
        self.assertIn("nothing saved", self.no(2, "calls", "-", stdin=json.dumps([call("a", "jo@acme.com"), call("b", "nobody@x.com")])))
        self.ok("calls", "-", stdin=json.dumps([call("a", "jo@acme.com"), call("b", "bo@acme.com"), call("old", "bo@acme.com", "2020-01-01T10:00:00Z")]))
        self.ok("calls", "-", stdin=json.dumps(dict(call("b", "bo@acme.com"), title="Moved")))
        self.assertEqual([x["title"] for x in json.loads(self.ok("calls", "--json"))], ["Terms", "Moved"])
        db = FakeDb()
        self.push(db)
        self.assertEqual(len(json.loads(db.d["meta/computed"]["data"]["j"])["$calls"]), 2)
        other = os.path.join(self.tmp, "other")
        self.ok("cloud", "in", *db.dump(self.tmp), "--dir", other)
        self.assertTrue(os.path.isfile(os.path.join(other, "calls.json")))
        self.ok("purge", "jo@acme.com", "--confirm")
        self.push(db)
        self.assertNotIn("Marsh", test_crm.read(os.path.join(self.d, "calls.json")))
        self.assertEqual([x["title"] for x in json.loads(db.d["meta/computed"]["data"]["j"])["$calls"]], ["Moved"])


class Inbox(unittest.TestCase):
    def test_scan(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        m = lambda i, frm, to, d, s="Quote for the fleet", **k: dict({"id": i, "sender": frm, "toRecipients": to, "date": d + "T10:00:00Z", "subject": s}, **k)
        data = {"threads": [{"id": "1", "messages": [m("a", "me@biz.com", ["dana@hartley.com"], "2026-12-01"), m("b", "Dana Reyes <dana@hartley.com>", ["me@biz.com"], "2026-12-10", "RE: Quote for the fleet")]},
                            {"id": "2", "messages": [m("c", "no-reply@stripe.com", ["me@biz.com"], "2026-12-20")]}, {"id": "3", "messages": [m("d", "pitch@vendor.com", ["me@biz.com"], "2026-12-20")]},
                            {"id": "4", "messages": [m("e", "me@biz.com", ["sue@biz.com", "bo@gmail.com"], "2026-08-01", addressDisplayNames=[{"emailAddress": "bo@gmail.com", "displayName": "Bo Li"}])]}]}
        ev = {"events": [{"id": "x", "summary": "Walkthrough", "start": {"dateTime": "2026-12-28T10:00:00-05:00"}, "attendees": [{"email": "dana@hartley.com"}, {"email": "me@biz.com", "self": True}]},
                         {"id": "y", "summary": "Off", "start": {"dateTime": "2026-12-01T10:00:00Z"}, "status": "cancelled", "attendees": [{"email": "zed@z.com"}]}]}
        d = test_crm.tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        save(d + "/a", json.dumps(data)), save(d + "/b", json.dumps(ev)), save(d + "/c", "nope")
        ps, left, n = crm.part("inbox").scan([d + "/a", d + "/b", d + "/a", d + "/c"], ["me@biz.com"], now)
        self.assertEqual([p["email"] for p in ps], ["dana@hartley.com", "bo@gmail.com"])
        a = ps[0]
        self.assertEqual((a["name"], a["in"], a["out"], a["ball"], a["subjects"], str(a["next_meeting"].date())), ("Dana Reyes", 1, 1, "yours", ["Quote for the fleet", "Walkthrough"], "2026-12-28"))
        self.assertEqual((ps[1]["name"], ps[1]["domain"], ps[1]["ball"]), ("Bo Li", None, "theirs"))
        self.assertEqual(left, {"automated": 1, "you never wrote to": 1, "colleagues": 1})
        self.assertEqual(n["unreadable"], [d + "/c"])


if __name__ == "__main__":
    unittest.main()
