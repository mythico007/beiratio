import { useState } from "react";
import { X } from "lucide-react";
import { reminderLabel } from "./appointmentShared";

const presets = [0, 5, 15, 30, 60, 120, 1440, 2880, 10080];
const units: Record<string, number> = { Minuten: 1, Stunden: 60, Tage: 1440, Wochen: 10080 };

export function ReminderEditor({ value, onChange }: { value: number[]; onChange: (value: number[]) => void }) {
  const [custom, setCustom] = useState(false);
  const [amount, setAmount] = useState(1);
  const [unit, setUnit] = useState("Stunden");
  const add = (minutes: number) => {
    if (minutes < 0 || minutes > 525600 || value.includes(minutes) || value.length >= 5) return;
    onChange([...value, minutes].sort((left, right) => left - right));
  };
  return <div className="form-label wide-field reminder-editor">Erinnerungen
    <div className="reminder-chips" aria-live="polite">
      {!value.length && <span className="reminder-empty">Keine Erinnerung</span>}
      {value.map(minutes => <span className="reminder-chip" key={minutes}>{reminderLabel(minutes)}
        <button type="button" aria-label={`Erinnerung „${reminderLabel(minutes)}“ entfernen`} onClick={() => onChange(value.filter(entry => entry !== minutes))}><X size={12} /></button></span>)}
    </div>
    {value.length < 5 && <div className="row-actions">
      <select aria-label="Erinnerung hinzufügen" value="" onChange={event => {
        if (event.target.value === "custom") setCustom(true);
        else if (event.target.value !== "") add(Number(event.target.value));
      }}>
        <option value="">Erinnerung hinzufügen …</option>
        {presets.filter(minutes => !value.includes(minutes)).map(minutes => <option key={minutes} value={minutes}>{reminderLabel(minutes)}</option>)}
        <option value="custom">Eigene Zeit …</option>
      </select>
      {custom && <>
        <input type="number" aria-label="Eigene Erinnerung: Anzahl" min={1} max={999} value={amount} onChange={event => setAmount(Number(event.target.value))} />
        <select aria-label="Eigene Erinnerung: Einheit" value={unit} onChange={event => setUnit(event.target.value)}>
          {Object.keys(units).map(name => <option key={name}>{name}</option>)}
        </select>
        <button type="button" className="outline-button" onClick={() => { add(Math.round(amount) * units[unit]); setCustom(false); }}>Übernehmen</button>
      </>}
    </div>}
  </div>;
}
