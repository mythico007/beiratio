import { useEffect, useState } from "react";
import { api, apiResponse } from "./api";
import { formatReadingDateTime, number, type Photo, type Reading } from "./meterShared";

export function TimeChoice({ date, time, fold, onChange, onOptions }: { date: string; time: string; fold: string; onChange: (value: string) => void; onOptions?: (options: { fold: number; offset: string }[]) => void }) {
  const [result, setResult] = useState<{ timezone: string; options: { fold: number; offset: string }[] } | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setResult(null); setFailed(false); onOptions?.([]);
    if (!date || !time) return () => { active = false; };
    const query = new URLSearchParams({ reading_date: date, reading_time: time });
    api<{ timezone: string; options: { fold: number; offset: string }[] }>(`/api/meters/time-options?${query}`)
      .then(value => { if (active) { setResult(value); onOptions?.(value.options); } }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [date, time, onOptions]);
  if (failed) return <p className="form-error wide-field" role="alert">Zeitumstellung konnte nicht geprüft werden.</p>;
  if (!result) return null;
  if (!result.options.length) return <p className="form-error wide-field" role="alert">Diese Uhrzeit existiert wegen der Zeitumstellung nicht.</p>;
  if (result.options.length === 1) return null;
  return <label className="form-label">Zeitvariante ({result.timezone})
    <select required value={fold} onChange={event => onChange(event.target.value)}>
      <option value="">Bitte auswählen</option>
      {result.options.map(option => <option key={option.fold} value={option.fold}>{option.fold === 0 ? "Erste Uhrzeit" : "Zweite Uhrzeit"} (UTC {option.offset.slice(0, 3)}:{option.offset.slice(3)})</option>)}
    </select>
  </label>;
}

export async function photoTakenAt(file: File) {
  const { parse } = await import("exifr");
  const metadata = await parse(file, { pick: ["DateTimeOriginal"], reviveValues: false });
  const match = typeof metadata?.DateTimeOriginal === "string"
    ? /^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):\d{2}$/.exec(metadata.DateTimeOriginal.trim()) : null;
  if (!match) return null;
  const [, year, month, day, hour, minute] = match;
  const date = new Date(Number(year), Number(month) - 1, Number(day));
  if (date.getFullYear() !== Number(year) || date.getMonth() + 1 !== Number(month)
      || date.getDate() !== Number(day) || Number(hour) > 23 || Number(minute) > 59) return null;
  return { date: `${year}-${month}-${day}`, time: `${hour}:${minute}` };
}

export function ReadingPhoto({ photo }: { photo: Photo }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    let objectUrl = "";
    apiResponse(`/api/meters/readings/photos/${photo.id}`)
      .then(response => response.blob())
      .then(blob => {
        objectUrl = URL.createObjectURL(blob);
        if (active) setUrl(objectUrl);
        else URL.revokeObjectURL(objectUrl);
      })
      .catch(() => { if (active) setFailed(true); });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [photo.id]);
  return url ? <a href={url} target="_blank" rel="noreferrer" aria-label={`Bild öffnen: ${photo.original_filename}`}>
    <img className="meter-photo" src={url} alt={photo.original_filename} />
  </a> : failed ? <span className="form-error">{photo.original_filename} konnte nicht geladen werden.</span>
    : <span className="muted-text">{photo.original_filename} wird geladen …</span>;
}

