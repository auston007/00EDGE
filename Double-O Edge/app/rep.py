"""ESTIMATED in-game faction reputation: finished contracts in the game logs x reward amounts from SCMDB.

It only reads Game.log / logbackups and downloads SCMDB's published data file. It is an estimate: it can't see
anything older than the logs, contracts shared to you without an ID or who else was on those, rep decay, wipes or other changes.
"""
import datetime, json, pathlib, re, threading, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
CACHE = ROOT / ".tmp" / "rep"
START = ROOT.parent / "rep_start.json"   # optional: {"_wipe": "2026-05-13T00:00:00Z", "Faction name": {"points": 2200, "as_of": "2026-12-05T00:00:00Z"}}
SET = ROOT.parent / "rep_set.json"       # written when you read a faction from mobiGlas on the Edge
try:
    VERSION = (ROOT.parent / "version.txt").read_text().strip() or "?"
except OSError:
    VERSION = "?"
SNAPSHOT = ROOT / "scmdb-snapshot.json"   # factions and rank ladders only; lets manual setup work with no internet
WAKE = threading.Event()                 # recount right away after a save
DATA = {}
SOURCE = "https://raw.githubusercontent.com/KrovaxCode/SCMDB_DATA/main/data/"
MARK = re.compile(rb"Creating objective marker: missionId \[([0-9a-f-]+)\].*?contractDefinitionId\[([0-9a-f-]+)\]")
END = re.compile(rb"^<([^>]+)>.*<EndMission>.*?MissionId\[([0-9a-f-]+)\].*?CompletionType\[(\w+)\]")
SHARE = re.compile(rb"<MissionShared> Received share push message: ownerId\[(\d+)\] - missionId\[([0-9a-f-]+)\]")   # a friend shared their contract to you
JOIN = re.compile(rb"<PlayerJoined>.*?mission_id ([0-9a-f-]+) - player_id (\d+)")   # someone else on your contract


