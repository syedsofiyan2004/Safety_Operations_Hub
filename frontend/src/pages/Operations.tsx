import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, Notice, fmtTime, label, relative } from "../components";
import { useAction, useResource } from "../hooks";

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
          {label(a.kind)} · owner: {label(a.responsible_role)}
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

export default function Operations() {
  const { can } = useAuth();
  const overview = useResource<Dict>("/api/ops/overview");
  const queue = useResource<Dict[]>("/api/ops/queue");
  const alerts = useResource<Dict[]>("/api/alerts");
  const metrics = useResource<Dict>("/api/ops/metrics");
  const evalAct = useAction();
  const [showResolved, setShowResolved] = useState(false);

  const reloadAll = () => {
    void overview.reload();
    void queue.reload();
    void alerts.reload();
    void metrics.reload();
  };

  const evaluate = async () => {
    const r = await evalAct.run(() => api.post<Dict>("/api/alerts/evaluate"), "Alert evaluation completed");
    if (r) reloadAll();
  };

  const c = overview.data?.counters ?? {};
  const rec = overview.data?.reconciliation ?? {};
  const [showAll, setShowAll] = useState(false);
  const filteredAlerts = (alerts.data ?? []).filter((a) => showResolved || a.status !== "resolved");
  const visibleAlerts = showAll ? filteredAlerts : filteredAlerts.slice(0, 10);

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
        <Tile n={c.uncertain_intake} text="Uncertain intake" tone="warn" />
        <Tile n={c.open_alerts} text="Open alerts" tone="warn" />
        <Tile n={c.open_duplicate_candidates} text="Duplicate candidates" />
        <Tile n={c.open_work_items} text="Open work items" />
      </div>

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
                <th>Quarantined (open: {rec.open_quarantine ?? 0})</th>
                <td>{rec.quarantined ?? 0}</td>
              </tr>
              <tr>
                <th>Accounted for</th>
                <td>
                  <strong>{rec.accounted_for ?? 0}</strong>{" "}
                  {rec.accounted_for === rec.source_rows_received ? (
                    <Badge value="reconciled" tone="ok" />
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
          <label className="check">
            <input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} /> show
            resolved
          </label>
        }
      >
        {visibleAlerts.length === 0 ? (
          <Empty>No alerts.</Empty>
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
        {filteredAlerts.length > 10 && (
          <button className="btn-ghost" onClick={() => setShowAll(!showAll)}>
            {showAll ? "Show top 10" : `Show all ${filteredAlerts.length} alerts`}
          </button>
        )}
      </Card>

      <Card title="Prioritised work queue (risk first)">
        {(queue.data ?? []).length === 0 ? (
          <Empty>No open work.</Empty>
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
                  <td>{r.next_action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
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
