import { FormEvent, useState } from "react";
import { Check, Plus, Trash2, X } from "lucide-react";
import { getCommunityId, type Area } from "./api";
import { AssigneeSelect } from "./AssigneeSelect";
import { DocumentPicker } from "./DocumentPicker";

import { WorkItemPicker } from "./WorkItemLinks";
import { RecordLinksEditor } from "./RecordLinks";
import { CompanyContact, DatedNote, Row, MeetingAppointmentChoice, Field, Definition, contractorFieldGroups } from "./appModel";
import { contractorContacts, formatOwnershipShare } from "./appCommon";

export function RecordModal({ definition, initial, saving, onClose, onSubmit, canViewWorkItems, canCreateWorkItems, currentCommunityId, meetingAppointments }: {
  definition: Definition; initial: Row | null; saving: boolean; onClose: () => void; onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  canViewWorkItems: boolean; canCreateWorkItems: boolean;
  currentCommunityId: number | null; meetingAppointments: MeetingAppointmentChoice[];
}) {
  const editing = Boolean(initial?.id);
  const [selectedContractorId, setSelectedContractorId] = useState(String(initial?.contractor_id ?? ""));
  const [selectedContactId, setSelectedContactId] = useState(String(initial?.contractor_contact_id ?? ""));
  const [selectedMeetingCommunity, setSelectedMeetingCommunity] = useState(Number(initial?.community_id ?? currentCommunityId ?? ""));
  const fieldInput = (field: Field) => <FieldInput key={field.key} field={field} initial={initial} preserveImportedMail={definition.endpoint === "items" && editing}
    selectedMeetingCommunity={selectedMeetingCommunity} meetingAppointments={meetingAppointments}
    onCommunityChange={setSelectedMeetingCommunity}
      selectedContractorId={selectedContractorId} selectedContactId={selectedContactId}
      onContractorChange={(value) => { setSelectedContractorId(value); setSelectedContactId(""); }}
      onContactChange={setSelectedContactId} />;
  return <div className="modal-backdrop" onMouseDown={(event) => { if (!saving && event.target === event.currentTarget) onClose(); }}>  <form className={`record-modal${definition.endpoint === "contractors" ? " contractor-modal" : ""}`} role="dialog" aria-modal="true" aria-label={`${definition.singular} ${editing ? "bearbeiten" : "hinzufügen"}`} onSubmit={onSubmit}><div className="modal-heading"><div><span className="eyebrow">{editing ? "EINTRAG BEARBEITEN" : "NEUER EINTRAG"}</span><h2>{definition.singular} {editing ? "bearbeiten" : "hinzufügen"}</h2></div><button className="icon-button" type="button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>  <div className={`modal-fields${definition.endpoint === "contractors" ? " contractor-form" : ""}`}>
    {definition.endpoint === "contractors" ? contractorFieldGroups.map(group => {
      const fields = group.fields.map(key => definition.fields.find(field => field.key === key)).filter((field): field is Field => Boolean(field));
      return fields.length ? <section className="contractor-form-section" aria-label={group.title} key={group.title}>
        <h3>{group.title}</h3><div className="contractor-form-grid">{fields.map(field =>
          <div className="contractor-form-field" data-field={field.key} key={field.key}>{fieldInput(field)}</div>)}</div>
      </section> : null;
    }) : definition.fields.filter(field => !editing || field.key !== "document_ids").map(fieldInput)}
    {editing && definition.endpoint !== "users" && definition.endpoint !== "units" &&     <RecordLinksEditor area={definition.endpoint as Area} id={Number(initial?.id)}
          documents={definition.fields.find(field => field.key === "document_ids")?.documents} />}
    {!editing && canViewWorkItems && <WorkItemPicker initialIds={Array.isArray(initial?.work_item_ids) ? initial.work_item_ids.map(Number) : []}
      legacyNumbers={Array.isArray(initial?.work_item_numbers) ? initial.work_item_numbers.map(String) : initial?.work_item_number ? [String(initial.work_item_number)] : []}
      canCreate={!editing && canCreateWorkItems} defaultCreate={definition.endpoint === "offers" && !editing} />}
    </div><div className="modal-footer"><button className="outline-button" type="button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" type="submit" disabled={saving}><Check size={16} />{saving ? "Wird gespeichert …" : "Speichern"}</button></div></form></div>;
}

