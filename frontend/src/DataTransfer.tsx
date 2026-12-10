import { FormEvent, useState } from "react";
import { ArrowDownToLine, Upload } from "lucide-react";
import { api, apiResponse, errorMessage, type Community, type CommunityChoice } from "./api";

const MAX_BYTES = 250 * 1024 * 1024;

export function DataTransfer({ community, onImported }: {
  community: Pick<Community, "id" | "name">; onImported: (community: CommunityChoice) => void;
}) {
  const [name, setName] = useState(`${community.name} (Import)`.slice(0, 180));
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [legacyTimezoneEnabled, setLegacyTimezoneEnabled] = useState(false);
  const [legacyTimezone, setLegacyTimezone] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function download() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const response = await apiResponse("/api/settings/data-export");
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `beiratio-weg-${community.id}-${new Date().toISOString().slice(0, 10)}.zip`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      setMessage("Export erstellt und zum Download übergeben.");
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function importArchive(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !confirmed) return;
    setError("");
    setMessage("");
    if (file.size > MAX_BYTES) {
      setError("Das Importarchiv darf höchstens 250 MiB groß sein.");
      return;
    }
    setBusy(true);
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("name", name);
      if (legacyTimezoneEnabled) body.append("legacy_meter_timezone", legacyTimezone.trim());
      const created = await api<Community>("/api/settings/data-import", { method: "POST", body });
      onImported({ ...created, active: created.active ?? true });
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel settings-panel">
    <h2>Datenexport & Import</h2>
    <h3>Aktuelle WEG exportieren</h3>
    <p><strong>{community.name}</strong>: Stammdaten und Abfallkalender-Einstellungen, Zähler und Zählerstände mit Bildern, Dokumente mit aktuellen und archivierten Dateien (auch gelöschter Dokumente), Vorgänge, Beschlüsse, Angebote, Prüfungen & Wartungen, Gewährleistungen, Projekte, Ereignisnotizen und zugeordnete Handwerker & Firmen.</p>
    <p>ZIP-Austauschformat mit Prüfsummen. Nicht enthalten: Benutzer, Passwörter, Gruppen, Benutzerzuordnungen, Berichtsvorlagen, Versandprotokolle, Fachdatenhistorie außer Dokumentversionen und globale Auswahllisten/Rechte. Erinnerungen sind nach Import deaktiviert und ohne Empfänger. Das Archiv enthält vertrauliche Daten und ist nicht verschlüsselt – sicher aufbewahren und übertragen.</p>
    <button type="button" className="outline-button" disabled={busy} onClick={download}><ArrowDownToLine size={16} />{busy ? "Bitte warten …" : "WEG als ZIP exportieren"}</button>
    <h3>Als neue WEG importieren</h3>
    <p>Nur Beiratio-WEG-Exporte (Formatversion 1, 2 oder 3). Die Messzeit-Zeitzone muss mit der Zielinstallation übereinstimmen. Vorhandene Daten bleiben unverändert. Firmen werden als eigene Kontakte kopiert und nur der neuen WEG zugeordnet; Verknüpfungen innerhalb des Archivs bleiben erhalten. Benutzerzugriff anschließend unter „Benutzer & Rollen“ vergeben. Frühere Verantwortliche bleiben als Namen erhalten.</p>
    <p>Importierte Originalsignaturen bleiben unverifizierte Herkunftsangaben; ein lokaler Digest verankert das übernommene Paket.</p>
    <p>Grenzen: 250 MiB ZIP und entpackter Inhalt, 240 MiB Dokumentdateien und Zählerbilder, 10 MiB Metadaten, 10.000 Datensätze einschließlich Dateiständen und bis 250 MiB je archivierter Datei. Zählerbilder dürfen einzeln höchstens 10 MiB groß sein. Die konfigurierbare Uploadgrenze beschränkt nicht die Übernahme vorhandener Dateistände. Für vollständige Systemsicherungen Datenbank, Uploads, Konfiguration/Schlüssel und passende Archivprüfpunkte gemeinsam sichern.</p>
    <form onSubmit={importArchive}>
      <label className="form-label">Beiratio-WEG-Archiv<input type="file" accept=".zip,application/zip" required disabled={busy} onChange={(event) => { setFile(event.target.files?.[0] ?? null); setConfirmed(false); setLegacyTimezoneEnabled(false); setLegacyTimezone(""); setError(""); setMessage(""); }} /></label>
      <label className="form-label">Name der neuen WEG<input required maxLength={180} value={name} disabled={busy} onChange={(event) => setName(event.target.value)} /></label>
      <label className="checkbox-label"><input type="checkbox" checked={legacyTimezoneEnabled} disabled={busy} onChange={event => setLegacyTimezoneEnabled(event.target.checked)} />Bei älterem Archiv ohne Zeitzonenangabe die ursprüngliche Messzeit-Zeitzone bestätigen</label>
      {legacyTimezoneEnabled && <label className="form-label">Ursprüngliche Messzeit-Zeitzone (z. B. Europe/Berlin)<input required maxLength={128} value={legacyTimezone} disabled={busy} onChange={event => setLegacyTimezone(event.target.value)} /></label>}
      <label className="checkbox-label"><input type="checkbox" required checked={confirmed} disabled={busy} onChange={(event) => setConfirmed(event.target.checked)} />Ich vertraue der Herkunft des Archivs und möchte dessen Daten als neue WEG übernehmen.</label>
      <button type="submit" className="primary-button" disabled={busy || !file || !confirmed}>{busy ? "Bitte warten …" : <><Upload size={16} />Importieren und neue WEG auswählen</>}</button>
    </form>
    {error && <div className="form-error" role="alert">{error}</div>}
    {message && <p className="settings-success" role="status">{message}</p>}
  </section>;
}
