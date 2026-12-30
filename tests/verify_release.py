"""Run from source root with python3 tests/verify_release.py after packaging."""
import ast
import hashlib
import re
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import textwrap
import zipfile

if not __debug__:
    raise SystemExit("Verification requires assertions enabled")
current = re.search(r"^version: (\d+\.\d+\.\d+)$", Path("SKILL.md").read_text(), re.M)[1]
package = Path(f"ratchet-recover-{current}.zip")
digest = hashlib.sha256(package.read_bytes()).hexdigest()
assert package.with_suffix(".zip.sha256").read_text() == f"{digest}  {package}\n"
archive = zipfile.ZipFile(package)
assert archive.testzip() is None
assert sorted(archive.namelist()) == ["LICENSE", "SKILL.md", "scripts/recover.py"]
for name in archive.namelist():
    assert archive.read(name) == Path(name).read_bytes()
script = archive.read("scripts/recover.py")
skill = archive.read("SKILL.md").decode()
front = dict(line.split(": ", 1) for line in skill.split("---\n")[1].splitlines())
assert front["name"] == "ratchet-recover" and front["description"]
assert front["version"] == current and script.startswith(f'"""Ratchet Recover {current}. '.encode())
assert len(script) < 20000
for node in ast.walk(ast.parse(script)):
    if isinstance(node, ast.Import):
        assert all(x.name in "argparse hashlib json os sqlite3 subprocess sys".split() for x in node.names)
    if isinstance(node, ast.ImportFrom):
        assert node.module == "pathlib" and not node.level


def project(root):
    for args in ["init -q", "-c user.name=T -c user.email=t@example.org commit -qm base --allow-empty"]:
        subprocess.run(["git", *args.split()], cwd=root, check=True)


def rr(args, code=0, data=script):
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "recover.py"
        target.write_bytes(data)
        p = subprocess.run([sys.executable, "-I", "-S", target, *args.split()],
                           cwd=root, capture_output=True, text=True)
    assert not target.exists()
    print(json.dumps(dict(command=args, code=p.returncode, stdout=p.stdout, stderr=p.stderr)))
    assert p.returncode == code
    if code == 2:
        assert p.stderr and not p.stdout
        return
    assert not p.stderr
    return json.loads(p.stdout)


with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as tmp:
    project(root)
    target = Path(tmp) / "recover.py"
    target.write_bytes(script)
    example = textwrap.dedent("    python3" + skill.split("    python3", 1)[1].split("## Status")[0])
    subprocess.run(["sh", "-ec", 'RR="$1"\n' + example, "demo", target], cwd=root, check=True)

# The historical regression fixture is optional in a fresh checkout.
legacy = Path("ratchet-recover-0.1.3.zip")
cases = [(False, script)]
if legacy.exists():
    cases.append((True, zipfile.ZipFile(legacy).read("scripts/recover.py")))
for old, data in cases:
    with tempfile.TemporaryDirectory() as root:
        project(root)
        f = Path(root) / "src/f"
        f.parent.mkdir()
        rr("start t", data=data)
        rr("intent t first file src/f", data=data)
        f.write_text("agent")
        rr("complete t first", data=data)
        rr("finish t ./src/f", int(old), data)
        f.write_text("developer")
        rr("intent t second file src/f", 1, data)
        rr("intent t second file ./src/f", int(not old), data)
        assert f.read_text() == "developer"
        if not old:
            assert rr("recover t", 1)["operations"][0]["action"] == "REPORT_CONFLICT"

with tempfile.TemporaryDirectory() as root:
    project(root)
    rr("recover", 2)
    rr("recover discount", 1)
    rr("start discount")
    rr("intent discount initial file orders.py")
    orders = Path(root) / "orders.py"
    orders.write_text("def discount(n): return n // 10 if n > 10000 else 0\n")
    rr("complete discount initial")
    rr("intent discount tests file test_orders.py")
    (Path(root) / "test_orders.py").write_text(
        "from orders import discount\nassert [discount(n) for n in (9999,10000,10019)] == [0,1000,1001]\n")
    rr("complete discount tests")
    test = [sys.executable, "-B", "test_orders.py"]
    failure = subprocess.run(test, cwd=root, capture_output=True)
    assert failure.returncode == 1 and b"AssertionError" in failure.stderr
    rr("intent discount fix file ./orders.py")
    expected = orders.read_text().replace("> ", ">= ")
    with subprocess.Popen([sys.executable, "-c",
            "import time,pathlib; pathlib.Path('orders.py').write_text(" + repr(expected) +
            "); print('written',flush=True); time.sleep(30)"], cwd=root, stdout=subprocess.PIPE) as worker:
        try:
            assert worker.stdout.readline() == b"written\n"
        finally:
            worker.kill()
            assert worker.wait() == -signal.SIGKILL
    assert rr("list")["tasks"][0]["open"] == 1
    assert [i["action"] for i in rr("recover discount", 1)["operations"]] == [
        "SUPERSEDED", "SKIP", "REVALIDATE"]
    assert orders.read_text() == expected
    rr("complete discount fix")
    rr("intent discount docs file README.md")
    (Path(root) / "README.md").write_text("Discount is 10% from 10000 cents, rounded down.\n")
    rr("complete discount docs")
    subprocess.run(test, cwd=root, check=True)
    rr("recover discount")
    assert rr("finish discount orders.py test_orders.py README.md")["verified"]
    subprocess.run([sys.executable, "-B", "-c", "from orders import discount; "
                    "assert all(discount(n)==(0 if n<10000 else n*10//100) for n in range(50001))"],
                   cwd=root, check=True)
    rr("start external")
    rr("intent external send external")
    assert rr("recover external", 1)["operations"][0]["action"] == "REQUEST_CONFIRMATION"
    (Path(root) / ".ratchet/recover.sqlite3").write_bytes(b"invalid database")
    assert rr("recover discount", 1)["action"] == "BLOCK"
print("Archive checks passed")
