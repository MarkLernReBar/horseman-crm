"""Finds the people someone does business with, from saved mail searches and calendar events.

It counts; it doesn't judge. Input is the JSON that a mail or calendar connector returned, saved to files.
Nothing is written to the CRM and nothing leaves the machine.
"""
import json, re
from datetime import datetime, timezone

FREE = set("gmail.com googlemail.com outlook.com hotmail.com live.com msn.com yahoo.com ymail.com icloud.com me.com mac.com aol.com proton.me protonmail.com gmx.com gmx.de web.de mail.com zoho.com fastmail.com hey.com qq.com 163.com comcast.net verizon.net att.net sbcglobal.net btinternet.com orange.fr free.fr".split())
ROBOT = re.compile(r"(^|[._+-])(no-?reply|do-?not-?reply|notifications?|notify|alerts?|mailer-daemon|postmaster|bounces?|newsletters?|news|updates?|digest|receipts?|invoices?\+|calendar-notification|auto-?confirm|marketing)([._+-]|@|$)|@(.*\.)?(calendar\.google\.com|resource\.calendar|unsubscribe|bounce)", re.I)
BULK = re.compile(r"(^|[._+-])(offers?|deals|promo\w*|webinars?|community|careers|jobs|members?|subscri\w*|security|system|mailer|campaigns?|no)@|@(.*\.)?(mailchimp|sendgrid|hubspot\w*|substack|linkedin|facebookmail|googlegroups|beehiiv|mailgun|constantcontact|mcsv|mcdlv|klaviyo\w*)\.|@(news|email|e|em|mail|mailing|marketing|info|updates?|notify|lists?|t|go|reply)\.", re.I)
ROLE = re.compile(r"^(info|hello|hi|team|support|help|sales|billing|accounts?|orders?|service|events?|talent|recruit\w*|admin|office|contact|mail|e?mails?)@", re.I)  # a small firm writes from these too
ASKS = re.compile(r"\b(quot(e|es|ation)|pric(e|es|ing)|cost|estimate|budget|enquir\w+|inquir\w+|interested|availab\w+|book(ing)?|proposal|hire|order|looking for|can you|could you|do you|would you|how much|need(s|ed)?|help with|referred|recommended)\b|[$\u00a3\u20ac]\s?\d|\?", re.I)
FORM = re.compile(r"(contact|web|quote|booking|enquiry|inquiry|lead)\s*(form|page|request)|form (submission|entry|response)|new (lead|enquiry|inquiry|submission|quote|booking|message from)|(quote|booking|estimate) request", re.I)
PITCH = re.compile(r"unsubscribe|view (this|it) (email |mail )?in (your )?browser|opt[ -]?out|quick (call|chat)\b|\b(seo|backlinks?|guest post|webinar|newsletter|rank(ing)?s? (higher|on google))\b", re.I)
ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _addr(x):
    if isinstance(x, dict):
        x = x.get("emailAddress") or x.get("email") or x.get("address") or ""
    m = ADDR.search(str(x or ""))
    return m[0].lower() if m else None


def _name(x):
    if isinstance(x, dict):
        return x.get("displayName") or x.get("name")
    m = re.match(r'^\s*"?([^"<@]+?)"?\s*<', str(x or ""))
    return m[1] if m else None


def _when(x):
    if isinstance(x, dict):
        x = x.get("dateTime") or x.get("date")
    if not x:
        return None
    s = str(x)
    if s.isdigit():
        return datetime.fromtimestamp(int(s) / 1000, timezone.utc)
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            d = parsedate_to_datetime(s)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except Exception:
            return None


def _walk(x):
    """Any object that looks like a mail thread, a lone message or an event, wherever it is nested."""
    if isinstance(x, list):
        for y in x:
            yield from _walk(y)
    elif isinstance(x, dict):
        if isinstance(x.get("messages"), list):
            yield "thread", x
        elif x.get("start") and ("attendees" in x or "summary" in x):
            yield "event", x
        elif x.get("sender") or x.get("from"):
            yield "thread", {"id": x.get("threadId") or x.get("id"), "messages": [x]}
        else:
            for y in x.values():
                if isinstance(y, (list, dict)):
                    yield from _walk(y)


