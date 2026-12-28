"""Bring in what another system says, again and again: "crm.py pull". No network here: Claude saves the pages, this reads them.

Records are matched by that system's own id and nothing else. The last value seen from there is in the log already: what a change
sourced "hubspot:551" set, or, where nothing had to change, a "seen" beside it. So a value that differs can be told apart:
changed there (comes in), changed here (stays), or both (someone decides). Everything not written is said, never dropped in silence.
"""
import csv, json, os, re, time
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

SPECIAL = {"@id": "its id there", "@at": "when it began", "@skip": "leave the row out", "@merged": "ids that were merged into it", "@into": "the id it was merged into",
           "@gone": "yes when it was deleted or archived there", "@currency": "the currency of its amounts", "@is": 'which record here it is: our id, or another system\'s with "system"',
           "@like": "only to find a record it may be, such as a billing address"}
KEYS = {"field", "values", "join", "split", "system", "cents", "sum"}
AUTO = {"hs_merged_object_ids": "@merged", "hs_calculated_merged_vids": "@merged", "MasterRecordId": "@into", "archived": "@gone", "IsDeleted": "@gone", "deleted": "@gone",
        "deal_currency_code": "@currency", "CurrencyIsoCode": "@currency", "currency": "@currency", "currency_code": "@currency", "value_currency": "@currency"}
IDS = ("id", "Id", "ID", "hs_object_id", "Record ID", "Record Id", "record_id")
FRIEND = {"dealname": "Deal Name", "dealstage": "Deal Stage", "closedate": "Close Date", "jobtitle": "Job Title", "firstname": "First Name", "lastname": "Last Name", "hubspot_owner_id": "Owner",
          "mobilephone": "Mobile Phone Number", "numberofemployees": "Number of Employees", "FirstName": "First Name", "LastName": "Last Name", "StageName": "Stage", "CloseDate": "Close Date", "OwnerId": "Owner"}
WHOLE = set("BIF CLP DJF GNF JPY KMF KRW MGA PYG RWF UGX VND VUV XAF XOF XPF".split())  # currencies without cents
NONE = object()  # never seen from there


# ---------------------------------------------------------------- reading pages

def _more(x):
    """Does this page say there is another one after it?"""
    p = x.get("paging")
    return bool(isinstance(p, dict) and p.get("next") or x.get("has_more") is True or x.get("nextRecordsUrl") or x.get("next_page") or x.get("nextPageToken") or x.get("done") is False or x.get("end_of_stream") is False)


def _rows(x, Err, name, ends):
    """The records in whatever a connector or API handed back, page by page: [[row, ...], ...]"""
    if isinstance(x, str):
        t = x.strip()
        if t[:1] in ("{", "["):
            try:
                return _rows(json.loads(t), Err, name, ends)
            except ValueError:
                pass
        return []
    if isinstance(x, list):
        if x and all(isinstance(y, dict) and isinstance(y.get("text"), str) and y.get("type") == "text" for y in x):
            return [p for y in x for p in _rows(y["text"], Err, name, ends)]
        pages = [y for y in x if isinstance(y, dict) and _box(y) is not None or isinstance(y, list)]
        rest = [y for y in x if not (isinstance(y, dict) and _box(y) is not None or isinstance(y, list))]
        if rest or not x:
            ends.append(True)
        return [p for y in pages for p in _rows(y, Err, name, ends)] + ([rest] if rest or not x else [])
    if not isinstance(x, dict):
        return []
    if not any(k in x for k in IDS) and (x.get("status") == "error" or x.get("isError") or isinstance(x.get("error"), (dict, str))):
        e = x.get("error")
        raise Err("%s holds an error, not records: %s. Fetch that page again" % (name, str(x.get("message") or (e.get("message") if isinstance(e, dict) else e) or x)[:200]))
    b = _box(x)
    if b is None:  # one record, as a single GET returns it
        ends.append(True)
        return [[x]]
    if isinstance(b, (dict, str)) or b and all(isinstance(y, dict) and y.get("type") == "text" for y in b):
        return _rows(b, Err, name, ends)
    ends.append(not _more(x))
    return [b]


def _box(x):
    """What holds the records in an answer; None if it is a record itself."""
    if any(x.get(k) not in (None, "") for k in IDS):
        return None
    for k in ("results", "data", "records", "items", "value", "content", "structuredContent", "result"):
        if isinstance(x.get(k), (list, dict)) or k in ("content", "result") and isinstance(x.get(k), str) and x[k].lstrip()[:1] in ("{", "["):
            return x[k]
    lists = [v for v in x.values() if isinstance(v, list) and v and all(isinstance(y, dict) for y in v)]
    return lists[0] if len(lists) == 1 else None


def read(path, m, ends):
    Err, imp = m.CrmError, m.part("import")
    with open(path, "rb") as f:
        raw = f.read()
    name = os.path.basename(path)
    if raw[:4] != b"PK\x03\x04":
        text = imp._text(raw).strip()
        if text[:1] in ("{", "["):
            try:
                x = json.loads(text)
            except ValueError as bad:
                try:  # one JSON value per line. Not splitlines(): that also cuts at characters which can stand inside a value
                    x = [json.loads(s) for s in text.split("\n") if s.strip()]
                except ValueError:
                    raise Err("%s is cut off or damaged (%s). Fetch that page again" % (name, bad))
            got = _rows(x, Err, name, ends)
            if not got:
                raise Err("no records found in %s" % name)
            return got
    heads, rows, _ = imp.read_table(path, None, Err)
    if not heads:
        raise Err("no table in %s" % name)
    ends.append(True)
    return [[{h: r[h] or None for h in heads} for _, r in rows]]


def _monthly(s):
    """What a Stripe subscription brings in a month, in cents, and the name of its price."""
    if s.get("status") not in ("active", "past_due"):
        return 0, None
    tot, name = Decimal(0), None
    for it in (s.get("items") or {}).get("data") or []:
        p = it.get("price") or it.get("plan") or {}
        unit, every = p.get("unit_amount_decimal") or p.get("unit_amount", p.get("amount")), p.get("recurring") or p
        months = {"day": Decimal(12) / 365, "week": Decimal(12) / 52, "month": 1, "year": 12}.get(every.get("interval"))
        if unit is None or not months:
            return "a price that depends on use", p.get("nickname")
        tot += Decimal(str(unit)) * (it.get("quantity") if it.get("quantity") is not None else 1) / (Decimal(months) * (every.get("interval_count") or 1))
        name = name or p.get("nickname")
    return round(tot, 4), name


