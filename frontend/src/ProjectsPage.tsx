import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, Edit3, Eye, Flag, FolderKanban, Plus, Trash2, X } from "lucide-react";
import { api, errorMessage, type Rights } from "./api";
import { AssigneeSelect, type Assignee } from "./AssigneeSelect";
import { ClearableInput } from "./ClearableInput";
import { DocumentPicker, DocumentVersionNotice, type DocumentChoice } from "./DocumentPicker";
import { WorkItemPicker, workItemLinkValues, type LinkedActivity } from "./WorkItemLinks";
import { RecordLinks, RecordLinksEditor, recordLinkValues } from "./RecordLinks";

type Task = { id: string; title: string; assignee: string; contractor_id: number | null; contractor_contact_id: number | null; due_date: string | null; done: boolean };
export type Project = {
  id: number; title: string; description: string; status: string; assignee: string;
  implementing_contractor_id: number | null; implementing_contact_id: number | null; contractor_contact_name: string; contractor_contact_phone: string;
  start_date: string | null; end_date: string | null; tasks: Task[]; milestones: Task[];
  document_ids: number[];
  work_item_ids: number[];
};
type ProjectDraft = Omit<Project, "id">;
type Company = { id: number; name: string; inactive?: boolean; contacts: { id?: number; name: string; phone: string; email: string }[] };
const selectableCompanies = (companies: Company[], selected: number | null) => companies.filter(company => !company.inactive || company.id === selected);
const companyLabel = (company: Company) => company.inactive ? `${company.name} (inaktiv)` : company.name;
const statuses = ["Geplant", "In Umsetzung", "Pausiert", "Abgeschlossen"];
const emptyProject = (): ProjectDraft => ({
  title: "", description: "", status: "Geplant", assignee: "", implementing_contractor_id: null, implementing_contact_id: null, contractor_contact_name: "", contractor_contact_phone: "",
  start_date: null, end_date: null, tasks: [], milestones: [], document_ids: [], work_item_ids: [],
});
function entryId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  return Array.from(bytes, (byte, index) => `${[4, 6, 8, 10].includes(index) ? "-" : ""}${byte.toString(16).padStart(2, "0")}`).join("");
}
const displayDate = (value: string | null) => value ? new Intl.DateTimeFormat("de-DE").format(new Date(`${value}T00:00:00`)) : "Offen";
const today = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
};

