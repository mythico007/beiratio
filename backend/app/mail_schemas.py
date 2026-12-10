"""Request models and helpers for the messaging settings and mail import."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator, model_validator



class GroupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    user_ids: list[int] = Field(default_factory=list, max_length=500)


class ReminderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    lead_days: int = Field(default=7, ge=0, le=365)
    user_ids: list[int] = Field(default_factory=list, max_length=500)
    group_ids: list[int] = Field(default_factory=list, max_length=100)


class ProviderInput(BaseModel):
    provider: str = Field(pattern="^(smtp|graph)$")


class MailSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: str = Field(pattern="^(smtp|graph)$")
    sender: str = Field(default="", max_length=255)
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: str = Field(default="starttls", pattern="^(starttls|ssl)$")
    smtp_username: str = Field(default="", max_length=255)
    smtp_password: str = Field(default="", max_length=4000)
    graph_tenant_id: str = Field(default="", max_length=253)
    graph_client_id: str = Field(default="", max_length=253)
    graph_client_secret: str = Field(default="", max_length=4000)

    @field_validator("sender")
    @classmethod
    def validate_sender(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value


class InboxSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: bool = False
    protocol: str = Field(default="graph", pattern="^(graph|imap|pop3)$")
    mailbox: str = Field(default="", max_length=255)
    host: str = Field(default="", max_length=253)
    port: int = Field(default=993, ge=1, le=65535)
    security: str = Field(default="ssl", pattern="^(ssl|starttls)$")
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=4000)
    folder: str = Field(default="Inbox", min_length=1, max_length=120)
    subject_pattern: str = Field(default=r"\b(?P<number>[A-Z]{1,6}-\d{1,8})\b", max_length=200)
    poll_interval_minutes: int = Field(default=5, ge=1, le=60)
    auto_create_unknown: bool = False
    default_category: str = Field(default="Allgemein", min_length=1, max_length=100)
    default_priority: str = Field(default="Mittel", min_length=1, max_length=20)
    default_assignee: str = Field(default="", max_length=120)

    @model_validator(mode="before")
    @classmethod
    def set_default_port(cls, values):
        if isinstance(values, dict) and "port" not in values:
            values = {**values, "port": 995 if values.get("protocol") == "pop3" else 993}
        return values

    @field_validator("mailbox")
    @classmethod
    def validate_mailbox(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value

    @field_validator("subject_pattern")
    @classmethod
    def validate_subject_pattern(cls, value):
        try:
            pattern = re.compile(value, re.IGNORECASE)
        except re.error as error:
            raise ValueError("Ungültiger Betreff-Ausdruck.") from error
        if "number" not in pattern.groupindex:
            raise ValueError("Der Betreff-Ausdruck muss eine benannte Gruppe (?P<number>...) enthalten.")
        return value


class MailImportAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    work_item_id: int = Field(gt=0)


class MailBodyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    body: str = Field(max_length=100000)
    expected_body: str = Field(max_length=100000)

    @field_validator("body")
    @classmethod
    def reject_mail_separator(cls, value):
        if re.search(r"\r?\n\r?\n--- E-Mail [^\r\n]* ---\r?\nBetreff: [^\r\n]*\r?\nAbsender: [^\r\n]*\r?\n", value):
            raise ValueError("Der E-Mail-Text enthält eine interne E-Mail-Trennmarkierung.")
        return value


def protected_mail_sections(description):
    marker = re.compile(r"\r?\n\r?\n--- E-Mail [^\r\n]* ---\r?\nBetreff: [^\r\n]*\r?\nAbsender: [^\r\n]*\r?\n")
    match = marker.search(description)
    return description[match.start():] if match else ""
