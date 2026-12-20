import { useEffect } from "react";
import { useLocation, Link, NavLink, Navigate, Route, Routes } from "react-router-dom";
import type { Dict } from "./api";
import { useAuth } from "./auth";
import { label } from "./components";
import { usePolling, useResource } from "./hooks";
import Login from "./pages/Login";
import Operations from "./pages/Operations";
import Intake from "./pages/Intake";
import ItemWorkbench from "./pages/ItemWorkbench";
import Cases from "./pages/Cases";
import CaseDetail from "./pages/CaseDetail";
import Duplicates from "./pages/Duplicates";
import Gateway from "./pages/Gateway";
import Governance from "./pages/Governance";

function Banner() {
  const { system } = useAuth();
  const ext = system?.extraction;
  const environment = ({ "8081": "Presentation", "8082": "Rehearsal", "8083": "Timing study" } as Record<string, string>)[window.location.port] ?? "Local pilot";
  return (
    <div className="banner" data-testid="mode-banner">
      <span className="banner-strong">{environment} · {system?.data_mode ?? "SYNTHETIC DATA ONLY"}</span>
      <span className={`banner-chip ${ext?.mode === "fixture" ? "" : "banner-chip-warn"}`}>
        Extraction: {ext ? `${ext.provider === "local" ? "Deterministic rules" : label(ext.provider)} · ${ext.model ?? ext.local_rules_version ?? "loading model"}` : "status unavailable"}
      </span>
      <span className="banner-chip">Simulator only · Unvalidated prototype</span>
      <details className="banner-details">
        <summary>Environment details</summary>
        <div>Local SafetyOne import simulator · Demonstrator contract, not E2B(R3).</div>
        <div>Prototype — not a validated GxP system; no Part 11 certification claimed.</div>
      </details>
    </div>
  );
}

function AlertSummary() {
  const { me } = useAuth();
  const summary = useResource<Dict>("/api/alerts/summary");
  usePolling(() => void summary.reload(), 30000);
  const s = summary.data;
  if (summary.error) return <span className="alert-chip alert-chip-warn" data-testid="alert-summary">Alert status unavailable</span>;
  if (!s) return <span className="muted small" role="status">Loading alerts…</span>;
  const escalated = me?.role === "supervisor" ? s.escalated_open : 0;
  if (!s.open_for_me && !escalated) {
    return <span className="alert-chip alert-chip-ok" data-testid="alert-summary">No open alerts for you</span>;
  }
  return (
    <Link to="/?alerts=mine#operations-alerts" className={`alert-chip ${s.critical_for_me || escalated ? "alert-chip-danger" : "alert-chip-warn"}`}
          data-testid="alert-summary">
      {s.open_for_me} open alert{s.open_for_me === 1 ? "" : "s"} for you
      {s.critical_for_me ? ` (${s.critical_for_me} critical)` : ""}
      {escalated ? ` · ${escalated} escalated` : ""}
    </Link>
  );
}

const NAV: { to: string; text: string; permission?: string }[] = [
  { to: "/", text: "Operations" },
  { to: "/intake", text: "Intake & triage" },
  { to: "/cases", text: "Cases & medical review" },
  { to: "/duplicates", text: "Duplicates" },
  { to: "/gateway", text: "SafetyOne gateway" },
  { to: "/governance", text: "Audit & governance" },
];

function RouteContext() {
  const { pathname } = useLocation();
  const section = NAV.find(n => n.to !== "/" && pathname.startsWith(n.to));
  useEffect(() => { document.title = `${section?.text ?? "Operations"} · Safety Operations Hub`; }, [section]);
  if (!/\/\d+$/.test(pathname)) return null;
  return <nav className="breadcrumbs" aria-label="Breadcrumb"><Link to="/">Operations</Link><span>/</span><Link to={section?.to ?? "/"}>{section?.text}</Link><span>/ Record review</span></nav>;
}

export default function App() {
  const { me, loading, logout } = useAuth();
  if (loading) return <div className="loading">Loading…</div>;
  if (!me) return <Login />;
  return (
    <div className="shell">
      <a className="skip-link" href="#main-content">Skip to workspace</a>
      <Banner />
      <header className="topbar">
        <div className="brand">
          <strong>Safety Operations Hub</strong>
          <span className="muted">Dr. Lukas Brenner · pharmacovigilance intake pilot</span>
        </div>
        <nav aria-label="Primary navigation">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}>
              {n.text}
            </NavLink>
          ))}
        </nav>
        <div className="user">
          <AlertSummary />
          <span data-testid="current-user">
            {me.display_name} <span className="muted">({label(me.role)})</span>
          </span>
          <button className="btn-ghost" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>
      <main id="main-content" tabIndex={-1}>
        <RouteContext />
        <Routes>
          <Route path="/" element={<Operations />} />
          <Route path="/intake" element={<Intake />} />
          <Route path="/intake/items/:id" element={<ItemWorkbench />} />
          <Route path="/cases" element={<Cases />} />
          <Route path="/cases/:id" element={<CaseDetail />} />
          <Route path="/duplicates" element={<Duplicates />} />
          <Route path="/gateway" element={<Gateway />} />
          <Route path="/governance" element={<Governance />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
