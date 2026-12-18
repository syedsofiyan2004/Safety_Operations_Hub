import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, fmtTime, label } from "../components";
import { useAction, useResource } from "../hooks";

function Side({ i }: { i: Dict }) {
  return (
    <div className="dup-side">
      <div>
        <Link to={`/intake/items/${i.id}`}>{i.item_ref}</Link> <Badge value={i.status} />
        <div className="small muted">
          {i.source_id} · {label(i.channel)} · {i.language} ·{" "}
          {i.company_received_at ? fmtTime(i.company_received_at) : label(i.receipt_status)}
        </div>
        {i.case && (
          <div className="small">
            in case <Link to={`/cases/${i.case.id}`}>{i.case.case_ref}</Link>
          </div>
        )}
      </div>
      <pre className="evidence small">{i.narrative}</pre>
    </div>
  );
}

function Candidate({ c, onDone }: { c: Dict; onDone: () => void }) {
  const { can } = useAuth();
  const [decision, setDecision] = useState("confirmed_same_case");
  const [reason, setReason] = useState("");
  const act = useAction();
  const decided = ["confirmed_same_case", "rejected"].includes(c.status);
  const decide = async () => {
    const r = await act.run(() => api.post(`/api/duplicates/${c.id}/decide`, { decision, reason }));
    if (r) onDone();
  };
  return (
    <div className="dup" data-testid={`dup-${c.id}`}>
      <div className="dup-head">
        <strong>Score {c.score.toFixed(2)}</strong> <Badge value={c.status} />
        <span className="small muted">
          {c.algorithm_version} · {(c.features?.signals ?? []).join(" · ")}
        </span>
      </div>
      <div className="dup-pair">
        <Side i={c.left} />
        <Side i={c.right} />
      </div>
      {decided || c.status === "deferred" ? (
        <div className="small muted">
          Decision: {label(c.status)} at {fmtTime(c.decided_at)} — {c.reason}
        </div>
      ) : null}
      {!decided && can("duplicate.decide") && (
        <div className="row-form">
          <select aria-label="Duplicate decision" value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="confirmed_same_case">Same case</option>
            <option value="rejected">Not the same case</option>
            <option value="deferred">Defer</option>
          </select>
          <input aria-label="Duplicate decision reason" placeholder="Reason (at least 10 characters)" value={reason} onChange={(e) => setReason(e.target.value)} />
          <button disabled={act.busy || reason.trim().length < 10} onClick={() => void decide()}>
            Record decision
          </button>
        </div>
      )}
      {decision === "confirmed_same_case" && !decided && (
        <div className="small muted">
          Confirming records the human decision only. Link the newer source to the case from its triage page; nothing is
          merged, deleted or closed automatically and no clock is reset.
        </div>
      )}
      <ErrorBox error={act.error} />
    </div>
  );
}

export default function Duplicates() {
  const [status, setStatus] = useState("open");
  const res = useResource<Dict>(status === "all" ? "/api/duplicates" : `/api/duplicates?status=${status}`);
  return (
    <div className="page">
      <div className="page-head">
        <h1>Duplicate candidates</h1>
        <button className="btn-ghost" onClick={() => void res.reload()}>
          Refresh
        </button>
      </div>
      <p className="muted small">
        Local, explainable ranking ({res.data?.algorithm_version}, threshold {res.data?.threshold}). No external model
        is used. Every candidate requires a human decision.
      </p>
      <ErrorBox error={res.error} />
      <Card
        actions={
          <div className="segmented">
            {["open", "deferred", "confirmed_same_case", "rejected", "all"].map((s) => (
              <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)}>
                {label(s)}
              </button>
            ))}
          </div>
        }
      >
        {!res.data ? <Empty>{res.error ? "Records could not be loaded. Use Refresh to retry." : "Loading records…"}</Empty> : (res.data.candidates ?? []).length === 0 ? (
          <Empty>No candidates in this view.</Empty>
        ) : (
          (res.data?.candidates as Dict[]).map((c) => <Candidate key={c.id} c={c} onDone={() => void res.reload()} />)
        )}
      </Card>
    </div>
  );
}
