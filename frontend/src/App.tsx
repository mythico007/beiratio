import { FormEvent, lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Building2, Check, Trash2, X, History as HistoryIcon } from "lucide-react";
import { api, validateDocumentUpload, errorMessage, getCommunityId, setCommunityId, setToken, type AppSettings, type Area, type CommunityChoice, type Rights } from "./api";
import { type Assignee } from "./AssigneeSelect";
import { MfaFlow, PasswordRecovery } from "./AccountControls";
import { type HistoryArea } from "./HistoryPanel";
import { AppointmentsPage } from "./Appointments";
import { workItemLinkValues, type LinkedActivity } from "./WorkItemLinks";
import { RecordLinksDialog, notifyRecordLinksChanged, recordLinkValues } from "./RecordLinks";
import { UnassignedMail } from "./UnassignedMail";
import { Row, MeetingAppointmentChoice, DashboardData, ListFilter, Section, Definition, definitions, documentAreas, isArea } from "./appModel";
import { documentChoice, companyContacts, contractorContacts } from "./appCommon";
import { Login, ProfileModal, UserAccessModal, AuditPage } from "./AuthViews";
import { Dashboard } from "./Dashboard";
import { MeetingOverview, CollectionPage } from "./CollectionPage";
import { AgendaDetails, RecordDetails, ProjectAgendaTasks, agendaActivityDefinitions, previewFile, downloadFile } from "./RecordDetails";
import { RecordModal } from "./RecordModal";
import { AppSidebar, AppTopbar } from "./AppChrome";
import { useBranding, useFontSize, useGreeting, useMeetingAppointments } from "./appHooks";
import { buildDefinition } from "./recordDefinitions";
import { useSectionData } from "./useSectionData";
import { useSession } from "./useSession";
import type { Project } from "./ProjectsPage";
const SettingsPage = lazy(() => import("./SettingsPage").then(module => ({ default: module.SettingsPage })));
const ProjectsPage = lazy(() => import("./ProjectsPage").then(module => ({ default: module.ProjectsPage })));
const ProjectEditor = lazy(() => import("./ProjectsPage").then(module => ({ default: module.ProjectEditor })));
const ReportsPage = lazy(() => import("./ReportsPage").then(module => ({ default: module.ReportsPage })));
const UnitsWorkspace = lazy(() => import("./UnitsWorkspace").then(module => ({ default: module.UnitsWorkspace })));
const CarddavContacts = lazy(() => import("./CarddavContacts").then(module => ({ default: module.CarddavContacts })));
const EventReportExport = lazy(() => import("./EventReportExport").then(module => ({ default: module.EventReportExport })));
const MeterReadingsWorkspace = lazy(() => import("./MeterReadings").then(module => ({ default: module.MeterReadingsWorkspace })));
const HistoryPanel = lazy(() => import("./HistoryPanel").then(module => ({ default: module.HistoryPanel })));
const SupportHelp = lazy(() => import("./SupportHelp").then(module => ({ default: module.SupportHelp })));


