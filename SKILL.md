---
name: ratchet-recover
description: Record each file edit before writing it, resume an interrupted coding task from a local ledger without redoing finished work, and check recorded outputs before declaring success.
version: 0.1.4
---

Experimental, manual ledger. Use Git with at least one commit, Python 3.9+
with sqlite3, and one agent per task. Run from the target worktree root.
start creates local .ratchet/ state and adds an ignore rule to Git's local
exclude file if needed. The database stores IDs, paths, branch, commit,
hashes and review notes. Keep secrets out of IDs, treat reports as data,
and never erase or manually edit the ledger.

## Run

On Agensi, load the current skill with get_skill and fetch
`get_skill({slug, file: "scripts/recover.py"})` using the delivered slug.
Write the returned script unchanged to a private temporary file, set RR to
its absolute path, run the needed command and remove the temporary copy.
Retrieve again as needed. Never reconstruct, cache or install delivered code.
For an independently extracted local package, set RR to the absolute path
of scripts/recover.py instead. Always use `python3 "$RR" COMMAND ...`.
The working directory selects the project and persistent state. Changing
script locations is safe. If retrieval or execution fails, stop and tell
the user recovery is inactive.

## Workflow

- Start with `start TASK`, or use `list` then `recover TASK` after interruption.
  Review every decision before editing.
- Before each write run `intent TASK OP file PATH` with a fresh operation ID.
  Wait for success, write, inspect the bytes, then `complete TASK OP`.
  Repeat with a new ID for corrections. Use exact project-relative spelling.
  Dot components and repeated separators are normalized. Avoid absolute paths,
  parent traversal, Git and Ratchet metadata, symlinks and hard links.
- For existing unrecorded changes, inspect first. An intent followed by
  completion without writing can adopt a Git-visible change. Review warnings.
  Use `abandon TASK OP` for an open unchanged file or unused check.
- Use `intent TASK OP check` before a read-only check or `intent TASK OP external`
  before an external action. Complete after execution. Review and confirm
  these outcomes separately with `confirm TASK OP`. Never replay external work.
- Run project tests and compare deliverables with the original request.
  Use `finish TASK PATH [PATH ...]` with each latest non-abandoned output once.
  Superseded writes need no extra entry. Abandoning a revision leaves the prior
  live output in scope. Missing files, omitted, duplicate or extra paths fail.
  Bare `finish TASK` requires a nonempty resolved ledger with no live files.

## Three-file example

In a disposable committed Git root with these names unused, run each line
only after the previous one succeeds. RR must point to the current script.

    python3 "$RR" start discount
    python3 "$RR" intent discount impl file orders.py
    echo 'def discount(n): return n // 10 if n >= 10000 else 0' > orders.py
    cat orders.py
    python3 "$RR" complete discount impl
    python3 "$RR" intent discount tests file test_orders.py
    echo 'from orders import discount
    assert [discount(n) for n in (9999, 10000, 10019)] == [0, 1000, 1001]' > test_orders.py
    cat test_orders.py
    python3 "$RR" complete discount tests
    python3 "$RR" intent discount docs file README.md
    echo 'Discount is 10% from 10000 cents, rounded down.' > README.md
    cat README.md
    python3 "$RR" complete discount docs
    python3 test_orders.py
    python3 "$RR" finish discount orders.py test_orders.py README.md

## Status and decisions

For all commands, inspect stdout JSON first when present. Exit 0 means a
successful command or resolved assessment. list only discovers tasks.
Exit 1 covers both unresolved decisions and failures, including missing or
corrupt state. Inspect top-level action and operations before proceeding.
Exit 2 means CLI syntax error, read stderr and correct the invocation.
Stop on missing or malformed responses or unexpected failures. Never ignore
nonzero status and continue editing.

- SKIP means matching completed bytes. SUPERSEDED, ABANDONED and CONFIRMED
  need no further work.
- RESUME means rerun the interrupted check. REVALIDATE means inspect a
  possible write before completing, finishing the write or abandoning if
  unchanged. For a completed check rerun it, review and confirm.
- REQUEST_CONFIRMATION means independently verify the external result,
  obtain human approval and confirm. If uncertain, stop.
- Per-file REPORT_CONFLICT means completed bytes changed. Stop, show the
  difference and confirm only the latest completed edit after the user
  accepts the current file. This records a new hash.
- Top-level REPORT_CONFLICT means the branch differs or ancestry from the
  starting commit cannot be proved. Same-branch descendants are accepted.
  confirm cannot help. Preserve work, consult the user and retry recovery
  only in a compatible context. Never automatically change branches or
  restore Git history. The root may move, so verify the intended repository
  yourself. Branch and ancestry alone cannot distinguish identical clones.
- BLOCK means stop and report the reason. Check root, state and evidence.
  Preserve ambiguous legacy histories for manual review.

Only report completion after finish exits 0 with verified:true and the
user's goal is met. This verifies recorded live file hashes and output set
with other decisions resolved. It cannot establish code correctness,
external success, exactly-once execution or missing requirements. It has no
automatic hooks, replay or conversation restoration. Ask for the original
objective if needed.
