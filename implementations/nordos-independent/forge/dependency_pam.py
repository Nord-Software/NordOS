"""Exercise the ordinary Heimdall, Thor and PAM path on a disposable disk pair."""
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import termios
from types import SimpleNamespace

import appspace
import dependencies
import managed
import review_preview
from dependency_guest import LIB, digest, require
from dependency_pam_guest import (
    ADMIN, APP, MODULES, PHASES, MEDIA,
    VIEWER, REUSE_PHASE, NEXT, VERSIONS_PHASE,
)

HERE = Path(__file__).resolve().parent
DEV = HERE.parent / "development"


def fixture_snapshot(projects, work, app, artifact, key, libraries):
    """Use the same signed input planner as forge install. No network or external trust."""
    snapshot = work / (app + "-transfer")
    snapshot.mkdir(mode=0o700)
    for original, name in (("public.pem", "publisher.pem"), (app + ".npkg", "package.npkg"),
                           (app + ".npkg.sig", "package.npkg.sig")):
        shutil.copyfile(work / original, snapshot / name)
    thor = projects / "NordThor/thor"
    sys.path.insert(0, str(thor.parent))
    try:
        from nord_thor.authentication import verify_package
        report = verify_package(snapshot / "package.npkg", snapshot / "package.npkg.sig",
                                snapshot / "publisher.pem", "forge-probe", "x86_64")
    finally:
        sys.path.pop(0)
    args = SimpleNamespace(command="install", admin=ADMIN if libraries else None,
                           sha256=artifact, publisher_key_sha256=key, publisher="forge-probe",
                           library=libraries)
    return managed.package_inputs(thor, snapshot, app + "-1-x86_64.npkg", report, args)


def inputs(projects, cc, work, compositor):
    sys.path.insert(0, str(projects / "NordThor"))
    try:
        signed, _ = dependencies.build_inputs(projects, cc, work)
    finally:
        sys.path.pop(0)
    # Reuse the exact signed fixtures from test-protected-dependencies. Transfer one pair.
    require(not (work / "signing.key").exists(), "Fixture signing key was not removed")
    request, packages = fixture_snapshot(projects, work, APP, signed["artifacts"][APP], signed["key"],
                                         [(work / "lib1.npkg", signed["artifacts"]["lib1"])])
    roots = {"thor": projects / "NordThor/nord_thor",
             "user": projects / "NordOS/system/user-api/nord_user_api",
             "heimdall": projects / "NordHeimdall"}
    runtime = [compositor, DEV / "nord-isolated-session.py"]
    for name, (project, target) in MODULES.items():
        path = roots[project] / target.name
        require(path.is_file() and not path.is_symlink(), f"Missing or unsafe runtime source {path}")
        if path.name != name:
            path = Path(shutil.copyfile(path, work / name))
        runtime.append(path)
    files = runtime + [path for path in packages if path.suffix != ".py"]
    require(len(files) == len(MEDIA) and {p.name for p in files} == MEDIA, "Unexpected transfer list")
    plan = dict(request=request, viewer=signed["artifacts"][VIEWER], key=signed["key"], app=signed["artifacts"][APP], lib=signed["artifacts"]["lib1"],
                runtime={path.name: digest(path) for path in runtime}, run=secrets.token_hex(16))
    plan["next"] = signed["artifacts"][NEXT]
    plan["lib2"] = signed["artifacts"]["lib2"]
    return plan, files


def wait_for_user(app=APP):
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    version = "2" if app == NEXT else "1"
    print(
        f"QEMU will ask you to authorize Install and Publish "
        f"for {app} with {LIB} v{version}."
    )
    if app == NEXT:
        print("On Install, confirm 1 new and 0 reused libraries. Cancel if it differs.")
    if app == VIEWER:
        print("On Install, confirm 0 new and 1 reused library. Cancel if it differs.")
    print(f"Use Next if shown, then type the temporary {ADMIN} password and press Enter on BOTH screens.")
    print("Each review lasts 90 seconds. Escape cancels the trial.", flush=True)
    try:
        answer = input("Press Enter when ready to open QEMU, or type q to cancel. ")
    except EOFError:
        answer = "q"
    require(not answer, "Trial cancelled")


