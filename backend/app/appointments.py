"""CalDAV collection access with per-account overrides and encrypted credentials."""

import asyncio
import base64
import hashlib
import http.client
import json
import logging
import re
import threading
from types import SimpleNamespace
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from xml.sax.saxutils import escape
from urllib.parse import quote, urljoin
from xml.etree import ElementTree as ET

import recurring_ical_events
from cryptography.fernet import Fernet
from fastapi import HTTPException
from icalendar import Calendar
from sqlalchemy import String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from .calendar_events import (  # noqa: F401  (Re-Exporte für bestehende Aufrufer und Tests)
    AppointmentCreateInput, AppointmentInput, AppointmentMoveInput, AppointmentUpdateInput, RecurrenceInput, appointment_identity,
    event_categories, event_content, event_details, instant, local_value, occurrence_target, recurrence_marker,
    recurrence_rule, replace_event_fields, rule_summary, rule_values, shift_series, touch_event,
)
from .calendar_feed import CalendarFeedError, MAX_BYTES, PublicHTTPSConnection, validate_feed_url
from .work_item_links import HasWorkItems


class CalendarTransportError(CalendarFeedError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class CalendarEvents(list):
    def __init__(self):
        super().__init__()
        self.resources = {}


from .appointment_schemas import CalendarInput, ConfigurationInput, AppointmentLinkInput, AppointmentActivityInput  # noqa: E402,F401


def calendar_key(calendar):
    return hashlib.sha256(f'{calendar["url"]}\n{calendar["username"]}'.encode()).hexdigest()


def dav_request(config, method, content, suffix="", etag=None):
    parsed = validate_feed_url(config["url"], allow_custom_port=True)
    connection = (PublicHTTPSConnection(parsed.hostname, port=parsed.port, timeout=12)
                  if parsed.port not in (None, 443) else PublicHTTPSConnection(parsed.hostname, timeout=12))
    headers = {"Content-Type": "application/xml; charset=utf-8", "Depth": "1"}
    if config["username"] or config["password"]:
        credentials = base64.b64encode(f'{config["username"]}:{config["password"]}'.encode()).decode()
        headers["Authorization"] = f"Basic {credentials}"
    if method in {"PUT", "DELETE"}:
        headers = {**headers, "Content-Type": "text/calendar; charset=utf-8"}
        if etag:
            headers["If-Match"] = etag
        elif method == "PUT":
            headers["If-None-Match"] = "*"
        headers.pop("Depth")
    try:
        target = quote(parsed.path + suffix, safe="/%:@!$&'()*+,;=-._~")
        connection.request(method, target, body=content, headers=headers)
        response = connection.getresponse()
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise CalendarFeedError("Die Kalenderantwort ist zu groß (maximal 2 MB).")
        expected = ({200, 207} if method in {"REPORT", "PROPFIND"}
                    else {200, 201, 202, 204} if method == "PUT"
                    else {200, 202, 204} if method == "DELETE" else {200})
        if response.status not in expected:
            if response.status == 412:
                raise CalendarTransportError("Der Termin wurde zwischenzeitlich geändert. Bitte aktualisieren und erneut versuchen.", 412)
            raise CalendarTransportError(f"CalDAV-Anbieter antwortet mit HTTP {response.status}. Adresse und Zugang prüfen.", response.status)
        return body
    except (OSError, http.client.HTTPException) as error:
        raise CalendarFeedError("CalDAV-Anbieter ist nicht erreichbar.") from error
    finally:
        connection.close()


def dav_xml(content):
    if b"\x00" in content or b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise CalendarFeedError("Ungültige CalDAV-Antwort.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise CalendarFeedError("Ungültige CalDAV-Antwort.") from error
    if root.tag != "{DAV:}multistatus":
        raise CalendarFeedError("Der Anbieter liefert keine CalDAV-Kalenderantwort.")
    return root


def server_color(value):
    value = (value or "").strip()
    return value[:7].lower() if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", value) else ""


def discover_calendars(config):
    origin = validate_feed_url(config["url"], allow_custom_port=True)
    pending, visited, calendars = [config["url"]], set(), {}
    query = (
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/"><d:prop>'
        '<d:resourcetype/><d:displayname/><d:current-user-principal/>'
        '<c:calendar-home-set/><d:current-user-privilege-set/><a:calendar-color/>'
        '</d:prop></d:propfind>'
    ).encode()

    def same_server(href, base):
        url = urljoin(base, href)
        parsed = validate_feed_url(url, allow_custom_port=True)
        if (parsed.hostname, parsed.port or 443) != (origin.hostname, origin.port or 443) or parsed.query:
            raise CalendarFeedError("CalDAV-Verweise müssen auf demselben HTTPS-Server liegen.")
        return url.rstrip("/") + "/"

    while pending and len(visited) < 4:
        url = pending.pop(0)
        if url in visited:
            continue
        visited.add(url)
        root = dav_xml(dav_request({**config, "url": url}, "PROPFIND", query))
        for response in root.findall("{DAV:}response"):
            href = response.findtext("{DAV:}href")
            for propstat in response.findall("{DAV:}propstat"):
                if " 200 " not in propstat.findtext("{DAV:}status", ""):
                    continue
                prop = propstat.find("{DAV:}prop")
                if prop is None:
                    continue
                if prop.find("{DAV:}resourcetype/{urn:ietf:params:xml:ns:caldav}calendar") is not None and href:
                    target = same_server(href, url)
                    privileges = prop.find("{DAV:}current-user-privilege-set")
                    writable = privileges is None or any(
                        privileges.find(f".//{{DAV:}}{right}") is not None for right in ("all", "write", "write-content")
                    )
                    calendars[target] = {"url": target, "name": prop.findtext("{DAV:}displayname") or target,
                                         "writable_available": writable,
                                         "color": server_color(prop.findtext("{http://apple.com/ns/ical/}calendar-color"))}
                    if len(calendars) > 100:
                        raise CalendarFeedError("Der Server liefert zu viele Kalender.")
                for path in ("{DAV:}current-user-principal/{DAV:}href",
                             "{urn:ietf:params:xml:ns:caldav}calendar-home-set/{DAV:}href"):
                    link = prop.findtext(path)
                    if link:
                        target = same_server(link, url)
                        if target not in visited and target not in pending:
                            pending.append(target)
        if calendars:
            break
    if not calendars:
        raise CalendarFeedError("Keine CalDAV-Kalender gefunden. Serveradresse und Zugang prüfen.")
    return sorted(calendars.values(), key=lambda entry: (entry["name"].casefold(), entry["url"]))


def validate_calendar(config):
    calendars = discover_calendars(config)
    selected = next((entry for entry in calendars if entry["url"] == config["url"]), None)
    if selected is None:
        raise CalendarFeedError("Die Serveradresse enthält mehrere Kalender. Bitte zuerst einen Kalender auswählen.")
    if config["writable"] and not selected["writable_available"]:
        raise CalendarFeedError("Für den gewählten Schreibkalender fehlt die Schreibberechtigung.")
    now = datetime.now(timezone.utc)
    read_calendar(config, now, now + timedelta(days=1))


def read_calendar(config, start, end):
    query = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        '<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
        '<c:comp-filter name="VEVENT"><c:time-range '
        f'start="{start:%Y%m%dT%H%M%SZ}" end="{end:%Y%m%dT%H%M%SZ}"/>'
        '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>'
    )
    content = dav_request(config, "REPORT", query.encode())
    root = dav_xml(content)
    result = CalendarEvents()
    seen = set()
    collection = validate_feed_url(config["url"], allow_custom_port=True)
    for response in root.findall("{DAV:}response"):
        href = response.findtext("{DAV:}href")
        if not href:
            continue
        parsed = validate_feed_url(urljoin(config["url"], href), allow_custom_port=True)
        if ((parsed.hostname, parsed.port or 443) != (collection.hostname, collection.port or 443)
                or not parsed.path.startswith(collection.path) or parsed.query or parsed.fragment):
            raise CalendarFeedError("Der Kalender liefert einen ungültigen Terminverweis.")
        for propstat in response.findall("{DAV:}propstat"):
            if " 200 " not in propstat.findtext("{DAV:}status", ""):
                continue
            prop = propstat.find("{DAV:}prop")
            data = prop.findtext("{urn:ietf:params:xml:ns:caldav}calendar-data") if prop is not None else None
            if data:
                for event in Calendar.from_ical(data).walk("VEVENT"):
                    result.resources[str(event.get("UID", ""))] = {
                        "content": data, "suffix": parsed.path[len(collection.path):],
                        "etag": prop.findtext("{DAV:}getetag"),
                    }
    for propstat in root.findall(".//{DAV:}propstat"):
        status = propstat.findtext("{DAV:}status", "")
        if " 200 " not in status:
            raise CalendarFeedError("Der Anbieter hat nicht alle Kalenderdaten freigegeben.")
        for data in propstat.findall(".//{urn:ietf:params:xml:ns:caldav}calendar-data"):
            calendar = Calendar.from_ical(data.text or "")
            if len(calendar.walk("VEVENT")) > 2000:
                raise CalendarFeedError("Der Kalender enthält zu viele Termine.")
            series_rules = {
                str(component.get("UID", "")): component.get("RRULE")
                for component in calendar.walk("VEVENT")
                if "RECURRENCE-ID" not in component and component.get("RRULE")
            }
            for event in calendar.walk("VEVENT"):
                rule = event.get("RRULE")
                if rule and (rule.get("FREQ", [""])[0] in {"SECONDLY", "MINUTELY", "HOURLY"}
                             or any(len(rule.get(key, [])) > 1 for key in ("BYSECOND", "BYMINUTE", "BYHOUR"))):
                    raise CalendarFeedError("Terminserien werden höchstens täglich unterstützt.")
            for event in recurring_ical_events.of(calendar).between(start, end):
                if str(event.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                begins = event.decoded("DTSTART")
                finishes = event.decoded("DTEND", begins)
                begins_at, ends_at = instant(begins), instant(finishes)
                if ends_at < start or begins_at >= end:
                    continue
                identity = (str(event.get("UID", "")), begins_at.isoformat())
                if identity in seen:
                    continue
                seen.add(identity)
                result.append(event_details(config, event, series_rules.get(identity[0])))
                if len(result) > 2000:
                    raise CalendarFeedError("Mehr als 2.000 Termine im gewählten Zeitraum.")
    return result


def event_resource(config, uid):
    query = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        '<d:prop><d:getetag/><c:calendar-data/></d:prop>'
        '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        '<c:prop-filter name="UID"><c:text-match collation="i;octet" match-type="equals">'
        f'{escape(uid)}</c:text-match></c:prop-filter>'
        '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>'
    ).encode()
    root = dav_xml(dav_request(config, "REPORT", query))
    collection = validate_feed_url(config["url"], allow_custom_port=True)
    for response in root.findall("{DAV:}response"):
        href = response.findtext("{DAV:}href")
        if not href:
            continue
        target = urljoin(config["url"], href)
        parsed = validate_feed_url(target, allow_custom_port=True)
        if ((parsed.hostname, parsed.port or 443) != (collection.hostname, collection.port or 443)
                or not parsed.path.startswith(collection.path) or parsed.query or parsed.fragment):
            raise CalendarFeedError("Der Kalender liefert einen ungültigen Terminverweis.")
        for propstat in response.findall("{DAV:}propstat"):
            if " 200 " not in propstat.findtext("{DAV:}status", ""):
                continue
            prop = propstat.find("{DAV:}prop")
            data = prop.findtext("{urn:ietf:params:xml:ns:caldav}calendar-data") if prop is not None else None
            etag = prop.findtext("{DAV:}getetag") if prop is not None else None
            if data:
                try:
                    calendar = Calendar.from_ical(data)
                except (ValueError, TypeError) as error:
                    raise CalendarFeedError("Der Kalenderanbieter liefert ungültige Termindaten.") from error
                if any(str(event.get("UID", "")) == uid for event in calendar.walk("VEVENT")):
                    suffix = parsed.path[len(collection.path):]
                    return calendar, suffix, etag
    raise CalendarTransportError("Termin nicht gefunden oder vom Kalenderanbieter nicht freigegeben.", 404)


def register(m):
    class AppointmentActivity(HasWorkItems, m.CommunityOwned, m.Base):
        __tablename__ = "appointment_activities"
        id: Mapped[int] = mapped_column(primary_key=True)
        event_key: Mapped[str] = mapped_column(String(2048))
        calendar_key: Mapped[str] = mapped_column(String(64))
        title: Mapped[str] = mapped_column(String(240))
        start: Mapped[str] = mapped_column(String(80))
        end: Mapped[str] = mapped_column(String(80))
        description: Mapped[str] = mapped_column(Text, default="")
        created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))

    m.AppointmentActivity = AppointmentActivity
    m.AppointmentActivityInput = AppointmentActivityInput
    class CalendarConfiguration(m.Base):
        __tablename__ = "calendar_configurations"
        scope: Mapped[str] = mapped_column(String(80), primary_key=True)
        encrypted: Mapped[str] = mapped_column(Text)

    m.CalendarConfiguration = CalendarConfiguration
    class CalendarState(m.Base):
        __tablename__ = "calendar_sync_states"
        key: Mapped[str] = mapped_column(String(64), primary_key=True)
        encrypted: Mapped[str] = mapped_column(Text)

    m.CalendarState = CalendarState
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(m.SECRET_KEY.encode()).digest()))
    locks = {}
    locks_guard = threading.Lock()

    @contextmanager
    def calendar_state(db, calendar):
        key = calendar_key(calendar)
        with locks_guard:
            lock = locks.setdefault(key, threading.RLock())
        with lock:
            record = db.scalar(select(CalendarState).where(CalendarState.key == key).with_for_update()
                               .execution_options(populate_existing=True))
            if record is None:
                try:
                    with db.begin_nested():
                        record = CalendarState(key=key, encrypted=cipher.encrypt(json.dumps({
                            "events": {}, "resources": {}, "pending": {}, "synced_at": None,
                        }).encode()).decode())
                        db.add(record)
                        db.flush()
                except IntegrityError:
                    record = db.scalar(select(CalendarState).where(CalendarState.key == key).with_for_update()
                                       .execution_options(populate_existing=True))
            state = json.loads(cipher.decrypt(record.encrypted.encode()))
            yield state
            record.encrypted = cipher.encrypt(json.dumps(state).encode()).decode()
            db.commit()

    def cached_events(state, calendar, start, end):
        events = dict(state["events"])
        for uid, pending in state["pending"].items():
            events = {key: event for key, event in events.items() if key != f'{uid}:{event["start"]}'}
            if pending["kind"] == "delete":
                continue
            data = Calendar.from_ical(pending["content"])
            masters = {str(event.get("UID", "")): event for event in data.walk("VEVENT")
                       if "RECURRENCE-ID" not in event}
            for event in recurring_ical_events.of(data).between(start, end):
                if str(event.get("UID", "")) != uid or str(event.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                rule = masters.get(uid, event).get("RRULE")
                entry = event_details(calendar, event, rule)
                events[entry["id"].split(":", 1)[1]] = {**entry, "sync_pending": True}
        return [{**event, "id": f'{calendar["id"]}:{key}', "calendar_id": calendar["id"],
                 "calendar": calendar["name"]} for key, event in events.items()
                if instant(datetime.fromisoformat(event["end"])) > start
                and instant(datetime.fromisoformat(event["start"])) < end]

    def flush_pending(state, calendar):
        errors = []
        if not calendar["writable"]:
            return errors
        for uid, pending in list(state["pending"].items()):
            try:
                method = "DELETE" if pending["kind"] == "delete" else "PUT"
                content = pending["content"].encode() if pending.get("content") else None
                sent_versions = pending.setdefault("sent_versions", [])
                if content:
                    version = hashlib.sha256(Calendar.from_ical(content).to_ical()).hexdigest()
                    if version not in sent_versions:
                        sent_versions.append(version)
                try:
                    etag, suffix = pending.get("etag"), pending["suffix"]
                    if pending["kind"] != "create" and not etag:
                        remote, suffix, etag = event_resource(calendar, uid)
                        baseline = pending.get("baseline")
                        remote_version = hashlib.sha256(remote.to_ical()).hexdigest()
                        if not etag or not (
                            baseline and remote.to_ical() == Calendar.from_ical(baseline).to_ical()
                            or remote_version in sent_versions
                        ):
                            raise CalendarFeedError("Die Serverversion stimmt nicht mit der gespeicherten Version überein.")
                    if etag:
                        dav_request(calendar, method, content, suffix, etag)
                    else:
                        dav_request(calendar, method, content, suffix)
                except CalendarTransportError as error:
                    if error.status == 404 and method == "DELETE":
                        pass
                    elif error.status == 412 and method == "PUT":
                        remote, suffix, etag = event_resource(calendar, uid)
                        # A response may have been lost after the server accepted the write.
                        if remote.to_ical() != Calendar.from_ical(content).to_ical():
                            if not etag or hashlib.sha256(remote.to_ical()).hexdigest() not in sent_versions:
                                raise error
                            dav_request(calendar, method, content, suffix, etag)
                    else:
                        raise
                if pending["kind"] != "delete":
                    state["resources"][uid] = {"content": pending["content"], "suffix": pending["suffix"],
                                               "etag": None}
                    preview_start = datetime.now(timezone.utc) - timedelta(days=1)
                    for event in cached_events(state, calendar, preview_start, preview_start + timedelta(days=367)):
                        key = event["id"].split(":", 1)[1]
                        if key == f'{uid}:{event["start"]}':
                            event.pop("sync_pending", None)
                            state["events"][key] = event
                else:
                    state["resources"].pop(uid, None)
                del state["pending"][uid]
            except (CalendarFeedError, ValueError, TypeError, KeyError, OverflowError):
                errors.append(f'{calendar["name"]}: Änderungen warten auf Synchronisation; '
                              'Verbindung, Zugang oder Versionskonflikt prüfen.')
        return errors

    def synchronize(db, calendar, start, end):
        with calendar_state(db, calendar) as state:
            errors = flush_pending(state, calendar)
            try:
                remote = read_calendar(calendar, start, end)
                events = {
                    key: event for key, event in state["events"].items()
                    if instant(datetime.fromisoformat(event["end"])) <= start
                    or instant(datetime.fromisoformat(event["start"])) >= end
                }
                for index, event in enumerate(remote):
                    key = event.get("id", f'{calendar["id"]}:unknown-{index}').split(":", 1)[1]
                    events[key] = event
                state["events"] = events
                state["resources"].update(getattr(remote, "resources", {}))
                state["synced_at"] = datetime.now(timezone.utc).isoformat()
            except (CalendarFeedError, ValueError, TypeError, KeyError, OverflowError, ET.ParseError):
                errors.append(f'{calendar["name"]}: Synchronisation fehlgeschlagen. '
                              'Gespeicherte Termine werden angezeigt; CalDAV-Adresse und Zugang prüfen.')
            return cached_events(state, calendar, start, end), errors, state["synced_at"], len(state["pending"])

    def meeting_appointment_events(db, user, community_id, marker_only):
        community = db.get(m.CommunityRecord, community_id)
        data = m.community_data(community) if community else {}
        marker = data.get("meeting_appointment_marker", "").strip()
        category = data.get("meeting_appointment_category", "").strip().casefold()
        if marker_only and not marker and not category:
            return [], []
        cached = db.info.get("_meeting_appointment_events")
        if cached is None:
            now = datetime.now(timezone.utc)
            start = datetime.combine(now.date(), time.min, timezone.utc)
            end = start + timedelta(days=366)
            events, errors = {}, []
            for calendar in effective(db, user):
                entries, failures, _, _ = synchronize(db, calendar, start, end)
                errors.extend(failures)
                for entry in entries:
                    calendar_id, uid, _ = appointment_identity(entry["id"])
                    link_id = f"{calendar_id}:{uid}"
                    previous = events.get(link_id)
                    if previous is None or entry["start"] < previous["start"]:
                        events[link_id] = {**entry, "id": link_id}
            cached = (events, errors)
            db.info["_meeting_appointment_events"] = cached
        events, errors = cached
        selected = [
            event for event in events.values()
            if not marker_only
            or (marker and marker.casefold() in event["title"].casefold())
            or (category and category in {name.casefold() for name in event.get("categories", [])})
        ]
        return sorted(selected, key=lambda event: (event["start"], event["title"].casefold())), errors

    m.meeting_appointment_events = meeting_appointment_events

    def editable_resource(state, calendar, uid):
        pending = state["pending"].get(uid)
        if pending and pending["kind"] == "delete":
            raise HTTPException(404, "Termin wurde bereits lokal gelöscht.")
        if pending:
            return Calendar.from_ical(pending["content"]), pending["suffix"], pending.get("etag")
        try:
            data, suffix, etag = event_resource(calendar, uid)
            state["resources"][uid] = {"content": data.to_ical().decode(), "suffix": suffix, "etag": etag}
        except CalendarFeedError as error:
            resource = state["resources"].get(uid)
            if resource is None:
                status = 404 if getattr(error, "status", None) == 404 else 502
                raise HTTPException(status, str(error)) from error
            data, suffix, etag = Calendar.from_ical(resource["content"]), resource["suffix"], resource["etag"]
        return data, suffix, etag

    def queue(state, uid, kind, data, suffix, etag):
        previous = state["pending"].get(uid)
        baseline = (previous.get("baseline") or previous.get("content") if previous
                    else state["resources"].get(uid, {}).get("content"))
        if previous and previous["kind"] == "create":
            kind = "create" if kind != "delete" else "delete"
        state["pending"][uid] = {
            "kind": kind, "content": data.to_ical().decode() if data else None, "suffix": suffix, "etag": etag,
            "baseline": baseline,
            "sent_versions": previous.get("sent_versions", []) if previous else [],
        }
        state["events"] = {key: event for key, event in state["events"].items()
                           if key != f'{uid}:{event["start"]}'}

    def send_queued(db, calendar, uid):
        with calendar_state(db, calendar) as state:
            flush_pending(state, calendar)
            return uid in state["pending"]

    def retry_pending():
        with m.SessionLocal() as db:
            calendars = {}
            for record in db.scalars(select(CalendarConfiguration)).all():
                for calendar in json.loads(cipher.decrypt(record.encrypted.encode())):
                    if calendar["writable"]:
                        calendars[calendar_key(calendar)] = calendar
            keys = set(db.scalars(select(CalendarState.key)).all())
            for key, calendar in calendars.items():
                if key in keys:
                    with calendar_state(db, calendar) as state:
                        flush_pending(state, calendar)

    m.retry_pending_appointments = retry_pending

    def stored(db, scope):
        record = db.get(CalendarConfiguration, scope)
        return json.loads(cipher.decrypt(record.encrypted.encode())) if record else None

    def effective(db, user):
        personal = stored(db, str(user.id))
        return personal if personal is not None else stored(db, "system") or []

    def can_view_activity(db, user, record):
        return record.calendar_key in {calendar_key(calendar) for calendar in effective(db, user)}

    m.can_view_appointment_activity = can_view_activity

    def activity(db, calendar, event):
        if not event.get("id"):
            return None
        record = db.scalar(m.scoped_query(db, AppointmentActivity).where(
            AppointmentActivity.calendar_key == calendar_key(calendar),
            AppointmentActivity.event_key == event["id"].split(":", 1)[1],
        ))
        return record

    def remove_activity(db, calendar, uid):
        records = db.scalars(m.scoped_query(db, AppointmentActivity).where(
            AppointmentActivity.calendar_key == calendar_key(calendar),
        )).all()
        for record in records:
            if record.event_key == uid or record.event_key.startswith(f"{uid}:"):
                db.delete(record)

    def save_activity(db, user, calendar, event, body, previous_event=None):
        record = activity(db, calendar, previous_event or event)
        if record is None:
            record = AppointmentActivity(
                community_id=db.info["community_id"], calendar_key=calendar_key(calendar),
                event_key=event["id"].split(":", 1)[1],
            )
        record.title = event["title"]
        record.event_key = event["id"].split(":", 1)[1]
        record.start, record.end = event["start"], event["end"]
        record.description = event.get("description", "")
        m.set_work_item_links(db, user, record, body, "appointments")
        db.add(record)
        db.flush()
        m.apply_record_link_changes(db, user, record, "appointments", body.link_changes)
        m.record_audit(db, user, "update", "appointment", record.id, record.title)
        return record

    def public(calendars):
        return [{**{key: value for key, value in entry.items() if key != "password"},
                 "password_configured": bool(entry["password"])} for entry in calendars]

    def configuration(db, user, admin):
        own = stored(db, "system" if admin else str(user.id))
        calendars = own if own is not None else ([] if admin else effective(db, user))
        return {"inherit": not admin and own is None, "calendars": public(calendars)}

    def save(db, scope, calendars):
        record = db.get(CalendarConfiguration, scope)
        encrypted = cipher.encrypt(json.dumps(calendars).encode()).decode()
        if record:
            record.encrypted = encrypted
        else:
            db.add(CalendarConfiguration(scope=scope, encrypted=encrypted))
        db.commit()

    def check_admin(user, admin):
        if admin and user.role != "admin":
            raise HTTPException(403, "Nur Administratoren dürfen gemeinsame Kalender konfigurieren.")

    def credentials(db, scope, entry):
        value = entry.model_dump()
        old = next((entry for entry in stored(db, scope) or [] if entry["id"] == value["id"]), None)
        if not value["password"] and old and (old["url"], old["username"]) == (value["url"], value["username"]):
            value["password"] = old["password"]
        return value

    from . import appointment_routes
    appointment_routes.register_routes(m, SimpleNamespace(AppointmentActivity=AppointmentActivity, CalendarConfiguration=CalendarConfiguration, activity=activity, calendar_state=calendar_state, can_view_activity=can_view_activity, check_admin=check_admin, configuration=configuration, credentials=credentials, editable_resource=editable_resource, effective=effective, meeting_appointment_events=meeting_appointment_events, queue=queue, remove_activity=remove_activity, save=save, save_activity=save_activity, send_queued=send_queued, stored=stored, synchronize=synchronize))


async def sync_scheduler(m):
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(m.retry_pending_appointments)
        except Exception:
            logging.getLogger(__name__).exception("Calendar synchronization retry failed")
