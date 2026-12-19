"""Ratchet Recover 0.1.4. Run from the target Git worktree root."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path.cwd()
STATE = ROOT / ".ratchet"
DB = STATE / "recover.sqlite3"
OPEN, DONE, ABANDONED, CONFIRMED = 0, 1, 2, 3
OK = ("SKIP", "SUPERSEDED", "ABANDONED", "CONFIRMED")
MEANING = "Recorded outputs match their completed bytes. Code correctness comes from the project's tests."


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def identity():
    rc, top = git("rev-parse", "--show-toplevel")
    require(rc == 0, "Not inside a Git repository. Run from the project's Git root")
    require(Path(top).resolve() == ROOT, "Run from the worktree root: " + top)
    rc, head = git("rev-parse", "--verify", "HEAD")
    require(rc == 0, "The repository has no commits yet. Commit once, then start")
    return str(ROOT), git("rev-parse", "--abbrev-ref", "HEAD")[1], head


def ensure_ignored():
    if git("check-ignore", "-q", ".ratchet/recover.sqlite3")[0] == 0:
        return []
    path = Path(git("rev-parse", "--git-path", "info/exclude")[1])
    path = path if path.is_absolute() else ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        stream.write("\n.ratchet/\n")
    return [".ratchet/ was not ignored by Git; added it to .git/info/exclude"]


def output_path(name):
    require(isinstance(name, str) and name and not name.endswith(("/", "/.")),
            "Expected a project-relative file")
    path = Path(name)
    require(path.parts and not path.is_absolute() and
            not {part.casefold() for part in path.parts}.intersection({"..", ".git", ".ratchet"}),
            "Expected a project-relative output")
    current = ROOT
    for part in path.parts:
        parent = current
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        require(not current.is_symlink(), "Symlink evidence refused")
        # Refuse alternate case or Unicode aliases on folding filesystems.
        require(part in os.listdir(parent), "Use the exact on-disk spelling: " + name)
        if current == ROOT / path:
            require(current.is_file() and info.st_nlink == 1,
                    "Expected a regular file with no hard links: " + name)
        else:
            require(current.is_dir(), "Expected a directory: " + part)
    require(current.resolve() == current, "Unsafe output")
    return current


def file_key(name):
    return output_path(name).relative_to(ROOT).as_posix()


def reconcile(rows):
    """Normalize legacy keys in memory. Never hide a break in revision evidence."""
    normalized = []
    live = {}
    for row in rows:
        if row[1] == "file":
            key = file_key(row[2])
            if row[3] != ABANDONED:
                previous = live.get(key)
                if previous and previous[2] != row[2]:
                    require(previous[3] == DONE and previous[4] and previous[4] == row[5],
                            f"Ambiguous legacy history for {key} between {previous[0]} and "
                            f"{row[0]}. Preserve the ledger and review both edits manually.")
                live[key] = row
            row = (*row[:2], key, *row[3:])
        normalized.append(row)
    return normalized


def digest(name):
    current = output_path(name)
    require(current.is_file(), "Missing or invalid file evidence")
    result = hashlib.sha256()
    with current.open("rb") as stream:
        for block in iter(lambda: stream.read(131072), b""):
            result.update(block)
    return result.hexdigest()


def snapshot(name):
    return digest(name) if output_path(name).exists() else None


def decision(row):
    op, kind, output, done, sha = row[:5]
    if done == ABANDONED:
        return "ABANDONED", "Abandoned before any write"
    if done == CONFIRMED:
        return "CONFIRMED", "Confirmed after user review"
    if kind == "external":
        return "REQUEST_CONFIRMATION", "External outcome needs independent verification, then confirm"
    if done == OPEN:
        if kind == "check":
            return "RESUME", "Read-only check interrupted"
        return "REVALIDATE", "Write may already have occurred. Inspect, then complete or abandon"
    if kind == "check":
        return "REVALIDATE", "Check result may be stale. Re-run it, then confirm"
    if digest(output) != sha:
        return "REPORT_CONFLICT", "Output changed after completion. Ask the user, then confirm"
    return "SKIP", "Completed output matches SHA-256"


def assess(rows):
    """Per-operation decisions. The newest live file operation per output is authoritative."""
    latest = {}
    for row in rows:
        if row[1] == "file" and row[3] != ABANDONED:
            latest[row[2]] = row[0]
    report = []
    for row in rows:
        if row[1] == "file" and row[3] != ABANDONED and latest[row[2]] != row[0]:
            action, reason = "SUPERSEDED", "Replaced by " + latest[row[2]]
        else:
            try:
                action, reason = decision(row)
            except (ValueError, OSError) as exc:
                action, reason = "BLOCK", str(exc)
        item = dict(operation=row[0], kind=row[1], output=row[2],
                    completed=row[3] != OPEN, action=action, reason=reason)
        if row[6]:
            item["note"] = row[6]
        report.append(item)
    return latest, report


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, root, branch, head)")
    db.execute("""CREATE TABLE IF NOT EXISTS ops(
        task, id, kind, output, done INTEGER DEFAULT 0, sha,
        PRIMARY KEY(task,id))""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(ops)")}
    for column in ("before", "note"):  # added in 0.1.2; older ledgers are upgraded in place
        if column not in columns:
            db.execute(f"ALTER TABLE ops ADD COLUMN {column}")


