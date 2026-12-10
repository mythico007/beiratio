import { useEffect, useState, type FormEvent } from "react";
import { api, errorMessage, type MeterType, type Rights } from "./api";

export type MeterAlert = {
  rule_id: number; level: "ok" | "warning" | "critical" | "no_data"; check_type: string; check_label: string;
  meter_id: number; meter_name: string; meter_number: string | null; meter_type: string; building: string; unit: string;
  value: number | null; message: string; period_days: number; notify_email: boolean;
  partial: boolean; estimated: boolean; covered_days: number; previous_covered_days: number | null; measured_at: string | null;
};
type Rule = {
  id: number; name: string; scope: "meter" | "type"; meter_id: number | null; meter_label: string; meter_type: string;
  check_type: string; check_label: string; period_days: number; warn_threshold: number | null;
  critical_threshold: number | null; enabled: boolean; notify_email: boolean;
};
type RuleForm = {
  name: string; scope: "meter" | "type"; meter_id: string; meter_type: string; check_type: string; period_days: string;
  warn_threshold: string; critical_threshold: string; enabled: boolean; notify_email: boolean;
};
type MeterRef = { id: number; name: string; meter_number: string | null; is_active: boolean };

export const CHECKS: Record<string, { label: string; unit: string; hint: string }> = {
  consumption: { label: "Verbrauch im Zeitraum", unit: "Einheit des Zählers", hint: "Summe der Ablesedifferenzen im Zeitraum; Alarm bei Überschreitung." },
  daily: { label: "Verbrauch pro Tag", unit: "Einheit/Tag", hint: "Durchschnittlicher Tagesverbrauch im Zeitraum; Alarm bei Überschreitung." },
  increase: { label: "Anstieg gegenüber Vorzeitraum", unit: "%", hint: "Tagesverbrauch im Zeitraum gegenüber dem gleich langen Zeitraum davor; Alarm bei Überschreitung." },
  annual_increase: { label: "Anstieg gegenüber Vorjahr", unit: "%", hint: "Vergleicht den durchschnittlichen Tagesverbrauch der letzten 365 Tage mit den 365 Tagen davor. Jährliche Ablesungen werden anteilig auf den Tag heruntergerechnet." },
  temperature_high: { label: "Temperatur überschritten", unit: "°C", hint: "Prüft den letzten Messwert des Fühlers. Warnung bei Überschreitung; für veraltete Messwerte zusätzlich „Ablesung überfällig“ verwenden." },
  temperature_low: { label: "Temperatur unterschritten", unit: "°C", hint: "Prüft den letzten Messwert des Fühlers. Warnung bei Unterschreitung; für veraltete Messwerte zusätzlich „Ablesung überfällig“ verwenden." },
  low: { label: "Unterschreitung", unit: "Einheit des Zählers", hint: "Verbrauch im Zeitraum; Alarm, wenn der Wert unter dem Schwellwert liegt (kritisch ≤ Warnung)." },
  overdue: { label: "Ablesung überfällig", unit: "Tage", hint: "Tage seit der letzten Ablesung; der Zeitraum wird nicht benötigt." },
};
const emptyForm: RuleForm = {
  name: "", scope: "meter", meter_id: "", meter_type: "", check_type: "consumption", period_days: "30",
  warn_threshold: "", critical_threshold: "", enabled: true, notify_email: false,
};
const num = (value: number | null) => value === null ? "–" : value.toLocaleString("de-DE", { maximumFractionDigits: 2 });

export function levelLabel(level: string) { return level === "critical" ? "Kritisch" : level === "warning" ? "Warnung" : level === "no_data" ? "Keine Daten" : level === "partial" ? "Unvollständig" : "In Ordnung"; }

