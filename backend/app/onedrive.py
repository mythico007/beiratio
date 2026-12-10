"""Read-only Microsoft Graph integration and managed OneDrive file cache."""

import asyncio
import base64
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request as FastAPIRequest
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from .document_limits import MAX_DOCUMENT_BYTES, document_upload_bytes, document_size_error


DEFAULTS = {"enabled": False, "tenant_id": "", "client_id": "", "client_secret": "",
            "cache_days": 30, "auth_mode": "application"}
MAX_FILE_BYTES = MAX_DOCUMENT_BYTES
logger = logging.getLogger(__name__)
PERSONAL_SCOPE = "https://graph.microsoft.com/Files.Read offline_access"
_token_lock = threading.RLock()


@contextmanager
def _auth_lock():
    with _token_lock:
        yield


class OneDriveSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: bool = False
    auth_mode: Literal["application", "personal"] = "application"
    tenant_id: str = Field(default="", max_length=253)
    client_id: str = Field(default="", max_length=253)
    client_secret: str = Field(default="", max_length=4000)
    cache_days: int = Field(default=30, ge=1, le=3650, strict=True)

    @field_validator("tenant_id", "client_id")
    @classmethod
    def validate_identifier(cls, value):
        if value and not re.fullmatch(r"[A-Za-z0-9.-]+", value):
            raise ValueError("Tenant-ID und Client-ID dürfen nur Buchstaben, Zahlen, Punkt und Bindestrich enthalten")
        return value

    @model_validator(mode="after")
    def validate_enabled(self):
        if self.enabled and (not self.client_id or (self.auth_mode == "application" and not self.tenant_id)):
            raise ValueError("Zum Aktivieren Client-ID und bei geschäftlichen Konten Tenant-ID eintragen")
        return self


from .work_item_links import WorkItemLinksInput


class OneDriveDocumentInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    share_url: HttpUrl | None = None
    file_path: str = Field(default="", max_length=2048)
    name: str = Field(default="", max_length=255)
    category: str = Field(default="Allgemein", min_length=1, max_length=100)
    version: str = Field(default="1.0", min_length=1, max_length=30)
    document_date: date | None = None
    notes: str = Field(default="", max_length=20000)

    @field_validator("share_url")
    @classmethod
    def validate_share_domain(cls, value):
        if value is None:
            return value
        host = value.host.lower().rstrip(".")
        allowed = host in {"1drv.ms", "onedrive.live.com"} or host.endswith(".sharepoint.com") or host.endswith(".onedrive.com")
        if value.scheme != "https" or not allowed or value.username or value.password:
            raise ValueError("Bitte einen HTTPS-Freigabelink von OneDrive oder SharePoint verwenden")
        return value

    @model_validator(mode="after")
    def validate_source(self):
        if bool(self.share_url) == bool(self.file_path):
            raise ValueError("Genau einen Freigabelink oder OneDrive-Dateipfad angeben")
        if self.file_path:
            self.file_path = self.file_path.strip("/")
            if not self.file_path or any(part in {"", ".", ".."} for part in self.file_path.split("/")) or "\\" in self.file_path:
                raise ValueError("Einen Dateipfad relativ zum OneDrive-Hauptordner angeben")
        return self


class CacheAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expired_only: bool = True


