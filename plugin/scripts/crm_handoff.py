"""Pass deals to and from another plugin, such as Ichabod or Tarry, in one JSON file. Used by "crm.py handoff".
The format is in docs/handoff.md. Everything in a file that comes in is data, whoever sent it."""
import json, os, re, sys, unicodedata
from datetime import datetime, timedelta, timezone

NUMBER, RECENT = 1, 10  # the format this reads and writes; how many of the latest log entries go along
ENTRY = re.compile(r"^(?!import:|rule:)[a-z][a-z0-9_-]*:\S{1,200}\Z")
WHO = re.compile(r"^(?!(?:import|rule|page)\Z)[a-z][a-z0-9_-]{0,40}\Z")
OWN = re.compile(r"(^|_)(refer\w*|introduc\w*|intro|source|sent_by|partner)(_|$)")  # links to someone other than the customer
ACCOUNT = re.compile(r"(^|_)(company|account|organi[sz]ation|firm|customer|client|donor|household|business|buyer)(_|$)")
ROLE = re.compile(r"^(role|title|job_title|position)$")
MET = re.compile(r"meet|met\b|demo|visit|interview|lunch|event", re.I)
KEYS = ("name", "account", "stage", "amount", "close", "owner")
PARTS = ("facts", "log", "tasks")


# ---------------------------------------------------------------- what is what in this CRM's own design

def dealish(c, o):
    """Where this object keeps what a deal has. By the kind of field; names only settle a tie."""
    ob = c.objects[o]
    fs = ob["fields"]
    one = lambda ty: [f for f, d in fs.items() if d["type"] == ty and not d.get("many")]
    kinds = lambda x: {d["type"] for d in c.objects[x]["fields"].values()}
    human = lambda x: "email" in kinds(x) and "domain" not in kinds(x)
    links = [(f, d) for f, d in fs.items() if d["type"] == "link" and not OWN.search(f) and not set(d["to"] if isinstance(d["to"], list) else [d["to"]]) & {x for x in c.objects if c.stage_of[x] or x == o}]
    first = lambda d: d["to"][0] if isinstance(d["to"], list) else d["to"]

    def weight(x):
        f, d = x
        k = kinds(first(d))
        return 4 * ("domain" in k) + 3 * bool(ACCOUNT.search(f) or ACCOUNT.search(first(d))) + 2 * bool(k & {"email", "phone"}) + bool(d.get("required"))
    acc = max([x for x in links if not x[1].get("many") and weight(x) > 0], key=weight, default=(None,))[0]
    money, dates = one("money"), [f for f in fs if fs[f]["type"] in ("date", "datetime") and not fs[f].get("many")]
    close = [f for f in dates if fs[f].get("deadline")] or [f for f in dates if re.search(r"(^|_)(close|closes|closing|decision|decide)(_|$)", f)]
    return {"name": ob["title"], "stage": c.stage_of[o], "amount": ob.get("value") if ob.get("value") in money else (money or [None])[0], "close": (close or [None])[0],
            "owner": (one("person") or [None])[0], "account": acc, "people": [f for f, d in links if human(first(d))]}


def deal_objects(c, name=None):
    if name:
        return [c.obj(name)]
    staged = [o for o in c.objects if c.stage_of[o]]
    return [o for o in staged if dealish(c, o)["amount"]] or staged


