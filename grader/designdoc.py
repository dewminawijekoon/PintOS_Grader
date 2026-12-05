"""Stage 8: design document (= lab quiz) extraction, checks and manual-marking support.

- Finds the design doc in each submission (DESIGNDOC, .md, .txt, .pdf, .docx).
- Splits it into the standard Pintos P2 questions A1-A4 and B1-B11.
- Flags: missing doc, Project-1 doc, unanswered questions, template left in place.
- Code consistency: identifiers the answers mention must exist in the student's tree.
- Copying between students: shared long paragraphs + JPlag text mode on answers.
- Writes results/designdoc_review.html (one question at a time, all students) and a
  marks template results/designdoc_marks.csv for the TA (never overwritten once present).
"""
from __future__ import annotations

import csv
import hashlib
import html
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from grader.common import (EXTRACTED, RESULTS, ROOT, add_flag, file_hash, is_text, iter_files, load_meta, save_json,
                           student_dir, base_src, VARIANTS)

QUESTIONS = {
    "A1": "Argument passing: new/changed structs, members, globals, typedefs (purpose).",
    "A2": "How argument parsing is implemented; argv[] order; avoiding stack page overflow.",
    "A3": "Why Pintos implements strtok_r() but not strtok().",
    "A4": "Two advantages of the Unix approach (shell separates executable and args).",
    "B1": "System calls: new/changed structs, members, globals, typedefs (purpose).",
    "B2": "How file descriptors are associated with open files; unique per process or OS?",
    "B3": "Code for reading and writing user data from the kernel.",
    "B4": "Min/max page-table inspections for 4096-byte and 2-byte copies; room for improvement.",
    "B5": "Implementation of wait and how it interacts with process termination.",
    "B6": "Handling bad user pointers; freeing resources (locks, buffers) on error.",
    "B7": "exec must not return before load completes; how load status is passed back.",
    "B8": "Parent/child synchronization for wait before/after exit; freeing resources.",
    "B9": "Why user memory access was implemented this way.",
    "B10": "Advantages/disadvantages of the file descriptor design.",
    "B11": "tid_t to pid_t mapping changes and their advantages.",
}
QIDS = list(QUESTIONS)
MARKER_RE = re.compile(r"(?m)^[\s>#*\-_|`]*\(?\b(A[1-4]|B1[01]|B[1-9])\b\)?\s*[:.)\-]")
# Headings that carry the question id, e.g. "---- DATA STRUCTURES (A1) ----".
HEADING_MARKER_RE = re.compile(r"(?m)^[ \t]*-{2,}[^\n]*?\((A[1-4]|B1[01]|B[1-9])\)[^\n]*?-{2,}[ \t]*$")
SECTION_RE = re.compile(r"(?m)^[ \t]*[-=]*[ \t]*(SURVEY QUESTIONS|SYSTEM CALLS|ARGUMENT PASSING)[ \t]*[-=]*[ \t]*$")
SUBSECTION_RE = re.compile(r"(?m)^[ \t]*-{2,}[ \t]*(DATA STRUCTURES|ALGORITHMS|SYNCHRONIZATION|RATIONALE)[ \t]*-{2,}[ \t]*$")
DOC_EXT = (".md", ".txt", ".pdf", ".docx", ".tmpl", "")
IDENT_RE = re.compile(r"`([A-Za-z_]\w{2,})`|\b([a-z]+_[a-z_0-9]+)\b|\bstruct\s+(\w+)")
COMMON_WORDS = {"strtok_r", "tid_t", "pid_t", "off_t", "pagedir_get_page", "is_user_vaddr", "file_deny_write"}


def _baseline_hashes() -> set[str]:
    hs = set()
    for v in VARIANTS:
        root = base_src(v).parent
        for p in iter_files(root):
            if p.suffix in (".md", ".txt", "") and p.stat().st_size < 500_000:
                hs.add(file_hash(p))
    return hs


def _to_text(p: Path) -> str:
    suf = p.suffix.lower()
    try:
        if suf == ".pdf":
            return subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True,
                                  timeout=120, errors="replace").stdout
        if suf == ".docx":
            import docx  # python-docx
            d = docx.Document(str(p))
            parts = [para.text for para in d.paragraphs]
            for t in d.tables:
                for row in t.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
            return "\n".join(parts)
        if is_text(p):
            return p.read_text(errors="replace").replace("\r\n", "\n")
    except Exception as e:  # noqa: BLE001
        return f"__UNREADABLE__ {e!r}"
    return ""


