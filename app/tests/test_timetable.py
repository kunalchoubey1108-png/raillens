from datetime import datetime

import pytest

from raillens.timetable import IST, RAKES, SERVICES, path, positions, rush_factor


def ist(hour, minute=0):
    return datetime(2026, 12, 14, hour, minute, tzinfo=IST).timestamp()


def test_paths_follow_the_branch():
    kasara = path("Central", "CSMT", "Kasara")
    assert kasara[0] == "CSMT" and kasara[-1] == "Kasara"
    assert {"Thane", "Kalyan"} <= set(kasara) and "Khopoli" not in kasara
    goregaon = path("Harbour", "CSMT", "Goregaon")
    assert "Bandra" in goregaon and "Vashi" not in goregaon
    with pytest.raises(ValueError):
        path("Western", "Churchgate", "Thane")


def test_fixed_pool_of_rakes():
    ids = [rake for rake, _svc, _k in RAKES]
    assert len(ids) == len(set(ids))
    assert 100 <= len(ids) <= 250
    assert {svc.line for svc in SERVICES} == {"Western", "Central", "Harbour"}


def test_every_rake_is_on_the_map_and_moving():
    now, later = positions(ist(9)), positions(ist(9, 1))
    assert len(now) == len(RAKES)
    assert all(18.5 < t["lat"] < 20.1 and 72.6 < t["lon"] < 73.6 for t in now)
    moved = sum((a["lat"], a["lon"]) != (b["lat"], b["lon"]) for a, b in zip(now, later))
    assert moved > len(now) / 2


def test_trains_leave_from_and_reach_the_termini():
    svc = next(s for s in SERVICES if s.name == "Churchgate–Virar")
    assert svc.where(0) == svc.points[0] and svc.where(1) == svc.points[-1]
    assert svc.position(0, 0) == svc.points[0]
    assert svc.position(0, svc.run_min) == svc.points[-1]


def test_next_rake_follows_one_gap_behind():
    svc = next(s for s in SERVICES if s.name == "Churchgate–Virar")
    gap = svc.cycle_min / svc.rakes
    assert 5 <= gap <= 7
    assert svc.position(1, 30 + gap) == pytest.approx(svc.position(0, 30))


def test_live_delays_shift_trains_back_along_their_route():
    now = ist(9)
    late = {t["rake"]: t for t in positions(now, {"W001": 5})}
    on_time = {t["rake"]: t for t in positions(now - 300)}
    assert (late["W001"]["lat"], late["W001"]["lon"]) == (on_time["W001"]["lat"], on_time["W001"]["lon"])
    assert late["W001"]["live"] == 1 and late["W002"]["live"] == 0
    assert all(t["live"] == 0 for t in positions(now))


def test_rush_hours_in_mumbai_time():
    assert rush_factor(ist(14)) == 1.0
    assert rush_factor(ist(3)) == 1.0
    assert rush_factor(ist(9)) == 2.0
    assert rush_factor(ist(19)) == 1.6
    assert 1.0 < rush_factor(ist(8)) < 2.0  # builds up from 7:30
