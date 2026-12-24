"""Bring in a spreadsheet: CSV, TSV, Excel (.xlsx) or a JSON list. Used by "crm.py import"."""
import csv, html, io, json, os, re, zipfile, zlib
from collections import Counter
from datetime import datetime, timedelta
from xml.etree import ElementTree

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
BIG = 600 * 1024 * 1024
KEYS = {"field", "values", "join", "system", "object", "split"}
HISTORY = {"activities": ("on", "text", "at", "kind"), "tasks": ("title", "on", "due", "done", "owner")}
GUESS = {"email": "email|e-mail|email address|work email|e-mail 1 - value", "phone": "phone|phone number|mobile|mobile phone number|mobile phone|cell|phone 1 - value",
         "domain": "domain|company domain name|website|website url|url", "name": "name|full name|deal name|opportunity name|company name|company|account name|organization name",
         "title": "title|job title|role|position|subject", "role": "job title|title|position", "size": "number of employees|employees|employee count|company size",
         "amount": "amount|value|deal value|deal amount", "stage": "stage|deal stage|stage name|status",
         "close_date": "close date|expected close|expected close date|closed date|closing date", "lost_reason": "lost reason|loss reason|reason for loss|closed lost reason", "company": "company|company name|associated company|account|account name|organization",
         "owner": "owner|contact owner|deal owner|company owner|account owner|assigned to|activity assigned to", "text": "text|note|notes|note body|note content|content|body|description|comments|activity notes|call notes|meeting notes",
         "at": "activity date time|start date time|date|activity date|created|create date|date created|timestamp|time|add time|created time", "on": "company|contact|name|record|associated contact|associated company", "kind": "kind|type|activity type",
         "due": "due|due date|activity date", "done": "done|completed|complete|status"}
BEGAN = ("date", "date added", "added", "added on", "create date", "created", "created at", "created date", "date created", "created time", "add time", "deal created", "person created", "organization created")
SAME = [("company", "account", "organization"), ("contact", "person"), ("deal", "opportunity")]  # what other CRMs call them
CLOSED = re.compile(r"^(done|completed?|closed|yes|true|1)$")
OPEN = ("", "no", "false", "0", "open", "to do", "todo", "not done", "not started", "pending", "planned", "waiting", "waiting on someone else", "in progress", "deferred")
OWN_ID = ("record id", "record id contact", "record id company", "record id deal", "id")


