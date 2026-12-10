"""WEG unit register and scoped CardDAV synchronization."""

import base64
import csv
import hashlib
import http.client
from io import StringIO
import json
import posixpath
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, unquote, urljoin
from xml.etree import ElementTree as ET

from cryptography.fernet import Fernet
from fastapi import Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError, field_validator, model_validator
from sqlalchemy import Boolean, DateTime, ForeignKey, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, Session, mapped_column

from .calendar_feed import PublicHTTPSConnection, validate_feed_url

CARD_DAV_NS = "urn:ietf:params:xml:ns:carddav"
DAV_NS = "DAV:"
KINDS = ("owners", "tenants", "contractors")


class UnitInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    number: str = Field(min_length=1, max_length=80)
    ownership_share: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("100000"), max_digits=12, decimal_places=4)
    ownership_share_denominator: Decimal | None = Field(default=None, gt=0, le=Decimal("100000000"), max_digits=16, decimal_places=4)
    rented: bool = False
    square_meters: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("100000"), max_digits=9, decimal_places=2)
    location: str = Field(default="", max_length=180)
    cellar: str = Field(default="", max_length=180)
    notes: str = Field(default="", max_length=10000)
    owner_name: str = Field(default="", max_length=180)
    owner_email: str = Field(default="", max_length=255)
    owner_phone: str = Field(default="", max_length=80)
    owner_address: str = Field(default="", max_length=2000)
    tenant_name: str = Field(default="", max_length=180)
    tenant_email: str = Field(default="", max_length=255)
    tenant_phone: str = Field(default="", max_length=80)
    tenant_address: str = Field(default="", max_length=2000)
    owner_contact_id: int | None = Field(default=None, gt=0)
    tenant_contact_id: int | None = Field(default=None, gt=0)
    owner_contact_ids: list[PositiveInt] | None = None
    tenant_contact_ids: list[PositiveInt] | None = None

    @field_validator("owner_contact_ids", "tenant_contact_ids")
    @classmethod
    def unique_contacts(cls, value):
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Ein Kontakt darf einer Einheit nicht mehrfach zugeordnet werden.")
        return value

    @model_validator(mode="before")
    @classmethod
    def parse_share(cls, values):
        if not isinstance(values, dict):
            return values
        values = dict(values)
        share = values.get("ownership_share")
        if isinstance(share, str):
            parts = [part.strip().replace(",", ".") for part in share.split("/")]
            if len(parts) > 2 or any(not part for part in parts):
                raise ValueError("MEAT als Zahl oder als Zähler/Nenner angeben, z. B. 16,3/1000.")
            values["ownership_share"] = parts[0]
            if len(parts) == 2:
                supplied = values.get("ownership_share_denominator")
                try:
                    if supplied is not None and Decimal(str(supplied).replace(",", ".")) != Decimal(parts[1]):
                        raise ValueError("MEAT-Bruch und separat angegebener Nenner widersprechen sich.")
                except InvalidOperation as error:
                    raise ValueError("Ungültiger MEAT-Nenner.") from error
                values["ownership_share_denominator"] = parts[1]
        denominator = values.get("ownership_share_denominator")
        if isinstance(denominator, str):
            values["ownership_share_denominator"] = denominator.strip().replace(",", ".")
        return values

    @model_validator(mode="after")
    def validate_share(self):
        if self.ownership_share_denominator is not None and self.ownership_share > self.ownership_share_denominator:
            raise ValueError("Der MEAT-Zähler darf nicht größer als der Nenner sein.")
        return self

    @field_validator("rented", mode="before")
    @classmethod
    def parse_rented(cls, value):
        if isinstance(value, str):
            value = value.strip().casefold()
            if value in {"ja", "j", "wahr", "vermietet"}:
                return True
            if value in {"nein", "n", "falsch", "nicht vermietet"}:
                return False
        return value

    @field_validator("number")
    @classmethod
    def normalize_number(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Bitte eine Einheitsnummer angeben.")
        return value

    @field_validator("owner_email", "tenant_email")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower()


class AddressbookConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_url: str = Field(min_length=1, max_length=2048)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=1024)
    owner_addressbook: str = Field(default="", max_length=2048)
    tenant_addressbook: str = Field(default="", max_length=2048)
    contractor_addressbook: str = Field(default="", max_length=2048)

    @field_validator("server_url")
    @classmethod
    def validate_server(cls, value):
        parsed = validate_feed_url(value.strip(), allow_custom_port=True)
        if parsed.query:
            raise ValueError("Die CardDAV-Serveradresse darf keine Suchparameter enthalten.")
        return value.strip().rstrip("/") + "/"

    @field_validator("username")
    @classmethod
    def validate_username(cls, value):
        if ":" in value or any(char in value for char in "\r\n"):
            raise ValueError("Der CardDAV-Benutzername ist ungültig.")
        return value.strip()

    @field_validator("owner_addressbook", "tenant_addressbook", "contractor_addressbook")
    @classmethod
    def normalize_addressbook(cls, value):
        return value.strip()


class AddressbookDiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_url: str = Field(min_length=1, max_length=2048)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=1024)


def _validate_href(href, base, origin, collection=True):
    target = urljoin(base, href)
    parsed = validate_feed_url(target, allow_custom_port=True)
    if (parsed.hostname, parsed.port or 443) != (origin.hostname, origin.port or 443) or parsed.query:
        raise ValueError("CardDAV-Verweise müssen auf demselben HTTPS-Server liegen.")
    if not collection:
        base_path = posixpath.normpath(unquote(validate_feed_url(base, allow_custom_port=True).path)).rstrip("/") + "/"
        target_path = posixpath.normpath(unquote(parsed.path))
        if not target_path.startswith(base_path):
            raise ValueError("Der Kontaktverweis liegt außerhalb des ausgewählten Adressbuchs.")
    return target.rstrip("/") + "/" if collection else target


def _dav_request(config, url, method, body=b"", headers=None):
    parsed = validate_feed_url(url, allow_custom_port=True)
    connection = (PublicHTTPSConnection(parsed.hostname, port=parsed.port, timeout=12)
                  if parsed.port not in (None, 443) else PublicHTTPSConnection(parsed.hostname, timeout=12))
    request_headers = {"Content-Type": "application/xml; charset=utf-8", "Depth": "1"}
    if config["username"] or config["password"]:
        credentials = base64.b64encode(f'{config["username"]}:{config["password"]}'.encode()).decode()
        request_headers["Authorization"] = f"Basic {credentials}"
    if method == "PUT":
        request_headers["Content-Type"] = "text/vcard; charset=utf-8"
    request_headers.update(headers or {})
    expected = {"PROPFIND": {200, 207}, "REPORT": {200, 207}, "PUT": {200, 201, 204},
                "GET": {200}, "DELETE": {200, 204, 404}}[method]
    try:
        path = quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        limit = 16 * 1024 * 1024
        content = response.read(limit + 1)
        if len(content) > limit:
            raise ValueError("Die CardDAV-Antwort ist zu groß.")
        if response.status not in expected:
            raise ValueError(f"CardDAV-Anbieter antwortet mit HTTP {response.status}.")
        return content, dict(response.getheaders())
    except (OSError, http.client.HTTPException) as error:
        raise ValueError("CardDAV-Anbieter ist nicht erreichbar.") from error
    finally:
        connection.close()


