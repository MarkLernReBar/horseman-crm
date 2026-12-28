"""What a rule or a stage makes is made once, however many copies saw it happen; and a date that moved is written in words."""
import json, os, shutil, subprocess, sys, unittest
from datetime import timedelta
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE]
import test_app
import test_crm
from test_crm import ROOT, crm, load, save

RULES = [{"name": "kick", "when": {"object": "deal", "enters": "won"}, "then": [{"task": "Kickoff {title} {amount}"}, {"add": {"object": "contact", "set": {"name": "Owner of {title}"}}}]},
         {"name": "big", "when": {"object": "deal", "changed": "amount"}, "if": {"amount": "<1000"}, "then": [{"task": "Check {title}"}]},
         {"name": "called", "when": {"object": "deal", "logged": "call"}, "then": [{"task": "Thank {title}"}]},
         {"name": "ends", "when": {"object": "deal", "date": "close_date", "days_before": 30}, "then": [{"task": "Renew {title}"}, {"add": {"object": "company", "set": {"name": "After {title}"}}}]}]
NODE = shutil.which("node")


class Two(test_crm.Base):
    """Two copies of one CRM that can't see each other for a while."""
    def setUp(self):
        super().setUp()
        self.edit_schema(lambda s: s.update(rules=RULES, people=[{"id": "ana", "name": "Ana"}, {"id": "bo", "name": "Bo"}]))
        crm.Crm(self.d, "ana")
        self.do(self.d, "ana", {"do": "add", "object": "deal", "set": {"name": "Pilot", "problem": "x", "amount": 1000}})
        self.b = self.copy("b")

    def copy(self, name):
        shutil.copytree(self.d, os.path.join(self.tmp, name))
        return os.path.join(self.tmp, name)

    def do(self, d, who, *ops):
        c = crm.Crm(d, who)
        c.run(list(ops))
        c.commit()
        return c

    def move(self, d, who, stage, **more):
        return self.do(d, who, {"do": "set", "ref": "Pilot", "set": dict({"stage": stage}, **more)})

    def join(self, *dirs):
        """As a folder that syncs would: every line of every copy, and what the CRM is then."""
        lines = {x for d in (self.d, self.b, *dirs) for f in os.listdir(d + "/log") for x in test_crm.read(os.path.join(d, "log", f)).splitlines() if x}
        d = os.path.join(self.tmp, "joined")
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d + "/log")
        shutil.copy(self.d + "/crm.json", d)
        save(d + "/log/all.jsonl", "".join(x + "\n" for x in lines))
        c = crm.Crm(d, "ana")
        self.assertEqual(c.bad, [])
        if NODE:
            _, want = test_app.py(d)
            got = test_app.node(c.schema, [json.loads(x) for x in lines])
            for k in ("recs", "acts", "tasks", "since"):
                self.assertEqual(got[k], want[k], k)
        return c

    def tasks(self, c, word):
        return [t for t in c.tasks.values() if word in t["title"] and not t["deleted"]]

    def named(self, c, name):
        return [r for r in c.recs.values() if r["f"].get("name") == name and not r["deleted"]]


