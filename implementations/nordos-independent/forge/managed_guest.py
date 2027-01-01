"""One private boot of a managed development desktop. All credentials stay in NordOS."""
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import termios
import tempfile

SOURCE = Path("/run/nord-forge")
UNIT = Path("/etc/systemd/system/nord-forge-operation.service")
RESULT = UNIT.with_name(".nord-forge-result")
USER = "nordtest"  # Selected by desktop-session. Never derived from the package.
LAUNCHER = "/usr/libexec/nord-isolated-session.py"

if __name__ == "__main__":
    if os.getuid() != 0 or os.geteuid() != 0 or Path.cwd() != SOURCE:
        sys.exit("Expected the private Forge guest service")
    info = SOURCE.lstat()
    if info.st_uid or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        sys.exit("Unsafe Forge transfer directory")
    sys.path.insert(0, str(SOURCE))

from software_guest import BASE, STORE, inbox_files, require, standalone


def valid_admin(name):
    return (isinstance(name, str) and re.fullmatch("[a-z][a-z0-9_-]{0,30}", name) is not None
            and name not in (USER, "root", "nobody") and not name.startswith("nord-"))


def requester():
    user = pwd.getpwnam(USER)
    groups = os.getgrouplist(USER, user.pw_gid)
    request = grp.getgrnam("nord-app-request").gr_gid
    admin = grp.getgrnam("nord-admin").gr_gid
    require(user.pw_name == USER and user.pw_dir == f"/UserSpace/Home/{USER}"
            and min(user.pw_uid, user.pw_gid, request, admin) > 0
            and request in groups and admin not in groups, "Expected an unprivileged desktop requester")
    return user


def administrator(name):
    require(valid_admin(name), "Invalid administrator name")
    user = requester()
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        raise ValueError(f"Run forge configure-admin {name} first") from None
    group = grp.getgrnam("nord-admin").gr_gid
    require(account.pw_name == name and account.pw_uid not in (0, user.pw_uid)
            and pwd.getpwuid(account.pw_uid) == account and account.pw_gid == group
            and set(os.getgrouplist(name, group)) == {group}
            and account.pw_dir == "/nonexistent" and account.pw_shell == "/usr/sbin/nologin",
            "Expected an approval-only administrator")
    # Inspect only lock state. Never emit a shadow field, even on failure.
    with Path("/etc/shadow").open() as shadow:
        states = [bool(re.fullmatch(r"\$[^:]+\$[^:]+\$[^:]+", line.split(":")[1]))
                  for line in shadow if line.startswith(name + ":")]
    require(states == [True], "Administrator password is missing or locked")
    return account


def configure(name):
    requester()
    require(valid_admin(name) and sys.stdin.isatty(), "Expected a new administrator and a terminal")
    for lookup in (pwd.getpwnam, grp.getgrnam):
        try:
            lookup(name)
        except KeyError:
            continue
        raise ValueError("Refusing to change an existing user or group")
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    print(f"Grant installation approval rights to a new non-login account {name}.", flush=True)
    require(input(f"Type create {name} to continue: ") == f"create {name}", "Cancelled")
    # A primary group works even on the original BusyBox without addgroup USER GROUP.
    subprocess.run(["/usr/bin/busybox", "adduser", "-D", "-H", "-h", "/nonexistent",
                    "-s", "/usr/sbin/nologin", "-G", "nord-admin", name], check=True)
    subprocess.run(["/usr/bin/busybox", "passwd", name], check=True)
    administrator(name)


def as_requester(account, *argv, submit=False):
    groups = [grp.getgrnam("nord-app-request").gr_gid] if submit else []
    return json.loads(subprocess.check_output(
        argv, user=account.pw_uid, group=account.pw_gid, extra_groups=groups, cwd="/",
        env=dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=account.pw_dir, LANG="C",
                 USER=account.pw_name, LOGNAME=account.pw_name, XDG_RUNTIME_DIR=f"/run/user/{account.pw_uid}"),
        stdin=subprocess.DEVNULL, timeout=75))


def discover(account, app):
    report = as_requester(account, "/usr/bin/nord-user-api", "discover")
    require(report["ok"] is True, "User API discovery failed")
    return [item for item in report["result"] if item["id"] == app]


