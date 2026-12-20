import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Dict } from "../api";
import { AssignControl } from "../Assign";
import { EvidencePackButton } from "../EvidencePack";
import { useAuth } from "../auth";
import { Badge, Card, Empty, ErrorBox, KV, Notice, ResourceFeedback, SignatureFields, fmtDate, fmtTime, label, relative } from "../components";
import { useAction, useResource } from "../hooks";
import {
  AuditList,
  CRITERIA,
  CriteriaEditor,
  FieldsEditor,
  fieldsFrom,
  fieldsPayload,
  type CriteriaState,
  type FieldsState,
} from "./ItemWorkbench";

const SERIOUSNESS = [
  "death",
  "life_threatening",
  "hospitalisation",
  "disability",
  "congenital_anomaly",
  "other_medically_important",
];

function assessmentBasis(b: Dict): string {
  const rev = b.assessment_revision ? ` (revision ${b.assessment_revision})` : "";
  switch (b.assessment_source) {
    case "initial_segment":
      return `assessment of the initial report${rev}`;
    case "first_assessment":
      return `first assessment made on this case${rev}`;
    case "followup_segment":
      return `assessment made after this follow-up${rev}`;
    case "decision_snapshot":
      return "assessment recorded with the follow-up decision";
    case "none":
      return "not yet assessed (conservative provisional exposure)";
    default:
      return "—";
  }
}