class Folders(Two):
    def test_the_same_move_in_two_copies_is_one_task_and_one_record(self):
        for d, who in ((self.d, "ana"), (self.b, "bo")):
            self.move(d, who, "proposal", close_date="+90d")
            self.move(d, who, "won", amount=5)
        c = self.join()
        self.assertEqual([len(self.tasks(c, w)) for w in ("Follow up", "Kickoff", "Check")], [1, 1, 1])
        self.assertEqual(len(self.named(c, "Owner of Pilot")), 1)

    def test_what_differs_stays_two(self):
        self.do(self.d, "ana", {"do": "set", "ref": "Pilot", "set": {"amount": 5}}, {"do": "log", "kind": "call", "text": "a", "on": ["Pilot"]})
        self.do(self.b, "bo", {"do": "set", "ref": "Pilot", "set": {"amount": 6}}, {"do": "log", "kind": "call", "text": "b", "on": ["Pilot"]})
        c = self.join()
        self.assertEqual([len(self.tasks(c, w)) for w in ("Check", "Thank")], [2, 2])

    def test_coming_back_to_a_stage_is_another_task(self):
        for n in 1, 2, 3:  # all on one day
            c = self.move(self.d, "ana", "won")
            self.assertEqual(len(self.tasks(c, "Kickoff")), n)
            self.do(self.d, "ana", {"do": "done", "ref": self.tasks(c, "Kickoff")[-1]["id"]})
            self.move(self.d, "ana", "qualifying")
        with mock.patch.object(crm.Crm, "today", lambda s, was=crm.Crm.today: was(s) + timedelta(9)):
            self.move(self.d, "ana", "won")
            self.move(self.b, "bo", "won")  # nine days on, in a copy that saw none of it
        c = self.join()
        self.assertEqual((len(self.tasks(c, "Kickoff")), len([t for t in self.tasks(c, "Kickoff") if not t["done"]])), (4, 1))

    def test_undo_takes_back_ones_own(self):
        a, b = self.move(self.d, "ana", "won").tx, self.move(self.b, "bo", "won").tx
        for tx, left in ((a, 1), (b, 0)):
            c = crm.Crm(self.d, "ana")
            c.emit("undo", target=tx)
            c.commit()
            c = self.join()
            self.assertEqual((len(self.tasks(c, "Kickoff")), len(self.named(c, "Owner of Pilot"))), (left, left))
        self.move(self.d, "ana", "won")  # and after an undo it still comes
        c = self.join()
        self.assertEqual((len(self.tasks(c, "Kickoff")), len(self.named(c, "Owner of Pilot"))), (1, 1))

    def test_a_task_renamed_undone_and_made_again_is_whole(self):
        c = self.move(self.d, "ana", "won")
        self.do(self.d, "ana", {"do": "edit_task", "ref": self.tasks(c, "Kickoff")[0]["id"], "title": "Kickoff, renamed"}, {"do": "done", "ref": "renamed"})
        u = crm.Crm(self.d, "ana")
        u.emit("undo", target=c.tx)
        u.commit()
        self.move(self.d, "ana", "won")
        t, = self.tasks(self.join(), "Kickoff")
        self.assertEqual((t["done"], bool(t["due"]), len(t["on"])), (None, True, 1))

    def test_a_date_rule_on_two_copies(self):
        for d in (self.d, self.b):
            self.do(d, "ana", {"do": "set", "ref": "Pilot", "set": {"close_date": "+9d"}})
        for d, who in ((self.d, "ana"), (self.b, "bo")):
            c = crm.Crm(d, who)
            self.assertEqual(c.tick(), 1)
            c.commit()
            if who == "ana":  # what was changed after the first one was made stays
                self.do(d, "ana", {"do": "set", "ref": "After Pilot", "set": {"size": 7, "name": "Now called Zed"}})
        c = self.join()
        self.assertEqual((len(self.tasks(c, "Renew")), len(self.named(c, "After Pilot")), self.named(c, "Now called Zed")[0]["f"]["size"]), (1, 0, 7))
        self.assertEqual(c.tick(), 0)

    def test_what_was_erased_does_not_come_back(self):
        self.do(self.d, "ana", {"do": "set", "ref": "Pilot", "set": {"close_date": "+9d"}})
        c = crm.Crm(self.d, "ana")
        c.tick()
        c.commit()
        i = self.named(c, "After Pilot")[0]["id"]
        self.ok("purge", i, "--confirm", "--as", "ana")
        c = crm.Crm(self.d, "ana")
        c.tick()
        c.commit()
        self.assertEqual(self.named(crm.Crm(self.d, "ana"), "After Pilot"), [])

    def test_two_folders_catch_up_on_one_page_change(self):
        i = self.named(crm.Crm(self.d, "ana"), "Pilot")[0]["id"]
        ev = {"t": "2099-01-01T00:00:00.000000Z", "w": "bo", "tx": "tx_oldpage01", "n": 0, "op": "put", "id": i, "set": {"stage": "won"}, "src": "page"}
        for k, (d, who) in enumerate(((self.d, "ana"), (self.b, "bo"))):
            save(d + "/log/page.jsonl", json.dumps(ev) + "\n")
            with mock.patch.object(crm.Crm, "today", lambda s, was=crm.Crm.today, k=k: was(s) + timedelta(k)):  # one of them a day later
                c = crm.Crm(d, who)
                self.assertEqual(c.catch_up(), 1)
                c.commit()
        c = self.join()
        self.assertEqual((len(self.tasks(c, "Kickoff")), len(self.named(c, "Owner of Pilot"))), (1, 1))

    def test_twins_in_an_older_log_stay_as_they_were(self):
        i = self.named(crm.Crm(self.d, "ana"), "Pilot")[0]["id"]
        ev = lambda n, who, **x: dict({"t": "2026-12-0%dT10:00:00.000000Z" % n, "w": who, "tx": "tx_older000%d" % n, "n": 0, "src": "rule:kick"}, **x)
        evs = [ev(k, who, op="task", id="task_older000%d" % k, set={"title": "Kickoff Pilot", "due": "2026-12-05", "owner": who}, on=[i]) for k, who in ((1, "ana"), (2, "bo"))]
        evs += [ev(k, "ana", op="put", id="company_older001", o="company", set={"name": "Zed", "size": k}) for k in (3, 4)]  # no "once": the later one still counts
        save(self.d + "/log/older.jsonl", "".join(json.dumps(e) + "\n" for e in evs))
        c = self.join()
        self.assertEqual((len(self.tasks(c, "Kickoff")), self.named(c, "Zed")[0]["f"]["size"]), (2, 4))


