"""Stage 9: design-doc marking by an LLM marker against grader/rubric.py, plus TA overrides.

export  -> results/marking/batches/*.txt   question-by-question batches for the marker. Students
           appear only as opaque item ids (A2-017, F03, C07); identical answers are sent once.
           Missing / Project-1 docs and empty answers get 0 without being sent.
(marker) -> results/marking/out/<Q>.tsv    "item<TAB>score<TAB>reason" per line
           results/marking/out/FREEFORM.tsv / CALIB.tsv   "id<TAB>Q<TAB>score<TAB>reason"
import  -> results/marking/marks.json + results/designdoc_marks.csv (read by `report`)
           TA overrides (CSV from the override page) always win.
stats   -> score distribution per question (consistency check)
page    -> results/designdoc_marking.html  one card per distinct answer, keyboard 0/1/2
           overrides kept in the browser, exported as CSV for `marking import --overrides`.
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import random
import re
import shutil
import textwrap
from collections import Counter, defaultdict
from pathlib import Path

from grader.common import RESULTS, load_json, load_meta, save_json, student_dir
from grader.designdoc import QIDS, QUESTIONS, _is_empty
from grader.rubric import SCALE, render, render_all

MDIR = RESULTS / "marking"
BATCHES = MDIR / "batches"
OUT = MDIR / "out"
MAP = MDIR / "map.json"
OVERRIDES = MDIR / "overrides.json"
REMARK = MDIR / "remark.json"      # answers re-marked after a parser fix: {"R01": {"sid", "q", "text"}}
PART_WORDS = 9000      # one part = one Read for the marker
CALIB_N = 10

OUTPUT_ITEM = """\
Output: write one line per item to {out}, tab-separated, no header, nothing else:
  <item id>\\t<score 0|1|2>\\t<reason, at most 12 words, naming the key point met or missed>
Every item id in every part must appear exactly once."""
OUTPUT_QID = """\
Output: write one line per (id, question) to {out}, tab-separated, no header, nothing else:
  <id>\\t<question id>\\t<score 0|1|2>\\t<reason, at most 12 words>
Every id must have all 15 questions (A1-A4, B1-B11)."""


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9_]+", text.lower()))


def _wrap(text: str, width: int = 300) -> str:
    out = []
    for line in text.splitlines():
        out.extend(textwrap.wrap(line, width, break_long_words=True, replace_whitespace=False) or [""])
    return "\n".join(out)


EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
HEADER_RE = re.compile(r"(?im)^.*\b(student|name|names|e-?mail|registration|reg\.? ?no|index|author)s?\b\s*[:=].*$")


def _scrub(text: str, names: list[str]) -> str:
    """Remove personal data before text goes to the marker: emails, name/ID header lines,
    every student's name tokens (and IDs), so only answer content remains."""
    text = EMAIL_RE.sub("[email]", text)
    text = HEADER_RE.sub("[header line removed]", text)
    for tok in names:
        text = re.sub(r"(?i)\b" + re.escape(tok) + r"\b", "[name]", text)
    return re.sub(r"\b\d{6}[A-Za-z]\b", "[id]", text)


def _name_tokens(sids: list[str]) -> list[str]:
    toks = set()
    for sid in sids:
        for t in re.split(r"[\s.,]+", load_meta(sid).get("name", "")):
            if len(t) >= 3 and t.lower() not in {"the", "and", "mohamed", "mohammed"}:
                toks.add(t)
    return sorted(toks, key=len, reverse=True)


def _doc(sid: str) -> dict:
    return load_json(student_dir(sid) / "designdoc.json", {}) or {}


def _write_parts(stem: str, header: str, blocks: list[str]) -> list[str]:
    """Split blocks into parts of ~PART_WORDS words; every part repeats the header."""
    parts, cur, n = [], [], 0
    for b in blocks:
        w = len(b.split())
        if cur and n + w > PART_WORDS:
            parts.append(cur)
            cur, n = [], 0
        cur.append(b)
        n += w
    if cur:
        parts.append(cur)
    names = []
    for i, p in enumerate(parts, 1):
        name = f"{stem}.part{i}of{len(parts)}.txt"
        (BATCHES / name).write_text(header + "\n\n" + "\n\n".join(p) + "\n")
        names.append(name)
    return names


