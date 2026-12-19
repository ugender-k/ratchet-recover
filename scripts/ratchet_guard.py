"""Optional local Ratchet runner for one approved UTF-8 edit per output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from recover import digest, output_path, require

CLI = Path(__file__).with_name("recover.py")


def checkpoint(command, *args):
    proc = subprocess.run([sys.executable, CLI, command, *args],
                          capture_output=True, text=True)
    print(proc.stdout, flush=True)
    result = json.loads(proc.stdout)
    require(proc.returncode == 0 or (command == "recover" and "operations" in result),
            "Checkpoint refused")
    return result


def write_id(path, sha):
    return "write-" + hashlib.sha256(path.encode()).hexdigest() + "-" + sha


def reconcile(task, outputs):
    seen = set()
    for item in checkpoint("recover", task)["operations"]:
        path = item["output"]
        require(item["kind"] == "file" and path in outputs and path not in seen,
                "Unexpected operation. Review manually")
        seen.add(path)
        if item["action"] == "REVALIDATE" and not item["completed"]:
            require(item["operation"] == write_id(path, digest(path)),
                    "Interrupted write differs from planned bytes. Review manually")
            checkpoint("complete", task, item["operation"])
        else:
            require(item["action"] in ("SKIP", "SUPERSEDED", "ABANDONED"), "Review conflict before continuing")
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["start", "resume"])
    parser.add_argument("task")
    parser.add_argument("goal")
    parser.add_argument("outputs", nargs="+")
    args = parser.parse_args()
    try:  # check the optional dependency before touching any recovery state
        from ratchet.cli import _approver
        from ratchet.config import load_model_config
        from ratchet.llm import LLM
        from ratchet.runner import Runtime
        from ratchet.tools.toolbox import ToolResult
    except ImportError as exc:
        raise ValueError("Ratchet Agent is not installed for this Python (" + str(exc) +
                         "). Use the manual workflow in SKILL.md instead") from exc
    outputs = set(args.outputs)
    require(len(outputs) == len(args.outputs), "Duplicate output")
    for path in outputs:
        require(str(output_path(path).relative_to(Path.cwd())) == path, "Use canonical paths")
    if args.mode == "start":
        checkpoint("start", args.task)
    seen = reconcile(args.task, outputs)

    def factory(box):
        def call(name, params, approved=False):
            if name in ("read_file", "list_files", "search", "git_status", "git_diff", "run_tests"):
                return box.call(name, params, approved)
            path = params.get("path")
            if name not in ("edit_file", "write_file") or path not in outputs or path in seen:
                return ToolResult.fail("POLICY_DENIED", "Only one edit per declared file")
            target = output_path(path)
            if target.exists() and target not in box.read:
                return ToolResult.fail("NOT_READ", f"Read {path} before editing")
            if not approved:
                return ToolResult.fail("POLICY_DENIED", "Need a valid approved diff")
            if name == "edit_file":
                text = target.read_text(encoding="utf-8")
                search = params["search"]
                if not search or text.count(search) != 1:
                    return ToolResult.fail("EDIT_NO_MATCH", "Read file and retry")
                content = text.replace(search, params["replace"], 1)
            else:
                content = params["content"]
            sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
            op = write_id(path, sha)
            require(reconcile(args.task, outputs) == seen, "State changed")
            checkpoint("intent", args.task, op, "file", path)
            result = box.call(name, params, approved)
            require(result.ok and digest(path) == sha, "Write failed verification")
            checkpoint("complete", args.task, op)
            seen.add(path)
            return result
        return call

    cfg = load_model_config(env={**os.environ, "RATCHET_MODEL": "local"})
    runtime = Runtime(LLM(cfg), Path.cwd(), call_tool_factory=factory)
    try:
        if seen != outputs:
            goal = args.goal + " Edit only these remaining files once each: " + str(sorted(outputs - seen))
            outcome = runtime.start(goal, approver=_approver)
            require(outcome.ok, "Agent did not finish successfully")
        test = runtime.toolbox.run_tests()
        print(test.text(), flush=True)
        require(test.ok and test.output.startswith("exit=0"), "Tests failed")
        checkpoint("finish", args.task, *args.outputs)
    finally:
        runtime.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        sys.exit("BLOCK: " + str(exc))
