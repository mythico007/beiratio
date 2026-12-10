import { FormEvent, useEffect, useState } from "react";
import { Check } from "lucide-react";
import { api, errorMessage, type AppSettings } from "./api";

export type OneDriveStatus = {
  enabled: boolean; tenant_id: string; client_id: string; secret_configured: boolean;
  auth_mode: "application" | "personal"; connected: boolean;
  read_only: boolean; cache_days: number;
  cache: { cached_files: number; cached_bytes: number; expired_files: number; cache_days: number };
};

export type MicrosoftOAuthResponse = { code?: string; state?: string; error?: string };
export type OneDriveDeviceLogin = { flow_id: string; user_code: string; interval: number; expires_in: number };

export function OneDriveSettings({ onSaved }: { onSaved: (settings: AppSettings) => void }) {
  const [settings, setSettings] = useState<OneDriveStatus | null>(null);
  const [tenantId, setTenantId] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [authMode, setAuthMode] = useState<OneDriveStatus["auth_mode"]>("application");
  const [cacheDays, setCacheDays] = useState(30);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [message, setMessage] = useState("");
  const [deviceLogin, setDeviceLogin] = useState<OneDriveDeviceLogin | null>(null);

  async function load() {
    setBusy(true); setError("");
    try {
      const current = await api<OneDriveStatus>("/api/settings/onedrive");
      setSettings(current);
      setTenantId(current.tenant_id);
      setClientId(current.client_id);
      setEnabled(current.enabled);
      setAuthMode(current.auth_mode);
      setCacheDays(current.cache_days);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  useEffect(() => { void load(); }, []);
  useEffect(() => {
    if (!deviceLogin) return;
    let active = true;
    let timer: number;
    const poll = async () => {
      try {
        const result = await api<{ status: string; interval?: number }>("/api/settings/onedrive/device/poll", {
          method: "POST", body: JSON.stringify({ flow_id: deviceLogin.flow_id }),
        });
        if (!active) return;
        if (result.status === "pending") {
          timer = window.setTimeout(() => void poll(), (result.interval ?? deviceLogin.interval) * 1000);
        } else {
          setDeviceLogin(null);
          if (result.status === "connected") {
            setMessage("OneDrive-Konto verbunden.");
            await load();
          } else {
            setError(result.status === "declined" ? "Microsoft-Anmeldung abgelehnt." : "Microsoft-Geräteanmeldung abgelaufen. Bitte erneut starten.");
          }
        }
      } catch (failure) {
        if (active) { setDeviceLogin(null); setError(errorMessage(failure)); }
      }
    };
    timer = window.setTimeout(() => void poll(), deviceLogin.interval * 1000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [deviceLogin]);

  async function startDeviceLogin() {
    setBusy(true); setError(""); setMessage("");
    try {
      setDeviceLogin(await api<OneDriveDeviceLogin>("/api/settings/onedrive/device/start", { method: "POST" }));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function cancelDeviceLogin() {
    if (!deviceLogin) return;
    setBusy(true); setError("");
    try {
      await api("/api/settings/onedrive/device/cancel", { method: "POST", body: JSON.stringify({ flow_id: deviceLogin.flow_id }) });
      setDeviceLogin(null);
      setMessage("Geräteanmeldung abgebrochen.");
    } catch (failure) { setDeviceLogin(null); setError(errorMessage(failure)); await load(); }
    finally { setBusy(false); }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError(""); setSaved(false); setMessage("");
    try {
      const current = await api<OneDriveStatus>("/api/settings/onedrive", {
        method: "PUT",
        body: JSON.stringify({ enabled, auth_mode: authMode, tenant_id: authMode === "personal" ? "" : tenantId, client_id: clientId, client_secret: clientSecret, cache_days: cacheDays }),
      });
      setSettings(current);
      setClientSecret("");
      onSaved(await api<AppSettings>("/api/settings"));
      setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function openMicrosoftLogin(popup: Window) {
    try {
      const { authorize_url: authorizeUrl } = await api<{ authorize_url: string }>("/api/settings/onedrive/connect", {
        method: "POST",
        body: JSON.stringify({ redirect_uri: new URL("/onedrive-auth-callback.html", window.location.origin).href }),
      });
      return await new Promise<MicrosoftOAuthResponse>((resolve, reject) => {
        let settled = false;
        const finish = (result: MicrosoftOAuthResponse) => {
          if (settled) return;
          settled = true;
          window.removeEventListener("message", receiveMessage);
          window.clearInterval(poll);
          window.clearTimeout(timeout);
          popup.close();
          resolve(result);
        };
        const receiveMessage = (event: MessageEvent<unknown>) => {
          if (event.origin !== window.location.origin || event.source !== popup || !event.data || typeof event.data !== "object") return;
          const result = event.data as MicrosoftOAuthResponse & { type?: string };
          if (result.type !== "onedrive-auth-callback" || typeof result.state !== "string") return;
          finish(result);
        };
        window.addEventListener("message", receiveMessage);
        const poll = window.setInterval(() => {
          if (popup.closed) {
            settled = true;
            window.removeEventListener("message", receiveMessage);
            window.clearInterval(poll);
            window.clearTimeout(timeout);
            reject(new Error("Microsoft-Anmeldung wurde geschlossen."));
            return;
          }
          try {
            const callback = new URL(popup.location.href);
            if (callback.origin === window.location.origin && callback.pathname === "/onedrive-auth-callback.html") {
              finish({
                code: callback.searchParams.get("code") ?? undefined,
                state: callback.searchParams.get("state") ?? undefined,
                error: callback.searchParams.get("error") ?? undefined,
              });
            }
          } catch {
            // The popup is on Microsoft's origin until the registered callback loads.
          }
        }, 400);
        const timeout = window.setTimeout(() => {
          if (settled) return;
          settled = true;
          window.removeEventListener("message", receiveMessage);
          window.clearInterval(poll);
          popup.close();
          reject(new Error("Microsoft-Anmeldung ist abgelaufen. Bitte erneut starten."));
        }, 10 * 60 * 1000);
        popup.location.href = authorizeUrl;
      });
    } catch (failure) {
      popup.close();
      throw failure;
    }
  }

  async function connectionAction(action: "connect" | "disconnect") {
    setBusy(true); setError(""); setMessage("");
    try {
      if (action === "connect") {
        const popup = window.open("about:blank", "beiratio-microsoft-login", "popup,width=520,height=720");
        if (!popup) throw new Error("Das Microsoft-Anmeldefenster wurde vom Browser blockiert. Bitte Pop-ups für Beiratio erlauben.");
        const response = await openMicrosoftLogin(popup);
        if (typeof response.state !== "string" || (!response.code && !response.error)) {
          throw new Error("Microsoft hat keine gültige Anmeldeantwort geliefert.");
        }
        const result = await api<{ status: string }>("/api/settings/onedrive/connect/complete", {
          method: "POST",
          body: JSON.stringify({
            state: response.state,
            ...(response.code ? { code: response.code } : { error: response.error }),
          }),
        });
        setMessage(result.status === "connected" ? "OneDrive-Konto verbunden." : "Microsoft-Anmeldung abgelehnt. Bitte erneut versuchen.");
        await load();
      } else {
        const result = await api<{ status: string }>(`/api/settings/onedrive/${action}`, { method: "POST" });
        setMessage(result.status === "disconnected" ? "Anmeldung entfernt. Bestehende Dokumente und Cachedateien bleiben erhalten." : "Anmeldung entfernt.");
        await load();
      }
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function clearCache(expiredOnly: boolean) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api<{ removed_files: number; cache: OneDriveStatus["cache"] }>("/api/settings/onedrive/cache/clear", {
        method: "POST", body: JSON.stringify({ expired_only: expiredOnly }),
      });
      if (settings) setSettings({ ...settings, cache: result.cache });
      setMessage(`${result.removed_files} Cachedatei(en) entfernt.`);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <section className="panel settings-panel">
    <h2>OneDrive-Anbindung und Dateicache</h2>
    <p>Dokumente werden über Microsoft Graph ausschließlich lesend eingebunden. Das verbundene Konto gilt zentral für alle berechtigten Beiratio-Benutzer. Zugangsdaten und Anmeldetokens werden verschlüsselt gespeichert.</p>
    <form onSubmit={save}>
      <label className="checkbox-label"><input type="checkbox" checked={enabled} disabled={busy || !!deviceLogin} onChange={(event) => { setEnabled(event.target.checked); setSaved(false); }} />OneDrive-Anbindung aktivieren</label>
      <label className="form-label">Kontotyp<select value={authMode} disabled={busy || !!deviceLogin} onChange={(event) => { setAuthMode(event.target.value as OneDriveStatus["auth_mode"]); setSaved(false); }}>
        <option value="application">Geschäftlich (App-only)</option><option value="personal">Microsoft 365 Family / persönliches Konto</option>
      </select></label>
      {authMode === "application" && <label className="form-label">Microsoft Entra Tenant-ID<input required={enabled} maxLength={253} value={tenantId} disabled={busy} onChange={(event) => { setTenantId(event.target.value); setSaved(false); }} /></label>}
      <label className="form-label">Client-ID<input required={enabled} maxLength={253} value={clientId} disabled={busy || !!deviceLogin} onChange={(event) => { setClientId(event.target.value); setSaved(false); }} /></label>
      {authMode === "application" ? <label className="form-label">Client-Secret<input type="password" autoComplete="new-password" value={clientSecret} disabled={busy} placeholder={settings?.secret_configured ? "Gespeichertes Secret unverändert lassen" : "Client-Secret eintragen"} onChange={(event) => { setClientSecret(event.target.value); setSaved(false); }} /></label> :
        <p>In der App-Registrierung persönliche Microsoft-Konten und unter Authentication öffentliche Clientflows zulassen; für die Gerätecode-Anmeldung ist keine Rücksprung-URL nötig. Für das Anmeldefenster zusätzlich eine SPA-Rücksprung-URL mit <code>/onedrive-auth-callback.html</code> hinterlegen. Delegierte Graph-Berechtigung <code>Files.Read</code> verwenden; ein Client-Secret ist nicht nötig. Dokumente per OneDrive-Dateipfad verlinken, nicht per Freigabelink.</p>}
      <label className="form-label">Dateicache nach Tagen löschen<input type="number" min={1} max={3650} required value={cacheDays} disabled={busy || !!deviceLogin} onChange={(event) => { setCacheDays(Number(event.target.value)); setSaved(false); }} /><span>Standard: 30 Tage. Der Abruf erfolgt erst bei Vorschau oder Download; abgelaufene Dateien werden automatisch entfernt und bei erneuter Anzeige neu geladen.</span></label>
      <label className="checkbox-label"><input type="checkbox" checked disabled />Zugriffsmodus: nur lesend (Graph-Schreibzugriffe sind nicht implementiert)</label>
      {error && <div className="form-error" role="alert">{error}</div>}
      {saved && <p className="settings-success" role="status">OneDrive-Einstellungen gespeichert.</p>}
      <button type="submit" className="primary-button" disabled={busy || !!deviceLogin}><Check size={16} />{busy ? "Wird gespeichert …" : "OneDrive-Einstellungen speichern"}</button>
    </form>
    {authMode === "personal" && <section>
      <h3>Persönliches Microsoft-Konto</h3>
      <p>{settings?.connected ? "Konto verbunden. Zugriffstokens werden automatisch erneuert." : "Kein Konto verbunden."} Beim Kontowechsel bleiben Dokumentverweise und Cachedateien bestehen; Zugriffe auf bisherige Quellen können entfallen.</p>
      <div className="row-actions">
        <button type="button" className="outline-button" disabled={busy || !!deviceLogin || !settings?.enabled || settings.auth_mode !== "personal" || clientId !== settings.client_id} onClick={() => void connectionAction("connect")}>Mit Microsoft verbinden</button>
        <button type="button" className="outline-button" disabled={busy || !!deviceLogin || !settings?.enabled || settings.auth_mode !== "personal" || clientId !== settings.client_id} onClick={() => void startDeviceLogin()}>Mit Gerätecode verbinden</button>
        <button type="button" className="outline-button" disabled={busy || !!deviceLogin} onClick={() => void connectionAction("disconnect")}>Anmeldung entfernen</button>
      </div>
      <p>Das Anmeldefenster benötigt eine passende HTTPS-Rücksprungadresse oder localhost. Der Gerätecode funktioniert auch bei Zugriff über die Netzwerkadresse. E-Mail-Adresse, Passwort und Authenticator-Freigabe werden ausschließlich bei Microsoft eingegeben.</p>
      {deviceLogin && <div role="status">
        <p>Öffne <a href="https://microsoft.com/devicelogin" target="_blank" rel="noopener noreferrer">microsoft.com/devicelogin</a>, gib den Code <strong>{deviceLogin.user_code}</strong> ein und melde dich mit dem gewünschten Konto an. Bestätige nur eine selbst gestartete Anmeldung. Der Code ist {Math.ceil(deviceLogin.expires_in / 60)} Minuten gültig.</p>
        <p>Beiratio wartet auf die Bestätigung. Diese Seite währenddessen geöffnet lassen.</p>
        <button type="button" className="outline-button" disabled={busy} onClick={() => void cancelDeviceLogin()}>Geräteanmeldung abbrechen</button>
      </div>}
    </section>}
    <hr />
    <h3>Cacheverwaltung</h3>
    {settings ? <p>{settings.cache.cached_files} Dateien · {(settings.cache.cached_bytes / (1024 * 1024)).toFixed(1)} MiB · {settings.cache.expired_files} abgelaufen</p> : <p>Cacheinformationen werden geladen …</p>}
    {message && <p className="settings-success" role="status">{message}</p>}
    <div className="row-actions">
      <button type="button" className="outline-button" disabled={busy || !settings?.cache.expired_files} onClick={() => void clearCache(true)}>Abgelaufene Cachedateien löschen</button>
      <button type="button" className="outline-button" disabled={busy || !settings?.cache.cached_files} onClick={() => void clearCache(false)}>Gesamten Dateicache leeren</button>
      <button type="button" className="outline-button" disabled={busy || !!deviceLogin} onClick={() => void load()}>Aktualisieren</button>
    </div>
  </section>;
}