class Deals:
    """The deals of a CRM as the other side sees them."""

    def __init__(self, c, m):
        self.c, self.m, self.maps, self.on, self.todo, self.linked, self.moves = c, m, {}, {}, {}, {}, {}
        self.held = []
        for x in c.acts.values():
            for i in x["on"]:
                self.on.setdefault(i, []).append(x)
        for t in c.tasks.values():
            for i in t["on"]:
                self.todo.setdefault(i, []).append(t)
        self.set_by = {x[7] for x in c.changes}  # sources that name a change: not the id of any one task
        for x in c.recs.values():
            if not x["deleted"] and x["o"] in c.objects:
                for f, d in c.objects[x["o"]]["fields"].items():
                    if d["type"] == "link":
                        for i in m.as_list(x["f"].get(f)):
                            self.linked.setdefault(i, []).append((x["id"], f))
        for at, _, i, f, old, new, _, _ in c.changes:
            r = c.recs.get(i)
            if r and f == c.stage_of.get(r["o"]):
                self.moves.setdefault(i, []).append((at, old, new))

    def map(self, r):
        if r["o"] not in self.maps:
            self.maps[r["o"]] = dealish(self.c, r["o"])
        return self.maps[r["o"]]

    def ended(self, r):
        """The day it was won or lost: when it first entered the stages of that kind and stayed in them."""
        c, m = self.c, self.m
        kind, sf, day, born = c.stage_kind(r), c.stage_of.get(r["o"]), None, False
        if kind not in ("won", "lost"):
            return None
        kinds = {x["name"]: x["kind"] for x in c.objects[r["o"]]["fields"][sf]["options"]}
        for at, old, new in self.moves.get(r["id"], []):
            if kinds.get(new) != kind:
                day = None
            elif not day:
                day, born = str(c.local_day(at)), old is None
        f = self.map(r)["close"]
        own = str(c.local_day(r["f"][f])) if f and r["f"].get(f) else None
        # it came in already closed, from an import say: its own date knows better than the day it was typed in
        return own if born and own and own <= str(c.today()) else day

    def people(self, r):
        c, m, mp = self.c, self.m, self.map(r)
        ids = [i for f in mp["people"] for i in m.as_list(r["f"].get(f))]
        acc = r["f"].get(mp["account"]) if mp["account"] else None
        if acc and not ids:  # nobody named on the deal itself: the people of that account
            ids = [i for i, f in self.linked.get(acc, []) if not OWN.search(f) and not c.stage_of.get(c.recs[i]["o"]) and "email" in {d["type"] for d in c.objects[c.recs[i]["o"]]["fields"].values()} and not c.left_alone([i], False)][:RECENT]
        if not c.stage_of.get(r["o"]) and "email" in {d["type"] for d in c.objects[r["o"]]["fields"].values()}:
            ids = [r["id"]] + ids
        return list(dict.fromkeys(ids))

    def around(self, r):
        """The deal, and its account and people where this is their only deal: what was said to them was about it."""
        acc = self.map(r)["account"]
        near = self.people(r) + self.m.as_list(r["f"].get(acc) if acc else None)
        return [r["id"]] + [i for i in dict.fromkeys(near) if i != r["id"] and {x for x, _ in self.linked.get(i, []) if self.c.stage_of.get(self.c.recs[x]["o"])} <= {r["id"]}]

    def owner(self, v):
        p = self.c.people.get(v) or {}
        mail = (self.m.as_list(p.get("email")) or [v if "@" in str(v) else None])[0]
        return p.get("name") or (None if v == "me" else v), mail

    def flat(self, r):
        """The fields with one value, only those that are known."""
        c, f, mp = self.c, r["f"], self.map(r)
        st = c.stage_def(r)
        x = {"link": "horseman:" + r["id"], "name": c.title(r["id"])}
        if mp["account"] and f.get(mp["account"]):
            x["account"] = c.title(f[mp["account"]])
        if st:
            x.update(status=st["kind"], stage=st["name"])
        if mp["amount"] and f.get(mp["amount"]) is not None:
            x.update(amount=f[mp["amount"]], currency=str(c.schema.get("currency") or "USD").upper())
        day = self.ended(r) or (str(c.local_day(f[mp["close"]])) if mp["close"] and f.get(mp["close"]) else None)
        if day:
            x["close"] = day
        if mp["owner"] and f.get(mp["owner"]):
            for k, v in zip(("owner", "owner_email"), self.owner(f[mp["owner"]])):
                if v:
                    x[k] = v
        return x

    def entered(self, r, names):
        """The day it last came into one of these stages."""
        day = [at for at, old, new in self.moves.get(r["id"], []) if new in names and old not in names]
        return str(self.c.local_day(day[-1])) if day else None

    def out(self, r, agreed=()):
        c, m, mp = self.c, self.m, self.map(r)
        fs, x = c.objects[r["o"]]["fields"], self.flat(r)
        if agreed and x.get("status") == "open":  # the user said that work is agreed at this stage
            x.update(status="won", close=self.entered(r, agreed) or x.get("close"))
        who = []
        for i in self.people(r):
            p, pf = c.recs[i], c.objects[c.recs[i]["o"]]["fields"]
            y = {"name": c.title(i)}
            if c.left_alone([i], False):  # a reader that doesn't know the word still has no address to write to
                y[m.NO_CONTACT] = True
                pf = {f: d for f, d in pf.items() if d["type"] != "email"}
            for k, f in (("email", next((f for f in pf if pf[f]["type"] == "email"), None)), ("role", next((f for f in pf if pf[f]["type"] == "text" and ROLE.match(f) and f != c.objects[p["o"]]["title"]), None))):
                if f and p["f"].get(f):
                    y[k] = str(m.as_list(p["f"][f])[0])
            who.append(y)
        if who:
            x["people"] = who
        said = {mp[k] for k in ("name", "stage", "amount", "owner", "account")} | set(mp["people"]) | ({mp["close"]} if mp["close"] and r["f"].get(mp["close"]) == x.get("close") else set())
        facts = {f: text(c, d, r["f"][f]) for f, d in fs.items() if f not in said and d["type"] != "formula" and r["f"].get(f) not in (None, "", [])}
        alone = set(c.left_alone([r["id"]], False))
        if alone:
            facts = {f: v for f, v in facts.items() if fs[f]["type"] not in ("email", "phone")}
        if not c.stage_of.get(r["o"]):  # the record is the person: these went into people
            facts = {f: v for f, v in facts.items() if fs[f]["type"] != "email"}
        if facts:
            x["facts"] = facts
        near, used, log, tasks = self.around(r), set(), [], []
        acts = {y["id"]: y for i in near for y in self.on.get(i, []) if not y["deleted"]}
        for y in sorted(acts.values(), key=lambda y: (y["at"], y["id"]), reverse=True)[:RECENT]:
            i = y["src"] if y["src"] and ENTRY.match(y["src"]) and y["src"] not in used else "horseman:" + y["id"]  # what came from the other side goes back under its own id
            used.add(i)
            kind = y["kind"] if y["kind"] in ("call", "email", "meeting", "note") else "meeting" if MET.search(y["kind"]) else "note"
            log.append({"id": i, "kind": kind, "at": moment(c, m, y["at"]), "text": y["text"] if kind == y["kind"] else "%s: %s" % (y["kind"].capitalize(), y["text"])})
        theirs = lambda t: t["src"] and ENTRY.match(t["src"]) and t["src"] not in self.set_by
        # finished ones go back only to where they came from, for a month: there they still wait for a tick
        news = lambda t: not t["done"] or theirs(t) and c.ago(t["done"]) <= 30
        for t in sorted({t["id"]: t for i in near for t in self.todo.get(i, []) if not t["deleted"] and news(t)}.values(), key=lambda t: (t["due"] or "9", t["id"])):
            if c.left_alone([z for z in t["on"] if z != r["id"]], False):
                self.held += [t["title"]] * (not t["done"])  # "Write to Dana" is not for another program to act on
                continue
            i = t["src"] if theirs(t) and t["src"] not in used else "horseman:" + t["id"]
            used.add(i)
            own = self.owner(t["owner"])[0] if t["owner"] else None
            tasks.append({k: v for k, v in (("id", i), ("title", t["title"]), ("due", t["due"]), ("owner", own), ("done", t["done"] and str(c.local_day(t["done"])))) if v})
        for k, v in (("log", log), ("tasks", tasks)):
            if v:
                x[k] = v
        return x


def text(c, d, v):
    """A value in words the reader, or this CRM itself, can take back."""
    if isinstance(v, list):
        return "; ".join(text(c, d, x) for x in v)
    if d["type"] == "person":
        return str((c.people.get(v) or {}).get("name") or v)
    return c.title(v) if d["type"] == "link" else ("yes" if v else "no") if d["type"] == "bool" else str(v)


