export type User = {
  id: number;
  name: string;
  email: string;
  role: "admin" | "board" | "owner" | "viewer";
  active: boolean;
  community_ids: number[];
};

export const areas = {
  items: "Vorgänge", documents: "Dokumente", resolutions: "Beschlüsse",
  offers: "Angebote", inspections: "Prüfungen & Wartungen", contractors: "Handwerker & Firmen",
  projects: "Projekte",
  warranties: "Gewährleistungen", reports: "Berichte",
  events: "Ereignisnotizen",
  agenda: "Versammlungsplanung",
  meetings: "Besprechungsplaner",
  appointments: "Termine",
  units: "Eigentümer & Mieter",
  meters: "Zählerstände",
};
export type Area = keyof typeof areas;
export const permissionAreas = { ...areas, mail_imports: "E-Mail-Bearbeitung" };
export type PermissionArea = keyof typeof permissionAreas;
export const navigationLabels = { dashboard: "Übersicht", ...areas };
export type NavigationId = keyof typeof navigationLabels;
export const defaultNavigationOrder: NavigationId[] = [
  "dashboard", "items", "documents", "resolutions", "offers", "inspections",
  "contractors", "projects", "warranties", "events", "agenda", "meetings", "units", "meters", "reports", "appointments",
];
export type Rights = { view: boolean; create: boolean; edit: boolean; delete: boolean };
export type Permissions = Record<User["role"], Record<PermissionArea, Rights>>;
export type Community = {
  id: number; name: string; active?: boolean; short_name: string; meeting_appointment_marker: string; meeting_appointment_category: string; street: string; postal_code: string; city: string; country: string;
  total_ownership_share: number; total_usable_area: number; total_land_area: number;
  management_name: string; management_contact: string; management_street: string; management_postal_code: string;
  management_city: string; management_phone: string; management_mobile: string; management_email: string;
  management_website: string; management_notes: string;
  buildings: Building[]; meter_types: MeterType[]; installation_locations: string[];
  waste_calendar_url: string;
  waste_calendar: WasteCalendarSettings;
  reminders: { enabled: boolean; lead_days: number; user_ids: number[]; group_ids: number[] };
};
export type CommunitySelectorDisplay = "short" | "long" | "both";
export type BuildingSpecialValue = { name: string; type: "text" | "number" | "date"; value: string; unit: string };
export type Building = { name: string; unit_ids: number[]; special_values: BuildingSpecialValue[] };
export type MeterType = { name: string; units: string[] };
export type CommunityChoice = Pick<Community, "id" | "name" | "short_name"> & { active: boolean };
export type WasteCalendarSettings = {
  title: string; description: string; occurrences: number; display: "text" | "icon-text" | "icon"; show_location: boolean;
  type_visibility_days: number; show_types_without_pickup: boolean; type_styles: WasteTypeStyle[];
  next_year_url: string; next_year_start_days: number;
};
export type WasteIcon = "Trash2" | "Package" | "Leaf" | "Recycle" | "Truck" | "Shirt";
export type WasteTypeStyle = { name: string; icon: WasteIcon; color: string };
export type StatusColor = { background: string; text: string };
export type ItemStatusFilter = { name: string; statuses: string[] };
export type AppSettings = { categories: string[]; item_categories: string[]; item_statuses: string[]; item_filters: ItemStatusFilter[]; meeting_statuses: string[]; item_status_colors: Record<string, StatusColor>; meeting_status_colors: Record<string, StatusColor>; permissions: Permissions; trades: string[]; community: Community; navigation_order: NavigationId[]; onedrive_enabled: boolean; onedrive_auth_mode?: "application" | "personal"; document_upload_limit_mib?: number; community_selector_display: CommunitySelectorDisplay };

export function statusKind(value: string) {
  const lower = value.toLowerCase();
  return /überfällig|hoch|abgelehnt|deaktiviert|verworfen/.test(lower) ? "danger" : /offen|prüfung|wartet|zurückgestellt/.test(lower) ? "warning" : /erledigt|beschlossen|aktiv|umgesetzt|übernommen/.test(lower) ? "success" : "neutral";
}

export function defaultStatusColor(value: string): StatusColor {
  return {
    danger: { background: "#fff0ed", text: "#be6658" },
    warning: { background: "#fff6e7", text: "#aa7a31" },
    success: { background: "#eaf5ef", text: "#438464" },
    neutral: { background: "#f0f3f3", text: "#718087" },
  }[statusKind(value)];
}

