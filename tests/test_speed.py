"""The shortcuts that make a large CRM quick must never change an answer.

Plain below reads the log the long way round, step by step, as 0.11.2 did. Random histories, sound and broken, go
through both, and what comes out must be the same, down to the order. MANY=5000 runs that many of them."""
import json, os, random, re, shutil, subprocess, sys, tempfile, unittest, warnings
from unittest import mock
from test_crm import PY, crm


def norm_title(s):
    w = crm.words(s)
    t = re.sub(r"\s+", " ", crm.CORP.sub(" ", w)).strip()
    return t or re.sub(r"\s+", " ", w).strip() or re.sub(r"\s+", " ", crm.fold(s)).strip()


def real_time(s):
    return bool(crm.STAMP.match(s)) and crm.real_day(s[:10])


def sound(e):
    real_day = crm.real_day
    text = lambda v, n=200: isinstance(v, str) and 0 < len(v) <= n
    one = lambda v: v is None or isinstance(v, (str, bool, int)) or (isinstance(v, float) and v == v and abs(v) != float("inf"))
    val = lambda v: one(v) or (isinstance(v, list) and all(one(x) for x in v))
    vals = lambda k: e.get(k) is None or (isinstance(e[k], dict) and all(val(v) for v in e[k].values()))
    ids = lambda k: e.get(k) is None or (isinstance(e[k], list) and all(text(x) for x in e[k]))
    maybe = lambda k: e.get(k) is None or isinstance(e[k], str)
    if not (isinstance(e, dict) and isinstance(e.get("t"), str) and real_time(e["t"]) and text(e.get("w")) and text(e.get("tx")) and text(e.get("op"))
            and isinstance(e.get("n"), int) and not isinstance(e["n"], bool) and 0 <= e["n"] < 2 ** 53 and maybe("src") and maybe("id")):
        return False
    if e.get("at") is not None and not (isinstance(e["at"], str) and (real_time(e["at"]) or real_day(e["at"]))):
        return False
    op = e["op"]
    if op in ("put", "act", "task", "del", "res", "merge") and not text(e.get("id")):
        return False
    if op == "put":
        return maybe("o") and vals("set") and vals("add") and vals("rm") and ids("ext") and all(":" in x for x in e.get("ext") or [])
    if op == "act":
        return isinstance(e.get("kind"), str) and isinstance(e.get("text"), str) and ids("on")
    if op == "task":
        s = e.get("set") or {}
        return vals("set") and ids("on") and all(isinstance(s[k], str) or (k != "title" and s[k] is None) for k in ("title", "due", "owner", "done", "every") if k in s) \
            and (not s.get("due") or real_day(s["due"])) and (not s.get("done") or real_day(s["done"]) or real_time(s["done"])) and (not s.get("every") or crm.EVERY.match(s["every"])) and set(s) <= {"title", "due", "owner", "done", "every"}
    if op == "merge":
        return text(e.get("from")) and e["from"] != e["id"]
    if op == "undo":
        return text(e.get("target"))
    if op == "purge":
        return e.get("ids") is not None and ids("ids")
    if op == "ran":
        return e.get("txs") is not None and ids("txs")
    return op != "sync" or text(e.get("system"))


