import { useEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { api, apiResponse, errorMessage, getCommunityId, type Building, type MeterType, type Rights } from "./api";
import { MeterMonitoring } from "./MeterMonitoring";

type Meter = {
  id: number;
  name: string;
  meter_number: string | null;
  meter_type: string;
  building: string;
  installation_location: string;
  unit: string;
  temperature_stale_hours: number;
  temperature_status?: "fresh" | "stale" | "no_data" | null;
  is_active: boolean;
  replaces_meter_id: number | null;
  replacement_date: string | null;
  replaced_at: string | null;
  latest_reading: number | null;
  latest_reading_date: string | null;
  latest_reading_time: string | null;
  latest_reading_offset?: string | null;
  latest_reading_ambiguous?: boolean;
};
const currentTime = () => {
  const date = new Date();
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
};
const formatReadingDateTime = (reading: Pick<Reading, "reading_date" | "reading_time"> & Partial<Pick<Reading, "reading_ambiguous" | "reading_offset">>) =>
  `${new Date(`${reading.reading_date}T00:00:00`).toLocaleDateString("de-DE")} ${reading.reading_time.slice(0, 5)}${reading.reading_offset === null ? " (ungültige Messzeit)" : reading.reading_ambiguous ? ` (UTC ${reading.reading_offset})` : ""}`;
function readingAge(date: string, time: string | null, offset?: string | null) {
  const measured = new Date(`${date}T${time || "00:00:00"}${offset || ""}`);
  const minutes = Math.floor((Date.now() - measured.getTime()) / 60000);
  if (!Number.isFinite(minutes)) return "Messzeit unbekannt";
  if (minutes < 0) return "Messzeit liegt in der Zukunft";
  if (minutes < 60) return `vor ${minutes} Min.`;
  if (minutes < 1440) return `vor ${Math.floor(minutes / 60)} Std.`;
  return `vor ${Math.floor(minutes / 1440)} Tagen`;
}
type Photo = { id: number; original_filename: string };
type Reading = {
  id: number;
  meter_id: number;
  reading_date: string;
  reading_time: string;
  reading_fold: number;
  reading_offset: string | null;
  reading_ambiguous: boolean;
  value: number;
  rollover_modulus?: number | null;
  previous_value: number | null;
  difference: number | null;
  created_by: string;
  is_replacement_reading: boolean;
  photos: Photo[];
};
type Boundary = Pick<Reading, "id" | "reading_date" | "reading_time" | "reading_fold" | "value" | "rollover_modulus">;
type Replacement = { new_meter_id: number; new_meter_number: string; end: Boundary; start: Boundary };
type MeterOverview = {
  date_from: string;
  date_to: string;
  meters: {
    meter_id: number; name: string; meter_number: string; meter_type: string; building: string;
    installation_location: string; unit: string; difference: number | null; reading_intervals: number;
    segments: { meter_number: string; is_active: boolean; difference: number | null; reading_intervals: number }[];
  }[];
};
type MeterForm = Pick<Meter, "name" | "meter_number" | "meter_type" | "building" | "installation_location" | "unit" | "temperature_stale_hours">;
const isTemperature = (meter: Pick<Meter, "meter_type" | "unit">) => meter.unit === "°C" || meter.meter_type.toLocaleLowerCase().includes("temperatur");
type MeterStatusFilter = "all" | "active" | "replaced";
const emptyMeter: MeterForm = { name: "", meter_number: "", meter_type: "Strom", building: "", installation_location: "", unit: "kWh", temperature_stale_hours: 24 };
const UNASSIGNED_BUILDING = "__unassigned__";
const today = () => {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
};
const number = (value: number | string) => Number(value).toLocaleString("de-DE", { maximumFractionDigits: 3 });
const matchesBuildingFilter = (building: string, filter: string) => filter === ""
  || (filter === UNASSIGNED_BUILDING ? !building : building.toLocaleLowerCase() === filter.toLocaleLowerCase());

async function saveWithDecreaseConfirmation<T>(path: string, method: string, body: FormData | Record<string, unknown>, confirmed = false): Promise<T | null> {
  const send = (allow: boolean) => {
    if (body instanceof FormData) {
      body.set("confirm_decrease", String(allow));
      return api<T>(path, { method, body });
    }
    return api<T>(path, { method, body: JSON.stringify({ ...body, confirm_decrease: allow }) });
  };
  try { return await send(confirmed); }
  catch (failure) {
    if (confirmed || !errorMessage(failure).includes("Der Zählerstand fällt")) throw failure;
    if (!window.confirm("Der Zählerstand fällt gegenüber einer benachbarten Ablesung. Trotzdem speichern?")) return null;
    return send(true);
  }
}

function TimeChoice({ date, time, fold, onChange, onOptions }: { date: string; time: string; fold: string; onChange: (value: string) => void; onOptions?: (options: { fold: number; offset: string }[]) => void }) {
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

async function photoTakenAt(file: File) {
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

function ReadingPhoto({ photo }: { photo: Photo }) {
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

function ReadingChart({ readings, unit, temperature }: { readings: Reading[]; unit: string; temperature: boolean }) {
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

export function MeterReadingsWorkspace({ rights, buildings, meterTypes, installationLocations }: {
  rights: Rights; buildings: Building[]; meterTypes: MeterType[]; installationLocations: string[];
}) {
  const [meters, setMeters] = useState<Meter[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const [buildingFilter, setBuildingFilter] = useState("");
  const [meterStatusFilter, setMeterStatusFilter] = useState<MeterStatusFilter>("all");
  const [readings, setReadings] = useState<Reading[]>([]);
  const [meterForm, setMeterForm] = useState<MeterForm>(emptyMeter);
  const [editingMeter, setEditingMeter] = useState<Meter | null>(null);
  const [meterFormOpen, setMeterFormOpen] = useState(false);
  const [readingDate, setReadingDate] = useState(today);
  const [readingTime, setReadingTime] = useState(currentTime);
  const [readingFold, setReadingFold] = useState("");
  const [readingOptions, setReadingOptions] = useState<{ fold: number; offset: string }[]>([]);
  const [readingValue, setReadingValue] = useState("");
  const [rolloverEnabled, setRolloverEnabled] = useState(false);
  const [rolloverModulus, setRolloverModulus] = useState("");
  const [photoDateMessage, setPhotoDateMessage] = useState("");
  const readingEdited = useRef({ date: false, time: false });
  const photoRequest = useRef(0);
  const meterEditor = useRef<HTMLFormElement>(null);
  const metersRequest = useRef(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [replacementTarget, setReplacementTarget] = useState<Meter | null>(null);
  const [newMeterNumber, setNewMeterNumber] = useState("");
  const [replacementDate, setReplacementDate] = useState(today);
  const [replacementTime, setReplacementTime] = useState(currentTime);
  const [replacementFold, setReplacementFold] = useState("");
  const [oldEndValue, setOldEndValue] = useState("");
  const [newStartValue, setNewStartValue] = useState("");
  const [replacementRolloverEnabled, setReplacementRolloverEnabled] = useState(false);
  const [replacementRolloverModulus, setReplacementRolloverModulus] = useState("");
  const [editingReading, setEditingReading] = useState<Reading | null>(null);
  const [editReadingDate, setEditReadingDate] = useState("");
  const [editReadingTime, setEditReadingTime] = useState("");
  const [editReadingFold, setEditReadingFold] = useState("");
  const [editReadingValue, setEditReadingValue] = useState("");
  const [editRolloverEnabled, setEditRolloverEnabled] = useState(false);
  const [editRolloverModulus, setEditRolloverModulus] = useState("");
  const [readingEditError, setReadingEditError] = useState("");
  const [readingSaveError, setReadingSaveError] = useState("");
  const [replacementError, setReplacementError] = useState("");
  const [correctingReplacement, setCorrectingReplacement] = useState<Replacement | null>(null);
  const [overviewFrom, setOverviewFrom] = useState(() => `${new Date().getFullYear()}-01-01`);
  const [overviewTo, setOverviewTo] = useState(today);
  const [overview, setOverview] = useState<MeterOverview | null>(null);
  const selected = meters.find(meter => meter.id === selectedId) ?? null;
  const filteredMeters = useMemo(() => meters.filter(meter =>
    matchesBuildingFilter(meter.building, buildingFilter)
    && (meterStatusFilter === "all" || (meterStatusFilter === "active" ? meter.is_active : !meter.is_active)),
  ), [meters, buildingFilter, meterStatusFilter]);
  const filteredOverviewMeters = overview?.meters.filter(meter => matchesBuildingFilter(meter.building, buildingFilter)) ?? [];
  const buildingOptions = [...new Set([
    ...buildings.map(building => building.name),
    ...meters.map(meter => meter.building).filter(Boolean),
  ])];
  const configuredType = meterTypes.find(type => type.name.toLocaleLowerCase() === meterForm.meter_type.toLocaleLowerCase());
  const unitChoices = configuredType?.units ?? (editingMeter ? [editingMeter.unit] : []);

  useEffect(() => {
    if (!meterFormOpen) return;
    meterEditor.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    meterEditor.current?.querySelector<HTMLInputElement>("input")?.focus({ preventScroll: true });
  }, [meterFormOpen, editingMeter]);

  useEffect(() => () => { photoRequest.current += 1; }, []);

  function changeBuildingFilter(value: string) {
    setBuildingFilter(value);
  }

  useEffect(() => {
    if ((selectedId === null && filteredMeters.length > 0) || (selectedId !== null && !filteredMeters.some(meter => meter.id === selectedId))) {
      setSelectedId(filteredMeters.find(meter => meter.is_active)?.id ?? filteredMeters[0]?.id ?? null);
      setReplacementTarget(null);
    }
  }, [filteredMeters, selectedId]);

  useEffect(() => {
    let active = true;
    const request = ++metersRequest.current;
    api<Meter[]>("/api/meters")
      .then(items => {
        if (!active || request !== metersRequest.current) return;
        setMeters(items);
        const visibleItems = items.filter(item => matchesBuildingFilter(item.building, buildingFilter)
          && (meterStatusFilter === "all" || (meterStatusFilter === "active" ? item.is_active : !item.is_active)));
        setSelectedId(current => visibleItems.some(item => item.id === current)
          ? current : visibleItems.find(item => item.is_active)?.id ?? visibleItems[0]?.id ?? null);
      })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    let active = true;
    const community = getCommunityId();
    const refreshStatus = () => {
      if (document.hidden) return;
      const request = ++metersRequest.current;
      void api<Meter[]>("/api/meters").then(items => {
        if (active && getCommunityId() === community && request === metersRequest.current) setMeters(items);
      }).catch(() => { /* Keep the last known measurements until the next refresh. */ });
    };
    const timer = window.setInterval(refreshStatus, 60000);
    document.addEventListener("visibilitychange", refreshStatus);
    return () => { active = false; window.clearInterval(timer); document.removeEventListener("visibilitychange", refreshStatus); };
  }, []);

  useEffect(() => {
    let active = true;
    setReadings([]);
    setEditingReading(null);
    setCorrectingReplacement(null);
    setReadingEditError("");
    setReadingSaveError("");
    if (selectedId === null) {
      return () => { active = false; };
    }
    api<Reading[]>(`/api/meters/${selectedId}/readings`)
      .then(items => { if (active) { setReadings(items); setError(""); } })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [selectedId, refresh]);

  const previous = useMemo(() => {
    const option = readingOptions.find(entry => entry.fold === Number(readingFold || 0));
    if (!option || readingOptions.length > 1 && readingFold === "") return null;
    const target = new Date(`${readingDate}T${readingTime.length === 5 ? `${readingTime}:00` : readingTime}${option.offset}`).getTime();
    return readings.filter(reading => reading.reading_offset !== null)
      .map(reading => ({ reading, instant: new Date(`${reading.reading_date}T${reading.reading_time}${reading.reading_offset || ""}`).getTime() }))
      .filter(entry => entry.instant < target).sort((a, b) => b.instant - a.instant)[0]?.reading ?? null;
  }, [readings, readingDate, readingTime, readingFold, readingOptions]);
  const difference = readingValue.trim() && previous
    ? Number(readingValue.replace(",", ".")) - Number(previous.value)
      + (rolloverEnabled && rolloverModulus.trim() ? Number(rolloverModulus.replace(",", ".")) : 0) : null;

  useEffect(() => {
    if (!replacementTarget) return;
    const timeKey = replacementTime.length === 5 ? `${replacementTime}:00` : replacementTime;
    const existing = readings.find(reading => reading.reading_date === replacementDate && reading.reading_time === timeKey
      && (reading.reading_fold ?? 0) === Number(replacementFold || 0));
    setReplacementRolloverEnabled(existing?.rollover_modulus != null);
    setReplacementRolloverModulus(existing?.rollover_modulus == null ? "" : String(existing.rollover_modulus));
  }, [replacementTarget, replacementDate, replacementTime, replacementFold, readings]);

  function startMeterEdit(meter: Meter | null) {
    setEditingMeter(meter);
    setMeterFormOpen(true);
    setReplacementTarget(null);
    if (meter) {
      setMeterForm({
        name: meter.name, meter_number: meter.meter_number ?? "", meter_type: meter.meter_type,
        building: meter.building, installation_location: meter.installation_location, unit: meter.unit,
        temperature_stale_hours: meter.temperature_stale_hours ?? 24,
      });
    } else {
      const defaultType = meterTypes.find(type => type.name === emptyMeter.meter_type) ?? meterTypes[0];
      setMeterForm({
        ...emptyMeter,
        meter_type: defaultType?.name ?? "",
        unit: defaultType?.units[0] ?? "",
      });
    }
    setError("");
  }

  async function saveMeter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = await api<Meter>(editingMeter ? `/api/meters/${editingMeter.id}` : "/api/meters", {
        method: editingMeter ? "PATCH" : "POST", body: JSON.stringify(meterForm),
      });
      setEditingMeter(null);
      setMeterFormOpen(false);
      setSelectedId(saved.id);
      setRefresh(value => value + 1);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  function startReplacement(meter: Meter) {
    setSelectedId(meter.id);
    setEditingMeter(null);
    setMeterFormOpen(false);
    setReplacementTarget(meter);
    setNewMeterNumber("");
    setReplacementDate(today());
    setReplacementTime(currentTime());
    setReplacementFold("");
    setReplacementError("");
    setReplacementRolloverEnabled(false);
    setReplacementRolloverModulus("");
    setOldEndValue(meter.latest_reading === null ? "" : String(meter.latest_reading));
    setNewStartValue("");
    setError("");
  }

  async function saveReplacement(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!replacementTarget) return;
    const timeKey = replacementTime.length === 5 ? `${replacementTime}:00` : replacementTime;
    const existing = readings.find(reading => reading.reading_date === replacementDate && reading.reading_time === timeKey
      && (reading.reading_fold ?? 0) === Number(replacementFold || 0));
    if (existing && !window.confirm(`Am Wechselzeitpunkt existiert bereits der Messwert ${number(existing.value)} ${replacementTarget.unit}. Soll dieser als Endstand übernommen und gegebenenfalls auf ${oldEndValue} geändert werden?${existing.rollover_modulus != null && !replacementRolloverEnabled ? " Der bisherige Überlauf wird entfernt." : ""}`)) return;
    setBusy(true);
    setError("");
    setReplacementError("");
    try {
      const newMeter = await saveWithDecreaseConfirmation<Meter>(`/api/meters/${replacementTarget.id}/replace`, "POST", {
          new_meter_number: newMeterNumber,
          replacement_date: replacementDate,
          replacement_time: replacementTime,
          replacement_fold: replacementFold === "" ? null : Number(replacementFold),
          old_end_value: oldEndValue,
          old_rollover_modulus: replacementRolloverEnabled ? replacementRolloverModulus : null,
          new_start_value: newStartValue,
          confirm_existing_reading: Boolean(existing),
          expected_reading_id: existing?.id ?? null,
          expected_reading_value: existing?.value ?? null,
          expected_reading_rollover_modulus: existing?.rollover_modulus ?? null,
      });
      if (!newMeter) return;
      setReplacementTarget(null);
      setSelectedId(newMeter.id);
      setReadingDate(today());
      setReadingTime(currentTime());
      setReadingFold("");
      photoRequest.current += 1;
      readingEdited.current = { date: false, time: false };
      setPhotoDateMessage("");
      setReadingValue("");
      setOverview(null);
      setRefresh(value => value + 1);
    } catch (failure) { setReplacementError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function loadOverview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const query = new URLSearchParams({ date_from: overviewFrom, date_to: overviewTo });
      setOverview(await api<MeterOverview>(`/api/meters/overview?${query}`));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function startReplacementCorrection(meter: Meter) {
    setBusy(true);
    setReplacementError("");
    try {
      const data = await api<Replacement>(`/api/meters/${meter.id}/replacement`);
      setCorrectingReplacement(data);
      setReplacementDate(data.end.reading_date);
      setReplacementTime(data.end.reading_time);
      setReplacementFold(String(data.end.reading_fold));
      setOldEndValue(String(data.end.value));
      setNewStartValue(String(data.start.value));
      setReplacementRolloverEnabled(data.end.rollover_modulus != null);
      setReplacementRolloverModulus(data.end.rollover_modulus == null ? "" : String(data.end.rollover_modulus));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function saveReplacementCorrection(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || !correctingReplacement) return;
    setBusy(true);
    setReplacementError("");
    try {
      const saved = await saveWithDecreaseConfirmation(`/api/meters/${selected.id}/replacement`, "PATCH", {
        replacement_date: replacementDate, replacement_time: replacementTime,
        replacement_fold: replacementFold === "" ? null : Number(replacementFold),
        old_end_value: oldEndValue, new_start_value: newStartValue,
        old_rollover_modulus: replacementRolloverEnabled ? replacementRolloverModulus : null,
        expected_end: correctingReplacement.end, expected_start: correctingReplacement.start,
      });
      if (!saved) return;
      setCorrectingReplacement(null);
      setOverview(null);
      setRefresh(value => value + 1);
    } catch (failure) { setReplacementError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function readPhotoDate(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    const request = ++photoRequest.current;
    setPhotoDateMessage("");
    if (!file) return;
    try {
      const taken = await photoTakenAt(file);
      if (request !== photoRequest.current) return;
      if (!taken) {
        setPhotoDateMessage("Im ersten Bild wurde kein Aufnahmedatum gefunden; Datum und Uhrzeit bleiben unverändert.");
        return;
      }
      if (!readingEdited.current.date) setReadingDate(taken.date);
      if (!readingEdited.current.time) setReadingTime(taken.time);
      if (!readingEdited.current.date || !readingEdited.current.time) setReadingFold("");
      setPhotoDateMessage(readingEdited.current.date && readingEdited.current.time
        ? "Selbst eingegebenes Datum und Uhrzeit bleiben unverändert."
        : "Aufnahmedatum des ersten Bildes wurde für nicht selbst eingegebene Felder übernommen.");
    } catch {
      if (request === photoRequest.current) setPhotoDateMessage("Aufnahmedatum des ersten Bildes konnte nicht gelesen werden; Datum und Uhrzeit bleiben unverändert.");
    }
  }

  async function confirmDecrease(date: string, time: string, fold: string, value: string, rollover: boolean, excludeId?: number): Promise<boolean | null> {
    if (!selected || isTemperature(selected)) return false;
    const query = new URLSearchParams({ reading_date: date, reading_time: time });
    const { options } = await api<{ options: { fold: number; offset: string }[] }>(`/api/meters/time-options?${query}`);
    const chosen = options.find(option => option.fold === Number(fold || 0));
    if (!chosen) return false;
    const target = new Date(`${date}T${time.length === 5 ? `${time}:00` : time}${chosen.offset}`).getTime();
    const other = readings.filter(reading => reading.id !== excludeId && reading.reading_offset !== null).map(reading => ({
      reading, instant: new Date(`${reading.reading_date}T${reading.reading_time}${reading.reading_offset || ""}`).getTime(),
    })).sort((a, b) => a.instant - b.instant);
    const before = other.filter(entry => entry.instant < target).at(-1)?.reading;
    const after = other.find(entry => entry.instant > target)?.reading;
    const parsed = Number(value.replace(",", "."));
    if (!((!rollover && before && parsed < Number(before.value))
        || (after && after.rollover_modulus == null && parsed > Number(after.value)))) return false;
    return window.confirm("Der Zählerstand fällt gegenüber einer benachbarten Ablesung. Trotzdem speichern?") ? true : null;
  }

  async function saveReading(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    if (readingFold !== "") form.set("reading_fold", readingFold);
    setBusy(true);
    setError("");
    setReadingSaveError("");
    try {
      const confirmedDecrease = await confirmDecrease(readingDate, readingTime, readingFold, readingValue, rolloverEnabled);
      if (confirmedDecrease === null || selectedRef.current !== selected.id) return;
      const saved = await saveWithDecreaseConfirmation(`/api/meters/${selected.id}/readings`, "POST", form, confirmedDecrease);
      if (!saved) return;
      setReadingValue("");
      setRolloverEnabled(false);
      setRolloverModulus("");
      formElement.reset();
      setReadingDate(today());
      setReadingTime(currentTime());
      setReadingFold("");
      photoRequest.current += 1;
      readingEdited.current = { date: false, time: false };
      setPhotoDateMessage("");
      setOverview(null);
      setRefresh(value => value + 1);
    } catch (failure) { setReadingSaveError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function deleteReading(reading: Reading) {
    if (reading.is_replacement_reading) return;
    if (!window.confirm(`Messwert vom ${formatReadingDateTime(reading)} löschen?`)) return;
    setBusy(true);
    setError("");
    try {
      await api(`/api/meters/readings/${reading.id}`, { method: "DELETE" });
      setOverview(null);
      setRefresh(value => value + 1);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  function startReadingEdit(reading: Reading) {
    setEditingReading(reading);
    setEditReadingDate(reading.reading_date);
    setEditReadingTime(reading.reading_time);
    setEditReadingFold(String(reading.reading_fold ?? 0));
    setEditReadingValue(String(reading.value));
    setEditRolloverEnabled(reading.rollover_modulus != null);
    setEditRolloverModulus(reading.rollover_modulus == null ? "" : String(reading.rollover_modulus));
    setReadingEditError("");
  }

  async function saveReadingEdit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingReading) return;
    setBusy(true);
    setReadingEditError("");
    try {
      const confirmedDecrease = await confirmDecrease(editReadingDate, editReadingTime, editReadingFold, editReadingValue, editRolloverEnabled, editingReading.id);
      if (confirmedDecrease === null || selectedRef.current !== editingReading.meter_id) return;
      const saved = await saveWithDecreaseConfirmation(`/api/meters/readings/${editingReading.id}`, "PATCH", {
          reading_date: editReadingDate, reading_time: editReadingTime, value: editReadingValue.replace(",", "."),
          reading_fold: editReadingFold === "" ? null : Number(editReadingFold),
          expected_date: editingReading.reading_date, expected_time: editingReading.reading_time, expected_value: editingReading.value,
          expected_fold: editingReading.reading_fold ?? 0,
          rollover_modulus: editRolloverEnabled ? editRolloverModulus : null,
          expected_rollover_modulus: editingReading.rollover_modulus ?? null,
      }, confirmedDecrease);
      if (!saved) return;
      setEditingReading(null);
      setOverview(null);
      setRefresh(value => value + 1);
    } catch (failure) { setReadingEditError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function deleteMeter(meter: Meter) {
    if (!meter.is_active) return;
    if (!window.confirm(`Zähler „${meter.name}“ wirklich löschen?`)) return;
    setBusy(true);
    setError("");
    try {
      await api(`/api/meters/${meter.id}`, { method: "DELETE" });
      setRefresh(value => value + 1);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <section className="meter-workspace">
    {error && <p className="form-error" role="alert">{error}</p>}
    <section className="panel meter-overview">
      <div className="panel-heading"><div><h2>Zählerübersicht</h2>
        <p>Ablesedifferenzen nach Zählerdatum; der Starttag ist ausgeschlossen, der Endtag eingeschlossen. Wechselzähler werden zusammengerechnet.</p>
      </div></div>
      <form className="meter-form meter-overview-filter" onSubmit={loadOverview}>
        <label className="form-label">Von<input type="date" required value={overviewFrom} onChange={event => setOverviewFrom(event.target.value)} /></label>
        <label className="form-label">Bis<input type="date" required value={overviewTo} onChange={event => setOverviewTo(event.target.value)} /></label>
        <button className="primary-button" disabled={busy}>Übersicht berechnen</button>
      </form>
      {overview && <p className="muted-text">Auswertung {new Date(`${overview.date_from}T00:00:00`).toLocaleDateString("de-DE")} bis {new Date(`${overview.date_to}T00:00:00`).toLocaleDateString("de-DE")}</p>}
      {overview && (filteredOverviewMeters.length ? <div className="meter-overview-results">
        {filteredOverviewMeters.map(row => <article className="meter-overview-row" key={row.meter_id}>
          <div><strong>{row.name}</strong><span>{row.meter_type} · {row.meter_number ? `Nr. ${row.meter_number}` : "ohne Zählernummer"}{row.building ? ` · ${row.building}` : ""}</span></div>
          <strong>{row.difference === null ? "Keine Differenzen im Zeitraum" : `${number(row.difference)} ${row.unit}`}</strong>
          {row.segments.length > 1 && <small>{row.segments.map(segment =>
            `${segment.meter_number}: ${segment.difference === null ? "–" : `${number(segment.difference)} ${row.unit}`}`,
          ).join(" + ")}</small>}
        </article>)}
      </div> : <p>Keine Zähler für das ausgewählte Gebäude vorhanden.</p>)}
    </section>
    <MeterMonitoring rights={rights} meters={meters} meterTypes={meterTypes} refreshKey={refresh} />
    <div className="panel meter-master">
      <div className="panel-heading meter-master-heading"><div><h2>Zähler – Stammdaten</h2><p>Nummer, Art, Gebäude und Einbauort der Anlagenobjekte</p></div>
        <label className="form-label meter-building-filter">Gebäude
          <select aria-label="Zähler nach Gebäude filtern" value={buildingFilter} disabled={busy} onChange={event => changeBuildingFilter(event.target.value)}>
            <option value="">Alle Gebäude</option>
            {buildingOptions.map(building => <option key={building} value={building}>{building}</option>)}
            {meters.some(meter => !meter.building) && <option value={UNASSIGNED_BUILDING}>Kein Gebäude</option>}
          </select>
        </label>
        <label className="form-label meter-building-filter">Status
          <select aria-label="Zähler nach Status filtern" value={meterStatusFilter} disabled={busy} onChange={event => setMeterStatusFilter(event.target.value as MeterStatusFilter)}>
            <option value="all">Alle Zähler</option>
            <option value="active">Aktive Zähler</option>
            <option value="replaced">Ersetzte Zähler</option>
          </select>
        </label>
        {rights.create && !meterFormOpen && <button className="primary-button" onClick={() => startMeterEdit(null)}>Zähler hinzufügen</button>}
      </div>
      {meterFormOpen ? <form ref={meterEditor} className="meter-form meter-edit-form" onSubmit={saveMeter}>
        <label className="form-label">Bezeichnung<input required maxLength={180} value={meterForm.name} onChange={event => setMeterForm({ ...meterForm, name: event.target.value })} /></label>
        <label className="form-label">Zählernummer (optional bei Fühlern)<input maxLength={120} value={meterForm.meter_number ?? ""} onChange={event => setMeterForm({ ...meterForm, meter_number: event.target.value })} /></label>
        <label className="form-label">Zählerart<select required value={meterForm.meter_type} disabled={busy} onChange={event => {
          const type = meterTypes.find(option => option.name === event.target.value);
          setMeterForm({ ...meterForm, meter_type: event.target.value, unit: type?.units[0] ?? "" });
        }}>{meterTypes.map(type => <option key={type.name} value={type.name}>{type.name}</option>)}</select></label>
        <label className="form-label">Gebäude<select required={buildings.length > 0} value={meterForm.building} disabled={busy} onChange={event => setMeterForm({ ...meterForm, building: event.target.value })}>
          <option value="">{buildings.length ? "Bitte auswählen" : "Keine Gebäude konfiguriert"}</option>
          {buildings.map(building => <option key={building.name} value={building.name}>{building.name}</option>)}
        </select></label>
        <label className="form-label">Einbauort<select required value={meterForm.installation_location} disabled={busy} onChange={event => setMeterForm({ ...meterForm, installation_location: event.target.value })}>
          <option value="">Bitte auswählen</option>
          {installationLocations.map(location => <option key={location} value={location}>{location}</option>)}
        </select></label>
        <label className="form-label">Einheit<select required value={meterForm.unit} disabled={busy || !unitChoices.length} onChange={event => setMeterForm({ ...meterForm, unit: event.target.value })}>{unitChoices.map(unit => <option key={unit} value={unit}>{unit}</option>)}</select></label>
        {isTemperature(meterForm) && <label className="form-label">Temperatur veraltet nach (Stunden)<input type="number" min="1" max="87600" step="1" required value={meterForm.temperature_stale_hours} onChange={event => setMeterForm({ ...meterForm, temperature_stale_hours: Number(event.target.value) })} /></label>}
        <div className="meter-actions"><button className="primary-button" disabled={busy}>Speichern</button><button className="outline-button" type="button" onClick={() => { setEditingMeter(null); setMeterFormOpen(false); }}>Abbrechen</button></div>
      </form> : null}
      {!meters.length && !editingMeter ? <p>Noch keine Zähler angelegt.</p> : !filteredMeters.length && !editingMeter ? <p>Für das ausgewählte Gebäude sind keine Zähler angelegt.</p> : <div className="meter-list">
        {filteredMeters.map(meter => <article className={`meter-card ${selectedId === meter.id ? "meter-card-active" : ""}`} key={meter.id}>
          <button className="meter-select" onClick={() => { setSelectedId(meter.id); setReplacementTarget(null); setError(""); }}>
            <strong>{meter.name}</strong><span>{meter.meter_type}{meter.meter_number ? ` · Nr. ${meter.meter_number}` : " · ohne Zählernummer"}</span>
            <span>{meter.is_active ? "Aktiv" : `Ersetzt am ${meter.replaced_at ? new Date(`${meter.replaced_at}T00:00:00`).toLocaleDateString("de-DE") : "–"}`}</span>
            <span>{meter.building || "Kein Gebäude"}{meter.installation_location ? ` · ${meter.installation_location}` : ""}</span>
            <span>Letzter Stand: {meter.latest_reading === null ? "–" : `${number(meter.latest_reading)} ${meter.unit}`}</span>
            <span>Ablesedatum: {meter.latest_reading_date ? `${new Date(`${meter.latest_reading_date}T00:00:00`).toLocaleDateString("de-DE")} ${meter.latest_reading_time?.slice(0, 5) ?? ""}`.trim() : "–"}</span>
            {meter.latest_reading_ambiguous && <span>Zeitvariante: UTC {meter.latest_reading_offset ?? "unbekannt"}</span>}
            {isTemperature(meter) && meter.latest_reading_date && <span>Messung {readingAge(meter.latest_reading_date, meter.latest_reading_time, meter.latest_reading_offset)}</span>}
            {meter.temperature_status === "stale" && <span className="alert-badge alert-warning">Veraltet (ab {meter.temperature_stale_hours} Stunden)</span>}
            {meter.temperature_status === "no_data" && <span>Keine gültige Temperaturmessung</span>}
          </button>
          {selectedId === meter.id && <div className="meter-actions">
            {rights.edit && meter.is_active && <button className="text-button" onClick={() => startMeterEdit(meter)}>Bearbeiten</button>}
            {rights.edit && meter.is_active && meter.meter_number && <button className="text-button" onClick={() => startReplacement(meter)}>Zähler ersetzen</button>}
            {rights.edit && !meter.is_active && <button className="text-button" disabled={busy} onClick={() => void startReplacementCorrection(meter)}>Zählerwechsel korrigieren</button>}
            {rights.delete && meter.is_active && <button className="text-button" onClick={() => void deleteMeter(meter)}>Löschen</button>}
          </div>}
        </article>)}
      </div>}
    </div>

    {selected && <div className="meter-details">
      <ReadingChart key={selected.id} readings={readings} unit={selected.unit} temperature={isTemperature(selected)} />
      {correctingReplacement && <section className="panel meter-replacement">
        <h2>Zählerwechsel korrigieren</h2>
        <p>Endstand des alten und Startstand des neuen Zählers werden gemeinsam geändert. Bilder bleiben erhalten.</p>
        {replacementError && <p className="form-error" role="alert">{replacementError}</p>}
        <form className="meter-form" onSubmit={saveReplacementCorrection}>
          <label className="form-label">Wechseldatum<input type="date" required value={replacementDate} onChange={event => { setReplacementDate(event.target.value); setReplacementFold(""); }} /></label>
          <label className="form-label">Wechseluhrzeit<input type="time" step="1" required value={replacementTime} onChange={event => { setReplacementTime(event.target.value); setReplacementFold(""); }} /></label>
          <TimeChoice date={replacementDate} time={replacementTime} fold={replacementFold} onChange={setReplacementFold} />
          <label className="form-label">End-Wert des alten Zählers ({selected.unit})<input type="number" min="0" step="0.001" required value={oldEndValue} onChange={event => setOldEndValue(event.target.value)} /></label>
          <label className="checkbox-label wide-field"><input type="checkbox" checked={replacementRolloverEnabled} onChange={event => setReplacementRolloverEnabled(event.target.checked)} />Zählerüberlauf am Endstand</label>
          {replacementRolloverEnabled && <label className="form-label">Zählumfang ({selected.unit})<input type="number" min="0.001" step="0.001" required value={replacementRolloverModulus} onChange={event => setReplacementRolloverModulus(event.target.value)} /></label>}
          <label className="form-label">Start-Wert des neuen Zählers ({selected.unit})<input type="number" min="0" step="0.001" required value={newStartValue} onChange={event => setNewStartValue(event.target.value)} /></label>
          <div className="meter-actions wide-field"><button className="primary-button" disabled={busy}>Korrektur speichern</button>
            <button type="button" className="outline-button" disabled={busy} onClick={() => setCorrectingReplacement(null)}>Abbrechen</button></div>
        </form>
      </section>}
      {replacementTarget?.id === selected.id && <section className="panel meter-replacement">
        <h2>Zähler ersetzen</h2>
        <p>Zählerart, Gebäude, Einbauort und Einheit werden übernommen. Beide Wechselstände erhalten denselben Zeitpunkt.</p>
        {replacementError && <p className="form-error" role="alert">{replacementError}</p>}
        <form className="meter-form" onSubmit={saveReplacement}>
          <label className="form-label">Zählerart<input readOnly value={selected.meter_type} /></label>
          <label className="form-label">Neue Zählernummer<input required maxLength={120} value={newMeterNumber} onChange={event => setNewMeterNumber(event.target.value)} /></label>
          <label className="form-label">Wechseldatum<input type="date" required value={replacementDate} onChange={event => { setReplacementDate(event.target.value); setReplacementFold(""); }} /></label>
          <label className="form-label">Wechseluhrzeit<input type="time" required value={replacementTime} onChange={event => { setReplacementTime(event.target.value); setReplacementFold(""); }} /></label>
          <TimeChoice date={replacementDate} time={replacementTime} fold={replacementFold} onChange={setReplacementFold} />
          <label className="form-label">End-Wert des alten Zählers ({selected.unit})<input type="number" min="0" step="0.001" required value={oldEndValue} onChange={event => setOldEndValue(event.target.value)} /></label>
          <label className="checkbox-label wide-field"><input type="checkbox" checked={replacementRolloverEnabled} onChange={event => setReplacementRolloverEnabled(event.target.checked)} />Zählerüberlauf am Endstand</label>
          {replacementRolloverEnabled && <label className="form-label">Zählumfang ({selected.unit})<input type="number" min="0.001" step="0.001" required value={replacementRolloverModulus} onChange={event => setReplacementRolloverModulus(event.target.value)} /></label>}
          <label className="form-label">Start-Wert des neuen Zählers ({selected.unit})<input type="number" min="0" step="0.001" required value={newStartValue} onChange={event => setNewStartValue(event.target.value)} /></label>
          <div className="meter-actions"><button className="primary-button" disabled={busy}>Zählerwechsel speichern</button>
            <button type="button" className="outline-button" disabled={busy} onClick={() => setReplacementTarget(null)}>Abbrechen</button>
          </div>
        </form>
      </section>}
      <section className="panel meter-entry">
        <h2>{isTemperature(selected) ? "Neuen Temperaturmesswert erfassen" : "Neuen Zählerstand erfassen"}</h2>
        {readingSaveError && <p className="form-error" role="alert">{readingSaveError}</p>}
        {rights.create && selected.is_active ? <form className="meter-form" onSubmit={saveReading}>
          <label className="form-label">Messdatum<input name="reading_date" type="date" required value={readingDate} onChange={event => { readingEdited.current.date = Boolean(event.target.value); setReadingDate(event.target.value); setReadingFold(""); }} /></label>
          <label className="form-label">Uhrzeit<input name="reading_time" type="time" required value={readingTime} onChange={event => { readingEdited.current.time = Boolean(event.target.value); setReadingTime(event.target.value); setReadingFold(""); }} /></label>
          <TimeChoice date={readingDate} time={readingTime} fold={readingFold} onChange={setReadingFold} onOptions={setReadingOptions} />
          <label className="form-label">Neuer Messwert ({selected.unit})<input name="value" type="number" min={isTemperature(selected) ? undefined : "0"} step="0.001" required value={readingValue} onChange={event => setReadingValue(event.target.value)} /></label>
          {!isTemperature(selected) && <label className="checkbox-label wide-field"><input type="checkbox" checked={rolloverEnabled} onChange={event => setRolloverEnabled(event.target.checked)} />Zählerüberlauf seit vorheriger Ablesung</label>}
          {!isTemperature(selected) && rolloverEnabled && <label className="form-label">Zählumfang ({selected.unit})<input name="rollover_modulus" type="number" min="0.001" step="0.001" required value={rolloverModulus} onChange={event => setRolloverModulus(event.target.value)} /></label>}
          <div className="meter-difference" aria-live="polite">
            <span>Vorheriger Stand: <strong>{previous ? `${number(previous.value)} ${selected.unit} (${formatReadingDateTime(previous)})` : "keine frühere Messung"}</strong></span>
            <span>Differenz: <strong>{difference === null || !Number.isFinite(difference) ? "–" : `${number(difference)} ${selected.unit}`}</strong></span>
          </div>
          <label className="form-label">Bilder (JPG / PNG, max. 10 Bilder und 20 MiB)<input name="images" type="file" accept="image/jpeg,image/png" multiple onChange={event => void readPhotoDate(event)} /></label>
          {photoDateMessage && <p className="muted-text wide-field" role="status">{photoDateMessage}</p>}
          <div className="meter-actions"><button className="primary-button" disabled={busy}>{isTemperature(selected) ? "Messwert speichern" : "Zählerstand speichern"}</button></div>
        </form> : <p>{selected.is_active ? "Sie haben keine Berechtigung, Zählerstände zu erfassen." : "Dieser Zähler wurde ersetzt. Zählerstände können nur beim aktuellen Zähler erfasst werden."}</p>}
      </section>
      <section className="panel meter-history">
        <h2>Ablesehistorie</h2>
        {!readings.length ? <p>Für diesen Zähler sind noch keine Stände erfasst.</p> : <div className="meter-reading-list">
          {readings.map(reading => <article className="meter-reading" key={reading.id}>
            <div className="meter-reading-head"><strong>{formatReadingDateTime(reading)}</strong>
              <span>{number(reading.value)} {selected.unit}</span>
              {reading.is_replacement_reading && <span>Zählerwechselstand</span>}
              {reading.rollover_modulus != null && <span>Überlauf · Umfang {number(reading.rollover_modulus)} {selected.unit}</span>}
              {reading.difference !== null && <span>Differenz: {number(reading.difference)} {selected.unit}</span>}
              {rights.edit && !reading.is_replacement_reading && <button className="text-button" disabled={busy} onClick={() => startReadingEdit(reading)}>Bearbeiten</button>}
              {rights.delete && !reading.is_replacement_reading && <button className="text-button" disabled={busy} onClick={() => void deleteReading(reading)}>Löschen</button>}
            </div>
            {editingReading?.id === reading.id && <form className="meter-form" onSubmit={saveReadingEdit} aria-label="Messwert bearbeiten">
              <label className="form-label">Messdatum<input type="date" required value={editReadingDate} onChange={event => { setEditReadingDate(event.target.value); setEditReadingFold(""); }} /></label>
              <label className="form-label">Uhrzeit<input type="time" step="1" required value={editReadingTime} onChange={event => { setEditReadingTime(event.target.value); setEditReadingFold(""); }} /></label>
              <TimeChoice date={editReadingDate} time={editReadingTime} fold={editReadingFold} onChange={setEditReadingFold} />
              <label className="form-label">Messwert ({selected.unit})<input type="number" step="0.001" required min={isTemperature(selected) ? undefined : "0"} value={editReadingValue} onChange={event => setEditReadingValue(event.target.value)} /></label>
              {!isTemperature(selected) && <label className="checkbox-label wide-field"><input type="checkbox" checked={editRolloverEnabled} onChange={event => setEditRolloverEnabled(event.target.checked)} />Zählerüberlauf seit vorheriger Ablesung</label>}
              {!isTemperature(selected) && editRolloverEnabled && <label className="form-label">Zählumfang ({selected.unit})<input type="number" min="0.001" step="0.001" required value={editRolloverModulus} onChange={event => setEditRolloverModulus(event.target.value)} /></label>}
              {readingEditError && <p className="form-error wide-field" role="alert">{readingEditError}</p>}
              <div className="meter-actions wide-field"><button className="primary-button" disabled={busy}>Änderung speichern</button>
                <button type="button" className="outline-button" disabled={busy} onClick={() => setEditingReading(null)}>Abbrechen</button></div>
            </form>}
            <div className="meter-photos">{reading.photos.map(photo => <ReadingPhoto key={photo.id} photo={photo} />)}</div>
          </article>)}
        </div>}
      </section>
    </div>}
  </section>;
}
