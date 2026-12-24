"""Read the rank bars off a screenshot of mobiGlas > Reputation.

Plain screen capture (the same Windows call a screenshot tool uses): it never touches the game process.
Each rank has a thin mint bar. Earned ranks are full; the bar after them shows progress in the current rank.
"""
import re
from PIL import Image, ImageChops, ImageGrab

PITCH_X, PITCH_Y = 1.87, 1.91   # tile spacing, in bar widths


def mint(image):
    r, g, b = image.convert("RGB").split()
    pick = lambda band, lo, hi: band.point(lambda v: 255 if lo <= v <= hi else 0)
    return ImageChops.multiply(ImageChops.multiply(pick(r, 90, 225), pick(g, 218, 255)),
                               ImageChops.multiply(pick(b, 175, 248), pick(ImageChops.subtract(g, r), 40, 255)))


def shapes(mask):
    """Connected runs of mint pixels as [left, top, right, bottom, pixel count]."""
    width, height = mask.size
    data, done, live = mask.tobytes(), [], []
    for y in range(height):
        row = data[y * width:(y + 1) * width]
        now = []
        for m in re.finditer(rb"\xff{2,}", row):
            left, right = m.start(), m.end()
            box = [left, y, right, y + 1, right - left]
            for other in [o for o in live if o[0] < right and left < o[2]]:
                live.remove(other)
                box = [min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), y + 1, box[4] + other[4]]
            for other in [o for o in now if o[0] < box[2] and box[0] < o[2]]:
                now.remove(other)
                box = [min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), y + 1, box[4] + other[4]]
            now.append(box)
        done += live
        live = now
    return done + live


def track_right(image, bar):
    """Where the grey-blue empty track after a mint bar ends (x), or None if no track follows it."""
    rgb = image.convert("RGB")
    y, x = (bar[1] + bar[3]) // 2, bar[2]
    end = x
    miss = 0
    while x < rgb.width and miss < 4:
        r, g, b = rgb.getpixel((x, y))
        if abs(r - 74) < 20 and abs(g - 98) < 20 and abs(b - 119) < 20 and b > r + 25:
            end, miss = x, 0
        else:
            miss += 1
        x += 1
    return end if end - bar[2] >= 6 else None


def stubs(mask):
    """Thin horizontal mint runs that keep the same left/right edges for 2-12 rows -> [left, top, right, bottom].
    Unlike shapes() this does not merge with a bright tile outline the stub happens to sit near."""
    width, height = mask.size
    data, out, live = mask.tobytes(), [], {}
    for y in range(height + 1):
        row = data[y * width:(y + 1) * width] if y < height else b""
        now = {}
        for m in re.finditer(rb"\xff{4,}", row):
            key = (m.start(), m.end())
            hit = next((k for k in live if abs(k[0] - key[0]) <= 1 and abs(k[1] - key[1]) <= 1), None)
            now[key] = [live.pop(hit)[0], live.get(hit, [0])[0]] if False else None
            now[key] = (live[hit][0] if hit else y, hit or key)
            if hit:
                live.pop(hit)
        for k, (top, first) in live.items():
            if 2 <= y - top <= 12:
                out.append([first[0], top, first[1], y])
        live = now
    return out


def short_first_bar(image, found=None):
    """The very first rank can have just a short mint stub (a few % of progress) followed by a long empty track,
    which is too short for the grid search. Find a thin mint stub whose track runs on to the right
    (any shade of blue, so it works over a bright or blurry backdrop) -> (0, progress 0..1), or None."""
    rgb = image.convert("RGB")
    best = None
    for s in stubs(mint(image)):
        h, w = s[3] - s[1], s[2] - s[0]
        if not (4 <= w <= 200 and w >= 2 * h):
            continue
        y, x0 = (s[1] + s[3]) // 2, s[2] + 3
        if x0 + 40 >= rgb.width:
            continue
        ref = rgb.getpixel((x0, y))
        if not (ref[2] > ref[0] + 40 and ref[1] > ref[0] + 25):   # a blue-ish track, not the background
            continue
        end, miss, x, prev = x0, 0, x0, ref
        while x < rgb.width and miss < 3:
            p = rgb.getpixel((x, y))
            if all(abs(p[i] - ref[i]) <= 24 for i in range(3)) and all(abs(p[i] - prev[i]) <= 8 for i in range(3)):
                end, miss, prev = x, 0, p   # the track fades slowly; a jump of colour is its end
            else:
                miss += 1
            x += 1
        total = end - s[0] + 1
        if total >= 80 and total > w * 1.04:
            cand = (round(w / total, 3), total)
            if best is None or cand[1] > best[1]:
                best = cand
    return (0, best[0]) if best else None


