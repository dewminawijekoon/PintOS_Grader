"""Stage 5: isolate each student's own work relative to the baseline they started from.

Produces results/students/<sid>/student.diff and results/students/<sid>/changed/ (full copies of
every added or modified .c/.h/.S under the kernel dirs, CRLF-normalized). Plagiarism
and AI-signal stages only look at these files, so Stanford/PKU/JHU starters compare fairly.
"""
from __future__ import annotations

import shutil
import subprocess

from grader.common import (KERNEL_DIRS, ROOT, SOURCE_EXT, base_src, file_hash, iter_files, load_meta, norm_bytes,
                           save_json, student_dir)


def extract(sid: str) -> dict:
    meta = load_meta(sid)
    sdir = student_dir(sid)
    changed_dir = sdir / "changed"
    shutil.rmtree(changed_dir, ignore_errors=True)
    if not meta.get("tree"):
        return {}
    tree, base = ROOT / meta["tree"], base_src(meta["variant"])
    stats = {"added": [], "modified": [], "lines_added": 0, "lines_removed": 0}
    diffs = []
    for d in KERNEL_DIRS:
        if not (tree / d).is_dir():
            continue
        for p in iter_files(tree / d):
            if p.suffix not in SOURCE_EXT:
                continue
            rel = p.relative_to(tree)
            bp = base / rel
            if bp.exists() and file_hash(bp) == file_hash(p):
                continue
            (stats["modified"] if bp.exists() else stats["added"]).append(str(rel))
            t = changed_dir / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(norm_bytes(p.read_bytes()))
            r = subprocess.run(["diff", "-uN", "--strip-trailing-cr", "--label", f"base/{rel}", "--label",
                                f"student/{rel}", str(bp if bp.exists() else "/dev/null"), str(p)],
                               capture_output=True, text=True, errors="replace")
            diffs.append(r.stdout)
            for line in r.stdout.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    stats["lines_added"] += 1
                elif line.startswith("-") and not line.startswith("---"):
                    stats["lines_removed"] += 1
    (sdir / "student.diff").write_text("".join(diffs))
    save_json(sdir / "diffstat.json", stats)
    return stats
