import { FormEvent, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, Bell, Building2, Check, CircleHelp, ClipboardList, HardHat, LogOut, Menu, Settings, ShieldCheck, Trash2, Users, X, History as HistoryIcon } from "lucide-react";
import { alphabetic, api, validateDocumentUpload, defaultNavigationOrder, errorMessage, getCommunityId, getToken, setCommunityId, setToken, type AppSettings, type Area, type CommunityChoice, type Rights, type User } from "./api";
import { version } from "../package.json";
import { type Assignee } from "./AssigneeSelect";
import { MfaFlow, PasswordRecovery, type AuthResult, type AuthChallenge } from "./AccountControls";
import { type HistoryArea } from "./HistoryPanel";
import { AppointmentsPage } from "./Appointments";
import { workItemLinkValues, type LinkedActivity } from "./WorkItemLinks";
import { RecordLinksDialog, notifyRecordLinksChanged, recordLinkValues } from "./RecordLinks";
import { UnassignedMail } from "./UnassignedMail";
import { Row, MeetingAppointmentChoice, DashboardData, communityOptionLabel, ListFilter, Section, Definition, roles, definitions, nav, documentAreas, isArea } from "./appModel";
import { documentChoice, displayTrades, companyContacts, contractorContacts } from "./appCommon";
import { Login, BrandSymbol, ProfileModal, UserAccessModal, AuditPage } from "./AuthViews";
import { Dashboard } from "./Dashboard";
import { MeetingOverview, CollectionPage } from "./CollectionPage";
import { AgendaDetails, RecordDetails, ProjectAgendaTasks, agendaActivityDefinitions, previewFile, downloadFile } from "./RecordDetails";
import { RecordModal } from "./RecordModal";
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


function greetingForTime(date: Date) {
  const hour = date.getHours();
  if (hour >= 5 && hour < 11) return "Guten Morgen";
  if (hour >= 11 && hour < 18) return "Guten Tag";
  return "Guten Abend";
}