export function MeterMonitoring({ rights, meters, meterTypes, refreshKey }: {
  rights: Rights; meters: MeterRef[]; meterTypes: MeterType[]; refreshKey: number;
}) {
  const [rules, setRules] = useState<Rule[]>([]);
  const [alerts, setAlerts] = useState<MeterAlert[]>([]);
  const [form, setForm] = useState<RuleForm | null>(null);
  const [editing, setEditing] = useState<Rule | null>(null);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    Promise.all([api<Rule[]>("/api/meter-alert-rules"), api<{ results: MeterAlert[] }>("/api/meters/alerts")])
      .then(([loadedRules, status]) => { if (active) { setRules(loadedRules); setAlerts(status.results); } })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [reload, refreshKey]);

  function open(rule: Rule | null) {
    setEditing(rule);
    setError("");
    setForm(rule ? {
      name: rule.name, scope: rule.scope, meter_id: rule.meter_id ? String(rule.meter_id) : "", meter_type: rule.meter_type,
      check_type: rule.check_type, period_days: String(rule.period_days),
      warn_threshold: rule.warn_threshold === null ? "" : String(rule.warn_threshold),
      critical_threshold: rule.critical_threshold === null ? "" : String(rule.critical_threshold),
      enabled: rule.enabled, notify_email: rule.notify_email,
    } : { ...emptyForm, meter_id: String(meters.find(meter => meter.is_active)?.id ?? ""), meter_type: meterTypes[0]?.name ?? "" });
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form) return;
    setBusy(true);
    setError("");
    const threshold = (value: string) => value.trim() === "" ? null : Number(value.replace(",", "."));
    const body = {
      name: form.name, scope: form.scope,
      meter_id: form.scope === "meter" ? Number(form.meter_id) : null,
      meter_type: form.scope === "type" ? form.meter_type : "",
      check_type: form.check_type, period_days: ["overdue", "temperature_high", "temperature_low"].includes(form.check_type) ? 30 : form.check_type === "annual_increase" ? 365 : Number(form.period_days),
      warn_threshold: threshold(form.warn_threshold), critical_threshold: threshold(form.critical_threshold),
      enabled: form.enabled, notify_email: form.notify_email,
    };
    try {
      await api(editing ? `/api/meter-alert-rules/${editing.id}` : "/api/meter-alert-rules", {
        method: editing ? "PATCH" : "POST", body: JSON.stringify(body),
      });
      setForm(null);
      setEditing(null);
      setReload(value => value + 1);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function remove(rule: Rule) {
    if (!window.confirm("Überwachungsregel wirklich löschen?")) return;
    setBusy(true);
    try {
      await api(`/api/meter-alert-rules/${rule.id}`, { method: "DELETE" });
      setReload(value => value + 1);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  const check = form ? CHECKS[form.check_type] : null;
  return <section className="panel meter-monitoring" aria-labelledby="meter-monitoring-heading">
    <div className="panel-heading"><div><h2 id="meter-monitoring-heading">Zählerüberwachung</h2>
      <p>Schwellwerte je Zähler oder je Zählerart. Eine Regel für einen einzelnen Zähler ersetzt die Vorgabe der Zählerart (gleiche Prüfart).</p></div>
      {rights.create && !form && <button className="primary-button" onClick={() => open(null)}>Regel hinzufügen</button>}</div>
    {error && <p className="form-error" role="alert">{error}</p>}
    {form && <form className="meter-form" onSubmit={save}>
      <label className="form-label">Bezeichnung (optional)<input name="rule_name" maxLength={120} value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} /></label>
      <label className="form-label">Gilt für<select name="rule_scope" value={form.scope} onChange={event => setForm({ ...form, scope: event.target.value as "meter" | "type" })}>
        <option value="meter">Einzelner Zähler</option><option value="type">Alle Zähler einer Zählerart</option></select></label>
      {form.scope === "meter"
        ? <label className="form-label">Zähler<select name="rule_meter" required value={form.meter_id} onChange={event => setForm({ ...form, meter_id: event.target.value })}>
          <option value="">Bitte auswählen</option>
          {meters.filter(meter => meter.is_active).map(meter => <option key={meter.id} value={meter.id}>{meter.name}{meter.meter_number ? ` (${meter.meter_number})` : " (ohne Zählernummer)"}</option>)}</select></label>
        : <label className="form-label">Zählerart<select name="rule_type" required value={form.meter_type} onChange={event => setForm({ ...form, meter_type: event.target.value })}>
          {meterTypes.map(type => <option key={type.name} value={type.name}>{type.name}</option>)}</select></label>}
      <label className="form-label">Prüfart<select name="rule_check" value={form.check_type} onChange={event => setForm({ ...form, check_type: event.target.value })}>
        {Object.entries(CHECKS).map(([key, entry]) => <option key={key} value={key}>{entry.label}</option>)}</select></label>
      {!["overdue", "annual_increase", "temperature_high", "temperature_low"].includes(form.check_type) && <label className="form-label">Zeitraum (Tage)<input name="rule_period" type="number" min="1" max="730" required value={form.period_days} onChange={event => setForm({ ...form, period_days: event.target.value })} /></label>}
      <label className="form-label meter-rule-warn">Warnung ab ({check?.unit})<input name="rule_warn" type="number" step="any" value={form.warn_threshold} onChange={event => setForm({ ...form, warn_threshold: event.target.value })} /></label>
      <label className="form-label">Kritisch ab ({check?.unit})<input name="rule_critical" type="number" step="any" value={form.critical_threshold} onChange={event => setForm({ ...form, critical_threshold: event.target.value })} /></label>
      <p className="muted-text wide-field">{check?.hint}</p>
      <label className="checkbox-label wide-field"><input name="rule_enabled" type="checkbox" checked={form.enabled} onChange={event => setForm({ ...form, enabled: event.target.checked })} /> Regel aktiv</label>
      <label className="checkbox-label wide-field"><input name="rule_mail" type="checkbox" checked={form.notify_email} onChange={event => setForm({ ...form, notify_email: event.target.checked })} /> Überschreitungen per E-Mail melden (tägliche Erinnerungs-Mail)</label>
      <div className="meter-actions wide-field"><button className="primary-button" disabled={busy}>Speichern</button>
        <button type="button" className="outline-button" onClick={() => { setForm(null); setEditing(null); }}>Abbrechen</button></div>
    </form>}
    {rules.length === 0 ? <p>Noch keine Überwachungsregeln angelegt.</p> : <div className="meter-rule-list">
      {rules.map(rule => {
        const own = alerts.filter(entry => entry.rule_id === rule.id);
        const worst = own.some(entry => entry.level === "critical") ? "critical" : own.some(entry => entry.level === "warning") ? "warning"
          : !own.length || own.some(entry => entry.level === "no_data") ? "no_data" : own.some(entry => entry.partial) ? "partial" : "ok";
        return <article className="meter-rule" key={rule.id}>
          <div><strong>{rule.name || rule.check_label}</strong>
            <span>{rule.scope === "meter" ? rule.meter_label : `Alle Zähler „${rule.meter_type}“`} · {rule.check_label}{["overdue", "temperature_high", "temperature_low"].includes(rule.check_type) ? "" : rule.check_type === "annual_increase" ? " · 365 Tage" : ` · ${rule.period_days} Tage`}</span>
            <span>Warnung: {num(rule.warn_threshold)} · Kritisch: {num(rule.critical_threshold)}{rule.notify_email ? " · E-Mail" : ""}{rule.enabled ? "" : " · deaktiviert"}</span></div>
          {rule.enabled && <span className={`alert-badge alert-${worst}`}>{levelLabel(worst)}</span>}
          <div className="meter-actions">
            {rights.edit && <button className="text-button" onClick={() => open(rule)}>Bearbeiten</button>}
            {rights.delete && <button className="text-button" disabled={busy} onClick={() => void remove(rule)}>Löschen</button>}
          </div>
        </article>;
      })}
    </div>}
    {rules.length > 0 && <div className="meter-alert-status"><h3>Aktueller Status</h3>
      {!alerts.length ? <p>Keine auswertbaren aktiven Regeln.</p> : <ul>{alerts.map(entry =>
        <li key={`${entry.rule_id}-${entry.meter_id}`} className={`alert-${entry.level}`}>
          <strong>{entry.meter_name} · {entry.check_label}: {levelLabel(entry.level === "ok" && entry.partial ? "partial" : entry.level)}</strong>
          {entry.message ? ` · ${entry.message}` : entry.value !== null ? ` · ${num(entry.value)}${entry.check_type.startsWith("temperature_") ? ` ${entry.unit}` : ""}` : ""}
          {entry.measured_at && !entry.message && ` · Messung vom ${entry.measured_at.replace("T", " ").slice(0, 16)}`}
          {entry.partial && ` · ${entry.message ? "Abgedeckt" : "Zeitraum unvollständig"}: ${num(entry.covered_days)} von ${entry.period_days} Tagen${entry.previous_covered_days !== null ? `; Vorzeitraum ${num(entry.previous_covered_days)} Tage` : ""}`}
          {entry.estimated && !entry.message && " · zeitanteilige Schätzung"}
        </li>)}</ul>}
    </div>}
  </section>;
}
