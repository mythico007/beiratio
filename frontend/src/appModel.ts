import { CalendarDays, ClipboardList, Edit3, FileText, Gauge, Gavel, HardHat, FolderKanban, ShieldCheck, Users, WalletCards, Wrench } from "lucide-react";
import { areas, type AppSettings, type Area, type CommunityChoice, type User } from "./api";
import { type Assignee } from "./AssigneeSelect";
import { type DocumentChoice } from "./DocumentPicker";

export type CompanyContact = { id?: number; name: string; phone: string; email: string };
export type DatedNote = { date: string; text: string };
export type Row = Record<string, string | string[] | number[] | number | boolean | null | CompanyContact[] | DatedNote[]>;
export type MeetingAppointmentChoice = { id: string; title: string; start: string; end: string; calendar: string; community_id: number };
export type DashboardData = { open_items?: number; overdue_items?: number; upcoming_inspections?: number; documents?: number; recent_items?: Row[]; counts?: Partial<Record<Area, number>>; important_contractors?: Row[]; active_projects?: number; meter_data_gaps?: number; meter_temperature_stale?: number; meter_alerts?: { rule_id: number; level: "warning" | "critical"; check_label: string; meter_id: number; meter_name: string; meter_number: string; message: string }[]; item_creation_trend?: { week_start: string; count: number }[]; project_deadlines?: { project_id: number; project_title: string; project_description: string; project_status: string; project_start_date: string | null; project_end_date: string | null; title: string; due_date: string; assignee: string; kind: string }[] };

export function communityOptionLabel(community: CommunityChoice, display: AppSettings["community_selector_display"]) {
  const shortName = community.short_name.trim();
  const label = display === "short" ? shortName || community.name
    : display === "both" && shortName && shortName !== community.name ? `${shortName} (${community.name})`
      : community.name;
  return community.active ? label : `${label} (inaktiv)`;
}

export function communityFilterLabel(community: CommunityChoice) {
  const shortName = community.short_name.trim();
  return shortName && shortName !== community.name ? `${community.name} (${shortName})` : community.name;
}

export type Field = { key: string; label: string; type?: string; options?: string[]; defaultOption?: string; optionLabels?: Record<string, string>; contactOptions?: { id: string; contractorId: string; name: string }[]; required?: boolean; maxLength?: number; documents?: DocumentChoice[]; users?: Assignee[] };
export type ListFilter = "all" | "open" | "overdue" | "upcoming" | `group:${string}`;
export type Section = "dashboard" | Area | "users" | "audit" | "settings" | "admin-settings" | "support";
export type Definition = { title: string; singular: string; endpoint: string; icon: typeof Gauge; fields: Field[]; columns: Field[] };
export const roles: Record<User["role"], string> = { admin: "Administrator", board: "Beirat", owner: "Eigentümer", viewer: "Leser" };

