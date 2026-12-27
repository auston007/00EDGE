"""Patches for friends' copies. A copy only checks when update-url.txt exists next to the launcher.

update-url.txt holds the web folder that has latest.json, for example
https://raw.githubusercontent.com/<name>/<repo>/main/  (the line REPLACE-ME means "not set up yet").
latest.json: {"version": "1.3.1", "notes": "what changed", "zip": "Double-O-Edge-patch-1.3.1.zip", "sha256": "...", "layout": false}
Nothing installs until the player taps UPDATE NOW. Their pairing code, rep numbers, game folder and settings are never touched.
"""
import hashlib, io, json, pathlib, shutil, time, urllib.request, zipfile

ROOT = pathlib.Path(__file__).resolve().parent
TOP = ROOT.parent
URL_FILE = TOP / "update-url.txt"
PUBLIC = "https://raw.githubusercontent.com/auston007/00EDGE/main/"   # where releases are published; used only to LOOK when a copy has no update address
KEEP = {"pair.txt", "rep_set.json", "rep_start.json", "game-folder.txt", "lan-on.txt", "open-browser.txt", "update-url.txt", "edge-data.js", "fleet-file.txt"}
OK_TOP = {"version.txt", "README.txt", "HOW-TO.txt"}   # files at the top level a patch may replace (layout.json only when the release says so)


def base_url():
    try:
        text = URL_FILE.read_text(encoding="utf-8-sig").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    return None if not text.startswith("https://") else text.rstrip("/") + "/"