class Plain(crm.Crm):
    txs = srcs = titles = uniq = exts = None  # kept from the start here, not worked out when asked

    def _replay(self):
        self.txs, self.srcs, self.titles, self.uniq, self.exts = {}, set(), {}, {}, {}
        evs = self.log = self.events()
        self.undone = undone = set()
        for ev in reversed(evs):
            if ev["op"] == "undo" and ev["tx"] not in undone:
                undone.add(ev["target"])
        self._unmade(evs)
        for ev in evs:
            if ev["op"] == "purge":
                self.purged.update(ev["ids"])
        for ev in evs:
            self.last_t = max(self.last_t, ev["t"])
            if ev.get("src"):
                self.srcs.add(ev["src"])
            self.txs.setdefault(ev["tx"], {"t": ev["t"], "w": ev["w"], "events": []})["events"].append(ev)
            if ev["tx"] in undone or ev.get("id") in self.purged:
                continue
            self._apply(ev)
        self._settle()
        self.live = True

    def _settle(self):
        def ok(i):
            return i in self.recs and not self.recs[i]["deleted"]

        def fix(v):
            return [x for x in dict.fromkeys(self._final(i) for i in crm.as_list(v)) if ok(x)]
        for r in self.recs.values():
            for fn, d in self.objects.get(r["o"], {"fields": {}})["fields"].items():
                if fn in r["f"]:
                    v = crm.fit(d, r["f"][fn])
                    if v is None:
                        self.unfit[r["id"], fn] = r["f"].pop(fn)
                    else:
                        r["f"][fn] = v
                if d["type"] == "link" and fn in r["f"]:
                    v = [x for x in fix([x for x in crm.as_list(r["f"][fn]) if x == r["id"] or self._final(x) != r["id"]]) if self.recs[x]["o"] in crm.as_list(d.get("to"))]
                    if d.get("many") and v:
                        r["f"][fn] = v
                    elif v:
                        r["f"][fn] = v[0]
                    else:
                        del r["f"][fn]
        for x in list(self.acts.values()) + list(self.tasks.values()):
            x["on"] = fix(x["on"])
        for r in self.recs.values():
            if not r["deleted"]:
                self._index(r)

    def _index(self, r, drop=False):
        o = self.objects.get(r["o"])
        if not o:
            return

        def upd(d, k):
            if drop:
                if r["id"] in d.get(k, ()):
                    d[k].remove(r["id"])
            else:
                b = d.setdefault(k, [])
                if r["id"] not in b:
                    b.append(r["id"])
        for x in r["ext"]:
            upd(self.exts, (r["o"], x))
        t = r["f"].get(o["title"])
        if t:
            upd(self.titles, (r["o"], norm_title(t)))
        for fn, d in o["fields"].items():
            if d.get("unique"):
                for v in crm.as_list(r["f"].get(fn)):
                    upd(self.uniq, self._uniq_key(r["o"], fn, v))

    def select(self, sql, limit=200, params=None):
        self.db()  # all of it, every time
        return self._query(sql, limit, params)


NAMES = ["Acme Inc", "Acme", "Zo\u00eb Li", "zoe li", "Bob's Co", "The The", "Inc", "Ana_B", "Ann  Lee", "\u0391\u03a3 \u039f\u0394\u039f\u03a3", "\u0130zmir", " lead", "x\ny", "!!"]
FIELDS = {"company": ["name", "domain", "size", "owner", "flag", "gone"], "contact": ["name", "email", "phone", "company", "born"],
          "deal": ["name", "company", "contacts", "owner", "stage", "amount", "close"]}
IDS = ["%s_%d" % (o, i) for o in FIELDS for i in range(4)]
JUNK = [None, "", 0, -1, True, 1.5, float("nan"), [], {}, ["a"], [1], [["a"]], {"a": [1, None]}, {"a": {"b": 1}}, "x" * 201, "2024-02-30", "2024-01-02", "2w", ["p:1"], {"title": None}, {"due": "no"}, 2 ** 60]


def design(R):
    """A schema that varies the way designs do over time: kinds changed, names changed, an object dropped."""
    o = {"company": {"title": "name", "fields": {"name": {"type": "text"}, "domain": {"type": "domain", "unique": True}, "size": {"type": R.choice(["number", "text"])},
                                                 "owner": {"type": "person"}, "flag": {"type": "bool"}}},
         "contact": {"title": "name", "fields": {"name": {"type": "text"}, "email": {"type": "email", "unique": True, "many": R.random() < .7}, "phone": {"type": "phone", "many": R.random() < .5},
                                                 "company": {"type": "link", "to": "company"}, "born": {"type": R.choice(["date", "datetime", "text"])}}},
         "deal": {"title": "name", "value": "amount", "fields": {
             "name": {"type": "text"}, "company": {"type": "link", "to": R.choice(["company", ["company", "contact"]])}, "contacts": {"type": "link", "to": "contact", "many": True}, "owner": {"type": "person"},
             "stage": {"type": "stage", "options": [{"name": "new", "kind": "open", "p": .1, "stale_days": 7}, {"name": "won", "kind": "won"}, {"name": "lost", "kind": "lost"}]},
             "amount": {"type": "money"}, "close": {"type": "date", "deadline": True}}}}
    if R.random() < .6:  # formulas that read each other, across objects
        o["company"]["fields"]["deals"] = {"type": "formula", "sql": R.choice(["(SELECT count(*) FROM deal d WHERE d.company=company.id)", "(SELECT sum(half) FROM deal d WHERE d.company=company.id)", "nosuch+1"])}
    if R.random() < .6:
        o["deal"]["fields"]["half"] = {"type": "formula", "sql": R.choice(["amount/2.0", "(SELECT deals FROM company c WHERE c.id=deal.company)"])}
    if R.random() < .4:
        o["deal"]["fields"]["price"] = dict(o["deal"]["fields"].pop("close"), was="close")
    if R.random() < .2:
        o["person"] = dict(o.pop("contact"), was="contact")
        o["deal"]["fields"]["contacts"]["to"], o["deal"]["fields"]["company"]["to"] = "person", "company"
    elif R.random() < .2:
        del o["deal"]
        o["company"]["fields"].pop("deals", None)
    return {"format": "horseman/1", "name": "X", "timezone": "America/New_York", "people": [{"id": "ana", "name": "Ana"}, {"id": "sam", "name": "Sam"}], "objects": o}


