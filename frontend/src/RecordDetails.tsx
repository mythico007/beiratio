import { type ReactNode, useEffect, useRef, useState } from "react";
import { ArrowDownToLine, CalendarDays, Edit3, Eye, FolderKanban, Trash2, X } from "lucide-react";
import { api, apiResponse, errorMessage, getCommunityId, type Area, type CommunityChoice } from "./api";
import { DocumentVersionNotice } from "./DocumentPicker";
import { type LinkedActivity } from "./WorkItemLinks";
import { RecordLinks } from "./RecordLinks";
import { WorkItemDescription } from "./WorkItemDescription";
import { AgendaDossier } from "./AgendaDossier";
import { DatedNote, Row, Field, Definition, definitions, contractorFieldGroups } from "./appModel";
import { fileType, documentChoice, companyContacts, ContractorContacts, ContactPhone, WebsiteLink, formatDate, formatOwnershipShare } from "./appCommon";

export const agendaActivityDefinitions: Partial<Record<Area, Definition>> = {
  projects: { title: "Projekte", singular: "Projekt", endpoint: "projects", icon: FolderKanban, columns: [], fields: [
    { key: "title", label: "Titel" }, { key: "status", label: "Status" }, { key: "description", label: "Beschreibung" },
    { key: "assignee", label: "Verantwortlich" }, { key: "start_date", label: "Beginn", type: "date" },
    { key: "end_date", label: "Ende", type: "date" },
    { key: "implementing_contractor_id", label: "Firma" }, { key: "implementing_contact_id", label: "Ansprechpartner" },
  ] },
  appointments: { title: "Termine", singular: "Termin", endpoint: "appointments", icon: CalendarDays, columns: [], fields: [
    { key: "title", label: "Titel" }, { key: "start", label: "Beginn" }, { key: "end", label: "Ende" },
    { key: "description", label: "Beschreibung" },
  ] },
};

