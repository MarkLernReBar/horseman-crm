"""Views for Horseman CRM: a view is a short JSON spec of blocks, each one SQL query.

Rendering makes one self-contained HTML file: no network, no libraries, no build.
Everything from the CRM is put on the page as text, never as markup.
Standard library only.
"""
import collections, json, os, re

TYPES = {
    "metrics": "items: [{label, sql (one number), format, good_when}]",
    "board": "sql with columns: id, column, title, and optionally value, subtitle, flag",
    "table": "sql with any columns; an id column makes rows clickable and is hidden",
    "bar": "sql with columns: label, value",
    "line": "sql with columns: x, then one to three number columns",
    "timeline": "sql with columns: at, title, text",
    "record": "record: a parameter such as :record; shows its fields",
    "text": "text: a short note",
}
FORMATS = {"number", "money", "percent", "days", "date", "text"}


def many(w):
    w = w.replace("_", " ")
    return w[:-1] + "ies" if re.search("[^aeiou]y$", w) else w + "es" if re.search("(s|x|z|ch|sh)$", w) else w + "s"


def starter_views(c):
    """A useful first set, drawn from whatever this business's schema turns out to be."""
    q = lambda n: '"%s"' % n
    staged = [n for n in c.objects if c.stage_of[n]]
    out, blocks, items = {}, [], []
    for n in staged:
        o, s = c.objects[n], c.stage_of[n]
        v, plural = o.get("value"), many(n)
        items.append({"label": "Open %s" % plural, "sql": "SELECT count(*) FROM %s WHERE %s='open'" % (q(n), q(s + "_kind"))})
        if v:
            f = "money" if o["fields"][v]["type"] == "money" else "number"
            items.append({"label": "Open value", "format": f, "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE %s='open'" % (q(v), q(n), q(s + "_kind"))})
            items.append({"label": "Won, last 90 days", "format": f, "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE %s='won' AND %s >= date(:today,'-90 day')" % (q(v), q(n), q(s + "_kind"), q(s + "_since"))})
        link = next((x for x, d in o["fields"].items() if d["type"] == "link" and not d.get("many")), None)
        sub = "(SELECT title FROM records WHERE id=t.%s)" % q(link) if link else "NULL"
        lim = "CASE t.%s %s END" % (q(s), " ".join("WHEN '%s' THEN %d" % (x["name"].replace("'", "''"), x.get("stale_days") or o.get("stale_days") or 9999) for x in o["fields"][s]["options"]))
        quiet = "CAST(julianday(:today) - julianday(substr(max(coalesce(t.last_activity_at,''), coalesce(t.%s,''), t.created_at),1,10)) AS INTEGER)" % q(s + "_since")
        blocks.append({"type": "board", "title": "%s by %s" % (plural[:1].upper() + plural[1:], s.replace("_", " ")), "object": n, "format": {"value": "money"} if v and o["fields"][v]["type"] == "money" else {},
                       "sql": "SELECT t.id, t.%s AS \"column\", t.%s AS title, %s AS value, %s AS subtitle, CASE WHEN %s > %s THEN 'quiet ' || %s || ' days' END AS flag FROM %s t WHERE t.%s='open' ORDER BY value DESC" % (
                           q(s), q(o["title"]), "t." + q(v) if v else "NULL", sub, quiet, lim, quiet, q(n), q(s + "_kind"))})
    items.append({"label": "Overdue tasks", "good_when": "zero", "sql": "SELECT count(*) FROM tasks WHERE done_at IS NULL AND due < :today"})
    blocks.insert(0, {"type": "metrics", "items": items[:6]})
    blocks.append({"type": "table", "title": "Next up", "width": "half", "sql": "SELECT t.due, t.title, (SELECT group_concat(r.title, ', ') FROM task_on x JOIN records r ON r.id=x.record_id WHERE x.task_id=t.id) AS \"about\", t.owner FROM tasks t WHERE t.done_at IS NULL ORDER BY t.due IS NULL, t.due LIMIT 15"})
    blocks.append({"type": "timeline", "title": "Latest", "width": "half", "sql": "SELECT a.at, a.kind || coalesce(' with ' || (SELECT group_concat(r.title, ', ') FROM activity_on x JOIN records r ON r.id=x.record_id WHERE x.activity_id=a.id), '') AS title, a.text FROM activities a ORDER BY a.at DESC LIMIT 12"})
    out["overview"] = {"title": "Overview", "means": "Everything open, what is next, what just happened", "blocks": blocks}
    out["record"] = {"title": "Record", "means": "One record in full. Needs --set record=<ref>", "blocks": [
        {"type": "record", "record": ":record"},
        {"type": "table", "title": "Connected", "width": "half", "sql": "SELECT r.id, r.object, r.title FROM records r WHERE r.id IN (SELECT to_id FROM links WHERE from_id=:record UNION SELECT from_id FROM links WHERE to_id=:record) ORDER BY r.object, r.title"},
        {"type": "table", "title": "Tasks", "width": "half", "sql": "SELECT t.due, t.title, t.owner, CASE WHEN t.done_at IS NULL THEN 'open' ELSE 'done' END AS state FROM tasks t JOIN task_on x ON x.task_id=t.id WHERE x.record_id=:record ORDER BY t.done_at IS NOT NULL, t.due"},
        {"type": "timeline", "title": "History", "sql": "SELECT DISTINCT a.at, a.kind || coalesce(' with ' || (SELECT group_concat(r.title, ', ') FROM activity_on y JOIN records r ON r.id=y.record_id WHERE y.activity_id=a.id AND y.record_id<>:record), '') AS title, a.text FROM activities a JOIN activity_on x ON x.activity_id=a.id WHERE x.record_id=:record OR x.record_id IN (SELECT to_id FROM links WHERE from_id=:record UNION SELECT from_id FROM links WHERE to_id=:record) UNION ALL SELECT at, field || ' changed', coalesce(old,'nothing') || ' to ' || coalesce(new,'nothing') FROM changes WHERE record_id=:record AND old IS NOT NULL AND field NOT IN (SELECT field FROM links) ORDER BY 1 DESC LIMIT 60"}]}
    return out


