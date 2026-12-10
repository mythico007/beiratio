import { FormEvent, useEffect, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { api, apiResponse, errorMessage, type Community, type CommunityChoice, type CommunitySelectorDisplay } from "./api";

export function CommunityManagement({ communities, displayMode: initialDisplayMode, onDisplayModeChanged, onCreated, onCommunityChanged, onCommunityDeleted }: {
  communities: CommunityChoice[]; displayMode: CommunitySelectorDisplay;
  onDisplayModeChanged: (displayMode: CommunitySelectorDisplay) => void;
  onCreated: (community: CommunityChoice) => void;
  onCommunityChanged: (community: CommunityChoice) => void;
  onCommunityDeleted: (communityId: number) => void;
}) {
  const [name, setName] = useState("");
  const [ordered, setOrdered] = useState(communities);
  const [statusSavingId, setStatusSavingId] = useState<number | null>(null);
  const [displayMode, setDisplayMode] = useState(initialDisplayMode);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CommunityChoice | null>(null);
  const [deleteToken, setDeleteToken] = useState("");
  const [deleteName, setDeleteName] = useState("");
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [deleteMessage, setDeleteMessage] = useState("");
  const [displayError, setDisplayError] = useState("");
  const [displaySaved, setDisplaySaved] = useState(false);
  const [savingDisplay, setSavingDisplay] = useState(false);
  useEffect(() => setOrdered(communities), [communities]);
  function move(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= ordered.length) return;
    setOrdered((current) => {
      const updated = [...current];
      [updated[index], updated[target]] = [updated[target], updated[index]];
      return updated;
    });
    setSaved(false);
  }
  async function saveOrder() {
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      await api("/api/settings/community-order", {
        method: "PUT", body: JSON.stringify({ community_ids: ordered.map((community) => community.id) }),
      });
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const community = await api<Community>("/api/communities", { method: "POST", body: JSON.stringify({ name }) });
      onCreated({ ...community, active: community.active ?? true });
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  async function saveDisplayMode() {
    setSavingDisplay(true);
    setDisplayError("");
    setDisplaySaved(false);
    try {
      const result = await api<{ community_selector_display: CommunitySelectorDisplay }>(
        "/api/settings/community-selector-display",
        { method: "PUT", body: JSON.stringify({ community_selector_display: displayMode }) },
      );
      onDisplayModeChanged(result.community_selector_display);
      setDisplaySaved(true);
    } catch (failure) { setDisplayError(errorMessage(failure)); }
    finally { setSavingDisplay(false); }
  }
  async function toggleActive(community: CommunityChoice) {
    setStatusSavingId(community.id);
    setError("");
    try {
      const updated = await api<CommunityChoice>(`/api/communities/${community.id}/status`, {
        method: "PUT", body: JSON.stringify({ active: !community.active }),
      });
      setOrdered(current => current.map(entry => entry.id === updated.id ? updated : entry));
      onCommunityChanged(updated);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setStatusSavingId(null); }
  }
  function beginDelete(community: CommunityChoice) {
    setDeleteTarget(community);
    setDeleteToken("");
    setDeleteName("");
    setDeleteError("");
    setDeleteMessage("");
  }
  async function downloadDeleteExport() {
    if (!deleteTarget) return;
    setDeleteBusy(true);
    setDeleteError("");
    setDeleteMessage("");
    try {
      const response = await apiResponse("/api/settings/data-export?for_deletion=true", {
        headers: { "X-Community-ID": String(deleteTarget.id) },
      });
      const token = response.headers.get("X-Community-Delete-Export");
      if (!token) throw new Error("Der Server hat keinen Exportnachweis für das Löschen zurückgegeben.");
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `beiratio-weg-${deleteTarget.id}-${new Date().toISOString().slice(0, 10)}.zip`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      setDeleteToken(token);
      setDeleteMessage("Export vollständig heruntergeladen. Die Namensbestätigung ist jetzt freigeschaltet.");
    } catch (failure) { setDeleteError(errorMessage(failure)); }
    finally { setDeleteBusy(false); }
  }
  async function confirmDelete() {
    if (!deleteTarget || deleteName !== deleteTarget.name || !deleteToken) return;
    setDeleteBusy(true);
    setDeleteError("");
    setDeleteMessage("");
    try {
      const result = await api<{ deleted: boolean; cleanup_warnings: string[] }>(`/api/communities/${deleteTarget.id}`, {
        method: "DELETE", body: JSON.stringify({ confirmation_name: deleteName, export_token: deleteToken }),
      });
      const targetId = deleteTarget.id;
      setOrdered(current => current.filter(entry => entry.id !== targetId));
      onCommunityDeleted(targetId);
      setDeleteTarget(null);
      if (result.cleanup_warnings.length) {
        setDeleteMessage(`WEG gelöscht. Lokale Dateien konnten nicht entfernt werden: ${result.cleanup_warnings.join(", ")}`);
      }
    } catch (failure) { setDeleteError(errorMessage(failure)); }
    finally { setDeleteBusy(false); }
  }
  return <section className="panel settings-panel"><h2>WEGs verwalten</h2>
    <p>Vorhandene WEGs lassen sich über die Auswahl links oben wechseln und hier in der Auswahlliste anordnen. Inaktive WEGs sind nur für Administratoren sichtbar und können nach Export und Namensbestätigung gelöscht werden.</p>
    <div className="settings-panel">
      <h3>Anzeige in der WEG-Auswahl</h3>
      <label className="form-label">Bezeichnung<select aria-label="Anzeige der WEG-Auswahl" value={displayMode} disabled={savingDisplay} onChange={(event) => {
        const value = event.target.value;
        if (value === "short" || value === "long" || value === "both") setDisplayMode(value);
        setDisplaySaved(false);
      }}>
        <option value="short">Kurzbezeichnung</option>
        <option value="long">Langbezeichnung</option>
        <option value="both">Kurz- und Langbezeichnung</option>
      </select></label>
      {displayError && <p className="form-error" role="alert">{displayError}</p>}
      {displaySaved && <p className="settings-success" role="status">Anzeige der WEG-Auswahl gespeichert.</p>}
      <button className="outline-button" type="button" disabled={savingDisplay} onClick={() => void saveDisplayMode()}>{savingDisplay ? "Wird gespeichert …" : "Anzeige speichern"}</button>
    </div>
    <ol className="community-order-list">{ordered.map((community, index) => <li key={community.id}>
      <strong>{community.name}{!community.active && <span className="community-inactive-label"> (inaktiv)</span>}</strong><span className="row-actions">
        <button className="icon-button" type="button" aria-label={`${community.name} nach oben`} title={`${community.name} nach oben`} disabled={saving || index === 0} onClick={() => move(index, -1)}><ArrowUp size={16} /></button>
        <button className="icon-button" type="button" aria-label={`${community.name} nach unten`} title={`${community.name} nach unten`} disabled={saving || index === ordered.length - 1} onClick={() => move(index, 1)}><ArrowDown size={16} /></button>
        <button className="outline-button" type="button" disabled={statusSavingId !== null || deleteBusy} onClick={() => void toggleActive(community)}>{statusSavingId === community.id ? "Bitte warten …" : community.active ? "Deaktivieren" : "Aktivieren"}</button>
        {!community.active && ordered.length > 1 && <button className="text-button" type="button" disabled={statusSavingId !== null || deleteBusy} onClick={() => beginDelete(community)}>Löschen</button>}
      </span>
    </li>)}</ol>
    {!ordered.some(community => community.active) && <p className="form-error">Achtung: Es gibt keine aktive WEG. Nur Administratoren können die Anwendung weiterhin verwenden.</p>}
    {error && <div className="form-error" role="alert">{error}</div>}
    {deleteMessage && !deleteTarget && <p className="settings-success" role="status">{deleteMessage}</p>}
    {saved && <p className="settings-success" role="status">WEG-Reihenfolge gespeichert.</p>}
    <button className="outline-button" type="button" disabled={saving} onClick={() => void saveOrder()}>{saving ? "Wird gespeichert …" : "Reihenfolge speichern"}</button>
    {ordered.length === 1 && !ordered[0].active && <p className="form-help">Die letzte vorhandene WEG kann nicht gelöscht werden.</p>}
    {deleteTarget && <section className="community-delete-panel" aria-label={`WEG ${deleteTarget.name} löschen`}>
      <h3>WEG „{deleteTarget.name}“ löschen</h3>
      <p>Zum Fortfahren muss zuerst der vollständige WEG-Export heruntergeladen werden. Der Nachweis ist eine Stunde gültig und wird nach einer Datenänderung ungültig.</p>
      <p><strong>Wichtig:</strong> Der ZIP-Export enthält nicht Benutzer, Gruppen, Berichtsvorlagen, Versandprotokolle, globale Einstellungen oder die vollständige Fachdatenhistorie. Signierte Änderungshistorie bleibt zur Integritätserhaltung gespeichert. Dateien auf OneDrive sowie Termine und Kontakte auf externen Kalender-/CardDAV-Servern werden nicht gelöscht.</p>
      <button className="outline-button" type="button" disabled={deleteBusy} onClick={() => void downloadDeleteExport()}>{deleteBusy && !deleteToken ? "Export wird erstellt …" : deleteToken ? "Export erneut herunterladen" : "WEG-Export herunterladen"}</button>
      {deleteMessage && <p className="settings-success" role="status">{deleteMessage}</p>}
      {deleteToken && <label className="form-label">Zur Bestätigung den WEG-Namen exakt eingeben: {deleteTarget.name}
        <input aria-label="WEG-Namen zur Löschung bestätigen" value={deleteName} disabled={deleteBusy} onChange={event => setDeleteName(event.target.value)} />
      </label>}
      {deleteError && <p className="form-error" role="alert">{deleteError}</p>}
      <div className="row-actions">
        <button className="primary-button danger-button" type="button" disabled={!deleteToken || deleteName !== deleteTarget.name || deleteBusy} onClick={() => void confirmDelete()}>{deleteBusy && deleteToken ? "Wird gelöscht …" : "WEG endgültig löschen"}</button>
        <button className="outline-button" type="button" disabled={deleteBusy} onClick={() => setDeleteTarget(null)}>Abbrechen</button>
      </div>
    </section>}
    <form className="settings-create-community" onSubmit={create}>
      <label className="form-label">Name der neuen WEG<input required maxLength={180} value={name} disabled={saving} onChange={(event) => setName(event.target.value)} /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      <button className="primary-button" disabled={saving}>{saving ? "Wird angelegt …" : "WEG anlegen und auswählen"}</button>
    </form>
  </section>;
}