def download(name):
    req = urllib.request.Request(SOURCE + name, headers={"User-Agent": "double-o-edge (personal widget)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def game_data():
    """SCMDB's current LIVE file, re-checked once a day; falls back to the saved copy when offline."""
    CACHE.mkdir(parents=True, exist_ok=True)
    saved = CACHE / "scmdb.json"
    if not saved.exists() or time.time() - saved.stat().st_mtime > 86400:
        try:
            live = next(v for v in json.loads(download("versions.json")) if "-live." in v["version"])
            raw = download(live["file"])
            json.loads(raw)
            saved.write_bytes(raw)
        except Exception:
            if not saved.exists():
                return json.loads(SNAPSHOT.read_text(encoding="utf-8"))   # offline first run: no contract data, but ranks can be set by hand
    return json.loads(saved.read_bytes())


def scan(path, entry):
    """Add new mission lines from one log to its cache entry, continuing where the last read stopped."""
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(120).decode("latin-1")
        if "shared" not in entry or entry.get("head") != head or size < entry.get("pos", 0):
            entry.clear()
            entry.update(head=head, pos=0, marks={}, ends={}, joins={}, shared={})
        f.seek(entry["pos"])
        for line in f:
            if not line.endswith(b"\n"):
                break  # half-written line, read it next time
            entry["pos"] += len(line)
            if b"contractDefinitionId[" in line and (m := MARK.search(line)):
                entry["marks"][m[1].decode()] = m[2].decode()
            elif b"<EndMission>" in line and (m := END.search(line)):
                entry["ends"][m[2].decode()] = [m[3].decode(), m[1].decode()]
            elif b"<MissionShared>" in line and (m := SHARE.search(line)):
                entry["shared"][m[2].decode()] = m[1].decode()
            elif b"<PlayerJoined>" in line and (m := JOIN.search(line)):
                others = entry["joins"].setdefault(m[1].decode(), [])
                if m[2].decode() not in others:
                    others.append(m[2].decode())


LOGS = {}   # the scanned logs, so a new reading can be checked against them


def party_share(mission, joins, shared, split):
    """What to divide this contract's rep by. Party = you + whoever joined + the owner when it was shared to you.
    split "equal": everyone gets reward / party.  split "owner": the owner gets it all, everyone else reward / party."""
    size = 1 + len(joins.get(mission, ())) + (1 if mission in shared else 0)
    return 1 if split == "owner" and mission not in shared else size


def gains(data, logs, faction, scope_name, t0, t1, split):
    """Rep points the logs say this track earned between two times, under one way of splitting."""
    contracts = {}
    for c in data["contracts"] + data["legacyContracts"]:
        for cid in [c["id"], *(c.get("contractDefinitionIds") or [])]:
            contracts[cid] = c
    marks, ends, joins, shared = {}, {}, {}, {}
    for entry in logs.values():
        marks.update(entry.get("marks", {}))
        ends.update(entry.get("ends", {}))
        shared.update(entry.get("shared", {}))
        for mission, others in entry.get("joins", {}).items():
            joins.setdefault(mission, set()).update(others)
    total = 0
    for mission, (how, when) in ends.items():
        c = contracts.get(marks.get(mission))
        if how not in ("Complete", "Fail") or not c or not (t0 < when <= t1):
            continue
        share = party_share(mission, joins, shared, split) if how == "Complete" else 1
        i = c.get("factionRewardsIndex")
        rewards = (data["factionRewardsPools"][i] if i is not None else []) if how == "Complete" else c.get("factionRewards_fail") or []
        for r in rewards:
            if data["factions"].get(r["factionGuid"], {}).get("name") == faction and data["scopes"].get(r["scopeGuid"], {}).get("scopeName") == scope_name:
                total += (1 if how == "Complete" else -1) * round(abs(r["amount"]) / share)
    return total


def calibrate(key, before, after, logs):
    """Two readings of the same track let us check which split the game really uses; the closer one is kept."""
    if not (before and DATA and logs):
        return None
    faction, _, scope_name = key.partition("|")
    actual = after["points"] - before["points"]
    mine = {m: gains(DATA, logs, faction, scope_name, before["as_of"], after["as_of"], m) for m in ("equal", "owner")}
    if mine["equal"] == mine["owner"]:
        return None   # no shared contracts in between, so this reading can't tell them apart
    best = min(mine, key=lambda m: abs(mine[m] - actual))
    try:
        with (ROOT / ".tmp" / "debug.log").open("a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S") + " rep split check %s: actual %+d, equal %+d, owner %+d -> %s\n" % (key, actual, mine["equal"], mine["owner"], best))
    except OSError:
        pass
    return best


def estimate(data, logs, start):
    contracts = {}
    for c in data["contracts"] + data["legacyContracts"]:
        for cid in [c["id"], *(c.get("contractDefinitionIds") or [])]:
            contracts[cid] = c
    marks, ends, joins, shared = {}, {}, {}, {}
    split = start.get("_split", "equal")
    for entry in logs.values():
        shared.update(entry.get("shared", {}))
        marks.update(entry.get("marks", {}))
        ends.update(entry.get("ends", {}))
        for mission, others in entry.get("joins", {}).items():
            joins.setdefault(mission, set()).update(others)

    bases = {}   # (faction, track) -> starting number; keys are "Faction" (+ "scope") or "Faction|scope"
    for key, base in start.items():
        if isinstance(base, dict) and "points" in base:
            name, _, scope_name = key.partition("|")
            bases[(name, scope_name or base.get("scope", "FactionReputation"))] = base

    points, counted, unknown, dates, moves = {}, 0, 0, [], []
    # factions with a starting number are listed even before the next contract for them
    ids = {f.get("name"): guid for guid, f in data["factions"].items()}
    for name, scope_name in bases:
        for scope_id, scope in data["scopes"].items():
            if scope["scopeName"] == scope_name and name in ids:
                points[(name, scope_id)] = 0
    for mission, (how, when) in ends.items():
        if how not in ("Complete", "Fail") or when < start.get("_wipe", ""):
            continue
        c = contracts.get(marks.get(mission))
        if not c:
            unknown += how == "Complete"
            continue
        share = 1
        if how == "Complete":
            share = party_share(mission, joins, shared, split)
            i = c.get("factionRewardsIndex")
            rewards, sign = (data["factionRewardsPools"][i] if i is not None else []), 1
            counted += 1
            dates.append(when)
        else:
            rewards, sign = c.get("factionRewards_fail") or [], -1
        for r in rewards:
            name = data["factions"].get(r["factionGuid"], {}).get("name", "Unknown faction")
            base = bases.get((name, data["scopes"].get(r["scopeGuid"], {}).get("scopeName")), {})
            if when <= base.get("as_of", ""):
                continue  # already included in the starting number the player gave
            key = (name, r["scopeGuid"])
            floor = -base.get("points", 0)  # a penalty can't take the total below zero
            old = points.get(key, 0)
            points[key] = max(floor, old + sign * round(abs(r["amount"]) / share))
            moves.append((when, name, r["scopeGuid"], points[key] - old))

    rows = []
    for (name, scope_id), got in points.items():
        scope = data["scopes"].get(scope_id)
        if not scope:
            continue
        ranks = sorted(scope["ranks"], key=lambda r: r["minReputation"])
        total = max(0, got + bases.get((name, scope["scopeName"]), {}).get("points", 0))
        now = [r for r in ranks if r["minReputation"] <= total] or ranks[:1]
        later = [r for r in ranks if r["minReputation"] > total]
        low, high = now[-1]["minReputation"], later[0]["minReputation"] if later else None
        rows.append({"faction": name, "track": scope["displayName"], "scope": scope["scopeName"], "points": total, "rank": now[-1]["name"],
                     "next": later[0]["name"] if later else None, "toNext": high - total if later else 0,
                     "pct": round(100 * (total - low) / (high - low)) if later else 100})
    rows.sort(key=lambda r: -r["points"])
    # rep over time: one value per day per track, from the same contract events the estimate adds up
    series = {}
    for when, name, scope_id, delta in sorted(moves):
        scope = data["scopes"].get(scope_id)
        if not scope or not delta:
            continue
        base = bases.get((name, scope["scopeName"]), {}).get("points", 0)
        cur = series.setdefault((name, scope["displayName"]), {"base": base, "cum": 0, "days": {}})
        cur["cum"] += delta
        cur["days"][when[:10]] = max(0, base + cur["cum"])
    history = []
    newest = max((d for cur in series.values() for d in cur["days"]), default=None)
    cutoff = (datetime.date.fromisoformat(newest) - datetime.timedelta(days=45)).isoformat() if newest else ""
    for (name, track), cur in series.items():
        days = sorted(cur["days"].items())
        before = [v for d, v in days if d < cutoff]
        inside = [[d, v] for d, v in days if d >= cutoff][-30:]
        if inside:
            history.append({"faction": name, "track": track, "pts": inside, "gain": inside[-1][1] - (before[-1] if before else cur["base"])})
    history.sort(key=lambda h: -h["gain"])
    return {"history": history[:6], "rows": rows, "counted": counted, "unknown": unknown, "since": min(dates)[:10] if dates else None}


def catalog():
    """Every faction track a player can have a rank in, with its rank ladder (for setting one by hand)."""
    data = DATA or json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    seen, out = set(), []
    for pool in data.get("factionRewardsPools", []):
        for r in pool:
            name, scope = data["factions"].get(r.get("factionGuid"), {}).get("name"), data["scopes"].get(r.get("scopeGuid"))
            if name and scope and (name, scope["scopeName"]) not in seen:
                seen.add((name, scope["scopeName"]))
                ranks = sorted(scope["ranks"], key=lambda k: k["minReputation"])
                out.append({"faction": name, "scope": scope["scopeName"], "track": scope["displayName"],
                            "ranks": [{"name": k["name"], "min": k["minReputation"]} for k in ranks]})
    return sorted(out, key=lambda t: (t["faction"], t["track"]))


def manual_set(faction, scope_name, rank, pct):
    """Save a rank the player typed in: points = the rank's starting number plus pct% of the way to the next rank."""
    track = next((t for t in catalog() if t["faction"] == faction and t["scope"] == scope_name), None)
    if not track:
        return {"error": "Unknown faction"}
    i = next((n for n, k in enumerate(track["ranks"]) if k["name"] == rank), None)
    if i is None:
        return {"error": "Unknown rank"}
    low = track["ranks"][i]["min"]
    high = track["ranks"][i + 1]["min"] if i + 1 < len(track["ranks"]) else low
    pts = low + round((high - low) * max(0, min(99, int(pct))) / 100) if high > low else low
    save({"faction": faction, "scope": scope_name, "points": pts, "as_of": now(), "manual": True})
    return {"ok": True, "points": pts}


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def saved_numbers():
    """rep_start.json, overridden by whatever was read on the Edge (newer)."""
    start, read = read_json(START), read_json(SET)
    for key in read:
        name, _, scope_name = key.partition("|")
        old = start.get(name)
        if old and old.get("scope", "FactionReputation") == scope_name:
            del start[name]
        start.pop(key, None)
    return {**start, **read}


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def read_screen(state, faction, scope_name):
    """Screenshot mobiGlas and work out where this faction track stands. Nothing is saved yet."""
    import mobi
    row = next((r for r in state.get("rep", {}).get("rows", []) if r["faction"] == faction and r["scope"] == scope_name), None)
    scope = next((s for s in DATA.get("scopes", {}).values() if s["scopeName"] == scope_name), None)
    if not row or not scope:
        return {"error": "That faction isn't in the list any more"}
    taken = now()
    try:
        bars = mobi.grab()
    except Exception as e:
        return {"error": f"Could not take the screenshot: {e}"}
    ranks = sorted(scope["ranks"], key=lambda r: r["minReputation"])
    if not bars or bars[0] > len(ranks):
        return {"error": "No rank bars found. Open mobiGlas > Reputation on this faction, with all ranks showing."}
    return {**mobi.score(bars, ranks, row["points"]), "faction": faction, "scope": scope_name, "as_of": taken}


def save(found):
    read = read_json(SET)
    key = found["faction"] + "|" + found["scope"]
    best = None if found.get("manual") else calibrate(key, read.get(key), found, LOGS)
    if best:
        read["_split"] = best
    read[key] = {"points": found["points"], "as_of": found["as_of"]}
    SET.write_text(json.dumps(read, indent=2), encoding="utf-8")
    WAKE.set()


def run(state, log):
    """Background loop: keeps state["rep"] up to date."""
    state["rep"] = {"status": "reading your old logs...", "rows": []}
    saved = CACHE / "logs.json"
    try:
        logs = json.loads(saved.read_text())
    except Exception:
        logs = {}
    data, checked, last_saved, last_diag = None, 0, None, None
    while True:
        try:
            if time.time() - checked > 3600:
                data, checked = game_data(), time.time()
                DATA.update(data)
            for path in [*sorted(log.parent.glob("logbackups/*.log")), log]:
                try:   # one unreadable or missing log (Game.log doesn't exist until the game has run) must not stop the rest
                    old = logs.get(path.name, {})
                    if "shared" not in old or old.get("pos") != path.stat().st_size:
                        scan(path, logs.setdefault(path.name, {}))
                except OSError:
                    pass
                except Exception as e:
                    logs.pop(path.name, None)
                    print("could not read", path.name, e)
            LOGS.clear(); LOGS.update(logs)
            text = json.dumps(logs)
            if text != last_saved:
                saved.write_text(text)
                last_saved = text
            state["rep"] = estimate(data, logs, saved_numbers())
            files = [path.name for path in [*sorted(log.parent.glob("logbackups/*.log")), log] if path.exists()]
            diag = ("v" + VERSION + " · Game.log: %s (%s) · %d log files read · %d contract starts, %d finished seen · contract data: %s · wipe date %s" % (
                log, "found" if log.exists() else "NOT FOUND", len(files),
                sum(len(e.get("marks", {})) for e in logs.values()), sum(len(e.get("ends", {})) for e in logs.values()),
                "%d contracts" % len(data.get("contracts", [])) if data else "not loaded", saved_numbers().get("_wipe", "none")) + " · party split: " + saved_numbers().get("_split", "equal (not checked yet)"))
            state["rep"]["diag"] = diag
            state["rep"]["log"] = str(log)
            if not log.exists():
                state["rep"]["needFolder"] = True
            if diag != last_diag:
                last_diag = diag
                try:
                    with (ROOT / ".tmp" / "debug.log").open("a", encoding="utf-8") as f:
                        f.write(time.strftime("%H:%M:%S") + " rep: " + diag + "\n")
                except OSError:
                    pass
        except Exception as e:
            state["rep"] = {"status": f"reputation estimate unavailable: {e}", "rows": [], "diag": f"error: {e!r} · Game.log: {log} ({'found' if log.exists() else 'NOT FOUND'})", "needFolder": not log.exists()}
            print(state["rep"]["status"])
        WAKE.wait(15)
        WAKE.clear()
