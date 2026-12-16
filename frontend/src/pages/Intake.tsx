import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, Notice, SignatureFields, fmtTime, label } from "../components";
import { useAction, useResource } from "../hooks";

const FILTERS: [string, string][] = [
  ["pending", "Pending triage"],
  ["all", "All items"],
  ["info_requested", "Information requested"],
  ["linked", "Linked to case"],
  ["excluded", "Excluded"],
];

function Upload({ onDone }: { onDone: () => void }) {
  const adapters = useResource<string[]>("/api/intake/adapters");
  const [adapter, setAdapter] = useState("envelope_jsonl");
  const [file, setFile] = useState<File | null>(null);
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("adapter", adapter);
    form.append("file", file);
    const b = await act.run(
      () => api.upload<Dict>("/api/intake/batches", form),
      `Batch imported. Received rows are reconciled below.`,
    );
    if (b) onDone();
  };
  return (
    <form className="upload" onSubmit={submit}>
      <label>
        Source adapter
        <select value={adapter} onChange={(e) => setAdapter(e.target.value)} data-testid="adapter-select">
          {(adapters.data ?? [adapter]).map((a) => (
            <option key={a} value={a}>
              {label(a)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Source file (synthetic only)
        <input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="upload-file" />
      </label>
      <button type="submit" disabled={!file || act.busy}>
        {act.busy ? "Importing…" : "Import batch"}
      </button>
      <ErrorBox error={act.error} />
      <Notice message={act.message} />
    </form>
  );
}

function QuarantineResolveForm({
  qid,
  busy,
  run,
  onDone,
}: {
  qid: number;
  busy?: boolean;
  run: (fn: () => Promise<unknown>, msg?: string) => Promise<unknown>;
  onDone: () => void;
}) {
  const [resolution, setResolution] = useState("");
  const [kind, setKind] = useState("authorised_disposition");
  const [password, setPassword] = useState("");
  return (
    <form
      className="stack"
      data-testid="quarantine-resolve-form"
      onSubmit={async (e) => {
        e.preventDefault();
        const r = await run(
          () =>
            api.post(`/api/intake/quarantine/${qid}/resolve`, {
              resolution,
              resolution_kind: kind,
              password,
            }),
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
          <option value="recover_for_reprocessing">Recover for reprocessing</option>
        </select>
      </label>
      <label>
        Resolution note
        <textarea
          value={resolution}
          minLength={10}
          maxLength={2000}
          required
          onChange={(e) => setResolution(e.target.value)}
          data-testid="quarantine-resolution"
        />
      </label>
      <SignatureFields meaning="quarantine_disposition" password={password} setPassword={setPassword} />
      <button type="submit" disabled={busy}>
        Sign and resolve
      </button>
    </form>
  );
}

export default function Intake() {
  const { can } = useAuth();
  const [filter, setFilter] = useState("pending");
  const path =
    filter === "pending" ? "/api/intake/items?pending=true" : filter === "all" ? "/api/intake/items" : `/api/intake/items?status=${filter}`;
  const items = useResource<Dict[]>(path);
  const batches = useResource<Dict[]>("/api/intake/batches");
  const quarantine = useResource<Dict[]>("/api/intake/quarantine");
  const qAct = useAction();

  const reload = () => {
    void items.reload();
    void batches.reload();
    void quarantine.reload();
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
              <button key={k} className={filter === k ? "active" : ""} onClick={() => setFilter(k)}>
                {t}
              </button>
            ))}
          </div>
        }
      >
        <ErrorBox error={items.error} />
        {(items.data ?? []).length === 0 ? (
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
              </tr>
            </thead>
            <tbody>
              {(items.data ?? []).map((i) => (
                <tr key={i.id} className={i.urgent ? "row-urgent" : ""}>
                  <td>
                    <Link to={`/intake/items/${i.id}`}>{i.item_ref}</Link>
                    <div className="small muted">{i.source_id}</div>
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
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <div className="grid-2">
        <Card title="Batches & reconciliation">
          {(batches.data ?? []).length === 0 ? (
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
                  <th>Reconciled</th>
                </tr>
              </thead>
              <tbody>
                {(batches.data ?? []).map((b) => (
                  <tr key={b.id}>
                    <td>
                      {b.batch_ref}
                      <div className="small muted">
                        {b.filename} · {label(b.adapter)} · {fmtTime(b.uploaded_at)}
                      </div>
                    </td>
                    <td>{b.rows_received}</td>
                    <td>{b.accepted}</td>
                    <td>{b.exact_repeats}</td>
                    <td>{b.quarantined}</td>
                    <td>
                      <Badge value={b.reconciled ? "reconciled" : "mismatch"} tone={b.reconciled ? "ok" : "danger"} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card title="Quarantine (rows that could not be parsed — never discarded)">
          <div id="quarantine" />
          <ErrorBox error={qAct.error} />
          {(quarantine.data ?? []).length === 0 ? (
            <Empty>No quarantined rows.</Empty>
          ) : (
            <ul className="list" data-testid="quarantine-list">
              {(quarantine.data ?? []).map((q) => (
                <li key={q.id}>
                  <div>
                    <strong>Q-{q.id}</strong> <Badge value={q.status} /> <Badge value={q.error_code} tone="danger" />
                    <span className="small muted"> row {q.row_number}</span>
                  </div>
                  <div className="small">{q.error_detail}</div>
                  <pre className="raw">{q.raw_record}</pre>
                  {q.status === "open" && can("intake.review") ? (
                    <QuarantineResolveForm
                      qid={q.id}
                      busy={qAct.busy}
                      run={qAct.run}
                      onDone={reload}
                    />
                  ) : (
                    q.resolution && (
                      <div className="small muted">
                        {label(q.resolution_kind)}: {q.resolution}
                      </div>
                    )
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
