"""Work item, resolution, offer, inspection and contractor routes, split out of main.py."""

from .. import main as _main, messaging
from ..main import *  # noqa: F401,F403


@app.get("/api/items", response_model=list[WorkItemOutput])
def list_items(filter: Literal["all", "open", "overdue", "custom"] = "all",
               group: str | None = Query(default=None, max_length=100),
               db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("items", "view"))):
    statuses = None
    if filter == "custom":
        selected = next((entry for entry in read_setting(db, "item_filters", []) if entry["name"] == group), None)
        if selected is None:
            raise HTTPException(400, "Vorgangsfilter nicht gefunden")
        statuses = {value.casefold() for value in selected["statuses"]}
    today = datetime.now(timezone.utc).date().isoformat()
    return [item for item in db.scalars(scoped_query(db, WorkItem).order_by(
        WorkItem.updated_at.desc(), WorkItem.created_at.desc(),
    )) if (item.status.strip().casefold() in statuses if statuses is not None
           else matches_item_filter(item, filter, today))]


@app.post("/api/items", response_model=WorkItemOutput, status_code=201)
def create_item(body: WorkItemInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("items", "create"))):
    if body.link_changes:
        raise HTTPException(422, "Weitere Verknüpfungen können nach dem Anlegen bearbeitet werden")
    validate_work_item(db, user, body)
    item_data = body.model_dump(exclude={"document_ids", "link_changes"})
    if "status" not in body.model_fields_set:
        item_data["status"] = (read_setting(db, "item_statuses", DEFAULT_ITEM_STATUSES) or DEFAULT_ITEM_STATUSES)[0]
    item = WorkItem(**item_data, community_id=db.info["community_id"])
    set_document_links(db, user, item, body.document_ids)
    db.add(item)
    try:
        db.flush()
        _main.record_audit(db, user, "create", "work_item", item.id, item.title)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "Die Vorgangsnummer wird bereits verwendet.") from error
    db.refresh(item)
    return item


@app.patch("/api/items/{item_id}", response_model=WorkItemOutput)
def update_item(item_id: int, body: WorkItemInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("items", "edit"))):
    item = db.scalar(scoped_query(db, WorkItem).where(WorkItem.id == item_id).with_for_update())
    if not item:
        raise HTTPException(status_code=404, detail="Vorgang nicht gefunden")
    if (db.scalar(scoped_query(db, _main.MailImport).where(_main.MailImport.work_item_id == item_id).limit(1)) is not None
            and messaging.protected_mail_sections(item.description or "") != messaging.protected_mail_sections(body.description)):
        raise HTTPException(409, "Importierte E-Mails bitte in der E-Mail-Ansicht bearbeiten oder zuordnen.")
    validate_work_item(db, user, body, item)
    try:
        return apply_record_update(db, user, WorkItem, item_id, body, "work_item")
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "Die Vorgangsnummer wird bereits verwendet.") from error


@app.get("/api/resolutions", response_model=list[ResolutionOutput])
def list_resolutions(db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("resolutions", "view"))):
    return list(db.scalars(scoped_query(db, Resolution).order_by(Resolution.created_at.desc())))


@app.post("/api/resolutions", response_model=ResolutionOutput, status_code=201)
def create_resolution(body: ResolutionInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("resolutions", "create"))):
    validate_resolution_links(db, user, body)
    record = Resolution(**record_values(body, {"document_ids"}), community_id=db.info["community_id"])
    set_work_item_links(db, user, record, body, "resolutions")
    set_document_links(db, user, record, body.document_ids)
    db.add(record)
    db.flush()
    _main.record_audit(db, user, "create", "resolution", record.id, record.title)
    db.commit()
    db.refresh(record)
    return record


@app.get("/api/offers", response_model=list[OfferOutput])
def list_offers(db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("offers", "view"))):
    return list(db.scalars(scoped_query(db, Offer).order_by(Offer.created_at.desc())))


@app.post("/api/offers", response_model=OfferOutput, status_code=201)
def create_offer(body: OfferInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("offers", "create"))):
    prepare_offer(db, user, body)
    record = Offer(**record_values(body, {"document_ids"}), community_id=db.info["community_id"])
    if "create_work_item" not in body.model_fields_set and body.work_item_ids is None:
        body.create_work_item = has_permission(db, user, "items", "view") and has_permission(db, user, "items", "create")
    set_work_item_links(db, user, record, body, "offers")
    set_document_links(db, user, record, body.document_ids)
    db.add(record)
    db.flush()
    _main.record_audit(db, user, "create", "offer", record.id, record.subject)
    db.commit()
    db.refresh(record)
    return record


