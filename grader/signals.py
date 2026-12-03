"""Stage 7: AI-usage *signals* - deterministic heuristics for a human reviewer.

Nothing here is a verdict. Each metric is computed per student on their own changed code,
then compared with the class distribution; outliers are listed with evidence. No LLM,
no network.

Metrics
- comment_ratio        comment lines / code lines in added code
- llm_phrases          stock phrases common in LLM-written comments, per 100 comment lines
- unicode_punct        curly quotes, em dashes, arrows, emoji in source
- knr_brace_ratio      share of the student's new functions using K&R braces in a GNU-style codebase
- doc_comment_ratio    share of new functions preceded by a block comment
- git                  commit count, active days, largest single-commit share (if .git shipped)
"""
from __future__ import annotations

import os
import re
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from grader.common import EXTRACTED, RESULTS, add_flag, load_meta, save_json, student_dir

LLM_PHRASES = [
    r"\bensure[sd]?\b", r"\bgraceful(ly)?\b", r"\brobust(ly|ness)?\b", r"\bedge cases?\b", r"\bhelper function\b",
    r"\bthis function\b", r"\bstep \d\b", r"\bnote:", r"\bimportant:", r"\bcrucial\b", r"\bproperly\b",
    r"\bseamless(ly)?\b", r"\bfor safety\b", r"\bsanity check\b", r"\bdefensive(ly)?\b", r"\bvalidate[sd]?\b",
    r"\butili[sz]e[sd]?\b", r"\bleverag(e|es|ing)\b", r"\bcomprehensive\b", r"\bin order to\b",
]
PHRASE_RE = re.compile("|".join(LLM_PHRASES), re.I)
UNICODE_RE = re.compile("[‘’“”–—→←…✓✔❌\U0001F300-\U0001FAFF]")
# Function definition header at column 0: "name (args)" possibly preceded by type on the same line.
FUNC_HEAD = re.compile(r"^(?:[A-Za-z_][\w\s\*]*?[\s\*])?([A-Za-z_]\w*)\s*\([^;]*\)\s*(\{)?\s*$")
KEYWORDS = {"if", "while", "for", "switch", "return", "sizeof", "else", "do"}


HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
MAX_EVIDENCE = 10


def _added(diff_text: str) -> list[tuple[str, int, str]]:
    """Added lines of student.diff as (file, line number in the student's file, text)."""
    out, f, n, in_hunk = [], "", 0, False
    for l in diff_text.splitlines():
        if l.startswith("+++ ") and not in_hunk:
            f = l[4:].split("\t")[0].removeprefix("student/")
            continue
        if l.startswith("--- ") and (not in_hunk or l.startswith("--- base/")):
            in_hunk = False
            continue
        m = HUNK_RE.match(l)
        if m:
            n, in_hunk = int(m.group(1)), True
        elif in_hunk and l.startswith("+"):
            out.append((f, n, l[1:]))
            n += 1
        elif in_hunk and l.startswith(" "):
            n += 1
    return out


def _added_lines(diff_text: str) -> list[str]:
    return [t for _, _, t in _added(diff_text)]


def _functions(lines: list[str], names: list[str] | None = None) -> tuple[int, int, int]:
    """(new functions, K&R-brace functions, functions with a block comment right above).

    If `names` is given, the names of K&R-brace functions are appended to it."""
    n = knr = doc = 0
    for i, line in enumerate(lines):
        if not line or line[0] in " \t#/*}" or line.rstrip().endswith(";"):
            continue
        m = FUNC_HEAD.match(line)
        if not m or m.group(1) in KEYWORDS:
            continue
        nxt = next((l for l in lines[i + 1:i + 3] if l.strip()), "")
        if not m.group(2) and nxt.strip() != "{":
            continue
        n += 1
        knr += bool(m.group(2))
        if m.group(2) and names is not None:
            names.append(m.group(1))
        prev = [l.strip() for l in lines[max(0, i - 3):i] if l.strip()]
        # GNU style puts the return type on the line above; skip it when looking for a comment.
        if prev and not prev[-1].endswith("*/") and len(prev) >= 2:
            prev = prev[:-1]
        doc += bool(prev and prev[-1].endswith("*/"))
    return n, knr, doc


