#!/usr/bin/env python3
"""Build cameras/cameras.json: UK speed camera locations for Check My Speed.

Sources:
  * OpenStreetMap (ODbL): nodes tagged highway=speed_camera, plus the devices of
    enforcement relations (maxspeed / average_speed), fetched from the Overpass API.
  * cameras/tfl.json: camera sites taken from TfL's published safety camera list
    (Open Government Licence). These win over a nearby OpenStreetMap camera.

Uses only the Python standard library, so it runs as-is on GitHub Actions.

  python3 tools/build_cameras.py                 # fetch from Overpass and write the file
  python3 tools/build_cameras.py --osm dump.json # use a saved Overpass response instead

If every Overpass server fails, the script exits with an error and leaves the
existing cameras/cameras.json untouched.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "cameras", "cameras.json")
TFL = os.path.join(ROOT, "cameras", "tfl.json")

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

QUERY = """[out:json][timeout:300];
area["ISO3166-1"="GB"][admin_level=2]->.uk;
(
  node["highway"="speed_camera"](area.uk);
  rel["type"="enforcement"]["enforcement"~"^(maxspeed|average_speed)$"](area.uk);
)->.a;
(.a; node(r.a:"device"););
out body;
"""


def hav(lat1, lon1, lat2, lon2):
    r = math.pi / 180
    h = (math.sin((lat2 - lat1) * r / 2) ** 2
         + math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin((lon2 - lon1) * r / 2) ** 2)
    return 2 * 6371000 * math.asin(min(1, math.sqrt(h)))


def parse_maxspeed(v):
    """Same rules as the site: '30 mph' -> 30, bare numbers are km/h, national limits."""
    if not v:
        return 0
    v = str(v).strip().lower()
    if v in ("gb:nsl_single", "uk:nsl_single", "national"):
        return 60
    if v in ("gb:nsl_dual", "uk:nsl_dual", "gb:motorway", "uk:motorway"):
        return 70
    m = re.fullmatch(r"(\d+)\s*mph", v)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"\d+", v)
    if m:
        return int(round(int(v) / 1.609344 / 5) * 5)
    return 0


def fetch_osm(rounds=4):
    """Try each server in turn; if all fail, wait (1, 2, then 4 minutes) and go round again."""
    errors = []
    for attempt in range(rounds):
        if attempt:
            wait = 60 * 2 ** (attempt - 1)
            print(f"All Overpass servers failed, retrying in {wait} s", flush=True)
            time.sleep(wait)
        data = fetch_round(errors)
        if data is not None:
            return data
    raise SystemExit("Every Overpass server failed:\n  " + "\n  ".join(errors))


def fetch_round(errors):
    for url in OVERPASS:
        try:
            body = urllib.parse.urlencode({"data": QUERY}).encode()
            req = urllib.request.Request(url, data=body, headers={
                "User-Agent": "CheckMySpeed camera build (github.com/taylorhxu/checkmyspeed)"})
            with urllib.request.urlopen(req, timeout=400) as r:
                raw = r.read()
            try:
                data = json.loads(raw)
            except ValueError:
                text = re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace"))
                errors.append(f"{url}: not JSON: {' '.join(text.split())[:300]}")
                continue
            if not data.get("elements") and data.get("remark"):
                errors.append(f"{url}: {data['remark'][:200]}")
                continue
            return data
        except urllib.error.HTTPError as e:
            text = re.sub(r"<[^>]+>", " ", e.read().decode("utf-8", "replace"))
            errors.append(f"{url}: HTTP {e.code}: {' '.join(text.split())[:300]}")
        except Exception as e:  # try the next mirror
            errors.append(f"{url}: {e}")
    return None


def osm_cameras(data):
    nodes = {}
    rels = []
    for el in data.get("elements", []):
        if el.get("type") == "node" and "lat" in el:
            nodes[el["id"]] = el
        elif el.get("type") == "relation":
            rels.append(el)

    cams = {}
    for n in nodes.values():
        tg = n.get("tags", {})
        if tg.get("highway") == "speed_camera":
            cams[n["id"]] = {"lat": n["lat"], "lon": n["lon"], "type": "fixed",
                             "limit": parse_maxspeed(tg.get("maxspeed")),
                             "name": tg.get("name") or tg.get("ref") or ""}
    for r in rels:
        tg = r.get("tags", {})
        kind = "average" if tg.get("enforcement") == "average_speed" else "fixed"
        lim = parse_maxspeed(tg.get("maxspeed"))
        for m in r.get("members", []):
            if m.get("type") != "node" or m.get("role") != "device" or m.get("ref") not in nodes:
                continue
            n = nodes[m["ref"]]
            c = cams.setdefault(n["id"], {"lat": n["lat"], "lon": n["lon"], "type": kind, "limit": 0,
                                          "name": n.get("tags", {}).get("name") or tg.get("name") or ""})
            if kind == "average":
                c["type"] = "average"
            if not c["limit"]:
                c["limit"] = lim
    return list(cams.values())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--osm", help="read a saved Overpass JSON response instead of fetching")
    args = ap.parse_args()

    if args.osm:
        with open(args.osm) as f:
            data = json.load(f)
    else:
        data = fetch_osm()
    osm = osm_cameras(data)
    if not args.osm and len(osm) < 500:
        raise SystemExit(f"Only {len(osm)} cameras came back from OpenStreetMap, which looks wrong. Not writing.")

    with open(TFL) as f:
        tfl = json.load(f)["cameras"]

    # A TfL site within 60 m of OpenStreetMap cameras names them (OpenStreetMap positions are
    # usually more exact). A TfL site with no OpenStreetMap camera nearby is kept as it is.
    out = []
    named = {}  # OpenStreetMap camera index -> (distance, TfL label); the nearest TfL site wins
    for c in tfl:
        label = c["name"] + (f" ({c['dir']})" if c.get("dir") else "")
        found = False
        for i, o in enumerate(osm):
            d = hav(c["lat"], c["lon"], o["lat"], o["lon"])
            if d < 60:
                found = True
                if i not in named or d < named[i][0]:
                    named[i] = (d, label)
        if not found:
            out.append([round(c["lat"], 6), round(c["lon"], 6), "a" if c["type"] == "average" else "f", 0, label, "tfl"])
    named = {i: v[1] for i, v in named.items()}
    for i, o in enumerate(osm):
        out.append([round(o["lat"], 6), round(o["lon"], 6), "a" if o["type"] == "average" else "f",
                    o["limit"], named.get(i) or o["name"], "both" if i in named else "osm"])
    out.sort(key=lambda c: (c[0], c[1]))

    doc = {
        "updated": dt.date.today().isoformat(),
        "format": "[lat, lon, type (f = fixed, a = average speed), limit in mph (0 = unknown), label, source (osm, tfl, or both)]",
        "sources": {
            "osm": "OpenStreetMap contributors, ODbL",
            "tfl": "TfL safety camera locations, December 2019 (FOI-2594-1920), Open Government Licence",
        },
        "cameras": out,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(doc, f, separators=(",", ":"), ensure_ascii=False)
        f.write("\n")
    print(f"{len(out)} cameras ({sum(1 for c in out if c[5] != 'tfl')} from OpenStreetMap, "
          f"{sum(1 for c in out if c[5] == 'both')} of them named from TfL's list, "
          f"{sum(1 for c in out if c[5] == 'tfl')} from TfL only) written to {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main()
