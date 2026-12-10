"""Meter routes, split out of main.py."""

from fastapi import Response

from .. import main as _main
from ..main import *  # noqa: F401,F403
from ..meter_alerts import CHECK_LABELS, TEMPERATURE_CHECKS, MeterAlertRuleInput, alerts_only, evaluate_community
from ..meter_time import meter_zone, resolve_time, time_options
from ..meter_measurements import reading_difference


def resolved_time(day, clock, fold):
    try:
        return resolve_time(day, clock, fold)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def reading_instant(row):
    try:
        return resolve_time(row.reading_date, row.reading_time, row.reading_fold)["instant"]
    except ValueError as error:
        raise HTTPException(status_code=409, detail="Eine gespeicherte Messzeit ist wegen der Zeitumstellung ungültig und muss korrigiert werden.") from error


@app.get("/api/meters/time-options")
def meter_time_options(reading_date: date, reading_time: time, _: User = Depends(require_permission("meters", "view"))):
    return {"timezone": str(meter_zone()), "options": [
        {"fold": option["fold"], "offset": option["offset"]} for option in time_options(reading_date, reading_time)]}


def rule_output(rule: MeterAlertRule, meters_by_id: dict):
    meter = meters_by_id.get(rule.meter_id)
    return {
        "id": rule.id, "name": rule.name, "scope": rule.scope, "meter_id": rule.meter_id,
        "meter_label": f"{meter.name} ({meter.meter_number or 'ohne Nummer'})" if meter else "", "meter_type": rule.meter_type,
        "check_type": rule.check_type, "check_label": CHECK_LABELS[rule.check_type], "period_days": rule.period_days,
        "warn_threshold": rule.warn_threshold, "critical_threshold": rule.critical_threshold,
        "enabled": rule.enabled, "notify_email": rule.notify_email,
    }


def validate_alert_rule(db: Session, body: MeterAlertRuleInput):
    if body.scope == "meter":
        meter = scoped_record(db, Meter, body.meter_id)
        if meter is None or not meter.is_active:
            raise HTTPException(status_code=422, detail="Zähler nicht gefunden oder bereits ersetzt.")
        if body.check_type in TEMPERATURE_CHECKS and meter.unit != "°C":
            raise HTTPException(status_code=422, detail="Temperaturregeln benötigen einen Fühler mit der Einheit °C.")
        return
    types = {entry["name"].casefold(): entry for entry in community_data(db.get(CommunityRecord, db.info["community_id"]))["meter_types"]}
    selected_type = types.get(body.meter_type.casefold())
    if selected_type is None:
        raise HTTPException(status_code=422, detail="Diese Zählerart ist in den WEG-Stammdaten nicht konfiguriert.")
    if body.check_type in TEMPERATURE_CHECKS and any(unit != "°C" for unit in selected_type["units"]):
        raise HTTPException(status_code=422, detail="Temperaturregeln benötigen eine Zählerart ausschließlich mit der Einheit °C.")
    body.meter_type = selected_type["name"]


def ensure_unique_rule(db: Session, body: MeterAlertRuleInput, rule_id: int | None = None):
    query = scoped_query(db, MeterAlertRule).where(
        MeterAlertRule.scope == body.scope, MeterAlertRule.check_type == body.check_type,
        MeterAlertRule.period_days == body.period_days)
    query = query.where(MeterAlertRule.meter_id == body.meter_id) if body.scope == "meter" else query.where(
        func.lower(MeterAlertRule.meter_type) == body.meter_type.casefold())
    if rule_id is not None:
        query = query.where(MeterAlertRule.id != rule_id)
    if db.scalar(query.limit(1)) is not None:
        raise HTTPException(status_code=409, detail="Für dieses Ziel gibt es bereits eine Regel mit gleicher Prüfart und gleichem Zeitraum.")


@app.get("/api/meter-alert-rules")
def list_meter_alert_rules(db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("meters", "view"))):
    meters_by_id = {meter.id: meter for meter in db.scalars(scoped_query(db, Meter))}
    return [rule_output(rule, meters_by_id) for rule in db.scalars(scoped_query(db, MeterAlertRule).order_by(MeterAlertRule.id))]