function App() {
  const greeting = useGreeting();
  const { user, setUser, settings, setSettings, communities, setCommunities, communityId, setActiveCommunityId, loginError, setLoginError, loginNotice, setLoginNotice,
    authChallenge, setAuthChallenge, resetToken, setResetToken, loading, refreshSession, completeLogin, handleLogin, clearSession } = useSession();
  const [editingAccess, setEditingAccess] = useState<Row | null>(null);
  const [saving, setSaving] = useState(false);
  const [section, setSection] = useState<Section>("dashboard");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [listFilter, setListFilter] = useState<ListFilter>("all");
  const [refresh, setRefresh] = useState(0);
  const [modal, setModal] = useState(false);
  const [editing, setEditing] = useState<Row | null>(null);
  const [viewing, setViewing] = useState<Row | null>(null);
  const [linkedViews, setLinkedViews] = useState<{ activity: LinkedActivity; row: Row }[]>([]);
  const [linkedEditing, setLinkedEditing] = useState<{ activity: LinkedActivity; row: Row } | null>(null);
  const [linkedDeleting, setLinkedDeleting] = useState<{ activity: LinkedActivity; row: Row } | null>(null);
  const linkedViewRevision = useRef(0);
  const navigationRevision = useRef(0);
  const [viewingReady, setViewingReady] = useState(false);
  const [fontSize, setFontSize] = useFontSize();
  const { contractors, setContractors, linkedWorkItems, setLinkedWorkItems, documents, setDocuments, assignees, setAssignees, records, setRecords, dashboard, setDashboard, audit, setAudit, loadedSection, setLoadedSection, loadError } =
    useSectionData({ section, setSection, listFilter, setListFilter, refresh, user, communityId, setSettings, showToast });
  const [deleting, setDeleting] = useState<Row | null>(null);
  const [historyTarget, setHistoryTarget] = useState<{ area: HistoryArea; id: number | null } | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [toast, setToast] = useState("");
  const unitLeaveGuard = useRef<(() => boolean) | null>(null);
  const [meetingAppointments, setMeetingAppointments] = useMeetingAppointments(section, user, settings, communityId, refresh, showToast);
  useEffect(() => {
    if (viewing && loadedSection === section) setViewingReady(true);
  }, [viewing, loadedSection, section]);

  const [brandingLogoUrl, setBrandingLogoUrl] = useBranding();


  function allowed(area: Area, action: keyof Rights) {
    return Boolean(user && settings?.permissions[user.role][area]?.[action]);
  }
  const canManageSettings = user?.role === "admin" || user?.role === "board";
  const canViewMailInbox = Boolean(user && settings && (user.role === "admin" || settings.permissions[user.role].mail_imports?.view) && settings.permissions[user.role].items.view);
  const canManageMail = Boolean(user && settings && (user.role === "admin" || settings.permissions[user.role].mail_imports?.edit) && settings.permissions[user.role].items.edit);
  const definitionContext = { allowed, settings, communities, contractors, documents, assignees, meetingAppointments };
  const makeDefinition = (target: Section, row: Row | null) => buildDefinition(target, row, definitionContext);
  const definition = makeDefinition(section, editing);
  const linkedEditDefinition = linkedEditing ? makeDefinition(linkedEditing.activity.area, linkedEditing.row) : null;
  const title = section === "dashboard" ? greeting : section === "appointments" ? "Termine" : section === "meters" ? "Zählerstände" : section === "reports" ? "Berichte" : section === "projects" ? "Projekte" : section === "audit" ? "Änderungsprotokoll" : section === "settings" ? "Einstellungen" : section === "admin-settings" ? "Admin-Einstellungen" : section === "support" ? "Support & Hilfe" : definition?.title ?? "";
  const filteredRecords = useMemo(() => records.filter((row) => [
    ...Object.values(row),
    ...(section === "contractors" ? contractorContacts(row).flatMap(contact => [contact.name, contact.phone, contact.email]) : []),
  ].some((value) => String(value ?? "").toLowerCase().includes(query.toLowerCase()))), [records, query, section]);


  function changeCommunity(id: number, destination: Section = "dashboard") {
    if (unitLeaveGuard.current?.() === false) return;
    unitLeaveGuard.current = null;
    setCommunityId(id);
    setActiveCommunityId(id);
    setSettings(null);
    setRecords([]);
    setDashboard({});
    setAudit([]);
    setContractors([]);
    setLinkedWorkItems([]);
    setDocuments([]);
    setAssignees([]);
    setDeleting(null);
    setHistoryTarget(null);
    setDeleteError("");
    setNotificationsOpen(false);
    setProfileOpen(false);
    setLoadedSection(null);
    setModal(false);
    setEditing(null);
    setEditingAccess(null);
    navigate(destination);
  }

  function settingsSaved(next: AppSettings) {
    if (next.community.id !== getCommunityId()) return;
    setSettings(next);
    setCommunities((current) => current.map((community) => community.id === next.community.id
      ? { ...community, name: next.community.name, short_name: next.community.short_name } : community));
  }

  async function projectsChanged() {
    const requestedCommunity = getCommunityId();
    try {
      const result = await api<DashboardData>("/api/dashboard");
      if (requestedCommunity === getCommunityId()) setDashboard(result);
    } catch (error) { showToast(errorMessage(error)); }
  }

  async function communityCreated(created: CommunityChoice) {
    setCommunities((current) => [...current, created]);
    changeCommunity(created.id);
  }

  function communityChanged(updated: CommunityChoice) {
    setCommunities(current => current.map(community => community.id === updated.id ? updated : community));
  }

  async function communityDeleted(deletedId: number) {
    setCommunities(current => current.filter(community => community.id !== deletedId));
    if (getCommunityId() === deletedId) {
      await refreshSession();
      setRefresh(value => value + 1);
    }
  }

  function navigate(next: Section, filter: ListFilter = "all") {
    if ((next !== section || filter !== listFilter) && unitLeaveGuard.current?.() === false) return false;
    setViewing(null);
    linkedViewRevision.current += 1;
    setLinkedViews([]);
    setLinkedEditing(null);
    setLinkedDeleting(null);
    setViewingReady(false);
    navigationRevision.current += 1;
    setNotificationsOpen(false);
    setSection(next);
    setListFilter(filter);
    setQuery("");
    setMobileOpen(false);
    return true;
  }

  async function openContractor(id: number) {
    await openActivity({ area: "contractors", id, title: "", status: "" });
  }

  function showToast(message: string) {
    setToast(message);
    window.setTimeout(() => setToast(""), 3500);
  }

  async function openWorkItem(id: number) {
    await openActivity({ area: "items", id, title: "", status: "" });
  }

  async function readActivity(activity: Pick<LinkedActivity, "area" | "id">) {
    if (activity.area === "appointments") return api<Row>(`/api/appointments/activities/${activity.id}`);
    const rows = await api<Row[]>(`/api/${activity.area}${activity.area === "documents" ? "?include_versions=true" : ""}`);
    const row = rows.find(entry => Number(entry.id) === activity.id);
    if (!row) throw new Error("Verknüpfter Eintrag nicht gefunden");
    return row;
  }

  async function openActivity(activity: LinkedActivity, edit = false) {
    const requestedCommunity = getCommunityId();
    if (!allowed(activity.area, "view") || (edit && !allowed(activity.area, "edit"))) return;
      const request = ++linkedViewRevision.current;
      const revision = navigationRevision.current;
      try {
        const [row, directory, availableDocuments, availableAssignees, appointmentOptions] = await Promise.all([
          readActivity(activity),
          allowed("contractors", "view") && !contractors.length ? api<Row[]>("/api/contractors") : Promise.resolve(null),
          allowed("documents", "view") && !documents.length ? api<Row[]>("/api/documents?include_versions=true") : Promise.resolve(null),
          edit && ["items", "projects", "warranties", "meetings"].includes(activity.area) ? api<Assignee[]>("/api/assignees") : Promise.resolve(null),
          edit && activity.area === "meetings" && allowed("appointments", "view")
            ? api<{ events: MeetingAppointmentChoice[]; errors: string[] }>("/api/appointments/meeting-options") : Promise.resolve(null),
        ]);
        if (getCommunityId() !== requestedCommunity || revision !== navigationRevision.current || request !== linkedViewRevision.current) return;
        if (directory) setContractors(directory);
        if (availableDocuments) setDocuments(availableDocuments);
        if (availableAssignees) setAssignees(availableAssignees);
        if (appointmentOptions) setMeetingAppointments(appointmentOptions.events);
        if (edit && row.editable !== false) setLinkedEditing({ activity, row });
        else if (!edit) setLinkedViews(current => [...current, { activity, row }]);
      } catch (error) {
        if (getCommunityId() === requestedCommunity && revision === navigationRevision.current && request === linkedViewRevision.current) showToast(errorMessage(error));
      }
  }

  async function linksChanged(area: Area, id: number) {
    const requestedCommunity = getCommunityId(), revision = navigationRevision.current;
    try {
      const row = await readActivity({ area, id });
      if (requestedCommunity !== getCommunityId() || revision !== navigationRevision.current) return;
      setViewing(current => current && Number(current.id) === id && section === area ? row : current);
      setLinkedViews(current => current.map(entry => entry.activity.area === area && entry.activity.id === id ? { ...entry, row } : entry));
      setRefresh(value => value + 1);
    } catch (error) { showToast(errorMessage(error)); }
  }

  function logout() {
    if (unitLeaveGuard.current?.() === false) return;
    setHistoryTarget(null);
    clearSession();
    setDashboard({});
    setRecords([]);
    setDocuments([]);
    setAssignees([]);
    setContractors([]);
    setModal(false);
    setEditing(null);
    setDeleting(null);
    linkedViewRevision.current += 1;
    navigationRevision.current += 1;
    setLinkedViews([]);
    setLinkedEditing(null);
    setLinkedDeleting(null);
    setEditingAccess(null);
    setProfileOpen(false);
    setNotificationsOpen(false);
    setSection("dashboard");
  }

  async function saveRecord(event: FormEvent<HTMLFormElement>) {
    await saveForSection(event, section, definition, editing, false);
  }

  async function saveForSection(event: FormEvent<HTMLFormElement>, section: Section, definition: Definition | null, editing: Row | null, linked: boolean) {
    event.preventDefault();
    if (!definition) return;
    const form = new FormData(event.currentTarget);
    const workLinks: ReturnType<typeof workItemLinkValues> = section === "units" ? {} : workItemLinkValues(form);
    let savedCommunityId: number | null = null;
    let carddavErrors: string[] = [];
    let savedRow: Row | null = null;
    const requestedCommunity = getCommunityId(), revision = navigationRevision.current;
    if (section === "offers" && !allowed("items", "view")) workLinks.create_work_item = false;
    setSaving(true);
    try {
      if (section === "documents" && !editing) {
        const file = form.get("file");
        const shareUrl = String(form.get("onedrive_url") ?? "").trim();
        if (shareUrl && file instanceof File && file.size) throw new Error("Bitte entweder eine Datei oder einen OneDrive-Verweis auswählen");
        if (shareUrl) {
          await api("/api/documents/onedrive", { method: "POST", body: JSON.stringify({
            ...workLinks,
            ...(settings?.onedrive_auth_mode === "personal" ? { file_path: shareUrl } : { share_url: shareUrl }), name: String(form.get("name") ?? ""),
            category: String(form.get("category") || "Allgemein"),
            version: String(form.get("version") || "1.0"),
            document_date: String(form.get("document_date") || "") || null,
            notes: String(form.get("notes") || ""),
          }) });
        } else {
        if (!(file instanceof File) || !file.size) throw new Error("Bitte eine Datei oder einen OneDrive-Verweis auswählen");
        await validateDocumentUpload(file);
        const documentName = String(form.get("name") || file.name);
        const params = new URLSearchParams({
          name: documentName,
          category: String(form.get("category") || "Allgemein"),
          version: String(form.get("version") || "1.0"),
        });
        const documentDate = String(form.get("document_date") || "");
        if (documentDate) params.set("document_date", documentDate);
        params.set("notes", String(form.get("notes") || ""));
        if (workLinks.work_item_ids) workLinks.work_item_ids.forEach(id => params.append("work_item_ids", String(id)));
        if ("create_work_item" in workLinks) params.set("create_work_item", String(workLinks.create_work_item));
        await api(`/api/documents?${params}`, { method: "POST", body: form });
        }
      } else {
        const values: Row = {};
        Object.assign(values, workLinks);
        for (const field of definition.fields) {
          if (field.type === "file") continue;
          if (editing?.id && field.key === "document_ids") continue;
          const value = String(form.get(field.key) ?? "") + (section === "items" && field.key === "description" ? String(form.get("imported_mail_sections") ?? "") : "");
          if (section === "users" && editing && field.key === "password" && !value) continue;
          values[field.key] = field.type === "multiselect" ? field.key === "community_ids" || field.key === "document_ids" ? form.getAll(field.key).map(Number) : form.getAll(field.key).map(String)
            : field.key === "contractor_id" || field.key === "contractor_contact_id" ? value ? Number(value) : null
            : field.key === "community_id" ? Number(value)
            : field.key === "appointment_id" ? value || null
            : field.type === "contacts" ? JSON.parse(value || "[]")
            : field.type === "dated_notes" ? JSON.parse(value || "[]")
            : field.type === "checkbox" ? form.has(field.key)
            : ["document_date", "start_date", "end_date"].includes(field.key) || ((section === "agenda" || section === "meetings") && ["meeting_date", "follow_up_date"].includes(field.key)) ? value || null : field.type === "number" ? (field.key === "amount" ? Math.round(Number(value.replace(",", ".")) * 100) : Number(value || 0)) : field.key === "version" ? value || "1.0" : value;
        }
        if (section === "meetings") savedCommunityId = Number(values.community_id);
        Object.assign(values, recordLinkValues(form));

        if (section === "items" && editing) {
          values.contractor_contact_name = editing.contractor_contact_name;
          values.contractor_contact_phone = editing.contractor_contact_phone;
        }
        if (editing && !allowed("contractors", "view") && "contractor_id" in editing) {
          values.contractor_id = editing.contractor_id;
          values.contractor_contact_id = editing.contractor_contact_id;
        }
        const url = editing?.id ? `/api/${definition.endpoint}/${editing.id}` : `/api/${definition.endpoint}`;
        const saved = await api<Row & { carddav_sync_errors?: string[] }>(url, {
          method: editing?.id ? "PATCH" : "POST", body: JSON.stringify(values),
        });
        savedRow = saved;
        if (section === "contractors") carddavErrors = saved.carddav_sync_errors ?? [];
      }
      if (linked) {
        if (requestedCommunity !== getCommunityId() || revision !== navigationRevision.current) return;
        setLinkedEditing(null);
        if (savedRow && editing?.id) syncLinkedMutation(section as Area, Number(editing.id), savedRow);
        const message = `${definition.singular} aktualisiert`;
        showToast(carddavErrors.length ? `${message}. CardDAV: ${carddavErrors.join(" ")}` : message);
        return;
      }
      setModal(false);
      setEditing(null);
      if (section === "meetings" && savedCommunityId && savedCommunityId !== communityId) {
        showToast(`${definition.singular} ${editing?.id ? "aktualisiert" : "gespeichert"}`);
        changeCommunity(savedCommunityId, "meetings");
        return;
      }
      setRefresh((value) => value + 1);
      const message = `${definition.singular} ${editing?.id ? "aktualisiert" : "gespeichert"}`;
      showToast(carddavErrors.length ? `${message}. CardDAV: ${carddavErrors.join(" ")}` : message);
    } catch (error) { showToast(errorMessage(error)); }
    finally { setSaving(false); }
  }

  function syncLinkedMutation(area: Area, id: number, row: Row | null) {
    const requestedCommunity = getCommunityId(), revision = navigationRevision.current;
    setLinkedViews(current => {
      if (row) return current.map(entry => entry.activity.area === area && entry.activity.id === id ? { ...entry, row } : entry);
      const deletedIndex = current.findIndex(entry => entry.activity.area === area && entry.activity.id === id);
      return deletedIndex < 0 ? current : current.slice(0, deletedIndex);
    });
    if (section === area) setRecords(current => row
      ? current.map(entry => Number(entry.id) === id ? row : entry)
      : current.filter(entry => Number(entry.id) !== id));
    if (area === "contractors" || area === "documents") {
      const url = area === "contractors" ? "/api/contractors" : "/api/documents?include_versions=true";
      void api<Row[]>(url).then(rows => {
        if (getCommunityId() !== requestedCommunity || revision !== navigationRevision.current) return;
        if (area === "contractors") setContractors(rows);
        else {
          setDocuments(rows);
          setLinkedViews(current => current.map(entry => entry.activity.area === "documents"
            ? { ...entry, row: rows.find(document => Number(document.id) === entry.activity.id) ?? entry.row } : entry));
        }
      }).catch(error => {
        if (getCommunityId() === requestedCommunity && revision === navigationRevision.current) showToast(`Aktualisierung fehlgeschlagen: ${errorMessage(error)}`);
      });
    }
    if (viewing && isArea(section)) {
      if (section === area && Number(viewing.id) === id && !row) setViewing(null);
      else void readActivity({ area: section, id: Number(viewing.id) }).then(updated => {
        if (getCommunityId() === requestedCommunity && revision === navigationRevision.current) {
          setViewing(current => current && Number(current.id) === Number(updated.id) ? updated : current);
        }
      }).catch(error => {
        if (getCommunityId() === requestedCommunity && revision === navigationRevision.current) showToast(`Ausgangsansicht konnte nicht aktualisiert werden: ${errorMessage(error)}`);
      });
    }
    notifyRecordLinksChanged();
    void projectsChanged();
  }

  async function confirmLinkedDelete() {
    if (!linkedDeleting) return;
    const { activity, row } = linkedDeleting;
    const requestedCommunity = getCommunityId(), revision = navigationRevision.current;
    setSaving(true); setDeleteError("");
    try {
      await api(`/api/${activity.area}/${activity.id}`, { method: "DELETE" });
      if (requestedCommunity !== getCommunityId() || revision !== navigationRevision.current) return;
      setLinkedDeleting(null);
      syncLinkedMutation(activity.area, activity.id, null);
      showToast(`${String(row.name ?? row.title ?? row.subject ?? "Eintrag")} gelöscht`);
    } catch (error) { setDeleteError(errorMessage(error)); }
    finally { setSaving(false); }
  }

  async function confirmDelete() {
    if (!definition || !deleting) return;
    setSaving(true);
    setDeleteError("");
    try {
      await api(`/api/${definition.endpoint}/${deleting.id}`, { method: "DELETE" });
      setDeleting(null);
      setRefresh((value) => value + 1);
      showToast(`${definition.singular} gelöscht`);
    } catch (error) { setDeleteError(errorMessage(error)); }
    finally { setSaving(false); }
  }

  if (resetToken) return <PasswordRecovery token={resetToken} onBack={() => { history.replaceState(null, "", location.pathname); setResetToken(null); logout(); }} />;
  if (authChallenge) return <MfaFlow challenge={authChallenge} onAuthenticated={completeLogin} onCancel={() => setAuthChallenge(null)} />;
  if (loading) return <div className="loading-screen"><Building2 size={30} /><span>WEG-Board wird geladen …</span></div>;
  if (!user) return <Login onSubmit={handleLogin} error={loginError} notice={loginNotice} logoUrl={brandingLogoUrl} />;
  if (communityId === null) return section === "support"
    ? <main className="no-community-help"><button className="outline-button" onClick={() => setSection("dashboard")}>Zurück</button><Suspense fallback={<p>Hilfe wird geladen …</p>}><SupportHelp /></Suspense></main>
    : <div className="loading-screen"><div><p>Für Ihr Konto ist keine WEG freigegeben. Bitte wenden Sie sich an einen Administrator.</p><div className="row-actions"><button className="outline-button" onClick={() => setSection("support")}>Support &amp; Hilfe</button><button className="outline-button" onClick={logout}>Abmelden</button></div></div></div>;

  return (
    <div className="app-shell">
      <AppSidebar mobileOpen={mobileOpen} setMobileOpen={setMobileOpen} brandingLogoUrl={brandingLogoUrl} communities={communities} communityId={communityId} saving={saving} settings={settings} section={section} user={user} dashboard={dashboard} allowed={allowed} navigate={navigate} changeCommunity={changeCommunity} logout={logout} />
      <main className="main-area">
        <AppTopbar settings={settings} section={section} title={title} user={user} dashboard={dashboard} fontSize={fontSize} setFontSize={setFontSize} notificationsOpen={notificationsOpen} setNotificationsOpen={setNotificationsOpen} setMobileOpen={setMobileOpen} setProfileOpen={setProfileOpen} loadError={loadError} loadedSection={loadedSection} allowed={allowed} navigate={navigate} />
        <div className="page-content"><Suspense fallback={<p role="status">Seite wird geladen …</p>}>
          {settings && loadedSection === section && isArea(section) && section !== "reports" && section !== "appointments" && section !== "meters" && allowed(section, "view") &&
            <button className="text-button" onClick={() => setHistoryTarget({ area: section, id: null })}><HistoryIcon size={16} />Historie einschließlich gelöschter Einträge</button>}
          {section === "support" ? <Suspense fallback={<p>Hilfe wird geladen …</p>}><SupportHelp /></Suspense> : loadError ? <div className="form-error" role="alert">{loadError} <button className="text-button" onClick={() => setRefresh((value) => value + 1)}>Erneut versuchen</button></div> :
            !settings || loadedSection !== section ? <p>Daten werden geladen …</p> :
            section === "dashboard" ? <Dashboard key={communityId} greeting={greeting} data={dashboard} settings={settings} onNavigate={navigate} onOpenWorkItem={id => void openWorkItem(id)} onOpenContractor={openContractor} allowed={allowed} canViewAudit={Boolean(canManageSettings)} /> :
            section === "meters" ? <MeterReadingsWorkspace key={communityId} rights={settings.permissions[user.role].meters} buildings={settings.community.buildings} meterTypes={settings.community.meter_types} installationLocations={settings.community.installation_locations} /> :
            section === "projects" ? <ProjectsPage key={communityId} rights={settings.permissions[user.role].projects} users={assignees} contractors={contractors.map((contractor) => ({ id: Number(contractor.id), name: String(contractor.name), contacts: companyContacts(contractor.contacts) }))}
              canViewWorkItems={allowed("items", "view")} canCreateWorkItems={allowed("items", "create")} onOpenWorkItem={id => void openWorkItem(id)}
              onOpenActivity={(activity, edit) => void openActivity(activity, edit)}
              canViewDocuments={allowed("documents", "view")} documents={documents.map(documentChoice)} onDownload={(id) => void downloadFile(id)} onPreview={(id) => void previewFile(id)} onChanged={() => void projectsChanged()} /> :
            section === "reports" ? <ReportsPage key={communityId} onChanged={() => void projectsChanged()} /> :
            section === "units" ? <UnitsWorkspace key={communityId} rights={settings.permissions[user.role].units} reportRights={settings.permissions[user.role].reports}
              refreshKey={refresh} onChanged={() => void projectsChanged()} onLeaveGuardChange={guard => { unitLeaveGuard.current = guard; }} /> :
            section === "appointments" ? <AppointmentsPage key={communityId} rights={settings.permissions[user.role].appointments} meetingAppointmentMarker={settings.community.meeting_appointment_marker} meetingAppointmentCategory={settings.community.meeting_appointment_category} canViewWorkItems={allowed("items", "view")} canCreateWorkItems={allowed("items", "create")} onOpenWorkItem={id => void openWorkItem(id)} onOpenActivity={(activity, edit) => void openActivity(activity, edit)} onPreviewDocument={id => void previewFile(id)} onChanged={() => void projectsChanged()} /> :
            section === "audit" ? <AuditPage rows={audit} /> :
            section === "settings" || section === "admin-settings" ? <SettingsPage
              key={`${section}-${communityId}`} settings={settings} communities={communities} userRole={user.role} admin={section === "admin-settings"} personalOnly={!canManageSettings} brandingLogoUrl={brandingLogoUrl} onBrandingChanged={setBrandingLogoUrl} onSaved={settingsSaved} onCommunityCreated={communityCreated} onCommunityChanged={communityChanged} onCommunityDeleted={communityDeleted} onRestored={() => { void refreshSession(); setRefresh(value => value + 1); }}
            /> :
            definition ? <CollectionPage key={section}
              definition={definition}
              statusColors={settings.item_status_colors}
              itemFilters={settings.item_filters ?? []}
              meetingStatusColors={settings.meeting_status_colors}
              children={section === "items" && canViewMailInbox ? <UnassignedMail key={communityId} canEdit={canManageMail} /> : section === "meetings" ? <MeetingOverview key={`${communityId}-${refresh}`} communities={communities} currentCommunity={communityId} statusColors={settings.meeting_status_colors} onSwitch={id => changeCommunity(id, "meetings")} /> : section === "events" ? <Suspense fallback={<p role="status">Wird geladen …</p>}><EventReportExport key={communityId} author={user.name} /></Suspense> : section === "contractors" ?
                <details className="panel settings-panel"><summary>Handwerker-Adressbuch öffnen</summary>
                  <Suspense fallback={<p role="status">Wird geladen …</p>}><CarddavContacts unitRights={settings.permissions[user.role].units} contractorRights={settings.permissions[user.role].contractors}
                    kinds={["contractors"]} initialKind="contractors" onChanged={() => {
                      const requested = getCommunityId();
                      void api<Row[]>("/api/contractors").then(rows => {
                        if (getCommunityId() === requested) setRecords(current => current.map(row =>
                          "trade" in row ? rows.find(updated => updated.id === row.id) ?? row : row));
                      })
                        .catch(failure => showToast(errorMessage(failure)));
                      void projectsChanged();
                    }} /></Suspense>
                </details> : undefined}
              onCreateEvent={(section === "items" || section === "meetings") && allowed("events", "create") ? (row) => {
                if (section === "meetings" && !row.meeting_date) { showToast("Bitte zuerst ein Besprechungsdatum eintragen."); return; }
                const notes = section === "meetings" ? [String(row.description), row.result ? `Ergebnis:\n${row.result}` : ""].filter(Boolean).join("\n\n") : String(row.description || row.title);
                navigate("events");
                const now = new Date();
                const event_date = section === "meetings" ? String(row.meeting_date) : `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
                setEditing({ title: String(row.title), notes, work_item_ids: section === "meetings" ? (Array.isArray(row.work_item_ids) ? row.work_item_ids : []) : [Number(row.id)], event_date });
                setModal(true);
                if (notes.length > 20000) showToast("Text und Ergebnis überschreiten 20.000 Zeichen. Bitte die Ereignisnotiz vor dem Speichern kürzen.");
              } : undefined}
              rows={filteredRecords}
              documentVersions={section === "documents" ? records : undefined}
              query={query}
              setQuery={setQuery}
              listFilter={listFilter}
              setListFilter={setListFilter}
              onView={setViewing}
              communities={communities}
              documents={documents}
              contractors={contractors}
              workItems={section === "events" || section === "resolutions" ? linkedWorkItems : []}
              onDelete={section === "users" ? (row) => { setDeleteError(""); setDeleting(row); } : isArea(section) && allowed(section, "delete") ? (row) => { setDeleteError(""); setDeleting(row); } : undefined}
              onAccess={section === "users" ? setEditingAccess : undefined}
              onHistory={isArea(section) ? (row) => setHistoryTarget({ area: section, id: Number(row.id) }) : undefined}
              onOpenContractor={allowed("contractors", "view") ? openContractor : undefined}
              canCreate={section === "users" ? user.role === "admin" : isArea(section) && allowed(section, "create")}
              onAdd={() => { setEditing(null); setModal(true); }}
              onEdit={section === "users" ? (row) => { setEditing(row); setModal(true); } : isArea(section) && allowed(section, "edit") ? (row) => { setEditing(row); setModal(true); } : undefined}
              onBulkInactive={section === "contractors" && allowed("contractors", "edit") ? async (ids, inactive) => {
                const result = await api<{ updated: number; carddav_sync_errors: string[] }>("/api/contractors/bulk-inactive", { method: "POST", body: JSON.stringify({ ids, inactive }) });
                setRefresh((value) => value + 1);
                showToast(result.carddav_sync_errors.length ? `${result.updated} Firma(en) geändert; CardDAV: ${result.carddav_sync_errors.join(" ")}` : `${result.updated} Firma(en) geändert`);
              } : undefined}
              onUserUpdate={section === "users" ? async (row, changes) => {
                try {
                  await api(`/api/users/${row.id}`, { method: "PATCH", body: JSON.stringify(changes) });
                  setRefresh((value) => value + 1);
                  showToast("Benutzer aktualisiert");
                } catch (error) { showToast(errorMessage(error)); }
              } : undefined}
            /> : null}
        </Suspense></div>
      </main>
      {modal && definition && loadedSection === section && <RecordModal definition={definition} initial={editing ?? (section === "contractors" ? { community_ids: [communityId] } : null)} saving={saving} canViewWorkItems={section !== "items" && section !== "users" && section !== "units" && allowed("items", "view")} canCreateWorkItems={allowed("items", "create")} currentCommunityId={communityId} meetingAppointments={meetingAppointments} onClose={() => { setModal(false); setEditing(null); }} onSubmit={saveRecord} />}
      <div hidden={linkedViews.length > 0 || Boolean(linkedEditing || linkedDeleting)}>{viewing && definition && (viewingReady || loadedSection === section) && (section === "agenda" ? <AgendaDetails row={viewing} definition={definition} communities={communities} contractors={contractors} documents={documents}
        canViewContractors={allowed("contractors", "view")} canManageMail={canManageMail}
        onClose={() => { linkedViewRevision.current += 1; setViewing(null); }} onPreviewDocument={id => void previewFile(id)} onLinksChanged={() => linksChanged("agenda", Number(viewing.id))}
        onEdit={allowed("agenda", "edit") && viewing.editable !== false ? () => { linkedViewRevision.current += 1; setEditing(viewing); setViewing(null); setModal(true); } : undefined}
        onDelete={allowed("agenda", "delete") && viewing.editable !== false ? () => { linkedViewRevision.current += 1; setDeleting(viewing); setViewing(null); setDeleteError(""); } : undefined} />
        : <RecordDetails row={viewing} definition={definition} communities={communities} contractors={contractors} documents={documents} onClose={() => { linkedViewRevision.current += 1; setViewing(null); }}
        canManageMail={canManageMail} onOpenActivity={(activity, edit) => void openActivity(activity, edit)} onPreviewDocument={id => void previewFile(id)} onLinksChanged={() => linksChanged(section as Area, Number(viewing.id))}
        onEdit={(section === "users" || isArea(section) && allowed(section, "edit")) && viewing.editable !== false ? () => { linkedViewRevision.current += 1; setEditing(viewing); setViewing(null); setModal(true); } : undefined}
        onDelete={(section === "users" || isArea(section) && allowed(section, "delete")) && viewing.editable !== false ? () => { linkedViewRevision.current += 1; setDeleting(viewing); setViewing(null); setDeleteError(""); } : undefined} />)}</div>
      {linkedViews.map(({ activity, row }, index) => {
        const base = agendaActivityDefinitions[activity.area] ?? definitions[activity.area as keyof typeof definitions];
        if (!base) return null;
        const linkedDefinition = { ...base, fields: [
          ...base.fields,
          ...(documentAreas.includes(activity.area) && allowed("documents", "view") ? [{ key: "document_ids", label: "Dokumente verknüpfen", type: "multiselect" as const }] : []),
        ].filter(field => (!["contractor_id", "contractor_contact_id", "implementing_contractor_id", "implementing_contact_id"].includes(field.key) || allowed("contractors", "view")) && (field.key !== "appointment_id" || allowed("appointments", "view"))) };
        const back = () => { linkedViewRevision.current += 1; setLinkedViews(current => current.slice(0, index)); };
        const edit = allowed(activity.area, "edit") && row.editable !== false ? () => void openActivity(activity, true) : undefined;
        const remove = activity.area !== "appointments" && allowed(activity.area, "delete") && row.editable !== false
          ? () => { setDeleteError(""); setLinkedDeleting({ activity, row }); } : undefined;
        return <div key={`${activity.area}-${activity.id}-${index}`} hidden={index !== linkedViews.length - 1 || Boolean(linkedEditing || linkedDeleting)}>
          {activity.area === "agenda" ? <AgendaDetails row={row} definition={linkedDefinition} communities={communities} contractors={contractors} documents={documents}
            back={index > 0 || Boolean(viewing)} onClose={back} onEdit={edit} onDelete={remove}
            canViewContractors={allowed("contractors", "view")} canManageMail={canManageMail}
            onPreviewDocument={id => void previewFile(id)} onLinksChanged={() => linksChanged(activity.area, activity.id)} />
          : <RecordDetails row={row} definition={linkedDefinition} communities={communities} contractors={contractors} documents={documents}
            back={index > 0 || Boolean(viewing)} onClose={back}
            canManageMail={canManageMail} onOpenActivity={(next, edit) => void openActivity(next, edit)}
            onPreviewDocument={id => void previewFile(id)} onLinksChanged={() => linksChanged(activity.area, activity.id)}
            onEdit={edit} onDelete={remove}>
            {activity.area === "appointments" && <p className="settings-panel">Stand bei letzter Vorgangszuordnung; aktuelle Kalenderdaten stehen in der Terminliste.</p>}
            {activity.area === "projects" && <ProjectAgendaTasks row={row} />}
          </RecordDetails>}
        </div>;
      })}
      {linkedEditing && linkedEditDefinition && <RecordModal definition={linkedEditDefinition} initial={linkedEditing.row} saving={saving}
        canViewWorkItems={linkedEditing.activity.area !== "items" && allowed("items", "view")} canCreateWorkItems={allowed("items", "create")}
        currentCommunityId={communityId} meetingAppointments={meetingAppointments}
        onClose={() => setLinkedEditing(null)}
        onSubmit={event => void saveForSection(event, linkedEditing.activity.area, linkedEditDefinition, linkedEditing.row, true)} />}
      {linkedEditing?.activity.area === "projects" && <Suspense fallback={null}><ProjectEditor initial={linkedEditing.row as unknown as Project}
        users={assignees} contractors={contractors.map(contractor => ({ id: Number(contractor.id), name: String(contractor.name), inactive: Boolean(contractor.inactive), contacts: companyContacts(contractor.contacts) }))}
        documents={documents.map(documentChoice)} canViewDocuments={allowed("documents", "view")}
        canViewWorkItems={allowed("items", "view")} canCreateWorkItems={allowed("items", "create")}
        onClose={() => setLinkedEditing(null)} onSaved={project => { setLinkedEditing(null); syncLinkedMutation("projects", project.id, project as unknown as Row); }} /></Suspense>}
      {linkedEditing?.activity.area === "appointments" && <RecordLinksDialog area="appointments" id={linkedEditing.activity.id}
        title={String(linkedEditing.row.title ?? linkedEditing.activity.title)} onClose={() => setLinkedEditing(null)}
        onSaved={() => { const { activity, row } = linkedEditing; setLinkedEditing(null); syncLinkedMutation(activity.area, activity.id, row); }} />}
      {linkedDeleting && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Löschen bestätigen">
        <div className="modal-heading"><h2>Eintrag löschen?</h2><button className="icon-button" disabled={saving} onClick={() => setLinkedDeleting(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
        <div className="settings-panel"><p>„{String(linkedDeleting.row.name ?? linkedDeleting.row.title ?? linkedDeleting.row.subject ?? linkedDeleting.row.object_name ?? linkedDeleting.activity.id)}“ aus dem aktiven Bestand löschen? Frühere Stände bleiben in der Historie und können durch Administratoren wiederhergestellt werden.</p>
          {linkedDeleting.activity.area === "documents" && <p>Die Dateiversionen bleiben für die Historie archiviert. Solange das Dokument verknüpft ist, ist Löschen nicht möglich.</p>}
          {documentAreas.includes(linkedDeleting.activity.area) && <p>Verknüpfte Dokumente bleiben im Dokumentenbereich erhalten.</p>}
          {linkedDeleting.activity.area === "contractors" && <p>Der Kontakt wird aus allen zugeordneten WEGs gelöscht. Verknüpfte Angebote verhindern das Löschen.</p>}
          {linkedDeleting.activity.area === "projects" && <p>Aufgaben und Meilensteine dieses Projekts werden ebenfalls entfernt.</p>}
          {deleteError && <div className="form-error" role="alert">{deleteError}</div>}
        </div><div className="modal-footer"><button className="outline-button" disabled={saving} onClick={() => setLinkedDeleting(null)}>Abbrechen</button><button className="primary-button danger-button" disabled={saving} onClick={() => void confirmLinkedDelete()}><Trash2 size={16} />{saving ? "Wird gelöscht …" : "Aus Bestand löschen"}</button></div>
      </section></div>}
      {editingAccess && <UserAccessModal row={editingAccess} communities={communities} onClose={() => setEditingAccess(null)} onSaved={() => { setEditingAccess(null); setRefresh((value) => value + 1); }} />}
      {deleting && definition && <div className="modal-backdrop"><section className="record-modal" role="dialog" aria-modal="true" aria-label="Löschen bestätigen">
        <div className="modal-heading"><h2>{definition.singular} löschen?</h2><button className="icon-button" disabled={saving} onClick={() => setDeleting(null)} aria-label="Schließen" title="Schließen"><X size={18} /></button></div>
        <div className="settings-panel"><p>{section === "users" ? `Benutzer „${String(deleting.name ?? deleting.id)}“ dauerhaft löschen? Anmeldedaten, WEG-Zuordnungen und Erinnerungszuweisungen werden entfernt.` : `„${String(deleting.name ?? deleting.title ?? deleting.subject ?? deleting.inspection_type ?? deleting.id)}“ aus dem aktiven Bestand löschen? Frühere Stände bleiben in der Historie und können durch Administratoren wiederhergestellt werden.`}</p>
          {section === "documents" && <p>Die Dateiversionen bleiben für die Historie archiviert. Solange das Dokument verknüpft ist, ist Löschen nicht möglich.</p>}
          {documentAreas.includes(section) && <p>Verknüpfte Dokumente bleiben im Dokumentenbereich erhalten.</p>}
          {section === "contractors" && <p>Der Kontakt wird aus allen zugeordneten WEGs gelöscht. Verknüpfte Angebote verhindern das Löschen.</p>}
          {deleteError && <div className="form-error" role="alert">{deleteError}</div>}
        </div><div className="modal-footer"><button className="outline-button" disabled={saving} onClick={() => setDeleting(null)}>Abbrechen</button><button className="primary-button danger-button" disabled={saving} onClick={() => void confirmDelete()}><Trash2 size={16} />{saving ? "Wird gelöscht …" : "Aus Bestand löschen"}</button></div>
      </section></div>}
      {profileOpen && <ProfileModal user={user} communities={communities} onSaved={setUser} onAuthenticated={result => { setToken(result.access_token); setUser(result.user); }} onClose={() => setProfileOpen(false)} onLogout={logout} onPasswordChanged={() => { logout(); setLoginError(""); setLoginNotice("Passwort geändert. Bitte erneut anmelden."); }} />}
      {historyTarget && <Suspense fallback={null}><HistoryPanel area={historyTarget.area} recordId={historyTarget.id} isAdmin={user.role === "admin"} canEditDocuments={allowed("documents", "edit")} onClose={() => setHistoryTarget(null)} onChanged={() => setRefresh(value => value + 1)} /></Suspense>}
      {toast && <div className="toast"><Check size={16} />{toast}<button onClick={() => setToast("")} aria-label="Meldung schließen" title="Meldung schließen"><X size={15} /></button></div>}
    </div>
  );
}


export default App;
