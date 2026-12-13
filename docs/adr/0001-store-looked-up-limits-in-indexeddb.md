# 1. Store looked-up speed limits in IndexedDB

- **Status:** Accepted
- **Date:** 2026-12-13
- **Change:** [#2](https://github.com/taylorhxu/CheckMySpeed/pull/2), wording in [#3](https://github.com/taylorhxu/CheckMySpeed/pull/3)

## Context

**Look up limits online** asks OpenStreetMap's Overpass API for the speed limits along one drive. The results were held only in memory (the `OSM_ROADS` array), so they disappeared when the tab closed. Anyone checking the same regular routes had to press the button again on every visit, which is slow, depends on Overpass not being busy, and sends the route outline again each time.

The site is a static page on GitHub Pages with no backend. Its promise is that drives never leave the browser and are never kept.

We wanted looked-up limits to survive between visits without breaking that promise.

## Options considered

| Option | Survives closing the tab? | Size limit | Verdict |
|---|---|---|---|
| In memory (JS array or Map) | No | RAM | What we had. Doesn't solve the problem. |
| `sessionStorage` | No (one tab only) | ~5 MB | Same problem. |
| `localStorage` | Yes | ~5 MB per site, strings only | Road outlines are bulky JSON and could hit the cap after a few dozen lookups. Synchronous, so big reads block the page. |
| **IndexedDB** | **Yes** | Usually hundreds of MB or more | **Chosen.** Stores structured objects natively, is asynchronous, and lets each road be updated on its own by key. |
| Cache API / OPFS | Yes | Large | Built for HTTP responses and files. Awkward for records looked up by ID. |
| Server database (e.g. Firestore) | Yes, across devices | Large | Needs a backend and accounts, and data would leave the device. Breaks the privacy promise. |

## Decision

Use IndexedDB, with the existing in-memory array as the working copy.

- **Database:** `checkmyspeed`, version 1.
- **Object store:** `osmRoads`, `keyPath: "osm"` (the OpenStreetMap way id).
- **Record:** `{osm, name, ref, limit, fwd, bwd, kind: "osm", source, saved, geom}`. `saved` is the lookup time in ms, and `geom` is `[[lat, lon], …]`.
- **Write:** after each successful lookup, every road returned is written with `put()`. A road that is already saved is replaced, so looking a drive up again refreshes its limits.
- **Read:** on page load, `getAll()` runs alongside fetching `limits/roads.json` and `cameras/cameras.json`. The saved roads go into `OSM_ROADS` before the spatial index is built and drives are checked. Matching stays in memory, and IndexedDB only provides persistence.
- **Clear:** **Forget saved limits** (tap twice) empties the store. **Clear my drives** leaves it alone, because saved roads aren't drives.
- **Failure:** every IndexedDB call fails quietly (for example in some private browsing modes or when storage is blocked). The lookup still works for the open tab, and the page says the limits couldn't be saved.

Only roads are stored: outline, name and limit. Drives, times, speeds and the Waze zip are never stored, and nothing new is sent over the network.

## Consequences

- Regular routes fill in without pressing the button again, and with no Overpass request.
- The page and README now say drives are never saved, rather than "nothing is saved".
- The data is per device and per browser. Limits saved on a phone don't appear on a laptop.
- Saved roads never expire. A limit that changes on the road (common in London, where many roads have gone from 30 to 20 mph) stays wrong until that drive is looked up again or the saved limits are forgotten.
- Saved road outlines near your regular routes stay in the browser's site storage, so anyone with access to that browser profile could see roughly which roads you drive. Forget saved limits removes them.

## Possible follow-ups

- Expire or re-check roads whose `saved` time is older than, say, 6 months.
- If the record shape changes, bump the database version and migrate in `onupgradeneeded`.
