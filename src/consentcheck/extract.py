"""Main text, headings and language from an HTML page."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

import trafilatura
from bs4 import BeautifulSoup
from lxml import etree

from consentcheck.types import Document

BLOCK_TAGS = {"p", "item", "quote", "code", "row"}
FALLBACK_DROP = ["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"]

SCRIPTS = [  # (language code, first code point, last code point), the Indian scripts we can tell apart
    ("hi", 0x0900, 0x097F),
    ("bn", 0x0980, 0x09FF),
    ("pa", 0x0A00, 0x0A7F),
    ("gu", 0x0A80, 0x0AFF),
    ("or", 0x0B00, 0x0B7F),
    ("ta", 0x0B80, 0x0BFF),
    ("te", 0x0C00, 0x0C7F),
    ("kn", 0x0C80, 0x0CFF),
    ("ml", 0x0D00, 0x0D7F),
    ("ur", 0x0600, 0x06FF),
]
EN_STOPWORDS = {
    "the", "and", "of", "to", "in", "we", "you", "your", "for", "that", "is", "are", "with", "or", "may", "this",
    "our", "as", "by", "on", "be", "from", "us", "will", "any", "not",
}


@dataclass(slots=True)
class Extracted:
    text: str
    headings: list[tuple[int, int, int]] = field(default_factory=list)  # start, end, level
    language: str = "und"
    title: str = ""


def detect_language(text: str) -> str:
    """Script-based guess for Indian scripts, stopword ratio for English; 'und' otherwise.
    A heuristic, good enough to decide whether a page is English or in an Indian script."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "und"
    for code, lo, hi in SCRIPTS:
        if sum(lo <= ord(c) <= hi for c in letters) / len(letters) > 0.3:
            return code
    words = re.findall(r"[a-z]+", text.lower())
    if len(words) >= 5 and sum(w in EN_STOPWORDS for w in words) / len(words) >= 0.12:
        return "en"
    return "und"


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


class _Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        self.headings: list[tuple[int, int, int]] = []

    def add(self, text: str, heading_level: int | None = None) -> None:
        text = _clean(text)
        if not text:
            return
        if self.parts:
            self.parts.append("\n")
            self.length += 1
        start = self.length
        self.parts.append(text)
        self.length += len(text)
        if heading_level:
            self.headings.append((start, self.length, heading_level))

    def result(self) -> tuple[str, list[tuple[int, int, int]]]:
        return "".join(self.parts), self.headings


def _level(rend: str | None) -> int:
    m = re.fullmatch(r"h([1-6])", rend or "")
    return int(m.group(1)) if m else 2


def _from_trafilatura(html: str) -> tuple[str, list[tuple[int, int, int]]] | None:
    xml = trafilatura.extract(
        html, output_format="xml", include_comments=False, include_tables=True, favor_recall=True
    )
    if not xml:
        return None
    root = etree.fromstring(xml.encode("utf-8"))
    main = root.find("main")
    if main is None:
        return None
    b = _Builder()

    def walk(node: etree._Element) -> None:
        for child in node:
            if child.tag == "head":
                b.add("".join(child.itertext()), _level(child.get("rend")))
            elif child.tag in BLOCK_TAGS:
                b.add(" | ".join(_clean("".join(c.itertext())) for c in child) if child.tag == "row" and len(child)
                      else "".join(child.itertext()))
            else:
                walk(child)

    walk(main)
    return b.result()


def _from_soup(html: str) -> tuple[str, list[tuple[int, int, int]]]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(FALLBACK_DROP):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    b = _Builder()
    for el in root.find_all(re.compile(r"^(h[1-6]|p|li|blockquote)$")):
        if el.name == "blockquote" and el.find("p"):
            continue
        if el.name == "li" and el.find(["p", "li"]):
            continue
        b.add(el.get_text(" "), int(el.name[1]) if re.fullmatch(r"h[1-6]", el.name) else None)
    return b.result()


def extract_html(html: str) -> Extracted:
    built = _from_trafilatura(html)
    if built is None or len(built[0]) < 80:
        fallback = _from_soup(html)
        if built is None or len(fallback[0]) > len(built[0]):
            built = fallback
    text, headings = built
    title = ""
    soup = BeautifulSoup(html, "lxml")
    if soup.title and soup.title.string:
        title = _clean(soup.title.string)
    return Extracted(text=text, headings=headings, language=detect_language(text), title=title)


def extract_pdf(data: bytes) -> Extracted:
    """Text of a PDF policy, one paragraph per text block. No headings: a PDF carries no reliable ones."""
    import io

    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages[:200]]
    except Exception:
        return Extracted(text="")
    b = _Builder()
    for page in pages:
        for block in re.split(r"\n\s*\n", page):
            b.add(block.replace("\n", " "))
    text, _ = b.result()
    return Extracted(text=text, headings=[], language=detect_language(text), title="")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_document(domain: str, url: str, kind: str, extracted: Extracted, now: datetime | None = None) -> Document:
    digest = sha256_text(extracted.text)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Document(
        doc_id=f"{domain}-{kind}-{digest[:10]}",
        domain=domain,
        url=url,
        kind=kind,
        language=extracted.language,
        snapshot=None,
        fetched_at=stamp,
        wayback_id=None,
        sha256=digest,
        text=extracted.text,
    )
