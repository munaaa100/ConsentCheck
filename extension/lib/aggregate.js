// Sentence matches to item labels. Same rules as src/consentcheck/aggregate.py.
// Manual items are beyond M0 and are reported as unknown.
import { matchItem } from "./rules.js";

const MAX_EVIDENCE_PER_GROUP = 3;

export function labelItem(item, doc, segments) {
  if (item.kind === "manual") return { item_id: item.id, value: "unknown", evidence: [] };
  if (item.kind === "language") {
    const value = item.languages.includes(doc.language) ? "present" : "absent";
    return { item_id: item.id, value, evidence: [] };
  }
  const matches = matchItem(item, segments);
  const anchor = matches[0];
  if (!anchor.length) return { item_id: item.id, value: "absent", evidence: [] };

  const evidence = new Set(anchor.slice(0, MAX_EVIDENCE_PER_GROUP));
  let satisfied = 1;
  for (const hits of matches.slice(1)) {
    const near = hits.filter(
      (h) => item.window === null || item.window === undefined || anchor.some((a) => Math.abs(h - a) <= item.window),
    );
    if (near.length) {
      satisfied++;
      near.slice(0, MAX_EVIDENCE_PER_GROUP).forEach((i) => evidence.add(i));
    }
  }
  const value = satisfied === matches.length ? "present" : "partial";
  const segIds = [...evidence].sort((a, b) => a - b).map((i) => segments[i].seg_id);
  return { item_id: item.id, value, evidence: segIds };
}

export function labelChecklist(checklist, doc, segments) {
  const bySeg = new Map(segments.map((s) => [s.seg_id, s]));
  return checklist.items.map((item) => {
    const lab = labelItem(item, doc, segments);
    return {
      item_id: item.id,
      duty: item.duty,
      duty_type: item.duty_type,
      commencement: item.commencement,
      source: item.source,
      value: lab.value,
      crosswalk: item.crosswalk,
      evidence: lab.evidence.map((id) => {
        const s = bySeg.get(id);
        return { seg_id: id, heading_path: s.heading_path, text: s.text };
      }),
    };
  });
}
