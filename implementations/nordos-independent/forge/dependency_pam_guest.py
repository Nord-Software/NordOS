"""Protected trials on disposable guest disks only."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

SOURCE = Path("/run/nord-forge")
if __name__ == "__main__":
    if (os.geteuid() != 0 or os.getuid() != 0 or Path.cwd() != SOURCE
            or SOURCE.is_symlink() or SOURCE.stat().st_uid or SOURCE.stat().st_mode & 0o077):
        sys.exit("Expected private Forge guest service")
    sys.path.insert(0, str(SOURCE))

from dependency_guest import LIB, PUBLISHER, SONAME, digest, shared_extents
from software_guest import BASE, STORE, require

ADMIN = "depcheck"
APP = "probe-editor"
VIEWER = "probe-viewer"
NEXT = "probe-next"
ARCH = "x86_64"
FILENAME = APP + "-1-" + ARCH + ".npkg"
BUNDLE = BASE / "Applications" / ("published-" + APP + ".app")
PHASES = ("dependency-pam", "verify-dependency-pam")
REUSE_PHASE = "verify-dependency-reuse"
VERSIONS_PHASE = "verify-dependency-versions"
RECLAMATION_PHASE = "dependency-reclamation"
RECLAIMED_PHASE = "verify-dependency-reclamation"
MODULES = {}
for project, folder, names in (
    ("thor", "Libraries/thor/nord_thor", (
        "dependency_store", "native_dependencies", "publication", "protected_dependencies",
        "protected_authorization", "dependency_review", "graphical_consent", "installation",
        "system_install", "trust", "removal",
        "approval", "inventory_lookup", "removal_transaction",
        "system_removal", "reclamation", "reclamation_transaction",
        "system_reclamation")),
    ("user", "Libraries/user-api/nord_user_api", ("package_cli", "publisher")),
    ("heimdall", "Services/Heimdall", (
        "heimdall", "installation_requests", "request_review", "system_installation")),
):
    for stem in names:
        MODULES[stem + ".py"] = (project, BASE / "System" / folder / (stem + ".py"))
# The user API and Thor each have a different publication.py.
MODULES["user_publication.py"] = ("user", BASE / "System/Libraries/user-api/nord_user_api/publication.py")
TARGETS = {name: (path, 0o644) for name, (_, path) in MODULES.items()}
TARGETS.update({"nord-isolated-session.py": (Path("/usr/libexec/nord-isolated-session.py"), 0o755),
                "nord-wayland": (Path("/usr/bin/nord-wayland"), 0o755)})
PACKAGES = {"package.npkg", "package.npkg.sig", "publisher.pem", "lib1.npkg", "lib1.npkg.sig"}
MEDIA = set(TARGETS) | PACKAGES
HELPERS = {"managed_guest.py", "managed_dependencies.py", "pam_helpers.py", "dependency_guest.py", "software_guest.py",
           "appspace_guest.py", "plan.json"}


def validate_boot(plan, cmdline, files):
    phase = plan["phase"]
    extended = plan.get("installViewer", False)
    require(type(extended) is bool and (not extended or re.fullmatch("[a-f0-9]{64}", plan["viewer"])),
            "Unexpected viewer option")
    versions = plan.get("installNext", False)
    require(
        type(versions) is bool
        and (
            not versions or (
                extended
                and re.fullmatch("[a-f0-9]{64}", plan["next"])
                and re.fullmatch("[a-f0-9]{64}", plan["lib2"])
                and plan["lib"] != plan["lib2"]
            )
        ),
        "Unexpected version coexistence option",
    )
    phases = (*PHASES, REUSE_PHASE) if extended else PHASES
    if versions:
        phases = (*phases, VERSIONS_PHASE)
    reclamation = plan.get("reclaimUnused", False)
    require(
        type(reclamation) is bool
        and (not reclamation or versions),
        "Unexpected reclamation option",
    )
    if reclamation:
        phases = (*phases, RECLAMATION_PHASE, RECLAIMED_PHASE)

    maintenance = phase == RECLAMATION_PHASE

    require(phase in phases and [a for a in cmdline if a.startswith("nord.forge=")] == ["nord.forge=" + phase]
            and "systemd.mask=nord-development-desktop.service" in cmdline
            and (
                ("systemd.unit=rescue.target" in cmdline)
                == maintenance
            )
            and (
                ("systemd.wants=nord-forge-operation.service" in cmdline)
                == (not maintenance)
            )
            and re.fullmatch("[a-f0-9]{32}", plan["run"])
            and set(plan["runtime"]) == set(TARGETS)
            and all(re.fullmatch("[a-f0-9]{64}", value)
                    for value in [plan["nonce"], plan["key"], plan["app"], plan["lib"], *plan["runtime"].values()]),
            "Unexpected protected test boot")
    helpers = HELPERS | ({"dependency_reuse.py"} if extended else set())
    if versions:
        helpers = helpers | {"dependency_versions.py"}
    if reclamation:
        helpers = helpers | {"dependency_reclamation.py"}
    require(files == helpers | (MEDIA if phase == PHASES[0] else set()), "Unexpected test media")


def protected_path(path):
    for parent in reversed(path.parents):
        st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                f"Unsafe directory {parent}")
    if os.path.lexists(path):
        st = path.lstat()
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                and not st.st_mode & 0o6022, f"Unsafe runtime target {path}")


def runtime(plan, first):
    for name, (path, mode) in TARGETS.items():
        protected_path(path)
        if first:
            source = SOURCE / name
            require(digest(source) == plan["runtime"][name], "Unexpected runtime input " + name)
            with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                staged = Path(folder) / name
                shutil.copyfile(source, staged)
                staged.chmod(mode)
                os.replace(staged, path)
        require(digest(path) == plan["runtime"][name] and stat.S_IMODE(path.stat().st_mode) == mode,
                "Runtime verification failed for " + name)


def identity(record, plan, app):
    name = APP if app else LIB
    manifest = record["manifest"]
    require(record["artifactSha256"] == plan["app" if app else "lib"]
            and record["publisherKeySha256"] == plan["key"]
            and type(manifest["formatVersion"]) is int and manifest == {
                "formatVersion": 1, "package": name, "version": "1", "architecture": ARCH,
                "environment": "nordos", "publisher": PUBLISHER,
                "type": "application" if app else "library", "applications": [APP] if app else [],
                "dependencies": {LIB: "1"} if app else {},
            }, "Unexpected signed fixture " + name)


def fixture_policy(old, plan):
    from nord_thor.trust import MAX_POLICY_SIZE, parse_policy, plan_application_grant
    parse_policy(old)
    require(PUBLISHER not in json.loads(old)["publishers"], "Fixture publisher already registered")
    new = json.loads(plan_application_grant(old, publisher=PUBLISHER, key=plan["key"],
                                            package=APP, application=APP))
    new = json.loads(plan_application_grant(json.dumps(new).encode(), publisher=PUBLISHER, key=plan["key"],
                                            package=VIEWER, application=VIEWER))
    if plan.get("installNext"):
        new = json.loads(plan_application_grant(
            json.dumps(new).encode(),
            publisher=PUBLISHER,
            key=plan["key"],
            package=NEXT,
            application=NEXT,
        ))
    new["publishers"][PUBLISHER]["grants"].append(
        {"type": "library", "packages": [LIB], "keys": [plan["key"]], "applications": []})
    proposed = (json.dumps(new, indent=2, sort_keys=True) + "\n").encode()
    require(len(proposed) <= MAX_POLICY_SIZE, "Fixture grant exceeds policy limit")
    parse_policy(proposed)
    return proposed


def authenticate(plan, policy):
    from nord_thor.authentication import verify_package
    for app, filename in ((True, "package.npkg"), (False, "lib1.npkg")):
        signed = verify_package(SOURCE / filename, SOURCE / (filename + ".sig"),
                                SOURCE / "publisher.pem", PUBLISHER, ARCH)
        identity(signed, plan, app)
        policy.require(signed)
        if not app:
            policy.require_library_grant(signed)


def install(mg, user, admin, plan, inventory):
    from nord_thor.trust import SYSTEM_TRUST_PATH, parse_policy, read_policy_bytes
    require(not inventory.installed(APP) and not inventory.installed(LIB)
            and not os.path.lexists(BUNDLE) and not mg.discover(user, APP)
            and not mg.as_requester(user, "python3", "-IB", "-c", mg.POINTER_CHECK, APP),
            "Fixture already present. Refusing replacement.")
    old = read_policy_bytes(SYSTEM_TRUST_PATH)
    proposed = fixture_policy(old, plan)
    previous, candidate = parse_policy(old), parse_policy(proposed)
    for row in inventory.installed():
        previous.require_installed(row)
        candidate.require_installed(row)
    authenticate(plan, candidate)
    mg.replace_policy(old, proposed)
    request = dict(plan["request"], phase="install", volume=plan["volume"])
    require(request["admin"] == admin.pw_name == ADMIN and request["libraries"] == [plan["lib"]]
            and request["artifact"] == plan["app"] and request["key"] == plan["key"],
            "Unexpected Forge install request")
    mg.application(request)
    print("PASS  Heimdall confirmed separate administrator approval and user provisioning.", flush=True)


def verify(mg, user, plan, inventory):
    from nord_thor.native_dependencies import RUNTIME
    from nord_thor.trust import load_system_policy
    policy = load_system_policy()
    inbox = STORE / "Inbox"
    require(not any(os.path.lexists(path) for path in
                    (inbox / FILENAME, inbox / (FILENAME + ".sig"), inbox / "Libraries" / LIB)),
            "Fixture still available in Inbox")
    app, = inventory.installed(APP)
    libraries = inventory.installed(LIB)
    if plan["phase"] == VERSIONS_PHASE:
        require(
            len(libraries) == 2,
            "Expected two installed library versions",
        )
        lib, = [
            row for row in libraries
            if row["manifest"]["version"] == "1"
        ]
    else:
        lib, = libraries
    for record, is_app in ((app, True), (lib, False)):
        identity(record, plan, is_app)
        policy.require_installed(record)
    policy.require_library_grant(lib)
    if plan["phase"] in (PHASES[1], REUSE_PHASE, VERSIONS_PHASE):
        mg.application(dict(plan["request"], phase="verify-install", volume=plan["volume"]))
    lock = json.loads((BUNDLE / RUNTIME / "lock.json").read_bytes())
    pin, = lock["libraries"]
    require(lock["application"] == APP and lock["root"]["artifactSha256"] == plan["app"]
            and pin["package"] == LIB and pin["version"] == "1"
            and pin["artifactSha256"] == plan["lib"] and pin["publisherKeySha256"] == plan["key"],
            "Incorrect dependency lock")
    stored = STORE / "objects" / plan["lib"] / "payload/lib" / SONAME
    private = BUNDLE / RUNTIME / "lib" / SONAME
    a, b = stored.stat(), private.stat()
    require(a.st_dev == b.st_dev and a.st_ino != b.st_ino and a.st_nlink == b.st_nlink == 1
            and digest(stored) == digest(private) and shared_extents(stored) & shared_extents(private),
            "Expected separate files with shared Btrfs extents")
    print("PASS  Signed objects, publication, pointer, dependency lock and shared extents verified.", flush=True)


def probe(user, mode):
    # Read one trusted helper as root. Only its bytes go to the unprivileged
    # Python interpreter. It never has to enumerate a directory under /run.
    require(mode in ("preflight", "after-reboot", "pair", "versions", "reclaimed") and min(user.pw_uid, user.pw_gid) > 0,
            "Expected an unprivileged requester")
    source = SOURCE / "dependency_guest.py"
    require(not source.is_symlink() and source.is_file(), "Missing probe helper")
    result = subprocess.run(
        [sys.executable, "-IBu", "-", "pam-probe", mode, BASE, APP],
        input=source.read_bytes(), stdout=subprocess.PIPE, cwd="/", check=True, timeout=120,
        user=user.pw_uid, group=user.pw_gid, extra_groups=[],
        env=dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=user.pw_dir, LANG="C",
                 USER=user.pw_name, LOGNAME=user.pw_name))
    lines = result.stdout.splitlines()
    label = APP
    if mode == "pair":
        label = APP + " " + VIEWER
    elif mode == "versions":
        label = APP + " " + VIEWER + " " + NEXT
    elif mode == "reclaimed":
        label = NEXT
    require(lines and lines[-1] == f"NORD-PAM-PROBE {mode} {label}".encode(),
            "Missing unprivileged probe confirmation")
    if mode == "reclaimed":
        print(
            "PASS  Removed applications are undiscoverable; "
            "user data preserved; surviving application loaded v2.",
            flush=True,
        )
    elif mode == "versions":
        print(
            "PASS  All three apps loaded their pinned "
            "library versions after reboot.",
            flush=True,
        )
    elif mode == "pair":
        print("PASS  Both apps loaded private v1 in /app after reboot with separate data directories.", flush=True)
    elif mode == "preflight":
        print("PASS  Requester loaded the probe and native launch modules.", flush=True)
    else:
        print(f"PASS  after-reboot {APP} loaded private v1 in /app", flush=True)



def require_previous_boot(marker, boot_id):
    info = marker.lstat()

    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_size == 36,
        "Unsafe reclamation boot marker",
    )

    previous = marker.read_text()

    pattern = (
        r"[a-f0-9]{8}-[a-f0-9]{4}-"
        r"[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"
    )

    require(
        re.fullmatch(pattern, previous)
        and re.fullmatch(pattern, boot_id)
        and previous != boot_id,
        "Expected a distinct previous kernel boot",
    )


def main():
    import pam_helpers as mg
    from appspace_guest import mounted
    plan = json.loads((SOURCE / "plan.json").read_bytes())
    validate_boot(plan, Path("/proc/cmdline").read_text().split(), {p.name for p in SOURCE.iterdir()})
    mounted(Path("/ApplicationSpace"), "vdc", plan["volume"])
    first = plan["phase"] == PHASES[0]
    user, admin = mg.requester(), mg.administrator(ADMIN)
    os.umask(0o022)
    runtime(plan, first)
    sys.path[:0] = [str(BASE / "System/Libraries" / name) for name in ("thor", "user-api", "kernel-api")]
    from nord_thor.inventory import PackageInventory
    from nord_thor.staging import validate_staging_root
    validate_staging_root(STORE)
    for pending in ("removal-pending", "reclamation-pending"):
        require(
            not os.path.lexists(STORE / pending),
            "Pending Thor transaction: " + pending,
        )
    inventory = PackageInventory(STORE / "inventory.sqlite3")
    marker = STORE / (".forge-pam-" + plan["run"])
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if plan["phase"] == RECLAMATION_PHASE:
        from dependency_reclamation import exercise
        from nord_thor.system_removal import require_maintenance

        require_maintenance()
        require(os.isatty(0), "Expected maintenance console")
        require_previous_boot(marker, boot_id)

        exercise(mg, user, plan, inventory)

        marker.unlink()
        with marker.open("x") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(boot_id)

        with mg.RESULT.open("x") as output:
            output.write(f"{plan['phase']} {plan['nonce']}\n")

        os.sync()
        return

    if plan["phase"] == RECLAIMED_PHASE:
        from dependency_reclamation import verify_inventory

        require_previous_boot(marker, boot_id)

        verify_inventory(inventory, plan, {NEXT, "2"})
        from dependency_reclamation import (
            verify_removed_payloads, verify_surviving_sharing,
        )
        verify_removed_payloads(plan)
        verify_surviving_sharing(plan)

        require(
            not os.path.lexists(STORE / "objects" / plan["lib"]),
            "Reclaimed library returned after reboot",
        )

        mg.application(dict(
            plan["nextRequest"],
            phase="verify-install",
            volume=plan["volume"],
        ))

        probe(user, "reclaimed")
        marker.unlink()

        with mg.RESULT.open("x") as output:
            output.write(f"{plan['phase']} {plan['nonce']}\n")

        os.sync()
        return

    if first:
        if not os.path.lexists(inventory.path):
            inventory.initialize()
        probe(user, "preflight")
        install(mg, user, admin, plan, inventory)
        with marker.open("x") as output:
            output.write(boot_id)
    elif plan["phase"] == PHASES[1]:
        require(marker.read_text() != boot_id, "Expected a new kernel boot")
        marker.unlink()
    verify(mg, user, plan, inventory)
    if plan["phase"] == PHASES[1]:
        probe(user, "after-reboot")
        if plan.get("installViewer"):
            from dependency_reuse import remember
            remember(marker, boot_id, plan, inventory)
    elif plan["phase"] == REUSE_PHASE:
        from dependency_reuse import verify_pair
        verify_pair(mg, marker, boot_id, plan, inventory)
        probe(user, "pair")
        marker.unlink()
        if plan.get("installNext"):
            from dependency_versions import remember
            remember(marker, boot_id, plan, inventory)
    elif plan["phase"] == VERSIONS_PHASE:
        from dependency_versions import verify_versions
        verify_versions(mg, marker, boot_id, plan, inventory)
        probe(user, "versions")
        marker.unlink()
        if plan.get("reclaimUnused"):
            with marker.open("x") as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(boot_id)
    with mg.RESULT.open("x") as output:
        output.write(f"{plan['phase']} {plan['nonce']}\n")
    os.sync()


if __name__ == "__main__":
    main()