@app.get("/api/inspections", response_model=list[InspectionOutput])
def list_inspections(filter: Literal["all", "upcoming"] = "all", db: Session = Depends(get_scoped_db), _: User = Depends(require_permission("inspections", "view"))):
    today = datetime.now(timezone.utc).date().isoformat()
    return [item for item in db.scalars(scoped_query(db, Inspection).order_by(Inspection.created_at.desc())) if matches_inspection_filter(item, filter, today)]


@app.post("/api/inspections", response_model=InspectionOutput, status_code=201)
def create_inspection(body: InspectionInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("inspections", "create"))):
    validate_company_assignment(db, user, body.contractor_id, body.contractor_contact_id)
    record = Inspection(**record_values(body, {"document_ids"}), community_id=db.info["community_id"])
    set_work_item_links(db, user, record, body, "inspections")
    set_document_links(db, user, record, body.document_ids)
    db.add(record)
    db.flush()
    _main.record_audit(db, user, "create", "inspection", record.id, record.inspection_type)
    db.commit()
    db.refresh(record)
    return record


@app.patch("/api/resolutions/{record_id}", response_model=ResolutionOutput)
def update_resolution(record_id: int, body: ResolutionInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("resolutions", "edit"))):
    existing = scoped_record(db, Resolution, record_id)
    if not existing:
        raise HTTPException(404, "Beschluss nicht gefunden")
    validate_resolution_links(db, user, body, existing)
    return apply_record_update(db, user, Resolution, record_id, body, "resolution")


@app.patch("/api/offers/{record_id}", response_model=OfferOutput)
def update_offer(record_id: int, body: OfferInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("offers", "edit"))):
    existing = scoped_record(db, Offer, record_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Angebot nicht gefunden")
    prepare_offer(db, user, body, existing.contractor_id, existing.contractor_contact_id)
    return apply_record_update(db, user, Offer, record_id, body, "offer")


@app.get("/api/contractors", response_model=list[ContractorOutput])
def list_contractors(db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "view"))):
    return [contractor_data(db, user, contractor) for contractor in db.scalars(scoped_query(db, Contractor).order_by(Contractor.name))]


@app.get("/api/contractors/{contractor_id}", response_model=ContractorOutput)
def get_contractor(contractor_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "view"))):
    contractor = scoped_record(db, Contractor, contractor_id)
    if not contractor:
        raise HTTPException(status_code=404, detail="Firma nicht gefunden")
    return contractor_data(db, user, contractor)


@app.post("/api/contractors", response_model=ContractorOutput, status_code=201)
def create_contractor(body: ContractorInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "create"))):
    community_ids = contractor_assignments(db, user, body)
    for trade in body.trades:
        validate_trade(db, trade)
    contractor = Contractor(**record_values(body, {"community_ids", "contacts"}))
    set_work_item_links(db, user, contractor, body, "contractors")
    contractor.memberships = [ContractorCommunity(community_id=value) for value in community_ids]
    set_contractor_contacts(db, contractor, body)
    db.add(contractor)
    db.flush()
    _main.upsert_contractor_contacts(db, user, contractor)
    _main.record_audit(db, user, "create", "contractor", contractor.id, contractor.name)
    db.commit()
    carddav_errors = _main.transfer_contractor_contacts(db, user, contractor)
    db.refresh(contractor)
    result = contractor_data(db, user, contractor)
    result["carddav_sync_errors"] = carddav_errors
    return result


