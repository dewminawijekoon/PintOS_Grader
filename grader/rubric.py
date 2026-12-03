"""Marking rubric for the Pintos Project 2 design document (lab quiz A1-A4, B1-B11).

Every question is worth 0-2. Key points describe what a full answer contains; the 0/1/2
criteria decide the mark. Students may describe any reasonable design: mark whether the
answer is correct and complete for *their* design, not whether it matches a model design.
"""
from __future__ import annotations

from grader.designdoc import QUESTIONS

SCALE = """\
Scale (per question):
  2 = correct, covers the key points, and specific to the student's own implementation.
  1 = partly correct: misses a key point, vague/generic, or contains a notable error.
  0 = empty, only restates the question, wrong, or about something else.
Mark on content, not on writing style, length or grammar. Do not reward padding.
An answer can earn 2 without listing every key point if it fully answers what was asked
for the student's design. If the answer clearly belongs to another question, mark it 0
here (it is marked under its own question)."""

RUBRIC: dict[str, dict] = {
    "A1": {
        "asked": "Copy each new or changed struct, struct member, global/static variable, typedef or enum used "
                 "for ARGUMENT PASSING, and give its purpose in 25 words or less.",
        "key": ["Lists the actual declarations (or code) added/changed for argument passing",
                "States each one's purpose",
                "'None needed' is acceptable if justified (e.g. parsing done locally in setup_stack/load)"],
        "2": "Relevant declarations with purposes, or a justified 'no new declarations'.",
        "1": "Declarations without purposes, mostly system-call declarations instead of argument passing, "
             "or a bare 'none' with no explanation.",
        "0": "Empty or unrelated.",
    },
    "A2": {
        "asked": "Briefly describe how argument parsing was implemented. How are the elements of argv[] arranged "
                 "in the right order? How is overflowing the stack page avoided?",
        "key": ["Command line is tokenised (strtok_r) into words; the file name is the first token",
                "Strings are pushed onto the user stack, then word-alignment, a NULL sentinel argv[argc], "
                "argv[] pointers pushed in reverse order (so argv[0] is lowest), then argv, argc, fake return address",
                "How the order is achieved (e.g. pushing in reverse / iterating backwards)",
                "Overflow: total size is checked against the page (PGSIZE / limit on arguments) and load fails, "
                "or a page fault on overflow kills the process (stated explicitly)"],
        "2": "Parsing + stack layout/order + a stated overflow strategy.",
        "1": "Missing the overflow strategy or the ordering explanation, or the layout is wrong.",
        "0": "Empty or unrelated.",
    },
    "A3": {
        "asked": "Why does Pintos implement strtok_r() but not strtok()?",
        "key": ["strtok() keeps its position in hidden static/global state between calls",
                "So it is not reentrant / not thread-safe: two threads (or an interrupt) tokenising at the same "
                "time corrupt each other's state in the kernel",
                "strtok_r() keeps the state in a caller-supplied save pointer"],
        "2": "Explains the static state AND why that breaks with concurrency/reentrancy (or the save pointer).",
        "1": "Just says 'thread-safe' / 'reentrant' without saying why.",
        "0": "Empty or wrong.",
    },
    "A4": {
        "asked": "In Pintos the kernel separates commands into an executable name and arguments; in Unix the shell "
                 "does it. Identify at least two advantages of the Unix approach.",
        "key": ["Less code/complexity in the kernel: simpler, safer, fewer kernel bugs; time spent in kernel reduced",
                "Flexibility: the shell can do preprocessing (quoting, wildcard/glob expansion, variables, aliases, "
                "redirection, pipes); different shells can use different syntax",
                "The shell can validate (e.g. that the executable exists, argument length) before calling the kernel",
                "Bad input crashes only the user-level shell, not the kernel"],
        "2": "Two valid, distinct advantages.",
        "1": "One valid advantage, or two that are really the same point, or very vague.",
        "0": "Empty or wrong.",
    },
    "B1": {
        "asked": "Copy each new or changed struct, member, global/static variable, typedef or enum used for "
                 "SYSTEM CALLS, and give its purpose in 25 words or less.",
        "key": ["File-descriptor tracking (fd table/list in struct thread, next fd, struct for fd entries)",
                "Parent/child bookkeeping for wait/exec (child list or child record, parent pointer, exit status, "
                "semaphores/flags for load and exit)",
                "A global lock for the file system",
                "Executable file kept open to deny writes (optional)",
                "Each declaration has a purpose"],
        "2": "Declarations covering most of fds, wait/exec synchronisation and the filesys lock, with purposes.",
        "1": "Only some of these, or declarations without purposes.",
        "0": "Empty or unrelated.",
    },
    "B2": {
        "asked": "Describe how file descriptors are associated with open files. Are file descriptors unique within "
                 "the entire OS or just within a single process?",
        "key": ["Each process keeps a table/list mapping fd numbers to struct file * (fd 0/1 reserved for console)",
                "open allocates the next free fd; close removes the entry",
                "fds are unique within a single process (per-process), not OS-wide (or OS-wide if their design "
                "really does that, with explanation)"],
        "2": "Mechanism AND the uniqueness question answered consistently with the design.",
        "1": "Only one of the two parts.",
        "0": "Empty or wrong.",
    },
    "B3": {
        "asked": "Describe your code for reading and writing user data from the kernel.",
        "key": ["User pointers/buffers are validated before use: below PHYS_BASE (is_user_vaddr) and mapped "
                "(pagedir_get_page), or accessed via get_user/put_user with page-fault handling",
                "Whole buffer / string is checked (every page it touches, up to the NUL)",
                "read: fd 0 uses input_getc, write: fd 1 uses putbuf; other fds use file_read/file_write, "
                "under the file-system lock",
                "Invalid access terminates the process with exit(-1)"],
        "2": "Validation of user memory AND how read/write move data (or an equally complete account).",
        "1": "Only one part, or vague.",
        "0": "Empty or wrong.",
    },
    "B4": {
        "asked": "For a system call that copies a full page (4,096 bytes) from user space into the kernel, what are "
                 "the least and greatest possible numbers of page-table inspections (pagedir_get_page)? For a call "
                 "copying only 2 bytes? Is there room for improvement?",
        "key": ["4096 bytes: least 1 (page-aligned), greatest 2 if checked per page "
                "(greatest 4096 if every byte is checked; accept if consistent with their design)",
                "2 bytes: least 1, greatest 2",
                "Improvement: check once per page instead of per byte, or use the page-fault method "
                "(no pagedir_get_page calls)"],
        "2": "Correct numbers for both cases (consistent with their checking method) AND an improvement.",
        "1": "Numbers for only one case, a wrong number, or no improvement discussed.",
        "0": "Empty or wrong.",
    },
    "B5": {
        "asked": "Briefly describe your implementation of the 'wait' system call and how it interacts with process "
                 "termination.",
        "key": ["Find the child record by tid in the caller's children; return -1 if not a direct child or already "
                "waited on",
                "Block (sema_down / cond wait) until the child exits",
                "Child stores its exit status in the shared record and signals (sema_up) in process_exit/exit",
                "Parent reads the status, removes/frees the record, returns the status"],
        "2": "Both the wait side and the termination side, with the -1 cases.",
        "1": "Only the blocking, or missing how the status gets back.",
        "0": "Empty or wrong.",
    },
    "B6": {
        "asked": "Describe the strategy for handling bad user pointers so error handling does not obscure the main "
                 "code, and how all resources (locks, buffers, etc.) are freed when an error is detected. Give an "
                 "example.",
        "key": ["Centralised validation helper(s) called at the start of each syscall (or page-fault method), "
                "so the main code stays clean",
                "On error: exit(-1) -> thread_exit -> process_exit, which frees everything (closes fds, frees child "
                "records, releases held locks such as the filesys lock, frees buffers/pages)",
                "A concrete example (e.g. write with an invalid buffer)"],
        "2": "Strategy AND resource cleanup, with an example.",
        "1": "Missing cleanup or the example, or vague.",
        "0": "Empty or wrong.",
    },
    "B7": {
        "asked": "exec must not return before the new executable has finished loading. How does your code ensure "
                 "this? How is load success/failure passed back to the thread that called exec?",
        "key": ["Parent blocks (sema_down) after creating the child until the child signals the load result",
                "Child records load success/failure in shared state (child record / parent's struct) and sema_ups",
                "exec returns -1 on failure, the pid on success"],
        "2": "Synchronisation mechanism AND how the status is passed back.",
        "1": "Only one of the two.",
        "0": "Empty or wrong.",
    },
    "B8": {
        "asked": "Parent P and child C: how is proper synchronisation and race avoidance ensured when P calls "
                 "wait(C) before C exits? After C exits? How are resources freed? What if P terminates without "
                 "waiting, before or after C exits? Any special cases?",
        "key": ["P waits before C exits: P blocks until C signals",
                "P waits after C exits: exit status kept in the record, P returns immediately",
                "P exits without waiting: C's record is freed (refcount / flags / parent frees its children list); "
                "C does not touch freed memory",
                "Resources are freed in every case; races guarded with locks/semaphores"],
        "2": "Covers most of the four cases including freeing resources.",
        "1": "Only the basic wait case, or no mention of freeing.",
        "0": "Empty or wrong.",
    },
    "B9": {
        "asked": "Why did you implement access to user memory from the kernel the way you did?",
        "key": ["Names the method (validate-then-dereference with pagedir_get_page, or the page-fault/get_user method)",
                "Gives a sound reason or trade-off (simplicity/clarity vs speed using the MMU)"],
        "2": "Method AND a sound reason.",
        "1": "Generic reason not tied to the method.",
        "0": "Empty or wrong.",
    },
    "B10": {
        "asked": "What advantages or disadvantages can you see to your design for file descriptors?",
        "key": ["At least one advantage specific to their structure (e.g. array: O(1) lookup; list: no fixed limit)",
                "At least one disadvantage (e.g. array: fixed max/wasted memory; list: O(n) lookup)"],
        "2": "At least one valid advantage AND one valid disadvantage of their design.",
        "1": "Only advantages or only disadvantages, or generic.",
        "0": "Empty or wrong.",
    },
    "B11": {
        "asked": "The default tid_t to pid_t mapping is the identity mapping. If you changed it, what advantages "
                 "are there to your approach?",
        "key": ["States whether the mapping was changed",
                "Unchanged: reasoning why identity is fine (one thread per process, simpler) — "
                "Changed: the advantages (e.g. multithreaded processes, hiding kernel tids)"],
        "2": "States the choice AND a reason/advantage.",
        "1": "Only 'not changed' with no reason.",
        "0": "Empty or wrong.",
    },
}

assert list(RUBRIC) == list(QUESTIONS)


def render(qid: str) -> str:
    r = RUBRIC[qid]
    keys = "\n".join(f"  - {k}" for k in r["key"])
    return (f"Question {qid}: {r['asked']}\nKey points:\n{keys}\n"
            f"Score 2: {r['2']}\nScore 1: {r['1']}\nScore 0: {r['0']}")


def render_all() -> str:
    return SCALE + "\n\n" + "\n\n".join(render(q) for q in RUBRIC)