def key(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


# ---------------------------------------------------------------- reading files

def _col(ref):
    n = 0
    for ch in re.match(r"[A-Z]*", ref or "")[0]:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xlsx(path, sheet, Err):
    """Rows of one sheet as text, with real dates. Only the standard library."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise Err("that Excel file is damaged; open it and save it again")
    with z:
        if sum(i.file_size for i in z.infolist()) > BIG:
            raise Err("that Excel file is too big to read here; save each sheet as CSV")
        have = set(z.namelist())

        def xml(n):
            try:
                return ElementTree.fromstring(z.read(n)) if n in have else None
            except (ElementTree.ParseError, zipfile.BadZipFile, RuntimeError) as x:
                raise Err("can't read that Excel file (%s). If it has a password, remove it first" % x)
        book = xml("xl/workbook.xml")
        if book is None:
            raise Err("that isn't an Excel workbook; save it as .xlsx or CSV")
        rels = {r.get("Id"): r.get("Target", "") for r in (xml("xl/_rels/workbook.xml.rels") if "xl/_rels/workbook.xml.rels" in have else [])}
        names = []
        for s in book.iter(NS + "sheet"):
            rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
            t = rels.get(rid, "").lstrip("/")
            names.append((s.get("name"), t if t.startswith("xl/") else "xl/" + t))
        pick = [t for n, t in names if n == sheet] or ([t for n, t in names if key(n) == key(sheet)] if sheet else [names[0][1]] if names else [])
        if not pick:
            raise Err("no sheet called '%s'. It has: %s" % (sheet, ", ".join(n for n, _ in names)))
        pr = book.find(NS + "workbookPr")
        base = datetime(1904, 1, 1) if pr is not None and pr.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
        # a rich-text cell is several runs; the phonetic guides beside Japanese names are not part of the text
        text = lambda e: "".join(t.text or "" for r in ([e] + list(e.findall(NS + "r"))) for t in r.findall(NS + "t"))
        ss = xml("xl/sharedStrings.xml")
        shared = [text(e) for e in ss.findall(NS + "si")] if ss is not None else []
        st, isdate = xml("xl/styles.xml"), []
        if st is not None:
            fm = {int(f.get("numFmtId")): f.get("formatCode", "") for f in st.iter(NS + "numFmt")}
            for x in st.findall(NS + "cellXfs/" + NS + "xf"):
                n = int(x.get("numFmtId", 0))
                code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", fm.get(n, ""))
                isdate.append(14 <= n <= 17 or n == 22 or 27 <= n <= 36 or 50 <= n <= 58 or bool(re.search(r"[yd]", code, re.I)))
        root, rows = xml(pick[0]), []
        for r in root.iter(NS + "row") if root is not None else []:
            row = []
            for c in r.findall(NS + "c"):
                i = _col(c.get("r"))
                i = len(row) if i < 0 else i
                if i > 2000:
                    continue
                row += [""] * (i + 1 - len(row))
                ty, v = c.get("t"), c.findtext(NS + "v")
                if ty == "inlineStr":
                    e = c.find(NS + "is")
                    v = text(e) if e is not None else ""
                elif ty == "s":
                    v = shared[int(v)] if v and v.isdigit() and int(v) < len(shared) else ""
                elif ty == "b":
                    v = "yes" if v == "1" else "no"
                elif ty == "e":
                    v = ""
                elif v and ty in (None, "n"):
                    try:
                        f = float(v)
                        k = int(c.get("s", 0))
                        if k < len(isdate) and isdate[k] and 0 < f < 2958466:
                            d = base + timedelta(seconds=round(f * 86400))
                            v = d.strftime("%Y-%m-%d") if f == int(f) else d.strftime("%Y-%m-%d %H:%M")
                        else:
                            v = str(int(f)) if f == int(f) and abs(f) < 1e15 else repr(round(f, 9)) if abs(f) < 1e15 else v
                    except (ValueError, OverflowError):
                        pass
                row[i] = v or ""
            rows.append(row)
        return rows, [n for n, _ in names]


def _text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace").lstrip("\ufeff")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def read_table(path, sheet, Err):
    """(columns, rows as dicts with their line number, sheet names)"""
    with open(path, "rb") as f:
        raw = f.read()
    sheets, grid = [], None
    if raw[:4] == b"PK\x03\x04":
        try:
            grid, sheets = _xlsx(path, sheet, Err)
        except (zlib.error, NotImplementedError, TypeError, ValueError, KeyError, IndexError, OSError, EOFError) as x:
            raise Err("that Excel file is damaged (%s); open it and save it again" % x)
    elif raw[:4] == b"\xd0\xcf\x11\xe0":
        raise Err("that is an old .xls file, or one with a password. Open it and save it as .xlsx or CSV")
    elif raw[:5] == b"%PDF-" or b"\x00" in raw[:2000].replace(b"\x00\x00", b"\x00") and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise Err("that isn't a spreadsheet. It takes CSV, TSV, .xlsx or a JSON list")
    else:
        text = _text(raw).replace("\x00", "")
        if text.lstrip()[:1] in "[{" and text.strip():
            try:
                x = json.loads(text)
                if isinstance(x, dict):
                    x = next((v for v in x.values() if isinstance(v, list)), [x])
                flat = lambda v: ";".join(map(flat, v)) if isinstance(v, list) else json.dumps(v) if isinstance(v, dict) else "" if v is None else ("yes" if v else "no") if isinstance(v, bool) else str(v)
                x = [{**{k: v for k, v in r.items() if not isinstance(v, dict)}, **{q: w for k, v in r.items() if isinstance(v, dict) for q, w in v.items()}} for r in x if isinstance(r, dict)]
                heads = list(dict.fromkeys(str(k) for r in x for k in r))
                grid = [heads] + [[flat(r.get(h)) for h in heads] for r in x]
            except ValueError:
                pass
        if grid is None:
            csv.field_size_limit(2 ** 31 - 1)
            tries = []
            for d in ",;\t|":  # the separator that gives the most columns, most evenly
                try:
                    g = list(csv.reader(io.StringIO(text, newline=""), delimiter=d))
                except csv.Error:
                    continue
                w = Counter(len(r) for r in g[:200] if any(c.strip() for c in r))
                n, k = max(w.items(), key=lambda x: (x[0] > 1, x[1], x[0])) if w else (0, 0)
                tries.append(((n > 1) * k, n, g))
            if not tries:
                raise Err("can't read that file as a table; save it again as CSV")
            grid = max(tries, key=lambda x: (x[0], x[1]))[2]
    grid = [(n, [str(c) for c in r]) for n, r in enumerate(grid, 1) if any(str(c).strip() for c in r)]
    if not grid:
        return [], [], sheets
    # some exports open with a title or a few lines of notes; the header is the first row as wide as the table
    full = [sum(1 for c in r if c.strip()) for _, r in grid[:60]]
    wide = Counter(len(r) for _, r in grid[:60]).most_common(1)[0][0]
    start = next((k for k in range(min(20, len(full))) if full[k] >= max(1, min(wide, max(full)) * 0.6)), 0)
    heads, seen = [], Counter()
    for h in grid[start][1]:
        h = re.sub(r"\s+", " ", h).strip()
        seen[h] += 1
        heads.append("%s (%d)" % (h, seen[h]) if h and seen[h] > 1 else h)
    bare = lambda v: v[1:] if v[:1] == "'" and v[1:2] and v[1] in "=+-@" else v  # the quote that keeps a cell from running as a formula
    rows = [(n, {h: bare(r[i].strip()) if i < len(r) else "" for i, h in enumerate(heads) if h}) for n, r in grid[start + 1:]]
    return [h for h in heads if h], rows, sheets


# ---------------------------------------------------------------- the map

def origin(heads):
    """Which CRM wrote this file, and what it calls the records in it. Told from the way it names its columns."""
    pre = Counter(x[1] for x in (re.match(r"(Deal|Person|Organization|Activity|Note|Lead|Product) - ", h) for h in heads) if x)
    if sum(pre.values()) * 2 > len(heads):
        return "pipedrive", pre.most_common(1)[0][0].lower()
    kind = lambda *marks: next((k for k, need in marks if any(n in heads for n in need)), None)
    if "Record Id" in heads:
        return "zoho", kind(("deal", ["Deal Name"]), ("contact", ["Last Name", "Contact Owner"]), ("company", ["Account Owner"]))
    if "Id" in heads and any(h in heads for h in ("IsDeleted", "OwnerId", "AccountId", "WhoId", "StageName", "CreatedById")):
        return "salesforce", kind(("deal", ["StageName"]), ("activity", ["WhoId", "WhatId"]), ("contact", ["LastName"]), ("company", ["NumberOfEmployees", "Industry"]))
    if any(re.match(r"Record ID\b", h) for h in heads):
        return "hubspot", None
    return None, None


def label(h, system, kind):
    """What a column is called once the old CRM's way of writing it is taken off."""
    m = re.match(r"(\w+) - (.+)", h) if system == "pipedrive" else None
    if m:
        h = m[2] if m[1].lower() == kind else m[1] + " " + m[2]
    return key(re.sub(r"([a-z])([A-Z])", r"\1 \2", h) if system == "salesforce" else h)


def same(ob):
    return next((x for x in SAME if ob in x), (ob,))

def draft(m, c, o, heads, rows):
    """A first map. "?" marks what a person or Claude must decide."""
    fs = c.objects[o]["fields"] if o not in HISTORY else {k: {"type": "text"} for k in HISTORY[o]}
    system, kind = origin(heads)
    moved = system in ("pipedrive", "zoho", "salesforce")
    lab = {h: label(h, system, kind) for h in heads}
    out, used, by = {}, set(), {lab[h]: h for h in reversed(heads)}
    t = c.objects[o]["title"] if o not in HISTORY else None
    if moved:
        old_ids(c, o, fs, t, system, lab, out, used)
    linked = any(d["type"] == "link" and set(same(x)) & set(SAME[0]) for d in fs.values() for x in m.as_list(d.get("to")))
    if t and "first name" in by and "last name" in by:
        out[by["first name"]], out[by["last name"]] = t, {"field": t, "join": " "}
        used.add(t)
    for names in (lambda f, d: [key(f)], lambda f, d: [x for x in GUESS.get(f, "").split("|") if x and not (f == t and linked and x.split()[0] in SAME[0])]):
        for f, d in fs.items():
            h = next((by[n] for n in names(f, d) if n in by and by[n] not in out), None)
            if f == "on" and moved:  # old_ids has these, or ways will
                continue
            if f == "on" and not t and not h:  # who it was with: a column of email addresses, or one that says so
                h = next((x for x in heads if x not in out and (lab[x] in ("who", "with", "person", "people", "contacts", "customer", "client", "attendees") or
                          sum("@" in r[x] for _, r in rows) * 2 > len(rows))), None)
            if f in used or d["type"] == "formula" or not h:
                continue
            used.add(f)
            out[h] = f
            if d["type"] == "person" and c.people:
                vs = sorted({r[h] for _, r in rows if r.get(h)})
                if len(vs) <= 40 and any(not c._person(v) for v in vs):
                    out[h] = {"field": f, "values": {v: c._person(v) or "?" for v in vs}}
            if d["type"] in ("choice", "stage"):
                ops, vs = [m.opt_name(x) for x in d["options"]], sorted({r[h] for _, r in rows if r.get(h)})
                ends = {x["kind"]: x["name"] for x in reversed(d["options"]) if isinstance(x, dict) and x.get("kind") in ("won", "lost")}
                if len(vs) <= 40 and any(v.lower() not in [x.lower() for x in ops] for v in vs):
                    out[h] = {"field": f, "values": {v: next((x for x in ops if key(x) == key(v)), None)
                                                    or next((ends[k] for k in ends if k in key(v)), "?") for v in vs}}
    if t:
        money = [f for f, d in fs.items() if d["type"] == "money"]
        for h in heads:
            k = lab[h]
            if h not in out and t not in used and k in (o, o + " name", o.replace("_", " "), o.replace("_", " ") + " name"):
                out[h] = t  # a "Customer" column, when importing customers, is their name
                used.add(t)
            elif h not in out and len(money) == 1 and money[0] not in used and (re.search(r"[$\u20ac\u00a3]", h) or set(k.split()) & {"price", "quote", "amount", "value", "cost", "total", "budget", "fee"}):
                out[h] = money[0]
                used.add(money[0])
            elif h not in out and k in ("last activity date", "last activity", "last activity time", "last contacted", "last contact", "last contact date"):
                out[h] = "@last"
            elif h not in out and k in ("notes", "note", "comments", "comment", "remarks", "details") + (("description",) if moved else ()) and any(r.get(h) for _, r in rows):
                out[h] = "@note"
    if moved:
        ways(m, c, o, fs, t, system, lab, by, out, used, rows)
    cur = next((h for h in heads if h not in out and lab[h] in ("currency", "currency of value", "currency iso code", "deal currency", "currency code")), None)
    if cur and t:  # beside the amount, so a deal in another currency is refused and not read as this one
        paid = next((h for h, x in out.items() if isinstance(x, str) and fs.get(x, {}).get("type") == "money"), None)
        if paid:
            out = {k: v for h, x in out.items() for k, v in ([(h, x), (cur, {"field": x, "join": " "})] if h == paid else [(h, x)])}
    for h in heads if not moved else []:  # "Associated Contact IDs", "AccountId": the linked record's id in the old system
        k = key(re.sub(r"([a-z])([A-Z])", r"\1 \2", h))
        if h not in out and re.search(r"\bids?$", k) and k not in OWN_ID:
            for ob in c.objects:
                if re.search(r"\b%s" % ob, k) or (ob == "company" and "account" in k):
                    f = "on" if not t else next((f for f, d in fs.items() if d["type"] == "link" and ob in m.as_list(d["to"]) and f not in used), None)
                    if f:
                        used.add(f)
                        out[h] = dict({"field": f, "system": "hubspot" if k.startswith("associated") else "old"}, **({"object": ob} if not t else {}))
                    break
    for h in heads:
        k = lab[h]
        mine = "@id:" + (system or "old")
        if not t and k in OWN_ID and h not in out:
            out[h] = mine
        if h not in out and t:
            if k in BEGAN and "@at" not in out.values():
                out[h] = "@at"
            elif k in OWN_ID and not any(str(x).startswith("@id:") for x in out.values()):
                out[h] = mine
    return out


def old_ids(c, o, fs, t, system, lab, out, used):
    """Columns that hold the old id of another record. They come before names, because two people can share a name."""
    for h, k in lab.items():
        if not re.search(r"\bids?$", k) or k in OWN_ID or "owner" in k:
            continue
        ob = next((x for x in c.objects if any(re.search(r"\b%s\b" % re.escape(w), k) for w in same(x))), None)
        if not t:
            if ob:
                out[h] = {"field": "on", "system": system, "object": ob}
            elif k in ("who id", "what id", "parent id"):  # a person or a deal or a company: its id alone says which
                out[h] = {"field": "on", "system": system}
        elif ob and ob != o:
            f = next((f for f, d in fs.items() if d["type"] == "link" and ob in ([d["to"]] if isinstance(d["to"], str) else d["to"]) and f not in used), None)
            if f:
                used.add(f)
                out[h] = {"field": f, "system": system}


def ways(m, c, o, fs, t, system, lab, by, out, used, rows):
    """What Pipedrive, Zoho and Salesforce each do in their own way."""
    says = lambda h: sorted({r[h] for _, r in rows if r.get(h)})
    gone = by.get("is deleted")
    if gone:
        out[gone] = {"field": "@skip", "values": {"1": "yes", "true": "yes"}}
    if not t:
        if not any(isinstance(x, dict) and x["field"] == "on" for x in out.values()):  # no ids in this file: names
            for ob in c.objects:
                for h in [by[w] for w in same(ob) + (("contact person",) if "contact" in same(ob) else ()) if w in by]:
                    out[h] = {"field": "on", "object": ob}
        done = by.get("done") or by.get("status")
        if done and system != "zoho":  # one file holds both what happened and what is still to do
            shut = lambda v: bool(CLOSED.match(key(v)))
            skip = {v: "yes" for v in says(done) if shut(v) == (o == "tasks")}
            out[done] = [x for x in ("done" if o == "tasks" else None, {"field": "@skip", "values": skip} if skip else None) if x] or ""
        if o == "activities":
            a, b = by.get("subject"), next((by[x] for x in ("note", "description") if x in by), None)
            if a and b:
                out.pop(b, None)
                out[a], out[b] = "text", {"field": "text", "join": ": "}
            if system == "pipedrive" and "due date" in by:
                for h in [h for h, x in out.items() if x == "at"]:
                    del out[h]
                out[by["due date"]] = "at"
        return
    for f, d in fs.items():
        if d["type"] == "link" and f not in used:  # no ids in this file, so go by what names it best
            to = {w for x in m.as_list(d["to"]) if x != o for w in same(x)}
            names = [w + e for w in same("contact") + same("company") if w in to for e in (" email", " person", " name", "")]
            h = next((by[n] for n in names if n in by and by[n] not in out and says(by[n])), None)
            if h:
                used.add(f)
                out[h] = f
        elif d["type"] in ("email", "phone"):
            like = r"((secondary|other) )?email( (work|home|other))?" if d["type"] == "email" else r"((home|other|work) )?(phone|mobile)( phone)?( (work|home|mobile|other))?"
            if f in used or f in GUESS:
                for h, k in lab.items():
                    if h not in out and re.fullmatch(like, k) and says(h):
                        used.add(f)
                        out[h] = f
    if t not in used and "title" in by and system == "pipedrive":
        out[by["title"]] = t
        used.add(t)
    sf, st = c.stage_of.get(o), by.get("status")
    if system == "pipedrive" and sf and st:
        # a deal that was won or lost keeps its last open stage beside that, so Status speaks first
        ends = {x["kind"]: x["name"] for x in reversed(fs[sf]["options"]) if isinstance(x, dict) and x.get("kind") in ("won", "lost")}
        stage, rest = by.get("stage"), {h: x for h, x in out.items() if h != st}
        to = {v: ends.get(key(v), "") for v in says(st)}
        if stage and isinstance(rest.get(stage), dict):
            still = {r[stage] for _, r in rows if not to.get(r.get(st))}
            rest[stage]["values"] = {v: x if v in still else "" for v, x in rest[stage]["values"].items()}
        out.clear()
        out.update({st: {"field": sf, "values": to}}, **rest)
    cd = next((f for f in ("close_date", "closed", "closed_on") if fs.get(f, {}).get("type") == "date"), None)
    if system == "pipedrive" and cd:  # the day it really closed, before the day it was expected to
        ex = [h for h, x in out.items() if x == cd]
        for h in ex:
            del out[h]
        out.update({h: cd for h in [by[k] for k in ("won time", "lost time") if k in by and says(by[k])] + ex})


def glance(m, heads, rows, sheets, guess, first):
    print(first)
    if len(sheets) > 1:
        print("sheets: %s. Choose one with --sheet" % ", ".join(sheets))
    T = []
    for h in heads:
        vs = [r[h] for _, r in rows if r[h]]
        dv = list(dict.fromkeys(vs))
        to = guess.get(h, "")
        T.append([h, "%d%%" % round(100 * len(vs) / max(1, len(rows))), len(dv), " | ".join(x[:60] for x in (dv[:8] if len(dv) <= 12 else dv[:3])).replace("\n", " "), ", ".join(x["field"] if isinstance(x, dict) else x for x in m.as_list(to))])
    print(m.table(["column", "filled", "distinct", "values", "guess"], T, 90))


def look(a, m):
    """What is in a file, before there is a CRM to put it in."""
    heads, rows, sheets = read_table(a.file, a.sheet, m.CrmError)
    glance(m, heads, rows, sheets, {}, "%d rows. There is no CRM here yet, so this only shows what is in the file. Design one around it, then import." % len(rows))


def check_map(m, c, o, mp, heads):
    Err = m.CrmError
    if not isinstance(mp, dict) or not mp:
        raise Err("the map must be an object: {\"Column\": \"field\"}")
    out, errs = [], []
    for h, to in ((h, t) for h, x in mp.items() for t in (x if isinstance(x, list) else [x])):  # a column can feed several fields
        if to in (None, ""):
            continue
        t = dict(to) if isinstance(to, dict) else {"field": to}
        f = t.get("field")
        if h not in heads:
            errs.append("the file has no column '%s'.%s" % (h, m.close(h, heads)))
        elif not isinstance(f, str) or not f or set(t) - KEYS or not isinstance(t.get("values") or {}, dict) or any(not isinstance(t.get(k, "x"), str) for k in ("join", "system", "object", "split")):
            errs.append("'%s': write a field name, or {\"field\": ..., with any of %s}" % (h, ", ".join(sorted(KEYS - {"field"}))))
        elif f.startswith("@"):
            if f != "@skip" and (o in HISTORY and not f.startswith("@id:") or f not in ("@at", "@note", "@last")) and not re.match(r"^@id:[a-z][a-z0-9_-]*$", f):
                errs.append("'%s': '%s' isn't one of the special targets. They are @at (when it began), @note (kept as a note on the record), @last (when they were last in touch), @skip (leave the row out) and @id:hubspot (its id there)" % (h, f))
        elif o in HISTORY:
            if f not in HISTORY[o]:
                errs.append("'%s': %s take %s" % (h, o, ", ".join(HISTORY[o])))
            elif t.get("object"):
                t["object"] = c.obj(t["object"])
        else:
            try:
                t["field"], t["d"] = c.field(o, f)
            except Err as x:
                errs.append("'%s': %s" % (h, x))
        if "?" in (t.get("values") or {}).values() if isinstance(t.get("values"), dict) else False:
            errs.append("'%s': decide what these mean, or give them \"\" to leave them out: %s" % (h, ", ".join(k for k, v in t["values"].items() if v == "?")))
        if isinstance(t.get("values"), dict):
            t["values"] = {str(k).strip().lower(): v for k, v in t["values"].items()}
        out.append((h, t))
    if errs:
        raise Err("the map has problems:\n  - " + "\n  - ".join(errs))
    return out


def plain(v):
    """Notes often come out as web page code."""
    if re.search(r"<(p|br|div|span|ul|li|a|b|strong|body|html)\b[^>]*>", v, re.I):
        v = re.sub(r"(?is)<(script|style).*?</\1>", "", v)
        v = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", v)
        v = html.unescape(re.sub(r"<[^>]+>", "", v))
        v = re.sub(r"[ \t\xa0]+", " ", v)
        v = re.sub(r"\s*\n\s*", "\n", v)
    return v.strip()


def values(t, v):
    """One cell, as a list of what it says."""
    if t.get("values") is not None and v.lower() in t["values"]:
        v = t["values"][v.lower()]
        if v in (None, ""):
            return []
        v = v if isinstance(v, str) else str(v)
    v = re.sub(r"\s*\((?:https?://)?(?:www\.)?notion\.so/[^)]*\)", "", v)
    many = t.get("d", {}).get("many") or t["field"] == "on"
    vs = [x.strip() for x in v.split(t.get("split") or ";")] if many or t.get("system") or t.get("split") else [v]
    vs = [x for x in vs if x]
    return ["%s:%s" % (t["system"], x) for x in vs] if t.get("system") else vs


# ---------------------------------------------------------------- the import

def cmd_import(a, c, m):
    Err = m.CrmError
    o = a.object if a.object in HISTORY else c.obj(a.object)
    try:
        heads, rows, sheets = read_table(a.file, a.sheet, Err)
    except MemoryError:
        raise Err("that file is too big to read at once; split it")
    if not heads or not rows:
        raise Err("no table in that file%s" % ("; it has these sheets: " + ", ".join(sheets) if len(sheets) > 1 else ""))
    if not a.map:
        g = draft(m, c, o, heads, rows)
        system, kind = origin(heads)
        said = "" if not system else " It looks like %s export%s." % ({"hubspot": "a HubSpot", "zoho": "a Zoho CRM", "salesforce": "a Salesforce", "pipedrive": "a Pipedrive"}[system],
                                                                   "" if not kind else " of " + {"company": "companies", "person": "people", "activity": "activities"}.get(kind, kind + "s"))
        glance(m, heads, rows, sheets, g, "%d rows.%s Nothing imported: this is a look at the file. Write a map and run again with --map." % (len(rows), said))
        past = kind in ("activity", "note")
        if kind and (past != (o in HISTORY) or not past and same(o) in SAME and same(o) != same(kind)):
            print("\nThese are not %s records, by the look of it. Check that this is the right file for '%s'." % (o, o))
        if o in HISTORY and any(isinstance(x, list) for x in g.values()):
            print("\nThis file holds what happened and what is still to do. Import it twice: as activities for the first, as tasks for the second. @skip keeps them apart.")
        print("\ndraft map:\n" + json.dumps(g, ensure_ascii=False, indent=1))
        return
    with open(a.map, encoding="utf-8-sig") as f:
        mp = check_map(m, c, o, json.load(f), heads)
    size = sum(len(t["events"]) for t in c.txs.values()) + len(rows)
    if size > m.FULL and not a.force and not a.dry_run and not os.path.isfile(os.path.join(c.root, ".db.json")):
        raise m.Blocked("that would make {:,} entries, too many to work well from files. Set up a database first (the grow skill; Supabase is the easy one), bring in less, or add --force.".format(size))
    n, bad, src, unread, noname = Counter(), [], "import:" + os.path.basename(a.file), Counter(), 0
    t_f = c.objects[o]["title"] if o not in HISTORY else None
    mail = next((f for f, d in c.objects[o]["fields"].items() if d["type"] == "email"), None) if t_f else None
    c.bulk = True
    came, folds, again, apart, part = {}, [], [], [], []  # the line that made or first met each record; rows that went into one, or only share its name; links left out
    newest, touched, says_last = {}, {}, "Last in touch, says the old system."
    for x in c.acts.values() if any(t["field"] == "@last" for _, t in mp) else []:
        if x["text"] == says_last and not x["deleted"]:
            for i in x["on"]:
                newest[i] = max(newest.get(i, ""), x["at"])
    seen = {x["src"] for x in list(c.tasks.values()) + list(c.acts.values()) if not x["deleted"]} if o in HISTORY else set()
    noted = {(i, x["text"]) for x in c.acts.values() if not x["deleted"] for i in x["on"]} if a.keep_going or any(t["field"] in ("@note", "@last") for _, t in mp) else set()
    if o == "activities":
        for x in c.acts.values():
            if not x["deleted"] and x["src"] == src:
                seen |= {(x["text"], x["kind"], i, w) for i in x["on"] for w in (x["at"][:16], None)}
    for line, r in rows:
        vals, at, ext, lost, says, last = {}, None, [], [], [], []
        if any(t["field"] == "@skip" and r[h] and (t["values"].get(r[h].lower()) if t.get("values") is not None else True) for h, t in mp):
            n["skipped"] += 1
            continue
        for h, t in mp:
            f = t["field"]
            if f == "@skip" or t.get("d", {}).get("type") == "money" and "join" in t and f not in vals:  # a currency with no amount
                continue
            vs = values(t, r[h]) if r[h] else []
            if not vs:
                continue
            if f == "@at":
                at = at or vs[0]
            elif f == "@note":
                says.append((h, plain(r[h])))
            elif f == "@last":
                last.append(vs[0])
            elif f.startswith("@id:"):
                ext += [f[4:] + ":" + x for x in vs]
            elif f == "on" and o in HISTORY:
                vals.setdefault("on", []).extend((x, t.get("object")) for x in vs)
            elif t.get("d", {}).get("many"):
                vals.setdefault(f, []).extend(vs)
            elif f in vals:
                if "join" in t:
                    vals[f] += t["join"] + vs[0]
            else:
                vals[f] = vs[0]
        try:
            if o in HISTORY:
                n[_history(c, m, o, vals, ext, src, seen, line, part)] += 1
                continue
            if a.keep_going:  # what can't be read goes into a note, so the record still comes in and nothing is lost
                for f, d in c.objects[o]["fields"].items():
                    if f in vals and d["type"] not in ("link", "formula") and f != t_f:
                        ok = []
                        for x in m.as_list(vals[f]):
                            try:
                                c.coerce_one(d, x)
                                ok.append(x)
                            except ValueError:
                                lost.append("%s: %s" % (f, x))
                                unread[f] += 1
                        vals[f] = ok if d.get("many") else (ok or [None])[0]
                    elif f in vals and d["type"] == "link" and not a.create_links:
                        ok = [x for x in m.as_list(vals[f]) if len(c.lookup(x, d["to"])) == 1]
                        gone = [x for x in m.as_list(vals[f]) if x not in ok]
                        lost += ["%s: %s" % (f, x) for x in gone]
                        unread.update([f] * len(gone))
                        vals[f] = ok if d.get("many") else (ok or [None])[0]
            if not vals.get(t_f) and vals.get(mail):
                vals[t_f] = m.as_list(vals[mail])[0]
                noname += 1
            began, dates = at, last
            at, last = None, None
            for k, v in [("last in touch", x) for x in dates] + [("began", began)]:
                try:
                    v = v and c.when(v)
                except Err:
                    if not a.keep_going:
                        raise
                    lost.append("%s: %s" % (k, v))
                    unread[k] += 1
                    v = None
                if k == "began":
                    at = v
                else:
                    last = max(last or "", v or "") or None
            i, what = c.run([{"do": "add", "object": o, "set": vals, "source": src, "at": at, "on_match": a.on_match,
                              "force": a.force, "create_links": a.create_links, "_past": True, "ext": ext}], quiet=True)[0]
            n[what] += 1
            if what == "added":
                c.fresh.add(i)
                if c.split:
                    j, by, was, now = c.split
                    apart.append((line, i, came.get(j), by, vals[t_f], [(f, c.show(c.objects[o]["fields"][f], now[f]), c.show(c.objects[o]["fields"][f], was[f]), "kept apart") for f in by]))
            else:
                by, name, diff = weigh(c, m, o, a.on_match, set(vals), ext)
                day = lambda t: str(c.local_day(t))
                if last and i in newest and day(last) != day(newest[i]) and (i in came or last > newest[i]):
                    diff.append(("last in touch",) + ((day(last), day(newest[i]), "replaced") if last > newest[i] else (day(newest[i]), day(last), "left out")))
                elif last and i not in newest:
                    diff.append(("last in touch", "", day(last), "filled in"))
                if at and i in came and day(at) != day(c.recs[i]["created"]):
                    diff.append(("began", day(c.recs[i]["created"]), day(at), "left out"))
                (folds if i in came else again).append((line, i, came.get(i), by, name, diff))
            came.setdefault(i, line)
            if last and last > newest.get(i, ""):
                newest[i] = touched[i] = last  # the newest of the rows that became this record
            kinds = c.schema.get("activity_kinds") or ["note"]
            for h, x in says:
                x = x if len(says) == 1 else "%s: %s" % (h, x)
                if (i, x) not in noted:
                    noted.add((i, x))
                    n["notes"] += 1
                    c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": at, "_past": True, "force": True, "text": x}], quiet=True)
            text = "Could not be read when this was imported. " + "; ".join(lost)
            if lost and (i, text) not in noted:
                noted.add((i, text))
                c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": at, "_past": True, "force": True,
                        "text": text}], quiet=True)
        except Err as x:
            bad.append((line, str(x)))
    for i, at in touched.items():
        kinds = c.schema.get("activity_kinds") or ["note"]
        c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": at, "_past": True, "force": True, "text": says_last}], quiet=True)
    made = [x for x in c.notes if x.startswith("created ")]
    miss = [x for x in c.notes if " is missing " in x]
    print("%d rows: %d added, %d updated, %d already there, %d not imported" % (len(rows), n["added"], n["updated"], n["exists"], len(bad)))
    if folds or apart or any(x[-1] for x in again):
        tell(a, c, m, o, folds, again, apart)
    if part:
        print("%d %s are linked to only some of the records they were about; the rest aren't here, first is line %d: %s" % (len(part), o, part[0][0], part[0][1]))
    if n["skipped"]:
        print("%d left out by @skip" % n["skipped"])
    if n["notes"]:
        print("%d notes kept with them" % n["notes"])
    if made:
        print("%d linked records created, e.g. %s" % (len(made), made[0][8:]))
    if noname:
        print("%d had no name, so their email address stands in for it" % noname)
    if unread:
        print("could not be read, and kept as a note on the record: " + ", ".join("%s (%d)" % x for x in unread.most_common()))
    if miss:
        print("%d records lack a required field (see check)" % len(miss))
    why = {}
    for k, x in bad:
        why.setdefault(re.sub(r"'[^']*'|\b[a-z_]+_[2-9a-z]{9}\b", "*", x.split("\n")[0]), []).append((k, x))
    for ps in sorted(why.values(), key=len, reverse=True)[:12]:
        print("  %d row(s), first is line %d: %s" % (len(ps), ps[0][0], ps[0][1].replace("\n", " ")[:300]))
    if any("yet. " in x for _, x in bad):
        print("links need something to point at: bring those records in first, or map the odd spellings with \"values\"")
    elif bad and o not in HISTORY and not a.keep_going:
        print("--keep-going brings those in too, with what can't be read kept as a note on the record")
    if a.dry_run:
        return print("dry run: nothing imported")
    tx = c.commit()
    print("saved %s (one undo reverses the whole import)" % tx if tx else "nothing to save")


