import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api, withParams, type Dict } from "../api";
import { AssignControl } from "../Assign";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, Notice, Pager, ResourceFeedback, fmtTime, label, relative } from "../components";
import { useAction, usePaged, usePolling, useResource } from "../hooks";
import { StartNextTimedTask } from "./ItemWorkbench";

const pct = (v: number | null | undefined) => (v == null ? "" : `${Math.round(v * 1000) / 10}%`);
const hrs = (v: number | null | undefined) => (v == null ? "n/a" : `${v} h`);
const secs = (v: number | null | undefined) => (v == null ? "n/a" : `${v} s`);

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
            <input aria-label="Acknowledgement note" placeholder="Acknowledgement note" value={note} onChange={(e) => setNote(e.target.value)} />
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

const QUEUE_PAGE = 10;
const ALERT_PAGE = 10;

export default function Operations() {
  const { can, me } = useAuth();
  const location = useLocation();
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
  useEffect(() => {
    if (new URLSearchParams(location.search).get("alerts") === "mine") {
      setAlertView("mine");
      setAPage(1);
    }

  }, [location.key, location.search, location.hash]);
  const alerts = usePaged<Dict>(withParams("/api/alerts", {
    status: alertView === "resolved" ? "resolved" : "active",
    mine: alertView === "mine",
    escalated: alertView === "escalated" ? true : null,
    page: aPage,
    page_size: ALERT_PAGE,
  }));

  const scrolledFor = useRef<string | null>(null);
  useEffect(() => {
    if (location.hash !== "#operations-alerts" || scrolledFor.current === location.key ||
        overview.loading || queue.loading || alerts.loading) return;
    scrolledFor.current = location.key;
    requestAnimationFrame(() => document.getElementById("operations-alerts")?.scrollIntoView());
  }, [location.key, location.hash, overview.loading, queue.loading, alerts.loading]);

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

  const overviewReady = !!overview.data && !overview.error;
  const c = overviewReady ? overview.data?.counters ?? {} : {};
  const rec = overviewReady ? overview.data?.reconciliation ?? {} : {};
  const visibleAlerts = alerts.data ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <h1>Operations</h1>
        <div className="toolbar">
          <span className="muted small">{overview.error ? "Overview unavailable" : overview.data ? `As of ${fmtTime(overview.data.as_of)}${overview.loading ? " · refreshing…" : ""}` : "Loading overview…"}</span>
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
      <ErrorBox error={evalAct.error} />
      <Notice message={evalAct.message} />

      <div className="priority-links" aria-label="Work priorities">
        <button onClick={() => { setRisk("overdue,due_24h,unknown"); setQPage(1); document.getElementById("priority-queue")?.scrollIntoView({ behavior: "smooth" }); }}>Review deadline risks</button>
        <Link to="/intake">Triage incoming reports</Link><a href="#operations-alerts">Review alerts</a><Link to="/gateway">Review SafetyOne handoffs</Link>
      </div>
      <div className="tiles" data-testid="counters" aria-busy={overview.loading}>
        <Tile n={c.overdue} text="Overdue" tone="danger" />
        <Tile n={c.due_within_24h} text="Due within 24h" tone="warn" />
        <Tile n={c.unknown_or_unverified_dates} text="Unknown / unverified dates" tone="danger" />
        <Tile n={c.unassigned_at_risk} text="At risk with no owner" tone="danger" />
        <Tile n={c.uncertain_intake} text="Uncertain intake" tone="warn" />
        <Tile n={c.open_alerts} text="Open alerts" tone="warn" />
        <Tile n={c.open_duplicate_candidates} text="Duplicate candidates" />
        <Tile n={c.open_work_items} text="Open work items" />
      </div>
      {!overviewReady && <ResourceFeedback error={overview.error} retry={() => void overview.reload()} message="Loading risk and workload counts…" />}
      {(rec.batches_in_progress > 0 || rec.batches_failed > 0 || rec.batches_unreconciled > 0) && (
        <div className={`alert ${rec.batches_failed || rec.batches_unreconciled ? "alert-error" : "alert-info"}`}
             data-testid="import-status">
          {rec.batches_in_progress > 0 && `${rec.batches_in_progress} batch(es) importing, ${rec.rows_pending_import} rows pending. `}
          {rec.batches_failed > 0 && `${rec.batches_failed} batch import(s) failed and need a retry. `}
          {rec.batches_unreconciled > 0 && `${rec.batches_unreconciled} completed batch(es) do not reconcile. `}
          <Link to="/intake">Open intake</Link>
        </div>
      )}

      <div id="priority-queue" />
      <Card title="Prioritised work queue (risk first)" className="queue-card">
        <div className="filters">
          <input className="search" aria-label="Search work queue" placeholder="Search ref, source, stage, owner" value={qText}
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
        {queue.error || !queue.data ? (<ResourceFeedback error={queue.error} retry={() => void queue.reload()} />) : (queue.data ?? []).length === 0 ? (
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
        {queue.data && !queue.error && <Pager page={qPage} pageSize={QUEUE_PAGE} total={queue.total} onPage={setQPage} testId="queue-pager" />}
      </Card>
      <Card
        title={<span id="operations-alerts">Alerts</span>}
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
        {alerts.error || !alerts.data ? <ResourceFeedback error={alerts.error} retry={() => void alerts.reload()} message="Loading alerts…" /> : visibleAlerts.length === 0 ? (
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
        {alerts.data && !alerts.error && <Pager page={aPage} pageSize={ALERT_PAGE} total={alerts.total} onPage={setAPage} />}
      </Card>
      <div className="grid-2">
        <Card title="Intake reconciliation (no silent loss)">
          {!overviewReady ? <ResourceFeedback error={overview.error} retry={() => void overview.reload()} message="Loading reconciliation…" /> : <>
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
          </>}
        </Card>
        <Card title="Pilot measurements (measured from live records)" actions={<StartNextTimedTask />}>
          {metrics.data && !metrics.error ? (
            <table className="compact" data-testid="metrics">
              <tbody>
                <tr>
                  <th>Cases triaged within 24h of day zero</th>
                  <td>
                    {metrics.data.triage_24h.triaged_within_24h} / {metrics.data.triage_24h.cases_with_day_zero}{" "}
                    {pct(metrics.data.triage_24h.rate_within_24h)}
                    <div className="small muted">
                      not measurable: {metrics.data.triage_24h.excluded_day_zero_date_only} date-only,{" "}
                      {metrics.data.triage_24h.excluded_day_zero_unknown} unknown day zero;{" "}
                      {metrics.data.triage_24h.awaiting_triage} awaiting triage
                    </div>
                  </td>
                </tr>
                <tr>
                  <th>Items triaged within 24h of receipt</th>
                  <td>
                    {metrics.data.triage_24h.items.within_24h} / {metrics.data.triage_24h.items.measured}{" "}
                    {pct(metrics.data.triage_24h.items.rate_within_24h)}
                    <div className="small muted">
                      median {hrs(metrics.data.triage_24h.items.median_hours)}, p90 {hrs(metrics.data.triage_24h.items.p90_hours)};
                      excluded {metrics.data.triage_24h.items.excluded_date_only} date-only,{" "}
                      {metrics.data.triage_24h.items.excluded_unknown_receipt} unknown receipt
                    </div>
                  </td>
                </tr>
                <tr>
                  <th>Pending intake past internal target</th>
                  <td>{metrics.data.triage_24h.pending_items_past_internal_target}</td>
                </tr>
                <tr>
                  <th>Company receipt → Safety handover</th>
                  <td>
                    median {hrs(metrics.data.handover_delay.median_hours)}, p90 {hrs(metrics.data.handover_delay.p90_hours)} (n=
                    {metrics.data.handover_delay.measured_items}); &gt;24h: {metrics.data.handover_delay.over_24h}, &gt;72h:{" "}
                    {metrics.data.handover_delay.over_72h}
                    <div className="small muted">
                      {Object.entries<Dict>(metrics.data.handover_delay.by_channel ?? {})
                        .map(([ch, v]) => `${label(ch)} ${hrs(v.median_hours)} (n=${v.n})`)
                        .join(" · ")}
                      {metrics.data.handover_delay.inconsistent_handover_before_receipt > 0 &&
                        ` · ${metrics.data.handover_delay.inconsistent_handover_before_receipt} inconsistent (handover before receipt)`}
                    </div>
                  </td>
                </tr>
                <tr>
                  <th>Duplicate candidates confirmed by humans</th>
                  <td>
                    {metrics.data.duplicate_decisions.confirmed} confirmed / {metrics.data.duplicate_decisions.rejected} rejected{" "}
                    {pct(metrics.data.duplicate_decisions.candidate_precision)}
                    <div className="small muted">{metrics.data.duplicate_decisions.undecided} undecided; recall is not measurable on live data</div>
                  </td>
                </tr>
                <tr>
                  <th>Auto-excluded by system (measured)</th>
                  <td>{metrics.data.auto_excluded}</td>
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
                  <th>Processor effort reduction (manual vs assisted)</th>
                  <td data-testid="effort-kpi">
                    <Badge
                      value={metrics.data.processor_effort.status}
                      tone={metrics.data.processor_effort.status === "measured" ? "ok" : "muted"}
                    />{" "}
                    {metrics.data.processor_effort.effort_reduction != null &&
                      `${pct(metrics.data.processor_effort.effort_reduction)} (95% CI ${metrics.data.processor_effort.effort_reduction_ci95
                        .map((x: number) => pct(x))
                        .join(" to ")})`}
                    <div className="small muted">
                      manual: {metrics.data.processor_effort.arms.manual.completed} sessions, median{" "}
                      {secs(metrics.data.processor_effort.arms.manual.median_wall_seconds)} · assisted:{" "}
                      {metrics.data.processor_effort.arms.assisted.completed} sessions, median{" "}
                      {secs(metrics.data.processor_effort.arms.assisted.median_wall_seconds)}
                    </div>
                    <div className="small muted">{metrics.data.processor_effort.note}</div>
                  </td>
                </tr>
              </tbody>
            </table>
          ) : (
            <ResourceFeedback error={metrics.error} retry={() => void metrics.reload()} message="Loading pilot measurements…" />
          )}
        </Card>
      </div>




    </div>
  );
}

function Tile({ n, text, tone }: { n: number | undefined; text: string; tone?: string }) {
  return (
    <div className={`tile ${n && tone ? `tile-${tone}` : ""}`}>
      <div className="tile-n" aria-label={n == null ? "Count unavailable" : undefined}>{n ?? "—"}</div>
      <div className="tile-t">{text}</div>
    </div>
  );
}
