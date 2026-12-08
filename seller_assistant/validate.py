"""Validation and clean-up of the model's listing text.

Hard problems (wrong shape, unknown category, too-short title or description) raise
ListingInvalid so the caller can retry once with the errors. Fixable problems are fixed here
and reported as `fixes`, which the confidence score and the seller both see.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Literal, Optional

import nh3
from pydantic import BaseModel, ConfigDict, Field, ValidationError

ALLOWED_TAGS = {"p", "ul", "ol", "li", "strong", "em", "br"}
TITLE_MIN, TITLE_MAX = 20, 120
DESC_MIN, DESC_MAX = 80, 5000
KEYWORDS_MIN, KEYWORDS_MAX = 5, 10

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D]")
_PRICE_IN_TEXT = re.compile(r"(₹\s?\d[\d,]*(\.\d+)?|\b(rs\.?|inr)\s?\d[\d,]*|\b\d[\d,]*\s?/-)", re.I)
_CAPS_WORD = re.compile(r"\b[A-Z]{5,}\b")
_SPACES = re.compile(r"\s+")

# Phrases a marketplace listing must not make unless the seller can back them up.
BANNED_PHRASES = [
    (re.compile(r"\b100\s?%\s?(guaranteed|guarantee|safe|original|genuine|pure)\b", re.I), "absolute guarantee"),
    (re.compile(r"\bbest\s+in\s+(india|the\s+world|the\s+market)\b", re.I), "unverifiable 'best in' claim"),
    (re.compile(r"\bnumber\s*(1|one)\b|\b#\s?1\b", re.I), "unverifiable 'number one' claim"),
    (re.compile(r"\b(cures?|heals?|treats?|prevents?)\s+(cancer|diabetes|covid|disease|infections?|"
                r"hair\s?loss|acne|arthritis|blood\s+pressure)\b", re.I), "medical claim"),
    (re.compile(r"\b(clinically|doctor|dermatologist)[\s-]+(proven|tested|approved|recommended)\b", re.I),
     "clinical claim"),
    (re.compile(r"\b(fda|bis|isi|iso|ce|fssai)[\s-]+(approved|certified|marked)\b", re.I), "certification claim"),
    (re.compile(r"\blifetime\s+warranty\b", re.I), "warranty claim"),
]


class ListingInvalid(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class RawListing(BaseModel):
    """Exact shape the model must return (mirrors listing_schema)."""
    model_config = ConfigDict(extra="forbid")
    title: str
    categoryId: str
    description: str
    keywords: list[str]
    positioning: Literal["budget", "value", "mid", "premium"]
    positioningReason: str = Field(max_length=400)


def listing_schema(category_ids: list[str]) -> dict:
    cat: dict = {"type": "string"}
    if category_ids:
        cat["enum"] = category_ids
    return {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "categoryId": cat,
            "description": {"type": "string"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "positioning": {"type": "string", "enum": ["budget", "value", "mid", "premium"]},
            "positioningReason": {"type": "string"},
        },
        "required": ["title", "categoryId", "description", "keywords", "positioning",
                     "positioningReason"],
        "additionalProperties": False,
    }


@dataclass
class CleanListing:
    title: str
    category_id: str
    description: str
    keywords: list[str]
    positioning: str
    positioning_reason: str
    fixes: list[str] = field(default_factory=list)
    content_warnings: list[dict] = field(default_factory=list)


def sanitize_html(raw: str) -> str:
    cleaned = nh3.clean(raw or "", tags=ALLOWED_TAGS, attributes={}, link_rel=None,
                        strip_comments=True)
    cleaned = re.sub(r"<(p|li|strong|em|ul|ol)>\s*</\1>", "", cleaned)
    return cleaned.strip()


def visible_text(fragment: str) -> str:
    return _SPACES.sub(" ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def remove_passage(description: str, quote: str) -> tuple[str, bool]:
    """Remove the list item, or else the sentence, that contains `quote`."""
    if not quote:
        return description, False
    idx = description.lower().find(quote.lower())
    if idx < 0:
        return description, False
    li_start = description.rfind("<li>", 0, idx)
    li_close_before = description.rfind("</li>", 0, idx)
    if li_start >= 0 and li_start > li_close_before:
        end = description.find("</li>", idx)
        if end >= 0:
            return sanitize_html(description[:li_start] + description[end + 5:]), True
    start = max(description.rfind(c, 0, idx) for c in (".", "!", "?", ">"))
    start = start + 1 if start >= 0 else 0
    ends = [e for e in (description.find(c, idx + len(quote)) for c in (".", "!", "?", "<")) if e >= 0]
    end = min(ends) if ends else len(description)
    if end < len(description) and description[end] in ".!?":
        end += 1
    return sanitize_html(description[:start] + description[end:]), True


def _fix_title(title: str, seller_text: str, fixes: list[str]) -> str:
    t = _SPACES.sub(" ", title or "").strip()
    no_emoji = _EMOJI.sub("", t)
    if no_emoji != t:
        fixes.append("Removed emoji from the title.")
        t = _SPACES.sub(" ", no_emoji).strip()
    no_price = _PRICE_IN_TEXT.sub("", t)
    if no_price != t:
        fixes.append("Removed a price from the title.")
        t = _SPACES.sub(" ", no_price).strip(" -|,")
    seller_upper = set(re.findall(r"\b[A-Z]{5,}\b", seller_text or ""))

    def _case(m: re.Match) -> str:
        return m.group(0) if m.group(0) in seller_upper else m.group(0).capitalize()

    cased = _CAPS_WORD.sub(_case, t)
    if cased != t:
        fixes.append("Changed shouting capitals in the title.")
        t = cased
    if len(t) > TITLE_MAX:
        cut = t[:TITLE_MAX].rsplit(" ", 1)[0].rstrip(" -|,")
        fixes.append(f"Shortened the title to {TITLE_MAX} characters.")
        t = cut
    return t


def _fix_keywords(words: list[str], fixes: list[str]) -> list[str]:
    out: list[str] = []
    for w in words or []:
        k = _SPACES.sub(" ", _EMOJI.sub("", str(w))).strip().strip("#,.").lower()
        if 2 <= len(k) <= 40 and k not in out:
            out.append(k)
    if len(out) != len(words or []):
        fixes.append("Removed duplicate or malformed keywords.")
    if len(out) > KEYWORDS_MAX:
        out = out[:KEYWORDS_MAX]
        fixes.append(f"Kept the first {KEYWORDS_MAX} keywords.")
    return out


def apply_banned_phrases(listing: CleanListing, seller_text: str) -> None:
    """Remove banned phrases the seller didn't write themselves."""
    seller = (seller_text or "").lower()
    for pattern, label in BANNED_PHRASES:
        for _ in range(5):
            m = pattern.search(visible_text(listing.description))
            if not m or m.group(0).lower() in seller:
                break
            listing.description, removed = remove_passage(listing.description, m.group(0))
            if not removed:
                break
            listing.content_warnings.append({
                "code": "banned_phrase",
                "message": f"Removed a sentence with an {label}: \"{m.group(0)}\"."})
        m = pattern.search(listing.title)
        if m and m.group(0).lower() not in seller:
            listing.title = _SPACES.sub(" ", pattern.sub("", listing.title)).strip(" -|,")
            listing.content_warnings.append({
                "code": "banned_phrase", "message": f"Removed an {label} from the title."})
        listing.keywords = [k for k in listing.keywords if not pattern.search(k)]


