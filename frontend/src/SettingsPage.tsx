import { FormEvent, useEffect, useState } from "react";
import { Building2, CalendarDays, Check, ChevronRight, Folder, Gauge, HardHat, ShieldCheck, ArrowDownToLine, Cloud, Plus } from "lucide-react";
import { DataTransfer } from "./DataTransfer";
import { SecurityAdmin } from "./SecurityAdmin";
import { HistoryWorkspace } from "./HistoryWorkspace";
import { SortableTable } from "./SortableTable";
import { CalendarSettings } from "./Appointments";
import { CarddavSettings } from "./UnitCarddavSettings";
import { UnitImport } from "./UnitImport";
import { alphabetic, api, permissionAreas, defaultStatusColor, errorMessage, type AppSettings, type Community, type CommunityChoice, type ItemStatusFilter, type PermissionArea, type Permissions, type Rights, type User, type WasteTypeStyle } from "./api";
import { wasteIconOptions } from "./wasteCalendarStyles";
import { roleLabels, actions, communityFields, SettingsSection, CommunityUnitChoice, normalizeCommunity } from "./settingsShared";
import { BuildingsAndMeterTypes } from "./SettingsStructure";
import { BrandingSettings, NavigationSettings, ContactOrderSettings } from "./SettingsPersonal";
import { CommunityManagement } from "./SettingsCommunities";
import { OneDriveSettings } from "./SettingsOneDrive";

