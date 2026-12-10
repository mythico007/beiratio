import type { Appointment } from "./appointmentShared";

export type CalendarMode = "year" | "month" | "week" | "workweek" | "day";
export const calendarModeLabels: Record<CalendarMode, string> = { day: "Tag", workweek: "Arbeitswoche", week: "Woche", month: "Monat", year: "Jahr" };

export const HOUR_HEIGHT = 48;
export const palette = ["#0f766e", "#2563eb", "#c2410c", "#7c3aed", "#be123c", "#4d7c0f", "#0e7490", "#a16207"];
export const pad = (value: number) => String(value).padStart(2, "0");
export const dayKey = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
export const parseKey = (key: string) => { const [year, month, day] = key.split("-").map(Number); return new Date(year, month - 1, day); };
export const addDays = (date: Date, count: number) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + count);
export const mondayOf = (date: Date) => addDays(date, -((date.getDay() + 6) % 7));
export const timeLabel = (iso: string) => new Date(iso).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
export const weekdayShort = (date: Date) => date.toLocaleDateString("de-DE", { weekday: "short" });

function isoWeek(date: Date) {
  const target = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
  target.setUTCDate(target.getUTCDate() + 4 - (target.getUTCDay() || 7));
  const yearStart = Date.UTC(target.getUTCFullYear(), 0, 1);
  return Math.ceil(((target.getTime() - yearStart) / 86400000 + 1) / 7);
}

export function visibleDays(mode: CalendarMode, anchor: Date) {
  if (mode === "year") {
    const first = new Date(anchor.getFullYear(), 0, 1);
    const count = Math.round((new Date(anchor.getFullYear() + 1, 0, 1).getTime() - first.getTime()) / 86400000);
    return Array.from({ length: count }, (_, index) => addDays(first, index));
  }
  if (mode === "day") return [anchor];
  if (mode === "week" || mode === "workweek") {
    const monday = mondayOf(anchor);
    return Array.from({ length: mode === "week" ? 7 : 5 }, (_, index) => addDays(monday, index));
  }
  const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  const gridStart = mondayOf(first);
  const daysInMonth = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0).getDate();
  const weeks = Math.ceil((((first.getDay() + 6) % 7) + daysInMonth) / 7);
  return Array.from({ length: weeks * 7 }, (_, index) => addDays(gridStart, index));
}

export function inDay(event: Appointment, day: Date) {
  if (event.all_day) {
    const first = event.start.slice(0, 10);
    const last = event.end.slice(0, 10) > first ? event.end.slice(0, 10) : dayKey(addDays(parseKey(first), 1));
    const key = dayKey(day);
    return first <= key && key < last;
  }
  return new Date(event.start) < addDays(day, 1) && new Date(event.end) > day;
}

type Segment = { event: Appointment; start: number; end: number; column: number; columns: number };

export function layoutDay(events: Appointment[], day: Date): Segment[] {
  const next = addDays(day, 1).getTime();
  const segments = events.filter(event => !event.all_day && inDay(event, day)).map(event => ({
    event, column: 0, columns: 1,
    start: Math.max(0, (new Date(event.start).getTime() - day.getTime()) / 60000),
    end: Math.min((next - day.getTime()) / 60000, (new Date(event.end).getTime() - day.getTime()) / 60000),
  })).sort((left, right) => left.start - right.start || right.end - left.end);
  const result: Segment[] = [];
  let cluster: Segment[] = [];
  let clusterEnd = -1;
  const flush = () => {
    const ends: number[] = [];
    for (const segment of cluster) {
      let column = ends.findIndex(end => end <= segment.start);
      if (column < 0) { column = ends.length; ends.push(segment.end); } else ends[column] = segment.end;
      segment.column = column;
    }
    cluster.forEach(segment => result.push({ ...segment, columns: ends.length }));
    cluster = []; clusterEnd = -1;
  };
  for (const segment of segments) {
    if (cluster.length && segment.start >= clusterEnd) flush();
    cluster.push(segment);
    clusterEnd = Math.max(clusterEnd, segment.end);
  }
  if (cluster.length) flush();
  return result;
}

export function heading(mode: CalendarMode, anchor: Date, days: Date[]) {
  if (mode === "year") return String(anchor.getFullYear());
  if (mode === "month") return anchor.toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  if (mode === "day") return anchor.toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const first = days[0], last = days[days.length - 1];
  return `KW ${isoWeek(first)} · ${first.toLocaleDateString("de-DE", { day: "numeric", month: "short" })} – ${last.toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "numeric" })}`;
}
