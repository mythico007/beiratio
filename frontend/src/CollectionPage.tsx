import { type ReactNode, useEffect, useState } from "react";
import { ArrowDownToLine, Cloud, Edit3, Eye, FileText, Plus, Search, Trash2, Wrench, History as HistoryIcon, ChevronDown, ChevronRight } from "lucide-react";
import { api, errorMessage, type CommunityChoice, type ItemStatusFilter, type StatusColor } from "./api";
import { DocumentVersionNotice } from "./DocumentPicker";
import { ClearableInput } from "./ClearableInput";
import { SortableTable } from "./SortableTable";
import { WorkItemDescription, splitWorkItemDescription } from "./WorkItemDescription";
import { Row, communityFilterLabel, Field, ListFilter, Definition, roles } from "./appModel";
import { fileType, formatFileSize, documentChoice, displayTrades, companyContacts, ContractorContacts, ContactPhone, WebsiteLink, Status, EmptyState, formatDate, formatMoney } from "./appCommon";
import { previewFile, downloadFile } from "./RecordDetails";

export function MeetingOverview({ communities, currentCommunity, statusColors, onSwitch }: {
  communities: CommunityChoice[]; currentCommunity: number; statusColors: Record<string, StatusColor>; onSwitch: (id: number) => void;
}) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [community, setCommunity] = useState("");
  useEffect(() => {
    let active = true;
    api<Row[]>("/api/meetings-overview").then(value => { if (active) setRows(value); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, []);
  const filtered = (rows ?? []).filter(row => (!community || Number(row.community_id) === Number(community)) &&
    [row.title, row.description, row.result, row.assignee, row.status, row.priority, row.appointment_title]
      .some(value => String(value ?? "").toLocaleLowerCase("de").includes(query.toLocaleLowerCase("de"))));
  return <details className="panel settings-panel">
    <summary>WEG-übergreifende Übersicht</summary>
    <p>Alle Besprechungspunkte der für Ihr Konto freigegebenen WEGs. Bearbeitung und Verknüpfungen erfolgen in der jeweiligen WEG.</p>
    <label className="form-label">WEG<select value={community} onChange={event => setCommunity(event.target.value)}>
      <option value="">Alle zugänglichen WEGs</option>
      {communities.map(entry => <option key={entry.id} value={entry.id}>{communityFilterLabel(entry)}</option>)}
    </select></label>
    <label className="form-label">Suchen<input type="search" value={query} onChange={event => setQuery(event.target.value)} /></label>
    {error ? <p className="form-error" role="alert">{error}</p> : rows === null ? <p role="status">Übersicht wird geladen …</p> :
      filtered.length ? <div className="table-scroll"><SortableTable storageKey="meetings-overview" className="record-table"><thead><tr>
        <th>WEG</th><th>Titel</th><th>Status</th><th>Priorität</th><th>Kalendertermin</th><th>Besprechung</th><th>Wiedervorlage</th><th />
      </tr></thead><tbody>{filtered.map(row => <tr key={String(row.id)}>
        <td>{communities.find(entry => entry.id === Number(row.community_id))?.short_name || communities.find(entry => entry.id === Number(row.community_id))?.name || "WEG"}</td>
        <td>{String(row.title)}</td><td><Status value={String(row.status ?? "")} colors={statusColors} /></td><td>{String(row.priority)}</td>
        <td>{String(row.appointment_title ?? "—")}</td>
        <td>{row.meeting_date ? formatDate(String(row.meeting_date)) : "—"}</td>
        <td>{row.follow_up_date ? formatDate(String(row.follow_up_date)) : "—"}</td>
        <td>{Number(row.community_id) !== currentCommunity && <button className="text-button" onClick={() => onSwitch(Number(row.community_id))}>WEG öffnen</button>}</td>
      </tr>)}</tbody></SortableTable></div> : <p>Keine passenden Besprechungspunkte.</p>}
  </details>;
}

export function CollectionPage({ definition, statusColors, itemFilters, meetingStatusColors, rows, documentVersions, query, setQuery, listFilter, setListFilter, canCreate, onAdd, onEdit, onView, onOpenContractor, onUserUpdate, communities, onAccess, documents: linkedDocuments, contractors, workItems, onDelete, onHistory, onCreateEvent, onBulkInactive, children }: {
  definition: Definition; rows: Row[]; query: string; setQuery: (value: string) => void;
  statusColors: Record<string, StatusColor>; itemFilters: ItemStatusFilter[]; meetingStatusColors: Record<string, StatusColor>;
  documentVersions?: Row[];
  listFilter: ListFilter; setListFilter: (value: ListFilter) => void;
  canCreate: boolean; onAdd: () => void; onEdit?: (row: Row) => void; onView?: (row: Row) => void;
  onOpenContractor?: (id: number) => void; onUserUpdate?: (row: Row, changes: Record<string, string | boolean>) => void;
  communities: CommunityChoice[]; onAccess?: (row: Row) => void;
  documents: Row[]; onDelete?: (row: Row) => void;
  contractors: Row[];
  workItems: Row[];
  onHistory?: (row: Row) => void;
  onCreateEvent?: (row: Row) => void;
  onBulkInactive?: (ids: number[], inactive: boolean) => Promise<void>;
  children?: ReactNode;
}) {
  const Icon = definition.icon;
  const documents = definition.endpoint === "documents";
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [bulkError, setBulkError] = useState("");
  const [showOlder, setShowOlder] = useState(false);
  const [showInactive, setShowInactive] = useState(false);
  const [expandedDocuments, setExpandedDocuments] = useState<number[]>([]);
  const isContractors = definition.endpoint === "contractors";
  const visibleRows = documents && !showOlder ? rows.filter(row => row.is_latest !== false)
    : isContractors && !showInactive ? rows.filter(row => !row.inactive) : rows;
  const hasActions = documents || onEdit || onView || onUserUpdate || onDelete || onHistory || onCreateEvent;
  const filterOptions: { value: ListFilter; label: string }[] = definition.endpoint === "items"
    ? [{ value: "all", label: "Alle Vorgänge" }, { value: "open", label: "Offene Vorgänge" }, { value: "overdue", label: "Überfällige Vorgänge" },
      ...itemFilters.map(filter => ({ value: `group:${filter.name}` as ListFilter, label: filter.name }))]
    : definition.endpoint === "inspections" ? [{ value: "all", label: "Alle Prüfungen" }, { value: "upcoming", label: "Anstehende Prüfungen" }] : [];

  function olderVersions(row: Row) {
    return (documentVersions ?? rows).filter(entry => entry.is_latest === false && Number(entry.latest_document_id) === Number(row.id));
  }

  function cell(row: Row, column: Field) {
    if (definition.endpoint === "items" && column.key === "title") {
      const emailCount = splitWorkItemDescription(String(row.description ?? "")).emails.length;
      return <div>
        <button className="text-button" onClick={() => onView?.(row)}>{String(row.title)}</button>
        {row.description && <details className="event-note-text"><summary>Beschreibung{emailCount ? ` · ${emailCount} E-Mails` : ""}</summary><WorkItemDescription text={String(row.description)} /></details>}
      </div>;
    }
    if (definition.endpoint === "events" && column.key === "notes") return <details className="event-note-text">
      <summary>Notiz lesen</summary><p>{String(row.notes)}</p>
    </details>;
    if ((definition.endpoint === "events" && column.key === "work_item_number") || (definition.endpoint === "resolutions" && column.key === "work_item_numbers")) {
      const ids = Array.isArray(row.work_item_ids) ? row.work_item_ids.map(Number) : [];
      const numbers = ids.map((id) => workItems.find((item) => Number(item.id) === id))
        .filter((item): item is Row => Boolean(item))
        .map((item) => String(item.number || `#${item.id}`));
      const legacyNumbers = Array.isArray(row.work_item_numbers) ? row.work_item_numbers.map(String) : row.work_item_number ? [String(row.work_item_number)] : [];
      numbers.unshift(...legacyNumbers.filter(number => !numbers.includes(number)));
      if (numbers.length) return [...new Set(numbers)].join(", ");
      return ids.length ? "Verknüpfter Vorgang nicht verfügbar" : "—";
    }
    if (definition.endpoint === "events" && column.key === "contractor_id") {
      const company = contractors.find((contractor) => Number(contractor.id) === Number(row.contractor_id));
      return company ? `${String(company.name)}${company.inactive ? " (inaktiv)" : ""}` : "—";
    }
    if (definition.endpoint === "events" && column.key === "contractor_contact_id") {
      const company = contractors.find((contractor) => Number(contractor.id) === Number(row.contractor_id));
      return (company ? companyContacts(company.contacts) : []).find((contact) => contact.id === Number(row.contractor_contact_id))?.name ?? "—";
    }
    if (column.key === "document_ids") {
      const ids = Array.isArray(row.document_ids) ? row.document_ids.map(Number) : [];
      return ids.length ? <div className="linked-documents">{ids.map((id) => {
        const document = linkedDocuments.find((entry) => Number(entry.id) === id);
        if (!document) return <span key={id}>Dokument nicht verfügbar</span>;
        const preview = ["PDF", "JPG", "JPEG", "PNG"].includes(fileType(document))
          ? <button className="download-link" onClick={() => void previewFile(id)} aria-label={`${document.name} ansehen`} title="Ansehen"><Eye size={16} /></button> : null;
        return <div key={id}>{definition.endpoint === "items" && preview}<button className="text-button" onClick={() => void downloadFile(id)} title="Herunterladen">{document.storage_type === "onedrive" ? <Cloud size={14} /> : <FileText size={14} />}{String(document.name)}</button>
          <DocumentVersionNotice document={documentChoice(document)} />
          {definition.endpoint !== "items" && preview}
        </div>;
      })}</div> : "—";
    }
    if (column.key === "status") return <Status value={String(row.status ?? "")} colors={definition.endpoint === "items" ? statusColors : definition.endpoint === "meetings" ? meetingStatusColors : undefined} />;
    if (column.key === "file_type") return fileType(row);
    if (documents && column.key === "size_bytes") return formatFileSize(row.size_bytes);
    if (documents && column.key === "version") {
      const older = olderVersions(row);
      const expanded = expandedDocuments.includes(Number(row.id));
      const Chevron = expanded ? ChevronDown : ChevronRight;
      return <><DocumentVersionNotice document={documentChoice(row)} compact />
        {!showOlder && older.length > 0 && <button className="text-button document-versions-toggle"
          aria-expanded={expanded} aria-label={`${row.name} – ältere Versionen ${expanded ? "ausblenden" : "anzeigen"}`}
          onClick={() => setExpandedDocuments(current => expanded ? current.filter(id => id !== Number(row.id)) : [...current, Number(row.id)])}>
          <Chevron size={14} aria-hidden="true" />Ältere Stände ({older.length})
        </button>}
      </>;
    }
    if (documents && column.key === "name" && row.storage_type === "onedrive") return <a className="text-button" href={String(row.onedrive_url ?? "")} target="_blank" rel="noopener noreferrer" title="In OneDrive öffnen"><Cloud size={14} />{String(row.name)}</a>;
    if (column.key === "address") return [row.street, [row.postal_code, row.city].filter(Boolean).join(" ")].filter(Boolean).join(", ") || "—";
    if (column.key === "important") return row.important ? "Ja" : "—";
    if (column.key === "inactive") return row.inactive ? "Ja" : "—";
    if (column.key === "rented") return row.rented ? "Ja" : "Nein";
    if (definition.endpoint === "contractors" && column.key === "contacts") return <ContractorContacts row={row} showEmail={false} />;
    if (definition.endpoint === "contractors" && column.key === "contact_email") return <ContractorContacts row={row} showPhone={false} />;
    if ((column.key === "phone" || column.key === "mobile") && row[column.key]) return <ContactPhone row={row} kind={column.key} />;
    if (column.key === "trades") return displayTrades(row);
    if (column.key === "community_ids") return row.role === "admin" ? "Alle WEGs" : communities.filter((community) => Array.isArray(row.community_ids) && row.community_ids.some((id) => Number(id) === community.id)).map((community) => community.name).join(", ") || "Kein WEG-Zugriff";
    if (column.key === "website") return <WebsiteLink value={row.website} />;
    if (definition.endpoint === "meetings" && column.key === "community_id") {
      const community = communities.find((entry) => entry.id === Number(row.community_id));
      return community?.short_name || community?.name || "—";
    }
    if (definition.endpoint === "meetings" && column.key === "appointment_title") return String(row.appointment_title ?? "—");
    if (["name", "title", "subject", "object_name"].includes(column.key) && onView) return <button className="text-button" title={row.notes ? String(row.notes) : undefined} onClick={() => onView(row)}>{String(row[column.key])}</button>;
    if (column.key === "supplier" && row.contractor_id && onOpenContractor) return <button className="text-button" onClick={() => onOpenContractor(Number(row.contractor_id))}>{String(row.supplier)} <Wrench size={12} /></button>;
    if (column.key === "role" && onUserUpdate) return <select className="role-select" value={String(row.role)} onChange={(event) => onUserUpdate(row, { role: event.target.value })}>
      {Object.entries(roles).map(([role, label]) => <option key={role} value={role}>{label}</option>)}
    </select>;
    if (column.key === "amount") return formatMoney(Number(row.amount ?? 0));
    if (column.key === "active") return <Status value={row.active ? "Aktiv" : "Deaktiviert"} />;
    if (column.key.endsWith("_date") || column.key === "binding_until" || column.key === "created_at" || column.key === "updated_at") return formatDate(String(row[column.key] ?? (documents ? row.created_at : "") ?? ""));
    return Array.isArray(row[column.key]) ? (row[column.key] as string[]).join(", ") || "—" : String(row[column.key] ?? "—");
  }

  function tableRow(row: Row, detail = false) {
    const documentLabel = detail ? `${row.name} Version ${row.version}` : String(row.name);
    return <tr key={String(row.id)} data-record-id={String(row.id)} data-sort-detail={detail ? "true" : undefined}
      className={detail ? "document-version-row" : undefined} title={definition.endpoint === "contractors" && row.notes ? String(row.notes) : undefined}>
          {onBulkInactive && !detail && <td data-label="Auswahl"><input type="checkbox" aria-label={`${row.name} auswählen`} checked={selectedIds.includes(Number(row.id))} disabled={row.editable === false}
            onChange={event => setSelectedIds(current => event.target.checked ? [...current, Number(row.id)] : current.filter(id => id !== Number(row.id)))} /></td>}
          {definition.columns.map((column) => <td key={column.key} data-label={column.label}
            data-sort-value={documents && column.key === "version" ? String(row.version ?? "")
              : column.key === "phone" || column.key === "mobile" ? String(row[column.key] ?? "")
              : column.key === "amount" ? Number(row.amount ?? 0)
              : column.key.endsWith("_date") || column.key === "binding_until" || column.key === "created_at" || column.key === "updated_at"
                ? String(row[column.key] ?? (documents ? row.created_at : "") ?? "") : undefined}>{cell(row, column)}</td>)}
          {hasActions && <td data-label="Aktionen"><div className="row-actions">
            {onCreateEvent && <button className="download-link" onClick={() => onCreateEvent(row)} title="Ereignisnotiz erstellen" aria-label={`${row.title} – Ereignisnotiz erstellen`}><FileText size={16} /></button>}
            {onHistory && <button className="download-link" onClick={() => onHistory(row)} title="Versionen & Historie" aria-label={`${row.name ?? row.title ?? row.id} – Versionen und Historie`}><HistoryIcon size={16} /></button>}
            {onView && <button className="download-link" onClick={() => onView(row)} title="Details ansehen" aria-label={`${row.name ?? row.title ?? row.subject ?? row.object_name ?? row.id} Details ansehen`}>{documents ? <FileText size={17} /> : <Eye size={17} />}</button>}
            {documents && <>
              {["PDF", "JPG", "JPEG", "PNG"].includes(fileType(row)) && <button className="download-link" onClick={() => void previewFile(Number(row.id))} title="Ansehen" aria-label={`${documentLabel} ansehen`}><Eye size={17} /></button>}
              <button className="download-link" onClick={() => void downloadFile(Number(row.id))} title="Herunterladen" aria-label={`${documentLabel} herunterladen`}><ArrowDownToLine size={17} /></button>
            </>}
            {onEdit && <button className="download-link" disabled={row.editable === false} onClick={() => onEdit(row)} title={row.editable === false ? "Mit weiteren WEGs geteilt; bitte Administrator kontaktieren" : "Bearbeiten"} aria-label={`${row.name ?? row.title ?? row.id} bearbeiten`}><Edit3 size={16} /></button>}
            {onDelete && <button className="download-link delete-link" disabled={row.editable === false} onClick={() => onDelete(row)} title={row.editable === false ? "Mit weiteren WEGs geteilt; bitte Administrator kontaktieren" : "Löschen"} aria-label={`${row.name ?? row.title ?? row.subject ?? row.inspection_type ?? row.id} löschen`}><Trash2 size={16} /></button>}
            {onAccess && <button className="text-button" onClick={() => onAccess(row)}>WEG-Zugriff</button>}
            {onUserUpdate && <button className="text-button" onClick={() => onUserUpdate(row, { active: !row.active })}>{row.active ? "Deaktivieren" : "Reaktivieren"}</button>}
          </div></td>}
        </tr>;
  }

  return <div className="collection-page">
    <div className="page-heading"><div><div className="heading-icon"><Icon size={20} /></div><h1>{definition.title}</h1>
      <p>{documents ? "Standardmäßig nur der Stand mit dem neuesten Dokumentdatum je Name und Kategorie. Ohne Dokumentdatum zählt das Uploaddatum, bei gleichem Datum der letzte Upload. Ältere Stände pro Dokument als vollständige Zeilen aufklappen oder für alle Dokumente anzeigen. Verknüpfungen behalten ihren Versionsstand." : definition.endpoint === "agenda" ? "Tagesordnungspunkte für Eigentümerversammlungen sammeln. „Übernommen“ kennzeichnet die Aufnahme in die Tagesordnung; es wird kein Beschluss automatisch angelegt." : definition.endpoint === "units" ? `${rows.length} Einheiten mit Eigentümer-, Mieter-, MEA-, Vermietungs-, Flächen- und Lageangaben.` : "Informationen und Aktivitäten Ihrer Gemeinschaft an einem Ort."}</p></div>
      {canCreate && <button className="primary-button" onClick={onAdd}><Plus size={17} /> {definition.singular} hinzufügen</button>}
    </div>
    {children}
    <section className="panel table-panel">
      <div className="table-toolbar"><div className="table-count"><strong>{visibleRows.length}</strong> Einträge</div>
        {documents && <button className="outline-button" aria-pressed={showOlder} onClick={() => setShowOlder(value => !value)}>{showOlder ? "Ältere Versionen ausblenden" : "Ältere Versionen anzeigen"}</button>}
        {isContractors && onBulkInactive && selectedIds.length > 0 && <>
          <button className="outline-button" onClick={() => { setBulkError(""); onBulkInactive(selectedIds, true).then(() => setSelectedIds([])).catch(reason => setBulkError(reason instanceof Error ? reason.message : String(reason))); }}>{selectedIds.length} Firma(en) inaktiv setzen</button>
          <button className="outline-button" onClick={() => { setBulkError(""); onBulkInactive(selectedIds, false).then(() => setSelectedIds([])).catch(reason => setBulkError(reason instanceof Error ? reason.message : String(reason))); }}>Reaktivieren</button>
        </>}
        {isContractors && <button className="outline-button" aria-pressed={showInactive} onClick={() => setShowInactive(value => !value)}>{showInactive ? "Inaktive ausblenden" : "Inaktive anzeigen"}</button>}
        {filterOptions.length > 0 && <select className="role-select" aria-label="Listenfilter" value={listFilter} onChange={(event) => {
          const option = filterOptions.find((option) => option.value === event.target.value);
          if (option) setListFilter(option.value);
        }}>{filterOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select>}
        <label className="search-field"><Search size={16} aria-hidden="true" /><ClearableInput type="search" aria-label="Einträge suchen" value={query} onValueChange={setQuery} clearLabel="Suche löschen" placeholder="Suchen …" /></label></div>
      {bulkError && <div className="form-error" role="alert">{bulkError}</div>}
      {visibleRows.length ? <div className="table-scroll"><SortableTable key={definition.endpoint} storageKey={`collection-${definition.endpoint}`} className="record-table">
        <thead><tr>{onBulkInactive && <th aria-label="Auswahl" />}{definition.columns.map((column) => <th key={column.key}>{column.label}</th>)}{hasActions && <th aria-label="Aktionen" />}</tr></thead>
        <tbody>{visibleRows.flatMap(row => [
          tableRow(row),
          ...(!showOlder && documents && expandedDocuments.includes(Number(row.id)) ? olderVersions(row).map(entry => tableRow(entry, true)) : []),
        ])}</tbody>
      </SortableTable></div> : <EmptyState text={query ? "Keine passenden Einträge gefunden." : "Hier gibt es noch keine Einträge."} />}
    </section>
  </div>;
}
