import { useState } from "react";
import { Link } from "react-router-dom";
import { api, withParams, type Dict } from "../api";
import { AssignControl } from "../Assign";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, Notice, Pager, fmtTime, label, relative } from "../components";
import { useAction, usePaged, usePolling, useResource } from "../hooks";

function refLink(r: Dict) {
  if (r.kind === "intake") return <Link to={`/intake/items/${r.id}`}>{r.ref}</Link>;
  if (r.kind === "case") return <Link to={`/cases/${r.id}`}>{r.ref}</Link>;
  return <Link to="/intake#quarantine">{r.ref}</Link>;
}

function AlertRow({ a, onDone }: { a: Dict; onDone: () => void }) {
  const { can } = useAuth();
  const [note, setNote] = useState("");
  const act = useAction();
  const ack = async () => {
    const r = await act.run(() => api.post(`/api/alerts/${a.id}/ack`, { note }));
    if (r) onDone();
  };
  return (
    <tr data-testid={`alert-${a.id}`}>
      <td>
        <Badge value={a.severity} />
      </td>
      <td>
        <Badge value={a.status} />
        {a.escalated_at && <div className="small danger-text">escalated {fmtTime(a.escalated_at)}</div>}
      </td>
      <td>
        <div>{a.message}</div>
        <div className="small muted">
          {label(a.kind)} · for: {a.assignee ?? label(a.responsible_role)}
          {a.case_id && (
            <>
              {" "}
              · <Link to={`/cases/${a.case_id}`}>case</Link>
            </>
          )}
          {a.intake_item_id && (
            <>
              {" "}
              · <Link to={`/intake/items/${a.intake_item_id}`}>intake item</Link>
            </>
          )}
        </div>
        {a.escalation_reason && <div className="small">{a.escalation_reason}</div>}
        {a.ack_note && <div className="small muted">Ack: {a.ack_note}</div>}
      </td>
      <td>
        {fmtTime(a.due_at)}
        <div className="small muted">{relative(a.due_at)}</div>
      </td>
      <td>
        {a.status === "open" && can("alert.ack") ? (
          <div className="row-form">
            <input placeholder="Acknowledgement note" value={note} onChange={(e) => setNote(e.target.value)} />
            <button disabled={act.busy || note.trim().length < 3} onClick={() => void ack()}>
              Acknowledge
            </button>
            <ErrorBox error={act.error} />
          </div>
        ) : null}
      </td>
    </tr>
  );
}

const QUEUE_PAGE = 25;
const ALERT_PAGE = 10;

