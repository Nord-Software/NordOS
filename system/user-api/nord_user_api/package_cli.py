"""NordOS administrative package publication interface."""

import argparse
import fcntl
import json
import os
import plistlib
import stat
import sys

from contextlib import contextmanager
from pathlib import Path

from .api import UserAPI
from .notifications import notify_catalog
from .backends import BackendError
from .catalog import valid_identifier
from .publication import PublicationError, prepare_snapshot
from .publisher import (
    PREFIX,
    protected_directory,
    publish_snapshot,
    read_receipt,
    verify_published,
)
from .trust import (
    INSTALLATION_ACCOUNT,
    TrustError,
    account_uid,
    payload_owner_uid,
)


from .lifecycle import (
    retire_application,
    restore_application,
    retired_identities,
)


SPACE = Path("/ApplicationSpace")

INSTALLATION = (
    SPACE / "NordOS/System/Installation"
)

STAGING = INSTALLATION / "Staging"
TRANSACTIONS = INSTALLATION / "Transactions"
RETIRED = TRANSACTIONS / "Retired"

APPLICATIONS = SPACE / "NordOS/Applications"


def require_authority():
    if os.geteuid() != 0:
        raise PublicationError(
            "Package publication requires administrative "
            "authorization."
        )


def verify_authority_paths():
    """Verify trusted infrastructure before privileged operations."""

    for directory in (
        INSTALLATION,
        *INSTALLATION.parents,
        APPLICATIONS,
        *APPLICATIONS.parents
    ):
        protected_directory(directory, 0)

    protected_directory(
        TRANSACTIONS, 0, private=True
    )

    protected_directory(RETIRED, 0, private=True)

    installer = account_uid(INSTALLATION_ACCOUNT)
    payload = payload_owner_uid()

    if (
        installer in (None, 0)
        or payload in (None, 0, installer)
    ):
        raise PublicationError(
            "Installation authorities are unavailable."
        )

    protected_directory(
        STAGING, installer, private=True
    )

    return installer


@contextmanager
def transaction_lock():
    """Serialize package publication operations."""

    descriptor = os.open(
        TRANSACTIONS / "publication.lock",
        os.O_CREAT | os.O_RDWR
        | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600
    )

    try:
        info = os.fstat(descriptor)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise PublicationError(
                "Untrusted publication lock."
            )

        fcntl.flock(descriptor, fcntl.LOCK_EX)

        yield

    finally:
        os.close(descriptor)


def reserved_identities(api):
    """Reserve identities even if installed content is invalid."""

    identifiers = set(
        api.installed_applications()
    )

    for environment in ("nordos", "linux"):
        backend = api.backends[environment]

        for payload in backend.applications.glob("*.app"):
            manifest = payload / "Contents/Info.plist"

            try:
                backend._verify_protected_path(manifest)

                if manifest.stat().st_size > 65536:
                    continue

                data = plistlib.loads(
                    manifest.read_bytes()
                )

                identifier = data.get("TypewriterID")

                if valid_identifier(identifier):
                    identifiers.add(identifier)

            except (
                OSError, BackendError, ValueError,
                TypeError, AttributeError,
                plistlib.InvalidFileException
            ):
                continue

    return identifiers


def prepare(bundle, installer):
    snapshot, receipt = prepare_snapshot(
        STAGING,
        bundle,
        TRANSACTIONS,
        installer
    )

    return {
        "transaction": snapshot.name,
        "identity": receipt["identity"],
        "sha256": receipt["sha256"],
        "size": receipt["size"],
        "entries": receipt["entries"],
        "state": "prepared"
    }


def publish(transaction, approved_digest, *, reflink=False):
    api = UserAPI(application_space=SPACE)

    destination = publish_snapshot(
        TRANSACTIONS,
        APPLICATIONS,
        transaction,
        approved_digest,
        registered_ids=(
            reserved_identities(api)
            | retired_identities(RETIRED)
        ),
        reflink=reflink,
    )

    receipt = verify_published(destination)

    identifier = receipt["identity"]["id"]

    record = api.installed_applications().get(
        identifier
    )

    if (
        not record
        or record["payload"] != str(destination)
    ):
        raise PublicationError(
            "Payload published but catalog registration "
            "could not be verified."
        )

    return {
        "application": identifier,
        "state": "published",
        "sha256": receipt["approved_sha256"]
    }


