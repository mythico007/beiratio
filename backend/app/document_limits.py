from pydantic import BaseModel, ConfigDict, Field

DEFAULT_DOCUMENT_MIB = 50
MAX_DOCUMENT_MIB = 250
MAX_DOCUMENT_BYTES = MAX_DOCUMENT_MIB * 1024 * 1024


class DocumentUploadSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_document_mib: int = Field(ge=1, le=MAX_DOCUMENT_MIB, strict=True)


def document_upload_mib(db):
    from .main import read_setting

    setting = read_setting(db, "document_upload", {})
    value = setting.get("max_document_mib") if isinstance(setting, dict) else None
    return value if type(value) is int and 1 <= value <= MAX_DOCUMENT_MIB else DEFAULT_DOCUMENT_MIB


def document_upload_bytes(db):
    return document_upload_mib(db) * 1024 * 1024


def document_size_error(limit_bytes):
    size = f"{limit_bytes:,}".replace(",", ".")
    return f"Datei darf maximal {limit_bytes // (1024 * 1024)} MiB ({size} Bytes) groß sein."