def value(R, k):
    if R.random() < .07:
        return R.choice([None, "", []])
    return R.choice({"name": NAMES, "domain": ["a.example", "A.example"], "size": [1, 5.0, 2.5, "7", "big", 1e16, True], "owner": ["ana", "zed"], "flag": [True, "yes"],
                     "email": ["a@x.example", "A@x.example", ["b@x.example", "B@x.example"], ["d@x.example", 3]], "phone": ["+1 212 555 0100", ["1", "2"], 5], "company": IDS,
                     "contacts": [R.sample(IDS, 2), [R.choice(IDS)] * 2, R.choice(IDS)], "born": ["2020-01-01", "2020-02-30", "2020-01-01T10:00:00Z"], "stage": ["new", "won", "lost", "old"],
                     "amount": [100, 2.5, "30", "x", 2 ** 70], "close": ["2026-01-02", "bad"], "gone": ["?", 1]}[k])


def history(R):
    evs, txs, acts, tasks = [], ["tx_0"], ["act_%d" % i for i in range(5)], ["task_%d" % i for i in range(4)]
    for k in range(R.randint(3, 50)):
        # times that collide and run backwards, as they do when two people's files meet
        t, w, tx = "2025-%02d-0%dT0%d:00:00.%06dZ" % (R.randint(1, 12), R.randint(1, 9), R.randint(0, 9), R.randint(0, 2)), R.choice(["ana", "sam"]), "tx_%d" % k
        for n in range(R.choice([1, 1, 1, 2, 4])):
            op, i = R.choice(["put"] * 8 + ["act"] * 3 + ["task"] * 2 + ["del", "res", "merge", "undo", "sync", "ran", "schema", "purge" if R.random() < .4 else "what"]), R.choice(IDS)
            e = {"t": t, "w": w, "tx": tx, "n": n, "op": op}
            if R.random() < .3:
                e["src"] = R.choice(["page", "gmail:1", "rule:r1"])
            if R.random() < .2:
                e["at"] = R.choice(["2024-05-06", "2025-01-02T03:04:05Z"])
            if op == "put":
                fs = FIELDS[i.split("_")[0]]
                e.update(id=i, set={f: value(R, f) for f in R.sample(fs, R.randint(1, len(fs)))})
                if R.random() < .6:
                    e["o"] = i.split("_")[0]
                for m in ("add", "rm"):
                    f = R.choice(["email", "phone", "contacts"])
                    if f in fs and R.random() < .3:
                        e[m] = {f: value(R, f)}
                if R.random() < .2:
                    e["ext"] = R.choice([["hubspot:1"], ["hubspot:1", "s:1"]])
            elif op == "act":
                e.update(id=R.choice(acts), kind=R.choice(["call", "note"]), text=R.choice(NAMES), on=R.choices(IDS, k=R.randint(0, 3)))
            elif op == "task":
                e.update(id=R.choice(tasks), set={"title": R.choice(NAMES), "due": R.choice([None, "2025-06-01"])} if R.random() < .7 else {"done": "2025-07-01"})
                if R.random() < .7:
                    e["on"] = R.choices(IDS, k=R.randint(0, 2))
            else:
                e.update({"del": {"id": R.choice(IDS + acts + tasks)}, "res": {"id": R.choice(IDS + acts + tasks)}, "merge": {"id": i, "from": R.choice([x for x in IDS if x != i and x[:4] == i[:4]])}, "undo": {"target": R.choice(txs)},
                          "purge": {"ids": R.sample(IDS + acts, R.randint(0, 2))}, "ran": {"txs": txs[-2:]}, "sync": {"system": "stripe", "cursor": R.choice([None, "9"])}, "schema": {"old": {}}}.get(op, {}))
            if op == "merge" and R.random() < .5:  # merged away here, brought back elsewhere
                evs.append(dict(e, n=n + 50, op="res", id=e["from"]))
            if R.random() < .05:
                e[R.choice(["t", "w", "tx", "n", "op", "id", "set", "on", "ext", "at", "src", "o"])] = R.choice(JUNK)
            evs.append(e)
        txs.append(tx)
    return evs