export default function Operations() {
  const { can, me } = useAuth();
  const overview = useResource<Dict>("/api/ops/overview");
  const metrics = useResource<Dict>("/api/ops/metrics");
  const evalAct = useAction();

  const [qText, setQText] = useState("");
  const [risk, setRisk] = useState("");
  const [kind, setKind] = useState("");
  const [owner, setOwner] = useState("");
  const [myRole, setMyRole] = useState(false);
  const [qPage, setQPage] = useState(1);
  const queue = usePaged<Dict>(withParams("/api/ops/queue", {
    q: qText, risk, kind, assignee: owner, role: myRole ? me?.role : null, page: qPage, page_size: QUEUE_PAGE,
  }));

  const [alertView, setAlertView] = useState("mine");
  const [aPage, setAPage] = useState(1);
  const alerts = usePaged<Dict>(withParams("/api/alerts", {
    status: alertView === "resolved" ? "resolved" : "active",
    mine: alertView === "mine",
    escalated: alertView === "escalated" ? true : null,
    page: aPage,
    page_size: ALERT_PAGE,
  }));

  const reloadAll = () => {
    void overview.reload();
    void queue.reload();
    void alerts.reload();
    void metrics.reload();
  };
  usePolling(reloadAll, 30000);

  const evaluate = async () => {
    const r = await evalAct.run(() => api.post<Dict>("/api/alerts/evaluate"), "Alert evaluation completed");
    if (r) reloadAll();
  };
  const filter = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setQPage(1);
  };

  const c = overview.data?.counters ?? {};
  const rec = overview.data?.reconciliation ?? {};
  const visibleAlerts = alerts.data ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <h1>Operations</h1>
        <div className="toolbar">
          <span className="muted small">As of {fmtTime(overview.data?.as_of)}</span>
          <button className="btn-ghost" onClick={reloadAll}>
            Refresh
          </button>
          {can("alert.evaluate") && (
            <button onClick={() => void evaluate()} disabled={evalAct.busy}>
              Evaluate alerts now
            </button>
          )}
        </div>
      </div>
      <ErrorBox error={overview.error || queue.error || alerts.error || evalAct.error} />
      <Notice message={evalAct.message} />

      <div className="tiles" data-testid="counters">
        <Tile n={c.overdue} text="Overdue" tone="danger" />
        <Tile n={c.due_within_24h} text="Due within 24h" tone="warn" />
        <Tile n={c.unknown_or_unverified_dates} text="Unknown / unverified dates" tone="danger" />
        <Tile n={c.unassigned_at_risk} text="At risk with no owner" tone="danger" />
        <Tile n={c.uncertain_intake} text="Uncertain intake" tone="warn" />
        <Tile n={c.open_alerts} text="Open alerts" tone="warn" />
        <Tile n={c.open_duplicate_candidates} text="Duplicate candidates" />
        <Tile n={c.open_work_items} text="Open work items" />
      </div>
      {(rec.batches_in_progress > 0 || rec.batches_failed > 0 || rec.batches_unreconciled > 0) && (
        <div className={`alert ${rec.batches_failed || rec.batches_unreconciled ? "alert-error" : "alert-info"}`}
             data-testid="import-status">
          {rec.batches_in_progress > 0 && `${rec.batches_in_progress} batch(es) importing, ${rec.rows_pending_import} rows pending. `}
          {rec.batches_failed > 0 && `${rec.batches_failed} batch import(s) failed and need a retry. `}
          {rec.batches_unreconciled > 0 && `${rec.batches_unreconciled} completed batch(es) do not reconcile. `}
          <Link to="/intake">Open intake</Link>
        </div>
      )}

      <div className="grid-2">
        <Card title="Intake reconciliation (no silent loss)">
          <table className="compact">
            <tbody>
              <tr>
                <th>Batches</th>
                <td>{rec.batches ?? 0}</td>
              </tr>
              <tr>
                <th>Source rows received</th>
                <td>{rec.source_rows_received ?? 0}</td>
              </tr>
              <tr>
                <th>Accepted items</th>
                <td>{rec.accepted_items ?? 0}</td>
              </tr>
              <tr>
                <th>Exact source repeats (linked, not discarded)</th>
                <td>{rec.exact_source_repeats ?? 0}</td>
              </tr>
              <tr>
                <th>Quarantined (open: {rec.open_quarantine ?? 0}, recovered into intake: {rec.recovered_from_quarantine ?? 0})</th>
                <td>{rec.quarantined ?? 0}</td>
              </tr>
              <tr>
                <th>Accounted for</th>
                <td>
                  <strong>{rec.accounted_for ?? 0}</strong>{" "}
                  {rec.accounted_for === rec.source_rows_received ? (
                    <Badge value="reconciled" tone="ok" />
                  ) : rec.accounted_for + (rec.rows_pending_import ?? 0) === rec.source_rows_received ? (
                    <Badge value="import in progress" tone="info" />
                  ) : (
                    <Badge value="mismatch" tone="danger" />
                  )}
                </td>
              </tr>
              <tr>
                <th>Auto-excluded by system</th>
                <td>{rec.auto_excluded ?? 0}</td>
              </tr>
            </tbody>
          </table>
          <div className="small muted">
            Items by status:{" "}
            {Object.entries<number>(rec.items_by_status ?? {})
              .map(([k, v]) => `${label(k)} ${v}`)
              .join(" · ") || "none"}
          </div>
        </Card>
        <Card title="Pilot measurements">
          {metrics.data ? (
            <table className="compact">
              <tbody>
                <tr>
                  <th>Cases triaged within 24h of day zero</th>
                  <td>
                    {metrics.data.triage_24h.triaged_within_24h} / {metrics.data.triage_24h.cases_with_day_zero}
                  </td>
                </tr>
                <tr>
                  <th>Pending intake past internal target</th>
                  <td>{metrics.data.triage_24h.pending_items_past_internal_target}</td>
                </tr>
                <tr>
                  <th>Due clocks handed off on time (simulated)</th>
                  <td>
                    {metrics.data.simulated_handoff.on_time_simulated} / {metrics.data.simulated_handoff.eligible_due_clocks}
                    <div className="small muted">{metrics.data.simulated_handoff.label}</div>
                  </td>
                </tr>
                <tr>
                  <th>Overdue open clocks</th>
                  <td>{metrics.data.simulated_handoff.overdue_open}</td>
                </tr>
                <tr>
                  <th>Processor effort reduction</th>
                  <td>
                    <Badge value={metrics.data.processor_effort.status} tone="muted" />
                    <div className="small muted">{metrics.data.processor_effort.note}</div>
                  </td>
                </tr>
              </tbody>
            </table>
          ) : (
            <Empty>Loading…</Empty>
          )}
        </Card>
      </div>

      <Card
        title="Alerts"
        actions={
          <div className="segmented" data-testid="alert-views">
            {[
              ["mine", "For me"],
              ["escalated", "Escalated"],
              ["all", "All active"],
              ["resolved", "Resolved"],
            ].map(([k, t]) => (
              <button key={k} className={alertView === k ? "active" : ""} onClick={() => { setAlertView(k); setAPage(1); }}>
                {t}
              </button>
            ))}
          </div>
        }
      >
        {visibleAlerts.length === 0 ? (
          <Empty>{alertView === "mine" ? "No open alerts for you or your role." : "No alerts."}</Empty>
        ) : (
          <table data-testid="alerts-table">
            <thead>
              <tr>
                <th>Severity</th>
                <th>Status</th>
                <th>Alert</th>
                <th>Due</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {visibleAlerts.map((a) => (
                <AlertRow key={a.id} a={a} onDone={reloadAll} />
              ))}
            </tbody>
          </table>
        )}
        <Pager page={aPage} pageSize={ALERT_PAGE} total={alerts.total} onPage={setAPage} />
      </Card>

      <Card title="Prioritised work queue (risk first)">
        <div className="filters">
          <input className="search" placeholder="Search ref, source, stage, owner" value={qText}
                 onChange={(e) => filter(setQText)(e.target.value)} data-testid="queue-search" />
          <select value={risk} onChange={(e) => filter(setRisk)(e.target.value)} aria-label="Risk">
            <option value="">Any risk</option>
            <option value="overdue,due_24h,unknown">Overdue, due in 24h or unknown</option>
            <option value="overdue">Overdue</option>
            <option value="due_24h">Due within 24h</option>
            <option value="unknown">Unknown date</option>
            <option value="due_72h">Due within 72h</option>
          </select>
          <select value={kind} onChange={(e) => filter(setKind)(e.target.value)} aria-label="Work type">
            <option value="">All work</option>
            <option value="intake">Intake triage</option>
            <option value="case">Cases</option>
            <option value="quarantine">Quarantine</option>
          </select>
          <select value={owner} onChange={(e) => filter(setOwner)(e.target.value)} aria-label="Owner"
                  data-testid="queue-owner">
            <option value="">Any owner</option>
            <option value="me">My work</option>
            <option value="unassigned">Unassigned</option>
          </select>
          <label className="check">
            <input type="checkbox" checked={myRole} onChange={(e) => filter(setMyRole)(e.target.checked)} /> needs my
            role
          </label>
        </div>
        <ErrorBox error={queue.error} />
        {(queue.data ?? []).length === 0 ? (
          <Empty>No open work in this view.</Empty>
        ) : (
          <table data-testid="work-queue">
            <thead>
              <tr>
                <th>Risk</th>
                <th>Ref</th>
                <th>Stage</th>
                <th>Company receipt</th>
                <th>Due</th>
                <th>Next action</th>
                <th>Owner</th>
              </tr>
            </thead>
            <tbody>
              {(queue.data ?? []).map((r) => (
                <tr key={`${r.kind}-${r.id}`} className={r.urgent ? "row-urgent" : ""}>
                  <td>
                    <Badge value={r.risk} />
                  </td>
                  <td>
                    {refLink(r)}
                    <div className="small muted">
                      {r.kind}
                      {r.channel ? ` · ${label(r.channel)} · ${r.language}` : ""}
                      {r.source_id ? ` · ${r.source_id}` : ""}
                    </div>
                  </td>
                  <td>
                    <Badge value={r.stage} />
                  </td>
                  <td>
                    {r.receipt ? (String(r.receipt).length > 10 ? fmtTime(r.receipt) : r.receipt) : "—"}
                    <div className="small muted">{label(r.receipt_status)}</div>
                  </td>
                  <td>
                    {fmtTime(r.due_at)}
                    <div className="small muted">
                      {relative(r.due_at)} {r.due_kind}
                    </div>
                  </td>
                  <td>
                    {r.next_action}
                    <div className="small muted">needs {label(r.action_role)}</div>
                  </td>
                  <td>
                    <AssignControl kind={r.kind} id={r.id} assigneeId={r.assignee_id} assignee={r.owner}
                                   onDone={reloadAll} compact />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Pager page={qPage} pageSize={QUEUE_PAGE} total={queue.total} onPage={setQPage} testId="queue-pager" />
      </Card>
    </div>
  );
}

function Tile({ n, text, tone }: { n: number | undefined; text: string; tone?: string }) {
  return (
    <div className={`tile ${n && tone ? `tile-${tone}` : ""}`}>
      <div className="tile-n">{n ?? 0}</div>
      <div className="tile-t">{text}</div>
    </div>
  );
}
