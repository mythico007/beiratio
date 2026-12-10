import { useState } from "react";
import { api, errorMessage } from "./api";

export function MailBodyEditor({ id, body, onChanged }: { id: number; body: string; onChanged: () => void | Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(body);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    setBusy(true); setError("");
    try {
      await api(`/api/mail-imports/${id}`, { method: "PATCH", body: JSON.stringify({ body: text, expected_body: body }) });
      setEditing(false);
      await onChanged();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <div className="mail-body-editor">
    {!editing ? <button type="button" className="text-button" onClick={() => { setText(body); setError(""); setEditing(true); }}>E-Mail-Text bearbeiten</button> : <>
      <p>Nur die importierte Kopie wird geändert; die Originalnachricht im Postfach bleibt unverändert.</p>
      <label className="form-label">E-Mail-Text<textarea rows={8} maxLength={100000} value={text} disabled={busy} onChange={event => setText(event.target.value)} /></label>
      <div className="row-actions">
        <button type="button" className="text-button" disabled={busy} onClick={() => void save()}>{busy ? "Wird gespeichert …" : "E-Mail-Text speichern"}</button>
        <button type="button" className="text-button" disabled={busy} onClick={() => { setEditing(false); setError(""); }}>Abbrechen</button>
      </div>
    </>}
    {error && <p className="form-error" role="alert">{error}</p>}
  </div>;
}