def read(image):
    """-> (full bars, progress 0..1 in the next one), or None when no rank bars are visible."""
    mask = mint(image)
    found = shapes(mask)
    thin = [s for s in found if 3 <= s[3] - s[1] <= 16 and s[2] - s[0] >= 60
            and s[4] >= .6 * (s[2] - s[0]) * min(s[3] - s[1], 6)]
    best = []
    for bar in thin:   # full bars: the biggest set of equal-width bars sitting on the same tile grid
        w = bar[2] - bar[0]
        group = []
        for s in thin:
            if abs((s[2] - s[0]) - w) > .09 * w:
                continue
            col, row = (s[0] - bar[0]) / (PITCH_X * w), (s[1] - bar[1]) / (PITCH_Y * w)
            if abs(col - round(col)) < .13 and abs(row - round(row)) < .13 and abs(col) <= 3.2 and abs(row) <= 2.2:
                group.append(s)
        if (len(group), w) > (len(best), (best[0][2] - best[0][0]) if best else 0):
            best = group
    if not best:
        return short_first_bar(image, found)
    if len(best) == 1:   # a lone bar: if the empty track continues after it, it is progress in the first rank, not an earned rank
        only = best[0]
        end = track_right(image, only)
        if end and (end - only[0]) > 1.03 * (only[2] - only[0]):
            return (0, round((only[2] - only[0]) / (end - only[0]), 3))
    width = sorted(s[2] - s[0] for s in best)[len(best) // 2]
    top = min(s[1] for s in best)
    rows = {}
    for s in best:
        rows.setdefault(round((s[1] - top) / (PITCH_Y * width)), []).append(s)
    last_row = max(rows)
    last = max(rows[last_row], key=lambda s: s[0])
    # Rows lower on the screen look slightly wider (perspective), so judge the last bar against its own row,
    # or the row above when it is alone. A bar more than ~2.5% short is progress in that rank, not an earned one.
    mates = [s for s in rows[last_row] if s is not last] or ([s for s in rows.get(last_row - 1, [])] if last_row else [])
    if mates:
        ref = max(s[2] - s[0] for s in mates)
        if last[2] - last[0] < .975 * ref:
            rows[last_row].remove(last)
            partial = round((last[2] - last[0]) / ref, 3)
            full = sum(len(r) for r in rows.values())
            return (full, partial) if full else None
    # The progress bar is either the next tile to the right or the first tile of the next row.
    # (Hauling and bounty tracks start with a "Not Eligible" tile that has no mint bar, hence two row starts.)
    first_x, next_y = min(s[0] for s in best), last[1] + PITCH_Y * width
    progress = 0.0
    for x, y in [(last[0] + PITCH_X * width, last[1]), (first_x, next_y), (first_x - PITCH_X * width, next_y)]:
        near = [s for s in found if s[3] - s[1] <= 16 and abs(s[0] - x) < .16 * width
                and abs(s[1] - y) < .13 * width and s[2] - s[0] < .975 * width]
        if near:
            progress = max(s[2] - s[0] for s in near) / width
            break
    return len(best), round(progress, 3)


def grab():
    """Read every monitor at once and use whatever part of it shows rank bars."""
    return read(ImageGrab.grab(all_screens=True))


def score(result, ranks, current):
    """Turn bars into points. ranks = [{name, minReputation}] ascending; current = today's estimate."""
    full, progress = result
    index = min(full, len(ranks) - 1)
    low = ranks[index]["minReputation"]
    if index + 1 < len(ranks) and full < len(ranks):
        points = round(low + progress * (ranks[index + 1]["minReputation"] - low))
    else:
        points = max(low, current)   # top rank has no end point to measure against
    return {"points": points, "rank": ranks[index]["name"], "pct": round(100 * progress)}
