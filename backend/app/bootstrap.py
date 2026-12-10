"""Schema migrations and seed data, split out of main.py."""

from . import main as _main
from .main import *  # noqa: F401,F403


def migrate_meter_schema():
    inspector = inspect(_main.engine)
    meter_columns = {column["name"]: column for column in inspector.get_columns("meters")}
    reading_columns = {column["name"] for column in inspector.get_columns("meter_readings")}
    reading_unique = {tuple(entry["column_names"]) for entry in inspector.get_unique_constraints("meter_readings")}
    meter_needs_rebuild = not meter_columns["meter_number"]["nullable"]
    reading_needs_rebuild = (
        "reading_time" not in reading_columns
        or ("meter_id", "reading_date", "reading_time", "reading_fold") not in reading_unique
    )
    if _main.engine.dialect.name == "sqlite":
        if not meter_needs_rebuild and not reading_needs_rebuild:
            with _main.engine.begin() as connection:
                connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
            return
        raw = _main.engine.raw_connection()
        try:
            cursor = raw.cursor()
            cursor.execute("PRAGMA foreign_keys=OFF")
            cursor.execute("BEGIN")
            if meter_needs_rebuild:
                cursor.execute("""
                    CREATE TABLE meters_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        name VARCHAR(180) NOT NULL,
                        meter_number VARCHAR(120),
                        meter_type VARCHAR(80) NOT NULL,
                        building VARCHAR(120) NOT NULL,
                        location VARCHAR(240) NOT NULL,
                        unit VARCHAR(20) NOT NULL,
                        temperature_stale_hours INTEGER NOT NULL DEFAULT 24,
                        is_active BOOLEAN NOT NULL,
                        replaces_meter_id INTEGER,
                        replacement_date DATE,
                        replaced_at DATE,
                        created_at DATETIME NOT NULL,
                        community_id INTEGER NOT NULL,
                        CONSTRAINT uq_meter_community_number UNIQUE (community_id, meter_number),
                        CONSTRAINT uq_meter_replacement_previous UNIQUE (replaces_meter_id),
                        FOREIGN KEY(replaces_meter_id) REFERENCES meters (id) ON DELETE RESTRICT,
                        FOREIGN KEY(community_id) REFERENCES communities (id)
                    )
                """)
                cursor.execute("""
                    INSERT INTO meters_new
                    SELECT id, name, NULLIF(meter_number, ''), meter_type, building, location, unit, temperature_stale_hours,
                        is_active, replaces_meter_id, replacement_date, replaced_at, created_at, community_id
                    FROM meters
                """)
                cursor.execute("DROP TABLE meters")
                cursor.execute("ALTER TABLE meters_new RENAME TO meters")
                cursor.execute("CREATE INDEX ix_meters_community_id ON meters (community_id)")
            if reading_needs_rebuild:
                time_value = "reading_time" if "reading_time" in reading_columns else "'00:00:00'"
                fold_value = "reading_fold" if "reading_fold" in reading_columns else "-1"
                cursor.execute("""
                    CREATE TABLE meter_readings_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        meter_id INTEGER NOT NULL,
                        community_id INTEGER NOT NULL,
                        reading_date DATE NOT NULL,
                        reading_time TIME NOT NULL,
                        reading_fold INTEGER NOT NULL,
                        value NUMERIC(16, 3) NOT NULL,
                        rollover_modulus NUMERIC(16, 3),
                        created_by VARCHAR(255) NOT NULL,
                        is_replacement_reading BOOLEAN NOT NULL,
                        created_at DATETIME NOT NULL,
                        CONSTRAINT uq_meter_reading_timestamp_fold UNIQUE (meter_id, reading_date, reading_time, reading_fold),
                        FOREIGN KEY(meter_id) REFERENCES meters (id) ON DELETE CASCADE,
                        FOREIGN KEY(community_id) REFERENCES communities (id)
                    )
                """)
                cursor.execute(f"""
                    INSERT INTO meter_readings_new
                    SELECT id, meter_id, community_id, reading_date, {time_value}, {fold_value}, value, rollover_modulus, created_by,
                        is_replacement_reading, created_at
                    FROM meter_readings
                """)
                cursor.execute("DROP TABLE meter_readings")
                cursor.execute("ALTER TABLE meter_readings_new RENAME TO meter_readings")
                cursor.execute("CREATE INDEX ix_meter_readings_meter_id ON meter_readings (meter_id)")
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            try:
                raw.cursor().execute("PRAGMA foreign_keys=ON")
            finally:
                raw.close()
        with _main.engine.begin() as connection:
            connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
        return

    with _main.engine.begin() as connection:
        if meter_needs_rebuild:
            connection.execute(text("ALTER TABLE meters ALTER COLUMN meter_number DROP NOT NULL"))
        connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
        if reading_needs_rebuild:
            if "reading_time" not in reading_columns:
                connection.execute(text("ALTER TABLE meter_readings ADD COLUMN reading_time TIME NOT NULL DEFAULT '00:00:00'"))
            if ("meter_id", "reading_date") in reading_unique:
                connection.execute(text("ALTER TABLE meter_readings DROP CONSTRAINT uq_meter_reading_date"))
            if ("meter_id", "reading_date", "reading_time") in reading_unique:
                connection.execute(text("ALTER TABLE meter_readings DROP CONSTRAINT uq_meter_reading_timestamp"))
            connection.execute(text(
                "ALTER TABLE meter_readings ADD CONSTRAINT uq_meter_reading_timestamp_fold "
                "UNIQUE (meter_id, reading_date, reading_time, reading_fold)"
            ))


