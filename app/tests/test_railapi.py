import asyncio

import httpx

from raillens.railapi import BREAKER_OPEN_S, LiveFeed


def feed_with(handler, **kw):
    calls = []

    def counted(request):
        calls.append(request.url.path)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(counted))
    return LiveFeed("http://feed", client, **kw), calls


def poll(feed, now):
    return asyncio.run(feed.poll_once(now))


def test_good_response_makes_the_data_fresh():
    feed, calls = feed_with(lambda r: httpx.Response(200, json={"trains": [{"rake": "W001", "delay_min": 3}]}),
                            daily_budget=5760, stale_s=60)
    assert not feed.fresh(1000)
    assert poll(feed, 1000) == "ok"
    assert calls == ["/v1/trains/live"]
    assert feed.delays == {"W001": 3.0}
    assert feed.fresh(1059) and not feed.fresh(1061)
    assert feed.age(1030) == 30


def test_breaker_opens_after_three_failures_and_retries_after_a_pause():
    feed, calls = feed_with(lambda r: httpx.Response(503), daily_budget=5760, stale_s=60)
    assert [poll(feed, t) for t in (0, 15, 30)] == ["error"] * 3
    assert poll(feed, 45) == "breaker_open" and len(calls) == 3
    assert poll(feed, 30 + BREAKER_OPEN_S + 1) == "error" and len(calls) == 4
    assert poll(feed, 30 + BREAKER_OPEN_S + 2) == "breaker_open"  # still failing: open again at once


def test_bad_payload_keeps_the_last_good_delays():
    replies = iter([httpx.Response(200, json={"trains": [{"rake": "C001", "delay_min": 2}]}),
                    httpx.Response(200, json={"trains": [{"rake": "C001"}]}),
                    httpx.Response(200, text="<html>maintenance</html>")])
    feed, _ = feed_with(lambda r: next(replies), daily_budget=5760, stale_s=60)
    assert [poll(feed, t) for t in (0, 15, 30)] == ["ok", "error", "error"]
    assert feed.delays == {"C001": 2.0} and feed.age(30) == 30


def test_timeout_is_its_own_outcome():
    def hang(request):
        raise httpx.ReadTimeout("slow upstream", request=request)
    feed, _ = feed_with(hang)
    assert poll(feed, 0) == "timeout"


def test_daily_quota_sets_the_interval_and_staleness_never_beats_it():
    feed, _ = feed_with(lambda r: httpx.Response(200, json={"trains": []}), daily_budget=300, stale_s=60)
    assert feed.interval_s == 288
    assert feed.stale_s == 576  # two missed polls, not one slow one