def clean_listing(data: dict, *, category_ids: list[str], seller_text: str) -> CleanListing:
    try:
        raw = RawListing.model_validate(data)
    except ValidationError as exc:
        errs = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors(include_url=False)]
        raise ListingInvalid(errs) from exc

    errors, fixes = [], []
    if category_ids and raw.categoryId not in category_ids:
        errors.append("categoryId must be one of the listed category ids.")
    title = _fix_title(raw.title, seller_text, fixes)
    if len(title) < TITLE_MIN:
        errors.append(f"title must be at least {TITLE_MIN} characters.")
    description = sanitize_html(raw.description)
    if description != raw.description.strip():
        fixes.append("Cleaned the description HTML.")
    text_len = len(visible_text(description))
    if text_len < DESC_MIN:
        errors.append(f"description must have at least {DESC_MIN} characters of text.")
    if text_len > DESC_MAX:
        errors.append(f"description must have at most {DESC_MAX} characters of text.")
    keywords = _fix_keywords(raw.keywords, fixes)
    if len(keywords) < 3:
        errors.append(f"give {KEYWORDS_MIN} to {KEYWORDS_MAX} distinct keywords.")
    if errors:
        raise ListingInvalid(errors)

    listing = CleanListing(title=title, category_id=raw.categoryId, description=description,
                           keywords=keywords, positioning=raw.positioning,
                           positioning_reason=_SPACES.sub(" ", raw.positioningReason).strip(),
                           fixes=fixes)
    apply_banned_phrases(listing, seller_text)
    if len(listing.keywords) < KEYWORDS_MIN:
        listing.content_warnings.append({"code": "few_keywords",
                                         "message": f"Only {len(listing.keywords)} keywords; "
                                                    f"consider adding more."})
    return listing
