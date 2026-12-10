"""Lokale Messzeiten eindeutig auf UTC abbilden."""
from datetime import datetime, timezone
import os
from zoneinfo import ZoneInfo


def meter_zone():
    return ZoneInfo(os.getenv("METER_TIMEZONE", "Europe/Berlin"))


def time_options(day, clock):
    wall = datetime.combine(day, clock)
    zone = meter_zone()
    options = []
    for fold in (0, 1):
        local = wall.replace(tzinfo=zone, fold=fold)
        instant = local.astimezone(timezone.utc)
        if instant.astimezone(zone).replace(tzinfo=None) != wall:
            continue
        if any(option["instant"] == instant for option in options):
            continue
        options.append({"fold": fold, "instant": instant, "offset": local.strftime("%z")})
    return options


def resolve_time(day, clock, fold):
    options = time_options(day, clock)
    if not options:
        raise ValueError("Diese Uhrzeit existiert wegen der Zeitumstellung nicht.")
    if len(options) > 1 and fold is None:
        raise ValueError("Diese Uhrzeit kommt zweimal vor. Bitte Sommerzeit oder Winterzeit auswählen.")
    match = next((option for option in options if option["fold"] == fold), None)
    if len(options) == 1 and fold in (None, 0):
        match = options[0]
    if match is None:
        raise ValueError("Die gewählte Zeitvariante passt nicht zur Messzeit.")
    return match