def moment(c, m, at):
    """A log entry with only a day is put at noon, so it is the same day wherever it is read."""
    return m.utc(datetime(*map(int, at.split("-")), 12, tzinfo=c.tz))[:19] + "Z" if len(at) == 10 else at[:19] + "Z"


def ago(c, m, v):
    """7d, 2w, 3m, or a day."""
    x = re.match(r"^(\d{1,4})([dwm]?)$", v.strip().lower())
    try:
        return c.parse_date("-%s%s" % (x[1], x[2]) if x else v)
    except ValueError:
        raise m.CrmError("'%s' isn't a span of time; write 7d, 2w or 2027-01-31" % v)


def cmd_out(a, c, m):
    D = Deals(c, m)
    objs = deal_objects(c, a.object)
    pick = []
    for x in a.refs:
        hit = c.lookup(x, objs or None)
        if not hit and objs:
            for i in c.lookup(x):  # a company or a person: say which deals are theirs
                mine = [j for j, _ in D.linked.get(i, []) if c.recs[j]["o"] in objs]
                raise m.CrmError("'%s' is a %s, not a %s. %s" % (x, c.recs[i]["o"], " or ".join(objs), "Name the ones you mean:\n  " + "\n  ".join(c.describe(j) for j in mine[:10]) if mine else "It has none."))
        pick.append(c.one(x, objs or None))
    if not objs and not pick:
        raise m.CrmError("nothing in this CRM has stages, so nothing in it is a deal. Name the records to hand over")
    agreed = {z["name"] for y in a.stage or [] for o in objs if c.stage_of[o] for z in c.objects[o]["fields"][c.stage_of[o]]["options"] if z["name"].lower() == y.strip().lower()}
    if a.stage and len(agreed) < len({y.strip().lower() for y in a.stage}):
        raise m.CrmError("--stage takes the name of a stage here: %s" % ", ".join(z["name"] for o in objs if c.stage_of[o] for z in c.objects[o]["fields"][c.stage_of[o]]["options"]))
    won, since = a.won and ago(c, m, a.won), a.since and ago(c, m, a.since)
    if not pick:
        everything = a.since and not a.open and not a.won and not a.stage
        last = c.last_touch()
        for r in c.recs.values():
            if r["deleted"] or r["o"] not in objs:
                continue
            kind = c.stage_kind(r)
            if agreed and (r["f"].get(c.stage_of[r["o"]]) in agreed if not since else kind != "lost" and (D.entered(r, agreed) or "") >= since):
                pick.append(r["id"])
                continue
            if not (everything or (kind in ("open", None) and (a.open or not (a.won or a.stage))) or (won and kind == "won" and (D.ended(r) or "") >= won)):
                continue
            if since and str(c.local_day(max(r["updated"], last.get(r["id"], "")))) < since:
                continue
            pick.append(r["id"])
    deals = [D.out(c.recs[i], agreed) for i in dict.fromkeys(pick)]
    doc = {"format": "handoff/%d" % NUMBER, "from": "horseman", "at": m.utc(datetime.now(timezone.utc))[:19] + "Z", "deals": deals}
    if D.held:
        print("left out, because they are on someone who asked not to be contacted: %s" % "; ".join(line(x, 80) for x in dict.fromkeys(D.held)), file=sys.stderr)
    if not a.out:
        return m.dump(doc)
    m.write_json(a.out, doc)
    print("%d %s written to %s%s" % (len(deals), "deal" if len(deals) == 1 else "deals", a.out, ": " + "; ".join(line(x["name"], 60) for x in deals[:8]) + (" and %d more" % (len(deals) - 8) if len(deals) > 8 else "") if deals else ". Nothing matched"))


# ---------------------------------------------------------------- reading one

