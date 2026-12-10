import { FormEvent, useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { api, errorMessage, type User } from "./api";
import { version } from "../package.json";

export type AuthResult = { access_token: string; user: User; recovery_codes?: string[] };
export type AuthChallenge = { challenge: string; mfa_setup_required?: boolean; mfa_required?: boolean; remember_me?: boolean };

export function MfaFlow({ challenge, onAuthenticated, onCancel }: {
  challenge: AuthChallenge; onAuthenticated: (result: AuthResult) => void | Promise<void>; onCancel: () => void;
}) {
  const [secret, setSecret] = useState("");
  const [uri, setUri] = useState("");
  const [code, setCode] = useState("");
  const [result, setResult] = useState<AuthResult | null>(null);
  const [stored, setStored] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!challenge.mfa_setup_required) return;
    let active = true;
    api<{ secret: string; uri: string }>("/api/auth/mfa/setup", {
      method: "POST", body: JSON.stringify({ challenge: challenge.challenge }),
    }).then(value => { if (active) { setSecret(value.secret); setUri(value.uri); } })
      .catch(failure => { if (active) setError(errorMessage(failure)); });
    return () => { active = false; };
  }, [challenge]);
  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const response = await api<AuthResult>("/api/auth/mfa/verify", {
        method: "POST", body: JSON.stringify({ challenge: challenge.challenge, code, remember_me: challenge.remember_me ?? false }),
      });
      if (response.recovery_codes) setResult(response);
      else await onAuthenticated(response);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <div className="security-screen"><section className="panel settings-panel">
    <h1>{result ? "Wiederherstellungscodes sichern" : challenge.mfa_setup_required ? "Authenticator einrichten" : "Zwei-Faktor-Anmeldung"}</h1>
    {result ? <>
      <p>Diese zehn Codes werden nur einmal angezeigt. Jeder Code funktioniert genau einmal. Sicher getrennt vom Passwort aufbewahren; ohne App oder Codes ist keine Anmeldung möglich.</p>
      <pre className="security-codes">{result.recovery_codes?.join("\n")}</pre>
      <label className="checkbox-label"><input type="checkbox" checked={stored} onChange={e => setStored(e.target.checked)} />Ich habe die Codes sicher gespeichert.</label>
      <button className="primary-button" disabled={!stored} onClick={() => onAuthenticated(result)}>Weiter zu Beiratio</button>
    </> : <form onSubmit={verify}>
      {challenge.mfa_setup_required && <>
        <p>Den QR-Code mit einer Authenticator-App scannen oder den Schlüssel manuell als zeitbasiertes Konto eingeben (TOTP, 6 Stellen, 30 Sekunden). Bei verpflichtender OTP-Anmeldung muss die Einrichtung vor dem Zugriff auf Beiratio abgeschlossen werden.</p>
        {secret && uri && <><div className="security-qr"><QRCodeSVG value={uri} size={240} marginSize={4} level="M" title="QR-Code zur Einrichtung der Authenticator-App" /></div>
          <p>Alternativ manuell eingeben:</p><code className="security-secret">{secret}</code><p><a href={uri}>In Authenticator-App öffnen</a></p></>}
        <p>Bei weiteren Geräten denselben Schlüssel nur während dieser Einrichtung übernehmen. Die Uhrzeit des Geräts muss korrekt sein.</p>
      </>}
      <label className="form-label">{challenge.mfa_setup_required ? "Sechsstelliger App-Code" : "App-Code oder Wiederherstellungscode"}<input autoComplete="one-time-code" required autoFocus maxLength={100} value={code} disabled={busy} onChange={e => setCode(e.target.value)} /></label>
      <button className="primary-button" disabled={busy || (challenge.mfa_setup_required && !secret)}>{busy ? "Wird geprüft …" : "Bestätigen"}</button>
      <button type="button" className="text-button" disabled={busy} onClick={onCancel}>Abbrechen</button>
    </form>}
    {error && <p className="form-error" role="alert">{error}</p>}
  </section></div>;
}

