import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { api, errorMessage } from "./api";
import { WorkItemPicker, workItemLinkValues } from "./WorkItemLinks";
import { RecurrenceFields, recurrenceValues } from "./AppointmentRecurrence";
import { ReminderEditor } from "./AppointmentReminders";
import {
  attendeeLine, calendarEndInputDate, calendarInputDate, convertInputTime, inputTimeValue, localInputTime, parseAttendees, shiftInputTime,
  type Appointment, type CalendarInfo,
} from "./appointmentShared";

const WRITE_CALENDAR_KEY = "appointments-write-calendar";

export function AppointmentEditor({ calendar, event: existing, template = null, writableCalendars = [], occurrenceOnly = false, initialStart = null, meetingAppointmentMarker, meetingAppointmentCategory = "", onClose, onSaved, canViewWorkItems, canCreateWorkItems }: {
  calendar: string; event?: Appointment; template?: Appointment | null; writableCalendars?: CalendarInfo[]; occurrenceOnly?: boolean; initialStart?: Date | null; meetingAppointmentMarker: string; meetingAppointmentCategory?: string; onClose: () => void; onSaved: (pending: boolean) => void; canViewWorkItems: boolean; canCreateWorkItems: boolean;
}) {
  const source = existing ?? template ?? undefined;
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [allDay, setAllDay] = useState(source?.all_day ?? false);
  const [seriesEndChanged, setSeriesEndChanged] = useState(false);
  const [ruleEdit, setRuleEdit] = useState(false);
  const [reminders, setReminders] = useState<number[]>(source?.reminder_offsets ?? []);
  const [remindersChanged, setRemindersChanged] = useState(false);
  const initialAttendees = (source?.attendees ?? []).map(attendeeLine).join("\n");
  const [attendeesText, setAttendeesText] = useState(initialAttendees);
  const [calendarId, setCalendarId] = useState(() => {
    const remembered = localStorage.getItem(WRITE_CALENDAR_KEY);
    return writableCalendars.find(entry => entry.id === remembered)?.id ?? writableCalendars[0]?.id ?? "";
  });
  const [conflicts, setConflicts] = useState<Appointment[]>([]);
  const [startValue, setStartValue] = useState(source ? allDay ? calendarInputDate(source.start) : localInputTime(source.start) : initialStart ? localInputTime(initialStart.toISOString()) : "");
  const [endValue, setEndValue] = useState(source ? allDay ? calendarEndInputDate(source.end) : localInputTime(source.end) : initialStart ? localInputTime(new Date(initialStart.getTime() + 3600000).toISOString()) : "");
  useEffect(() => {
    if (!startValue || !endValue) { setConflicts([]); return; }
    const begins = allDay ? new Date(`${startValue}T00:00:00Z`) : new Date(startValue);
    const finishes = allDay ? new Date(new Date(`${endValue}T00:00:00Z`).getTime() + 86400000) : new Date(endValue);
    if (!(finishes > begins) || finishes.getTime() - begins.getTime() > 62 * 86400000) { setConflicts([]); return; }
    let active = true;
    const timer = window.setTimeout(() => {
      const day = (date: Date, shift: number) => new Date(date.getTime() + shift * 86400000).toISOString().slice(0, 10);
      api<{ events: Appointment[] }>(`/api/appointments?start=${day(begins, -1)}&end=${day(finishes, 2)}`).then(result => {
        if (!active) return;
        const own = existing ? existing.id.replace(/:\d{4}-\d{2}-\d{2}T.*$/, "") : "";
        setConflicts(result.events.filter(other => other.all_day === allDay && !(own && other.id.startsWith(`${own}:`))
          && new Date(other.start) < finishes && new Date(other.end) > begins).slice(0, 5));
      }).catch(() => { if (active) setConflicts([]); });
    }, 400);
    return () => { active = false; window.clearTimeout(timer); };
  }, [startValue, endValue, allDay, existing]);
  function changeStart(next: string) {
    if (!startValue || !next) {
      setStartValue(next);
      setEndValue(next);
      return;
    }
    if (endValue) {
      const difference = inputTimeValue(next, allDay) - inputTimeValue(startValue, allDay);
      setEndValue(shiftInputTime(endValue, difference, allDay));
    }
    setStartValue(next);
  }
  function changeAllDay(nextAllDay: boolean) {
    setStartValue(value => convertInputTime(value, allDay, nextAllDay));
    setEndValue(value => convertInputTime(value, allDay, nextAllDay, true));
    setAllDay(nextAllDay);
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const rawStart = String(form.get("start") ?? "");
    const rawEnd = String(form.get("end") ?? "");
    const startTime = inputTimeValue(rawStart, allDay);
    const endTime = inputTimeValue(rawEnd, allDay) + (allDay ? 24 * 60 * 60 * 1000 : 0);
    if (!rawStart || !rawEnd || endTime <= startTime) {
      setError("Das Ende muss nach dem Beginn liegen.");
      return;
    }
    const allDayEnd = new Date(`${rawEnd}T00:00:00Z`);
    allDayEnd.setUTCDate(allDayEnd.getUTCDate() + 1);
    const title = String(form.get("title") ?? "").trim();
    const marker = meetingAppointmentMarker.trim();
    const addMarker = !existing && marker && form.get("prepend_meeting_marker") === "on"
      && !title.toLocaleLowerCase("de").startsWith(marker.toLocaleLowerCase("de"));
    if ((addMarker ? `${marker}: ${title}` : title).length > 240) {
      setError("Der Titel darf einschließlich Textmarke höchstens 240 Zeichen lang sein.");
      return;
    }
    const recurrence = existing ? "" : String(form.get("recurrence") ?? "");
    const recurrenceUntil = String(form.get("recurrence_until") ?? "");
    const recurrenceCount = String(form.get("recurrence_count") ?? "");
    if ((!existing || ruleEdit) && form.get("recurrence") && recurrenceUntil && recurrenceCount) {
      setError("Serienende: bitte entweder Datum oder Anzahl angeben.");
      return;
    }
    const parsedAttendees = parseAttendees(attendeesText);
    if (parsedAttendees.invalid.length) {
      setError(`Ungültige E-Mail-Adresse bei den Teilnehmern: ${parsedAttendees.invalid.join(", ")}`);
      return;
    }
    const attendeesChanged = attendeesText.trim() !== initialAttendees.trim();
    setSaving(true); setError("");
    try {
      const result = await api<{ sync_pending: boolean }>(existing ? "/api/appointments/event" : "/api/appointments", { method: existing ? "PATCH" : "POST", body: JSON.stringify({
        ...(existing ? { event_id: existing.id } : {}),
        ...(!existing && writableCalendars.length > 1 && calendarId ? { calendar_id: calendarId } : {}),
        ...(existing ? (remindersChanged ? { reminders_minutes: reminders } : {}) : reminders.length ? { reminders_minutes: reminders } : {}),
        ...(existing ? (attendeesChanged ? { attendees: parsedAttendees.attendees } : {}) : parsedAttendees.attendees.length ? { attendees: parsedAttendees.attendees } : {}),
        ...(!existing && meetingAppointmentCategory.trim() && form.get("assign_meeting_category") === "on"
          ? { categories: [meetingAppointmentCategory.trim()] } : {}),
        ...(existing && meetingAppointmentCategory.trim() ? { categories: [
          ...(existing.categories ?? []).filter(name => name.toLocaleLowerCase("de") !== meetingAppointmentCategory.trim().toLocaleLowerCase("de")),
          ...(form.get("assign_meeting_category") === "on" ? [meetingAppointmentCategory.trim()] : []),
        ] } : {}),
        ...(!existing && recurrence ? recurrenceValues(form, rawStart) : {}),
        ...(existing?.is_recurring && occurrenceOnly ? { occurrence_only: true } : {}),
        ...(existing?.is_recurring && !occurrenceOnly && ruleEdit ? recurrenceValues(form, rawStart) : {}),
        ...(existing?.is_recurring && !occurrenceOnly && !ruleEdit && seriesEndChanged ? {
          series_end_date: form.get("series_end_date") || null,
        } : {}),
        ...(allDay ? {} : { tzid: Intl.DateTimeFormat().resolvedOptions().timeZone }),
        title: addMarker ? `${marker}: ${title}` : title,
        start: allDay ? new Date(`${rawStart}T00:00:00Z`).toISOString() : new Date(rawStart).toISOString(),
        end: allDay ? allDayEnd.toISOString() : new Date(rawEnd).toISOString(),
        all_day: allDay, location: form.get("location"),
        description: form.get("description"),
        ...workItemLinkValues(form),
      }) });
      if (!existing && writableCalendars.length > 1 && calendarId) localStorage.setItem(WRITE_CALENDAR_KEY, calendarId);
      onSaved(result.sync_pending);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><form className="record-modal" role="dialog" aria-modal="true" aria-label={existing ? "Termin bearbeiten" : "Termin hinzufügen"} onSubmit={submit}>
    <div className="modal-heading"><h2>{existing?.is_recurring && occurrenceOnly ? "Einzeltermin der Serie bearbeiten" : existing?.is_recurring ? "Terminserie bearbeiten" : existing ? "Termin bearbeiten" : template ? "Termin duplizieren" : "Termin hinzufügen"}</h2><button className="icon-button" type="button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
    <fieldset className="modal-fields" disabled={saving}>
      <p className="wide-field">Kalender: {existing ? calendar : writableCalendars.find(entry => entry.id === calendarId)?.name ?? calendar}. Zeiten in Ihrer lokalen Zeitzone. {existing?.is_recurring && occurrenceOnly ? "Änderungen gelten nur für diesen Termin; die übrige Serie bleibt unverändert." : existing?.is_recurring ? "Änderungen gelten für die gesamte Serie, unabhängig davon, welchen Einzeltermin Sie geöffnet haben." : existing ? "Änderungen gelten für den gesamten Kalendereintrag." : ""}</p>
      {!existing && writableCalendars.length > 1 && <label className="form-label wide-field">Kalender<select name="calendar_id" value={calendarId} onChange={event => setCalendarId(event.target.value)}>
        {writableCalendars.map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
      </select></label>}
      <label className="form-label wide-field">Titel<input name="title" required maxLength={240} defaultValue={source?.title ?? ""} /></label>
      {!existing && meetingAppointmentMarker.trim() && <label className="checkbox-label wide-field">
        <input type="checkbox" name="prepend_meeting_marker" />„{meetingAppointmentMarker.trim()}“ vor den Titel setzen
      </label>}
      {meetingAppointmentCategory.trim() && <label className="checkbox-label wide-field">
        <input type="checkbox" name="assign_meeting_category" defaultChecked={(source?.categories ?? []).some(name => name.toLocaleLowerCase("de") === meetingAppointmentCategory.trim().toLocaleLowerCase("de"))} />Kalenderkategorie „{meetingAppointmentCategory.trim()}“ zuweisen
      </label>}
      <label className="checkbox-label wide-field"><input type="checkbox" checked={allDay} onChange={event => changeAllDay(event.target.checked)} />Ganztägiger Termin</label>
      <label className="form-label">Beginn<input name="start" type={allDay ? "date" : "datetime-local"} required value={startValue}
        onChange={event => changeStart(event.target.value)} /></label>
      <label className="form-label">{allDay ? "Ende (einschließlich)" : "Ende"}<input name="end" type={allDay ? "date" : "datetime-local"} required
        min={startValue || undefined} disabled={!startValue} value={endValue} onChange={event => setEndValue(event.target.value)} /></label>
      {conflicts.length > 0 && <p role="status" className="wide-field appointment-conflict">Überschneidung mit: {conflicts.map(other => `${other.title} (${other.all_day ? "ganztägig" : `${new Date(other.start).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}–${new Date(other.end).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`}, ${other.calendar})`).join("; ")}. Speichern ist trotzdem möglich.</p>}
      {!existing && <RecurrenceFields initial={template?.recurrence_rule ?? null} startValue={startValue} allowNone seriesEnd={template?.series_end_date} seriesCount={template?.series_count} />}
      {existing?.is_recurring && !occurrenceOnly && <>
        <label className="checkbox-label wide-field"><input type="checkbox" checked={ruleEdit} onChange={event => setRuleEdit(event.target.checked)} />Wiederholungsregel ändern (ersetzt bisherige Ausnahmen)</label>
        {ruleEdit
          ? <RecurrenceFields initial={existing.recurrence_rule ?? null} startValue={startValue} allowNone seriesEnd={existing.series_end_date} seriesCount={existing.series_count} />
          : <>
            <label className="form-label wide-field">Serie endet am (optional)<input name="series_end_date" type="date" defaultValue={existing.series_end_date ?? ""} onChange={() => setSeriesEndChanged(true)} /></label>
            {existing.series_count != null && !existing.series_end_date && <p className="wide-field">Die Serie endet aktuell nach {existing.series_count} Terminen. Wenn Sie ein Enddatum festlegen, wird diese Anzahl durch das Datum ersetzt.</p>}
          </>}
      </>}
      <label className="form-label">Ort<input name="location" maxLength={500} defaultValue={source?.location ?? ""} /></label>
      <ReminderEditor value={reminders} onChange={next => { setReminders(next); setRemindersChanged(true); }} />
      <label className="form-label wide-field">Teilnehmer (E-Mail, eine Adresse je Zeile; optional „Name &lt;adresse&gt;“)<textarea name="attendees" rows={3} maxLength={5000} placeholder={"anna@example.com\nBernd Beispiel <bernd@example.com>"} value={attendeesText} onChange={event => setAttendeesText(event.target.value)} />
        <small>Teilnehmer werden nur im Kalendereintrag vermerkt; es werden keine Einladungen versendet.</small></label>
      <label className="form-label wide-field">Beschreibung<textarea name="description" rows={4} maxLength={20000} defaultValue={source?.description ?? ""} /></label>
      {canViewWorkItems && <WorkItemPicker initialIds={existing?.work_item_ids ?? []} canCreate={canCreateWorkItems} />}
    </fieldset>
    {error && <div className="form-error" role="alert">{error}</div>}
    <div className="modal-footer"><button type="button" className="outline-button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" disabled={saving}>{saving ? "Wird übertragen …" : existing ? "Änderungen speichern" : "Im Kalender speichern"}</button></div>
  </form></div>;
}

export function AppointmentLinks({ event, canCreate, onClose, onSaved }: {
  event: Appointment; canCreate: boolean; onClose: () => void; onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function submit(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    const values = workItemLinkValues(new FormData(formEvent.currentTarget));
    setSaving(true); setError("");
    try {
      await api("/api/appointments/links", { method: "PATCH", body: JSON.stringify({
        event_id: event.id, calendar_id: event.calendar_id, ...values,
      }) });
      onSaved();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><form className="record-modal" onSubmit={submit}>
    <div className="modal-heading"><h2>Vorgangszuordnung: {event.title}</h2><button type="button" className="icon-button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
    <fieldset className="modal-fields" disabled={saving}><WorkItemPicker initialIds={event.work_item_ids ?? []} canCreate={canCreate} /></fieldset>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="modal-footer"><button type="button" className="outline-button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" disabled={saving}>Speichern</button></div>
  </form></div>;
}