@app.post("/api/meter-alert-rules", status_code=201)
def create_meter_alert_rule(body: MeterAlertRuleInput, db: Session = Depends(get_scoped_db),
                            user: User = Depends(require_permission("meters", "create"))):
    validate_alert_rule(db, body)
    ensure_unique_rule(db, body)
    rule = MeterAlertRule(**body.model_dump(), community_id=db.info["community_id"])
    db.add(rule)
    db.flush()
    _main.record_audit(db, user, "create", "meter_alert_rule", rule.id, json.dumps(body.model_dump(mode="json"), ensure_ascii=False))
    db.commit()
    db.refresh(rule)
    return rule_output(rule, {meter.id: meter for meter in db.scalars(scoped_query(db, Meter))})


@app.patch("/api/meter-alert-rules/{rule_id}")
def update_meter_alert_rule(rule_id: int, body: MeterAlertRuleInput, db: Session = Depends(get_scoped_db),
                            user: User = Depends(require_permission("meters", "edit"))):
    rule = scoped_record(db, MeterAlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Regel nicht gefunden")
    validate_alert_rule(db, body)
    ensure_unique_rule(db, body, rule_id)
    for key, value in body.model_dump().items():
        setattr(rule, key, value)
    _main.record_audit(db, user, "update", "meter_alert_rule", rule.id, json.dumps(body.model_dump(mode="json"), ensure_ascii=False))
    db.commit()
    db.refresh(rule)
    return rule_output(rule, {meter.id: meter for meter in db.scalars(scoped_query(db, Meter))})


@app.delete("/api/meter-alert-rules/{rule_id}", status_code=204)
def delete_meter_alert_rule(rule_id: int, db: Session = Depends(get_scoped_db),
                            user: User = Depends(require_permission("meters", "delete"))):
    rule = scoped_record(db, MeterAlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Regel nicht gefunden")
    _main.record_audit(db, user, "delete", "meter_alert_rule", rule.id, rule.name or rule.check_type)
    db.delete(rule)
    db.commit()


@app.get("/api/meters/alerts")
def meter_alerts(response: Response, db: Session = Depends(get_scoped_db),
                 _: User = Depends(require_permission("meters", "view"))):
    response.headers["Cache-Control"] = "no-store"
    results = evaluate_community(db, db.info["community_id"])
    return {"results": results, "alerts": alerts_only(results)}


@app.get("/api/meters/temperature-status")
def meter_temperature_status(response: Response, db: Session = Depends(get_scoped_db),
                             _: User = Depends(require_permission("meters", "view"))):
    response.headers["Cache-Control"] = "no-store"
    return {"stale_count": stale_temperature_count(db)}


@app.get("/api/meters")
def list_meters(db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("meters", "view"))):
    return [meter_output(meter) for meter in db.scalars(scoped_query(db, Meter).order_by(Meter.name, Meter.id))]


@app.get("/api/meters/overview")
def meter_overview(date_from: date, date_to: date, db: Session = Depends(get_scoped_db),
                   _: User = Depends(require_permission("meters", "view"))):
    if date_from > date_to:
        raise HTTPException(status_code=422, detail="Der Zeitraum ist ungültig.")
    meters = list(db.scalars(scoped_query(db, Meter).order_by(Meter.id)))
    meters_by_id = {meter.id: meter for meter in meters}
    readings_by_meter: dict[int, list[MeterReading]] = {meter.id: [] for meter in meters}
    for reading in db.scalars(select(MeterReading).where(
        MeterReading.community_id == db.info["community_id"],
    ).order_by(MeterReading.meter_id, MeterReading.reading_date, MeterReading.reading_time, MeterReading.id)):
        readings_by_meter.setdefault(reading.meter_id, []).append(reading)
    for entries in readings_by_meter.values():
        entries.sort(key=reading_instant)

    successors: dict[int, int] = {}
    for meter in meters:
        if meter.replaces_meter_id is not None:
            successors[meter.replaces_meter_id] = meter.id

    results = []
    for current in (meter for meter in meters if meter.is_active):
        lineage = []
        seen = set()
        cursor = current
        while cursor.id not in seen:
            seen.add(cursor.id)
            lineage.append(cursor)
            if cursor.replaces_meter_id is None or cursor.replaces_meter_id not in meters_by_id:
                break
            cursor = meters_by_id[cursor.replaces_meter_id]
        lineage.reverse()
        total = Decimal(0)
        total_intervals = 0
        segments = []
        for meter in lineage:
            segment_total = Decimal(0)
            interval_count = 0
            for reading in meter_reading_output(readings_by_meter.get(meter.id, [])):
                if date_from < reading["reading_date"] <= date_to and reading["difference"] is not None:
                    segment_total += reading["difference"]
                    interval_count += 1
            total += segment_total
            total_intervals += interval_count
            segments.append({
                "meter_number": meter.meter_number or "",
                "is_active": meter.is_active,
                "difference": segment_total if interval_count else None,
                "reading_intervals": interval_count,
            })
        results.append({
            "meter_id": current.id,
            "name": current.name,
            "meter_number": current.meter_number or "",
            "meter_type": current.meter_type,
            "building": current.building,
            "installation_location": current.installation_location,
            "unit": current.unit,
            "difference": total if total_intervals else None,
            "reading_intervals": total_intervals,
            "segments": segments,
        })
    return {"date_from": date_from, "date_to": date_to, "meters": results}


@app.post("/api/meters", status_code=201)
def create_meter(body: MeterInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("meters", "create"))):
    validate_meter_configuration(db, body)
    meter = Meter(**body.model_dump(), community_id=db.info["community_id"])
    db.add(meter)
    try:
        db.flush()
        _main.record_audit(db, user, "create", "meter", meter.id, meter.meter_number or meter.name)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Diese Zählernummer ist in der WEG bereits erfasst") from error
    db.refresh(meter)
    return meter_output(meter)


