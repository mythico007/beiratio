export type RecurrenceRule = { freq: string; interval: number; weekdays: string[]; position: number | null };
export type CalendarInfo = { id: string; name: string; writable?: boolean; color?: string };
export type Attendee = { email: string; name: string; partstat?: string };
export type Appointment = {
  id: string; calendar: string; title: string; start: string; end: string; all_day: boolean;
  description: string; location: string; reminders: string[]; reminder_offsets?: number[]; attendees?: Attendee[];
  is_recurring?: boolean; categories?: string[]; series_end_date?: string | null; series_count?: number | null; recurrence_rule?: RecurrenceRule | null;
  calendar_id: string; work_item_ids?: number[]; activity_id?: number | null;
  sync_pending?: boolean;
};

export const reminderLabel = (minutes: number) => {
  if (minutes === 0) return "Bei Beginn";
  const unit = (value: number, one: string, many: string) => `${value} ${value === 1 ? one : many} vorher`;
  if (minutes % 10080 === 0) return unit(minutes / 10080, "Woche", "Wochen");
  if (minutes % 1440 === 0) return unit(minutes / 1440, "Tag", "Tage");
  if (minutes % 60 === 0) return unit(minutes / 60, "Stunde", "Stunden");
  return unit(minutes, "Minute", "Minuten");
};
export const attendeeLine = (attendee: Attendee) => attendee.name ? `${attendee.name} <${attendee.email}>` : attendee.email;
const mailPattern = /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/;
export function parseAttendees(text: string): { attendees: Attendee[]; invalid: string[] } {
  const attendees: Attendee[] = [], invalid: string[] = [];
  for (const line of text.split(/\r?\n|;/).map(entry => entry.trim()).filter(Boolean)) {
    const match = /^(.*?)\s*<([^>]+)>$/.exec(line);
    const email = (match ? match[2] : line).trim(), name = match ? match[1].trim().replace(/^"|"$/g, "") : "";
    if (mailPattern.test(email)) attendees.push({ email, name }); else invalid.push(line);
  }
  return { attendees, invalid };
}

export const displayTime = (value: string) => new Date(value).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" });
export const localInputTime = (value: string) => {
  const date = new Date(value);
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
};
export const calendarInputDate = (value: string) => value.slice(0, 10);
export const calendarEndInputDate = (value: string) => {
  const date = new Date(`${calendarInputDate(value)}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() - 1);
  return calendarInputDate(date.toISOString());
};
export const inputTimeValue = (value: string, allDay: boolean) => allDay
  ? new Date(`${value}T00:00:00Z`).getTime()
  : new Date(value).getTime();
export const shiftInputTime = (value: string, difference: number, allDay: boolean) => {
  const date = new Date(inputTimeValue(value, allDay) + difference);
  if (allDay) return date.toISOString().slice(0, 10);
  return localInputTime(date.toISOString());
};
export const convertInputTime = (value: string, fromAllDay: boolean, toAllDay: boolean, isEnd = false) => {
  if (!value || fromAllDay === toAllDay) return value;
  if (toAllDay) return value.slice(0, 10);
  if (!isEnd) return `${value.slice(0, 10)}T00:00`;
  const date = new Date(`${value}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + 1);
  return `${date.toISOString().slice(0, 10)}T00:00`;
};
