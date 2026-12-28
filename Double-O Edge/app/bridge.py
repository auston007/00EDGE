"""Double-O Edge bridge: Star Citizen's local telemetry + Game.log -> Xeneon Edge widget, button taps -> key presses.

Listens on 127.0.0.1 only. Keys come only from layout.json; the page can send a button id, never a key,
and every request needs the pairing code.
"""
import argparse, urllib.parse, hashlib, hmac, http.cookies, importlib, ipaddress, json, math, os, pathlib, platform, re, secrets, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import testmode
import selfheal
selfheal.ensure(lambda m: print(m, file=sys.stderr))   # add-ons a fresh update needs, before anything imports them

import binds
import contracts
import emotekeys
import keys
import party
import rep
import bp
import share
import shipscan
import rewards
import updater

ROOT = pathlib.Path(__file__).resolve().parent
_DBG = ROOT / ".tmp" / "debug.log"


def dbg(msg):
    """Small trail of what the helper is doing, kept so a problem can be diagnosed afterwards."""
    try:
        _DBG.parent.mkdir(parents=True, exist_ok=True)
        if _DBG.exists() and _DBG.stat().st_size > 200000:
            _DBG.unlink()
        with open(_DBG, "a", encoding="utf-8") as f:
            f.write("%s pid=%s %s\n" % (time.strftime("%H:%M:%S"), __import__("os").getpid(), msg))
    except OSError:
        pass
LAYOUT = ROOT.parent / "layout.json"
PAIR = ROOT / "pair.txt"
GAME_FOLDER = ROOT.parent / "game-folder.txt"   # written when the player points the app at their game folder
LAN = ROOT.parent / "lan-on.txt"   # opt-in: when this file exists the panel can also be opened from a tablet on the home network
try:
    VERSION = (ROOT.parent / "version.txt").read_text().strip() or "?"
except OSError:
    VERSION = "?"
UI = ROOT / "ui" / "index.html"   # the panel shown on the Edge; the widget in iCUE just loads it from here
BOOT = str(int(time.time()))


_prev = {"at": 0.0, "v": None}


def previous_version():
    """The version "go back" would restore (looked up at most every 10 seconds)."""
    if time.time() - _prev["at"] > 10:
        _prev["at"], _prev["v"] = time.time(), updater.previous()
    return _prev["v"]


def ui_build():
    """Changes whenever the helper restarts or the panel file changes, so an open panel reloads itself after an update."""
    try:
        s = UI.stat()
        return "%s-%s-%s" % (BOOT, int(s.st_mtime), s.st_size)
    except OSError:
        return BOOT


def pairing_code():
    if not PAIR.exists():
        PAIR.write_text(secrets.token_hex(4))
    return PAIR.read_text().strip()

lock = threading.Lock()
state = {"frame": None, "frame_at": 0.0, "link": "starting", "server": {}}
actionmaps = {"path": None}
layout_cache = {"mtime": None, "data": {"modes": {}, "fixed": []}, "error": None}


def find_game_log(text):
    """Turn whatever folder the player typed into the Game.log it holds (the file itself, LIVE, or StarCitizen)."""
    p = pathlib.Path(text.strip().strip('"'))
    for c in (p, p / "Game.log", p / "LIVE" / "Game.log", p / "StarCitizen" / "LIVE" / "Game.log",
              p / "Roberts Space Industries" / "StarCitizen" / "LIVE" / "Game.log"):
        if c.name == "Game.log" and c.is_file():
            return c
    try:
        return next((c / "Game.log" for c in sorted(p.iterdir()) if (c / "Game.log").is_file()), None)
    except OSError:
        return None


def load_layout():
    """Re-read layout.json when it changes; keep the last good one if an edit breaks it."""
    try:
        m = LAYOUT.stat().st_mtime_ns
        if m != layout_cache["mtime"]:
            data = json.loads(LAYOUT.read_text(encoding="utf-8-sig"))
            for b in all_buttons(data):
                keys.parse(b["key"])
                b["label"]
            # only remember the file's timestamp once it has loaded, so a failed read (the share was busy)
            # is retried instead of leaving the buttons empty until the file is edited
            layout_cache.update(mtime=m, data=data, error=None)
    except Exception as e:
        layout_cache["error"] = f"layout.json: {e}"
    data = layout_cache["data"]
    if not actionmaps["path"]:
        return data
    found = binds.read(actionmaps["path"])
    stamp = (layout_cache["mtime"], binds._cache["stamp"])
    if layout_cache.get("applied_stamp") != stamp:   # only rebuild when layout.json or the game's keybinds changed
        layout_cache["applied"], layout_cache["applied_stamp"] = binds.apply(data, found), stamp
    return layout_cache["applied"]


def _with_popups(buttons):
    for b in buttons:
        yield b
        yield from _with_popups(b.get("popup", {}).get("buttons", []))   # buttons inside a pop-up panel, and pop-ups inside those


def all_buttons(data):
    yield from data["fixed"]
    for mode in data["modes"].values():
        for group in mode["groups"]:
            yield from _with_popups(group["buttons"])


# ---------- telemetry ----------
def load_stubs():
    from grpc_tools import protoc
    from sctel import schema
    src = schema.resolve()
    gen = schema.LOCAL / "gen" / src.name
    if not (gen / "sc/game/telemetry/v1/api_pb2_grpc.py").exists():
        gen.mkdir(parents=True, exist_ok=True)
        files = [p.relative_to(src).as_posix() for p in src.rglob("*.proto")]
        if protoc.main(["protoc", f"-I{src}", f"--python_out={gen}", f"--grpc_python_out={gen}", *files]):
            raise RuntimeError("could not compile the game's data schema")
    sys.path.insert(0, str(gen))
    return (importlib.import_module("sc.game.telemetry.v1.api_pb2"),
            importlib.import_module("sc.game.telemetry.v1.api_pb2_grpc"))


def clean(v):
    """NaN/inf would produce invalid JSON in the browser."""
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [clean(x) for x in v]
    return v


PASS_FILE = ROOT / ".tmp" / "telemetry-passphrase.txt"


def read_passphrase():
    """5.0 asks every client for the passphrase shown in the game's Options (Comms, FOIP, VR & Head Tracking)."""
    try:
        t = PASS_FILE.read_text(encoding="utf-8").strip()
        return t if 0 < len(t) <= 128 and t.isascii() and t.isprintable() else ""
    except OSError:
        return ""


ATTRS = [None]   # the game's own settings file for this profile (set once the game folder is known)


def profile_passphrase():
    """The game keeps its passphrase in the player's profile, so the Edge can follow Regenerate by itself."""
    try:
        m = re.search(r'name="GameTelemetryPassphrase"\s+value="([^"]*)"', ATTRS[0].read_text(encoding="utf-8", errors="replace"))
        t = m[1].strip() if m else ""
        return t if 0 < len(t) <= 128 and t.isascii() and t.isprintable() else ""
    except (OSError, AttributeError):
        return ""