def seed_database():
    Base.metadata.create_all(bind=_main.engine)
    from .work_item_links import linked_models
    for model in linked_models(_main).values():
        if "work_item_ids" not in {column["name"] for column in inspect(_main.engine).get_columns(model.__tablename__)}:
            with _main.engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE {model.__tablename__} ADD COLUMN work_item_ids JSON"))
                connection.execute(text(f"UPDATE {model.__tablename__} SET work_item_ids = '[]'"))
    for table_name, columns in {
        "community_units": {
            "owner_contact_ids": "JSON NOT NULL DEFAULT '[]'", "tenant_contact_ids": "JSON NOT NULL DEFAULT '[]'",
            "ownership_share_denominator": "NUMERIC(16, 4)",
            "cellar": "VARCHAR(180) NOT NULL DEFAULT ''", "notes": "TEXT NOT NULL DEFAULT ''",
            "owner_contact_id": "INTEGER REFERENCES address_contacts(id) ON DELETE SET NULL",
            "tenant_contact_id": "INTEGER REFERENCES address_contacts(id) ON DELETE SET NULL",
            "owner_address": "TEXT NOT NULL DEFAULT ''", "tenant_address": "TEXT NOT NULL DEFAULT ''",
        },
        "work_items": {"contractor_contact_id": "INTEGER"},
        "projects": {"implementing_contact_id": "INTEGER"},
        "meters": {
            "building": "VARCHAR(120) NOT NULL DEFAULT ''",
            "is_active": "BOOLEAN NOT NULL DEFAULT TRUE",
            "replaces_meter_id": "INTEGER REFERENCES meters(id) ON DELETE RESTRICT",
            "replacement_date": "DATE",
            "replaced_at": "DATE",
            "temperature_stale_hours": "INTEGER NOT NULL DEFAULT 24",
        },
        "meter_readings": {
            "is_replacement_reading": "BOOLEAN NOT NULL DEFAULT FALSE",
            "reading_time": "TIME NOT NULL DEFAULT '00:00:00'",
            "reading_fold": "INTEGER NOT NULL DEFAULT -1",
            "rollover_modulus": "NUMERIC(16, 3)",
        },
        "offers": {"contractor_contact_id": "INTEGER"},
        "warranties": {"contractor_contact_id": "INTEGER"},
        "inspections": {"contractor_id": "INTEGER", "contractor_contact_id": "INTEGER"},
        "event_notes": {"contractor_id": "INTEGER", "contractor_contact_id": "INTEGER"},
        "meeting_topics": {"appointment_id": "VARCHAR(2048)"},
        "mail_imports": {
            "graph_id": "VARCHAR(512) NOT NULL DEFAULT ''",
            "source_protocol": "VARCHAR(10) NOT NULL DEFAULT 'graph'",
            "attachments": "JSON NOT NULL DEFAULT '[]'",
            "attachment_document_ids": "JSON NOT NULL DEFAULT '[]'",
        },
    }.items():
        existing_columns = {column["name"] for column in inspect(_main.engine).get_columns(table_name)}
        with _main.engine.begin() as connection:
            for column, definition in columns.items():
                if column not in existing_columns:
                    connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column} {definition}"))
    migrate_meter_schema()
    from .meter_time import time_options
    with _main.SessionLocal() as db:
        for reading in db.scalars(select(MeterReading).where(MeterReading.reading_fold == -1)):
            options = time_options(reading.reading_date, reading.reading_time)
            if options:
                reading.reading_fold = options[-1]["fold"]
        db.commit()
    with _main.engine.begin() as connection:
        connection.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_meter_replacement_previous ON meters (replaces_meter_id)"
        ))
    with _main.SessionLocal() as db:
        for unit in db.scalars(select(_main.CommunityUnit)):
            for prefix in ("owner", "tenant"):
                primary = getattr(unit, f"{prefix}_contact_id")
                if primary is not None and not getattr(unit, f"{prefix}_contact_ids"):
                    setattr(unit, f"{prefix}_contact_ids", [primary])
        db.commit()
    item_columns = {column["name"] for column in inspect(_main.engine).get_columns("work_items")}
    with _main.engine.begin() as connection:
        for column, definition in (
            ("number", "VARCHAR(80)"), ("creation_date", "DATE"), ("contractor_id", "INTEGER"),
            ("contractor_contact_name", "VARCHAR(120) NOT NULL DEFAULT ''"),
            ("contractor_contact_phone", "VARCHAR(60) NOT NULL DEFAULT ''"),
        ):
            if column not in item_columns:
                connection.execute(text(f"ALTER TABLE work_items ADD COLUMN {column} {definition}"))
        if "updated_at" not in item_columns:
            updated_at_type = WorkItem.__table__.c.updated_at.type.compile(dialect=_main.engine.dialect)
            connection.execute(text(f"ALTER TABLE work_items ADD COLUMN updated_at {updated_at_type}"))
            connection.execute(text("UPDATE work_items SET updated_at = created_at WHERE updated_at IS NULL"))
        for row in connection.execute(text("SELECT id, created_at FROM work_items WHERE creation_date IS NULL")):
            connection.execute(text("UPDATE work_items SET creation_date = :day WHERE id = :id"),
                               {"day": str(row.created_at)[:10], "id": row.id})
        connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_work_item_number ON work_items (number)"))
    if "work_item_number" not in {column["name"] for column in inspect(_main.engine).get_columns("event_notes")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE event_notes ADD COLUMN work_item_number VARCHAR(80)"))
    if "report_detail" not in {column["name"] for column in inspect(_main.engine).get_columns("event_notes")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE event_notes ADD COLUMN report_detail VARCHAR(32) NOT NULL DEFAULT 'ausführlich'"))
    if "dated_notes" not in {column["name"] for column in inspect(_main.engine).get_columns("agenda_items")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE agenda_items ADD COLUMN dated_notes JSON NOT NULL DEFAULT '[]'"))
    if "token_version" not in {column["name"] for column in inspect(_main.engine).get_columns("users")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"))
    for table_name in ("work_items", "documents", "resolutions", "offers", "inspections", "audit_logs"):
        if "community_id" not in {column["name"] for column in inspect(_main.engine).get_columns(table_name)}:
            with _main.engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN community_id INTEGER REFERENCES communities(id)"))
    if "document_date" not in {column["name"] for column in inspect(_main.engine).get_columns("documents")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN document_date DATE"))
    if "original_filename" not in {column["name"] for column in inspect(_main.engine).get_columns("documents")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN original_filename VARCHAR(255)"))
    if "notes" not in {column["name"] for column in inspect(_main.engine).get_columns("documents")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN notes TEXT NOT NULL DEFAULT ''"))
    document_columns = {column["name"] for column in inspect(_main.engine).get_columns("documents")}
    with _main.engine.begin() as connection:
        for column, definition in (
            ("storage_type", "VARCHAR(20) NOT NULL DEFAULT 'local'"),
            ("onedrive_drive_id", "VARCHAR(255)"),
            ("onedrive_item_id", "VARCHAR(255)"),
            ("onedrive_url", "VARCHAR(2048)"),
            ("cached_at", Document.__table__.c.cached_at.type.compile(dialect=_main.engine.dialect)),
            ("size_bytes", "INTEGER"),
        ):
            if column not in document_columns:
                connection.execute(text(f"ALTER TABLE documents ADD COLUMN {column} {definition}"))
    if "implementing_contractor_id" not in {column["name"] for column in inspect(_main.engine).get_columns("projects")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE projects ADD COLUMN implementing_contractor_id INTEGER"))
    project_columns = {column["name"] for column in inspect(_main.engine).get_columns("projects")}
    with _main.engine.begin() as connection:
        for column, size in (("contractor_contact_name", 120), ("contractor_contact_phone", 60)):
            if column not in project_columns:
                connection.execute(text(f"ALTER TABLE projects ADD COLUMN {column} VARCHAR({size}) NOT NULL DEFAULT ''"))
    if "contractor_id" not in {column["name"] for column in inspect(_main.engine).get_columns("offers")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE offers ADD COLUMN contractor_id INTEGER REFERENCES contractors(id)"))
    offer_columns = {column["name"] for column in inspect(_main.engine).get_columns("offers")}
    with _main.engine.begin() as connection:
        for column in ("offer_date", "binding_until"):
            if column not in offer_columns:
                connection.execute(text(f"ALTER TABLE offers ADD COLUMN {column} VARCHAR(10) NOT NULL DEFAULT ''"))
    contractor_columns = {column["name"] for column in inspect(_main.engine).get_columns("contractors")}
    with _main.engine.begin() as connection:
        if "contact_email" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN contact_email VARCHAR(255) NOT NULL DEFAULT ''"))
        if "updated_at" not in contractor_columns:
            datetime_type = Contractor.__table__.c.updated_at.type.compile(dialect=_main.engine.dialect)
            connection.execute(text(f"ALTER TABLE contractors ADD COLUMN updated_at {datetime_type}"))
            connection.execute(text("UPDATE contractors SET updated_at = created_at WHERE updated_at IS NULL"))
    if "work_item_numbers" not in {column["name"] for column in inspect(_main.engine).get_columns("resolutions")}:
        with _main.engine.begin() as connection:
            connection.execute(text("ALTER TABLE resolutions ADD COLUMN work_item_numbers JSON"))
            connection.execute(text("UPDATE resolutions SET work_item_numbers = '[]' WHERE work_item_numbers IS NULL"))
    with _main.engine.begin() as connection:
        if "trades" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN trades JSON"))
        if "mobile" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN mobile VARCHAR(80) NOT NULL DEFAULT ''"))
        if "website" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN website VARCHAR(2048) NOT NULL DEFAULT ''"))
        if "inactive" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN inactive BOOLEAN NOT NULL DEFAULT FALSE"))
    with _main.SessionLocal() as db:
        for contractor in db.scalars(select(Contractor)):
            legacy_contact = unlisted_legacy_contractor_contact(contractor)
            if legacy_contact:
                contractor.contacts = [*contractor.contacts, legacy_contact]
        db.commit()
    db = _main.SessionLocal()
    try:
        first_community = db.scalar(select(CommunityRecord).order_by(CommunityRecord.id))
        if not first_community:
            legacy = read_setting(db, "community", DEFAULT_COMMUNITY)
            details = CommunityInput(**legacy).model_dump()
            first_community = CommunityRecord(name=details["name"], data=details)
            db.add(first_community)
            db.flush()
        migration = db.get(AppSetting, "multiweg_migrated")
        if not migration:
            for model in (WorkItem, Document, Resolution, Offer, Inspection, AuditLog):
                db.execute(model.__table__.update().where(model.community_id.is_(None)).values(community_id=first_community.id))
            for user in db.scalars(select(User)):
                db.add(CommunityMember(user_id=user.id, community_id=first_community.id))
            for contractor in db.scalars(select(Contractor)):
                db.add(ContractorCommunity(contractor_id=contractor.id, community_id=first_community.id))
            db.add(AppSetting(key="multiweg_migrated", value="true"))
        db.commit()
        for contractor in db.scalars(select(Contractor)):
            if contractor.trades is None:
                contractor.trades = [contractor.trade]
        db.commit()
        for community in db.scalars(select(CommunityRecord)):
            data = community_data(community)
            meter_types = [dict(item) for item in data["meter_types"]]
            if not any(item["name"].casefold() == "temperatur" for item in meter_types):
                meter_types.append({"name": "Temperatur", "units": ["°C"]})
            installation_locations = list(data["installation_locations"])
            for meter in db.scalars(select(Meter).where(Meter.community_id == community.id)):
                configured = next((item for item in meter_types if item["name"].casefold() == meter.meter_type.casefold()), None)
                if configured is None:
                    meter_types.append({"name": meter.meter_type, "units": [meter.unit]})
                elif not any(unit.casefold() == meter.unit.casefold() for unit in configured["units"]):
                    configured["units"].append(meter.unit)
                if meter.installation_location and not any(
                    location.casefold() == meter.installation_location.casefold() for location in installation_locations
                ):
                    installation_locations.append(meter.installation_location)
            if ("buildings" not in community.data or "meter_types" not in community.data
                    or community.data["meter_types"] != meter_types
                    or "installation_locations" not in community.data
                    or community.data["installation_locations"] != installation_locations):
                community.data = {
                    **community.data, "buildings": data["buildings"], "meter_types": meter_types,
                    "installation_locations": installation_locations,
                }
        db.commit()
        permission_setting = db.get(AppSetting, "permissions")
        if permission_setting:
            permissions = json.loads(permission_setting.value)
            for role in ROLES:
                for area in AREAS:
                    if area not in permissions[role]:
                        permissions[role][area] = default_permissions()[role][area]
                for rights in permissions[role].values():
                    rights.setdefault("delete", role == "admin")
            permission_setting.value = json.dumps(permissions)
            db.commit()
        if db.scalar(select(User.id).limit(1)):
            return
        password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
        if not password:
            if os.getenv("APP_ENV") == "production":
                raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD is required to initialize the first administrator")
            password = "Beirat-Start-2026!"
        if len(password) < 12:
            raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD must contain at least 12 characters")
        admin = User(
            name="WEG Administrator",
            email=os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com").lower(),
            password_hash=hash_password(password),
            role="admin",
        )
        db.add(admin)
        db.flush()
        db.add_all([
            WorkItem(community_id=first_community.id, title="Angebot für Dachreparatur prüfen", category="Instandhaltung", status="In Bearbeitung", priority="Hoch", assignee="WEG Administrator", due_date="2026-11-15", description="Zwei Angebote liegen vor und müssen verglichen werden."),
            WorkItem(community_id=first_community.id, title="Heizungswartung terminieren", category="Wartung", status="Offen", priority="Mittel", assignee="WEG Administrator", due_date="2026-12-02", description="Termin mit dem Fachbetrieb abstimmen."),
            Resolution(community_id=first_community.id, number="2026-01", title="Beauftragung Dachreparatur", meeting_date="2026-09-15", status="Beschlossen", text="Die Gemeinschaft beschließt, die Dachreparatur gemäß geprüftem Angebot zu beauftragen."),
            Offer(community_id=first_community.id, supplier="Muster Dachbau GmbH", subject="Dachreparatur Haus A", amount=845000, status="Prüfung", details="Gerüst, Abdichtung und Ausbesserung."),
            Inspection(community_id=first_community.id, object_name="Haus A", inspection_type="Heizungsanlage", due_date="2026-12-02", provider="Muster Haustechnik GmbH", status="Geplant", notes="Jährliche Wartung."),
        ])
        db.commit()
    finally:
        db.close()
