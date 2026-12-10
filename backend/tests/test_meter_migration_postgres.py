import os
from datetime import date, time

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient


def test_postgres_meter_migration_preserves_data_and_is_idempotent(monkeypatch):
    database_url = os.getenv("BEIRATIO_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("BEIRATIO_TEST_POSTGRES_URL must point to a dedicated empty test database")
    from app import main

    engine = create_engine(database_url)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    try:
        main.seed_database()
        with main.SessionLocal() as db:
            community = db.scalar(select(main.CommunityRecord).order_by(main.CommunityRecord.id))
            meter = main.Meter(community_id=community.id, name="Migrationstest", meter_number="TEST-1",
                meter_type="Strom", installation_location="Heizungskeller", unit="kWh")
            db.add(meter)
            db.flush()
            db.add(main.MeterReading(community_id=community.id, meter_id=meter.id,
                reading_date=date(2026, 10, 25), reading_time=time(2, 30), value=10, created_by="test"))
            meter_id = meter.id
            db.commit()
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE meter_readings DROP CONSTRAINT uq_meter_reading_timestamp_fold"))
            connection.execute(text("ALTER TABLE meter_readings DROP COLUMN reading_fold"))
            connection.execute(text("ALTER TABLE meter_readings DROP COLUMN rollover_modulus"))
            connection.execute(text("ALTER TABLE meters DROP COLUMN temperature_stale_hours"))
            connection.execute(text(
                "ALTER TABLE meter_readings ADD CONSTRAINT uq_meter_reading_timestamp UNIQUE (meter_id, reading_date, reading_time)"))
            connection.execute(text("ALTER TABLE meters ALTER COLUMN meter_number SET NOT NULL"))
        main.seed_database()
        main.seed_database()
        assert ("meter_id", "reading_date", "reading_time", "reading_fold") in {
            tuple(item["column_names"]) for item in inspect(engine).get_unique_constraints("meter_readings")}
        with main.SessionLocal() as db:
            meter = db.get(main.Meter, meter_id)
            reading = db.scalar(select(main.MeterReading).where(main.MeterReading.meter_id == meter_id))
            assert reading.value == 10 and reading.reading_fold == 1
            assert reading.rollover_modulus is None
            assert meter.temperature_stale_hours == 24
            db.add(main.MeterReading(community_id=meter.community_id, meter_id=meter_id,
                reading_date=reading.reading_date, reading_time=reading.reading_time,
                reading_fold=0, value=9, created_by="test"))
            db.add(main.MeterReading(community_id=meter.community_id, meter_id=meter_id,
                reading_date=date(2026, 10, 26), reading_time=time(10), value=5,
                rollover_modulus=100, created_by="test"))
            db.commit()
            readings = list(db.scalars(select(main.MeterReading).where(main.MeterReading.meter_id == meter_id)))
            assert len(readings) == 3
            assert main.meter_reading_output(readings)[0]["difference"] == 95
            rollover_id = next(item.id for item in readings if item.rollover_modulus is not None)
            community_id = meter.community_id
        with TestClient(main.app) as client:
            login = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"})
            assert login.status_code == 200, login.text
            headers = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Community-ID": str(community_id)}
            correction = client.patch(f"/api/meters/readings/{rollover_id}", headers=headers, json={
                "reading_date": "2026-10-26", "reading_time": "10:00", "reading_fold": 0,
                "value": "6", "rollover_modulus": "100", "expected_date": "2026-10-26",
                "expected_time": "10:00", "expected_fold": 0, "expected_value": "5", "expected_rollover_modulus": "100",
            })
            assert correction.status_code == 200, correction.text
            assert correction.json()["difference"] == 96
    finally:
        engine.dispose()
