"""Stage 10: final marks, student feedback and the Moodle grading-worksheet upload.

Weighting: code 50 (tests), design doc 40, screenshots 10 (marked by others, manual column).

sheet   -> results/moodle/marks_sheet.csv   one row per student. Manual columns (screenshots_10,
           penalty_pct, penalty_on, penalty_reason) are kept when the sheet is regenerated.
           suggested_penalty / suggested_on come from the copy evidence; never applied by themselves.
upload  -> results/moodle/moodle_upload.csv the Moodle "grading worksheet" with Grade and
           Feedback comments filled; students not ready (screenshot mark missing, penalty
           undecided for a copy-group member) are left untouched and listed in held.csv.

Feedback is generated from templates (no LLM): only lost marks are explained, plus one
constructive remark chosen by mark band and the weakest area.
"""
from __future__ import annotations

import csv
import hashlib
import html
import re
from collections import defaultdict
from pathlib import Path

from grader import scoring
from grader.common import RESULTS, SID_RE, load_json, load_meta, student_dir
from grader.designdoc import QIDS
from grader.test_hints import AREA_OF, AREAS, TESTS, short

MOODLE = RESULTS / "moodle"
SHEET = MOODLE / "marks_sheet.csv"
MANUAL = ["screenshots_10", "penalty_pct", "penalty_on", "penalty_reason"]
COLS = ["student_id", "name", "moodle_id", "group", "code_50", "doc_40", "screenshots_10", "suggested_penalty",
        "suggested_on", "penalty_pct", "penalty_on", "penalty_reason", "final_100", "status", "feedback"]
CORE_FILES = ("userprog/process.c", "userprog/syscall.c")
MAX_WORDS = 120


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _test_value() -> dict[str, float]:
    """Marks (out of the 50 code marks) each rubric test is worth."""
    val = {}
    for s in scoring.rubric_sets():
        for i in s.items:
            val[i.test] = i.points / s.possible * s.weight * 0.5
    return val


def _failure(sid: str, test: str, runs: int) -> str:
    """First informative line of the test's .result in the first run where it failed."""
    for r in range(1, max(runs, 1) + 1):
        p = student_dir(sid) / "runs" / f"run{r}" / (test + ".result")
        if not p.exists():
            continue
        lines = p.read_text(errors="replace").splitlines()
        if not lines or lines[0].strip() == "PASS":
            continue
        body = [l.rstrip() for l in lines[1:] if l.strip()]
        text = "\n".join(body)
        if "failed to match" in text:
            diff = text.split("Differences in", 1)[-1].splitlines()[1:]
            for l in diff:
                if l.startswith("+ "):
                    return f"unexpected output “{l[2:].strip()[:90]}”"
                if l.startswith("- "):
                    return f"missing output “{l[2:].strip()[:90]}”"
            return "output did not match the expected output"
        return body[0][:120] if body else "failed with no output"
    return "did not run (time-out or crash)"


def _build_error(sid: str) -> str:
    log = student_dir(sid) / "runs" / "build.log"
    if not log.exists():
        return ""
    for line in log.read_text(errors="replace").splitlines():
        if re.search(r"\berror\b", line, re.I):
            line = re.sub(r"^.*?/src/|^\.\./(\.\./)?", "", line.strip())
            return line[:160]
    return ""


def _copy_evidence(sid: str, exact: list[dict]) -> tuple[int | None, str]:
    """Suggested penalty (30/50/80) and where it applies, from the copy evidence."""
    meta = load_meta(sid)
    if not meta.get("group"):
        return None, ""
    pl = meta.get("plagiarism", {}) or {}
    dd = meta.get("designdoc", {}) or {}
    files = [c["file"] for c in exact if sid in c["students"]]
    sim = pl.get("max_similarity") or 0
    code_ev = bool(files) or sim >= 0.6
    doc_ev = bool(dd.get("shared_paragraphs_with")) or (dd.get("text_similarity") or 0) >= 0.6
    core = any(f in CORE_FILES for f in files)
    if core and doc_ev and len(files) >= 2:
        pct = 80
    elif core or sim >= 0.8:
        pct = 50
    else:
        pct = 30
    on = "all" if code_ev and doc_ev else "code" if code_ev else "doc"
    return pct, on


