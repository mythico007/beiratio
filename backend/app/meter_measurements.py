"""Gemeinsame Berechnung von Messwertdifferenzen und Zählerüberläufen."""
from decimal import Decimal


def reading_difference(previous, value, modulus=None):
    if previous is None:
        return None
    previous, value = Decimal(previous), Decimal(value)
    if modulus is None:
        return value - previous
    modulus = Decimal(modulus)
    if previous < 0 or value < 0 or previous >= modulus or value >= modulus:
        raise ValueError("Bei einem Überlauf müssen beide Stände zwischen null und dem Zählumfang liegen (Zählumfang ausgeschlossen).")
    return modulus - previous + value
