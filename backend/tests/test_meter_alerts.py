from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.meter_alerts import alerts_only, evaluate
from tests.test_api import login


def meter(id, type_="Strom", active=True, replaces=None):
    return SimpleNamespace(id=id, name=f"Z{id}", meter_number=f"N{id}", meter_type=type_, building="", unit="kWh",
                           is_active=active, replaces_meter_id=replaces, created_at=None, replacement_date=None,
                           replaced_at=None)


def reading(id, meter_id, day, value, replacement=False):
    return SimpleNamespace(id=id, meter_id=meter_id, reading_date=day, value=Decimal(value), is_replacement_reading=replacement)


def rule(check, warn=None, critical=None, scope="meter", meter_id=1, meter_type="", period=30, enabled=True, id=1):
    return {"id": id, "name": "", "scope": scope, "meter_id": meter_id, "meter_type": meter_type, "check_type": check,
            "period_days": period, "enabled": enabled, "warn_threshold": None if warn is None else Decimal(warn),
            "critical_threshold": None if critical is None else Decimal(critical), "notify_email": False}


TODAY = date(2026, 6, 30)


def test_consumption_daily_and_levels():
    readings = [reading(1, 1, TODAY - timedelta(days=30), 100), reading(2, 1, TODAY, 400)]
    result = evaluate([rule("consumption", 200, 500)], [meter(1)], readings, TODAY)
    assert result[0]["level"] == "warning" and result[0]["value"] == 300
    result = evaluate([rule("consumption", 200, 250)], [meter(1)], readings, TODAY)
    assert result[0]["level"] == "critical"
    result = evaluate([rule("daily", 5, 20)], [meter(1)], readings, TODAY)
    assert result[0]["level"] == "warning" and result[0]["value"] == 10
    assert alerts_only(result)


def test_annual_readings_are_prorated_to_daily_values():
    readings = [reading(1, 1, TODAY - timedelta(days=365), 100), reading(2, 1, TODAY, 3750)]
    consumption = evaluate([rule("consumption", 250, 350, period=30)], [meter(1)], readings, TODAY)[0]
    daily = evaluate([rule("daily", 9, 11, period=30)], [meter(1)], readings, TODAY)[0]
    assert consumption["value"] == pytest.approx(300)
    assert daily["value"] == pytest.approx(10)
    assert daily["level"] == "warning"
    assert consumption["estimated"] is True
    assert consumption["partial"] is False
    assert "zeitanteilige Schätzung" in consumption["message"]


def test_rollover_consumption_is_used_by_monitoring():
    first = reading(1, 1, TODAY - timedelta(days=1), 99990)
    second = reading(2, 1, TODAY, 5)
    second.rollover_modulus = Decimal(100000)
    result = evaluate([rule("consumption", 10, period=1)], [meter(1)], [first, second], TODAY)[0]
    assert result["value"] == 15
    assert result["level"] == "warning"
    second.value = Decimal(99990)
    full_turn = evaluate([rule("consumption", 10, period=1)], [meter(1)], [first, second], TODAY)[0]
    assert full_turn["value"] == 100000


def test_same_day_readings_are_sorted_by_time_not_creation_id():
    readings = [
        reading(1, 1, TODAY - timedelta(days=2), 0),
        reading(2, 1, TODAY - timedelta(days=1), 200),
        reading(3, 1, TODAY - timedelta(days=1), 100),
        reading(4, 1, TODAY, 300),
    ]
    readings[1].reading_time = time(18)
    readings[2].reading_time = time(8)
    result = evaluate([rule("consumption", 250, period=2)], [meter(1)], readings, TODAY)[0]
    assert result["value"] == 300
    assert result["level"] == "warning"


def test_current_window_includes_today_and_ignores_future_times():
    readings = [
        reading(1, 1, TODAY - timedelta(days=1), 0),
        reading(2, 1, TODAY, 100),
        reading(3, 1, TODAY, 300),
    ]
    readings[0].reading_time = time(12)
    readings[1].reading_time = time(9)
    readings[2].reading_time = time(18)
    result = evaluate([rule("consumption", 50, period=1)], [meter(1)], readings,
                      now=datetime.combine(TODAY, time(12)))[0]
    assert result["value"] == 100
    assert result["level"] == "warning"
    assert result["partial"] is True
    assert result["covered_days"] == pytest.approx(21 / 24)


