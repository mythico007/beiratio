import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Download, Printer } from "lucide-react";
import { api, apiResponse, errorMessage } from "./api";
import type { Appointment, CalendarInfo } from "./appointmentShared";
import {
  addDays, calendarModeLabels, dayKey, heading, HOUR_HEIGHT, inDay, layoutDay, pad, palette, parseKey, timeLabel, visibleDays, weekdayShort,
  type CalendarMode,
} from "./calendarUtils";

export type { CalendarMode } from "./calendarUtils";

export function CalendarView({ mode, onModeChange, calendars, refreshKey, onSelect, onCreate, canMove, onMove, onResize, movingEvent = null, onCancelMove }: {
  mode: CalendarMode; onModeChange: (mode: CalendarMode) => void;
  calendars: CalendarInfo[]; refreshKey: number; onSelect: (event: Appointment) => void;
  onCreate?: (start: Date) => void;
  canMove?: (event: Appointment) => boolean; onMove?: (event: Appointment, start: Date, end: Date) => void;
  onResize?: (event: Appointment, end: Date) => void;
  movingEvent?: Appointment | null; onCancelMove?: () => void;
}) {
  const [anchor, setAnchor] = useState(() => { const now = new Date(); return new Date(now.getFullYear(), now.getMonth(), now.getDate()); });
  const [events, setEvents] = useState<Appointment[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(false);
  const [hidden, setHidden] = useState<string[]>([]);
  const scroller = useRef<HTMLDivElement | null>(null);
  const days = useMemo(() => visibleDays(mode, anchor), [mode, anchor]);
  const rangeStart = dayKey(addDays(days[0], -1));
  const rangeEnd = dayKey(addDays(days[days.length - 1], 2));
  const colorOf = (calendarId: string) => calendars.find(entry => entry.id === calendarId)?.color
    || palette[Math.max(0, calendars.findIndex(entry => entry.id === calendarId)) % palette.length];
  const [exporting, setExporting] = useState(false);
  async function exportIcs() {
    const from = dayKey(days[0]), until = dayKey(addDays(days[days.length - 1], 1));
    const visible = calendars.filter(entry => !hidden.includes(entry.id)).map(entry => entry.id);
    setExporting(true); setLoadError("");
    try {
      const response = await apiResponse(`/api/appointments/export.ics?start=${from}&end=${until}&calendar_ids=${encodeURIComponent(visible.join(","))}`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url; link.download = `termine-${from}-${until}.ics`;
      document.body.appendChild(link); link.click(); link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) { setLoadError(errorMessage(failure)); }
    finally { setExporting(false); }
  }
  const todayKey = dayKey(new Date());

  useEffect(() => {
    let active = true;
    setLoading(true); setLoadError("");
    api<{ events: Appointment[]; errors: string[] }>(`/api/appointments?start=${rangeStart}&end=${rangeEnd}`)
      .then(result => { if (active) { setEvents(result.events); setErrors(result.errors); } })
      .catch(failure => { if (active) setLoadError(errorMessage(failure)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [rangeStart, rangeEnd, refreshKey]);

  useEffect(() => {
    if ((mode === "week" || mode === "workweek" || mode === "day") && scroller.current) scroller.current.scrollTop = 7 * HOUR_HEIGHT - 10;
  }, [mode]);

  const shown = events.filter(event => !hidden.includes(event.calendar_id));
  const sorted = (list: Appointment[]) => [...list].sort((left, right) => left.start.localeCompare(right.start) || left.title.localeCompare(right.title, "de"));
  const step = (direction: number) => setAnchor(current => {
    if (mode === "week" || mode === "workweek" || mode === "day") return addDays(current, direction * (mode === "day" ? 1 : 7));
    const target = mode === "year" ? new Date(current.getFullYear() + direction, current.getMonth(), 1) : new Date(current.getFullYear(), current.getMonth() + direction, 1);
    const last = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
    return new Date(target.getFullYear(), target.getMonth(), Math.min(current.getDate(), last));
  });

  const drag = useRef<{ event: Appointment; grabMinutes: number } | null>(null);
  const [resize, setResize] = useState<{ id: string; endMinutes: number } | null>(null);
  const justResized = useRef(false);
  const startResize = (pointerEvent: React.PointerEvent, event: Appointment, day: Date) => {
    const column = (pointerEvent.currentTarget as HTMLElement).closest(".calendar-day-column") as HTMLElement | null;
    if (!column || !onResize) return;
    const rect = column.getBoundingClientRect();
    const startMinutes = (new Date(event.start).getTime() - day.getTime()) / 60000;
    const toMinutes = (clientY: number) => Math.max(startMinutes + 15, Math.min(1440, Math.round((clientY - rect.top) / rect.height * 96) * 15));
    const move = (moveEvent: PointerEvent) => setResize({ id: event.id, endMinutes: toMinutes(moveEvent.clientY) });
    const finish = (upEvent: PointerEvent, apply: boolean) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
      justResized.current = true;
      window.setTimeout(() => { justResized.current = false; }, 0);
      setResize(null);
      const end = new Date(day.getFullYear(), day.getMonth(), day.getDate(), 0, toMinutes(upEvent.clientY));
      if (apply && end.getTime() !== new Date(event.end).getTime()) onResize(event, end);
    };
    const up = (upEvent: PointerEvent) => finish(upEvent, true);
    const cancel = (cancelEvent: PointerEvent) => finish(cancelEvent, false);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel);
  };
  const pickDay = (day: Date, minutes?: number) => {
    if (!movingEvent) return;
    drag.current = { event: movingEvent, grabMinutes: 0 };
    moveToDay(day, movingEvent.all_day ? undefined : minutes);
    onCancelMove?.();
  };
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const keyMove = (key: React.KeyboardEvent, event: Appointment) => {
    const direction = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[key.key];
    if (!key.altKey || !direction || !onMove) return;
    key.preventDefault();
    const duration = new Date(event.end).getTime() - new Date(event.start).getTime();
    const original = new Date(event.start);
    const start = event.all_day ? new Date(original.getTime() + (direction[0] + direction[1] * 7) * 86400000)
      : new Date(original.getFullYear(), original.getMonth(), original.getDate() + direction[0], original.getHours(), original.getMinutes() + direction[1] * 30);
    onMove(event, start, new Date(start.getTime() + duration));
  };
  const dragProps = (event: Appointment) => canMove?.(event) && onMove ? {
    draggable: true,
    "aria-keyshortcuts": "Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight",
    onKeyDown: (key: React.KeyboardEvent) => keyMove(key, event),
    onDragStart: (dragEvent: React.DragEvent<HTMLButtonElement>) => {
      dragEvent.dataTransfer.effectAllowed = "move";
      dragEvent.dataTransfer.setData("text/plain", event.id);
      const rect = dragEvent.currentTarget.getBoundingClientRect();
      drag.current = { event, grabMinutes: event.all_day ? 0 : Math.max(0, (dragEvent.clientY - rect.top) / HOUR_HEIGHT * 60) };
    },
    onDragEnd: () => { drag.current = null; },
  } : {};
  const allowDrop = (dragEvent: React.DragEvent) => { if (drag.current) dragEvent.preventDefault(); };
  const moveToDay = (day: Date, minutes?: number) => {
    const dragged = drag.current;
    drag.current = null;
    if (!dragged || !onMove) return;
    const { event } = dragged;
    const duration = new Date(event.end).getTime() - new Date(event.start).getTime();
    if (event.all_day) {
      const shift = (parseKey(dayKey(day)).getTime() - parseKey(event.start.slice(0, 10)).getTime()) / 86400000;
      const start = new Date(`${dayKey(day)}T00:00:00Z`);
      if (Math.round(shift) !== 0) onMove(event, start, new Date(start.getTime() + duration));
      return;
    }
    const original = new Date(event.start);
    const start = new Date(day.getFullYear(), day.getMonth(), day.getDate(), minutes === undefined ? original.getHours() : 0, minutes === undefined ? original.getMinutes() : minutes);
    if (start.getTime() !== original.getTime()) onMove(event, start, new Date(start.getTime() + duration));
  };

  const chip = (event: Appointment) => <button key={event.id} type="button" className="calendar-chip" style={{ "--cal-color": colorOf(event.calendar_id) } as React.CSSProperties}
    title={`${event.title} · ${event.calendar}`} onClick={() => onSelect(event)} {...dragProps(event)}>
    {!event.all_day && <span className="calendar-chip-time">{timeLabel(event.start)}</span>}{event.title}
  </button>;

  return <section className="panel calendar-view" aria-label="Kalenderansicht"
    onTouchStart={touch => { swipe.current = touch.touches.length === 1 ? { x: touch.touches[0].clientX, y: touch.touches[0].clientY } : null; }}
    onTouchEnd={touch => {
      const start = swipe.current;
      swipe.current = null;
      if (!start || movingEvent || resize) return;
      const dx = touch.changedTouches[0].clientX - start.x, dy = touch.changedTouches[0].clientY - start.y;
      if (Math.abs(dx) > 70 && Math.abs(dy) < 40) step(dx < 0 ? 1 : -1);
    }}>
    <div className="calendar-toolbar">
      <div className="calendar-nav">
        <button type="button" className="outline-button" onClick={() => step(-1)} aria-label="Zurück"><ChevronLeft size={16} /></button>
        <button type="button" className="outline-button" onClick={() => { const now = new Date(); setAnchor(new Date(now.getFullYear(), now.getMonth(), now.getDate())); }}>Heute</button>
        <button type="button" className="outline-button" onClick={() => step(1)} aria-label="Weiter"><ChevronRight size={16} /></button>
        <input type="date" aria-label="Zu Datum springen" value={dayKey(anchor)} onChange={event => event.target.value && setAnchor(parseKey(event.target.value))} />
      </div>
      <h2 className="calendar-title" aria-live="polite">{heading(mode, anchor, days)}</h2>
      <div className="calendar-modes" role="group" aria-label="Ansicht">
        {(Object.keys(calendarModeLabels) as CalendarMode[]).reverse().map(entry => <button key={entry} type="button" className="outline-button" aria-pressed={mode === entry} onClick={() => onModeChange(entry)}>{calendarModeLabels[entry]}</button>)}
      </div>
      <div className="calendar-output" role="group" aria-label="Ausgabe">
        <button type="button" className="outline-button" onClick={() => window.print()}><Printer size={15} /> Drucken / PDF</button>
        <button type="button" className="outline-button" disabled={exporting} onClick={() => void exportIcs()}><Download size={15} /> ICS-Export</button>
      </div>
    </div>
    {calendars.length > 1 && <div className="calendar-legend" role="group" aria-label="Kalender ein- oder ausblenden">
      {calendars.map(entry => <button key={entry.id} type="button" className="calendar-legend-item" aria-pressed={!hidden.includes(entry.id)} style={{ "--cal-color": colorOf(entry.id) } as React.CSSProperties}
        onClick={() => setHidden(current => current.includes(entry.id) ? current.filter(id => id !== entry.id) : [...current, entry.id])}>{entry.name}</button>)}
    </div>}
    {movingEvent && <div className="calendar-move-banner" role="status">
      „{movingEvent.title}“ verschieben: Tippen Sie auf {movingEvent.all_day ? "den neuen Tag" : "den neuen Tag bzw. die neue Zeit"}.
      <button type="button" className="outline-button" onClick={() => onCancelMove?.()}>Abbrechen</button>
    </div>}
    {loading && <p role="status">Termine werden geladen …</p>}
    {loadError && <div className="form-error" role="alert">{loadError}</div>}
    {errors.map((message, index) => <div className="form-error" role="alert" key={index}>{message}</div>)}
    {mode === "year" ? <div className="calendar-year">
      {Array.from({ length: 12 }, (_, monthIndex) => {
        const first = new Date(anchor.getFullYear(), monthIndex, 1);
        return <div key={monthIndex} className="calendar-minimonth">
          <button type="button" className="calendar-minimonth-title" onClick={() => { setAnchor(first); onModeChange("month"); }}>{first.toLocaleDateString("de-DE", { month: "long" })}</button>
          <div className="calendar-minigrid">
            {visibleDays("month", first).slice(0, 7).map(day => <span key={day.getDay()} className="calendar-miniweekday">{weekdayShort(day).slice(0, 2)}</span>)}
            {visibleDays("month", first).map(day => {
              const inMonth = day.getMonth() === monthIndex;
              const count = inMonth ? shown.filter(event => inDay(event, day)).length : 0;
              const key = dayKey(day);
              if (!inMonth) return <span key={key} />;
              return <button key={key} type="button" className={`calendar-miniday${count ? " calendar-miniday-busy" : ""}${key === todayKey ? " calendar-cell-today" : ""}`}
                aria-label={`${day.toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long" })}${count ? `: ${count} Termin${count > 1 ? "e" : ""}` : ""}`}
                title={count ? `${count} Termin${count > 1 ? "e" : ""}` : undefined} onClick={() => { setAnchor(day); onModeChange("day"); }}>{day.getDate()}</button>;
            })}
          </div>
        </div>;
      })}
    </div> : mode === "month" ? <div className="calendar-month" role="grid" aria-label={heading(mode, anchor, days)}>
      {days.slice(0, 7).map(day => <div key={day.getDay()} className="calendar-weekday" role="columnheader">{weekdayShort(day)}</div>)}
      {days.map(day => {
        const key = dayKey(day);
        const list = sorted(shown.filter(event => inDay(event, day)));
        return <div key={key} role="gridcell" className={`calendar-cell${day.getMonth() !== anchor.getMonth() ? " calendar-cell-outside" : ""}${key === todayKey ? " calendar-cell-today" : ""}`}
          onDragOver={allowDrop} onDrop={dropEvent => { dropEvent.preventDefault(); moveToDay(day); }}
          onClickCapture={movingEvent ? clickEvent => { clickEvent.preventDefault(); clickEvent.stopPropagation(); pickDay(day); } : undefined}>
          <button type="button" className="calendar-daynumber" aria-label={day.toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long" })}
            onClick={() => { setAnchor(day); onModeChange("day"); }}>{day.getDate()}</button>
          {onCreate && <button type="button" className="calendar-add" aria-label={`Termin am ${day.toLocaleDateString("de-DE", { day: "numeric", month: "long" })} hinzufügen`}
            onClick={() => onCreate(new Date(day.getFullYear(), day.getMonth(), day.getDate(), 9))}>+</button>}
          {list.slice(0, 3).map(chip)}
          {list.length > 3 && <button type="button" className="calendar-more" onClick={() => { setAnchor(day); onModeChange("day"); }}>+{list.length - 3} weitere</button>}
        </div>;
      })}
    </div> : <div className="calendar-time"><div className="calendar-time-inner" style={{ "--cal-days": days.length } as React.CSSProperties}>
      <div className="calendar-time-head">
        <div className="calendar-gutter" />
        {days.map(day => {
          const key = dayKey(day);
          return <div key={key} className={`calendar-time-day${key === todayKey ? " calendar-cell-today" : ""}`}
            onDragOver={allowDrop} onDrop={dropEvent => { dropEvent.preventDefault(); if (drag.current?.event.all_day) moveToDay(day); }}
            onClickCapture={movingEvent?.all_day ? clickEvent => { clickEvent.preventDefault(); clickEvent.stopPropagation(); pickDay(day); } : undefined}>
            <strong>{weekdayShort(day)} {day.getDate()}.{pad(day.getMonth() + 1)}.</strong>
            {sorted(shown.filter(event => event.all_day && inDay(event, day))).map(chip)}
          </div>;
        })}
      </div>
      <div className="calendar-time-scroll" ref={scroller}>
        <div className="calendar-time-body" style={{ height: 24 * HOUR_HEIGHT }}>
          <div className="calendar-gutter">{Array.from({ length: 24 }, (_, hour) => <span key={hour} style={{ top: hour * HOUR_HEIGHT }}>{pad(hour)}:00</span>)}</div>
          {days.map(day => {
            const key = dayKey(day);
            const now = new Date();
            return <div key={key} className={`calendar-day-column${key === todayKey ? " calendar-cell-today" : ""}${onCreate ? " calendar-day-column-create" : ""}`} data-day={key}
              onClick={onCreate ? event => {
                if (event.target !== event.currentTarget) return;
                const rect = event.currentTarget.getBoundingClientRect();
                const minutes = Math.min(23 * 60 + 30, Math.floor((event.clientY - rect.top) / rect.height * 48) * 30);
                onCreate(new Date(day.getFullYear(), day.getMonth(), day.getDate(), 0, minutes));
              } : undefined}
              onClickCapture={movingEvent && !movingEvent.all_day ? clickEvent => {
                clickEvent.preventDefault(); clickEvent.stopPropagation();
                const rect = clickEvent.currentTarget.getBoundingClientRect();
                pickDay(day, Math.max(0, Math.min(23 * 60 + 30, Math.floor((clickEvent.clientY - rect.top) / rect.height * 48) * 30)));
              } : undefined}
              onDragOver={allowDrop}
              onDrop={dropEvent => {
                dropEvent.preventDefault();
                const dragged = drag.current;
                if (!dragged || dragged.event.all_day) return;
                const rect = dropEvent.currentTarget.getBoundingClientRect();
                const raw = (dropEvent.clientY - rect.top) / rect.height * 1440 - dragged.grabMinutes;
                moveToDay(day, Math.max(0, Math.min(23 * 60 + 30, Math.round(raw / 30) * 30)));
              }}>
              {layoutDay(shown, day).map(({ event, start, end: plannedEnd, column, columns }) => {
                const end = resize?.id === event.id ? resize.endMinutes : plannedEnd;
                const resizable = Boolean(onResize && canMove?.(event) && new Date(event.end).getTime() <= addDays(day, 1).getTime());
                return <button key={`${event.id}-${key}`} type="button" className="calendar-event"
                style={{ "--cal-color": colorOf(event.calendar_id), top: `${start / 1440 * 100}%`, height: `${Math.max((end - start) / 1440 * 100, 100 / 48)}%`,
                  left: `${column / columns * 100}%`, width: `${100 / columns}%` } as React.CSSProperties}
                title={`${event.title} · ${timeLabel(event.start)}–${timeLabel(event.end)} · ${event.calendar}`} onClick={() => { if (!justResized.current) onSelect(event); }} {...dragProps(event)}>
                <strong>{event.title}</strong><span>{timeLabel(event.start)}–{timeLabel(event.end)}</span>{event.location && <span>{event.location}</span>}
                {resizable && <span className="calendar-resize" role="separator" aria-label="Dauer ändern"
                  onMouseDown={mouseEvent => { mouseEvent.preventDefault(); mouseEvent.stopPropagation(); }}
                  onPointerDown={pointerEvent => { pointerEvent.stopPropagation(); startResize(pointerEvent, event, day); }} />}
              </button>;
              })}
              {key === todayKey && <div className="calendar-now" style={{ top: `${(now.getHours() * 60 + now.getMinutes()) / 1440 * 100}%` }} aria-hidden="true" />}
            </div>;
          })}
        </div>
      </div>
    </div></div>}
  </section>;
}