@app.patch("/api/meters/{meter_id}")
def update_meter(meter_id: int, body: MeterInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("meters", "edit"))):
    meter = scoped_record(db, Meter, meter_id)
    if not meter:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden")
    if not meter.is_active:
        raise HTTPException(status_code=409, detail="Ein ersetzter Zähler kann nicht mehr geändert werden.")
    if meter.replaces_meter_id is not None and (
        body.meter_type.casefold() != meter.meter_type.casefold()
        or body.unit.casefold() != meter.unit.casefold()
    ):
        raise HTTPException(status_code=409, detail="Zählerart und Einheit bleiben innerhalb einer Wechselkette erhalten.")
    is_temperature = body.unit == "°C" or "temperatur" in body.meter_type.casefold()
    if is_temperature and any(reading.rollover_modulus is not None for reading in meter.readings):
        raise HTTPException(status_code=409, detail="Ein Zähler mit Überlauf kann nicht als Temperaturfühler gespeichert werden.")
    if not is_temperature and any(reading.value < 0 for reading in meter.readings):
        raise HTTPException(status_code=409, detail="Negative Temperaturmesswerte müssen vor einer Änderung der Zählerart korrigiert werden.")
    validate_meter_configuration(db, body)
    before = {key: getattr(meter, key) for key in MeterInput.model_fields}
    for key, value in body.model_dump().items():
        setattr(meter, key, value)
    try:
        _main.record_audit(db, user, "update", "meter", meter.id, json.dumps({"before": before, "after": body.model_dump()}, ensure_ascii=False))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Diese Zählernummer ist in der WEG bereits erfasst") from error
    db.refresh(meter)
    return meter_output(meter)


