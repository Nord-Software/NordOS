#!/usr/bin/env python3
"""Install locked native runtime components into a target filesystem."""

import json
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
PROJECTS = BASE.parents[2]
LOCK = BASE / "forge/desktop.lock.json"


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args]
    )


def install(root):
    root = root.resolve(strict=True)

    if root == Path("/"):
        raise ValueError("Refusing to modify host filesystem")

    lock = json.loads(LOCK.read_text())
    system = root / "ApplicationSpace/NordOS/System"

    components = {
        "NordThor": (
            "Libraries/thor",
            r"nord_thor/[a-zA-Z0-9_]+\.py",
        ),
        "NordHeimdall": (
            "Services/Heimdall",
            r"[a-zA-Z0-9_]+\.py",
        ),
    }

    # Validate every component before installing anything.
    planned = []

    for name, (destination, pattern) in components.items():
        repo = PROJECTS / name
        revision = lock[name]

        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError(f"Invalid revision: {name}")

        actual = git(repo, "rev-parse", "HEAD").decode().strip()

        if actual != revision:
            raise ValueError(f"Revision mismatch: {name}")

        if git(repo, "status", "--porcelain"):
            raise ValueError(f"Dirty component: {name}")

        tracked = git(
            repo, "ls-tree", "-r", "--name-only", revision
        ).decode().splitlines()

        files = sorted(
            file for file in tracked
            if re.fullmatch(pattern, file)
        )

        if not files:
            raise ValueError(f"No runtime modules: {name}")

        for file in files:
            payload = git(repo, "show", f"{revision}:{file}")
            compile(payload, file, "exec")

            target = system / destination / file
            planned.append((target, payload))

        print(f"VERIFIED {name}: {revision} ({len(files)} modules)")

    for target, payload in planned:
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError(f"Unsafe target: {target}")

        target.write_bytes(payload)
        target.chmod(0o644)

    print("PASS: Locked native runtime components installed.")


if __name__ == "__main__":
    install(Path(sys.argv[1]))