export const definitions: Record<Exclude<Area, "projects" | "reports" | "appointments" | "meters"> | "users", Definition> = {
  meetings: {
    title: "Besprechungsplaner", singular: "Besprechungspunkt", endpoint: "meetings", icon: CalendarDays,
    fields: [
      { key: "community_id", label: "WEG", type: "select", required: true },
      { key: "title", label: "Titel", required: true, maxLength: 240 },
      { key: "description", label: "Text", type: "textarea", required: true, maxLength: 20000 },
      { key: "status", label: "Status", type: "select", required: true },
      { key: "priority", label: "Priorität", type: "select", options: ["Niedrig", "Mittel", "Hoch"], defaultOption: "Mittel" },
      { key: "creation_date", label: "Eintragungsdatum", type: "date", required: true },
      { key: "meeting_date", label: "Besprechungsdatum", type: "date" },
      { key: "appointment_id", label: "Kalendertermin (optional)", type: "select" },
      { key: "follow_up_date", label: "Wiedervorlage", type: "date" },
      { key: "assignee", label: "Verantwortlich" },
      { key: "result", label: "Besprechungsergebnis / Notizen", type: "textarea", maxLength: 20000 },
    ],
    columns: [{ key: "community_id", label: "WEG" }, { key: "title", label: "Besprechungspunkt" }, { key: "creation_date", label: "Eingetragen" },
      { key: "appointment_title", label: "Kalendertermin" }, { key: "meeting_date", label: "Besprechung" }, { key: "follow_up_date", label: "Wiedervorlage" },
      { key: "priority", label: "Priorität" }, { key: "assignee", label: "Verantwortlich" }, { key: "status", label: "Status" }],
  },
  agenda: {
    title: "Versammlungsplanung", singular: "Tagesordnungspunkt", endpoint: "agenda", icon: CalendarDays,
    fields: [
      { key: "title", label: "Tagesordnungspunkt", required: true, maxLength: 240 },
      { key: "status", label: "Status", type: "select", options: ["Geplant", "Verworfen", "Besprochen", "Übernommen", "Zurückgestellt"] },
      { key: "meeting_date", label: "Geplante Versammlung (optional)", type: "date" },
      { key: "description", label: "Beschreibung / Vorschlag", type: "textarea", maxLength: 20000 },
      { key: "notes", label: "Ergebnis / Notizen", type: "textarea", maxLength: 20000 },
      { key: "dated_notes", label: "Notizen mit Datum", type: "dated_notes" },
    ],
    columns: [{ key: "title", label: "Tagesordnungspunkt" }, { key: "meeting_date", label: "Geplante Versammlung" }, { key: "status", label: "Status" }, { key: "description", label: "Beschreibung / Vorschlag" }, { key: "notes", label: "Ergebnis / Notizen" }],
  },
  units: {
    title: "Eigentümer & Mieter", singular: "Einheit", endpoint: "units", icon: Users,
    fields: [
      { key: "number", label: "Einheitsnummer", required: true, maxLength: 80 },
      { key: "ownership_share", label: "Miteigentumsanteile (Zahl oder Zähler/Nenner)", maxLength: 80 },
      { key: "rented", label: "Einheit ist vermietet", type: "checkbox" },
      { key: "square_meters", label: "Quadratmeter", type: "number" },
      { key: "location", label: "Lage (Haus, Stockwerk, links/rechts)", maxLength: 180 },
      { key: "cellar", label: "Kellerkennzeichnung", maxLength: 180 },
      { key: "notes", label: "Bemerkungen", type: "textarea", maxLength: 10000 },
      { key: "owner_name", label: "Eigentümer – Name", maxLength: 180 },
      { key: "owner_email", label: "Eigentümer – E-Mail", type: "email", maxLength: 255 },
      { key: "owner_phone", label: "Eigentümer – Telefon", type: "tel", maxLength: 80 },
      { key: "owner_address", label: "Eigentümer – Anschrift", maxLength: 2000 },
      { key: "tenant_name", label: "Mieter – Name", maxLength: 180 },
      { key: "tenant_email", label: "Mieter – E-Mail", type: "email", maxLength: 255 },
      { key: "tenant_phone", label: "Mieter – Telefon", type: "tel", maxLength: 80 },
      { key: "tenant_address", label: "Mieter – Anschrift", maxLength: 2000 },
    ],
    columns: [
      { key: "number", label: "Einheit" }, { key: "ownership_share", label: "MEAT" },
      { key: "square_meters", label: "QM" }, { key: "owner_name", label: "Eigentümer" },
      { key: "tenant_name", label: "Mieter" },
    ],
  },
  events: {
    title: "Ereignisnotizen", singular: "Ereignisnotiz", endpoint: "events", icon: Edit3,
    fields: [
      { key: "event_date", label: "Ereignisdatum", type: "date", required: true },
      { key: "title", label: "Titel / Ereignis", required: true, maxLength: 240 },
      { key: "report_detail", label: "Berichtsumfang", type: "select", options: ["ausführlich", "kurz", "nicht_berücksichtigen"], optionLabels: { ausführlich: "Ausführlich", kurz: "Kurz", nicht_berücksichtigen: "Nicht im Bericht" } },
      { key: "contractor_id", label: "Firma", type: "select" },
      { key: "contractor_contact_id", label: "Ansprechpartner", type: "select" },
      { key: "notes", label: "Ereignisnotiz", type: "textarea", required: true, maxLength: 20000 },
    ],
    columns: [{ key: "event_date", label: "Ereignisdatum" }, { key: "title", label: "Ereignis" }, { key: "work_item_number", label: "Vorgangsnummern" }, { key: "notes", label: "Notiz" }],
  },
  warranties: {
    title: "Gewährleistungen", singular: "Gewährleistung", endpoint: "warranties", icon: ShieldCheck,
    fields: [
      { key: "title", label: "Fall / Leistung", required: true }, { key: "object_name", label: "Objekt / Anlage" },
      { key: "contractor_id", label: "Handwerker & Firmen verknüpfen", type: "select" },
      { key: "contractor_contact_id", label: "Ansprechpartner", type: "select" },
      { key: "supplier", label: "Firma (ohne Verknüpfung)" }, { key: "start_date", label: "Beginn", type: "date" },
      { key: "end_date", label: "Gewährleistungsende", type: "date" },
      { key: "status", label: "Status", type: "select", options: ["Offen", "Gemeldet", "In Bearbeitung", "Erledigt"] },
      { key: "assignee", label: "Verantwortlich" }, { key: "notes", label: "Notizen", type: "textarea" },
    ],
    columns: [{ key: "title", label: "Fall / Leistung" }, { key: "object_name", label: "Objekt" }, { key: "supplier", label: "Firma" }, { key: "end_date", label: "Ende" }, { key: "assignee", label: "Verantwortlich" }, { key: "status", label: "Status" }],
  },
  items: {
    title: "Vorgangsmanagement", singular: "Vorgang", endpoint: "items", icon: ClipboardList,
    fields: [
      { key: "title", label: "Titel", required: true },
      { key: "number", label: "Vorgangsnummer (optional, systemweit eindeutig)", maxLength: 80 },
      { key: "creation_date", label: "Erstellungsdatum", type: "date", required: true },
      { key: "category", label: "Kategorie", type: "select", required: true },
      { key: "status", label: "Status", type: "select", options: ["Offen", "In Bearbeitung", "Wartet auf Rückmeldung", "Erledigt"] },
      { key: "priority", label: "Priorität", type: "select", options: ["Niedrig", "Mittel", "Hoch"] },
      { key: "assignee", label: "Verantwortlich" },
      { key: "due_date", label: "Frist", type: "date" },
      { key: "contractor_id", label: "Ausführende Firma", type: "select" },
      { key: "contractor_contact_id", label: "Ansprechpartner", type: "select" },
      { key: "description", label: "Beschreibung", type: "textarea" },
    ],
    columns: [{ key: "title", label: "Vorgang" }, { key: "number", label: "Vorgangsnummer" }, { key: "creation_date", label: "Erstellungsdatum", type: "date" }, { key: "category", label: "Kategorie" }, { key: "assignee", label: "Verantwortlich" }, { key: "due_date", label: "Frist" }, { key: "status", label: "Status" }, { key: "updated_at", label: "Zuletzt geändert", type: "date" }],
  },
  documents: {
    title: "Dokumentenmanagement", singular: "Dokument", endpoint: "documents", icon: FileText,
    fields: [{ key: "name", label: "Dateiname" }, { key: "category", label: "Kategorie", type: "select", required: true }, { key: "version", label: "Version" }, { key: "document_date", label: "Dokumentdatum", type: "date" }, { key: "notes", label: "Notiz", type: "textarea" }, { key: "file", label: "Datei vom Gerät (maximal 50 MiB)", type: "file" }, { key: "onedrive_url", label: "OneDrive-Freigabelink", type: "url" }],
    columns: [{ key: "name", label: "Dokument" }, { key: "file_type", label: "Dateityp" }, { key: "size_bytes", label: "Größe" }, { key: "category", label: "Kategorie" }, { key: "version", label: "Version" }, { key: "uploaded_by", label: "Hochgeladen von" }, { key: "document_date", label: "Datum" }, { key: "notes", label: "Notiz" }],
  },
  resolutions: {
    title: "Beschlussverwaltung", singular: "Beschluss", endpoint: "resolutions", icon: Gavel,
    fields: [{ key: "number", label: "Beschlussnummer", required: true }, { key: "title", label: "Titel", required: true }, { key: "meeting_date", label: "Datum", type: "date" }, { key: "status", label: "Status", type: "select", options: ["Entwurf", "Beschlossen", "Abgelehnt", "Umgesetzt"] }, { key: "text", label: "Beschlusstext", type: "textarea" }],
    columns: [{ key: "number", label: "Nummer" }, { key: "title", label: "Beschluss" }, { key: "work_item_numbers", label: "Vorgangsnummern" }, { key: "meeting_date", label: "Datum" }, { key: "status", label: "Status" }],
  },
  offers: {
    title: "Angebotsverwaltung", singular: "Angebot", endpoint: "offers", icon: WalletCards,
    fields: [{ key: "contractor_id", label: "Firma", type: "select" }, { key: "contractor_contact_id", label: "Ansprechpartner", type: "select" }, { key: "supplier", label: "Dienstleister (ohne Verknüpfung)" }, { key: "subject", label: "Leistung", required: true }, { key: "offer_date", label: "Angebotsdatum", type: "date" }, { key: "binding_until", label: "Bindefrist", type: "date" }, { key: "amount", label: "Betrag in Euro", type: "number" }, { key: "status", label: "Status", type: "select", options: ["Prüfung", "Verglichen", "Beauftragt", "Abgelehnt"] }, { key: "details", label: "Leistungsumfang", type: "textarea" }],
    columns: [{ key: "supplier", label: "Dienstleister" }, { key: "subject", label: "Leistung" }, { key: "offer_date", label: "Datum" }, { key: "binding_until", label: "Bindefrist" }, { key: "amount", label: "Betrag" }, { key: "status", label: "Status" }],
  },
  inspections: {
    title: "Prüfungen & Wartungen", singular: "Prüfung", endpoint: "inspections", icon: HardHat,
    fields: [{ key: "object_name", label: "Objekt / Anlage", required: true }, { key: "inspection_type", label: "Prüfung / Wartung", required: true }, { key: "due_date", label: "Fälligkeit", type: "date", required: true }, { key: "contractor_id", label: "Firma", type: "select" }, { key: "contractor_contact_id", label: "Ansprechpartner", type: "select" }, { key: "provider", label: "Dienstleister (ohne Verknüpfung)" }, { key: "status", label: "Status", type: "select", options: ["Geplant", "Offen", "Beauftragt", "Erledigt", "Überfällig"] }, { key: "notes", label: "Notizen", type: "textarea" }],
    columns: [{ key: "object_name", label: "Objekt" }, { key: "inspection_type", label: "Prüfung" }, { key: "due_date", label: "Fälligkeit" }, { key: "provider", label: "Dienstleister" }, { key: "status", label: "Status" }],
  },
  contractors: {
    title: "Handwerker & Firmen", singular: "Kontakt", endpoint: "contractors", icon: Wrench,
    fields: [
      { key: "name", label: "Name / Firma", required: true },
      { key: "community_ids", label: "Zugeordnete WEGs", type: "multiselect", required: true },
      { key: "trades", label: "Gewerke", type: "multiselect", required: true },
      { key: "services", label: "Tätigkeit / Leistung" },
      { key: "phone", label: "Firmennummer", type: "tel" },
      { key: "email", label: "E-Mail Firma", type: "email" },
      { key: "contacts", label: "Ansprechpartner (Name, Telefon, E-Mail)", type: "contacts" },
      { key: "website", label: "Webadresse", type: "url" },
      { key: "street", label: "Straße und Hausnummer" },
      { key: "postal_code", label: "Postleitzahl" },
      { key: "city", label: "Ort" },
      { key: "important", label: "Wichtiger Kontakt (auf der Übersicht anzeigen)", type: "checkbox" },
      { key: "inactive", label: "Inaktiv (Firma und alle Ansprechpartner; im Adressbuch mit „[inaktiv]“ im Firmenfeld und Kategorie „Inaktiv“ gekennzeichnet)", type: "checkbox" },
      { key: "notes", label: "Notizen", type: "textarea" },
    ],
    columns: [{ key: "name", label: "Name / Firma" }, { key: "trades", label: "Gewerke" }, { key: "services", label: "Tätigkeit" }, { key: "phone", label: "Firmennummer" }, { key: "contacts", label: "Ansprechpartner – Name / Telefon" }, { key: "email", label: "E-Mail Firma" }, { key: "contact_email", label: "E-Mail Ansprechpartner" }, { key: "website", label: "Webadresse" }, { key: "address", label: "Adresse" }, { key: "important", label: "Wichtiger Kontakt" }, { key: "inactive", label: "Inaktiv" }],
  },
  users: {
    title: "Benutzerverwaltung", singular: "Benutzer", endpoint: "users", icon: Users,
    fields: [{ key: "name", label: "Name", required: true, maxLength: 120 }, { key: "email", label: "E-Mail", type: "email", required: true, maxLength: 255 }, { key: "role", label: "Rollenbezeichnung", type: "select", options: ["admin", "board", "owner", "viewer"], optionLabels: roles }, { key: "community_ids", label: "WEG-Zugriff (Administratoren sehen alle)", type: "multiselect" }, { key: "password", label: "Startpasswort", type: "password", required: true, maxLength: 1024 }],
    columns: [{ key: "name", label: "Benutzer" }, { key: "email", label: "E-Mail" }, { key: "role", label: "Rolle" }, { key: "community_ids", label: "WEG-Zugriff" }, { key: "active", label: "Status" }],
  },
};

