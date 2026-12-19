"""Disposable guest only. Test public Thor entry points on a private desktop copy."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from dependency_guest import (
    APPS, LIB, PUBLISHER, ROOT, SONAME, SOURCE, USER_ROOT, check_sharing, digest, launch, require,
)

EDITOR, VIEWER, NEXT = APPS


def fixture_provider(plan, app, *, remove_digest=None):
    """Only authorize the generated signed fixture and its exact operation sequence."""
    from nord_thor.approval import decision_response
    hashes = plan["artifacts"]
    lib = hashes["lib" + APPS[app]]
    action = "reuse" if app == VIEWER else "install"
    expected = [(LIB, lib, action), (app, hashes[app], "install")]
    stages = ["remove"] if remove_digest is not None else ["install", "publish"]
    approved = None

    def provider(challenge):
        nonlocal approved
        review = challenge["review"]
        operation = challenge["operation"]
        ok = False
        if stages and operation == stages[0]:
            if operation == "install":
                packages = review["plan"]["packages"]
                actual = [(p["package"], p["artifactSha256"], p["action"]) for p in packages]
                ok = (actual == expected and review["publisherPolicyVerified"] is True
                      and review["transactionRevalidated"] is True
                      and all(p["publisher"] == PUBLISHER for p in packages))
                if ok:
                    approved = review["receiptSha256"]
            elif (review["application"] == app and review["artifactSha256"] == hashes[app]
                  and review["publisher"] == PUBLISHER and review["version"] == "1"):
                if operation == "publish":
                    env = review["dependencyEnvironment"]
                    pin, = env["libraries"]
                    ok = (approved is not None and env["receiptSha256"] == approved
                          and pin["artifactSha256"] == lib and pin["publisherKeySha256"] == plan["key"]
                          and pin["version"] == APPS[app] and pin["package"] == LIB)
                elif operation == "remove":
                    ok = (review["approvedPublicationSha256"] == remove_digest
                          and review["preserveUserData"] is True
                          and review["publisherKeySha256"] == plan["key"])
        if ok:
            stages.pop(0)
        return decision_response(challenge, ok)

    return provider, stages


def install(plan, admin):
    inbox = admin.INBOX
    shutil.copyfile(SOURCE / "public.pem", inbox / "publisher.pem")
    for app, version in APPS.items():
        package = inbox / (app + ".npkg")
        lib = inbox / "Libraries" / LIB / version / "x86_64.npkg"
        artifacts = [(app, package)]
        if app != VIEWER:
            artifacts.append(("lib" + version, lib))
        else:
            require(not lib.exists(), "Retained library must have no inbox copy")
        for tag, target in artifacts:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            for parent in target.parents:
                if parent == inbox:
                    break
                parent.chmod(0o700)
            require(digest(SOURCE / (tag + ".npkg")) == plan["artifacts"][tag], "Unexpected archive")
            for suffix in ("", ".sig"):
                shutil.copyfile(SOURCE / (tag + ".npkg" + suffix), Path(str(target) + suffix))

        provider, stages = fixture_provider(plan, app)
        result = admin.install_system_application(package.name, PUBLISHER, approval_provider=provider)
        require(result["state"] == "published" and not stages and result["application"] == app
                and result["systemInstallationAuthorized"] is True
                and result["publicationConfirmed"] is True and result["userProvisioned"] is False,
                f"Protected installation failed for {app}: {result}")
        for _, target in artifacts:
            target.unlink()
            Path(str(target) + ".sig").unlink()
        require(not any(admin.STAGING.iterdir()), "Unexpected duplicate staging archives")
        verb = "reused" if app == VIEWER else "installed"
        print(f"PASS  Protected Thor {verb} v{version} for {app}", flush=True)
    (inbox / "publisher.pem").unlink()


def user_check(plan, home):
    """A separate unprivileged process owns the home, pointers and application data."""
    from nord_user_api.api import UserAPI
    from nord_user_api.runtime import application_data
    require(os.getuid() == os.geteuid() != 0 and home == USER_ROOT / (".forge-deps-" + plan["run"]),
            "Unexpected requester")
    api = UserAPI(home=home, application_space=ROOT)
    first = plan["phase"] == "deps-install"
    expected = set(APPS)
    if first:
        for app in APPS:
            api.request({"version": 1, "operation": "applications.provision", "application": app})
    else:
        api.request({"version": 1, "operation": "applications.unprovision", "application": EDITOR})
        expected.remove(EDITOR)
        require((application_data(home, EDITOR) / "observed").read_text() == APPS[EDITOR],
                "Removal did not preserve application data")
    require(set(api.applications()) == expected, "Incorrect User API discovery after operation")
    pointers = set((home / "Applications").glob("*.nord"))
    require(len(pointers) == len(expected), "Unexpected or stale application pointer")
    for app in sorted(expected):
        pointer = Path(api.information(app)["reference"])
        require(pointer in pointers and not pointer.is_symlink() and not pointer.stat().st_mode & 0o111
                and json.loads(pointer.read_bytes()) == {"format": 1, "application": app},
                "Invalid application pointer")
        launch(api, app, plan["phase"])
    if not first:
        print("PASS  Editor data retained. Viewer and Next still load their own versions.", flush=True)


def run(plan, lab, home, user):
    from nord_thor import system_install as admin, trust
    from nord_thor.installation import verify_object
    from nord_thor.inventory import PackageInventory
    from nord_thor.native_dependencies import RUNTIME
    from nord_user_api.package_cli import APPLICATIONS
    from nord_user_api.publisher import verify_published

    require(os.geteuid() == 0 and plan["protected"] is True and lab.parent == ROOT
            and lab.name == ".forge-deps-" + plan["run"] and lab.lstat().st_uid == 0
            and not lab.is_symlink() and not lab.stat().st_mode & 0o022
            and lab.stat().st_dev == APPLICATIONS.stat().st_dev != home.stat().st_dev,
            "Invalid private guest layout")
    # Redirect only Thor's inbox, inventory and trust file for this process.
    # Keep system ownership checks and the real cloned Application Space catalog.
    os.umask(0o022)
    store = lab / "Thor"
    admin.SYSTEM_STORE = store
    admin.INBOX, admin.STAGING = store / "Inbox", store / "Staging"
    trust.SYSTEM_TRUST_PATH = lab / "probe-policy.json"
    first = plan["phase"] == "deps-install"
    if first:
        for directory in (store, admin.INBOX, admin.STAGING):
            directory.mkdir(mode=0o700)
        with trust.SYSTEM_TRUST_PATH.open("x") as stream:
            json.dump({"formatVersion": 2, "publishers": {PUBLISHER: {"grants": [
                {"type": "application", "keys": [plan["key"]], "packages": list(APPS),
                 "applications": list(APPS)},
                {"type": "library", "keys": [plan["key"]], "packages": [LIB], "applications": []},
            ]}}}, stream)
        install(plan, admin)

    policy = trust.load_system_policy()
    inventory = PackageInventory(store / "inventory.sqlite3")
    hashes = plan["artifacts"]
    records = inventory.installed()
    require(len(records) == 5 and {r["artifactSha256"] for r in records} == set(hashes.values())
            and not any(admin.STAGING.iterdir()) and not any(admin.INBOX.rglob("*.npkg")),
            "Expected five committed objects and no remaining package media")
    with tempfile.TemporaryDirectory(dir=store) as temp:
        for record in records:
            require(record["publisherKeySha256"] == plan["key"], "Unexpected signer")
            verify_object(store / "objects" / record["artifactSha256"], record, policy, "x86_64", Path(temp))
    paths, approvals = {}, {}
    for app, version in APPS.items():
        bundle = APPLICATIONS / ("published-" + app + ".app")
        receipt = verify_published(bundle)
        approvals[app] = receipt["approved_sha256"]
        data = json.loads((bundle / RUNTIME / "lock.json").read_bytes())
        pin, = data["libraries"]
        require(data["root"]["artifactSha256"] == hashes[app]
                and pin["artifactSha256"] == hashes["lib" + version] and pin["version"] == version,
                "Wrong package pinned in published bundle")
        paths[app] = bundle / RUNTIME / "lib" / SONAME
    source = store / "objects" / hashes["lib1"] / "payload/lib" / SONAME
    check_sharing([source, paths[EDITOR], paths[VIEWER]])
    if not first:
        from nord_thor import system_removal
        require(system_removal.SYSTEM_STORE == store, "Wrong removal store")
        provider, stages = fixture_provider(plan, EDITOR, remove_digest=approvals[EDITOR])
        result = system_removal.remove_system_application(EDITOR, "1", "x86_64", approval_provider=provider)
        require(result["state"] == "removed" and not stages and not paths[EDITOR].exists()
                and len(inventory.installed()) == 4 and len(inventory.installed(LIB)) == 2
                and digest(source) == digest(paths[VIEWER]), "Incorrect post-removal state")

    subprocess.run([sys.executable, "-IBu", "-c",
                    "import sys,json,pathlib; sys.path.insert(0,sys.argv[1]); "
                    "from protected_guest import user_check; "
                    "user_check(json.loads(sys.argv[2]),pathlib.Path(sys.argv[3]))",
                    lab / "runtime.zip", json.dumps(plan), home],
                   cwd="/", user=user.pw_uid, group=user.pw_gid, extra_groups=[], check=True,
                   timeout=240, env=dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=str(home),
                                         USER=user.pw_name, LOGNAME=user.pw_name, LANG="C"))
