import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "scripts/recover.py"


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "result"
        self.git("init", "-q")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "commit", "-qm", "base", "--allow-empty")
        self.call("start")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True)

    def call(self, command, *args, code=0):
        p = subprocess.run([sys.executable, CLI, command, "demo", *args],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def expect(self, action):
        report = self.call("recover", code=int(action != "SKIP"))
        self.assertEqual(report["operations"][0]["action"], action)

    def write(self):
        self.call("intent", "edit", "file", "result")
        self.file.write_text("saved")
        self.call("complete", "edit")

    def test_interrupted_check(self):
        self.call("intent", "lint", "check")
        self.expect("RESUME")

    def test_after_write_before_completion(self):
        self.call("intent", "edit", "file", "result")
        self.file.write_text("partial")
        self.expect("REVALIDATE")
        self.assertEqual(self.file.read_text(), "partial")
        self.call("intent", "next", "check", code=1)

    def test_completed_then_drift(self):
        self.write()
        self.expect("SKIP")
        self.file.write_text("changed")
        self.expect("REPORT_CONFLICT")
        self.file.unlink()
        self.expect("BLOCK")

    def test_uncertain_external(self):
        self.call("intent", "publish", "external")
        self.expect("REQUEST_CONFIRMATION")
        self.call("complete", "publish")
        self.expect("REQUEST_CONFIRMATION")

    def test_branch(self):
        self.write()
        self.git("checkout", "-qb", "other")
        self.assertEqual(self.call("recover", code=1)["action"], "REPORT_CONFLICT")

    def test_corruption(self):
        (self.root / ".ratchet/recover.sqlite3").write_bytes(b"bad database")
        self.assertEqual(self.call("recover", code=1)["action"], "BLOCK")

    def test_invalid_inputs(self):
        self.call("start", code=1)
        self.file.symlink_to("../outside")
        for path in ("../outside", ".git/config", "/tmp/file", "result"):
            self.call("intent", "edit", "file", path, code=1)
        self.call("complete", "unknown", code=1)

    def test_finish_requires_exact_set_and_unchanged_evidence(self):
        self.call("finish", "result", code=1)
        self.write()
        self.call("finish", "result", "two", code=1)
        self.call("intent", "second", "file", "two")
        self.call("finish", "result", "two", code=1)
        (self.root / "two").write_text("second")
        self.call("complete", "second")
        self.assertTrue(self.call("finish", "two", "result")["verified"])
        self.file.write_text("drift")
        self.call("finish", "two", "result", code=1)

    def actions(self, code):
        return [op["action"] for op in self.call("recover", code=code)["operations"]]

    def test_reedit_supersedes_earlier_operation(self):
        self.write()
        self.call("intent", "again", "file", "result")
        self.assertEqual(self.actions(1), ["SUPERSEDED", "REVALIDATE"])
        self.file.write_text("fixed")
        self.call("complete", "again")
        self.assertEqual(self.actions(0), ["SUPERSEDED", "SKIP"])
        self.assertTrue(self.call("finish", "result")["verified"])
        self.call("finish", "result", "result", code=1)
        self.file.write_text("drift")
        self.call("finish", "result", code=1)

    def test_reedit_refused_after_foreign_change(self):
        self.write()
        self.file.write_text("user edit")
        self.call("intent", "again", "file", "result", code=1)
        self.assertEqual(self.actions(1), ["REPORT_CONFLICT"])
        self.assertEqual(self.file.read_text(), "user edit")

    def test_commit_of_own_work_keeps_task_valid(self):  # D4
        self.write()
        self.git("add", "-A")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qm", "work")
        self.expect("SKIP")
        self.assertTrue(self.call("finish", "result")["verified"])

    def test_reset_off_history_is_conflict(self):  # D4 safety
        self.write()
        self.git("add", "-A")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qm", "work")
        orphan = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.org",
             "commit-tree", "HEAD^{tree}", "-m", "unrelated"],
            cwd=self.root, capture_output=True, text=True, check=True).stdout.strip()
        self.git("reset", "-q", "--hard", orphan)
        self.assertEqual(self.call("recover", code=1)["action"], "REPORT_CONFLICT")

    def test_state_is_ignored_automatically(self):  # D5
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.root,
                                capture_output=True, text=True).stdout
        self.assertNotIn(".ratchet", status)

    def test_complete_without_change_refused_then_abandon(self):  # D6
        self.file.write_text("orig")
        self.git("add", "-A")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qm", "f")
        self.call("intent", "edit", "file", "result")
        self.call("complete", "edit", code=1)
        self.call("abandon", "edit")
        self.assertEqual(self.actions(0), ["ABANDONED"])
        self.call("intent", "edit2", "file", "result")
        self.file.write_text("partial")
        self.call("abandon", "edit2", code=1)

    def test_edit_before_intent_is_reported(self):  # D6
        self.file.write_text("sneaky")
        self.call("intent", "edit", "file", "result")
        self.file.write_text("final")
        self.call("complete", "edit")
        result = self.call("finish", "result")
        self.assertTrue(result["verified"])
        self.assertIn("changed before its intent", result["warnings"][0])

    def test_adopt_unrecorded_change(self):  # D11
        self.file.write_text("orig")
        self.git("add", "-A")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qm", "f")
        self.file.write_text("unrecorded work")
        self.call("intent", "adopt", "file", "result")
        self.call("complete", "adopt")
        result = self.call("finish", "result")
        self.assertIn("adopted", result["warnings"][0])
        self.assertEqual(self.file.read_text(), "unrecorded work")

    def test_confirm_closes_external_check_and_conflict(self):  # D9 + K6 dead end
        self.write()
        self.call("intent", "publish", "external")
        self.call("complete", "publish")
        self.call("intent", "lint", "check")
        self.call("complete", "lint")
        self.call("finish", "result", code=1)
        self.call("confirm", "publish")
        self.call("confirm", "lint")
        self.file.write_text("user change")
        self.assertEqual(self.actions(1)[0], "REPORT_CONFLICT")
        self.call("confirm", "edit")
        self.assertEqual(self.actions(0), ["SKIP", "CONFIRMED", "CONFIRMED"])
        self.assertTrue(self.call("finish", "result")["verified"])

    def test_list_and_messages(self):  # R3 + D10
        p = subprocess.run([sys.executable, CLI, "list"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout)["tasks"][0]["task"], "demo")
        self.assertIn("already exists", self.call("start", code=1)["reason"])

    def test_external_never_certified(self):
        self.call("intent", "publish", "external")
        self.call("finish", "result", code=1)
        self.call("complete", "publish")
        self.call("finish", "result", code=1)

    def test_killed_external_writer(self):
        self.call("intent", "publish", "external")
        with subprocess.Popen([sys.executable, "-c",
                               "import time; open('receipt','a').write('sent'); print('ok',flush=True); time.sleep(30)"],
                              cwd=self.root, stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline(), b"ok\n")
            finally:
                child.kill()
                child.wait()
        self.expect("REQUEST_CONFIRMATION")
        self.expect("REQUEST_CONFIRMATION")
        self.assertEqual((self.root / "receipt").read_text(), "sent")

    def test_alias_drift_both_directions(self):
        for i, (first, second) in enumerate([("a", "./a"), ("./b", "b")]):
            self.call("intent", str(i), "file", first)
            target = self.root / first
            target.write_text("agent")
            self.call("complete", str(i))
            target.write_text("developer")
            self.assertEqual(self.call("intent", "retry", "file", second, code=1)["action"], "BLOCK")
            self.call("confirm", str(i))
            self.assertEqual(target.read_text(), "developer")

    def test_alias_interruption_and_finish(self):
        (self.root / "src").mkdir()
        for i, path in enumerate(["./src/f", "src//./f", "src/f"]):
            self.call("intent", str(i), "file", path)
            (self.root / path).write_text(str(i))
            report = self.call("recover", code=1)["operations"]
            self.assertEqual([x["action"] for x in report], ["SUPERSEDED"] * i + ["REVALIDATE"])
            self.assertEqual({x["output"] for x in report}, {"src/f"})
            self.call("complete", str(i))
        self.call("finish", "src/f", "./src/f", code=1)
        self.assertEqual(self.call("finish", "./src//f")["outputs"], ["src/f"])
        self.call("confirm", "0", code=1)
        self.call("intent", "discard", "file", "./src/f")
        self.call("abandon", "discard")
        self.call("finish", "src/f")

    def test_refuse_unsafe_aliases(self):
        import os
        self.file.write_text("x")
        os.link(self.file, self.root / "hard")
        (self.root / "link").symlink_to(self.root)
        for path in ["", ".", "./", "a/../b", "/tmp/f", "./.git/config", ".GiT/config",
                     ".ratchet/recover.sqlite3", "link/new", "result", "hard", "file/"]:
            with self.subTest(path=path):
                self.call("intent", "bad", "file", path, code=1)
        (self.root / "hard").unlink()
        if (self.root / "RESULT").exists():
            self.call("intent", "bad", "file", "RESULT", code=1)
        else:
            self.call("intent", "distinct", "file", "RESULT")

    def test_legacy_alternate_history(self):
        import sqlite3
        self.write()
        self.call("intent", "next", "file", "result")
        self.file.write_text("second")
        self.call("complete", "next")
        db = sqlite3.connect(self.root / ".ratchet/recover.sqlite3")
        self.addCleanup(db.close)
        with db:
            db.execute("UPDATE ops SET output='./result' WHERE id='next'")
        self.assertEqual(self.actions(0), ["SUPERSEDED", "SKIP"])
        self.call("finish", "result")
        with db:
            db.execute("UPDATE ops SET before='foreign' WHERE id='next'")
        before = db.execute("SELECT * FROM ops").fetchall()
        for cmd, args in [("recover", []), ("finish", ["result"]), ("confirm", ["next"])]:
            self.assertIn("review", self.call(cmd, *args, code=1)["reason"])
        self.assertEqual(before, db.execute("SELECT * FROM ops").fetchall())

    def test_branch_blocks_confirm_and_restores(self):
        self.write()
        self.git("switch", "-qc", "alternate")
        for cmd, args in [("recover", []), ("confirm", ["edit"])]:
            self.assertIn("Branch mismatch", self.call(cmd, *args, code=1)["reason"])
        self.git("switch", "-q", "-")
        self.expect("SKIP")
        self.file.write_text("developer")
        self.expect("REPORT_CONFLICT")
        self.call("confirm", "edit")
        self.expect("SKIP")

    def test_no_file_finish(self):
        self.call("finish", code=1)
        self.call("intent", "unused", "file", "result")
        self.call("abandon", "unused")
        self.assertTrue(self.call("finish")["verified"])

    def test_usage_and_missing_state(self):
        for args, code in [(["recover"], 2), (["recover", "demo"], 1)]:
            if code == 1:
                (self.root / ".ratchet/recover.sqlite3").rename(self.root / "saved")
            p = subprocess.run([sys.executable, CLI, *args], cwd=self.root,
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, code)
            if code == 2:
                self.assertFalse(p.stdout)
                self.assertIn("usage:", p.stderr)
            else:
                self.assertFalse(p.stderr)
                self.assertEqual(json.loads(p.stdout)["action"], "BLOCK")