# Inspect untrusted User Space only as its owner. Do not follow a pointer or read documents as root.
POINTER_CHECK = r"""
import json, os, stat, sys
from pathlib import Path
home = Path.home()
matches = []
for category in ("Applications", "Games"):
    folder = home / category
    if folder.is_symlink():
        sys.exit("Unsafe pointer directory")
    for path in folder.glob("*.nord"):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            continue
        try:
            data = json.loads(path.read_bytes())
        except ValueError:
            continue
        if data == {"format": 1, "application": sys.argv[1]} and type(data["format"]) is int:
            if info.st_uid != os.getuid() or info.st_mode & 0o7133 or info.st_nlink != 1:
                sys.exit("Unsafe application pointer")
            matches.append(str(path))
print(json.dumps(matches))
"""


def review(user, admin, name, app, publisher, *, catalog_digest=None):
    queue = BASE / "System/Services/Heimdall/Requests"
    previous = set(queue.glob("*.json"))
    for path in previous:
        item = json.loads(path.read_bytes())
        require(item["uid"] != user.pw_uid or item["state"] not in ("pending", "processing"),
                "Another installation request is pending for the user")
    with inbox_files(STORE / "Inbox", SOURCE, name, reuse_matching=catalog_digest is not None):
        command = ["python3", "-IB", LAUNCHER, "--desktop-user", user.pw_name,
                   "--no-gallery"]
        if catalog_digest is not None:
            require(any(row["runtime_available"] and row["status"] == "installed"
                        for row in discover(user, "nord-software")), "Install native AppTorv first")
            command.extend(["--catalog-package", name, publisher, catalog_digest])
        else:
            request = as_requester(user, "/usr/bin/heimdall", "request-installation", name,
                                   "--publisher", publisher, submit=True)
            identifier = request["request"]
            require(re.fullmatch("[a-f0-9]{32}", identifier) and request["state"] == "pending"
                    and request["installationAuthorized"] is False and request["uid"] == user.pw_uid
                    and request["package"] == name and request["publisher"] == publisher,
                    "Unexpected request")
            command.extend(["--review-request", identifier])
        command.extend(["--installation-admin", admin.pw_name])
        print(f"Review {app} for {user.pw_name}. Authenticate as {admin.pw_name} in QEMU.", flush=True)
        subprocess.run(command, cwd="/", stdin=subprocess.DEVNULL, check=True, timeout=510)
        if catalog_digest is not None:
            created = set(queue.glob("*.json")) - previous
            require(len(created) == 1, "Expected a single new AppTorv request")
            identifier = created.pop().stem
            require(re.fullmatch("[a-f0-9]{32}", identifier), "Unexpected request identifier")
            request = dict(request=identifier, uid=user.pw_uid, package=name, publisher=publisher)
        record = json.loads((queue / (identifier + ".json")).read_bytes())
        require(all(record[k] == request[k] for k in ("request", "package", "publisher", "uid"))
                and record["reviewerUid"] == admin.pw_uid and record["application"] == app
                and record["state"] == "published" and record["installationAuthorized"] is True
                and record["userProvisioned"] is True, "Unconfirmed publication or provisioning")


def verify_install(user, inventory, signed, policy, bundle):
    from nord_thor.system_install import prepare_committed_bundle
    from nord_user_api.publisher import verify_published
    manifest = signed["manifest"]
    app, = manifest["applications"]
    rows = inventory.installed(manifest["package"])
    require(len(rows) == 1 and all(rows[0][key] == signed[key] for key in
            ("manifest", "artifactSha256", "publisherKeySha256")), "Unexpected Thor inventory")
    # Rebuild the publication receipt from the authenticated, installed object.
    # Reconstruct private libraries on the same filesystem as Thor's objects.
    with tempfile.TemporaryDirectory(dir=STORE if manifest["dependencies"] else SOURCE) as scratch:
        _, receipt = prepare_committed_bundle(rows[0], STORE / "objects", Path(scratch), policy, "x86_64")
        published = verify_published(bundle)
        require(published["identity"]["id"] == app and published["approved_sha256"] == receipt["sha256"],
                "Published application differs from the signed payload")
    visible = discover(user, app)
    require(len(visible) == 1 and visible[0]["status"] == "installed"
            and visible[0]["environment"] == "nordos" and visible[0]["runtime_available"] is True
            and visible[0]["version"] == manifest["version"], "Application is not discoverable")
    pointers = as_requester(user, "python3", "-IB", "-c", POINTER_CHECK, app)
    info = as_requester(user, "/usr/bin/nord-user-api", "info", app)
    require(info["ok"] is True and len(pointers) == 1 and pointers == [info["result"]["reference"]]
            and Path(pointers[0]).parent == Path(user.pw_dir) / "Applications",
            "Expected one User API pointer for the requester")


