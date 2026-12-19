"""Protected native application publication preparation."""

import fcntl
import hashlib
import json
import os
import plistlib
import shutil
import stat
import tempfile

from pathlib import Path

from .catalog import valid_identifier
from .backends import ISOLATED_PROFILES


MAX_BYTES = 2 * 1024 ** 3
MAX_ENTRIES = 20000
MAX_DEPTH = 32

DIRECTORY_FLAGS = (
    os.O_RDONLY | os.O_DIRECTORY
    | os.O_NOFOLLOW | os.O_CLOEXEC
)

FILE_FLAGS = (
    os.O_RDONLY | os.O_NOFOLLOW
    | os.O_CLOEXEC | os.O_NONBLOCK
)


class PublicationError(Exception):
    pass


def validate_source(info, owner, directory=False):
    """Reject unsafe staging objects before copying."""

    correct_type = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else stat.S_ISREG(info.st_mode)
    )

    if (
        not correct_type
        or info.st_uid != owner
        or info.st_mode & 0o6022
        or (not directory and info.st_nlink != 1)
    ):
        raise PublicationError(
            "Unsafe staged package object."
        )


def clone_into(source_fd, target_fd):
    """Strict Linux FICLONE. A requested clone must succeed on this filesystem."""
    fcntl.ioctl(target_fd, getattr(fcntl, "FICLONE", 0x40049409), source_fd)


def copy_tree(source, destination, owner,
              inventory, budget, prefix="", depth=0, *, reflink=False):
    """Copy bytes into a separate protected snapshot.

    Source traversal never follows symbolic links.
    No executable content or installation scripts run.
    """

    if depth > MAX_DEPTH:
        raise PublicationError(
            "Package nesting limit exceeded."
        )

    for name in sorted(os.listdir(source)):
        budget["entries"] += 1

        if budget["entries"] > MAX_ENTRIES:
            raise PublicationError(
                "Package entry limit exceeded."
            )

        relative = f"{prefix}/{name}" if prefix else name
        target = destination / name

        before = os.stat(
            name,
            dir_fd=source,
            follow_symlinks=False
        )

        directory = stat.S_ISDIR(before.st_mode)

        validate_source(before, owner, directory)

        descriptor = os.open(
            name,
            DIRECTORY_FLAGS if directory else FILE_FLAGS,
            dir_fd=source
        )

        try:
            opened = os.fstat(descriptor)

            validate_source(opened, owner, directory)

            if (
                before.st_dev != opened.st_dev
                or before.st_ino != opened.st_ino
            ):
                raise PublicationError(
                    "Staged object changed during copying."
                )

            if directory:
                target.mkdir(mode=0o755)

                inventory.append({
                    "path": relative,
                    "type": "directory"
                })

                copy_tree(
                    descriptor, target, owner,
                    inventory, budget, relative,
                    depth + 1, reflink=reflink
                )

                continue

            mode = (
                0o555 if opened.st_mode & 0o111
                else 0o444
            )

            digest = hashlib.sha256()
            size = 0

            with target.open("xb") as output:
                if reflink:
                    if opened.st_size > MAX_BYTES - budget["bytes"]:
                        raise PublicationError("Package size limit exceeded.")
                    clone_into(descriptor, output.fileno())
                while True:
                    block = os.read(
                        descriptor, 1024 * 1024
                    )

                    if not block:
                        break

                    size += len(block)
                    budget["bytes"] += len(block)

                    if budget["bytes"] > MAX_BYTES:
                        raise PublicationError(
                            "Package size limit exceeded."
                        )

                    digest.update(block)
                    if not reflink:
                        output.write(block)

                output.flush()
                os.fchmod(output.fileno(), mode)
                os.fsync(output.fileno())

            after = os.fstat(descriptor)

            if (
                opened.st_size != after.st_size
                or opened.st_mtime_ns != after.st_mtime_ns
                or opened.st_ctime_ns != after.st_ctime_ns
                or size != after.st_size
            ):
                raise PublicationError(
                    "Staged file changed during copying."
                )

            inventory.append({
                "path": relative,
                "type": "file",
                "mode": mode,
                "size": size,
                "sha256": digest.hexdigest()
            })

        finally:
            os.close(descriptor)


