import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import alerts

NOW = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
FEED = {"name": "Test", "timezone": "Asia/Seoul"}


def item(title, url="https://example.com/a", published=NOW):
    return alerts.Item("Test", title, "", url, published)


def verdict(i, **changes):
    fields = dict(id=i, relevant=True, duplicate=False, kind="reported",
                  attribution="unnamed sources", headline=f"Headline {i}", summary="Summary.")
    return alerts.Verdict(**(fields | changes))


@pytest.mark.parametrize("text", [
    "2026-12-24 09:26:32", "Thu, 24 Dec 2026 09:26:32 +0900", "Thu, 24 Dec 2026 00:26:32 GMT",
])
def test_dates_become_utc(text):
    assert alerts.parse_date(text, "Asia/Seoul") == datetime(2026, 12, 24, 0, 26, 32, tzinfo=timezone.utc)


def test_unreadable_date_is_skipped():
    assert alerts.parse_date("", "Asia/Seoul") is None


@pytest.mark.parametrize("title", [
    "CXMT is spending its DRAM windfall", "Samsung targets HBM4E lead", "삼성전자, 낸드 가격 인상",
    "キオクシアの2026年を振り返る", "記憶體價格下跌", "LPDDR5X supply deal",
])
def test_memory_titles_match(title):
    assert alerts.matches(item(title))


@pytest.mark.parametrize("title", ["KT&G Begins Search for Next CEO", "Hirose shows new connector"])
def test_other_titles_do_not_match(title):
    assert not alerts.matches(item(title))


def test_parse_feed():
    xml = """<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>t</title>
    <item><title>낸드 뉴스</title><link>https://example.com/1</link>
    <description>&lt;p&gt;본문&lt;/p&gt;</description><pubDate>2026-12-24 09:26:32</pubDate></item>
    <item><title>Bad link</title><link>javascript:alert(1)</link>
    <pubDate>2026-12-24 09:26:32</pubDate></item></channel></rss>"""
    [found] = alerts.parse_feed(xml.encode(), FEED)
    assert (found.title, found.excerpt) == ("낸드 뉴스", "본문")
    assert found.published.hour == 0


def test_only_fresh_unseen_items_are_new():
    state = {"start": (NOW - timedelta(days=9)).isoformat(), "seen": {"https://e.com/seen": "x"}, "sent": []}
    items = [
        item("DRAM", "https://e.com/new"), item("DRAM", "https://e.com/new"),
        item("DRAM", "https://e.com/seen"), item("DRAM", "https://e.com/old", NOW - timedelta(hours=25)),
    ]
    assert [i.url for i in alerts.new_items(items, state, NOW)] == ["https://e.com/new"]


@pytest.fixture
def live(monkeypatch, tmp_path):
    """Three new stories, a recorded phone, and a Claude stub that counts its calls."""
    now = datetime.now(timezone.utc)
    items = [item(f"DRAM {n}", f"https://e.com/{n}", now + timedelta(seconds=n)) for n in range(3)]
    calls, pushed = [], []

    def classify(client, request, count, today):
        calls.append(request)
        return [verdict(0), verdict(1, relevant=False), verdict(2, duplicate=True)][:count]

    monkeypatch.setattr(alerts, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(alerts, "fetch_all", lambda feeds: items)
    monkeypatch.setattr(alerts, "classify", classify)
    monkeypatch.setattr(alerts, "push", lambda topic, title, message, url: pushed.append(title))
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    return SimpleNamespace(items=items, calls=calls, pushed=pushed)


def saved():
    return json.loads(alerts.STATE_FILE.read_text())


def test_each_story_goes_to_claude_once(live):
    alerts.run(dry_run=False, start=True)
    alerts.run(dry_run=False)
    assert live.pushed == ["[REPORTED] Headline 0"]
    assert len(live.calls) == 1


def test_failed_push_is_resent_without_another_claude_call(live, monkeypatch):
    def down(*args):
        raise OSError("down")

    send = alerts.push
    monkeypatch.setattr(alerts, "push", down)
    with pytest.raises(OSError):
        alerts.run(dry_run=False, start=True)
    monkeypatch.setattr(alerts, "push", send)
    alerts.run(dry_run=False)
    assert live.pushed == ["[REPORTED] Headline 0"]
    assert len(live.calls) == 1


def test_missing_spending_record_stops_a_scheduled_run(live):
    with pytest.raises(SystemExit):
        alerts.run(dry_run=False)
    assert live.calls == []


@pytest.mark.parametrize("limit", ["MAX_CALLS_PER_DAY", "MAX_USD_PER_DAY", "MAX_USD_PER_MONTH"])
def test_over_any_limit_sends_plain_headlines_without_claude(live, monkeypatch, limit):
    monkeypatch.setattr(alerts, limit, 0)
    alerts.run(dry_run=False, start=True)
    assert live.calls == []
    assert live.pushed == ["[UNFILTERED] 3 headlines, spending limit reached"]


def test_claude_error_is_not_retried_and_keeps_the_reserved_cost(live, monkeypatch):
    def fail(client, request, count, today):
        live.calls.append(request)
        raise ValueError("bad answer")

    monkeypatch.setattr(alerts, "classify", fail)
    alerts.run(dry_run=False, start=True)
    alerts.run(dry_run=False)
    assert len(live.calls) == 1
    assert live.pushed == ["[UNFILTERED] 3 headlines, filter unavailable"]
    [today] = saved()["spend"].values()
    assert today["calls"] == 1 and today["usd"] > 0


def test_a_flood_of_long_stories_stays_under_the_daily_limit(live, monkeypatch):
    now = datetime.now(timezone.utc)
    live.items[:] = [
        alerts.Item("Test", "낸드" * 100, "낸" * 400, f"https://e.com/{n}", now) for n in range(5000)
    ]
    monkeypatch.setattr(alerts, "classify", lambda c, r, count, today: [verdict(i) for i in range(count)])
    alerts.run(dry_run=False, start=True)
    for _ in range(95):  # a full day of runs, every call at its highest possible cost
        alerts.run(dry_run=False)
    assert sum(day["usd"] for day in saved()["spend"].values()) <= alerts.MAX_USD_PER_DAY


def test_last_months_spending_does_not_count():
    state = {"spend": {"2026-11-30": {"calls": 60, "usd": 1.0}}}
    assert alerts.within_budget(state, NOW, 0.01)
