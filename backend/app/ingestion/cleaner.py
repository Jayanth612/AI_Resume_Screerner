"""Text cleaning and OCR post-processing utilities."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import List


BULLET_CHARS = ("•", "●", "▪", "◦", "", "➢", "➣", "➤", "", "–", "—", "·", "□", "■", "❖")
LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u00a0": " ",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\ufeff": "",
}
PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:page\s*\d+(?:\s*(?:of|/)\s*\d+)?|\d+\s*/\s*\d+|-\s*\d+\s*-)\s*$",
    re.IGNORECASE,
)
BROKEN_YEAR_RE = re.compile(r"\b(19|20)[OlI](\d)\b|\b(19|20)(\d)[OlI]\b")


def fix_ocr_artifacts(text: str) -> str:
    """Fix common ligatures, OCR character confusions, and control characters."""
    for src, dst in LIGATURES.items():
        text = text.replace(src, dst)

    text = unicodedata.normalize("NFKC", text)

    # Fix year typos like 2O23 -> 2023 or 202l -> 2021
    text = re.sub(r"\b(19|20)[Oo](\d)\b", r"\g<1>0\2", text)
    text = re.sub(r"\b(19|20)(\d)[Oo]\b", r"\g<1>\g<2>0", text)
    text = re.sub(r"\b(19|20)[lI|](\d)\b", r"\g<1>1\2", text)
    text = re.sub(r"\b(19|20)(\d)[lI|]\b", r"\g<1>\g<2>1", text)

    # Remove stray control chars except newline and tab
    text = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 32)
    return text


def normalize_bullets_and_whitespace(text: str) -> str:
    """Normalize bullets to '- ' and clean excessive horizontal/vertical whitespace."""
    lines = text.splitlines()
    out: List[str] = []
    for raw in lines:
        line = raw.rstrip()
        stripped = line.lstrip()
        if not stripped:
            if out and out[-1] != "":
                out.append("")
            continue

        # Normalize leading bullet symbol
        replaced = False
        for b in BULLET_CHARS:
            if stripped.startswith(b):
                rest = stripped[len(b):].lstrip()
                if rest:
                    line = f"- {rest}"
                    replaced = True
                    break
        if not replaced:
            if re.match(r"^\*\s+", stripped):
                line = f"- {stripped[1:].lstrip()}"
            elif re.match(r"^o\s+[A-Z]", stripped):
                line = f"- {stripped[1:].lstrip()}"
            else:
                line = re.sub(r"[ \t]{2,}", " ", stripped)

        out.append(line)

    # Trim leading/trailing blank lines
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def remove_repeated_headers_footers(pages_text: List[str]) -> List[str]:
    """Remove identical top/bottom lines repeated across >=2 pages and page-number lines."""
    if len(pages_text) <= 1:
        cleaned_single = []
        for page in pages_text:
            kept = [ln for ln in page.splitlines() if not PAGE_NUMBER_RE.match(ln.strip())]
            cleaned_single.append("\n".join(kept))
        return cleaned_single

    top_lines: Counter[str] = Counter()
    bottom_lines: Counter[str] = Counter()
    split_pages = [p.splitlines() for p in pages_text]

    for lines in split_pages:
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if not non_empty:
            continue
        for ln in non_empty[:2]:
            if len(ln) <= 90:
                top_lines[ln] += 1
        for ln in non_empty[-2:]:
            if len(ln) <= 90:
                bottom_lines[ln] += 1

    repeated = {
        ln for ln, cnt in (top_lines + bottom_lines).items()
        if cnt >= max(2, len(pages_text) // 2 + 1)
    }

    result: List[str] = []
    for lines in split_pages:
        kept: List[str] = []
        for ln in lines:
            s = ln.strip()
            if PAGE_NUMBER_RE.match(s):
                continue
            if s in repeated:
                continue
            kept.append(ln)
        result.append("\n".join(kept))
    return result


def merge_broken_lines(text: str) -> str:
    """
    Merge hard-wrapped lines inside paragraphs/bullets while preserving headings,
    blank lines, bullets, and section boundaries.
    """
    lines = text.splitlines()
    if not lines:
        return ""

    merged: List[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            if merged and merged[-1] != "":
                merged.append("")
            continue

        is_bullet = s.startswith("- ") or bool(re.match(r"^\d+\.\s+", s))
        is_short_heading = (
            len(s.split()) <= 4
            and (s.isupper() or s.istitle() or s.endswith(":"))
            and not s.endswith(".")
        )

        if not merged or merged[-1] == "" or is_bullet or is_short_heading:
            merged.append(s)
            continue

        prev = merged[-1]
        # Dehyphenate soft hyphenation at line wrap
        if prev.endswith("-") and len(prev) > 2 and prev[-2].isalpha() and s[0].islower():
            merged[-1] = prev[:-1] + s
            continue

        # Merge if previous line doesn't end with terminal punctuation and current starts lowercase or continuation
        prev_ends_sentence = prev[-1] in ".!?:;"
        curr_looks_continuation = s[0].islower() or s[0] in ",);]"
        if not prev_ends_sentence and curr_looks_continuation:
            merged[-1] = f"{prev} {s}"
        else:
            merged.append(s)

    return "\n".join(merged)


def clean_extracted_text(pages_text: List[str], is_ocr: bool = False) -> str:
    """Full cleaning pipeline over per-page raw strings."""
    processed_pages = []
    for p in pages_text:
        t = fix_ocr_artifacts(p)
        t = normalize_bullets_and_whitespace(t)
        processed_pages.append(t)

    processed_pages = remove_repeated_headers_footers(processed_pages)
    combined = "\n\n".join(p for p in processed_pages if p.strip())
    if is_ocr:
        combined = merge_broken_lines(combined)
    return normalize_bullets_and_whitespace(combined)
