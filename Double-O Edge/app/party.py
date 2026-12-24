"""Party panel (beta): who is in your party and on your missions, read from Game.log only.

It never touches game memory. Names come from whatever the log happens to mention next to a player id, so a
new party mate shows as "Player ...1234" until the game prints their name somewhere (invites and kills do).
"""
import collections, json, pathlib, re, threading, time

from sctel import schema

NAMES = schema.LOCAL / "names.json"
STAMP = re.compile(rb"^<(\d{4}-\d\d-\d\dT[\d:.]+Z)>")
MARKER = re.compile(rb"CPartyMarkerComponent \w+> (Streamed in|Streaming out) party marker id \d+\. TrackedEntityId: (\d{10,13})")
JOINED = re.compile(rb"<PlayerJoined>.*?mission_id ([0-9a-f-]+) - player_id (\d{10,13})")
LEFT = re.compile(rb"<PlayerLeft>.*?mission_id ([0-9a-f-]+) - player_id (\d{10,13})")
SHARED = re.compile(rb"<MissionShared>.*?ownerId\[(\d{10,13})\] - missionId\[([0-9a-f-]+)\]")
ENDED = re.compile(rb"<EndMission>.*?MissionId\[([0-9a-f-]+)\]")
NAME1 = re.compile(rb"\[([A-Za-z][A-Za-z0-9_-]{2,30})\]\[([2-8]\d{10,11})\]")
NAME2 = re.compile(rb"ENTITY ATTACHMENT id = ([2-8]\d{10,11}) name = (\S+) to unblock removal of parent id = (\d+) name = (\S+)")
NAME4 = re.compile(rb"(?:child|parent) id = ([2-8]\d{10,11}) name = ([A-Za-z][A-Za-z0-9_-]{2,30})(?:\s|$)")
NAME3 = re.compile(rb"'([A-Za-z][A-Za-z0-9_-]{2,30})' \[([2-8]\d{10,11})\]")
ME = re.compile(rb"playerId\[([2-8]\d{10,11})\]|Client ([2-8]\d{10,11}) accept invitation")
CHAR = re.compile(rb"AccountLoginCharacterStatus_Character> .*?geid ([2-8]\d{10,11}) .*? - name (\S+) - state STATE_CURRENT")
NOTE = re.compile(rb'Added notification "(.*)$')
TEXT = re.compile(rb'^<[^>]+> (.*?): " \[\d+\]')


def _names_from(line, names):
    for m in NAME1.finditer(line):
        names[m[2].decode()] = m[1].decode()
    for m in NAME3.finditer(line):
        names[m[2].decode()] = m[1].decode()
    for m in NAME4.finditer(line):
        if not re.search(rb"_\d{6,}", m[2]):
            names[m[1].decode()] = m[2].decode()
    if (m := NAME2.search(line)):
        for pid, nm in ((m[1], m[2]), (m[3], m[4])):
            if pid[:1] in b"2345678" and not re.search(rb"_\d{6,}", nm):
                names[pid.decode()] = nm.decode()


