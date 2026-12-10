"""Settings and community routes, split out of main.py."""

from .. import main as _main
from ..main import *  # noqa: F401,F403
from ..main import _delete_community_records


@app.get("/api/settings")
def get_settings(db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    onedrive = read_setting(db, "onedrive", {"enabled": False})
    preference = db.get(NavigationPreference, (user.id, db.info["community_id"]))
    stored = preference.order if preference else []
    navigation_order = list(dict.fromkeys([key for key in stored if key in NAVIGATION_IDS] + NAVIGATION_IDS))
    return {
        "navigation_order": navigation_order,
        "categories": read_setting(db, "categories", DEFAULT_CATEGORIES),
        "item_categories": read_setting(db, "item_categories", DEFAULT_ITEM_CATEGORIES),
        "item_statuses": read_setting(db, "item_statuses", DEFAULT_ITEM_STATUSES),
        "item_filters": read_setting(db, "item_filters", []),
        "meeting_statuses": read_setting(db, "meeting_statuses", DEFAULT_MEETING_STATUSES),
        "item_status_colors": read_setting(db, "item_status_colors", {}),
        "meeting_status_colors": read_setting(db, "meeting_status_colors", {}),
        "permissions": read_setting(db, "permissions", default_permissions()),
        "trades": read_setting(db, "trades", DEFAULT_TRADES),
        "onedrive_enabled": bool(onedrive.get("enabled")),
        "onedrive_auth_mode": onedrive.get("auth_mode", "application"),
        "document_upload_limit_mib": document_upload_mib(db),
        "community_selector_display": read_setting(db, "community_selector_display", "long"),
        "community": community_data(db.get(CommunityRecord, db.info["community_id"])),
    }


@app.get("/api/settings/document-upload")
def get_document_upload_settings(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return {"max_document_mib": document_upload_mib(db)}


@app.put("/api/settings/document-upload")
def update_document_upload_settings(body: DocumentUploadSettings, db: Session = Depends(get_db),
                                    user: User = Depends(require_roles("admin"))):
    save_setting(db, user, "document_upload", body.model_dump())
    return body.model_dump()


@app.get("/api/branding")
def get_branding():
    if not BRANDING_LOGO.is_file():
        return {"logo_url": None}
    return {"logo_url": f"/api/branding/logo?v={BRANDING_LOGO.stat().st_mtime_ns}"}


@app.get("/api/branding/logo")
def get_branding_logo():
    from fastapi.responses import FileResponse

    if not BRANDING_LOGO.is_file():
        raise HTTPException(status_code=404, detail="Kein benutzerdefiniertes Logo hinterlegt")
    return FileResponse(BRANDING_LOGO, media_type="image/png", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    })


@app.put("/api/settings/branding/logo")
def upload_branding_logo(file: UploadFile = File(...), db: Session = Depends(get_db),
                         user: User = Depends(require_roles("admin"))):
    content = file.file.read(MAX_BRANDING_LOGO_BYTES + 1)
    if len(content) > MAX_BRANDING_LOGO_BYTES:
        raise HTTPException(status_code=413, detail="Das Logo darf maximal 2 MiB groß sein")
    if (len(content) < 24 or content[:8] != b"\x89PNG\r\n\x1a\n" or content[12:16] != b"IHDR"):
        raise HTTPException(status_code=400, detail="Bitte eine gültige PNG-Datei auswählen")
    width = int.from_bytes(content[16:20], "big")
    height = int.from_bytes(content[20:24], "big")
    if not width or not height or width > 4096 or height > 4096 or width * height > 16_000_000:
        raise HTTPException(status_code=400, detail="Die Logo-Abmessungen dürfen maximal 4096 × 4096 Pixel betragen")
    BRANDING_LOGO.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=BRANDING_LOGO.parent, prefix=".branding-", delete=False) as handle:
            temporary_path = Path(handle.name)
            handle.write(content)
        os.replace(temporary_path, BRANDING_LOGO)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    _main.record_audit(db, user, "update", "branding", 0, "Benutzerdefiniertes Logo hochgeladen")
    db.commit()
    return get_branding()


