import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { ArrowDown, ArrowUp, GripVertical, Settings } from "lucide-react";
import { api, errorMessage } from "./api";

export type AppointmentOptions = { days: number; limit: number; calendar_ids: string[] | null };
export type DashboardTile = { id: string; label: string; content: ReactNode | ((layout: Layout, change?: (options: AppointmentOptions) => void) => ReactNode) };
type TileSize = { columns: 3 | 4 | 6 | 12; min_height: 0 | 240 | 400 };
export type Layout = {
  stat_order: string[]; panel_order: string[]; hidden: string[]; initially_open: string[];
  contact_order: number[]; appointments: AppointmentOptions; tile_order: string[]; tile_sizes: Record<string, TileSize>;
};
const statIds = ["open", "overdue", "inspections", "documents", "projects"];
const panelIds = ["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"];
const defaults: Layout = {
  stat_order: statIds,
  panel_order: panelIds,
  hidden: [],
  initially_open: ["shortcuts", "waste", "appointments"],
  contact_order: [],
  appointments: { days: 30, limit: 5, calendar_ids: null },
  tile_order: [...statIds, ...panelIds, "item_trend"],
  tile_sizes: {},
};

export function DashboardLayout({ stats, panels }: { stats: DashboardTile[]; panels: DashboardTile[] }) {
  const [saved, setSaved] = useState<Layout | null>(null);
  const [draft, setDraft] = useState<Layout>(defaults);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dragging = useRef<string | null>(null);
  useEffect(() => {
    let active = true;
    api<Layout>("/api/dashboard/layout").then(layout => {
      if (active) { setSaved(layout); setDraft(layout); }
    }).catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, []);

  function move(id: string, target: string) {
    if (id === target) return;
    setDraft(current => {
      const order = [...current.tile_order];
      const from = order.indexOf(id), to = order.indexOf(target);
      if (from < 0 || to < 0) return current;
      order.splice(from, 1);
      order.splice(to, 0, id);
      return { ...current, tile_order: order, stat_order: order.filter(value => statIds.includes(value)),
        panel_order: order.filter(value => panelIds.includes(value)) };
    });
  }

  function changeSize(id: string, size: TileSize) {
    setDraft(current => ({ ...current, tile_sizes: { ...current.tile_sizes, [id]: size } }));
  }

  async function save() {
    setBusy(true); setError("");
    try {
      const layout = await api<Layout>("/api/dashboard/layout", { method: "PUT", body: JSON.stringify(draft) });
      setSaved(layout); setDraft(layout); setEditing(false);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  const layout = editing ? draft : saved ?? defaults;
  const tiles = [...stats, ...panels];
  const ordered = layout.tile_order.flatMap(id => {
    const tile = tiles.find(value => value.id === id);
    return tile && (editing || !layout.hidden.includes(id)) ? [tile] : [];
  });
  return <>
    <div className="dashboard-layout-toolbar">
      {!editing ? <button className="outline-button" disabled={!saved} onClick={() => { setDraft(saved!); setEditing(true); setError(""); }}>
        <Settings size={16} />Dashboard anpassen</button> : <>
        <p>Die Anordnung gilt nur für Ihr Konto und diese WEG. Kacheln ziehen oder mit den Pfeilen verschieben, Größe und Sichtbarkeit ändern. Auf kleineren Bildschirmen passt sich das Raster automatisch an.</p>
        <button className="primary-button" disabled={busy} onClick={() => void save()}>Anordnung speichern</button>
        <button className="outline-button" disabled={busy} onClick={() => setDraft(current => ({ ...defaults, contact_order: current.contact_order }))}>Standard wiederherstellen</button>
        <button className="text-button" disabled={busy} onClick={() => { setEditing(false); setError(""); }}>Abbrechen</button>
      </>}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    {!saved && !error ? <p role="status">Dashboard-Einstellungen werden geladen …</p> :
      <div className="modern-dashboard-grid">
        {ordered.map((tile, index) => {
          const size = layout.tile_sizes[tile.id] ?? { columns: statIds.includes(tile.id) ? 3 : 6, min_height: 0 };
          const style = { "--tile-columns": size.columns, "--tile-tablet-columns": statIds.includes(tile.id) && size.columns < 12 ? 6 : 12,
            "--tile-min-height": `${size.min_height}px` } as CSSProperties;
          return <div key={tile.id} style={style} className={`dashboard-tile${statIds.includes(tile.id) ? " tile-stat" : ""}${layout.hidden.includes(tile.id) ? " tile-hidden" : ""}`}
            onDragOver={event => { if (editing && !busy && dragging.current) event.preventDefault(); }}
            onDrop={event => { event.preventDefault(); if (editing && !busy && dragging.current) move(dragging.current, tile.id); dragging.current = null; }}>
            {editing && <div className="tile-controls">
              <button type="button" className="icon-button tile-drag" draggable={!busy} disabled={busy}
                aria-label={`${tile.label} verschieben`} title="Zum Verschieben ziehen oder die Pfeile verwenden"
                onDragStart={event => { dragging.current = tile.id; event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", tile.id); }}
                onDragEnd={() => { dragging.current = null; }}><GripVertical size={16} /></button>
              <label><input type="checkbox" checked={!layout.hidden.includes(tile.id)} disabled={busy}
                onChange={event => setDraft(current => ({ ...current, hidden: event.target.checked
                  ? current.hidden.filter(id => id !== tile.id) : [...current.hidden, tile.id] }))} />{tile.label}</label>
              {panelIds.includes(tile.id) && <label><input type="checkbox" checked={layout.initially_open.includes(tile.id)}
                disabled={busy || layout.hidden.includes(tile.id)}
                onChange={event => setDraft(current => ({ ...current, initially_open: event.target.checked
                  ? [...current.initially_open, tile.id] : current.initially_open.filter(id => id !== tile.id) }))} />Beim Start aufgeklappt</label>}
              <label>Breite<select aria-label={`${tile.label} Breite`} disabled={busy}
                value={size.columns} onChange={event => changeSize(tile.id, { ...size, columns: Number(event.target.value) as TileSize["columns"] })}>
                <option value={3}>Schmal</option><option value={4}>Mittel</option><option value={6}>Halbe Breite</option><option value={12}>Volle Breite</option>
              </select></label>
              <label>Mindesthöhe<select aria-label={`${tile.label} Mindesthöhe`} disabled={busy}
                value={size.min_height} onChange={event => changeSize(tile.id, { ...size, min_height: Number(event.target.value) as TileSize["min_height"] })}>
                <option value={0}>Automatisch</option><option value={240}>240 px</option><option value={400}>400 px</option>
              </select></label>
              <button type="button" className="icon-button" aria-label={`${tile.label} nach vorne`} title={`${tile.label} nach vorne`}
                disabled={busy || index === 0} onClick={() => move(tile.id, ordered[index - 1].id)}><ArrowUp size={15} /></button>
              <button type="button" className="icon-button" aria-label={`${tile.label} nach hinten`} title={`${tile.label} nach hinten`}
                disabled={busy || index === ordered.length - 1} onClick={() => move(tile.id, ordered[index + 1].id)}><ArrowDown size={15} /></button>
            </div>}
            {editing && layout.hidden.includes(tile.id) ? <div className="tile-hidden-placeholder">Kachel ausgeblendet</div> :
              typeof tile.content === "function" ? tile.content(layout, editing && !busy
                ? options => setDraft(current => ({ ...current, appointments: options })) : undefined) : tile.content}
          </div>;
        })}
      </div>}
  </>;
}
