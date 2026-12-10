from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import pytest
import recurring_ical_events
from icalendar import Calendar

from app import appointments, main
from app.calendar_feed import CalendarFeedError
from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights

validate_calendar = appointments.validate_calendar


def connection(id="shared", **values):
    return {"id": id, "name": id, "url": f"https://calendar.example.com/{id}/",
            "username": "calendar-user", "password": "calendar-test-password", "writable": True, **values}


@pytest.fixture(autouse=True)
def clear_calendar_settings(monkeypatch):
    monkeypatch.setattr(appointments, "validate_calendar", lambda config: None)
    yield
    with main.SessionLocal() as db:
        db.query(main.CalendarConfiguration).delete()
        db.query(main.CalendarState).delete()
        db.commit()


def settings(client, headers, calendars, admin=False):
    response = client.put(f"/api/settings/calendars?admin={str(admin).lower()}", headers=headers,
                          json={"calendars": calendars})
    assert response.status_code == 200, response.text
    return response.json()


def test_system_settings_inheritance_copy_override_and_secret_binding(multiweg):
    client, admin, scopes, _, board, user_id = multiweg
    first = scopes[0]
    assert client.get("/api/settings/calendars").status_code == 401
    assert client.get("/api/settings/calendars?admin=true", headers=board).status_code == 403
    assert client.put("/api/settings/calendars?admin=true", headers=board, json={"calendars": []}).status_code == 403
    shared = connection()
    public = settings(client, admin, [shared], admin=True)
    assert "password" not in public["calendars"][0]
    assert public["calendars"][0]["password_configured"]
    with main.SessionLocal() as db:
        encrypted = db.get(main.CalendarConfiguration, "system").encrypted
        assert shared["password"] not in encrypted
        assert shared["username"] not in encrypted
    inherited = client.get("/api/settings/calendars", headers=board)
    assert inherited.headers["cache-control"] == "no-store"
    assert inherited.json()["inherit"]
    assert inherited.json()["calendars"] == public["calendars"]
    copied = client.post("/api/settings/calendars/copy", headers=board)
    assert copied.status_code == 200
    assert not copied.json()["inherit"]
    settings(client, admin, [connection("new")], admin=True)
    assert client.get("/api/settings/calendars", headers=board).json()["calendars"][0]["id"] == "shared"
    assert client.get("/api/settings/calendars", headers={**board, "X-Community-ID": scopes[1]["X-Community-ID"]}).json() == copied.json()
    retained = settings(client, board, [{**shared, "password": ""}])
    assert retained["calendars"][0]["password_configured"]
    rebound = settings(client, board, [{**shared, "url": "https://other.example.com/calendar/", "password": ""}])
    assert not rebound["calendars"][0]["password_configured"]
    assert client.put("/api/settings/calendars", headers=board, json={"inherit": True}).json()["inherit"]
    assert client.get("/api/settings/calendars", headers=board).json()["calendars"][0]["id"] == "new"
    assert client.delete(f"/api/users/{user_id}", headers=admin).status_code == 204
    with main.SessionLocal() as db:
        assert db.get(main.CalendarConfiguration, str(user_id)) is None


@pytest.mark.parametrize("calendars", [
    [connection(), connection(writable=False)],
    [connection(url="http://calendar.example.com/")],
    [connection(url="https://user:password@calendar.example.com/")],
    [connection(url="https://calendar.example.com:0/")],
    [connection(url="https://calendar.example.com/path?token=secret")],
    [connection(color="rot")],
])
def test_reject_invalid_configuration(multiweg, calendars):
    client, admin, *_ = multiweg
    assert client.put("/api/settings/calendars?admin=true", headers=admin,
                      json={"calendars": calendars}).status_code == 422


def test_caldav_read_recurring_cancelled_and_reminders(monkeypatch):
    start = datetime(2026, 11, 4, tzinfo=timezone.utc)
    body = appointments.AppointmentInput(title="Besichtigung", start=start + timedelta(hours=9),
                                        end=start + timedelta(hours=10), reminder_minutes=15,
                                        description="Vor Ort", location="Haus")
    uid, content = appointments.event_content(body)
    calendar = Calendar.from_ical(content)
    calendar.walk("VEVENT")[0].add("rrule", {"freq": "daily", "count": 3})
    xml = ('<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
           '<d:response><d:propstat><d:prop><c:calendar-data>'
           + escape(calendar.to_ical().decode()) +
           '</c:calendar-data></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>').encode()
    calls = []
    def request(config, method, data, suffix=""):
        calls.append((method, data))
        return xml
    monkeypatch.setattr(appointments, "dav_request", request)
    events = appointments.read_calendar(connection(), start, start + timedelta(days=4))
    assert len(events) == 3
    assert events[0]["title"] == "Besichtigung"
    assert events[0]["is_recurring"]
    assert events[0]["series_count"] == 3
    assert events[0]["reminders"] == ["2026-11-04T08:45:00+00:00"]
    assert events[2]["start"] == "2026-11-06T09:00:00+00:00"
    assert events[0]["location"] == "Haus"
    assert events[0]["calendar_id"] == "shared"
    assert calls[0][0] == "REPORT"
    assert b'start="20261104T000000Z"' in calls[0][1]
    original = calendar.to_ical()
    calendar.walk("VEVENT")[0].add("status", "CANCELLED")
    monkeypatch.setattr(appointments, "dav_request", lambda *args: xml.replace(
        escape(original.decode()).encode(), escape(calendar.to_ical().decode()).encode()))
    assert appointments.read_calendar(connection(), start, start + timedelta(days=4)) == []
    malformed = b'<!DOCTYPE x [<!ENTITY x "x">]><x/>'
    monkeypatch.setattr(appointments, "dav_request", lambda *args: malformed)
    with pytest.raises(CalendarFeedError):
        appointments.read_calendar(connection(), start, start + timedelta(days=4))


