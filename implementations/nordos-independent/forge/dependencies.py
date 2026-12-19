"""Offline two-boot native dependency check. Caller holds desktop.exclusive()."""
import hashlib
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile

import appspace
import managed
from dependency_guest import APPS, LIB, PUBLISHER, SONAME, require

HERE = Path(__file__).resolve().parent
PROBE = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
extern int nord_version(void);
int main(void) {
    if (getenv("LD_LIBRARY_PATH") || getenv("LD_PRELOAD")) return 10;
    if (access("/ApplicationSpace", F_OK) == 0 || access("/UserSpace", F_OK) == 0) return 11;
    if (access("/app/Contents/Runtime/Dependencies/lock.json", R_OK) != 0) return 12;
    FILE *maps = fopen("/proc/self/maps", "r");
    if (!maps) return 13;
    int found = 0;
    char row[2048];
    while (fgets(row, sizeof row, maps))
        if (strstr(row, "/app/Contents/Runtime/Dependencies/lib/" LIBNAME)) found = 1;
    fclose(maps);
    if (!found || nord_version() != EXPECTED) return 14;
    FILE *output = fopen("/data/observed", "wx");
    if (!output) return 15;
    fprintf(output, "%d", nord_version());
    return fclose(output) != 0;
}
"""


def bundle_runtime(projects, output):
    """Use current Python sources including uncommitted dependency changes."""
    locations = {
        "nord_thor": projects / "NordThor/nord_thor",
        "nord_user_api": projects / "NordOS/system/user-api/nord_user_api",
        "nord_kernel_api": projects / "NordOS/system/kernel-api/nord_kernel_api",
    }
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_STORED) as bundle:
        for package, root in locations.items():
            for path in sorted(root.rglob("*.py")):
                require(path.is_file() and not path.is_symlink(), f"Bad source {path}")
                bundle.write(path, package + "/" + path.relative_to(root).as_posix())
        bundle.write(projects / "NordHeimdall/application_installation.py", "application_installation.py")
        for name in ("nord_thor/native_dependencies.py", "nord_thor/dependency_store.py",
                     "nord_kernel_api/adapters/linux_confinement.py", "nord_user_api/publisher.py"):
            require(name in bundle.namelist(), f"Missing dependency integration source {name}")


def build_inputs(projects, cc, work):
    """Cross-compile only fixed fixtures. Only the public key leaves the host."""
    from nord_thor.builder import build_package, sign_package

    runtime = work / "runtime.zip"
    bundle_runtime(projects, runtime)
    private, public = work / "signing.key", work / "public.pem"
    openssl = "/usr/bin/openssl"
    subprocess.run([openssl, "genpkey", "-algorithm", "ED25519", "-out", private], check=True)
    subprocess.run([openssl, "pkey", "-in", private, "-pubout", "-out", public], check=True)
    artifacts, files = {}, [runtime, public]

    def compile_source(source, target, *flags):
        subprocess.run([cc, "-x", "c", "-", "-x", "none", "-o", target, *flags],
                       input=source, text=True, check=True, cwd=work)

    def pack(name, version, payload, tag):
        app = name in APPS
        archive = work / (tag + ".npkg")
        build_package({
            "formatVersion": 1, "package": name, "version": version,
            "environment": "nordos", "architecture": "x86_64", "publisher": PUBLISHER,
            "type": "application" if app else "library", "applications": [name] if app else [],
            "dependencies": {LIB: APPS[name]} if app else {},
        }, payload, archive)
        signed = sign_package(archive, private)
        artifacts[tag] = signed["artifactSha256"]
        files.extend([archive, Path(signed["signature"])])
        return signed["publisherKeySha256"]

    for version in ("1", "2"):
        folder = work / ("lib" + version) / "lib"
        folder.mkdir(parents=True)
        # Keep the library non-inline even with compression enabled.
        data = ",".join(map(str, os.urandom(32768)))
        source = ("const unsigned char probe_data[] = {" + data + "};\n"
                  "int nord_version(void) { return " + version + "; }\n")
        compile_source(source, folder / SONAME, "-shared", "-fPIC", "-Wl,-soname," + SONAME)
        key = pack(LIB, version, folder.parent, "lib" + version)

    for app, version in APPS.items():
        payload = work / app
        folder = payload / (app + ".app") / "Contents"
        (folder / "MacOS").mkdir(parents=True)
        (folder / "Info.plist").write_bytes(plistlib.dumps({
            "TypewriterID": app, "CFBundleDisplayName": app, "CFBundleShortVersionString": "1",
            "TypewriterExecution": {"environment": "nordos", "architecture": "amd64"},
            "NordOSRuntimeProfile": "isolated-v1",
        }))
        compile_source(PROBE, folder / "MacOS/launch", "-DEXPECTED=" + version,
                       '-DLIBNAME="' + SONAME + '"', work / ("lib" + version) / "lib" / SONAME,
                       "-Wl,--enable-new-dtags,-rpath,$ORIGIN/../Runtime/Dependencies/lib")
        require(pack(app, "1", payload, app) == key, "Probe signing key changed")
    private.unlink()
    return {"key": key, "artifacts": artifacts,
            "runtime": hashlib.sha256(runtime.read_bytes()).hexdigest()}, files


def run(desktop, *, protected=False):
    require(os.geteuid() != 0, "Use a normal Fedora account")
    require(desktop.CURRENT.is_symlink(), "Select a Btrfs trial desktop first")
    source = desktop.CURRENT.resolve(strict=True)
    require(source.is_relative_to(desktop.ROOT.resolve())
            and not (source / "nordos.qcow2").is_symlink(), "Unexpected VM source")
    value = appspace.identify(source)
    require(value, "Expected a paired Btrfs Application Space trial")
    before = managed.original(desktop, source)
    cc = desktop.runtime_root() / "host/bin/x86_64-buildroot-linux-gnu-gcc"
    require(os.access(cc, os.X_OK), f"Missing Buildroot compiler at {cc}")
    with tempfile.TemporaryDirectory(dir=desktop.ROOT, prefix="deps-test-") as tmp:
        work = Path(tmp)
        print("Building signed x86_64 fixtures for the NordOS guest.", flush=True)
        sys.path.insert(0, str(desktop.PROJECTS / "NordThor"))
        try:
            plan, files = build_inputs(desktop.PROJECTS, cc, work)
        finally:
            sys.path.pop(0)
        if protected:
            runtime = work / "runtime.zip"
            with zipfile.ZipFile(runtime, "a", compression=zipfile.ZIP_STORED) as bundle:
                for name in ("dependency_guest.py", "protected_guest.py"):
                    bundle.write(HERE / name, name)
                require("nord_thor/protected_dependencies.py" in bundle.namelist(),
                        "Missing Thor protected native installer")
            plan.update(protected=True, runtime=hashlib.sha256(runtime.read_bytes()).hexdigest())
        plan.update(run=secrets.token_hex(16), volume=value)
        wrapper = work / "managed_guest.py"
        shutil.copyfile(HERE / "dependency_guest.py", wrapper)
        helpers = [wrapper, HERE / "appspace_guest.py"]
        managed.copy_disk(work, source)
        require(appspace.volume_id(work / appspace.DISK) == value
                and not (work / appspace.DISK).samefile(source / appspace.DISK),
                "Expected a private copy of the Btrfs volume")
        managed.stage_service(work)
        managed.boot(desktop.SCRIPTS, work, "deps-install", plan, helpers + files)
        # A fresh transfer disk on the second boot carries no keys, packages or runtime.
        (work / "transfer.tar").unlink()
        for path in files:
            path.unlink()
        managed.boot(desktop.SCRIPTS, work, "deps-reboot", plan, helpers)
        appspace.verify_root(work, value)
        require(appspace.volume_id(work / appspace.DISK) == value, "Application Space UUID changed")
        appspace.check_disk(work / appspace.DISK)
        require(before == managed.original(desktop, source), "Source desktop changed during test")
    if protected:
        print("PASS  Protected installation and removal verified. Test disks discarded.", flush=True)
    else:
        print("PASS  NordOS dependency isolation survived reboot. Test disks discarded.", flush=True)
