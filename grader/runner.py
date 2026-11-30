"""Stage 4: build each normalized tree and run the test suite N times inside Docker.

One fresh container per student: no network, CPU/memory/pid limits, only work/<sid>
mounted. The kernel is built once; the test suite is run `runs` times (outputs and
results cleared between runs). Raw *.result/*.output files of every run are kept in
results/students/<sid>/runs/runN/ for appeals.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from grader import scoring
from grader.common import ROOT, WORK, add_flag, load_meta, save_json, student_dir

DEFAULT_IMAGE = "pkuflyingpig/pintos:latest"
TOOLCHAIN_PATH = "/home/PKUOS/toolchain/x86_64/bin"

SCRIPT = r"""
set -u
export HOME=/tmp
export PATH=/w/src/utils:{toolchain}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
OUT=/w/out
finish() {{ chown -R {uid}:{gid} /w 2>/dev/null; }}
trap finish EXIT
cd /w/src/userprog
if ! timeout {build_timeout} make -j2 > $OUT/build.log 2>&1; then
  echo BUILD_FAILED > $OUT/status; exit 0
fi
for r in $(seq 1 {runs}); do
  find build/tests \( -name '*.output' -o -name '*.result' -o -name '*.errors' \) -delete 2>/dev/null
  rm -f build/results
  start=$(date +%s)
  timeout --kill-after=30 {run_timeout} make -C build -k -j{test_jobs} results > $OUT/run$r.log 2>&1
  echo "exit=$? seconds=$(( $(date +%s) - start ))" >> $OUT/run$r.log
  mkdir -p $OUT/run$r
  (cd build && find tests \( -name '*.result' -o -name '*.output' -o -name '*.errors' \) -print0 \
     | xargs -0 -r cp --parents -t $OUT/run$r)
done
echo DONE > $OUT/status
"""


def image_ref() -> str:
    pinned = ROOT / ".image"
    return os.environ.get("PGRADE_IMAGE") or (pinned.read_text().strip() if pinned.exists() else DEFAULT_IMAGE)


def _run_container(sid: str, runs: int, run_timeout: int, cpus: float, test_jobs: int, memory: str,
                   cpuset: str | None = None, cpu_shares: int = 256) -> tuple[str, float]:
    work = WORK / sid
    out = work / "out"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    script = SCRIPT.format(toolchain=TOOLCHAIN_PATH, uid=os.getuid(), gid=os.getgid(), runs=runs,
                           run_timeout=run_timeout, build_timeout=600, test_jobs=test_jobs)
    name = f"pgrade-{sid.lower()}-{uuid.uuid4().hex[:6]}"
    cmd = ["docker", "run", "--rm", "--name", name, "--network", "none",
           f"--cpus={cpus}", f"--memory={memory}", "--pids-limit=2048",
           # Low CPU weight: other workloads on a shared server win under contention.
           f"--cpu-shares={cpu_shares}", *([f"--cpuset-cpus={cpuset}"] if cpuset else []),
           "--security-opt", "no-new-privileges",
           "--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER",
           "-v", f"{work.resolve()}:/w", "-w", "/w", image_ref(), "bash", "-c", script]
    hard_limit = 600 + runs * (run_timeout + 60) + 120
    t0 = time.time()
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=open(out / "docker.log", "wb"), timeout=hard_limit)
        status = (out / "status").read_text().strip() if (out / "status").exists() else "CONTAINER_ERROR"
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        status = "HARD_TIMEOUT"
    return status, time.time() - t0


def _collect(run_dir: Path) -> dict[str, bool]:
    res = {}
    for t in scoring.all_tests():
        f = run_dir / (t + ".result")
        try:
            res[t] = f.read_text().split("\n", 1)[0].strip() == "PASS"
        except OSError:
            res[t] = False  # not run (timeout / crash) counts as failure
    return res


def grade_student(sid: str, runs: int = 3, run_timeout: int = 2400, cpus: float = 1.0, test_jobs: int = 1,
                  memory: str = "2g", keep_work: bool = False, cpuset: str | None = None,
                  cpu_shares: int = 256) -> dict:
    meta = load_meta(sid)
    sdir = student_dir(sid)
    if not meta.get("tree"):
        result = {"status": "NO_CODE", "build_ok": False, "score": scoring.score({}, runs)}
        save_json(sdir / "results.json", result)
        return result
    if not (WORK / sid / "src").exists():
        raise RuntimeError(f"{sid}: not normalized (run `normalize` first)")

    status, secs = _run_container(sid, runs, run_timeout, cpus, test_jobs, memory, cpuset, cpu_shares)
    out = WORK / sid / "out"
    dest = sdir / "runs"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(out, dest)

    build_ok = status not in ("BUILD_FAILED", "CONTAINER_ERROR") and (dest / "run1").exists()
    per_run = [_collect(dest / f"run{r}") for r in range(1, runs + 1) if (dest / f"run{r}").exists()]
    n = runs if build_ok else 0
    passes = {t: sum(r.get(t, False) for r in per_run) for t in scoring.all_tests()}
    sc = scoring.score(passes, n) if n else scoring.score({}, runs)
    timeouts = []
    for r in range(1, runs + 1):
        log = dest / f"run{r}.log"
        if log.exists() and "exit=124" in log.read_text(errors="replace"):
            timeouts.append(r)
    result = {
        "status": status, "build_ok": build_ok, "seconds": round(secs), "runs": n,
        "passes": passes, "score": sc,
        "failed": sorted(t for t, p in passes.items() if p == 0),
        "flaky": sorted(t for t, p in passes.items() if 0 < p < n),
        "run_timeouts": timeouts,
    }
    save_json(sdir / "results.json", result)
    if not build_ok:
        add_flag(meta, "build_failed")
    if timeouts or status == "HARD_TIMEOUT":
        add_flag(meta, "run_timeout")
    save_json(sdir / "meta.json", meta)
    if not keep_work:
        shutil.rmtree(WORK / sid, ignore_errors=True)
    return result


def run(sids: list[str], jobs: int = 6, force: bool = False, **kw) -> None:
    todo = [s for s in sids if force or not (student_dir(s) / "results.json").exists()]
    print(f"grading {len(todo)} students ({len(sids) - len(todo)} already done), {jobs} in parallel, image {image_ref()}")
    done = 0
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {ex.submit(grade_student, s, **kw): s for s in todo}
        for f in as_completed(futs):
            s = futs[f]
            done += 1
            try:
                r = f.result()
                print(f"[{done}/{len(todo)}] {s}: {r['status']} total={r['score']['total']} "
                      f"failed={len(r.get('failed', []))} flaky={len(r.get('flaky', []))} {r.get('seconds', 0)}s", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[{done}/{len(todo)}] {s}: ERROR {e!r}", flush=True)
