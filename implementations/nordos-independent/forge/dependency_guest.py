"""Two private, offline boots. The protected test uses a disposable system catalog."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

APPS = {"probe-editor": "1", "probe-viewer": "1", "probe-next": "2"}
LIB = "probe-library"
SONAME = "libnord_forge_probe.so.1"
PUBLISHER = "forge-probe"
SOURCE = Path("/run/nord-forge")
RESULT = Path("/etc/systemd/system/.nord-forge-result")
ROOT = Path("/ApplicationSpace")
USER_ROOT = Path("/UserSpace")
PHASES = ("deps-install", "deps-reboot")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def shared_extents(path):
    """Linux x86_64 FS_IOC_FIEMAP. Compare mapped addresses, never read disk sectors."""
    header = struct.Struct("=QQIIII")
    extent = struct.Struct("=QQQQQIIII")
    count = 64
    buf = bytearray(header.size + count * extent.size)
    header.pack_into(buf, 0, 0, (1 << 64) - 1, 1, 0, count, 0)
    with path.open("rb") as stream:
        fcntl.ioctl(stream.fileno(), 0xC020660B, buf, True)
    mapped = header.unpack_from(buf)[3]
    require(0 < mapped <= count, "Missing file extent map")
    shared = set()
    for index in range(mapped):
        logical, address, length, _, _, flags, *_ = extent.unpack_from(
            buf, header.size + index * extent.size)
        if address and length and flags & 0x2000 and not flags & (2 | 4 | 0x200 | 0x800):
            shared.add((logical, address))
    return shared


def check_sharing(paths):
    infos = [path.stat() for path in paths]
    require(len({s.st_dev for s in infos}) == 1 and len({s.st_ino for s in infos}) == len(paths)
            and all(s.st_nlink == 1 for s in infos), "Libraries are not independent files")
    require(len({digest(p) for p in paths}) == 1, "Cloned library bytes differ")
    require(set.intersection(*(shared_extents(p) for p in paths)),
            "No common shared extent between the store and the published libraries")
    print("PASS  Btrfs reports shared extents across the stored library and its application copies", flush=True)


def install(store, incoming, plan, policy):
    from application_installation import install_native_application

    hashes = plan["artifacts"]

    def package(tag):
        path = incoming / (tag + ".npkg")
        require(digest(path) == hashes[tag], "Unexpected input archive")
        return path, incoming / (tag + ".npkg.sig"), incoming / "public.pem", PUBLISHER

    for app, version in APPS.items():
        tag = "lib" + version
        reuse = app == "probe-viewer"
        if reuse:
            require(not (incoming / (tag + ".npkg")).exists(), "Library input still present")
        expected = [(LIB, hashes[tag], "reuse" if reuse else "install"), (app, hashes[app], "install")]

        def accept_install(review):
            actual = [(item["package"], item["artifactSha256"], item["action"])
                      for item in review["plan"]["packages"]]
            return (actual == expected and review["publisherPolicyVerified"] is True
                    and review["transactionRevalidated"] is True)

        def accept_publication(review):
            pins = review["dependencyEnvironment"]["libraries"]
            return (review["application"] == app and review["artifactSha256"] == hashes[app]
                    and len(pins) == 1 and pins[0]["artifactSha256"] == hashes[tag]
                    and pins[0]["publisherKeySha256"] == plan["key"])

        result = install_native_application(
            package(app), [] if reuse else [package(tag)], store, policy, "x86_64",
            approve_installation=accept_install, approve_publication=accept_publication)
        require(result["state"] == "completed" and result["userProvisioned"] is True
                and result["systemInstallationAuthorized"] is False
                and result["installation"]["reuseCount"] == int(reuse),
                f"Could not install {app}: {result.get('error', result['state'])}")
        # Do not leave a second download or staged archive to fall back to.
        for item in ([app] if reuse else [app, tag]):
            for suffix in (".npkg", ".npkg.sig"):
                (incoming / (item + suffix)).unlink()
        shutil.rmtree(store / "staging" / result["transaction"])
        print(f"PASS  {app} {'reused' if reuse else 'installed'} library v{version}", flush=True)
    (incoming / "public.pem").unlink()
    incoming.rmdir()


def launch(api, identifier, phase):
    from nord_user_api.confined_session import run_confined_session
    from nord_user_api.runtime import application_data
    app = api.information(identifier)
    backend = api.backends["nordos"]
    payload = Path(app["payload"])
    launcher = backend.resolve(app).relative_to(payload)
    data = application_data(api.home, identifier)
    proof = data / "observed"
    if phase == "deps-reboot":
        require(proof.read_text() == APPS[identifier], "Prior app data did not survive reboot")
        proof.unlink()
    require(not proof.exists(), "Probe marker is stale")
    status = run_confined_session(api, backend.kernel_api, identifier, payload, launcher, data)
    require(status == 0 and proof.read_text() == APPS[identifier],
            f"Confined {identifier} exited {status} or reported an incorrect version")
    print(f"PASS  {phase} {identifier} loaded private v{APPS[identifier]} in /app", flush=True)


def exercise(store, home, plan, policy):
    from nord_thor.inventory import PackageInventory
    from nord_thor.installation import verify_object
    from nord_thor.native_dependencies import RUNTIME
    from nord_user_api.api import UserAPI
    from nord_user_api.publisher import verify_published
    sandbox = store / "publication-sandbox"
    require((sandbox / "UserSpace").samefile(home), "Unexpected test home")
    api = UserAPI(home=home, application_space=sandbox / "ApplicationSpace")
    require(set(api.applications()) == set(APPS), "Missing or unexpected application pointers")
    require(not (store / "incoming").exists() and not any((store / "staging").iterdir()),
            "Unexpected staging inputs")
    records = PackageInventory(store / "inventory.sqlite3").installed()
    hashes = plan["artifacts"]
    require(len(records) == 5 and {r["artifactSha256"] for r in records} == set(hashes.values()),
            "Expected three applications and two unique library versions")
    with tempfile.TemporaryDirectory(dir=store) as scratch:
        for record in records:
            require(record["publisherKeySha256"] == plan["key"], "Different publisher key")
            verify_object(store / "objects" / record["artifactSha256"], record,
                          policy, "x86_64", Path(scratch))

    paths = {}
    for app, version in APPS.items():
        info = api.information(app)
        pointer = Path(info["reference"])
        require(pointer.parent == home / "Applications" and pointer.suffix == ".nord"
                and not pointer.is_symlink() and not pointer.stat().st_mode & 0o111
                and json.loads(pointer.read_bytes()) == {"format": 1, "application": app},
                "Invalid User Space pointer")
        bundle = Path(info["payload"])
        require(verify_published(bundle, owner=os.geteuid())["identity"]["id"] == app,
                "Unverified native publication")
        lock = json.loads((bundle / RUNTIME / "lock.json").read_bytes())
        pin, = lock["libraries"]
        require(lock["root"]["artifactSha256"] == hashes[app] and pin["version"] == version
                and pin["artifactSha256"] == hashes["lib" + version], "Incorrect library pin")
        paths[app] = bundle / RUNTIME / "lib" / SONAME
        source = store / "objects" / pin["artifactSha256"] / "payload/lib" / SONAME
        program = store / "objects" / hashes[app] / "payload" / (app + ".app") / "Contents/MacOS/launch"
        require(digest(source) == digest(paths[app])
                and digest(program) == digest(bundle / "Contents/MacOS/launch"),
                f"Published executable or library differs from signed object for {app}")
        launch(api, app, plan["phase"])

    original = store / "objects" / hashes["lib1"] / "payload/lib" / SONAME
    a, b, c = (paths[name] for name in APPS)
    require(digest(c) != digest(a), "Different versions have identical content")
    check_sharing([original, a, b])
    if plan["phase"] == "deps-reboot":
        # Modify only a disposable fixture, after checking both boots.
        expected = digest(original)
        mode = stat.S_IMODE(a.stat().st_mode)
        a.chmod(0o600)
        with a.open("r+b") as stream:
            stream.write(b"TEST")
        a.chmod(mode)
        require(digest(a) != expected and digest(original) == digest(b) == expected
                and set(api.applications()) == {"probe-viewer", "probe-next"},
                "Tampering escaped the app or passed publication verification")
        print("PASS  Modified editor rejected. Viewer and signed library remained intact.", flush=True)


def worker(plan, lab, home):
    require(os.getuid() == os.geteuid() != 0, "Expected unprivileged probe worker")
    require(plan["phase"] in PHASES and lab == ROOT / (".forge-deps-" + plan["run"])
            and home == USER_ROOT / lab.name, "Unexpected development test paths")
    runtime = lab / "runtime.zip"
    require(digest(runtime) == plan["runtime"], "Private runtime changed")
    sys.path.insert(0, str(runtime))
    from nord_thor.trust import PublisherTrustPolicy
    from nord_user_api import backends

    store = lab / "store"
    require(store.stat().st_uid == os.geteuid() and store.stat().st_dev == ROOT.stat().st_dev
            and home.stat().st_dev != store.stat().st_dev, "Incorrect test filesystems")
    policy = PublisherTrustPolicy({"formatVersion": 2, "publishers": {PUBLISHER: {"grants": [
        {"type": "application", "keys": [plan["key"]], "packages": list(APPS), "applications": list(APPS)},
        {"type": "library", "keys": [plan["key"]], "packages": [LIB], "applications": []},
    ]}}})
    # Same non-root fixture as test_application_installation. Only this test
    # process trusts its own development publications, never the system catalog.
    previous = backends._TRUSTED_UID
    try:
        backends._TRUSTED_UID = os.geteuid()
        if plan["phase"] == "deps-install":
            install(store, store / "incoming", plan, policy)
        exercise(store, home, plan, policy)
    finally:
        backends._TRUSTED_UID = previous


def private(path, uid, gid, create):
    if create:
        path.mkdir(mode=0o700)
        os.chown(path, uid, gid)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
            and info.st_uid == uid, "Unsafe probe directory " + str(path))


def main():
    require(os.geteuid() == 0 and Path.cwd() == SOURCE and SOURCE.lstat().st_uid == 0
            and not SOURCE.lstat().st_mode & 0o077, "Expected the private Forge operation service")
    plan = json.loads((SOURCE / "plan.json").read_bytes())
    nonce = plan.pop("nonce")
    phase = plan["phase"]
    cmdline = Path("/proc/cmdline").read_text().split()
    require(phase in PHASES and "nord.forge=" + phase in cmdline
            and "systemd.mask=nord-development-desktop.service" in cmdline
            and "systemd.wants=nord-forge-operation.service" in cmdline
            and re.fullmatch("[a-f0-9]{64}", nonce) and re.fullmatch("[a-f0-9]{32}", plan["run"]),
            "Invalid dependency test boot")
    sys.path.insert(0, str(SOURCE))
    from appspace_guest import mounted
    mounted(ROOT, "vdc", plan["volume"])
    user = pwd.getpwnam("nordtest")
    require(min(user.pw_uid, user.pw_gid) > 0, "Expected ordinary desktop test account")
    tag = ".forge-deps-" + plan["run"]
    lab, home = ROOT / tag, USER_ROOT / tag
    create = phase == "deps-install"
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    require(re.fullmatch("[0-9a-f-]{36}", boot_id), "Missing kernel boot ID")
    if create:
        lab.mkdir(mode=0o755)
        lab.chmod(0o755)
        (lab / "boot-id").write_text(boot_id)
        shutil.copyfile(SOURCE / "runtime.zip", lab / "runtime.zip")
        (lab / "runtime.zip").chmod(0o444)
    else:
        require({p.name for p in SOURCE.iterdir()} == {"managed_guest.py", "appspace_guest.py", "plan.json"},
                "Second boot must have no package media")
        require(lab.lstat().st_uid == 0 and not lab.is_symlink()
                and (lab / "boot-id").read_text() != boot_id, "Expected a new boot")
        print("PASS  New kernel boot with the same Btrfs UUID and no packages on the transfer disk",
              flush=True)
    if plan.get("protected") is True:
        private(home, user.pw_uid, user.pw_gid, create)
        runtime = lab / "runtime.zip"
        require(runtime.lstat().st_uid == 0 and not runtime.is_symlink()
                and not runtime.stat().st_mode & 0o022 and digest(runtime) == plan["runtime"],
                "Unexpected test runtime")
        sys.path.insert(0, str(runtime))
        from protected_guest import run
        run(plan, lab, home, user)
    else:
        development_test(plan, lab, home, user, create)
    with RESULT.open("x") as done:
        done.write(f"{phase} {nonce}\n")
    os.sync()


def development_test(plan, lab, home, user, create):
    store = lab / "store"
    mount = store / "publication-sandbox/UserSpace"
    for path in (home, store, mount.parent, mount):
        private(path, user.pw_uid, user.pw_gid, create)
    if create:
        incoming = store / "incoming"
        private(incoming, user.pw_uid, user.pw_gid, True)
        names = [tag + suffix for tag in (*APPS, "lib1", "lib2") for suffix in (".npkg", ".npkg.sig")]
        for name in ["public.pem", *names]:
            shutil.copyfile(SOURCE / name, incoming / name)
            os.chown(incoming / name, user.pw_uid, user.pw_gid)
    subprocess.run(["mount", "-o", "bind", home, mount], check=True)
    try:
        require(mount.samefile(home), "User Space bind failed")
        subprocess.run([sys.executable, "-IBu", "-", "worker", json.dumps(plan), lab, home],
                       input=Path(__file__).read_bytes(), cwd="/", user=user.pw_uid, group=user.pw_gid,
                       extra_groups=[], check=True, timeout=360,
                       env=dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=str(home), USER=user.pw_name,
                                LOGNAME=user.pw_name, LANG="C", TMPDIR=str(store)))
    finally:
        subprocess.run(["umount", mount], check=True)


def pam_probe(mode, base, app):
    """Read this module from stdin after dropping privileges, just like worker()."""
    require(os.getuid() == os.geteuid() != 0 and mode in ("preflight", "after-reboot", "pair", "versions", "reclaimed")
            and app == "probe-editor" and base.is_absolute(), "Unexpected PAM probe invocation")
    sys.path[:0] = [str(base / "System/Libraries" / name) for name in ("user-api", "kernel-api")]
    from nord_user_api.api import UserAPI
    from nord_user_api.confined_session import run_confined_session
    from nord_user_api.runtime import application_data
    api = UserAPI(application_space=base.parent)
    require(api.backends["nordos"].available and callable(run_confined_session)
            and callable(application_data), "Native probe runtime unavailable")
    if mode == "after-reboot":
        launch(api, app, mode)
    if mode == "reclaimed":
        installed = set(api.applications())
        removed = {"probe-editor", "probe-viewer"}
        survivor = "probe-next"

        require(
            not installed.intersection(removed),
            "Removed applications remain discoverable"
        )
        require(
            survivor in installed,
            "Surviving application is missing"
        )

        directories = {
            name: application_data(api.home, name)
            for name in APPS
        }

        for name, version in APPS.items():
            directory = directories[name]
            proof = directory / "observed"

            require(
                directory.is_dir() and not directory.is_symlink(),
                f"Missing preserved data directory for {name}"
            )

            info = proof.lstat()
            require(
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid()
                and info.st_nlink == 1
                and info.st_size == 1
                and proof.read_text() == version,
                f"Preserved application data changed for {name}"
            )

        identities = {
            (path.stat().st_dev, path.stat().st_ino)
            for path in directories.values()
        }
        require(
            len(identities) == len(APPS),
            "Application data directories are not independent"
        )

        launch(api, survivor, "deps-reboot")

        for name in removed:
            require(
                (directories[name] / "observed").read_text()
                == APPS[name],
                f"Removed application data changed for {name}"
            )

        print(
            "NORD-PAM-PROBE reclaimed " + survivor,
            flush=True
        )
        return

    if mode == "versions":
        directories = {
            name: application_data(api.home, name)
            for name in APPS
        }

        for name in APPS:
            require(
                directories[name].is_dir(),
                f"Missing application data for {name}"
            )

        identities = {
            (path.stat().st_dev, path.stat().st_ino)
            for path in directories.values()
        }

        require(
            len(identities) == len(APPS),
            "Application data directories are not independent"
        )

        for name in APPS:
            proof = directories[name] / "observed"

            if name == "probe-next":
                require(
                    not os.path.lexists(proof),
                    "Stale next application output"
                )
                launch(api, name, "after-reboot")
            else:
                launch(api, name, "deps-reboot")

        for name, version in APPS.items():
            require(
                (directories[name] / "observed").read_text()
                == version,
                f"Incorrect dependency version for {name}"
            )

        print(
            "NORD-PAM-PROBE versions " + " ".join(APPS),
            flush=True
        )
        return

    if mode == "pair":
        viewer = "probe-viewer"
        editor_data = application_data(api.home, app)
        viewer_data = application_data(api.home, viewer)
        observed = editor_data / "observed"
        proof = observed.lstat()
        require(stat.S_ISREG(proof.st_mode) and proof.st_nlink == 1
                and proof.st_uid == os.getuid() and proof.st_size == 1
                and not os.path.lexists(viewer_data / "observed") and not viewer_data.samefile(editor_data),
                "Missing prior editor output or stale viewer data")
        launch(api, app, "deps-reboot")
        launch(api, viewer, "after-reboot")
        require(observed.read_bytes() == b"1" and not observed.samefile(viewer_data / "observed"),
                "Application results are not independent")
        print("NORD-PAM-PROBE pair " + app + " " + viewer, flush=True)
        return
    print("NORD-PAM-PROBE " + mode + " " + app, flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "pam-probe":
        pam_probe(sys.argv[2], Path(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 5 and sys.argv[1] == "worker":
        worker(json.loads(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        main()
