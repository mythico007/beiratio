"""Reine Termin-Logik (Eingabemodelle, iCalendar-Aufbau, Serienregeln); ohne Netzwerkzugriff."""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from icalendar import Alarm, Calendar, Event, vCalAddress
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from .work_item_links import WorkItemLinksInput


class AttendeeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    name: str = Field(default="", max_length=120)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if any(character in value for character in '\r\n"'):
            raise ValueError("Der Name des Teilnehmers darf keine Zeilenumbrüche oder Anführungszeichen enthalten.")
        return value


class AppointmentInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=240)
    start: datetime
    end: datetime
    description: str = Field(default="", max_length=20000)
    location: str = Field(default="", max_length=500)
    reminder_minutes: int | None = Field(default=None, ge=0, le=525600)
    reminders_minutes: list[int] | None = Field(default=None, max_length=5)
    attendees: list[AttendeeInput] | None = Field(default=None, max_length=50)
    all_day: bool = False
    tzid: str | None = Field(default=None, max_length=64)

    @field_validator("reminders_minutes")
    @classmethod
    def check_reminders(cls, value):
        if value is None:
            return value
        if any(entry < 0 or entry > 525600 for entry in value):
            raise ValueError("Erinnerungen müssen zwischen 0 Minuten und einem Jahr vor Beginn liegen.")
        return sorted(set(value))

    @model_validator(mode="after")
    def validate_appointment(self):
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("Bitte einen Termintitel angeben.")
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Termine müssen eine Zeitzone enthalten.")
        if self.end <= self.start:
            raise ValueError("Das Ende muss nach dem Beginn liegen.")
        if self.tzid:
            try:
                ZoneInfo(self.tzid)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("Unbekannte Zeitzone.")
        self.start = self.start.astimezone(timezone.utc)
        self.end = self.end.astimezone(timezone.utc)
        return self


WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class RecurrenceInput(BaseModel):
    recurrence: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    recurrence_interval: int = Field(default=1, ge=1, le=99)
    recurrence_until: date | None = None
    recurrence_count: int | None = Field(default=None, ge=2, le=999)
    recurrence_weekdays: list[Literal["MO", "TU", "WE", "TH", "FR", "SA", "SU"]] = Field(default_factory=list, max_length=7)
    recurrence_position: Literal[1, 2, 3, 4, -1] | None = None

    @model_validator(mode="after")
    def validate_recurrence(self):
        if self.recurrence is None:
            return self
        if self.recurrence_until is not None and self.recurrence_count is not None:
            raise ValueError("Serienende: entweder Datum oder Anzahl angeben.")
        if self.recurrence_until is not None and self.recurrence_until < self.start.date():
            raise ValueError("Das Serienende darf nicht vor dem Serienbeginn liegen.")
        self.recurrence_weekdays = [day for day in WEEKDAYS if day in self.recurrence_weekdays]
        if self.recurrence_position is not None:
            if self.recurrence != "monthly" or len(self.recurrence_weekdays) != 1:
                raise ValueError("Eine Wochentagsposition erfordert eine monatliche Wiederholung mit genau einem Wochentag.")
        elif self.recurrence_weekdays and self.recurrence != "weekly":
            raise ValueError("Wochentage sind nur bei wöchentlicher Wiederholung möglich.")
        return self


class AppointmentCreateInput(AppointmentInput, RecurrenceInput):
    categories: list[str] = Field(default_factory=list, max_length=10)
    calendar_id: str | None = Field(default=None, max_length=64)


class AppointmentMoveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=2048)
    target_calendar_id: str = Field(min_length=1, max_length=64)


class AppointmentUpdateInput(AppointmentInput, RecurrenceInput):
    event_id: str = Field(min_length=1, max_length=2048)
    series_end_date: date | None = None
    occurrence_only: bool = False
    series_shift_minutes: int | None = Field(default=None, ge=-525600, le=525600)
    categories: list[str] | None = Field(default=None, max_length=10)


def recurrence_rule(body, start_is_date):
    rule = {"freq": body.recurrence, "interval": body.recurrence_interval}
    if body.recurrence_position is not None:
        rule["byday"] = f"{body.recurrence_position}{body.recurrence_weekdays[0]}"
    elif body.recurrence_weekdays:
        rule["byday"] = body.recurrence_weekdays
    if body.recurrence_count:
        rule["count"] = body.recurrence_count
    elif body.recurrence_until:
        rule["until"] = (
            body.recurrence_until if start_is_date
            else datetime.combine(body.recurrence_until, time.max, timezone.utc).replace(microsecond=0)
        )
    return rule


def local_value(body, value):
    if body.all_day:
        return value.date()
    if body.tzid:
        return value.astimezone(ZoneInfo(body.tzid))
    return value


