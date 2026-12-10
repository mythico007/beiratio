import { useEffect, useState } from "react";
import { Activity, ClipboardList, FileText, Gauge, Gavel, HardHat, Plus, FolderKanban, ShieldCheck, WalletCards, Wrench } from "lucide-react";
import { api, errorMessage, getCommunityId, type AppSettings, type Area, type Rights } from "./api";
import { WasteCalendar } from "./WasteCalendar";
import { DashboardLayout, type DashboardTile } from "./DashboardLayout";
import { DashboardAppointments } from "./Appointments";
import { DashboardData, ListFilter, Section } from "./appModel";
import { displayTrades, contractorContacts, ContractorContacts, ContactPhone, WebsiteLink, Status, EmptyState, formatDate } from "./appCommon";

export function Dashboard({ greeting, data, settings, onNavigate, onOpenWorkItem, onOpenContractor, allowed, canViewAudit }: {
  greeting: string;
  settings: AppSettings;
  data: DashboardData; onNavigate: (section: Section, filter?: ListFilter) => void; onOpenWorkItem: (id: number) => void;
  onOpenContractor: (id: number) => void;
  allowed: (area: Area, action: keyof Rights) => boolean; canViewAudit: boolean;
}) {
  const items = Array.isArray(data.recent_items) ? data.recent_items : [];
  const [contactOrder, setContactOrder] = useState<number[]>([]);
  const [contactOrderError, setContactOrderError] = useState("");
  const [staleTemperatureCount, setStaleTemperatureCount] = useState(data.meter_temperature_stale ?? 0);
  const canViewMeters = allowed("meters", "view");
  useEffect(() => { setStaleTemperatureCount(data.meter_temperature_stale ?? 0); }, [data.meter_temperature_stale]);
  useEffect(() => {
    if (!canViewMeters) return;
    let active = true;
    const community = getCommunityId();
    const refresh = () => {
      if (document.hidden) return;
      void api<{ stale_count: number }>("/api/meters/temperature-status")
        .then(result => { if (active && getCommunityId() === community) setStaleTemperatureCount(result.stale_count); })
        .catch(() => { /* Keep the last known status until refresh succeeds. */ });
    };
    const timer = window.setInterval(refresh, 60000);
    document.addEventListener("visibilitychange", refresh);
    return () => { active = false; window.clearInterval(timer); document.removeEventListener("visibilitychange", refresh); };
  }, [canViewMeters]);
  useEffect(() => {
    let active = true;
    api<{ contact_order: number[] }>("/api/dashboard/layout")
      .then((layout) => { if (active) setContactOrder(layout.contact_order ?? []); })
      .catch((error) => { if (active) setContactOrderError(errorMessage(error)); });
    return () => { active = false; };
  }, []);
  const availableContacts = data.important_contractors ?? [];
  const storedContactIds = contactOrder.filter((id) => availableContacts.some((entry) => Number(entry.id) === id));
  const orderedContactIds = [...storedContactIds, ...availableContacts
    .filter((entry) => !storedContactIds.includes(Number(entry.id))).map((entry) => Number(entry.id))];
  const contacts = [...availableContacts].sort((left, right) =>
    orderedContactIds.indexOf(Number(left.id)) - orderedContactIds.indexOf(Number(right.id)));
  return <div className="dashboard-page"><div className="page-heading"><div><div className="eyebrow">{new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(new Date())}</div><h1>{greeting} 👋</h1><p>Hier ist der aktuelle Stand Ihrer Gemeinschaft.</p></div>{allowed("items", "create") && <button className="outline-button" onClick={() => onNavigate("items")}><Plus size={16} /> Vorgang erfassen</button>}</div>
    {allowed("meters", "view") && (data.meter_alerts?.length ?? 0) > 0 && <section className={`panel meter-alert-banner ${data.meter_alerts!.some(entry => entry.level === "critical") ? "alert-critical" : "alert-warning"}`} role="alert" aria-labelledby="meter-alert-heading">
      <div className="panel-heading"><div><h2 id="meter-alert-heading"><Gauge size={18} /> Zählerüberwachung: {data.meter_alerts!.length} {data.meter_alerts!.length === 1 ? "Überschreitung" : "Überschreitungen"}</h2></div>
        <button className="text-button" onClick={() => onNavigate("meters")}>Zu den Zählerständen →</button></div>
      <ul>{data.meter_alerts!.map(entry => <li key={`${entry.rule_id}-${entry.meter_id}`} className={`alert-${entry.level}`}><strong>{entry.level === "critical" ? "Kritisch" : "Warnung"}:</strong> {entry.message}</li>)}</ul>
    </section>}
    {allowed("meters", "view") && (data.meter_data_gaps ?? 0) > 0 && <section className="panel meter-alert-banner alert-warning" aria-label="Zählerüberwachung: Datenlücken">
      <div className="panel-heading"><div><h2><Gauge size={18} /> Zählerüberwachung: Datenlücken</h2>
        <p>{data.meter_data_gaps} {data.meter_data_gaps === 1 ? "Regelauswertung hat" : "Regelauswertungen haben"} fehlende oder unvollständige Messdaten.</p></div>
        <button className="text-button" onClick={() => onNavigate("meters")}>Zu den Zählerständen →</button></div>
    </section>}
    {canViewMeters && staleTemperatureCount > 0 && <section className="panel meter-alert-banner alert-warning" aria-label="Veraltete Temperaturen">
      <div className="panel-heading"><div><h2><Gauge size={18} /> Veraltete Temperaturen</h2>
        <p>{staleTemperatureCount} {staleTemperatureCount === 1 ? "Fühler hat" : "Fühler haben"} keine aktuelle Messung.</p></div>
        <button className="text-button" onClick={() => onNavigate("meters")}>Zu den Zählerständen →</button></div>
    </section>}
    <DashboardLayout stats={[
      ...(allowed("items", "view") ? [
        { id: "open", label: "Offene Vorgänge", content: <StatCard label="Offene Vorgänge" value={data.open_items ?? 0} icon={ClipboardList} note="Gemeinsam im Blick behalten" tint="blue" action={() => onNavigate("items", "open")} /> },
        { id: "overdue", label: "Überfällig", content: <StatCard label="Überfällig" value={data.overdue_items ?? 0} icon={Activity} note="Benötigt Ihre Aufmerksamkeit" tint={(data.overdue_items ?? 0) > 0 ? "alert" : "green"} action={() => onNavigate("items", "overdue")} /> },
      ] : []),
      ...(allowed("inspections", "view") ? [{ id: "inspections", label: "Prüfungen demnächst", content: <StatCard label="Prüfungen demnächst" value={data.upcoming_inspections ?? 0} icon={HardHat} note="Anstehende Termine" tint="violet" action={() => onNavigate("inspections", "upcoming")} /> }] : []),
      ...(allowed("documents", "view") ? [{ id: "documents", label: "Dokumente", content: <StatCard label="Dokumente" value={data.documents ?? 0} icon={FileText} note="Zentral abgelegt" tint="green" action={() => onNavigate("documents")} /> }] : []),
      ...(allowed("projects", "view") ? [{ id: "projects", label: "Laufende Projekte", content: <StatCard label="Laufende Projekte" value={data.active_projects ?? 0} icon={FolderKanban} note="Sanierungen & größere Vorhaben" tint="blue" action={() => onNavigate("projects")} /> }] : []),
    ]} panels={[
      ...(allowed("items", "view") ? [{ id: "item_trend", label: "Neue Vorgänge pro Woche", content: <ItemCreationTrend weeks={data.item_creation_trend} /> }] : []),
      ...(allowed("items", "view") ? [{ id: "recent", label: "Zuletzt bearbeitet", content: (layout) => <details className="panel dashboard-expandable recent-panel" open={layout.initially_open.includes("recent")}><summary className="panel-heading"><div><h2>Zuletzt bearbeitet</h2><p>Aktuelle Vorgänge Ihrer Gemeinschaft</p></div></summary><div className="expandable-content"><button className="text-button" onClick={() => onNavigate("items")}>Alle Vorgänge <span>→</span></button>{items.length ? <div className="recent-list">{items.map((item) => <button type="button" className="recent-row" key={String(item.id)} onClick={() => onOpenWorkItem(Number(item.id))}><span className="row-icon"><ClipboardList size={17} /></span><span className="recent-info"><strong>{String(item.title)}</strong><span>{String(item.category)} · {String(item.assignee || "Nicht zugewiesen")}</span></span><Status value={String(item.status)} colors={settings.item_status_colors} /><span className="recent-date" title="Zuletzt geändert">{formatDate(String(item.updated_at ?? ""))}</span></button>)}</div> : <EmptyState text="Noch keine Vorgänge erfasst." />}</div></details> } satisfies DashboardTile] : []),
      { id: "shortcuts", label: "Schnellzugriff", content: (layout) => <details className="panel shortcuts-panel dashboard-expandable" open={layout.initially_open.includes("shortcuts")}><summary className="panel-heading"><div><h2>Schnellzugriff</h2><p>Häufig genutzte Bereiche</p></div></summary><div className="shortcut-list">
        {allowed("items", "view") && <Shortcut icon={ClipboardList} label="Vorgänge verwalten" detail="Offene Punkte & Aufgaben" action={() => onNavigate("items")} />}
        {allowed("documents", "view") && <Shortcut icon={FileText} label="Dokumente ansehen" detail="Pläne, Protokolle & mehr" action={() => onNavigate("documents")} />}
        {allowed("resolutions", "view") && <Shortcut icon={Gavel} label="Beschlüsse einsehen" detail="Entscheidungen der WEG" action={() => onNavigate("resolutions")} />}
        {allowed("offers", "view") && <Shortcut icon={WalletCards} label="Angebote vergleichen" detail="Dienstleister & Kosten" action={() => onNavigate("offers")} />}
        {allowed("contractors", "view") && <Shortcut icon={Wrench} label="Handwerker & Firmen finden" detail="Adressen & wichtige Kontakte" action={() => onNavigate("contractors")} />}
        {allowed("projects", "view") && <Shortcut icon={FolderKanban} label="Projekte planen" detail="Meilensteine, Termine & To-dos" action={() => onNavigate("projects")} />}
      </div></details> },
      { id: "waste", label: "Abfallkalender", content: (layout) => <WasteCalendar settings={settings.community.waste_calendar} initiallyOpen={layout.initially_open.includes("waste")} /> },
      ...(allowed("appointments", "view") ? [{ id: "appointments", label: "Kalendertermine", content: (layout, change) =>
        <DashboardAppointments options={layout.appointments} onChange={change} onOpen={() => onNavigate("appointments")} initiallyOpen={layout.initially_open.includes("appointments")} /> } satisfies DashboardTile] : []),
      ...(allowed("projects", "view") ? [{ id: "deadlines", label: "Projekttermine", content: (layout) => <details className="panel dashboard-expandable" open={layout.initially_open.includes("deadlines")}><summary className="panel-heading"><div><h2>Projekttermine</h2><p>Offene Aufgaben und Meilensteine, nach Frist sortiert</p></div></summary>
        <div className="expandable-content"><button className="text-button" onClick={() => onNavigate("projects")}>Projekte öffnen</button><div className="calendar-content">{data.project_deadlines?.length ? <ul className="calendar-events">{data.project_deadlines.map((entry, index) => <li key={`${entry.project_id}-${index}`}><details className="dashboard-item-expandable"><summary><time dateTime={entry.due_date}>{formatDate(entry.due_date)}</time><div><strong>{entry.title}</strong><span>{entry.project_title} · {entry.kind}{entry.assignee ? ` · ${entry.assignee}` : ""}</span></div></summary><div className="dashboard-item-details"><strong>{entry.project_title}</strong><span>{entry.project_status}{entry.project_start_date || entry.project_end_date ? ` · ${formatDate(entry.project_start_date ?? "")} – ${formatDate(entry.project_end_date ?? "")}` : ""}</span><span>{entry.kind}{entry.assignee ? ` · Verantwortlich: ${entry.assignee}` : ""}</span>{entry.project_description && <p>{entry.project_description}</p>}</div></details></li>)}</ul> : <p>Keine offenen Projekttermine hinterlegt.</p>}</div></div>
      </details> } satisfies DashboardTile] : []),
      ...(allowed("contractors", "view") ? [{ id: "contacts", label: "Wichtige Handwerker & Firmen", content: (layout) => <details className="panel dashboard-expandable important-contacts" open={layout.initially_open.includes("contacts")}>
      <summary className="panel-heading"><div><h2>Wichtige Handwerker & Firmen</h2><p>Direkte Ansprechpartner Ihrer Gemeinschaft</p></div></summary><div className="expandable-content"><div className="row-actions">
        <button className="text-button" onClick={() => onNavigate("contractors")}>Alle Kontakte <span>→</span></button>
      </div>
      {contactOrderError && <p className="form-error" role="alert">{contactOrderError}</p>}
      {contacts.length ? <div className="contact-grid">{contacts.map((contractor) => <details className="contact-card dashboard-item-expandable" key={String(contractor.id)}>
        <summary><strong>{String(contractor.name)}</strong><span>{displayTrades(contractor) || "Handwerker / Firma"}{contractorContacts(contractor).length ? ` · ${contractorContacts(contractor).map(contact => contact.name).join(", ")}` : ""}</span></summary>
        <div className="contact-details">
          <button className="text-button contact-name" onClick={() => onOpenContractor(Number(contractor.id))}>Kontakt öffnen <span>→</span></button>
          {contractor.services && <p>{String(contractor.services)}</p>}
          {(contractor.street || contractor.postal_code || contractor.city) && <address>{[contractor.street, [contractor.postal_code, contractor.city].filter(Boolean).join(" ")].filter(Boolean).join(", ")}</address>}
          {contractor.phone && <ContactPhone row={contractor} kind="phone" />}
          {contractorContacts(contractor).length > 0 && <ContractorContacts row={contractor} />}
          {contractor.email && <a href={`mailto:${String(contractor.email)}`}>{String(contractor.email)}</a>}
          {contractor.website && <WebsiteLink value={contractor.website} />}
          {contractor.notes && <p>{String(contractor.notes)}</p>}
          {!contractor.phone && !contractorContacts(contractor).some(contact => contact.phone) && <span>Keine Telefonnummer hinterlegt</span>}
        </div>
      </details>)}</div> : <EmptyState text="Noch keine wichtigen Kontakte ausgewählt. Unter Handwerker & Firmen als „Wichtiger Kontakt“ markieren." />}
    </div></details> } satisfies DashboardTile] : []),
    ] satisfies DashboardTile[]} />
    <div className="dashboard-footnote"><ShieldCheck size={16} /><span>Alle Änderungen werden protokolliert. Ihre Gemeinschaftsdaten bleiben geschützt.</span>{canViewAudit && <button onClick={() => onNavigate("audit")}>Mehr erfahren</button>}</div>
  </div>;
}

