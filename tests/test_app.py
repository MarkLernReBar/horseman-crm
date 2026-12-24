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

    def test_a_start_date_moves_back_and_never_forward(self):
        self.ok("add", "company", "name=A", "--at", "2026-05-01")
        self.ok("add", "deal", "name=D", "company=A", "--at", "2026-05-01")
        c = crm.Crm(self.d)
        a, d = [i for o in ("company", "deal") for i, r in c.recs.items() if r["o"] == o]
        ev = lambda k, i, began, **x: dict({"t": "2099-06-0%dT10:00:00.000000Z" % k, "w": "p%d" % (k % 2), "tx": "tx_moved000%d" % k, "n": 0, "op": "put", "id": i, "began": began}, **x)
        evs = [ev(1, a, "2026-03-01"), ev(2, a, "2026-04-01"), ev(3, a, "2026-02-01T08:00:00Z"), ev(4, d, "2026-01-01", set={"problem": "x"}), ev(5, a, "2027-01-01"),
               ev(6, a, "2020-01-01"), dict(ev(7, a, None), op="undo", target="tx_moved0006"), ev(8, a, "soon"), ev(9, a, 5)]
        for order in (evs, evs[::-1]):  # two people's logs, whichever is read first
            for f in ("p0", "p1"):
                with open(self.d + "/log/%s.jsonl" % f, "w", encoding="utf-8") as h:
                    h.writelines(json.dumps(e) + "\n" for e in order if e["w"] == f)
            c = self.same()
            self.assertEqual((c.recs[a]["created"], c.recs[d]["created"], c.stage_since()[d]), ("2026-02-01T08:00:00Z", "2026-01-01", "2026-05-01"))
            self.assertEqual(len(set(c.bad)), 2)
            got = node(c.schema, c.events()[::-1])
            self.assertEqual(got["recs"][a]["c"], "2026-02-01T08:00:00Z")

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

    def test_adding_by_hand_writes_what_the_script_writes(self):
        def alter(s):
            f = s["objects"]["deal"]["fields"]
            f["stage"]["options"][0].update(needs=["amount"], on_enter={"task": "Qualify {title}", "in_days": 2})
            f["source"] = {"type": "choice", "options": ["web", "referral"], "default": "web", "required": True}
            s.update(people=[{"id": "me", "name": "Me"}, {"id": "bo", "name": "Bo"}])
        self.edit_schema(alter)
        self.ok("add", "company", "name=Acme Inc.", "domain=acme.com", "--as", "me")
        self.ok("add", "contact", "name=Jo", "email=jo@acme.com", "--as", "me")
        c = crm.Crm(self.d)
        add = lambda o, **v: [dict({"do": "add", "object": o, "set": {k: x for k, x in v.items() if k != "force"}}, **({"force": True} if "force" in v else {}))]
        cases = [(add("deal", name="Pilot", company="Acme", owner="me"), "amount"),                              # the first stage's needs
                 (add("deal", name="Pilot", company="Acme", owner="me", amount="5k"), None), (add("deal", name="pilot", company="Acme", amount="1"), "already"),
                 (add("deal", name="pilot", company="Acme", amount="1", force=1), None), (add("deal", name="Loose", company="Acme", amount="1", source=""), None),
                 (add("contact", name="X", email="JO@acme.com", force=1), "already"), (add("contact", name="Jo", email="", company="Zed"), "Zed"),
                 (add("contact", name="Jo", email="jo@home.com", company="Acme"), None), (add("company", name="ACME"), "already"), (add("company", name=" "), "a company needs a name"),
                 ([{"do": "add", "object": "company", "as": "new0", "set": {"name": "Zed"}}, {"do": "add", "object": "contact", "set": {"name": "Al", "company": "$new0"}}], None),
                 ([{"do": "set", "ref": "Loose", "set": {"name": ""}}], "a deal needs a name"), ([{"do": "set", "ref": "Loose", "set": {"company": ""}}], None)]
        names = {}
        plain = lambda es: [{k: names.get(v, v) if not isinstance(v, dict) else {a: names.get(b, b) if isinstance(b, str) else b for a, b in v.items()} for k, v in e.items() if k not in ("t", "tx", "src", "id", "on") and v} for e in es]
        got = node(c.schema, c.events(), [x for x, _ in cases])
        page = {}
        for e in got["events"]:
            page.setdefault(e["tx"], []).append(e)
        for (ops, stop), m in zip(cases, got["made"]):
            c = crm.Crm(self.d, "me")
            try:
                c.run(ops)
                said, out = None, list(c.out)
                c.commit()
            except crm.CrmError as x:
                said, out = str(x), []
            self.assertEqual("stop" in m, said is not None, (ops, m, said))
            if stop:
                self.assertIn(stop, m["stop"])
            else:
                mine = [e for e in page[m["tx"]] if e["op"] != "ran"]
                for es in (mine, out):
                    names.update({e["id"]: e["set"].get("name") for e in es if e["op"] == "put" and e.get("o")})
                self.assertEqual(plain(mine), plain(out), ops)

    def test_page_reads_typed_values_as_the_script_does(self):
        """"12,50" once became 1250 on the page, and an extension became part of the phone number."""
        typed = {"money": ["1200", "1,200", "12,50", "1.234,56", "1.234.567", "(500)", "500-", "5k", "1.5m", "2bn", "3mm", "$1,200", "1 200", "1'200", "USD 500", "\u20ac50", "\u22125", ".5", "abc", "1e5", "--5", "1,234,567.89"],
                 "number": ["12,50", "5%", "$5", "1.234,56"], "phone": ["555-123-4567", "(555) 123-4567 x12", "555 123 4567 ext. 9", "212-555-0101 #12", "212-555-0101 extension 5", "+44 (0)20 7946 0958", "212-555-0101 / 518-555-0199", "555-0101, 555-0102", "212-555-0101 call after 5", "030/1234567", "(212) 555-0101 mobile", "0044 20 7946 0958", "+44 20 7946 0958", "1 555 123 4567", "1234"],
                 "email": ["A@B.com", "mailto:x@y.co", "a@b"], "domain": ["https://www.Acme.com/x?y", "a@acme.com", "acme", "a.com,b.com"], "url": ["acme.com", "javascript:alert(1)", "a b"], "bool": ["yes", "0", "maybe"],
                 "date": ["2026-2-3", "2026/02/03", "12/24/2026", "3/4/2027", "24.12.2026", "Dec 24, 2026", "24 Dec 2026", "+2w", "2026-02-30", "Tuesday, Dec 1 2026", "1st Jan 2027", "next friday"],
                 "datetime": ["2026-12-24 10:00", "2026-07-01 09:00", "2026-12-24T10:00:00Z", "2026-12-24T10:00:00-0500", "12/24/2026 3:15 PM", "2026-12-24"], "person": ["Ana", "ana li", "ANA@home.com", "zed"]}
        for order in (None, "mdy", "dmy"):
            def alter(s):
                s.update(phone_prefix="+1", people=[{"id": "ana", "name": "Ana Li", "email": ["ana@x.com", "ana@home.com"]}])
                if order:
                    s["date_order"] = order
            self.edit_schema(alter)
            c = crm.Crm(self.d)
            r = subprocess.run(["node", "-e", """const H=require(%s),x=JSON.parse(require('fs').readFileSync(0)),s=H.replay(x.s,[]),o={};
for(const t in x.v)o[t]=x.v[t].map(v=>{try{return H.coerce(s,{type:t},v)}catch(e){if(!(e instanceof H.Stop))throw e;return null}});console.log(JSON.stringify(o))""" % json.dumps(CORE)],
                               input=json.dumps({"s": c.schema, "v": typed}), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout)
            for t, vs in typed.items():
                for v, page in zip(vs, got[t]):
                    try:
                        want = c.coerce_one({"type": t}, v)
                    except ValueError:
                        want = None
                    self.assertEqual(page, want, (order, t, v))

    def test_rules_do_the_same_on_the_page(self):
        rules = [
            {"name": "kick", "when": {"object": "deal", "enters": "won"}, "then": [{"task": "Kickoff {company}", "in_days": 1}, {"add": {"object": "contact", "set": {"name": "Owner of {title}", "company": "{company}"}}}]},
            {"name": "big", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": ">=1000", "stage": "!=lost"}, "then": [{"task": "Check {title}"}, {"set": {"problem": "big {title}"}}]},
            {"name": "small", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": "<1000"}, "then": [{"set": {"problem": ""}}]},
            {"name": "new", "when": {"object": "company", "created": True}, "then": [{"task": "Say hi to {title}"}, {"set": {"size": 7}}]},
            {"name": "called", "when": {"object": "deal", "logged": "call"}, "if": {"stage_kind": "open", "problem": "set"}, "then": [{"set": {"close_date": "+30d"}}]},
            {"name": "late", "when": {"object": "deal", "changed": "close_date"}, "if": {"close_date": ">2027-01-01"}, "then": [{"task": "Late {close_date}"}]},
            {"name": "blocked", "when": {"object": "deal", "changed": "close_date"}, "then": [{"set": {"stage": "lost"}}]},
            {"name": "same", "when": {"object": "deal", "logged": "call"}, "then": [{"add": {"object": "company", "set": {"name": "Z", "domain": "z.com"}}}]},
            {"name": "waits", "when": {"object": "deal", "quiet_days": 3}, "then": [{"task": "never"}]}]
        self.edit_schema(lambda s: s.update(rules=rules))
        schema, ran = crm.Crm(self.d).schema, 0

        def shape(c):
            nm = lambda v: [nm(x) for x in v] if isinstance(v, list) else c.title(v) if v in c.recs else v
            return (sorted(json.dumps([r["o"], {k: nm(v) for k, v in r["f"].items()}], sort_keys=True) for r in c.recs.values() if not r["deleted"]),
                    sorted([t["title"], t["due"], t["owner"], sorted(map(c.title, t["on"]))] for t in c.tasks.values()))
        for seed in range(25):
            R, ops = random.Random(seed), []
            for n in range(12):
                i = R.randrange(4)
                ops.append(R.choice([
                    [{"do": "add", "object": "company", "set": {"name": "C%d" % i, "domain": "c%d.com" % i}}],
                    [{"do": "add", "object": "deal", "as": "d", "set": {"name": "D%d" % i, "amount": R.choice([5, 1000, 5000.5])}}, {"do": "log", "kind": "call", "text": "x%d" % n, "on": ["$d"]}],
                    [{"do": "set", "ref": "D%d" % i, "set": {"amount": R.choice([1, 999, 1000, "5k", ""]), "company": R.choice(["C%d" % R.randrange(4), ""])}}],
                    [{"do": "set", "ref": "D%d" % i, "set": {"stage": R.choice(["evaluating", "won", "lost"]), "close_date": R.choice(["2026-12-30", "2027-02-01"])}}],
                    [{"do": "log", "kind": "call", "text": "y%d" % n, "on": ["D%d" % i]}]]))
            made = node(schema, [], ops)
            roots = [os.path.join(self.tmp, "%s%d" % (k, seed)) for k in ("page", "script")]
            for r in roots:
                os.makedirs(r + "/log")
                save(r + "/crm.json", schema)
            save(roots[0] + "/log/me.jsonl", "".join(json.dumps(e) + "\n" for e in made["events"]))
            stopped = []
            for op in ops:
                c = crm.Crm(roots[1])
                try:
                    c.run(op)
                    c.commit()
                except crm.CrmError:
                    stopped.append(op)
            page, script = map(crm.Crm, roots)
            self.assertEqual([op for op, m in zip(ops, made["made"]) if "stop" in m], stopped, seed)
            self.assertEqual(shape(page), shape(script), seed)
            self.assertEqual(page.catch_up(), 0)  # and the script doesn't run them again
            ran += sum(str(e.get("src")).startswith("rule:") for e in made["events"])
        self.assertGreater(ran, 150)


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

    def test_a_merged_start_date_reaches_the_page(self):
        db = FakeDb()
        for k in 1, 2:
            self.ok("add", "company", "name=A%d" % k, "--at", "2026-0%d-01" % (5 - k))
        self.push(db)
        self.ok("merge", "A1", "A2")
        self.push(db)
        home, self.d = self.d, os.path.join(self.tmp, "phone")
        self.ok("cloud", "in", *db.dump(self.tmp), "--slug", "abc")
        self.assertEqual(self.rows("SELECT name, created_at FROM company"), [{"name": "A1", "created_at": "2026-03-01"}])
        self.d = home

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

    def test_more_calculated_values_than_the_page_holds(self):
        self.ok("add", "company", "name=Acme")
        self.edit_schema(lambda s: s["objects"]["company"]["fields"].update(long={"type": "formula", "sql": "name || name"}))
        self.batch(*[{"do": "add", "object": "company", "set": {"name": "Company %d" % i}} for i in range(5)])
        cloud, c = crm.part("cloud"), crm.Crm(self.d)
        was, cloud.PART = cloud.PART, 10
        ids, cloud.META = cloud.META, cloud.META[:6]
        try:
            _, batches, _ = cloud.push(crm, self.d, c, os.path.join(self.tmp, "out"))
        finally:
            cloud.PART, cloud.META = was, ids
        self.assertIn("meta/computed", [x["path"] for b in batches for x in b])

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
        self.assertIn("nothing saved", self.no(2, "calls", "-", stdin=json.dumps([call("a", "jo@acme.com"), call("b", "Nobody Known")])))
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
