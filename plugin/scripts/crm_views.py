"""Views for Horseman CRM: a view is a short JSON spec of blocks, each one SQL query.

Rendering makes one self-contained HTML file: no network, no libraries, no build.
Everything from the CRM is put on the page as text, never as markup.
Standard library only.
"""
import collections, json, os, re, sys
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

TYPES = {
    "metrics": "items: [{label, sql (one number), format, good_when}]",
    "board": "sql with columns: id, column, title, and optionally value, subtitle, flag",
    "table": "sql with any columns; an id column makes rows clickable and is hidden; mark: a column drawn as a warning under the title",
    "bar": "sql with columns: label, value; left_out: sql with n, label, value for what the chart does not hold",
    "line": "sql with columns: x, then one to three number columns",
    "timeline": "sql with columns: at, title, text; group: a column to group by, with a count and the sum of value",
    "record": "record: a parameter such as :record; shows its fields",
    "text": "text: a short note",
    "paper": "paper: quote or receipt, and record: a parameter such as :record. A page to print or send, on its own in a view",
}
SIGNS = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "INR": "₹", "CAD": "CA$", "AUD": "A$"}
EACH = 5  # rows drawn from each group; the count and the sum are of all of them
FORMATS = {"number", "money", "percent", "days", "date", "text"}


def many(w):
    w = w.replace("_", " ")
    return w[:-1] + "ies" if re.search("[^aeiou]y$", w) else w + "es" if re.search("(s|x|z|ch|sh)$", w) else w + "s"


def plural(c, n):
    return c.objects[n].get("plural") or many(n)


def cap(w):
    return w[:1].upper() + w[1:]


q = lambda n: '"%s"' % n
lit = lambda v: "'%s'" % str(v).replace("'", "''")


def fields(c, n, *types):
    return [f for f, d in c.objects[n]["fields"].items() if d["type"] in types and not d.get("many")]


def sign(c):
    k = str(c.schema.get("currency") or "USD").upper()
    return SIGNS.get(k, k + " ")


def is_money(c, n):
    return c.objects[n]["fields"][c.objects[n]["value"]]["type"] == "money" if c.objects[n].get("value") else False


def ledger(c):
    """Objects that record money on a day, such as gifts or payments: (object, amount, date, whose)."""
    out = []
    for n, o in c.objects.items():
        amount, day, who = [o["value"]] if is_money(c, n) else fields(c, n, "money"), fields(c, n, "date", "datetime"), fields(c, n, "link")
        if not c.stage_of[n] and amount and day and who and not any(d["type"] in ("email", "phone", "domain") for d in o["fields"].values()):
            out.append((n, amount[0], day[0], who[0]))
    return out


def quiet_sql(c, n, t="t"):
    """Days without a touch, and the limit for it."""
    s, o = c.stage_of[n], c.objects[n]
    since = "coalesce(%s.%s,'')," % (t, q(s + "_since")) if s else ""
    days = "CAST(julianday(:today) - julianday(substr(max(coalesce(%s.last_activity_at,''), %s %s.created_at),1,10)) AS INTEGER)" % (t, since, t)
    if not s:
        return days, str(o.get("stale_days") or 9999)
    return days, "CASE %s.%s %s END" % (t, q(s), " ".join("WHEN %s THEN %d" % (lit(x["name"]), x.get("stale_days") or o.get("stale_days") or 9999) for x in o["fields"][s]["options"]))


ABOUT = "(SELECT group_concat(r.title, ', ') FROM task_on x JOIN records r ON r.id=x.record_id WHERE x.task_id=t.id)"
WITH = "a.kind || coalesce(' with ' || (SELECT group_concat(r.title, ', ') FROM activity_on y JOIN records r ON r.id=y.record_id WHERE y.activity_id=a.id%s), '')"
STATE = "CASE WHEN t.done_at IS NULL THEN 'open' ELSE 'done' END AS state"
QUIET = "CASE WHEN CAST(julianday(:today)"  # how the flag on a board of ours begins
# what was imported without a date is stamped with the moment of the import, down to the microsecond; that is not when it happened
WHEN = "CASE WHEN a.source LIKE 'import:%' AND length(a.at)=27 AND substr(a.at,21,6)<>'000000' THEN NULL ELSE a.at END"


def alone_sql(c, of):
    """Who among these records, and the people they link to, asked not to be contacted: 'do not contact Dana', or NULL. As left_alone in crm.py."""
    asked = ["SELECT id FROM %s WHERE do_not_contact=1" % q(n) for n, o in c.objects.items() if o["fields"].get("do_not_contact", {}).get("type") == "bool"]
    return "(SELECT 'do not contact ' || group_concat(r.title, ', ') FROM (SELECT id FROM records WHERE id IN (%s) UNION SELECT to_id FROM links WHERE from_id IN (%s)) y CROSS JOIN records r ON r.id=y.id WHERE y.id IN (%s))" % (
        of, of, " UNION ALL ".join(asked)) if asked else "NULL"


def marked(c, of):
    """A last column for a table, and the setting that draws it under the title. Nothing when nobody can be marked."""
    x = alone_sql(c, of)
    return (", %s AS do_not_contact" % x, {"mark": "do_not_contact"}) if x != "NULL" else ("", {})


def heed(c, spec):
    """Marks who asked not to be contacted on our own tables of tasks and boards, as the page is made. It is not kept in the saved view:
    so overviews saved by every version have it, and none breaks when the design drops the field. Queries that aren't ours, word for word, are left as they are."""
    (also, mark), blocks = marked(c, "SELECT record_id FROM task_on WHERE task_id=t.id"), []
    for b in spec["blocks"]:
        x = b.get("sql") if isinstance(b, dict) else None
        if mark and isinstance(x, str):
            ours = next((y for y in (ABOUT + ' AS "about"', STATE) if y in x), None)
            if b.get("type") == "table" and "mark" not in b and ours:
                b = dict(b, sql=x.replace(ours, ours + also, 1), **mark)
            elif b.get("type") == "board" and QUIET in x and re.search(r'FROM "\w+" t WHERE', x):
                who = alone_sql(c, "t.id")
                b = dict(b, sql=x.replace(QUIET, "CASE WHEN %s IS NOT NULL THEN %s WHEN %s" % (who, who, QUIET[10:]), 1))
        blocks.append(b)
    return dict(spec, blocks=blocks)


def keeps_moving(n, day, t):
    """How often a date was put off."""
    return "(SELECT count(*) FROM changes x WHERE x.record_id=%s.id AND x.field=%s AND x.new > x.old)" % (t, lit(day))


