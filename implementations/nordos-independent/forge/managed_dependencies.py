"""Offline delivery of explicitly selected native libraries to a private Forge VM."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import tempfile

from software_guest import require

ARCH = "x86_64"


def application_name(report, plan):
    from nord_thor.package import validate_manifest
    manifest = validate_manifest(report["manifest"])
    require(manifest == plan["manifest"] and manifest["publisher"] == plan["publisher"]
            and manifest["type"] == "application" and len(manifest["applications"]) == 1
            and manifest["architecture"] == ARCH and manifest["dependencies"]
            and report["authenticated"] is True and report["integrityVerified"] is True
            and report["signatureAlgorithm"] == "Ed25519" and report["installationAuthorized"] is False
            and report["publisherKeySha256"] == plan["key"] and report["artifactSha256"] == plan["artifact"],
            "Signed application, publisher or dependency manifest changed")
    name = f"{manifest['package']}-{manifest['version']}-{ARCH}.npkg"
    require(len(name) <= 206, "Native package filename too long")
    return name


def check_library(record, plan):
    from nord_thor.package import validate_manifest
    manifest = validate_manifest(record["manifest"])
    require(manifest["type"] == "library" and manifest["architecture"] == ARCH
            and manifest["publisher"] == plan["publisher"] and record["publisherKeySha256"] == plan["key"],
            "Expected a native x86_64 library signed by the application publisher and key")


def validate_pins(pins):
    from nord_thor.package import SHA256
    from nord_thor.staging import MAX_TRANSACTION_PACKAGES
    require(type(pins) is list and len(pins) < MAX_TRANSACTION_PACKAGES
            and all(isinstance(pin, str) and SHA256.fullmatch(pin) for pin in pins)
            and len(set(pins)) == len(pins), "Invalid, duplicate or excessive library digests")


def authenticate(source, plan):
    """Both hosts authenticate the snapshots independently. Paths never come from JSON."""
    from nord_thor.authentication import verify_package
    from nord_thor.resolver import package_identity
    from nord_thor.staging import MAX_TRANSACTION_BYTES
    validate_pins(plan["libraries"])
    total = (source / "package.npkg").stat().st_size
    result = {}
    for index, pin in enumerate(plan["libraries"], 1):
        archive = source / f"lib{index}.npkg"
        signature = archive.with_suffix(".npkg.sig")
        total += archive.stat().st_size
        require(total <= MAX_TRANSACTION_BYTES, "Transaction size limit exceeded")
        record = verify_package(archive, signature, source / "publisher.pem", plan["publisher"], ARCH)
        require(record["artifactSha256"] == pin, "Library archive digest changed")
        check_library(record, plan)
        identity = package_identity(record["manifest"])
        require(identity not in result, "Duplicate library identity")
        result[identity] = (record, archive, signature)
    return result


def snapshot(source, plan, entries):
    """Host only. No recursive directory search or private key transfer."""
    from nord_thor.authentication import MAX_ARCHIVE_SIZE, ED25519_SIGNATURE_SIZE, copy_bounded
    from nord_thor.staging import MAX_TRANSACTION_BYTES
    pins = [pin for _, pin in entries]
    validate_pins(pins)
    remaining = MAX_TRANSACTION_BYTES - (source / "package.npkg").stat().st_size
    files = []
    for index, (path, pin) in enumerate(entries, 1):
        original = Path(path)
        require(original.suffix == ".npkg", "Expected a .npkg library path")
        archive = source / f"lib{index}.npkg"
        signature = archive.with_suffix(".npkg.sig")
        require(copy_bounded(original, archive, min(MAX_ARCHIVE_SIZE, remaining)) == pin,
                f"Unexpected SHA-256 for {original.name}")
        remaining -= archive.stat().st_size
        copy_bounded(original.with_suffix(".npkg.sig"), signature, ED25519_SIGNATURE_SIZE)
        files.extend((archive, signature))
    authenticate(source, dict(plan, libraries=pins))
    plan["libraries"] = pins
    return files


def resolve(source, store, plan, signed, policy, inventory):
    """Validate the complete closure, including any retained payloads, before review."""
    from nord_thor.installation import verify_object
    from nord_thor.preparation import extract_verified_payload
    from nord_thor.protected_dependencies import native_validator
    from nord_thor.resolver import package_identity, resolve_dependencies
    from nord_thor.staging import MAX_TRANSACTION_PACKAGES, validate_staging_root
    validate_staging_root(store)
    policy.require(signed)
    supplied = authenticate(source, plan)
    for record, _, _ in supplied.values():
        policy.require(record)
        policy.require_library_grant(record)
    rows = inventory.installed()
    existing = {package_identity(r["manifest"]): r for r in rows}
    graph = resolve_dependencies(signed, [r[0] for r in supplied.values()], rows, ARCH)
    packages = graph["packages"]
    require(1 < len(packages) <= MAX_TRANSACTION_PACKAGES and packages[-1]["action"] == "install"
            and packages[-1]["artifactSha256"] == plan["artifact"], "Invalid native application plan")
    require(set(supplied) <= {package_identity(item) for item in packages[:-1]},
            "A supplied library is outside the signed dependency graph")

    validate = native_validator()
    missing = []
    with tempfile.TemporaryDirectory(dir=store) as scratch:
        for i, item in enumerate(packages):
            identity = package_identity(item)
            if item["action"] == "reuse":
                record = existing[identity]
                check_library(record, plan)
                policy.require_installed(record)
                policy.require_library_grant(record)
                objects = store / "objects"
                validate_staging_root(objects)
                obj = objects / record["artifactSha256"]
                verify_object(obj, record, policy, ARCH, Path(scratch))
                validate(record, obj / "payload")
            else:
                if i == len(packages) - 1:
                    record, archive = signed, source / "package.npkg"
                else:
                    record, archive, signature = supplied[identity]
                    missing.append((record, archive, signature))
                payload = Path(scratch) / str(i)
                extract_verified_payload(archive, payload)
                validate(record, payload)
            require(record["artifactSha256"] == item["artifactSha256"], "Resolver digest mismatch")
            print(f"Thor plan {item['action']} {item['package']} {item['version']} {item['artifactSha256']}", flush=True)
    return missing


@contextmanager
def inbox(inbox_path, missing):
    """Insert only verified missing archives and remove only files we created."""
    from nord_thor.authentication import ED25519_SIGNATURE_SIZE, MAX_ARCHIVE_SIZE, copy_bounded
    from nord_thor.package import validate_manifest
    from nord_thor.staging import validate_staging_root
    validate_staging_root(inbox_path)
    with ExitStack() as cleanup:
        for record, archive, signature in missing:
            manifest = validate_manifest(record["manifest"])
            require(manifest["type"] == "library" and manifest["architecture"] == ARCH,
                    "Invalid library input")
            folder = inbox_path
            for component in ("Libraries", manifest["package"], manifest["version"]):
                folder = folder / component
                if not os.path.lexists(folder):
                    folder.mkdir(mode=0o700)
                    cleanup.callback(folder.rmdir)
                validate_staging_root(folder)
            for path, suffix, limit in ((archive, ".npkg", MAX_ARCHIVE_SIZE),
                                        (signature, ".npkg.sig", ED25519_SIGNATURE_SIZE)):
                target = folder / (ARCH + suffix)
                require(not os.path.lexists(target), "Existing Thor inbox entry " + str(target))
                with tempfile.TemporaryDirectory(dir=folder) as tmp:
                    staged = Path(tmp) / target.name
                    measured = copy_bounded(path, staged, limit)
                    if path == archive:
                        require(measured == record["artifactSha256"], "Library changed before delivery")
                    staged.chmod(0o600)
                    os.link(staged, target)
                    cleanup.callback(target.unlink, missing_ok=True)
        yield


def confirm(plan, inventory, bundle):
    """Also used without any package media on the verification boot.

    The caller rebuilds the publication from authenticated objects and verifies
    its complete receipt, including the dependencies in this lock.
    """
    from nord_thor.native_dependencies import RUNTIME
    from nord_thor.package import validate_manifest
    validate_pins(plan["libraries"])
    manifest = validate_manifest(plan["manifest"])
    rows = inventory.installed(manifest["package"])
    require(len(rows) == 1 and rows[0]["manifest"] == manifest
            and rows[0]["artifactSha256"] == plan["artifact"]
            and rows[0]["publisherKeySha256"] == plan["key"], "Installed application differs from request")
    lock = json.loads((bundle / RUNTIME / "lock.json").read_bytes())
    require(lock["application"] == manifest["applications"][0]
            and lock["root"]["artifactSha256"] == plan["artifact"] and lock["libraries"]
            and all(library["publisherKeySha256"] == plan["key"] for library in lock["libraries"])
            and set(plan["libraries"]) <= {library["artifactSha256"] for library in lock["libraries"]},
            "Publication differs from supplied library pins")