class Party:
    def __init__(self):
        self.reset()
        try:
            self.names = json.loads(NAMES.read_text())
        except Exception:
            self.names = {}

    def reset(self):
        self.pos = 0
        self.me = None
        self.markers = {}                 # player id -> [here?, time]
        self.missions = collections.defaultdict(set)   # mission id -> other players on it
        self.ever = collections.defaultdict(set)       # mission id -> everyone who joined it, kept after it ends
        self.events = collections.deque(maxlen=14)
        self.leader = None
        self.pending = None               # notification header waiting for its text line
        self.in_party = None
        self.owner = {}                   # mission id -> player who shared it with you
        self.left = set()                 # left the party by name; the game still streams their marker out a moment later

    def feed(self, line):
        st = STAMP.match(line)
        t = st[1].decode() if st else None
        _names_from(line, self.names)
        if self.pending and (m := TEXT.match(line)):
            self.note(self.pending[0], m[1].decode("utf-8", "replace"), self.pending[1])
            self.pending = None
        elif b'Added notification "' in line and (m := NOTE.search(line)):
            self.pending = (m[1].decode("utf-8", "replace").strip(), t)
        if b"AccountLoginCharacterStatus_Character" in line and (m := CHAR.search(line)):
            self.me = m[1].decode()
            self.names[self.me] = m[2].decode()
            self.markers.pop(self.me, None)
        elif self.me is None and (m := ME.search(line)):
            self.me = (m[1] or m[2]).decode()
            self.markers.pop(self.me, None)
        if b"CPartyMarkerComponent" in line and (m := MARKER.search(line)):
            pid, here = m[2].decode(), m[1] == b"Streamed in"
            if here:
                self.left.discard(pid)
            if here or pid not in self.left:
                self.markers[pid] = [here, t]
        elif b"<PlayerJoined>" in line and (m := JOINED.search(line)):
            self.missions[m[1].decode()].add(m[2].decode())
            self.ever[m[1].decode()].add(m[2].decode())
            self.event(t, "mission", m[2].decode(), "joined your mission")
        elif b"<MissionShared>" in line and (m := SHARED.search(line)):
            # whoever shared the contract with you is on it too, but the game never sends a "joined" message for them
            if m[1].decode() != self.me:
                self.missions[m[2].decode()].add(m[1].decode())
                self.ever[m[2].decode()].add(m[1].decode())
                self.owner[m[2].decode()] = m[1].decode()
                self.event(t, "mission", m[1].decode(), "shared a mission with you")
        elif b"<PlayerLeft>" in line and (m := LEFT.search(line)):
            self.missions[m[1].decode()].discard(m[2].decode())
            self.event(t, "mission", m[2].decode(), "left your mission")
        elif b"<EndMission>" in line and (m := ENDED.search(line)):
            self.missions.pop(m[1].decode(), None)

    def event(self, t, kind, pid, text):
        if pid == self.me:
            return
        self.events.append({"t": t, "who": pid, "text": text})

    def note(self, head, text, t):
        h = head.lower()
        if h.startswith("new party leader"):
            self.leader = text.split(" is now")[0]
            self.events.append({"t": t, "text": text})
        elif h.startswith("party disbanded"):
            self.in_party = False
            self.leader = None
            self.markers = {}
            self.left = set()
            self.events.append({"t": t, "text": "Party disbanded"})
        elif h.startswith("you have joined") and text.lower().startswith("party"):
            self.in_party = True
            self.events.append({"t": t, "text": "You joined a party"})
        elif " has left the party" in text.lower():   # header "Member Left", text "<name> has left the party." (by name only): drop their card
            who = text.split(" has left the party")[0].strip()
            for pid in [k for k, v in self.names.items() if v == who]:
                self.markers.pop(pid, None)
                self.left.add(pid)
            self.events.append({"t": t, "text": who + " left the party"})
        elif h.startswith("new member joined") and "channel" in text:
            self.events.append({"t": t, "text": text.rstrip(".")})
        elif h.startswith("party launch"):
            self.events.append({"t": t, "text": head.strip()})
        elif "invite" in text.lower() and "party" in text.lower() and not h.startswith("party"):
            self.events.append({"t": t, "text": head + " invited you to a party"})

    def view(self):
        nm = lambda pid: self.names.get(pid) or "Player ..." + pid[-4:]
        rows = {}
        for pid, (here, t) in self.markers.items():
            if pid != self.me:
                rows[pid] = {"id": pid, "name": nm(pid), "state": "tracked" if here else "away", "since": t, "missions": 0}
        for members in self.missions.values():
            for pid in members:
                if pid != self.me:
                    r = rows.setdefault(pid, {"id": pid, "name": nm(pid), "state": "mission", "since": None, "missions": 0})
                    r["missions"] += 1
        order = {"tracked": 0, "mission": 1, "away": 2}
        events = [dict(e, text=(nm(e["who"]) + " " + e["text"]) if e.get("who") else e["text"]) for e in self.events]
        return {"me": nm(self.me) if self.me else None, "leader": self.leader, "inParty": self.in_party,
                "members": sorted(rows.values(), key=lambda r: (order[r["state"]], r["name"].lower())),
                "events": events[::-1][:8],
                "crew": {mid: sorted(nm(p) for p in ms if p != self.me) for mid, ms in self.ever.items() if ms},
                "sharedBy": {mid: nm(p) for mid, p in self.owner.items()},
                "now": {mid: sorted(nm(p) for p in ms if p != self.me) for mid, ms in self.missions.items() if ms}}


def read_more(party, path):
    size = path.stat().st_size
    if size < party.pos:
        party.reset()
    with path.open("rb") as f:
        f.seek(party.pos)
        for line in f:
            if not line.endswith(b"\n"):
                break
            party.pos += len(line)
            party.feed(line)


def run(state, log):
    party = Party()
    # learn names from recent old logs once, so people you've played with before show their handle
    try:
        for old in sorted(log.parent.glob("logbackups/*.log"))[-12:]:
            if old.stat().st_size < 40_000_000:
                with old.open("rb") as f:
                    for line in f:
                        if b"[2" in line or b"id = 2" in line:
                            _names_from(line, party.names)
    except OSError:
        pass
    saved = 0
    while True:
        try:
            read_more(party, log)
            state["party"] = party.view()
            if len(party.names) != saved:
                saved = len(party.names)
                NAMES.parent.mkdir(parents=True, exist_ok=True)
                NAMES.write_text(json.dumps(party.names))
        except Exception as e:
            state["party"] = {"error": str(e), "members": [], "events": []}
        time.sleep(2)
