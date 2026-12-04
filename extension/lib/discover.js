// Policy, notice, contact and terms links from anchor text, URL patterns and the footer.
// Same patterns and scores as src/consentcheck/discover.py.

const KINDS = {
  policy: [
    [/privacy\s+(policy|statement|notice|policies)/i, /^privacy$/i, /data\s+protection(\s+policy)?/i, /गोपनीयता/, /निजता/],
    [/privacy/i, /data-protection/i, /dataprotection/i],
  ],
  notice: [
    [/(consent|collection|data\s+processing)\s+notice/i, /notice\s+at\s+collection/i, /सहमति\s+सूचना/],
    [/consent-notice/i, /notice-at-collection/i],
  ],
  contact: [
    [/grievance/i, /data\s+protection\s+officer/i, /\bdpo\b/i, /contact(\s+us)?/i, /शिकायत/, /संपर्क/],
    [/grievance/i, /contact/i],
  ],
  terms: [
    [/\bterms(\s+(of|and|&)\s+(use|service|conditions))?/i, /नियम\s+और\s+शर्तें/, /उपयोग\s+की\s+शर्तें/],
    [/terms/i, /\btos\b/i],
  ],
};
const DO_NOT_SELL = /do\s+not\s+sell|your\s+privacy\s+choices|opt[\s-]*out\s+of\s+(sale|sharing)/i;
const LANG_NAMES = /^(हिन्दी|हिंदी|hindi|english|தமிழ்|తెలుగు|বাংলা|मराठी|ગુજરાતી|ಕನ್ನಡ|മലയാളം|ਪੰਜਾਬੀ|ଓଡ଼ିଆ|اردو)$/i;
const INDIAN_LANGS = new Set(
  "hi bn ta te mr gu kn ml pa or as ur ne sa sd ks kok mai mni doi brx sat".split(" "),
);
export const COMMON_PATHS = ["/privacy-policy", "/privacy", "/privacy-policy/", "/privacy-notice", "/privacypolicy", "/legal/privacy"];

const any = (patterns, text) => patterns.some((p) => p.test(text));
const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
const bareHost = (u) => new URL(u).host.toLowerCase().replace(/^www\./, "");

function resolve(href, base) {
  try {
    const u = new URL(href, base);
    u.hash = "";
    return /^https?:$/.test(u.protocol) ? u.toString() : null;
  } catch {
    return null;
  }
}

// anchors: [{ href, text, footer }] in document order.
export function rankLinks(anchors, baseUrl) {
  const baseHost = bareHost(baseUrl);
  const tailStart = Math.floor(anchors.length * 0.75);
  const found = { policy: new Map(), notice: new Map(), contact: new Map(), terms: new Map() };
  anchors.forEach((a, i) => {
    const href = (a.href || "").trim();
    if (!href || /^(#|mailto:|tel:|javascript:)/i.test(href)) return;
    const url = resolve(href, baseUrl);
    if (!url) return;
    const text = clean(a.text);
    const path = new URL(url).pathname.toLowerCase();
    const inFooter = Boolean(a.footer) || i >= tailStart;
    for (const [kind, [textPats, urlPats]] of Object.entries(KINDS)) {
      let score = 0;
      const reasons = [];
      if (text && text.length <= 80 && any(textPats, text)) {
        score += 3;
        reasons.push("anchor text");
      }
      if (any(urlPats, path)) {
        score += 2;
        reasons.push("URL pattern");
      }
      if (score === 0) continue;
      if (inFooter) {
        score += 1;
        reasons.push("footer");
      }
      const host = bareHost(url);
      if (host === baseHost || host.endsWith("." + baseHost) || baseHost.endsWith("." + host)) {
        score += 1;
        reasons.push("same site");
      }
      if (kind === "policy" && /cookie/i.test(`${text} ${path}`) && !/privacy/i.test(`${text} ${path}`)) continue;
      const prev = found[kind].get(url);
      if (!prev || score > prev.score) found[kind].set(url, { url, text, kind, score, reasons });
    }
  });
  const links = {};
  for (const [kind, map] of Object.entries(found)) links[kind] = [...map.values()].sort((a, b) => b.score - a.score);
  return links;
}

export function siteSignals(anchors, links, baseUrl, hreflangs = [], htmlLang = "") {
  const langs = new Set();
  for (const h of hreflangs) {
    const code = String(h).split("-")[0].toLowerCase();
    if (INDIAN_LANGS.has(code)) langs.add(code);
  }
  const lang = String(htmlLang).split("-")[0].toLowerCase();
  if (INDIAN_LANGS.has(lang)) langs.add(lang);
  const switchers = [
    ...new Set(anchors.map((a) => clean(a.text)).filter((t) => LANG_NAMES.test(t) && t.toLowerCase() !== "english")),
  ].sort();
  const dns = anchors.find((a) => DO_NOT_SELL.test(clean(a.text)));
  const grievance = links.contact.find((l) => /grievance/i.test(l.text) || /grievance/i.test(l.url));
  return {
    policy_link: links.policy[0]?.url ?? null,
    grievance_link: grievance?.url ?? null,
    indian_language_hreflang: [...langs].sort(),
    indian_language_switchers: switchers,
    do_not_sell_link: dns ? resolve(dns.href, baseUrl) : null,
  };
}

export function commonPolicyUrls(baseUrl) {
  const u = new URL(baseUrl);
  return COMMON_PATHS.map((p) => `${u.protocol}//${u.host}${p}`);
}
