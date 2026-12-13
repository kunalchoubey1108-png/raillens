import asyncio
import re

from raillens.flags import FlagsClient
from raillens.logic import (
    DEFAULT_FLAGS,
    STATION_INFO,
    STATIONS,
    PaymentLedger,
    TicketLedger,
    clamp_flags,
    fare,
    new_booking_id,
    on_line,
    reconcile,
    station_weight,
)


def test_booking_id_format():
    ids = {new_booking_id() for _ in range(200)}
    assert all(re.fullmatch(r"MUM-[0-9A-F]{6}", i) for i in ids)
    assert len(ids) > 190


def test_three_real_lines_loaded_in_order():
    assert set(STATIONS) == {"Western", "Central", "Harbour"}
    assert STATIONS["Western"][0] == "Churchgate"
    assert STATIONS["Central"][0] == STATIONS["Harbour"][0] == "CSMT"
    for line, stations in STATION_INFO.items():
        assert len(stations) >= 30, line
        kms = [s["km"] for s in stations]
        assert kms == sorted(kms), line
        assert all(18.5 < s["lat"] < 20.1 and 72.6 < s["lon"] < 73.6 for s in stations), line


def test_on_line():
    assert on_line("Western", "Andheri") and on_line("Central", "Thane") and on_line("Harbour", "Vashi")
    assert not on_line("Western", "Thane") and not on_line("Metro", "Andheri")


def test_fare_grows_with_distance_and_is_symmetric():
    near = fare("Western", "Churchgate", "Marine Lines", "second")
    far = fare("Western", "Churchgate", "Virar", "second")
    assert near == 5 and far > near
    assert fare("Western", "Churchgate", "Andheri", "second") == fare("Western", "Andheri", "Churchgate", "second")
    assert fare("Western", "Churchgate", "Andheri", "first") > fare("Western", "Churchgate", "Andheri", "second")


def test_hubs_weigh_more():
    assert station_weight("Dadar") > station_weight("Charni Road") == 1


def test_non_idempotent_retry_double_charges():
    ledger = PaymentLedger()
    p1, dup1 = ledger.charge("MUM-000001", 20, idempotent=False, now=0)
    p2, dup2 = ledger.charge("MUM-000001", 20, idempotent=False, now=1)
    assert (dup1, dup2) == (False, True)
    assert p1 != p2


def test_idempotent_charge_returns_same_payment():
    ledger = PaymentLedger()
    p1, _ = ledger.charge("MUM-000002", 20, idempotent=True, now=0)
    p2, dup = ledger.charge("MUM-000002", 20, idempotent=True, now=1)
    assert p1 == p2 and dup is False


def test_reconcile_respects_grace():
    paid = {"MUM-AAAAAA": 0.0, "MUM-BBBBBB": 0.0, "MUM-CCCCCC": 8.0}
    # A has a ticket, B is old and missing one, C is still in flight.
    assert reconcile(paid, {"MUM-AAAAAA"}, now=10.0, grace_s=5) == ["MUM-BBBBBB"]


def test_ledger_prunes_old_entries():
    pay, tix = PaymentLedger(window_s=300), TicketLedger(window_s=300)
    pay.charge("MUM-OLD000", 5, idempotent=False, now=0)
    pay.charge("MUM-NEW000", 5, idempotent=False, now=400)
    tix.issue("MUM-OLD000", now=0)
    tix.issue("MUM-NEW000", now=400)
    pay.prune(now=401)
    tix.prune(now=401)
    assert set(pay.paid_at()) == {"MUM-NEW000"}
    assert tix.ids() == {"MUM-NEW000"}


def test_clamp_flags():
    out = clamp_flags({"traffic_multiplier": 50, "ticket_failure_rate": 2,
                       "upi_slow_rate": -1, "idempotency": 1, "evil": "x", "ticket_failure_line": "Western",
                       "live_feed_down": 1})
    assert out == {"traffic_multiplier": 5, "ticket_failure_rate": 1.0, "upi_slow_rate": 0.0,
                   "idempotency": True, "ticket_failure_line": "Western", "live_feed_down": True}
    assert "ticket_failure_line" not in clamp_flags({"ticket_failure_line": "Metro"})


def test_flags_fallback_to_defaults():
    client = FlagsClient("http://127.0.0.1:9")  # nothing listens on port 9
    asyncio.run(client.poll_once())
    assert client.current == DEFAULT_FLAGS
