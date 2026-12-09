import { useEffect, useState } from "react";
import client from "./api/client";
import "./styles.css";
import DashboardPage from "./pages/DashboardPage";
import ScreeningPage from "./pages/ScreeningPage";
import RankedPage from "./pages/RankedPage";
import CandidateDetailPage from "./pages/CandidateDetailPage";
import ChatbotPage from "./pages/ChatbotPage";
import ResumePrepPage from "./pages/ResumePrepPage";
import AmbientBackground from "./components/AmbientBackground";

const TABS = [
  { id: "dashboard", label: "Dashboard" },
  { id: "screening", label: "Screening" },
  { id: "ranked", label: "Ranked Candidates" },
  { id: "detail", label: "Candidate Detail" },
  { id: "chatbot", label: "Chatbot" },
  { id: "prep", label: "Resume Prep" },
];

// Colors live in styles.css under [data-theme="dark"|"light"]; the toggle just flips the attribute.
const NAV_ICONS = {
  dashboard: "M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z",
  screening: "M12 3l9 4.5v9L12 21l-9-4.5v-9L12 3zm0 4.5v9m-4.5-6.75L12 12l4.5-2.25",
  ranked: "M4 20V10m6 10V4m6 16v-7m6 7H2",
  detail: "M12 12a4 4 0 100-8 4 4 0 000 8zm-8 9a8 8 0 0116 0",
  chatbot: "M21 12a8 8 0 01-11.6 7.1L3 21l1.9-6.4A8 8 0 1121 12z",
  prep: "M14 3H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2V9l-6-6zm0 0v6h6M8 13h8M8 17h5",
};

function NavIcon({ id }) {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={NAV_ICONS[id]} />
    </svg>
  );
}
export default function App() {
  const [activeTab, setActiveTab] = useState("dashboard");
  const [isDark, setIsDark] = useState(() => localStorage.getItem("theme") !== "light");
  // "Reduce effects": off by default; also follows the OS "reduce motion" setting. Turns off blur + all animations.
  const [reduceFx, setReduceFx] = useState(() => localStorage.getItem("reduce_fx") === "1");
  const [osReduce, setOsReduce] = useState(() => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  const fxOff = reduceFx || osReduce;
  const [jobs, setJobs] = useState([]);
  const [activeJobId, setActiveJobId] = useState(null);
  const [selectedResumeId, setSelectedResumeId] = useState(null);

  const refreshJobs = async () => {
    try {
      const res = await client.get("/jobs");
      const list = res.data.jobs || [];
      setJobs(list);
      if (!activeJobId && list.length > 0) {
        setActiveJobId(list[0].job_id);
      }
    } catch {
      // Backend might not be started yet during static view
    }
  };

  useEffect(() => {
    const onVis = () => document.documentElement.classList.toggle("fx-paused", document.hidden);
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  useEffect(() => {
    refreshJobs();
  }, []);

  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return undefined;
    const on = () => setOsReduce(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle("reduce-fx", fxOff);
  }, [fxOff]);

  const toggleReduceFx = () => {
    const next = !reduceFx;
    setReduceFx(next);
    localStorage.setItem("reduce_fx", next ? "1" : "0");
  };

  const toggleTheme = () => {
    const next = !isDark;
    setIsDark(next);
    localStorage.setItem("theme", next ? "dark" : "light");
  };

  const openCandidate = (resumeId) => {
    setSelectedResumeId(resumeId);
    setActiveTab("detail");
  };

  const handleJobCreated = (jobId) => {
    setActiveJobId(jobId);
    refreshJobs();
  };

  return (
    <div className="app-shell" data-theme={isDark ? "dark" : "light"}>
      <AmbientBackground />

      <a href="#main" className="skip-link">Skip to content</a>

      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 2l8.5 5v10L12 22l-8.5-5V7L12 2z" /><circle cx="12" cy="12" r="2.6" />
            </svg>
          </span>
          <span className="brand-name">AI RESUME <b>SCREENER</b></span>
        </div>

        <nav className="nav-tabs" aria-label="Main navigation">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`nav-tab ${activeTab === t.id ? "active" : ""}`}
              aria-current={activeTab === t.id ? "page" : undefined}
              onClick={() => setActiveTab(t.id)}
            >
              <NavIcon id={t.id} />
              <span>{t.label}</span>
            </button>
          ))}
        </nav>

        <div className="header-actions">
          <button
            className={`btn theme-toggle ${fxOff ? "is-on" : ""}`}
            onClick={toggleReduceFx}
            aria-pressed={fxOff}
            disabled={osReduce}
            title={osReduce ? "Your system requests reduced motion" : "Turn off blur and animations (helps on slower machines)"}
          >
            {fxOff ? "Effects: reduced" : "Effects: full"}
          </button>
          <button className="btn theme-toggle" onClick={toggleTheme} title="Toggle dark/light theme" aria-label="Toggle dark/light theme">
            {isDark ? "Light mode" : "Dark mode"}
          </button>
        </div>
      </header>
      <main id="main" className="page-container" key={activeTab}>
        {activeTab === "dashboard" && (
          <DashboardPage
            activeJobId={activeJobId}
            jobs={jobs}
            onSelectJob={setActiveJobId}
            onNavigate={setActiveTab}
          />
        )}
        {activeTab === "screening" && (
          <ScreeningPage
            onJobCreated={handleJobCreated}
            onNavigate={(tab) => {
              refreshJobs();
              setActiveTab(tab);
            }}
          />
        )}
        {activeTab === "ranked" && (
          <RankedPage
            activeJobId={activeJobId}
            jobs={jobs}
            onSelectJob={setActiveJobId}
            onOpenCandidate={openCandidate}
          />
        )}
        {activeTab === "detail" && (
          <CandidateDetailPage
            resumeId={selectedResumeId}
            onBack={() => setActiveTab("ranked")}
          />
        )}
        {activeTab === "chatbot" && (
          <ChatbotPage
            activeJobId={activeJobId}
            jobs={jobs}
            onSelectJob={setActiveJobId}
            onOpenCandidate={openCandidate}
          />
        )}
        {activeTab === "prep" && <ResumePrepPage />}
      </main>
    </div>
  );
}

