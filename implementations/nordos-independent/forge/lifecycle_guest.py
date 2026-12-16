"""Test payload for a disposable NordOS guest. Never installed by stage-authorization."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

APP = "nord-write"
VERSION = "0.4.1+gitfca461e13c22"
PUBLISHER = "nord-software"
ARCH = "x86_64"
ARTIFACT = "4486e713e61b332e27338340df93ce3cb2a76a70640bdff737f4ba70fa78c34b"
KEY = "f2b05c6050524d17dd2c4e311528200dbbbb41f35b366829b9e8c33b4fa12642"
FILENAME = f"{APP}-{VERSION}-{ARCH}.npkg"
BASE = Path("/ApplicationSpace/NordOS")
STORE = BASE / "System/Installation/Thor"
OBJECT = STORE / "objects" / ARTIFACT
BUNDLE = BASE / "Applications" / f"published-{APP}.app"
USER = "nordtest"
RETIRED = {"nord-diagnostics", "nord-consent-demo"}
SERVICE = "nord-lifecycle-review.service"


def require(value, message):
    if not value:
        raise RuntimeError(message)


def user_snapshot(home):
    # Read logical rows, including committed WAL changes, as the document owner.
    runtime = home / ".nord-runtime" / hashlib.sha256(APP.encode()).hexdigest()
    library = runtime / "share/nord-write/library.sqlite3"
    require(library.is_file(), "Save a draft in Nord Write before testing")
    db = sqlite3.connect(library.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT title, body FROM visible_drafts ORDER BY title, body").fetchall()
    finally:
        db.close()
    require(any(body for _, body in rows), "Expected at least one nonempty Nord Write draft")
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=True).encode()).hexdigest()

    pointers = []
    for folder in ("Applications", "Games"):
        for path in (home / folder).glob("*.nord"):
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size > 4096
                    or info.st_mode & 0o7111 or info.st_nlink != 1 or info.st_uid != os.getuid()):
                continue
            try:
                record = json.loads(path.read_bytes())
            except ValueError:
                continue
            if (isinstance(record, dict) and set(record) == {"format", "application"}
                    and type(record["format"]) is int and record["format"] == 1
                    and isinstance(record["application"], str)):
                pointers.append(record["application"])
    return {"digest": digest, "pointers": pointers}


def user(command):
    return json.loads(subprocess.check_output(
        ["su", "-s", "/bin/sh", USER, "-c", command], cwd="/", text=True, timeout=75,
    ))


def check_state(installed):
    from nord_thor.authentication import verify_package
    from nord_thor.inventory import PackageInventory
    from nord_thor.trust import load_system_policy
    from nord_user_api.publisher import verify_published

    require(not os.path.lexists(STORE / "removal-pending"), "Pending Thor removal")
    signed = load_system_policy().require(verify_package(
        OBJECT / "package.npkg", OBJECT / "package.npkg.sig", OBJECT / "publisher.pem",
        PUBLISHER, ARCH,
    ))
    manifest = signed["manifest"]
    require(signed["artifactSha256"] == ARTIFACT and signed["publisherKeySha256"] == KEY
            and manifest["package"] == APP and manifest["applications"] == [APP]
            and manifest["version"] == VERSION and manifest["publisher"] == PUBLISHER
            and manifest["architecture"] == ARCH, "Unexpected signed fixture")
    records = PackageInventory(STORE / "inventory.sqlite3").installed(APP)
    if installed:
        require(len(records) == 1 and all(records[0][field] == signed[field] for field in
                ("manifest", "artifactSha256", "publisherKeySha256")), "Wrong inventory record")
        require(verify_published(BUNDLE)["identity"]["id"] == APP, "Wrong publication")
    else:
        require(not records and not os.path.lexists(BUNDLE), "Application still installed")

    snapshot = user("python3 -IB /run/nord-lifecycle/lifecycle_guest.py snapshot")
    discovery = user("/usr/bin/nord-user-api discover")
    require(discovery["ok"] is True, "Discovery failed")
    require(snapshot["pointers"].count(APP) == int(installed), "Unexpected Nord Write pointers")
    visible = [a for a in discovery["result"] if a["id"] == APP]
    require(len(visible) == int(installed), "User API discovery mismatch")
    if installed:
        require(visible[0]["version"] == VERSION and visible[0]["status"] == "installed"
                and visible[0]["runtime_available"] is True, "Nord Write unavailable")
    return snapshot["digest"]


def stage_inbox():
    # Only in the temporary disk. Leave the actual publisher policy untouched.
    inbox = STORE / "Inbox"
    require(stat.S_ISDIR(inbox.lstat().st_mode) and inbox.stat().st_uid == 0,
            "No protected Thor Inbox")
    with tempfile.TemporaryDirectory(dir=inbox) as tmp:
        for source, target in (("package.npkg", FILENAME), ("package.npkg.sig", FILENAME + ".sig"),
                               ("publisher.pem", "publisher.pem")):
            copy = Path(tmp) / target
            shutil.copyfile(OBJECT / source, copy)
            copy.chmod(0o600)
            copy.replace(inbox / target)


def maintenance(phase):
    subprocess.run(["systemctl", "is-active", "--quiet", "rescue.target"], check=True)
    old = check_state(phase != "install")
    if phase == "remove":
        result = json.loads(subprocess.check_output(
            ["/usr/bin/heimdall", "remove-application", APP, VERSION, "--user", USER]))
        require(result["state"] == "removed" and result["preserveUserData"] is True
                and result["userUnprovisioned"] is True and result["artifactSha256"] == ARTIFACT
                and result["application"] == APP and result["scope"] == "system-store",
                "Unconfirmed removal or user cleanup")
        history = Path(result["history"])
        require(history.parent == STORE and history.name.startswith("removal-removed-")
                and history.is_dir(), "Missing removal history")
        require(check_state(False) == old, "Drafts changed during removal")
        stage_inbox()
        if "nord.lifecycle.gui=1" in Path("/proc/cmdline").read_text().split():
            with (Path("/etc/systemd/system") / SERVICE).open("x") as unit:
                unit.write(REVIEW_UNIT)
    elif phase == "install":
        result = json.loads(subprocess.check_output(
            ["/usr/bin/heimdall", "install-application", FILENAME, "--publisher", PUBLISHER]))
        require(result["state"] == "published" and result["application"] == APP
                and result["systemInstallationAuthorized"] is True
                and result["publicationConfirmed"] is True and result["userProvisioned"] is False,
                "Unconfirmed publication")
        result = user(f"/usr/bin/heimdall provision-application {APP}")
        require(result["application"] == APP and result["status"] == "provisioned",
                "User provisioning failed")
        require(check_state(True) == old, "Drafts changed during installation")
    return old


# Only requested on the graphical test boot, never enabled in any desktop.
REVIEW_UNIT = """[Unit]
Description=Nord Write protected installation test
After=seatd.service dbus.service
SuccessAction=poweroff
FailureAction=poweroff
[Service]
Type=oneshot
TimeoutStartSec=300
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
ExecStart=/bin/sh -ec 'mkdir -m 755 /run/nord-lifecycle && cd /run/nord-lifecycle && tar xf /dev/vdb && exec python3 -IB lifecycle_guest.py review'
"""


def review_installation(filename, publisher, app):
    """Request one installation through the real isolated session and reviewer."""
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,200}\.npkg", filename)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", publisher),
            "Invalid installation request")
    import grp
    account = pwd.getpwnam(USER)
    groups = os.getgrouplist(USER, account.pw_gid)
    for name in ("nord-app-request", "nord-admin"):
        require(grp.getgrnam(name).gr_gid in groups, f"Graphical test requires {USER} in {name}")
    queue = BASE / "System/Services/Heimdall/Requests"
    for path in queue.glob("*.json"):
        item = json.loads(path.read_bytes())
        require(item["uid"] != account.pw_uid or item["state"] not in ("pending", "processing"),
                "Another request is pending for this user")
    request = user(f"/usr/bin/heimdall request-installation {filename} --publisher {publisher}")
    identifier = request["request"]
    require(re.fullmatch("[0-9a-f]{32}", identifier) and request["uid"] == account.pw_uid
            and request["package"] == filename and request["publisher"] == publisher
            and request["state"] == "pending" and request["installationAuthorized"] is False,
            "Unexpected installation request")
    # The real session owns the private approval channel. Never automate PAM.
    process = subprocess.Popen(["python3", "-I", "/usr/libexec/nord-isolated-session.py",
                                "--desktop-user", USER, "--no-gallery", "--review-installations"],
                               stdin=subprocess.DEVNULL, cwd="/")
    try:
        while process.poll() is None:
            result = json.loads((queue / (identifier + ".json")).read_bytes())
            if result["state"] in ("pending", "processing"):
                time.sleep(0.25)
                continue
            require(result["state"] == "published" and result["application"] == app
                    and result["installationAuthorized"] is True and result["userProvisioned"] is True,
                    "Graphical installation not approved or provisioning failed")
            return
        raise RuntimeError("Protected session ended before the installation finished")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def review():
    before = check_state(False)
    review_installation(FILENAME, PUBLISHER, APP)
    require(check_state(True) == before, "Drafts changed during graphical installation")
    return before


def main(phase):
    require("nord.lifecycle=write" in Path("/proc/cmdline").read_text().split(), "Wrong guest boot")
    sys.path[:0] = [str(BASE / "System/Libraries" / name) for name in ("thor", "user-api", "kernel-api")]
    if phase == "snapshot":
        account = pwd.getpwnam(USER)
        require(account.pw_uid > 0 and os.getuid() == account.pw_uid, "Wrong snapshot user")
        snapshot = user_snapshot(Path(account.pw_dir))
        remaining = RETIRED.intersection(snapshot["pointers"])
        if remaining:
            from nord_user_api.api import UserAPI
            require(remaining.issubset(UserAPI().installed_applications()), "Stale demo pointer")
        print(json.dumps(snapshot))
        return
    require(os.getuid() == 0 and phase in ("remove", "install", "review", "verify"), "Wrong phase")
    digest = review() if phase == "review" else maintenance(phase)
    print(f"NORD-LIFECYCLE {phase} {digest}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
