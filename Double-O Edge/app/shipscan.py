"""Ship loadout scanner: reads the mobiGlas "Customize your ship loadout" screen and writes ship-scan.json for Quartermaster.

Plain screen capture only (the same Windows call a screenshot tool uses). It never touches the game process or its memory.
The game must be Borderless or Windowed, like the reputation reader.

How it works
  1. The player opens the loadout screen and presses SCAN THIS SHIP on the panel.
  2. About once a second, if the picture changed and then held still, we read the text on it (RapidOCR, installed on the
     first use) and add every slot row to a running set for this ship. A row seen again after a scroll is the same row.
  3. The player clicks through the tabs and scrolls each list, watching the live counters.
  4. DONE shows the result for review, the player fixes anything unclear, SAVE writes S:\\Quartermaster\\ship-scan.json.
Rows that do not parse are kept raw and shown for hand fixing, never guessed.
"""
import datetime
import difflib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
from collections import Counter

TABS = ["Liveries", "Propulsion", "Systems", "Vhcl. Wpns.", "Utility", "Avionics", "Misc."]
FORMAT = 1
OCR_PACKAGE = "rapidocr-onnxruntime"


# ---------------------------------------------------------------- text helpers
def letters(s):
    return re.sub(r"[^a-z]", "", str(s).lower())


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' \-\[\]]", "", str(s).lower())).strip()