def exercise(desktop, work, plan, files):
    wrapper = work / "managed_guest.py"
    common = work / "pam_helpers.py"
    shutil.copyfile(HERE / "dependency_pam_guest.py", wrapper)
    shutil.copyfile(HERE / "managed_guest.py", common)
    helpers = [wrapper, common, HERE / "dependency_guest.py", HERE / "appspace_guest.py",
               HERE / "software_guest.py", HERE / "managed_dependencies.py"]
    if plan.get("installViewer"):
        helpers.append(HERE / "dependency_reuse.py")
        count = 3 if plan.get("installNext") else 2
        print(
            f"This trial installs {count} applications. "
            "Each app needs Install and Publish approval.",
            flush=True,
        )
    if plan.get("installNext"):
        helpers.append(HERE / "dependency_versions.py")
    if plan.get("reclaimUnused"):
        helpers.append(HERE / "dependency_reclamation.py")
    managed.stage_service(work)
    print(f"Disposable administrator only. At the guest prompt type create {ADMIN}.", flush=True)
    print("Choose a NEW throwaway password twice. Never reuse or share any password.", flush=True)
    managed.boot(desktop.SCRIPTS, work, "configure", {"admin": ADMIN},
                 [HERE / "managed_guest.py", HERE / "software_guest.py"])
    wait_for_user()
    print(f"App SHA-256      {plan['app']}\nLibrary SHA-256  {plan['lib']}", flush=True)
    managed.boot(desktop.SCRIPTS, work, PHASES[0], plan, helpers + files)
    (work / "transfer.tar").unlink()
    print("Rebooting without packages, signing material or runtime updates.", flush=True)
    managed.boot(desktop.SCRIPTS, work, PHASES[1], plan, helpers)
    return helpers


def check_reuse(desktop, work, plan, helpers=None):
    request, files = fixture_snapshot(desktop.PROJECTS, work, VIEWER, plan["viewer"], plan["key"], [])
    request["volume"] = plan["volume"]
    require(request["libraries"] == [] and {path.name for path in files} ==
            {"package.npkg", "package.npkg.sig", "publisher.pem", "appspace_guest.py",
             "managed_dependencies.py"}, "Reuse check must not carry any library inputs")
    (work / "transfer.tar").unlink()
    media = [HERE / "managed_guest.py", HERE / "software_guest.py", *files]
    if not plan.get("installViewer"):
        print("Checking probe-viewer without sending a library. No approvals needed.", flush=True)
        managed.boot(desktop.SCRIPTS, work, "check", request, media)
        print("PASS  probe-viewer resolved the verified v1 library from the store.", flush=True)
        return
    require(helpers and all(path.suffix == ".py" for path in helpers),
            "The final verification boot must contain only test helpers")
    from dependency_reuse import validate_viewer
    request["admin"] = ADMIN
    validate_viewer(plan, request)
    print(f"Viewer SHA-256   {plan['viewer']}\nStored library   {plan['lib']}", flush=True)
    wait_for_user(VIEWER)
    # The ordinary managed guest independently authenticates the new app and
    # verifies the committed library. No special approval provider is installed.
    managed.boot(desktop.SCRIPTS, work, "install", request, media)
    (work / "transfer.tar").unlink()
    print("Rebooting without package media to verify and launch both applications.", flush=True)
    managed.boot(desktop.SCRIPTS, work, REUSE_PHASE, dict(plan, viewerRequest=request), helpers)
    if plan.get("installNext"):
        plan["viewerRequest"] = request


def check_versions(desktop, work, plan, helpers):
    from dependency_versions import validate_next

    require(
        plan.get("installViewer") is True
        and plan.get("installNext") is True,
        "Version testing requires the viewer installation",
    )

    request, files = fixture_snapshot(
        desktop.PROJECTS,
        work,
        NEXT,
        plan["next"],
        plan["key"],
        [(work / "lib2.npkg", plan["lib2"])],
    )

    request["volume"] = plan["volume"]
    validate_next(plan, request)

    require(
        len(files) == 7
        and {path.name for path in files} == {
            "package.npkg",
            "package.npkg.sig",
            "publisher.pem",
            "lib1.npkg",
            "lib1.npkg.sig",
            "appspace_guest.py",
            "managed_dependencies.py",
        },
        "Unexpected Next transfer media",
    )

    require(
        helpers and all(path.suffix == ".py" for path in helpers),
        "Final verification must contain only test helpers",
    )

    (work / "transfer.tar").unlink()

    media = [
        HERE / "managed_guest.py",
        HERE / "software_guest.py",
        *files,
    ]

    print(
        f"Next SHA-256      {plan['next']}\n"
        f"Library v2       {plan['lib2']}",
        flush=True,
    )

    wait_for_user(NEXT)
    managed.boot(desktop.SCRIPTS, work, "install", request, media)

    (work / "transfer.tar").unlink()

    print(
        "Rebooting without package media to verify "
        "both dependency versions and all three applications.",
        flush=True,
    )

    managed.boot(
        desktop.SCRIPTS,
        work,
        VERSIONS_PHASE,
        dict(plan, nextRequest=request),
        helpers,
    )

    if plan.get("reclaimUnused"):
        plan["nextRequest"] = request



