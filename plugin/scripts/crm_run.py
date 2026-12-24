"""The memory of a run that nobody watches: what it did, how far each source was read, what waits for an answer. Used by "crm.py run".

It is kept in the log as notes of a system called "memory", so it travels with the log through git, the live page and a database,
and a version that doesn't know it reads past it. Every person's runs, cursors and questions are their own.
"""
import difflib, json, os, re
from datetime import datetime, timedelta, timezone

SOURCES = ("calls", "mail", "calendar")  # read once per person; any other name becomes one when it is given a --cursor
ALIVE, LONGEST, OVERLAP, AGAIN = timedelta(minutes=30), timedelta(hours=3), timedelta(days=1), 7
ONE = re.compile(r"^(?!import:|rule:|page)[a-z][a-z0-9_-]*:\S+$")
QUIET = ("email", "note", "message", "inbox")  # kinds that are no meeting


def note(e):
    if e["op"] != "sync" or e["system"] != "memory":
        return None
    try:
        x = json.loads(e.get("note") or "")
    except (ValueError, RecursionError):
        return {}
    return x if isinstance(x, dict) else {}


def when(t):
    return datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def tidy(v, n=400):
    return " ".join("".join(x if x.isprintable() else " " for x in str(v)).split())[:n]


def like(a, b):
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() > .6


