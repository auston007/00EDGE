"""Contract rewards seen in the game log: blueprints received and reward items earned.

Only reads Game.log and logbackups (plain text the game writes). The game does not log aUEC payouts or the names of
reward items, only "Received Blueprint: <name>" and "You've Earned: N Rewards" (or a named reward such as MG Scrip),
so that is what is counted. Entries are kept in app/.tmp/rewards.json, keyed by timestamp and text, so reading the same
log twice never counts anything twice.
"""
import json
import os
import pathlib
import re
import threading
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
FILE = ROOT / ".tmp" / "rewards.json"
TS = re.compile(r"^<(\d{4}-\d\d-\d\dT[\d:.]+Z)>")
BLUEPRINT = re.compile(r'Added notification "Received Blueprint: (.+?): " \[')
EARNED = re.compile(r'Added notification "You\'ve Earned: (.*?)\s*$')
CONTRACT = re.compile(r'Added notification "Contract Complete: (.+?) <EM4>')
PREFILTER = re.compile(r'Added notification "(Received Blueprint|You.ve Earned|Contract Complete)')

lock = threading.Lock()
entries = []          # oldest first: {k, ts, kind ("bp" or "rw"), name, n, contract, s (session)}
keys = set()
seeded = False
current_session = None
last_contract = None  # (name, seconds)


def _secs(ts):
    return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def load():
    global seeded
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    with lock:
        entries[:] = [e for e in data.get("entries", []) if isinstance(e, dict) and "k" in e]
        keys.clear()
        keys.update(e["k"] for e in entries)
        seeded = bool(data.get("seeded"))


def save():
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with lock:
            text = json.dumps({"seeded": seeded, "entries": entries[-5000:]})
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError:
        pass


def feed(line, session=None):
    """Look at one Game.log line. Returns True when it added something new."""
    global last_contract, current_session
    if session is not None:
        current_session = session
    if not PREFILTER.search(line):
        return False
    at = TS.match(line)
    if not at:
        return False
    ts, secs = at[1], _secs(at[1])
    if m := CONTRACT.search(line):
        last_contract = (m[1].strip(), secs)
        return False
    if m := BLUEPRINT.search(line):
        kind, name, n = "bp", m[1].strip(), 1
    elif m := EARNED.search(line):
        name = m[1].strip()
        count = re.match(r"(\d+) Rewards?$", name)
        kind, n = "rw", (int(count[1]) if count else 1)
    else:
        return False
    key = "%s|%s|%s" % (ts, kind, name)
    with lock:
        if key in keys:
            return False
        keys.add(key)
        contract = last_contract[0] if last_contract and 0 <= secs - last_contract[1] <= 30 else None
        entries.append({"k": key, "ts": ts, "kind": kind, "name": name, "n": n, "contract": contract, "s": session or current_session})
    save()
    return True


def seed(logdir):
    """Once: read the older logs in logbackups so the all-time total starts with what is already there."""
    global seeded
    if seeded:
        return
    try:
        files = sorted(pathlib.Path(logdir).glob("logbackups/*.log"))
    except OSError:
        files = []
    for path in files:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "Added notification" in line:
                        feed(line, session=path.name)
        except OSError:
            continue
    with lock:
        seeded = True
    save()


def summary():
    """Totals for this game session, today and all time, each with its own breakdown and newest entries."""
    today = datetime.now().date()
    with lock:
        snap = sorted(entries, key=lambda e: e["ts"])   # oldest logs can be read after newer ones: order by time, not by arrival
        sess = current_session
    out = {k: {"bp": 0, "rw": 0, "bps": {}, "rws": {}, "recent": []} for k in ("session", "today", "all")}
    for e in snap:
        n = e.get("n", 1)
        wins = ["all"]
        if sess and e.get("s") == sess:
            wins.append("session")
        try:
            if datetime.fromtimestamp(_secs(e["ts"])).date() == today:
                wins.append("today")
        except ValueError:
            pass
        for w in wins:
            o = out[w]
            if e["kind"] == "bp":
                o["bp"] += n
                o["bps"][e["name"]] = o["bps"].get(e["name"], 0) + 1
            else:
                o["rw"] += n
                o["rws"][e["name"]] = o["rws"].get(e["name"], 0) + 1
            o["recent"].append({k: e.get(k) for k in ("ts", "kind", "name", "n", "contract")})
    for o in out.values():
        o["bps"] = sorted(o["bps"].items(), key=lambda kv: (-kv[1], kv[0]))[:80]
        o["rws"] = sorted(o["rws"].items(), key=lambda kv: (-kv[1], kv[0]))[:40]
        o["recent"] = o["recent"][-40:][::-1]
    return out


def blueprint_names():
    """Every blueprint name ever received, from the whole ledger (the summary only lists the top 80)."""
    with lock:
        return sorted({e["name"] for e in entries if e.get("kind") == "bp"})
