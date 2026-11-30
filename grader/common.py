"""Shared paths, constants and small helpers."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(os.environ.get("PGRADE_ROOT", Path(__file__).resolve().parent.parent))
BASELINES = ROOT / "baselines"
CANONICAL_VARIANT = "pku"  # harness used for every student (builds in pkuflyingpig/pintos)
VARIANTS = ("jhu", "pku", "stanford")
SUBMISSIONS = ROOT / "submissions"
RAW = SUBMISSIONS / "raw"
EXTRACTED = SUBMISSIONS / "extracted"
WORK = ROOT / "work"
RESULTS = ROOT / "results"
STUDENTS = RESULTS / "students"
OVERRIDES = ROOT / "overrides.json"

SID_RE = re.compile(r"(\d{6}[A-Z])")
MOODLE_DIR_RE = re.compile(r"^(?P<name>.*?)\s*(?P<sid>\d{6}[A-Z])_(?P<moodle>\d+)_assignsubmission_\w+$")

# Kernel directories that hold student work; everything else in src/ is harness.
KERNEL_DIRS = ("threads", "userprog", "filesys", "devices", "lib", "vm")
SOURCE_EXT = (".c", ".h", ".S")


def base_src(variant: str) -> Path:
    return BASELINES / variant / "src"


def canonical_src() -> Path:
    return base_src(CANONICAL_VARIANT)


def norm_bytes(b: bytes) -> bytes:
    """Normalize line endings so CRLF submissions compare equal to LF baselines."""
    return b.replace(b"\r\n", b"\n")


def file_hash(p: Path) -> str | None:
    try:
        return hashlib.sha1(norm_bytes(p.read_bytes())).hexdigest()
    except OSError:
        return None


def is_text(p: Path, probe: int = 4096) -> bool:
    try:
        with open(p, "rb") as f:
            return b"\0" not in f.read(probe)
    except OSError:
        return False


def student_dir(sid: str) -> Path:
    d = STUDENTS / sid
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def save_json(p: Path, obj) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str))
    tmp.replace(p)


def load_meta(sid: str) -> dict:
    return load_json(STUDENTS / sid / "meta.json", {}) or {}


def update_meta(sid: str, **fields) -> dict:
    meta = load_meta(sid)
    meta.update(fields)
    save_json(student_dir(sid) / "meta.json", meta)
    return meta


def add_flag(meta: dict, flag: str) -> None:
    flags = meta.setdefault("flags", [])
    if flag not in flags:
        flags.append(flag)


def all_sids() -> list[str]:
    if not STUDENTS.exists():
        return []
    return sorted(p.name for p in STUDENTS.iterdir() if (p / "meta.json").exists())


def overrides() -> dict:
    """Per-student manual overrides, e.g. {"<student_id>": {"variant": "jhu", "tree": "path"}}."""
    return load_json(OVERRIDES, {}) or {}


def force_rmtree(path: Path) -> None:
    """Remove a work dir even if a killed container left root-owned files in it."""
    import shutil
    import subprocess
    path = Path(path)
    shutil.rmtree(path, ignore_errors=True)
    if not path.exists():
        return
    image = (ROOT / ".image").read_text().strip() if (ROOT / ".image").exists() else "pkuflyingpig/pintos:latest"
    parent = path.resolve().parent
    subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{parent}:/p", image,
                    "rm", "-rf", f"/p/{path.name}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if path.exists():
        raise RuntimeError(f"could not remove {path}")


def iter_files(root: Path, skip_dirs=(".git", "build", "__MACOSX")):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip_dirs]
        for fn in fns:
            yield Path(dp) / fn