def _score_doc(text: str, name: str) -> int:
    t = text.upper()
    s = 0
    s += 5 * ("ARGUMENT PASSING" in t) + 5 * ("SYSTEM CALLS" in t)
    s += len(set(MARKER_RE.findall(text)))
    s += 3 * ("design" in name.lower())
    return s


def find_doc(sid: str, baseline: set[str]) -> tuple[Path | None, str, list[str]]:
    root = EXTRACTED / sid
    cands = []
    for p in iter_files(root):
        rel = p.relative_to(root)
        if "tests" in rel.parts or p.suffix.lower() not in DOC_EXT or p.stat().st_size > 20_000_000:
            continue
        low = p.name.lower()
        if low.startswith(("readme", "license", "makefile")) or low in ("todo", "changelog"):
            continue
        if p.suffix == "" and "design" not in low and "doc" not in low:
            continue
        if file_hash(p) in baseline:
            continue
        text = _to_text(p)
        # Prefer the document with the most real answers: an untouched template copy next to
        # the student's filled-in doc must not win.
        answered = sum(1 for a in parse_answers(text, strict=True).values() if not _is_empty(a))
        cands.append((_score_doc(text, p.name) + 2 * answered, p, text))
    cands.sort(key=lambda c: c[0], reverse=True)
    others = [str(c[1].relative_to(root)) for c in cands[1:6]]
    if not cands or cands[0][0] < 3:
        return None, "", others
    return cands[0][1], cands[0][2], others


def _strip_question(chunk: str) -> str:
    lines = []
    for l in chunk.splitlines():
        s = l.strip()
        if s.startswith(">>") or re.fullmatch(r"[-=_*#\s]*", s) or re.fullmatch(r"-{2,}\s*[A-Z ]+\s*-{2,}", s):
            continue
        lines.append(l.rstrip())
    return "\n".join(lines).strip()


def parse_answers(text: str, strict: bool = False) -> dict[str, str]:
    """strict: drop the rest of a ">> A1: ..." line (template question text), used only to count real answers."""
    answers: dict[str, str] = {}
    ms = sorted([*MARKER_RE.finditer(text), *HEADING_MARKER_RE.finditer(text)], key=lambda m: m.start())
    # A question id may appear twice (question line + "A1:" answer line): concatenate.
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        qid = m.group(1)
        chunk = text[m.end():end]
        if strict and ">" in m.group(0):
            chunk = chunk.split("\n", 1)[1] if "\n" in chunk else ""
        # Only a template heading on its own line (upper case) ends an answer; prose such as
        # "System calls are fraught..." or "Argument passing is implemented..." must not.
        cut = SECTION_RE.search(chunk)
        if cut:
            chunk = chunk[: cut.start()]
        body = _strip_question(chunk)
        answers[qid] = (answers.get(qid, "") + "\n" + body).strip()
    _section_fallback(text, answers)
    return answers


# Template sections whose answers some students wrote without the "A1:"/"B1:" labels.
SECTION_QUESTIONS = {("ARGUMENT PASSING", "DATA STRUCTURES"): ["A1"], ("ARGUMENT PASSING", "ALGORITHMS"): ["A2"],
                     ("SYSTEM CALLS", "DATA STRUCTURES"): ["B1", "B2"], ("SYSTEM CALLS", "ALGORITHMS"): ["B3"]}


def _section_fallback(text: str, answers: dict[str, str]) -> None:
    """Fill still-empty answers from unlabelled template sections (text before the first labelled question)."""
    secs = list(SECTION_RE.finditer(text))
    for i, sec in enumerate(secs):
        body = text[sec.end(): secs[i + 1].start() if i + 1 < len(secs) else len(text)]
        subs = list(SUBSECTION_RE.finditer(body))
        for j, sub in enumerate(subs):
            chunk = body[sub.end(): subs[j + 1].start() if j + 1 < len(subs) else len(body)]
            mk = MARKER_RE.search(chunk)
            pre = _strip_question(chunk[: mk.start()] if mk else chunk)
            for q in SECTION_QUESTIONS.get((sec.group(1), sub.group(1)), []):
                if _is_empty(answers.get(q, "")) and not _is_empty(pre):
                    answers[q] = pre