def passphrases():
    """Things to try, best first: what the game has saved, then one typed in by hand."""
    out = []
    for t in (profile_passphrase(), read_passphrase()):
        if t and t not in out:
            out.append(t)
    return out


def save_passphrase(text):
    t = str(text).strip()
    if not (0 < len(t) <= 128 and t.isascii() and t.isprintable()):
        return {"ok": False, "error": "That does not look like the passphrase (1 to 128 plain characters)"}
    PASS_FILE.parent.mkdir(exist_ok=True)
    PASS_FILE.write_text(t, encoding="utf-8")
    return {"ok": True}


def telemetry_loop(ports):
    try:
        import grpc
        from google.protobuf import json_format
        api, apig = load_stubs()
    except Exception as e:
        state["link"] = f"setup problem: {e}"
        print(state["link"], file=sys.stderr)
        return
    while True:
        for port in ports:
            try:
                with grpc.insecure_channel(f"127.0.0.1:{port}") as ch:
                    grpc.channel_ready_future(ch).result(timeout=3)
                    tries = passphrases() or [""]
                    for pw in tries:
                        meta = (("authorization", "Bearer " + pw),) if pw else None   # 4.10 has no passphrase: send nothing
                        state["link"] = f"connected on {port}, waiting for you to load in"
                        try:
                            for msg in apig.GameTelemetryServiceStub(ch).TelemetryStream(api.TelemetryStreamRequest(), metadata=meta):
                                d = clean(json_format.MessageToDict(msg, preserving_proto_field_name=True))
                                with lock:
                                    state.update(frame=d, frame_at=time.time(), link="live")
                                note_seat(d)
                        except grpc.RpcError as e:
                            if e.code() == grpc.StatusCode.UNAUTHENTICATED and pw != tries[-1]:
                                continue   # try the next passphrase
                            raise
                        break
            except grpc.RpcError as e:
                code = e.code() if hasattr(e, "code") else None
                if code == grpc.StatusCode.UNAUTHENTICATED:
                    state["link"] = ("wrong passphrase: type the new one into the box that appears" if passphrases()
                                     else "passphrase needed: type it into the box that appears")
                elif code == grpc.StatusCode.UNAVAILABLE and "passphrase" in (e.details() or "").lower():
                    state["link"] = "the game has no passphrase yet (turn Game Telemetry on in Options)"
                elif code == grpc.StatusCode.RESOURCE_EXHAUSTED:
                    time.sleep(1.5)
                else:
                    state["link"] = "no game data (is the game running with telemetry on?)"
                dbg("telemetry: %s" % (code,))
            except Exception:
                state["link"] = "no game data (is the game running with telemetry on?)"
        time.sleep(3)


# ---------- Game.log: which server you are on ----------
TS = re.compile(r"^<(\d{4}-\d\d-\d\dT[\d:.]+Z)>")
JOIN = re.compile(r"<Join PU> address\[([^\]]*)\] port\[(\d*)\] shard\[([^\]]*)\]")
SHARD = re.compile(r"<Update Shard Id> New Shard Id: ([A-Za-z0-9_\-]+)")
BUILD = re.compile(r"FileVersion:\s*(\S+)")
REGIONS = {"use": "US East", "usw": "US West", "euw": "EU West", "euc": "EU Central", "ape": "Asia East",
           "apse": "Asia / Australia", "aps": "Asia South"}


def region_of(shard):
    m = re.search(r"_(use|usw|euw|euc|apse|ape|aps)\d", shard or "")
    return REGIONS[m.group(1)] if m else None


LOGIN = re.compile(r"User Login Success - Handle\[([^\]]+)\]")
DEATH = re.compile(r"CActor::Kill: '([^']+)' \[\d+\].*?killed by '([^']+)' \[\d+\] using '([^']+)'")


def apply_log_line(line, server):
    if m := LOGIN.search(line):
        server["me"] = m[1]
    if (m := DEATH.search(line)) and server.get("me") in (None, m[1]):
        at = TS.match(line)
        server["deaths"] = server.get("deaths", 0) + 1
        server["death"] = {"by": "Yourself" if m[1] == m[2] else m[2],
                           "weapon": re.sub(r"_\d{6,}$", "", m[3]).replace("_", " "), "at": at[1] if at else None}
    if m := BUILD.search(line):
        server["build"] = m[1]
    ts = TS.match(line)
    if m := JOIN.search(line):
        server.update(ip=m[1], port=m[2], shard=m[3].rstrip("."), joined=ts[1] if ts else None)
    elif m := SHARD.search(line):
        server["shard"] = m[1].rstrip(".")
    else:
        return
    server["region"] = region_of(server.get("shard"))


def log_loop(path):
    pos, server, tail, sess = 0, {}, b"", None
    contracts.reset()
    while True:
        try:
            if path.stat().st_size < pos:  # game restarted, new log
                pos, server, tail, sess = 0, {}, b"", None
                contracts.reset()
            with path.open("rb") as f:
                f.seek(pos)
                chunk = f.read()
                pos = f.tell()
            *lines, tail = (tail + chunk).split(b"\n")
            for line in lines:
                text = line.decode("utf-8", "replace")
                apply_log_line(text, server)
                if sess is None and (at := TS.match(text)):
                    sess = at[1]   # a game session is named after its log's first timestamp
                rewards.feed(text, sess)
                contracts.feed(text)
            server["session"] = sess
            state["server"] = dict(server)
        except OSError:
            state["server"] = {}
        time.sleep(1)


# ---------- web ----------
FAILS = {}   # tablet login attempts by address: [count, first time]


def is_private(addr):
    try:
        return ipaddress.ip_address(addr.split("%")[0]).is_private
    except ValueError:
        return False


def lan_ip():
    """This PC's address on the home network (no traffic is sent; the OS just picks the outgoing interface)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("10.255.255.255", 1))
            return sk.getsockname()[0]
    except OSError:
        return None


def tablet_url():
    ip = lan_ip()
    return "http://%s:8777/" % ip if ip else None


FW_NAME = "Double-O Edge tablet"
_fw_cache = [0.0, None]


def firewall_rule():
    """Does Windows have our allow rule for port 8777? True/False, or None when it can't be told (not Windows)."""
    if sys.platform != "win32":
        return None
    if time.time() - _fw_cache[0] < 3:
        return _fw_cache[1]
    try:
        out = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=" + FW_NAME], capture_output=True, text=True,
                             timeout=8, creationflags=0x08000000).stdout
        found = FW_NAME in out and "8777" in out
    except (OSError, subprocess.SubprocessError):
        found = None
    _fw_cache[:] = [time.time(), found]
    return found


def python_exes():
    """The Python programs the helper may be running as (the venv launcher and the real interpreter behind it)."""
    out = []
    for p in (sys.executable, getattr(sys, "_base_executable", "") or ""):
        if p and p not in out:
            out.append(p)
    return ";".join(out)