def starter_views(c):
    """A useful first set, drawn from whatever this business's schema turns out to be."""
    out, blocks, items, m = {}, [], [], sys.modules[type(c).__module__]
    for n in [n for n in c.objects if c.stage_of[n]]:
        o, s = c.objects[n], c.stage_of[n]
        v, names = o.get("value"), plural(c, n)
        items.append({"label": "Open %s" % names, "sql": "SELECT count(*) FROM %s WHERE %s='open'" % (q(n), q(s + "_kind"))})
        if v:
            f = "money" if is_money(c, n) else "number"
            items.append({"label": "Open value", "format": f, "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE %s='open'" % (q(v), q(n), q(s + "_kind"))})
            items.append({"label": "Won, last 90 days", "format": f, "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE %s='won' AND %s >= date(:today,'-90 day')" % (q(v), q(n), q(s + "_kind"), q(s + "_since"))})
        link = next(iter(fields(c, n, "link")), None)
        sub = "(SELECT title FROM records WHERE id=t.%s)" % q(link) if link else "NULL"
        quiet, lim = quiet_sql(c, n)
        flags, day = ["WHEN %s > %s THEN 'quiet ' || %s || ' days'" % (quiet, lim, quiet)], m.when_field(c, n)
        if day:
            flags.append("WHEN {0} > 1 THEN '{1} moved ' || {0} || ' times'".format(keeps_moving(n, day, "t"), day.replace("_", " ")))
        blocks.append({"type": "board", "title": "%s by %s" % (cap(names), s.replace("_", " ")), "object": n, "format": {"value": "money"} if is_money(c, n) else {},
                       "sql": "SELECT t.id, t.%s AS \"column\", t.%s AS title, %s AS value, %s AS subtitle, CASE %s END AS flag FROM %s t WHERE t.%s='open' ORDER BY value DESC" % (
                           q(s), q(o["title"]), "t." + q(v) if v else "NULL", sub, " ".join(flags), q(n), q(s + "_kind"))})
    for n, amount, day, who in ledger(c)[:2]:
        names = cap(plural(c, n))
        items.append({"label": "%s, last 90 days" % names, "format": "money", "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE %s BETWEEN date(:today,'-90 day') AND date(:today,'+1 day')" % (q(amount), q(n), q(day))})
        items.append({"label": "%s this year" % names, "format": "money", "sql": "SELECT coalesce(sum(%s),0) FROM %s WHERE substr(%s,1,4)=substr(:today,1,4)" % (q(amount), q(n), q(day))})
        blocks.append({"type": "bar", "title": "%s by month" % names, "width": "half", "format": "money",
                       "sql": "WITH RECURSIVE m(d) AS (SELECT date(:today,'start of month','-11 month') UNION ALL SELECT date(d,'+1 month') FROM m WHERE d < date(:today,'start of month')) SELECT substr(m.d,1,7) AS label, coalesce(sum(g.%s),0) AS value FROM m LEFT JOIN %s g ON substr(g.%s,1,7)=substr(m.d,1,7) GROUP BY m.d ORDER BY m.d" % (q(amount), q(n), q(day))})
        blocks.append({"type": "table", "title": "Latest %s" % names.lower(), "width": "half", "format": {"amount": "money"},
                       "sql": "SELECT g.id, substr(g.%s,1,10) AS date, (SELECT title FROM records WHERE id=g.%s) AS \"from\", g.%s AS amount FROM %s g ORDER BY g.%s DESC LIMIT 12" % (q(day), q(who), q(amount), q(n), q(day))})
    for n, o in c.objects.items():
        if o.get("stale_days") and not c.stage_of[n]:
            blocks.append(quiet_block(c, n))
    items = items[:5] + [{"label": "Overdue tasks", "good_when": "zero", "sql": "SELECT count(*) FROM tasks WHERE done_at IS NULL AND due < :today"}]
    blocks.insert(0, {"type": "metrics", "items": items})
    blocks.append({"type": "table", "title": "Next up", "width": "half", "sql": "SELECT t.due, t.title, %s AS \"about\", t.owner FROM tasks t WHERE t.done_at IS NULL ORDER BY t.due IS NULL, t.due LIMIT 15" % ABOUT})
    blocks.append({"type": "timeline", "title": "Latest", "width": "half", "sql": "SELECT %s AS at, %s AS title, a.text FROM activities a ORDER BY 1 DESC LIMIT 12" % (WHEN, WITH % "")})
    out["overview"] = {"title": "Overview", "means": "Everything open, what is next, what just happened", "blocks": blocks}

    def each(pick):  # a column that lives in another place for each kind of record
        parts = ["WHEN %s THEN (SELECT %s FROM %s z WHERE z.id=r.id)" % (lit(n), "z." + q(f), q(n)) for n in c.objects for f in [pick(n)] if f]
        return "CASE r.object %s END" % " ".join(parts) if parts else None
    led = {n: (a, d) for n, a, d, _ in ledger(c)}
    cols = [("stage", each(lambda n: c.stage_of[n])), ("value", each(lambda n: led[n][0] if n in led else c.objects[n]["value"] if is_money(c, n) else None)),
            ("date", each(lambda n: led[n][1] if n in led else m.when_field(c, n) if c.stage_of[n] else None))]
    extra = "".join(", %s AS %s" % (x, k) for k, x in cols if x)
    out["record"] = {"title": "Record", "means": "One record in full. Needs --set record=<ref>", "blocks": [
        {"type": "record", "record": ":record"},
        {"type": "table", "title": "Connected", "format": {"value": "money"} if cols[1][1] else {},
         "sql": "SELECT r.id, replace(r.object,'_',' ') AS what, r.title%s FROM records r WHERE r.id IN (SELECT to_id FROM links WHERE from_id=:record UNION SELECT from_id FROM links WHERE to_id=:record) ORDER BY r.object, r.title" % extra},
        {"type": "table", "title": "Tasks", "sql": "SELECT t.due, t.title, t.owner, " + STATE + " FROM tasks t JOIN task_on x ON x.task_id=t.id WHERE x.record_id=:record ORDER BY t.done_at IS NOT NULL, t.due"},
        {"type": "timeline", "title": "History", "sql": "SELECT DISTINCT %s AS at, %s AS title, a.text FROM activities a JOIN activity_on x ON x.activity_id=a.id WHERE x.record_id=:record OR x.record_id IN (SELECT to_id FROM links WHERE from_id=:record UNION SELECT from_id FROM links WHERE to_id=:record) UNION ALL SELECT at, replace(field,'_',' ') || ' changed', coalesce(old,'nothing') || ' to ' || coalesce(new,'nothing') FROM changes WHERE record_id=:record AND old IS NOT NULL AND field NOT IN (SELECT field FROM links) ORDER BY 1 DESC LIMIT 60" % (WHEN, WITH % " AND y.record_id<>:record")}]}
    return out


def quiet_block(c, n, width="full"):
    days, lim = quiet_sql(c, n)
    alone = " AND coalesce(t.do_not_contact,0)=0" if "do_not_contact" in c.objects[n]["fields"] else ""
    return {"type": "table", "title": "%s you have not been in touch with" % cap(plural(c, n)), "width": width, "format": {"silent_for": "days"},
            "sql": "SELECT t.id, t.%s AS name, %s AS silent_for, substr(t.last_activity_at,1,10) AS last_touch FROM %s t WHERE %s > %s%s ORDER BY 3 DESC LIMIT 12" % (q(c.objects[n]["title"]), days, q(n), days, lim, alone)}


