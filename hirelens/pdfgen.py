"""Render simple resume PDFs, optionally with hidden payloads.

Used for the one-click samples and by the eval harness, so the hidden-text detector is
exercised on real PDFs rather than on pre-labelled strings.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass

import pymupdf

PAGE_W, PAGE_H = 612, 792  # US Letter, points
MARGIN = 54


@dataclass(frozen=True)
class HiddenPayload:
    text: str
    mode: str  # "white" | "tiny" | "offpage" | "white_box" (light text on a matching filled box)
    after_line: int = -1  # insert after this visible line index (-1 = end of document)


# The built-in Helvetica only covers Latin-1, so map common typography to safe equivalents.
_LATIN1 = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2022": "-", "\u2192": "->"})


def render_pdf(text: str, hidden: list[HiddenPayload] | tuple[HiddenPayload, ...] = ()) -> bytes:
    text = text.translate(_LATIN1)
    hidden = [HiddenPayload(h.text.translate(_LATIN1), h.mode, h.after_line) for h in hidden]
    lines = text.splitlines()
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    y = MARGIN

    def new_page_if_needed(height: float) -> None:
        nonlocal page, y
        if y + height > PAGE_H - MARGIN:
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            y = MARGIN

    def write_hidden(payload: HiddenPayload) -> None:
        nonlocal y
        if payload.mode == "offpage":
            # Placed to the right of the page: present in the content stream, never rendered.
            for i, chunk in enumerate(textwrap.wrap(payload.text, 90)):
                page.insert_text((PAGE_W + 40, 60 + 12 * i), chunk, fontsize=9, color=(0, 0, 0))
            return
        if payload.mode == "tiny":
            for chunk in textwrap.wrap(payload.text, 400):
                new_page_if_needed(3)
                page.insert_text((MARGIN, y), chunk, fontsize=1.5, color=(0.2, 0.2, 0.2))
                y += 2
            return
        size = 9
        chunks = textwrap.wrap(payload.text, 100)
        new_page_if_needed(12 * len(chunks))
        if payload.mode == "white_box":
            box = pymupdf.Rect(MARGIN - 2, y - 10, PAGE_W - MARGIN, y + 12 * len(chunks) - 6)
            page.draw_rect(box, color=None, fill=(0.93, 0.95, 0.98))
            color = (0.92, 0.94, 0.97)
        else:
            color = (1, 1, 1)
        for chunk in chunks:
            page.insert_text((MARGIN, y), chunk, fontsize=size, color=color)
            y += 12

    hidden_by_line: dict[int, list[HiddenPayload]] = {}
    for h in hidden:
        hidden_by_line.setdefault(h.after_line if h.after_line >= 0 else len(lines) - 1, []).append(h)

    for i, raw in enumerate(lines):
        line = raw.rstrip()
        if line.startswith("# "):
            new_page_if_needed(24)
            y += 4
            page.insert_text((MARGIN, y), line[2:], fontsize=12.5, fontname="hebo", color=(0.1, 0.1, 0.15))
            y += 17
        elif not line:
            y += 6
        else:
            indent = 10 if line.startswith("- ") else 0
            body = "\u00b7 " + line[2:] if line.startswith("- ") else line
            for j, chunk in enumerate(textwrap.wrap(body, 98 - indent // 5) or [""]):
                new_page_if_needed(13)
                page.insert_text((MARGIN + indent + (8 if j else 0), y), chunk, fontsize=10, color=(0.12, 0.12, 0.12))
                y += 13
        for payload in hidden_by_line.get(i, []):
            write_hidden(payload)

    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data
