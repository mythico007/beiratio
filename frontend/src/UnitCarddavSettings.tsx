import { useEffect, useState } from "react";
import { RefreshCw, Save, Users } from "lucide-react";
import { api, errorMessage, type Rights } from "./api";
import { CarddavContacts, type Kind } from "./CarddavContacts";

type Settings = {
  configured: boolean;
  server_url: string;
  username: string;
  password?: string;
  password_configured: boolean;
  owner_addressbook: string;
  tenant_addressbook: string;
  contractor_addressbook: string;
};
type Addressbook = { url: string; name: string };
export function CarddavSettings({ unitRights, contractorRights }: {
  unitRights: Rights; contractorRights: Rights;
}) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [addressbooks, setAddressbooks] = useState<Addressbook[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [conflictKind, setConflictKind] = useState<Kind>(unitRights.view ? "owners" : "contractors");
  const [syncRevision, setSyncRevision] = useState(0);

  useEffect(() => {
    let active = true;
    api<Settings>("/api/settings/carddav")
      .then((result) => { if (active) setSettings({ ...result, password: "" }); })
      .catch((failure) => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, []);

  function change(patch: Partial<Settings>) {
    setSettings((current) => current && ({ ...current, ...patch }));
    setMessage("");
    if ("server_url" in patch || "username" in patch || "password" in patch) setAddressbooks([]);
  }

  async function discover() {
    if (!settings) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<{ addressbooks: Addressbook[] }>("/api/settings/carddav/discover", {
        method: "POST",
        body: JSON.stringify({
          server_url: settings.server_url, username: settings.username, password: settings.password ?? "",
        }),
      });
      setAddressbooks(result.addressbooks);
      setMessage(`${result.addressbooks.length} Adressbücher gefunden.`);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function save() {
    if (!settings) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<Settings>("/api/settings/carddav", {
        method: "PUT", body: JSON.stringify({
          server_url: settings.server_url,
          username: settings.username,
          password: settings.password ?? "",
          owner_addressbook: settings.owner_addressbook,
          tenant_addressbook: settings.tenant_addressbook,
          contractor_addressbook: settings.contractor_addressbook,
        }),
      });
      setSettings({ ...result, password: "" });
      setMessage("CardDAV-Verbindung und Adressbuchauswahl gespeichert.");
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function sync(kind: "owners" | "tenants" | "contractors") {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<{ imported: number; exported: number; unchanged: number; deleted: number; conflicts: number; errors: string[] }>(`/api/carddav/sync/${kind}`, { method: "POST" });
      setMessage(`Synchronisiert: ${result.imported} übernommen, ${result.exported} übertragen, ${result.deleted} gelöscht, ${result.conflicts} Konflikte.`);
      setConflictKind(kind);
      setSyncRevision(value => value + 1);
      if (result.errors.length) setError(result.errors.join(" "));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  const selected = (value: string) => value;
  if (!settings) return <section className="panel settings-panel"><h2>CardDAV-Adressbücher</h2>{error || "CardDAV-Einstellungen werden geladen …"}</section>;
  return <><section className="panel settings-panel">
    <h2><Users size={18} /> CardDAV-Adressbücher</h2>
    <p>Eine verschlüsselt gespeicherte Serververbindung mit getrennten Adressbüchern für Eigentümer, Mieter und Handwerker. Adressen und Kontaktzuordnungen werden im Arbeitsbereich „Eigentümer & Mieter“ gepflegt, nicht in den Einstellungen.</p>
    {error && <div className="form-error" role="alert">{error}</div>}
    {message && <p role="status">{message}</p>}
    <fieldset className="calendar-settings-fields" disabled={busy || !unitRights.edit}>
      <label className="form-label">CardDAV-Serveradresse<input type="url" required maxLength={2048}
        placeholder="https://kontakte.example.de/" value={settings.server_url}
        onChange={(event) => change({ server_url: event.target.value })} /></label>
      <label className="form-label">Benutzername<input maxLength={255} autoComplete="username"
        value={settings.username} onChange={(event) => change({ username: event.target.value })} /></label>
      <label className="form-label">Passwort / App-Passwort<input type="password" maxLength={1024}
        autoComplete="new-password" value={settings.password ?? ""}
        placeholder={settings.password_configured ? "Hinterlegt – leer lassen zum Beibehalten" : ""}
        onChange={(event) => change({ password: event.target.value })} /></label>
      <button type="button" className="outline-button" disabled={!settings.server_url}
        onClick={() => void discover()}><RefreshCw size={16} />Adressbücher suchen</button>
      {([
        ["owner_addressbook", "Eigentümer-Adressbuch"],
        ["tenant_addressbook", "Mieter-Adressbuch"],
        ["contractor_addressbook", "Handwerker-Adressbuch"],
      ] as const).map(([field, label]) => <label className="form-label" key={field}>{label}
        <select value={selected(settings[field])} onChange={(event) => change({ [field]: event.target.value })}>
          <option value="">Bitte auswählen</option>
          {settings[field] && !addressbooks.some((book) => book.url === settings[field]) &&
            <option value={settings[field]}>{settings[field]}</option>}
          {addressbooks.map((book) => <option key={book.url} value={book.url}>{book.name}</option>)}
        </select></label>)}
      <button type="button" className="primary-button" disabled={!settings.server_url}
        onClick={() => void save()}><Save size={16} />Verbindung speichern</button>
    </fieldset>
    <div className="row-actions">
      <button className="outline-button" type="button" disabled={busy || !settings.owner_addressbook || !unitRights.edit}
        onClick={() => void sync("owners")}><RefreshCw size={16} />Eigentümer synchronisieren</button>
      <button className="outline-button" type="button" disabled={busy || !settings.tenant_addressbook || !unitRights.edit}
        onClick={() => void sync("tenants")}><RefreshCw size={16} />Mieter synchronisieren</button>
      <button className="outline-button" type="button" disabled={busy || !settings.contractor_addressbook || !contractorRights.edit}
        onClick={() => void sync("contractors")}><RefreshCw size={16} />Handwerker synchronisieren</button>
    </div>
    {!unitRights.edit && <p>Keine Berechtigung, die CardDAV-Verbindung zu ändern.</p>}
  </section>
    <CarddavContacts key={`${conflictKind}-${syncRevision}`} unitRights={unitRights} contractorRights={contractorRights}
      initialKind={conflictKind} conflictsOnly />
  </>;
}