export function ContactListEditor({ initial }: { initial: CompanyContact[] }) {
  const [contacts, setContacts] = useState<CompanyContact[]>(initial.map((contact) => ({ ...contact })));
  function update(index: number, patch: Partial<CompanyContact>) {
    setContacts((current) => current.map((contact, position) => position === index ? { ...contact, ...patch } : contact));
  }
  return <fieldset className="trade-options wide-field contractor-contact-editor">
    <legend>Ansprechpartner</legend>
    <input type="hidden" name="contacts" value={JSON.stringify(contacts)} />
    {contacts.map((contact, index) => <div className="contact-editor-row" key={contact.id ?? `new-${index}`}>
      <label className="form-label">Name<input required maxLength={120} value={contact.name} onChange={(event) => update(index, { name: event.target.value })} /></label>
      <label className="form-label">Telefon<input type="tel" maxLength={80} value={contact.phone} onChange={(event) => update(index, { phone: event.target.value })} /></label>
      <label className="form-label">E-Mail<input type="email" maxLength={255} value={contact.email} onChange={(event) => update(index, { email: event.target.value })} /></label>
      <button className="icon-button" type="button" aria-label={`${contact.name || "Ansprechpartner"} entfernen`} title="Ansprechpartner entfernen" onClick={() => setContacts((current) => current.filter((_, position) => position !== index))}><Trash2 size={16} /></button>
    </div>)}
    <button className="outline-button" type="button" disabled={contacts.length >= 100} onClick={() => setContacts((current) => [...current, { name: "", phone: "", email: "" }])}><Plus size={16} />Ansprechpartner hinzufügen</button>
  </fieldset>;
}

export function DatedNotesEditor({ initial }: { initial: DatedNote[] }) {
  const [notes, setNotes] = useState(initial.map((note) => ({ ...note })));
  const today = new Date();
  const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return <fieldset className="trade-options wide-field contact-editor">
    <legend>Notizen zur Vorbereitung und zum Protokoll</legend>
    <input type="hidden" name="dated_notes" value={JSON.stringify(notes.filter((note) => note.text.trim()))} />
    {notes.map((note, index) => <div className="contact-editor-row" key={index}>
      <label className="form-label">Datum<input type="date" required value={note.date} onChange={(event) => setNotes((current) =>
        current.map((entry, position) => position === index ? { ...entry, date: event.target.value } : entry))} /></label>
      <label className="form-label wide-field">Notiz<textarea rows={2} maxLength={20000} value={note.text}
        onChange={(event) => setNotes((current) => current.map((entry, position) =>
          position === index ? { ...entry, text: event.target.value } : entry))} /></label>
      <button className="icon-button" type="button" aria-label="Notiz entfernen" title="Notiz entfernen"
        onClick={() => setNotes((current) => current.filter((_, position) => position !== index))}><Trash2 size={16} /></button>
    </div>)}
    <button className="outline-button" type="button" disabled={notes.length >= 100}
      onClick={() => setNotes((current) => [...current, { date: localDate, text: "" }])}><Plus size={16} />Datierte Notiz hinzufügen</button>
  </fieldset>;
}

