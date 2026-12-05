"""What each rubric test checks and the usual cause when it fails, for student feedback.

AREAS groups tests by the part of the implementation they exercise; each area has a likely
cause written for students. TESTS gives a one-line description per test (all 76 rubric tests).
"""
from __future__ import annotations

AREAS: dict[str, dict] = {
    # label: used in "Five <label> tests failed"; short: used in "You also lost marks on ..."
    "args": {
        "label": "argument passing", "short": "argument passing",
        "cause": "The argv[] layout that your code builds on the user stack is probably off. Check the order of "
                 "the pushed strings, the word alignment, the NULL at argv[argc], and that argv, argc and a fake "
                 "return address are pushed last.",
    },
    "badptr": {
        "label": "bad pointer", "short": "bad pointer handling",
        "cause": "The kernel uses a user pointer before checking it. Every pointer, buffer and string has to be "
                 "checked (below PHYS_BASE and mapped, across every page it touches), and the process should "
                 "exit with -1 when one is bad.",
    },
    "fault": {
        "label": "user page fault", "short": "page faults in user code",
        "cause": "A page fault caused by user code should kill only that process with exit(-1). It should never "
                 "panic the kernel.",
    },
    "files": {
        "label": "file system call", "short": "some file system calls",
        "cause": "One of the file system calls returns the wrong value or mishandles a file descriptor, for "
                 "example an invalid or already closed fd, stdin or stdout, or a zero-length read or write.",
    },
    "process": {
        "label": "exec/wait", "short": "exec and wait",
        "cause": "This usually means exec returns before the child has finished loading, or wait does not return "
                 "the child's exit status correctly (once per child, and -1 for children that were killed or "
                 "are not yours).",
    },
    "rox": {
        "label": "executable write protection", "short": "write protection of running executables",
        "cause": "When load() opens the executable, call file_deny_write() on it and keep the file open until "
                 "the process exits.",
    },
    "oom": {
        "label": "out-of-memory", "short": "cleanup when memory runs out",
        "cause": "When memory runs out, exec has to fail cleanly, and process_exit() has to free everything the "
                 "process held: child records, open files and pages.",
    },
    "fs": {
        "label": "file system", "short": "file system tests",
        "cause": "Reads and writes on larger files or many files go wrong. Check the byte counts that read and "
                 "write return, and the file position after each call.",
    },
    "sync": {
        "label": "concurrent file access", "short": "concurrent file access",
        "cause": "This points to a race between processes. Every file system call should run under one global "
                 "lock, and exec and wait must stay correct with many children running at once.",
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