@app.post("/api/meters/{meter_id}/replace", status_code=201)
def replace_meter(meter_id: int, body: MeterReplacementInput, db: Session = Depends(get_scoped_db),
                  user: User = Depends(require_permission("meters", "edit"))):
    old_meter = db.scalar(scoped_query(db, Meter).where(Meter.id == meter_id).with_for_update())
    if not old_meter:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden")
    if not old_meter.is_active:
        raise HTTPException(status_code=409, detail="Dieser Zähler wurde bereits ersetzt.")
    if db.scalar(select(Meter.id).where(
        Meter.replaces_meter_id == old_meter.id, Meter.community_id == db.info["community_id"],
    )) is not None:
        raise HTTPException(status_code=409, detail="Für diesen Zähler ist bereits ein Ersatz angelegt.")
    all_readings = list(db.scalars(select(MeterReading).where(
        MeterReading.meter_id == old_meter.id,
        MeterReading.community_id == db.info["community_id"],
    )))
    latest = max(all_readings, key=reading_instant, default=None)
    resolved = resolved_time(body.replacement_date, body.replacement_time, body.replacement_fold)
    timestamp = resolved["instant"]
    if latest and timestamp < reading_instant(latest):
        raise HTTPException(status_code=422, detail="Der Wechselzeitpunkt darf nicht vor der letzten Ablesung des alten Zählers liegen.")
    existing_reading = latest if latest and timestamp == reading_instant(latest) else None
    if existing_reading and existing_reading.is_replacement_reading:
        raise HTTPException(status_code=409, detail="Zu diesem Zeitpunkt ist bereits ein Zählerwechsel erfasst.")
    if existing_reading and not body.confirm_existing_reading:
        raise HTTPException(status_code=409, detail="Zu diesem Zeitpunkt existiert ein Messwert. Bitte die Übernahme ausdrücklich bestätigen.")
    if existing_reading and (body.expected_reading_id != existing_reading.id or body.expected_reading_value != existing_reading.value
                             or body.expected_reading_rollover_modulus != existing_reading.rollover_modulus):
        raise HTTPException(status_code=409, detail="Der vorhandene Messwert wurde geändert. Bitte neu laden und erneut bestätigen.")
    rollover_modulus = body.old_rollover_modulus if "old_rollover_modulus" in body.model_fields_set else (
        existing_reading.rollover_modulus if existing_reading else None)
    check_reading_plausibility(db, old_meter, timestamp, body.old_end_value, body.confirm_decrease,
                               existing_reading.id if existing_reading else None, rollover_modulus)
    validate_rollover_sequence(db, old_meter, exclude_id=existing_reading.id if existing_reading else None,
                               candidate=(timestamp, body.old_end_value, rollover_modulus))

    new_meter = Meter(
        name=old_meter.name,
        meter_number=body.new_meter_number,
        meter_type=old_meter.meter_type,
        building=old_meter.building,
        installation_location=old_meter.installation_location,
        unit=old_meter.unit,
        community_id=db.info["community_id"],
        replaces_meter_id=old_meter.id,
        replacement_date=body.replacement_date,
    )
    old_meter.is_active = False
    old_meter.replaced_at = body.replacement_date
    if existing_reading:
        before_value = str(existing_reading.value)
        existing_reading.value = body.old_end_value
        existing_reading.rollover_modulus = rollover_modulus
        existing_reading.is_replacement_reading = True
        old_end_reading = existing_reading
    else:
        old_end_reading = MeterReading(
            meter_id=old_meter.id, community_id=db.info["community_id"],
            reading_date=body.replacement_date, reading_time=body.replacement_time, reading_fold=resolved["fold"],
            value=body.old_end_value, rollover_modulus=rollover_modulus,
            created_by=user.email, is_replacement_reading=True,
        )
    new_start_reading = MeterReading(
        meter_id=new_meter.id, community_id=db.info["community_id"],
        reading_date=body.replacement_date, reading_time=body.replacement_time, reading_fold=resolved["fold"], value=body.new_start_value,
        created_by=user.email, is_replacement_reading=True,
    )
    db.add(new_meter)
    try:
        db.flush()
        new_start_reading.meter_id = new_meter.id
        db.add(new_start_reading)
        if existing_reading is None:
            db.add(old_end_reading)
        db.flush()
        _main.record_audit(
            db, user, "replace", "meter", old_meter.id,
            json.dumps({
                "new_meter_id": new_meter.id, "old_end_value": str(body.old_end_value),
                "new_start_value": str(body.new_start_value), "replacement_date": body.replacement_date.isoformat(),
                "replacement_time": body.replacement_time.isoformat(),
                "replacement_fold": resolved["fold"],
                "old_rollover_modulus": str(rollover_modulus) if rollover_modulus is not None else None,
                "overwritten_reading": {"id": existing_reading.id, "before_value": before_value} if existing_reading else None,
            }, ensure_ascii=False),
        )
        _main.record_audit(db, user, "create", "meter", new_meter.id, new_meter.meter_number or new_meter.name)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Diese Zählernummer ist in der WEG bereits erfasst") from error
    db.refresh(new_meter)
    return meter_output(new_meter)


def replacement_boundaries(db, old_meter, lock=False):
    query = select(Meter).where(Meter.community_id == old_meter.community_id, Meter.replaces_meter_id == old_meter.id)
    if lock:
        query = query.with_for_update()
    successor = db.scalar(query)
    if not successor or not old_meter.replaced_at or not successor.replacement_date:
        raise HTTPException(status_code=404, detail="Zählerwechsel nicht gefunden.")
    def boundary(meter, day, descending):
        query = select(MeterReading).where(MeterReading.meter_id == meter.id,
            MeterReading.community_id == old_meter.community_id, MeterReading.is_replacement_reading.is_(True),
            MeterReading.reading_date == day)
        if lock:
            query = query.with_for_update()
        rows = list(db.scalars(query))
        def boundary_key(row):
            try:
                return reading_instant(row)
            except HTTPException:
                return datetime.combine(row.reading_date, row.reading_time, tzinfo=timezone.utc)
        return (max if descending else min)(rows, key=boundary_key, default=None)
    end = boundary(old_meter, old_meter.replaced_at, True)
    start = boundary(successor, successor.replacement_date, False)
    if end is None or start is None:
        raise HTTPException(status_code=409, detail="Die Wechselstände sind unvollständig; eine Korrektur ist nicht möglich.")
    return successor, end, start


