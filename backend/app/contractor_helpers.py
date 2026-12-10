"""Contractor and company validation helpers, split out of main.py."""

from . import main as _main  # noqa: F401
from .main import *  # noqa: F401,F403


def contractor_data(db: Session, user: User, contractor: Contractor):
    data = ContractorOutput.model_validate(contractor).model_dump()
    accessible_ids = {community.id for community in accessible_communities(db, user)}
    data["community_ids"] = [value for value in contractor.community_ids if value in accessible_ids]
    data["editable"] = set(contractor.community_ids).issubset(accessible_ids)
    scoped_ids = set(db.scalars(scoped_query(db, WorkItem).with_only_columns(WorkItem.id)))
    data["work_item_ids"] = [value for value in (contractor.work_item_ids or []) if value in scoped_ids]
    return data


def unlisted_legacy_contractor_contact(contractor: Contractor):
    name, phone, email = (getattr(contractor, field).strip() for field in ("contact_person", "mobile", "contact_email"))
    def normalize_phone(value):
        return "".join(char for char in value if char in "0123456789+*#,;")

    if not (name or phone or email) or any(
        (not name or contact.name.strip().lower() == name.lower())
        and (not phone or normalize_phone(contact.phone) == normalize_phone(phone))
        and (not email or contact.email.strip().lower() == email.lower())
        for contact in contractor.contacts
    ):
        return None
    return ContractorContact(name=name or "Ansprechpartner", phone=phone, email=email)


def set_contractor_contacts(db: Session, contractor: Contractor, body: ContractorInput):
    if body.contacts is not None:
        existing = {contact.id: contact for contact in contractor.contacts}
        retained = []
        for contact in body.contacts:
            record = existing.pop(contact.id, None) if contact.id is not None else None
            if contact.id is not None and record is None:
                raise HTTPException(status_code=400, detail="Ein Ansprechpartner gehört nicht zu dieser Firma")
            if record is None:
                record = ContractorContact(name=contact.name, phone=contact.phone, email=contact.email)
            else:
                record.name, record.phone, record.email = contact.name, contact.phone, contact.email
            retained.append(record)
        removed_ids = set(existing)
        if removed_ids and contractor_contact_is_used(db, removed_ids):
            raise HTTPException(status_code=409, detail="Ein Ansprechpartner ist noch einem Vorgang oder Termin zugeordnet")
        contractor.contacts = retained
    else:
        legacy_fields = {"contact_person": "name", "mobile": "phone", "contact_email": "email"}
        if contractor.contacts:
            legacy_contact = unlisted_legacy_contractor_contact(contractor)
            if legacy_contact:
                contractor.contacts = [*contractor.contacts, legacy_contact]
            first = contractor.contacts[0]
            for legacy, field in legacy_fields.items():
                if legacy in body.model_fields_set:
                    value = getattr(body, legacy)
                    setattr(first, field, (value or "Ansprechpartner") if field == "name" else value)
        else:
            values = {
                field: getattr(body, legacy) if legacy in body.model_fields_set else getattr(contractor, legacy)
                for legacy, field in legacy_fields.items()
            }
            if any(values.values()):
                contractor.contacts = [ContractorContact(
                    name=values["name"] or "Ansprechpartner", phone=values["phone"], email=values["email"],
                )]
    first = contractor.contacts[0] if contractor.contacts else None
    contractor.contact_person = first.name if first else ""
    contractor.mobile = first.phone if first else ""
    contractor.contact_email = first.email if first else ""


def contractor_contact_is_used(db: Session, contact_ids: set[int]) -> bool:
    for model in (WorkItem, Offer, Inspection, _main.EventNote, _main.Warranty):
        if db.scalar(select(model.id).where(model.contractor_contact_id.in_(contact_ids)).limit(1)) is not None:
            return True
    if db.scalar(select(Project.id).where(Project.implementing_contact_id.in_(contact_ids)).limit(1)) is not None:
        return True
    return any(
        task.get("contractor_contact_id") in contact_ids
        for project in db.scalars(select(Project))
        for task in project.tasks + project.milestones
    )


def validate_contractor_contact(
    db: Session, user: User, contractor_id: int | None, contact_id: int | None,
    existing_contractor_id: int | None = None, existing_contact_id: int | None = None,
):
    if contact_id is None:
        return
    if contractor_id is None:
        raise HTTPException(status_code=400, detail="Für den Ansprechpartner muss eine Firma ausgewählt werden")
    unchanged = contractor_id == existing_contractor_id and contact_id == existing_contact_id
    if not has_permission(db, user, "contractors", "view") and not unchanged:
        raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
    contractor = scoped_record(db, Contractor, contractor_id)
    contact = db.get(ContractorContact, contact_id)
    if not contractor or not contact or contact.contractor_id != contractor.id:
        raise HTTPException(status_code=400, detail="Der Ansprechpartner gehört nicht zur ausgewählten Firma")


def validate_company_assignment(
    db: Session, user: User, contractor_id: int | None, contact_id: int | None,
    existing_contractor_id: int | None = None, existing_contact_id: int | None = None,
):
    if contractor_id is not None:
        unchanged = contractor_id == existing_contractor_id
        if not has_permission(db, user, "contractors", "view") and not unchanged:
            raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
        if not scoped_record(db, Contractor, contractor_id):
            raise HTTPException(status_code=400, detail="Die ausgewählte Firma ist dieser WEG nicht zugeordnet")
    validate_contractor_contact(db, user, contractor_id, contact_id, existing_contractor_id, existing_contact_id)


def contractor_assignments(db: Session, user: User, body: ContractorInput, existing: Contractor | None = None):
    accessible_ids = {community.id for community in accessible_communities(db, user)}
    if existing and not set(existing.community_ids).issubset(accessible_ids):
        raise HTTPException(status_code=403, detail="Diese Firma ist mit weiteren WEGs geteilt. Änderungen erfordern Zugriff auf alle zugeordneten WEGs oder einen Administrator.")
    ids = body.community_ids if body.community_ids is not None else (existing.community_ids if existing else [db.info["community_id"]])
    validate_community_ids(db, ids)
    if not set(ids).issubset(accessible_ids) or db.info["community_id"] not in ids:
        raise HTTPException(status_code=403, detail="WEG-Zuordnung nicht erlaubt; die aktuelle WEG muss enthalten sein")
    if existing:
        linked_ids = set(db.scalars(select(Offer.community_id).where(Offer.contractor_id == existing.id)))
        if existing.work_item_ids:
            linked_ids.update(db.scalars(select(WorkItem.community_id).where(WorkItem.id.in_(existing.work_item_ids))))
        linked_ids.update(db.scalars(select(_main.Warranty.community_id).where(_main.Warranty.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(WorkItem.community_id).where(WorkItem.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(Inspection.community_id).where(Inspection.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(_main.EventNote.community_id).where(_main.EventNote.contractor_id == existing.id)))
        linked_ids.update(meeting.community_id for meeting in db.scalars(select(_main.Meeting))
                          if existing.id in (meeting.linked_records or {}).get("contractors", []))
        for project in db.scalars(select(Project)):
            if project.implementing_contractor_id == existing.id or any(
                task.get("contractor_id") == existing.id for task in project.tasks + project.milestones
            ):
                linked_ids.add(project.community_id)
        if not linked_ids.issubset(ids):
            raise HTTPException(status_code=409, detail="WEG-Zuordnung kann wegen verknüpfter Angebote, Gewährleistungen, Prüfungen, Ereignisse, Vorgänge oder Projekte nicht entfernt werden")
    return ids
