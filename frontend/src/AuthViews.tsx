import { FormEvent, useState } from "react";
import { Activity, Building2, Eye, EyeOff, LogOut, ShieldCheck, X } from "lucide-react";
import { api, errorMessage, type CommunityChoice, type User } from "./api";
import { version } from "../package.json";
import { PasswordRecovery, ProfileEditor, AccountMfa, type AuthResult } from "./AccountControls";
import { SortableTable } from "./SortableTable";
import { Row, roles } from "./appModel";
import { Status, EmptyState, formatDate } from "./appCommon";

export function Login({ onSubmit, error, notice, logoUrl }: { onSubmit: (event: FormEvent<HTMLFormElement>) => void; error: string; notice: string; logoUrl: string | null }) {
  const [showPassword, setShowPassword] = useState(false);
  const [forgot, setForgot] = useState(false);
  if (forgot) return <PasswordRecovery onBack={() => setForgot(false)} />;
  return <div className="login-page"><div className="login-art"><div className="art-glow" /><div className="art-grid" /><img className="login-building" src="/weg-gebauede.png" alt="Wohngebäude in einer grünen Wohnanlage" /><div className="art-content"><div className="brand brand-light"><BrandSymbol logoUrl={logoUrl} /><div><strong>beiratio</strong><span>WEG-Board</span></div></div><div className="art-copy"><span className="eyebrow">DAS DIGITALE BEIRATSPORTAL</span><h1>Gemeinsam den<br /><em>Überblick</em> behalten.</h1><p>Alle Vorgänge, Beschlüsse und Dokumente Ihrer Gemeinschaft an einem sicheren Ort.</p></div><div className="art-footer"><ShieldCheck size={17} /> Transparenz. Ordnung. Vertrauen.</div></div></div><div className="login-main"><form className="login-form" onSubmit={onSubmit}><div className="login-mobile-brand"><BrandSymbol logoUrl={logoUrl} /><strong>beiratio</strong></div><div className="login-heading"><span className="eyebrow">WILLKOMMEN ZURÜCK</span><h2>Anmelden</h2><p>Melden Sie sich mit Ihrem Konto an.</p></div><label className="form-label">E-Mail-Adresse<input name="email" type="email" autoComplete="username" placeholder="name@beispiel.de" required /></label>
    <div className="form-label login-password"><label htmlFor="login-password">Passwort</label><div className="password-input">
      <input id="login-password" name="password" type={showPassword ? "text" : "password"} autoComplete="current-password" placeholder="Ihr Passwort" required />
      <button className="icon-button" type="button" aria-label={showPassword ? "Passwort verbergen" : "Passwort anzeigen"} aria-pressed={showPassword} aria-controls="login-password" title={showPassword ? "Passwort verbergen" : "Passwort anzeigen"} onClick={() => setShowPassword((value) => !value)}>{showPassword ? <EyeOff size={18} /> : <Eye size={18} />}</button>
    </div></div><label className="checkbox-label login-remember"><input type="checkbox" name="remember_me" />Angemeldet bleiben (30 Tage)</label><button type="button" className="text-button" onClick={() => setForgot(true)}>Passwort vergessen?</button>
    {error && <div className="form-error" role="alert">{error}</div>}{notice && <p className="settings-success" role="status">{notice}</p>}<button className="primary-button login-button" type="submit">Sicher anmelden <span>→</span></button><div className="login-note"><ShieldCheck size={15} /> Zugang mit persönlichem Konto geschützt</div></form><span className="login-version">Beiratio · Version {version}</span></div></div>;
}

export function BrandSymbol({ logoUrl }: { logoUrl: string | null }) {
  return logoUrl ? <img className="brand-custom-logo" src={logoUrl} alt="Benutzerdefiniertes Logo" /> :
    <div className="brand-mark"><Building2 size={21} /></div>;
}

