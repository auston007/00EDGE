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
ENDM = re.compile(r"<EndMission> Ending mission for player\. MissionId\[" + ID + r"\].*?CompletionType\[(\w+)\]")
LEFT = re.compile(r"<PlayerLeft> Received PlayerLeft push message for: mission_id " + ID + r" - player_id (\d+)")
ME = re.compile(r"(?:Added to DataBank of Player|PlayerId): ?\w*\[?(\d{12})\]?")
SHARED = re.compile(r"<MissionShared> Received share push message: ownerId\[(\d+)\] - missionId\[" + ID + r"\]")
MARK = re.compile(r"Creating objective marker: missionId \[" + ID + r"\].*?contractDefinitionId\[" + ID + r"\]")
REP = re.compile(r"\[(\d+ Rep[^\]]*)\]")

lock = threading.Lock()
active = {}      # mission id -> {title, rep, bp, since, objective}
recent = []      # newest last: {title, state, ts}
counts = {"completed": 0, "failed": 0, "ended": 0}
pending = None   # an objective notification whose mission id is on the next line
objres = {}      # objective id -> text as the game wrote it in a notification (names filled in)
objraw = {}      # objective id -> text from the mission log (may hold ~mission(Name) placeholders)
defs = {}        # mission id -> contract definition id (the game logs this around when a contract is accepted)
shared = {}      # mission id -> owner id, for contracts another player shared with you
objs = {}        # mission id -> {objective id: state}, newest update last, only objectives the player can see


me = [None]   # your own player id, learned from your own log lines


def reset():
    """A new game launch: nothing from the last one is still open."""
    global pending
    with lock:
        active.clear()
        recent.clear()
        objres.clear()
        objraw.clear()
        objs.clear()
        shared.clear()
        defs.clear()
        crew_seen.clear()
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
    if "contractDefinitionId[" in line and (m := MARK.search(line)):
        with lock:
            defs[m[1]] = m[2]
            if m[1] in active:
                active[m[1]]["defid"] = m[2]
        return
    if "<MissionShared>" in line and (m := SHARED.search(line)):
        with lock:
            shared[m[2]] = m[1]
            if m[2] in active:
                active[m[2]]["shared"] = True
        return
    if "Added notification" in line:
        if m := ACCEPT.search(line):
            title = m[1].strip()
            rep = REP.search(line)
            with lock:
                cur = active.setdefault(m[2], {"objective": None, "since": ts})
                cur.update(title=title, rep=rep[1] if rep else None, bp="[BP]" in line, shared=m[2] in shared, defid=defs.get(m[2]))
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
    if "PlayerId[" in line and "<EndMission>" in line and (m := re.search(r"PlayerId\[(\d+)\]", line)):
        me[0] = m[1]
    elif "Added to DataBank of Player:" in line and (m := re.search(r"Player: \w+\[(\d+)\]", line)):
        me[0] = m[1]
    if "<PlayerLeft>" in line and (m := LEFT.search(line)):
        # you were dropped from this contract. The game does this in one burst for every open contract when you change
        # server or shard, and it sends no end message, so without this they stay in the Open list forever.
        if me[0] and m[2] == me[0]:
            _finish(m[1], "ended", ts, need_open=True)
        return
    if "<EndMission>" in line and (m := ENDM.search(line)):
        # the game writes this when you leave a contract (CompletionType Abandon) and it sends no MissionEnded for it,
        # so without this an abandoned contract would stay in the open list for the rest of the session
        if m[2] != "Complete":
            _finish(m[1], "ended" if m[2] == "Abandon" else "failed", ts, need_open=True)
        return
    if m := ENDED.search(line):
        state = m[2]
        _finish(m[1], "completed" if state == "COMPLETED" else "failed" if state == "FAILED" else "ended", ts)


def _finish(mid, key, ts, need_open=False):
    """Close a contract once: whichever end message comes first wins, a second one for the same id is ignored."""
    if True:
        with lock:
            if mid not in active and any(r["id"] == mid for r in recent[-12:]):
                return
            cur = active.pop(mid, None)
            objs.pop(mid, None)
            if need_open and cur is None:
                return   # not a contract we saw accepted: nothing to close
            counts[key] += 1
            c_ = cur or {}
            recent.append({"id": mid, "title": c_.get("title") or "Contract", "state": key, "ts": ts, "rep": c_.get("rep"), "bp": c_.get("bp"), "since": c_.get("since"), "objective": c_.get("objective"), "shared": bool(c_.get("shared")), "defid": c_.get("defid")})
            del recent[:-40]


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


_idx = {"n": -1, "map": {}}


def _text(t):
    t = re.sub(r"</?EM\d>", "", str(t or "")).replace("\\n", "\n")
    t = re.sub(r"\[([A-Z_ ]+)\]", lambda m: "(" + m[1].lower().replace("_", " ") + ")", t)
    return t.strip()


def descriptions():
    """contract definition id -> description, from the same game data the rep reader keeps (nothing extra is downloaded)."""
    try:
        import rep
        rows = rep.DATA.get("contracts") or []
    except Exception:
        return {}
    if _idx["n"] != len(rows):
        m = {}
        for c in rows:
            d = _text(c.get("description"))
            if not d:
                continue
            m[c.get("id")] = d
            ids = c.get("contractDefinitionIds")
            for i in (ids if isinstance(ids, list) else []):
                m[i] = d
        _idx["n"], _idx["map"] = len(rows), m
    return _idx["map"]


crew_seen = {}   # mission id -> last crew list seen, so a finished contract still shows who was on it


def with_descriptions(crew=None, now=None, shared=None):
    """crew: everyone who joined each mission (kept for finished ones). now: who is on each mission right now."""
    out = summary()
    crew_seen.update(crew or {})
    d = descriptions()
    for row in out["active"]:
        row["crew"] = (now or {}).get(row.get("id")) or []
        row["sharedBy"] = (shared or {}).get(row.get("id")) or ""
        row["left"] = [n for n in (crew_seen.get(row.get("id")) or []) if n not in row["crew"]]   # were on it, are not now
    for row in out["recent"]:
        row["crew"] = crew_seen.get(row.get("id")) or []
        row["sharedBy"] = (shared or {}).get(row.get("id")) or ""
    for row in out["active"] + out["recent"]:
        row["description"] = d.get(row.get("defid")) or ""
    return out


def brief():
    """Tiny summary for the live state: lets the panel announce a new contract, a new objective, or a finished one."""
    with lock:
        return {"done": counts["completed"], "open": len(active),
                "obj": {k: [v.get("title"), _current(k, v.get("objective"))] for k, v in active.items()}}
