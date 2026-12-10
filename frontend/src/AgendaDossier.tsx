import { useEffect, useRef, useState } from "react";
import { api, areas, errorMessage } from "./api";
import type { LinkedActivity } from "./WorkItemLinks";
import { MailAssignmentActions } from "./MailAssignmentActions";
import { MailBodyEditor } from "./MailBodyEditor";

type Link = LinkedActivity & {
  number?: string | null; version?: string | null; version_count?: number;
  is_latest?: boolean; latest_version?: string | null;
};
type Mail = {
  id: number; subject: string; sender: string; received_at: string; body: string;
  forwarded: boolean; original_sender: string; work_item_id: number;
};
type Related = { entry: Link; sources: Link[] };
type Dossier = { items: Link[]; entries: Related[]; mails: Mail[]; errors: string[] };

export function AgendaDossier({ id, refreshKey, onOpen, onDirectSources, canManageMail, onMailChanged }: {
  id: number; refreshKey: unknown; onOpen: (entry: LinkedActivity) => void; onDirectSources: (origins: Record<string, string>) => void;
  canManageMail: boolean; onMailChanged: () => void | Promise<void>;
}) {
  const [data, setData] = useState<Dossier | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const scope = useRef<number | null>(null);
  useEffect(() => {
    let active = true;
    // Keep the current content while reloading the same agenda item, so opened mails stay open.
    if (scope.current !== id) setData(null);
    scope.current = id;
    setError(""); onDirectSources({});
    async function load() {
      const direct = await api<Link[]>(`/api/record-links/agenda/${id}`);
      const items = direct.filter(entry => entry.area === "items");
      const results: {
        item: Link; links: PromiseSettledResult<Link[]>; mails: PromiseSettledResult<Mail[]>;
      }[] = [];
      let next = 0;
      async function worker() {
        while (active && next < items.length) {
          const item = items[next++];
          const [links, mails] = await Promise.allSettled([
            api<Link[]>(`/api/record-links/items/${item.id}`),
            api<Mail[]>(`/api/items/${item.id}/mail-imports`),
          ]);
          results.push({ item, links, mails });
        }
      }
      await Promise.all(Array.from({ length: Math.min(items.length, 4) }, () => worker()));
      results.sort((left, right) => items.indexOf(left.item) - items.indexOf(right.item));
      const entries = new Map<string, Related>(), mails: Mail[] = [], errors: string[] = [];
      for (const result of results) {
        if (result.links.status === "rejected") errors.push(`Verknüpfungen zu ${result.item.title}: ${errorMessage(result.links.reason)}`);
        else for (const entry of result.links.value) {
          if (entry.area === "agenda" && entry.id === id) continue;
          const key = `${entry.area}-${entry.id}`;
          const related = entries.get(key);
          if (related) related.sources.push(result.item);
          else entries.set(key, { entry, sources: [result.item] });
        }
        if (result.mails.status === "rejected") errors.push(`E-Mails zu ${result.item.title}: ${errorMessage(result.mails.reason)}`);
        else mails.push(...result.mails.value);
      }
      if (active) {
        const origins: Record<string, string> = {};
        for (const [key, related] of entries) {
          if (direct.some(link => `${link.area}-${link.id}` === key)) {
            origins[key] = related.sources.map(item => `${item.number || `#${item.id}`} – ${item.title}`).join(", ");
            entries.delete(key);
          }
        }
        onDirectSources(origins);
        setData({ items, entries: [...entries.values()], mails, errors });
      }
    }
    void load().catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [id, refreshKey, onDirectSources, revision]);

  const itemLabel = (item: Link) => `${item.number || `#${item.id}`} – ${item.title}`;
  return <section className="settings-panel agenda-dossier">
    <h3>Vorgangsakte</h3>
    <p>Einträge und importierte E-Mails über die verknüpften Vorgänge. Angezeigt werden nur sichtbare Einträge.</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    {!data && !error && <p role="status">Vorgangsakte wird geladen …</p>}
    {data && <>
      {data.errors.map((message, index) => <p className="form-error" role="alert" key={index}>{message}</p>)}
      {!data.items.length ? <p>Keine sichtbaren Vorgänge verknüpft.</p> : <>
        <div className="agenda-dossier-group"><h4>Vorgänge ({data.items.length})</h4>
          {data.items.map(item => <div key={item.id}><button className="text-button" onClick={() => onOpen(item)}>
            {itemLabel(item)}{item.status ? ` · ${item.status}` : ""}
          </button></div>)}
        </div>
        {Object.entries(areas).map(([area, label]) => {
          const entries = data.entries.filter(value => value.entry.area === area);
          return entries.length ? <div className="agenda-dossier-group" key={area}><h4>{label} ({entries.length})</h4>
            {entries.map(({ entry, sources }) => <div className="agenda-dossier-entry" key={`${entry.area}-${entry.id}`}>
              <button className="text-button" onClick={() => onOpen(entry)}>
                {entry.title}{entry.area === "documents" && (entry.version_count ?? 0) > 1
                  ? ` · Version ${entry.version}${entry.is_latest === false ? ` · Veraltet – aktuell: ${entry.latest_version}` : ""}` : ""}
                {entry.status ? ` · ${entry.status}` : ""}
              </button>
              <span>Über: {sources.map(itemLabel).join(", ")}</span>
            </div>)}
          </div> : null;
        })}
        <div className="agenda-dossier-group"><h4>Importierte E-Mails ({data.mails.length})</h4>
          {!data.mails.length && <p>Keine sichtbaren importierten E-Mails zugeordnet.</p>}
          {data.mails.map(mail => {
            const date = mail.received_at ? new Date(mail.received_at) : null;
            const source = data.items.find(item => item.id === mail.work_item_id);
            return <details className="work-item-email" key={mail.id}>
              <summary><span className="work-item-email-heading"><strong>{mail.subject || "(Ohne Betreff)"}</strong>
                <span>{mail.sender || "Unbekannter Absender"} · {date && !Number.isNaN(date.getTime()) ? date.toLocaleString("de-DE") : "Datum unbekannt"}
                  {(mail.forwarded || mail.original_sender) && ` · Ursprünglicher Absender: ${mail.original_sender || "nicht ermittelt"}`}</span>
                {source && <span>Über: {itemLabel(source)}</span>}
              </span></summary>
              <div className="work-item-email-body" tabIndex={0} role="region" aria-label={`Nachricht: ${mail.subject}`}>
                {mail.body || "(Kein Nachrichtentext)"}
              </div>
              {canManageMail && <><MailBodyEditor id={mail.id} body={mail.body} onChanged={async () => {
                await onMailChanged(); setRevision(value => value + 1);
              }} /><MailAssignmentActions id={mail.id} subject={mail.subject} workItemId={mail.work_item_id} onChanged={async () => {
                await onMailChanged(); setRevision(value => value + 1);
              }} /></>}
            </details>;
          })}
        </div>
      </>}
    </>}
  </section>;
}