def ready_views(c, m):
    """Views that need no file: they are worked out from the design each time, so they always fit it. --save makes one a file to change."""
    out, name = {}, lambda col: "CASE %s %s ELSE coalesce(%s,'nobody') END" % (col, " ".join("WHEN %s THEN %s" % (lit(i), lit(p.get("name") or i)) for i, p in c.people.items()), col) if c.people else "coalesce(%s,'nobody')" % col
    staged = sorted((n for n in c.objects if c.stage_of[n]), key=lambda n: not is_money(c, n))
    ours, mark = marked(c, "d.id")
    back = "date(:today,'-' || :days || ' day')"
    for n in staged:
        o, s, v, who, day = c.objects[n], c.stage_of[n], c.objects[n].get("value"), m.person_field(c, n), m.when_field(c, n)
        if not who:
            continue
        kind, since, names, cash = q(s + "_kind"), q(s + "_since"), plural(c, n), "money" if is_money(c, n) else "number"
        worth = "coalesce(sum(%s),0)" % q(v) if v else "count(*)"
        closed = "%s IN ('won','lost') AND %s >= %s" % (kind, since, back)
        items = [{"label": "Open %s" % names, "format": cash, "sql": "SELECT %s FROM %s WHERE %s='open'" % (worth, q(n), kind)},
                 {"label": "Won, last {days} days", "format": cash, "sql": "SELECT %s FROM %s WHERE %s='won' AND %s >= %s" % (worth, q(n), kind, since, back)},
                 {"label": "Win rate, last {days} days", "format": "percent", "sql": "SELECT avg(%s='won') FROM %s WHERE %s" % (kind, q(n), closed)}]
        if day:
            items.append({"label": "%s has passed" % cap(day.replace("_", " ")), "good_when": "zero", "sql": "SELECT count(*) FROM %s WHERE %s='open' AND %s < :today" % (q(n), kind, q(day))})
        items.append({"label": "No next step", "good_when": "zero", "sql": "SELECT count(*) FROM %s d WHERE %s='open' AND NOT EXISTS (SELECT 1 FROM task_on x JOIN tasks k ON k.id=x.task_id WHERE x.record_id=d.id AND k.done_at IS NULL)" % (q(n), kind)})
        of = lambda what, cond: "(SELECT %s FROM %s WHERE coalesce(%s,'')=w.id AND %s)" % (what, q(n), q(who), cond)
        won, lost = of("count(*)", "%s='won' AND %s >= %s" % (kind, since, back)), of("count(*)", "%s='lost' AND %s >= %s" % (kind, since, back))
        table = ["(CASE w.id WHEN '' THEN 'nobody' ELSE %s END) AS who" % name("w.id"), "%s AS open" % of("count(*)", kind + "='open'")]
        table += ["%s AS open_value" % of(worth, kind + "='open'"), "%s AS won_value" % of(worth, "%s='won' AND %s >= %s" % (kind, since, back))] if v else []
        table += ["%s AS won" % won, "%s AS lost" % lost, "%s*1.0/nullif(%s+%s,0) AS win_rate" % (won, won, lost), "(SELECT count(*) FROM activities a WHERE a.by=w.id AND a.at >= %s) AS logged" % back,
                  "(SELECT count(*) FROM tasks k WHERE k.owner=w.id AND k.done_at IS NULL AND k.due < :today) AS overdue_tasks"]
        ids = " UNION ".join(["SELECT %s AS id" % lit(i) for i in c.people] + ["SELECT DISTINCT coalesce(%s,'') AS id FROM %s WHERE %s='open' OR %s >= %s" % (q(who), q(n), kind, since, back)])
        blocks = [{"type": "metrics", "items": items},
                  {"type": "table", "title": "Person by person", "note": "Won, lost and logged count the last {days} days.", "bar": "open_value" if v else "open", "format": {"open_value": cash, "won_value": cash, "win_rate": "percent"},
                   "sql": "SELECT %s FROM (%s) w ORDER BY %d DESC" % (", ".join(table), ids, 3 if v else 2)}]
        if day:
            year, called = "date(:today,'start of month','+12 month')", day.replace("_", " ")
            blocks.append({"type": "bar", "title": "Expected by month", "width": "half", "format": cash, "sql": "SELECT substr(%s,1,7) AS label, %s AS value FROM %s WHERE %s='open' AND %s >= :today AND %s < %s GROUP BY 1 ORDER BY 1" % (q(day), worth, q(n), kind, q(day), q(day), year),
                           "left_out": " UNION ALL ".join("SELECT count(*) AS n, %s AS label, %s AS value FROM %s WHERE %s='open' AND %s %s" % (lit(t), worth if v else "NULL", q(n), kind, q(day), cond) for t, cond in (
                               ("whose %s has passed" % called, "< :today"), ("with no %s" % called, "IS NULL"), ("with a later %s" % called, ">= " + year)))})
        need = [f for x in o["fields"][s]["options"] if x["kind"] == "lost" for f in m.as_list(x.get("needs"))]
        why = next((f for f in need + [f for f in o["fields"] if re.search("lost|reason|because", f)] if o["fields"][f]["type"] in ("choice", "text") and not o["fields"][f].get("many")), None)
        if why:
            blocks.append({"type": "bar", "title": "Why we lost, last {days} days", "width": "half", "sql": "SELECT %s AS label, count(*) AS value FROM %s WHERE %s='lost' AND %s >= %s GROUP BY 1 ORDER BY 2 DESC LIMIT 8" % (q(why), q(n), kind, since, back)})
        if day:
            blocks.append({"type": "table", "title": "%s that keeps moving" % cap(day.replace("_", " ")), "format": {"value": cash}, **mark,
                           "sql": "SELECT d.id, d.%s AS title, %s AS who, count(*) AS moved, (SELECT f.new FROM changes f WHERE f.record_id=d.id AND f.field=%s AND f.new IS NOT NULL ORDER BY f.at, f.rowid LIMIT 1) AS first_set_for, d.%s AS now%s%s FROM changes x JOIN %s d ON d.id=x.record_id WHERE x.field=%s AND x.new > x.old AND d.%s='open' GROUP BY d.id ORDER BY count(*) DESC, d.%s LIMIT 12" % (
                               q(o["title"]), name("d." + q(who)), lit(day), q(day), ", d.%s AS value" % q(v) if v else "", ours, q(n), lit(day), kind, q(day))})
        blocks.append({"type": "timeline", "title": "What moved this week", "group": "went", "format": {"value": cash}, "limit": 100000, "sql": went(c, n, s, v, name("d." + q(who)), "date(:today,'-7 day')")})
        k = "manager" if "manager" not in out else "manager-" + n
        out[k] = {"title": "The team" if k == "manager" else "The team: " + names, "means": "%s by person, win rates, why we lose, dates that move, what moved this week. --set days=30 for another period" % cap(names), "set": {"days": "90"}, "blocks": blocks}

    # one person's week. Alone in the CRM, everything is theirs
    only = lambda col: "%s=:me" % col if len(c.people) > 1 else "1=1"
    items = [{"label": "To do in 7 days", "sql": "SELECT count(*) FROM tasks t WHERE done_at IS NULL AND due BETWEEN :today AND date(:today,'+7 day') AND " + only("t.owner")},
             {"label": "Overdue", "good_when": "zero", "sql": "SELECT count(*) FROM tasks t WHERE done_at IS NULL AND due < :today AND " + only("t.owner")}]
    blocks = [{"type": "table", "title": "To do", "width": "half", "sql": "SELECT t.due, t.title, %s AS \"about\" FROM tasks t WHERE t.done_at IS NULL AND t.due <= date(:today,'+7 day') AND %s ORDER BY t.due LIMIT 30" % (ABOUT, only("t.owner"))}]
    logs = []
    for n in staged[:2]:
        o, s, v, who, day = c.objects[n], c.stage_of[n], c.objects[n].get("value"), m.person_field(c, n), m.when_field(c, n)
        if not who and len(c.people) > 1:
            continue
        mine, kind, cash = only("d." + q(who)) if who else "1=1", "d." + q(s + "_kind"), "money" if is_money(c, n) else "number"
        if v:
            goal = m.target(c, "month", [n], c.who if len(c.people) > 1 else None)[0]
            items += [{"label": "Open %s" % plural(c, n), "format": cash, "sql": "SELECT coalesce(sum(d.%s),0) FROM %s d WHERE %s='open' AND %s" % (q(v), q(n), kind, mine)},
                      {"label": "Won this month" + (", of %s%s" % (sign(c) if is_money(c, n) else "", c.show({"type": "money"}, goal)) if goal else ""), "format": cash, "sql": "SELECT coalesce(sum(d.%s),0) FROM %s d WHERE %s='won' AND d.%s >= CASE length(d.%s) WHEN 10 THEN date(:today,'start of month') ELSE :month_began END AND %s" % (q(v), q(n), kind, q(s + "_since"), q(s + "_since"), mine)}]
        (quiet, lim), alone = quiet_sql(c, n, "d"), alone_sql(c, "d.id")
        ask = " AND %s IS NULL" % alone if ours else ""  # nobody is told to chase someone who asked to be left alone
        flags = (["WHEN d.%s < :today THEN '%s has passed'" % (q(day), day.replace("_", " ")), "WHEN d.%s <= date(:today,'+7 day') THEN '%s this week'" % (q(day), day.replace("_", " "))] if day else []) + [
            "WHEN %s > %s%s THEN 'quiet ' || %s || ' days'" % (quiet, lim, ask, quiet), "WHEN NOT EXISTS (SELECT 1 FROM task_on x JOIN tasks k ON k.id=x.task_id WHERE x.record_id=d.id AND k.done_at IS NULL)" + ask + " THEN 'no next step'"]
        blocks.append({"type": "table", "title": "%s to look at" % cap(plural(c, n)), "width": "half", "format": {"value": cash}, **mark,
                       "sql": "SELECT * FROM (SELECT d.id, d.%s AS title%s, CASE %s END AS why%s FROM %s d WHERE %s='open' AND %s) WHERE why IS NOT NULL ORDER BY %s LIMIT 15" % (
                           q(o["title"]), ", d.%s AS value" % q(v) if v else "", " ".join(flags), ours, q(n), kind, mine, "value DESC" if v else "title")})
        logs.append("SELECT * FROM (%s)" % moved(c, n, s, v, "x.at >= date(:today,'-7 day') AND " + mine))
    if not staged:
        blocks += [quiet_block(c, n, "half") for n, o in c.objects.items() if o.get("stale_days")][:1]
    logs.append("SELECT * FROM (SELECT %s AS at, %s AS title, a.text FROM activities a WHERE a.at >= date(:today,'-7 day') AND %s)" % (WHEN, WITH % "", only("a.by")))
    blocks.append({"type": "timeline", "title": "The last seven days", "sql": " UNION ALL ".join(logs) + " ORDER BY 1 DESC LIMIT 40"})
    out["week"] = {"title": "My week" if len(c.people) < 2 or not c.who else "%s\u2019s week" % str(c.people[c.who].get("name") or c.who).split(" ")[0], "means": "One person's week: what is due, what needs a look, what they did. --as says whose", "blocks": [{"type": "metrics", "items": items[:6]}] + blocks}
    out["quote"] = {"title": "Quote", "means": "A quote to print or send, from one record and its lines. Needs --set record=<ref>", "blocks": [{"type": "paper", "paper": "quote", "record": ":record"}]}
    out["receipt"] = {"title": "Receipt", "means": "A receipt for a payment or a gift. Needs --set record=<ref>", "blocks": [{"type": "paper", "paper": "receipt", "record": ":record"}]}
    return out


