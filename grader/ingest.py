"""Stage 1: unpack the Moodle bulk export and every nested archive inside it.

Archives are recognised by magic bytes (students upload zips without extension and
tarballs named .bz2). Extraction is defensive: no path traversal, no symlinks, no
device files, Windows separators converted, junk (__MACOSX, ._*, build/, *.o) skipped,
and a size budget per student.
"""
from __future__ import annotations

import bz2
import gzip
import lzma
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

from grader.common import EXTRACTED, MOODLE_DIR_RE, RAW, SID_RE, add_flag, load_meta, save_json, student_dir

SKIP_PARTS = {"__MACOSX", "build", ".DS_Store"}
SKIP_SUFFIX = (".o", ".d")
# Zip-based document formats that must NOT be unpacked.
DOC_EXT = (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".jar", ".apk", ".epub")
MAX_BYTES_PER_STUDENT = 600 * 1024 * 1024
MAX_DEPTH = 5


def sniff(path: Path) -> str | None:
    """Return archive kind from magic bytes, or None."""
    if path.suffix.lower() in DOC_EXT:
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(300)
    except OSError:
        return None
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"\x1f\x8b"):
        return "gz"
    if head.startswith(b"BZh"):
        return "bz2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return None


class Budget:
    def __init__(self, limit: int):
        self.left = limit

    def take(self, n: int) -> bool:
        self.left -= n
        return self.left >= 0


def _safe_target(dest: Path, name: str) -> Path | None:
    name = name.replace("\\", "/").lstrip("/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    if any(p in SKIP_PARTS or p.startswith("._") for p in parts) or name.endswith(SKIP_SUFFIX):
        return None
    target = (dest / Path(*parts)).resolve()
    if not str(target).startswith(str(dest.resolve()) + os.sep):
        return None
    return target


def _write(target: Path, src, budget: Budget) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as out:
        while chunk := src.read(1 << 20):
            if not budget.take(len(chunk)):
                raise RuntimeError("size budget exceeded")
            out.write(chunk)


def _extract_tar(tf: tarfile.TarFile, dest: Path, budget: Budget) -> None:
    for m in tf:
        if not m.isfile():  # skips symlinks, hardlinks, devices
            continue
        t = _safe_target(dest, m.name)
        if t:
            with tf.extractfile(m) as s:
                _write(t, s, budget)


def extract_one(arch: Path, dest: Path, kind: str, budget: Budget) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if kind == "zip":
        with zipfile.ZipFile(arch) as z:
            for i in z.infolist():
                if i.is_dir() or ((i.external_attr >> 16) & 0o170000) == 0o120000:
                    continue
                t = _safe_target(dest, i.filename)
                if t:
                    with z.open(i) as s:
                        _write(t, s, budget)
    elif kind == "tar":
        with tarfile.open(arch, "r:") as tf:
            _extract_tar(tf, dest, budget)
    elif kind in ("gz", "bz2", "xz"):
        try:
            with tarfile.open(arch, "r:" + kind) as tf:
                _extract_tar(tf, dest, budget)
        except tarfile.ReadError:  # single compressed file, not a tarball
            opener = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}[kind]
            name = arch.name.rsplit(".", 1)[0] or "decompressed"
            with opener(arch) as s:
                _write(dest / name, s, budget)
    elif kind in ("rar", "7z"):
        # Extracted into a private temp dir first; only regular files are then copied over.
        tool = ["unrar", "x", "-idq", "-o+"] if kind == "rar" else ["7z", "x", "-y"]
        tmp = dest.parent / (dest.name + ".__tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        out_arg = [str(arch), str(tmp) + "/"] if kind == "rar" else [str(arch), f"-o{tmp}"]
        subprocess.run(tool + out_arg, check=True, stdout=subprocess.DEVNULL, timeout=600)
        for p in tmp.rglob("*"):
            if p.is_file() and not p.is_symlink():
                t = _safe_target(dest, str(p.relative_to(tmp)))
                if t:
                    with open(p, "rb") as s:
                        _write(t, s, budget)
        shutil.rmtree(tmp, ignore_errors=True)


def expand_tree(root: Path, budget: Budget, log: list[str]) -> None:
    """Repeatedly extract archives found under root (in place) up to MAX_DEPTH levels."""
    for _ in range(MAX_DEPTH):
        found = False
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in (".git",)]
            for fn in fns:
                p = Path(dp) / fn
                kind = sniff(p)
                if not kind:
                    continue
                found = True
                stem = fn
                for ext in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"):
                    if stem.lower().endswith(ext):
                        stem = stem[: -len(ext)]
                        break
                target = p.parent / (stem + "__x")
                try:
                    extract_one(p, target, kind, budget)
                except Exception as e:  # noqa: BLE001 - keep going, record it
                    log.append(f"extract failed: {p.relative_to(root)}: {e!r}")
                p.unlink()
        if not found:
            return
    log.append("max nesting depth reached")


def unpack_export(export_zip: Path) -> None:
    """Extract the outer Moodle zip into submissions/raw/ (kept untouched afterwards)."""
    RAW.mkdir(parents=True, exist_ok=True)
    extract_one(export_zip, RAW, "zip", Budget(20 * 1024**3))


def run(export_zip: Path | None = None, only: list[str] | None = None, force: bool = False) -> None:
    if export_zip:
        print(f"unpacking {export_zip} -> {RAW}")
        unpack_export(export_zip)
    if not RAW.exists():
        raise SystemExit(f"{RAW} not found: pass the Moodle export zip with --export")
    EXTRACTED.mkdir(parents=True, exist_ok=True)
    dirs = sorted(d for d in RAW.iterdir() if d.is_dir())
    seen: dict[str, Path] = {}
    for d in dirs:
        m = MOODLE_DIR_RE.match(d.name)
        sid = m.group("sid") if m else (SID_RE.search(d.name).group(1) if SID_RE.search(d.name) else d.name)
        if only and sid not in only:
            continue
        if sid in seen:
            print(f"WARNING: {sid} appears twice ({seen[sid].name}, {d.name}); using the latter")
        seen[sid] = d
        dest = EXTRACTED / sid
        meta = load_meta(sid)
        if dest.exists() and meta.get("ingested") and not force:
            continue
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(d, dest, symlinks=False, ignore_dangling_symlinks=True)
        log: list[str] = []
        expand_tree(dest, Budget(MAX_BYTES_PER_STUDENT), log)
        meta.update(sid=sid, name=(m.group("name").strip() if m else ""), moodle_id=(m.group("moodle") if m else ""),
                    raw_dir=d.name, extract_log=log, ingested=True,
                    uploaded_files=sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()))
        if log:
            add_flag(meta, "extract_problem")
        save_json(student_dir(sid) / "meta.json", meta)
        print(f"{sid}: extracted" + (f" ({len(log)} problems)" if log else ""))
    print(f"ingest done: {len(seen)} students")
