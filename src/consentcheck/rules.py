"""M0: the rules baseline. Phrase lists from the checklist matched against sentences.

Matching: text is normalised (NFC, lower case, straight quotes, single spaces). A plain phrase must not
touch an ASCII letter or digit on either side. A phrase starting with "re:" is a regular expression.
The same rules are implemented in extension/lib/rules.js."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from consentcheck.checklist import Group, Item
from consentcheck.types import Segment

METHOD_ID = "M0"
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).translate(_QUOTES).lower()).strip()


@lru_cache(maxsize=None)
def compile_phrase(phrase: str) -> re.Pattern[str]:
    if phrase.startswith("re:"):
        return re.compile(phrase[3:], re.IGNORECASE)
    return re.compile(r"(?<![a-z0-9])" + re.escape(normalise(phrase)) + r"(?![a-z0-9])", re.IGNORECASE)


def group_pattern(group: Group) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{compile_phrase(p).pattern})" for p in group.phrases), re.IGNORECASE)


def match_group(group: Group, segments: list[Segment]) -> list[int]:
    """Indexes of the segments in which any phrase of the group occurs."""
    pattern = group_pattern(group)
    return [i for i, seg in enumerate(segments) if pattern.search(normalise(seg.text))]


def match_item(item: Item, segments: list[Segment]) -> list[list[int]]:
    return [match_group(g, segments) for g in item.groups]
