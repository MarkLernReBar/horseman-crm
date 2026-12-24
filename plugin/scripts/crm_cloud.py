"""Keeps a CRM folder and a live CRM page in step. No network here: Claude carries the files.

The page's database holds the same log as the folder:
    meta/*        the schema, playbook, views, plays and calculated values
    base/b00001   older history, packed
    log/<tx>      one document per recent change
Changes are only ever added, and each has its own id, so both sides can write at once.
"""
import json, os, re, secrets, sys

PART = 180000  # characters of events in one document; the database allows 256 KiB
PACK_AT = 300  # recent changes before they are packed together


META = ("schema", "playbook", "views", "plays", "computed") + tuple("computed%d" % n for n in range(2, 41))


def _state(root, name=".cloud.json"):
    p = os.path.join(root, name)
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {"slug": None, "known": {}, "meta": {}, "logdocs": {}, "basedocs": {}, "bases": 0}


def _save(m, root, st, name=".cloud.json"):
    m.write_json(os.path.join(root, name), st)


def _docs(paths, Err, empty):
    """Documents from whatever the database tools saved: one JSON object per line, or one JSON value. A file that holds
    something else, or is cut off, stops it: work on half a history would look like the whole of it. Empty collections are counted in empty."""
    for p in paths:
        with open(p, encoding="utf-8-sig") as f:
            text = f.read()
        name, n, none, odd = os.path.basename(p), 0, False, None
        try:
            found = [json.loads(text)]
        except ValueError:
            found, at = [], 0
            while at < len(text):  # not splitlines(): a note can hold a character that it takes for the end of a line
                end = text.find("\n", at)
                end = len(text) if end < 0 else end
                line = text[at:end].strip().rstrip(",")
                if line[:1] in ("{", "[") and line not in ("{", "["):
                    try:
                        found.append(json.loads(line))
                    except ValueError:
                        line = line[:1]
                if line in ("{", "["):  # one value over several lines
                    at = text.index(line, at)
                    try:
                        x, end = json.JSONDecoder().raw_decode(text, at)
                        found.append(x)
                    except ValueError:
                        if not text[at:end].rstrip().endswith("]"):  # "[careful]" is a remark
                            raise Err("%s is cut off or damaged at line %d. Read that collection again; nothing was changed" % (name, text.count("\n", 0, at) + 1))
                at = end + 1
        while found:
            x = found.pop(0)
            if isinstance(x, list):
                none = none or not x
                found = x + found
            elif isinstance(x, dict) and isinstance(x.get("data"), dict) and (x.get("id") or x.get("path")):
                n += 1
                yield str(x.get("path") or x["id"]).split("/")[-1], x["data"], x.get("version")
            elif isinstance(x, dict):
                more = [v for k, v in x.items() if k in ("docs", "documents", "results", "items", "data")]
                none = none or x.get("count") == 0 or x.get("total") == 0
                if x.get("id") or x.get("path"):
                    odd = x
                found = more + found
        if odd and not n or not n and not none:
            raise Err("%s holds no documents of a CRM page%s. Read the collection again, whole; nothing was changed" % (name, ", only their names" if odd else ""))
        if not n:
            empty.append(name)


def _split(evs):
    part, size = [], 0
    for e in evs:
        n = len(json.dumps(e, ensure_ascii=False).encode("utf-8"))
        if part and size + n > PART:
            yield part
            part, size = [], 0
        part.append(e)
        size += n
    if part:
        yield part


def _read(m, i, d):
    """What a document holds, checked; None if it is damaged. A damaged one is reported and left alone on the page."""
    try:
        j = d["j"]
        if i == "playbook":
            return j if isinstance(j, str) else None
        x = json.loads(j)
        if i == "schema" or i.startswith("computed"):
            return x if isinstance(x, dict) else None
        if i in ("views", "plays"):
            end = ".json" if i == "views" else ".md"
            return x if isinstance(x, dict) and all(
                isinstance(b, str) and n.endswith(end) and n[0] not in "._" and os.path.basename(n) == n and "\\" not in n and "\0" not in n for n, b in x.items()) else None
        return x if isinstance(x, list) and all(map(m.sound, x)) else None
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def _for(st, slug):
    """What is known of one page says nothing about another."""
    if slug and st["slug"] and slug != st["slug"]:
        st = {"slug": slug, "known": {}, "meta": {}, "logdocs": {}, "basedocs": {}, "bases": 0}
    st["slug"] = slug or st["slug"]
    return st


