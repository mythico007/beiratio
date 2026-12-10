import { FormEvent, useEffect, useState } from "react";
import { api, errorMessage, getCommunityId, type User } from "./api";
import { ClearableInput } from "./ClearableInput";
import { SortableTable } from "./SortableTable";
import { MailAssignmentActions } from "./MailAssignmentActions";

type Group = { id: number; name: string; user_ids: number[] };
type Policy = { min_length: number; uppercase: boolean; lowercase: boolean; digit: boolean; special: boolean };
type MfaPolicy = { required_for_all: boolean; user_ids: number[]; group_ids: number[]; allow_local_network: boolean; local_networks: string[]; trusted_proxies: string[] };
type MfaGroup = { id: number; name: string; community_name: string };
type Reminders = { enabled: boolean; lead_days: number; user_ids: number[]; group_ids: number[] };
type Inbox = {
  enabled: boolean; protocol: "graph" | "imap" | "pop3"; mailbox: string;
  host: string; port: number; security: "ssl" | "starttls"; username: string;
  password: string; password_configured: boolean; folder: string; subject_pattern: string;
  poll_interval_minutes: number; auto_create_unknown: boolean; default_category: string;
  default_priority: string; default_assignee: string;
};
type MailImport = {
  id: number; subject: string; sender: string; original_sender: string; forwarder: string;
  forwarded: boolean; received_at: string; number: string; work_item_id: number | null;
  work_item_number: string; status: string; detail: string; body: string;
  body_truncated: boolean; attachments: string[];
};
type Messaging = {
  provider: string; sender: string; smtp_configured: boolean; graph_configured: boolean; configured: boolean;
  smtp: { host: string; port: number; security: "starttls" | "ssl"; username: string; password_configured: boolean };
  graph: { tenant_id: string; client_id: string; client_secret_configured: boolean };
  reminders: Reminders; deliveries: { id: number; day: string; recipient: string; status: string; detail: string }[];
  inbox: Inbox; mailbox_state: { last_poll: string; last_error: string };
  mail_imports: MailImport[];
  work_items: { id: number; number: string; title: string }[];
};
type LoginEvent = { id: number; email: string; address: string; outcome: string; timestamp: string };
export type SecuritySection = "groups" | "messaging" | "account-security";
const outcomes: Record<string, string> = { success: "Erfolgreich", success_local: "Erfolgreich mit lokaler OTP-Ausnahme", success_mfa: "Erfolgreich mit App", success_recovery: "Erfolgreich mit Wiederherstellungscode", password_failed: "Passwort fehlgeschlagen", mfa_failed: "Zweiter Faktor fehlgeschlagen", reset_requested: "Passwortlink angefordert" };
const switchId = (ids: number[], id: number) => ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id];

