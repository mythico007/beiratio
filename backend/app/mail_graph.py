"""Microsoft Graph inbox access, split out of messaging.py."""

from __future__ import annotations

import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from .mail_fetch import MailError


def _graph_token(m, db):
    from . import mail_config
    credentials = mail_config._mail_config(m, db, reveal_secrets=True)
    tenant = credentials["graph_tenant_id"]
    client_id = credentials["graph_client_id"]
    secret = credentials["graph_client_secret"]
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", tenant) or not client_id or not secret:
        raise MailError("Für den Posteingang Microsoft-Graph-Zugangsdaten mit Mail.Read-Berechtigung konfigurieren.")
    data = urlencode({
        "client_id": client_id, "client_secret": secret,
        "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials",
    }).encode()
    request = Request(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data=data)
    try:
        with urlopen(request, timeout=20) as response:
            token = json.load(response).get("access_token")
    except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
        raise MailError("Microsoft-Graph-Anmeldung für den Posteingang fehlgeschlagen.") from error
    if not token:
        raise MailError("Microsoft Graph hat kein Zugriffstoken für den Posteingang geliefert.")
    return token


def _graph_json(token, url):
    if urlparse(url).hostname != "graph.microsoft.com" or urlparse(url).scheme != "https":
        raise MailError("Microsoft Graph hat einen ungültigen Folgelink geliefert.")
    request = Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"',
    })
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
        raise MailError("E-Mails konnten nicht aus Microsoft Graph gelesen werden.") from error


def _graph_messages(token, mailbox, folder, since):
    query = urlencode({
        "$filter": f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "$select": "id,internetMessageId,subject,from,sender,replyTo,receivedDateTime,body,hasAttachments",
        "$orderby": "receivedDateTime asc",
        "$top": "50",
    })
    url = (f"https://graph.microsoft.com/v1.0/users/{quote(mailbox, safe='')}/mailFolders/"
           f"{quote(folder, safe='')}/messages?{query}")
    while url:
        page = _graph_json(token, url)
        for message in page.get("value", []):
            if isinstance(message, dict) and "@removed" not in message:
                yield message
        next_url = page.get("@odata.nextLink")
        url = next_url if isinstance(next_url, str) else ""


def _graph_attachments(token, mailbox, message_id):
    query = urlencode({"$select": "name,contentType,size,isInline,contentBytes"})
    url = (f"https://graph.microsoft.com/v1.0/users/{quote(mailbox, safe='')}/messages/"
           f"{quote(message_id, safe='')}/attachments?{query}")
    while url:
        page = _graph_json(token, url)
        for attachment in page.get("value", []):
            if isinstance(attachment, dict):
                yield attachment
        next_url = page.get("@odata.nextLink")
        url = next_url if isinstance(next_url, str) else ""
