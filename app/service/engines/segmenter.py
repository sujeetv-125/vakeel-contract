"""Segment contract text into numbered clauses with exact character offsets."""

from __future__ import annotations

from dataclasses import dataclass
import re


# Matches common clause headings at the start of a line:
#   "1. Payment Terms", "12.3 Limitation of Liability",
#   "Section 4(b): Termination", "Clause 5 - Confidentiality",
#   "ARTICLE IV. GOVERNING LAW"
_HEADING_RE = re.compile(
    r"(?m)^[ \t]*"
    r"(?:"
    r"(?P<labeled>(?:Section|Clause|Article)\s+"
    r"(?:\d{1,3}(?:\.\d{1,3}){0,3}(?:\([a-z0-9]{1,3}\))?|[IVXLCM]{1,6}))"
    r"|"
    r"(?P<numbered>\d{1,3}(?:\.\d{1,3}){0,3}(?:\([a-z0-9]{1,3}\))?)(?=[.)\s])"
    r")"
    r"[ \t]*[.):\-–—]?[ \t]*(?P<title>[^\n]{0,120})",
    re.IGNORECASE,
)

# Guard against false heading splits on dates/years like "2026." or bare currency/numbers.
_YEAR_PREFIX_RE = re.compile(r"^(?:19|20)\d{2}$")

MAX_SEGMENT_CHARS = 4_000


@dataclass(frozen=True)
class ContractSegment:
    """One contiguous slice of the contract text."""

    clause_number: str | None
    heading: str | None
    text: str
    start: int
    end: int


def _split_oversized(
    text: str,
    base_offset: int,
    clause_number: str | None,
    heading: str | None,
    max_chars: int = MAX_SEGMENT_CHARS,
) -> list[ContractSegment]:
    """Sub-chunk very long segments on paragraph/whitespace boundaries."""

    if len(text) <= max_chars:
        return [
            ContractSegment(
                clause_number=clause_number,
                heading=heading,
                text=text,
                start=base_offset,
                end=base_offset + len(text),
            )
        ]

    chunks: list[ContractSegment] = []
    pos = 0
    total = len(text)
    while pos < total:
        end = min(pos + max_chars, total)
        if end < total:
            split_at = text.rfind("\n\n", pos, end)
            if split_at <= pos + max_chars // 4:
                split_at = text.rfind("\n", pos, end)
            if split_at <= pos + max_chars // 4:
                split_at = text.rfind(" ", pos, end)
            if split_at > pos:
                end = split_at
        piece = text[pos:end]
        if piece.strip():
            chunks.append(
                ContractSegment(
                    clause_number=clause_number,
                    heading=heading if pos == 0 else None,
                    text=piece,
                    start=base_offset + pos,
                    end=base_offset + end,
                )
            )
        pos = end
        while pos < total and text[pos] in " \t\n":
            pos += 1
    return chunks


def _looks_like_heading(match: re.Match[str]) -> bool:
    labeled = match.group("labeled")
    numbered = match.group("numbered")
    title = (match.group("title") or "").strip()

    if labeled:
        return True
    assert numbered is not None
    if _YEAR_PREFIX_RE.match(numbered):
        return False
    # Require a separator or title after a bare number so stray numbers in tables don't split.
    raw = match.group(0).strip()
    if "." not in raw and ")" not in raw and not title:
        return False
    # Reject lines that look like monetary values (e.g. "100,000" or "5.00%").
    if title.startswith((",", "%")):
        return False
    return True


def segment_contract(
    text: str,
    *,
    max_segment_chars: int = MAX_SEGMENT_CHARS,
) -> list[ContractSegment]:
    """Split contract text into clause segments preserving exact character offsets."""

    matches = [m for m in _HEADING_RE.finditer(text) if _looks_like_heading(m)]
    if not matches:
        return _split_oversized(text, 0, None, None, max_chars=max_segment_chars)

    segments: list[ContractSegment] = []

    preamble_end = matches[0].start()
    preamble = text[:preamble_end]
    if preamble.strip():
        segments.extend(
            _split_oversized(preamble, 0, None, "Preamble", max_chars=max_segment_chars)
        )

    for index, match in enumerate(matches):
        seg_start = match.start()
        seg_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        raw_slice = text[seg_start:seg_end]
        stripped = raw_slice.rstrip()
        if not stripped:
            continue

        clause_number = (match.group("labeled") or match.group("numbered") or "").strip() or None
        raw_title = (match.group("title") or "").strip()
        heading = raw_title[:80] if raw_title else None

        segments.extend(
            _split_oversized(
                stripped,
                seg_start,
                clause_number,
                heading,
                max_chars=max_segment_chars,
            )
        )

    return segments
