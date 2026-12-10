"""Lossless vCard content lines; unknown properties and parameters are retained."""

import hashlib
import re
import uuid

MAX_CARD_BYTES = 2 * 1024 * 1024


def properties(text):
    if len(text.encode("utf-8")) > MAX_CARD_BYTES or "\x00" in text:
        raise ValueError("Eine vCard darf höchstens 2 MiB umfassen und keine NUL-Zeichen enthalten.")
    lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    if not lines or lines[0].upper() != "BEGIN:VCARD" or lines[-1].upper() != "END:VCARD":
        raise ValueError("Bitte genau eine vollständige vCard angeben.")
    result = []
    for line in lines[1:-1]:
        quoted = False
        separator = None
        for index, character in enumerate(line):
            if character == '"':
                quoted = not quoted
            elif character == ":" and not quoted:
                separator = index
                break
        if separator is None:
            raise ValueError("Ungültige vCard-Feldzeile.")
        header, value = line[:separator], line[separator + 1:]
        identifier, _, parameters = header.partition(";")
        if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)?", identifier):
            raise ValueError("Ungültiger vCard-Feldname.")
        group, name = identifier.rsplit(".", 1) if "." in identifier else ("", identifier)
        if name.upper() in {"BEGIN", "END"}:
            raise ValueError("Bitte genau eine vCard angeben.")
        result.append({"group": group, "name": name.upper(), "parameters": ";" + parameters if parameters else "", "value": value})
    versions = [entry["value"] for entry in result if entry["name"] == "VERSION"]
    if len(versions) != 1 or versions[0] not in {"3.0", "4.0"}:
        raise ValueError("Unterstützt werden vCard 3.0 und 4.0.")
    if len([entry for entry in result if entry["name"] == "UID"]) > 1:
        raise ValueError("Eine vCard darf nur eine UID enthalten.")
    return result


def serialize(entries):
    lines = ["BEGIN:VCARD"]
    for entry in entries:
        identifier = f'{entry["group"]}.' if entry.get("group") else ""
        line = identifier + entry["name"] + entry.get("parameters", "") + ":" + entry["value"]
        if "\r" in line or "\n" in line:
            raise ValueError("Zeilenumbrüche in Feldwerten bitte als \\n kodieren.")
        folded = ""
        length = 0
        for character in line:
            size = len(character.encode("utf-8"))
            if length + size > 75:
                folded += "\r\n "
                length = 1
            folded += character
            length += size
        lines.append(folded)
    lines.append("END:VCARD")
    text = "\r\n".join(lines) + "\r\n"
    properties(text)
    return text


def unescape(value):
    return re.sub(r"\\([nN,;\\])", lambda match: "\n" if match[1].lower() == "n" else match[1], value)


def escape(value):
    return str(value or "").replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def first(text, name):
    return next((unescape(entry["value"]) for entry in properties(text) if entry["name"] == name), "")


def structured(text, name):
    value = next((entry["value"] for entry in properties(text) if entry["name"] == name), "")
    parts = [""]
    escaped = False
    for character in value:
        if character == ";" and not escaped:
            parts.append("")
        else:
            parts[-1] += character
        escaped = character == "\\" and not escaped
    return [unescape(part) for part in parts]


def set_first(text, name, value):
    entries = properties(text)
    entry = next((entry for entry in entries if entry["name"] == name), None)
    if entry is None:
        entries.append({"group": "", "name": name, "parameters": "", "value": escape(value)})
    else:
        entry["value"] = escape(value)
    return serialize(entries)


def normalize(text, uid=None):
    entries = properties(text)
    existing_uid = next((unescape(entry["value"]) for entry in entries if entry["name"] == "UID"), "")
    if uid and existing_uid and existing_uid != uid:
        raise ValueError("Die UID eines bestehenden Kontakts darf nicht geändert werden.")
    if not existing_uid:
        uid_entry = next((entry for entry in entries if entry["name"] == "UID"), None)
        if uid_entry is not None:
            uid_entry["value"] = escape(uid or str(uuid.uuid4()))
        else:
            entries.append({"group": "", "name": "UID", "parameters": "", "value": escape(uid or str(uuid.uuid4()))})
    if not any(entry["name"] == "FN" for entry in entries):
        raise ValueError("Eine vCard benötigt einen Anzeigenamen (FN).")
    return serialize(entries)


def fingerprint(text):
    if not text:
        return ""
    lines = sorted(
        f'{entry["group"]}.{entry["name"]}{entry["parameters"]}:{entry["value"]}'
        for entry in properties(text) if entry["name"] != "REV"
    )
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()