def weigh(c, m, o, mode, given, ext):
    """A row that met a record already here: what they matched on, the row's own name, and each detail where the two were not the same."""
    _, by, old, new, ids = c.met
    fs, out = c.objects[o]["fields"], []
    flat = lambda d, v: m.phone_key(v) if d["type"] == "phone" else re.sub(r"\s+", " ", v).strip().casefold() if isinstance(v, str) else v
    show = lambda d, v: "; ".join(x[2] if isinstance(x, tuple) else c.show(d, x) for x in m.as_list(v))
    given = {c.field(o, f)[0] for f in given}
    for f, v in new.items():
        if f not in given or v in (None, "", []):
            continue
        d, had = fs[f], old.get(f)
        was, now = {flat(d, x) for x in m.as_list(had)}, {flat(d, x) for x in m.as_list(v)}
        if had in (None, "", []):
            out.append((f, "", show(d, v), "left out" if mode == "skip" else "filled in"))
        elif mode == "update" and was - now:
            out.append((f, show(d, v), show(d, had), "replaced"))
        elif mode != "update" and now - was:
            out.append((f, show(d, had), show(d, [x for x in m.as_list(v) if flat(d, x) not in was]), "left out"))
    for x in ext:
        if x not in ids:
            out.append((x.split(":")[0] + " id", "", x.split(":", 1)[1], "left out" if mode == "skip" else "added"))
    return by, show(fs[c.objects[o]["title"]], new.get(c.objects[o]["title"])), out


