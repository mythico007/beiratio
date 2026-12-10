import { useMemo, useState } from "react";
import { X } from "lucide-react";
import { alphabetic } from "./api";
import { ClearableInput } from "./ClearableInput";

export type DocumentChoice = { id: string; name: string; category: string; fileType: string; version: string; date: string;
  isLatest?: boolean; latestId?: string; latestVersion?: string; versionCount?: number; storageType?: string };

export function documentVersionLabel(document: Pick<DocumentChoice, "name" | "version" | "versionCount">) {
  return document.versionCount && document.versionCount > 1
    ? `${document.name} · Version ${document.version}`
    : document.name;
}

export function DocumentVersionNotice({ document, compact = false, hideVersion = false }: { document: Pick<DocumentChoice, "version" | "isLatest" | "latestVersion" | "storageType">; compact?: boolean; hideVersion?: boolean }) {
  return <>{!hideVersion && <small className={document.isLatest === false ? "document-version-warning" : undefined}>
    {!compact && "Version "}{document.version}{document.isLatest === false && ` · ${compact ? "Veraltet" : "Veraltete Version"} – aktuell: ${document.latestVersion}`}
  </small>}{hideVersion && document.isLatest === false && <small className="document-version-warning">Veraltete Version – aktuell: {document.latestVersion}</small>}{document.storageType === "onedrive" && <small className="document-version-warning">Externer OneDrive-Inhalt ist nicht als fester Dateistand archiviert.</small>}</>;
}
const pageSize = 20;
const normalize = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase("de");

export function DocumentPicker({ documents, initialIds, disabledIds = [] }: { documents: DocumentChoice[]; initialIds: string[]; disabledIds?: string[] }) {
  const [selected, setSelected] = useState<string[]>(initialIds);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [onlySelected, setOnlySelected] = useState(false);
  const [showOlder, setShowOlder] = useState(false);
  const [page, setPage] = useState(0);
  const selectedIds = new Set(selected);
  const categories = useMemo(() => [...new Set(documents.map((document) => document.category))].sort(alphabetic), [documents]);
  const filtered = useMemo(() => {
    const terms = normalize(query.trim()).split(/\s+/).filter(Boolean);
    return documents.filter((document) => (showOlder || document.isLatest !== false || selected.includes(document.id))
      && (!category || document.category === category)
      && (!onlySelected || selected.includes(document.id))
      && terms.every((term) => normalize(`${document.name} ${document.category} ${document.fileType} ${document.version} ${document.date}`).includes(term)))
      .sort((left, right) => alphabetic(left.name, right.name) || Number(left.id) - Number(right.id));
  }, [documents, query, category, onlySelected, selected, showOlder]);
  const lastPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
  const currentPage = Math.min(page, lastPage);
  const visible = filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  function toggle(id: string) {
    if (disabledIds.includes(id)) return;
    setSelected((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
  }
  return <fieldset className="document-picker wide-field"><legend>Dokumente verknüpfen (Mehrfachauswahl)</legend>
    <p>Dokumente der aktuellen WEG suchen und auswählen. Die Auswahl bleibt beim Filtern und Blättern erhalten. Entfernen löst nur die Verknüpfung.</p>
    <p>Verknüpfungen behalten den ausgewählten Versionsstand. Bei neueren Versionen die Auswahl bewusst aktualisieren.</p>
    {selected.map((id) => <input key={id} type="hidden" name="document_ids" value={id} />)}
    <div className="document-picker-filters">
      <label className="form-label">Dokumente suchen<ClearableInput type="search" value={query} onValueChange={(value) => { setQuery(value); setPage(0); }} clearLabel="Dokumentsuche löschen" placeholder="Name, Dateityp, Kategorie, Datum …" onKeyDown={(event) => { if (event.key === "Enter") event.preventDefault(); }} /></label>
      <label className="form-label">Kategorie filtern<select value={category} onChange={(event) => { setCategory(event.target.value); setPage(0); }}><option value="">Alle Kategorien</option>{categories.map((entry) => <option key={entry}>{entry}</option>)}</select></label>
    </div>
    <div className="document-picker-summary"><strong aria-live="polite">{selected.length} ausgewählt · {filtered.length} Treffer von {documents.length}</strong>
      <label className="checkbox-label"><input type="checkbox" checked={onlySelected} onChange={(event) => { setOnlySelected(event.target.checked); setPage(0); }} />Nur ausgewählte</label>
      <button type="button" className="text-button" onClick={() => { setShowOlder(value => !value); setPage(0); }}>{showOlder ? "Ältere Versionen ausblenden" : "Ältere Versionen anzeigen"}</button>
    </div>
    {selected.length > 0 && <div className="document-selection" aria-label="Ausgewählte Dokumente">{selected.map((id) => {
      const document = documents.find((entry) => entry.id === id);
      return <div key={id}>      <button type="button" className="document-chip" disabled={disabledIds.includes(id)} onClick={() => toggle(id)} aria-label={`${document ? documentVersionLabel(document) : `Dokument ${id}`} aus Auswahl entfernen`}><span>{document ? documentVersionLabel(document) : `Dokument ${id}`}{document && <DocumentVersionNotice document={document} hideVersion={Boolean(document.versionCount && document.versionCount > 1)} />}</span><X size={14} /></button>
        {document?.isLatest === false && document.latestId &&         <button type="button" className="text-button" disabled={disabledIds.includes(id) || disabledIds.includes(document.latestId)} onClick={() => setSelected(current => [...new Set(current.map(value => value === id ? document.latestId! : value))])}>Auf aktuelle Version wechseln</button>}
      </div>;
    })}</div>}
    <div className="document-picker-results">
      {visible.map((document) => <label key={document.id} className="document-option">
        <input type="checkbox" checked={selectedIds.has(document.id)} disabled={disabledIds.includes(document.id)} onChange={() => toggle(document.id)} />
        <span><strong>{documentVersionLabel(document)}</strong><small>{document.category} · {document.fileType}{document.date ? ` · ${document.date}` : ""}</small><DocumentVersionNotice document={document} hideVersion={Boolean(document.versionCount && document.versionCount > 1)} /></span>
      </label>)}
      {!visible.length && <p>{documents.length ? "Keine passenden Dokumente. Suchbegriff oder Filter ändern." : "Noch keine Dokumente vorhanden. Bitte zuerst im Dokumentenbereich hochladen."}</p>}
    </div>
    <div className="document-picker-pagination"><button type="button" className="outline-button" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Zurück</button>
      <span aria-live="polite">Seite {currentPage + 1} von {lastPage + 1}</span><button type="button" className="outline-button" disabled={currentPage >= lastPage} onClick={() => setPage(currentPage + 1)}>Weiter</button>
    </div>
  </fieldset>;
}