def write(R, d, evs):
    out = {"ana": [], "sam": []}
    for e in evs:
        x = json.dumps(e, ensure_ascii=R.random() < .5)
        if R.random() < .02:
            x = R.choice([x[:-3], "[1]", "", x + " x", "\ufeff" + x, "  " + x + " "])
        out["ana" if e["w"] == "ana" else "sam"].append(x)
        if R.random() < .03:
            out["sam"].append(x)  # a sync tool's second copy
    os.makedirs(os.path.join(d, "log"))
    for w, L in out.items():
        with open(os.path.join(d, "log", w + ".jsonl"), "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")


def state(c):
    out = {k: list(getattr(c, k).items()) for k in ("recs", "acts", "tasks", "redirect", "txs", "uniq", "titles", "exts", "syncs")}
    out.update({k: sorted(getattr(c, k)) for k in ("purged", "undone", "ran", "srcs")}, unfit=sorted(c.unfit.items(), key=repr), changes=c.changes, bad=c.bad, last_t=c.last_t, out=c.out)
    return {k: repr(v) for k, v in out.items()}


ASK = ["SELECT * FROM {0}", "SELECT count(*) FROM {0}", "SELECT count(*) FROM (SELECT 1 FROM {0})", "SELECT * FROM {0} a JOIN links l ON l.from_id=a.id", "WITH z AS (SELECT * FROM {0}) SELECT count(*) FROM z",
       "WITH tasks AS (SELECT * FROM {0}) SELECT count(*) FROM tasks", "SELECT id FROM {0} WHERE id IN (SELECT record_id FROM activity_on)", "SELECT EXISTS(SELECT 1 FROM {0})", "SELECT * FROM changes", "SELECT * FROM activities",
       "SELECT * FROM tasks t LEFT JOIN task_on o ON o.task_id=t.id", "SELECT * FROM external", "SELECT * FROM records", "SELECT * FROM syncs", "SELECT name, sql FROM sqlite_master", "SELECT count(*) FROM {1}",
       "SELECT * FROM {0} WHERE name=:x", "SELECT nosuch FROM {0}", "SELECT 1; SELECT 2", "DELETE FROM tasks", "PRAGMA user_version=3", "EXPLAIN QUERY PLAN SELECT * FROM {0}", "-- why\nSELECT count(*) FROM {0}"]


def do(R, objs):
    """One thing to do or ask, from a random choice made once and used on both."""
    o, i, j = R.choice(objs), R.choice(IDS), R.choice(IDS)
    if R.random() < .5:
        q, n = R.choice(ASK).format(o, o.upper()), R.choice([2, 500])
        return lambda c: c.select(q, n, {"x": "Acme"})
    op = R.choice([{"do": "add", "object": o, "set": {"name": R.choice(NAMES)}, "force": R.random() < .5, "ext": R.choice([None, {"hubspot": "1"}])}, {"do": "set", "ref": i, "set": {"name": R.choice(NAMES)}},
                   {"do": "log", "kind": "call", "text": "hello", "on": [i], "source": R.choice([None, "gmail:1"])}, {"do": "delete", "ref": R.choice([i, "act_1", "task_1"])}, {"do": "restore", "ref": i},
                   {"do": "merge", "keep": i, "drop": j}, None, None])
    if op:
        return lambda c: c.run([json.loads(json.dumps(op))])
    ref, words = R.choice(NAMES + ["a@x.example", "hubspot:1"]), R.choice(NAMES + ["hello", "2125550100", "acmee"])
    return R.choice([lambda c: c.lookup(ref), lambda c: c.search(words), crm.brief_data])


