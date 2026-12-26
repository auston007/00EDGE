"""Follow the player's own keybinds: overlay the game's actionmaps.xml (rebinds only) on layout.json."""
import copy
import xml.etree.ElementTree as ET

import keys

NAMES = {"np_period": None, "pgup": "pageup", "pgdn": "pagedown", "escape": "esc"}
NAMES.update({f"np_{i}": f"num{i}" for i in range(10)})
_cache = {"stamp": None, "binds": {}}


def _parse(path):
    found = {}
    for amap in ET.parse(path).getroot().iter("actionmap"):
        for action in amap.findall("action"):
            for rebind in action.findall("rebind"):
                device, _, value = rebind.get("input", "").partition("_")
                if device.startswith("kb"):
                    found[f"{amap.get('name')}/{action.get('name')}"] = convert(value)
                elif device.startswith("mo"):
                    found.setdefault(f"{amap.get('name')}/{action.get('name')}", None)
    return found


def exported(path):
    """Keybind files the player exported from the game (Options > Keybindings), oldest first. They list the keys that
    were in use when saved, defaults included, so buttons can follow keys that were never rebound."""
    try:
        folder = path.parents[2] / "Controls" / "Mappings"
        return sorted((f for f in folder.glob("*.xml") if f.is_file()), key=lambda f: f.stat().st_mtime_ns)
    except (OSError, IndexError):
        return []


def read(path):
    """{"actionmap/action": "key combo", or None if cleared or not a key we can send}. Re-reads on change.
    The live actionmaps.xml (rebinds) wins over exported files, and a newer export wins over an older one."""
    try:
        exp = exported(path)
        stamp = (str(path), path.stat().st_mtime_ns, tuple((f.name, f.stat().st_mtime_ns) for f in exp))
        if stamp != _cache["stamp"]:
            found = {}
            for f in exp:
                try:
                    found.update(_parse(f))
                except (OSError, ET.ParseError):
                    pass
            found.update(_parse(path))
            _cache.update(stamp=stamp, binds=found, exported=[f.name for f in exp])
    except (OSError, ET.ParseError):  # missing, or the game is half way through saving: keep the last good one
        pass
    return _cache["binds"]


def convert(value):
    parts = [NAMES.get(p, p) for p in value.strip().lower().split("+")]
    try:
        combo = "+".join(parts)
        keys.parse(combo)
        return combo
    except (ValueError, TypeError):
        return None


def _flat(buttons):
    for b in buttons:
        yield b
        yield from _flat(b.get("popup", {}).get("buttons", []))


def apply(layout, binds):
    out = copy.deepcopy(layout)
    buttons = list(out["fixed"])
    for mode in out["modes"].values():
        for group in mode["groups"]:
            buttons += _flat(group["buttons"])
    for b in buttons:
        actions = b.get("action", [])
        for name in [actions] if isinstance(actions, str) else actions:
            if name in binds:
                if binds[name]:
                    b["key"] = binds[name]
                    b.pop("say", None)   # an emote the player has a key for: press that key instead of typing in chat
                else:  # never press the old key for something that was moved elsewhere
                    b["key"], b["nokey"] = "", True   # the UI draws a big red X on it; the label (and so the id) stays the same
                break
    return out