def test_sync_partial_failure_write_target_alarm_and_permissions(multiweg, monkeypatch):
    client, admin, scopes, _, board, _ = multiweg
    first = scopes[0]
    settings(client, admin, [connection("read", writable=False), connection("write")], admin=True)
    calls = []
    def read(config, start, end):
        calls.append(config["id"])
        if config["id"] == "read":
            raise CalendarFeedError("Unavailable")
        return [{"start": start.isoformat(), "end": end.isoformat(), "title": "Shared"}]
    monkeypatch.setattr(appointments, "read_calendar", read)
    synced = client.get("/api/appointments", headers=first)
    assert synced.status_code == 200
    assert calls == ["read", "write"]
    assert len(synced.json()["errors"]) == 1
    assert synced.json()["write_calendar"] == "write"
    assert synced.json()["events"][0]["title"] == "Shared"
    puts = []
    monkeypatch.setattr(appointments, "dav_request", lambda *args: puts.append(args))
    body = {"title": "Termin", "start": "2026-11-05T09:00:00+01:00", "end": "2026-11-05T10:00:00+01:00",
            "reminder_minutes": 60}
    created = client.post("/api/appointments", headers=first, json=body)
    assert created.status_code == 201, created.text
    config, method, content, suffix = puts[0]
    assert config["id"] == "write" and method == "PUT" and suffix.endswith(".ics")
    event = Calendar.from_ical(content).walk("VEVENT")[0]
    assert event.decoded("DTSTART").hour == 8
    assert event.walk("VALARM")[0].decoded("TRIGGER") == -timedelta(hours=1)
    settings(client, board, [connection("personal")])
    assert client.post("/api/appointments", headers={**board, "X-Community-ID": first["X-Community-ID"]}, json=body).status_code == 201
    assert puts[-1][0]["id"] == "personal"
    settings(client, board, [])
    assert client.post("/api/appointments", headers={**board, "X-Community-ID": first["X-Community-ID"]}, json=body).status_code == 409
    assert client.post("/api/appointments", headers=first, json={**body, "end": body["start"]}).status_code == 422
    previous = set_rights({"appointments": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        board_scope = {**board, "X-Community-ID": first["X-Community-ID"]}
        assert client.get("/api/appointments", headers=board_scope).status_code == 403
        assert client.post("/api/appointments", headers=board_scope, json=body).status_code == 403
    finally:
        restore_rights(previous)


def test_appointment_activity_links_scope_private_calendars_and_failed_write(multiweg, monkeypatch):
    client, admin, scopes, _, board, _ = multiweg
    first, second, _ = scopes
    board_scope = {**board, "X-Community-ID": first["X-Community-ID"]}
    settings(client, admin, [connection()], admin=True)
    item = client.post("/api/items", headers=first, json={"title": "Besichtigung", "category": "Test"}).json()
    now = datetime.now(timezone.utc) + timedelta(days=1)
    event = {"id": f"shared:uid:{now.isoformat()}", "calendar_id": "shared", "title": "Besichtigung",
             "start": now.isoformat(), "end": (now + timedelta(hours=1)).isoformat(), "description": "Dach prüfen"}
    monkeypatch.setattr(appointments, "read_calendar", lambda *args: [event])
    links = {"calendar_id": "shared", "event_id": event["id"], "work_item_ids": [item["id"]]}
    assert client.patch("/api/appointments/links", headers=second, json=links).status_code == 400
    response = client.patch("/api/appointments/links", headers=first, json=links)
    assert response.status_code == 200, response.text
    assert client.get("/api/appointments", headers=first).json()["events"][0]["work_item_ids"] == [item["id"]]
    assert client.get("/api/appointments", headers=second).json()["events"][0]["work_item_ids"] == []
    assert client.delete(f"/api/items/{item['id']}", headers=first).status_code == 409
    endpoint = f"/api/items/{item['id']}/activities"
    activities = client.get(endpoint, headers=board_scope).json()
    assert activities[0]["area"] == "appointments"
    activity_id = activities[0]["id"]
    assert client.get(f"/api/record-links/appointments/{activity_id}", headers=board_scope).json()[0]["id"] == item["id"]
    assert client.put(f"/api/record-links/appointments/{activity_id}", headers=first, json={
        "link_changes": [{"area": "items", "id": item["id"], "linked": False}],
    }).status_code == 200
    assert client.get(f"/api/record-links/items/{item['id']}", headers=first).json() == []
    assert client.put(f"/api/record-links/appointments/{activity_id}", headers=first, json={
        "link_changes": [{"area": "items", "id": item["id"], "linked": True}],
    }).status_code == 200
    settings(client, board, [connection("private")])
    assert client.get(endpoint, headers=board_scope).json() == []
    assert client.get(f"/api/record-links/items/{item['id']}", headers=board_scope).json() == []
    assert client.get(f"/api/record-links/appointments/{activity_id}", headers=board_scope).status_code == 404
    assert client.get(f"/api/history/appointments/{activity_id}", headers=board_scope).json()["revisions"] == []
    assert client.patch("/api/appointments/links", headers=board_scope, json=links).status_code == 404
    cleared = client.patch("/api/appointments/links", headers=first, json={**links, "work_item_ids": []})
    assert cleared.status_code == 200, cleared.text
    assert client.delete(f"/api/items/{item['id']}", headers=first).status_code == 204
    before = client.get("/api/items", headers=first).json()
    def fail(*args):
        raise CalendarFeedError("Unavailable")
    monkeypatch.setattr(appointments, "dav_request", fail)
    response = client.post("/api/appointments", headers=first, json={
        "title": "Offline speichern", "start": now.isoformat(), "end": event["end"], "create_work_item": True,
    })
    assert response.status_code == 201
    assert response.json()["sync_pending"]
    items = client.get("/api/items", headers=first).json()
    assert len(items) == len(before) + 1
    offline = next(entry for entry in client.get("/api/appointments", headers=first).json()["events"]
                   if entry["title"] == "Offline speichern")
    assert offline["sync_pending"]
    assert offline["work_item_ids"] == [next(item["id"] for item in items if item["title"] == "Offline speichern")]


def test_transport_uses_report_and_conditional_put_without_redirecting(monkeypatch):
    requests = []
    responses = [(207, b"<xml/>"), (201, b""), (204, b""), (204, b""), (302, b""), (401, b"")]

    class Connection:
        def __init__(self, host, timeout):
            assert host == "calendar.example.com"

        def request(self, method, target, body, headers):
            requests.append((method, target, body, headers))

        def getresponse(self):
            status, body = responses.pop(0)
            class Response:
                def read(self, limit):
                    return body
            response = Response()
            response.status = status
            return response

        def close(self):
            pass

    monkeypatch.setattr(appointments, "PublicHTTPSConnection", Connection)
    assert appointments.dav_request(connection(), "REPORT", b"query") == b"<xml/>"
    assert requests[0][0:3] == ("REPORT", "/shared/", b"query")
    assert requests[0][3]["Depth"] == "1"
    assert requests[0][3]["Authorization"].startswith("Basic ")
    appointments.dav_request(connection(), "PUT", b"event", "uid.ics")
    assert requests[1][1] == "/shared/uid.ics"
    assert requests[1][3]["If-None-Match"] == "*"
    assert "Depth" not in requests[1][3]
    appointments.dav_request(connection(), "PUT", b"updated event", "uid.ics", '"v1"')
    assert requests[2][3]["If-Match"] == '"v1"' and "If-None-Match" not in requests[2][3]
    appointments.dav_request(connection(), "DELETE", None, "uid.ics", '"v1"')
    assert requests[3][0:3] == ("DELETE", "/shared/uid.ics", None)
    assert requests[3][3]["If-Match"] == '"v1"'
    for _ in range(2):
        with pytest.raises(CalendarFeedError):
            appointments.dav_request(connection(), "REPORT", b"query")


def test_update_and_delete_calendar_event_preserve_calendar_data(multiweg, monkeypatch):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    starts = datetime.now(timezone.utc) - timedelta(days=2)
    original = appointments.AppointmentInput(
        title="Vorher", start=starts, end=starts + timedelta(hours=1),
    )
    uid, content = appointments.event_content(original)
    calendar = Calendar.from_ical(content)
    calendar.walk("VEVENT")[0].add("rrule", {"freq": "daily", "count": 10})
    selected_occurrence = starts + timedelta(days=3)
    event_id = f"shared:{uid}:{selected_occurrence.isoformat()}"
    monkeypatch.setattr(appointments, "event_resource", lambda *args: (calendar, f"{uid}.ics", '"v1"'))
    calls = []
    monkeypatch.setattr(appointments, "dav_request", lambda *args: calls.append(args))
    changed_start = selected_occurrence
    series_end = changed_start.date() + timedelta(days=30)
    response = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": event_id, "title": "Nachher", "start": changed_start.isoformat(),
        "end": (changed_start + timedelta(hours=1)).isoformat(), "description": "Aktualisiert",
        "location": "Eingang", "reminder_minutes": 15, "series_end_date": series_end.isoformat(),
    })
    assert response.status_code == 200, response.text
    config, method, updated_content, suffix, etag = calls.pop()
    assert config["id"] == "shared" and method == "PUT" and suffix == f"{uid}.ics" and etag == '"v1"'
    updated = Calendar.from_ical(updated_content).walk("VEVENT")[0]
    assert updated["SUMMARY"] == "Nachher"
    assert "COUNT" not in updated["RRULE"]
    assert updated["RRULE"]["UNTIL"][0].date() == series_end
    assert updated["LOCATION"] == "Eingang"
    assert updated.walk("VALARM")[0].decoded("TRIGGER") == -timedelta(minutes=15)
    response = client.delete("/api/appointments/event", headers=scopes[0], params={"event_id": event_id})
    assert response.status_code == 204
    assert calls[-1][1] == "DELETE" and calls[-1][-1] == '"v1"'


