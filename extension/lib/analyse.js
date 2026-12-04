// HTML in, DPDP report out. Needs a DOM (DOMParser), so it runs in the side panel, not the service worker.
import { extractFromDocument } from "./extract.js";
import { segment } from "./segment.js";
import { labelChecklist } from "./aggregate.js";

export const DISCLAIMER = "Checks what the text says. Not legal advice.";

export function analyseDocument(domDocument, checklist, url) {
  const ext = extractFromDocument(domDocument);
  const docId = `${new URL(url).host}-policy`;
  const doc = { doc_id: docId, language: ext.language, text: ext.text };
  const segments = segment(docId, ext.text, ext.headings);
  return {
    url,
    language: ext.language,
    title: ext.title,
    characters: ext.text.length,
    segments: segments.length,
    items: labelChecklist(checklist, doc, segments),
    method: "M0",
    checklist_version: `${checklist.version} (${checklist.status})`,
    disclaimer: DISCLAIMER,
  };
}

export function analyseHtml(html, checklist, url) {
  const dom = new DOMParser().parseFromString(html, "text/html");
  return analyseDocument(dom, checklist, url);
}
