"""Active contracts, read from Game.log.

The game writes a line when a contract is accepted, when a new objective appears, when one is completed, and when a
mission ends (completed, failed or abandoned). Each carries the mission's id, so the open ones can be listed with the
objective they are on. Reads the log only; the list starts empty with every new game launch and fills as the log is read.
"""
import re
import threading

TS = re.compile(r"^<(\d{4}-\d\d-\d\dT[\d:.]+Z)>")
ID = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
ACCEPT = re.compile(r'Added notification "Contract Accepted:\s+(.*?)(?: <EM4>.*?)?: " \[\d+\] to queue.*?MissionId: \[' + ID + r"\]")
HEAD = re.compile(r'Added notification "(New Objective|Objective Complete): (.*?)(: )?$')
TAIL = re.compile(r'^<[^>]+> : " \[\d+\] to queue.*?MissionId: \[' + ID + r"\], ObjectiveId: \[([0-9a-f-]*)\]")
ONE = re.compile(r'Added notification "(New Objective|Objective Complete): (.*?): " \[\d+\] to queue.*?MissionId: \[' + ID + r"\], ObjectiveId: \[([0-9a-f-]*)\]")
UPSERT = re.compile(r"<ObjectiveUpserted> .*?mission_id " + ID + r" - objective_id (\S+) - state MISSION_OBJECTIVE_STATE_(\w+) - created \d+ - flags=(\S*)")
SHOWN = re.compile(r"<CMissionLogEntry::UpdateActiveObjective> Objective updated id=(\S+), flags=(\S*), hidden=(\d).*?uiDisplay\[Priority=-?\d+\]\[Text=(.*?)\] \[Team_")
ENDED = re.compile(r"<MissionEnded> Received MissionEnded push message for: mission_id " + ID + r" - mission_state MISSION_STATE_(\w+)")
REP = re.compile(r"\[(\d+ Rep[^\]]*)\]")

lock = threading.Lock()
active = {}      # mission id -> {title, rep, bp, since, objective}
recent = []      # newest last: {title, state, ts}
counts = {"completed": 0, "failed": 0, "ended": 0}
pending = None   # an objective notification whose mission id is on the next line
objres = {}      # objective id -> text as the game wrote it in a notification (names filled in)
objraw = {}      # objective id -> text from the mission log (may hold ~mission(Name) placeholders)
objs = {}        # mission id -> {objective id: state}, newest update last, only objectives the player can see


def reset():
    """A new game launch: nothing from the last one is still open."""
    global pending
    with lock:
        active.clear()
        recent.clear()
        objres.clear()
        objraw.clear()
        objs.clear()
        for k in counts:
            counts[k] = 0
        pending = None


def feed(line):
    global pending
    at = TS.match(line)
    if not at:
        return
    ts = at[1]
    if pending:
        kind, text = pending
        if m := TAIL.match(line):
            pending = None
            _objective(m[1], kind, text.strip(), m[2])
            return
        if "[Notice]" in line or "[Error]" in line or "[Warn]" in line:
            pending = None   # a new log event: not the continuation we were waiting for
    if "Added notification" in line:
        if m := ACCEPT.search(line):
            title = m[1].strip()
            rep = REP.search(line)
            with lock:
                cur = active.setdefault(m[2], {"objective": None, "since": ts})
                cur.update(title=title, rep=rep[1] if rep else None, bp="[BP]" in line)
            return
        if m := ONE.search(line):
            _objective(m[3], m[1], m[2].strip(), m[4])
            return
        if m := HEAD.search(line):
            if "to queue" not in line:
                pending = (m[1], m[2])
        return
    if "ObjectiveUpserted" in line and (m := UPSERT.search(line)):
        if "Hidden" not in m[4]:
            with lock:
                o = objs.setdefault(m[1], {})
                o.pop(m[2], None)
                o[m[2]] = m[3]
        return
    if "UpdateActiveObjective" in line and (m := SHOWN.search(line)):
        if m[3] == "0" and m[4] and "UNINITIALIZED" not in m[4]:
            with lock:
                objraw[m[1]] = m[4]
        return
    if m := ENDED.search(line):
        state = m[2]
        with lock:
            cur = active.pop(m[1], None)
            objs.pop(m[1], None)
            key = "completed" if state == "COMPLETED" else "failed" if state == "FAILED" else "ended"
            counts[key] += 1
            recent.append({"title": (cur or {}).get("title") or "Contract", "state": key, "ts": ts})
            del recent[:-12]


def _objective(mission, kind, text, objective_id=""):
    with lock:
        if objective_id:
            objres[objective_id] = text
        cur = active.get(mission)
        if not cur:
            return
        if kind == "New Objective":
            cur["objective"] = text
        elif cur.get("objective") == text:
            cur["objective"] = None   # that one is done


def _plain(text):
    """Mission-log text has ~mission(Name) placeholders when the notification was not seen; make them readable."""
    return re.sub(r"~mission\((\w+)\)", lambda m: re.sub(r"(?<!^)([A-Z])", r" \1", m[1]).lower(), text).strip()


def _current(mission, fallback):
    for oid, state in reversed(list(objs.get(mission, {}).items())):
        if state != "INPROGRESS":
            continue
        text = objres.get(oid) or (_plain(objraw[oid]) if oid in objraw else "")
        if text and not text.endswith(":"):
            return text
    return fallback


def summary():
    with lock:
        rows = [{"id": k, **v, "objective": _current(k, v.get("objective"))} for k, v in active.items()]
        rows.sort(key=lambda r: r["since"])
        return {"active": rows, "counts": dict(counts), "recent": list(reversed(recent))}
