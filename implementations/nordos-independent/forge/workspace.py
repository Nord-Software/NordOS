"""Operate from the NordOS checkout, regardless of the caller's directory."""
import argparse
import os
import subprocess
import sys

import appspace
import desktop
from sources import LOCK, OS, PROJECTS, check, checkout, git, pins, revision
from sync import names, sync


def status(all_projects, online):
    lock = pins(LOCK.read_text())
    print(f"Workspace  {PROJECTS}")
    print("NordOS includes desktop/NordShell and desktop/NordCompositor.")
    print(f"{'Project':22} {'Branch':33} {'Revision':13} Lock / changes")
    for name in names(all_projects):
        repo = checkout(name)
        if not (repo / ".git").exists():
            print(f"{name:22} missing {repo}")
            continue
        branch = git(repo, "branch", "--show-current") or "detached"
        head = git(repo, "rev-parse", "HEAD")
        details = []
        if name in lock:
            details.append("pinned" if head == lock[name] else f"expected {lock[name][:10]}")
        if git(repo, "status", "--porcelain"):
            details.append("local changes")
        if name != "Skia":
            if online:
                upstream = git(repo, "ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
                details.append("on origin/main" if upstream == head else f"origin/main {upstream[:10]}")
            else:
                ref = git(repo, "for-each-ref", "--format=%(objectname)", "refs/remotes/origin/main")
                if ref and ref != head:
                    details.append(f"cached origin/main {ref[:10]}")
        print(f"{name:22} {branch:33} {head[:10]:13} {', '.join(details)}")
    machine = desktop.selected()
    record = desktop.read_record(machine / "build-info.txt") if machine else {}
    runtime, build = desktop.desktop_paths(record)
    if "FoundationRoot" in record:
        print("Foundation", runtime)
    sdk = build / "sdk"
    built = desktop.read_record(sdk / "sources.txt")
    issues = [name for name in ("NordToolkit", "Skia")
              if not (checkout(name) / ".git").exists() or built.get(name) != revision(checkout(name))
              or "-dirty" in built.get(name, "")]
    for item in ("lib/cmake/NordToolkit/NordToolkitConfig.cmake", "lib/libnord-toolkit.so.1.0",
                 "lib/libnord-toolkit-base.so.1.0", "include/nord-toolkit/ui/trusted_connection.h"):
        if not (sdk / item).is_file():
            issues.append(item)
    compiler = runtime / "host/bin/x86_64-buildroot-linux-gnu-g++"
    if not os.access(compiler, os.X_OK):
        issues.append("Buildroot compiler")
    print("SDK       ", sdk, "needs attention: " + ", ".join(issues) if issues else "ready")
    changes = desktop.desktop_changes(machine)
    print("Desktop   ", machine.resolve() if machine else "not installed")
    if machine:
        _, user = appspace.volumes(machine)
        print("User Space", f"Btrfs {user}" if user else "on root disk")
    print("VM record ", "differs: " + ", ".join(changes) if changes else "matches sources and desktop binaries")
    if desktop.PREVIOUS.is_symlink():
        print("Rollback  ", desktop.PREVIOUS.resolve())
    if (not os.path.lexists(PROJECTS / "forge") and desktop.LEGACY.is_symlink()
            and not os.path.lexists(desktop.CURRENT)):
        print("Migration incomplete. Resume with 'forge adopt --apply' from the original workspace.")


def main():
    parser = argparse.ArgumentParser(prog="forge", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    info = commands.add_parser("status", help="compare local sources, SDK and VM")
    info.add_argument("--online", action="store_true", help="read live origin/main revisions")
    sync_cmd = commands.add_parser("sync", help="fast-forward clean checkouts to the incoming lock")
    sync_cmd.add_argument("--dry-run", action="store_true", help="fetch and plan without moving branches")
    update = commands.add_parser("update", help="sync, verify, build, test and refresh the desktop")
    update.add_argument("--offline", action="store_true", help="verify the local lock without fetching")
    for command in (info, sync_cmd, update):
        command.add_argument("--all", action="store_true", help="include installed apps and other Nord projects")
    foundation = commands.add_parser(
        "foundation",
        help="build a fresh independent NordOS runtime"
    )
    foundation.add_argument(
        "--buildroot",
        help="path to the Buildroot source checkout"
    )
    foundation.add_argument(
        "--linux",
        help="path to the Linux kernel source directory"
    )
    foundation.add_argument(
        "--check", action="store_true",
        help="validate sources and configuration without compiling"
    )
    foundation.add_argument(
        "--jobs", type=int, default=8,
        help="parallel build jobs"
    )
    deploy = commands.add_parser("deploy", allow_abbrev=False,
                                 help="deploy a fresh foundation or refresh the installed desktop")
    deploy.add_argument("--foundation", metavar="DIR", help=(
        "create a fresh Btrfs desktop from a completed Forge foundation, "
        "leaving existing user data on the previous generation"))
    upgrade = commands.add_parser(
        "upgrade", help="replace the foundation while preserving persistent storage")
    upgrade.add_argument("--foundation", required=True, metavar="DIR")
    deploy.add_argument("--btrfs", action="store_true", help="migrate Application Space on a new generation")
    deploy.add_argument("--user-space", action="store_true",
                        help="migrate User Space to a private Btrfs disk, enabling Btrfs Application Space if needed")
    deploy.add_argument("--rebuild", action="store_true", help="prepare a new disk even if the record matches")
    pam = commands.add_parser("test-dependency-pam", allow_abbrev=False,
                              help="test signed installation with a disposable administrator")
    pam.add_argument("--install-viewer", action="store_true",
                     help="also install the viewer with two more approvals and launch both on reboot")
    pam.add_argument("--install-next", action="store_true",
                     help="Verify coexistence of two dependency versions")
    pam.add_argument("--reclaim-unused", action="store_true",
                     help="Test removal and reclamation of unused dependencies")
    commands.add_parser("test-dependency-review", help="build and preview the protected library review on a private disk")
    commands.add_parser("test-protected-dependencies", help="exercise administrative install and removal on a disposable Btrfs desktop")
    commands.add_parser("test-dependencies", help="verify native libraries across two disposable Btrfs boots")
    lifecycle = commands.add_parser("test-lifecycle", help="test Nord Write on a disposable desktop copy")
    lifecycle.add_argument("--graphical", action="store_true", help="review the reinstall in the protected desktop")
    software = commands.add_parser("test-software", help="review signed Nord Software on a disposable VM")
    software.add_argument("artifacts", help="directory produced by build-native-package.py")
    software.add_argument("--sha256", required=True, help="expected signed .npkg digest")
    software.add_argument("--publisher-key-sha256", required=True, help="expected Ed25519 key fingerprint")
    software.add_argument("--image", help="source qcow2 with existing publisher trust (default: current)")
    software.add_argument("--replace-sha256", help="allow interactive removal of exactly this old artifact")
    software.add_argument(
        "--provision-test-admin",
        action="store_true",
        help="Provision administrative access inside the disposable VM only",
    )
    software.add_argument("--check-only", action="store_true", help="verify transfer inputs without starting QEMU")
    admin = commands.add_parser("configure-admin", help="create a separate PAM administrator on a desktop copy")
    admin.add_argument("admin", help="new account name, with no login shell or desktop")
    install = commands.add_parser("install", help="review a signed native application on a desktop copy")
    enroll = commands.add_parser("enroll-publisher", allow_abbrev=False,
                                 help="preview a scoped application signing grant on a desktop copy")
    catalog = commands.add_parser("catalog-add", allow_abbrev=False,
                                  help="offer a signed standalone application on ordinary desktop boots")
    catalog.add_argument("--admin", required=True, help="existing separate PAM administrator for later reviews")
    catalog.add_argument("--check-only", action="store_true",
                         help="test catalog delivery and reboot on a disposable copy")
    for command in (install, enroll, catalog):
        command.add_argument("artifacts", help="directory containing one .npkg, its .sig and publisher.pem")
        command.add_argument("--publisher", required=True)
        command.add_argument("--sha256", required=True)
        command.add_argument("--publisher-key-sha256", required=True)
    enroll.add_argument("--policy-sha256", required=True, help="expected hash of the current guest policy")
    enroll.add_argument("--approve-sha256", help="review and apply this exact proposed policy interactively")
    enroll.set_defaults(admin=None)
    install.add_argument("--library", action="append", nargs=2, default=[], metavar=("ARCHIVE", "SHA256"),
                         help="supply a missing native .npkg and its digest, repeat for each missing library")
    install.add_argument(
        "--replace-sha256",
        metavar="SHA256",
        help="Replace exactly this installed artifact after protected removal",
    )
    install.add_argument("--admin", help="separate PAM administrator for Install and Publish")
    install.add_argument("--test-apptorv", action="store_true",
                         help="choose Install in native AppTorv, verify after reboot and discard the VM copy")
    install.add_argument("--check-only", action="store_true", help="test package and guest trust on a disposable copy")
    commands.add_parser("rollback", help="swap the active and previous desktops")
    commands.add_parser("run", help="start the active desktop").add_argument("--gallery", action="store_true")
    preview = commands.add_parser("preview", help="boot a disposable desktop")
    preview.add_argument("--gallery", action="store_true")
    preview.add_argument("--with-test-apps", action="store_true")
    preview.add_argument("--create-vm", action="store_true")
    migration = commands.add_parser("adopt", help="consolidate duplicate Fedora checkouts")
    action = migration.add_mutually_exclusive_group()
    action.add_argument("--prepare", action="store_true", help="test the completed Fedora build on a copy of the VM")
    action.add_argument("--apply", action="store_true", help="finish migration, reusing a verified VM when available")
    for name, help_text in [
        ("check", "check the lock and shell protocol"), ("sdk", "stage the Toolkit SDK"),
        ("build", "build the desktop incrementally"), ("test", "build and compare a clean SDK consumer"),
        ("ci", "run host desktop CI"),
    ]:
        commands.add_parser(name, help=help_text)
    dev = commands.add_parser(
        "dev", help="run a command using the selected foundation SDK")
    dev.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command == "install" and args.test_apptorv and args.check_only:
        install.error("--test-apptorv cannot be combined with --check-only")
    if args.command == "install" and args.replace_sha256:
        import re
        if not re.fullmatch(r"[0-9a-f]{64}", args.replace_sha256):
            install.error("--replace-sha256 requires a SHA-256 digest")
        if args.check_only:
            install.error("--replace-sha256 requires an installation transaction")
        if args.library:
            install.error("Dependent package replacement is not supported")
        if args.test_apptorv:
            if args.replace_sha256 != args.sha256:
                install.error("A disposable AppTorv reinstall requires the exact same artifact")
        elif args.replace_sha256 == args.sha256:
            install.error("Replacement must specify a different artifact")
    if args.command == "install" and not args.check_only and not args.admin:
        install.error("--admin is required for installation")
    here = LOCK.parent
    sdk = here.parent / "development/nord-dev"
    if args.command == "check":
        check("check")
        return
    if args.command == "ci":
        os.execlp("bash", "bash", here / "desktop-build", "ci")
    if args.command in ("sdk", "build", "test", "dev"):
        env = os.environ.copy()

        # Deployment and upgrade supply an already verified foundation.
        # Otherwise, select the foundation of the active desktop.
        if not env.get("NORD_FOUNDATION_ROOTFS_SHA256"):
            active = desktop.selected()
            if active is not None:
                active = active.resolve(strict=True)
                desktop.verify(active)
                record = desktop.read_record(active / "build-info.txt")
                if "FoundationRoot" in record:
                    runtime, _ = desktop.desktop_paths(record)
                    desktop.foundation_environment(
                        env, runtime, record["FoundationManifest"])

        if args.command == "dev":
            argv = args.argv
            if argv and argv[0] == "--":
                argv = argv[1:]
            if not argv:
                dev.error("a development command is required")
            subprocess.run(
                [sdk, "bash", here / "desktop-build", "sdk"],
                env=env, check=True)
            subprocess.run([sdk, *argv], env=env, check=True)
            return

        mode = "sdk" if args.command == "sdk" else "build"
        subprocess.run(
            [sdk, "bash", here / "desktop-build", mode],
            env=env, check=True)
        if args.command == "test":
            subprocess.run(
                [sdk, "bash", here.parent / "tests/desktop-sdk"],
                env=env, check=True)
        return
    if args.command == "preview":
        if args.create_vm:
            if args.gallery or args.with_test_apps:
                parser.error("--create-vm takes no other options")
            if not os.environ.get("NORD_DESKTOP_DIR"):
                os.execl(OS / "forge", "forge", "deploy")
        env = os.environ.copy()

        if not args.create_vm:
            active = desktop.selected()

            if active is not None:
                active = active.resolve(strict=True)
                desktop.verify(active)

                env["NORD_VM_IMAGE"] = str(active / "nordos.qcow2")

                record = desktop.read_record(active / "build-info.txt")

                if "FoundationRoot" in record:
                    runtime, _ = desktop.desktop_paths(record)

                    desktop.foundation_environment(
                        env,
                        runtime,
                        record["FoundationManifest"],
                    )

                    env["NORD_MIGRATE_APPSPACE"] = "refresh-foundation"
                else:
                    env["NORD_MIGRATE_APPSPACE"] = "keep"

                print(f"Preview source: {active}", flush=True)

        subprocess.run(
            [OS / "forge", "test" if args.create_vm else "build"],
            env=env,
            check=True,
        )

        subprocess.run(
            [desktop.SCRIPTS / "stage-desktop", *sys.argv[2:]],
            env=env,
            check=True,
        )
        return
    if args.command == "adopt":
        from adopt import adopt
        adopt(args.apply, args.prepare)
        return
    if args.command == "status":
        status(args.all, args.online)
        return
    if args.command == "sync":
        sync(args.all, args.dry_run)
        if not args.dry_run:
            subprocess.run([OS / "forge", "check"], check=True)
        return
    with desktop.exclusive():
        if args.command in ("configure-admin", "install", "enroll-publisher", "catalog-add"):
            from managed import run
            run(desktop, args)
        elif args.command == "test-dependency-pam":
            from dependency_pam import run
            run(
                desktop,
                install_viewer=args.install_viewer,
                install_next=args.install_next,
                reclaim_unused=args.reclaim_unused,
            )
        elif args.command == "test-dependency-review":
            from review_preview import run
            run(desktop)
        elif args.command == "test-protected-dependencies":
            from dependencies import run
            run(desktop, protected=True)
        elif args.command == "test-dependencies":
            from dependencies import run
            run(desktop)
        elif args.command == "test-software":
            from software import run
            run(desktop, args)
        elif args.command == "test-lifecycle":
            from lifecycle import run
            run(desktop, args.graphical)
        elif args.command == "run":
            desktop.run(args.gallery)
        elif args.command == "rollback":
            desktop.rollback()
        elif args.command == "foundation":
            from foundation import run
            run(desktop, args)
        elif args.command == "upgrade":
            desktop.deploy(foundation=args.foundation, upgrade=True)
        elif args.command == "deploy":
            desktop.deploy(args.rebuild, btrfs=args.btrfs, foundation=args.foundation,
                           user_space=args.user_space)
        elif args.command == "update":
            if args.offline and args.all:
                parser.error("--all requires an online sync")
            if not args.offline:
                sync(args.all)
                # Reload the entry point after a possible fast-forward of Forge itself.
                os.execl(OS / "forge", "forge", "update", "--offline")
            check("check")
            desktop.deploy()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"forge: {error.cmd[0]} failed with exit code {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"forge: {error}")
