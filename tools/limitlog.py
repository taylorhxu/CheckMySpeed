#!/usr/bin/env python3
"""Check My Speed pipeline: Waze data export -> per-trip speed vs speed-limit data.

Usage:
  python3 limitlog.py --zip waze-data-archive.zip --password XXXX --out site/ \
      [--existing-index site/data/trips.json] [--only 2026-10-14] [--overrides overrides.json]

Needs network access to overpass-api.de (speed limits) and tile.openstreetmap.org (basemap).
Writes:
  site/data/trips.json           index of all processed trips (merged with --existing-index)
  site/data/trip-<id>.json       points, speeds, matched roads, limits, over-limit stretches
  site/maps/<id>.jpg             stitched OpenStreetMap basemap for the trip
"""
import argparse, csv, io, json, math, os, re, sys, time, zipfile, urllib.request, urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
LONDON = ZoneInfo("Europe/London")

def utc_to_local(s):
    """Waze export times are UTC (labelled UTC/GMT). Convert to UK local time (GMT/BST)."""
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(LONDON)

UA = "LimitLog/1.0 (personal driving review; low volume)"
MPS_TO_MPH = 2.2369363
OVERPASS = "https://overpass-api.de/api/interpreter"
TILE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ROAD_RE = ("^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|"
           "motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$")

def thr(limit):  # Met / NPCC enforcement threshold, 10% + 2 mph
    return round(limit * 1.1 + 2)

# ---------------------------------------------------------------- reading the export
def read_activity(zip_path, password):
    try:
        import pyzipper
        zf = pyzipper.AESZipFile(zip_path)
    except ImportError:
        zf = zipfile.ZipFile(zip_path)
    if password:
        zf.setpassword(password.encode())
    text = None
    for n in zf.namelist():
        if n.startswith("account_activity") and n.endswith(".csv"):
            t = zf.read(n).decode("utf-8-sig")
            if "Location details" in t:
                text = t
    if text is None:
        sys.exit("No 'Location details' section found in the export.")
    return text

PT_RE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\+00\((-?[\d.]+) (-?[\d.]+)\)")
PLACE_RE = re.compile(r"^(.*?)\s*\((-?[\d.]+) (-?[\d.]+)\)\s*$")

def parse_sections(text):
    lines = text.splitlines()
    def section(title):
        if title not in lines:
            return []
        i = lines.index(title) + 2
        out = []
        while i < len(lines) and lines[i].strip():
            out.append(lines[i]); i += 1
        return out
    trips = []
    for row in section("Location details"):
        key, coords = row.split(",", 1)
        pts = [(utc_to_local(m[1]), float(m[3]), float(m[2])) for m in PT_RE.finditer(coords)]
        pts.sort(key=lambda p: p[0])
        dedup = [p for i, p in enumerate(pts) if i == 0 or p[0] > pts[i - 1][0]]
        trips.append(dedup)
    drives = []
    for row in csv.reader(section("Drive summary")):
        if len(row) < 3:
            continue
        try:
            t = utc_to_local(row[0].replace(" GMT", "").replace(" UTC", ""))
        except ValueError:
            continue
        drives.append((t, row[1], row[2]))
    favs = {}
    for row in csv.reader(section("Favorites")):
        if len(row) >= 2:
            m = PLACE_RE.match(row[0])
            if m:
                favs[(round(float(m[3]), 3), round(float(m[2]), 3))] = row[1].strip()
    return trips, drives, favs

def place_label(raw, favs):
    m = PLACE_RE.match(raw or "")
    if not m:
        return None
    lat, lon = float(m[3]), float(m[2])
    for (fla, flo), name in favs.items():
        if abs(fla - lat) < 0.002 and abs(flo - lon) < 0.003:
            return name
    name = m[1]
    for pre in ("United Kingdom England London ", "UK Greater London ", "United Kingdom England ", "UK "):
        if name.startswith(pre):
            name = name[len(pre):]
    return name.strip() or None

# ---------------------------------------------------------------- geometry
def hav(a_lat, a_lon, b_lat, b_lon):
    r = math.pi / 180
    h = math.sin((b_lat - a_lat) * r / 2) ** 2 + math.cos(a_lat * r) * math.cos(b_lat * r) * math.sin((b_lon - a_lon) * r / 2) ** 2
    return 2 * 6371000 * math.asin(min(1, math.sqrt(h)))