def open_firewall():
    """Ask Windows (it shows its own Yes/No prompt on this PC) to allow port 8777 from the home network only, and to
    drop any Block rule it made for Python. Returns Windows' answer code (above 32 means the request was handed over),
    or None when not on Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    q = lambda t: str(t).replace("'", "''")
    # The allow rule is added inline first, so even if the clean-up script were ever unreadable the main fix still happens.
    cmd = ("Remove-NetFirewallRule -DisplayName '%s' -ErrorAction SilentlyContinue; "
           "New-NetFirewallRule -DisplayName '%s' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8777 -Profile Any -RemoteAddress LocalSubnet | Out-Null; "
           "& '%s' -Exe '%s'; Start-Sleep -Seconds 6") % (FW_NAME, FW_NAME, q(ROOT / "open-port.ps1"), q(python_exes()))
    args = '-NoProfile -ExecutionPolicy Bypass -Command "%s"' % cmd
    _fw_cache[0] = 0.0
    _diag["at"] = 0.0
    try:
        code = int(ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, None, 1))   # 1 = visible, so the person sees it run
    except Exception as e:
        dbg("open_firewall failed: %r" % (e,))
        code = -1
    _fw_last[:] = [code, time.time()]
    return code


_fw_last = [None, 0.0]
_diag = {"at": 0.0, "data": {}, "busy": False}


def _run_diag():
    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "open-port.ps1"), "-Check",
                              "-Exe", python_exes()], capture_output=True, text=True, timeout=30, creationflags=0x08000000).stdout
        data = json.loads([l for l in out.splitlines() if l.strip().startswith("{")][-1])
        one = lambda v: v if isinstance(v, list) else ([] if v in (None, "") else [v])
        _diag["data"] = {"blocks": int(data.get("blocks") or 0), "blockAll": one(data.get("blockAll")), "av": one(data.get("av"))}
    except Exception as e:
        dbg("firewall check failed: %r" % (e,))
    finally:
        _diag["at"] = time.time()
        _diag["busy"] = False


def firewall_diag():
    """What else could stop other devices: a Block rule for Python, 'block all incoming', other security software.
    Looked up in the background (PowerShell is slow) and cached, so the panel never waits for it."""
    if sys.platform != "win32":
        return {}
    if time.time() - _diag["at"] > 20 and not _diag["busy"]:
        _diag["busy"] = True
        threading.Thread(target=_run_diag, daemon=True).start()
    return _diag["data"]


def tablet_status(server):
    rule, d = firewall_rule(), firewall_diag()
    why = "rule" if rule is False else "block" if d.get("blocks") else "all" if d.get("blockAll") else ""
    other = [n for n in d.get("av", []) if "defender" not in n.lower() and "microsoft" not in n.lower()]
    return {"on": bool(server.lan), "url": tablet_url(), "code": server.code if server.lan else "", "firewall": (not why) if sys.platform == "win32" else None,
            "why": why, "blockAll": d.get("blockAll", []), "security": other, "windows": sys.platform == "win32",
            "asked": _fw_last[0], "askedAgo": round(time.time() - _fw_last[1]) if _fw_last[1] else None}


LOGIN_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Double-O Edge</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0a0b0d">
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0a0b0d;color:#e9ecf1;font-family:system-ui,sans-serif}
form{background:#14161b;border:1px solid #272b33;border-radius:12px;padding:28px;max-width:320px;text-align:center}
h1{font-size:15px;letter-spacing:.18em;color:#ff3b45;margin:0 0 14px}input,button{font:inherit;font-size:20px;padding:12px;border-radius:8px;border:1px solid #343945;background:#1d2027;color:inherit;width:100%;box-sizing:border-box;margin-top:10px}
button{background:#ff3b45;border-color:#ff3b45;font-weight:700}p{color:#9aa1ad;font-size:14px}</style></head><body>
<form method="get" action="/"><h1>DOUBLE-O EDGE</h1><p>Type the pairing code shown on the PC.</p><!--msg-->
<input name="code" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" inputmode="text" autofocus placeholder="pairing code">
<button type="submit">OPEN</button></form></body></html>"""

