import io
import socket
from datetime import date

import pytest

from app import calendar_feed as feed


def test_ics_recurrences_exclusions_overrides_and_cancelled_events():
    content = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Beiratio tests//DE
BEGIN:VEVENT
UID:weekly
DTSTART;VALUE=DATE:20261019
RRULE:FREQ=WEEKLY;COUNT=8
EXDATE;VALUE=DATE:20261102
SUMMARY:Restmuell
LOCATION:Am Haus
END:VEVENT
BEGIN:VEVENT
UID:weekly
RECURRENCE-ID;VALUE=DATE:20261109
DTSTART;VALUE=DATE:20261110
SUMMARY:Restmuell verschoben
END:VEVENT
BEGIN:VEVENT
UID:cancelled
DTSTART;VALUE=DATE:20261027
SUMMARY:Faellt aus
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:timed
DTSTART;TZID=Europe/Berlin:20261025T070000
SUMMARY:Papier
END:VEVENT
END:VCALENDAR
"""
    events = feed.parse_events(content, date(2026, 10, 25))
    assert events[0] == {"date": "2026-10-25", "title": "Papier", "location": ""}
    assert {"date": "2026-10-26", "title": "Restmuell", "location": "Am Haus"} in events
    assert not any(event["date"] in {"2026-11-02", "2026-11-09", "2026-10-27"} for event in events)
    assert any(event["date"] == "2026-11-10" and event["title"] == "Restmuell verschoben" for event in events)


def test_ics_limits_range_and_number_of_displayed_events():
    content = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:daily
DTSTART;VALUE=DATE:20261001
RRULE:FREQ=DAILY
SUMMARY:Abholung
END:VEVENT
END:VCALENDAR
"""
    events = feed.parse_events(content, date(2026, 10, 25))
    assert len(events) == 60
    assert events[0]["date"] == "2026-10-25"
    assert events[-1]["date"] == "2026-12-23"


def test_ics_extended_range_includes_next_year_without_chunk_duplicates():
    content = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:monthly
DTSTART;VALUE=DATE:20260701
RRULE:FREQ=MONTHLY
SUMMARY:Papier
END:VEVENT
END:VCALENDAR
"""
    events = feed.parse_events(content, date(2026, 7, 1), date(2028, 1, 1))
    assert len(events) == 18
    assert events[0]["date"] == "2026-07-01"
    assert events[-1]["date"] == "2027-12-01"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fd00::1", "::ffff:127.0.0.1"])
def test_internal_addresses_are_not_fetched(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))])
    with pytest.raises(feed.CalendarFeedError, match="öffentliche"):
        feed.public_addresses("example.com")


def test_calendar_download_limits_and_redirect_validation(monkeypatch):
    class Response:
        status = 200

        def __init__(self):
            self.content = io.BytesIO(b"x" * (feed.MAX_BYTES + 1))

        def read1(self, size):
            return self.content.read1(size)

        def getheader(self, name):
            return "http://127.0.0.1/internal"

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(feed, "PublicHTTPSConnection", Connection)
    with pytest.raises(feed.CalendarFeedError, match="2 MB"):
        feed.download_calendar("https://example.com/calendar.ics")
    Response.status = 302
    with pytest.raises(feed.CalendarFeedError, match="HTTPS"):
        feed.download_calendar("https://example.com/calendar.ics")


def test_calendar_cache_and_parse_errors(monkeypatch):
    feed._cache.clear()
    calls = []

    def download(url):
        calls.append(url)
        return b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"

    monkeypatch.setattr(feed, "download_calendar", download)
    for _ in range(2):
        assert feed.calendar_events("https://example.com/calendar.ics", date(2026, 10, 25)) == []
    assert len(calls) == 1
    feed.calendar_events("https://example.com/another.ics", date(2026, 10, 25))
    assert len(calls) == 2
    feed.calendar_events("https://example.com/calendar.ics", date(2026, 10, 25), date(2028, 1, 1))
    assert len(calls) == 3
    monkeypatch.setattr(feed, "download_calendar", lambda url: b"<html>Kein Kalender</html>")
    with pytest.raises(feed.CalendarFeedError):
        feed.calendar_events("https://example.com/broken.ics", date(2026, 10, 25))


def test_calendar_rejects_excessively_frequent_recurrences():
    content = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:frequent
DTSTART:20261025T000000Z
RRULE:FREQ=SECONDLY
SUMMARY:Zu haeufig
END:VEVENT
END:VCALENDAR
"""
    with pytest.raises(feed.CalendarFeedError, match="tägliche"):
        feed.parse_events(content, date(2026, 10, 25))


def test_https_connection_pins_dns_and_tries_alternative_public_addresses(monkeypatch):
    from types import SimpleNamespace

    resolved = []
    connected = []
    closed = []

    def resolve(*args, **kwargs):
        resolved.append(args[0])
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
                for address in ("93.184.216.34", "93.184.216.35")]

    class Socket:
        def settimeout(self, timeout):
            pass

        def connect(self, address):
            connected.append(address)
            if len(connected) == 1:
                raise OSError("Erste Adresse nicht erreichbar")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", lambda *args: Socket())
    connection = feed.PublicHTTPSConnection("example.com", timeout=4)
    names = []

    def wrap(raw, server_hostname):
        names.append(server_hostname)
        return raw

    connection._context = SimpleNamespace(wrap_socket=wrap)
    connection.connect()
    assert resolved == ["example.com"]
    assert connected == [("93.184.216.34", 443), ("93.184.216.35", 443)]
    assert names == ["example.com"]
    assert len(closed) == 1
    connection.close()