def pull(m, root, files, slug, name=".cloud.json"):
    """Bring the page's documents into the folder. Creates the folder the first time."""
    st, evs, meta, new, empty, kinds = _for(_state(root, name), slug), [], {}, 0, [], set()
    docs = list(_docs(files, m.CrmError, empty))
    if not docs and name == ".cloud.json":
        raise m.CrmError("no documents in those files. A page that has a CRM on it has at least 'meta'. For a new page, use: crm.py cloud out --slug <artifact id>")
    st["logdocs"], st["basedocs"], st["damaged"], st["lost"] = {}, {}, [], 0
    for i, d, ver in docs:
        kinds.add("meta" if i in META else "log" if i.startswith("tx_") else "base")
        st["bases"] = max(st["bases"], _number(i))
        got = _read(m, i, d)
        if got is None:
            print("note: the page's '%s' document is damaged; skipped, and left as it is on the page" % i)
            st["damaged"].append(i)
            if i not in META:
                continue
            st["meta"][i] = {"version": ver, "j": st["meta"].get(i, {}).get("j")}
        elif i in META:
            meta[i] = d
            st["meta"][i] = {"version": ver, "j": st["meta"].get(i, {}).get("j")}
        else:
            evs += got
            if i.startswith("tx_"):
                st["logdocs"][i] = ver
            else:
                st["basedocs"][i] = ver
    fresh = not os.path.isfile(os.path.join(root, "crm.json"))
    if fresh and "schema" not in meta:
        raise m.CrmError("no usable schema document in those files; read the 'meta' collection too")
    if "schema" in meta:  # before anything is written
        errs = m.validate_schema(m.opens(json.loads(meta["schema"]["j"])))
        if errs:
            raise m.CrmError("the page's schema has problems:\n  - " + "\n  - ".join(errs))
    for d in ("log", "views", "plays"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    if fresh:
        with open(os.path.join(root, ".gitignore"), "w") as f:
            f.write(".lock\n*.tmp\nout/\n__pycache__/\n.cloud.json\n.db.json\n")
        m.install_self(root)
    for k, v in meta.items():  # the page's copy wins unless the folder's has changed since the last sync
        j = v.get("j")
        if k == "computed" and fresh and j and isinstance(json.loads(j).get("$calls"), list):
            m.write_json(os.path.join(root, "calls.json"), json.loads(j)["$calls"])
        if k.startswith("computed") or j == st["meta"][k]["j"]:
            continue
        if not fresh and _meta(root, k) not in (st["meta"][k]["j"], j):
            print("note: %s changed in both places; kept the folder's. Compare before sending." % k)
            continue
        if k == "schema":
            m.write_json(os.path.join(root, "crm.json"), json.loads(j))
        elif k == "playbook":
            with open(os.path.join(root, "CRM.md"), "w", encoding="utf-8") as f:
                f.write(j)
        else:
            for n, body in json.loads(j).items():
                with open(os.path.join(root, k, n), "w", encoding="utf-8") as f:
                    f.write(body)
        st["meta"][k]["j"] = _meta(root, k)
    c = m.Crm(root, _anyone(root))
    have = {(e["tx"], e["n"]) for e in c.events()}
    # someone erased here stays erased, even if the other side hasn't heard yet; and someone erased there is erased here
    told = {x for e in evs if e["op"] == "purge" for x in e["ids"]} - set(c.purged)
    if told:
        m.scrub(root, told)
        calls = m.own_calls(root)
        if calls and any(told & set(x["with"]) for x in calls):
            m.save_calls(c, [x for x in calls if not told & set(x["with"])])
    gone = told | set(c.purged)
    evs = [e for e in evs if e.get("id") not in gone and e.get("from") not in gone and m.note_key(e) not in gone]
    by = {}
    for e in evs:
        st["known"][e["tx"]] = max(st["known"].get(e["tx"], 0), e["n"] + 1)
        if (e["tx"], e["n"]) not in have:
            have.add((e["tx"], e["n"]))
            by.setdefault("".join(c for c in str(e["w"]) if c.isalnum() or c in "_-") or "me", []).append(e)
            new += 1
    for w, es in by.items():
        with open(os.path.join(root, "log", w + ".jsonl"), "a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in es)
    if name == ".cloud.json" and "meta" in kinds and len({"log", "base"} - kinds) <= len(empty):
        # everything on the page is here, so what it lacks is known now: a change noted as sent may never have arrived
        there, was, st["known"] = {(e["tx"], e["n"]) for e in evs}, st["known"], {}
        for tx, t in m.Crm(root, _anyone(root)).txs.items():
            miss = [e["n"] for e in t["events"] if (tx, e["n"]) not in there]
            if len(miss) < len(t["events"]) and (not miss or min(miss)):
                st["known"][tx] = min(miss) if miss else max(e["n"] for e in t["events"]) + 1
            if miss and min(miss) < was.get(tx, 0):
                st["lost"] += 1
    _save(m, root, st, name)
    return new, fresh


def _number(i):
    x = re.match(r"b(\d+)", i)  # the count in a packed document's name; the letters after it keep two people apart
    return int(x[1]) if x else 0


def _anyone(root):
    with open(os.path.join(root, "crm.json"), encoding="utf-8-sig") as f:
        p = json.load(f).get("people") or []
    return p[0]["id"] if p else None


def _meta(root, k):
    def text(p):
        with open(p, encoding="utf-8-sig") as f:
            return f.read()
    if k == "schema":
        return json.dumps(json.loads(text(os.path.join(root, "crm.json"))), ensure_ascii=False)
    if k == "playbook":
        p = os.path.join(root, "CRM.md")
        return text(p) if os.path.isfile(p) else ""
    d, ext = os.path.join(root, k), {"views": ".json", "plays": ".md"}[k]
    return json.dumps({n: text(os.path.join(d, n)) for n in sorted(os.listdir(d)) if n.endswith(ext)} if os.path.isdir(d) else {}, ensure_ascii=False)


def push(m, root, c, out, slug=None):
    """Write what the page doesn't have yet as files, in batches the database accepts."""
    st, sets, dels = _for(_state(root), slug), [], []
    os.makedirs(out, exist_ok=True)

    def put(path, data, ver=None, op="set"):
        p = os.path.join(os.path.abspath(out), path.replace("/", "__") + ".json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        x = {"op": op, "path": path, "file_path": p}
        if ver:
            x["ifVersion"] = ver
        sets.append((x, os.path.getsize(p)))
    pend = {"known": {}, "meta": {}, "logdocs": {}, "bases": st["bases"]}
    for k in ("schema", "playbook", "views", "plays"):
        j = _meta(root, k)
        if j != st["meta"].get(k, {}).get("j"):
            put("meta/" + k, {"j": j}, st["meta"].get(k, {}).get("version"))
            pend["meta"][k] = j
    formulas = {n: [f for f, d in o["fields"].items() if d["type"] == "formula"] for n, o in c.objects.items()}
    calls = m.load_calls(c)
    if any(formulas.values()) or calls or st["meta"].get("computed", {}).get("j"):
        vals = {"$calls": calls} if calls else {}
        for n, fs in formulas.items():
            if fs:
                cols, rows, _ = c.select('SELECT id, %s FROM "%s"' % (", ".join('"%s"' % f for f in fs), n), 10 ** 6)
                for r in rows:
                    v = {f: x for f, x in zip(fs, r[1:]) if x is not None}
                    if v:
                        vals[r[0]] = v
        parts, size = [{}], 0
        for k, v in vals.items():
            n = len(json.dumps({k: v}, ensure_ascii=False).encode("utf-8"))
            if parts[-1] and size + n > PART:
                parts.append({})
                size = 0
            parts[-1][k] = v
            size += n
        ids = [k for k in META if k.startswith("computed")]
        if len(parts) > len(ids):
            print("note: too many calculated values for the page; it shows the first %d documents of them" % len(ids), file=sys.stderr)
        for k, x in zip(ids, parts + [{}] * len(ids)):
            j, was = json.dumps(x, ensure_ascii=False), st["meta"].get(k, {})
            if j != was.get("j") and (x or was.get("j")):
                put("meta/" + k, {"j": j, "at": m.utc(m.datetime.now(m.timezone.utc))}, was.get("version"))
                pend["meta"][k] = j
    todo = []
    for tx, t in c.txs.items():
        es = [e for e in t["events"] if e["n"] >= st["known"].get(tx, 0)]
        if es:
            todo += es
            pend["known"][tx] = max(e["n"] for e in es) + 1
    # an erased person must be gone from the page too, so its whole log is written again without them
    erase = any(e["op"] == "purge" for e in todo)
    if erase and [i for i in st.get("damaged") or [] if i not in META]:
        raise m.CrmError("someone was erased here, so the page's history has to be written again, but it has damaged documents: %s. What they hold is unknown and may be about that person. "
                         "Put the CRM on a new page (crm.py cloud out --slug <new artifact id>) and delete the old one" % ", ".join(st["damaged"]))
    pack = erase or len(st["logdocs"]) + len(pend["known"]) > PACK_AT
    size = sum(len(json.dumps(e)) for e in todo)
    if pack or size > PART:  # a big import, or many small changes: pack them
        if pack:
            old = {i.split("-")[0] for i in st["logdocs"]}
            todo = [e for tx, t in c.txs.items() if erase or tx in old or tx in pend["known"] for e in t["events"]]
            dels = [{"op": "delete", "path": "log/" + i, "ifVersion": v} for i, v in st["logdocs"].items() if v]
            dels += [{"op": "delete", "path": "base/" + i, "ifVersion": v} for i, v in st["basedocs"].items() if v and erase]
        for part in _split(sorted(todo, key=lambda e: (e["t"], e["tx"], e["n"]))):
            pend["bases"] += 1
            # a name of its own: someone else may be packing at this moment, and neither may write over the other
            put("base/b%05d-%s" % (pend["bases"], "".join(secrets.choice("abcdefghjkmnpqrstvwxyz") for _ in range(6))), {"j": json.dumps(part, ensure_ascii=False, separators=(",", ":"))})
    else:
        for tx in pend["known"]:
            es = [e for e in todo if e["tx"] == tx]
            at = tx + ("-r" if st["known"].get(tx) else "")
            while at in st["logdocs"] or at in (st.get("damaged") or []):
                at += "-r" if at == tx else "r"
            put("log/" + at, {"t": es[0]["t"], "w": es[0]["w"], "j": json.dumps(es, ensure_ascii=False, separators=(",", ":"))})
    batches, cur, size = [], [], 0
    for x, n in sets:
        if cur and (len(cur) == 40 or size + n > 850000):
            batches.append(cur)
            cur, size = [], 0
        cur.append(x)
        size += n
    if cur:
        batches.append(cur)
    st["pending"] = pend
    st["packed"] = bool(dels)
    _save(m, root, st)
    return st["slug"], batches, [dels[i:i + 40] for i in range(0, len(dels), 40)]


def sent(m, root):
    st = _state(root)
    p = st.pop("pending", None)
    if not p:
        raise m.CrmError("nothing was waiting to be sent")
    st["known"].update(p["known"])
    st["bases"] = p["bases"]
    for k, j in p["meta"].items():
        st["meta"][k] = {"version": (st["meta"].get(k, {}).get("version") or 0) + 1, "j": j}
    if st.pop("packed", False):
        st["logdocs"] = {}
    _save(m, root, st)
    return len(p["known"])


def cmd_cloud(a, c_of, m, root):
    if a.action == "in":
        new, fresh = pull(m, root, a.files, a.slug)
        c = c_of()
        print("%s: %d new event(s) from the page" % ("folder created" if fresh else "folder updated", new))
        notes = [x for x in c.acts.values() if x["kind"] == "inbox" and not x["deleted"]]
        for x in notes:
            print("WAITING FOR YOU  %s  %s: %s" % (x["id"], x["by"], x["text"]))
        if notes:
            print("Those were typed on the page without Claude. File each one, then delete it.")
        n = c.catch_up()
        for x in c.notes:
            print(x)
        if n:
            print("ran the rules on %d change(s) made on the page, saved %s" % (n, c.commit()))
        st = _state(root)
        if st.get("lost"):
            print("%d change(s) noted as sent are not on the page. The next 'cloud out' sends them again" % st["lost"])
        if st.get("damaged"):
            raise m.CrmError("%d of the page's documents are damaged and were skipped, so this folder may lack part of the history: %s. They stay on the page as they are. "
                             "Everything else is in. Another copy of the CRM may still have what they held: 'cloud in' there, then 'cloud out'" % (len(st["damaged"]), ", ".join(st["damaged"])))
    elif a.action == "out":
        slug, batches, dels = push(m, root, c_of(), a.out or os.path.join(root, "out", "cloud"), a.slug)
        m.dump({"slug": slug, "write_files": batches, "then_delete": dels, "next": "crm.py cloud sent" if batches or dels else "nothing to send"})
    elif a.action == "sent":
        print("noted: %d change(s) are on the page" % sent(m, root))
    else:
        st = _state(root)
        print("page: %s\nchanges it has: %d\nrecent documents: %d, packed: %d" % (st["slug"] or "not connected", len(st["known"]), len(st["logdocs"]), st["bases"]))