class Same(unittest.TestCase):
    def setUp(self):
        warnings.simplefilter("ignore", ResourceWarning)  # databases that end with the CRM they belong to

    def test_random_histories(self):
        for seed in range(int(os.environ.get("MANY", 400))):
            R, got = random.Random(seed), []
            d = tempfile.mkdtemp()
            try:
                s = design(R)
                write(R, d, history(R))
                steps = [do(R, list(s["objects"])) for _ in range(R.randint(1, 7))]
                for kind in (Plain, crm.Crm):
                    ids, clock = random.Random(seed), iter(range(10 ** 5, 10 ** 6))
                    with mock.patch.object(crm, "secrets", ids), mock.patch.object(crm, "utc", lambda dt: "2026-01-01T00:00:00.%dZ" % next(clock)), \
                            mock.patch.object(crm, "sound", sound if kind is Plain else crm.sound), mock.patch.object(crm, "norm_title", norm_title if kind is Plain else crm.norm_title):
                        c, L = kind(d, "ana", json.loads(json.dumps(s))), []
                        if seed % 2:  # with everything worked out before the first step, and without
                            L.append(state(c))
                        for f in steps:
                            try:
                                L.append(repr(f(c)))
                            except Exception as x:  # what stops one must stop the other, in the same words
                                L.append(repr(x))
                        got.append(L + [state(c), list(c.db().iterdump()), c.formula_errors])
                self.assertEqual(got[0], got[1], "seed %d" % seed)
            finally:
                shutil.rmtree(d)

    def test_sound(self):
        R = random.Random(1)
        pool, yes = [e for s in range(20) for e in history(random.Random(s))], 0
        keys = ["t", "w", "tx", "n", "op", "id", "set", "add", "rm", "on", "ext", "at", "src", "o", "text", "kind", "from", "ids", "txs", "target", "system"]
        for _ in range(20000):
            e = dict(R.choice(pool))
            for k in R.sample(keys, R.randint(0, 2)):
                e[k] = R.choice(JUNK)
            yes += bool(sound(e))
            self.assertEqual(bool(crm.sound(e)), bool(sound(e)), e)
        self.assertTrue(5000 < yes < 19000)

    def test_an_odd_id_does_not_stop_everything(self):
        d = tempfile.mkdtemp()
        try:
            write(random.Random(1), d, [{"t": "2025-01-01T00:00:00Z", "w": "ana", "tx": "tx_1", "n": 0, "op": "undo", "target": "tx_9", "id": ["a"]}])
            self.assertEqual(crm.Crm(d, "ana", design(random.Random(3))).bad, ["ana.jsonl line 1"])
        finally:
            shutil.rmtree(d)

    def test_only_what_a_query_reads(self):
        d = tempfile.mkdtemp()
        try:
            s = design(random.Random(3))
            s["objects"]["company"]["fields"]["deals"] = {"type": "formula", "sql": "(SELECT count(*) FROM deal d WHERE d.company=company.id)"}
            s["objects"]["deal"]["fields"].pop("half", None)
            c = crm.Crm(d, "ana", s)
            c.run([{"do": "add", "object": "company", "set": {"name": "Acme"}, "as": "a"}, {"do": "add", "object": "deal", "set": {"name": "Roof", "company": "$a"}}])
            self.assertEqual(c.select("SELECT count(*) FROM DEAL")[1], [(1,)])
            self.assertEqual(c._has, {"deal"})
            c.select("SELECT * FROM links")
            self.assertEqual(c._has, {"deal", "links"})
            self.assertEqual(c.select("SELECT deals FROM company")[1], [(1,)])
            c._db = None
            c.select("SELECT name FROM company")
            self.assertEqual(c._has, {"company", "deal"})  # its formula counts deals
            with mock.patch.object(c, "_reads", lambda *a: None):  # a SQLite that can't say
                self.assertEqual(c.select("SELECT count(*) FROM records")[1], [(2,)])
            self.assertEqual(c._has, crm.SYSTEM | set(c.objects))
        finally:
            shutil.rmtree(d)

    @unittest.skipIf(os.name == "nt", "needs a shell's pipes")
    def test_the_quick_exit_keeps_output_and_codes(self):
        d = os.path.join(tempfile.mkdtemp(), "crm")
        try:
            with open(d + ".json", "w") as f:
                json.dump(design(random.Random(3)), f)
            q = " ".join('"%s"' % x for x in (sys.executable, PY))
            sh = lambda x: subprocess.run(x.format(c=q, d='--dir "%s"' % d), shell=True, capture_output=True, text=True)
            self.assertEqual(sh('{c} init {d} --schema "%s.json"' % d).returncode, 0)
            sh("echo '[%s]' | {c} batch --as ana {d}" % ",".join('{{"do":"add","object":"company","set":{{"name":"%s %d"}},"force":true}}' % ("n" * 60, i) for i in range(900)))
            r = sh("{c} export company /dev/null {d} && {c} sql 'SELECT * FROM company' --limit 5000 --json {d}")
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertEqual(len(json.loads(r.stdout.split("\n", 1)[1])), 900)  # more than a pipe holds
            self.assertEqual(sh("{c} get nosuch {d}").returncode, 2)
            self.assertEqual(sh("{c} brief {d} >&-").returncode, 0)
            self.assertEqual(sh("{c} sql 'SELECT * FROM company' --limit 5000 {d} | head -1").stderr, "")
        finally:
            shutil.rmtree(os.path.dirname(d))


if __name__ == "__main__":
    unittest.main()
