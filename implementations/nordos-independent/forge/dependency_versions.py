"""Verify dependency version coexistence on disposable Forge disks."""
import hashlib
import json
import os
import stat

from dependency_guest import APPS, LIB, PUBLISHER, SONAME
from dependency_guest import check_sharing, digest
from software_guest import BASE, STORE, require

APP, VIEWER, NEXT = APPS


def validate_next(plan, request):
    expected = {
        "formatVersion": 1,
        "package": NEXT,
        "version": "1",
        "architecture": "x86_64",
        "publisher": PUBLISHER,
        "environment": "nordos",
        "type": "application",
        "dependencies": {LIB: "2"},
        "applications": [NEXT],
    }

    require(
        plan.get("installNext") is True
        and plan.get("installViewer") is True
        and request == {
            "manifest": expected,
            "admin": "depcheck",
            "artifact": plan["next"],
            "key": plan["key"],
            "publisher": PUBLISHER,
            "libraries": [plan["lib2"]],
            "volume": plan["volume"],
        }
        and type(request["manifest"]["formatVersion"]) is int,
        "Unexpected signed Next installation request",
    )


def library_paths(artifact):
    root = STORE / "objects" / artifact
    return (
        root / "package.npkg",
        root / "payload/lib" / SONAME,
    )


def file_state(path):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1,
        "Unexpected dependency object",
    )
    return [
        info.st_ino,
        info.st_mtime_ns,
        info.st_size,
        digest(path),
    ]


def retained_state(plan, inventory):
    rows = [
        row for row in inventory.installed()
        if row["artifactSha256"] not in (
            plan["next"], plan["lib2"]
        )
    ]

    rows.sort(key=lambda row: row["artifactSha256"])
    encoded = json.dumps(
        rows, sort_keys=True, separators=(",", ":")
    ).encode()

    files = [
        file_state(path)
        for path in library_paths(plan["lib"])
    ]

    require(
        files[0][-1] == plan["lib"],
        "Original library archive changed",
    )

    return {
        "run": plan["run"],
        "volume": plan["volume"],
        "inventory": hashlib.sha256(encoded).hexdigest(),
        "files": files,
    }


def remember(marker, boot_id, plan, inventory):
    require(
        not inventory.installed(NEXT)
        and len(inventory.installed(APP)) == 1
        and len(inventory.installed(VIEWER)) == 1
        and len(inventory.installed(LIB)) == 1,
        "Unexpected inventory before Next installation",
    )

    with marker.open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump({
            "boot": boot_id,
            "state": retained_state(plan, inventory),
        }, stream)


def verify_versions(mg, marker, boot_id, plan, inventory):
    from nord_thor.native_dependencies import RUNTIME
    from nord_thor.trust import load_system_policy

    request = plan["nextRequest"]
    validate_next(plan, request)

    info = marker.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_size <= 4096,
        "Unsafe version verification marker",
    )

    before = json.loads(marker.read_bytes())

    require(
        before["boot"] != boot_id
        and before["state"] == retained_state(plan, inventory),
        "Missing reboot or retained inventory changed",
    )

    libraries = inventory.installed(LIB)
    require(
        len(libraries) == 2
        and {
            row["manifest"]["version"]: row["artifactSha256"]
            for row in libraries
        } == {"1": plan["lib"], "2": plan["lib2"]},
        "Expected both exact library versions",
    )

    policy = load_system_policy()

    for row in libraries:
        policy.require_installed(row)
        policy.require_library_grant(row)
        require(
            row["publisherKeySha256"] == plan["key"],
            "Unexpected library publisher key",
        )

    inbox = STORE / "Inbox"
    name = NEXT + "-1-x86_64.npkg"

    require(
        not any(os.path.lexists(path) for path in (
            inbox / name,
            inbox / (name + ".sig"),
            inbox / "Libraries" / LIB,
        )),
        "Unexpected retained package media",
    )

    from dependency_reuse import validate_viewer

    viewer = plan["viewerRequest"]
    validate_viewer(plan, viewer)
    mg.application(dict(viewer, phase="verify-install"))
    mg.application(dict(request, phase="verify-install"))

    paths = {
        "1": [library_paths(plan["lib"])[1]],
        "2": [library_paths(plan["lib2"])[1]],
    }

    artifacts = {
        APP: plan["app"],
        VIEWER: plan["viewer"],
        NEXT: plan["next"],
    }

    for app, version in APPS.items():
        record, = inventory.installed(app)
        require(
            record["artifactSha256"] == artifacts[app]
            and record["publisherKeySha256"] == plan["key"],
            "Unexpected application identity",
        )

        policy.require_installed(record)

        folder = (
            BASE / "Applications"
            / ("published-" + app + ".app") / RUNTIME
        )

        lock = json.loads((folder / "lock.json").read_bytes())
        pin, = lock["libraries"]

        require(
            lock["application"] == app
            and lock["root"]["artifactSha256"] == artifacts[app]
            and pin["package"] == LIB
            and pin["version"] == version
            and pin["artifactSha256"] == (
                plan["lib"] if version == "1" else plan["lib2"]
            )
            and pin["publisherKeySha256"] == plan["key"],
            "Incorrect version-specific dependency lock",
        )

        paths[version].append(folder / "lib" / SONAME)

    require(
        digest(library_paths(plan["lib2"])[0]) == plan["lib2"]
        and digest(paths["1"][0]) != digest(paths["2"][0]),
        "Incorrect or indistinguishable library versions",
    )

    check_sharing(paths["1"])
    check_sharing(paths["2"])

    print(
        "PASS  Both library versions coexist with independent "
        "application locks and shared Btrfs extents.",
        flush=True,
    )