export function ReadingChart({ readings, unit, temperature }: { readings: Reading[]; unit: string; temperature: boolean }) {
  const [mode, setMode] = useState<"value" | "difference">("value");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const currentMode = temperature ? "value" : mode;
  const points = readings.map(reading => ({
    reading, timestamp: new Date(`${reading.reading_date}T${reading.reading_time}${reading.reading_offset || ""}`).getTime(),
    value: currentMode === "value" ? Number(reading.value) : reading.difference === null ? null : Number(reading.difference),
  })).filter((point): point is typeof point & { value: number } => point.reading.reading_offset !== null && point.value !== null && Number.isFinite(point.value) && Number.isFinite(point.timestamp)
    && (!from || point.reading.reading_date >= from) && (!to || point.reading.reading_date <= to))
    .sort((a, b) => a.timestamp - b.timestamp);
  if (!readings.length) return null;
  const dates = readings.map(reading => reading.reading_date).sort();
  const rangeStart = from || dates[0], rangeEnd = to || dates.at(-1) || rangeStart;
  const startDay = Date.parse(`${rangeStart}T00:00:00Z`), endDay = Date.parse(`${rangeEnd}T00:00:00Z`);
  const firstDay = Date.parse(`${dates[0]}T00:00:00Z`), lastDay = Date.parse(`${dates.at(-1)}T00:00:00Z`);
  const span = Math.max(86400000, endDay - startDay + 86400000);
  function zoom(factor: number) {
    const day = 86400000, count = Math.max(1, Math.min(Math.round(span / day * factor), Math.floor((lastDay - firstDay) / day) + 1));
    const centered = Math.floor(((startDay + endDay) / 2 - (count - 1) * day / 2) / day) * day;
    const newStart = Math.max(firstDay, Math.min(centered, lastDay - (count - 1) * day));
    setFrom(new Date(newStart).toISOString().slice(0, 10));
    setTo(new Date(newStart + (count - 1) * day).toISOString().slice(0, 10));
  }
  const minTime = points[0]?.timestamp ?? 0, maxTime = points.at(-1)?.timestamp ?? minTime;
  const { minValue, maxValue } = points.reduce((range, point) => ({
    minValue: Math.min(range.minValue, point.value), maxValue: Math.max(range.maxValue, point.value),
  }), { minValue: Infinity, maxValue: -Infinity });
  const yRange = maxValue - minValue || 1;
  const position = (point: typeof points[number]) => ({
    x: maxTime === minTime ? 300 : 40 + (point.timestamp - minTime) / (maxTime - minTime) * 520,
    y: maxValue === minValue ? 100 : 180 - (point.value - minValue) / yRange * 160,
  });
  return <section className="panel meter-chart" aria-label="Messwertverlauf">
    <div className="panel-heading"><h2>Messwertverlauf</h2>
      {!temperature && <div className="meter-actions">
        <button type="button" className="outline-button" aria-pressed={currentMode === "value"} onClick={() => setMode("value")}>Messwerte</button>
        <button type="button" className="outline-button" aria-pressed={currentMode === "difference"} onClick={() => setMode("difference")}>Verbrauch</button>
      </div>}
    </div>
    <div className="meter-chart-controls">
      <label className="form-label">Verlauf von<input type="date" value={from} max={to || undefined} onChange={event => setFrom(event.target.value)} /></label>
      <label className="form-label">Verlauf bis<input type="date" value={to} min={from || undefined} onChange={event => setTo(event.target.value)} /></label>
      <div className="meter-actions">
        <button type="button" className="outline-button" disabled={span <= 86400000} onClick={() => zoom(0.5)}>Hineinzoomen</button>
        <button type="button" className="outline-button" disabled={startDay <= firstDay && endDay >= lastDay} onClick={() => zoom(2)}>Herauszoomen</button>
        <button type="button" className="outline-button" onClick={() => { setFrom(""); setTo(""); }}>Gesamter Zeitraum</button>
      </div>
    </div>
    {!points.length ? <p>Keine passenden Messwerte für diesen Zeitraum.</p> : <>
      <svg viewBox="0 0 600 220" role="img" aria-label={`${currentMode === "value" ? "Messwert" : "Verbrauch"}: ${points.length} Werte; Einzelwerte stehen in der Ablesehistorie.`}>
        <line x1="40" y1="180" x2="560" y2="180" stroke="currentColor" opacity=".3" />
        <polyline fill="none" stroke="#148078" strokeWidth="3" points={points.map(point => { const { x, y } = position(point); return `${x},${y}`; }).join(" ")} />
        {points.map(point => { const { x, y } = position(point); return <circle key={point.reading.id} cx={x} cy={y} r="4" fill="#148078"><title>{formatReadingDateTime(point.reading)}: {number(point.value)} {unit}</title></circle>; })}
        <text x="40" y="215" fontSize="12">{new Date(minTime).toLocaleDateString("de-DE")}</text>
        {maxTime !== minTime && <text x="560" y="215" textAnchor="end" fontSize="12">{new Date(maxTime).toLocaleDateString("de-DE")}</text>}
        <text x="40" y="12" fontSize="12">{number(maxValue)} {unit}</text>
        {maxValue !== minValue && <text x="40" y="198" fontSize="12">{number(minValue)} {unit}</text>}
      </svg>
      {currentMode === "difference" && <p className="muted-text">Differenz zur vorherigen Ablesung desselben Zählers; keine Hochrechnung.</p>}
    </>}
  </section>;
}