def boundary_data(reading):
    return {"id": reading.id, "reading_date": reading.reading_date, "reading_time": reading.reading_time,
            "reading_fold": reading.reading_fold, "value": reading.value, "rollover_modulus": reading.rollover_modulus}


@app.get("/api/meters/{meter_id}/replacement")
def get_meter_replacement(meter_id: int, db: Session = Depends(get_scoped_db),
                          _: User = Depends(require_permission("meters", "view"))):
    meter = scoped_record(db, Meter, meter_id)
    if meter is None:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden.")
    successor, end, start = replacement_boundaries(db, meter)
    return {"new_meter_id": successor.id, "new_meter_number": successor.meter_number,
            "end": boundary_data(end), "start": boundary_data(start)}


@app.patch("/api/meters/{meter_id}/replacement")
def correct_meter_replacement(meter_id: int, body: MeterReplacementCorrection, db: Session = Depends(get_scoped_db),
                              user: User = Depends(require_permission("meters", "edit"))):
    meter = db.scalar(scoped_query(db, Meter).where(Meter.id == meter_id).with_for_update())
    if meter is None:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden.")
    successor, end, start = replacement_boundaries(db, meter, lock=True)
    def matches(reading, expected):
        return (reading.id, reading.reading_date, reading.reading_time, reading.reading_fold, reading.value, reading.rollover_modulus) == (
            expected.id, expected.reading_date, expected.reading_time, expected.reading_fold, expected.value, expected.rollover_modulus)
    if not matches(end, body.expected_end) or not matches(start, body.expected_start):
        raise HTTPException(status_code=409, detail="Der Zählerwechsel wurde zwischenzeitlich geändert. Bitte neu laden.")
    resolved = resolved_time(body.replacement_date, body.replacement_time, body.replacement_fold)
    timestamp = resolved["instant"]
    old_readings = list(db.scalars(select(MeterReading).where(MeterReading.meter_id == meter.id, MeterReading.id != end.id)))
    new_readings = list(db.scalars(select(MeterReading).where(MeterReading.meter_id == successor.id, MeterReading.id != start.id)))
    if any(reading_instant(row) >= timestamp for row in old_readings):
        raise HTTPException(status_code=422, detail="Der Wechselzeitpunkt muss nach allen anderen Ständen des alten Zählers liegen.")
    if any(reading_instant(row) <= timestamp for row in new_readings):
        raise HTTPException(status_code=422, detail="Der Wechselzeitpunkt muss vor allen anderen Ständen des neuen Zählers liegen.")
    check_reading_plausibility(db, meter, timestamp, body.old_end_value, body.confirm_decrease, end.id, body.old_rollover_modulus)
    validate_rollover_sequence(db, meter, exclude_id=end.id, candidate=(timestamp, body.old_end_value, body.old_rollover_modulus))
    check_reading_plausibility(db, successor, timestamp, body.new_start_value, body.confirm_decrease, start.id)
    validate_rollover_sequence(db, successor, exclude_id=start.id, candidate=(timestamp, body.new_start_value, None))
    before = {"end": body.expected_end.model_dump(mode="json"), "start": body.expected_start.model_dump(mode="json")}
    end.reading_date = start.reading_date = body.replacement_date
    end.reading_time = start.reading_time = body.replacement_time
    end.reading_fold = start.reading_fold = resolved["fold"]
    end.value, start.value, end.rollover_modulus = body.old_end_value, body.new_start_value, body.old_rollover_modulus
    meter.replaced_at = successor.replacement_date = body.replacement_date
    try:
        _main.record_audit(db, user, "update", "meter_replacement", meter.id, json.dumps({
            "before": before, "after": {"end": boundary_data(end), "start": boundary_data(start)},
        }, ensure_ascii=False, default=str))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Zum Wechselzeitpunkt existiert bereits ein Messwert.") from error
    return {"new_meter_id": successor.id, "new_meter_number": successor.meter_number,
            "end": boundary_data(end), "start": boundary_data(start)}


@app.delete("/api/meters/{meter_id}", status_code=204)
def delete_meter(meter_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("meters", "delete"))):
    meter = scoped_record(db, Meter, meter_id)
    if not meter:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden")
    if meter.readings or db.scalar(select(Meter.id).where(Meter.replaces_meter_id == meter.id).limit(1)):
        raise HTTPException(status_code=409, detail="Zähler hat bereits Ablesungen. Bitte zuerst die Ablesungen löschen.")
    _main.record_audit(db, user, "delete", "meter", meter.id, meter.meter_number or meter.name)
    db.delete(meter)
    db.commit()