def instant(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return datetime.combine(value, time.min, timezone.utc)


def event_categories(event):
    raw = event.get("CATEGORIES")
    groups = raw if isinstance(raw, list) else [raw] if raw is not None else []
    names = []
    for group in groups:
        for name in getattr(group, "cats", None) or str(group).split(","):
            if str(name).strip():
                names.append(str(name).strip())
    return names


def rule_values(rule, key):
    value = rule.get(key) if rule else None
    return [] if value is None else list(value) if isinstance(value, (list, tuple)) else [value]


def rule_summary(rule):
    if not rule:
        return None
    freq = str(rule_values(rule, "FREQ")[0]).lower()
    days = [str(value) for value in rule_values(rule, "BYDAY")]
    position = None
    if freq == "monthly" and len(days) == 1 and days[0][:-2].lstrip("+-"):
        position = int(days[0][:-2])
        days = [days[0][-2:]]
    return {"freq": freq, "interval": int((rule_values(rule, "INTERVAL") or [1])[0]),
            "weekdays": [day[-2:] for day in days], "position": position}


def reminder_list(body):
    """Gewünschte Erinnerungen in Minuten vor Beginn; None bedeutet „unverändert“."""
    fields = body.model_fields_set
    if "reminders_minutes" in fields and body.reminders_minutes is not None:
        return list(body.reminders_minutes)
    if "reminder_minutes" in fields:
        return [] if body.reminder_minutes is None else [body.reminder_minutes]
    return None


def set_alarms(event, title, minutes_list):
    for alarm in list(event.subcomponents):
        if alarm.name == "VALARM":
            event.subcomponents.remove(alarm)
    for minutes in minutes_list:
        alarm = Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", title)
        alarm.add("trigger", -timedelta(minutes=minutes))
        event.add_component(alarm)


def reminder_offsets(event, begins_at, ends_at):
    offsets = set()
    for alarm in event.walk("VALARM"):
        trigger = alarm.decoded("TRIGGER", None)
        if isinstance(trigger, timedelta):
            anchor = ends_at if str(alarm["TRIGGER"].params.get("RELATED", "START")) == "END" else begins_at
            minutes = (begins_at - (anchor + trigger)).total_seconds() / 60
        elif isinstance(trigger, datetime):
            minutes = (begins_at - instant(trigger)).total_seconds() / 60
        else:
            continue
        if minutes >= 0:
            offsets.add(int(round(minutes)))
    return sorted(offsets)


def event_attendees(event):
    raw = event.get("ATTENDEE")
    items = raw if isinstance(raw, list) else [raw] if raw is not None else []
    result = []
    for item in items:
        address = str(item)
        email = address[7:] if address.lower().startswith("mailto:") else address
        params = getattr(item, "params", {})
        result.append({"email": email, "name": str(params.get("CN", "")), "partstat": str(params.get("PARTSTAT", ""))})
    return result


def set_attendees(event, attendees):
    """Schreibt ATTENDEE-Einträge ohne ORGANIZER; es werden dadurch keine Einladungen versendet."""
    known = {entry["email"].lower(): entry["partstat"] for entry in event_attendees(event)}
    if "ATTENDEE" in event:
        del event["ATTENDEE"]
    for attendee in attendees:
        address = vCalAddress(f"mailto:{attendee.email}")
        if attendee.name:
            address.params["CN"] = attendee.name
        address.params["ROLE"] = "REQ-PARTICIPANT"
        address.params["PARTSTAT"] = known.get(str(attendee.email).lower()) or "NEEDS-ACTION"
        event.add("attendee", address, encode=0)


def event_details(config, event, series_rule=None):
    begins = event.decoded("DTSTART")
    finishes = event.decoded("DTEND", begins)
    begins_at = instant(begins).replace(microsecond=0)
    ends_at = instant(finishes).replace(microsecond=0)
    reminders = []
    for alarm in event.walk("VALARM"):
        trigger = alarm.decoded("TRIGGER", None)
        if isinstance(trigger, timedelta):
            anchor = ends_at if str(alarm["TRIGGER"].params.get("RELATED", "START")) == "END" else begins_at
            trigger = anchor + trigger
        if isinstance(trigger, datetime):
            reminders.append(instant(trigger).isoformat())
    return {
        "id": f'{config["id"]}:{event.get("UID", "")}:{begins_at.isoformat()}',
        "calendar": config["name"], "calendar_id": config["id"], "title": str(event.get("SUMMARY", "Termin")),
        "start": begins_at.isoformat(), "end": ends_at.isoformat(), "all_day": not isinstance(begins, datetime),
        "description": str(event.get("DESCRIPTION", "")), "location": str(event.get("LOCATION", "")),
        "categories": event_categories(event), "attendees": event_attendees(event),
        "reminders": reminders, "reminder_offsets": reminder_offsets(event, begins_at, ends_at),
        "is_recurring": series_rule is not None,
        "series_end_date": str(rule_values(series_rule, "UNTIL")[0])[:10] if rule_values(series_rule, "UNTIL") else None,
        "series_count": int(rule_values(series_rule, "COUNT")[0]) if rule_values(series_rule, "COUNT") else None,
        "recurrence_rule": rule_summary(series_rule),
    }


def event_content(body):
    uid = str(uuid.uuid4())
    calendar = Calendar()
    calendar.add("prodid", "-//Beiratio//Termine//DE")
    calendar.add("version", "2.0")
    event = Event()
    for key, value in (
        ("uid", uid), ("dtstamp", datetime.now(timezone.utc)),
        ("dtstart", local_value(body, body.start)), ("dtend", local_value(body, body.end)),
        ("summary", body.title), ("description", body.description),
        ("location", body.location),
    ):
        event.add(key, value)
    if getattr(body, "categories", None):
        event.add("categories", [name.strip()[:120] for name in body.categories if name.strip()])
    if getattr(body, "recurrence", None):
        event.add("rrule", recurrence_rule(body, body.all_day))
    reminders = reminder_list(body)
    if reminders:
        set_alarms(event, body.title, reminders)
    if getattr(body, "attendees", None):
        set_attendees(event, body.attendees)
    calendar.add_component(event)
    calendar.add_missing_timezones()
    return uid, calendar.to_ical()


def appointment_identity(event_id):
    calendar_id, separator, identity = event_id.partition(":")
    if not separator or not calendar_id:
        raise HTTPException(422, "Ungültige Terminkennung.")
    for index in range(len(identity) - 1, -1, -1):
        if identity[index] != ":":
            continue
        uid, starts_at = identity[:index], identity[index + 1:]
        try:
            datetime.fromisoformat(starts_at)
        except ValueError:
            continue
        if uid:
            return calendar_id, uid, starts_at
    raise HTTPException(422, "Ungültige Terminkennung.")


def occurrence_target(events, moment):
    master = next((entry for entry in events if "RECURRENCE-ID" not in entry), None)
    if master is None or "RRULE" not in master:
        raise HTTPException(422, "Der Termin gehört zu keiner Serie.")
    override = next((entry for entry in events if "RECURRENCE-ID" in entry and (
        instant(entry.decoded("RECURRENCE-ID")) == moment or instant(entry.decoded("DTSTART")) == moment)), None)
    original = instant(override.decoded("RECURRENCE-ID")) if override is not None else moment
    return master, override, original


def recurrence_marker(master, moment):
    begins = master.decoded("DTSTART")
    if not isinstance(begins, datetime):
        return moment.date()
    if begins.tzinfo is None:
        return moment.replace(tzinfo=None)
    return moment.astimezone(begins.tzinfo)


def touch_event(event):
    """Erhöht SEQUENCE und setzt DTSTAMP als gültigen iCalendar-Wert (UTC)."""
    sequence = int(event.get("SEQUENCE", 0)) + 1
    for key in ("SEQUENCE", "DTSTAMP"):
        if key in event:
            del event[key]
    event.add("sequence", sequence)
    event.add("dtstamp", datetime.now(timezone.utc))


def shift_series(events, master, shift):
    """Verschiebt eine ganze Serie (Beginn, Ende, Serienende, Ausnahmen und geänderte Einzeltermine)."""
    def moved(component, keys):
        for key in keys:
            if key in component:
                value = component.decoded(key)
                del component[key]
                component.add(key, value + shift)

    moved(master, ("DTSTART", "DTEND"))
    rule = master.get("RRULE")
    until = rule_values(rule, "UNTIL")
    if until:
        rule["UNTIL"] = [until[0] + shift]
    if "EXDATE" in master:
        raw = master["EXDATE"]
        values = [entry.dt for group in (raw if isinstance(raw, list) else [raw]) for entry in group.dts]
        del master["EXDATE"]
        for value in values:
            master.add("exdate", value + shift)
    for override in events:
        if override is not master and "RECURRENCE-ID" in override:
            moved(override, ("RECURRENCE-ID", "DTSTART", "DTEND"))


def replace_event_fields(event, body, reference=None):
    existing_tz = None
    source = event if "DTSTART" in event else reference
    if source is not None and "DTSTART" in source and not body.all_day and not body.tzid:
        start = source.decoded("DTSTART")
        offset = start.tzinfo if isinstance(start, datetime) else None
        if offset is not None and getattr(offset, "key", None):
            existing_tz = offset.key
    if existing_tz:
        body = body.model_copy(update={"tzid": existing_tz})
    for key in ("SUMMARY", "DTSTART", "DTEND", "DESCRIPTION", "LOCATION"):
        if key in event:
            del event[key]
    for key, value in (
        ("summary", body.title), ("dtstart", local_value(body, body.start)),
        ("dtend", local_value(body, body.end)),
        ("description", body.description), ("location", body.location),
    ):
        event.add(key, value)
    reminders = reminder_list(body)
    if reminders is not None:
        set_alarms(event, body.title, reminders)
    if getattr(body, "attendees", None) is not None:
        set_attendees(event, body.attendees)