def scan(files, me, now=None):
    now = now or datetime.now(timezone.utc)
    me = {a.lower() for a in me}
    mine = {a.split("@")[1] for a in me} - FREE
    P, forms, threads, events, skipped, bad = {}, [], {}, {}, {"automated": 0, "you never wrote to": 0, "colleagues": 0}, []
    new = {}  # who wrote, by address: the first words and the marks of a mailing
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
            data = json.loads(text[min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [0]):])
        except ValueError:
            bad.append(p)
            continue
        for kind, x in _walk(data):
            if kind == "thread":
                threads.setdefault(x.get("id"), {}).update({(m.get("id") or n): m for n, m in enumerate(x["messages"]) if isinstance(m, dict)})
            else:
                events[x.get("id") or len(events)] = x

    def person(a, name=None):
        q = P.setdefault(a, {"email": a, "name": None, "threads": set(), "in": 0, "out": 0, "last_in": None, "last_out": None, "first": None, "met": 0, "last_met": None, "next_meeting": None, "subjects": []})
        if name and not q["name"] and "@" not in name:
            q["name"] = name.strip()
        return q
    ends = {}  # who had the last word in each thread, whoever it was addressed to
    for tid, ms in threads.items():
        for m in sorted(ms.values(), key=lambda m: str(_when(m.get("internalDate") or m.get("date")) or "")):
            t, frm = _when(m.get("internalDate") or m.get("date")), _addr(m.get("sender") or m.get("from"))
            if not frm or not t:
                continue
            names = {_addr(n): _name(n) for n in m.get("addressDisplayNames") or []}
            to = [y for k in ("toRecipients", "ccRecipients", "to", "cc") for y in (m.get(k) if isinstance(m.get(k), list) else [m[k]] if m.get(k) else [])]
            if tid not in ends or t >= ends[tid][0]:
                ends[tid] = (t, frm in me or "SENT" in (m.get("labelIds") or []))
            sent = frm in me or "SENT" in (m.get("labelIds") or [])
            who = [(a, names.get(a) or _name(y)) for y in to for a in [_addr(y)] if a and a not in me] if sent else [(frm, names.get(frm) or _name(m.get("sender") or m.get("from")))]
            if not sent:
                back = next((a for k in ("replyTo", "replyToRecipients", "reply_to", "reply-to", "Reply-To") for y in (m.get(k) if isinstance(m.get(k), list) else [m.get(k)]) for a in [_addr(y)] if a), None)
                robot, words = ROBOT.search(frm), str(m.get("snippet") or m.get("body") or m.get("plaintextBody") or "")
                if FORM.search(str(m.get("subject") or "")):  # a form on their website: the one who filled it in is not the sender
                    inside = back if back and back != frm else next((a for a in ADDR.findall(words) if a.lower() not in me and a.lower() != frm and not ROBOT.search(a)), None)
                    if inside and inside.lower() not in me:
                        who = [(inside.lower(), None)]
                    elif robot:
                        forms.append({"from": frm, "at": t, "subject": str(m.get("subject") or ""), "words": words})
                x = new.setdefault(who[0][0], {"n": 0, "words": "", "bulk": False})
                x["n"] += 1
                x["words"] = x["words"] or words
                x["bulk"] |= bool({"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "SPAM", "TRASH"} & set(m.get("labelIds") or [])) or bool(m.get("listUnsubscribe") or m.get("List-Unsubscribe"))
            for a, n in who:
                q = person(a, n)
                q["threads"].add(tid)
                q["out" if sent else "in"] += 1
                k = "last_out" if sent else "last_in"
                q[k] = max(filter(None, (q[k], t)))
                q["first"] = min(filter(None, (q["first"], t)))
                s = re.sub(r"^((re|fwd?|aw|sv)\s*:\s*)+", "", str(m.get("subject") or ""), flags=re.I).strip()
                if s and s not in q["subjects"]:
                    q["subjects"].append(s)
    for e in events.values():
        t = _when(e.get("start"))
        if not t or e.get("status") == "cancelled":
            continue
        for y in e.get("attendees") or []:
            a = _addr(y)
            if not a or a in me or (isinstance(y, dict) and (y.get("self") or y.get("resource") or y.get("responseStatus") == "declined")):
                continue
            q = person(a, _name(y))
            if t <= now:
                q["met"] += 1
                q["last_met"] = max(filter(None, (q["last_met"], t)))
            elif not q["next_meeting"] or t < q["next_meeting"]:
                q["next_meeting"] = t
            q["first"] = min(filter(None, (q["first"], t)))
            s = str(e.get("summary") or "").strip()
            if s and s not in q["subjects"]:
                q["subjects"].append(s)
    out, cold = [], []
    for a, q in P.items():
        dom = a.split("@")[1]
        if ROBOT.search(a):
            skipped["automated"] += 1
            continue
        if dom in mine:
            skipped["colleagues"] += 1
            continue
        if not q["out"] and not q["met"] and not q["next_meeting"]:
            skipped["you never wrote to"] += 1
            x, about = new.get(a) or {"n": 0, "words": "", "bulk": False}, " ".join(q["subjects"])
            if q["last_in"] and not x["bulk"] and not BULK.search(a) and not PITCH.search(about + " " + x["words"]) and (ASKS.search(about + " " + x["words"]) or not ROLE.search(a)):
                cold.append({"email": a, "name": q["name"], "last": q["last_in"], "days_ago": (now - q["last_in"]).days, "mails": x["n"], "asks": bool(ASKS.search(about + " " + x["words"]) or FORM.search(about)), "subjects": q["subjects"], "words": " ".join(x["words"].split())[:200]})
            continue
        last = max(filter(None, (q["last_in"], q["last_out"], q["last_met"])), default=None)
        ago = (now - last).days if last else 0
        two = bool(q["in"] and q["out"])
        q.update(domain=None if dom in FREE else dom, last=last, days_ago=ago, two_way=two,
                 ball="yours" if two and q["last_in"] > q["last_out"] and any(not ends[x][1] for x in q["threads"] if x in ends) else "theirs" if q["out"] and (not q["last_in"] or q["last_out"] > q["last_in"]) else None,
                 score=round((3 * two + min(len(q["threads"]), 6) + 2 * min(q["met"], 4) + 4 * bool(q["next_meeting"])) * (1 if ago <= 30 else .7 if ago <= 90 else .4 if ago <= 180 else .2), 2))
        out.append(q)
    out.sort(key=lambda q: (-q["score"], q["days_ago"]))
    cold += [{"email": x["from"], "name": "a form", "last": x["at"], "days_ago": (now - x["at"]).days, "mails": 1, "asks": True, "subjects": [x["subject"]], "words": " ".join(x["words"].split())[:200]} for x in forms]
    cold.sort(key=lambda x: (not x["asks"], x["days_ago"]))
    return out, skipped, {"threads": len(threads), "events": len(events), "unreadable": bad, "never_answered": cold}


def cmd_scan(a, c, m):
    ps, skipped, n = scan(a.files, a.me)
    cold = n.pop("never_answered")
    iso = lambda t: t.date().isoformat() if t else None
    known = {}
    if c:
        for i, r in c.recs.items():
            if not r["deleted"] and r["o"] in c.objects:
                for f, d in c.objects[r["o"]]["fields"].items():
                    if d["type"] == "email":
                        for v in m.as_list(r["f"].get(f)):
                            known[v] = i
    if a.json:
        m.dump({"read": n, "left_out": skipped, "people": [dict(q, threads=sorted(map(str, q["threads"])), known=known.get(q["email"]), **{k: iso(q[k]) for k in ("last_in", "last_out", "first", "last_met", "next_meeting", "last")}) for q in ps[:a.limit]],
                "never_answered": [dict(x, last=iso(x["last"]), known=known.get(x["email"])) for x in cold[:a.limit]]})
        return broken(n, m)
    print("read %d threads and %d events. Left out: %s" % (n["threads"], n["events"], ", ".join("%d %s" % (v, k) for k, v in skipped.items())))
    print("%d people you deal with, most active first:\n" % len(ps))
    rows = [[q["name"] or "", q["email"], len(q["threads"]), "%d/%d" % (q["in"], q["out"]), q["met"] or "", iso(q["last"]), {"yours": "you owe a reply", "theirs": "waiting on them"}.get(q["ball"], ""),
             iso(q["next_meeting"]) or "", "yes" if q["email"] in known else "", "; ".join(q["subjects"][-2:])] for q in ps[:a.limit]]
    print(m.table(["name", "email", "threads", "in/out", "met", "last", "ball", "next meeting", "in crm", "about"], rows, 50))
    if len(ps) > a.limit:
        print("and %d more (raise --limit)" % (len(ps) - a.limit))
    if cold:
        top = cold[:15]
        print("\nThey wrote and were never answered, as far as these files show. %d of the %d look like a person; the likeliest first:\n" % (len(cold), skipped["you never wrote to"] or len(cold)))
        print(m.table(["name", "email", "last", "days", "about", "first words"], [[x["name"] or "", x["email"], iso(x["last"]), x["days_ago"], "; ".join(x["subjects"][-2:]), x["words"]] for x in top], 70))
        if len(cold) > len(top):
            print("and %d more (--json has them)" % (len(cold) - len(top)))
    broken(n, m)


def broken(n, m):
    """A result that was cut off must not pass for an empty one."""
    if n["unreadable"]:
        raise m.CrmError("could not read %s: cut off, or not JSON. What is above leaves %s out; fetch again" % (", ".join(n["unreadable"]), "it" if len(n["unreadable"]) == 1 else "them"))