@app.delete("/api/settings/branding/logo", status_code=204)
def delete_branding_logo(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    if BRANDING_LOGO.exists():
        BRANDING_LOGO.unlink()
        _main.record_audit(db, user, "update", "branding", 0, "Benutzerdefiniertes Logo entfernt")
        db.commit()


@app.put("/api/settings/navigation-order", response_model=NavigationOrderInput)
def update_navigation_order(body: NavigationOrderInput, db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    preference = db.get(NavigationPreference, (user.id, db.info["community_id"]))
    if preference is None:
        preference = NavigationPreference(user_id=user.id, community_id=db.info["community_id"])
        db.add(preference)
    preference.order = body.navigation_order
    db.commit()
    return body


@app.put("/api/settings/community")
def update_community(body: CommunityInput, db: Session = Depends(get_scoped_db), user: User = Depends(require_roles("admin"))):
    community = db.get(CommunityRecord, db.info["community_id"])
    validate_community_buildings(db, community.id, body.buildings)
    validate_existing_meter_types(db, community.id, body.meter_types)
    validate_existing_meter_buildings(db, community.id, body.buildings)
    validate_existing_meter_installation_locations(db, body.installation_locations)
    before = community_data(community)
    community.name = body.name
    details = {**community.data, **body.model_dump()}
    details["active"] = (community.data or {}).get("active", True) is not False
    details["reminders"] = community.data.get("reminders", ReminderInput().model_dump())
    community.data = details
    _main.record_audit(db, user, "update", "community", community.id, json.dumps({"before": before, "after": body.model_dump()}, ensure_ascii=False))
    db.commit()
    return {"community": community_data(community)}


@app.get("/api/settings/data-export")
def export_weg(for_deletion: bool = Query(default=False), db: Session = Depends(get_scoped_db),
               user: User = Depends(require_roles("admin"))):
    from ..data_transfer import export_community

    community_id = db.info["community_id"]
    community = db.scalar(select(CommunityRecord).where(
        CommunityRecord.id == community_id,
    ).with_for_update()) if for_deletion else db.get(CommunityRecord, community_id)
    if for_deletion and (community.data or {}).get("active", True) is not False:
        raise HTTPException(status_code=409, detail="Vor dem Löschen muss die WEG deaktiviert werden.")
    token = ""
    if for_deletion:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        for receipt in db.scalars(select(CommunityDeleteExportReceipt).where(
            CommunityDeleteExportReceipt.community_id == community_id,
            CommunityDeleteExportReceipt.user_id == user.id,
        )):
            db.delete(receipt)
        db.add(CommunityDeleteExportReceipt(
            community_id=community_id,
            user_id=user.id,
            token_hash=hashlib.sha256(token.encode("ascii")).hexdigest(),
            exported_at=now,
            expires_at=now + timedelta(hours=1),
        ))
    try:
        response = export_community(db, user)
    except Exception:
        db.rollback()
        raise
    if for_deletion:
        response.headers["X-Community-Delete-Export"] = token
    return response


@app.put("/api/communities/{community_id}/status", response_model=CommunityOutput)
def set_community_status(community_id: int, body: CommunityStatusInput,
                         db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    community = db.scalar(select(CommunityRecord).where(
        CommunityRecord.id == community_id,
    ).with_for_update())
    if community is None:
        raise HTTPException(status_code=404, detail="WEG nicht gefunden")
    stored = dict(community.data or {})
    current_active = stored.get("active", True) is not False
    if current_active != body.active:
        before = community_data(community)
        stored["active"] = body.active
        community.data = stored
        db.info["community_id"] = community.id
        for receipt in db.scalars(select(CommunityDeleteExportReceipt).where(
            CommunityDeleteExportReceipt.community_id == community_id,
        )):
            db.delete(receipt)
        _main.record_audit(db, user, "update", "community", community.id,
                     json.dumps({"before": before, "active": body.active}, ensure_ascii=False))
        db.commit()
    return community_data(community, include_active=True)


@app.delete("/api/communities/{community_id}")
def delete_community(community_id: int, body: CommunityDeleteInput,
                     db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    communities = list(db.scalars(select(CommunityRecord).order_by(
        CommunityRecord.id,
    ).with_for_update()))
    community = next((entry for entry in communities if entry.id == community_id), None)
    if community is None:
        raise HTTPException(status_code=404, detail="WEG nicht gefunden")
    if body.confirmation_name != community.name:
        raise HTTPException(status_code=400, detail="Der eingegebene WEG-Name stimmt nicht exakt überein.")
    if (community.data or {}).get("active", True) is not False:
        raise HTTPException(status_code=409, detail="Zum Löschen muss die WEG zuerst deaktiviert werden.")
    if len(communities) <= 1:
        raise HTTPException(status_code=409, detail="Die letzte vorhandene WEG kann nicht gelöscht werden.")

    token_hash = hashlib.sha256(body.export_token.encode("ascii")).hexdigest()
    now = datetime.now(timezone.utc)
    receipt = db.scalar(select(CommunityDeleteExportReceipt).where(
        CommunityDeleteExportReceipt.community_id == community_id,
        CommunityDeleteExportReceipt.user_id == user.id,
        CommunityDeleteExportReceipt.token_hash == token_hash,
        CommunityDeleteExportReceipt.expires_at > now,
    ))
    if receipt is None:
        raise HTTPException(status_code=409, detail="Ein gültiger, noch nicht verwendeter Export dieses Benutzers ist erforderlich.")
    newer_change = db.scalar(select(AuditLog.id).where(
        AuditLog.community_id == community_id,
        AuditLog.action != "export",
        AuditLog.created_at > receipt.exported_at,
    ).limit(1))
    if newer_change is not None:
        raise HTTPException(status_code=409, detail="Die WEG wurde nach dem Export geändert. Bitte vor dem Löschen erneut exportieren.")

    try:
        filenames = _delete_community_records(db, community_id, user)
    except Exception:
        db.rollback()
        raise

    cleanup_warnings = []
    upload_root = UPLOAD_DIR.resolve()
    for filename in filenames:
        if not filename or Path(filename).name != filename or "/" in filename or "\\" in filename:
            cleanup_warnings.append(filename or "(unbekannter Dateiname)")
            continue
        path = UPLOAD_DIR / filename
        if path.is_symlink() or path.resolve().parent != upload_root:
            cleanup_warnings.append(filename)
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            cleanup_warnings.append(filename)
    return {"deleted": True, "cleanup_warnings": cleanup_warnings}


@app.post("/api/settings/data-import", response_model=CommunityOutput, status_code=201)
def import_weg(file: UploadFile = File(...), name: str = Form(...), legacy_meter_timezone: str = Form("", max_length=128),
               db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    from ..data_transfer import import_community

    return import_community(file, name, db, user, legacy_meter_timezone)


@app.get("/api/communities", response_model=list[CommunityOutput])
def list_communities(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return [community_data(community, include_active=True) for community in accessible_communities(db, user)]


@app.put("/api/settings/community-order")
def update_community_order(body: CommunityOrderInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    all_ids = set(db.scalars(select(CommunityRecord.id)))
    if set(body.community_ids) != all_ids:
        raise HTTPException(status_code=400, detail="Die Reihenfolge muss alle vorhandenen WEGs genau einmal enthalten")
    save_setting(db, user, "community_order", body.community_ids)
    return {"community_ids": body.community_ids}


@app.put("/api/settings/community-selector-display")
def update_community_selector_display(body: CommunitySelectorDisplayInput, db: Session = Depends(get_db),
                                      user: User = Depends(require_roles("admin"))):
    save_setting(db, user, "community_selector_display", body.community_selector_display)
    return body.model_dump()


@app.post("/api/communities", response_model=CommunityOutput, status_code=201)
def create_community(body: CommunityInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    if body.reminders != ReminderInput():
        raise HTTPException(400, "Erinnerungen erst nach Anlage der WEG separat konfigurieren.")
    if body.buildings:
        raise HTTPException(422, "Neue WEGs können erst nach Anlage der Einheiten Gebäude zugeordnet bekommen.")
    community = CommunityRecord(name=body.name, data=body.model_dump())
    db.add(community)
    db.flush()
    db.info["community_id"] = community.id
    _main.record_audit(db, user, "create", "community", community.id, body.name)
    db.commit()
    return community_data(community)


@app.put("/api/settings/trades")
def update_trades(body: TradesInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "board"))):
    save_setting(db, user, "trades", body.trades)
    return {"trades": body.trades}


@app.put("/api/settings/categories")
def update_categories(body: CategoriesInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "board"))):
    save_setting(db, user, "categories", body.categories)
    return {"categories": body.categories}


@app.put("/api/settings/item-categories")
def update_item_categories(body: ItemCategoriesInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "board"))):
    save_setting(db, user, "item_categories", body.item_categories)
    return {"item_categories": body.item_categories}


@app.put("/api/settings/item-statuses")
def update_item_statuses(body: ItemStatusesInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "board"))):
    colors = (body.model_dump()["item_status_colors"] if body.item_status_colors is not None
              else read_setting(db, "item_status_colors", {}))
    save_setting(db, user, "item_statuses", body.item_statuses, commit=False)
    if body.item_status_colors is not None:
        save_setting(db, user, "item_status_colors", colors, commit=False)
    filters = body.model_dump()["item_filters"] if body.item_filters is not None else read_setting(db, "item_filters", [])
    if body.item_filters is not None:
        save_setting(db, user, "item_filters", filters, commit=False)
    db.commit()
    return {"item_statuses": body.item_statuses, "item_status_colors": colors, "item_filters": filters}