def _xml(content):
    if b"\x00" in content or b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise ValueError("Ungültige CardDAV-Antwort.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise ValueError("Ungültige CardDAV-Antwort.") from error
    if root.tag != f"{{{DAV_NS}}}multistatus":
        raise ValueError("Der Anbieter liefert keine CardDAV-Antwort.")
    return root


def discover_addressbooks(config):
    origin = validate_feed_url(config["server_url"], allow_custom_port=True)
    pending, visited, books = [config["server_url"]], set(), {}
    request = (
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav"><d:prop>'
        '<d:resourcetype/><d:displayname/><d:current-user-principal/>'
        '<c:addressbook-home-set/></d:prop></d:propfind>'
    ).encode()
    while pending and len(visited) < 5:
        url = pending.pop(0)
        if url in visited:
            continue
        visited.add(url)
        root = _xml(_dav_request(config, url, "PROPFIND", request)[0])
        for response in root.findall(f"{{{DAV_NS}}}response"):
            href = response.findtext(f"{{{DAV_NS}}}href")
            for propstat in response.findall(f"{{{DAV_NS}}}propstat"):
                if " 200 " not in propstat.findtext(f"{{{DAV_NS}}}status", ""):
                    continue
                prop = propstat.find(f"{{{DAV_NS}}}prop")
                if prop is None:
                    continue
                if prop.find(f"{{{DAV_NS}}}resourcetype/{{{CARD_DAV_NS}}}addressbook") is not None and href:
                    target = _validate_href(href, url, origin)
                    books[target] = {"url": target, "name": prop.findtext(f"{{{DAV_NS}}}displayname") or target}
                    if len(books) > 100:
                        raise ValueError("Der CardDAV-Server liefert zu viele Adressbücher.")
                for path in (f"{{{DAV_NS}}}current-user-principal/{{{DAV_NS}}}href",
                             f"{{{CARD_DAV_NS}}}addressbook-home-set/{{{DAV_NS}}}href"):
                    linked = prop.findtext(path)
                    if linked:
                        target = _validate_href(linked, url, origin)
                        if target not in visited and target not in pending:
                            pending.append(target)
        if books:
            break
    if not books:
        raise ValueError("Keine CardDAV-Adressbücher gefunden. Serveradresse und Zugang prüfen.")
    return sorted(books.values(), key=lambda entry: (entry["name"].casefold(), entry["url"]))


def parse_vcard(text):
    from .vcard import properties, unescape

    values = {}
    for entry in properties(text):
        values.setdefault(entry["name"], unescape(entry["value"]))
    return values


def _escape_vcard(value):
    return str(value or "").replace("\\", "\\\\").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def _card(values):
    fields = [
        "BEGIN:VCARD", "VERSION:3.0", f'UID:{_escape_vcard(values["uid"])}',
        f'FN:{_escape_vcard(values["name"])}',
        "N:;;;;",
        f'ORG:{_escape_vcard(values.get("organization", values["name"]))}',
        f'EMAIL:{_escape_vcard(values.get("email", ""))}',
        f'TEL:{_escape_vcard(values.get("phone", ""))}',
        f'X-BEIRATIO-KIND:{values["kind"]}',
        f'X-BEIRATIO-UNIT:{_escape_vcard(values.get("unit", ""))}',
        f'X-BEIRATIO-ID:{values.get("id", "")}',
        f'REV:{values["revision"]:%Y%m%dT%H%M%SZ}',
        "END:VCARD",
    ]
    return "\r\n".join(fields) + "\r\n"


def _read_book(config, url):
    query = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        '<d:prop><d:getetag/><c:address-data/></d:prop><c:filter><c:prop-filter name="FN"/></c:filter>'
        '</c:addressbook-query>'
    ).encode()
    root = _xml(_dav_request(config, url, "REPORT", query)[0])
    results = {}
    for response in root.findall(f"{{{DAV_NS}}}response"):
        href = response.findtext(f"{{{DAV_NS}}}href")
        if not href:
            continue
        for propstat in response.findall(f"{{{DAV_NS}}}propstat"):
            if " 200 " not in propstat.findtext(f"{{{DAV_NS}}}status", ""):
                continue
            prop = propstat.find(f"{{{DAV_NS}}}prop")
            if prop is None:
                continue
            card = prop.findtext(f"{{{CARD_DAV_NS}}}address-data")
            if card:
                target = _validate_href(href, url, validate_feed_url(config["server_url"], allow_custom_port=True), collection=False)
                parsed = parse_vcard(card)
                uid = parsed.get("UID")
                if not uid:
                    from . import vcard
                    card = vcard.normalize(card, hashlib.sha256(target.encode()).hexdigest())
                    uid = vcard.first(card, "UID")
                if uid in results:
                    raise ValueError("Das Adressbuch enthält doppelte Kontakt-UIDs.")
                results[uid] = {
                    "href": target,
                    "etag": prop.findtext(f"{{{DAV_NS}}}getetag", "").strip(),
                    "card": parsed,
                    "vcard": card,
                }
        if len(results) > 5000:
            raise ValueError("Das CardDAV-Adressbuch enthält zu viele Kontakte.")
    return results