def build(c, m, spec, params):
    """Run every query. All problems are reported at once, by block."""
    Err, out, errs = m.CrmError, [], []
    if not isinstance(spec, dict) or not isinstance(spec.get("blocks"), list) or not spec["blocks"]:
        raise Err('a view needs "title" and a list of "blocks"')
    for k in ("title", "means", "published"):
        if not isinstance(spec.get(k, ""), str):
            raise Err('the view\'s "%s" must be text' % k)
    for n, b in enumerate(spec["blocks"]):
        w = "block %d (%s)" % (n + 1, b.get("type") if isinstance(b, dict) else "?")
        try:
            if not isinstance(b, dict):
                raise Err("each block must be an object with a type")
            t = b.get("type")
            for k, v in b.items():
                if k in ("type", "title", "note", "sql", "object", "width", "record") and not isinstance(v, str) and v is not None:
                    raise Err('"%s" must be text' % k)
            items = b.get("items") or []
            if not isinstance(items, list) or any(not isinstance(i, dict) or any(not isinstance(i.get(k, ""), str) for k in ("sql", "label", "format", "good_when")) for i in items):
                raise Err('"items" must be a list, each with a label and sql')
            if not isinstance(b.get("format") or {}, (str, dict)) or not all(isinstance(v, str) for v in (b["format"].values() if isinstance(b.get("format"), dict) else ())):
                raise Err('"format" must be a word, or a word for each column')
            if not (isinstance(b.get("limit", 1), int) and 0 < b.get("limit", 1) <= 100000):
                raise Err('"limit" must be a whole number of rows')
            if not isinstance(b.get("columns") or [], list) or not all(isinstance(v, str) for v in b.get("columns") or []):
                raise Err('"columns" must be a list of names')
            if t not in TYPES:
                raise Err("unknown type.%s Types: %s" % (m.close(t, TYPES), ", ".join(TYPES)))
            fm = b.get("format") or {}
            for f in ([fm] if isinstance(fm, str) else fm.values()) if t != "metrics" else [i.get("format", "number") for i in items]:
                if f not in FORMATS:
                    raise Err("unknown format '%s'. Formats: %s" % (f, ", ".join(sorted(FORMATS))))
            x = {"type": t, "title": b.get("title"), "note": b.get("note"), "half": b.get("width") == "half", "format": fm}
            if t == "text":
                x["text"] = str(b.get("text", ""))
            elif t == "metrics":
                x["items"] = []
                for i in items:
                    cols, rows, _ = c.select(i["sql"], 1, params)
                    x["items"].append({"label": i["label"], "value": rows[0][0] if rows else None, "format": i.get("format", "number"), "good": i.get("good_when")})
            elif t == "record":
                i = params.get(str(b.get("record", ":record")).lstrip(":"))
                if i not in c.recs or c.recs[i]["deleted"]:
                    raise Err("say which record: --set record=<id, email or name>")
                r = c.recs[i]
                fs = c.objects[r["o"]]["fields"]
                cols, rows, _ = c.select('SELECT * FROM "%s" WHERE id=:i' % r["o"], 1, {"i": i})
                row = dict(zip(cols, rows[0]))
                x.update(object=r["o"], name=c.title(i), id=i, ext=r["ext"], fields=[
                    [f.replace("_", " "), *((row[f], "money") if (d["type"] == "money" or d.get("as") == "money") and not d.get("many") else (c.show(d, r["f"].get(f) if d["type"] != "formula" else row[f]), None)), d.get("means")]
                    for f, d in fs.items() if f != c.objects[r["o"]]["title"] and (r["f"].get(f) is not None or row.get(f) is not None)])
            else:
                cols, rows, more = c.select(b["sql"], int(b.get("limit", 500)), params)
                need = {"board": ["column", "title"], "bar": ["label", "value"], "timeline": ["at", "title"]}.get(t, [])
                miss = [k for k in need if k not in cols]
                if miss:
                    raise Err("the query must return a column called %s. It takes %s" % (" and ".join(miss), TYPES[t]))
                if t == "line" and not 2 <= len(cols) <= 4:
                    raise Err("a line chart takes x and one to three number columns; use two charts for more")
                x.update(cols=cols, rows=rows, more=more)
                if t == "board":
                    seen = list(dict.fromkeys(r[cols.index("column")] for r in rows))
                    order = b.get("columns") or []
                    if not order and b.get("object"):
                        o = c.obj(b["object"])
                        order = [s["name"] for s in c.objects[o]["fields"][c.stage_of[o]]["options"] if s["kind"] == "open" or s["name"] in seen] if c.stage_of[o] else []
                    x["order"] = order + [k for k in seen if k not in order]
            out.append(x)
        except KeyError as e:
            errs.append("%s: missing %s. It takes %s" % (w, e, TYPES.get(str(b.get("type")), "")))
        except Err as e:
            errs.append("%s: %s" % (w, e))
    if errs:
        raise Err("the view doesn't work yet:\n  - " + "\n  - ".join(errs))
    return out


