import { useEffect, useState } from "react";
import { api, errorMessage } from "./api";

type MailTarget = { id: number; number: string | null; title: string };

export function MailAssignmentActions({ id, subject, workItemId, items, onChanged }: {
  id: number; subject: string; workItemId: number | null; items?: MailTarget[];
  onChanged: () => void | Promise<void>;
}) {
  const [editing, setEditing] = useState(!workItemId);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [targets, setTargets] = useState<MailTarget[] | null>(items ?? null);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (items) { setTargets(items); return; }
    if (!editing) return;
    let active = true;
    api<MailTarget[]>("/api/items").then(rows => { if (active) setTargets(rows); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [items, editing]);
  async function save(remove: boolean) {
    setBusy(true); setError(""); setMessage("");
    try {
      await api(`/api/settings/mail-imports/${id}`, remove
        ? { method: "DELETE" }
        : { method: "PUT", body: JSON.stringify({ work_item_id: Number(selected) }) });
      setEditing(false); setConfirmRemove(false); setSelected("");
      await onChanged();
      setMessage(remove ? "Zuordnung entfernt. E-Mail und Dateien bleiben gespeichert." : "E-Mail und Anhänge zugeordnet.");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  return <div className="mail-assignment-actions">
    {!editing && !confirmRemove && <div className="row-actions">
      <button type="button" className="text-button" disabled={busy} onClick={() => { setEditing(true); setError(""); setMessage(""); }}>
        {workItemId ? "Zuordnung ändern" : "Zuordnen"}
      </button>
      {workItemId && <button type="button" className="text-button delete-link" disabled={busy} onClick={() => { setConfirmRemove(true); setError(""); setMessage(""); }}>Zuordnung entfernen</button>}
    </div>}
    {editing && <>
      <label className="form-label">{workItemId ? "Anderen Vorgang auswählen" : "Manuell zuordnen"}
        <select aria-label={`Vorgang für ${subject}`} value={selected} disabled={busy || targets === null} onChange={event => setSelected(event.target.value)}>
          <option value="">{targets === null ? "Vorgänge werden geladen …" : "Vorgang auswählen"}</option>
          {targets?.filter(item => item.id !== workItemId).map(item =>
            <option key={item.id} value={item.id}>{item.number ? `${item.number} · ` : ""}{item.title}</option>)}
        </select>
      </label>
      <p>E-Mail und importierte Anhänge werden gemeinsam zugeordnet.</p>
      <div className="row-actions">
        <button type="button" className="text-button" disabled={busy || !selected} onClick={() => void save(false)}>{busy ? "Wird gespeichert …" : workItemId ? "Zuordnung ändern" : "Zuordnen"}</button>
        <button type="button" className="text-button" disabled={busy} onClick={() => setEditing(false)}>Abbrechen</button>
      </div>
    </>}
    {confirmRemove && <>
      <p>Zuordnung dieser E-Mail und ihrer importierten Anhänge entfernen? E-Mail und Dateien bleiben gespeichert.</p>
      <div className="row-actions">
        <button type="button" className="text-button delete-link" disabled={busy} onClick={() => void save(true)}>Entfernen bestätigen</button>
        <button type="button" className="text-button" disabled={busy} onClick={() => setConfirmRemove(false)}>Abbrechen</button>
      </div>
    </>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
  </div>;
}
