import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, Edit3, Plus, Trash2, Users, X } from "lucide-react";
import { alphabetic, api, errorMessage, type Rights } from "./api";
import { formatOwnershipShare } from "./appCommon";
import { CarddavContacts, contactAssignmentLabel, contactFirstName, contactPhoneNumbers, type Contact, type Kind } from "./CarddavContacts";
import { PhoneNumber, phoneLink } from "./PhoneNumber";
import { ReportsPage } from "./ReportsPage";
import { SortableTable, orderTableCells, useTableColumnOrder } from "./SortableTable";

type Unit = {
  id: number; number: string; ownership_share: string; ownership_share_denominator: string | null; square_meters: string; rented: boolean;
  location: string; cellar: string; notes: string; owner_contact_id: number | null; tenant_contact_id: number | null;
  owner_contact_ids?: number[]; tenant_contact_ids?: number[];
  owner_name: string; owner_email: string; owner_phone: string; owner_address: string;
  tenant_name: string; tenant_email: string; tenant_phone: string; tenant_address: string; updated_at: string;
};
const empty = {
  number: "", ownership_share: "0", ownership_share_denominator: null as string | null, square_meters: "0", rented: false, location: "", cellar: "", notes: "",
  owner_contact_id: null, tenant_contact_id: null, owner_name: "", owner_email: "", owner_phone: "", owner_address: "",
  tenant_name: "", tenant_email: "", tenant_phone: "", tenant_address: "",
};
type Draft = Omit<typeof empty, "owner_contact_id" | "tenant_contact_id"> & { owner_contact_id: number | null; tenant_contact_id: number | null };
function writable(unit: Unit): Draft {
  return Object.fromEntries(Object.keys(empty).map(key => [key, unit[key as keyof Unit]])) as Draft;
}
const number = (value: string) => Number(value).toLocaleString("de-DE", { maximumFractionDigits: 4 });
function shareValue(unit: Unit) {
  return Number(unit.ownership_share) / (unit.ownership_share_denominator == null ? 1 : Number(unit.ownership_share_denominator));
}
const noRights: Rights = { view: false, create: false, edit: false, delete: false };
function contactIds(unit: Unit, kind: "owners" | "tenants") {
  const prefix = kind === "owners" ? "owner" : "tenant";
  return unit[`${prefix}_contact_ids`] ?? (unit[`${prefix}_contact_id`] ? [unit[`${prefix}_contact_id`]!] : []);
}
function contactNames(unit: Unit, contacts: Contact[], kind: "owners" | "tenants") {
  if (kind === "tenants" && !unit.rented) return "-";
  const ids = contactIds(unit, kind);
  const names = ids.map(id => contacts.find(contact => contact.id === id && contact.kind === kind && !contact.deleted))
    .filter((contact): contact is Contact => Boolean(contact)).map(contact => contact.name || contactAssignmentLabel(contact)).join(", ");
  return names || (kind === "owners" ? unit.owner_name || "—" : ids.length ? unit.tenant_name || "unbekannt" : "unbekannt");
}
function matchesFilter(unit: Unit, contacts: Contact[], filter: string) {
  return [unit.number, contactNames(unit, contacts, "owners"), contactNames(unit, contacts, "tenants"), unit.cellar, unit.notes, unit.location,
    formatOwnershipShare(unit.ownership_share, unit.ownership_share_denominator), formatOwnershipShare(unit.ownership_share, unit.ownership_share_denominator).replace(",", ".")]
    .join(" ").toLocaleLowerCase().includes(filter.toLocaleLowerCase());
}
function UnitContacts({ unit, contacts, kind }: { unit: Unit; contacts: Contact[]; kind: "owners" | "tenants" }) {
  const ids = contactIds(unit, kind);
  const assigned = ids.map(id => contacts.find(contact => contact.id === id && contact.kind === kind && !contact.deleted))
    .filter((contact): contact is Contact => Boolean(contact));
  const phone = unit[kind === "owners" ? "owner_phone" : "tenant_phone"];
  const phones = new Map<string, { value: string; mobile: boolean; contacts: Set<number> }>();
  for (const contact of assigned) {
    for (const number of contactPhoneNumbers(contact)) {
      const key = phoneLink(number.value);
      const existing = phones.get(key);
      if (existing) existing.contacts.add(contact.id);
      else phones.set(key, { ...number, contacts: new Set([contact.id]) });
    }
  }
  return <><div>{contactNames(unit, contacts, kind)}</div>
    {(kind === "owners" || unit.rented && ids.length > 0) && <div className="unit-contact-phones">
      {[...phones].map(([key, phone]) => {
        const person = assigned.length > 1 && phone.contacts.size === 1
          ? contactFirstName(assigned.find(contact => phone.contacts.has(contact.id)) ?? assigned[0])
          : undefined;
        return <span key={key}><PhoneNumber value={phone.value} mobile={phone.mobile} />{person ? ` (${person})` : ""}</span>;
      })}
      {!assigned.length && phone && <PhoneNumber value={phone} />}
    </div>}
  </>;
}