REMARKS = {
    "top_clean": [
        "Excellent work: a complete, robust implementation and a clear design document.",
        "Very well done. This is a thorough implementation, well documented.",
        "Outstanding submission. Everything required works and is well explained.",
    ],
    "top": [
        "Excellent work overall. Revisiting {area} would make it complete.",
        "Very well done. Only {area} needs a second look.",
        "Strong submission. Tighten up {area} and it would be full marks.",
    ],
    "good": [
        "Solid work. The main thing to revisit is {area}.",
        "Good implementation overall; {area} is where most marks were lost, so focus there.",
        "A good submission. Strengthen {area} before moving on to the next project.",
    ],
    "fair": [
        "A reasonable start, but {area} needs more work. Re-read that part of the Pintos user-programs "
        "documentation and run make check before submitting.",
        "Parts of the project work, but {area} needs attention. Test each system call with make check as you go.",
    ],
    "low": [
        "Much of the required functionality is not working yet. Start with {area}, and run make check "
        "before submitting.",
        "Most tests did not pass. Focus first on {area}; working through the tests one by one with make check helps.",
    ],
    "build": [
        "Always do a clean build (make clean, then make) and run the tests before submitting: "
        "one compile error stops every test.",
    ],
    "stretch": [
        "As a next step, try validating user memory with the page-fault method; it is faster and good "
        "preparation for virtual memory.",
        "As a next step, look at how your fd and child bookkeeping would extend to multithreaded processes.",
    ],
}


def _pick(key: str, sid: str, **kw) -> str:
    opts = REMARKS[key]
    i = int(hashlib.sha1((sid + key).encode()).hexdigest(), 16) % len(opts)
    return opts[i].format(**kw)


def _code_lines(sid: str, res: dict, val: dict[str, float], detail: bool,
                max_areas: int = 3, causes: int = 3) -> tuple[list[str], dict[str, float]]:
    status = res.get("status")
    if status == "NO_CODE":
        return ["No Pintos source code was found in the submission, so no tests could run."], {"code": 50}
    if not res.get("build_ok"):
        err = _build_error(sid)
        return [f"The kernel did not compile, so no tests could run{': ' + err if err else '.'}"], {"build": 50}
    runs = res.get("runs") or 1
    passes = res.get("passes", {})
    lost = {t: val[t] * (1 - passes.get(t, 0) / runs) for t in val if passes.get(t, 0) < runs}
    if not lost:
        return [], {}
    by_area = defaultdict(float)
    for t, v in lost.items():
        by_area[AREA_OF.get(short(t), "files")] += v
    lines = []
    if len(lost) <= 3 and detail:
        seen = set()
        for t in sorted(lost, key=lambda t: -lost[t]):
            n = short(t)
            a = AREA_OF.get(n, "files")
            p = passes.get(t, 0)
            what = TESTS.get(n, n)
            msg = _failure(sid, t, runs)
            if p:
                line = (f"Test {n} ({what}) passed in only {p} of {runs} runs, which suggests a race condition: "
                        f"{msg}.")
            else:
                line = f"Test {n} ({what}) failed: {msg}."
            if a not in seen:
                line += f" Likely cause: {AREAS[a]['cause']}"
                seen.add(a)
            lines.append(line)
    else:
        areas = sorted(by_area, key=lambda a: -by_area[a])
        for i, a in enumerate(areas[:max_areas]):
            ts = [t for t in lost if AREA_OF.get(short(t), "files") == a]
            ex = max(ts, key=lambda t: lost[t])
            flaky = sum(1 for t in ts if passes.get(t, 0))
            fl = f" ({flaky} only some runs)" if flaky else ""
            line = (f"{len(ts)} {AREAS[a]['label']} test{'s' if len(ts) > 1 else ''} failed{fl}, "
                    f"e.g. {short(ex)}: {_failure(sid, ex, runs)}.")
            if i < causes:
                line += f" Likely cause: {AREAS[a]['cause']}"
            lines.append(line)
        if len(areas) > max_areas:
            lines.append("Also lost marks in: " + ", ".join(AREAS[a]["label"] for a in areas[max_areas:]) + ".")
    return lines, dict(by_area)


