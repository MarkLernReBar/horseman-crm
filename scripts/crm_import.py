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
         "domain": "domain|company domain name|website|website url|url", "name": "name|full name|company name|company|account name|deal name|opportunity name|organization name",
         "title": "title|job title|role|position", "amount": "amount|value|deal value|deal amount", "stage": "stage|deal stage|status",
         "close_date": "close date|expected close|expected close date|closed date", "company": "company|company name|associated company|account|account name|organization",
         "owner": "owner|contact owner|deal owner|company owner|assigned to|activity assigned to", "text": "text|note|notes|note body|body|description|comments|activity notes|call notes|meeting notes",
         "at": "date|activity date|created|create date|date created|timestamp|time", "on": "company|contact|name|record|associated contact|associated company", "kind": "kind|type|activity type",
         "due": "due|due date", "done": "done|completed|complete|status"}
BEGAN = ("date", "date added", "added", "added on", "create date", "created", "created at", "created date", "date created", "created time", "add time", "deal created")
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

def draft(m, c, o, heads, rows):
    """A first map. "?" marks what a person or Claude must decide."""
    fs = c.objects[o]["fields"] if o not in HISTORY else {k: {"type": "text"} for k in HISTORY[o]}
    out, used, by = {}, set(), {key(h): h for h in reversed(heads)}
    t = c.objects[o]["title"] if o not in HISTORY else None
    if t and "first name" in by and "last name" in by:
        out[by["first name"]], out[by["last name"]] = t, {"field": t, "join": " "}
        used.add(t)
    for names in (lambda f, d: [key(f)], lambda f, d: [key(x) for x in GUESS.get(f, "").split("|") if x]):
        for f, d in fs.items():
            h = next((by[n] for n in names(f, d) if n in by and by[n] not in out), None)
            if f == "on" and not t and not h:  # who it was with: a column of email addresses, or one that says so
                h = next((x for x in heads if x not in out and (key(x) in ("who", "with", "person", "people", "contacts", "customer", "client", "attendees") or
                          sum("@" in r[x] for _, r in rows) * 2 > len(rows))), None)
            if f in used or d["type"] == "formula" or not h:
                continue
            used.add(f)
            out[h] = f
            if d["type"] in ("choice", "stage"):
                ops, vs = [m.opt_name(x) for x in d["options"]], sorted({r[h] for _, r in rows if r.get(h)})
                ends = {x["kind"]: x["name"] for x in reversed(d["options"]) if isinstance(x, dict) and x.get("kind") in ("won", "lost")}
                if len(vs) <= 40 and any(v.lower() not in [x.lower() for x in ops] for v in vs):
                    out[h] = {"field": f, "values": {v: next((x for x in ops if key(x) == key(v)), None)
                                                    or next((ends[k] for k in ends if k in key(v)), "?") for v in vs}}
    if t:
        money = [f for f, d in fs.items() if d["type"] == "money"]
        for h in heads:
            k = key(h)
            if h not in out and t not in used and k in (o, o + " name", o.replace("_", " "), o.replace("_", " ") + " name"):
                out[h] = t  # a "Customer" column, when importing customers, is their name
                used.add(t)
            elif h not in out and len(money) == 1 and money[0] not in used and (re.search(r"[$\u20ac\u00a3]", h) or set(k.split()) & {"price", "quote", "amount", "value", "cost", "total", "budget", "fee"}):
                out[h] = money[0]
                used.add(money[0])
            elif h not in out and k in ("last activity date", "last activity", "last contacted", "last contact", "last contact date"):
                out[h] = "@last"
            elif h not in out and k in ("notes", "note", "comments", "comment", "remarks", "details") and any(r.get(h) for _, r in rows):
                out[h] = "@note"
    for h in heads:  # "Associated Contact IDs", "AccountId": the linked record's id in the old system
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
        k = key(h)
        if not t and k in OWN_ID and h not in out:
            out[h] = "@id:hubspot" if k.startswith("record") else "@id:old"
        if h not in out and t:
            if k in BEGAN and "@at" not in out.values():
                out[h] = "@at"
            elif k in OWN_ID and not any(str(x).startswith("@id:") for x in out.values()):
                out[h] = "@id:hubspot" if k.startswith("record") else "@id:old"
    return out