# Browser page: shows the panel at the Edge's wide shape, scaled to fit the window (the panel sizes everything in
# viewport units, so it lives in an iframe whose size we control) and reloads it when the panel file changes.
BROWSER_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Double-O Edge</title>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes"><meta name="theme-color" content="#050607"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><link rel="manifest" href="/manifest.json">
<style>html,body{margin:0;height:100%;background:#050607;overflow:hidden}iframe{position:absolute;border:0;background:#0a0b0d}
#fs{position:fixed;left:10px;bottom:10px;height:44px;padding:0 16px;border-radius:22px;border:1px solid #3a4150;background:#171a20;color:#c9d0dc;font:600 14px system-ui,sans-serif;letter-spacing:.06em;opacity:.9;display:none;z-index:5}@media (pointer:coarse){#fs{display:block}}
#z{position:fixed;left:10px;bottom:64px;height:40px;padding:0 14px;border-radius:20px;border:1px solid #3a4150;background:#171a20;color:#c9d0dc;font:600 13px system-ui,sans-serif;display:none;z-index:5}
#tip{position:fixed;left:10px;bottom:62px;max-width:min(420px,80vw);padding:10px 14px;border-radius:12px;background:#171a20;border:1px solid #3a4150;color:#c9d0dc;font:14px/1.4 system-ui,sans-serif;display:none;z-index:5}
#hint{position:fixed;right:8px;bottom:6px;font:12px system-ui,sans-serif;color:#555b66;pointer-events:none}</style></head><body>
<iframe id="f" src="/panel" allow="fullscreen"></iframe><button id="fs">&#x26F6; FULL SCREEN</button><button id="z">RESET ZOOM</button><div id="tip"></div><div id="hint">v__VERSION__ · double-click the background for full screen</div>
<script>
const RATIO=2536/696,f=document.getElementById("f");
let fit=function(){let w=innerWidth,h=w/RATIO;if(h>innerHeight){h=innerHeight;w=h*RATIO}
  f.style.width=w+"px";f.style.height=h+"px";f.style.left=(innerWidth-w)/2+"px";f.style.top=(innerHeight-h)/2+"px"};
let Z={s:1,x:0,y:0};const zb=document.getElementById("z");
function applyZ(){f.style.transformOrigin="0 0";f.style.transform=Z.s>1.01?"translate("+Z.x+"px,"+Z.y+"px) scale("+Z.s+")":"none";zb.style.display=Z.s>1.01?"block":"none"}
function resetZ(){Z={s:1,x:0,y:0};applyZ()}
zb.onclick=resetZ;
const _fit=fit;fit=function(){_fit();resetZ()};
addEventListener("resize",fit);fit();
// Pinch to zoom and two-finger drag to pan, done here so it also works in full screen. Taps and one-finger touches go to the panel as normal.
function hookZoom(){let d;try{d=f.contentDocument}catch(e){return}if(!d||d.__z)return;d.__z=1;
  d.documentElement.style.touchAction="pan-x pan-y";
  let g=null;
  const pts=e=>[e.touches[0],e.touches[1]],
    L=()=>parseFloat(f.style.left)||0,T=()=>parseFloat(f.style.top)||0;
  d.addEventListener("touchstart",e=>{if(e.touches.length!==2){g=null;return}
    const[a,b]=pts(e),sx=(a.screenX+b.screenX)/2,sy=(a.screenY+b.screenY)/2,cx=(a.clientX+b.clientX)/2,cy=(a.clientY+b.clientY)/2;
    g={d0:Math.hypot(a.screenX-b.screenX,a.screenY-b.screenY)||1,s0:Z.s,cx,cy,
       ox:L()+Z.x+Z.s*cx-sx,oy:T()+Z.y+Z.s*cy-sy};e.preventDefault()},{passive:false});
  d.addEventListener("touchmove",e=>{if(!g||e.touches.length!==2)return;e.preventDefault();
    const[a,b]=pts(e),sx=(a.screenX+b.screenX)/2+g.ox,sy=(a.screenY+b.screenY)/2+g.oy,
      s=Math.min(5,Math.max(1,g.s0*Math.hypot(a.screenX-b.screenX,a.screenY-b.screenY)/g.d0)),w=parseFloat(f.style.width),h=parseFloat(f.style.height);
    Z.s=s;Z.x=Math.min(0,Math.max(w-w*s,sx-L()-s*g.cx));Z.y=Math.min(0,Math.max(h-h*s,sy-T()-s*g.cy));applyZ()},{passive:false});
  d.addEventListener("touchend",e=>{if(e.touches.length<2)g=null});
  d.addEventListener("gesturestart",e=>e.preventDefault());d.addEventListener("gesturechange",e=>e.preventDefault());}
f.addEventListener("load",hookZoom);hookZoom();
const de=document.documentElement,fsBtn=document.getElementById("fs"),tip=document.getElementById("tip");
const canFs=!!(de.requestFullscreen||de.webkitRequestFullscreen),inFs=()=>document.fullscreenElement||document.webkitFullscreenElement;
const standalone=navigator.standalone||matchMedia("(display-mode: fullscreen), (display-mode: standalone)").matches;
if(standalone)fsBtn.style.display="none";
function say(t,ms){tip.textContent=t;tip.style.display="block";clearTimeout(say.t);say.t=setTimeout(()=>tip.style.display="none",ms||9000)}
function toggleFs(){
  if(inFs()){(document.exitFullscreen||document.webkitExitFullscreen).call(document);return}
  if(!canFs){say(/iPhone|iPod/.test(navigator.userAgent)?"iPhone can't do full screen in Safari. Tap Share, then Add to Home Screen, and open it from the new icon.":"This browser has no full screen. Try Chrome, or use the browser menu: Add to Home screen / Install app.");return}
  try{const r=(de.requestFullscreen||de.webkitRequestFullscreen).call(de);if(r&&r.catch)r.catch(()=>say("Full screen was refused. Use the browser menu: Add to Home screen / Install app."))}catch(e){say("Full screen was refused.")}
}
fsBtn.onclick=toggleFs;
function fsChange(){const on=!!inFs();fsBtn.style.display=on||standalone?"none":"";if(!on&&matchMedia("(pointer:coarse)").matches&&!standalone)fsBtn.style.display="block";if(on)say("Swipe down from the top edge (or press Esc) to leave full screen.",4000);fit()}
document.addEventListener("fullscreenchange",fsChange);document.addEventListener("webkitfullscreenchange",fsChange);
document.body.addEventListener("dblclick",e=>{if(e.target===document.body)toggleFs()});
fetch("/lan").then(r=>r.ok?r.json():null).then(j=>{if(j&&j.on&&j.url)document.getElementById("hint").textContent="Tablet: open "+j.url+" and type code "+j.code+" · v__VERSION__"}).catch(()=>{});
let seen=null;
async function watch(){try{const h=(await(await fetch("/ui/hash")).json()).hash;
  if(seen&&h!==seen)f.contentWindow.location.reload();seen=h}catch(e){}setTimeout(watch,3000)}
watch();
</script></body></html>"""


FLEET_FILE = ROOT.parent / "fleet-file.txt"   # optional: another place to read edge-data.js from


def fleet_data():
    """edge-data.js from Quartermaster (Hub > Edge sync), as JSON. Looked for in the Quartermaster folder next to the launcher,
    or at the path written in fleet-file.txt if that file exists."""
    try:
        here = ROOT.parent / "Quartermaster" / "edge-data.js"
        path = pathlib.Path(FLEET_FILE.read_text(encoding="utf-8-sig").strip()) if FLEET_FILE.exists() else here
        text = path.read_text(encoding="utf-8-sig")
        text = re.sub(r"^\s*window\.EDGE_DATA\s*=\s*", "", text)
        return {"data": json.loads(re.sub(r";\s*$", "", text))}
    except FileNotFoundError:
        return {"error": "Can't find edge-data.js. Open Quartermaster (in the Quartermaster folder), then Hub > Turn on live Edge sync, and save the file as edge-data.js in that folder."}
    except Exception as e:
        return {"error": "Can't read edge-data.js: %s" % e}



def fleet_ships():
    """[(type, nickname)] from Quartermaster's fleet, for matching a scanned ship to one of the player's."""
    try:
        out = []
        for sheet in fleet_data().get("data", {}).get("sheets", []):
            for it in sheet.get("items", []):
                if isinstance(it.get("ship"), dict) and it["ship"].get("type"):
                    out.append((str(it["ship"]["type"]), str(it["ship"].get("nick") or "")))
        return out
    except Exception:
        return []


def scan_out_path():
    """ship-scan.json goes next to edge-data.js (the Quartermaster folder), or beside the launcher when there is none."""
    try:
        if FLEET_FILE.exists():
            return pathlib.Path(FLEET_FILE.read_text(encoding="utf-8-sig").strip()).with_name("ship-scan.json")
    except OSError:
        pass
    qm = ROOT.parent / "Quartermaster"
    return (qm if qm.is_dir() else ROOT.parent) / "ship-scan.json"


scanner = shipscan.Scanner(scan_out_path(), ROOT.parent / "ship-scan-fixes.json", ROOT / ".tmp" / "scan-debug", log=dbg,
                           fleet_types=lambda: sorted({t for t, _ in fleet_ships()}))


def scan_state():
    st = scanner.state()
    st["path"] = str(scan_out_path())
    if st.get("review"):
        want = shipscan.letters(st["review"].get("fleetType") or "")
        st["review"]["fleet"] = [{"type": t, "nick": n} for t, n in fleet_ships() if want and shipscan.letters(t) == want]
    return st


# ---------- "Report a problem": a plain-text summary the player can paste into a bug report ----------
def report_text():
    """Version, link status and recent errors, with names, addresses and the pairing code removed."""
    with lock:
        link, srv, rp, pt, up = state.get("link"), dict(state.get("server") or {}), state.get("rep") or {}, state.get("party") or {}, state.get("update")
        fr = state.get("frame")
        fresh = time.time() - state["frame_at"] < 3
    lines = ["Double-O Edge problem report", "Version: " + VERSION, "Windows: " + platform.platform() + " | Python " + platform.python_version(),
             "Game link: " + str(link) + (" (data flowing)" if fresh and fr else " (no data right now)"),
             "Frame sections: " + (", ".join(sorted(fr.keys())) if fr and fresh else "none"),
             "Server: region %s, shard %s, build %s" % (srv.get("region") or "-", srv.get("shard") or "-", srv.get("build") or "-")]
    if rp:
        lines.append("Rep: " + str(rp.get("status") or "ok") + (" | " + str(rp.get("diag")) if rp.get("diag") else ""))
    if pt.get("error"):
        lines.append("Party reader: " + str(pt["error"]))
    if up:
        lines.append("Update waiting: " + str(up.get("version")))
    if layout_cache.get("error"):
        lines.append("Layout problem: " + str(layout_cache["error"]))
    def tail(path, n, keep=None):
        try:
            rows = pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        if keep:
            rows = [r for r in rows if re.search(keep, r, re.I)]
        return rows[-n:]
    local = os.environ.get("LOCALAPPDATA")
    hl = tail(pathlib.Path(local) / "Double-O Edge" / "helper.log", 14) if local else []
    if not any(re.search(r"traceback|error|exception|no module", r, re.I) for r in hl):
        hl = []   # only the pairing banner: nothing worth sending
    dl = tail(_DBG, 12, r"error|traceback|crash|exception|problem|failed|no game data|setup|restarting: (?!code changed)")
    if hl:
        lines += ["", "helper.log (last lines):"] + hl
    lines += ["", "debug.log (recent problems):"] + (dl or ["none"])
    text = "\n".join(lines).replace("\u00b7", "-")
    try:
        code = PAIR.read_text(encoding="utf-8").strip()
        if code:
            text = text.replace(code, "<code>")
    except OSError:
        pass
    text = re.sub(r"(?i)([A-Z]:\\Users\\)[^\\/\r\n]+", r"\1<user>", text)
    text = re.sub(r"\b(?!127\.)\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "x.x.x.x", text)
    return text[:6000]


FEEDBACK_FORM = "https://docs.google.com/forms/d/e/1FAIpQLScptMkL9KRGqfry936ZU6EofOiuRX32dqJbvJx3BupddJrVMQ/viewform"


def report_form_url():
    """The feedback form with the report already typed into it. Returns (url, was_cut_short). Kept under ~1900 chars: Windows refuses longer links."""
    full = report_text()
    body = full.split("\n", 1)[1] if "\n" in full else full
    n = len(body)
    q = urllib.parse.quote_plus
    while True:
        txt = "What went wrong (type here):\n\n---- details, added automatically ----\n" + body[:n]
        url = (FEEDBACK_FORM + "?usp=pp_url&entry.61801074=" + q("Something is broken") + "&entry.1440803136=" + q(VERSION)
               + "&entry.829713645=" + q(txt))
        if len(url) <= 1900 or n < 200:
            return url, n < len(body)
        n -= 100


def open_link(url):
    try:
        if os.name == "nt":
            os.startfile(url)
        else:
            import webbrowser
            webbrowser.open(url)
        return True
    except Exception as e:
        dbg("open link failed: %s" % e)
        return False


def copy_to_clipboard(text):
    if os.name != "nt":
        return False
    try:
        subprocess.run(["clip"], input=text.encode("ascii", "replace"), check=True, timeout=5, creationflags=0x08000000)
        return True
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # reuse one connection instead of opening thousands a day
    timeout = 20                    # an idle connection frees its thread after 20 s

    def log_message(self, *a):
        pass

    def local(self):
        """Is this request addressed the way we allow? Always this PC; with tablet access on, also this PC's
        private network address (an IP number, never a name, so a hostile website can't point its own name at us)."""
        host, _, port = self.headers.get("Host", "").rpartition(":")
        if port != str(self.server.server_port):
            return False
        if host in ("127.0.0.1", "localhost"):
            return True
        return self.server.lan and is_private(host) and is_private(self.client_address[0])

    def loopback(self):
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def cookie_ok(self):
        try:
            got = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("doe")
            return bool(got) and hmac.compare_digest(got.value.encode(), self.server.code.encode())
        except Exception:
            return False

    def lan_login(self):
        """A device on the home network must give the pairing code once; it is then remembered in a cookie."""
        ip, now = self.client_address[0], time.time()
        fails = FAILS.get(ip, [0, now])
        if now - fails[1] > 60:
            fails = [0, now]
        if fails[0] >= 5:
            return self.send(429, {"error": "too many tries, wait a minute"})
        msg = ""
        if self.path.startswith("/?"):
            given = dict(p.split("=", 1) for p in self.path[2:].split("&") if "=" in p).get("code", "")
            if hmac.compare_digest(given.strip().encode(), self.server.code.encode()):
                FAILS.pop(ip, None)
                self.send_response(302)
                self.send_header("Set-Cookie", "doe=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % self.server.code)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            FAILS[ip] = [fails[0] + 1, fails[1]]
            msg = "<p style='color:#ff6a72'>That code didn't match.</p>"
        return self.send_page(LOGIN_PAGE.replace("<!--msg-->", msg))

    def paired(self):  # (also needs the matching code)
        given = self.headers.get("X-00Edge-Key", "") or self.headers.get("X-Redline-Key", "")   # old name kept so widgets imported before the rename still pair
        return self.local() and hmac.compare_digest(given.encode(), self.server.code.encode())

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "X-00Edge-Key, X-Redline-Key, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")   # let the browser remember the preflight

    def do_OPTIONS(self):
        self.send_response(204 if self.local() else 403)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send(self, code, body):
        body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.cors()
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_page(self, html, ctype="text/html; charset=utf-8"):
        """An HTML page for a normal browser tab. No CORS headers, so other websites can't read it, and it may
        only be framed by this same page, so another site can't float it invisibly over a button."""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/manifest.json" and self.local():   # lets a tablet or phone install the page as a full-screen app
            return self.send_page(json.dumps({"name": "Double-O Edge", "short_name": "00EDGE", "start_url": "/", "display": "fullscreen",
                "orientation": "landscape", "background_color": "#050607", "theme_color": "#050607"}), "application/manifest+json")
        if self.path == "/" or self.path.startswith("/?") or self.path == "/panel":   # browser version of the panel
            if not self.local():
                return self.send(403, {"error": "local only"})
            if not self.loopback() and not self.cookie_ok():
                return self.lan_login() if self.path != "/panel" else self.send(403, {"error": "enter the code first"})
            if self.path != "/panel":
                return self.send_page(BROWSER_PAGE.replace("__VERSION__", VERSION))
            try:
                html = UI.read_text(encoding="utf-8")
            except OSError:
                return self.send(404, {"error": "no panel file"})
            inject = '<script>var pairCode=%s;</script>' % json.dumps(self.server.code)
            html = html.replace("<head>", "<head>" + inject, 1)
            html = html.replace('const BRIDGE="http://127.0.0.1:8777"', "const BRIDGE=location.origin", 1)   # same address the tab was opened on
            return self.send_page(html)
        # The panel's own code is not secret, so it is served without the pairing code: the widget asks for it
        # the instant it loads, often before iCUE has filled in the code. Everything else still needs pairing.
        if self.path == "/rep/catalog":
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            try:
                return self.send(200, {"tracks": rep.catalog()})
            except Exception as e:
                return self.send(200, {"tracks": [], "error": str(e)})
        if self.path == "/emotekeys":   # where emote keys stand for this player
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            if not actionmaps["path"]:
                return self.send(200, {"known": False})
            return self.send(200, dict(emotekeys.status(actionmaps["path"]), known=True))
        if self.path == "/report":   # the Report a problem screen
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            return self.send(200, {"text": report_text()})
        if self.path == "/contracts":   # open contracts and how many were finished this game session
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            return self.send(200, contracts.with_descriptions((state.get("party") or {}).get("crew"), (state.get("party") or {}).get("now"), (state.get("party") or {}).get("sharedBy")))
        if self.path == "/blueprints" or self.path.startswith("/blueprints/f/"):   # blueprints by faction, with owned marks
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            if self.path == "/blueprints":
                return self.send(200, bp.overview())
            try:
                return self.send(200, bp.faction(int(self.path.rsplit("/", 1)[1])))
            except ValueError:
                return self.send(404, {"error": "no such faction"})
        if self.path == "/rewards":   # blueprints and reward items from finished contracts
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            return self.send(200, rewards.summary())
        if self.path == "/scan/state":   # the ship scanner: counters while scanning, the result while reviewing
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            return self.send(200, scan_state())
        if self.path == "/fleet":   # Quartermaster's fleet and lists, for the Lists screen
            if not self.paired():
                return self.send(403, {"error": "forbidden"})
            return self.send(200, fleet_data())
        if self.path == "/tablet":   # the TABLET box on the panel: status of tablet access, only to this PC
            if not (self.paired() and self.loopback()):
                return self.send(403, {"error": "this PC only"})
            return self.send(200, tablet_status(self.server))
        if self.path == "/lan":   # tablet address for the PC's own page to show; only to this PC
            if not (self.local() and self.loopback()):
                return self.send(403, {"error": "this PC only"})
            return self.send(200, {"on": self.server.lan, "url": tablet_url(), "code": self.server.code} if self.server.lan else {"on": False})
        if self.path.startswith("/ui/hash?heap="):
            dbg("widget heap %s MB" % self.path.split("=", 1)[1][:6])
            self.path = "/ui/hash"
        if self.path in ("/ui", "/ui/hash"):
            if not self.local():
                return self.send(403, {"error": "local only"})
        elif not self.paired():
            return self.send(403, {"error": "not paired"})
        if self.path in ("/ui", "/ui/hash"):
            try:
                html = UI.read_bytes()
            except OSError:
                return self.send(404, {"error": "no panel file"})
            out = {"hash": hashlib.sha1(html).hexdigest()}
            if self.path == "/ui":
                out["html"] = html.decode("utf-8")
            if self.path == "/ui":
                dbg("served panel %s" % out["hash"][:8])
            return self.send(200, out)
        if self.path == "/state":
            layout = load_layout()
            with lock:
                fresh = time.time() - state["frame_at"] < 3
                out = {"frame": state["frame"] if fresh else None,
                       "link": state["link"] if fresh or state["link"] != "live" else "data paused",
                       "server": state["server"], "rep": state.get("rep"), "party": state.get("party"), "update": state.get("update"), "whatsnew": state.get("whatsnew"), "ct": contracts.brief(), "team": share.view(), "version": VERSION, "build": ui_build(), "test": testmode.on(), "previous": previous_version(), "live": updater.live, "ahead": updater.ahead, "layout": layout, "layoutError": layout_cache["error"]}
            return self.send(200, out)
        self.send(404, {"error": "not found"})

    def do_POST(self):
        # Without the pairing code, nothing else on the PC's browser can press your keys.
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = 0
        raw = self.rfile.read(min(size, 1000)) if size <= 1000 else b""
        if size > 1000:
            self.close_connection = True   # too big to be ours: don't try to reuse this connection
        if not self.paired() or self.path not in ("/press", "/rep/read", "/rep/save", "/rep/manual", "/game/path", "/update/apply", "/update/rollback", "/update/check", "/whatsnew/dismiss", "/report/copy", "/report/send", "/bp/own", "/tel/pass", "/team/new", "/team/join", "/team/leave", "/team/set", "/tablet/setup", "/tablet/off", "/emotekeys/setup", "/testlog", "/scan/start", "/scan/done", "/scan/cancel", "/scan/fix", "/scan/save"):
            return self.send(403, {"error": "forbidden"})
        try:
            body = json.loads(raw)
            if self.path == "/testlog":   # the panel tells the recorder which mode it chose (only while test-mode.txt exists)
                testmode.log("mode", mode=str(body.get("mode", ""))[:20])
                return self.send(200, {"ok": True})
            if self.path.startswith("/scan/"):   # ship scanner controls
                if self.path == "/scan/start":
                    scanner.out_path = scan_out_path()
                    scanner.start()
                elif self.path == "/scan/done":
                    scanner.done()
                elif self.path == "/scan/cancel":
                    scanner.cancel()
                elif self.path == "/scan/fix":
                    scanner.fix(str(body.get("kind", "")), body.get("ref") or {}, raw=body.get("raw"), name=body.get("name"), nickname=body.get("nickname"))
                elif self.path == "/scan/save":
                    res = scanner.save()
                    dbg("scan save: %s" % res)
                    if "error" in res:
                        return self.send(200, res)
                return self.send(200, scan_state())
            if self.path == "/emotekeys/setup":   # one button: a key for every emote, saved as a keybind file to load in the game
                if not self.loopback():
                    return self.send(403, {"error": "press this on the PC"})
                if not actionmaps["path"]:
                    return self.send(200, {"error": "Can't find the game yet. Start the game once (or set the game folder on the REPORT ISSUE screen), then try again."})
                made = emotekeys.build(actionmaps["path"], ROOT.parent / "keybind-backups")
                dbg("emote keys: %s" % {k: v for k, v in made.items() if k not in ("file", "backup")})
                return self.send(200, made)
            if self.path in ("/tablet/setup", "/tablet/off"):   # one button: tablet access on + Windows firewall, or off
                if not self.loopback():
                    return self.send(403, {"error": "press this on the PC"})
                if self.path == "/tablet/off":
                    if LAN.exists():
                        LAN.unlink()
                        dbg("tablet access: off")
                        threading.Timer(1.0, restart_self, args=("tablet access off",)).start()
                    return self.send(200, {"ok": True})
                asked = False
                if tablet_status(self.server)["why"] in ("rule", "block"):
                    asked = open_firewall()
                    dbg("tablet access: asked Windows to open port 8777 -> code %s" % asked)
                    asked = bool(asked and asked > 32)
                if not self.server.lan:
                    LAN.write_text("", encoding="ascii")
                    dbg("tablet access: on")
                    threading.Timer(1.5, restart_self, args=("tablet access on",)).start()
                return self.send(200, {"ok": True, "prompt": asked})
            if self.path == "/team/new":   # share with friends: make a friend code and start
                dbg("team: started a new code")
                return self.send(200, share.start())
            if self.path == "/team/join":
                dbg("team: joined a code")
                return self.send(200, share.start(str(body.get("code", ""))[:40]))
            if self.path == "/team/leave":
                dbg("team: stopped sharing")
                return self.send(200, share.stop())
            if self.path == "/team/set":   # which things to share
                return self.send(200, share.set_cats({k: bool(body.get(k)) for k in share.CATS if k in body}))
            if self.path == "/tel/pass":   # the game's telemetry passphrase, typed or pasted on this PC
                dbg("telemetry passphrase saved")   # paired devices only (checked above): the Edge, a browser or the tablet
                return self.send(200, save_passphrase(body.get("pass", "")))
            if self.path == "/bp/own":   # tick or untick a blueprint by hand
                return self.send(200, bp.tick(str(body["name"])[:120], bool(body.get("on"))))
            if self.path == "/rep/manual":   # a rank the player typed in, for when the screen reader or the logs can't help
                return self.send(200, rep.manual_set(str(body["faction"]), str(body["scope"]), str(body["rank"]), int(body.get("pct", 0))))
            if self.path == "/report/send":   # open the feedback form with the report filled in
                url, cut = report_form_url()
                if not self.loopback():   # a tablet opens the form itself
                    dbg("report send: from another device")
                    return self.send(200, {"ok": False, "tablet": True, "url": url})
                copy_to_clipboard(report_text())   # backup: the full text is on the clipboard too
                done = open_link(url)
                dbg("report send: %s" % ("ok" if done else "could not open"))
                return self.send(200, {"ok": done, "cut": cut})
            if self.path == "/report/copy":   # copy the report to this PC's clipboard (not a tablet's)
                if not self.loopback():
                    dbg("report copy: from another device")
                    return self.send(200, {"ok": False, "tablet": True})
                done = copy_to_clipboard(report_text())
                dbg("report copy: %s" % ("ok" if done else "clip failed"))
                return self.send(200, {"ok": done})
            if self.path == "/update/check":   # "Check for updates" on the panel; this PC only
                if not self.loopback():
                    return self.send(403, {"error": "this PC only"})
                return self.send(200, updater.check_now(state, lock))
            if self.path == "/whatsnew/dismiss":
                with lock:
                    state["whatsnew"] = None
                return self.send(200, {"ok": True})
            if self.path == "/update/apply":   # the player tapped UPDATE NOW; only from this PC, never from a tablet
                if not self.loopback():
                    return self.send(403, {"error": "this PC only"})
                done = updater.apply(VERSION)
                if done.get("ok"):
                    with lock:
                        state["update"] = None
                    dbg("updated to v%s (%d files)" % (done["version"], done["files"]))
                return self.send(200, done)
            if self.path == "/update/rollback":   # "go back to the version before the last update"; only from this PC
                if not self.loopback():
                    return self.send(403, {"error": "this PC only"})
                done = updater.rollback()
                if done.get("ok"):
                    with lock:
                        state["update"] = None
                    dbg("went back to v%s (%d files)" % (done["version"], done["files"]))
                return self.send(200, done)
            if self.path == "/game/path":    # the player points us at their game folder
                found = find_game_log(str(body["path"]))
                if not found:
                    return self.send(200, {"error": "No Game.log found there. Pick the StarCitizen folder (it holds LIVE), or the LIVE folder."})
                GAME_FOLDER.write_text(str(found), encoding="utf-8")
                threading.Timer(1.0, restart_self, args=("game folder set",)).start()
                return self.send(200, {"ok": True, "log": str(found)})
            if self.path == "/rep/read":
                found = rep.read_screen(state, str(body["faction"]), str(body["scope"]))
                self.server.pending = None if "error" in found else found
                return self.send(200, found)
            if self.path == "/rep/save":   # only ever saves what the screen reader just produced
                found, self.server.pending = getattr(self.server, "pending", None), None
                if not found:
                    return self.send(200, {"error": "Nothing to save, read it again"})
                rep.save(found)
                return self.send(200, {"ok": True})
            wanted = body["id"]
        except Exception:
            return self.send(400, {"error": "bad request"})
        button = next((b for b in all_buttons(load_layout()) if b.get("id", b["label"] + "|" + b["key"]) == wanted), None)
        if not button:
            return self.send(404, {"error": "unknown button"})
        testmode.log("press", id=wanted, label=button["label"], key=button["key"], action=button.get("action"), say=button.get("say"), nokey=button.get("nokey", False))
        if not button["key"]:
            return self.send(200, {"ok": False, "note": "No keyboard key for this in your game settings (cleared, or on a mouse, joystick or gamepad). Set a keyboard key in Options > Keybindings."})
        if button.get("say"):   # an emote: open chat, type the slash command, send it
            ok, note = keys.say(button["key"], button["say"])
            testmode.log("result", id=wanted, ok=ok, note=note)
            return self.send(200, {"ok": ok, "note": note})
        ok, note = keys.press(button["key"], button.get("hold", 60))
        testmode.log("result", id=wanted, ok=ok, note=note)
        self.send(200, {"ok": ok, "note": note})


def restart_self(why):
    dbg("restarting: " + why)
    import os
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    subprocess.Popen([sys.executable, str(ROOT / "bridge.py"), *sys.argv[1:]], cwd=str(ROOT),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    time.sleep(0.5)
    os._exit(0)   # the new copy waits for the port to free up, then takes over


def rss_mb():
    """This process's memory in MB (None if it can't be read)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                            ("working", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                            ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("pagefile", ctypes.c_size_t),
                            ("peakpagefile", ctypes.c_size_t)]
            k, ps = ctypes.windll.kernel32, ctypes.windll.psapi
            k.GetCurrentProcess.restype = ctypes.c_void_p
            ps.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), wintypes.DWORD]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            ps.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
            return c.working / 1048576
        with open("/proc/self/status") as f:
            return int(next(l for l in f if l.startswith("VmRSS")).split()[1]) / 1024
    except Exception:
        return None


def watch_memory(limit_mb=700):
    """Runaway guard: log memory every 5 minutes, and restart cleanly if this helper ever balloons."""
    n = 0
    while True:
        time.sleep(60)
        mb = rss_mb()
        if mb is None:
            return
        if n % 5 == 0:
            dbg("memory %.0f MB, %d threads" % (mb, threading.active_count()))
        n += 1
        if mb > limit_mb:
            restart_self("memory %.0f MB is over the %d MB limit" % (mb, limit_mb))


_seat_seen = [None]


def note_seat(frame):
    """One line in the helper's trail each time the seat the game reports changes (role, seat name, which parts the data has),
    so a test session in different seats leaves a record of what the game really says in each one."""
    try:
        a = (frame.get("actor") or {})
        s = a.get("state") or {}
        sig = (s.get("locomotion"), s.get("crew_role"), s.get("seat_name"), tuple(sorted(k for k in frame if k != "actor")))
        if sig != _seat_seen[0]:
            _seat_seen[0] = sig
            testmode.log("seat", locomotion=s.get("locomotion"), role=s.get("crew_role"), seat=s.get("seat_name"), frame=frame)
            dbg("seat: locomotion=%s role=%s seat=%s parts=%s" % (str(s.get("locomotion", "")).split("_STATE_")[-1],
                str(s.get("crew_role", "")).split("_ROLE_")[-1], s.get("seat_name"), ",".join(sorted(k for k in frame if k != "actor"))))
    except Exception:
        pass


def emote_sync_loop():
    """Once the player has set up emote keys, keep the keybind file equal to their current game keys plus the emotes,
    so loading it again never undoes a key they changed or added since."""
    seen = None
    while True:
        time.sleep(20)
        path = actionmaps["path"]
        try:
            st = path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except (OSError, AttributeError):
            continue
        if stamp == seen:
            continue
        r = emotekeys.sync(path)
        if r is not None and "error" not in r:
            seen = stamp
            if r.get("added") or r.get("moved"):
                dbg("keybind file refreshed (%s new emote keys)" % r.get("added"))


def watch_code():
    """Restart the helper when its own files change, so an update applies by itself."""
    launcher = ROOT.parent / "Double-O Edge.vbs"
    def snap():
        # compare file contents, not timestamps: network shares can report jittery mtimes
        paths = [*ROOT.glob("*.py"), *(ROOT / "sctel").glob("*.py"), ROOT / "requirements.txt", ROOT.parent / "version.txt"]   # version.txt too: a patch always rewrites it, so every update restarts the helper
        out = {}
        for p in paths:
            try:
                out[str(p)] = hashlib.sha1(p.read_bytes()).hexdigest()
            except OSError:
                pass
        return out
    base = snap()
    while True:
        time.sleep(5)
        now = snap()
        if now == base:
            continue
        time.sleep(4)   # let a multi-file update finish copying
        if snap() != now:
            continue
        try:
            restart_self("code changed")
        except Exception as e:
            dbg("restart failed: %r" % (e,))
        base = now


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game-port", type=int, help="telemetry port (default: try 2942 then 50051)")
    ap.add_argument("--log", help="path to Game.log")
    ap.add_argument("--demo", action="store_true", help="fake data, no game needed, no keys sent")
    a = ap.parse_args()
    rewards.load()   # before anything starts feeding it
    if a.demo:
        import demo
        keys.DRY_RUN = True
        threading.Thread(target=demo.run, args=(state, lock), daemon=True).start()
    else:
        from sctel import paths
        log = pathlib.Path(a.log) if a.log else None
        if not log and GAME_FOLDER.exists():   # the player pointed us at their game by hand
            log = find_game_log(GAME_FOLDER.read_text(encoding="utf-8", errors="replace")) or None
        if not log:
            sc = paths.find_sc_dir()
            log = sc / paths.default_channel(sc) / "Game.log" if sc else None
        if log:
            print("Game.log:", log)
            actionmaps["path"] = log.parent / "user/client/0/Profiles/default/actionmaps.xml"
            ATTRS[0] = log.parent / "user/client/0/Profiles/default/attributes.xml"
            threading.Thread(target=rep.run, args=(state, log), daemon=True).start()
            threading.Thread(target=party.run, args=(state, log), daemon=True).start()
            threading.Thread(target=rewards.seed, args=(log.parent,), daemon=True).start()
            threading.Thread(target=log_loop, args=(log,), daemon=True).start()
        else:
            print("Could not find Star Citizen. Set SC_DIR to your StarCitizen folder.")
            state["rep"] = {"status": "Can't find your Star Citizen folder", "rows": [], "needFolder": True,
                            "diag": "The helper looked in the usual places and the RSI Launcher log and found no StarCitizen folder."}
        ports = [a.game_port] if a.game_port else [2942, 50051]
        threading.Thread(target=telemetry_loop, args=(ports,), daemon=True).start()
        threading.Thread(target=watch_code, daemon=True).start()
        threading.Thread(target=emote_sync_loop, daemon=True).start()
        threading.Thread(target=updater.run, args=(state, lock, VERSION, dbg), daemon=True).start()
        threading.Thread(target=watch_memory, daemon=True).start()
    share.configure(ROOT / ".tmp")
    threading.Thread(target=share.run, args=(state, lock), daemon=True).start()
    # On Windows SO_REUSEADDR lets two helpers share the port and answer in turns (flickering panel), so don't set it.
    ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"
    for attempt in range(20):
        try:
            server = ThreadingHTTPServer(("0.0.0.0" if LAN.exists() else "127.0.0.1", 8777), Handler)
            break
        except OSError:
            if attempt == 19:
                raise
            time.sleep(1)
    server.daemon_threads = True
    server.lan = LAN.exists()
    server.code = pairing_code()
    try:   # lets "Enable tablet access.vbs" tell you the address to open on the tablet
        tfile = ROOT / ".tmp" / "tablet.txt"
        tfile.parent.mkdir(parents=True, exist_ok=True)
        if server.lan:
            tfile.write_text("Open this on the tablet:\r\n%s\r\n\r\nPairing code (type it once):\r\n%s\r\n" % (tablet_url(), server.code))
        elif tfile.exists():
            tfile.unlink()
    except OSError:
        pass
    print(f"\n  PAIRING CODE: {server.code}\n  Type it into the widget's settings in iCUE. Leave this window open.\n", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    dbg("start v" + VERSION)
    try:
        main()
    except BaseException:
        import traceback
        dbg("CRASH " + traceback.format_exc())
        raise