export const contractorFieldGroups = [
  { title: "Firma", fields: ["name", "trades", "services"] },
  { title: "Kontaktdaten", fields: ["phone", "email", "website"] },
  { title: "Firmenanschrift", fields: ["street", "postal_code", "city"] },
  { title: "Ansprechpartner", fields: ["contacts"] },
  { title: "Zuordnung", fields: ["community_ids", "important", "inactive"] },
  { title: "Notizen", fields: ["notes"] },
];

export const nav: { id: Section; label: string; icon: typeof Gauge }[] = [
  { id: "dashboard", label: "Übersicht", icon: Gauge },
  { id: "items", label: "Vorgänge", icon: ClipboardList },
  { id: "documents", label: "Dokumente", icon: FileText },
  { id: "resolutions", label: "Beschlüsse", icon: Gavel },
  { id: "offers", label: "Angebote", icon: WalletCards },
  { id: "inspections", label: "Prüfungen & Wartung", icon: HardHat },
  { id: "contractors", label: "Handwerker & Firmen", icon: Wrench },
  { id: "projects", label: "Projekte", icon: FolderKanban },
  { id: "warranties", label: "Gewährleistungen", icon: ShieldCheck },
  { id: "events", label: "Ereignisnotizen", icon: Edit3 },
  { id: "agenda", label: "Versammlungsplanung", icon: CalendarDays },
  { id: "meetings", label: "Besprechungsplaner", icon: CalendarDays },
  { id: "units", label: "Eigentümer & Mieter", icon: Users },
  { id: "meters", label: "Zählerstände", icon: Gauge },
  { id: "appointments", label: "Termine", icon: CalendarDays },
  { id: "reports", label: "Berichte", icon: FileText },
];

export const documentAreas: string[] = ["items", "offers", "resolutions", "inspections", "warranties", "projects"];

export function isArea(value: string): value is Area { return value in areas; }