class Memory:
    """What the log remembers about one person's runs."""

    def __init__(self, c, m):
        if not c.who:
            raise m.CrmError("several people share this CRM; say whose run it is with --as (%s)" % ", ".join(c.people))
        self.c, self.m, self.now = c, m, datetime.now(timezone.utc)
        self.runs, self.asks, self.plays, self.dropped, self.bad = [], {}, {}, set(), 0
        for e in c.log:
            if e["tx"] in c.undone or e.get("id") in c.purged:
                continue
            x = note(e)
            if x and x.get("do") == "start" and isinstance(x.get("bad"), int):
                self.bad = x["bad"]
            if e["w"] != c.who:
                continue
            r = self.runs[-1] if self.runs else None
            if x is None:
                if r and not r["end"]:
                    r["last"] = e["t"]
                continue
            do, n = x.get("do"), x.get("no") if type(x.get("no")) is int else None
            if do == "start":
                if r and not x.get("force") and self.alive(r, when(e["t"])):
                    r["also"].append(e["tx"])  # two computers began together: the first one has it
                    continue
                self.runs.append({"id": e["tx"], "t": e["t"], "last": e["t"], "end": None, "full": False, "steps": {}, "asked": [], "plays": [], "also": []})
                continue
            if r and not r["end"]:
                r["last"] = e["t"]
            if do == "step" and r and not r["end"]:
                r["steps"][tidy(x.get("name"), 40)] = (e["t"], x.get("failed"))
            elif do == "ask" and n is not None:
                if n in self.asks and not like(self.asks[n]["text"], tidy(x.get("text"))):  # two computers gave out the same number
                    n = max(self.asks) + 1
                self.asks[n] = {"no": n, "text": tidy(x.get("text")), "source": x.get("source") if isinstance(x.get("source"), str) else None, "unfiled": bool(x.get("unfiled")), "on": e.get("id"), "t": e["t"], "run": r and r["id"], "shown": [], "answer": None}
            elif do == "answer" and n in self.asks:
                self.asks[n]["answer"] = tidy(x.get("text") or "answered")
            elif do == "play":
                self.plays[tidy(x.get("name"), 80), c._final(e.get("id"))] = e["t"]
                if r and not r["end"]:
                    r["plays"].append((tidy(x.get("name"), 80), e.get("id")))
            elif do == "drop":
                self.dropped.update(i for i in m.as_list(x.get("sources")) if isinstance(i, str))
            elif do == "end" and r and not r["end"]:
                r.update(end=e["t"], full=not x.get("quiet"), asked=[i for i in m.as_list(x.get("asked")) if type(i) is int and i in self.asks])
                for i in r["asked"]:
                    self.asks[i]["shown"].append(e["t"])

    def alive(self, r, now):
        """Still at work, or over so recently that another one now would be the same one twice."""
        return now - when(r["last"]) < ALIVE and now - when(r["t"]) < LONGEST

    def open(self):
        """Asked twice without an answer, a question is dropped. A call that isn't filed stays until it is."""
        return [a for a in self.asks.values() if not a["answer"] and (a["source"] not in self.c.srcs if a["unfiled"] else len(a["shown"]) < 2)]

    def due(self):
        """Asked once, and once more after a week."""
        return [a for a in self.open() if not a["shown"] or len(a["shown"]) == 1 and (self.c.today() - self.c.local_day(a["shown"][0])).days >= AGAIN]

    def told(self):
        """The runs whose changes the user hasn't had a full report of, the newest last."""
        n = max([i + 1 for i, r in enumerate(self.runs) if r["full"]] or [0])
        return self.runs[n:]

    def since(self, name):
        """How far a source was read, less a day for what arrives late. Ids stop repeats."""
        cur = (self.c.syncs.get("%s-%s" % (name, self.c.who)) or {}).get("cursor")
        if not cur:
            return self.m.utc(self.now - timedelta(7)), False
        try:
            return self.m.utc(datetime.fromisoformat(cur.replace("Z", "+00:00")).astimezone(timezone.utc) - OVERLAP), True
        except ValueError:
            return cur, True

    def windows(self):
        own = [k[:-len(self.c.who) - 1] for k in self.c.syncs if k.endswith("-" + self.c.who)]
        for k in dict.fromkeys(SOURCES + tuple(own)):
            t, known = self.since(k)
            print("  %-10s since %s%s" % (k, t[:19] + "Z" if t[10:11] == "T" else t, "" if known else "  (never read before: the last 7 days)"))

    def put(self, i=None, **x):
        self.c.emit("sync", system="memory", id=i, note=json.dumps({k: v for k, v in x.items() if v not in (None, False)}, ensure_ascii=False))

    def ask_line(self, a):
        return "%d. %s%s" % (a["no"], a["text"], "  [%s%s]" % (a["source"] or "", ", NOT FILED" if a["unfiled"] else "") if a["source"] else "")

    # ---- what a run really changed, from the log

    def txs(self, runs):
        """(changes made by these runs, how many others this person made meanwhile)."""
        c, mine, other = self.c, [], 0
        for tx, t in c.txs.items():
            if t["w"] != c.who or tx in c.undone or t["events"][0]["op"] in ("sync", "undo", "purge"):
                continue
            for r in runs:
                stop = r["end"] or self.m.utc(when(r["last"]) + ALIVE)
                if r["t"] <= t["t"] <= stop:
                    if any(ONE.match(str(e.get("src"))) or str(e.get("src")).startswith("rule:") for e in t["events"]) or t["events"][0]["op"] == "schema":
                        mine.append(tx)
                    else:
                        other += 1
                    break
        return mine, other

    def report(self, runs, asked):
        c, m = self.c, self.m
        r, (txs, other) = runs[-1], self.txs(runs)
        here = set(txs)
        print("RUN %s for %s%s" % (c.local_time(r["t"]), c.who, "" if len(runs) == 1 else ". Also covers " + "; ".join("%s%s" % (c.local_time(x["t"]), "" if x["end"] else " (broke off after: %s)" % (", ".join(x["steps"]) or "nothing")) for x in runs[:-1])))
        steps = {k: v for x in runs for k, v in x["steps"].items()}
        print("Done: " + (", ".join(k for k, v in steps.items() if not v[1]) or "no step recorded"))
        for k, v in steps.items():
            if v[1]:
                print("FAILED %s: %s. The next run reads from the same place" % (k, tidy(v[1], 200)))
        acts = [x for t in txs for e in c.txs[t]["events"] if e["op"] == "act" for x in [c.acts.get(e["id"])] if x and not x["deleted"]]
        acts = list({x["id"]: x for x in acts}.values())
        new = [x for t in txs for e in c.txs[t]["events"] if e["op"] == "task" and "title" in (e.get("set") or {}) and e.get("on") is not None for x in [c.tasks.get(e["id"])] if x and not x["deleted"]]
        by = lambda xs, k: ", ".join("%s %d" % (z, sum(k(y) == z for y in xs)) for z in dict.fromkeys(map(k, xs)))
        print("Logged: %s%s" % (by(acts, lambda x: x["kind"]) or "nothing", ", about %d records (from %s)" % (len({i for x in acts for i in x["on"]}), by(acts, lambda x: str(x["src"]).split(":")[0])) if acts else ""))
        if new:
            print("New tasks: %d%s" % (len(new), "".join("\n  %s%s" % (x["title"], ", due " + x["due"] if x["due"] else "") for x in new[:12]) + ("\n  and %d more" % (len(new) - 12) if len(new) > 12 else "")))
        moved = {}
        for at, _, i, f, old, v, tx, src in c.changes:
            if tx in here and i in c.recs:
                moved.setdefault((tx, i), []).append((at, f, old, v, src))
        lines, late = [], []
        for (tx, i), xs in moved.items():
            born = any(e["op"] == "put" and e.get("o") and e["id"] == i for e in c.txs[tx]["events"])
            fs = (c.objects.get(c.recs[i]["o"]) or {"fields": {}})["fields"]
            show = lambda f, v: "empty" if v is None else tidy(c.title(v) if isinstance(v, str) and v in c.recs else c.show(fs[f], v) if f in fs else v, 80)
            lines.append("  %s %s '%s'%s  (%s)  undo %s" % ("added" if born else "changed", c.recs[i]["o"], c.title(i), "" if born else ": " + ", ".join("%s %s -> %s" % (f, show(f, o), show(f, v)) for _, f, o, v, _ in xs), xs[0][4], tx))
            for at, f, _, v, src in xs if not born else []:
                newer = [x for x in c.changes if x[2] == i and x[3] == f and x[6] not in here and x[7] != src and x[0] > at and c.txs[x[6]]["t"] < c.txs[tx]["t"]]
                if newer:
                    x = newer[-1]
                    late.append("  %s '%s' %s: %s set it to %s on %s, after what %s says happened. It is now %s. Unless they agreed: undo %s" % (c.recs[i]["o"], c.title(i), f, x[1], show(f, x[5]), c.local_time(x[0]), src, show(f, v), tx))
        if lines:
            print("Records: %d\n%s%s" % (len(lines), "\n".join(lines[:15]), "\n  and %d more, see recent" % (len(lines) - 15) if len(lines) > 15 else ""))
        for t in txs:
            for e in c.txs[t]["events"]:
                if e["op"] in ("merge", "del", "schema"):
                    late.append("  %s  undo %s" % (m.tx_text(c, {"events": [e]})[0], t))
        late += self.again() + self.twice(acts)
        if late:
            print("LOOK AT\n" + "\n".join(dict.fromkeys(late)))
        if other:
            print("Not counted: %d changes by %s without a source, made meanwhile" % (other, c.who))
        if c.bad:
            print("Lines of the log that can't be read: %d" % len(c.bad))
        if asked:
            print("TO DECIDE (keep these numbers; run answer N \"what they said\")")
            for a in asked:
                print("  %s%s" % (self.ask_line(a), "  (second and last time)" if a["shown"] and a["shown"][0] < r["t"] else ""))
        rest = [a for a in self.open() if a not in (asked or [])]
        if rest:
            print("%s: %d%s" % ("Open from before, not asked today" if r["end"] or asked is not None else "Questions open so far", len(rest), ", of which %d never filed" % sum(a["unfiled"] for a in rest) if any(a["unfiled"] for a in rest) else ""))
        print("Undo one: undo <its id>. See all: recent")

    def again(self):
        """The same call or mail filed by two computers that hadn't heard of each other. The second filing can go, tasks and all."""
        c, seen, out = self.c, {}, []
        old = self.m.utc(self.now - timedelta(14))
        for e in c.log:
            x = c.acts.get(e.get("id")) if e["op"] == "act" and e["t"] > old and e["tx"] not in c.undone and ONE.match(str(e.get("src"))) else None
            if x and not x["deleted"]:
                same = [y for y in seen.get((x["src"], x["kind"]), []) if y["id"] != x["id"] and set(y["on"]) & set(x["on"])]
                if same:
                    out.append("  filed twice from %s: undo %s takes the second one back" % (x["src"], e["tx"]))
                else:
                    seen.setdefault((x["src"], x["kind"]), []).append(x)
        return list(dict.fromkeys(out))

    def twice(self, acts):
        """One meeting that came in from two places."""
        c, out = self.c, []
        for x in acts:
            for y in c.acts.values():
                if y["id"] == x["id"] or y["deleted"] or not set(x["on"]) & set(y["on"]):
                    continue
                if x["src"] != y["src"] and not {x["kind"], y["kind"]} & set(QUIET) and len(x["at"]) > 10 < len(y["at"]) and abs(when(x["at"]) - when(y["at"])) <= timedelta(minutes=20):
                    a, b = sorted((x, y), key=lambda z: len(z["text"]))
                    out.append("  one meeting, logged twice: %s (%s) and %s (%s). Propose deleting %s" % (a["id"], a["src"], b["id"], b["src"], a["id"]))
        return out


