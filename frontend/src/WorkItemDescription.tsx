import { useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import { MailAssignmentActions } from "./MailAssignmentActions";
import { MailBodyEditor } from "./MailBodyEditor";

type ImportedEmail = { receivedAt: string; subject: string; sender: string; originalSender: string; body: string };
type LinkedEmail = {
  id: number; subject: string; sender: string; received_at: string; body: string;
  forwarded: boolean; original_sender: string; work_item_id: number;
};

export function splitWorkItemDescription(text: string): { description: string; emails: ImportedEmail[] } {
  const header = /\r?\n\r?\n--- E-Mail ([^\r\n]*) ---\r?\nBetreff: ([^\r\n]*)\r?\nAbsender: ([^\r\n]*)\r?\n/g;
  const matches = [...text.matchAll(header)];
  return {
    description: matches.length ? text.slice(0, matches[0].index).trimEnd() : text,
    emails: matches.map((match, index) => {
      const body = text.slice(match.index! + match[0].length, matches[index + 1]?.index ?? text.length);
      const originalSender = body.match(/^Weitergeleitet; ursprünglicher Absender: ([^\r\n]*)\r?\n/);
      return {
        receivedAt: match[1],
        subject: match[2],
        sender: match[3],
        originalSender: originalSender?.[1] ?? "",
        body,
      };
    }),
  };
}

export function WorkItemDescription({ text, itemId, canManage = false, onChanged }: {
  text: string; itemId?: number; canManage?: boolean; onChanged?: () => void | Promise<void>;
}) {
  const { description, emails } = splitWorkItemDescription(text);
  const [linked, setLinked] = useState<LinkedEmail[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!canManage || !itemId) return;
    let active = true;
    setError("");
    api<LinkedEmail[]>(`/api/items/${itemId}/mail-imports`).then(rows => { if (active) setLinked(rows); })
      .catch(reason => { if (active) setError(errorMessage(reason)); });
    return () => { active = false; };
  }, [itemId, canManage, text]);
  return <div className="work-item-description">
    {error && <p className="form-error" role="alert">{error}</p>}
    {description && <p className="work-item-description-text">{description}</p>}
    {emails.length > 0 && <section className="work-item-emails" aria-label="Zugeordnete E-Mails">
      <h3>E-Mails ({emails.length})</h3>
      <p className="work-item-emails-hint">Neueste Zuordnung zuerst. Zum Lesen eine E-Mail aufklappen.</p>
      {[...emails].reverse().map((email, index) => {
        const receivedAt = email.receivedAt && !/(Z|[+-]\d{2}:\d{2})$/.test(email.receivedAt) ? `${email.receivedAt}Z` : email.receivedAt;
        const date = new Date(receivedAt);
        const matches = linked.filter(entry => entry.subject === email.subject && (entry.sender || "Unbekannt") === (email.sender || "Unbekannt")
          && (!email.receivedAt && !entry.received_at || date.getTime() === new Date(entry.received_at).getTime())
          && email.body === (entry.forwarded ? `Weitergeleitet; ursprünglicher Absender: ${entry.original_sender || "nicht ermittelt"}\n` : "") + entry.body);
        const entry = matches.length === 1 ? matches[0] : null;
        return <details className="work-item-email" key={`${email.receivedAt}-${email.subject}-${email.sender}-${index}`}>
          <summary>
            <span className="work-item-email-heading">
              <strong>{email.subject || "(Ohne Betreff)"}</strong>
              <span>{email.sender || "Unbekannter Absender"} · {Number.isNaN(date.getTime())
                ? email.receivedAt || "Datum unbekannt"
                : <time dateTime={email.receivedAt}>{date.toLocaleString("de-DE")}</time>}
                {email.originalSender && <> · Ursprünglicher Absender: {email.originalSender}</>}</span>
            </span>
          </summary>
          <div className="work-item-email-body" tabIndex={0} role="region" aria-label={`Nachricht: ${email.subject}`}>
            {email.body || "(Kein Nachrichtentext)"}
          </div>
          {canManage && entry && <><MailBodyEditor id={entry.id} body={entry.body} onChanged={async () => {
            await onChanged?.();
            setLinked(await api<LinkedEmail[]>(`/api/items/${itemId}/mail-imports`));
          }} /><MailAssignmentActions id={entry.id} subject={entry.subject} workItemId={entry.work_item_id} onChanged={async () => {
            await onChanged?.();
            setLinked(await api<LinkedEmail[]>(`/api/items/${itemId}/mail-imports`));
          }} /></>}
        </details>;
      })}
    </section>}
    {!description && !emails.length && "—"}
  </div>;
}
