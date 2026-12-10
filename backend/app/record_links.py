"""Bidirectional views and atomic changes of existing record relationships."""

from copy import deepcopy
import json

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy import inspect

from .work_item_links import RecordLinkChange, RecordLinksInput, linked_models


ENTITIES = {"items": "work_item", "projects": "project", "warranties": "warranty",
            "offers": "offer", "inspections": "inspection", "resolutions": "resolution",
            "events": "event_note", "agenda": "agenda_item", "meetings": "meeting", "documents": "document",
            "contractors": "contractor", "appointments": "appointment"}


def models(m):
    return {"items": m.WorkItem, **linked_models(m)}


def permission_checker(m, db, user):
    """Memoizes permission lookups, which read settings from the database."""
    cache = {}

    def has(area, action):
        if (area, action) not in cache:
            cache[(area, action)] = m.has_permission(db, user, area, action)
        return cache[(area, action)]
    return has


def visible(m, db, user, area, record, has=None):
    has = has or (lambda target, action: m.has_permission(db, user, target, action))
    return has(area, "view") and (
        area != "appointments" or m.can_view_appointment_activity(db, user, record))


def editable(m, db, user, area, record, has=None, communities=None):
    has = has or (lambda target, action: m.has_permission(db, user, target, action))
    if not visible(m, db, user, area, record, has) or not has(area, "edit"):
        return False
    if area != "contractors":
        return True
    if communities is None:
        communities = {community.id for community in m.accessible_communities(db, user)}
    return set(record.community_ids).issubset(communities)


def get_record(m, db, user, area, record_id):
    model = models(m).get(area)
    if model is None:
        raise HTTPException(404, "Fachbereich nicht gefunden")
    if not m.has_permission(db, user, area, "view"):
        raise HTTPException(403, "Keine Berechtigung für diesen Fachbereich")
    record = m.scoped_record(db, model, record_id)
    if record is None or not visible(m, db, user, area, record):
        raise HTTPException(404, "Verknüpfter Eintrag nicht gefunden")
    return record


def company_field(area):
    if area in {"items", "offers", "warranties", "inspections", "events"}:
        return "contractor_id"
    return "implementing_contractor_id" if area == "projects" else None


def supports(first_area, first, second_area, second):
    if first_area == second_area:
        return False
    return (
        (first_area == "meetings" or second_area == "meetings")
        or
        first_area == "items" and hasattr(second, "work_item_ids")
        or second_area == "items" and hasattr(first, "work_item_ids")
        or first_area == "documents" and hasattr(second, "documents")
        or second_area == "documents" and hasattr(first, "documents")
        or first_area == "contractors" and company_field(second_area) is not None
        or second_area == "contractors" and company_field(first_area) is not None
    )


def edges(first_area, first, second_area, second):
    result = []
    for area, record, other_area, other in (
        (first_area, first, second_area, second), (second_area, second, first_area, first),
    ):
        if area == "meetings" and other_area != "items" and other.id in (record.linked_records or {}).get(other_area, []):
            result.append((area, record, "linked_records"))
        if other_area == "items" and hasattr(record, "work_item_ids"):
            legacy = (area == "resolutions" and other.number in (record.work_item_numbers or [])
                      or area == "events" and other.number and other.number == record.work_item_number)
            if other.id in (record.work_item_ids or []) or legacy:
                result.append((area, record, "work_item_ids"))
        if other_area == "documents" and hasattr(record, "documents") and other.id in record.document_ids:
            result.append((area, record, "documents"))
        if other_area == "contractors" and company_field(area):
            field = company_field(area)
            assigned = getattr(record, field) == other.id
            if area == "projects":
                assigned = assigned or any(entry.get("contractor_id") == other.id
                                           for entry in record.tasks + record.milestones)
            if assigned:
                result.append((area, record, field))
    return result


def adding_owner(first_area, first, second_area, second):
    for area, record, other_area in ((first_area, first, second_area), (second_area, second, first_area)):
        if other_area == "items" and hasattr(record, "work_item_ids"):
            return area, record, "work_item_ids"
        if area == "meetings":
            return area, record, "linked_records"
        if other_area == "documents" and hasattr(record, "documents"):
            return area, record, "documents"
        if other_area == "contractors" and company_field(area):
            return area, record, company_field(area)
    return None


