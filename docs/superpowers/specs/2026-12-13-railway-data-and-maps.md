# RailLens: real railway data and maps (plan)

Status: proposal for the team, not built yet. Researched 13 Dec 2026.

## Why

- Today the stations, fares and traffic are simulated from a hand-written list. Real network
  geometry and timetables make the dashboard read as Mumbai, not as a toy.
- A map answers a question the current charts can't: **where** are commuters paying without
  getting a ticket? Failures that cluster at Dadar or Thane are a stronger story for judges.
- Pulling in an outside railway API gives us a fifth observability story: watching a third-party
  dependency, and degrading gracefully when it fails.

## What data actually exists

| Need | Source | Official? | Licence / limits | Verdict |
|---|---|---|---|---|
| Station coordinates + order | Wikidata (Mumbai Suburban Railway, Q3273422: line P81, adjacent station P197) | community | CC0 | **used for M1**: 37 Western, 52 Central, 34 Harbour stations, all linked |
| Station coordinates | OpenStreetMap via Overpass API | community | ODbL, needs "© OpenStreetMap contributors" attribution | public overpass-api.de refused our queries (IP ban), so not used |
| Station coordinates | Datameet `railways` repo (GeoJSON) | community | CC0 | fallback, data is 2015–2019 vintage |
| Line + station geometry | BMC "Mumbai Suburban Network 2025" KML on OpenCity | municipal | licence not stated: confirm before vendoring | good candidate |
| Timetable | community Indian Railways GTFS (Neo2308) | community | Mumbai local coverage **unconfirmed** | check first |
| Timetable | `m-indicated` JSON on GitHub | community | freshness unknown | fallback |
| Live train positions | Yatri app (WR/CR live tracking) | official app | **no public developer API** | not usable |
| Live train positions | Railradar REST API | third-party, crowdsourced | free tier 300 req/day, 10/min burst | stretch only |

**Bottom line:** the static data is solid and the live data isn't. There is no official public API
for live Mumbai Local positions. So we use the real map and real timetables, and simulate the live
trains from the timetable. A live third-party feed is an optional overlay at most.

## Approaches

1. **Open static data plus timetable-driven simulation** (recommended for the final). Works offline
   at the venue, carries no API terms risk, and gives the same result on every demo run.
2. **Third-party live API as the main source.** The data is real, but 300 requests a day is about
   one call every 5 minutes. It's crowdsourced, depends on venue Wi-Fi, and Mumbai coverage is
   unconfirmed. Too fragile to put at the centre of a live demo.
3. **Hybrid:** approach 1 as the base, with approach 2 as a "live overlay" behind a flag that is
   itself monitored as an external dependency. Recommended as a stretch, after approach 1 works.

## Design for approach 1

### 1. Station data
- `scripts/build_stations.py` runs once, pulls Western, Central and Harbour stations (about 100)
  from Overpass, and writes `app/raillens/data/stations.geojson`, which gets committed with an
  attribution line.
- `logic.STATIONS` loads from that file. Fares use real distance along the line instead of
  station index.

### 2. Metrics with a station label
- `raillens_bookings_total{status, src_station}`. About 100 stations is safe label cardinality.
- `raillens_station_info{station, line, lat, lon} 1`, exported once by `control` (the standard
  "info metric" pattern), so coordinates never repeat on every series.
- The payment ledger stores the source station, so the reconciler can count paid-no-ticket
  bookings per station.

### 3. Grafana map: "where commuters are failing"
- Geomap panel with a marker per station, sized by bookings per minute and coloured by failure %.
  A PromQL `group_left(lat, lon, line)` join against `raillens_station_info` gives each row its
  coordinates.
- Line shapes come from a static GeoJSON layer served from Grafana's own filesystem. This layer
  type is generally available, unlike the Route layer, which is still in preview.
- **Basemap:** Grafana's default basemap (CARTO tiles) needs the internet, which is a risk on venue
  Wi-Fi. Default to lines on a plain background, which also matches the chaos page style. Use CARTO
  only when online, set through `geomap_default_baselayer`.

```
 ┌ where commuters are failing ─────────────────────────┐
 │   Virar ·                                             │
 │        ·  Borivali ·            ● Thane (12% fail)    │
 │            Andheri ●              ·                   │
 │               Bandra ·        ·  Kurla ●              │
 │                   Dadar ⬤ (31% fail)                  │
 │                Churchgate ·   CSMT ●                  │
 └───────────────────────────────────────────────────────┘
```

### 4. Timetable-driven trains (M2)
- `control` runs a timetable clock. Each rake (a fixed set of about 150 IDs) moves between
  stations on the published schedule. Where no timetable is available, it falls back to standard
  peak gaps between trains.
- Positions are exported as `raillens_train_lat{rake}` and `raillens_train_lon{rake}`. Fixed
  rake IDs keep the number of series stable, and Grafana joins the two series by rake.
- The traffic generator follows the real time of day: the 8–10 AM rush builds up on its own, and
  the chaos page's peak button can still force it.

## Design for approach 3: live overlay as a monitored dependency (stretch)
- A small `railapi` adapter makes instrumented httpx calls to the provider. It caches responses
  (at least 60 s), keeps a request budget under the daily quota, and uses a circuit breaker.
- Metrics: `raillens_external_requests_total{provider, outcome}`, a latency histogram, and
  `raillens_external_data_age_seconds`.
- Alert "live data stale > 10 min". The map then falls back to the timetable simulation, and a
  marker on the charts shows when it switched.
- New chaos scenario 5, **"railway API down"**: forces adapter errors so the judges can watch the
  fallback happen.
