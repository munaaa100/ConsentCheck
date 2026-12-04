"""Sentences with character offsets, grouped under their headings."""

from __future__ import annotations

import re

from consentcheck.types import Segment

TERMINATORS = re.compile(r"""[.!?।]+["')\]”’]*(?=\s)""")
ABBREVIATIONS = {
    "e.g.", "i.e.", "etc.", "mr.", "mrs.", "ms.", "dr.", "inc.", "ltd.", "pvt.", "co.", "no.", "vs.",
    "sec.", "art.", "cl.", "rs.", "approx.", "viz.", "u.s.", "a.m.", "p.m.",
}
MAX_INFERRED_HEADING = 80


def _is_abbreviation(text: str, end: int) -> bool:
    m = re.search(r"(\S+)$", text[:end])
    return bool(m) and m.group(1).lower() in ABBREVIATIONS


def split_sentences(text: str, base: int = 0) -> list[tuple[int, int]]:
    """Spans (start, end) of sentences in `text`, offset by `base`, without surrounding whitespace."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    for m in TERMINATORS.finditer(text):
        if _is_abbreviation(text, m.end()) and m.group(0).startswith("."):
            continue
        spans.append((cursor, m.end()))
        cursor = m.end()
    spans.append((cursor, len(text)))
    out = []
    for s, e in spans:
        piece = text[s:e]
        lead = len(piece) - len(piece.lstrip())
        trail = len(piece) - len(piece.rstrip())
        if s + lead < e - trail:
            out.append((base + s + lead, base + e - trail))
    return out


def infer_headings(text: str) -> list[tuple[int, int, int]]:
    """Fallback when no structure is known: a short line with no closing punctuation, followed by another line."""
    headings = []
    pos = 0
    lines = text.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if (
            stripped
            and len(stripped) <= MAX_INFERRED_HEADING
            and not re.search(r"[.!?:;,।]$", stripped)
            and i + 1 < len(lines)
            and lines[i + 1].strip()
        ):
            start = pos + line.index(stripped)
            headings.append((start, start + len(stripped), 2))
        pos += len(line) + 1
    return headings


def segment(doc_id: str, text: str, headings: list[tuple[int, int, int]] | None = None) -> list[Segment]:
    if headings is None:
        headings = infer_headings(text)
    ordered = sorted(headings)
    segments: list[Segment] = []
    path: list[tuple[int, str]] = []  # (level, heading text)
    pos = 0
    h = 0
    for line in text.split("\n"):
        line_end = pos + len(line)
        while h < len(ordered) and ordered[h][0] < pos:
            h += 1
        level = ordered[h][2] if h < len(ordered) and ordered[h][0] <= line_end and ordered[h][1] <= line_end else None
        if level is not None and line.strip():
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, line.strip()))
        elif line.strip():
            for s, e in split_sentences(line, base=pos):
                segments.append(
                    Segment(
                        doc_id=doc_id,
                        seg_id=f"s{len(segments):04d}",
                        start=s,
                        end=e,
                        heading_path=[name for _, name in path],
                        text=text[s:e],
                    )
                )
        pos = line_end + 1
    return segments