def validate_native_manifest(payload):
    """Validate application identity and execution policy."""

    manifest = payload / "Contents/Info.plist"
    launcher = payload / "Contents/MacOS/launch"

    if (
        not manifest.is_file()
        or manifest.stat().st_size > 65536
        or not launcher.is_file()
        or not launcher.stat().st_mode & 0o111
    ):
        raise PublicationError(
            "Missing or invalid application metadata."
        )

    try:
        data = plistlib.loads(
            manifest.read_bytes()
        )

        identifier = data["TypewriterID"]
        execution = data["TypewriterExecution"]
        name = data["CFBundleDisplayName"]

        if (
            not valid_identifier(identifier)
            or not isinstance(name, str)
            or not name.strip()
            or execution["environment"] != "nordos"
            or execution["architecture"] != "amd64"
        ):
            raise PublicationError(
                "Invalid native application identity."
            )

        profile = data.get("NordOSRuntimeProfile")

        if profile not in ISOLATED_PROFILES:
            raise PublicationError(
                "New applications require an isolated runtime."
            )

        if (
            data.get("NordOSServiceCapabilities", []) != []
            or data.get("NordOSOutboundNetwork", False)
            is not False
        ):
            raise PublicationError(
                "Additional capabilities require authorization."
            )

        return {
            "id": identifier,
            "name": name,
            "architecture": "amd64",
            "runtime_profile": profile
        }

    except (
        ValueError, TypeError, KeyError,
        AttributeError, plistlib.InvalidFileException
    ) as error:
        raise PublicationError(
            "Malformed application manifest."
        ) from error


def prepare_snapshot(staging, bundle, quarantine,
                     installer_uid, *, reflink=False):
    """Prepare, but never publish, a package transaction.

    Staging and quarantine are trusted configuration paths.
    Only the bundle's single filename comes from the request.
    """

    if (
        not isinstance(bundle, str)
        or Path(bundle).name != bundle
        or not bundle.endswith(".app")
        or bundle == ".app"
    ):
        raise PublicationError("Invalid staged bundle name.")

    staging = Path(staging)
    quarantine = Path(quarantine)

    info = quarantine.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise PublicationError(
            "Quarantine must be private to the publisher."
        )

    stage_fd = os.open(staging, DIRECTORY_FLAGS)

    snapshot = None

    try:
        validate_source(
            os.fstat(stage_fd),
            installer_uid,
            directory=True
        )

        source = os.open(
            bundle,
            DIRECTORY_FLAGS,
            dir_fd=stage_fd
        )

        try:
            validate_source(
                os.fstat(source),
                installer_uid,
                directory=True
            )

            snapshot = Path(tempfile.mkdtemp(
                prefix="transaction-",
                dir=quarantine
            ))

            payload = snapshot / "payload.app"
            payload.mkdir(mode=0o755)

            inventory = []

            budget = {
                "bytes": 0,
                "entries": 0
            }

            copy_tree(
                source, payload,
                installer_uid, inventory, budget, reflink=reflink
            )

            identity = validate_native_manifest(payload)

            receipt = {
                "format": 1,
                "identity": identity,
                "inventory": inventory,
                "size": budget["bytes"],
                "entries": budget["entries"]
            }

            canonical = json.dumps(
                receipt,
                sort_keys=True,
                separators=(",", ":")
            ).encode("utf-8")

            receipt["sha256"] = hashlib.sha256(
                canonical
            ).hexdigest()

            receipt_path = snapshot / "receipt.json"

            with receipt_path.open("x") as output:
                json.dump(receipt, output, indent=2)
                output.write("\n")
                output.flush()
                os.fchmod(output.fileno(), 0o400)
                os.fsync(output.fileno())

            return snapshot, receipt

        finally:
            os.close(source)

    except Exception:
        if snapshot is not None:
            shutil.rmtree(snapshot)

        raise

    finally:
        os.close(stage_fd)