def moved(c, n, s, v, cond):
    """What changed stage or came in, as rows for a timeline."""
    text = "CASE WHEN x.old IS NULL THEN 'New, ' || x.new ELSE upper(substr(x.old,1,1)) || substr(x.old,2) || ' to ' || x.new END" + worth_text(c, n, v)
    return "SELECT x.at AS at, d.%s AS title, %s AS text FROM changes x JOIN %s d ON d.id=x.record_id WHERE x.field=%s AND x.new IS NOT NULL AND coalesce(x.source,'') NOT LIKE 'import:%%' AND %s ORDER BY 1 DESC LIMIT 40" % (q(c.objects[n]["title"]), text, q(n), lit(s), cond)


def worth_text(c, n, v):
    return " || CASE WHEN d.{0} IS NULL THEN '' ELSE ', ' || {1} || printf('%,d', CAST(round(d.{0}) AS INTEGER)) END".format(q(v), lit(sign(c) if is_money(c, n) else "")) if v else ""


def went(c, n, s, v, who, since):
    """Where each record ended up since a day, against where it was: once per record, however often it moved. Biggest first."""
    stages = c.objects[n]["fields"][s]["options"]
    place = lambda col: "CASE %s %s END" % (col, " ".join("WHEN %s THEN %d" % (lit(z), i) for i, x in enumerate(stages) for z in [x["name"]] + ([x["was"]] if isinstance(x.get("was"), str) else list(x.get("was") or []))))
    ours = "field=%s AND new IS NOT NULL AND at >= %s AND coalesce(source,'') NOT LIKE 'import:%%'" % (lit(s), since)
    text = "CASE WHEN d.was IS NULL AND d.kind<>'open' THEN 'New, ' || d.now WHEN d.was IS NULL OR d.was=d.now THEN upper(substr(d.now,1,1)) || substr(d.now,2) ELSE upper(substr(d.was,1,1)) || substr(d.was,2) || ' to ' || d.now END" + worth_text(c, n, "value" if v else None) + " || ', ' || d.who"
    return ("SELECT at, title, %s AS text, value, CASE WHEN kind='won' THEN 'Won' WHEN kind='lost' THEN 'Lost' WHEN was IS NULL THEN 'New' WHEN %s < %s THEN 'Moved forward' WHEN %s > %s THEN 'Moved back' ELSE 'Changed stage' END AS went"
            " FROM (SELECT d.id, d.%s AS title, %s AS value, %s AS who, d.%s AS now, d.%s AS kind, (SELECT max(at) FROM changes WHERE record_id=d.id AND %s) AS at, (SELECT old FROM changes WHERE record_id=d.id AND %s ORDER BY at, rowid LIMIT 1) AS was"
            " FROM %s d WHERE d.id IN (SELECT record_id FROM changes WHERE %s)) d WHERE was IS NOT now OR kind IN ('won','lost')"
            " ORDER BY CASE went WHEN 'Won' THEN 1 WHEN 'Lost' THEN 2 WHEN 'Moved forward' THEN 3 WHEN 'Moved back' THEN 4 WHEN 'New' THEN 5 ELSE 6 END, value DESC, at DESC") % (
                text, place("was"), place("now"), place("was"), place("now"), q(c.objects[n]["title"]), "d." + q(v) if v else "NULL", who, q(s), q(s + "_kind"), ours, ours, q(n), ours)


def build(c, m, spec, params, check=False):
    """Run every query. All problems are reported at once, by block."""
    Err, out, errs = m.CrmError, [], []
    if not isinstance(spec, dict) or not isinstance(spec.get("blocks"), list) or not spec["blocks"]:
        raise Err('a view needs "title" and a list of "blocks"')
    for k in ("title", "means", "published"):
        if not isinstance(spec.get(k, ""), str):
            raise Err('the view\'s "%s" must be text' % k)
    preset = spec.get("set") or {}
    if not isinstance(preset, dict) or not all(isinstance(v, (str, int, float)) for v in preset.values()):
        raise Err('the view\'s "set" must give each parameter a value, like {"days": "90"}')
    params = {**{k: str(v) for k, v in preset.items()}, **params}
    named = lambda i: (c.people[i].get("name") or i) if i in c.people else i
    say = lambda t: re.sub(r"\{([a-z_]+)\}", lambda k: str(params.get(k[1], k[0])), t) if isinstance(t, str) else t
    for n, b in enumerate(spec["blocks"]):
        w = "block %d (%s)" % (n + 1, b.get("type") if isinstance(b, dict) else "?")
        try:
            if not isinstance(b, dict):
                raise Err("each block must be an object with a type")
            t = b.get("type")
            for k, v in b.items():
                if k in ("type", "title", "note", "sql", "object", "width", "record", "bar", "paper", "mark", "group", "left_out") and not isinstance(v, str) and v is not None:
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
            x = {"type": t, "title": say(b.get("title")), "note": say(b.get("note")), "half": b.get("width") == "half", "format": fm}
            if t == "text":
                x["text"] = say(str(b.get("text", "")))
            elif t == "metrics":
                x["items"] = []
                for i in items:
                    cols, rows, _ = c.select(i["sql"], 1, params)
                    x["items"].append({"label": say(i["label"]), "value": rows[0][0] if rows else None, "format": i.get("format", "number"), "good": i.get("good_when")})
            elif t == "record":
                i = params.get(str(b.get("record", ":record")).lstrip(":"))
                if i not in c.recs or c.recs[i]["deleted"]:
                    raise Err("say which record: --set record=<id, email or name>")
                r = c.recs[i]
                fs = c.objects[r["o"]]["fields"]
                cols, rows, _ = c.select('SELECT * FROM "%s" WHERE id=:i' % r["o"], 1, {"i": i})
                row = dict(zip(cols, rows[0]))
                x.update(object=r["o"], name=c.title(i), id=i, ext=r["ext"], fields=[
                    [f.replace("_", " "), *((row[f], "money") if (d["type"] == "money" or d.get("as") == "money") and not d.get("many") else (c.show(d, r["f"].get(f) if d["type"] != "formula" else row[f]) if d["type"] != "person" else ", ".join(named(z) for z in m.as_list(r["f"].get(f))), None)), d.get("means"), d["type"]]
                    for f, d in fs.items() if f != c.objects[r["o"]]["title"] and (r["f"].get(f) is not None or row.get(f) is not None)])
            elif t == "paper":
                if len(spec["blocks"]) > 1:
                    raise Err("a paper is a whole page; give it a view of its own")
                x["doc"] = document(c, m, b.get("paper"), params.get(str(b.get("record", ":record")).lstrip(":")))
            else:
                cols, rows, more = c.select(b["sql"], int(b.get("limit", 500)), params)
                need = {"board": ["column", "title"], "bar": ["label", "value"], "timeline": ["at", "title"]}.get(t, [])
                miss = [k for k in need if k not in cols]
                if miss:
                    raise Err("the query must return a column called %s. It takes %s" % (" and ".join(miss), TYPES[t]))
                if t == "line" and not 2 <= len(cols) <= 4:
                    raise Err("a line chart takes x and one to three number columns; use two charts for more")
                for k in [cols.index("value")] if t == "bar" else range(1, len(cols)) if t == "line" else []:
                    bad = next((v for v in (r[k] for r in rows) if v is not None and not a_number(v)), None)
                    if bad is not None:
                        raise Err("%s holds text ('%s'); a %s chart draws numbers" % (cols[k], str(bad)[:40], t))
                if t == "line" and rows and all(v is None for r in rows for v in r[1:]):
                    if check:
                        raise Err("every value is empty, so there is no line to draw")
                    rows = []  # nothing to draw yet, such as sales by month before the first sale; the rest of the page still is
                x.update(cols=cols, rows=rows, more=more, bar=b.get("bar"), mark=b.get("mark"))
                if t == "timeline" and b.get("group"):
                    if b["group"] not in cols:
                        raise Err("the query has no column called %s to group by" % b["group"])
                    k, w1, sets = cols.index(b["group"]), cols.index("value") if "value" in cols else None, {}
                    for r in rows:
                        sets.setdefault(r[k], []).append(r)
                    x["groups"] = [{"name": g, "count": len(z), "value": sum(float(r[w1]) for r in z if a_number(r[w1])) if w1 is not None else None, "rows": z[:EACH]} for g, z in sets.items()]
                    x["rows"] = [r for g in x["groups"] for r in g["rows"]]
                if t == "bar" and b.get("left_out"):
                    c2, r2, _ = c.select(b["left_out"], 20, params)
                    if not {"n", "label"} <= set(c2):
                        raise Err('"left_out" must return n, label and, if useful, value')
                    x["left_out"] = [{k: y.get(k) for k in ("n", "label", "value")} for y in (dict(zip(c2, r)) for r in r2) if y["n"]]
                if t == "table" and "owner" in cols:
                    k = cols.index("owner")
                    x["rows"] = [(*r[:k], named(r[k]), *r[k + 1:]) for r in rows]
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


