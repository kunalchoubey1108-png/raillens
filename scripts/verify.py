#!/usr/bin/env python3
"""End-to-end check of a running RailLens stack. Standard library only.

Drives each failure scenario through the chaos API and asserts the signals land
in Prometheus, Tempo and Loki. Run after `docker compose up -d --build`.
"""
import json
import sys
import time
import urllib.parse
import urllib.request

CONTROL = "http://localhost:8088"
PROM = "http://localhost:9090"
TEMPO = "http://localhost:3200"
LOKI = "http://localhost:3100"
GRAFANA = "http://localhost:3300"
failures = []


def http(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                 method="POST" if data is not None or url.endswith("/reset") else "GET")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


def prom(query):
    res = http(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": query}))["data"]["result"]
    return float(res[0]["value"][1]) if res else None


def wait_for(name, check, timeout=90):
    deadline = time.time() + timeout
    got = None
    while time.time() < deadline:
        try:
            got = check()
            if got:
                print(f"PASS  {name}  ({got})")
                return got
        except Exception as e:  # stack still warming up
            got = f"{type(e).__name__}: {e}"
        time.sleep(3)
    print(f"FAIL  {name}  (last: {got})")
    failures.append(name)


def flags(**kw):
    http(f"{CONTROL}/flags", kw)


def main():
    http(f"{CONTROL}/reset")
    print("Baseline")
    wait_for("bookings are flowing", lambda: (v := prom("sum(rate(raillens_bookings_total[1m])) * 60")) and v > 30 and f"{v:.0f}/min", 150)
    wait_for("Grafana dashboard provisioned", lambda: http(f"{GRAFANA}/api/dashboards/uid/raillens")["dashboard"]["title"])
    wait_for("Tempo has traces carrying booking.id", lambda: len(http(f"{TEMPO}/api/search?" + urllib.parse.urlencode(
        {"q": '{ span.booking.id =~ "MUM-.*" }', "limit": 5}))["traces"]))
    wait_for("Loki has logs with booking_id", lambda: sum(len(s["values"]) for s in http(
        f"{LOKI}/loki/api/v1/query_range?" + urllib.parse.urlencode({
            "query": '{service_name="booking"} |= "booking_id=MUM-"', "limit": 5,
            "start": time.time_ns() - 300 * 10**9, "end": time.time_ns()}))["data"]["result"]))
    wait_for("latency exemplars link to traces", lambda: sum(
        1 for s in http(f"{PROM}/api/v1/query_exemplars?" + urllib.parse.urlencode({
            "query": "raillens_time_to_ticket_seconds_bucket", "start": time.time() - 300, "end": time.time()}))["data"]
        for e in s["exemplars"] if e["labels"].get("trace_id")))
    wait_for("service graph booking -> payment", lambda: prom(
        'sum(traces_service_graph_request_total{client="booking", server="payment"})'))

    print("Station map")
    wait_for("123 stations exported with coordinates", lambda: prom("count(raillens_station_info)") == 123 and 123)
    wait_for("bookings labelled by station", lambda: prom("count(sum by (line, src_station) (raillens_bookings_total))"))
    wait_for("Grafana serves the track GeoJSON", lambda: len(http(f"{GRAFANA}/public/maps/raillens-lines.geojson")["features"]))
    wait_for("every train has a latitude and a longitude", lambda: (
        prom("count(raillens_train_lat)") == prom("count(raillens_train_lon)") and prom("count(raillens_train_lat)")))
    wait_for("trains are moving", lambda: (prom("count(changes(raillens_train_lat[1m]) > 0)") or 0) > 50
             and prom("count(changes(raillens_train_lat[1m]) > 0)"))

    print("Scenario 1: paid, no ticket")
    flags(ticket_failure_rate=0.4)
    wait_for("reconciler counts paid-without-ticket", lambda: prom("max(raillens_paid_without_ticket)"))
    wait_for("PaidButNoTicket alert firing", lambda: prom('count(ALERTS{alertname="PaidButNoTicket", alertstate="firing"})'))
    http(f"{CONTROL}/reset")

    print("Scenario 1b: outage on the Western line only")
    flags(ticket_failure_rate=0.5, ticket_failure_line="Western")
    time.sleep(70)  # let the 1m window hold only Western-only failures
    western = prom('sum(increase(raillens_bookings_total{status="paid_no_ticket", line="Western"}[1m]))') or 0
    others = prom('sum(increase(raillens_bookings_total{status="paid_no_ticket", line!="Western"}[1m]))') or 0
    ok = western > 0 and others == 0
    print(f"{'PASS' if ok else 'FAIL'}  only Western bookings fail  (Western {western:.0f}, other lines {others:.0f})")
    if not ok:
        failures.append("line outage")
    http(f"{CONTROL}/reset")

    print("Scenario 3: slow UPI + retries, then the idempotency fix")
    flags(upi_slow_rate=0.5, idempotency=False)
    base = prom("sum(raillens_duplicate_charges_total)") or 0
    wait_for("duplicate charges appear", lambda: (v := prom("sum(raillens_duplicate_charges_total)")) and v > base and f"+{v - base:.0f}")
    flags(idempotency=True)
    time.sleep(15)  # let in-flight retries drain, then the export + scrape cycle
    before = prom("sum(raillens_duplicate_charges_total)")
    time.sleep(30)
    after = prom("sum(raillens_duplicate_charges_total)")
    ok = before == after
    print(f"{'PASS' if ok else 'FAIL'}  idempotency stops new duplicates  ({before:.0f} -> {after:.0f} over 30s)")
    if not ok:
        failures.append("idempotency")
    http(f"{CONTROL}/reset")

    print("Scenario 2: morning peak")
    flags(traffic_multiplier=5)
    wait_for("payment gateway queue saturates (p95 wait > 0.5s)", lambda: (v := prom(
        'histogram_quantile(0.95, sum by (le) (rate(traces_spanmetrics_latency_bucket{span_name="upi.gateway.queue"}[1m])))'))
        and v > 0.5 and f"{v:.2f}s", 120)
    http(f"{CONTROL}/reset")

    print("Scenario 5: railway API down")
    wait_for("trains placed by live delays", lambda: prom("count(raillens_train_live == 1)"), 150)
    flags(live_feed_down=True)
    wait_for("map falls back to the timetable", lambda: prom("count(raillens_train_live == 1)") is None
             and f"data {prom('max(raillens_external_data_age_seconds)'):.0f}s old", 150)
    wait_for("LiveTrainDataStale alert firing", lambda: prom('count(ALERTS{alertname="LiveTrainDataStale", alertstate="firing"})'))
    wait_for("circuit breaker stopped calling the feed", lambda: prom("max(max_over_time(raillens_external_breaker_open[2m]))"))
    http(f"{CONTROL}/reset")
    wait_for("live delays back after the outage", lambda: prom("count(raillens_train_live == 1)"), 150)

    print("\nAll checks passed." if not failures else f"\nFailed: {', '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        try:
            http(f"{CONTROL}/reset")
        except Exception:
            pass
