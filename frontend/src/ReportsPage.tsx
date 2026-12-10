import { useEffect, useState, type FormEvent } from "react";
import { Download, FileBarChart, Plus, Save, Trash2 } from "lucide-react";
import { api, apiResponse, authHeaders, errorMessage, getCommunityId, type Rights } from "./api";
import { ClearableInput } from "./ClearableInput";

type ReportColumn = { key: string; label: string; type: "text" | "date" | "money" | "tasks" | "list" };
type ReportArea = { area: string; label: string; columns: ReportColumn[] };
type Section = {
  area: string; columns: string[]; search?: string; status?: string; date_field?: string;
  date_from?: string | null; date_to?: string | null; sort_by?: string; descending?: boolean;
  project_report?: "" | "status" | "completion" | "combined"; project_id?: number | null;
  agenda_report?: boolean; meeting_date?: string | null;
};
type Draft = { title: string; sections: Section[] };
type Template = Draft & { id: number };
type DocxTemplate = { id: number; title: string; original_filename: string };
type Catalog = { areas: ReportArea[]; max_rows: number; rights: Rights; default: Draft; project_reports: Draft[]; agenda_reports: Draft[]; unit_reports: Draft[]; meter_reports: Draft[]; variables: { key: string; label: string; scope: string }[] };

