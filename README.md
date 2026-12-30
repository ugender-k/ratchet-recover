# Ratchet Recover 0.1.5

An experimental local ledger for coding agents that lose their session mid-task.
The agent records each edit before writing it. After an interruption, a fresh
agent asks the ledger what is done, what may be half-written and what changed.
The CLI never executes the work and never replays actions.

What it does:

- Records each file edit (intent, then complete) with a SHA-256 of the result.
- After an interruption, reports per edit: SKIP finished work, REVALIDATE a
  possibly half-written file, REPORT_CONFLICT when someone else changed it.
- Refuses to finish while anything is unverified, unconfirmed or changed.

Limits: it only knows about edits the agent recorded, it cannot judge code
correctness (tests do that), and it assumes one agent per task on one branch.

## Install

Agensi delivers scripts on demand. Follow SKILL.md to retrieve and run the
unchanged temporary script from the target Git root. For a local ZIP, keep
SKILL.md, LICENSE and scripts/recover.py together in a
skill folder such as .claude/skills/ratchet-recover/. It needs Python 3.9+
with sqlite3 and Git. Nothing is installed system-wide. State lives in each
project's .ratchet/ folder, which start adds to .git/info/exclude.

## Try a recovery

From this source directory, run the following in a shell with Git configured.

    RR="$PWD/scripts/recover.py"
    cd "$(mktemp -d)"
    git init -q
    git commit --allow-empty -qm base
    python3 "$RR" start demo
    python3 "$RR" intent demo draft file draft.txt
    echo hello > draft.txt
    python3 "$RR" recover demo

Expect REVALIDATE and exit 1. Inspect draft.txt. If it contains the expected
text, run the following.

    python3 "$RR" complete demo draft
    python3 "$RR" recover demo

Expect SKIP and exit 0. Edit draft.txt and recover again to see
REPORT_CONFLICT. After reviewing the change, confirm demo draft accepts it.

## Commands

list · start TASK · intent TASK OP file|check|external [PATH] · complete TASK OP ·
abandon TASK OP · confirm TASK OP · recover TASK · finish TASK PATH [PATH ...]

Supply each latest non-abandoned file once, including unchanged adopted
outputs. Omit paths only for resolved nonempty tasks without live files.
See SKILL.md for a complete three-file example and temporary execution.
Exit 0 means success, 1 requires JSON inspection, 2 means CLI syntax error.
Only confirm file drift after user approval. Branch or history mismatches
require user coordination and cannot be confirmed. Verification covers
recorded evidence only. Check the original request and run project tests.

## Optional Ratchet Agent runner (source only)

scripts/ratchet_guard.py drives the separate Ratchet Agent package and uses its
internal, version-sensitive interfaces. It is not part of the marketplace
package. Without Ratchet Agent installed, it exits before writing any state.

## Verify and package from the source root

    python3 -m unittest discover -s tests -v
    python3 scripts/package.py
    python3 tests/verify_release.py

Publish the generated ZIP and its matching .zip.sha256 file together.

## License

MIT. See LICENSE.
