import { useState, type FormEvent } from "react";
import { api, errorMessage, type Rights } from "./api";

export function UnitImport({ rights }: { rights: Rights }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<{ created: number; updated: number }>("/api/settings/units/import", { method: "POST", body: form });
      setMessage(`${result.created} Einheiten angelegt, ${result.updated} aktualisiert.`);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  function example() {
    const url = URL.createObjectURL(new Blob(["\uFEFFName/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen;Lage;Vermietet\r\nA-01;78,25;16,3/1000;K-01;Wohnung im Erdgeschoss;Haus A, EG links;ja\r\nA-02;42;8/1000;K-02;;Haus A, EG rechts;nein\r\n"], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url; link.download = "einheiten-vorlage.csv"; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section className="panel settings-panel">
    <h2>Eigentümerstruktur importieren</h2>
    <p>CSV in UTF-8 mit Semikolon oder Komma als Trennzeichen. Pflichtspalten: Name/ID, Fläche (m²), MEAT, Kellerkennzeichnung und Bemerkungen. Zusätzliche Stammdaten: Lage (Text) und Vermietet (ja/nein, true/false oder 1/0). Bei älteren Dateien ohne diese Spalten bleiben bestehende Werte erhalten.</p>
    <p>MEAT als Zahl oder Bruch eingeben, z. B. 16,3/1000. Zähler und Nenner bleiben erhalten; Anzeige und Berichte verwenden den Bruch, die Sortierung seinen Anteil. Optional kann der Nenner separat in MEAT-Nenner stehen. Dezimalzahlen dürfen ein Komma verwenden; bei Komma als Trennzeichen Werte mit Dezimalkomma in Anführungszeichen setzen.</p>
    <p>Bestehende Einheiten werden anhand ihrer Name/ID aktualisiert, neue angelegt. Kontaktzuordnungen bleiben erhalten; nicht enthaltene Einheiten werden nicht gelöscht. Fehlerhafte Dateien werden vollständig abgelehnt.</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    <button type="button" className="outline-button" onClick={example}>CSV-Beispiel herunterladen</button>
    <form onSubmit={upload}><fieldset className="calendar-settings-fields" disabled={busy || !rights.edit}>
      <label className="form-label">CSV-Datei<input required type="file" name="file" accept=".csv,text/csv" /></label>
      <button className="primary-button" type="submit">Stammdaten importieren</button>
    </fieldset></form>
  </section>;
}