@app.get("/api/meters/{meter_id}/readings")
def list_meter_readings(meter_id: int, db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("meters", "view"))):
    meter = scoped_record(db, Meter, meter_id)
    if not meter:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden")
    readings = list(db.scalars(select(MeterReading).where(MeterReading.meter_id == meter.id)))
    return meter_reading_output(readings)


def check_reading_plausibility(db, meter, timestamp, value, confirmed, exclude_id=None, rollover_modulus=None):
    if meter.unit == "°C" or "temperatur" in meter.meter_type.casefold():
        if rollover_modulus is not None:
            raise HTTPException(status_code=422, detail="Für Temperaturmessungen ist kein Zählerüberlauf möglich.")
        return
    readings = db.scalars(select(MeterReading).where(
        MeterReading.meter_id == meter.id, MeterReading.community_id == meter.community_id,
    ))
    before, after = None, None
    for row in readings:
        if row.id == exclude_id:
            continue
        key = reading_instant(row)
        if key < timestamp and (before is None or key > reading_instant(before)):
            before = row
        if key > timestamp and (after is None or key < reading_instant(after)):
            after = row
    if rollover_modulus is not None:
        if before is None:
            raise HTTPException(status_code=422, detail="Für einen Zählerüberlauf ist ein vorheriger Stand erforderlich.")
        try:
            reading_difference(before.value, value, rollover_modulus)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    if after is not None and after.rollover_modulus is not None:
        try:
            reading_difference(value, after.value, after.rollover_modulus)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=f"Der nachfolgende Überlauf wäre ungültig: {error}") from error
    if not confirmed and ((rollover_modulus is None and before is not None and value < before.value)
                          or (after is not None and after.rollover_modulus is None and value > after.value)):
        raise HTTPException(status_code=409, detail="Der Zählerstand fällt gegenüber einer benachbarten Ablesung. Bitte den Rückgang prüfen und ausdrücklich bestätigen.")


def validate_rollover_sequence(db, meter, exclude_id=None, candidate=None):
    entries = [(reading_instant(row), row.value, row.rollover_modulus) for row in db.scalars(
        select(MeterReading).where(MeterReading.meter_id == meter.id, MeterReading.community_id == meter.community_id))
        if row.id != exclude_id]
    if candidate is not None:
        entries.append(candidate)
    entries.sort(key=lambda entry: entry[0])
    previous = None
    for _, value, modulus in entries:
        if modulus is not None:
            if previous is None:
                raise HTTPException(status_code=422, detail="Ein Zählerüberlauf benötigt einen vorherigen Stand.")
            try:
                reading_difference(previous, value, modulus)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=f"Der Zählerüberlauf wäre ungültig: {error}") from error
        previous = value


