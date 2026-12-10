import { type Building, type BuildingSpecialValue, type MeterType } from "./api";
import { CommunityUnitChoice } from "./settingsShared";

export function BuildingsAndMeterTypes({ buildings, meterTypes, installationLocations, units, unitLoadError, disabled, onBuildingsChange, onMeterTypesChange, onInstallationLocationsChange }: {
  buildings: Building[]; meterTypes: MeterType[]; installationLocations: string[]; units: CommunityUnitChoice[]; unitLoadError: string; disabled: boolean;
  onBuildingsChange: (value: Building[]) => void; onMeterTypesChange: (value: MeterType[]) => void;
  onInstallationLocationsChange: (value: string[]) => void;
}) {
  function updateBuilding(index: number, changes: Partial<Building>) {
    onBuildingsChange(buildings.map((building, position) => position === index ? { ...building, ...changes } : building));
  }
  function updateMeterType(index: number, changes: Partial<MeterType>) {
    onMeterTypesChange(meterTypes.map((meterType, position) => position === index ? { ...meterType, ...changes } : meterType));
  }
  function updateInstallationLocation(index: number, value: string) {
    onInstallationLocationsChange(installationLocations.map((location, position) => position === index ? value : location));
  }
  return <div className="wide-field community-config-stack">
    <section className="community-config-section">
      <div className="community-config-header"><div><h3>Gebäude</h3><p>Gebäude benennen und die zugehörigen Einheiten zuordnen.</p></div>
        <button type="button" className="outline-button" disabled={disabled} onClick={() => onBuildingsChange([...buildings, { name: "", unit_ids: [], special_values: [] }])}>Gebäude hinzufügen</button>
      </div>
      {unitLoadError && <p className="form-error" role="alert">{unitLoadError}</p>}
      {!units.length && !unitLoadError && <p>Noch keine Einheiten vorhanden. Einheiten zuerst unter „Eigentümer & Mieter“ anlegen.</p>}
      {buildings.map((building, index) => <article className="building-config-card" key={index}>
        <div className="community-config-header"><label className="form-label">Gebäudename<input required maxLength={120} disabled={disabled} value={building.name} onChange={event => updateBuilding(index, { name: event.target.value })} /></label>
          <button type="button" className="text-button" disabled={disabled} onClick={() => onBuildingsChange(buildings.filter((_, position) => position !== index))}>Gebäude entfernen</button>
        </div>
        <div className="unit-checkbox-grid">
          {units.map(unit => {
            const assignedElsewhere = buildings.some((other, position) => position !== index && other.unit_ids.includes(unit.id));
            return <label className="checkbox-label" key={unit.id}>
              <input type="checkbox" disabled={disabled || assignedElsewhere}
                checked={building.unit_ids.includes(unit.id)}
                onChange={event => updateBuilding(index, {
                  unit_ids: event.target.checked
                    ? [...building.unit_ids, unit.id]
                    : building.unit_ids.filter(id => id !== unit.id),
                })} />
              {unit.number}{assignedElsewhere ? " (anderem Gebäude zugeordnet)" : ""}
            </label>;
          })}
        </div>
        <div className="building-special-values">
          <div className="community-config-header"><div><strong>Zusatzwerte zur Ablesung</strong><p>Gebäudebezogene Zusatzangaben, zum Beispiel die Temperatur am Warmwasserkessel oder das Datum der letzten Feuerlöscherwartung. Die Werte werden hier in den Stammdaten gespeichert.</p></div>
            <button type="button" className="text-button" disabled={disabled} onClick={() => updateBuilding(index, {
              special_values: [...building.special_values, { name: "", type: "text", value: "", unit: "" }],
            })}>Zusatzwert hinzufügen</button>
          </div>
          {building.special_values.map((specialValue, valueIndex) => <div className="building-special-value-row" key={valueIndex}>
            <label className="form-label">Bezeichnung<input required maxLength={120} disabled={disabled} value={specialValue.name} onChange={event => updateBuilding(index, {
              special_values: building.special_values.map((entry, position) => position === valueIndex ? { ...entry, name: event.target.value } : entry),
            })} /></label>
            <label className="form-label">Datentyp<select disabled={disabled} value={specialValue.type} onChange={event => updateBuilding(index, {
              special_values: building.special_values.map((entry, position) => position === valueIndex
                ? { ...entry, type: event.target.value as BuildingSpecialValue["type"], value: "", unit: "" } : entry),
            })}>
              <option value="text">Text</option><option value="number">Zahl</option><option value="date">Datum</option>
            </select></label>
            <label className="form-label">Wert<input type={specialValue.type === "number" ? "number" : specialValue.type === "date" ? "date" : "text"}
              step={specialValue.type === "number" ? "any" : undefined} maxLength={specialValue.type === "text" ? 2000 : undefined}
              disabled={disabled} value={specialValue.value} onChange={event => updateBuilding(index, {
                special_values: building.special_values.map((entry, position) => position === valueIndex ? { ...entry, value: event.target.value } : entry),
              })} /></label>
            {specialValue.type === "number" && <label className="form-label">Einheit<input maxLength={20} disabled={disabled} value={specialValue.unit} onChange={event => updateBuilding(index, {
              special_values: building.special_values.map((entry, position) => position === valueIndex ? { ...entry, unit: event.target.value } : entry),
            })} /></label>}
            <button type="button" className="text-button" disabled={disabled} onClick={() => updateBuilding(index, {
              special_values: building.special_values.filter((_, position) => position !== valueIndex),
            })}>Entfernen</button>
          </div>)}
        </div>
      </article>)}
    </section>

    <section className="community-config-section">
      <div className="community-config-header"><div><h3>Zählerarten und Einheiten</h3><p>Für jede Zählerart die gültigen Ableseeinheiten festlegen.</p></div>
        <button type="button" className="outline-button" disabled={disabled} onClick={() => onMeterTypesChange([...meterTypes, { name: "", units: [""] }])}>Zählerart hinzufügen</button>
      </div>
      {meterTypes.map((meterType, index) => <article className="meter-type-config-card" key={index}>
        <div className="community-config-header"><label className="form-label">Zählerart<input required maxLength={80} disabled={disabled} value={meterType.name} onChange={event => updateMeterType(index, { name: event.target.value })} /></label>
          <button type="button" className="text-button" disabled={disabled || meterTypes.length < 2} onClick={() => onMeterTypesChange(meterTypes.filter((_, position) => position !== index))}>Zählerart entfernen</button>
        </div>
        <div className="meter-unit-list"><strong>Einheiten</strong>
          {meterType.units.map((unit, unitIndex) => <div className="meter-unit-row" key={unitIndex}>
            <label className="form-label">Einheit<input required maxLength={20} disabled={disabled} value={unit} onChange={event => updateMeterType(index, {
              units: meterType.units.map((value, position) => position === unitIndex ? event.target.value : value),
            })} /></label>
            <button type="button" className="text-button" disabled={disabled || meterType.units.length < 2}
              onClick={() => updateMeterType(index, { units: meterType.units.filter((_, position) => position !== unitIndex) })}>Entfernen</button>
          </div>)}
          <button type="button" className="text-button" disabled={disabled} onClick={() => updateMeterType(index, { units: [...meterType.units, ""] })}>Einheit hinzufügen</button>
        </div>
      </article>)}
    </section>

    <section className="community-config-section">
      <div className="community-config-header"><div><h3>Einbauorte</h3><p>Diese Werte stehen beim Anlegen und Bearbeiten von Zählern zur Auswahl.</p></div>
        <button type="button" className="outline-button" disabled={disabled} onClick={() => onInstallationLocationsChange([...installationLocations, ""])}>Einbauort hinzufügen</button>
      </div>
      {installationLocations.map((location, index) => <div className="meter-unit-row" key={index}>
        <label className="form-label">Einbauort<input required maxLength={120} disabled={disabled} value={location} onChange={event => updateInstallationLocation(index, event.target.value)} /></label>
        <button type="button" className="text-button" disabled={disabled || installationLocations.length < 2}
          onClick={() => onInstallationLocationsChange(installationLocations.filter((_, position) => position !== index))}>Entfernen</button>
      </div>)}
    </section>
  </div>;
}
