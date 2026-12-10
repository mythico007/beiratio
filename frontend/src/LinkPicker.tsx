import { useEffect, useState } from "react";
import { X } from "lucide-react";

export type PickerEntry = {
  key: string; label: string; selected: boolean; disabled?: boolean;
  group?: string; groupLabel?: string; status?: string | null; note?: string;
};

// With `remote`, the server searches and pages the entries; the picker only reports filter changes.
export type RemotePaging = {
  total: number; hasMore: boolean; busy: boolean; groups: [string, string][];
  onChange: (query: string, group: string) => void; onMore: () => void;
};

const pageSize = 50;

export function LinkPicker({ entries, chosen: chosenEntries, remote, onToggle, searchLabel = "Einträge suchen", searchPlaceholder, noun = "Einträgen", emptyText = "Keine weiteren sichtbaren Einträge verfügbar." }: {
  entries: PickerEntry[]; chosen?: PickerEntry[]; remote?: RemotePaging; onToggle: (key: string, selected: boolean) => void;
  searchLabel?: string; searchPlaceholder?: string; noun?: string; emptyText?: string;
}) {
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState("all");
  const [onlySelected, setOnlySelected] = useState(false);
  const [limit, setLimit] = useState(pageSize);
  const onRemoteChange = remote?.onChange;
  useEffect(() => {
    if (!onRemoteChange) return;
    const timer = setTimeout(() => onRemoteChange(query, group), query ? 250 : 0);
    return () => clearTimeout(timer);
  }, [query, group, onRemoteChange]);
  const groups = remote ? remote.groups : [...new Map(entries.filter(entry => entry.group).map(entry => [entry.group!, entry.groupLabel ?? entry.group!]))];
  const chosen = chosenEntries ?? entries.filter(entry => entry.selected);
  const needle = query.toLocaleLowerCase("de");
  const matches = (remote && onlySelected ? chosen : entries).filter(entry => (group === "all" || entry.group === group) && (!onlySelected || entry.selected)
    && `${entry.groupLabel ?? ""} ${entry.label} ${entry.status ?? ""}`.toLocaleLowerCase("de").includes(needle));
  const shown = remote ? matches : matches.slice(0, limit);
  const reset = () => setLimit(pageSize);
  const total = remote ? remote.total : entries.length;
  return <>
    <div className="record-links-filters">
      <label className="form-label">{searchLabel}<input type="search" value={query} placeholder={searchPlaceholder}
        onChange={event => { setQuery(event.target.value); reset(); }} onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }} /></label>
      {groups.length > 1 && <label className="form-label">Bereich<select value={group} onChange={event => { setGroup(event.target.value); reset(); }}>
        <option value="all">Alle Bereiche</option>
        {groups.map(([value, label]) => <option key={value} value={value}>{label}{remote ? "" : ` (${entries.filter(entry => entry.group === value).length})`}</option>)}
      </select></label>}
      <label className="checkbox-label"><input type="checkbox" checked={onlySelected} onChange={event => { setOnlySelected(event.target.checked); reset(); }} />Nur zugeordnete anzeigen</label>
    </div>
    <p className="record-links-summary" role="status">{chosen.length} zugeordnet · {matches.length} von {total} {noun} angezeigt{remote?.busy ? " …" : ""}</p>
    {chosen.length > 0 && <div className="record-links-chosen" aria-label="Zugeordnete Einträge">{chosen.map(entry =>
      <span className="record-links-chip" key={entry.key}><span>{entry.groupLabel ? `${entry.groupLabel}: ` : ""}{entry.label}</span>
        {!entry.disabled && <button type="button" className="icon-button" aria-label={`Zuordnung zu ${entry.label} entfernen`} title="Zuordnung entfernen" onClick={() => onToggle(entry.key, false)}><X size={14} /></button>}</span>)}</div>}
    <div className="record-links-results">
      {shown.map(entry => <label className="checkbox-label" key={entry.key}><input type="checkbox" checked={entry.selected} disabled={entry.disabled}
        aria-label={`${entry.label}${entry.note ? ` – ${entry.note}` : ""}`} onChange={event => onToggle(entry.key, event.target.checked)} />
        <span>{entry.groupLabel && <><strong>{entry.groupLabel}</strong> · </>}{entry.label}{entry.status ? ` · ${entry.status}` : ""}{entry.note ? ` – ${entry.note}` : ""}</span></label>)}
      {!matches.length && !remote?.busy && <p>{total ? "Keine passenden Einträge gefunden." : emptyText}</p>}
    </div>
    {remote
      ? remote.hasMore && !onlySelected && <button type="button" className="outline-button" disabled={remote.busy} onClick={remote.onMore}>Weitere anzeigen</button>
      : matches.length > shown.length && <button type="button" className="outline-button" onClick={() => setLimit(value => value + pageSize)}>Weitere anzeigen ({matches.length - shown.length} übrig)</button>}
  </>;
}
