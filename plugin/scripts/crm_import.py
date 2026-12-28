"""Bring in a spreadsheet: CSV, TSV, Excel (.xlsx) or a JSON list. Used by "crm.py import"."""
import codecs, contextlib, csv, html, io, json, os, re, zipfile, zlib
from collections import Counter
from datetime import datetime, timedelta
from xml.etree import ElementTree

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
BIG = 600 * 1024 * 1024
KEYS = {"field", "values", "join", "system", "object", "split", "cents"}
HISTORY = {"activities": ("on", "text", "at", "kind", "by"), "tasks": ("title", "on", "due", "done", "done_at", "at", "owner")}
GUESS = {"email": "email|e-mail|email address|work email|e-mail 1 - value", "phone": "phone|phone number|mobile|mobile phone number|mobile phone|cell|phone 1 - value",
         "domain": "domain|company domain name|website|website url|url", "name": "name|full name|deal name|opportunity name|company name|company|account name|organization name",
         "title": "title|job title|role|position|subject", "role": "job title|title|position", "size": "number of employees|employees|employee count|company size",
         "amount": "amount|value|deal value|deal amount", "stage": "stage|deal stage|stage name|status",
         "no_marketing": "unsubscribed from all email|has opted out of email|email opt out", "source": "lead source|original source", "employees": "number of employees|employee count|company size", "state": "state region|billing state|state province|province", "city": "billing city|town", "country": "country region|billing country",
         "close_date": "close date|expected close|expected close date|closed date|closing date", "lost_reason": "lost reason|loss reason|reason for loss|closed lost reason", "company": "company|company name|associated company|account|account name|organization",
         "owner": "owner|contact owner|deal owner|company owner|account owner|assigned to|activity assigned to", "text": "text|note|notes|note body|note content|content|body|description|comments|activity notes|call notes|meeting notes",
         "at": "activity date time|start date time|date|activity date|created|create date|date created|timestamp|time|add time|created time", "on": "company|contact|name|record|associated contact|associated company", "kind": "kind|type|activity type|task subtype",
         "by": "by|author|activity assigned to|logged by|written by|created by|assigned to", "tasks.title": "title|task title|task name|task|subject", "tasks.at": "created|created at|create date|created date|date created|add time|created time",
         "due": "due|due date|activity date", "done": "done|completed|complete|status|task status", "done_at": "done at|completed at|completed on|completed date|date completed|completion date|completed date time|marked as done time"}
BEGAN = ("date", "date added", "added", "added on", "create date", "created", "created at", "created date", "date created", "created time", "add time", "deal created", "person created", "organization created")
SAME = [("company", "account", "organization"), ("contact", "person"), ("deal", "opportunity")]  # what other CRMs call them
CLOSED = re.compile(r"^(done|completed?|closed|yes|true|1)$")
TOLD = re.compile(r"^(call|email|meeting) (notes|body|outcome|duration.*|direction|title|subject|start time|end time)$")  # columns that only an export of calls, emails or meetings has
OPEN = ("", "no", "false", "0", "open", "to do", "todo", "not done", "not started", "pending", "planned", "waiting", "waiting on someone else", "in progress", "deferred")
OWN_ID = ("record id", "record id contact", "record id company", "record id deal", "id")
NAMES = {  # columns whose name says too little, or too much, for the guesses above
    "attio": {"email addresses": "email", "phone numbers": "phone", "domains": "domain", "deal name": "name", "associated company": "company", "associated people": "person", "last interaction when": "last interaction",
              "primary location city": "city", "primary location region state": "state", "primary location state": "state", "primary location country": "country", "primary location postcode": "postcode", "primary location street address": "address"},
    "close": {"lead id": "company id", "lead name": "company", "status label": "status", "user name": "owner", "date won": "close date", "date lost": "lost time", "value formatted": "amount", "organization id": "", "value currency": "currency",
              "emails": "email", "phones": "phone", "primary email": "email", "primary phone": "phone"}}
LEAD = {"id": "company id", "primary contact name": "name", "primary contact title": "title", "primary contact emails": "email", "primary contact phone": "phone", "date created": "date created"}  # a Close lead, looked at as its first contact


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
            at = int(r.get("r") or 0) if (r.get("r") or "").isdigit() else 0  # blank rows are left out of the file, but not out of the numbers people see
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
            rows.append((max(at, rows[-1][0] + 1 if rows else 1), row))
        return rows, [n for n, _ in names]


codecs.register_error("crm_stray", lambda x: (x.object[x.start:x.end].decode("cp1252", "replace"), x.end))


def _known(raw):
    """Is it UTF-8 or UTF-16, whole or with a damaged byte or two? Then nothing about its letters is a guess."""
    near = raw.decode("utf-8", "replace") if raw[:2] not in (b"\xff\xfe", b"\xfe\xff") else ""
    return near.encode("utf-8") == raw or not near or near.count("\ufffd") < sum(1 for x in near if x > "\x7f" and x != "\ufffd")


ODD = re.compile("(?<=[A-Za-z])[\x81\x8d\x8f\x90\x9d](?=[a-z]|\\b)|(?<![^\\s,;\"])\x81(?=[a-z])"  # cp1252 has nothing there
                 "|(?<=[a-z])[\u017d\u0160\u0178\u0152\xd5](?=[a-z]|\\b)|(?<=[A-Z])[\u017d\u0160\u0178](?=[a-z])|\\b\u0192(?=[a-z])"  # "Ren\u017de", "M\u0178ller", "it\xd5s", "\u0192lodie"
                 "|(?<=[A-Za-z])[\u2021\u2030\u02c6\xbf\xa7](?=[a-z])|(?<=\xf3)\xbf(?=[a-z])"  # "M\u2021laga", "S\xbfrensen", "R\xf3\xbfa"
                 "|(?<=[A-Za-z\xf3])[\xb3\xb9](?=[a-z\xea\xf3])|(?<=[a-z][aeiouy])\xb3|\xf8(?=[\xe1\xed\xfd])|\xe8(?=[ei])|\xf1(?=sk)|(?<=[oe]vi)\xe6\\b")  # Polish, Czech and Croatian read as French: "Paw\xb3owski", "Gda\xf1sk"
WEST = {"mac_roman": re.compile("(?<=[a-z])[\xe0-\xf6\xf8-\xfc]"), "cp1250": re.compile("\xf1(?=[aeiou])|\xe3o\\b|\xf5es\\b|[\xaa\xba]|\xe8(?=[a-z]e)|\xea(?=me|te|t\\b)|\xe5|\xef(?=[a-z])")}  # what no file in that encoding would come out as


def letters(path, enc):
    r"""What to say about a file that doesn't tell how its letters are written, and whether it can hardly be Western Windows: (words, stop).
    One odd cell never stops a file: "N\u00b0B", "M\u00aaCarmen" and "Fa\u00f1ch" are how people write."""
    with open(path, "rb") as f:
        raw = f.read()
    if enc or raw[:4] in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0") or _known(raw):
        return None, False
    ways = {x: raw.decode(x, "replace") for x in ("mac_roman", "cp1250")}  # one byte is one letter in each, so places agree
    text = raw.decode("latin-1").translate({n: bytes([n]).decode("cp1252", "replace").replace("\ufffd", chr(n)) for n in range(128, 160)})
    words = {}
    for x in re.finditer(r"[^\s,;|\"]*[^\x00-\x7f\xa0][^\s,;|\"]*", text):
        words.setdefault(x[0], x.span())
    odd = {w: [i + x.start() for x in ODD.finditer(w)] for w, (i, _) in words.items()}
    odd = {w: at for w, at in odd.items() if at}
    fits = lambda x: sum(ways[x][n] != text[n] and (ways[x][n].islower() or ways[x][n] in "\u2019\u00c5\u00c9") and ways[x][n] != "\u03c0" for at in odd.values() for n in at)
    other = sorted(ways, key=fits, reverse=True)
    west = [w for w in words if w not in odd and WEST[other[0]].search(w)]
    stop = len(odd) > 1 and len(odd) * 8 >= len(words) and len(odd) > len(west) and fits(other[0]) * 5 >= 4 * sum(map(len, odd.values()))
    if not words:
        return None, False
    plain = lambda s: not re.sub(r"[\x00-\x7f\xc0-\xd4\xd6\xd8-\xf4\xf6-\xff]", "", s)
    spots = [words[w] for w in sorted(words, key=lambda w: (w not in odd, plain(w)))[:4]]  # the unusual ones first: they show most
    show = lambda t: ", ".join("'%s'" % t[i:j][:40] for i, j in spots)
    return "This file isn't UTF-8 and doesn't say what it is. Read as Western Windows (cp1252) it says %s%s. --encoding %s reads %s, and --encoding %s reads %s (mac_roman is an older Mac, cp1250 is Central European). " % (
        show(text), ", which looks wrong" if stop else "", other[0], show(ways[other[0]]), other[1], show(ways[other[1]])) + (
        "Ask which is right and add it, or save the file as UTF-8; --encoding cp1252 keeps it as it is" if stop else "If the first is right, there is nothing to do; if not, add the one that is"), stop


