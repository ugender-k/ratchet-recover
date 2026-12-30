"""Build a reproducible marketplace archive from the source root."""
import hashlib
from pathlib import Path
import re
import zipfile

VERSION = re.search(r"^version: (\d+\.\d+\.\d+)$", Path("SKILL.md").read_text(), re.M)[1]
OUTPUT = Path(f"ratchet-recover-{VERSION}.zip")


def build():
    if not Path("scripts/recover.py").read_text().startswith(f'"""Ratchet Recover {VERSION}. '):
        raise ValueError("Runtime and SKILL.md versions differ")
    with zipfile.ZipFile(OUTPUT, "w") as archive:
        for name in ("LICENSE", "SKILL.md", "scripts/recover.py"):
            archive.writestr(zipfile.ZipInfo(name), Path(name).read_bytes())
    digest = hashlib.sha256(OUTPUT.read_bytes()).hexdigest()
    OUTPUT.with_suffix(".zip.sha256").write_text(f"{digest}  {OUTPUT}\n")
    print(OUTPUT, digest)


if __name__ == "__main__":
    build()
