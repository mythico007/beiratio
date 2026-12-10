import { Children, cloneElement, createContext, isValidElement, useContext, useEffect, useRef, useState, type HTMLAttributes, type ReactElement, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, GripVertical } from "lucide-react";
import { alphabetic, api, errorMessage } from "./api";

type Element = ReactElement<{
  children?: ReactNode; value?: string | number; defaultValue?: string; checked?: boolean;
  "data-sort-value"?: string | number;
  "data-sort-detail"?: string;
  "aria-label"?: string;
}>;

const ColumnOrder = createContext<number[]>([]);

export function useTableColumnOrder() {
  return useContext(ColumnOrder);
}

export function orderTableCells(children: ReactNode, order: number[]): ReactNode {
  const cells = elements(children);
  return cells.length === order.length ? order.map(index => cells[index]) : children;
}

function elements(children: ReactNode): Element[] {
  return Children.toArray(children).filter(isValidElement) as Element[];
}

function text(node: ReactNode): string {
  return Children.toArray(node).map(child => {
    if (!isValidElement(child)) return String(child);
    const element = child as Element;
    if (element.props["data-sort-value"] !== undefined) return String(element.props["data-sort-value"]);
    if (element.type === "input") return element.props.checked ? "Ja" : "Nein";
    if (element.type === "select") {
      const value = element.props.value ?? element.props.defaultValue;
      return text(elements(element.props.children).find(option => option.props.value === value)?.props.children ?? value);
    }
    return text(element.props.children ?? element.props.value);
  }).join(" ");
}