def export(sids: list[str]) -> None:
    shutil.rmtree(BATCHES, ignore_errors=True)
    BATCHES.mkdir(parents=True)
    OUT.mkdir(parents=True, exist_ok=True)
    docs = {sid: _doc(sid) for sid in sids}
    names = _name_tokens(sids)
    for d in docs.values():
        if d.get("answers"):
            d["answers"] = {q: _scrub(a, names) for q, a in d["answers"].items()}
    auto: dict[str, dict[str, str]] = defaultdict(dict)   # sid -> Q -> reason for automatic 0
    items: dict[str, dict] = {}
    files: dict[str, list[str]] = {}
    freeform: dict[str, str] = {}

    for sid, d in docs.items():
        flags = d.get("flags", [])
        ans = d.get("answers") or {}
        if not d.get("doc"):
            auto[sid] = {q: "no design document found" for q in QIDS}
        elif "designdoc_project1" in flags:
            auto[sid] = {q: "Project 1 design document submitted" for q in QIDS}
        elif "FREEFORM" in ans:
            freeform[f"F{len(freeform) + 1:02d}"] = sid
        else:
            for q in QIDS:
                if _is_empty(ans.get(q, "")):
                    auto[sid][q] = "no answer"

    (BATCHES / "RUBRIC.txt").write_text(render_all() + "\n")

    for q in QIDS:
        groups: dict[str, list[str]] = {}
        text_of: dict[str, str] = {}
        for sid in sorted(docs):
            if q in auto.get(sid, {}) or sid in freeform.values() or not docs[sid].get("doc"):
                continue
            a = (docs[sid].get("answers") or {}).get(q, "")
            h = hashlib.sha1(_norm(a).encode()).hexdigest()
            groups.setdefault(h, []).append(sid)
            text_of.setdefault(h, a.strip())
        blocks = []
        for i, (h, members) in enumerate(groups.items(), 1):
            iid = f"{q}-{i:03d}"
            items[iid] = {"q": q, "members": members, "text": text_of[h]}
            blocks.append(f"=== {iid} ===\n{_wrap(text_of[h])}")
        header = (f"{SCALE}\n\n{render(q)}\n\n"
                  + OUTPUT_ITEM.format(out=f"results/marking/out/{q}.tsv")
                  + f"\n\n{len(blocks)} answers to mark in this question (all parts).")
        files[q] = _write_parts(q, header, blocks)

    # Free-form reports: one file each, marked against all 15 questions.
    for fid, sid in freeform.items():
        text = docs[sid]["answers"]["FREEFORM"]
        (BATCHES / f"FREEFORM_{fid}.txt").write_text(f"=== {fid} ===\n{_wrap(text)}\n")
    files["FREEFORM"] = [f"FREEFORM_{f}.txt" for f in freeform]

    # Calibration sample: template docs spread over answer length, fixed seed.
    pool = sorted((sid for sid, d in docs.items() if d.get("doc") and sid not in freeform.values()
                   and len(auto.get(sid, {})) < 5),
                  key=lambda s: sum((docs[s].get("words") or {}).values()))
    step = max(1, len(pool) // CALIB_N)
    rnd = random.Random(2043)
    calib_sids = [pool[min(len(pool) - 1, i * step + rnd.randrange(step))] for i in range(min(CALIB_N, len(pool)))]
    calib = {f"C{i + 1:02d}": sid for i, sid in enumerate(calib_sids)}
    blocks = []
    for cid, sid in calib.items():
        ans = docs[sid].get("answers") or {}
        body = "\n\n".join(f"--- {q} ---\n{_wrap(ans.get(q, '').strip()) or '(no answer)'}" for q in QIDS)
        blocks.append(f"=== {cid} ===\n{body}")
    files["CALIB"] = _write_parts("CALIB", "Calibration sample: each id is one student, all 15 answers.\n"
                                  "Rubric: see RUBRIC.txt.\n\n" + OUTPUT_QID.format(out="results/marking/out/CALIB.tsv"),
                                  blocks)

    save_json(MAP, {"items": items, "auto": auto, "freeform": freeform, "calib": calib, "files": files,
                    "sids": sorted(sids)})
    n_ans = sum(len(v["members"]) for v in items.values())
    print(f"marking export: {len(items)} distinct answers ({n_ans} students x questions), "
          f"{sum(len(v) for v in auto.values())} automatic zeros, {len(freeform)} free-form docs, "
          f"calibration {len(calib)} students -> {BATCHES}")
    for q, fs in files.items():
        words = sum(len((BATCHES / f).read_text().split()) for f in fs)
        print(f"  {q:9s} {len(fs)} file(s) {words:7d} words")


def remark_export(pairs: list[tuple[str, str]], asked: dict[tuple[str, str], str] | None = None,
                  append: bool = False) -> None:
    """Write one batch of (sid, question) answers to re-mark (e.g. after the doc parser improved).
    asked: the question the student's template actually asked, when it differs from ours; such answers
    are marked against that question. append: keep earlier re-mark items and number on from them.
    Results go to out/REMARK.tsv and sit above the first marking, below TA overrides."""
    sids = load_json(MAP)["sids"]
    names = _name_tokens(sids)
    asked = asked or {}
    items = (load_json(REMARK, {}) or {}) if append else {}
    start = len(items)
    blocks = []
    for i, (sid, q) in enumerate(sorted(pairs), start + 1):
        rid = f"R{i:02d}"
        text = _scrub((_doc(sid).get("answers") or {}).get(q, "").strip(), names)
        items[rid] = {"sid": sid, "q": q, "text": text, **({"asked": asked[(sid, q)]} if (sid, q) in asked else {})}
        head = (f"=== {rid} (question {q}, as asked in this student's template: {asked[(sid, q)]}) ==="
                if (sid, q) in asked else f"=== {rid} (question {q}) ===")
        blocks.append(f"{head}\n{_wrap(text) or '(no answer)'}")
    save_json(REMARK, items)
    name = "REMARK.txt" if not start else f"REMARK_from{start + 1}.txt"
    header = (f"{SCALE}\n\nEach item names its question; the rubric for every question is in RUBRIC.txt. "
              "An item that quotes the question as asked in the student's template is marked against that "
              "question, with the same scale and standard.\n\n"
              "Output: write one line per item, tab-separated, no header:\n"
              "  <item id>\\t<score 0|1|2>\\t<reason>\n"
              "The reason is shown to the student as feedback: one plain sentence addressed to the student "
              "(\"Your answer ...\"), at most 25 words, naming the key point met or missed. No semicolons, "
              "no praise words.")
    (BATCHES / name).write_text(header + "\n\n" + "\n\n".join(blocks) + "\n")
    print(f"remark export: {len(items) - start} answers -> {BATCHES / name}")


def _read_tsv(p: Path, ncols: int) -> list[list[str]]:
    rows = []
    if not p.exists():
        return rows
    for line in p.read_text(errors="replace").splitlines():
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= ncols and parts[0].strip():
            rows.append([x.strip() for x in parts[: ncols - 1]] + ["\t".join(parts[ncols - 1:]).strip()])
    return rows


def _score(s: str) -> int | None:
    return int(s) if s in ("0", "1", "2") else None


def load_overrides() -> dict:
    return load_json(OVERRIDES, {}) or {}


def merge_overrides(csv_path: Path) -> int:
    ov = load_overrides()
    n = 0
    with open(csv_path, newline="") as f:
        for r in csv.DictReader(f):
            sid, q, sc = r.get("student_id", "").strip(), r.get("question", "").strip(), _score(r.get("score", "").strip())
            if sid and q in QIDS and sc is not None:
                ov.setdefault(sid, {})[q] = {"score": sc, "reason": r.get("reason", "").strip() or "TA override"}
                n += 1
    save_json(OVERRIDES, ov)
    return n


def collect() -> tuple[dict, list[str]]:
    """marks[sid][Q] = {score, reason, source}; returns problems (unmarked / unknown ids)."""
    m = load_json(MAP)
    if not m:
        raise SystemExit("run `marking export` first")
    marks: dict[str, dict] = {sid: {} for sid in m["sids"]}
    problems = []
    for sid, qs in m["auto"].items():
        for q, why in qs.items():
            marks[sid][q] = {"score": 0, "reason": why, "source": "auto"}
    for q in QIDS:
        got = {}
        for iid, sc, why in _read_tsv(OUT / f"{q}.tsv", 3):
            if iid not in m["items"] or m["items"][iid]["q"] != q or _score(sc) is None:
                problems.append(f"{q}.tsv: bad line {iid!r} {sc!r}")
                continue
            got[iid] = (_score(sc), why)
        for iid, it in m["items"].items():
            if it["q"] != q:
                continue
            if iid not in got:
                problems.append(f"{q}: {iid} not marked")
                continue
            sc, why = got[iid]
            for sid in it["members"]:
                marks[sid][q] = {"score": sc, "reason": why, "source": "llm", "item": iid,
                                 "shared_with": len(it["members"]) - 1}
    ff = defaultdict(dict)
    for fid, q, sc, why in _read_tsv(OUT / "FREEFORM.tsv", 4):
        if fid in m["freeform"] and q in QIDS and _score(sc) is not None:
            ff[fid][q] = (_score(sc), why)
    for fid, sid in m["freeform"].items():
        for q in QIDS:
            if q in ff[fid]:
                sc, why = ff[fid][q]
                marks[sid][q] = {"score": sc, "reason": why, "source": "llm-freeform"}
            else:
                problems.append(f"FREEFORM: {fid} {q} not marked")
    rm = load_json(REMARK, {}) or {}
    got = {rid: (_score(sc), why) for rid, sc, why in _read_tsv(OUT / "REMARK.tsv", 3)}
    for rid, it in rm.items():
        if got.get(rid, (None,))[0] is None:
            problems.append(f"REMARK: {rid} not marked")
            continue
        sc, why = got[rid]
        marks[it["sid"]][it["q"]] = {"score": sc, "reason": why, "source": "llm-remark",
                                     "first": marks[it["sid"]].get(it["q"], {}).get("score")}
    for sid, qs in load_overrides().items():
        for q, o in qs.items():
            if sid in marks:
                marks[sid][q] = {"score": o["score"], "reason": o["reason"], "source": "override",
                                 "llm": marks[sid].get(q, {}).get("score")}
    return marks, problems


def import_(overrides_csv: Path | None = None) -> None:
    if overrides_csv:
        print(f"merged {merge_overrides(overrides_csv)} overrides")
    marks, problems = collect()
    save_json(MDIR / "marks.json", marks)
    path = RESULTS / "designdoc_marks.csv"
    if path.exists():
        shutil.copyfile(path, path.with_suffix(".csv.bak"))
    m = load_json(MAP)
    ff = set(m["freeform"].values())
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "name"] + QIDS + ["designdoc_total", "comment"])
        for sid in sorted(marks):
            row = marks[sid]
            scores = [row.get(q, {}).get("score") for q in QIDS]
            done = all(s is not None for s in scores)
            notes = []
            if sid in ff:
                notes.append("free-form doc")
            autos = {r["reason"] for r in row.values() if r.get("source") == "auto"}
            if len(autos) == 1 and len([1 for r in row.values() if r.get("source") == "auto"]) == len(QIDS):
                notes.append(autos.pop())
            shared = [q for q in QIDS if row.get(q, {}).get("shared_with")]
            if shared:
                notes.append("identical answer to other students on " + " ".join(shared))
            ovr = [q for q in QIDS if row.get(q, {}).get("source") == "override"]
            if ovr:
                notes.append("TA override on " + " ".join(ovr))
            w.writerow([sid, load_meta(sid).get("name", "")] + ["" if s is None else s for s in scores]
                       + [sum(scores) if done else "", "; ".join(notes)])
    print(f"wrote {path} ({len(marks)} students); {len(problems)} problems")
    for p in problems[:30]:
        print("  ", p)


