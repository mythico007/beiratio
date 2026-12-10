import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Download, Eye, History, RotateCcw, X } from "lucide-react";
import { api as defaultApi, apiResponse, authHeaders, errorMessage, documentUploadLimit, validateDocumentUpload } from "./api";

export type HistoryArea = "items" | "documents" | "resolutions" | "offers" | "inspections" | "projects" | "contractors" | "communities" | "warranties" | "events" | "agenda" | "meetings" | "units";
type Revision = {
  id: number; area: HistoryArea; record_id: number; action: string; actor: string; created_at: string;
  state: Record<string, unknown> | null; digest: string; signed: boolean;
  source_provenance?: Record<string, unknown>;
};
type HistoryResponse = { revisions: Revision[]; has_more?: boolean; signed?: boolean; checkpoint_configured?: boolean; notice: string };
type Verification = {
  chain_valid: boolean; signed: boolean; checkpoint_configured: boolean; checkpoint_valid: boolean;
  errors: string[]; last_checkpoint_error: string | null;
};
export type HistoryPanelProps = {
  area: HistoryArea;
  /** null opens area history, including deleted records. */
  recordId: number | string | null;
  isAdmin: boolean;
  canEditDocuments?: boolean;
  title?: string;
  api?: typeof defaultApi;
  historyBase?: string;
  documentsBase?: string;
  downloadHeaders?: typeof authHeaders;
  onChanged: () => void | Promise<void>;
  onClose: () => void;
};
const labels: Record<string, string> = { before: "Vorheriger Zustand", create: "Angelegt", update: "Geändert", delete: "Gelöscht", import: "Importierter Dateistand" };
const pageSize = 50;

