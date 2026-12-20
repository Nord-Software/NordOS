"""Trusted host-side document permission management."""

import argparse
import json

from .permission_manager import PermissionManager
from .permission_registry import PermissionRegistry


def add_commands(parser):
    commands = parser.add_subparsers(dest="operation", required=True)

    listing = commands.add_parser("list")
    listing.add_argument("application", nargs="?")

    grant_directory = commands.add_parser(
        "grant-directory", help="Sync existing files, or use --read-only for a library"
    )
    grant_directory.add_argument("application")
    grant_directory.add_argument("path")
    grant_directory.add_argument("--read-only", action="store_true",
                                 help="Project a fresh read-only snapshot at each launch")

    revoke_directory = commands.add_parser("revoke-directory")
    revoke_directory.add_argument("application")
    revoke_directory.add_argument("identifier", type=int)

    grant = commands.add_parser("grant")
    grant.add_argument("application")
    grant.add_argument("path")

    revoke = commands.add_parser("revoke")
    revoke.add_argument("application")
    revoke.add_argument("permission_id", type=int)


def execute(args):
    registry = PermissionRegistry()
    manager = PermissionManager(lambda request: False, registry)

    if args.operation == "list":
        records = [
            row for row in registry.list_permissions(args.application)
            if row["capability"] in ("documents.sync", "directories.sync", "directories.read")
            and row["connection_id"] is None
        ]

        print(json.dumps(records, indent=2))
        return 0

    if args.operation == "grant-directory":
        identifier = manager.grant_directory_permission(
            args.application,
            args.path,
            read_only=args.read_only,
        )

        print(json.dumps({
            "granted": True,
            "permission_id": identifier,
        }))

        return 0

    if args.operation == "revoke-directory":
        revoked = manager.revoke_directory_permission(
            args.application,
            args.identifier,
        )

        print(json.dumps({"revoked": revoked}))
        return 0 if revoked else 1

    if args.operation == "grant":
        identifier = manager.grant_document_permission(
            args.application,
            args.path,
        )

        print(json.dumps({
            "granted": True,
            "permission_id": identifier,
        }))

        return 0

    revoked = manager.revoke_document_permission(
        args.application,
        args.permission_id,
    )

    print(json.dumps({"revoked": revoked}))
    return 0 if revoked else 1


def main():
    parser = argparse.ArgumentParser(description="Manage persistent file and folder permissions.")
    add_commands(parser)
    return execute(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