def glance(m, heads, rows, sheets, guess, first):
    print(first)
    if len(sheets) > 1:
        print("sheets: %s. Choose one with --sheet" % ", ".join(sheets))
    T = []
    for h in heads:
        vs = [r[h] for _, r in rows if r[h]]
        dv = list(dict.fromkeys(vs))
        to = guess.get(h, "")
        T.append([h, "%d%%" % round(100 * len(vs) / max(1, len(rows))), len(dv), " | ".join(x[:60] for x in (dv[:8] if len(dv) <= 12 else dv[:3])).replace("\n", " "), to["field"] if isinstance(to, dict) else to])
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
            if o in HISTORY and not f.startswith("@id:") or f not in ("@at", "@note", "@last") and not re.match(r"^@id:[a-z][a-z0-9_-]*$", f):
                errs.append("'%s': '%s' isn't one of the special targets. They are @at (when it began), @note (kept as a note on the record), @last (when they were last in touch) and @id:hubspot (its id there)" % (h, f))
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
        glance(m, heads, rows, sheets, g, "%d rows. Nothing imported: this is a look at the file. Write a map and run again with --map." % len(rows))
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
    seen = {x["src"] for x in list(c.tasks.values()) + list(c.acts.values()) if not x["deleted"]} if o in HISTORY else set()
    noted = {(i, x["text"]) for x in c.acts.values() if not x["deleted"] for i in x["on"]} if any(t["field"] in ("@note", "@last") for _, t in mp) else set()
    if o == "activities":
        for x in c.acts.values():
            if not x["deleted"] and x["src"] == src:
                seen |= {(x["text"], x["kind"], i, w) for i in x["on"] for w in (x["at"][:16], None)}
    for line, r in rows:
        vals, at, ext, lost, says, last = {}, None, [], [], [], None
        for h, t in mp:
            f = t["field"]
            vs = values(t, r[h]) if r[h] else []
            if not vs:
                continue
            if f == "@at":
                at = at or vs[0]
            elif f == "@note":
                says.append((h, plain(r[h])))
            elif f == "@last":
                last = vs[0]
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
                n[_history(c, m, o, vals, ext, src, seen)] += 1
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
            i, what = c.run([{"do": "add", "object": o, "set": vals, "source": src, "at": at, "on_match": a.on_match,
                              "force": a.force, "create_links": a.create_links, "_past": True, "ext": ext}], quiet=True)[0]
            n[what] += 1
            kinds = c.schema.get("activity_kinds") or ["note"]
            if last and (i, "Last in touch, says the old system.") not in noted:
                noted.add((i, "Last in touch, says the old system."))
                c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": last, "_past": True, "force": True, "text": "Last in touch, says the old system."}], quiet=True)
            for h, x in says:
                x = x if len(says) == 1 else "%s: %s" % (h, x)
                if (i, x) not in noted:
                    noted.add((i, x))
                    n["notes"] += 1
                    c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": at, "_past": True, "force": True, "text": x}], quiet=True)
            if lost and what == "added":
                c.run([{"do": "log", "kind": "note" if "note" in kinds else kinds[0], "on": [i], "source": src, "at": at, "_past": True, "force": True,
                        "text": "Could not be read when this was imported. " + "; ".join(lost)}], quiet=True)
        except Err as x:
            bad.append((line, str(x)))
    made = [x for x in c.notes if x.startswith("created ")]
    miss = [x for x in c.notes if " is missing " in x]
    print("%d rows: %d added, %d updated, %d already there, %d not imported" % (len(rows), n["added"], n["updated"], n["exists"], len(bad)))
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
        return print("dry run: nothing written")
    tx = c.commit()
    print("saved %s (one undo reverses the whole import)" % tx if tx else "nothing to save")


def _history(c, m, o, vals, ext, src, seen):
    """A past call, email or note, or a task."""
    on, lost = [], []
    for x, ob in vals.get("on", []):
        h = c.lookup(x, ob)
        (on if len(h) == 1 else lost).append(h[0] if len(h) == 1 else x)
    on = list(dict.fromkeys(on))
    if vals.get("on") and not on:
        raise m.CrmError("none of the records it is about are here, e.g. '%s'" % lost[0])
    src = ext[0] if ext else src
    if o == "tasks":
        if ext and src in seen:
            return "exists"
        seen.add(src)
        done = str(vals.get("done") or "").lower()
        i, _ = c.run([{"do": "task", "title": plain(vals.get("title") or ""), "due": vals.get("due"), "on": on, "owner": vals.get("owner"), "source": src, "_past": True}], quiet=True)[0]
        if done and done not in ("no", "false", "0", "open", "not started", "waiting", "in progress", "deferred"):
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
