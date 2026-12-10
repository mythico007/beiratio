import { describe, expect, it } from "vitest";
import { addDays, dayKey, inDay, mondayOf, parseKey, visibleDays } from "./calendarUtils";
import { parseAttendees, reminderLabel } from "./appointmentShared";

const appointment = (start: string, end: string, all_day = false) => ({ start, end, all_day }) as Parameters<typeof inDay>[0];

describe("Kalender", () => {
  it("rechnet Tagesschlüssel und Wochenbeginn korrekt", () => {
    expect(dayKey(parseKey("2026-03-05"))).toBe("2026-03-05");
    expect(dayKey(mondayOf(parseKey("2026-03-08")))).toBe("2026-03-02");
    expect(dayKey(addDays(parseKey("2026-12-31"), 1))).toBe("2027-01-01");
  });

  it("liefert die sichtbaren Tage je Ansicht", () => {
    const anchor = parseKey("2026-03-11");
    expect(visibleDays("day", anchor)).toHaveLength(1);
    expect(visibleDays("workweek", anchor).map(dayKey)).toEqual(["2026-03-09", "2026-03-10", "2026-03-11", "2026-03-12", "2026-03-13"]);
    expect(visibleDays("week", anchor)).toHaveLength(7);
    expect(visibleDays("year", anchor)).toHaveLength(365);
    const month = visibleDays("month", anchor);
    expect(month.length % 7).toBe(0);
    expect(dayKey(month[0])).toBe("2026-02-23");
  });

  it("behandelt ganztägige Termine mit exklusivem Ende", () => {
    const event = appointment("2026-03-10", "2026-03-12", true);
    expect(inDay(event, parseKey("2026-03-11"))).toBe(true);
    expect(inDay(event, parseKey("2026-03-12"))).toBe(false);
  });

  it("erkennt Termine über Mitternacht", () => {
    const event = appointment("2026-03-10T22:00:00", "2026-03-11T02:00:00");
    expect(inDay(event, parseKey("2026-03-10"))).toBe(true);
    expect(inDay(event, parseKey("2026-03-11"))).toBe(true);
    expect(inDay(event, parseKey("2026-03-12"))).toBe(false);
  });
});

describe("Termin-Hilfen", () => {
  it("benennt Erinnerungen in der passenden Einheit", () => {
    expect(reminderLabel(0)).toBe("Bei Beginn");
    expect(reminderLabel(15)).toBe("15 Minuten vorher");
    expect(reminderLabel(60)).toBe("1 Stunde vorher");
    expect(reminderLabel(2880)).toBe("2 Tage vorher");
    expect(reminderLabel(10080)).toBe("1 Woche vorher");
  });

  it("liest Teilnehmer mit und ohne Namen und meldet ungültige Zeilen", () => {
    const result = parseAttendees('Max Muster <max@example.com>; "Eva" <eva@example.com>\nplain@example.com\nkaputt@');
    expect(result.attendees).toEqual([
      { email: "max@example.com", name: "Max Muster" },
      { email: "eva@example.com", name: "Eva" },
      { email: "plain@example.com", name: "" },
    ]);
    expect(result.invalid).toEqual(["kaputt@"]);
  });
});
