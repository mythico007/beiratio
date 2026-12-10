import { alphabetic } from "./api";

export type Assignee = { id: number; name: string; email: string };

export function AssigneeSelect({ users, value, onChange, name }: {
  users: Assignee[]; value: string; onChange?: (value: string) => void; name?: string;
}) {
  return <select name={name} value={onChange ? value : undefined} defaultValue={onChange ? undefined : value} onChange={onChange ? (event) => onChange(event.target.value) : undefined}>
    <option value="">Nicht zugewiesen</option>
    {value && !users.some((user) => user.name === value) && <option value={value}>{value} (bisheriger Eintrag)</option>}
    {[...users].sort((left, right) => alphabetic(left.name, right.name) || alphabetic(left.email, right.email)).map((user) =>
      <option key={user.id} value={user.name}>{user.name}{user.email ? ` (${user.email})` : ""}</option>)}
  </select>;
}