@app.post("/api/meters/{meter_id}/readings", status_code=201)
async def create_meter_reading(
    meter_id: int,
    reading_date: date = Form(...),
    reading_time: time = Form(time.min),
    reading_fold: int | None = Form(None),
    value: str = Form(...),
    rollover_modulus: str = Form(""),
    confirm_decrease: bool = Form(False),
    images: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_scoped_db),
    user: User = Depends(require_permission("meters", "create")),
):
    meter = db.scalar(scoped_query(db, Meter).where(Meter.id == meter_id).with_for_update())
    if not meter:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden")
    if not meter.is_active:
        raise HTTPException(status_code=409, detail="Ein ersetzter Zähler kann nicht mehr abgelesen werden.")
    if len(images) > 10:
        raise HTTPException(status_code=413, detail="Pro Ablesung sind höchstens 10 Bilder erlaubt")
    try:
        body = MeterReadingInput(reading_date=reading_date, reading_time=reading_time, reading_fold=reading_fold,
                                 value=value.replace(",", "."), rollover_modulus=rollover_modulus.replace(",", ".") if rollover_modulus.strip() else None)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=error.errors(include_context=False)) from error
    if body.value < 0 and meter.unit != "°C" and "temperatur" not in meter.meter_type.casefold():
        raise HTTPException(status_code=422, detail="Negative Messwerte sind nur für Temperaturfühler zulässig.")
    resolved = resolved_time(body.reading_date, body.reading_time, body.reading_fold)
    if meter.replaces_meter_id:
        starts = list(db.scalars(select(MeterReading).where(
            MeterReading.meter_id == meter.id, MeterReading.is_replacement_reading.is_(True),
            MeterReading.reading_date == meter.replacement_date,
        )))
        start = min(starts, key=reading_instant, default=None)
        if start and resolved["instant"] < reading_instant(start):
            raise HTTPException(status_code=422, detail="Der Messzeitpunkt muss nach dem Startstand des Zählers liegen.")
    if db.scalar(select(MeterReading.id).where(
        MeterReading.meter_id == meter.id, MeterReading.reading_date == body.reading_date,
        MeterReading.reading_time == body.reading_time, MeterReading.reading_fold == resolved["fold"],
    ).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="Für diesen Zähler ist zu diesem Zeitpunkt bereits ein Messwert erfasst.")
    check_reading_plausibility(db, meter, resolved["instant"], body.value, confirm_decrease, rollover_modulus=body.rollover_modulus)
    validate_rollover_sequence(db, meter, candidate=(resolved["instant"], body.value, body.rollover_modulus))
    reading = MeterReading(
        meter_id=meter.id, community_id=db.info["community_id"], reading_date=body.reading_date,
        reading_time=body.reading_time, reading_fold=resolved["fold"],
        value=body.value, rollover_modulus=body.rollover_modulus, created_by=user.email,
    )
    saved_paths: list[Path] = []
    size = 0
    try:
        for image in images:
            extension = Path(image.filename or "").suffix.lower()
            media_type = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(extension)
            if not media_type or image.content_type != media_type:
                raise HTTPException(status_code=400, detail="Nur JPG- und PNG-Bilder werden unterstützt")
            stored_name = f"{uuid.uuid4().hex}{extension}"
            destination = UPLOAD_DIR / stored_name
            saved_paths.append(destination)
            image_size = 0
            with destination.open("wb") as output:
                while chunk := await image.read(1024 * 1024):
                    image_size += len(chunk)
                    size += len(chunk)
                    if image_size > 10 * 1024 * 1024 or size > 20 * 1024 * 1024:
                        raise HTTPException(status_code=413, detail="Bilder dürfen einzeln höchstens 10 MiB und zusammen höchstens 20 MiB groß sein")
                    output.write(chunk)
            reading.photos.append(MeterReadingPhoto(
                filename=stored_name, original_filename=(image.filename or "bild")[:255], content_type=media_type,
            ))
        db.add(reading)
        db.flush()
        _main.record_audit(db, user, "create", "meter_reading", reading.id,
                           f"{meter.meter_number or meter.name}: {body.reading_date} {body.reading_time}: {body.value}" +
                           (f", Zählerüberlauf mit Umfang {body.rollover_modulus}" if body.rollover_modulus is not None else ""))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        for path in saved_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="Für diesen Zähler ist zu diesem Zeitpunkt bereits ein Messwert erfasst.") from error
    except Exception:
        db.rollback()
        for path in saved_paths:
            path.unlink(missing_ok=True)
        raise
    finally:
        for image in images:
            await image.close()
    db.refresh(reading)
    readings = list(db.scalars(select(MeterReading).where(MeterReading.meter_id == meter.id)))
    return next(row for row in meter_reading_output(readings) if row["id"] == reading.id)


@app.get("/api/meters/readings/photos/{photo_id}")
def download_meter_reading_photo(photo_id: int, db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("meters", "view"))):
    from fastapi.responses import FileResponse

    photo = db.scalar(select(MeterReadingPhoto).join(MeterReading).where(
        MeterReadingPhoto.id == photo_id, MeterReading.community_id == db.info["community_id"]
    ))
    if not photo:
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")
    path = UPLOAD_DIR / photo.filename
    if path.name != photo.filename or not path.is_file() or path.is_symlink() or path.resolve().parent != UPLOAD_DIR.resolve():
        raise HTTPException(status_code=404, detail="Bilddatei wurde nicht gefunden")
    return FileResponse(path, media_type=photo.content_type, headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})