def flat(r):
    """One record as {column: value}, and which columns come from a part that leaves empty ones out."""
    out, spare = {}, {}

    def put(k, v, deep=0):
        if isinstance(v, dict):
            if "value" in v and set(v) <= {"value", "timestamp", "source", "sourceId", "versions", "updatedAt", "sourceType"}:
                return put(k, v["value"], deep)
            for q, w in v.items() if deep < 4 else ():
                put(k + "." + str(q), w, deep + 1)
        elif isinstance(v, list) and any(isinstance(y, (dict, list)) for y in v):
            ids = [str(y["id"]) for y in v if isinstance(y, dict) and isinstance(y.get("id"), (str, int))]
            if len(ids) == len(v):
                out[k] = ids
        else:
            out[k] = v
    for k, v in r.items():
        if k in ("properties", "fields") and isinstance(v, dict):
            for q, w in v.items():
                put(str(q), w)
                if k == "fields":
                    spare[str(q)] = k
        elif k == "associations" and isinstance(v, dict):
            for q, w in v.items():
                if isinstance(w, dict) and not _more(w):  # a cut-off list of links says too little
                    out[q] = [str(y.get("id", y.get("toObjectId"))) for y in w.get("results") or [] if isinstance(y, dict)]
                    spare[q] = k
        else:
            put(str(k), v)
    if r.get("object") == "subscription" and isinstance(r.get("items"), dict):
        out["monthly"], out["plan"] = _monthly(r)
    return out, spare


# ---------------------------------------------------------------- the map

def _same(m, a, b):
    n = lambda x: re.sub(r"ie$", "y", re.sub(r"s$", "", str(x).lower().replace("ies", "y")))
    return n(a) == n(b) or any(n(a) in x and n(b) in x for x in m.part("import").SAME)


def link_to(m, c, o, col):
    """The link field a column of ids belongs in: "companies" goes with a link to company."""
    return next((f for f, d in c.objects[o]["fields"].items() if d["type"] == "link" and any(_same(m, x, re.sub(r"(_ids?|Ids?|Id)$", "", col)) for x in m.as_list(d["to"]))), None)


def draft(m, c, o, system, cols, rows, linked):
    imp = m.part("import")
    text = lambda v: "" if v is None else ";".join(map(str, v)) if isinstance(v, list) else "yes" if v is True else "no" if v is False else str(v)
    name = {h: FRIEND.get(h, h) for h in cols if h not in linked and h not in AUTO and h not in IDS}
    g = imp.draft(m, c, o, list(name.values()), [(n, {name[h]: text(r.get(h)) for h in name}) for n, r in enumerate(rows, 1)])
    out, own = {next(k for k in IDS if k in cols): "@id"} if any(k in cols for k in IDS) else {}, _stripe(rows[0]) if rows else False
    fs = c.objects[o]["fields"]
    for h, x in name.items():
        to = g.get(x)
        f = to["field"] if isinstance(to, dict) else to
        if not to or isinstance(to, list) or str(f).startswith("@") and f != "@at" or f in fs and fs[f].get("from", system) != system:
            continue
        out[h] = {"field": f, "cents": True} if system == "close" and h == "value" and fs.get(f, {}).get("type") == "money" else to  # Close's API counts in cents
        if f in fs and fs[f]["type"] == "link":
            out[h] = {"field": f, "system": system}
    for h in linked:
        f = link_to(m, c, o, h)
        if f:
            out[h] = {"field": f, "system": system}
    for h in ("createdAt", "CreatedDate", "created", "created_at"):
        if h in cols and "@at" not in out.values():
            out[h] = "@at"
    if own and "customer" in cols:
        f = link_to(m, c, o, "company")
        if f and f not in out.values():
            out["customer"] = {"field": f, "system": system}
        elif not f:
            out = {"customer": "@id", **{k: v for k, v in out.items() if v not in ("@id", "@at")}}
            f = next((f for f, d in fs.items() if d["type"] == "money" and d.get("from") == system), None)
            if "monthly" in cols:
                out["monthly"] = {"field": f or "?", "sum": True}
    if "email" in cols and "email" not in out and not own or own and out.get("email") in (None, "domain") and "email" in cols:
        out["email"] = "@like"
    return out


def _stripe(r):
    return isinstance(r.get("object"), str) and bool(re.match(r"^[a-z]{2,8}_", str(r.get("id"))))


def check_map(m, c, o, mp, cols, system):
    Err = m.CrmError
    if not isinstance(mp, dict) or not mp:
        raise Err('the map must be an object: {"their column": "field here"}')
    out, errs, away = [], [], []
    for h, to in ((h, t) for h, x in mp.items() for t in (x if isinstance(x, list) else [x])):
        if to in (None, ""):
            continue
        t = dict(to) if isinstance(to, dict) else {"field": to}
        f = t.get("field")
        if not isinstance(f, str) or set(t) - KEYS or not isinstance(t.get("values") or {}, dict) or any(not isinstance(t.get(k, "x"), str) for k in ("join", "split", "system")):
            errs.append("'%s': write a field name, or {\"field\": ..., with any of %s}" % (h, ", ".join(sorted(KEYS - {"field"}))))
            continue
        if f.startswith("@"):
            f = t["field"] = {"@id:" + system: "@id", "@created": "@at"}.get(f, f)
            if f not in SPECIAL:
                errs.append("'%s': '%s' isn't one of the special targets: %s" % (h, f, "; ".join("%s (%s)" % x for x in SPECIAL.items())))
        elif f == "?":
            errs.append("'%s': decide which field this goes in, or take it out" % h)
        else:
            try:
                t["field"], t["d"] = c.field(o, f)
                other = t["d"].get("from", system)
                if other != system:
                    errs.append("'%s': %s.%s comes from %s, so %s can't write it" % (h, o, t["field"], other, system))
                if t["d"]["type"] == "link" and h not in ("name",):
                    t.setdefault("system", system if link_to(m, c, o, h) == t["field"] else "")
            except Err as x:
                errs.append("'%s': %s" % (h, x))
        if isinstance(t.get("values"), dict):
            if "?" in t["values"].values():
                errs.append("'%s': decide what these mean, or give them \"\" for empty: %s" % (h, ", ".join(k for k, v in t["values"].items() if v == "?")))
            t["values"] = {str(k).strip().lower(): v for k, v in t["values"].items()}
        if h not in cols:
            away.append(h)
        out.append((h, t))
    if errs:
        raise Err("the map has problems:\n  - " + "\n  - ".join(errs))
    if not any(t["field"] == "@id" for _, t in out):
        h = next((k for k in IDS if k in cols), None)
        if not h:
            raise Err('nothing says which column is the id in %s; map it to "@id"' % system)
        out.insert(0, (h, {"field": "@id"}))
    ids = [h for h, t in out if t["field"] == "@id"]
    if not any(h in cols for h in ids):
        raise Err("these pages have no column '%s', which the map says is the id.%s" % (ids[0], m.close(ids[0], cols)))
    given = {h for h, _ in out}
    if not any(t["field"] == "@at" for _, t in out):
        out += [(h, {"field": "@at"}) for h in ("createdAt", "CreatedDate", "createdTime", "created", "created_at") if h in cols and h not in given][:1]
    return out + [(h, {"field": AUTO[h]}) for h in AUTO if h in cols and h not in given], away