def code_metrics(sid: str) -> dict:
    sdir = student_dir(sid)
    diff = (sdir / "student.diff").read_text(errors="replace") if (sdir / "student.diff").exists() else ""
    located = _added(diff)
    added = [t for _, _, t in located]
    added_text = "\n".join(added)
    is_comment = [bool(re.match(r"\s*(/\*|\*|//)", l) or "/*" in l or "//" in l) for l in added]
    comment_lines = [l for l, c in zip(added, is_comment) if c]
    code_lines = [l for l, c in zip(added, is_comment) if l.strip() and not c]
    comments_text = "\n".join(comment_lines)
    phrases = PHRASE_RE.findall(comments_text)
    knr_names: list[str] = []
    n_funcs, knr, doc = _functions(added, knr_names)
    examples = [l.strip() for l in comment_lines if PHRASE_RE.search(l)][:5]
    phrase_ev, unicode_ev = [], []
    for (f, n, l), c in zip(located, is_comment):
        if c and len(phrase_ev) < MAX_EVIDENCE and (pm := PHRASE_RE.search(l)):
            phrase_ev.append({"file": f, "line": n, "match": pm.group(0), "text": l.strip()[:200]})
        if len(unicode_ev) < MAX_EVIDENCE and (um := UNICODE_RE.findall(l)):
            unicode_ev.append({"file": f, "line": n, "chars": "".join(sorted(set(um))), "text": l.strip()[:200]})
    return {
        "phrase_evidence": phrase_ev,
        "unicode_evidence": unicode_ev,
        "knr_functions": knr_names,
        "added_lines": len(added),
        "comment_ratio": round(len(comment_lines) / max(1, len(code_lines)), 3),
        "llm_phrases_per100": round(100 * len(phrases) / max(1, len(comment_lines)), 2),
        "unicode_punct": len(UNICODE_RE.findall(added_text)),
        "knr_brace_ratio": round(knr / n_funcs, 2) if n_funcs else None,
        "doc_comment_ratio": round(doc / n_funcs, 2) if n_funcs else None,
        "new_functions": n_funcs,
        "phrase_examples": examples,
    }


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "-c", "core.fsmonitor=false", "-c", "core.pager=cat", "-c", "diff.external=",
           "-c", f"safe.directory={repo}", "-C", str(repo), "--no-pager", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60, errors="replace").stdout
    except subprocess.TimeoutExpired:
        return ""