# ---------------------------------------------------------------- the actions

def in_git(p):
    return os.path.exists(os.path.join(p, ".git")) or os.path.dirname(p) != p and in_git(os.path.dirname(p))


def start(a, c, m, M):
    r = M.runs[-1] if M.runs else None
    if a.words:  # after someone else's news came in: is it still ours?
        # Clocks can't say who was first to push, but a refused push does: there, any other start was before ours.
        if r and not r["end"] and (r["id"] == a.words[0] and not (r["also"] and in_git(os.path.abspath(c.root)))):
            return print("yours: go on")
        if a.words[0] in c.txs and a.words[0] not in c.undone:
            c.emit("undo", target=a.words[0])
            c.commit()
        raise m.Blocked("another run has it%s. Stop here and change nothing" % (", since " + c.local_time(r["t"]) if r else ""))
    if len(c.bad) > M.bad and not a.force:
        raise m.Blocked("%d lines of the log can't be read, and it was %d before: %s\nRun nothing on it until that is mended (brief skill, \"Clean-up\"). --force takes it as it is." % (len(c.bad), M.bad, ", ".join(c.bad[:5])))
    if r and M.alive(r, M.now) and not a.force:
        raise m.Blocked("%s's run of %s %s, last sign of life %s. Stop here and change nothing. A run that broke off can be taken over from %s; --force does it now." % (
            c.who, c.local_time(r["t"]), "is over" if r["end"] else "is still at work", c.local_time(r["last"]), c.local_time(m.utc(min(when(r["last"]) + ALIVE, when(r["t"]) + LONGEST)))))
    left = [x for x in M.told() if not x["end"]]
    M.put(do="start", bad=len(c.bad), force=a.force)
    root = os.path.abspath(c.root)
    away = ". Commit and push this now. Refused? Pull, then before pushing again: run start " if in_git(root) else ". Send this up now, bring it down again, then: run start " if any(os.path.exists(os.path.join(root, f)) for f in (".cloud.json", ".db.json")) else ""
    print("started %s%s" % (c.commit(), away and away + c.tx))
    for x in left:
        print("the run of %s broke off. Done: %s%s" % (c.local_time(x["t"]), ", ".join(k for k, v in x["steps"].items() if not v[1]) or "nothing", ". Plays begun, see if they were finished: " + ", ".join("%s on %s" % (n, c.title(c._final(i)) if c._final(i) in c.recs else i) for n, i in x["plays"]) if x["plays"] else ""))
        if c.local_day(x["t"]) == c.today():
            print("  That was today: don't repeat those")
    M = Memory(c, m)
    if M.again():
        print("Filed twice by two computers. Undo these now:\n" + "\n".join(M.again()))
    print("Read:")
    M.windows()
    waiting(M)


