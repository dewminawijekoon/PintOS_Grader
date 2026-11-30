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


def _added_lines(diff_text: str) -> list[str]:
    return [l[1:] for l in diff_text.splitlines() if l.startswith("+") and not l.startswith("+++")]


def _functions(lines: list[str]) -> tuple[int, int, int]:
    """(new functions, K&R-brace functions, functions with a block comment right above)."""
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
        prev = [l.strip() for l in lines[max(0, i - 3):i] if l.strip()]
        # GNU style puts the return type on the line above; skip it when looking for a comment.
        if prev and not prev[-1].endswith("*/") and len(prev) >= 2:
            prev = prev[:-1]
        doc += bool(prev and prev[-1].endswith("*/"))
    return n, knr, doc


def code_metrics(sid: str) -> dict:
    sdir = student_dir(sid)
    diff = (sdir / "student.diff").read_text(errors="replace") if (sdir / "student.diff").exists() else ""
    added = _added_lines(diff)
    added_text = "\n".join(added)
    comment_lines = [l for l in added if re.match(r"\s*(/\*|\*|//)", l) or "/*" in l or "//" in l]
    code_lines = [l for l in added if l.strip() and l not in comment_lines]
    comments_text = "\n".join(comment_lines)
    phrases = PHRASE_RE.findall(comments_text)
    n_funcs, knr, doc = _functions(added)
    examples = [l.strip() for l in comment_lines if PHRASE_RE.search(l)][:5]
    return {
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
    summary = {}
    for sid, m in allm.items():
        sig = []
        if sid in out_ratio:
            sig.append(f"comment ratio {m['comment_ratio']} (class outlier)")
        if sid in out_phr:
            sig.append(f"LLM-style phrases {m['llm_phrases_per100']}/100 comment lines")
        if m["unicode_punct"] >= 3:
            sig.append(f"{m['unicode_punct']} unicode punctuation/emoji chars in code")
        if m["knr_brace_ratio"] is not None and m["new_functions"] >= 3 and m["knr_brace_ratio"] >= 0.8:
            sig.append(f"K&R braces in {m['knr_brace_ratio']:.0%} of new functions (Pintos uses GNU style)")
        # doc_comment_ratio is recorded but not flagged: Pintos style comments every function.
        g = m["git"]
        if g and g.get("commits", 0) >= 1 and m["added_lines"] >= 100:
            if g["commits"] <= 2 or g["largest_commit_share"] >= 0.9:
                sig.append(f"git: {g['commits']} commits, largest commit = {g['largest_commit_share']:.0%} of insertions")
            if g["span_hours"] < 2 and g["commits"] > 2:
                sig.append(f"git: all {g['commits']} commits within {g['span_hours']} h")
        m["signals"] = sig
        summary[sid] = m
        save_json(student_dir(sid) / "signals.json", m)
        meta = load_meta(sid)
        meta["ai_signals"] = sig
        meta["flags"] = [f for f in meta.get("flags", []) if f != "ai_signals"]
        if len(sig) >= 2:
            add_flag(meta, "ai_signals")
        save_json(student_dir(sid) / "meta.json", meta)
    save_json(RESULTS / "signals_summary.json", summary)
    print(f"signals: {sum(1 for m in summary.values() if len(m['signals']) >= 2)} students with >=2 signals")