export function SortableTable({ children, storageKey, sortable: allowSort = true, ...props }: HTMLAttributes<HTMLTableElement> & { storageKey: string; sortable?: boolean }) {
  const [sort, setSort] = useState<{ column: number; descending: boolean } | null>(null);
  const [storedOrder, setStoredOrder] = useState<{ key: string; ids: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const dragColumn = useRef<string | null>(null);
  useEffect(() => {
    let active = true;
    setStoredOrder(null);
    setError("");
    api<{ order: string[] }>(`/api/profile/column-order/${storageKey}`)
      .then(result => { if (active) setStoredOrder({ key: storageKey, ids: result.order }); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [storageKey, reload]);
  const sections = elements(children);
  const head = sections.find(section => section.type === "thead");
  const headerRow = elements(head?.props.children)[0];
  const headers = elements(headerRow?.props.children);
  const columns = headers.map((header, column) => ({ column, label: text(header.props.children) || header.props["aria-label"] || "Aktionen" }));
  const ids = columns.map(header => header.label);
  const ready = storedOrder?.key === storageKey;
  const saved = ready ? storedOrder.ids : [];
  const orderedIds = [...new Set(saved.filter(id => ids.includes(id))), ...ids.filter(id => !saved.includes(id))];
  const order = orderedIds.map(id => ids.indexOf(id));
  const sortable = columns.filter(header => text(headers[header.column].props.children));
  async function save(next: string[]) {
    if (!ready || busy) return;
    const previous = storedOrder;
    setBusy(true);
    setError("");
    setStoredOrder({ key: storageKey, ids: next });
    try {
      await api(`/api/profile/column-order/${storageKey}`, { method: "PUT", body: JSON.stringify({ order: next }) });
    } catch (reason) {
      setStoredOrder(previous);
      setError(errorMessage(reason));
    } finally { setBusy(false); }
  }
  function moveTo(id: string, target: number) {
    const next = [...orderedIds];
    const index = next.indexOf(id);
    if (index < 0 || target < 0 || target >= next.length || index === target) return;
    next.splice(index, 1);
    next.splice(target, 0, id);
    const all = [...next, ...saved.filter(value => !ids.includes(value))];
    void save(all);
  }
  function toggle(column: number) {
    setSort(current => ({ column, descending: current?.column === column ? !current.descending : false }));
  }
  const Direction = sort?.descending ? ArrowDown : ArrowUp;
  return <>
    {error && <p className="form-error" role="alert">Spaltenreihenfolge: {error} {!ready && <button type="button" className="text-button" onClick={() => setReload(value => value + 1)}>Erneut laden</button>}</p>}
    <details className="table-column-settings">
      <summary>Spaltenreihenfolge</summary>
      <div className="table-column-options">
        <p>Im Benutzerkonto gespeichert. Spalten können auch am Tabellenkopf gezogen werden.</p>
        {orderedIds.map((id, index) => <div className="table-column-option" key={id}>
          <span>{id}</span>
          <button type="button" className="icon-button" disabled={!ready || busy || index === 0} aria-label={`${id} nach links verschieben`} title="Nach links verschieben" onClick={() => moveTo(id, index - 1)}><ArrowUp size={16} /></button>
          <button type="button" className="icon-button" disabled={!ready || busy || index === orderedIds.length - 1} aria-label={`${id} nach rechts verschieben`} title="Nach rechts verschieben" onClick={() => moveTo(id, index + 1)}><ArrowDown size={16} /></button>
        </div>)}
        <button type="button" className="outline-button" disabled={!ready || busy} onClick={() => void save([])}>Standardreihenfolge wiederherstellen</button>
      </div>
    </details>
    {allowSort && <div className="mobile-table-sort">
      <label>Sortieren nach <select aria-label="Sortierspalte" value={sort?.column ?? ""}
        onChange={event => setSort(event.target.value === "" ? null : { column: Number(event.target.value), descending: false })}>
        <option value="">Standardreihenfolge</option>
        {sortable.map(header => <option key={header.column} value={header.column}>{header.label}</option>)}
      </select></label>
      <button type="button" className="icon-button" disabled={!sort} aria-label="Sortierrichtung umkehren" title="Sortierrichtung umkehren"
        onClick={() => sort && toggle(sort.column)}><Direction size={16} /></button>
    </div>}
    <ColumnOrder.Provider value={order}><table {...props}>{sections.map(section => {
      if (section.type === "thead" && headerRow) return cloneElement(section, {}, cloneElement(headerRow, {},
        order.map(column => {
          const header = headers[column];
          const id = ids[column];
          const canSort = allowSort && Boolean(text(header.props.children));
          return cloneElement(header as ReactElement<HTMLAttributes<HTMLTableCellElement>>, {
            "aria-sort": canSort ? sort?.column === column ? sort.descending ? "descending" : "ascending" : "none" : undefined,
            onDragOver: event => { if (ready && !busy && dragColumn.current !== null) event.preventDefault(); },
            onDrop: event => { event.preventDefault(); if (dragColumn.current !== null) moveTo(dragColumn.current, orderedIds.indexOf(id)); dragColumn.current = null; },
          }, <div className="table-header-content">
            <span className="table-column-grip" draggable={ready && !busy} aria-hidden="true" title={`${id} verschieben`}
              onDragStart={event => { dragColumn.current = id; event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", id); }}
              onDragEnd={() => { dragColumn.current = null; }}><GripVertical size={14} /></span>
            {canSort ? <button type="button" className="table-sort-button" onClick={() => toggle(column)}>
              {header.props.children}{sort?.column === column ? <Direction size={13} aria-hidden="true" /> : <ArrowUpDown size={13} aria-hidden="true" />}
            </button> : header.props.children}
          </div>);
        })));
      if (section.type !== "tbody") return section;
      const reorderRow = (row: Element) => row.type === "tr" ? cloneElement(row, {}, orderTableCells(row.props.children, order)) : row;
      if (!sort || !allowSort) return cloneElement(section, {}, elements(section.props.children).map(reorderRow));
      const rows: { row: Element; details: Element[]; index: number; value: string | number }[] = [];
      elements(section.props.children).forEach((row, index) => {
        if (row.props["data-sort-detail"] && rows.length) {
          rows[rows.length - 1].details.push(row);
          return;
        }
        const cell = elements(row.props.children)[sort.column];
        rows.push({ row, details: [], index, value: cell?.props["data-sort-value"] ?? text(cell?.props.children) });
      });
      rows.sort((left, right) => {
        const a = left.value, b = right.value;
        const emptyA = a === "" || a === "—", emptyB = b === "" || b === "—";
        if (emptyA !== emptyB) return emptyA ? 1 : -1;
        const result = typeof a === "number" && typeof b === "number" ? a - b : alphabetic(String(a), String(b));
        return (sort.descending ? -result : result) || left.index - right.index;
      });
      return cloneElement(section, {}, rows.flatMap(entry => [entry.row, ...entry.details].map(reorderRow)));
    })}</table></ColumnOrder.Provider>
  </>;
}