def entry_title(target):
    return next((getattr(target, key) for key in ("title", "subject", "name", "object_name")
                 if getattr(target, key, None)), str(target.id))


def catalog(m, db, user, area, record, options=False, query="", area_filter=None, limit=None, offset=0, counter=None, skip_areas=()):
    """Linked entries are always returned. With options, unlinked candidates are filtered by
    query/area_filter and paged (limit/offset); counter["total"] receives their total count."""
    result = []
    has = permission_checker(m, db, user)
    document_versions = ({entry["id"]: entry for entry in m.document_catalog(db, include_versions=True)}
                         if has("documents", "view") else {})
    communities = None
    needle = query.strip().casefold()
    total = 0
    seen = set()
    for target_area, model in models(m).items():
        if target_area == area or target_area in skip_areas or not has(target_area, "view"):
            continue
        for target in db.scalars(m.scoped_query(db, model).order_by(model.id)):
            if not supports(area, record, target_area, target) or not visible(m, db, user, target_area, target, has):
                continue
            current = edges(area, record, target_area, target)
            seen.add(target_area)
            if not options and not current:
                continue
            title = entry_title(target)
            if not current:
                if area_filter and target_area != area_filter:
                    continue
                if needle and needle not in f"{title} {getattr(target, 'status', '') or ''} {getattr(target, 'number', '') or ''}".casefold():
                    continue
                total += 1
                if total <= offset or (limit is not None and total > offset + limit):
                    continue
            if communities is None and "contractors" in (area, target_area):
                communities = {community.id for community in m.accessible_communities(db, user)}
            owner = adding_owner(area, record, target_area, target)
            changeable = all(editable(m, db, user, owner_area, owner_record, has, communities)
                             for owner_area, owner_record, _ in current) if current else (
                owner is not None and editable(m, db, user, owner[0], owner[1], has, communities))
            document = document_versions.get(target.id, {}) if target_area == "documents" else {}
            result.append({"area": target_area, "id": target.id, "title": title,
                           "status": getattr(target, "status", ""), "linked": bool(current),
                           "number": target.number if target_area == "items" else None,
                           "version": document.get("version"),
                           "version_count": document.get("version_count"),
                           "is_latest": document.get("is_latest"),
                           "latest_version": document.get("latest_version"),
                           "filename": document.get("filename"),
                           "can_change": changeable, "can_edit": editable(m, db, user, target_area, target, has, communities)})
    if counter is not None:
        counter["total"] = total
        counter["areas"] = sorted(seen)
    return result


def snapshot(record):
    values = {column.key: deepcopy(getattr(record, column.key)) for column in inspect(record).mapper.column_attrs}
    if hasattr(record, "documents"):
        values["document_ids"] = list(record.document_ids)
    return values


def clear_company(record, field, company_id):
    if getattr(record, field) == company_id:
        setattr(record, field, None)
        contact_field = "implementing_contact_id" if field == "implementing_contractor_id" else "contractor_contact_id"
        setattr(record, contact_field, None)
        for key in ("contractor_contact_name", "contractor_contact_phone"):
            if hasattr(record, key):
                setattr(record, key, "")
    if field == "implementing_contractor_id":
        for kind in ("tasks", "milestones"):
            setattr(record, kind, [{**entry, "contractor_id": None, "contractor_contact_id": None}
                                  if entry.get("contractor_id") == company_id else entry for entry in getattr(record, kind)])


