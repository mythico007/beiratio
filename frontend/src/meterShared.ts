import { api, errorMessage } from "./api";

export type Meter = {
  id: number;
  name: string;
  meter_number: string | null;
  meter_type: string;
  building: string;
  installation_location: string;
  unit: string;
  temperature_stale_hours: number;
  temperature_status?: "fresh" | "stale" | "no_data" | null;
  is_active: boolean;
  replaces_meter_id: number | null;
  replacement_date: string | null;
  replaced_at: string | null;
  latest_reading: number | null;
  latest_reading_date: string | null;
  latest_reading_time: string | null;
  latest_reading_offset?: string | null;
  latest_reading_ambiguous?: boolean;
};
export const currentTime = () => {
  const date = new Date();
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
};
export const formatReadingDateTime = (reading: Pick<Reading, "reading_date" | "reading_time"> & Partial<Pick<Reading, "reading_ambiguous" | "reading_offset">>) =>
  `${new Date(`${reading.reading_date}T00:00:00`).toLocaleDateString("de-DE")} ${reading.reading_time.slice(0, 5)}${reading.reading_offset === null ? " (ungültige Messzeit)" : reading.reading_ambiguous ? ` (UTC ${reading.reading_offset})` : ""}`;
export function readingAge(date: string, time: string | null, offset?: string | null) {
  const measured = new Date(`${date}T${time || "00:00:00"}${offset || ""}`);
  const minutes = Math.floor((Date.now() - measured.getTime()) / 60000);
  if (!Number.isFinite(minutes)) return "Messzeit unbekannt";
  if (minutes < 0) return "Messzeit liegt in der Zukunft";
  if (minutes < 60) return `vor ${minutes} Min.`;
  if (minutes < 1440) return `vor ${Math.floor(minutes / 60)} Std.`;
  return `vor ${Math.floor(minutes / 1440)} Tagen`;
}
export type Photo = { id: number; original_filename: string };
export type Reading = {
  id: number;
  meter_id: number;
  reading_date: string;
  reading_time: string;
  reading_fold: number;
  reading_offset: string | null;
  reading_ambiguous: boolean;
  value: number;
  rollover_modulus?: number | null;
  previous_value: number | null;
  difference: number | null;
  created_by: string;
  is_replacement_reading: boolean;
  photos: Photo[];
};
export type Boundary = Pick<Reading, "id" | "reading_date" | "reading_time" | "reading_fold" | "value" | "rollover_modulus">;
export type Replacement = { new_meter_id: number; new_meter_number: string; end: Boundary; start: Boundary };
export type MeterOverview = {
  date_from: string;
  date_to: string;
  meters: {
    meter_id: number; name: string; meter_number: string; meter_type: string; building: string;
    installation_location: string; unit: string; difference: number | null; reading_intervals: number;
    segments: { meter_number: string; is_active: boolean; difference: number | null; reading_intervals: number }[];
  }[];
};
export type MeterForm = Pick<Meter, "name" | "meter_number" | "meter_type" | "building" | "installation_location" | "unit" | "temperature_stale_hours">;
export const isTemperature = (meter: Pick<Meter, "meter_type" | "unit">) => meter.unit === "°C" || meter.meter_type.toLocaleLowerCase().includes("temperatur");
export type MeterStatusFilter = "all" | "active" | "replaced";
export const emptyMeter: MeterForm = { name: "", meter_number: "", meter_type: "Strom", building: "", installation_location: "", unit: "kWh", temperature_stale_hours: 24 };
export const UNASSIGNED_BUILDING = "__unassigned__";
export const today = () => {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
};
export const number = (value: number | string) => Number(value).toLocaleString("de-DE", { maximumFractionDigits: 3 });
export const matchesBuildingFilter = (building: string, filter: string) => filter === ""
  || (filter === UNASSIGNED_BUILDING ? !building : building.toLocaleLowerCase() === filter.toLocaleLowerCase());

export async function saveWithDecreaseConfirmation<T>(path: string, method: string, body: FormData | Record<string, unknown>, confirmed = false): Promise<T | null> {
  const send = (allow: boolean) => {
    if (body instanceof FormData) {
      body.set("confirm_decrease", String(allow));
      return api<T>(path, { method, body });
    }
    return api<T>(path, { method, body: JSON.stringify({ ...body, confirm_decrease: allow }) });
  };
  try { return await send(confirmed); }
  catch (failure) {
    if (confirmed || !errorMessage(failure).includes("Der Zählerstand fällt")) throw failure;
    if (!window.confirm("Der Zählerstand fällt gegenüber einer benachbarten Ablesung. Trotzdem speichern?")) return null;
    return send(true);
  }
}
