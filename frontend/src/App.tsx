import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { label } from "./components";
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
  return (
    <div className="banner" data-testid="mode-banner">
      <span className="banner-strong">{system?.data_mode ?? "SYNTHETIC DATA ONLY"}</span>
      <span className={`banner-chip ${ext?.mode === "fixture" ? "" : "banner-chip-warn"}`}>
        Extraction: {ext ? `${ext.mode} — ${ext.label}` : "loading"}
      </span>
      <span className="banner-chip">Gateway: local SafetyOne import simulator (demonstrator contract, not E2B(R3))</span>
      <span className="banner-chip">Prototype — not a validated GxP system</span>
    </div>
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

export default function App() {
  const { me, loading, logout } = useAuth();
  if (loading) return <div className="loading">Loading…</div>;
  if (!me) return <Login />;
  return (
    <div className="shell">
      <Banner />
      <header className="topbar">
        <div className="brand">
          <strong>Safety Operations Hub</strong>
          <span className="muted">Dr. Lukas Brenner · pharmacovigilance intake pilot</span>
        </div>
        <nav>
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}>
              {n.text}
            </NavLink>
          ))}
        </nav>
        <div className="user">
          <span data-testid="current-user">
            {me.display_name} <span className="muted">({label(me.role)})</span>
          </span>
          <button className="btn-ghost" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>
      <main>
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
