"""Authorized native application publication transactions."""

import hashlib
import hmac
import json
import os
import plistlib
import re
import shutil
import stat
import tempfile

from pathlib import Path

from .publication import (
    PublicationError,
    MAX_BYTES,
    MAX_ENTRIES,
    MAX_DEPTH,
    validate_native_manifest,
    clone_into,
)


RECEIPT = "Contents/NordPublication.json"
PREFIX = "published-"
MAX_RECEIPT = 16 * 1024 ** 2


def sync_path(path, *, directory=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    flags |= os.O_DIRECTORY if directory else os.O_NONBLOCK
    descriptor = os.open(path, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_directory(directory):
    sync_path(directory, directory=True)


def sync_publication(payload, records):
    """Persist the final copy, including regenerated metadata, before rename."""
    # Only use paths from our own inventory of the verified private copy.
    # Inventory visits parents first, so reverse order flushes children first.
    sync_path(payload / RECEIPT)
    for entry in reversed(records):
        sync_path(
            payload / entry["path"],
            directory=entry["type"] == "directory"
        )
    sync_directory(payload)


def digest(record):
    content = json.dumps(
        record,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(content).hexdigest()


def protected_directory(path, owner, private=False):
    info = path.lstat()

    forbidden = 0o077 if private else 0o022

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != owner
        or info.st_mode & forbidden
    ):
        raise PublicationError(
            "Untrusted publication directory."
        )


def read_receipt(path, owner):
    info = path.lstat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != owner
        or info.st_mode & 0o6222
        or info.st_nlink != 1
        or info.st_size > MAX_RECEIPT
    ):
        raise PublicationError("Untrusted integrity receipt.")

    data = json.loads(path.read_bytes())

    if not isinstance(data, dict):
        raise PublicationError("Invalid integrity receipt.")

    recorded = data.pop("sha256", None)

    if (
        not isinstance(recorded, str)
        or not hmac.compare_digest(recorded, digest(data))
    ):
        raise PublicationError("Receipt digest mismatch.")

    return data, recorded


def inventory(payload, owner, published=False):
    """Measure a protected payload without following symlinks."""

    records = []
    total = 0

    protected_directory(payload, owner)

    def visit(directory, prefix="", depth=0):
        nonlocal total

        if depth > MAX_DEPTH:
            raise PublicationError("Payload nesting limit exceeded.")

        for path in sorted(directory.iterdir()):
            relative = (
                f"{prefix}/{path.name}" if prefix
                else path.name
            )

            if relative == RECEIPT:
                if published:
                    continue

                raise PublicationError(
                    "Package uses reserved receipt path."
                )

            if len(records) >= MAX_ENTRIES:
                raise PublicationError(
                    "Payload entry limit exceeded."
                )

            info = path.lstat()

            if stat.S_ISDIR(info.st_mode):
                protected_directory(path, owner)

                records.append({
                    "path": relative,
                    "type": "directory"
                })

                visit(path, relative, depth + 1)

                continue

            mode = stat.S_IMODE(info.st_mode)

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != owner
                or info.st_nlink != 1
                or mode not in (0o444, 0o555)
            ):
                raise PublicationError(
                    f"Untrusted published file: {relative}"
                )

            checksum = hashlib.sha256()
            size = 0

            fd = os.open(
                path,
                os.O_RDONLY | os.O_NOFOLLOW
                | os.O_CLOEXEC | os.O_NONBLOCK
            )

            with os.fdopen(fd, "rb") as source:
                opened = os.fstat(source.fileno())

                if (
                    opened.st_dev != info.st_dev
                    or opened.st_ino != info.st_ino
                    or opened.st_mode != info.st_mode
                    or opened.st_uid != info.st_uid
                ):
                    raise PublicationError(
                        "Payload changed during verification."
                    )

                while True:
                    block = source.read(1024 * 1024)

                    if not block:
                        break

                    size += len(block)
                    total += len(block)

                    if total > MAX_BYTES:
                        raise PublicationError(
                            "Payload size limit exceeded."
                        )

                    checksum.update(block)

                after = os.fstat(source.fileno())

            if (
                size != info.st_size
                or after.st_mtime_ns != info.st_mtime_ns
                or after.st_ctime_ns != info.st_ctime_ns
            ):
                raise PublicationError(
                    "Payload changed during verification."
                )

            records.append({
                "path": relative,
                "type": "file",
                "mode": mode,
                "size": size,
                "sha256": checksum.hexdigest()
            })

    visit(payload)

    return records, total


def verify_inventory(payload, receipt, owner, published=False):
    records, size = inventory(
        payload, owner, published
    )

    if (
        records != receipt["inventory"]
        or size != receipt["size"]
        or len(records) != receipt["entries"]
    ):
        raise PublicationError(
            "Application payload integrity verification failed."
        )


