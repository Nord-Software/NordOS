"""Validate the desktop's pinned inputs without changing any checkouts."""
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[1])
mode = sys.argv[2] if len(sys.argv) == 3 else "check"
pins = json.loads(Path(__file__).with_name("desktop.lock.json").read_text())
skia = Path(os.environ.get("SKIA_SOURCE_DIR", root / "NordToolkit/third_party/skia"))
if "SKIA_SOURCE_DIR" not in os.environ and not (skia / "BUILD.gn").is_file():
    skia = Path.home() / "Development/NordToolkit/third_party/skia"


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True).strip()


names = ["NordToolkit", "Skia"]
if mode != "sdk":
    names.extend(["NordCompositor", "NordShell"])
    protocol = "protocols/cutefish-shell-v1.xml"
    if (root / "NordToolkit" / protocol).read_bytes() != (root / "NordCompositor" / protocol).read_bytes():
        sys.exit("NordToolkit and NordCompositor have different shell protocols.")
if mode == "ci":
    names.extend(["NordIcons", "NordFramework"])
    # In the reusable workflow the caller under test replaces just its pin.
    for project in ("NordCompositor", "NordShell"):
        if os.environ.get("GITHUB_REPOSITORY") == f"serjykalstryke/{project}":
            pins[project] = os.environ["GITHUB_SHA"]
elif mode == "check":
    names.extend(["NordThor", "NordHeimdall"])
    names.extend(name for name in ("NordIcons", "NordFramework") if (root / name).is_dir())

for name in names:
    repo = skia if name == "Skia" else root / name
    if not (repo / ".git").exists():
        sys.exit(f"Missing {name} checkout at {repo}")
    actual = git(repo, "rev-parse", "HEAD")
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        actual += "-dirty"
    if actual != pins[name]:
        detail = f"{name} is {actual}, desktop.lock.json specifies {pins[name]}"
        if mode in ("check", "ci") or name == "Skia":
            sys.exit(detail)
        print(f"Building local sources. {detail}", file=sys.stderr)
    print(name, actual)