def _text(raw, enc=None):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace").lstrip("\ufeff")
    near = raw.decode("utf-8", "replace")
    if near.count("\ufffd") < sum(1 for x in near if x > "\x7f" and x != "\ufffd"):  # UTF-8 with a damaged byte or two: only those are read another way
        return raw.decode("utf-8", "crm_stray").lstrip("\ufeff")
    for e in ("utf-8-sig", enc or "cp1252"):
        try:
            return raw.decode(e)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def swallowed(heads, rows):
    """(line, column) of a cell that holds whole rows of the table: a quote mark that was opened and never closed."""
    for n, r in rows if len(heads) > 2 else ():
        for h, v in r.items():
            if "\n" in v and any(x.count(d) == len(heads) - 1 for x in v.split("\n")[1:] for d in ",;\t|"):
                return n, h


def thousands(mp, rows, path):
    """An amount like "12.500" where nothing in its column says whether the point parts thousands or cents: (line, column, cell, how many).
    Where the others in the column write 1.250,00 the point parts thousands, and is taken out; what was read so is said."""
    for h, t in mp if not path.lower().endswith(".xlsx") else ():
        if t.get("d", {}).get("type") == "money":
            odd = [(n, r) for n, r in rows if re.match(r"^\D*[1-9]\d{0,2}\.\d{3}\D*$", r.get(h) or "")]
            says = lambda x: any(re.search(x + r"\D*$", r.get(h) or "") for _, r in rows)
            point, comma = says(r"\d\.(\d{1,2}|\d{4,})") or says(r"\d,\d{3}(\.\d+)?"), says(r"\d,\d{1,2}") or says(r"\d\.\d{3}\.\d{3}")
            if odd and comma and not point:
                print("'%s': the point parts thousands there, as in the other amounts: '%s' is read as %s (%d like it)" % (h, odd[0][1][h], odd[0][1][h].replace(".", ""), len(odd)))
                for _, r in odd:
                    r[h] = r[h].replace(".", "")
            elif odd and comma or odd and not point:
                return odd[0][0], h, odd[0][1][h], len(odd)


def read_table(path, sheet, Err, enc=None):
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
        try:
            text = _text(raw, enc).replace("\x00", "")
        except LookupError:
            raise Err("there is no encoding called '%s'. Common ones: cp1252, mac_roman, cp1250, cp1251" % enc)
        if enc and not _known(raw):
            try:
                raw.decode(enc)
            except UnicodeError:
                raise Err("that file can't be %s: some of its letters don't exist there. Try another, or save it as UTF-8" % enc)
        if text.lstrip()[:1] in "[{" and text.strip():
            try:
                x = json.loads(text)
                if isinstance(x, dict):
                    x = max((v for v in x.values() if isinstance(v, list)), key=len, default=[x])
                flat = lambda v: ";".join(map(flat, v)) if isinstance(v, list) else json.dumps(v) if isinstance(v, dict) else "" if v is None else ("yes" if v else "no") if isinstance(v, bool) else str(v)
                x, own = [r for r in x if isinstance(r, dict)], {}
                for r in x:
                    for k, v in r.items():
                        for q in v if isinstance(v, dict) else [k]:
                            own.setdefault(q, set()).add(k if isinstance(v, dict) else None)
                # what sits one level down keeps its short name, unless two places use it: a deal's name and its owner's
                x = [{**{k: v for k, v in r.items() if not isinstance(v, dict)}, **{q if len(own[q]) == 1 else "%s %s" % (k, q): w for k, v in r.items() if isinstance(v, dict) for q, w in v.items()}} for r in x]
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
    grid = [(n, [str(c) for c in r]) for n, r in (grid if raw[:4] == b"PK\x03\x04" else enumerate(grid, 1)) if any(str(c).strip() for c in r)]
    if not grid:
        return [], [], sheets
    # some exports open with a title or a few lines of notes; the header is the first row as wide as the table
    full = [sum(1 for c in r if c.strip()) for _, r in grid[:60]]
    wide = Counter(len(r) for _, r in grid[:60]).most_common(1)[0][0]
    start = next((k for k in range(min(20, len(full))) if full[k] >= max(1, min(wide, max(full)) * 0.6)), 0)
    heads, seen = [], Counter()
    wide = max(len(r) for _, r in grid[start:])
    held = {i for _, r in grid[start + 1:] for i, v in enumerate(r) if v.strip()}
    for i, h in enumerate(grid[start][1] + [""] * (wide - len(grid[start][1]))):
        h = re.sub(r"\s+", " ", h).strip() or ("column %d" % (i + 1) if i in held else "")  # no name, but something in it
        seen[h] += 1
        heads.append("%s (%d)" % (h, seen[h]) if h and seen[h] > 1 else h)
    bare = lambda v: v[1:] if v[:1] == "'" and v[1:2] and v[1] in "=+-@" else v  # the quote that keeps a cell from running as a formula
    rows = [(n, {h: bare(r[i].strip()) if i < len(r) else "" for i, h in enumerate(heads) if h}) for n, r in grid[start + 1:]]
    return [h for h in heads if h], rows, sheets


# ---------------------------------------------------------------- the map

def origin(heads, rows=()):
    """Which CRM wrote this file, and what it calls the records in it. Told from the way it names its columns."""
    pre = Counter(x[1] for x in (re.match(r"(Deal|Person|Organization|Activity|Note|Lead|Product) - ", h) for h in heads) if x)
    if sum(pre.values()) * 2 > len(heads):
        return "pipedrive", pre.most_common(1)[0][0].lower()
    if heads[:1] == ["id"] and "created_at" in heads + ["created_at"] * ("about" in heads) and rows and all(re.match(r"[a-z][a-z0-9_]*_[2-9a-hjkmnp-tv-z]{9}$", r["id"]) for _, r in rows):
        return "horseman", None  # what "crm.py export" writes
    is_id = lambda h, like: any(r[h] for _, r in rows) and all(re.fullmatch(like, r[h]) for _, r in rows if r[h])
    own = next((h for h in heads if key(h) in OWN_ID), None)
    kind = lambda *marks: next((k for k, need in marks if any(n in heads for n in need)), None)
    if own and is_id(own, r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}") and key(own) == "record id":
        return "attio", kind(("deal", ["Deal name", "Deal stage", "Deal value"]), ("contact", ["Email addresses", "Job title"]), ("company", ["Domains"]))
    if own and is_id(own, r"rec[A-Za-z0-9]{14}"):  # Airtable gives its ids only through a RECORD_ID() column
        return "airtable", None
    if any(key(h) in ("id", "lead id") and is_id(h, r"(lead|oppo|cont)_\w{20,}") for h in heads):
        first = next((r[own][:4] for _, r in rows if r[own]), "") if own else ""
        return "close", {"lead": "company", "oppo": "deal", "cont": "contact"}.get(first)
    if "Record Id" in heads:
        return "zoho", kind(("deal", ["Deal Name"]), ("contact", ["Last Name", "Contact Owner"]), ("company", ["Account Owner"]))
    if "Id" in heads and any(h in heads for h in ("IsDeleted", "OwnerId", "AccountId", "WhoId", "StageName", "CreatedById")):
        return "salesforce", "contact role" if "ContactId" in heads and "OpportunityId" in heads else kind(("deal", ["StageName"]), ("activity", ["WhoId", "WhatId"]), ("contact", ["LastName"]), ("company", ["NumberOfEmployees", "Industry"]))
    if any(re.match(r"Record ID\b", h) for h in heads):
        return "hubspot", None
    return None, None


