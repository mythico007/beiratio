"""Calendar and appointment routes, split out of appointments.py."""

import copy
from datetime import date, datetime, time, timedelta, timezone

from fastapi import Depends, HTTPException, Query, Response
from icalendar import Calendar, Event
from sqlalchemy.orm import Session

from .calendar_events import (  # noqa: F401  (Re-Exporte für bestehende Aufrufer und Tests)
    AppointmentCreateInput, AppointmentInput, AppointmentMoveInput, AppointmentUpdateInput, RecurrenceInput, appointment_identity,
    event_categories, event_content, event_details, instant, local_value, occurrence_target, recurrence_marker,
    recurrence_rule, replace_event_fields, rule_summary, rule_values, shift_series, touch_event,
)
from .calendar_feed import CalendarFeedError


from .appointment_schemas import AppointmentActivityInput, AppointmentLinkInput, CalendarInput, ConfigurationInput
from .appointments import CalendarTransportError, calendar_key  # noqa: E402


def register_routes(m, h):
    from . import appointments as _apps
    AppointmentActivity = h.AppointmentActivity
    CalendarConfiguration = h.CalendarConfiguration
    activity = h.activity
    calendar_state = h.calendar_state
    can_view_activity = h.can_view_activity
    check_admin = h.check_admin
    configuration = h.configuration
    credentials = h.credentials
    editable_resource = h.editable_resource
    effective = h.effective
    meeting_appointment_events = h.meeting_appointment_events
    queue = h.queue
    remove_activity = h.remove_activity
    save = h.save
    save_activity = h.save_activity
    send_queued = h.send_queued
    stored = h.stored
    synchronize = h.synchronize

    @m.app.post("/api/settings/calendars/discover")
    def discover(body: CalendarInput, admin: bool = False,
                 db: Session = Depends(m.get_db), user=Depends(m.current_user)):
        check_admin(user, admin)
        try:
            return {"calendars": _apps.discover_calendars(credentials(db, "system" if admin else str(user.id), body))}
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
                    _apps.validate_calendar(value)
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
            _apps.event_resource(target, uid)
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