def check_reclamation(scripts, work, plan, helpers):
    """Execute authorized reclamation and verify another offline boot."""

    require(
        plan.get("installViewer")
        and plan.get("installNext")
        and plan.get("reclaimUnused"),
        "Reclamation requires all three installed fixtures",
    )

    require(
        isinstance(plan.get("nextRequest"), dict),
        "Missing surviving application request",
    )

    (work / "transfer.tar").unlink(missing_ok=True)

    print(
        "\nPRIVATE VM MAINTENANCE\n"
        "Press Enter when the guest requests maintenance access.\n"
        "At the guest root shell, enter the following command:\n",
        flush=True,
    )

    print(
        "mkdir -m 700 /run/nord-forge && "
        "cd /run/nord-forge && "
        "tar xf /dev/vdb && "
        "python3 -IB managed_guest.py && "
        "systemctl poweroff",
        flush=True,
    )

    print(
        "\nReview each transaction before approving.\n"
        "Expected operations: remove, remove, reclaim.\n"
        "Do not enter these approvals before their prompts.",
        flush=True,
    )

    managed.boot(
        scripts,
        work,
        "dependency-reclamation",
        plan,
        helpers,
    )

    (work / "transfer.tar").unlink()

    print(
        "Rebooting without package media to verify reclamation.",
        flush=True,
    )

    managed.boot(
        scripts,
        work,
        "verify-dependency-reclamation",
        plan,
        helpers,
    )

    print(
        "PASS: Authorized reclamation survived reboot.",
        flush=True,
    )


def run(desktop, *, install_viewer=False, install_next=False,
        reclaim_unused=False):
    require(
        not reclaim_unused or (install_viewer and install_next),
        "--reclaim-unused requires --install-viewer and --install-next",
    )
    require(
        not install_next or install_viewer,
        "--install-next requires --install-viewer",
    )
    require(os.geteuid() != 0 and sys.stdin.isatty() and sys.stdout.isatty(),
            "Use an interactive Fedora terminal as a regular user")
    require(desktop.CURRENT.is_symlink(), "Select a Btrfs trial first")
    source = desktop.CURRENT.resolve(strict=True)
    require(source.is_relative_to(desktop.ROOT.resolve()) and not (source / "nordos.qcow2").is_symlink(),
            "Unexpected desktop source")
    volume = appspace.identify(source)
    require(volume, "Expected a Btrfs Application Space desktop")
    before = managed.original(desktop, source)
    cc = desktop.runtime_root() / "host/bin/x86_64-buildroot-linux-gnu-gcc"
    require(os.access(cc, os.X_OK), f"Missing compiler {cc}")
    with tempfile.TemporaryDirectory(dir=desktop.ROOT, prefix="pam-test-") as folder:
        work = Path(folder)
        binary = review_preview.build(desktop, work)
        plan, files = inputs(desktop.PROJECTS, cc, work, binary)
        plan["volume"] = volume
        managed.copy_disk(work, source)
        require(appspace.volume_id(work / appspace.DISK) == volume
                and not (work / appspace.DISK).samefile(source / appspace.DISK), "Expected private disks")
        if install_viewer:
            plan["installViewer"] = True
        if install_next:
            plan["installNext"] = True
        if reclaim_unused:
            plan["reclaimUnused"] = True
        helpers = exercise(desktop, work, plan, files)
        check_reuse(desktop, work, plan, helpers)
        if install_next:
            check_versions(desktop, work, plan, helpers)
        if reclaim_unused:
            check_reclamation(
                desktop.SCRIPTS, work, plan, helpers
            )
        appspace.verify_root(work, volume)
        require(appspace.volume_id(work / appspace.DISK) == volume, "Application Space UUID changed")
        appspace.check_disk(work / appspace.DISK)
        require(before == managed.original(desktop, source), "Desktop changed during trial")
    if os.environ.get("NORD_PAM_TEST_RECEIPT"):
        with Path(os.environ["NORD_PAM_TEST_RECEIPT"]).open("x") as result:
            milestone = (
                "dependency-reclamation" if reclaim_unused else
                "dependency-versions" if install_next else
                "dependency-reuse" if install_viewer else
                "dependency-delivery"
            )
            result.write(milestone + " verified\n")
    print("PASS  Protected installation, reboot and confined launch verified. Private disks discarded.")
