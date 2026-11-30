"""Stage 6: plagiarism evidence (local only - no code leaves the machine).

1. JPlag (C mode) over each student's changed files, with all three baselines as base
   code, plus an optional corpus/ of reference solutions compared only against students.
2. Exact-copy detection: changed files identical after stripping comments/whitespace.
Outputs results/plagiarism/{jplag.jplag, pairs.csv, exact_copies.json, top_matches.json}.
"""
from __future__ import annotations

import csv
import hashlib
import re
import shutil
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path

from grader.common import KERNEL_DIRS, RESULTS, ROOT, SOURCE_EXT, VARIANTS, base_src, iter_files, load_meta, save_json, student_dir

JPLAG = ROOT / "tools" / "jplag.jar"
PLAG = RESULTS / "plagiarism"
CORPUS = ROOT / "corpus"  # optional: corpus/<name>/... reference solutions (public / LLM-generated)
COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
MIN_EXACT_LINES = 25


def _strip(code: str) -> str:
    return re.sub(r"\s+", "", COMMENT_RE.sub("", code))


def _added_by_file(diff_text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    cur = None
    for line in diff_text.splitlines():
        if line.startswith("+++ student/"):
            cur = line[len("+++ student/"):]
        elif cur and line.startswith("+") and not line.startswith("+++"):
            out[cur].append(line[1:])
    return out


def exact_copies(sids: list[str]) -> list[dict]:
    """Groups of students whose *added* code in a file is identical (comments/whitespace ignored)."""
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for sid in sids:
        d = student_dir(sid) / "student.diff"
        if not d.exists():
            continue
        for f, added in _added_by_file(d.read_text(errors="replace")).items():
            code = COMMENT_RE.sub("", "\n".join(added))
            if sum(1 for l in code.splitlines() if len(l.strip()) > 3) < MIN_EXACT_LINES:
                continue
            groups[(f, hashlib.sha1(_strip(code).encode()).hexdigest())].append(sid)
    return [{"file": f, "students": s} for (f, _), s in groups.items() if len(s) > 1]


def run_jplag(language: str, roots: Path, base: Path | None, out: Path, old: Path | None = None,
              min_tokens: int | None = None, suffixes: str | None = None) -> Path:
    """Run JPlag and return the directory with the extracted CSV / report."""
    if not JPLAG.exists():
        raise SystemExit(f"{JPLAG} missing - run setup.sh")
    out.mkdir(parents=True, exist_ok=True)
    report = out / "jplag"
    cmd = ["java", "-jar", str(JPLAG), "-M", "RUN", "-l", language, "--csv-export", "--overwrite",
           "-n", "-1", "--match-merging", "-r", str(report), str(roots)]
    if base:
        cmd += ["--bc", str(base)]
    if old and old.exists() and any(old.iterdir()):
        cmd += ["-old", str(old)]
    if min_tokens:
        cmd += ["-t", str(min_tokens)]
    if suffixes:
        cmd += ["-p", suffixes]
    with open(out / "jplag.log", "w") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=False, timeout=3600)
    return out


def read_pairs(out: Path) -> list[dict]:
    """Find JPlag's pairwise CSV (written next to, or inside, the .jplag report)."""
    # JPlag also writes results-anonymous*.csv (numeric ids) - only the named file is wanted.
    csvs = [c for c in out.rglob("results.csv")]
    rep = out / "jplag.jplag"
    if not csvs and rep.exists():
        with zipfile.ZipFile(rep) as z:
            for n in z.namelist():
                if Path(n).name == "results.csv":
                    (out / "results.csv").write_bytes(z.read(n))
            csvs = list(out.glob("results.csv"))
    rows = []
    for c in csvs:
        with open(c, newline="") as f:
            for r in csv.DictReader(f):
                rows.append(r)
    return rows