def local_xy(lat0, lon0):
    k = math.cos(lat0 * math.pi / 180)
    return lambda lat, lon: ((lon - lon0) * 111320 * k, (lat - lat0) * 110540)

def bearing(dx, dy):
    return (math.degrees(math.atan2(dx, dy)) + 360) % 360

def angdiff(a, b):
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d

# ---------------------------------------------------------------- speeds
def speeds(pts, window=8.0):
    """Speed at each point = distance along the trace over the shortest window >= `window` s around it."""
    n = len(pts)
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + hav(pts[i - 1][1], pts[i - 1][2], pts[i][1], pts[i][2]))
    ts = [p[0].timestamp() for p in pts]
    out = []
    for i in range(n):
        lo, hi = i, i
        while ts[hi] - ts[lo] < window and (lo > 0 or hi < n - 1):
            # grow toward the side with the shorter time gap, keeping it centred
            left = ts[lo] - ts[lo - 1] if lo > 0 else 1e9
            right = ts[hi + 1] - ts[hi] if hi < n - 1 else 1e9
            if left <= right: lo -= 1
            else: hi += 1
        dt = ts[hi] - ts[lo]
        if dt <= 0 or dt > 45:  # long gaps (stopped / lost signal) -> treat as slow, not fast
            v = 0.0 if dt > 45 and (cum[hi] - cum[lo]) / max(dt, 1) < 3 else ((cum[hi] - cum[lo]) / dt if dt > 0 else 0.0)
        else:
            v = (cum[hi] - cum[lo]) / dt
        out.append(v * MPS_TO_MPH)
    return out, cum

# ---------------------------------------------------------------- speed limits from OpenStreetMap
def parse_maxspeed(v, highway):
    if not v:
        return None
    v = v.strip().lower()
    if v in ("gb:nsl_single", "national", "uk:nsl_single"):
        return 60
    if v in ("gb:nsl_dual", "uk:nsl_dual", "gb:motorway", "uk:motorway"):
        return 70
    m = re.match(r"^(\d+)\s*mph$", v)
    if m:
        return int(m[1])
    m = re.match(r"^(\d+)$", v)
    if m:  # bare number = km/h in OSM
        return int(round(int(m[1]) / 1.609344 / 5) * 5)
    return None

