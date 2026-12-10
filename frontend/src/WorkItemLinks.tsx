import { useEffect, useState } from "react";
import { LinkPicker } from "./LinkPicker";
import { api, errorMessage, type Area } from "./api";

type WorkItem = { id: number; title: string; number: string | null };
export type LinkedActivity = { area: Area; id: number; title: string; status: string };
const labels: Partial<Record<Area, string>> = {
  projects: "Projekt", warranties: "Gewährleistung", offers: "Angebot",
  inspections: "Prüfung / Wartung", resolutions: "Beschluss", events: "Ereignisnotiz",
  agenda: "Tagesordnungspunkt", meetings: "Besprechungspunkt", appointments: "Termin", documents: "Dokument",
  contractors: "Handwerker / Firma",
};

export function WorkItemPicker({ initialIds = [], legacyNumbers = [], canCreate = false, defaultCreate = false }: {
  initialIds?: number[]; legacyNumbers?: string[]; canCreate?: boolean; defaultCreate?: boolean;
}) {
  const [items, setItems] = useState<WorkItem[]>([]);
  const [selected, setSelected] = useState(initialIds);
  const [mode, setMode] = useState(initialIds.length || legacyNumbers.length ? "existing" : defaultCreate && canCreate ? "new" : "none");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    api<WorkItem[]>("/api/items").then(rows => {
      if (active) {
        setItems(rows);
        setSelected(current => [...new Set([...current, ...rows.filter(row => row.number && legacyNumbers.includes(row.number)).map(row => row.id)])]);
      }
    }).catch(reason => { if (active) setError(errorMessage(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);
  return <fieldset className="trade-options wide-field">
    <legend>Vorgänge verknüpfen</legend>
    <label className="form-label">Vorgangszuordnung<select aria-label="Vorgangszuordnung" value={mode} onChange={event => setMode(event.target.value)}>
      <option value="none">Ohne Vorgang speichern</option>
      <option value="existing">Bestehende Vorgänge verknüpfen</option>
      {canCreate && <option value="new">Neuen Vorgang mit diesem Eintrag anlegen</option>}
    </select></label>
    <input type="hidden" name="create_work_item" value={mode === "new" ? "true" : "false"} />
    <input type="hidden" name="work_item_links_present" value="true" />
    {loading && <p role="status">Vorgänge werden geladen …</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {mode === "existing" && (loading || error) && <input aria-label="Vorgangsauswahl noch nicht verfügbar" required value="" onChange={() => {}} tabIndex={-1} style={{ width: 1, height: 1 }} />}
    {mode === "new" && <p>Ein offener Vorgang übernimmt Titel, Beschreibung, Verantwortlichkeit und Frist, soweit vorhanden. Eintrag und Vorgang werden gemeinsam gespeichert.</p>}
    {mode === "existing" && <>
      <LinkPicker searchLabel="Vorgänge suchen" searchPlaceholder="Titel oder Vorgangsnummer" noun="Vorgängen" emptyText="Noch keine Vorgänge in dieser WEG vorhanden."
        entries={items.map(item => ({ key: String(item.id), label: `${item.number || `#${item.id}`} – ${item.title}`, selected: selected.includes(item.id) }))}
        onToggle={(entryKey, checked) => setSelected(current => checked ? [...new Set([...current, Number(entryKey)])] : current.filter(id => id !== Number(entryKey)))} />
      {selected.map(id => <input key={id} type="hidden" name="work_item_ids" value={id} />)}
    </>}
  </fieldset>;
}

export function workItemLinkValues(form: FormData): Partial<{ work_item_ids: number[]; create_work_item: boolean }> {
  return form.has("work_item_links_present") ? {
    work_item_ids: form.getAll("work_item_ids").map(Number),
    create_work_item: form.get("create_work_item") === "true",
  } : {};
}

export function LinkedWorkItems({ ids, legacyNumbers = [], onOpen }: {
  ids: number[]; legacyNumbers?: string[]; onOpen?: (id: number) => void;
}) {
  const [items, setItems] = useState<WorkItem[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<WorkItem[]>("/api/items").then(rows => { if (active) setItems(rows); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, []);
  const linked = items.filter(item => ids.includes(item.id) || Boolean(item.number && legacyNumbers.includes(item.number)));
  return <div><h3>Verknüpfte Vorgänge</h3>
    {error ? <p className="form-error" role="alert">{error}</p> : linked.length ? linked.map(item =>
      <div key={item.id}><button className="text-button" disabled={!onOpen} onClick={() => onOpen?.(item.id)}>{item.number || `#${item.id}`} – {item.title}</button></div>)
      : <p>Keine Vorgänge verknüpft.</p>}
  </div>;
}

export function WorkItemActivities({ id, onOpen }: { id: number; onOpen: (activity: LinkedActivity) => void }) {
  const [activities, setActivities] = useState<LinkedActivity[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<LinkedActivity[]>(`/api/items/${id}/activities`).then(rows => { if (active) setActivities(rows); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [id]);
  return <section className="settings-panel"><h3>Verknüpfte Aktivitäten</h3>
    {error ? <p className="form-error" role="alert">{error}</p> : activities === null ? <p>Aktivitäten werden geladen …</p>
      : !activities.length ? <p>Keine sichtbaren Aktivitäten verknüpft.</p> : activities.map(activity =>
        <div key={`${activity.area}-${activity.id}`}><button className="text-button" onClick={() => onOpen(activity)}>
          {labels[activity.area] || activity.area}: {activity.title}{activity.status ? ` · ${activity.status}` : ""}
        </button></div>)}
  </section>;
}
