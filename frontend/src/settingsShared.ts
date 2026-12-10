import { type SecuritySection } from "./SecurityAdmin";
import { alphabetic, type Community, type Rights, type User } from "./api";

export const roleLabels: Record<User["role"], string> = {
  admin: "Administrator", board: "Beirat", owner: "Eigentümer", viewer: "Leser",
};
export const actions: Record<keyof Rights, string> = { view: "Ansehen", create: "Einfügen", edit: "Bearbeiten", delete: "Löschen" };
export const communityFields: { key: Exclude<keyof Community, "id" | "active" | "waste_calendar" | "reminders" | "buildings" | "meter_types" | "installation_locations">; label: string; required?: boolean; maxLength: number; type?: string }[] = [
  { key: "name", label: "Name der WEG", required: true, maxLength: 180 },
  { key: "short_name", label: "Kurzbezeichnung der WEG", maxLength: 60 },
  { key: "meeting_appointment_marker", label: "Terminauswahl im Besprechungsplaner – Titel enthält", maxLength: 120 },
  { key: "meeting_appointment_category", label: "Terminauswahl im Besprechungsplaner – Kalenderkategorie", maxLength: 120 },
  { key: "street", label: "Straße und Hausnummer", maxLength: 180 },
  { key: "postal_code", label: "Postleitzahl", maxLength: 20 },
  { key: "city", label: "Ort", maxLength: 120 },
  { key: "country", label: "Land", maxLength: 80 },
  { key: "total_ownership_share", label: "Gesamtzahl Miteigentumsanteile (MEAT)", maxLength: 20, type: "number" },
  { key: "total_usable_area", label: "Gesamt-Nutzfläche (m²)", maxLength: 20, type: "number" },
  { key: "total_land_area", label: "Grundstücksfläche (m²)", maxLength: 20, type: "number" },
  { key: "management_name", label: "Verwaltung – Firma / Name", maxLength: 180 },
  { key: "management_street", label: "Verwaltung – Straße und Hausnummer", maxLength: 180 },
  { key: "management_postal_code", label: "Verwaltung – Postleitzahl", maxLength: 20 },
  { key: "management_city", label: "Verwaltung – Ort", maxLength: 120 },
  { key: "management_phone", label: "Verwaltung – Firmennummer", maxLength: 80, type: "tel" },
  { key: "management_contact", label: "Verwaltung – Ansprechpartner", maxLength: 120 },
  { key: "management_mobile", label: "Verwaltung – Ansprechpartner – Telefonnummer", maxLength: 80, type: "tel" },
  { key: "management_email", label: "Verwaltung – E-Mail", maxLength: 255, type: "email" },
  { key: "management_website", label: "Verwaltung – Webadresse", maxLength: 2048, type: "url" },
  { key: "management_notes", label: "Verwaltung – Infos / Erreichbarkeit", maxLength: 10000, type: "textarea" },
];
export type SettingsSection = "overview" | "community" | "communities" | "permissions" | "categories" | "item-categories" | "item-statuses" | "meeting-statuses" | "contact-order" | "navigation" | "trades" | "waste-calendar" | "onedrive" | "data-transfer" | "document-upload" | "history" | "calendars" | "carddav" | "unit-import" | "branding" | SecuritySection;
export type CommunityUnitChoice = { id: number; number: string };

export function normalizeCommunity(community: Community): Community {
  return {
    ...community,
    buildings: (Array.isArray(community.buildings) ? community.buildings : []).map(building => ({
      ...building,
      unit_ids: Array.isArray(building?.unit_ids) ? building.unit_ids : [],
      special_values: Array.isArray(building?.special_values) ? building.special_values : [],
    })).sort((left, right) => alphabetic(left.name, right.name)),
    meter_types: (Array.isArray(community.meter_types) ? community.meter_types : []).map(meterType => ({
      ...meterType,
      units: Array.isArray(meterType?.units) ? meterType.units : [""],
    })).sort((left, right) => alphabetic(left.name, right.name)),
    installation_locations: (Array.isArray(community.installation_locations) ? community.installation_locations : []).slice().sort(alphabetic),
    waste_calendar: {
      ...community.waste_calendar,
      type_visibility_days: community.waste_calendar?.type_visibility_days ?? 30,
      show_types_without_pickup: community.waste_calendar?.show_types_without_pickup ?? true,
      type_styles: Array.isArray(community.waste_calendar?.type_styles) ? community.waste_calendar.type_styles : [],
      next_year_url: community.waste_calendar?.next_year_url ?? "",
      next_year_start_days: community.waste_calendar?.next_year_start_days ?? 184,
    },
  };
}
