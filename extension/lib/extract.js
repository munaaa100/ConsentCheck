// Main text, headings and language from an HTML document. Mirrors the fallback extractor in
// src/consentcheck/extract.py (the Python side prefers trafilatura, which has no browser build).

const DROP = "script, style, noscript, nav, footer, header, aside, form, svg";
const SCRIPTS = [
  ["hi", 0x0900, 0x097f], ["bn", 0x0980, 0x09ff], ["pa", 0x0a00, 0x0a7f], ["gu", 0x0a80, 0x0aff],
  ["or", 0x0b00, 0x0b7f], ["ta", 0x0b80, 0x0bff], ["te", 0x0c00, 0x0c7f], ["kn", 0x0c80, 0x0cff],
  ["ml", 0x0d00, 0x0d7f], ["ur", 0x0600, 0x06ff],
];
const EN_STOPWORDS = new Set(
  "the and of to in we you your for that is are with or may this our as by on be from us will any not".split(" "),
);

export function detectLanguage(text) {
  const letters = [...text].filter((c) => /\p{L}/u.test(c));
  if (!letters.length) return "und";
  for (const [code, lo, hi] of SCRIPTS) {
    const n = letters.filter((c) => c.codePointAt(0) >= lo && c.codePointAt(0) <= hi).length;
    if (n / letters.length > 0.3) return code;
  }
  const words = text.toLowerCase().match(/[a-z]+/g) || [];
  if (words.length >= 5 && words.filter((w) => EN_STOPWORDS.has(w)).length / words.length >= 0.12) return "en";
  return "und";
}

const clean = (s) => s.normalize("NFC").replace(/\s+/g, " ").trim();

export function extractFromDocument(doc) {
  doc.querySelectorAll(DROP).forEach((el) => el.remove());
  const root = doc.querySelector("main") || doc.querySelector("article") || doc.body || doc.documentElement;
  const parts = [];
  const headings = [];
  let length = 0;
  for (const el of root.querySelectorAll("h1, h2, h3, h4, h5, h6, p, li, blockquote")) {
    const tag = el.tagName.toLowerCase();
    if (tag === "blockquote" && el.querySelector("p")) continue;
    if (tag === "li" && el.querySelector("p, li")) continue;
    const text = clean(el.textContent || "");
    if (!text) continue;
    if (parts.length) {
      parts.push("\n");
      length += 1;
    }
    const start = length;
    parts.push(text);
    length += text.length;
    if (/^h[1-6]$/.test(tag)) headings.push([start, length, Number(tag[1])]);
  }
  const text = parts.join("");
  return { text, headings, language: detectLanguage(text), title: clean(doc.title || "") };
}
