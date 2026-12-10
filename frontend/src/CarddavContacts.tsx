import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Download, Plus, RefreshCw, Save, Trash2, X } from "lucide-react";
import { api, errorMessage, type Rights } from "./api";
import { PhoneNumber } from "./PhoneNumber";
import { SortableTable } from "./SortableTable";

export type Kind = "owners" | "tenants" | "contractors";
type Property = { group: string; name: string; parameters: string; value: string };
export type Contact = {
  id: number; kind: Kind; uid: string; name: string; vcard: string; properties: Property[];
  unit_id: number | null; contractor_id: number | null; updated_at: string;
  pending: boolean; deleted: boolean; conflict_vcard: string; remote_deleted: boolean;
  transfer?: { status: "local" | "synced" | "pending" | "conflict"; errors: string[] };
};
type Choice = { id: number; number?: string; name?: string };
const labels: Record<Kind, string> = { owners: "Eigentümer", tenants: "Mieter", contractors: "Handwerker" };
const fieldLabels: Record<string, string> = {
  FN: "Vollständiger Name", N: "Name", NICKNAME: "Spitzname", ORG: "Organisation", TITLE: "Position",
  ROLE: "Funktion", TEL: "Telefonnummer", EMAIL: "E-Mail-Adresse", ADR: "Anschrift", LABEL: "Adressetikett",
  URL: "Webadresse", BDAY: "Geburtstag", ANNIVERSARY: "Jahrestag", GENDER: "Geschlecht", NOTE: "Notizen",
  PHOTO: "Foto", LOGO: "Logo", CATEGORIES: "Kategorien", IMPP: "Messenger", GEO: "Geoposition",
  TZ: "Zeitzone", LANG: "Sprache", RELATED: "Beziehung", KIND: "Kontaktart", SOURCE: "Quelle",
  KEY: "Öffentlicher Schlüssel", SOUND: "Audiodatei", XML: "XML-Daten", MEMBER: "Gruppenmitglied",
  CLIENTPIDMAP: "Client-PID-Zuordnung", PRODID: "Produktkennung", REV: "Revision", UID: "UID", VERSION: "vCard-Version",
};
const structures: Record<string, string[]> = {
  N: ["Nachname", "Vorname", "Weitere Namen", "Namenspräfix", "Namenssuffix"],
  ADR: ["Postfach", "Adresszusatz", "Straße und Hausnummer", "Ort", "Region", "Postleitzahl", "Land"],
  ORG: ["Organisation", "Abteilung"],
  CATEGORIES: ["Kategorie"],
  NICKNAME: ["Spitzname"],
};
type ContactTab = "general" | "addresses" | "details" | "advanced";
const tabs: { id: ContactTab; label: string; fields: string[] }[] = [
  { id: "general", label: "Allgemein", fields: ["FN", "N", "NICKNAME", "ORG", "TITLE", "ROLE", "TEL", "EMAIL", "URL", "IMPP"] },
  { id: "addresses", label: "Anschriften", fields: ["ADR", "LABEL", "GEO", "TZ"] },
  { id: "details", label: "Details & Notizen", fields: ["BDAY", "ANNIVERSARY", "GENDER", "NOTE", "CATEGORIES", "RELATED", "LANG", "PHOTO", "LOGO"] },
  { id: "advanced", label: "vCard & Erweiterungen", fields: [] },
];
const propertyTab = (name: string): ContactTab => tabs.find(tab => tab.fields.includes(name))?.id ?? "advanced";
const unescape = (value: string) => value.replace(/\\([nN,;\\])/g, (_, escaped: string) => escaped.toLowerCase() === "n" ? "\n" : escaped);
const escape = (value: string) => value.replace(/\\/g, "\\\\").replace(/\r\n|\r|\n/g, "\\n").replace(/;/g, "\\;").replace(/,/g, "\\,");
const separatorFor = (name: string) => ["CATEGORIES", "NICKNAME"].includes(name) ? "," : ";";
function components(value: string, separator = ";") {
  const result = [""];
  let escaped = false;
  for (const char of value) {
    if (char === separator && !escaped) result.push("");
    else result[result.length - 1] += char;
    escaped = char === "\\" && !escaped;
  }
  return result;
}
export function contactAssignmentLabel(contact: Contact) {
  const name = components(contact.properties.find(property => property.name === "N")?.value ?? "").map(value => unescape(value).trim());
  const company = unescape(components(contact.properties.find(property => property.name === "ORG")?.value ?? "")[0]).trim();
  const fullName = unescape(contact.properties.find(property => property.name === "FN")?.value ?? "").trim() || contact.name;
  return [...(name[0] || name[1] ? [name[0], name[1]] : [fullName]), company].filter(Boolean).join(", ") || contact.uid;
}
export function contactPhoneNumbers(contact: Contact) {
  return contact.properties.filter(property => property.name === "TEL").map(property => ({
    value: unescape(property.value).trim().replace(/^tel:/i, ""), mobile: /\bCELL\b/i.test(property.parameters),
  })).filter(phone => phone.value);
}
export function contactFirstName(contact: Contact) {
  const name = components(contact.properties.find(property => property.name === "N")?.value ?? "").map(value => unescape(value).trim());
  const fullName = unescape(contact.properties.find(property => property.name === "FN")?.value ?? "").trim() || contact.name;
  return name[1] || name[0] || fullName || "";
}
function serialize(properties: Property[]) {
  return ["BEGIN:VCARD", ...properties.map(property =>
    `${property.group ? property.group + "." : ""}${property.name}${property.parameters}:${property.value}`), "END:VCARD", ""].join("\r\n");
}
function newProperties(): Property[] {
  return [
    { group: "", name: "VERSION", parameters: "", value: "3.0" },
    { group: "", name: "FN", parameters: "", value: "" },
    { group: "", name: "N", parameters: "", value: ";;;;" },
  ];
}
function photoSource(property: Property) {
  if (/^data:image\/(png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(property.value)) return property.value;
  const type = /(?:^|;)TYPE=(PNG|JPEG|JPG|GIF|WEBP)(?:;|$)/i.exec(property.parameters)?.[1].toLowerCase();
  if (type && /(?:^|;)ENCODING=b(?:;|$)/i.test(property.parameters) && /^[a-z0-9+/=\s]+$/i.test(property.value)) {
    return `data:image/${type === "jpg" ? "jpeg" : type};base64,${property.value}`;
  }
  return undefined;
}

export function CarddavContacts({ unitRights, contractorRights, refreshKey, kinds, initialKind, initialContactId, createNew, conflictsOnly, onChanged, onBeforeChange, onDirtyChange }: {
  unitRights: Rights; contractorRights: Rights; refreshKey?: number; kinds?: Kind[];
  initialKind?: Kind; initialContactId?: number; createNew?: boolean; conflictsOnly?: boolean; onChanged?: () => void;
  onBeforeChange?: () => boolean; onDirtyChange?: (dirty: boolean) => void;
}) {
  const [kind, setKind] = useState<Kind>(initialKind ?? (unitRights.view ? "owners" : "contractors"));
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [loading, setLoading] = useState(true);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [editing, setEditing] = useState<Contact | "new" | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [linkedId, setLinkedId] = useState("");
  const [raw, setRaw] = useState("");
  const [rawMode, setRawMode] = useState(false);
  const [newField, setNewField] = useState("EMAIL");
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [deleting, setDeleting] = useState<Contact | null>(null);
  const [initialOpened, setInitialOpened] = useState(false);
  const [activeTab, setActiveTab] = useState<ContactTab>("general");
  const editor = useRef<HTMLFormElement>(null);
  const editorId = useId();
  const initial = useRef({ card: "", linkedId: "" });
  const rights = kind === "contractors" ? contractorRights : unitRights;
  const current = editing && editing !== "new" ? editing : null;
  const conflicts = contacts.filter(contact => contact.conflict_vcard || contact.remote_deleted);
  const dirty = editing !== null && ((rawMode ? raw : serialize(properties)) !== initial.current.card || linkedId !== initial.current.linkedId);
  useEffect(() => {
    onDirtyChange?.(dirty);
    return () => onDirtyChange?.(false);
  }, [dirty, onDirtyChange]);
  useEffect(() => {
    if (!editing) return;
    const previous = document.activeElement;
    editor.current?.querySelector<HTMLElement>("input:not([readonly]), button")?.focus();
    return () => { if (previous instanceof HTMLElement && previous.isConnected) previous.focus(); };
  }, [editing]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  useEffect(() => {
    let active = true;
    setContacts([]); setEditing(null); setDeleting(null); setChoices([]); setLoading(true);
    if (!rights.view) { setLoading(false); return () => { active = false; }; }
    Promise.all([
      api<Contact[]>(`/api/contacts?kind=${kind}`),
      api<Choice[]>(kind === "contractors" ? "/api/contractors" : "/api/units"),
    ]).then(([rows, linked]) => {
      if (active) {
        setContacts(rows); setChoices(linked);
        if (!initialOpened && createNew && rights.create) {
          open("new"); setInitialOpened(true);
        } else if (!initialOpened && initialContactId) {
          const contact = rows.find(row => row.id === initialContactId);
          if (contact) open(contact);
          setInitialOpened(true);
        }
      }
    })
      .catch(reason => { if (active) setError(errorMessage(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [kind, refresh, refreshKey, rights.view]);

  function open(contact: Contact | "new") {
    setEditing(contact); setError(""); setMessage(""); setRawMode(false);
    const entries = contact === "new" ? newProperties() : contact.properties.map(property => ({ ...property }));
    setProperties(entries); setRaw(serialize(entries));
    const link = contact === "new" ? "" : String(contact.unit_id ?? contact.contractor_id ?? "");
    initial.current = { card: serialize(entries), linkedId: link };
    setLinkedId(link);
    setActiveTab(contact !== "new" && (contact.conflict_vcard || contact.remote_deleted) ? "advanced" : "general");
  }
  function closeEditor() {
    if (busy || deleting || dirty && !window.confirm("Ungespeicherte Kontaktänderungen gehen verloren. Ohne Speichern schließen?")) return;
    setEditing(null);
  }
  function editorKeys(event: KeyboardEvent<HTMLFormElement>) {
    if (deleting) return;
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeEditor(); }
    if (event.key !== "Tab") return;
    const targets = [...(editor.current?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href]") ?? [])]
      .filter(element => element.tabIndex >= 0 && element.getClientRects().length > 0);
    const first = targets[0], last = targets[targets.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  }
  function change(index: number, patch: Partial<Property>) {
    setProperties(entries => entries.map((property, position) => position === index ? { ...property, ...patch } : property));
  }
  async function switchMode() {
    if (!rawMode) { setRaw(serialize(properties)); setRawMode(true); setActiveTab("advanced"); return true; }
    setBusy(true); setError("");
    try {
      const parsed = await api<{ properties: Property[] }>("/api/contacts/parse", {
        method: "POST", body: JSON.stringify({ kind, vcard: raw }),
      });
      setProperties(parsed.properties); setRawMode(false); return true;
    } catch (reason) { setError(errorMessage(reason)); return false; }
    finally { setBusy(false); }
  }
  async function selectTab(tab: ContactTab) {
    if (rawMode && tab !== "advanced" && !await switchMode()) return;
    setActiveTab(tab);
  }
  function showTransfer(contact: Contact, success: string) {
    const status = contact.transfer?.status;
    if (status === "synced") setMessage(success);
    else if (status === "local") setMessage("Lokal gespeichert. Für die Übertragung zuerst die CardDAV-Verbindung und das Adressbuch einrichten.");
    else setMessage("Lokal gespeichert. Die Übertragung an das CardDAV-Adressbuch steht noch aus.");
    const errors = [...(contact.transfer?.errors ?? [])];
    if (status === "conflict") errors.push("Änderungskonflikt mit dem Server. Bitte den Kontakt öffnen und den Konflikt auflösen.");
    if (errors.length) setError(errors.join(" "));
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!rawMode && !unescape(properties.find(property => property.name === "FN")?.value ?? "").trim()) {
      setActiveTab("general"); setError("Bitte den vollständigen Namen eingeben."); return;
    }
    if (onBeforeChange?.() === false) return;
    setBusy(true); setError("");
    try {
      const saved = await api<Contact>(current ? `/api/contacts/${current.id}` : "/api/contacts", {
        method: current ? "PUT" : "POST", body: JSON.stringify({
          kind, vcard: rawMode ? raw : serialize(properties),
          unit_id: kind !== "contractors" && linkedId ? Number(linkedId) : null,
          contractor_id: kind === "contractors" && linkedId ? Number(linkedId) : null,
          expected_updated_at: current?.updated_at ?? null,
        }),
      });
      setEditing(null); setRefresh(value => value + 1);
      onChanged?.();
      showTransfer(saved, "Kontakt gespeichert und direkt an das CardDAV-Adressbuch übertragen.");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function sync() {
    if (onBeforeChange?.() === false) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<{ imported: number; exported: number; unchanged: number; deleted: number; conflicts: number; errors: string[] }>(
        `/api/carddav/sync/${kind}`, { method: "POST" });
      setMessage(`${result.imported} übernommen, ${result.exported} übertragen, ${result.deleted} gelöscht, ${result.conflicts} Konflikte.`);
      if (result.errors.length) setError(result.errors.join(" "));
      setRefresh(value => value + 1);
      onChanged?.();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function remove() {
    if (!deleting) return;
    if (onBeforeChange?.() === false) return;
    setBusy(true); setError("");
    try {
      const removed = await api<Contact>(`/api/contacts/${deleting.id}`, { method: "DELETE", body: JSON.stringify({
        confirm: true, expected_updated_at: deleting.updated_at,
      }) });
      setDeleting(null); setEditing(null); setRefresh(value => value + 1);
      onChanged?.();
      showTransfer(removed, "Kontakt lokal und im CardDAV-Adressbuch gelöscht. Verknüpfte Einheiten und Firmen bleiben bestehen.");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function resolve(choice: "local" | "remote" | "merge", contact = current) {
    if (!contact) return;
    const deletes = choice === "remote" && contact.remote_deleted || choice !== "remote" && contact.deleted;
    if (deletes && !window.confirm(`„${contact.name || "Kontakt"}“ lokal und im CardDAV-Adressbuch löschen? Die Kontaktzuordnungen werden entfernt.`)) return;
    if (onBeforeChange?.() === false) return;
    setBusy(true); setError("");
    try {
      const resolved = await api<Contact>(`/api/contacts/${contact.id}/resolve`, { method: "POST", body: JSON.stringify({
        choice, expected_updated_at: contact.updated_at,
        vcard: choice === "merge" ? (rawMode ? raw : serialize(properties)) : null,
        confirm_deletion: deletes,
      }) });
      setEditing(null); setRefresh(value => value + 1);
      onChanged?.();
      showTransfer(resolved, "Konflikt aufgelöst und mit dem CardDAV-Adressbuch abgeglichen.");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function uploadPhoto(file: File | undefined) {
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/gif", "image/webp"].includes(file.type) || file.size > 1024 * 1024) {
      setError("Bitte PNG, JPEG, GIF oder WebP bis 1 MiB auswählen."); return;
    }
    setBusy(true); setError("");
    try {
      const value = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("Foto konnte nicht gelesen werden."));
        reader.readAsDataURL(file);
      });
      const version = properties.find(property => property.name === "VERSION")?.value;
      const photo = { group: "", name: "PHOTO", parameters: version === "4.0" ? `;MEDIATYPE=${file.type}` : `;ENCODING=b;TYPE=${file.type.split("/")[1].toUpperCase()}`,
        value: version === "4.0" ? value : value.split(",")[1] };
      setProperties(entries => [...entries.filter(property => property.name !== "PHOTO"), photo]);
      setActiveTab("details");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  function download(contact: Contact) {
    const url = URL.createObjectURL(new Blob([contact.vcard], { type: "text/vcard;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = `kontakt-${contact.id}.vcf`; anchor.click();
    URL.revokeObjectURL(url);
  }
  return <section className="panel settings-panel">
    <h2>{conflictsOnly ? "Synchronisierungskonflikte" : "Kontakte verwalten"}</h2>
    {!conflictsOnly && <p>Alle vCard-Felder bleiben erhalten, auch Synology-Erweiterungen, Gruppen, Parameter und mehrere Werte. Pro Einheit sind mehrere Eigentümer und Mieter möglich; jeder Kontakt kann mehreren Einheiten zugeordnet werden.</p>}
    <div className="row-actions">{(kinds ?? ["owners", "tenants", "contractors"] as Kind[]).filter(value => (value === "contractors" ? contractorRights : unitRights).view).map(value =>
      <button type="button" key={value} className={kind === value ? "primary-button" : "outline-button"} disabled={busy}
        aria-pressed={kind === value} onClick={() => { setKind(value); setMessage(""); setError(""); }}>{labels[value]}</button>)}</div>
    {error && !editing && <p className="form-error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {!editing ? <>
      {(conflictsOnly || conflicts.length > 0) && <section aria-label="Konflikte auflösen">
        <h3>{loading ? "Konflikte werden geladen …" : `Offene Konflikte: ${conflicts.length}`}</h3>
        <button type="button" className="outline-button" disabled={busy || loading}
          onClick={() => { setError(""); setRefresh(value => value + 1); }}><RefreshCw size={16} />Konflikte neu laden</button>
        <p>Die Stände Zeile für Zeile vergleichen und eine Lösung auswählen. „Prüfen & bearbeiten“ öffnet den Kontakt für eine manuelle Zusammenführung. Nicht aufgelöste Konflikte bleiben erhalten.</p>
        {conflicts.length > 0 ? <div className="table-scroll"><SortableTable storageKey="contact-conflicts" className="contact-conflicts">
          <caption>{labels[kind]}: Synchronisierungskonflikte</caption>
          <thead><tr><th scope="col">Kontakt</th><th scope="col">Lokaler Stand</th><th scope="col">Serverstand</th><th scope="col">Lösung</th></tr></thead>
          <tbody>{conflicts.map(contact => <tr key={contact.id}>
            <th scope="row">{contact.name || contact.uid}</th>
            <td>{contact.deleted ? <strong>Lokal gelöscht</strong> : "Lokal geändert"}
              <details><summary>Lokale vCard anzeigen</summary><pre>{contact.vcard}</pre></details></td>
            <td>{contact.remote_deleted ? <strong>Auf dem Server gelöscht</strong> : <details>
              <summary>Server-vCard anzeigen</summary><pre>{contact.conflict_vcard}</pre>
            </details>}</td>
            <td><div className="row-actions">
              <button type="button" className="outline-button" disabled={busy || !rights.edit || contact.deleted && !rights.delete}
                onClick={() => void resolve("local", contact)}>{contact.deleted ? "Lokale Löschung bestätigen" : "Lokalen Stand behalten"}</button>
              <button type="button" className="outline-button" disabled={busy || !rights.edit || contact.remote_deleted && !rights.delete}
                onClick={() => void resolve("remote", contact)}>{contact.remote_deleted ? "Server-Löschung bestätigen" : "Serverstand übernehmen"}</button>
              <button type="button" className="outline-button" disabled={busy} onClick={() => open(contact)}>Prüfen & bearbeiten</button>
            </div></td>
          </tr>)}</tbody>
        </SortableTable></div> : !loading && !error && <p>Keine offenen Konflikte in diesem Adressbuch.</p>}
      </section>}
      {!conflictsOnly && <>
      <div className="row-actions">
        <button type="button" className="primary-button" disabled={busy || !rights.create} onClick={() => open("new")}><Plus size={16} />Kontakt hinzufügen</button>
        <button type="button" className="outline-button" disabled={busy || !rights.edit} onClick={() => void sync()}><RefreshCw size={16} />{labels[kind]} synchronisieren</button>
      </div>
      <label className="form-label">Kontakte durchsuchen<input value={filter} onChange={event => setFilter(event.target.value)} /></label>
      <div className="recent-list">{contacts.filter(contact => contact.vcard.toLocaleLowerCase().includes(filter.toLocaleLowerCase())).map(contact =>
        <div className="panel settings-panel" key={contact.id}>
          <strong>{contact.name || "Kontakt"}</strong>
          <div className="unit-contact-phones">{contactPhoneNumbers(contact).map((phone, index) => <PhoneNumber key={index} {...phone} />)}</div>
          <p>{contact.conflict_vcard || contact.remote_deleted ? "Änderungskonflikt" : contact.deleted ? "Löschung ausstehend" : contact.pending ? "Änderungen ausstehend" : "Synchronisiert"}</p>
          <div className="row-actions">
            <button type="button" className="outline-button" disabled={busy} onClick={() => open(contact)}>Kontakt öffnen</button>
            <button type="button" className="outline-button" onClick={() => download(contact)}><Download size={16} />vCard exportieren</button>
            <button type="button" className="outline-button" disabled={busy || !rights.delete || contact.deleted}
              onClick={() => setDeleting(contact)}><Trash2 size={16} />Kontakt löschen</button>
          </div>
        </div>)}</div>
      {!contacts.length && <p>Keine Kontakte vorhanden. Bestehende Serverkontakte mit Synchronisieren laden.</p>}
      </>}
    </> : <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) closeEditor(); }}>
      <form ref={editor} className="record-modal contact-editor" role="dialog" aria-modal="true"
        aria-label={current ? "Kontakt bearbeiten" : `${labels[kind]} anlegen`} onSubmit={save} onKeyDown={editorKeys}>
      <div className="modal-heading">
        <div><h2>{current ? rights.edit ? "Kontakt bearbeiten" : "Kontakt ansehen" : `${labels[kind]} anlegen`}</h2>
          {current && <p>{current.name || contactAssignmentLabel(current)}</p>}</div>
        <button type="button" className="icon-button" disabled={busy} onClick={closeEditor} aria-label="Schließen" title="Schließen"><X size={18} /></button>
      </div>
      <div className="contact-editor-tabs" role="tablist" aria-label="Kontaktbereiche">
        {tabs.map((tab, index) => <button key={tab.id} id={`${editorId}-${tab.id}`} type="button" role="tab" disabled={busy}
          data-contact-tab={tab.id} aria-selected={activeTab === tab.id} aria-controls={`${editorId}-${tab.id}-panel`} tabIndex={activeTab === tab.id ? 0 : -1}
          onClick={() => void selectTab(tab.id)} onKeyDown={event => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
            event.preventDefault();
            const next = tabs[event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
              : (index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length].id;
            editor.current?.querySelector<HTMLButtonElement>(`[data-contact-tab="${next}"]`)?.focus();
            void selectTab(next);
          }}>{tab.label}</button>)}
      </div>
      <div className="contact-editor-body">
      {error && <p className="form-error" role="alert">{error}</p>}
      {dirty && <p role="status">Ungespeicherte Kontaktänderungen</p>}
      {current && (current.conflict_vcard || current.remote_deleted) && activeTab !== "advanced" && <p role="alert">Änderungskonflikt: unter „vCard & Erweiterungen“ auflösen.</p>}
      {tabs.filter(tab => tab.id !== activeTab).map(tab => <section key={tab.id} role="tabpanel" hidden
        id={`${editorId}-${tab.id}-panel`} aria-labelledby={`${editorId}-${tab.id}`} />)}
      <section role="tabpanel" id={`${editorId}-${activeTab}-panel`} aria-labelledby={`${editorId}-${activeTab}`} className="calendar-settings-fields">
      {current && activeTab === "advanced" && (current.conflict_vcard || current.remote_deleted) && <fieldset className="calendar-settings-fields" disabled={busy || !rights.edit}>
        <legend>Konflikt auflösen</legend>
        <p>{current.remote_deleted ? "Der Kontakt wurde auf dem Server gelöscht." : "Kontakt wurde lokal und auf dem Server geändert. Keine Änderung wird ungefragt überschrieben."}</p>
        {current.conflict_vcard && <label className="form-label">Serverstand<textarea aria-label="Serverstand" rows={8} readOnly value={current.conflict_vcard} /></label>}
        <div className="row-actions">
          <button type="button" className="outline-button" onClick={() => void resolve("remote")}
            disabled={current.remote_deleted && !rights.delete}>{current.remote_deleted ? "Server-Löschung bestätigen" : "Serverstand übernehmen"}</button>
          <button type="button" className="outline-button" onClick={() => void resolve("local")}
            disabled={current.deleted && !rights.delete}>{current.deleted ? "Lokale Löschung bestätigen" : "Lokalen Stand behalten"}</button>
          {!current.deleted && <button type="button" className="primary-button" onClick={() => void resolve("merge")}>Bearbeiteten Stand übernehmen</button>}
        </div>
      </fieldset>}
      <fieldset className="calendar-settings-fields" disabled={busy || !(current ? rights.edit : rights.create) || Boolean(current?.deleted)}>
        {kind === "contractors" && activeTab === "general" && <label className="form-label">Firma verknüpfen
          <select value={linkedId} onChange={event => setLinkedId(event.target.value)}>
            <option value="">Keine Verknüpfung</option>
            {choices.map(choice => <option key={choice.id} value={choice.id}>{choice.number ?? choice.name}</option>)}
          </select></label>}
        {rawMode ? <>
          <label className="form-label">Vollständige vCard<textarea aria-label="Vollständige vCard" rows={22} value={raw} onChange={event => setRaw(event.target.value)} /></label>
          <label className="form-label">vCard importieren<input type="file" accept=".vcf,.vcard,text/vcard"
            onChange={event => {
              const file = event.target.files?.[0];
              if (!file) return;
              if (file.size > 2 * 1024 * 1024) { setError("Eine vCard darf höchstens 2 MiB umfassen."); return; }
              void file.text().then(setRaw).catch(reason => setError(errorMessage(reason)));
            }} /></label>
        </> : <>
          <div className="contact-properties">{properties.map((property, index) => propertyTab(property.name) !== activeTab ? null : <fieldset className="calendar-settings-fields contact-property" key={index}>
            <legend>{fieldLabels[property.name] ?? property.name}{property.group ? ` (${property.group})` : ""}</legend>
            {/;ENCODING=(?!8BIT(?:;|$))/i.test(property.parameters) && !["PHOTO", "LOGO"].includes(property.name)
              || /;CHARSET=(?!"?UTF-?8"?(:|;|$))/i.test(property.parameters) ? <label className="form-label">Kodierter Wert
                <textarea rows={4} value={property.value} onChange={event => change(index, { value: event.target.value })} />
                <span>Die vorhandene Zeichenkodierung bleibt erhalten. Kodierte Werte im Rohformat bearbeiten.</span>
              </label> : structures[property.name] ? components(property.value, separatorFor(property.name)).concat(Array(Math.max(0, structures[property.name].length - components(property.value, separatorFor(property.name)).length)).fill(""))
              .map((part, componentIndex, parts) => <label className="form-label" key={componentIndex}>
                {structures[property.name][componentIndex] ?? `Zusatz ${componentIndex + 1}`}
                <input value={unescape(part)} onChange={event => {
                  const changed = [...parts]; changed[componentIndex] = escape(event.target.value); change(index, { value: changed.join(separatorFor(property.name)) });
                }} /></label>) : property.name === "PHOTO" || property.name === "LOGO" ? <>
                  {photoSource(property) && <img src={photoSource(property)} alt="Kontaktfoto" style={{ maxWidth: 160, maxHeight: 160 }} />}
                  <p>Bilddaten bleiben vollständig erhalten. Externe Bildadressen werden nicht automatisch abgerufen.</p>
                </> : <label className="form-label">{fieldLabels[property.name] ?? property.name}
                  {property.name === "NOTE" ? <textarea aria-label="Notizen" rows={4} value={unescape(property.value)} onChange={event => change(index, { value: escape(event.target.value) })} />
                    : <input required={property.name === "FN"} readOnly={["UID", "VERSION", "REV"].includes(property.name)}
                      value={unescape(property.value)} onChange={event => change(index, { value: /;VALUE=uri(?:;|$)/i.test(property.parameters)
                        || ["URL", "IMPP", "SOURCE", "RELATED", "GEO", "KEY"].includes(property.name) ? event.target.value : escape(event.target.value) })} />}
                </label>}
            {["ORG", "CATEGORIES", "NICKNAME"].includes(property.name) && <button type="button" className="text-button"
              onClick={() => change(index, { value: property.value + separatorFor(property.name) })}>Weiteren Wert hinzufügen</button>}
            <details className="event-note-text"><summary>Feldname, Parameter und Rohwert</summary>
              <label className="form-label">Feldname<input value={property.name} readOnly={["UID", "VERSION"].includes(property.name)}
                onChange={event => change(index, { name: event.target.value.toUpperCase() })} /></label>
              <label className="form-label">Gruppe<input value={property.group} onChange={event => change(index, { group: event.target.value })} /></label>
              <label className="form-label">Parameter<input placeholder=";TYPE=HOME;PREF=1" value={property.parameters}
                onChange={event => change(index, { parameters: event.target.value })} /></label>
              <label className="form-label">Kodierter Rohwert<textarea rows={3} value={property.value}
                readOnly={["UID", "VERSION"].includes(property.name)} onChange={event => change(index, { value: event.target.value })} /></label>
              <p>Parameter beginnen mit „;“. Strukturierte Werte mit „;“ trennen; Textumbrüche als \n, wörtliche Trennzeichen als \; bzw. \, kodieren. Unbekannte Felder werden unverändert übertragen.</p>
            </details>
            {!["UID", "VERSION", "FN"].includes(property.name) && <button type="button" className="text-button"
              onClick={() => setProperties(entries => entries.filter((_, position) => position !== index))}><Trash2 size={14} />Feld entfernen</button>}
          </fieldset>)}</div>
          {!properties.some(property => propertyTab(property.name) === activeTab) && <p>In diesem Bereich sind noch keine Felder hinterlegt.</p>}
          <div className="row-actions"><label className="form-label">Feld hinzufügen<select aria-label="Feld hinzufügen" value={newField} onChange={event => setNewField(event.target.value)}>
            {Object.entries(fieldLabels).filter(([name]) => !["UID", "VERSION", "REV"].includes(name)).map(([name, label]) => <option key={name} value={name}>{label} ({name})</option>)}
            <option value="X-CUSTOM">Eigenes Feld</option>
          </select></label><button type="button" className="outline-button" onClick={() => { setProperties(entries => [...entries, {
            group: "", name: newField, parameters: "", value: structures[newField] ? ";".repeat(structures[newField].length - 1) : "",
          }]); setActiveTab(propertyTab(newField)); }}><Plus size={16} />Feld hinzufügen</button></div>
          {activeTab === "details" && <label className="form-label">Foto hochladen<input type="file" accept="image/png,image/jpeg,image/gif,image/webp"
            onChange={event => void uploadPhoto(event.target.files?.[0])} /></label>}
        </>}
      </fieldset>
      {activeTab === "advanced" && <button type="button" className="outline-button" disabled={busy} onClick={() => void switchMode()}>{rawMode ? "Formular anzeigen" : "Vollständige vCard bearbeiten"}</button>}
      </section>
      </div>
      <div className="modal-footer">
        {current && rights.delete && <button type="button" className="outline-button" disabled={busy || current.deleted}
          onClick={() => setDeleting(current)}><Trash2 size={16} />Kontakt löschen</button>}
        <button type="button" className="outline-button" disabled={busy} onClick={closeEditor}>Abbrechen</button>
        <button type="submit" className="primary-button" disabled={busy || !(current ? rights.edit : rights.create) || Boolean(current?.deleted)}><Save size={16} />Kontakt speichern</button>
      </div>
    </form></div>}
    {deleting && <div className="modal-backdrop"><div className="record-modal" role="dialog" aria-modal="true" aria-label="Kontaktlöschung bestätigen">
      <h2>Kontakt löschen?</h2><p>„{deleting.name}“ wird lokal gelöscht und die Löschung sofort an das ausgewählte CardDAV-Adressbuch übertragen. Die Zuordnungen dieses Kontakts werden entfernt; zugeordnete Einheiten und Firmen bleiben bestehen. Ist der Server nicht erreichbar oder liegt ein Konflikt vor, bleibt die Serverlöschung ausstehend.</p>
      <div className="row-actions"><button type="button" className="primary-button" disabled={busy} onClick={() => void remove()}>Löschung bestätigen</button>
        <button type="button" className="outline-button" disabled={busy} onClick={() => setDeleting(null)}>Abbrechen</button></div>
    </div></div>}
  </section>;
}
