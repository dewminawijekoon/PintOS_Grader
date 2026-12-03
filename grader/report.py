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
            "student_id": sid, "name": m.get("name", ""), "group": m.get("group", ""), "variant": m.get("variant") or "",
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


def _why_html(sid: str) -> str:
    why = load_meta(sid).get("ai_why") or []
    if not why:
        return ""
    parts = []
    for w in why:
        ev = "".join(f"<li><code>{html.escape(str(e))}</code></li>" for e in w.get("evidence", []))
        parts.append(f"<div><b>{html.escape(w['signal'])}</b><br><span class='m'>{html.escape(w.get('detail', ''))}</span>"
                     f"{f'<ul>{ev}</ul>' if ev else ''}</div>")
    return ("<details class='why'><summary>why</summary>" + "".join(parts)
            + "<p class='m'>Signals for a human reviewer, not proof of AI use.</p></details>")


def _groups_html(rows: list[dict]) -> str:
    groups = load_json(RESULTS / "groups.json", []) or []
    if not groups:
        return ""
    by_sid = {r["student_id"]: r for r in rows}
    cards = []
    for g in groups:
        mem = "".join(f"<li><b>{m}</b> {html.escape(str(by_sid.get(m, {}).get('name', '')))} "
                      f"<span class='m'>tests {by_sid.get(m, {}).get('test_total', '')}"
                      f"{', doc ' + str(by_sid[m]['designdoc_mark']) if by_sid.get(m, {}).get('designdoc_mark') != '' and m in by_sid else ''}"
                      f"</span></li>" for m in g["members"])
        ev = "".join(f"<li>{html.escape(e)}</li>" for e in g["evidence"][:30])
        more = f"<li class='m'>... {len(g['evidence']) - 30} more</li>" if len(g["evidence"]) > 30 else ""
        cards.append(f"<div class='gcard' id='{g['id']}'><h3>{g['id']} ({len(g['members'])} students)</h3>"
                     f"<ul>{mem}</ul><details><summary>evidence ({len(g['evidence'])})</summary><ul>{ev}{more}</ul>"
                     f"</details></div>")
    return f"<h2>Groups sharing code or design-doc text ({len(groups)})</h2><div class='groups'>{''.join(cards)}</div>"


