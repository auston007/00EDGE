"""Party sharing: show your vitals and ship to friends who run the Edge, and see theirs.

How it works
- Nothing is hosted by us. Each Edge talks to a free public MQTT relay (a plain message board anyone can use).
- A friend code (like K7QM-2XTD-9HPA) is the only secret. Everything sent is encrypted and signed with keys made
  from that code, and the relay only sees a hashed channel name plus scrambled bytes.
- Off by default. You pick what to share. Only your own game data is used (the game's local telemetry); nothing
  touches game memory. Money, account details and chat are never shared.
- Strictly standard library, so it works with the helper as it is.
"""
import base64, hashlib, hmac, json, os, pathlib, re, secrets, socket, ssl, struct, threading, time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no I, O, 0 or 1: easy to read out loud
CATS = ("vitals", "ship", "loc", "contract")
RELAYS = [("broker.hivemq.com", 8883, True), ("broker.emqx.io", 8883, True),
          ("broker.hivemq.com", 1883, False), ("broker.emqx.io", 1883, False), ("test.mosquitto.org", 1883, False)]
PUBLISH_EVERY = 2.0        # seconds between updates while in game
HEARTBEAT_EVERY = 10.0     # seconds between "still here" messages when there is nothing to show
STALE = 12                 # a card dims after this many seconds of silence
GONE = 90                  # and disappears after this many
MAX_PEERS = 12
MAX_SKEW = 180             # reject messages whose clock is further off than this (stops replays)

_lock = threading.Lock()
_cfg_path = [None]
_s = {"on": False, "code": None, "cats": {c: True for c in CATS}, "status": "Not sharing", "relay": None,
      "peers": {}, "since": 0, "sid": secrets.token_hex(6), "seq": 0}


# ---------- friend code and crypto ----------
def new_code():
    c = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return "-".join((c[:4], c[4:8], c[8:]))


def clean_code(text):
    c = re.sub(r"[^A-Za-z0-9]", "", str(text or "")).upper()
    return "-".join((c[:4], c[4:8], c[8:])) if len(c) == 12 and all(ch in ALPHABET for ch in c) else None


def keys(code):
    """(encryption key, signing key, channel name). The slow hash makes guessing a code offline impractical."""
    dk = hashlib.pbkdf2_hmac("sha256", code.replace("-", "").encode(), b"double-o-edge/share/v1", 120000, 80)
    return dk[:32], dk[32:64], "00edge/s1/" + dk[64:80].hex()


def _stream(key, nonce, n):
    out, i = b"", 0
    while len(out) < n:
        out += hmac.new(key, nonce + struct.pack(">I", i), hashlib.sha256).digest()
        i += 1
    return out[:n]


def seal(obj, enc, mac):
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(pt, _stream(enc, nonce, len(pt))))
    return nonce + ct + hmac.new(mac, nonce + ct, hashlib.sha256).digest()[:16]


def unseal(blob, enc, mac):
    if len(blob) < 33 or len(blob) > 4096:
        return None
    nonce, ct, tag = blob[:16], blob[16:-16], blob[-16:]
    if not hmac.compare_digest(tag, hmac.new(mac, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    try:
        return json.loads(bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct)))))
    except ValueError:
        return None


# ---------- what we send: a small, whitelisted summary of our own frame ----------
def _txt(v, n=60):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(v or "")).strip()[:n]


def _ratio(g):
    try:
        return round(max(0.0, min(1.0, float(g["current"]) / float(g["max"]))), 2) if g and float(g["max"]) > 0 else None
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def _unit(v):
    return round(max(0.0, min(1.0, float(v))), 2) if isinstance(v, (int, float)) and v == v else None


