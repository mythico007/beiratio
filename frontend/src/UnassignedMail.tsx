import { useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import { MailAssignmentActions } from "./MailAssignmentActions";
import { MailBodyEditor } from "./MailBodyEditor";

type Mail = {
  id: number; subject: string; sender: string; received_at: string; body: string;
  forwarded: boolean; original_sender: string; attachments: string[]; work_item_id: null;
};
type MailPage = { total: number; entries: Mail[] };

export function UnassignedMail({ canEdit }: { canEdit: boolean }) {
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const [page, setPage] = useState<MailPage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let active = true;
    setPage(null); setError("");
    api<MailPage>(`/api/mail-imports/unassigned?offset=${offset}&limit=50`).then(result => {
      if (!active) return;
      if (offset > 0 && result.total <= offset) setOffset(Math.max(0, Math.ceil(result.total / 50) - 1) * 50);
      else setPage(result);
    }).catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [open, offset, revision]);
  function reload() { setRevision(value => value + 1); }
  return <details className="panel settings-panel unassigned-mail" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Unzugeordnete E-Mails{page && ` (${page.total})`}</summary>
    <p>Importierte Nachrichten ohne Vorgang. Postfacheinstellungen und Originalnachrichten werden hier nicht verändert.</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    {!page && !error && <p role="status">E-Mails werden geladen …</p>}
    {page && <>
      {!page.entries.length && <p>Keine unzugeordneten E-Mails vorhanden.</p>}
      {page.entries.map(mail => <details className="work-item-email" key={mail.id}>
        <summary><span className="work-item-email-heading"><strong>{mail.subject || "(Ohne Betreff)"}</strong>
          <span>{mail.sender || "Unbekannter Absender"} · {mail.received_at ? new Date(mail.received_at).toLocaleString("de-DE") : "Datum unbekannt"}
            {(mail.forwarded || mail.original_sender) && ` · Ursprünglicher Absender: ${mail.original_sender || "nicht ermittelt"}`}</span>
        </span></summary>
        <div className="work-item-email-body" tabIndex={0} role="region" aria-label={`Nachricht: ${mail.subject}`}>{mail.body || "(Kein Nachrichtentext)"}</div>
        {mail.attachments.length > 0 && <p>Anhänge: {mail.attachments.join(", ")}</p>}
        {canEdit && <><MailBodyEditor id={mail.id} body={mail.body} onChanged={reload} />
          <MailAssignmentActions id={mail.id} subject={mail.subject} workItemId={null} onChanged={reload} /></>}
      </details>)}
      {page.total > 50 && <div className="row-actions">
        <button className="outline-button" disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - 50))}>Zurück</button>
        <span>{offset + 1}–{Math.min(offset + 50, page.total)} von {page.total}</span>
        <button className="outline-button" disabled={offset + 50 >= page.total} onClick={() => setOffset(value => value + 50)}>Weiter</button>
      </div>}
    </>}
  </details>;
}