export function PasswordRecovery({ token, onBack }: { token?: string; onBack: () => void }) {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (token && fields.get("password") !== fields.get("confirm")) { setError("Passwörter stimmen nicht überein."); return; }
    setBusy(true); setError(""); setMessage("");
    try {
      if (token) {
        await api("/api/auth/reset-password", { method: "POST", body: JSON.stringify({ token, password: fields.get("password") }) });
        history.replaceState(null, "", location.pathname + location.search);
        setMessage("Passwort geändert. Bitte erneut anmelden; Zwei-Faktor-Anmeldung bleibt aktiv.");
      } else {
        const result = await api<{ detail: string }>("/api/auth/forgot-password", {
          method: "POST", body: JSON.stringify({ email: fields.get("email") }),
        });
        setMessage(result.detail);
      }
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <div className="security-screen"><section className="panel settings-panel"><h1>{token ? "Neues Passwort setzen" : "Passwort vergessen"}</h1>
    <form onSubmit={submit}>{token ? <>
      <label className="form-label">Neues Passwort<input type="password" name="password" minLength={12} maxLength={1024} autoComplete="new-password" required disabled={busy || !!message} /></label>
      <label className="form-label">Wiederholen<input type="password" name="confirm" minLength={12} maxLength={1024} autoComplete="new-password" required disabled={busy || !!message} /></label>
    </> : <label className="form-label">E-Mail-Adresse<input type="email" name="email" autoComplete="email" required disabled={busy} /></label>}
      <button className="primary-button" disabled={busy || (!!token && !!message)}>{busy ? "Bitte warten …" : token ? "Passwort speichern" : "Passwortlink anfordern"}</button>
    </form>
    {error && <p className="form-error" role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    <button className="text-button" onClick={onBack}>Zurück zur Anmeldung</button><p>Beiratio · Version {version}</p>
  </section></div>;
}

export function ProfileEditor({ user, onSaved }: { user: User; onSaved: (user: User) => void }) {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const form = event.currentTarget;
    setBusy(true); setError(""); setMessage("");
    try {
      const updated = await api<User>("/api/auth/profile", {
        method: "PUT", body: JSON.stringify(Object.fromEntries(fields.entries())),
      });
      onSaved(updated);
      const password = form.elements.namedItem("current_password");
      if (password instanceof HTMLInputElement) password.value = "";
      setMessage("Profil gespeichert.");
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <form onSubmit={save}><h3>Profil bearbeiten</h3>
    <label className="form-label">Name<input name="name" defaultValue={user.name} maxLength={120} required disabled={busy} /></label>
    <label className="form-label">E-Mail<input name="email" type="email" defaultValue={user.email} required disabled={busy} /></label>
    <label className="form-label">Mit bisherigem Passwort bestätigen<input name="current_password" type="password" autoComplete="current-password" required disabled={busy} /></label>
    {error && <p className="form-error" role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    <button className="outline-button" disabled={busy}>Profil speichern</button>
  </form>;
}

export function AccountMfa({ onAuthenticated }: { onAuthenticated: (result: AuthResult) => void }) {
  const [status, setStatus] = useState<{ enabled: boolean; required: boolean; local_exempt: boolean; recovery_codes_remaining: number } | null>(null);
  const [challenge, setChallenge] = useState<AuthChallenge | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<typeof status>("/api/auth/security").then(setStatus).catch(e => setError(errorMessage(e))); }, []);
  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    const form = new FormData(event.currentTarget);
    try {
      const result = await api<{ challenge: string }>("/api/auth/mfa/enroll", {
        method: "POST", body: JSON.stringify({ current_password: form.get("password") }),
      });
      setChallenge({ challenge: result.challenge, mfa_setup_required: true });
    } catch (e) { setError(errorMessage(e)); }
  }
  return <section><h3>Zwei-Faktor-Anmeldung</h3>
    {status && <p>{status.enabled ? `Aktiv · ${status.recovery_codes_remaining} Wiederherstellungscodes übrig` : "Noch nicht eingerichtet"}{status.required ? " · Für dieses Konto verpflichtend" : ""}{status.local_exempt ? " · Aktuell gilt die lokale OTP-Ausnahme" : ""}</p>}
    {status && !status.enabled && <form onSubmit={start}><label className="form-label">Bisheriges Passwort<input type="password" name="password" autoComplete="current-password" required /></label><button className="outline-button">Authenticator einrichten</button></form>}
    {challenge && <MfaFlow challenge={challenge} onCancel={() => setChallenge(null)} onAuthenticated={result => { onAuthenticated(result); setChallenge(null); setStatus(previous => ({ enabled: true, required: previous?.required ?? false, local_exempt: previous?.local_exempt ?? false, recovery_codes_remaining: 10 })); }} />}
    {error && <p className="form-error" role="alert">{error}</p>}
  </section>;
}