def verify_published(payload, owner=0):
    """Verify the receipt and all published application content."""

    payload = Path(payload)

    receipt, _ = read_receipt(
        payload / RECEIPT, owner
    )

    if receipt.get("format") != 1:
        raise PublicationError(
            "Unsupported publication receipt."
        )

    verify_inventory(
        payload, receipt, owner, published=True
    )

    identity = validate_native_manifest(payload)

    if identity != receipt["identity"]:
        raise PublicationError(
            "Published application identity mismatch."
        )

    if payload.name != f"{PREFIX}{identity['id']}.app":
        raise PublicationError(
            "Published application path mismatch."
        )

    return receipt


def canonical_manifest(payload, destination, identity):
    """Generate system-controlled metadata from approved fields."""

    path = payload / "Contents/Info.plist"

    original = plistlib.loads(path.read_bytes())

    identifier = identity["id"]

    manifest = {
        "TypewriterID": identifier,
        "CFBundleIdentifier": identifier,
        "CFBundleDisplayName": identity["name"],
        "CFBundlePackageType": "APPL",
        "TypewriterExecution": {
            "environment": "nordos",
            "architecture": identity["architecture"]
        },
        "NordOSPayload": str(destination),
        "NordOSRuntimeProfile": identity["runtime_profile"],
        "NordOSServiceCapabilities": [],
        "NordOSOutboundNetwork": False,
        "NordPublicationFormat": 1
    }

    version = original.get("CFBundleShortVersionString", "")

    if isinstance(version, str) and len(version) <= 128:
        manifest["CFBundleShortVersionString"] = version

    icon = original.get("CFBundleIconFile", "")

    if (
        isinstance(icon, str)
        and icon
        and Path(icon).name == icon
        and icon not in (".", "..")
    ):
        manifest["CFBundleIconFile"] = icon

    # The containing directory is controlled by the publisher.
    # Replace the file rather than modifying the approved snapshot.
    path.unlink()
    path.write_bytes(plistlib.dumps(manifest))
    path.chmod(0o444)


def _clone_snapshot_file(source, destination):
    """Clone a verified regular file without copying source xattrs or ACLs."""
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as src, open(destination, "xb") as dst:
        info = os.fstat(src.fileno())
        mode = stat.S_IMODE(info.st_mode)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or mode not in (0o444, 0o555)):
            raise PublicationError("Unsafe snapshot clone source.")
        clone_into(src.fileno(), dst.fileno())
        os.fchmod(dst.fileno(), mode)
    return destination


def publish_snapshot(quarantine, applications,
                     transaction, approved_digest,
                     registered_ids=(), owner=0, *, reflink=False):
    """Publish a new application after explicit digest approval.

    No existing installation can be overwritten.
    """

    if not re.fullmatch(
        r"transaction-[A-Za-z0-9_-]+", transaction
    ):
        raise PublicationError("Invalid transaction identifier.")

    if not re.fullmatch(r"[a-f0-9]{64}", approved_digest):
        raise PublicationError("Invalid approval digest.")

    quarantine = Path(quarantine)
    applications = Path(applications)

    protected_directory(quarantine, owner, private=True)
    protected_directory(applications, owner)

    snapshot = quarantine / transaction

    protected_directory(snapshot, owner, private=True)

    receipt, recorded = read_receipt(
        snapshot / "receipt.json", owner
    )

    if not hmac.compare_digest(approved_digest, recorded):
        raise PublicationError(
            "Approved digest does not match snapshot."
        )

    if receipt.get("format") != 1:
        raise PublicationError(
            "Unsupported preparation receipt."
        )

    source = snapshot / "payload.app"

    verify_inventory(source, receipt, owner)

    identity = validate_native_manifest(source)

    if identity != receipt["identity"]:
        raise PublicationError(
            "Prepared identity mismatch."
        )

    identifier = identity["id"]

    destination = (
        applications / f"{PREFIX}{identifier}.app"
    )

    if (
        identifier in registered_ids
        or destination.exists()
        or destination.is_symlink()
    ):
        raise PublicationError(
            "Application already installed."
        )

    if quarantine.stat().st_dev != applications.stat().st_dev:
        raise PublicationError(
            "Publication requires a common filesystem."
        )

    working = Path(tempfile.mkdtemp(
        prefix="publication-",
        dir=quarantine
    ))

    try:
        payload = working / destination.name

        shutil.copytree(
            source,
            payload,
            copy_function=_clone_snapshot_file if reflink else shutil.copy
        )
        if reflink:
            verify_inventory(payload, receipt, owner)

        canonical_manifest(
            payload, destination, identity
        )

        records, size = inventory(payload, owner)

        final_receipt = {
            "format": 1,
            "identity": identity,
            "approved_sha256": approved_digest,
            "inventory": records,
            "size": size,
            "entries": len(records)
        }

        final_receipt["sha256"] = digest(final_receipt)

        path = payload / RECEIPT

        path.write_text(
            json.dumps(final_receipt, indent=2) + "\n"
        )

        path.chmod(0o444)

        verify_published(payload, owner)
        sync_publication(payload, records)

        # The destination is protected from unprivileged writers.
        # The administrative service must serialize publications.
        if destination.exists() or destination.is_symlink():
            raise PublicationError(
                "Publication destination already exists."
            )

        os.rename(payload, destination)
        sync_directory(applications)
        sync_directory(working)

        return destination

    finally:
        shutil.rmtree(working)
