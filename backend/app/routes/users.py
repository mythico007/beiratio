"""User and audit routes, split out of main.py."""

from .. import main as _main
from ..main import *  # noqa: F401,F403


@app.get("/api/users", response_model=list[UserOutput])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    return [serialize_user(user) for user in db.scalars(select(User).order_by(User.name))]


@app.post("/api/users", response_model=UserOutput, status_code=201)
def create_user(body: UserInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    from ..account_security import validate_password
    validate_password(_main, db, body.password)
    if body.role not in ROLES:
        raise HTTPException(status_code=400, detail="Unbekannte Rolle")
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Diese E-Mail-Adresse ist bereits vergeben")
    created = User(name=body.name, email=email, role=body.role, password_hash=hash_password(body.password))
    community_ids = body.community_ids
    if "community_ids" not in body.model_fields_set:
        community_ids = [db.scalar(select(CommunityRecord.id).order_by(CommunityRecord.id))]
    validate_community_ids(db, community_ids)
    created.memberships = [CommunityMember(community_id=value) for value in community_ids]
    db.add(created)
    db.flush()
    _main.record_audit(db, user, "create", "user", created.id, email)
    db.commit()
    db.refresh(created)
    return serialize_user(created)


@app.patch("/api/users/{user_id}", response_model=UserOutput)
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden")
    changes = body.model_dump(exclude_unset=True)
    if any(key in changes and changes[key] is None for key in ("name", "email", "role", "active")):
        raise HTTPException(status_code=400, detail="Name, E-Mail, Rolle und Status dürfen nicht leer sein")
    community_ids = changes.pop("community_ids", None)
    password = changes.pop("password", None)
    if "email" in changes and changes["email"] is not None:
        changes["email"] = str(changes["email"]).lower()
        if db.scalar(select(User.id).where(User.email == changes["email"], User.id != target.id)):
            raise HTTPException(status_code=409, detail="Diese E-Mail-Adresse ist bereits vergeben")
    assignment_before = None
    if community_ids is not None:
        validate_community_ids(db, community_ids)
        old_ids = {membership.community_id for membership in target.memberships}
        assignment_before = sorted(old_ids)
        target.memberships = [membership for membership in target.memberships if membership.community_id in community_ids]
        target.memberships.extend(CommunityMember(community_id=value) for value in community_ids if value not in old_ids)
    if "role" in changes and changes["role"] not in ROLES:
        raise HTTPException(status_code=400, detail="Unbekannte Rolle")
    if target.id == actor.id and changes.get("active") is False:
        raise HTTPException(status_code=400, detail="Das eigene Administratorkonto kann nicht deaktiviert werden")
    if password is not None:
        from ..account_security import validate_password
        validate_password(_main, db, password)
    before = {key: getattr(target, key) for key in changes}
    for key, value in changes.items():
        setattr(target, key, value)
    if password is not None:
        target.password_hash = hash_password(password)
        target.token_version += 1
    if changes.get("active") is not None and changes["active"] != before.get("active"):
        target.token_version += 1
    after = dict(changes)
    if password is not None:
        after["password_changed"] = True
    if assignment_before is not None:
        before["community_ids"] = assignment_before
        after["community_ids"] = community_ids
    _main.record_audit(db, actor, "update", "user", target.id, json.dumps({"email": target.email, "before": before, "after": after}, ensure_ascii=False))
    db.commit()
    db.refresh(target)
    return serialize_user(target)


@app.delete("/api/users/{user_id}", status_code=204)
def delete_user(user_id: int, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden")
    if target.id == actor.id:
        raise HTTPException(status_code=400, detail="Das eigene Administratorkonto kann nicht gelöscht werden")
    if target.active and target.role == "admin":
        active_admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True)))
        if active_admins <= 1:
            raise HTTPException(status_code=409, detail="Der letzte aktive Administrator kann nicht gelöscht werden")

    from ..messaging import ReminderInput
    for community in db.scalars(select(CommunityRecord)):
        reminders = ReminderInput(**community.data.get("reminders", {}))
        if target.id in reminders.user_ids:
            reminders.user_ids = [value for value in reminders.user_ids if value != target.id]
            community.data = {**community.data, "reminders": reminders.model_dump()}
    for group in db.scalars(select(_main.UserGroup)):
        group.user_ids = [value for value in group.user_ids if value != target.id]
    otp_setting = db.get(AppSetting, "mfa_policy")
    if otp_setting:
        otp_rules = json.loads(otp_setting.value)
        if target.id in otp_rules.get("user_ids", []):
            before = dict(otp_rules)
            otp_rules["user_ids"] = [value for value in otp_rules["user_ids"] if value != target.id]
            otp_setting.value = json.dumps(otp_rules, ensure_ascii=False)
            _main.record_audit(db, actor, "update", "settings", 0, json.dumps({
                "key": "mfa_policy", "before": before, "after": otp_rules,
            }, ensure_ascii=False))
    db.query(DashboardPreference).filter(DashboardPreference.user_id == target.id).delete(synchronize_session=False)
    db.query(NavigationPreference).filter(NavigationPreference.user_id == target.id).delete(synchronize_session=False)
    db.query(ColumnPreference).filter(ColumnPreference.user_id == target.id).delete(synchronize_session=False)
    db.query(_main.CalendarConfiguration).filter(_main.CalendarConfiguration.scope == str(target.id)).delete(synchronize_session=False)
    if hasattr(_main, "AccountSecurity"):
        db.query(_main.AccountSecurity).filter(_main.AccountSecurity.user_id == target.id).delete(synchronize_session=False)
        db.query(_main.AuthChallenge).filter(_main.AuthChallenge.user_id == target.id).delete(synchronize_session=False)
    if hasattr(_main, "ReminderDelivery"):
        db.query(_main.ReminderDelivery).filter(_main.ReminderDelivery.user_id == target.id).delete(synchronize_session=False)
    _main.record_audit(db, actor, "delete", "user", target.id, target.email)
    db.delete(target)
    db.commit()


@app.get("/api/audit", response_model=list[AuditOutput])
def list_audit(db: Session = Depends(get_scoped_db), user: User = Depends(require_roles("admin", "board"))):
    entities = {"items": "work_item", "documents": "document", "resolutions": "resolution", "offers": "offer", "inspections": "inspection", "contractors": "contractor", "projects": "project", "warranties": "warranty", "reports": "report_template", "events": "event_note", "agenda": "agenda_item", "meetings": "meeting", "appointments": "appointment", "units": "community_unit"}
    hidden = [entity for area, entity in entities.items() if not has_permission(db, user, area, "view")]
    hidden.extend(f"{area}_contact" for area in ("units", "contractors") if not has_permission(db, user, area, "view"))
    query = scoped_query(db, AuditLog)
    if user.role == "admin":
        query = select(AuditLog).where((AuditLog.community_id == db.info["community_id"]) | AuditLog.community_id.is_(None))
    else:
        query = select(AuditLog).where((AuditLog.community_id == db.info["community_id"]) |
                                      (AuditLog.community_id.is_(None) & (AuditLog.entity == "settings")))
    if hidden:
        query = query.where(AuditLog.entity.not_in(hidden))
    return list(db.scalars(query.order_by(AuditLog.created_at.desc()).limit(100)))
