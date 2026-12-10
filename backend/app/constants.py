ROLES = {"admin", "board", "owner", "viewer"}
AREAS = {"items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "meetings", "appointments", "units", "meters", "mail_imports"}
NAVIGATION_IDS = ["dashboard", "items", "documents", "resolutions", "offers", "inspections",
                  "contractors", "projects", "warranties", "events", "agenda", "meetings", "units", "meters", "reports", "appointments"]
DEFAULT_CATEGORIES = ["Allgemein", "Abrechnungen", "Angebote", "Beschlüsse", "Protokolle", "Verträge", "Wartung"]
DEFAULT_ITEM_CATEGORIES = ["Allgemein", "Instandhaltung", "Wartung", "Verwaltung", "Sonstiges"]
DEFAULT_ITEM_STATUSES = ["Offen", "In Bearbeitung", "Wartet auf Rückmeldung", "Erledigt"]
DEFAULT_MEETING_STATUSES = ["Offen", "Geplant", "Besprochen", "Erledigt"]
DEFAULT_TRADES = ["Hausmeister", "Heizung", "Fernwärme", "Wasser", "Abwasser", "Elektro", "Dachdecker", "Aufzug", "Gartenpflege", "Sonstiges"]
DEFAULT_COMMUNITY = {"name": "WEG Am Stadtpark", "street": "", "postal_code": "", "city": "", "country": "Deutschland"}
DEFAULT_METER_TYPES = [
    {"name": "Strom", "units": ["kWh"]},
    {"name": "Wasser", "units": ["m³"]},
    {"name": "Gas", "units": ["m³"]},
    {"name": "Wärme", "units": ["kWh", "MWh"]},
    {"name": "Fernwärme", "units": ["kWh", "MWh"]},
    {"name": "Temperatur", "units": ["°C"]},
    {"name": "Sonstiges", "units": ["Einheit"]},
]
DEFAULT_INSTALLATION_LOCATIONS = ["Waschküche", "Heizungskeller", "Stromzählerraum"]
PREVIEW_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
