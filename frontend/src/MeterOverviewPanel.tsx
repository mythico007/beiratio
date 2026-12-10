import type { FormEvent } from "react";
import { number, type MeterOverview } from "./meterShared";

export function MeterOverviewPanel({ overview, rows, from, to, setFrom, setTo, busy, onSubmit }: {
  overview: MeterOverview | null; rows: MeterOverview["meters"]; from: string; to: string;
  setFrom: (value: string) => void; setTo: (value: string) => void; busy: boolean; onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return <section className="panel meter-overview">
    <div className="panel-heading"><div><h2>Zählerübersicht</h2>
      <p>Ablesedifferenzen nach Zählerdatum; der Starttag ist ausgeschlossen, der Endtag eingeschlossen. Wechselzähler werden zusammengerechnet.</p>
    </div></div>
    <form className="meter-form meter-overview-filter" onSubmit={onSubmit}>
      <label className="form-label">Von<input type="date" required value={from} onChange={event => setFrom(event.target.value)} /></label>
      <label className="form-label">Bis<input type="date" required value={to} onChange={event => setTo(event.target.value)} /></label>
      <button className="primary-button" disabled={busy}>Übersicht berechnen</button>
    </form>
    {overview && <p className="muted-text">Auswertung {new Date(`${overview.date_from}T00:00:00`).toLocaleDateString("de-DE")} bis {new Date(`${overview.date_to}T00:00:00`).toLocaleDateString("de-DE")}</p>}
    {overview && (rows.length ? <div className="meter-overview-results">
      {rows.map(row => <article className="meter-overview-row" key={row.meter_id}>
        <div><strong>{row.name}</strong><span>{row.meter_type} · {row.meter_number ? `Nr. ${row.meter_number}` : "ohne Zählernummer"}{row.building ? ` · ${row.building}` : ""}</span></div>
        <strong>{row.difference === null ? "Keine Differenzen im Zeitraum" : `${number(row.difference)} ${row.unit}`}</strong>
        {row.segments.length > 1 && <small>{row.segments.map(segment =>
          `${segment.meter_number}: ${segment.difference === null ? "–" : `${number(segment.difference)} ${row.unit}`}`,
        ).join(" + ")}</small>}
      </article>)}
    </div> : <p>Keine Zähler für das ausgewählte Gebäude vorhanden.</p>)}
  </section>;
}
