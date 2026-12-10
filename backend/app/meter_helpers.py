"""Meter output and validation helpers, split out of main.py."""

from . import main as _main  # noqa: F401
from .main import *  # noqa: F401,F403


def meter_reading_output(readings: list[MeterReading]):
    from .meter_time import time_options
    from .meter_measurements import reading_difference
    def key(row):
        options = time_options(row.reading_date, row.reading_time)
        option = next((entry for entry in options if entry["fold"] == row.reading_fold), None)
        return (option["instant"] if option else datetime.max.replace(tzinfo=timezone.utc), row.id)
    ordered = sorted(readings, key=key)
    result = []
    previous_value = None
    for reading in ordered:
        value = Decimal(reading.value)
        try:
            difference = reading_difference(previous_value, value, reading.rollover_modulus)
        except ValueError:
            difference = None
        offset = next((option["offset"] for option in time_options(reading.reading_date, reading.reading_time)
                       if option["fold"] == reading.reading_fold), None)
        result.append({
            "id": reading.id,
            "meter_id": reading.meter_id,
            "reading_date": reading.reading_date,
            "reading_time": reading.reading_time,
            "reading_fold": reading.reading_fold,
            "reading_ambiguous": len(time_options(reading.reading_date, reading.reading_time)) > 1,
            "reading_offset": offset,
            "value": value,
            "rollover_modulus": reading.rollover_modulus,
            "previous_value": previous_value if offset is not None else None,
            "difference": difference if offset is not None else None,
            "created_by": reading.created_by,
            "is_replacement_reading": reading.is_replacement_reading,
            "photos": [{"id": photo.id, "original_filename": photo.original_filename} for photo in reading.photos],
        })
        previous_value = value if result[-1]["reading_offset"] is not None else previous_value
    return list(reversed(result))


def meter_output(meter: Meter):
    from .meter_time import time_options
    ordered = meter_reading_output(meter.readings)
    latest = next((entry for entry in ordered if entry["reading_offset"] is not None), None)
    current_time = datetime.now(timezone.utc)
    temperature_status, temperature_age_hours = None, None
    if meter.unit == "°C" or "temperatur" in meter.meter_type.casefold():
        past = next((entry for entry in ordered if any(
            option["fold"] == entry["reading_fold"] and option["instant"] <= current_time
            for option in time_options(entry["reading_date"], entry["reading_time"]))), None)
        latest = past
        if past:
            instant = next(option["instant"] for option in time_options(past["reading_date"], past["reading_time"])
                           if option["fold"] == past["reading_fold"])
            temperature_age_hours = (current_time - instant).total_seconds() / 3600
            temperature_status = "stale" if temperature_age_hours >= meter.temperature_stale_hours else "fresh"
        else:
            temperature_status = "no_data"
    return {
        "id": meter.id,
        "name": meter.name,
        "meter_number": meter.meter_number,
        "meter_type": meter.meter_type,
        "building": meter.building,
        "installation_location": meter.installation_location,
        "location": meter.installation_location,
        "unit": meter.unit,
        "temperature_stale_hours": meter.temperature_stale_hours,
        "temperature_status": temperature_status,
        "temperature_age_hours": temperature_age_hours,
        "is_active": meter.is_active,
        "replaces_meter_id": meter.replaces_meter_id,
        "replacement_date": meter.replacement_date,
        "replaced_at": meter.replaced_at,
        "latest_reading": latest["value"] if latest else None,
        "latest_reading_date": latest["reading_date"] if latest else None,
        "latest_reading_time": latest["reading_time"] if latest else None,
        "latest_reading_fold": latest["reading_fold"] if latest else None,
        "latest_reading_offset": latest["reading_offset"] if latest else None,
        "latest_reading_ambiguous": latest["reading_ambiguous"] if latest else False,
    }


def stale_temperature_count(db):
    return sum(meter_output(meter)["temperature_status"] == "stale"
               for meter in db.scalars(scoped_query(db, Meter).where(Meter.is_active.is_(True)))
               if meter.unit == "°C" or "temperatur" in meter.meter_type.casefold())


def validate_meter_configuration(db: Session, body: MeterInput):
    community = db.get(CommunityRecord, db.info["community_id"])
    details = community_data(community)
    configured = details["meter_types"]
    if not meter_pair_is_configured(configured, body.meter_type, body.unit):
        raise HTTPException(
            status_code=422,
            detail="Diese Zählerart und Einheit sind in den WEG-Stammdaten nicht konfiguriert.",
        )
    building_names = [building["name"] for building in details["buildings"]]
    if building_names and (
        not body.building
        or not any(name.casefold() == body.building.casefold() for name in building_names)
    ):
        raise HTTPException(status_code=422, detail="Bitte ein Gebäude aus den WEG-Stammdaten auswählen.")
    if body.building and not any(name.casefold() == body.building.casefold() for name in building_names):
        raise HTTPException(status_code=422, detail="Das ausgewählte Gebäude ist nicht in den WEG-Stammdaten konfiguriert.")
    if not any(location.casefold() == body.installation_location.casefold()
               for location in details["installation_locations"]):
        raise HTTPException(status_code=422, detail="Bitte einen Einbauort aus den WEG-Stammdaten auswählen.")


def validate_existing_meter_buildings(db: Session, community_id: int, buildings: list[BuildingInput]):
    configured_names = {building.name.casefold() for building in buildings}
    for meter in db.scalars(scoped_query(db, Meter)):
        if meter.building and meter.building.casefold() not in configured_names:
            raise HTTPException(
                status_code=409,
                detail=f"Das Gebäude von „{meter.name}“ wird noch verwendet und kann nicht entfernt oder umbenannt werden.",
            )


def validate_existing_meter_installation_locations(db: Session, locations: list[str]):
    configured_locations = {location.casefold() for location in locations}
    for meter in db.scalars(scoped_query(db, Meter)):
        if meter.installation_location and meter.installation_location.casefold() not in configured_locations:
            raise HTTPException(
                status_code=409,
                detail=f"Der Einbauort von „{meter.name}“ wird noch verwendet und kann nicht entfernt werden.",
            )