def tell(a, c, m, o, folds, again, apart):
    """Say which rows went into another record and what differed. All of it goes into a file; the worst of it is shown here."""
    new = ("filled in", "added")
    lost = lambda x: [d for d in x[-1] if d[3] not in new and d[0] != "began"]  # two entries for one company never began on the same day
    if apart:
        print("%d rows share a name with an earlier row but not its %s, so each has its own record. If they are the same, merge them:" % (len(apart), " or ".join(dict.fromkeys(f for x in apart for f in x[3]))))
        for line, i, at, by, name, diff in apart[:20]:
            print("  line %d '%s' [%s], line %s: %s" % (line, name[:60], i, at, "; ".join("%s '%s', not '%s'" % (f, mine[:60], other[:60]) for f, mine, other, _ in diff)))
        if len(apart) > 20:
            print("  and %d more" % (len(apart) - 20))
    if folds:
        print("%d rows went into a record that an earlier row of this file had already made or matched; %d of them said something different" % (len(folds), sum(1 for x in folds if lost(x))))
    old = [x for x in again if lost(x)]
    if old:
        print("%d rows matched a record that was already in the CRM and said something different" % len(old))
    rows = sorted(folds + apart + [x for x in again if x[-1]], key=lambda x: x[0])
    first = sorted(folds, key=lambda x: not lost(x)) + old
    for line, i, at, by, name, diff in first[:20]:
        print("  line %d '%s' -> '%s'%s, same %s%s" % (line, name[:60], c.title(i)[:60], " (line %d)" % at if at else "", " and ".join(by), "" if diff else ": nothing different"))
        for f, kept, other, what in diff:
            print("      %s: %s" % (f, "'%s' %s" % (other[:80], what) if what in new else "'%s' left out" % other[:80] + (", kept '%s'" % kept[:80] if kept else "") if what == "left out" else "now '%s', was '%s'" % (kept[:80], other[:80])))
    out = os.path.join(c.root, "out", "import-%s-matched.csv" % re.sub(r"[^\w.-]+", "-", os.path.splitext(os.path.basename(a.file))[0]))
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["line", "row", "went into", "record id", "first seen on line", "matched on", "field", "what happened", "in the record", "the other value"])
            for line, i, at, by, name, diff in rows:
                for d in diff or [("", "", "", "nothing different")]:
                    w.writerow([m.csv_safe(str(x)) for x in (line, name, c.title(i), i, at or "", ", ".join(by), d[0], d[3], d[2] if d[3] in new else d[1], "" if d[3] in new else d[2])])
    except OSError as x:  # open in Excel, or a full disk: the import itself is not held up by its list
        return print("  the full list could not be written to %s (%s)%s" % (out, x.strerror or x, "; %d more are not shown here" % (len(first) - 20) if len(first) > 20 else ""))
    print("%severy one of them, with both values: %s" % ("  and %d more. " % (len(first) - 20) if len(first) > 20 else "", out))


