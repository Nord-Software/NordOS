"""Plan all revisions before changing a checkout. Never stash or reset work."""
from dataclasses import dataclass
from pathlib import Path
import subprocess

from sources import CI, LOCK, OS, PROJECTS, PROTOCOL, REQUIRED, checkout, git, pins

# Only these independently released projects participate in an explicit --all.
EXTRA = (
    "NordBootTheme", "NordCalculator", "NordComputerUse", "NordDesktopPortal",
    "NordDisplayManager", "NordFiles", "NordInstaller", "NordSettings",
    "NordSoftwareCenter", "NordTerminal", "NordTextEditor", "NordVideo",
    "NordWebKit", "NordWrite", "TypewriterOS",
)


def names(include_apps=False):
    optional = CI + (EXTRA if include_apps else ())
    return ["NordOS", *REQUIRED, *(n for n in optional if checkout(n).is_dir())]


def require_clean(repo, branch="main"):
    if not (repo / ".git").exists() or Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo.resolve():
        raise ValueError(f"Missing or unexpected Git checkout at {repo}")
    if git(repo, "branch", "--show-current") != branch:
        raise ValueError(f"{repo} must be on {branch or 'a detached commit'} for sync")
    if git(repo, "status", "--porcelain"):
        raise ValueError(f"Local changes in {repo}. Commit or put them aside before syncing.")
    for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge"):
        if (repo / git(repo, "rev-parse", "--git-path", state)).exists():
            raise ValueError(f"Unfinished Git operation in {repo}")
    return git(repo, "rev-parse", "HEAD")


def main_tip(repo):
    git(repo, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
        "origin", "refs/heads/main:refs/remotes/origin/main")
    return git(repo, "rev-parse", "refs/remotes/origin/main")


def fast_forward(repo, old, new):
    if subprocess.call(["git", "-C", repo, "merge-base", "--is-ancestor", old, new]):
        raise ValueError(f"{repo.name} cannot fast-forward {old[:10]} to {new[:10]}. "
                         "Resolve the branch or pin before syncing.")


@dataclass(frozen=True)
class Change:
    name: str
    old: str
    new: str

    def apply(self):
        repo = checkout(self.name)
        if require_clean(repo, "" if self.name == "Skia" else "main") != self.old:
            raise ValueError(f"{repo} changed during sync. Run sync again.")
        if self.name == "Skia":
            git(repo, "checkout", "--quiet", "--detach", "--no-overwrite-ignore", self.new)
        else:
            git(repo, "merge", "--quiet", "--ff-only", "--no-overwrite-ignore", self.new)


def sync(include_apps=False, dry_run=False):
    selected = names(include_apps)
    old = {n: require_clean(checkout(n), "" if n == "Skia" else "main") for n in selected}
    target = {"NordOS": main_tip(OS)}
    if old["NordOS"] != target["NordOS"] and subprocess.call(
            ["git", "-C", OS, "merge-base", "--is-ancestor", target["NordOS"], old["NordOS"]]) == 0:
        # A local integration may be waiting for its first push. Its lock is authoritative.
        print("NordOS main is ahead of origin/main. Keeping the local commit and lock.", flush=True)
        target["NordOS"] = old["NordOS"]
    else:
        fast_forward(OS, old["NordOS"], target["NordOS"])
    lock = pins(git(OS, "show", f"{target['NordOS']}:{LOCK.relative_to(OS)}"))
    changes = []
    # Update the coordinating checkout last so a failed run can be retried.
    for name in selected[1:] + ["NordOS"]:
        repo = checkout(name)
        if name != "NordOS":
            target[name] = lock[name] if name in lock else main_tip(repo)
        new = target[name]
        if old[name] == new:
            continue
        if name == "Skia":
            if repo.resolve() != (PROJECTS / "NordToolkit/third_party/skia").resolve() or (
                    old[name] != pins(LOCK.read_text())["Skia"]):
                raise ValueError("Skia has a custom location or revision. Update it separately.")
            git(repo, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
                "--depth=1", "origin", new)
        elif name in lock:
            main_tip(repo)
            fast_forward(repo, old[name], new)
        changes.append(Change(name, old[name], new))
    shell = git(OS, "rev-parse", f"{target['NordOS']}:desktop/NordCompositor/{PROTOCOL}")
    toolkit = git(checkout("NordToolkit"), "rev-parse", f"{target['NordToolkit']}:{PROTOCOL}")
    if shell != toolkit:
        raise ValueError("Incoming shell protocols disagree. No checkouts changed.")
    for change in changes:
        print(f"{change.name}  {change.old[:10]} -> {change.new[:10]}", flush=True)
    if dry_run:
        print("Dry run. No checkouts changed.")
        return
    for change in changes:
        change.apply()
    print(f"Synced {len(selected)} inputs, {len(changes)} changed.", flush=True)
