import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, Notice, ResourceFeedback, SignatureFields, fmtTime, label } from "../components";
import { useAction, usePolling, useResource } from "../hooks";

function ExportRow({ e, onDone }: { e: Dict; onDone: () => void }) {
  const { can } = useAuth();
  const [password, setPassword] = useState("");
  const [xml, setXml] = useState<string | null>(null);
  const [releasing, setReleasing] = useState(false);
  const act = useAction();
  const attempts: Dict[] = e.attempts ?? [];
  const last = attempts[attempts.length - 1];
  const stale = e.case_revision !== e.case_current_revision;
  const scheduled = last?.status === "queued" && last.not_before && new Date(last.not_before).getTime() > Date.now();
  const canSubmit =
    e.status === "released" &&
    !stale &&
    can("import.submit") &&
    (!last || ["rejected", "error", "cancelled"].includes(last.status) || scheduled);

  const showXml = async () => {
    if (xml !== null) return setXml(null);
    const result = await act.run(async () => {
      const response = await fetch(`/api/gateway/exports/${e.id}/xml`, { credentials: "same-origin" });
      if (!response.ok) throw new Error(`Unable to load XML (${response.status}). Refresh and try again.`);
      return response.text();
    });
    if (result !== undefined) setXml(result);
  };

  return (
    <div className="export" data-testid={`export-${e.export_ref}`}>
      <div className="export-head">
        <strong>{e.export_ref}</strong> <Badge value={e.status} /> <Badge value={e.validation_status} />
        <span className="small muted">
          case <Link to={`/cases/${e.case_id}`}>{e.case_ref}</Link> rev {e.case_revision} · sha256{" "}
          <code>{e.sha256.slice(0, 12)}…</code> · {fmtTime(e.created_at)}
        </span>
        {stale && <Badge value="case changed since export" tone="warn" />}
      </div>
      {(e.validation_errors ?? []).length > 0 && (
        <ul className="notes danger-text">
          {e.validation_errors.map((v: string, i: number) => (
            <li key={i}>{v}</li>
          ))}
        </ul>
      )}
      <div className="toolbar">
        <button className="btn-ghost" onClick={() => void showXml()}>
          {xml === null ? "View XML" : "Hide XML"}
        </button>
        {e.status === "validated" && can("export.release") && !stale && (
          <button className="btn-ghost" onClick={() => setReleasing(!releasing)}>
            {releasing ? "Cancel release" : "Release…"}
          </button>
        )}
        {canSubmit && (
          <button
            disabled={act.busy}
            data-testid="submit-import"
            onClick={async () => {
              const r = await act.run(
                () => api.post(`/api/gateway/exports/${e.id}/submit`),
                scheduled ? "Automatic retry brought forward." : last ? "Retry queued for the simulator." : "Submission queued for the simulator.",
              );
              if (r) onDone();
            }}
          >
            {scheduled ? "Retry now" : last ? "Retry simulated import" : "Submit to simulator"}
          </button>
        )}
      </div>
      {releasing && (
        <form
          className="stack"
          onSubmit={async (ev) => {
            ev.preventDefault();
            const r = await act.run(() => api.post(`/api/gateway/exports/${e.id}/release`, { password }));
            setPassword("");
            if (r) {
              setReleasing(false);
              onDone();
            }
          }}
        >
          <SignatureFields meaning="export_release" password={password} setPassword={setPassword} />
          <button type="submit" disabled={act.busy}>
            Sign release
          </button>
        </form>
      )}
      <ErrorBox error={act.error} />
      <Notice message={act.message} />
      {attempts.length > 0 && (
        <table className="compact small">
          <thead>
            <tr>
              <th>Attempt</th>
              <th>Status</th>
              <th>Requested</th>
              <th>Sent / completed</th>
              <th>Simulator response</th>
            </tr>
          </thead>
          <tbody>
            {attempts.map((a) => (
              <tr key={a.id}>
                <td>
                  #{a.attempt_no}
                  {a.auto_retry && <div className="muted">automatic retry</div>}
                </td>
                <td>
                  <Badge value={a.status} />
                  {a.status === "queued" && a.not_before && (
                    <div className="muted">not before {fmtTime(a.not_before)}</div>
                  )}
                </td>
                <td>{fmtTime(a.requested_at)}</td>
                <td>
                  {a.sent_at ? fmtTime(a.sent_at) : "—"}
                  <div className="muted">{fmtTime(a.completed_at)}</div>
                </td>
                <td>
                  {a.simulator_ack_id && (
                    <div>
                      ACK <code>{a.simulator_ack_id}</code>
                      {a.simulator_response?.replayed && <span className="muted"> (replayed for same delivery)</span>}
                    </div>
                  )}
                  {a.status === "accepted" && a.payload_sha256 && a.simulator_response?.payload_sha256 === a.payload_sha256 && (
                    <div className="ok-text" data-testid="payload-verified">
                      Payload hash confirmed by simulator <code>{a.payload_sha256.slice(0, 12)}…</code>
                    </div>
                  )}
                  {(a.simulator_response?.errors ?? []).map((er: string, i: number) => (
                    <div key={i} className="danger-text">
                      {er}
                    </div>
                  ))}
                  {a.simulator_response?.error && <div className="danger-text">{a.simulator_response.error}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {xml !== null && <pre className="raw xml">{xml}</pre>}
    </div>
  );
}

export default function Gateway() {
  const { can } = useAuth();
  const [params] = useSearchParams();
  const caseId = params.get("case");
  const exportId = params.get("export");
  const exports = useResource<Dict>("/api/gateway/exports");
  const scoped = !!caseId || !!exportId;
  const sim = useResource<Dict>(scoped ? null : "/api/gateway/simulator");
  const ctl = useAction();
  const reload = () => {
    void exports.reload();
    void sim.reload();
  };
  const shown = ((exports.data?.exports ?? []) as Dict[]).filter(e => (!caseId || String(e.case_id) === caseId) && (!exportId || String(e.id) === exportId));
  const inFlight = ((exports.data?.exports ?? []) as Dict[]).some((e) =>
    (e.attempts ?? []).some((a: Dict) => a.status === "sending" || a.status === "queued"),
  );
  usePolling(reload, 3000, inFlight);
  return (
    <div className="page">
      <div className="page-head">
        <h1>SafetyOne gateway (simulator)</h1>
        <button className="btn-ghost" onClick={reload}>
          Refresh
        </button>
      </div>
      <div className="alert alert-muted">
        Contract <strong>{exports.data?.contract ?? "SOH-ICSR-DEMO-1.0"}</strong> is a local demonstrator schema. ICH
        E2B(R3) validation: <strong>{label(exports.data?.e2b_r3_validation ?? "not_performed")}</strong>. The target is a
        local SafetyOne import simulator — not a live safety database and not a regulatory submission.
      </div>
      {caseId && <div className="alert alert-info" data-testid="gateway-case-context">
        <strong>Case-specific gateway {shown[0]?.case_ref ?? `#${caseId}`}</strong>{" · "}
        <Link to={`/cases/${encodeURIComponent(caseId)}`}>Return to case</Link>{" · "}
        {exportId && <><Link to={`/gateway?case=${encodeURIComponent(caseId)}`}>All exports for this case</Link>{" · "}</>}
        <Link to="/gateway">All cases</Link>
      </div>}
      <Card title={caseId ? "Matching case exports" : "Exports"}>
        {exports.error || !exports.data ? <ResourceFeedback error={exports.error} retry={() => void exports.reload()} /> : shown.length === 0 ? (
          <Empty>{caseId ? "No matching exports for this case and selection." : "No exports yet. Generate one from an assessed case."}</Empty>
        ) : (
          shown.map((e) => <ExportRow key={e.id} e={e} onDone={reload} />)
        )}
      </Card>
      {scoped ? <p className="small muted" data-testid="scoped-simulator-note">Only matching export attempts and ACKs are shown above. <Link to="/gateway">Open the all-cases gateway</Link> for global simulator activity and controls.</p> : <Card
        title="Simulator status"
        actions={
          can("simulator.control") &&
          !sim.error && sim.data?.reachable && (
            <div className="segmented" data-testid="sim-control">
              {["normal", "reject_next", "error_next"].map((m) => (
                <button
                  key={m}
                  className={sim.data?.control?.mode === m ? "active" : ""}
                  disabled={ctl.busy}
                  onClick={async () => {
                    const r = await ctl.run(() => api.put("/api/gateway/simulator/control", { mode: m }));
                    if (r) void sim.reload();
                  }}
                >
                  {label(m)}
                </button>
              ))}
            </div>
          )
        }
      >
        <ErrorBox error={ctl.error} />
        {sim.error || !sim.data ? (
          <ResourceFeedback error={sim.error} retry={() => void sim.reload()} message="Loading simulator status…" />
        ) : !sim.data.reachable ? (
          <div className="alert alert-error">Simulator unreachable.</div>
        ) : (
          <>
            <p className="small">
              Fault injection mode: <Badge value={sim.data.control?.mode} tone="neutral" /> (testing aid; affects the next
              import only)
            </p>
            {(sim.data.imports ?? []).length === 0 ? (
              <Empty>No imports received.</Empty>
            ) : (
              <table className="compact small">
                <thead>
                  <tr>
                    <th>Received</th>
                    <th>Message</th>
                    <th>Status</th>
                    <th>ACK</th>
                    <th>Errors</th>
                  </tr>
                </thead>
                <tbody>
                  {(sim.data.imports as Dict[]).map((i) => (
                    <tr key={i.id}>
                      <td>{fmtTime(i.received_at)}</td>
                      <td>{i.message_id}</td>
                      <td>
                        <Badge value={i.status} />
                      </td>
                      <td>{i.ack_id ?? "—"}</td>
                      <td>{(i.errors ?? []).join("; ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </Card>}
    </div>
  );
}