export function HistoryPanel({
  area, recordId, isAdmin, canEditDocuments = false, title = "Versionen & Historie",
  api = defaultApi, historyBase = "/api/history", documentsBase = "/api/documents",
  downloadHeaders = authHeaders, onChanged, onClose,
}: HistoryPanelProps) {
  const [data, setData] = useState<HistoryResponse | null>(null);
  const [verification, setVerification] = useState<Verification | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [offset, setOffset] = useState(0);
  const [uploadLimit, setUploadLimit] = useState(50);
  const [selected, setSelected] = useState<Revision | null>(null);
  const [confirm, setConfirm] = useState<Revision | null>(null);
  const root = useRef<HTMLElement>(null);
  const generation = useRef(0);
  const path = `${historyBase}/${area}${recordId === null ? "" : `/${recordId}`}`;

  const load = useCallback(async () => {
    const current = ++generation.current;
    setLoading(true);
    try {
      const [history, proof, limit] = await Promise.all([
        api<HistoryResponse>(`${path}?offset=${offset}&limit=${pageSize}`),
        isAdmin ? api<Verification>(`${historyBase}/verify`) : Promise.resolve(null),
        area === "documents" && canEditDocuments ? documentUploadLimit(api) : Promise.resolve(50),
      ]);
      if (current !== generation.current) return;
      setData(history);
      setVerification(proof);
      setUploadLimit(limit);
    } catch (reason) {
      if (current === generation.current) setError(errorMessage(reason));
    } finally {
      if (current === generation.current) setLoading(false);
    }
  }, [api, path, offset, historyBase, isAdmin, area, canEditDocuments]);

  useEffect(() => { setOffset(0); setSelected(null); setConfirm(null); setData(null); }, [area, recordId]);
  useEffect(() => { void load(); return () => { generation.current++; }; }, [load]);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    root.current?.focus();
    return () => previous?.focus();
  }, []);

  async function restore(revision: Revision) {
    setBusy(true);
    setError("");
    try {
      const latest = await api<HistoryResponse>(`${historyBase}/${area}/${revision.record_id}?limit=1`);
      const expected = latest.revisions[0]?.id;
      // A record-specific panel must not silently accept changes since it loaded.
      if (recordId !== null && offset === 0 && data?.revisions[0]?.id !== expected) {
        throw new Error("Datensatz wurde inzwischen geändert. Bitte Historie neu laden.");
      }
      await api(`${historyBase}/${area}/${revision.record_id}/${revision.id}/restore`, {
        method: "POST", body: JSON.stringify({ expected_revision_id: expected }),
      });
      setConfirm(null);
      await onChanged();
      await load();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (recordId === null) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const file = values.get("file");
    if (!(file instanceof File) || file.size === 0) {
      setError("Bitte eine nicht leere Datei auswählen.");
      return;
    }
    const body = new FormData();
    body.set("file", file);
    const query = new URLSearchParams({ version: String(values.get("version") ?? "") });
    if (values.get("document_date")) query.set("document_date", String(values.get("document_date")));
    setBusy(true);
    setError("");
    try {
      await validateDocumentUpload(file, api);
      await api(`${documentsBase}/${recordId}/versions?${query}`, { method: "POST", body });
      form.reset();
      setOffset(0);
      await onChanged();
      onClose();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function download(revision: Revision, preview: boolean) {
    // Open synchronously so browsers do not block the preview after await.
    const tab = preview ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    setError("");
    try {
      const response = await apiResponse(`${documentsBase}/${revision.record_id}/versions/${revision.id}/download${preview ? "?preview=true" : ""}`, { headers: downloadHeaders() });
      const url = URL.createObjectURL(await response.blob());
      if (preview && tab) tab.location.href = url;
      else {
        const link = document.createElement("a");
        link.href = url;
        link.download = String(revision.state?.original_filename ?? revision.state?.name ?? "Dokument");
        link.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (reason) { tab?.close(); setError(errorMessage(reason)); }
  }

  function handleKeys(event: React.KeyboardEvent<HTMLElement>) {
    if (event.key === "Escape" && !busy) onClose();
    if (event.key !== "Tab") return;
    const controls = root.current?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), summary, [tabindex='0']");
    if (!controls?.length) return;
    const first = controls[0], last = controls[controls.length - 1];
    if (event.shiftKey && (document.activeElement === first || document.activeElement === root.current)) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  return <div className="modal-backdrop">
    <section className="record-modal" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={root} onKeyDown={handleKeys}>
      <div className="modal-heading"><h2><History size={20} /> {title}</h2><button type="button" className="icon-button" disabled={busy} onClick={onClose} aria-label="Historie schließen" title="Historie schließen"><X size={18} /></button></div>
      <div className="modal-fields" style={{ display: "block", overflowY: "auto" }}>
        <p>{data?.notice ?? "Zustände vor Einführung der Historie sind nicht rekonstruierbar. Kein WORM-Speicher."}</p>
        <p>{(verification?.signed ?? data?.signed) ? "HMAC-signierte Historienkette." : "Keine HMAC-Signatur: AUDIT_SIGNING_KEY ist nicht konfiguriert."}</p>
        {verification && <p role="status">Kette: {verification.chain_valid ? "gültig" : "FEHLER"} · Externe Prüfpunkte: {verification.checkpoint_valid ? "gültig" : verification.checkpoint_configured ? "FEHLER / nicht verfügbar" : "nicht konfiguriert"}</p>}
        {verification?.last_checkpoint_error && <p role="alert">{verification.last_checkpoint_error}</p>}
        {!!verification?.errors.length && <p role="alert">{verification.errors.join(" ")}</p>}
        {error && <p role="alert" className="error-banner">{error}</p>}
        {loading && <p role="status">Historie wird geladen …</p>}
        {!loading && !data?.revisions.length && <p>Keine gespeicherten Zustände vorhanden.</p>}
        {data?.revisions.map((revision) => <article key={revision.id} style={{ borderBottom: "1px solid var(--border, #ddd)", padding: "12px 0" }}>
          <strong>#{revision.id} · {labels[revision.action] ?? revision.action}{recordId === null ? ` · Datensatz ${revision.record_id}` : ""}</strong>
          <p>{new Date(revision.created_at).toLocaleString("de-DE")} · {revision.actor}{revision.state?.version ? ` · Version ${String(revision.state.version)}` : ""}</p>
          {revision.source_provenance && <details><summary>Importierte Herkunft: ursprüngliche Signatur nicht verifiziert</summary>
            <p>Der lokale Prüfdigest verankert nur das übernommene Paket, nicht die Echtheit der fremden Originalhistorie.</p>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(revision.source_provenance, null, 2)}</pre>
          </details>}
          {revision.state && <>
            <button type="button" className="outline-button" onClick={() => setSelected(selected?.id === revision.id ? null : revision)}>Zustand {selected?.id === revision.id ? "ausblenden" : "anzeigen"}</button>{" "}
            {area === "documents" && <><button type="button" className="outline-button" onClick={() => void download(revision, false)}><Download size={14} /> Herunterladen</button>{" "}
              <button type="button" className="outline-button" onClick={() => void download(revision, true)}><Eye size={14} /> Ansehen</button>{" "}</>}
            {isAdmin && <button type="button" className="outline-button" disabled={busy || verification?.chain_valid === false} onClick={() => setConfirm(revision)}><RotateCcw size={14} /> Wiederherstellen</button>}
          </>}
          {selected?.id === revision.id && <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(revision.state, null, 2)}</pre>}
        </article>)}
        <div className="modal-footer">
          <button type="button" className="outline-button" disabled={busy || loading || offset === 0} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Zurück</button>
          <span>Seite {offset / pageSize + 1}</span>
          <button type="button" className="outline-button" disabled={busy || loading || !(data?.has_more ?? data?.revisions.length === pageSize)} onClick={() => setOffset(offset + pageSize)}>Weiter</button>
        </div>
        {confirm && <div role="alertdialog" aria-label="Wiederherstellung bestätigen">
          <p>Revision #{confirm.id} {area === "documents" ? "als neue Dokumentversion wiederherstellen? Bestehende Versionen und ihre Verknüpfungen bleiben unverändert." : "als aktuellen Zustand wiederherstellen? Der aktuelle Zustand bleibt in der Historie."} Fehlende oder fremde Verknüpfungen verhindern die Wiederherstellung.</p>
          <button type="button" className="outline-button" disabled={busy} onClick={() => setConfirm(null)}>Abbrechen</button>{" "}
          <button type="button" className="primary-button" disabled={busy || loading} onClick={() => void restore(confirm)}>Jetzt wiederherstellen</button>
        </div>}
        {area === "documents" && recordId !== null && canEditDocuments && <form onSubmit={upload}>
          <h3>Neue Dateiversion hochladen</h3>
          <p>Die neue Version erhält eine eigene Dokument-ID. Bestehende Verknüpfungen bleiben beim bisherigen Stand; alte Dateien werden nicht überschrieben.</p>
          <label className="form-label">Versionsbezeichnung<input name="version" required maxLength={30} disabled={busy} /></label>
          <label className="form-label">Dokumentdatum<input name="document_date" type="date" disabled={busy} /></label>
          <label className="form-label">Datei (maximal {uploadLimit} MiB)<input name="file" type="file" required accept=".pdf,.docx,.xlsx,.jpg,.jpeg,.png" disabled={busy} /></label>
          <button type="submit" className="primary-button" disabled={busy}>Neue Version speichern</button>
        </form>}
      </div>
      <div className="modal-footer"><button type="button" className="outline-button" disabled={busy || loading} onClick={() => { setError(""); void load(); }}>Neu laden / prüfen</button><button type="button" className="primary-button" disabled={busy} onClick={onClose}>Schließen</button></div>
    </section>
  </div>;
}
