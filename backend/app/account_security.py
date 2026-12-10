"""Account controls, single-use authentication challenges and TOTP enrollment."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
import pyotp
from sqlalchemy import ForeignKey, JSON, String, Text, select, update, func
from sqlalchemy.orm import Mapped, mapped_column

from .messaging import MailError, provider_status, send_mail
from . import mfa_policy


class PasswordPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    min_length: int = Field(default=12, ge=12, le=128)
    uppercase: bool = False
    lowercase: bool = False
    digit: bool = False
    special: bool = False


class ChallengeInput(BaseModel):
    challenge: str = Field(min_length=20, max_length=300)
    code: str = Field(default="", max_length=100)
    remember_me: bool = False


class ProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    current_password: str = Field(max_length=1024)


class ResetRequest(BaseModel):
    email: EmailStr


class ResetConfirm(BaseModel):
    token: str = Field(min_length=20, max_length=300)
    password: str = Field(min_length=12, max_length=1024)


class EnrollmentInput(BaseModel):
    current_password: str = Field(max_length=1024)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def cipher(m):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(m.SECRET_KEY.encode()).digest()))


def policy(m, db):
    return PasswordPolicy(**m.read_setting(db, "password_policy", {}))


def validate_password(m, db, password):
    rules = policy(m, db)
    if len(password) < rules.min_length or len(password) > 1024:
        raise HTTPException(400, f"Das Passwort muss zwischen {rules.min_length} und 1024 Zeichen lang sein.")
    if ((rules.uppercase and not any(char.isupper() for char in password))
            or (rules.lowercase and not any(char.islower() for char in password))
            or (rules.digit and not any(char.isdigit() for char in password))
            or (rules.special and not any(not char.isalnum() and not char.isspace() for char in password))):
        raise HTTPException(400, "Das Passwort erfüllt die eingestellten Regeln für Groß-/Kleinbuchstaben, Ziffern oder Sonderzeichen nicht.")


def register(m):
    class AccountSecurity(m.Base):
        __tablename__ = "account_security"
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
        secret: Mapped[str] = mapped_column(Text, default="")
        recovery: Mapped[list] = mapped_column(JSON, default=list)
        last_step: Mapped[int] = mapped_column(default=-1)
        recovery_revision: Mapped[int] = mapped_column(default=0)

    class AuthChallenge(m.Base):
        __tablename__ = "auth_challenges"
        token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
        purpose: Mapped[str] = mapped_column(String(20))
        expires: Mapped[str] = mapped_column(String(40))
        version: Mapped[int] = mapped_column()
        secret: Mapped[str] = mapped_column(Text, default="")
        used: Mapped[bool] = mapped_column(default=False)
        attempts: Mapped[int] = mapped_column(default=0)

    class LoginEvent(m.Base):
        __tablename__ = "login_events"
        id: Mapped[int] = mapped_column(primary_key=True)
        email: Mapped[str] = mapped_column(String(255))
        address: Mapped[str] = mapped_column(String(100), default="")
        outcome: Mapped[str] = mapped_column(String(40))
        timestamp: Mapped[str] = mapped_column(String(40))

    m.AccountSecurity, m.AuthChallenge, m.LoginEvent = AccountSecurity, AuthChallenge, LoginEvent

    def log(db, email, outcome, request=None):
        db.add(LoginEvent(email=email[:255], address=request.client.host[:100] if request and request.client else "",
                          outcome=outcome, timestamp=datetime.now(timezone.utc).isoformat()))
        db.commit()

    def throttle(db, email):
        since = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        failures = db.scalar(select(func.count()).select_from(LoginEvent).where(
            LoginEvent.email == email, LoginEvent.timestamp > since,
            LoginEvent.outcome.in_(["password_failed", "mfa_failed", "reset_requested"])))
        if failures >= 5:
            raise HTTPException(429, "Zu viele Versuche. Bitte nach 15 Minuten erneut versuchen.")

    def issue(db, user, purpose, secret=""):
        raw = secrets.token_urlsafe(32)
        db.add(AuthChallenge(token_hash=digest(raw), user_id=user.id, purpose=purpose,
                             expires=(datetime.now(timezone.utc) + timedelta(minutes=10 if purpose != "reset" else 30)).isoformat(),
                             version=user.token_version, secret=secret))
        db.commit()
        return raw

    def consume(db, token, purposes, consume_now=False):
        row = db.get(AuthChallenge, digest(token))
        if (not row or row.used or row.purpose not in purposes or row.attempts >= 5
                or row.expires <= datetime.now(timezone.utc).isoformat()):
            raise HTTPException(400, "Anmeldeschritt oder Link ist ungültig oder abgelaufen.")
        user = db.get(m.User, row.user_id)
        if not user or not user.active or row.version != user.token_version:
            raise HTTPException(400, "Anmeldeschritt oder Link ist nicht mehr gültig.")
        if consume_now:
            changed = db.execute(update(AuthChallenge).where(AuthChallenge.token_hash == row.token_hash,
                                                           AuthChallenge.used.is_(False)).values(used=True))
            if changed.rowcount != 1:
                raise HTTPException(400, "Dieser Link wurde bereits verwendet.")
        return row, user

    def session(user, remember_me=False, otp=False, lan_only=False):
        duration = timedelta(days=m.REMEMBER_ME_DAYS) if remember_me else timedelta(minutes=m.TOKEN_MINUTES)
        expires = datetime.now(timezone.utc) + duration
        token = m.jwt.encode({"sub": str(user.id), "exp": expires, "version": user.token_version,
                              "amr": ["pwd", "otp"] if otp else ["pwd"], "lan_only": lan_only},
                             m.SECRET_KEY, algorithm=m.ALGORITHM)
        return {"access_token": token, "token_type": "bearer", "user": m.serialize_user(user)}

    def require_admin_mfa(user):
        return user.role == "admin" and os.getenv("MFA_REQUIRE_ADMINS", "true").lower() == "true"

    def login(body, db, request):
        email = str(body.email).lower()
        throttle(db, email)
        user = db.scalar(select(m.User).where(m.User.email == email))
        # A dummy hash avoids a cheap user-existence timing oracle.
        valid = m.verify_password(body.password, user.password_hash if user else DUMMY_HASH)
        if not user or not user.active or not valid:
            log(db, email, "password_failed", request)
            raise HTTPException(401, "E-Mail-Adresse oder Passwort ist nicht korrekt")
        account = db.get(AccountSecurity, user.id)
        required = mfa_policy.required(m, db, user)
        if (required or account and account.secret) and mfa_policy.local_exempt(m, db, user, request):
            log(db, email, "success_local", request)
            return session(user, body.remember_me, lan_only=True)
        if account and account.secret:
            return {"challenge": issue(db, user, "mfa"), "mfa_required": True, "remember_me": body.remember_me}
        if required:
            secret = cipher(m).encrypt(pyotp.random_base32().encode()).decode()
            return {"challenge": issue(db, user, "enroll", secret), "mfa_setup_required": True,
                    "remember_me": body.remember_me}
        log(db, email, "success", request)
        return session(user, body.remember_me)

    DUMMY_HASH = m.hash_password(secrets.token_urlsafe(32))
    m.security_login = login

    def enforce_mfa_session(db, user, payload, request):
        exempt = mfa_policy.local_exempt(m, db, user, request)
        if payload.get("lan_only") and not exempt:
            raise HTTPException(401, "Diese Sitzung gilt nur im konfigurierten lokalen Netzwerk. Bitte mit OTP erneut anmelden.")
        account = db.get(AccountSecurity, user.id)
        if (mfa_policy.required(m, db, user) or account and account.secret) and not exempt:
            factors = payload.get("amr")
            if not account or not account.secret or not isinstance(factors, list) or "otp" not in factors:
                raise HTTPException(401, "Bitte erneut anmelden und die verpflichtende OTP-Anmeldung durchführen.")

    m.enforce_mfa_session = enforce_mfa_session

    def enrollment_response(secret, user, token):
        try:
            plain = cipher(m).decrypt(secret.encode()).decode()
        except InvalidToken as error:
            raise HTTPException(503, "MFA-Schlüssel nicht lesbar. Stabilen SECRET_KEY und Sicherung prüfen.") from error
        return {"secret": plain, "uri": pyotp.TOTP(plain).provisioning_uri(user.email, issuer_name="Beiratio"),
                "challenge": token}

    @m.app.post("/api/auth/mfa/setup")
    def setup(body: ChallengeInput, db=Depends(m.get_db)):
        row, user = consume(db, body.challenge, {"enroll"})
        return enrollment_response(row.secret, user, body.challenge)

    @m.app.post("/api/auth/mfa/verify")
    def verify(body: ChallengeInput, request: Request, db=Depends(m.get_db)):
        row, user = consume(db, body.challenge, {"enroll", "mfa"})
        throttle(db, user.email)
        account = db.get(AccountSecurity, user.id)
        secret = row.secret if row.purpose == "enroll" else account.secret if account else ""
        try:
            totp = pyotp.TOTP(cipher(m).decrypt(secret.encode()).decode())
        except (InvalidToken, ValueError) as error:
            raise HTTPException(503, "MFA-Schlüssel nicht lesbar. SECRET_KEY und Sicherung prüfen.") from error
        now_step = int(datetime.now(timezone.utc).timestamp()) // 30
        accepted_step = next((step for step in range(now_step - 1, now_step + 2)
                              if secrets.compare_digest(totp.at(step * 30), body.code.strip())), None)
        recovery_hash = digest(body.code.strip().replace(" ", "").upper())
        is_recovery = bool(row.purpose == "mfa" and account and recovery_hash in account.recovery)
        if (accepted_step is None or (account and accepted_step <= account.last_step)) and not is_recovery:
            row.attempts += 1
            log(db, user.email, "mfa_failed", request)
            raise HTTPException(401, "Code ungültig oder bereits verwendet.")
        consume(db, body.challenge, {"enroll", "mfa"}, consume_now=True)
        codes = None
        if row.purpose == "enroll":
            codes = [secrets.token_hex(8).upper() for _ in range(10)]
            if not account:
                account = AccountSecurity(user_id=user.id)
                db.add(account)
            account.secret = row.secret
            account.recovery = [digest(code) for code in codes]
            user.token_version += 1
        if is_recovery:
            # Atomic challenge consumption and account row locking prevent duplicate use.
            changed = db.execute(update(AccountSecurity).where(
                AccountSecurity.user_id == user.id, AccountSecurity.recovery_revision == account.recovery_revision
            ).values(recovery=[code for code in account.recovery if code != recovery_hash],
                     recovery_revision=account.recovery_revision + 1))
            if changed.rowcount != 1:
                raise HTTPException(409, "Wiederherstellungscode wurde bereits verwendet.")
        else:
            previous = account.last_step if account.last_step is not None else -1
            if row.purpose != "enroll":
                changed = db.execute(update(AccountSecurity).where(
                    AccountSecurity.user_id == user.id, AccountSecurity.last_step == previous
                ).values(last_step=accepted_step))
                if changed.rowcount != 1:
                    raise HTTPException(409, "Code wurde bereits verwendet.")
            account.last_step = accepted_step
        log(db, user.email, "success_recovery" if is_recovery else "success_mfa", request)
        result = session(user, body.remember_me, otp=True)
        if codes:
            result["recovery_codes"] = codes
        return result

    @m.app.get("/api/auth/security")
    def security_status(request: Request, db=Depends(m.get_db), user=Depends(m.current_user)):
        account = db.get(AccountSecurity, user.id)
        return {"enabled": bool(account and account.secret), "required": mfa_policy.required(m, db, user),
                "local_exempt": mfa_policy.local_exempt(m, db, user, request),
                "recovery_codes_remaining": len(account.recovery) if account else 0}

    @m.app.post("/api/auth/mfa/enroll")
    def start_enrollment(body: EnrollmentInput, db=Depends(m.get_db), user=Depends(m.current_user)):
        if not m.verify_password(body.current_password, user.password_hash):
            raise HTTPException(400, "Das bisherige Passwort ist nicht korrekt.")
        existing = db.get(AccountSecurity, user.id)
        if existing and existing.secret:
            raise HTTPException(409, "Zwei-Faktor-Anmeldung ist bereits eingerichtet.")
        secret = cipher(m).encrypt(pyotp.random_base32().encode()).decode()
        return enrollment_response(secret, user, issue(db, user, "enroll", secret))

    @m.app.put("/api/auth/profile")
    def profile(body: ProfileInput, db=Depends(m.get_db), user=Depends(m.current_user)):
        if not body.name.strip():
            raise HTTPException(400, "Name darf nicht leer sein.")
        if not m.verify_password(body.current_password, user.password_hash):
            raise HTTPException(400, "Das bisherige Passwort ist nicht korrekt.")
        email = str(body.email).lower()
        if db.scalar(select(m.User.id).where(m.User.email == email, m.User.id != user.id)):
            raise HTTPException(409, "E-Mail-Adresse bereits vergeben.")
        before = {"name": user.name, "email": user.email}
        user.name, user.email = body.name.strip(), email
        m.record_audit(db, user, "update", "user", user.id, m.json.dumps({
            "before": before, "after": {"name": user.name, "email": user.email}}, ensure_ascii=False))
        db.commit()
        return m.serialize_user(user)

    @m.app.post("/api/auth/forgot-password")
    def forgot(body: ResetRequest, request: Request, db=Depends(m.get_db)):
        email = str(body.email).lower()
        throttle(db, email)
        public = os.getenv("PUBLIC_URL", "").rstrip("/")
        parsed = urlparse(public)
        if not public or parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
            raise HTTPException(503, "Für Passwortlinks muss PUBLIC_URL als öffentliche HTTPS-Adresse konfiguriert sein.")
        if not provider_status(m)["configured"]:
            raise HTTPException(503, "Passwortversand ist noch nicht eingerichtet.")
        log(db, email, "reset_requested", request)
        user = db.scalar(select(m.User).where(m.User.email == email, m.User.active.is_(True)))
        if user:
            token = issue(db, user, "reset")
            try:
                send_mail(m, user.email, "Beiratio – Passwort zurücksetzen",
                          f"Passwort innerhalb von 30 Minuten neu setzen:\n{public}/#reset={token}\n\n"
                          "Der Link ist einmalig. Ohne eigene Anforderung bitte ignorieren. Zwei-Faktor-Anmeldung bleibt aktiv.")
            except MailError as error:
                db.execute(update(AuthChallenge).where(AuthChallenge.token_hash == digest(token)).values(used=True))
                db.commit()
                raise HTTPException(503, "Passwortlink konnte nicht versendet werden. Bitte später erneut versuchen.") from error
        return {"detail": "Falls ein aktives Konto existiert, wurde ein einmaliger Passwortlink angefordert."}

    @m.app.post("/api/auth/reset-password", status_code=204)
    def reset(body: ResetConfirm, db=Depends(m.get_db)):
        row, user = consume(db, body.token, {"reset"})
        validate_password(m, db, body.password)
        consume(db, body.token, {"reset"}, consume_now=True)
        user.password_hash = m.hash_password(body.password)
        user.token_version += 1
        m.record_audit(db, user, "password_reset", "user", user.id, "Passwort über einmaligen Link geändert; Sitzungen beendet")
        db.commit()

    @m.app.get("/api/settings/password-policy")
    def get_policy(db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        return policy(m, db)

    @m.app.put("/api/settings/password-policy")
    def set_policy(body: PasswordPolicy, db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        m.save_setting(db, user, "password_policy", body.model_dump())
        return body

    @m.app.get("/api/settings/mfa-policy")
    def get_mfa_policy(db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        return mfa_policy.policy(m, db)

    @m.app.get("/api/settings/mfa-groups")
    def get_mfa_groups(db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        return [{"id": group.id, "name": group.name, "community_name": community.name}
                for group, community in db.execute(select(m.UserGroup, m.CommunityRecord).join(
                    m.CommunityRecord, m.UserGroup.community_id == m.CommunityRecord.id
                ).order_by(m.CommunityRecord.name, m.UserGroup.name, m.UserGroup.id))]

    @m.app.put("/api/settings/mfa-policy")
    def set_mfa_policy(body: mfa_policy.MfaPolicy, db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        users = set(db.scalars(select(m.User.id).where(m.User.id.in_(body.user_ids))))
        groups = set(db.scalars(select(m.UserGroup.id).where(m.UserGroup.id.in_(body.group_ids))))
        if users != set(body.user_ids) or groups != set(body.group_ids):
            raise HTTPException(400, "Mindestens ein Benutzer oder eine Gruppe wurde nicht gefunden.")
        m.save_setting(db, user, "mfa_policy", body.model_dump())
        return body

    @m.app.get("/api/settings/login-events")
    def login_events(email: str = "", outcome: str = "", db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        query = select(LoginEvent)
        if email:
            query = query.where(LoginEvent.email == email.lower())
        if outcome:
            query = query.where(LoginEvent.outcome == outcome)
        return [{"id": event.id, "email": event.email, "address": event.address, "outcome": event.outcome,
                 "timestamp": event.timestamp}
                for event in db.scalars(query.order_by(LoginEvent.id.desc()).limit(500))]

    m.require_admin_mfa = require_admin_mfa