def label(h, system, kind):
    """What a column is called once the old CRM's way of writing it is taken off."""
    m = re.match(r"(\w+) - (.+)", h) if system == "pipedrive" else None
    if m:
        h = m[2] if m[1].lower() == kind else m[1] + " " + m[2]
    k = key(re.sub(r"([a-z])([A-Z])", r"\1 \2", h) if system == "salesforce" else h[7:] if system == "close" and h[:7] == "custom." else h)
    return NAMES.get(system, {}).get(k, k)


def same(ob):
    return next((x for x in SAME if ob in x), (ob,))

def draft(m, c, o, heads, rows):
    """A first map. "?" marks what a person or Claude must decide."""
    fs = c.objects[o]["fields"] if o not in HISTORY else {k: {"type": "person" if k == "owner" else "text"} for k in HISTORY[o]}
    system, kind = origin(heads, rows)
    moved = system in ("pipedrive", "zoho", "salesforce", "attio", "close")
    lab = {h: label(h, system, kind) for h in heads}
    if system == "close" and kind == "company" and o in SAME[1]:
        lab = {h: LEAD.get(key(h), "") for h in heads}
    out, used, by = {}, set(), {lab[h]: h for h in reversed(heads)}
    t = c.objects[o]["title"] if o not in HISTORY else None
    if kind == "contact role":  # who is on each deal: one row per person, and the deal is here already
        f = next((f for f, d in fs.items() if d["type"] == "link" and set(same("contact")) & set(m.as_list(d["to"]))), None)
        return {**({"IsDeleted": {"field": "@skip", "values": {"1": "yes", "true": "yes"}}} if "IsDeleted" in heads else {}), "OpportunityId": "@id:salesforce", **({"ContactId": {"field": f, "system": system}} if f else {})}
    if moved or system:
        old_ids(c, o, fs, t, system, lab, out, used, rows)
    if system == "close" and "amount" in by and any(r[by["value"]] for _, r in rows if "value" in by):  # a bare number, where the other says "$50 monthly"
        shown = by.pop("amount")
    else:
        shown = None
    part, pipe = pipeline(c, o, by, rows)
    if part:
        out[pipe] = {"field": "@skip", "values": part}
    live = [r for _, r in rows if not part or part[r[pipe]] != "yes"] if pipe else [r for _, r in rows]
    conv, cur = by.get("amount in company currency"), by.get("currency")
    base = c.schema.get("currency", "USD").upper()
    if conv and cur and any(r[cur].upper() not in ("", base) for r in live):  # several currencies: the amount the old CRM already converted
        by["amount"] = conv
    else:
        conv = None
    linked = any(d["type"] == "link" and set(same(x)) & set(SAME[0]) for d in fs.values() for x in m.as_list(d.get("to")))
    person = o in same("contact") and not {"name", "full name", o, o + " name"} & set(by) or not any(k.endswith("name") or k == o or k in SAME[0] for k in by)
    word = lambda h: not any(re.search(r"[\d@]", r[h]) for _, r in rows)
    if person and "first" in by and "last" in by and word(by["first"]) and word(by["last"]):  # they may also be dates: first and last spoken to
        by = {"first name": by["first"], "last name": by["last"], **by}
    if t and "first name" in by and "last name" in by:
        out[by["first name"]], out[by["last name"]] = t, {"field": t, "join": " "}
        used.add(t)
    for names in (lambda f, d: [key(f)], lambda f, d: [x for x in GUESS.get("%s.%s" % (o, f), GUESS.get(f, "")).split("|") if x and not (f == t and linked and x.split()[0] in SAME[0])]):
        for f, d in fs.items():
            h = next((by[n] for n in names(f, d) if n in by and by[n] not in out), None)
            if f == "on" and (moved or any(f == x["field"] for y in out.values() for x in m.as_list(y) if isinstance(x, dict))):  # old_ids has these, or ways will
                continue
            if f == "on" and not t and not h:  # who it was with: a column of email addresses, or one that says so
                h = next((x for x in heads if x not in out and (lab[x] in ("who", "with", "person", "people", "contacts", "customer", "client", "attendees") or
                          sum("@" in r[x] for _, r in rows) * 2 > len(rows))), None)
            if f in used or d["type"] == "formula" or not h:
                continue
            used.add(f)
            out[h] = f
            if f == "by" and not t and c.people and any(not writer(c, r[h]) for r in live if r[h]):  # a name stays in the text; put an id instead to credit someone here
                out[h] = {"field": f, "values": {v: writer(c, v) or v for v in sorted({r[h] for r in live if r[h]})[:40]}}
            if d["type"] == "person" and c.people:
                vs = sorted({r[h] for r in live if r.get(h)})
                if len(vs) <= 40 and any(not c._person(v) for v in vs):
                    out[h] = {"field": f, "values": {v: c._person(v) or "?" for v in vs}}
            if d["type"] in ("choice", "stage"):
                ops = [m.opt_name(x) for x in d["options"]]
                sep = "," if d.get("many") and commas(d, [r[h] for r in live], lambda v: v.lower() in [x.lower() for x in ops]) else ";"
                vs = sorted({x.strip() for r in live for x in (cut(r[h], sep) if d.get("many") else [r[h]]) if x.strip()})  # "A;B" is two answers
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
            elif h not in out and not (conv and k == "amount") and len(money) == 1 and money[0] not in used and (re.search(r"[$\u20ac\u00a3]", h) or set(k.split()) & {"price", "quote", "amount", "value", "cost", "total", "budget", "fee"}):
                out[h] = money[0]
                used.add(money[0])
            elif h not in out and k in ("last activity date", "last activity", "last activity time", "last contacted", "last contact", "last contact date", "last interaction"):
                out[h] = "@last"
            elif h not in out and k in ("notes", "note", "comments", "comment", "remarks", "details") + (("description",) if moved else ()) and any(r.get(h) for _, r in rows):
                out[h] = "@note"
    if o == "activities" and "kind" not in used:  # nothing says what they are, but the columns do: a file of calls
        what = {x[1] for x in map(TOLD.match, lab.values()) if x} & set(c.schema.get("activity_kinds") or ["note", "call", "email", "meeting", "message"])
        if len(what) == 1:
            out["=" + what.pop()] = "kind"
            for w in ("outcome", "duration"):
                out.update({h: {"field": "text", "join": "\n%s: " % w.capitalize()} for h in heads if h not in out and re.match(r"\w+ %s\b" % w, lab[h])})
    if system == "hubspot" and t:
        more(fs, lab, used, out, lambda h: any(r[h] for _, r in rows))
    if moved:
        ways(m, c, o, fs, t, system, lab, by, out, used, rows)
    cur = next((h for h in heads if h not in out and lab[h] in ("currency", "currency of value", "currency iso code", "deal currency", "currency code")), None)
    if cur and t:  # beside the amount, so a deal in another currency is refused and not read as this one
        paid = next((h for h, x in out.items() if isinstance(x, str) and fs.get(x, {}).get("type") == "money"), None)
        if paid and paid != conv:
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
    for h, x in list(out.items()):  # several in one cell, parted by commas
        d = fs.get(x if isinstance(x, str) else x.get("field") if isinstance(x, dict) else None)
        if t and d and h in heads and (isinstance(x, str) or not set(x) & {"join", "split"}):
            ids = isinstance(x, dict) and "system" in x
            if system == "attio" and d["type"] == "link" and d.get("many") and any("," in r[h] for r in live) or commas(dict(d, type="id") if ids else d, [r[h] for r in live], lambda v: d["type"] == "link" and c.lookup(v, d["to"])):
                out[h] = dict(x if isinstance(x, dict) else {"field": x}, split=",")
    if system == "close" and t:
        for h, x in out.items():  # their API counts in cents, and nothing they publish says what this file does
            if lab[h] == "value" and isinstance(x, str) and fs.get(x, {}).get("type") == "money" and all(re.fullmatch(r"-?\d*", r[h]) for r in live):
                num = lambda v: float(re.sub(r"[^\d.]", "", v) or 0) if v.count(".") < 2 else 0
                pairs = [(int(r[h]), num(r[shown])) for r in live if r[h].strip("-0") and r[shown]] if shown else []
                out[h] = {"field": x, "cents": True if any(abs(abs(a) / 100 - b) < .005 for a, b in pairs) else False if any(abs(a) == b for a, b in pairs) else "?"}
            elif lab[h] == "amount" and isinstance(x, str) and any(re.search(r"\d [a-z]", r[h]) for r in live):  # "$50.50 monthly"
                out[h] = {"field": x, "values": {v: re.sub(r"(?<=\d) [a-z][a-z -]*$", "", v) for v in sorted({r[h] for r in live}) if re.search(r"\d [a-z]", v)}}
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


