"""Session, profile and dashboard routes, split out of main.py."""

from .. import main as _main
from ..main import *  # noqa: F401,F403
from ..meter_alerts import alerts_only, evaluate_community


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/auth/login")
def login(body: LoginInput, request: Request, db: Session = Depends(get_db)):
    return _main.security_login(body, db, request)


@app.get("/api/auth/me")
def me(user: User = Depends(current_user)):
    return serialize_user(user)


@app.put("/api/auth/password", status_code=204)
def change_password(body: PasswordInput, db: Session = Depends(get_db), user: User = Depends(current_user)):
    from ..account_security import validate_password
    validate_password(_main, db, body.new_password)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Das bisherige Passwort ist nicht korrekt")
    if body.current_password == body.new_password:
        raise HTTPException(status_code=400, detail="Das neue Passwort muss sich vom bisherigen unterscheiden")
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1
    _main.record_audit(db, user, "password_change", "user", user.id, "Eigenes Passwort geändert; Sitzungen beendet")
    db.commit()


@app.get("/api/profile/column-order/{table_key}", response_model=ColumnOrderInput)
def get_column_order(table_key: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    validate_column_table(table_key)
    entry = db.get(ColumnPreference, (user.id, table_key))
    return {"order": entry.order if entry else []}


@app.put("/api/profile/column-order/{table_key}", response_model=ColumnOrderInput)
def save_column_order(table_key: str, body: ColumnOrderInput, db: Session = Depends(get_db), user: User = Depends(current_user)):
    validate_column_table(table_key)
    entry = db.get(ColumnPreference, (user.id, table_key))
    if entry is None:
        entry = ColumnPreference(user_id=user.id, table_key=table_key, order=body.order)
        db.add(entry)
    else:
        entry.order = body.order
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        entry = db.get(ColumnPreference, (user.id, table_key))
        if entry is None:
            raise
        entry.order = body.order
        db.commit()
    return body


@app.get("/api/dashboard/layout", response_model=DashboardLayoutInput)
def get_dashboard_layout(db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    entry = db.get(DashboardPreference, (user.id, db.info["community_id"]))
    return entry.layout if entry else DashboardLayoutInput()


@app.put("/api/dashboard/layout", response_model=DashboardLayoutInput)
def save_dashboard_layout(body: DashboardLayoutInput, db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    entry = db.get(DashboardPreference, (user.id, db.info["community_id"]))
    if entry is not None:
        previous = DashboardLayoutInput.model_validate(entry.layout)
        if "tile_sizes" not in body.model_fields_set:
            body.tile_sizes = previous.tile_sizes
        if ("tile_order" not in body.model_fields_set and body.stat_order == previous.stat_order
                and body.panel_order == previous.panel_order):
            body.tile_order = previous.tile_order
    if entry is None:
        entry = DashboardPreference(user_id=user.id, community_id=db.info["community_id"])
        db.add(entry)
    entry.layout = body.model_dump()
    db.commit()
    return body


@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    today_date = datetime.now(timezone.utc).date()
    today = today_date.isoformat()
    items = list(db.scalars(scoped_query(db, WorkItem))) if has_permission(db, user, "items", "view") else []
    inspections = list(db.scalars(scoped_query(db, Inspection))) if has_permission(db, user, "inspections", "view") else []
    projects = list(db.scalars(scoped_query(db, Project))) if has_permission(db, user, "projects", "view") else []
    week_start = today_date - timedelta(days=today_date.weekday())
    trend = [{"week_start": (week_start - timedelta(weeks=offset)).isoformat(), "count": 0}
             for offset in range(7, -1, -1)]
    for item in items:
        if item.creation_date and trend[0]["week_start"] <= item.creation_date.isoformat() <= today:
            index = (item.creation_date - (week_start - timedelta(weeks=7))).days // 7
            trend[index]["count"] += 1
    meter_results = evaluate_community(db, db.info["community_id"]) if has_permission(db, user, "meters", "view") else []
    stale_temperatures = stale_temperature_count(db) if has_permission(db, user, "meters", "view") else 0
    return {
        **({"item_creation_trend": trend} if has_permission(db, user, "items", "view") else {}),
        "open_items": sum(matches_item_filter(item, "open", today) for item in items),
        "overdue_items": sum(matches_item_filter(item, "overdue", today) for item in items),
        "upcoming_inspections": sum(matches_inspection_filter(item, "upcoming", today) for item in inspections),
        "documents": len(document_catalog(db)) if has_permission(db, user, "documents", "view") else 0,
        "recent_items": [WorkItemOutput.model_validate(item).model_dump() for item in sorted(
            items, key=lambda item: (item.updated_at or item.created_at, item.created_at), reverse=True,
        )[:5]],
        "counts": {
            area: len(document_catalog(db)) if area == "documents" else sum(all(has_permission(db, user, section["area"], "view")
                          for section in record.config["sections"])
                      for record in db.scalars(scoped_query(db, model))) if area == "reports" else scoped_count(db, model)
            for area, model in {"items": WorkItem, "documents": Document, "resolutions": Resolution, "offers": Offer, "inspections": Inspection, "contractors": Contractor, "projects": Project, "warranties": _main.Warranty, "reports": _main.ReportTemplate, "events": _main.EventNote, "agenda": _main.AgendaItem, "meetings": _main.Meeting, "units": _main.CommunityUnit}.items()
            if has_permission(db, user, area, "view")
        },
        "active_projects": sum(project.status != "Abgeschlossen" for project in projects),
        "meter_alerts": alerts_only(meter_results),
        "meter_data_gaps": sum(result["level"] == "no_data" or result["partial"] for result in meter_results),
        "meter_temperature_stale": stale_temperatures,
        "project_deadlines": sorted([
            {"project_id": project.id, "project_title": project.title, "project_description": project.description,
             "project_status": project.status, "project_start_date": project.start_date, "project_end_date": project.end_date,
             "title": entry["title"], "due_date": entry["due_date"], "assignee": entry.get("assignee", ""), "kind": kind}
            for project in projects if project.status != "Abgeschlossen"
            for kind, entries in (("Aufgabe", project.tasks), ("Meilenstein", project.milestones))
            for entry in entries if entry.get("due_date") and not entry.get("done")
        ], key=lambda entry: (entry["due_date"], entry["project_title"], entry["title"]))[:8],
        "important_contractors": [
            {"id": contractor.id, "name": contractor.name, "contact_person": contractor.contact_person,
             "phone": contractor.phone, "mobile": contractor.mobile, "trade": contractor.trade,
             "trades": contractor.trades, "services": contractor.services, "street": contractor.street,
             "postal_code": contractor.postal_code, "city": contractor.city, "email": contractor.email,
             "contact_email": contractor.contact_email, "website": contractor.website, "notes": contractor.notes,
             "contacts": [{"id": contact.id, "name": contact.name, "phone": contact.phone, "email": contact.email}
                          for contact in contractor.contacts]}
            for contractor in db.scalars(scoped_query(db, Contractor).where(Contractor.important.is_(True), Contractor.inactive.is_(False)).order_by(Contractor.name))
        ] if has_permission(db, user, "contractors", "view") else [],
    }


@app.get("/api/waste-calendar")
def waste_calendar(db: Session = Depends(get_scoped_db), _: User = Depends(current_user)):
    # Resolved at call time because tests replace these names on app.main.
    date, calendar_events = _main.date, _main.calendar_events
    community = db.get(CommunityRecord, db.info["community_id"])
    url = community.data.get("waste_calendar_url", "")
    if not url:
        return {"configured": False, "events": []}
    try:
        options = WasteCalendarSettings(**community.data.get("waste_calendar", {}))
        today = date.today()
        next_year = date(today.year + 1, 1, 1)
        include_next_year = (next_year - today).days <= options.next_year_start_days
        end = date(today.year + 2, 1, 1) if include_next_year else today + timedelta(days=60)
        current_url = url.replace("{year}", str(today.year))
        all_events = calendar_events(current_url, today, end)
        next_year_unavailable = False
        next_template = url if "{year}" in url else options.next_year_url
        if next_template and (include_next_year or ("{year}" in url and end > next_year)):
            next_url = next_template.replace("{year}", str(next_year.year))
            if next_url != current_url:
                try:
                    all_events = [*all_events, *calendar_events(next_url, next_year, end)]
                except CalendarFeedError:
                    next_year_unavailable = True
        unique_events = {}
        for event in all_events:
            unique_events.setdefault((event["date"], event["title"], event["location"]), event)
        all_events = sorted(unique_events.values(), key=lambda event: (event["date"], event["title"]))
        if not options.show_types_without_pickup:
            cutoff = today + timedelta(days=options.type_visibility_days)
            active_types = {
                event["title"].strip().casefold()
                for event in all_events
                if date.fromisoformat(event["date"]) <= cutoff
            }
            all_events = [event for event in all_events if event["title"].strip().casefold() in active_types]
        counts = {}
        events = []
        for event in all_events:
            key = event["title"].strip().casefold()
            if counts.get(key, 0) < options.occurrences:
                events.append(event)
                counts[key] = counts.get(key, 0) + 1
        result = {"configured": True, "events": events}
        if next_year_unavailable:
            result["next_year_unavailable"] = True
        return result
    except CalendarFeedError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
