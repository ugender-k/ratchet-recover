# Resume an interrupted edit

Run this from the unpacked skill directory in a POSIX shell. The example creates a disposable Git repository.

    RR="$PWD/scripts/recover.py"
    cd "$(mktemp -d)"
    git init -q
    git -c user.name=Demo -c user.email=demo@example.org commit --allow-empty -qm base
    python3 "$RR" start greeting
    python3 "$RR" intent greeting write file hello.txt
    echo hello > hello.txt

Imagine the agent stopped before recording completion. Ask the ledger what happened.

    python3 "$RR" recover greeting

Expect REVALIDATE and exit 1. Inspect hello.txt before continuing. If the contents are correct, record completion and verify the output.

    cat hello.txt
    python3 "$RR" complete greeting write
    python3 "$RR" recover greeting
    python3 "$RR" finish greeting hello.txt

Expect SKIP followed by verified=true. Run your own tests to check correctness.

## Troubleshooting

- REPORT_CONFLICT means a recorded file changed. Compare the current content with the intended edit and obtain approval before confirming any drift.
- For a branch or history mismatch, coordinate with the user to restore the original context. Confirmation cannot fix it.
- For REQUEST_CONFIRMATION, check whether the external action already happened before retrying it.
- Exit 2 indicates a syntax error. Read stderr and check the command in SKILL.md.
