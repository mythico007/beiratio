import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Edit3, Eye, Unlink, X } from "lucide-react";
import { api, apiResponse, areas, errorMessage, type Area } from "./api";
import type { LinkedActivity } from "./WorkItemLinks";
import { DocumentPicker, type DocumentChoice } from "./DocumentPicker";
import { LinkPicker } from "./LinkPicker";

type Link = LinkedActivity & {
  linked: boolean; can_change: boolean; can_edit: boolean; number?: string | null;
  version?: string | null; version_count?: number; is_latest?: boolean; latest_version?: string | null;
  filename?: string | null;
};
type LinkChange = { area: Area; id: number; linked: boolean };
const key = (entry: Pick<LinkedActivity, "area" | "id">) => `${entry.area}-${entry.id}`;
const linkLabel = (entry: Link) => {
  if (entry.area === "items") return `${entry.number || `#${entry.id}`} – ${entry.title}`;
  if (entry.area === "documents" && entry.version_count && entry.version_count > 1) {
    return `${entry.title} · Version ${entry.version}${entry.is_latest === false ? ` · Veraltet – aktuell: ${entry.latest_version}` : ""}`;
  }
  return entry.title;
};
const canPreview = (entry: Link) => entry.area === "documents"
  && ["PDF", "JPG", "JPEG", "PNG"].includes(String(entry.filename ?? "").split(".").pop()?.toUpperCase() ?? "");

export function notifyRecordLinksChanged() {
  window.dispatchEvent(new Event("beiratio-record-links-changed"));
}

