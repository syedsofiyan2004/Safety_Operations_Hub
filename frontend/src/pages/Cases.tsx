import { useState } from "react";
import { Link } from "react-router-dom";
import type { Dict } from "../api";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, fmtTime, label, relative } from "../components";
import { useResource } from "../hooks";

const STATUSES = ["all", "open", "verified", "assessed", "released", "import_accepted"];

export default function Cases() {
  const { me } = useAuth();
  const [status, setStatus] = useState(me?.role === "medical_reviewer" ? "verified" : "all");
  const cases = useResource<Dict[]>("/api/cases");
  const rows = (cases.data ?? []).filter((c) => status === "all" || c.status === status);

  return (
    <div className="page">
      <div className="page-head">
        <h1>Cases & medical review</h1>
        <button className="btn-ghost" onClick={() => void cases.reload()}>
          Refresh
        </button>
      </div>
      <ErrorBox error={cases.error} />
      <Card
        title={status === "verified" ? "Verified cases awaiting medical assessment" : "Cases"}
        actions={
          <div className="segmented">
            {STATUSES.map((s) => (
              <button key={s} className={status === s ? "active" : ""} onClick={() => setStatus(s)}>
                {label(s)}
              </button>
            ))}
          </div>
        }
      >
        {rows.length === 0 ? (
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
                        <div className="small">
                          {c.initial_clock.due_at
                            ? `${fmtTime(c.initial_clock.due_at)} (${relative(c.initial_clock.due_at)})`
                            : "no due date"}
                        </div>
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