def test_series_keeps_local_time_across_dst_and_supports_weekday_rules():
    start = datetime(2026, 3, 23, 8, tzinfo=timezone.utc)  # Montag, 09:00 in Berlin (CET)
    body = appointments.AppointmentCreateInput(
        title="Jour fixe", start=start, end=start + timedelta(hours=1), tzid="Europe/Berlin",
        recurrence="weekly", recurrence_weekdays=["WE", "MO"], recurrence_count=6,
    )
    _, content = appointments.event_content(body)
    assert "DTSTART;TZID=Europe/Berlin:20260323T090000" in content.decode()
    assert "BEGIN:VTIMEZONE" in content.decode()
    calendar = Calendar.from_ical(content)
    assert calendar.walk("VEVENT")[0]["RRULE"]["BYDAY"] == ["MO", "WE"]
    occurrences = recurring_ical_events.of(calendar).between(
        datetime(2026, 3, 1, tzinfo=timezone.utc), datetime(2026, 5, 1, tzinfo=timezone.utc))
    assert len(occurrences) == 6
    assert {item.decoded("DTSTART").astimezone(ZoneInfo("Europe/Berlin")).hour for item in occurrences} == {9}
    monthly = appointments.AppointmentCreateInput(
        title="Zweiter Dienstag", start=start, end=start + timedelta(hours=1),
        recurrence="monthly", recurrence_weekdays=["TU"], recurrence_position=2,
    )
    rule = Calendar.from_ical(appointments.event_content(monthly)[1]).walk("VEVENT")[0]["RRULE"]
    assert rule["BYDAY"] == ["2TU"]
    assert appointments.rule_summary(rule) == {"freq": "monthly", "interval": 1, "weekdays": ["TU"], "position": 2}
    with pytest.raises(ValueError):
        appointments.AppointmentCreateInput(
            title="X", start=start, end=start + timedelta(hours=1),
            recurrence="daily", recurrence_weekdays=["MO"],
        )


def test_delete_single_occurrence_adds_exdate_and_rule_can_be_changed(multiweg, monkeypatch):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    created = appointments.AppointmentCreateInput(
        title="Serie", start=start, end=start + timedelta(hours=1), recurrence="daily", recurrence_count=5,
    )
    uid, content = appointments.event_content(created)
    calendar = Calendar.from_ical(content)
    monkeypatch.setattr(appointments, "event_resource", lambda *args: (calendar, f"{uid}.ics", '"v1"'))
    calls = []
    monkeypatch.setattr(appointments, "dav_request", lambda *args: calls.append(args))
    second = start + timedelta(days=1)
    response = client.delete("/api/appointments/event", headers=scopes[0], params={
        "event_id": f"shared:{uid}:{second.isoformat()}", "occurrence_only": "true"})
    assert response.status_code == 204, response.text
    saved = Calendar.from_ical(calls.pop()[2])
    occurrences = recurring_ical_events.of(saved).between(start - timedelta(hours=1), start + timedelta(days=10))
    assert len(occurrences) == 4
    assert second not in {item.decoded("DTSTART") for item in occurrences}

    changed = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{start.isoformat()}", "title": "Serie", "start": start.isoformat(),
        "end": (start + timedelta(hours=1)).isoformat(), "recurrence": "weekly",
        "recurrence_weekdays": ["MO", "FR"], "recurrence_count": 4,
    })
    assert changed.status_code == 200, changed.text
    updated = Calendar.from_ical(calls.pop()[2]).walk("VEVENT")[0]
    assert updated["RRULE"]["FREQ"] == ["WEEKLY"] and updated["RRULE"]["BYDAY"] == ["MO", "FR"]
    assert "EXDATE" not in updated

    tagged = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{start.isoformat()}", "title": "Serie", "start": start.isoformat(),
        "end": (start + timedelta(hours=1)).isoformat(), "categories": ["Rot", "Beirat"],
    })
    assert tagged.status_code == 200, tagged.text
    assert appointments.event_categories(Calendar.from_ical(calls.pop()[2]).walk("VEVENT")[0]) == ["Rot", "Beirat"]