export function FieldInput({ field, initial, selectedContractorId, selectedContactId, selectedMeetingCommunity, meetingAppointments, onCommunityChange, onContractorChange, onContactChange, preserveImportedMail = false }: {
  field: Field; initial: Row | null; selectedContractorId: string; selectedContactId: string;
  selectedMeetingCommunity: number; meetingAppointments: MeetingAppointmentChoice[];
  onCommunityChange: (value: number) => void; onContractorChange: (value: string) => void; onContactChange: (value: string) => void;
  preserveImportedMail?: boolean;
}) {
  const initialSelection = initial?.[field.key];
  const [selectedTrades, setSelectedTrades] = useState<string[]>(Array.isArray(initialSelection) ? initialSelection.map(String) : []);
  const today = new Date();
  const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  const defaultValue = field.key === "community_id" ? String(initial?.community_id ?? selectedMeetingCommunity)
  : field.key === "amount" && initial ? String(Number(initial.amount ?? 0) / 100)
    : field.key === "ownership_share" && initial ? formatOwnershipShare(String(initial.ownership_share ?? 0),
      initial.ownership_share_denominator == null ? null : String(initial.ownership_share_denominator))
    : initial ? String(initial[field.key] ?? "") : ["document_date", "event_date", "creation_date"].includes(field.key) ? localDate : field.defaultOption ?? field.options?.[0] ?? (field.key === "version" ? localDate.replace(/-/g, ".") : "");
  const label = field.key === "password" && initial ? "Neues Startpasswort (optional)" : field.label;
  const common = { name: field.key, required: field.key === "password" && initial ? false : field.required, maxLength: field.maxLength, minLength: field.key === "password" ? 12 : undefined, autoComplete: field.key === "password" ? "new-password" : undefined, defaultValue: field.type === "file" ? undefined : defaultValue, placeholder: field.type === "file" ? undefined : `${label} eingeben` };
  const appointmentChoices = field.key === "appointment_id"
    ? meetingAppointments.filter(appointment => appointment.community_id === selectedMeetingCommunity)
    : [];
  const appointmentOptions = field.key === "appointment_id" ? [
    "", ...new Set(appointmentChoices.map(appointment => appointment.id)),
    ...(initial?.appointment_id && !appointmentChoices.some(appointment => appointment.id === initial.appointment_id) ? [String(initial.appointment_id)] : []),
  ] : field.options;
  if (preserveImportedMail && field.key === "description") {
    const text = String(initial?.description ?? "");
    const match = /\r?\n\r?\n--- E-Mail [^\r\n]* ---\r?\nBetreff: [^\r\n]*\r?\nAbsender: [^\r\n]*\r?\n/.exec(text);
    if (match) return <label className="form-label wide-field">{label}
      <textarea {...common} defaultValue={text.slice(0, match.index)} rows={3} />
      <input type="hidden" name="imported_mail_sections" value={text.slice(match.index)} />
      <span>Importierte E-Mails werden in den Vorgangsdetails separat bearbeitet.</span>
    </label>;
  }
  if (field.key === "document_ids") return <DocumentPicker documents={field.documents ?? []} initialIds={Array.isArray(initialSelection) ? initialSelection.map(String) : []} />;
  if (field.key === "contractor_contact_id") return <label className="form-label">{label}<select name={field.key} value={selectedContactId} disabled={!selectedContractorId} onChange={(event) => onContactChange(event.target.value)}>
    <option value="">Kein Ansprechpartner</option>{field.contactOptions?.filter((contact) => contact.contractorId === selectedContractorId).map((contact) => <option key={contact.id} value={contact.id}>{contact.name}</option>)}
  </select></label>;
  if (field.type === "contacts") return <ContactListEditor initial={initial ? contractorContacts(initial) : []} />;
  if (field.type === "dated_notes") return <DatedNotesEditor initial={Array.isArray(initialSelection) ? initialSelection as DatedNote[] : []} />;
  if (field.type === "assignee") return <label className="form-label">{field.label}<AssigneeSelect users={field.users ?? []} name={field.key} value={String(initial?.[field.key] ?? "")} /></label>;
  if (field.type === "multiselect") return <fieldset className="trade-options wide-field"><legend>{field.label} (Mehrfachauswahl)</legend>
    {field.options?.map((option, index) => <label key={option} className="checkbox-label">
      <input name={field.key} type="checkbox" value={option} checked={selectedTrades.includes(option)}
        required={field.required && selectedTrades.length === 0 && index === 0}
        disabled={field.key === "community_ids" && field.required && Number(option) === getCommunityId()}
        onChange={(event) => setSelectedTrades((current) => event.target.checked ? [...current, option] : current.filter((entry) => entry !== option))} />{field.optionLabels?.[option] ?? option}
      {field.key === "community_ids" && field.required && Number(option) === getCommunityId() && <input type="hidden" name={field.key} value={option} />}
    </label>)}
  </fieldset>;
  if (field.type === "checkbox") return <label className="checkbox-label wide-field"><input name={field.key} type="checkbox" defaultChecked={Boolean(initial?.[field.key])} />{field.label}</label>;
  return <label className={`form-label ${field.type === "textarea" ? "wide-field" : ""}`}>{label}{field.type === "select" ? <select {...common} onChange={field.key === "contractor_id" ? (event) => onContractorChange(event.target.value) : field.key === "community_id" ? (event) => onCommunityChange(Number(event.target.value)) : undefined}>{appointmentOptions?.map((option) => <option key={option} value={option}>{field.optionLabels?.[option] ?? option}</option>)}</select> : field.type === "textarea" ? <textarea {...common} rows={3} /> : <input {...common} type={field.type ?? "text"} step={["amount", "square_meters"].includes(field.key) ? "0.01" : field.key === "ownership_share" ? "0.0001" : undefined} min={field.key === "amount" ? "0" : undefined} accept={field.type === "file" ? ".pdf,.docx,.xlsx,.jpg,.jpeg,.png" : undefined}
    onChange={field.type === "file" ? (event) => {
      const file = event.currentTarget.files?.[0];
      const name = event.currentTarget.form?.elements.namedItem("name");
      if (file && name instanceof HTMLInputElement) name.value = file.name;
    } : undefined} />}</label>;
}
