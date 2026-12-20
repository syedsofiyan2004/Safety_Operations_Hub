import { useState } from "react";
import { Link } from "react-router-dom";
import { withParams, type Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, Pager, ResourceFeedback, fmtTime, label, relative } from "../components";
import { usePaged } from "../hooks";

const STATUSES = ["all", "open", "verified", "assessed", "released", "import_accepted"];
const PAGE = 25;

export default function Cases() {
  const { me } = useAuth();
  const [status, setStatus] = useState(me?.role === "medical_reviewer" ? "verified" : "all");
  const [q, setQ] = useState("");
  const [owner, setOwner] = useState("");
  const [page, setPage] = useState(1);
  const cases = usePaged<Dict>(withParams("/api/cases", {
    status: status === "all" ? null : status, q, assignee: owner, page, page_size: PAGE,
  }));
  const rows = cases.data ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <h1>Cases & medical review</h1>
        <button className="btn-ghost" onClick={() => void cases.reload()}>
          Refresh
        </button>
      </div>
      <Card
        title={status === "verified" ? "Verified cases awaiting medical assessment" : "Cases"}
        actions={
          <div className="segmented">
            {STATUSES.map((s) => (
              <button key={s} className={status === s ? "active" : ""} onClick={() => { setStatus(s); setPage(1); }}>
                {label(s)}
              </button>
            ))}
          </div>
        }
      >
        <div className="filters">
          <input className="search" aria-label="Search cases" placeholder="Search case ref, product, patient or event" value={q}
                 onChange={(e) => { setQ(e.target.value); setPage(1); }} data-testid="cases-search" />
          <select value={owner} onChange={(e) => { setOwner(e.target.value); setPage(1); }} aria-label="Owner">
            <option value="">Any owner</option>
            <option value="me">Assigned to me</option>
            <option value="unassigned">Unassigned</option>
          </select>
        </div>
        {cases.error || !cases.data ? (<ResourceFeedback error={cases.error} retry={() => void cases.reload()} message="Loading cases…" />) : rows.length === 0 ? (
          <Empty>No cases in this view.</Empty>
        ) : (
          <table data-testid="cases-table">
            <thead>
              <tr>
                <th>Case</th>
                <th>Status</th>
                <th>Product / patient</th>
                <th>Events</th>
                <th>Sources</th>
                <th>Initial clock</th>
                <th>Next due (any open clock)</th>
                <th>Owner</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id}>
                  <td>
                    <Link to={`/cases/${c.id}`}>{c.case_ref}</Link>
                    <div className="small muted">revision {c.current_revision}</div>
                  </td>
                  <td>
                    <Badge value={c.status} />
                  </td>
                  <td>
                    {c.fields?.suspect_product ?? "—"}
                    <div className="small muted">{c.fields?.patient_token ?? "—"}</div>
                  </td>
                  <td className="small">{(c.fields?.event_terms ?? []).join(", ") || "—"}</td>
                  <td>{c.sources}</td>
                  <td>
                    {c.initial_clock ? (
                      <>
                        <Badge value={c.initial_clock.status} />
                        {c.initial_clock.completed_at && <Badge value="completed" />}
                        <div className="small">
                          {c.initial_clock.due_at
                            ? `${c.initial_clock.completed_at ? "Historical due: " : ""}${fmtTime(c.initial_clock.due_at)}${c.initial_clock.completed_at ? "" : ` (${relative(c.initial_clock.due_at)})`}`
                            : "no due date"}
                        </div>
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="small">
                    {c.next_due_at ? `${fmtTime(c.next_due_at)} (${relative(c.next_due_at)})` : "—"}
                    <div className="muted">{c.open_clocks} open clock(s)</div>
                  </td>
                  <td className="small">{c.assignee ?? <span className="muted">Unassigned</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {cases.data && !cases.error && <Pager page={page} pageSize={PAGE} total={cases.total} onPage={setPage} />}
      </Card>
    </div>
  );
}
