import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, withParams, type Dict } from "../api";
import { AssignControl } from "../Assign";
import { useAuth } from "../auth";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Notice,
  Pager,
  Progress,
  ReasonForm,
  ResourceFeedback,
  SignatureFields,
  fmtTime,
  label,
} from "../components";
import { useAction, usePaged, usePolling, useResource } from "../hooks";

const FILTERS: [string, string][] = [
  ["pending", "Pending triage"],
  ["all", "All items"],
  ["info_requested", "Information requested"],
  ["linked", "Linked to case"],
  ["excluded", "Excluded"],
];
const CHANNELS = ["email", "call_transcript", "crm_export", "social_vendor", "sales_report"];
const ITEM_PAGE = 25;
const BATCH_PAGE = 8;
const QUARANTINE_PAGE = 10;
const RECOVERY_FIELDS = ["source_id", "channel", "language", "company_received_at", "safety_received_at", "narrative",
  "synthetic"];

const ADAPTER_FORMAT: Record<string, { extension: string; description: string }> = {
  envelope_jsonl: { extension: ".jsonl", description: "One synthetic JSON record per line, with source ID, channel, language, receipt evidence and narrative." },
  email_eml: { extension: ".eml", description: "One email message with source headers and X-Synthetic: true." },
  call_transcript_txt: { extension: ".txt", description: "Synthetic call transcript export with source metadata." },
  crm_csv: { extension: ".csv", description: "CRM export with the documented synthetic CSV headers." },
  social_vendor_json: { extension: ".json", description: "Social vendor export in the documented JSON structure." },
  sales_form_csv: { extension: ".csv", description: "Sales form export with the documented synthetic CSV headers." },
};

// One synthetic record per format, using the same headers/keys as the intake adapters.
const sampleText = "Reporter R-SYN-901 reports patient P-SYN-901 had rash after Biologic-X.";
const sampleReceipt = "2026-12-15T10:00:00+01:00";
const samples: Record<string, string> = {
  envelope_jsonl: JSON.stringify({ source_id: "SAMPLE-ENV-901", channel: "email", language: "en", company_received_at: sampleReceipt, narrative: sampleText, synthetic: true, receipt_evidence: { kind: "synthetic_source_metadata", reference: "SAMPLE-ENV-901" } }) + "\n",
  email_eml: `Message-ID: <SAMPLE-EMAIL-901@synthetic.invalid>\nX-Source-Id: SAMPLE-EMAIL-901\nX-Company-Received: ${sampleReceipt}\nX-Synthetic: true\nContent-Language: en\nContent-Type: text/plain; charset=utf-8\n\n${sampleText}\n`,
  call_transcript_txt: `=== CALL SAMPLE-CALL-901 ===\nCall-Started: ${sampleReceipt}\nLanguage: en\nSynthetic: true\n\nAgent: ${sampleText}\n`,
  crm_csv: `crm_record_id,created_at,forwarded_to_safety_at,language,request_text,synthetic\nSAMPLE-CRM-901,${sampleReceipt},,en,"${sampleText}",true\n`,
  social_vendor_json: JSON.stringify({ vendor: "Synthetic vendor", delivery_id: "SAMPLE-DELIVERY-901", posts: [{ post_id: "SAMPLE-SOC-901", delivered_to_company_at: sampleReceipt, lang: "en", text: sampleText, synthetic: true }] }, null, 2),
  sales_form_csv: `form_id,rep_contact_at,submitted_to_safety_at,language,report_text,synthetic\nSAMPLE-SALES-901,${sampleReceipt},,en,"${sampleText}",true\n`,
};

