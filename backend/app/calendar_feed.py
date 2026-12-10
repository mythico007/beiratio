from __future__ import annotations

import http.client
import ipaddress
import logging
import socket
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from urllib.parse import quote, urljoin, urlsplit

import recurring_ical_events
from icalendar import Calendar

logger = logging.getLogger(__name__)
MAX_BYTES = 2 * 1024 * 1024
_cache: OrderedDict[tuple[str, date, date], tuple[float, list[dict]]] = OrderedDict()
_lock = Lock()


class CalendarFeedError(ValueError):
    pass


def validate_feed_url(url: str, allow_custom_port: bool = False):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or (not allow_custom_port and parsed.port not in (None, 443))
            or parsed.port == 0 or parsed.fragment):
        raise CalendarFeedError("Bitte eine öffentliche HTTPS-Kalenderadresse ohne Zugangsdaten angeben.")
    return parsed


def public_addresses(host: str, port: int = 443):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
        raise CalendarFeedError("Der Kalender muss über eine öffentliche Internetadresse erreichbar sein.")
    return addresses


class PublicHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        # Pin the connection to the checked address; DNS must not be resolved a second time.
        addresses = public_addresses(self.host) if self.port == 443 else public_addresses(self.host, self.port)
        deadline = time.monotonic() + self.timeout
        for index, (family, socktype, proto, _, address) in enumerate(addresses):
            raw = socket.socket(family, socktype, proto)
            raw.settimeout(max(.1, deadline - time.monotonic()))
            try:
                raw.connect(address)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError:
                raw.close()
                if index == len(addresses) - 1 or time.monotonic() >= deadline:
                    raise


def download_calendar(url: str) -> bytes:
    deadline = time.monotonic() + 12
    for _ in range(4):
        parsed = validate_feed_url(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CalendarFeedError("Zeitüberschreitung beim Laden des Abfallkalenders.")
        connection = PublicHTTPSConnection(parsed.hostname, timeout=min(remaining, 4))
        try:
            target = quote((parsed.path or "/") + ("?" + parsed.query if parsed.query else ""), safe="/%?=&:+,;@!$'()*-._~")
            connection.request("GET", target,
                               headers={"Accept": "text/calendar", "User-Agent": "Beiratio/1.0"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    raise CalendarFeedError("Ungültige Kalenderweiterleitung.")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise CalendarFeedError(f"Kalenderanbieter antwortet mit HTTP {response.status}.")
            chunks = []
            size = 0
            while True:
                if time.monotonic() > deadline:
                    raise CalendarFeedError("Zeitüberschreitung beim Laden des Abfallkalenders.")
                chunk = response.read1(min(65536, MAX_BYTES + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    raise CalendarFeedError("Die Kalenderdatei ist größer als 2 MB.")
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            connection.close()
    raise CalendarFeedError("Zu viele Kalenderweiterleitungen.")


def parse_events(content: bytes, today: date, end: date | None = None) -> list[dict]:
    calendar = Calendar.from_ical(content)
    if calendar.name != "VCALENDAR":
        raise CalendarFeedError("Die Adresse liefert keinen gültigen ICS-Kalender.")
    components = calendar.walk("VEVENT")
    if len(components) > 2000:
        raise CalendarFeedError("Der Kalender enthält mehr als 2.000 Termine.")
    for component in components:
        rules = component.get("RRULE", [])
        for rule in rules if isinstance(rules, list) else [rules]:
            if (rule.get("FREQ", [""])[0] in {"SECONDLY", "MINUTELY", "HOURLY"}
                    or any(len(rule.get(key, [])) > 1 for key in ("BYSECOND", "BYMINUTE", "BYHOUR"))):
                raise CalendarFeedError("Für den Abfallkalender werden höchstens tägliche Terminserien unterstützt.")
    end = end or today + timedelta(days=60)
    events = []
    query = recurring_ical_events.of(calendar)
    start_date = today
    while start_date < end:
        chunk_end = min(start_date + timedelta(days=60), end)
        for event in query.between(start_date, chunk_end):
            if str(event.get("STATUS", "")).upper() == "CANCELLED":
                continue
            start = event.decoded("DTSTART")
            day = start.date() if isinstance(start, datetime) else start
            if not start_date <= day < chunk_end:
                continue
            events.append({"date": day.isoformat(), "title": str(event.get("SUMMARY", "Abholung")),
                           "location": str(event.get("LOCATION", ""))})
            if len(events) > 10000:
                raise CalendarFeedError("Der Kalender enthält zu viele Abholtermine im ausgewählten Zeitraum.")
        start_date = chunk_end
    events.sort(key=lambda event: (event["date"], event["title"]))
    return events


def calendar_events(url: str, today: date, end: date | None = None) -> list[dict]:
    end = end or today + timedelta(days=60)
    key = (url, today, end)
    with _lock:
        cached = _cache.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
    try:
        events = parse_events(download_calendar(url), today, end)
    except CalendarFeedError:
        raise
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, OverflowError) as error:
        logger.warning("Abfallkalender konnte nicht verarbeitet werden (%s)", type(error).__name__)
        raise CalendarFeedError("Abfallkalender konnte nicht geladen oder als ICS verarbeitet werden. Bitte die Online-Verknüpfung prüfen.") from error
    with _lock:
        _cache[key] = (time.monotonic() + 900, events)
        _cache.move_to_end(key)
        while len(_cache) > 128:
            _cache.popitem(last=False)
    return events
