import { useState, type FormEvent } from "react";
import { Download } from "lucide-react";
import { apiResponse, authHeaders, errorMessage } from "./api";

export function EventReportExport({ author }: { author: string }) {
  const year = new Date().getFullYear();
  const [dateFrom, setDateFrom] = useState(`${year}-01-01`);
  const [dateTo, setDateTo] = useState(`${year}-12-31`);
  const [reportAuthor, setReportAuthor] = useState(author);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const headers = authHeaders();
      headers.set("Content-Type", "application/json");
      const response = await apiResponse("/api/events/export", {
        method: "POST", headers,
        body: JSON.stringify({ date_from: dateFrom, date_to: dateTo, author: reportAuthor }),
      });
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `ereignisbericht-${dateFrom}-${dateTo}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice("PDF-Bericht wurde erstellt.");
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <form className="panel settings-panel event-report" onSubmit={download}>
    <h2>Ereignisbericht als PDF</h2>
    <p>Layout nach der Web-Berichtsvorlage: Titelblatt mit WEG und Jahr, Berichtsangaben und nach Monaten
      gegliederte Ereignisnotizen. Beide Datumsgrenzen sind eingeschlossen; maßgeblich ist das Ereignisdatum,
      nicht das Erfassungsdatum. Die Textsuche unten schränkt den PDF-Export nicht ein.</p>
    <fieldset disabled={busy} className="event-report-fields" aria-label="Berichtszeitraum und Ersteller">
      <div className="modal-fields">
        <label className="form-label">Datum von<input type="date" required value={dateFrom}
          onChange={(event) => setDateFrom(event.target.value)} /></label>
        <label className="form-label">Datum bis<input type="date" required min={dateFrom || undefined} value={dateTo}
          onChange={(event) => setDateTo(event.target.value)} /></label>
        <label className="form-label">Ersteller<input required maxLength={120} value={reportAuthor}
          onChange={(event) => setReportAuthor(event.target.value)} /></label>
      </div>
      <button className="outline-button" disabled={!dateFrom || !dateTo || dateTo < dateFrom || !reportAuthor.trim()}>
        <Download size={16} />{busy ? "Bericht wird erstellt …" : "PDF herunterladen"}
      </button>
    </fieldset>
    {error && <div className="form-error" role="alert">{error}</div>}
    {notice && <p role="status">{notice}</p>}
  </form>;
}