function ClockCard({ clk }: { clk: Dict }) {
  const b = clk.basis ?? {};
  return (
    <div className={`clock clock-${clk.status}`} data-testid={`clock-${clk.clock_type}`}>
      <div className="clock-head">
        <strong>{clk.clock_type === "initial" ? "Initial report clock" : "Follow-up clock"}</strong>{" "}
        <Badge value={clk.status} />
        {clk.completed_at && <Badge value="completed" />}
      </div>
      <KV
        rows={[
          ["Day zero (company receipt)", clk.day_zero_at ? fmtTime(clk.day_zero_at) : fmtDate(clk.day_zero_local_date)],
          ["Day zero calendar date (pilot TZ)", fmtDate(clk.day_zero_local_date)],
          ["Due date", fmtDate(clk.due_date)],
          [
            clk.completed_at ? "Historical due time" : "Due by",
            clk.due_at ? `end of ${clk.due_date} (Europe/Zurich) = ${fmtTime(clk.due_at)}${clk.completed_at ? "" : ` (${relative(clk.due_at)})`}` : "—",
          ],
          ["Rule version", clk.rule_version],
          ["Governing medical assessment", assessmentBasis(b)],
          ["Computed on case revision", clk.case_revision],
          ["Completion", clk.completed_at ? `${fmtTime(clk.completed_at)} · ${label(clk.completion_basis)}` : "open"],
        ]}
      />
      {b.criteria_first_receipt && (
        <table className="compact small">
          <thead>
            <tr>
              <th>Criterion</th>
              <th>First established by</th>
              <th>Company receipt</th>
            </tr>
          </thead>
          <tbody>
            {CRITERIA.map((c) => {
              const p = b.criteria_first_receipt[c];
              return (
                <tr key={c} className={b.completing_item && p?.item_ref === b.completing_item ? "row-hl" : ""}>
                  <td>{label(c)}</td>
                  <td>{p?.item_ref ?? <span className="danger-text">missing</span>}</td>
                  <td>{p ? (p.instant ? fmtTime(p.instant) : `${p.local_date} (date only)`) : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {b.followup_item && <div className="small">Follow-up source: {b.followup_item} ({label(b.receipt_kind)})</div>}
      {(b.unknown_receipt ?? []).length > 0 && (
        <div className="small danger-text">
          Unknown receipt on: {b.unknown_receipt.map((u: Dict) => `${label(u.criterion)} (${u.items.join(", ")})`).join("; ")}
        </div>
      )}
      {(b.missing_criteria ?? []).length > 0 && (
        <div className="small warn-text">Missing criteria: {b.missing_criteria.map(label).join(", ")}</div>
      )}
      {clk.status === "provisional" && (
        <div className="small warn-text">
          Provisional: shown as conservative exposure until a medical reviewer assesses seriousness and expectedness.
        </div>
      )}
      {clk.status === "no_pilot_rule" && (
        <div className="small muted">The assessed case is not serious and unexpected; the 15-day pilot rule does not apply.</div>
      )}
      {b.assumption && <div className="small muted">{b.assumption}</div>}
    </div>
  );
}

function ReviseForm({ d, reload }: { d: Dict; reload: () => void }) {
  const data = d.current.data;
  const [fields, setFields] = useState<FieldsState>(fieldsFrom(null, data.fields));
  const [itemId, setItemId] = useState<string>("");
  const [criteria, setCriteria] = useState<CriteriaState | null>(null);
  const [reason, setReason] = useState("");
  const act = useAction();
  const sources: Dict[] = d.sources;

  const pickItem = (id: string) => {
    setItemId(id);
    if (!id) return setCriteria(null);
    const out = {} as CriteriaState;
    for (const c of CRITERIA) {
      const e = (data.criteria[c] ?? []).find((x: Dict) => String(x.item_id) === id);
      out[c] = { status: e?.status ?? "uncertain", evidence: e?.evidence ?? "" };
    }
    setCriteria(out);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await act.run(
      () =>
        api.post(`/api/cases/${d.case.id}/revise`, {
          expected_revision: d.case.current_revision,
          fields: fieldsPayload(fields),
          criteria_by_item: itemId && criteria ? { [itemId]: criteria } : {},
          reason,
        }),
      "New revision saved. Earlier signatures no longer apply to the new revision.",
    );
    if (r) reload();
  };
  const narrative = sources.find((s) => String(s.id) === itemId)?.narrative ?? "";

  return (
    <form className="stack" onSubmit={submit} data-testid="revise-form">
      <FieldsEditor value={fields} onChange={setFields} />
      <label>
        Update criteria evidence for a source (optional)
        <select value={itemId} onChange={(e) => pickItem(e.target.value)}>
          <option value="">No criteria change</option>
          {sources.map((s) => (
            <option key={s.id} value={s.id}>
              {s.item_ref} ({label(s.link_type)})
            </option>
          ))}
        </select>
      </label>
      {criteria && <CriteriaEditor value={criteria} onChange={setCriteria} narrative={narrative} />}
      <label>
        Reason for change
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={10} />
      </label>
      <ErrorBox error={act.error} />
      <Notice message={act.message} />
      <button type="submit" disabled={act.busy}>
        Save new revision
      </button>
    </form>
  );
}

function VerifyForm({ d, reload }: { d: Dict; reload: () => void }) {
  const [password, setPassword] = useState("");
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await act.run(() =>
      api.post(`/api/cases/${d.case.id}/verify`, { expected_revision: d.case.current_revision, password }),
    );
    setPassword("");
    if (r) reload();
  };
  return (
    <form className="stack" onSubmit={submit} data-testid="verify-form">
      <p className="small">
        Signing revision <strong>{d.current.revision}</strong> · content hash <code>{d.current.content_hash.slice(0, 16)}…</code>
      </p>
      <SignatureFields meaning="case_verification" password={password} setPassword={setPassword} />
      <ErrorBox error={act.error} />
      <button type="submit" disabled={act.busy}>
        Sign verification
      </button>
    </form>
  );
}

function AssessmentForm({ d, reload }: { d: Dict; reload: () => void }) {
  const [seriousness, setSeriousness] = useState("");
  const [criteria, setCriteria] = useState<string[]>([]);
  const [expectedness, setExpectedness] = useState("");
  const [causality, setCausality] = useState("");
  const [rationale, setRationale] = useState("");
  const [password, setPassword] = useState("");
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await act.run(() =>
      api.post(`/api/cases/${d.case.id}/medical-assessment`, {
        expected_revision: d.case.current_revision,
        seriousness,
        seriousness_criteria: seriousness === "serious" ? criteria : [],
        expectedness,
        causality,
        rationale,
        password,
      }),
    );
    setPassword("");
    if (r) reload();
  };
  return (
    <form className="stack" onSubmit={submit} data-testid="assessment-form">
      <div className="fields-grid">
        <label>
          Seriousness
          <select value={seriousness} onChange={(e) => setSeriousness(e.target.value)} required data-testid="seriousness">
            <option value="" disabled>Select seriousness…</option>
            <option value="serious">serious</option>
            <option value="non_serious">non-serious</option>
          </select>
        </label>
        <label>
          Expectedness (against reference safety information)
          <select value={expectedness} onChange={(e) => setExpectedness(e.target.value)} required data-testid="expectedness">
            <option value="" disabled>Select expectedness…</option>
            <option value="unexpected">unexpected</option>
            <option value="expected">expected</option>
          </select>
        </label>
        <label>
          Causality
          <select value={causality} onChange={(e) => setCausality(e.target.value)} required data-testid="causality">
            <option value="" disabled>Select causality…</option>
            <option value="related">related</option>
            <option value="not_related">not related</option>
            <option value="unassessable">unassessable</option>
          </select>
        </label>
      </div>
      {seriousness === "serious" && (
        <fieldset className="checks">
          <legend>Seriousness criteria</legend>
          {SERIOUSNESS.map((s) => (
            <label key={s} className="check">
              <input
                type="checkbox"
                checked={criteria.includes(s)}
                data-testid={`sc-${s}`}
                onChange={(e) => setCriteria(e.target.checked ? [...criteria, s] : criteria.filter((x) => x !== s))}
              />{" "}
              {label(s)}
            </label>
          ))}
        </fieldset>
      )}
      <label>
        Medical rationale
        <textarea
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
          required
          minLength={10}
          maxLength={4000}
          data-testid="rationale"
        />
      </label>
      <SignatureFields meaning="medical_assessment" password={password} setPassword={setPassword} />
      <ErrorBox error={act.error} />
      <button type="submit" disabled={act.busy || !seriousness || !expectedness || !causality || (seriousness === "serious" && !criteria.length)}>
        Sign medical assessment
      </button>
    </form>
  );
}

function FollowupForm({ d, itemId, reload }: { d: Dict; itemId: number; reload: () => void }) {
  const src = (d.sources as Dict[]).find((s) => s.id === itemId);
  const [changes, setChanges] = useState("");
  const [rationale, setRationale] = useState("");
  const [password, setPassword] = useState("");
  const act = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const r = await act.run(() =>
      api.post(`/api/cases/${d.case.id}/followup-decision`, {
        expected_revision: d.case.current_revision,
        intake_item_id: itemId,
        changes_seriousness: changes === "yes",
        rationale,
        password,
      }),
    );
    setPassword("");
    if (r) reload();
  };
  return (
    <form className="stack followup" onSubmit={submit}>
      <p>
        Follow-up <Link to={`/intake/items/${itemId}`}>{src?.item_ref ?? itemId}</Link>: does this follow-up change
        seriousness?
      </p>
      <label>
        Decision
        <select required value={changes} onChange={(e) => setChanges(e.target.value)}>
          <option value="" disabled>Select significance…</option>
          <option value="no">No, seriousness unchanged</option>
          <option value="yes">Yes, it changes seriousness (re-assessment required)</option>
        </select>
      </label>
      <label>
        Rationale
        <textarea value={rationale} onChange={(e) => setRationale(e.target.value)} required minLength={10} />
      </label>
      <SignatureFields meaning="followup_significance" password={password} setPassword={setPassword} />
      <ErrorBox error={act.error} />
      <button type="submit" disabled={act.busy || !changes}>
        Sign follow-up decision
      </button>
    </form>
  );
}

export default function CaseDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const res = useResource<Dict>(`/api/cases/${id}`);
  const exportAct = useAction();
  const [showEdit, setShowEdit] = useState(false);
  const d = res.data;
  if (res.error) return <ResourceFeedback error={res.error} retry={() => void res.reload()} />;
  if (!d) return <div className="loading">Loading…</div>;
  const reload = () => void res.reload();
  const c = d.case;
  const data = d.current.data;
  const verifiedNow = (d.signatures as Dict[]).some(
    (s) => s.meaning === "case_verification" && s.applies_to_current_revision,
  );
  const validAssessment = (d.assessments as Dict[]).find((a) => a.applies_to_current_revision);
  const gatewayPath = `/gateway?case=${c.id}`;
  const blockers: string[] = d.export_blockers ?? [];
  const receiptBlocked = blockers.some(b => /receipt|handover|minimum criteria|essential fields/.test(b));
  const currentExport = (d.exports as Dict[]).find(e => e.case_revision === c.current_revision && ["validated", "released"].includes(e.status));
  const nextAction = c.status === "import_accepted"
    ? { title: "Monitor the acknowledged handoff", role: "Case owner", target: gatewayPath }
    : receiptBlocked
      ? { title: "Resolve source evidence and missing criteria", role: "Processor", target: "#case-content" }
      : (d.pending_followups ?? []).length
        ? { title: "Review follow-up significance", role: "Medical reviewer", target: "#followup-review" }
        : !verifiedNow
          ? { title: "Verify the current revision against source evidence", role: "Processor", target: "#verification" }
          : !validAssessment
            ? { title: "Record the medical assessment", role: "Medical reviewer", target: "#medical-review" }
            : blockers.length
              ? { title: "Resolve the handoff blockers", role: "Case owner", target: "#reviewed-exports" }
              : currentExport?.status === "validated"
                ? { title: "Review and sign export release", role: "Supervisor", target: gatewayPath }
                : c.status === "released"
                  ? { title: "Review simulated import status or submit", role: "Processor or supervisor", target: gatewayPath }
                  : { title: "Generate the reviewed export", role: "Processor or supervisor", target: "#reviewed-exports" };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>
            {c.case_ref} <Badge value={c.status} />
          </h1>
          <div className="small muted">
            Revision {c.current_revision} · content hash <code>{d.current.content_hash.slice(0, 16)}…</code> · updated{" "}
            {fmtTime(c.updated_at)}
          </div>
          <div className="small">
            Owner: <AssignControl kind="case" id={c.id} assigneeId={c.assignee_id} assignee={c.assignee} onDone={reload} compact />
          </div>
        </div>
        <div className="toolbar">
          <EvidencePackButton
            path={`/api/cases/${c.id}/evidence-pack`}
            fallbackName={`${c.case_ref}-evidence-pack.zip`}
            text="Download evidence pack"
            testId="case-evidence-pack"
          />
          <button className="btn-ghost" onClick={reload}>
            Refresh
          </button>
        </div>
      </div>

      <section className="review-path" aria-label="Case review progress" data-testid="case-progress">
        <div><span>1 · Verification</span><strong>{verifiedNow ? "Signed for this revision" : "Processor verification required"}</strong></div>
        <div><span>2 · Medical review</span><strong>{validAssessment ? "Assessment recorded" : verifiedNow ? "Medical reviewer action required" : "Awaiting verification"}</strong></div>
        <div><span>3 · SafetyOne handoff</span><strong>{label(c.status)}</strong><Link to={gatewayPath}>Open gateway</Link></div>
      </section>
      <section className="next-action" aria-label="Next action" data-testid="case-next-action">
        <div><span className="small muted">Next action · {nextAction.role}</span><strong>{nextAction.title}</strong></div>
        {nextAction.target.startsWith("#") ? <a href={nextAction.target}>Go to review</a> : <Link to={nextAction.target}>Open gateway</Link>}
        {c.status !== "import_accepted" && blockers.length > 0 && <div className="next-blockers"><strong>Handoff blockers ({blockers.length})</strong><ul>{blockers.map(b => <li key={b}>{b}</li>)}</ul></div>}
      </section>
      <Card title="Reporting clocks (deterministic pilot rule; AI never sets deadlines)">
        {(d.clocks ?? []).length === 0 ? (
          <Empty>No clocks.</Empty>
        ) : (
          <div className="clocks">
            {d.clocks.map((k: Dict) => (
              <ClockCard key={k.id} clk={k} />
            ))}
          </div>
        )}
        {(d.clock_history ?? []).length > 0 && (
          <details>
            <summary className="small">Clock history ({d.clock_history.length} superseded calculations)</summary>
            <table className="compact small">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Day zero</th>
                  <th>Due</th>
                  <th>Rule</th>
                  <th>Case rev</th>
                  <th>Superseded</th>
                </tr>
              </thead>
              <tbody>
                {d.clock_history.map((k: Dict) => (
                  <tr key={k.id}>
                    <td>{k.clock_type}</td>
                    <td>
                      <Badge value={k.status} />
                    </td>
                    <td>{fmtDate(k.day_zero_local_date)}</td>
                    <td>{fmtDate(k.due_date)}</td>
                    <td>{k.rule_version}</td>
                    <td>{k.case_revision}</td>
                    <td>{fmtTime(k.superseded_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}
      </Card>

      <div className="grid-2" id="case-content">
        <Card
          title={`Case content (revision ${d.current.revision})`}
          actions={
            can("case.edit") &&
            !["released", "import_accepted"].includes(c.status) && (
              <button className="btn-ghost" onClick={() => setShowEdit(!showEdit)}>
                {showEdit ? "Close editor" : "Revise"}
              </button>
            )
          }
        >
          <KV
            rows={[
              ["Patient", data.fields.patient_token],
              ["Reporter", data.fields.reporter_token],
              ["Suspect product", data.fields.suspect_product],
              ["Event terms", (data.fields.event_terms ?? []).join(", ")],
              ["Event date (as written)", data.fields.event_date_text],
              ["Processor note", data.fields.processor_note],
            ]}
          />
          <h3>Minimum criteria evidence</h3>
          <table className="compact small">
            <tbody>
              {CRITERIA.map((k) => (
                <tr key={k}>
                  <th>{label(k)}</th>
                  <td>
                    {(data.criteria[k] ?? []).length === 0 ? (
                      <span className="danger-text">not established</span>
                    ) : (
                      (data.criteria[k] as Dict[]).map((e) => (
                        <div key={e.item_id}>
                          <Badge value={e.status} /> {e.item_ref}: <span className="quote">{e.evidence || "—"}</span>
                        </div>
                      ))
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {showEdit && <ReviseForm d={d} reload={reload} />}
        </Card>

        <div className="stack">
          <Card title={<span id="verification">Processor verification</span>}>
            {verifiedNow ? (
              <Notice message="The current revision carries a valid verification signature." />
            ) : can("case.verify") ? (
              <VerifyForm d={d} reload={reload} />
            ) : (
              <Empty>Awaiting processor verification of the current revision.</Empty>
            )}
          </Card>

          <Card title={<span id="medical-review">Medical assessment (medical reviewer only)</span>}>
            {validAssessment && (
              <div className="assessment" data-testid="current-assessment">
                <KV
                  rows={[
                    ["Seriousness", <Badge key="s" value={validAssessment.seriousness} />],
                    ["Criteria", (validAssessment.seriousness_criteria ?? []).map(label).join(", ") || "—"],
                    ["Expectedness", label(validAssessment.expectedness)],
                    ["Causality", label(validAssessment.causality)],
                    ["Rationale", validAssessment.rationale],
                    ["Revision", validAssessment.case_revision],
                  ]}
                />
              </div>
            )}
            {!validAssessment && !verifiedNow && <Empty>Medical assessment opens after processor verification.</Empty>}
            {!validAssessment && verifiedNow && can("medical.assess") && <AssessmentForm d={d} reload={reload} />}
            {!validAssessment && verifiedNow && !can("medical.assess") && (
              <Empty>Awaiting a medical reviewer. Only medical reviewers can assess seriousness and causality.</Empty>
            )}
            {(d.assessments as Dict[]).filter((a) => !a.applies_to_current_revision).length > 0 && (
              <details>
                <summary className="small">Earlier assessments (not valid for current revision)</summary>
                <ul className="small list">
                  {(d.assessments as Dict[])
                    .filter((a) => !a.applies_to_current_revision)
                    .map((a) => (
                      <li key={a.id}>
                        rev {a.case_revision}: {label(a.seriousness)} / {label(a.expectedness)} / {label(a.causality)} ·{" "}
                        {fmtTime(a.assessed_at)}
                      </li>
                    ))}
                </ul>
              </details>
            )}
          </Card>

          {(d.pending_followups ?? []).length > 0 && (
            <Card title={<span id="followup-review">Follow-up significance decisions</span>}>
              {can("followup.decide") ? (
                d.pending_followups.map((i: number) => <FollowupForm key={i} d={d} itemId={i} reload={reload} />)
              ) : (
                <Empty>Awaiting medical reviewer decision on {d.pending_followups.length} follow-up(s).</Empty>
              )}
            </Card>
          )}
        </div>
      </div>

      <div id="reviewed-exports" />
      <Card
        title="Reviewed exports (SOH-ICSR-DEMO-1.0, simulator only)"
        actions={
          can("export.generate") &&
          c.status === "assessed" &&
          !(d.export_blockers ?? []).length && (
            <button
              disabled={exportAct.busy}
              data-testid="generate-export"
              onClick={async () => {
                const r = await exportAct.run(
                  () => api.post(`/api/cases/${c.id}/exports`, { expected_revision: c.current_revision }),
                  "Export generated and validated against the demonstrator XSD. Release it on the Gateway page.",
                );
                if (r) reload();
              }}
            >
              Generate export
            </button>
          )
        }
      >
        {(d.export_blockers ?? []).length > 0 && (
          <ul className="notes danger-text" data-testid="export-blockers">
            {(d.export_blockers as string[]).map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        )}
        <ErrorBox error={exportAct.error} />
        <Notice message={exportAct.message} />
        {(d.exports ?? []).length === 0 ? (
          <Empty>No exports.</Empty>
        ) : (
          <table className="compact">
            <thead>
              <tr>
                <th>Export</th>
                <th>Case rev</th>
                <th>Validation</th>
                <th>Status</th>
                <th>Simulated import attempts</th>
              </tr>
            </thead>
            <tbody>
              {d.exports.map((e: Dict) => (
                <tr key={e.id}>
                  <td>
                    <Link to={`${gatewayPath}&export=${e.id}`}>{e.export_ref}</Link>
                  </td>
                  <td>{e.case_revision}</td>
                  <td>
                    <Badge value={e.validation_status} />
                  </td>
                  <td>
                    <Badge value={e.status} />
                  </td>
                  <td className="small">
                    {(e.attempts ?? [])
                      .map((a: Dict) => `#${a.attempt_no} ${a.status.replace(/_/g, " ")}${a.auto_retry ? " (automatic retry)" : ""}`)
                      .join(", ") || "none"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <div className="grid-2">
        <Card title="Linked sources">
          <table className="compact">
            <tbody>
              {(d.sources as Dict[]).map((s) => (
                <tr key={s.id}>
                  <td>
                    <Link to={`/intake/items/${s.id}`}>{s.item_ref}</Link>
                    <div className="small muted">{s.source_id}</div>
                  </td>
                  <td>
                    <Badge value={s.link_type} tone="neutral" />
                  </td>
                  <td className="small">
                    {s.company_received_at ? fmtTime(s.company_received_at) : s.company_received_date ?? "unknown"}
                    <div className="muted">{label(s.receipt_status)}</div>
                  </td>
                  <td className="small">{s.link_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card title="Signatures (bound to revision and content hash)">
          {(d.signatures as Dict[]).length === 0 ? (
            <Empty>None.</Empty>
          ) : (
            <ul className="list small" data-testid="case-signatures">
              {(d.signatures as Dict[]).map((s) => (
                <li key={s.id}>
                  <strong>{label(s.meaning)}</strong> by {s.signer_name} at {fmtTime(s.signed_at)} · {s.record_type} rev{" "}
                  {s.record_revision} · <code>{s.content_hash.slice(0, 12)}…</code>{" "}
                  {s.applies_to_current_revision === true && <Badge value="applies to current" tone="ok" />}
                  {s.applies_to_current_revision === false && <Badge value="earlier revision" tone="muted" />}
                  <div className="muted">{s.meaning_text}</div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid-2">
        <Card title="Revisions">
          <table className="compact small">
            <tbody>
              {(d.revisions as Dict[]).map((r) => (
                <tr key={r.id}>
                  <td>rev {r.revision}</td>
                  <td>{fmtTime(r.created_at)}</td>
                  <td>
                    <code>{r.content_hash.slice(0, 12)}…</code>
                  </td>
                  <td>{r.change_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card title="Case timeline (audit)">
          <AuditList events={d.timeline ?? []} />
        </Card>
      </div>
    </div>
  );
}