def stats() -> None:
    marks, problems = collect()
    print(f"{'Q':4s} {'0':>5s} {'1':>5s} {'2':>5s} {'none':>5s}  mean")
    for q in QIDS:
        c = Counter(marks[s].get(q, {}).get("score") for s in marks)
        n = c[0] + c[1] + c[2]
        mean = (c[1] + 2 * c[2]) / n if n else 0
        odd = "  <- check" if n and (c[2] / n > 0.9 or c[0] / n > 0.5) else ""
        print(f"{q:4s} {c[0]:5d} {c[1]:5d} {c[2]:5d} {c[None]:5d}  {mean:.2f}{odd}")
    totals = [sum(marks[s][q]["score"] for q in QIDS) for s in marks if all(q in marks[s] for q in QIDS)]
    if totals:
        totals.sort()
        print(f"totals: n={len(totals)} median={totals[len(totals) // 2]} min={totals[0]} max={totals[-1]}")
    print(f"{len(problems)} problems")


def page() -> None:
    m = load_json(MAP)
    marks, _ = collect()
    data = {"q": QUESTIONS, "qids": QIDS, "items": [], "freeform": []}
    for iid, it in m["items"].items():
        first = marks[it["members"][0]].get(it["q"], {})
        llm = first.get("llm", first.get("score")) if first.get("source") == "override" else first.get("score")
        data["items"].append({"id": iid, "q": it["q"], "members": it["members"], "text": it["text"],
                              "score": llm, "reason": first.get("reason", "") if first.get("source") != "override" else ""})
    for fid, sid in m["freeform"].items():
        data["freeform"].append({"id": fid, "sid": sid, "text": (_doc(sid).get("answers") or {}).get("FREEFORM", ""),
                                 "marks": {q: [marks[sid].get(q, {}).get("score"), marks[sid].get(q, {}).get("reason", "")]
                                           for q in QIDS}})
    ov = {f"{sid}|{q}": o["score"] for sid, qs in load_overrides().items() for q, o in qs.items()}
    blob = json.dumps(data).replace("</", "<\\/")
    page = PAGE.replace("__DATA__", blob).replace("__OV__", json.dumps(ov))
    (RESULTS / "designdoc_marking.html").write_text(page)
    print(f"wrote {RESULTS / 'designdoc_marking.html'}")


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>Design doc marking</title>
<style>
body{font:14px system-ui,sans-serif;margin:0;background:#fff;color:#111}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ccc;padding:8px 16px;z-index:2}
header button,header select{margin-right:6px}
main{padding:8px 16px}
.card{border:1px solid #ddd;border-radius:6px;margin:8px 0;padding:8px}
.card.sel{outline:2px solid #2a6df4}
.card pre{white-space:pre-wrap;margin:6px 0;background:#f6f6f6;padding:6px;border-radius:4px;max-height:22em;overflow:auto}
.m{color:#555;font-size:12px}.sc{font-weight:600;padding:1px 6px;border-radius:4px;border:1px solid #999}
.s0{background:#fde2e1}.s1{background:#fff1c2}.s2{background:#d9f2dc}.ov{outline:2px solid #b0f}
.reason{color:#444;font-style:italic}
@media (prefers-color-scheme: dark){body,header{background:#161616;color:#ddd}.card{border-color:#333}
.card pre{background:#222}.m,.reason{color:#aaa}.s0{background:#5a2422}.s1{background:#5a4a12}.s2{background:#1f4a27}}
</style></head><body>
<header>
<select id="q"></select>
<label><input type="checkbox" id="only1"> only score 1</label>
<span class="m">j/k move, 0/1/2 override, u undo override</span>
<button id="exp">Export overrides CSV</button> <span id="cnt" class="m"></span>
</header><main id="main"></main>
<script>
const D=__DATA__, SEED=__OV__;
const KEY="pgrade-designdoc-overrides";
let ov=Object.assign({},SEED,JSON.parse(localStorage.getItem(KEY)||"{}"));
const save=()=>{localStorage.setItem(KEY,JSON.stringify(ov));count()};
const esc=s=>String(s??"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
const qs=document.getElementById("q");
for(const q of D.qids) qs.add(new Option(q+": "+D.q[q],q));
if(D.freeform.length) qs.add(new Option("Free-form documents","FREEFORM"));
let cards=[],sel=0;
function count(){document.getElementById("cnt").textContent=Object.keys(ov).length+" overrides"}
function cur(sid,q,def){const k=sid+"|"+q;return k in ov?[ov[k],true]:[def,false]}
function render(){
  const q=qs.value,main=document.getElementById("main");main.innerHTML="";cards=[];
  if(q==="FREEFORM"){
    for(const f of D.freeform){
      const el=document.createElement("div");el.className="card";
      let rows=D.qids.map(x=>{const [s,o]=cur(f.sid,x,f.marks[x][0]);
        return `<div data-q="${x}">${x} <span class="sc s${s} ${o?"ov":""}">${s??"-"}</span> <span class="reason">${esc(f.marks[x][1])}</span></div>`}).join("");
      el.innerHTML=`<b>${f.sid}</b> <span class="m">(${f.id}, free-form)</span>${rows}<details><summary>document</summary><pre>${esc(f.text)}</pre></details>`;
      el.dataset.sids=JSON.stringify([f.sid]);main.appendChild(el);cards.push(el);
    }
  } else {
    for(const it of D.items.filter(i=>i.q===q)){
      const [s,o]=cur(it.members[0],q,it.score);
      if(document.getElementById("only1").checked && s!==1) continue;
      const el=document.createElement("div");el.className="card";
      el.dataset.sids=JSON.stringify(it.members);el.dataset.q=q;
      el.innerHTML=`<span class="sc s${s} ${o?"ov":""}">${s??"-"}</span> <b>${esc(it.members.join(", "))}</b>
        ${it.members.length>1?`<span class="m">identical answer x${it.members.length}</span>`:""}
        <div class="reason">${esc(it.reason)}</div><pre>${esc(it.text)}</pre>`;
      main.appendChild(el);cards.push(el);
    }
  }
  sel=Math.min(sel,cards.length-1);mark();
}
function mark(){cards.forEach((c,i)=>c.classList.toggle("sel",i===sel));cards[sel]?.scrollIntoView({block:"nearest"})}
document.addEventListener("keydown",e=>{
  if(e.target.tagName==="SELECT"||e.target.tagName==="INPUT")return;
  if(e.key==="j"){sel=Math.min(cards.length-1,sel+1);mark()}
  else if(e.key==="k"){sel=Math.max(0,sel-1);mark()}
  else if(["0","1","2","u"].includes(e.key)&&cards[sel]){
    const c=cards[sel];let q=c.dataset.q;
    if(qs.value==="FREEFORM"){q=prompt("Question id (A1..B11)?");if(!D.qids.includes(q))return}
    for(const sid of JSON.parse(c.dataset.sids)){const k=sid+"|"+q;
      if(e.key==="u")delete ov[k];else ov[k]=+e.key}
    save();const s=sel;render();sel=s;mark();
  }
});
qs.onchange=()=>{sel=0;render()};document.getElementById("only1").onchange=render;
document.getElementById("exp").onclick=()=>{
  const lines=["student_id,question,score,reason"];
  for(const [k,v] of Object.entries(ov)){const [sid,q]=k.split("|");lines.push(`${sid},${q},${v},TA override`)}
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([lines.join("\n")+"\n"],{type:"text/csv"}));
  a.download="designdoc_overrides.csv";a.click();
};
count();render();
</script></body></html>
"""
