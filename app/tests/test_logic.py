import asyncio
import re

from raillens.flags import FlagsClient
from raillens.logic import (
    DEFAULT_FLAGS,
    PaymentLedger,
    TicketLedger,
    clamp_flags,
    fare,
    new_booking_id,
    reconcile,
)


def test_booking_id_format():
    ids = {new_booking_id() for _ in range(200)}
    assert all(re.fullmatch(r"MUM-[0-9A-F]{6}", i) for i in ids)
    assert len(ids) > 190


def test_fare_symmetric_and_first_class_costs_more():
    assert fare("Churchgate", "Andheri", "second") == fare("Andheri", "Churchgate", "second")
    assert fare("Churchgate", "Andheri", "first") > fare("Churchgate", "Andheri", "second")
    assert fare("Dadar", "Dadar", "second") >= 5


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
                       "upi_slow_rate": -1, "idempotency": 1, "evil": "x"})
    assert out == {"traffic_multiplier": 5, "ticket_failure_rate": 1.0,
                   "upi_slow_rate": 0.0, "idempotency": True}


def test_flags_fallback_to_defaults():
    client = FlagsClient("http://127.0.0.1:9")  # nothing listens on port 9
    asyncio.run(client.poll_once())
    assert client.current == DEFAULT_FLAGS
