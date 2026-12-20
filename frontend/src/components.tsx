import { useState, type FormEvent, type ReactNode } from "react";
import type { Dict } from "./api";

const ZONE = "Europe/Zurich";
const dtf = new Intl.DateTimeFormat("en-GB", {
  timeZone: ZONE,
  year: "numeric",
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZoneName: "longOffset",
});

export function fmtTime(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return dtf.format(d);
}

export function fmtDate(v: string | null | undefined): string {
  return v ? v : "—";
}

export function relative(v: string | null | undefined, now = Date.now()): string {
  if (!v) return "";
  const diff = new Date(v).getTime() - now;
  const h = Math.round(Math.abs(diff) / 3_600_000);
  const label = h >= 48 ? `${Math.round(h / 24)}d` : `${h}h`;
  return diff < 0 ? `${label} ago` : `in ${label}`;
}

export function label(v: string | null | undefined): string {
  return v ? v.replace(/_/g, " ") : "—";
}

const TONES: Record<string, string> = {
  overdue: "danger",
  unknown: "danger",
  unknown_start: "danger",
  critical: "danger",
  escalated: "danger",
  rejected: "danger",
  error: "danger",
  failed: "danger",
  quarantine: "danger",
  potential_urgent_date: "danger",
  due_24h: "warn",
  high: "warn",
  awaiting_criteria: "warn",
  provisional: "warn",
  uncertain: "warn",
  incomplete: "warn",
  no_signal_review: "warn",
  open: "warn",
  deferred: "warn",
  in_review: "info",
  info_requested: "warn",
  proposed: "info",
  due_72h: "info",
  verified: "ok",
  assessed: "ok",
  released: "ok",
  accepted: "ok",
  import_accepted: "ok",
  on_track: "ok",
  passed: "ok",
  active: "ok",
  approved: "ok",
  acknowledged: "ok",
  confirmed_same_case: "ok",
  completed: "ok",
  case_created: "ok",
  linked: "ok",
  likely_valid: "ok",
  excluded: "muted",
  superseded: "muted",
  no_pilot_deadline: "muted",
  resolved: "muted",
  queued: "info",
  processing: "info",
  sending: "info",
  awaiting_reprocess: "warn",
  reprocessed: "ok",
  cancelled: "muted",
  no_pilot_rule: "muted",
};

export function Badge({ value, tone }: { value: string | null | undefined; tone?: string }) {
  if (!value) return <span className="muted">—</span>;
  return <span className={`badge badge-${tone ?? TONES[value] ?? "neutral"}`}>{label(value)}</span>;
}

export function ErrorBox({ error }: { error: string | null | undefined }) {
  if (!error) return null;
  return (
    <div className="alert alert-error" role="alert">
      <strong>Unable to complete this request</strong><div>{error}</div>
    </div>
  );
}

export function Notice({ message }: { message: string | null | undefined }) {
  if (!message) return null;
  return (
    <div className="alert alert-ok" role="status">
      {message}
    </div>
  );
}