export function ReportsPage({ onChanged, scopeArea }: { onChanged?: () => void; scopeArea?: "units" } = {}) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [docxTemplates, setDocxTemplates] = useState<DocxTemplate[]>([]);
  const [docxTemplateId, setDocxTemplateId] = useState("");
  const [projects, setProjects] = useState<{ id: number; title: string; status: string }[]>([]);
  const [items, setItems] = useState<{ id: number; title: string; number: string | null }[]>([]);
  const [itemId, setItemId] = useState("");
  const [meetingDates, setMeetingDates] = useState<string[]>([]);
  const [draft, setDraft] = useState<Draft>({ title: "", sections: [] });
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const communityId = getCommunityId();

  useEffect(() => {
    let active = true;
    setLoading(true);
    setCatalog(null);
    setProjects([]);
    setMeetingDates([]);
    setSelected(null);
    setError("");
    setNotice("");
    Promise.all([
      api<Catalog>("/api/reports/catalog"),
      api<Template[]>("/api/reports/templates"),
      api<DocxTemplate[]>("/api/reports/docx-templates"),
    ])
      .then(async ([result, saved, docxSaved]) => {
        if (scopeArea) {
          result = { ...result, areas: result.areas.filter(area => area.area === scopeArea),
            default: result.unit_reports[0], project_reports: [], agenda_reports: [], meter_reports: [] };
          saved = saved.filter(template => template.sections.every(section => section.area === scopeArea));
        }
        const available = result.areas.some((area) => area.area === "projects")
          ? await api<{ id: number; title: string; status: string }[]>("/api/projects") : [];
        const agenda = result.areas.some((area) => area.area === "agenda")
          ? await api<{ meeting_date: string | null }[]>("/api/agenda") : [];
        if (active) {
          setCatalog(result); setTemplates(saved); setDocxTemplates(docxSaved); setDraft(result.default); setProjects(available);
          setMeetingDates([...new Set(agenda.map((item) => item.meeting_date).filter((value): value is string => Boolean(value)))].sort());
        }
        if (result.areas.some(area => area.area === "items")) {
          const records = await api<{ id: number; title: string; number: string | null }[]>("/api/items");
          if (active) setItems(records);
        }
      }).catch((failure) => { if (active) setError(errorMessage(failure)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [communityId, scopeArea]);

  function changeSection(area: string, patch: Partial<Section>) {
    setDraft((current) => ({ ...current, sections: current.sections.map((section) =>
      section.area === area ? { ...section, ...patch } : section) }));
    setNotice("");
  }

  function chooseTemplate(value: string) {
    const record = templates.find((template) => template.id === Number(value));
    setSelected(record?.id ?? null);
    setDraft(record ? { title: record.title, sections: record.sections } : catalog!.default);
    setError("");
    setNotice("");
  }

  async function save(asNew = false) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const id = asNew ? null : selected;
      const result = await api<Template>(id === null ? "/api/reports/templates" : `/api/reports/templates/${id}`, {
        method: id === null ? "POST" : "PATCH", body: JSON.stringify(draft),
      });
      setTemplates((current) => [...current.filter((template) => template.id !== result.id), result]
        .sort((left, right) => left.title.localeCompare(right.title, "de")));
      setSelected(result.id);
      setDraft({ title: result.title, sections: result.sections });
      setNotice("Berichtsvorlage gespeichert.");
      onChanged?.();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function remove() {
    if (selected === null || !window.confirm("Diese Berichtsvorlage endgültig löschen?")) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api(`/api/reports/templates/${selected}`, { method: "DELETE" });
      setTemplates((current) => current.filter((template) => template.id !== selected));
      setSelected(null);
      setDraft(catalog!.default);
      setNotice("Berichtsvorlage gelöscht.");
      onChanged?.();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function uploadDocxTemplate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api<DocxTemplate>("/api/reports/docx-templates", { method: "POST", body: form });
      setDocxTemplates((current) => [...current, result].sort((left, right) => left.title.localeCompare(right.title, "de")));
      setDocxTemplateId(String(result.id));
      element.reset();
      setNotice("DOCX-Berichtsvorlage hochgeladen.");
      onChanged?.();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function removeDocxTemplate() {
    const id = Number(docxTemplateId);
    const template = docxTemplates.find((entry) => entry.id === id);
    if (!template || !window.confirm(`DOCX-Vorlage „${template.title}“ endgültig löschen?`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api(`/api/reports/docx-templates/${id}`, { method: "DELETE" });
      setDocxTemplates((current) => current.filter((entry) => entry.id !== id));
      setDocxTemplateId("");
      setNotice("DOCX-Berichtsvorlage gelöscht.");
      onChanged?.();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function download(format: "pdf" | "xlsx" | "docx", workItem = "") {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const headers = authHeaders();
      headers.set("Content-Type", "application/json");
      const query = new URLSearchParams({ format });
      if (format === "docx" && docxTemplateId) query.set("docx_template_id", docxTemplateId);
      const response = await apiResponse(workItem ? `/api/reports/items/${workItem}/pdf` : `/api/reports/export?${query}`, workItem
        ? { headers } : { method: "POST", headers, body: JSON.stringify(draft) });
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = workItem ? `vorgang-${workItem}.pdf` : `beiratio-bericht.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(`${format.toUpperCase()} wurde erstellt.`);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  const valid = draft.title.trim() && draft.sections.length > 0 && draft.sections.every((section) => section.columns.length > 0);
  return <div className="collection-page reports-page">
    <div className="page-heading"><div><div className="heading-icon"><FileBarChart size={20} /></div>
      <h1>{scopeArea ? "Einheiten ausdrucken" : "Berichte"}</h1><p>PDF-Ausdrucke, Excel-Auswertungen und vorlagenbasierte DOCX-Ausdrucke erstellen.</p></div></div>
    {error && <div className="form-error" role="alert">{error}</div>}
    {notice && <p role="status">{notice}</p>}
    {catalog?.areas.some(area => area.area === "items") && <section className="settings-panel panel">
      <h2>Vorgangsbericht</h2>
      <p>Vorgang mit verknüpften Ereignisnotizen, Beschlüssen, Firma und Dokumenten sowie Einträgen mit gemeinsamen Dokumenten. Nur leseberechtigte Bereiche werden aufgenommen.</p>
      <label className="form-label">Vorgang auswählen<select aria-label="Vorgang auswählen" value={itemId} disabled={busy} onChange={event => setItemId(event.target.value)}>
        <option value="">Bitte auswählen</option>{items.map(item => <option key={item.id} value={item.id}>{item.number ?? `#${item.id}`} – {item.title}</option>)}
      </select></label>
      <button className="outline-button" disabled={busy || !itemId} onClick={() => void download("pdf", itemId)}><Download size={16} />Vorgangsbericht als PDF herunterladen</button>
    </section>}
    {loading ? <p>Berichtsvorlagen werden geladen …</p> : catalog && <form
      onSubmit={(event) => { event.preventDefault(); void download("pdf"); }}>
      <fieldset disabled={busy} className="settings-panel panel">
        <legend>Bericht zusammenstellen</legend>
        <div className="modal-fields">
          <label className="form-label">Vorlage<select value={selected ?? ""} onChange={(event) => chooseTemplate(event.target.value)}>
            <option value="">WEG-Gesamtbericht / neue Vorlage</option>
            {templates.map((template) => <option key={template.id} value={template.id}>{template.title}</option>)}
          </select></label>
          <label className="form-label">Berichtstitel<input required maxLength={180} value={draft.title}
            onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
        </div>
        <p>Nur Bereiche mit Leseberechtigung stehen zur Auswahl. Maximal {catalog.max_rows.toLocaleString("de-DE")} Einträge pro Bericht.
          Datum und Status beziehen sich jeweils auf den gewählten Bereich. Ohne Filter werden alle Einträge aufgenommen.</p>
        <div className="row-actions">
          {[...catalog.project_reports, ...(catalog.agenda_reports ?? []), ...(catalog.unit_reports ?? []), ...(catalog.meter_reports ?? [])].map((report) => <button key={report.title} type="button" className="outline-button"
            onClick={() => { setSelected(null); setDraft(report); setError(""); setNotice(""); }}>{report.title}</button>)}
          <button type="button" className="outline-button" onClick={() => setDraft({ ...draft, sections: catalog.default.sections })}>Alle Bereiche und Spalten</button>
          <button type="button" className="outline-button" onClick={() => setDraft({ ...draft, sections: [] })}>Auswahl leeren</button>
        </div>
        {catalog.areas.map((area) => {
          const section = draft.sections.find((entry) => entry.area === area.area);
          const dateColumns = area.columns.filter((column) => column.type === "date");
          return <section className="settings-panel" key={area.area}>
            <h2><label className="checkbox-label"><input type="checkbox" checked={Boolean(section)}
              onChange={(event) => setDraft((current) => ({
                ...current, sections: event.target.checked
                  ? [...current.sections, { area: area.area, columns: area.columns.map((column) => column.key) }]
                  : current.sections.filter((entry) => entry.area !== area.area),
              }))} />{area.label}</label></h2>
            {section && <>
              {area.area === "agenda" && <div className="modal-fields">
                <label className="checkbox-label"><input type="checkbox" checked={Boolean(section.agenda_report)}
                  onChange={(event) => changeSection(area.area, {
                    agenda_report: event.target.checked, meeting_date: null,
                    columns: area.columns.map((column) => column.key), search: "", status: "",
                    date_field: "", date_from: null, date_to: null,
                  })} />Vollständiger Bericht für eine Versammlung</label>
                {section.agenda_report && <>
                  <label className="form-label">Versammlung<select value={section.meeting_date ?? ""}
                    onChange={(event) => changeSection(area.area, { meeting_date: event.target.value || null })}>
                    <option value="">Punkte ohne Versammlungsdatum</option>
                    {meetingDates.map((value) => <option key={value} value={value}>{value.split("-").reverse().join(".")}</option>)}
                    {section.meeting_date && !meetingDates.includes(section.meeting_date) &&
                      <option value={section.meeting_date}>{section.meeting_date.split("-").reverse().join(".")} (keine Punkte)</option>}
                  </select></label>
                  <p>Enthält alle Punkte dieses Termins unabhängig vom Status: Tagesordnungspunkt, vollständige Beschreibung,
                    Versammlungsdatum, Status, Ergebnis / Notizen und Erstellungsdatum. PDF zum Ausdrucken und Besprechen mit der Verwaltung.</p>
                </>}
              </div>}
              {area.area === "projects" && <div className="modal-fields">
                <label className="form-label">Projektbericht<select value={section.project_report ?? ""}
                  onChange={(event) => changeSection(area.area, { project_report: event.target.value as Section["project_report"] })}>
                  <option value="">Eigene Spaltenauswahl</option>
                  <option value="status">Statusbericht (nicht abgeschlossen)</option>
                  <option value="completion">Abschlussbericht (abgeschlossen)</option>
                  <option value="combined">Status- und Abschlussbericht (alle)</option>
                </select></label>
                <label className="form-label">Projekt<select value={section.project_id ?? ""}
                  onChange={(event) => changeSection(area.area, { project_id: event.target.value ? Number(event.target.value) : null })}>
                  <option value="">Alle Projekte der aktuellen WEG</option>
                  {projects.map((project) => <option key={project.id} value={project.id}>{project.title} ({project.status})</option>)}
                </select></label>
                {section.project_report && <p>Enthält zusätzlich Berichtsart sowie erledigte, offene und überfällige Aufgaben und Meilensteine.
                  Ein Abschlussbericht zeigt den aktuellen Erledigungsstand, keine Abnahmebestätigung.
                  Projektart, Status-, Datums- und Suchfilter werden gemeinsam angewendet.</p>}
              </div>}
              {!section.agenda_report && <><fieldset><legend>Spalten (Reihenfolge wie angezeigt)</legend>
                <div className="modal-fields">{area.columns.map((column) => <label className="checkbox-label" key={column.key}>
                  <input type="checkbox" checked={section.columns.includes(column.key)} onChange={(event) => {
                    const chosen = event.target.checked ? [...section.columns, column.key] : section.columns.filter((key) => key !== column.key);
                    changeSection(area.area, { columns: area.columns.map((entry) => entry.key).filter((key) => chosen.includes(key)) });
                  }} />{column.label}</label>)}</div>
              </fieldset>
              {!section.columns.length && <p role="alert">Bitte mindestens eine Spalte auswählen.</p>}
              <div className="modal-fields">
                <label className="form-label">Suche in Textfeldern<ClearableInput type="search" maxLength={200} value={section.search ?? ""}
                  clearLabel="Berichtssuche löschen" onValueChange={(value) => changeSection(area.area, { search: value })} /></label>
                {area.columns.some((column) => column.key === "status") && <label className="form-label">Status (exakte Bezeichnung)
                  <ClearableInput maxLength={80} placeholder="Alle Status" value={section.status ?? ""}
                    clearLabel="Statusfilter löschen" onValueChange={(value) => changeSection(area.area, { status: value })} /></label>}
                <label className="form-label">Datumsspalte<select value={section.date_field ?? ""}
                  onChange={(event) => changeSection(area.area, {
                    date_field: event.target.value, ...(!event.target.value ? { date_from: null, date_to: null } : {}),
                  })}><option value="">Kein Datumsfilter</option>
                  {dateColumns.map((column) => <option key={column.key} value={column.key}>{column.label}</option>)}
                </select></label>
                <label className="form-label">Von (einschließlich)<input type="date" disabled={!section.date_field} value={section.date_from ?? ""}
                  onChange={(event) => changeSection(area.area, { date_from: event.target.value || null })} /></label>
                <label className="form-label">Bis (einschließlich)<input type="date" disabled={!section.date_field} value={section.date_to ?? ""}
                  min={section.date_from ?? undefined} onChange={(event) => changeSection(area.area, { date_to: event.target.value || null })} /></label>
                <label className="form-label">Sortierung<select value={section.sort_by ?? ""} onChange={(event) => changeSection(area.area, { sort_by: event.target.value })}>
                  <option value="">Erfassungsreihenfolge</option>
                  {area.columns.filter((column) => column.type !== "tasks").map((column) => <option key={column.key} value={column.key}>{column.label}</option>)}
                </select></label>
                <label className="checkbox-label"><input type="checkbox" checked={Boolean(section.descending)}
                  onChange={(event) => changeSection(area.area, { descending: event.target.checked })} />Absteigend sortieren</label>
              </div></>}
            </>}
          </section>;
        })}
        {!catalog.areas.length && <p>Keine Leseberechtigung für Berichtsbereiche vorhanden.</p>}
        <div className="row-actions">
          <button className="primary-button" disabled={!valid}><Download size={16} />{busy ? "Bitte warten …" : "PDF herunterladen"}</button>
          <button type="button" className="outline-button" disabled={!valid} onClick={() => void download("xlsx")}><Download size={16} />Excel herunterladen</button>
          {(selected === null ? catalog.rights.create : catalog.rights.edit) && <button type="button" className="outline-button"
            disabled={!valid} onClick={() => void save()}><Save size={16} />{selected === null ? "Vorlage speichern" : "Vorlage aktualisieren"}</button>}
          {selected !== null && catalog.rights.create && <button type="button" className="outline-button" disabled={!valid}
            onClick={() => void save(true)}><Plus size={16} />Als neue Vorlage speichern</button>}
          {selected !== null && catalog.rights.delete && <button type="button" className="outline-button delete-link"
            onClick={() => void remove()}><Trash2 size={16} />Vorlage löschen</button>}
        </div>
      </fieldset>
    </form>}
    {catalog && <section className="settings-panel panel">
      <h2>DOCX-Berichtsvorlagen</h2>
      <p>DOCX-Dateien werden mit Docxtemplater befüllt. Den erzeugten Bericht in Word oder LibreOffice öffnen und ausdrucken. PDF verwendet die integrierte Druckvorlage, nicht die hochgeladene DOCX-Datei.</p>
      <details><summary>Verfügbare Template-Variablen für diesen Bericht</summary>
        <p>Nur die ausgewählten Bereiche und Spalten werden befüllt. Variablen innerhalb der angegebenen Schleifen verwenden. Die Liste passt sich der Berichtsauswahl an.</p>
        <dl>{catalog.variables.map(variable => <div key={`${variable.scope}-${variable.key}`}>
          <dt><code>{variable.scope ? `{#${variable.scope}}{${variable.key}}{/${variable.scope}}` : `{${variable.key}}`}</code></dt><dd>{variable.label}</dd>
        </div>)}</dl>
        <p>Generische Bereichsschleife: <code>{"{#sections}{label}{#headers}{.}{/headers}{#rows}{#cells}{value}{/cells}{/rows}{/sections}"}</code></p>
        {draft.sections.map(section => {
          const area = catalog.areas.find(entry => entry.area === section.area);
          return area && <section className="settings-panel" key={section.area}><h3>{area.label}</h3>
            <p>Eintragsschleife: <code>{`{#${area.area}} … {/${area.area}}`}</code></p>
            <dl>{area.columns.filter(column => section.columns.includes(column.key)).map(column => <div key={column.key}>
              <dt><code>{`{${column.key}}`}</code></dt><dd>{column.label}</dd>
            </div>)}</dl>
            {section.project_report && <p>Zusätzlich: <code>{"{report_type}, {tasks_progress}, {milestones_progress}"}</code></p>}
          </section>;
        })}
      </details>
      {catalog.rights.create && <form className="modal-fields" onSubmit={(event) => void uploadDocxTemplate(event)}>
        <label className="form-label">Vorlagenname<input name="title" required maxLength={120} disabled={busy} /></label>
        <label className="form-label">DOCX-Datei<input name="file" type="file" required accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" disabled={busy} /></label>
        <button className="outline-button" disabled={busy}><Plus size={16} />DOCX-Vorlage hochladen</button>
      </form>}
      {docxTemplates.length > 0 && <div className="modal-fields">
        <label className="form-label">Vorlage für DOCX-Berichte<select value={docxTemplateId} disabled={busy}
          onChange={(event) => setDocxTemplateId(event.target.value)}>
          <option value="">Bitte auswählen</option>{docxTemplates.map((template) =>
            <option key={template.id} value={template.id}>{template.title} ({template.original_filename})</option>)}
        </select></label>
        <button className="outline-button" disabled={busy || !docxTemplateId || !valid}
          onClick={() => void download("docx")}><Download size={16} />Ausdruck mit Vorlage (DOCX)</button>
        {catalog.rights.delete && <button className="outline-button delete-link" disabled={busy || !docxTemplateId}
          onClick={() => void removeDocxTemplate()}><Trash2 size={16} />Ausgewählte Vorlage löschen</button>}
      </div>}
      {!docxTemplates.length && <p>Noch keine DOCX-Berichtsvorlage hochgeladen.</p>}
    </section>}
  </div>;
}
