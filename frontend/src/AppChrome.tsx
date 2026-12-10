import { Activity, Bell, Building2, CircleHelp, ClipboardList, HardHat, LogOut, Menu, Settings, ShieldCheck, Users, X } from "lucide-react";
import { version } from "../package.json";
import { defaultNavigationOrder, type AppSettings, type Area, type CommunityChoice, type Rights, type User } from "./api";
import { BrandSymbol } from "./AuthViews";
import { communityOptionLabel, isArea, nav, roles, type DashboardData, type ListFilter, type Section } from "./appModel";

type Allowed = (area: Area, action: keyof Rights) => boolean;
type Navigate = (next: Section, filter?: ListFilter) => void;

export function AppSidebar({ mobileOpen, setMobileOpen, brandingLogoUrl, communities, communityId, saving, settings, section, user, dashboard, allowed, navigate, changeCommunity, logout }: {
  mobileOpen: boolean; setMobileOpen: (open: boolean) => void; brandingLogoUrl: string | null; communities: CommunityChoice[]; communityId: number | null;
  saving: boolean; settings: AppSettings | null; section: Section; user: User; dashboard: DashboardData; allowed: Allowed; navigate: Navigate;
  changeCommunity: (id: number) => void; logout: () => void;
}) {
  return <>
    {mobileOpen && <button className="sidebar-backdrop" aria-label="Menü schließen" onClick={() => setMobileOpen(false)} />}
    <aside className={`sidebar ${mobileOpen ? "sidebar-open" : ""}`}>
      <div className="brand"><BrandSymbol logoUrl={brandingLogoUrl} /><div><strong>beiratio</strong><span>WEG-BOARD</span><span>Version {version}</span></div><button className="icon-button close-menu" onClick={() => setMobileOpen(false)} aria-label="Menü schließen" title="Menü schließen"><X size={18} /></button></div>
      <label className="community-select"><div className="community-symbol"><Building2 size={17} /></div><div><span>Aktuelle WEG</span><select aria-label="WEG auswählen" value={communityId ?? undefined} disabled={saving} onChange={(event) => changeCommunity(Number(event.target.value))}>
        {communities.map((community) => <option key={community.id} value={community.id}>{communityOptionLabel(community, settings?.community_selector_display ?? "long")}</option>)}
      </select></div></label>
      <div className="nav-label">ARBEITSBEREICH</div>
      <nav className="main-nav">
        {(settings?.navigation_order ?? defaultNavigationOrder).flatMap(id => nav.filter(entry => entry.id === id))
          .filter(({ id }) => !isArea(id) || allowed(id, "view")).map(({ id, label, icon: Icon }) => <button key={id} className={`nav-item ${section === id ? "active" : ""}`} onClick={() => navigate(id)}><Icon size={18} /><span>{label}</span>{isArea(id) && dashboard.counts?.[id] !== undefined && <span className="nav-count">{dashboard.counts[id]}</span>}</button>)}
      </nav>
      <div className="nav-label secondary-label">VERWALTUNG</div>
      {user.role === "admin" && <button className={`nav-item ${section === "users" ? "active" : ""}`} onClick={() => navigate("users")}><Users size={18} /><span>Benutzer & Rollen</span></button>}
      <button className={`nav-item ${section === "settings" ? "active" : ""}`} onClick={() => navigate("settings")}><Settings size={18} /><span>Einstellungen</span></button>
      {user.role === "admin" && <button className={`nav-item ${section === "admin-settings" ? "active" : ""}`} onClick={() => navigate("admin-settings")}><ShieldCheck size={18} /><span>Admin-Einstellungen</span></button>}
      {(user.role === "admin" || user.role === "board") && <button className={`nav-item ${section === "audit" ? "active" : ""}`} onClick={() => navigate("audit")}><Activity size={18} /><span>Änderungsprotokoll</span></button>}
      <div className="sidebar-spacer" />
      <button type="button" className={`sidebar-support ${section === "support" ? "active" : ""}`} onClick={() => navigate("support")} aria-current={section === "support" ? "page" : undefined}><span className="support-icon"><CircleHelp size={17} /></span><span><strong>Support &amp; Hilfe</strong><span>Fragen zur Bedienung?</span></span></button>
      <div className="user-card"><div className="avatar">{user.name.slice(0, 1).toUpperCase()}</div><div className="user-card-info"><strong>{user.name}</strong><span>{roles[user.role]}</span></div><button className="icon-button" onClick={logout} aria-label="Abmelden" title="Abmelden"><LogOut size={17} /></button></div>
    </aside>
  </>;
}

