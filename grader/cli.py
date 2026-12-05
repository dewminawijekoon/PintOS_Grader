"""Command line: python -m grader <stage> [options]."""
from __future__ import annotations

import argparse
from pathlib import Path

from grader import common


def _sids(args) -> list[str]:
    sids = [s for s in common.all_sids() if not s.startswith("_")]
    if getattr(args, "ids", None):
        want = set(args.ids.split(","))
        sids = [s for s in sids if s in want]
    return sids


def cmd_ingest(a):
    from grader import ingest
    ingest.run(Path(a.export) if a.export else None, a.ids.split(",") if a.ids else None, a.force)


def cmd_inspect(a):
    from grader.inspect_tree import inspect
    from collections import Counter
    c = Counter()
    for sid in _sids(a):
        m = inspect(sid)
        c[(m.get("variant"), m.get("tree_status"))] += 1
    for k, v in sorted(c.items(), key=lambda kv: -kv[1]):
        print(f"  {v:4d}  variant={k[0]}  tree={k[1]}")


def cmd_normalize(a):
    from grader.normalize import normalize
    for sid in _sids(a):
        m = normalize(sid)
        if m.get("merged_sources") or m.get("tests_modified"):
            print(f"{sid}: merged={m.get('merged_sources')} tests_modified={len(m.get('tests_modified', []))}")
    print("normalize done")


def cmd_grade(a):
    from grader import runner
    from grader.normalize import normalize
    sids = _sids(a)
    if not a.skip_normalize:
        for sid in sids:
            if a.force or not (common.student_dir(sid) / "results.json").exists():
                normalize(sid)
    runner.run(sids, jobs=a.jobs, force=a.force, runs=a.runs, run_timeout=a.run_timeout, cpus=a.cpus,
               test_jobs=a.test_jobs, memory=a.memory, keep_work=a.keep_work, cpuset=a.cpuset,
               cpu_shares=a.cpu_shares)


def cmd_calibrate(a):
    """Grade the three untouched baselines: each must build, run all 76 tests and score ~0."""
    from grader import runner, scoring
    from grader.normalize import normalize
    for v in common.VARIANTS:
        sid = f"_base_{v}"
        common.save_json(common.student_dir(sid) / "meta.json",
                         {"sid": sid, "tree": str(common.base_src(v).relative_to(common.ROOT)), "variant": v,
                          "tree_status": "full", "flags": []})
        normalize(sid)
    sids = [f"_base_{v}" for v in common.VARIANTS]
    runner.run(sids, jobs=3, force=True, runs=a.runs, run_timeout=a.run_timeout, cpus=a.cpus, test_jobs=a.test_jobs,
               memory="2g", keep_work=False, cpuset=a.cpuset, cpu_shares=a.cpu_shares)
    n = len(scoring.all_tests())
    for sid in sids:
        r = common.load_json(common.student_dir(sid) / "results.json", {})
        ran = sum(1 for t in scoring.all_tests()
                  if (common.student_dir(sid) / "runs" / "run1" / (t + ".result")).exists())
        print(f"{sid}: status={r.get('status')} build_ok={r.get('build_ok')} results={ran}/{n} "
              f"total={r.get('score', {}).get('total')} passed={sorted(t for t, p in r.get('passes', {}).items() if p)}")


def cmd_diff(a):
    from grader.diffing import extract
    for sid in _sids(a):
        extract(sid)
    print("diff done")


def cmd_plagiarism(a):
    from grader import plagiarism
    plagiarism.run(_sids(a), threshold=a.threshold)


def cmd_signals(a):
    from grader import signals
    signals.run(_sids(a), since=getattr(a, "since", None) or "2026-08-01")


def cmd_docs(a):
    from grader import designdoc
    designdoc.run(_sids(a), jplag=not a.no_jplag)


def cmd_marking(a):
    from grader import marking
    if a.action == "export":
        marking.export(_sids(a))
    elif a.action == "import":
        marking.import_(Path(a.overrides) if a.overrides else None)
    elif a.action == "stats":
        marking.stats()
    elif a.action == "page":
        marking.page()


def cmd_moodle(a):
    from grader import moodle
    if a.action == "sheet":
        moodle.build_sheet(_sids(a))
    else:
        if not a.worksheet:
            raise SystemExit("--worksheet <Grades-....csv downloaded from Moodle> is required")
        moodle.upload(_sids(a), Path(a.worksheet))


def cmd_groups(a):
    from grader import groups
    groups.run(_sids(a), threshold=a.threshold)


def cmd_report(a):
    from grader import report
    report.run(_sids(a), test_weight=a.test_weight, doc_max=a.doc_max)