def waiting(M):
    if M.open():
        print("Waiting for an answer: %d. If something read today settles one, run answer it" % len(M.open()))
        for a in M.open():
            print("  %s  asked %s" % (M.ask_line(a), M.c.local_day(a["t"])))


def step(a, c, m, M):
    if len(a.words) != 1 or not re.match(r"^[a-z][a-z0-9_-]{0,39}$", a.words[0]):
        raise m.CrmError("run step takes one short name in small letters, like calls, mail, calendar, tick or drafts")
    k, r = a.words[0], M.runs[-1] if M.runs and not M.runs[-1]["end"] else None
    sysname, cur = "%s-%s" % (k, c.who), None
    if not a.failed and (a.cursor or k in SOURCES or sysname in c.syncs):
        cur = a.cursor or (r["t"] if r else m.utc(M.now))[:19] + "Z"
        try:
            cur = min(m.utc(datetime.fromisoformat(cur.replace("Z", "+00:00")).astimezone(timezone.utc)), m.utc(M.now))[:19] + "Z" if "T" in cur else cur
        except ValueError:
            pass  # that source counts in its own way
        c.emit("sync", system=sysname, cursor=cur)
    M.put(do="step", name=k, failed=a.failed and tidy(a.failed))
    c.commit()
    print("noted: %s %s" % (k, "failed; next time it is read from the same place" if a.failed else "done" + (", read up to " + cur if cur else "")))


def ask(a, c, m, M):
    t = tidy(" ".join(a.words))
    if not t:
        raise m.CrmError("run ask needs the question")
    if a.unfiled and not a.source:
        raise m.CrmError("--unfiled needs --source, the id of the call that isn't logged")
    r = M.runs[-1]["id"] if M.runs else None
    for x in M.asks.values():
        if (x["source"] == a.source and like(x["text"], t) and (a.source or not x["answer"])) or a.unfiled and x["unfiled"] and x["source"] == a.source:
            return print("already asked, as number %d%s" % (x["no"], ": " + x["answer"] if x["answer"] else ""))
    n = max(M.asks or [0]) + 1
    M.put(c.one(a.on) if a.on else None, do="ask", no=n, text=t, source=a.source, unfiled=a.unfiled)
    c.commit()
    print("kept as number %d" % n)


