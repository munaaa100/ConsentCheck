"""Content flags for the sampling frame: piracy, betting and adult sites.

Flagged sites stay in the frame; a study reports its results with and without them. A flag comes from keywords in
the domain name or in the home page's title, description, keywords and first heading, and a review file with a
person's decisions overrides the keywords. Body text is not read: a news story about betting is not a betting site."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

FLAGS = ("adult", "betting", "piracy")  # checked in this order; a site gets the first that matches

DOMAIN_PATTERNS = {
    "adult": r"porn|xnxx|xvideo|xhamster|xxx|hentai|sexvid|sexstor|desisex|chudai|callgirl|escortservice",
    "betting": r"satta|matka|casino|betting|1xbet|bet365|betway|parimatch|rajabet|lotus365|10cric|dafabet|melbet|"
               r"mostbet|fun88|gebyar4d|reddybook|reddyanna|laser247|sky247|aviator|rummy|teenpatti|poker|lottery|jackpot|bet\d{2,}",
    "piracy": r"movierulz|filmyzilla|filmywap|tamilrockers|tamilmv|tamilblasters|vegamovie|hdhub4u|bolly4u|9xmovie|"
              r"khatrimaza|movie[sz]?flix|isaimini|kuttymovie|ibomma|mp4movie|skymovie|worldfree4u|extramovie|hdmovie|"
              r"moviesda|filmy4|downloadhub|mkvcinema|katmovie|moviesmod|uhdmovie|yomovie|freemovie|moviezwap|"
              r"jalshamovie|9xflix|todaypk|123movie|fmovie|crackstream|modapk|apkmod",
}

TEXT_PATTERNS = {
    "adult": r"\bporn|\bxxx\b|\bsex (videos?|stor(y|ies)|movies?)\b|\badult (videos?|movies)\b|\bcall ?girls?\b|"
             r"\bescorts? service|\bhentai\b|\bnude (videos?|photos?|pics)\b|"
             r"\bsex videos\b|\badult web ?series\b",
    "betting": r"satta ?(king|matka|result|bazar|satta)|kalyan matka|matka (result|game)|online casino|casino (games?|sites?)|"
               r"betting (id|app|site|exchange|odds|tips)|(online|cricket|sports) betting|sportsbook|\brummy\b|teen ?patti|"
               r"online poker|lottery (result|sambad)|aviator (game|app)|colou?r prediction|"
               r"colou?r trading (game|app)|\b1xbet\b|live casino|slot gacor|teer result",
    "piracy": r"(movies?|web ?series) (free )?download|download [\w ]{0,30}?(movies|web ?series)|\b(480p|720p|1080p)\b|"
              r"\bhdrip\b|\bweb-?dl\b|dual audio|dubbed movies|watch [\w ]{0,30}?(movies|series|serials) online( for)? free|"
              r"\bmod(ded)? apk\b|cracked (apk|software)|\bfilmy ?(zilla|wap|fly)",
}

REVIEW_FIELDS = ["domain", "rule_flag", "matched", "flag", "note"]


def content_flag(domain: str, page_text: str = "") -> tuple[str, str]:
    """(flag, the text that matched), or two empty strings. A domain-name match wins over a page-text match."""
    name = domain.lower().replace("-", "")
    for flag in FLAGS:
        m = re.search(DOMAIN_PATTERNS[flag], name)
        if m:
            return flag, f"domain: {m.group(0)}"
    text = " ".join(page_text.lower().split())
    for flag in FLAGS:
        m = re.search(TEXT_PATTERNS[flag], text)
        if m:
            return flag, f"page: {m.group(0)}"
    return "", ""


def read_pages(path: Path) -> dict[str, str]:
    """Home page headings per domain, from a JSON-lines file with domain, title, description, keywords and h1."""
    out: dict[str, str] = {}
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            out[rec["domain"]] = " | ".join(rec.get(k) or "" for k in ("title", "description", "keywords", "h1"))
    return out


def read_review(path: Path) -> dict[str, str]:
    """Domain to the flag a person decided on; an empty flag clears a keyword match."""
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        if row["flag"] and row["flag"] not in FLAGS:
            raise ValueError(f"{row['domain']}: unknown flag {row['flag']!r}")
    return {row["domain"]: row["flag"] for row in rows}


def flag_rows(rows: list, pages: dict[str, str], review: dict[str, str]) -> list:
    """Set `flag` on frame rows in place and return them."""
    for row in rows:
        row.flag = review[row.domain] if row.domain in review else content_flag(row.domain, pages.get(row.domain, ""))[0]
    return rows
