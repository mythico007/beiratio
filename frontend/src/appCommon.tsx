import { Settings } from "lucide-react";
import { statusKind, type StatusColor } from "./api";
import { type DocumentChoice } from "./DocumentPicker";
import { PhoneNumber, phoneLink } from "./PhoneNumber";
import { CompanyContact, Row } from "./appModel";

export function fileType(row: Row) {
  return String(row.filename ?? "").split(".").pop()?.toUpperCase() || "—";
}

export function formatFileSize(value: unknown) {
  if (value === null || value === undefined || value === "") return "—";
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = bytes / 1024;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toLocaleString("de-DE", { maximumFractionDigits: 1 })} ${units[unit]}`;
}

export function documentChoice(document: Row): DocumentChoice {
  return {
    id: String(document.id), name: String(document.name), category: String(document.category),
    fileType: fileType(document), version: String(document.version), date: String(document.document_date ?? ""),
    isLatest: document.is_latest !== false, latestId: String(document.latest_document_id ?? document.id),
    latestVersion: String(document.latest_version ?? document.version),
    versionCount: Number(document.version_count ?? 1),
    storageType: String(document.storage_type ?? "local"),
  };
}

export function displayTrades(row: Row) {
  return Array.isArray(row.trades) ? row.trades.join(", ") : String(row.trade ?? "");
}

export function companyContacts(value: Row[string]): CompanyContact[] {
  return Array.isArray(value) ? value.filter((entry): entry is CompanyContact =>
    typeof entry === "object" && entry !== null && "name" in entry && typeof entry.name === "string") : [];
}

export function contractorContacts(row: Row): CompanyContact[] {
  const contacts = companyContacts(row.contacts);
  const name = String(row.contact_person ?? "").trim(), phone = String(row.mobile ?? "").trim(), email = String(row.contact_email ?? "").trim();
  if (!(name || phone || email) || contacts.some(contact =>
    (!name || contact.name.trim().toLowerCase() === name.toLowerCase())
    && (!phone || phoneLink(contact.phone) === phoneLink(phone))
    && (!email || contact.email.trim().toLowerCase() === email.toLowerCase()))) return contacts;
  return [...contacts, { name: name || "Ansprechpartner", phone, email }];
}

export function ContractorContacts({ row, showPhone = true, showEmail = true }: { row: Row; showPhone?: boolean; showEmail?: boolean }) {
  const contacts = contractorContacts(row).filter(contact => showPhone || contact.email);
  if (!contacts.length) return <>—</>;
  return <div className="contractor-contact-list">{contacts.map((contact, index) =>
    <div key={contact.id ?? `legacy-${index}`}><strong>{contact.name}</strong>
      {showPhone && contact.phone && <PhoneNumber value={contact.phone} mobile label="Ansprechpartner – Telefonnummer" />}
      {showEmail && contact.email && <a href={`mailto:${contact.email}`}>{contact.email}</a>}
    </div>)}</div>;
}

export function ContactPhone({ row, kind }: { row: Row; kind: "phone" | "mobile" }) {
  const label = kind === "phone" ? "Firmennummer" : "Ansprechpartner – Telefonnummer";
  return <PhoneNumber value={String(row[kind])} mobile={kind === "mobile"} label={label}
    person={kind === "mobile" && row.contact_person ? String(row.contact_person) : undefined} />;
}

export function WebsiteLink({ value }: { value: Row[string] }) {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value)) return <>{String(value || "—")}</>;
  return <a className="contact-phone" href={value} target="_blank" rel="noopener noreferrer">{value}</a>;
}

export function Status({ value, colors }: { value: string; colors?: Record<string, StatusColor> }) {
  const color = colors && Object.prototype.hasOwnProperty.call(colors, value) ? colors[value] : undefined;
  return <span className={`status-pill ${statusKind(value)}`} style={color ? { backgroundColor: color.background, color: color.text } : undefined}><i />{value || "—"}</span>;
}

export function EmptyState({ text }: { text: string }) {
  return <div className="empty-state"><div className="empty-icon"><Settings size={20} /></div><strong>{text}</strong><span>Neue Einträge können über die entsprechende Aktion erstellt werden.</span></div>;
}

export function formatDate(value: string) {
  if (!value || value === "—") return "—";
  const parsed = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  return Number.isNaN(parsed.getTime()) ? value : new Intl.DateTimeFormat("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" }).format(parsed);
}

export function formatMoney(value: number) {
  return new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" }).format(value / 100);
}

export function formatOwnershipShare(value: string | number, denominator?: string | number | null) {
  const format = (part: string | number) => Number(part).toLocaleString("de-DE", { maximumFractionDigits: 4, useGrouping: false });
  return denominator == null ? format(value) : `${format(value)}/${format(denominator)}`;
}