def follow(c, old, m):
    """After a design change, saved views that named what was renamed are put right. Others that broke are named."""
    d = os.path.join(c.root, "views")
    objs, fields = {}, {}
    for o, x in c.objects.items():
        o1 = next((w for w in m.as_list(x.get("was")) if w in old.objects), None)
        if o1 and o not in old.objects:
            objs[o1] = o
        before = old.objects.get(o1 or o, {}).get("fields", {})
        for f, y in x["fields"].items():
            f1 = next((w for w in m.as_list(y.get("was")) if w in before), None)
            if f1 and f not in before:
                for end in ("", "_since", "_kind", "_p"):
                    fields.setdefault(o1 or o, {})[f1 + end] = f + end
    fix = re.compile(r"'(?:[^']|'')*'|\b[a-z][a-z0-9_]*\b")

    def swap(q):
        names = dict(objs)
        for o, x in fields.items():  # only the fields of objects this query is about
            if re.search(r"\b%s\b" % o, q):
                names.update(x)
        return fix.sub(lambda k: names.get(k[0], k[0]), q)

    def works(spec):
        for q in [b.get("sql") for b in spec["blocks"]] + [i.get("sql") for b in spec["blocks"] for i in b.get("items") or []]:
            if q:
                c.select(q, 1, collections.defaultdict(str, {k: "" for k in re.findall(r":([a-z_]+)", q)}))
        for b in spec["blocks"]:
            if b.get("object"):
                c.obj(b["object"])
        return True

    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8-sig") as h:
                spec = json.load(h)
            works(spec)
        except m.CrmError:
            new = dict(spec, blocks=[dict(b, **{k: objs.get(b[k], b[k]) if k == "object" else swap(b[k]) for k in ("sql", "object") if b.get(k)},
                                          **({"items": [dict(i, sql=swap(i["sql"])) if i.get("sql") else i for i in b["items"]]} if b.get("items") else {})) for b in spec["blocks"]])
            try:
                works(new)
                m.write_json(os.path.join(d, f), new)
                print("the '%s' view now uses the new names" % f[:-5])
            except m.CrmError as x:
                print("note: the '%s' view no longer works: %s" % (f[:-5], x))
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            print("note: the '%s' view can't be read" % f[:-5])


def cmd_view(a, c, m):
    d = os.path.join(c.root, "views")
    names = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []
    if not a.name:
        for n in names:
            with open(os.path.join(d, n + ".json"), encoding="utf-8-sig") as f:
                s = json.load(f)
            print("%s  %s%s" % (n, s.get("means") or s.get("title", ""), "  published: " + s["published"] if s.get("published") else ""))
        print("\nblock types:" if names else "no saved views yet. Block types:")
        for t, h in TYPES.items():
            print("  %-9s %s" % (t, h))
        print("queries can use :today, :me and anything given with --set")
        return
    p = a.name if a.name.endswith(".json") else os.path.join(d, a.name + ".json")
    if not os.path.isfile(p):
        raise m.CrmError("no view called '%s'.%s Saved: %s" % (a.name, m.close(a.name, names), ", ".join(names) or "none"))
    with open(p, encoding="utf-8-sig") as f:
        spec = json.load(f)
    params = {"today": c.today().isoformat(), "me": c.who}
    for x in a.set or []:
        k, _, v = x.partition("=")
        params[k] = c.one(v) if k == "record" else v
    blocks = build(c, m, spec, params)
    if a.check:
        return print("works: " + ", ".join("%s %s" % (b["type"], len(b["rows"]) if "rows" in b else "ok") for b in blocks))
    if a.json:
        return m.dump(blocks)
    title = spec.get("title", "View")
    if params.get("record"):
        title = c.title(params["record"])
    page = render(title, c.schema.get("name", "CRM"), c.schema.get("currency", "USD"), params["today"], m.datetime.now(c.tz).strftime("%Y-%m-%dT%H:%M:%S"), blocks)
    out = a.out or os.path.join(c.root, "out", re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.basename(p)[:-5]) + ".html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print("wrote " + out)