function DocumentUploadSettings({ settings, onSaved }: { settings: AppSettings; onSaved: (settings: AppSettings) => void }) {
  const [limit, setLimit] = useState(String(settings.document_upload_limit_mib ?? 50));
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    let active = true;
    api<{ max_document_mib: number }>("/api/settings/document-upload")
      .then(value => { if (active) setLimit(String(value.max_document_mib)); })
      .catch(failure => { if (active) setError(errorMessage(failure)); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, []);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setSaved(false);
    try {
      const result = await api<{ max_document_mib: number }>("/api/settings/document-upload", {
        method: "PUT", body: JSON.stringify({ max_document_mib: Number(limit) }),
      });
      onSaved({ ...settings, document_upload_limit_mib: result.max_document_mib });
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <form className="panel settings-panel" onSubmit={save}>
    <h2>Dokument-Upload</h2>
    <p>Globale Grenze für alle WEGs: neue Dokumente, neue Dateiversionen und neue OneDrive-Verweise. Standard: 50 MiB. Bereits vorhandene Dateien bleiben bei einer Absenkung nutzbar.</p>
    <label className="form-label">Maximale Dokumentgröße (MiB)<input type="number" min={1} max={250} step={1} required value={limit} disabled={busy} onChange={event => { setLimit(event.target.value); setSaved(false); }} /></label>
    <p>1 MiB = 1.048.576 Bytes. Änderungen gelten ohne Neustart für neue Uploads.</p>
    <p>Der mitgelieferte nginx erlaubt bis 251 MiB für Dokument-Uploads. Vorgeschaltete Reverse Proxys müssen unabhängig von dieser Einstellung ebenfalls entsprechend konfiguriert und neu geladen werden.</p>
    <p>WEG-Export: weiterhin insgesamt höchstens 240 MiB Dokumentdateien; ZIP-Import: höchstens 250 MiB. Diese Archivgrenzen werden nicht erhöht.</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    {saved && <p className="success-message" role="status">Globale Dokumentgröße gespeichert.</p>}
    <button className="primary-button" disabled={busy}>Speichern</button>
  </form>;
}

export function SettingsPage({ settings, communities, userRole, admin, personalOnly, brandingLogoUrl, onBrandingChanged, onSaved, onCommunityCreated, onCommunityChanged, onCommunityDeleted, onRestored }: {
  settings: AppSettings; communities: CommunityChoice[]; userRole: User["role"]; admin: boolean; personalOnly: boolean; onSaved: (settings: AppSettings) => void;
  brandingLogoUrl: string | null; onBrandingChanged: (logoUrl: string | null) => void;
  onCommunityCreated: (community: CommunityChoice) => void;
  onCommunityChanged: (community: CommunityChoice) => void;
  onCommunityDeleted: (communityId: number) => void;
  onRestored: () => void;
}) {
  const [selected, setSelected] = useState<SettingsSection>("overview");
  const [categories, setCategories] = useState([...settings.categories].sort(alphabetic).join("\n"));
  const [itemCategories, setItemCategories] = useState([...settings.item_categories].sort(alphabetic).join("\n"));
  const [itemStatuses, setItemStatuses] = useState(settings.item_statuses.join("\n"));
  const [itemFilters, setItemFilters] = useState<ItemStatusFilter[]>(settings.item_filters ?? []);
  const [meetingStatuses, setMeetingStatuses] = useState(settings.meeting_statuses.join("\n"));
  const [statusColors, setStatusColors] = useState(settings.item_status_colors ?? {});
  const [meetingStatusColors, setMeetingStatusColors] = useState(settings.meeting_status_colors ?? {});
  const [trades, setTrades] = useState([...settings.trades].sort(alphabetic).join("\n"));
  const [community, setCommunity] = useState(() => normalizeCommunity(settings.community));
  const [unitChoices, setUnitChoices] = useState<CommunityUnitChoice[]>([]);
  const [unitLoadError, setUnitLoadError] = useState("");
  const [permissions, setPermissions] = useState<Permissions>(settings.permissions);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!admin) return;
    let active = true;
    api<CommunityUnitChoice[]>("/api/units")
      .then(items => { if (active) setUnitChoices(items); })
      .catch(failure => { if (active) setUnitLoadError(errorMessage(failure)); });
    return () => { active = false; };
  }, [admin, settings.community.id]);
  const allSections: { id: SettingsSection; label: string; description: string; icon: typeof Gauge }[] = admin ? [
    { id: "calendars", label: "Kalender", description: "Systemweite CalDAV-Kalender, Beschreibbarkeit und Farben", icon: CalendarDays },
    { id: "branding", label: "Logo & Favicon", description: "Benutzerdefiniertes PNG-Logo für Portal und Browser-Tab", icon: Building2 },
    { id: "community", label: "WEG-Stammdaten", description: "Aktuelle WEG, Verwaltung und Kontaktdaten", icon: Building2 },
    { id: "unit-import", label: "Eigentümerstruktur (CSV)", description: "Einheiten, Flächen, MEAT, Keller und Bemerkungen importieren", icon: ArrowDownToLine },
    { id: "communities", label: "WEGs verwalten", description: "Weitere Gemeinschaften anlegen und auswählen", icon: Building2 },
    { id: "item-statuses", label: "Vorgangsstatus", description: "Statusoptionen für Vorgänge verwalten", icon: Gauge },
    { id: "meeting-statuses", label: "Besprechungsstatus", description: "Globale Statusoptionen für den Besprechungsplaner", icon: Gauge },
    { id: "permissions", label: "Rollen & Rechte", description: "Ansehen, Einfügen, Bearbeiten und Löschen je Fachbereich", icon: ShieldCheck },
    { id: "data-transfer", label: "Datenexport & Import", description: "Aktuelle WEG sichern und als neue WEG importieren", icon: ArrowDownToLine },
    { id: "document-upload", label: "Dokument-Upload", description: "Globale maximale Dateigröße von 1 bis 250 MiB", icon: Folder },
    { id: "onedrive", label: "OneDrive & Dokumentcache", description: "Graph-Zugang, lesende Verknüpfungen und Dateicache verwalten", icon: Cloud },
    { id: "groups", label: "Benutzergruppen", description: "Organisation und Empfängergruppen je WEG", icon: ShieldCheck },
    { id: "messaging", label: "E-Mail & Erinnerungen", description: "SMTP oder Microsoft Graph und Fristenversand", icon: CalendarDays },
    { id: "account-security", label: "Kontoschutz & Anmeldeprotokoll", description: "Passwortregeln und erfolgreiche/fehlgeschlagene Anmeldungen", icon: ShieldCheck },
    { id: "history", label: "Historie & Archivprüfung", description: "Frühere Stände wiederherstellen und Signaturen prüfen", icon: ShieldCheck },
  ] : [
    { id: "calendars", label: "Kalender", description: "Admin-Kalender übernehmen oder persönliche CalDAV-Kalender anbinden", icon: CalendarDays },
    { id: "carddav", label: "Kontakte", description: "Nur CardDAV-Verbindung und Adressbücher konfigurieren", icon: Building2 },
    { id: "unit-import", label: "Eigentümerstruktur (CSV)", description: "Einheiten, Flächen, MEAT, Keller und Bemerkungen importieren", icon: ArrowDownToLine },
    { id: "navigation", label: "Navigation", description: "Persönliche Reihenfolge der Menüpunkte dieser WEG", icon: Gauge },
    { id: "categories", label: "Dokumentkategorien", description: "Auswahlliste für Dokumente verwalten", icon: Folder },
    { id: "item-categories", label: "Vorgangskategorien", description: "Auswahlliste für Vorgänge verwalten", icon: Folder },
    { id: "item-statuses", label: "Vorgangsstatus", description: "Statusoptionen für Vorgänge verwalten", icon: Gauge },
    { id: "meeting-statuses", label: "Besprechungsstatus", description: "Globale Statusoptionen für den Besprechungsplaner", icon: Gauge },
    { id: "contact-order", label: "Kontakte auf der Startseite", description: "Persönliche Reihenfolge der wichtigen Kontakte dieser WEG", icon: Building2 },
    { id: "trades", label: "Gewerke & Firmen", description: "Gewerke für Handwerker und Angebotsfirmen verwalten", icon: HardHat },
    { id: "waste-calendar", label: "Abfallkalender", description: "Termine je Abfallart, Texte und Darstellung dieser WEG", icon: CalendarDays },
  ];
  const sections = allSections.filter(section => section.id === "carddav"
    ? settings.permissions[userRole].units.view || settings.permissions[userRole].contractors.view
    : section.id === "unit-import" ? settings.permissions[userRole].units.edit
    : !personalOnly || section.id === "navigation" || section.id === "contact-order" || section.id === "calendars");
  const editingMeetingStatuses = selected === "meeting-statuses";
  const visibleStatuses = (editingMeetingStatuses ? meetingStatuses : itemStatuses).split("\n").map(value => value.trim()).filter(Boolean);
  const visibleStatusColors = editingMeetingStatuses ? meetingStatusColors : statusColors;
  const setVisibleStatusColors = editingMeetingStatuses ? setMeetingStatusColors : setStatusColors;

  function selectSection(section: SettingsSection) {
    setSelected(section);
    setSaved(false);
    setError("");
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      if (selected === "permissions") {
        const result = await api<{ permissions: Permissions }>("/api/settings/permissions", {
          method: "PUT", body: JSON.stringify({ permissions }),
        });
        onSaved({ ...settings, permissions: result.permissions });
      } else if (selected === "waste-calendar") {
        const result = await api<{ community: Community }>("/api/settings/waste-calendar", {
          method: "PUT", body: JSON.stringify({ ...community.waste_calendar, ...(userRole === "admin" ? { waste_calendar_url: community.waste_calendar_url } : {}) }),
        });
        const updated = normalizeCommunity(result.community);
        setCommunity(updated);
        onSaved({ ...settings, community: updated });
      } else if (selected === "community") {
        const { id, ...details } = normalizeCommunity(community);
        const result = await api<{ community: Community }>("/api/settings/community", {
          method: "PUT", body: JSON.stringify(details),
        });
        const updated = normalizeCommunity(result.community);
        setCommunity(updated);
        onSaved({ ...settings, community: updated });
      } else if (selected === "categories" || selected === "trades" || selected === "item-categories" || selected === "item-statuses" || selected === "meeting-statuses") {
        const key = selected === "item-categories" ? "item_categories" : selected === "item-statuses" ? "item_statuses" : selected === "meeting-statuses" ? "meeting_statuses" : selected;
        const values = (selected === "categories" ? categories : selected === "item-categories" ? itemCategories : selected === "item-statuses" ? itemStatuses : selected === "meeting-statuses" ? meetingStatuses : trades).split("\n").filter((line) => line.trim());
        const result = await api<Pick<AppSettings, "categories"> | Pick<AppSettings, "trades"> | Pick<AppSettings, "item_categories"> | Pick<AppSettings, "meeting_statuses" | "meeting_status_colors"> | Pick<AppSettings, "item_statuses" | "item_status_colors" | "item_filters">>(`/api/settings/${selected}`, {
          method: "PUT", body: JSON.stringify({
            [key]: values,
            ...(selected === "item-statuses" ? { item_status_colors: statusColors, item_filters: itemFilters } : {}),
            ...(selected === "meeting-statuses" ? { meeting_status_colors: meetingStatusColors } : {}),
          }),
        });
        if ("categories" in result) setCategories([...result.categories].sort(alphabetic).join("\n"));
        if ("trades" in result) setTrades([...result.trades].sort(alphabetic).join("\n"));
        if ("item_categories" in result) setItemCategories([...result.item_categories].sort(alphabetic).join("\n"));
        if ("item_statuses" in result) { setItemStatuses(result.item_statuses.join("\n")); setStatusColors(result.item_status_colors); setItemFilters(result.item_filters ?? []); }
        if ("meeting_statuses" in result) {
          setMeetingStatuses(result.meeting_statuses.join("\n"));
          setMeetingStatusColors(result.meeting_status_colors);
        }
        onSaved({ ...settings, ...result });
      }
      setSaved(true);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSaving(false);
    }
  }

  function changePermission(role: User["role"], area: PermissionArea, action: keyof Rights, checked: boolean) {
    setSaved(false);
    setPermissions((current) => {
      const rights = { ...current[role][area], [action]: checked };
      if (action === "view" && !checked) { rights.create = false; rights.edit = false; rights.delete = false; }
      if (action !== "view" && checked) rights.view = true;
      return { ...current, [role]: { ...current[role], [area]: rights } };
    });
  }

  return <div className="collection-page">
    <div className="page-heading"><div><h1>{admin ? "Admin-Einstellungen" : "Einstellungen"}</h1>
      <p>{admin ? "Stammdaten gelten je WEG; Rollenrechte gelten WEG-übergreifend." : "Navigation und Kontaktreihenfolge gelten für Ihr Konto und diese WEG."}</p>
    </div></div>
    <div className="settings-layout">
      <nav className="panel settings-tree" aria-label="Einstellungsbereiche">
        <button className={`settings-node ${selected === "overview" ? "active" : ""}`} aria-current={selected === "overview" ? "page" : undefined} disabled={saving} onClick={() => selectSection("overview")}><Gauge size={17} />Übersicht</button>
        <div className="settings-branch"><strong>{admin ? "Administration" : "Konfiguration"}</strong>
          {sections.map(({ id, label, icon: Icon }) => <button key={id} className={`settings-node ${selected === id ? "active" : ""}`} aria-current={selected === id ? "page" : undefined} disabled={saving} onClick={() => selectSection(id)}><Icon size={17} />{label}</button>)}
        </div>
      </nav>
      {selected === "unit-import" ? <UnitImport rights={settings.permissions[userRole].units} /> : selected === "overview" ? <section className="panel settings-panel">
        <h2>{admin ? settings.community.name : "Konfiguration im Überblick"}</h2>
        {admin && <p>{[settings.community.street, [settings.community.postal_code, settings.community.city].filter(Boolean).join(" "), settings.community.country].filter(Boolean).join(", ")}</p>}
        <div className="settings-cards">{sections.map(({ id, label, description, icon: Icon }) => <button key={id} className="settings-card" onClick={() => selectSection(id)}>
          <Icon size={22} /><strong>{label}</strong><span>{description}</span><ChevronRight size={17} />
        </button>)}</div>
        {!admin && <p>Eigentümer- und Mieteradressen werden unter „Eigentümer & Mieter“ gepflegt. Firmenadressen stehen unter „Handwerker & Firmen“; hier werden nur die Adressbuchverbindungen konfiguriert.</p>}
      </section> : selected === "document-upload" ? <DocumentUploadSettings settings={settings} onSaved={onSaved} /> : selected === "branding" ? <BrandingSettings logoUrl={brandingLogoUrl} onChanged={onBrandingChanged} /> : selected === "calendars" ? <CalendarSettings admin={admin} /> : selected === "carddav" ? <CarddavSettings unitRights={settings.permissions[userRole].units} contractorRights={settings.permissions[userRole].contractors} /> : selected === "onedrive" ? <OneDriveSettings onSaved={onSaved} /> : selected === "navigation" ? <NavigationSettings settings={settings} onSaved={onSaved} /> : selected === "contact-order" ? <ContactOrderSettings /> : selected === "history" ? <HistoryWorkspace onChanged={onRestored} /> : selected === "groups" || selected === "messaging" || selected === "account-security" ? <SecurityAdmin key={selected} section={selected} /> : selected === "data-transfer" ? <DataTransfer community={settings.community} onImported={onCommunityCreated} /> : selected === "communities" ? <CommunityManagement communities={communities} displayMode={settings.community_selector_display} onDisplayModeChanged={(display) => onSaved({ ...settings, community_selector_display: display })} onCreated={onCommunityCreated} onCommunityChanged={onCommunityChanged} onCommunityDeleted={onCommunityDeleted} /> : <form className="panel settings-panel" onSubmit={save}>
        <h2>{sections.find((section) => section.id === selected)?.label}</h2>
        {selected === "waste-calendar" ? <>
          <p>Abfallkalender für {settings.community.name}. Abfallarten werden anhand ihrer Terminbezeichnung im Kalender gruppiert.</p>
          <label className="form-label">Öffentliche ICS-Adresse (HTTPS)<input type="text" maxLength={2048} value={community.waste_calendar_url} disabled={saving || userRole !== "admin"} onChange={(event) => { setCommunity({ ...community, waste_calendar_url: event.target.value, waste_calendar: { ...community.waste_calendar, next_year_url: "" } }); setSaved(false); }} /></label>
          <p>{"{year}"} steht für das jeweilige Kalenderjahr. Damit werden das aktuelle Jahr und bei Bedarf das Folgejahr automatisch geladen. Eine feste Adresse ohne Platzhalter bleibt unverändert. Leeren deaktiviert den Kalender. Nur Administratoren dürfen die Adresse ändern.</p>
          {community.waste_calendar.next_year_url && <p>Eine bisherige zusätzliche Folgejahr-Adresse ist noch aktiv: {community.waste_calendar.next_year_url}. Sie bleibt bis zur Entfernung oder Änderung der Hauptadresse erhalten. <button type="button" className="outline-button" disabled={saving} onClick={() => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, next_year_url: "" } }); setSaved(false); }}>Alte Folgejahr-Adresse entfernen</button></p>}
          <label className="form-label">Überschrift<input required maxLength={100} value={community.waste_calendar.title} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, title: event.target.value } }); setSaved(false); }} /></label>
          <label className="form-label">Begleittext<input maxLength={240} value={community.waste_calendar.description} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, description: event.target.value } }); setSaved(false); }} /></label>
          <label className="form-label">Termine je Abfallart<select value={community.waste_calendar.occurrences} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, occurrences: Number(event.target.value) } }); setSaved(false); }}>{Array.from({ length: 10 }, (_, index) => index + 1).map((count) => <option key={count} value={count}>{count}</option>)}</select></label>
          <label className="form-label">Zeitraum für anstehende Abholungen (Tage)<input type="number" min={1} max={60} required value={community.waste_calendar.type_visibility_days} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_visibility_days: Number(event.target.value) } }); setSaved(false); }} /></label>
          <label className="checkbox-label"><input type="checkbox" checked={community.waste_calendar.show_types_without_pickup} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, show_types_without_pickup: event.target.checked } }); setSaved(false); }} />Abfallarten ohne Abholung in diesem Zeitraum trotzdem anzeigen</label>
          <label className="form-label">Folgejahr berücksichtigen ab (Tage vor Jahresbeginn)<input type="number" min={1} max={366} required value={community.waste_calendar.next_year_start_days} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, next_year_start_days: Number(event.target.value) } }); setSaved(false); }} /></label>
          <label className="form-label">Darstellung<select value={community.waste_calendar.display} disabled={saving} onChange={(event) => { const display = event.target.value; if (display === "text" || display === "icon-text" || display === "icon") setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, display } }); setSaved(false); }}><option value="icon-text">Symbol & Text</option><option value="text">Nur Text</option><option value="icon">Nur Symbol (Bezeichnung bei Mouseover)</option></select></label>
          <label className="checkbox-label"><input type="checkbox" checked={community.waste_calendar.show_location} disabled={saving} onChange={(event) => { setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, show_location: event.target.checked } }); setSaved(false); }} />Abholort anzeigen</label>
          <div className="waste-type-style-settings">
            <strong>Symbole und Farben je Abfallart</strong>
            <p>Die Bezeichnung muss dem Titel im ICS-Kalender entsprechen. Nicht zugeordnete Arten behalten die automatische Darstellung.</p>
            {community.waste_calendar.type_styles.map((style, index) => <div className="waste-type-style-row" key={`${index}-${style.name}`}>
              <label className="form-label">Kalenderbezeichnung<input required maxLength={120} value={style.name} disabled={saving} onChange={(event) => { const type_styles = community.waste_calendar.type_styles.map((entry, entryIndex) => entryIndex === index ? { ...entry, name: event.target.value } : entry); setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_styles } }); setSaved(false); }} /></label>
              <label className="form-label">Symbol<select value={style.icon} disabled={saving} onChange={(event) => { const icon = wasteIconOptions.find((option) => option.value === event.target.value)?.value; if (!icon) return; const type_styles = community.waste_calendar.type_styles.map((entry, entryIndex) => entryIndex === index ? { ...entry, icon } : entry); setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_styles } }); setSaved(false); }}>{wasteIconOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
              <label className="form-label">Farbe<input type="color" value={style.color} disabled={saving} onChange={(event) => { const type_styles = community.waste_calendar.type_styles.map((entry, entryIndex) => entryIndex === index ? { ...entry, color: event.target.value } : entry); setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_styles } }); setSaved(false); }} /></label>
              <button type="button" className="outline-button" disabled={saving} onClick={() => { const type_styles = community.waste_calendar.type_styles.filter((_, entryIndex) => entryIndex !== index); setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_styles } }); setSaved(false); }}>Entfernen</button>
            </div>)}
            <button type="button" className="outline-button" disabled={saving} onClick={() => { const newStyle: WasteTypeStyle = { name: "", icon: "Trash2", color: "#65747e" }; const type_styles = [...community.waste_calendar.type_styles, newStyle]; setCommunity({ ...community, waste_calendar: { ...community.waste_calendar, type_styles } }); setSaved(false); }}>Abfallart hinzufügen</button>
          </div>
          <p>Bis zum eingestellten Vorlauf werden Termine für die nächsten 60 Tage angezeigt, danach bis zum Ende des Folgejahres. Die Anzahl gilt je Abfallart. Ist die Option deaktiviert, erscheinen nur Arten mit mindestens einer Abholung innerhalb des eingestellten Zeitraums. Abgesagte Termine werden nicht angezeigt.</p>
        </> : selected === "permissions" ? <>
          <p>Diese Rechte gelten für alle WEGs. Einfügen, Bearbeiten und Löschen setzen Ansehen voraus. Löschen ist zunächst nur für Administratoren freigegeben. Administratoren behalten alle Rechte. WEG-Zugriff und Rollen werden unter „Benutzer & Rollen“ zugeordnet.</p>
          <p>Bei E-Mail-Bearbeitung steuert „Ansehen“ die Liste unzugeordneter E-Mails und „Bearbeiten“ deren Inhalt und Zuordnung. Zusätzlich sind entsprechende Vorgangsrechte erforderlich; für Anhänge gelten Dokumentrechte. Bereits Vorgängen zugeordnete E-Mails bleiben mit dem Vorgangs-Leserecht sichtbar.</p>
          <div className="table-scroll"><SortableTable storageKey="permissions"><thead><tr><th>Rolle</th><th>Fachbereich</th>{Object.values(actions).map((label) => <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{(Object.keys(roleLabels) as User["role"][]).flatMap((role) =>
              (Object.keys(permissionAreas) as PermissionArea[]).map((area) => <tr key={`${role}-${area}`}>
                <td>{roleLabels[role]}</td><td>{permissionAreas[area]}</td>
                {(Object.keys(actions) as (keyof Rights)[]).map((action) => <td key={action}>
                  <input type="checkbox" aria-label={`${roleLabels[role]}: ${permissionAreas[area]} ${actions[action]}`}
                    checked={permissions[role][area]?.[action] ?? false} disabled={role === "admin" || saving || area === "mail_imports" && (action === "create" || action === "delete")}
                    onChange={(event) => changePermission(role, area, action, event.target.checked)} />
                </td>)}
              </tr>))}</tbody></SortableTable></div>
        </> : selected === "community" ? <div className="settings-community-fields">
          {communityFields.map(({ key, label, required, maxLength, type }) => <label key={key} className="form-label">{label}
            {type === "textarea" ? <textarea rows={4} maxLength={maxLength} value={community[key]} disabled={saving} onChange={(event) => { setCommunity({ ...community, [key]: event.target.value }); setSaved(false); }} />
              : <input type={type ?? "text"} required={required} maxLength={maxLength} min={type === "number" ? 0 : undefined} max={type === "number" ? 100000000 : undefined} step={type === "number" ? "any" : undefined} value={community[key]} disabled={saving} onChange={(event) => { setCommunity({ ...community, [key]: type === "number" ? Number(event.target.value) : event.target.value }); setSaved(false); }} />}
          </label>)}
            <BuildingsAndMeterTypes
              buildings={community.buildings}
              meterTypes={community.meter_types}
              installationLocations={community.installation_locations}
              units={unitChoices}
              unitLoadError={unitLoadError}
              disabled={saving}
              onBuildingsChange={buildings => { setCommunity({ ...community, buildings }); setSaved(false); }}
              onMeterTypesChange={meter_types => { setCommunity({ ...community, meter_types }); setSaved(false); }}
              onInstallationLocationsChange={installation_locations => { setCommunity({ ...community, installation_locations }); setSaved(false); }}
            />
          <p className="wide-field">Die Kurzbezeichnung wird in der Besprechungsplaner-Übersicht angezeigt. Für die optionale Kalendertermin-Auswahl werden nur Termine angeboten, deren Titel den hier gepflegten Filtertext enthält. Ohne Filtertext ist keine Terminauswahl möglich.</p>
        </div> : <label className="form-label">{selected === "categories" ? "Dokumentkategorien (eine Kategorie pro Zeile)" : selected === "item-categories" ? "Vorgangskategorien (eine Kategorie pro Zeile)" : selected === "item-statuses" ? "Vorgangsstatus (ein Status pro Zeile)" : selected === "meeting-statuses" ? "Besprechungsstatus (ein Status pro Zeile)" : "Gewerke (ein Gewerk pro Zeile)"}
          <textarea rows={10} required value={selected === "categories" ? categories : selected === "item-categories" ? itemCategories : selected === "item-statuses" ? itemStatuses : selected === "meeting-statuses" ? meetingStatuses : trades} disabled={saving} onChange={(event) => { (selected === "categories" ? setCategories : selected === "item-categories" ? setItemCategories : selected === "item-statuses" ? setItemStatuses : selected === "meeting-statuses" ? setMeetingStatuses : setTrades)(event.target.value); setSaved(false); }} />
          <span>{selected === "item-statuses"
            ? "Statusoptionen für Vorgänge festlegen. Die erste Zeile ist der vorausgewählte Status für neue Vorgänge. „Erledigt“ und „Abgeschlossen“ gelten in den Offene-/Überfällig-Auswertungen als abgeschlossen; vorhandene Vorgänge behalten ihren gespeicherten Status."
            : selected === "meeting-statuses" ? "Diese Statusliste und ihre Farben gelten für alle WEGs. Die erste Zeile ist der Standard für neue Besprechungspunkte. Bereits gespeicherte Status bleiben erhalten."
            : "Zeilen hinzufügen, umbenennen oder entfernen. Bereits gespeicherte Zuordnungen bleiben unverändert."}</span>
        </label>}
        {(selected === "item-statuses" || selected === "meeting-statuses") && <div className="status-color-settings">
          <h3>Statusfarben</h3>
          <p>Hintergrund- und Schriftfarbe je Status festlegen. Entfernte Status behalten ihre Farben für bestehende Einträge.</p>
          {[...new Set(visibleStatuses)].map(status => {
            const configured = Object.prototype.hasOwnProperty.call(visibleStatusColors, status);
            const colors = configured ? visibleStatusColors[status] : defaultStatusColor(status);
            return <div className="status-color-row" key={status}>
              <span className="status-pill" style={{ backgroundColor: colors.background, color: colors.text }}><i />{status}</span>
              <label>Hintergrundfarbe <input type="color" aria-label={`Hintergrundfarbe ${status}`} disabled={saving} value={colors.background} onChange={event => { setVisibleStatusColors(current => ({ ...current, [status]: { ...colors, background: event.target.value } })); setSaved(false); }} /></label>
              <label>Schriftfarbe <input type="color" aria-label={`Schriftfarbe ${status}`} disabled={saving} value={colors.text} onChange={event => { setVisibleStatusColors(current => ({ ...current, [status]: { ...colors, text: event.target.value } })); setSaved(false); }} /></label>
              {configured && <button type="button" className="text-button" disabled={saving} onClick={() => { setVisibleStatusColors(current => { const next = { ...current }; delete next[status]; return next; }); setSaved(false); }}>Standard wiederherstellen</button>}
            </div>;
          })}
        </div>}
        {selected === "item-statuses" && <section className="item-filter-settings">
          <h3>Filter für die Vorgangsliste</h3>
          <p>Frei benannte Filter zeigen Vorgänge mit einem der ausgewählten Status. „Alle“, „Offen“ und „Überfällig“ bleiben unverändert. Filter gelten für alle WEGs.</p>
          <p>Entfernte oder umbenannte Status bleiben in bestehenden Filtern erhalten, bis sie ausdrücklich abgewählt werden.</p>
          {itemFilters.map((filter, index) => {
            const choices = [...new Set([...visibleStatuses, ...filter.statuses])];
            return <fieldset className="trade-options item-filter-group" key={index}>
              <legend>Filter {index + 1}</legend>
              <label className="form-label">Filtername<input aria-label={`Filtername ${index + 1}`} required maxLength={100} disabled={saving} value={filter.name}
                onChange={event => { setItemFilters(current => current.map((entry, position) => position === index ? { ...entry, name: event.target.value } : entry)); setSaved(false); }} /></label>
              <div className="item-filter-choices"><strong>Status im Filter</strong>
                {choices.map((status, choiceIndex) => <label className="checkbox-label" key={status}>
                  <input type="checkbox" aria-label={`Filter ${index + 1}: ${status}`} disabled={saving} checked={filter.statuses.includes(status)}
                    required={!filter.statuses.length && choiceIndex === 0}
                    onChange={event => { setItemFilters(current => current.map((entry, position) => position === index ? {
                      ...entry, statuses: event.target.checked ? [...entry.statuses, status] : entry.statuses.filter(value => value !== status),
                    } : entry)); setSaved(false); }} />
                  {status}{!visibleStatuses.includes(status) && " (nicht mehr in der Statusliste)"}
                </label>)}
              </div>
              <button type="button" className="text-button delete-link" disabled={saving} onClick={() => {
                setItemFilters(current => current.filter((_, position) => position !== index)); setSaved(false);
              }}>Filter {index + 1} entfernen</button>
            </fieldset>;
          })}
          <button type="button" className="outline-button" disabled={saving || itemFilters.length >= 100} onClick={() => {
            setItemFilters(current => [...current, { name: "", statuses: [] }]); setSaved(false);
          }}><Plus size={16} />Filter hinzufügen</button>
        </section>}
        {error && <div className="form-error" role="alert">{error}</div>}
        {saved && <p className="settings-success" role="status">Einstellungen gespeichert.</p>}
        <button type="submit" className="primary-button" disabled={saving}><Check size={16} />{saving ? "Wird gespeichert …" : "Speichern"}</button>
      </form>}
    </div>
  </div>;
}