def ratio(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


# The bracket code in front of a part: [M-3-A]. OCR often reads the outer brackets as ( { | I l, so those are tolerated
# at the two ends only; the class, size and grade inside must still read cleanly or the row stays "unparsed".
CODE = re.compile(r"^\s*[\[\(\{|Il!]?\s*([A-Za-z])\s*[-\u2013\u2014~_.]\s*([0-9IlO|])\s*[-\u2013\u2014~_.]\s*([A-Da-d])\s*[\]\)\}|Il!]?\s*(.*?)\s*$")
CRAFTED = re.compile(r"\s*[\[\(]?\s*CRAFTED\s*[\]\)]?\s*$", re.I)
DIGIT_FIX = {"I": "1", "l": "1", "|": "1", "O": "0"}


def parse_part(text):
    """'[M-3-A] QuadraCell MX [CRAFTED]' -> dict, or None when it does not look like a part line.
    Empty slots ('Empty') come back as a part with no name."""
    t = str(text).strip()
    if letters(t) == "empty":
        return {"class": None, "size": None, "grade": None, "name": None, "crafted": False, "raw": "Empty", "check": False}
    m = CODE.match(t)
    if not m or not m.group(4).strip():
        return None
    cls, size, grade, rest = m.group(1), m.group(2), m.group(3).upper(), m.group(4)
    lower_l = cls == "l"   # a capital I read as a lowercase l: no class is called L
    cls = "I" if lower_l else cls.upper()
    check = lower_l or size in DIGIT_FIX or not re.match(r"^[\[\(\{]", t)   # a repaired digit or a missing opening bracket
    size = int(DIGIT_FIX.get(size, size))
    crafted = bool(CRAFTED.search(rest))
    name = CRAFTED.sub("", rest).strip()
    if not name:
        return None
    if name.count("'") % 2 == 1 or name.count('"') % 2 == 1:
        check = True   # the closing quote was probably lost in the read
    return {"class": cls, "size": size, "grade": grade, "name": name, "crafted": crafted, "raw": t, "check": check}


def slot_kind(label):
    s = letters(label)
    if "powerplant" in s or "plant" in s:
        return "powerPlant"
    if "cool" in s:
        return "cooler"
    if "shield" in s:
        return "shield"
    if "quantum" in s or "qdrive" in s:
        return "quantumDrive"
    if "radar" in s:
        return "radar"
    if any(w in s for w in ("weapon", "gun", "missile", "turret", "rack")):
        return "weapon"
    return "other"


def split_label(label):
    """'Cooler 2' -> ('Cooler 2', 2); 'Cooler' -> ('Cooler', None)"""
    m = re.match(r"^(.*?)[\s]+(\d{1,2})$", label.strip())
    return (label.strip(), int(m.group(2))) if m else (label.strip(), None)


# ---------------------------------------------------------------- one OCR line
class Line:
    def __init__(self, text, x0, y0, x1, y1, score=1.0):
        self.text, self.x0, self.y0, self.x1, self.y1, self.score = str(text).strip(), x0, y0, x1, y1, float(score)

    @property
    def h(self):
        return self.y1 - self.y0

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    def to_json(self):
        return [self.text, int(self.x0), int(self.y0), int(self.x1), int(self.y1), round(self.score, 2)]


def lines_from_ocr(result, scale=1.0, dx=0, dy=0):
    out = []
    for box, text, score in result or []:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        if str(text).strip():
            out.append(Line(text, min(xs) / scale + dx, min(ys) / scale + dy, max(xs) / scale + dx, max(ys) / scale + dy, score))
    return out


# ---------------------------------------------------------------- tab strip
TAB_WORDS = {"liveries": "Liveries", "propulsion": "Propulsion", "systems": "Systems", "utility": "Utility",
             "avionics": "Avionics", "misc": "Misc."}


def tab_for_word(w):
    w = letters(w)
    if len(w) < 3:
        return None
    best, score = None, 0
    for key, name in TAB_WORDS.items():
        r = ratio(w, key)
        if r > score:
            best, score = name, r
    return best if score >= 0.78 else None


def find_tabs(lines):
    """-> {tab name: (x0, y0, x1, y1)} for the tab labels found on this frame."""
    found = {}
    for ln in lines:
        words = ln.text.split()
        if not words:
            continue
        total = max(1, len(ln.text))
        pos, i = 0, 0
        spans = []
        for w in words:
            s = ln.text.find(w, pos)
            pos = s + len(w)
            spans.append((w, ln.x0 + (s / total) * (ln.x1 - ln.x0), ln.x0 + (pos / total) * (ln.x1 - ln.x0)))
        while i < len(spans):
            w, a, b = spans[i]
            lw = letters(w)
            if lw in ("vhcl", "vehicle", "vhc", "vhd") or ratio(lw, "vhcl") >= .75 and len(lw) <= 5:
                j = i + 1
                if j < len(spans) and ratio(letters(spans[j][0]), "wpns") >= .6 or len(words) == 1 and ratio(letters(ln.text), "vhclwpns") >= .7:
                    end = spans[j][2] if j < len(spans) else b
                    found.setdefault("Vhcl. Wpns.", (a, ln.y0, end, ln.y1))
                    i = j + 1
                    continue
            if len(words) == 1 and ratio(lw, "vhclwpns") >= .72:
                found.setdefault("Vhcl. Wpns.", (ln.x0, ln.y0, ln.x1, ln.y1))
            elif lw in ("wpns", "weapons", "wpn") and "Vhcl. Wpns." not in found and ratio(lw, "wpns") > .7:
                found.setdefault("Vhcl. Wpns.", (a, ln.y0, b, ln.y1))
            else:
                t = tab_for_word(w)
                if t:
                    found.setdefault(t, (a, ln.y0, b, ln.y1))
            i += 1
    return found


def strip_of(tabs):
    """The tab strip box, from tab labels that sit on one row. None when fewer than three line up."""
    if len(tabs) < 3:
        return None
    ys = sorted((b[1] + b[3]) / 2 for b in tabs.values())
    mid = ys[len(ys) // 2]
    hs = sorted(b[3] - b[1] for b in tabs.values())
    h = hs[len(hs) // 2]
    row = {k: b for k, b in tabs.items() if abs((b[1] + b[3]) / 2 - mid) <= max(h, 8) * 1.2}
    if len(row) < 3:
        return None
    return {"tabs": row, "x0": min(b[0] for b in row.values()), "x1": max(b[2] for b in row.values()),
            "y0": min(b[1] for b in row.values()), "y1": max(b[3] for b in row.values()), "h": h}


def selected_tab(img, strip):
    """The tab with the bright outline. img is the same picture the strip boxes were measured on. None when unclear."""
    if img is None:
        return None
    try:
        gray = img.convert("L")
    except Exception:
        return None
    scores = {}
    for name, (x0, y0, x1, y1) in strip["tabs"].items():
        h = max(8, y1 - y0)
        px, py = h * .9, h * .6
        box = (int(x0 - px), int(y0 - py), int(x1 + px), int(y1 + py))
        vals = []
        for edge in ((box[0], box[1], box[2], box[1] + 3), (box[0], box[3] - 3, box[2], box[3]),
                     (box[0], box[1], box[0] + 3, box[3]), (box[2] - 3, box[1], box[2], box[3])):
            e = (max(0, edge[0]), max(0, edge[1]), min(gray.width, edge[2]), min(gray.height, edge[3]))
            if e[2] - e[0] < 1 or e[3] - e[1] < 1:
                continue
            data = sorted(gray.crop(e).getdata())
            vals.append(sum(data[-max(1, len(data) // 8):]) / max(1, len(data[-max(1, len(data) // 8):])))
        scores[name] = sum(vals) / len(vals) if vals else 0
    if len(scores) < 3:
        return None
    ordered = sorted(scores.items(), key=lambda kv: -kv[1])
    rest = sorted(v for k, v in ordered[1:])
    med = rest[len(rest) // 2]
    return ordered[0][0] if ordered[0][1] - med >= 28 else None


# ---------------------------------------------------------------- one frame
UI_WORDS = ("available", "inuse", "equipped", "itemtype", "manufacturer", "size", "grade", "class", "customize", "loadout")


def clusters(xs, gap):
    xs = sorted(xs)
    out, cur = [], [xs[0]] if xs else []
    for a, b in zip(xs, xs[1:]):
        if b - a > gap:
            out.append(cur)
            cur = []
        cur.append(b)
    if cur:
        out.append(cur)
    return out


def color_kind(img, ln):
    """'cyan' or 'white' for the text of a line, judged on its brightest pixels."""
    if img is None:
        return None
    try:
        box = (max(0, int(ln.x0)), max(0, int(ln.y0)), min(img.width, int(ln.x1)), min(img.height, int(ln.y1)))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        px = sorted(img.convert("RGB").crop(box).getdata(), key=lambda p: -(p[0] + p[1] + p[2]))
        top = px[:max(3, len(px) // 12)]
        r, g, b = (sum(p[i] for p in top) / len(top) for i in range(3))
        if b > r + 45 and g > r + 35 and g > 130:
            return "cyan"
        if min(r, g, b) > 170:
            return "white"
    except Exception:
        pass
    return None


def analyze(lines, img=None):
    """Everything useful on one frame. Returns None when this is not the loadout screen."""
    tabs = find_tabs(lines)
    strip = strip_of(tabs)
    if not strip:
        return None
    h = strip["h"]
    below = [l for l in lines if l.y0 > strip["y1"] - h * .3 and l.h <= h * 4.5]
    header = [l for l in lines if l.y1 <= strip["y0"] + h * .5]
    out = {"strip": {k: strip[k] for k in ("x0", "x1", "y0", "y1")}, "tabs": sorted(strip["tabs"]), "tab": None,
           "shipRaw": None, "rows": [], "liveryLeft": None, "owned": [], "lines": len(lines)}
    # ship name: the biggest text in the header's right half that is not the screen title
    mid = (strip["x0"] + strip["x1"]) / 2
    cand = [l for l in header if l.cx > mid and len(letters(l.text)) >= 4 and not any(w in letters(l.text) for w in ("customize", "loadout", "shiploadout"))]
    if cand:
        out["shipRaw"] = max(cand, key=lambda l: (round(l.h / 4), l.x1)).text
    if not below:
        out["tab"] = selected_tab(img, strip)
        return out
    # columns: the left column is the leftmost cluster of line starts under the tabs
    W = max(1.0, (strip["x1"] - strip["x0"]))
    groups = clusters([l.x0 for l in below], W * .045)
    left_max = max(groups[0]) + 1 if groups else 0
    if len(groups) > 1 and len(groups[0]) < 2:
        left_max = max(groups[1]) + 1   # a lone stray line is not a column
    left = sorted([l for l in below if l.x0 <= left_max], key=lambda l: l.y0)
    rows = []
    prev_label = None
    for ln in left:
        part = parse_part(ln.text)
        if part is None:
            m = re.search(r"[\[\(\{|Il]\s*[A-Za-z]\s*[-\u2013\u2014]\s*[0-9IlO|]\s*[-\u2013\u2014]\s*[A-Da-d]\s*[\]\)\}|Il]", ln.text)
            if m and m.start() > 2:   # label and part read as one line: split at the bracket
                part = parse_part(ln.text[m.start():])
                if part:
                    rows.append((ln.text[:m.start()].strip(), part, ln))
                    prev_label = None
                    continue
        if part is not None:
            if prev_label is not None and ln.y0 - prev_label.y1 <= max(prev_label.h, ln.h) * 2.4:
                rows.append((prev_label.text, part, ln, prev_label))
            else:
                rows.append(("", part, ln))   # a part with no label above it: kept, shown as unlabeled
            prev_label = None
        else:
            prev_label = ln
    for r in rows:
        label, part, ln = r[0], r[1], r[2]
        slot, index = split_label(label) if label else ("", None)
        part = dict(part, slot=slot, index=index, kind=slot_kind(slot), score=min(ln.score, r[3].score if len(r) > 3 else 1), y=ln.cy)
        if part["raw"] == "Empty" and not slot:
            continue   # a stray word "Empty" somewhere else
        out["rows"].append(part)
    # the equipped livery is the left-column row whose label reads "Livery"
    for i, ln in enumerate(left):
        if letters(ln.text) in ("livery", "liverv", "livey") and i + 1 < len(left):
            nxt = left[i + 1]
            if nxt.y0 - ln.y1 <= max(ln.h, nxt.h) * 2.4:
                out["liveryLeft"] = nxt.text
                out["rows"] = [r for r in out["rows"] if r["raw"] != nxt.text]
            break
    # middle column on the Liveries tab: blocks of name lines followed by "Available: n" and "In Use: n"
    if out["liveryLeft"] is not None or any(letters(l.text).startswith("available") for l in below):
        out["owned"] = parse_liveries(below, left_max, img)
    # which tab: what the rows say first (reliable for the two tabs we know), else the bright outline
    kinds = {r["kind"] for r in out["rows"]}
    if out["liveryLeft"] is not None:
        out["tab"] = "Liveries"
    elif kinds & {"powerPlant", "cooler", "shield", "quantumDrive"}:
        out["tab"] = "Systems"
    else:
        out["tab"] = selected_tab(img, strip)
    return out


def parse_liveries(below, left_max, img):
    cols = [l for l in below if l.x0 > left_max]
    avail = [l for l in cols if letters(l.text).startswith("available") or "availabl" in letters(l.text)]
    if not avail:
        return []
    counters = [l for l in cols if re.search(r"(avail|in\s*use|inuse)", l.text, re.I) and re.search(r"\d", l.text)] or avail
    right_edge = max(l.x0 for l in counters) + 40   # the counts sit at the right of the name; the detail box is further right still
    mid = sorted([l for l in cols if l.x0 <= right_edge], key=lambda l: (l.y0, l.x0))
    blocks, cur = [], None

    def new():
        return {"name": [], "available": None, "inUse": None, "equipped": False, "cyan": False, "y": 0, "last": 0}

    for ln in mid:
        t, lt = ln.text, letters(ln.text)
        counts = re.findall(r"(available|in\s*use)\s*[:;.]?\s*(\d+)", t, re.I)
        if counts or lt.startswith("available") or lt.startswith("inuse") or lt.startswith("in use"):
            if cur is None:
                cur = new()
                cur["y"] = ln.y0
            for k, v in counts:
                if letters(k).startswith("avail"):
                    cur["available"] = int(v)
                else:
                    cur["inUse"] = int(v)
            if not counts:   # label and number on separate lines: take the digits on this line, if any
                nums = re.findall(r"\d+", t)
                if nums:
                    if lt.startswith("avail"):
                        cur["available"] = int(nums[-1])
                    else:
                        cur["inUse"] = int(nums[-1])
            cur["last"] = ln.y1
            if cur["available"] is not None and cur["inUse"] is not None:
                blocks.append(cur)
                cur = None
            continue
        if "equip" in lt and len(lt) <= 14:   # the EQUIPPED badge belongs to the block it sits in, or the one just finished
            target = cur if cur is not None else (blocks[-1] if blocks and ln.y0 - blocks[-1]["last"] < ln.h * 2.5 else None)
            if target is not None:
                target["equipped"] = True
            continue
        if len(lt) < 3 or any(lt == w or lt.startswith(w) and len(lt) < len(w) + 3 for w in UI_WORDS):
            continue
        if cur is None:
            cur = new()
            cur["y"] = ln.y0
        cur["name"].append(ln.text)
        if color_kind(img, ln) == "cyan":
            cur["cyan"] = True
        cur["last"] = ln.y1
    if cur is not None and cur["name"] and (cur["available"] is not None or cur["inUse"] is not None):
        blocks.append(cur)
    out = []
    for b in blocks:
        name = " ".join(b["name"]).strip()
        if name:
            out.append({"name": name, "available": b["available"] if b["available"] is not None else 0,
                        "inUse": b["inUse"] if b["inUse"] is not None else 0, "equipped": bool(b["equipped"] or b["cyan"])})
    return out


# ---------------------------------------------------------------- the running set for one ship
class Collected:
    def __init__(self):
        self.rows = {}        # key -> {"votes": Counter(raw), "part": parsed, "tab", "slot", ..., "mult": n, "score": min}
        self.order = []
        self.liveries = {}    # norm name -> {"names": Counter, "available", "inUse", "equipped"}
        self.left_livery = Counter()
        self.ships = Counter()
        self.tab_frames = Counter()
        self.frames = 0
        self.tab_now = None

    def add(self, f):
        self.frames += 1
        if f.get("shipRaw"):
            self.ships[f["shipRaw"].strip()] += 1
        tab = f.get("tab") or "unknown"
        self.tab_now = tab
        self.tab_frames[tab] += 1
        in_frame, keyed = Counter(), []
        for r in f["rows"]:
            key = (tab, norm(r["slot"]), (r["class"], r["size"], r["grade"]) if r["name"] else ("empty",))
            keyed.append((key, r))
            in_frame[key] += 1
        for key, r in keyed:
            e = self.rows.get(key)
            if e is None:
                e = self.rows[key] = {"tab": tab, "slot": r["slot"], "index": r["index"], "kind": r["kind"], "votes": Counter(),
                                      "parts": {}, "mult": 1, "score": 1.0}
                self.order.append(key)
            e["votes"][r["raw"]] += 1
            e["parts"][r["raw"]] = r
            e["score"] = min(e["score"], r["score"])
        for key, n in in_frame.items():   # two identical un-numbered parts show up together in one frame
            self.rows[key]["mult"] = max(self.rows[key]["mult"], n)
        if f.get("liveryLeft"):
            self.left_livery[f["liveryLeft"].strip()] += 1
        for o in f.get("owned", []):
            k = letters(o["name"])
            e = self.liveries.setdefault(k, {"names": Counter(), "available": 0, "inUse": 0, "equipped": 0})
            e["names"][o["name"]] += 1
            e["available"], e["inUse"] = o["available"], o["inUse"]
            if o["equipped"]:
                e["equipped"] += 1

    def counts(self):
        c = Counter()
        for e in self.rows.values():
            c[e["tab"]] += e["mult"]
        if self.liveries:
            c["Liveries"] = len(self.liveries)
        return dict(c)


# ---------------------------------------------------------------- learned corrections
class Fixes:
    """Part text the player corrected once is corrected the same way on every later scan."""

    def __init__(self, path):
        self.path = pathlib.Path(path) if path else None
        self.map = {}
        try:
            if self.path and self.path.exists():
                self.map = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except Exception:
            self.map = {}

    def apply(self, raw):
        return self.map.get(norm(raw), raw)

    def learn(self, wrong, right):
        if norm(wrong) and norm(wrong) != norm(right) and self.path:
            self.map[norm(wrong)] = right
            try:
                self.path.write_text(json.dumps(self.map, indent=1, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass


# ---------------------------------------------------------------- compile the file entry
def best_raw(e):
    """Most common read of a row; when tied, one that parses and has the most votes/length."""
    return sorted(e["votes"].items(), key=lambda kv: (-kv[1], -len(kv[0])))[0][0]


def guess_ship_name(raw, fleet_types):
    if not raw:
        return None, None
    words = raw.split()
    title = " ".join(w.capitalize() for w in words)
    best = (0, None)
    for k in range(0, len(words)):
        tail = letters(" ".join(words[k:]))
        for t in fleet_types:
            r = ratio(tail, letters(t))
            if r > best[0]:
                best = (r, (k, t))
    if best[0] >= .82:
        k, t = best[1]
        head = " ".join(w.capitalize() for w in words[:k])
        return (head + " " + t).strip(), t
    return title, None


def compile_ship(col, fixes, fleet_types, now=None):
    now = now or datetime.datetime.now().astimezone()
    raw_ship = col.ships.most_common(1)[0][0] if col.ships else ""
    name, fleet_type = guess_ship_name(raw_ship, fleet_types)
    parts, unparsed, warnings = [], [], []
    tab_rank = {t: i for i, t in enumerate(TABS + ["unknown"])}
    for ident in sorted(col.order, key=lambda i: (tab_rank.get(col.rows[i]["tab"], 99), col.order.index(i))):
        e = col.rows[ident]
        raw = fixes.apply(best_raw(e))
        reparsed = parse_part(raw)
        lonely = sum(e["votes"].values()) == 1 and col.frames >= 4   # seen once while everything else was seen many times
        for _ in range(e["mult"]):
            if reparsed is None:
                unparsed.append({"tab": e["tab"], "slot": e["slot"], "raw": raw})
                continue
            parts.append({"tab": e["tab"], "slot": e["slot"], "slotKind": e["kind"], "index": e["index"],
                          "class": reparsed["class"], "size": reparsed["size"], "grade": reparsed["grade"],
                          "name": reparsed["name"], "crafted": reparsed["crafted"], "raw": reparsed["raw"],
                          "_check": bool(reparsed["check"] or e["score"] < .8 or lonely), "_score": round(e["score"], 2)})
    # gaps in numbered groups: Cooler 1 and 3 but no 2 means the list was not scrolled through
    groups = {}
    for p in parts:
        if p["index"] is not None and p["size"] is not None:
            groups.setdefault((p["tab"], p["slotKind"], p["slot"].rsplit(" ", 1)[0], p["size"]), set()).add(p["index"])
    for (tab, kind, label, size), idx in groups.items():
        missing = [i for i in range(1, max(idx) + 1) if i not in idx]
        if missing:
            warnings.append("%s size %d: %s %s not seen. Scroll that list to the top and bottom, or scan again." % (tab, size, label, ", ".join(map(str, missing))))
    # liveries
    liv = None
    if col.liveries or col.left_livery:
        left = col.left_livery.most_common(1)[0][0] if col.left_livery else None
        owned = []
        for k, e in col.liveries.items():
            owned.append({"name": e["names"].most_common(1)[0][0], "available": e["available"], "inUse": e["inUse"], "equipped": False, "_cyan": e["equipped"]})
        equipped = None
        if left and letters(left) != "empty":
            m = max(owned, key=lambda o: ratio(letters(o["name"]), letters(left)), default=None)
            if m and ratio(letters(m["name"]), letters(left)) >= .8:
                equipped = m
            else:
                equipped = {"name": left, "available": 0, "inUse": 1, "equipped": True, "_cyan": 0}
                owned.insert(0, equipped)
                warnings.append("The livery on the ship (%s) was not in the owned list. Scroll the Liveries list and scan again." % left)
        elif not left:
            equipped = max(owned, key=lambda o: o["_cyan"], default=None)
            if equipped and not equipped["_cyan"]:
                equipped = None
        if equipped:
            equipped["equipped"] = True
        for o in owned:
            o.pop("_cyan", None)
        liv = {"equipped": equipped["name"] if equipped else None, "owned": owned}
    seen = {t for t in TABS if any(p["tab"] == t for p in parts) or any(u["tab"] == t for u in unparsed)}
    if liv is not None:
        seen.add("Liveries")
    for t in TABS:
        if col.tab_frames.get(t, 0) >= 2:
            seen.add(t)
    stamp = now.isoformat(timespec="seconds")
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "ship").lower()).strip("-") or "ship"
    ship = {"scanId": stamp[:19] + "-" + slug, "shipName": name or "", "shipNameRaw": raw_ship, "nickname": None,
            "livery": liv if liv is not None else {"equipped": None, "owned": []},
            "parts": parts, "unparsed": unparsed, "tabsSeen": [t for t in TABS if t in seen],
            "tabsMissing": [t for t in TABS if t not in seen]}
    return {"ship": ship, "fleetType": fleet_type, "warnings": warnings, "scannedAt": stamp}


def clean_ship(ship):
    """The entry exactly as the file wants it (review-only flags removed)."""
    s = json.loads(json.dumps(ship))
    for p in s["parts"]:
        p.pop("_check", None)
        p.pop("_score", None)
    return s


def write_file(path, ship, now=None):
    """One entry per scanned ship: the newest scan replaces the older one. Written atomically."""
    path = pathlib.Path(path)
    now = now or datetime.datetime.now().astimezone()
    doc = {"scannedAt": "", "scanner": "double-o-edge", "format": FORMAT, "ships": []}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(old, dict) and isinstance(old.get("ships"), list):
                doc["ships"] = old["ships"]
        except Exception:
            try:
                path.replace(path.with_name("ship-scan.unreadable-%s.json" % now.strftime("%Y%m%d-%H%M%S")))
            except OSError:
                pass
    key = lambda s: (letters(s.get("shipName", "")), letters(s.get("nickname") or ""))
    doc["ships"] = [s for s in doc["ships"] if key(s) != key(ship)] + [ship]
    doc["scannedAt"] = now.isoformat(timespec="seconds")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return doc


# ---------------------------------------------------------------- screen + OCR engine
def grab_game():
    """The Star Citizen window if Windows reports it, otherwise every screen. A plain screenshot."""
    from PIL import ImageGrab
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
            hwnd = ctypes.windll.user32.FindWindowW(None, "Star Citizen")
            if hwnd:
                r = wintypes.RECT()
                ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
                if r.right - r.left > 400 and r.bottom - r.top > 300:
                    return ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
        except Exception:
            pass
    return ImageGrab.grab(all_screens=True)


def engine_ready():
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


_engine = None


def get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def run_ocr(img, scale_to=None):
    import numpy as np
    scale = 1.0
    if scale_to and max(img.size) > scale_to:
        scale = scale_to / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    arr = np.asarray(img.convert("RGB"))[:, :, ::-1]
    result, _ = get_engine()(arr)
    return lines_from_ocr(result, scale)


def install_engine(log=print):
    """pip install the text reader into the helper's own Python. Returns (ok, message)."""
    flags = 0x08000000 if sys.platform == "win32" else 0   # no console window
    try:
        p = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", OCR_PACKAGE],
                           capture_output=True, text=True, timeout=900, creationflags=flags)
        if p.returncode == 0 and engine_ready():
            return True, "installed"
        tail = (p.stdout + p.stderr).strip().splitlines()[-3:]
        log("scan: install failed: %s" % " | ".join(tail))
        if "No matching distribution" in p.stdout + p.stderr:
            return False, "The text reader does not support this version of Python (it needs Python 3.12 or older). Run setup.bat again, it picks 3.12."
        return False, "Could not install the text reader. Check the internet connection and try again."
    except Exception as e:
        return False, "Could not install the text reader: %s" % e


# ---------------------------------------------------------------- the scan session
class Scanner:
    def __init__(self, out_path, fixes_path=None, debug_dir=None, grab=grab_game, ocr=run_ocr, log=print, fleet_types=None):
        self.out_path, self.grab, self.ocr, self.log = pathlib.Path(out_path), grab, ocr, log
        self.fixes = Fixes(fixes_path)
        self.debug_dir = pathlib.Path(debug_dir) if debug_dir else None
        self.fleet_types = fleet_types or (lambda: [])
        self.lock = threading.Lock()
        self.phase, self.message = "idle", ""
        self.col = Collected()
        self.review = None
        self.panel = None            # cached crop box of the loadout screen
        self.last_sig, self.last_ocr, self.changed = None, 0, True
        self.last_frame_at = 0
        self.stop = threading.Event()
        self.thread = None
        self.debug_n = 0
        self.saved_to = None

    # -- state for the panel
    def state(self):
        with self.lock:
            s = {"phase": self.phase, "message": self.message, "tabs": TABS, "counts": self.col.counts(),
                 "tabNow": self.col.tab_now, "frames": self.col.frames, "ship": self.col.ships.most_common(1)[0][0] if self.col.ships else "",
                 "lastRead": int(time.time() - self.last_frame_at) if self.last_frame_at else None,
                 "seenTabs": sorted(t for t, n in self.col.tab_frames.items() if n >= 1 and t != "unknown"),
                 "path": str(self.out_path), "saved": self.saved_to}
            if self.phase in ("review", "saved") and self.review:
                r = self.review
                s["review"] = {"ship": r["ship"], "warnings": r["warnings"], "fleetType": r["fleetType"]}
            return s

    # -- control
    def start(self):
        with self.lock:
            if self.phase in ("scanning", "installing"):
                return
            self.col, self.review, self.panel, self.last_sig, self.saved_to = Collected(), None, None, None, None
            self.phase, self.message = "scanning", ""
            self.stop.clear()
        if not engine_ready():
            with self.lock:
                self.phase, self.message = "installing", "Installing the text reader (one time, about a minute)..."
            threading.Thread(target=self._install_then_scan, daemon=True).start()
            return
        self._spawn()

    def _install_then_scan(self):
        ok, msg = install_engine(self.log)
        with self.lock:
            if self.stop.is_set():
                return
            if not ok:
                self.phase, self.message = "error", msg
                return
            self.phase, self.message = "scanning", ""
        self._spawn()

    def _spawn(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def cancel(self):
        self.stop.set()
        with self.lock:
            self.phase, self.message, self.review = "idle", "", None

    def done(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=20)
        with self.lock:
            if not self.col.rows and not self.col.liveries:
                self.phase, self.message = "error", "Nothing was read yet. Open the loadout screen (mobiGlas > your ship > Customize loadout), click a tab, then press Done."
                return
            self.review = compile_ship(self.col, self.fixes, list(self.fleet_types()))
            self.phase = "review"

    def fix(self, kind, ref, raw=None, name=None, nickname=None):
        """Edits from the review screen. kind: row (change a part's text), drop (remove a row), ship (name / nickname)."""
        with self.lock:
            if not self.review:
                return
            ship = self.review["ship"]
            if kind == "ship":
                if name is not None:
                    ship["shipName"] = str(name).strip()
                ship["nickname"] = (str(nickname).strip() or None) if nickname is not None else ship["nickname"]
                return
            group = ship["parts"] if ref.get("list") == "parts" else ship["unparsed"]
            i = int(ref.get("i", -1))
            if not 0 <= i < len(group):
                return
            if kind == "drop":
                group.pop(i)
                return
            old = group[i]
            parsed = parse_part(str(raw))
            self.fixes.learn(old["raw"], str(raw).strip())
            if parsed is None:
                old["raw"] = str(raw).strip()
                return
            if ref.get("list") == "unparsed":
                group.pop(i)
                label, index = split_label(old["slot"])
                ship["parts"].append({"tab": old["tab"], "slot": old["slot"], "slotKind": slot_kind(old["slot"]), "index": index,
                                      "class": parsed["class"], "size": parsed["size"], "grade": parsed["grade"], "name": parsed["name"],
                                      "crafted": parsed["crafted"], "raw": parsed["raw"], "_check": False, "_score": 1.0})
            else:
                old.update({"class": parsed["class"], "size": parsed["size"], "grade": parsed["grade"], "name": parsed["name"],
                            "crafted": parsed["crafted"], "raw": parsed["raw"], "_check": False})

    def save(self):
        with self.lock:
            if not self.review:
                return {"error": "Nothing to save"}
            ship = clean_ship(self.review["ship"])
            if not ship["shipName"]:
                return {"error": "Type the ship name first"}
        try:
            write_file(self.out_path, ship)
        except OSError as e:
            return {"error": "Could not write %s: %s" % (self.out_path, e)}
        with self.lock:
            self.phase, self.saved_to = "saved", str(self.out_path)
        return {"ok": True, "path": str(self.out_path)}

    # -- the capture loop
    def _loop(self):
        idle_since = time.time()
        while not self.stop.is_set():
            time.sleep(.5)
            try:
                if self.step():
                    idle_since = time.time()
            except Exception as e:
                self.log("scan: %s: %s" % (type(e).__name__, e))
                time.sleep(2)
            if time.time() - idle_since > 1800:   # forgotten scan: stop reading the screen
                with self.lock:
                    self.phase, self.message = "error", "Stopped after 30 minutes with nothing new. Press SCAN THIS SHIP to start again."
                self.stop.set()

    def signature(self, img):
        crop = img.crop(self.panel) if self.panel else img
        return list(crop.convert("L").resize((64, 36)).getdata())

    def step(self, img=None):
        """One look at the screen. Returns True when a frame was read.
        Read when the picture has changed and then held still. A slowly animated background never fully settles,
        so a read is also forced every few seconds, never more often than every 1.5 s."""
        img = img or self.grab()
        sig = self.signature(img)
        prev, self.last_sig = self.last_sig, sig
        now = time.time()
        if prev is None:
            self.changed = True
            return False
        diff = sum(abs(a - b) for a, b in zip(sig, prev)) / len(sig)
        if diff >= 1.2:
            self.changed = True
        if diff >= 4:
            return False   # moving: a tab click or a scroll in progress
        if now - self.last_ocr < 1.5 or not (self.changed or now - self.last_ocr > 4):
            return False
        self.changed = False
        return self.read_frame(img)

    def read_frame(self, img):
        self.last_ocr = time.time()
        frame = None
        if self.panel:
            box = self.panel
            crop = img.crop(box)
            lines = self.ocr(crop)
            frame = analyze(lines, crop)
            if frame is None:
                self.panel = None
        if frame is None:
            lines = self.ocr(img, 1600)
            tabs = find_tabs(lines)
            strip = strip_of(tabs)
            if not strip:
                with self.lock:
                    self.message = "No loadout screen found. Open mobiGlas, pick your ship, choose Customize loadout. The game must be Borderless or Windowed."
                self.last_ocr = time.time() + 1.5   # nothing like the loadout screen: look again in a few seconds, not constantly
                self.dump(img, lines, None)
                return False
            W = strip["x1"] - strip["x0"]
            box = (max(0, int(strip["x0"] - .35 * W)), max(0, int(strip["y0"] - .12 * img.height)), min(img.width, int(strip["x1"] + .35 * W)), img.height)
            self.panel = box
            crop = img.crop(box)
            lines = self.ocr(crop)
            frame = analyze(lines, crop)
            if frame is None:
                self.panel = None
                self.dump(img, lines, None)
                return False
        self.last_ocr = time.time()
        self.last_frame_at = time.time()
        with self.lock:
            self.message = ""
            self.col.add(frame)
        self.dump(crop, lines, frame)
        return True

    def dump(self, img, lines, frame):
        """The last few frames and what was read, so a bad read can be looked at afterwards."""
        if not self.debug_dir:
            return
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            n = self.debug_n % 12
            self.debug_n += 1
            small = img if img.width <= 1800 else img.resize((1800, int(img.height * 1800 / img.width)))
            small.convert("RGB").save(self.debug_dir / ("frame%02d.jpg" % n), quality=70)
            (self.debug_dir / ("frame%02d.json" % n)).write_text(json.dumps(
                {"lines": [l.to_json() for l in lines], "frame": frame, "time": time.strftime("%H:%M:%S")}, ensure_ascii=False, indent=0, default=str), encoding="utf-8")
        except Exception:
            pass
