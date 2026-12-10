"""Integrationstests gegen einen echten CalDAV-/CardDAV-Server (Radicale).

Der Server läuft als Unterprozess mit selbstsigniertem Zertifikat auf 127.0.0.1. Die Schutzmaßnahmen der Anwendung
(nur öffentliche Adressen, Zertifikatsprüfung) werden dafür in den Tests gezielt gelockert.
"""
import datetime
import socket
import ssl
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import timedelta, timezone

import httpx
import pytest

pytest.importorskip("radicale")
import recurring_ical_events  # noqa: E402
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from icalendar import Calendar  # noqa: E402

from app import calendar_feed, main, vcard  # noqa: E402
from test_multiweg import multiweg  # noqa: E402,F401

USER, PASSWORD = "beiratio", "integration-secret"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def self_signed(directory):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1"))]), critical=False)
        .sign(private, hashes.SHA256())
    )
    (directory / "cert.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (directory / "key.pem").write_bytes(private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))


@pytest.fixture(scope="module")
def dav_server(tmp_path_factory):
    directory = tmp_path_factory.mktemp("radicale")
    port = free_port()
    self_signed(directory)
    (directory / "users").write_text(f"{USER}:{PASSWORD}\n")
    (directory / "config").write_text(
        f"[server]\nhosts = 127.0.0.1:{port}\nssl = True\ncertificate = {directory / 'cert.pem'}\nkey = {directory / 'key.pem'}\n"
        f"[auth]\ntype = htpasswd\nhtpasswd_filename = {directory / 'users'}\nhtpasswd_encryption = plain\n"
        f"[storage]\nfilesystem_folder = {directory / 'collections'}\n[logging]\nlevel = warning\n")
    process = subprocess.Popen([sys.executable, "-m", "radicale", "--config", str(directory / "config")],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=.5).close()
            break
        except OSError:
            if process.poll() is not None:
                pytest.fail("Radicale konnte nicht gestartet werden: " + process.stdout.read().decode())
            time.sleep(.2)
    else:
        process.terminate()
        pytest.fail("Radicale wurde nicht rechtzeitig erreichbar")
    client = httpx.Client(base_url=f"https://127.0.0.1:{port}", verify=False, auth=(USER, PASSWORD), timeout=15)
    try:
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture(autouse=True)
def relaxed_transport(monkeypatch):
    monkeypatch.setattr(calendar_feed, "public_addresses",
                        lambda host, port=443: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
    monkeypatch.setattr(ssl, "_create_default_https_context", ssl._create_unverified_context)
    yield
    with main.SessionLocal() as db:
        db.query(main.CalendarConfiguration).delete()
        db.query(main.CalendarState).delete()
        db.commit()


MKCALENDAR = (
    '<?xml version="1.0" encoding="utf-8"?><c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    '<d:set><d:prop><d:displayname>Team</d:displayname><c:supported-calendar-component-set><c:comp name="VEVENT"/>'
    '</c:supported-calendar-component-set></d:prop></d:set></c:mkcalendar>')
MKADDRESSBOOK = (
    '<?xml version="1.0" encoding="utf-8"?><d:mkcol xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">'
    '<d:set><d:prop><d:resourcetype><d:collection/><card:addressbook/></d:resourcetype><d:displayname>{name}</d:displayname>'
    '</d:prop></d:set></d:mkcol>')


def make_collection(dav, method, path, body):
    response = dav.request(method, path, content=body, headers={"Content-Type": "application/xml"})
    assert response.status_code in (201, 405), f"{method} {path}: {response.status_code} {response.text}"


def base(dav):
    return str(dav.base_url).rstrip("/")


def resources(dav, path):
    """Alle Ressourcen einer Collection mit ihrem Inhalt (GET je Eintrag)."""
    response = dav.request("PROPFIND", path, headers={"Depth": "1"})
    assert response.status_code == 207, response.text
    result = {}
    for node in ET.fromstring(response.content).findall("{DAV:}response"):
        href = node.findtext("{DAV:}href")
        if href and href.rstrip("/") != path.rstrip("/") and not href.endswith("/"):
            result[href] = dav.get(href).text
    return result


def calendar_settings(client, headers, url):
    response = client.put("/api/settings/calendars?admin=true", headers=headers, json={"calendars": [{
        "id": "team", "name": "Team", "url": url, "username": USER, "password": PASSWORD, "writable": True}]})
    assert response.status_code == 200, response.text


def test_caldav_series_roundtrip_against_real_server(multiweg, dav_server):
    client, admin, scopes, _, _, _ = multiweg
    dav = dav_server
    path = "/beiratio/team/"
    make_collection(dav, "MKCALENDAR", path, MKCALENDAR)
    calendar_settings(client, admin, base(dav) + path)
    scope = scopes[0]

    start = datetime.datetime(2027, 3, 8, 8, tzinfo=timezone.utc)  # Montag, 09:00 in Berlin
    created = client.post("/api/appointments", headers=scope, json={
        "title": "Beiratssitzung", "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
        "tzid": "Europe/Berlin", "recurrence": "weekly", "recurrence_count": 4, "reminder_minutes": 15,
        "categories": ["Beirat"],
    })
    assert created.status_code == 201, created.text
    assert created.json()["sync_pending"] is False
    uid = created.json()["uid"]

    stored = resources(dav, path)
    assert len(stored) == 1
    raw = next(iter(stored.values()))
    assert "RRULE:FREQ=WEEKLY" in raw and "COUNT=4" in raw
    assert "TZID=Europe/Berlin" in raw and "BEGIN:VTIMEZONE" in raw
    assert "CATEGORIES:Beirat" in raw and "BEGIN:VALARM" in raw

    window = {"start": "2027-03-01", "end": "2027-05-01"}
    listed = client.get("/api/appointments", headers=scope, params=window).json()
    assert [event["title"] for event in listed["events"]] == ["Beiratssitzung"] * 4
    assert listed["errors"] == [] and listed["events"][0]["categories"] == ["Beirat"]
    second = listed["events"][1]

    # Einzeltermin verschieben (Ausnahme mit RECURRENCE-ID) – echter bedingter PUT mit ETag
    moved_start = datetime.datetime.fromisoformat(second["start"]) + timedelta(hours=3)
    moved = client.patch("/api/appointments/event", headers=scope, json={
        "event_id": second["id"], "title": "Sondersitzung", "start": moved_start.isoformat(),
        "end": (moved_start + timedelta(hours=1)).isoformat(), "occurrence_only": True,
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["sync_pending"] is False, moved.json()
    raw = next(iter(resources(dav, path).values()))
    calendar = Calendar.from_ical(raw)
    assert len(calendar.walk("VEVENT")) == 2 and "RECURRENCE-ID" in raw
    listed = client.get("/api/appointments", headers=scope, params=window).json()["events"]
    assert sorted(event["title"] for event in listed) == ["Beiratssitzung"] * 3 + ["Sondersitzung"]

    # Einzeltermin löschen, ganze Serie verschieben
    third = next(event for event in listed if event["title"] == "Beiratssitzung" and event["start"] > second["start"])
    assert client.delete("/api/appointments/event", headers=scope, params={
        "event_id": third["id"], "occurrence_only": "true"}).status_code == 204
    assert "EXDATE" in next(iter(resources(dav, path).values()))
    first = min(client.get("/api/appointments", headers=scope, params=window).json()["events"], key=lambda event: event["start"])
    shifted = client.patch("/api/appointments/event", headers=scope, json={
        "event_id": first["id"], "title": first["title"], "start": first["start"], "end": first["end"],
        "series_shift_minutes": 60,
    })
    assert shifted.status_code == 200, shifted.text
    calendar = Calendar.from_ical(next(iter(resources(dav, path).values())))
    occurrences = recurring_ical_events.of(calendar).between(
        datetime.datetime(2027, 3, 1, tzinfo=timezone.utc), datetime.datetime(2027, 5, 1, tzinfo=timezone.utc))
    assert len(occurrences) == 3
    master = next(entry for entry in calendar.walk("VEVENT") if "RECURRENCE-ID" not in entry)
    assert master.decoded("DTSTART").hour == 10 and str(master.decoded("DTSTART").tzinfo) == "Europe/Berlin"

    # Ganze Serie löschen
    assert client.delete("/api/appointments/event", headers=scope, params={"event_id": first["id"]}).status_code == 204
    assert resources(dav, path) == {}
    assert uid not in str(client.get("/api/appointments", headers=scope, params=window).json()["events"])


def test_caldav_all_day_and_plain_event_against_real_server(multiweg, dav_server):
    client, admin, scopes, _, _, _ = multiweg
    dav = dav_server
    path = "/beiratio/allday/"
    make_collection(dav, "MKCALENDAR", path, MKCALENDAR)
    calendar_settings(client, admin, base(dav) + path)
    scope = scopes[0]
    created = client.post("/api/appointments", headers=scope, json={
        "title": "Hausbegehung", "start": "2027-03-10T00:00:00Z", "end": "2027-03-11T00:00:00Z", "all_day": True,
    })
    assert created.status_code == 201, created.text
    raw = next(iter(resources(dav, path).values()))
    assert "DTSTART;VALUE=DATE:20270310" in raw and "DTEND;VALUE=DATE:20270311" in raw
    event = client.get("/api/appointments", headers=scope, params={"start": "2027-03-01", "end": "2027-04-01"}).json()["events"][0]
    assert event["all_day"] is True
    moved = client.patch("/api/appointments/event", headers=scope, json={
        "event_id": event["id"], "title": "Hausbegehung", "all_day": True,
        "start": "2027-03-12T00:00:00Z", "end": "2027-03-13T00:00:00Z",
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["sync_pending"] is False, moved.json()
    assert "DTSTART;VALUE=DATE:20270312" in next(iter(resources(dav, path).values()))


def two_calendars(client, admin, dav, color_first="#ff8800ff"):
    body = MKCALENDAR.replace("<d:set><d:prop>", f'<d:set><d:prop><a:calendar-color xmlns:a="http://apple.com/ns/ical/">{color_first}</a:calendar-color>', 1)
    make_collection(dav, "MKCALENDAR", "/beiratio/eins/", body)
    make_collection(dav, "MKCALENDAR", "/beiratio/zwei/", MKCALENDAR)
    response = client.put("/api/settings/calendars?admin=true", headers=admin, json={"calendars": [
        {"id": "eins", "name": "Eins", "url": base(dav) + "/beiratio/eins/", "username": USER, "password": PASSWORD, "writable": True, "color": "#ff8800"},
        {"id": "zwei", "name": "Zwei", "url": base(dav) + "/beiratio/zwei/", "username": USER, "password": PASSWORD, "writable": True},
    ]})
    assert response.status_code == 200, response.text


def test_caldav_calendar_colors_choice_move_attendees_and_export_against_real_server(multiweg, dav_server):
    client, admin, scopes, _, _, _ = multiweg
    dav = dav_server
    scope = scopes[0]
    two_calendars(client, admin, dav)

    discovered = client.post("/api/settings/calendars/discover?admin=true", headers=admin, json={
        "id": "probe", "name": "Probe", "url": base(dav) + "/beiratio/eins/", "username": USER, "password": PASSWORD})
    assert discovered.status_code == 200, discovered.text
    colors = {entry["url"].rstrip("/").rsplit("/", 1)[1]: entry["color"] for entry in discovered.json()["calendars"]}
    assert colors["eins"] == "#ff8800"

    listing = client.get("/api/appointments", headers=scope).json()
    assert [(entry["id"], entry["color"]) for entry in listing["calendars"]] == [("eins", "#ff8800"), ("zwei", "")]

    start = datetime.datetime(2027, 3, 10, 9, tzinfo=timezone.utc)
    created = client.post("/api/appointments", headers=scope, json={
        "title": "Besprechung", "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(), "calendar_id": "zwei",
        "reminders_minutes": [15, 1440], "attendees": [{"email": "anna@example.com", "name": "Anna Beispiel"}, {"email": "bernd@example.com"}],
    })
    assert created.status_code == 201, created.text
    assert created.json()["calendar"] == "Zwei" and created.json()["sync_pending"] is False
    assert resources(dav, "/beiratio/eins/") == {}
    raw = next(iter(resources(dav, "/beiratio/zwei/").values()))
    assert raw.count("BEGIN:VALARM") == 2 and "ATTENDEE" in raw and "anna@example.com" in raw and "ORGANIZER" not in raw

    window = {"start": "2027-03-01", "end": "2027-04-01"}
    event = client.get("/api/appointments", headers=scope, params=window).json()["events"][0]
    assert event["reminder_offsets"] == [15, 1440]
    assert [entry["email"] for entry in event["attendees"]] == ["anna@example.com", "bernd@example.com"]

    changed = client.patch("/api/appointments/event", headers=scope, json={
        "event_id": event["id"], "title": "Besprechung", "start": event["start"], "end": event["end"],
        "attendees": [{"email": "anna@example.com", "name": "Anna Beispiel"}], "reminders_minutes": [60],
    })
    assert changed.status_code == 200 and changed.json()["sync_pending"] is False
    raw = next(iter(resources(dav, "/beiratio/zwei/").values()))
    assert "bernd@example.com" not in raw and raw.count("BEGIN:VALARM") == 1 and "TRIGGER:-PT1H" in raw

    # In einen anderen Kalender verschieben (Termin bleibt mit gleicher Kennung erhalten)
    moved = client.post("/api/appointments/move-calendar", headers=scope, json={"event_id": event["id"], "target_calendar_id": "eins"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["calendar"] == "Eins" and moved.json()["sync_pending"] is False
    assert resources(dav, "/beiratio/zwei/") == {}
    assert "anna@example.com" in next(iter(resources(dav, "/beiratio/eins/").values()))
    listed = client.get("/api/appointments", headers=scope, params=window).json()["events"]
    assert [(entry["title"], entry["calendar_id"]) for entry in listed] == [("Besprechung", "eins")]
    assert client.post("/api/appointments/move-calendar", headers=scope, json={
        "event_id": listed[0]["id"], "target_calendar_id": "eins"}).status_code == 422

    exported = client.get("/api/appointments/export.ics", headers=scope, params=window)
    assert exported.status_code == 200
    assert [str(entry["SUMMARY"]) for entry in Calendar.from_ical(exported.content).walk("VEVENT")] == ["Besprechung"]


def configure_addressbooks(client, scope, dav):
    for name in ("owners", "tenants", "contractors"):
        make_collection(dav, "MKCOL", f"/beiratio/{name}/", MKADDRESSBOOK.format(name=name))
    root = base(dav) + "/"
    response = client.put("/api/settings/carddav", headers=scope, json={
        "server_url": root, "username": USER, "password": PASSWORD,
        "owner_addressbook": root + "beiratio/owners/", "tenant_addressbook": root + "beiratio/tenants/",
        "contractor_addressbook": root + "beiratio/contractors/",
    })
    assert response.status_code == 200, response.text


def test_carddav_inactive_company_against_real_server(multiweg, dav_server):
    client, _, scopes, _, _, _ = multiweg
    dav = dav_server
    scope = scopes[0]
    configure_addressbooks(client, scope, dav)
    created = client.post("/api/contractors", headers=scope, json={
        "name": "Altbau GmbH", "trades": ["Heizung"], "phone": "+49 30 100", "important": True,
        "contacts": [{"name": "Anna Beispiel", "phone": "+49 111", "email": "anna@example.com"},
                     {"name": "Bernd Beispiel", "phone": "+49 222", "email": "bernd@example.com"}],
    })
    assert created.status_code == 201, created.text
    company = created.json()
    assert company["carddav_sync_errors"] == []
    cards = list(resources(dav, "/beiratio/contractors/").values())
    assert len(cards) == 2
    assert {vcard.first(card, "FN") for card in cards} == {"Anna Beispiel", "Bernd Beispiel"}
    assert all(vcard.first(card, "ORG") == "Altbau GmbH" for card in cards)

    update = {"name": "Altbau GmbH", "trades": ["Heizung"], "contacts": company["contacts"], "inactive": True}
    response = client.patch(f"/api/contractors/{company['id']}", headers=scope, json=update)
    assert response.status_code == 200, response.text
    assert response.json()["carddav_sync_errors"] == []
    cards = list(resources(dav, "/beiratio/contractors/").values())
    assert len(cards) == 2
    for card in cards:
        assert vcard.first(card, "ORG") == "[inaktiv] Altbau GmbH"
        assert vcard.first(card, "FN") in {"Anna Beispiel", "Bernd Beispiel"}
        assert "Inaktiv" in vcard.first(card, "CATEGORIES").split(",")
        assert vcard.first(card, "X-BEIRATIO-INACTIVE") == "1"

    # Sammelaktion (Reaktivieren) und anschließender Abgleich mit dem Server
    reactivated = client.post("/api/contractors/bulk-inactive", headers=scope, json={"ids": [company["id"]], "inactive": False})
    assert reactivated.status_code == 200 and reactivated.json()["carddav_sync_errors"] == []
    for card in resources(dav, "/beiratio/contractors/").values():
        assert vcard.first(card, "ORG") == "Altbau GmbH"
        assert "Inaktiv" not in (vcard.first(card, "CATEGORIES") or "")
        assert not vcard.first(card, "X-BEIRATIO-INACTIVE")
    synced = client.post("/api/carddav/sync/contractors", headers=scope)
    assert synced.status_code == 200, synced.text
    assert not synced.json().get("errors")
    assert len(resources(dav, "/beiratio/contractors/")) == 2