def snapshot(frame, cats, name):
    """Only fields on the allow-list, only the categories the player switched on. No money, no account data."""
    a = (frame or {}).get("actor") or {}
    st = a.get("state") or {}
    out = {"n": _txt(name or st.get("player_name") or "Player", 30)}
    g = (frame or {}).get("game") or {}
    out["gs"] = _txt(g.get("state", "").replace("GAME_STATE_", "").lower(), 12)
    if cats.get("vitals"):
        v = a.get("vitals") or {}
        out["vit"] = {"hp": _ratio(v.get("health")), "o2": _ratio(v.get("oxygen")), "food": _ratio(v.get("hunger")), "water": _ratio(v.get("thirst"))}
    vs = (((frame or {}).get("vehicle") or {}).get("state")) or {}
    if cats.get("ship"):
        if vs.get("name") or vs.get("class_name"):
            ins = ((vs.get("flight") or {}).get("instruments")) or {}
            sh = vs.get("shields") or {}
            mm = (vs.get("master_mode") or {}).get("mode", "")
            out["sh"] = {"name": _txt(vs.get("name") or vs.get("class_name", "").replace("_", " ")),
                         "spd": int(ins["speed"]) if isinstance(ins.get("speed"), (int, float)) and ins["speed"] == ins["speed"] else None,
                         "h2": _unit(ins.get("hydrogen_fuel")), "qt": _unit(ins.get("quantum_fuel")),
                         "shield": _unit(sh.get("level")), "hull": _unit(vs.get("health")),
                         "mode": _txt(mm.replace("VEHICLE_MASTER_MODE_", "").lower(), 12)}
        out["seat"] = _txt(str(st.get("locomotion", "")).replace("ACTOR_LOCOMOTION_STATE_", "").lower(), 12)
    if cats.get("loc"):
        loc = st.get("location") or {}
        places = [_txt(h.get("display_name"), 40) for h in (loc.get("hierarchy") or []) if isinstance(h, dict) and h.get("display_name")]
        qt = vs.get("quantum_travel") or {}
        q = None
        if qt.get("state") in ("QUANTUM_TRAVEL_STATE_ALIGNING", "QUANTUM_TRAVEL_STATE_TRAVELING"):
            eta = qt.get("eta_seconds")
            q = {"st": "aligning" if "ALIGN" in qt["state"] else "traveling", "to": _txt((qt.get("destination") or {}).get("display_name"), 40),
                 "eta": int(eta) if isinstance(eta, (int, float)) and eta == eta and 0 <= eta < 86400 else None}
        out["loc"] = {"at": places[-3:], "armi": bool(loc.get("armistice_zone")), "qt": q}
    if cats.get("contract"):
        d = ((st.get("tracked_contract") or {}).get("details")) or {}
        if d.get("title"):
            out["con"] = {"title": _txt(d["title"], 70), "done": int(d.get("objectives_completed") or 0), "of": int(d.get("objectives_total") or 0),
                          "obj": _txt((d.get("current_objective") or {}).get("text"), 90)}
    return out


# ---------- what we accept: anyone with the code can send, so check everything ----------
def _n01(v):
    return round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 <= v <= 1 else None


def _sx(v, n):
    return _txt(v, n) if isinstance(v, str) else ""


def check(msg):
    """A clean copy of a received message, or None. Unknown fields are dropped; sizes and ranges are enforced."""
    if not isinstance(msg, dict) or msg.get("v") != 1 or not isinstance(msg.get("id"), str) or not re.fullmatch(r"[0-9a-f]{12}", msg["id"]):
        return None
    out = {"id": msg["id"]}
    t, q = msg.get("t"), msg.get("s")
    if not isinstance(t, int) or isinstance(t, bool) or abs(time.time() - t) > MAX_SKEW or not isinstance(q, int) or isinstance(q, bool) or q < 0:
        return None
    out["t"], out["s"] = t, q
    if msg.get("bye"):
        out["bye"] = True
        return out
    out["n"] = _sx(msg.get("n"), 30) or "Player"
    out["gs"] = _sx(msg.get("gs"), 12)
    v = msg.get("vit")
    if isinstance(v, dict):
        out["vit"] = {k: _n01(v.get(k)) for k in ("hp", "o2", "food", "water")}
    sh = msg.get("sh")
    if isinstance(sh, dict):
        spd = sh.get("spd")
        out["sh"] = {"name": _sx(sh.get("name"), 60), "spd": int(spd) if isinstance(spd, (int, float)) and not isinstance(spd, bool) and spd == spd and abs(spd) < 1e6 else None,
                     "h2": _n01(sh.get("h2")), "qt": _n01(sh.get("qt")), "shield": _n01(sh.get("shield")), "hull": _n01(sh.get("hull")), "mode": _sx(sh.get("mode"), 12)}
    out["seat"] = _sx(msg.get("seat"), 12)
    loc = msg.get("loc")
    if isinstance(loc, dict):
        qt = loc.get("qt")
        out["loc"] = {"at": [_sx(x, 40) for x in (loc.get("at") if isinstance(loc.get("at"), list) else [])[:3]], "armi": bool(loc.get("armi")),
                      "qt": ({"st": "aligning" if qt.get("st") == "aligning" else "traveling", "to": _sx(qt.get("to"), 40),
                              "eta": int(qt["eta"]) if isinstance(qt.get("eta"), int) and not isinstance(qt.get("eta"), bool) and 0 <= qt["eta"] < 86400 else None}
                             if isinstance(qt, dict) else None)}
    c = msg.get("con")
    if isinstance(c, dict):
        def small(x):
            return x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 1000 else 0
        out["con"] = {"title": _sx(c.get("title"), 70), "done": small(c.get("done")), "of": small(c.get("of")), "obj": _sx(c.get("obj"), 90)}
    return out