def _doc_lines(sid: str, marks: dict, max_reasons: int) -> tuple[list[str], float]:
    row = marks.get(sid, {})
    if not row:
        return [], 0.0
    reasons = {r.get("reason") for r in row.values() if r.get("source") == "auto"}
    lost = [q for q in QIDS if row.get(q, {}).get("score", 2) < 2]
    if len(lost) == len(QIDS) and reasons and len(reasons) == 1 and all(row[q]["source"] == "auto" for q in QIDS):
        return [f"Design document: {reasons.pop()}."], 40.0
    if not lost:
        return [], 0.0
    parts = [f"{q} ({row[q]['score']}/2): {row[q].get('reason', '').rstrip('.')}" for q in lost[:max_reasons]]
    rest = lost[max_reasons:]
    if parts:
        line = "Design document: " + "; ".join(parts) + (f"; also {', '.join(rest)}" if rest else "") + "."
    else:
        line = "Design document: marks lost on " + ", ".join(f"{q} ({row[q]['score']}/2)" for q in rest) + "."
    return [line], sum(2 - row[q]["score"] for q in lost) / 30 * 40


def _penalty_line(pct: float, on: str) -> str:
    part = {"code": "the code part", "doc": "the design-document part"}.get(on, "the code and design-document parts")
    what = {"code": "your code is substantially identical to another submission",
            "doc": "your design document is substantially identical to another submission"}.get(
        on, "your code and design document are substantially identical to another submission")
    return f"A {pct:g}% academic-integrity penalty was applied to {part} because {what}."


def feedback(sid: str, res: dict, marks: dict, val: dict, pct_of_90: float,
             penalty: tuple[float, str] | None) -> list[str]:
    ladder = ((True, 5, 3, 3), (True, 3, 3, 2), (False, 3, 3, 2), (False, 2, 3, 1), (False, 1, 2, 1),
              (False, 0, 2, 1), (False, 0, 2, 0))
    for detail, max_reasons, max_areas, causes in ladder:
        code, code_areas = _code_lines(sid, res, val, detail, max_areas, causes)
        doc, doc_lost = _doc_lines(sid, marks, max_reasons)
        paras = code + doc
        if penalty:
            paras.append(_penalty_line(*penalty))
        if "build" in code_areas:
            remark = _pick("build", sid)
        else:
            worst = max(code_areas, key=code_areas.get) if code_areas else None
            area = "the design document" if doc_lost > sum(code_areas.values()) else (
                AREAS[worst]["label"] if worst in AREAS else "the failing tests")
            if pct_of_90 >= 90:
                remark = _pick("top_clean", sid) + " " + _pick("stretch", sid) if not (code or doc) else \
                    _pick("top", sid, area=area)
            elif pct_of_90 >= 75:
                remark = _pick("good", sid, area=area)
            elif pct_of_90 >= 50:
                remark = _pick("fair", sid, area=area)
            else:
                remark = _pick("low", sid, area=area)
        paras.append(remark)
        if sum(len(p.split()) for p in paras) <= MAX_WORDS:
            break
    return paras


def _read_sheet() -> dict[str, dict]:
    if not SHEET.exists():
        return {}
    with open(SHEET, newline="", encoding="utf-8-sig") as f:
        return {r["student_id"]: r for r in csv.DictReader(f)}


