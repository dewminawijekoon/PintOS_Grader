"""What each rubric test checks and the usual cause when it fails, for student feedback.

AREAS groups tests by the part of the implementation they exercise; each area has a likely
cause written for students. TESTS gives a one-line description per test (all 76 rubric tests).
"""
from __future__ import annotations

AREAS: dict[str, dict] = {
    "args": {
        "label": "argument passing",
        "cause": "argv[] is not laid out correctly on the user stack (tokenising, reverse order, word "
                 "alignment, argv[argc] = NULL, argc/argv/fake return address).",
    },
    "badptr": {
        "label": "bad user pointers",
        "cause": "a user pointer is used without validation; check every address (below PHYS_BASE, mapped, "
                 "whole buffer/string, page boundaries) and end the process with exit(-1).",
    },
    "fault": {
        "label": "faults in user programs",
        "cause": "a page fault caused by user code must kill only that process with exit(-1), not panic the kernel.",
    },
    "files": {
        "label": "file system calls",
        "cause": "a file syscall returns the wrong value or mishandles an fd (invalid/closed fd, stdin/stdout, "
                 "zero-length read/write, closing twice).",
    },
    "process": {
        "label": "exec / wait / exit",
        "cause": "exec must wait for the child's load result and return -1 on failure; wait must return the "
                 "child's exit status once, and -1 for non-children or killed children.",
    },
    "rox": {
        "label": "denying writes to running executables",
        "cause": "call file_deny_write() on the loaded executable and keep it open until the process exits.",
    },
    "oom": {
        "label": "resource cleanup",
        "cause": "resources leak or the kernel fails when memory runs out; free child records, close all fds and "
                 "release pages in process_exit, and handle allocation failures in exec/load.",
    },
    "fs": {
        "label": "file system under load",
        "cause": "read/write on larger files or many files fails; check returned byte counts, file positions and "
                 "that exec/wait work for many children.",
    },
    "sync": {
        "label": "concurrent file access",
        "cause": "a race: guard every file-system call with one global lock and make sure exec/wait between "
                 "many children are synchronised.",
    },
}

_T = {
    "args": ["args-none", "args-single", "args-multiple", "args-many", "args-dbl-space"],
    "badptr": ["create-bad-ptr", "exec-bad-ptr", "open-bad-ptr", "read-bad-ptr", "write-bad-ptr", "create-bound",
               "open-boundary", "read-boundary", "write-boundary", "create-null", "open-null", "sc-bad-arg",
               "sc-bad-sp", "sc-boundary", "sc-boundary-2"],
    "fault": ["bad-read", "bad-write", "bad-jump", "bad-read2", "bad-write2", "bad-jump2"],
    "files": ["create-empty", "create-long", "create-normal", "create-exists", "open-missing", "open-normal",
              "open-twice", "open-empty", "read-normal", "read-zero", "write-normal", "write-zero", "close-normal",
              "close-stdin", "close-stdout", "close-bad-fd", "close-twice", "read-bad-fd", "read-stdout",
              "write-bad-fd", "write-stdin", "multi-child-fd"],
    "process": ["exec-once", "exec-multiple", "exec-arg", "exec-missing", "wait-simple", "wait-twice",
                "wait-bad-pid", "wait-killed", "exit", "halt", "multi-recurse"],
    "rox": ["rox-simple", "rox-child", "rox-multichild"],
    "oom": ["multi-oom"],
    "fs": ["sm-create", "sm-full", "sm-random", "sm-seq-block", "sm-seq-random", "lg-create", "lg-full",
           "lg-random", "lg-seq-block", "lg-seq-random"],
    "sync": ["syn-read", "syn-write", "syn-remove"],
}
AREA_OF = {t: a for a, ts in _T.items() for t in ts}

TESTS: dict[str, str] = {
    "args-none": "running a program with no arguments", "args-single": "one argument",
    "args-multiple": "several arguments", "args-many": "many arguments", "args-dbl-space": "repeated spaces between arguments",
    "create-bad-ptr": "create() with an invalid name pointer", "exec-bad-ptr": "exec() with an invalid pointer",
    "open-bad-ptr": "open() with an invalid pointer", "read-bad-ptr": "read() into an invalid buffer",
    "write-bad-ptr": "write() from an invalid buffer", "create-bound": "create() name crossing a page boundary",
    "open-boundary": "open() name crossing a page boundary", "read-boundary": "read() buffer crossing a page boundary",
    "write-boundary": "write() buffer crossing a page boundary", "create-null": "create(NULL)", "open-null": "open(NULL)",
    "sc-bad-arg": "syscall argument above PHYS_BASE", "sc-bad-sp": "invalid stack pointer at a syscall",
    "sc-boundary": "syscall number crossing a page boundary", "sc-boundary-2": "syscall argument crossing a page boundary",
    "bad-read": "user code reading NULL", "bad-write": "user code writing NULL", "bad-jump": "user code jumping to NULL",
    "bad-read2": "user code reading kernel memory", "bad-write2": "user code writing kernel memory",
    "bad-jump2": "user code jumping into kernel memory",
    "create-empty": "create(\"\")", "create-long": "create() with a very long name", "create-normal": "create() a file",
    "create-exists": "create() an existing file", "open-missing": "open() a missing file", "open-normal": "open() a file",
    "open-twice": "open() the same file twice (different fds)", "open-empty": "open(\"\")",
    "read-normal": "read() a file", "read-zero": "read() of 0 bytes", "write-normal": "write() a file",
    "write-zero": "write() of 0 bytes", "close-normal": "close() an fd", "close-stdin": "close(0)",
    "close-stdout": "close(1)", "close-bad-fd": "close() of an invalid fd", "close-twice": "close() the same fd twice",
    "read-bad-fd": "read() from an invalid fd", "read-stdout": "read() from stdout", "write-bad-fd": "write() to an invalid fd",
    "write-stdin": "write() to stdin", "multi-child-fd": "a child closing a parent's fd number",
    "exec-once": "exec() one child", "exec-multiple": "exec() several children", "exec-arg": "exec() with arguments",
    "exec-missing": "exec() of a missing program returns -1", "wait-simple": "wait() for a child",
    "wait-twice": "wait() twice on the same child", "wait-bad-pid": "wait() on an invalid pid",
    "wait-killed": "wait() on a child killed by the kernel (-1)", "exit": "exit() status message", "halt": "halt()",
    "multi-recurse": "recursive exec/wait 15 levels deep",
    "rox-simple": "writing to the running executable must fail", "rox-child": "a child's executable is write-protected",
    "rox-multichild": "write protection with nested children", "multi-oom": "repeated exec until memory runs out",
    "sm-create": "creating a small file", "sm-full": "writing a small file in one go", "sm-random": "random-offset small writes",
    "sm-seq-block": "small file, block writes", "sm-seq-random": "small file, random-size writes",
    "lg-create": "creating a large file", "lg-full": "writing a large file in one go", "lg-random": "random-offset large writes",
    "lg-seq-block": "large file, block writes", "lg-seq-random": "large file, random-size writes",
    "syn-read": "concurrent reads by many children", "syn-write": "concurrent writes by many children",
    "syn-remove": "removing a file that is still open",
}

assert set(TESTS) == set(AREA_OF), set(TESTS) ^ set(AREA_OF)


def short(test: str) -> str:
    return test.rsplit("/", 1)[-1]
