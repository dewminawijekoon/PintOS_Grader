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
        "suggested_on", "penalty_pct", "penalty_on", "penalty_reason", "build_fix", "final_100", "status", "feedback"]
CORE_FILES = ("userprog/process.c", "userprog/syscall.c")
MAX_WORDS = 140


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


NUM = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def _n(k: int) -> str:
    return NUM[k] if k < len(NUM) else str(k)


def _and(xs: list[str]) -> str:
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _failure(sid: str, test: str, runs: int) -> str:
    """How the test failed, as a phrase that follows the test name ("... failed with `...`")."""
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
            for l in text.split("Differences in", 1)[-1].splitlines()[1:]:
                if l.startswith("+ "):
                    return f"printed `{l[2:].strip()[:90]}` where the expected output differs"
                if l.startswith("- "):
                    return f"never printed `{l[2:].strip()[:90]}`"
            return "printed output that did not match the expected output"
        if body:
            b = body[0].strip()
            if b.lower().startswith("kernel panic"):
                return f"crashed the kernel (`{b[:110]}`)"
            if "timed out" in b.lower() or "timeout" in b.lower():
                return "did not finish before the time limit"
            return f"failed with `{b[:110]}`"
        return "failed without printing anything"
    return "did not finish (the run timed out or crashed)"


def _build_error(sid: str) -> str:
    log = student_dir(sid) / "runs" / "build.log"
    if not log.exists():
        return ""
    for line in log.read_text(errors="replace").splitlines():
        if re.search(r"\berror\b", line, re.I):
            line = re.sub(r"^.*?/src/|^(\.\./)+", "", line.strip())
            m = re.match(r"([\w./-]+\.[chS]):(\d+)(?::\d+)?:\s*(?:fatal )?error:\s*(.*)", line)
            if m:
                return f"The compiler stopped at `{m.group(1)}`, line {m.group(2)}: {m.group(3)[:120]}."
            return f"The first error was `{line[:140]}`."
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


FULL_MARKS = [
    "Good work. All the tests pass and the design document covers every question.",
    "Good work. Every test passes and the design document answers all the questions.",
]
CODE_FULL = [
    "Good work. All the tests pass.",
    "Good work. Every test passes.",
]
STRETCH = [
    "If you want to take it further, try validating user memory through the page fault handler instead of "
    "checking each pointer with `pagedir_get_page()`. It is faster, and the same idea comes back in the "
    "virtual memory project.",
    "If you want to take it further, think about how your fd table and child records would have to change "
    "to support processes with more than one thread.",
]


def _pick(opts: list[str], sid: str, salt: str) -> str:
    return opts[int(hashlib.sha1((sid + salt).encode()).hexdigest(), 16) % len(opts)]


def _plain_reasons() -> dict[tuple[str, int, str], str]:
    terse = RESULTS / "marking" / "reasons_terse.txt"
    plain = RESULTS / "marking" / "reasons_plain.tsv"
    if not terse.exists() or not plain.exists():
        return {}
    by_id = {}
    for line in plain.read_text(errors="replace").splitlines():
        if "\t" in line:
            i, s = line.split("\t", 1)
            by_id[i.strip()] = s.strip()
    out = {}
    for line in terse.read_text(errors="replace").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 4 and parts[0] in by_id:
            out[(parts[1], int(parts[2]), "\t".join(parts[3:]).strip())] = by_id[parts[0]]
    return out


def _code_lines(sid: str, res: dict, val: dict[str, float], max_areas: int = 3,
                causes: int = 3) -> tuple[list[str], dict[str, float]]:
    status = res.get("status")
    if status == "NO_CODE":
        return ["- No Pintos source code was found in your submission, so none of the tests could run."], {"code": 50}
    if not res.get("build_ok"):
        err = _build_error(sid)
        return [f"- The kernel did not compile, so none of the tests could run. {err} Before submitting, do a "
                "clean build (`make clean`, then `make`) from exactly the files you are submitting, and run the "
                "tests once.".replace("  ", " ")], {"build": 50}
    runs = res.get("runs") or 1
    passes = res.get("passes", {})
    lost = {t: val[t] * (1 - passes.get(t, 0) / runs) for t in val if passes.get(t, 0) < runs}
    if not lost:
        return [], {}
    area_tests = defaultdict(list)
    for t in sorted(lost, key=lambda t: -lost[t]):
        area_tests[AREA_OF.get(short(t), "files")].append(t)
    by_area = {a: sum(lost[t] for t in ts) for a, ts in area_tests.items()}
    areas = sorted(by_area, key=lambda a: -by_area[a])
    lines = []
    few = len(lost) <= 3
    for i, a in enumerate(areas[:max_areas]):
        ts = area_tests[a]
        flaky = [t for t in ts if passes.get(t, 0)]
        failed = [t for t in ts if not passes.get(t, 0)]
        parts = []
        if failed:
            if few or len(failed) <= 3:
                names = _and([short(t) for t in failed])
                if len(failed) == 1:
                    parts.append(f"{names} {_failure(sid, failed[0], runs)}.")
                else:
                    parts.append(f"{names} failed. For example, {short(failed[0])} {_failure(sid, failed[0], runs)}.")
            else:
                parts.append(f"{_n(len(failed)).capitalize()} {AREAS[a]['label']} tests failed. For example, "
                             f"{short(failed[0])} {_failure(sid, failed[0], runs)}.")
        for t in flaky[:2]:
            parts.append(f"{short(t)} passed in only {_n(passes[t])} of {_n(runs)} runs, which points to a race "
                         "condition.")
        if i < causes:
            parts.append(AREAS[a]["cause"])
        lines.append("- " + " ".join(parts))
    if len(areas) > max_areas:
        lines.append("- You also lost marks on " + _and([AREAS[a]["short"] for a in areas[max_areas:]]) + ".")
    return lines, by_area


