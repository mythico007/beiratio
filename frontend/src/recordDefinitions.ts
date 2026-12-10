import { alphabetic, type AppSettings, type Area, type CommunityChoice, type Rights } from "./api";
import { definitions, documentAreas, isArea, type Definition, type MeetingAppointmentChoice, type Row, type Section } from "./appModel";
import { companyContacts, displayTrades, documentChoice } from "./appCommon";
import type { Assignee } from "./AssigneeSelect";

export type DefinitionContext = {
  allowed: (area: Area, action: keyof Rights) => boolean;
  settings: AppSettings | null;
  communities: CommunityChoice[];
  contractors: Row[];
  documents: Row[];
  assignees: Assignee[];
  meetingAppointments: MeetingAppointmentChoice[];
};

export function buildDefinition(section: Section, editing: Row | null, context: DefinitionContext): Definition | null {
  const { allowed, settings, communities, contractors, documents, assignees, meetingAppointments } = context;
  const uniqueMeetingAppointments = [...new Map(meetingAppointments.map(appointment => [appointment.id, appointment])).values()];
  const baseDefinition = (isArea(section) && section !== "projects" && section !== "reports" && section !== "appointments" && section !== "meters") || section === "users" ? definitions[section] : null;
  return baseDefinition ? {
    ...baseDefinition,
    columns: [...baseDefinition.columns,
      ...(section === "events" && allowed("contractors", "view") ? [{ key: "contractor_id", label: "Firma" }, { key: "contractor_contact_id", label: "Ansprechpartner" }] : []),
      ...(documentAreas.includes(section) && allowed("documents", "view") ? [{ key: "document_ids", label: "Dokumente" }] : [])],
    fields: [...baseDefinition.fields, ...(documentAreas.includes(section) && allowed("documents", "view") ? [{ key: "document_ids", label: "Dokumente verknüpfen", type: "multiselect" }] : [])].filter((field) => !(editing && (field.type === "file" || field.key === "onedrive_url")) && !(field.key === "onedrive_url" && !settings?.onedrive_enabled) && (field.key !== "contractor_id" && field.key !== "contractor_contact_id" || allowed("contractors", "view")) && (field.key !== "appointment_id" || allowed("appointments", "view"))).map((field) => {
      if (field.key === "onedrive_url" && settings?.onedrive_auth_mode === "personal") return {
        ...field, type: "text", label: "OneDrive-Dateipfad (z. B. WEG/Protokoll.pdf)",
      };
      if (section === "documents" && field.key === "file") return {
        ...field, label: `Datei vom Gerät (maximal ${settings?.document_upload_limit_mib ?? 50} MiB)`,
      };
      if (((section === "documents" || section === "items") && field.key === "category") || (section === "contractors" && field.key === "trades")) {
        const existing = editing?.[field.key];
        const choices = field.key === "trades" ? settings?.trades : section === "items" ? settings?.item_categories : settings?.categories;
        return { ...field, options: Array.from(new Set([...(choices ?? []), ...(Array.isArray(existing) ? existing.map(String) : existing ? [String(existing)] : [])])).sort(alphabetic) };
      }
      if (section === "items" && field.key === "status") {
        const existing = editing?.status;
        return { ...field, options: [
          ...(settings?.item_statuses ?? []), ...(existing ? [String(existing)] : []),
        ].filter((option, index, options) => options.indexOf(option) === index).sort(alphabetic),
        defaultOption: settings?.item_statuses[0] };
      }
      if (section === "meetings" && field.key === "status") {
        const options = [...(settings?.meeting_statuses ?? []), ...(editing?.status ? [String(editing.status)] : [])];
        return { ...field, options: [...new Set(options)], defaultOption: settings?.meeting_statuses[0] };
      }
      if (section === "meetings" && field.key === "community_id") return {
        ...field, options: communities.map((community) => String(community.id)),
        optionLabels: Object.fromEntries(communities.map((community) => [String(community.id), community.name])),
      };
      if (section === "meetings" && field.key === "appointment_id") return {
        ...field,
        options: ["", ...uniqueMeetingAppointments.map((appointment) => appointment.id)],
        optionLabels: Object.fromEntries([
          ["", "Kein Kalendertermin"],
          ...uniqueMeetingAppointments.map((appointment) => [
            appointment.id,
            `${new Date(appointment.start).toLocaleString("de-DE")} · ${appointment.title} (${appointment.calendar})`,
          ]),
          ...(editing?.appointment_id && !uniqueMeetingAppointments.some((appointment) => appointment.id === editing.appointment_id)
            ? [[String(editing.appointment_id), String(editing.appointment_title ?? "Verknüpfter Termin")]] : []),
        ]),
      };
      if (field.key === "community_ids") return {
        ...field, options: communities.map((community) => String(community.id)),
        optionLabels: Object.fromEntries(communities.map((community) => [String(community.id), community.name])),
      };
      if (field.key === "contractor_id") {
        const available = [...contractors].filter((contractor) => !contractor.inactive || Number(contractor.id) === Number(editing?.contractor_id))
          .sort((left, right) => alphabetic(String(left.name), String(right.name)));
        return {
          ...field, options: ["", ...available.map((contractor) => String(contractor.id))],
          optionLabels: Object.fromEntries([["", "Keine Verknüpfung"], ...available.map((contractor) => [String(contractor.id), `${contractor.name}${contractor.inactive ? " [inaktiv]" : ""} (${displayTrades(contractor)})`])]),
        };
      }
      if (field.key === "contractor_contact_id") {
        const contacts = contractors.flatMap((contractor) =>
          companyContacts(contractor.contacts).map((contact) => ({
            id: String(contact.id ?? ""),
            contractorId: String(contractor.id),
            name: contact.name,
          })));
        return {
          ...field,
          contactOptions: contacts.filter((contact) => contact.id),
        };
      }
      if (field.key === "document_ids") return {
        ...field, documents: documents.map(documentChoice),
      };
      if (field.key === "assignee") return { ...field, type: "assignee", users: assignees };
      return field;
    }),
  } : null;
}
