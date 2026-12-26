"""Runs first when the helper starts. An update can need an add-on the first install did not have (requirements.txt changes).
The launcher installs add-ons when you double-click it, but an update restarts the helper by itself, so do the same here:
if requirements.txt differs from what was installed, install it now, quietly. Windows installs only; stdlib only."""
import os, pathlib, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent


def ensure(log=print):
    if sys.platform != "win32":
        return False
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return False
    marker = pathlib.Path(local) / "Double-O Edge" / "installed.txt"
    want = HERE / "requirements.txt"
    try:
        have_bytes = marker.read_bytes()   # no marker: this is not a normal install (or setup never ran); leave it to the launcher
        want_bytes = want.read_bytes()
    except OSError:
        return False
    if have_bytes == want_bytes:
        return False
    log("selfheal: requirements changed, installing add-ons")
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(want)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=600, creationflags=0x08000000)
    except Exception as e:
        log("selfheal: could not run pip: %r" % (e,))
        return False
    if r.returncode != 0:
        log("selfheal: pip failed: " + (r.stderr or b"").decode("utf-8", "replace")[-300:])
        return False
    try:
        marker.write_bytes(want_bytes)   # byte for byte, the same as the launcher's check compares
    except OSError:
        pass
    log("selfheal: add-ons installed")
    return True
