"""Zählerüberwachung: Regeln auswerten und Überschreitungen melden (ohne Netzwerk- oder Web-Abhängigkeiten)."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from .models import Meter, MeterAlertRule, MeterReading
from .meter_time import meter_zone, resolve_time
from .meter_measurements import reading_difference

CheckType = Literal["consumption", "daily", "increase", "annual_increase", "low", "overdue", "temperature_high", "temperature_low"]
CHECK_LABELS = {
    "consumption": "Verbrauch im Zeitraum", "daily": "Verbrauch pro Tag", "increase": "Anstieg gegenüber Vorzeitraum",
    "annual_increase": "Anstieg gegenüber Vorjahr",
    "low": "Unterschreitung im Zeitraum", "overdue": "Ablesung überfällig",
    "temperature_high": "Temperatur überschritten", "temperature_low": "Temperatur unterschritten",
}
TEMPERATURE_CHECKS = {"temperature_high", "temperature_low"}
LOWER_CHECKS = {"low", "temperature_low"}


class MeterAlertRuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=120)
    scope: Literal["meter", "type"] = "meter"
    meter_id: int | None = None
    meter_type: str = Field(default="", max_length=80)
    check_type: CheckType = "consumption"
    period_days: int = Field(default=30, ge=1, le=730)
    warn_threshold: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    critical_threshold: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    enabled: bool = True
    notify_email: bool = False

    @model_validator(mode="after")
    def validate_rule(self):
        if self.check_type == "annual_increase":
            self.period_days = 365
        if self.check_type in TEMPERATURE_CHECKS:
            self.period_days = 30
        if self.scope == "meter":
            if self.meter_id is None:
                raise ValueError("Bitte einen Zähler auswählen.")
            self.meter_type = ""
        else:
            if not self.meter_type:
                raise ValueError("Bitte eine Zählerart auswählen.")
            self.meter_id = None
        if self.enabled and self.warn_threshold is None and self.critical_threshold is None:
            raise ValueError("Bitte mindestens einen Schwellwert (Warnung oder Kritisch) angeben.")
        if self.check_type not in TEMPERATURE_CHECKS and any(
            threshold is not None and threshold < 0 for threshold in (self.warn_threshold, self.critical_threshold)
        ):
            raise ValueError("Negative Schwellwerte sind nur bei Temperaturregeln zulässig.")
        if self.warn_threshold is not None and self.critical_threshold is not None:
            if self.check_type in LOWER_CHECKS and self.critical_threshold > self.warn_threshold:
                raise ValueError("Bei Unterschreitung muss die kritische Schwelle kleiner oder gleich der Warnschwelle sein.")
            if self.check_type not in LOWER_CHECKS and self.critical_threshold < self.warn_threshold:
                raise ValueError("Die kritische Schwelle muss größer oder gleich der Warnschwelle sein.")
        return self


def number_text(value, places=2):
    quantized = Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    text = f"{quantized:,.{places}f}".replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")
    return text.rstrip("0").rstrip(",") if "," in text else text


def meter_lineage(meter, meters_by_id):
    lineage, seen, cursor = [], set(), meter
    while cursor.id not in seen:
        seen.add(cursor.id)
        lineage.append(cursor)
        if cursor.replaces_meter_id is None or cursor.replaces_meter_id not in meters_by_id:
            break
        cursor = meters_by_id[cursor.replaces_meter_id]
    lineage.reverse()
    return lineage


def lineage_intervals(lineage, readings_by_meter):
    """Verbrauchsintervalle (Beginn, Ende, Differenz) über die gesamte Wechselkette."""
    intervals = []
    for meter in lineage:
        previous = None
        for reading in readings_by_meter.get(meter.id, []):
            if previous is not None:
                start = meter_instant(previous)
                end = meter_instant(reading)
                if end > start:
                    try:
                        difference = reading_difference(previous.value, reading.value, getattr(reading, "rollover_modulus", None))
                    except ValueError:
                        previous = reading
                        continue
                    intervals.append((start, end, difference))
            previous = reading
    return intervals


def meter_instant(reading):
    return resolve_time(reading.reading_date, getattr(reading, "reading_time", time.min),
                        getattr(reading, "reading_fold", 0))["instant"].replace(tzinfo=None)


def window_stats(intervals, start, end):
    start_at = datetime.combine(start, time.min) if isinstance(start, date) and not isinstance(start, datetime) else start
    end_at = datetime.combine(end, time.min) if isinstance(end, date) and not isinstance(end, datetime) else end
    if end_at <= start_at:
        return None
    total, covered_seconds, estimated = Decimal(0), 0.0, False
    for interval_start, interval_end, difference in intervals:
        overlap_start, overlap_end = max(start_at, interval_start), min(end_at, interval_end)
        if overlap_end <= overlap_start:
            continue
        interval_seconds = (interval_end - interval_start).total_seconds()
        overlap_seconds = (overlap_end - overlap_start).total_seconds()
        if interval_seconds <= 0:
            continue
        total += difference * Decimal(str(overlap_seconds)) / Decimal(str(interval_seconds))
        covered_seconds += overlap_seconds
        estimated = estimated or overlap_start != interval_start or overlap_end != interval_end or interval_seconds > 86400
    if not covered_seconds:
        return None
    days = covered_seconds / 86400
    return {"total": total, "days": days, "rate": total / Decimal(str(days)),
            "complete": covered_seconds >= (end_at - start_at).total_seconds(), "estimated": estimated}


def threshold_level(value, warn, critical, lower=False):
    if lower:
        if critical is not None and value < critical:
            return "critical"
        if warn is not None and value < warn:
            return "warning"
    else:
        if critical is not None and value > critical:
            return "critical"
        if warn is not None and value > warn:
            return "warning"
    return "ok"


def describe(rule, meter, value, unit, level):
    period = f"der letzten {rule['period_days']} Tage" if rule["period_days"] != 1 else "des letzten Tages"
    threshold = rule["critical_threshold"] if level == "critical" else rule["warn_threshold"]
    kind = rule["check_type"]
    if kind == "consumption":
        return f"Verbrauch {period}: {number_text(value)} {unit} (Schwelle {number_text(threshold)} {unit})"
    if kind == "low":
        return f"Verbrauch {period}: nur {number_text(value)} {unit} (Mindestwert {number_text(threshold)} {unit})"
    if kind == "daily":
        return f"Verbrauch pro Tag ({rule['period_days']} Tage): {number_text(value)} {unit}/Tag (Schwelle {number_text(threshold)} {unit}/Tag)"
    if kind == "increase":
        return f"Anstieg gegenüber den vorherigen {rule['period_days']} Tagen: {number_text(value, 1)} % (Schwelle {number_text(threshold, 1)} %)"
    if kind == "annual_increase":
        return f"Anstieg des Tagesverbrauchs gegenüber dem Vorjahr: {number_text(value, 1)} % (Schwelle {number_text(threshold, 1)} %)"
    if kind in TEMPERATURE_CHECKS:
        return f"Letzte Temperatur: {number_text(value)} {unit} (Schwelle {number_text(threshold)} {unit})"
    return f"Letzte Ablesung vor {int(value)} Tagen (Schwelle {number_text(threshold, 0)} Tage)"


def evaluate(rules, meters, readings, today=None, now=None):
    """Wertet alle Regeln für alle aktiven Zähler aus.

    Zählerspezifische Regeln einer Prüfart (auch deaktivierte) ersetzen Vorgaben je Zählerart derselben Prüfart.
    Liefert alle Ergebnisse; Überschreitungen haben die Stufe „warning“ oder „critical“.
    """
    now = now or (datetime.combine(today, time.min) if today else datetime.now(meter_zone()).replace(tzinfo=None))
    today = now.date()
    now = now.replace(tzinfo=meter_zone()).astimezone(timezone.utc).replace(tzinfo=None)
    meters_by_id = {meter.id: meter for meter in meters}
    readings_by_meter = defaultdict(list)
    for reading in readings:
        try:
            if meter_instant(reading) <= now:
                readings_by_meter[reading.meter_id].append(reading)
        except ValueError:
            continue
    for entries in readings_by_meter.values():
        entries.sort(key=lambda entry: (meter_instant(entry), entry.id))
    by_meter, by_type = defaultdict(list), defaultdict(list)
    for rule in rules:
        (by_meter if rule["scope"] == "meter" else by_type)[rule["meter_id"] if rule["scope"] == "meter" else rule["meter_type"].casefold()].append(rule)
    results = []
    for meter in meters:
        if not meter.is_active:
            continue
        own = by_meter.get(meter.id, [])
        overridden = {rule["check_type"] for rule in own}
        applicable = [rule for rule in own if rule["enabled"]] + [
            rule for rule in by_type.get(meter.meter_type.casefold(), [])
            if rule["enabled"] and rule["check_type"] not in overridden]
        if not applicable:
            continue
        lineage = meter_lineage(meter, meters_by_id)
        intervals = lineage_intervals(lineage, readings_by_meter)
        dates = [reading.reading_date for item in lineage for reading in readings_by_meter.get(item.id, [])]
        for rule in applicable:
            kind = rule["check_type"]
            period = 365 if kind == "annual_increase" else rule["period_days"]
            value, level = None, "no_data"
            current, previous, measured_at = None, None, None
            if kind == "overdue":
                past_dates = [day for day in dates if day <= today]
                last = max(past_dates) if past_dates else (meter.created_at.date() if meter.created_at else today)
                value = Decimal((today - last).days)
                level = threshold_level(value, rule["warn_threshold"], rule["critical_threshold"])
            elif kind in TEMPERATURE_CHECKS:
                available = [reading for reading in readings_by_meter.get(meter.id, [])
                             if meter.unit == "°C" and reading.reading_date <= today]
                if available:
                    latest = available[-1]
                    value = Decimal(latest.value)
                    measured_at = datetime.combine(latest.reading_date, getattr(latest, "reading_time", time.min)).isoformat()
                    level = threshold_level(value, rule["warn_threshold"], rule["critical_threshold"], lower=kind == "temperature_low")
            else:
                comparison_period = 365 if kind == "annual_increase" else period
                current = window_stats(intervals, now - timedelta(days=comparison_period), now)
                if kind in {"consumption", "low"} and current:
                    value = current["total"]
                elif kind == "daily" and current and current["rate"] is not None:
                    value = current["rate"]
                elif kind in {"increase", "annual_increase"} and current and current["rate"] is not None:
                    previous = window_stats(intervals, now - timedelta(days=2 * comparison_period), now - timedelta(days=comparison_period))
                    if previous and previous["rate"] and previous["rate"] > 0:
                        value = (current["rate"] / previous["rate"] - 1) * 100
                if value is not None:
                    level = threshold_level(value, rule["warn_threshold"], rule["critical_threshold"], lower=kind == "low")
            partial = bool(current and not current["complete"] or previous and not previous["complete"])
            estimated = bool(current and current["estimated"] or previous and previous["estimated"])
            result = {
                "rule_id": rule["id"], "rule_name": rule["name"], "scope": rule["scope"], "check_type": kind,
                "check_label": CHECK_LABELS[kind], "period_days": period, "level": level,
                "meter_id": meter.id, "meter_name": meter.name, "meter_number": meter.meter_number, "meter_type": meter.meter_type,
                "building": meter.building, "unit": meter.unit, "notify_email": rule["notify_email"],
                "value": float(value) if value is not None else None,
                "warn_threshold": float(rule["warn_threshold"]) if rule["warn_threshold"] is not None else None,
                "critical_threshold": float(rule["critical_threshold"]) if rule["critical_threshold"] is not None else None,
                "partial": partial, "estimated": estimated, "measured_at": measured_at,
                "covered_days": current["days"] if current else 0,
                "previous_covered_days": previous["days"] if previous else None,
            }
            result["message"] = describe(rule, meter, value, meter.unit, level) if level in {"warning", "critical"} else ""
            if result["message"] and measured_at:
                result["message"] += f" · Messung vom {datetime.fromisoformat(measured_at).strftime('%d.%m.%Y %H:%M')}"
            if result["message"] and (partial or estimated):
                result["message"] += " · " + " · ".join(
                    label for flag, label in ((partial, "Zeitraum unvollständig"), (estimated, "zeitanteilige Schätzung")) if flag)
            results.append(result)
    return results


def rule_data(rule):
    return {
        "id": rule.id, "name": rule.name, "scope": rule.scope, "meter_id": rule.meter_id, "meter_type": rule.meter_type,
        "check_type": rule.check_type, "period_days": rule.period_days, "enabled": rule.enabled,
        "warn_threshold": Decimal(rule.warn_threshold) if rule.warn_threshold is not None else None,
        "critical_threshold": Decimal(rule.critical_threshold) if rule.critical_threshold is not None else None,
        "notify_email": rule.notify_email,
    }


def evaluate_community(db, community_id, today=None):
    rules = [rule_data(rule) for rule in db.scalars(select(MeterAlertRule).where(MeterAlertRule.community_id == community_id))]
    if not rules:
        return []
    meters = list(db.scalars(select(Meter).where(Meter.community_id == community_id)))
    readings = list(db.scalars(select(MeterReading).where(MeterReading.community_id == community_id)))
    return evaluate(rules, meters, readings, today)


def alerts_only(results):
    order = {"critical": 0, "warning": 1}
    return sorted((entry for entry in results if entry["level"] in order),
                  key=lambda entry: (order[entry["level"]], entry["meter_name"].casefold(), entry["check_type"]))
