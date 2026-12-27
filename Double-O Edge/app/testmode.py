"""Test session recorder. Does nothing unless a file called test-mode.txt sits next to the launcher.
While it is there, one line per event goes to .tmp/test-session.log: every seat change (with a trimmed copy of what the game
reported), every button press (what was sent and what came back), and which mode the panel chose. Stdlib only."""
import json, pathlib, time

TOP = pathlib.Path(__file__).resolve().parent.parent
FLAG = TOP / "test-mode.txt"
LOG = pathlib.Path(__file__).resolve().parent / ".tmp" / "test-session.log"
_MAX = 4_000_000


def on():
    try:
        return FLAG.exists()
    except OSError:
        return False


def trim(obj, depth=0):
    """Keep the shape and the small values; cut long lists and strings so one line stays readable."""
    if isinstance(obj, dict):
        return {k: trim(v, depth + 1) for k, v in list(obj.items())[:60]} if depth < 5 else "{...}"
    if isinstance(obj, list):
        return [trim(v, depth + 1) for v in obj[:6]] + (["...%d more" % (len(obj) - 6)] if len(obj) > 6 else [])
    if isinstance(obj, str):
        return obj[:120]
    return obj


def log(kind, **kv):
    if not on():
        return
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > _MAX:
            LOG.replace(LOG.with_suffix(".old"))
        kv = {k: trim(v) for k, v in kv.items()}
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "kind": kind, **kv}, ensure_ascii=False) + "\n")
    except OSError:
        pass
