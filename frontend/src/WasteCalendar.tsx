import { useEffect, useState, type CSSProperties } from "react";
import { CalendarDays, RefreshCw } from "lucide-react";
import { api, errorMessage, type WasteCalendarSettings } from "./api";
import { defaultWasteStyle, wasteIcons } from "./wasteCalendarStyles";

type Feed = { configured: boolean; events: { date: string; title: string; location: string }[]; next_year_unavailable?: boolean };

function relativeDay(value: string) {
  const now = new Date();
  const day = new Date(`${value}T00:00:00`);
  const difference = Math.round((Date.UTC(day.getFullYear(), day.getMonth(), day.getDate())
    - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
  return difference === 0 ? "Heute" : difference === 1 ? "Morgen" : `In ${difference} Tagen`;
}

export function WasteCalendar({ settings, initiallyOpen = true }: { settings: WasteCalendarSettings; initiallyOpen?: boolean }) {
  const [feed, setFeed] = useState<Feed | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!feed && !error) return;
    const timer = window.setTimeout(() => setRefresh((value) => value + 1), 900000);
    return () => window.clearTimeout(timer);
  }, [feed, error]);
  useEffect(() => {
    let active = true;
    setError("");
    setFeed(null);
    api<Feed>("/api/waste-calendar").then((result) => { if (active) setFeed(result); })
      .catch((failure) => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [refresh]);
  return <details className="panel dashboard-calendar dashboard-expandable" open={initiallyOpen}>
    <summary className="panel-heading"><div><h2><CalendarDays size={18} /> {settings.title}</h2>{settings.description && <p>{settings.description}</p>}</div></summary>
    <div className="calendar-content"><div className="row-actions"><button className="icon-button" aria-label="Abfallkalender aktualisieren" title="Aktualisieren" onClick={() => setRefresh((value) => value + 1)}><RefreshCw size={17} /></button></div>{feed?.next_year_unavailable && <p role="status">Der Kalender für das Folgejahr ist noch nicht verfügbar. Termine aus dem aktuellen Kalender werden weiterhin angezeigt.</p>}{error ? <div className="form-error" role="alert">{error}</div> : !feed ? <p>Abholtermine werden geladen …</p> :
      !feed.configured ? <div className="waste-empty"><CalendarDays size={30} /><strong>Ihr Abfallkalender fehlt noch</strong><p>Unter Einstellungen → Abfallkalender eine öffentliche ICS-Online-Verknüpfung hinterlegen.</p></div> :
        !feed.events.length ? <p>Keine Abholtermine im berücksichtigten Zeitraum.</p> :
          <ul className="waste-cards">{feed.events.map((event, index) => {
            const fallback = defaultWasteStyle(event.title);
            const custom = settings.type_styles.find((style) => style.name.trim().toLocaleLowerCase() === event.title.trim().toLocaleLowerCase());
            const Icon = wasteIcons[custom?.icon ?? fallback.icon];
            const customColor = custom?.color;
            const cardStyle = customColor ? {
              "--waste-color": customColor,
              "--waste-bg": `color-mix(in srgb, ${customColor} 12%, white)`,
            } as CSSProperties : undefined;
            return <li key={`${event.date}-${index}`} className={`waste-card waste-${fallback.color}`} style={cardStyle}>
              {settings.display !== "text" && <span className="waste-symbol" role="img" aria-label={event.title} title={event.title} tabIndex={settings.display === "icon" ? 0 : undefined}><Icon size={24} /></span>}
              <div className="waste-card-details">{settings.display !== "icon" && <strong>{event.title}</strong>}
                <time dateTime={event.date}>{new Intl.DateTimeFormat("de-DE", { weekday: "short", day: "2-digit", month: "short", ...(Number(event.date.slice(0, 4)) !== new Date().getFullYear() ? { year: "numeric" } : {}) }).format(new Date(`${event.date}T00:00:00`))}</time>
                {settings.show_location && event.location && <span className="waste-location">{event.location}</span>}
              </div><span className={`waste-countdown ${relativeDay(event.date) === "Heute" ? "is-today" : ""}`}>{relativeDay(event.date)}</span>
            </li>;
          })}</ul>}
    </div>
  </details>;
}
