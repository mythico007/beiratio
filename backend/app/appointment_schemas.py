"""Request models for calendar accounts and appointment links, split out of appointments.py."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .calendar_feed import CalendarFeedError, validate_feed_url
from .work_item_links import WorkItemLinksInput


class CalendarInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=1024)
    writable: bool = False
    color: str = Field(default="", max_length=9)

    @field_validator("color")
    @classmethod
    def normalize_color(cls, value):
        value = value.strip()
        if not value:
            return ""
        if not re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", value):
            raise ValueError("Die Kalenderfarbe muss als #RRGGBB angegeben werden.")
        return value[:7].lower()

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        try:
            parsed = validate_feed_url(value.strip(), allow_custom_port=True)
            if parsed.query:
                raise CalendarFeedError("Die CalDAV-Kalenderadresse darf keine Suchparameter enthalten.")
        except ValueError as error:
            raise ValueError(str(error)) from error
        return value.strip().rstrip("/") + "/"

    @field_validator("name", "username")
    @classmethod
    def trim(cls, value):
        if any(character in value for character in "\r\n"):
            raise ValueError("Zeilenumbrüche sind nicht erlaubt.")
        return value.strip()

    @model_validator(mode="after")
    def validate_credentials(self):
        if not self.name:
            raise ValueError("Bitte eine Kalenderbezeichnung angeben.")
        if ":" in self.username:
            raise ValueError("Der Benutzername darf keinen Doppelpunkt enthalten.")
        return self


class ConfigurationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inherit: bool = False
    calendars: list[CalendarInput] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_calendars(self):
        if len({calendar.id for calendar in self.calendars}) != len(self.calendars):
            raise ValueError("Doppelte Kalenderkennung.")
        if len({calendar.url for calendar in self.calendars}) != len(self.calendars):
            raise ValueError("Ein Kalender darf nur einmal angebunden werden.")
        if self.inherit and self.calendars:
            raise ValueError("Bei Übernahme der Admin-Konfiguration keine eigenen Kalender angeben.")
        return self


class AppointmentLinkInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=2048)
    calendar_id: str = Field(min_length=1, max_length=64)


class AppointmentActivityInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    event_key: str = Field(min_length=1, max_length=2048)
    calendar_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str = Field(min_length=1, max_length=240)
    start: str
    end: str
    description: str = Field(default="", max_length=20000)
