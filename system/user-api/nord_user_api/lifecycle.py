"""Authorized NordOS application lifecycle operations."""

import os

from pathlib import Path

from .catalog import valid_identifier
from .publication import PublicationError
from .publisher import (
    PREFIX,
    protected_directory,
    sync_directory,
    verify_published,
)


def application_filename(identifier):
    if not valid_identifier(identifier):
        raise PublicationError("Invalid application identity.")

    return f"{PREFIX}{identifier}.app"


def retired_identities(retired):
    """Reserve retired application identities."""

    identifiers = set()

    for path in Path(retired).glob(f"{PREFIX}*.app"):
        identifier = path.name[len(PREFIX):-4]

        if valid_identifier(identifier):
            identifiers.add(identifier)

    return identifiers


def validate_locations(applications, retired, owner):
    protected_directory(applications, owner)
    protected_directory(retired, owner, private=True)

    if applications.stat().st_dev != retired.stat().st_dev:
        raise PublicationError(
            "Lifecycle operations require a common filesystem."
        )


def retire_application(applications, retired,
                       identifier, owner=0):
    """Remove an application from the active catalog.

    Preserve its verified payload and installation identity.
    User Space and private application storage are untouched.
    """

    filename = application_filename(identifier)

    applications = Path(applications)
    retired = Path(retired)

    validate_locations(applications, retired, owner)

    source = applications / filename
    destination = retired / filename

    if destination.exists() or destination.is_symlink():
        raise PublicationError(
            "A retired installation already exists."
        )

    verify_published(source, owner)

    os.rename(source, destination)

    sync_directory(applications)
    sync_directory(retired)

    return destination


def restore_application(applications, retired,
                        identifier, registered_ids=(),
                        owner=0):
    """Restore a retired native application."""

    filename = application_filename(identifier)

    applications = Path(applications)
    retired = Path(retired)

    validate_locations(applications, retired, owner)

    source = retired / filename
    destination = applications / filename

    if (
        identifier in registered_ids
        or destination.exists()
        or destination.is_symlink()
    ):
        raise PublicationError(
            "Application identity is already installed."
        )

    verify_published(source, owner)

    os.rename(source, destination)

    sync_directory(retired)
    sync_directory(applications)

    return destination
