"""CalDAV collection access with per-account overrides and encrypted credentials."""

import asyncio
import base64
import copy
import hashlib
import http.client
import json
import logging
import re
import threading
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from xml.sax.saxutils import escape
from urllib.parse import quote, urljoin
from xml.etree import ElementTree as ET

import recurring_ical_events
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException, Query, Response
from icalendar import Calendar, Event
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .calendar_events import (  # noqa: F401  (Re-Exporte für bestehende Aufrufer und Tests)
    AppointmentCreateInput, AppointmentInput, AppointmentMoveInput, AppointmentUpdateInput, RecurrenceInput, appointment_identity,
    event_categories, event_content, event_details, instant, local_value, occurrence_target, recurrence_marker,
    recurrence_rule, replace_event_fields, rule_summary, rule_values, shift_series, touch_event,
)
from .calendar_feed import CalendarFeedError, MAX_BYTES, PublicHTTPSConnection, validate_feed_url
from .work_item_links import HasWorkItems, WorkItemLinksInput


class CalendarTransportError(CalendarFeedError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class CalendarEvents(list):
    def __init__(self):
        super().__init__()
        self.resources = {}


class CalendarInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=1024)
    writable: bool = False
    color: str = Field(default="", max_length=9)

    @field_validator("color")
    @classmethod
    def normalize_color(cls, value):
        value = value.strip()
        if not value:
            return ""
        if not re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", value):
            raise ValueError("Die Kalenderfarbe muss als #RRGGBB angegeben werden.")
        return value[:7].lower()

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        try:
            parsed = validate_feed_url(value.strip(), allow_custom_port=True)
            if parsed.query:
                raise CalendarFeedError("Die CalDAV-Kalenderadresse darf keine Suchparameter enthalten.")
        except ValueError as error:
            raise ValueError(str(error)) from error
        return value.strip().rstrip("/") + "/"

    @field_validator("name", "username")
    @classmethod
    def trim(cls, value):
        if any(character in value for character in "\r\n"):
            raise ValueError("Zeilenumbrüche sind nicht erlaubt.")
        return value.strip()

    @model_validator(mode="after")
    def validate_credentials(self):
        if not self.name:
            raise ValueError("Bitte eine Kalenderbezeichnung angeben.")
        if ":" in self.username:
            raise ValueError("Der Benutzername darf keinen Doppelpunkt enthalten.")
        return self


class ConfigurationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inherit: bool = False
    calendars: list[CalendarInput] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_calendars(self):
        if len({calendar.id for calendar in self.calendars}) != len(self.calendars):
            raise ValueError("Doppelte Kalenderkennung.")
        if len({calendar.url for calendar in self.calendars}) != len(self.calendars):
            raise ValueError("Ein Kalender darf nur einmal angebunden werden.")
        if self.inherit and self.calendars:
            raise ValueError("Bei Übernahme der Admin-Konfiguration keine eigenen Kalender angeben.")
        return self


class AppointmentLinkInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=2048)
    calendar_id: str = Field(min_length=1, max_length=64)


class AppointmentActivityInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    event_key: str = Field(min_length=1, max_length=2048)
    calendar_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str = Field(min_length=1, max_length=240)
    start: str
    end: str
    description: str = Field(default="", max_length=20000)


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

    @m.app.post("/api/settings/calendars/discover")
    def discover(body: CalendarInput, admin: bool = False,
                 db: Session = Depends(m.get_db), user=Depends(m.current_user)):
        check_admin(user, admin)
        try:
            return {"calendars": discover_calendars(credentials(db, "system" if admin else str(user.id), body))}
        except CalendarFeedError as error:
            raise HTTPException(422, str(error)) from error

    @m.app.get("/api/settings/calendars")
    def get_settings(response: Response, admin: bool = False,
                     db: Session = Depends(m.get_db), user=Depends(m.current_user)):
        check_admin(user, admin)
        response.headers["Cache-Control"] = "no-store"
        return configuration(db, user, admin)

    @m.app.put("/api/settings/calendars")
    def put_settings(body: ConfigurationInput, admin: bool = False,
                     db: Session = Depends(m.get_db), user=Depends(m.current_user)):
        check_admin(user, admin)
        scope = "system" if admin else str(user.id)
        if body.inherit:
            if admin:
                raise HTTPException(422, "Admin-Kalender können keine persönliche Konfiguration übernehmen.")
            record = db.get(CalendarConfiguration, scope)
            if record:
                db.delete(record)
                db.commit()
        else:
            values = []
            for entry in body.calendars:
                value = credentials(db, scope, entry)
                try:
                    validate_calendar(value)
                except (CalendarFeedError, ValueError, TypeError, KeyError, OverflowError) as error:
                    raise HTTPException(422, f'{entry.name}: Kalenderprüfung fehlgeschlagen. {error}') from error
                values.append(value)
            save(db, scope, values)
        return configuration(db, user, admin)

    @m.app.post("/api/settings/calendars/copy")
    def copy_settings(db: Session = Depends(m.get_db), user=Depends(m.current_user)):
        save(db, str(user.id), stored(db, "system") or [])
        return configuration(db, user, False)

    @m.app.get("/api/appointments/meeting-options")
    def meeting_appointment_options(response: Response, db: Session = Depends(m.get_scoped_db),
                                    user=Depends(m.require_permission("appointments", "view"))):
        response.headers["Cache-Control"] = "no-store"
        result, errors = [], []
        for community in m.accessible_communities(db, user):
            events, failures = meeting_appointment_events(db, user, community.id, marker_only=True)
            errors.extend(failures)
            result.extend({key: event[key] for key in ("id", "title", "start", "end", "calendar")}
                          | {"community_id": community.id} for event in events)
        return {"events": result, "errors": list(dict.fromkeys(errors))}

    @m.app.get("/api/appointments")
    def list_appointments(response: Response, days: int = Query(default=90, ge=1, le=365),
                          limit: int | None = Query(default=None, ge=1, le=50),
                          calendar_ids: str | None = Query(default=None, max_length=650),
                          start: date | None = None, end: date | None = None,
                          db: Session = Depends(m.get_scoped_db),
                          user=Depends(m.require_permission("appointments", "view"))):
        response.headers["Cache-Control"] = "no-store"
        result = gather_events(db, user, days, calendar_ids, start, end)
        return {
            "events": result["entries"][:limit],
            "errors": result["errors"],
            "synced_at": min(result["sync_times"]) if result["sync_times"] and all(result["sync_times"]) else None,
            "pending_count": result["pending_count"],
            "calendars": [{"id": entry["id"], "name": entry["name"], "writable": bool(entry["writable"]),
                           "color": entry.get("color", "")} for entry in result["calendars"]],
            "write_calendar": next((entry["name"] for entry in result["calendars"] if entry["writable"]), None),
            "writable_calendar_ids": [entry["id"] for entry in result["calendars"] if entry["writable"]],
        }

    def gather_events(db, user, days, calendar_ids, start, end):
        now = datetime.now(timezone.utc)
        ranged = start is not None or end is not None
        if ranged:
            if start is None or end is None or end <= start or (end - start).days > 370:
                raise HTTPException(422, "Zeitraum: Beginn und Ende angeben (Ende nach Beginn, höchstens 370 Tage).")
            window_start = datetime.combine(start, time.min, timezone.utc)
            window_end = datetime.combine(end, time.min, timezone.utc)
        else:
            window_start = datetime.combine(now.date(), time.min, timezone.utc)
            window_end = now + timedelta(days=days)
        entries, errors, sync_times = [], [], []
        pending_count = 0
        calendars = effective(db, user)
        selected_ids = set(calendar_ids.split(",")) if calendar_ids is not None else None
        for calendar in calendars:
            if selected_ids is not None and calendar["id"] not in selected_ids:
                continue
            events, failures, synced_at, pending = synchronize(db, calendar, window_start, window_end)
            errors.extend(failures)
            sync_times.append(synced_at)
            pending_count += pending
            for entry in events:
                if not ranged and instant(datetime.fromisoformat(entry["end"])) <= now:
                    continue
                linked = activity(db, calendar, entry)
                entries.append({**entry, "work_item_ids": linked.work_item_ids if linked else [],
                                "activity_id": linked.id if linked else None})
        entries.sort(key=lambda entry: (entry["start"], entry["title"]))
        return {"entries": entries, "errors": errors, "sync_times": sync_times,
                "pending_count": pending_count, "calendars": calendars}

    @m.app.get("/api/appointments/export.ics")
    def export_appointments(start: date, end: date, calendar_ids: str | None = Query(default=None, max_length=650),
                            db: Session = Depends(m.get_scoped_db),
                            user=Depends(m.require_permission("appointments", "view"))):
        result = gather_events(db, user, 0, calendar_ids, start, end)
        export = Calendar()
        export.add("prodid", "-//Beiratio//Terminexport//DE")
        export.add("version", "2.0")
        export.add("x-wr-calname", f"Beiratio {start:%d.%m.%Y} – {end - timedelta(days=1):%d.%m.%Y}")
        for entry in result["entries"]:
            begins, finishes = datetime.fromisoformat(entry["start"]), datetime.fromisoformat(entry["end"])
            item = Event()
            item.add("uid", f'{entry["id"]}@beiratio')
            item.add("dtstamp", datetime.now(timezone.utc))
            item.add("summary", entry["title"])
            item.add("dtstart", begins.date() if entry["all_day"] else begins)
            item.add("dtend", finishes.date() if entry["all_day"] else finishes)
            if entry.get("location"):
                item.add("location", entry["location"])
            if entry.get("description"):
                item.add("description", entry["description"])
            if entry.get("categories"):
                item.add("categories", entry["categories"])
            item.add("x-beiratio-calendar", entry["calendar"])
            export.add_component(item)
        m.record_audit(db, user, "export", "appointment", 0, f"{start} – {end}")
        return Response(export.to_ical(), media_type="text/calendar; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="termine-{start}-{end}.ics"', "Cache-Control": "no-store"})

    @m.app.post("/api/appointments/move-calendar")
    def move_between_calendars(body: AppointmentMoveInput, db: Session = Depends(m.get_scoped_db),
                               user=Depends(m.require_permission("appointments", "edit"))):
        source_id, uid, _ = appointment_identity(body.event_id)
        calendars = effective(db, user)
        source = next((entry for entry in calendars if entry["id"] == source_id and entry["writable"]), None)
        target = next((entry for entry in calendars if entry["id"] == body.target_calendar_id and entry["writable"]), None)
        if source is None or target is None:
            raise HTTPException(404, "Quell- oder Zielkalender nicht gefunden oder schreibgeschützt.")
        if source["id"] == target["id"]:
            raise HTTPException(422, "Quell- und Zielkalender sind identisch.")
        try:
            event_resource(target, uid)
        except (CalendarTransportError, CalendarFeedError) as error:
            if getattr(error, "status", None) != 404:
                raise HTTPException(502, str(error)) from error
        else:
            raise HTTPException(409, "Im Zielkalender existiert bereits ein Termin mit dieser Kennung.")
        with calendar_state(db, source) as state:
            data, suffix, etag = editable_resource(state, source, uid)
        copied = Calendar.from_ical(data.to_ical())
        with calendar_state(db, target) as state:
            queue(state, uid, "create", copied, f"{uid}.ics", None)
        pending = send_queued(db, target, uid)
        with calendar_state(db, source) as state:
            queue(state, uid, "delete", None, suffix, etag)
        send_queued(db, source, uid)
        moved_key, source_key, target_key = f"{uid}:", calendar_key(source), calendar_key(target)
        for record in db.scalars(m.scoped_query(db, AppointmentActivity).where(AppointmentActivity.calendar_key == source_key)).all():
            if record.event_key == uid or record.event_key.startswith(moved_key):
                record.calendar_key = target_key
        m.record_audit(db, user, "update", "appointment", 0, f"{uid} → {target['name']}")
        db.commit()
        return {"uid": uid, "calendar": target["name"], "sync_pending": pending}

    @m.app.post("/api/appointments", status_code=201)
    def create_appointment(body: AppointmentCreateInput, db: Session = Depends(m.get_scoped_db),
                           user=Depends(m.require_permission("appointments", "create"))):
        writable = [entry for entry in effective(db, user) if entry["writable"]]
        calendar = next((entry for entry in writable if body.calendar_id in (None, entry["id"])), None)
        if calendar is None:
            if body.calendar_id and writable:
                raise HTTPException(422, "Der gewählte Kalender ist nicht vorhanden oder schreibgeschützt.")
            raise HTTPException(409, "Bitte zuerst einen Schreibkalender in den Kalender-Einstellungen festlegen.")
        uid, content = event_content(body)
        data = Calendar.from_ical(content)
        event = event_details(calendar, data.walk("VEVENT")[0], data.walk("VEVENT")[0].get("RRULE"))
        with calendar_state(db, calendar) as state:
            if body.work_item_ids or body.create_work_item or body.link_changes:
                save_activity(db, user, calendar, event, body)
            queue(state, uid, "create", data, f"{uid}.ics", None)
            m.record_audit(db, user, "create", "appointment", 0, body.title)
        pending = send_queued(db, calendar, uid)
        return {"uid": uid, "calendar": calendar["name"], "sync_pending": pending}

    @m.app.patch("/api/appointments/event")
    def update_appointment(body: AppointmentUpdateInput, db: Session = Depends(m.get_scoped_db),
                           user=Depends(m.require_permission("appointments", "edit"))):
        calendar_id, uid, occurrence = appointment_identity(body.event_id)
        calendar = next((entry for entry in effective(db, user)
                         if entry["id"] == calendar_id and entry["writable"]), None)
        if calendar is None:
            raise HTTPException(404, "Termin nicht gefunden oder Kalender ist schreibgeschützt.")
        if body.occurrence_only and (body.series_shift_minutes is not None or {"recurrence", "series_end_date"} & body.model_fields_set):
            raise HTTPException(422, "Einzeltermine können keine Serienregel erhalten.")
        with calendar_state(db, calendar) as state:
            calendar_data, suffix, etag = editable_resource(state, calendar, uid)
            events = [entry for entry in calendar_data.walk("VEVENT") if str(entry.get("UID", "")) == uid]
            if not events:
                raise HTTPException(404, "Termin nicht gefunden.")
            if body.occurrence_only:
                master, target, original = occurrence_target(
                    events, datetime.fromisoformat(occurrence).astimezone(timezone.utc))
                if target is None:
                    target = Event()
                    target.add("uid", uid)
                    target.add("dtstamp", datetime.now(timezone.utc))
                    target.add("recurrence-id", recurrence_marker(master, original))
                    if "CATEGORIES" in master:
                        target["CATEGORIES"] = copy.deepcopy(master["CATEGORIES"])
                    if "ATTENDEE" in master:
                        target["ATTENDEE"] = copy.deepcopy(master["ATTENDEE"])
                    for alarm in master.subcomponents:
                        if alarm.name == "VALARM":
                            target.add_component(copy.deepcopy(alarm))
                    calendar_data.add_component(target)
                replace_event_fields(target, body, master)
            elif body.series_shift_minutes is not None:
                target = next((entry for entry in events if "RECURRENCE-ID" not in entry and "RRULE" in entry), None)
                if target is None:
                    raise HTTPException(422, "Der Termin gehört zu keiner Serie.")
                shift_series(events, target, timedelta(minutes=body.series_shift_minutes))
            else:
                target = next((entry for entry in events if "RECURRENCE-ID" not in entry), events[0])
                replace_event_fields(target, body)
            if body.categories is not None:
                if "CATEGORIES" in target:
                    del target["CATEGORIES"]
                names = [name.strip()[:120] for name in body.categories if name.strip()]
                if names:
                    target.add("categories", names)
            if "recurrence" in body.model_fields_set:
                if "RRULE" in target:
                    del target["RRULE"]
                if body.recurrence is None:
                    for key in ("EXDATE", "RDATE"):
                        if key in target:
                            del target[key]
                else:
                    target.add("rrule", recurrence_rule(body, body.all_day))
                    if "EXDATE" in target:
                        del target["EXDATE"]
            elif "series_end_date" in body.model_fields_set:
                rule = target.get("RRULE")
                if rule is None:
                    raise HTTPException(422, "Der Termin gehört zu keiner Serie.")
                rule.pop("COUNT", None)
                rule.pop("UNTIL", None)
                if body.series_end_date is not None:
                    if body.series_end_date < body.start.date():
                        raise HTTPException(422, "Das Serienende darf nicht vor dem Serienbeginn liegen.")
                    until = (
                        body.series_end_date
                        if body.all_day
                        else datetime.combine(body.series_end_date, time.max, timezone.utc).replace(microsecond=0)
                    )
                    rule["UNTIL"] = [until]
            touch_event(target)
            calendar_data.add_missing_timezones()
            queue(state, uid, "update", calendar_data, suffix, etag)
            event = event_details(calendar, target, target.get("RRULE"))
            previous_event = {"id": body.event_id}
            if (body.work_item_ids is not None or body.create_work_item or body.link_changes
                    or activity(db, calendar, previous_event)):
                save_activity(db, user, calendar, event, body, previous_event)
            m.record_audit(db, user, "update", "appointment", 0, body.title)
        pending = send_queued(db, calendar, uid)
        return {"uid": uid, "calendar": calendar["name"], "sync_pending": pending}

    @m.app.delete("/api/appointments/event", status_code=204)
    def delete_appointment(event_id: str = Query(min_length=1, max_length=2048),
                           occurrence_only: bool = False,
                           db: Session = Depends(m.get_scoped_db),
                           user=Depends(m.require_permission("appointments", "delete"))):
        calendar_id, uid, occurrence = appointment_identity(event_id)
        calendar = next((entry for entry in effective(db, user)
                         if entry["id"] == calendar_id and entry["writable"]), None)
        if calendar is None:
            raise HTTPException(404, "Termin nicht gefunden oder Kalender ist schreibgeschützt.")
        if occurrence_only:
            with calendar_state(db, calendar) as state:
                calendar_data, suffix, etag = editable_resource(state, calendar, uid)
                events = [entry for entry in calendar_data.walk("VEVENT") if str(entry.get("UID", "")) == uid]
                master, override, original = occurrence_target(
                    events, datetime.fromisoformat(occurrence).astimezone(timezone.utc))
                excluded = recurrence_marker(master, original)
                remaining = [entry for entry in events if "RECURRENCE-ID" in entry and entry is not override]
                calendar_data.subcomponents = [entry for entry in calendar_data.subcomponents
                                               if entry.name != "VEVENT" or str(entry.get("UID", "")) != uid
                                               or entry in remaining or entry is master]
                master.add("exdate", excluded)
                touch_event(master)
                calendar_data.add_missing_timezones()
                activities = db.scalars(m.scoped_query(db, AppointmentActivity).where(
                    AppointmentActivity.calendar_key == calendar_key(calendar),
                    AppointmentActivity.event_key == f"{uid}:{occurrence}")).all()
                ids = {record.id for record in activities}
                if any(ids.intersection((meeting.linked_records or {}).get("appointments", []))
                       for meeting in db.scalars(m.scoped_query(db, m.Meeting))):
                    raise HTTPException(409, "Termin ist mit einem Besprechungspunkt verknüpft. Bitte zuerst die Verknüpfung entfernen.")
                queue(state, uid, "update", calendar_data, suffix, etag)
                m.record_audit(db, user, "delete", "appointment", 0, f"{uid} ({occurrence})")
            send_queued(db, calendar, uid)
            return
        with calendar_state(db, calendar) as state:
            calendar_data, suffix, etag = editable_resource(state, calendar, uid)
            components = calendar_data.walk("VEVENT")
            remaining = [entry for entry in components if str(entry.get("UID", "")) != uid]
            if len(remaining) == len(components):
                raise HTTPException(404, "Termin nicht gefunden.")
            activities = db.scalars(m.scoped_query(db, AppointmentActivity).where(
                AppointmentActivity.calendar_key == calendar_key(calendar))).all()
            activity_ids = {record.id for record in activities
                            if record.event_key == uid or record.event_key.startswith(f"{uid}:")}
            if any(activity_ids.intersection((meeting.linked_records or {}).get("appointments", []))
                   for meeting in db.scalars(m.scoped_query(db, m.Meeting))):
                raise HTTPException(409, "Termin ist mit einem Besprechungspunkt verknüpft. Bitte zuerst die Verknüpfung entfernen.")
            if remaining:
                calendar_data.subcomponents = [entry for entry in calendar_data.subcomponents
                                               if entry.name != "VEVENT" or str(entry.get("UID", "")) != uid]
                queue(state, uid, "update", calendar_data, suffix, etag)
            else:
                queue(state, uid, "delete", None, suffix, etag)
            remove_activity(db, calendar, uid)
            m.record_audit(db, user, "delete", "appointment", 0, uid)
        send_queued(db, calendar, uid)

    @m.app.patch("/api/appointments/links")
    def update_links(body: AppointmentLinkInput, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("appointments", "edit"))):
        calendar = next((entry for entry in effective(db, user) if entry["id"] == body.calendar_id), None)
        if calendar is None:
            raise HTTPException(404, "Kalender nicht gefunden")
        now = datetime.now(timezone.utc)
        events, _, _, _ = synchronize(db, calendar, now, now + timedelta(days=365))
        event = next((entry for entry in events if entry["id"] == body.event_id), None)
        if event is None:
            raise HTTPException(404, "Termin nicht gefunden")
        record = save_activity(db, user, calendar, event, body)
        db.commit()
        return {"work_item_ids": record.work_item_ids}

    @m.app.get("/api/appointments/activities/{record_id}")
    def get_activity(record_id: int, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("appointments", "view"))):
        record = m.scoped_record(db, AppointmentActivity, record_id)
        if record is None or not can_view_activity(db, user, record):
            raise HTTPException(404, "Terminzuordnung nicht gefunden")
        return {"id": record.id, **{key: getattr(record, key) for key in AppointmentActivityInput.model_fields
                if key not in {"create_work_item", "link_changes"}}}


async def sync_scheduler(m):
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(m.retry_pending_appointments)
        except Exception:
            logging.getLogger(__name__).exception("Calendar synchronization retry failed")
