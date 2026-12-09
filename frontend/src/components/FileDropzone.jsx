import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatBytes } from "../utils/format";
import { useFxClock, pulseApply } from "../hooks/useFxClock";

const dzPulse = pulseApply(3);

const ALLOWED_EXT = [".pdf", ".docx", ".jpg", ".jpeg", ".png", ".webp", ".tiff", ".tif"];
const ACCEPT = ALLOWED_EXT.join(",");
const ROW_H = 44;
const VIEW_H = 264;

const extOf = (name) => {
  const i = name.lastIndexOf(".");
  return i < 0 ? "" : name.slice(i).toLowerCase();
};
const keyOf = (f) => `${f.name}|${f.size}|${f.lastModified}`;

// Walk a dropped directory tree (Chromium/WebKit entry API) so whole folders can be dropped.
async function readEntry(entry, out) {
  if (entry.isFile) {
    await new Promise((res) => entry.file((f) => { out.push(f); res(); }, res));
  } else if (entry.isDirectory) {
    const reader = entry.createReader();
    for (;;) {
      const batch = await new Promise((res) => reader.readEntries(res, () => res([])));
      if (!batch.length) break;
      for (const e of batch) await readEntry(e, out);
    }
  }
}

async function filesFromDrop(dt) {
  const items = dt.items ? Array.from(dt.items) : [];
  const entries = items.map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)).filter(Boolean);
  if (entries.length) {
    const out = [];
    for (const e of entries) await readEntry(e, out);
    return out;
  }
  return Array.from(dt.files || []);
}

const iconFor = (ext) => (ext === ".pdf" ? "PDF" : ext === ".docx" ? "DOC" : "IMG");

export default function FileDropzone({ files, setFiles, disabled }) {
  const [drag, setDrag] = useState(false);
  const [notice, setNotice] = useState("");
  const [scrollTop, setScrollTop] = useState(0);
  const [filter, setFilter] = useState("");
  const orbRef = useFxClock(dzPulse);
  const inputRef = useRef(null);
  const folderRef = useRef(null);

  const filesRef = useRef(files);
  useEffect(() => {
    filesRef.current = files;
  }, [files]);

  const addFiles = useCallback(
    (incoming) => {
      let skippedType = 0;
      let dupes = 0;
      const seen = new Set(filesRef.current.map(keyOf));
      const fresh = [];
      for (const f of incoming) {
        if (!ALLOWED_EXT.includes(extOf(f.name))) { skippedType++; continue; }
        const k = keyOf(f);
        if (seen.has(k)) { dupes++; continue; }
        seen.add(k);
        fresh.push(f);
      }
      if (fresh.length) setFiles((prev) => [...prev, ...fresh]);
      const parts = [];
      if (skippedType) parts.push(`${skippedType} unsupported file(s) ignored`);
      if (dupes) parts.push(`${dupes} duplicate(s) ignored`);
      setNotice(parts.join(" · "));
    },
    [setFiles]
  );
  const onDrop = async (e) => {
    e.preventDefault();
    setDrag(false);
    if (disabled) return;
    addFiles(await filesFromDrop(e.dataTransfer));
  };

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return q ? files.filter((f) => f.name.toLowerCase().includes(q)) : files;
  }, [files, filter]);

  const totalBytes = useMemo(() => files.reduce((s, f) => s + f.size, 0), [files]);
  const start = Math.max(0, Math.floor(scrollTop / ROW_H) - 4);
  const end = Math.min(shown.length, Math.ceil((scrollTop + VIEW_H) / ROW_H) + 4);
  const slice = shown.slice(start, end);

  const removeFile = (f) => setFiles((prev) => prev.filter((x) => x !== f));

  return (
    <div className="dz-wrap">
      <div
        className={`dropzone ${drag ? "is-drag" : ""} ${disabled ? "is-disabled" : ""}`}
        onDragOver={(e) => { e.preventDefault(); if (!disabled) setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={onDrop}
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-label="Drop resume files here or press Enter to browse"
        onKeyDown={(e) => {
          if ((e.key === "Enter" || e.key === " ") && !disabled) {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onClick={() => !disabled && inputRef.current?.click()}
      >
        <div className="dz-orb" ref={orbRef} aria-hidden="true">
          <svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 16V4" /><path d="M7 9l5-5 5 5" /><path d="M4 16v3a1 1 0 001 1h14a1 1 0 001-1v-3" />
          </svg>
        </div>
        <div className="dz-title">{drag ? "Release to load resumes" : "Drag & drop resumes or whole folders"}</div>
        <div className="dz-sub">
          PDF · DOCX · JPG · PNG · WEBP · TIFF — hundreds or thousands at once
        </div>
        <div className="dz-actions" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="btn" disabled={disabled} onClick={() => inputRef.current?.click()}>
            Browse files
          </button>
          <button type="button" className="btn" disabled={disabled} onClick={() => folderRef.current?.click()}>
            Select folder
          </button>
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          hidden
          accept={ACCEPT}
          onChange={(e) => { addFiles(Array.from(e.target.files || [])); e.target.value = ""; }}
        />
        <input
          ref={folderRef}
          type="file"
          hidden
          webkitdirectory=""
          multiple
          onChange={(e) => { addFiles(Array.from(e.target.files || [])); e.target.value = ""; }}
        />
      </div>

      {notice && <div className="dz-notice" role="status">{notice}</div>}

      {files.length > 0 && (
        <div className="dz-list-card">
          <div className="dz-stats">
            <div className="dz-stat"><b className="mono">{files.length.toLocaleString()}</b><span>files</span></div>
            <div className="dz-stat"><b className="mono">{formatBytes(totalBytes)}</b><span>total</span></div>
            <input
              className="input dz-filter"
              placeholder="Filter list…"
              aria-label="Filter selected files"
              value={filter}
              onChange={(e) => { setFilter(e.target.value); setScrollTop(0); }}
            />
            <button type="button" className="btn btn-danger" disabled={disabled} onClick={() => { setFiles([]); setNotice(""); }}>
              Clear all
            </button>
          </div>
          <div
            className="dz-scroll"
            style={{ height: Math.min(VIEW_H, Math.max(shown.length, 1) * ROW_H) }}
            onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
          >
            <div style={{ height: shown.length * ROW_H, position: "relative" }}>
              {slice.map((f, i) => {
                const ext = extOf(f.name);
                return (
                  <div key={keyOf(f)} className="dz-row" style={{ top: (start + i) * ROW_H, height: ROW_H }}>
                    <span className={`dz-ext ext-${iconFor(ext).toLowerCase()}`}>{iconFor(ext)}</span>
                    <span className="dz-name" title={f.name}>{f.name}</span>
                    <span className="dz-size mono">{formatBytes(f.size)}</span>
                    <button
                      type="button"
                      className="dz-x"
                      aria-label={`Remove ${f.name}`}
                      disabled={disabled}
                      onClick={() => removeFile(f)}
                    >
                      ×
                    </button>
                  </div>
                );
              })}
              {shown.length === 0 && <div className="dz-empty">No files match “{filter}”.</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}