def test_dst_repeated_hour_uses_actual_chronological_time():
    day = date(2026, 10, 25)
    first = reading(1, 1, day, 100)
    first.reading_time, first.reading_fold = time(2, 50), 0
    second = reading(2, 1, day, 120)
    second.reading_time, second.reading_fold = time(2, 10), 1
    result = evaluate([rule("consumption", 10, period=1)], [meter(1)], [second, first],
                      now=datetime(2026, 10, 25, 2, 30, fold=1))[0]
    assert result["value"] == 20
    assert result["covered_days"] == pytest.approx(20 / 1440)
    assert result["level"] == "warning"


def test_incomplete_windows_and_missing_comparison_are_explicit():
    readings = [reading(1, 1, TODAY - timedelta(days=10), 0), reading(2, 1, TODAY, 100)]
    result = evaluate([rule("consumption", 20, period=30)], [meter(1)], readings, TODAY)[0]
    assert result["partial"] is True
    assert result["covered_days"] == 10
    assert "Zeitraum unvollständig" in result["message"]
    comparison = evaluate([rule("increase", 10, period=30)], [meter(1)], readings, TODAY)[0]
    assert comparison["level"] == "no_data"
    assert comparison["value"] is None


def test_temperature_checks_use_latest_measured_value_with_negative_thresholds():
    sensor = meter(1, type_="Temperatur")
    sensor.unit = "°C"
    readings = [reading(1, 1, TODAY - timedelta(days=1), -5), reading(2, 1, TODAY, 20),
                reading(3, 1, TODAY, -3), reading(4, 1, TODAY + timedelta(days=1), 100)]
    readings[1].reading_time = time(7)
    readings[2].reading_time = time(19)
    low, high = evaluate([rule("temperature_low", -1, -2), rule("temperature_high", 10, 30, id=2)],
                         [sensor], readings, now=datetime.combine(TODAY, time(20)))
    assert low["level"] == "critical" and low["value"] == -3
    assert low["measured_at"] == f"{TODAY.isoformat()}T19:00:00"
    assert "19:00" in low["message"]
    assert high["level"] == "ok" and high["value"] == -3
    earlier = evaluate([rule("temperature_high", 10)], [sensor], readings,
                       now=datetime.combine(TODAY, time(12)))[0]
    assert earlier["value"] == 20
    assert evaluate([rule("temperature_high", 10)], [sensor], [], TODAY)[0]["level"] == "no_data"


def test_annual_increase_compares_consecutive_yearly_differences():
    readings = [
        reading(1, 1, TODAY - timedelta(days=730), 0),
        reading(2, 1, TODAY - timedelta(days=365), 730),
        reading(3, 1, TODAY, 2190),
    ]
    result = evaluate([rule("annual_increase", 50, 150)], [meter(1)], readings, TODAY)[0]
    assert result["value"] == 100
    assert result["level"] == "warning"
    assert result["period_days"] == 365


def test_increase_low_and_overdue():
    readings = [reading(1, 1, TODAY - timedelta(days=60), 0), reading(2, 1, TODAY - timedelta(days=30), 100),
                reading(3, 1, TODAY, 300)]
    increase = evaluate([rule("increase", 50, 150)], [meter(1)], readings, TODAY)[0]
    assert increase["value"] == 100 and increase["level"] == "warning"
    low = evaluate([rule("low", 500, 250)], [meter(1)], readings, TODAY)[0]
    assert low["level"] == "critical"
    overdue = evaluate([rule("overdue", 10, 100)], [meter(1)], [reading(1, 1, TODAY - timedelta(days=40), 1)], TODAY)[0]
    assert overdue["level"] == "warning" and overdue["value"] == 40


def test_meter_rule_overrides_type_rule_and_inactive_meters_are_skipped():
    readings = [reading(1, 1, TODAY - timedelta(days=30), 0), reading(2, 1, TODAY, 300)]
    rules = [rule("consumption", 100, scope="type", meter_id=None, meter_type="strom", id=1),
             rule("consumption", 100, enabled=False, id=2)]
    assert evaluate(rules, [meter(1)], readings, TODAY) == []
    assert evaluate(rules[:1], [meter(1)], readings, TODAY)[0]["level"] == "warning"
    assert evaluate(rules[:1], [meter(1, active=False)], readings, TODAY) == []


def test_replacement_chain_adds_consumption():
    old = meter(1, active=False)
    new = meter(2, replaces=1)
    readings = [reading(1, 1, TODAY - timedelta(days=20), 100), reading(2, 1, TODAY - timedelta(days=10), 150, True),
                reading(3, 2, TODAY - timedelta(days=10), 0, True), reading(4, 2, TODAY, 70)]
    result = evaluate([rule("consumption", 100, meter_id=2)], [old, new], readings, TODAY)
    assert result[0]["value"] == 120 and result[0]["level"] == "warning"


