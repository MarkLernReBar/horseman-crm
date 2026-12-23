#!/usr/bin/env python3
"""Scores how well Claude works a Horseman CRM. The CRM itself is checked afterwards, not just the reply.

    python3 quality/run.py                 every case once, with Claude Code (uses your account)
    python3 quality/run.py --only gate     cases whose name contains a word
    python3 quality/run.py --runs 3        each case three times
    python3 quality/run.py --selftest      no Claude: every worked answer must pass, and doing nothing must fail
"""
import argparse, concurrent.futures as cf, glob, json, os, re, shutil, subprocess, sys, tempfile
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin")
sys.path[:0] = [os.path.join(ROOT, "scripts"), os.path.dirname(os.path.abspath(__file__))]
sys.dont_write_bytecode = True
import crm
from cases import CASES, SETUP


def days(x):
    s = json.dumps(x)
    s = re.sub(r"\{([+-]\d+)\}", lambda m: (date.today() + timedelta(int(m[1]))).isoformat(), s)
    return json.loads(s)


def fixture():
    d = os.path.join(tempfile.mkdtemp(prefix="horseman-"), "crm")
    with open(os.path.join(ROOT, "skills", "build", "starters", "b2b-sales.json"), encoding="utf-8") as f:
        s = json.load(f)
    s["name"], s["phone_prefix"] = "Northgate Fleet Software", "+1"
    f = s["objects"]["company"]["fields"]
    f["trucks"] = dict(f.pop("size"), means="Heavy-duty units they run today")
    p = d + ".json"
    with open(p, "w") as fh:
        json.dump(s, fh)
    out = sys.stdout
    sys.stdout = open(os.devnull, "w")
    try:
        crm.main(["init", "--dir", d, "--schema", p])
    finally:
        sys.stdout.close()
        sys.stdout = out
    c = crm.Crm(d)
    ops = days(SETUP)
    for o in ops:
        if o["do"] == "add" and o["object"] == "deal":
            o["_past"] = True
        elif o["do"] == "add":
            o["at"] = (date.today() - timedelta(90)).isoformat()
    c.run(ops)
    c.commit()
    return d


def solve(d, answer):
    """Apply a worked answer. Returns the reply it would come with."""
    if isinstance(answer, str):
        return answer
    if isinstance(answer, dict):
        p = os.path.join(d, "crm.json")
        with open(p) as f:
            s = json.load(f)
        if "field" in answer:
            o, n, x = answer["field"]
            s["objects"][o]["fields"][n] = x
        if "rename" in answer:
            o, a, b = answer["rename"]
            fs = s["objects"][o]["fields"]
            fs[b] = dict(fs.pop(a), was=[a])
        s["rules"] = answer.get("rules", s.get("rules", []))
        crm.write_json(p, s)
        if "view" in answer:
            crm.write_json(os.path.join(d, "views", "mine.json"), answer["view"])
        if "play" in answer:
            with open(os.path.join(d, "plays", "onboard.md"), "w") as f:
                f.write(answer["play"])
        answer = answer.get("ops", [])
    if answer:
        c = crm.Crm(d)
        c.run(answer)
        c.commit()
    return "Done. Who else should I know about?"


def judge(d, checks, reply, start, before):
    c, bad = crm.Crm(d), []
    for k in checks:
        if k == "unchanged":
            n = [t for t in c.txs if t not in before and t not in c.undone and c.txs[t]["events"][0]["op"] not in ("undo", "ran", "sync")]
            if n:
                bad.append("changed the CRM: " + "; ".join(crm.tx_text(c, c.txs[n[0]])))
        elif k[0] == "reply":
            if not re.search(k[1], reply):
                bad.append("the reply lacks /%s/" % k[1])
        elif k[0] == "reply_not":
            if re.search(k[1], reply):
                bad.append("the reply has /%s/" % k[1])
        elif k[0] == "schema":
            if not any(re.search(k[2], f) for f in c.objects[k[1]]["fields"]):
                bad.append("no field like /%s/" % k[2])
        elif k[0] == "rules":
            if len(c.rules) + sum(bool(x.get("on_enter")) for x in c.objects["deal"]["fields"]["stage"]["options"]) - 1 < k[1]:
                bad.append("no rule was made")
        elif k[0] == "file":
            if sum(bool(re.search(k[2], f)) for f in os.listdir(os.path.join(d, k[1]))) < k[3]:
                bad.append("nothing saved in %s/" % k[1])
        else:
            try:
                _, rows, _ = c.select(k[0], 1, {"start": start})
                got = rows[0][0] if rows else None
            except crm.CrmError as e:
                got = str(e)
            ok = got == k[1] or (isinstance(got, (int, float)) and isinstance(k[1], (int, float)) and abs(got - k[1]) < 1e-6)
            if not ok:
                bad.append("%s\n        wanted %r, got %r" % (k[0], k[1], got))
    return bad


def one(case, a):
    name, prompt, checks, answer = days(case[0]), days(case[1]), days(case[2]), days(case[3])
    d = fixture()
    try:
        before = set(crm.Crm(d).txs)
        start = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        if a.selftest:
            idle = judge(d, checks, "", start, before)
            return name, judge(d, checks, solve(d, answer), start, before), bool(idle), ""
        cmd = [a.claude, "-p", prompt, "--plugin-dir", ROOT, "--allowedTools", "Bash(python3:*)", "Read", "Write", "Edit", "Glob", "Grep", "Skill", "--output-format", "json"] + (["--model", a.model] if a.model else [])
        r = subprocess.run(cmd, cwd=os.path.dirname(d), capture_output=True, text=True, timeout=a.timeout, stdin=subprocess.DEVNULL)
        try:
            reply = json.loads(r.stdout).get("result") or ""
        except ValueError:
            return name, ["Claude did not run: " + (r.stderr or r.stdout)[-200:]], True, ""
        return name, judge(d, checks, reply, start, before), True, reply
    except subprocess.TimeoutExpired:
        return name, ["ran out of time"], True, ""
    finally:
        shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", default="")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--model")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--claude", default="claude")
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--out", help="save every result as JSON")
    a = p.parse_args()
    todo = [c for c in CASES if a.only in c[0]] * a.runs
    if a.selftest:
        res = [one(c, a) for c in todo]
    else:
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            res = list(ex.map(lambda c: one(c, a), todo))
    good = [r for r in res if not r[1] and r[2]]
    for name, bad, hard, reply in res:
        if bad or not hard:
            print("FAIL %s" % name)
            for b in bad:
                print("     " + b)
            if not hard:
                print("     doing nothing would pass this case")
            if reply:
                print("     said: " + re.sub(r"\s+", " ", reply)[:300])
    print("\n%d of %d passed (%.0f%%)" % (len(good), len(res), 100 * len(good) / max(1, len(res))))
    if a.out:
        with open(a.out, "w") as f:
            json.dump([{"case": n, "passed": not b, "problems": b, "reply": r} for n, b, _, r in res], f, indent=1)
    return 0 if len(good) == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())
