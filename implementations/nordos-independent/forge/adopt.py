"""One-time, reversible migration of the two original Fedora workspaces."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import tempfile

from desktop import verify
from sources import OS, PROJECTS, git
from sync import fast_forward, require_clean

EMBEDDED = ("NordShell", "NordCompositor")
EXTERNAL = ("NordToolkit", "NordThor", "NordHeimdall")
PROJECT_NAMES = ("NordOS", *EMBEDDED, *EXTERNAL)


def inspect(source, target):
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("Run adopt from the separate, consolidated NordOS checkout.")
    if os.path.lexists(target / "forge"):
        raise ValueError(f"Existing workspace entry point at {target / 'forge'}. Check forge status.")
    if os.path.lexists(target / "VMs/NordOS/current") or os.path.lexists(target / "VMs/NordOS/previous"):
        raise ValueError("Development already has a managed desktop. Check it before migrating.")
    if os.path.lexists(source / "VMs/NordOS/current"):
        raise ValueError("The source has a second managed desktop. Resolve which disk to keep first.")
    revisions = {}
    for name in PROJECT_NAMES:
        for root in (source, target):
            repo = root / name
            if repo.is_symlink() or not (repo / ".git").is_dir():
                raise ValueError(f"Expected an independent clone at {repo}")
            if git(repo, "worktree", "list", "--porcelain").count("worktree ") != 1:
                raise ValueError(f"Linked worktrees in {repo}. Keep them intact.")
            if git(repo, "remote", "get-url", "origin") != git(source / name, "remote", "get-url", "origin"):
                raise ValueError(f"Origin mismatch for {name}.")
            branch = "main"
            if name == "NordOS" and root == source:
                branch = git(repo, "branch", "--show-current")
                if branch not in ("main", "development/consolidated-desktop"):
                    raise ValueError(f"Unexpected integration branch {branch}.")
            revisions[repo] = require_clean(repo, branch)
        if name != "NordOS" and revisions[source / name] != revisions[target / name]:
            raise ValueError(f"The {name} checkouts differ. Reconcile them before adopting.")
        if name in EMBEDDED:
            fast_forward(source / "NordOS", revisions[source / name], revisions[source / "NordOS"])
    fast_forward(source / "NordOS", revisions[target / "NordOS"], revisions[source / "NordOS"])
    legacy = source / "NordShell/build/desktop"
    guest = target / "NordShell/build/desktop"
    sdk = target / "NordOS/build/independent/sdk"
    if legacy.is_symlink() or not guest.is_symlink() or guest.resolve() != legacy:
        raise ValueError("The two workspaces must share the existing desktop before adoption.")
    if not sdk.is_symlink() or sdk.resolve() != source / "NordOS/build/independent/sdk":
        raise ValueError("Unexpected existing Toolkit SDK. Leaving both installations alone.")
    if os.path.lexists(target / "NordOS/desktop/NordShell/build/desktop"):
        raise ValueError("An integrated Shell desktop already exists.")
    return revisions, verify(legacy)


def replace_with_link(path, destination, backup, undo):
    if os.path.lexists(path):
        if backup is None:
            raise ValueError(f"Unexpected existing path {path}")
        backup.parent.mkdir(parents=True, exist_ok=True)
        path.rename(backup)
        undo.callback(backup.rename, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(os.path.relpath(destination, path.parent))
    undo.callback(path.unlink)


def migrate(source, target, apply):
    revisions, disk = inspect(source, target)
    print(f"Active workspace: {target}")
    print(f"NordOS: {revisions[target / 'NordOS'][:10]} -> {revisions[source / 'NordOS'][:10]}")
    print("Retain all original clones, branches and stashes in a private backup.")
    print("Rebuild the SDK and test an independent copy of the installed VM before switching paths.")
    if not apply:
        print("Dry run. Run forge adopt --apply on Fedora to proceed.")
        return
    if not os.access(target, os.W_OK) or not os.access(source, os.W_OK):
        raise ValueError("Both workspace directories need write access. Run adopt on the Fedora host.")
    if source.stat().st_dev != target.stat().st_dev:
        raise ValueError("The workspace and Development must share a filesystem for reversible renames.")

    os_repo = target / "NordOS"
    commit = revisions[source / "NordOS"]
    git(os_repo, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", source / "NordOS", commit)
    git(os_repo, "merge", "--ff-only", "--no-overwrite-ignore", commit)
    revisions[os_repo] = commit
    # A fresh process must resolve its own SDK and VM roots after switching checkouts.
    env = {k: v for k, v in os.environ.items() if not k.startswith("NORD_") and k != "SKIA_SOURCE_DIR"}
    forge = os_repo / "forge"
    subprocess.run([forge, "check"], env=env, check=True)
    # Stage a new disk away from the live entry point. Neither failed builds
    # nor interrupted copies can redirect an existing launcher.
    vms = target / "VMs/NordOS"
    vms.mkdir(parents=True, mode=0o700, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix="desktop-import-", dir=vms)) / "vm"
    legacy = source / "NordShell/build/desktop"
    subprocess.run([forge, "preview", "--create-vm"], check=True, env=dict(
        env, NORD_VM_IMAGE=str(legacy / "nordos.qcow2"), NORD_DESKTOP_DIR=str(staged)))
    verify(staged)
    if inspect(source, target) != (revisions, disk):
        raise ValueError("A checkout or the VM changed during migration. No paths switched.")

    backups = target / "Backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    archive = Path(tempfile.mkdtemp(prefix="nord-before-forge-", dir=backups))
    print(f"Backup: {archive}", flush=True)
    with ExitStack() as undo:
        def link(path, dest, old=None):
            replace_with_link(path, dest, archive / old if old else None, undo)

        link(vms / "current", staged)
        link(os_repo / "desktop/NordShell/build/desktop", vms / "current")
        link(os_repo / "build/independent/sdk", target / "Builds/NordOS/forge/sdk", "old-sdk-link")
        for name in EMBEDDED:
            link(target / name, os_repo / "desktop" / name, "development/" + name)
        for name in (*EMBEDDED, *EXTERNAL, "NordOS"):
            link(source / name, target / name, "workspace/" + name)
        link(vms / "previous", archive / "workspace/NordShell/build/desktop")
        link(target / "forge", forge)
        for name in PROJECT_NAMES:
            if not (source / name).samefile(target / name):
                raise ValueError(f"Workspace alias mismatch for {name}")
        verify(vms / "previous")
        subprocess.run([target / "forge", "check"], env=env, check=True)
        undo.pop_all()
    print(f"Consolidated. Open {target} and run ./forge status.")


def adopt(apply):
    target = (Path.home() / "Development").resolve()
    if PROJECTS == target and (target / "forge").is_symlink():
        print(f"Already using {target}. Run ./forge status.")
        return
    migrate(PROJECTS, target, apply)
