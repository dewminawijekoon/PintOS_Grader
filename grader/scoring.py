"""Proportional scoring over several test runs, mirroring tests/make-grade arithmetic.

make-grade: for each rubric set, pct = earned/possible * weight; total = sum(pct).
Here a test's earned points = points * (runs passed / runs executed), so a flaky test
that passes 2 of 3 runs earns 2/3 of its points.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from grader.common import canonical_src

GRADING = "tests/userprog/Grading"
SET_KEYS = {
    "tests/userprog/Rubric.functionality": "functionality",
    "tests/userprog/Rubric.robustness": "robustness",
    "tests/userprog/no-vm/Rubric": "no_vm",
    "tests/filesys/base/Rubric": "filesys_base",
}


@dataclass(frozen=True)
class TestItem:
    test: str  # e.g. tests/userprog/args-none
    points: int
    rubric: str


@dataclass(frozen=True)
class RubricSet:
    path: str
    weight: float
    items: tuple[TestItem, ...]

    @property
    def possible(self) -> int:
        return sum(i.points for i in self.items)


@lru_cache(maxsize=1)
def rubric_sets(src: Path | None = None) -> tuple[RubricSet, ...]:
    src = src or canonical_src()
    sets = []
    for line in (src / GRADING).read_text().splitlines():
        line = line.split("#", 1)[0]
        if not line.strip():
            continue
        m = re.match(r"^\s*(\d+(?:\.\d+)?)%\t(.*)$", line)
        if not m:
            raise ValueError(f"bad Grading line: {line!r}")
        weight, rel = float(m.group(1)), m.group(2).strip()
        d = rel.rsplit("/", 1)[0]
        items = []
        lines = (src / rel).read_text().splitlines()
        for ln in lines[1:]:  # first line is the title
            mm = re.match(r"^(\d+)\t(.*)$", ln)
            if mm:
                items.append(TestItem(f"{d}/{mm.group(2).strip()}", int(mm.group(1)), rel))
        sets.append(RubricSet(rel, weight, tuple(items)))
    return tuple(sets)


def all_tests() -> list[str]:
    return [i.test for s in rubric_sets() for i in s.items]


def score(passes: dict[str, int], runs: int) -> dict:
    """passes: test -> number of runs in which it passed. Returns per-set and total scores."""
    out = {"runs": runs, "sets": {}, "total": 0.0, "total_strict": 0.0, "total_any": 0.0}
    if runs <= 0:
        return out
    for s in rubric_sets():
        earned = sum(i.points * passes.get(i.test, 0) / runs for i in s.items)
        strict = sum(i.points for i in s.items if passes.get(i.test, 0) == runs)
        anyp = sum(i.points for i in s.items if passes.get(i.test, 0) > 0)
        pct = earned / s.possible * s.weight
        key = SET_KEYS.get(s.path, s.path)
        out["sets"][key] = {"earned": round(earned, 3), "possible": s.possible, "weight": s.weight,
                            "pct": round(pct, 3)}
        out["total"] += pct
        out["total_strict"] += strict / s.possible * s.weight
        out["total_any"] += anyp / s.possible * s.weight
    for k in ("total", "total_strict", "total_any"):
        out[k] = round(out[k], 2)
    return out
