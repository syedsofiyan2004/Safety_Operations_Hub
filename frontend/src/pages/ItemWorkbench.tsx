import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  EvidenceText,
  KV,
  Notice,
  ReasonForm,
  SignatureFields,
  fmtTime,
  label,
} from "../components";
import { useAction, useResource } from "../hooks";

export const CRITERIA = ["patient", "reporter", "suspect_product", "adverse_event"] as const;
type Criterion = { status: "present" | "absent" | "uncertain"; evidence: string };
export type CriteriaState = Record<(typeof CRITERIA)[number], Criterion>;

export function criteriaFrom(suggestions: Dict | null | undefined): CriteriaState {
  const out = {} as CriteriaState;
  for (const c of CRITERIA) {
    const s = suggestions?.criteria?.[c];
    out[c] = { status: s?.status ?? "uncertain", evidence: s?.evidence ?? "" };
  }
  return out;
}

export function CriteriaEditor({ value, onChange, narrative }: {
  value: CriteriaState;
  onChange: (v: CriteriaState) => void;
  narrative: string;
}) {
  return (
    <table className="compact criteria-editor">
      <thead>
        <tr>
          <th>Minimum criterion</th>
          <th>Human decision</th>
          <th>Evidence (exact quote from source)</th>
        </tr>
      </thead>
      <tbody>
        {CRITERIA.map((c) => {
          const v = value[c];
          const quoted = !v.evidence || narrative.includes(v.evidence);
          return (
            <tr key={c}>
              <th>{label(c)}</th>
              <td>
                <select
                  value={v.status}
                  data-testid={`crit-${c}`}
                  onChange={(e) => onChange({ ...value, [c]: { ...v, status: e.target.value as Criterion["status"] } })}
                >
                  <option value="present">present</option>
                  <option value="absent">absent</option>
                  <option value="uncertain">uncertain</option>
                </select>
              </td>
              <td>
                <input
                  value={v.evidence}
                  maxLength={400}
                  className={quoted ? "" : "invalid"}
                  data-testid={`crit-ev-${c}`}
                  onChange={(e) => onChange({ ...value, [c]: { ...v, evidence: e.target.value } })}
                />
                {!quoted && <div className="small danger-text">Not found verbatim in the source.</div>}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export interface FieldsState {
  patient_token: string;
  reporter_token: string;
  suspect_product: string;
  event_terms: string;
  event_date_text: string;
  processor_note: string;
}

export function fieldsFrom(s: Dict | null | undefined, existing?: Dict): FieldsState {
  if (existing) {
    return {
      patient_token: existing.patient_token ?? "",
      reporter_token: existing.reporter_token ?? "",
      suspect_product: existing.suspect_product ?? "",
      event_terms: (existing.event_terms ?? []).join(", "),
      event_date_text: existing.event_date_text ?? "",
      processor_note: existing.processor_note ?? "",
    };
  }
  return {
    patient_token: s?.patient_token?.value ?? "",
    reporter_token: s?.reporter_token?.value ?? "",
    suspect_product: s?.suspect_product?.value ?? "",
    event_terms: (s?.event_terms ?? []).map((t: Dict) => t.value).join(", "),
    event_date_text: s?.event_date?.value ?? "",
    processor_note: "",
  };
}

export function fieldsPayload(f: FieldsState) {
  const opt = (v: string) => (v.trim() ? v.trim() : null);
  return {
    patient_token: opt(f.patient_token),
    reporter_token: opt(f.reporter_token),
    suspect_product: opt(f.suspect_product),
    event_terms: f.event_terms
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean),
    event_date_text: opt(f.event_date_text),
    processor_note: opt(f.processor_note),
  };
}

export function FieldsEditor({ value, onChange }: { value: FieldsState; onChange: (v: FieldsState) => void }) {
  const field = (k: keyof FieldsState, text: string, hint?: string) => (
    <label key={k}>
      {text}
      <input value={value[k]} data-testid={`field-${k}`} onChange={(e) => onChange({ ...value, [k]: e.target.value })} />
      {hint && <span className="small muted">{hint}</span>}
    </label>
  );
  return (
    <div className="fields-grid">
      {field("patient_token", "Patient (pseudonymous token)")}
      {field("reporter_token", "Reporter (pseudonymous token)")}
      {field("suspect_product", "Suspect product")}
      {field("event_terms", "Event terms (verbatim, comma-separated)")}
      {field("event_date_text", "Event date (as written in source)")}
      {field("processor_note", "Processor note", "Free text; not sent to any model")}
    </div>
  );
}

function SuggestionPanel({ run, item }: { run: Dict | null; item: Dict }) {
  if (!run) return <Empty>No extraction run yet (status: {label(item.extraction_status)}).</Empty>;
  const s = run.suggestions;
  return (
    <div data-testid="suggestions">
      <div className="suggestion-head">
        <Badge value={run.status} />
        <span className="small">
          {run.provider === "local" ? `Local rules (no AI) · ${run.model}` : `${run.provider} · ${run.model}`}
          {run.development_only && <Badge value="development only" tone="warn" />}
        </span>
        <span className="small muted">
          prompt {run.prompt_version} · schema {run.schema_version}
          {run.latency_ms != null && ` · ${run.latency_ms} ms`}
          {run.error_code && ` · ${run.error_code}`}
        </span>
      </div>
      <p className="small muted">
        Suggestions only. The system does not decide seriousness, causality, exclusion, reportability or deadlines.
      </p>
      {s ? (
        <>
          <table className="compact">
            <tbody>
              {CRITERIA.map((c) => (
                <tr key={c}>
                  <th>{label(c)}</th>
                  <td>
                    <Badge value={s.criteria?.[c]?.status} />
                  </td>
                  <td className="quote">{s.criteria?.[c]?.evidence || <span className="muted">no evidence</span>}</td>
                </tr>
              ))}
              {(["patient_token", "reporter_token", "suspect_product", "event_date"] as const).map((k) => (
                <tr key={k}>
                  <th>{label(k)}</th>
                  <td colSpan={2}>{s[k]?.value ?? <span className="muted">—</span>}</td>
                </tr>
              ))}
              <tr>
                <th>Event terms</th>
                <td colSpan={2}>{(s.event_terms ?? []).map((t: Dict) => t.value).join(", ") || "—"}</td>
              </tr>
            </tbody>
          </table>
          {(s.uncertainty_notes ?? []).length > 0 && (
            <ul className="notes">
              {s.uncertainty_notes.map((n: string, i: number) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <Empty>No usable suggestions; manual extraction required.</Empty>
      )}
    </div>
  );
}

function Disposition({ d, reload }: { d: Dict; reload: () => void }) {
  const item = d.item;
  const run = d.latest_extraction;
  const nav = useNavigate();
  const [tab, setTab] = useState<"create" | "link" | "info" | "exclude">("create");
  const [criteria, setCriteria] = useState<CriteriaState>(criteriaFrom(run?.suggestions));
  const [fields, setFields] = useState<FieldsState>(fieldsFrom(run?.suggestions));
  const [reason, setReason] = useState("");
  const [password, setPassword] = useState("");
  const [caseId, setCaseId] = useState<string>("");
  const [linkType, setLinkType] = useState("followup");
  const cases = useResource<Dict[]>(tab === "link" ? "/api/cases" : null);
  const act = useAction();

  useEffect(() => {
    setCriteria(criteriaFrom(run?.suggestions));
    setFields(fieldsFrom(run?.suggestions));
  }, [run?.id]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const v = item.version;
    if (tab === "create") {
      const r = await act.run(() =>
        api.post<Dict>(`/api/intake/items/${item.id}/create-case`, {
          expected_version: v,
          fields: fieldsPayload(fields),
          criteria,
          reason,
        }),
      );
      if (r) nav(`/cases/${r.case_id}`);
    } else if (tab === "link") {
      const target = (cases.data ?? []).find((c) => String(c.id) === caseId);
      if (!target) return act.setError("Choose a case");
      const r = await act.run(() =>
        api.post<Dict>(`/api/intake/items/${item.id}/link`, {
          expected_version: v,
          case_id: target.id,
          expected_case_revision: target.current_revision,
          link_type: linkType,
          criteria,
          reason,
        }),
      );
      if (r) nav(`/cases/${r.case_id}`);
    } else if (tab === "info") {
      const r = await act.run(() => api.post(`/api/intake/items/${item.id}/request-info`, { expected_version: v, reason }));
      if (r) reload();
    } else {
      const r = await act.run(() =>
        api.post(`/api/intake/items/${item.id}/exclude`, { expected_version: v, reason, password }),
      );
      setPassword("");
      if (r) reload();
    }
  };

  return (
    <Card title="Human disposition" className="disposition">
      <div className="segmented">
        <button type="button" className={tab === "create" ? "active" : ""} onClick={() => setTab("create")}>
          Create case
        </button>
        <button type="button" className={tab === "link" ? "active" : ""} onClick={() => setTab("link")}>
          Link to existing case
        </button>
        <button
          type="button"
          className={tab === "info" ? "active" : ""}
          onClick={() => setTab("info")}
          disabled={item.status !== "in_review"}
        >
          Request information
        </button>
        <button type="button" className={tab === "exclude" ? "active" : ""} onClick={() => setTab("exclude")}>
          Exclude
        </button>
      </div>
      <form onSubmit={submit} className="stack" data-testid="disposition-form">
        {(tab === "create" || tab === "link") && (
          <>
            <h3>Minimum criteria for this source</h3>
            <CriteriaEditor value={criteria} onChange={setCriteria} narrative={item.narrative} />
          </>
        )}
        {tab === "create" && (
          <>
            <h3>Case fields (must appear in source)</h3>
            <FieldsEditor value={fields} onChange={setFields} />
          </>
        )}
        {tab === "link" && (
          <div className="fields-grid">
            <label>
              Target case
              <select value={caseId} onChange={(e) => setCaseId(e.target.value)} required data-testid="link-case">
                <option value="">Choose…</option>
                {(cases.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.case_ref} · {c.fields?.suspect_product ?? "?"} · {c.fields?.patient_token ?? "?"} · rev{" "}
                    {c.current_revision}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Link type
              <select value={linkType} onChange={(e) => setLinkType(e.target.value)} data-testid="link-type">
                <option value="followup">Follow-up (separate follow-up clock)</option>
                <option value="duplicate_source">Duplicate source of the same case</option>
                <option value="additional_information">Additional information</option>
              </select>
            </label>
          </div>
        )}
        {tab === "exclude" && (
          <p className="warn-text">
            Exclusion removes this item from case processing. It requires a documented reason and your electronic
            signature, and only a supervisor can reopen it.
          </p>
        )}
        <label>
          Reason (required, at least 10 characters)
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            required
            minLength={10}
            maxLength={2000}
            data-testid="disposition-reason"
          />
        </label>
        {tab === "exclude" && <SignatureFields meaning="intake_exclusion" password={password} setPassword={setPassword} />}
        <ErrorBox error={act.error} />
        <button type="submit" disabled={act.busy} data-testid="disposition-submit">
          {tab === "create"
            ? "Create case"
            : tab === "link"
              ? "Link to case"
              : tab === "info"
                ? "Record information request"
                : "Sign and exclude"}
        </button>
      </form>
    </Card>
  );
}

function ReceiptPanel({ d, reload }: { d: Dict; reload: () => void }) {
  const { can } = useAuth();
  const item = d.item;
  const known = ["source_timestamp", "corrected"].includes(item.receipt_status);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState("");
  const [evidence, setEvidence] = useState("");
  const [reason, setReason] = useState("");
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await act.run(
      () =>
        api.post(`/api/intake/items/${item.id}/correct-receipt`, {
          expected_version: item.version,
          company_received_at: at,
          evidence_reference: evidence,
          reason,
        }),
      "Receipt corrected; dependent clocks recalculated and history kept.",
    );
    if (r) {
      setOpen(false);
      reload();
    }
  };
  return (
    <Card
      title="Company receipt (day-zero evidence)"
      actions={
        can("receipt.correct") && (
          <button className="btn-ghost" onClick={() => setOpen(!open)}>
            {open ? "Cancel" : "Correct receipt"}
          </button>
        )
      }
    >
      {!known && (
        <div className="alert alert-error">
          Company receipt is <strong>{label(item.receipt_status)}</strong>. No reporting clock can be dated from this
          item until the original receipt is verified. Urgent review.
        </div>
      )}
      <KV
        rows={[
          ["Earliest company receipt", item.company_received_at ? fmtTime(item.company_received_at) : item.company_received_date ?? "—"],
          ["Receipt status", <Badge key="s" value={item.receipt_status} tone={known ? "ok" : "danger"} />],
          ["Original source value", <code key="r">{item.original_company_received_raw ?? "(missing)"}</code>],
          ["Safety handover (not used for clocks)", fmtTime(item.safety_received_at)],
          ["Imported (not used for clocks)", fmtTime(item.ingested_at)],
        ]}
      />
      {(d.receipt_corrections ?? []).length > 0 && (
        <ul className="small list">
          {d.receipt_corrections.map((c: Dict) => (
            <li key={c.id}>
              {fmtTime(c.corrected_at)}: {label(c.previous_status)} {c.previous_at ? fmtTime(c.previous_at) : ""} →{" "}
              {fmtTime(c.new_at)} · evidence: {c.evidence_reference} · {c.reason}
            </li>
          ))}
        </ul>
      )}
      {open && (
        <form className="stack" onSubmit={submit}>
          <label>
            Verified company receipt (ISO 8601 with UTC offset, e.g. 2026-12-14T09:30:00+01:00)
            <input value={at} onChange={(e) => setAt(e.target.value)} required data-testid="receipt-at" />
          </label>
          <label>
            Evidence reference (e.g. mailbox message id, call log id)
            <input value={evidence} onChange={(e) => setEvidence(e.target.value)} required minLength={3} />
          </label>
          <label>
            Reason
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={10} />
          </label>
          <ErrorBox error={act.error} />
          <button type="submit" disabled={act.busy}>
            Save correction
          </button>
        </form>
      )}
      <Notice message={act.message} />
    </Card>
  );
}

export default function ItemWorkbench() {
  const { id } = useParams();
  const { can, me } = useAuth();
  const res = useResource<Dict>(`/api/intake/items/${id}`);
  const act = useAction();
  const d = res.data;
  if (res.error) return <ErrorBox error={res.error} />;
  if (!d) return <div className="loading">Loading…</div>;
  const item = d.item;
  const run = d.latest_extraction;
  const open = ["in_review", "info_requested"].includes(item.status) && !item.case_id;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>
            {item.item_ref} <Badge value={item.status} />
            {item.urgent && <Badge value="urgent review" tone="danger" />}
          </h1>
          <div className="muted small">
            {item.source_id} · {label(item.channel)} · language {item.language} · version {item.version}
          </div>
        </div>
        <div className="toolbar">
          {can("intake.review") && (
            <button
              className="btn-ghost"
              disabled={act.busy}
              onClick={async () => {
                const r = await act.run(
                  () => api.post(`/api/intake/items/${item.id}/rerun-extraction`, { expected_version: item.version }),
                  "Extraction re-run queued; the worker will process it.",
                );
                if (r) void res.reload();
              }}
            >
              Re-run extraction
            </button>
          )}
          <button className="btn-ghost" onClick={() => void res.reload()}>
            Refresh
          </button>
        </div>
      </div>
      <ErrorBox error={act.error} />
      <Notice message={act.message} />

      {d.case && (
        <div className="alert alert-ok">
          Linked to <Link to={`/cases/${d.case.id}`}>{d.case.case_ref}</Link> ({label(d.case.status)}, revision{" "}
          {d.case.current_revision}). Disposition: {label(item.disposition)}.
        </div>
      )}
      {item.status === "excluded" && (
        <div className="alert alert-muted">
          Excluded by human decision: {item.disposition_reason}
          {me?.role === "supervisor" && (
            <ReasonForm
              label="Reopen reason (supervisor)"
              button="Reopen item"
              busy={act.busy}
              onSubmit={async (reason) => {
                const r = await act.run(() =>
                  api.post(`/api/intake/items/${item.id}/reopen`, { expected_version: item.version, reason }),
                );
                if (r) void res.reload();
              }}
            />
          )}
        </div>
      )}
      {item.status === "awaiting_screening" && (
        <div className="alert alert-muted">Extraction and screening pending in the background worker.</div>
      )}

      <div className="workbench">
        <div className="stack">
          <Card title="Source evidence (verbatim)">
            <EvidenceText text={item.narrative} suggestions={run?.suggestions} />
            <details>
              <summary className="small">Raw source record</summary>
              <pre className="raw">{item.raw_record}</pre>
            </details>
          </Card>
          <ReceiptPanel d={d} reload={() => void res.reload()} />
        </div>
        <div className="stack">
          <Card title="Screening (conservative suggestion)">
            <div>
              <Badge value={item.screening_category} />
            </div>
            <ul className="notes">
              {(item.screening_reasons ?? []).map((r: string, i: number) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          </Card>
          <Card title="Extraction suggestions">
            <SuggestionPanel run={run} item={item} />
          </Card>
          {open && can("intake.review") && <Disposition d={d} reload={() => void res.reload()} />}
        </div>
      </div>

      <div className="grid-2">
        <Card title="Duplicate candidates (local, explainable)">
          {(d.duplicate_candidates ?? []).length === 0 ? (
            <Empty>No candidates above threshold.</Empty>
          ) : (
            <ul className="list">
              {d.duplicate_candidates.map((c: Dict) => {
                const other = c.left_item_id === item.id ? [c.right_item_id, c.right_ref, c.right_source] : [c.left_item_id, c.left_ref, c.left_source];
                return (
                  <li key={c.id}>
                    <Link to={`/intake/items/${other[0]}`}>{other[1]}</Link> <span className="muted small">{other[2]}</span>{" "}
                    score {c.score.toFixed(2)} <Badge value={c.status} /> · <Link to="/duplicates">review</Link>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
        <Card title="Signatures">
          {(d.signatures ?? []).length === 0 ? (
            <Empty>None.</Empty>
          ) : (
            <ul className="list small">
              {d.signatures.map((s: Dict) => (
                <li key={s.id}>
                  {label(s.meaning)} by {s.signer_name} ({s.signer_username}) at {fmtTime(s.signed_at)} · version{" "}
                  {s.record_revision} · hash <code>{s.content_hash.slice(0, 12)}…</code>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title="Extraction history">
        <table className="compact">
          <thead>
            <tr>
              <th>Run</th>
              <th>Mode</th>
              <th>Status</th>
              <th>Started</th>
              <th>Outbound</th>
            </tr>
          </thead>
          <tbody>
            {(d.extraction_history ?? []).map((r: Dict) => (
              <tr key={r.id}>
                <td>#{r.id}</td>
                <td>
                  {r.mode} {r.development_only && <Badge value="development only" tone="warn" />}
                </td>
                <td>
                  <Badge value={r.status} /> {r.error_code && <span className="small muted">{r.error_code}</span>}
                </td>
                <td>{fmtTime(r.started_at)}</td>
                <td className="small muted">
                  {r.outbound_chars != null ? `${r.outbound_chars} pseudonymised chars` : "none (local)"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title="Audit trail for this item">
        <AuditList events={d.audit ?? []} />
      </Card>
    </div>
  );
}

export function AuditList({ events }: { events: Dict[] }) {
  if (events.length === 0) return <Empty>No events.</Empty>;
  return (
    <table className="compact">
      <thead>
        <tr>
          <th>When</th>
          <th>Who</th>
          <th>Action</th>
          <th>Reason</th>
        </tr>
      </thead>
      <tbody>
        {events.map((e) => (
          <tr key={e.id}>
            <td className="nowrap">{fmtTime(e.occurred_at)}</td>
            <td>
              {e.actor_username} <span className="muted small">({label(e.actor_role)})</span>
            </td>
            <td>
              {label(e.action)}
              {e.revision != null && <span className="muted small"> · rev {e.revision}</span>}
              {e.signature_id && <Badge value="signed" tone="ok" />}
            </td>
            <td className="small">{e.reason ?? ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
