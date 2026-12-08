import { useEffect, useState } from "react";
import client from "./api/client";
import "./styles.css";
import DashboardPage from "./pages/DashboardPage";
import ScreeningPage from "./pages/ScreeningPage";
import RankedPage from "./pages/RankedPage";
import CandidateDetailPage from "./pages/CandidateDetailPage";
import ChatbotPage from "./pages/ChatbotPage";
import ResumePrepPage from "./pages/ResumePrepPage";

const TABS = [
  { id: "dashboard", label: "Dashboard" },
  { id: "screening", label: "Screening" },
  { id: "ranked", label: "Ranked Candidates" },
  { id: "detail", label: "Candidate Detail" },
  { id: "chatbot", label: "Chatbot" },
  { id: "prep", label: "Resume Prep" },
];

const THEME_VARS = {
  dark: {
    "--bg": "#0b0e14",
    "--bg-elevated": "rgba(15, 19, 28, 0.92)",
    "--card": "#141925",
    "--card-hover": "#1b2232",
    "--border": "#273043",
    "--text": "#f1f5f9",
    "--text-muted": "#94a3b8",
    "--accent": "#4f8ef7",
    "--accent-soft": "rgba(79, 142, 247, 0.14)",
    "--accent-border": "rgba(79, 142, 247, 0.45)",
  },
  light: {
    "--bg": "#f4f6fb",
    "--bg-elevated": "rgba(255, 255, 255, 0.92)",
    "--card": "#ffffff",
    "--card-hover": "#f1f5f9",
    "--border": "#dce3ee",
    "--text": "#0f172a",
    "--text-muted": "#64748b",
    "--accent": "#2563eb",
    "--accent-soft": "rgba(37, 99, 235, 0.10)",
    "--accent-border": "rgba(37, 99, 235, 0.35)",
  },
};

export default function App() {
  const [activeTab, setActiveTab] = useState("dashboard");
  const [isDark, setIsDark] = useState(() => localStorage.getItem("theme") !== "light");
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
    refreshJobs();
  }, []);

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

  const themeStyle = isDark ? THEME_VARS.dark : THEME_VARS.light;

  return (
    <div
      className="app-shell"
      style={{
        ...themeStyle,
        background: "var(--bg)",
        color: "var(--text)",
      }}
    >
      <header className="app-header">
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div
            style={{
              width: 10,
              height: 10,
              borderRadius: "50%",
              background: "var(--accent)",
            }}
          />
          <span className="mono" style={{ fontSize: 15, fontWeight: 700, letterSpacing: 1 }}>
            AI RESUME SCREENER
          </span>
        </div>

        <nav className="nav-tabs" aria-label="Main navigation">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`nav-tab ${activeTab === t.id ? "active" : ""}`}
              onClick={() => setActiveTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <button className="btn" onClick={toggleTheme} title="Toggle dark/light theme">
          {isDark ? "Light Mode" : "Dark Mode"}
        </button>
      </header>

      <main className="page-container">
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
