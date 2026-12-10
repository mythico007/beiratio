import { useCallback, useEffect, useState, type FormEvent } from "react";
import { CalendarDays, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { api, errorMessage, type Rights } from "./api";
import type { AppointmentOptions } from "./DashboardLayout";
import { LinkedWorkItems, type LinkedActivity } from "./WorkItemLinks";
import { RecordLinks, RecordLinksDialog } from "./RecordLinks";
import { CalendarView, type CalendarMode } from "./CalendarView";
import { AppointmentEditor, AppointmentLinks } from "./AppointmentEditor";
import { ruleText } from "./AppointmentRecurrence";
import { displayTime, reminderLabel, attendeeLine, type Appointment, type CalendarInfo } from "./appointmentShared";

export type { Appointment } from "./appointmentShared";

type CalendarConnection = {
  id: string; name: string; url: string; username: string; password?: string;
  writable: boolean; password_configured?: boolean; color?: string;
};
type Configuration = { inherit: boolean; calendars: CalendarConnection[] };
type CalendarChoice = { url: string; name: string; writable_available: boolean; color?: string };
type Schedule = { events: Appointment[]; errors: string[]; synced_at: string | null; pending_count: number; write_calendar: string | null; writable_calendar_ids: string[]; calendars: CalendarInfo[] };
const syncStatus = (schedule: Schedule) => `${schedule.synced_at ? `Letzter erfolgreicher Kalenderabruf: ${displayTime(schedule.synced_at)}.` : "Noch kein vollständiger Kalenderabruf gespeichert."}${schedule.pending_count ? ` ${schedule.pending_count} Änderung(en) warten auf Synchronisation. Automatischer Neuversuch beim Abruf und regelmäßig im Hintergrund.` : ""}`;

export function DashboardAppointments({ options, onChange, onOpen, initiallyOpen = true }: {
  options: AppointmentOptions; onChange?: (options: AppointmentOptions) => void; onOpen: () => void; initiallyOpen?: boolean;
}) {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const query = new URLSearchParams({ days: String(options.days), limit: String(options.limit) });
  if (options.calendar_ids !== null) query.set("calendar_ids", options.calendar_ids.join(","));
  const endpoint = `/api/appointments?${query}`;
  useEffect(() => {
    let active = true;
    setBusy(true); setError("");
    api<Schedule>(endpoint).then(value => { if (active) setSchedule(value); })
      .catch(reason => { if (active) setError(errorMessage(reason)); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [endpoint, refresh]);
  return <details className="panel dashboard-appointments dashboard-expandable" open={initiallyOpen}>
    <summary className="panel-heading"><div><h2>Kalendertermine</h2><p>Nächste {options.days} Tage · maximal {options.limit} Termine</p></div></summary>
    <div className="calendar-content">
      <div className="row-actions"><button className="icon-button" aria-label="Kalendertermine aktualisieren" title="Kalendertermine aktualisieren" disabled={busy} onClick={() => setRefresh(value => value + 1)}><RefreshCw size={16} /></button>
        <button className="text-button" onClick={onOpen}>Alle Termine</button></div>
      {onChange && <fieldset className="calendar-settings-fields">
        <legend>Terminanzeige anpassen</legend>
        <label className="form-label">Zeitraum in Tagen<select aria-label="Zeitraum in Tagen" value={options.days} onChange={event => onChange({ ...options, days: Number(event.target.value) })}>
          {[...new Set([1, 7, 14, 30, 60, 90, 180, 365, options.days])].sort((a, b) => a - b).map(days => <option key={days} value={days}>{days}</option>)}
        </select></label>
        <label className="form-label">Maximale Terminanzahl<select aria-label="Maximale Terminanzahl" value={options.limit} onChange={event => onChange({ ...options, limit: Number(event.target.value) })}>
          {Array.from({ length: 50 }, (_, index) => index + 1).map(limit => <option key={limit} value={limit}>{limit}</option>)}
        </select></label>
        <label className="checkbox-label"><input type="checkbox" checked={options.calendar_ids === null} onChange={event => onChange({ ...options, calendar_ids: event.target.checked ? null : (schedule?.calendars ?? []).map(calendar => calendar.id) })} />Alle angebundenen Kalender (auch künftig hinzugefügte)</label>
        {options.calendar_ids !== null && (schedule?.calendars ?? []).map(calendar => <label className="checkbox-label" key={calendar.id}>
          <input type="checkbox" checked={options.calendar_ids!.includes(calendar.id)} onChange={event => onChange({ ...options, calendar_ids: event.target.checked
            ? [...options.calendar_ids!, calendar.id] : options.calendar_ids!.filter(id => id !== calendar.id) })} />{calendar.name}</label>)}
        <p>Mit „Anordnung speichern“ übernehmen; „Abbrechen“ verwirft die Änderungen.</p>
      </fieldset>}
      {busy && <p role="status">Kalender werden synchronisiert …</p>}
      {error && <p className="form-error" role="alert">{error}</p>}
      {!busy && schedule?.errors.map((message, index) => <p className="form-error" role="alert" key={index}>{message}</p>)}
      {!busy && !error && schedule && !schedule.events.length && <p>{!schedule.calendars.length
        ? "Keine Kalender angebunden. Kalender unter Einstellungen → Kalender einrichten."
        : "Keine Termine im gewählten Zeitraum und den ausgewählten Kalendern gefunden."}</p>}
      {!busy && !error && schedule?.events.map(event => <details className="appointment-entry event-note-text" key={event.id}>
        <summary><strong>{event.title}</strong><br />{event.all_day
          ? `${new Date(event.start).toLocaleDateString("de-DE", { timeZone: "UTC" })} · Ganztägig`
          : displayTime(event.start)} · {event.calendar}</summary>
        <p><strong>Beginn:</strong> {event.all_day ? new Date(event.start).toLocaleDateString("de-DE", { timeZone: "UTC" }) : displayTime(event.start)}<br />
          <strong>Ende:</strong> {event.all_day ? `${new Date(event.end).toLocaleDateString("de-DE", { timeZone: "UTC" })} (exklusiv)` : displayTime(event.end)}</p>
        <p><strong>Ort:</strong> {event.location || "Nicht angegeben"}</p>
        {event.sync_pending && <p role="status">Lokal gespeichert · Synchronisation ausstehend</p>}
        <p>{event.description || "Keine Beschreibung hinterlegt."}</p>
        <p><strong>Erinnerungen:</strong> {event.reminders.length ? event.reminders.map(displayTime).join(", ") : "Keine"}</p>
      </details>)}
      {!busy && !error && schedule && <p>{syncStatus(schedule)}</p>}
    </div>
  </details>;
}

export function CalendarSettings({ admin }: { admin: boolean }) {
  const [config, setConfig] = useState<Configuration | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [choices, setChoices] = useState<Record<string, CalendarChoice[]>>({});
  const endpoint = `/api/settings/calendars?admin=${admin}`;
  useEffect(() => {
    let active = true;
    api<Configuration>(endpoint).then(value => { if (active) setConfig(value); })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [endpoint]);
  function change(id: string, patch: Partial<CalendarConnection>) {
    setSaved(false);
    if ("url" in patch || "username" in patch || "password" in patch) setChoices(current => ({ ...current, [id]: [] }));
    setConfig(current => current && ({ ...current, calendars: current.calendars.map(entry => entry.id === id ? { ...entry, ...patch } : entry) }));
  }
  async function discover(entry: CalendarConnection) {
    setBusy(true); setError(""); setSaved(false);
    try {
      const { password_configured, ...body } = entry;
      const result = await api<{ calendars: CalendarChoice[] }>(`/api/settings/calendars/discover?admin=${admin}`, {
        method: "POST", body: JSON.stringify(body),
      });
      setChoices(current => ({ ...current, [entry.id]: result.calendars }));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  async function persist(event?: FormEvent) {
    event?.preventDefault();
    if (!config) return;
    setBusy(true); setError(""); setSaved(false);
    try {
      const result = await api<Configuration>(endpoint, { method: "PUT", body: JSON.stringify({
        inherit: config.inherit,
        calendars: config.inherit ? [] : config.calendars.map(({ password_configured, ...entry }) => entry),
      }) });
      setConfig(result); setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  async function copy() {
    setBusy(true); setError(""); setSaved(false);
    try {
      setConfig(await api<Configuration>("/api/settings/calendars/copy", { method: "POST" }));
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <form className="panel settings-panel" onSubmit={persist}>
    <h2>{admin ? "Gemeinsame Kalender (systemweit)" : "Persönliche Kalender"}</h2>
    <p>{admin ? "Diese Kalender stehen standardmäßig allen Benutzern zur Verfügung, unabhängig von der gewählten WEG." : "Die persönliche Konfiguration gilt unabhängig von der gewählten WEG und ersetzt die gemeinsamen Kalender vollständig."}</p>
    <p>Öffentliche HTTPS-Serveradresse (auch mit Port, z. B. :8443) oder direkte CalDAV-Kalenderadresse angeben. „Kalender suchen“ erkennt die verfügbaren Kalender. Zugangsdaten werden verschlüsselt gespeichert. Beim Speichern werden Verbindung und Kalenderzugriff geprüft.</p>
    {error && <div className="form-error" role="alert">{error}</div>}
    {!config ? <p>Kalender-Einstellungen werden geladen …</p> : <fieldset disabled={busy} className="calendar-settings-fields">
      {!admin && <>
        <label className="checkbox-label"><input type="checkbox" checked={config.inherit} onChange={event => {
          setSaved(false); setConfig({ ...config, inherit: event.target.checked, calendars: [] });
        }} />Admin-Kalender verwenden (Änderungen automatisch übernehmen)</label>
        <button type="button" className="outline-button" onClick={() => void copy()}>Admin-Konfiguration als eigene Kopie übernehmen</button>
        {config.inherit && <p>Die angezeigte Admin-Konfiguration ist schreibgeschützt. „Speichern“ aktiviert die Übernahme; „Kopie übernehmen“ speichert sofort eine unabhängige Kopie einschließlich der hinterlegten Zugangsdaten.</p>}
      </>}
      {config.calendars.map((entry, index) => <fieldset className="project-entry calendar-connection" key={entry.id} disabled={config.inherit}>
        <legend>Kalender {index + 1}</legend>
        <label className="form-label">Bezeichnung<input required maxLength={120} value={entry.name} onChange={event => change(entry.id, { name: event.target.value })} /></label>
        <label className="form-label">CalDAV-Server- oder Kalenderadresse<input required type="url" maxLength={2048} placeholder="https://kalender.example.de:8443/" value={entry.url} onChange={event => change(entry.id, { url: event.target.value })} /></label>
        <label className="form-label">Benutzername<input maxLength={255} autoComplete="off" value={entry.username} onChange={event => change(entry.id, { username: event.target.value })} /></label>
        <label className="form-label">Passwort / App-Passwort<input type="password" maxLength={1024} autoComplete="new-password" value={entry.password ?? ""} placeholder={entry.password_configured ? "Hinterlegt – leer lassen zum Beibehalten" : "Optional"} onChange={event => change(entry.id, { password: event.target.value })} /></label>
        <button type="button" className="outline-button" disabled={!entry.url || !entry.name} onClick={() => void discover(entry)}><RefreshCw size={16} />Kalender suchen / Verbindung prüfen</button>
        {!!choices[entry.id]?.length && <label className="form-label">Verfügbare Kalender<select aria-label={`Kalenderauswahl ${index + 1}`} value={choices[entry.id].some(choice => choice.url === entry.url) ? entry.url : ""} onChange={event => {
          const choice = choices[entry.id].find(value => value.url === event.target.value);
          if (choice) {
            setSaved(false);
            setConfig({ ...config, calendars: config.calendars.map(calendar => calendar.id === entry.id
              ? { ...calendar, url: choice.url, name: choice.name, color: choice.color || calendar.color, writable: calendar.writable && choice.writable_available } : calendar) });
          }
        }}><option value="">Bitte Kalender auswählen</option>{choices[entry.id].map(choice => <option key={choice.url} value={choice.url}>{choice.name}{choice.writable_available ? "" : " (nur lesen)"}</option>)}</select></label>}
        <label className="checkbox-label"><input type="checkbox" checked={entry.writable} onChange={event => {
          setSaved(false); setConfig({ ...config, calendars: config.calendars.map(calendar => calendar.id === entry.id ? { ...calendar, writable: event.target.checked } : calendar) });
        }} />Beschreibbar (neue Termine, Bearbeiten und Verschieben)</label>
        <div className="form-label">Kalenderfarbe
          <div className="row-actions">
            <input type="color" aria-label={`Farbe Kalender ${index + 1}`} value={entry.color || "#0f766e"} onChange={event => change(entry.id, { color: event.target.value })} />
            <button type="button" className="text-button" onClick={() => change(entry.id, { color: "" })}>{entry.color ? "Standardfarbe verwenden" : "Standardfarbe aktiv"}</button>
          </div>
        </div>
        <button className="text-button delete-link" type="button" onClick={() => {
          setSaved(false); setConfig({ ...config, calendars: config.calendars.filter(calendar => calendar.id !== entry.id) });
        }}><Trash2 size={15} />Kalender entfernen</button>
      </fieldset>)}
      {!config.inherit && <div className="row-actions">
        <button type="button" className="outline-button" disabled={config.calendars.length >= 10} onClick={() => {
          setSaved(false);
          setConfig({ ...config, calendars: [...config.calendars, {
            id: `calendar-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`, name: "", url: "", username: "", password: "", writable: false, color: "",
          }] });
        }}><Plus size={16} />Kalender hinzufügen</button>
        <button type="button" className="text-button" onClick={() => {
          setSaved(false); setConfig({ ...config, calendars: config.calendars.map(entry => ({ ...entry, writable: false })) });
        }}>Alle Kalender nur lesen</button>
      </div>}
      <p>Alle angebundenen Kalender werden gelesen. Beschreibbare Kalender stehen beim Anlegen und Verschieben von Terminen zur Auswahl; der erste beschreibbare Kalender ist die Vorgabe. Die Kalenderfarbe wird beim Auswählen eines gefundenen Kalenders vom Server übernommen und lässt sich ändern. Bei Änderung von Adresse oder Benutzername das Passwort erneut eingeben. Zum Entfernen hinterlegter Zugangsdaten den Kalender entfernen, speichern und neu hinzufügen.</p>
      <button className="primary-button">{busy ? "Wird gespeichert …" : "Speichern"}</button>
      {saved && <p className="settings-success" role="status">Kalender-Einstellungen gespeichert.</p>}
    </fieldset>}
  </form>;
}

export function AppointmentsPage({ rights, meetingAppointmentMarker = "", meetingAppointmentCategory = "", canViewWorkItems = false, canCreateWorkItems = false, onOpenWorkItem, onChanged, selectedActivityId, editSelected, onOpenActivity, onPreviewDocument }: {
  rights: Rights; canViewWorkItems?: boolean; canCreateWorkItems?: boolean; onOpenWorkItem?: (id: number) => void; onChanged?: () => void;
  meetingAppointmentMarker?: string; meetingAppointmentCategory?: string;
  selectedActivityId?: number;
  editSelected?: boolean; onOpenActivity?: (activity: LinkedActivity, edit?: boolean) => void; onPreviewDocument?: (id: number) => void;
}) {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [created, setCreated] = useState("");
  const [eventToEdit, setEventToEdit] = useState<Appointment | null>(null);
  const [occurrenceEdit, setOccurrenceEdit] = useState(false);
  const [selected, setSelected] = useState<Appointment | null>(null);
  const [createStart, setCreateStart] = useState<Date | null>(null);
  const [calendarVersion, setCalendarVersion] = useState(0);
  const [view, setViewState] = useState<"list" | CalendarMode>(() => {
    const stored = localStorage.getItem("appointments-view");
    return stored === "year" || stored === "month" || stored === "week" || stored === "workweek" || stored === "day" ? stored : "list";
  });
  const setView = (next: "list" | CalendarMode) => { localStorage.setItem("appointments-view", next); setViewState(next); };
  const [pendingMove, setPendingMove] = useState<{ event: Appointment; start: Date; end: Date } | null>(null);
  const [moving, setMoving] = useState<Appointment | null>(null);
  const [template, setTemplate] = useState<Appointment | null>(null);
  const [relocating, setRelocating] = useState<Appointment | null>(null);
  const [relocateTarget, setRelocateTarget] = useState("");
  async function performMove(event: Appointment, start: Date, end: Date, scope: "plain" | "single" | "series") {
    const wall = (date: Date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate(), date.getHours(), date.getMinutes());
    const original = new Date(event.start);
    const shiftMinutes = Math.round((event.all_day ? start.getTime() - original.getTime() : wall(start) - wall(original)) / 60000);
    setPendingMove(null); setError("");
    try {
      const result = await api<{ sync_pending: boolean }>("/api/appointments/event", { method: "PATCH", body: JSON.stringify({
        event_id: event.id, title: event.title, description: event.description, location: event.location, all_day: event.all_day,
        start: start.toISOString(), end: end.toISOString(),
        ...(event.all_day ? {} : { tzid: Intl.DateTimeFormat().resolvedOptions().timeZone }),
        ...(scope === "single" ? { occurrence_only: true } : {}),
        ...(scope === "series" ? { series_shift_minutes: shiftMinutes } : {}),
      }) });
      setCreated(result.sync_pending ? "Termin lokal verschoben. Synchronisation wird automatisch nachgeholt." : "Termin verschoben und mit dem Kalender synchronisiert.");
      onChanged?.(); void load();
    } catch (failure) { setError(errorMessage(failure)); void load(); }
  }
  const [linking, setLinking] = useState<Appointment | null>(null);
  const [activity, setActivity] = useState<Appointment | null>(null);
  const [editingActivityLinks, setEditingActivityLinks] = useState(false);
  useEffect(() => {
    let active = true;
    if (selectedActivityId === undefined) return;
    api<Appointment>(`/api/appointments/activities/${selectedActivityId}`).then(record => {
      if (active) { setActivity(record); setEditingActivityLinks(Boolean(editSelected && rights.edit)); }
    }).catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [selectedActivityId, editSelected, rights.edit]);
  const load = useCallback(async () => {
    setBusy(true); setError("");
    try { setSchedule(await api<Schedule>("/api/appointments")); setCalendarVersion(value => value + 1); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const reminders = (schedule?.events ?? []).flatMap(event => event.reminders.map(at => ({ event, at })))
    .filter(entry => new Date(entry.at).getTime() >= Date.now())
    .sort((left, right) => left.at.localeCompare(right.at));
  const writableCalendars = (schedule?.calendars ?? []).filter(entry => entry.writable);
  const renderEntry = (event: Appointment) => schedule && <article className="appointment-entry" key={event.id}>
    <strong>{event.title}</strong><p>{event.all_day ? `${new Date(event.start).toLocaleDateString("de-DE", { timeZone: "UTC" })} · Ganztägig` : `${displayTime(event.start)} – ${displayTime(event.end)}`} · {event.calendar}</p>
    {event.sync_pending && <p role="status">Lokal gespeichert · Synchronisation ausstehend</p>}
    {event.is_recurring && ruleText(event.recurrence_rule, event.series_end_date, event.series_count) && <p className="series-rule">Serie: {ruleText(event.recurrence_rule, event.series_end_date, event.series_count)}</p>}
    {event.location && <p>{event.location}</p>}
    {!!event.attendees?.length && <p><strong>Teilnehmer:</strong> {event.attendees.map(attendeeLine).join(", ")}</p>}
    {!!event.reminder_offsets?.length && <p><strong>Erinnerungen:</strong> {event.reminder_offsets.map(reminderLabel).join(", ")}</p>}
    {event.description && <details className="event-note-text"><summary>Beschreibung</summary><p>{event.description}</p></details>}
    {event.activity_id ? <RecordLinks area="appointments" id={event.activity_id} refreshKey={event} onOpen={onOpenActivity} onPreviewDocument={onPreviewDocument} onChanged={() => { onChanged?.(); void load(); }} />
      : canViewWorkItems && <LinkedWorkItems ids={event.work_item_ids ?? []} onOpen={onOpenWorkItem} />}
    {schedule.writable_calendar_ids.includes(event.calendar_id) && rights.edit &&
      <button className="text-button" onClick={() => { setOccurrenceEdit(false); setEventToEdit(event); }}>{event.is_recurring ? "Serie bearbeiten" : "Termin bearbeiten"}</button>}
    {event.is_recurring && schedule.writable_calendar_ids.includes(event.calendar_id) && rights.edit &&
      <button className="text-button" onClick={() => { setOccurrenceEdit(true); setEventToEdit(event); }}>Nur diesen Termin bearbeiten</button>}
    {schedule.writable_calendar_ids.includes(event.calendar_id) && rights.delete &&
      <button className="text-button delete-link" onClick={() => {
        if (!window.confirm(`„${event.title}“ im Kalender „${event.calendar}“ löschen? Bei Serienterminen wird der gesamte Kalendereintrag gelöscht.`)) return;
        void api(`/api/appointments/event?event_id=${encodeURIComponent(event.id)}`, { method: "DELETE" })
          .then(() => { setSelected(null); setCreated("Termin lokal gelöscht. Die Löschung wird sofort oder bei nächster Verbindung mit dem Kalender synchronisiert."); onChanged?.(); void load(); })
          .catch(reason => setError(errorMessage(reason)));
      }}>{event.is_recurring ? "Ganze Serie löschen" : "Termin löschen"}</button>}
    {event.is_recurring && schedule.writable_calendar_ids.includes(event.calendar_id) && rights.delete &&
      <button className="text-button delete-link" onClick={() => {
        if (!window.confirm(`Nur den Termin „${event.title}“ am ${displayTime(event.start)} aus der Serie löschen?`)) return;
        void api(`/api/appointments/event?event_id=${encodeURIComponent(event.id)}&occurrence_only=true`, { method: "DELETE" })
          .then(() => { setSelected(null); setCreated("Einzeltermin aus der Serie gelöscht. Die Änderung wird sofort oder bei nächster Verbindung mit dem Kalender synchronisiert."); onChanged?.(); void load(); })
          .catch(reason => setError(errorMessage(reason)));
      }}>Nur diesen Termin löschen</button>}
    {rights.create && schedule.write_calendar && <button className="text-button" onClick={() => { setCreated(""); setCreateStart(null); setTemplate(event); setSelected(null); setEditing(true); }}>Duplizieren</button>}
    {rights.edit && writableCalendars.length > 1 && schedule.writable_calendar_ids.includes(event.calendar_id) &&
      <button className="text-button" onClick={() => { setRelocateTarget(writableCalendars.find(entry => entry.id !== event.calendar_id)?.id ?? ""); setRelocating(event); }}>In anderen Kalender verschieben</button>}
    {canViewWorkItems && rights.edit && <button className="text-button" onClick={() => setLinking(event)}>Vorgangszuordnung bearbeiten</button>}
  </article>;
  return <div className="collection-page">
    <div className="page-heading"><div><div className="heading-icon"><CalendarDays size={20} /></div><h1>Termine</h1><p>Anstehende Termine und Kalender-Erinnerungen der nächsten 90 Tage.</p></div>
      <div className="row-actions"><button className="outline-button" disabled={busy} onClick={() => void load()}><RefreshCw size={16} />Aktualisieren</button>
        {rights.create && <button className="primary-button" disabled={!schedule?.write_calendar} onClick={() => { setCreated(""); setCreateStart(null); setTemplate(null); setEditing(true); }}><Plus size={16} />Termin hinzufügen</button>}</div>
    </div>
    {error && <div className="form-error" role="alert">{error}</div>}
    {created && <p className="settings-success" role="status">{created}</p>}
    {busy && <p role="status">Kalender werden synchronisiert …</p>}
    {schedule && <>
      <p>{syncStatus(schedule)} {schedule.write_calendar ? `Neue Termine werden in „${schedule.write_calendar}“ gespeichert.` : "Kein Schreibkalender festgelegt. Kalender unter Einstellungen → Kalender anbinden."}</p>
      {schedule.errors.map((message, index) => <div className="form-error" role="alert" key={index}>{message}</div>)}
      <div className="calendar-switch" role="group" aria-label="Darstellung">
        <button type="button" className="outline-button" aria-pressed={view === "list"} onClick={() => setView("list")}>Liste</button>
        <button type="button" className="outline-button" aria-pressed={view !== "list"} onClick={() => setView(view === "list" ? "month" : view)}>Kalender</button>
      </div>
      {view !== "list" ? <CalendarView mode={view} onModeChange={setView} calendars={schedule.calendars} refreshKey={calendarVersion} onSelect={setSelected}
        onCreate={rights.create && schedule.write_calendar ? start => { setCreated(""); setTemplate(null); setCreateStart(start); setEditing(true); } : undefined}
        canMove={event => rights.edit && schedule.writable_calendar_ids.includes(event.calendar_id)}
        movingEvent={moving} onCancelMove={() => setMoving(null)}
        onResize={(event, end) => {
          setCreated("");
          if (event.is_recurring && !window.confirm(`Nur dieser Termin der Serie „${event.title}“ wird in der Dauer geändert. Fortfahren?`)) return;
          void performMove(event, new Date(event.start), end, event.is_recurring ? "single" : "plain");
        }}
        onMove={(event, start, end) => { setCreated(""); if (event.is_recurring) setPendingMove({ event, start, end }); else void performMove(event, start, end, "plain"); }} />
      : <section className="panel settings-panel"><h2>Anstehende Termine</h2>
        {!schedule.events.length && <p>Keine Termine gefunden. Kalender können unter Einstellungen → Kalender angebunden werden.</p>}
        {schedule.events.map(renderEntry)}
      </section>}
      {view === "list" && <section className="panel settings-panel"><h2>Erinnerungen</h2><p>Erinnerungen aus den Kalendern; Benachrichtigungen erfolgen durch den jeweiligen Kalenderdienst.</p>
        {!reminders.length ? <p>Keine anstehenden Erinnerungen.</p> : reminders.map(({ event, at }, index) => <p key={`${event.id}-${index}`}><strong>{displayTime(at)}</strong> · {event.title} · {event.calendar}</p>)}
      </section>}
    </>}
    {relocating && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="In anderen Kalender verschieben">
      <div className="modal-heading"><h2>In anderen Kalender verschieben</h2><button className="icon-button" onClick={() => setRelocating(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
      <div className="settings-panel"><p>„{relocating.title}“ ({relocating.calendar}) wird mit allen Serien- und Ausnahmedaten in den gewählten Kalender übertragen und im bisherigen Kalender entfernt.</p>
        <label className="form-label">Zielkalender<select value={relocateTarget} onChange={event => setRelocateTarget(event.target.value)}>
          {writableCalendars.filter(entry => entry.id !== relocating.calendar_id).map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
        </select></label></div>
      <div className="modal-footer"><button className="outline-button" onClick={() => setRelocating(null)}>Abbrechen</button>
        <button className="primary-button" disabled={!relocateTarget} onClick={() => {
          const event = relocating;
          setRelocating(null); setSelected(null); setError("");
          api<{ calendar: string; sync_pending: boolean }>("/api/appointments/move-calendar", { method: "POST", body: JSON.stringify({ event_id: event.id, target_calendar_id: relocateTarget }) })
            .then(result => { setCreated(`Termin in „${result.calendar}“ verschoben.${result.sync_pending ? " Synchronisation wird automatisch nachgeholt." : ""}`); onChanged?.(); void load(); })
            .catch(reason => setError(errorMessage(reason)));
        }}>Verschieben</button></div>
    </section></div>}
    {pendingMove && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Serientermin verschieben">
      <div className="modal-heading"><h2>Serientermin verschieben</h2><button className="icon-button" onClick={() => setPendingMove(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
      <div className="settings-panel"><p>„{pendingMove.event.title}“ gehört zu einer Serie. Neuer Beginn: {displayTime(pendingMove.start.toISOString())}.</p>
        <p>Soll nur dieser Termin verschoben werden oder die gesamte Serie um den gleichen Zeitraum?</p></div>
      <div className="modal-footer">
        <button className="outline-button" onClick={() => setPendingMove(null)}>Abbrechen</button>
        <button className="outline-button" onClick={() => void performMove(pendingMove.event, pendingMove.start, pendingMove.end, "single")}>Nur diesen Termin</button>
        <button className="primary-button" onClick={() => void performMove(pendingMove.event, pendingMove.start, pendingMove.end, "series")}>Ganze Serie</button>
      </div>
    </section></div>}
    {selected && !eventToEdit && !linking && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Termin Details">
      <div className="modal-heading"><h2>Termin</h2><button className="icon-button" onClick={() => setSelected(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
      <div className="settings-panel">{renderEntry(selected)}</div>
      <div className="modal-footer">
        {view !== "list" && rights.edit && schedule?.writable_calendar_ids.includes(selected.calendar_id) &&
          <button className="outline-button" onClick={() => { setMoving(selected); setSelected(null); }}>Im Kalender verschieben</button>}
        <button className="outline-button" onClick={() => setSelected(null)}>Schließen</button></div>
    </section></div>}
    {editing && schedule?.write_calendar && <AppointmentEditor calendar={schedule.write_calendar} initialStart={createStart} template={template} writableCalendars={writableCalendars} meetingAppointmentMarker={meetingAppointmentMarker} meetingAppointmentCategory={meetingAppointmentCategory} canViewWorkItems={canViewWorkItems} canCreateWorkItems={canCreateWorkItems} onClose={() => { setEditing(false); setTemplate(null); }} onSaved={pending => {
      setEditing(false); setTemplate(null); setCreated(pending ? "Termin lokal gespeichert. Synchronisation wird automatisch nachgeholt." : "Termin gespeichert und mit dem Kalender synchronisiert."); onChanged?.(); void load();
    }} />}
    {eventToEdit && <AppointmentEditor calendar={eventToEdit.calendar} event={eventToEdit} occurrenceOnly={occurrenceEdit} meetingAppointmentMarker={meetingAppointmentMarker} meetingAppointmentCategory={meetingAppointmentCategory} canViewWorkItems={canViewWorkItems} canCreateWorkItems={canCreateWorkItems} onClose={() => setEventToEdit(null)} onSaved={pending => {
      setEventToEdit(null); setCreated(pending ? "Änderung lokal gespeichert. Synchronisation wird automatisch nachgeholt." : "Termin geändert und mit dem Kalender synchronisiert."); onChanged?.(); void load();
    }} />}
    {linking && <AppointmentLinks event={linking} canCreate={canCreateWorkItems} onClose={() => setLinking(null)} onSaved={() => {
      setLinking(null); onChanged?.(); void load();
    }} />}
    {activity && !editingActivityLinks && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Termin Details">
      <div className="modal-heading"><h2>{activity.title}</h2><button className="icon-button" onClick={() => setActivity(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
      <div className="settings-panel"><p>Stand bei letzter Vorgangszuordnung; aktuelle Kalenderdaten stehen in der Terminliste.</p>
        <p>{displayTime(activity.start)} – {displayTime(activity.end)}</p><p className="event-note-text">{activity.description || "Keine Beschreibung hinterlegt."}</p>
        <RecordLinks area="appointments" id={Number(activity.id)} onOpen={onOpenActivity} onPreviewDocument={onPreviewDocument} onChanged={() => { onChanged?.(); void load(); }} />
      </div><div className="modal-footer"><button className="outline-button" onClick={() => setActivity(null)}>Schließen</button>{rights.edit && <button className="outline-button" onClick={() => setEditingActivityLinks(true)}>Verknüpfungen bearbeiten</button>}</div>
    </section></div>}
    {activity && editingActivityLinks && <RecordLinksDialog area="appointments" id={Number(activity.id)} title={activity.title}
      onClose={() => setEditingActivityLinks(false)} onSaved={() => { setEditingActivityLinks(false); onChanged?.(); void load(); }} />}
  </div>;
}


