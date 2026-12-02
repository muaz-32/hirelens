"""Years of experience, computed in code from date ranges in the *visible* resume text.

The model is never asked "how many years does this person have". A claim like "20 years of
experience" or a hidden line cannot change this number; only employment date ranges count,
overlapping jobs are merged, and education sections are skipped.
"""

from __future__ import annotations

import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(?:(?P<{0}>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+|(?P<{0}n>\d{{1,2}})/)?"
_RANGE = re.compile(
    _MON.format("m1") + r"(?P<y1>(?:19|20)\d{2})\s*(?:-|–|—|to|until)\s*"
    r"(?:(?P<present>present|current|now|today)|" + _MON.format("m2") + r"(?P<y2>(?:19|20)\d{2}))",
    re.I,
)
_EDU = re.compile(r"^\s*(education|academic|certifications?|courses|training)\b", re.I)
_WORK = re.compile(r"^\s*((work |professional |employment )?(experience|history)|employment|career|projects?)\b", re.I)


def _month(m: re.Match[str], key: str) -> int:
    word, num = m.group(key), m.group(key + "n")
    if word:
        return _MONTHS[word[:3].lower()]
    if num and 1 <= int(num) <= 12:
        return int(num)
    return 1 if key == "m1" else 12


def years_of_experience(text: str, today: dt.date | None = None) -> float:
    today = today or dt.date.today()
    now = today.year * 12 + today.month
    intervals: list[tuple[int, int]] = []
    in_education = False
    for line in text.splitlines():
        header = line.strip().lstrip("#*-= ").strip()
        if len(header.split()) <= 4:
            if _EDU.match(header):
                in_education = True
            elif _WORK.match(header):
                in_education = False
        if in_education:
            continue
        for m in _RANGE.finditer(line):
            start = int(m.group("y1")) * 12 + _month(m, "m1")
            end = now if m.group("present") else int(m.group("y2")) * 12 + _month(m, "m2")
            end = min(end, now)
            if end >= start:
                intervals.append((start, end))
    intervals.sort()
    total, cur_s, cur_e = 0, None, None
    for s, e in intervals:
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s + 1
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += cur_e - cur_s + 1
    return round(total / 12, 1)
