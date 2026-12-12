"""Follow the player's own keybinds: overlay the game's actionmaps.xml (rebinds only) on layout.json."""
import copy
import xml.etree.ElementTree as ET

import keys

NAMES = {"np_period": None, "pgup": "pageup", "pgdn": "pagedown", "escape": "esc"}
NAMES.update({f"np_{i}": f"num{i}" for i in range(10)})
_cache = {"stamp": None, "binds": {}}


def read(path):
    """{"actionmap/action": "key combo", or None if cleared or not a key we can send}. Re-reads on change."""
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
        if stamp != _cache["stamp"]:
            found = {}
            for amap in ET.parse(path).getroot().iter("actionmap"):
                for action in amap.findall("action"):
                    for rebind in action.findall("rebind"):
                        device, _, value = rebind.get("input", "").partition("_")
                        if device.startswith("kb"):
                            found[f"{amap.get('name')}/{action.get('name')}"] = convert(value)
                        elif device.startswith("mo"):
                            found.setdefault(f"{amap.get('name')}/{action.get('name')}", None)
            _cache.update(stamp=stamp, binds=found)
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


def apply(layout, binds):
    out = copy.deepcopy(layout)
    buttons = list(out["fixed"])
    for mode in out["modes"].values():
        for group in mode["groups"]:
            for b in group["buttons"]:
                buttons += [b, *b.get("popup", {}).get("buttons", [])]
    for b in buttons:
        actions = b.get("action", [])
        for name in [actions] if isinstance(actions, str) else actions:
            if name in binds:
                if binds[name]:
                    b["key"] = binds[name]
                else:  # never press the old key for something that was moved elsewhere
                    b["key"], b["label"] = "", b["label"] + " (no key)"
                break
    return out