def _history(c, m, o, vals, ext, src, seen, line, part):
    """A past call, email or note, or a task."""
    on, lost = [], []
    for x, ob in vals.get("on", []):
        h = c.lookup(x, ob)
        (on if len(h) == 1 else lost).append(h[0] if len(h) == 1 else x)
    on = list(dict.fromkeys(on))
    if vals.get("on") and not on:
        raise m.CrmError("none of the records it is about are here, e.g. '%s'" % lost[0])
    if lost:
        part.append((line, lost[0]))
    src = ext[0] if ext else src
    if o == "tasks":
        if ext and src in seen:
            return "exists"
        seen.add(src)
        done = key(vals.get("done") or "")
        i, _ = c.run([{"do": "task", "title": plain(vals.get("title") or ""), "due": vals.get("due"), "on": on, "owner": vals.get("owner"), "source": src, "_past": True}], quiet=True)[0]
        if done not in OPEN:
            c.run([{"do": "done", "ref": i, "source": src, "_past": True}], quiet=True)
        return "added"
    if not on:
        raise m.CrmError("no record given for it")
    kinds = c.schema.get("activity_kinds") or ["note", "call", "email", "meeting", "message"]
    k = str(vals.get("kind") or "note").lower()
    k = k if k in kinds else next((x for x in kinds if x in k), None) or ("note" if "note" in kinds else kinds[0])
    text = plain(vals.get("text") or "")
    # without an id of its own, the same words about the same record at the same time are the same note
    at = c.when(vals["at"]) if vals.get("at") else None
    me = src if ext else (text, k, on[0], at and at[:16])
    if me in seen:
        return "exists"
    seen.add(me)
    c.run([{"do": "log", "kind": k, "text": text, "on": on, "at": vals.get("at"), "source": src, "_past": True, "force": True}], quiet=True)
    return "added"