export function AppTopbar({ settings, section, title, user, dashboard, fontSize, setFontSize, notificationsOpen, setNotificationsOpen, setMobileOpen, setProfileOpen, loadError, loadedSection, allowed, navigate }: {
  settings: AppSettings | null; section: Section; title: string; user: User; dashboard: DashboardData; fontSize: number; setFontSize: (size: number) => void;
  notificationsOpen: boolean; setNotificationsOpen: (open: boolean | ((current: boolean) => boolean)) => void; setMobileOpen: (open: boolean) => void;
  setProfileOpen: (open: boolean) => void; loadError: string; loadedSection: Section | null; allowed: Allowed; navigate: Navigate;
}) {
  return <header className="topbar">
    <button className="icon-button mobile-menu" onClick={() => setMobileOpen(true)} aria-label="Menü öffnen" title="Menü öffnen"><Menu size={20} /></button>
    <nav className="breadcrumb" aria-label="Breadcrumb">
      <button onClick={() => navigate("dashboard")}>{settings?.community.name}</button><span className="crumb-slash">/</span>
      {section !== "dashboard" && <><button onClick={() => navigate("dashboard")}>Übersicht</button><span className="crumb-slash">/</span></>}
      <button className="current-crumb" aria-current="page" onClick={() => navigate(section)}>{section === "dashboard" ? "Übersicht" : title}</button>
    </nav>
    <div className="topbar-actions"><div className="secure-badge"><ShieldCheck size={15} /> Geschützter Bereich</div><button className="icon-button notification-button" aria-label="Benachrichtigungen" title="Benachrichtigungen" aria-expanded={notificationsOpen} aria-controls="notifications" onClick={() => setNotificationsOpen((value) => !value)}><Bell size={18} />{((dashboard.overdue_items ?? 0) > 0 || (dashboard.upcoming_inspections ?? 0) > 0) && <i />}</button><button className="topbar-avatar profile-button" aria-label="Mein Profil" onClick={() => { setNotificationsOpen(false); setProfileOpen(true); }}>{user.name.slice(0, 1).toUpperCase()}</button></div>
    <label className="font-size-control">Schriftgröße<select aria-label="Schriftgröße" value={fontSize} onChange={event => setFontSize(Number(event.target.value))}><option value={16}>Standard</option><option value={18}>Groß</option><option value={20}>Sehr groß</option><option value={24}>Extra groß</option></select></label>
    {notificationsOpen && <section id="notifications" className="panel notifications-panel" aria-label="Benachrichtigungen">
      <div className="notification-heading"><h2>Hinweise für {settings?.community.name}</h2><button className="icon-button" aria-label="Hinweise schließen" title="Hinweise schließen" onClick={() => setNotificationsOpen(false)}><X size={18} /></button></div>
      {loadError ? <p role="alert">{loadError}</p> : loadedSection !== section ? <p>Hinweise werden geladen …</p> : <>
        {(dashboard.overdue_items ?? 0) > 0 && allowed("items", "view") && <button className="notification-entry" onClick={() => navigate("items", "overdue")}><ClipboardList size={18} />{dashboard.overdue_items} überfällige Vorgänge</button>}
        {(dashboard.upcoming_inspections ?? 0) > 0 && allowed("inspections", "view") && <button className="notification-entry" onClick={() => navigate("inspections", "upcoming")}><HardHat size={18} />{dashboard.upcoming_inspections} anstehende Prüfungen & Wartungen</button>}
        {!dashboard.overdue_items && !dashboard.upcoming_inspections && <p>Keine aktuellen Hinweise.</p>}
      </>}
      <p>Aktueller Aufgabenstand der ausgewählten WEG; kein E-Mail-Versand.</p>
    </section>}
  </header>;
}