function App() {
  const [greeting, setGreeting] = useState(() => greetingForTime(new Date()));
  useEffect(() => {
    const updateGreeting = () => setGreeting(greetingForTime(new Date()));
    const timer = window.setInterval(updateGreeting, 60000);
    document.addEventListener("visibilitychange", updateGreeting);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", updateGreeting);
    };
  }, []);
  const [user, setUser] = useState<User | null>(null);
  const [brandingLogoUrl, setBrandingLogoUrl] = useState<string | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [communities, setCommunities] = useState<CommunityChoice[]>([]);
  const [communityId, setActiveCommunityId] = useState<number | null>(getCommunityId());
  const [editingAccess, setEditingAccess] = useState<Row | null>(null);
  const [saving, setSaving] = useState(false);
  const [section, setSection] = useState<Section>("dashboard");
  const [loginError, setLoginError] = useState("");
  const [loginNotice, setLoginNotice] = useState("");
  const [authChallenge, setAuthChallenge] = useState<AuthChallenge | null>(null);
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(location.hash.slice(1)).get("reset"));
  const [loading, setLoading] = useState(Boolean(getToken()));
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
  const [fontSize, setFontSize] = useState(() => {
    const stored = Number(localStorage.getItem("beiratio-font-size"));
    return [16, 18, 20, 24].includes(stored) ? stored : 16;
  });
  useEffect(() => {
    document.documentElement.style.fontSize = `${fontSize}px`;
    localStorage.setItem("beiratio-font-size", String(fontSize));
  }, [fontSize]);
  const [contractors, setContractors] = useState<Row[]>([]);
  const [linkedWorkItems, setLinkedWorkItems] = useState<Row[]>([]);
  const [documents, setDocuments] = useState<Row[]>([]);
  const [assignees, setAssignees] = useState<Assignee[]>([]);
  const [meetingAppointments, setMeetingAppointments] = useState<MeetingAppointmentChoice[]>([]);
  const [deleting, setDeleting] = useState<Row | null>(null);
  const [historyTarget, setHistoryTarget] = useState<{ area: HistoryArea; id: number | null } | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [records, setRecords] = useState<Row[]>([]);
  const [dashboard, setDashboard] = useState<DashboardData>({});
  const [audit, setAudit] = useState<Row[]>([]);
  const unitLeaveGuard = useRef<(() => boolean) | null>(null);
  const [loadedSection, setLoadedSection] = useState<Section | null>(null);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    if (section !== "meetings" || !user || !settings?.permissions[user.role].appointments.view) {
      setMeetingAppointments([]);
      return;
    }
    let active = true;
    api<{ events: MeetingAppointmentChoice[]; errors: string[] }>("/api/appointments/meeting-options")
      .then(result => {
        if (!active) return;
        setMeetingAppointments(result.events);
        result.errors.forEach(showToast);
      })
      .catch(error => { if (active) showToast(errorMessage(error)); });
    return () => { active = false; };
  }, [section, user, settings, communityId, refresh]);
  useEffect(() => {
    if (viewing && loadedSection === section) setViewingReady(true);
  }, [viewing, loadedSection, section]);

  useEffect(() => {
    let active = true;
    api<{ logo_url: string | null }>("/api/branding")
      .then((branding) => { if (active) setBrandingLogoUrl(branding.logo_url); })
      .catch(() => { if (active) setBrandingLogoUrl(null); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    const favicon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (favicon) {
      favicon.href = brandingLogoUrl ?? "/favicon.svg";
      favicon.type = brandingLogoUrl ? "image/png" : "image/svg+xml";
    }
  }, [brandingLogoUrl]);

  const refreshSession = useCallback(async () => {
    if (!getToken()) { setLoading(false); return; }
    try {
      const [currentUser, available] = await Promise.all([api<User>("/api/auth/me"), api<CommunityChoice[]>("/api/communities")]);
      const selected = available.find((community) => community.id === getCommunityId()) ?? available[0];
      setCommunities(available);
      setCommunityId(selected?.id ?? null);
      setActiveCommunityId(selected?.id ?? null);
      if (selected) setSettings(await api<AppSettings>("/api/settings"));
      setUser(currentUser);
    }
    catch (error) { setUser(null); setLoginError(errorMessage(error)); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { void refreshSession(); }, [refreshSession]);

  function allowed(area: Area, action: keyof Rights) {
    return Boolean(user && settings?.permissions[user.role][area]?.[action]);
  }
  const canManageSettings = user?.role === "admin" || user?.role === "board";
  const canViewMailInbox = Boolean(user && settings && (user.role === "admin" || settings.permissions[user.role].mail_imports?.view) && settings.permissions[user.role].items.view);
  const canManageMail = Boolean(user && settings && (user.role === "admin" || settings.permissions[user.role].mail_imports?.edit) && settings.permissions[user.role].items.edit);
  const uniqueMeetingAppointments = [...new Map(meetingAppointments.map(appointment => [appointment.id, appointment])).values()];
  function makeDefinition(section: Section, editing: Row | null): Definition | null {
    const baseDefinition = (isArea(section) && section !== "projects" && section !== "reports" && section !== "appointments" && section !== "meters") || section === "users" ? definitions[section] : null;
    return baseDefinition ? {
    ...baseDefinition,
    columns: [...baseDefinition.columns,
      ...(section === "events" && allowed("contractors", "view") ? [{ key: "contractor_id", label: "Firma" }, { key: "contractor_contact_id", label: "Ansprechpartner" }] : []),
      ...(documentAreas.includes(section) && allowed("documents", "view") ? [{ key: "document_ids", label: "Dokumente" }] : [])],
    fields: [...baseDefinition.fields, ...(documentAreas.includes(section) && allowed("documents", "view") ? [{ key: "document_ids", label: "Dokumente verknüpfen", type: "multiselect" }] : [])].filter((field) => !(editing && (field.type === "file" || field.key === "onedrive_url")) && !(field.key === "onedrive_url" && !settings?.onedrive_enabled) && (field.key !== "contractor_id" && field.key !== "contractor_contact_id" || allowed("contractors", "view")) && (field.key !== "appointment_id" || allowed("appointments", "view"))).map((field) => {
      if (field.key === "onedrive_url" && settings?.onedrive_auth_mode === "personal") return {
        ...field, type: "text", label: "OneDrive-Dateipfad (z. B. WEG/Protokoll.pdf)",
      };
      if (section === "documents" && field.key === "file") return {
        ...field, label: `Datei vom Gerät (maximal ${settings?.document_upload_limit_mib ?? 50} MiB)`,
      };
      if (((section === "documents" || section === "items") && field.key === "category") || (section === "contractors" && field.key === "trades")) {
        const existing = editing?.[field.key];
        const choices = field.key === "trades" ? settings?.trades : section === "items" ? settings?.item_categories : settings?.categories;
        return { ...field, options: Array.from(new Set([...(choices ?? []), ...(Array.isArray(existing) ? existing.map(String) : existing ? [String(existing)] : [])])).sort(alphabetic) };
      }
      if (section === "items" && field.key === "status") {
        const existing = editing?.status;
        return { ...field, options: [
          ...(settings?.item_statuses ?? []), ...(existing ? [String(existing)] : []),
        ].filter((option, index, options) => options.indexOf(option) === index).sort(alphabetic),
        defaultOption: settings?.item_statuses[0] };
      }
      if (section === "meetings" && field.key === "status") {
        const options = [...(settings?.meeting_statuses ?? []), ...(editing?.status ? [String(editing.status)] : [])];
        return { ...field, options: [...new Set(options)], defaultOption: settings?.meeting_statuses[0] };
      }
      if (section === "meetings" && field.key === "community_id") return {
        ...field, options: communities.map((community) => String(community.id)),
        optionLabels: Object.fromEntries(communities.map((community) => [String(community.id), community.name])),
      };
      if (section === "meetings" && field.key === "appointment_id") return {
        ...field,
        options: ["", ...uniqueMeetingAppointments.map((appointment) => appointment.id)],
        optionLabels: Object.fromEntries([
          ["", "Kein Kalendertermin"],
          ...uniqueMeetingAppointments.map((appointment) => [
            appointment.id,
            `${new Date(appointment.start).toLocaleString("de-DE")} · ${appointment.title} (${appointment.calendar})`,
          ]),
          ...(editing?.appointment_id && !uniqueMeetingAppointments.some((appointment) => appointment.id === editing.appointment_id)
            ? [[String(editing.appointment_id), String(editing.appointment_title ?? "Verknüpfter Termin")]] : []),
        ]),
      };
      if (field.key === "community_ids") return {
        ...field, options: communities.map((community) => String(community.id)),
        optionLabels: Object.fromEntries(communities.map((community) => [String(community.id), community.name])),
      };
      if (field.key === "contractor_id") {
        const available = [...contractors].filter((contractor) => !contractor.inactive || Number(contractor.id) === Number(editing?.contractor_id))
          .sort((left, right) => alphabetic(String(left.name), String(right.name)));
        return {
          ...field, options: ["", ...available.map((contractor) => String(contractor.id))],
          optionLabels: Object.fromEntries([["", "Keine Verknüpfung"], ...available.map((contractor) => [String(contractor.id), `${contractor.name}${contractor.inactive ? " [inaktiv]" : ""} (${displayTrades(contractor)})`])]),
        };
      }
      if (field.key === "contractor_contact_id") {
        const contacts = contractors.flatMap((contractor) =>
          companyContacts(contractor.contacts).map((contact) => ({
            id: String(contact.id ?? ""),
            contractorId: String(contractor.id),
            name: contact.name,
          })));
        return {
          ...field,
          contactOptions: contacts.filter((contact) => contact.id),
        };
      }
      if (field.key === "document_ids") return {
        ...field, documents: documents.map(documentChoice),
      };
      if (field.key === "assignee") return { ...field, type: "assignee", users: assignees };
      return field;
    }),
    } : null;
  }
  const definition = makeDefinition(section, editing);
  const linkedEditDefinition = linkedEditing ? makeDefinition(linkedEditing.activity.area, linkedEditing.row) : null;
  const title = section === "dashboard" ? greeting : section === "appointments" ? "Termine" : section === "meters" ? "Zählerstände" : section === "reports" ? "Berichte" : section === "projects" ? "Projekte" : section === "audit" ? "Änderungsprotokoll" : section === "settings" ? "Einstellungen" : section === "admin-settings" ? "Admin-Einstellungen" : section === "support" ? "Support & Hilfe" : definition?.title ?? "";
  const filteredRecords = useMemo(() => records.filter((row) => [
    ...Object.values(row),
    ...(section === "contractors" ? contractorContacts(row).flatMap(contact => [contact.name, contact.phone, contact.email]) : []),
  ].some((value) => String(value ?? "").toLowerCase().includes(query.toLowerCase()))), [records, query, section]);

  useEffect(() => {
    if (!user || communityId === null) return;
    let active = true;
    setLoadError("");
    setLoadedSection(null);
    setRecords([]);
    setLinkedWorkItems([]);
    const load = async () => {
      try {
        const currentSettings = await api<AppSettings>("/api/settings");
        if (!active) return;
        setSettings(currentSettings);
        if (isArea(section) && !currentSettings.permissions[user.role][section].view) {
          setSection("dashboard");
          throw new Error("Keine Berechtigung für diesen Fachbereich");
        }
        if (section === "items" && listFilter.startsWith("group:")
            && !(currentSettings.item_filters ?? []).some(filter => filter.name === listFilter.slice(6))) {
          setListFilter("all");
          return;
        }
        const filterQuery = section === "items" && listFilter.startsWith("group:")
          ? `?${new URLSearchParams({ filter: "custom", group: listFilter.slice(6) })}`
          : `?filter=${listFilter}`;
        const dataUrl = section === "audit" ? "/api/audit" : (isArea(section) && section !== "projects" && section !== "reports" && section !== "appointments" && section !== "units" && section !== "meters") || section === "users"
          ? `/api/${definitions[section].endpoint}${section === "documents" ? "?include_versions=true" : (section === "items" || section === "inspections") ? filterQuery : ""}` : null;
        const [dashboardData, data, directory, availableDocuments, availableAssignees, availableWorkItems] = await Promise.all([
          api<DashboardData>("/api/dashboard"),
          dataUrl ? api<Row[]>(dataUrl) : Promise.resolve([]),
          (section === "offers" || section === "warranties" || section === "projects" || section === "items" || section === "events" || section === "inspections" || section === "agenda") && currentSettings.permissions[user.role].contractors.view ? api<Row[]>("/api/contractors") : Promise.resolve([]),
          (documentAreas.includes(section) || section === "agenda") && currentSettings.permissions[user.role].documents.view ? api<Row[]>("/api/documents?include_versions=true") : Promise.resolve([]),
          (section === "items" || section === "projects" || section === "warranties" || section === "meetings") && (currentSettings.permissions[user.role][section].create || currentSettings.permissions[user.role][section].edit)
            ? api<Assignee[]>("/api/assignees") : Promise.resolve([]),
          (section === "events" || section === "resolutions") && currentSettings.permissions[user.role].items.view ? api<Row[]>("/api/items?filter=all") : Promise.resolve([]),
        ]);
        if (!active) return;
        setDashboard(dashboardData);
        setContractors(directory);
        setDocuments(availableDocuments);
        setAssignees(availableAssignees);
        setLinkedWorkItems(availableWorkItems);
        if (section === "audit") setAudit(data);
        else setRecords(section === "items" ? data.map(row => ({
          ...row, document_ids: [...new Set([
            ...(Array.isArray(row.document_ids) ? row.document_ids.map(Number) : []),
            ...availableDocuments.filter(document => Array.isArray(document.work_item_ids) && document.work_item_ids.map(Number).includes(Number(row.id))).map(document => Number(document.id)),
          ])],
        })) : data);
        if (active) setLoadedSection(section);
      } catch (error) {
        if (active) { setLoadError(errorMessage(error)); showToast(errorMessage(error)); }
      }
    };
    void load();
    return () => { active = false; };
  }, [section, listFilter, refresh, user, communityId]);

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

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setLoginError("");
    setLoginNotice("");
    try {
      const result = await api<AuthResult | AuthChallenge>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: form.get("email"), password: form.get("password"), remember_me: form.get("remember_me") === "on" }),
      });
      if ("challenge" in result) { setAuthChallenge(result); return; }
      await completeLogin(result);
    } catch (error) { setLoginError(errorMessage(error)); }
  }

  async function completeLogin(result: AuthResult) {
    setAuthChallenge(null);
    setLoginError("");
    try {
      setToken(result.access_token);
      const available = await api<CommunityChoice[]>("/api/communities");
      const selected = available.find((community) => community.id === getCommunityId()) ?? available[0];
      setCommunities(available);
      setCommunityId(selected?.id ?? null);
      setActiveCommunityId(selected?.id ?? null);
      if (selected) setSettings(await api<AppSettings>("/api/settings"));
      setUser(result.user);
    } catch (error) {
      setToken(null);
      setCommunityId(null);
      setActiveCommunityId(null);
      setCommunities([]);
      setSettings(null);
      setUser(null);
      setLoginError(`Anmeldung war erfolgreich, aber die Sitzung konnte nicht eingerichtet werden. Bitte erneut anmelden. ${errorMessage(error)}`);
    }
  }

  function logout() {
    if (unitLeaveGuard.current?.() === false) return;
    setHistoryTarget(null);
    setAuthChallenge(null);
    setToken(null);
    setUser(null);
    setSettings(null);
    setCommunities([]);
    setCommunityId(null);
    setActiveCommunityId(null);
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
      {mobileOpen && <button className="sidebar-backdrop" aria-label="Menü schließen" onClick={() => setMobileOpen(false)} />}
      <aside className={`sidebar ${mobileOpen ? "sidebar-open" : ""}`}>
        <div className="brand"><BrandSymbol logoUrl={brandingLogoUrl} /><div><strong>beiratio</strong><span>WEG-BOARD</span><span>Version {version}</span></div><button className="icon-button close-menu" onClick={() => setMobileOpen(false)} aria-label="Menü schließen" title="Menü schließen"><X size={18} /></button></div>
        <label className="community-select"><div className="community-symbol"><Building2 size={17} /></div><div><span>Aktuelle WEG</span><select aria-label="WEG auswählen" value={communityId} disabled={saving} onChange={(event) => changeCommunity(Number(event.target.value))}>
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
      <main className="main-area">
        <header className="topbar">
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
        </header>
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
