import { useState } from "react";
import type { RecurrenceRule } from "./appointmentShared";

const weekdayCodes = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"];
const weekdayLabels: Record<string, string> = { MO: "Mo", TU: "Di", WE: "Mi", TH: "Do", FR: "Fr", SA: "Sa", SU: "So" };
const frequencyUnits: Record<string, [string, string, string]> = { daily: ["Tag", "Tage", "Täglich"], weekly: ["Woche", "Wochen", "Wöchentlich"], monthly: ["Monat", "Monate", "Monatlich"], yearly: ["Jahr", "Jahre", "Jährlich"] };
const positionLabels: Record<string, string> = { "1": "ersten", "2": "zweiten", "3": "dritten", "4": "vierten", "-1": "letzten" };
const longWeekdays: Record<string, string> = { MO: "Montag", TU: "Dienstag", WE: "Mittwoch", TH: "Donnerstag", FR: "Freitag", SA: "Samstag", SU: "Sonntag" };

export function ruleText(rule: RecurrenceRule | null | undefined, until?: string | null, count?: number | null) {
  const units = rule ? frequencyUnits[rule.freq] : null;
  if (!rule || !units) return "";
  const every = rule.interval > 1 ? `Alle ${rule.interval} ${units[1]}` : units[2];
  const days = rule.weekdays.map(day => longWeekdays[day]).filter(Boolean);
  const detail = rule.position !== null && days.length ? ` am ${positionLabels[String(rule.position)] ?? rule.position} ${days[0]}`
    : days.length ? ` (${days.join(", ")})` : "";
  const end = until ? `, bis ${until.slice(8, 10)}.${until.slice(5, 7)}.${until.slice(0, 4)}` : count ? `, ${count} Termine` : "";
  return `${every}${detail}${end}`;
}

export function RecurrenceFields({ initial, startValue, allowNone, seriesEnd, seriesCount }: {
  initial: RecurrenceRule | null; startValue: string; allowNone: boolean; seriesEnd?: string | null; seriesCount?: number | null;
}) {
  const [freq, setFreq] = useState(initial?.freq ?? (allowNone ? "" : "weekly"));
  const [monthMode, setMonthMode] = useState(initial?.position ? "position" : "day");
  const [days, setDays] = useState<string[]>(initial?.weekdays ?? []);
  const startDay = startValue ? weekdayCodes[new Date(`${startValue.slice(0, 10)}T12:00:00`).getDay()] : "MO";
  return <>
    <label className="form-label">Wiederholung<select name="recurrence" value={freq} onChange={event => setFreq(event.target.value)}>
      {allowNone && <option value="">Keine</option>}<option value="daily">Täglich</option><option value="weekly">Wöchentlich</option><option value="monthly">Monatlich</option><option value="yearly">Jährlich</option>
    </select></label>
    {freq && <>
      <label className="form-label">Alle (Intervall)<input name="recurrence_interval" type="number" min={1} max={99} defaultValue={initial?.interval ?? 1} /></label>
      {freq === "weekly" && <fieldset className="wide-field recurrence-weekdays"><legend>Wochentage (ohne Auswahl: Wochentag des Beginns)</legend>
        {["MO", "TU", "WE", "TH", "FR", "SA", "SU"].map(day => <label key={day} className="checkbox-label">
          <input type="checkbox" name="recurrence_weekday" value={day} checked={days.includes(day)}
            onChange={event => setDays(current => event.target.checked ? [...current, day] : current.filter(entry => entry !== day))} />{weekdayLabels[day]}
        </label>)}
        {days.length > 0 && !days.includes(startDay) && <p role="status" className="wide-field">Hinweis: Der Beginn ({weekdayLabels[startDay]}) liegt nicht auf den gewählten Wochentagen und zählt trotzdem als erster Termin der Serie.</p>}
      </fieldset>}
      {freq === "monthly" && <>
        <label className="form-label">Monatlich am<select name="recurrence_month_mode" value={monthMode} onChange={event => setMonthMode(event.target.value)}>
          <option value="day">gleichen Kalendertag</option><option value="position">n-ten Wochentag</option>
        </select></label>
        {monthMode === "position" && <label className="form-label">Position ({weekdayLabels[initial?.weekdays[0] ?? startDay]})<select name="recurrence_position" defaultValue={initial?.position ?? 1}>
          <option value="1">Erster</option><option value="2">Zweiter</option><option value="3">Dritter</option><option value="4">Vierter</option><option value="-1">Letzter</option>
        </select></label>}
      </>}
      <label className="form-label">Serie endet am<input name="recurrence_until" type="date" defaultValue={seriesEnd ?? ""} /></label>
      <label className="form-label">oder nach (Anzahl Termine)<input name="recurrence_count" type="number" min={2} max={999} defaultValue={seriesEnd ? "" : seriesCount ?? ""} /></label>
    </>}
  </>;
}

export function recurrenceValues(form: FormData, startValue: string) {
  const freq = String(form.get("recurrence") ?? "");
  if (!freq) return { recurrence: null };
  const until = String(form.get("recurrence_until") ?? "");
  const count = String(form.get("recurrence_count") ?? "");
  const position = form.get("recurrence_month_mode") === "position" ? Number(form.get("recurrence_position") || 1) : null;
  const weekdays = position !== null
    ? [weekdayCodes[new Date(`${startValue.slice(0, 10)}T12:00:00`).getDay()]]
    : freq === "weekly" ? form.getAll("recurrence_weekday").map(String) : [];
  return {
    recurrence: freq, recurrence_interval: Number(form.get("recurrence_interval") || 1),
    recurrence_until: until || null, recurrence_count: count ? Number(count) : null,
    recurrence_weekdays: weekdays, recurrence_position: position,
  };
}