def candidate_policy(current, plan):
    """Plan the same single grant on both sides of the VM boundary."""
    from nord_thor.trust import plan_application_grant
    require(hashlib.sha256(current).hexdigest() == plan["policyBefore"],
            "Current publisher policy differs from the inspected SHA-256")
    manifest = plan["manifest"]
    app, = manifest["applications"]
    require(plan["publisher"] == manifest["publisher"], "Wrong publisher")
    return plan_application_grant(current, publisher=plan["publisher"], key=plan["key"],
                                  package=manifest["package"], application=app)


def replace_policy(original, proposed):
    """Publish only in the private, single-writer Forge guest."""
    from nord_thor.trust import SYSTEM_TRUST_PATH as path, read_policy_bytes
    require(os.geteuid() == 0, "Expected the private Forge guest service")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
            and not info.st_mode & 0o7133, "Unsafe publisher policy file")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".publisher-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(proposed)
            stream.flush()
            os.fchown(stream.fileno(), 0, info.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            os.fsync(stream.fileno())
        require(read_policy_bytes(path) == original, "Publisher policy changed before save")
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def enrollment(plan, signed, inventory):
    from nord_thor.trust import (SYSTEM_TRUST_PATH, load_system_policy,
                                 parse_policy, read_policy_bytes)
    phase = plan["phase"]
    require(phase in ("enroll", "verify-enroll") and plan["admin"] is None,
            "Unexpected publisher operation")
    rows = inventory.installed()
    current = read_policy_bytes(SYSTEM_TRUST_PATH)
    prior = parse_policy(current)
    for row in rows:
        prior.require_installed(row)
    if phase == "enroll":
        proposed = candidate_policy(current, plan)
        require(hashlib.sha256(proposed).hexdigest() == plan["policyAfter"],
                "Guest computed a different publisher policy")
        policy = parse_policy(proposed)
        policy.require(signed)
        for row in rows:
            policy.require_installed(row)
        replace_policy(current, proposed)
    require(hashlib.sha256(read_policy_bytes(SYSTEM_TRUST_PATH)).hexdigest() == plan["policyAfter"],
            "Saved policy differs from approved bytes")
    policy = load_system_policy()
    policy.require(signed)
    for row in rows:
        policy.require_installed(row)
    print(f"Verified grant and {len(rows)} existing inventory records.", flush=True)



def remove_previous(plan, inventory, signed, policy, user, bundle):
    """Remove only the explicitly selected authenticated artifact."""
    from nord_thor.authentication import verify_package

    manifest = signed["manifest"]
    package = manifest["package"]
    app, = manifest["applications"]
    old = plan["replace"]

    require(not manifest["dependencies"],
            "Replacement of dependent packages is not supported yet")
    if plan.get("testAppTorv") is True:
        require(old == signed["artifactSha256"] and app != "nord-software",
                "Expected an exact reinstall of a different app in the disposable copy")
        require((BASE / "System/Libraries/user-api/nord_user_api/software_catalog.py").is_file()
                and discover(user, "nord-software"), "The AppTorv trial requires a catalog-enabled desktop")
    else:
        require(old != signed["artifactSha256"],
                "Replacement artifact is already selected")

    rows = inventory.installed(package)
    require(len(rows) == 1 and rows[0]["artifactSha256"] == old,
            "Installed artifact differs from the replacement request")

    folder = STORE / "objects" / old
    previous = verify_package(
        folder / "package.npkg",
        folder / "package.npkg.sig",
        folder / "publisher.pem",
        plan["publisher"],
        "x86_64",
    )

    standalone(previous, old, plan["key"], plan["publisher"])
    policy.require(previous)

    require(previous["manifest"]["package"] == package
            and previous["manifest"]["applications"] == [app],
            "Replacement application identity differs")

    verify_install(user, inventory, previous, policy, bundle)

    version = previous["manifest"]["version"]

    print(
        f"Review removal of {app} {version}. "
        "User data will be preserved.",
        flush=True,
    )

    result = json.loads(subprocess.check_output(
        ["/usr/bin/heimdall", "remove-application",
         package, version, "--user", user.pw_name],
        text=True,
    ))

    require(result["state"] == "removed"
            and result["application"] == app
            and result["artifactSha256"] == old
            and result["preserveUserData"] is True
            and result["userUnprovisioned"] is True,
            "Incomplete protected removal")

    require(not inventory.installed(package)
            and not os.path.lexists(bundle)
            and not os.path.lexists(STORE / "removal-pending")
            and not discover(user, app)
            and not as_requester(
                user, "python3", "-IB", "-c", POINTER_CHECK, app
            ),
            "Previous application remains registered")


def deliver_offer(inbox, name):
    """Write only missing inputs on the private copy. Never rotate the shared inbox key."""
    from nord_thor.system_install import protected_input
    from nord_user_api.software_review import protected_store
    protected_store()
    package = inbox / name
    signature = inbox / (name + ".sig")
    present = os.path.lexists(package)
    require(present == os.path.lexists(signature) and
            (not present or os.path.lexists(inbox / "publisher.pem")),
            "Incomplete catalog delivery already in the Thor Inbox")
    for src, target in (("publisher.pem", inbox / "publisher.pem"),
                        ("package.npkg", package), ("package.npkg.sig", signature)):
        with (SOURCE / src).open("rb") as incoming:
            if os.path.lexists(target):
                with protected_input(target).open("rb") as current:
                    while data := incoming.read(1024 * 1024):
                        require(data == current.read(len(data)), "Conflicting catalog delivery")
                    require(not current.read(1), "Conflicting catalog delivery")
            else:
                with target.open("xb") as output:
                    os.fchmod(output.fileno(), 0o600)
                    shutil.copyfileobj(incoming, output)


def catalog(plan):
    from nord_thor.authentication import verify_package
    from nord_thor.trust import load_system_policy
    from nord_user_api.software_review import CATALOG_NAME, CatalogReview, read_catalog

    user = requester()
    admin = administrator(plan["admin"])
    require(any(row["runtime_available"] and row["status"] == "installed"
                for row in discover(user, "nord-software")), "Install native AppTorv first")
    require(not os.path.lexists(STORE / "removal-pending"), "Pending Thor removal")
    path = STORE / CATALOG_NAME
    identity = dict(formatVersion=1, user=user.pw_name, uid=user.pw_uid,
                    admin=admin.pw_name, adminUid=admin.pw_uid, key=plan["key"])
    entry = [plan["filename"], plan["publisher"], plan["artifact"]]
    if plan["phase"] == "catalog":
        signed = verify_package(SOURCE / "package.npkg", SOURCE / "package.npkg.sig",
                                SOURCE / "publisher.pem", plan["publisher"], "x86_64")
        name = standalone(signed, plan["artifact"], plan["key"], plan["publisher"])
        require(name == plan["filename"] and signed["manifest"] == plan["manifest"]
                and "nord-software" not in plan["manifest"]["applications"], "Invalid catalog application")
        load_system_policy().require(signed)
        offers = []
        if os.path.lexists(path):
            old = read_catalog(user)
            require(all(old[k] == v for k, v in identity.items()), "Catalog identities differ")
            offers = old["offers"]
        if entry not in offers:
            offers.append(entry)
        deliver_offer(STORE / "Inbox", name)
        # Only this private VM copy can see changes before verification and promotion.
        CatalogReview(offers, key=plan["key"])
        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            candidate = Path(tmp) / CATALOG_NAME
            with candidate.open("x") as output:
                os.fchmod(output.fileno(), 0o600)
                json.dump(dict(identity, offers=offers), output)
                output.flush()
                os.fsync(output.fileno())
            candidate.replace(path)
    else:
        require(plan["phase"] == "verify-catalog" and
                not any(p.suffix in (".npkg", ".sig", ".pem") for p in SOURCE.iterdir()),
                "Unexpected catalog verification media")
    saved = read_catalog(user)
    require(all(saved[k] == v for k, v in identity.items()) and entry in saved["offers"],
            "Saved catalog does not match the selected offer")
    verified = CatalogReview(saved["offers"], key=saved["key"])
    offer = verified.candidates[plan["artifact"]][2]
    require(offer["state"] in ("available", "published"), "Conflicting installed application")
    if offer["state"] == "published":
        require(any(row["status"] == "installed" and row["runtime_available"]
                    and row["version"] == offer["version"] and row["environment"] == "nordos"
                    for row in discover(user, offer["id"])), "Missing application registration")
    print(f"Verified catalog entry {offer['id']} ({offer['state']}).", flush=True)


def application(plan):
    from nord_thor.authentication import verify_package
    from nord_thor.inventory import PackageInventory
    from nord_thor.trust import load_system_policy
    dependent = "libraries" in plan
    if dependent:
        import managed_dependencies as transfer
        from appspace_guest import mounted
        from nord_thor.staging import validate_staging_root
        require(plan["phase"] in ("check", "install", "verify-install")
                and plan["manifest"]["dependencies"], "Unexpected dependency operation")
        mounted(BASE.parent, "vdc", plan["volume"])
        validate_staging_root(STORE)
        validate_staging_root(STORE / "Inbox")
        validate_staging_root(STORE / "Staging")
        if plan["phase"] == "verify-install":
            require(not any(path.suffix in (".npkg", ".sig", ".pem") for path in SOURCE.iterdir()),
                    "Unexpected package media on verification boot")
            from nord_thor.package import validate_manifest
            manifest = validate_manifest(plan["manifest"])
            require(manifest["type"] == "application" and len(manifest["applications"]) == 1
                    and manifest["publisher"] == plan["publisher"] and manifest["architecture"] == "x86_64",
                    "Unexpected application identity")
            app, = manifest["applications"]
            bundle = BASE / "Applications" / f"published-{app}.app"
            expected = dict(manifest=manifest, artifactSha256=plan["artifact"], publisherKeySha256=plan["key"])
            inventory = PackageInventory(STORE / "inventory.sqlite3")
            verify_install(requester(), inventory, expected, load_system_policy(), bundle)
            transfer.confirm(plan, inventory, bundle)
            return
    signed = verify_package(SOURCE / "package.npkg", SOURCE / "package.npkg.sig",
                            SOURCE / "publisher.pem", plan["publisher"], "x86_64")
    name = (transfer.application_name(signed, plan) if dependent else
            standalone(signed, plan["artifact"], plan["key"], plan["publisher"]))
    manifest = signed["manifest"]
    require(manifest == plan["manifest"], "Signed manifest changed")
    enrolling = plan["phase"] in ("enroll", "verify-enroll")
    if not enrolling:
        policy = load_system_policy()
        policy.require(signed)
    require(not os.path.lexists(STORE / "removal-pending"), "Pending Thor removal")
    user = requester()
    inventory = PackageInventory(STORE / "inventory.sqlite3")
    app, = manifest["applications"]
    bundle = BASE / "Applications" / f"published-{app}.app"
    if dependent and not os.path.lexists(inventory.path):
        inventory.initialize()
    if plan["phase"] == "replace-remove":
        require(re.fullmatch(r"[0-9a-f]{64}", plan["replace"]),
                "Invalid replacement digest")
        require(sys.stdin.isatty(),
                "Protected removal requires an interactive terminal")
        administrator(plan["admin"])
        remove_previous(plan, inventory, signed, policy, user, bundle)
        return

    if plan["phase"] != "verify-install":
        require(not inventory.installed(manifest["package"]) and not os.path.lexists(bundle)
                and not discover(user, app)
                and not as_requester(user, "python3", "-IB", "-c", POINTER_CHECK, app),
                "Package, publication or pointer already present. Refusing replacement.")
        if enrolling:
            enrollment(plan, signed, inventory)
            return
        if dependent:
            missing = transfer.resolve(SOURCE, STORE, plan, signed, policy, inventory)
        if plan["phase"] == "check":
            return
        require(plan["phase"] == "install", "Unexpected operation")
        admin = administrator(plan["admin"])
        catalog_digest = plan["artifact"] if plan.get("testAppTorv") else None
        if dependent:
            with transfer.inbox(STORE / "Inbox", missing):
                review(user, admin, name, app, plan["publisher"], catalog_digest=catalog_digest)
        else:
            review(user, admin, name, app, plan["publisher"], catalog_digest=catalog_digest)
    verify_install(user, inventory, signed, policy, bundle)
    if dependent:
        transfer.confirm(plan, inventory, bundle)


def main():
    plan = json.loads((SOURCE / "plan.json").read_bytes())
    phase = plan["phase"]
    boot = Path("/proc/cmdline").read_text().split()
    require(phase in ("check", "configure", "verify-configure", "install", "verify-install",
                      "enroll", "verify-enroll", "replace-remove", "catalog", "verify-catalog")
            and [arg for arg in boot if arg.startswith("nord.forge=")] == ["nord.forge=" + phase]
            and "systemd.mask=nord-development-desktop.service" in boot
            and (
                "systemd.unit=rescue.target" in boot
                if phase == "replace-remove"
                else "systemd.wants=" + UNIT.name in boot
            )
            and re.fullmatch("[a-f0-9]{64}", plan["nonce"]),
            "Wrong guest boot")
    if phase == "configure":
        configure(plan["admin"])
    elif phase == "verify-configure":
        administrator(plan["admin"])
    else:
        sys.path[:0] = [str(BASE / "System/Libraries" / name) for name in ("thor", "user-api", "kernel-api")]
        if phase in ("catalog", "verify-catalog"):
            catalog(plan)
        else:
            application(plan)
    with RESULT.open("x") as receipt:
        receipt.write(f"{phase} {plan['nonce']}\n")
    os.sync()


if __name__ == "__main__":
    main()
