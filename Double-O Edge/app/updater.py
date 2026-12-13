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


def check(current):
    """The newest release if it is newer than ours, else None."""
    base = base_url()
    if not base:
        return None
    info = json.loads(fetch(base + "latest.json", 100_000))
    if not newer(info["version"], current):
        return None
    return {"version": str(info["version"]), "notes": str(info.get("notes", ""))[:400]}


def apply(current=None):
    """Download, check and install the newest patch. Returns {"ok": True, "version": ...} or {"error": ...}."""
    current = installed()
    base = base_url()
    if not base:
        return {"error": "This copy has no update address set."}
    info = json.loads(fetch(base + "latest.json", 100_000))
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
            found = check(installed()) if base_url() else None
            with lock:
                state["update"] = found
        except Exception as e:
            log("update check failed: %s" % e)
        time.sleep(1800)
