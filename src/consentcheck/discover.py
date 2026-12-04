"""Find policy, notice, contact and terms links on a page from anchor text, URL patterns and the footer."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

# kind -> (anchor-text patterns, URL-path patterns); Hindi patterns are plain substrings
KINDS: dict[str, tuple[list[str], list[str]]] = {
    "policy": (
        [r"privacy\s+(policy|statement|notice|policies)", r"^privacy$", r"data\s+protection(\s+policy)?", r"गोपनीयता", r"निजता"],
        [r"privacy", r"data-protection", r"dataprotection"],
    ),
    "notice": (
        [r"(consent|collection|data\s+processing)\s+notice", r"notice\s+at\s+collection", r"सहमति\s+सूचना"],
        [r"consent-notice", r"notice-at-collection"],
    ),
    "contact": (
        [r"grievance", r"data\s+protection\s+officer", r"\bdpo\b", r"contact(\s+us)?", r"शिकायत", r"संपर्क"],
        [r"grievance", r"contact"],
    ),
    "terms": (
        [r"\bterms(\s+(of|and|&)\s+(use|service|conditions))?", r"नियम\s+और\s+शर्तें", r"उपयोग\s+की\s+शर्तें"],
        [r"terms", r"tos\b"],
    ),
}
COMMON_PATHS = ["/privacy-policy", "/privacy", "/privacy-policy/", "/privacy-notice", "/privacypolicy", "/legal/privacy"]
DO_NOT_SELL = re.compile(r"do\s+not\s+sell|your\s+privacy\s+choices|opt[\s-]*out\s+of\s+(sale|sharing)", re.I)
LANG_NAMES = re.compile(r"^(हिन्दी|हिंदी|hindi|english|தமிழ்|తెలుగు|বাংলা|मराठी|ગુજરાતી|ಕನ್ನಡ|മലയാളം|ਪੰਜਾਬੀ|ଓଡ଼ିଆ|اردو)$", re.I)
INDIAN_LANGS = {"hi", "bn", "ta", "te", "mr", "gu", "kn", "ml", "pa", "or", "as", "ur", "ne", "sa", "sd", "ks", "kok", "mai", "mni", "doi", "brx", "sat"}


@dataclass(slots=True)
class Link:
    url: str
    text: str
    kind: str
    score: int
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Discovery:
    links: dict[str, list[Link]]
    site_signals: dict

    def best(self, kind: str) -> Link | None:
        found = self.links.get(kind, [])
        return found[0] if found else None


def _matches(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def discover(html: str, base_url: str) -> Discovery:
    soup = BeautifulSoup(html, "lxml")
    base_host = urlsplit(base_url).netloc.lower().removeprefix("www.")
    anchors = soup.find_all("a", href=True)
    footer_anchors = {id(a) for f in soup.find_all("footer") for a in f.find_all("a", href=True)}
    tail_start = int(len(anchors) * 0.75)
    found: dict[str, dict[str, Link]] = {k: {} for k in KINDS}

    for i, a in enumerate(anchors):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = urljoin(base_url, href).split("#")[0]
        if urlsplit(url).scheme not in ("http", "https"):
            continue
        text = _clean(a.get_text(" ")) or _clean(a.get("title", "") or a.get("aria-label", ""))
        path = urlsplit(url).path.lower()
        in_footer = id(a) in footer_anchors or i >= tail_start
        for kind, (text_pats, url_pats) in KINDS.items():
            reasons = []
            score = 0
            if text and len(text) <= 80 and _matches(text_pats, text):
                score += 3
                reasons.append("anchor text")
            if _matches(url_pats, path):
                score += 2
                reasons.append("URL pattern")
            if score == 0:
                continue
            if in_footer:
                score += 1
                reasons.append("footer")
            host = urlsplit(url).netloc.lower().removeprefix("www.")
            if host == base_host or host.endswith("." + base_host) or base_host.endswith("." + host):
                score += 1
                reasons.append("same site")
            if kind == "policy" and re.search(r"cookie", f"{text} {path}", re.I) and not re.search(r"privacy", f"{text} {path}", re.I):
                continue
            prev = found[kind].get(url)
            if prev is None or score > prev.score:
                found[kind][url] = Link(url, text, kind, score, reasons)

    links = {k: sorted(v.values(), key=lambda link: -link.score) for k, v in found.items()}
    return Discovery(links=links, site_signals=_site_signals(soup, anchors, base_url, links))


def _site_signals(soup: BeautifulSoup, anchors: list, base_url: str, links: dict[str, list[Link]]) -> dict:
    languages: set[str] = set()
    for tag in soup.find_all("link", rel="alternate", hreflang=True):
        code = tag["hreflang"].split("-")[0].lower()
        if code in INDIAN_LANGS:
            languages.add(code)
    html_lang = (soup.html.get("lang") if soup.html else None) or ""
    if html_lang.split("-")[0].lower() in INDIAN_LANGS:
        languages.add(html_lang.split("-")[0].lower())
    switchers = sorted({t for t in (_clean(a.get_text(" ")) for a in anchors) if LANG_NAMES.match(t) and t.lower() != "english"})
    dns = next((a for a in anchors if DO_NOT_SELL.search(_clean(a.get_text(" ")))), None)
    contact = next((l for l in links["contact"] if "grievance" in l.text.lower() or "grievance" in l.url.lower()), None)
    return {
        "policy_link": links["policy"][0].url if links["policy"] else None,
        "grievance_link": contact.url if contact else None,
        "indian_language_hreflang": sorted(languages),
        "indian_language_switchers": switchers,
        "do_not_sell_link": urljoin(base_url, dns["href"]) if dns else None,
    }


def common_policy_urls(base_url: str) -> list[str]:
    parts = urlsplit(base_url)
    root = f"{parts.scheme}://{parts.netloc}"
    return [root + p for p in COMMON_PATHS]