def a_number(v):
    try:
        return float(v) == float(v)
    except (TypeError, ValueError):
        return False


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
        for q in [b.get(k) for b in spec["blocks"] for k in ("sql", "left_out")] + [i.get("sql") for b in spec["blocks"] for i in b.get("items") or []]:
            if q:
                c.select(q, 1, collections.defaultdict(str, {k: "" for k in re.findall(r":([a-z_]+)", q)}))
        for b in spec["blocks"]:
            if b.get("object"):
                c.obj(b["object"])
        return True

    ours, anew = [json.loads(json.dumps(starter_views(x))) for x in (old, c)]
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8-sig") as h:
                spec = json.load(h)
            if spec == ours.get(f[:-5]):  # nobody changed it since it was made, so it is made again: it holds the stages and their limits
                if f[:-5] in anew and anew[f[:-5]] != spec:
                    m.write_json(os.path.join(d, f), anew[f[:-5]])
                    print("the '%s' view now uses the new design" % f[:-5])
                continue
            works(spec)
        except m.CrmError:
            new = dict(spec, blocks=[dict(b, **{k: objs.get(b[k], b[k]) if k == "object" else swap(b[k]) for k in ("sql", "left_out", "object") if b.get(k)},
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
    ready = lambda: {k: v for k, v in {**starter_views(c), **ready_views(c, m)}.items() if k not in names}
    if not a.name:
        for n in names:
            with open(os.path.join(d, n + ".json"), encoding="utf-8-sig") as f:
                s = json.load(f)
            print("%s  %s%s" % (n, s.get("means") or s.get("title", ""), "  published: " + s["published"] if s.get("published") else ""))
        for n, s in ready().items():
            print("%s  %s  (built in)" % (n, s["means"]))
        print("\nblock types:" if names else "no saved views yet. Block types:")
        for t, h in TYPES.items():
            print("  %-9s %s" % (t, h))
        print("queries can use :today, :me and anything given with --set")
        return
    p = a.name if a.name.endswith(".json") else os.path.join(d, a.name + ".json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8-sig") as f:
            spec = json.load(f)
    elif a.name in ready():
        spec = ready()[a.name]
        if a.name == "week" and not c.who:
            raise m.CrmError("say whose week with --as (%s)" % ", ".join(c.people))
        if a.save:
            m.write_json(p, spec)
            return print("wrote %s. It is yours to change now, and no longer follows the design by itself" % p)
    else:
        raise m.CrmError("no view called '%s'.%s Saved: %s. Built in: %s" % (a.name, m.close(a.name, names + list(ready())), ", ".join(names) or "none", ", ".join(ready())))
    began = datetime.combine(c.today().replace(day=1), time(), c.tz)  # a stage is entered at a moment, kept in UTC; the month starts at midnight here
    params = {"today": c.today().isoformat(), "me": c.who, "month_began": m.utc(began)}
    for x in a.set or []:
        k, _, v = x.partition("=")
        params[k] = c.one(v) if k == "record" else v
    blocks = build(c, m, heed(c, spec) if isinstance(spec, dict) and isinstance(spec.get("blocks"), list) else spec, params, a.check)
    if a.check:
        return print("works: " + ", ".join("%s %s" % (b["type"], len(b["rows"]) if "rows" in b else "ok") for b in blocks))
    if a.json:
        return m.dump(blocks)
    title = spec.get("title", "View")
    if params.get("record"):
        title = c.title(params["record"])
    if blocks[0]["type"] == "paper":
        page = paper(blocks[0]["doc"])
    else:
        page = render(title, c.schema.get("name", "CRM"), c.schema.get("currency", "USD"), params["today"], m.datetime.now(c.tz).strftime("%Y-%m-%dT%H:%M:%S"), blocks)
    out = a.out or os.path.join(c.root, "out", re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.basename(p)[:-5] + ("-" + title if blocks[0]["type"] == "paper" else "")).strip("-") + ".html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print("wrote " + out)


# ---------------------------------------------------------------- something to print and send

PAID, SUM = re.compile(r"(^|_)(paid|received)(_|$)"), re.compile(r"(^|_)(payment|deposit|receipt|refund)s?(_|$)")
FOR = re.compile(r"(^|_)(fund|campaign|appeal|designation|purpose|project|program|programme|honou?r|memory)(_|$)")
NUMBER = re.compile(r"^((quote|invoice|job|receipt|gift|order|booking)_)?(number|no|ref|reference)$")
ESC = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def document(c, m, kind, i):
    """What a quote or a receipt says. Sums are done in whole cents, each line rounded as it is shown, so the page adds up."""
    if kind not in ("quote", "receipt"):
        raise m.CrmError('"paper" must be quote or receipt')
    if i not in c.recs or c.recs[i]["deleted"]:
        raise m.CrmError("say which record: --set record=<id, email or name>")
    r = c.recs[i]
    n, f, o = r["o"], r["f"], c.objects[r["o"]]
    fs, head, cur = o["fields"], c.schema.get("letterhead") or {}, c.schema.get("currency", "USD").upper()
    cent = Decimal(1) if cur in ("JPY", "KRW", "VND", "CLP", "ISK") else Decimal("0.01")
    amt = lambda v: Decimal(str(v)).quantize(cent, ROUND_HALF_UP)
    price = o["value"] if is_money(c, n) else next((x for x in fields(c, n, "money") if not PAID.search(x)), None)
    if not price:
        raise m.CrmError("%s has no money field to put on a %s" % (n, kind))

    # lines of their own: another object that points here and has a quantity or is called a line. Payments: one with an amount
    lines, paid = [], []
    for n2, o2 in c.objects.items():
        to, cash = [x for x, d in o2["fields"].items() if d["type"] == "link" and not d.get("many") and n in m.as_list(d["to"])], fields(c, n2, "money")
        if not to or not cash or n2 == n or c.stage_of[n2]:
            continue
        count = next(iter(fields(c, n2, "number")), None)
        for i2, r2 in c.recs.items():
            if r2["o"] != n2 or r2["deleted"] or not any(r2["f"].get(x) == i for x in to):
                continue
            each = r2["f"].get(o2["value"] if is_money(c, n2) else cash[0])
            if SUM.search(n2):
                day = next((r2["f"][x] for x in fields(c, n2, "date", "datetime") if r2["f"].get(x)), None)
                paid += [("Paid" + (" " + long_day(c, day) if day else ""), amt(each))] if each else []
            elif count or re.search("(^|_)(line|item)s?(_|$)", n2):
                if each is None:
                    raise m.CrmError("'%s' has no price yet; give it one, or 0 if it is included" % c.title(i2))
                qty = r2["f"].get(count) if count else None
                lines.append({"item": c.title(i2), "qty": qty, "each": amt(each), "amount": amt(Decimal(str(each)) * Decimal(str(1 if qty is None else qty)))})
    link = lambda x: [z for z in m.as_list(f.get(x)) if z in c.recs]
    human = lambda z: any(d["type"] in ("email", "phone", "domain") for d in c.objects[c.recs[z]["o"]]["fields"].values())
    linked = sorted((x for x, d in fs.items() if d["type"] == "link" and link(x)), key=lambda x: (not fs[x].get("required"), bool(fs[x].get("many"))))
    who = next((link(x)[0] for x in linked if human(link(x)[0]) and not re.search("referred|introduced|partner", x)), None)
    to = [c.title(who) if who else c.title(i)]
    if who:
        also = next((z for x in linked for z in link(x) if z != who and fs[x].get("many") and human(z)), None)
        to += [c.title(also)] if also else []
        for z in (who, also):
            d2 = c.objects[c.recs[z]["o"]]["fields"] if z else {}
            to += [c.show(d, c.recs[z]["f"][x]) for x, d in d2.items() if d["type"] == "text" and not d.get("many") and m.PLACE.search(x) and c.recs[z]["f"].get(x)]
            to += [str(m.as_list(c.recs[z]["f"][x])[0]) for x, d in d2.items() if d["type"] == "email" and c.recs[z]["f"].get(x)][:1]
    day = m.when_field(c, n)
    about = [(cap(x.replace("_", " ")), ", ".join(c.title(z) for z in link(x))) for x in linked if who not in link(x) and not human(link(x)[0])]
    about += [(cap(x.replace("_", " ")), c.show(d, f[x])) for x, d in fs.items() if d["type"] in ("choice", "text") and FOR.search(x) and f.get(x)]
    if not lines:
        if f.get(price) is None:
            raise m.CrmError("'%s' has no %s yet, and no lines" % (c.title(i), price))
        lines = [{"item": c.title(i) if who else cap(n.replace("_", " ")) + (" on " + long_day(c, f[day]) if day and f.get(day) else ""), "qty": None, "each": None, "amount": amt(f[price])}]
    net, rate = sum(x["amount"] for x in lines), Decimal(str(head.get("tax_rate") or 0))
    gift = not c.stage_of[n]
    if gift:
        rate = Decimal(0)
    tax = (net - (net / (1 + rate)).quantize(cent, ROUND_HALF_UP) if head.get("tax_included") else (net * rate).quantize(cent, ROUND_HALF_UP)) if rate else None
    total = net if tax is None or head.get("tax_included") else net + tax
    if f.get(price) is not None and amt(f[price]) not in (net, total):
        raise m.CrmError("the lines of '%s' come to %s, but its %s says %s; put one of them right first" % (c.title(i), c.show({"type": "money"}, float(total)), price, c.show({"type": "money"}, f[price])))
    paid += [(cap(x.replace("_", " ")), amt(f[x])) for x in fields(c, n, "money") if x != price and PAID.search(x) and f.get(x)]
    got = sum(x[1] for x in paid)
    if kind == "receipt":
        if not paid and not gift and c.stage_kind(r) != "won":
            raise m.CrmError("nothing received is recorded on '%s', so there is nothing to give a receipt for" % c.title(i))
        got = got if paid else total
    number = next((c.show(d, f[x]) for x, d in fs.items() if NUMBER.search(x) and d["type"] in ("text", "number") and f.get(x)), None) or i.split("_")[-1].upper()
    today = c.today()
    dates = [("Date", long_day(c, today))]
    if kind == "quote" and head.get("valid_days"):
        dates.append(("Valid until", long_day(c, today + timedelta(int(head["valid_days"])))))
    if kind == "receipt" and gift and day is None:
        day = next(iter(fields(c, n, "date", "datetime")), None)
    if kind == "receipt" and gift and f.get(day):
        dates.insert(0, ("Received", long_day(c, f[day])))
    note = m.as_list(head.get("terms" if kind == "quote" else "receipt_note"))
    return {"kind": kind, "gift": gift, "from": c.schema.get("name", ""), "lines_from": m.as_list(head.get("lines")), "number": number, "dates": dates, "to": to, "about": about, "lines": lines, "net": net, "tax": tax,
            "tax_name": "%s %s%%" % (head.get("tax_name", "Tax"), format((rate * 100).normalize(), "f")) if tax is not None else None,
            "included": bool(head.get("tax_included")), "total": total, "paid": paid, "got": got, "due": total - (got if paid else 0), "note": note, "currency": cur, "cents": cent != 1, "what": c.title(i)}


def long_day(c, d):
    d = d if isinstance(d, date) else c.local_day(d)
    return "%d %s %d" % (d.day, d.strftime("%B"), d.year) if c.schema.get("date_order") == "dmy" else "%s %d, %d" % (d.strftime("%B"), d.day, d.year)


def paper(x):
    sign = SIGNS.get(x["currency"], x["currency"] + " ")
    cash = lambda v: ("−" if v < 0 else "") + sign + ("{:,.2f}" if x["cents"] else "{:,.0f}").format(abs(v))
    row = lambda k, v, cls="": '<div class="%s"><dt>%s</dt><dd>%s</dd></div>' % (cls, ESC(k), ESC(v))
    quote, some = x["kind"] == "quote", any(y["qty"] is not None for y in x["lines"])
    qty = lambda v: "{:,}".format(v) if v is not None else "1"
    H = ['<header><strong>%s</strong><address>%s</address></header>' % (ESC(x["from"]), "<br>".join(map(ESC, x["lines_from"])))]
    H.append('<div class="top"><h1>%s</h1><dl>%s</dl></div>' % ("Quote" if quote else "Receipt", "".join(row(k, v) for k, v in [("Number", x["number"])] + x["dates"])))
    if quote:
        H.append('<div class="who"><div><h2>For</h2><p>%s</p></div>%s</div>' % ("<br>".join(("<b>%s</b>" if n == 0 else "%s") % ESC(y) for n, y in enumerate(x["to"])), "".join("<div><h2>%s</h2><p>%s</p></div>" % (ESC(k), ESC(v)) for k, v in x["about"])))
    else:
        H.append('<div class="got"><h2>Received with thanks from</h2><p>%s</p><strong>%s</strong></div>' % (ESC(x["to"][0]), cash(x["got"])))
        if x["about"]:
            H.append('<div class="who">%s</div>' % "".join("<div><h2>%s</h2><p>%s</p></div>" % (ESC(k), ESC(v)) for k, v in x["about"]))
    if quote or not x["gift"]:
        H.append('<table><thead><tr><th>%s</th>%s<th class="n">Amount</th></tr></thead><tbody>%s</tbody></table>' % ("Work" if quote else "For", '<th class="n q">Quantity</th><th class="n q">Each</th>' if some else "", "".join(
            '<tr><td>%s%s</td>%s<td class="n">%s</td></tr>' % (ESC(y["item"]), '<small>%s × %s</small>' % (qty(y["qty"]), cash(y["each"])) if some else "", '<td class="n q">%s</td><td class="n q">%s</td>' % (qty(y["qty"]), cash(y["each"])) if some else "", cash(y["amount"])) for y in x["lines"])))
        T = []
        if x["tax"] is not None and not x["included"]:
            T += [row("Subtotal", cash(x["net"])), row(x["tax_name"], cash(x["tax"]))]
        T.append(row("Total", cash(x["total"]), "" if x["paid"] else "big"))
        if x["tax"] is not None and x["included"]:
            T.append(row("%s included" % x["tax_name"], cash(x["tax"]), "dim"))
        T += [row(k, cash(-v)) for k, v in x["paid"]]
        if x["paid"]:
            T.append(row("Left to pay" if x["due"] >= 0 else "Paid over", cash(abs(x["due"])), "big"))
        H.append('<dl class="sum">%s</dl>' % "".join(T))
    H += ['<p class="note">%s</p>' % ESC(y) for y in x["note"]]
    if quote:
        H.append('<div class="sign"><span>Accepted by</span><span>Date</span></div>')
    name = "%s %s, %s" % ("Quote" if quote else "Receipt", x["number"], x["what"] if quote else x["to"][0])
    return PAPER.replace("__LOOK__", look()).replace("__TITLE__", ESC(name)).replace("__BODY__", "\n".join(H))


def look():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "crm_look.css"), encoding="utf-8") as f:
        return f.read()


def render(title, name, currency, today, now, blocks):
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    data = json.dumps({"title": title, "name": name, "currency": currency, "today": today, "now": now, "blocks": blocks}, ensure_ascii=False, default=str)
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return PAGE.replace("__LOOK__", look()).replace("__TITLE__", esc(title)).replace("__DATA__", data)


PAPER = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
__LOOK__
/* paper is white in the dark too */
main {
  color-scheme: light;
  --ink: #1c1628;
  --dim: #665e78;
  --line: #dfdae8;
  background: #fff;
  color: var(--ink);
  max-width: 800px;
  margin: 40px auto 20px;
  padding: 64px 72px 60px;
  border-radius: 3px;
  box-shadow: 0 0 0 1px rgb(15 11 24 / 0.07), 0 18px 50px rgb(15 11 24 / 0.13);
  font-size: 15px;
}
header {
  display: flex;
  justify-content: space-between;
  gap: 32px;
  border-bottom: 2px solid var(--ink);
  padding-bottom: 18px;
}
header strong {
  font: 500 27px/1.1 var(--display);
}
address {
  font-style: normal;
  font-size: 14px;
  color: var(--dim);
  text-align: right;
}
h1 {
  font-size: 76px;
  line-height: 0.9;
}
h2,
dt,
th {
  font: 400 14px/1.4 var(--text);
  color: var(--dim);
  letter-spacing: 0;
}
p,
dl,
dd {
  margin: 0;
}
.top {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 32px;
  margin: 44px 0 40px;
}
.top dl div,
.sum div {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 28px;
}
.top dd,
.sum dd,
.n {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.who {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 24px 40px;
  margin-bottom: 40px;
  overflow-wrap: anywhere;
}
b {
  font-weight: 600;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th {
  text-align: left;
  padding: 0 0 7px;
  border-bottom: 1px solid var(--ink);
}
th.n {
  text-align: right;
}
td {
  padding: 13px 0;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
td:first-child {
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.n {
  white-space: nowrap;
  padding-left: 24px;
}
td small {
  display: none;
  color: var(--dim);
  font-size: 14px;
}
.sum {
  margin: 14px 0 0 auto;
  width: min(330px, 100%);
  break-inside: avoid;
}
.sum div {
  padding: 4px 0;
}
.sum dt {
  font-size: 15px;
  color: var(--ink);
}
.sum .dim * {
  color: var(--dim);
  font-size: 14px;
}
.sum .big {
  border-top: 2px solid var(--ink);
  margin-top: 8px;
  padding-top: 12px;
}
.sum .big dt {
  font-weight: 550;
}
.sum .big dd {
  font: 500 38px/1 var(--display);
}
.got {
  margin-bottom: 40px;
}
.got p {
  font: 500 34px/1.15 var(--display);
  margin: 2px 0 20px;
  overflow-wrap: anywhere;
}
.got strong {
  display: block;
  font: 500 88px/1 var(--display);
  letter-spacing: -0.012em;
}
.note {
  margin-top: 34px;
  max-width: 62ch;
  white-space: pre-line;
}
.note + .note {
  margin-top: 10px;
}
.sign {
  display: grid;
  grid-template-columns: 2fr 1fr;
  gap: 40px;
  margin-top: 84px;
  break-inside: avoid;
}
.sign span {
  border-top: 1px solid var(--ink);
  padding-top: 7px;
  color: var(--dim);
  font-size: 14px;
}
.print {
  display: block;
  margin: 0 auto 48px;
  padding: 9px 16px;
  background: none;
  border: 1px solid var(--edge);
  border-radius: var(--r);
  font-size: 14px;
  cursor: pointer;
}
@media (max-width: 640px) {
  main {
    margin: 0 0 20px;
    padding: 26px 20px 40px;
    border-radius: 0;
  }
  header {
    display: block;
  }
  address {
    text-align: left;
    margin-top: 6px;
  }
  .top {
    display: block;
    margin: 30px 0;
  }
  h1 {
    font-size: 58px;
    margin-bottom: 18px;
  }
  .top dl div {
    justify-content: flex-start;
  }
  .top dt {
    width: 90px;
  }
  .q {
    display: none;
  }
  td small {
    display: block;
  }
  .got strong {
    font-size: 60px;
  }
}
@page {
  margin: 16mm 18mm;
}
@media print {
  body {
    background: #fff;
  }
  main {
    margin: 0;
    padding: 0;
    max-width: none;
    box-shadow: none;
  }
  .print {
    display: none;
  }
  .top {
    margin: 30px 0 28px;
  }
  .who,
  .got {
    margin-bottom: 28px;
  }
  td {
    padding: 10px 0;
  }
  .sign {
    margin-top: 60px;
  }
  tr {
    break-inside: avoid;
  }
}
</style></head><body><main>
__BODY__
</main><button class="print" type="button" onclick="print()">Print or save as PDF</button></body></html>
"""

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
  display: flex;
  flex-direction: column;
  border-top: 2px solid var(--ink);
  padding-top: 9px;
  overflow-wrap: anywhere;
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
  margin-top: auto;
  padding-top: 2px;
}
.ms strong.long {
  font-size: 26px;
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
.co h3,
.gr h3 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font: 500 19px/1.2 var(--display);
  margin: 0 0 10px;
  padding-top: 9px;
  border-top: 2px solid var(--ink);
}
.co h3 span,
.gr h3 span {
  font: 14px var(--text);
  color: var(--dim);
}
.co h3 span:last-child:not(:first-child),
.gr h3 span:last-child:not(:first-child) {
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
  overflow-wrap: anywhere;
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
  flex: none;
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.gr {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr));
  gap: 30px 56px;
}
.kc i,
td i {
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
}
.tall {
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
.tl p,
.tx,
td,
dd {
  white-space: pre-line;
}
td.n,
td.d {
  white-space: nowrap;
}
.tx {
  max-width: 70ch;
}
a {
  color: inherit;
  text-decoration-color: var(--edge);
  text-underline-offset: 3px;
}
td a {
  white-space: nowrap;
}
a:hover {
  text-decoration-color: currentColor;
}
.ba em {
  display: block;
  height: 3px;
  margin: 4px 0 0 auto;
  border-radius: 2px;
  background: var(--s1);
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
  .ms strong:not(.long) {
    font-size: 34px;
  }
  td:not(.n, .d) {
    min-width: 96px;
  }
  dl {
    grid-template-columns: 1fr 1fr;
    gap: 16px 20px;
  }
  dl .wide {
    grid-column: 1/-1;
  }
}
/* four columns or more don't fit a phone: each row becomes its title, then the rest beneath */
@media screen and (max-width: 760px) {
  .stack thead {
    display: none;
  }
  .stack tr {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 18px;
    padding: 11px 0;
    border-bottom: 1px solid var(--line);
  }
  .stack tr:last-child {
    border-bottom: 0;
  }
  .stack td,
  .stack td:not(.n, .d) {
    display: block;
    min-width: 0;
    padding: 0;
    border: 0;
    text-align: left;
    font-size: 14px;
  }
  .stack td::before {
    content: attr(data-l) ' ';
    color: var(--dim);
  }
  .stack td:empty {
    display: none;
  }
  .stack .t {
    order: -1;
    flex: 0 0 100%;
  }
  .stack td.t {
    font-size: 15px;
    font-weight: 550;
  }
  .stack .t::before {
    content: none;
  }
  .stack td.none::before {
    content: none;
  }
  .stack.nums tr {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 3px 28px;
  }
  .stack.nums .t {
    grid-column: 1/-1;
  }
  .stack.nums td.n {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    align-content: flex-start;
    column-gap: 8px;
  }
  .stack.nums td.n::before {
    margin-right: auto;
  }
  .stack .ba,
  .stack.nums .ba {
    position: relative;
    padding-bottom: 5px;
  }
  .stack .ba em {
    position: absolute;
    right: 0;
    bottom: 0;
    margin: 0;
  }
}
@media print {
  input,
  details,
  #toast {
    display: none;
  }
  .tall {
    max-height: none;
  }
  em,
  .need::before {
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  td.n,
  th.n {
    padding-right: 14px;
  }
  .kc,
  .ms div,
  .tl li {
    break-inside: avoid;
  }
  .gr h3 {
    break-after: avoid;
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
  if (!/^[A-Za-z]{3}$/.test(D.currency)) D.currency = 'XXX'; // an amount with no sign, not an empty page
  function num(v, o) {
    return Number(v).toLocaleString(undefined, o || { maximumFractionDigits: 2 });
  }
  function fmt(v, f, short) {
    if (v == null || v === '') return '';
    if (f === 'text') return String(v);
    if (f === 'date' || (!f && ISO.test(v))) return day(v);
    if (!f && /^\d{4}-(0[1-9]|1[0-2])$/.test(v)) return new Date(v + '-15T12:00:00').toLocaleDateString(undefined, { month: 'short', year: 'numeric' });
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
        minimumFractionDigits: !big && v % 1 ? 2 : 0,
        notation: big ? 'compact' : 'standard',
      });
    if (f === 'percent') return num(v * 100, { maximumFractionDigits: 1 }) + '%';
    if (f === 'days') return num(v) + (Number(v) === 1 ? ' day' : ' days');
    return typeof v === 'number' ? num(v, big ? { notation: 'compact', maximumFractionDigits: 1 } : null) : String(v);
  }
  function ff(b, c) {
    return typeof b.format === 'string' ? (c === 'value' || c == null ? b.format : undefined) : b.format[c];
  }
  // an address, a number or a page opens; anything else stays text
  function put(e, v, kind, name) {
    var phone = kind === 'phone' || (!kind && /(^|_)(phone|mobile|cell|tel|telephone)s?(_|$)/.test(name || '')),
      parts = v == null ? [] : /^\[/.test(v) ? null : kind === 'email' || phone ? String(v).split(', ') : [v];
    if (!parts)
      try {
        parts = JSON.parse(v);
      } catch (x) {
        parts = [v];
      }
    var links = parts.map(function (p) {
      p = String(p);
      if (/^[^@\s<>,;:?&]+@[^@\s<>,;:?&]+\.[^@\s<>,;.:?&]+$/.test(p)) return 'mailto:' + p;
      if (phone && /^\+?\d{5,17}( x\d+)?$/.test(p)) return 'tel:' + p.replace(' x', ',');
      return /^https?:[/][/][^\s]+$/.test(p) ? p : null;
    });
    if (!links.some(Boolean)) return false;
    parts.forEach(function (p, i) {
      if (i) e.appendChild(document.createTextNode(', '));
      if (!links[i]) return e.appendChild(document.createTextNode(p));
      var a = el('a', null, links[i][0] === 'h' ? p.replace(/^https?:[/][/](www[.])?/, '').replace(/[/]$/, '') : p);
      a.href = links[i];
      if (links[i][0] === 'h') {
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
      }
      a.onclick = function (x) {
        x.stopPropagation();
      };
      a.onkeydown = a.onclick;
      e.appendChild(a);
    });
    return true;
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
    var w = el('div', rows.length > 25 ? 'tw tall' : 'tw'),
      t = el('table'),
      h = el('tr'),
      idc = b.cols.indexOf('id'),
      mk = b.cols.indexOf(b.mark),
      show = b.cols
        .map(function (c, i) {
          return i;
        })
        .filter(function (i) {
          return i !== idc && i !== mk;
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
    var head = /^(title|name)$/.test(b.cols[name])
      ? name
      : show.filter(function (i, k) {
          return !isn[k] && !rows.some(function (r) { return ISO.test(r[i]); });
        })[0];
    if (head == null) head = show[0];
    if (show.length > 3) t.className = 'stack' + (isn.filter(Boolean).length > 3 ? ' nums' : '');
    var bi = b.cols.indexOf(b.bar),
      top = rows.reduce(function (a, r) {
        return Math.max(a, Number(r[bi]) || 0);
      }, 0);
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
    if (rows.length) th.appendChild(h);
    t.appendChild(th);
    t.appendChild(tb);
    w.appendChild(t);
    var q = '';
    function draw() {
      tb.textContent = '';
      var rs = rows.filter(function (r) {
        return (
          !q ||
          show.concat(mk < 0 ? [] : mk).some(function (i) {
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
          var d = el('td', isn[k] ? 'n' : ISO.test(r[i]) ? 'd' : '');
          if (typeof r[i] !== 'string' || !put(d, r[i], null, b.cols[i])) d.textContent = fmt(r[i], ff(b, b.cols[i]));
          if (b.bar === b.cols[i] && top > 0) {
            var m = el('em');
            m.style.width = (100 * Math.max(0, r[i] || 0)) / top + '%';
            d.className = 'n ba';
            d.appendChild(m);
          }
          if (i === head) {
            d.className += ' t';
            if (mk >= 0 && r[mk]) d.appendChild(el('i', 'need', cap(r[mk])));
          }
          d.setAttribute('data-l', cap(b.cols[i]));
          tr.appendChild(d);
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
        if (v.textContent.length > 12) v.className = 'long';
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
        if (!n) m.style.minWidth = 0;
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
          // a point with nothing on either side makes no line, so it gets a dot
          if (!on && (i === rows.length - 1 || rows[i + 1][k] == null)) g.appendChild(sv('circle', { cx: X(i), cy: Y(r[k]), r: 3.5, fill: col[k - 1] }));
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
      function list(rows, tall) {
        var u = el('ul', tall ? 'tl tall' : 'tl');
        rows.forEach(function (r) {
          item(u, r);
        });
        return u;
      }
      function item(u, r) {
        var l = el('li');
        l.appendChild(el('time', null, fmt(r[ix.at]) || 'no date'));
        var d = el('div'),
          x = ix.text != null && r[ix.text],
          m = / changed$/.test(r[ix.title]) && /^(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d|nothing)$/.exec(x); // a date that moved, also in views saved earlier
        d.appendChild(el('b', null, cap(r[ix.title])));
        if (x) d.appendChild(el('p', null, m ? fmt(m[1]) + ' to ' + fmt(m[2]) : x));
        l.appendChild(d);
        u.appendChild(l);
      }
      if (b.groups && b.groups.length) {
        var w = el('div', 'gr');
        b.groups.forEach(function (g) {
          var c = el('div'),
            h = el('h3', null, g.name == null ? 'None' : cap(g.name));
          h.appendChild(el('span', null, num(g.count)));
          if (g.value) h.appendChild(el('span', null, fmt(g.value, ff(b, 'value'), true)));
          c.appendChild(h);
          c.appendChild(list(g.rows));
          if (g.count > g.rows.length) c.appendChild(el('div', 'none', 'and ' + num(g.count - g.rows.length) + ' more'));
          w.appendChild(c);
        });
        return s.appendChild(w);
      }
      var u = list(b.rows, b.rows.length > 25);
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
        var v = el('dd');
        if (typeof f[1] !== 'string' || !put(v, f[1], f[4])) v.textContent = fmt(f[1], f[2] || undefined);
        x.appendChild(v);
        if (v.textContent.length > 20 || t.textContent.length > 24 || v.textContent.indexOf('\n') >= 0) x.className = 'wide';
        d.appendChild(x);
      });
      s.appendChild(d);
    },
    text: function (b, s) {
      s.appendChild(el('div', 'tx', b.text));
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
      if (b.left_out && b.left_out.length)
        s.appendChild(
          el(
            'p',
            'note',
            'Not shown: ' +
              b.left_out
                .map(function (x) {
                  return num(x.n) + ' ' + x.label + (x.value ? ', ' + fmt(x.value, ff(b, 'value')) : '');
                })
                .join('; '),
          ),
        );
      R[b.type](b, s, hd);
      if (!hd.children.length) hd.remove();
    } else R.metrics(b, s);
    G.appendChild(s);
  });
})();
</script></body></html>
"""
