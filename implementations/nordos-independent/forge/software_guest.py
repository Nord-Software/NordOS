"""Check Nord Software inside a disposable Forge VM. No trust-policy edits."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

BASE = Path("/ApplicationSpace/NordOS")
STORE = BASE / "System/Installation/Thor"
APP = "nord-software"
BUNDLE = BASE / "Applications" / f"published-{APP}.app"


def require(value, message):
    if not value:
        raise ValueError(message)


def validate(record, digest, key):
    """Pin both identities independently of the transfer directory's contents."""
    filename = standalone(record, digest, key, APP)
    manifest = record["manifest"]
    require(manifest["package"] == APP and manifest["applications"] == [APP],
            "Expected Nord Software")
    return filename


def standalone(record, digest, key, publisher):
    """Validate the same standalone native package profile on both sides of the VM."""
    manifest = record["manifest"]
    version = manifest["version"]
    package = manifest["package"]
    apps = manifest["applications"]
    require(isinstance(apps, list) and len(apps) == 1
            and all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name)
                    for name in (publisher, package, apps[0]))
            and isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}", version)
            and len(f"{package}-{version}-x86_64") <= 201
            and type(manifest["formatVersion"]) is int
            and manifest == {
                "formatVersion": 1, "package": package, "version": version, "publisher": publisher,
                "type": "application", "architecture": "x86_64", "environment": "nordos",
                "dependencies": {}, "applications": apps,
            }, "Expected one standalone native x86_64 application")
    require(record["integrityVerified"] is True and record["authenticated"] is True
            and record["installationAuthorized"] is False
            and record["signatureAlgorithm"] == "Ed25519"
            and record["artifactSha256"] == digest and record["publisherKeySha256"] == key,
            "Application package or key does not match the requested SHA-256")
    return f"{package}-{version}-x86_64.npkg"


def authenticate(folder, digest, key):
    from nord_thor.authentication import verify_package
    from nord_thor.trust import load_system_policy
    signed = verify_package(folder / "package.npkg", folder / "package.npkg.sig",
                            folder / "publisher.pem", APP, "x86_64")
    filename = validate(signed, digest, key)
    load_system_policy().require(signed)
    return signed, filename


def check_installed(records, digest, key):
    from nord_user_api.publisher import verify_published
    require(len(records) == 1 and records[0]["artifactSha256"] == digest,
            "Installed version differs from the selected artifact")
    signed, _ = authenticate(STORE / "objects" / digest, digest, key)
    require(all(records[0][field] == signed[field]
                for field in ("manifest", "artifactSha256", "publisherKeySha256")),
            "Thor inventory does not match the authenticated package")
    require(verify_published(BUNDLE)["identity"]["id"] == APP, "Incorrect publication")
    return signed["manifest"]["version"]


def check_discovery(version):
    from lifecycle_guest import user
    report = user("/usr/bin/nord-user-api discover")
    require(report["ok"] is True, "User API discovery failed")
    apps = [item for item in report["result"] if item["id"] == APP]
    if version is None:
        require(not apps, "Stale Nord Software registration")
        return
    require(len(apps) == 1 and apps[0]["version"] == version
            and apps[0]["status"] == "installed" and apps[0]["environment"] == "nordos"
            and apps[0]["runtime_available"] is True, "User API did not resolve the installed app")


@contextmanager
def inbox_files(inbox, source, name, *, reuse_matching=False):
    """Stage private inputs, or reuse a complete verified set for a catalog trial."""
    info = inbox.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Missing or unsafe Thor Inbox")
    inputs = (("package.npkg", name), ("package.npkg.sig", name + ".sig"),
              ("publisher.pem", "publisher.pem"))
    if reuse_matching and any(os.path.lexists(inbox / dst) for _, dst in inputs[:2]):
        from nord_thor.system_install import protected_input

        # Removing an installed app can leave its original delivery in the Inbox.
        # Compare against the authenticated transfer without replacing or adopting
        # any existing file for cleanup. The launcher revalidates the offer.
        for src, dst in inputs:
            target = inbox / dst
            require(os.path.lexists(target), f"Incomplete Thor Inbox delivery: missing {dst}")
            conflict = f"Conflicting Thor Inbox input: {dst}"
            with protected_input(target).open("rb") as existing, (source / src).open("rb") as verified:
                while block := verified.read(1024 * 1024):
                    require(existing.read(len(block)) == block, conflict)
                require(not existing.read(1), conflict)
        yield
        return

    with tempfile.TemporaryDirectory(dir=inbox) as tmp, ExitStack() as restore:
        for src, dst in inputs:
            target = inbox / dst
            if os.path.lexists(target):
                require(dst == "publisher.pem" and stat.S_ISREG(target.lstat().st_mode),
                        f"Refusing to overwrite {target}")
                backup = Path(tmp) / "previous.pem"
                target.rename(backup)
                restore.callback(backup.replace, target)
            staged = Path(tmp) / dst
            shutil.copyfile(source / src, staged)
            staged.chmod(0o600)
            staged.replace(target)
            restore.callback(target.unlink, missing_ok=True)
        yield


