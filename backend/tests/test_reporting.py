from io import BytesIO
import json
import zipfile
from xml.sax.saxutils import escape

import pytest
from openpyxl import load_workbook

from app import main
from app.reporting import register
from test_multiweg import multiweg


# Allows focused tests before main's integration is applied.
register(main)
main.AREAS.update({"warranties", "reports"})


def report(area="warranties", columns=None, **filters):
    return {"title": "Gewährleistungen – Übersicht", "sections": [{
        "area": area, "columns": columns or ["title", "status", "end_date"], **filters,
    }]}


def warranty(client, headers, **values):
    response = client.post("/api/warranties", headers=headers, json={
        "title": "Dachprüfung", "object_name": "Haus Ä", "start_date": "2026-01-01",
        "end_date": "2027-01-01", **values,
    })
    assert response.status_code == 201, response.text
    return response.json()


def rows(response, sheet=0):
    assert response.status_code == 200, response.text
    workbook = load_workbook(BytesIO(response.content))
    return list(workbook.worksheets[sheet].values), workbook


def minimal_docx(text="{title}"):
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""")
        archive.writestr("_rels/.rels", """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""")
        archive.writestr("word/document.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p><w:sectPr/></w:body></w:document>""")
    return output.getvalue()


def test_unit_reports_include_all_contacts_and_respect_rental_status(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    ids = {}
    for kind in ("owners", "tenants"):
        ids[kind] = []
        for index in range(2):
            response = client.post("/api/contacts", headers=scope, json={
                "kind": kind, "vcard": f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:report-{kind}-{index}\r\nFN:{kind} {index}\r\nEMAIL:{kind}-{index}@example.test\r\nEND:VCARD\r\n",
            })
            assert response.status_code == 201, response.text
            ids[kind].append(response.json()["id"])
    body = {"number": "A", "rented": True, "owner_contact_ids": ids["owners"], "tenant_contact_ids": ids["tenants"]}
    for data in (body, {**body, "number": "B", "rented": False}, {"number": "C", "rented": True}):
        assert client.post("/api/units", headers=scope, json=data).status_code == 201
    draft = report("units", ["number", "owner_name", "tenant_name", "owner_email", "tenant_email"], sort_by="number")
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    assert data[3:] == [
        ("A", "owners 0; owners 1", "tenants 0; tenants 1", "owners-0@example.test; owners-1@example.test", "tenants-0@example.test; tenants-1@example.test"),
        ("B", "owners 0; owners 1", "-", "owners-0@example.test; owners-1@example.test", None),
        ("C", None, "unbekannt", None, None),
    ]
    draft["sections"][0]["search"] = "owners 1"
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    assert [row[0] for row in data[3:]] == ["A", "B"]
    template = minimal_docx("{#units}{number} Eigentümer:{owner_name} Mieter:{tenant_name} {/units}")
    uploaded = client.post("/api/reports/docx-templates", headers=scope, data={"title": "Mehrfachkontakte"},
                           files={"file": ("contacts.docx", template, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert uploaded.status_code == 201, uploaded.text
    exported = client.post(f"/api/reports/export?format=docx&docx_template_id={uploaded.json()['id']}", headers=scope, json=draft)
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        text = archive.read("word/document.xml").decode()
    assert "owners 0; owners 1" in text and "tenants 0; tenants 1" in text
    assert "B Eigentümer:owners 0; owners 1 Mieter:-" in text


def test_docx_templates_upload_scope_generate_and_delete(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    uploaded = client.post("/api/reports/docx-templates", headers=first, data={"title": "Meine Vorlage"},
                          files={"file": ("bericht.docx", minimal_docx(),
                                          "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert uploaded.status_code == 201, uploaded.text
    template = uploaded.json()
    assert template["title"] == "Meine Vorlage"
    assert [entry["id"] for entry in client.get("/api/reports/docx-templates", headers=first).json()] == [template["id"]]
    assert client.get("/api/reports/docx-templates", headers=second).json() == []
    generated = client.post(f"/api/reports/export?format=docx&docx_template_id={template['id']}",
                            headers=first, json=report())
    assert generated.status_code == 200, generated.text
    assert generated.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    with zipfile.ZipFile(BytesIO(generated.content)) as archive:
        document = archive.read("word/document.xml").decode()
    assert "Gewährleistungen – Übersicht" in document
    assert client.delete(f"/api/reports/docx-templates/{template['id']}", headers=second).status_code == 404
    assert client.delete(f"/api/reports/docx-templates/{template['id']}", headers=first).status_code == 204
    invalid = client.post("/api/reports/docx-templates", headers=first, data={"title": "Falsch"},
                          files={"file": ("falsch.docx", b"not a zip", "application/octet-stream")})
    assert invalid.status_code == 415


def test_unit_report_variables_render_selected_fields_and_community_totals(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    community = client.get("/api/settings", headers=scope).json()["community"]
    details = {key: value for key, value in community.items() if key != "id"}
    details.update(total_ownership_share=10000, total_usable_area=1234.5, total_land_area=6789)
    assert client.put("/api/settings/community", headers=scope, json=details).status_code == 200
    client.post("/api/units", headers=scope, json={
        "number": "A-01", "ownership_share": 125.5, "square_meters": 78.25, "cellar": "K-01",
        "owner_name": "Erika Beispiel", "owner_address": "Teststraße 1", "notes": "Nicht ausgewählt",
    })
    catalog = client.get("/api/reports/catalog", headers=scope).json()
    draft = catalog["unit_reports"][0]
    draft["sections"][0]["columns"] += ["owner_address", "cellar"]
    template = minimal_docx(
        "{title} {#weg}{name} MEAT:{total_ownership_share} NF:{total_usable_area} GF:{total_land_area}{/weg} "
        "{#units}Einheit:{number} MEAT:{ownership_share} QM:{square_meters} Eigentümer:{owner_name} "
        "Adresse:{owner_address} Keller:{cellar}{/units} "
        "{#sections}{label}{#rows}{#cells}{value} {/cells}{/rows}{/sections}"
    )
    uploaded = client.post("/api/reports/docx-templates", headers=scope, data={"title": "Einheiten-Druckvorlage"},
                           files={"file": ("einheiten.docx", template, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert uploaded.status_code == 201, uploaded.text
    generated = client.post(f"/api/reports/export?format=docx&docx_template_id={uploaded.json()['id']}",
                            headers=scope, json=draft)
    assert generated.status_code == 200, generated.text
    with zipfile.ZipFile(BytesIO(generated.content)) as archive:
        text = archive.read("word/document.xml").decode()
    for value in ("A-01", "125.5000", "78.25", "Erika Beispiel", "Teststraße 1", "K-01", "10000", "1234.5", "6789"):
        assert value in text
    assert "Nicht ausgewählt" not in text
    assert "reminders" not in {variable["key"] for variable in catalog["variables"]}


def test_fractional_meat_is_sorted_by_ratio_and_preserved_in_all_reports(multiweg):
    from pypdf import PdfReader

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    for number, share in (("A", "16,3/1000"), ("B", "8/100"), ("C", 125.5)):
        response = client.post("/api/units", headers=scope, json={
            "number": number, "ownership_share": share, "location": "Haus A", "rented": True,
        })
        assert response.status_code == 201, response.text
    draft = report("units", ["number", "ownership_share", "location", "rented"], sort_by="ownership_share")
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    assert [row[0] for row in data[3:]] == ["A", "B", "C"]
    assert [row[1] for row in data[3:]] == ["16,3/1000", "8/100", "125.5000"]
    pdf = client.post("/api/reports/export?format=pdf", headers=scope, json=draft)
    assert pdf.status_code == 200, pdf.text
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    assert "16,3/1000" in text and "8/100" in text
    template = minimal_docx("{#units}{number} MEAT:{ownership_share} Lage:{location} {/units}")
    uploaded = client.post("/api/reports/docx-templates", headers=scope, data={"title": "MEAT-Brüche"},
                           files={"file": ("fractions.docx", template, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert uploaded.status_code == 201, uploaded.text
    generated = client.post(f"/api/reports/export?format=docx&docx_template_id={uploaded.json()['id']}",
                            headers=scope, json=draft)
    assert generated.status_code == 200, generated.text
    with zipfile.ZipFile(BytesIO(generated.content)) as archive:
        text = archive.read("word/document.xml").decode()
    assert "A MEAT:16,3/1000" in text and "B MEAT:8/100" in text
    assert text.index("A MEAT:") < text.index("B MEAT:") < text.index("C MEAT:")
    draft["sections"][0]["search"] = "16,3/1000"
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    assert [row[0] for row in data[3:]] == ["A"]


def set_rights(rights):
    permissions = main.default_permissions()
    for area, changes in rights.items():
        permissions["board"][area].update(changes)
    with main.SessionLocal() as db:
        setting = db.get(main.AppSetting, "permissions")
        before = setting.value if setting else None
        if setting:
            setting.value = json.dumps(permissions)
        else:
            db.add(main.AppSetting(key="permissions", value=json.dumps(permissions)))
        db.commit()
    return before


def restore_rights(before):
    with main.SessionLocal() as db:
        setting = db.get(main.AppSetting, "permissions")
        if before is None:
            if setting:
                db.delete(setting)
        else:
            setting.value = before
        db.commit()


def test_meter_report_orders_previous_values_across_dst(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    meter = client.post("/api/meters", headers=scope, json={
        "name": "Zeitstrom", "meter_number": "DST", "meter_type": "Strom", "unit": "kWh",
        "installation_location": "Heizungskeller",
    }).json()
    url = f"/api/meters/{meter['id']}/readings"
    for clock, fold, value in (("02:50", 0, "100"), ("02:10", 1, "120")):
        assert client.post(url, headers=scope, data={"reading_date": "2026-10-25",
            "reading_time": clock, "reading_fold": str(fold), "value": value}).status_code == 201
    draft = client.get("/api/reports/catalog", headers=scope).json()["meter_reports"][0]
    columns = {key: index for index, key in enumerate(draft["sections"][0]["columns"])}
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    latest = next(row for row in data[3:] if row[columns["value"]] == "120.000")
    assert latest[columns["previous_value"]] == "100.000"
    assert latest[columns["difference"]] == "20.000"
    assert latest[columns["reading_offset"]] == "+0100"
    assert data[4][columns["reading_offset"]] == "+0200"
    assert data[3][columns["value"]] == "120.000"


def test_meter_report_includes_rollover_consumption(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    meter = client.post("/api/meters", headers=scope, json={
        "name": "Überlauf", "meter_number": "ROL", "meter_type": "Strom", "unit": "kWh",
        "installation_location": "Heizungskeller",
    }).json()
    url = f"/api/meters/{meter['id']}/readings"
    assert client.post(url, headers=scope, data={"reading_date": "2026-01-01", "value": "99990"}).status_code == 201
    assert client.post(url, headers=scope, data={
        "reading_date": "2026-01-02", "value": "5", "rollover_modulus": "100000",
    }).status_code == 201
    draft = client.get("/api/reports/catalog", headers=scope).json()["meter_reports"][0]
    columns = {key: index for index, key in enumerate(draft["sections"][0]["columns"])}
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=scope, json=draft))
    rollover = next(row for row in data[3:] if row[columns["value"]] == "5.000")
    assert rollover[columns["difference"]] == "15.000"
    assert rollover[columns["rollover_modulus"]] == "100000.000"


def test_meter_reading_reports_exports_filters_and_permissions(multiweg):
    from pypdf import PdfReader

    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    for scope, name in ((first, "Hausstrom"), (second, "Andere WEG")):
        created = client.post("/api/meters", headers=scope, json={
            "name": name, "meter_number": "ST-1", "meter_type": "Strom", "unit": "kWh",
            "installation_location": "Heizungskeller",
        })
        assert created.status_code == 201, created.text
        meter_id = created.json()["id"]
        for day, value in (("2026-01-01", "100"), ("2026-02-01", "125.5")):
            response = client.post(f"/api/meters/{meter_id}/readings", headers=scope,
                                   data={"reading_date": day, "value": value})
            assert response.status_code == 201, response.text
        if scope == first:
            replaced = client.post(f"/api/meters/{meter_id}/replace", headers=scope, json={
                "new_meter_number": "ST-2", "replacement_date": "2026-03-01",
                "old_end_value": "130", "new_start_value": "0",
            })
            assert replaced.status_code == 201, replaced.text

    catalog = client.get("/api/reports/catalog", headers=first).json()
    draft = catalog["meter_reports"][0]
    assert draft["sections"][0]["area"] == "meters"
    assert {column["key"] for area in catalog["areas"] if area["area"] == "meters"
            for column in area["columns"]} == set(draft["sections"][0]["columns"])
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=draft))
    columns = {key: index for index, key in enumerate(draft["sections"][0]["columns"])}
    assert len(data[3:]) == 4
    assert all(row[0] == "Hausstrom" for row in data[3:])
    assert {row[columns["meter_number"]] for row in data[3:]} == {"ST-1", "ST-2"}
    replacement_row = next(row for row in data[3:] if row[columns["meter_number"]] == "ST-2")
    assert replacement_row[columns["previous_value"]] is None
    assert replacement_row[columns["difference"]] is None
    first_reading = next(row for row in data[3:] if row[columns["reading_date"]].strftime("%Y-%m-%d") == "2026-01-01")
    assert first_reading[columns["previous_value"]] is None
    assert first_reading[columns["difference"]] is None
    second_reading = next(row for row in data[3:] if row[columns["reading_date"]].strftime("%Y-%m-%d") == "2026-02-01")
    assert [second_reading[columns[key]] for key in ("value", "previous_value", "difference")] == [
        "125.500", "100.000", "25.500"]

    section = draft["sections"][0]
    section.update(date_from="2026-02-01", date_to="2026-02-01", search="ST-1")
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=draft))
    assert len(data[3:]) == 1 and data[3][columns["difference"]] == "25.500"
    pdf = client.post("/api/reports/export?format=pdf", headers=first, json=draft)
    assert pdf.status_code == 200, pdf.text
    assert "Hausstrom" in "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)

    docx = minimal_docx("{#meters}{name} {meter_number} {reading_date} {value} {unit} {previous_value} {difference}{/meters}")
    uploaded = client.post("/api/reports/docx-templates", headers=first, data={"title": "Zähler"},
                           files={"file": ("meter.docx", docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert uploaded.status_code == 201, uploaded.text
    generated = client.post(f"/api/reports/export?format=docx&docx_template_id={uploaded.json()['id']}",
                            headers=first, json=draft)
    assert generated.status_code == 200, generated.text
    with zipfile.ZipFile(BytesIO(generated.content)) as archive:
        text = archive.read("word/document.xml").decode()
    assert "Hausstrom ST-1 01.02.2026 125.500 kWh 100.000 25.500" in text
    assert "Andere WEG" not in text and "ST-2" not in text
    section["columns"].remove("difference")
    generated = client.post(f"/api/reports/export?format=docx&docx_template_id={uploaded.json()['id']}",
                            headers=first, json=draft)
    assert generated.status_code == 200, generated.text
    with zipfile.ZipFile(BytesIO(generated.content)) as archive:
        assert "100.000 25.500" not in archive.read("word/document.xml").decode()

    board_scope = {**board, "X-Community-ID": str(communities[0])}
    before = set_rights({"meters": {"view": False}})
    try:
        catalog = client.get("/api/reports/catalog", headers=board_scope).json()
        assert "meters" not in [area["area"] for area in catalog["areas"]]
        assert catalog["meter_reports"] == []
        assert client.post("/api/reports/export?format=xlsx", headers=board_scope, json=draft).status_code == 403
    finally:
        restore_rights(before)


def test_meeting_report_exports_all_information_for_selected_meeting(multiweg):
    from pypdf import PdfReader

    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    for headers, title, meeting, status in (
        (first, "Dachsanierung", "2026-12-01", "Geplant"),
        (first, "Verworfener Vorschlag", "2026-12-01", "Verworfen"),
        (first, "Anderer Termin", "2026-12-02", "Geplant"),
        (first, "Noch ohne Termin", None, "Zurückgestellt"),
        (second, "Fremde WEG", "2026-12-01", "Geplant"),
    ):
        response = client.post("/api/agenda", headers=headers, json={
            "title": title, "meeting_date": meeting, "status": status,
            "description": "Vollständige Beschreibung\nZweite Zeile",
            "notes": "Mit der Verwaltung diskutieren <offen> & klären",
            "dated_notes": [{"date": "2026-11-20", "text": "Unterlagen vorab anfordern."}],
        })
        assert response.status_code == 201, response.text
    preset = client.get("/api/reports/catalog", headers=first).json()["agenda_reports"][0]
    preset["sections"][0]["meeting_date"] = "2026-12-01"
    # A complete meeting report cannot accidentally omit information through column selection.
    preset["sections"][0]["columns"] = ["title"]
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=preset))
    assert data[2] == ("Tagesordnungspunkt", "Beschreibung", "Geplante Versammlung", "Status",
                       "Ergebnis / Notizen", "Datierte Notizen", "Erstellt")
    assert [row[0] for row in data[3:]] == ["Dachsanierung", "Verworfener Vorschlag"]
    assert data[3][1] == "Vollständige Beschreibung\nZweite Zeile"
    assert data[3][4] == "Mit der Verwaltung diskutieren <offen> & klären"
    assert data[3][5] == "2026-11-20 – Unterlagen vorab anfordern."
    assert data[3][6] is not None
    pdf = client.post("/api/reports/export?format=pdf", headers=first, json=preset)
    assert pdf.status_code == 200, pdf.text
    pages = PdfReader(BytesIO(pdf.content)).pages
    text = "\n".join(page.extract_text() for page in pages)
    for value in ("Versammlung am 01.12.2026", "Dachsanierung", "Verworfener Vorschlag",
                  "Zweite Zeile", "<offen> & klären", "2026-11-20 – Unterlagen vorab anfordern.", "Erstellt"):
        assert value in text
    for value in ("Anderer Termin", "Fremde WEG", "Noch ohne Termin"):
        assert value not in text
    assert all(len(page.images) for page in pages)
    saved = client.post("/api/reports/templates", headers=first, json=preset)
    assert saved.status_code == 201, saved.text
    assert saved.json()["sections"][0]["meeting_date"] == "2026-12-01"
    preset["sections"][0]["meeting_date"] = None
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=preset))
    assert [row[0] for row in data[3:]] == ["Noch ohne Termin"]
    preset["sections"][0]["meeting_date"] = "2030-01-01"
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=preset))
    assert len(data) == 3
    preset["sections"][0]["status"] = "Geplant"
    assert client.post("/api/reports/export", headers=first, json=preset).status_code == 422
    before = set_rights({"agenda": {"view": False}})
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    try:
        assert client.get("/api/reports/catalog", headers=board_scope).json()["agenda_reports"] == []
        assert client.post(f"/api/reports/templates/{saved.json()['id']}/export", headers=board_scope).status_code == 403
    finally:
        restore_rights(before)


def test_warranty_crud_links_supplier_and_community_isolation(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    document = client.post("/api/documents", headers=first, params={"name": "Garantie", "category": "Allgemein"},
                           files={"file": ("garantie.pdf", b"%PDF-guarantee", "application/pdf")}).json()
    contractor = client.post("/api/contractors", headers=first, json={"name": "Dachfirma", "trade": "Dachdecker"}).json()
    record = warranty(client, first, contractor_id=contractor["id"], document_ids=[document["id"]])
    assert record["supplier"] == "Dachfirma"
    assert record["document_ids"] == [document["id"]]
    assert client.get("/api/warranties", headers=second).json() == []
    assert client.get(f"/api/warranties/{record['id']}", headers=second).status_code == 404
    body = {"title": "Nachbesserung", "status": "Gemeldet"}
    assert client.patch(f"/api/warranties/{record['id']}", headers=second, json=body).status_code == 404
    changed = client.patch(f"/api/warranties/{record['id']}", headers=first, json={**body, "contractor_id": contractor["id"]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["document_ids"] == [document["id"]]
    assert changed.json()["contractor_id"] == contractor["id"]
    assert client.post("/api/warranties", headers=second, json={"title": "Fremd", "contractor_id": contractor["id"]}).status_code == 400
    assert client.post("/api/warranties", headers=second, json={"title": "Fremd", "document_ids": [document["id"]]}).status_code == 400
    assert client.post("/api/warranties", headers=first, json={"title": "Falsch", "start_date": "2027-01-01", "end_date": "2026-01-01"}).status_code == 422
    assert client.post("/api/warranties", headers=first, json={"title": "Falsch", "status": "beliebig"}).status_code == 422
    assert client.delete(f"/api/warranties/{record['id']}", headers={**board, "X-Community-ID": str(communities[0])}).status_code == 403
    assert client.delete(f"/api/warranties/{record['id']}", headers=first).status_code == 204
    assert client.get(f"/api/warranties/{record['id']}", headers=first).status_code == 404


def test_report_filters_sorting_dates_euros_and_excel_literal_cells(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    warranty(client, first, title="=HYPERLINK(\"https://example.com\")", notes="<script>Änderung & Öl</script>", status="Gemeldet")
    warranty(client, first, title="Andere", status="Offen")
    warranty(client, first, title="Später", status="Gemeldet", end_date="2028-01-01")
    warranty(client, second, title="Fremde WEG", status="Gemeldet")
    payload = report(columns=["title", "notes", "end_date"], status="Gemeldet", search="änderung",
                     date_field="end_date", date_from="2027-01-01", date_to="2027-01-01", sort_by="title", descending=True)
    data, workbook = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=payload))
    assert len(data) == 4
    assert data[3][0].startswith("=HYPERLINK")
    assert workbook.active["A4"].data_type == "s"
    assert workbook.active["A4"].hyperlink is None
    assert data[3][1] == "<script>Änderung & Öl</script>"
    assert data[3][2].strftime("%Y-%m-%d") == "2027-01-01"
    client.post("/api/offers", headers=first, json={"subject": "+SUM(A1)", "supplier": "@Firma", "amount": 12345})
    data, workbook = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=report("offers", ["subject", "supplier", "amount"])))
    assert data[3] == ("+SUM(A1)", "@Firma", 123.45)
    assert workbook.active["A4"].data_type == workbook.active["B4"].data_type == "s"
    assert "€" in workbook.active["C4"].number_format


def test_templates_and_generation_recheck_permissions_and_scope(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    created = client.post("/api/reports/templates", headers=first, json=report())
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]
    path = f"/api/reports/templates/{template_id}"
    assert client.get("/api/reports/templates", headers=second).json() == []
    assert client.get(path, headers=second).status_code == 404
    assert client.patch(path, headers=second, json=report()).status_code == 404
    assert client.post(f"{path}/export?format=xlsx", headers=second).status_code == 404
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    before = set_rights({"warranties": {"view": False, "create": False, "edit": False}})
    try:
        catalog = client.get("/api/reports/catalog", headers=board_scope).json()
        assert "warranties" not in [area["area"] for area in catalog["areas"]]
        assert client.get("/api/reports/templates", headers=board_scope).json() == []
        assert client.get(path, headers=board_scope).status_code == 403
        assert client.post(f"{path}/export?format=xlsx", headers=board_scope).status_code == 403
        assert client.post("/api/reports/export?format=xlsx", headers=board_scope, json=report()).status_code == 403
        assert client.post("/api/reports/templates", headers=board_scope, json=report()).status_code == 403
    finally:
        restore_rights(before)
    before = set_rights({"reports": {"view": False, "create": False, "edit": False}})
    try:
        assert client.get("/api/reports/catalog", headers=board_scope).status_code == 403
        assert client.post("/api/reports/export?format=pdf", headers=board_scope, json=report()).status_code == 403
    finally:
        restore_rights(before)
    changed = client.patch(path, headers=first, json=report(columns=["title"]))
    assert changed.status_code == 200
    assert changed.json()["sections"][0]["columns"] == ["title"]
    assert client.delete(path, headers=first).status_code == 204


def test_warranty_edit_preserves_existing_links_without_related_area_access(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    contractor = client.post("/api/contractors", headers=first, json={"name": "Firma", "trade": "Heizung"}).json()
    document = client.post("/api/documents", headers=first, params={"name": "Garantie", "category": "Allgemein"},
                           files={"file": ("garantie.pdf", b"%PDF-guarantee", "application/pdf")}).json()
    record = warranty(client, first, contractor_id=contractor["id"], document_ids=[document["id"]])
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    before = set_rights({
        "contractors": {"view": False, "create": False, "edit": False},
        "documents": {"view": False, "create": False, "edit": False},
    })
    try:
        response = client.patch(f"/api/warranties/{record['id']}", headers=board_scope, json={
            "title": "Gemeldeter Schaden", "contractor_id": contractor["id"], "status": "Gemeldet",
        })
        assert response.status_code == 200, response.text
        assert response.json()["document_ids"] == [document["id"]]
        assert response.json()["contractor_id"] == contractor["id"]
        assert client.post("/api/warranties", headers=board_scope, json={
            "title": "Neue Verknüpfung", "contractor_id": contractor["id"],
        }).status_code == 403
        assert client.patch(f"/api/warranties/{record['id']}", headers=board_scope, json={
            "title": "Keine Freigabe", "document_ids": [],
        }).status_code == 403
    finally:
        restore_rights(before)


def test_report_sorting_and_literal_search_filters(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    warranty(client, first, title="A 100%_")
    warranty(client, first, title="Z 100%_")
    warranty(client, first, title="Andere 100xy")
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=report(
        columns=["title"], search="100%_", sort_by="title", descending=True,
    )))
    assert [row[0] for row in data[3:]] == ["Z 100%_", "A 100%_"]


@pytest.mark.parametrize("section", [
    {"area": "users", "columns": ["password_hash"]},
    {"area": "documents", "columns": ["filename"]},
    {"area": "warranties", "columns": ["title", "title"]},
    {"area": "warranties", "columns": ["__dict__"]},
    {"area": "warranties", "columns": ["title"], "sort_by": "community_id"},
    {"area": "warranties", "columns": ["title"], "date_field": "supplier"},
    {"area": "warranties", "columns": ["title"], "date_from": "2026-01-01"},
    {"area": "warranties", "columns": ["title"], "date_field": "end_date", "date_from": "2027-01-01", "date_to": "2026-01-01"},
])
def test_reports_reject_nonallowlisted_fields_and_invalid_filters(multiweg, section):
    client, _, scopes, _, _, _ = multiweg
    payload = {"title": "Test", "sections": [section]}
    assert client.post("/api/reports/templates", headers=scopes[0], json=payload).status_code == 422
    assert client.post("/api/reports/export?format=xlsx", headers=scopes[0], json=payload).status_code == 422


def test_pdf_unicode_pagination_markup_and_report_limits(multiweg, monkeypatch):
    from app import reporting

    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    for index in range(3):
        warranty(client, first, title=f"Gewährleistung ÄÖÜß {index}", notes="<b>Keine HTML-Formatierung</b> Öl & Wärme\n" * 120)
    response = client.post("/api/reports/export?format=pdf", headers=first, json=report(columns=["title", "notes"]))
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF")
    assert b"/FontFile2" in response.content  # Embedded Unicode-capable TTF, not lossy Helvetica.
    assert response.content.count(b"/Type /Page\n") > 1
    from pypdf import PdfReader
    pages = PdfReader(BytesIO(response.content)).pages
    for page in pages:
        images = [item.get_object() for item in page["/Resources"]["/XObject"].values()
                  if item.get_object().get("/Subtype") == "/Image"]
        assert any(image["/Width"] == 1536 and image["/Height"] == 1024 for image in images)
    assert response.headers["cache-control"] == "no-store"
    assert "attachment" in response.headers["content-disposition"]
    monkeypatch.setattr(reporting, "MAX_ROWS", 2)
    response = client.post("/api/reports/export?format=xlsx", headers=first, json=report())
    assert response.status_code == 422
    assert "Filter" in response.json()["detail"]


def test_default_report_includes_projects_and_warranties_and_no_private_metadata(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    warranty(client, first)
    client.post("/api/projects", headers=first, json={
        "title": "Sanierung", "tasks": [{"id": "eins", "title": "Planung", "assignee": "Beirat", "done": True}],
    })
    catalog = client.get("/api/reports/catalog", headers=first).json()
    assert {"projects", "warranties"}.issubset({section["area"] for section in catalog["default"]["sections"]})
    response = client.post("/api/reports/export?format=xlsx", headers=first, json=catalog["default"])
    data, workbook = rows(response)
    assert "Projekte" in workbook.sheetnames
    assert "Gewährleistungen" in workbook.sheetnames
    assert "Erledigt: Planung" in workbook["Projekte"]["I4"].value
    assert not {"filename", "password_hash", "community_id", "uploaded_by"}.intersection(
        column["key"] for area in catalog["areas"] for column in area["columns"])


def test_project_reports_filter_scope_summarize_and_persist_templates(multiweg):
    from pypdf import PdfReader

    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    projects = []
    for headers, title, status in (
        (first, "Laufendes Projekt", "In Umsetzung"),
        (first, "Abgeschlossenes Projekt", "Abgeschlossen"),
        (second, "Fremdes Projekt", "Abgeschlossen"),
    ):
        response = client.post("/api/projects", headers=headers, json={
            "title": title, "status": status, "description": "Projektbeschreibung",
            "assignee": "Beirat", "start_date": "2026-01-01", "end_date": "2026-12-31",
            "tasks": [
                {"id": "done", "title": "Planung", "done": True, "due_date": "2000-01-01"},
                {"id": "late", "title": "Ausführung", "done": False, "due_date": "2000-01-01"},
                {"id": "open", "title": "Abnahme", "done": False},
            ],
            "milestones": [{"id": "milestone", "title": "Freigabe", "done": True}],
        })
        assert response.status_code == 201, response.text
        projects.append(response.json())
    presets = client.get("/api/reports/catalog", headers=first).json()["project_reports"]
    for preset, expected in zip(presets, [
        ["Laufendes Projekt"], ["Abgeschlossenes Projekt"], ["Abgeschlossenes Projekt", "Laufendes Projekt"],
    ]):
        data, workbook = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=preset))
        assert [row[0] for row in data[3:]] == expected
        headers = data[2]
        for row in data[3:]:
            assert row[headers.index("Aufgabenfortschritt")] == "1 / 3 erledigt; 2 offen; 1 überfällig"
            assert row[headers.index("Meilensteinfortschritt")] == "1 / 1 erledigt; 0 offen; 0 überfällig"
            assert row[headers.index("Berichtsart")] == ("Abschlussbericht" if row[0].startswith("Abgeschlossen") else "Statusbericht")
            assert "Offen: Ausführung" in row[headers.index("Aufgaben")]
        response = client.post("/api/reports/export?format=pdf", headers=first, json=preset)
        assert response.status_code == 200, response.text
        text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
        assert "Aufgabenfortschritt" in text
        assert all(title in text for title in expected)
        assert "Fremdes Projekt" not in text
    combined = presets[2]
    combined["sections"][0]["project_id"] = projects[0]["id"]
    saved = client.post("/api/reports/templates", headers=first, json=combined)
    assert saved.status_code == 201, saved.text
    assert saved.json()["sections"][0]["project_id"] == projects[0]["id"]
    data, _ = rows(client.post(f"/api/reports/templates/{saved.json()['id']}/export?format=xlsx", headers=first))
    assert [row[0] for row in data[3:]] == ["Laufendes Projekt"]
    combined["sections"][0]["project_id"] = projects[2]["id"]
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=combined))
    assert len(data) == 3
    combined["sections"][0]["project_id"] = projects[1]["id"]
    combined["sections"][0]["project_report"] = "status"
    data, _ = rows(client.post("/api/reports/export?format=xlsx", headers=first, json=combined))
    assert len(data) == 3


def test_project_reports_respect_permissions_and_validate_options(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    preset = client.get("/api/reports/catalog", headers=first).json()["project_reports"][2]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    before = set_rights({"projects": {"view": False, "create": False, "edit": False}})
    try:
        assert client.get("/api/reports/catalog", headers=board_scope).json()["project_reports"] == []
        assert client.post("/api/reports/export?format=xlsx", headers=board_scope, json=preset).status_code == 403
    finally:
        restore_rights(before)
    for filters in ({"project_report": "status"}, {"project_id": 1}):
        assert client.post("/api/reports/export?format=xlsx", headers=first, json=report(**filters)).status_code == 422
    for filters in ({"project_report": "invalid"}, {"project_id": 0}):
        assert client.post("/api/reports/export?format=xlsx", headers=first, json=report("projects", ["title"], **filters)).status_code == 422
