# RailLens

**Tracking every Mumbai Local ticket, end to end.**

*The 8:12 rush is chaos. Your dashboard shouldn't be.*
Break it on purpose, find it in one click, and match every rupee to a ticket.

Team **Paranoid Android**: Kunal Choubey, Aniruddh Dubey, Sneha Tiwari.
Shortlisted for the Observability Hackathon 2026 by Grafana & Friends Mumbai,
Track 3: *Mumbai Local Tracker: End-to-End Observability for Ticketing and Payments*.

A ticket booking crosses several services before a commuter gets a QR code.
When something breaks, the usual dashboards show CPU and memory, not
"money was debited and no ticket was issued". RailLens follows **one booking ID**
through every trace, log line and metric, and leads with business health:
booking success, payment drop-off and time-to-ticket.

## Run it

Needs Docker (Docker Desktop, OrbStack or Colima) and about 3 GB of free RAM.

```bash
make up        # or: docker compose build booking && docker compose up -d
```

| What | Where |
|---|---|
| Chaos control page | http://localhost:8088 |
| Grafana dashboard | http://localhost:3300 (opens on the RailLens dashboard, no login) |
| Booking API | `POST http://localhost:8008/book` |
| Prometheus / Tempo / Loki | :9090 / :3200 / :3100 |

Traffic starts on its own at about 4 bookings per second. Give it a minute to fill the charts.

```bash
make verify    # drives every scenario and checks Prometheus, Tempo, Loki and alerts (about 5 min)
make test      # unit tests
```

## How it works

```mermaid
flowchart LR
  U[commuter-app<br/>load generator] --> B[booking]
  B -->|mock UPI| P[payment]
  B --> T[ticket<br/>QR]
  T --> N[notification<br/>SMS]
  C[control<br/>chaos + reconciler] -. flags .-> B & P & T
  C -. reads ledgers .-> P & T
  B & P & T & N & C --> O[OpenTelemetry Collector]
  O --> Tempo[Tempo: traces]
  O --> Prom[Prometheus: metrics + exemplars]
  O --> Loki[Loki: logs]
  Tempo -->|service graph + span metrics| Prom
  Tempo & Prom & Loki --> G[Grafana]
```

- Booking creates an ID like `MUM-7F3A2C`. Every service puts it on its spans (`booking.id`) and in its log lines.
- Grafana is pre-wired: click an exemplar dot on the latency chart to open that trace, and click
  "Logs for this span" in the trace to see its logs. Paste a booking ID into the dashboard's
  **Booking ID** box to filter the logs to one journey.
- Chaos flag changes show as orange markers on every chart, so you can see cause and effect.

## Demo script (about 4 minutes)

Start with everything green on the dashboard, then use the chaos page.

1. **Paid, but no ticket.** Click *40% fail*. Within ~15 s the reconciler counts bookings that
   were paid with no ticket and the **Paid, no ticket** stat turns red. About 10 s later the
   `PaidButNoTicket` alert fires. Click a booking ID on the chaos page to open its logs, then jump to its trace:
   payment OK, ticket step failed. Now pick *western* under the fail buttons: only Western line
   stations turn orange and red on the **Where commuters are failing** map, and the table next to
   it names the worst stations. Click *Off*.
2. **Morning peak.** Click *5×*. In **p95 latency by service**, the payment gateway queue climbs
   first, because the UPI gateway has 4 slots. It levels off near 2 s: payment turns away a request
   it can no longer answer before booking's 2 s timeout, without charging it. About 1 in 4 payments
   fail, the `PaymentSuccessBelow95` alert fires, and time-to-ticket climbs towards the 5 s line.
   Click *1×*: payments are back to 100% within about a minute.
3. **Slow UPI and retries.** Click *60% slow*. Booking times out at 2 s and retries, and
   **Duplicate charges** starts counting: commuters charged twice for one ticket. Now turn the
   **idempotency key** fix *On*: retries are deduplicated on the booking ID and the counter stops.
4. **Business health** is the top row throughout: bookings/min, payment success %,
   time-to-ticket p95.
5. **Trains and the real rush.** **Trains running now** shows 169 simulated rakes moving between
   termini. Commuter traffic follows Mumbai time: it doubles from 8:30 to 10:30 AM IST and runs
   1.6× from 6 to 8:30 PM. Outside those hours, *3×* or *5×* on the chaos page stands in for the rush.
6. **Railway API down.** Violet trains on the map are placed by live delays from the railway
   feed, grey ones are timetable estimates. Start *railway api down*: the feed returns 503, the
   circuit breaker stops calling it after 3 failures, and within about a minute every train turns
   grey, **Live train feed: data age** goes red and `LiveTrainDataStale` fires. A purple marker
   on the charts shows the switch. Click *All clear* and live delays return once the breaker retries.

Click **All clear** to reset flags and ledgers between runs.

## Alerts

Prometheus rules in [`prometheus/alerts.yml`](prometheus/alerts.yml), visible in Grafana under
Alerting. Each one carries a `trace_link` that opens the matching failing traces.

| Alert | Fires when |
|---|---|
| `PaidButNoTicket` | any booking paid more than 5 s ago has no ticket |
| `PaymentSuccessBelow95` | payment success under 95% for 30 s |
| `TimeToTicketP95Above5s` | p95 tap-to-ticket over 5 s for 30 s |
| `LiveTrainDataStale` | the live train feed hasn't answered for 60 s, so the map is on the timetable only |

## Repo layout

```
app/raillens/        booking, payment, ticket, notification, control, loadgen (one image)
app/raillens/data/   123 real stations on the Western, Central and Harbour lines (Wikidata, CC0)
app/tests/           unit tests for ledgers, reconciliation, flags, stations, fares and trains
grafana/geo/         track lines for the map, served by Grafana as a GeoJSON layer
otel-collector/      Collector pipeline: traces → Tempo, metrics → Prometheus, logs → Loki
tempo/ prometheus/   storage configs and alert rules
grafana/             provisioned datasources and the RailLens dashboard
scripts/verify.py    end-to-end scenario check
scripts/build_stations.py  rebuilds the station data from Wikidata (needs internet; output is committed)
docs/superpowers/    design and implementation plan
```

## Roadmap

The real station map (M1) is in: bookings use the 123 real stations, fares grow with distance,
and every booking metric carries its line and source station. Simulated trains and rush-hour
traffic (M2) are in too: trains run on standard gaps between trains, not the published timetable.
The live overlay (M3) runs against `railapi-mock`, a stand-in for a third-party railway API, so
the demo works offline and without an API key. Plugging in a real provider (for example
Railradar) means adding its key and response mapping in `app/raillens/railapi.py`. Details are in
[`docs/superpowers/specs/2026-12-13-railway-data-and-maps.md`](docs/superpowers/specs/2026-12-13-railway-data-and-maps.md).
Short version: there is no official public API for live Mumbai Local positions, so the plan uses
open map and timetable data first and treats any live feed as an optional, monitored dependency.

## Stack

Grafana 11.5 · Prometheus 3.2 · Loki 3.4 · Tempo 2.7 · OpenTelemetry Collector 0.120 ·
Python 3.12 (FastAPI, OpenTelemetry SDK) · Docker Compose.

Everything is simulated: no real payments, SMS or personal data.
