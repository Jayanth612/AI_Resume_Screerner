"""Download a small instruct GGUF for the in-process local LLM (no Ollama needed).

    venv\Scripts\python scripts\download_model.py            # Qwen2.5-1.5B-Instruct Q4_K_M (~1.1 GB, default)
    venv\Scripts\python scripts\download_model.py --model 3b # Qwen2.5-3B-Instruct Q4_K_M (~2.1 GB, better quality, ~2x slower)

Files go to backend/models/. The default file name matches LLM_MODEL_PATH in .env.example.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

MODELS = {
    "1.5b": ("Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
    "3b": ("Qwen/Qwen2.5-3B-Instruct-GGUF", "qwen2.5-3b-instruct-q4_k_m.gguf"),
}
DEST = Path(__file__).resolve().parent.parent / "models"


def download(key: str, force: bool = False) -> Path:
    repo, fname = MODELS[key]
    DEST.mkdir(parents=True, exist_ok=True)
    out = DEST / fname
    if out.exists() and out.stat().st_size > 100_000_000 and not force:
        print(f"Already present: {out} ({out.stat().st_size / 1e6:.0f} MB)")
        return out
    url = f"https://huggingface.co/{repo}/resolve/main/{fname}"
    tmp = out.with_suffix(".part")
    print(f"Downloading {url}")
    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done = 0
        with open(tmp, "wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {done / 1e6:7.0f} / {total / 1e6:.0f} MB ({done * 100 // total}%)", end="", flush=True)
    tmp.replace(out)
    print(f"\nSaved {out}")
    if key != "1.5b":
        print(f"Set LLM_MODEL_PATH=models/{fname} in backend/.env to use it.")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", choices=sorted(MODELS), default="1.5b")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    try:
        download(a.model, a.force)
    except Exception as exc:  # noqa: BLE001
        print(f"Download failed: {exc}", file=sys.stderr)
        sys.exit(1)