@app.patch("/api/contractors/{contractor_id}", response_model=ContractorOutput)
def update_contractor(contractor_id: int, body: ContractorInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "edit"))):
    existing = scoped_record(db, Contractor, contractor_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Firma nicht gefunden")
    community_ids = contractor_assignments(db, user, body, existing)
    for trade in body.trades:
        if trade not in existing.trades:
            validate_trade(db, trade)
    # Keep the supplier label of linked offers consistent with the address book.
    for offer in db.scalars(select(Offer).where(Offer.contractor_id == contractor_id)):
        offer.supplier = body.name
    for warranty in db.scalars(select(_main.Warranty).where(_main.Warranty.contractor_id == contractor_id)):
        warranty.supplier = body.name
    old_ids = set(existing.community_ids)
    existing.memberships = [membership for membership in existing.memberships if membership.community_id in community_ids]
    existing.memberships.extend(ContractorCommunity(community_id=value) for value in community_ids if value not in old_ids)
    if old_ids != set(community_ids):
        for community_id in old_ids | set(community_ids):
            db.add(AuditLog(actor=user.email, action="assign", entity="contractor", entity_id=contractor_id,
                            community_id=community_id, details=json.dumps({"name": body.name, "assigned": community_id in community_ids}, ensure_ascii=False)))
    record = apply_record_update(db, user, Contractor, contractor_id, body, "contractor")
    carddav_errors = []
    if contractor_card_data_changed(body):
        carddav_errors = _main.transfer_contractor_contacts(db, user, record)
    result = contractor_data(db, user, record)
    result["carddav_sync_errors"] = carddav_errors
    return result


class ContractorInactiveBulkInput(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    inactive: bool


@app.post("/api/contractors/bulk-inactive")
def set_contractors_inactive(body: ContractorInactiveBulkInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "edit"))):
    accessible_ids = {community.id for community in _main.accessible_communities(db, user)}
    records = []
    for contractor_id in dict.fromkeys(body.ids):
        contractor = scoped_record(db, Contractor, contractor_id)
        if contractor is None:
            raise HTTPException(status_code=404, detail="Firma nicht gefunden")
        if not set(contractor.community_ids).issubset(accessible_ids):
            raise HTTPException(status_code=403, detail=f"„{contractor.name}“ ist mit weiteren WEGs geteilt. Änderungen erfordern Zugriff auf alle zugeordneten WEGs oder einen Administrator.")
        records.append(contractor)
    changed = [contractor for contractor in records if contractor.inactive != body.inactive]
    for contractor in changed:
        contractor.inactive = body.inactive
        _main.upsert_contractor_contacts(db, user, contractor)
        _main.record_audit(db, user, "update", "contractor", contractor.id, contractor.name)
    db.commit()
    errors = []
    for contractor in changed:
        errors.extend(_main.transfer_contractor_contacts(db, user, contractor))
    return {"updated": len(changed), "carddav_sync_errors": list(dict.fromkeys(errors))}


@app.patch("/api/inspections/{record_id}", response_model=InspectionOutput)
def update_inspection(record_id: int, body: InspectionInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("inspections", "edit"))):
    existing = scoped_record(db, Inspection, record_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Prüfung nicht gefunden")
    validate_company_assignment(db, user, body.contractor_id, body.contractor_contact_id,
                                existing.contractor_id, existing.contractor_contact_id)
    return apply_record_update(db, user, Inspection, record_id, body, "inspection")


@app.delete("/api/items/{record_id}", status_code=204)
def delete_item(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("items", "delete"))):
    record = scoped_record(db, WorkItem, record_id)
    if record and any(record.id in (entry.work_item_ids or [])
                      for model in work_item_link_models().values() for entry in db.scalars(select(model))):
        raise HTTPException(409, "Vorgang ist mit Aktivitäten verknüpft. Bitte zuerst die Zuordnungen entfernen.")
    if record and record.number and resolution_links_number(db, record.number):
        raise HTTPException(409, "Vorgang ist mit Beschlüssen verknüpft. Bitte zuerst die Zuordnung entfernen.")
    if record and record.number and db.scalar(select(_main.EventNote.id).where(_main.EventNote.work_item_number == record.number).limit(1)):
        raise HTTPException(409, "Vorgang ist mit Ereignisnotizen verknüpft. Bitte zuerst die Zuordnung entfernen.")
    delete_record(db, user, WorkItem, record_id, "work_item")


@app.delete("/api/resolutions/{record_id}", status_code=204)
def delete_resolution(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("resolutions", "delete"))):
    delete_record(db, user, Resolution, record_id, "resolution")


@app.delete("/api/offers/{record_id}", status_code=204)
def delete_offer(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("offers", "delete"))):
    delete_record(db, user, Offer, record_id, "offer")


@app.delete("/api/inspections/{record_id}", status_code=204)
def delete_inspection(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("inspections", "delete"))):
    delete_record(db, user, Inspection, record_id, "inspection")


@app.delete("/api/contractors/{record_id}", status_code=204)
def delete_contractor(record_id: int, db: Session = Depends(get_scoped_db), user: User = Depends(require_permission("contractors", "delete"))):
    contractor = scoped_record(db, Contractor, record_id)
    if contractor:
        if any(
            project.implementing_contractor_id == contractor.id or any(
                task.get("contractor_id") == contractor.id for task in project.tasks + project.milestones
            )
            for project in db.scalars(select(Project))
        ):
            raise HTTPException(status_code=409, detail="Die Firma ist einem Projekt zugeordnet und kann nicht gelöscht werden")
    delete_record(db, user, Contractor, record_id, "contractor")


@app.get("/api/items/{record_id}/activities")
def item_activities(record_id: int, db: Session = Depends(get_scoped_db),
                    user: User = Depends(require_permission("items", "view"))):
    from ..work_item_links import references
    record = scoped_record(db, WorkItem, record_id)
    if record is None:
        raise HTTPException(404, "Vorgang nicht gefunden")
    return references(_main, db, user, record)