@app.patch("/api/meters/readings/{reading_id}")
def update_meter_reading(reading_id: int, body: MeterReadingUpdate, db: Session = Depends(get_scoped_db),
                         user: User = Depends(require_permission("meters", "edit"))):
    reading = scoped_record(db, MeterReading, reading_id)
    if reading is None:
        raise HTTPException(status_code=404, detail="Messwert nicht gefunden.")
    meter = db.scalar(scoped_query(db, Meter).where(Meter.id == reading.meter_id).with_for_update())
    if meter is None:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden.")
    reading = db.scalar(scoped_query(db, MeterReading).where(MeterReading.id == reading_id)
                        .execution_options(populate_existing=True).with_for_update())
    if reading is None:
        raise HTTPException(status_code=404, detail="Messwert nicht gefunden.")
    if reading.is_replacement_reading:
        raise HTTPException(status_code=409, detail="Wechselstände können nicht einzeln geändert werden.")
    expected_fold = body.expected_fold
    if expected_fold is None and len(time_options(body.expected_date, body.expected_time)) == 1:
        expected_fold = 0
    if (reading.reading_date, reading.reading_time, reading.reading_fold, reading.value, reading.rollover_modulus) != (
        body.expected_date, body.expected_time, expected_fold, body.expected_value, body.expected_rollover_modulus):
        raise HTTPException(status_code=409, detail="Der Messwert wurde zwischenzeitlich geändert. Bitte neu laden.")
    if body.value < 0 and meter.unit != "°C" and "temperatur" not in meter.meter_type.casefold():
        raise HTTPException(status_code=422, detail="Negative Messwerte sind nur für Temperaturfühler zulässig.")
    resolved = resolved_time(body.reading_date, body.reading_time, body.reading_fold)
    timestamp = resolved["instant"]
    boundaries = list(db.scalars(select(MeterReading).where(
        MeterReading.meter_id == meter.id, MeterReading.is_replacement_reading.is_(True))))
    for boundary in boundaries:
        boundary_time = reading_instant(boundary)
        if meter.replaces_meter_id and boundary.reading_date == meter.replacement_date and timestamp <= boundary_time:
            raise HTTPException(status_code=422, detail="Der Messzeitpunkt muss nach dem Startstand des Zählers liegen.")
        if not meter.is_active and boundary.reading_date == meter.replaced_at and timestamp >= boundary_time:
            raise HTTPException(status_code=422, detail="Der Messzeitpunkt muss vor dem Endstand des Zählers liegen.")
    check_reading_plausibility(db, meter, timestamp, body.value, body.confirm_decrease, reading.id, body.rollover_modulus)
    validate_rollover_sequence(db, meter, exclude_id=reading.id, candidate=(timestamp, body.value, body.rollover_modulus))
    before = {"reading_date": reading.reading_date.isoformat(), "reading_time": reading.reading_time.isoformat(), "reading_fold": reading.reading_fold,
              "value": str(reading.value), "rollover_modulus": str(reading.rollover_modulus) if reading.rollover_modulus is not None else None}
    reading.reading_date, reading.reading_time, reading.reading_fold, reading.value, reading.rollover_modulus = body.reading_date, body.reading_time, resolved["fold"], body.value, body.rollover_modulus
    try:
        _main.record_audit(db, user, "update", "meter_reading", reading.id, json.dumps({
            "before": before, "after": {"reading_date": body.reading_date.isoformat(),
                                         "reading_time": body.reading_time.isoformat(), "reading_fold": resolved["fold"], "value": str(body.value),
                                         "rollover_modulus": str(body.rollover_modulus) if body.rollover_modulus is not None else None},
        }, ensure_ascii=False))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Für diesen Zähler ist zu diesem Zeitpunkt bereits ein Messwert erfasst.") from error
    readings = list(db.scalars(select(MeterReading).where(MeterReading.meter_id == meter.id)))
    return next(row for row in meter_reading_output(readings) if row["id"] == reading.id)


@app.delete("/api/meters/readings/{reading_id}", status_code=204)
def delete_meter_reading(reading_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("meters", "delete"))):
    reading = scoped_record(db, MeterReading, reading_id)
    if not reading:
        raise HTTPException(status_code=404, detail="Zählerstand nicht gefunden")
    if reading.is_replacement_reading:
        raise HTTPException(status_code=409, detail="Ein Wechselstand kann nicht gelöscht werden.")
    meter = db.scalar(scoped_query(db, Meter).where(Meter.id == reading.meter_id).with_for_update())
    if meter is None:
        raise HTTPException(status_code=404, detail="Zähler nicht gefunden.")
    validate_rollover_sequence(db, meter, exclude_id=reading.id)
    paths = [(UPLOAD_DIR / photo.filename, photo.filename) for photo in reading.photos]
    _main.record_audit(db, user, "delete", "meter_reading", reading.id, f"{reading.reading_date}: {reading.value}")
    db.delete(reading)
    db.commit()
    for path, filename in paths:
        if path.name == filename and path.parent.resolve() == UPLOAD_DIR.resolve():
            path.unlink(missing_ok=True)