# ---------------------------------------------------------------- values

def moment(v):
    """Epoch seconds or milliseconds as a time; anything else as it is."""
    s = str(v).strip()
    if isinstance(v, bool) or not re.match(r"^\d{9,13}(\.\d+)?$", s) or len(s.split(".")[0]) in (11,):
        return v
    n = float(s)
    d = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=n / 1000 if len(s.split(".")[0]) >= 12 else n)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def ahead(cursor):
    """A cursor that is a time still to come would skip every change until then."""
    try:
        t = datetime.fromisoformat(re.sub(r"\.\d+", "", str(moment(cursor))).replace("Z", "+00:00"))
    except ValueError:
        return False
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) > datetime.now(timezone.utc) + timedelta(days=1)


def texts(t, v, many):
    """What one cell says, as a list."""
    vs = v if isinstance(v, list) else [v]
    if isinstance(v, str) and (many or t.get("split")):
        vs = v.split(t.get("split") or ";")
    out = []
    for x in vs:
        if t.get("values") is not None and str(x).strip().lower() in t["values"]:
            x = t["values"][str(x).strip().lower()]
        x = x.strip() if isinstance(x, str) else "yes" if x is True else "no" if x is False else x
        if x not in (None, ""):
            out.append(x)
    return out


class Pull:
    def __init__(self, a, c, m, system, o):
        self.a, self.c, self.m, self.system, self.o = a, c, m, system, o
        self.fs, self.pre = c.objects[o]["fields"], system + ":"
        self.t_f, self.sf, self.n, self.say = c.objects[o]["title"], c.stage_of[o], Counter(), {}
        self.wait, self.each = {}, {}

    def tell(self, kind, i, rec=None, field="", here="", there="", why="", do="", wait=False):
        c = self.c
        r = c.recs.get(rec) if rec else None
        self.say.setdefault(kind, []).append({"their id": i, "record": rec or "", "name": c.title(rec) if r else self.names.get(i, ""), "field": field, "here": here, "there": there, "why": why, "answer": do})
        if wait:
            self.wait[i] = 1

    def show(self, f, v):
        return "" if v in (None, "", NONE) else self.c.show(self.fs[f], v)

    # ---- what they say

    def rows(self, pages, mp):
        """{id: row}, the newest of each; a row is {"v": {field: value or None}, ...}"""
        c, m, out = self.c, self.m, {}
        base = str(c.schema.get("currency") or "USD").upper()
        self.names, self.cents, self.blind, self.odd = {}, False, Counter(), {}
        summed = [t["field"] for _, t in mp if t.get("sum")]
        for page in pages:
            got = [flat(r) for r in page if isinstance(r, dict)]
            self.n["unusable"] += len(page) - len(got)
            says = {q for _, s in got for q in s}  # some leave empty values out, so a column that another row of the page has is empty here
            for q, s in got:
                for h in says - set(q):
                    q[h] = None
                x = {"v": {}, "bad": [], "at": None, "merged": [], "into": None, "gone": False, "is": [], "like": [], "cur": None, "when": str(q.get("updatedAt") or q.get("hs_lastmodifieddate") or q.get("lastmodifieddate") or q.get("LastModifiedDate") or ""), "sum": {}}
                i, skip, cent = None, False, _stripe(q)
                for h, t in mp:
                    f = t["field"]
                    if h not in q:
                        continue
                    if f == "@currency":
                        x["cur"] = str(q[h] or x["cur"] or "").upper() or None
                for h, t in mp:
                    f, d = t["field"], t.get("d")
                    if h not in q or f == "@currency":
                        if d and h not in q:
                            self.blind[h] += 1
                        continue
                    many = d and (d.get("many") or t.get("system")) or f in ("@merged", "@is", "@like")
                    vs = texts(t, q[h], many)
                    if f == "@id":
                        i = i or (str(vs[0]) if vs else None)
                    elif f == "@at":
                        x["at"] = x["at"] or (moment(vs[0]) if vs else None)
                    elif f == "@skip":
                        skip = skip or bool(vs) and str(vs[0]).lower() not in ("no", "false", "0")
                    elif f == "@gone":
                        x["gone"] = x["gone"] or bool(vs) and str(vs[0]).lower() in ("yes", "true", "1")
                    elif f == "@merged":
                        x["merged"] += [str(v).split(":")[0] for v in vs]
                    elif f == "@into":
                        x["into"] = str(vs[0]) if vs else None
                    elif f == "@is":
                        x["is"] += [(t["system"] + ":" if t.get("system") else "") + str(v) for v in vs]
                    elif f == "@like":
                        x["like"] += list(map(str, vs))
                    elif d["type"] == "money":
                        if not vs:
                            x["v"].setdefault(f, None)
                            continue
                        v, cur = vs[0], x["cur"]
                        if t.get("cents", cent) and re.match(r"^-?\d+(\.\d+)?$", str(v)):
                            self.cents = True
                            v = float(Decimal(str(v)) / (1 if (cur or base) in WHOLE else 100))
                        if cur and cur != base:
                            if v != 0:
                                x["bad"].append((f, "%s %s" % (v, cur), "in %s; this CRM keeps %s" % (cur, base), "currency"))
                                x["v"].pop(f, None)
                                continue
                        x["v"][f] = v
                    elif "join" in t:
                        x["v"][f] = (t["join"].join([str(x["v"][f])] + [str(v) for v in vs]) if vs else x["v"][f]) if x["v"].get(f) else (str(vs[0]) if vs else None)
                    elif d.get("many"):
                        x["v"][f] = (x["v"].get(f) or []) + [(t["system"] + ":%s" % v if t.get("system") else v) for v in vs] or None
                    elif x["v"].get(f) in (None, ""):
                        x["v"][f] = None if not vs else t["system"] + ":%s" % vs[0] if t.get("system") else moment(vs[0]) if d["type"] in ("date", "datetime") else vs[0]
                        if len(vs) > 1:
                            x["bad"].append((f, "; ".join(map(str, vs[1:])), "it holds one; the first was taken", "more"))
                if skip:
                    self.n["skipped"] += 1
                    continue
                if not i:
                    self.n["unusable"] += 1
                    continue
                was = out.get(i)
                if was and summed:
                    for f, v in x["v"].items():
                        if f in summed:
                            had = was["v"].get(f)
                            try:
                                was["v"][f] = float(Decimal(str(had or 0)) + Decimal(str(v or 0)))
                            except InvalidOperation:
                                was["v"][f] = had if isinstance(had, str) else v
                        elif was["v"].get(f) in (None, "", []):
                            was["v"][f] = v
                    was["bad"] += x["bad"]
                    x = was
                elif was:
                    self.n["twice"] += 1
                    if x["when"] < was["when"]:
                        continue
                out[i] = x
        for i, x in out.items():
            for f, *_ in x["bad"]:
                if f in summed:
                    x["v"].pop(f, None)  # a total with a part missing is no total
            t = x["v"].get(self.t_f)
            self.names[i] = str(t if t not in (None, "") else next((m.as_list(x["v"].get(f))[0] for f in c.uniq_of[self.o] if x["v"].get(f)), ""))
        return out

    def settle(self, i, x):
        """Their values as this CRM holds them. What can't be read, or points at nothing here, is told and left as it is."""
        c, m, v = self.c, self.m, {}
        rec = self.rec.get(i)
        for f, there, why, kind in x["bad"]:
            self.tell("in another currency, left out" if kind == "currency" else "more values than the field holds", i, rec, f, self.show(f, c.recs[rec]["f"].get(f)) if rec else "", there, why)
        for f, raw in x["v"].items():
            d, good, off, lost = self.fs[f], [], [], False
            for y in [z for z in m.as_list(raw) if z not in (None, "")]:
                try:
                    if d["type"] != "link":
                        good.append(c.coerce_one(d, y))
                        continue
                    h = c.lookup(y, d["to"])
                    if len(h) == 1:
                        good += h
                    elif not h and any((b, y) in self.gone_here for b in m.as_list(d["to"])):
                        lost = True
                        self.tell("links to records deleted here, left out", i, rec, f, "", y)
                    else:
                        off.append(y)
                        self.tell("links to records that aren't here yet", i, rec, f, self.show(f, c.recs[rec]["f"].get(f)) if rec else "", y, "matches %d records" % len(h) if h else "", wait=True)
                except ValueError as e:
                    off.append(y)
                    self.tell("can't be read, left as it was", i, rec, f, self.show(f, c.recs[rec]["f"].get(f)) if rec else "", str(y)[:80], str(e).split(" Options: ")[0][:120])
            good = list(dict.fromkeys(good))
            if d.get("many"):
                if good or not (off or lost):
                    v[f] = good or None
                    if off:
                        x.setdefault("part", set()).add(f)  # don't take the unreadable ones for removed
            elif good or not (off or lost):
                v[f] = good[0] if good else None
        return v

    # ---- what we last saw

    def seen(self):
        """{record: {field: last value seen from this system}} from the log, and "@id": which of its ids there it follows."""
        c, out, was, opts = self.c, {}, self.c.fld_was[self.o], self.c.opts_was[self.o]
        for e in c.log:
            if e["op"] != "put" or not str(e.get("src") or "").startswith(self.pre) or e["tx"] in c.undone or e["id"] in c.purged:
                continue
            if opts:
                e = dict(e, **{x: {k: self.m.renamed(opts.get(was.get(k, k), {}), v) for k, v in e[x].items()} for x in ("set", "add", "rm", "seen") if isinstance(e.get(x), dict)})
            for b in (out.setdefault(c._final(e["id"]), {}), self.each.setdefault(e["src"], {})):
                for k, v in (e.get("set") or {}).items():
                    b[was.get(k, k)] = v
                for k, v in (e.get("add") or {}).items():
                    b[was.get(k, k)] = self.m.as_list(b.get(was.get(k, k))) + self.m.as_list(v)
                for k, v in (e.get("rm") or {}).items():
                    b[was.get(k, k)] = [y for y in self.m.as_list(b.get(was.get(k, k))) if y not in self.m.as_list(v)]
                for k, v in e["seen"].items() if isinstance(e.get("seen"), dict) else ():
                    b[was.get(k, k)] = v
        return out

    def last(self, rec, f):
        b = self.base.get(rec, {}).get(f, NONE)
        if b is NONE or b in (None, "", []):
            return NONE if b is NONE else None
        d = self.fs[f]
        if d["type"] == "link":
            b = [self.c._final(y) for y in self.m.as_list(b)]
        if d.get("many"):
            return self.m.as_list(b)
        return b[0] if isinstance(b, list) else b

    def follow(self, rows):
        """Which record here each of theirs is. Merged there: merge here too, so that nobody is here twice."""
        c, m, o = self.c, self.m, self.o
        by, gone = {}, set()
        for r in c.recs.values():
            for x in r["ext"]:
                f = c._final(r["id"])
                if not c.recs[f]["deleted"]:
                    by.setdefault((r["o"], x), []).append(f)
                else:
                    gone.add((r["o"], x))
        self.gone_here = {k for k in gone if k not in by}
        for i, x in list(rows.items()):
            if x["into"] and x["into"] in rows and i not in rows[x["into"]]["merged"]:
                rows[x["into"]]["merged"].append(i)
        self.rec, self.merged, self.alias = {}, {}, {old: i for i, x in rows.items() for old in x["merged"] if old != i}
        for i, x in rows.items():
            if x["gone"] or i in self.alias:
                continue
            ids = [i] + [y for y in x["merged"] if y != i]
            recs = list(dict.fromkeys(r for y in ids for r in by.get((o, self.pre + y), [])))
            if not recs:
                if any((o, self.pre + y) in self.gone_here for y in ids) or any(self.pre + y in c.purged for y in ids):
                    if self.ties.get(i) != "new":
                        if any(self.pre + y in c.purged for y in ids):
                            self.names[i] = "(erased)"
                        self.tell("deleted here, left alone", i, there=self.names[i], do="add --tie %s=new brings it in again" % i)
                        x["skip"] = True
                continue
            keep = recs[0]
            for drop in recs[1:]:
                a, b = self.base.get(keep, {}), self.base.get(drop, {})
                name, k = c.title(drop), len(c.notes)
                try:
                    c.run([{"do": "merge", "keep": keep, "drop": drop, "note": True, "source": "pull:" + self.pre + i}], quiet=True)
                except m.CrmError as e:
                    self.tell("needs a decision", i, keep, why="merged there with '%s', but not here: %s" % (name, str(e).split("\n")[0]), wait=True)
                    continue
                f = c.recs[keep]["f"]
                both = {}
                for g in set(a) | set(b):
                    A, B = (z.get(g, NONE) for z in (a, b))
                    if g in self.fs and self.fs[g].get("many"):
                        both[g] = list(dict.fromkeys(y for z in (A, B) if z is not NONE for y in m.as_list(z)))
                    else:  # not touched here if it is what either of them said last
                        both[g] = next((z for z in (A, B) if z is not NONE and z == f.get(g)), A if A is not NONE else B)
                        x.setdefault("either", {})[g] = [z for z in (A, B) if z is not NONE]
                self.base[keep], x["fused"] = both, True
                self.merged[i] = keep
                self.n["merged"] += 1
                self.tell("merged there, so merged here", i, keep, here=c.title(keep), there=name, why="; ".join((["two records here had the one id %s%s" % (self.pre, i)] if len(by.get((o, self.pre + i), [])) > 1 else []) + c.notes[k:])[:300])
                del c.notes[k:]
            self.rec[i] = keep
        # one record here that stands for two there
        for r in set(self.rec.values()):
            ids = [y[len(self.pre):] for y in c.recs[r]["ext"] if y.startswith(self.pre)]
            mine = [i for i, z in self.rec.items() if z == r]
            old = {y for i in mine for y in rows[i]["merged"]} | {i for i in ids if i in rows and rows[i]["gone"]}
            if self.a.complete:
                old |= {i for i in ids if i not in rows}
            left, own = [i for i in dict.fromkeys(ids + mine) if i not in old], self.base.get(r, {}).get("@id")
            if own not in left:
                own = None
            for i in mine:
                if self.ties.get(i) not in (None, "new") and c._final(c.one(self.ties[i], o)) == r:
                    own, self.used[i] = i, 1
                    self.base[r] = dict(self.each.get(self.pre + i, {}))
            for i in mine:
                if len(left) > 1 and i != own:
                    self.tell("two there, one record here", i, r, there=self.names[i], why="it follows %s" % own if own else "also " + ", ".join(self.pre + y for y in left if y != i),
                              do="" if own else "add --tie %s=%s, and it follows this one; or undo the merge here" % (i, r), wait=not own)
                    del self.rec[i]
                    rows[i]["skip"] = True
                elif len(ids) > 1 and self.base.get(r, {}).get("@id") != i:
                    rows[i]["own"] = True
        self.by = by

    # ---- new ones

    def meet(self, i, x, v, free):
        """A record of theirs that has no id here: the records it could be, and values that already sit on another of theirs."""
        c, o = self.c, self.o
        tied = lambda r: any(y.startswith(self.pre) for y in c.recs[r]["ext"])
        why, clash = {}, []
        for f in c.uniq_of[o]:
            for y in self.m.as_list(v.get(f)):
                for r in free(f, y):
                    (clash.append((f, y, r)) if tied(r) else why.setdefault(r, []).append(f))
        for y in x["like"]:
            for r in c.lookup(y, o):
                why.setdefault(r, []).append(y)
        t = v.get(self.t_f)
        if t and not c.objects[o].get("allow_alikename"):
            for r in c.titles.get((o, self.m.norm_title(t)), []):
                if not tied(r) and not c.apart(o, v, c.recs[r]["f"]):
                    why.setdefault(r, []).append("name")
        return why, clash