def _is_empty(ans: str) -> bool:
    a = re.sub(r"[\s\W_]+", " ", ans).strip().lower()
    return len(a) < 15 or a in ("n a", "na", "none", "todo", "tbd")


def _identifiers(text: str) -> set[str]:
    out = set()
    for m in IDENT_RE.finditer(text):
        w = m.group(1) or m.group(2) or m.group(3)
        if w and w not in COMMON_WORDS:
            out.add(w)
    return out


def _tree_text(sid: str) -> str:
    meta = load_meta(sid)
    if not meta.get("tree"):
        return ""
    tree = ROOT / meta["tree"]
    parts = []
    for d in ("threads", "userprog", "filesys", "lib"):
        for p in (tree / d).rglob("*.[ch]") if (tree / d).is_dir() else []:
            parts.append(p.read_text(errors="replace"))
    return "\n".join(parts)


def analyse(sid: str, baseline: set[str]) -> dict:
    meta = load_meta(sid)
    sdir = student_dir(sid)
    doc, text, others = find_doc(sid, baseline)
    res = {"doc": str(doc.relative_to(EXTRACTED / sid)) if doc else None, "other_candidates": others}
    flags = []
    if not doc:
        flags.append("designdoc_missing")
        res.update(answers={}, missing=QIDS, flags=flags)
    else:
        up = text.upper()
        is_p1 = ("ALARM CLOCK" in up or "PRIORITY SCHEDULING" in up or "PROJECT 1" in up) and "ARGUMENT PASSING" not in up
        if is_p1:
            flags.append("designdoc_project1")
        answers = parse_answers(text)
        missing = [q for q in QIDS if _is_empty(answers.get(q, ""))]
        freeform = len(missing) >= len(QIDS) - 2 and len(text.split()) >= 300
        if is_p1:
            pass
        elif freeform:
            # Report written without the A1..B11 template: keep whole text for marking and copy checks.
            flags.append("designdoc_freeform")
            answers = {"FREEFORM": text.strip()}
        elif len(missing) >= len(QIDS) - 2:
            flags.append("designdoc_unanswered")
        elif missing:
            flags.append("designdoc_incomplete")
        code = _tree_text(sid)
        idents = set()
        for q in ("A1", "B1", "B2", "B3", "B5", "B6", "B7", "B8", "FREEFORM"):
            idents |= _identifiers(answers.get(q, ""))
        absent = sorted(w for w in idents if code and not re.search(r"\b" + re.escape(w) + r"\b", code))
        if idents and len(absent) >= 3 and len(absent) / len(idents) >= 0.3:
            flags.append("designdoc_code_mismatch")
        (sdir / "designdoc.txt").write_text(text)
        res.update(answers=answers, missing=missing, identifiers_checked=len(idents), identifiers_absent=absent,
                   words={q: len(answers.get(q, "").split()) for q in QIDS}, flags=flags)
    save_json(sdir / "designdoc.json", res)
    meta["flags"] = [f for f in meta.get("flags", []) if not f.startswith("designdoc_")] + flags
    meta["designdoc"] = {"doc": res["doc"], "missing": res["missing"], "flags": flags}
    save_json(sdir / "meta.json", meta)
    return res


def _paragraph_copies(docs: dict[str, dict]) -> dict[str, set[str]]:
    seen = defaultdict(set)
    for sid, r in docs.items():
        for q, a in r.get("answers", {}).items():
            for para in re.split(r"\n\s*\n", a):
                words = re.findall(r"[a-z0-9_]+", para.lower())
                if len(words) >= 30:
                    seen[hashlib.sha1(" ".join(words).encode()).hexdigest()].add(sid)
    shared = defaultdict(set)
    for sids in seen.values():
        if len(sids) > 1:
            for s in sids:
                shared[s] |= sids - {s}
    return shared