def check_absent(inventory):
    require(not inventory.installed(APP) and not os.path.lexists(BUNDLE),
            "Previous application still present. Replacement requires its exact --replace-sha256")
    require(not os.path.lexists(STORE / "removal-pending"), "Unfinished Thor removal")
    check_discovery(None)


def remove(inventory, old, key):
    from lifecycle_guest import USER
    records = inventory.installed(APP)
    require(old and len(records) == 1 and old == records[0]["artifactSha256"],
            "Expected exactly one installed package matching --replace-sha256")
    subprocess.run(["systemctl", "is-active", "--quiet", "rescue.target"], check=True)
    version = check_installed(records, old, key)
    print(f"Disposable copy only. Review removal of {APP} {version} in the terminal.", flush=True)
    result = json.loads(subprocess.check_output(
        ["/usr/bin/heimdall", "remove-application", APP, version, "--user", USER]))
    require(result["state"] == "removed" and result["application"] == APP
            and result["artifactSha256"] == old and result["preserveUserData"] is True
            and result["userUnprovisioned"] is True, "Incomplete removal")
    check_absent(inventory)


def review(inventory, source, name):
    from lifecycle_guest import review_installation
    check_absent(inventory)
    with inbox_files(STORE / "Inbox", source, name):
        print("Review Install and Publish inside QEMU.", flush=True)
        review_installation(name, APP, APP)


def provision_test_admin():
    """Provision the existing test account inside the disposable rescue VM."""
    import grp
    import pwd
    from lifecycle_guest import USER

    require(os.getuid() == 0, "Provisioning requires root")
    subprocess.run(
        ["systemctl", "is-active", "--quiet", "rescue.target"],
        check=True,
    )

    require(USER == "nordtest", "Unexpected test account")
    account = pwd.getpwnam(USER)
    require(account.pw_uid != 0, "Expected an unprivileged test account")
    require(account.pw_dir.startswith("/UserSpace/Home/"),
            "Unexpected test account home")

    busybox = "/usr/bin/busybox"
    for name in ("nord-app-request", "nord-admin"):
        group = grp.getgrnam(name)
        if group.gr_gid not in os.getgrouplist(USER, account.pw_gid):
            subprocess.run(
                [busybox, "addgroup", USER, name],
                check=True,
            )

    groups = os.getgrouplist(USER, account.pw_gid)
    for name in ("nord-app-request", "nord-admin"):
        require(grp.getgrnam(name).gr_gid in groups,
                f"Failed to provision {name}")

    print("PASS: Disposable test administrator groups provisioned",
          flush=True)


def main():
    cmdline = Path("/proc/cmdline").read_text().split()
    phases = [phase for phase in ("provision", "remove", "review", "verify") if f"nord.software={phase}" in cmdline]
    require(os.getuid() == 0 and len(phases) == 1
            and "systemd.mask=nord-development-desktop.service" in cmdline, "Wrong guest boot")
    phase = phases[0]
    require(("systemd.unit=rescue.target" in cmdline) == (phase in ("provision", "remove")), "Wrong boot target")
    source = Path("/run/nord-software-test")
    require(Path.cwd() == source and source.stat().st_uid == 0 and not source.stat().st_mode & 0o077,
            "Expected private test transfer")
    sys.path[:0] = [str(source)] + [
        str(BASE / "System/Libraries" / name) for name in ("thor", "user-api", "kernel-api")]
    from nord_thor.inventory import PackageInventory
    from lifecycle_guest import USER
    pins = json.loads((source / "expected.json").read_bytes())
    digest, key = pins["artifact"], pins["key"]
    _, name = authenticate(source, digest, key)
    require(not os.path.lexists(STORE / "removal-pending"), "Unfinished Thor removal")
    require(os.access(BASE / "System/Libraries/user-api/bin/nord-user-permission", os.X_OK),
            "Forge did not stage the permission prompt")
    if phase == "provision":
        provision_test_admin()
        subprocess.run(
            ["/usr/bin/busybox", "passwd", USER],
            check=True,
        )
        print(f"NORD-SOFTWARE provision {digest}", flush=True)
        return

    inventory = PackageInventory(STORE / "inventory.sqlite3")
    if phase == "remove":
        remove(inventory, pins["replace"], key)
        print(f"NORD-SOFTWARE remove {pins['replace']}", flush=True)
        return
    if phase == "review":
        review(inventory, source, name)
    version = check_installed(inventory.installed(APP), digest, key)
    check_discovery(version)
    print(f"NORD-SOFTWARE {phase} {digest}", flush=True)
    if phase == "verify":
        os.execlp("python3", "python3", "-I", "/usr/libexec/nord-isolated-session.py",
                  "--desktop-user", USER, "--exit-with-shell", "--launch-application", APP)


if __name__ == "__main__":
    main()