export function ProfileModal({ user, communities, onClose, onLogout, onPasswordChanged, onSaved, onAuthenticated }: {
  user: User; communities: CommunityChoice[]; onClose: () => void; onLogout: () => void; onPasswordChanged: () => void;
  onSaved: (user: User) => void; onAuthenticated: (result: AuthResult) => void;
}) {
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    if (form.get("new_password") !== form.get("confirm_password")) {
      setError("Die neuen Passwörter stimmen nicht überein.");
      return;
    }
    setSaving(true);
    try {
      await api("/api/auth/password", { method: "PUT", body: JSON.stringify({
        current_password: form.get("current_password"), new_password: form.get("new_password"),
      }) });
      onPasswordChanged();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Mein Profil">
    <div className="modal-heading"><h2>Mein Profil</h2><button className="icon-button" type="button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
    <div className="settings-panel profile-details"><dl><dt>Name</dt><dd>{user.name}</dd><dt>E-Mail</dt><dd>{user.email}</dd><dt>Rolle</dt><dd>{roles[user.role]}</dd><dt>WEG-Zugriff</dt><dd>{user.role === "admin" ? "Alle WEGs" : communities.map((community) => community.name).join(", ")}</dd></dl>
      <ProfileEditor user={user} onSaved={onSaved} />
      <AccountMfa onAuthenticated={onAuthenticated} />
      <form id="change-password" onSubmit={changePassword}><h3>Passwort ändern</h3><p>Mindestens 12 Zeichen und die administrativ eingestellten Regeln. Anschließend werden alle bisherigen Sitzungen beendet.</p>
      <label className="form-label">Bisheriges Passwort<input name="current_password" type="password" autoComplete="current-password" required disabled={saving} /></label>
      <label className="form-label">Neues Passwort<input name="new_password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} required disabled={saving} /></label>
      <label className="form-label">Neues Passwort wiederholen<input name="confirm_password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} required disabled={saving} /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      </form>
    </div><div className="modal-footer"><button className="outline-button" type="button" disabled={saving} onClick={onLogout}><LogOut size={16} />Abmelden</button><button form="change-password" className="primary-button" disabled={saving}>{saving ? "Wird gespeichert …" : "Passwort ändern"}</button></div>
  </section></div>;
}

export function UserAccessModal({ row, communities, onClose, onSaved }: {
  row: Row; communities: CommunityChoice[]; onClose: () => void; onSaved: () => void;
}) {
  const [selected, setSelected] = useState<number[]>(Array.isArray(row.community_ids) ? row.community_ids.map(Number) : []);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await api(`/api/users/${row.id}`, { method: "PATCH", body: JSON.stringify({ community_ids: selected }) });
      onSaved();
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop"><form className="record-modal" onSubmit={save}>
    <div className="modal-heading"><h2>WEG-Zugriff: {String(row.name)}</h2><button className="icon-button" type="button" disabled={saving} onClick={onClose} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
    <div className="settings-panel"><p>Administratoren sehen immer alle WEGs. Andere Benutzer sehen ausschließlich die ausgewählten WEGs.</p>
      {communities.map((community) => <label key={community.id} className="checkbox-label">
        <input type="checkbox" disabled={saving} checked={selected.includes(community.id)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, community.id] : current.filter((id) => id !== community.id))} />{community.name}
      </label>)}
      {error && <div className="form-error" role="alert">{error}</div>}
    </div><div className="modal-footer"><button type="button" className="outline-button" disabled={saving} onClick={onClose}>Abbrechen</button><button className="primary-button" disabled={saving}>Speichern</button></div>
  </form></div>;
}

export function AuditPage({ rows }: { rows: Row[] }) {
  return <div className="collection-page"><div className="page-heading"><div><div className="heading-icon"><Activity size={20} /></div><h1>Änderungsprotokoll</h1><p>Die letzten 100 protokollierten Änderungen.</p></div></div><section className="panel table-panel">{rows.length ? <div className="table-scroll"><SortableTable storageKey="activity-log"><thead><tr><th>Zeitpunkt</th><th>Benutzer</th><th>Aktion</th><th>Bereich</th><th>Details</th></tr></thead><tbody>{rows.map((row) => <tr key={String(row.id)}><td data-sort-value={String(row.created_at ?? "")}>{formatDate(String(row.created_at ?? ""))}</td><td>{String(row.actor)}</td><td><Status value={String(row.action)} /></td><td>{String(row.entity)}</td><td>{String(row.details || "—")}</td></tr>)}</tbody></SortableTable></div> : <EmptyState text="Noch keine Änderungen protokolliert." />}</section></div>;
}