def test_single_occurrence_can_be_changed_moved_and_deleted(multiweg, monkeypatch):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    created = appointments.AppointmentCreateInput(
        title="Serie", start=start, end=start + timedelta(hours=1), recurrence="daily", recurrence_count=5,
        reminder_minutes=15,
    )
    uid, content = appointments.event_content(created)
    calendar = Calendar.from_ical(content)
    monkeypatch.setattr(appointments, "event_resource", lambda *args: (calendar, f"{uid}.ics", '"v1"'))
    calls = []
    monkeypatch.setattr(appointments, "dav_request", lambda *args: calls.append(args))
    second = start + timedelta(days=1)
    moved = second + timedelta(hours=3)

    def window(content):
        return recurring_ical_events.of(Calendar.from_ical(content)).between(
            start - timedelta(hours=1), start + timedelta(days=10))

    changed = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{second.isoformat()}", "title": "Verschoben", "start": moved.isoformat(),
        "end": (moved + timedelta(hours=1)).isoformat(), "occurrence_only": True,
    })
    assert changed.status_code == 200, changed.text
    saved = calls.pop()[2]
    events = Calendar.from_ical(saved).walk("VEVENT")
    assert len(events) == 2
    master = next(entry for entry in events if "RECURRENCE-ID" not in entry)
    override = next(entry for entry in events if "RECURRENCE-ID" in entry)
    assert str(master["SUMMARY"]) == "Serie" and "RRULE" in master
    assert override.decoded("RECURRENCE-ID") == second and "RRULE" not in override
    assert override.walk("VALARM")[0].decoded("TRIGGER") == -timedelta(minutes=15)
    occurrences = window(saved)
    assert len(occurrences) == 5
    assert {str(item["SUMMARY"]) for item in occurrences} == {"Serie", "Verschoben"}
    assert moved in {item.decoded("DTSTART") for item in occurrences}

    again = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{moved.isoformat()}", "title": "Nochmal", "start": moved.isoformat(),
        "end": (moved + timedelta(hours=1)).isoformat(), "occurrence_only": True,
    })
    assert again.status_code == 200, again.text
    saved = calls.pop()[2]
    assert len(Calendar.from_ical(saved).walk("VEVENT")) == 2
    assert "Nochmal" in {str(item["SUMMARY"]) for item in window(saved)}

    rejected = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{moved.isoformat()}", "title": "X", "start": moved.isoformat(),
        "end": (moved + timedelta(hours=1)).isoformat(), "occurrence_only": True, "recurrence": "daily",
    })
    assert rejected.status_code == 422

    deleted = client.delete("/api/appointments/event", headers=scopes[0], params={
        "event_id": f"shared:{uid}:{moved.isoformat()}", "occurrence_only": "true"})
    assert deleted.status_code == 204, deleted.text
    saved = calls.pop()[2]
    remaining = Calendar.from_ical(saved).walk("VEVENT")
    assert len(remaining) == 1 and "EXDATE" in remaining[0]
    assert len(window(saved)) == 4


def test_series_can_be_shifted_with_overrides_and_exdates(multiweg, monkeypatch):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    start = datetime(2027, 3, 8, 8, tzinfo=timezone.utc)  # Montag 09:00 Berlin
    created = appointments.AppointmentCreateInput(
        title="Serie", start=start, end=start + timedelta(hours=1), tzid="Europe/Berlin",
        recurrence="daily", recurrence_until=datetime(2027, 3, 20).date(),
    )
    uid, content = appointments.event_content(created)
    calendar = Calendar.from_ical(content)
    monkeypatch.setattr(appointments, "event_resource", lambda *args: (calendar, f"{uid}.ics", '"v1"'))
    calls = []
    monkeypatch.setattr(appointments, "dav_request", lambda *args: calls.append(args))
    second = start + timedelta(days=1)
    third = start + timedelta(days=2)
    assert client.delete("/api/appointments/event", headers=scopes[0], params={
        "event_id": f"shared:{uid}:{second.isoformat()}", "occurrence_only": "true"}).status_code == 204
    changed = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{third.isoformat()}", "title": "Sonder", "start": (third + timedelta(hours=2)).isoformat(),
        "end": (third + timedelta(hours=3)).isoformat(), "occurrence_only": True,
    })
    assert changed.status_code == 200, changed.text
    calls.clear()
    shifted = client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{start.isoformat()}", "title": "Serie", "start": (start + timedelta(hours=2)).isoformat(),
        "end": (start + timedelta(hours=3)).isoformat(), "series_shift_minutes": 120,
    })
    assert shifted.status_code == 200, shifted.text
    saved = Calendar.from_ical(calls.pop()[2])
    events = saved.walk("VEVENT")
    master = next(entry for entry in events if "RECURRENCE-ID" not in entry)
    override = next(entry for entry in events if "RECURRENCE-ID" in entry)
    assert master.decoded("DTSTART").astimezone(timezone.utc) == start + timedelta(hours=2)
    assert str(master["SUMMARY"]) == "Serie"
    assert override.decoded("RECURRENCE-ID").astimezone(timezone.utc) == third + timedelta(hours=2)
    assert override.decoded("DTSTART").astimezone(timezone.utc) == third + timedelta(hours=4)
    occurrences = recurring_ical_events.of(saved).between(start - timedelta(days=1), start + timedelta(days=30))
    starts = sorted(item.decoded("DTSTART").astimezone(timezone.utc) for item in occurrences)
    assert second + timedelta(hours=2) not in starts
    assert start + timedelta(hours=2) in starts and third + timedelta(hours=4) in starts
    assert len(starts) == 12
    assert client.patch("/api/appointments/event", headers=scopes[0], json={
        "event_id": f"shared:{uid}:{start.isoformat()}", "title": "Serie", "start": start.isoformat(),
        "end": (start + timedelta(hours=1)).isoformat(), "series_shift_minutes": 60, "occurrence_only": True,
    }).status_code == 422


def test_touch_event_writes_valid_icalendar_timestamp():
    event = Calendar.from_ical(appointments.event_content(appointments.AppointmentInput(
        title="X", start=datetime(2027, 3, 8, 8, tzinfo=timezone.utc), end=datetime(2027, 3, 8, 9, tzinfo=timezone.utc)))[1]).walk("VEVENT")[0]
    appointments.touch_event(event)
    appointments.touch_event(event)
    text = event.to_ical().decode()
    assert event["SEQUENCE"] == 2
    assert any(line.startswith("DTSTAMP:") and line.endswith("Z") and "-" not in line for line in text.splitlines())