def cmd_pull(a, c, m):
    Err = m.CrmError
    system, o = a.system.lower(), c.obj(a.object)
    if not re.match(r"^[a-z][a-z0-9_-]*$", system):
        raise Err("write the system as one word, like hubspot")
    if a.cursor is not None:
        fresh_cursor(a.cursor, Err)
    ends, pages = [], []
    for p in a.pages:
        pages += read(p, m, ends)
    whole = any(ends)  # the last page of a list is here
    if a.complete and not whole:
        raise Err("the last of these pages says there is another one after it, so this isn't the complete list. Fetch the rest, or leave --complete out")
    first = [flat(r) for p in pages for r in p if isinstance(r, dict)]
    cols = list(dict.fromkeys(k for q, _ in first for k in q))
    linked = list(dict.fromkeys(k for _, s in first for k, w in s.items() if w == "associations"))
    if not a.map:
        if not first:
            return print("0 records in those pages")
        rows = [q for q, _ in first]
        g = draft(m, c, o, system, cols, rows, linked)
        some = [dict(q, **{k: "" if v is None else ";".join(map(str, v)) if isinstance(v, list) else str(v) for k, v in q.items()}) for q in rows]
        m.part("import").glance(m, cols, [(0, {h: q.get(h, "") for h in cols}) for q in some], [], {h: str(x["field"] if isinstance(x, dict) else x) for h, x in {**{k: v for k, v in AUTO.items() if k in cols}, **g}.items()},
                                "%d records.%s Nothing pulled: this is a look at the pages. Write a map and run again with --map." % (len(rows), " There are more pages after these." if not whole else ""))
        print("\ndraft map (? is for you to decide):\n" + json.dumps(g, ensure_ascii=False, indent=1))
        return
    with open(a.map, encoding="utf-8-sig") as f:
        mp, away = check_map(m, c, o, json.load(f), cols, system) if first else ([], [])
    c.bulk = True
    P = Pull(a, c, m, system, o)
    P.ties, P.used = {}, {}
    all_ = False
    for t in a.tie or []:
        i, _, to = t.rpartition("=")
        if t == "all":
            all_ = True
        elif not i or not to:
            raise Err("write --tie THEIR_ID=RECORD, or --tie THEIR_ID=new, or --tie all")
        else:
            P.ties[i] = to if to == "new" else c.one(to, o)
    P.base = P.seen()
    rows = P.rows(pages, mp)
    for i in P.ties:
        if i not in rows:
            raise Err("--tie: there is no %s in these pages" % i)
    done = c.syncs.get(system) or {}
    mine = (done.get("objects") or {}).get(o) or {}
    history = not mine.get("finished") and not (done and not done.get("objects") and any(r["o"] == o and any(x.startswith(P.pre) for x in r["ext"]) for r in c.recs.values()))
    P.follow(rows)
    take, keep = set(a.take or []), set(a.keep or [])

    # 1. what changes on records that are already tied, before anything is written
    plan, fresh = {}, []
    for i, x in rows.items():
        if x["gone"] or x.get("skip") or i in P.alias:
            continue
        rec = P.rec.get(i)
        to = P.ties.get(i)
        if not rec:
            to = to or next(iter(dict.fromkeys(h for y in x["is"] for h in c.lookup(y, o))), None)
            if to and to != "new":
                other = [y for y in c.recs[to]["ext"] if y.startswith(P.pre)]
                dead = not other or a.complete and all(y[len(P.pre):] not in rows or rows[y[len(P.pre):]]["gone"] for y in other)
                if not dead or to in plan:
                    P.tell("needs a decision", i, to, why="that record is already %s" % ", ".join(other or [P.pre + plan[to]["i"]]), wait=True)
                    continue
                P.used[i], P.rec[i], x["tie"], x["own"] = 1, to, True, bool(other)
                rec = to
        v = x["now"] = P.settle(i, x)
        if not rec:
            fresh.append(i)
            continue
        plan[rec] = work(P, i, x, v, rec, take, keep)
    # 2. a unique value (an email, a domain) sits on one record: who lets go of it, who wants it
    uniq = c.uniq_of[o]

    def letgo():
        out = set()
        for rec, w in plan.items():
            for f in uniq:
                if f in w["set"]:
                    out |= {(f, str(y).lower(), rec) for y in m.as_list(c.recs[rec]["f"].get(f)) if y not in m.as_list(w["set"][f])}
        return out
    while True:
        left, claimed, again = letgo(), {}, False
        free = lambda f, y: [r for r in c.uniq.get((o, f, str(y).lower()), []) if (f, str(y).lower(), r) not in left]
        for rec, w in plan.items():
            for f in uniq:
                for y in m.as_list(w["set"].get(f)):
                    k = (f, str(y).lower())
                    other = [r for r in free(f, y) if r != rec] or ([claimed[k]] if claimed.get(k, rec) != rec else [])
                    if other:
                        rest = [z for z in m.as_list(w["set"][f]) if z != y]
                        if self_many(P, f) and rest:
                            w["set"][f] = rest
                        else:
                            del w["set"][f]
                        w["seen"].pop(f, None)
                        P.tell("already on another record, left out", w["i"], rec, f, P.show(f, c.recs[rec]["f"].get(f)), str(y), "%s '%s'" % (other[0], c.title(other[0])), wait=True)
                        again = True
                        break
                    claimed[k] = rec
        if not again:
            break
    # 3. new ones: is it someone who is here already?
    adds, want = [], {}
    asked = {}
    for i in fresh:
        x = rows[i]
        v = x["now"]
        if not v.get(P.t_f):
            x["unnamed"] = True
            v[P.t_f] = next((str(m.as_list(v[f])[0]) for f in uniq if v.get(f)), None)
        why, clash = P.meet(i, x, v, free) if P.ties.get(i) != "new" else ({}, P.meet(i, x, v, free)[1] + [(f, y, r) for f in uniq for y in m.as_list(v.get(f)) for r in free(f, y)])
        if why:
            asked[i] = why
        elif not v.get(P.t_f):
            P.tell("needs a decision", i, why="new, but it has no %s" % P.t_f, do="add --tie %s=<record>" % i, wait=True)
        else:
            adds.append((i, x, v, clash))
    times = Counter(next(iter(w)) for w in asked.values() if len(w) == 1)
    for i, why in asked.items():
        x, one = rows[i], next(iter(why)) if len(why) == 1 else None
        own = [y for r in why for y in c.recs[r]["ext"] if y.startswith(P.pre)]
        if all_ and one and times[one] == 1 and not own and one not in plan:
            P.rec[i], x["tie"] = one, True
            plan[one] = work(P, i, x, x["now"], one, take, keep)
            for f in uniq:  # it may want a value that a third record has
                for y in m.as_list(plan[one]["set"].get(f)):
                    if [r for r in free(f, y) if r != one] or (f, str(y).lower()) in claimed:
                        plan[one]["set"].pop(f, None)
                        P.tell("already on another record, left out", i, one, f, "", str(y), wait=True)
                    claimed[f, str(y).lower()] = one
            continue
        alike = "; ".join("same %s as %s [%s]%s" % (" and ".join(dict.fromkeys(by)), c.title(r), r, ", which is already %s" % own[0] if own and any(y in own for y in c.recs[r]["ext"]) else "") for r, by in list(why.items())[:4])
        P.tell("needs a decision", i, one, there=P.names[i], why=alike, do="add --tie %s=%s" % (i, "new" if own else one or next(iter(why))) + ("" if one else ", or another of them"), wait=True)
    for f in uniq:
        for i, x, v, clash in adds:
            for y in m.as_list(v.get(f)):
                k = (f, str(y).lower())
                other = [r for g, z, r in clash if (g, z) == (f, y)] or ([claimed[k]] if k in claimed else [])
                if other:
                    rest = [z for z in m.as_list(v[f]) if z != y]
                    v[f] = rest if self_many(P, f) and rest else None
                    P.tell("already on another record, left out", i, None, f, "", str(y), "%s '%s'" % (other[0], c.title(other[0]) if other[0] in c.recs else P.names.get(other[0], "")), wait=True)
                else:
                    claimed[k] = i

    # 4. write. Rows are checked by now; one that still fails is told and the others go on
    past = {"_past": True} if history else {}
    for rec, w in plan.items():
        for f in uniq:
            y = [z for z in m.as_list(c.recs[rec]["f"].get(f)) if (f, str(z).lower(), rec) in left and claimed.get((f, str(z).lower()), rec) != rec]
            if y:
                c.run([{"do": "set", "ref": rec, "set": {f: [z for z in m.as_list(c.recs[rec]["f"][f]) if z not in y] or None}, "source": P.pre + w["i"], "force": True, "_past": True}], quiet=True)
    for rec, w in plan.items():
        x, k = rows[w["i"]], len(c.out)
        op = {"do": "set", "ref": rec, "set": w["set"], "source": P.pre + w["i"], "force": True, **past}
        if P.pre + w["i"] not in c.recs[rec]["ext"]:
            op["ext"] = [P.pre + w["i"]]
        if x.get("own"):
            w["seen"]["@id"] = w["i"]
        try:
            what = c.run([op], quiet=True)[0][1]
        except Err as e:
            P.tell("could not be written", w["i"], rec, why=str(e).split("\n")[0][:200], wait=True)
            continue
        ev = next((e for e in c.out[k:] if e["op"] == "put" and e["id"] == rec), None)
        if w["seen"]:
            ev = ev or c.emit("put", id=rec, src=P.pre + w["i"])
            ev["seen"] = w["seen"]
        P.n["tied" if x.get("tie") else "changed" if what == "updated" and w["set"] else "same"] += 1
    for i, x, v, _ in adds:
        k, at = len(c.out), None
        try:
            at = c.when(x["at"]) if x["at"] else None
        except Err:
            pass
        try:
            rec = c.run([{"do": "add", "object": o, "set": {f: y for f, y in v.items() if y is not None}, "ext": [P.pre + i], "source": P.pre + i, "force": True, "at": at, **past}], quiet=True)[0][0]
        except Err as e:
            P.tell("could not be written", i, why=str(e).split("\n")[0][:200], wait=True)
            continue
        ev = next(e for e in c.out[k:] if e["op"] == "put" and e["id"] == rec)
        own = {f: None for f in ev.get("set") or {} if v.get(f) is None or f == P.t_f and x.get("unnamed")}  # what the design filled in, they never said
        if own:
            ev["seen"] = own
        P.rec[i] = rec
        P.n["added"] += 1

    # 5. gone from there
    for r in list(c.recs.values()):
        if r["o"] != o or r["deleted"]:
            continue
        ids = [y[len(P.pre):] for y in r["ext"] if y.startswith(P.pre)]
        out = [i for i in ids if (a.complete if i not in rows else rows[i]["gone"]) and i not in P.alias]
        if out and len(out) == len(ids):
            P.tell("gone from there, still here", out[-1], r["id"], do="crm.py delete %s, if it should go here too" % r["id"])
    for k in [x for x in list(take) + list(keep) if x != "all" and x not in P.used]:
        raise Err("there is no conflict '%s' in these pages. Write --take or --keep THEIR_ID.field, as listed" % k)
    report(a, c, m, P, rows, history, away, whole, mine, done)