# ---------- a tiny MQTT 3.1.1 client (publish and subscribe, QoS 0), enough for the relay ----------
def _str(s):
    b = s.encode()
    return struct.pack(">H", len(b)) + b


def _packet(first, body):
    n, rl = len(body), b""
    while True:
        d, n = n % 128, n // 128
        rl += bytes([d | (128 if n else 0)])
        if not n:
            break
    return bytes([first]) + rl + body


class Relay:
    def __init__(self, host, port, tls):
        ctx = ssl.create_default_context() if tls else None
        raw = socket.create_connection((host, port), timeout=8)
        self.sock = ctx.wrap_socket(raw, server_hostname=host) if ctx else raw
        self.sock.settimeout(0.5)
        self.buf = b""
        self.last = time.time()
        self.sock.sendall(_packet(0x10, _str("MQTT") + b"\x04\x02" + struct.pack(">H", 40) + _str("oe" + secrets.token_hex(8))))
        end = time.time() + 8
        while time.time() < end:
            for t, body in self.read():
                if t == 2:
                    if len(body) >= 2 and body[1] == 0:
                        return
                    raise ConnectionError("the relay refused the connection")
        raise ConnectionError("the relay did not answer")

    def read(self):
        try:
            d = self.sock.recv(8192)
            if not d:
                raise ConnectionError("the relay closed the connection")
            self.buf += d
            self.last = time.time()
        except (socket.timeout, ssl.SSLWantReadError):
            pass
        out = []
        while len(self.buf) >= 2:
            mult, val, i = 1, 0, 1
            while i < len(self.buf):
                b = self.buf[i]
                val += (b & 127) * mult
                i += 1
                if not b & 128:
                    break
                mult *= 128
                if mult > 128 ** 3:
                    raise ConnectionError("bad packet")
            else:
                break
            if len(self.buf) < i + val:
                break
            if val > 16384:
                raise ConnectionError("packet too large")
            out.append((self.buf[0] >> 4, self.buf[0], self.buf[i:i + val]))
            self.buf = self.buf[i + val:]
        return [(t, body) if t != 3 else (3, (f, body)) for t, f, body in out]

    def subscribe(self, topic):
        self.sock.sendall(_packet(0x82, struct.pack(">H", 1) + _str(topic) + b"\x00"))

    def publish(self, topic, payload):
        self.sock.sendall(_packet(0x30, _str(topic) + payload))

    def ping(self):
        self.sock.sendall(b"\xc0\x00")

    def close(self):
        try:
            self.sock.sendall(b"\xe0\x00")
            self.sock.close()
        except OSError:
            pass


def decode_publish(flags, body):
    """(topic, payload) of an incoming PUBLISH."""
    if len(body) < 2:
        return None
    n = struct.unpack(">H", body[:2])[0]
    topic = body[2:2 + n].decode("utf-8", "replace")
    pos = 2 + n + (2 if (flags >> 1) & 3 else 0)
    return topic, body[pos:]


# ---------- settings, start and stop ----------
def configure(folder):
    _cfg_path[0] = pathlib.Path(folder) / "share.json"
    try:
        d = json.loads(_cfg_path[0].read_text())
        code = clean_code(d.get("code"))
        with _lock:
            _s["cats"].update({c: bool(d.get("cats", {}).get(c, True)) for c in CATS})
            if code and d.get("on") and time.time() - float(d.get("since", 0)) < 12 * 3600:   # resume after a restart, but not days later
                _s.update(on=True, code=code, since=float(d["since"]), status="Connecting...")
            elif code:
                _s["code"] = code
    except (OSError, ValueError, AttributeError, TypeError):
        pass


def _save():
    if not _cfg_path[0]:
        return
    try:
        _cfg_path[0].parent.mkdir(exist_ok=True)
        _cfg_path[0].write_text(json.dumps({"code": _s["code"], "on": _s["on"], "since": _s["since"], "cats": _s["cats"]}))
    except OSError:
        pass


