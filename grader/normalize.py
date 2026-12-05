"""Stage 3: build work/<sid>/src = student kernel code + the canonical (PKU) harness.

Student code (threads/ userprog/ filesys/ devices/ lib/ vm/) is kept byte-for-byte except
for CRLF->LF. The harness - tests/, utils/, Make.config, Makefile.*, */Make.vars,
*/Makefile - is replaced by the canonical copy so every student is built and graded the
same way. Source files a student added via `xxx_SRC += ...` in Makefile.build are merged
into the canonical Makefile.build.
"""
from __future__ import annotations

import re
import shutil
import stat
from pathlib import Path

from grader.common import (ROOT, WORK, add_flag, base_src, canonical_src, file_hash, force_rmtree, is_text,
                           iter_files, load_json, load_meta, save_json, student_dir)

HARNESS_DIRS = ("tests", "utils")
HARNESS_FILES = ("Make.config", "Makefile", "Makefile.build", "Makefile.kernel", "Makefile.userprog",
                 "threads/Make.vars", "threads/Makefile", "userprog/Make.vars", "userprog/Makefile",
                 "filesys/Make.vars", "filesys/Makefile", "vm/Make.vars", "vm/Makefile",
                 "examples/Makefile")
GRADED_TEST_DIRS = ("tests/userprog", "tests/userprog/no-vm", "tests/filesys/base")
SRC_LINE = re.compile(r"^\s*([A-Za-z_/]+)_SRC\s*\+?=\s*(\S+\.[cS])\b")
MAX_COPY_BYTES = 2 * 1024 * 1024  # skip disk images, screenshots, binaries left in the tree


def _copy_tree(src: Path, dst: Path) -> None:
    for p in iter_files(src):
        if p.is_symlink() or p.stat().st_size > MAX_COPY_BYTES:
            continue
        if p.suffix in (".o", ".d", ".dsk", ".img") or p.name in ("kernel.bin", "loader.bin"):
            continue
        t = dst / p.relative_to(src)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, t)


def _crlf_to_lf(root: Path) -> int:
    n = 0
    for p in iter_files(root):
        if is_text(p):
            b = p.read_bytes()
            if b"\r\n" in b:
                p.write_bytes(b.replace(b"\r\n", b"\n"))
                n += 1
    return n


def _added_sources(student_mb: Path, canonical_mb: Path, tree: Path) -> list[str]:
    if not student_mb.exists():
        return []
    have = {m.group(2) for line in canonical_mb.read_text().splitlines() if (m := SRC_LINE.match(line))}
    out = []
    for line in student_mb.read_text(errors="replace").splitlines():
        m = SRC_LINE.match(line)
        if m and m.group(2) not in have and (tree / m.group(2)).exists():
            out.append(f"{m.group(1)}_SRC += {m.group(2)}")
            have.add(m.group(2))
    return out


SHUTDOWN_PATCH = ("\n  /* Added by grader: power-off for modern QEMU (ACPI + isa-debug-exit),\n"
                  "     as in the PKU/JHU trees. */\n  outw (0xB004, 0x2000);\n  outb (0x501, 0x31);\n")


def _patch_shutdown(dest: Path) -> bool:
    """Make the kernel power off under the grader's QEMU, whatever the student's shutdown.c does.

    Original Stanford shutdown.c only uses the Bochs 0x8900 port, and some students rewrote
    shutdown_power_off() for their own setup (e.g. port 0xf4), which the grader's QEMU ignores,
    so every test would hang until its timeout. Power-off is not part of the assignment, so the
    PKU/JHU power-off writes are always inserted into the real (uncommented) function, after the
    console is flushed. If the student's own code already exits QEMU, these are harmless.
    """
    f = dest / "devices" / "shutdown.c"
    if not f.exists():
        return False
    text = f.read_text(errors="replace")
    if "Added by grader: power-off" in text:
        return False
    # Definition at column 0 (GNU style), so commented-out copies ("// shutdown_power_off") don't match.
    head = re.search(r"(?m)^(?:void\s+)?shutdown_power_off\s*\(\s*void\s*\)\s*\{", text)
    if not head:
        raise RuntimeError(f"{f}: cannot find shutdown_power_off() definition to patch")
    # End of the function body: first line that is a lone "}" at column 0 after the header.
    end = re.search(r"(?m)^\}", text[head.end():])
    body_end = head.end() + (end.start() if end else len(text) - head.end())
    body = text[head.end():body_end]
    anchor = None
    for pat in (r"serial_flush\s*\(\s*\)\s*;", r"printf\s*\(\s*\"Powering off[^;]*;"):
        for m in re.finditer(pat, body):
            line_start = body.rfind("\n", 0, m.start()) + 1
            if "//" not in body[line_start:m.start()]:
                anchor = head.end() + m.end()
                break
        if anchor:
            break
    if anchor is None:
        anchor = head.end()  # no flush/printf found: patch at the top of the body
    f.write_text(text[:anchor] + SHUTDOWN_PATCH + text[anchor:])
    return True