def build_sheet(sids: list[str]) -> dict[str, dict]:
    MOODLE.mkdir(parents=True, exist_ok=True)
    old = _read_sheet()
    marks = load_json(RESULTS / "marking" / "marks.json", {}) or {}
    exact = load_json(RESULTS / "plagiarism" / "exact_copies.json", []) or []
    val = _test_value()
    rows = {}
    for sid in sids:
        meta = load_meta(sid)
        res = load_json(student_dir(sid) / "results.json", {}) or {}
        total = (res.get("score") or {}).get("total") or 0.0
        drow = marks.get(sid, {})
        doc30 = sum(drow[q]["score"] for q in QIDS if q in drow) if drow else 0
        code50, doc40 = round(total * 0.5, 2), round(doc30 / 30 * 40, 2)
        sp, son = _copy_evidence(sid, exact)
        man = {k: (old.get(sid, {}).get(k) or "").strip() for k in MANUAL}
        pct = _num(man["penalty_pct"])
        on = man["penalty_on"] or son or "all"
        c_eff = code50 * (1 - pct / 100) if pct and on in ("code", "all") else code50
        d_eff = doc40 * (1 - pct / 100) if pct and on in ("doc", "all") else doc40
        shots = _num(man["screenshots_10"])
        held = []
        if shots is None:
            held.append("screenshot mark missing")
        if meta.get("group") and man["penalty_pct"] == "":
            held.append(f"copy group {meta['group']}: penalty not decided (enter 0 for none)")
        final = round(c_eff + d_eff + (shots or 0), 2)
        paras = feedback(sid, res, marks, val, (code50 + doc40) / 90 * 100, (pct, on) if pct else None)
        rows[sid] = {
            "student_id": sid, "name": meta.get("name", ""), "moodle_id": meta.get("moodle_id", ""),
            "group": meta.get("group", ""), "code_50": code50, "doc_40": doc40, **man,
            "suggested_penalty": sp or "", "suggested_on": son, "penalty_on": man["penalty_on"] or (son if pct else ""),
            "final_100": final if shots is not None else "", "status": "ready" if not held else "held: " + "; ".join(held),
            "feedback": "\n".join(paras),
        }
    with open(SHEET, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for sid in sorted(rows):
            w.writerow(rows[sid])
    n_ready = sum(1 for r in rows.values() if r["status"] == "ready")
    words = sorted(len(r["feedback"].split()) for r in rows.values())
    print(f"marks sheet: {len(rows)} students, {n_ready} ready, {len(rows) - n_ready} held -> {SHEET}")
    print(f"  feedback words: median {words[len(words) // 2]}, max {words[-1]}; preview -> {write_preview(rows)}")
    return rows


def write_preview(rows: dict[str, dict]) -> Path:
    """results/moodle/preview.html: every student's marks, status and feedback as Moodle will show it."""
    cards = []
    for sid in sorted(rows):
        r = rows[sid]
        st = r["status"]
        cls = "ready" if st == "ready" else "held"
        pen = (f"penalty {r['penalty_pct']}% on {r['penalty_on'] or 'all'}" if r["penalty_pct"] else
               f"suggested penalty {r['suggested_penalty']}% on {r['suggested_on']}" if r["suggested_penalty"] else "")
        fin = r["final_100"] if r["final_100"] != "" else f"{float(r['code_50']) + float(r['doc_40']):.2f} + screenshots"
        grp = f" <span class='g'>{r['group']}</span>" if r["group"] else ""
        text = " ".join(f"{r['name']} {sid} {r['group']} {st} {r['feedback']}".split()).lower()
        cards.append(
            f"<div class='card {cls}' data-t='{html.escape(text)}'>"
            f"<div class='h'><b>{sid}</b> {html.escape(r['name'])}"
            f"{grp}"
            f"<span class='m'>code {r['code_50']}/50 · doc {r['doc_40']}/40 · screenshots "
            f"{r['screenshots_10'] or '–'}/10 · <b>final {fin}</b></span></div>"
            f"<div class='st'>{html.escape(st)}{' · ' + html.escape(pen) if pen else ''}</div>"
            f"<div class='fb'>{_html(r['feedback'].split(chr(10)))}</div>"
            f"<div class='m'>{len(r['feedback'].split())} words</div></div>")
    n_ready = sum(1 for r in rows.values() if r["status"] == "ready")
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Moodle feedback preview</title>
<style>body{{font:14px system-ui,sans-serif;margin:0 16px;background:#fff;color:#111}}
header{{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ccc}}
.card{{border:1px solid #ddd;border-left:5px solid #2a9d4b;border-radius:6px;margin:10px 0;padding:8px 12px;max-width:900px}}
.card.held{{border-left-color:#d08a00}}.h .m{{float:right}}.m{{color:#666;font-size:12px}}.st{{font-size:12px;color:#a35d00;margin:2px 0}}
.card.ready .st{{color:#2a7d3b}}.g{{background:#ece6ff;border-radius:4px;padding:0 5px;font-size:12px}}.fb p{{margin:6px 0}}
input{{padding:4px;width:300px}}
@media (prefers-color-scheme: dark){{body,header{{background:#161616;color:#ddd}}.card{{border-color:#333}}.m{{color:#999}}.g{{background:#3a3160}}}}</style></head>
<body><header><b>Moodle feedback preview</b> · {len(rows)} students, {n_ready} ready, {len(rows) - n_ready} held ·
<input placeholder='search id, name, test, group, "held"...' oninput='f(this.value)'>
<label><input type='checkbox' style='width:auto' onchange='g(this.checked)'> copy groups only</label></header>
{''.join(cards)}
<script>function f(q){{q=q.toLowerCase();for(const c of document.querySelectorAll('.card'))c.hidden=!c.dataset.t.includes(q)}}
function g(on){{for(const c of document.querySelectorAll('.card'))c.hidden=on&&!c.querySelector('.g')}}</script></body></html>"""
    out = MOODLE / "preview.html"
    out.write_text(page)
    return out


def _html(paras: list[str]) -> str:
    return "".join(f"<p>{html.escape(p)}</p>" for p in paras if p)


def upload(sids: list[str], worksheet: Path) -> None:
    rows = build_sheet(sids)
    with open(worksheet, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        fields = rd.fieldnames or []
        sheet = list(rd)
    for col in ("Grade", "Maximum grade", "Feedback comments"):
        if col not in fields:
            raise SystemExit(f"{worksheet}: no '{col}' column - is this the Moodle grading worksheet?")
    by_mid = {r["moodle_id"]: s for s, r in rows.items() if r["moodle_id"]}
    held, done, unmatched = [], 0, []
    seen = set()
    for r in sheet:
        sid = None
        inst = (r.get("Institution") or "").strip().upper()
        if inst in rows:
            sid = inst
        else:
            m = re.search(r"Participant\s+(\d+)", r.get("Identifier", ""))
            sid = by_mid.get(m.group(1)) if m else None
            if not sid:
                m2 = SID_RE.search(r.get("Full name", "") + " " + r.get("Email address", "").upper())
                sid = m2.group(1) if m2 and m2.group(1) in rows else None
        if not sid:
            unmatched.append(r.get("Full name", r.get("Identifier", "")))
            continue
        seen.add(sid)
        row = rows[sid]
        if row["status"] != "ready":
            held.append((sid, row["name"], row["status"]))
            continue
        mx = _num(r.get("Maximum grade")) or 100.0
        r["Grade"] = f"{float(row['final_100']) / 100 * mx:.2f}"
        r["Feedback comments"] = _html(row["feedback"].split("\n"))
        done += 1
    out = MOODLE / "moodle_upload.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(sheet)
    with open(MOODLE / "held.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "name", "reason"])
        w.writerows(held)
    missing = sorted(set(rows) - seen)
    print(f"moodle upload: {done} graded, {len(held)} held, {len(unmatched)} worksheet rows without a submission "
          f"here, {len(missing)} graded students not in the worksheet -> {out}")
    if unmatched:
        print("  no submission found for:", "; ".join(unmatched[:10]))
    if missing:
        print("  not in worksheet:", " ".join(missing))
