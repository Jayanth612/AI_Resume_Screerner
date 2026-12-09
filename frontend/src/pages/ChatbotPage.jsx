import { useEffect, useRef, useState } from "react";
import client from "../api/client";
import { ScoreBadge } from "../components/ScoreVisuals";

/**
 * Resume text often contains bullets that were stored with the wrong encoding (e.g. "¢", "*®", "Â·", a lone "e").
 * Show them as a proper bullet so citations read naturally.
 */
const MOJIBAKE_BULLET = /[¢®▪►◆■●○·•]|\*\s*®|Â[·•¢]|(?:(?<=\s)|^)e(?=\s+[A-Z])/g;
function cleanChatText(text) {
  if (!text) return text;
  return String(text)
    .replace(/\*\s*®/g, "•")
    .replace(/Â[·•¢]/g, "•")
    .replace(MOJIBAKE_BULLET, "•")
    .replace(/(•\s*){2,}/g, "• ");
}

const STARTER_PROMPTS = [
  "Top 5 candidates for this job",
  "Who has Python and more than 2 years of experience?",
  "Pick 1 best candidate and explain why",
  "Who built microservices or caching systems?",
];

export default function ChatbotPage({ activeJobId, jobs, onSelectJob, onOpenCandidate }) {
  const [sessionId] = useState(() => {
    const existing = localStorage.getItem("chat_session_id");
    if (existing) return existing;
    const id = "SESS_" + Math.random().toString(36).slice(2, 10).toUpperCase();
    localStorage.setItem("chat_session_id", id);
    return id;
  });

  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [lastIntent, setLastIntent] = useState("");
  const threadRef = useRef(null);

  // Keep the newest message (and its citation chips) in view inside the thread's own scroll area.
  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, sending]);

  useEffect(() => {
    client
      .get(`/chat/history/${encodeURIComponent(sessionId)}`)
      .then((res) => setMessages(res.data.history || []))
      .catch(() => {});
  }, [sessionId]);

  const sendMessage = async (text) => {
    const q = (text ?? input).trim();
    if (!q || sending) return;
    setSending(true);
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: q, citations: [] }]);

    try {
      const res = await client.post("/chat/ask", {
        session_id: sessionId,
        question: q,
        job_id: activeJobId || null,
      });
      setLastIntent(res.data.intent);
      setMessages(res.data.history || []);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: err?.response?.data?.detail || "Chat request failed.", citations: [] },
      ]);
    } finally {
      setSending(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700 }}>SQLite-Grounded Recruiting Chatbot</h1>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            Routes structured queries to SQL aggregations and open-ended queries to FTS5 + embedding retrieval. Every claim cites candidate IDs and numbers.
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {lastIntent && (
            <span className="pill" style={{ background: "var(--accent-soft)", color: "var(--accent)" }}>
              Route: {lastIntent}
            </span>
          )}
          <select
            className="select"
            style={{ width: 220 }}
            value={activeJobId || ""}
            onChange={(e) => onSelectJob(e.target.value || null)}
          >
            <option value="">All Jobs</option>
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {(j.title || j.job_id).slice(0, 28)} ({j.candidate_count})
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Starter Chips */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {STARTER_PROMPTS.map((p) => (
          <button key={p} className="btn" style={{ fontSize: 12 }} onClick={() => sendMessage(p)}>
            {p}
          </button>
        ))}
      </div>

      {/* Chat Thread */}
      <div className="card chat-thread" ref={threadRef}>
        {messages.length === 0 ? (
          <div style={{ color: "var(--text-muted)", textAlign: "center", marginTop: 100, fontSize: 13 }}>
            Ask about top candidates, skill/experience filters, candidate comparisons, rejection reasons, or project details.
          </div>
        ) : (
          messages.map((m, idx) => (
            <div
              key={idx}
              style={{
                alignSelf: m.role === "user" ? "flex-end" : "flex-start",
                maxWidth: "82%",
                background: m.role === "user" ? "linear-gradient(135deg, var(--accent), var(--accent-2))" : "var(--bg)",
                color: m.role === "user" ? "var(--on-accent)" : "var(--text)",
                border: m.role === "user" ? "none" : "1px solid var(--border)",
                borderRadius: 12,
                padding: "12px 14px",
                fontSize: 13,
                lineHeight: 1.55,
              }}
            >
              <div className="chat-text">{cleanChatText(m.content)}</div>
              {m.citations?.length > 0 && (
                <div className="chat-citations">
                  {m.citations.map((c) => (
                    <button
                      key={c.resume_id}
                      onClick={() => onOpenCandidate(c.resume_id)}
                      className="btn chat-citation"
                      title={`Open ${c.candidate_name || c.resume_id}`}
                    >
                      <span>{c.candidate_name || c.resume_id}</span>
                      <span className="mono" style={{ color: "var(--text-muted)" }}>({c.resume_id})</span>
                      {c.score != null && <ScoreBadge score={c.score} />}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ))
        )}
      </div>

      {/* Input Bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          sendMessage();
        }}
        style={{ display: "flex", gap: 10 }}
      >
        <input
          className="input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a question over analyzed resumes (e.g., 'compare Alice and Bob', 'why was RES_... rejected?')..."
        />
        <button className="btn btn-primary" type="submit" disabled={sending || !input.trim()}>
          {sending ? "Thinking..." : "Ask"}
        </button>
      </form>
    </div>
  );
}