class OneDriveOAuthStart(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    redirect_uri: str = Field(min_length=1, max_length=2048)


class OneDriveOAuthComplete(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str | None = Field(default=None, max_length=4096)
    state: str = Field(min_length=1, max_length=256)
    error: str | None = Field(default=None, max_length=128)


class OneDriveDeviceFlow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    flow_id: str = Field(min_length=1, max_length=256)


def _cipher(m):
    key = base64.urlsafe_b64encode(hashlib.sha256(m.SECRET_KEY.encode()).digest())
    return Fernet(key)


def _config(m, db):
    stored = m.read_setting(db, "onedrive", DEFAULTS)
    return {**DEFAULTS, **stored}


def _secret(m, config):
    try:
        return _cipher(m).decrypt(config["client_secret"].encode()).decode()
    except (InvalidToken, ValueError, KeyError) as error:
        if config.get("client_secret"):
            raise HTTPException(503, "Das gespeicherte OneDrive-Secret kann nicht entschlüsselt werden. Einstellungen erneut speichern.") from error
        return ""


def public_settings(config):
    return {
        "enabled": config["enabled"], "tenant_id": config["tenant_id"],
        "client_id": config["client_id"], "secret_configured": bool(config["client_secret"]),
        "auth_mode": config["auth_mode"], "read_only": True, "cache_days": config["cache_days"],
    }


def _save_auth(m, db, state):
    setting = db.get(m.AppSetting, "onedrive_auth", with_for_update=True, populate_existing=True)
    encrypted = _cipher(m).encrypt(json.dumps(state).encode()).decode()
    if setting is None:
        db.add(m.AppSetting(key="onedrive_auth", value=json.dumps(encrypted)))
    else:
        setting.value = json.dumps(encrypted)


def _load_auth(m, db, config):
    setting = db.get(m.AppSetting, "onedrive_auth", with_for_update=True, populate_existing=True)
    encrypted = json.loads(setting.value) if setting else ""
    if not encrypted:
        return {}
    try:
        state = json.loads(_cipher(m).decrypt(encrypted.encode()))
    except (InvalidToken, ValueError, TypeError, AttributeError) as error:
        raise HTTPException(503, "OneDrive-Anmeldung nicht lesbar. Konto erneut verbinden; SECRET_KEY prüfen.") from error
    return state if config["auth_mode"] == "personal" and state.get("client_id") == config["client_id"] else {}


def _oauth_request(config, endpoint, values):
    request = Request(f"https://login.microsoftonline.com/consumers/oauth2/v2.0/{endpoint}",
                      data=urlencode({"client_id": config["client_id"], **values}).encode())
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
    except HTTPError as error:
        try:
            code = json.load(error).get("error")
        except (ValueError, AttributeError):
            code = None
        return {"error": code or "oauth_error"}
    except (URLError, TimeoutError, OSError, ValueError) as error:
        raise HTTPException(502, "Microsoft-Anmeldung konnte nicht erreicht werden.") from error
    if not isinstance(result, dict):
        raise HTTPException(502, "Microsoft hat eine ungültige Anmeldeantwort geliefert.")
    return result


def _validate_redirect_uri(redirect_uri, origin):
    try:
        parsed = urlsplit(redirect_uri)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError as error:
        raise HTTPException(422, "Ungültige Microsoft-Rücksprungadresse.") from error
    local_http = parsed.scheme == "http" and hostname in {"localhost", "127.0.0.1", "::1"}
    if (parsed.scheme != "https" and not local_http) or not parsed.netloc or parsed.username or parsed.password:
        raise HTTPException(422, "Die Microsoft-Rücksprungadresse muss HTTPS verwenden.")
    if parsed.path != "/onedrive-auth-callback.html" or parsed.query or parsed.fragment:
        raise HTTPException(422, "Die Microsoft-Rücksprungadresse ist ungültig.")
    expected_origin = f"{parsed.scheme}://{parsed.netloc}"
    if not origin or origin.rstrip("/") != expected_origin:
        raise HTTPException(422, "Die Microsoft-Rücksprungadresse muss zur aktuellen Beiratio-Adresse gehören.")
    if port is not None and not 1 <= port <= 65535:
        raise HTTPException(422, "Ungültiger Port in der Microsoft-Rücksprungadresse.")
    return redirect_uri


def _clear_pending_auth(state):
    for key in ("oauth_state", "code_verifier", "redirect_uri", "oauth_owner_id", "oauth_expires_at",
                "device_code", "device_flow_id", "device_owner_id", "device_expires_at",
                "device_interval", "device_next_poll"):
        state.pop(key, None)


def _store_tokens(m, db, config, result, old=None):
    refresh = result.get("refresh_token") or (old or {}).get("refresh_token")
    token = result.get("access_token")
    expires = result.get("expires_in")
    if not isinstance(token, str) or not token or not isinstance(refresh, str) or not refresh or not isinstance(expires, int) or expires <= 0:
        raise HTTPException(502, "Microsoft hat keine vollständige OneDrive-Anmeldung geliefert.")
    stored = {"client_id": config["client_id"], "access_token": token,
              "refresh_token": refresh, "expires_at": time.time() + expires}
    _save_auth(m, db, stored)
    return stored


def _access_token(m, config):
    if config["auth_mode"] == "personal":
        with _token_lock, m.SessionLocal() as db:
            state = _load_auth(m, db, config)
            if not state.get("refresh_token"):
                raise HTTPException(409, "Das persönliche OneDrive-Konto muss vom Administrator verbunden werden.")
            if state.get("expires_at", 0) > time.time() + 60:
                return state["access_token"]
            result = _oauth_request(config, "token", {
                "grant_type": "refresh_token", "refresh_token": state["refresh_token"],
                "scope": PERSONAL_SCOPE,
            })
            if result.get("error"):
                raise HTTPException(503, "OneDrive-Anmeldung konnte nicht erneuert werden. Konto erneut verbinden.")
            state = _store_tokens(m, db, config, result, state)
            db.commit()
            return state["access_token"]
    tenant = quote(config["tenant_id"], safe="")
    data = urlencode({
        "client_id": config["client_id"], "client_secret": _secret(m, config),
        "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials",
    }).encode()
    request = Request(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data=data)
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
        raise HTTPException(502, "Anmeldung an Microsoft Graph fehlgeschlagen. OneDrive-Zugangsdaten und App-Berechtigungen prüfen.") from error
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(502, "Microsoft Graph hat kein Zugriffstoken zurückgegeben.")
    return token


def _graph_json(m, config, path):
    request = Request(f"https://graph.microsoft.com/v1.0/{path}",
                      headers={"Authorization": f"Bearer {_access_token(m, config)}"})
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        status = 404 if error.code == 404 else 403 if error.code == 403 else 502
        detail = "Das OneDrive-Dokument wurde nicht gefunden." if status == 404 else (
            "OneDrive-Zugriff verweigert. Konto, Dateifreigabe und Graph-Leseberechtigungen prüfen." if status == 403 else
            "Microsoft Graph konnte das OneDrive-Dokument nicht abrufen."
        )
        raise HTTPException(status, detail) from error
    except (URLError, TimeoutError, OSError, ValueError) as error:
        raise HTTPException(502, "Microsoft Graph konnte nicht erreicht werden.") from error


def _share_id(url):
    encoded = base64.urlsafe_b64encode(str(url).encode()).decode().rstrip("=")
    return "u!" + encoded


def resolve_share(m, db, share_url):
    config = _config(m, db)
    if not config["enabled"]:
        raise HTTPException(409, "Die OneDrive-Anbindung ist in den Admin-Einstellungen nicht aktiviert.")
    if config["auth_mode"] == "personal":
        raise HTTPException(422, "Bei persönlichen Konten den OneDrive-Dateipfad statt eines Freigabelinks verwenden.")
    item = _graph_json(m, config, f"shares/{quote(_share_id(share_url), safe='!')}/driveItem")
    return _document_metadata(m, item, document_upload_bytes(db))


def resolve_path(m, db, file_path):
    config = _config(m, db)
    if not config["enabled"] or config["auth_mode"] != "personal":
        raise HTTPException(409, "Dateipfade benötigen ein aktiviertes persönliches OneDrive-Konto.")
    item = _graph_json(m, config, f"me/drive/root:/{quote(file_path, safe='/')}")
    return _document_metadata(m, item, document_upload_bytes(db))


def _document_metadata(m, item, limit_bytes=MAX_DOCUMENT_BYTES):
    drive_id = item.get("parentReference", {}).get("driveId")
    item_id = item.get("id")
    name = item.get("name")
    file_info = item.get("file")
    if not all(isinstance(value, str) and value for value in (drive_id, item_id, name)) or not isinstance(file_info, dict):
        raise HTTPException(422, "Der Freigabelink verweist nicht auf eine Datei.")
    extension = Path(name).suffix.lower()
    if extension not in m.ALLOWED_EXTENSIONS:
        raise HTTPException(400, "Dateityp nicht unterstützt")
    size = item.get("size", 0)
    if not isinstance(size, int) or size < 0:
        raise HTTPException(502, "Microsoft Graph hat eine ungültige Dateigröße zurückgegeben.")
    if size > limit_bytes:
        raise HTTPException(413, document_size_error(limit_bytes))
    web_url = item.get("webUrl")
    if not isinstance(web_url, str) or not web_url.startswith("https://"):
        raise HTTPException(502, "Microsoft Graph hat keinen gültigen OneDrive-Link zurückgegeben.")
    return {
        "drive_id": drive_id, "item_id": item_id, "name": name[:255],
        "extension": extension, "content_type": file_info.get("mimeType") or "application/octet-stream",
        "web_url": web_url[:2048], "uploaded_by": "OneDrive", "size": size,
    }


def _download_item(m, db, document):
    config = _config(m, db)
    if not config["enabled"]:
        raise HTTPException(503, "Die OneDrive-Anbindung ist deaktiviert.")
    endpoint = (f"drives/{quote(document.onedrive_drive_id, safe='')}/items/"
                f"{quote(document.onedrive_item_id, safe='')}/content")
    request = Request(f"https://graph.microsoft.com/v1.0/{endpoint}",
                      headers={"Authorization": f"Bearer {_access_token(m, config)}"})
    try:
        with urlopen(request, timeout=45) as response:
            content = response.read(MAX_FILE_BYTES + 1)
    except HTTPError as error:
        status = 404 if error.code == 404 else 403 if error.code == 403 else 502
        detail = "Das OneDrive-Dokument wurde nicht gefunden." if status == 404 else (
            "OneDrive-Zugriff verweigert. Konto, Dateifreigabe und Graph-Leseberechtigungen prüfen." if status == 403 else
            "Microsoft Graph konnte das OneDrive-Dokument nicht laden."
        )
        raise HTTPException(status, detail) from error
    except (URLError, TimeoutError, OSError) as error:
        raise HTTPException(502, "Microsoft Graph konnte nicht erreicht werden.") from error
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(413, document_size_error(MAX_FILE_BYTES))
    if not content:
        raise HTTPException(422, "Die OneDrive-Datei ist leer.")
    return content


def cache_path(m, document):
    if (Path(document.filename).name != document.filename or "/" in document.filename
            or "\\" in document.filename):
        raise HTTPException(409, "Ungültiger OneDrive-Cachedateiname.")
    path = m.UPLOAD_DIR / document.filename
    if path.is_symlink() or path.resolve().parent != m.UPLOAD_DIR.resolve():
        raise HTTPException(409, "Ungültiger OneDrive-Cachepfad.")
    return path


def document_file(m, db, document):
    path = cache_path(m, document) if document.storage_type == "onedrive" else m.UPLOAD_DIR / document.filename
    if document.storage_type != "onedrive":
        if not path.is_file():
            raise HTTPException(404, "Datei wurde nicht gefunden")
        return path
    now = datetime.now(timezone.utc)
    cached_at = document.cached_at
    if cached_at and cached_at.tzinfo is None:
        cached_at = cached_at.replace(tzinfo=timezone.utc)
    fresh = cached_at and cached_at > now - timedelta(days=_config(m, db)["cache_days"])
    if path.is_file() and fresh:
        return path
    path.unlink(missing_ok=True)
    content = _download_item(m, db, document)
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    document.cached_at = now
    db.commit()
    return path


def cache_status(m, db):
    config = _config(m, db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=config["cache_days"])
    cached = []
    for document in db.scalars(select(m.Document).where(
        m.Document.storage_type == "onedrive", m.Document.cached_at.is_not(None),
    )):
        path = cache_path(m, document)
        cached_at = document.cached_at
        if cached_at and cached_at.tzinfo is None:
            cached_at = cached_at.replace(tzinfo=timezone.utc)
        if path.is_file() and not path.is_symlink():
            cached.append({"id": document.id, "name": document.name, "size": path.stat().st_size,
                           "expired": bool(cached_at and cached_at <= cutoff), "cached_at": cached_at})
    return {"cached_files": len(cached), "cached_bytes": sum(item["size"] for item in cached),
            "expired_files": sum(item["expired"] for item in cached), "cache_days": config["cache_days"]}


def purge_cache(m, db, expired_only=True):
    config = _config(m, db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=config["cache_days"])
    removed = 0
    for document in db.scalars(select(m.Document).where(m.Document.storage_type == "onedrive")):
        cached_at = document.cached_at
        if cached_at and cached_at.tzinfo is None:
            cached_at = cached_at.replace(tzinfo=timezone.utc)
        expired = not cached_at or cached_at <= cutoff
        if expired_only and not expired:
            continue
        cache_path(m, document).unlink(missing_ok=True)
        document.cached_at = None
        removed += 1
    db.commit()
    return removed


async def cache_scheduler(m):
    while True:
        try:
            with m.SessionLocal() as db:
                await asyncio.to_thread(purge_cache, m, db, True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("OneDrive-Cachebereinigung fehlgeschlagen")
        await asyncio.sleep(3600)


def register(m):
    @m.app.get("/api/settings/onedrive")
    def get_onedrive_settings(db: Session = Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        return {**public_settings(config), "connected": bool(_load_auth(m, db, config).get("refresh_token")),
                "cache": cache_status(m, db)}

    @m.app.put("/api/settings/onedrive")
    @_auth_lock()
    def update_onedrive_settings(body: OneDriveSettingsInput, db: Session = Depends(m.get_db),
                                 user=Depends(m.require_roles("admin"))):
        old = _config(m, db)
        values = body.model_dump()
        secret = values.pop("client_secret")
        if not secret and body.auth_mode == old["auth_mode"] and body.client_id == old["client_id"]:
            secret = _secret(m, old)
        if body.enabled and body.auth_mode == "application" and not secret:
            raise HTTPException(422, "Zum Aktivieren ein Client-Secret eintragen.")
        if body.auth_mode == "personal":
            secret = ""
        if not body.enabled or any(values[key] != old[key] for key in ("auth_mode", "client_id", "tenant_id")):
            _save_auth(m, db, {})
        values["client_secret"] = _cipher(m).encrypt(secret.encode()).decode() if secret else ""
        setting = db.get(m.AppSetting, "onedrive")
        if setting is None:
            db.add(m.AppSetting(key="onedrive", value=json.dumps(values)))
        else:
            setting.value = json.dumps(values)
        m.record_audit(db, user, "update", "settings", 0, json.dumps({
            "key": "onedrive", "before": public_settings(old),
            "after": public_settings(values),
        }, ensure_ascii=False))
        db.commit()
        return {**public_settings(values), "connected": bool(_load_auth(m, db, values).get("refresh_token")),
                "cache": cache_status(m, db)}

    @m.app.post("/api/settings/onedrive/connect")
    @_auth_lock()
    def connect_onedrive(body: OneDriveOAuthStart, request: FastAPIRequest, db: Session = Depends(m.get_db),
                         user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        if not config["enabled"] or config["auth_mode"] != "personal":
            raise HTTPException(409, "Zuerst den persönlichen OneDrive-Zugang aktivieren und speichern.")
        redirect_uri = _validate_redirect_uri(body.redirect_uri, request.headers.get("origin"))
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        oauth_state = secrets.token_urlsafe(32)
        state = _load_auth(m, db, config)
        _clear_pending_auth(state)
        state.update({
            "client_id": config["client_id"], "oauth_state": oauth_state,
            "code_verifier": verifier, "redirect_uri": redirect_uri,
            "oauth_owner_id": user.id, "oauth_expires_at": time.time() + 600,
        })
        _save_auth(m, db, state)
        db.commit()
        authorize_url = "https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize?" + urlencode({
            "client_id": config["client_id"], "response_type": "code",
            "redirect_uri": redirect_uri, "response_mode": "query",
            "scope": PERSONAL_SCOPE, "state": oauth_state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        return {"authorize_url": authorize_url}

    @m.app.post("/api/settings/onedrive/connect/complete")
    @_auth_lock()
    def complete_onedrive_connection(body: OneDriveOAuthComplete, db: Session = Depends(m.get_db),
                                     user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        state = _load_auth(m, db, config)
        if (not config["enabled"] or not state.get("oauth_state")
                or state.get("oauth_owner_id") != user.id
                or not hmac.compare_digest(state["oauth_state"].encode(), body.state.encode())):
            raise HTTPException(409, "Microsoft-Anmeldung ungültig oder abgelaufen. Bitte erneut starten.")
        if time.time() >= state["oauth_expires_at"]:
            _clear_pending_auth(state)
            _save_auth(m, db, state)
            db.commit()
            raise HTTPException(409, "Microsoft-Anmeldung abgelaufen. Bitte erneut starten.")
        if bool(body.code) == bool(body.error):
            raise HTTPException(422, "Microsoft hat keine gültige Anmeldeantwort geliefert.")
        if body.error:
            _clear_pending_auth(state)
            _save_auth(m, db, state)
            db.commit()
            return {"status": "declined"}
        result = _oauth_request(config, "token", {
            "grant_type": "authorization_code", "code": body.code,
            "redirect_uri": state["redirect_uri"], "code_verifier": state["code_verifier"],
            "scope": PERSONAL_SCOPE,
        })
        if result.get("error"):
            _clear_pending_auth(state)
            _save_auth(m, db, state)
            db.commit()
            raise HTTPException(502, "Microsoft-Anmeldung fehlgeschlagen. Rücksprungadresse und App-Berechtigungen prüfen.")
        _store_tokens(m, db, config, result)
        m.record_audit(db, user, "update", "settings", 0, "Persönliches OneDrive-Konto verbunden")
        db.commit()
        return {"status": "connected"}

    @m.app.post("/api/settings/onedrive/device/start")
    @_auth_lock()
    def start_onedrive_device(db: Session = Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        if not config["enabled"] or config["auth_mode"] != "personal":
            raise HTTPException(409, "Zuerst den persönlichen OneDrive-Zugang aktivieren und speichern.")
        state = _load_auth(m, db, config)
        result = _oauth_request(config, "devicecode", {"scope": PERSONAL_SCOPE})
        code, user_code = result.get("device_code"), result.get("user_code")
        expires, interval = result.get("expires_in"), result.get("interval")
        if (not isinstance(code, str) or not code or len(code) > 8192
                or not isinstance(user_code, str) or not 1 <= len(user_code) <= 128
                or type(expires) is not int or not 1 <= expires <= 3600
                or type(interval) is not int or not 1 <= interval <= 300):
            raise HTTPException(502, "Microsoft-Geräteanmeldung konnte nicht gestartet werden. App-Registrierung und öffentliche Clientflows prüfen.")
        _clear_pending_auth(state)
        flow_id = secrets.token_urlsafe(32)
        now = time.time()
        state.update({"client_id": config["client_id"], "device_code": code, "device_flow_id": flow_id,
                      "device_owner_id": user.id, "device_expires_at": now + expires,
                      "device_interval": interval, "device_next_poll": now + interval})
        _save_auth(m, db, state)
        db.commit()
        return {"flow_id": flow_id, "user_code": user_code, "expires_in": expires, "interval": interval}

    @m.app.post("/api/settings/onedrive/device/poll")
    @_auth_lock()
    def poll_onedrive_device(body: OneDriveDeviceFlow, db: Session = Depends(m.get_db),
                             user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        state = _load_auth(m, db, config)
        if (not config["enabled"] or not state.get("device_flow_id") or state.get("device_owner_id") != user.id
                or not hmac.compare_digest(state["device_flow_id"].encode(), body.flow_id.encode())):
            raise HTTPException(409, "Geräteanmeldung ungültig oder abgebrochen. Bitte erneut starten.")
        now = time.time()
        if now >= state["device_expires_at"]:
            _clear_pending_auth(state)
            _save_auth(m, db, state)
            db.commit()
            return {"status": "expired"}
        if now < state["device_next_poll"]:
            return {"status": "pending", "interval": max(1, int(state["device_next_poll"] - now + 0.999))}
        result = _oauth_request(config, "token", {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": state["device_code"],
        })
        error = result.get("error")
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                state["device_interval"] += 5
            state["device_next_poll"] = time.time() + state["device_interval"]
            _save_auth(m, db, state)
            db.commit()
            return {"status": "pending", "interval": state["device_interval"]}
        if error:
            _clear_pending_auth(state)
            _save_auth(m, db, state)
            db.commit()
            if error == "authorization_declined":
                return {"status": "declined"}
            if error == "expired_token":
                return {"status": "expired"}
            raise HTTPException(502, "Microsoft-Geräteanmeldung fehlgeschlagen. App-Registrierung und Berechtigungen prüfen.")
        _store_tokens(m, db, config, result)
        m.record_audit(db, user, "update", "settings", 0, "Persönliches OneDrive-Konto verbunden")
        db.commit()
        return {"status": "connected"}

    @m.app.post("/api/settings/onedrive/device/cancel")
    @_auth_lock()
    def cancel_onedrive_device(body: OneDriveDeviceFlow, db: Session = Depends(m.get_db),
                               user=Depends(m.require_roles("admin"))):
        config = _config(m, db)
        state = _load_auth(m, db, config)
        if (not state.get("device_flow_id") or state.get("device_owner_id") != user.id
                or not hmac.compare_digest(state["device_flow_id"].encode(), body.flow_id.encode())):
            raise HTTPException(409, "Geräteanmeldung ungültig oder bereits beendet.")
        _clear_pending_auth(state)
        _save_auth(m, db, state)
        db.commit()
        return {"status": "cancelled"}

    @m.app.post("/api/settings/onedrive/disconnect")
    @_auth_lock()
    def disconnect_onedrive(db: Session = Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        _save_auth(m, db, {})
        m.record_audit(db, user, "update", "settings", 0, "Persönliche OneDrive-Anmeldung entfernt")
        db.commit()
        return {"status": "disconnected"}

    @m.app.post("/api/settings/onedrive/cache/clear")
    def clear_onedrive_cache(body: CacheAction, db: Session = Depends(m.get_db),
                             user=Depends(m.require_roles("admin"))):
        removed = purge_cache(m, db, body.expired_only)
        _config(m, db)
        m.record_audit(db, user, "update", "settings", 0,
                       f"OneDrive-Cache bereinigt; Dateien entfernt: {removed}")
        db.commit()
        return {"removed_files": removed, "cache": cache_status(m, db)}

    @m.app.post("/api/documents/onedrive", status_code=201)
    def add_onedrive_document(body: OneDriveDocumentInput, db: Session = Depends(m.get_scoped_db),
                              user=Depends(m.require_permission("documents", "create"))):
        m.validate_document_category(db, body.category)
        item = resolve_path(m, db, body.file_path) if body.file_path else resolve_share(m, db, body.share_url)
        filename = f"{uuid4().hex}{item['extension']}"
        document = m.Document(
            community_id=db.info["community_id"], name=body.name or item["name"],
            category=body.category, version=body.version, filename=filename,
            original_filename=item["name"], content_type=item["content_type"],
            storage_type="onedrive", onedrive_drive_id=item["drive_id"],
            onedrive_item_id=item["item_id"], onedrive_url=item["web_url"],
            uploaded_by=user.email, document_date=body.document_date, notes=body.notes,
            size_bytes=item["size"],
        )
        m.set_work_item_links(db, user, document, body, "documents")
        db.add(document)
        db.flush()
        m.record_audit(db, user, "link", "document", document.id, document.name)
        db.commit()
        db.refresh(document)
        return document