def self_many(P, f):
    return bool(P.fs[f].get("many"))


def work(P, i, x, v, rec, take, keep):
    """What to set on a record that is here, and what was seen but needs no change."""
    c, m, have, w = P.c, P.m, P.c.recs[rec]["f"], {"i": i, "set": {}, "seen": {}}
    for f, T in v.items():
        d, H, B = P.fs[f], have.get(f), P.last(rec, f)
        if f in x.get("either", {}) and B != H and T in x["either"][f]:
            B = T
        key = "%s.%s" % (i, f)
        eq = (lambda a_, b: sorted(map(str, m.as_list(a_))) == sorted(map(str, m.as_list(b)))) if d.get("many") else lambda a_, b: a_ == b
        if T is None and f == P.t_f and H in [y for g in c.uniq_of[P.o] for y in m.as_list(have.get(g))]:  # named after its address: that name follows the address
            T = next((str(m.as_list(v[g])[0]) for g in c.uniq_of[P.o] if v.get(g)), H)
            if T != H:
                w["set"][f], w["seen"][f] = T, None
            continue
        if T is None and (f == P.t_f or f == P.sf):  # a record needs these
            if B not in (NONE, None):
                w["seen"][f] = None
                P.tell("emptied there, kept here", i, rec, f, P.show(f, H), "", "a %s needs one" % P.o)
            continue
        if x.get("fused") and T is not None:  # the log holds what two of theirs said; from here on it is this
            w["seen"][f] = T
        if eq(H, T):
            if B is NONE and T is not None or B is not NONE and not eq(B, T):
                w["seen"][f] = T
            continue
        if d.get("from") == P.system:
            w["set"][f] = T
        elif d.get("many"):  # item by item: what they added comes in, what they took out goes, what was added here stays
            was, now = [] if B in (NONE, None) else B, m.as_list(T)
            out = [y for y in was if y not in now and f not in x.get("part", ())]
            new = [y for y in m.as_list(H) if y not in out]
            new += [y for y in now if y not in new and y not in was]
            if B is NONE or not eq(was, now):
                w["seen"][f] = T
            if not eq(new, H):
                w["set"][f] = new or None
            if not eq(new, T):
                P.tell("changed only here, kept", i, rec, f, P.show(f, new), P.show(f, T))
            if x.get("fused") and out:
                P.tell("merged there, so merged here", i, rec, f, P.show(f, new), P.show(f, T), "not kept there, so left out here: " + P.show(f, out))
        elif B is NONE and H is None or B is not NONE and B == H:
            w["set"][f] = T
        elif B is NONE and T is None:
            P.tell("changed only here, kept", i, rec, f, P.show(f, H), "")
        elif B is not NONE and B == T:
            P.tell("changed only here, kept", i, rec, f, P.show(f, H), P.show(f, T))
        elif key in take or "all" in take:
            w["set"][f], P.used[key] = T, 1
        elif key in keep or "all" in keep:
            w["seen"][f], P.used[key] = T, 1
            P.tell("changed only here, kept", i, rec, f, P.show(f, H), P.show(f, T))
        else:
            w["seen"].pop(f, None)
            P.tell("conflicts", i, rec, f, P.show(f, H), P.show(f, T), "never compared before" if B is NONE else "was " + (P.show(f, B) or "empty"), "add --take %s or --keep %s" % (key, key), wait=True)
    return w


