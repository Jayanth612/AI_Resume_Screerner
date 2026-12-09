import { useMemo, useState } from "react";
import { JD_PRESETS, JD_PRESET_CATEGORIES } from "../constants/jdPresets";

/** Searchable, category-grouped gallery of built-in job presets with a short preview.
 *  Calls onPick(preset) when "Use this preset" is clicked. */
export default function JDPresetPicker({ onPick, disabled }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("All");
  const [selectedId, setSelectedId] = useState(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return JD_PRESETS.filter((p) => {
      if (category !== "All" && p.category !== category) return false;
      if (!q) return true;
      return `${p.title} ${p.context} ${p.preview} ${p.location} ${p.category}`.toLowerCase().includes(q);
    });
  }, [query, category]);

  const groups = useMemo(
    () => JD_PRESET_CATEGORIES.map((c) => [c, filtered.filter((p) => p.category === c)]).filter(([, list]) => list.length),
    [filtered]
  );
  const selected = filtered.find((p) => p.id === selectedId) || filtered[0] || null;

  return (
    <div className="preset-wrap">
      <button
        type="button"
        className="btn preset-toggle"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        disabled={disabled}
      >
        ✦ Job presets ({JD_PRESETS.length}) {open ? "▲" : "▼"}
      </button>
      {open && (
        <div className="preset-panel">
          <div className="preset-toolbar">
            <input
              type="search"
              className="preset-search"
              placeholder="Search roles, skills, teams…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search job presets"
            />
            <div className="preset-cats" role="tablist" aria-label="Preset categories">
              {["All", ...JD_PRESET_CATEGORIES].map((c) => (
                <button
                  type="button"
                  key={c}
                  role="tab"
                  aria-selected={category === c}
                  className={`preset-cat ${category === c ? "on" : ""}`}
                  onClick={() => setCategory(c)}
                >
                  {c}
                </button>
              ))}
            </div>
          </div>
          <div className="preset-body">
            <div className="preset-list" role="listbox" aria-label="Built-in job presets">
              {groups.length === 0 && <div className="preset-empty">No presets match “{query}”.</div>}
              {groups.map(([cat, list]) => (
                <div key={cat} className="preset-group">
                  <div className="preset-group-title mono">{cat}</div>
                  {list.map((p) => (
                    <button
                      type="button"
                      role="option"
                      aria-selected={selected?.id === p.id}
                      key={p.id}
                      className={`preset-item ${selected?.id === p.id ? "on" : ""}`}
                      disabled={disabled}
                      onClick={() => setSelectedId(p.id)}
                      onDoubleClick={() => onPick(p)}
                    >
                      <span className="preset-item-title">{p.title}</span>
                      <span className="preset-item-meta">{p.experience.split(" in ")[0].split(" of ")[0]} · {p.location}</span>
                    </button>
                  ))}
                </div>
              ))}
            </div>
            <div className="preset-preview">
              {selected ? (
                <>
                  <div className="preset-preview-cat mono">{selected.category}</div>
                  <div className="preset-preview-title">{selected.title}</div>
                  <div className="preset-preview-text">{selected.preview}</div>
                  <dl className="preset-preview-meta">
                    <div><dt>Location</dt><dd>{selected.location}</dd></div>
                    <div><dt>Experience</dt><dd>{selected.experience}</dd></div>
                  </dl>
                  <div className="preset-preview-text muted">{selected.context}</div>
                  <button
                    type="button"
                    className="btn btn-primary preset-use"
                    disabled={disabled}
                    onClick={() => onPick(selected)}
                  >
                    Use this preset
                  </button>
                  <div className="preset-hint">Fills both job title and description. You can edit them afterwards.</div>
                </>
              ) : (
                <div className="preset-empty">Select a preset to preview it.</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}