- The API key comes from an environment variable in a `.env` file that git ignores. It never goes
  in the repo.

## Milestones

| | Scope | Estimate | Demo moment |
|---|---|---|---|
| M1 | stations, station labels, Geomap panel, offline lines | ~1 day | inject ticket failures, watch Dadar turn red |
| M2 | timetable trains + time-of-day traffic | 1–1.5 days | trains moving; rush builds at 8 AM |
| M3 | live overlay + "railway API down" scenario | ~1 day + API signup | pull the plug, watch graceful fallback |

M1 must happen before the final. Do M2 if M1 is verified with `make verify`. Do M3 only if both are done.

**M1 as built (2026-12-13), and where it differs from the design above:**
- Stations come from Wikidata, not Overpass, into `app/raillens/data/stations.json` (ordered by
  km from Churchgate or CSMT). Track shapes go to `grafana/geo/raillens-lines.geojson`, straight
  segments between adjacent stations. Distances are straight-line, so fares are approximate slabs.
- Shared names (Dadar, Kurla, CSMT, Bandra) are separate stations per line, so the metric labels
  are `raillens_bookings_total{status, line, src_station}` and the map joins on `(line, src_station)`.
- No station field in the payment ledger. Instead, a new flag `ticket_failure_line` limits ticket
  failures to one line, so the map shows a whole line going red. The chaos page has a line picker.
- The basemap is OpenStreetMap's standard tiles. Grafana's default (CARTO) now shows "API KEY
  REQUIRED" over every tile. Offline the basemap is blank and the tracks and stations still draw.
- Checked in the running stack on 2026-12-13: both maps render, and a Western-only outage turns
  only Western stations red.

**M2 as built (2026-12-13), and where it differs:**
- No published timetable is used. `app/raillens/timetable.py` runs 10 services (for example
  Churchgate–Virar every 6 min, CSMT–Kasara every 30 min). Each one shuttles a fixed set of rakes
  out and back along its route at 32 km/h average, with a 4 min turnaround: 169 rakes in all.
  Routes follow the station neighbours now stored in `stations.json`.
- Frequency is the same all day. Only commuter demand follows the clock: ×2 from 8:30 to 10:30 AM
  IST, ×1.6 from 6 to 8:30 PM, ramping in and out, and never below ×1, so demos at other hours
  behave as before.
- Positions are `raillens_train_lat` and `raillens_train_lon` with labels `{rake, line, service}`,
  exported by `control`. They show on their own map panel, **Trains running now**, coloured by line.
- Checked in the running stack: 169 trains render and move, and `verify.py` passes.

**M3 as built (2026-12-13), and where it differs:**
- No API key yet, so the provider is `railapi-mock` (`app/raillens/livefeed.py`), a stand-in that
  reports about 70% of trains with delays of 0–5 min, and fails with 503 when the chaos flag
  `live_feed_down` is on. It is not instrumented, like a real third party.
- The adapter (`app/raillens/railapi.py`, polled by `control`) keeps calls inside a daily budget
  (one call per 15 s for the stand-in, ~5 min for a 300/day quota), opens a circuit breaker after
  3 failures for 60 s, and never calls data stale within two normal polls.
- Live data does not replace positions. It shifts each reported train back along the timetable by
  its delay, so trains keep moving smoothly and the series stay fixed. `raillens_train_live{rake}`
  says which trains use a live delay (violet on the map).
- Staleness is 60 s for the demo, not 10 minutes, so the fallback is visible on stage.
  `LiveTrainDataStale` uses the same number, and a Loki annotation marks each switch.
- Still to do with a real provider: sign up, put the key in a git-ignored `.env`, map its train
  numbers to our rakes, and check it covers Mumbai locals at all.

## Risks
- **Licences:** OSM data must show attribution on the map. Check the BMC KML licence before committing it.
- **Stale community data:** check stations against a current list, because the 2015–2019 sets will miss newer stations.
- **Preview Grafana features:** avoid the Route layer. Static GeoJSON and markers are enough.
- **Venue network:** M1 and M2 must make no runtime internet calls.
- **Third-party API:** check its terms and quota. It's crowdsourced, so never call it official data.

## Questions for the team
1. All three lines, or Western only for the final? Western-only halves the M1 data work.
2. Map in Grafana only, or also a small line map on the chaos page?
3. Who signs up for an API key if we attempt M3?

## Sources
- No official live API; Yatri app does live tracking: [NITI Frontier Tech on Yatri](https://frontiertech.niti.gov.in/story/how-yatri-is-transforming-mumbais-public-transport-through-data-and-ai/), [ThePrint on WR live tracking](https://theprint.in/india/western-railway-launches-app-for-live-tracking-of-trains-on-mumbai-suburban-network-4/1500856)
- Railradar API and free-tier limits: [railradar.in/docs](https://railradar.in/docs)
- Community Indian Railways GTFS: [Mobility Database entry](https://mobilitydatabase.org/feeds/gtfs/mdb-2867)
- Community local timetable JSON: [js0753/m-indicated](https://github.com/js0753/m-indicated)
- BMC suburban network KML: [OpenCity: Mumbai suburban network 2025](https://data.opencity.in/dataset/mumbai-suburban-network-2025)
- Station GeoJSON (CC0): [datameet/railways](https://github.com/datameet/railways)
- OSM station data: [OSM wiki: Railway stations in India](https://wiki.openstreetmap.org/wiki/Railways_Stations_in_India)
- Grafana Geomap layers and basemap config: [Grafana Geomap docs](https://grafana.com/docs/grafana/latest/panels-visualizations/visualizations/geomap/)