def look():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "crm_look.css"), encoding="utf-8") as f:
        return f.read()


def render(title, name, currency, today, now, blocks):
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    data = json.dumps({"title": title, "name": name, "currency": currency, "today": today, "now": now, "blocks": blocks}, ensure_ascii=False, default=str)
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return PAGE.replace("__LOOK__", look()).replace("__TITLE__", esc(title)).replace("__DATA__", data)


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
__LOOK__
body {
  font-size: 15px;
}
.in {
  max-width: 1240px;
  margin: 0 auto;
  padding: 34px 20px 64px;
}
header h1 {
  margin-bottom: 4px;
}
.asof::before {
  content: ", ";
}
#g {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 44px 56px;
  align-items: start;
}
section {
  grid-column: 1/-1;
}
section.half {
  grid-column: span 1;
}
.hd {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  margin-bottom: 12px;
}
.note {
  color: var(--dim);
  margin: -6px 0 14px;
  max-width: 70ch;
}
input {
  margin-left: auto;
  font-size: 14px;
  padding: 6px 11px;
  border: 1px solid var(--edge);
  border-radius: var(--r);
  background: var(--raise);
  width: 180px;
}
::placeholder {
  color: var(--dim);
  opacity: 1;
}
.ms {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 22px 28px;
}
.ms div {
  border-top: 2px solid var(--ink);
  padding-top: 9px;
}
.ms span {
  display: block;
  color: var(--dim);
  font-size: 14px;
}
.ms span.need {
  color: var(--hot);
}
.ms strong {
  display: block;
  font: 500 42px/1.1 var(--display);
  letter-spacing: -0.006em;
  margin-top: 2px;
}
.bd {
  display: flex;
  gap: 20px;
  overflow-x: auto;
  padding: 0 1px 6px;
}
.co {
  flex: 1 0 210px;
  min-width: 210px;
}
.co h3 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font: 500 19px/1.2 var(--display);
  margin: 0 0 10px;
  padding-top: 9px;
  border-top: 2px solid var(--ink);
}
.co h3 span {
  font: 14px var(--text);
  color: var(--dim);
}
.co h3 span:last-child:not(:first-child) {
  margin-left: auto;
}
.kc {
  display: block;
  width: 100%;
  text-align: left;
  background: var(--raise);
  border: 0;
  box-shadow: 0 0 0 1px var(--line);
  border-radius: var(--r);
  padding: 11px 13px;
  margin-bottom: 8px;
}
button.kc {
  cursor: pointer;
}
button.kc:hover {
  box-shadow: 0 0 0 1px var(--edge);
}
.kc b {
  display: block;
  font-weight: 550;
  overflow-wrap: anywhere;
}
.kc small {
  display: flex;
  gap: 8px;
  color: var(--dim);
  font-size: 14px;
  margin-top: 1px;
}
.kc small span:last-child:not(:first-child) {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.kc i {
  display: block;
  font-style: normal;
  font-size: 14px;
  margin-top: 5px;
}
.none {
  color: var(--dim);
  padding: 6px 0;
}
.tw {
  overflow: auto;
  max-height: 560px;
}
table {
  border-collapse: collapse;
  width: 100%;
}
th {
  position: sticky;
  top: 0;
  background: var(--bg);
  text-align: left;
  font-weight: 400;
  color: var(--dim);
  padding: 0;
  white-space: nowrap;
  border-bottom: 1px solid var(--edge);
}
th button {
  background: none;
  border: 0;
  padding: 6px 14px 8px 0;
  cursor: pointer;
}
th button:hover {
  color: var(--ink);
}
td {
  padding: 9px 14px 9px 0;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
  overflow-wrap: anywhere;
  min-width: 64px;
}
td.n,
th.n {
  text-align: right;
  padding-right: 28px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
td.n {
  overflow-wrap: normal;
}
th.n button {
  padding-right: 0;
}
td.d {
  white-space: nowrap;
}
tr[tabindex] {
  cursor: pointer;
}
tr[tabindex]:hover td {
  background: var(--sunk);
}
tr:last-child td {
  border-bottom: 0;
}
.br {
  display: grid;
  grid-template-columns: minmax(80px, max-content) 1fr;
  gap: 10px 14px;
  align-items: center;
}
.br > span {
  max-width: 200px;
  overflow-wrap: anywhere;
}
.br > div {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 22px;
}
.br em {
  display: block;
  height: 18px;
  background: var(--s1);
  border-radius: 0 4px 4px 0;
  min-width: 2px;
}
.br > div:hover em {
  filter: brightness(1.12);
}
.br u {
  text-decoration: none;
  color: var(--dim);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.lg {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  font-size: 14px;
  color: var(--dim);
  margin-bottom: 6px;
}
.lg i {
  display: inline-block;
  width: 14px;
  height: 2px;
  vertical-align: middle;
  margin-right: 6px;
}
.ln {
  position: relative;
}
svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}
svg text {
  fill: var(--dim);
  font-size: 13px;
}
.tip {
  position: absolute;
  pointer-events: none;
  background: var(--night);
  color: var(--bone);
  font-size: 13px;
  padding: 6px 10px;
  border-radius: var(--r);
  white-space: nowrap;
  top: 0;
  opacity: 0;
  z-index: 2;
}
details {
  margin-top: 12px;
  font-size: 14px;
}
summary {
  color: var(--dim);
  cursor: pointer;
}
.tl {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 560px;
  overflow-y: auto;
}
.tl li {
  display: grid;
  grid-template-columns: 64px 1fr;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid var(--line);
}
.tl time {
  color: var(--dim);
}
.tl b {
  font-weight: 550;
}
.tl p {
  margin: 2px 0 0;
  overflow-wrap: anywhere;
}
dl {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 18px 28px;
  margin: 0;
}
dt {
  color: var(--dim);
  font-size: 14px;
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
#toast {
  position: fixed;
  bottom: 24px;
  left: 50%;
  transform: translateX(-50%);
  padding: 12px 18px;
  border-radius: 11px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.15s;
  max-width: 90vw;
}
@media (max-width: 760px) {
  .in {
    padding: 24px 16px 40px;
  }
  #g {
    gap: 34px;
  }
  section.half {
    grid-column: 1/-1;
  }
  input {
    width: 100%;
    margin: 0;
  }
  .ms {
    grid-template-columns: 1fr 1fr;
  }
  .ms strong {
    font-size: 34px;
  }
}
@media print {
  input,
  details,
  #toast {
    display: none;
  }
  .tw,
  .tl {
    max-height: none;
  }
  .kc,
  .ms div {
    break-inside: avoid;
  }
}
</style></head><body><main><header class="band"><h1></h1><span class="by"></span><span class="by asof"></span></header><div class="in" id="g"></div></main><div id="toast" class="nite" role="status"></div>
<script type="application/json" id="data">__DATA__</script>
<script>
(function () {
  var D = JSON.parse(document.getElementById('data').textContent),
    G = document.getElementById('g');
  function el(t, c, x) {
    var e = document.createElement(t);
    if (c) e.className = c;
    if (x != null) e.textContent = x;
    return e;
  }
  function sv(t, a) {
    var e = document.createElementNS('http://www.w3.org/2000/svg', t);
    for (var k in a) e.setAttribute(k, a[k]);
    return e;
  }
  function cap(s) {
    s = String(s).replace(/_/g, ' ');
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  var ISO = /^\d{4}-\d\d-\d\d($|T)/;
  function day(v) {
    v = String(v);
    var d = v.length === 10 ? new Date(v + 'T12:00:00') : new Date(v);
    if (isNaN(d)) return v;
    return d.toLocaleDateString(undefined, {
      month: 'short',
      day: 'numeric',
      year: d.getFullYear() === new Date(D.today + 'T12:00:00').getFullYear() ? undefined : 'numeric',
    });
  }
  function num(v, o) {
    return Number(v).toLocaleString(undefined, o || { maximumFractionDigits: 2 });
  }
  function fmt(v, f, short) {
    if (v == null || v === '') return '';
    if (f === 'text') return String(v);
    if (f === 'date' || (!f && ISO.test(v))) return day(v);
    if (typeof v === 'string' && v[0] === '[') {
      try {
        return JSON.parse(v).join(', ');
      } catch (e) {}
    }
    if (isNaN(Number(v))) return String(v);
    var big = short && Math.abs(v) >= 10000;
    if (f === 'money')
      return num(v, {
        style: 'currency',
        currency: D.currency,
        maximumFractionDigits: big ? 1 : v % 1 ? 2 : 0,
        minimumFractionDigits: 0,
        notation: big ? 'compact' : 'standard',
      });
    if (f === 'percent') return num(v * 100, { maximumFractionDigits: 1 }) + '%';
    if (f === 'days') return num(v) + (Number(v) === 1 ? ' day' : ' days');
    return typeof v === 'number' ? num(v, big ? { notation: 'compact', maximumFractionDigits: 1 } : null) : String(v);
  }
  function ff(b, c) {
    return typeof b.format === 'string' ? (c === 'value' || c == null ? b.format : undefined) : b.format[c];
  }
  var tt;
  function toast(m) {
    var t = document.getElementById('toast');
    t.textContent = m;
    t.style.opacity = 1;
    clearTimeout(tt);
    tt = setTimeout(function () {
      t.style.opacity = 0;
    }, 2600);
  }
  function ask(id, name) {
    var s = 'Tell me about ' + name + ' (' + id + ')';
    function no() {
      toast('Ask Claude: ' + s);
    }
    try {
      navigator.clipboard.writeText(s).then(function () {
        toast('Copied. Paste it to Claude to open ' + name);
      }, no);
    } catch (e) {
      no();
    }
  }
  function table(b, rows) {
    var w = el('div', 'tw'),
      t = el('table'),
      h = el('tr'),
      idc = b.cols.indexOf('id'),
      show = b.cols
        .map(function (c, i) {
          return i;
        })
        .filter(function (i) {
          return i !== idc;
        }),
      sort = [-1, 1];
    var name = ['title', 'name']
      .map(function (k) {
        return b.cols.indexOf(k);
      })
      .filter(function (i) {
        return i >= 0;
      })[0];
    if (name == null) name = show[0];
    var isn = show.map(function (i) {
      return (
        rows.some(function (r) {
          return typeof r[i] === 'number';
        }) &&
        rows.every(function (r) {
          return r[i] == null || typeof r[i] === 'number';
        })
      );
    });
    var th = el('thead'),
      tb = el('tbody');
    show.forEach(function (i, k) {
      var c = el('th', isn[k] ? 'n' : ''),
        n = el('button', null, cap(b.cols[i]));
      n.type = 'button';
      n.onclick = function () {
        sort = [i, sort[0] === i ? -sort[1] : 1];
        Array.prototype.forEach.call(h.children, function (x) {
          x.removeAttribute('aria-sort');
        });
        c.setAttribute('aria-sort', sort[1] > 0 ? 'ascending' : 'descending');
        draw();
      };
      c.appendChild(n);
      h.appendChild(c);
    });
    th.appendChild(h);
    t.appendChild(th);
    t.appendChild(tb);
    w.appendChild(t);
    var q = '';
    function draw() {
      tb.textContent = '';
      var rs = rows.filter(function (r) {
        return (
          !q ||
          show.some(function (i) {
            return (
              String(r[i] == null ? '' : r[i])
                .toLowerCase()
                .indexOf(q) >= 0
            );
          })
        );
      });
      if (sort[0] >= 0)
        rs = rs.slice().sort(function (x, y) {
          var p = x[sort[0]],
            z = y[sort[0]];
          if (p == null) return 1;
          if (z == null) return -1;
          return (typeof p === 'number' && typeof z === 'number' ? p - z : String(p).localeCompare(String(z))) * sort[1];
        });
      rs.forEach(function (r) {
        var tr = el('tr');
        show.forEach(function (i, k) {
          tr.appendChild(el('td', isn[k] ? 'n' : ISO.test(r[i]) ? 'd' : '', fmt(r[i], ff(b, b.cols[i]))));
        });
        if (idc >= 0) {
          tr.tabIndex = 0;
          tr.title = 'Copy a question about this for Claude';
          tr.onclick = function () {
            ask(r[idc], r[name]);
          };
          tr.onkeydown = function (e) {
            if (e.key === 'Enter') tr.onclick();
          };
        }
        tb.appendChild(tr);
      });
      if (!rs.length) {
        var x = el('td', 'none', q ? 'No match' : 'Nothing here yet');
        x.colSpan = show.length;
        var y = el('tr');
        y.appendChild(x);
        tb.appendChild(y);
      }
    }
    draw();
    return {
      node: w,
      filter: function (s) {
        q = s.toLowerCase();
        draw();
      },
    };
  }
  function find(b, hd, fn) {
    if (b.rows.length < 8) return;
    var i = el('input');
    i.type = 'search';
    i.placeholder = 'Filter';
    i.setAttribute('aria-label', 'Filter ' + (b.title || ''));
    i.oninput = function () {
      fn(i.value);
    };
    hd.appendChild(i);
  }
  function asTable(b) {
    var d = el('details');
    d.appendChild(el('summary', null, 'Show as a table'));
    d.appendChild(table(b, b.rows).node);
    return d;
  }
  var R = {
    metrics: function (b, s) {
      var w = el('div', 'ms');
      b.items.forEach(function (i) {
        var d = el('div');
        d.appendChild(el('span', i.good === 'zero' && i.value > 0 ? 'need' : '', i.label));
        var v = el('strong', null, i.value == null ? 'n/a' : fmt(i.value, i.format, true));
        v.title = fmt(i.value, i.format);
        d.appendChild(v);
        w.appendChild(d);
      });
      s.appendChild(w);
    },
    board: function (b, s, hd) {
      var ix = {};
      b.cols.forEach(function (c, i) {
        ix[c] = i;
      });
      var w = el('div', 'bd');
      function draw(q) {
        w.textContent = '';
        q = (q || '').toLowerCase();
        b.order.forEach(function (k) {
          var rs = b.rows.filter(function (r) {
              return r[ix.column] === k && (!q || (r[ix.title] + ' ' + (r[ix.subtitle] || '')).toLowerCase().indexOf(q) >= 0);
            }),
            c = el('div', 'co'),
            h = el('h3', null, k == null ? 'None' : cap(k));
          h.appendChild(el('span', null, rs.length));
          var sum = rs.reduce(function (a, r) {
            return a + (Number(r[ix.value]) || 0);
          }, 0);
          if (sum) h.appendChild(el('span', null, fmt(sum, ff(b, 'value'), true)));
          c.appendChild(h);
          rs.forEach(function (r) {
            var x = el(ix.id != null ? 'button' : 'div', 'kc');
            x.appendChild(el('b', null, r[ix.title]));
            if (r[ix.subtitle] || r[ix.value] != null) {
              var m = el('small');
              m.appendChild(el('span', null, r[ix.subtitle] || ''));
              if (r[ix.value] != null) m.appendChild(el('span', null, fmt(r[ix.value], ff(b, 'value'))));
              x.appendChild(m);
            }
            if (r[ix.flag]) x.appendChild(el('i', 'need', cap(r[ix.flag])));
            if (ix.id != null) {
              x.type = 'button';
              x.title = 'Copy a question about this for Claude';
              x.onclick = function () {
                ask(r[ix.id], r[ix.title]);
              };
            }
            c.appendChild(x);
          });
          if (!rs.length) c.appendChild(el('div', 'none', 'Empty'));
          w.appendChild(c);
        });
      }
      draw();
      find(b, hd, draw);
      s.appendChild(w);
    },
    table: function (b, s, hd) {
      var t = table(b, b.rows);
      find(b, hd, t.filter);
      s.appendChild(t.node);
      if (b.more) s.appendChild(el('div', 'none', 'First ' + b.rows.length + ' rows'));
    },
    bar: function (b, s) {
      var l = b.cols.indexOf('label'),
        v = b.cols.indexOf('value'),
        mx = Math.max.apply(
          null,
          b.rows
            .map(function (r) {
              return Number(r[v]) || 0;
            })
            .concat(1e-9),
        ),
        w = el('div', 'br');
      if (!b.rows.length) return s.appendChild(el('div', 'none', 'Nothing here yet'));
      b.rows.forEach(function (r) {
        w.appendChild(el('span', null, r[l] == null ? 'not recorded' : fmt(r[l])));
        var d = el('div'),
          m = el('em'),
          n = Math.max(0, Number(r[v]) || 0);
        m.style.width = 'calc((100% - 90px) * ' + n / mx + ')';
        d.appendChild(m);
        d.appendChild(el('u', null, fmt(r[v] == null ? 0 : r[v], ff(b, 'value'), true)));
        d.title = (r[l] == null ? 'not recorded' : r[l]) + ': ' + fmt(r[v] == null ? 0 : r[v], ff(b, 'value'));
        w.appendChild(d);
      });
      s.appendChild(w);
    },
    line: function (b, s) {
      var rows = b.rows,
        ns = b.cols.length - 1;
      if (rows.length < 2) {
        s.appendChild(el('div', 'none', 'Needs at least two points'));
        return;
      }
      var col = ['var(--s1)', 'var(--s2)', 'var(--s3)'],
        W = b.half ? 560 : 1160,
        H = 240,
        L = 58,
        Rr = 16,
        T = 12,
        B = 28,
        vs = [];
      rows.forEach(function (r) {
        for (var k = 1; k <= ns; k++) if (r[k] != null) vs.push(Number(r[k]));
      });
      var hi = Math.max.apply(null, vs.concat(0)),
        lo = Math.min.apply(null, vs.concat(0)),
        sp = hi - lo || 1,
        st = Math.pow(10, Math.floor(Math.log10(sp / 4)));
      [1, 2, 5, 10].some(function (k) {
        if (sp / (st * k) <= 5) {
          st *= k;
          return true;
        }
      });
      hi = Math.ceil(hi / st) * st || st;
      lo = Math.floor(lo / st) * st;
      var X = function (i) {
          return L + (i * (W - L - Rr)) / (rows.length - 1);
        },
        Y = function (v) {
          return T + ((hi - v) * (H - T - B)) / (hi - lo);
        },
        f = function (k) {
          return ff(b, b.cols[k]) || (typeof b.format === 'string' ? b.format : undefined);
        };
      if (ns > 1) {
        var lg = el('div', 'lg');
        for (var k = 1; k <= ns; k++) {
          var a = el('span'),
            z = el('i');
          z.style.background = col[k - 1];
          a.appendChild(z);
          a.appendChild(document.createTextNode(cap(b.cols[k])));
          lg.appendChild(a);
        }
        s.appendChild(lg);
      }
      var w = el('div', 'ln'),
        g = sv('svg', {
          viewBox: '0 0 ' + W + ' ' + H,
          role: 'img',
          'aria-label': (b.title || 'Line chart') + '. The table below holds the values.',
        });
      for (var v = lo; v <= hi + st / 2; v += st) {
        g.appendChild(sv('line', { x1: L, x2: W - Rr, y1: Y(v), y2: Y(v), stroke: 'var(--line)' }));
        var t = sv('text', { x: L - 10, y: Y(v) + 4, 'text-anchor': 'end' });
        t.textContent = fmt(Number(v.toFixed(6)), f(1), true);
        g.appendChild(t);
      }
      var ev = Math.max(1, Math.ceil(rows.length / (b.half ? 5 : 9)));
      rows.forEach(function (r, i) {
        if ((i % ev && i !== rows.length - 1) || (i !== rows.length - 1 && rows.length - 1 - i < ev * 0.6)) return;
        var t = sv('text', { x: X(i), y: H - 6, 'text-anchor': i === rows.length - 1 ? 'end' : i ? 'middle' : 'start' });
        t.textContent = fmt(r[0]);
        g.appendChild(t);
      });
      for (k = 1; k <= ns; k++) {
        var p = '',
          on = false;
        rows.forEach(function (r, i) {
          if (r[k] == null) {
            on = false;
            return;
          }
          p += (on ? 'L' : 'M') + X(i) + ' ' + Y(r[k]);
          on = true;
        });
        g.appendChild(
          sv('path', { d: p, fill: 'none', stroke: col[k - 1], 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }),
        );
      }
      var cr = sv('line', { y1: T, y2: H - B, stroke: 'var(--dim)', opacity: 0 }),
        ds = [];
      g.appendChild(cr);
      for (k = 1; k <= ns; k++) {
        var c = sv('circle', { r: 4.5, fill: col[k - 1], stroke: 'var(--bg)', 'stroke-width': 2, opacity: 0 });
        ds.push(c);
        g.appendChild(c);
      }
      var tip = el('div', 'tip');
      w.appendChild(g);
      w.appendChild(tip);
      w.onpointermove = function (e) {
        var q = g.getBoundingClientRect(),
          i = Math.round((((e.clientX - q.left) / q.width) * W - L) / ((W - L - Rr) / (rows.length - 1)));
        i = Math.max(0, Math.min(rows.length - 1, i));
        var r = rows[i];
        cr.setAttribute('x1', X(i));
        cr.setAttribute('x2', X(i));
        cr.setAttribute('opacity', 0.5);
        ds.forEach(function (c, k) {
          var y = r[k + 1];
          c.setAttribute('opacity', y == null ? 0 : 1);
          if (y != null) {
            c.setAttribute('cx', X(i));
            c.setAttribute('cy', Y(y));
          }
        });
        tip.textContent =
          fmt(r[0]) +
          ': ' +
          b.cols
            .slice(1)
            .map(function (n, k) {
              return (ns > 1 ? n.replace(/_/g, ' ') + ' ' : '') + (r[k + 1] == null ? 'none' : fmt(r[k + 1], f(k + 1)));
            })
            .join(', ');
        tip.style.opacity = 1;
        var px = (X(i) / W) * q.width,
          tw = tip.offsetWidth;
        tip.style.left = Math.max(0, Math.min(q.width - tw, px + (px > q.width / 2 ? -tw - 10 : 10))) + 'px';
      };
      w.onpointerleave = function () {
        tip.style.opacity = 0;
        cr.setAttribute('opacity', 0);
        ds.forEach(function (c) {
          c.setAttribute('opacity', 0);
        });
      };
      s.appendChild(w);
      s.appendChild(asTable(b));
    },
    timeline: function (b, s) {
      var ix = {};
      b.cols.forEach(function (c, i) {
        ix[c] = i;
      });
      var u = el('ul', 'tl');
      b.rows.forEach(function (r) {
        var l = el('li');
        l.appendChild(el('time', null, fmt(r[ix.at])));
        var d = el('div');
        d.appendChild(el('b', null, cap(r[ix.title])));
        if (ix.text != null && r[ix.text]) d.appendChild(el('p', null, r[ix.text]));
        l.appendChild(d);
        u.appendChild(l);
      });
      if (!b.rows.length) u.appendChild(el('div', 'none', 'Nothing here yet'));
      s.appendChild(u);
    },
    record: function (b, s) {
      var d = el('dl');
      b.fields.forEach(function (f) {
        var x = el('div'),
          t = el('dt', null, cap(f[0]));
        if (f[3]) t.title = f[3];
        x.appendChild(t);
        x.appendChild(el('dd', null, fmt(f[1], f[2] || undefined)));
        d.appendChild(x);
      });
      s.appendChild(d);
    },
    text: function (b, s) {
      s.appendChild(el('div', null, b.text));
    },
  };
  document.querySelector('h1').textContent = D.title;
  var by = document.querySelector('.by');
  by.textContent = D.name;
  document.querySelector('.asof').textContent =
    'as of ' + new Date(D.now).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  D.blocks.forEach(function (b) {
    var s = el('section', (b.half ? 'half ' : '') + '');
    if (b.type !== 'metrics') {
      var hd = el('div', 'hd');
      if (b.title) hd.appendChild(el('h2', null, b.title));
      s.appendChild(hd);
      if (b.note) s.appendChild(el('p', 'note', b.note));
      R[b.type](b, s, hd);
      if (!hd.children.length) hd.remove();
    } else R.metrics(b, s);
    G.appendChild(s);
  });
})();
</script></body></html>
"""