def start(code=None):
    """Make a new code (code=None) or join one. Returns {ok, code} or {ok: False, error}."""
    if code is not None:
        code = clean_code(code)
        if not code:
            return {"ok": False, "error": "That is not a friend code. It has 12 letters and numbers, like K7QM-2XTD-9HPA."}
    else:
        code = new_code()
    with _lock:
        _s.update(on=True, code=code, since=time.time(), status="Connecting...", peers={}, relay=None, sid=secrets.token_hex(6), seq=0)
        _save()
    return {"ok": True, "code": code}


def stop():
    with _lock:
        _s.update(on=False, status="Not sharing", peers={}, relay=None)
        _save()
    return {"ok": True}


def set_cats(new):
    with _lock:
        for c in CATS:
            if c in new:
                _s["cats"][c] = bool(new[c])
        _save()
    return {"ok": True}


def view():
    now = time.time()
    with _lock:
        peers = []
        for p in _s["peers"].values():
            age = int(now - p["seen"])
            if age < GONE:
                peers.append(dict(p["d"], age=age, stale=age > STALE))
        peers.sort(key=lambda p: p["n"].lower())
        return {"on": _s["on"], "code": _s["code"], "cats": dict(_s["cats"]), "status": _s["status"], "relay": _s["relay"], "peers": peers}


# ---------- the loop ----------
def run(state, lock):
    """One thread for the life of the helper: connects when sharing is on, sends our summary, collects theirs."""
    relay, key, up = None, None, 0
    while True:
        with _lock:
            on, code = _s["on"], _s["code"]
        if not on:
            if relay:
                try:   # tell the others we left, so our card goes away at once
                    with _lock:
                        _s["seq"] += 1
                        relay.publish(topic, seal({"v": 1, "id": _s["sid"], "t": int(time.time()), "s": _s["seq"], "bye": 1}, enc, mac))
                except (OSError, ConnectionError, ssl.SSLError, NameError):
                    pass
                relay.close()
                relay = None
            time.sleep(1)
            continue
        try:
            if relay is None or key != code:
                if relay:
                    relay.close()
                    relay = None
                key = code
                enc, mac, topic = keys(code)
                err = None
                for host, port, tls in RELAYS:
                    try:
                        relay = Relay(host, port, tls)
                        relay.subscribe(topic)
                        with _lock:
                            _s.update(status="Sharing" + (" (encrypted link)" if tls else ""), relay=host)
                        break
                    except (OSError, ConnectionError, ssl.SSLError) as e:
                        err, relay = e, None
                if relay is None:
                    with _lock:
                        _s.update(status="Cannot reach a relay (firewall or no internet?). Trying again...", relay=None)
                    time.sleep(8)
                    continue
                last_ping, last_pub, last_sent = time.time(), 0.0, None
            for t, body in relay.read():
                if t == 3:
                    got = decode_publish(*body)
                    if not got or got[0] != topic:
                        continue
                    m = check(unseal(got[1], enc, mac))
                    with _lock:
                        sid = _s["sid"]
                        if not m or m["id"] == sid or key != _s["code"]:
                            continue
                        old = _s["peers"].get(m["id"])
                        if old and m["s"] <= old["s"] and not m.get("bye"):
                            continue
                        if m.get("bye"):
                            _s["peers"].pop(m["id"], None)
                        elif old or len(_s["peers"]) < MAX_PEERS:
                            _s["peers"][m["id"]] = {"d": {k: v for k, v in m.items() if k not in ("t", "s", "bye")}, "seen": time.time(), "s": m["s"]}
            now = time.time()
            with lock:
                fresh = now - state.get("frame_at", 0) < 4
                frame = state.get("frame") if fresh else None
                me = (state.get("server") or {}).get("me")
            with _lock:
                cats = dict(_s["cats"])
                if now - up > 5:   # drop people who went quiet
                    up = now
                    for k in [k for k, p in _s["peers"].items() if now - p["seen"] > GONE]:
                        del _s["peers"][k]
            gap = PUBLISH_EVERY if frame else HEARTBEAT_EVERY
            if now - last_pub >= gap:
                snap = snapshot(frame, cats, me) if frame else {"n": me or "Player", "gs": "menu"}
                with _lock:
                    _s["seq"] += 1
                    msg = dict(snap, v=1, id=_s["sid"], t=int(now), s=_s["seq"])
                relay.publish(topic, seal(msg, enc, mac))
                last_pub = now
            if now - last_ping > 25:
                relay.ping()
                last_ping = now
            if now - relay.last > 70:
                raise ConnectionError("the relay went quiet")
        except (OSError, ConnectionError, ssl.SSLError) as e:
            if relay:
                relay.close()
            relay = None
            with _lock:
                _s.update(status="Lost the relay. Reconnecting...", relay=None)
            time.sleep(4)