export function AgendaDetails({ row, definition, communities, contractors, documents, canViewContractors, canManageMail, onClose, onEdit, onDelete, onPreviewDocument, onLinksChanged, back = false }: {
  row: Row; definition: Definition; communities: CommunityChoice[]; contractors: Row[]; documents: Row[];
  canViewContractors: boolean; canManageMail: boolean;
  onClose: () => void; onEdit?: () => void; onDelete?: () => void; back?: boolean;
  onPreviewDocument: (id: number) => void; onLinksChanged: () => void | Promise<void>;
}) {
  const [stack, setStack] = useState<{ activity: LinkedActivity; row: Row }[]>([]);
  const [directOrigins, setDirectOrigins] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const revision = useRef(0);
  useEffect(() => () => { revision.current += 1; }, []);
  function backTo(length: number) {
    revision.current += 1;
    setLoading(false); setError(""); setStack(current => current.slice(0, length));
  }
  async function open(activity: LinkedActivity) {
    const request = ++revision.current, community = getCommunityId();
    setLoading(true); setError("");
    try {
      let target: Row | undefined;
      if (activity.area === "appointments") target = await api<Row>(`/api/appointments/activities/${activity.id}`);
      else {
        const rows = await api<Row[]>(`/api/${activity.area}${activity.area === "documents" ? "?include_versions=true" : ""}`);
        target = rows.find(entry => Number(entry.id) === activity.id);
      }
      if (request !== revision.current || community !== getCommunityId()) return;
      if (!target) throw new Error("Verknüpfter Eintrag nicht gefunden");
      setStack(current => [...current, { activity, row: target! }]);
    } catch (failure) {
      if (request === revision.current && community === getCommunityId()) setError(errorMessage(failure));
    } finally {
      if (request === revision.current) setLoading(false);
    }
  }
  const status = <>{loading && <p role="status">Eintrag wird geladen …</p>}{error && <p className="form-error" role="alert">{error}</p>}</>;
  return <>
    <div hidden={stack.length > 0}><RecordDetails row={row} definition={definition} communities={communities} contractors={contractors} documents={documents}
      onClose={onClose} onEdit={onEdit} onDelete={onDelete} onPreviewDocument={onPreviewDocument} back={back}
      onOpenActivity={activity => void open(activity)} onLinksChanged={onLinksChanged} disableLinkEdit linkOrigins={directOrigins}>
      {status}<AgendaDossier id={Number(row.id)} refreshKey={row} onOpen={activity => void open(activity)} onDirectSources={setDirectOrigins}
        canManageMail={canManageMail} onMailChanged={onLinksChanged} />
    </RecordDetails></div>
    {stack.map(({ activity, row: target }, index) => {
      const targetDefinition = agendaActivityDefinitions[activity.area] ?? definitions[activity.area as keyof typeof definitions];
      if (!targetDefinition) return null;
      const breadcrumbs = <nav className="agenda-breadcrumbs" aria-label="Navigationspfad">
        <button className="text-button" onClick={() => backTo(0)}>{String(row.title)}</button>
        {stack.slice(0, index).map((part, partIndex) => <span key={partIndex}> › <button className="text-button" onClick={() => backTo(partIndex + 1)}>{part.activity.title}</button></span>)}
        <span> › {activity.title}</span>
      </nav>;
      const visibleDefinition = canViewContractors ? targetDefinition : { ...targetDefinition,
        fields: targetDefinition.fields.filter(field => !["contractor_id", "contractor_contact_id", "implementing_contractor_id", "implementing_contact_id"].includes(field.key)) };
      return <div key={index} hidden={index !== stack.length - 1}><RecordDetails row={target} definition={visibleDefinition}
        communities={communities} contractors={contractors} documents={documents} onClose={() => backTo(index)}
        onPreviewDocument={onPreviewDocument} onOpenActivity={next => void open(next)} readOnlyLinks breadcrumbs={breadcrumbs} back
        canManageMail={canManageMail} onLinksChanged={activity.area === "items" ? async () => {
          const rows = await api<Row[]>("/api/items");
          const updated = rows.find(entry => Number(entry.id) === activity.id);
          if (updated) setStack(current => current.map((part, position) => position === index ? { ...part, row: updated } : part));
          await onLinksChanged();
        } : undefined}>
        {status}
        {activity.area === "projects" && <ProjectAgendaTasks row={target} />}
      </RecordDetails></div>;
    })}
  </>;
}

export function ProjectAgendaTasks({ row }: { row: Row }) {
  const project = row as unknown as { tasks?: { title?: string; done?: boolean; assignee?: string; due_date?: string }[]; milestones?: { title?: string; done?: boolean; assignee?: string; due_date?: string }[] };
  return <section className="settings-panel">{(["tasks", "milestones"] as const).map(key => {
    const entries = project[key] ?? [];
    return entries.length ? <div key={key}><h3>{key === "tasks" ? "Aufgaben" : "Meilensteine"}</h3>
      {entries.map((entry, index) => <p key={index}>{entry.title} · {entry.done ? "Erledigt" : "Offen"}{entry.assignee ? ` · ${entry.assignee}` : ""}{entry.due_date ? ` · ${formatDate(entry.due_date)}` : ""}</p>)}</div> : null;
  })}</section>;
}

