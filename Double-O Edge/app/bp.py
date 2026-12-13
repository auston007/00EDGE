"""Blueprints by faction: which blueprints each faction's missions can award, at what rank, and which ones you own.

The mission table (blueprints-data.json) is built from the public SCMDB data by Quartermaster's build_bp_data.py.
Owned blueprints come from two places: the "Received Blueprint" lines the helper already reads from Game.log (through the
rewards ledger), and ones ticked by hand on the Edge. Names from the log are matched to the table by display name; a name
that matches nothing, or more than one blueprint, is listed as unmatched and never guessed. Nothing here touches game memory.
"""
import json
import pathlib
import re
import threading

import rewards

ROOT = pathlib.Path(__file__).resolve().parent
DATA = ROOT / "blueprints-data.json"
MANUAL = ROOT / ".tmp" / "owned-blueprints.json"   # {"blueprint name": true}: ticked by hand on the Edge
lock = threading.Lock()
_d = {}


def _data():
    if not _d:
        try:
            _d.update(json.loads(DATA.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            _d.update({"v": "", "bp": [], "f": []})
        _d["norm"] = {}
        for i, n in enumerate(_d["bp"]):
            _d["norm"].setdefault(norm(n), []).append(i)
        _d["facts"] = [_faction(f) for f in _d["f"]]
    return _d


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def match(text):
    """Index of the blueprint a log name means, or None. Exact normalised match first (longest ':' prefix first), then a
    contains/contained-in match for names of 6+ characters that is taken only when exactly one blueprint is the best fit."""
    d = _data()
    parts = str(text).split(":")
    for k in range(len(parts), 0, -1):
        hit = d["norm"].get(norm(":".join(parts[:k])))
        if hit and len(hit) == 1:
            return hit[0]
        if hit:
            return None
    n = norm(parts[0] if len(parts) == 1 else text)
    if len(n) < 6:
        return None
    best, who = 0, []
    for key, idx in d["norm"].items():
        if len(key) >= 6 and (key in n or n in key):
            ov = min(len(key), len(n))
            if ov > best:
                best, who = ov, list(idx)
            elif ov == best:
                who += idx
    return who[0] if len(who) == 1 else None


def _faction(f):
    """blueprint index -> lowest rank needed and the missions that give it at that rank."""
    seen = {}
    for m in f["m"]:
        for b in m["p"]:
            cur = seen.get(b)
            if cur is None or m["x"] < cur["x"]:
                seen[b] = {"x": m["x"], "r": m["r"], "t": [m["t"]]}
            elif m["x"] == cur["x"] and m["t"] not in cur["t"]:
                cur["t"].append(m["t"])
    return seen


def _manual():
    try:
        return json.loads(MANUAL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def owned():
    """({blueprint index: 1 ticked by hand / 2 found in the log}, [log names that could not be matched safely])"""
    d = _data()
    out, lost = {}, []
    for name in rewards.blueprint_names():
        i = match(name)
        if i is None:
            lost.append(name)
        else:
            out[i] = 2
    for name, on in _manual().items():
        i = match(name)
        if on and i is not None and i not in out:
            out[i] = 1
    return out, sorted(set(lost))


def tick(name, on):
    with lock:
        cur = _manual()
        if on:
            cur[name] = True
        else:
            cur.pop(name, None)
        MANUAL.parent.mkdir(parents=True, exist_ok=True)
        MANUAL.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    return {"ok": True}


def overview():
    d = _data()
    own, lost = owned()
    rows = [{"i": i, "n": f["n"], "total": len(d["facts"][i]), "owned": sum(1 for b in d["facts"][i] if b in own)} for i, f in enumerate(d["f"])]
    return {"v": d.get("v"), "factions": rows, "unmatched": lost, "have": len(own), "of": len(d["bp"])}


def faction(i):
    d = _data()
    if not (0 <= i < len(d["f"])):
        return {"error": "no such faction"}
    own, _ = owned()
    groups = {}
    for b, info in d["facts"][i].items():
        g = groups.setdefault((info["x"], info["r"]), [])
        also = [[d["f"][j]["n"], d["facts"][j][b]["r"]] for j in range(len(d["f"])) if j != i and b in d["facts"][j]]
        g.append({"name": d["bp"][b], "own": own.get(b, 0), "m": info["t"][:3], "more": max(0, len(info["t"]) - 3), "also": also})
    out = []
    for (x, r), items in sorted(groups.items()):
        items.sort(key=lambda e: e["name"].lower())
        out.append({"rank": r, "x": x, "items": items})
    return {"i": i, "n": d["f"][i]["n"], "groups": out}