def apply_changes(m, db, user, area, record, changes):
    if not changes:
        return
    if not record.id:
        raise HTTPException(422, "Weitere Verknüpfungen können nach dem Anlegen bearbeitet werden")
    touched = {}
    for change in sorted(changes, key=lambda value: value.linked):
        target = get_record(m, db, user, change.area, change.id)
        if not supports(area, record, change.area, target):
            raise HTTPException(422, "Diese Fachbereiche unterstützen keine direkte Verknüpfung")
        current = edges(area, record, change.area, target)
        if bool(current) == change.linked:
            continue
        owners = current if not change.linked else [adding_owner(area, record, change.area, target)]
        if any(owner is None or not editable(m, db, user, owner[0], owner[1]) for owner in owners):
            raise HTTPException(403, "Keine Berechtigung zum Bearbeiten dieser Verknüpfung")
        for owner_area, owner, field in owners:
            key = (owner_area, owner.id)
            touched.setdefault(key, (owner, snapshot(owner)))
            other = target if owner is record else record
            if field == "work_item_ids":
                selected = list(owner.work_item_ids or [])
                if change.linked:
                    if len(selected) >= 100:
                        raise HTTPException(422, "Höchstens 100 Vorgänge je Eintrag verknüpfen")
                    selected.append(other.id)
                else:
                    selected = [value for value in selected if value != other.id]
                    if owner_area == "resolutions" and other.number:
                        owner.work_item_numbers = [value for value in owner.work_item_numbers if value != other.number]
                    if owner_area == "events" and owner.work_item_number == other.number:
                        owner.work_item_number = None
                owner.work_item_ids = selected
            elif field == "linked_records":
                other_area = change.area if owner is record else area
                links = dict(owner.linked_records or {})
                selected = list(links.get(other_area, []))
                if change.linked:
                    if sum(len(ids) for ids in links.values()) >= 100:
                        raise HTTPException(422, "Höchstens 100 weitere Einträge je Besprechungspunkt verknüpfen")
                    selected.append(other.id)
                else:
                    selected = [value for value in selected if value != other.id]
                if selected:
                    links[other_area] = selected
                else:
                    links.pop(other_area, None)
                owner.linked_records = links
            elif field == "documents":
                if change.linked and len(owner.document_ids) >= 100:
                    raise HTTPException(422, "Höchstens 100 Dokumente je Eintrag verknüpfen")
                owner.documents = [*owner.documents, other] if change.linked else [
                    document for document in owner.documents if document.id != other.id]
            elif change.linked:
                if getattr(owner, field) not in (None, other.id):
                    raise HTTPException(409, "Zuerst die bisherige Firmenzuordnung entfernen")
                setattr(owner, field, other.id)
                if owner_area == "offers":
                    owner.supplier = other.name
            else:
                clear_company(owner, field, other.id)
    for (owner_area, owner_id), (owner, before) in touched.items():
        m.record_audit(db, user, "update", ENTITIES[owner_area], owner_id,
                       json.dumps({"before": before, "after": snapshot(owner)}, ensure_ascii=False, default=str))


def register(m):
    def update(db, user, record, area, changes):
        apply_changes(m, db, user, area, record, changes)
    m.apply_record_link_changes = update

    @m.app.get("/api/record-links/{area}/{record_id}")
    def get_links(area: str, record_id: int, response: Response, options: bool = False,
                  q: str = Query(default="", max_length=200), area_filter: str | None = Query(default=None, max_length=40),
                  skip_areas: str = Query(default="", max_length=200),
                  limit: int | None = Query(default=None, ge=1, le=200), offset: int = Query(default=0, ge=0),
                  db=Depends(m.get_scoped_db), user=Depends(m.current_user)):
        record = get_record(m, db, user, area, record_id)
        counter = {}
        result = catalog(m, db, user, area, record, options, q, area_filter, limit, offset, counter,
                         {value for value in skip_areas.split(",") if value})
        if options:
            response.headers["X-Total-Count"] = str(counter["total"])
            response.headers["X-Link-Areas"] = ",".join(counter["areas"])
        return result

    @m.app.put("/api/record-links/{area}/{record_id}")
    def save_links(area: str, record_id: int, body: RecordLinksInput,
                   db=Depends(m.get_scoped_db), user=Depends(m.current_user)):
        record = get_record(m, db, user, area, record_id)
        if not editable(m, db, user, area, record):
            raise HTTPException(403, "Keine Berechtigung zum Bearbeiten dieses Eintrags")
        apply_changes(m, db, user, area, record, body.link_changes)
        db.commit()
        return catalog(m, db, user, area, record)

    @m.app.delete("/api/record-links/{area}/{record_id}/{target_area}/{target_id}", status_code=204)
    def unlink(area: str, record_id: int, target_area: str, target_id: int,
               db=Depends(m.get_scoped_db), user=Depends(m.current_user)):
        record = get_record(m, db, user, area, record_id)
        if target_area not in models(m):
            raise HTTPException(404, "Fachbereich nicht gefunden")
        apply_changes(m, db, user, area, record, [RecordLinkChange(area=target_area, id=target_id, linked=False)])
        db.commit()