function Upload({ onDone }: { onDone: () => void }) {
  const adapters = useResource<string[]>("/api/intake/adapters");
  const [adapter, setAdapter] = useState("envelope_jsonl");
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const act = useAction();
  const [queued, setQueued] = useState<string | null>(null);
  const format = ADAPTER_FORMAT[adapter];
  const disabledReason = act.busy ? "Uploading file…" : adapters.error ? "Source adapters unavailable. Retry loading them."
    : !adapters.data ? "Loading source adapters…" : !adapters.data.includes(adapter) ? "Select an available adapter."
      : !file ? "Choose a source file to enable import." : file.size === 0 ? "Choose a non-empty source file." : null;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || disabledReason) return;
    const form = new FormData();
    form.append("adapter", adapter);
    form.append("file", file);
    setQueued(null);
    const b = await act.run(() => api.upload<Dict>("/api/intake/batches", form));
    if (b) {
      setQueued(`Batch ${b.batch_ref} queued: ${b.rows_received} rows will be imported in the background.`);
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      onDone();
    }
  };
  return (
    <form className="upload" onSubmit={submit}>
      <label>
        Source adapter
        <select value={adapter} onChange={(e) => setAdapter(e.target.value)} data-testid="adapter-select" disabled={!adapters.data || !!adapters.error || act.busy} aria-describedby="adapter-help">
          {(adapters.data ?? [adapter]).map((a) => (
            <option key={a} value={a}>
              {label(a)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Source file (synthetic only)
        <input ref={fileInput} type="file" accept={format?.extension} disabled={act.busy} aria-describedby="adapter-help import-help" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="upload-file" />
      </label>
      <button type="submit" disabled={!!disabledReason} aria-describedby="import-help">
        {act.busy ? "Uploading…" : "Import batch"}
      </button>
      <div className="upload-help" id="adapter-help"><strong>Expected format: {format?.extension ?? "select adapter"}</strong> · {format?.description} The server validates each row and retains malformed rows in quarantine.</div>
      <details className="upload-help">
        <summary>Format example and required source metadata</summary>
        <p className="small">Use a unique source reference, narrative, supported language (en, de, fr, it, es) and explicit synthetic marker. Supply the original company receipt with an offset when known; unknown receipt stays reviewable. Envelope channels: {CHANNELS.join(", ")}.</p>
        {format && samples[adapter] && <><a href={`data:text/plain;charset=utf-8,${encodeURIComponent(samples[adapter])}`} download={`synthetic-example${format.extension}`} data-testid="adapter-example">Download synthetic example</a><pre className="raw">{samples[adapter]}</pre></>}
      </details>
      {file && format && !file.name.toLowerCase().endsWith(format.extension) && <p className="upload-help warn-text" role="status">File extension differs from the selected format ({format.extension}). Check the adapter before importing; the server validates actual content.</p>}
      <div id="import-help" className="small muted" role="status">{disabledReason ?? (file ? `Ready to import ${file.name} · ${Math.ceil(file.size / 1024)} KB` : "")}</div>
      {adapters.error && <ResourceFeedback error={adapters.error} retry={() => void adapters.reload()} />}
      <ErrorBox error={act.error} />
      <Notice message={queued} />
    </form>
  );
}

function BatchStatus({ b }: { b: Dict }) {
  if (b.status === "completed") {
    return <Badge value={b.reconciled ? "reconciled" : "mismatch"} tone={b.reconciled ? "ok" : "danger"} />;
  }
  return (
    <div>
      <Badge value={b.status} />
      <Progress pct={b.progress_pct ?? 0} tone={b.status === "failed" ? "danger" : undefined} />
      <div className="small muted">
        {b.rows_processed}/{b.rows_received} rows
      </div>
    </div>
  );
}

function Batches({ onPick, onChanged }: { onPick: (id: number) => void; onChanged: () => void }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const batches = usePaged<Dict>(withParams("/api/intake/batches", { page, page_size: BATCH_PAGE }));
  const act = useAction();
  const active = (batches.data ?? []).some((b) => b.status === "queued" || b.status === "processing");
  usePolling(() => {
    void batches.reload();
    onChanged();
  }, 2000, active);
  return (
    <Card title="Batches & reconciliation" actions={<button className="btn-ghost" onClick={() => void batches.reload()}>Refresh</button>}>
      <ErrorBox error={act.error} />
      <Notice message={act.message} />
      {batches.error || !batches.data ? <ResourceFeedback error={batches.error} retry={() => void batches.reload()} message="Loading batches…" /> : batches.data.length === 0 ? (
        <Empty>No batches imported yet.</Empty>
      ) : (
        <table className="compact" data-testid="batches-table">
          <thead>
            <tr>
              <th>Batch</th>
              <th>Received</th>
              <th>Accepted</th>
              <th>Repeats</th>
              <th>Quarantined</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {(batches.data ?? []).map((b) => (
              <tr key={b.id} data-testid={`batch-${b.batch_ref}`}>
                <td>
                  <button className="link" onClick={() => onPick(b.id)} title="Show this batch's items">
                    {b.batch_ref}
                  </button>
                  <div className="small muted">
                    {b.filename} · {label(b.adapter)} · {fmtTime(b.uploaded_at)}
                  </div>
                  {b.status === "failed" && (
                    <div className="small danger-text">{b.error_detail}</div>
                  )}
                  {b.status === "failed" && can("intake.retry") && (
                    <ReasonForm
                      label="Reason for retry"
                      button="Retry import"
                      busy={act.busy}
                      testId={`retry-reason-${b.batch_ref}`}
                      onSubmit={async (reason) => {
                        const r = await act.run(
                          () => api.post(`/api/intake/batches/${b.id}/retry`, { reason }),
                          `${b.batch_ref} re-queued; import resumes from row ${b.rows_processed + 1}.`,
                        );
                        if (r) void batches.reload();
                      }}
                    />
                  )}
                </td>
                <td>{b.rows_received}</td>
                <td>{b.accepted}</td>
                <td>{b.exact_repeats}</td>
                <td>{b.quarantined}</td>
                <td>
                  <BatchStatus b={b} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {batches.data && !batches.error && <Pager page={page} pageSize={BATCH_PAGE} total={batches.total} onPage={setPage} />}
    </Card>
  );
}

function prefill(raw: string): string {
  try {
    const obj = JSON.parse(raw);
    if (obj && typeof obj === "object" && !Array.isArray(obj)) {
      const out: Dict = {};
      for (const k of RECOVERY_FIELDS) if (k in obj) out[k] = obj[k];
      return JSON.stringify(out, null, 2);
    }
  } catch {
    /* not JSON: start from an empty template */
  }
  return JSON.stringify(
    { source_id: "", channel: "email", language: "en", company_received_at: null, narrative: "", synthetic: true },
    null,
    2,
  );
}

function RecoveryForm({ q, onDone }: { q: Dict; onDone: () => void }) {
  const [mode, setMode] = useState<"corrected_record" | "existing_item">("corrected_record");
  const [record, setRecord] = useState(() => prefill(q.raw_record));
  const [itemRef, setItemRef] = useState("");
  const [evidence, setEvidence] = useState("");
  const [reason, setReason] = useState("");
  const [password, setPassword] = useState("");
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    let parsed: Dict | null = null;
    if (mode === "corrected_record") {
      try {
        parsed = JSON.parse(record);
      } catch {
        act.setError("Corrected record must be valid JSON");
        return;
      }
    }
    const r = await act.run(
      () =>
        api.post<Dict>(`/api/intake/quarantine/${q.id}/recover`, {
          mode,
          reason,
          password,
          record: parsed,
          item_ref: mode === "existing_item" ? itemRef : null,
          evidence_reference: evidence || null,
        }),
      "Recovery signed.",
    );
    if (r) {
      setPassword("");
      onDone();
    }
  };
  return (
    <form className="stack" onSubmit={submit} data-testid={`recover-form-${q.id}`}>
      <label>
        Recovery
        <select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)} data-testid="recover-mode">
          <option value="corrected_record">Correct the record and bring it into intake</option>
          <option value="existing_item">Link to an intake item that already holds this report</option>
        </select>
      </label>
      {mode === "corrected_record" ? (
        <>
          <label>
            Corrected record (JSON; the quarantined original stays unchanged)
            <textarea className="mono" rows={8} value={record} onChange={(e) => setRecord(e.target.value)}
                      data-testid="recover-record" />
          </label>
          <label>
            Evidence for the company receipt time (required if a receipt time is given)
            <input value={evidence} maxLength={500} onChange={(e) => setEvidence(e.target.value)}
                   data-testid="recover-evidence" />
          </label>
        </>
      ) : (
        <label>
          Existing intake item reference
          <input value={itemRef} placeholder="IN-000123" maxLength={32} onChange={(e) => setItemRef(e.target.value)}
                 data-testid="recover-item-ref" />
        </label>
      )}
      <label>
        Reason
        <textarea value={reason} minLength={10} maxLength={2000} required onChange={(e) => setReason(e.target.value)}
                  data-testid="recover-reason" />
      </label>
      <SignatureFields meaning="quarantine_recovery" password={password} setPassword={setPassword} />
      <button type="submit" disabled={act.busy}>
        Sign recovery
      </button>
      <ErrorBox error={act.error} />
    </form>
  );
}

function QuarantineResolveForm({ qid, onDone }: { qid: number; onDone: () => void }) {
  const [resolution, setResolution] = useState("");
  const [kind, setKind] = useState("authorised_disposition");
  const [password, setPassword] = useState("");
  const act = useAction();
  return (
    <form
      className="stack"
      data-testid="quarantine-resolve-form"
      onSubmit={async (e) => {
        e.preventDefault();
        const r = await act.run(
          () => api.post(`/api/intake/quarantine/${qid}/resolve`, { resolution, resolution_kind: kind, password }),
          "Quarantine disposition signed.",
        );
        if (r) {
          setResolution("");
          setPassword("");
          onDone();
        }
      }}
    >
      <label>
        Resolution kind
        <select value={kind} onChange={(e) => setKind(e.target.value)} data-testid="quarantine-kind">
          <option value="authorised_disposition">Authorised disposition (close without intake)</option>
          <option value="recover_for_reprocessing">Hold for recovery (e.g. vendor will resend)</option>
        </select>
      </label>
      <label>
        Resolution note
        <textarea value={resolution} minLength={10} maxLength={2000} required
                  onChange={(e) => setResolution(e.target.value)} data-testid="quarantine-resolution" />
      </label>
      <SignatureFields meaning="quarantine_disposition" password={password} setPassword={setPassword} />
      <button type="submit" disabled={act.busy}>
        Sign and resolve
      </button>
      <ErrorBox error={act.error} />
    </form>
  );
}

function QuarantineRow({ q, onDone }: { q: Dict; onDone: () => void }) {
  const { can } = useAuth();
  const [panel, setPanel] = useState<"" | "resolve" | "recover">("");
  const open = q.status === "open" || q.status === "awaiting_reprocess";
  return (
    <li data-testid={`quarantine-${q.id}`}>
      <div className="row-between">
        <div>
          <strong>Q-{q.id}</strong> <Badge value={q.status} /> <Badge value={q.error_code} tone="danger" />
          <span className="small muted">
            {" "}
            {q.batch_ref} row {q.row_number}
          </span>
        </div>
        {open && <AssignControl kind="quarantine" id={q.id} assigneeId={q.assignee_id} assignee={q.assignee} onDone={onDone} compact />}
      </div>
      <div className="small">{q.error_detail}</div>
      <pre className="raw">{q.raw_record}</pre>
      {open && can("intake.review") && (
        <div className="toolbar">
          {q.status === "open" && (
            <button className="btn-ghost" onClick={() => setPanel(panel === "resolve" ? "" : "resolve")}>
              Disposition…
            </button>
          )}
          <button className="btn-ghost" onClick={() => setPanel(panel === "recover" ? "" : "recover")}
                  data-testid={`recover-open-${q.id}`}>
            Recover…
          </button>
        </div>
      )}
      {panel === "resolve" && <QuarantineResolveForm qid={q.id} onDone={onDone} />}
      {panel === "recover" && <RecoveryForm q={q} onDone={onDone} />}
      {q.resolution && (
        <div className="small muted">
          {label(q.resolution_kind)}: {q.resolution}
          {q.recovered_item_id && (
            <>
              {" "}
              → <Link to={`/intake/items/${q.recovered_item_id}`}>{q.recovered_item_ref}</Link>
            </>
          )}
        </div>
      )}
    </li>
  );
}

function Quarantine({ refresh }: { refresh: number }) {
  const [page, setPage] = useState(1);
  const [openOnly, setOpenOnly] = useState(true);
  const [q, setQ] = useState("");
  const list = usePaged<Dict>(
    withParams("/api/intake/quarantine", { page, page_size: QUARANTINE_PAGE, open_only: openOnly, q }),
  );
  const { reload } = list;
  useEffect(() => {
    if (refresh) void reload();
  }, [refresh, reload]);
  return (
    <Card
      title="Quarantine (rows that could not be imported — never discarded)"
      actions={
        <div className="toolbar">
          <input className="search" aria-label="Search quarantine" placeholder="Search raw text or error" value={q}
                 onChange={(e) => { setQ(e.target.value); setPage(1); }} data-testid="quarantine-search" />
          <label className="check">
            <input type="checkbox" checked={openOnly} onChange={(e) => { setOpenOnly(e.target.checked); setPage(1); }} />{" "}
            open only
          </label>
        </div>
      }
    >
      <div id="quarantine" />
      {list.error || !list.data ? <ResourceFeedback error={list.error} retry={() => void list.reload()} message="Loading quarantine…" /> : list.data.length === 0 ? (
        <Empty>No quarantined rows in this view.</Empty>
      ) : (
        <ul className="list" data-testid="quarantine-list">
          {(list.data ?? []).map((row) => (
            <QuarantineRow key={row.id} q={row} onDone={() => void list.reload()} />
          ))}
        </ul>
      )}
      {list.data && !list.error && <Pager page={page} pageSize={QUARANTINE_PAGE} total={list.total} onPage={setPage} />}
    </Card>
  );
}

export default function Intake() {
  const { can } = useAuth();
  const [filter, setFilter] = useState("pending");
  const [q, setQ] = useState("");
  const [channel, setChannel] = useState("");
  const [assignee, setAssignee] = useState("");
  const [batchId, setBatchId] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [tick, setTick] = useState(0);
  const [importTick, setImportTick] = useState(0);
  const path = withParams("/api/intake/items", {
    pending: filter === "pending",
    status: filter !== "pending" && filter !== "all" ? filter : null,
    q,
    channel,
    assignee,
    batch_id: batchId,
    page,
    page_size: ITEM_PAGE,
  });
  const items = usePaged<Dict>(path);
  const reset = (fn: () => void) => {
    fn();
    setPage(1);
  };
  const reload = () => {
    void items.reload();
    setTick(tick + 1);
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Intake & triage</h1>
        <button className="btn-ghost" onClick={reload}>
          Refresh
        </button>
      </div>

      {can("intake.import") && (
        <Card title="Import a source batch">
          <Upload onDone={reload} />
        </Card>
      )}

      <Card
        title="Intake items"
        actions={
          <div className="segmented">
            {FILTERS.map(([k, t]) => (
              <button key={k} className={filter === k ? "active" : ""} onClick={() => reset(() => setFilter(k))}>
                {t}
              </button>
            ))}
          </div>
        }
      >
        <div className="filters">
          <input className="search" aria-label="Search intake items" placeholder="Search reference, source ID or narrative" value={q}
                 onChange={(e) => reset(() => setQ(e.target.value))} data-testid="items-search" />
          <select value={channel} onChange={(e) => reset(() => setChannel(e.target.value))} aria-label="Channel">
            <option value="">All channels</option>
            {CHANNELS.map((c) => (
              <option key={c} value={c}>
                {label(c)}
              </option>
            ))}
          </select>
          <select value={assignee} onChange={(e) => reset(() => setAssignee(e.target.value))} aria-label="Owner"
                  data-testid="items-assignee">
            <option value="">Any owner</option>
            <option value="me">Assigned to me</option>
            <option value="unassigned">Unassigned</option>
          </select>
          {batchId && (
            <button className="btn-ghost" onClick={() => reset(() => setBatchId(null))}>
              Batch filter ✕
            </button>
          )}
        </div>
        {items.error || !items.data ? (<ResourceFeedback error={items.error} retry={() => void items.reload()} />) : (items.data ?? []).length === 0 ? (
          <Empty>No items in this view.</Empty>
        ) : (
          <table data-testid="items-table">
            <thead>
              <tr>
                <th>Item</th>
                <th>Channel</th>
                <th>Company receipt</th>
                <th>Screening (suggestion)</th>
                <th>Extraction</th>
                <th>Status</th>
                <th>Owner</th>
              </tr>
            </thead>
            <tbody>
              {(items.data ?? []).map((i) => (
                <tr key={i.id} className={i.urgent ? "row-urgent" : ""}>
                  <td>
                    <Link to={`/intake/items/${i.id}`}>{i.item_ref}</Link>
                    <div className="small muted">{i.source_id}</div>
                    {i.recovered_from_quarantine_id && <div className="small muted">recovered from Q-{i.recovered_from_quarantine_id}</div>}
                  </td>
                  <td>
                    {label(i.channel)} <span className="muted">· {i.language}</span>
                  </td>
                  <td>
                    {i.company_received_at ? fmtTime(i.company_received_at) : i.company_received_date ?? "—"}
                    <div className="small">
                      <Badge value={i.receipt_status} tone={["source_timestamp", "corrected"].includes(i.receipt_status) ? "ok" : "danger"} />
                    </div>
                  </td>
                  <td>
                    <Badge value={i.screening_category} />
                    {i.urgent && <Badge value="urgent review" tone="danger" />}
                  </td>
                  <td>
                    <Badge value={i.extraction_status} />
                  </td>
                  <td>
                    <Badge value={i.status} />
                  </td>
                  <td>
                    {["awaiting_screening", "in_review", "info_requested"].includes(i.status) ? (
                      <AssignControl kind="intake" id={i.id} assigneeId={i.assignee_id} assignee={i.assignee}
                                     onDone={reload} compact />
                    ) : (
                      <span className="muted small">{i.assignee ?? "—"}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {items.data && !items.error && <Pager page={page} pageSize={ITEM_PAGE} total={items.total} onPage={setPage} testId="items-pager" />}
      </Card>

      <div className="grid-2">
        <Batches key={`b-${tick}`} onPick={(id) => reset(() => { setBatchId(id); setFilter("all"); })}
                 onChanged={() => {
                   void items.reload();
                   setImportTick((n) => n + 1);
                 }} />
        <Quarantine key={`q-${tick}`} refresh={importTick} />
      </div>
    </div>
  );
}