def test_rules_api_dashboard_and_permissions():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {login(client, 'admin@example.com', 'Admin-Test-Password-1')}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        created = client.post("/api/meters", headers=headers, json={
            "name": "Alarmstrom", "meter_number": f"AL-{uuid4().hex[:8]}", "meter_type": "Strom",
            "location": "Heizungskeller", "unit": "kWh"})
        assert created.status_code == 201, created.text
        meter_id = created.json()["id"]
        for day, value in ((date.today() - timedelta(days=10), "0"), (date.today(), "500")):
            assert client.post(f"/api/meters/{meter_id}/readings", headers=headers,
                               data={"reading_date": day.isoformat(), "value": value}).status_code == 201
        body = {"scope": "meter", "meter_id": meter_id, "check_type": "consumption", "period_days": 30,
                "warn_threshold": 100, "critical_threshold": 400}
        rule_response = client.post("/api/meter-alert-rules", headers=headers, json=body)
        assert rule_response.status_code == 201, rule_response.text
        assert client.post("/api/meter-alert-rules", headers=headers, json=body).status_code == 409
        assert client.post("/api/meter-alert-rules", headers=headers, json={**body, "critical_threshold": 50}).status_code == 422
        assert client.post("/api/meter-alert-rules", headers=headers, json={
            "scope": "type", "meter_type": "Unbekannt", "check_type": "overdue", "warn_threshold": 5}).status_code == 422
        alert_response = client.get("/api/meters/alerts", headers=headers)
        assert alert_response.status_code == 200, alert_response.text
        alerts = alert_response.json()["alerts"]
        assert any(entry["meter_id"] == meter_id and entry["level"] == "critical" for entry in alerts)
        dashboard = client.get("/api/dashboard", headers=headers).json()
        assert any(entry["meter_id"] == meter_id for entry in dashboard["meter_alerts"])
        assert dashboard["meter_data_gaps"] >= 1
        updated = client.patch(f"/api/meter-alert-rules/{rule_response.json()['id']}", headers=headers,
                               json={**body, "enabled": False})
        assert updated.status_code == 200
        assert not any(entry["meter_id"] == meter_id for entry in client.get("/api/meters/alerts", headers=headers).json()["alerts"])
        annual = client.post("/api/meter-alert-rules", headers=headers, json={
            "scope": "meter", "meter_id": meter_id, "check_type": "annual_increase",
            "warn_threshold": 20,
        })
        assert annual.status_code == 201, annual.text
        assert annual.json()["period_days"] == 365
        assert client.post("/api/meter-alert-rules", headers=headers, json={
            "scope": "meter", "meter_id": meter_id, "check_type": "temperature_low",
            "warn_threshold": -1, "critical_threshold": -3,
        }).status_code == 422
        sensor = client.post("/api/meters", headers=headers, json={
            "name": "Fühler", "meter_number": "", "meter_type": "Temperatur",
            "location": "Heizungskeller", "unit": "°C",
        })
        assert sensor.status_code == 201, sensor.text
        sensor_id = sensor.json()["id"]
        assert client.post(f"/api/meters/{sensor_id}/readings", headers=headers, data={
            "reading_date": (date.today() - timedelta(days=1)).isoformat(), "reading_time": "08:00", "value": "-4",
        }).status_code == 201
        temperature = client.post("/api/meter-alert-rules", headers=headers, json={
            "scope": "meter", "meter_id": sensor_id, "check_type": "temperature_low",
            "warn_threshold": -1, "critical_threshold": -3,
        })
        assert temperature.status_code == 201, temperature.text
        status = client.get("/api/meters/alerts", headers=headers).json()["alerts"]
        assert any(entry["meter_id"] == sensor_id and entry["level"] == "critical" and entry["value"] == -4 for entry in status)
        assert client.delete(f"/api/meter-alert-rules/{rule_response.json()['id']}", headers=headers).status_code == 204
        assert client.delete(f"/api/meter-alert-rules/{annual.json()['id']}", headers=headers).status_code == 204
        assert client.delete(f"/api/meter-alert-rules/{temperature.json()['id']}", headers=headers).status_code == 204
        remaining = client.get("/api/meter-alert-rules", headers=headers).json()
        assert not any(rule["id"] in {rule_response.json()["id"], annual.json()["id"], temperature.json()["id"]} for rule in remaining)