def _jplag_text(docs: dict[str, dict]) -> dict[str, tuple[float, str]]:
    from grader import plagiarism
    root = RESULTS / "designdoc_plag"
    subs = root / "submissions"
    shutil.rmtree(subs, ignore_errors=True)
    for sid, r in docs.items():
        ans = r.get("answers") or {}
        body = "\n\n".join(f"{q}\n{ans[q]}" for q in QIDS + ["FREEFORM"] if ans.get(q) and not _is_empty(ans[q]))
        if len(body.split()) >= 80:
            (subs / sid).mkdir(parents=True, exist_ok=True)
            (subs / sid / "answers.txt").write_text(body)
    if not subs.exists() or len(list(subs.iterdir())) < 2:
        return {}
    out = plagiarism.run_jplag("text", subs, None, root / "jplag", min_tokens=20)
    best: dict[str, tuple[float, str]] = {}
    for r in plagiarism.read_pairs(out):
        p = plagiarism._norm_pair_row(r)
        if not p or p["max"] is None:
            continue
        mx = p["max"] / 100 if p["max"] > 1 else p["max"]
        for x, y in ((p["a"], p["b"]), (p["b"], p["a"])):
            if mx > best.get(x, (-1, ""))[0]:
                best[x] = (mx, y)
    return best


def write_review(docs: dict[str, dict]) -> None:
    rows = []
    free = [sid for sid in sorted(docs) if "FREEFORM" in (docs[sid].get("answers") or {})]
    if free:
        rows.append("<section id='FREEFORM'><h2>Free-form documents (not using the A1-B11 template)</h2>")
        for sid in free:
            a = docs[sid]["answers"]["FREEFORM"]
            rows.append(f"<details><summary><b>{sid}</b> {html.escape(load_meta(sid).get('name', ''))} "
                        f"<span class='w'>{len(a.split())} words</span></summary><pre>{html.escape(a)}</pre></details>")
        rows.append("</section>")
    for q in QIDS:
        rows.append(f"<section id='{q}'><h2>{q}: {html.escape(QUESTIONS[q])}</h2>")
        for sid in sorted(docs):
            r = docs[sid]
            meta = load_meta(sid)
            a = (r.get("answers") or {}).get(q, "")
            fl = ", ".join(r.get("flags", []))
            cls = "empty" if _is_empty(a) else ""
            rows.append(f"<details class='{cls}'><summary><b>{sid}</b> {html.escape(meta.get('name', ''))} "
                        f"<span class='w'>{len(a.split())} words</span> <span class='f'>{html.escape(fl)}</span>"
                        f"</summary><pre>{html.escape(a) or '<i>(no answer)</i>'}</pre></details>")
        rows.append("</section>")
    nav = " ".join(f"<a href='#{q}'>{q}</a>" for q in (["FREEFORM"] if free else []) + QIDS)
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Design doc review</title>
<style>body{{font:14px system-ui,sans-serif;margin:0 16px;background:#fff;color:#111}}nav{{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ccc}}
nav a{{margin-right:8px}}pre{{white-space:pre-wrap;background:#f6f6f6;padding:8px;border-radius:4px}}
details{{border-bottom:1px solid #eee;padding:4px 0}}.empty summary{{color:#b00}}.w{{color:#666}}.f{{color:#b60;font-size:12px}}
@media (prefers-color-scheme: dark){{body,nav{{background:#161616;color:#ddd}}pre{{background:#222}}}}</style></head>
<body><nav>{nav}</nav><h1>Design document review ({len(docs)} students)</h1>{''.join(rows)}</body></html>"""
    (RESULTS / "designdoc_review.html").write_text(page)


def write_marks_template(sids: list[str]) -> None:
    path = RESULTS / "designdoc_marks.csv"
    if path.exists():
        return  # never overwrite marks the TA may have entered
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "name"] + QIDS + ["designdoc_total", "comment"])
        for sid in sids:
            w.writerow([sid, load_meta(sid).get("name", "")] + [""] * (len(QIDS) + 2))


def run(sids: list[str], jplag: bool = True) -> None:
    baseline = _baseline_hashes()
    docs = {sid: analyse(sid, baseline) for sid in sids}
    shared = _paragraph_copies(docs)
    text_sim = _jplag_text(docs) if jplag else {}
    for sid in sids:
        meta = load_meta(sid)
        sim, other = text_sim.get(sid, (0.0, ""))
        meta["designdoc"].update(shared_paragraphs_with=sorted(shared.get(sid, [])),
                                 text_similarity=round(sim, 3), text_similar_to=other)
        if shared.get(sid) or sim >= 0.6:
            add_flag(meta, "designdoc_copy")
        save_json(student_dir(sid) / "meta.json", meta)
    write_review(docs)
    write_marks_template(sids)
    n = defaultdict(int)
    for r in docs.values():
        for fl in r.get("flags", []):
            n[fl] += 1
    print(f"designdoc: {len(docs)} students; flags: {dict(n)}; copies: {sum(1 for s in shared.values() if s)}")