def cut(v, sep):
    """One cell, cut at its separator. Airtable puts a quote mark around a name that has a comma of its own."""
    if sep != "," or '"' not in v:
        return v.split(sep)
    return next(csv.reader([re.sub(r"[\r\n]+", " ", v)], skipinitialspace=True), [])


def commas(d, vs, known):
    """Do these cells hold several values with commas between them? Only what each kind of value can prove."""
    vs = [v for v in vs if "," in v]
    parts = [x.strip() for v in vs for x in cut(v, ",") if x.strip()]
    if not vs or any(";" in v for v in vs):
        return False
    if d["type"] in ("choice", "link"):
        return bool(d.get("many")) and not any(known(v) for v in vs if len(cut(v, ",")) > 1) and (d["type"] == "choice" or any(known(x) for x in parts))
    good = {"email": r"[^@\s]+@[^@\s]+", "phone": r"(\D*\d){7,}\D*", "domain": r"\S+\.\S+", "id": r"[\w-]{6,}"}.get(d["type"])
    return bool(good) and all(re.fullmatch(good, x) for x in parts)


def whole(c, vs, to):
    """Names cut at every comma, with those put together again that are one name here: "Birch, Sons & Co"."""
    out = []
    while vs:
        n = next((k for k in range(min(len(vs), 6), 1, -1) if len(c.lookup(", ".join(vs[:k]), to)) == 1), 1)
        out.append(", ".join(vs[:n]))
        vs = vs[n:]
    return out


ONE = re.compile(r".*:([0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|rec[A-Za-z0-9]{14}|(lead|oppo|cont)_\w{20,})")


def tagged(ref, here):
    """The same id as an earlier import wrote it: 0.12 took Attio and Airtable for HubSpot, and Close for "old". Only ids that no two systems could share, so never HubSpot's numbers."""
    if ONE.fullmatch(ref) and not here(ref):
        for s in ("hubspot", "old", "attio", "airtable", "close"):
            if here(s + ref[ref.index(":"):]):
                return s + ref[ref.index(":"):]
    return ref


def pipeline(c, o, by, rows):
    """A file of deals from several pipelines, for a CRM that has an object for each: which rows are this one's. (values for @skip, the column)"""
    h, sf = by.get("pipeline") or by.get("deal pipeline"), c.stage_of.get(o)
    names, objs = sorted({r[h] for _, r in rows}) if h else [], [x for x in c.objects if c.stage_of[x]]
    if not sf or len(names) < 2 or len(objs) < 2 or "pipeline" in c.objects[o]["fields"]:
        return None, None
    whose = {n: next((x for x in objs if key(x).rstrip("s") in key(n)), None) for n in names}
    free = [x for x in objs if x not in whose.values()]
    if o in whose.values() or len(free) == 1 == list(whose.values()).count(None):  # the others are all taken: "Sales Pipeline" is the one that is left
        whose = {n: x or (free or [""])[0] or "none" for n, x in whose.items()}
    return {n: "" if x == o else "yes" if x else "?" for n, x in whose.items()}, h


def more(fs, lab, used, out, says):
    """A second email or phone column, for a field that already has one."""
    for f, d in fs.items():
        if d["type"] in ("email", "phone"):
            like = r"((secondary|other) )?email( (work|home|other))?" if d["type"] == "email" else r"((home|other|work) )?(phone|mobile)( phone)?( number)?( (work|home|mobile|other))?"
            if f in used or f in GUESS:
                for h, k in lab.items():
                    if h not in out and re.fullmatch(like, k) and says(h):
                        used.add(f)
                        out[h] = f


def old_ids(c, o, fs, t, system, lab, out, used, rows):
    """Columns that hold the old id of another record. They come before names, because two people can share a name."""
    if system == "horseman":
        for h in lab:
            f = "on" if h == "about_id" and not t else h[:-3] if h.endswith("_id") and fs.get(h[:-3], {}).get("type") == "link" else None
            if f:
                used.add(f)
                out[h] = {"field": f, "system": system}
        return
    for h, k in sorted(lab.items(), key=lambda x: "primary" not in x[1]):  # HubSpot: "Associated Company IDs (Primary)" is the one, beside a column of all
        if not re.search(r"\bids?( primary)?$", k) or k in OWN_ID or "owner" in k:
            continue
        ob = next((x for x in c.objects if any(re.search(r"\b%s\b" % re.escape(w), k) for w in same(x))), None)
        if not t:
            if set(k.split()) & {"deal", "opportunity"}:  # one kind of record there can be several here: new business, renewals
                ids = {"%s:%s" % (system, x.strip()) for _, r in rows for x in r[h].split(";")}
                ids = {tagged(i, lambda y: any(c.exts.get((x, y)) for x in c.objects)) for i in ids}
                hold = [x for x in c.objects if c.stage_of[x] and any((x, i) in c.exts for i in ids)]
                if len(hold) > 1 or hold and not ob:
                    out[h] = [{"field": "on", "system": system, "object": x} for x in hold]
                    continue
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
    """What Pipedrive, Zoho, Salesforce, Attio and Close each do in their own way."""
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
    more(fs, lab, used, out, says)
    if t not in used and "title" in by and system == "pipedrive":
        out[by["title"]] = t
        used.add(t)
    sf, st = c.stage_of.get(o), by.get("status")
    if system == "close" and "company" in by and t not in used and c.stage_of.get(o):  # a deal has no name there but its lead's
        out[by["company"]] = [out[by["company"]], t] if by["company"] in out else t
        used.add(t)
    if system == "close" and sf and isinstance(out.get(st), dict) and "status type" in by:  # a status can be called anything, and its type says how it ended
        ends, ty = {x["kind"]: x["name"] for x in reversed(fs[sf]["options"]) if isinstance(x, dict) and x.get("kind") in ("won", "lost")}, by["status type"]
        for v, x in out[st]["values"].items():
            kinds = {key(r[ty]) for _, r in rows if r[st] == v}
            if x == "?" and len(kinds) == 1:
                out[st]["values"][v] = ends.get(kinds.pop(), "?")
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
    if system in ("pipedrive", "close") and cd:  # the day it really closed, before the day it was expected to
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
    heads, rows, sheets = read_table(a.file, a.sheet, m.CrmError, a.encoding)
    said, _ = letters(a.file, a.encoding)
    if said:
        print(said)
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
        if h not in heads and h[:1] != "=":
            errs.append("the file has no column '%s'.%s" % (h, m.close(h, heads)))
        elif not isinstance(f, str) or not f or set(t) - KEYS or not isinstance(t.get("values") or {}, dict) or any(not isinstance(t.get(k, "x"), str) for k in ("join", "system", "object", "split")):
            errs.append("'%s': write a field name, or {\"field\": ..., with any of %s}" % (h, ", ".join(sorted(KEYS - {"field"}))))
        elif t.get("cents") not in (None, True, False):
            errs.append("'%s': nothing in the file says whether 300000 is 300,000 or 3,000.00. Compare one amount with the old CRM, then write \"cents\": true or \"cents\": false" % h)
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
    if re.search(r"<(p|br|div|span|ul|li|a|b|strong|body|html)(\s[^<>]*)?/?>", v, re.I):
        v = re.sub(r"(?is)<(script|style).*?</\1>", "", v)
        v = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", v)
        v = html.unescape(re.sub(r"(?s)<!.*?>|</?[a-z][a-z0-9:]*(\s[^<>]*)?/?>", "", v, flags=re.I))  # not "<jo@x.com>" or a web address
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
    elif t.get("values") and ";" in v and t.get("d", {}).get("many") and not t.get("split"):  # several in one cell, each with its new name
        return list(dict.fromkeys(y for x in v.split(";") if x.strip() for y in values(t, x.strip())))
    v, ty = re.sub(r"\s*\((?:https?://)?(?:www\.)?notion\.so/[^)]*\)", "", v), t.get("d", {}).get("type")
    if ty == "bool" and v.lower() == "checked" or ty == "link" and not t.get("split") and re.fullmatch(r'"[^"]*,[^"]*"', v):  # how Airtable writes a ticked box, and a name with a comma
        v = "yes" if ty == "bool" else v[1:-1]
    if t.get("cents") and re.fullmatch(r"-?\d+", v):
        v = "%.2f" % (int(v) / 100)
    many = t.get("d", {}).get("many") or t["field"] == "on"
    vs = [x.strip() for x in cut(v, t.get("split") or ";")] if many or t.get("system") or t.get("split") else [v]
    if t.get("split") and t.get("values"):
        vs = [str(t["values"].get(x.lower(), x) or "") for x in vs]
    vs = [x for x in vs if x]
    return ["%s:%s" % (t["system"], x) for x in vs] if t.get("system") else vs


