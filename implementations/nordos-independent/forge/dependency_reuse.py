"""Evidence for the optional two-application trial. Only the ordinary installer may publish."""
import hashlib
import json
import os
import stat

from dependency_guest import APPS, LIB, PUBLISHER, SONAME, check_sharing, digest
from software_guest import BASE, STORE, require

APP, VIEWER, _ = APPS


def validate_viewer(plan, request):
    expected = {"formatVersion": 1, "package": VIEWER, "version": "1", "architecture": "x86_64",
                "publisher": PUBLISHER, "environment": "nordos", "type": "application",
                "dependencies": {LIB: "1"}, "applications": [VIEWER]}
    require(plan["installViewer"] is True and request == {
        "manifest": expected, "admin": "depcheck", "artifact": plan["viewer"],
        "key": plan["key"], "publisher": PUBLISHER, "libraries": [], "volume": plan["volume"],
    } and type(request["manifest"]["formatVersion"]) is int,
        "Expected only the signed viewer with the original key and no library media")


def stored_files(plan):
    root = STORE / "objects" / plan["lib"]
    return root / "package.npkg", root / "payload/lib" / SONAME


def inventory_state(plan, inventory):
    """Ignore read timestamps and mount device numbers, which can vary across boots."""
    rows = [row for row in inventory.installed() if row["manifest"]["package"] != VIEWER]
    index = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    files = []
    for path in stored_files(plan):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Unexpected retained object")
        files.append([info.st_ino, info.st_mtime_ns, info.st_size, digest(path)])
    require(files[0][-1] == plan["lib"], "Stored library archive differs from the signed input")
    return {"run": plan["run"], "volume": plan["volume"],
            "inventory": hashlib.sha256(index).hexdigest(), "files": files}


def remember(marker, boot_id, plan, inventory):
    require(not inventory.installed(VIEWER) and len(inventory.installed(LIB)) == 1,
            "Expected one library and no viewer before the second install")
    data = inventory_state(plan, inventory)
    with marker.open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump({"boot": boot_id, "state": data}, stream)
    print("PASS  Recorded Thor inventory and retained library before viewer installation.", flush=True)


def verify_pair(mg, marker, boot_id, plan, inventory):
    from nord_thor.native_dependencies import RUNTIME
    request = plan["viewerRequest"]
    validate_viewer(plan, request)
    info = marker.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 4096,
            "Unsafe reuse marker")
    before = json.loads(marker.read_bytes())
    require(before["boot"] != boot_id and before["state"] == inventory_state(plan, inventory),
            "Missing reboot or a previous package or stored library changed")
    require(len(inventory.installed(VIEWER)) == 1 and len(inventory.installed(LIB)) == 1,
            "Expected a single new viewer and one retained library")
    inbox = STORE / "Inbox"
    name = VIEWER + "-1-x86_64.npkg"
    require(not any(os.path.lexists(path) for path in
                    (inbox / name, inbox / (name + ".sig"), inbox / "Libraries" / LIB)),
            "Package inputs remained in the inbox")
    # The PAM guest has already reauthenticated the editor on this same boot.
    # Verify the viewer and its pointer from the committed objects without media.
    mg.application(dict(request, phase="verify-install"))
    paths = [stored_files(plan)[1]]
    for app, artifact in ((APP, plan["app"]), (VIEWER, plan["viewer"])):
        folder = BASE / "Applications" / ("published-" + app + ".app") / RUNTIME
        lock = json.loads((folder / "lock.json").read_bytes())
        pin, = lock["libraries"]
        require(lock["application"] == app and lock["root"]["artifactSha256"] == artifact
                and pin["package"] == LIB and pin["version"] == "1"
                and pin["artifactSha256"] == plan["lib"] and pin["publisherKeySha256"] == plan["key"],
                "Published dependency locks differ from the expected signed pair")
        paths.append(folder / "lib" / SONAME)
    check_sharing(paths)
    print("PASS  Only the viewer was added. The stored archive and library retained their inodes and bytes.",
          flush=True)
