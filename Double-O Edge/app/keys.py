"""One tap on the screen = one key press (or hold) sent to Star Citizen, and only to Star Citizen."""
import ctypes, re, sys, threading, time

DRY_RUN = sys.platform != "win32"
_lock = threading.Lock()

SCAN = dict(zip("1234567890", range(0x02, 0x0C)))
SCAN.update(zip("qwertyuiop", range(0x10, 0x1A)))
SCAN.update(zip("asdfghjkl", range(0x1E, 0x27)))
SCAN.update(zip("zxcvbnm", range(0x2C, 0x33)))
SCAN.update({f"f{i}": 0x3A + i for i in range(1, 11)})
SCAN.update(f11=0x57, f12=0x58, esc=0x01, tab=0x0F, enter=0x1C, space=0x39, backspace=0x0E, comma=0x33,
            lshift=0x2A, rshift=0x36, lctrl=0x1D, lalt=0x38)
SCAN.update(minus=0x0C, equals=0x0D, lbracket=0x1A, rbracket=0x1B, semicolon=0x27, apostrophe=0x28, grave=0x29,
            backslash=0x2B, period=0x34, slash=0x35)
SCAN.update(num7=0x47, num8=0x48, num9=0x49, num4=0x4B, num5=0x4C, num6=0x4D, num1=0x4F, num2=0x50, num3=0x51, num0=0x52)
EXTENDED = dict(rctrl=0x1D, ralt=0x38, up=0x48, down=0x50, left=0x4B, right=0x4D, insert=0x52, delete=0x53,
                home=0x47, end=0x4F, pageup=0x49, pagedown=0x51)


def parse(combo):
    out = []
    for name in combo.lower().split("+"):
        name = name.strip()
        if name in SCAN:
            out.append((SCAN[name], False))
        elif name in EXTENDED:
            out.append((EXTENDED[name], True))
        else:
            raise ValueError(f"unknown key '{name}' in '{combo}'")
    return out


if sys.platform == "win32":
    from ctypes import wintypes as W
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD), ("extra", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):  # only here so INPUT has the size Windows expects
        _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD), ("extra", ULONG_PTR)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", W.DWORD), ("u", _U)]

    user32.FindWindowW.restype = W.HWND
    user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
    user32.GetForegroundWindow.restype = W.HWND
    user32.SetForegroundWindow.argtypes = [W.HWND]

    def _send(scan, ext, up):
        flags = 0x0008 | (0x0001 if ext else 0) | (0x0002 if up else 0)
        i = INPUT(1, _U(ki=KEYBDINPUT(0, scan, flags, 0, 0)))
        return user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i)) == 1

    def focus_game():
        """Touching the Edge moves focus there, so hand it back to the game before typing."""
        game = user32.FindWindowW("CryENGINE", None) or user32.FindWindowW(None, "Star Citizen ")
        game = game or user32.FindWindowW(None, "Star Citizen")
        if not game:
            return False
        if user32.GetForegroundWindow() != game:
            _send(0x38, False, False)  # a tapped Alt lets Windows allow the focus change
            user32.SetForegroundWindow(game)
            _send(0x38, False, True)
            time.sleep(0.08)
        return user32.GetForegroundWindow() == game


def press(combo, hold_ms=60):
    chord = parse(combo)
    hold = max(30, min(int(hold_ms), 5000)) / 1000
    with _lock:
        if DRY_RUN:
            print(f"[demo] would press {combo} for {hold:.2f}s")
            return True, f"demo: {combo}"
        if not focus_game():
            return False, "Star Citizen window not found or not focusable"
        sent, ok = [], True
        try:
            for scan, ext in chord:
                ok = _send(scan, ext, False) and ok
                sent.append((scan, ext))
                time.sleep(0.02)
            time.sleep(hold)
        finally:
            for scan, ext in reversed(sent):
                _send(scan, ext, True)
        return ok, combo if ok else "Windows blocked the key press"


SAY_OK = re.compile(r"^/[a-z0-9_]{1,24}$")   # a slash command and nothing else; the text only ever comes from layout.json


def say(chat_key, text):
    """Open the game's chat box, type one slash command (an emote) and send it. Only letters, digits and _ after a /."""
    if not SAY_OK.match(text or ""):
        return False, "not an emote command"
    with _lock:
        if DRY_RUN:
            print(f"[demo] would open chat with {chat_key} and type {text}")
            return True, f"demo: {text}"
        if not focus_game():
            return False, "Star Citizen window not found or not focusable"
        ok = True
        opener = parse(chat_key)

        def tap(scan, ext=False, shift=False):
            nonlocal ok
            if shift:
                ok = _send(0x2A, False, False) and ok
            ok = _send(scan, ext, False) and ok
            time.sleep(0.03)
            ok = _send(scan, ext, True) and ok
            if shift:
                ok = _send(0x2A, False, True) and ok
            time.sleep(0.03)
        for scan, ext in opener:
            tap(scan, ext)
        time.sleep(0.45)   # let the chat box open before typing into it
        for ch in text:
            if ch == "_":
                tap(SCAN["minus"], shift=True)
            elif ch == "/":
                tap(SCAN["slash"])
            else:
                tap(SCAN[ch])
        time.sleep(0.1)
        tap(SCAN["enter"])
        return ok, text if ok else "Windows blocked the key press"
