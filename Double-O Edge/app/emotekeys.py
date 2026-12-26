"""Give every emote in Star Citizen its own key, without disturbing the player's other keybinds.

Builds a keybind file the player loads in the game (Options > Keybindings). The file holds every key they already use,
copied exactly, plus a key for each emote they have not bound. Keys that are already taken are never reused."""
import copy
import datetime
import shutil
import xml.etree.ElementTree as ET

ACTIONS = ("agree angry atease attention blah bored bow burp cheer chicken clap come cry dance disagree failure flex "
           "flirt gasp gloat greet laugh launch point rude salute sit sleep smell taunt threaten wait wave whistle").split()
FILE_NAME = "Double-O Edge keybinds.xml"
MAP = "player_emotes"
# The key each emote gets when it is free. layout.json uses the same table for players who have not loaded the file.
_SLOTS = list("abcdefghijklmnopqrstuvwxyz") + list("12345678")
PREFERRED = {a: "rctrl+rshift+" + s for a, s in zip(ACTIONS, _SLOTS)}
# Spare keys, tried in order when a preferred one is taken.
SPARE = ["rctrl+rshift+" + c for c in list("90") + ["f%d" % i for i in range(1, 13)]] + \
        ["ralt+rctrl+" + c for c in list("abcdefghijklmnopqrstuvwxyz1234567890")]


def folder(actionmaps):
    """The game's Controls/Mappings folder, next to the Profiles folder that holds actionmaps.xml."""
    return actionmaps.parents[2] / "Controls" / "Mappings"


def _rebinds(path):
    """{(map, action): [input, ...]} for every rebind in a keybind file; {} if it can't be read."""
    out = {}
    try:
        for am in ET.parse(path).getroot().iter("actionmap"):
            for a in am.findall("action"):
                for r in a.findall("rebind"):
                    out.setdefault((am.get("name"), a.get("name")), []).append(r.get("input", ""))
    except (OSError, ET.ParseError):
        pass
    return out


def _taken(actionmaps):
    """Every keyboard combo already in use: the live keybinds and any keybind files in the Mappings folder
    (our own file excluded, it is rebuilt from scratch)."""
    used = set()
    files = [actionmaps]
    try:
        files += [f for f in folder(actionmaps).glob("*.xml") if f.name != FILE_NAME]
    except OSError:
        pass
    for f in files:
        for inputs in _rebinds(f).values():
            for i in inputs:
                dev, _, val = i.partition("_")
                if dev.startswith("kb") and val.strip():
                    used.add(val.strip().lower())
    return used


def status(actionmaps):
    """How far along this player is: how many emotes have a key in the game, and whether our file is written."""
    live = _rebinds(actionmaps)
    bound = sum(1 for a in ACTIONS if live.get((MAP, "emote_" + a)))
    try:
        written = (folder(actionmaps) / FILE_NAME).exists()
    except OSError:
        written = False
    return {"bound": bound, "total": len(ACTIONS), "file": written}


def build(actionmaps, backup_dir, quiet=False):
    """Write the keybind file. Returns {ok, added, kept, moved, file, backup} or {error}.
    quiet=True is the automatic refresh: no backup copy, and the file is only rewritten when its content changed."""
    try:
        dest_dir = folder(actionmaps)
        dest_dir.mkdir(parents=True, exist_ok=True)
        if actionmaps.exists():
            orig = ET.parse(actionmaps).getroot()
        else:
            orig = ET.Element("ActionMaps")
        backup = None
        if actionmaps.exists() and not quiet:
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / ("actionmaps-before-emotes %s.xml" % datetime.datetime.now().strftime("%Y-%m-%d %H%M"))
            shutil.copy2(actionmaps, backup)

        used = _taken(actionmaps)
        root = ET.Element("ActionMaps", version="1", optionsVersion="2", rebindVersion="2", profileName="doe-keybinds")
        head = ET.SubElement(root, "CustomisationUIHeader", label="doe-keybinds", image="",
                             description="Your current keybinds plus a key for every emote")
        dev = ET.SubElement(head, "devices")
        ET.SubElement(dev, "keyboard", instance="1")
        ET.SubElement(dev, "mouse", instance="1")
        ET.SubElement(root, "modifiers")
        emotes = None
        for am in orig.iter("actionmap"):
            node = copy.deepcopy(am)
            root.append(node)
            if am.get("name") == MAP:
                emotes = node
        if emotes is None:
            emotes = ET.SubElement(root, "actionmap", name=MAP)
        have = {a.get("name") for a in emotes.findall("action") if a.findall("rebind")}
        added = moved = 0
        spare = iter(SPARE)
        for name in ACTIONS:
            if "emote_" + name in have:
                continue
            combo = PREFERRED[name]
            if combo in used:
                combo = next((c for c in spare if c not in used), None)
                if combo is None:
                    continue
                moved += 1
            used.add(combo)
            node = next((a for a in emotes.findall("action") if a.get("name") == "emote_" + name), None)
            if node is None:
                node = ET.SubElement(emotes, "action", name="emote_" + name)
            ET.SubElement(node, "rebind", input="kb1_" + combo)
            added += 1
        ET.indent(root, space=" ")
        text = ET.tostring(root, encoding="unicode") + "\n"
        data = text.replace("\n", "\r\n").encode("utf-8")
        target = dest_dir / FILE_NAME
        try:
            same = target.read_bytes() == data
        except OSError:
            same = False
        if not same:
            target.write_bytes(data)
        return {"ok": True, "added": added, "kept": len(have), "moved": moved, "file": str(dest_dir / FILE_NAME),
                "backup": str(backup) if backup else ""}
    except (OSError, ET.ParseError) as e:
        return {"error": "Could not write the keybind file: %s" % e}


def sync(actionmaps):
    """Keep the keybind file equal to "everything you have bound in the game right now, plus an emote key for every emote",
    so loading it again can never undo a key the player changed or added after the first setup.
    Only does anything once the player has used SET UP EMOTE KEYS (the file exists). Returns the build result or None."""
    try:
        if not (folder(actionmaps) / FILE_NAME).exists() or not actionmaps.exists():
            return None
    except OSError:
        return None
    return build(actionmaps, None, quiet=True)
