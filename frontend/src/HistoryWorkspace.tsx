import { useEffect, useState } from "react";
import { api, areas, errorMessage } from "./api";
import { HistoryPanel, type HistoryArea } from "./HistoryPanel";

type Verification = { chain_valid: boolean; signed: boolean; checkpoint_configured: boolean; checkpoint_valid: boolean; revision_count: number; errors: string[]; last_checkpoint_error: string | null; notice: string };

export function HistoryWorkspace({ onChanged }: { onChanged: () => void }) {
  const [status, setStatus] = useState<Verification | null>(null);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<HistoryArea | null>(null);
  async function load() {
    setError("");
    try { setStatus(await api<Verification>("/api/history/verify")); }
    catch (failure) { setError(errorMessage(failure)); }
  }
  useEffect(() => { void load(); }, []);
  const options: { area: HistoryArea; label: string }[] = [
    { area: "communities", label: "WEG-Stammdaten" },
    ...(["documents", "items", "resolutions", "offers", "inspections", "projects", "contractors", "warranties", "events", "agenda", "meetings", "units"] as const)
      .map(area => ({ area, label: areas[area] })),
  ];
  return <section className="panel settings-panel"><h2>Historie & Archivprüfung</h2>
    <p>Frühere Stände einschließlich gelöschter Datensätze anzeigen und als Administrator wiederherstellen. Wiederherstellung erzeugt einen neuen protokollierten Stand. Alte Dateiversionen bleiben aufbewahrt; dies ist kein Papierkorb mit automatischer Löschfrist.</p>
    {status && <><p>Historienkette: <strong>{status.chain_valid ? "gültig" : "FEHLER"}</strong> · {status.revision_count} Revisionen · Signatur: <strong>{status.signed ? "HMAC aktiv" : "nicht konfiguriert"}</strong></p>
      <p>Externe Prüfnachweise: <strong>{!status.checkpoint_configured ? "nicht konfiguriert" : status.checkpoint_valid ? "gültig" : "FEHLER / nicht verfügbar"}</strong></p>
      <p>{status.notice}</p>{status.last_checkpoint_error && <p role="alert">{status.last_checkpoint_error}</p>}
      {status.errors.map((message, index) => <p className="form-error" role="alert" key={index}>{message}</p>)}
    </>}
    <p>AUDIT_SIGNING_KEY muss unabhängig vom Sitzungsschlüssel geschützt werden. AUDIT_CHECKPOINT_DIR benötigt eine getrennt geschützte, vorhandene und beschreibbare Ablage. Ohne externe, unabhängig gesicherte Nachweise besteht keine vollständige Manipulationsschutz-Zusage; kein WORM-Speicher.</p>
    <button className="outline-button" onClick={() => void load()}>Archiv erneut prüfen</button>
    <div className="settings-cards">{options.map(option => <button className="settings-card" key={option.area} onClick={() => setTarget(option.area)}>{option.label} – Historie und gelöschte Einträge</button>)}</div>
    {target && <HistoryPanel area={target} recordId={null} isAdmin onClose={() => setTarget(null)} onChanged={() => { onChanged(); void load(); }} />}
    {error && <p className="form-error" role="alert">{error}</p>}
  </section>;
}