def run(a):
    here = identity()
    require(not STATE.is_symlink() and not DB.is_symlink(), "Unsafe state path")
    warnings = []
    if a.command == "start":
        warnings = ensure_ignored()
        STATE.mkdir(mode=0o700, exist_ok=True)
    else:
        require(DB.is_file(), "No recovery database. Run start first, or list to see tasks")
    db = sqlite3.connect(DB)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "Invalid database")
        schema(db)
        if a.command == "list":
            tasks = [dict(task=t, branch=b, open=o, operations=n) for t, b, n, o in db.execute(
                """SELECT t.id, t.branch, COUNT(o.id), COALESCE(SUM(o.done=0), 0)
                   FROM tasks t LEFT JOIN ops o ON o.task=t.id GROUP BY t.id ORDER BY t.rowid""")]
            return {"tasks": tasks}
        if a.command == "start":
            require(not db.execute("SELECT 1 FROM tasks WHERE id=?", (a.task,)).fetchone(),
                    "Task already exists. Use recover " + a.task)
            db.execute("INSERT INTO tasks VALUES(?,?,?,?)", (a.task, *here))
            db.commit()
            result = {"task": a.task, "recorded": "start"}
            return dict(result, warnings=warnings) if warnings else result
        saved = db.execute("SELECT root,branch,head FROM tasks WHERE id=?", (a.task,)).fetchone()
        require(saved, "Unknown task. Run list to see recorded tasks")
        if saved[1] != here[1]:
            return {"action": "REPORT_CONFLICT",
                    "reason": f"Branch mismatch: expected {saved[1]}, found {here[1]}. "
                              "Stop and consult the user. confirm cannot change branches."}
        if saved[2] != here[2] and git("merge-base", "--is-ancestor", saved[2], here[2])[0]:
            return {"action": "REPORT_CONFLICT",
                    "reason": "Cannot verify history from the starting commit. Stop and consult the user. confirm cannot repair history."}
        rows = db.execute("SELECT id,kind,output,done,sha,before,note FROM ops WHERE task=? ORDER BY rowid",
                          (a.task,)).fetchall()
        rows = reconcile(rows)
        latest, report = assess(rows)
        if a.command == "recover":
            return {"task": a.task, "operations": report}
        if a.command == "finish":
            require(rows and all(item["action"] in OK for item in report),
                    "Unverified operations. Run recover")
            a.outputs = [file_key(name) for name in a.outputs]
            require(len(set(a.outputs)) == len(a.outputs), "Duplicate output paths")
            require(sorted(a.outputs) == sorted(latest),
                    "Expected outputs differ from recorded outputs: " + " ".join(sorted(latest)))
            notes = [f"{item['output']}: {item['note']}" for item in report
                     if item.get("note") and item["action"] == "SKIP"]
            result = {"task": a.task, "verified": True, "outputs": a.outputs, "meaning": MEANING}
            return dict(result, warnings=notes) if notes else result
        if a.command == "intent":
            require(not any(row[3] == OPEN for row in rows), "Unresolved operation. Run recover")
            require(not any(row[0] == a.operation for row in rows), "Operation ID already used")
            require((a.kind == "file") == bool(a.output), "Only file intents require an output")
            before, note = None, None
            if a.output:
                a.output = file_key(a.output)
                if a.output in latest:
                    prior = next(item for item in report if item["operation"] == latest[a.output])
                    require(prior["action"] == "SKIP",
                            f"{a.output} changed since operation {prior['operation']} completed. Run recover")
                elif git("--literal-pathspecs", "status", "--porcelain", "--", a.output)[1]:
                    note = "changed before its intent was recorded"
                before = snapshot(a.output)
            db.execute("INSERT INTO ops(task,id,kind,output,before,note) VALUES(?,?,?,?,?,?)",
                       (a.task, a.operation, a.kind, a.output, before, note))
        else:
            row = next((row for row in rows if row[0] == a.operation), None)
            require(row, "Unknown operation")
            op, kind, output, done, sha, before = row[:6]
            if a.command == "complete":
                require(done == OPEN and row == rows[-1], "No matching open intent")
                sha = digest(output) if kind == "file" else None
                note = row[6]
                if kind == "file" and sha == before:
                    # Unchanged since intent is "no work" unless the file already held unrecorded
                    # changes when the intent was taken: then completing adopts them for review.
                    require(note, "Output unchanged since intent. Write it, or run abandon")
                    note = "adopted change made before its intent; review it"
                db.execute("UPDATE ops SET done=?,sha=?,note=? WHERE task=? AND id=?",
                           (DONE, sha, note, a.task, op))
            elif a.command == "abandon":
                require(done == OPEN, "Only open operations can be abandoned")
                require(kind != "external", "External actions may have happened. Confirm after user review")
                require(kind != "file" or snapshot(output) == before,
                        "Output changed since intent. Inspect it, then complete instead")
                db.execute("UPDATE ops SET done=? WHERE task=? AND id=?", (ABANDONED, a.task, op))
            else:  # confirm: record the user's review of an external result, a check, or a changed output
                if kind == "file":
                    require(done == DONE and latest.get(output) == op,
                            "Only the latest completed write to an output can be confirmed")
                    db.execute("UPDATE ops SET sha=?,note=? WHERE task=? AND id=?",
                               (digest(output), "changed after completion; confirmed by user", a.task, op))
                else:
                    require(kind == "external" or done == DONE, "Complete the check before confirming it")
                    db.execute("UPDATE ops SET done=? WHERE task=? AND id=?", (CONFIRMED, a.task, op))
        db.commit()
        return {"task": a.task, "recorded": a.command}
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    for name in ("start", "intent", "complete", "abandon", "confirm", "recover", "finish"):
        sub = commands.add_parser(name)
        sub.add_argument("task")
        if name in ("intent", "complete", "abandon", "confirm"):
            sub.add_argument("operation")
        if name == "finish":
            sub.add_argument("outputs", nargs="*")
        if name == "intent":
            sub.add_argument("kind", choices=["file", "check", "external"])
            sub.add_argument("output", nargs="?")
    try:
        result = run(parser.parse_args())
    except sqlite3.Error as exc:
        result = dict(action="BLOCK", reason="Recovery database error: " + str(exc))
    except (OSError, ValueError) as exc:
        result = dict(action="BLOCK", reason=str(exc))
    print(json.dumps(result, indent=2))
    return int("action" in result or any(op["action"] not in OK for op in result.get("operations", [])))


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
