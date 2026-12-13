"""Pure domain logic: no I/O, so it can be unit tested without the stack."""
import secrets
from itertools import count

STATIONS = {
    "Western": ["Churchgate", "Marine Lines", "Dadar", "Bandra", "Andheri", "Borivali", "Virar"],
    "Central": ["CSMT", "Byculla", "Dadar", "Kurla", "Ghatkopar", "Thane", "Kalyan"],
    "Harbour": ["CSMT", "Wadala Road", "Kurla", "Chembur", "Vashi", "Panvel"],
}
UPI_APPS = ["GPay", "PhonePe", "Paytm", "BHIM"]

DEFAULT_FLAGS = {
    "ticket_failure_rate": 0.0,  # scenario 1: paid, no ticket
    "traffic_multiplier": 1,     # scenario 2: morning peak
    "upi_slow_rate": 0.0,        # scenario 3: gateway timeout + retry
    "idempotency": False,        # the fix for scenario 3
}


def new_booking_id() -> str:
    return "MUM-" + secrets.token_hex(3).upper()


def _position(station: str) -> int:
    for stops in STATIONS.values():
        if station in stops:
            return stops.index(station)
    return 0


def fare(src: str, dst: str, klass: str) -> int:
    hops = abs(_position(src) - _position(dst))
    second = max(5, 5 * hops)
    return second * 10 if klass == "first" else second


def clamp_flags(d: dict) -> dict:
    out = {}
    if "ticket_failure_rate" in d:
        out["ticket_failure_rate"] = min(1.0, max(0.0, float(d["ticket_failure_rate"])))
    if "upi_slow_rate" in d:
        out["upi_slow_rate"] = min(1.0, max(0.0, float(d["upi_slow_rate"])))
    if "traffic_multiplier" in d:
        out["traffic_multiplier"] = min(5, max(1, int(d["traffic_multiplier"])))
    if "idempotency" in d:
        out["idempotency"] = bool(d["idempotency"])
    return out


class PaymentLedger:
    def __init__(self, window_s: float = 300):
        self.window_s = window_s
        self._charges: dict[str, list[tuple[str, float]]] = {}
        self._ids = count(1)

    def charge(self, booking_id: str, amount: int, idempotent: bool, now: float) -> tuple[str, bool]:
        """Record a charge before the UPI call; returns (payment_id, is_duplicate)."""
        existing = self._charges.get(booking_id)
        if existing and idempotent:
            return existing[0][0], False
        payment_id = f"PAY-{next(self._ids):07d}"
        self._charges.setdefault(booking_id, []).append((payment_id, now))
        return payment_id, bool(existing)

    def has(self, booking_id: str) -> bool:
        return booking_id in self._charges

    def paid_at(self) -> dict[str, float]:
        return {b: c[0][1] for b, c in self._charges.items()}

    def prune(self, now: float) -> None:
        self._charges = {b: c for b, c in self._charges.items() if now - c[0][1] <= self.window_s}


class TicketLedger:
    def __init__(self, window_s: float = 300):
        self.window_s = window_s
        self._tickets: dict[str, float] = {}

    def issue(self, booking_id: str, now: float) -> str:
        self._tickets[booking_id] = now
        return f"MUMTKT|{booking_id}|{int(now)}"

    def ids(self) -> set[str]:
        return set(self._tickets)

    def prune(self, now: float) -> None:
        self._tickets = {b: t for b, t in self._tickets.items() if now - t <= self.window_s}


def reconcile(paid_at: dict[str, float], ticketed: set[str], now: float, grace_s: float = 5) -> list[str]:
    """Bookings paid at least grace_s ago that never got a ticket."""
    return sorted(b for b, t in paid_at.items() if b not in ticketed and now - t >= grace_s)