def test_reminder_list_and_attendees_are_written_and_read_back():
    start = datetime(2027, 3, 8, 8, tzinfo=timezone.utc)
    body = appointments.AppointmentCreateInput(
        title="Termin", start=start, end=start + timedelta(hours=1), reminders_minutes=[1440, 15, 15],
        attendees=[{"email": "anna@example.com", "name": "Anna Beispiel"}, {"email": "bernd@example.com"}],
    )
    _, content = appointments.event_content(body)
    text = content.decode()
    assert text.count("BEGIN:VALARM") == 2 and "TRIGGER:-P1D" in text and "TRIGGER:-PT15M" in text
    assert "ATTENDEE;CN=\"Anna Beispiel\"" in text or "CN=\"Anna Beispiel\"" in text
    assert "ORGANIZER" not in text
    event = Calendar.from_ical(content).walk("VEVENT")[0]
    details = appointments.event_details({"id": "c", "name": "C"}, event)
    assert details["reminder_offsets"] == [15, 1440]
    assert [entry["email"] for entry in details["attendees"]] == ["anna@example.com", "bernd@example.com"]
    assert details["attendees"][0]["name"] == "Anna Beispiel" and details["attendees"][0]["partstat"] == "NEEDS-ACTION"

    # PARTSTAT bleibt erhalten, wenn die Liste erneut gespeichert wird; ohne Angabe bleibt alles unverändert
    event["ATTENDEE"][0].params["PARTSTAT"] = "ACCEPTED"
    update = appointments.AppointmentUpdateInput(
        event_id="c:u:2027-03-08T08:00:00+00:00", title="Termin", start=start, end=start + timedelta(hours=1),
        attendees=[{"email": "anna@example.com", "name": "Anna Beispiel"}],
    )
    appointments.replace_event_fields(event, update)
    assert [entry["partstat"] for entry in appointments.event_details({"id": "c", "name": "C"}, event)["attendees"]] == ["ACCEPTED"]
    assert appointments.event_details({"id": "c", "name": "C"}, event)["reminder_offsets"] == [15, 1440]
    cleared = appointments.AppointmentUpdateInput(
        event_id="c:u:2027-03-08T08:00:00+00:00", title="Termin", start=start, end=start + timedelta(hours=1),
        reminders_minutes=[], attendees=[],
    )
    appointments.replace_event_fields(event, cleared)
    details = appointments.event_details({"id": "c", "name": "C"}, event)
    assert details["reminder_offsets"] == [] and details["attendees"] == []
    with pytest.raises(ValueError):
        appointments.AppointmentCreateInput(title="X", start=start, end=start + timedelta(hours=1), reminders_minutes=[-1])
    with pytest.raises(ValueError):
        appointments.AppointmentCreateInput(title="X", start=start, end=start + timedelta(hours=1), attendees=[{"email": "kein-mail"}])


def test_create_in_chosen_calendar_and_ics_export(multiweg, caldav_server):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection("first", name="Erster", color="#112233"),
                             connection("second", name="Zweiter", color="#AABBCCDD")], admin=True)
    listing = client.get("/api/appointments", headers=scopes[0]).json()
    assert [(entry["id"], entry["writable"], entry["color"]) for entry in listing["calendars"]] == [
        ("first", True, "#112233"), ("second", True, "#aabbcc")]
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)
    body = {"title": "Zielkalender", "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
            "location": "Büro", "categories": ["Beirat"]}
    default = client.post("/api/appointments", headers=scopes[0], json=body)
    assert default.status_code == 201 and default.json()["calendar"] == "Erster"
    chosen = client.post("/api/appointments", headers=scopes[0], json={**body, "calendar_id": "second"})
    assert chosen.status_code == 201 and chosen.json()["calendar"] == "Zweiter"
    assert client.post("/api/appointments", headers=scopes[0], json={**body, "calendar_id": "unknown"}).status_code == 422

    today = datetime.now(timezone.utc).date()
    exported = client.get("/api/appointments/export.ics", headers=scopes[0], params={
        "start": today.isoformat(), "end": (today + timedelta(days=10)).isoformat(), "calendar_ids": "first"})
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/calendar")
    assert "attachment" in exported.headers["content-disposition"]
    events = Calendar.from_ical(exported.content).walk("VEVENT")
    assert [str(event["SUMMARY"]) for event in events] == ["Zielkalender"]
    assert str(events[0]["LOCATION"]) == "Büro"
    assert client.get("/api/appointments/export.ics", headers=scopes[0], params={
        "start": today.isoformat(), "end": today.isoformat()}).status_code == 422


def test_all_day_appointment_uses_exclusive_calendar_end():
    start = datetime(2026, 11, 11, tzinfo=timezone.utc)
    body = appointments.AppointmentInput(
        title="Eigentümerversammlung", start=start, end=start + timedelta(days=1), all_day=True,
    )
    _, content = appointments.event_content(body)
    event = Calendar.from_ical(content).walk("VEVENT")[0]
    assert event.decoded("DTSTART").isoformat() == "2026-11-11"
    assert event.decoded("DTEND").isoformat() == "2026-11-12"


def test_recurring_appointment_creates_rrule_and_validates_end():
    start = datetime(2026, 11, 11, 9, tzinfo=timezone.utc)
    body = appointments.AppointmentCreateInput(
        title="Jour fixe", start=start, end=start + timedelta(hours=1),
        recurrence="weekly", recurrence_interval=2, recurrence_count=4,
    )
    _, content = appointments.event_content(body)
    event = Calendar.from_ical(content).walk("VEVENT")[0]
    assert event["RRULE"]["FREQ"] == ["WEEKLY"] and event["RRULE"]["INTERVAL"] == [2] and event["RRULE"]["COUNT"] == [4]
    with pytest.raises(ValueError):
        appointments.AppointmentCreateInput(
            title="X", start=start, end=start + timedelta(hours=1),
            recurrence="daily", recurrence_count=3, recurrence_until=start.date(),
        )

def test_dashboard_range_calendar_selection_limit_and_details(multiweg, monkeypatch):
    client, admin, scopes, _, board, _ = multiweg
    settings(client, admin, [connection("first", writable=False, name="Gleicher Name"),
                             connection("second", name="Gleicher Name")], admin=True)
    calls = []

    def read(config, start, end):
        calls.append((config["id"], start, end))
        return [{"id": f'{config["id"]}:{index}', "calendar_id": config["id"],
                 "calendar": config["name"], "title": f"Termin {index}",
                 "start": (end - timedelta(days=index)).isoformat(), "end": end.isoformat(),
                 "description": "Vollständiger Text\nZweite Zeile", "location": "Eingang",
                 "reminders": [(end - timedelta(days=index, minutes=15)).isoformat()],
                 "all_day": False} for index in (1, 3, 2)]

    monkeypatch.setattr(appointments, "read_calendar", read)
    response = client.get("/api/appointments?days=14&limit=2&calendar_ids=second", headers=scopes[0])
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert len(calls) == 1 and calls[0][0] == "second"
    assert abs((calls[0][2] - datetime.fromisoformat(result["synced_at"]) - timedelta(days=14)).total_seconds()) < 1
    assert [event["title"] for event in result["events"]] == ["Termin 3", "Termin 2"]
    assert result["events"][0]["description"] == "Vollständiger Text\nZweite Zeile"
    assert result["events"][0]["location"] == "Eingang"
    assert len(result["events"][0]["reminders"]) == 1
    assert result["calendars"] == [{"id": "first", "name": "Gleicher Name", "writable": False, "color": ""},
                                   {"id": "second", "name": "Gleicher Name", "writable": True, "color": ""}]
    assert "password" not in response.text and "username" not in response.text and "url" not in response.text
    calls.clear()
    assert client.get("/api/appointments?calendar_ids=", headers=scopes[0]).json()["events"] == []
    assert client.get("/api/appointments?calendar_ids=unknown", headers=scopes[0]).json()["events"] == []
    assert calls == []
    assert len(client.get("/api/appointments?calendar_ids=first,second", headers=scopes[0]).json()["events"]) == 6
    settings(client, board, [connection("personal")])
    calls.clear()
    personal = client.get("/api/appointments?days=7&limit=1", headers=board)
    assert personal.json()["calendars"] == [{"id": "personal", "name": "personal", "writable": True, "color": ""}]
    assert [call[0] for call in calls] == ["personal"]
    for query in ("days=0", "days=366", "limit=0", "limit=51"):
        assert client.get(f"/api/appointments?{query}", headers=scopes[0]).status_code == 422


