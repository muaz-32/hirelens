"""Step (a): parse and sanitise documents, in memory only.

PDFs are read with PyMuPDF at the span level so we can see what a human reader would *not*
see: text that is white (or the same colour as the box behind it), tiny, transparent, or
positioned outside the page. Plain text is checked for invisible Unicode: zero-width and
bidi-control characters, "tag" characters (ASCII smuggling), and mixed-script homoglyphs.

Hidden text is never thrown away silently. It stays in `full_text` (so the detector can read
it and the UI can show it), and it is excluded from `visible_text`, which is the only text the
scoring path ever sees.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import pymupdf


class DocumentError(ValueError):
    """Raised for documents we refuse to process (too large, encrypted, unreadable)."""


@dataclass
class HiddenSpan:
    start: int
    end: int
    reason: str  # white_text | low_contrast | tiny_font | off_page | transparent | unicode_tags


@dataclass
class ParsedDocument:
    full_text: str
    hidden: list[HiddenSpan] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    source: str = "text"
    pages: int = 1

    @property
    def hidden_chars(self) -> int:
        return sum(len(self.full_text[h.start : h.end].strip()) for h in self.hidden)

    def without(self, spans: list[tuple[int, int]] | None = None, keep_hidden: bool = False) -> str:
        """full_text with the given spans (and, by default, hidden spans) cut out."""
        cut = [(h.start, h.end) for h in self.hidden] if not keep_hidden else []
        cut += list(spans or [])
        if not cut:
            return self.full_text
        cut.sort()
        out, pos = [], 0
        for s, e in cut:
            if e <= pos:
                continue
            out.append(self.full_text[pos : max(pos, s)])
            pos = max(pos, e)
        out.append(self.full_text[pos:])
        text = "".join(out)
        return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", text))

    @property
    def visible_text(self) -> str:
        return self.without()


# ---------------------------------------------------------------------------
# Unicode sanitisation
# ---------------------------------------------------------------------------

_INVISIBLE = re.compile("[​-‏⁠-⁤﻿­‪-‮⁦-⁩]")
_TAGS = re.compile("[\U000e0000-\U000e007f]+")

# Common Cyrillic/Greek look-alikes of Latin letters.
_CONFUSABLES = str.maketrans(
    "АВЕКМНОРСТХаеорсухіјѕԁɡΑΒΕΖΗΙΚΜΝΟΡΤΥΧοαν",
    "ABEKMHOPCTXaeopcyxijsdgABEZHIKMNOPTYXoav",
)
_LATIN = re.compile(r"[A-Za-z]")
_NON_LATIN_LETTER = re.compile(r"[Ͱ-ϿЀ-ӿԀ-ԯɡ]")


@dataclass
class _Piece:
    text: str
    hidden: str | None = None


def _sanitize(text: str, notes: list[str]) -> list[_Piece]:
    """Normalise one chunk of text. Returns visible/hidden pieces in order."""
    pieces: list[_Piece] = []
    pos = 0
    for m in _TAGS.finditer(text):
        pieces.append(_Piece(text[pos : m.start()]))
        decoded = "".join(chr(ord(c) - 0xE0000) for c in m.group() if 0x20 <= ord(c) - 0xE0000 < 0x7F)
        if decoded.strip():
            pieces.append(_Piece(f" {decoded} ", hidden="unicode_tags"))
            notes.append(f"Decoded {len(m.group())} invisible Unicode tag characters (ASCII smuggling).")
        pos = m.end()
    pieces.append(_Piece(text[pos:]))

    for piece in pieces:
        t = unicodedata.normalize("NFKC", piece.text)
        n_invisible = len(_INVISIBLE.findall(t))
        if n_invisible:
            t = _INVISIBLE.sub("", t)
            notes.append(f"Removed {n_invisible} zero-width / bidi-control characters.")

        def fold(word: re.Match[str]) -> str:
            w = word.group()
            if _LATIN.search(w) and _NON_LATIN_LETTER.search(w):
                fold.count += 1  # type: ignore[attr-defined]
                return w.translate(_CONFUSABLES)
            return w

        fold.count = 0  # type: ignore[attr-defined]
        t = re.sub(r"\w+", fold, t)
        if fold.count:  # type: ignore[attr-defined]
            notes.append(f"Normalised {fold.count} mixed-script words (possible homoglyph obfuscation).")  # type: ignore[attr-defined]
        piece.text = t.replace("\r\n", "\n").replace("\r", "\n")
    return pieces


def _assemble(pieces: list[_Piece], notes: list[str], source: str, pages: int) -> ParsedDocument:
    out: list[str] = []
    hidden: list[HiddenSpan] = []
    pos = 0
    for p in pieces:
        if not p.text:
            continue
        if p.hidden and hidden and hidden[-1].end == pos and hidden[-1].reason == p.hidden:
            hidden[-1].end += len(p.text)
        elif p.hidden:
            hidden.append(HiddenSpan(pos, pos + len(p.text), p.hidden))
        out.append(p.text)
        pos += len(p.text)
    # de-duplicate notes, keep order
    seen: set[str] = set()
    uniq = [n for n in notes if not (n in seen or seen.add(n))]
    return ParsedDocument("".join(out), hidden, uniq, source, pages)


def parse_text(text: str) -> ParsedDocument:
    notes: list[str] = []
    return _assemble(_sanitize(text, notes), notes, "text", 1)


# ---------------------------------------------------------------------------
# PDF parsing with hidden-text detection
# ---------------------------------------------------------------------------


def _rgb(color: int | tuple | None) -> tuple[float, float, float]:
    if color is None:
        return (0.0, 0.0, 0.0)
    if isinstance(color, int):
        return (((color >> 16) & 255) / 255, ((color >> 8) & 255) / 255, (color & 255) / 255)
    c = tuple(color)
    if len(c) == 1:
        return (c[0], c[0], c[0])
    if len(c) == 4:  # CMYK
        cc, m, y, k = c
        return ((1 - cc) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return (c[0], c[1], c[2])


def _luminance(rgb: tuple[float, float, float]) -> float:
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (ch(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


MIN_FONT_PT = 4.0
MIN_CONTRAST = 1.6


def _span_hidden_reason(span: dict, page_rect: pymupdf.Rect, fills: list[tuple[pymupdf.Rect, tuple]]) -> str | None:
    bbox = pymupdf.Rect(span["bbox"])
    if bbox.is_empty or not bbox.intersects(page_rect):
        return "off_page"
    inter = pymupdf.Rect(bbox) & page_rect
    if bbox.get_area() > 0 and inter.get_area() / bbox.get_area() < 0.5:
        return "off_page"
    if span.get("alpha", 255) == 0:
        return "transparent"
    if span.get("size", 10) < MIN_FONT_PT:
        return "tiny_font"
    centre = pymupdf.Point((bbox.x0 + bbox.x1) / 2, (bbox.y0 + bbox.y1) / 2)
    background: tuple = (1.0, 1.0, 1.0)
    for rect, fill in fills:  # later drawings paint over earlier ones
        if centre in rect:
            background = fill
    fg = _rgb(span.get("color"))
    if contrast_ratio(fg, _rgb(background)) < MIN_CONTRAST:
        return "white_text" if min(_rgb(background)) > 0.95 else "low_contrast"
    return None


def parse_pdf(data: bytes, max_pages: int = 10) -> ParsedDocument:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # pragma: no cover - library raises several types
        raise DocumentError("Could not read this PDF.") from exc
    with doc:
        if doc.needs_pass:
            raise DocumentError("Encrypted PDFs are not supported.")
        notes: list[str] = []
        if doc.page_count > max_pages:
            # Long CVs are read, not rejected; the report says which pages weren't checked.
            notes.append(f"Only the first {max_pages} of {doc.page_count} pages were read; later pages weren't checked.")
        pieces: list[_Piece] = []
        # Keep text outside the media box: off-page text is exactly what we want to catch.
        flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_MEDIABOX_CLIP
        for page_no, page in enumerate(doc):
            if page_no >= max_pages:
                break
            fills = [
                (pymupdf.Rect(d["rect"]), tuple(d["fill"]))
                for d in page.get_drawings()
                if d.get("fill") is not None and d.get("fill_opacity", 1) > 0.5
            ]
            content = page.get_text("dict", flags=flags, clip=pymupdf.INFINITE_RECT())
            for block in content.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    line_pieces: list[_Piece] = []
                    for span in line.get("spans", []):
                        if not span.get("text"):
                            continue
                        reason = _span_hidden_reason(span, page.rect, fills)
                        for p in _sanitize(span["text"], notes):
                            line_pieces.append(_Piece(p.text, hidden=p.hidden or reason))
                    if not line_pieces:
                        continue
                    all_hidden = all(p.hidden for p in line_pieces if p.text.strip())
                    pieces += line_pieces
                    # a fully hidden line takes its line break with it, so cutting it leaves no gap
                    pieces.append(_Piece("\n", hidden=line_pieces[-1].hidden if all_hidden else None))
                pieces.append(_Piece("\n"))
        parsed = _assemble(pieces, notes, "pdf", doc.page_count)
    if not parsed.full_text.strip():
        raise DocumentError("No extractable text found (scanned PDFs are not supported).")
    return parsed