def cmd_all(a):
    cmd_ingest(a)
    cmd_inspect(a)
    cmd_diff(a)
    cmd_plagiarism(a)
    cmd_signals(a)
    cmd_docs(a)
    cmd_groups(a)
    if not a.no_grade:
        cmd_grade(a)
    cmd_report(a)


def main():
    p = argparse.ArgumentParser(prog="grader", description="PintOS Project 2 batch autograder")
    p.add_argument("--ids", help="comma-separated student IDs to restrict to")
    sub = p.add_subparsers(dest="cmd", required=True)

    def grade_opts(s):
        s.add_argument("--jobs", type=int, default=6, help="students graded in parallel")
        s.add_argument("--runs", type=int, default=3, help="full test-suite runs per student")
        s.add_argument("--run-timeout", type=int, default=2400, help="seconds per test-suite run")
        s.add_argument("--cpus", type=float, default=1.0, help="CPUs per container")
        s.add_argument("--test-jobs", type=int, default=1, help="tests run concurrently inside a container")
        s.add_argument("--memory", default="2g")
        s.add_argument("--cpuset", help="restrict containers to these host CPUs, e.g. 1-5,7-11")
        s.add_argument("--cpu-shares", type=int, default=256, help="Docker CPU weight (1024 = normal)")
        s.add_argument("--keep-work", action="store_true")
        s.add_argument("--skip-normalize", action="store_true")

    s = sub.add_parser("ingest", help="unpack the Moodle export and nested archives")
    s.add_argument("--export", help="Moodle bulk-download zip")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_ingest)
    sub.add_parser("inspect", help="locate trees, detect variant").set_defaults(fn=cmd_inspect)
    sub.add_parser("normalize", help="build work trees with the canonical harness").set_defaults(fn=cmd_normalize)
    s = sub.add_parser("grade", help="build + run tests in Docker")
    grade_opts(s)
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_grade)
    s = sub.add_parser("calibrate", help="grade the untouched baselines (sanity check)")
    s.add_argument("--runs", type=int, default=1)
    s.add_argument("--run-timeout", type=int, default=2400)
    s.add_argument("--cpus", type=float, default=1.0)
    s.add_argument("--test-jobs", type=int, default=1)
    s.add_argument("--cpuset")
    s.add_argument("--cpu-shares", type=int, default=256)
    s.set_defaults(fn=cmd_calibrate)
    sub.add_parser("diff", help="extract each student's changes vs their baseline").set_defaults(fn=cmd_diff)
    s = sub.add_parser("plagiarism", help="JPlag + exact-copy detection")
    s.add_argument("--threshold", type=float, default=0.6)
    s.set_defaults(fn=cmd_plagiarism)
    s = sub.add_parser("signals", help="AI-usage signals (heuristics)")
    s.add_argument("--since", default="2026-08-01", help="ignore git commits before this date (upstream history)")
    s.set_defaults(fn=cmd_signals)
    s = sub.add_parser("docs", help="design doc (lab quiz) extraction and checks")
    s.add_argument("--no-jplag", action="store_true")
    s.set_defaults(fn=cmd_docs)
    s = sub.add_parser("marking", help="design-doc marking: export batches, import marks, stats, override page")
    s.add_argument("action", choices=["export", "import", "stats", "page"])
    s.add_argument("--overrides", help="CSV exported from the override page (with import)")
    s.set_defaults(fn=cmd_marking)
    s = sub.add_parser("moodle", help="final marks sheet, feedback and Moodle grading-worksheet upload")
    s.add_argument("action", choices=["sheet", "upload"])
    s.add_argument("--worksheet", help="grading worksheet CSV downloaded from Moodle (for upload)")
    s.set_defaults(fn=cmd_moodle)
    s = sub.add_parser("groups", help="cluster students sharing code or design-doc text")
    s.add_argument("--threshold", type=float, default=0.6)
    s.set_defaults(fn=cmd_groups)
    s = sub.add_parser("report", help="write results.csv and review.html")
    s.add_argument("--test-weight", type=float, help="percent of final grade from tests, e.g. 60")
    s.add_argument("--doc-max", type=float, help="maximum design-doc mark, for the final column")
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser("all", help="run every stage")
    s.add_argument("--export")
    s.add_argument("--force", action="store_true")
    s.add_argument("--threshold", type=float, default=0.6)
    s.add_argument("--no-jplag", action="store_true")
    s.add_argument("--no-grade", action="store_true")
    s.add_argument("--test-weight", type=float)
    s.add_argument("--doc-max", type=float)
    grade_opts(s)
    s.set_defaults(fn=cmd_all)

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