def test_empty_system_config_never_exposes_admin_personal_calendars(multiweg):
    client, admin, *_ = multiweg
    settings(client, admin, [connection("personal")])
    assert client.get("/api/settings/calendars?admin=true", headers=admin).json() == {"inherit": False, "calendars": []}


def test_discovery_follows_principal_and_home_and_lists_calendars(monkeypatch):
    replies = [
        '<d:current-user-principal><d:href>/principals/user/</d:href></d:current-user-principal>',
        '<c:calendar-home-set><d:href>/calendars/user/</d:href></c:calendar-home-set>',
        '<d:resourcetype><c:calendar/></d:resourcetype><d:displayname>Privat</d:displayname>',
    ]
    calls = []
    def request(config, method, content, suffix=""):
        calls.append((config["url"], method))
        prop = replies.pop(0)
        response = f'<d:response><d:href>/calendars/user/private/</d:href><d:propstat><d:prop>{prop}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
        if not replies:
            response += '<d:response><d:href>/calendars/user/shared/</d:href><d:propstat><d:prop><d:resourcetype><c:calendar/></d:resourcetype><d:displayname>WEG</d:displayname><d:current-user-privilege-set><d:privilege><d:read/></d:privilege></d:current-user-privilege-set></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
        return f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">{response}</d:multistatus>'.encode()
    monkeypatch.setattr(appointments, "dav_request", request)
    result = appointments.discover_calendars(connection(url="https://calendar.example.com:8443/"))
    assert [entry["name"] for entry in result] == ["Privat", "WEG"]
    assert result[0]["url"] == "https://calendar.example.com:8443/calendars/user/private/"
    assert not result[1]["writable_available"]
    assert calls == [(f"https://calendar.example.com:8443{path}", "PROPFIND")
                     for path in ("/", "/principals/user/", "/calendars/user/")]


@pytest.mark.parametrize("content", [
    b"<html/>", b"<!DOCTYPE x><x/>",
    b'<d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop><d:current-user-principal><d:href>https://other.example.com/</d:href></d:current-user-principal></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>',
])
def test_discovery_rejects_invalid_or_cross_server_responses(monkeypatch, content):
    monkeypatch.setattr(appointments, "dav_request", lambda *args: content)
    with pytest.raises(CalendarFeedError):
        appointments.discover_calendars(connection())


def test_save_validates_before_persisting_and_keeps_previous_settings(multiweg, monkeypatch):
    client, admin, *_ = multiweg
    settings(client, admin, [connection(url="https://calendar.example.com:8443/shared/")], admin=True)
    previous = client.get("/api/settings/calendars?admin=true", headers=admin).json()
    def fail(config):
        raise CalendarFeedError("Zugang ungültig")
    monkeypatch.setattr(appointments, "validate_calendar", fail)
    response = client.put("/api/settings/calendars?admin=true", headers=admin,
                          json={"calendars": [connection("invalid")]})
    assert response.status_code == 422
    assert "Zugang ungültig" in response.json()["detail"]
    assert client.get("/api/settings/calendars?admin=true", headers=admin).json() == previous


def test_transport_connects_to_configured_port(monkeypatch):
    ports = []
    class Connection:
        def __init__(self, host, port, timeout):
            ports.append(port)
        def request(self, *args, **kwargs):
            pass
        def getresponse(self):
            class Reply:
                status = 207
                def read(self, limit):
                    return b"<xml/>"
            return Reply()
        def close(self):
            pass
    monkeypatch.setattr(appointments, "PublicHTTPSConnection", Connection)
    appointments.dav_request(connection(url="https://calendar.example.com:8443/shared/"), "PROPFIND", b"query")
    assert ports == [8443]


def test_calendar_validation_requires_selected_collection_and_write_access(monkeypatch):
    config = connection()
    calls = []
    choice = {"url": config["url"], "name": "Shared", "writable_available": True}
    monkeypatch.setattr(appointments, "discover_calendars", lambda config: [choice])
    monkeypatch.setattr(appointments, "read_calendar", lambda *args: calls.append(args))
    validate_calendar(config)
    assert len(calls) == 1
    choice["writable_available"] = False
    with pytest.raises(CalendarFeedError, match="Schreibberechtigung"):
        validate_calendar(config)
    choice["url"] = "https://calendar.example.com/other/"
    with pytest.raises(CalendarFeedError, match="auswählen"):
        validate_calendar(config)


