// Sentences with offsets inside their headings. Same rules as src/consentcheck/segment.py.

const TERMINATORS = /[.!?।]+["')\]”’]*(?=\s)/g;
const ABBREVIATIONS = new Set([
  "e.g.", "i.e.", "etc.", "mr.", "mrs.", "ms.", "dr.", "inc.", "ltd.", "pvt.", "co.", "no.", "vs.",
  "sec.", "art.", "cl.", "rs.", "approx.", "viz.", "u.s.", "a.m.", "p.m.",
]);
const MAX_INFERRED_HEADING = 80;

function isAbbreviation(text, end) {
  const m = /(\S+)$/.exec(text.slice(0, end));
  return Boolean(m) && ABBREVIATIONS.has(m[1].toLowerCase());
}

export function splitSentences(text, base = 0) {
  const spans = [];
  let cursor = 0;
  for (const m of text.matchAll(TERMINATORS)) {
    const end = m.index + m[0].length;
    if (isAbbreviation(text, end) && m[0].startsWith(".")) continue;
    spans.push([cursor, end]);
    cursor = end;
  }
  spans.push([cursor, text.length]);
  const out = [];
  for (const [s, e] of spans) {
    const piece = text.slice(s, e);
    const lead = piece.length - piece.trimStart().length;
    const trail = piece.length - piece.trimEnd().length;
    if (s + lead < e - trail) out.push([base + s + lead, base + e - trail]);
  }
  return out;
}

export function inferHeadings(text) {
  const headings = [];
  let pos = 0;
  const lines = text.split("\n");
  lines.forEach((line, i) => {
    const stripped = line.trim();
    if (
      stripped &&
      stripped.length <= MAX_INFERRED_HEADING &&
      !/[.!?:;,।]$/.test(stripped) &&
      i + 1 < lines.length &&
      lines[i + 1].trim()
    ) {
      const start = pos + line.indexOf(stripped);
      headings.push([start, start + stripped.length, 2]);
    }
    pos += line.length + 1;
  });
  return headings;
}

// headings: [[start, end, level], ...] or undefined to infer them.
export function segment(docId, text, headings) {
  const ordered = [...(headings ?? inferHeadings(text))].sort((a, b) => a[0] - b[0]);
  const segments = [];
  const path = [];
  let pos = 0;
  let h = 0;
  for (const line of text.split("\n")) {
    const lineEnd = pos + line.length;
    while (h < ordered.length && ordered[h][0] < pos) h++;
    const level =
      h < ordered.length && ordered[h][0] <= lineEnd && ordered[h][1] <= lineEnd ? ordered[h][2] : null;
    if (level !== null && line.trim()) {
      while (path.length && path[path.length - 1][0] >= level) path.pop();
      path.push([level, line.trim()]);
    } else if (line.trim()) {
      for (const [s, e] of splitSentences(line, pos)) {
        segments.push({
          doc_id: docId,
          seg_id: `s${String(segments.length).padStart(4, "0")}`,
          start: s,
          end: e,
          heading_path: path.map(([, name]) => name),
          text: text.slice(s, e),
        });
      }
    }
    pos = lineEnd + 1;
  }
  return segments;
}