export function UnitsWorkspace({ rights, reportRights, refreshKey, onChanged, onLeaveGuardChange }: {
  rights: Rights; reportRights: Rights; refreshKey: number; onChanged: () => void;
  onLeaveGuardChange?: (guard: (() => boolean) | null) => void;
}) {
  const [units, setUnits] = useState<Unit[]>([]);
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<number[]>([]);
  const [editing, setEditing] = useState<Unit | "new" | null>(null);
  const [draft, setDraft] = useState<Draft>(empty);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [contactTarget, setContactTarget] = useState<{ kind: Kind; id?: number; createNew?: boolean; key: number } | null>(null);
  const [showContacts, setShowContacts] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [sort, setSort] = useState<"number" | "ownership_share" | "square_meters" | "owner_name" | "tenant_name">("number");
  const [descending, setDescending] = useState(false);
  const contactEditor = useRef<HTMLElement>(null);
  const dirtyUnits = useRef(new Set<number>());
  const dirtyContact = useRef(false);
  const initialDraft = useRef(empty as Draft);
  const dirtyDraft = useRef(false);
  dirtyDraft.current = editing !== null && JSON.stringify(draft) !== JSON.stringify(initialDraft.current);
  const confirmLeave = useCallback(() => !(dirtyUnits.current.size || dirtyContact.current || dirtyDraft.current)
    || window.confirm("Ungespeicherte Änderungen gehen verloren. Ohne Speichern fortfahren?"), []);
  useEffect(() => {
    onLeaveGuardChange?.(confirmLeave);
    return () => onLeaveGuardChange?.(null);
  }, [onLeaveGuardChange, confirmLeave]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirtyUnits.current.size || dirtyContact.current || dirtyDraft.current) {
        event.preventDefault(); event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  useEffect(() => {
    if (contactTarget && !contactTarget.id && !contactTarget.createNew) contactEditor.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [contactTarget]);
  useEffect(() => {
    let active = true;
    Promise.all([api<Unit[]>("/api/units"), api<Contact[]>("/api/contacts?kind=owners"), api<Contact[]>("/api/contacts?kind=tenants")])
      .then(([rows, owners, tenants]) => { if (active) { setUnits(rows); setContacts([...owners, ...tenants]); setLoaded(true); } })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [refreshKey, refresh]);
  function changed() {
    setRefresh(value => value + 1);
    onChanged();
  }
  function edit(unit: Unit | "new") {
    const next = unit === "new" ? empty : {
      ...writable(unit), ownership_share: formatOwnershipShare(unit.ownership_share, unit.ownership_share_denominator),
      ownership_share_denominator: null,
    };
    initialDraft.current = next;
    setEditing(unit); setDraft(next); setError("");
  }
  function closeEditor() {
    if (dirtyDraft.current && !window.confirm("Ungespeicherte Änderungen der Einheit gehen verloren. Ohne Speichern schließen?")) return;
    setEditing(null);
  }
  function confirmAssignments(id?: number) {
    return !(id === undefined ? dirtyUnits.current.size : dirtyUnits.current.has(id))
      || window.confirm("Ungespeicherte Kontaktzuordnungen werden nicht gespeichert und können verloren gehen. Ohne Speichern fortfahren?");
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    if (editing !== "new" && !confirmAssignments(editing.id)) return;
    setBusy(true); setError("");
    try {
      const { owner_contact_id, tenant_contact_id, ...structure } = draft;
      const saved = await api<Unit>(editing === "new" ? "/api/units" : `/api/units/${editing.id}`, {
        method: editing === "new" ? "POST" : "PATCH", body: JSON.stringify(editing === "new"
          ? { ...structure, owner_contact_id, tenant_contact_id } : structure),
      });
      setUnits(current => editing === "new" ? [...current, saved] : current.map(unit => unit.id === saved.id ? saved : unit));
      setEditing(null); changed();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function assign(unit: Unit, owner: string[], tenant: string[]) {
    setBusy(true); setError("");
    try {
      const saved = await api<Unit>(`/api/units/${unit.id}`, { method: "PATCH", body: JSON.stringify({
        ...writable(unit), owner_contact_ids: owner.filter(Boolean).map(Number), tenant_contact_ids: tenant.filter(Boolean).map(Number),
      }) });
      setUnits(current => current.map(row => row.id === saved.id ? saved : row));
      dirtyUnits.current.delete(unit.id);
      setExpanded(current => current.filter(id => id !== unit.id));
      changed();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function remove(unit: Unit) {
    if (!window.confirm(`Einheit „${unit.number}“ löschen? Die Adressbuchkontakte bleiben erhalten.`)) return;
    setBusy(true); setError("");
    try { await api(`/api/units/${unit.id}`, { method: "DELETE" }); changed(); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  async function editLegacyContact(unit: Unit, kind: "owners" | "tenants") {
    if (!confirmAssignments(unit.id)) return;
    const prefix = kind === "owners" ? "owner" : "tenant";
    const escape = (value: string) => value.replace(/\\/g, "\\\\").replace(/\r\n|\r|\n/g, "\\n").replace(/;/g, "\\;").replace(/,/g, "\\,");
    setBusy(true); setError("");
    try {
      const contact = await api<Contact>("/api/contacts", { method: "POST", body: JSON.stringify({
        kind, unit_id: unit.id, vcard: [
          "BEGIN:VCARD", "VERSION:3.0", `FN:${escape(unit[`${prefix}_name`] || "Kontakt")}`,
          `EMAIL:${escape(unit[`${prefix}_email`])}`, `TEL:${escape(unit[`${prefix}_phone`])}`,
          `ADR:;;${escape(unit[`${prefix}_address`])};;;;`, "END:VCARD", "",
        ].join("\r\n"),
      }) });
      openContacts(kind, contact.id); changed();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }
  function openContacts(kind: Kind, id?: number, createNew = false) {
    setContactTarget(current => ({ kind, id, createNew, key: (current?.key ?? 0) + 1 })); setShowContacts(true);
  }
  return <div className="collection-page">
    <div className="page-heading"><div><div className="heading-icon"><Users size={20} /></div>
      <h1>Eigentümer & Mieter</h1><p>{units.length} Einheiten. Details aufklappen, Adressen pflegen und Kontakte den Einheiten zuordnen.</p></div>
      {rights.create && <button className="primary-button" disabled={busy} onClick={() => edit("new")}><Plus size={16} />Einheit hinzufügen</button>}
    </div>
    <div className="row-actions">
      {rights.create && <>
        <button type="button" className="outline-button" disabled={busy} onClick={() => openContacts("owners", undefined, true)}><Plus size={16} />Eigentümer anlegen</button>
        <button type="button" className="outline-button" disabled={busy} onClick={() => openContacts("tenants", undefined, true)}><Plus size={16} />Mieter anlegen</button>
      </>}
      <button type="button" className="outline-button" disabled={busy} onClick={() => openContacts("owners")}>Eigentümer verwalten</button>
      <button type="button" className="outline-button" disabled={busy} onClick={() => openContacts("tenants")}>Mieter verwalten</button>
    </div>
    {error && !editing && <p className="form-error" role="alert">{error}</p>}
    {editing && <div className="modal-backdrop" onMouseDown={event => { if (!busy && event.target === event.currentTarget) closeEditor(); }}>
      <form className="record-modal" role="dialog" aria-modal="true" aria-label={editing === "new" ? "Einheit hinzufügen" : `Einheit ${editing.number} bearbeiten`} onSubmit={save}>
      <div className="modal-heading">
        <h2>{editing === "new" ? "Einheit hinzufügen" : `Einheit ${editing.number} bearbeiten`}</h2>
        <button type="button" className="icon-button" disabled={busy} onClick={closeEditor} aria-label="Schließen" title="Schließen"><X size={18} /></button>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <fieldset className="modal-fields" disabled={busy}>
        <label className="form-label">Name/ID der Einheit<input autoFocus required maxLength={80} value={draft.number} onChange={event => setDraft({ ...draft, number: event.target.value })} /></label>
        <label className="form-label">Miteigentumsanteile (MEAT)<input aria-label="Miteigentumsanteile (MEAT)" required type="text" maxLength={80} placeholder="16,3/1000" value={draft.ownership_share} onChange={event => setDraft({ ...draft, ownership_share: event.target.value })} />
          <span>Zahl oder Bruch (Zähler/Nenner); der Nenner muss größer als null sein.</span></label>
        <label className="form-label">Fläche (m²)<input required type="number" min={0} max={100000} step="0.01" value={draft.square_meters} onChange={event => setDraft({ ...draft, square_meters: event.target.value })} /></label>
        <label className="form-label">Lage<input maxLength={180} value={draft.location} onChange={event => setDraft({ ...draft, location: event.target.value })} /></label>
        <label className="form-label">Kellerkennzeichnung<input maxLength={180} value={draft.cellar} onChange={event => setDraft({ ...draft, cellar: event.target.value })} /></label>
        <label className="form-label">Bemerkungen<textarea aria-label="Bemerkungen" maxLength={10000} rows={3} value={draft.notes} onChange={event => setDraft({ ...draft, notes: event.target.value })} /></label>
        <label className="checkbox-label"><input type="checkbox" checked={draft.rented} onChange={event => setDraft({ ...draft, rented: event.target.checked })} />Vermietet</label>
      </fieldset>
      <div className="modal-footer">
        <button type="button" className="outline-button" disabled={busy} onClick={closeEditor}>Abbrechen</button>
        <button type="submit" className="primary-button" disabled={busy}>{busy ? "Wird gespeichert …" : "Speichern"}</button>
      </div>
    </form></div>}
    <section className="panel table-panel">
      <label className="form-label">Einheiten durchsuchen<input value={filter} disabled={busy} onChange={event => {
        const next = event.target.value;
        if (units.some(unit => dirtyUnits.current.has(unit.id) && !matchesFilter(unit, contacts, next)) && !confirmAssignments()) return;
        setFilter(next);
      }} /></label>
      <div className="row-actions"><label className="form-label">Sortieren nach<select aria-label="Sortieren nach" value={sort} onChange={event => setSort(event.target.value as typeof sort)}>
        <option value="number">Einheit</option><option value="ownership_share">MEAT</option><option value="square_meters">QM</option><option value="owner_name">Eigentümer</option><option value="tenant_name">Mieter</option>
      </select></label><label className="checkbox-label"><input type="checkbox" checked={descending} onChange={event => setDescending(event.target.checked)} />Absteigend</label></div>
      <div className="table-scroll"><SortableTable storageKey="units-workspace" sortable={false}><thead><tr><th>Einheit</th><th>MEAT</th><th>QM</th><th>Eigentümer</th><th>Mieter</th>{rights.edit && <th aria-label="Aktionen" />}</tr></thead>
        <tbody>{units.filter(unit => matchesFilter(unit, contacts, filter))
          .sort((a, b) => (sort === "ownership_share" ? shareValue(a) - shareValue(b)
            : sort === "square_meters" ? Number(a[sort]) - Number(b[sort])
              : sort === "owner_name" || sort === "tenant_name" ? alphabetic(contactNames(a, contacts, sort === "owner_name" ? "owners" : "tenants"), contactNames(b, contacts, sort === "owner_name" ? "owners" : "tenants"))
                : alphabetic(a[sort], b[sort])) * (descending ? -1 : 1)).map(unit =>
          <UnitRow key={`${unit.id}-${unit.updated_at}`} unit={unit} contacts={contacts} expanded={expanded.includes(unit.id)}
            busy={busy} rights={rights} onToggle={() => setExpanded(current => current.includes(unit.id) ? current.filter(id => id !== unit.id) : [...current, unit.id])}
            onAssign={(owner, tenant) => void assign(unit, owner, tenant)} onEdit={() => edit(unit)} onDelete={() => void remove(unit)}
            onLegacyContact={kind => void editLegacyContact(unit, kind)}
            onDirtyChange={dirty => { if (dirty) dirtyUnits.current.add(unit.id); else dirtyUnits.current.delete(unit.id); }}
            onContact={contact => openContacts(contact.kind, contact.id)} />
        )}</tbody></SortableTable></div>
      {!loaded && <p>Einheiten werden geladen …</p>}
      {loaded && !units.length && <p>Noch keine Einheiten vorhanden. Stammdaten können in den Einstellungen als CSV importiert werden.</p>}
    </section>
    <section className="panel settings-panel" ref={contactEditor}>
      <button type="button" className="outline-button" aria-expanded={showContacts} onClick={() => { setShowContacts(!showContacts); setContactTarget(null); }}>Eigentümer- und Mieteradressbücher {showContacts ? "schließen" : "öffnen"}</button>
      {showContacts && <CarddavContacts key={contactTarget ? `${contactTarget.kind}-${contactTarget.key}` : "books"} unitRights={rights} contractorRights={noRights}
        kinds={["owners", "tenants"]} initialKind={contactTarget?.kind} initialContactId={contactTarget?.id} createNew={contactTarget?.createNew}
        onBeforeChange={() => confirmAssignments()} onDirtyChange={dirty => { dirtyContact.current = dirty; }} onChanged={changed} />}
    </section>
    {reportRights.view && <details className="panel settings-panel"><summary>Einheiten mit Berichtsvorlage ausdrucken</summary>
      <ReportsPage scopeArea="units" onChanged={onChanged} />
    </details>}
  </div>;
}

function UnitRow({ unit, contacts, expanded, busy, rights, onToggle, onAssign, onEdit, onDelete, onContact, onLegacyContact, onDirtyChange }: {
  unit: Unit; contacts: Contact[]; expanded: boolean; busy: boolean; rights: Rights; onToggle: () => void;
  onAssign: (owner: string[], tenant: string[]) => void; onEdit: () => void; onDelete: () => void; onContact: (contact: Contact) => void;
  onLegacyContact: (kind: "owners" | "tenants") => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const columnOrder = useTableColumnOrder();
  const selections = (kind: "owners" | "tenants") => {
    const ids = contactIds(unit, kind);
    return ids.length ? ids.map(String) : [""];
  };
  const [owner, setOwner] = useState(selections("owners"));
  const [tenant, setTenant] = useState(selections("tenants"));
  const dirty = JSON.stringify(owner.filter(Boolean).map(Number)) !== JSON.stringify(contactIds(unit, "owners"))
    || JSON.stringify(tenant.filter(Boolean).map(Number)) !== JSON.stringify(contactIds(unit, "tenants"));
  useEffect(() => {
    onDirtyChange(dirty);
    return () => onDirtyChange(false);
  }, [dirty, onDirtyChange]);
  return <>
    <tr>{orderTableCells([<td key="number"><button type="button" className="text-button" aria-expanded={expanded} onClick={onToggle}>
      {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}{unit.number}</button></td>
      , <td key="share" data-sort-value={shareValue(unit)}>{formatOwnershipShare(unit.ownership_share, unit.ownership_share_denominator)}</td>, <td key="area" data-sort-value={Number(unit.square_meters)}>{number(unit.square_meters)}</td>,
      <td key="owners"><UnitContacts unit={unit} contacts={contacts} kind="owners" /></td>, <td key="tenants"><UnitContacts unit={unit} contacts={contacts} kind="tenants" /></td>,
      rights.edit && <td key="actions" data-label="Aktionen"><div className="row-actions">
        <button type="button" className="download-link" disabled={busy} onClick={onEdit}
          title="Bearbeiten" aria-label={`Einheit ${unit.number} bearbeiten`}><Edit3 size={17} /></button>
      </div></td>], columnOrder)}
    </tr>
    {expanded && <tr><td colSpan={rights.edit ? 6 : 5}><div className="settings-panel">
      <p>Lage: {unit.location || "—"} · Keller: {unit.cellar || "—"} · {unit.rented ? "Vermietet" : "Nicht vermietet"}</p>
      {unit.notes && <p className="event-note-text">{unit.notes}</p>}
      {dirty && <p role="status">Ungespeicherte Kontaktzuordnungen. Bitte „Zuordnung speichern“ verwenden.</p>}
      <div className="modal-fields">{([["owners", "Eigentümer", owner, setOwner, "owner"], ["tenants", "Mieter", tenant, setTenant, "tenant"]] as const).map(([kind, label, selected, setSelected, prefix]) => {
        if (kind === "tenants" && !unit.rented) return null;
        const choices = contacts.filter(entry => entry.kind === kind && !entry.deleted)
          .sort((left, right) => alphabetic(contactAssignmentLabel(left), contactAssignmentLabel(right)));
        return <section key={kind}>
          {selected.map((value, position) => {
            const contact = choices.find(entry => entry.id === Number(value));
            const selectionLabel = `${label}${position ? ` ${position + 1}` : ""} zuordnen`;
            return <div key={position} className="settings-panel">
              <label className="form-label">{selectionLabel}<select aria-label={selectionLabel} value={value} disabled={busy || !rights.edit}
                onChange={event => setSelected(current => current.map((id, index) => index === position ? event.target.value : id))}>
                <option value="">Keine Zuordnung</option>
                {value && !contact && <option value={value}>Kontakt nicht verfügbar (#{value})</option>}
                {choices.filter(entry => !selected.includes(String(entry.id)) || value === String(entry.id)).map(entry =>
                  <option key={entry.id} value={entry.id}>{contactAssignmentLabel(entry)}</option>)}
              </select></label>
              {rights.edit && <button type="button" className="text-button" disabled={busy} aria-label={`${label}zuordnung ${position + 1} entfernen`}
                onClick={() => setSelected(current => current.length > 1 ? current.filter((_, index) => index !== position) : [""])}><X size={16} />Zuordnung entfernen</button>}
              {contact ? <><dl>{contact.properties.filter(property => !["VERSION", "UID", "REV", "PHOTO", "LOGO"].includes(property.name)).map((property, index) =>
                <div key={index}><dt>{property.name}{property.parameters}</dt><dd className="event-note-text">{property.value.replace(/\\n/gi, "\n").replace(/\\([,;\\])/g, "$1").replace(/;/g, " · ")}</dd></div>)}</dl>
                <button type="button" className="outline-button" onClick={() => onContact(contact)}>Adresse öffnen / bearbeiten</button></> :
                !value && position === 0 && <><p>{[unit[`${prefix}_name`], unit[`${prefix}_address`], unit[`${prefix}_email`], unit[`${prefix}_phone`]].filter(Boolean).join(" · ") || "Kein Kontakt zugeordnet. Kontakte oben anlegen oder im Adressbuch synchronisieren."}</p>
                  {unit[`${prefix}_name`] && !contactIds(unit, kind).length && rights.create && rights.edit && <button type="button" className="outline-button" disabled={busy}
                    onClick={() => onLegacyContact(kind)}>Adresse ins Adressbuch übernehmen / bearbeiten</button>}</>}
            </div>;
          })}
          {rights.edit && <button type="button" className="outline-button" disabled={busy || selected.includes("") || selected.length >= choices.length}
            onClick={() => setSelected(current => [...current, ""])}><Plus size={16} />Weiteren {label} zuordnen</button>}
        </section>;
      })}</div>
      <div className="row-actions">
        {rights.edit && <><button type="button" className="primary-button" disabled={busy} onClick={() => onAssign(owner, tenant)}>Zuordnung speichern</button>
          <button type="button" className="outline-button" disabled={busy} onClick={onEdit}><Edit3 size={16} />Einheit bearbeiten</button></>}
        {rights.delete && <button type="button" className="outline-button" disabled={busy} onClick={onDelete}><Trash2 size={16} />Einheit löschen</button>}
      </div>
    </div></td></tr>}
  </>;
}