def register(m):
    class CommunityUnit(m.CommunityOwned, m.Base):
        __tablename__ = "community_units"
        __table_args__ = (UniqueConstraint("community_id", "number", name="uq_community_unit_number"),)
        id: Mapped[int] = mapped_column(primary_key=True)
        number: Mapped[str] = mapped_column(String(80))
        ownership_share: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
        ownership_share_denominator: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
        rented: Mapped[bool] = mapped_column(Boolean, default=False)
        square_meters: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=Decimal("0"))
        location: Mapped[str] = mapped_column(String(180), default="")
        cellar: Mapped[str] = mapped_column(String(180), default="")
        notes: Mapped[str] = mapped_column(Text, default="")
        owner_contact_id: Mapped[int | None] = mapped_column(ForeignKey("address_contacts.id", ondelete="SET NULL"), nullable=True)
        tenant_contact_id: Mapped[int | None] = mapped_column(ForeignKey("address_contacts.id", ondelete="SET NULL"), nullable=True)
        owner_contact_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
        tenant_contact_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
        owner_name: Mapped[str] = mapped_column(String(180), default="")
        owner_email: Mapped[str] = mapped_column(String(255), default="")
        owner_phone: Mapped[str] = mapped_column(String(80), default="")
        owner_address: Mapped[str] = mapped_column(Text, default="")
        owner_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
        tenant_name: Mapped[str] = mapped_column(String(180), default="")
        tenant_email: Mapped[str] = mapped_column(String(255), default="")
        tenant_phone: Mapped[str] = mapped_column(String(80), default="")
        tenant_address: Mapped[str] = mapped_column(Text, default="")
        tenant_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
        owner_uid: Mapped[str] = mapped_column(String(255), default="")
        tenant_uid: Mapped[str] = mapped_column(String(255), default="")
        owner_etag: Mapped[str] = mapped_column(String(255), default="")
        tenant_etag: Mapped[str] = mapped_column(String(255), default="")
        owner_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        tenant_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
        updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

        @hybrid_property
        def ownership_share_value(self):
            return self.ownership_share / (self.ownership_share_denominator or Decimal("1"))

        @ownership_share_value.expression
        def ownership_share_value(cls):
            return cls.ownership_share / func.coalesce(cls.ownership_share_denominator, 1)

        @property
        def ownership_share_display(self):
            if self.ownership_share_denominator is None:
                return str(self.ownership_share)
            return "/".join(format(value.normalize(), "f").replace(".", ",") for value in (
                self.ownership_share, self.ownership_share_denominator,
            ))

    class CarddavConfiguration(m.Base):
        __tablename__ = "carddav_configurations"
        community_id: Mapped[int] = mapped_column(ForeignKey("communities.id", ondelete="CASCADE"), primary_key=True)
        encrypted: Mapped[str] = mapped_column(Text)

    m.CommunityUnit = CommunityUnit
    m.CarddavConfiguration = CarddavConfiguration
    m.UnitInput = UnitInput

    key = Fernet(base64.urlsafe_b64encode(hashlib.sha256(m.SECRET_KEY.encode()).digest()))

    def load_config(db):
        row = db.get(CarddavConfiguration, db.info["community_id"])
        if not row:
            return None
        return json.loads(key.decrypt(row.encrypted.encode()))

    def public_config(config):
        if config is None:
            return {"configured": False, "server_url": "", "username": "", "password_configured": False,
                    "owner_addressbook": "", "tenant_addressbook": "", "contractor_addressbook": ""}
        return {name: config[name] for name in (
            "server_url", "username", "owner_addressbook", "tenant_addressbook", "contractor_addressbook",
        )} | {"configured": True, "password_configured": bool(config["password"])}

    @m.app.get("/api/units")
    def list_units(db: Session = Depends(m.get_scoped_db),
                   user=Depends(m.require_permission("units", "view"))):
        return list(db.scalars(m.scoped_query(db, CommunityUnit).order_by(CommunityUnit.number, CommunityUnit.id)))

    @m.app.post("/api/units", status_code=201)
    def create_unit(body: UnitInput, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("units", "create"))):
        if db.scalar(m.scoped_query(db, CommunityUnit).where(CommunityUnit.number == body.number)):
            raise HTTPException(409, "Diese Einheitsnummer ist in der WEG bereits vorhanden.")
        record = CommunityUnit(**body.model_dump(exclude={"owner_contact_ids", "tenant_contact_ids"}), community_id=db.info["community_id"])
        m.assign_unit_contacts(db, user, record, body)
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "community_unit", record.id, record.number)
        db.commit()
        db.refresh(record)
        return record

    @m.app.patch("/api/units/{record_id}")
    def update_unit(record_id: int, body: UnitInput, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("units", "edit"))):
        record = m.scoped_record(db, CommunityUnit, record_id)
        if record is None:
            raise HTTPException(404, "Einheit nicht gefunden")
        if db.scalar(m.scoped_query(db, CommunityUnit).where(
            CommunityUnit.number == body.number, CommunityUnit.id != record.id,
        )):
            raise HTTPException(409, "Diese Einheitsnummer ist in der WEG bereits vorhanden.")
        denominator = body.ownership_share_denominator if "ownership_share_denominator" in body.model_fields_set else record.ownership_share_denominator
        if denominator is not None and body.ownership_share > denominator:
            raise HTTPException(422, "Der MEAT-Zähler darf nicht größer als der Nenner sein.")
        before = record.number
        previous = {name: getattr(record, name) for name in (
            "owner_name", "owner_email", "owner_phone", "tenant_name", "tenant_email", "tenant_phone",
        )}
        for name, value in body.model_dump(exclude={"owner_contact_id", "tenant_contact_id", "owner_contact_ids", "tenant_contact_ids"}).items():
            if name == "ownership_share_denominator" and name not in body.model_fields_set:
                continue
            setattr(record, name, value)
        m.assign_unit_contacts(db, user, record, body)
        now = datetime.now(timezone.utc)
        if any(previous[name] != getattr(record, name) for name in ("owner_name", "owner_email", "owner_phone")):
            record.owner_updated_at = now
        if any(previous[name] != getattr(record, name) for name in ("tenant_name", "tenant_email", "tenant_phone")):
            record.tenant_updated_at = now
        record.updated_at = now
        m.record_audit(db, user, "update", "community_unit", record.id, f"{before} → {record.number}")
        db.commit()
        db.refresh(record)
        return record

    @m.app.post("/api/settings/units/import")
    async def import_units(file: UploadFile = File(...), db: Session = Depends(m.get_scoped_db),
                           user=Depends(m.require_permission("units", "edit"))):
        content = await file.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise HTTPException(413, "CSV-Dateien dürfen höchstens 2 MiB groß sein.")
        try:
            text = content.decode("utf-8-sig")
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=";,")
            reader = csv.DictReader(StringIO(text, newline=""), dialect=dialect)
            aliases = {
                "name/id": "number", "name": "number", "id": "number", "einheit": "number", "number": "number",
                "fläche": "square_meters", "flaeche": "square_meters", "qm": "square_meters", "square_meters": "square_meters",
                "meat": "ownership_share", "mea": "ownership_share", "miteigentumsanteile": "ownership_share", "ownership_share": "ownership_share",
                "meat-nenner": "ownership_share_denominator", "ownership_share_denominator": "ownership_share_denominator",
                "vermietet": "rented", "rented": "rented",
                "kellerkennzeichnung": "cellar", "keller": "cellar", "cellar": "cellar",
                "bemerkungen": "notes", "notes": "notes", "lage": "location", "location": "location",
            }
            headers = [aliases.get(name.strip().casefold()) for name in (reader.fieldnames or [])]
            if not headers or None in headers or len(set(headers)) != len(headers) or not {"number", "square_meters", "ownership_share", "cellar", "notes"}.issubset(headers):
                raise ValueError("Erwartete Spalten: Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen (optional: Lage, Vermietet, MEAT-Nenner).")
            entries, numbers = [], set()
            for line, row in enumerate(reader, start=2):
                if len(entries) >= 5000:
                    raise ValueError("Höchstens 5.000 Einheiten pro Import.")
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"Zeile {line}: Die Anzahl der Werte passt nicht zu den Spalten.")
                values = {key: value.strip() for key, value in zip(headers, row.values())}
                values["square_meters"] = values["square_meters"].replace(",", ".")
                try:
                    unit = UnitInput(**values)
                except ValidationError as error:
                    raise ValueError(f"Zeile {line}: " + "; ".join(entry["msg"] for entry in error.errors())) from error
                if unit.number in numbers:
                    raise ValueError(f"Zeile {line}: Name/ID {unit.number} ist mehrfach enthalten.")
                numbers.add(unit.number)
                entries.append(unit)
            if not entries:
                raise ValueError("Die CSV-Datei enthält keine Einheiten.")
        except (UnicodeError, csv.Error, ValueError) as error:
            raise HTTPException(422, str(error)) from error
        existing = {row.number: row for row in db.scalars(m.scoped_query(db, CommunityUnit))}
        if any(entry.number not in existing for entry in entries) and not m.has_permission(db, user, "units", "create"):
            raise HTTPException(403, "Keine Berechtigung zum Anlegen neuer Einheiten.")
        created = updated = 0
        for entry in entries:
            record = existing.get(entry.number)
            values = entry.model_dump(include={*headers, "ownership_share_denominator"})
            if record is None:
                record = CommunityUnit(**values, community_id=db.info["community_id"])
                db.add(record)
                created += 1
                action = "create"
            else:
                for name, value in values.items():
                    setattr(record, name, value)
                record.updated_at = datetime.now(timezone.utc)
                updated += 1
                action = "update"
            db.flush()
            m.record_audit(db, user, action, "community_unit", record.id, f"CSV: {record.number}")
        db.commit()
        return {"created": created, "updated": updated}

    @m.app.delete("/api/units/{record_id}", status_code=204)
    def delete_unit(record_id: int, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("units", "delete"))):
        record = m.scoped_record(db, CommunityUnit, record_id)
        if record is None:
            raise HTTPException(404, "Einheit nicht gefunden")
        community = db.get(m.CommunityRecord, db.info["community_id"])
        if any(record.id in building.get("unit_ids", []) for building in community.data.get("buildings", [])):
            raise HTTPException(409, "Einheit ist einem Gebäude zugeordnet. Bitte zuerst die Gebäudezuordnung entfernen.")
        m.record_audit(db, user, "delete", "community_unit", record.id, record.number)
        db.delete(record)
        db.commit()

    @m.app.get("/api/settings/carddav")
    def get_carddav(response: Response, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.current_user)):
        if not any(m.has_permission(db, user, area, "view") for area in ("units", "contractors")):
            raise HTTPException(403, "Keine Berechtigung für Adressbücher.")
        response.headers["Cache-Control"] = "no-store"
        return public_config(load_config(db))

    @m.app.post("/api/settings/carddav/discover")
    def discover(body: AddressbookDiscoveryInput, db: Session = Depends(m.get_scoped_db),
                 user=Depends(m.require_permission("units", "edit"))):
        try:
            config = AddressbookConnectionInput(
                server_url=body.server_url, username=body.username, password=body.password,
            ).model_dump()
            existing = load_config(db)
            if not config["password"] and existing and (
                config["server_url"], config["username"]
            ) == (existing["server_url"], existing["username"]):
                config["password"] = existing["password"]
            return {"addressbooks": discover_addressbooks(config)}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @m.app.put("/api/settings/carddav")
    def put_carddav(body: AddressbookConnectionInput, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("units", "edit"))):
        config = body.model_dump()
        existing = load_config(db)
        if not config["password"] and existing and (
            config["server_url"], config["username"]
        ) == (existing["server_url"], existing["username"]):
            config["password"] = existing["password"]
        try:
            choices = discover_addressbooks(config)
        except ValueError as error:
            raise HTTPException(422, f"CardDAV-Verbindung fehlgeschlagen: {error}") from error
        known = {entry["url"] for entry in choices}
        selected = [config[name] for name in (
            "owner_addressbook", "tenant_addressbook", "contractor_addressbook",
        ) if config[name]]
        if len(selected) != len(set(selected)):
            raise HTTPException(422, "Eigentümer, Mieter und Handwerker benötigen jeweils ein eigenes Adressbuch.")
        if any(value not in known for value in selected):
            raise HTTPException(422, "Bitte für jede Rolle ein gültiges Adressbuch auswählen.")
        row = db.get(CarddavConfiguration, db.info["community_id"])
        encrypted = key.encrypt(json.dumps(config).encode()).decode()
        if row:
            row.encrypted = encrypted
        else:
            db.add(CarddavConfiguration(community_id=db.info["community_id"], encrypted=encrypted))
        m.record_audit(db, user, "update", "settings", 0, "CardDAV-Konfiguration geändert")
        db.commit()
        return public_config(config)

    from . import carddav_contacts
    contacts = carddav_contacts.register(m, load_config)
    m.upsert_contractor_contacts = contacts["upsert_contractor_contacts"]
    m.transfer_contractor_contacts = contacts["transfer_contractor_contacts"]

    @m.app.post("/api/carddav/sync/{kind}")
    def sync_carddav(kind: str, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.current_user)):
        if kind not in KINDS:
            raise HTTPException(404, "Unbekannter CardDAV-Bereich")
        return contacts["sync"](kind, db, user)

