# RailLens — design

Team Paranoid Android (Kunal Choubey, Aniruddh Dubey, Sneha Tiwari).
Observability Hackathon 2026, Grafana & Friends Mumbai, Track 3:
"Mumbai Local Tracker: End-to-End Observability for Ticketing and Payments".

## Intent

A demo that runs reliably in a short judging slot: follow any Mumbai Local
ticket booking from tap to QR ticket with one booking ID across traces, logs
and metrics, and prove that each failure scenario in the pitch deck is caught.
Anyone can reproduce it with `docker compose up`.

## Goals

- Four simulated services: booking, payment (mock UPI), ticket (QR), notification (mock SMS).
- Traffic generator with normal and morning-peak load.
- One `booking_id` on every span, log line and latency exemplar.
- OTel Collector → Tempo (traces), Loki (logs), Prometheus (metrics, exemplars).
- Grafana pre-provisioned: datasources with trace↔logs↔metrics links, one dashboard, alert rules.
- Four failure scenarios, toggled live from a chaos control page.
- Extras the team picked: chaos control page, idempotency-fix toggle,
  payment↔ticket reconciliation check, click-through links.

## Non-goals / anti-goals

- No real payments, auth, persistence across restarts, Kubernetes or prod hardening.
- Anti-goal: a demo that needs live config edits or breaks mid-pitch.
- Anti-goal: dashboards that lead with CPU/memory instead of business health.

## Constraints

- Stack from the deck: Grafana, Prometheus, Loki, Tempo, OpenTelemetry, Python, Docker.
- Laptop-sized: Apple Silicon, 16 GB RAM, Colima as the Docker engine.

## Approaches considered

1. **One Python codebase, one image, service picked by env var**: chosen.
   Telemetry and chaos code written once; four containers in compose.
2. Four separate service projects: rejected, four copies of the same setup.
3. Grafana Alloy instead of the OTel Collector: rejected, the deck promises the Collector.

## Design

### Booking flow
loadgen → `booking` POST /book → `payment` POST /pay → `ticket` POST /issue → `notification` POST /sms.
`booking` creates `booking_id` (e.g. `MUM-7F3A2C`), passes it in the request body;
every service sets span attribute `booking.id` and logs it.

### Failure scenarios (flags held by the `control` service, read by services every ~1 s)
1. **Paid, no ticket**: `ticket_failure_rate`, ticket issue fails after payment is captured.
   Reconciler (in `control`) compares payment ledger vs ticket ledger every 5 s and
   exports `raillens_paid_without_ticket`.
2. **Morning peak**: `traffic_multiplier` (1–5×). Payment has a fixed gateway
   concurrency limit, so its queue/latency grows first.
3. **Gateway timeout + retry**: `upi_slow`, UPI call takes ~3 s; booking's client
   times out at 2 s and retries up to 3×. Without `idempotency` each retry charges
   again → `raillens_duplicate_charges_total` rises. With `idempotency` on, payment
   dedupes on booking_id.
4. **Business health**: always on the dashboard.

### Metrics
`raillens_bookings_total{status}`, `raillens_payments_total{status}`,
`raillens_time_to_ticket_seconds` (histogram, exemplars carry trace_id),
`raillens_paid_without_ticket`, `raillens_duplicate_charges_total`,
plus Tempo metrics-generator span metrics and service graph.

### Alerts (Prometheus rules, shown in Grafana; annotations link to Tempo searches)
- Payment success rate < 95% (2m window)
- Time-to-ticket p95 > 5 s
- Paid but no ticket issued > 0

### Dashboard panels
Bookings/min · Payment success % · Time-to-ticket p95 (with exemplars) ·
Errors by service · Paid-without-ticket · Duplicate charges · Service graph ·
Recent failed traces · Logs by booking ID (variable).

## Left to the builder (calls made by Claude)
- Image versions pinned to known-good releases.
- Metrics leave the Collector via its Prometheus exporter (scraped, with exemplars).
- Logs go OTLP → Loki native OTLP endpoint.
- Alerts are Prometheus rules (no Alertmanager container); Grafana shows them.
- Host ports: Grafana 3300, chaos page 8088, booking 8008 (moved off 3000/8000/8080,
  which other dev servers on the demo laptop already use).