# ---------------------------------------------------------------- the import

def cmd_import(a, c, m):
    Err = m.CrmError
    o = a.object if a.object in HISTORY else c.obj(a.object)
    try:
        heads, rows, sheets = read_table(a.file, a.sheet, Err, a.encoding)
    except MemoryError:
        raise Err("that file is too big to read at once; split it")
    if not heads or not rows:
        raise Err("no table in that file%s" % ("; it has these sheets: " + ", ".join(sheets) if len(sheets) > 1 else ""))
    spelt, stop = letters(a.file, a.encoding)
    if stop and a.map:
        raise Err(spelt)
    if spelt:
        print(spelt)
    into = swallowed(heads, rows)
    if into:
        print("LOOK AT LINE %d: its '%s' holds whole rows of the table, so a quote mark was probably opened there and never closed. The rows inside it are not imported as rows. Fix the file first" % into)
    if not a.map:
        g = draft(m, c, o, heads, rows)
        system, kind = origin(heads, rows)
        said = "" if not system else " It looks like %s export%s." % ({"hubspot": "a HubSpot", "zoho": "a Zoho CRM", "salesforce": "a Salesforce", "pipedrive": "a Pipedrive", "attio": "an Attio", "close": "a Close", "airtable": "an Airtable", "horseman": "this plugin's own"}[system],
                                                                   "" if not kind else " of " + {"company": "companies", "person": "people", "activity": "activities"}.get(kind, kind + "s"))
        glance(m, heads, rows, sheets, g, "%d rows.%s Nothing imported: this is a look at the file. Write a map and run again with --map." % (len(rows), said))
        past = kind in ("activity", "note")
        if kind == "contact role":
            if c.stage_of.get(o):
                print("\nThis says who is on each deal. Import it into the object the deals went into, after them and after the people: each row adds one contact.")
            else:
                print("\nThis says who is on each deal. Look at it as the object the deals went into, not as '%s'." % o)
        elif system == "close" and kind == "company" and o in SAME[1]:
            print("\nA Close lead is a company with its first contact. Import this file as the company first. Export the type Contacts too, if you can: it has everyone, and then this second look isn't needed.")
        elif kind and (past != (o in HISTORY) or not past and same(o) in SAME and same(o) != same(kind)):
            print("\nThese are not %s records, by the look of it. Check that this is the right file for '%s'." % (o, o))
        if o in HISTORY and any(isinstance(y, dict) and y["field"] == "@skip" for x in g.values() if isinstance(x, list) for y in x):
            print("\nThis file holds what happened and what is still to do. Import it twice: as activities for the first, as tasks for the second. @skip keeps them apart.")
        if system == "salesforce" and "OwnerId" in heads and "OwnerId" not in g and kind != "contact role":
            f = "by" if o == "activities" else "owner" if o == "tasks" else next((f for f, d in c.objects[o]["fields"].items() if d["type"] == "person"), None)
            who = dict.fromkeys([r["OwnerId"] for _, r in rows if r["OwnerId"]], "?")
            print("\nOwnerId is left out: it holds ids, and User.csv says whose they are. %s" % ("To keep it, fill in who each is: \"OwnerId\": " + json.dumps({"field": f, "values": who}) if f and len(who) <= 40 else "'%s' has no field for a person." % o if not f else "To keep it, map each id to a person."))
        pipe = next((h for h in heads if label(h, system, kind) in ("pipeline", "deal pipeline")), None)
        n = Counter(r[pipe] for _, r in rows if r[pipe]) if pipe and c.stage_of.get(o) else {}
        if len(n) > 1 and pipe not in g:
            print("\nThis file holds %d pipelines (%s) and '%s' has one set of stages. Give each its own object with a stage, or a field called pipeline if the stages are the same." % (len(n), ", ".join("%s: %d" % x for x in n.most_common()), o))
        print("\ndraft map:\n" + json.dumps(g, ensure_ascii=False, indent=1))
        return
    with open(a.map, encoding="utf-8-sig") as f:
        mp0 = json.load(f)
    mp = check_map(m, c, o, mp0, heads)
    if not c.who:
        raise Err("several people share this CRM; say who is importing with --as (%s)" % ", ".join(c.people))
    odd = thousands(mp, rows, a.file)
    if odd:
        raise Err("line %d, '%s': '%s' could be thousands or a decimal, and nothing in that column says which (%d like it). Ask, then write them in the file without the point, or with two decimals" % odd)
    for h in {h for h, _ in mp if h not in heads}:  # "=call" stands for a column that says call in every row
        for _, r in rows:
            r[h] = h[1:]
    size = sum(len(t["events"]) for t in c.txs.values()) + len(rows)
    if size > m.FULL and not a.force and not a.dry_run and not os.path.isfile(os.path.join(c.root, ".db.json")):
        raise m.Blocked("that would make {:,} entries, too many to work well from files. Set up a database first (the grow skill; Supabase is the easy one), bring in less, or add --force.".format(size))
    wrong, n, bad, src, unread, noname = [], Counter(), [], "import:" + os.path.basename(a.file), Counter(), 0
    t_f = c.objects[o]["title"] if o not in HISTORY else None
    mail = next((f for f, d in c.objects[o]["fields"].items() if d["type"] == "email"), None) if t_f else None
    c.bulk = True
    beside, plain_stage, sf = {}, 0, c.stage_of.get(o)  # a second value for a field that holds one; rows that say no stage
    came, folds, again, apart, part = {}, [], [], [], []  # the line that made or first met each record; rows that went into one, or only share its name; links left out
    newest, touched, says_last = {}, {}, m.LAST
    said, twins, ob = [], [], c.objects.get(o, {})  # what each row says of stage and money, for the proof; rows that are here already, with no id to tell
    vf = money_field(ob, mp)
    for x in c.acts.values() if any(t["field"] == "@last" for _, t in mp) else []:
        if x["text"] == says_last and not x["deleted"]:
            for i in x["on"]:
                newest[i] = max(newest.get(i, ""), x["at"])
    # what is here already, and the records it is on
    seen, odd = {x["src"]: set(x["on"]) for x in list(c.tasks.values()) + list(c.acts.values()) if not x["deleted"]} if o in HISTORY else {}, {}
    noted = {(i, x["text"]) for x in c.acts.values() if not x["deleted"] for i in x["on"]} if a.keep_going or any(t["field"] in ("@note", "@last") for _, t in mp) else set()
    if o == "activities":
        for x in c.acts.values():
            if not x["deleted"] and x["src"] == src:
                seen.update({(x["text"], x["kind"], i, w): set(x["on"]) for i in x["on"] for w in (x["at"][:16], None)})
    elif o == "tasks":
        seen.update({(x["title"], x["due"], i): set(x["on"]) for x in c.tasks.values() if not x["deleted"] and x["src"] == src for i in x["on"] or [None]})
    for line, r in rows:
        vals, at, ext, lost, says, last = {}, None, [], [], [], []
        if any(t["field"] == "@skip" and r[h] and (t["values"].get(r[h].lower()) if t.get("values") is not None else True) for h, t in mp):
            n["skipped"] += 1
            continue
        for h, t in mp:
            f = t["field"]
            if f == "@skip" or t.get("d", {}).get("type") == "money" and "join" in t and f not in vals:  # a currency with no amount
                continue
            vs = [x[9:] if x[:9] == "horseman:" and x[9:] in c.recs else x for x in values(t, r[h])] if r[h] else []
            if not vs:
                continue
            if t.get("d", {}).get("type") == "link" and t.get("split") == "," and not t.get("system") and len(vs) > 1:
                vs = whole(c, vs, t["d"]["to"])
            if t.get("system"):
                vs = [tagged(x, lambda y: any(c.exts.get((z, y)) for z in c.objects)) for x in vs]
            many = f in ("on", "@last", "@note") or f.startswith("@id:") or t.get("d", {}).get("many") or "join" in t
            had = at if f == "@at" else vals.get(f)
            over = [] if many else [x for x in (vs if had else vs[1:]) if alike(t, x) != alike(t, had or vs[0])]
            if over:
                beside.setdefault(f, []).append((line, h, over[0], had or vs[0]))
            if f == "@at":
                at = at or vs[0]
            elif f == "@note":
                says.append((h, plain(r[h] if t.get("values") is None else vs[0])))
            elif f == "@last":
                last.append(vs[0])
            elif f.startswith("@id:"):
                for x in vs:
                    x = f[4:] + ":" + x
                    ext += dict.fromkeys([tagged(x, lambda y: y in seen if o in HISTORY else c.exts.get((o, y))), x])  # found by the old one, and the new one kept with it
            elif f == "on" and o in HISTORY:
                vals.setdefault("on", []).extend((x, t.get("object"), h) for x in vs)
            elif t.get("d", {}).get("many"):
                vals.setdefault(f, []).extend(vs)
            elif f in vals:
                if "join" in t:
                    vals[f] += t["join"] + vs[0]
            else:
                vals[f] = vs[0]
        told = [line, vals.get(sf), vals.get(vf), None]
        try:
            if o in HISTORY:
                n[_history(c, m, o, vals, ext, src, seen, line, part, odd)] += 1
                continue
            said.append(told)
            glued = []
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
                                glued += [(f, x)] * (d["type"] == "phone")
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
            told[3] = i
            for f, x in glued:  # an older version read "212-555-0101 press 1" as one long number
                hold = [y for y in m.as_list(c.recs[i]["f"].get(f)) if m.phone_key(y) == m.phone_key(x)]
                wrong += [(line, i, f, y, x) for y in hold]
            if what == "added":
                if ob.get("allow_same_name") and not ext and twin(c, m, o, i, set(vals) - {sf}, src):
                    twins.append((line, vals.get(vf)))
                plain_stage += bool(sf and not vals.get(sf))
                c.fresh.add(i)
                if c.split:
                    j, by, was, now, near = c.split
                    pair = c.rival(j, ext) if not by else None  # nothing differs but the ids
                    by = by or [pair[0].split(":")[0] + " id"]
                    apart.append((line, i, j, near, came.get(j), by, vals[t_f], [(by[0], *(x.split(":", 1)[1] for x in pair[::-1]), LIKELY if near else "kept apart, may be two")] if pair else [(f, c.show(c.objects[o]["fields"][f], now[f]), c.show(c.objects[o]["fields"][f], was[f]), LIKELY if near else "kept apart, may be two") for f in by]))
            else:
                by, name, diff = weigh(c, m, o, a.on_match, set(vals), [x for x in ext if x != "horseman:" + i])
                day = lambda t: str(c.local_day(t))
                if last and i in newest and day(last) != day(newest[i]) and (i in came or last > newest[i]):
                    diff.append(("last in touch",) + ((day(last), day(newest[i]), "replaced") if last > newest[i] else (day(newest[i]), day(last), "left out")))
                elif last and i not in newest:
                    diff.append(("last in touch", "", day(last), "filled in"))
                was, now = day(c.met[5]), day(c.recs[i]["created"])
                if at and now != was:  # the earliest of the rows that became this record
                    diff.append(("began", now, was, "replaced"))
                elif at and (day(at) < now or i in came and day(at) != now):
                    diff.append(("began", now, day(at), "left out"))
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
    if twins and len(twins) * 2 >= n["added"] and not a.force and not a.dry_run:
        raise m.Blocked("%d of these %d rows are in the CRM already, by name and details, and nothing in the file tells them apart: bringing them in would count them twice. First is line %d. "
                        "If they really are more of the same, add --force; if the file has an id column, map it to @id:old." % (len(twins), n["added"], twins[0][0]))
    tx, text = None if a.dry_run else c.commit(), io.StringIO()  # saved before a word is said: whoever reads this may hang up early
    with contextlib.redirect_stdout(text):
        made = [x for x in c.notes if x.startswith("created ")]
        miss = [x for x in c.notes if " is missing " in x]
        print("%d rows: %d added, %d updated, %d already there, %d not imported" % (len(rows), n["added"], n["updated"], n["exists"], len(bad)))
        if twins:
            print("%d of them are here already, by name and details, with no id to tell them apart: they count twice%s" % (len(twins), "" if len(twins) * 2 < n["added"] or a.force else ", so the import itself will ask for --force"))
        if wrong:
            print("%d phone numbers in the CRM have something else run into them, from an import by an older version. If the number below each is right, run its line:" % len(wrong))
            for line, i, f, y, x in wrong[:20]:
                first = re.split(r"[A-Za-z]", x)[0].strip(" ,;:/").rstrip(" (")
                print("  '%s' [%s] %s is %s; line %d says '%s'\n      crm.py set %s %s=\"%s\"" % (c.title(i)[:60], i, f, y, line, x[:60], i, f, first if len(re.sub(r"\D", "", first)) > 6 else "THE NUMBER"))
            if len(wrong) > 20:
                print("  and %d more" % (len(wrong) - 20))
        if folds or apart or any(x[-1] for x in again):
            tell(a, c, m, o, folds, again, apart)
        left = Counter({h: sum(1 for _, r in rows if r[h]) for h in heads if h not in mp0})
        left = [x for x in left.most_common() if x[1]]
        if left:
            print("columns the map leaves out, with how many cells they fill: %s%s" % (", ".join("%s (%d)" % x for x in left[:12]), " and %d more columns" % (len(left) - 12) if len(left) > 12 else ""))
        for f, xs in beside.items():
            line, h, x, had = xs[0]
            print("%d rows gave a second value for %s, which holds one; the first was kept. Line %d, '%s': '%s', kept '%s'" % (len(xs), f, line, h, x[:80], had[:80]))
        if plain_stage:
            print("%d said no %s, so they start in '%s'" % (plain_stage, sf, c.objects[o]["fields"][sf].get("default") or m.opt_name(c.objects[o]["fields"][sf]["options"][0])))
        for k, xs in odd.items():
            print("%d %s: %s, first is line %d" % (len(xs), o, k, xs[0]))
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
        elif any(not x.startswith("possible duplicate") for _, x in bad) and o not in HISTORY and not a.keep_going:
            print("--keep-going brings those in too, with what can't be read kept as a note on the record")
        if o not in HISTORY and said:
            proof(a, c, m, o, said, vf)
    print(text.getvalue() + ("dry run: nothing imported" if a.dry_run else "saved %s (one undo reverses the whole import)" % tx if tx else "nothing to save"))


