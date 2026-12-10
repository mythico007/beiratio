import { useEffect, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { type Layout } from "./DashboardLayout";
import { api, defaultNavigationOrder, errorMessage, navigationLabels, type NavigationId, type AppSettings } from "./api";

export function BrandingSettings({ logoUrl, onChanged }: { logoUrl: string | null; onChanged: (value: string | null) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMessage, setStatusMessage] = useState("");
  async function upload(file?: File) {
    if (!file) return;
    setBusy(true);
    setError("");
    setStatusMessage("");
    try {
      const form = new FormData();
      form.append("file", file);
      const result = await api<{ logo_url: string }>("/api/settings/branding/logo", { method: "PUT", body: form });
      onChanged(result.logo_url);
      setStatusMessage("Logo gespeichert.");
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    setBusy(true);
    setError("");
    setStatusMessage("");
    try {
      await api("/api/settings/branding/logo", { method: "DELETE" });
      onChanged(null);
      setStatusMessage("Standardlogo wiederhergestellt.");
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel settings-panel branding-settings">
    <h2>Logo & Favicon</h2>
    <p>Das benutzerdefinierte Logo wird im Portal und als Favicon im Browser-Tab angezeigt. Ohne eigenes Logo bleibt das Beiratio-Standardlogo aktiv.</p>
    <div className="branding-preview">
      <img src={logoUrl ?? "/favicon.svg"} alt={logoUrl ? "Aktuelles benutzerdefiniertes Logo" : "Beiratio-Standardlogo"} />
      <span>{logoUrl ? "Benutzerdefiniertes Logo" : "Standardlogo"}</span>
    </div>
    <label className="form-label">PNG-Logo hochladen<input type="file" accept="image/png,.png" disabled={busy} onChange={(event) => void upload(event.currentTarget.files?.[0])} /></label>
    <p>PNG-Datei, maximal 2 MiB und 4096 × 4096 Pixel.</p>
    {logoUrl && <button className="outline-button" type="button" disabled={busy} onClick={() => void remove()}>Standardlogo wiederherstellen</button>}
    {error && <div className="form-error" role="alert">{error}</div>}
    {statusMessage && <p className="settings-success" role="status">{statusMessage}</p>}
  </section>;
}

export function NavigationSettings({ settings, onSaved }: { settings: AppSettings; onSaved: (settings: AppSettings) => void }) {
  const [order, setOrder] = useState(settings.navigation_order);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  function move(index: number, direction: -1 | 1) {
    setOrder(current => {
      const updated = [...current];
      [updated[index], updated[index + direction]] = [updated[index + direction], updated[index]];
      return updated;
    });
    setSaved(false);
  }
  async function save() {
    setSaving(true); setSaved(false); setError("");
    try {
      const result = await api<{ navigation_order: NavigationId[] }>("/api/settings/navigation-order", {
        method: "PUT", body: JSON.stringify({ navigation_order: order }),
      });
      onSaved({ ...settings, navigation_order: result.navigation_order });
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <section className="panel settings-panel"><h2>Navigation</h2>
    <p>Reihenfolge der Links im Arbeitsbereich für Ihr Konto und diese WEG. Die Verwaltungslinks bleiben unverändert. Bereiche ohne Leseberechtigung bleiben in der Navigation ausgeblendet.</p>
    <ol className="community-order-list">{order.map((id, index) => <li key={id}>
      <strong>{navigationLabels[id]}</strong><span className="row-actions">
        <button className="icon-button" type="button" aria-label={`${navigationLabels[id]} nach oben`} title={`${navigationLabels[id]} nach oben`} disabled={saving || index === 0} onClick={() => move(index, -1)}><ArrowUp size={16} /></button>
        <button className="icon-button" type="button" aria-label={`${navigationLabels[id]} nach unten`} title={`${navigationLabels[id]} nach unten`} disabled={saving || index === order.length - 1} onClick={() => move(index, 1)}><ArrowDown size={16} /></button>
      </span>
    </li>)}</ol>
    {error && <div className="form-error" role="alert">{error}</div>}
    {saved && <p className="settings-success" role="status">Navigationsreihenfolge gespeichert.</p>}
    <div className="row-actions">
      <button className="primary-button" type="button" disabled={saving} onClick={() => void save()}>{saving ? "Wird gespeichert …" : "Reihenfolge speichern"}</button>
      <button className="outline-button" type="button" disabled={saving} onClick={() => { setOrder([...defaultNavigationOrder]); setSaved(false); }}>Standard wiederherstellen</button>
    </div>
  </section>;
}

export function ContactOrderSettings() {
  const [contacts, setContacts] = useState<{ id: number; name: string }[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    Promise.all([
      api<Layout>("/api/dashboard/layout"),
      api<{ important_contractors: { id: number; name: string }[] }>("/api/dashboard"),
    ]).then(([layout, dashboard]) => {
      if (!active) return;
      const available = dashboard.important_contractors;
      setContacts([
        ...layout.contact_order.flatMap(id => available.filter(contact => contact.id === id)),
        ...available.filter(contact => !layout.contact_order.includes(contact.id)),
      ]);
      setLoaded(true);
    }).catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, []);
  function move(index: number, direction: -1 | 1) {
    setContacts(current => {
      const updated = [...current];
      [updated[index], updated[index + direction]] = [updated[index + direction], updated[index]];
      return updated;
    });
    setSaved(false);
  }
  async function save() {
    setSaving(true); setSaved(false); setError("");
    try {
      const layout = await api<Layout>("/api/dashboard/layout");
      await api("/api/dashboard/layout", { method: "PUT", body: JSON.stringify({
        ...layout, contact_order: contacts.map(contact => contact.id),
      }) });
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <section className="panel settings-panel"><h2>Kontakte auf der Startseite</h2>
    <p>Diese Reihenfolge gilt für Ihr Konto und die aktuelle WEG. Kontakte unter „Handwerker & Firmen“ als wichtig markieren, um sie auf der Startseite anzuzeigen.</p>
    {!loaded && !error && <p>Kontakte werden geladen …</p>}
    {loaded && !contacts.length && <p>Keine wichtigen Kontakte vorhanden oder keine Leseberechtigung für Kontakte.</p>}
    <ol className="community-order-list">{contacts.map((contact, index) => <li key={contact.id}>
      <strong>{contact.name}</strong><span className="row-actions">
        <button className="icon-button" type="button" aria-label={`${contact.name} nach oben`} title={`${contact.name} nach oben`} disabled={saving || index === 0} onClick={() => move(index, -1)}><ArrowUp size={16} /></button>
        <button className="icon-button" type="button" aria-label={`${contact.name} nach unten`} title={`${contact.name} nach unten`} disabled={saving || index === contacts.length - 1} onClick={() => move(index, 1)}><ArrowDown size={16} /></button>
      </span>
    </li>)}</ol>
    {error && <div className="form-error" role="alert">{error}</div>}
    {saved && <p className="settings-success" role="status">Kontaktreihenfolge gespeichert.</p>}
    <button className="primary-button" type="button" disabled={!loaded || saving || !contacts.length} onClick={() => void save()}>{saving ? "Wird gespeichert …" : "Reihenfolge speichern"}</button>
  </section>;
}