@unittest.skipUnless(NODE, "Node not installed")
class PageAndFolder(Two):
    def page(self, d, *ops):
        """What the page writes when it knows what is in this folder."""
        c = crm.Crm(d, "ana")
        got = test_app.node(c.schema, c.events(), [list(o) for o in ops])
        self.assertEqual([m.get("stop") for m in got["made"]], [None] * len(ops))
        save(d + "/log/page.jsonl", "".join(json.dumps(e) + "\n" for e in got["events"]))

    def test_the_page_and_the_script_name_it_alike(self):
        ops = [[{"do": "set", "ref": "Pilot", "set": dict({"stage": s}, **x)}] for s, x in (("proposal", {"close_date": "2027-02-01", "amount": 34.5}), ("won", {"amount": 12.25}), ("qualifying", {}), ("won", {"amount": 7}))]
        self.page(self.d, *ops)
        for o in ops:
            self.do(self.b, "bo", *o)
        ids = lambda d: sorted(e["id"] for e in crm.Crm(d, "ana").events() if e.get("once"))
        self.assertEqual(ids(self.d), ids(self.b))
        c = self.join()
        self.assertEqual([len(self.tasks(c, w)) for w in ("Follow up", "Kickoff", "Check")], [1, 2, 3])

    def test_the_hash_is_the_same(self):
        keys = ["", "abc", "a" * 55, "b" * 56, "c" * 63, "d" * 64, "e" * 119, "f" * 120, "rule:H\u00f6her \u2713 \U0001f40e#x"]
        r = subprocess.run(["node", "-e", "const H=require(%s);console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0)).map(k=>H.sameId('t',k))))" % json.dumps(test_app.CORE)],
                           input=json.dumps(keys), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [crm.same_id("t", k) for k in keys])


JS = r"""const fs=require('fs'),path=require('path');let chromium;try{chromium=require('playwright').chromium}catch{process.exit(3)}
const x=JSON.parse(fs.readFileSync(0)),src=fs.readFileSync(x.driver,'utf8');
(async()=>{let b;try{b=await chromium.launch()}catch{process.exit(3)}
if(x.view){const p=await(await b.newContext({locale:'en-US'})).newPage();await p.goto('file://'+x.view);const t=await p.innerText('body');console.log(JSON.stringify(t));return b.close()}
// the people of page.js, on its stand-in database, but nobody hears of a change until told
const app=x.app,docs=x.docs,store={...docs},all=[];let held=true;const push=()=>held?null:Promise.all(all.map(c=>c.sync('log')));
const SHIM=eval(src.match(/const SHIM = (`[^]*?`)\n/)[1]);
const person=eval('('+src.match(/async function person[^]*?\n}\n/)[0]+')');
const A=await person(b,{who:'ana',hash:'#b-deal'}),B=await person(b,{who:'bo',hash:'#b-deal'});
await Promise.all([A.drop('Pilot','won'),B.drop('Pilot','won')]);await A.tick(300);
held=false;await push();await A.tick(200);
const one=Object.keys(store).length;
await A.drop('Pilot','qualifying');await A.tick(200);await B.drop('Pilot','won');await B.tick(300);
console.log(JSON.stringify({one,store,errors:A.errors.concat(B.errors)}));await b.close()})()"""


@unittest.skipUnless(NODE, "Node not installed")
class Browser(Two):
    def chromium(self, **x):
        r = subprocess.run(["node", "-e", JS], input=json.dumps(dict(x, driver=os.path.join(HERE, "page.js"))), capture_output=True, text=True, encoding="utf-8", timeout=120)
        if r.returncode == 3:
            self.skipTest("no Playwright browser here")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_two_people_drag_one_deal(self):
        db = test_app.FakeDb()
        db.write(json.loads(self.ok("cloud", "out", "--as", "ana")))
        self.ok("cloud", "sent")
        docs = {k: v["data"] for k, v in db.d.items()}
        got = self.chromium(app=os.path.join(ROOT, "app"), docs=docs)
        self.assertEqual((got["errors"], got["one"]), ([], len(docs) + 2))  # both drags were saved
        page = [e for k, v in got["store"].items() if k not in docs for e in json.loads(v["j"])]
        save(self.d + "/log/page.jsonl", "".join(json.dumps(e) + "\n" for e in page))
        c = self.join()
        self.assertEqual(sum(e["op"] == "task" for e in page), 3)
        self.assertEqual((len(self.tasks(c, "Kickoff")), len(self.named(c, "Owner of Pilot"))), (2, 1))  # one for the two drags, one for coming back

    def test_a_date_that_moved_is_in_words(self):
        self.do(self.d, "ana", {"do": "set", "ref": "Pilot", "set": {"close_date": "2031-02-06", "problem": "by 2031-05-05"}})
        self.do(self.d, "ana", {"do": "set", "ref": "Pilot", "set": {"close_date": "2031-03-07", "problem": "2031-05-05 to 2031-06-06 or so"}})
        self.do(self.d, "ana", {"do": "set", "ref": "Pilot", "set": {"close_date": ""}}, {"do": "log", "kind": "note", "text": "2031-01-01 to 2031-01-02", "on": ["Pilot"]})
        p = os.path.join(self.tmp, "v.html")
        self.ok("view", "record", "--set", "record=Pilot", "--out", p)
        t = self.chromium(view=p)
        for x in ("Feb 6, 2031 to Mar 7, 2031", "Mar 7, 2031 to nothing", "by 2031-05-05 to 2031-05-05 to 2031-06-06 or so", "2031-01-01 to 2031-01-02"):  # what someone wrote stays as written
            self.assertIn(x, t)


if __name__ == "__main__":
    unittest.main()