def money_field(ob, mp):
    """The amount this import can be checked by: what the object is worth, or its only money field."""
    has = {t["field"] for _, t in mp}
    money = [f for f, d in (ob.get("fields") or {}).items() if d["type"] == "money"]
    f = ob.get("value") or (money[0] if len(money) == 1 else None)
    return f if f in money and f in has else None


def twin(c, m, o, i, given, src):
    """Is there another record of this name with the same details, or one an earlier import of this file made?"""
    f, ob = c.recs[i]["f"], c.objects[o]
    given = {c.field(o, x)[0] for x in given}
    for j in c.titles.get((o, m.norm_title(f[ob["title"]])), []):
        r = c.recs[j]
        if j != i and j not in c.fresh and (r["src"] == src and f[ob["title"]] == r["f"].get(ob["title"]) or all(f.get(x) == r["f"].get(x) for x in given)):
            return True
    return False


def proof(a, c, m, o, said, vf):
    """The file after the map against the CRM, read back from its folder: rows, records and money, by stage."""
    new, sf = c if a.dry_run else m.Crm(c.root, c.who), c.stage_of[o]
    fs, f_n, f_sum = c.objects[o]["fields"], Counter(), Counter()
    first = sf and (fs[sf].get("default") or m.opt_name(fs[sf]["options"][0]))
    recs = {i: new.recs[i]["f"] for i in dict.fromkeys(new._final(x[3]) for x in said if x[3]) if i in new.recs and not new.recs[i]["deleted"]}
    if not vf and not any(x[1] for x in said):
        return print("PROOF: %d rows in the file are %d %s records in the CRM" % (len(said), len(recs), o))

    def read(f, v):
        try:
            return c.coerce_one(fs[f], v)
        except ValueError:
            return None
    for _, st, v, i in said:
        # a row that says no stage starts in the first one, or leaves the record it met where it was
        st = (read(sf, st) or str(st)) if st else recs.get(new._final(i), {}).get(sf) if sf and i else first
        f_n[st] += 1
        f_sum[st] += (read(vf, v) or 0) if vf and v else 0
    c_n, c_sum = Counter(x.get(sf) for x in recs.values()), Counter()
    for x in recs.values():
        c_sum[x.get(sf)] += x.get(vf) or 0
    order = [m.opt_name(x) for x in fs[sf]["options"]] if sf else []
    keys = sorted(set(f_n) | set(c_n), key=lambda k: (order.index(k) if k in order else len(order), str(k)))
    money, T = lambda v: c.show({"type": "money"}, round(v, 2)), []
    for k in keys + ["total"] if sf else ["total"]:
        n, s, n2, s2 = (sum(x.values()) if k == "total" else x[k] for x in (f_n, f_sum, c_n, c_sum))
        T.append([k or "(none)", n, n2] + ([money(s), money(s2)] if vf else []) + ["" if n == n2 and abs(s - s2) < .005 else "DIFFERS"])
    print("PROOF: the file, after the map, against the CRM%s" % (" as it would be" if a.dry_run else ""))
    print(m.table([sf or o, "rows in file", "records"] + (["%s in file" % vf, "%s in CRM" % vf] if vf else []) + [""], T))
    if any(x[-1] for x in T):
        print("They differ by the rows above: those that went into another record, were not imported, or met a record that says something else.")


