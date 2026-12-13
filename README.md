# Check My Speed

**Worried about getting a speed ticket? Check your speed with Waze logs.**

Check My Speed compares your Waze drives with UK speed limits and the Metropolitan Police enforcement threshold (limit + 10% + 2 mph).

Drop in the data export Waze emails you, type its password, and Check My Speed shows every drive on a calendar. For each drive you get a route map with speed-limit signs, a speed-against-limit chart, and a list of any stretches where you went over the limit or reached the threshold.

**Everything runs in your browser, and your drives are never saved.** The zip and its password are used only to read your drives in that tab. Nothing is uploaded, and closing the tab removes your drives, so you drop the zip in again on each visit. The only thing kept between visits is the speed limits you choose to look up online (see Privacy).

## Use it

1. Request your data from Waze (Waze account → privacy settings → download your data). Waze emails a link to a zip file and sends the password separately.
2. Open the site, drop the zip in, type the password, and choose **Check my drives**.
3. Pick a day on the calendar to see that day's drives.

On a drive, you can:

- **Set a limit** on any stretch where it isn't known: tap the chart where the stretch starts and ends, then pick the limit. That limit then applies to the same spot on every drive you have open, until you close the tab.
- **Look up limits online** for any drive with roads whose limit isn't known. This is opt-in and runs one drive at a time. It sends that drive's route outline (positions only, with no times or speeds) to OpenStreetMap's [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) and uses the `maxspeed` tags it returns. The results last until you close the tab, and apply to every open drive on the same roads.
- **See speed cameras** on the map, shown as yellow squares (bigger ones are on your route). Tap one for its details. Each drive lists the cameras you passed and your speed at each, and the chart marks when you passed them.
- **Hide trips that weren't you driving**, such as bus rides or taxis Waze also recorded, with **Not me driving**.

## Thresholds

| Limit | Enforcement starts at |
|---|---|
| 20 mph | 24 mph |
| 30 mph | 35 mph |
| 40 mph | 46 mph |
| 50 mph | 57 mph |
| 60 mph | 68 mph |
| 70 mph | 79 mph |

These follow National Police Chiefs' Council guidance, which the Met applies to fixed, mobile and average speed cameras. The threshold is guidance, not law.

## Accuracy

- Waze stores a position every 5–10 seconds and no speed. Speeds are worked out from those points over at least 8 seconds, so brief peaks can read 3–6 mph lower than your car's own figure.
- Waze timestamps are UTC. Check My Speed shows them in UK time.
- Speed limits come from `limits/roads.json`. Each road is marked **Checked** (taken from the legal speed limit order), **OpenStreetMap**, or **Assumed** (a local rule, or no order found). Roads not in the file show as "Limit not known" until you look them up online or set them yourself. When sources overlap, a limit you set wins, then a legal order, then OpenStreetMap, then an assumed limit.
- Speed cameras come from `cameras/cameras.json`: fixed and average speed cameras from OpenStreetMap, plus sites from TfL's published camera list. A camera counts as passed when your route goes within about 35 m of it, whichever way it faces. The list isn't complete, and mobile cameras and police vans aren't included.
- This is a rough check for peace of mind, not evidence. The signs on the road are what count.

## Deploy your own copy

The site is static, with no build step.

1. Fork or upload this repository to GitHub.
2. In the repository go to **Settings → Pages**, and under **Build and deployment** choose **GitHub Actions**.
3. Push to `main`. The workflow in `.github/workflows/pages.yml` publishes the site at `https://<your-user>.github.io/<repo>/`.

To run it locally, serve the folder with any static server, for example:

```sh
python3 -m http.server 8000
```

Then open http://localhost:8000. Opening `index.html` directly from disk won't load the road limits, because browsers block `fetch` on `file://`.

## Adding speed limits

`limits/roads.json` looks like this:

```json
{
  "updated": "2026-10-15",
  "roads": [
    {
      "name": "Hendon Way",
      "ref": "A41",
      "limit": 40,
      "kind": "checked",
      "source": "SI 1990/2520 Hendon Way 40 mph order",
      "geom": [[51.5612, -0.2032], [51.5649, -0.2055]]
    }
  ]
}
```

- `geom` is a list of `[lat, lon]` points along the road.
- Points within about 28 m of a road, travelling in a matching direction, take that road's limit.
- Please cite a source for every limit you add.

`tools/limitlog.py` is the Python pipeline used to build road data. It parses a Waze export, computes speeds and, where `overpass-api.de` is reachable, matches drives to OpenStreetMap speed limits. Run `python3 tools/limitlog.py --help` for the options. It needs `pip install pyzipper pillow`.

## Speed camera data

`cameras/cameras.json` is rebuilt every Monday by `.github/workflows/cameras.yml`, which runs `tools/build_cameras.py` on GitHub Actions. The script fetches UK cameras from OpenStreetMap's Overpass API (`highway=speed_camera` nodes and the devices of `enforcement` relations), merges in `cameras/tfl.json`, commits the file if it changed, and redeploys the site. You can also run it from the repository's **Actions** tab with **Run workflow**.

To add a camera from an official list, add it to `cameras/tfl.json` with its source. Each camera in the built file is `[lat, lon, type, limit, label, source]`, where `type` is `f` (fixed) or `a` (average speed), `limit` is 0 when unknown, and `source` is `osm`, `tfl` or `both`. A TfL site within 60 m of OpenStreetMap cameras gives them its name and keeps their positions.

## Privacy

- Never commit your Waze export. The `.gitignore` excludes `*.zip` and `*.csv` to help with that.
- By default the site makes no network requests with your data. It loads only the zip.js library (jsDelivr), Google Fonts, `limits/roads.json` and `cameras/cameras.json`.
- The one exception is **Look up limits online**, and only when you press it. It sends that drive's route outline to `overpass-api.de` (or the `overpass.kumi.systems` mirror if the first is busy). No times, speeds or Waze account details are sent.
- Roads found by **Look up limits online** (their outline, name and limit) are saved in your browser's IndexedDB on that device, so drives on the same roads fill in by themselves next time without sending anything. Your drives are never saved. A road looked up again gets its limit refreshed, and **Forget saved limits** removes them all. After the first save the site asks the browser to keep this storage (`navigator.storage.persist()`), so Safari's 7-day clean-up and low-space eviction don't remove it. The browser decides whether to agree.

## Architecture decisions

Design decisions and the reasons behind them are recorded in [`docs/adr`](docs/adr/README.md).

## Credits

- [zip.js](https://github.com/gildas-lormeau/zip.js) (BSD-3-Clause) is used to open password-protected Waze exports.
- Some speed limits are from [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, ODbL.
- Speed limit orders are from [legislation.gov.uk](https://www.legislation.gov.uk) and TfL, used under the Open Government Licence.
- Speed camera locations are from OpenStreetMap (ODbL) and TfL's safety camera locations list (FOI-2594-1920, Open Government Licence).

Not affiliated with Waze, TfL or the Metropolitan Police. Not legal advice.
