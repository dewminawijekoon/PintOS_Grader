"""Stage 2: locate the PintOS src tree in each submission and detect its base variant.

Variant = the baseline (jhu / pku / stanford) sharing the most byte-identical files
(after CRLF normalisation). Students rarely touch utils/, tests/ or devices/, so the
count is decisive; ties are flagged.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from grader.common import (EXTRACTED, ROOT, VARIANTS, add_flag, base_src, file_hash, iter_files, load_meta,
                           overrides, save_json, student_dir)

REQUIRED_FOR_FULL = ("threads/init.c", "devices/timer.c", "lib/stdio.c", "Makefile.build", "Make.config",
                     "userprog/Make.vars")
PREFERENCE = ("jhu", "pku", "stanford")  # tie-break: class majority first


@lru_cache(maxsize=None)
def baseline_hashes(variant: str) -> dict[str, str]:
    root = base_src(variant)
    return {str(p.relative_to(root)): file_hash(p) for p in iter_files(root)}


def find_trees(sub: Path) -> list[Path]:
    """Directories that contain threads/ and userprog/process.c (excluding tests/ copies)."""
    trees = []
    for p in sub.rglob("process.c"):
        u = p.parent
        if u.name != "userprog" or "tests" in u.parts[len(sub.parts):]:
            continue
        if (u.parent / "threads").is_dir() and ".git" not in u.parts:
            trees.append(u.parent)
    return trees


def signature(tree: Path) -> str:
    h = hashlib.sha1()
    for d in ("userprog", "threads"):
        for p in sorted((tree / d).glob("*.[ch]")):
            h.update(p.name.encode())
            h.update((file_hash(p) or "").encode())
    return h.hexdigest()


def completeness(tree: Path) -> int:
    return sum((tree / f).exists() for f in REQUIRED_FOR_FULL) + (tree / "utils").is_dir() + (tree / "tests").is_dir()


def work_size(tree: Path) -> int:
    return sum(p.stat().st_size for p in (tree / "userprog").glob("*.[ch]"))


def detect_variant(tree: Path) -> tuple[str, dict[str, int], bool]:
    rel_hashes = {str(p.relative_to(tree)): file_hash(p) for p in iter_files(tree)}
    scores = {}
    for v in VARIANTS:
        bh = baseline_hashes(v)
        scores[v] = sum(1 for rel, h in rel_hashes.items() if bh.get(rel) == h)
    best = max(scores.values())
    tied = [v for v in PREFERENCE if scores[v] == best]
    return tied[0], scores, len(tied) > 1 or best == 0


def inspect(sid: str) -> dict:
    meta = load_meta(sid)
    meta["flags"] = [f for f in meta.get("flags", []) if f == "extract_problem"]
    ov = overrides().get(sid, {})
    sub = EXTRACTED / sid
    trees = [ROOT / ov["tree"]] if ov.get("tree") else find_trees(sub)
    meta["trees_found"] = [str(t.relative_to(ROOT)) for t in trees]
    if not trees:
        meta.update(tree=None, variant=None, tree_status="no_code")
        add_flag(meta, "no_code")
        save_json(student_dir(sid) / "meta.json", meta)
        return meta

    sigs = {}
    for t in trees:
        sigs.setdefault(signature(t), []).append(t)
    ranked = sorted(trees, key=lambda t: (completeness(t), work_size(t)), reverse=True)
    if len(sigs) > 1:
        # Different copies: prefer the most complete tree, then the one with most userprog code.
        add_flag(meta, "multiple_trees_differ")
    chosen = ranked[0]

    variant, scores, ambiguous = detect_variant(chosen)
    if ov.get("variant"):
        variant, ambiguous = ov["variant"], False
    full = all((chosen / f).exists() for f in REQUIRED_FOR_FULL)
    status = "full" if full else "partial_overlay"
    if not full:
        add_flag(meta, "partial_overlay")
    if ambiguous:
        add_flag(meta, "variant_ambiguous")
    meta.update(tree=str(chosen.relative_to(ROOT)), variant=variant, variant_scores=scores, tree_status=status,
                multiple_trees=len(trees))
    save_json(student_dir(sid) / "meta.json", meta)
    return meta