export function RecordDetails({ row, definition, communities, contractors, documents, onClose, onEdit, onDelete, onPreviewDocument, onOpenActivity, onLinksChanged, canManageMail = false, readOnlyLinks = false, disableLinkEdit = false, linkOrigins, breadcrumbs, children, back = false }: {
  row: Row; definition: Definition; communities: CommunityChoice[]; contractors: Row[]; documents: Row[];
  onClose: () => void; onEdit?: () => void; onDelete?: () => void;
  onPreviewDocument?: (id: number) => void;
  onOpenActivity?: (activity: LinkedActivity, edit?: boolean) => void; onLinksChanged?: () => void | Promise<void>; canManageMail?: boolean;
  readOnlyLinks?: boolean; disableLinkEdit?: boolean; linkOrigins?: Record<string, string>; breadcrumbs?: ReactNode; children?: ReactNode; back?: boolean;
}) {
  function value(field: Field): ReactNode {
    const raw = row[field.key];
    if (definition.endpoint === "items" && field.key === "description") return <WorkItemDescription text={String(raw ?? "")} itemId={Number(row.id)} canManage={canManageMail} onChanged={onLinksChanged} />;
    if (field.key === "contacts") return <ContractorContacts row={row} />;
    if (definition.endpoint === "documents" && field.key === "version") return <DocumentVersionNotice document={documentChoice(row)} compact />;
    if (field.key === "document_ids" && Array.isArray(raw)) return raw.map(id => {
      const document = documents.find(entry => Number(entry.id) === Number(id));
      return document ? <div key={String(id)}><button className="text-button" onClick={() => void downloadFile(Number(id))}>{String(document.name)}</button>
        {onPreviewDocument && ["PDF", "JPG", "JPEG", "PNG"].includes(fileType(document)) && <button className="download-link" aria-label={`${document.name} Version ${document.version} ansehen`} title="Dokument ansehen" onClick={() => onPreviewDocument(Number(id))}><Eye size={16} /></button>}
        <DocumentVersionNotice document={documentChoice(document)} /></div> : "Dokument nicht verfügbar";
    });
    if (field.key === "community_ids" && Array.isArray(raw)) return raw.map(id => communities.find(entry => entry.id === Number(id))?.name ?? "Weitere WEG").join(", ");
    if (field.key === "contractor_id" || field.key === "implementing_contractor_id") {
      const company = contractors.find(entry => Number(entry.id) === Number(raw));
      const name = `${String(company?.name ?? (raw ? "Firma nicht verfügbar" : "—"))}${company?.inactive ? " (inaktiv)" : ""}`;
      return raw && onOpenActivity ? <button className="text-button" onClick={() => onOpenActivity({ area: "contractors", id: Number(raw), title: name, status: "" })}>{name}</button> : name;
    }
    if (field.key === "contractor_contact_id" || field.key === "implementing_contact_id") {
      const companyId = Number(field.key === "implementing_contact_id" ? row.implementing_contractor_id : row.contractor_id);
      const contact = contractors.find((entry) => Number(entry.id) === companyId);
      return (contact ? companyContacts(contact.contacts) : []).find((entry) => entry.id === Number(raw))?.name ?? "—";
    }
    if (field.type === "checkbox") return raw ? "Ja" : "Nein";
    if (field.type === "dated_notes" && Array.isArray(raw)) return (raw as DatedNote[]).map((note, index) =>
      <div key={index}>{formatDate(note.date)}: {note.text}</div>);
    if (field.type === "date") return raw ? formatDate(String(raw)) : "—";
    if (field.key === "amount") return `${(Number(raw ?? 0) / 100).toLocaleString("de-DE", { minimumFractionDigits: 2 })} €`;
    if (field.key === "ownership_share") return formatOwnershipShare(String(raw ?? 0),
      row.ownership_share_denominator == null ? null : String(row.ownership_share_denominator));
    if (field.type === "email" && raw) return <a href={`mailto:${raw}`}>{String(raw)}</a>;
    if (field.key === "website") return <WebsiteLink value={raw} />;
    if (field.key === "document_ids" && !Array.isArray(raw)) return "—";
    if ((field.key === "phone" || field.key === "mobile") && raw) return <ContactPhone row={row} kind={field.key} />;
    if (Array.isArray(raw)) return raw.join(", ") || "—";
    return field.optionLabels?.[String(raw)] ?? String(raw ?? "—");
  }
  const detailFields = (fields: Field[]) => fields.map((field) => <div key={field.key} className={definition.endpoint === "items" && field.key === "description" ? "work-item-description-field" : undefined}><dt>{field.key === "contractor_id" ? "Firma" : field.key === "contractor_contact_id" ? "Ansprechpartner" : field.label}</dt>
        <dd style={{ whiteSpace: "pre-wrap" }}>{value(field)}</dd>
      </div>);
  return <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className={`record-modal${definition.endpoint === "items" ? " work-item-details-modal" : ""}${definition.endpoint === "contractors" ? " contractor-modal" : ""}`} role="dialog" aria-modal="true" aria-label={`${definition.singular} Details`}>
      <div className="modal-heading"><div>{breadcrumbs}{definition.endpoint === "contractors" && <span className="eyebrow">FIRMENADRESSE</span>}<h2>{String(row.name ?? row.title ?? row.subject ?? row.object_name ?? definition.singular)}</h2></div><button className="icon-button" onClick={onClose} aria-label={back ? "Zurück" : "Schließen"} title={back ? "Zurück" : "Schließen"}><X size={18} /></button></div>
      {definition.endpoint === "contractors" ? <div className="contractor-details contractor-profile">
        {contractorFieldGroups.map(group => {
          const fields = group.fields.map(key => definition.fields.find(field => field.key === key)).filter((field): field is Field => Boolean(field));
          return fields.length ? <section className="contractor-profile-section" aria-label={group.title} key={group.title}>
            <h3>{group.title}</h3><dl>{detailFields(fields)}</dl>
          </section> : null;
        })}
      </div> : <dl className="contractor-details">{detailFields(definition.fields.filter(field => !["password", "file"].includes(field.key)))}</dl>}
      {definition.endpoint !== "users" && definition.endpoint !== "units" &&       <RecordLinks area={definition.endpoint as Area} id={Number(row.id)} refreshKey={row} onOpen={onOpenActivity} onPreviewDocument={onPreviewDocument} onChanged={onLinksChanged} readOnly={readOnlyLinks} disableEdit={disableLinkEdit} heading={disableLinkEdit ? "Direkt verknüpfte Einträge" : undefined} origins={linkOrigins} />}
      {children}
      <div className="modal-footer"><button className="outline-button" onClick={onClose}>{back ? "Zurück" : "Schließen"}</button>
        {back && definition.endpoint === "documents" && <button className="outline-button" onClick={() => void downloadFile(Number(row.id))}><ArrowDownToLine size={16} />Herunterladen</button>}
        {definition.endpoint === "documents" && onPreviewDocument && ["PDF", "JPG", "JPEG", "PNG"].includes(fileType(row)) && <button className="outline-button" onClick={() => onPreviewDocument(Number(row.id))}><Eye size={16} />Dokument ansehen</button>}
        {onEdit && <button className="outline-button" onClick={onEdit}><Edit3 size={16} />Bearbeiten</button>}{onDelete && <button className="outline-button delete-link" onClick={onDelete}><Trash2 size={16} />Löschen</button>}</div>
    </section>
  </div>;
}

export async function previewFile(id: number) {
  const viewer = window.open("", "_blank", "popup=yes,menubar=no,toolbar=no,location=no,status=no,width=1100,height=850");
  if (!viewer) { window.alert("Bitte Pop-ups für diese Seite erlauben, um die Vorschau zu öffnen."); return; }
  viewer.opener = null;
  viewer.document.title = "Dokumentvorschau";
  viewer.document.body.textContent = "Dokument wird geladen …";
  try {
    const response = await apiResponse(`/api/documents/${id}/preview`);
    const blob = await response.blob();
    if (viewer.closed) return;
    const url = URL.createObjectURL(blob);
    viewer.location.replace(url);
    const cleanup = window.setInterval(() => {
      if (viewer.closed) { URL.revokeObjectURL(url); window.clearInterval(cleanup); }
    }, 1000);
  } catch (error) {
    viewer.close();
    window.alert(errorMessage(error));
  }
}

export async function downloadFile(id: number) {
  try {
    const response = await apiResponse(`/api/documents/${id}/download`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    link.download = encodedName ? decodeURIComponent(encodedName) : disposition.match(/filename="([^"]+)"/i)?.[1] || "dokument";
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) { window.alert(errorMessage(error)); }
}