def overpass_corridor(pts, cache_dir, radius=30):
    step = max(1, len(pts) // 350)
    line = [p for p in pts[::step]] + [pts[-1]]
    coords = ",".join(f"{p[1]:.5f},{p[2]:.5f}" for p in line)
    q = f'[out:json][timeout:90];way["highway"~"{ROAD_RE}"](around:{radius},{coords});out body geom;'
    import hashlib
    key = hashlib.sha1(q.encode()).hexdigest()[:16]
    cpath = os.path.join(cache_dir, f"overpass-{key}.json")
    if os.path.exists(cpath):
        return json.load(open(cpath))
    data = urllib.parse.urlencode({"data": q}).encode()
    for attempt in range(4):
        try:
            req = urllib.request.Request(OVERPASS, data=data, headers={"User-Agent": UA})
            res = json.load(urllib.request.urlopen(req, timeout=120))
            json.dump(res, open(cpath, "w"))
            return res
        except Exception as e:
            if attempt == 3:
                raise SystemExit(f"Overpass request failed: {e}")
            time.sleep(10 * (attempt + 1))

def build_ways(osm, overrides):
    ways = []
    for el in osm.get("elements", []):
        if el.get("type") != "way" or "geometry" not in el:
            continue
        tg = el.get("tags", {})
        hw = tg.get("highway", "")
        lim = parse_maxspeed(tg.get("maxspeed"), hw)
        fwd = parse_maxspeed(tg.get("maxspeed:forward"), hw)
        bwd = parse_maxspeed(tg.get("maxspeed:backward"), hw)
        src = "OpenStreetMap" if (lim or fwd or bwd) else None
        ov = overrides.get(str(el["id"]))
        if ov:
            lim, fwd, bwd, src = ov["limit"], None, None, ov.get("source", "checked by Claude")
        if lim is None and fwd is None and bwd is None:
            # London default for a lit road with no other order: 30 mph. Flagged as assumed.
            lim, src = (70 if hw.startswith("motorway") else 30), "assumed (not tagged)"
        oneway = tg.get("oneway") in ("yes", "1", "true") or tg.get("junction") == "roundabout" or hw.startswith("motorway")
        if tg.get("oneway") == "-1":
            oneway = "rev"
        ways.append({
            "id": el["id"], "name": tg.get("name") or tg.get("ref") or hw.replace("_", " "),
            "ref": tg.get("ref", ""), "highway": hw, "limit": lim, "fwd": fwd, "bwd": bwd,
            "source": src, "oneway": oneway, "nodes": el.get("nodes", []),
            "geom": [(g["lat"], g["lon"]) for g in el["geometry"]],
        })
    return ways

# ---------------------------------------------------------------- map matching (simple Viterbi)
SIGMA = 10.0
def map_match(pts, ways):
    lat0, lon0 = pts[0][1], pts[0][2]
    XY = local_xy(lat0, lon0)
    segs = []  # (way_idx, seg_idx, ax, ay, bx, by)
    for wi, w in enumerate(ways):
        g = [XY(a, b) for a, b in w["geom"]]
        w["_xy"] = g
        for si in range(len(g) - 1):
            segs.append((wi, si, g[si][0], g[si][1], g[si + 1][0], g[si + 1][1]))
    # coarse grid index
    cell = 60.0
    grid = {}
    for k, (wi, si, ax, ay, bx, by) in enumerate(segs):
        for cx in range(int(math.floor(min(ax, bx) / cell)), int(math.floor(max(ax, bx) / cell)) + 1):
            for cy in range(int(math.floor(min(ay, by) / cell)), int(math.floor(max(ay, by) / cell)) + 1):
                grid.setdefault((cx, cy), []).append(k)
    nodesets = [set(w["nodes"]) for w in ways]
    P = [XY(p[1], p[2]) for p in pts]
    n = len(P)
    heads = []
    for i in range(n):
        a, b = P[max(0, i - 1)], P[min(n - 1, i + 1)]
        mv = math.hypot(b[0] - a[0], b[1] - a[1])
        heads.append(bearing(b[0] - a[0], b[1] - a[1]) if mv > 8 else None)
    cands = []
    for i, (x, y) in enumerate(P):
        best = {}
        cx, cy = int(math.floor(x / cell)), int(math.floor(y / cell))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for k in grid.get((gx, gy), []):
                    wi, si, ax, ay, bx, by = segs[k]
                    dx, dy = bx - ax, by - ay
                    L2 = dx * dx + dy * dy or 1e-9
                    t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / L2))
                    px, py = ax + t * dx, ay + t * dy
                    d = math.hypot(x - px, y - py)
                    if d > 40:
                        continue
                    cost = d * d / (2 * SIGMA * SIGMA)
                    h = heads[i]
                    rev = False
                    if h is not None:
                        sb = bearing(dx, dy)
                        diff = angdiff(h, sb)
                        rev = diff > 90
                        cost += 0 if min(diff, 180 - diff) < 40 else 2.5
                        w = ways[wi]
                        if (w["oneway"] is True and diff > 110) or (w["oneway"] == "rev" and diff < 70):
                            cost += 6
                    if wi not in best or cost < best[wi][0]:
                        best[wi] = (cost, rev, px, py)
        cands.append(sorted(((c, wi, rev) for wi, (c, rev, _, _) in best.items()))[:6])
    # Viterbi over runs of points that have candidates
    INF = float("inf")
    costs, bps = [], []
    prev = {}
    for i in range(n):
        cur, bp = {}, {}
        for c, wi, _ in cands[i]:
            if not prev:
                cur[wi], bp[wi] = c, None
                continue
            bestc, bestp = INF, None
            for pw, pc in prev.items():
                tc = 0 if pw == wi else (0.8 if nodesets[pw] & nodesets[wi] else 4.0)
                if pc + tc < bestc:
                    bestc, bestp = pc + tc, pw
            cur[wi], bp[wi] = bestc + c, bestp
        costs.append(cur); bps.append(bp); prev = cur
    match = [None] * n
    i = n - 1
    while i >= 0:
        if not costs[i]:
            i -= 1; continue
        wi = min(costs[i], key=costs[i].get)
        j = i
        while True:
            match[j] = wi
            p = bps[j].get(wi)
            if p is None:
                break
            wi = p; j -= 1
        i = j - 1
    rev_at = []
    for i in range(n):
        r = False
        if match[i] is not None:
            for c, wi, rv in cands[i]:
                if wi == match[i]:
                    r = rv
        rev_at.append(r)
    return match, rev_at