def _norm_pair_row(r: dict) -> dict | None:
    keys = {k.lower().replace(" ", "").replace("_", ""): v for k, v in r.items() if k}
    a = keys.get("submissionname1") or keys.get("submission1") or keys.get("firstsubmission")
    b = keys.get("submissionname2") or keys.get("submission2") or keys.get("secondsubmission")
    if not a or not b:
        return None
    def f(*names):
        for n in names:
            if n in keys and keys[n] not in ("", None):
                try:
                    return float(keys[n])
                except ValueError:
                    pass
        return None
    avg = f("averagesimilarity", "avgsimilarity", "similarity")
    mx = f("maximumsimilarity", "maxsimilarity")
    return {"a": a, "b": b, "avg": avg, "max": mx if mx is not None else avg}


def build_base() -> Path:
    base = PLAG / "base"
    shutil.rmtree(base, ignore_errors=True)
    for v in VARIANTS:
        for d in KERNEL_DIRS:
            src = base_src(v) / d
            if src.is_dir():
                for p in iter_files(src):
                    if p.suffix in SOURCE_EXT:
                        t = base / v / p.relative_to(base_src(v))
                        t.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(p, t)
    return base


def run(sids: list[str], threshold: float = 0.6) -> None:
    PLAG.mkdir(parents=True, exist_ok=True)
    subs = PLAG / "submissions"
    shutil.rmtree(subs, ignore_errors=True)
    for sid in sids:
        ch = student_dir(sid) / "changed"
        if ch.exists() and any(ch.rglob("*.c")):
            shutil.copytree(ch, subs / sid)
    print(f"plagiarism: {len(list(subs.iterdir()))} students with changed code")

    copies = exact_copies(sids)
    save_json(PLAG / "exact_copies.json", copies)

    out = run_jplag("c", subs, build_base(), PLAG / "code", old=CORPUS, suffixes=".c,.h")
    pairs = [p for r in read_pairs(out) if (p := _norm_pair_row(r))]
    pairs = [p for p in pairs if p["avg"] is not None]
    # JPlag reports similarity either 0-1 or 0-100 depending on version.
    if pairs and max(p["avg"] for p in pairs) > 1.0:
        for p in pairs:
            p["avg"] /= 100
            p["max"] = p["max"] / 100 if p["max"] is not None else None
    # Flag on AVERAGE similarity: "max" is relative to the smaller submission and is
    # inflated when one student changed very little.
    pairs.sort(key=lambda p: p["avg"], reverse=True)
    with open(PLAG / "pairs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["a", "b", "avg", "max"])
        w.writeheader()
        w.writerows(pairs)

    best: dict[str, tuple[float, str]] = {}
    for p in pairs:
        for x, y in ((p["a"], p["b"]), (p["b"], p["a"])):
            if p["avg"] > best.get(x, (-1, ""))[0]:
                best[x] = (p["avg"], y)
    exact_of = defaultdict(set)
    for c in copies:
        for s in c["students"]:
            exact_of[s].update(set(c["students"]) - {s})
    summary = {}
    for sid in sids:
        sim, other = best.get(sid, (0.0, ""))
        summary[sid] = {"max_similarity": round(sim, 3), "similar_to": other,
                        "exact_copy_of": sorted(exact_of.get(sid, []))}
        meta = load_meta(sid)
        flags = [f for f in meta.get("flags", []) if f not in ("plagiarism_high", "exact_copy")]
        if sim >= threshold:
            flags.append("plagiarism_high")
        if exact_of.get(sid):
            flags.append("exact_copy")
        meta["flags"] = flags
        meta["plagiarism"] = summary[sid]
        save_json(student_dir(sid) / "meta.json", meta)
    save_json(PLAG / "summary.json", summary)
    n_flag = sum(1 for s in summary.values() if s["max_similarity"] >= threshold)
    print(f"plagiarism: {len(pairs)} pairs, {n_flag} students >= {threshold:.0%}, {len(copies)} exact-copy groups")
    print(f"  view report: java -jar {JPLAG} -M VIEW {PLAG / 'code' / 'jplag.jplag'}")