const TOKEN_KEY = "weg-board-token";
const COMMUNITY_KEY = "weg-board-community";
export const alphabetic = (left: string, right: string) => left.localeCompare(right, "de", { sensitivity: "base", numeric: true });
export async function documentUploadLimit(request = api): Promise<number> {
  const result = await request<{ max_document_mib: number }>("/api/settings/document-upload");
  return Number.isInteger(result.max_document_mib) && result.max_document_mib >= 1 && result.max_document_mib <= 250
    ? result.max_document_mib : 50;
}

export async function validateDocumentUpload(file: File, request = api) {
  const limit = await documentUploadLimit(request);
  if (file.size > limit * 1024 * 1024) throw new Error(`Datei darf maximal ${limit} MiB (${(limit * 1024 * 1024).toLocaleString("de-DE")} Bytes) groß sein.`);
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export function getCommunityId() {
  const value = sessionStorage.getItem(COMMUNITY_KEY);
  return value ? Number(value) : null;
}

export function setCommunityId(value: number | null) {
  if (value === null) sessionStorage.removeItem(COMMUNITY_KEY);
  else sessionStorage.setItem(COMMUNITY_KEY, String(value));
}

export function authHeaders() {
  const headers = new Headers();
  const token = getToken();
  const community = getCommunityId();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (community !== null) headers.set("X-Community-ID", String(community));
  return headers;
}

export async function apiResponse(path: string, options: RequestInit = {}): Promise<Response> {
  const headers = authHeaders();
  new Headers(options.headers).forEach((value, key) => headers.set(key, value));
  if (options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const context = `${options.method || "GET"} ${path.split(/[?#]/)[0]}`;
  let response: Response;
  try {
    response = await fetch(path, { ...options, headers });
  } catch (failure) {
    const aborted = failure instanceof Error && failure.name === "AbortError";
    throw new Error(aborted
      ? `Anfrage wurde abgebrochen. [NET-002 · ${context}]`
      : `Keine Verbindung zu Beiratio. Netzwerk, Server und Reverse Proxy prüfen. [NET-001 · ${context}]`);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (response.status === 401) setToken(null);
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail.trim() : Array.isArray(detail) ? detail.map(entry => {
      const field = Array.isArray(entry?.loc) ? entry.loc.filter((value: string) => !["body", "query", "path"].includes(value)).join(".") : "";
      return typeof entry?.msg === "string" ? `${field ? `${field}: ` : ""}${entry.msg}` : "";
    }).filter(Boolean).join("; ") : "";
    const reasons: Record<number, string> = {
      400: "Ungültige Anfrage. Eingaben prüfen.",
      401: "Anmeldung abgelaufen oder ungültig. Bitte erneut anmelden.",
      403: "Keine Berechtigung für diese Aktion.",
      404: "Der angeforderte Eintrag oder API-Endpunkt wurde nicht gefunden.",
      409: "Speicherkonflikt. Den Eintrag neu laden und Änderungen prüfen.",
      413: "Anfrage ist zu groß. Dokumentgrenze in Admin-Einstellungen prüfen (1–250 MiB; Standard 50 MiB). Die Dokument-Uploadendpunkte vorgeschalteter Reverse Proxys müssen bis 251 MiB Anfragegröße erlauben.",
      422: "Eingaben konnten nicht validiert werden. Pflichtfelder und Dateiformat prüfen.",
      429: "Zu viele Anfragen. Bitte später erneut versuchen.",
      500: "Interner Serverfehler. Backend-Protokoll zum Zeitpunkt der Anfrage prüfen.",
      502: "Reverse Proxy erreicht das Backend nicht oder erhielt eine ungültige Antwort.",
      503: "Server vorübergehend nicht verfügbar. Backend und Reverse Proxy prüfen.",
      504: "Zeitüberschreitung beim Reverse Proxy. Backend-Erreichbarkeit und Proxy-Zeitlimits prüfen.",
    };
    throw new Error(`${message || reasons[response.status] || "Server hat die Anfrage abgelehnt; HTTP-Status und Serverprotokoll prüfen."} [HTTP ${response.status} · ${context}]`);
  }
  return response;
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await apiResponse(path, options);
  if (response.status === 204) return undefined as T;
  try { return await response.json() as T; }
  catch { throw new Error(`Server lieferte keine gültige JSON-Antwort. Backend und Proxy-Konfiguration prüfen. [RESPONSE-001 · HTTP ${response.status} · ${options.method || "GET"} ${path.split(/[?#]/)[0]}]`); }
}

export function errorMessage(error: unknown) {
  return error instanceof Error && error.message ? error.message : "Nicht zuordenbarer Oberflächenfehler. Browserkonsole auf technische Details prüfen. [CLIENT-001]";
}