def git_metrics(sid: str, since: int) -> dict | None:
    repos = [p.parent for p in (EXTRACTED / sid).rglob(".git") if p.is_dir()]
    if not repos:
        return None
    repo = max(repos, key=lambda r: len(_git(r, "rev-list", "--all")))
    log = _git(repo, "log", "--all", "--no-ext-diff", "--no-renames", "--numstat", "--format=@@%H|%at|%an|%ae|%P|%s")
    commits = []
    for block in log.split("@@")[1:]:
        head, _, rest = block.partition("\n")
        h, at, an, ae, parents, subj = (head.split("|", 5) + [""] * 6)[:6]
        ins = files = 0
        for ln in rest.splitlines():
            parts = ln.split("\t")
            if len(parts) == 3 and parts[0].isdigit() and re.search(r"(^|/)(userprog|threads|filesys)/[^/]+\.[ch]$", parts[2]):
                ins += int(parts[0])
                files += 1
        commits.append({"t": int(at or 0), "author": an, "email": ae, "subject": subj, "ins": ins,
                        "root": not parents.strip(), "files": files})
    if not commits:
        return {"repo": str(repo.relative_to(EXTRACTED)), "commits": 0}
    commits.sort(key=lambda c: c["t"])
    upstream = sum(1 for c in commits if c["t"] < since)
    # Ignore upstream history (cloned JHU/PKU repos), the root commit and bulk imports.
    commits = [c for c in commits if c["t"] >= since and not c["root"] and c["files"] < 40]
    if not commits:
        return {"repo": str(repo.relative_to(EXTRACTED)), "commits": 0, "upstream_commits": upstream}
    total_ins = sum(c["ins"] for c in commits) or 1
    days = {c["t"] // 86400 for c in commits}
    return {
        "repo": str(repo.relative_to(EXTRACTED)),
        "upstream_commits": upstream,
        "commits": len(commits),
        "active_days": len(days),
        "span_hours": round((commits[-1]["t"] - commits[0]["t"]) / 3600, 1),
        "largest_commit_share": round(max(c["ins"] for c in commits) / total_ins, 2),
        "authors": sorted({f"{c['author']} <{c['email']}>" for c in commits}),
        "subjects": [c["subject"] for c in commits][-15:],
    }


def _outliers(values: dict[str, float | None], z: float = 2.0) -> set[str]:
    xs = [v for v in values.values() if v is not None]
    if len(xs) < 10:
        return set()
    mu, sd = statistics.mean(xs), statistics.pstdev(xs) or 1e-9
    return {s for s, v in values.items() if v is not None and (v - mu) / sd >= z}


def run(sids: list[str], since: str = "2026-08-01") -> None:
    since_ts = int(datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    allm = {}
    for sid in sids:
        m = code_metrics(sid)
        m["git"] = git_metrics(sid, since_ts)
        allm[sid] = m
    out_ratio = _outliers({s: m["comment_ratio"] for s, m in allm.items() if m["added_lines"] >= 50})
    out_phr = _outliers({s: m["llm_phrases_per100"] for s, m in allm.items() if m["added_lines"] >= 50})
    def dist(key):
        xs = sorted(m[key] for m in allm.values() if m["added_lines"] >= 50 and m[key] is not None)
        return {"median": xs[len(xs) // 2], "p90": xs[int(len(xs) * 0.9)]} if xs else {}
    class_ratio, class_phr = dist("comment_ratio"), dist("llm_phrases_per100")

    def ev(items):
        return [f"{e['file']}:{e['line']}  {e['text']}" for e in items]

    summary = {}
    for sid, m in allm.items():
        sig, why = [], []
        if sid in out_ratio:
            sig.append(f"comment ratio {m['comment_ratio']} (class outlier)")
            why.append({"signal": sig[-1], "detail": f"{m['comment_ratio']} comment lines per code line in added code; "
                        f"class median {class_ratio.get('median')}, 90th percentile {class_ratio.get('p90')}",
                        "evidence": []})
        if sid in out_phr:
            sig.append(f"LLM-style phrases {m['llm_phrases_per100']}/100 comment lines")
            why.append({"signal": sig[-1], "detail": f"class median {class_phr.get('median')}, "
                        f"90th percentile {class_phr.get('p90')}; matched words shown first",
                        "evidence": [f"[{e['match']}] " + s for e, s in zip(m["phrase_evidence"], ev(m["phrase_evidence"]))]})
        if m["unicode_punct"] >= 3:
            sig.append(f"{m['unicode_punct']} unicode punctuation/emoji chars in code")
            why.append({"signal": sig[-1], "detail": "curly quotes, dashes, arrows or emoji rarely typed in C code",
                        "evidence": [f"[{e['chars']}] " + s for e, s in zip(m["unicode_evidence"], ev(m["unicode_evidence"]))]})
        if m["knr_brace_ratio"] is not None and m["new_functions"] >= 3 and m["knr_brace_ratio"] >= 0.8:
            sig.append(f"K&R braces in {m['knr_brace_ratio']:.0%} of new functions (Pintos uses GNU style)")
            why.append({"signal": sig[-1], "detail": f"{len(m['knr_functions'])} of {m['new_functions']} new functions "
                        "open the brace on the header line", "evidence": m["knr_functions"][:20]})
        # doc_comment_ratio is recorded but not flagged: Pintos style comments every function.
        g = m["git"]
        if g and g.get("commits", 0) >= 1 and m["added_lines"] >= 100:
            gsig = []
            if g["commits"] <= 2 or g["largest_commit_share"] >= 0.9:
                gsig.append(f"git: {g['commits']} commits, largest commit = {g['largest_commit_share']:.0%} of insertions")
            if g["span_hours"] < 2 and g["commits"] > 2:
                gsig.append(f"git: all {g['commits']} commits within {g['span_hours']} h")
            for s in gsig:
                sig.append(s)
                why.append({"signal": s, "detail": f"{g['commits']} student commits on {g['active_days']} day(s), "
                            f"span {g['span_hours']} h, {m['added_lines']} added lines; commit subjects:",
                            "evidence": g.get("subjects", [])})
        m["signals"] = sig
        m["why"] = why
        summary[sid] = m
        save_json(student_dir(sid) / "signals.json", m)
        meta = load_meta(sid)
        meta["ai_signals"] = sig
        meta["ai_why"] = why
        meta["flags"] = [f for f in meta.get("flags", []) if f != "ai_signals"]
        if len(sig) >= 2:
            add_flag(meta, "ai_signals")
        save_json(student_dir(sid) / "meta.json", meta)
    save_json(RESULTS / "signals_summary.json", summary)
    print(f"signals: {sum(1 for m in summary.values() if len(m['signals']) >= 2)} students with >=2 signals")