def write_html(rows: list[dict]) -> None:
    cols = ["student_id", "name", "group", "variant", "test_total", "designdoc_mark", "failed_tests", "flaky_tests",
            "max_similarity", "similar_to", "doc_text_similarity", "designdoc_missing_q", "review_flags"]
    # Members of a group sit together (largest groups first), everyone else after, by id.
    gnum = lambda r: int(r["group"][1:]) if r.get("group") else 10**6
    rows = sorted(rows, key=lambda r: (gnum(r), r["student_id"]))
    body = []
    for r in rows:
        tds = []
        for c in cols:
            v = html.escape(str(r.get(c, "")))
            if c == "student_id":
                v = f"<a href='students/{v}/'>{v}</a>"
            elif c == "group" and v:
                v = f"<a href='#{v}'>{v}</a>"
            elif c == "review_flags":
                v += _why_html(r["student_id"])
            tds.append(f"<td class='{c}'>{v}</td>")
        cls = ("flag " if r["review_flags"] else "") + (f"g g{gnum(r) % 2}" if r.get("group") else "")
        body.append(f"<tr class='{cls}' data-group='{r.get('group', '')}'>{''.join(tds)}</tr>")
    head = "".join(f"<th onclick='sortBy({i})'>{c}</th>" for i, c in enumerate(cols))
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>PintOS grading review</title>
<style>body{{font:13px system-ui,sans-serif;margin:0 16px;background:#fff;color:#111}}table{{border-collapse:collapse;width:100%}}
th,td{{border-bottom:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top}}th{{cursor:pointer;position:sticky;top:0;background:#eee}}
tr.flag td.review_flags{{color:#b60;font-weight:600}}td.failed_tests,td.flaky_tests{{font-size:11px;max-width:320px}}
tr.g td:first-child{{border-left:4px solid #8a5cf6}}tr.g1 td:first-child{{border-left-color:#e08a00}}
input{{margin:8px 0;padding:4px;width:300px}}.m{{color:#666;font-weight:400}}
.why{{font-weight:400;color:inherit;max-width:520px}}.why code{{font-size:11px;white-space:pre-wrap}}.why ul{{margin:2px 0 6px 16px;padding:0}}
.groups{{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:8px}}
.gcard{{border:1px solid #ccc;border-radius:6px;padding:6px 10px}}.gcard h3{{margin:2px 0}}.gcard ul{{margin:4px 0;padding-left:18px}}
@media (prefers-color-scheme: dark){{body{{background:#161616;color:#ddd}}th{{background:#262626}}th,td,.gcard{{border-color:#333}}.m{{color:#999}}}}</style></head>
<body><h1>PintOS Lab 2 grading review ({len(rows)} students)</h1>
{_groups_html(rows)}
<h2>Students</h2>
<input placeholder='filter...' oninput='filt(this.value)'> <label><input type='checkbox' style='width:auto' onchange='onlyFlag(this.checked)'> flagged only</label>
<label><input type='checkbox' style='width:auto' onchange='onlyGroup(this.checked)'> in a group only</label>
<table id='t'><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
<script>
function sortBy(i){{const tb=document.querySelector('#t tbody');const rs=[...tb.rows];const d=tb.dataset.s==i?-1:1;tb.dataset.s=d==1?i:'';
rs.sort((a,b)=>{{const x=a.cells[i].innerText,y=b.cells[i].innerText;const nx=parseFloat(x),ny=parseFloat(y);
return (isNaN(nx)||isNaN(ny)?x.localeCompare(y):nx-ny)*d}});rs.forEach(r=>tb.appendChild(r))}}
function filt(q){{q=q.toLowerCase();for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=!r.innerText.toLowerCase().includes(q)}}
function onlyFlag(on){{for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=on&&!r.classList.contains('flag')}}
function onlyGroup(on){{for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=on&&!r.dataset.group}}
</script></body></html>"""
    (RESULTS / "review.html").write_text(page)


def write_marks(rows: list[dict], test_weight: float | None, doc_max: float | None) -> None:
    """Clean marks sheet: lab (tests) and design doc side by side, no review data."""
    marks = _doc_marks()
    hdr = (["student_id", "name"] + [f"lab_{k}" for k in SET_KEYS] + ["lab_total"]
           + [f"doc_{q}" for q in QIDS] + ["doc_total"] + (["final"] if test_weight is not None else []))
    out = []
    for r in sorted(rows, key=lambda r: r["student_id"]):
        mk = marks.get(r["student_id"], {})
        rec = {"student_id": r["student_id"], "name": r["name"],
               **{f"lab_{k}": r.get(k, "") for k in SET_KEYS}, "lab_total": r["test_total"],
               **{f"doc_{q}": mk.get(q, "") for q in QIDS}, "doc_total": r["designdoc_mark"]}
        if test_weight is not None:
            rec["final"] = r["final"]
        out.append(rec)
    with open(RESULTS / "marks.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=hdr)
        w.writeheader()
        w.writerows(out)

    def fmt(v):
        n = _num(v)
        return "" if n is None else (f"{n:.1f}".rstrip("0").rstrip(".") if n != int(n) else str(int(n)))

    sub = ("<th colspan=2></th>"
           f"<th colspan={len(SET_KEYS) + 1} class='lab'>Lab (tests, /100)</th>"
           f"<th colspan={len(QIDS) + 1} class='doc'>Design doc (0-2 each, /{int(doc_max or 30)})</th>"
           + (f"<th class='fin'>Final ({test_weight:g}% lab)</th>" if test_weight is not None else ""))
    labels = {"functionality": "Func 35%", "robustness": "Robust 25%", "no_vm": "no-vm 10%", "filesys_base": "FS 30%"}
    head = "".join(f"<th onclick='sortBy({i})'>{labels.get(h[4:], h.replace('doc_', '').replace('_', ' '))}</th>"
                   for i, h in enumerate(hdr))
    body = []
    for rec in out:
        tds = []
        for h in hdr:
            cls = "lab" if h.startswith("lab_") else "doc" if h.startswith("doc_") else "fin" if h == "final" else ""
            v = rec[h] if h in ("student_id", "name") else fmt(rec[h])
            b = " tot" if h in ("lab_total", "doc_total", "final") else ""
            tds.append(f"<td class='{cls}{b}'>{html.escape(str(v))}</td>")
        body.append(f"<tr>{''.join(tds)}</tr>")
    lab = [_num(r["lab_total"]) for r in out if _num(r["lab_total"]) is not None]
    doc = [_num(r["doc_total"]) for r in out if _num(r["doc_total"]) is not None]
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else ""
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>PintOS Lab 2 marks</title>
<style>body{{font:13px system-ui,sans-serif;margin:0 16px;background:#fff;color:#111}}table{{border-collapse:collapse}}
th,td{{border-bottom:1px solid #ddd;padding:3px 6px;text-align:right}}td:nth-child(2),th:nth-child(2){{text-align:left}}
th{{cursor:pointer;position:sticky;top:0;background:#eee;font-weight:600}}thead tr:first-child th{{top:0}}
.lab{{background:#eef4ff}}.doc{{background:#f3fbef}}.fin{{background:#fff6e5}}.tot{{font-weight:700}}
input{{margin:8px 0;padding:4px;width:260px}}
@media (prefers-color-scheme: dark){{body{{background:#161616;color:#ddd}}th{{background:#262626}}th,td{{border-color:#333}}
.lab{{background:#1a2333}}.doc{{background:#1c2a1c}}.fin{{background:#33291a}}}}</style></head><body>
<h1>PintOS Lab 2 marks ({len(out)} students)</h1>
<p>Lab median {med(lab)} / 100 &nbsp;·&nbsp; Design doc median {med(doc)} / {int(doc_max or 30)}
{'' if test_weight is not None else ' &nbsp;·&nbsp; final column appears with <code>report --test-weight W --doc-max 30</code>'}</p>
<input placeholder='filter...' oninput='filt(this.value)'>
<table id='t'><thead><tr>{sub}</tr><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
<script>
function sortBy(i){{const tb=document.querySelector('#t tbody');const rs=[...tb.rows];const d=tb.dataset.s==i?-1:1;tb.dataset.s=d==1?i:'';
rs.sort((a,b)=>{{const x=a.cells[i].innerText,y=b.cells[i].innerText;const nx=parseFloat(x),ny=parseFloat(y);
return (isNaN(nx)||isNaN(ny)?x.localeCompare(y):nx-ny)*d}});rs.forEach(r=>tb.appendChild(r))}}
function filt(q){{q=q.toLowerCase();for(const r of document.querySelectorAll('#t tbody tr'))r.hidden=!r.innerText.toLowerCase().includes(q)}}
</script></body></html>"""
    (RESULTS / "marks.html").write_text(page)


def run(sids: list[str], test_weight: float | None = None, doc_max: float | None = None) -> None:
    rows = build_rows(sids, test_weight, doc_max)
    RESULTS.mkdir(parents=True, exist_ok=True)
    with open(RESULTS / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["student_id"])
        w.writeheader()
        w.writerows(rows)
    write_html(rows)
    write_marks(rows, test_weight, doc_max)
    flagged = sum(1 for r in rows if r["review_flags"])
    print(f"report: {len(rows)} students, {flagged} flagged -> {RESULTS / 'results.csv'}, {RESULTS / 'review.html'}")