LIKELY, BARE = "probably the same", "one of the two is nearly empty"


def pinned(c, m, o, i):
    """What says which business or person a record is: a place, a phone, an email, a domain, a page, a record it belongs to.
    Not what an old CRM fills in by itself, like a traffic source or a count of 0."""
    ob = c.objects[o]
    tells = lambda f, d: d["type"] in ("email", "phone", "domain", "url", "link") or d.get("unique") or d["type"] in ("text", "choice") and (m.PLACE.search(f) or re.search(r"(^|_)(linkedin|website|web|site|domain|url|email|phone|mobile)(_|$)", f))
    return {f: {m.phone_key(x) if d["type"] == "phone" else str(x).strip().casefold() for x in m.as_list(c.recs[i]["f"][f])}
            for f, d in ob["fields"].items() if f != ob["title"] and c.recs[i]["f"].get(f) not in (None, "", []) and tells(f, d)}


def bare(c, m, o, i, j):
    """Two records of one name where one hardly says who it is, nothing in it speaks against the other, and there is no third it could belong to:
    what the user should know about them, or None."""
    if c.stage_of.get(o):
        return None
    a, b, fs = pinned(c, m, o, i), pinned(c, m, o, j), c.objects[o]["fields"]
    loose = lambda f: fs[f]["type"] == "phone" or fs[f]["type"] in ("text", "choice") and m.PLACE.search(f)  # "NY" is "New York"
    if min(len(a), len(b)) > 1 or c.elsewhere(o, c.recs[i]["f"], c.recs[j]["f"]) or any(not a[f] & b[f] for f in a if f in b and not loose(f)):
        return None
    named = [x for x in c.titles.get((o, m.norm_title(c.title(i))), []) if x in c.recs and not c.recs[x]["deleted"]]
    if sum(len(pinned(c, m, o, x)) > 1 for x in named) > 1:
        return None
    if a and b and not set(a) & set(b):
        out = ["only the name links them: one has just %s, the other %s" % tuple(", ".join(x) for x in sorted((a, b), key=len))]
    else:
        out = ["only the name speaks for one"] * (max(len(a), len(b)) < 2 and not any(a[f] & b[f] for f in a if f in b))
    out += ["%d records have this name" % len(named)] * (len(named) > 2)
    for f, d in fs.items():
        x, y = (c.recs[z]["f"].get(f) for z in (i, j))
        if f not in a and f not in b and f != c.objects[o]["title"] and d["type"] != "formula" and x not in (None, "", [], 0, False) and y not in (None, "", [], 0, False) and x != y:
            out.append("%s '%s', not '%s'" % (f, c.show(d, x)[:40], c.show(d, y)[:40]))
    return out


def weigh(c, m, o, mode, given, ext):
    """A row that met a record already here: what they matched on, the row's own name, and each detail where the two were not the same."""
    _, by, old, new, ids, _ = c.met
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
        elif mode == "update" and was - now or mode == "fill" and f == m.NO_CONTACT and v is True and had is not True:
            out.append((f, show(d, v), show(d, had), "replaced"))
        elif mode == "fill" and now - was and d.get("many"):
            out.append((f, show(d, had), show(d, [x for x in m.as_list(v) if flat(d, x) not in was]), "also kept"))
        elif mode != "update" and now - was:
            out.append((f, show(d, had), show(d, [x for x in m.as_list(v) if flat(d, x) not in was]), "left out"))
    for x in ext:
        if x not in ids:
            out.append((x.split(":")[0] + " id", "", x.split(":", 1)[1], "left out" if mode == "skip" else "added"))
    return by, show(fs[c.objects[o]["title"]], new.get(c.objects[o]["title"])), out


