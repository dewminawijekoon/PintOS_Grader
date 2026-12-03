"""Stage 8b: cluster students who share code or design-doc text, for a grouped review.

Union-find over every pairwise link the earlier stages found:
- identical added code in a file      results/plagiarism/exact_copies.json
- JPlag code similarity >= threshold  results/plagiarism/pairs.csv (average similarity)
- design-doc shared paragraphs        meta.designdoc.shared_paragraphs_with
- design-doc JPlag text similarity    meta.designdoc.text_similarity / text_similar_to
Writes results/groups.json and meta["group"] (G1, G2, ... largest first).
"""
from __future__ import annotations

import csv
from collections import defaultdict

from grader.common import RESULTS, load_json, load_meta, save_json, student_dir

PLAG = RESULTS / "plagiarism"


class _UF:
    def __init__(self):
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        self.p[self.find(a)] = self.find(b)


def run(sids: list[str], threshold: float = 0.6) -> list[dict]:
    known = set(sids)
    uf = _UF()
    evidence: list[tuple[set[str], str]] = []

    def link(members: set[str], why: str) -> None:
        members &= known
        if len(members) < 2:
            return
        first, *rest = sorted(members)
        for m in rest:
            uf.union(first, m)
        evidence.append((members, why))

    for c in load_json(PLAG / "exact_copies.json", []) or []:
        link(set(c["students"]), f"identical added code in {c['file']}: {', '.join(sorted(c['students']))}")
    if (PLAG / "pairs.csv").exists():
        with open(PLAG / "pairs.csv", newline="") as f:
            for r in csv.DictReader(f):
                avg = float(r["avg"] or 0)
                if avg >= threshold:
                    link({r["a"], r["b"]}, f"code similarity (JPlag avg) {avg:.0%}: {r['a']} ↔ {r['b']}")
    for sid in sids:
        dd = load_meta(sid).get("designdoc", {}) or {}
        for o in dd.get("shared_paragraphs_with", []):
            if sid < o:
                link({sid, o}, f"design doc shares identical paragraphs: {sid} ↔ {o}")
        sim, o = dd.get("text_similarity") or 0, dd.get("text_similar_to") or ""
        if o and sim >= threshold:
            link({sid, o}, f"design doc text similarity {sim:.0%}: {sid} ↔ {o}")

    clusters: dict[str, set[str]] = defaultdict(set)
    for members, _ in evidence:
        for m in members:
            clusters[uf.find(m)].add(m)
    ordered = sorted(clusters.values(), key=lambda s: (-len(s), sorted(s)[0]))
    groups = []
    for i, members in enumerate(ordered, 1):
        ev = sorted({why for ms, why in evidence if ms <= members})
        groups.append({"id": f"G{i}", "members": sorted(members), "evidence": ev})
    gid = {m: g["id"] for g in groups for m in g["members"]}
    for sid in sids:
        meta = load_meta(sid)
        if gid.get(sid):
            meta["group"] = gid[sid]
        else:
            meta.pop("group", None)
        save_json(student_dir(sid) / "meta.json", meta)
    save_json(RESULTS / "groups.json", groups)
    print(f"groups: {len(groups)} clusters covering {len(gid)} students; sizes "
          f"{[len(g['members']) for g in groups]}")
    return groups
