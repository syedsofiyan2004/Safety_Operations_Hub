import { useState } from "react";
import { api, type Dict } from "./api";
import { useAuth } from "./auth";
import { ErrorBox } from "./components";
import { useAction, useResource } from "./hooks";

const ELIGIBLE: Record<string, string[]> = {
  intake: ["processor", "supervisor"],
  quarantine: ["processor", "supervisor"],
  case: ["processor", "medical_reviewer", "supervisor"],
};

/** Owner display plus claim / release, and supervisor reassignment with a reason. */
export function AssignControl({ kind, id, assigneeId, assignee, onDone, compact }: {
  kind: "intake" | "case" | "quarantine";
  id: number;
  assigneeId: number | null | undefined;
  assignee: string | null | undefined;
  onDone: () => void;
  compact?: boolean;
}) {
  const { me, can } = useAuth();
  const act = useAction();
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const supervisor = can("work.assign");
  const users = useResource<Dict[]>(open && supervisor ? `/api/work/assignees?kind=${kind}` : null);
  if (!me) return null;
  const mine = assigneeId === me.id;
  const canClaim = !assigneeId && can("work.claim") && ELIGIBLE[kind].includes(me.role);
  const assign = async (assignee_id: number | null, why?: string) => {
    const r = await act.run(() => api.post("/api/work/assign", { kind, id, assignee_id, reason: why || null }));
    if (r) {
      setOpen(false);
      setReason("");
      onDone();
    }
  };
  const othersWork = !!assigneeId && !mine;
  return (
    <div className={`assign ${compact ? "assign-compact" : ""}`} data-testid={`assign-${kind}-${id}`}>
      <span className={assigneeId ? "" : "muted"}>{assignee ?? "Unassigned"}</span>
      {canClaim && (
        <button className="btn-small" disabled={act.busy} onClick={() => void assign(me.id)}>
          Claim
        </button>
      )}
      {mine && (
        <button className="btn-small btn-ghost" disabled={act.busy} onClick={() => void assign(null)}>
          Release
        </button>
      )}
      {supervisor && (
        <button className="btn-small btn-ghost" onClick={() => setOpen(!open)}>
          {open ? "Cancel" : "Assign…"}
        </button>
      )}
      {open && (
        <form
          className="assign-form"
          onSubmit={(e) => {
            e.preventDefault();
            void assign(target ? Number(target) : null, reason);
          }}
        >
          <select value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Assignee"
                  data-testid="assign-select">
            <option value="">Unassigned</option>
            {(users.data ?? []).map((u) => (
              <option key={u.id} value={u.id}>
                {u.display_name} ({u.role.replace(/_/g, " ")})
              </option>
            ))}
          </select>
          <input
            placeholder={othersWork ? "Reason (required)" : "Reason (optional)"}
            value={reason}
            required={othersWork}
            minLength={othersWork ? 5 : undefined}
            maxLength={1000}
            onChange={(e) => setReason(e.target.value)}
            data-testid="assign-reason"
          />
          <button className="btn-small" type="submit" disabled={act.busy}>
            Save
          </button>
        </form>
      )}
      <ErrorBox error={act.error} />
    </div>
  );
}