def tell(a, c, m, o, folds, again, apart):
    """Say which rows went into another record and what differed. All of it goes into a file; the worst of it is shown here."""
    new = ("filled in", "added", "also kept")
    lost = lambda x: [d for d in x[-1] if d[3] not in new and d[0] != "began"]  # two entries for one company never began on the same day
    stem = os.path.join(c.root, "out", "import-%s-" % re.sub(r"[^\w.-]+", "-", os.path.splitext(os.path.basename(a.file))[0]))
    out, todo = stem + "matched.csv", {LIKELY: stem + "merge.json", BARE: stem + "merge-nearly-empty.json"}
    likely = [x for x in apart if x[3]]
    look = {x[1]: bare(c, m, o, x[1], x[2]) for x in apart if not x[3]}
    empty = [(*x[:-1], [(*d[:3], BARE) for d in x[-1]]) for x in apart if look.get(x[1]) is not None]
    maybe = [x for x in apart if not x[3] and x[1] not in {y[1] for y in empty}]
    for what, some in ((LIKELY, likely), (BARE, empty), (None, maybe)):
        if some:
            by = " or ".join(dict.fromkeys(f for x in some for f in x[5]))
            print({LIKELY: "%d rows are probably the same as an earlier row: the same name and place, another %s. Each has its own record until someone says so:",
                   BARE: "%d rows share a name with an earlier row, and one of the two is nearly empty: another %s, and no place, phone, email or web address that disagrees. Each has its own record until someone says so:",
                   None: "%d rows share a name with an earlier row but not its %s, so they may be two. Each has its own record:"}[what] % (len(some), by))
            for line, i, _, _, at, _, name, diff in some[:20]:
                print("  line %d '%s' [%s], %s: %s" % (line, name[:60], i, "line %d" % at if at else "one already here", "; ".join("%s '%s', not '%s'" % (f, mine[:60], other[:60]) for f, mine, other, _ in diff) + ("  LOOK: " + "; ".join(look[i]) if what is BARE and look[i] else "")))
            if len(some) > 20:
                print("  and %d more" % (len(some) - 20))
        if what and some and a.dry_run:
            print("  the import itself writes a file that merges them, for after a yes")
        elif what and some:
            ops = [{"do": "merge", "keep": j, "drop": i, "note": True, "source": "import:%s line %d into %s" % (os.path.basename(a.file), line, at or "one already here")} for line, i, j, _, at, *_ in some]
            try:
                os.makedirs(os.path.dirname(todo[what]), exist_ok=True)
                with open(todo[what], "w", encoding="utf-8") as f:
                    f.write("[\n%s\n]\n" % ",\n".join(json.dumps(x, ensure_ascii=False) for x in ops))
                print("  after a yes, this merges them (take out the lines that are two): crm.py batch \"%s\"" % todo[what])
            except OSError as x:
                print("  the list that merges them could not be written to %s (%s)" % (todo[what], x.strerror or x))
    if folds:
        print("%d rows went into a record that an earlier row of this file had already made or matched; %d of them said something different" % (len(folds), sum(1 for x in folds if lost(x))))
    old = [x for x in again if lost(x)]
    if old:
        print("%d rows matched a record that was already in the CRM and said something different" % len(old))
    more = Counter(d[0] for x in folds + again for d in x[-1] if d[3] == "also kept")
    if more:
        print("rows that added to a field that holds several: %s" % ", ".join("%s (%d)" % x for x in more.items()))
    moved = sum(1 for x in folds + again for d in x[-1] if d[0] == "began" and d[3] == "replaced")
    if moved:
        print("%d rows began earlier than the record they went into, so it now begins when they did" % moved)
    rows = [(line, i, *x) for line, i, _, _, *x in likely + empty] + sorted([(line, i, *x) for line, i, _, _, *x in maybe] + folds + [x for x in again if x[-1]], key=lambda x: x[0])
    first = sorted(folds, key=lambda x: not lost(x)) + old
    for line, i, at, by, name, diff in first[:20]:
        print("  line %d '%s' -> '%s'%s, same %s%s" % (line, name[:60], c.title(i)[:60], " (line %d)" % at if at else "", " and ".join(by), "" if diff else ": nothing different"))
        for f, kept, other, what in diff:
            print("      %s: %s" % (f, "'%s' %s" % (other[:80], what) if what in new else "'%s' left out" % other[:80] + (", kept '%s'" % kept[:80] if kept else "") if what == "left out" else "now '%s', was '%s'" % (kept[:80], other[:80])))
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


def alike(t, v):
    return re.sub(r"\D", "", v)[-10:] if t.get("d", {}).get("type") == "phone" else re.sub(r"\s+", " ", v).strip().casefold()


def writer(c, by):
    """Who that is here. "Ana Ruiz (ana@x.com)" is whom the address or the name says."""
    return next((p for p in (c._person(x) for x in [by] + re.findall(r"[^\s<>()]+@[^\s<>()]+", by) + [re.sub(r"\s*[(<].*", "", by)] if x) if p), None)


def _history(c, m, o, vals, ext, src, seen, line, part, odd):
    """A past call, email or note, or a task."""
    on, lost, met = [], [], set()
    for x, ob, col in vals.get("on", []):
        h = c.lookup(x, ob)
        (on if len(h) == 1 else lost).append(h[0] if len(h) == 1 else (x, col))
        met.update([(x, col)] if len(h) == 1 else [])
    lost = [x[0] for x in lost if x not in met]  # one id tried on several objects is found when one of them has it
    on = list(dict.fromkeys(on))
    if vals.get("on") and not on:
        raise m.CrmError("none of the records it is about are here, e.g. '%s'" % lost[0])
    if lost:
        part.append((line, lost[0]))
    if any(x[:9] == "horseman:" and x[9:] in (c.tasks if o == "tasks" else c.acts) for x in ext):  # out of this CRM's own export
        return "exists"
    src = ext[0] if ext else src
    note = lambda k: odd.setdefault(k, []).append(line)

    def here(me):
        if me not in seen:
            seen[me] = set(on)
            return False
        if set(on) - seen[me]:
            note("already there, but the row names another record too, which was not linked to it")
        return True
    if o == "tasks":
        title, done, at = plain(vals.get("title") or ""), key(vals.get("done") or ""), None
        ended = vals.get("done_at")
        try:
            due = c.parse_date(vals["due"]) if vals.get("due") else None
        except ValueError as x:
            raise m.CrmError(str(x))
        if here(src if ext else (title, due, on[0] if on else None)):
            return "exists"
        i, _ = c.run([{"do": "task", "title": title, "due": due, "on": on, "owner": vals.get("owner"), "source": src, "at": vals.get("at"), "_past": True}], quiet=True)[0]
        if done not in OPEN or ended and not done:
            try:
                at = c.when(ended or vals["done"])  # some say the day it was finished
            except m.CrmError:
                note("done, with no date for when, so they count as finished today")
            c.run([{"do": "done", "ref": i, "source": src, "at": at, "_past": True}], quiet=True)
        elif not vals.get("owner"):
            note("open with no owner, so they are yours (%s)" % c.who)
        return "added"
    if not on:
        raise m.CrmError("no record given for it")
    kinds = c.schema.get("activity_kinds") or ["note", "call", "email", "meeting", "message"]
    k = str(vals.get("kind") or "note").lower()
    was, k = k, k if k in kinds else next((x for x in kinds if x in k), None) or ("note" if "note" in kinds else kinds[0])
    text, by = plain(vals.get("text") or ""), (vals.get("by") or "").strip()
    who = writer(c, by)
    if by and not who:
        text += "\nBy: " + by
    # without an id of its own, the same words about the same record at the same time are the same note
    at = c.when(vals["at"]) if vals.get("at") else None
    me = src if ext else (text, k, on[0], at and at[:16])
    if here(me):
        return "exists"
    if k not in was:
        note("of kind '%s', which this CRM doesn't have, kept as %s" % (was[:40], k))
    if by and not who:
        note("by someone who isn't in people, so the name is in the text")
    if not at:
        note("with no date, so they count as today")
    c.run([{"do": "log", "kind": k, "text": text, "on": on, "at": vals.get("at"), "source": src, "_by": who, "_past": True, "force": True}], quiet=True)
    return "added"