@app.put("/api/settings/meeting-statuses")
def update_meeting_statuses(body: MeetingStatusesInput, db: Session = Depends(get_db),
                            user: User = Depends(require_roles("admin", "board"))):
    colors = (body.model_dump()["meeting_status_colors"] if body.meeting_status_colors is not None
              else read_setting(db, "meeting_status_colors", {}))
    save_setting(db, user, "meeting_statuses", body.meeting_statuses, commit=False)
    if body.meeting_status_colors is not None:
        save_setting(db, user, "meeting_status_colors", colors, commit=False)
    db.commit()
    return {"meeting_statuses": body.meeting_statuses, "meeting_status_colors": colors}


@app.put("/api/settings/permissions")
def update_permissions(body: PermissionsInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    permissions = body.model_dump()["permissions"]
    save_setting(db, user, "permissions", permissions)
    return {"permissions": permissions}


@app.get("/api/assignees")
def list_assignees(db: Session = Depends(get_scoped_db), user: User = Depends(current_user)):
    if not any(has_permission(db, user, area, action) for area in ("items", "projects", "warranties", "meetings") for action in ("create", "edit")):
        raise HTTPException(status_code=403, detail="Keine Berechtigung für die Benutzerauswahl")
    query = select(User).where(User.active.is_(True), (User.role == "admin") | User.id.in_(
        select(CommunityMember.user_id).where(CommunityMember.community_id == db.info["community_id"])
    )).order_by(User.name, User.email)
    choices = [{"id": entry.id, "name": entry.name, "email": entry.email} for entry in db.scalars(query)]
    community = db.get(CommunityRecord, db.info["community_id"])
    choices.append({"id": 0, "name": "Verwaltung", "email": community.data.get("management_email", "")})
    return choices


@app.put("/api/settings/waste-calendar")
def update_waste_calendar(body: WasteCalendarUpdate, db: Session = Depends(get_scoped_db), user: User = Depends(require_roles("admin", "board"))):
    community = db.get(CommunityRecord, db.info["community_id"])
    old_url = community.data.get("waste_calendar_url", "")
    if body.waste_calendar_url is not None and body.waste_calendar_url != old_url and user.role != "admin":
        raise HTTPException(status_code=403, detail="Nur Administratoren dürfen die Kalenderadresse ändern.")
    before = community.data.get("waste_calendar", WasteCalendarSettings().model_dump())
    options = body.model_dump(exclude={"waste_calendar_url"})
    new_url = body.waste_calendar_url if body.waste_calendar_url is not None else old_url
    if new_url != old_url:
        options["next_year_url"] = ""
    community.data = {**community.data, "waste_calendar": options, "waste_calendar_url": new_url}
    _main.record_audit(db, user, "update", "community", community.id,
                 json.dumps({"waste_calendar": {"before": before, "after": options},
                             "waste_calendar_url": {"before": old_url, "after": new_url}}, ensure_ascii=False))
    db.commit()
    return {"community": community_data(community)}
