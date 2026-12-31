"""The desktop lock covers external inputs. Shell and Compositor live in NordOS."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

# A development worktree may be a sibling of the primary NordOS checkout.
OS = Path(__file__).resolve().parents[3]
PROJECTS = OS.parent
LOCK = Path(__file__).with_name("desktop.lock.json")
REQUIRED = ("NordToolkit", "Skia", "NordThor", "NordHeimdall")
CI = ("NordIcons", "NordFramework")
PROTOCOL = "protocols/cutefish-shell-v1.xml"


def pins(data):
    lock = json.loads(data)
    if set(lock) != set(REQUIRED + CI) or any(
            not re.fullmatch("[0-9a-f]{40}", value) for value in lock.values()):
        raise ValueError("Unsupported desktop.lock.json. Check the Forge version and lock.")
    return lock


def checkout(name):
    if name == "NordOS":
        return OS
    if name == "Skia":
        return Path(os.environ["SKIA_SOURCE_DIR"])
    return PROJECTS / name


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def revision(repo):
    head = git(repo, "rev-parse", "HEAD")
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        return head + "-dirty"
    return head


def check(mode):
    lock = pins(LOCK.read_text())
    names = ["NordToolkit", "Skia"]
    if mode != "sdk":
        if (checkout("NordToolkit") / PROTOCOL).read_bytes() != (
                OS / "desktop/NordCompositor" / PROTOCOL).read_bytes():
            sys.exit("NordToolkit and NordCompositor have different shell protocols.")
        print("NordOS", revision(OS))
    if mode == "ci":
        names.extend(CI)
    elif mode == "check":
        names.extend(REQUIRED[2:])
        names.extend(name for name in CI if checkout(name).is_dir())
    for name in names:
        repo = checkout(name)
        if not (repo / ".git").exists():
            sys.exit(f"Missing {name} checkout at {repo}")
        actual = revision(repo)
        if actual != lock[name]:
            detail = f"{name} is {actual}, desktop.lock.json specifies {lock[name]}"
            if mode in ("check", "ci") or name == "Skia":
                sys.exit(detail)
            print(f"Building local sources. {detail}", file=sys.stderr)
        print(name, actual)


if __name__ == "__main__":
    check(sys.argv[1] if len(sys.argv) > 1 else "check")