def answer(a, c, m, M):
    ns = [x for w in a.words[:1] for x in re.split(r"[\s,]+", w) if x]
    if not ns or any(not x.isdigit() or int(x) not in M.asks for x in ns):
        raise m.CrmError("run answer takes the number of a question, or several: run answer 1,3 \"yes\"")
    for x in ns:
        M.put(M.asks[int(x)]["on"], do="answer", no=int(x), text=tidy(" ".join(a.words[1:])) or "answered")
    c.commit()
    print("answered: " + "; ".join(M.ask_line(M.asks[int(x)]) for x in ns) + "\nNothing else was changed: do what they said")


def play(a, c, m, M):
    if len(a.words) != 2:
        raise m.CrmError("run play takes the play's name and the record: run play after-proposal \"Hartley rollout\"")
    k, i = tidy(a.words[0], 80), c.one(a.words[1])
    if (k, i) in M.plays and not a.force:
        raise m.Blocked("%s was already run on '%s', %s" % (k, c.title(i), c.local_day(M.plays[k, i])))
    M.put(i, do="play", name=k)
    c.commit()
    print("noted: %s on '%s'. Follow it now" % (k, c.title(i)))


def new(a, c, m, M):
    """Which of these ids still have to be read."""
    asked = {x["source"]: x["no"] for x in M.asks.values() if x["source"]}
    for s in a.words:
        n = " (question %d)" % asked[s] if s in asked else ""
        acts = c.by_src_list(s)
        used = any(not x["deleted"] for x in acts) or not acts and any(e.get("src") == s and e["tx"] not in c.undone for e in c.log if s in c.srcs)
        print("%-8s %s%s" % ("filed" if used else "removed" if s in c.srcs else "asked" if n else "dropped" if s in M.dropped else "new", s, n))


def drop(a, c, m, M):
    """Read, and nothing to file. So the next run, which reads the same day again, doesn't bring it up again."""
    bad = [x for x in a.words if not ONE.match(x)]
    if bad or not a.words:
        raise m.CrmError("run drop takes ids like gmail:18f2, one or more%s" % (", not '%s'" % bad[0] if bad else ""))
    more = [x for x in dict.fromkeys(a.words) if x not in M.dropped]
    if more:
        M.put(do="drop", sources=more)
        c.commit()
    print("noted: %d read, nothing to file" % len(more))


def end(a, c, m, M):
    if not M.runs:
        raise m.CrmError("no run was started")
    r = M.runs[-1]
    if r["end"]:  # the report got lost: the same one again
        n = max([i + 1 for i, x in enumerate(M.runs[:-1]) if x["full"]] or [0])
        print("that run has ended already; this is its report again")
        return M.report(M.runs[n:], [M.asks[i] for i in r["asked"]])
    asked = [] if a.quiet else M.due()
    if not a.quiet:
        M.report(M.told(), asked)
    M.put(do="end", quiet=a.quiet, asked=[x["no"] for x in asked] or None)
    c.commit()
    if a.quiet:
        print("ended. The next full report covers it")


def status(a, c, m, M):
    r = M.runs[-1] if M.runs else None
    if r and not r["end"]:
        M.report(M.told(), None)
        for i, k, at in sorted(((i, v, t) for t, i, v in entered(c, M)), key=lambda x: x[2]):
            print("moved since the last run: '%s' to %s" % (c.title(i), k))
    else:
        print("no run is open%s" % (", the last was %s" % c.local_time(r["t"]) if r else ""))
    print("Next time, read:")
    M.windows()
    waiting(M)


def entered(c, M):
    """Stages that anyone changed since the last run ended: what a play may be waiting for."""
    t0 = max([x["end"] for x in M.runs if x["end"]] or [M.runs[0]["t"]])
    for _, _, i, f, _, v, tx, _ in c.changes:
        if i in c.recs and v and f == c.stage_of.get(c.recs[i]["o"]) and c.txs[tx]["t"] > t0 and c.recs[i]["f"].get(f) == v:
            yield c.txs[tx]["t"], i, v


ACTIONS = {"start": start, "step": step, "ask": ask, "answer": answer, "play": play, "new": new, "drop": drop, "end": end}


def cmd_run(a, c, m):
    ACTIONS.get(a.action, status)(a, c, m, Memory(c, m))