def _doc_lines(sid: str, marks: dict, plain: dict, max_each: int) -> tuple[list[str], float]:
    row = marks.get(sid, {})
    if not row:
        return [], 0.0
    if all(row.get(q, {}).get("source") == "auto" for q in QIDS) and \
            all(row[q]["score"] == 0 for q in QIDS):
        why = row[QIDS[0]].get("reason", "")
        msg = "No design document was found in your submission." if "no design" in why else \
            "You submitted the Project 1 design document instead of the Project 2 one."
        return [f"- {msg}"], 40.0
    lost = [q for q in QIDS if row.get(q, {}).get("score", 2) < 2]
    if not lost:
        return [], 0.0

    # Only questions scored 0 get feedback; partial (1/2) losses are not mentioned (TA decision).
    doc_lost = sum(2 - row[q]["score"] for q in lost) / 30 * 40
    zeros = [q for q in lost if row[q]["score"] == 0]
    if not zeros:
        return [], doc_lost

    def sentence(q):
        r = row[q]
        if r.get("source") == "auto":
            return "You did not answer this question."
        return plain.get((q, 0, r.get("reason", "").strip())) or (r.get("reason", "").rstrip(".") + ".")

    if len(zeros) <= max_each:
        return [f"- Design document, {q} (0/2): {sentence(q)}" for q in zeros], doc_lost
    unanswered = [q for q in zeros if row[q].get("source") == "auto"]
    if len(unanswered) == len(zeros):
        return [f"- Design document: you did not answer {_and(zeros)}."], doc_lost
    return [f"- Design document: your answers to {_and(zeros)} received no marks. For example, {zeros[0]}: "
            f"{sentence(zeros[0])}"], doc_lost


def _penalty_line(pct: float, on: str) -> str:
    part = {"code": "the code part of this lab", "doc": "the design document part of this lab"}.get(
        on, "the code and design document parts of this lab")
    what = {"code": "your code is substantially the same as another submission",
            "doc": "your design document is substantially the same as another submission"}.get(
        on, "your code and design document are substantially the same as another submission")
    return f"- A {pct:g}% academic integrity penalty was applied to {part}, because {what}."


def _fix_line(fix: dict) -> str:
    return (f"- Your code did not build as submitted, because {fix['student_note']}. It was tested after the grader "
            f"fixed only that, with a {fix['penalty_pct']:g}% penalty on the code part.")


def feedback(sid: str, res: dict, marks: dict, val: dict, pct_of_90: float,
             penalty: tuple[float, str] | None, plain: dict | None = None, fix: dict | None = None) -> list[str]:
    plain = plain or {}
    ladder = ((3, 3, 3), (3, 2, 3), (2, 3, 2), (3, 1, 2), (2, 1, 1), (2, 0, 1))
    for max_each, max_areas, causes in ladder:
        code, _ = _code_lines(sid, res, val, max_areas, causes)
        doc, _ = _doc_lines(sid, marks, plain, max_each)
        paras = ([_fix_line(fix)] if fix else []) + code + doc
        if penalty:
            paras.append(_penalty_line(*penalty))
        if not paras:
            doc_full = all(marks.get(sid, {}).get(q, {}).get("score") == 2 for q in QIDS)
            paras = [_pick(FULL_MARKS if doc_full else CODE_FULL, sid, "full"), _pick(STRETCH, sid, "stretch")]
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
    plain = _plain_reasons()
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
        # The tree was graded with a grader fix; its note and penalty are read live from fix.json.
        fix = (load_json(RESULTS / "fixes" / sid / "fix.json") or None) \
            if meta.get("grader_fix") and res.get("build_ok") else None
        if fix:  # graded after a grader build fix: its penalty applies to the code part
            c_eff *= 1 - fix["penalty_pct"] / 100
        d_eff = doc40 * (1 - pct / 100) if pct and on in ("doc", "all") else doc40
        shots = _num(man["screenshots_10"])
        held = []
        if shots is None:
            held.append("screenshot mark missing")
        if meta.get("group") and man["penalty_pct"] == "":
            held.append(f"copy group {meta['group']}: penalty not decided (enter 0 for none)")
        final = round(c_eff + d_eff + (shots or 0), 2)
        paras = feedback(sid, res, marks, val, (code50 + doc40) / 90 * 100, (pct, on) if pct else None, plain, fix)
        rows[sid] = {
            "student_id": sid, "name": meta.get("name", ""), "moodle_id": meta.get("moodle_id", ""),
            "group": meta.get("group", ""), "code_50": code50, "doc_40": doc40, **man,
            "build_fix": f"{fix['penalty_pct']:g}% on code: {fix['note']}" if fix else "",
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
    """Bullets ("- ...") become one <ul>; `code` becomes <code>."""
    def fmt(t):
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(t))
    out, items = [], []
    for p in paras + [""]:
        if p.startswith("- "):
            items.append(f"<li>{fmt(p[2:])}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        if p:
            out.append(f"<p>{fmt(p)}</p>")
    return "".join(out)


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