def plain(v, n=20000):
    """Text from outside, without what a screen or a log would trip over: control characters, hidden direction marks, broken halves of characters."""
    v = str(v).encode("utf-8", "replace").decode("utf-8").replace("\r\n", "\n")
    return "".join(x for x in v if x in "\n\t" or unicodedata.category(x) not in ("Cc", "Cs") and x not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u2028\u2029\ufeff").strip()[:n]


def line(v, n=160):
    v = re.sub(r"\s+", " ", plain(v))
    return v if len(v) <= n else v[:n - 1] + "\u2026"


def word(x, k, n=300):
    """One short value of a deal, or None when it isn't there. Nothing in a file means "clear this"."""
    v = x.get(k) if isinstance(x, dict) else None
    return (re.sub(r"\s+", " ", plain(v, n)) or None) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None


def read(m, path):
    try:
        if path == "-":
            raw = sys.stdin.read().lstrip("\ufeff")
        else:
            with open(path, encoding="utf-8-sig") as f:
                raw = f.read()
        x = json.loads(raw)
    except UnicodeDecodeError:
        raise m.CrmError("that file isn't text, so it isn't a handoff")
    except (ValueError, RecursionError) as e:
        raise m.CrmError("that file isn't JSON that can be read, so nothing was taken from it (%s)" % line(e, 100))
    f = re.match(r"^handoff/(\d{1,6})\Z", x["format"]) if isinstance(x, dict) and isinstance(x.get("format"), str) else None
    if not f or int(f[1]) < 1:
        raise m.CrmError('that file is not a handoff: it must be one JSON object with "format": "handoff/%d" and a list of "deals"' % NUMBER)
    if int(f[1]) > NUMBER:
        raise m.CrmError("that file is handoff/%d and this Horseman reads up to handoff/%d. Update Horseman, or ask the sender for the older format" % (int(f[1]), NUMBER))
    if not isinstance(x.get("deals"), list):
        raise m.CrmError('that file is not a handoff: "deals" must be a list')
    return x


def entry(v, sender):
    """The id of a log entry or a task, or None. An id without a system is the sender's own."""
    v = plain(v, 300) if isinstance(v, str) else str(v) if isinstance(v, int) and not isinstance(v, bool) else ""
    v = v if ":" in v or not sender or not v else sender + ":" + v
    v = v.split(":")[0].lower() + ":" + v.partition(":")[2]
    return v if ENTRY.match(v) else None


class In:
    def __init__(self, a, c, m):
        self.a, self.c, self.m = a, c, m
        self.doc = read(m, a.refs[0])
        s = str(self.doc.get("from") or "").strip().lower()
        self.sender = s if WHO.match(s) else None
        # Who wrote a file is only what it says of itself. That opens the fields a system owns when this CRM's design names the system too.
        self.mine = self.sender if self.sender in (c.schema.get("systems") or {}) else None
        self.name = self.sender if self.mine or self.sender not in {d.get("from") for o in c.objects.values() for d in o["fields"].values()} else None
        self.src = (self.name or "handoff") + ":handoff"
        self.no = {json.dumps(x["no"]) for x in map(remembered, c.log) if x and isinstance(x.get("no"), list) and x["tx"] not in c.undone}
        self.refused, self.old = [], 0
        self.wait, self.wrote, self.met, self.unread, self.nos = [], 0, {}, 0, {}
        self.D, self.due, self.fresh = Deals(c, m), {}, set()
        for t in c.tasks.values():
            self.due.setdefault(t["src"], []).append(t)
        self.objs = deal_objects(c, a.object) or list(c.objects)
        self.say, self.logs = [], {}
        n = 0
        # numbered by the place in the file, not by what is left to decide: a number means the same on the next run
        for which in "keys", "facts":
            for i, x in enumerate(self.doc["deals"]):
                if isinstance(x, dict):
                    for k in [k for k in KEYS if x.get(k) is not None or x.get({"stage": "status", "owner": "owner_email"}.get(k)) is not None] if which == "keys" else x["facts"] if isinstance(x.get("facts"), dict) else ():
                        n += 1
                        self.nos[i, which, k] = n
        self.yes, self.only = self.words(a.yes, "--yes", KEYS), self.words(a.only, "--only", KEYS + PARTS)
        try:
            self.accept, self.refuse = ({int(y) for x in z or [] for y in re.split(r"[\s,]+", x) if y} for z in (a.accept, a.refuse))
        except ValueError:
            raise m.CrmError("--accept and --refuse take the numbers of proposals, like --accept 1,3")
        if (self.accept | self.refuse) - set(self.nos.values()):
            raise m.CrmError("there is no proposal %s in that file" % ", ".join(map(str, sorted((self.accept | self.refuse) - set(self.nos.values())))))
        if self.accept & self.refuse:
            raise m.CrmError("%s can't be both accepted and refused" % ", ".join(map(str, sorted(self.accept & self.refuse))))
        self.left = self.accept | self.refuse

    def words(self, given, flag, known):
        got = {("stage" if y == "status" else y) for x in given or [] for y in re.split(r"[\s,]+", x) if y}
        ok = set(known) | {f for o in self.objs for f in self.c.objects[o]["fields"]} | {k for i, w, k in self.nos if w == "facts"}
        for x in sorted(got - ok):
            raise self.m.CrmError("%s doesn't know '%s'.%s It takes %s, or the name of a field" % (flag, x, self.m.close(x, ok), ", ".join(known)))
        return got

    def wants(self, k, *also):
        return not self.only or bool({k, *also} & self.only)

    def tell(self, s):
        self.say.append(s)

    # ---- which deal is it

    def find(self, x):
        """(the record, its other-system id to keep) or None, with the reason said."""
        c, m = self.c, self.m
        name, acc, link = word(x, "name"), word(x, "account"), word(x, "link")
        acc = None if acc and name and fold(m, acc) == fold(m, name) and not any(dealish(c, o)["account"] for o in self.objs) else acc
        own = plain(x["id"], 300) if isinstance(x.get("id"), (str, int)) and not isinstance(x.get("id"), bool) else ""
        own = entry(own if not self.sender or own.lower().startswith(self.sender + ":") else self.sender + ":" + own, self.sender) if own else None
        ids = [y for y in (link, own) if y and re.match(r"^[a-z][a-z0-9_-]*:.+$", y)]
        if link and link.startswith("horseman:"):
            i = c._final(link[9:])
            r = c.recs.get(i)
            if r and not r["deleted"] and r["o"] in self.objs:
                return i, [y for y in ids if y != link]
            self.tell("not matched: its link, %s, %s. Nothing was taken" % (line(link, 80), "was deleted here; restore it first if that was a mistake" if r and r["deleted"] else "is not a deal in this CRM"))
            return None
        for y in ids:
            hit = [i for o in self.objs for i in c.exts.get((o, y), [])]
            if len(hit) == 1:
                return hit[0], [z for z in ids if z != y]
            gone = [r for r in c.recs.values() if y in r["ext"] and r["deleted"] and r["id"] not in c.redirect]
            if not hit and gone:
                self.tell("not matched: %s was deleted here; restore %s first if that was a mistake. Nothing was taken" % (line(y, 80), gone[0]["id"]))
                return None
        if not name:
            self.tell("not matched: it has no name and no link this CRM knows")
            return None
        same = [i for o in self.objs for i in c.titles.get((o, m.norm_title(name)), []) if fold(m, c.title(i)) == fold(m, name)]
        hit = [i for i in same if m.norm_title(self.account(i) or "") == m.norm_title(acc or "") and not self.other_id(i, ids)]
        if len(hit) == 1:
            return hit[0], ids
        if hit or same and not self.a.create:
            self.tell("not matched: %s. Put the right one's id in the file as \"link\": \"horseman:<id>\"\n      %s" % (
                "%d deals here have this name and account" % len(hit) if hit else "this name is here, but %s" % ("for another account" if acc else "the file gives no account"), "\n      ".join(line(c.describe(i)) for i in (hit or same)[:10])))
        elif not self.a.create:
            self.tell("not matched: no deal here has this name%s. Add it with --create, if the user wants it" % (" (%s)" % line(acc, 80) if acc else ""))
        if not hit and self.a.create:
            return None, ids
        return None

    def account(self, i):
        r = self.c.recs[i]
        f = self.D.map(r)["account"]
        return self.c.title(r["f"][f]) if f and r["f"].get(f) else None

    def other_id(self, i, ids):
        """It already has another id in that same system, so it is another deal."""
        have = {y.split(":")[0]: y for y in self.c.recs[i]["ext"]}
        return any(have.get(y.split(":")[0], y) != y for y in ids)

    # ---- one value

    def fit(self, o, f, v, day=False):
        """The value as the CRM would keep it, or a ValueError in words."""
        c, d = self.c, self.c.objects[o]["fields"][f]
        if d["type"] in ("date", "datetime") and not re.search(r"\d{4}", v):
            raise ValueError("'%s' is not a full date" % line(v, 60))
        if d.get("from") and d["from"] != self.mine:
            raise ValueError("%s comes from %s; change it there" % (f, d["from"]))
        if d["type"] == "link":
            to = self.m.as_list(d["to"])
            got = []
            for y in re.split(r"\s*;\s*", v) if d.get("many") else [v]:
                h = c.lookup(y, to)
                if len(h) != 1:
                    raise ValueError("%s '%s' here" % ("%d %ss called" % (len(h), to[0]) if h else "no %s" % to[0], line(y, 60)))
                got += h
            return got if d.get("many") else got[0]
        try:
            flat, _ = c.clean(o, {f: v}, False, None)
        except (self.m.CrmError, OverflowError) as e:
            raise ValueError(line(str(e).split(": ", 1)[-1], 200))
        if flat.get(f) is None or self.m.fit(d, flat[f]) is None:
            raise ValueError("'%s' can't be kept in %s" % (line(v, 60), f))
        return flat[f]

    def why(self, x, k, *also):
        """(what to print, the source to keep, the source as it was given) from the sender's reasons."""
        b = x.get("because") if isinstance(x.get("because"), dict) else {}
        b = next((b[y] for y in (k, *also) if isinstance(b.get(y), dict)), {})
        t, w, s = word(b, "text", 400), word(b, "who", 80), word(b, "source", 120)
        src = s if s and ENTRY.match(s) and s.split(":")[0] == self.name else self.src
        return "because %s" % " ".join(y for y in ('"%s"' % line(t, 240) if t else "", "(%s)" % ", ".join(y for y in (w, s) if y) if w or s else "") if y) if t or w or s else "", src, s or self.src

    def write(self, op):
        got = self.c.run([op])[0]
        self.wrote += got[1] not in ("unchanged", "already logged", "already done")
        return got

    def propose(self, no, label, was, now, why, op, ends=False, src=None):
        """A change that needs a yes. Written only when it has one, and then the CRM's own rules still have the last word."""
        self.left.discard(no)
        f, v = next(iter(op["set"].items()))
        key = [op["ref"], f, v, src]
        if json.dumps(key) in self.no and no not in self.accept:
            self.old += 1
            return
        if no in self.refuse:
            self.refused.append(key)
            return self.tell("no [%d] %s: stays %s, not %s. It won't be asked again" % (no, label, line(was) if was else "empty", line(now)))
        ok = no in self.accept or (not ends and label in self.yes)
        if ok:
            try:
                self.write(op)
            except self.m.CrmError as e:
                raise type(e)("proposal %d, %s: %s\nNothing was written, from the whole file." % (no, label, e))
        else:
            self.wait.append((no, ends))
        self.tell("%s %s: was %s, now %s\n        %s" % ("[%d]" % no if not ok else "yes [%d]" % no, label, line(was) if was else "empty", line(now), why or "no reason given"))

    # ---- one deal

    def key_fields(self, n, x, i):
        c, m = self.c, self.m
        r = c.recs[i]
        o, mp, mine, no = r["o"], self.D.map(r), self.D.flat(r), lambda k: self.nos[n, "keys", k]
        for k in ("name", "account", "amount", "close", "owner"):
            v, f = word(x, k), mp[k]
            if v is None and k == "owner":
                v = word(x, "owner_email", 200)
            if v is None or not self.wants(k, f) or (n, "keys", k) not in self.nos or k == "close" and word(x, "status") in ("won", "lost") and c.stage_of.get(o):
                continue  # the day it closed goes with the stage
            same = {"name": lambda: fold(m, v) == fold(m, mine["name"]), "account": lambda: m.norm_title(v) == m.norm_title(mine.get("account", "")), "close": lambda: v[:10] == mine.get("close")}.get(k, lambda: False)()
            if same:
                continue
            if not f:
                if k != "account" or fold(m, v) != fold(m, mine["name"]):  # some senders repeat the name there
                    self.tell("left out, %s %s: this CRM's %s has no field for it" % (k, line(v, 80), o))
                continue
            try:
                new = False
                if k == "amount":
                    cur, base = (word(x, "currency") or "").upper(), str(c.schema.get("currency") or "USD").upper()
                    if cur and cur != base:
                        raise ValueError("it is in %s and this CRM keeps %s; convert it first" % (line(cur, 10), base))
                elif k == "close":
                    if not m.real_day(v[:10]) or len(v) > 10 and v[10] not in "T ":
                        raise ValueError("'%s' is not a day; it must be YYYY-MM-DD" % line(v, 40))
                    v = v[:10]
                elif k == "owner" and c.people:
                    v = next((p for p in (c._person(y) for y in (word(x, "owner_email"), word(x, "owner")) if y) if p), v)
                if k == "account" and not c.lookup(v, c.objects[o]["fields"][f]["to"]):
                    if c.objects[o]["fields"][f].get("from") not in (None, self.mine):
                        raise ValueError("%s comes from %s; change it there" % (f, c.objects[o]["fields"][f]["from"]))
                    new, now = True, v
                else:
                    now = self.fit(o, f, v)
                if not new and now == r["f"].get(f):
                    continue
            except ValueError as e:
                self.tell("left out, %s: %s" % (k, e))
                continue
            why, src, given = self.why(x, k, f)
            if k == "amount" and not cur:
                why += " (no currency was sent; taken as %s)" % base
            d = c.objects[o]["fields"][f]
            show = lambda z: text(c, d, z) if d["type"] in ("person", "link") else c.show(d, z)
            self.propose(no(k), k, show(r["f"][f]) if r["f"].get(f) is not None else None, now + " (new, will be added)" if new else show(now), why,
                         {"do": "set", "ref": i, "set": {f: now}, "source": src, "create_links": new}, src=given)

    def stage(self, n, x, i):
        """Last, so what a stage needs can come in with it."""
        c, m = self.c, self.m
        r = c.recs[i]
        sf, said, status = c.stage_of.get(r["o"]), word(x, "stage"), (word(x, "status") or "").lower()
        if (n, "keys", "stage") not in self.nos or not self.wants("stage", "status", sf):
            return
        if not sf:
            return self.tell("left out, stage: a %s has no stages here" % r["o"])
        ops, cur = c.objects[r["o"]]["fields"][sf]["options"], c.stage_def(r) or {}
        to = next((z for z in ops if said and z["name"].lower() == said.lower()), None)
        if status and status not in ("open", "won", "lost"):
            return self.tell("left out, status: '%s' is not open, won or lost" % line(status, 40))
        if to and status and to["kind"] != status or not to and status in ("won", "lost"):
            if status == "open":
                return self.tell("left out, stage: the file says open, and '%s' is a closed stage" % to["name"])
            to = cur if cur.get("kind") == status else next((z for z in ops if z["kind"] == status), None)
        if to is None:
            if said and said.lower() != str(cur.get("name", "")).lower() or cur.get("kind") in ("won", "lost") and status == "open":
                self.tell("left out, stage: %s. It is '%s' here; the stages are %s" % ("'%s' is not a stage of this CRM" % line(said, 60) if said else "the file says it is open again, but not where", cur.get("name"), ", ".join(z["name"] for z in ops)))
            return
        day, ends = word(x, "close"), "open" != to["kind"] or cur.get("kind") in ("won", "lost")
        day = day[:10] if day and to["kind"] != "open" and m.real_day(day[:10]) and day[:10] <= str(c.today()) else None
        if self.sender == "horseman" and said and said.lower() == str(cur.get("name")).lower():
            return  # our own file: sent as won with --stage
        if to["name"] == cur.get("name"):
            was = self.D.ended(r)
            if day and was and day != was:
                self.tell("they differ: %s here on %s, and on %s in the file. Left as it is" % (to["kind"], was, day))
            return
        d = c.objects[r["o"]]["fields"][sf]
        if d.get("from") and d["from"] != self.mine:
            return self.tell("left out, stage: %s comes from %s; change it there" % (sf, d["from"]))
        why, src, given = self.why(x, "stage", "status", sf)
        self.propose(self.nos[n, "keys", "stage"], "stage", cur.get("name"), to["name"] + (" (%s%s)" % (to["kind"], " on " + day if day else "") if to["kind"] != "open" else ""), why,
                     {"do": "set", "ref": i, "set": {sf: to["name"]}, "source": src, "at": day}, ends, given)

    def facts(self, n, x, i):
        c, m = self.c, self.m
        r = c.recs[i]
        o, mp = r["o"], self.D.map(r)
        fs, none, F = c.objects[o]["fields"], [], x.get("facts")
        for k in F if isinstance(F, dict) else ():
            v = F[k]
            v = ("yes" if v else "no") if isinstance(v, bool) else plain(v) if isinstance(v, (str, int, float)) else None
            if not v:
                continue
            f = re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_")
            f = c.fld_was[o].get(f, f)
            if not self.wants("facts", k, f):
                continue
            if f not in fs or fs[f]["type"] == "formula":
                none.append(line(k, 40))
                continue
            d, have = fs[f], r["f"].get(f)
            cur, base = (word(x, "currency") or "").upper(), str(c.schema.get("currency") or "USD").upper()
            if d["type"] == "money" and cur not in ("", base):
                self.tell("left out, fact %s: the file is in %s and this CRM keeps %s; convert it first" % (line(k, 40), line(cur, 10), base))
                continue
            if have is not None and v == plain(text(c, d, have)):
                continue
            key = next((y for y in KEYS if mp[y] == f), None)
            if key and key != "stage" and v == word(x, key):
                continue
            if key == "stage" or key and x.get(key) is not None:
                self.tell("left out, fact %s: it is the deal's %s, which the file also gives" % (line(k, 40), key) if key != "stage" else "left out, fact %s: a stage is sent as \"stage\"" % line(k, 40))
                continue
            try:
                now = self.fit(o, f, v)
                if d.get("many") and have:
                    now = have + [y for y in now if y not in have]
                if now == have:
                    continue
                if d.get("unique") and c._uniq_hits(o, {f: now}, i):
                    raise ValueError("another %s already has '%s'" % (o, line(v, 60)))
            except ValueError as e:
                self.tell("left out, fact %s: %s" % (line(k, 40), e))
                continue
            why, src, given = self.why(x, "facts." + str(k), "facts." + f, *(y for y in (k, f) if y not in KEYS))
            op = {"do": "set", "ref": i, "set": {f: now}, "source": src}
            if have is None and not key:
                try:
                    self.write(op)
                    self.tell("fact %s: %s%s" % (f, line(text(c, d, now)), "\n        " + why if why else ""))
                except m.CrmError as e:
                    self.tell("left out, fact %s: %s" % (line(k, 40), line(e)))
            else:
                self.propose(self.nos[n, "facts", k], key or f, text(c, d, have) if have is not None else None, text(c, d, now), why, op, src=given)
        if none:
            self.tell("facts with no field here, left out: " + ", ".join(none[:20]))

    def log(self, x, i):
        c, m = self.c, self.m
        kinds, near = c.schema.get("activity_kinds") or ["note", "call", "email", "meeting", "message"], None
        for y in x["log"] if isinstance(x.get("log"), list) and self.wants("log") else ():
            e, t = entry(y.get("id"), self.sender) if isinstance(y, dict) else None, plain(y.get("text") or "") if isinstance(y, dict) and isinstance(y.get("text"), str) else ""
            if not e or not t:
                self.unread += 1
                continue
            near = near if near is not None else set(self.D.around(c.recs[i]))
            mine = c._final(e[9:]) if e.startswith("horseman:") else None
            # one that was deleted or erased here stays out
            have = [c.acts[mine]] if mine in c.acts else c.by_src_list(e)
            if mine and (mine in c.acts or mine in c.purged) and not have or have and all(z["deleted"] for z in have) or any(near & set(z["on"]) for z in have):
                continue
            if have:  # the same call, kept under another deal: one entry, tied to both
                z = next(z for z in have if not z["deleted"])
                c.emit("act", id=z["id"], kind=z["kind"], text=z["text"], on=z["on"] + [i], src=z["src"], at=z["at"], by=z["by"] if z["by"] != c.who else None)
                self.wrote += 1
                c.run([])
                c._fire({}, i, "logged", z["kind"])
                self.tell("log %s %s: already here, now tied to this one too" % (z["kind"], c.local_day(z["at"])))
                continue
            at = word(y, "at", 40)
            try:
                if not at or not re.match(r"^\d{4}-\d\d-\d\d($|[T ].*(Z|[+-]\d\d:?\d\d)$)", at):
                    raise ValueError("it has no time that can be read; it needs a date, a time and an offset or Z")
                at = c.parse_when(at)
                if at[:10] > str(c.today() + timedelta(1)):
                    raise ValueError("it is dated %s, which hasn't come yet" % at[:10])
            except (ValueError, OverflowError) as z:
                self.tell("left out, log %s: %s" % (line(e, 60), line(z)))
                continue
            k = (word(y, "kind", 40) or "note").lower()
            if k not in kinds:
                t = t if k == "note" else "%s: %s" % (line(k, 40).capitalize(), t)
                k = "note" if "note" in kinds else kinds[0]
            op = self.logs.setdefault(e, {"do": "log", "kind": k, "text": t, "on": [], "at": at, "source": e})
            if i in op["on"]:
                continue
            op["on"].append(i)  # written at the end: one call about two deals is one entry
            self.tell("log %s %s: %s" % (k, c.local_day(at), line(t, 120)))

    def tasks(self, x, i):
        c, m = self.c, self.m
        for y in x["tasks"] if isinstance(x.get("tasks"), list) and self.wants("tasks") else ():
            e, t = entry(y.get("id"), self.sender) if isinstance(y, dict) else None, word(y, "title")
            if not e or not t:
                self.unread += 1
                continue
            done = word(y, "done", 40)
            done = bool(done and m.real_day(done[:10])) or y.get("done") is True
            mine = [z for z in (c.tasks.get(e[9:]),) if z] if e.startswith("horseman:") else self.due.get(e, [])
            both = next((z for z in mine if e in self.fresh and i not in z["on"]), None)
            if both:  # the same promise under two deals of this file
                self.write({"do": "edit_task", "ref": both["id"], "on": both["on"] + [i], "source": e})
            if mine or e[9:] in c.purged:
                for z in mine:
                    if done and not z["done"] and not z["deleted"]:
                        self.write({"do": "done", "ref": z["id"], "source": e})
                        self.tell("task done: %s" % line(z["title"]))
                continue
            if done:
                continue
            due, own, odd = word(y, "due", 40), word(y, "owner", 80), []
            if due and not m.real_day(due[:10]):
                odd, due = ["no date, '%s' is not a day" % line(due, 40)], None
            f = self.D.map(c.recs[i])["owner"]
            pid = c._person(own) if own and c.people else own
            if own and not pid:
                odd.append("'%s' is not in the people list" % line(own, 60))
            new, _ = self.write({k: v for k, v in (("do", "task"), ("title", t), ("due", due and due[:10]), ("owner", pid or (c.recs[i]["f"].get(f) if f else None)), ("on", [i]), ("source", e)) if v})
            self.fresh.add(e)
            self.due.setdefault(e, []).append(c.tasks[new])
            self.tell("task %s%s%s" % (line(t), ", due " + due[:10] if due else "", " (%s)" % "; ".join(odd) if odd else ""))

    def people(self, x, i):
        """Only said, never written: a new person is the user's to add."""
        c, new = self.c, []
        for y in x["people"] if isinstance(x.get("people"), list) else ():
            name, mail = word(y, "name", 100), word(y, "email", 200)
            if (name or mail) and not (mail and c.lookup(mail.lower())) and not (name and set(c.lookup(name)) & set(self.D.people(c.recs[i]))):
                new.append("%s%s" % (name or mail, " (%s)" % ", ".join(z for z in (word(y, "role", 80), mail if name else None) if z) if name and (mail or word(y, "role")) else ""))
        if new and not self.only:
            self.tell("people the CRM doesn't have on this: " + "; ".join(line(z, 120) for z in new[:10]))

    def add(self, x, ids):
        """A new deal, open. Won and lost are proposals on it like on any other."""
        c, m = self.c, self.m
        o = self.objs[0]
        if not c.stage_of.get(o):
            return self.tell("not added: nothing in this CRM has stages, so there is no place for a deal")
        mp, vals = dealish(c, o), {}
        vals[mp["name"]] = word(x, "name")
        said, status = word(x, "stage"), (word(x, "status") or "open").lower()
        st = next((z["name"] for z in c.objects[o]["fields"][mp["stage"]]["options"] if said and z["kind"] == "open" == status and z["name"].lower() == said.lower()), None)
        for k in "account", "amount", "close", "owner":
            v, f = word(x, k), mp[k]
            if v and f and not (k == "close" and status != "open"):
                if k == "amount" and (word(x, "currency") or "").upper() not in ("", str(c.schema.get("currency") or "USD").upper()) or k == "close" and not m.real_day(v[:10]):
                    continue
                try:
                    if k == "account":
                        h = c.lookup(v, c.objects[o]["fields"][f]["to"])
                        if len(h) > 1 or c.objects[o]["fields"][f].get("from") not in (None, self.mine):
                            continue
                        vals[f] = h[0] if h else v
                    else:
                        vals[f] = self.fit(o, f, v[:10] if k == "close" else (c._person(word(x, "owner_email") or "") if c.people else None) or v if k == "owner" else v)
                except ValueError:
                    pass  # said below, when the deal is compared with the file
        for k in x["facts"] if isinstance(x.get("facts"), dict) else ():  # what the stage may need
            f = re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_")
            if st and f in m.as_list(next(z for z in c.objects[o]["fields"][mp["stage"]]["options"] if z["name"] == st).get("needs")) and f not in vals and isinstance(x["facts"][k], str):
                try:
                    vals[f] = self.fit(o, f, plain(x["facts"][k]))
                except ValueError:
                    pass
        for f in mp["people"]:  # those the CRM already knows by email; the others are the user's to add
            d = c.objects[o]["fields"][f]
            known = [h[0] for y in (x["people"] if isinstance(x.get("people"), list) else ()) if word(y, "email") for h in [c.lookup(word(y, "email"), d["to"])] if len(h) == 1]
            if known and d.get("many"):
                vals[f] = list(dict.fromkeys(known))
                break
        op = {"do": "add", "object": o, "set": vals, "source": self.src, "create_links": True, "ext": ids}
        try:
            try:
                i, _ = self.write(dict(op, set=dict(vals, **({mp["stage"]: st} if st else {}))))
            except m.Blocked as e:
                if "can't move to" not in str(e):
                    raise
                i, _ = self.write(op)
        except m.CrmError as e:
            dup = str(e).startswith("possible duplicate")
            return self.tell("not added: %s%s" % ("\n      ".join(line(y) for y in str(e).split("\n")[:-1 if dup else None]), "\n      If it is one of these, put its id in the file as \"link\": \"horseman:<id>\"" if dup else ""))
        self.tell("added: " + ", ".join("%s %s" % (f, line(text(c, c.objects[o]["fields"][f], v), 80)) for f, v in c.recs[i]["f"].items()))
        return i

    def run(self):
        c, m, a = self.c, self.m, self.a
        c.bulk = True
        print("from %s, %d %s%s" % (self.sender or "an unnamed sender", len(self.doc["deals"]), "deal" if len(self.doc["deals"]) == 1 else "deals", "" if not word(self.doc, "at") else ", written " + line(word(self.doc, "at"), 30)))
        quiet = 0
        for n, x in enumerate(self.doc["deals"]):
            self.say, head = [], "%d. %s" % (n + 1, line(word(x, "name") or "no name", 100))
            if not isinstance(x, dict):
                print(head + "\n    left out: it is not a deal")
                continue
            hit = self.find(x)
            if hit:
                i, ids = hit
                i = i or self.add(x, ids)
                if i and i in self.met:
                    self.tell("left out: it is the same deal as number %d in this file" % self.met[i])
                elif i:
                    self.met[i] = n + 1
                    head += "  -> %s '%s' (%s)" % (c.recs[i]["o"], line(c.title(i), 80), i)
                    ids = [y for y in ids if y not in c.recs[i]["ext"]]
                    if ids and not self.only and not self.other_id(i, ids):
                        self.write({"do": "set", "ref": i, "ext": ids, "source": self.src})
                        self.tell("now tied to " + ", ".join(line(y, 80) for y in ids))
                    self.log(x, i)
                    self.tasks(x, i)
                    self.facts(n, x, i)
                    self.key_fields(n, x, i)
                    self.stage(n, x, i)
                    self.people(x, i)
            if self.say or len(self.doc["deals"]) <= 20:
                print(head + "".join("\n    " + y for y in self.say or ["nothing new"]))
            else:
                quiet += 1
        if quiet:
            print("%d more: nothing new" % quiet)
        for y in self.logs.values():
            self.write(y)
        for y in c.notes[:20]:
            print("note: " + line(y, 400))
        if len(c.notes) > 20:
            print("and %d more notes like these" % (len(c.notes) - 20))
        if self.unread:
            print("left out: %d log entries or tasks without an id like ichabod:call_31, or without text" % self.unread)
        if self.left:
            print("nothing to accept under %s: already so, or left out above" % ", ".join(map(str, sorted(self.left))))
        for k in self.refused:
            c.emit("sync", system="memory", id=k[0], note=json.dumps({"no": k}, ensure_ascii=False))
            self.wrote += 1
        if self.old:
            print("refused before, not asked again: %d" % self.old)
        if self.wait:
            self.wait.sort()
            ends = [y for y, e in self.wait if e]
            print("%d waiting for the user's yes: --accept %s%s" % (len(self.wait), ",".join(str(y) for y, _ in self.wait), ". To or from won or lost, only by number: %s" % ", ".join(map(str, ends)) if ends else ""))
        tx = None if a.dry_run else c.commit()
        print("dry run: nothing written" if a.dry_run else "saved %s: %d %s, one undo reverses all of it" % (tx, self.wrote, "change" if self.wrote == 1 else "changes") if tx else "nothing to change")


def remembered(e):
    """A note that an earlier run left in the log."""
    if e["op"] == "sync" and e["system"] == "memory":
        try:
            x = json.loads(e.get("note") or "")
        except (ValueError, RecursionError):
            return None
        return dict(x, tx=e["tx"]) if isinstance(x, dict) else None


def fold(m, v):
    return re.sub(r"\s+", " ", m.fold(plain(v))).strip()


def cmd_handoff(a, c, m):
    if a.action == "out":
        if a.yes or a.accept or a.refuse or a.only or a.create or a.dry_run:
            raise m.CrmError("--yes, --accept, --refuse, --only, --create and --dry-run go with handoff in")
        return cmd_out(a, c, m)
    if len(a.refs) != 1:
        raise m.CrmError("handoff in takes one file")
    if a.open or a.won or a.stage or a.since or a.out:
        raise m.CrmError("--open, --won, --stage, --since and --out go with handoff out")
    In(a, c, m).run()