def verify(identifier):
    if not valid_identifier(identifier):
        raise PublicationError(
            "Invalid application identity."
        )

    destination = (
        APPLICATIONS / f"{PREFIX}{identifier}.app"
    )

    receipt = verify_published(destination)

    return {
        "application": identifier,
        "sha256": receipt["approved_sha256"],
        "entries": receipt["entries"],
        "state": "verified"
    }


def pending():
    transactions = []

    for directory in sorted(
        TRANSACTIONS.glob("transaction-*")
    ):
        try:
            protected_directory(
                directory, 0, private=True
            )

            receipt, checksum = read_receipt(
                directory / "receipt.json", 0
            )

            identifier = receipt["identity"]["id"]

            if not valid_identifier(identifier):
                continue

            destination = (
                APPLICATIONS
                / f"{PREFIX}{identifier}.app"
            )

            transactions.append({
                "transaction": directory.name,
                "identity": receipt["identity"],
                "sha256": checksum,
                "destination_exists": destination.exists()
            })

        except (
            OSError, PublicationError,
            ValueError, TypeError, KeyError
        ):
            continue

    return transactions


def argument_parser():
    parser = argparse.ArgumentParser(
        prog="nord-package"
    )

    commands = parser.add_subparsers(
        dest="operation",
        required=True
    )

    command = commands.add_parser("prepare")
    command.add_argument("bundle")

    command = commands.add_parser("publish")
    command.add_argument("transaction")
    command.add_argument("sha256")

    command = commands.add_parser("verify")
    command.add_argument("application")

    commands.add_parser("pending")
    commands.add_parser("retired")

    for operation in ("retire", "restore"):
        command = commands.add_parser(operation)
        command.add_argument("application")

    return parser


def main(argv=None):
    arguments = argument_parser().parse_args(argv)

    os.umask(0o022)

    try:
        require_authority()

        installer = verify_authority_paths()

        with transaction_lock():

            if (
                arguments.operation in (
                    "prepare", "publish", "retire", "restore"
                )
                and os.path.lexists(
                    INSTALLATION / "Thor/removal-pending"
                )
            ):
                raise PublicationError(
                    "Interrupted package removal requires recovery."
                )

            if arguments.operation == "prepare":
                result = prepare(
                    arguments.bundle, installer
                )

            elif arguments.operation == "publish":
                result = publish(
                    arguments.transaction,
                    arguments.sha256
                )

            elif arguments.operation == "verify":
                result = verify(arguments.application)

            elif arguments.operation == "retire":
                retire_application(
                    APPLICATIONS,
                    RETIRED,
                    arguments.application
                )

                result = {
                    "application": arguments.application,
                    "state": "retired"
                }

            elif arguments.operation == "restore":
                api = UserAPI(application_space=SPACE)

                restore_application(
                    APPLICATIONS,
                    RETIRED,
                    arguments.application,
                    registered_ids=reserved_identities(api)
                )

                result = {
                    "application": arguments.application,
                    "state": "restored"
                }

            elif arguments.operation == "retired":
                result = sorted(
                    retired_identities(RETIRED)
                )

            else:
                result = pending()

            if arguments.operation in (
                "publish", "retire", "restore"
            ):
                try:
                    event = notify_catalog(
                        arguments.operation
                    )

                    result["catalog_revision"] = event["revision"]

                except OSError as error:
                    # A completed installation remains completed
                    # even if its notification could not be sent.
                    result["notification_warning"] = str(error)

                    print(
                        "Catalog notification failed: "
                        + str(error),
                        file=sys.stderr
                    )


        print(json.dumps({
            "version": 1,
            "ok": True,
            "result": result
        }, indent=2))

        return 0

    except (
        PublicationError, TrustError, BackendError,
        OSError, ValueError, TypeError, KeyError
    ) as error:
        print(json.dumps({
            "version": 1,
            "ok": False,
            "error": str(error)
        }, indent=2))

        return 1


if __name__ == "__main__":
    sys.exit(main())
