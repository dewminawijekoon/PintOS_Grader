# PintOS Project 2 Grader

Grades PintOS **Project 2 (User Programs)** submissions for a whole class from a Moodle bulk
download. It also produces plagiarism, AI-usage and design-doc evidence for manual review.

Students may start from any of three PintOS variants. All of them are graded with the same tests
and weights:

| Variant | Source |
|---|---|
| JHU cs318 fork | `jhu-cs318/pintos` |
| PKU | `PKU-OS/pintos` |
| Stanford original | `pintos.tar.gz` |

Nothing leaves the grading machine: no LLMs are used, and the plagiarism check (JPlag) runs locally.

## How it works

```
Moodle zip ─► ingest ─► inspect ─► normalize ─► grade (Docker, 3 runs) ─┐
                          │                                             ├─► report
                          └─► diff ─► plagiarism / signals / docs ──────┘
```

| Stage | What it does |
|---|---|
| `ingest` | Unpacks the export and every nested archive. Archives are detected by magic bytes, so `.zip` files without an extension and tarballs named `.bz2` both work. Extraction blocks path traversal and symlinks, and skips `__MACOSX` and `build/`. |
| `inspect` | Finds the `src/` tree and picks the best copy if there are several. Detects the variant (jhu / pku / stanford) by counting files that are byte-identical to each baseline. |
| `normalize` | Copies the student's kernel code (`threads/ userprog/ filesys/ devices/ lib/`) unchanged except CRLF→LF. Replaces **all harness files** (`tests/`, `utils/`, Makefiles, `Make.vars`) with the PKU copy, and merges any `*_SRC +=` lines the student added. Edits to graded tests are recorded, then overwritten. |
| `grade` | One container per student: `--network none`, 1 CPU, 2 GB RAM, pid limit. Builds once and runs the 76-test suite **3 times**. |
| `diff` | Saves each student's own changes relative to their baseline (`student.diff`, `changed/`). |
| `plagiarism` | Runs JPlag (C mode) on the changed files, with all three baselines as base code. Also finds students whose added code is identical once comments and whitespace are removed. |
| `signals` | Rule-based AI-usage indicators (see below). |
| `docs` | Design doc = lab quiz. Finds the doc (DESIGNDOC, md, txt, pdf, docx) and splits it into the answers to A1–A4 and B1–B11. Flags missing or incomplete docs, free-form docs, Project 1 docs and doc/code mismatches. Checks for copying with paragraph hashing and JPlag text mode. |
| `groups` | Clusters students linked by identical code, JPlag similarity ≥ 0.6, or shared design-doc text. Writes `results/groups.json`. |
| `marking` | Design-doc marking (0–2 per question, rubric in `grader/rubric.py`). `export` writes de-duplicated batches per question with opaque item ids; `import` merges the marker's TSV output and TA overrides into `results/designdoc_marks.csv`; `stats` shows score distributions; `page` writes the keyboard override page `results/designdoc_marking.html`. |
| `report` | Writes `results/results.csv` and `results/review.html` (groups first, a "why" panel for each AI-signal flag). |

Each stage is resumable and stores its state in `results/students/<id>/`.

### Scoring
- Weights come from `tests/userprog/Grading`, which is identical in all three variants:

  | Test set | Weight |
  |---|---|
  | Functionality | 35% |
  | Robustness | 25% |
  | no-vm | 10% |
  | filesys/base | 30% |

- **Flaky tests get proportional credit.** A test earns `points × runs_passed / runs`; for example, a test passing 2 of 3 runs earns ⅔ of its points.
- `test_total_strict` (a test must pass every run) is also reported for comparison.

### Edge cases are flagged, never penalised automatically
`review_flags` in `results.csv` can contain:

| Flag | Meaning |
|---|---|
| `no_code` | No PintOS tree in the submission. |
| `partial_overlay` | Only edited files were submitted; they were overlaid on their baseline. |
| `multiple_trees_differ` | Several different copies of the code were submitted. |
| `variant_ambiguous` | The starting variant could not be determined. |
| `tests_modified` | The student edited graded test files. |
| `build_failed` | The kernel did not build. |
| `run_timeout` | A test run hit the time limit. |
| `plagiarism_high` | JPlag average similarity ≥ 0.6. |
| `exact_copy` | Identical added code to another student. |
| `ai_signals` | Two or more AI-usage indicators. |
| `designdoc_missing` | No design doc found. |
| `designdoc_project1` | A Project 1 design doc was submitted instead. |
| `designdoc_freeform` | Doc does not follow the A1–B11 template; mark it manually. |
| `designdoc_incomplete` | Some template questions are unanswered. |
| `designdoc_unanswered` | The template is present but almost nothing is answered. |
| `designdoc_code_mismatch` | The doc names identifiers that don't exist in the code. |
| `designdoc_copy` | Doc text shared with or very similar to another student's. |

### AI-usage signals are evidence only
These indicators are computed on the student's own added code:
- comment density compared with the class;
- stock "LLM phrases" in comments;
- Unicode punctuation or emoji in source;
- K&R braces in Pintos's GNU-style code;
- git history: only commits after `--since`, excluding the cloned upstream history.

A student is flagged only when two or more indicators fire. Decide with a viva, not with this flag.
Each fired indicator lists its evidence in `review.html`: file:line of the matching comments or
characters, the class median and 90th percentile, the K&R function names, and the commit subjects.

## Setup (grading server)

Requirements:
- x86-64 Linux with Docker, and your user in the `docker` group
- Python ≥ 3.10
- Java 21
- `git`, `curl`, `unrar`, `poppler-utils`
- About 15 GB of free disk space

```bash
git clone <this repo> pintos-grader && cd pintos-grader
./setup.sh                                  # venv, baselines (pinned), JPlag, Docker image (pinned digest)
.venv/bin/python -m grader calibrate        # the three untouched baselines must build, run 76 tests, score ~0
```

## Running

```bash
PY=.venv/bin/python
# Copy the Moodle "Download all submissions" zip to the server first.
$PY -m grader ingest --export submissions.zip
$PY -m grader inspect
$PY -m grader --ids <id1>,<id2>,<id3>,<id4>,<id5> grade --jobs 5   # pilot: mix of variants
$PY -m grader grade --jobs 6               # everyone (resumable; ~4-6 h on 6 cores)
$PY -m grader diff
$PY -m grader plagiarism
$PY -m grader signals --since 2026-08-01
$PY -m grader docs
$PY -m grader groups
$PY -m grader report                       # results/results.csv, results/review.html
```

Run the long `grade` step inside `tmux` or with `nohup`. Re-running a step skips students who are
already done; add `--force` to redo them.

**Shared server etiquette:**
- `--jobs` × `--cpus` must stay below the core count.
- Containers run with low CPU weight (`--cpu-shares 256`), so other workloads win when CPUs are contended.
- Use `--cpuset` to keep the grader off cores another job needs. For example, on a 6-core/12-thread
  CPU where core 0 is CPUs 0 and 6, `--cpuset 1-5,7-11 --jobs 5` leaves core 0 free.
- The grader only creates containers named `pgrade-*` and never touches other containers or images.

### Manual work
1. Open `results/review.html` and work through the flagged students.
2. Design docs, either by hand or with an LLM marker:
   - By hand: open `results/designdoc_review.html` and fill in `results/designdoc_marks.csv`.
   - With a marker: run `marking export`. The marker reads `results/marking/batches/` (rubric
     included; students appear only as item ids) and writes `results/marking/out/<Q>.tsv`.
     Then run `marking import`, `marking stats` and `marking page`. Override marks in the
     page with the keys 0/1/2, export the CSV, and run `marking import --overrides <csv>`.
     Overrides always win. `import` backs up the previous CSV to `.csv.bak`.
3. Run `$PY -m grader report --test-weight 60 --doc-max <max doc mark>` to add a `final` column.
4. View the plagiarism report with
   `java -jar tools/jplag.jar -M VIEW results/plagiarism/code/jplag.jplag`.
5. Fix wrong tree or variant choices in `overrides.json` (see `overrides.example.json`), then
   re-run `inspect` and `grade --force --ids ...`.

### Optional reference corpus
Put public or known solutions under `corpus/<name>/{threads,userprog,...}`. They are compared
against students only (JPlag `-old`), never against each other.

## Privacy
`submissions/`, `results/` and `work/` hold student data and are git-ignored. Do not commit or
publish them.