export function ItemCreationTrend({ weeks }: { weeks?: { week_start: string; count: number }[] }) {
  const maximum = Math.max(1, ...(weeks ?? []).map(week => week.count));
  return <section className="panel dashboard-trend" aria-labelledby="item-trend-heading">
    <h2 id="item-trend-heading">Neue Vorgänge pro Woche</h2>
    <p>Aktuell vorhandene Vorgänge nach ihrem bearbeitbaren Erstellungsdatum. Letzte acht Kalenderwochen; die aktuelle Woche ist noch nicht abgeschlossen.</p>
    {!weeks ? <p>Der Verlauf ist derzeit nicht verfügbar.</p> : <div className="dashboard-trend-scroll">
      <ol className="dashboard-trend-chart" aria-label="Anzahl neuer Vorgänge je Woche">
        {weeks.map(week => <li key={week.week_start} title={`Woche ab ${formatDate(week.week_start)}: ${week.count}`}>
          <strong aria-label={`${week.count} ${week.count === 1 ? "Vorgang" : "Vorgänge"}`}>{week.count}</strong>
          <span className="trend-track" aria-hidden="true"><span className="trend-bar" style={{ height: `${week.count / maximum * 100}%` }} /></span>
          <time dateTime={week.week_start} aria-label={`Woche ab ${formatDate(week.week_start)}`}>{formatDate(week.week_start).slice(0, 5)}</time>
        </li>)}
      </ol>
    </div>}
  </section>;
}

export function StatCard({ label, value, icon: Icon, note, tint, action }: { label: string; value: string | number; icon: typeof Gauge; note: string; tint: string; action: () => void }) {
  return <button className="stat-card" onClick={action} aria-label={`${label}: ${value}`}><div className={`stat-icon ${tint}`}><Icon size={19} /></div><div className="stat-value">{value}</div><div className="stat-label">{label}</div><div className="stat-note">{note}</div></button>;
}

export function Shortcut({ icon: Icon, label, detail, action }: { icon: typeof Gauge; label: string; detail: string; action: () => void }) {
  return <button className="shortcut" onClick={action}><div className="shortcut-icon"><Icon size={17} /></div><div><strong>{label}</strong><span>{detail}</span></div><span className="shortcut-arrow">→</span></button>;
}
