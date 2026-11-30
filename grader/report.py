"""Stage 9: merge everything into results/results.csv and results/review.html."""
from __future__ import annotations

import csv
import html

from grader.common import RESULTS, load_json, load_meta, student_dir
from grader.designdoc import QIDS

INFO_ONLY = {"crlf"}  # recorded but not a reason for manual review
SET_KEYS = ("functionality", "robustness", "no_vm", "filesys_base")


def _doc_marks() -> dict[str, dict]:
    path = RESULTS / "designdoc_marks.csv"
    if not path.exists():
        return {}
    with open(path, newline="") as f:
        return {r["student_id"]: r for r in csv.DictReader(f)}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def build_rows(sids: list[str], test_weight: float | None, doc_max: float | None) -> list[dict]:
    marks = _doc_marks()
    rows = []
    for sid in sids:
        m = load_meta(sid)
        r = load_json(student_dir(sid) / "results.json", {}) or {}
        sc = r.get("score", {})
        sets = sc.get("sets", {})
        dd = m.get("designdoc", {})
        pl = m.get("plagiarism", {})
        mk = marks.get(sid, {})
        doc_total = _num(mk.get("designdoc_total"))
        if doc_total is None and mk:
            parts = [_num(mk.get(q)) for q in QIDS]
            doc_total = sum(p for p in parts if p is not None) if any(p is not None for p in parts) else None
        row = {
            "student_id": sid, "name": m.get("name", ""), "variant": m.get("variant") or "",
            "tree_status": m.get("tree_status", ""), "build_ok": r.get("build_ok", ""),
            "status": r.get("status", "NOT_GRADED"), "runs": r.get("runs", ""),
            **{k: sets.get(k, {}).get("pct", "") for k in SET_KEYS},
            "test_total": sc.get("total", ""), "test_total_strict": sc.get("total_strict", ""),
            "failed_tests": " ".join(t.rsplit("/", 1)[-1] for t in r.get("failed", [])),
            "flaky_tests": " ".join(t.rsplit("/", 1)[-1] for t in r.get("flaky", [])),
            "tests_modified": len(m.get("tests_modified", [])),
            "max_similarity": pl.get("max_similarity", ""), "similar_to": pl.get("similar_to", ""),
            "exact_copy_of": " ".join(pl.get("exact_copy_of", [])),
            "ai_signals": " | ".join(m.get("ai_signals", [])),
            "designdoc": dd.get("doc") or "", "designdoc_missing_q": " ".join(dd.get("missing", [])),
            "doc_text_similarity": dd.get("text_similarity", ""), "doc_similar_to": dd.get("text_similar_to", ""),
            "doc_shared_paragraphs": " ".join(dd.get("shared_paragraphs_with", [])),
            "designdoc_mark": "" if doc_total is None else doc_total,
            "review_flags": " ".join(f for f in m.get("flags", []) if f not in INFO_ONLY),
        }
        if test_weight is not None and doc_max and doc_total is not None and sc.get("total") != "":
            row["final"] = round(sc["total"] * test_weight / 100 + doc_total / doc_max * (100 - test_weight), 2)
        else:
            row["final"] = ""
        rows.append(row)
    return rows


def write_html(rows: list[dict]) -> None:
    cols = ["student_id", "name", "variant", "test_total", "failed_tests", "flaky_tests", "max_similarity",
            "similar_to", "doc_text_similarity", "designdoc_missing_q", "review_flags"]
    body = []
    for r in rows:
        tds = []
        for c in cols:
            v = html.escape(str(r.get(c, "")))
            if c == "student_id":
                v = f"<a href='students/{v}/'>{v}</a>"
            tds.append(f"<td class='{c}'>{v}</td>")
        cls = "flag" if r["review_flags"] else ""
        body.append(f"<tr class='{cls}'>{''.join(tds)}</tr>")
    head = "".join(f"<th onclick='sortBy({i})'>{c}</th>" for i, c in enumerate(cols))
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>PintOS grading review</title>
<style>body{{font:13px system-ui,sans-serif;margin:0 16px;background:#fff;color:#111}}table{{border-collapse:collapse;width:100%}}
th,td{{border-bottom:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top}}th{{cursor:pointer;position:sticky;top:0;background:#eee}}
tr.flag td.review_flags{{color:#b60;font-weight:600}}td.failed_tests,td.flaky_tests{{font-size:11px;max-width:320px}}
input{{margin:8px 0;padding:4px;width:300px}}
@media (prefers-color-scheme: dark){{body{{background:#161616;color:#ddd}}th{{background:#262626}}th,td{{border-color:#333}}}}</style></head>
<body><h1>PintOS Lab 2 grading review ({len(rows)} students)</h1>
<input placeholder='filter...' oninput='filt(this.value)'> <label><input type='checkbox' style='width:auto' onchange='onlyFlag(this.checked)'> flagged only</label>
<table id='t'><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
<script>
function sortBy(i){{const tb=document.querySelector('#t tbody');const rs=[...tb.rows];const d=tb.dataset.s==i?-1:1;tb.dataset.s=d==1?i:'';
rs.sort((a,b)=>{{const x=a.cells[i].innerText,y=b.cells[i].innerText;const nx=parseFloat(x),ny=parseFloat(y);
return (isNaN(nx)||isNaN(ny)?x.localeCompare(y):nx-ny)*d}});rs.forEach(r=>tb.appendChild(r))}}
function filt(q){{q=q.toLowerCase();for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=!r.innerText.toLowerCase().includes(q)}}
function onlyFlag(on){{for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=on&&!r.classList.contains('flag')}}
</script></body></html>"""
    (RESULTS / "review.html").write_text(page)


def run(sids: list[str], test_weight: float | None = None, doc_max: float | None = None) -> None:
    rows = build_rows(sids, test_weight, doc_max)
    RESULTS.mkdir(parents=True, exist_ok=True)
    with open(RESULTS / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["student_id"])
        w.writeheader()
        w.writerows(rows)
    write_html(rows)
    flagged = sum(1 for r in rows if r["review_flags"])
    print(f"report: {len(rows)} students, {flagged} flagged -> {RESULTS / 'results.csv'}, {RESULTS / 'review.html'}")