export function Card({ title, actions, children, className }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className ?? ""}`}>
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      <div className="card-body" tabIndex={0}>{children}</div>
    </section>
  );
}

export function KV({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty" role="status">{children}</p>;
}

/** A request without usable data must never render an empty or all-clear result. */
export function ResourceFeedback({ error, retry, message = "Loading records…" }: {
  error: string | null | undefined; retry: () => void; message?: string;
}) {
  if (!error) return <Empty>{message}</Empty>;
  return <div className="resource-error">
    <ErrorBox error={error} />
    <button className="btn-ghost" onClick={retry}>Retry</button>
  </div>;
}

interface Span {
  start: number;
  end: number;
  label: string;
}

export function EvidenceText({ text, suggestions }: { text: string; suggestions: Dict | null | undefined }) {
  const spans: Span[] = [];
  if (suggestions) {
    for (const [name, c] of Object.entries<Dict>(suggestions.criteria ?? {})) {
      if (c?.start != null) spans.push({ start: c.start, end: c.end, label: label(name) });
    }
    for (const key of ["patient_token", "reporter_token", "suspect_product", "event_date"]) {
      const v = suggestions[key];
      if (v?.start != null) spans.push({ start: v.start, end: v.end, label: label(key) });
    }
    for (const t of suggestions.event_terms ?? []) {
      if (t?.start != null) spans.push({ start: t.start, end: t.end, label: "event term" });
    }
  }
  const marks: string[][] = Array.from({ length: text.length + 1 }, () => []);
  for (const s of spans) for (let i = s.start; i < s.end && i < text.length; i++) marks[i].push(s.label);
  const parts: ReactNode[] = [];
  let i = 0;
  while (i < text.length) {
    const key = marks[i].join(", ");
    let j = i + 1;
    while (j < text.length && marks[j].join(", ") === key) j++;
    const chunk = text.slice(i, j);
    parts.push(
      key ? (
        <mark key={i} title={key}>
          {chunk}
        </mark>
      ) : (
        <span key={i}>{chunk}</span>
      ),
    );
    i = j;
  }
  return <pre className="evidence">{parts}</pre>;
}

const MEANING_TEXT: Record<string, string> = {
  case_verification: "I verify that this case revision is complete and accurate against its source evidence.",
  medical_assessment: "I attest this medical assessment (seriousness, expectedness, causality) for this revision.",
  followup_significance: "I attest my decision on whether this follow-up changes seriousness.",
  intake_exclusion: "I confirm this intake item is excluded from case processing for the stated reason.",
  export_release: "I release this exact export revision to the SafetyOne import simulator.",
  config_approval: "I independently approve this tested configuration revision.",
  quarantine_disposition: "I authorise disposition or recovery of this quarantined source row.",
  quarantine_recovery: "I confirm this corrected or matched record faithfully represents the quarantined source row.",
};

export function Pager({ page, pageSize, total, onPage, testId }: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (p: number) => void;
  testId?: string;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (total <= pageSize && page === 1) return <div className="pager small muted">{total} shown</div>;
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  return (
    <div className="pager" data-testid={testId}>
      <button className="btn-ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        ‹ Prev
      </button>
      <span className="small">
        {from}–{Math.min(page * pageSize, total)} of {total} · page {page}/{pages}
      </span>
      <button className="btn-ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next ›
      </button>
    </div>
  );
}

export function Progress({ pct, tone }: { pct: number; tone?: string }) {
  const v = Math.max(0, Math.min(100, Math.round(pct)));
  return (
    <div className={`progress ${tone ? `progress-${tone}` : ""}`} role="progressbar" aria-valuenow={v}
         aria-valuemin={0} aria-valuemax={100}>
      <div className="progress-bar" style={{ width: `${v}%` }} />
    </div>
  );
}

export function SignatureFields({ meaning, password, setPassword }: {
  meaning: string;
  password: string;
  setPassword: (v: string) => void;
}) {
  return (
    <fieldset className="signature">
      <legend>Electronic signature: {label(meaning)}</legend>
      <p className="sig-meaning">{MEANING_TEXT[meaning]}</p>
      <label>
        Re-enter your password to sign
        <input
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          data-testid={`sig-${meaning}`}
        />
      </label>
    </fieldset>
  );
}

export function ReasonForm({ label: lbl, button, onSubmit, busy, minLength = 10, testId }: {
  label: string;
  button: string;
  onSubmit: (reason: string) => Promise<unknown>;
  busy?: boolean;
  minLength?: number;
  testId?: string;
}) {
  const [reason, setReason] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    await onSubmit(reason);
    setReason("");
  };
  return (
    <form className="inline-form" onSubmit={submit}>
      <label>
        {lbl}
        <textarea
          value={reason}
          minLength={minLength}
          maxLength={2000}
          required
          onChange={(e) => setReason(e.target.value)}
          data-testid={testId}
        />
      </label>
      <button type="submit" disabled={busy}>
        {button}
      </button>
    </form>
  );
}