@pytest.fixture
def caldav_server(monkeypatch):
    class Server:
        online = True
        writable = True
        lose_response = False

        def __init__(self):
            self.resources = {}
            self.writes = []

        def add(self, title="Servertermin", days=1, recurring=False, categories=None):
            start = (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0)
            body = appointments.AppointmentInput(
                title=title, start=start, end=start + timedelta(hours=1), reminder_minutes=15,
            )
            uid, content = appointments.event_content(body)
            if recurring or categories:
                data = Calendar.from_ical(content)
                if recurring:
                    data.walk("VEVENT")[0].add("rrule", {"freq": "daily", "count": 5})
                if categories:
                    data.walk("VEVENT")[0].add("categories", categories)
                content = data.to_ical()
            self.resources[f"{uid}.ics"] = (content, 1)
            return f"shared:{uid}:{start.isoformat()}", body.model_dump(mode="json")

        def request(self, config, method, content, suffix="", etag=None):
            if not self.online or method != "REPORT" and not self.writable:
                raise CalendarFeedError("Unavailable")
            if method == "REPORT":
                responses = "".join(
                    f'<d:response><d:href>/shared/{escape(path)}</d:href><d:propstat><d:prop>'
                    f'<d:getetag>"v{version}"</d:getetag><c:calendar-data>{escape(data.decode())}'
                    '</c:calendar-data></d:prop><d:status>HTTP/1.1 200 OK</d:status>'
                    '</d:propstat></d:response>'
                    for path, (data, version) in self.resources.items()
                )
                return ('<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                        + responses + '</d:multistatus>').encode()
            current = self.resources.get(suffix)
            if method == "DELETE":
                if current is None:
                    raise appointments.CalendarTransportError("Nicht gefunden", 404)
            if etag and (current is None or etag != f'"v{current[1]}"') or not etag and method == "PUT" and current:
                raise appointments.CalendarTransportError("zwischenzeitlich geändert", 412)
            self.writes.append((method, suffix, etag))
            if method == "DELETE":
                del self.resources[suffix]
            else:
                self.resources[suffix] = (content, current[1] + 1 if current else 1)
            if self.lose_response:
                self.lose_response = False
                raise CalendarFeedError("Response lost")
            return b""

    server = Server()
    monkeypatch.setattr(appointments, "dav_request", server.request)
    return server


def test_calendar_view_range_includes_past_and_validates_span(multiweg, caldav_server):
    client, admin, scopes, _, _, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    caldav_server.add("Gestern", days=-1)
    caldav_server.add("Morgen", days=1)
    caldav_server.add("Weit weg", days=200)
    today = datetime.now(timezone.utc).date()
    ranged = client.get("/api/appointments", headers=scopes[0], params={
        "start": (today - timedelta(days=7)).isoformat(), "end": (today + timedelta(days=7)).isoformat()})
    assert ranged.status_code == 200, ranged.text
    assert [event["title"] for event in ranged.json()["events"]] == ["Gestern", "Morgen"]
    for params in ({"start": today.isoformat()}, {"start": today.isoformat(), "end": today.isoformat()},
                   {"start": today.isoformat(), "end": (today + timedelta(days=371)).isoformat()}):
        assert client.get("/api/appointments", headers=scopes[0], params=params).status_code == 422
    default = client.get("/api/appointments?days=30", headers=scopes[0]).json()["events"]
    assert [event["title"] for event in default] == ["Morgen"]


def test_persistent_cache_filters_ranges_keeps_last_sync_and_isolates_connections(multiweg, caldav_server):
    client, admin, scopes, _, board, _ = multiweg
    settings(client, admin, [connection()], admin=True)
    caldav_server.add("Bald", days=1)
    caldav_server.add("Später", days=40)
    response = client.get("/api/appointments?days=90&limit=1", headers=scopes[0]).json()
    assert len(response["events"]) == 1
    assert response["synced_at"]
    # A shorter dashboard query must not discard the rest of the cached range.
    latest = client.get("/api/appointments?days=7", headers=scopes[0]).json()
    caldav_server.online = False
    offline = client.get("/api/appointments?days=90", headers=scopes[1]).json()
    assert [event["title"] for event in offline["events"]] == ["Bald", "Später"]
    assert offline["synced_at"] == latest["synced_at"]
    assert offline["errors"] and offline["pending_count"] == 0
    assert len(client.get("/api/appointments?days=7&limit=1", headers=scopes[0]).json()["events"]) == 1
    settings(client, board, [connection("private")])
    private = client.get("/api/appointments", headers=board).json()
    assert private["events"] == [] and private["synced_at"] is None
    # Reusing a calendar label/ID with a different connection must not leak its cache.
    settings(client, admin, [connection(url="https://other.example.com/shared/")], admin=True)
    assert client.get("/api/appointments", headers=scopes[0]).json()["events"] == []
    settings(client, admin, [connection()], admin=True)
    caldav_server.online = True
    caldav_server.resources.clear()
    assert client.get("/api/appointments", headers=scopes[0]).json()["events"] == []
    caldav_server.online = False
    assert client.get("/api/appointments", headers=scopes[0]).json()["events"] == []
 
 
def test_meeting_options_filter_by_community_marker_and_track_moved_events(multiweg, caldav_server):
   client, admin, scopes, communities, _, _ = multiweg
   settings(client, admin, [connection()], admin=True)
   details = client.get("/api/settings", headers=scopes[0]).json()["community"]
   details.pop("id")
   details["short_name"] = "Haus 1"
   details["meeting_appointment_marker"] = "Beirat"
   details["meeting_appointment_category"] = "Eigentümer"
   updated = client.put("/api/settings/community", headers=scopes[0], json=details)
   assert updated.status_code == 200, updated.text
   assert updated.json()["community"]["short_name"] == "Haus 1"

   caldav_server.add("Beiratssitzung", days=5)
   caldav_server.add("Privater Termin", days=6)
   caldav_server.add("Kategorietermin", days=7, categories=["Rot", "eigentümer"])
   options = client.get("/api/appointments/meeting-options", headers=scopes[0])
   assert options.status_code == 200, options.text
   titles = {event["title"] for event in options.json()["events"] if event["community_id"] == communities[0]}
   assert {"Beiratssitzung", "Kategorietermin"} <= titles
   created_cat = appointments.AppointmentCreateInput(
       title="Neu", start=datetime(2026, 11, 11, 9, tzinfo=timezone.utc),
       end=datetime(2026, 11, 11, 10, tzinfo=timezone.utc), categories=["Eigentümer"],
   )
   assert appointments.event_categories(
       Calendar.from_ical(appointments.event_content(created_cat)[1]).walk("VEVENT")[0]) == ["Eigentümer"]
   chosen = next(event for event in options.json()["events"] if event["community_id"] == communities[0])
   assert chosen["title"] == "Beiratssitzung"
   assert not any(event["title"] == "Privater Termin" and event["community_id"] == communities[0]
                  for event in options.json()["events"])
   private = next(event for event in client.get("/api/appointments?days=30", headers=scopes[0]).json()["events"]
                  if event["title"] == "Privater Termin")
   rejected = client.post("/api/meetings", headers=scopes[0], json={
       "title": "Nicht gefiltert", "description": "Test",
       "community_id": communities[0], "appointment_id": private["id"].rsplit(":", 1)[0],
   })
   assert rejected.status_code == 422

   created = client.post("/api/meetings", headers=scopes[0], json={
       "title": "Heizung", "description": "Wartung besprechen",
       "community_id": communities[0], "appointment_id": chosen["id"],
   })
   assert created.status_code == 201, created.text
   assert created.json()["appointment_title"] == "Beiratssitzung"
   original_date = created.json()["meeting_date"]

   event = next(event for event in client.get("/api/appointments?days=30", headers=scopes[0]).json()["events"]
                if event["title"] == "Beiratssitzung")
   start = datetime.fromisoformat(event["start"]) + timedelta(days=2)
   end = datetime.fromisoformat(event["end"]) + timedelta(days=2)
   moved = client.patch("/api/appointments/event", headers=scopes[0], json={
       "event_id": event["id"], "title": "Beiratssitzung", "start": start.isoformat(),
       "end": end.isoformat(), "description": event["description"], "location": event["location"],
   })
   assert moved.status_code == 200, moved.text
   current = next(row for row in client.get("/api/meetings", headers=scopes[0]).json()
                  if row["id"] == created.json()["id"])
   assert current["meeting_date"] != original_date
   assert current["meeting_date"] == start.date().isoformat()


def test_offline_create_and_repeated_edits_are_durable_and_retried_in_background(multiweg, caldav_server):
    client, admin, scopes, *_ = multiweg
    settings(client, admin, [connection()], admin=True)
    _, body = caldav_server.add()
    caldav_server.resources.clear()
    caldav_server.online = False
    created = client.post("/api/appointments", headers=scopes[0], json={
        **body, "title": "Offline", "create_work_item": True,
    }).json()
    assert created["sync_pending"]
    event = client.get("/api/appointments", headers=scopes[0]).json()["events"][0]
    assert len(event["work_item_ids"]) == 1
    changed = client.patch("/api/appointments/event", headers=scopes[0], json={
        **body, "event_id": event["id"], "title": "Überarbeitet",
        "start": (datetime.fromisoformat(body["start"]) + timedelta(hours=2)).isoformat(),
        "end": (datetime.fromisoformat(body["end"]) + timedelta(hours=2)).isoformat(),
    })
    assert changed.status_code == 200 and changed.json()["sync_pending"]
    offline = client.get("/api/appointments", headers=scopes[0]).json()
    assert offline["pending_count"] == 1
    assert [entry["title"] for entry in offline["events"]] == ["Überarbeitet"]
    assert offline["events"][0]["work_item_ids"] == event["work_item_ids"]
    assert offline["events"][0]["id"] != event["id"]
    linked = client.patch("/api/appointments/links", headers=scopes[0], json={
        "calendar_id": "shared", "event_id": offline["events"][0]["id"],
        "work_item_ids": event["work_item_ids"],
    })
    assert linked.status_code == 200 and linked.json()["work_item_ids"] == event["work_item_ids"]
    with main.SessionLocal() as db:
        state = db.get(main.CalendarState, appointments.calendar_key(connection()))
        assert state is not None and "Überarbeitet" not in state.encrypted
    caldav_server.online = True
    main.retry_pending_appointments()
    assert len(caldav_server.writes) == len(caldav_server.resources) == 1
    online = client.get("/api/appointments", headers=scopes[0]).json()
    assert online["pending_count"] == 0 and not online["errors"]
    assert [entry["title"] for entry in online["events"]] == ["Überarbeitet"]
    assert not online["events"][0].get("sync_pending")


@pytest.mark.parametrize("delete", [False, True])
def test_offline_update_and_delete_mask_stale_server_and_replay_with_etag(multiweg, caldav_server, delete):
    client, admin, scopes, *_ = multiweg
    settings(client, admin, [connection()], admin=True)
    event_id, body = caldav_server.add(recurring=True)
    assert len(client.get("/api/appointments", headers=scopes[0]).json()["events"]) == 5
    caldav_server.online = False
    if delete:
        response = client.delete("/api/appointments/event", headers=scopes[0], params={"event_id": event_id})
        assert response.status_code == 204
    else:
        response = client.patch("/api/appointments/event", headers=scopes[0], json={
            **body, "event_id": event_id, "title": "Lokal geändert",
        })
        assert response.status_code == 200 and response.json()["sync_pending"]
    offline = client.get("/api/appointments", headers=scopes[0]).json()
    assert offline["pending_count"] == 1
    assert len(offline["events"]) == (0 if delete else 5)
    if not delete:
        assert all(event["title"] == "Lokal geändert" and event["sync_pending"] for event in offline["events"])
        assert offline["events"][0]["reminders"]
    caldav_server.online, caldav_server.writable = True, False
    stale = client.get("/api/appointments", headers=scopes[0]).json()
    assert stale["pending_count"] == 1
    assert len(stale["events"]) == (0 if delete else 5)
    if not delete:
        assert all(event["title"] == "Lokal geändert" for event in stale["events"])
    caldav_server.writable = True
    main.retry_pending_appointments()
    assert caldav_server.writes[-1][2] == '"v1"'
    assert caldav_server.writes[-1][0] == ("DELETE" if delete else "PUT")
    result = client.get("/api/appointments", headers=scopes[0]).json()
    assert result["pending_count"] == 0 and not result["errors"]
    assert len(result["events"]) == (0 if delete else 5)


def test_retry_retains_conflicting_edit_without_overwriting_remote(multiweg, caldav_server):
    client, admin, scopes, *_ = multiweg
    settings(client, admin, [connection()], admin=True)
    event_id, body = caldav_server.add()
    client.get("/api/appointments", headers=scopes[0])
    caldav_server.online = False
    response = client.patch("/api/appointments/event", headers=scopes[0], json={
        **body, "event_id": event_id, "title": "Lokale Änderung",
    })
    assert response.json()["sync_pending"]
    suffix = next(iter(caldav_server.resources))
    data = Calendar.from_ical(caldav_server.resources[suffix][0])
    data.walk("VEVENT")[0]["SUMMARY"] = "Fremde Änderung"
    caldav_server.resources[suffix] = (data.to_ical(), 2)
    caldav_server.online = True
    main.retry_pending_appointments()
    result = client.get("/api/appointments", headers=scopes[0]).json()
    assert result["pending_count"] == 1 and result["errors"]
    assert result["events"][0]["title"] == "Lokale Änderung"
    assert Calendar.from_ical(caldav_server.resources[suffix][0]).walk("VEVENT")[0]["SUMMARY"] == "Fremde Änderung"
    assert caldav_server.writes == []


@pytest.mark.parametrize("delete", [False, True])
def test_lost_create_response_followed_by_offline_change_is_idempotent(multiweg, caldav_server, delete):
    client, admin, scopes, *_ = multiweg
    settings(client, admin, [connection()], admin=True)
    _, body = caldav_server.add()
    caldav_server.resources.clear()
    caldav_server.lose_response = True
    created = client.post("/api/appointments", headers=scopes[0], json=body)
    assert created.status_code == 201 and created.json()["sync_pending"]
    uid = created.json()["uid"]
    event_id = f'shared:{uid}:{body["start"]}'
    caldav_server.online = False
    if delete:
        assert client.delete("/api/appointments/event", headers=scopes[0],
                             params={"event_id": event_id}).status_code == 204
    else:
        changed = client.patch("/api/appointments/event", headers=scopes[0], json={
            **body, "event_id": event_id, "title": "Nach Verbindungsabbruch geändert",
        })
        assert changed.status_code == 200 and changed.json()["sync_pending"]
    caldav_server.online = True
    main.retry_pending_appointments()
    result = client.get("/api/appointments", headers=scopes[0]).json()
    assert not result["errors"] and result["pending_count"] == 0
    assert len(caldav_server.resources) == (0 if delete else 1)
    if not delete:
        assert result["events"][0]["title"] == "Nach Verbindungsabbruch geändert"
