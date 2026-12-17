import { useState } from "react";
import { api } from "./api";
import { ErrorBox } from "./components";
import { useAction } from "./hooks";

export function EvidencePackButton({ path, fallbackName, text, testId }: {
  path: string;
  fallbackName: string;
  text: string;
  testId?: string;
}) {
  const act = useAction();
  const [digest, setDigest] = useState("");
  return (
    <span className="evidence-pack">
      <button
        className="btn-ghost"
        data-testid={testId}
        disabled={act.busy}
        title="ZIP with MANIFEST.json listing a SHA-256 for every file; generation is audited"
        onClick={async () => {
          const r = await act.run(() => api.download(path, fallbackName));
          if (r !== undefined) setDigest(r);
        }}
      >
        {act.busy ? "Preparing…" : text}
      </button>
      {digest && (
        <span className="small muted" title={digest}>
          {" "}
          ZIP sha256 <code>{digest.slice(0, 12)}…</code>
        </span>
      )}
      <ErrorBox error={act.error} />
    </span>
  );
}