def fetch(url, limit=30_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "double-o-edge-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("download too big")
    return data


def installed():
    try:
        return (TOP / "version.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        return "0"


def newer(a, b):
    def parts(v):
        return [int(x) for x in str(v).split(".") if x.isdigit()]
    return parts(a) > parts(b)


live = None    # the newest version number seen on the update address, for the panel to show
ahead = None   # files here that differ from the live release (None = identical or unknown); the owner's "ready to push?" signal


def _strip_testing(buttons):
    out = []
    for b in buttons:
        if b.get("testing"):
            continue
        if "popup" in b:
            b = dict(b, popup=dict(b["popup"], buttons=_strip_testing(b["popup"]["buttons"])))
        out.append(b)
    return out


def _layout_same(local, live_bytes):
    a = json.loads(local.decode("utf-8-sig"))
    a["fixed"] = _strip_testing(a["fixed"])
    for mode in a["modes"].values():
        for g in mode["groups"]:
            g["buttons"] = _strip_testing(g["buttons"])
    return a == json.loads(live_bytes.decode("utf-8-sig"))


def compare(info, base):
    """Same version as live: are the files here really the same as the release? Testing buttons don't count."""
    blob = fetch(base + str(info["zip"]).split("/")[-1])
    if hashlib.sha256(blob).hexdigest() != str(info.get("sha256", "")).lower():
        return None   # can't trust it: say nothing
    z = zipfile.ZipFile(io.BytesIO(blob))
    live_files = {}
    for member in z.infolist():
        if member.is_dir():
            continue
        name = member.filename.replace("\\", "/")
        parts = name.split("/")
        if parts[0].endswith("Double-O Edge") and len(parts) > 1:
            parts = parts[1:]
            name = "/".join(parts)
        if ".tmp" in parts or ".." in parts or parts[-1] in KEEP:
            continue
        if name in ("README.txt", "HOW-TO.txt"):
            continue   # documents: they may differ between the owner's folder and the friend package without meaning anything
        if parts[0] in ("app", "Quartermaster", "Shopping List") or name in OK_TOP or name == "layout.json":
            live_files[name] = z.read(member)
    diff = []
    for name, data in live_files.items():
        try:
            mine = (TOP / name).read_bytes()
        except OSError:
            diff.append(name)
            continue
        if name == "layout.json":
            try:
                if not _layout_same(mine, data):
                    diff.append(name)
            except Exception:
                pass
        elif mine != data:
            diff.append(name)
    for sub in ("app", "app/ui"):   # a brand new file here that the release doesn't have
        for f in (TOP / sub).glob("*"):
            if f.is_file() and f.suffix in (".py", ".html", ".js", ".css", ".ps1") and (sub + "/" + f.name) not in live_files:
                diff.append(sub + "/" + f.name)
    return diff or None


def check(current):
    """The newest release if it is newer than ours, else None."""
    global live, ahead
    base = base_url()
    view_only = not base   # the owner's copy has no update address on purpose (it must never update itself): still look, only to show the live number and whether it is ahead
    if view_only:
        base = PUBLIC
    info = json.loads(fetch(base + "latest.json", 100_000))
    live = str(info["version"])
    if view_only:
        try:
            ahead = ["version"] if newer(current, info["version"]) else (None if current != str(info["version"]) else compare(info, base))
        except Exception:
            ahead = None
        return None
    if newer(info["version"], current) and skipped() == str(info["version"]):
        ahead = None
        return None   # the player went back from this release on purpose: don't nag about it until a newer one exists
    if not newer(info["version"], current):
        try:
            ahead = ["version"] if newer(current, info["version"]) else compare(info, base)
        except Exception:
            ahead = None
        return None
    ahead = None
    found = {"version": str(info["version"]), "notes": str(info.get("notes", ""))[:400]}
    if too_old(info, current):
        found["tooOld"] = TOO_OLD
    return found


TOO_OLD = ("This copy is too old to update by itself. Download the newest Double-O Edge from "
           "github.com/auston007/00EDGE (green Code button, Download ZIP), unzip it, and double-click Double-O Edge.vbs in the new folder.")


def too_old(info, current):
    """A release can say "min_version": the oldest copy that can safely install it over itself."""
    need = info.get("min_version")
    return bool(need) and newer(need, current)


def skipped():
    try:
        return (ROOT / ".tmp" / "skip-version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _backups():
    """(version, folder) of every saved copy older than the one installed, newest first."""
    here = installed()
    out = []
    try:
        for d in (ROOT / ".tmp").glob("backup-v*"):
            v = d.name[len("backup-v"):]
            if d.is_dir() and v and newer(here, v):
                out.append((v, d))
    except OSError:
        pass
    out.sort(key=lambda x: [int(n) for n in x[0].split(".") if n.isdigit()], reverse=True)
    return out


def previous():
    """The version "go back" would restore, or None."""
    b = _backups()
    return b[0][0] if b else None


def rollback():
    """Put the files from before the last update back. Returns {"ok": True, "version": ...} or {"error": ...}."""
    b = _backups()
    if not b:
        return {"error": "There is no earlier version saved on this PC."}
    ver, folder = b[0]
    here = installed()
    files = [f for f in folder.rglob("*") if f.is_file()]
    if not files:
        return {"error": "The saved copy is empty, so nothing was changed."}
    for f in files:
        if f.suffix == ".py":
            try:
                compile(f.read_bytes(), str(f), "exec")   # never put a broken file back
            except SyntaxError:
                return {"error": "The saved copy is damaged, so nothing was changed."}
    for f in files:
        target = TOP / f.relative_to(folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".new")
        tmp.write_bytes(f.read_bytes())
        tmp.replace(target)
    try:
        if installed() != ver:
            (TOP / "version.txt").write_text(ver + "\n", encoding="utf-8")
        (ROOT / ".tmp").mkdir(exist_ok=True)
        (ROOT / ".tmp" / "skip-version.txt").write_text(here, encoding="utf-8")
        shutil.rmtree(folder, ignore_errors=True)   # used up: don't leave old copies around
    except OSError:
        pass
    return {"ok": True, "version": ver, "files": len(files)}


def apply(current=None):
    """Download, check and install the newest patch. Returns {"ok": True, "version": ...} or {"error": ...}."""
    current = installed()
    base = base_url()
    if not base:
        return {"error": "This copy has no update address set."}
    info = json.loads(fetch(base + "latest.json", 100_000))
    if too_old(info, current):
        return {"error": TOO_OLD}
    if not newer(info["version"], current):
        return {"error": "Already up to date."}
    blob = fetch(base + str(info["zip"]).split("/")[-1])
    if hashlib.sha256(blob).hexdigest() != str(info.get("sha256", "")).lower():
        return {"error": "The download didn't match its checksum, so nothing was changed."}
    # layout.json is replaced only when the release says the layout changed after the version installed here,
    # so skipping versions still gets the new buttons, and an up-to-date layout is never overwritten
    since = info.get("layout_since")
    wants_layout = newer(since, current) if since else bool(info.get("layout"))
    z = zipfile.ZipFile(io.BytesIO(blob))
    files = {}
    for member in z.infolist():
        if member.is_dir():
            continue
        name = member.filename.replace("\\", "/")
        parts = name.split("/")
        if parts[0].endswith("Double-O Edge") and len(parts) > 1:
            parts = parts[1:]   # patches may carry a top folder
            name = "/".join(parts)
        bad = name.startswith("/") or ".." in parts or ":" in name or parts[-1] in KEEP or parts[0] == ".tmp" or ".tmp" in parts
        allowed = parts[0] in ("app", "Quartermaster", "Shopping List") or name in OK_TOP or (name == "layout.json" and wants_layout)
        if bad or not allowed:
            continue
        files[name] = z.read(member)
    if not files:
        return {"error": "The patch had nothing to install."}
    for name, data in files.items():
        if name.endswith(".py"):
            compile(data, name, "exec")   # a broken file stops the whole patch before anything is written
    backup = ROOT / ".tmp" / ("backup-v" + current)
    shutil.rmtree(backup, ignore_errors=True)   # start the saved copy clean so "go back" restores exactly what was here
    for name, data in files.items():
        target = TOP / name
        if target.exists():
            keep = backup / name
            keep.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, keep)
    for name, data in files.items():
        target = TOP / name
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".new")
        tmp.write_bytes(data)
        tmp.replace(target)
    return {"ok": True, "version": str(info["version"]), "files": len(files)}


SEEN = TOP / "app" / ".tmp" / "seen-version.txt"


def whats_new():
    """After an update the helper restarts on the new files. If the version changed since last start, say so once, with the notes."""
    now = installed()
    try:
        before = SEEN.read_text(encoding="utf-8").strip()
    except OSError:
        before = None
    try:
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(now, encoding="utf-8")
    except OSError:
        pass
    if before is None or before == now:
        return None
    notes = ""
    try:   # the notes travel inside the patch itself, so they are here even offline or after newer releases
        notes = (ROOT / "whatsnew.txt").read_text(encoding="utf-8-sig").strip()[:900]
    except OSError:
        pass
    if not notes:
        try:
            base = base_url()
            if base:
                info = json.loads(fetch(base + "latest.json", 100_000))
                if str(info.get("version")) == now:
                    notes = str(info.get("notes", "")).replace(" | ", "\n")[:900]
        except Exception:
            pass
    return {"version": now, "from": before, "notes": notes}


def check_now(state, lock):
    """The player asked: look right now. Returns a small dict for the panel to show."""
    base = base_url()
    cur = installed()
    if not base:
        return {"ok": False, "current": cur, "error": "Updates are not set up in this copy."}
    try:
        found = check(cur)
    except Exception as e:
        return {"ok": False, "current": cur, "error": "Could not reach the update server (%s)." % str(e)[:80]}
    with lock:
        state["update"] = found
    return {"ok": True, "current": cur, "latest": found["version"] if found else None}


def run(state, lock, current, log=print):
    """Look for a new release at start and then every 30 minutes."""
    try:
        note = whats_new()
        with lock:
            state["whatsnew"] = note
    except Exception as e:
        log("whats-new check failed: %s" % e)
    while True:
        try:
            found = check(installed())
            with lock:
                state["update"] = found
        except Exception as e:
            log("update check failed: %s" % e)
        time.sleep(1800)
