"""Scoped full-vCard contacts and optimistic, conflict-aware CardDAV operations."""

import hashlib
import json
import threading
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote, urljoin

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import vcard

Kind = Literal["owners", "tenants", "contractors"]


class ContactInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    vcard: str = Field(max_length=vcard.MAX_CARD_BYTES)
    unit_id: int | None = Field(default=None, gt=0)
    contractor_id: int | None = Field(default=None, gt=0)
    expected_updated_at: datetime | None = None


class ContactParseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    vcard: str = Field(max_length=vcard.MAX_CARD_BYTES)


class ContactArchiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    vcard: str = Field(max_length=vcard.MAX_CARD_BYTES)
    unit_id: int | None = Field(default=None, gt=0)
    contractor_id: int | None = Field(default=None, gt=0)


class ContactDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]
    expected_updated_at: datetime


class ConflictResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["local", "remote", "merge"]
    vcard: str | None = Field(default=None, max_length=vcard.MAX_CARD_BYTES)
    expected_updated_at: datetime
    confirm_deletion: bool = False


def _now():
    return datetime.now(timezone.utc)


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def register(m, load_config):
    from . import unit_management as dav

    class AddressContact(m.CommunityOwned, m.Base):
        __tablename__ = "address_contacts"
        __table_args__ = (UniqueConstraint("community_id", "kind", "connection_key", "uid_hash",
                                          name="uq_address_contact_uid"),)
        id: Mapped[int] = mapped_column(primary_key=True)
        kind: Mapped[str] = mapped_column(String(16))
        connection_key: Mapped[str] = mapped_column(String(64), default="")
        uid: Mapped[str] = mapped_column(Text)
        uid_hash: Mapped[str] = mapped_column(String(64), default=lambda context:
                                            hashlib.sha256(context.get_current_parameters()["uid"].encode()).hexdigest())
        vcard: Mapped[str] = mapped_column(Text)
        base_vcard: Mapped[str] = mapped_column(Text, default="")
        href: Mapped[str] = mapped_column(Text, default="")
        etag: Mapped[str] = mapped_column(Text, default="")
        unit_id: Mapped[int | None] = mapped_column(ForeignKey("community_units.id", ondelete="SET NULL"), nullable=True)
        contractor_id: Mapped[int | None] = mapped_column(ForeignKey("contractors.id", ondelete="SET NULL"), nullable=True)
        bridge_values: Mapped[str] = mapped_column(Text, default="")
        deleted: Mapped[bool] = mapped_column(Boolean, default=False)
        deletion_synced: Mapped[bool] = mapped_column(Boolean, default=False)
        conflict_vcard: Mapped[str] = mapped_column(Text, default="")
        conflict_etag: Mapped[str] = mapped_column(Text, default="")
        remote_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
        updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    m.AddressContact = AddressContact
    m.ContactArchiveInput = ContactArchiveInput
    # Serialize edits/sync in this worker; row locks below coordinate PostgreSQL workers.
    lock = threading.RLock()

    def area(kind):
        return "contractors" if kind == "contractors" else "units"

    def permission(db, user, kind, action):
        if not m.has_permission(db, user, area(kind), action):
            raise HTTPException(403, "Keine Berechtigung für dieses Adressbuch.")

    def connection_key(config, kind):
        if not config:
            return ""
        book = config[{"owners": "owner_addressbook", "tenants": "tenant_addressbook",
                       "contractors": "contractor_addressbook"}[kind]]
        if not book:
            return ""
        return hashlib.sha256(json.dumps([config["server_url"], config["username"], book]).encode()).hexdigest()

    def records(db, kind, key=None):
        if key is None:
            key = connection_key(load_config(db), kind)
        return m.scoped_query(db, AddressContact).where(
            AddressContact.kind == kind,
            AddressContact.connection_key.in_(["", key]),
        )

    def output(contact):
        return {
            "id": contact.id, "kind": contact.kind, "uid": contact.uid,
            "vcard": contact.vcard, "properties": vcard.properties(contact.vcard),
            "name": vcard.first(contact.vcard, "FN"), "unit_id": contact.unit_id,
            "contractor_id": contact.contractor_id, "deleted": contact.deleted,
            "pending": (contact.deleted and not contact.deletion_synced)
                       or (not contact.deleted and vcard.fingerprint(contact.vcard) != vcard.fingerprint(contact.base_vcard)),
            "conflict_vcard": contact.conflict_vcard, "remote_deleted": contact.remote_deleted,
            "updated_at": _aware(contact.updated_at).isoformat(),
        }

    def get_record(db, user, record_id, action):
        contact = db.scalar(m.scoped_query(db, AddressContact).where(
            AddressContact.id == record_id,
        ).with_for_update())
        if contact is None:
            raise HTTPException(404, "Kontakt nicht gefunden.")
        if contact.connection_key not in {"", connection_key(load_config(db), contact.kind)}:
            raise HTTPException(404, "Kontakt gehört nicht zum ausgewählten Adressbuch.")
        permission(db, user, contact.kind, action)
        if contact.contractor_id is not None:
            contractor = m.scoped_record(db, m.Contractor, contact.contractor_id)
            if contractor is None or (action != "view" and not m.contractor_data(db, user, contractor)["editable"]):
                raise HTTPException(403, "Keine Bearbeitungsberechtigung für die verknüpfte Firma.")
        return contact

    def check_version(contact, expected):
        if expected is None or _aware(contact.updated_at) != _aware(expected):
            raise HTTPException(409, "Der Kontakt wurde inzwischen geändert. Bitte neu laden.")

    def links(db, user, body):
        if body.unit_id is not None and (body.kind == "contractors" or m.scoped_record(db, m.CommunityUnit, body.unit_id) is None):
            raise HTTPException(422, "Die Einheit wurde in dieser WEG nicht gefunden.")
        if body.contractor_id is not None:
            contractor = m.scoped_record(db, m.Contractor, body.contractor_id)
            if body.kind != "contractors" or contractor is None:
                raise HTTPException(422, "Die Firma wurde in dieser WEG nicht gefunden.")
            if not m.contractor_data(db, user, contractor)["editable"]:
                raise HTTPException(403, "Keine Bearbeitungsberechtigung für die verknüpfte Firma.")

    def values(contact):
        return [vcard.first(contact.vcard, name) for name in ("FN", "EMAIL", "TEL")]

    def copy_to_unit(unit, contact, prefix):
        for field, value, limit in zip(("name", "email", "phone"), values(contact), (180, 255, 80)):
            setattr(unit, f"{prefix}_{field}", value[:limit])
        address = ", ".join(part for part in vcard.structured(contact.vcard, "ADR") if part)
        setattr(unit, f"{prefix}_address", address[:2000])
        setattr(unit, f"{prefix}_updated_at", _now())
        unit.updated_at = _now()

    def set_unit_contacts(unit, prefix, contacts):
        setattr(unit, f"{prefix}_contact_ids", [contact.id for contact in contacts])
        setattr(unit, f"{prefix}_contact_id", contacts[0].id if contacts else None)
        if contacts:
            copy_to_unit(unit, contacts[0], prefix)
        else:
            for suffix in ("name", "email", "phone", "address"):
                setattr(unit, f"{prefix}_{suffix}", "")
            setattr(unit, f"{prefix}_updated_at", _now())
            unit.updated_at = _now()

    m.set_unit_contacts = set_unit_contacts

    def assign_unit_contacts(db, user, unit, body):
        for prefix, kind in (("owner", "owners"), ("tenant", "tenants")):
            field = f"{prefix}_contact_id"
            multiple = f"{prefix}_contact_ids"
            explicit = getattr(body, multiple) is not None or field in body.model_fields_set
            if getattr(body, multiple) is not None:
                ids = getattr(body, multiple)
            elif field in body.model_fields_set:
                ids = [getattr(body, field)] if getattr(body, field) is not None else []
            else:
                ids = getattr(unit, multiple) or ([getattr(unit, field)] if getattr(unit, field) is not None else [])
            if explicit:
                if unit.id is not None:
                    for legacy in db.scalars(m.scoped_query(db, AddressContact).where(
                        AddressContact.kind == kind, AddressContact.unit_id == unit.id,
                    )):
                        legacy.unit_id = None
            assigned = []
            for contact_id in ids:
                contact = get_record(db, user, contact_id, "view")
                if contact.kind != kind or contact.deleted:
                    raise HTTPException(422, "Bitte einen aktiven Kontakt aus dem passenden Adressbuch auswählen.")
                assigned.append(contact)
            if assigned or explicit:
                set_unit_contacts(unit, prefix, assigned)
            else:
                setattr(unit, multiple, [])

    m.assign_unit_contacts = assign_unit_contacts

    def project(db, user, contact):
        if contact.kind != "contractors" and contact.id is not None:
            prefix = "owner" if contact.kind == "owners" else "tenant"
            for unit in db.scalars(m.scoped_query(db, m.CommunityUnit)):
                ids = getattr(unit, f"{prefix}_contact_ids") or (
                    [getattr(unit, f"{prefix}_contact_id")] if getattr(unit, f"{prefix}_contact_id") else [])
                if contact.id not in ids:
                    continue
                remaining = [db.get(AddressContact, value) for value in ids if value != contact.id or not contact.deleted]
                set_unit_contacts(unit, prefix, [entry for entry in remaining if entry is not None and not entry.deleted])
        if contact.deleted:
            return
        name, email, phone = values(contact)
        if contact.kind == "contractors" and vcard.first(contact.vcard, "X-BEIRATIO-CONTRACTOR-CONTACT-ID"):
            return
        if contact.unit_id:
            unit = m.scoped_record(db, m.CommunityUnit, contact.unit_id)
            primary = db.scalar(m.scoped_query(db, AddressContact).where(
                AddressContact.kind == contact.kind, AddressContact.unit_id == contact.unit_id,
                AddressContact.deleted.is_(False),
            ).order_by(AddressContact.id).limit(1))
            if unit is not None and (primary is None or primary is contact) and getattr(unit, f"{'owner' if contact.kind == 'owners' else 'tenant'}_contact_id") is None:
                prefix = "owner" if contact.kind == "owners" else "tenant"
                set_unit_contacts(unit, prefix, [contact])
        if contact.contractor_id:
            contractor = m.scoped_record(db, m.Contractor, contact.contractor_id)
            primary = db.scalar(m.scoped_query(db, AddressContact).where(
                AddressContact.kind == contact.kind, AddressContact.contractor_id == contact.contractor_id,
                AddressContact.deleted.is_(False),
            ).order_by(AddressContact.id).limit(1))
            if contractor is not None and (primary is None or primary is contact):
                if not m.contractor_data(db, user, contractor)["editable"]:
                    raise HTTPException(403, "Keine Bearbeitungsberechtigung für die verknüpfte Firma.")
                contractor.name = ((vcard.structured(contact.vcard, "ORG")[0] or name).strip() or "Kontakt")[:180]
                try:
                    contractor.email = m.ContractorInput.validate_email(email[:255])
                except ValueError:
                    contractor.email = ""
                contractor.phone = phone[:80]
                for name, field in (("URL", "website"), ("NOTE", "notes")):
                    value = vcard.first(contact.vcard, name)
                    if value:
                        if field == "website":
                            try:
                                m.ContractorInput.validate_website(value[:2048])
                            except ValueError:
                                continue
                        setattr(contractor, field, value[:2048] if field == "website" else value)
                for model in (m.Offer, m.Warranty):
                    for linked in db.scalars(select(model).where(model.contractor_id == contractor.id)):
                        linked.supplier = contractor.name
                contact.bridge_values = json.dumps([contractor.name, contractor.email, contractor.phone])
                return
        contact.bridge_values = json.dumps(values(contact))

    @m.app.post("/api/contacts/parse")
    def parse_contact(body: ContactParseInput, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.current_user)):
        permission(db, user, body.kind, "view")
        try:
            text = vcard.normalize(body.vcard)
            return {"vcard": text, "properties": vcard.properties(text)}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @m.app.get("/api/contacts")
    def list_contacts(kind: Kind, response: Response, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.current_user)):
        permission(db, user, kind, "view")
        response.headers["Cache-Control"] = "no-store"
        return [output(contact) for contact in db.scalars(records(db, kind).order_by(AddressContact.id))
                if not contact.deletion_synced]

    @m.app.post("/api/contacts", status_code=201)
    def create_contact(body: ContactInput, db: Session = Depends(m.get_scoped_db),
                       user=Depends(m.current_user)):
        with lock:
            permission(db, user, body.kind, "create")
            links(db, user, body)
            try:
                text = vcard.normalize(body.vcard)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            uid = vcard.first(text, "UID")
            if db.scalar(records(db, body.kind).where(AddressContact.uid == uid)):
                raise HTTPException(409, "Diese Kontakt-UID ist im Adressbuch bereits vorhanden.")
            contact = AddressContact(
                community_id=db.info["community_id"], kind=body.kind, uid=uid, vcard=text,
                connection_key=connection_key(load_config(db), body.kind),
                unit_id=body.unit_id, contractor_id=body.contractor_id,
            )
            db.add(contact)
            db.flush()
            project(db, user, contact)
            db.flush()
            m.record_audit(db, user, "create", area(body.kind) + "_contact", contact.id, vcard.first(text, "FN"))
            db.commit()
            return transfer_output(db, user, contact, "create")

    @m.app.put("/api/contacts/{record_id}")
    def edit_contact(record_id: int, body: ContactInput, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.current_user)):
        with lock:
            contact = get_record(db, user, record_id, "edit")
            check_version(contact, body.expected_updated_at)
            if contact.kind != body.kind or contact.deleted:
                raise HTTPException(409, "Adressbuchwechsel und Änderungen gelöschter Kontakte sind nicht zulässig.")
            links(db, user, body)
            try:
                contact.vcard = vcard.normalize(body.vcard, contact.uid)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if contact.unit_id is not None and body.unit_id != contact.unit_id:
                previous = m.scoped_record(db, m.CommunityUnit, contact.unit_id)
                prefix = "owner" if contact.kind == "owners" else "tenant"
                if previous is not None and getattr(previous, f"{prefix}_contact_id") == contact.id:
                    remaining = [db.get(AddressContact, value) for value in getattr(previous, f"{prefix}_contact_ids") if value != contact.id]
                    set_unit_contacts(previous, prefix, [entry for entry in remaining if entry is not None and not entry.deleted])
            contact.unit_id, contact.contractor_id = body.unit_id, body.contractor_id
            contact.updated_at = _now()
            project(db, user, contact)
            m.record_audit(db, user, "update", area(contact.kind) + "_contact", contact.id, vcard.first(contact.vcard, "FN"))
            db.commit()
            return transfer_output(db, user, contact, "edit")

    @m.app.delete("/api/contacts/{record_id}")
    def delete_contact(record_id: int, body: ContactDeletion, db: Session = Depends(m.get_scoped_db),
                       user=Depends(m.current_user)):
        with lock:
            contact = get_record(db, user, record_id, "delete")
            check_version(contact, body.expected_updated_at)
            contact.deleted = True
            contact.deletion_synced = False
            contact.updated_at = _now()
            project(db, user, contact)
            m.record_audit(db, user, "delete", area(contact.kind) + "_contact", contact.id, vcard.first(contact.vcard, "FN"))
            db.commit()
            return transfer_output(db, user, contact, "delete")

    @m.app.post("/api/contacts/{record_id}/resolve")
    def resolve_contact(record_id: int, body: ConflictResolution, db: Session = Depends(m.get_scoped_db),
                        user=Depends(m.current_user)):
        with lock:
            contact = get_record(db, user, record_id, "edit")
            check_version(contact, body.expected_updated_at)
            if not contact.conflict_vcard and not contact.remote_deleted:
                raise HTTPException(409, "Für diesen Kontakt liegt kein Konflikt vor.")
            if body.choice == "remote":
                if contact.remote_deleted:
                    permission(db, user, contact.kind, "delete")
                    if not body.confirm_deletion:
                        raise HTTPException(422, "Die entfernte Löschung muss ausdrücklich bestätigt werden.")
                    contact.deleted = contact.deletion_synced = True
                else:
                    contact.vcard = contact.conflict_vcard
                    contact.deleted = contact.deletion_synced = False
            else:
                if contact.deleted:
                    permission(db, user, contact.kind, "delete")
                    if not body.confirm_deletion:
                        raise HTTPException(422, "Die Löschung muss ausdrücklich bestätigt werden.")
                if body.choice == "merge":
                    try:
                        contact.vcard = vcard.normalize(body.vcard or "", contact.uid)
                    except ValueError as error:
                        raise HTTPException(422, str(error)) from error
            contact.base_vcard = contact.conflict_vcard
            contact.etag = contact.conflict_etag
            if contact.remote_deleted:
                contact.href = ""
            contact.conflict_vcard = contact.conflict_etag = ""
            contact.remote_deleted = False
            contact.updated_at = _now()
            project(db, user, contact)
            m.record_audit(db, user, "resolve", area(contact.kind) + "_contact", contact.id, body.choice)
            db.commit()
            return transfer_output(db, user, contact, "delete" if contact.deleted else "edit")

    def seed_contacts(db, user, kind, key, remote):
        existing = list(db.scalars(m.scoped_query(db, AddressContact).where(AddressContact.kind == kind)))
        linked_ids = {entry.contractor_id if kind == "contractors" else entry.unit_id for entry in existing}
        source = m.Contractor if kind == "contractors" else m.CommunityUnit
        for record in db.scalars(m.scoped_query(db, source)):
            if record.id in linked_ids:
                continue
            if kind == "contractors":
                if not m.contractor_data(db, user, record)["editable"]:
                    continue
                name, email, phone = record.name, record.email, record.phone
                uid = f"beiratio-{db.info['community_id']}-contractor-{record.id}@beiratio"
            else:
                prefix = "owner" if kind == "owners" else "tenant"
                if getattr(record, f"{prefix}_contact_id") is not None:
                    continue
                name, email, phone = [getattr(record, f"{prefix}_{field}") for field in ("name", "email", "phone")]
                uid = getattr(record, f"{prefix}_uid") or f"beiratio-{db.info['community_id']}-{kind}-{record.id}@beiratio"
            if not name:
                continue
            text = dav._card({"uid": uid, "name": name, "email": email, "phone": phone,
                              "kind": kind, "unit": record.number if kind != "contractors" else "",
                              "id": record.id, "revision": _now()})
            if kind == "contractors":
                for field, value in (("URL", record.website), ("NOTE", record.notes), ("TITLE", record.contact_person)):
                    if value:
                        text = vcard.set_first(text, field, value)
                if record.mobile:
                    entries = vcard.properties(text)
                    entries.append({"group": "", "name": "TEL", "parameters": ";TYPE=CELL", "value": vcard.escape(record.mobile)})
                    text = vcard.serialize(entries)
                if record.street or record.city or record.postal_code:
                    entries = vcard.properties(text)
                    entries.append({"group": "", "name": "ADR", "parameters": ";TYPE=WORK",
                                    "value": ";;" + ";".join(vcard.escape(value) for value in
                                                           (record.street, record.city, "", record.postal_code, ""))})
                    text = vcard.serialize(entries)
            contact = AddressContact(community_id=db.info["community_id"], kind=kind, connection_key=key,
                                     uid=uid, vcard=text, bridge_values=json.dumps([name, email, phone]),
                                     contractor_id=record.id if kind == "contractors" else None,
                                     unit_id=record.id if kind != "contractors" else None)
            entry = remote.get(uid)
            if entry is None and kind != "contractors":
                matches = [entry for entry in remote.values()
                           if vcard.first(entry["vcard"], "X-BEIRATIO-UNIT") == record.number]
                entry = matches[0] if len(matches) == 1 else None
            if entry:
                contact.uid = vcard.first(entry["vcard"], "UID")
                contact.base_vcard = entry["vcard"]
                contact.href, contact.etag = entry["href"], entry["etag"]
                contact.vcard = entry["vcard"]
                local_modified = False
                old_etag = ""
                if kind != "contractors":
                    synced_at = getattr(record, f"{prefix}_synced_at")
                    local_modified = synced_at is not None and _aware(getattr(record, f"{prefix}_updated_at")) > _aware(synced_at)
                    old_etag = getattr(record, f"{prefix}_etag")
                differs = [name, email, phone] != [vcard.first(entry["vcard"], field) for field in ("FN", "EMAIL", "TEL")]
                if differs and (local_modified or not old_etag):
                    for field, value in zip(("FN", "EMAIL", "TEL"), (name, email, phone)):
                        contact.vcard = vcard.set_first(contact.vcard, field, value)
                    if not old_etag or old_etag != entry["etag"]:
                        contact.conflict_vcard, contact.conflict_etag = entry["vcard"], entry["etag"]
            db.add(contact)
        db.flush()

    def bridge_edits(db, user, contact):
        if contact.deleted:
            return
        if contact.kind == "contractors" and vcard.first(contact.vcard, "X-BEIRATIO-CONTRACTOR-CONTACT-ID"):
            return
        record = m.scoped_record(db, m.Contractor if contact.kind == "contractors" else m.CommunityUnit,
                                 contact.contractor_id if contact.kind == "contractors" else contact.unit_id) \
            if (contact.contractor_id or contact.unit_id) else None
        if record is None:
            return
        if contact.kind == "contractors":
            if not m.contractor_data(db, user, record)["editable"]:
                raise HTTPException(403, "Keine Bearbeitungsberechtigung für die verknüpfte Firma.")
            primary = db.scalar(m.scoped_query(db, AddressContact).where(
                AddressContact.kind == contact.kind, AddressContact.contractor_id == record.id,
                AddressContact.deleted.is_(False),
            ).order_by(AddressContact.id).limit(1))
            if primary is not contact:
                return
            current = [record.name, record.email, record.phone]
        else:
            prefix = "owner" if contact.kind == "owners" else "tenant"
            if getattr(record, f"{prefix}_contact_id") not in (None, contact.id):
                return
            primary = db.scalar(m.scoped_query(db, AddressContact).where(
                AddressContact.kind == contact.kind, AddressContact.unit_id == record.id,
                AddressContact.deleted.is_(False),
            ).order_by(AddressContact.id).limit(1))
            if primary is not contact:
                return
            current = [getattr(record, f"{prefix}_{field}") for field in ("name", "email", "phone")]
        previous = json.loads(contact.bridge_values) if contact.bridge_values else current
        for index, name in enumerate(("FN", "EMAIL", "TEL")):
            if current[index] != previous[index]:
                if contact.kind == "contractors" and name == "FN":
                    if vcard.first(contact.vcard, "FN") == previous[index]:
                        contact.vcard = vcard.set_first(contact.vcard, "FN", current[index])
                    contact.vcard = vcard.set_first(contact.vcard, "ORG", current[index])
                else:
                    contact.vcard = vcard.set_first(contact.vcard, name, current[index])
                contact.updated_at = _now()
        contact.bridge_values = json.dumps(current)

    def conflict(contact, entry):
        contact.conflict_vcard = entry["vcard"] if entry else ""
        contact.conflict_etag = entry["etag"] if entry else ""
        contact.remote_deleted = entry is None
        contact.updated_at = _now()

    def synchronized(contact, text, href, etag):
        contact.vcard = contact.base_vcard = text
        contact.href, contact.etag = href, etag
        contact.conflict_vcard = contact.conflict_etag = ""
        contact.remote_deleted = False
        contact.updated_at = _now()

    def sync(kind, db, user, contact_id=None, action="edit"):
        permission(db, user, kind, action if contact_id is not None else "edit")
        config = load_config(db)
        key = connection_key(config, kind)
        if not key:
            raise HTTPException(409, "Bitte zuerst die CardDAV-Verbindung und dieses Adressbuch einrichten.")
        book = config[{"owners": "owner_addressbook", "tenants": "tenant_addressbook",
                       "contractors": "contractor_addressbook"}[kind]]
        result = {"imported": 0, "exported": 0, "unchanged": 0, "deleted": 0, "conflicts": 0, "errors": []}
        with lock:
            # Coordinate initial materialization across PostgreSQL workers.
            db.scalar(select(m.CommunityRecord).where(m.CommunityRecord.id == db.info["community_id"]).with_for_update())
            try:
                remote = dav._read_book(config, book)
                if contact_id is None:
                    seed_contacts(db, user, kind, key, remote)
                query = records(db, kind, key)
                if contact_id is not None:
                    query = query.where(AddressContact.id == contact_id)
                contacts = list(db.scalars(query.order_by(AddressContact.id).with_for_update()))
                by_uid = {contact.uid: contact for contact in contacts}
                for uid, entry in (remote.items() if contact_id is None else ()):
                    if uid in by_uid:
                        continue
                    if not m.has_permission(db, user, area(kind), "create"):
                        result["errors"].append("Keine Berechtigung zum Import neuer Kontakte.")
                        continue
                    text = vcard.normalize(entry["vcard"], uid)
                    contact = AddressContact(community_id=db.info["community_id"], kind=kind,
                                             connection_key=key, uid=uid, vcard=text, base_vcard=text,
                                             href=entry["href"], etag=entry["etag"])
                    number = vcard.first(text, "X-BEIRATIO-UNIT")
                    if kind != "contractors" and number:
                        unit = db.scalar(m.scoped_query(db, m.CommunityUnit).where(m.CommunityUnit.number == number))
                        if unit is not None:
                            contact.unit_id = unit.id
                    if kind == "contractors":
                        trade = m.read_setting(db, "trades", m.DEFAULT_TRADES)[0]
                        contractor = m.Contractor(
                            name=((vcard.structured(text, "ORG")[0] or vcard.first(text, "FN")).strip() or "Kontakt")[:180],
                            trade=trade, trades=[trade],
                        )
                        contractor.memberships = [m.ContractorCommunity(community_id=db.info["community_id"])]
                        db.add(contractor)
                        db.flush()
                        contact.contractor_id = contractor.id
                    db.add(contact)
                    db.flush()
                    project(db, user, contact)
                    by_uid[uid] = contact
                    result["imported"] += 1
                db.commit()
                # Commit each successful operation: remote writes cannot be rolled back.
                for contact in contacts:
                    contact = db.scalar(records(db, kind, key).where(AddressContact.id == contact.id).with_for_update())
                    if contact is None:
                        continue
                    if contact.deletion_synced:
                        continue
                    if contact_id is None:
                        bridge_edits(db, user, contact)
                    entry = remote.get(contact.uid)
                    local_changed = vcard.fingerprint(contact.vcard) != vcard.fingerprint(contact.base_vcard)
                    remote_changed = entry is not None and vcard.fingerprint(entry["vcard"]) != vcard.fingerprint(contact.base_vcard)
                    if entry and vcard.fingerprint(entry["vcard"]) == vcard.fingerprint(contact.vcard) and not contact.deleted:
                        synchronized(contact, entry["vcard"], entry["href"], entry["etag"])
                        project(db, user, contact)
                        result["unchanged"] += 1
                    elif contact.conflict_vcard or contact.remote_deleted:
                        conflict(contact, entry)
                        result["conflicts"] += 1
                    elif (entry and remote_changed and (local_changed or contact.deleted)) \
                            or (entry is None and contact.href and not contact.deleted):
                        conflict(contact, entry)
                        result["conflicts"] += 1
                    elif contact.deleted:
                        permission(db, user, kind, "delete")
                        if entry:
                            if not entry["etag"]:
                                raise ValueError("Der Server liefert kein ETag; sichere Löschung nicht möglich.")
                            dav._dav_request(config, entry["href"], "DELETE", b"", {"If-Match": entry["etag"]})
                        contact.deletion_synced = True
                        result["deleted"] += 1
                    elif entry and not local_changed:
                        synchronized(contact, entry["vcard"], entry["href"], entry["etag"])
                        project(db, user, contact)
                        result["imported"] += 1
                    else:
                        href = entry["href"] if entry else urljoin(book, quote(hashlib.sha256(contact.uid.encode()).hexdigest() + ".vcf"))
                        if entry and not entry["etag"]:
                            raise ValueError("Der Server liefert kein ETag; sicheres Überschreiben nicht möglich.")
                        headers = {"If-Match": entry["etag"]} if entry else {"If-None-Match": "*"}
                        text = vcard.set_first(contact.vcard, "REV", _now().strftime("%Y%m%dT%H%M%SZ"))
                        dav._dav_request(config, href, "PUT", text.encode("utf-8"), headers)
                        # Re-read server canonicalization and ETag after a successful write.
                        synchronized(contact, text, href, "")
                        try:
                            content, response_headers = dav._dav_request(config, href, "GET")
                            saved_text = vcard.normalize(content.decode("utf-8-sig"), contact.uid)
                            etag = next((value for name, value in response_headers.items() if name.lower() == "etag"), "")
                            synchronized(contact, saved_text, href, etag)
                            project(db, user, contact)
                        except ValueError:
                            result["errors"].append("Kontakt übertragen; Serverstand wird beim nächsten Abgleich erneut geprüft.")
                        result["exported"] += 1
                    contact.connection_key = key
                    db.commit()
                db.commit()
            except ValueError as error:
                # A precondition failure is shown as a conflict, never blindly retried.
                if "412" in str(error) and "contact" in locals():
                    conflict(contact, remote.get(contact.uid))
                    db.commit()
                    result["conflicts"] += 1
                    result["errors"].append("Der Serverkontakt wurde während der Übertragung geändert. Erneut synchronisieren.")
                else:
                    db.rollback()
                    result["errors"].append(str(error))
            m.record_audit(db, user, "sync", area(kind) + "_contact", 0, json.dumps(result, ensure_ascii=False))
            db.commit()
        return result

    def transfer_output(db, user, contact, action):
        key = connection_key(load_config(db), contact.kind)
        if not key:
            return {**output(contact), "transfer": {"status": "local", "errors": []}}
        if contact.connection_key not in {"", key}:
            return {**output(contact), "transfer": {"status": "pending", "errors": [
                "Das ausgewählte Adressbuch wurde inzwischen geändert. Bitte neu laden.",
            ]}}
        result = sync(contact.kind, db, user, contact_id=contact.id, action=action)
        db.refresh(contact)
        data = output(contact)
        completed = any(result[field] for field in ("imported", "exported", "unchanged", "deleted"))
        status = "conflict" if data["conflict_vcard"] or data["remote_deleted"] else (
            "pending" if data["pending"] or result["errors"] and not completed else "synced")
        return {**data, "transfer": {"status": status, "errors": result["errors"]}}

    def upsert_contractor_contacts(db, user, contractor):
        config = load_config(db)
        key = connection_key(config, "contractors")
        db.flush()
        for person in contractor.contacts:
            if not (person.name or person.phone or person.email):
                continue
            uid = f"beiratio-{db.info['community_id']}-contractor-contact-{person.id}@beiratio"
            contact = db.scalar(records(db, "contractors", key).where(AddressContact.uid == uid))
            created = contact is None
            changed = created
            if contact is not None and contact.contractor_id != contractor.id:
                raise HTTPException(409, "Die CardDAV-Kontaktzuordnung stimmt nicht mit der Firma überein.")

            name = person.name.strip() or "Ansprechpartner"
            company = f"[inaktiv] {contractor.name}" if contractor.inactive else contractor.name
            controlled = {
                "VERSION", "UID", "FN", "N", "ORG", "EMAIL", "TEL", "ADR", "URL",
                "CATEGORIES", "NOTE", "REV", "X-BEIRATIO-CONTRACTOR-CONTACT-ID", "X-BEIRATIO-INACTIVE",
            }
            entries = [entry for entry in vcard.properties(contact.vcard) if entry["name"] not in controlled] \
                if contact is not None else []
            entries.extend([
                {"group": "", "name": "VERSION", "parameters": "", "value": "3.0"},
                {"group": "", "name": "UID", "parameters": "", "value": vcard.escape(uid)},
                {"group": "", "name": "FN", "parameters": "", "value": vcard.escape(name)},
                {"group": "", "name": "N", "parameters": "", "value": ";" + vcard.escape(name) + ";;;"},
                {"group": "", "name": "ORG", "parameters": "", "value": vcard.escape(company)},
                {"group": "", "name": "X-BEIRATIO-CONTRACTOR-CONTACT-ID", "parameters": "",
                 "value": str(person.id)},
            ])
            if contractor.inactive:
                entries.append({"group": "", "name": "X-BEIRATIO-INACTIVE", "parameters": "", "value": "1"})
            if person.email:
                entries.append({"group": "", "name": "EMAIL", "parameters": ";TYPE=WORK",
                                "value": vcard.escape(person.email)})
            if contractor.email:
                entries.append({"group": "", "name": "EMAIL", "parameters": ";TYPE=WORK",
                                "value": vcard.escape(contractor.email)})
            if person.phone:
                entries.append({"group": "", "name": "TEL", "parameters": ";TYPE=WORK,VOICE",
                                "value": vcard.escape(person.phone)})
            if contractor.phone:
                entries.append({"group": "", "name": "TEL", "parameters": ";TYPE=WORK,VOICE",
                                "value": vcard.escape(contractor.phone)})
            if contractor.street or contractor.city or contractor.postal_code:
                address = ";;" + ";".join(vcard.escape(value) for value in (
                    contractor.street, contractor.city, "", contractor.postal_code, "",
                ))
                entries.append({"group": "", "name": "ADR", "parameters": ";TYPE=WORK", "value": address})
            if contractor.website:
                entries.append({"group": "", "name": "URL", "parameters": "",
                                "value": vcard.escape(contractor.website)})
            categories = list(contractor.trades or [contractor.trade])
            if contractor.important:
                categories.append("Wichtiger Kontakt")
            if contractor.inactive:
                categories.append("Inaktiv")
            if categories:
                entries.append({"group": "", "name": "CATEGORIES", "parameters": "",
                                "value": ",".join(vcard.escape(value) for value in categories)})
            notes = "\n\n".join(value for value in (contractor.services, contractor.notes) if value)
            if notes:
                entries.append({"group": "", "name": "NOTE", "parameters": "", "value": vcard.escape(notes)})
            text = vcard.serialize(entries)
            if contact is None:
                contact = AddressContact(
                    community_id=db.info["community_id"], kind="contractors", connection_key=key,
                    uid=uid, vcard=text, contractor_id=contractor.id,
                )
                db.add(contact)
            elif vcard.fingerprint(contact.vcard) != vcard.fingerprint(text):
                contact.vcard = text
                contact.updated_at = _now()
                changed = True
            db.flush()
            if changed and not contact.deleted:
                m.record_audit(db, user, "create" if created else "update",
                               "contractors_contact", contact.id, name)

    def transfer_contractor_contacts(db, user, contractor):
        key = connection_key(load_config(db), "contractors")
        errors = []
        for person in contractor.contacts:
            if not (person.name or person.phone or person.email):
                continue
            uid = f"beiratio-{db.info['community_id']}-contractor-contact-{person.id}@beiratio"
            contact = db.scalar(records(db, "contractors", key).where(AddressContact.uid == uid))
            if contact is not None and not contact.deleted:
                result = transfer_output(db, user, contact, "edit" if contact.href else "create")
                errors.extend(result["transfer"]["errors"])
                if result["transfer"]["status"] == "conflict":
                    errors.append(f"CardDAV-Konflikt beim Kontakt „{person.name or 'Ansprechpartner'}“.")
        return list(dict.fromkeys(errors))

    return {
        "sync": sync,
        "upsert_contractor_contacts": upsert_contractor_contacts,
        "transfer_contractor_contacts": transfer_contractor_contacts,
    }
