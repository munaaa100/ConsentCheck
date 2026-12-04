// M0 rules baseline. Same matching rules as src/consentcheck/rules.py.

export function normalise(text) {
  return text
    .normalize("NFC")
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/[–—]/g, "-")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();
}

function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function phraseSource(phrase) {
  if (phrase.startsWith("re:")) return phrase.slice(3);
  return "(?<![a-z0-9])" + escapeRegExp(normalise(phrase)) + "(?![a-z0-9])";
}

const cache = new WeakMap();

export function groupRegex(group) {
  if (!cache.has(group)) {
    const phrases = [...group.en, ...(group.hi || [])];
    cache.set(group, new RegExp(phrases.map((p) => `(?:${phraseSource(p)})`).join("|"), "i"));
  }
  return cache.get(group);
}

// Indexes of the segments in which any phrase of the group occurs.
export function matchGroup(group, segments) {
  const re = groupRegex(group);
  const hits = [];
  segments.forEach((seg, i) => {
    if (re.test(normalise(seg.text))) hits.push(i);
  });
  return hits;
}

export function matchItem(item, segments) {
  return item.groups.map((g) => matchGroup(g, segments));
}
