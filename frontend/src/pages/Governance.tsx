import { useState, type FormEvent } from "react";
import { api, type Dict } from "../api";
import { useAuth } from "../auth";
import { EvidencePackButton } from "../EvidencePack";
import { Badge, Card, Empty, ErrorBox, KV, Notice, ReasonForm, ResourceFeedback, SignatureFields, fmtTime, label } from "../components";
import { useAction, useResource } from "../hooks";

function AuditTab() {
  const [filters, setFilters] = useState({ actor: "", action: "", entity_type: "", entity_ref: "", since: "", until: "" });
  const [query, setQuery] = useState("");
  const events = useResource<Dict[]>(`/api/audit?limit=300${query}`);
  const verify = useAction();
  const [chain, setChain] = useState<Dict | null>(null);
  const apply = (e: FormEvent) => {
    e.preventDefault();
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) {
      if (!v) continue;
      p.set(k, k === "since" || k === "until" ? new Date(v).toISOString() : v);
    }
    setQuery(p.toString() ? `&${p.toString()}` : "");
  };
  return (
    <>
      <Card
        title="Audit trail (append-only, hash-chained)"
        actions={
          <div className="toolbar">
            <button
              disabled={verify.busy}
              data-testid="verify-chain"
              onClick={async () => {
                const r = await verify.run(() => api.get<Dict>("/api/audit/verify"));
                if (r) setChain(r);
              }}
            >
              Verify chain integrity
            </button>
            <EvidencePackButton
              path="/api/inspection-pack"
              fallbackName="inspection-pack.zip"
              text="Download inspection pack"
              testId="inspection-pack"
            />
          </div>
        }
      >
        {chain && (
          <div className={`alert ${chain.valid ? "alert-ok" : "alert-error"}`} data-testid="chain-result">
            {chain.valid ? "Chain intact" : "Chain BROKEN"} · {chain.events_checked} events checked
            {chain.first_invalid_id ? ` · first invalid event #${chain.first_invalid_id}` : ""} · {chain.note}
          </div>
        )}
        <ErrorBox error={verify.error} />
        <form className="filters" onSubmit={apply}>
          {(["actor", "action", "entity_type", "entity_ref"] as const).map((k) => (
            <label key={k}>
              {label(k)}
              <input value={filters[k]} onChange={(e) => setFilters({ ...filters, [k]: e.target.value })} />
            </label>
          ))}
          <label>
            Since
            <input type="datetime-local" value={filters.since} onChange={(e) => setFilters({ ...filters, since: e.target.value })} />
          </label>
          <label>
            Until
            <input type="datetime-local" value={filters.until} onChange={(e) => setFilters({ ...filters, until: e.target.value })} />
          </label>
          <button type="submit">Filter</button>
        </form>
        {events.error || !events.data ? <ResourceFeedback error={events.error} retry={() => void events.reload()} message="Loading audit events…" /> : events.data.length === 0 ? (
          <Empty>No events match.</Empty>
        ) : (
          <table className="compact small" data-testid="audit-table">
            <thead>
              <tr>
                <th>#</th>
                <th>When</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Reason</th>
                <th>Change</th>
              </tr>
            </thead>
            <tbody>
              {(events.data ?? []).map((e) => (
                <tr key={e.id}>
                  <td>{e.id}</td>
                  <td className="nowrap">{fmtTime(e.occurred_at)}</td>
                  <td>
                    {e.actor_username}
                    <div className="muted">{label(e.actor_role)}</div>
                  </td>
                  <td>
                    {label(e.action)} {e.signature_id && <Badge value="signed" tone="ok" />}
                  </td>
                  <td>
                    {e.entity_type} {e.entity_ref ?? e.entity_id ?? ""}
                    {e.revision != null && <div className="muted">rev {e.revision}</div>}
                  </td>
                  <td>{e.reason}</td>
                  <td>
                    {(e.before || e.after) && (
                      <details>
                        <summary>before / after</summary>
                        <pre className="raw">{JSON.stringify({ before: e.before, after: e.after }, null, 1)}</pre>
                      </details>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function SignaturesTab() {
  const sigs = useResource<Dict[]>("/api/signatures");
  return (
    <Card title="Electronic signatures">
      {sigs.error || !sigs.data ? <ResourceFeedback error={sigs.error} retry={() => void sigs.reload()} message="Loading signatures…" /> : sigs.data.length === 0 ? (
        <Empty>None.</Empty>
      ) : (
        <table className="compact small">
          <thead>
            <tr>
              <th>#</th>
              <th>Signer</th>
              <th>Meaning</th>
              <th>Record</th>
              <th>Content hash</th>
              <th>Signed</th>
            </tr>
          </thead>
          <tbody>
            {(sigs.data ?? []).map((s) => (
              <tr key={s.id}>
                <td>{s.id}</td>
                <td>
                  {s.signer_name} <span className="muted">({s.signer_username})</span>
                </td>
                <td>
                  {label(s.meaning)}
                  <div className="muted">{s.meaning_text}</div>
                </td>
                <td>
                  {s.record_type} #{s.record_id} rev {s.record_revision}
                </td>
                <td>
                  <code>{s.content_hash.slice(0, 16)}…</code>
                </td>
                <td className="nowrap">
                  {fmtTime(s.signed_at)}
                  <div className="muted">{s.method}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function ConfigRevision({ r, onDone }: { r: Dict; onDone: () => void }) {
  const { can, me } = useAuth();
  const [password, setPassword] = useState("");
  const [reason, setReason] = useState("");
  const act = useAction();
  const call = async (path: string, body: unknown = {}, msg?: string) => {
    const res = await act.run(() => api.post(path, body), msg);
    setPassword("");
    if (res) onDone();
  };
  const own = r.proposed_by === me?.id;
  return (
    <div className="config-rev" data-testid={`config-rev-${r.id}`}>
      <div className="export-head">
        <strong>v{r.version}</strong> <Badge value={r.status} /> <span className="small">tests:</span>{" "}
        <Badge value={r.test_status} />
        <span className="small muted">
          proposed by {r.proposed_by_name} {fmtTime(r.proposed_at)}
          {r.approved_by_name && ` · approved by ${r.approved_by_name} ${fmtTime(r.approved_at)}`}
          {r.activated_at && ` · active since ${fmtTime(r.activated_at)}`}
        </span>
      </div>
      <div className="small">{r.rationale}</div>
      {r.decision_reason && <div className="small muted">Decision: {r.decision_reason}</div>}
      <details>
        <summary className="small">Content and test report</summary>
        <pre className="raw">{JSON.stringify(r.content, null, 2)}</pre>
        {r.test_report && <pre className="raw">{JSON.stringify(r.test_report, null, 2)}</pre>}
      </details>
      <div className="toolbar">
        {r.status === "proposed" && can("config.test") && (
          <button className="btn-ghost" disabled={act.busy} onClick={() => void call(`/api/config/revisions/${r.id}/test`)}>
            Run regression tests
          </button>
        )}
        {r.status === "approved" && can("config.activate") && (
          <button disabled={act.busy} onClick={() => void call(`/api/config/revisions/${r.id}/activate`, {}, "Activated.")}>
            Activate
          </button>
        )}
        {r.status === "superseded" && can("config.propose") && (
          <button
            className="btn-ghost"
            disabled={act.busy}
            onClick={() =>
              void call(`/api/config/revisions/${r.id}/rollback`, { rationale: `Roll back to v${r.version}` }, "Rollback proposed; it needs testing and approval.")
            }
          >
            Propose rollback to this version
          </button>
        )}
      </div>
      {r.status === "proposed" && can("config.approve") && (
        <div className="stack">
          {own ? (
            <p className="small warn-text">You proposed this revision; an independent supervisor must approve it.</p>
          ) : r.test_status !== "passed" ? (
            <p className="small muted">Approval requires passing regression tests.</p>
          ) : (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                void call(`/api/config/revisions/${r.id}/approve`, { password, reason }, "Approved.");
              }}
            >
              <label>
                Approval reason
                <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={10} />
              </label>
              <SignatureFields meaning="config_approval" password={password} setPassword={setPassword} />
              <button type="submit" disabled={act.busy}>
                Sign approval
              </button>
            </form>
          )}
          <ReasonForm
            label="Reject reason"
            button="Reject"
            busy={act.busy}
            onSubmit={(reason) => call(`/api/config/revisions/${r.id}/reject`, { reason })}
          />
        </div>
      )}
      <ErrorBox error={act.error} />
      <Notice message={act.message} />
    </div>
  );
}

function ProposeForm({ k, active, onDone }: { k: string; active: Dict | undefined; onDone: () => void }) {
  const [text, setText] = useState(JSON.stringify(active?.content ?? {}, null, 2));
  const [rationale, setRationale] = useState("");
  const act = useAction();
  let proposed: Dict = {};
  let jsonError: string | null = null;
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      jsonError = "Configuration must be a JSON object.";
    } else {
      proposed = parsed;
    }
  } catch {
    jsonError = "Enter valid JSON to edit or propose this configuration.";
  }
  const updateProvider = (changes: Dict) => {
    try {
      if (jsonError) return act.setError(jsonError);
      setText(JSON.stringify({ ...proposed, ...changes }, null, 2));
    } catch {
      act.setError("Correct the JSON before changing provider settings");
    }
  };
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        if (jsonError) return act.setError(jsonError);
        let content: unknown;
        try {
          content = JSON.parse(text);
        } catch {
          return act.setError("Content is not valid JSON");
        }
        const r = await act.run(() => api.post(`/api/config/${k}/propose`, { content, rationale }), "Proposed.");
        if (r) onDone();
      }}
    >
      {k === "extraction" && <fieldset className="provider-form"><legend>Extraction provider and model</legend>
        <p className="small muted">Fixture mode uses deterministic rules. Local Ollama mode blocks cloud providers. Bedrock requires synthetic development mode. Deployment mode is managed by the operator.</p>
        <label>Provider
          <select data-testid="config-provider" disabled={!!jsonError} value={typeof proposed.external_provider === "string" ? proposed.external_provider : ""}
            onChange={e => updateProvider({ external_provider: e.target.value, external_base_url: "" })}>
            <option value="anthropic">Anthropic</option>
            <option value="openai_compatible">OpenAI-compatible</option>
            <option value="bedrock">Amazon Bedrock · synthetic development</option>
            <option value="ollama">Ollama · local workstation</option>
          </select>
        </label>
        <label>Model or inference profile
          <input data-testid="config-model" disabled={!!jsonError} value={typeof proposed.external_model === "string" ? proposed.external_model : ""}
            onChange={e => updateProvider({ external_model: e.target.value })} />
        </label>
        <p className="small muted">Use a full installed Ollama tag or Bedrock model/profile ID. Rules provide fallback. Activation requires passing checks and an independent signature.</p>
      </fieldset>}
      <label>
        Proposed content (JSON, validated against the strict schema)
        <textarea aria-invalid={!!jsonError} aria-describedby="config-json-error" className="code" rows={12} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div id="config-json-error" role="status" className="small danger-text">{jsonError}</div>
      <label>
        Rationale
        <textarea value={rationale} onChange={(e) => setRationale(e.target.value)} required minLength={10} />
      </label>
      <ErrorBox error={act.error} />
      <button type="submit" disabled={act.busy || !!jsonError}>
        Propose revision
      </button>
    </form>
  );
}

function ConfigTab() {
  const { can } = useAuth();
  const cfg = useResource<Record<string, Dict[]>>("/api/config");
  const [proposing, setProposing] = useState<string | null>(null);
  return (
    <>
      <p className="small muted">
        Configuration changes follow propose → regression test → independent signed approval → activation. Every step is
        audited; rollback is a new proposal through the same path.
      </p>
      <ErrorBox error={cfg.error} />
      {Object.entries(cfg.data ?? {}).map(([k, revs]) => {
        const active = revs.find((r) => r.status === "active");
        return (
          <Card
            key={k}
            title={`${label(k)} (active v${active?.version ?? "?"})`}
            actions={
              can("config.propose") && (
                <button className="btn-ghost" onClick={() => setProposing(proposing === k ? null : k)}>
                  {proposing === k ? "Cancel" : "Propose change"}
                </button>
              )
            }
          >
            {proposing === k && (
              <ProposeForm
                k={k}
                active={active}
                onDone={() => {
                  setProposing(null);
                  void cfg.reload();
                }}
              />
            )}
            {revs.map((r) => (
              <ConfigRevision key={r.id} r={r} onDone={() => void cfg.reload()} />
            ))}
          </Card>
        );
      })}
    </>
  );
}

const ACCOUNT_ROLES = ["processor", "medical_reviewer", "supervisor", "admin", "auditor"];

function AccountForm({ user, mode, onDone, onCancel }: {
  user?: Dict;
  mode: "create" | "edit" | "reset";
  onDone: () => void;
  onCancel: () => void;
}) {
  const { me } = useAuth();
  const [username, setUsername] = useState(user?.username ?? "");
  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [role, setRole] = useState(user?.role ?? "");
  const [active, setActive] = useState(user?.active ?? true);
  const [password, setPassword] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [reason, setReason] = useState("");
  const act = useAction();
  const self = me?.id === user?.id;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const approval = { reason, admin_password: adminPassword };
    const result = await act.run(() => mode === "create"
      ? api.post("/api/users", { ...approval, username, display_name: displayName, role, password })
      : mode === "edit"
        ? api.put(`/api/users/${user!.id}`, { ...approval, username, display_name: displayName, role, active })
        : api.post(`/api/users/${user!.id}/reset-password`, { ...approval, password }));
    setAdminPassword("");
    if (result) {
      setPassword("");
      onDone();
    }
  };
  return <form className="stack account-form" onSubmit={submit} data-testid="account-form">
    <h3>{mode === "create" ? "Create local account" : mode === "edit" ? `Edit ${user?.username}` : `Reset password for ${user?.username}`}</h3>
    {mode !== "reset" && <div className="fields-grid">
      <label>Username (email format)
        <input value={username} onChange={e => setUsername(e.target.value)}
          required minLength={3} maxLength={64} placeholder="proc.name@pharmacovigilance.com" autoComplete="off" />
      </label>
      <label>Display name
        <input value={displayName} onChange={e => setDisplayName(e.target.value)} required maxLength={128} autoComplete="off" />
      </label>
      <label>Role
        <select value={role} onChange={e => setRole(e.target.value)} required disabled={self && mode === "edit"}
          data-testid="account-role">
          <option value="" disabled>Select role…</option>
          {ACCOUNT_ROLES.map(r => <option key={r} value={r}>{label(r)}</option>)}
        </select>
      </label>
      {mode === "edit" && <label className="check"><input type="checkbox" checked={active}
        disabled={self} onChange={e => setActive(e.target.checked)} /> Active account</label>}
    </div>}
    {mode === "edit" && <p className="small muted">Username, role or access changes end the user's existing sessions. Reassign incompatible open work with a supervisor first. Account IDs and historical evidence are retained.</p>}
    {self && mode === "edit" && <p className="small muted">Your own administrator access cannot be removed.</p>}
    {mode !== "edit" && <label>New password (at least 12 characters)
      <input type="password" value={password} onChange={e => setPassword(e.target.value)}
        required minLength={12} maxLength={256} autoComplete="new-password" />
      <span className="small muted">Share privately with the user. Passwords cannot be retrieved after saving.</span>
    </label>}
    {mode === "reset" && <p className="small muted">Resetting credentials ends existing sessions and clears the account lock.</p>}
    <label>Reason
      <textarea value={reason} onChange={e => setReason(e.target.value)} required minLength={10} maxLength={2000} />
    </label>
    <label>Administrator password
      <input type="password" value={adminPassword} onChange={e => setAdminPassword(e.target.value)} required autoComplete="current-password" />
    </label>
    <ErrorBox error={act.error} />
    <div className="toolbar">
      <button type="submit" disabled={act.busy}>{act.busy ? "Saving…" : mode === "create" ? "Create user" : mode === "edit" ? "Save account" : "Reset password"}</button>
      <button type="button" className="btn-ghost" disabled={act.busy} onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

function UsersTab() {
  const users = useResource<Dict[]>("/api/users");
  const act = useAction();
  const [editor, setEditor] = useState<{ mode: "create" | "edit" | "reset"; user?: Dict } | null>(null);
  const [message, setMessage] = useState("");
  const [query, setQuery] = useState("");
  const filtered = (users.data ?? []).filter(u => [u.username, u.display_name, u.role].some(value => String(value).toLowerCase().includes(query.trim().toLowerCase())));
  return (
    <Card title="Users and roles" actions={<button onClick={() => { setMessage(""); setEditor({ mode: "create" }); }} disabled={!users.data || !!users.error}>Add user</button>}>
      <Notice message={message || act.message} />
      {editor && <AccountForm key={`${editor.mode}-${editor.user?.id ?? "new"}`} mode={editor.mode} user={editor.user}
        onCancel={() => setEditor(null)} onDone={() => {
          setMessage(editor.mode === "create" ? "User created." : editor.mode === "edit" ? "Account updated." : "Password reset. Existing sessions revoked.");
          setEditor(null); void users.reload();
        }} />}
      <ErrorBox error={act.error} />
      <div className="filters"><input aria-label="Search users" placeholder="Search username, name or role" value={query} onChange={e => setQuery(e.target.value)} /></div>
      {users.error || !users.data ? <ResourceFeedback error={users.error} retry={() => void users.reload()} message="Loading users…" /> : filtered.length === 0 ? <Empty>No matching users.</Empty> :
      <table className="compact" data-testid="users-table">
        <thead><tr><th>User</th><th>Role</th><th>State</th><th>Actions</th></tr></thead>
        <tbody>
          {filtered.map(u => (
            <tr key={u.id} data-testid={`user-${u.username}`}>
              <td>{u.display_name} <span className="muted small">{u.username}</span></td>
              <td>{label(u.role)}</td>
              <td><Badge value={u.locked ? "locked" : u.active ? "active" : "inactive"} tone={u.locked ? "danger" : u.active ? "ok" : "muted"} /></td>
              <td>
                <div className="toolbar">
                  <button className="btn-ghost" onClick={() => { setMessage(""); setEditor({ mode: "edit", user: u }); }}>Edit</button>
                  <button className="btn-ghost" onClick={() => { setMessage(""); setEditor({ mode: "reset", user: u }); }}>Reset password…</button>
                </div>
                {u.locked && <ReasonForm label="Unlock reason" button="Unlock" busy={act.busy}
                  onSubmit={async reason => {
                    const r = await act.run(() => api.post(`/api/users/${u.id}/unlock`, { reason }), "Unlocked.");
                    if (r) void users.reload();
                  }} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table>}
    </Card>
  );
}

export default function Governance() {
  const { can, system } = useAuth();
  const tabs: [string, string][] = [
    ["system", "System"],
    ["config", "Configuration control"],
  ];
  if (can("user.admin")) tabs.push(["users", "Users"]);
  if (can("audit.read")) tabs.splice(1, 0, ["audit", "Audit trail"], ["signatures", "Signatures"]);
  const [tab, setTab] = useState(can("audit.read") ? "audit" : "system");
  return (
    <div className="page">
      <div className="page-head">
        <h1>Audit & governance</h1>
        <div className="segmented">
          {tabs.map(([k, t]) => (
            <button key={k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>
              {t}
            </button>
          ))}
        </div>
      </div>
      {tab === "system" && system && (
        <Card title="System">
          <KV
            rows={[
              ["Product", system.product],
              ["Data mode", system.data_mode],
              ["Pilot timezone", system.pilot_timezone],
              ["Extraction mode", `${system.extraction.mode} — ${system.extraction.label}`],
              [
                "Extraction provider",
                [system.extraction.provider, system.extraction.model, system.extraction.endpoint].filter(Boolean).join(" · "),
              ],
              ["Inference status", label(system.extraction.status)],
              ["Configured provider / model", [system.extraction.configured_provider, system.extraction.configured_model].filter(Boolean).join(" / ")],
              ["Status basis", system.extraction.status_note],
              ["Fallback", system.extraction.fallback],
              ["Provider credential", system.extraction.credential],
              ["Provider verified for client", String(system.extraction.provider_verified_for_client)],
              ["Gateway", `${system.gateway.target} · ${system.gateway.contract}`],
              ["E2B(R3) validation", label(system.gateway.e2b_r3_validation)],
              [
                "Active configuration",
                Object.entries<Dict>(system.active_configuration)
                  .map(([k, v]) => `${label(k)} v${v.version}`)
                  .join(" · "),
              ],
              ["Validation status", system.validation_status],
            ]}
          />
        </Card>
      )}
      {tab === "audit" && <AuditTab />}
      {tab === "signatures" && <SignaturesTab />}
      {tab === "config" && <ConfigTab />}
      {tab === "users" && can("user.admin") && <UsersTab />}
    </div>
  );
}