export function SecurityAdmin({ section }: { section: SecuritySection }) {
  const [users, setUsers] = useState<User[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [group, setGroup] = useState<{ id?: number; name: string; user_ids: number[] }>({ name: "", user_ids: [] });
  const [rules, setRules] = useState<Policy | null>(null);
  const [mfaRules, setMfaRules] = useState<MfaPolicy | null>(null);
  const [allAccountUsers, setAllAccountUsers] = useState<User[]>([]);
  const [mfaGroups, setMfaGroups] = useState<MfaGroup[]>([]);
  const [localNetworks, setLocalNetworks] = useState("");
  const [trustedProxies, setTrustedProxies] = useState("");
  const [mail, setMail] = useState<Messaging | null>(null);
  const [smtpPassword, setSmtpPassword] = useState("");
  const [graphSecret, setGraphSecret] = useState("");
  const [events, setEvents] = useState<LoginEvent[]>([]);
  const [email, setEmail] = useState("");
  const [outcome, setOutcome] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    const [allUsers, allGroups, policy, messaging, logs, otp, otpGroups] = await Promise.all([
      api<User[]>("/api/users"), api<Group[]>("/api/groups"), api<Policy>("/api/settings/password-policy"),
      api<Messaging>("/api/settings/messaging"), api<LoginEvent[]>("/api/settings/login-events"),
      section === "account-security" ? api<MfaPolicy>("/api/settings/mfa-policy") : null,
      section === "account-security" ? api<MfaGroup[]>("/api/settings/mfa-groups") : [],
    ]);
    setUsers(allUsers.filter(user => user.role === "admin" || user.community_ids.includes(getCommunityId() ?? -1)));
    setAllAccountUsers([...allUsers].sort((a, b) => a.name.localeCompare(b.name, "de") || a.email.localeCompare(b.email, "de")));
    setMfaRules(otp); setMfaGroups(otpGroups);
    setLocalNetworks(otp?.local_networks.join("\n") ?? "");
    setTrustedProxies(otp?.trusted_proxies.join("\n") ?? "");
    setGroups(allGroups); setRules(policy); setMail(messaging); setEvents(logs);
  }
  useEffect(() => { void load().catch(e => setError(errorMessage(e))); }, []);
  async function act(action: () => Promise<unknown>, success: string, reload = true) {
    setBusy(true); setError(""); setMessage("");
    try { await action(); if (reload) await load(); setMessage(success); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  function saveGroup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const { id, ...body } = group;
    void act(async () => {
      await api(id ? `/api/groups/${id}` : "/api/groups", { method: id ? "PUT" : "POST", body: JSON.stringify(body) });
      setGroup({ name: "", user_ids: [] });
    }, "Gruppe gespeichert.");
  }
  return <section className="panel settings-panel"><h2>{section === "groups" ? "Benutzergruppen" : section === "messaging" ? "E-Mail & Erinnerungen" : "Kontoschutz & Anmeldeprotokoll"}</h2>
    {error && <p className="form-error" role="alert">{error}</p>}
    {section === "groups" ? <>
      <p>Gruppen gelten für die aktuelle WEG und dienen der Organisation und als Mailverteiler; im Kontoschutz können sie außerdem für die OTP-Pflicht ausgewählt werden. Sie erteilen keine zusätzlichen Rechte. Empfänger erhalten nur Erinnerungen zu lesbaren Bereichen und bei weiterhin bestehendem WEG-Zugriff.</p>
      <ul>{groups.map(entry => <li key={entry.id}>{entry.name} ({entry.user_ids.length}) <button disabled={busy} className="text-button" onClick={() => setGroup(entry)}>Bearbeiten</button> <button disabled={busy} className="text-button" onClick={() => { if (window.confirm(`Gruppe „${entry.name}“ löschen?`)) void act(() => api(`/api/groups/${entry.id}`, { method: "DELETE" }), "Gruppe gelöscht."); }}>Löschen</button></li>)}</ul>
      <form onSubmit={saveGroup}><h3>{group.id ? "Gruppe bearbeiten" : "Neue Gruppe"}</h3>
        <label className="form-label">Name<input required maxLength={120} value={group.name} disabled={busy} onChange={e => setGroup({ ...group, name: e.target.value })} /></label>
        {users.map(user => <label className="checkbox-label" key={user.id}><input type="checkbox" disabled={busy} checked={group.user_ids.includes(user.id)} onChange={() => setGroup({ ...group, user_ids: switchId(group.user_ids, user.id) })} />{user.name} ({user.email}){!user.active ? " – deaktiviert" : ""}</label>)}
        <button className="primary-button" disabled={busy}>Gruppe speichern</button>{group.id && <button type="button" className="text-button" onClick={() => setGroup({ name: "", user_ids: [] })}>Abbrechen</button>}
      </form>
    </> : section === "messaging" ? mail && <>
      <p>Versanddienst und Zugangsdaten gelten global für Passwortlinks und Erinnerungen. Zugangsdaten werden verschlüsselt gespeichert; leere Passwortfelder behalten ein bereits gespeichertes Passwort bei. Empfänger und Vorlauf gelten je WEG. Automatische Prüfung täglich ab 06:00 UTC.</p>
      <p>Absender: {mail.sender || "nicht konfiguriert"} · SMTP: {mail.smtp_configured ? "konfiguriert" : "fehlt"} · Microsoft Graph: {mail.graph_configured ? "konfiguriert" : "fehlt"}</p>
      <form onSubmit={event => {
        event.preventDefault();
        void act(() => api("/api/settings/mail-config", { method: "PUT", body: JSON.stringify({
          provider: mail.provider, sender: mail.sender, smtp_host: mail.smtp.host, smtp_port: mail.smtp.port,
          smtp_security: mail.smtp.security, smtp_username: mail.smtp.username, smtp_password: smtpPassword,
          graph_tenant_id: mail.graph.tenant_id, graph_client_id: mail.graph.client_id, graph_client_secret: graphSecret,
        }) }), "E-Mail-Einstellungen gespeichert.");
        setSmtpPassword("");
        setGraphSecret("");
      }}>
        <label className="form-label">Versanddienst<select value={mail.provider} disabled={busy} onChange={e => setMail({ ...mail, provider: e.target.value })}><option value="smtp">SMTP</option><option value="graph">Microsoft 365 / Graph</option></select></label>
        <label className="form-label">Absender-E-Mail<input type="email" required maxLength={255} value={mail.sender} disabled={busy} onChange={e => setMail({ ...mail, sender: e.target.value })} /></label>
        {mail.provider === "smtp" ? <>
          <label className="form-label">SMTP-Server<input required maxLength={253} value={mail.smtp.host} disabled={busy} onChange={e => setMail({ ...mail, smtp: { ...mail.smtp, host: e.target.value } })} /></label>
          <label className="form-label">Port<input type="number" min={1} max={65535} required value={mail.smtp.port} disabled={busy} onChange={e => setMail({ ...mail, smtp: { ...mail.smtp, port: Number(e.target.value) } })} /></label>
          <label className="form-label">Verschlüsselung<select value={mail.smtp.security} disabled={busy} onChange={e => setMail({ ...mail, smtp: { ...mail.smtp, security: e.target.value as "starttls" | "ssl" } })}><option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option></select></label>
          <label className="form-label">SMTP-Benutzername<input required maxLength={255} value={mail.smtp.username} disabled={busy} onChange={e => setMail({ ...mail, smtp: { ...mail.smtp, username: e.target.value } })} /></label>
          <label className="form-label">SMTP-Passwort{mail.smtp.password_configured && <span> (bereits hinterlegt; leer lassen zum Beibehalten)</span>}<input type="password" autoComplete="new-password" maxLength={4000} value={smtpPassword} disabled={busy} onChange={e => setSmtpPassword(e.target.value)} /></label>
        </> : <>
          <label className="form-label">Microsoft-Tenant-ID<input required maxLength={253} value={mail.graph.tenant_id} disabled={busy} onChange={e => setMail({ ...mail, graph: { ...mail.graph, tenant_id: e.target.value } })} /></label>
          <label className="form-label">Client-ID<input required maxLength={253} value={mail.graph.client_id} disabled={busy} onChange={e => setMail({ ...mail, graph: { ...mail.graph, client_id: e.target.value } })} /></label>
          <label className="form-label">Client-Secret{mail.graph.client_secret_configured && <span> (bereits hinterlegt; leer lassen zum Beibehalten)</span>}<input type="password" autoComplete="new-password" maxLength={4000} value={graphSecret} disabled={busy} onChange={e => setGraphSecret(e.target.value)} /></label>
        </>}
        <button className="primary-button" disabled={busy}>E-Mail-Einstellungen speichern</button>
      </form>
      <button className="outline-button" disabled={busy} onClick={() => void act(() => api("/api/settings/mail-test", { method: "POST" }), "Test-E-Mail vom Versanddienst angenommen.")}>Test an mein Konto senden</button>
      <form onSubmit={event => {
        event.preventDefault();
        void act(async () => {
          await api("/api/settings/mailbox", {
            method: "PUT", body: JSON.stringify({ ...mail.inbox, password_configured: undefined }),
          });
        }, "Posteingangsregeln gespeichert.");
      }}>
        <h3>E-Mail-Postfach dieser WEG</h3>
        <p>Weiterleitungen bleiben als solche gekennzeichnet; ursprünglicher Absender und weiterleitendes Konto werden getrennt angezeigt. Die Betreffregel muss eine benannte Gruppe <code>(?P&lt;number&gt;...)</code> für die Vorgangsnummer enthalten.</p>
        <label className="checkbox-label"><input type="checkbox" checked={mail.inbox.enabled} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, enabled: event.target.checked } })} />Posteingang regelmäßig prüfen</label>
        <label className="form-label">Abrufprotokoll<select value={mail.inbox.protocol} disabled={busy} onChange={event => {
          const protocol = event.target.value as Inbox["protocol"];
          const port = protocol === "pop3" ? (mail.inbox.security === "ssl" ? 995 : 110)
            : protocol === "imap" ? (mail.inbox.security === "ssl" ? 993 : 143) : mail.inbox.port;
          setMail({ ...mail, inbox: { ...mail.inbox, protocol, port } });
        }}><option value="graph">Microsoft Graph</option><option value="imap">IMAP</option><option value="pop3">POP3</option></select></label>
        <label className="form-label">Postfachadresse<input type="email" required={mail.inbox.enabled} maxLength={255} value={mail.inbox.mailbox} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, mailbox: event.target.value } })} /></label>
        {mail.inbox.protocol !== "graph" && <>
          <label className="form-label">Server<input required={mail.inbox.enabled} maxLength={253} value={mail.inbox.host} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, host: event.target.value } })} /></label>
          <label className="form-label">Port<input type="number" min={1} max={65535} required={mail.inbox.enabled} value={mail.inbox.port} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, port: Number(event.target.value) } })} /></label>
          <label className="form-label">Transportverschlüsselung<select value={mail.inbox.security} disabled={busy} onChange={event => {
            const security = event.target.value as Inbox["security"];
            const port = mail.inbox.protocol === "pop3" ? (security === "ssl" ? 995 : 110) : (security === "ssl" ? 993 : 143);
            setMail({ ...mail, inbox: { ...mail.inbox, security, port } });
          }}><option value="ssl">SSL/TLS</option><option value="starttls">STARTTLS</option></select></label>
          <label className="form-label">Benutzername<input required={mail.inbox.enabled} maxLength={255} value={mail.inbox.username} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, username: event.target.value } })} /></label>
          <label className="form-label">Postfachpasswort{mail.inbox.password_configured && <span> (bereits hinterlegt; leer lassen zum Beibehalten)</span>}<input type="password" autoComplete="new-password" maxLength={4000} value={mail.inbox.password} disabled={busy} required={mail.inbox.enabled && !mail.inbox.password_configured} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, password: event.target.value } })} /></label>
          <p>IMAP liest den Ordner schreibgeschützt. POP3 hat keine Ordnerauswahl; es prüft die bis zu 250 neuesten Nachrichten und löscht keine E-Mails. TLS/SSL ist erforderlich.</p>
        </>}
        {mail.inbox.protocol !== "pop3" && <label className="form-label">Ordner<input required maxLength={120} value={mail.inbox.folder} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, folder: event.target.value } })} /></label>}
        {mail.inbox.protocol === "graph" && <p>Microsoft Graph benötigt für die App-Registrierung die Anwendungsberechtigung <code>Mail.Read</code> mit Administratoreinwilligung.</p>}
        <label className="form-label">Betreffregel (Regex)<input required maxLength={200} value={mail.inbox.subject_pattern} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, subject_pattern: event.target.value } })} /></label>
        <p>Beispiel für Ihr Format: <code>{String.raw`\[(?P<number>0116_\d{6}(?:_\d{2})?)\]`}</code>. Die Regex muss eine benannte Gruppe <code>(?P&lt;number&gt;...)</code> enthalten. Neue Regeln werden nach dem Speichern verwendet.</p>
        <label className="form-label">Prüfintervall in Minuten<input type="number" min={1} max={60} required value={mail.inbox.poll_interval_minutes} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, poll_interval_minutes: Number(event.target.value) } })} /></label>
        <label className="checkbox-label"><input type="checkbox" checked={mail.inbox.auto_create_unknown} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, auto_create_unknown: event.target.checked } })} />Unbekannte Vorgangsnummern automatisch als Vorgang anlegen</label>
        {mail.inbox.auto_create_unknown && <>
          <label className="form-label">Standardkategorie<input required maxLength={100} value={mail.inbox.default_category} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, default_category: event.target.value } })} /></label>
          <label className="form-label">Standardpriorität<select value={mail.inbox.default_priority} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, default_priority: event.target.value } })}>
            {["Niedrig", "Mittel", "Hoch"].map(value => <option key={value}>{value}</option>)}
          </select></label>
          <label className="form-label">Zuständig<input maxLength={120} value={mail.inbox.default_assignee} disabled={busy} onChange={event => setMail({ ...mail, inbox: { ...mail.inbox, default_assignee: event.target.value } })} /></label>
        </>}
        <button className="primary-button" disabled={busy}>Postfachregeln speichern</button>
      </form>
      <p>Letzter Lauf: {mail.mailbox_state.last_poll ? new Date(mail.mailbox_state.last_poll).toLocaleString("de-DE") : "noch nicht geprüft"}</p>
      {mail.mailbox_state.last_error && <p className="form-error" role="alert">Posteingangsfehler: {mail.mailbox_state.last_error}</p>}
      <button className="outline-button" disabled={busy || !mail.inbox.enabled} onClick={() => void act(async () => {
        const result = await api<{ errors: string[] }>("/api/settings/mailbox/poll", { method: "POST" });
        const refreshed = await api<Messaging>("/api/settings/messaging");
        setMail(current => current ? { ...refreshed, inbox: current.inbox } : refreshed);
        if (result.errors.length) throw new Error(result.errors.join(" "));
      }, "Postfach geprüft.", false)}>Postfach jetzt prüfen</button>
      <div className="table-scroll"><SortableTable storageKey="mail-imports"><thead><tr>
        <th>Eingang</th><th>E-Mail</th><th>Absender</th><th>Vorgang</th><th>Status</th>
      </tr></thead><tbody>{mail.mail_imports.map(entry => <tr key={entry.id}>
        <td data-sort-value={entry.received_at}>{entry.received_at ? new Date(entry.received_at).toLocaleString("de-DE") : "–"}</td>
        <td><strong>{entry.subject}</strong><details><summary>Nachricht anzeigen</summary><pre>{entry.body}{entry.body_truncated ? "\n\n[… gekürzt …]" : ""}</pre>
          {entry.attachments.length > 0 && <p>Anlagen am Vorgang: {entry.attachments.join(", ")}</p>}</details></td>
        <td>{entry.forwarded ? <><strong>Weitergeleitet</strong><br />Weitergeleitet von: {entry.forwarder || entry.sender || "unbekannt"}<br />Ursprünglicher Absender: {entry.original_sender || "nicht ermittelt"}</>
          : <>{entry.sender || "unbekannt"}{entry.original_sender && <><br />Ursprünglicher Absender: {entry.original_sender}</>}</>}</td>
        <td>{entry.work_item_number || entry.number || "–"}
          <MailAssignmentActions id={entry.id} subject={entry.subject} workItemId={entry.work_item_id} items={mail.work_items} onChanged={load} />
        </td>
        <td>{entry.status} · {entry.detail}</td>
      </tr>)}</tbody></SortableTable></div>
      <form onSubmit={event => { event.preventDefault(); void act(() => api("/api/settings/reminders", { method: "PUT", body: JSON.stringify(mail.reminders) }), "Erinnerungen gespeichert."); }}>
        <h3>Erinnerungen dieser WEG</h3><label className="checkbox-label"><input type="checkbox" checked={mail.reminders.enabled} disabled={busy} onChange={e => setMail({ ...mail, reminders: { ...mail.reminders, enabled: e.target.checked } })} />Automatischen Versand aktivieren</label>
        <label className="form-label">Tage vor Frist<input type="number" min={0} max={365} required disabled={busy} value={mail.reminders.lead_days} onChange={e => setMail({ ...mail, reminders: { ...mail.reminders, lead_days: Number(e.target.value) } })} /></label>
        <h4>Einzelne Empfänger</h4>{users.filter(user => user.active).map(user => <label className="checkbox-label" key={user.id}><input type="checkbox" disabled={busy} checked={mail.reminders.user_ids.includes(user.id)} onChange={() => setMail({ ...mail, reminders: { ...mail.reminders, user_ids: switchId(mail.reminders.user_ids, user.id) } })} />{user.name} ({user.email})</label>)}
        <h4>Gruppen</h4>{groups.map(entry => <label className="checkbox-label" key={entry.id}><input type="checkbox" disabled={busy} checked={mail.reminders.group_ids.includes(entry.id)} onChange={() => setMail({ ...mail, reminders: { ...mail.reminders, group_ids: switchId(mail.reminders.group_ids, entry.id) } })} />{entry.name}</label>)}
        <button className="primary-button" disabled={busy}>Erinnerungen speichern</button>
      </form>
      <p>Pro Empfänger und WEG maximal eine Fristenmail pro Tag. „sending“ nach einem Serverabbruch bedeutet unklare Zustellung; kein automatischer erneuter Versand am gleichen Tag. Fehlgeschlagene Übertragungen werden angezeigt, nicht als erfolgreich behandelt.</p>
      <button className="outline-button" disabled={busy} onClick={() => void act(() => api("/api/settings/reminders/run", { method: "POST" }), "Prüflauf abgeschlossen; Versandstatus unten kontrollieren.")}>Fristen jetzt prüfen</button>
      <div className="table-scroll"><SortableTable storageKey="mail-deliveries"><thead><tr><th>Tag</th><th>Empfänger</th><th>Status</th><th>Hinweis</th></tr></thead><tbody>{mail.deliveries.map(entry => <tr key={entry.id}><td>{entry.day}</td><td>{entry.recipient}</td><td>{entry.status}</td><td>{entry.detail}</td></tr>)}</tbody></SortableTable></div>
    </> : <>
      {rules && <form onSubmit={event => { event.preventDefault(); void act(() => api("/api/settings/password-policy", { method: "PUT", body: JSON.stringify(rules) }), "Passwortrichtlinie gespeichert."); }}>
        <h3>Passwortrichtlinie</h3><p>Gilt bei Benutzeranlage, Passwortänderung und Zurücksetzen. Bereits bestehende Passwörter werden nicht nachträglich überprüft.</p>
        <label className="form-label">Mindestlänge<input type="number" required min={12} max={128} disabled={busy} value={rules.min_length} onChange={e => setRules({ ...rules, min_length: Number(e.target.value) })} /></label>
        {(["uppercase", "lowercase", "digit", "special"] as const).map((key, index) => <label className="checkbox-label" key={key}><input type="checkbox" disabled={busy} checked={rules[key]} onChange={e => setRules({ ...rules, [key]: e.target.checked })} />{["Großbuchstabe", "Kleinbuchstabe", "Ziffer", "Sonderzeichen"][index]} erforderlich</label>)}
        <button className="primary-button" disabled={busy}>Richtlinie speichern</button>
      </form>}
      {mfaRules && <form onSubmit={event => {
        event.preventDefault();
        const networks = (value: string) => value.split(/[\n,;]+/).map(entry => entry.trim()).filter(Boolean);
        void act(() => api("/api/settings/mfa-policy", { method: "PUT", body: JSON.stringify({
          ...mfaRules, local_networks: networks(localNetworks), trusted_proxies: networks(trustedProxies),
        }) }), "OTP-Richtlinie gespeichert.");
      }}>
        <h3>Verpflichtende OTP-Anmeldung</h3>
        <p>Gilt global über alle WEGs. Administratoren benötigen im Produktivbetrieb immer OTP, auch im lokalen Netzwerk. Andere Konten können OTP weiterhin freiwillig im Profil aktivieren. Neue Pflichten gelten auch für bestehende Sitzungen: Ohne OTP ist eine erneute Anmeldung mit Einrichtung oder Bestätigung erforderlich.</p>
        <label className="checkbox-label"><input type="checkbox" disabled={busy} checked={mfaRules.required_for_all} onChange={e => setMfaRules({ ...mfaRules, required_for_all: e.target.checked })} />OTP für alle Benutzer verpflichtend</label>
        <h4>Einzelne Benutzer (alle WEGs)</h4>
        {allAccountUsers.map(user => <label className="checkbox-label" key={user.id}><input type="checkbox" disabled={busy} checked={mfaRules.user_ids.includes(user.id)} onChange={() => setMfaRules({ ...mfaRules, user_ids: switchId(mfaRules.user_ids, user.id) })} />{user.name} ({user.email}){user.role === "admin" ? " – Administrator, bereits verpflichtend" : !user.active ? " – deaktiviert" : ""}</label>)}
        <h4>Benutzergruppen</h4>
        <p>Für Mitglieder ausgewählter Gruppen ist OTP verpflichtend. Änderungen der Gruppenmitgliedschaft wirken sofort. Einzel- und Gruppenauswahl bleiben beim Aktivieren der Pflicht für alle erhalten.</p>
        {mfaGroups.length ? mfaGroups.map(entry => <label className="checkbox-label" key={entry.id}><input type="checkbox" disabled={busy} checked={mfaRules.group_ids.includes(entry.id)} onChange={() => setMfaRules({ ...mfaRules, group_ids: switchId(mfaRules.group_ids, entry.id) })} />{entry.name} ({entry.community_name})</label>) : <p>Noch keine Benutzergruppen angelegt.</p>}
        <h4>Ausnahme für das lokale Netzwerk</h4>
        <label className="checkbox-label"><input type="checkbox" disabled={busy} checked={mfaRules.allow_local_network} onChange={e => setMfaRules({ ...mfaRules, allow_local_network: e.target.checked })} />Ohne OTP aus den konfigurierten lokalen Netzen anmelden (nicht für Administratoren)</label>
        <p>Standardmäßig deaktiviert. Die Ausnahme gilt auch bei freiwillig eingerichtetem OTP. Ohne OTP ausgestellte lokale Sitzungen funktionieren nur innerhalb dieser Netze. Private IP-Adressen allein reichen nicht aus.</p>
        <label className="form-label">Lokale Client-Netze (CIDR, ein Netz pro Zeile)<textarea aria-label="Lokale Client-Netze (CIDR, ein Netz pro Zeile)" disabled={busy} required={mfaRules.allow_local_network} rows={3} placeholder={"192.168.1.0/24\nfd00:1234::/64"} value={localNetworks} onChange={e => setLocalNetworks(e.target.value)} /></label>
        <label className="form-label">Vertrauenswürdige Reverse-Proxys (CIDR, ein Netz pro Zeile)<textarea aria-label="Vertrauenswürdige Reverse-Proxys (CIDR, ein Netz pro Zeile)" disabled={busy} rows={3} placeholder={"172.18.0.2/32"} value={trustedProxies} onChange={e => setTrustedProxies(e.target.value)} /></label>
        <p>Nur tatsächliche Proxy-Adressen eintragen, nicht das gesamte Client-Netz. Hinter einem Proxy sind dessen vertrauenswürdige Adresse und eine korrekte X-Forwarded-For-Kette nötig; sonst bleibt OTP erforderlich. Die API muss ohne automatische Proxy-Header-Auswertung starten (<code>--no-proxy-headers</code>, im Docker-Image bereits gesetzt). Die Netze 0.0.0.0/0 und ::/0 sind nicht erlaubt.</p>
        <button className="primary-button" disabled={busy}>OTP-Richtlinie speichern</button>
      </form>}
      <h3>Anmeldeprotokoll</h3><p>Letzte 500 Treffer. Die Adresse ist die direkte Verbindung zum API-Server; hinter einem Proxy kann dies dessen Adresse sein.</p>
      <form onSubmit={event => { event.preventDefault(); void act(async () => setEvents(await api<LoginEvent[]>(`/api/settings/login-events?${new URLSearchParams({ email, outcome })}`)), "Protokoll geladen.", false); }}>
        <label className="form-label">E-Mail (exakt)<ClearableInput type="email" value={email} onValueChange={setEmail} clearLabel="E-Mail-Filter löschen" /></label>
        <label className="form-label">Ergebnis<select value={outcome} onChange={e => setOutcome(e.target.value)}><option value="">Alle</option>{Object.entries(outcomes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <button className="outline-button" disabled={busy}>Filtern / Aktualisieren</button>
      </form>
      <div className="table-scroll"><SortableTable storageKey="security-events"><thead><tr><th>Zeit</th><th>Konto</th><th>Adresse</th><th>Ergebnis</th></tr></thead><tbody>{events.map(event => <tr key={event.id}><td data-sort-value={event.timestamp}>{new Date(event.timestamp).toLocaleString("de-DE")}</td><td>{event.email}</td><td>{event.address}</td><td>{outcomes[event.outcome] || event.outcome}</td></tr>)}</tbody></SortableTable></div>
    </>}
    {message && <p className="settings-success" role="status">{message}</p>}
  </section>;
}