export function RecordLinks({ area, id, onOpen, onPreviewDocument, onChanged, refreshKey, readOnly = false, disableEdit = false, heading = "Verknüpfte Einträge", origins }: {
  area: Area; id: number; onOpen?: (entry: LinkedActivity, edit?: boolean) => void; onPreviewDocument?: (id: number) => void;
  onChanged?: () => void; refreshKey?: unknown; readOnly?: boolean; disableEdit?: boolean; heading?: string; origins?: Record<string, string>;
}) {
  const [links, setLinks] = useState<Link[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const refresh = () => setRevision(value => value + 1);
    window.addEventListener("beiratio-record-links-changed", refresh);
    return () => window.removeEventListener("beiratio-record-links-changed", refresh);
  }, []);
  useEffect(() => {
    let active = true;
    setLinks(null); setError("");
    api<Link[]>(`/api/record-links/${area}/${id}`).then(rows => { if (active) setLinks(rows); })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [area, id, revision, refreshKey]);
  async function unlink(entry: Link) {
    if (!window.confirm(`Verknüpfung zu „${entry.title}“ entfernen? Beide Einträge bleiben erhalten.`)) return;
    setBusy(true); setError("");
    try {
      await api(`/api/record-links/${area}/${id}/${entry.area}/${entry.id}`, { method: "DELETE" });
      setRevision(value => value + 1);
      onChanged?.();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <section className="settings-panel record-links"><h3>{heading}</h3>
    {error && <p className="form-error" role="alert">{error}</p>}
    {links === null ? !error && <p role="status">Verknüpfungen werden geladen …</p> : links.length ? links.map(entry =>
      <div className="record-link-row" key={key(entry)}>
        <div><button className="text-button" disabled={busy || !onOpen} onClick={() => onOpen?.(entry)}>
          {areas[entry.area]}: {linkLabel(entry)}{entry.status ? ` · ${entry.status}` : ""}
        </button>{origins?.[key(entry)] && <span className="agenda-link-origin">Auch über: {origins[key(entry)]}</span>}</div>
        <div className="row-actions">
          {canPreview(entry) && onPreviewDocument && <button className="icon-button" disabled={busy} aria-label={`${linkLabel(entry)} ansehen`} title="Dokument ansehen" onClick={() => onPreviewDocument(entry.id)}><Eye size={16} /></button>}
          {!readOnly && !disableEdit && entry.can_edit && onOpen && <button className="icon-button" disabled={busy} aria-label={`${entry.title} ${entry.area === "appointments" ? "Zuordnung bearbeiten" : "bearbeiten"}`} title={entry.area === "appointments" ? "Zuordnung bearbeiten" : "Bearbeiten"} onClick={() => onOpen(entry, true)}><Edit3 size={16} /></button>}
          {!readOnly && entry.can_change && <button className="icon-button" disabled={busy} aria-label={`Verknüpfung zu ${entry.title} entfernen`} title="Verknüpfung entfernen" onClick={() => void unlink(entry)}><Unlink size={16} /></button>}
        </div>
      </div>) : <p>Keine sichtbaren Einträge verknüpft.</p>}
  </section>;
}

export function recordLinkValues(form: FormData): Partial<{ link_changes: LinkChange[] }> {
  if (!form.has("record_links_present")) return {};
  const changes: LinkChange[] = JSON.parse(String(form.get("link_changes") || "[]"));
  if (form.has("record_document_links_present")) {
    const initial: number[] = JSON.parse(String(form.get("record_document_initial_ids") || "[]"));
    const editable: number[] = JSON.parse(String(form.get("record_document_editable_ids") || "[]"));
    const selected = form.getAll("document_ids").map(Number);
    for (const id of new Set([...initial, ...selected])) {
      if (editable.includes(id) && initial.includes(id) !== selected.includes(id)) changes.push({
        area: "documents", id, linked: selected.includes(id),
      });
    }
  }
  return { link_changes: changes };
}

const pageLimit = 50;

export function RecordLinksEditor({ area, id, documents }: {
  area: Area; id: number; documents?: DocumentChoice[];
}) {
  const hasDocuments = Boolean(documents);
  const [rows, setRows] = useState<Link[] | null>(null);
  const [docs, setDocs] = useState<Link[] | null>(null);
  const [known, setKnown] = useState<Record<string, Link>>({});
  const [changes, setChanges] = useState<LinkChange[]>([]);
  const [filter, setFilter] = useState({ q: "", group: "all" });
  const [total, setTotal] = useState(0);
  const [areaIds, setAreaIds] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const latest = useRef(0);

  async function fetchPage(offset: number) {
    const params = new URLSearchParams({ options: "true", limit: String(pageLimit), offset: String(offset) });
    if (filter.q.trim()) params.set("q", filter.q.trim());
    if (filter.group !== "all") params.set("area_filter", filter.group);
    if (hasDocuments) params.set("skip_areas", "documents");
    const response = await apiResponse(`/api/record-links/${area}/${id}?${params}`);
    const list = await response.json() as Link[];
    const header = response.headers.get("X-Total-Count");
    const areaHeader = response.headers.get("X-Link-Areas");
    return { list, total: header === null ? list.filter(entry => !entry.linked).length : Number(header), areas: areaHeader === null ? null : areaHeader.split(",").filter(Boolean) };
  }
  const remember = (list: Link[]) => setKnown(current => ({ ...current, ...Object.fromEntries(list.map(entry => [key(entry), entry])) }));

  useEffect(() => {
    setChanges([]); setKnown({}); setRows(null); setError(""); setAreaIds(null);
  }, [area, id]);
  useEffect(() => {
    if (!hasDocuments) { setDocs([]); return; }
    let active = true;
    setDocs(null);
    api<Link[]>(`/api/record-links/${area}/${id}?options=true&area_filter=documents`).then(list => { if (active) setDocs(list); })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [area, id, hasDocuments]);
  useEffect(() => {
    const token = ++latest.current;
    setBusy(true);
    fetchPage(0).then(page => {
      if (token !== latest.current) return;
      setRows(page.list); setTotal(page.total); remember(page.list);
      setAreaIds(current => current ?? page.areas ?? [...new Set(page.list.map(entry => entry.area))]);
      setError("");
    }).catch(failure => { if (token === latest.current) setError(errorMessage(failure)); })
      .finally(() => { if (token === latest.current) setBusy(false); });
  }, [area, id, filter.q, filter.group, hasDocuments]);

  const loaded = rows?.filter(entry => !entry.linked).length ?? 0;
  async function loadMore() {
    const token = ++latest.current;
    setBusy(true);
    try {
      const page = await fetchPage(loaded);
      if (token !== latest.current) return;
      remember(page.list);
      setRows(current => [...(current ?? []), ...page.list.filter(entry => !entry.linked && !(current ?? []).some(value => key(value) === key(entry)))]);
      setTotal(page.total);
    } catch (failure) { if (token === latest.current) setError(errorMessage(failure)); }
    finally { if (token === latest.current) setBusy(false); }
  }

  const selected = (entry: Link) => changes.find(change => key(change) === key(entry))?.linked ?? entry.linked;
  function change(entry: Link, linked: boolean) {
    setChanges(current => [...current.filter(value => key(value) !== key(entry)),
      ...(linked === entry.linked ? [] : [{ area: entry.area, id: entry.id, linked }])]);
  }
  const asEntry = (entry: Link) => ({
    key: key(entry), label: linkLabel(entry), group: entry.area, groupLabel: areas[entry.area], status: entry.status, selected: selected(entry),
    disabled: !entry.can_change, note: entry.can_change ? undefined : "keine Bearbeitungsberechtigung für die Zuordnung",
  });
  const inPicker = (entry: Link) => !(entry.area === "documents" && hasDocuments);
  const ready = rows !== null && docs !== null;
  const documentLinks = docs ?? [];
  const onFilterChange = useCallback((q: string, group: string) => setFilter(current => current.q === q && current.group === group ? current : { q, group }), []);
  return <fieldset className="trade-options wide-field">
    <legend>Bereichsübergreifende Verknüpfungen</legend>
    <p>Zuordnungen in beiden Richtungen. Änderungen werden gemeinsam mit diesem Eintrag gespeichert; entfernte Verknüpfungen löschen keine Einträge.</p>
    <input type="hidden" name="record_links_present" value="true" />
    <input type="hidden" name="link_changes" value={JSON.stringify(changes)} />
    {error && <p className="form-error" role="alert">{error}</p>}
    {!ready && !error && <p role="status">Verknüpfungen werden geladen …</p>}
    {(!ready || error) && <input aria-label="Verknüpfungsauswahl noch nicht verfügbar" required value="" onChange={() => {}} tabIndex={-1} style={{ width: 1, height: 1 }} />}
    {ready && <>
      {documents && documentLinks.length > 0 && <>
        <input type="hidden" name="record_document_links_present" value="true" />
        <input type="hidden" name="record_document_initial_ids" value={JSON.stringify(documentLinks.filter(entry => entry.linked).map(entry => entry.id))} />
        <input type="hidden" name="record_document_editable_ids" value={JSON.stringify(documentLinks.filter(entry => entry.can_change).map(entry => entry.id))} />
        <DocumentPicker documents={documents} initialIds={documentLinks.filter(entry => entry.linked).map(entry => String(entry.id))}
          disabledIds={documentLinks.filter(entry => !entry.can_change).map(entry => String(entry.id))} />
      </>}
      <LinkPicker searchLabel="Verknüpfbare Einträge suchen" entries={rows.filter(inPicker).map(asEntry)}
        chosen={Object.values(known).filter(entry => inPicker(entry) && selected(entry)).map(asEntry)}
        remote={{
          total: total + rows.filter(entry => entry.linked && inPicker(entry)).length, hasMore: loaded < total, busy, onChange: onFilterChange, onMore: () => void loadMore(),
          groups: Object.entries(areas).filter(([value]) => (areaIds ?? []).includes(value) && !(value === "documents" && hasDocuments)) as [string, string][],
        }}
        onToggle={(entryKey, linked) => { const entry = known[entryKey] ?? rows.find(value => key(value) === entryKey); if (entry) change(entry, linked); }} />
    </>}
  </fieldset>;
}
export function RecordLinksDialog({ area, id, title, onClose, onSaved }: {
  area: Area; id: number; title: string; onClose: () => void; onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError("");
    try {
      await api(`/api/record-links/${area}/${id}`, { method: "PUT", body: JSON.stringify(recordLinkValues(new FormData(event.currentTarget))) });
      onSaved();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><form className="record-modal" role="dialog" aria-modal="true" aria-label="Verknüpfungen bearbeiten" onSubmit={save}>
    <div className="modal-heading"><h2>Verknüpfungen: {title}</h2><button className="icon-button" type="button" disabled={saving} aria-label="Schließen" title="Schließen" onClick={onClose}><X size={18} /></button></div>
    <fieldset className="modal-fields" disabled={saving}><RecordLinksEditor area={area} id={id} /></fieldset>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="modal-footer"><button className="outline-button" type="button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" disabled={saving}>Speichern</button></div>
  </form></div>;
}