export function ProjectsPage({ rights, users, contractors, onChanged, documents = [], canViewDocuments = false, onDownload, onPreview, canViewWorkItems = false, canCreateWorkItems = false, selectedProjectId, editSelected, onOpenActivity }: {
  rights: Rights; users: Assignee[]; contractors: Company[]; onChanged: () => void;
  documents?: DocumentChoice[]; canViewDocuments?: boolean; onDownload?: (id: number) => void; onPreview?: (id: number) => void;
  canViewWorkItems?: boolean; canCreateWorkItems?: boolean; onOpenWorkItem?: (id: number) => void; selectedProjectId?: number;
  editSelected?: boolean; onOpenActivity?: (activity: LinkedActivity, edit?: boolean) => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [editing, setEditing] = useState<Project | "new" | null>(null);
  const [deleting, setDeleting] = useState<Project | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");
  const handledSelection = useRef("");
  useEffect(() => {
    let active = true;
    api<Project[]>("/api/projects").then((rows) => {
      if (active) { setProjects(rows); setSelected(selectedProjectId ?? rows[0]?.id ?? null); }
    }).catch((failure) => { if (active) setError(errorMessage(failure)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    const refresh = () => {
      void api<Project[]>("/api/projects").then(rows => { if (active) setProjects(rows); })
        .catch(failure => { if (active) setError(errorMessage(failure)); });
    };
    window.addEventListener("beiratio-record-links-changed", refresh);
    return () => { active = false; window.removeEventListener("beiratio-record-links-changed", refresh); };
  }, []);
  useEffect(() => {
    if (selectedProjectId === undefined || loading) return;
    const request = `${selectedProjectId}-${Boolean(editSelected)}`;
    if (handledSelection.current === request) return;
    handledSelection.current = request;
    const record = projects.find(entry => entry.id === selectedProjectId);
    if (!record) { setError("Das verknüpfte Projekt wurde nicht gefunden."); return; }
    setSelected(selectedProjectId); setQuery("");
    if (editSelected && rights.edit) setEditing(record);
  }, [selectedProjectId, editSelected, projects, loading, rights.edit]);
  const visible = projects.filter((project) => `${project.title} ${project.assignee} ${project.status}`.toLocaleLowerCase("de").includes(query.toLocaleLowerCase("de")));
  const project = selectedProjectId !== undefined && !projects.some(entry => entry.id === selectedProjectId) ? undefined
    : visible.find((entry) => entry.id === selected) ?? visible[0];
  const companyName = (id: number | null) => contractors.find((company) => company.id === id)?.name;
  const contactName = (id: number | null, contactId: number | null) =>
    contractors.find((company) => company.id === id)?.contacts.find((contact) => contact.id === contactId)?.name;

  function updated(record: Project) {
    setProjects((current) => current.some((entry) => entry.id === record.id) ? current.map((entry) => entry.id === record.id ? record : entry) : [record, ...current]);
    setSelected(record.id);
    onChanged();
  }
  async function toggleTask(record: Project, kind: "tasks" | "milestones", id: string) {
    setSaving(true);
    setError("");
    try {
      const { id: recordId, ...body } = record;
      const result = await api<Project>(`/api/projects/${recordId}`, { method: "PATCH", body: JSON.stringify({
        ...body, [kind]: body[kind].map((task) => task.id === id ? { ...task, done: !task.done } : task),
      }) });
      updated(result);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  async function remove() {
    if (!deleting) return;
    setSaving(true);
    setError("");
    try {
      await api(`/api/projects/${deleting.id}`, { method: "DELETE" });
      setProjects((current) => current.filter((entry) => entry.id !== deleting.id));
      setDeleting(null);
      onChanged();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="collection-page projects-page">
    <div className="page-heading"><div><div className="heading-icon"><FolderKanban size={20} /></div><h1>Projekte</h1><p>Sanierungen und größere Vorhaben mit Terminen, Meilensteinen und Aufgaben planen.</p></div>
      {rights.create && <button className="primary-button" onClick={() => setEditing("new")}><Plus size={17} />Projekt hinzufügen</button>}
    </div>
    {error && !deleting && <div className="form-error" role="alert">{error}</div>}
    <label className="form-label project-search">Projekte suchen<ClearableInput type="search" value={query} onValueChange={setQuery} clearLabel="Projektsuche löschen" placeholder="Titel, Verantwortliche oder Status" /></label>
    {loading ? <p>Daten werden geladen …</p> : !visible.length ? <section className="panel settings-panel"><p>{query ? "Keine passenden Projekte." : "Noch keine Projekte vorhanden."}</p></section> :
      <div className="project-layout"><nav className="panel project-list" aria-label="Projektauswahl">
        {visible.map((entry) => <button key={entry.id} className={`project-choice ${entry.id === project?.id ? "active" : ""}`} onClick={() => setSelected(entry.id)} aria-current={entry.id === project?.id ? "true" : undefined}>
          <strong>{entry.title}</strong><span>{entry.status} · {displayDate(entry.end_date)}</span>
        </button>)}
      </nav>
        {project && <section className="panel settings-panel project-details">
          <div className="project-heading"><div><span className="eyebrow">{project.status}</span><h2>{project.title}</h2></div><div className="row-actions">
            {rights.edit && <button className="outline-button" disabled={saving} onClick={() => setEditing(project)}><Edit3 size={16} />Bearbeiten</button>}
            {rights.delete && <button className="download-link delete-link" disabled={saving} onClick={() => { setError(""); setDeleting(project); }} aria-label="Projekt löschen" title="Projekt löschen"><Trash2 size={17} /></button>}
          </div></div>
          <p className="project-description">{project.description || "Keine Beschreibung hinterlegt."}</p>
          <RecordLinks area="projects" id={project.id} refreshKey={project} onOpen={onOpenActivity} onPreviewDocument={onPreview} onChanged={() => {
            void api<Project[]>("/api/projects").then(rows => { setProjects(rows); onChanged(); }).catch(failure => setError(errorMessage(failure)));
          }} />
          {canViewDocuments && <div><h3>Verknüpfte Dokumente</h3><div className="linked-documents">
            {!project.document_ids.length ? <p>Noch keine Dokumente verknüpft.</p> : project.document_ids.map((id) => {
              const document = documents.find((entry) => Number(entry.id) === id);
              return <div key={id}><button className="text-button" onClick={() => onDownload?.(id)} disabled={!document}>{document?.name ?? "Dokument nicht verfügbar"}</button>
                {document && <DocumentVersionNotice document={document} />}
                {document && ["PDF", "JPG", "JPEG", "PNG"].includes(document.fileType) && <button className="download-link" aria-label={`${document.name} ansehen`} title="Dokument ansehen" onClick={() => onPreview?.(id)}><Eye size={16} /></button>}
              </div>;
            })}
          </div></div>}
          <dl className="project-facts"><div><dt>Verantwortlich</dt><dd>{project.assignee || "Nicht zugewiesen"}</dd></div>
            <div><dt>Firma</dt><dd>{project.implementing_contractor_id ? companyName(project.implementing_contractor_id) || "Firma zugeordnet" : "Nicht zugewiesen"}</dd></div>
                        {(project.implementing_contact_id || project.contractor_contact_name || project.contractor_contact_phone) && <div><dt>Ansprechpartner</dt><dd>{contactName(project.implementing_contractor_id, project.implementing_contact_id) || project.contractor_contact_name || "–"}</dd></div>}
                        <div><dt>Zeitraum</dt><dd>{displayDate(project.start_date)} – {displayDate(project.end_date)}</dd></div></dl>
          <div><label className="project-progress">Aufgabenfortschritt: {project.tasks.filter((task) => task.done).length} / {project.tasks.length}
            <progress max={project.tasks.length || 1} value={project.tasks.filter((task) => task.done).length} />
          </label></div>
          {(["milestones", "tasks"] as const).map((kind) => <div key={kind}><h3>{kind === "milestones" ? "Meilensteine" : "Aufgaben / To-dos"}</h3>
            {!project[kind].length ? <p>Noch keine Einträge. Über „Bearbeiten“ ergänzen.</p> : <ul className="project-tasks">
              {[...project[kind]].sort((a, b) => (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999")).map((task) => <li key={task.id} className={task.done ? "task-done" : task.due_date && task.due_date < today() ? "task-overdue" : ""}>
                <label><input type="checkbox" checked={task.done} disabled={!rights.edit || saving} onChange={() => void toggleTask(project, kind, task.id)} /><span>{kind === "milestones" && <Flag size={14} />}<strong>{task.title}</strong><small>{task.assignee || "Nicht zugewiesen"}{task.contractor_id ? ` · ${companyName(task.contractor_id) || "Firma zugeordnet"}` : ""} · {displayDate(task.due_date)}{!task.done && task.due_date && task.due_date < today() ? " · Überfällig" : ""}</small></span></label>
              </li>)}
            </ul>}
          </div>)}
        </section>}
      </div>}
    {editing && <ProjectEditor initial={editing === "new" ? null : editing} users={users} contractors={contractors} documents={documents} canViewDocuments={canViewDocuments} canViewWorkItems={canViewWorkItems} canCreateWorkItems={canCreateWorkItems} onClose={() => setEditing(null)} onSaved={(record) => { updated(record); setEditing(null); }} />}
    {deleting && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Projekt löschen">
      <div className="modal-heading"><h2>Projekt löschen?</h2></div><div className="settings-panel"><p>„{deleting.title}“ einschließlich aller Aufgaben und Meilensteine aus dem aktiven Bestand entfernen? Administratoren können frühere Stände in der Historie wiederherstellen.</p>{error && <div className="form-error" role="alert">{error}</div>}</div>
      <div className="modal-footer"><button className="outline-button" disabled={saving} onClick={() => setDeleting(null)}>Abbrechen</button><button className="primary-button danger-button" disabled={saving} onClick={() => void remove()}>Endgültig löschen</button></div>
    </section></div>}
  </div>;
}

export function ProjectEditor({ initial, users, contractors, documents, canViewDocuments, onClose, onSaved, canViewWorkItems, canCreateWorkItems }: {
  initial: Project | null; users: Assignee[]; contractors: Company[]; onClose: () => void; onSaved: (record: Project) => void;
  documents: DocumentChoice[]; canViewDocuments: boolean;
  canViewWorkItems: boolean; canCreateWorkItems: boolean;
}) {
  const [draft, setDraft] = useState<ProjectDraft>(initial ? {
    ...initial, implementing_contractor_id: initial.implementing_contractor_id ?? null,
    implementing_contact_id: initial.implementing_contact_id ?? null,
    tasks: initial.tasks.map((task) => ({ ...task, contractor_id: task.contractor_id ?? null, contractor_contact_id: task.contractor_contact_id ?? null })),
    milestones: initial.milestones.map((task) => ({ ...task, contractor_id: task.contractor_id ?? null, contractor_contact_id: task.contractor_contact_id ?? null })),
  } : emptyProject());
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  function changeEntry(kind: "tasks" | "milestones", id: string, patch: Partial<Task>) {
    setDraft((current) => ({ ...current, [kind]: current[kind].map((entry) => entry.id === id ? { ...entry, ...patch } : entry) }));
  }
  function addEntry(kind: "tasks" | "milestones") {
    const entry: Task = { id: entryId(), title: "", assignee: "", contractor_id: null, contractor_contact_id: null, due_date: null, done: false };
    setDraft((current) => ({ ...current, [kind]: [...current[kind], entry] }));
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const body: ProjectDraft = {
        title: draft.title, description: draft.description, status: draft.status, assignee: draft.assignee,
        implementing_contractor_id: draft.implementing_contractor_id,
        implementing_contact_id: draft.implementing_contact_id,
        contractor_contact_name: contractors.find((company) => company.id === draft.implementing_contractor_id)?.contacts.find((contact) => contact.id === draft.implementing_contact_id)?.name ?? "",
        contractor_contact_phone: contractors.find((company) => company.id === draft.implementing_contractor_id)?.contacts.find((contact) => contact.id === draft.implementing_contact_id)?.phone ?? "",
        start_date: draft.start_date, end_date: draft.end_date, tasks: draft.tasks, milestones: draft.milestones,
        document_ids: canViewDocuments && !initial ? new FormData(event.currentTarget).getAll("document_ids").map(Number) : draft.document_ids,
        work_item_ids: draft.work_item_ids ?? [],
        ...workItemLinkValues(new FormData(event.currentTarget)),
        ...recordLinkValues(new FormData(event.currentTarget)),
      };
      const record = await api<Project>(initial ? `/api/projects/${initial.id}` : "/api/projects", {
        method: initial ? "PATCH" : "POST", body: JSON.stringify(body),
      });
      onSaved(record);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><form className="record-modal project-modal" role="dialog" aria-modal="true" aria-label="Projekt bearbeiten" onSubmit={save}>
    <div className="modal-heading"><h2>Projekt {initial ? "bearbeiten" : "hinzufügen"}</h2><button type="button" className="icon-button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
    <fieldset className="project-form" disabled={saving}><div className="modal-fields">
      <label className="form-label wide-field">Projekttitel<input name="title" required maxLength={240} value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
      <label className="form-label">Status<select value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value })}>{statuses.map((status) => <option key={status}>{status}</option>)}</select></label>
      <label className="form-label">Verantwortlich<AssigneeSelect users={users} value={draft.assignee} onChange={(value) => setDraft({ ...draft, assignee: value })} /></label>
      {contractors.length > 0 && <label className="form-label">Durchführende Stelle<select value={draft.implementing_contractor_id ?? ""} onChange={(event) => setDraft({ ...draft, implementing_contractor_id: event.target.value ? Number(event.target.value) : null, implementing_contact_id: null })}>
        <option value="">Nicht zugewiesen</option>{selectableCompanies(contractors, draft.implementing_contractor_id).map((company) => <option key={company.id} value={company.id}>{companyLabel(company)}</option>)}
      </select></label>}
      {contractors.length > 0 && <label className="form-label">Ansprechpartner<select disabled={!draft.implementing_contractor_id} value={draft.implementing_contact_id ?? ""} onChange={(event) => setDraft({ ...draft, implementing_contact_id: event.target.value ? Number(event.target.value) : null })}>
        <option value="">Kein Ansprechpartner</option>{(contractors.find((company) => company.id === draft.implementing_contractor_id)?.contacts ?? []).map((contact) => <option key={contact.id ?? contact.name} value={contact.id ?? ""}>{contact.name}</option>)}
      </select></label>}
      <label className="form-label">Beginn<input type="date" value={draft.start_date ?? ""} onChange={(event) => setDraft({ ...draft, start_date: event.target.value || null })} /></label>
      <label className="form-label">Projektende<input type="date" min={draft.start_date ?? undefined} value={draft.end_date ?? ""} onChange={(event) => setDraft({ ...draft, end_date: event.target.value || null })} /></label>
      <label className="form-label wide-field">Beschreibung<textarea rows={3} maxLength={20000} value={draft.description} onChange={(event) => setDraft({ ...draft, description: event.target.value })} /></label>
      {!initial && canViewDocuments && <DocumentPicker documents={documents} initialIds={draft.document_ids.map(String)} />}
      {initial &&       <RecordLinksEditor area="projects" id={initial.id} documents={canViewDocuments ? documents : undefined} />}
      {!initial && canViewWorkItems && <WorkItemPicker initialIds={draft.work_item_ids ?? []} canCreate={!initial && canCreateWorkItems} />}
      {(["milestones", "tasks"] as const).map((kind) => <section className="wide-field project-entry-editor" key={kind}>
        <h3>{kind === "milestones" ? "Meilensteine" : "Aufgaben / To-dos"}</h3>
        {draft[kind].map((entry, index) => <fieldset key={entry.id} className="project-entry"><legend>{kind === "milestones" ? "Meilenstein" : "Aufgabe"} {index + 1}</legend>
          <label className="form-label">Titel<input required maxLength={240} value={entry.title} onChange={(event) => changeEntry(kind, entry.id, { title: event.target.value })} /></label>
          <label className="form-label">Verantwortlich<AssigneeSelect users={users} value={entry.assignee} onChange={(value) => changeEntry(kind, entry.id, { assignee: value })} /></label>
          {contractors.length > 0 && <label className="form-label">Verantwortliche Firma<select value={entry.contractor_id ?? ""} onChange={(event) => changeEntry(kind, entry.id, { contractor_id: event.target.value ? Number(event.target.value) : null, contractor_contact_id: null })}>
            <option value="">Keine Firma</option>{selectableCompanies(contractors, entry.contractor_id).map((company) => <option key={company.id} value={company.id}>{companyLabel(company)}</option>)}
          </select></label>}
          {contractors.length > 0 && <label className="form-label">Ansprechpartner<select disabled={!entry.contractor_id} value={entry.contractor_contact_id ?? ""} onChange={(event) => changeEntry(kind, entry.id, { contractor_contact_id: event.target.value ? Number(event.target.value) : null })}>
            <option value="">Kein Ansprechpartner</option>{(contractors.find((company) => company.id === entry.contractor_id)?.contacts ?? []).map((contact) => <option key={contact.id ?? contact.name} value={contact.id ?? ""}>{contact.name}</option>)}
          </select></label>}
          <label className="form-label">Frist<input type="date" value={entry.due_date ?? ""} onChange={(event) => changeEntry(kind, entry.id, { due_date: event.target.value || null })} /></label>
          <label className="checkbox-label"><input type="checkbox" checked={entry.done} onChange={(event) => changeEntry(kind, entry.id, { done: event.target.checked })} />Erledigt</label>
          <button className="text-button delete-link" type="button" onClick={() => setDraft((current) => ({ ...current, [kind]: current[kind].filter((task) => task.id !== entry.id) }))}><Trash2 size={15} />Entfernen</button>
        </fieldset>)}
        <button type="button" className="outline-button" disabled={draft[kind].length >= (kind === "tasks" ? 200 : 100)} onClick={() => addEntry(kind)}><Plus size={16} />{kind === "milestones" ? "Meilenstein" : "Aufgabe"} hinzufügen</button>
      </section>)}
    </div></fieldset>
    {error && <div className="form-error" role="alert">{error}</div>}
    <div className="modal-footer"><button type="button" className="outline-button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" disabled={saving}><Check size={16} />{saving ? "Wird gespeichert …" : "Speichern"}</button></div>
  </form></div>;
}
