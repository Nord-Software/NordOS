"""Verify dependency reclamation through administrative interfaces."""

import json
import os
import subprocess

from dependency_guest import LIB, PUBLISHER
# Fixture identities must remain independent of the guest
# dispatcher's filename on the transfer medium.
APP = "probe-editor"
VIEWER = "probe-viewer"
NEXT = "probe-next"
ARCH = "x86_64"
from software_guest import STORE, require


def command(*args):
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        timeout=180,
    )
    return json.loads(result.stdout)


def candidates():
    result = command("/usr/bin/nord-thor-admin", "list-orphans")
    require(
        result["state"] == "reviewed"
        and result["scope"] == "system-store",
        "Invalid orphan discovery result",
    )
    return result["candidates"]


def fixture_candidates():
    return [
        row for row in candidates()
        if row["package"] == LIB
    ]


def verify_inventory(inventory, plan, expected):
    artifacts = {
        APP: plan["app"],
        VIEWER: plan["viewer"],
        NEXT: plan["next"],
        "1": plan["lib"],
        "2": plan["lib2"],
    }

    actual = {}

    for row in inventory.installed():
        manifest = row["manifest"]
        package = manifest["package"]

        if package == LIB:
            name = manifest["version"]
        elif package in (APP, VIEWER, NEXT):
            name = package
        else:
            continue

        require(
            name in artifacts and name not in actual,
            "Unexpected fixture identity",
        )
        require(
            manifest["architecture"] == ARCH
            and manifest["publisher"] == PUBLISHER
            and row["publisherKeySha256"] == plan["key"]
            and row["artifactSha256"] == artifacts[name],
            "Fixture identity changed",
        )

        is_library = package == LIB

        expected_manifest = {
            "formatVersion": 1,
            "package": package,
            "version": name if is_library else "1",
            "architecture": ARCH,
            "environment": "nordos",
            "publisher": PUBLISHER,
            "type": "library" if is_library else "application",
            "applications": [] if is_library else [package],
            "dependencies": (
                {} if is_library
                else {LIB: "2" if package == NEXT else "1"}
            ),
        }

        require(
            manifest == expected_manifest,
            "Unexpected fixture manifest",
        )

        actual[name] = row["artifactSha256"]

        require(
            (STORE / "objects" / artifacts[name]).is_dir()
            and not (STORE / "objects" / artifacts[name]).is_symlink(),
            "Missing committed object",
        )

    require(
        set(actual) == set(expected),
        "Unexpected fixture inventory",
    )


def remove(mg, user, app, artifact):
    result = command(
        "/usr/bin/heimdall",
        "remove-application",
        app,
        "1",
        "--user",
        user.pw_name,
    )

    require(
        result["state"] == "removed"
        and result["application"] == app
        and result["artifactSha256"] == artifact
        and result["preserveUserData"] is True
        and result["userUnprovisioned"] is True,
        "Unconfirmed application removal",
    )

    require(
        not mg.discover(user, app)
        and not mg.as_requester(
            user, "python3", "-IB", "-c",
            mg.POINTER_CHECK, app,
        ),
        "Removed application pointer remains",
    )


def exercise(mg, user, plan, inventory):
    require(os.geteuid() == 0, "Administrative authority required")
    require(os.isatty(0), "Interactive maintenance console required")

    verify_inventory(
        inventory, plan, {APP, VIEWER, NEXT, "1", "2"}
    )

    require(
        not fixture_candidates(),
        "Required library incorrectly eligible for reclamation",
    )

    print("Remove Editor: authorize with remove.", flush=True)
    remove(mg, user, APP, plan["app"])

    verify_inventory(
        inventory, plan, {VIEWER, NEXT, "1", "2"}
    )
    require(
        not fixture_candidates(),
        "Library v1 became eligible while Viewer still needs it",
    )

    print("PASS: Viewer still protects library v1.", flush=True)

    print("Remove Viewer: authorize with remove.", flush=True)
    remove(mg, user, VIEWER, plan["viewer"])

    verify_inventory(inventory, plan, {NEXT, "1", "2"})

    require(
        fixture_candidates() == [{
            "package": LIB,
            "version": "1",
            "architecture": ARCH,
            "publisher": PUBLISHER,
            "artifactSha256": plan["lib"],
            "publisherKeySha256": plan["key"],
        }],
        "Incorrect orphan candidates",
    )

    print("Reclaim library v1: authorize with reclaim.", flush=True)

    result = command(
        "/usr/bin/nord-thor-admin",
        "reclaim", LIB, "1",
    )

    require(
        result["state"] == "reclaimed"
        and result["scope"] == "system-store"
        and result["operation"] == "reclaim"
        and result["package"] == LIB
        and result["version"] == "1"
        and result["artifactSha256"] == plan["lib"],
        "Unconfirmed library reclamation",
    )

    verify_inventory(inventory, plan, {NEXT, "2"})

    require(
        not os.path.lexists(STORE / "objects" / plan["lib"])
        and not fixture_candidates(),
        "Reclaimed library remains in the store",
    )

    for pending in ("removal-pending", "reclamation-pending"):
        require(
            not os.path.lexists(STORE / pending),
            "Unfinished administrative transaction",
        )

    print(
        "PASS: Library v1 reclaimed; library v2 retained.",
        flush=True,
    )