def limit_for(way, reverse):
    if way is None:
        return None
    if reverse and way["bwd"]:
        return way["bwd"]
    if not reverse and way["fwd"]:
        return way["fwd"]
    return way["limit"] or way["fwd"] or way["bwd"]

# ---------------------------------------------------------------- basemap
def merc_px(lat, lon, z):
    s = 256 * 2 ** z
    x = (lon + 180) / 360 * s
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * s
    return x, y

def basemap(pts, out_path, cache_dir, max_px=2400):
    from PIL import Image
    la = [p[1] for p in pts]; lo = [p[2] for p in pts]
    pad_lat = (max(la) - min(la)) * 0.08 + 0.0025
    pad_lon = (max(lo) - min(lo)) * 0.08 + 0.004
    n, s, e, w = max(la) + pad_lat, min(la) - pad_lat, max(lo) + pad_lon, min(lo) - pad_lon
    z = 16
    while z > 12:
        x0, y0 = merc_px(n, w, z); x1, y1 = merc_px(s, e, z)
        if max(x1 - x0, y1 - y0) <= max_px:
            break
        z -= 1
    x0, y0 = merc_px(n, w, z); x1, y1 = merc_px(s, e, z)
    x0, y0, x1, y1 = int(x0), int(y0), int(math.ceil(x1)), int(math.ceil(y1))
    img = Image.new("RGB", (x1 - x0, y1 - y0), (230, 230, 230))
    for tx in range(x0 // 256, (x1 - 1) // 256 + 1):
        for ty in range(y0 // 256, (y1 - 1) // 256 + 1):
            cp = os.path.join(cache_dir, f"tile-{z}-{tx}-{ty}.png")
            if not os.path.exists(cp):
                req = urllib.request.Request(TILE.format(z=z, x=tx, y=ty), headers={"User-Agent": UA})
                for attempt in range(3):
                    try:
                        open(cp, "wb").write(urllib.request.urlopen(req, timeout=30).read()); break
                    except Exception:
                        time.sleep(2 * (attempt + 1))
                time.sleep(0.15)
            if os.path.exists(cp):
                img.paste(Image.open(cp).convert("RGB"), (tx * 256 - x0, ty * 256 - y0))
    img.save(out_path, "JPEG", quality=82, optimize=True)
    return {"z": z, "x0": x0, "y0": y0, "w": x1 - x0, "h": y1 - y0}

# ---------------------------------------------------------------- per trip
def process_trip(pts, drives, favs, out_dir, cache_dir, overrides, skip_tiles=False):
    tid = pts[0][0].strftime("%Y%m%d-%H%M")
    v, cum = speeds(pts)
    osm = overpass_corridor(pts, cache_dir)
    ways = build_ways(osm, overrides)
    match, rev = map_match(pts, ways)
    P = []
    for i, p in enumerate(pts):
        w = ways[match[i]] if match[i] is not None else None
        L = limit_for(w, rev[i])
        st = None
        if L:
            st = "bad" if v[i] >= thr(L) else ("warn" if v[i] > L + 0.5 else "ok")
        P.append({"t": p[0].strftime("%Y-%m-%dT%H:%M:%S"), "lat": round(p[1], 6), "lon": round(p[2], 6),
                  "mph": round(v[i], 1), "d": round(cum[i]), "w": match[i], "lim": L, "st": st})
    used = sorted({m for m in match if m is not None})
    remap = {old: new for new, old in enumerate(used)}
    roads = []
    for old in used:
        w = ways[old]
        roads.append({"name": w["name"], "ref": w["ref"], "limit": w["limit"], "fwd": w["fwd"], "bwd": w["bwd"],
                      "source": w["source"], "osm": w["id"],
                      "geom": [[round(a, 6), round(b, 6)] for a, b in w["geom"]]})
    for q in P:
        q["w"] = remap.get(q["w"]) if q["w"] is not None else None
    # over-limit stretches (contiguous non-ok within 10 s)
    stretches, cur = [], None
    for i, q in enumerate(P):
        if q["st"] in ("warn", "bad"):
            if cur and (pts[i][0] - pts[cur["b"]][0]).total_seconds() <= 10:
                cur["b"] = i
            else:
                if cur: stretches.append(cur)
                cur = {"a": i, "b": i}
    if cur: stretches.append(cur)
    out_st = []
    for s in stretches:
        seg = P[s["a"]:s["b"] + 1]
        pk = max(range(s["a"], s["b"] + 1), key=lambda i: P[i]["mph"])
        L = P[pk]["lim"]
        road = roads[P[pk]["w"]]["name"] if P[pk]["w"] is not None else "unknown road"
        out_st.append({"a": s["a"], "b": s["b"], "peak": P[pk]["mph"], "limit": L, "threshold": thr(L),
                       "road": road, "bad": P[pk]["mph"] >= thr(L),
                       "secs": (pts[s["b"]][0] - pts[s["a"]][0]).total_seconds(),
                       "metres": round(cum[s["b"]] - cum[s["a"]])})
    # labels from the drive summary (closest start within 20 min)
    frm = to = None
    best = None
    for t, src, dst in drives:
        dt = abs((t - pts[0][0]).total_seconds())
        if dt < 1200 and (best is None or dt < best):
            best, frm, to = dt, place_label(src, favs), place_label(dst, favs)
    matched_share = sum(1 for q in P if q["w"] is not None) / len(P)
    assumed = sum(1 for q in P if q["w"] is not None and roads[q["w"]]["source"].startswith("assumed")) / len(P)
    bm = None
    if not skip_tiles:
        os.makedirs(os.path.join(out_dir, "maps"), exist_ok=True)
        bm = basemap(pts, os.path.join(out_dir, "maps", f"{tid}.jpg"), cache_dir)
        bm["src"] = f"maps/{tid}.jpg"
    summary = {
        "id": tid, "start": P[0]["t"], "end": P[-1]["t"], "from": frm, "to": to,
        "miles": round(cum[-1] / 1609.344, 2), "minutes": round((pts[-1][0] - pts[0][0]).total_seconds() / 60),
        "top": round(max(v), 1), "warn": sum(1 for s in out_st if not s["bad"]), "bad": sum(1 for s in out_st if s["bad"]),
        "matched": round(matched_share, 3), "assumed": round(assumed, 3),
    }
    trip = {**summary, "points": P, "roads": roads, "stretches": out_st, "basemap": bm}
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    json.dump(trip, open(os.path.join(out_dir, "data", f"trip-{tid}.json"), "w"), separators=(",", ":"))
    return summary

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--password", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--existing-index")
    ap.add_argument("--only", nargs="*", help="dates (YYYY-MM-DD) or trip ids to process")
    ap.add_argument("--overrides")
    ap.add_argument("--cache", default=".limitlog-cache")
    ap.add_argument("--skip-tiles", action="store_true")
    ap.add_argument("--min-points", type=int, default=20)
    a = ap.parse_args()
    os.makedirs(a.cache, exist_ok=True)
    trips, drives, favs = parse_sections(read_activity(a.zip, a.password))
    overrides = json.load(open(a.overrides)) if a.overrides else {}
    index = {}
    if a.existing_index and os.path.exists(a.existing_index):
        for t in json.load(open(a.existing_index)).get("trips", []):
            index[t["id"]] = t
    for pts in trips:
        if len(pts) < a.min_points:
            continue
        dist = sum(hav(pts[i - 1][1], pts[i - 1][2], pts[i][1], pts[i][2]) for i in range(1, len(pts)))
        if dist < 800:
            continue
        tid = pts[0][0].strftime("%Y%m%d-%H%M")
        if a.only and not any(tid == o or pts[0][0].strftime("%Y-%m-%d") == o for o in a.only):
            continue
        print("processing", tid, len(pts), "points", file=sys.stderr)
        index[tid] = process_trip(pts, drives, favs, a.out, a.cache, overrides, a.skip_tiles)
    os.makedirs(os.path.join(a.out, "data"), exist_ok=True)
    out = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
           "trips": sorted(index.values(), key=lambda t: t["start"], reverse=True)}
    json.dump(out, open(os.path.join(a.out, "data", "trips.json"), "w"), indent=1)
    print(json.dumps([{k: t[k] for k in ("id", "from", "to", "miles", "top", "warn", "bad", "matched", "assumed")} for t in out["trips"]], indent=1))

if __name__ == "__main__":
    main()