def fresh_cursor(cursor, Err):
    if not str(cursor).strip():
        raise Err("the cursor is empty. Give the time this pull began, less a few minutes, or what the system calls its cursor")
    if ahead(cursor):
        raise Err("the cursor %s is in the future: every change until then would be missed" % cursor)


ORDER = (("needs a decision", 20, "the same one, or another? Answer with these, on the same command (--tie all takes every one with a single match, --tie ID=new makes a separate record)"),
         ("two there, one record here", 20, ""), ("conflicts", 20, "changed on both sides, so nothing was written. --take ID.field is theirs, --keep ID.field is yours; either can be all"),
         ("could not be written", 20, ""), ("already on another record, left out", 10, ""), ("links to records that aren't here yet", 10, "bring those in, then run these pages again"),
         ("in another currency, left out", 10, ""), ("can't be read, left as it was", 10, ""), ("more values than the field holds", 5, ""), ("gone from there, still here", 20, "nothing was deleted. Ask"),
         ("merged there, so merged here", 10, ""), ("emptied there, kept here", 10, ""), ("deleted here, left alone", 5, ""), ("links to records deleted here, left out", 5, ""), ("changed only here, kept", 5, ""))


def report(a, c, m, P, rows, history, away, whole, mine, done):
    n, o, system = P.n, P.o, P.system
    live = [i for i, x in rows.items() if not x["gone"] and i not in P.alias]
    here = [r for r in c.recs.values() if r["o"] == o and not r["deleted"] and any(y.startswith(P.pre) for y in r["ext"])]
    held = len({x["their id"] for x in P.say.get("needs a decision", [])})
    print("%s %s: %d rows. %d added, %d changed, %d tied, %d merged, %d the same, %d held" % (system, o, sum(1 for _ in rows), n["added"], n["changed"], n["tied"], n["merged"], n["same"], held))
    for k, t in (("twice", "came twice; the newest was used"), ("unusable", "had no id and were left out"), ("skipped", "left out by @skip")):
        if n[k]:
            print("%d %s" % (n[k], t))
    if history and (n["added"] or n["changed"] or n["tied"]):
        print("written as history: no tasks, no stage rules. That ends once a pull of %s is finished with --cursor or --complete" % o)
    tied = {P.rec[i] for i in live if i in P.rec}
    print("count: %d there%s, %d of them here%s" % (len(live), "" if a.complete else " in these pages", len(tied), "; %d here are tied to %s in all" % (len(here), system)))
    for f, d in P.fs.items():
        if d["type"] == "money" and any(f in x["v"] for x in rows.values()):
            there = sum(x["now"].get(f) or 0 for i, x in rows.items() if i in live and "now" in x)
            ours = sum(c.recs[r]["f"].get(f) or 0 for r in tied)
            odd = [x for x in P.say.get("in another currency, left out", []) if x["field"] == f]
            print("%s: %s there, %s here%s%s%s" % (f, P.show(f, there) or 0, P.show(f, ours) or 0, "" if abs(there - ours) < .005 else ". The difference is in what is listed below", "; %d in another currency not counted" % len(odd) if odd else "",
                                                 "; read from cents" if P.cents else "" if any(x["cur"] for x in rows.values()) or not there else "; the pages don't say which currency, so read as %s" % (c.schema.get("currency") or "USD")))
    for h in away:
        print("the pages have no '%s', so that was left as it is.%s" % (h, " HubSpot's search never returns links: read those records again by id, with associations" if system == "hubspot" and link_to(m, c, o, h) else m.close(h, {k for x in rows.values() for k in x["v"]})))
    for h, k in P.blind.items():
        if h not in away:
            print("%d rows say nothing about '%s'; left as it is" % (k, h))
    out, rec = os.path.join(c.root, "out", "pull-%s-%s.csv" % (system, o)), [(k, x) for k, *_ in ORDER for x in P.say.get(k, [])]
    cut, num = False, 0
    for k, lim, hint in ORDER:
        xs = P.say.get(k, [])
        if xs:
            print("\n%s (%d)%s" % (k.upper(), len(xs), ": " + hint if hint else ""))
        for x in xs[:lim]:
            num += 1
            what = "%s: " % x["field"] if x["field"] else ""
            both = "here '%s', there '%s'" % (x["here"][:60], x["there"][:60]) if x["field"] and x["here"] != "" else "'%s'" % x["there"][:60] if x["field"] else ""
            print("  %d. %s '%s'%s  %s%s%s%s" % (num, x["their id"], x["name"][:60], " [%s]" % x["record"] if x["record"] else "", what, both, ("; " if both else "") + x["why"][:200] if x["why"] else "", "   " + x["answer"] if x["answer"] else ""))
        cut = cut or len(xs) > lim
        if len(xs) > lim:
            print("  and %d more" % (len(xs) - lim))
    if rec:
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["what"] + list(rec[0][1]))
                w.writerows([k] + [m.csv_safe(str(y)) for y in x.values()] for k, x in rec)
            print("\nall %d, in full: %s" % (len(rec), out))
        except OSError as x:
            print("\nthe full list could not be written to %s (%s)" % (out, x.strerror or x))
    elif os.path.isfile(out):
        os.remove(out)
    miss = [x for x in c.notes if " is missing " in x]
    if miss:
        print("%d records lack a required field (see check)" % len(miss))
    says = [x for x in c.notes if x not in miss]
    for x in says[:10]:
        print("note: " + x)
    if len(says) > 10:
        print("note: and %d more" % (len(says) - 10))
    # what still waits is not sent again by a pull of changes, so it is remembered here by its id
    old = [i for i in mine.get("waiting") or [] if i not in rows and i not in P.alias and not a.complete]
    wait = old + [i for i in P.wait if i not in old]
    if old:
        print("\nwaiting since an earlier pull and not in these pages; read them by id: %s%s" % (", ".join(old[:30]), " and %d more" % (len(old) - 30) if len(old) > 30 else ""))
    if P.wait:
        print("\n%d of these wait for an answer or a link. Run the same pages again after that: a pull of later changes won't bring them" % len(P.wait))
    cursor = a.cursor if whole else None
    if a.cursor and not whole:
        print("\nthe cursor was not moved: the last of these pages says there is another one after it")
    finished = bool(mine.get("finished") or whole and (cursor or a.complete))
    if cursor and cursor != mine.get("cursor") or set(wait) != set(mine.get("waiting") or []) or finished != bool(mine.get("finished")):
        c.emit("sync", system=system, cursor=cursor, object=o, waiting=wait, finished=finished or None)
    if a.dry_run:
        return print("\ndry run: nothing written")
    tx = c.commit()
    now = cursor or mine.get("cursor") or done.get("cursor")
    print("\n" + ("saved %s (one undo takes back all of it%s)" % (tx, ", the cursor too" if cursor else "") if tx else "nothing to change") + ("; cursor %s" % now if now else ""))