def _modified_vs_baseline(student_tree: Path, variant: str) -> tuple[list[str], list[str]]:
    """Harness files the student changed relative to their own baseline (CRLF-insensitive)."""
    base = base_src(variant)
    harness, graded_tests = [], []
    candidates = list(HARNESS_FILES)
    for d in HARNESS_DIRS:
        candidates += [str(p.relative_to(base)) for p in iter_files(base / d)]
    for rel in candidates:
        bp, sp = base / rel, student_tree / rel
        if not bp.exists() or not sp.exists():
            continue
        if file_hash(bp) != file_hash(sp):
            if any(rel.startswith(d + "/") and rel.count("/") == d.count("/") + 1 for d in GRADED_TEST_DIRS):
                graded_tests.append(rel)
            else:
                harness.append(rel)
    return harness, graded_tests


FIXES = ROOT / "results" / "fixes"


def apply_fix(sid: str, dest: Path) -> dict | None:
    """A build fix made by the grader (e.g. a file the student forgot to ship): results/fixes/<sid>/
    holds fix.json {"note": ...} and files/<path under src> copied over the student's tree."""
    d = FIXES / sid
    info = load_json(d / "fix.json")
    if not info:
        return None
    files = []
    for p in sorted((d / "files").rglob("*")):
        if p.is_file():
            rel = p.relative_to(d / "files")
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest / rel)
            files.append(str(rel))
    return {**info, "files": files}


def normalize(sid: str) -> dict:
    meta = load_meta(sid)
    if not meta.get("tree"):
        return meta
    tree = ROOT / meta["tree"]
    variant = meta["variant"]
    dest = WORK / sid / "src"
    force_rmtree(WORK / sid)
    dest.mkdir(parents=True)

    if meta.get("tree_status") == "partial_overlay":
        _copy_tree(base_src(variant), dest)  # fill in everything the student did not ship
    _copy_tree(tree, dest)
    fix = apply_fix(sid, dest)
    crlf = _crlf_to_lf(dest)

    harness_mod, tests_mod = _modified_vs_baseline(tree, variant)
    canon = canonical_src()
    added = _added_sources(dest / "Makefile.build", canon / "Makefile.build", dest)

    for d in HARNESS_DIRS:
        shutil.rmtree(dest / d, ignore_errors=True)
        shutil.copytree(canon / d, dest / d)
    for f in HARNESS_FILES:
        if (canon / f).exists():
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(canon / f, dest / f)
    if added:
        # Must go before SOURCES/OBJECTS: rule prerequisites are expanded when make reads them.
        mb = dest / "Makefile.build"
        text = mb.read_text()
        block = "# Sources added by the student (merged by grader)\n" + "\n".join(added) + "\n\n"
        m = re.search(r"(?m)^SOURCES\s*=", text)
        if not m:
            raise RuntimeError(f"{sid}: canonical Makefile.build has no SOURCES line")
        mb.write_text(text[: m.start()] + block + text[m.start():])
    for p in (dest / "utils").iterdir():
        if p.is_file() and (p.suffix in ("", ".pl") or p.name.startswith("pintos")):
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (dest / "tests" / "make-grade").chmod(0o755)
    shutdown_patched = _patch_shutdown(dest)

    meta["grader_fix"] = fix
    meta.update(crlf_files_fixed=crlf, harness_modified=harness_mod, tests_modified=tests_mod,
                merged_sources=added, shutdown_patched=shutdown_patched, normalized=True)
    if crlf:
        add_flag(meta, "crlf")
    if tests_mod:
        add_flag(meta, "tests_modified")
    save_json(student_dir(sid) / "meta.json", meta)
    return meta
