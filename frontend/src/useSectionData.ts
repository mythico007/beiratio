import { useEffect, useState } from "react";
import { api, errorMessage, type AppSettings, type User } from "./api";
import { definitions, documentAreas, isArea, type DashboardData, type ListFilter, type Row, type Section } from "./appModel";
import type { Assignee } from "./AssigneeSelect";

export function useSectionData({ section, setSection, listFilter, setListFilter, refresh, user, communityId, setSettings, showToast }: {
  section: Section; setSection: (section: Section) => void; listFilter: ListFilter; setListFilter: (filter: ListFilter) => void;
  refresh: number; user: User | null; communityId: number | null; setSettings: (settings: AppSettings) => void; showToast: (message: string) => void;
}) {
  const [contractors, setContractors] = useState<Row[]>([]);
  const [linkedWorkItems, setLinkedWorkItems] = useState<Row[]>([]);
  const [documents, setDocuments] = useState<Row[]>([]);
  const [assignees, setAssignees] = useState<Assignee[]>([]);
  const [records, setRecords] = useState<Row[]>([]);
  const [dashboard, setDashboard] = useState<DashboardData>({});
  const [audit, setAudit] = useState<Row[]>([]);
  const [loadedSection, setLoadedSection] = useState<Section | null>(null);
  const [loadError, setLoadError] = useState("");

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

  return {
    contractors, setContractors, linkedWorkItems, setLinkedWorkItems, documents, setDocuments, assignees, setAssignees,
    records, setRecords, dashboard, setDashboard, audit, setAudit, loadedSection, setLoadedSection, loadError,
  };
}
